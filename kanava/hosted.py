"""Authenticated account and project routing around native library applications."""
from __future__ import annotations

import asyncio
import html
import json
import os
import re
import threading
from contextlib import AsyncExitStack, asynccontextmanager
from ipaddress import ip_address, ip_network
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field, ValidationError
from starlette.requests import Request as ASGIRequest

from .accounts import Accounts
from .api import compressed_static, create_app
from .codex_updates import codex_updates
from .errors import KanavaError, fail
from .integrity import digest, json_bytes
from .processing_alerts import hosted_alerts
from .project_access import SharedProjects, needs_routing_body

COOKIE = '__Host-kanava-session'
DIST = Path(__file__).resolve().parent.parent / 'frontend' / 'dist'
ACCOUNT_ID = re.compile(r'^account_[0-9a-f]{32}$')
# The Padma edge receives traffic from these Cloudflare origin-facing networks.
# https://www.cloudflare.com/ips/
_CLOUDFLARE_NETWORKS = tuple(ip_network(cidr) for cidr in (
    '103.21.244.0/22', '103.22.200.0/22', '103.31.4.0/22', '104.16.0.0/13', '104.24.0.0/14',
    '108.162.192.0/18', '131.0.72.0/22', '141.101.64.0/18', '162.158.0.0/15', '172.64.0.0/13',
    '173.245.48.0/20', '188.114.96.0/20', '190.93.240.0/20', '197.234.240.0/22', '198.41.128.0/17',
    '2400:cb00::/32', '2405:8100::/32', '2405:b500::/32', '2606:4700::/32', '2803:f800::/32',
    '2a06:98c0::/29', '2c0f:f248::/32',
))


def _login_address(request: Request) -> str:
    client = request.client
    if client is None:
        return 'unknown'
    forwarded = request.headers.getlist('x-forwarded-for')
    # Uvicorn sets port 0 when it accepts a forwarded address. Nginx appends its peer at the end.
    if client.port != 0 or not forwarded:
        return client.host
    try:
        peer = ip_address(forwarded[-1].rpartition(',')[2].strip())
    except ValueError:
        return 'unknown'
    visitor = request.headers.getlist('cf-connecting-ip')
    if len(visitor) == 1 and any(peer in network for network in _CLOUDFLARE_NETWORKS):
        try:
            return str(ip_address(visitor[0].strip()))
        except ValueError:
            pass
    return str(peer)


class RecoveryStore(BaseModel):
    keyPath: str | list[str] | None
    autoIncrement: bool
    rows: list[dict[str, Any]]


class RecoveryDatabase(BaseModel):
    name: str
    version: int = Field(ge=1)
    stores: dict[str, RecoveryStore]


class RecoverySnapshot(BaseModel):
    local: dict[str, str]
    databases: list[RecoveryDatabase]


class AgentGrantInput(BaseModel):
    model_config = {'extra': 'forbid'}
    label: str = Field(min_length=1, max_length=160)
    library: str = Field(min_length=1, max_length=160)
    persistent: bool = Field(strict=True)


class ProjectEditorInput(BaseModel):
    model_config = {'extra': 'forbid'}
    username: str = Field(min_length=1, max_length=100)


def create_hosted_app(directory, origin: str, *, enable_workers=True, max_executions=2):
    root = Path(directory).resolve()
    origin = origin.rstrip('/')
    if urlsplit(origin).scheme != 'https' or not urlsplit(origin).hostname or urlsplit(origin).path:
        raise ValueError('Hosted Kanava requires an HTTPS origin without a path.')
    accounts = Accounts(root)
    apps = {}
    stack = AsyncExitStack()
    lock = asyncio.Lock()
    slots = threading.BoundedSemaphore(max_executions)
    review_slots = threading.BoundedSemaphore(max_executions)

    async def library(aid, name="library"):
        if not ACCOUNT_ID.fullmatch(aid):
            fail('ACCOUNT_INVALID', 'Invalid account identity.')
        if Path(name).name != name or name in {'.', '..'}:
            fail('LIBRARY_INVALID', 'Invalid account library.')
        key = (aid, name)
        async with lock:
            if key not in apps:
                account_root = root / 'accounts' / aid
                inner = create_app(account_root / name, allowed_hosts=[urlsplit(origin).hostname],
                                   allowed_origins=[origin], enable_workers=enable_workers)
                repo = inner.state.services.workspace.repo
                repo.account_id = aid
                repo.hosted_root = account_root
                repo.hosted_server_root = root
                # Usernames of the people who can open one of its projects, to name their work there (people.py).
                repo.project_people = lambda project_id, aid=aid, name=name: accounts.project_people(aid, name, project_id)
                # Which agent a hosted grant is, by its label, to say which agent reopened a passage (people.py).
                repo.agent_grant = accounts.agent_grant
                inner.state.services.pipeline.cli.slots = slots
                inner.state.services.pipeline.cli.review_slots = review_slots
                await stack.enter_async_context(inner.router.lifespan_context(inner))
                apps[key] = inner
            return apps[key]

    shared = SharedProjects(accounts, library)

    @asynccontextmanager
    async def lifespan(_app):
        async with codex_updates(), stack, hosted_alerts(root, origin, accounts, apps, enable_workers):
            for account in accounts.list():
                if account['enabled']:
                    await library(account['id'], account.get('library', 'library'))
            yield

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.accounts = accounts
    app.state.libraries = apps

    def authenticated(request, *, session_only=False):
        # A supplied Authorization header never falls back to a human cookie.
        authorization = request.headers.get('authorization')
        kind = 'agent' if authorization is not None else 'session'
        if session_only and kind != 'session':
            fail('KANAVA_AUTHENTICATION_REQUIRED', 'Sign in to Kanava.', 401)
        if kind == 'agent':
            parts = authorization.split(' ', 1)
            if len(parts) != 2 or parts[0].lower() != 'bearer' or not parts[1] or any(c.isspace() for c in parts[1]):
                fail('KANAVA_AUTHENTICATION_REQUIRED', 'Supply a valid agent bearer credential.', 401)
            token = parts[1]
        else:
            token = request.cookies.get(COOKIE, '')
        account = accounts.identify(token, kind) if token else None
        if not account:
            fail('KANAVA_AUTHENTICATION_REQUIRED', 'Sign in to Kanava.', 401)
        request.scope['kanava.actor'] = 'agent' if kind == 'agent' else 'local-user'
        request.scope['kanava.account'] = account['id']
        request.scope['kanava.credential_id'] = account.pop('legacy_credential_id', None) or account.get('credential', {}).get('id')
        return account

    def audit_actor(request):
        return request.scope['kanava.actor'], request.scope['kanava.credential_id']

    @app.middleware('http')
    async def boundary(request, next_call):
        if request.url.hostname != urlsplit(origin).hostname:
            return JSONResponse({'code': 'HOST_FORBIDDEN', 'message': 'Invalid host.'}, status_code=403)
        supplied = request.headers.get('origin')
        if supplied and supplied != origin:
            return JSONResponse({'code': 'ORIGIN_FORBIDDEN', 'message': 'Invalid origin.'}, status_code=403)
        if request.method not in {'GET', 'HEAD', 'OPTIONS'} and request.headers.get('authorization', '')[:7].lower() != 'bearer ':
            # Normal form login and cookie-authenticated writes require a same-origin browser request.
            if supplied != origin:
                return JSONResponse({'code': 'ORIGIN_REQUIRED', 'message': 'A same-origin request is required.'}, status_code=403)
        try:
            if needs_routing_body(request.method, request.url.path):
                authenticated(request)
                # The outer middleware keeps the request body available to the native app.
                request.scope['kanava.routing_body'] = await request.body()
            response = await next_call(request)
        except KanavaError as exc:
            response = JSONResponse(exc.payload(), status_code=exc.status)
        if request.url.path.startswith('/assets/'):
            response.headers['Cache-Control'] = 'public,max-age=3600'
        elif request.url.path.startswith('/fonts/') and response.status_code in {200, 206, 304}:
            # Revalidate against the selected library, whose retained fonts can differ.
            response.headers['Cache-Control'] = 'private,no-cache'
        else:
            response.headers['Cache-Control'] = 'no-store'
        if revision := os.environ.get('KANAVA_REVISION'):
            response.headers['X-Kanava-Revision'] = revision
        response.headers['X-Content-Type-Options'] = 'nosniff'
        # Same-origin form posts need their Origin; no-referrer turns it into null in Chromium.
        response.headers['Referrer-Policy'] = 'same-origin'
        response.headers.setdefault('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        return response

    @app.exception_handler(KanavaError)
    async def error(_request, exc):
        return JSONResponse(exc.payload(), status_code=exc.status)

    @app.get('/login')
    def login_page(error: bool = False):
        styles = sorted((DIST / 'assets').glob('*.css')) if (DIST / 'assets').is_dir() else []
        links = ''.join(f'<link rel="stylesheet" href="/assets/{p.name}">' for p in styles)
        notice = '<p role="alert">The username or password is incorrect.</p>' if error else ''
        return HTMLResponse(f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
            <title>Sign in · Kanava</title>{links}<body><main style="max-width:24rem;margin:15vh auto;padding:24px">
            <h1>Kanava</h1><form action="/auth/login" method="post">{notice}
            <label class="field">Username<input name="username" autocomplete="username" required autofocus></label>
            <label class="field">Password<input type="password" name="password" autocomplete="current-password" required></label>
            <button class="primary" type="submit">Sign in</button></form></main></body></html>''')

    @app.post('/auth/login')
    async def login(request: Request):
        if request.headers.get('authorization') is not None:
            fail('KANAVA_AUTHENTICATION_REQUIRED', 'Sign in to Kanava.', 401)
        body = await request.body()
        if len(body) > 8192:
            fail('LOGIN_REQUEST_INVALID', 'Invalid login request.', 400)
        is_json = request.headers.get('content-type', '').startswith('application/json')
        try:
            data = json.loads(body) if is_json else {key: value[0] for key, value in parse_qs(body.decode()).items()}
        except (ValueError, UnicodeError):
            fail('LOGIN_REQUEST_INVALID', 'Invalid login request.', 400)
        if not isinstance(data, dict):
            fail('LOGIN_REQUEST_INVALID', 'Invalid login request.', 400)
        try:
            token = await asyncio.to_thread(accounts.login, str(data.get('username', '')), str(data.get('password', '')),
                                            _login_address(request))
        except KanavaError as exc:
            if not is_json and exc.status == 401:
                return RedirectResponse('/login?error=true', status_code=303)
            raise
        response = JSONResponse({'signed_in': True}) if is_json else RedirectResponse('/', status_code=303)
        response.set_cookie(COOKIE, token, max_age=7 * 86400, secure=True, httponly=True, samesite='strict', path='/')
        return response

    @app.get('/auth/session')
    def session(request: Request):
        return authenticated(request)

    @app.post('/auth/logout')
    def logout(request: Request):
        authenticated(request, session_only=True)
        accounts.revoke(request.cookies.get(COOKIE, ''))
        response = JSONResponse({'signed_out': True})
        response.delete_cookie(COOKIE, secure=True, httponly=True, samesite='strict', path='/')
        return response

    @app.post('/auth/tokens')
    def token(request: Request):
        account = authenticated(request, session_only=True)
        return {'token': accounts.issue(account['id']), 'expires_in_days': 30}

    @app.delete('/auth/tokens')
    def revoke_token(request: Request):
        account = authenticated(request)
        credential_id = request.scope['kanava.credential_id']
        if credential_id is None:
            fail('TOKEN_INVALID', 'Supply the agent token to revoke.')
        accounts.revoke_agent(account['id'], credential_id, audit=audit_actor(request))
        return {'revoked': True}

    @app.get('/auth/agents')
    def agents(request: Request):
        account = authenticated(request)
        return {'credentials': accounts.list_agents(account['id'], audit=audit_actor(request))}

    @app.post('/auth/agents')
    async def issue_agent(request: Request):
        account = authenticated(request, session_only=True)
        body = await request.body()
        if len(body) > 8192:
            fail('AGENT_CREDENTIAL_INVALID', 'The agent credential request is too large.')
        try:
            value = AgentGrantInput.model_validate_json(body)
        except (ValueError, ValidationError):
            fail('AGENT_CREDENTIAL_INVALID', 'Supply a label, existing library, and explicit persistence choice.')
        return accounts.issue_agent(account['id'], **value.model_dump())

    @app.delete('/auth/agents/{credential_id}')
    def revoke_agent(credential_id: str, request: Request):
        account = authenticated(request)
        return accounts.revoke_agent(account['id'], credential_id, audit=audit_actor(request))

    async def own_library(request):
        account = authenticated(request)
        inner = await library(account['id'], account['library'])
        return account, inner.state.services

    @app.get('/api/projects')
    async def project_inventory(request: Request):
        account, services = await own_library(request)
        return await shared.inventory(account, services)

    @app.get('/api/library')
    async def browse_library(request: Request, query: str = '', offset: int = 0, limit: int = 40, order: str = 'activity', show: str = 'active'):
        account, services = await own_library(request)
        return await shared.browse(account, services, query, offset, limit, order, show)

    @app.get('/api/library/desk')
    async def library_desk(request: Request, ids: str = '', overview: bool = False):
        account, services = await own_library(request)
        return await shared.desk(account, services, ids.split(','), overview)

    async def managing_account(project_id, request):
        account, services = await own_library(request)
        await shared.require_owned(account, services, project_id)
        return account

    @app.get('/api/projects/{project_id}/access')
    async def project_access(project_id: str, request: Request):
        account = await managing_account(project_id, request)
        editors = await asyncio.to_thread(accounts.project_editors, account['id'], account['library'], project_id,
                                          audit=audit_actor(request))
        return {'owner': account['username'], 'editors': editors}

    @app.put('/api/projects/{project_id}/access')
    async def add_project_editor(project_id: str, request: Request, body: ProjectEditorInput):
        account = await managing_account(project_id, request)
        member = await asyncio.to_thread(accounts.project_member, account['id'], body.username)
        # Routing keeps an account's own copy of a project, so a grant to it would never take effect.
        if await shared.owns_copy(member, project_id):
            fail('PROJECT_EDITOR_CONFLICT', 'This account already has its own copy of this project in its library.', 409)
        await asyncio.to_thread(accounts.add_project_editor, account['id'], account['library'], project_id, body.username,
                                member_library=member['library'], audit=audit_actor(request))
        return {'granted': True}

    @app.delete('/api/projects/{project_id}/access/{member_id}')
    async def remove_project_editor(project_id: str, member_id: str, request: Request):
        account = await managing_account(project_id, request)
        await asyncio.to_thread(accounts.remove_project_editor, account['id'], account['library'], project_id, member_id,
                                audit=audit_actor(request))
        return {'removed': True}

    @app.get('/api/appearance/context')
    async def appearance_context(request: Request, project_id: str | None = None, view: str = 'editor'):
        account, services = await own_library(request)
        if project_id:
            target = await shared.resolve(account, request, app.state.libraries[account['id'], account['library']])
            if target:
                appearance = target[0].state.services.appearance
                personal = await asyncio.to_thread(services.appearance.context)
                return await asyncio.to_thread(appearance.context, project_id, view, personal=personal)
        return await asyncio.to_thread(services.appearance.context, project_id, view)

    @app.put('/api/account/library')
    async def select_library(request: Request):
        account = authenticated(request)
        if account.get('credential'):
            fail('AGENT_LIBRARY_FIXED', 'A named agent credential cannot change the account library.', 403)
        body = await request.json()
        name = body.get('name', '')
        if not isinstance(name, str) or Path(name).name != name or name in {'', '.', '..'}:
            fail('LIBRARY_INVALID', 'Choose a restored account library.')
        path = root / 'accounts' / account['id'] / name / 'kanava.sqlite3'
        if not path.is_file():
            fail('LIBRARY_MISSING', 'The account library does not exist.', 404)
        from .backups import audit_database
        await asyncio.to_thread(audit_database, path)
        accounts.select_library(account['id'], name)
        return {'library': name}

    @app.get('/api/account/recovery')
    async def recovery(request: Request):
        account = authenticated(request, session_only=True)
        inner = await library(account['id'], account.get('library', 'library'))
        repo = inner.state.services.workspace.repo
        with repo.connection() as db:
            return {'entries': repo.entities(db, 'account_recovery')}

    @app.put('/api/account/recovery')
    async def save_recovery(request: Request):
        account = authenticated(request, session_only=True)
        raw = await request.body()
        if len(raw) > 64 * 1024**2:
            fail('RECOVERY_TOO_LARGE', 'This recovery copy exceeds sixty-four megabytes.', 413)
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError('Not an object')
            snapshot = RecoverySnapshot.model_validate(data.get('value'))
        except (ValueError, ValidationError):
            fail('RECOVERY_INVALID', 'Invalid browser recovery snapshot.')
        key = data.get('key')
        if not isinstance(key, str) or not key.startswith('kanava-') or len(key) > 512:
            fail('RECOVERY_INVALID', 'Invalid recovery identity.')
        inner = await library(account['id'], account.get('library', 'library'))
        repo = inner.state.services.workspace.repo
        rid = 'recovery_' + digest(key)
        value = {'recovery_id': rid, 'key': key, 'value': snapshot.model_dump()}
        with repo.transaction() as db:
            existing = db.execute('SELECT data,version FROM entities WHERE id=?', (rid,)).fetchone()
            if existing is None or existing['data'] != json_bytes(value).decode():
                repo.put_entity(db, rid, 'account_recovery', value, existing['version'] if existing else 0)
        return {'saved': True}

    class Dispatch:
        async def __call__(self, scope, receive, send):
            request = ASGIRequest(scope)
            # Login styling is public; translation files, fonts and every data endpoint are authenticated.
            if request.url.path.startswith('/assets/'):
                asset_scope = {**scope, 'root_path': scope.get('root_path', '') + '/assets'}
                return await compressed_static(DIST / 'assets')(asset_scope, receive, send)
            try:
                account = authenticated(request)
            except KanavaError as exc:
                if request.url.path.startswith('/fonts/'):
                    font_scope = {**scope, 'root_path': scope.get('root_path', '') + '/fonts'}
                    return await compressed_static(DIST / 'fonts')(font_scope, receive, send)
                response = (JSONResponse(exc.payload(), status_code=exc.status) if request.url.path.startswith('/api/')
                            else RedirectResponse('/login', status_code=303))
                return await response(scope, receive, send)
            inner = await library(account['id'], account.get('library', 'library'))
            if request.method == 'GET' and request.url.path == '/sw.js':
                from fastapi.responses import Response
                code = (DIST / 'sw.js').read_text().replace('Start it on this computer, for example with <code>uv run kanava</code> in its folder.', 'The server cannot be reached.')
                return await Response(code, media_type='text/javascript')(scope, receive, send)
            if request.method == 'GET' and not request.url.path.startswith(('/api/', '/auth/', '/fonts/', '/icons/')) and request.url.path.rsplit('/', 1)[-1] not in {'theme.js', 'sw.js', 'manifest.webmanifest'}:
                if not (DIST / 'index.html').is_file():
                    return await inner(scope, receive, send)
                content = (DIST / 'index.html').read_text().replace('<head>',
                    f'<head><meta name="kanava-account" content="{html.escape(account["id"])}">')
                return await HTMLResponse(content)(scope, receive, send)
            if request.url.path.startswith('/api/'):
                target = await shared.resolve(account, request, inner)
                if target:
                    inner, scope['kanava.shared_project'], scope['kanava.shared_owner'] = target
            await inner(scope, receive, send)

    app.mount('/', Dispatch())
    return app
