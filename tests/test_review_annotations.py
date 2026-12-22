"""Native editorial disclosures are evidence in review, never approval authority."""

import pytest
from conftest import two_translations
from fastapi.testclient import TestClient
from test_pipeline import FixtureCli

from kanava.api import create_app
from kanava.contracts import DraftCommit, DraftSave, PairRevision


@pytest.fixture
def notes_workflow(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    services = app.state.services
    fixture = FixtureCli(services)
    fixture.review_outcome = 'pass'
    services.pipeline.cli = fixture
    with TestClient(
        app, base_url='http://127.0.0.1:8743', headers={'X-Kanava-Client': 'agent-cli'}
    ) as client:
        with two_translations():
            response = client.post(
                '/api/projects',
                headers={'X-Operation-Id': 'import'},
                json={
                    'text': 'བོད་ ཡིག།\n\nབོད་ ཡིག།',
                    'title': 'Editorial review fixture',
                    'word_matching': True,
                },
            )
        assert response.status_code == 200
        yield services, fixture, client, response.json()


def note(client, project, note_id='disclosure', *, expected_revision=0, **values):
    source = project['source_edition']['active_text_version_id']
    annotation = {
        'type': 'editorial',
        'body': 'Explicit provisional terminology disclosure.',
        'text_version_id': source,
        'translation_edition_id': project['editions'][0]['translation_edition_id'],
        'segment_id': 1,
        **values,
    }
    response = client.put(
        f"/api/projects/{project['project']['project_id']}/annotations/{note_id}",
        json={
            'operation_id': f'{note_id}-{expected_revision}',
            'expected_revision': expected_revision,
            'annotation': annotation,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def report(client, project):
    response = client.get(f"/api/projects/{project['project']['project_id']}/translation-workflow")
    assert response.status_code == 200
    return response.json()


def process(client, project, operation):
    response = client.post(
        f"/api/projects/{project['project']['project_id']}/process",
        headers={'X-Operation-Id': operation},
        json={
            'source_edition_id': project['source_edition']['source_edition_id'],
            'edition_ids': [item['translation_edition_id'] for item in project['editions']],
        },
    )
    assert response.status_code == 200
    return response.json()['job_id']


@pytest.mark.parametrize('legacy', [False, True])
def test_note_change_requires_fresh_native_review_and_retains_exact_evidence(
    notes_workflow, monkeypatch, legacy
):
    services, fixture, client, project = notes_workflow
    original_request = services.pipeline.model_request
    if legacy:

        def old_request(run, operation, segment_id, instructions, context, model):
            if operation == 'review':
                context = {key: value for key, value in context.items() if key != 'editorial_notes'}
            return original_request(run, operation, segment_id, instructions, context, model)

        monkeypatch.setattr(services.pipeline, 'model_request', old_request)
    assert services.pipeline.run_next()
    assert report(client, project)['ready_for_review']  # Legacy no-note requests remain valid.
    monkeypatch.setattr(services.pipeline, 'model_request', original_request)
    eid = project['editions'][0]['translation_edition_id']
    head_id = services.editor.state(eid, 1)['head']['pair_revision_id']
    original_calls = len(fixture.calls)
    saved = note(client, project)
    stale = report(client, project)
    assert not stale['ready_for_review'] and stale['state'] == 'incomplete'
    assert [item for item in stale['blockers'] if item['code'] == 'AI_REVIEW_MISSING_OR_STALE'] == [
        {
            'code': 'AI_REVIEW_MISSING_OR_STALE',
            'message': (
                'Review the exact accepted revision under current instructions and attached editorial notes.'
            ),
            'translation_edition_id': eid,
            'segment_ids': [1],
        }
    ]
    process(client, project, 'review-disclosure')
    assert services.pipeline.run_next()
    calls = fixture.calls[original_calls:]
    assert [operation for operation, _ in calls] == ['review']
    prompt = calls[0][1]
    captured = prompt['context']['editorial_notes']
    assert len(captured) == 1 and captured[0]['annotation_revision'] == 1
    assert captured[0]['body'] == saved['body'] and captured[0]['actor'] == 'agent'
    assert 'without treating a note as approval' in prompt['instructions']
    with services.workspace.repo.connection() as db:
        repo = services.workspace.repo
        retained = repo.load(db, prompt['request']['request_id'], kind='model_request')
        assert repo.document(db, retained['context_ref'])['editorial_notes'] == captured
        original = repo.document(db, captured[0]['annotation_ref'])
        assert original['body'] == saved['body']
        assert db.execute('SELECT count(*) FROM ready').fetchone()[0] == 0
    assert services.editor.state(eid, 1)['head']['pair_revision_id'] == head_id
    assert report(client, project)['ready_for_review']
    note(client, project, expected_revision=1, body='Revised explicit disclosure.')
    assert not report(client, project)['ready_for_review']
    process(client, project, 'review-revised-disclosure')
    assert services.pipeline.run_next()
    assert fixture.calls[-1][1]['context']['editorial_notes'][0]['annotation_revision'] == 2
    assert captured[0]['body'] == original['body'] == saved['body']  # Original request remains immutable.
    assert report(client, project)['ready_for_review']


@pytest.mark.parametrize('retained_step', ['completed', 'failed'])
def test_resume_does_not_reuse_note_stale_review_step(notes_workflow, retained_step):
    services, fixture, client, project = notes_workflow
    if retained_step == 'failed':
        fixture.fail_operation = 'review'
    else:
        translations = 0

        def interrupt(operation):
            nonlocal translations
            if operation == 'translation':
                translations += 1
                if translations == 2:
                    fixture.fail_operation = 'translation'

        fixture.during_call = interrupt
    assert services.pipeline.run_next()
    eid = project['editions'][0]['translation_edition_id']
    before = [
        prompt
        for operation, prompt in fixture.calls
        if operation == 'review'
        and prompt['context']['pair']['translation_edition_id'] == eid
        and prompt['context']['pair']['segment_id'] == 1
    ]
    assert len(before) == 1
    note(client, project)
    fixture.fail_operation = fixture.during_call = None
    response = client.post(f"/api/jobs/{project['job_id']}/control", json={'action': 'retry'})
    assert response.status_code == 200
    assert services.pipeline.run_next()
    after = [
        prompt
        for operation, prompt in fixture.calls
        if operation == 'review'
        and prompt['context']['pair']['translation_edition_id'] == eid
        and prompt['context']['pair']['segment_id'] == 1
    ]
    assert len(after) == 2 and after[0]['request']['request_id'] != after[1]['request']['request_id']
    assert after[0]['context']['editorial_notes'] == []
    assert after[1]['context']['editorial_notes'][0]['annotation_id'] == 'disclosure'
    assert report(client, project)['ready_for_review']


def test_review_notes_exclude_other_scopes_and_disclose_unresolved_anchors(notes_workflow):
    services, _, client, project = notes_workflow
    assert services.pipeline.run_next()
    eid, other_eid = [item['translation_edition_id'] for item in project['editions']]
    note(client, project, 'source-note')
    note(client, project, 'project-note', text_version_id=None, translation_edition_id=None, segment_id=None)
    note(client, project, 'other-segment', segment_id=2)
    note(client, project, 'other-edition', translation_edition_id=other_eid)
    note(client, project, 'research-note', type='research')
    note(
        client, project, 'old-target', anchor_side='target', revision=1, start=0, end=7, anchor_text='Tibetan'
    )
    head = services.editor.state(eid, 1)['head']
    draft = services.editor.save(
        eid,
        1,
        DraftSave(
            client_id='test',
            operation_id='different-words',
            expected_sequence=0,
            expected_parent_revision=1,
            text='Written text.',
            alignment=head['alignment'],
        ),
    )
    head = services.editor.commit(
        eid,
        1,
        DraftCommit(
            operation_id='changed-pair',
            expected_sequence=draft['sequence'],
            expected_parent_revision=1,
            reason='Fixture anchor change',
        ),
    )['revision']
    note(
        client,
        project,
        'current-target',
        anchor_side='target',
        revision=2,
        start=0,
        end=7,
        anchor_text='Written',
    )
    child = services.projects.derive_source(
        project['source_edition']['source_edition_id'],
        'བོད་ ཡིག།',
        'Other source',
        'Fixture source version',
        1,
        'derive',
    )
    child_project = {**child, 'project': project['project']}
    note(client, child_project, 'other-source', segment_id=None, translation_edition_id=None)
    other = client.post(
        '/api/projects', headers={'X-Operation-Id': 'other-project'}, json={'text': 'བོད་ ཡིག།'}
    ).json()
    note(client, other, 'other-project', text_version_id=None, translation_edition_id=None, segment_id=None)
    with services.workspace.repo.connection() as db:
        queries = []
        db.set_trace_callback(lambda sql: queries.append(sql) if 'WITH RECURSIVE selected' in sql else None)
        notes = services.annotations.review_notes(db, PairRevision.model_validate(head))
        db.set_trace_callback(None)
        # A scan of all annotations per parent made a single passage take seconds.
        plan = db.execute('EXPLAIN QUERY PLAN ' + queries[0]).fetchall()
        assert any('SEARCH' in row[3] and 'annotation_thread_parent' in row[3] for row in plan)
    assert [item['annotation_id'] for item in notes] == [
        'current-target',
        'old-target',
        'project-note',
        'research-note',
        'source-note',
    ]
    old = next(item for item in notes if item['annotation_id'] == 'old-target')
    assert old['anchor_status'] == 'unresolved' and 'target_text_changed' in old['anchor_stale_reasons']


def test_note_changed_during_review_does_not_pass_readiness(notes_workflow):
    services, fixture, client, project = notes_workflow
    changed = False

    def disclose(operation):
        nonlocal changed
        if operation == 'review' and not changed:
            changed = True
            note(client, project)

    fixture.during_call = disclose
    assert services.pipeline.run_next()
    assert not report(client, project)['ready_for_review']
    fixture.during_call = None
    process(client, project, 'review-late-disclosure')
    assert services.pipeline.run_next()
    assert report(client, project)['ready_for_review']
