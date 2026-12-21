"""A policy change commits at once; reviewing the passages it affects follows in bounded chunks."""

import json
import threading
import time
from collections import Counter
from uuid import uuid4

import pytest

from kanava.contracts import DraftCommit, DraftSave
from kanava.integrity import digest, json_bytes
from kanava.pipeline import Pipeline
from kanava.storage import identity
from tests.test_switch_backfill import WAIT, create, head_checks, jobs, settle, toggle
from tests.test_switch_backfill import app as app

# Seconds to check one head: a little over the 60 ms a large hosted book took, so main overruns WAIT.
COST = 0.08
TERMS = 'བོད་ ཡིག།', 'ཆོས་ ཡིག།'  # Passages with the glossary terms བོད and ཆོས.


def project(client, passages):
    response = client.post(
        '/api/projects',
        headers={'X-Operation-Id': str(uuid4())},
        json={'title': 'Policy fixture', 'text': '\n\n'.join(passages), 'include_word_translation': False},
    )
    assert response.status_code == 200, response.text
    created = response.json()
    return created['project']['project_id'], created['editions'][0]['translation_edition_id']


def instructions(client, project_id, *, style='', terms=(), revision=0):
    return client.put(
        f'/api/policies/instructions_{project_id}',
        headers={'X-Operation-Id': str(uuid4())},
        json={
            'name': 'Project instructions',
            'scope': 'project',
            'scope_id': project_id,
            'expected_revision': revision,
            'guidelines': {'style': style},
            'entries': [
                {'entry_id': f'term_{index}', 'headword': term, 'preferred': 'Term'}
                for index, term in enumerate(terms)
            ],
        },
    )


def review_again(client, edition_id):
    response = client.post(
        f'/api/editions/{edition_id}/review-again', headers={'X-Operation-Id': str(uuid4())}
    )
    assert response.status_code == 200, response.text


def change(client, project_id, *again, **options):
    """Save the project's instructions. Guideline text starts no review of its own, so a test of the check
    for every passage names the editions to review again after the save: the same check, asked for."""
    response = instructions(client, project_id, **options)
    assert response.status_code == 200, response.text
    for edition_id in again:
        review_again(client, edition_id)


def share(client, project_id, collection_ids, version, *again):
    response = client.put(
        f'/api/projects/{project_id}/shared-policies',
        headers={'X-Operation-Id': str(uuid4())},
        json={'collection_ids': collection_ids, 'expected_version': version},
    )
    assert response.status_code == 200, response.text
    for edition_id in again:
        review_again(client, edition_id)


def policy_ref(services, edition_id):
    with services.workspace.repo.connection() as db:
        return digest(json_bytes(services.policies.effective(db, services.workspace.edition(db, edition_id))))


def heads(services, edition_id):
    with services.workspace.repo.connection() as db:
        return dict(
            db.execute('SELECT segment_id,record_id FROM heads WHERE edition_id=?', (edition_id,)).fetchall()
        )


def policy_reviews(services, project_id, *states):
    return [
        job
        for job in jobs(services, project_id, 'review')
        if job['payload'].get('reason') == 'policy_change' and (not states or job['state'] in states)
    ]


def reviewed(services, project_id, *states):
    """(revision, policy) of each policy review in these states; a Counter would show any repeat."""
    found = [
        (job['payload']['pair_revision_id'], job['payload']['policy_snapshot_ref'])
        for job in policy_reviews(services, project_id, *states)
    ]
    assert len(found) == len(set(found))
    return set(found)


def checking(services, project_id):
    return [
        job for job in jobs(services, project_id, 'backfill') if job['payload']['stage'] == 'policy_review'
    ]


def finish(backfills):
    while backfills.run_next():
        pass


def test_reviewing_a_large_project_again_never_holds_up_other_saves(app, monkeypatch):
    client, services = app
    pipeline = services.pipeline
    other = create(client, 1)
    big = create(client, 40)
    settle(pipeline)
    eid = other['editions'][0]['translation_edition_id']
    pid, big_eid = big['project']['project_id'], big['editions'][0]['translation_edition_id']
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
                text=f'Edited while the guidelines change ({sequence}).',
                expected_sequence=sequence,
                expected_parent_revision=1,
            ),
        )
        sequence = draft['sequence']
        return time.monotonic() - began

    checks, started = head_checks(monkeypatch, COST)
    saved = {}

    def change_guidelines():
        began = time.monotonic()
        saved['response'] = instructions(client, pid, style='Use plain English.')
        review_again(client, big_eid)
        saved['seconds'] = time.monotonic() - began

    thread = threading.Thread(target=change_guidelines)
    thread.start()
    assert started.wait(10)
    waited = timed_save()
    thread.join(30)
    assert waited < WAIT, f'An editor save waited {waited:.1f} s behind the guidelines change.'
    assert saved['response'].status_code == 200, saved['response'].text
    assert saved['seconds'] < WAIT
    (backfill,) = checking(services, pid)
    assert backfill['state'] == 'queued' and 0 < backfill['payload']['checked'] < 40

    # The worker's backfill thread finishes the check while editors keep saving.
    worker = threading.Thread(target=pipeline.backfills.work)
    worker.start()
    waits = []
    try:
        while checking(services, pid)[0]['state'] != 'completed' and len(waits) < 400:
            waits.append(timed_save())
            time.sleep(0.02)
    finally:
        pipeline.stopping.set()
        worker.join(10)
        pipeline.stopping.clear()
    assert waits and max(waits) < WAIT, f'An editor save waited {max(waits):.1f} s behind the policy check.'
    (backfill,) = checking(services, pid)
    current = policy_ref(services, big_eid)
    assert backfill['state'] == 'completed'
    assert (backfill['payload']['checked'], backfill['payload']['started']) == (40, 40)
    assert backfill['payload']['editions'] == [
        {
            'edition_id': big_eid,
            'changes': [{'policy_snapshot_ref': current, 'global': True, 'terms': [], 'after': 0}],
        }
    ]
    # Every passage has the review asked for.
    assert reviewed(services, pid, 'queued') == {
        (record, current) for record in heads(services, big_eid).values()
    }
    assert all(
        job['payload']['automatic'] and job['id'].startswith('policy_review_')
        for job in policy_reviews(services, pid)
    )
    # No transaction checked the whole project: each took a bounded chunk of heads.
    assert sum(checks.values()) >= 40 and len(checks) >= 4
    assert max(checks.values()) <= min(pipeline.backfills.CHUNK_HEADS, 40 // 3)


def test_a_newer_change_while_one_is_pending_neither_loses_nor_repeats_reviews(app, monkeypatch):
    client, services = app
    pipeline = services.pipeline
    pid, eid = project(client, TERMS * 6)
    settle(pipeline)
    monkeypatch.setattr(type(pipeline.backfills), 'CHUNK_HEADS', 4)
    checks, _ = head_checks(monkeypatch)
    record = heads(services, eid)

    change(client, pid, terms=['བོད'])
    first = policy_ref(services, eid)
    # The save returned after one bounded chunk: passages 1-4, of which 1 and 3 have the term.
    assert reviewed(services, pid) == {(record[1], first), (record[3], first)}
    change(client, pid, terms=['བོད', 'ཆོས'], revision=1)
    second = policy_ref(services, eid)
    # The pending check handed over the passages it had not reached; the new one starts from the first
    # passage.
    stopped, pending = checking(services, pid)
    assert stopped['state'] == 'cancelled' and pending['state'] == 'queued'
    assert pending['payload']['editions'] == [
        {
            'edition_id': eid,
            'changes': [
                {'policy_snapshot_ref': first, 'global': False, 'terms': ['བོད'], 'after': 4},
                {'policy_snapshot_ref': second, 'global': False, 'terms': ['ཆོས'], 'after': 0},
            ],
        }
    ]
    assert reviewed(services, pid) == {
        (record[1], first),
        (record[3], first),
        (record[2], second),
        (record[4], second),
    }

    policy_review, taken = pipeline.policy_review, []

    def dies_on_the_third(db, record_id, ref):
        taken.append(record_id)
        if len(taken) == 3:
            raise SystemExit('The worker process ended mid-chunk.')
        return policy_review(db, record_id, ref)

    monkeypatch.setattr(pipeline, 'policy_review', dies_on_the_third)
    with pytest.raises(SystemExit):
        pipeline.backfills.run_next()
    monkeypatch.setattr(pipeline, 'policy_review', policy_review)
    # The interrupted chunk left nothing behind: its transaction rolled back with the cursor.
    assert len(policy_reviews(services, pid)) == 4 and checking(services, pid)[1]['payload']['checked'] == 4

    restarted = Pipeline(services, pipeline.cli)
    restarted.recover_jobs()
    finish(restarted.backfills)
    # Each passage is reviewed once, under the newest change that applies to it, as two saves in a row did.
    assert reviewed(services, pid, 'queued') == {
        (record[s], first if s % 2 else second) for s in range(1, 13)
    }
    assert len(policy_reviews(services, pid)) == 12
    assert [job['state'] for job in checking(services, pid)] == ['cancelled', 'completed']
    assert max(checks.values()) <= 4


def test_repeated_guidelines_changes_replace_the_older_review_wherever_it_had_not_started(app, monkeypatch):
    client, services = app
    pipeline = services.pipeline
    project_created = create(client, 10)
    pid, eid = (
        project_created['project']['project_id'],
        project_created['editions'][0]['translation_edition_id'],
    )
    settle(pipeline)
    monkeypatch.setattr(type(pipeline.backfills), 'CHUNK_HEADS', 4)
    record = heads(services, eid)

    change(client, pid, eid, style='First instructions.')
    first = policy_ref(services, eid)
    change(client, pid, eid, style='Second instructions.', revision=1)
    second = policy_ref(services, eid)
    # The newer global change covers every passage the older one had not reached, so only it remains.
    pending = checking(services, pid)[-1]
    assert pending['payload']['editions'] == [
        {
            'edition_id': eid,
            'changes': [{'policy_snapshot_ref': second, 'global': True, 'terms': [], 'after': 0}],
        }
    ]
    finish(pipeline.backfills)
    assert reviewed(services, pid, 'queued') == {(record[s], second) for s in range(1, 11)}
    # Only the reviews the first check queued were replaced; the rest were never queued.
    superseded = policy_reviews(services, pid, 'cancelled')
    assert {
        (job['payload']['pair_revision_id'], job['payload']['policy_snapshot_ref']) for job in superseded
    } == {(record[s], first) for s in range(1, 5)}
    assert {json.loads(job['error'])['code'] for job in superseded} == {'POLICY_SUPERSEDED'}


def test_deselecting_reuses_retained_reviews_and_reselecting_reactivates_the_superseded_ones(
    app, monkeypatch
):
    client, services = app
    pipeline = services.pipeline
    project_created = create(client, 10)
    pid, eid = (
        project_created['project']['project_id'],
        project_created['editions'][0]['translation_edition_id'],
    )
    settle(pipeline)
    monkeypatch.setattr(type(pipeline.backfills), 'CHUNK_HEADS', 4)
    record = heads(services, eid)
    share(client, pid, [], 0)
    response = client.put(
        '/api/policies/shared',
        headers={'X-Operation-Id': str(uuid4())},
        json={'name': 'Shared', 'scope': 'global', 'guidelines': {'style': 'Shared instructions.'}},
    )
    assert response.status_code == 200, response.text
    assert checking(services, pid) == []

    share(client, pid, ['shared'], 1, eid)
    shared = policy_ref(services, eid)
    finish(pipeline.backfills)
    selected = {
        job['payload']['pair_revision_id']: job['id'] for job in policy_reviews(services, pid, 'queued')
    }
    assert set(selected) == set(record.values())
    # Deselecting returns to the instructions every passage was reviewed under: those reviews are retained,
    # and the queued ones are superseded without a replacement. A newer selection arrives mid-check.
    share(client, pid, [], 2, eid)
    assert {job['payload']['pair_revision_id'] for job in policy_reviews(services, pid, 'cancelled')} == {
        record[s] for s in range(1, 5)
    }
    assert reviewed(services, pid, 'queued') == {(record[s], shared) for s in range(5, 11)}
    share(client, pid, ['shared'], 3, eid)
    finish(pipeline.backfills)
    # Reselecting reactivates the same reviews; none is queued twice.
    assert {
        job['payload']['pair_revision_id']: job['id'] for job in policy_reviews(services, pid, 'queued')
    } == selected
    assert len(policy_reviews(services, pid)) == 10
    with services.workspace.repo.connection() as db:
        superseded = db.execute("""SELECT count(*) FROM events WHERE kind='review.superseded'""").fetchone()[
            0
        ]
        reactivated = db.execute(
            """SELECT count(*) FROM events WHERE kind='policy_review.reactivated'"""
        ).fetchone()[0]
    assert (superseded, reactivated) == (4, 4)


@pytest.mark.parametrize('edit_while_off', [False, True])
def test_policy_reviews_follow_auto_review(app, monkeypatch, edit_while_off):
    client, services = app
    pipeline = services.pipeline
    project_created = create(client, 6)
    pid, eid = (
        project_created['project']['project_id'],
        project_created['editions'][0]['translation_edition_id'],
    )
    settle(pipeline)
    monkeypatch.setattr(type(pipeline.backfills), 'CHUNK_HEADS', 2)
    record = heads(services, eid)

    change(client, pid, eid, style='First instructions.')
    first = policy_ref(services, eid)
    finish(pipeline.backfills)
    change(client, pid, eid, style='Second instructions.', revision=1)
    second = policy_ref(services, eid)
    assert reviewed(services, pid, 'queued') == {(record[s], second if s <= 2 else first) for s in record}

    toggle(client, pid, 'auto_review', False)
    assert [job['state'] for job in checking(services, pid)] == ['completed', 'cancelled']
    assert reviewed(services, pid, 'paused') == {(record[s], second if s <= 2 else first) for s in record}
    if edit_while_off:
        change(client, pid, style='Third instructions.', revision=2)
        assert len(checking(services, pid)) == 2
        assert len(policy_reviews(services, pid)) == 8
    current = policy_ref(services, eid)

    pipeline.cli.calls.clear()
    toggle(client, pid, 'auto_review', True)
    assert not pipeline.run_next()  # The switch-on check has only reached the first two passages.
    finish(pipeline.backfills)
    assert reviewed(services, pid, 'queued') == {(revision, current) for revision in record.values()}
    assert len([j for j in jobs(services, pid, 'review') if j['state'] == 'queued']) == len(record)
    settle(pipeline)
    assert Counter(
        (prompt['context']['pair']['pair_revision_id'], prompt['context']['policy']['policy_snapshot_ref'])
        for operation, prompt in pipeline.cli.calls
        if operation == 'review'
    ) == {(revision, current): 1 for revision in record.values()}


def test_reenabling_auto_review_retries_the_failed_review_for_the_reselected_policy(app):
    client, services = app
    pipeline = services.pipeline
    pipeline.cli.review_outcome = 'pass'
    pid, eid = project(client, TERMS[:1])
    settle(pipeline)

    share(client, pid, [], 0)
    for collection in ('first', 'second'):
        response = client.put(
            f'/api/policies/{collection}',
            headers={'X-Operation-Id': str(uuid4())},
            json={'name': collection, 'scope': 'global', 'guidelines': {'style': collection}},
        )
        assert response.status_code == 200, response.text
    share(client, pid, ['first'], 1, eid)
    first = policy_ref(services, eid)
    pipeline.cli.fail_operation, pipeline.cli.fail_code = 'review', 'EXECUTION_FAILED'
    assert pipeline.run_next()
    pipeline.cli.fail_operation = None
    (failed,) = policy_reviews(services, pid, 'failed')
    assert json.loads(failed['error'])['code'] == 'EXECUTION_FAILED'

    share(client, pid, ['second'], 2, eid)
    (obsolete,) = policy_reviews(services, pid, 'queued')
    toggle(client, pid, 'auto_review', False)
    share(client, pid, ['first'], 3)
    assert policy_ref(services, eid) == first
    toggle(client, pid, 'auto_review', True)
    (replacement,) = policy_reviews(services, pid, 'queued')
    assert replacement['id'] == failed['id'] and replacement['error'] is None
    (cancelled,) = policy_reviews(services, pid, 'cancelled')
    assert cancelled['id'] == obsolete['id']
    settle(pipeline)
    assert client.get(f'/api/projects/{pid}/translation-workflow').json()['ready_for_review']


def test_running_equivalent_policy_review_does_not_cover_new_editorial_notes(app):
    client, services = app
    pipeline = services.pipeline
    pipeline.cli.review_outcome = 'pass'
    created = create(client, 1)
    pid, eid = created['project']['project_id'], created['editions'][0]['translation_edition_id']
    settle(pipeline)
    change(client, pid, eid, style='Clear English.')
    running_ref = policy_ref(services, eid)
    (waiting,) = policy_reviews(services, pid, 'queued')
    # A manually resumed request keeps running while Auto-review is switched.
    response = client.post(
        f"/api/jobs/{waiting['id']}/control", json={'action': 'resume', 'expected_state': 'queued'}
    )
    assert response.status_code == 200, response.text

    def update_during_review(operation):
        assert operation == 'review'
        (running,) = policy_reviews(services, pid, 'running')
        assert running['id'] == waiting['id']
        change(client, pid, style='Clear English.', terms=['ཆོས'], revision=1)
        current_ref = policy_ref(services, eid)
        assert current_ref != running_ref
        with services.workspace.repo.connection() as db:
            repo = services.workspace.repo
            fingerprint = services.policies.fingerprint
            assert fingerprint(repo.document(db, current_ref), TERMS[0]) == fingerprint(
                repo.document(db, running_ref), TERMS[0]
            )
        response = client.put(
            f'/api/projects/{pid}/annotations/disclosure',
            json={
                'operation_id': str(uuid4()),
                'expected_revision': 0,
                'annotation': {
                    'type': 'editorial',
                    'body': 'New editorial evidence.',
                    'translation_edition_id': eid,
                    'text_version_id': created['source_edition']['active_text_version_id'],
                    'segment_id': 1,
                },
            },
        )
        assert response.status_code == 200, response.text
        toggle(client, pid, 'auto_review', False)
        toggle(client, pid, 'auto_review', True)

    pipeline.cli.calls.clear()
    pipeline.cli.during_call = update_during_review
    assert pipeline.run_next()
    (completed,) = policy_reviews(services, pid, 'completed')
    assert completed['id'] == waiting['id']
    pipeline.cli.during_call = None
    settle(pipeline)
    reviews = [prompt['context'] for operation, prompt in pipeline.cli.calls if operation == 'review']
    assert len(reviews) == 2 and reviews[0]['editorial_notes'] == []
    assert [note['annotation_id'] for note in reviews[1]['editorial_notes']] == ['disclosure']
    assert reviews[1]['policy']['policy_snapshot_ref'] == policy_ref(services, eid)
    assert client.get(f'/api/projects/{pid}/translation-workflow').json()['ready_for_review']


def test_failed_policy_check_holds_reviews_until_retry_and_translation_continues(app, monkeypatch):
    client, services = app
    pipeline = services.pipeline
    project_created = create(client, 6)
    pid, eid = (
        project_created['project']['project_id'],
        project_created['editions'][0]['translation_edition_id'],
    )
    settle(pipeline)
    monkeypatch.setattr(type(pipeline.backfills), 'CHUNK_HEADS', 2)

    change(client, pid, eid, style='First instructions.')
    finish(pipeline.backfills)
    change(client, pid, eid, style='Second instructions.', revision=1)
    backfill = checking(services, pid)[-1]

    def broken(*args):
        raise RuntimeError('The next policy chunk failed.')

    with monkeypatch.context() as failure:
        failure.setattr(pipeline, 'policy_review', broken)
        assert pipeline.backfills.run_next()
    failed = client.get(f"/api/jobs/{backfill['id']}").json()['job']
    assert failed['state'] == 'failed' and json.loads(failed['payload'])['after'] == [eid, 2]
    assert not pipeline.run_next()

    # Translation in another edition of the same project can still proceed.
    source = project_created['source_edition']
    created = client.post(
        f'/api/projects/{pid}/editions',
        headers={'X-Operation-Id': str(uuid4())},
        json={
            'name': 'Second edition',
            'language': 'en',
            'purpose': 'readable',
            'source_edition_id': source['source_edition_id'],
            'text_version_id': source['active_text_version_id'],
        },
    )
    assert created.status_code == 200, created.text
    new_edition = created.json()['edition']['translation_edition_id']
    settle(pipeline)
    assert len(heads(services, new_edition)) == 6

    response = client.post(
        f"/api/jobs/{backfill['id']}/control", json={'action': 'retry', 'expected_state': 'failed'}
    )
    assert response.status_code == 200 and response.json()['state'] == 'queued', response.text
    finish(pipeline.backfills)
    current = policy_ref(services, eid)
    assert reviewed(services, pid, 'queued') == {
        (revision, current) for revision in heads(services, eid).values()
    }
    settle(pipeline)
    assert reviewed(services, pid, 'completed') == {
        (revision, current) for revision in heads(services, eid).values()
    }


@pytest.mark.parametrize('carried_glossary', [False, True])
def test_queued_policy_reviews_wait_for_the_check_and_a_revision_accepted_meanwhile_is_reviewed_once(
    app, monkeypatch, carried_glossary
):
    client, services = app
    pipeline = services.pipeline
    pid, eid = project(client, TERMS * 3)
    settle(pipeline)
    monkeypatch.setattr(type(pipeline.backfills), 'CHUNK_HEADS', 2)

    if carried_glossary:
        change(client, pid, terms=['བོད'])
        first = policy_ref(services, eid)
        change(client, pid, terms=['བོད', 'ཆོས'], revision=1)
    else:
        change(client, pid, eid, style='Plain English.')
    current = policy_ref(services, eid)
    assert len(policy_reviews(services, pid, 'queued')) == 2
    # Other clients see the pending check as queued translation work.
    backfill = checking(services, pid)[-1]
    report = client.get(f'/api/projects/{pid}/translation-workflow').json()
    assert report['state'] == 'processing'
    assert {
        'code': 'JOB_QUEUED',
        'message': 'Translation work is queued.',
        'job_id': backfill['id'],
    } in report['blockers']
    # A newer change could still replace the queued reviews, so the worker leaves them while the check runs.
    assert not pipeline.run_next()

    # Passage 5 is accepted again before the check reaches it. The review queued with it covers the change.
    head = services.editor.state(eid, 5)['head']
    draft = services.editor.save(
        eid,
        5,
        DraftSave(
            operation_id=identity(),
            client_id='editor',
            text='Tibetan words.',
            alignment=services.editor._head_alignment(head),
            expected_sequence=0,
            expected_parent_revision=1,
        ),
    )
    accepted = services.editor.commit(
        eid,
        5,
        DraftCommit(
            operation_id=identity(),
            expected_sequence=draft['sequence'],
            expected_parent_revision=1,
            reason='Revised meanwhile.',
        ),
    )['revision']
    assert accepted['policy_snapshot_ref'] == current
    finish(pipeline.backfills)
    blockers = client.get(f'/api/projects/{pid}/translation-workflow').json()['blockers']
    assert not any(blocker.get('job_id') == backfill['id'] for blocker in blockers)
    record = heads(services, eid)
    assert record[5] == accepted['pair_revision_id']
    assert reviewed(services, pid, 'queued') == {
        (record[s], first if carried_glossary and s % 2 else current) for s in (1, 2, 3, 4, 6)
    }
    waiting = [
        job
        for job in jobs(services, pid, 'review')
        if job['payload']['pair_revision_id'] == accepted['pair_revision_id']
    ]
    assert [job['state'] for job in waiting] == ['queued'] and not waiting[0]['id'].startswith(
        'policy_review_'
    )
    # With the check finished, the worker takes the policy reviews up.
    assert pipeline.run_next()
