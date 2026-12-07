import hashlib
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kanava.accounts import Accounts
from kanava.api import compressed_static
from kanava.errors import KanavaError
from kanava.hosted import COOKIE, create_hosted_app

ORIGIN = 'https://translate.padma.io'
PASSWORD = 'long-example-password'


def test_restored_fonts_reuse_webfont_only_for_identical_face(tmp_path):
    bundled, restored = tmp_path / 'bundled', tmp_path / 'restored'
    bundled.mkdir()
    restored.mkdir()
    original, alternate = b'first font', b'other font'
    (bundled / 'NotoSerifTibetan.ttf').write_bytes(original)
    (bundled / 'NotoSerifTibetan.woff2').write_bytes(b'webfont')
    retained = restored / 'NotoSerifTibetan.ttf'
    retained.write_bytes(original)
    app = FastAPI()
    app.mount('/fonts', compressed_static(restored, bundled_fonts=bundled))

    with TestClient(app) as client:
        webfont = '/fonts/NotoSerifTibetan.woff2'
        assert client.get(webfont).content == b'webfont'
        retained.write_bytes(alternate)
        assert client.get(webfont).status_code == 404
        assert client.get('/fonts/NotoSerifTibetan.ttf').content == alternate


@pytest.fixture
def hosted(tmp_path):
    app = create_hosted_app(tmp_path / 'server', ORIGIN, enable_workers=False)
    accounts = app.state.accounts
    first = accounts.create('first', PASSWORD)
    second = accounts.create('second', PASSWORD)
    with TestClient(app, base_url=ORIGIN) as client:
        yield app, client, first, second


def login(client, name='first'):
    result = client.post('/auth/login', headers={'Origin': ORIGIN}, json={'username': name, 'password': PASSWORD})
    assert result.status_code == 200, result.text
    return client.cookies.get(COOKIE)


def test_agent_dictionary_permissions_cannot_be_bypassed_by_a_browser_client_label(hosted):
    _, client, _, _ = hosted
    login(client)
    user = {'Origin': ORIGIN, 'X-Kanava-Client': 'browser'}
    selection = {'expected_version': 0, 'data': {'sources': ['lotus_king']}}
    assert client.put('/api/settings/global/reference_dictionaries', headers=user, json=selection).status_code == 200
    token = client.post('/auth/tokens', headers={'Origin': ORIGIN}).json()['token']
    agent = {'Authorization': 'Bearer ' + token, 'X-Kanava-Client': 'browser'}
    changed = {'expected_version': 1, 'data': {'sources': []}}
    denied = client.put('/api/settings/global/reference_dictionaries', headers=agent, json=changed)
    assert denied.status_code == 403 and denied.json()['code'] == 'DICTIONARY_FORBIDDEN'
    lookup = client.get('/api/dictionaries/lookup?q=chos', headers=agent)
    assert lookup.status_code == 403 and lookup.json()['code'] == 'DICTIONARY_SCOPE_REQUIRED'
    setup = {'text': 'ཆོས་', 'auto_process': False, 'reference_dictionaries': ['lotus_king']}
    # Project creation must not provide a second way for an agent to grant itself access.
    denied = client.post('/api/projects', headers={**agent, 'X-Operation-Id': 'agent-setup'}, json=setup)
    assert denied.status_code == 403 and denied.json()['code'] == 'DICTIONARY_FORBIDDEN'
    assert client.get('/api/projects').json() == []
    created = client.post('/api/projects', headers={**user, 'X-Operation-Id': 'human-setup'}, json=setup)
    assert created.status_code == 200
    project_id = created.json()['project']['project_id']
    access = client.get('/api/dictionaries/access', headers=agent, params={'project_id': project_id}).json()
    assert access['allowed_sources'] == ['lotus_king']
    # Existing native agent workflows can still create projects with no Reference dictionaries.
    created = client.post('/api/projects', headers={**agent, 'X-Operation-Id': 'empty-agent-setup'},
                          json={**setup, 'reference_dictionaries': []})
    assert created.status_code == 200
    access = client.get('/api/dictionaries/access', headers=agent,
                        params={'project_id': created.json()['project']['project_id']}).json()
    assert access['allowed_sources'] == []


def test_authentication_all_data_and_downloads_isolation_and_restart(hosted):
    app, client, first, second = hosted
    for path in ['/api/projects', '/api/artifacts/abc', '/api/backups', '/api/account/recovery']:
        assert client.get(path).status_code == 401
    assert client.get('/', follow_redirects=False).headers['location'] == '/login'
    credential = login(client)
    cookie = client.cookies.get(COOKIE)
    response = client.post('/api/projects', headers={'Origin': ORIGIN, 'X-Kanava-Client': 'browser', 'X-Operation-Id': 'import'},
                           json={'title': 'Private Tibetan', 'text': 'ཆོས།', 'auto_process': False})
    assert response.status_code == 200, response.text
    project = response.json()['project']['project_id']
    assert len(client.get('/api/projects').json()) == 1
    # A forged client label cannot grant human approval to an agent token.
    token = client.post('/auth/tokens', headers={'Origin': ORIGIN}).json()['token']
    edition = response.json()['editions'][0]['translation_edition_id']
    denied = client.post(f'/api/editions/{edition}/segments/1/ready', headers={'Authorization': 'Bearer ' + token, 'X-Kanava-Client': 'human-browser', 'X-Operation-Id': 'spoof-ready'}, json={'revision': 1, 'ready': True})
    assert denied.status_code == 403 and denied.json()['code'] == 'HUMAN_REVIEW_REQUIRED'
    assert app.state.accounts.identify(token, 'agent')['id'] == first
    assert app.state.accounts.identify(credential, 'agent') is None
    assert client.post('/auth/logout', headers={'Origin': ORIGIN}).status_code == 200
    assert client.get('/api/projects').status_code == 401
    assert app.state.accounts.identify(cookie, 'session') is None
    login(client, 'second')
    assert client.get('/api/projects').json() == []
    assert client.get('/api/projects/' + project).status_code == 404
    assert client.get('/api/projects', headers={'Authorization': 'Bearer ' + token}).json()[0]['project_id'] == project
    # Persisted agent credentials work in a new application instance.
    restarted = create_hosted_app(app.state.accounts.directory, ORIGIN, enable_workers=False)
    with TestClient(restarted, base_url=ORIGIN) as another:
        assert another.get('/api/projects', headers={'Authorization': 'Bearer ' + token}).status_code == 200
        assert another.delete('/auth/tokens', headers={'Authorization': 'Bearer ' + token}).status_code == 200
        assert another.get('/api/projects', headers={'Authorization': 'Bearer ' + token}).status_code == 401
    with app.state.accounts.connection() as db:
        assert db.execute('SELECT 1 FROM credentials WHERE hash=?', (hashlib.sha256(token.encode()).hexdigest(),)).fetchone() is None


def test_origin_paths_executable_and_recovery_are_account_bound(hosted):
    app, client, first, second = hosted
    assert client.post('/auth/login', json={'username': 'first', 'password': PASSWORD}).status_code == 403
    assert client.get('/api/projects', headers={'Host': 'untrusted.example'}).status_code == 403
    login(client)
    headers = {'Origin': ORIGIN, 'X-Kanava-Client': 'browser'}
    assert client.put('/api/account/recovery', headers={'Origin': 'https://other.example'}, json={}).status_code == 403
    assert client.put('/api/account/recovery', headers=headers, json={'key': 'kanava-browser:test', 'value': {'local': {'kanava-note': 'Unsaved work'}, 'databases': []}}).status_code == 200
    assert client.get('/api/account/recovery').json()['entries'][0]['value']['local']['kanava-note'] == 'Unsaved work'
    for path, body in [('/api/backups/preferences', {'data': {'directory': str(app.state.accounts.directory / 'elsewhere')}, 'expected_version': 0}),
                       ('/api/settings/global/execution', {'data': {'executable': '/bin/sh'}, 'expected_version': 0})]:
        result = client.put(path, headers=headers, json=body)
        assert result.status_code == 403, result.text
    login(client, 'second')
    assert client.get('/api/account/recovery').json()['entries'] == []
    # Account attribution is retained by the unchanged native repository.
    with app.state.libraries[(first, "library")].state.services.workspace.repo.connection() as db:
        assert 'account_id' in db.execute("SELECT content FROM events JOIN artifacts ON artifact_ref=hash ORDER BY sequence DESC LIMIT 1").fetchone()[0].decode()


def test_bad_password_throttle_reset_and_token_expiration(tmp_path):
    accounts = Accounts(tmp_path)
    aid = accounts.create('mikko', PASSWORD)
    token = accounts.issue(aid, days=-1)
    assert accounts.identify(token, 'agent') is None
    for _ in range(10):
        with pytest.raises(KanavaError) as error:
            accounts.login('unknown', PASSWORD, 'one-ip')
        assert error.value.status == 401
    with pytest.raises(KanavaError) as error:
        accounts.login('mikko', PASSWORD, 'one-ip')
    assert error.value.status == 429
    token = accounts.issue(aid)
    accounts.reset('mikko', 'a-different-password')
    assert accounts.identify(token, 'agent') is None
    assert accounts.login('mikko', 'a-different-password', 'another-ip')


def test_shared_execution_slots_cancel_without_starting_a_process(work):
    from kanava.cli import Cli
    cli = Cli(work[0])
    cli.slots = threading.BoundedSemaphore(1)
    cli.slots.acquire()
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(KanavaError) as error:
        with cli.execution_slot(cancelled):
            pytest.fail('Cancelled waiter entered execution')
    assert error.value.code == 'EXECUTION_CANCELLED'
    cli.slots.release()
    with cli.execution_slot():
        assert not cli.slots.acquire(blocking=False)
    assert cli.slots.acquire(blocking=False)


def test_browser_form_login_keeps_same_origin_and_secure_cookie(hosted):
    _app, client, _first, _second = hosted
    page = client.get("/login")
    assert page.headers["Referrer-Policy"] == "same-origin"
    response = client.post("/auth/login", headers={"Origin": ORIGIN},
                           data={"username": "first", "password": PASSWORD}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    cookie = response.headers["set-cookie"]
    assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert client.get("/api/projects").status_code == 200
    assert client.post("/auth/login", headers={"Origin": "null"},
                       data={"username": "first", "password": PASSWORD}).status_code == 403


def test_public_login_identifies_the_running_release_without_account_access(hosted, monkeypatch):
    _app, client, _first, _second = hosted
    revision = 'a' * 40
    monkeypatch.setenv('KANAVA_REVISION', revision)
    response = client.get('/login', follow_redirects=False)
    assert response.status_code == 200
    assert response.headers['X-Kanava-Revision'] == revision
    assert response.headers['Cache-Control'] == 'no-store'
    assert client.get('/api/projects').status_code == 401
