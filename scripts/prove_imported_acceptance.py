(
    """Browser-free evidence for accepting imported English, read only through the supported local API.\n"""
    "\n"
    "    snapshot  BASE_URL EDITION_ID OUTPUT.json   exact English, marks, source objects and mappings, "
    "before a run\n"
    "    report    BASE_URL EDITION_ID BEFORE.json OUTPUT.json   compare after a run; model calls and token "
    "usage\n"
    "\n"
    "Run it against an isolated local library (``kanava --library NEW_DIR``). It never writes to the library."
)

import hashlib
import json
import sys

import httpx

HEADERS = {'X-Kanava-Client': 'agent-cli'}


def sha(value):
    return hashlib.sha256(value.encode('utf-8') if isinstance(value, str) else value).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def get(client, path):
    response = client.get('/api' + path, headers=HEADERS)
    response.raise_for_status()
    return response.json()


def passages(client, edition_id, total):
    rows = []
    for segment_id in range(1, total + 1):
        state = get(client, f'/editions/{edition_id}/segments/{segment_id}')
        draft, head, segment = state['draft'], state['head'], state['segment']
        content = segment.get('source_content') or {}
        rows.append(
            {
                'segment_id': segment_id,
                'source_sha256': segment['source_sha256'],
                'source_kind': content.get('kind', 'text'),
                'external_pair_id': content.get('external_pair_id'),
                'source_content_sha256': sha(canonical(content)) if content else None,
                'draft_text': draft['text'] if draft else None,
                'draft_marks': draft['marks'] if draft else None,
                'head': None
                if head is None
                else {
                    'revision': head['revision'],
                    'origin': head['origin'],
                    'request_id': head['request_id'],
                    'attempt_id': head['attempt_id'],
                    'target_text': head['target_text'],
                    'alignment_groups': len(head['alignment']),
                    'kinds': sorted({group['kind'] for group in head['alignment']}),
                    'draft_matches_head': bool(
                        draft
                        and draft['text'] == head['target_text']
                        and draft['alignment_valid']
                        and draft['alignment'] == head['alignment']
                        and draft['source_token_snapshot_id'] == head['source_token_snapshot_id']
                    ),
                },
                'marks_now': state['marks'],
                'ready': state['ready'],
                'validation_findings': len(state.get('validation_findings') or []),
                'terminology_findings': len(state.get('terminology_findings') or []),
            }
        )
    return rows


def notes(client, project_id):
    (
        """Imported notes keep their importer attribution, identity, state and exact body. Native notes an """
        "editor adds\n"
        "later are not imported notes, so they never count here."
    )
    return sorted(
        [
            item['annotation_id'],
            item.get('actor'),
            item.get('imported_note_id'),
            item.get('state'),
            sha(item.get('body') or ''),
        ]
        for item in get(client, f'/projects/{project_id}/annotations')
        if item.get('imported_note_id') is not None
    )


def snapshot(base_url, edition_id, output):
    with httpx.Client(base_url=base_url, timeout=120) as client:
        status = get(client, f'/editions/{edition_id}/imported-acceptance')
        package_id = status['package']['package_id']
        package = get(client, f'/completed-packages/{package_id}')
        export = client.get(f'/api/completed-packages/{package_id}/export', headers=HEADERS)
        export.raise_for_status()
        value = {
            'edition_id': edition_id,
            'project_id': status['project_id'],
            'status': status,
            'package_id': package_id,
            'mappings': package['mappings'],
            'export_sha256': sha(canonical(export.json())),
            'notes': notes(client, status['project_id']),
            'passages': passages(client, edition_id, status['total']),
        }
    with open(output, 'w', encoding='utf-8') as handle:
        json.dump(value, handle, ensure_ascii=False)
    return value


def report(base_url, edition_id, before_path, output):
    with open(before_path, encoding='utf-8') as handle:
        before = json.load(handle)
    with httpx.Client(base_url=base_url, timeout=300) as client:
        status = get(client, f'/editions/{edition_id}/imported-acceptance')
        package_id = status['package']['package_id']
        package = get(client, f'/completed-packages/{package_id}')
        export = client.get(f'/api/completed-packages/{package_id}/export', headers=HEADERS)
        export.raise_for_status()
        after = passages(client, edition_id, status['total'])
        after_notes = notes(client, status['project_id'])
        workflow = get(client, f"/projects/{status['project_id']}/translation-workflow")
        jobs = get(client, f"/projects/{status['project_id']}/jobs")
        usage, items, offset = None, [], 0
        while offset is not None:  # The ledger pages its executions, at most 100 at a time.
            usage = get(client, f"/projects/{status['project_id']}/token-usage?offset={offset}&limit=100")
            items += usage['items']
            offset = usage['next_offset']
        details = [
            detail
            for detail in (get(client, f"/jobs/{job['id']}") for job in jobs if job['kind'] == 'alignment')
            if json.loads(detail['job']['payload']).get('imported_acceptance')
        ]
    payload = {m['segment_id']: m['payload_sha256'] for m in before['mappings']}
    english_identical, marks_identical, accepted = [], [], []
    for old, new in zip(before['passages'], after, strict=True):
        text = new['head']['target_text'] if new['head'] else new['draft_text']
        english_identical.append(text == old['draft_text'] and sha(text) == payload[new['segment_id']])
        marks_identical.append(new['marks_now'] == old['draft_marks'])
        if new['head']:
            accepted.append(new)

    def objects(rows):
        return [
            (
                r['segment_id'],
                r['source_sha256'],
                r['source_kind'],
                r['external_pair_id'],
                r['source_content_sha256'],
            )
            for r in rows
        ]

    kinds = {}
    for row in after:
        kinds[row['source_kind']] = kinds.get(row['source_kind'], 0) + 1
    steps = [step for detail in details for step in detail['steps']]
    calls = [
        {'key': step['key'], 'state': step['state'], 'attempts': len(step['attempt_ids'])} for step in steps
    ]
    # A per-passage alignment an editor asked for is not part of these runs.
    requests = {step['request_id'] for step in steps}
    items = [item for item in items if item['operation'] == 'alignment' and item['request_id'] in requests]
    fields = (
        'input_tokens',
        'cached_input_tokens',
        'uncached_input_tokens',
        'output_tokens',
        'reasoning_output_tokens',
    )
    tokens = {field: sum(item['tokens'][field] or 0 for item in items) for field in fields}
    coverage = {}
    for item in items:
        coverage[item['usage_status']] = coverage.get(item['usage_status'], 0) + 1
    edition = next(e for e in workflow['editions'] if e['translation_edition_id'] == edition_id)
    value = {
        'edition_id': edition_id,
        'project_id': status['project_id'],
        'package': status['package'],
        'passages': status['total'],
        'accepted': status['accepted'],
        'accepted_unchanged': status['accepted_unchanged'],
        'left_as_drafts': status['total'] - status['accepted'],
        'drafts': {
            'failed': status['failures'],
            'changed_after_import': status['changed_passages'],
            'empty': status['empty'],
            'pending': status['pending'],
        },
        'english_byte_identical': all(english_identical),
        'english_mismatches': [
            r['segment_id'] for r, ok in zip(after, english_identical, strict=True) if not ok
        ],
        'marks_identical': all(marks_identical),
        'source_objects_and_pair_ids_identical': objects(before['passages']) == objects(after),
        'pair_mappings_identical': before['mappings'] == package['mappings'],
        'source_kinds': kinds,
        'original_export_identical': sha(canonical(export.json())) == before['export_sha256'],
        'imported_notes': {
            'count': len(after_notes),
            'actors': sorted({n[1] for n in after_notes}),
            'identical_to_before': after_notes == before['notes'] if 'notes' in before else None,
            'note_ids_match_package': sorted(n[2] for n in after_notes)
            == sorted(m['note_id'] for m in package.get('note_mappings', package.get('notes', []))),
        },
        'heads': {
            'origins': sorted({r['head']['origin'] for r in accepted}),
            'native_ai_translation_ids': sum(
                1 for r in accepted if r['head']['request_id'] or r['head']['attempt_id']
            ),
            'draft_matches_head': sum(1 for r in accepted if r['head']['draft_matches_head']),
            'alignment_kinds': sorted({k for r in accepted for k in r['head']['kinds']}),
            'validation_findings': sum(r['validation_findings'] for r in accepted),
            'terminology_findings': sum(r['terminology_findings'] for r in accepted),
        },
        'ready': {
            'human_ready_marked': sum(1 for r in after if r['ready']),
            'possible_for_passages': sum(1 for r in accepted if r['head']['draft_matches_head']),
        },
        'workflow': {
            'state': workflow['state'],
            'translated': edition['translated'],
            'reviewed': edition['reviewed'],
            'structurally_valid': edition['structurally_valid'],
            'phonetics': edition['phonetics'],
            'uncommitted_drafts': edition['uncommitted_drafts'],
            'blockers': sorted({b['code'] for b in workflow['blockers']}),
        },
        'jobs': [{'kind': job['kind'], 'state': job['state']} for job in jobs],
        'model_calls': {
            'executions': len(items),
            'batch_steps': sum(1 for c in calls if ':batch:' in c['key']),
            'single_passage_steps': sum(1 for c in calls if ':batch:' not in c['key']),
            'attempts': sum(c['attempts'] for c in calls),
            'models': sorted({i['model'] for i in items}),
            'reasoning': sorted({i['reasoning'] for i in items}),
            'usage_coverage': coverage,
            'tokens': tokens,
        },
        'runs': [
            {
                'job_id': d['job']['id'],
                'state': d['job']['state'],
                'created_at': d['job']['created_at'],
                'updated_at': d['job']['updated_at'],
                'stage': (d['run'] or {}).get('current_stage'),
                # Alignment time: first model step to the last step's settlement (a queued run waits its
                # turn).
                'first_step_at': min((s['created_at'] for s in d['steps']), default=None),
                'last_step_at': max((s['updated_at'] for s in d['steps']), default=None),
            }
            for d in details
        ],
        'steps': calls,
    }
    with open(output, 'w', encoding='utf-8') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=1)
    return value


if __name__ == '__main__':
    command, *args = sys.argv[1:]
    result = snapshot(*args) if command == 'snapshot' else report(*args)
    summary = {k: v for k, v in result.items() if k not in {'passages', 'mappings', 'steps'}}
    print(
        json.dumps(
            summary
            if command == 'report'
            else {'passages': len(result['passages']), 'status': result['status']},
            ensure_ascii=False,
        )[:4000]
    )
