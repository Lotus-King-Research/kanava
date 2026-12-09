(
    """A shared project names another person's work by username and keeps You for the person asking (#400)"""
    ".\n"
    "\n"
    "Each answer gains a `<role>_username` only where some other person acted: their username while they can "
    "open the\n"
    "project, null once they cannot. No account id leaves the server, an agent's work is never a person's, "
    "and local\n"
    "Kanava names no one."
)

from fastapi.testclient import TestClient

from kanava.api import create_app
from kanava.contracts import SegmentProposal
from kanava.hosted import COOKIE
from tests import test_hosted as protocol
from tests.test_hosted import ORIGIN, login

hosted = protocol.hosted
USER = {'Origin': ORIGIN, 'X-Kanava-Client': 'browser'}


def shared_project(app, owner, first, second):
    """A one-passage project of the owner's, word matching off, shared with `second`, and second's client."""
    login(owner)
    created = owner.post(
        '/api/projects',
        headers={**USER, 'X-Operation-Id': 'names'},
        json={'title': 'Names', 'text': 'བོད་ ཡིག།', 'auto_process': False, 'word_matching': False},
    )
    assert created.status_code == 200, created.text
    data = created.json()
    project, edition = data['project']['project_id'], data['editions'][0]['translation_edition_id']
    version = data['source_edition']['active_text_version_id']
    services = app.state.libraries[first, 'library'].state.services
    with services.workspace.repo.transaction() as db:
        ref = services.workspace.repo.artifact(db, {'actor': 'test fixture'})
    services.projects.segment(
        version,
        [
            SegmentProposal(
                text='བོད་ ཡིག།',
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
        ],
        ref,
    )
    services.projects.tokenize(version, 1, ['བོད་', 'ཡིག', '།'], ref)
    granted = owner.put(f'/api/projects/{project}/access', headers=USER, json={'username': 'second'})
    assert granted.status_code == 200, granted.text
    editor = TestClient(app, base_url=ORIGIN, cookies={COOKIE: app.state.accounts.issue(second, 'session')})
    return project, edition, editor


def accept(client, passage, text, sequence, revision, operation):
    saved = client.put(
        passage + '/draft',
        headers=USER,
        json={
            'client_id': operation,
            'operation_id': operation + '-save',
            'expected_sequence': sequence,
            'expected_parent_revision': revision,
            'text': text,
            'alignment': None,
        },
    )
    assert saved.status_code == 200, saved.text
    committed = client.post(
        passage + '/commit',
        headers={**USER, 'X-Operation-Id': operation},
        json={
            'operation_id': operation,
            'expected_sequence': sequence + 1,
            'expected_parent_revision': revision,
            'reason': 'Edit',
        },
    )
    assert committed.status_code == 200, committed.text


def note(client, project, edition, note_id, body, headers=USER, parent=None):
    posted = client.post(
        f'/api/projects/{project}/threads',
        headers=headers,
        json={
            'operation_id': note_id,
            'note_id': note_id,
            'edition_id': edition,
            'segment_id': 1,
            'body': body,
            'assigned_to': 'unassigned',
            **({'parent_id': parent} if parent else {}),
        },
    )
    assert posted.status_code == 200, posted.text


def views(client, project, edition):
    """What a person reads of the passage, each answer once, with its text for checking what it says."""
    passage = f'/api/editions/{edition}/segments/1'
    answers = {
        'state': client.get(passage),
        'versions': client.get(passage + '/versions'),
        'history': client.get(passage + '/history'),
        'page': client.get(passage + '/history-page'),
        'threads': client.get(f'/api/projects/{project}/threads', params={'edition_id': edition}),
        'comments': client.get(f'/api/projects/{project}/threads/editor-note/comments'),
    }
    assert all(answer.status_code == 200 for answer in answers.values()), {
        k: v.text for k, v in answers.items()
    }
    text = ''.join(answer.text for answer in answers.values())
    answers = {key: answer.json() for key, answer in answers.items()}
    versions = {(v['kind'], v['activity'], v['text']): v for v in answers['versions']['items']}
    notes = {n['annotation_id']: n for n in [*answers['threads']['entries'], *answers['comments']['entries']]}
    reviews = [
        r for revision in answers['history'] for r in revision['reviews'] if r['reviewer_kind'] == 'human'
    ]
    # Ready decisions on the accepted revision, as the full and the paged history each give them.
    accepted = [
        next(r for r in revisions if r['revision'] == 2)
        for revisions in (answers['history'], answers['page']['items'])
    ]
    ready = [
        [
            (event['ready'], event['by'], names(event, 'by'), event.get('agent_label'))
            for event in revision['ready_events']
        ]
        for revision in accepted
    ]
    return answers['state'], versions, notes, reviews, ready, text


def names(item, *roles):
    return {role: item[role + '_username'] for role in roles if role + '_username' in item}


def test_shared_work_names_the_other_person_and_keeps_you_for_the_asker(hosted):
    app, owner, first, second = hosted
    project, edition, editor = shared_project(app, owner, first, second)
    passage = f'/api/editions/{edition}/segments/1'
    accept(editor, passage, 'Tibetan letters.', 0, 0, 'editor-accept')
    accept(owner, passage, 'Tibetan script.', 2, 1, 'owner-accept')
    ready = editor.post(
        passage + '/ready',
        headers={**USER, 'X-Operation-Id': 'editor-ready'},
        json={'revision': 2, 'ready': True, 'acknowledge_findings': True},
    )
    assert ready.status_code == 200, ready.text
    note(editor, project, edition, 'editor-note', 'Is “letters” right here?')
    note(owner, project, edition, 'owner-reply', 'Script reads better.', parent='editor-note')
    issued = app.state.accounts.issue_agent(first, label='Owner agent', library='library', persistent=True)
    note(
        owner,
        project,
        edition,
        'agent-note',
        'Checked the glossary.',
        headers={'Authorization': f"Bearer {issued['token']}", 'X-Kanava-Client': 'agent-cli'},
    )

    edits = [
        ('draft', 'Saved draft', 'Tibetan letters.'),
        ('accepted', 'Accepted revision', 'Tibetan letters.'),
        ('draft', 'Accepted checkpoint', 'Tibetan letters.'),
    ]
    own = [
        ('draft', 'Saved draft', 'Tibetan script.'),
        ('accepted', 'Accepted revision', 'Tibetan script.'),
        ('draft', 'Accepted checkpoint', 'Tibetan script.'),
    ]
    for client, other, theirs, mine in [(owner, 'second', edits, own), (editor, 'first', own, edits)]:
        state, versions, notes, reviews, ready, text = views(client, project, edition)
        # Nothing about an account but a username: never an account id.
        assert first not in text and second not in text
        assert len(versions) == 6
        for key in theirs:
            assert names(versions[key], 'author', 'saved_by') == {'author': other, 'saved_by': other}, key
        for key in mine:
            assert names(versions[key], 'author', 'saved_by') == {}, key
        assert names(notes['owner-reply'], 'author') == ({} if client is owner else {'author': 'first'})
        assert names(notes['editor-note'], 'author') == ({'author': 'second'} if client is owner else {})
        assert notes['agent-note']['actor'] == 'agent' and names(notes['agent-note'], 'author') == {}
        assert names(state, 'ready_by') == ({'ready_by': 'second'} if client is owner else {})
        assert [names(review, 'reviewer') for review in reviews] == [
            {'reviewer': 'second'} if client is owner else {}
        ]
        assert ready == [[(True, 'human', {'by': 'second'} if client is owner else {}, None)]] * 2

    # Someone who can no longer open the project keeps their work, unnamed but never You.
    assert owner.delete(f'/api/projects/{project}/access/{second}', headers=USER).status_code == 200
    state, versions, notes, reviews, ready, text = views(owner, project, edition)
    assert second not in text and 'second' not in text
    assert names(state, 'ready_by') == {'ready_by': None}
    assert names(versions[edits[0]], 'author', 'saved_by') == {'author': None, 'saved_by': None}
    assert names(notes['editor-note'], 'author') == {'author': None}
    assert [names(review, 'reviewer') for review in reviews] == [{'reviewer': None}]
    assert names(versions[own[0]], 'author', 'saved_by') == {}
    assert ready == [[(True, 'human', {'by': None}, None)]] * 2

    # An agent may reopen a person's Ready (#399): that is the agent's, never a person's, named by its grant's
    # label.
    reopened = owner.post(
        passage + '/ready',
        json={'revision': 2, 'ready': False},
        headers={
            'Authorization': f"Bearer {issued['token']}",
            'X-Kanava-Client': 'agent-cli',
            'X-Operation-Id': 'agent-reopen',
        },
    )
    assert reopened.status_code == 200, reopened.text
    state, versions, notes, reviews, ready, text = views(owner, project, edition)
    assert state['ready'] is False and 'ready_by_username' not in state
    assert ready == [[(True, 'human', {'by': None}, None), (False, 'agent', {}, 'Owner agent')]] * 2


def test_local_kanava_names_no_one(tmp_path):
    app = create_app(tmp_path / 'library', enable_workers=False)
    with TestClient(app, base_url='http://127.0.0.1', headers={'X-Kanava-Client': 'kanava-test'}) as client:
        created = client.post(
            '/api/projects',
            headers={'X-Operation-Id': 'local'},
            json={'title': 'Local', 'text': 'བོད་ ཡིག།', 'auto_process': False},
        ).json()
        project, edition = created['project']['project_id'], created['editions'][0]['translation_edition_id']
        posted = client.post(
            f'/api/projects/{project}/threads',
            json={
                'operation_id': 'local-note',
                'note_id': 'local-note',
                'edition_id': edition,
                'body': 'A project note.',
                'assigned_to': 'unassigned',
            },
        )
        assert posted.status_code == 200, posted.text
        entries = client.get(f'/api/projects/{project}/threads', params={'edition_id': edition}).json()[
            'entries'
        ]
        assert [entry['annotation_id'] for entry in entries] == ['local-note']
        assert 'author_username' not in entries[0]


def test_an_agent_is_named_by_its_label_only_while_its_account_can_open_the_project():
    from types import SimpleNamespace

    from kanava.people import People

    grants = {
        'owner-grant': {'account_id': 'owner', 'label': 'Owner agent'},
        'former-grant': {'account_id': 'former', 'label': 'Former editor agent'},
    }
    repo = SimpleNamespace(
        account_id='owner', project_people=lambda project_id: {'owner': 'first'}, agent_grant=grants.get
    )
    events = People(repo, None, 'project').ready_events(
        [
            {'event_id': 'a', 'ready': False, 'by': 'agent', 'credential_id': 'owner-grant'},
            {'event_id': 'b', 'ready': False, 'by': 'agent', 'credential_id': 'former-grant'},
            {'event_id': 'c', 'ready': False, 'by': 'agent', 'credential_id': 'unknown-grant'},
            {'event_id': 'd', 'ready': False, 'by': 'agent', 'credential_id': None},
        ]
    )
    assert [event.get('agent_label') for event in events] == ['Owner agent', None, None, None]
    assert not any('by_username' in event for event in events)
