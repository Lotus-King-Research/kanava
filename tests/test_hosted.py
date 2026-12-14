import hashlib
import threading
from concurrent.futures import ThreadPoolExecutor
from time import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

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
    result = client.post(
        '/auth/login', headers={'Origin': ORIGIN}, json={'username': name, 'password': PASSWORD}
    )
    assert result.status_code == 200, result.text
    return client.cookies.get(COOKIE)


def test_slow_editor_timing_needs_a_browser_session(hosted):
    _, client, _, _ = hosted
    url = '/api/account/editor-timing?action=reading&phase=advance&ms=1450'
    headers = {'Origin': ORIGIN}
    assert client.post(url, headers=headers).status_code == 401
    login(client)
    assert client.post(url, headers=headers).status_code == 204
    assert client.post(url.replace('advance', 'unknown'), headers=headers).status_code == 422


def test_recovery_leaves_out_removed_records(hosted):
    _, client, _, _ = hosted
    login(client)
    headers = {'Origin': ORIGIN, 'X-Kanava-Client': 'browser'}

    def save(key, local):
        assert (
            client.put(
                '/api/account/recovery',
                headers=headers,
                json={'key': key, 'value': {'local': local, 'databases': []}},
            ).status_code
            == 200
        )

    save('kanava-browser:test:kept', {'kanava-note': 'Unsaved work'})
    save('kanava-browser:test:removed', {'kanava-note-2': 'Saved since'})
    save('kanava-browser:test:removed', {})
    assert [entry['key'] for entry in client.get('/api/account/recovery').json()['entries']] == [
        'kanava-browser:test:kept'
    ]


def test_recovery_keeps_a_removal_while_the_whole_snapshot_from_before_remains(hosted):
    _, client, _, _ = hosted
    login(client)
    headers = {'Origin': ORIGIN, 'X-Kanava-Client': 'browser'}

    def save(key, local):
        assert (
            client.put(
                '/api/account/recovery',
                headers=headers,
                json={'key': key, 'value': {'local': local, 'databases': []}},
            ).status_code
            == 200
        )

    def keys():
        return sorted(entry['key'] for entry in client.get('/api/account/recovery').json()['entries'])

    # The browser sent its records and a removal, but not yet the empty whole snapshot (#468).
    save('kanava-browser:test', {'kanava-note': 'Unsaved work', 'kanava-note-2': 'Saved since'})
    save('kanava-browser:test:kept', {'kanava-note': 'Unsaved work'})
    save('kanava-browser:test:removed', {'kanava-note-2': 'Saved since'})
    save('kanava-browser:test:removed', {})
    save('kanava-browser:other:removed', {})
    assert keys() == ['kanava-browser:test', 'kanava-browser:test:kept', 'kanava-browser:test:removed']
    save('kanava-browser:test', {})
    assert keys() == ['kanava-browser:test:kept']


def test_agent_dictionary_permissions_cannot_be_bypassed_by_a_browser_client_label(hosted):
    _, client, _, _ = hosted
    login(client)
    user = {'Origin': ORIGIN, 'X-Kanava-Client': 'browser'}
    selection = {'expected_version': 0, 'data': {'sources': ['lotus_king']}}
    assert (
        client.put('/api/settings/global/reference_dictionaries', headers=user, json=selection).status_code
        == 200
    )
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
    created = client.post(
        '/api/projects',
        headers={**agent, 'X-Operation-Id': 'empty-agent-setup'},
        json={**setup, 'reference_dictionaries': []},
    )
    assert created.status_code == 200
    access = client.get(
        '/api/dictionaries/access',
        headers=agent,
        params={'project_id': created.json()['project']['project_id']},
    ).json()
    assert access['allowed_sources'] == []


def test_authentication_all_data_and_downloads_isolation_and_restart(hosted):
    app, client, first, second = hosted
    for path in ['/api/projects', '/api/artifacts/abc', '/api/backups', '/api/account/recovery']:
        response = client.get(path)
        assert (response.status_code, response.json()['code']) == (401, 'KANAVA_AUTHENTICATION_REQUIRED')
    assert client.get('/', follow_redirects=False).headers['location'] == '/login'
    credential = login(client)
    cookie = client.cookies.get(COOKIE)
    response = client.post(
        '/api/projects',
        headers={'Origin': ORIGIN, 'X-Kanava-Client': 'browser', 'X-Operation-Id': 'import'},
        json={'title': 'Private Tibetan', 'text': 'ཆོས།', 'auto_process': False},
    )
    assert response.status_code == 200, response.text
    project = response.json()['project']['project_id']
    assert len(client.get('/api/projects').json()) == 1
    # A forged client label cannot grant human approval to an agent token.
    token = client.post('/auth/tokens', headers={'Origin': ORIGIN}).json()['token']
    edition = response.json()['editions'][0]['translation_edition_id']
    denied = client.post(
        f'/api/editions/{edition}/segments/1/ready',
        headers={
            'Authorization': 'Bearer ' + token,
            'X-Kanava-Client': 'human-browser',
            'X-Operation-Id': 'spoof-ready',
        },
        json={'revision': 1, 'ready': True},
    )
    assert denied.status_code == 403 and denied.json()['code'] == 'HUMAN_REVIEW_REQUIRED'
    assert app.state.accounts.identify(token, 'agent')['id'] == first
    assert app.state.accounts.identify(credential, 'agent') is None
    assert client.post('/auth/logout', headers={'Origin': ORIGIN}).status_code == 200
    assert client.get('/api/projects').status_code == 401
    assert app.state.accounts.identify(cookie, 'session') is None
    login(client, 'second')
    assert client.get('/api/projects').json() == []
    assert client.get('/api/projects/' + project).status_code == 404
    assert (
        client.get('/api/projects', headers={'Authorization': 'Bearer ' + token}).json()[0]['project_id']
        == project
    )
    # Persisted agent credentials work in a new application instance.
    restarted = create_hosted_app(app.state.accounts.directory, ORIGIN, enable_workers=False)
    with TestClient(restarted, base_url=ORIGIN) as another:
        assert another.get('/api/projects', headers={'Authorization': 'Bearer ' + token}).status_code == 200
        assert another.delete('/auth/tokens', headers={'Authorization': 'Bearer ' + token}).status_code == 200
        assert another.get('/api/projects', headers={'Authorization': 'Bearer ' + token}).status_code == 401
    with app.state.accounts.connection() as db:
        assert (
            db.execute(
                'SELECT 1 FROM credentials WHERE hash=?', (hashlib.sha256(token.encode()).hexdigest(),)
            ).fetchone()
            is None
        )


def test_origin_paths_executable_and_recovery_are_account_bound(hosted):
    app, client, first, second = hosted
    assert client.post('/auth/login', json={'username': 'first', 'password': PASSWORD}).status_code == 403
    assert client.get('/api/projects', headers={'Host': 'untrusted.example'}).status_code == 403
    login(client)
    headers = {'Origin': ORIGIN, 'X-Kanava-Client': 'browser'}
    assert (
        client.put('/api/account/recovery', headers={'Origin': 'https://other.example'}, json={}).status_code
        == 403
    )
    assert (
        client.put(
            '/api/account/recovery',
            headers=headers,
            json={
                'key': 'kanava-browser:test',
                'value': {'local': {'kanava-note': 'Unsaved work'}, 'databases': []},
            },
        ).status_code
        == 200
    )
    assert (
        client.get('/api/account/recovery').json()['entries'][0]['value']['local']['kanava-note']
        == 'Unsaved work'
    )
    for path, body in [
        (
            '/api/backups/preferences',
            {'data': {'directory': str(app.state.accounts.directory / 'elsewhere')}, 'expected_version': 0},
        ),
        ('/api/settings/global/execution', {'data': {'executable': '/bin/sh'}, 'expected_version': 0}),
    ]:
        result = client.put(path, headers=headers, json=body)
        assert result.status_code == 403, result.text
    login(client, 'second')
    assert client.get('/api/account/recovery').json()['entries'] == []
    # Account attribution is retained by the unchanged native repository.
    with app.state.libraries[(first, "library")].state.services.workspace.repo.connection() as db:
        assert (
            'account_id'
            in db.execute(
                "SELECT content FROM events JOIN artifacts ON artifact_ref=hash ORDER BY sequence DESC "
                "LIMIT 1"
            )
            .fetchone()[0]
            .decode()
        )


def test_bad_password_throttle_reset_and_token_expiration(tmp_path):
    accounts = Accounts(tmp_path)
    aid = accounts.create('mikko', PASSWORD)
    token = accounts.issue(aid, days=-1)
    assert accounts.identify(token, 'agent') is None

    def denied(_):
        with pytest.raises(KanavaError) as error:
            accounts.login('unknown', PASSWORD, 'one-ip')
        return error.value.status

    with ThreadPoolExecutor(max_workers=12) as pool:
        assert sorted(pool.map(denied, range(12))) == [401] * 10 + [429] * 2
    with pytest.raises(KanavaError) as error:
        accounts.login('mikko', PASSWORD, 'one-ip')
    assert error.value.status == 429
    token = accounts.issue(aid)
    accounts.reset('mikko', 'a-different-password')
    assert accounts.identify(token, 'agent') is None
    assert accounts.login('mikko', 'a-different-password', 'another-ip')


def test_legacy_sign_in_counters_do_not_carry_over(tmp_path):
    accounts = Accounts(tmp_path)
    aid = accounts.create('first', PASSWORD)
    with accounts.connection() as db:
        db.executemany(
            'INSERT INTO login_attempts VALUES(?,?)',
            [(key, time()) for key in ('ip:192.0.2.1', 'user:first') for _ in range(10)],
        )
    session = accounts.login('first', PASSWORD, '192.0.2.1')
    assert accounts.identify(session, 'session')['id'] == aid


def test_repeated_successful_sign_ins_clear_address_failures(hosted):
    _, client, _, _ = hosted
    for _ in range(11):
        wrong = client.post(
            '/auth/login',
            headers={'Origin': ORIGIN},
            json={'username': 'first', 'password': 'wrong-test-password'},
        )
        assert wrong.status_code == 401
        login(client)


def test_hosted_sign_in_throttles_the_address_and_keeps_failures_indistinguishable(hosted):
    app, client, _, _ = hosted
    headers = {'Origin': ORIGIN}
    malformed = client.post('/auth/login', headers=headers, json=['first'])
    assert (malformed.status_code, malformed.json()['code']) == (400, 'LOGIN_REQUEST_INVALID')
    wrong = {'username': 'first', 'password': 'wrong-test-password'}
    bearer_login = client.post(
        '/auth/login', headers={**headers, 'Authorization': 'Bearer fixture'}, json=wrong
    )
    assert (bearer_login.status_code, bearer_login.json()['code']) == (401, 'KANAVA_AUTHENTICATION_REQUIRED')
    missing = {**wrong, 'username': 'missing'}
    for _ in range(10):
        failure = client.post('/auth/login', headers=headers, json=wrong)
        assert failure.status_code == 401 and failure.json()['code'] == 'LOGIN_FAILED'
    for credentials in (wrong, missing):
        blocked = client.post('/auth/login', headers=headers, json=credentials)
        assert blocked.status_code == 429 and blocked.json()['code'] == 'LOGIN_RATE_LIMIT'

    other = TestClient(app, base_url=ORIGIN, client=('192.0.2.2', 12345))
    try:
        unknown = other.post('/auth/login', headers=headers, json=missing)
        assert unknown.status_code == failure.status_code and unknown.json() == failure.json()
        login(other)
    finally:
        other.close()


def test_sign_in_to_another_account_leaves_target_failures_counted(hosted):
    _, client, _, _ = hosted
    headers = {'Origin': ORIGIN}
    wrong = {'username': 'first', 'password': 'wrong-test-password'}
    for _ in range(2):
        for _ in range(5):
            assert client.post('/auth/login', headers=headers, json=wrong).status_code == 401
        login(client, 'second')
    denied = client.post('/auth/login', headers=headers, json=wrong)
    assert denied.status_code == 429 and denied.json()['code'] == 'LOGIN_RATE_LIMIT'


@pytest.mark.parametrize(
    ('peer', 'trusted', 'forwarded', 'expected'),
    [
        ('172.19.0.4', '*', '192.0.2.1, 198.51.100.1', '198.51.100.1'),
        ('172.19.0.4', '*', '192.0.2.1, 2606:4700::1', '203.0.113.1'),
        ('198.51.100.1', '172.19.0.4', '192.0.2.1', '198.51.100.1'),
    ],
)
def test_hosted_sign_in_uses_the_address_recorded_by_the_edge(
    tmp_path, monkeypatch, peer, trusted, forwarded, expected
):
    app = create_hosted_app(tmp_path / 'server', ORIGIN, enable_workers=False)
    addresses = []

    def observe_login(_username, _password, address):
        addresses.append(address)
        raise KanavaError('LOGIN_FAILED', 'The username or password is incorrect.', 401)

    monkeypatch.setattr(app.state.accounts, 'login', observe_login)
    proxy = ProxyHeadersMiddleware(app, trusted_hosts=trusted)
    with TestClient(proxy, base_url=ORIGIN, client=(peer, 12345)) as client:
        response = client.post(
            '/auth/login',
            headers={
                'Origin': ORIGIN,
                'X-Forwarded-For': forwarded,
                'CF-Connecting-IP': '203.0.113.1',
            },
            json={'username': 'first', 'password': PASSWORD},
        )
    assert response.status_code == 401 and addresses == [expected]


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
    response = client.post(
        "/auth/login",
        headers={"Origin": ORIGIN},
        data={"username": "first", "password": PASSWORD},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    cookie = response.headers["set-cookie"]
    assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert client.get("/api/projects").status_code == 200
    assert (
        client.post(
            "/auth/login", headers={"Origin": "null"}, data={"username": "first", "password": PASSWORD}
        ).status_code
        == 403
    )


def test_a_sign_in_in_use_never_ends_and_ends_after_thirty_days_unused(hosted):
    app, client, _first, _second = hosted
    accounts = app.state.accounts
    login(client)
    token = client.cookies.get(COOKIE)
    token_hash = hashlib.sha256(token.encode()).hexdigest()

    def expires(at=None):
        with accounts.connection() as db:
            if at is not None:
                db.execute('UPDATE credentials SET expires_at=? WHERE hash=?', (at, token_hash))
            return db.execute('SELECT expires_at FROM credentials WHERE hash=?', (token_hash,)).fetchone()[0]

    assert abs(expires() - (time() + 30 * 86400)) < 60
    # Used again within the hour, nothing is renewed or set.
    assert 'set-cookie' not in client.get('/api/projects').headers
    # A sign-in near its end, such as one from the seven-day releases, runs thirty days from its next use: on
    # the server and in the browser, by whichever route the browser takes.
    for path in ['/api/projects', '/auth/session', '/projects']:
        expires(time() + 3600)
        cookie = client.get(path, follow_redirects=False).headers['set-cookie']
        assert cookie.startswith(f'{COOKIE}={token};') and 'Max-Age=2592000' in cookie
        assert 'Secure' in cookie and 'HttpOnly' in cookie and 'SameSite=strict' in cookie
        assert abs(expires() - (time() + 30 * 86400)) < 60
    # Signing out still ends it, and its cookie is cleared rather than renewed.
    expires(time() + 3600)
    out = client.post('/auth/logout', headers={'Origin': ORIGIN})
    assert out.status_code == 200
    assert [c for c in out.headers.get_list('set-cookie') if c.startswith(COOKIE)] == [
        c for c in out.headers.get_list('set-cookie') if 'Max-Age=0' in c
    ]
    assert client.get('/api/projects').status_code == 401
    # Unused for thirty days, a sign-in has ended.
    login(client)
    token = client.cookies.get(COOKIE)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    expires(time() - 1)
    assert client.get('/api/projects').status_code == 401


def test_a_link_from_another_site_loads_again_here_to_send_the_sign_in_cookie(hosted):
    _app, client, _first, _second = hosted
    login(client)
    token = client.cookies.get(COOKIE)
    # A browser leaves the SameSite=Strict sign-in cookie off a navigation from another site.
    client.cookies.clear()
    click = {'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-User': '?1'}
    bounce = client.get('/projects', headers=click, follow_redirects=False)
    assert bounce.status_code == 200 and '<meta http-equiv="refresh" content="0">' in bounce.text
    assert bounce.headers['Cache-Control'] == 'no-store'
    # The page loads the same address again from this site, which sends the cookie.
    again = {'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Site': 'same-origin'}
    client.cookies.set(COOKIE, token)
    assert client.get('/projects', headers=again, follow_redirects=False).status_code != 303
    # Without a sign-in, that load goes on to /login, as data requests and navigations no click began do.
    client.cookies.clear()
    assert client.get('/projects', headers=again, follow_redirects=False).headers['location'] == '/login'
    scripted = {key: value for key, value in click.items() if key != 'Sec-Fetch-User'}
    assert client.get('/projects', headers=scripted, follow_redirects=False).headers['location'] == '/login'
    assert client.get('/api/projects', headers=click).status_code == 401


def test_public_login_identifies_the_running_release_without_account_access(hosted, monkeypatch):
    _app, client, _first, _second = hosted
    revision = 'a' * 40
    monkeypatch.setenv('KANAVA_REVISION', revision)
    response = client.get('/login', follow_redirects=False)
    assert response.status_code == 200
    assert response.headers['X-Kanava-Revision'] == revision
    assert response.headers['Cache-Control'] == 'no-store'
    assert client.get('/api/projects').status_code == 401
