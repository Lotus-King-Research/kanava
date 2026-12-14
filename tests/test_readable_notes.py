import pytest
from fastapi.testclient import TestClient
from test_realignment import candidate, execution

from kanava.api import create_app
from kanava.contracts import DraftSave, ProjectCreate, SegmentProposal
from kanava.note_contracts import ThreadPost
from kanava.pipeline import Pipeline
from kanava.storage import identity
from scripts.annotation_fixture import NoteCli
from scripts.serve_test import seed


@pytest.fixture
def library(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    services = app.state.services
    project = seed(services)
    with services.workspace.repo.transaction() as db:
        db.execute("UPDATE jobs SET state='cancelled'")
    editions = {edition['purpose']: edition['translation_edition_id'] for edition in project['editions']}
    with TestClient(app, base_url='http://127.0.0.1:8743', headers={'X-Kanava-Client': 'test'}) as client:
        yield client, services, project['project']['project_id'], editions['readable'], editions['close']


def save(services, edition, text, marks=()):
    state = services.editor.state(edition, 1)
    return services.editor.save(
        edition,
        1,
        DraftSave(
            client_id='test',
            operation_id=identity(),
            text=text,
            expected_sequence=state['draft']['sequence'] if state['draft'] else 0,
            expected_parent_revision=state['head']['revision'],
            marks=list(marks),
        ),
    )


def link_draft(services, edition, uncertainty):
    item = services.realignment.list(edition, 1)[0]
    request, response = candidate(services, item['request_id'], uncertainty=uncertainty)
    services.realignment.commit(request.request_id, response, execution(services, request, response))
    return request.request_id


def test_readable_note_approval_requires_current_links_and_acknowledges_findings_atomically(library):
    client, services, project, readable, word = library
    note = services.note_threads.post(
        project,
        ThreadPost(
            operation_id='note',
            note_id='readable-note',
            edition_id=readable,
            segment_id=1,
            body='Clarify this wording.',
        ),
    )
    assert Pipeline(services, NoteCli(services)).run_next()
    reply = services.note_threads.comments(project, note['annotation_id'])['entries'][0]
    path = f'/api/editions/{readable}/segments/1'
    state = client.get(path).json()
    assert state['ready_draft']['status'] == 'checking'
    body = {'revision': 1, 'accept_draft': {'sequence': state['draft']['sequence']}}
    missing = client.post(path + '/ready', json=body, headers={'X-Operation-Id': 'missing-links'})
    assert missing.json()['code'] == 'ALIGNMENT_INCOMPLETE'
    mapping = link_draft(services, readable, ['Review the proposed link.'])
    body['accept_draft']['alignment_request_id'] = mapping
    assert client.get(path).json()['ready_draft'] == {'status': 'ready', 'alignment_request_id': mapping}
    denied = client.post(
        path + '/ready',
        json=body,
        headers={'X-Operation-Id': 'agent-approval', 'X-Kanava-Client': 'agent-cli'},
    )
    assert denied.status_code == 403
    needs_review = client.post(path + '/ready', json=body, headers={'X-Operation-Id': 'inspect-ready'})
    assert needs_review.status_code == 409
    assert needs_review.json()['diagnostics'][0]['message'] == 'Review the proposed link.'
    assert client.get(path).json()['head']['revision'] == 1
    assert services.realignment.list(readable, 1)[0]['state'] == 'pending'

    approval = {**body, 'acknowledge_findings': True}
    headers = {'X-Operation-Id': 'approve-draft'}
    result = client.post(path + '/ready', json=approval, headers=headers)
    assert result.status_code == 200, result.text
    assert client.post(path + '/ready', json=approval, headers=headers).json() == result.json()
    approved = client.get(path).json()
    assert approved['ready'] and approved['head']['revision'] == 2
    assert approved['head']['target_text'] == 'Written Tibetan.'
    assert approved['head']['origin'] == 'ai_annotation'
    assert approved['draft']['alignment_valid']
    assert approved['reviews'][0]['reviewer_kind'] == 'human'
    assert services.realignment.list(readable, 1)[0]['state'] == 'accepted'
    assert client.get(f'/api/editions/{word}/segments/1').json()['draft'] is None
    preview = client.get(path + '/word-draft', params={'note_id': reply['annotation_id']})
    assert preview.status_code == 200, preview.text
    assert preview.json()['after'] == 'Written Tibetan.'


def test_readable_approval_rejects_text_saved_after_the_editor_saw_the_draft(library):
    client, services, _, readable, _ = library
    draft = save(services, readable, 'Tibetan writing.')
    old = link_draft(services, readable, [])
    updated = save(services, readable, 'Tibetan manuscript.')
    path = f'/api/editions/{readable}/segments/1'
    body = {'revision': 1, 'accept_draft': {'sequence': draft['sequence'], 'alignment_request_id': old}}
    stale = client.post(path + '/ready', json=body, headers={'X-Operation-Id': 'stale'})
    assert stale.status_code == 409 and stale.json()['code'] == 'DRAFT_CONFLICT'
    mapping = link_draft(services, readable, [])
    body['accept_draft'] = {'sequence': updated['sequence'], 'alignment_request_id': mapping}
    result = client.post(path + '/ready', json=body, headers={'X-Operation-Id': 'new'})
    assert result.status_code == 200, result.text
    assert result.json()['pair']['target_text'] == updated['text']
    assert client.get(path).json()['ready']


def test_readable_first_draft_can_use_word_grouping_prepared_after_autosave(library):
    client, services, _, _, _ = library
    tibetan = 'བོད་ ཡིག།'
    project = services.projects.create(
        ProjectCreate(title='First draft', word_matching=True, text=tibetan, auto_process=False),
        'first-project',
    )
    readable = project['editions'][0]['translation_edition_id']
    version = project['source_edition']['active_text_version_id']
    with services.workspace.repo.transaction() as db:
        provenance = services.workspace.repo.artifact(db, {'actor': 'test'})
    services.projects.segment(
        version,
        [
            SegmentProposal(
                text=tibetan,
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
        ],
        provenance,
    )
    draft = services.editor.save(
        readable,
        1,
        DraftSave(
            client_id='test',
            operation_id='first-draft',
            expected_sequence=0,
            expected_parent_revision=0,
            text='Tibetan text.',
        ),
    )
    assert draft['source_token_snapshot_id'] is None
    services.projects.tokenize(version, 1, ['བོད་', 'ཡིག', '།'], provenance)
    mapping = link_draft(services, readable, [])
    path = f'/api/editions/{readable}/segments/1'
    body = {'revision': 0, 'accept_draft': {'sequence': draft['sequence'], 'alignment_request_id': mapping}}
    result = client.post(path + '/ready', json=body, headers={'X-Operation-Id': 'approve-first'})
    assert result.status_code == 200, result.text
    assert result.json()['pair']['source_token_snapshot_id']
    assert client.get(path).json()['ready']


def test_word_preview_binds_both_drafts_and_preserves_word_context_and_marks(library):
    client, services, _, readable, word = library
    readable_draft = save(services, readable, 'Tibetan writing.')
    original = save(services, word, 'A Tibetan text remains.')
    preview_path = f'/api/editions/{readable}/segments/1/word-draft'
    word_path = f'/api/editions/{word}/segments/1'
    preview = client.get(preview_path).json()
    assert preview['before'] == original['text']
    assert preview['after'] == 'A Tibetan writing remains.'
    assert client.get(word_path).json()['draft'] == original

    marks = [{'start': 15, 'end': 22, 'kind': 'italic'}]
    updated = save(services, word, original['text'], marks)
    body = {'operation_id': 'word-save', 'client_id': 'test', 'preview_ref': preview['preview_ref']}
    assert client.post(preview_path, json=body).status_code == 409
    assert client.get(word_path).json()['draft'] == updated
    preview = client.get(preview_path).json()
    body['preview_ref'] = preview['preview_ref']
    result = client.post(preview_path, json=body)
    assert result.status_code == 200, result.text
    assert client.post(preview_path, json=body).json() == result.json()
    final = client.get(word_path).json()
    assert final['head']['revision'] == 1 and not final['ready']
    assert final['draft']['text'] == preview['after']
    assert final['draft']['marks'] == [{'start': 18, 'end': 25, 'kind': 'italic', 'href': None}]
    assert services.editor.state(readable, 1)['draft'] == readable_draft


def test_word_preview_refuses_an_ambiguous_replacement(library):
    client, services, _, readable, word = library
    save(services, readable, 'Tibetan writing.')
    save(services, word, 'Tibetan text within a text.')
    preview = client.get(f'/api/editions/{readable}/segments/1/word-draft')
    assert preview.status_code == 409
    assert preview.json()['code'] == 'WORD_DRAFT_UNAVAILABLE'
