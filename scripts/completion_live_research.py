"""Explicit live CLI acceptance on a separate library; never a default test."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from kanava.api import Services
from kanava.backups import audit_database
from kanava.contracts import ExecutionProfile, ResearchInput
from kanava.integrity import digest
from scripts.completion_reference import fingerprint, retained_state


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--original', type=Path, required=True)
    parser.add_argument('--library-copy', type=Path, required=True)
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('--allow-cli', action='store_true')
    parser.add_argument(
        '--resume-blocked',
        action='store_true',
        help='Explicitly resume the retained blocked check; automatic retries remain disabled.',
    )
    args = parser.parse_args()
    original, copy = args.original.resolve(), args.library_copy.resolve()
    if (
        not args.allow_cli
        or original == copy
        or copy.is_relative_to(original)
        or original.is_relative_to(copy)
    ):
        raise SystemExit('Explicit CLI authorization and a separate complete library copy are required.')
    if not (copy / 'kanava.sqlite3').exists() or args.evidence.resolve().is_relative_to(original):
        raise SystemExit('Prepare a complete library copy and an independent evidence path first.')
    before = fingerprint(original)
    s, results = Services(copy), []
    r = s.workspace.repo
    baseline = retained_state(s)
    profile = ExecutionProfile(timeout_seconds=300, retry_limit=0)
    with r.transaction() as db:
        if db.execute("SELECT 1 FROM jobs WHERE state IN ('queued','running')").fetchone():
            raise SystemExit('The copy must have no unrelated queued/running jobs.')
        project = r.entities(db, 'project')[0]
        editions = r.entities(db, 'translation_edition', project['project_id'])
        # The reference library's editions keep the purpose they were made with; later ones have none.
        edition = next((e for e in editions if e.get('purpose') == 'close'), editions[0])
        _, version = r.setting(db, 'global', 'execution', {})
        r.save_setting(db, 'global', 'execution', profile.model_dump(), version)
    preflight = s.pipeline.cli.preflight(profile)
    report = {
        'copy_only': True,
        'preflight': {k: v for k, v in preflight.items() if k != 'model_metadata'},
        'actions': results,
        'human_reviews_created': 0,
        'ready_marks_created': 0,
        'limits': [
            'AI explanations and suggestions are not human semantic approval.',
            'Effective model/reasoning identity is not independently reported by this CLI.',
        ],
    }
    cases = [
        ('keyword', 88, 'source'),
        ('lookup_word', 88, 'source'),
        ('explain_grammar', 113, 'source'),
        ('suggest_translation', 88, 'target'),
        ('find_examples', 88, 'source'),
    ]
    for action, segment_id, side in cases:
        with r.connection() as db:
            head = s.workspace.head(db, edition['translation_edition_id'], segment_id)
            draft = s.workspace.draft(db, edition['translation_edition_id'], segment_id)
            segment = s.workspace.segment(db, edition['text_version_id'], segment_id)
            text = (
                segment.source_text if side == 'source' else draft['text'] if draft else head['target_text']
            )
        selected = 'the seven aspects of Vairocana' if side == 'target' else text
        start = text.index(selected)
        request = ResearchInput(
            operation_id='completion-live-' + action,
            action=action,
            translation_edition_id=edition['translation_edition_id'],
            segment_id=segment_id,
            side=side,
            start=start,
            end=start + len(selected),
            selected_text=selected,
            base_text_sha256=digest(text),
            expected_revision=head['revision'],
            expected_draft_sequence=draft['sequence'] if draft else 0,
        )
        prepared = s.research.prepare(project['project_id'], request)
        print('Prepared live action:', action, prepared['request_id'], flush=True)
        if prepared['job_id']:
            status = s.pipeline.detail(prepared['job_id'])
            if status['job']['state'] == 'blocked' and args.resume_blocked:
                s.pipeline.control(prepared['job_id'], 'resume')
                status = s.pipeline.detail(prepared['job_id'])
                print('Resumed the retained request explicitly:', prepared['request_id'], flush=True)
            if status['job']['state'] == 'queued':
                s.pipeline.run_next()
            status = s.pipeline.detail(prepared['job_id'])
            if status['job']['state'] != 'completed':
                results.append(
                    {'action': action, 'state': status['job']['state'], 'error': status['job']['error']}
                )
                report['protected_work_unchanged'] = retained_state(s) == baseline
                report['original_library_files_unchanged'] = fingerprint(original) == before
                report['completed_model_calls'] = sum(item.get('execution') is not None for item in results)
                report['retained_attempt_ids'] = [
                    attempt for step in status['steps'] for attempt in step['attempt_ids']
                ]
                report['automatic_retries'] = profile.retry_limit
                args.evidence.parent.mkdir(parents=True, exist_ok=True)
                args.evidence.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
                raise RuntimeError(status)
        item = next(
            v for v in s.research.list(project['project_id']) if v['request_id'] == prepared['request_id']
        )
        detail = s.research.detail(item['result_id'])
        with r.connection() as db:
            result = detail['result']
            context = r.document(db, result['context_ref'])
            execution = r.document(db, result['execution_ref']) if result['execution_ref'] else None
            source = s.workspace.version(db, edition['text_version_id'])
            assert context['whole_source']['source_text'] == source.source_text
            assert all(p['state'] == 'pending' for p in detail['proposals'])
        results.append(
            {
                'action': action,
                'state': 'completed',
                'request_id': prepared['request_id'],
                'result_id': item['result_id'],
                'selection': detail['selection'],
                'source_scalars': len(source.source_text),
                'source_sha256': source.source_sha256,
                'whole_source_retained': True,
                'reference_kinds': sorted({ref['kind'] for ref in detail['references']}),
                'execution': {
                    key: execution[key]
                    for key in (
                        'attempt_id',
                        'transport',
                        'requested_model',
                        'requested_reasoning',
                        'effective_model',
                        'effective_reasoning',
                        'context_verified',
                        'status',
                    )
                }
                if execution
                else None,
                'response': result['response'],
                'pending_proposals': detail['proposals'],
            }
        )
        report['protected_work_unchanged'] = retained_state(s) == baseline
        report['original_library_files_unchanged'] = fingerprint(original) == before
        assert report['protected_work_unchanged'] and report['original_library_files_unchanged']
        args.evidence.parent.mkdir(parents=True, exist_ok=True)
        args.evidence.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        print('Completed live action:', action, flush=True)
    report['audit'] = audit_database(r.path)
    report['live_model_calls'] = sum(value['execution'] is not None for value in results)
    args.evidence.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
