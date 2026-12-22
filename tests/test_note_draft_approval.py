import pytest
from fastapi.testclient import TestClient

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
    project = seed(services, uncertainty=True)
    with services.workspace.repo.transaction() as db:
        db.execute("UPDATE jobs SET state='cancelled'")
    other, edition = (edition['translation_edition_id'] for edition in project['editions'])
    with TestClient(app, base_url='http://127.0.0.1:8743', headers={'X-Kanava-Client': 'test'}) as client:
        yield client, services, project['project']['project_id'], edition, other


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


def test_note_approval_accepts_the_seen_draft_and_acknowledges_findings_atomically(library):
    client, services, project, edition, other = library
    note = services.note_threads.post(
        project,
        ThreadPost(
            operation_id='note',
            note_id='draft-note',
            edition_id=edition,
            segment_id=1,
            body='Clarify this wording.',
        ),
    )
    assert Pipeline(services, NoteCli(services)).run_next()
    assert services.note_threads.comments(project, note['annotation_id'])['entries']
    path = f'/api/editions/{edition}/segments/1'
    state = client.get(path).json()
    assert state['accept_on_ready'] and state['draft']['text'] == 'Written Tibetan.'
    body = {'revision': 1, 'accept_draft': {'sequence': state['draft']['sequence']}}
    denied = client.post(
        path + '/ready',
        json=body,
        headers={'X-Operation-Id': 'agent-approval', 'X-Kanava-Client': 'agent-cli'},
    )
    assert denied.status_code == 403
    needs_review = client.post(path + '/ready', json=body, headers={'X-Operation-Id': 'inspect-ready'})
    assert needs_review.status_code == 409
    assert needs_review.json()['diagnostics'][0]['message'] == (
        'Retained source uncertainty from the initial translation fixture.'
    )
    # Nothing of the refused approval stays: the draft is not accepted either.
    assert client.get(path).json()['head']['revision'] == 1

    approval = {**body, 'acknowledge_findings': True}
    headers = {'X-Operation-Id': 'approve-draft'}
    result = client.post(path + '/ready', json=approval, headers=headers)
    assert result.status_code == 200, result.text
    assert client.post(path + '/ready', json=approval, headers=headers).json() == result.json()
    approved = client.get(path).json()
    assert approved['ready'] and approved['head']['revision'] == 2
    assert approved['head']['target_text'] == 'Written Tibetan.'
    assert approved['head']['origin'] == 'ai_annotation'
    assert approved['head']['alignment'] == [] and not approved['accept_on_ready']
    assert approved['reviews'][0]['reviewer_kind'] == 'human'
    with services.workspace.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM jobs WHERE kind='alignment'").fetchone()[0] == 0
    # The project's other edition is left as it was.
    assert client.get(f'/api/editions/{other}/segments/1').json()['draft'] is None


def test_approval_rejects_text_saved_after_the_editor_saw_the_draft(library):
    client, services, _, edition, _ = library
    draft = save(services, edition, 'Tibetan writing.')
    updated = save(services, edition, 'Tibetan manuscript.')
    path = f'/api/editions/{edition}/segments/1'
    body = {'revision': 1, 'accept_draft': {'sequence': draft['sequence']}, 'acknowledge_findings': True}
    stale = client.post(path + '/ready', json=body, headers={'X-Operation-Id': 'stale'})
    assert stale.status_code == 409 and stale.json()['code'] == 'DRAFT_CONFLICT'
    body['accept_draft'] = {'sequence': updated['sequence']}
    result = client.post(path + '/ready', json=body, headers={'X-Operation-Id': 'new'})
    assert result.status_code == 200, result.text
    assert result.json()['pair']['target_text'] == updated['text']
    assert client.get(path).json()['ready']


def test_first_draft_can_use_word_grouping_prepared_after_autosave(library):
    client, services, _, _, _ = library
    tibetan = 'བོད་ ཡིག།'
    project = services.projects.create(
        ProjectCreate(title='First draft', text=tibetan, auto_process=False),
        'first-project',
    )
    edition = project['editions'][0]['translation_edition_id']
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
        edition,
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
    path = f'/api/editions/{edition}/segments/1'
    body = {'revision': 0, 'accept_draft': {'sequence': draft['sequence']}}
    result = client.post(path + '/ready', json=body, headers={'X-Operation-Id': 'approve-first'})
    assert result.status_code == 200, result.text
    assert result.json()['pair']['source_token_snapshot_id']
    assert client.get(path).json()['ready']
