import json

import pytest
from conftest import two_translations
from fastapi.testclient import TestClient

from kanava.api import create_app
from kanava.contracts import ReviewResponse
from kanava.integrity import digest, json_bytes
from kanava.storage import KANAVA_AUTOMATION
from tests.test_pipeline import FixtureCli

EDITOR = {'X-Kanava-Client': 'test-editor'}
AGENT = {'X-Kanava-Client': 'agent-cli'}


class SignoffFixture(FixtureCli):
    def value(self, request_id, operation, prompt, model):
        context = prompt['context']
        if context.get('stage') == 'signoff_preparation':
            return model.model_validate(
                {
                    'decisions': [
                        {
                            'input_ref': passage['input_ref'],
                            'outcome': 'keep',
                            'reason': 'The current wording preserves the source reading in context.',
                        }
                        for passage in context['passages']
                    ]
                }
            )
        return super().value(request_id, operation, prompt, model)


@pytest.fixture
def library(tmp_path):
    app = create_app(tmp_path, allowed_hosts=['testserver'], enable_workers=False)
    services = app.state.services
    fixture = SignoffFixture(services)
    fixture.transform_result = lambda op, result: (
        ReviewResponse(outcome='pass', findings=[]) if op == 'review' else result
    )
    services.pipeline.cli = fixture
    with TestClient(app, headers=EDITOR) as client:
        yield client, services, fixture


def project(library, other_language=None, **options):
    client, services, _ = library
    with two_translations(other_language):
        response = client.post(
            '/api/projects',
            headers={'X-Operation-Id': 'import'},
            json={
                'title': 'Project sign-off',
                'text': 'བོད་ ཡིག།\n\nབོད་ ཡིག།',
                'word_matching': True,
                'prepare_signoff': True,
                **options,
            },
        )
    assert response.status_code == 200, response.text
    assert services.pipeline.run_next()
    return response.json()


def approval(client, path, snapshot, operation='approve', **headers):
    return client.post(
        path, headers={'X-Operation-Id': operation, **headers}, json={'snapshot_ref': snapshot}
    )


def test_project_approval_is_attributed_once_and_updates_publication_and_library(library):
    client, services, _ = library
    result = project(library, word_matching=False)
    pid = result['project']['project_id']
    eid = result['editions'][0]['translation_edition_id']
    source = result['source_edition']['source_edition_id']
    root = f'/api/projects/{pid}'
    path = root + '/ready'
    passage = f'/api/editions/{eid}/segments/1'
    individual = client.post(
        passage + '/ready', headers={'X-Operation-Id': 'individual'}, json={'revision': 1}
    )
    assert individual.status_code == 200, individual.text
    preview = client.get(path).json()
    assert (preview['state'], preview['ready'], preview['total']) == ('eligible', 1, 4)
    snapshot = preview['snapshot_ref']
    agent = approval(client, path, snapshot, **{'X-Kanava-Client': 'agent-cli'})
    assert agent.status_code == 403 and agent.json()['code'] == 'HUMAN_REVIEW_REQUIRED'

    publish = {'source_edition_id': source, 'translation_edition_id': eid, 'mode': 'final'}
    before = client.post(root + '/publication-documents', headers={'X-Operation-Id': 'before'}, json=publish)
    assert before.status_code == 409 and before.json()['code'] == 'PUBLICATION_NOT_READY'
    accepted = approval(client, path, snapshot)
    assert accepted.status_code == 200, accepted.text
    receipt = accepted.json()
    assert (receipt['state'], receipt['ready'], receipt['total']) == ('ready', 4, 4)
    assert approval(client, path, snapshot).json() == receipt
    assert client.get(path).json()['state'] == 'ready'

    with TestClient(client.app) as other:
        desk = other.get('/api/library/desk', params={'ids': pid, 'overview': 'true'}).json()['projects'][pid]
        assert desk['project_ready'] == {'total': 4, 'accepted': 4, 'ready': 4}
        assert desk['overview']['ready'] == 4
        assert other.get(passage).json()['ready']
    document = client.post(root + '/publication-documents', headers={'X-Operation-Id': 'final'}, json=publish)
    assert document.status_code == 200, document.text
    assert all(unit['ready'] for unit in document.json()['units'])

    with services.workspace.repo.connection() as db:
        event = db.execute(
            "SELECT artifact_ref FROM events WHERE entity_id=? AND kind='project.ready'", (pid,)
        ).fetchall()
        assert len(event) == 1
        attestation = services.workspace.repo.document(db, event[0][0])
        assert attestation['actor'] == 'local-user' and attestation['snapshot_ref'] == snapshot
        assert [len(edition['passages']) for edition in attestation['editions']] == [2, 2]
        rows = db.execute(
            "SELECT rd.event_id,a.content FROM ready rd JOIN events ev USING(event_id) "
            "JOIN artifacts a ON a.hash=ev.artifact_ref"
        ).fetchall()
        assert len(rows) == 4
        assert (
            sum(
                json.loads(row['content']).get('project_approval_event_id') == receipt['approval_event_id']
                for row in rows
            )
            == 3
        )
        assert any(row['event_id'] == individual.json()['event_id'] for row in rows)
        assert (
            db.execute(
                "SELECT count(*) FROM records JOIN artifacts ON artifact_ref=hash "
                "WHERE kind='review' AND json_extract(content,'$.reviewer_kind')='human'"
            ).fetchone()[0]
            == 1
        )

    second_passage = f'/api/editions/{eid}/segments/2/ready'
    snapshots = []
    for cycle in range(2):
        response = client.post(
            second_passage,
            headers={'X-Operation-Id': f'reopen-{cycle}'},
            json={'revision': 1, 'ready': False},
        )
        assert response.status_code == 200 and not response.json()['ready']
        snapshots.append(client.get(path).json()['snapshot_ref'])
        if cycle:
            stale = approval(client, path, snapshots[0], operation='stale-reapproval')
            assert stale.status_code == 409 and stale.json()['code'] == 'REVISION_CONFLICT'
        accepted = approval(client, path, snapshots[-1], operation=f'reapprove-{cycle}')
        assert accepted.status_code == 200 and accepted.json()['ready'] == 4

    draft = client.put(
        passage + '/draft',
        json={
            'client_id': 'editor',
            'operation_id': 'later-draft',
            'expected_sequence': 0,
            'expected_parent_revision': 1,
            'text': 'A revised translation.',
        },
    )
    assert draft.status_code == 200, draft.text
    assert client.get(path).json()['ready'] == 3
    after_edit = client.post(
        root + '/publication-documents', headers={'X-Operation-Id': 'after-edit'}, json=publish
    )
    assert after_edit.status_code == 409 and after_edit.json()['code'] == 'PUBLICATION_NOT_READY'


def test_pending_work_and_changed_approval_snapshot_leave_no_partial_marks(library):
    client, services, _ = library
    result = project(library)
    pid = result['project']['project_id']
    eid = result['editions'][0]['translation_edition_id']
    path = f'/api/projects/{pid}/ready'
    old = client.get(path).json()['snapshot_ref']
    assert old
    individual = client.post(
        f'/api/editions/{eid}/segments/1/ready',
        headers={'X-Operation-Id': 'individual'},
        json={'revision': 1},
    )
    assert individual.status_code == 200, individual.text
    stale = approval(client, path, old)
    assert stale.status_code == 409 and stale.json()['code'] == 'REVISION_CONFLICT'
    current = client.get(path).json()['snapshot_ref']
    thread = client.post(
        f'/api/projects/{pid}/threads',
        json={
            'operation_id': 'new-question',
            'note_id': 'question',
            'edition_id': eid,
            'segment_id': 2,
            'body': 'Check the source reading.',
            'assigned_to': 'reviewer',
        },
    )
    assert thread.status_code == 200, thread.text
    state = client.get(path).json()
    assert {
        'code': 'EDITORIAL_THREADS_OPEN',
        'segment_ids': [2],
        'translation_edition_id': eid,
        'message': 'Resolve the open editorial comments and research references.',
    } in state['blockers']
    blocked = approval(client, path, current)
    assert blocked.status_code == 409 and blocked.json()['code'] == 'PROJECT_NOT_READY'
    with services.workspace.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM ready").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM events WHERE kind='project.ready'").fetchone()[0] == 0


def test_agent_preparation_makes_every_passage_eligible_with_zero_human_marks(library):
    client, services, fixture = library
    fixture.transform_result = lambda op, result: (
        ReviewResponse(outcome='uncertain', findings=[]) if op == 'review' else result
    )
    pid = project(library, prepare_signoff=False)['project']['project_id']
    root = f'/api/projects/{pid}'
    path = root + '/ready'
    assert client.get(root + '/translation-workflow').json()['ready_for_review']
    assert client.get(path).json()['state'] == 'manual'
    assert not services.pipeline.run_next()

    mode = client.patch(
        root + '/pipeline',
        headers=AGENT,
        json={'operation_id': 'prepare', 'stage': 'prepare_signoff', 'enabled': True},
    )
    assert mode.status_code == 200 and mode.json()['pipeline']['prepare_signoff']
    waiting = client.get(path).json()
    assert waiting['state'] == 'blocked' and waiting['snapshot_ref'] is None
    assert {item['code'] for item in waiting['blockers']} == {'SIGNOFF_PREPARATION_PENDING'}

    while services.pipeline.run_next():
        pass
    assert [op for op, _ in fixture.calls].count('final_edit') == 2
    prepared = client.get(path).json()
    assert (prepared['state'], prepared['ready'], prepared['total']) == ('eligible', 0, 4)
    assert len(prepared['findings']) == 4
    assert all(
        item['decision']['actor'] == KANAVA_AUTOMATION and item['decision']['execution_ref']
        for item in prepared['findings']
    )
    assert approval(client, path, prepared['snapshot_ref'], **AGENT).status_code == 403
    receipt = approval(client, path, prepared['snapshot_ref']).json()
    assert (receipt['state'], receipt['ready'], receipt['total']) == ('ready', 4, 4)
    with services.workspace.repo.connection() as db:
        event = db.execute(
            "SELECT artifact_ref FROM events WHERE event_id=?", (receipt['approval_event_id'],)
        ).fetchone()
        signed = services.workspace.repo.document(db, event[0])
        assert signed['actor'] == 'local-user'
        assert all(
            p['signoff_decision']['outcome'] == 'keep' for e in signed['editions'] for p in e['passages']
        )
        assert db.execute("SELECT count(*) FROM ready").fetchone()[0] == 4


def test_signoff_decisions_can_be_resolved_by_an_agent_and_are_bound_to_approval(library):
    client, services, fixture = library
    fixture.transform_result = lambda op, result: (
        ReviewResponse(outcome='uncertain', findings=[]) if op == 'review' else result
    )
    pid = project(library)['project']['project_id']
    root = f'/api/projects/{pid}'
    path = root + '/ready'
    findings = client.get(path).json()['findings']
    decisions = [
        {'input_ref': f['input_ref'], 'outcome': 'keep', 'reason': 'Supported by the source wording.'}
        for f in findings
    ]
    decisions[0]['outcome'] = 'needs_work'
    request = {'operation_id': 'initial-editorial-decisions', 'decisions': decisions}
    written = client.put(root + '/ready-decisions', headers=AGENT, json=request)
    assert written.status_code == 200, written.text
    assert all(decision['actor'] == 'agent' for decision in written.json()['decisions'])
    assert client.put(root + '/ready-decisions', headers=AGENT, json=request).json() == written.json()
    blocked = client.get(path).json()
    assert {b['code'] for b in blocked['blockers']} == {'SIGNOFF_NEEDS_WORK'}
    assert not services.pipeline.run_next()

    change = {
        'operation_id': 'new-editorial-decision',
        'decisions': [
            {
                **decisions[0],
                'outcome': 'keep',
                'reason': 'The passage is a heading and the source supports this reading.',
            }
        ],
    }
    assert client.put(root + '/ready-decisions', headers=AGENT, json=change).status_code == 200
    before = client.get(path).json()
    assert before['state'] == 'eligible' and before['ready'] == 0
    change['operation_id'] = 'clarify-editorial-decision'
    change['decisions'][0]['reason'] += ' This use is consistent with the invocation.'
    assert client.put(root + '/ready-decisions', headers=AGENT, json=change).status_code == 200
    assert approval(client, path, before['snapshot_ref']).json()['code'] == 'REVISION_CONFLICT'
    assert client.get(path).json()['ready'] == 0


def test_other_passages_can_be_prepared_while_a_review_requests_changes(library):
    client, services, fixture = library

    def review(op, result):
        if op != 'review':
            return result
        segment = fixture.calls[-1][1]['context']['pair']['segment_id']
        return ReviewResponse(outcome='changes_requested' if segment == 1 else 'uncertain', findings=[])

    fixture.transform_result = review
    pid = project(library)['project']['project_id']
    path = f'/api/projects/{pid}/ready'
    while services.pipeline.run_next():
        pass
    status = client.get(path).json()
    assert status['state'] == 'blocked' and status['ready'] == 0
    assert {b['code'] for b in status['blockers']} == {'AI_REVISION_REQUIRED'}
    assert {(f['state'], f['segment_id']) for f in status['findings']} == {('keep', 2)}
    assert len(status['findings']) == 2


def test_enabled_final_edit_blocks_approval_before_it_has_started(library):
    client, _, _ = library
    pid = project(library, final_edit=True)['project']['project_id']
    readiness = client.get(f'/api/projects/{pid}/ready').json()
    assert readiness['state'] == 'blocked'
    assert any(item['code'] == 'FINAL_EDIT_PENDING' for item in readiness['blockers'])


def test_enabled_final_edit_keeps_the_agent_run_pending_or_blocked_until_it_finishes(library):
    client, services, _ = library
    pid = project(library, other_language='fr', final_edit=True)['project']['project_id']
    workflow = f'/api/projects/{pid}/translation-workflow'
    pending = client.get(workflow).json()
    assert not pending['ready_for_review'] and pending['state'] == 'processing'
    assert [item['code'] for item in pending['blockers']] == ['FINAL_EDIT_PENDING']
    # Final edit is for English: the French translation of the same source is ready on its own.
    assert {e['target_language']: e['ready_for_review'] for e in pending['editions']} == {
        'en': False,
        'fr': True,
    }
    pipeline = services.pipeline
    with pipeline.r.transaction() as db:
        pipeline.final_edits.enqueue_ready(db)
        (job_id,) = [
            row[0]
            for row in db.execute("SELECT id FROM jobs WHERE project_id=? AND kind='final_edit'", (pid,))
        ]
        db.execute("UPDATE jobs SET state='blocked' WHERE id=?", (job_id,))
    blocked = client.get(workflow).json()
    assert not blocked['ready_for_review'] and blocked['state'] == 'blocked'
    assert any(job['kind'] == 'final_edit' and job['state'] == 'blocked' for job in blocked['jobs'])
    # This fixture has no final editor, so the run fails: a failed final edit is reported as blocked, never
    # done.
    with pipeline.r.transaction() as db:
        db.execute("UPDATE jobs SET state='queued' WHERE id=?", (job_id,))
    while pipeline.run_next():
        pass
    failed = client.get(workflow).json()
    assert not failed['ready_for_review'] and failed['state'] == 'blocked'
    assert failed['blockers'] == [
        {'code': 'JOB_FAILED', 'message': 'Translation work failed.', 'job_id': job_id},
    ]


def _decide(client, root, operation):
    findings = client.get(root + '/ready').json()['findings']
    decisions = [
        {'input_ref': f['input_ref'], 'outcome': 'keep', 'reason': 'Supported by the source wording.'}
        for f in findings
    ]
    written = client.put(
        root + '/ready-decisions', headers=AGENT, json={'operation_id': operation, 'decisions': decisions}
    )
    assert written.status_code == 200, written.text
    return [f['input_ref'] for f in findings]


def test_signoff_decisions_keep_their_evidence_so_the_library_backs_up(library):
    from kanava.backups import audit_database

    client, services, fixture = library
    fixture.transform_result = lambda op, result: (
        ReviewResponse(outcome='uncertain', findings=[]) if op == 'review' else result
    )
    pid = project(library)['project']['project_id']
    repo = services.workspace.repo
    # Prepared by Kanava, then decided again by an agent: each input_ref names retained evidence.
    while services.pipeline.run_next():
        pass
    prepared = client.get(f'/api/projects/{pid}/ready').json()['findings']
    assert prepared and all(item['decision'] for item in prepared)
    refs = _decide(client, f'/api/projects/{pid}', 'agent-decisions')
    with repo.connection() as db:
        for ref in refs + [item['input_ref'] for item in prepared]:
            assert digest(json_bytes(repo.document(db, ref))) == ref
    audit_database(repo.path)


def test_opening_a_library_restores_signoff_evidence_its_backups_were_missing(library, monkeypatch):
    from kanava import signoff
    from kanava.backups import audit_database
    from kanava.errors import KanavaError

    client, services, fixture = library
    fixture.transform_result = lambda op, result: (
        ReviewResponse(outcome='uncertain', findings=[]) if op == 'review' else result
    )
    pid = project(library)['project']['project_id']
    repo = services.workspace.repo
    # Before their evidence was kept, decisions named it by hash alone, and every backup stopped there.
    monkeypatch.setattr(signoff, 'retain_evidence', lambda *_: None)
    legacy = _decide(client, f'/api/projects/{pid}', 'legacy-decisions')
    monkeypatch.undo()
    with pytest.raises(KanavaError) as refused:
        audit_database(repo.path)
    assert refused.value.code == 'BACKUP_DEPENDENCY_MISSING'
    assert any(ref in refused.value.message for ref in legacy)

    # The events that recorded the decisions hold the evidence: opening the library keeps it again.
    reopened = create_app(repo.directory, allowed_hosts=['testserver'], enable_workers=False)
    with repo.connection() as db:
        for ref in legacy:
            assert digest(json_bytes(repo.document(db, ref))) == ref
    audit_database(repo.path)
    assert signoff.restore_evidence(reopened.state.services.workspace.repo) == 0
    assert client.get(f'/api/projects/{pid}/ready').json()['state'] == 'eligible'


def test_reworded_guidelines_leave_signoff_decisions_and_phonetics_as_they_are(library):
    client, services, fixture = library
    fixture.transform_result = lambda op, result: (
        ReviewResponse(outcome='uncertain', findings=[]) if op == 'review' else result
    )
    house = {
        'name': 'House',
        'scope': 'global',
        'entries': [{'entry_id': 'name', 'headword': 'པདྨ་', 'preferred': 'Padma', 'phonetic': 'Pema'}],
    }

    def save(operation, **changes):
        response = client.put(
            '/api/policies/house', headers={'X-Operation-Id': operation}, json={**house, **changes}
        )
        assert response.status_code == 200, response.text

    save('house')
    pid = project(library)['project']['project_id']
    root = f'/api/projects/{pid}'
    while services.pipeline.run_next():
        pass
    prepared = client.get(root + '/ready').json()
    assert prepared['state'] == 'eligible' and all(item['decision'] for item in prepared['findings'])
    calls = len(fixture.calls)

    # The guidelines are reworded: nothing a decision or the phonetics rest on has changed.
    save('reworded', expected_revision=1, guidelines={'style': 'Prefer plain words.'})
    assert not services.pipeline.run_next() and len(fixture.calls) == calls
    after = client.get(root + '/ready').json()
    assert after['state'] == 'eligible' and after['blockers'] == []
    assert [item['input_ref'] for item in after['findings']] == [
        item['input_ref'] for item in prepared['findings']
    ]
    assert [item['decision'] for item in after['findings']] == [
        item['decision'] for item in prepared['findings']
    ]
    approved = approval(client, root + '/ready', after['snapshot_ref']).json()
    assert (approved['state'], approved['ready']) == ('ready', 4)


def test_a_glossary_change_for_a_passage_puts_its_signoff_decision_out_of_date(library):
    client, services, fixture = library
    fixture.transform_result = lambda op, result: (
        ReviewResponse(outcome='uncertain', findings=[]) if op == 'review' else result
    )
    pid = project(library)['project']['project_id']
    root = f'/api/projects/{pid}'
    while services.pipeline.run_next():
        pass
    assert client.get(root + '/ready').json()['state'] == 'eligible'
    saved = client.put(
        '/api/policies/terms',
        headers={'X-Operation-Id': 'terms'},
        json={
            'name': 'Terms',
            'scope': 'project',
            'scope_id': pid,
            'entries': [{'entry_id': 'term', 'headword': 'བོད་', 'preferred': 'Tibet'}],
        },
    )
    assert saved.status_code == 200, saved.text
    assert client.get(root + '/ready').json()['state'] == 'blocked'
