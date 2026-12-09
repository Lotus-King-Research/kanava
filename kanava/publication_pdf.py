"""Bounded local PDF renderer with parent-death termination and no network access."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from .cli import Cli
from .errors import KanavaError, fail

SOURCE_AT_IMPORT = Path(__file__).read_bytes()
SCRIPT = Path(__file__).with_suffix('.mjs')
SCRIPT_AT_IMPORT = SCRIPT.read_bytes()


def render(html: bytes):
    executable = shutil.which('node')
    if executable is None:
        fail('RENDERER_UNAVAILABLE', 'PDF publication requires Node.js and the installed Chromium renderer.')
    with TemporaryDirectory(prefix='kanava-publication-') as folder:
        root = Path(folder)
        source, output = root / 'document.html', root / 'document.pdf'
        source.write_bytes(html)
        # Keep dependency resolution anchored to the installed package.
        # A running process must not execute changed adapter code under an older renderer identity.
        if SCRIPT.read_bytes() != SCRIPT_AT_IMPORT:
            fail(
                'RENDERER_CHANGED',
                'The PDF renderer changed while Kanava was running. Restart before rendering.',
            )
        spec = root / 'command.json'
        spec.write_text(
            json.dumps(
                {'command': [executable, str(SCRIPT), str(source), str(output)], 'parent_pid': os.getpid()}
            )
        )
        process = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name('cli_host.py')), str(spec)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        try:
            stdout, stderr = process.communicate(timeout=150)
        except subprocess.TimeoutExpired:
            Cli.stop(process)
            fail(
                'RENDERER_TIMEOUT',
                'The PDF renderer exceeded its time limit. No partial publication was saved.',
            )
        finally:
            Cli.stop(process)
        if process.returncode:
            detail = stderr.decode('utf-8', 'replace')
            if "Executable doesn't exist" in detail or 'Cannot find package' in detail:
                fail(
                    'RENDERER_UNAVAILABLE',
                    'Install the local PDF renderer with npm ci and npx playwright install chromium.',
                )
            raise KanavaError(
                'RENDERER_FAILED',
                'The local PDF renderer could not finish. No partial publication was saved.',
            )
        try:
            metadata = json.loads(stdout)
            if isinstance(metadata.get('oversized_pair'), int):
                passage = metadata['oversized_pair']
                fail(
                    'PUBLICATION_PAIR_TOO_TALL',
                    f'Passage {passage} cannot fit on one PDF page. '
                    'Increase the paper size or reduce the text size or spacing.',
                )
            content = output.read_bytes()
        except (OSError, ValueError):
            fail(
                'RENDERER_FAILED', 'The PDF renderer did not return a complete artifact and engine identity.'
            )
        if (
            not content.startswith(b'%PDF-')
            or b'%%EOF' not in content[-1024:]
            or metadata.get('engine') != 'Chromium'
        ):
            fail('RENDERER_FAILED', 'The PDF renderer returned incomplete output.')
        return content, metadata
