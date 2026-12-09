"""Bounded, lossless file delivery for large signed-in CLI reviews."""

from __future__ import annotations

import json
import re
from pathlib import Path

from .errors import fail
from .integrity import digest, json_bytes

INLINE_LIMIT = 128 * 1024
PART_LIMIT = 32 * 1024  # Below the CLI reader's 46,080-byte response limit, including line numbers.


def prepare(directory: Path, payload: bytes):
    files = {}
    offset = 0
    while offset < len(payload):
        end = min(offset + PART_LIMIT, len(payload))
        while end < len(payload) and payload[end] & 0xC0 == 0x80:
            end -= 1
        path = directory.resolve() / f'review-input-{len(files) + 1:04d}.txt'
        data = payload[offset:end]
        data.decode('utf-8')
        path.write_bytes(data)
        path.chmod(0o400)
        files[str(path)] = {'data': data, 'start': offset, 'end': end}
        offset = end
    manifest = {
        'input_sha256': digest(payload),
        'available_files': [
            {
                'path': path,
                'part': index,
                'bytes': len(part['data']),
                'sha256': digest(part['data']),
                'byte_start': part['start'],
                'byte_end': part['end'],
                'description': (
                    'Ordered UTF-8 fragment of the complete JSON review request: Tibetan, translation, '
                    'policy and evidence.'
                ),
            }
            for index, (path, part) in enumerate(files.items(), 1)
        ],
        'available_inputs': 'These are all available inputs. Read every named file completely, in order. '
        'They are consecutive fragments of one JSON request; concatenate their text without adding '
        'characters. '
        'Then follow that request’s review instructions and return its structured verdict with finish. '
        'Use only the named file reads and finish; do not search for other files.',
    }
    return json_bytes(manifest), files


def verify(events: list[dict], files: dict, transcript: Path, conversation_id: str):
    """Require exact supplied bytes in the native reader's delivered tool messages."""
    reads, remaining = {}, []
    for event in events:
        step = event.get('step_update') or {}
        info = step.get('tool_info') or {}
        if step.get('step_type') != 'tool' or info.get('name') not in {'read_file', 'view_file'}:
            remaining.append(event)
            continue
        if step.get('subagent_info'):
            fail('CONTEXT_UNVERIFIED', 'The review input must be read by the assigned reviewer.')
        parameters = info.get('parameters') or {}
        path = parameters.get('Path', parameters.get('AbsolutePath'))
        index = step.get('step_index')
        if (
            path not in files
            or type(index) is not int
            or index < 0
            or step.get('conversation_id') != conversation_id
        ):
            fail('CONTEXT_UNVERIFIED', 'Antigravity read outside the exact approved review inputs.')
        if index in reads and reads[index]['path'] != path:
            fail('CONTEXT_UNVERIFIED', 'Antigravity changed the identity of an input read.')
        reads[index] = {'path': path, 'done': step.get('state') == 'DONE' and not step.get('error')}
    delivered = set()
    try:
        with transcript.open('rb') as stream:
            size = 0
            for line in stream:
                size += len(line)
                if size > 64 * 1024 * 1024:
                    fail('CONTEXT_UNVERIFIED', 'The review input delivery log exceeded its bounded limit.')
                entry = json.loads(line)
                read = reads.get(entry.get('step_index'))
                if (
                    not read
                    or not read['done']
                    or entry.get('type') != 'GENERIC'
                    or entry.get('status') != 'DONE'
                    or entry.get('source') != 'MODEL'
                ):
                    continue
                content = entry.get('content')
                if not isinstance(content, str):
                    continue
                # Each compact JSON fragment is one physical line. A partial read cannot prove delivery.
                header = re.search(r'(?m)^Showing lines 1-1 of 1\n', content[:1024])
                if header:
                    body = content[header.end() :]
                    expected = '1: ' + files[read['path']]['data'].decode('utf-8')
                    # The native reader adds this exact EOF notice to unterminated text files.
                    if body in (expected, expected + '\n', expected + '\n(no newline at end of file)'):
                        delivered.add(read['path'])
    except (OSError, ValueError, TypeError, AttributeError):
        fail('CONTEXT_UNVERIFIED', 'Antigravity did not retain verifiable review input delivery.')
    if delivered != set(files):
        fail('CONTEXT_UNVERIFIED', 'Antigravity did not receive every approved review input completely.')
    return remaining, {
        'mode': 'files',
        'parts': len(files),
        'bytes': sum(len(p['data']) for p in files.values()),
        'sha256': digest(b''.join(p['data'] for p in files.values())),
    }
