import pytest
from fastapi.testclient import TestClient
from test_manual_review import checkpoint
from test_pipeline import FixtureCli
from test_research_memory import library as library

from kanava.api import create_app
from kanava.completion_contracts import ProjectManage
from kanava.contracts import DraftSave
from kanava.pipeline import Pipeline
from kanava.storage import identity


def configure(s, project, **auto_fix):
    s.management.update_project(project['project']['project_id'], ProjectManage(
        operation_id=identity(), expected_version=1, title='Passage under review', auto_fix=auto_fix))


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


@pytest.mark.parametrize(('settings', 'pass_round', 'count', 'stage'), [
    ({'enabled': True}, 2, 2, 'fix_passed'),
    ({'enabled': True}, None, 3, 'fix_limit'),
    ({'enabled': True, 'rounds': 1}, None, 1, 'fix_limit'),
    ({'enabled': True, 'rounds': 5}, None, 5, 'fix_limit'),
])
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
    with TestClient(create_app(s.workspace.repo.directory, enable_workers=False), base_url="http://127.0.0.1",
                    headers={"x-kanava-client": "test"}) as client:
        state = client.get(path).json()
        payload = {'operation_id': 'fix-button', 'review_event_id': state['fix']['review_event_id'],
                   'expected_revision': state['head']['revision'], 'expected_draft_sequence': state['draft']['sequence']}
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
        s.editor.save(eid, 1, DraftSave(operation_id='during-fix', client_id='other-window',
            expected_sequence=old['sequence'], expected_parent_revision=old['base_revision'],
            text=old['text'], alignment=old['alignment'], marks=[{'start': 0, 'end': 6, 'kind': 'italic'}]))

    fixture.during_call = edit
    assert worker.run_next()
    current = s.editor.state(eid, 1)
    assert current['fix']['stage'] == 'fix_stopped'
    assert current['head'] == accepted['revision'] and current['draft']['marks'][0]['kind'] == 'italic'
    assert [op for op, _ in fixture.calls] == ['review', 'translation']


def test_auto_fix_cap_validated_at_project_creation(tmp_path):
    with TestClient(create_app(tmp_path, enable_workers=False), base_url="http://127.0.0.1",
                    headers={"x-kanava-client": "test"}) as client:
        path = '/api/projects'
        header = {'X-Operation-Id': 'project-auto-fix'}
        payload = {'title': 'New project', 'text': 'བོད་ ཡིག།', 'auto_process': False}
        for cap in (0, 6):
            assert client.post(path, headers=header, json={**payload, 'auto_fix': {'enabled': True, 'rounds': cap}}).status_code == 422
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
        s.management.update_project(project['project']['project_id'], ProjectManage(
            operation_id=identity(), expected_version=version, title='Passage under review',
            auto_fix={'enabled': enabled, 'rounds': 1}))
    assert not worker.run_next()
    assert s.editor.state(eid, 1)['fix']['job_id'] == stopped['job_id']
