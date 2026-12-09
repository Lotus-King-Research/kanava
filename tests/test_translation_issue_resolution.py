"""Closing translator questions retains evidence and requires a fresh AI review."""

import pytest
from test_review_annotations import note, process
from test_review_annotations import notes_workflow as notes_workflow

from kanava.contracts import AnnotationInput, DraftSave, PairRevision, TranslationIssue
from kanava.pipeline import Pipeline
from scripts.annotation_fixture import NoteCli


@pytest.fixture
def investigated(notes_workflow):
    services, fixture, client, project = notes_workflow

    def questions(operation, result):
        if operation == 'translation':
            for output in result.outputs:
                output.translation_issues = [
                    TranslationIssue(code='ambiguous_reading', source_token_ids=[1], note='First reading?'),
                    TranslationIssue(code='other_uncertainty', source_token_ids=[2], note='Second reading?'),
                ]
        elif operation == 'review':
            result.findings = []
        return result

    fixture.transform_result = questions
    assert services.pipeline.run_next()
    eid = project['editions'][0]['translation_edition_id']
    investigation = note(
        client,
        project,
        'investigation',
        assigned_to='translator',
        body='Investigate the first reading; leave the English unchanged.',
    )
    assert Pipeline(services, NoteCli(services, edit=False)).run_next()
    thread = services.note_threads.comments(project['project']['project_id'], investigation['annotation_id'])
    assert thread['thread']['state'] == 'completed'
    evidence = thread['entries'][0]
    process(client, project, 'review-investigation')
    assert services.pipeline.run_next()
    state = services.editor.state(eid, 1)
    with services.workspace.repo.connection() as db:
        review, _ = services.pipeline.existing_review(db, PairRevision.model_validate(state['head']))
    assert review['outcome'] == 'pass' and not review['findings']
    request = {
        'operation_id': 'resolve-first',
        'expected_revision': state['head']['revision'],
        'expected_draft_sequence': state['draft']['sequence'] if state['draft'] else 0,
        'review_event_id': review['review_event_id'],
        'issue_indexes': [0],
        'evidence_annotation_ids': [evidence['annotation_id']],
        'reason': 'The first reading is supported by the completed source investigation.',
    }
    return services, fixture, client, project, eid, state, request


def resolve(client, eid, request):
    return client.post(f'/api/editions/{eid}/segments/1/translation-issues/resolve', json=request)


def test_keeping_a_translator_point_settles_the_question_until_reopened(investigated):
    _, _, client, project, eid, before, _ = investigated
    passage = f'/api/editions/{eid}/segments/1'
    workflow = f"/api/projects/{project['project']['project_id']}/translation-workflow"
    browser = {'X-Kanava-Client': 'browser-client'}
    first, second = [p for p in before['points'] if any(v['kind'] == 'doubt' for v in p['voices'])]

    def decide(point, outcome, operation_id):
        return (
            client.post(
                f"{passage}/points/{point['point_id']}",
                headers=browser,
                json={'operation_id': operation_id, 'outcome': outcome},
            )
            .raise_for_status()
            .json()
        )

    def unresolved():
        report = client.get(workflow).raise_for_status().json()
        return next(e['translation_issues'] for e in report['editions'] if e['translation_edition_id'] == eid)

    initial = unresolved()
    assert initial == 4
    assert decide(first, 'keep', 'keep-first')['decision']['actor'] == 'local-user'
    assert unresolved() == initial - 1
    assert decide(first, 'reopen', 'reopen-first')['decision'] is None
    assert unresolved() == initial
    decide(first, 'keep', 'keep-first-again')
    decide(second, 'keep', 'keep-second')
    assert unresolved() == initial - 2
    assert client.get(passage).raise_for_status().json()['head'] == before['head']
    ready = (
        client.post(
            passage + '/ready',
            headers={**browser, 'X-Operation-Id': 'approve-answered'},
            json={'revision': before['head']['revision'], 'ready': True},
        )
        .raise_for_status()
        .json()
    )
    assert ready['ready'] and ready['kept'] == 0


def test_resolution_preserves_translation_history_and_requires_fresh_review(investigated):
    services, fixture, client, project, eid, before, request = investigated
    response = resolve(client, eid, request)
    assert response.status_code == 200, response.text
    result = response.json()
    after = services.editor.state(eid, 1)
    head = after['head']
    assert head['revision'] == before['head']['revision'] + 1
    for field in ('target_text', 'alignment', 'source_token_snapshot_id', 'source_sha256'):
        assert head[field] == before['head'][field]
    assert head['translation_issues'] == before['head']['translation_issues'][1:]
    assert [v['note'] for p in after['points'] for v in p['voices'] if v['kind'] == 'doubt'] == [
        'Second reading?'
    ]
    assert not after['ready']
    assert resolve(client, eid, request).json() == result  # Lost response retry is safe.
    with services.workspace.repo.connection() as db:
        old = services.workspace.repo.load(
            db, before['head']['pair_revision_id'], PairRevision, 'pair_revision'
        )
        assert len(old.translation_issues) == 2
        annotation, _ = services.workspace.repo.entity(
            db, result['resolution_annotation_id'], kind='annotation'
        )
        assert annotation['state'] == 'completed' and annotation['actor'] == 'agent'
        assert 'First reading?' in annotation['reference']['passage']
        assert annotation['issue_resolution']['issue_indexes'] == [0]
        assert annotation['issue_resolution']['evidence_annotation_refs']
        assert services.pipeline.existing_review(db, PairRevision.model_validate(head))[0] is None
        assert db.execute('SELECT count(*) FROM ready').fetchone()[0] == 0
    assert services.pipeline.run_next()
    latest = fixture.calls[-1][1]['context']
    assert latest['pair']['pair_revision_id'] == head['pair_revision_id']
    assert len(latest['pair']['translation_issues']) == 1
    assert any(n['annotation_id'] == result['resolution_annotation_id'] for n in latest['editorial_notes'])


def test_editing_resolution_comment_preserves_its_evidence_links(investigated):
    _, _, client, project, eid, _, request = investigated
    result = resolve(client, eid, request).json()
    pid = project['project']['project_id']
    aid = result['resolution_annotation_id']
    before = client.get(f'/api/projects/{pid}/editorial/notes/{aid}').json()
    annotation = {k: v for k, v in before.items() if k in AnnotationInput.model_fields}
    annotation['body'] = 'The first reading follows the explicit construction. Passage 1.'
    saved = client.put(
        f'/api/projects/{pid}/annotations/{aid}',
        json={
            'operation_id': 'clarify-resolution-comment',
            'expected_revision': before['entity_version'],
            'annotation': annotation,
        },
    )
    assert saved.status_code == 200, saved.text
    after = saved.json()
    assert after['body'] == annotation['body']
    assert after['issue_resolution'] == before['issue_resolution']
    assert after['reference'] == before['reference']
    assert after['actor'] == before['actor']


@pytest.mark.parametrize(
    'changed', ['revision', 'draft', 'review', 'indexes', 'duplicate_indexes', 'evidence']
)
def test_resolution_rejects_stale_inputs_and_unverified_evidence(investigated, changed):
    services, _, client, project, eid, before, request = investigated
    if changed == 'revision':
        request['expected_revision'] += 1
    elif changed == 'draft':
        services.editor.save(
            eid,
            1,
            DraftSave(
                operation_id='human-draft',
                client_id='other',
                expected_sequence=request['expected_draft_sequence'],
                expected_parent_revision=request['expected_revision'],
                text='Human words remain.',
            ),
        )
        request['expected_draft_sequence'] += 1
    elif changed == 'review':
        request['review_event_id'] = 'not-current'
    elif changed == 'indexes':
        request['issue_indexes'] = [2]
    elif changed == 'duplicate_indexes':
        request['issue_indexes'] = [0, 0]
    else:
        plain = note(client, project, 'unattributed', body='Unverified claim.', state='completed')
        process(client, project, 'review-unattributed')
        assert services.pipeline.run_next()
        current = services.editor.state(eid, 1)
        with services.workspace.repo.connection() as db:
            review, _ = services.pipeline.existing_review(db, PairRevision.model_validate(current['head']))
        request['review_event_id'] = review['review_event_id']
        request['evidence_annotation_ids'] = [plain['annotation_id']]
    response = resolve(client, eid, request)
    assert response.status_code in (422, 409), response.text
    assert services.editor.state(eid, 1)['head'] == before['head']


def test_reopened_investigation_requires_current_review_and_completed_evidence(investigated):
    services, _, client, project, eid, before, request = investigated
    note(
        client,
        project,
        'investigation',
        expected_revision=2,
        assigned_to='unassigned',
        state='open',
        body='The reading remains unresolved.',
    )
    response = resolve(client, eid, request)
    assert response.status_code == 409 and response.json()['code'] == 'ISSUE_RESOLUTION_REVIEW_REQUIRED'
    process(client, project, 'review-reopened')
    assert services.pipeline.run_next()
    with services.workspace.repo.connection() as db:
        review, _ = services.pipeline.existing_review(db, PairRevision.model_validate(before['head']))
    request['review_event_id'] = review['review_event_id']
    response = resolve(client, eid, request)
    assert response.status_code == 422 and response.json()['code'] == 'ISSUE_RESOLUTION_EVIDENCE_REQUIRED'
