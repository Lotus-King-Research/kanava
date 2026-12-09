#!/usr/bin/env python3
"""Bounded, isolated delivery proof for the pinned Tashi working package.

This does not review Tibetan, submit a four-part decision, change English, invoke a
model, or contact a running server. All native writes occur in temporary libraries.
Only the final JSON report survives; it contains identifiers, counts and hashes.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import sys
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

EXPECTED_SHA256 = '2da6e5810394340e3e1dac5aca790b5555ca0e208455e8ee17e6cc2f32810099'
EXPECTED_PAIRS = [f'BMD-{i:06d}' for i in range(1, 118)]
INITIAL_READING = 'Software delivery probe only; no substantive Tibetan reading performed.'
MAX_SAMPLE_CONTEXTS = 5
PAGE_LIMIT = 50


class ProofFailure(Exception):
    """A controlled failure code that cannot print private source or target prose."""


def require(condition, code):
    if not condition:
        raise ProofFailure(code)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False
    ).encode()


def fingerprint(value):
    return sha(encoded(value))


class AgentProbe:
    """Run the actual thin adapter against the actual in-process local API."""

    def __init__(self, client, request_directory):
        from kanava.agent_cli import AgentError, api_request
        from kanava.agent_review import execute

        self.client, self.directory = client, request_directory
        self.directory.mkdir()
        self.request, self.error, self.execute = api_request, AgentError, execute
        self.sequence = 0
        self.calls = Counter()
        self.receipts = {}
        self.requests = {}
        self.replay_operations = []

    def call(self, command, *, body=None, replay=False, **arguments):
        values = {'command': command, 'offset': 0, 'limit': PAGE_LIMIT, **arguments}
        if body is not None:
            self.sequence += 1
            body = dict(body)
            body.setdefault('operation_id', f'tashi-software-probe-{self.sequence:06d}')
            operation = body['operation_id']
            path = self.directory / (operation + '.json')
            data = encoded(body)
            if path.exists():
                require(path.read_bytes() == data, 'REQUEST_CHANGED_ON_RETRY')
            else:
                path.write_bytes(data)
            values['input'] = path
        args = SimpleNamespace(**values)
        result = self.execute(self.client, args, self.request, self.error)
        self.calls[command] += 1
        if body is not None:
            result_hash = fingerprint(result)
            if operation in self.receipts:
                require(self.receipts[operation] == result_hash, 'IDEMPOTENCY_RESULT_CHANGED')
            self.receipts[operation] = result_hash
            self.requests[operation] = values
            if replay and operation not in self.replay_operations:
                self.replay_operations.append(operation)
        return result

    def verify_receipts(self, client):
        self.client = client
        for operation, expected in self.receipts.items():
            receipt = self.request(client, 'GET', '/api/operations/' + operation)
            require(
                receipt['found'] and fingerprint(receipt['result']) == expected,
                'OPERATION_RECEIPT_NOT_RESTORED',
            )
        for operation in self.replay_operations:
            args = SimpleNamespace(**self.requests[operation])
            result = self.execute(client, args, self.request, self.error)
            self.calls['exact_receipt_replay'] += 1
            require(fingerprint(result) == self.receipts[operation], 'EXACT_RECEIPT_REPLAY_CHANGED')
        return {'receipts_verified': len(self.receipts), 'mutations_replayed': len(self.replay_operations)}


def api(client, method, path, **kwargs):
    from kanava.agent_cli import api_request

    return api_request(client, method, path, **kwargs)


def native_baseline(client, edition_id):
    rows = []
    for start in range(1, 118, 40):
        ids = list(range(start, min(start + 40, 118)))
        window = api(client, 'POST', f'/api/editions/{edition_id}/editing-window', json={'segment_ids': ids})
        require(
            [row['segment']['segment_id'] for row in window['rows']] == ids,
            'SOURCE_WINDOW_INVENTORY_MISMATCH',
        )
        require(all(not unit['ready'] for unit in window['units']), 'HUMAN_READY_WAS_CREATED')
        for row in window['rows']:
            source, draft = row['segment'], row['draft']
            require(draft is not None and row['head'] is None, 'ALL_INPUTS_MUST_REMAIN_UNACCEPTED_DRAFTS')
            require(draft['sequence'] == 1 and draft['base_revision'] == 0, 'ORIGINAL_DRAFT_BINDING_CHANGED')
            require(
                draft['alignment'] is None and not draft['alignment_valid'],
                'UNSUPPLIED_ALIGNMENT_WAS_INVENTED',
            )
            require(sha(source['source_text'].encode()) == source['source_sha256'], 'SOURCE_HASH_MISMATCH')
            require(sha(draft['text'].encode()) == draft['text_sha256'], 'DRAFT_HASH_MISMATCH')
            rows.append(
                {
                    'segment_id': source['segment_id'],
                    'source_sha256': source['source_sha256'],
                    'draft_sha256': draft['text_sha256'],
                    'segment_ref': fingerprint(source),
                    'draft_ref': fingerprint(draft),
                    'draft_sequence': draft['sequence'],
                    'revision': 0,
                    'type': source['type'],
                    'formatting': source['initial_formatting'],
                    'source_content': source.get('source_content', {}),
                }
            )
    require(len(rows) == 117, 'NATIVE_BASELINE_COUNT_MISMATCH')
    return rows


def native_counts(services):
    """Read-only audit supplements the supported API checks; it never writes state."""
    with services.workspace.repo.connection() as db:
        result = {
            table: db.execute('SELECT count(*) FROM ' + table).fetchone()[0]
            for table in ('drafts', 'heads', 'ready', 'revisions', 'jobs', 'proposal_state')
        }
        for kind in (
            'segment_review',
            'execution',
            'external_review_verification',
            'external_review_reading',
        ):
            result[kind] = db.execute('SELECT count(*) FROM records WHERE kind=?', (kind,)).fetchone()[0]
        for kind in ('review_run', 'external_review_context'):
            result[kind] = db.execute('SELECT count(*) FROM entities WHERE kind=?', (kind,)).fetchone()[0]
    require(result['drafts'] == 117, 'DRAFT_COUNT_CHANGED')
    require(
        all(
            result[key] == 0
            for key in (
                'heads',
                'ready',
                'revisions',
                'jobs',
                'proposal_state',
                'segment_review',
                'execution',
                'external_review_verification',
            )
        ),
        'SUBSTANTIVE_OR_PRODUCTION_WORK_CREATED',
    )
    return result


def inventory_pages(probe, run_id, command):
    offset, seen, pages, first = 0, [], 0, None
    while offset is not None:
        page = probe.call(command, run_id=run_id, offset=offset, limit=40)
        first = first or page
        require(page['offset'] == offset and page['total'] == 117, 'INVENTORY_PAGINATION_MISMATCH')
        seen.extend(page['items'])
        pages += 1
        next_offset = page['next_offset']
        require(
            next_offset is None or next_offset == offset + len(page['items']) > offset,
            'INVENTORY_PAGINATION_DID_NOT_ADVANCE',
        )
        require(pages <= 4, 'INVENTORY_PAGINATION_UNBOUNDED')
        offset = next_offset
    require([item['segment_id'] for item in seen] == list(range(1, 118)), 'INVENTORY_COVERAGE_NOT_EXACT')
    return first, seen, pages


def assert_unreviewed(status, inventory, baseline):
    require(
        status['counts']['expected'] == status['counts']['unreviewed'] == 117, 'UNREVIEWED_COVERAGE_CHANGED'
    )
    require(
        status['counts']['reviewed']
        == status['counts']['changed']
        == status['counts']['independently_verified']
        == 0,
        'REVIEW_OR_VERIFICATION_WAS_CREATED',
    )
    require(
        not status['full_coverage']
        and not status['all_segments_examined']
        and not status['current_output_independently_verified'],
        'SOFTWARE_DELIVERY_WAS_COUNTED_AS_REVIEW',
    )
    for item, original in zip(inventory, baseline, strict=True):
        binding = item['binding']
        require(
            item['input_kind'] == 'draft' and item['current_binding'] == item['binding_ref'],
            'FROZEN_DRAFT_BINDING_CHANGED',
        )
        require(
            binding['revision'] == 0 and binding['draft_sequence'] == 1 and binding['revision_ref'] is None,
            'DRAFT_INVENTORY_FABRICATED_ACCEPTANCE',
        )
        require(
            binding['draft_ref'] == original['draft_ref']
            and binding['segment_ref'] == original['segment_ref'],
            'INVENTORY_DOES_NOT_BIND_ORIGINAL_SOURCE_AND_DRAFT',
        )
        require(
            item['external_pair']['pair_id'] == EXPECTED_PAIRS[item['segment_id'] - 1],
            'EXTERNAL_PAIR_MAPPING_CHANGED',
        )


class DeliveredEvidence:
    def __init__(self):
        self.documents = {}
        self.images = {}

    def document(self, client, ref):
        if ref not in self.documents:
            require(bool(re.fullmatch(r'[0-9a-f]{64}', ref)), 'EVIDENCE_REFERENCE_IS_NOT_A_HASH')
            response = client.get('/api/artifacts/' + ref)
            require(
                response.status_code == 200 and sha(response.content) == ref,
                'EVIDENCE_ARTIFACT_UNAVAILABLE_OR_CHANGED',
            )
            self.documents[ref] = json.loads(response.content)
        return self.documents[ref]

    def image(self, client, content):
        from kanava.source_content import image_media

        if not content.get('image_available'):
            return
        ref = content['bytes_ref']
        require(bool(re.fullmatch(r'[0-9a-f]{64}', ref)), 'IMAGE_REFERENCE_IS_NOT_A_HASH')
        require(
            content['artifact_url'] == '/api/artifacts/' + ref, 'IMAGE_URL_IS_NOT_THE_NATIVE_ARTIFACT_ROUTE'
        )
        if ref in self.images:
            return
        response = client.get(content['artifact_url'])
        require(
            response.status_code == 200 and sha(response.content) == ref, 'IMAGE_BYTES_UNAVAILABLE_OR_CHANGED'
        )
        require(
            image_media(response.content) == content['media_type']
            and len(response.content) == content['byte_count'],
            'IMAGE_TYPE_OR_SIZE_MISMATCH',
        )
        require(response.headers.get('x-content-type-options') == 'nosniff', 'IMAGE_PREVIEW_HEADER_MISSING')
        self.images[ref] = {
            'sha256': ref,
            'byte_count': len(response.content),
            'media_type': content['media_type'],
            'bytes_received_and_hash_checked': True,
            'image_interpreted': False,
        }

    def page_all(self, probe, context_id, stage):
        offset, page_count, part_count, maximum_bytes = 0, 0, 0, 0
        fragments, delivered, kinds, total = {}, {}, Counter(), None
        while offset is not None:
            page = probe.call(
                'review-page',
                context_id=context_id,
                replay=offset == 0,
                body={'stage': stage, 'offset': offset, 'limit': PAGE_LIMIT},
            )
            require(
                page['offset'] == offset and page['page_bytes'] <= page['byte_limit'],
                'EVIDENCE_PAGE_BOUND_EXCEEDED',
            )
            require(page['supplied_not_consulted'] is True, 'DELIVERY_MISLABELLED_AS_CONSULTATION')
            total = page['total'] if total is None else total
            require(page['total'] == total, 'IMMUTABLE_PAGE_TOTAL_CHANGED')
            for item in page['items']:
                require(
                    stage != 'source' or item['source_first'], 'CURRENT_ENGLISH_OR_CONCLUSION_IN_SOURCE_STAGE'
                )
                require(
                    stage != 'source'
                    or item['kind']
                    not in {
                        'current_target',
                        'project_note',
                        'prior_review',
                        'imported_pair_mapping',
                        'imported_note_history',
                        'imported_project_evidence',
                    },
                    'PREVIOUS_CONCLUSION_IN_SOURCE_STAGE',
                )
                ref, reference_id = item['record_ref'], item['reference_id']
                document = self.document(probe.client, ref)
                if 'content' in item:
                    require(
                        item['part'] == item['parts'] == 1 and item['content'] == document,
                        'DELIVERED_CONTENT_DIFFERS_FROM_PINNED_ARTIFACT',
                    )
                    require(reference_id not in delivered, 'DUPLICATE_DELIVERED_EVIDENCE')
                    delivered[reference_id] = {'item': item, 'content': document}
                else:
                    require(item.get('encoding') == 'json-fragment', 'UNKNOWN_CONTEXT_FRAGMENT_ENCODING')
                    value = fragments.setdefault(
                        reference_id, {'ref': ref, 'parts': item['parts'], 'chunks': {}, 'item': item}
                    )
                    require(
                        value['ref'] == ref
                        and value['parts'] == item['parts']
                        and item['part'] not in value['chunks'],
                        'CONTEXT_FRAGMENT_IDENTITY_CHANGED',
                    )
                    value['chunks'][item['part']] = item['content_fragment']
                part_count += 1
            page_count += 1
            maximum_bytes = max(maximum_bytes, page['page_bytes'])
            next_offset = page['next_offset']
            require(
                next_offset is None or next_offset == offset + len(page['items']) > offset,
                'EVIDENCE_PAGINATION_DID_NOT_ADVANCE',
            )
            require(page_count <= 2000, 'EVIDENCE_PAGINATION_UNBOUNDED')
            offset = next_offset
        for reference_id, value in fragments.items():
            require(
                sorted(value['chunks']) == list(range(1, value['parts'] + 1)), 'EVIDENCE_FRAGMENT_MISSING'
            )
            joined = ''.join(value['chunks'][index] for index in range(1, value['parts'] + 1))
            content = json.loads(joined)
            require(
                content == self.documents[value['ref']] and fingerprint(content) == value['ref'],
                'REASSEMBLED_EVIDENCE_DIFFERS_FROM_PIN',
            )
            require(reference_id not in delivered, 'DUPLICATE_REASSEMBLED_EVIDENCE')
            delivered[reference_id] = {'item': value['item'], 'content': content}
        require(part_count == total, 'NOT_ALL_EVIDENCE_PARTS_DELIVERED')
        for value in delivered.values():
            item, content = value['item'], value['content']
            kinds[item['kind']] += 1
            if item['kind'] in {'source_image', 'note_asset'}:
                self.image(probe.client, content)
        summary = {
            'pages': page_count,
            'parts_delivered': part_count,
            'parts_expected': total,
            'evidence_items': len(delivered),
            'counts_by_kind': dict(sorted(kinds.items())),
            'largest_page_bytes': maximum_bytes,
            'complete_delivery': True,
            'consultation_asserted': False,
        }
        return summary, delivered


def choose_samples(baseline, notes):
    secondary = sorted(
        (sid, note['segment_id'], note.get('imported_note_id', ''), note['annotation_id'])
        for note in notes
        for sid in note.get('additional_segments', [])
    )
    require(secondary, 'TASHI_SECONDARY_NOTE_ATTACHMENT_NOT_FOUND')
    chosen_secondary = next((item for item in secondary if item[0] not in {1, 2, 117}), secondary[0])
    secondary_sid, primary_sid, _imported, annotation_id = chosen_secondary
    title = next(
        (
            row['segment_id']
            for row in baseline
            if 'title' in row['source_content'].get('role', '').lower() or row['formatting'] == 'h1'
        ),
        1,
    )
    closing = next(
        (
            row['segment_id']
            for row in reversed(baseline)
            if any(word in row['source_content'].get('role', '').lower() for word in ('closing', 'colophon'))
        ),
        117,
    )
    selected = list(dict.fromkeys([2, secondary_sid, title, closing, 1, 117]))[:MAX_SAMPLE_CONTEXTS]
    require({2, secondary_sid, title, closing} <= set(selected), 'REQUIRED_SAMPLE_OUTSIDE_BOUND')
    require(baseline[1]['source_content'].get('kind') == 'image', 'BMD_000002_IS_NOT_THE_PINNED_IMAGE_OBJECT')
    return sorted(selected), {
        'segment_id': secondary_sid,
        'primary_segment_id': primary_sid,
        'annotation_id': annotation_id,
    }


def prove(args, report):
    from fastapi.testclient import TestClient

    from kanava.api import create_app
    from kanava.completed_contracts import CompletedPackage
    from kanava.completed_validation import validate
    from kanava.file_backups import export_library, restore_library

    report['stage'] = 'input_identity'
    require(
        args.output.resolve() != args.tashi_package.resolve(), 'OUTPUT_MUST_NOT_REPLACE_THE_INPUT_PACKAGE'
    )
    require(
        bool(re.fullmatch(r'[0-9a-f]{64}', args.expected_sha256)), 'EXPECTED_SHA256_MUST_BE_LOWERCASE_HEX'
    )
    original_bytes = args.tashi_package.read_bytes()
    original_sha = sha(original_bytes)
    require(original_sha == args.expected_sha256, 'PINNED_TASHI_PACKAGE_SHA256_MISMATCH')
    package = json.loads(original_bytes)
    require(package['manifest'].get('adapter') == 'tashi-v1', 'ONLY_TASHI_V1_IS_ALLOWED')
    require(package['manifest']['pair_ids'] == EXPECTED_PAIRS, 'TASHI_PAIR_INVENTORY_MISMATCH')
    checked = validate(CompletedPackage.model_validate(package))
    require(
        [pair['id'] for pair in checked['pairs']] == EXPECTED_PAIRS,
        'NATIVE_TASHI_EXTRACTION_INVENTORY_MISMATCH',
    )
    # Independently bind source projections to the named source map, including the
    # intentional empty transcription of the image-only BMD-000002 object.
    source_map_file = next(
        (item for item in package['files'] if item['path'] == 'paired/SOURCE-MAP.json'), None
    )
    require(source_map_file is not None, 'PINNED_TASHI_SOURCE_MAP_MISSING')
    source_map_bytes = base64.b64decode(source_map_file['data'], validate=True)
    require(sha(source_map_bytes) == source_map_file['sha256'], 'TASHI_SOURCE_MAP_HASH_MISMATCH')
    source_map = json.loads(source_map_bytes)
    require(
        [pair['pair'] for pair in source_map['pairs']] == EXPECTED_PAIRS, 'TASHI_SOURCE_MAP_ORDER_CHANGED'
    )
    expected_source = [
        sha(('' if pair['pair'] == 'BMD-000002' else pair['source_projection']).encode())
        for pair in source_map['pairs']
    ]
    expected_target = [sha(pair['target']['text'].encode()) for pair in checked['pairs']]
    report['input'] = {
        'filename': args.tashi_package.name,
        'file_sha256': original_sha,
        'bytes': len(original_bytes),
        'adapter': 'tashi-v1',
        'source_revision': package['manifest']['source_revision'],
        'segments': 117,
        'source_map_sha256': source_map_file['sha256'],
    }
    started = datetime.now(UTC).isoformat(timespec='seconds')
    process_id = os.getpid()
    identity = f'software-delivery-probe-pid-{process_id}'
    execution_id = f'python-pid-{process_id}-' + started.replace(':', '').replace('+', '-')
    report['execution'] = {
        'script_sha256': sha(Path(__file__).read_bytes()),
        'process_id': process_id,
        'python_version': sys.version.split()[0],
        'executable': sys.executable,
        'started_at': started,
        'model': None,
        'human_review_performed': False,
    }
    with tempfile.TemporaryDirectory(prefix='kanava-tashi-external-review-proof-') as temporary:
        root = Path(temporary)
        library = root / 'original-library'
        app = create_app(library, enable_workers=False, allowed_hosts=['testserver'])
        with TestClient(app, headers={'X-Kanava-Client': 'agent-cli'}) as client:
            require(
                Path(api(client, 'GET', '/api/health')['library']).resolve() == library.resolve(),
                'ISOLATION_BOUNDARY_MISMATCH',
            )
            report['stage'] = 'isolated_native_import'
            imported = api(
                client,
                'POST',
                '/api/completed-packages/import',
                json={'operation_id': 'tashi-software-probe-import', 'package': package},
            )
            require(
                imported['pairs'] == 117
                and [item['pair_id'] for item in imported['mappings']] == EXPECTED_PAIRS,
                'IMPORTED_TASHI_INVENTORY_CHANGED',
            )
            edition_id, project_id = imported['edition_id'], imported['project_id']
            baseline = native_baseline(client, edition_id)
            require(
                [row['source_sha256'] for row in baseline] == expected_source,
                'IMPORTED_SOURCE_PROJECTION_CHANGED',
            )
            require(
                [row['draft_sha256'] for row in baseline] == expected_target,
                'IMPORTED_ENGLISH_PAYLOAD_CHANGED',
            )
            notes = api(client, 'GET', f'/api/projects/{project_id}/annotations')
            selected, secondary = choose_samples(baseline, notes)
            probe = AgentProbe(client, root / 'native-operation-inputs')
            report['stage'] = 'draft_run_and_inventory'
            started_run = probe.call(
                'review-start',
                project_id=project_id,
                replay=True,
                body={
                    'translation_edition_id': edition_id,
                    'expected_text_version_id': imported['text_version_id'],
                    'label': 'Tashi software delivery probe — no substantive text review',
                    'lead_reviewer_id': identity,
                    'checker_ids': [],
                    'adjudicator_ids': [],
                    'edit_authority': 'review_only',
                    'expected_segment_count': 117,
                },
            )
            run_id = started_run['run_id']
            session = probe.call(
                'review-session',
                run_id=run_id,
                replay=True,
                body={
                    'reviewer_id': identity,
                    'external_session_id': execution_id,
                    'tool': 'scripts/external_review_proof.py (Python process)',
                    'model': None,
                    'execution_evidence': (
                        f'{INITIAL_READING} Process ID {process_id}; Python {sys.version.split()[0]}; '
                        f'started {started}. This deterministic script invokes no model and '
                        'asserts no human review.'
                    ),
                },
            )
            status, inventory, status_pages = inventory_pages(probe, run_id, 'review-status')
            assert_unreviewed(status, inventory, baseline)
            fixed_source = api(client, 'GET', '/api/artifacts/' + inventory[0]['binding']['source_ref'])
            require(
                sha(fixed_source['source_text'].encode()) == fixed_source['source_sha256'],
                'FIXED_WHOLE_SOURCE_HASH_CHANGED',
            )
            report['input']['fixed_source_sha256'] = fixed_source['source_sha256']
            qc, qc_items, qc_pages = inventory_pages(probe, run_id, 'review-terminology')
            require(
                qc['input_kinds'] == {'draft': 117, 'accepted_revision': 0, 'untranslated': 0},
                'TERMINOLOGY_EXCLUDED_WORKING_DRAFTS',
            )
            require(
                not qc['alignment_aware_qc_complete']
                and not qc['historical_revisions_counted_as_independent_usages'],
                'TERMINOLOGY_COMPLETENESS_MISREPORTED',
            )
            require(
                all(
                    item['alignment_state'] == 'missing'
                    and item['lexical_verdict'] == 'not_checked'
                    and any(finding['code'] == 'ALIGNMENT_INCOMPLETE' for finding in item['findings'])
                    for item in qc_items
                ),
                'MISSING_ALIGNMENT_WAS_A_LEXICAL_VERDICT',
            )
            for item, original in zip(qc_items, baseline, strict=True):
                require(
                    sha(item['source_text'].encode()) == original['source_sha256']
                    and sha(item['target_text'].encode()) == original['draft_sha256']
                    and item['binding']['draft_ref'] == original['draft_ref'],
                    'TERMINOLOGY_USED_A_DIFFERENT_TEXT_VERSION',
                )
            report['inventory'] = {
                'expected': 117,
                'all_bound_to_original_drafts': True,
                'accepted_revisions': 0,
                'status_pages': status_pages,
                'counts': status['counts'],
                'inventory_ref': started_run['inventory_ref'],
                'source_hash_inventory_sha256': fingerprint(expected_source),
                'draft_hash_inventory_sha256': fingerprint(expected_target),
                'native_baseline_sha256': fingerprint(baseline),
            }
            report['terminology'] = {
                'pages': qc_pages,
                'segments': len(qc_items),
                'selection': qc['selection'],
                'input_kinds': qc['input_kinds'],
                'alignment_incomplete': len(qc_items),
                'alignment_aware_qc_complete': False,
                'lexical_verdicts_asserted': 0,
                'not_checked': qc['not_checked'],
            }
            report['run'] = {
                'run_id': run_id,
                'session_id': session['session_id'],
                'reviewer_id': identity,
                'edit_authority': 'review_only',
                'identity_assurance': session['identity_assurance'],
                'model': None,
            }
            evidence = DeliveredEvidence()
            samples, contexts = [], []
            for sid in selected:
                report['stage'] = f'bounded_context_delivery_{sid}'
                entry = inventory[sid - 1]
                context = probe.call(
                    'review-context',
                    run_id=run_id,
                    segment_id=sid,
                    replay=True,
                    body={
                        'session_id': session['session_id'],
                        'expected_binding': entry['current_binding'],
                        'neighbor_radius': 1,
                    },
                )
                contexts.append(context)
                source_summary, source_items = evidence.page_all(probe, context['context_id'], 'source')
                reading = probe.call(
                    'review-reading',
                    context_id=context['context_id'],
                    replay=True,
                    body={'initial_analysis': INITIAL_READING, 'prior_exposure': 'both'},
                )
                require(
                    reading['initial_analysis'] == INITIAL_READING and reading['prior_exposure'] == 'both',
                    'SOFTWARE_READING_LABEL_CHANGED',
                )
                reveal_summary, reveal_items = evidence.page_all(probe, context['context_id'], 'reveal')
                require(
                    source_summary['parts_delivered'] == context['source_total']
                    and reveal_summary['parts_delivered'] == context['reveal_total'],
                    'CONTEXT_TOTAL_NOT_DELIVERED',
                )
                require(
                    f'source_{sid}' in source_items and f'target_{sid}' in reveal_items,
                    'SELECTED_SOURCE_OR_ENGLISH_NOT_DELIVERED',
                )
                if sid == 2:
                    require(
                        any(
                            value['item']['kind'] == 'source_image'
                            and value['content']['image_available']
                            and value['content']['attachment'].get('segment_id') == 2
                            for value in source_items.values()
                        ),
                        'IMAGE_OBJECT_NOT_AVAILABLE_IN_SOURCE_STAGE',
                    )
                if sid == secondary['segment_id']:
                    require(
                        any(
                            value['item']['kind'] == 'project_note'
                            and value['content']['annotation_id'] == secondary['annotation_id']
                            and any(
                                attachment['segment_id'] == sid and attachment['relation'] == 'secondary'
                                for attachment in value['content']['relevant_attachments']
                            )
                            for value in reveal_items.values()
                        ),
                        'SECONDARY_NOTE_ATTACHMENT_NOT_DELIVERED',
                    )
                # The display endpoint reads the same context without creating an
                # execution-delivery receipt. Its first page must agree exactly.
                display = api(
                    client, 'GET', f"/api/review-contexts/{context['context_id']}/evidence?offset=0&limit=1"
                )
                require(
                    display['context_ref'] == context['context_ref']
                    and not display['execution_delivery_receipt'],
                    'DISPLAY_AND_AGENT_EVIDENCE_DIVERGED',
                )
                original = baseline[sid - 1]
                samples.append(
                    {
                        'segment_id': sid,
                        'external_pair_id': EXPECTED_PAIRS[sid - 1],
                        'source_kind': original['source_content'].get('kind', 'text'),
                        'formatting': original['formatting'],
                        'source_sha256': original['source_sha256'],
                        'draft_sha256': original['draft_sha256'],
                        'context_id': context['context_id'],
                        'context_ref': context['context_ref'],
                        'initial_analysis': INITIAL_READING,
                        'source_delivery': source_summary,
                        'reveal_delivery': reveal_summary,
                        'secondary_attachment_checked': sid == secondary['segment_id'],
                        'four_part_review_submitted': False,
                        'correction_applied': False,
                    }
                )
            require(
                native_baseline(client, edition_id) == baseline, 'BASELINE_CHANGED_DURING_CONTEXT_DELIVERY'
            )
            before_restart = native_counts(app.state.services)
            require(
                before_restart['external_review_context']
                == before_restart['external_review_reading']
                == len(selected),
                'SOFTWARE_CONTEXT_COUNT_MISMATCH',
            )
            report['samples'] = samples
            report['delivery'] = {
                'sample_bound': MAX_SAMPLE_CONTEXTS,
                'sample_count': len(samples),
                'unique_artifact_pins_verified': len(evidence.documents),
                'image_payloads': list(evidence.images.values()),
                'image_bytes_received': sum(value['byte_count'] for value in evidence.images.values()),
                'source_or_image_interpretation_asserted': False,
            }
        report['stage'] = 'restart_and_receipt_replay'
        restarted_app = create_app(library, enable_workers=False, allowed_hosts=['testserver'])
        with TestClient(restarted_app, headers={'X-Kanava-Client': 'agent-cli'}) as restarted:
            restart_receipts = probe.verify_receipts(restarted)
            restarted_status, restarted_inventory, _ = inventory_pages(probe, run_id, 'review-status')
            assert_unreviewed(restarted_status, restarted_inventory, baseline)
            require(native_baseline(restarted, edition_id) == baseline, 'BASELINE_CHANGED_ON_RESTART')
            require(
                native_counts(restarted_app.state.services) == before_restart,
                'DOMAIN_COUNTS_CHANGED_ON_RECEIPT_REPLAY',
            )
        report['restart'] = {**restart_receipts, 'baseline_unchanged': True, 'counts_unchanged': True}
        report['stage'] = 'native_file_checkpoint_and_empty_restore'
        exported = export_library(library, root / 'checkpoint')
        require(not (root / 'restored-library').exists(), 'RESTORE_DESTINATION_NOT_EMPTY')
        restored = restore_library(root / 'checkpoint', root / 'restored-library')
        require(
            restored['library_id'] == exported['library_id'] and restored['counts'] == exported['counts'],
            'NATIVE_FILE_RESTORE_COUNTS_DIFFER',
        )
        restored_app = create_app(
            root / 'restored-library', enable_workers=False, allowed_hosts=['testserver']
        )
        with TestClient(restored_app, headers={'X-Kanava-Client': 'agent-cli'}) as recovered:
            restore_receipts = probe.verify_receipts(recovered)
            restored_status, restored_inventory, restored_pages = inventory_pages(
                probe, run_id, 'review-status'
            )
            assert_unreviewed(restored_status, restored_inventory, baseline)
            require(
                native_baseline(recovered, edition_id) == baseline,
                'BASELINE_CHANGED_ON_EMPTY_LIBRARY_RESTORE',
            )
            require(
                native_counts(restored_app.state.services) == before_restart,
                'DOMAIN_COUNTS_CHANGED_ON_RESTORE',
            )
            for context in contexts:
                retained = api(
                    recovered,
                    'GET',
                    f"/api/review-contexts/{context['context_id']}/evidence?offset=0&limit=1",
                )
                require(retained['context_ref'] == context['context_ref'], 'RETAINED_CONTEXT_NOT_RESTORED')
            for ref, expected in evidence.images.items():
                image = recovered.get('/api/artifacts/' + ref)
                require(
                    image.status_code == 200
                    and sha(image.content) == ref
                    and len(image.content) == expected['byte_count'],
                    'IMAGE_PAYLOAD_NOT_RESTORED',
                )
            report['final_counts'] = restored_status['counts']
        report['restore'] = {
            **restore_receipts,
            'mode': 'native individual-file export and new empty-library restore',
            'status_pages': restored_pages,
            'exported_files': exported['files'],
            'exported_counts': exported['counts'],
            'restored_counts': restored['counts'],
            'sample_contexts_retained': len(contexts),
            'image_payloads_rechecked': len(evidence.images),
            'baseline_unchanged': True,
        }
        report['native_counts'] = before_restart
        report['adapter_calls'] = dict(sorted(probe.calls.items()))
    require(sha(args.tashi_package.read_bytes()) == original_sha, 'ORIGINAL_INPUT_FILE_CHANGED_DURING_PROOF')
    report.update(
        status='passed',
        stage='complete',
        source_and_english_unchanged=True,
        original_package_unchanged=True,
        temporary_libraries_removed=True,
        completed_at=datetime.now(UTC).isoformat(timespec='seconds'),
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--tashi-package',
        type=Path,
        required=True,
        help='Exact authorized Tashi package JSON; read only at execution.',
    )
    parser.add_argument('--expected-sha256', default=EXPECTED_SHA256)
    parser.add_argument(
        '--output',
        type=Path,
        required=True,
        help='Concise JSON evidence; never a text review or full source export.',
    )
    args = parser.parse_args(argv)
    report = {
        'schema_version': 1,
        'proof': 'tashi_external_review_software_delivery',
        'status': 'running',
        'scope': (
            'isolated temporary libraries; actual pinned Tashi input; API and agent adapter exercised in '
            'process'
        ),
        'limitations': [
            'No substantive Tibetan reading or translation accuracy is asserted.',
            'No four-part review, correction, independent verification or human approval was submitted.',
            (
                'Artifact and image bytes were received and hash checked; consultation or image '
                'interpretation is not asserted.'
            ),
            'No production library, deployed server or network service was used.',
        ],
    }
    result = 0
    try:
        prove(args, report)
    except Exception as exc:
        # Native errors may carry quoted input in diagnostics. Keep the report and
        # terminal output limited to controlled stage and code, never private prose.
        code = str(exc) if isinstance(exc, ProofFailure) else getattr(exc, 'code', None)
        if code is None and isinstance(getattr(exc, 'payload', None), dict):
            code = exc.payload.get('code')
        report.update(
            status='failed', failure={'type': type(exc).__name__, 'code': code or 'PROOF_EXECUTION_FAILED'}
        )
        result = 1
    if args.output.resolve() == args.tashi_package.resolve():
        print('Proof failed: output must not replace the input package.', file=sys.stderr)
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary_output = args.output.with_name(args.output.name + '.pending')
    temporary_output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary_output.replace(args.output)
    print(
        json.dumps(
            {
                'status': report['status'],
                'stage': report.get('stage'),
                'output': str(args.output),
                'reviewed': report.get('final_counts', {}).get('reviewed'),
                'unreviewed': report.get('final_counts', {}).get('unreviewed'),
            },
            sort_keys=True,
        )
    )
    return result


if __name__ == '__main__':
    raise SystemExit(main())
