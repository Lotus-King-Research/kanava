import pytest
from fastapi.testclient import TestClient
from test_manual_review import checkpoint
from test_pipeline import FixtureCli
from test_research_memory import library as library

from kanava.api import Services, create_app
from kanava.batch_processing import BatchProcessing
from kanava.completion_contracts import ProjectManage
from kanava.contracts import DraftSave, ProjectCreate, TranslationIssue
from kanava.history_pages import HistoryPages
from kanava.pipeline import Pipeline
from kanava.storage import KANAVA_AUTOMATION, identity
from kanava.translation_versions import TranslationVersions


def configure(s, project, **auto_fix):
    s.management.update_project(
        project['project']['project_id'],
        ProjectManage(
            operation_id=identity(), expected_version=1, title='Passage under review', auto_fix=auto_fix
        ),
    )


def correction(fixture, pass_round=None):
    def transform(operation, candidate):
        if operation == 'translation':
            output = candidate.outputs[0]
            output.target_text = f'Corrected reading {len(fixture.calls)}.'
            output.alignment[0].target_spans[0].end = len(output.target_text)
        elif pass_round is not None and sum(kind == 'review' for kind, _ in fixture.calls) > pass_round:
            candidate.outcome = 'pass'
            candidate.findings = []
        return candidate

    fixture.transform_result = transform


@pytest.mark.parametrize(
    ('settings', 'pass_round', 'count', 'stage'),
    [
        ({'enabled': True}, 2, 2, 'fix_passed'),
        ({'enabled': True}, None, 3, 'fix_limit'),
        ({'enabled': True, 'rounds': 1}, None, 1, 'fix_limit'),
        ({'enabled': True, 'rounds': 5}, None, 5, 'fix_limit'),
    ],
)
def test_auto_fix_runs_bounded_corrections_and_fresh_reviews(library, settings, pass_round, count, stage):
    s, project, eid, _ = library
    configure(s, project, **settings)
    accepted = checkpoint(s, eid)
    fixture = FixtureCli(s)
    correction(fixture, pass_round)
    worker = Pipeline(s, fixture)
    assert worker.run_next()
    state = s.editor.state(eid, 1)
    assert state['fix']['state'] == 'queued'
    assert worker.run_next()
    assert not worker.run_next()
    state = s.editor.state(eid, 1)
    assert state['fix']['stage'] == stage and not state['ready']
    assert state['head']['revision'] == accepted['revision']['revision'] + count
    assert state['head']['origin'] == 'ai' and state['draft']['base_revision'] == state['head']['revision']
    versions = TranslationVersions(s).page(eid, 1, limit=2)['items']
    assert all(v['author'] == v['saved_by'] == KANAVA_AUTOMATION for v in versions)
    assert [op for op, _ in fixture.calls] == ['review'] + ['translation', 'review'] * count
    for (_, repair), (_, review) in zip(fixture.calls[1::2], fixture.calls[2::2], strict=True):
        assert repair['context']['repair']['findings']
        assert review['context']['pair']['target_text'].startswith('Corrected reading')
        assert review['context']['pair']['request_id'] == repair['request']['request_id']
    run = worker.detail(state['fix']['job_id'])['run']
    assert run['completed_segments'] == count


def test_manual_fix_is_idempotent_and_runs_one_round(library):
    s, _, eid, _ = library
    checkpoint(s, eid)
    fixture = FixtureCli(s)
    correction(fixture)
    worker = Pipeline(s, fixture)
    assert worker.run_next() and not worker.run_next()
    path = f'/api/editions/{eid}/segments/1'
    with TestClient(
        create_app(s.workspace.repo.directory, enable_workers=False),
        base_url="http://127.0.0.1",
        headers={"x-kanava-client": "test"},
    ) as client:
        state = client.get(path).json()
        payload = {
            'operation_id': 'fix-button',
            'review_event_id': state['fix']['review_event_id'],
            'expected_revision': state['head']['revision'],
            'expected_draft_sequence': state['draft']['sequence'],
        }
        response = client.post(path + '/fix', json=payload)
        assert response.status_code == 200, response.json()
        assert client.post(path + '/fix', json=payload).json() == response.json()
        assert worker.run_next() and not worker.run_next()
        assert client.get(path).json()['fix']['stage'] == 'fix_changes_requested'
        stale = client.post(path + '/fix', json={**payload, 'operation_id': 'stale-button'})
        assert stale.status_code == 409 and stale.json()['code'] == 'FIX_SUPERSEDED'
    assert [op for op, _ in fixture.calls] == ['review', 'translation', 'review']


def test_fix_resumes_at_the_review_after_a_provider_block(library):
    s, project, eid, _ = library
    configure(s, project, enabled=True)
    checkpoint(s, eid)
    fixture = FixtureCli(s)
    correction(fixture, pass_round=1)
    worker = Pipeline(s, fixture)
    assert worker.run_next()
    fixture.fail_operation = 'review'
    assert worker.run_next()
    blocked = s.editor.state(eid, 1)
    assert blocked['fix']['state'] == 'blocked'
    fixture.fail_operation = None
    Pipeline(s, fixture).control(blocked['fix']['job_id'], 'retry')
    assert Pipeline(s, fixture).run_next()
    complete = s.editor.state(eid, 1)
    assert complete['fix']['stage'] == 'fix_passed' and complete['head'] == blocked['head']
    assert [op for op, _ in fixture.calls] == ['review', 'translation', 'review', 'review']


def test_fix_leaves_a_concurrent_draft_untouched(library):
    s, project, eid, _ = library
    configure(s, project, enabled=True)
    accepted = checkpoint(s, eid)
    fixture = FixtureCli(s)
    correction(fixture)
    worker = Pipeline(s, fixture)
    assert worker.run_next()

    def edit(operation):
        assert operation == 'translation'
        old = accepted['draft']
        s.editor.save(
            eid,
            1,
            DraftSave(
                operation_id='during-fix',
                client_id='other-window',
                expected_sequence=old['sequence'],
                expected_parent_revision=old['base_revision'],
                text=old['text'],
                alignment=old['alignment'],
                marks=[{'start': 0, 'end': 6, 'kind': 'italic'}],
            ),
        )

    fixture.during_call = edit
    assert worker.run_next()
    current = s.editor.state(eid, 1)
    assert current['fix']['stage'] == 'fix_stopped'
    assert current['head'] == accepted['revision'] and current['draft']['marks'][0]['kind'] == 'italic'
    assert [op for op, _ in fixture.calls] == ['review', 'translation']


def test_auto_fix_cap_validated_at_project_creation(tmp_path):
    with TestClient(
        create_app(tmp_path, enable_workers=False),
        base_url="http://127.0.0.1",
        headers={"x-kanava-client": "test"},
    ) as client:
        path = '/api/projects'
        header = {'X-Operation-Id': 'project-auto-fix'}
        payload = {'title': 'New project', 'text': 'བོད་ ཡིག།', 'auto_process': False}
        for cap in (0, 6):
            assert (
                client.post(
                    path, headers=header, json={**payload, 'auto_fix': {'enabled': True, 'rounds': cap}}
                ).status_code
                == 422
            )
        response = client.post(path, headers=header, json={**payload, 'auto_fix': {'enabled': True}})
        assert response.status_code == 200, response.json()
        assert response.json()['project']['auto_fix'] == {'enabled': True, 'rounds': 3}


def test_enabling_auto_fix_queues_current_findings_without_resetting_an_exhausted_cycle(library):
    s, project, eid, _ = library
    checkpoint(s, eid)
    fixture = FixtureCli(s)
    correction(fixture)
    worker = Pipeline(s, fixture)
    assert worker.run_next() and not worker.run_next()
    configure(s, project, enabled=True, rounds=1)
    assert worker.run_next() and not worker.run_next()
    stopped = s.editor.state(eid, 1)['fix']
    assert stopped['stage'] == 'fix_limit'
    for version, enabled in [(2, False), (3, True)]:
        s.management.update_project(
            project['project']['project_id'],
            ProjectManage(
                operation_id=identity(),
                expected_version=version,
                title='Passage under review',
                auto_fix={'enabled': enabled, 'rounds': 1},
            ),
        )
    assert not worker.run_next()
    assert s.editor.state(eid, 1)['fix']['job_id'] == stopped['job_id']


@pytest.mark.parametrize('rounds', [1, 3])
def test_uncertain_reviews_use_the_project_cap_without_restarting_it(library, rounds):
    s, project, eid, _ = library
    configure(s, project, enabled=True, rounds=rounds)
    checkpoint(s, eid)
    fixture = FixtureCli(s)
    fixture.review_outcome = 'uncertain'
    correction(fixture)
    worker = Pipeline(s, fixture)
    assert worker.run_next() and worker.run_next()
    state = s.editor.state(eid, 1)
    assert state['fix']['stage'] == 'fix_limit' and state['fix']['state'] == 'completed'
    assert state['reviews'][-1]['outcome'] == 'uncertain' and not state['ready']
    assert [op for op, _ in fixture.calls] == ['review'] + ['translation', 'review'] * rounds
    for _, prompt in fixture.calls[1::2]:
        assert prompt['context']['repair']['outcome'] == 'uncertain'
        assert prompt['context']['repair']['round_limit'] == rounds
    with s.workspace.repo.transaction() as db:
        backfill = worker.backfills.switched(db, project['project']['project_id'], 'auto_fix', True)
        worker.fixes.review_created(db, state['reviews'][-1])
    while worker.backfills.advance(backfill):
        pass
    assert worker.detail(backfill)['job']['state'] == 'completed'
    assert not Pipeline(s, fixture).run_next()
    assert s.editor.state(eid, 1)['fix']['job_id'] == state['fix']['job_id']


def test_uncertain_after_a_correction_continues_to_the_next_round(library):
    s, project, eid, _ = library
    configure(s, project, enabled=True, rounds=3)
    checkpoint(s, eid)
    fixture = FixtureCli(s)
    correction(fixture, pass_round=2)
    transform = fixture.transform_result

    def uncertain_middle(operation, value):
        value = transform(operation, value)
        if operation == 'review' and sum(op == 'review' for op, _ in fixture.calls) == 2:
            value.outcome = 'uncertain'
        return value

    fixture.transform_result = uncertain_middle
    worker = Pipeline(s, fixture)
    assert worker.run_next() and worker.run_next()
    state = s.editor.state(eid, 1)
    assert state['fix']['stage'] == 'fix_passed'
    assert worker.detail(state['fix']['job_id'])['run']['completed_segments'] == 2
    assert [op for op, _ in fixture.calls] == ['review', 'translation', 'review', 'translation', 'review']


def test_uncertain_cycle_resumes_after_a_provider_block_without_resetting_the_cap(library):
    s, project, eid, _ = library
    configure(s, project, enabled=True, rounds=3)
    checkpoint(s, eid)
    fixture = FixtureCli(s)
    fixture.review_outcome = 'uncertain'
    correction(fixture)
    worker = Pipeline(s, fixture)
    assert worker.run_next()
    fixture.fail_operation = 'review'
    assert worker.run_next()
    stopped = s.editor.state(eid, 1)['fix']
    assert stopped['state'] == 'blocked'
    assert sum(op == 'translation' for op, _ in fixture.calls) == 1
    fixture.fail_operation = None
    resumed = Pipeline(s, fixture)
    resumed.control(stopped['job_id'], 'retry')
    assert resumed.run_next() and not resumed.run_next()
    state = s.editor.state(eid, 1)
    assert state['fix']['job_id'] == stopped['job_id'] and state['fix']['stage'] == 'fix_limit'
    assert sum(op == 'translation' for op, _ in fixture.calls) == 3
    assert resumed.detail(stopped['job_id'])['run']['completed_segments'] == 3


def notes_only_correction(fixture):
    def transform(operation, candidate):
        if operation == 'translation':
            output = candidate.outputs[0]
            base = fixture.calls[-1][1]['context']['edition_bases'][output.translation_edition_id]
            output.target_text = base['text']
            output.alignment[0].target_spans[0].end = len(output.target_text)
            output.translation_issues = [
                TranslationIssue(
                    code='ambiguous_reading',
                    source_token_ids=[1],
                    note=f'Local reading remains provisional; note revision {len(fixture.calls)}.',
                )
            ]
        return candidate

    fixture.transform_result = transform


@pytest.mark.parametrize(
    ('outcome', 'count', 'stage'),
    [
        ('uncertain', 1, 'fix_unchanged'),
        ('changes_requested', 3, 'fix_limit'),
    ],
)
def test_notes_only_corrections_review_once_then_stop_uncertainty(library, outcome, count, stage):
    s, project, eid, _ = library
    configure(s, project, enabled=True, rounds=3)
    accepted = checkpoint(s, eid)
    fixture = FixtureCli(s)
    fixture.review_outcome = outcome
    notes_only_correction(fixture)
    worker = Pipeline(s, fixture)
    assert worker.run_next() and worker.run_next() and not worker.run_next()
    state = s.editor.state(eid, 1)
    assert state['head']['target_text'] == accepted['revision']['target_text']
    assert state['head']['revision'] == accepted['revision']['revision'] + count
    assert state['head']['translation_issues'] and state['reviews'][-1]['findings']
    assert state['reviews'][-1]['pair_revision_id'] == state['head']['pair_revision_id']
    assert state['fix']['stage'] == stage and not state['ready']
    assert worker.detail(state['fix']['job_id'])['run']['completed_segments'] == count
    assert [op for op, _ in fixture.calls] == ['review'] + ['translation', 'review'] * count
    with s.workspace.repo.transaction() as db:
        worker.fixes.review_created(db, state['reviews'][-1])
    assert not Pipeline(s, fixture).run_next()


def test_resumed_uncertainty_does_not_stop_at_an_older_unchanged_revision(library, monkeypatch):
    s, project, eid, _ = library
    configure(s, project, enabled=True, rounds=5)
    checkpoint(s, eid)
    fixture = FixtureCli(s)
    fixture.review_outcome = 'uncertain'
    notes_only_correction(fixture)
    worker = Pipeline(s, fixture)
    assert worker.run_next()
    original = worker.run_step

    def earlier_behavior(run, key, *args, **kwargs):
        result = original(run, key, *args, **kwargs)
        # The previous release kept going after this retained uncertain review.
        return {**result, 'outcome': 'changes_requested'} if key == 'review:fix:1' else result

    monkeypatch.setattr(worker, 'run_step', earlier_behavior)
    fixture.fail_request = lambda operation, prompt: (
        operation == 'review' and sum(op == 'review' for op, _ in fixture.calls) == 3
    )
    assert worker.run_next()
    blocked = s.editor.state(eid, 1)
    assert blocked['fix']['state'] == 'blocked'
    assert sum(op == 'translation' for op, _ in fixture.calls) == 2
    fixture.fail_request = lambda *_: False
    resumed = Pipeline(s, fixture)
    resumed.control(blocked['fix']['job_id'], 'retry')
    assert resumed.run_next() and not resumed.run_next()
    state = s.editor.state(eid, 1)
    assert state['fix']['stage'] == 'fix_unchanged' and state['head'] == blocked['head']
    assert state['reviews'][-1]['pair_revision_id'] == state['head']['pair_revision_id']
    assert resumed.detail(state['fix']['job_id'])['run']['completed_segments'] == 2
    assert [op for op, _ in fixture.calls] == [
        'review',
        'translation',
        'review',
        'translation',
        'review',
        'review',
    ]


@pytest.fixture
def batched_corrections(tmp_path, monkeypatch):
    s = Services(tmp_path)
    project = s.projects.create(
        ProjectCreate(
            title='Auto-fix backlog',
            text='\n\n'.join(['བོད་ ཡིག།'] * 5),
            auto_fix={'enabled': True, 'rounds': 2},
        ),
        'auto-fix-backlog',
    )
    fixture = FixtureCli(s)
    fixture.group_size = 3  # Translation groups 1–3 and 4–5.
    worker = Pipeline(s, fixture)
    # Give the queued fixes the same timestamp and IDs that sort out of enqueue order.
    job_ids = iter(f'fix_job_{suffix}' for suffix in (2, 3, 1, 4, 5))
    with monkeypatch.context() as jobs:
        jobs.setattr('kanava.passage_fix.now', lambda: '2026-01-01T00:00:00.000Z')
        jobs.setattr(
            'kanava.passage_fix.identity',
            lambda prefix: next(job_ids) if prefix == 'fix_job_' else identity(prefix),
        )
        assert worker.run_next(repairs=False)
    assert not worker.run_next(repairs=False)
    fixture.calls.clear()
    eid = project['editions'][0]['translation_edition_id']
    states = {sid: s.editor.state(eid, sid) for sid in range(1, 6)}
    assert all(state['fix']['state'] == 'queued' for state in states.values())
    state_before = fixture.value

    def value(request_id, operation, prompt, model):
        result = state_before(request_id, operation, prompt, model)
        context = prompt['context']
        if 'items' in context:
            return result
        if operation == 'translation':
            (output,) = result.outputs
            output.target_text = f"Corrected reading {context['repair']['round']}."
            output.alignment[0].target_spans[0].end = len(output.target_text)
        elif context['pair']['segment_id'] not in {2, 3} or context['pair']['revision'] == 3:
            result.outcome, result.findings = 'pass', []
        return result

    fixture.value = value
    with TestClient(
        create_app(tmp_path, enable_workers=False),
        base_url='http://127.0.0.1',
        headers={'X-Kanava-Client': 'test'},
    ) as client:
        pid = project['project']['project_id']
        response = client.patch(
            f'/api/projects/{pid}/management',
            json={
                'operation_id': 'batch-auto-fix',
                'expected_version': 1,
                'title': 'Auto-fix backlog',
                'processing': {'mode': 'group'},
            },
        )
        assert response.is_success, response.text
    return s, worker, fixture, eid, states


def test_auto_fix_batches_corrections_and_reviews_by_translation_group(batched_corrections):
    s, worker, fixture, eid, states = batched_corrections
    assert worker.run_next(repairs=True)
    assert worker.run_next(repairs=True)
    assert not worker.run_next(repairs=True)
    assert [(operation, len(prompt['context']['items'])) for operation, prompt in fixture.calls] == [
        ('translation', 3),
        ('review', 3),
        ('translation', 2),
        ('review', 2),
        ('translation', 2),
        ('review', 2),
    ]
    for (operation, correction), (_, review) in zip(fixture.calls[::2], fixture.calls[1::2], strict=True):
        assert operation == 'translation'
        corrected = {item['target_segment_id']: item['request_id'] for item in correction['context']['items']}
        reviewed = {
            pair['segment_id']: pair['request_id']
            for item in review['context']['items']
            if (pair := item['context']['pair'])
        }
        assert corrected == reviewed
    for sid, before in states.items():
        after = s.editor.state(eid, sid)
        rounds = 2 if sid in {2, 3} else 1
        assert after['head']['revision'] == before['head']['revision'] + rounds
        assert after['fix']['stage'] == 'fix_passed' and not after['ready']
        with s.workspace.repo.connection() as db:
            review = s.workspace.repo.document(db, after['reviews'][-1]['execution_ref'])
            assert review['batch_execution_ref']
            assert after['reviews'][-1]['reviewer_kind'] == 'ai'


def test_batched_fixes_resume_review_without_repeating_corrections(batched_corrections):
    s, worker, fixture, eid, _ = batched_corrections
    fixture.fail_operation = 'review'
    assert worker.run_next(repairs=True)
    states = [s.editor.state(eid, sid) for sid in range(1, 4)]
    assert all(state['fix']['state'] == 'blocked' and state['head']['revision'] == 2 for state in states)
    fixture.fail_operation = None
    fixture.calls.clear()
    resumed = Pipeline(s, fixture)
    for state in states:
        resumed.control(state['fix']['job_id'], 'retry')
    assert resumed.run_next(repairs=True)
    assert [operation for operation, _ in fixture.calls] == ['review', 'translation', 'review']
    for sid in range(1, 4):
        state = s.editor.state(eid, sid)
        assert state['head']['revision'] == (3 if sid in {2, 3} else 2)
        assert state['fix']['stage'] == 'fix_passed'


def test_auto_fix_resumes_a_saved_batch_after_a_processing_mode_change(batched_corrections):
    s, worker, fixture, eid, states = batched_corrections

    def stop_worker(operation):
        # The provider still saves this batch response; the worker stops before applying it.
        if operation == 'translation' and len(fixture.calls) == 1:
            worker.stopping.set()

    fixture.during_call = stop_worker
    assert worker.run_next(repairs=True)
    assert [len(prompt['context']['items']) for _, prompt in fixture.calls] == [3]
    assert all(s.editor.state(eid, sid)['head'] == states[sid]['head'] for sid in range(1, 4))
    s.management.update_project(
        states[1]['head']['project_id'],
        ProjectManage(
            operation_id='whole-text',
            expected_version=2,
            title='Auto-fix backlog',
            processing={'mode': 'whole'},
        ),
    )
    resumed = Pipeline(s, fixture)
    while resumed.run_next(repairs=True):
        pass
    corrections = [
        (item['target_segment_id'], item['context']['repair']['round'])
        for operation, prompt in fixture.calls
        if operation == 'translation'
        for item in prompt['context'].get('items') or [{**prompt['request'], 'context': prompt['context']}]
    ]
    # Each passage's correction reached the provider once: the saved batch supplied passages 1-3.
    assert sorted(corrections) == [(1, 1), (2, 1), (2, 2), (3, 1), (3, 2), (4, 1), (5, 1)]
    for sid, before in states.items():
        after = s.editor.state(eid, sid)
        assert after['fix']['stage'] == 'fix_passed'
        assert after['head']['revision'] == before['head']['revision'] + (2 if sid in {2, 3} else 1)


def test_batched_correction_over_marked_text_stops_with_its_attempt(batched_corrections):
    s, worker, fixture, eid, states = batched_corrections
    head = states[2]['head']
    with s.workspace.repo.transaction() as db:
        # Passage 2 is italic where its correction rewrites the text.
        s.workspace.repo.record(
            db,
            head['pair_revision_id'] + '_marks',
            'target_marks',
            {
                'schema_version': 1,
                'pair_revision_id': head['pair_revision_id'],
                'marks': [{'start': 0, 'end': 7, 'kind': 'italic'}],
            },
        )
    assert worker.run_next(repairs=True)
    assert [operation for operation, _ in fixture.calls] == ['translation', 'review', 'translation', 'review']
    assert len(fixture.calls[0][1]['context']['items']) == 3
    for sid in (1, 3):
        assert s.editor.state(eid, sid)['fix']['stage'] == 'fix_passed'
    state = s.editor.state(eid, 2)
    assert (state['fix']['state'], state['fix']['stage'], state['head']) == ('completed', 'fix_stopped', head)
    history = HistoryPages(s)
    (step,) = [
        step
        for step in history.job(state['fix']['job_id'], include_attempts=True)['steps']
        if step['key'] == 'translation:fix:1'
    ]
    assert step['state'] == 'interrupted' and step['error']['code'] == 'FIX_FORMATTING'
    (attempt,) = step['attempt_ids']
    with s.workspace.repo.connection() as db:
        response = s.workspace.repo.load(db, attempt, kind='execution')['response_ref']
    assert [(item['attempt_id'], item['status'], item['response_ref']) for item in step['attempts']] == [
        (attempt, 'completed', response)
    ]
    (stopped,) = [
        item
        for item in history.failures(state['fix']['job_id'])['items']
        if item['step_key'] == 'translation:fix:1'
    ]
    assert (stopped['attempt_id'], stopped['error']['code']) == (attempt, 'FIX_FORMATTING')
    with s.workspace.repo.connection() as db:
        execution = s.workspace.repo.load(db, attempt, kind='execution')
    assert execution['request_id'] == step['request_id'] and execution['batch_execution_ref']


@pytest.mark.parametrize('action', ['pause', 'edit', 'invalid_review', 'invalid_translation'])
def test_batched_fix_members_keep_independent_guards_and_retries(batched_corrections, action):
    s, worker, fixture, eid, states = batched_corrections
    companion = states[2]['fix']['job_id']

    def during(operation):
        if operation != 'translation' or len(fixture.calls) != 1:
            return
        if action == 'pause':
            worker.control(companion, 'pause', expected_state='running')
        elif action == 'edit':
            head = states[2]['head']
            s.editor.save(
                eid,
                2,
                DraftSave(
                    operation_id='edit-batched-fix',
                    client_id='test',
                    expected_sequence=0,
                    expected_parent_revision=head['revision'],
                    text=head['target_text'],
                    alignment=head['alignment'],
                    marks=[{'start': 0, 'end': 7, 'kind': 'italic'}],
                ),
            )

    def transform(operation, result):
        if action == 'invalid_review' and operation == 'review' and len(fixture.calls) == 2:
            result.items[1]['findings'][0]['source_token_ids'] = [999]
        if action == 'invalid_translation' and operation == 'translation' and len(fixture.calls) == 1:
            del result.items[1]['outputs']
        return result

    fixture.during_call, fixture.transform_result = during, transform
    assert worker.run_next(repairs=True)
    for sid in (1, 3):
        state = s.editor.state(eid, sid)
        assert state['fix']['stage'] == 'fix_passed'
        assert state['head']['revision'] == (2 if sid == 1 else 3)
    state = s.editor.state(eid, 2)
    if action == 'invalid_review':
        assert [operation for operation, _ in fixture.calls] == [
            'translation',
            'review',
            'review',
            'translation',
            'review',
        ]
        assert fixture.calls[2][1]['context']['pair']['segment_id'] == 2
        assert state['fix']['stage'] == 'fix_passed'
    elif action == 'invalid_translation':
        assert [operation for operation, _ in fixture.calls] == [
            'translation',
            'translation',
            'review',
            'translation',
            'review',
        ]
        assert fixture.calls[1][1]['request']['target_segment_id'] == 2
        assert state['fix']['stage'] == 'fix_passed'
    else:
        (step,) = [step for step in worker.detail(companion)['steps'] if step['key'] == 'translation:fix:1']
        assert step['state'] == 'interrupted'
        assert step['error']['code'] == ('EXECUTION_CANCELLED' if action == 'pause' else 'FIX_SUPERSEDED')
        assert state['head'] == states[2]['head']
        if action == 'pause':
            assert state['fix']['state'] == 'paused'
            worker.control(companion, 'resume')
            s.management.update_project(
                state['head']['project_id'],
                ProjectManage(
                    operation_id='resume-once',
                    expected_version=2,
                    title='Auto-fix backlog',
                    processing={'mode': 'whole'},
                ),
            )
            fixture.calls.clear()
            assert worker.run_next(repairs=True)
            assert [operation for operation, _ in fixture.calls] == ['review', 'translation', 'review']
            assert s.editor.state(eid, 2)['fix']['stage'] == 'fix_passed'
            # The pause and its resumed acceptance leave one attempt and no failure in the job history.
            history = HistoryPages(s)
            (step,) = [
                step
                for step in history.job(companion, include_attempts=True)['steps']
                if step['key'] == 'translation:fix:1'
            ]
            assert (
                step['state'] == 'completed'
                and [item['attempt_id'] for item in step['attempts']] == step['attempt_ids']
            )
            assert len(step['attempt_ids']) == 1
            assert not [
                item
                for item in history.failures(companion)['items']
                if item.get('step_key') == 'translation:fix:1'
            ]
        else:
            assert state['fix']['stage'] == 'fix_stopped'
            assert state['draft']['marks'][0]['kind'] == 'italic'


def provider_requests(fixture):
    """Each passage request a provider received, by operation, passage and round or reviewed revision."""
    requested = []
    for operation, prompt in fixture.calls:
        context = prompt['context']
        items = (
            [{**context['shared'], **item['context'], 'request': item} for item in context['items']]
            if 'items' in context
            else [{**context, 'request': prompt['request']}]
        )
        for item in items:
            if operation == 'translation':
                requested.append((operation, item['request']['target_segment_id'], item['repair']['round']))
            else:
                requested.append((operation, item['pair']['segment_id'], item['pair']['revision']))
    return requested


def crash_after_saved_batch(worker, monkeypatch, crash_operation):
    original_apply = BatchProcessing.apply

    def lose_worker(batch, operation, value, execution, **kwargs):
        if operation == crash_operation:
            raise SystemExit('worker stopped after the provider saved its response')
        return original_apply(batch, operation, value, execution, **kwargs)

    with monkeypatch.context() as stopped:
        stopped.setattr(BatchProcessing, 'apply', lose_worker)
        with pytest.raises(SystemExit, match='provider saved its response'):
            worker.run_next(repairs=True)


@pytest.mark.parametrize('crash_operation', ['translation', 'review'])
def test_auto_fix_replays_saved_batch_after_a_processing_mode_change(
    batched_corrections, monkeypatch, crash_operation
):
    s, worker, fixture, eid, states = batched_corrections
    crash_after_saved_batch(worker, monkeypatch, crash_operation)
    saved = provider_requests(fixture)
    pid = states[1]['head']['project_id']
    s.management.update_project(
        pid,
        ProjectManage(
            operation_id='one-at-a-time',
            expected_version=2,
            title='Auto-fix backlog',
            processing={'mode': 'whole'},
        ),
    )
    fixture.calls.clear()
    resumed = Pipeline(s, fixture)
    resumed.recover_jobs()
    assert resumed.run_next(repairs=True)
    # The mode does not regroup queued fixes: group 1–3 resumes together, the saved response is replayed, and
    # only later work reaches the provider (passages 2 and 3 need a second round).
    assert [operation for operation, _ in fixture.calls] == (
        ['review', 'translation', 'review'] if crash_operation == 'translation' else ['translation', 'review']
    )
    state = s.editor.state(eid, 1)
    assert state['fix']['stage'] == 'fix_passed' and state['head']['revision'] == 2
    detail = resumed.detail(state['fix']['job_id'])
    assert all(step['state'] == 'completed' for step in detail['steps'])
    (replayed,) = [step for step in detail['steps'] if step['key'] == f'{crash_operation}:fix:1']
    with s.workspace.repo.connection() as db:
        execution = s.workspace.repo.load(db, replayed['attempt_ids'][0], kind='execution')
        parent = s.workspace.repo.document(db, execution['batch_execution_ref'])
        assert parent['status'] == 'completed' and parent['operation'] == crash_operation
    # Every other member of the saved batch resumes from the same response.
    while resumed.run_next(repairs=True):
        pass
    requested = saved + provider_requests(fixture)
    assert len(requested) == len(set(requested)), requested
    first = 1 if crash_operation == 'translation' else 2
    assert sorted(
        request for request in requested if request[0] == crash_operation and request[2] == first
    ) == [(crash_operation, sid, first) for sid in range(1, 6)]
    (batch,) = [step for step in detail['steps'] if step['key'].startswith(f'{crash_operation}:fix:batch:')]
    with s.workspace.repo.connection() as db:
        batch = s.workspace.repo.entity(db, batch['step_id'], kind='run_step')[0]
        checkpoint = s.workspace.repo.document(db, batch['result_ref'])
    members = []
    for sid in range(1, 4):
        state = s.editor.state(eid, sid)
        assert state['fix']['stage'] == 'fix_passed'
        assert state['head']['revision'] == states[sid]['head']['revision'] + (2 if sid in {2, 3} else 1)
        (member,) = [
            step
            for step in resumed.detail(state['fix']['job_id'])['steps']
            if step['key'] == f'{crash_operation}:fix:1'
        ]
        assert member['state'] == 'completed'
        members.extend(member['attempt_ids'])
    # The saved checkpoint lists every member recovered from the batch, and none as failed.
    assert sorted(checkpoint['member_attempt_ids']) == sorted(members)
    assert checkpoint['failed_members'] == {}
