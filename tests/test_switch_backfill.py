"""
Switching Auto-fix or Auto-review on commits at once; finding the passages it takes up runs in bounded chunks.
"""

import json
import threading
import time
from collections import Counter
from contextlib import contextmanager
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from kanava.api import create_app
from kanava.completion_contracts import ProjectManage
from kanava.contracts import DraftSave
from kanava.pipeline import Pipeline
from kanava.storage import identity
from tests.test_pipeline import FixtureCli

PASSAGE = 'བོད་ ཡིག།'
COST = 0.05  # Seconds to check one head; a large hosted book took about 60 ms per head.
WAIT = 1.5  # The longest a concurrent save may wait for the write lock.


@pytest.fixture
def app(tmp_path):
    api = create_app(tmp_path, allowed_hosts=['testserver'], enable_workers=False)
    services = api.state.services
    services.pipeline.cli = FixtureCli(services)
    with TestClient(api, headers={'X-Kanava-Client': 'backfill-fixture'}) as client:
        yield client, services


def create(client, passages, **options):
    response = client.post(
        '/api/projects',
        headers={'X-Operation-Id': str(uuid4())},
        json={
            'title': 'Switch-on fixture',
            'text': '\n\n'.join([PASSAGE] * passages),
            'include_word_translation': False,
            **options,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def toggle(client, project_id, stage, enabled):
    response = client.patch(
        f'/api/projects/{project_id}/pipeline',
        json={'operation_id': str(uuid4()), 'stage': stage, 'enabled': enabled},
    )
    assert response.status_code == 200, response.text
    return response


def settle(pipeline):
    for _ in range(100):
        if not pipeline.run_next():
            return
    pytest.fail('Pipeline did not settle.')


def jobs(services, project_id, kind):
    with services.workspace.repo.connection() as db:
        return [
            {**dict(row), 'payload': json.loads(row['payload'])}
            for row in db.execute(
                'SELECT * FROM jobs WHERE project_id=? AND kind=? ORDER BY rowid', (project_id, kind)
            )
        ]


def head_checks(monkeypatch, cost=0.0):
    """Count the head checks each transaction makes (one connection per transaction), costing `cost` each."""
    checks, started = Counter(), threading.Event()
    existing_review = Pipeline.existing_review

    def check(self, db, *args, **kwargs):
        started.set()
        checks[db] += 1
        time.sleep(cost)
        return existing_review(self, db, *args, **kwargs)

    monkeypatch.setattr(Pipeline, 'existing_review', check)
    return checks, started


def version(client, project_id):
    return client.get(f'/api/projects/{project_id}').json()['project']['entity_version']


def archive_project(client, project_id, archived):
    response = client.patch(
        f'/api/projects/{project_id}/management',
        json={
            'operation_id': str(uuid4()),
            'expected_version': version(client, project_id),
            'title': 'Switch-on fixture',
            'archived': archived,
        },
    )
    assert response.status_code == 200, response.text


def test_switching_auto_fix_on_for_a_large_project_never_holds_up_other_saves(app, monkeypatch):
    client, services = app
    pipeline = services.pipeline
    other = create(client, 1)
    big = create(client, 40)
    settle(pipeline)
    eid, pid = other['editions'][0]['translation_edition_id'], big['project']['project_id']
    sequence = 0

    def timed_save():
        nonlocal sequence
        began = time.monotonic()
        draft = services.editor.save(
            eid,
            1,
            DraftSave(
                operation_id=identity(),
                client_id='editor',
                text=f'Edited while Auto-fix starts ({sequence}).',
                expected_sequence=sequence,
                expected_parent_revision=1,
            ),
        )
        sequence = draft['sequence']
        return time.monotonic() - began

    checks, started = head_checks(monkeypatch, COST)
    switch = {}

    def switch_on():
        began = time.monotonic()
        switch['response'] = toggle(client, pid, 'auto_fix', True)
        switch['seconds'] = time.monotonic() - began

    thread = threading.Thread(target=switch_on)
    thread.start()
    assert started.wait(10)
    waited = timed_save()
    thread.join(30)
    assert waited < WAIT, f'An editor save waited {waited:.1f} s behind switching Auto-fix on.'
    assert switch['seconds'] < WAIT and switch['response'].json()['pipeline']['auto_fix']
    (backfill,) = jobs(services, pid, 'backfill')
    assert backfill['state'] == 'queued' and 0 < backfill['payload']['checked'] < 40

    # The worker's backfill thread finishes the check while editors keep saving.
    worker = threading.Thread(target=pipeline.backfills.work)
    worker.start()
    waits = []
    try:
        while jobs(services, pid, 'backfill')[0]['state'] != 'completed' and len(waits) < 400:
            waits.append(timed_save())
            time.sleep(0.02)
    finally:
        pipeline.stopping.set()
        worker.join(10)
        pipeline.stopping.clear()
    assert waits and max(waits) < WAIT, f'An editor save waited {max(waits):.1f} s behind the backfill.'
    (backfill,) = jobs(services, pid, 'backfill')
    assert backfill['state'] == 'completed'
    assert backfill['payload'] | {'after': None} == {
        'stage': 'auto_fix',
        'after': None,
        'checked': 40,
        'started': 40,
    }
    fixes = jobs(services, pid, 'passage_fix')
    assert sorted(job['payload']['segment_id'] for job in fixes) == list(range(1, 41))
    assert all(job['state'] == 'queued' and job['payload']['automatic'] for job in fixes)
    # No transaction checked the whole project: each took a bounded chunk of heads.
    assert sum(checks.values()) >= 40 and len(checks) >= 4
    assert max(checks.values()) <= min(pipeline.backfills.CHUNK_HEADS, 40 // 3)


def test_auto_review_switch_on_resumes_from_its_cursor_after_the_worker_dies(app, monkeypatch):
    client, services = app
    pipeline = services.pipeline
    project = create(client, 14, auto_review=False)
    pid = project['project']['project_id']
    settle(pipeline)
    assert jobs(services, pid, 'review') == []
    monkeypatch.setattr(type(pipeline.backfills), 'CHUNK_HEADS', 4)
    checks, _ = head_checks(monkeypatch)
    toggle(client, pid, 'auto_review', True)
    # The switch returned after one bounded chunk; the rest waits for the worker.
    assert len(jobs(services, pid, 'review')) == 4
    assert jobs(services, pid, 'backfill')[0]['payload']['checked'] == 4

    # A worker chunk commits the job as running before the worker dies in the next one.
    assert pipeline.backfills.run_next()
    assert (
        jobs(services, pid, 'backfill')[0]['state'] == 'running' and len(jobs(services, pid, 'review')) == 8
    )
    queue_review, queued = pipeline.queue_review, []

    def dies_on_the_third(db, pair, *args, **kwargs):
        queued.append(pair.segment_id)
        if len(queued) == 3:
            raise SystemExit('The worker process ended mid-chunk.')
        return queue_review(db, pair, *args, **kwargs)

    monkeypatch.setattr(pipeline, 'queue_review', dies_on_the_third)
    with pytest.raises(SystemExit):
        pipeline.backfills.run_next()
    monkeypatch.setattr(pipeline, 'queue_review', queue_review)
    # The interrupted chunk left nothing behind: its transaction rolled back with the cursor, the job still
    # running.
    assert len(jobs(services, pid, 'review')) == 8
    (backfill,) = jobs(services, pid, 'backfill')
    assert backfill['state'] == 'running' and backfill['payload']['checked'] == 8

    restarted = Pipeline(services, pipeline.cli)
    restarted.recover_jobs()
    while restarted.backfills.run_next():
        pass
    reviews = jobs(services, pid, 'review')
    assert sorted(job['payload']['pair_revision_id'] for job in reviews) == sorted(
        {job['payload']['pair_revision_id'] for job in reviews}
    )
    assert len(reviews) == 14
    (backfill,) = jobs(services, pid, 'backfill')
    assert backfill['state'] == 'completed' and backfill['payload']['checked'] == 14
    assert max(checks.values()) <= 4

    # Switching off stops a backfill; switching on again checks every passage without queuing twice.
    toggle(client, pid, 'auto_review', False)
    toggle(client, pid, 'auto_review', True)
    while restarted.backfills.run_next():
        pass
    assert len(jobs(services, pid, 'review')) == 14
    assert [job['state'] for job in jobs(services, pid, 'backfill')] == ['completed', 'completed']
    # The reviews it found already queued are not new starts.
    assert jobs(services, pid, 'backfill')[-1]['payload']['started'] == 0


def test_a_pending_backfill_holds_final_edit_and_the_review_report_until_it_finishes(app, monkeypatch):
    client, services = app
    pipeline = services.pipeline
    pipeline.cli.review_outcome = 'pass'
    project = create(client, 6)
    pid, source = project['project']['project_id'], project['source_edition']
    settle(pipeline)
    monkeypatch.setattr(type(pipeline.backfills), 'CHUNK_HEADS', 2)

    def upstream_pending():
        with services.workspace.repo.connection() as db:
            return pipeline.final_edits._upstream_pending(
                db, pid, source['source_edition_id'], source['active_text_version_id']
            )

    def report():
        return client.get(f'/api/projects/{pid}/translation-workflow').json()

    assert not upstream_pending()
    toggle(client, pid, 'auto_fix', True)
    (backfill,) = jobs(services, pid, 'backfill')
    assert backfill['state'] == 'queued' and upstream_pending()
    assert report()['state'] == 'processing'
    assert {
        'code': 'JOB_QUEUED',
        'message': 'Translation work is queued.',
        'job_id': backfill['id'],
    } in report()['blockers']

    # Archiving holds the backfill like other work, and restoring and resuming continues it.
    manage = {'title': 'Switch-on fixture', 'auto_fix': {'enabled': True, 'rounds': 3}}
    services.management.update_project(
        pid,
        ProjectManage(
            operation_id=identity(), expected_version=version(client, pid), archived=True, **manage
        ),
    )
    assert pipeline.backfills.run_next()
    (held,) = jobs(services, pid, 'backfill')
    assert held['state'] == 'blocked' and json.loads(held['error'])['code'] == 'PROJECT_ARCHIVED'
    services.management.update_project(
        pid, ProjectManage(operation_id=identity(), expected_version=version(client, pid), **manage)
    )
    assert client.post(f'/api/projects/{pid}/processing/resume', json={}).json() == {'resumed': 1}
    while pipeline.backfills.run_next():
        pass
    (done,) = jobs(services, pid, 'backfill')
    assert (
        done['state'] == 'completed' and done['payload']['checked'] == 6 and done['payload']['started'] == 0
    )
    assert not upstream_pending()
    assert not any(blocker.get('job_id') == done['id'] for blocker in report()['blockers'])
    assert jobs(services, pid, 'passage_fix') == []

    # Switching Auto-fix off stops a backfill at once.
    toggle(client, pid, 'auto_fix', False)
    toggle(client, pid, 'auto_fix', True)
    services.management.update_project(
        pid,
        ProjectManage(
            operation_id=identity(),
            expected_version=version(client, pid),
            title='Switch-on fixture',
            auto_fix={'enabled': False, 'rounds': 3},
        ),
    )
    assert [job['state'] for job in jobs(services, pid, 'backfill')] == ['completed', 'cancelled']
    assert not pipeline.backfills.run_next() and not upstream_pending()


# Review follow-up for #235 (#236).
def test_switching_auto_review_off_stops_its_unfinished_backfill(app, monkeypatch):
    client, services = app
    pipeline = services.pipeline
    project = create(client, 14, auto_review=False)
    pid = project['project']['project_id']
    settle(pipeline)
    monkeypatch.setattr(type(pipeline.backfills), 'CHUNK_HEADS', 4)
    toggle(client, pid, 'auto_review', True)
    (backfill,) = jobs(services, pid, 'backfill')
    assert backfill['state'] == 'queued' and backfill['payload']['checked'] == 4
    toggle(client, pid, 'auto_review', False)
    assert jobs(services, pid, 'backfill')[0]['state'] == 'cancelled'
    assert not pipeline.backfills.run_next()
    assert len(jobs(services, pid, 'review')) == 4


def test_the_switch_answers_at_once_while_another_writer_holds_the_lock(app, monkeypatch):
    client, services = app
    pipeline = services.pipeline
    project = create(client, 6, auto_review=False)
    pid = project['project']['project_id']
    settle(pipeline)
    start, waited = pipeline.backfills.start, []

    def start_while_another_writes(*job_ids):
        with services.workspace.repo.transaction():  # another writer holds the lock past the switch's commit
            began = time.monotonic()
            start(*job_ids)
            waited.append(time.monotonic() - began)

    monkeypatch.setattr(pipeline.backfills, 'start', start_while_another_writes)
    toggle(client, pid, 'auto_review', True)
    assert waited and waited[0] < 2
    (backfill,) = jobs(services, pid, 'backfill')
    assert backfill['state'] == 'queued' and backfill['payload']['checked'] == 0
    while pipeline.backfills.run_next():
        pass
    assert (
        jobs(services, pid, 'backfill')[0]['state'] == 'completed' and len(jobs(services, pid, 'review')) == 6
    )


def test_a_lock_held_too_long_leaves_the_backfill_to_try_again(app, monkeypatch):
    import sqlite3

    client, services = app
    pipeline = services.pipeline
    project = create(client, 6, auto_review=False)
    pid = project['project']['project_id']
    settle(pipeline)
    monkeypatch.setattr(type(pipeline.backfills), 'CHUNK_HEADS', 2)
    toggle(client, pid, 'auto_review', True)
    advance = pipeline.backfills.advance

    def locked(job_id, **kwargs):
        raise sqlite3.OperationalError('database is locked')

    monkeypatch.setattr(pipeline.backfills, 'advance', locked)
    assert pipeline.backfills.run_next()
    (backfill,) = jobs(services, pid, 'backfill')
    assert backfill['state'] == 'queued' and backfill['error'] is None
    monkeypatch.setattr(pipeline.backfills, 'advance', advance)
    while pipeline.backfills.run_next():
        pass
    assert (
        jobs(services, pid, 'backfill')[0]['state'] == 'completed' and len(jobs(services, pid, 'review')) == 6
    )


def test_an_archive_blocks_the_backfill_in_the_transaction_that_saw_it(app, monkeypatch):
    (
        """Restoring and resuming the project right after a chunk found it archived leaves no backfill """
        "blocked behind it."
    )
    from kanava import desk

    client, services = app
    pipeline = services.pipeline
    project = create(client, 6, auto_review=False)
    pid = project['project']['project_id']
    settle(pipeline)
    monkeypatch.setattr(type(pipeline.backfills), 'CHUNK_HEADS', 2)
    toggle(client, pid, 'auto_review', True)

    archive_project(client, pid, True)
    advance = pipeline.backfills.advance
    observed = []

    def restored_meanwhile(job_id, **kwargs):
        try:
            return advance(job_id, **kwargs)
        finally:
            observed.extend(jobs(services, pid, 'backfill'))
            archive_project(client, pid, False)
            assert desk.resume(services, pid) == {'resumed': 1}

    monkeypatch.setattr(pipeline.backfills, 'advance', restored_meanwhile)
    pipeline.backfills.run_next()
    monkeypatch.setattr(pipeline.backfills, 'advance', advance)
    while pipeline.backfills.run_next():
        pass
    (blocked,) = observed
    assert blocked['state'] == 'blocked' and json.loads(blocked['error'])['code'] == 'PROJECT_ARCHIVED'
    assert [job['state'] for job in jobs(services, pid, 'backfill')] == ['completed']


def test_a_chunk_reads_at_most_its_heads_however_few_the_stage_can_take_up(app, monkeypatch):
    """
    No passage has an AI review, so Auto-fix can take up none: each chunk still reads only CHUNK_HEADS heads.
    """
    client, services = app
    pipeline = services.pipeline
    project = create(client, 14, auto_review=False)
    pid = project['project']['project_id']
    settle(pipeline)
    monkeypatch.setattr(type(pipeline.backfills), 'CHUNK_HEADS', 4)
    toggle(client, pid, 'auto_fix', True)
    (backfill,) = jobs(services, pid, 'backfill')
    assert backfill['state'] == 'queued' and backfill['payload']['checked'] == 4
    while pipeline.backfills.run_next():
        pass
    (backfill,) = jobs(services, pid, 'backfill')
    assert backfill['state'] == 'completed' and (
        backfill['payload']['checked'],
        backfill['payload']['started'],
    ) == (14, 0)


def add_edition(client, project):
    source = project['source_edition']
    response = client.post(
        f"/api/projects/{project['project']['project_id']}/editions",
        headers={'X-Operation-Id': str(uuid4())},
        json={
            'name': 'Second edition',
            'language': 'en',
            'purpose': 'readable',
            'source_edition_id': source['source_edition_id'],
            'text_version_id': source['active_text_version_id'],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()['edition']['translation_edition_id']


@pytest.mark.parametrize('stage', ['auto_review', 'auto_fix'])
def test_empty_editions_use_the_chunk_budget_and_the_cursor_moves_past_them(app, monkeypatch, stage):
    client, services = app
    project = create(client, 1, auto_review=False)
    pid = project['project']['project_id']
    edition_ids = [project['editions'][0]['translation_edition_id']] + [
        add_edition(client, project) for _ in range(8)
    ]
    backfills = services.pipeline.backfills
    monkeypatch.setattr(type(backfills), 'CHUNK_HEADS', 3)
    repo = services.workspace.repo
    transaction = repo.transaction
    scans = []

    @contextmanager
    def trace(*args, **kwargs):
        scans.append([])
        with transaction(*args, **kwargs) as db:
            db.set_trace_callback(lambda sql: scans[-1].append(sql) if 'FROM heads h ' in sql else None)
            yield db

    monkeypatch.setattr(repo, 'transaction', trace)
    toggle(client, pid, stage, True)
    (backfill,) = jobs(services, pid, 'backfill')
    assert backfill['state'] == 'queued' and backfill['payload']['checked'] == 0
    while backfills.run_next():
        pass
    assert [len(chunk) for chunk in scans if chunk] == [3, 3, 3]
    assert all(any(eid in sql for chunk in scans for sql in chunk) for eid in edition_ids)
    (backfill,) = jobs(services, pid, 'backfill')
    assert backfill['state'] == 'completed' and backfill['payload']['checked'] == 0


def with_second_edition(client, services, project):
    """The project with another translated edition beside its first, the two in key order."""
    edition_id = add_edition(client, project)
    settle(services.pipeline)
    return sorted([project['editions'][0]['translation_edition_id'], edition_id])


@pytest.mark.parametrize('state', ['running', 'completed', 'blocked', 'failed'])
def test_restoring_an_edition_the_cursor_passed_checks_it_again(app, monkeypatch, state):
    client, services = app
    pipeline = services.pipeline
    project = create(client, 6, auto_review=False)
    pid = project['project']['project_id']
    settle(pipeline)
    first, second = with_second_edition(client, services, project)
    monkeypatch.setattr(type(pipeline.backfills), 'CHUNK_HEADS', 2)
    toggle(client, pid, 'auto_review', True)
    assert jobs(services, pid, 'backfill')[0]['payload']['after'] == [first, 2]

    def archived(edition_id, value):
        edition = client.get(f'/api/editions/{edition_id}/summary').json()['edition']
        response = client.patch(
            f'/api/editions/{edition_id}',
            json={
                'operation_id': str(uuid4()),
                'expected_version': edition['entity_version'],
                'name': edition['name'],
                'archived': value,
            },
        )
        assert response.status_code == 200, response.text

    # The first edition is archived while the cursor passes on into the second.
    archived(first, True)
    assert pipeline.backfills.run_next()
    assert jobs(services, pid, 'backfill')[0]['payload']['after'][0] == second
    if state == 'completed':
        while pipeline.backfills.run_next():
            pass
    elif state == 'blocked':
        archive_project(client, pid, True)
        assert pipeline.backfills.run_next()
        archive_project(client, pid, False)
    elif state == 'failed':

        def broken(*args):
            raise RuntimeError('A defect stopped the check.')

        with monkeypatch.context() as failure:
            failure.setattr(pipeline, 'backfill_review', broken)
            assert pipeline.backfills.run_next()

    (backfill,) = jobs(services, pid, 'backfill')
    assert backfill['state'] == state
    archived(first, False)
    if state == 'completed':
        original, followup = jobs(services, pid, 'backfill')
        assert original == backfill and followup['state'] == 'queued'
        report = client.get(f'/api/projects/{pid}/translation-workflow').json()
        assert next(job['edition_ids'] for job in report['jobs'] if job['job_id'] == followup['id']) == [
            first
        ]
    if state in {'blocked', 'failed'}:
        (restored,) = jobs(services, pid, 'backfill')
        assert restored['id'] == backfill['id'] and restored['state'] == state
        assert restored['error'] == backfill['error'] and restored['error']
        assert not pipeline.backfills.run_next()
        response = client.post(
            f"/api/jobs/{restored['id']}/control",
            json={'action': 'resume' if state == 'blocked' else 'retry', 'expected_state': state},
        )
        assert response.status_code == 200 and response.json()['state'] == 'queued', response.text
    while pipeline.backfills.run_next():
        pass
    assert Counter(job['payload']['edition_ids'][0] for job in jobs(services, pid, 'review')) == {
        first: 6,
        second: 6,
    }


def test_a_failed_backfill_holds_only_the_editions_it_has_not_checked(app, monkeypatch):
    client, services = app
    pipeline = services.pipeline
    pipeline.cli.review_outcome = 'pass'
    project = create(client, 6, auto_review=False)
    pid = project['project']['project_id']
    settle(pipeline)
    first, second = with_second_edition(client, services, project)
    monkeypatch.setattr(type(pipeline.backfills), 'CHUNK_HEADS', 7)
    toggle(client, pid, 'auto_review', True)
    assert jobs(services, pid, 'backfill')[0]['payload']['after'] == [second, 1]
    settle(pipeline)

    def broken(job_id, **kwargs):
        raise RuntimeError('A defect stopped the check.')

    with monkeypatch.context() as failure:
        failure.setattr(pipeline.backfills, 'advance', broken)
        assert pipeline.backfills.run_next()
    report = client.get(f'/api/projects/{pid}/translation-workflow').json()
    (job,) = [job for job in report['jobs'] if job['kind'] == 'backfill']
    assert job['state'] == 'failed'
    assert job['edition_ids'] == [second]
    assert {item['translation_edition_id']: item['ready_for_review'] for item in report['editions']} == {
        first: True,
        second: False,
    }

    response = client.post(
        f"/api/jobs/{job['job_id']}/control", json={'action': 'retry', 'expected_state': 'failed'}
    )
    assert response.status_code == 200, response.text
    while pipeline.backfills.run_next():
        pass
    settle(pipeline)
    report = client.get(f'/api/projects/{pid}/translation-workflow').json()
    (job,) = [job for job in report['jobs'] if job['kind'] == 'backfill']
    assert job['state'] == 'completed' and job['edition_ids'] == [first, second]
    assert report['ready_for_review']
