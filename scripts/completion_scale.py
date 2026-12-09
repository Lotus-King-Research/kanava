"""Explicit synthetic search/history acceptance corpus; no model workers."""

from __future__ import annotations

import argparse
import json
import platform
import time
from pathlib import Path

from kanava.api import Services
from kanava.contracts import DraftSave
from scripts.scale_fixture import seed_scale


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--library', type=Path, required=True)
    parser.add_argument('--evidence', type=Path, required=True)
    args = parser.parse_args()
    if args.library.exists():
        raise SystemExit('Choose a new isolated fixture directory; existing libraries are never modified.')
    started = time.perf_counter()
    s = Services(args.library)
    p = seed_scale(s)
    pid, eid = p['project']['project_id'], p['editions'][0]['translation_edition_id']
    s.editor.on_saved = None
    with s.workspace.repo.transaction() as db:
        for segment in range(1, 20001):
            s.editor.save_in(
                db,
                eid,
                segment,
                DraftSave(
                    client_id='scale',
                    operation_id=f'scale-{segment}',
                    expected_sequence=0,
                    expected_parent_revision=0,
                    text=f'Retained scale translation {segment:05d}.',
                ),
            )
        for sequence in range(1, 2001):
            s.editor.save_in(
                db,
                eid,
                1,
                DraftSave(
                    client_id='scale',
                    operation_id=f'history-{sequence}',
                    expected_sequence=sequence,
                    expected_parent_revision=0,
                    text=f'Retained scale history {sequence:05d}.',
                ),
            )
    cold = time.perf_counter()
    s.memory.search('Retained scale', edition_id=eid)
    s.project_search.search(pid, 'Retained scale')
    indexed = time.perf_counter()
    results = {}
    checks = {
        'memory_broad_literal': lambda: s.memory.search('Retained scale', edition_id=eid),
        'memory_oldest_page': lambda: s.memory.search('Retained scale', edition_id=eid, offset=21990),
        'memory_rare_literal': lambda: s.memory.search('translation 19500', edition_id=eid),
        'project_broad_literal': lambda: s.project_search.search(pid, 'Retained scale', scope='target'),
        'project_rare_literal': lambda: s.project_search.search(pid, 'translation 19500', scope='target'),
        'corpus_rare_literal': lambda: s.memory.corpus('19500'),
    }
    for name, action in checks.items():
        samples = []
        for _ in range(3):
            before = time.perf_counter()
            result = action()
            samples.append((time.perf_counter() - before) * 1000)
        results[name] = {
            'milliseconds': samples,
            'returned': len(result['entries']),
            'matched': result.get('matched', result.get('matching_documents')),
        }
        print(name, results[name], flush=True)
    report = {
        'fixture': {**p['scale'], 'retained_translations': 22000, 'synthetic': True},
        'machine': {'platform': platform.platform(), 'processor': platform.processor()},
        'conditions': (
            'Warm local storage after explicit index construction; three serial trials per query; no model '
            'calls.'
        ),
        'fixture_seconds': cold - started,
        'initial_index_seconds': indexed - cold,
        'queries': results,
    }
    report['budgets_passed'] = all(max(value['milliseconds']) < 300 for value in results.values())
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(json.dumps(report, indent=2) + '\n')
    assert results['memory_broad_literal']['matched'] == 22000
    assert results['memory_oldest_page']['returned'] == 10
    assert results['project_broad_literal']['matched'] == 20000
    assert results['memory_rare_literal']['returned'] == 1
    assert report['budgets_passed'], 'A warm search exceeded the unchanged 300 ms acceptance budget.'


if __name__ == '__main__':
    main()
