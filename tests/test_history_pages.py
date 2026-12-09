"""Bounded processing/revision history preserves every retained identity."""

import json

import pytest
from fastapi.testclient import TestClient

from kanava.api import create_app
from kanava.contracts import DraftCommit, DraftSave
from kanava.errors import KanavaError
from kanava.history_pages import HistoryPages
from kanava.storage import now
from scripts.serve_test import seed


@pytest.fixture
def fixture(tmp_path):
    app = create_app(tmp_path / 'library', enable_workers=False)
    p = seed(app.state.services)
    return app, p, HistoryPages(app.state.services)


def test_job_pages_are_complete_disjoint_and_summary_has_no_steps(fixture):
    app, p, history = fixture
    s, pid = app.state.services, p['project']['project_id']
    with s.workspace.repo.transaction() as db:
        original = dict(db.execute('SELECT * FROM jobs WHERE project_id=?', (pid,)).fetchone())
        for i in range(65):
            db.execute(
                'INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)',
                (f'fixture-job-{i}', pid, None, 'review', '{}', 'completed', None, None, now(), now()),
            )
    found, before = [], 0
    while True:
        page = history.jobs(pid, before=before, limit=20, kind='review')
        assert len(page['items']) <= 20 and page['total'] == 65
        found.extend(row['id'] for row in page['items'])
        if page['next_before'] is None:
            break
        before = page['next_before']
    assert len(found) == len(set(found)) == 65
    assert history.jobs(pid, kind='pipeline', limit=1)['items'][0]['id'] == original['id']
    assert history.job(original['id'], include_steps=False)['steps'] == []
    with pytest.raises(KanavaError):
        history.jobs(pid, before=-1)
    with pytest.raises(KanavaError):
        history.jobs(pid, limit=101)
    with TestClient(app, base_url='http://127.0.0.1:8743') as client:
        response = client.get(f'/api/projects/{pid}/jobs-page?limit=2')
        assert response.status_code == 200 and len(response.json()['items']) == 2
        assert client.get(f"/api/jobs/{original['id']}/summary").json()['steps'] == []


def test_revision_pages_retain_original_and_explicit_restoration(fixture):
    app, p, history = fixture
    s, eid = app.state.services, p['editions'][0]['translation_edition_id']
    s.editor.on_saved = s.editor.on_accepted = None
    for number in range(34):
        state = s.editor.state(eid, 1)
        draft = s.editor.save(
            eid,
            1,
            DraftSave(
                client_id='fixture',
                operation_id=f'draft-{number}',
                expected_sequence=state['draft']['sequence'] if state['draft'] else 0,
                expected_parent_revision=state['head']['revision'],
                text='Changed words.' if number % 2 == 0 else 'Tibetan text.',
                alignment=s.editor._head_alignment(state['head']),
            ),
        )
        s.editor.commit(
            eid,
            1,
            DraftCommit(
                operation_id=f'commit-{number}',
                expected_sequence=draft['sequence'],
                expected_parent_revision=state['head']['revision'],
                reason='Explicit isolated history fixture, not a human review.',
            ),
        )
    first = history.revisions(eid, 1, limit=30)
    second = history.revisions(eid, 1, before=first['next_before'], limit=30)
    assert [r['revision'] for r in first['items']] == list(range(35, 5, -1))
    assert [r['revision'] for r in second['items']] == [5, 4, 3, 2, 1]
    assert second['next_before'] is None
    assert second['items'][-1]['target_text'] == 'Tibetan text.'
    assert not s.editor.state(eid, 1)['ready']


@pytest.mark.parametrize("state", ["failed", "running", "completed"])
def test_failed_attempts_remain_visible_when_the_step_changes_state(fixture, state):
    app, p, _ = fixture
    s, pid = app.state.services, p['project']['project_id']
    with s.workspace.repo.transaction() as db:
        job = db.execute(
            "SELECT id,run_id FROM jobs WHERE project_id=? AND kind='pipeline'", (pid,)
        ).fetchone()
        s.workspace.repo.put_entity(db, job['run_id'], 'pipeline_run', {'state': 'failed'}, 0, pid)
        s.workspace.repo.put_entity(
            db,
            'test-step',
            'run_step',
            {
                'key': 'translation:batch:75-92',
                'state': state,
                'request_id': 'test-request',
                'attempt_ids': ['old', 'new'],
            },
            0,
            job['run_id'],
        )
        stderr = s.workspace.repo.artifact(db, 'original CLI output', 'text/plain')
        s.workspace.repo.record(db, 'old', 'execution', {'transport': 'cli', 'stderr_ref': stderr})
        s.workspace.audit(db, 'test-request', 'execution.finished', {'attempt_id': 'old', 'status': 'failed'})
        evidence = {
            'capacity_wait_ms': 640,
            'inference_events': [{'kind': 'inference_started', 'at_unix_ms': 123}],
        }
        s.workspace.audit(
            db,
            'test-request',
            'execution.finished',
            {
                'attempt_id': 'new',
                'status': 'failed',
                'error': {'code': 'EXECUTION_TIMEOUT'},
                'cli_diagnostics': evidence,
            },
        )
    with TestClient(app, base_url='http://127.0.0.1:8743') as client:
        result = client.get(f"/api/jobs/{job['id']}/steps-page")
        assert result.status_code == 200
        assert result.json()['steps'][0]['attempts'] == [
            {
                'attempt_id': 'old',
                'status': 'failed',
                'error_code': None,
                'transport': 'cli',
                'stderr_ref': stderr,
            },
            {
                'attempt_id': 'new',
                'status': 'failed',
                'error_code': 'EXECUTION_TIMEOUT',
                'error': {'code': 'EXECUTION_TIMEOUT'},
                **evidence,
            },
        ]
        assert client.get(f'/api/artifacts/{stderr}').text == 'original CLI output'


def test_a_run_line_names_its_editions_and_the_passage_it_was_about(fixture):
    """
    Processing says which run was which (coherence review W5): the editions by name, and for a run about one
    passage (a review by its pair revision, a fix by its passage), that passage.
    """
    app, p, history = fixture
    s, pid, edition = app.state.services, p['project']['project_id'], p['editions'][0]
    eid = edition['translation_edition_id']
    with s.workspace.repo.transaction() as db:
        pipeline, payload = db.execute(
            "SELECT id,payload FROM jobs WHERE project_id=? AND kind='pipeline'", (pid,)
        ).fetchone()
        head = db.execute(
            'SELECT segment_id,record_id FROM heads WHERE edition_id=? ORDER BY segment_id DESC LIMIT 1',
            (eid,),
        ).fetchone()
        db.execute(
            'INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)',
            (
                'fixture-review',
                pid,
                None,
                'review',
                json.dumps({'edition_ids': [eid], 'pair_revision_id': head['record_id']}),
                'completed',
                None,
                None,
                now(),
                now(),
            ),
        )
        db.execute(
            'INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)',
            (
                'fixture-fix',
                pid,
                None,
                'passage_fix',
                json.dumps({'edition_ids': [eid], 'segment_id': 3}),
                'completed',
                None,
                None,
                now(),
                now(),
            ),
        )
    whole = history.job(pipeline, include_steps=False)
    worked = json.loads(payload)['edition_ids']
    named = {e['translation_edition_id']: e['name'] for e in p['editions']}
    assert whole['editions'] == [named[edition_id] for edition_id in worked]
    assert len(whole['editions']) == len(worked) > 1 and 'segment_id' not in whole
    review = history.job('fixture-review', include_steps=False)
    assert review['editions'] == [edition['name']] and review['segment_id'] == head['segment_id']
    assert history.job('fixture-fix', include_steps=False)['segment_id'] == 3
