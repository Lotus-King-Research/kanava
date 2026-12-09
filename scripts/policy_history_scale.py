"""Extend the existing synthetic scale corpus with reviewed, policy-bound history.

Never accepts the owner's reference library as a seed. Every Ready/review event
created here belongs to the explicitly labeled synthetic fixture, not real work.
"""

from __future__ import annotations

import argparse
import json
import platform
import sqlite3
import time
from contextvars import copy_context
from pathlib import Path

from kanava.api import Services
from kanava.contracts import DraftCommit, DraftSave, PolicyInput, ReadyInput, ReviewResponse
from kanava.storage import AUDIT_ACTOR
from scripts.serve_test import seed


def copy_synthetic(source, target):
    if target.exists():
        raise SystemExit('Choose a new isolated fixture directory.')
    path = (source / 'kanava.sqlite3').resolve()
    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as original:
        marker = original.execute(
            "SELECT 1 FROM entities WHERE kind='project' "
            "AND json_extract(data,'$.title')='Long reading acceptance fixture' "
            "AND json_extract(data,'$.author')='Synthetic performance corpus'"
        ).fetchone()
        if not marker:
            raise SystemExit('The seed must be the explicitly synthetic completion_scale corpus.')
        target.mkdir(parents=True)
        with sqlite3.connect(target / 'kanava.sqlite3') as destination:
            original.backup(destination)
    return Services(target)


def seed_reviewed(s, revisions):
    s.editor.on_saved = s.editor.on_committed = s.policies.on_changed = None
    s.projects.on_tokenized = None
    p = seed(s, title='Reviewed history acceptance fixture', operation_id='reviewed-scale-fixture')
    eid = p['editions'][0]['translation_edition_id']
    entries = [
        {
            'entry_id': f'scale-term-{number}',
            'headword': f'ཆོས་{number:05d}',
            'preferred': f'Rendering {number}',
            'definition': 'Explicit synthetic policy definition.',
        }
        for number in range(1000)
    ]
    entries.append(
        {'entry_id': 'matching-term', 'headword': 'བོད་', 'preferred': 'Tibetan', 'mandatory': False}
    )
    s.policies.save(
        'scale-policy',
        PolicyInput(name='Synthetic policy scale', scope='global', entries=entries),
        'scale-policy',
    )
    with s.workspace.repo.connection() as db:
        pair = s.workspace.head(db, eid, 1)
    sequence, revision = 0, 1
    group = {
        'source_token_ids': [1, 3, 4],
        'target_token_ids': [1, 3, 5, 6],
        'kind': 'lexical',
        'reason': None,
        'transliteration_tag': None,
        'transliteration_profile_ref': None,
    }
    person = copy_context()
    person.run(AUDIT_ACTOR.set, 'local-user')
    for number in range(1, revisions + 1):
        draft = person.run(
            s.editor.save,
            eid,
            1,
            DraftSave(
                operation_id=f'reviewed-draft-{number}',
                client_id='synthetic-scale',
                expected_sequence=sequence,
                expected_parent_revision=revision,
                text=f'Reviewed scale {number:05d}.',
                source_token_snapshot_id=pair['source_token_snapshot_id'],
                alignment=[group],
            ),
        )
        accepted = person.run(
            s.editor.commit,
            eid,
            1,
            DraftCommit(
                operation_id=f'reviewed-commit-{number}',
                expected_sequence=draft['sequence'],
                expected_parent_revision=revision,
                reason='Explicit synthetic scale revision',
            ),
        )
        pair, sequence = accepted['revision'], accepted['draft']['sequence']
        revision = pair['revision']
        person.run(
            s.editor.review,
            pair['pair_revision_id'],
            ReviewResponse(outcome='pass', findings=[]),
            'human',
            operation_id=f'synthetic-review-{number}',
        )
        person.run(
            s.editor.ready,
            eid,
            1,
            ReadyInput(revision=revision, acknowledge_findings=True),
            f'synthetic-ready-{number}',
        )
        if number % 100 == 0:
            print('Synthetic reviewed revisions:', number, flush=True)
    return p, eid


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seed-from', type=Path, required=True)
    parser.add_argument('--library', type=Path, required=True)
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('--revisions', type=int, default=1000)
    args = parser.parse_args()
    if args.revisions < 1:
        raise SystemExit('At least one reviewed fixture revision is required.')
    start = time.perf_counter()
    s = copy_synthetic(args.seed_from, args.library)
    reviewed_project, reviewed_edition = seed_reviewed(s, args.revisions)
    with s.workspace.repo.connection() as db:
        long_edition = db.execute(
            "SELECT edition_id FROM memory_index WHERE target_text LIKE 'Retained scale%' LIMIT 1"
        ).fetchone()[0]
    policy = s.policies.context(long_edition)['effective']
    s.memory.search('Build the complete memory index')
    fixture_seconds = time.perf_counter() - start
    checks = [
        ('literal_with_other_ready_work', 'Retained scale', {'edition_id': long_edition}),
        ('policy_literal', 'Retained scale', {'edition_id': long_edition, 'policy': policy}),
        (
            'policy_oldest_page',
            'Retained scale',
            {'edition_id': long_edition, 'policy': policy, 'offset': 21990},
        ),
        (
            'policy_approximate',
            'Retaned scale',
            {'edition_id': long_edition, 'policy': policy, 'approximate': True},
        ),
        (
            'policy_approximate_oldest',
            'Retaned scale',
            {'edition_id': long_edition, 'policy': policy, 'approximate': True, 'offset': 21990},
        ),
        ('reviewed_history', 'Reviewed scale', {'edition_id': reviewed_edition, 'policy': policy}),
        (
            'reviewed_approximate',
            'Revewed scale',
            {'edition_id': reviewed_edition, 'policy': policy, 'approximate': True},
        ),
    ]
    results = {}
    for name, query, options in checks:
        before = time.perf_counter()
        first = s.memory.search(query, **options)
        initial_ms = (time.perf_counter() - before) * 1000
        samples = []
        for _ in range(3):
            before = time.perf_counter()
            result = s.memory.search(query, **options)
            samples.append((time.perf_counter() - before) * 1000)
            assert result == first
        results[name] = {
            'first_query_ms': initial_ms,
            'repeated_query_ms': samples,
            'matched': result['matched'],
            'returned': len(result['entries']),
            'candidate_limit_reached': result['candidate_limit_reached'],
            'ranking_scope': result['ranking_scope'],
        }
        if name == 'reviewed_history':
            assert result['entries'][0]['kind'] == 'pair_revision' and result['entries'][0]['ready']
            assert result['entries'][0]['reviewed'] and result['entries'][0]['was_ready']
        print(name, results[name], flush=True)
    with s.workspace.repo.connection() as db:
        counts = {
            'projects': db.execute("SELECT count(*) FROM entities WHERE kind='project'").fetchone()[0],
            'retained_translations': db.execute('SELECT count(*) FROM memory_index').fetchone()[0],
            'review_events': db.execute("SELECT count(*) FROM records WHERE kind='review'").fetchone()[0],
            'ready_events': db.execute("SELECT count(*) FROM events WHERE kind='ready.changed'").fetchone()[
                0
            ],
        }
    report = {
        'synthetic': True,
        'owner_library_accessed': False,
        'model_calls': 0,
        'fixture': {
            **counts,
            'policy_terms': len(policy['entries']),
            'reviewed_revisions': args.revisions,
            'source_passages': 20000,
            'retained_unready_history': 22000,
        },
        'machine': platform.platform(),
        'fixture_seconds': fixture_seconds,
        'queries': results,
        'conditions': (
            'Warm database/index. First-use and three repeated-query costs are recorded separately; no other '
            'verification process ran concurrently.'
        ),
        'cache_limits': {
            'compiled_snapshots': 4,
            'source_fingerprints_per_snapshot': 32768,
            'pure_similarity_results': 65536,
        },
        'limits': [
            'Similarity retrieval uses literal trigrams, not an exhaustive semantic corpus search.',
            'First-use policy/similarity computation is not hidden inside the repeated-query budget.',
            'All human-kind reviews and Ready events here are synthetic fixtures, not user approvals.',
        ],
        'warm_budgets_passed': all(max(value['repeated_query_ms']) < 300 for value in results.values()),
    }
    args.evidence.parent.mkdir(parents=True, exist_ok=True)
    args.evidence.write_text(json.dumps(report, indent=2) + '\n')
    assert results['policy_literal']['matched'] == 22000
    assert results['policy_oldest_page']['returned'] == 10
    assert results['reviewed_history']['matched'] == args.revisions * 3
    assert report['warm_budgets_passed'], 'A repeated query exceeded the 300 ms budget.'


if __name__ == '__main__':
    main()
