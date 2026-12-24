"""Persistent machine authorization using isolated synthetic accounts only."""

import hashlib
import json
import re
import stat
import time

import pytest
import test_hosted as protocol
from fastapi.testclient import TestClient
from test_pipeline import FixtureCli

from kanava import agent_cli, model_catalog, server_cli
from kanava.accounts import Accounts
from kanava.api import create_app
from kanava.contracts import TranslationIssue
from kanava.errors import KanavaError
from kanava.hosted import create_hosted_app
from scripts.annotation_fixture import NoteCli
from scripts.serve_test import seed

hosted = protocol.hosted


def grant(app, account_id, label="Synthetic workstation"):
    return app.state.accounts.issue_agent(account_id, label=label, library="library", persistent=True)


def headers(issued, **extra):
    return {"Authorization": "Bearer " + issued["token"], "X-Kanava-Client": "agent-cli", **extra}


def save_connection(call, tmp_path, name, issued, *, default=False):
    token_file = tmp_path / f'{name}.token'
    token_file.write_text(issued['token'], encoding='ascii')
    token_file.chmod(0o600)
    try:
        return call(
            'connection-add',
            name,
            '--base-url',
            protocol.ORIGIN,
            '--token-file',
            str(token_file),
            *(['--default'] if default else []),
            secrets=(issued['token'],),
        )
    finally:
        token_file.unlink()


@pytest.fixture
def saved_agent(hosted, tmp_path, capsys, monkeypatch):
    app, _, first, _ = hosted
    issued = grant(app, first)
    monkeypatch.setattr(
        agent_cli.httpx,
        'Client',
        lambda **kwargs: TestClient(
            app,
            base_url=kwargs['base_url'],
            headers=kwargs['headers'],
            follow_redirects=kwargs['follow_redirects'],
        ),
    )
    request_file = tmp_path / 'request.json'

    def call(*args, body=None, exit_code=0, secrets=()):
        argv = list(args)
        if body is not None:
            request_file.write_text(json.dumps(body, ensure_ascii=False), encoding='utf-8')
            argv.extend(['--input', str(request_file)])
        code = agent_cli.main(argv)
        output = capsys.readouterr()
        assert all(secret not in output.out + output.err for secret in (issued['token'], *secrets))
        assert code == exit_code, output.out
        return json.loads(output.out)

    save_connection(call, tmp_path, 'editorial', issued, default=True)
    return call


def test_saved_connection_runs_native_editorial_writes(hosted, saved_agent):
    app, client, first, _ = hosted
    protocol.login(client)
    call = saved_agent
    created = client.post(
        '/api/projects',
        headers={
            'Origin': protocol.ORIGIN,
            'X-Kanava-Client': 'browser',
            'X-Operation-Id': 'import-editorial',
        },
        json={'text': 'བོད་ ཡིག།'},
    )
    assert created.status_code == 200, created.text
    project = created.json()
    pid = project['project']['project_id']
    eid = project['editions'][0]['translation_edition_id']
    services = app.state.libraries[(first, 'library')].state.services
    pipeline = services.pipeline
    fixture = FixtureCli(services)
    fixture.review_outcome = 'pass'

    def with_question(operation, result):
        if operation == 'translation':
            for output in result.outputs:
                output.translation_issues = [
                    TranslationIssue(
                        code='ambiguous_reading', source_token_ids=[1], note='Which reading is attested?'
                    )
                ]
        elif operation == 'review':
            result.findings = []
        return result

    fixture.transform_result = with_question
    pipeline.cli = fixture
    assert pipeline.run_next()
    passage_path = f'/api/editions/{eid}/segments/1'
    initial = client.get(passage_path).json()
    point_id = initial['points'][0]['point_id']
    answer = call(
        'point-answer',
        eid,
        '1',
        point_id,
        body={'operation_id': 'answer', 'outcome': 'keep', 'reason': 'Keep the attested wording.'},
    )
    assert answer['decision']['actor'] == 'agent' and answer['decision']['ready_event_id'] is None
    assert client.get(passage_path).json()['points'][0]['decision'] == answer['decision']

    note = call(
        'thread-post',
        pid,
        body={
            'operation_id': 'post',
            'note_id': 'reading',
            'edition_id': eid,
            'segment_id': 1,
            'body': 'Investigate the Tibetan reading.',
            'assigned_to': 'reviewer',
        },
    )
    reply = {
        'operation_id': 'reply',
        'note_id': 'context',
        'parent_id': 'reading',
        'edition_id': eid,
        'body': 'Look for a witness to the reading བོད་.',
    }
    posted_reply = call('thread-post', pid, body=reply)
    assert call('thread-post', pid, body=reply) == posted_reply
    assert note['actor'] == posted_reply['actor'] == 'agent'
    update = {
        'operation_id': 'assign',
        'edition_id': eid,
        'expected_revision': note['entity_version'],
        'assigned_to': 'translator',
    }
    stale = call(
        'thread-update',
        pid,
        'reading',
        exit_code=1,
        body={**update, 'expected_revision': note['entity_version'] + 1},
    )
    assert stale['error']['code'] == 'REVISION_CONFLICT'
    assigned = call('thread-update', pid, 'reading', body=update)
    assert assigned['actor'] == 'agent' and assigned['assigned_to'] == 'translator'

    def unavailable(_profile):
        raise KanavaError('RATE_LIMITED', 'Fixture account unavailable.')

    blocked = NoteCli(services)
    blocked.preflight = unavailable
    pipeline.cli = blocked
    assert pipeline.run_next()
    comments_path = f'/api/projects/{pid}/threads/reading/comments'
    thread = client.get(comments_path).json()['thread']
    assert thread['task']['state'] == 'blocked'
    assert call('processing-resume', pid) == {'resumed': 1}
    assert call('processing-resume', pid) == {'resumed': 0}
    assert pipeline.run_next()
    retry = {'operation_id': 'retry', 'edition_id': eid, 'expected_revision': assigned['entity_version']}
    retried = call('thread-retry', pid, 'reading', body=retry)
    assert retried['job_id'] != thread['task']['id']
    assert call('thread-retry', pid, 'reading', body=retry) == retried
    pipeline.cli = NoteCli(services, edit=False)
    assert pipeline.run_next()
    comments = client.get(comments_path).json()
    assert comments['thread']['state'] == 'completed'
    assert [entry['actor'] for entry in comments['entries']] == ['agent', 'translator-ai']

    pipeline.cli = fixture
    again = ('review-again', eid, '--operation-id', 'review-investigation')
    queued = call(*again)
    assert queued['job_id'] and call(*again) == queued
    assert pipeline.run_next()
    latest = client.get(passage_path).json()
    assert latest['reviews'][-1]['review_event_id'] != initial['reviews'][-1]['review_event_id']
    resolution = {
        'operation_id': 'resolve-reading',
        'expected_revision': latest['head']['revision'],
        'expected_draft_sequence': latest['draft']['sequence'] if latest['draft'] else 0,
        'review_event_id': latest['reviews'][-1]['review_event_id'],
        'issue_indexes': [0],
        'evidence_annotation_ids': [comments['entries'][-1]['annotation_id']],
        'reason': 'The completed investigation supports the current wording.',
    }
    resolved = call('translation-issues-resolve', eid, '1', body=resolution)
    assert call('translation-issues-resolve', eid, '1', body=resolution) == resolved
    note_id = resolved['resolution_annotation_id']
    assert client.get(f'/api/projects/{pid}/editorial/notes/{note_id}').json()['actor'] == 'agent'
    after = client.get(passage_path).json()
    assert after['head']['translation_issues'] == []
    assert after['head']['target_text'] == initial['head']['target_text']
    assert not after['ready'] and all(review['reviewer_kind'] == 'ai' for review in after['reviews'])

    publication = {
        'source_edition_id': project['source_edition']['source_edition_id'],
        'translation_edition_id': eid,
        'mode': 'final',
    }
    problems = call('publication-problems', pid, body=publication)
    browser = client.post(
        f'/api/projects/{pid}/publication-problems',
        json=publication,
        headers={'Origin': protocol.ORIGIN, 'X-Kanava-Client': 'browser'},
    )
    assert browser.status_code == 200 and problems == browser.json()
    assert problems['total_units'] == 1
    assert any(d['code'] == 'NOT_READY' and d['path'] == 'segments.1' for d in problems['diagnostics'])


def test_saved_connection_refreshes_and_saves_library_models(hosted, saved_agent, monkeypatch):
    _, client, _, _ = hosted
    protocol.login(client)
    path = '/api/settings/models'
    before = client.get(path).json()
    discovered = model_catalog.Choice(provider='codex', model='gpt-9-sol', reasoning='max')
    claude, gemini = (
        [
            model_catalog.Choice.model_validate(choice)
            for choice in before['available']
            if choice['provider'] == provider
        ]
        for provider in ('claude', 'gemini')
    )
    monkeypatch.setattr(model_catalog, 'codex_choices', lambda *_: [discovered])
    monkeypatch.setattr(model_catalog, 'claude_choices', lambda _: claude)
    monkeypatch.setattr(model_catalog, 'gemini_choices', lambda _: gemini)

    refresh = {'expected_version': before['version']}
    refreshed = saved_agent('models-refresh', body=refresh)
    assert refreshed['version'] == before['version'] + 1 and not refreshed['warnings']
    assert discovered.model_dump() in refreshed['available']
    assert client.get(path).json() == refreshed
    assert saved_agent('models-refresh', body=refresh, exit_code=1)['error']['code'] == 'REVISION_CONFLICT'

    assignments = {
        'expected_version': refreshed['version'],
        'slots': {**refreshed['slots'], 'primary': discovered.key},
        'roles': refreshed['roles'],
        'custom': refreshed['custom'],
    }
    saved = saved_agent('models-save', body=assignments)
    assert saved['version'] == refreshed['version'] + 1 and saved['slots']['primary'] == discovered.key
    assert client.get(path).json() == saved
    assert saved_agent('models-save', body=assignments, exit_code=1)['error']['code'] == 'REVISION_CONFLICT'

    # The agent reaches the account's provider sign-ins by the same operations as Settings › Connections.
    assert saved_agent('provider-connect', 'other', exit_code=1)['error']['code'] == 'NOT_FOUND'
    assert saved_agent('provider-disconnect', 'claude', exit_code=1)['error']['code'] == 'SIGN_IN_NOT_OWN'
    code = {'code': 'unused-code'}
    assert saved_agent('provider-code', 'claude', body=code, exit_code=1)['error']['code'] == 'NOT_FOUND'


def test_saved_connection_creates_updates_and_deletes_through_native_routes(hosted, saved_agent):
    app, browser, account_id, _ = hosted
    protocol.login(browser)
    credential = saved_agent('connection-status')['account']['credential']['id']
    create = ('project-create', '--operation-id', 'native-create')
    source = {'title': 'Source checkpoint', 'text': 'ཆོས།', 'auto_process': False, 'auto_translate': False}
    project = saved_agent(*create, body=source)
    assert saved_agent(*create, body=source) == project
    project_id = project['project']['project_id']
    url = f'/api/projects/{project_id}'
    current = browser.get(url).json()
    update = {
        'operation_id': 'native-update',
        'expected_version': current['project']['entity_version'],
        'title': 'A revised title',
    }
    assert saved_agent('project-manage', project_id, body=update)['title'] == update['title']
    assert browser.get(url).json()['project']['title'] == update['title']
    stale = saved_agent(
        'project-manage', project_id, body={**update, 'operation_id': 'stale-update'}, exit_code=1
    )
    assert stale['error']['code'] == 'REVISION_CONFLICT'

    original = current['source_editions'][0]
    derived = saved_agent(
        'source-edition-derive',
        original['source_edition_id'],
        body={
            'operation_id': 'native-derive',
            'expected_version': original['entity_version'],
            'name': 'New source',
            'reason': 'Retain the supplied passage boundary.',
            'text': source['text'],
            'proposals': [
                {
                    'text': source['text'],
                    'type': 'prose',
                    'formatting': 'body',
                    'list_item_id': None,
                    'boundary_uncertain': False,
                    'boundary_reason': None,
                }
            ],
        },
    )
    source_id = derived['source_edition']['source_edition_id']
    assert browser.get(url).json()['project']['selected_source_edition_id'] == source_id
    document = saved_agent(
        'publication-capture',
        project_id,
        '--operation-id',
        'native-capture',
        body={'source_edition_id': source_id, 'layout': 'source'},
    )
    publication = saved_agent(
        'publication-render',
        project_id,
        '--operation-id',
        'native-render',
        body={'document_id': document['document_id'], 'formats': ['text']},
    )
    publication_id = publication['publication_id']
    assert browser.get(url + '/publications').json() == [publication]
    delete = ('publication-delete', publication_id, '--operation-id', 'native-delete')
    receipt = saved_agent(*delete)
    assert receipt['deleted'] and saved_agent(*delete) == receipt
    assert browser.get(url + '/publications').json() == []

    repo = app.state.libraries[account_id, 'library'].state.services.workspace.repo
    with repo.connection() as db:
        rows = db.execute(
            "SELECT kind,artifact_ref FROM events WHERE entity_id IN (?,?) AND kind IN "
            "('pipeline.paused','source.derived','publication.deleted')",
            (project_id, source_id),
        )
        events = {kind: repo.document(db, ref) for kind, ref in rows}
        assert events.keys() == {'pipeline.paused', 'source.derived', 'publication.deleted'}
        for event in events.values():
            assert (event['actor'], event['account_id'], event['credential_id']) == (
                'agent',
                account_id,
                credential,
            )


@pytest.mark.parametrize('command_prefix', ['project-collaborator', 'project-editor'])
def test_saved_owner_connection_manages_project_collaborators(hosted, saved_agent, tmp_path, command_prefix):
    app, browser, owner, editor = hosted
    protocol.login(browser)
    owner_credential = saved_agent('connection-status')['account']['credential']['id']
    editor_grant = grant(app, editor)
    save_connection(saved_agent, tmp_path, 'editor', editor_grant)
    editor_profile = ('--profile', 'editor')
    project = saved_agent(
        'project-create',
        '--operation-id',
        'owned-project',
        body={'title': 'Shared translation', 'text': 'ཆོས།', 'auto_process': False},
    )
    project_id = project['project']['project_id']
    path = f'/api/projects/{project_id}'
    editor_input = {'username': 'second'}
    list_command = command_prefix + '-list'
    add_command = command_prefix + '-add'
    remove_command = command_prefix + '-remove'

    assert saved_agent(list_command, project_id) == {'owner': 'first', 'editors': []}
    assert saved_agent(add_command, project_id, body=editor_input) == {'granted': True}
    added = {'owner': 'first', 'editors': [{'id': editor, 'username': 'second', 'enabled': 1}]}
    assert saved_agent(list_command, project_id) == added
    assert browser.get(path + '/access').json() == added
    assert saved_agent(*editor_profile, 'api-get', path)['shared_by'] == 'first'
    for command, args, body in [
        (list_command, (), None),
        (add_command, (), {'username': 'first'}),
        (remove_command, (editor,), None),
    ]:
        refused = saved_agent(*editor_profile, command, project_id, *args, body=body, exit_code=1)
        assert refused['error']['code'] == 'PROJECT_OWNER_REQUIRED'
    refused = saved_agent(*editor_profile, 'agent-credential-revoke', owner_credential, exit_code=1)
    assert refused['error']['code'] == 'AGENT_CREDENTIAL_MISSING'
    assert saved_agent(remove_command, project_id, editor) == {'removed': True}
    assert saved_agent(list_command, project_id) == {'owner': 'first', 'editors': []}
    assert saved_agent(*editor_profile, 'api-get', path, exit_code=1)['error']['http_status'] == 404

    with app.state.accounts.connection() as db:
        events = [
            tuple(row)
            for row in db.execute(
                '''SELECT kind,actor,account_id,credential_id,target_id FROM access_audit
            WHERE library='library' AND project_id=? ORDER BY sequence''',
                (project_id,),
            )
        ]
    assert events == [
        ('project.editors_listed', 'agent', owner, owner_credential, None),
        ('project.editor_added', 'agent', owner, owner_credential, editor),
        ('project.editors_listed', 'agent', owner, owner_credential, None),
        ('project.editors_listed', 'local-user', owner, None, None),
        ('project.editor_removed', 'agent', owner, owner_credential, editor),
        ('project.editors_listed', 'agent', owner, owner_credential, None),
    ]


def test_saved_connection_lists_and_revokes_its_accounts_credentials(
    hosted, saved_agent, tmp_path, monkeypatch
):
    app, browser, owner, editor = hosted
    accounts = app.state.accounts
    protocol.login(browser)
    owner_id = saved_agent('connection-status')['account']['credential']['id']
    other_grant, editor_grant = grant(app, owner), grant(app, editor)
    other_id = save_connection(saved_agent, tmp_path, 'owner-other', other_grant)['credential_id']
    editor_id = save_connection(saved_agent, tmp_path, 'editor', editor_grant)['credential_id']
    legacy = accounts.issue(owner)
    secrets = (other_grant['token'], editor_grant['token'], legacy)
    listing = saved_agent('agent-credential-list', secrets=secrets)['credentials']
    assert {(item['id'], item['persistent']) for item in listing if item['persistent']} == {
        (owner_id, True),
        (other_id, True),
    }
    (legacy_entry,) = [item for item in listing if not item['persistent']]
    legacy_id = legacy_entry['id']
    assert legacy_entry['expires_at'] > time.time()
    assert 'hash' not in json.dumps(listing)
    assert all(hashlib.sha256(secret.encode()).hexdigest() not in json.dumps(listing) for secret in secrets)

    # An owner cookie and a supplied account query cannot retarget the editor's bearer.
    editor_listing = browser.get('/auth/agents', params={'account_id': owner}, headers=headers(editor_grant))
    assert editor_listing.status_code == 200 and all(secret not in editor_listing.text for secret in secrets)
    assert [item['id'] for item in editor_listing.json()['credentials']] == [editor_id]
    for command in [
        ('--profile', 'editor', 'agent-credential-revoke', other_id),
        ('--profile', 'editor', 'agent-credential-revoke', legacy_id),
        ('agent-credential-revoke', editor_id),
    ]:
        assert (
            saved_agent(*command, exit_code=1, secrets=secrets)['error']['code'] == 'AGENT_CREDENTIAL_MISSING'
        )

    receipt = {'credential_id': other_id, 'revoked': True}
    assert saved_agent('agent-credential-revoke', other_id, secrets=secrets) == receipt
    assert saved_agent('agent-credential-revoke', other_id, secrets=secrets) == receipt
    assert (
        saved_agent('--profile', 'owner-other', 'connection-status', exit_code=1, secrets=secrets)['error'][
            'code'
        ]
        == 'AUTHENTICATION_REQUIRED'
    )
    assert saved_agent('--profile', 'editor', 'connection-status', secrets=secrets)['authenticated']
    assert saved_agent('agent-credential-revoke', legacy_id, secrets=secrets) == {
        'credential_id': legacy_id,
        'revoked': True,
    }
    legacy_headers = {'Authorization': 'Bearer ' + legacy}
    assert browser.get('/auth/session', headers=legacy_headers).status_code == 401
    listing = saved_agent('agent-credential-list', secrets=secrets)['credentials']
    assert {item['id'] for item in listing} == {owner_id, other_id}
    assert next(item for item in listing if item['id'] == other_id)['revoked_at'] is not None

    self_revoke = accounts.issue(owner)
    token_file = tmp_path / 'legacy.token'
    token_file.write_text(self_revoke, encoding='ascii')
    token_file.chmod(0o600)
    self_id = next(
        item['id']
        for item in saved_agent('agent-credential-list', secrets=(*secrets, self_revoke))['credentials']
        if not item['persistent']
    )
    monkeypatch.setenv('KANAVA_TOKEN_FILE', str(token_file))
    assert saved_agent(
        '--no-profile', '--base-url', protocol.ORIGIN, 'agent-token-revoke', secrets=(*secrets, self_revoke)
    ) == {'revoked': True}
    assert browser.get('/auth/session', headers={'Authorization': 'Bearer ' + self_revoke}).status_code == 401

    with accounts.connection() as db:
        revocations = [
            tuple(row)
            for row in db.execute('''SELECT actor,account_id,credential_id,target_id FROM access_audit
            WHERE kind='agent.credential_revoked' ORDER BY sequence''')
        ]
        readers = {
            tuple(row)
            for row in db.execute('''SELECT actor,account_id,credential_id FROM access_audit
            WHERE kind='agent.credentials_listed' ''')
        }
    assert revocations == [
        ('agent', owner, owner_id, other_id),
        ('agent', owner, owner_id, other_id),
        ('agent', owner, owner_id, legacy_id),
        ('agent', owner, self_id, self_id),
    ]
    assert readers == {('agent', owner, owner_id), ('agent', editor, editor_id)}


def test_persistent_grant_restart_metadata_and_legacy_lifetimes(hosted, monkeypatch):
    app, client, first, _ = hosted
    accounts = app.state.accounts
    session = protocol.login(client)
    legacy = accounts.issue(first)
    for body in (
        {"label": "Synthetic", "library": "library"},
        {"label": "Synthetic", "library": "library", "persistent": False},
    ):
        assert client.post('/auth/agents', headers={'Origin': protocol.ORIGIN}, json=body).status_code == 422
    (legacy_entry,) = accounts.list_agents(first)
    assert not legacy_entry['persistent']
    response = client.post(
        '/auth/agents',
        headers={'Origin': protocol.ORIGIN},
        json={'label': 'Synthetic workstation', 'library': 'library', 'persistent': True},
    )
    assert response.status_code == 200
    issued = response.json()
    public = issued['credential']
    assert re.fullmatch(r'agent_credential_[0-9a-f]{32}', public['id'])
    assert public['kind'] == 'agent' and public['persistent'] is True and public['expires_at'] is None
    assert public['last_used_at'] is None
    assert set(public) == {
        'id',
        'label',
        'library',
        'kind',
        'created_at',
        'last_used_at',
        'expires_at',
        'persistent',
    }
    with accounts.connection() as db:
        retained = dict(db.execute('SELECT * FROM agent_grants WHERE id=?', (public['id'],)).fetchone())
    assert retained['hash'] == hashlib.sha256(issued['token'].encode()).hexdigest()
    assert issued['token'] not in json.dumps(retained)
    restarted = create_hosted_app(accounts.directory, protocol.ORIGIN, enable_workers=False)
    with TestClient(restarted, base_url=protocol.ORIGIN) as another:
        identity = another.get('/auth/session', headers=headers(issued)).json()
        assert identity['id'] == first and identity['library'] == 'library'
        assert (
            identity['credential']['id'] == public['id']
            and identity['credential']['last_used_at'] is not None
        )
        assert 'hash' not in json.dumps(identity) and issued['token'] not in json.dumps(identity)
        future = time.time() + 31 * 86400
        monkeypatch.setattr('kanava.accounts.time.time', lambda: future)
        assert another.get('/auth/session', headers=headers(issued)).status_code == 200
        assert accounts.identify(legacy, 'agent') is None
        assert accounts.identify(session, 'session') is None
        assert another.delete('/auth/tokens', headers=headers(issued)).status_code == 200
        assert another.get('/auth/session', headers=headers(issued)).status_code == 401


def test_fixed_library_authority_and_request_local_credential_audit(hosted):
    app, client, first, _ = hosted
    protocol.login(client)
    issued = grant(app, first)
    # Case-insensitive Bearer must work on mutations as well as reads, without Origin.
    agent_headers = headers(
        issued,
        Authorization='bEaReR ' + issued['token'],
        **{'X-Kanava-Client': 'human-browser', 'X-Kanava-Credential': 'forged'},
    )
    created = client.post(
        '/api/projects',
        headers={**agent_headers, 'X-Operation-Id': 'grant-create'},
        json={'title': 'Grant-owned fixture', 'text': 'ཆོས།', 'auto_process': False},
    )
    assert created.status_code == 200, created.text
    project = created.json()['project']['project_id']
    edition = created.json()['editions'][0]['translation_edition_id']
    repo = app.state.libraries[(first, 'library')].state.services.workspace.repo
    with repo.connection() as db:
        events = [
            json.loads(row[0])
            for row in db.execute(
                'SELECT content FROM events JOIN artifacts ON artifact_ref=hash WHERE entity_id=?', (project,)
            )
        ]
    assert events and all(
        event['actor'] == 'agent'
        and event['account_id'] == first
        and event['credential_id'] == issued['credential']['id']
        for event in events
    )
    denied = client.post(
        f'/api/editions/{edition}/segments/1/ready',
        headers={**agent_headers, 'X-Operation-Id': 'grant-spoof-ready'},
        json={'revision': 1, 'ready': True},
    )
    assert denied.status_code == 403 and denied.json()['code'] == 'HUMAN_REVIEW_REQUIRED'
    create_app(app.state.accounts.directory / 'accounts' / first / 'alternate', enable_workers=False)
    switched = client.put(
        '/api/account/library', headers={'Origin': protocol.ORIGIN}, json={'name': 'alternate'}
    )
    assert switched.status_code == 200
    assert client.get('/api/projects').json() == []
    assert client.get('/api/projects', headers=agent_headers).json()[0]['project_id'] == project
    identity = client.get('/auth/session', headers=agent_headers).json()
    assert identity['library'] == identity['credential']['library'] == 'library'
    denied = client.put('/api/account/library', headers=agent_headers, json={'name': 'library'})
    assert denied.status_code == 403 and denied.json()['code'] == 'AGENT_LIBRARY_FIXED'
    human = client.post(
        '/api/projects',
        headers={'Origin': protocol.ORIGIN, 'X-Kanava-Client': 'browser', 'X-Operation-Id': 'human-create'},
        json={'title': 'Human fixture', 'text': 'ཆོས།', 'auto_process': False},
    )
    assert human.status_code == 200
    other_repo = app.state.libraries[(first, 'alternate')].state.services.workspace.repo
    with other_repo.connection() as db:
        human_events = [
            json.loads(row[0])
            for row in db.execute(
                'SELECT content FROM events JOIN artifacts ON artifact_ref=hash WHERE entity_id=?',
                (human.json()['project']['project_id'],),
            )
        ]
    assert human_events and all(
        event['actor'] == 'local-user' and 'credential_id' not in event for event in human_events
    )


def test_authorization_header_never_falls_back_to_valid_human_cookie(hosted):
    app, client, first, _ = hosted
    protocol.login(client)
    for value in ('', 'Basic unrelated', 'Bearer', 'Bearer ', 'Bearer invalid token', 'Bearer unknown'):
        auth = {'Authorization': value, 'Origin': protocol.ORIGIN}
        assert client.get('/auth/session', headers=auth).status_code == 401
        assert client.get('/api/projects', headers=auth).status_code == 401
        assert (
            client.post(
                '/auth/agents',
                headers=auth,
                json={'label': 'Denied', 'library': 'library', 'persistent': True},
            ).status_code
            == 401
        )
    assert app.state.accounts.list_agents(first) == []
    assert client.get('/auth/session').json()['id'] == first


def test_hosted_agent_reopens_ready_with_credential_attribution(hosted):
    app, client, first, _ = hosted
    protocol.login(client)
    services = app.state.libraries[(first, 'library')].state.services
    project = seed(services)
    edition = project['editions'][0]['translation_edition_id']
    passage = f'/api/editions/{edition}/segments/1'
    human = {'Origin': protocol.ORIGIN, 'X-Kanava-Client': 'browser', 'X-Operation-Id': 'human-ready'}
    approval = client.post(
        passage + '/ready', headers=human, json={'revision': 1, 'ready': True, 'acknowledge_findings': True}
    )
    assert approval.status_code == 200 and approval.json()['ready']

    issued = grant(app, first)
    agent = headers(issued, **{'X-Kanava-Client': 'browser'})
    reopened = client.post(
        passage + '/ready',
        headers={**agent, 'X-Operation-Id': 'agent-reopen'},
        json={'revision': 1, 'ready': False},
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()['ready'] is False
    denied = client.post(
        passage + '/ready',
        headers={**agent, 'X-Operation-Id': 'agent-ready'},
        json={'revision': 1, 'ready': True},
    )
    assert denied.status_code == 403 and denied.json()['code'] == 'HUMAN_REVIEW_REQUIRED'
    assert client.get(passage).json()['ready'] is False

    repo = services.workspace.repo
    event_id = reopened.json()['event_id']
    credential_id = issued['credential']['id']
    with repo.connection() as db:
        ref = db.execute('SELECT artifact_ref FROM events WHERE event_id=?', (event_id,)).fetchone()[0]
        event = repo.document(db, ref)
        assert (event['actor'], event['account_id'], event['credential_id']) == (
            'agent',
            first,
            credential_id,
        )
    history = client.get(passage + '/history').json()
    page = client.get(passage + '/history-page').json()
    for revision in (history[0], page['items'][0]):
        mark, reopen = revision['ready_events']
        assert mark['by'] == 'human' and mark['ready'] is True
        assert reopen['event_id'] == event_id and reopen['ready'] is False
        assert reopen['by'] == 'agent' and reopen['credential_id'] == credential_id


def test_grant_libraries_are_account_bound_and_provisioning_requires_a_human_session(hosted):
    app, client, first, second = hosted
    first_grant, second_grant = grant(app, first), grant(app, second)
    accounts = app.state.accounts
    escaped = accounts.directory / 'accounts' / first / 'other-account'
    escaped.symlink_to(accounts.directory / 'accounts' / second / 'library', target_is_directory=True)
    with pytest.raises(KanavaError) as error:
        accounts.issue_agent(first, label='Denied library escape', library='other-account', persistent=True)
    assert error.value.code == 'LIBRARY_MISSING'
    assert len(accounts.list_agents(first)) == 1
    # A sibling account has the same parent, but must never be an alias for this account.
    owner = accounts.directory / 'accounts' / first
    retained_owner = owner.with_name(first + '-retained')
    owner.rename(retained_owner)
    try:
        owner.symlink_to(accounts.directory / 'accounts' / second, target_is_directory=True)
        with pytest.raises(KanavaError) as error:
            accounts.issue_agent(first, label='Denied account alias', library='library', persistent=True)
        assert error.value.code == 'ACCOUNT_INVALID'
        assert len(accounts.list_agents(first)) == 1
        assert client.get('/auth/session', headers=headers(first_grant)).status_code == 401
    finally:
        owner.unlink(missing_ok=True)
        retained_owner.rename(owner)
    assert client.get('/auth/session', headers=headers(first_grant)).status_code == 200
    protocol.login(client, 'second')
    listing = client.get('/auth/agents').json()['credentials']
    assert [item['id'] for item in listing] == [second_grant['credential']['id']]
    assert 'hash' not in json.dumps(listing) and second_grant['token'] not in json.dumps(listing)
    other_id = first_grant['credential']['id']
    assert client.delete('/auth/agents/' + other_id, headers={'Origin': protocol.ORIGIN}).status_code == 404
    # A valid human cookie and a browser client label cannot give an agent a human session.
    auth = headers(first_grant, Origin=protocol.ORIGIN)
    auth['X-Kanava-Client'] = 'browser'
    denied = [
        client.post(
            '/auth/agents',
            headers=auth,
            json={'label': 'Denied child grant', 'library': 'library', 'persistent': True},
        ),
        client.post('/auth/tokens', headers=auth),
        client.post('/auth/login', headers=auth, json={'username': 'first', 'password': protocol.PASSWORD}),
        client.get('/api/account/recovery', headers=auth),
        client.put('/api/account/recovery', headers=auth, json={}),
    ]
    for response in denied:
        assert response.status_code == 401
        assert 'token' not in response.json() and first_grant['token'] not in response.text
    assert client.get('/auth/session').json()['id'] == second
    protocol.login(client)
    assert client.delete('/auth/agents/' + other_id, headers={'Origin': protocol.ORIGIN}).json()['revoked']
    assert client.get('/auth/session', headers=headers(first_grant)).status_code == 401
    assert client.get('/auth/session', headers=headers(second_grant)).status_code == 200


def test_disable_reset_missing_library_and_restore_invalidate_grants(hosted, tmp_path):
    app, client, first, _ = hosted
    accounts = app.state.accounts
    issued, legacy = grant(app, first), accounts.issue(first)
    with accounts.connection() as db:
        db.execute('UPDATE accounts SET enabled=0 WHERE id=?', (first,))
    assert client.get('/auth/session', headers=headers(issued)).status_code == 401
    assert accounts.identify(legacy, 'agent') is None
    with pytest.raises(KanavaError, match='disabled'):
        grant(app, first)
    with accounts.connection() as db:
        db.execute('UPDATE accounts SET enabled=1 WHERE id=?', (first,))
    database = accounts.directory / 'accounts' / first / 'library' / 'kanava.sqlite3'
    moved = database.with_suffix('.temporarily-moved')
    database.rename(moved)
    try:
        assert client.get('/auth/session', headers=headers(issued)).status_code == 401
        assert not database.exists()  # Authentication must not initialize an empty replacement.
    finally:
        moved.rename(database)
    restored = Accounts(tmp_path / 'restored-identities')
    restored.restore_identities(accounts.list())
    assert restored.list_agents(first) == [] and restored.identify(issued['token'], 'agent') is None
    assert 'hash' not in json.dumps(accounts.list()) and issued['token'] not in json.dumps(accounts.list())
    accounts.reset('first', 'a-different-fixture-password')
    assert client.get('/auth/session', headers=headers(issued)).status_code == 401
    assert accounts.identify(legacy, 'agent') is None
    assert accounts.list_agents(first)[0]['revoked_at'] is not None


def test_operator_private_output_existing_path_and_public_lifecycle(hosted, tmp_path, capsys):
    app, _, first, _ = hosted
    accounts = app.state.accounts
    output = tmp_path / 'agent.token'
    output.write_text('existing fixture file')
    common = ['--root', str(accounts.directory)]
    issue = [
        'issue-agent',
        'first',
        '--label',
        'Synthetic operator grant',
        '--library',
        'library',
        '--persistent',
        '--output',
        str(output),
    ]
    assert server_cli.main(common + issue) == 1
    capsys.readouterr()
    assert accounts.list_agents(first) == [] and output.read_text() == 'existing fixture file'
    with accounts.connection() as db:
        old_count = db.execute('SELECT count(*) FROM credentials').fetchone()[0]
    assert server_cli.main(common + ['issue-token', 'first', '--output', str(output)]) == 1
    capsys.readouterr()
    with accounts.connection() as db:
        assert db.execute('SELECT count(*) FROM credentials').fetchone()[0] == old_count
    output.unlink()
    assert server_cli.main(common + issue) == 0
    response = capsys.readouterr().out
    token = output.read_text().strip()
    value = json.loads(response)
    assert token not in response and stat.S_IMODE(output.stat().st_mode) == 0o600
    assert accounts.identify(token, 'agent')['credential']['id'] == value['credential']['id']
    assert server_cli.main(common + ['list-agents', 'first']) == 0
    listing = capsys.readouterr().out
    assert token not in listing and 'hash' not in listing
    assert server_cli.main(common + ['revoke-agent', 'first', value['credential']['id']]) == 0
    assert token not in capsys.readouterr().out
    assert accounts.identify(token, 'agent') is None


def test_operator_failed_output_write_revokes_and_removes_new_secret(hosted, tmp_path, monkeypatch):
    app, _, first, _ = hosted
    output = tmp_path / 'unwritten.token'
    issued = []

    def issue():
        issued.append(grant(app, first))
        return issued[-1]

    def failed_sync(_fd):
        raise OSError('Synthetic output failure')

    monkeypatch.setattr(server_cli.os, 'fsync', failed_sync)
    with pytest.raises(OSError, match='Synthetic output failure'):
        server_cli.credential_file(app.state.accounts, output, issue)
    assert not output.exists()
    assert app.state.accounts.identify(issued[0]['token'], 'agent') is None
    assert app.state.accounts.list_agents(first)[0]['revoked_at'] is not None


def test_request_schemas_use_authenticated_hosted_api(hosted):
    from kanava.contracts import DraftSave

    app, client, first, _ = hosted
    for path in ['/api/schemas', '/api/schemas/DraftSave']:
        assert client.get(path).status_code == 401
    issued = grant(app, first)
    response = client.get('/api/schemas', headers=headers(issued))
    assert response.status_code == 200, response.text
    assert {'DraftCommit', 'DraftSave', 'ReviewCorrectionApply'} <= set(response.json()['schemas'])
    response = client.get('/api/schemas/DraftSave', headers=headers(issued))
    assert response.status_code == 200, response.text
    schema = response.json()
    assert schema == DraftSave.model_json_schema()

    def check_refs(value):
        if isinstance(value, dict):
            if '$ref' in value:
                target = schema
                assert value['$ref'].startswith('#/')
                for key in value['$ref'][2:].split('/'):
                    target = target[key]
            for item in value.values():
                check_refs(item)
        elif isinstance(value, list):
            for item in value:
                check_refs(item)

    check_refs(schema)
    app.state.accounts.revoke_agent(first, issued['credential']['id'])
    assert client.get('/api/schemas/DraftSave', headers=headers(issued)).status_code == 401
