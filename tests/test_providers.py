import json
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient
from test_hosted import ORIGIN, PASSWORD, login

from kanava import providers
from kanava.accounts import Accounts
from kanava.api import create_app
from kanava.cli import Cli
from kanava.contracts import ExecutionProfile
from kanava.errors import KanavaError
from kanava.hosted import create_hosted_app

HEADERS = {'Origin': ORIGIN, 'X-Kanava-Client': 'browser'}
# Each stands in for a provider's own CLI: it signs in at a terminal and keeps that where it is told.
CODEX = """#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
home = Path(os.environ['CODEX_HOME'])
kept, args = home / 'auth.json', sys.argv[1:]
assert 'OPENAI_API_KEY' not in os.environ
if args == ['--version']:
    print('codex-cli 0.180.0')
elif args == ['login', 'status']:
    print('Logged in using ChatGPT' if kept.exists() else 'Not logged in', file=sys.stderr)
    sys.exit(not kept.exists())
elif args == ['login', '--device-auth']:
    assert sys.stdin.isatty() and sys.stdout.isatty()
    print('Help: https://example.com/help')
    print('1. Open this link\\n   \\x1b[94mhttps://auth.openai.com/codex/device\\x1b[0m')
    print('2. Enter this one-time code \\x1b[90m(expires in 15 minutes)\\x1b[0m')
    print('   \\x1b[94mABCD-EFGHJ\\x1b[0m', flush=True)
    while not (Path(__file__).parent / 'approved').exists():
        time.sleep(0.05)
    kept.write_text('codex-secret')
elif args == ['debug', 'models']:
    level, name = {'effort': 'max'}, 'gpt-8-sol' if kept.read_text() == 'server' else 'gpt-9-sol'
    print(json.dumps({'models': [
        {'slug': name, 'context_window': 9, 'supported_reasoning_levels': [level]}
    ]}))
elif args == ['logout']:
    kept.unlink()
"""
CLAUDE = """#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
home, args = Path(os.environ['CLAUDE_CONFIG_DIR']), sys.argv[1:]
kept = home / '.credentials.json'
assert 'ANTHROPIC_API_KEY' not in os.environ and 'CLAUDECODE' not in os.environ
if args == ['--version']:
    print('2.1.352 (Claude Code)')
elif args == ['auth', 'status', '--json']:
    print(json.dumps({'loggedIn': kept.exists(), 'authMethod': 'claude.ai', 'email': 'reader@example.com',
                      'subscriptionType': 'max'} if kept.exists() else {'loggedIn': False}))
elif args == ['auth', 'login', '--claudeai']:
    print('visit: \\x1b]8;;https://claude.ai/oauth/authorize?x=1\\x07https://claude.ai/oauth/authorize?x=1\\x1b]8;;\\x07')
    code = input('Paste code here if prompted > ')
    if not code.startswith('good'):
        sys.exit('Login failed: invalid code ' + code)
    kept.write_text('claude-secret')
elif args[:1] == ['-p']:
    assert 'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC' not in os.environ
    assert json.loads(sys.stdin.readline())['request'] == {'subtype': 'initialize'}
    cache = home / 'cache/model-catalog'
    cache.mkdir(parents=True, exist_ok=True)
    runtime = {'max_input_tokens': 200000, 'effort_levels': ['max']}
    at = int(time.time() * 1000)
    models = [{'id': 'claude-opus-5-6', 'runtime': runtime}]
    (cache / 'org-cc.json').write_text(json.dumps(
        {'fetchedAt': at, 'staleAt': at + 60000, 'catalog': {'config': {'models': models}}}))
    sys.stdin.read()
elif args == ['auth', 'logout']:
    kept.unlink()
"""
AGY = """#!/usr/bin/env python3
import os, sys, termios, time, tty
from pathlib import Path
kept, args = Path(os.environ['HOME']) / 'signed-in', sys.argv[1:]
if args == ['--version']:
    print('1.6.4')
elif args == ['models']:
    if not kept.exists():
        sys.exit('Please sign in to view available models.')
    print('gemini-9-neon-high\\tGemini Next')
else:
    assert not args
    tty.setraw(0, termios.TCSANOW)
    def until(end):
        said = b''
        while not said.endswith(end):
            said += os.read(0, 1)
        return said
    print('\\x1b[c', end='', flush=True)
    until(b'c')
    print('\\x1b[2JSelect login method:\\r\\n> 1. Continue with Google', end='', flush=True)
    until(b'\\r')
    print('\\x1b[2Jhttps://accounts.google.com/o/oauth2/auth?x=1\\r\\nEnter the code:', end='', flush=True)
    if not until(b'\\r').startswith(b'good'):
        print('Authentication failed: invalid_grant', flush=True)
        time.sleep(30)
    kept.write_text('gemini-secret')
    time.sleep(30)
"""


@pytest.fixture
def server(tmp_path, monkeypatch):
    """A server whose own sign-in is Codex's, with two accounts."""
    root, tools = tmp_path / 'server', tmp_path / 'tools'
    (root / 'antigravity').mkdir(parents=True)
    tools.mkdir()
    for path, text in (
        (tools / 'codex', CODEX),
        (tools / 'claude', CLAUDE),
        (root / 'antigravity/agy', AGY),
    ):
        path.write_text(text)
        path.chmod(0o755)
    shared = root / 'codex'
    shared.mkdir()
    (shared / 'auth.json').write_text('server')
    (root / 'claude').mkdir()
    monkeypatch.setenv('PATH', str(tools), prepend=':')
    monkeypatch.setenv('CODEX_HOME', str(shared))
    monkeypatch.setenv('OPENAI_API_KEY', 'unused-test-value')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'unused-test-value')
    monkeypatch.setenv('CLAUDECODE', '1')
    app = create_hosted_app(root, ORIGIN, enable_workers=False)
    accounts = app.state.accounts
    first, second = accounts.create('first', PASSWORD), accounts.create('second', PASSWORD)
    with TestClient(app, base_url=ORIGIN, headers=HEADERS) as client:
        login(client)
        yield app, client, root / 'accounts' / first, root / 'accounts' / second, tools


def path(provider, rest=''):
    return f'/api/settings/providers/{provider}{rest}'


def until(client, provider, *states):
    deadline, view = time.monotonic() + 30, None
    while time.monotonic() < deadline:
        view = client.get(path(provider, '/sign-in')).json()
        if view['state'] in states:
            return view
        time.sleep(0.05)
    raise AssertionError(view)


def available(client, provider):
    models = client.get('/api/settings/models').json()['available']
    return {c['model'] for c in models if c['provider'] == provider}


def test_codex_connects_by_a_one_time_code_for_one_account_only(server):
    app, client, first, second, tools = server
    before = client.get(path('codex')).json()
    assert before == {
        'provider': 'codex',
        'name': 'Codex',
        'scope': 'server',
        'installed': True,
        'version': '0.180.0',
        'signed_in': True,
        'identity': None,
        'detail': 'ChatGPT',
        'sign_in': None,
    }
    assert client.delete(path('codex')).json()['code'] == 'SIGN_IN_NOT_OWN'

    started = client.post(path('codex', '/sign-in')).json()
    assert started['method'] == 'enter' and started['state'] in {'starting', 'waiting'}
    waiting = until(client, 'codex', 'waiting')
    assert (waiting['url'], waiting['code']) == ('https://auth.openai.com/codex/device', 'ABCD-EFGHJ')
    # Settings opened again finds the sign-in, and the one in use still works.
    status = client.get(path('codex')).json()
    assert status['sign_in'] == waiting and status['scope'] == 'server' and status['signed_in']
    assert client.post(path('codex', '/sign-in/code'), json={'code': 'good'}).status_code == 409

    (tools / 'approved').touch()
    done = until(client, 'codex', 'connected', 'failed')
    assert done['state'] == 'connected' and done['warnings'] == []
    assert done['url'] is None and done['code'] is None
    status = client.get(path('codex')).json()
    assert status['scope'] == 'account' and status['signed_in'] and status['sign_in'] is None
    # Connecting listed this account's models at once.
    assert available(client, 'codex') == {'gpt-9-sol'}

    own = list((first / providers.FOLDER / 'codex').glob('*/auth.json'))
    assert len(own) == 1 and own[0].parent.stat().st_mode & 0o777 == 0o700
    root = first.parents[1]
    assert (root / 'codex/auth.json').read_text() == 'server'
    assert not (second / providers.FOLDER).exists()

    # Its own sign-in never gives way to the server's by itself.
    services = next(inner for (aid, _), inner in app.state.libraries.items() if aid == first.name)
    services = services.state.services
    own[0].unlink()
    providers.forget(services.workspace.repo, 'codex')
    lapsed = client.get(path('codex')).json()
    assert lapsed['scope'] == 'account' and lapsed['signed_in'] is False
    with pytest.raises(KanavaError, match='Settings › Connections') as error:
        Cli(services.workspace).preflight(ExecutionProfile())
    assert error.value.code == 'AUTHENTICATION_REQUIRED'

    # Disconnecting removes it, and the account uses the server's again.
    after = client.delete(path('codex')).json()
    assert after['scope'] == 'server' and after['signed_in']
    assert not list((first / providers.FOLDER / 'codex').iterdir())


def test_claude_connects_with_a_pasted_code_that_is_never_kept(server):
    _, client, first, _, _ = server
    assert client.get(path('claude')).json()['signed_in'] is False
    models = client.get('/api/settings/models').json()
    refreshed = client.post(
        '/api/settings/models/refresh', json={'expected_version': models['version']}
    ).json()
    assert (
        'Claude is not connected, so its models were not refreshed. Connect it in Settings › Connections.'
        in refreshed['warnings']
    )
    assert 'claude-opus-5-6' not in available(client, 'claude')

    client.post(path('claude', '/sign-in'))
    waiting = until(client, 'claude', 'waiting')
    assert waiting['method'] == 'paste' and waiting['url'] == 'https://claude.ai/oauth/authorize?x=1'
    assert client.post(path('claude', '/sign-in/code'), json={'code': 'two words'}).status_code == 422
    client.post(path('claude', '/sign-in/code'), json={'code': 'good-private-code#state'})
    done = until(client, 'claude', 'connected', 'failed')
    assert done['state'] == 'connected' and done['warnings'] == []
    status = client.get(path('claude')).json()
    assert (status['scope'], status['identity'], status['detail']) == (
        'account',
        'reader@example.com',
        'Claude Max subscription',
    )
    assert available(client, 'claude') == {'claude-opus-5-6'}

    # A sign-in that fails leaves the working one alone, and no refused code is repeated.
    client.post(path('claude', '/sign-in'))
    until(client, 'claude', 'waiting')
    client.post(path('claude', '/sign-in/code'), json={'code': 'wrong-private-code'})
    failed = until(client, 'claude', 'failed', 'connected')
    assert failed['state'] == 'failed' and 'private' not in json.dumps(failed)
    assert client.get(path('claude')).json()['signed_in'] is True
    folder = first / providers.FOLDER / 'claude'
    deadline = time.monotonic() + 10
    while (
        len(kept := [item for item in folder.iterdir() if item.is_dir()]) > 1 and time.monotonic() < deadline
    ):
        time.sleep(0.05)
    assert len(kept) == 1 and (kept[0] / '.credentials.json').exists()

    library = first / 'library'
    kept = b''.join(p.read_bytes() for p in library.rglob('*') if p.is_file())
    assert b'private-code' not in kept and b'claude-secret' not in kept
    with sqlite3.connect(library / 'kanava.sqlite3') as db:
        assert [r[0] for r in db.execute("SELECT kind FROM events WHERE entity_id='provider:claude'")] == [
            'provider.connected'
        ]


def test_gemini_connects_through_antigravity_and_can_be_cancelled(server):
    _, client, _, _, _ = server
    assert client.get(path('gemini')).json()['signed_in'] is False
    client.post(path('gemini', '/sign-in'))
    waiting = until(client, 'gemini', 'waiting')
    assert waiting['url'] == 'https://accounts.google.com/o/oauth2/auth?x=1'
    assert client.delete(path('gemini', '/sign-in')).json()['state'] == 'cancelled'
    assert client.get(path('gemini')).json()['sign_in'] is None

    client.post(path('gemini', '/sign-in'))
    until(client, 'gemini', 'waiting')
    client.post(path('gemini', '/sign-in/code'), json={'code': 'bad-code'})
    assert until(client, 'gemini', 'failed', 'connected')['state'] == 'failed'

    client.post(path('gemini', '/sign-in'))
    until(client, 'gemini', 'waiting')
    client.post(path('gemini', '/sign-in/code'), json={'code': 'good-code'})
    assert until(client, 'gemini', 'failed', 'connected')['state'] == 'connected'
    status = client.get(path('gemini')).json()
    assert status['scope'] == 'account' and status['signed_in'] and status['usage'] is None
    assert available(client, 'gemini') == {'gemini-9-neon'}
    assert client.get(path('other')).status_code == 404


def test_models_follow_the_account_across_its_libraries(tmp_path):
    root = tmp_path / 'server'
    accounts = Accounts(root)
    first, second = accounts.create('first', PASSWORD), accounts.create('second', PASSWORD)
    # An earlier release kept the choice in each library: the selected one's becomes the account's.
    old = {}
    for name, slot in (('library', 'secondary'), ('other', 'tertiary')):
        directory = root / 'accounts' / first / name
        with TestClient(create_app(directory, enable_workers=False), base_url='http://127.0.0.1') as client:
            current = client.get('/api/settings/models').json()
            body = {key: current[key] for key in ('slots', 'custom')}
            body['custom'] = [{'provider': 'codex', 'model': 'gpt-9-sol', 'reasoning': 'high'}]
            body['slots'][slot] = 'codex/gpt-9-sol/high'
            body.update(expected_version=0, roles=current['roles'])
            saved = client.put('/api/settings/models', json=body, headers={'X-Kanava-Client': 'test'})
            assert saved.is_success
            old[name] = saved.json()
    accounts.select_library(first, 'other')

    app = create_hosted_app(root, ORIGIN, enable_workers=False)
    with TestClient(app, base_url=ORIGIN, headers=HEADERS) as client:
        login(client)
        adopted = client.get('/api/settings/models').json()
        assert adopted == old['other']
        body = {key: adopted[key] for key in ('slots', 'roles', 'custom')}
        body['roles'] = {**body['roles'], 'research': 'tertiary'}
        saved = client.put('/api/settings/models', json={**body, 'expected_version': adopted['version']})
        assert saved.is_success
        assert client.put('/api/account/library', json={'name': 'library'}).is_success
        assert client.get('/api/settings/models').json() == saved.json()
        login(client, 'second')
        assert client.get('/api/settings/models').json()['version'] == 0

    # The account's backup carries it, and no sign-in.
    entries, _ = accounts.backup_identities()
    recovered = Accounts(tmp_path / 'recovered')
    recovered.restore_identities(entries)
    assert recovered.setting(first, 'model_catalog') == accounts.setting(first, 'model_catalog')
    assert recovered.setting(second, 'model_catalog') == (None, 0)


def test_a_server_start_clears_unfinished_and_replaced_sign_ins(tmp_path):
    base = tmp_path / providers.FOLDER / 'claude'
    names = ['a' * 32, 'b' * 32]
    for name in names:
        (base / name).mkdir(parents=True)
    (base / 'notes').mkdir()
    (base / providers.CURRENT).write_text(names[0])
    providers.sweep(tmp_path)
    assert {item.name for item in base.iterdir()} == {names[0], 'notes', providers.CURRENT}
