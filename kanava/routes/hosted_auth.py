"""Hosted login, sessions and agent credentials."""

from __future__ import annotations

import asyncio
import json
from ipaddress import ip_address, ip_network
from urllib.parse import parse_qs

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field, ValidationError

from ..accounts import SESSION_SECONDS
from ..errors import KanavaError, fail
from .static import DIST

COOKIE = '__Host-kanava-session'
# The Padma edge receives traffic from these Cloudflare origin-facing networks.
# https://www.cloudflare.com/ips/
_CLOUDFLARE_NETWORKS = tuple(
    ip_network(cidr)
    for cidr in (
        '103.21.244.0/22',
        '103.22.200.0/22',
        '103.31.4.0/22',
        '104.16.0.0/13',
        '104.24.0.0/14',
        '108.162.192.0/18',
        '131.0.72.0/22',
        '141.101.64.0/18',
        '162.158.0.0/15',
        '172.64.0.0/13',
        '173.245.48.0/20',
        '188.114.96.0/20',
        '190.93.240.0/20',
        '197.234.240.0/22',
        '198.41.128.0/17',
        '2400:cb00::/32',
        '2405:8100::/32',
        '2405:b500::/32',
        '2606:4700::/32',
        '2803:f800::/32',
        '2a06:98c0::/29',
        '2c0f:f248::/32',
    )
)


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


class AgentGrantInput(BaseModel):
    model_config = {'extra': 'forbid'}
    label: str = Field(min_length=1, max_length=160)
    library: str = Field(min_length=1, max_length=160)
    persistent: bool = Field(strict=True)


def session_cookie(response, token):
    """The browser's sign-in cookie, kept as long as the session lasts unused (renewed while in use)."""
    response.set_cookie(
        COOKIE, token, max_age=SESSION_SECONDS, secure=True, httponly=True, samesite='strict', path='/'
    )


def authenticate(accounts, request, *, session_only=False):
    # A supplied Authorization header never falls back to a human cookie.
    authorization = request.headers.get('authorization')
    kind = 'agent' if authorization is not None else 'session'
    if session_only and kind != 'session':
        fail('KANAVA_AUTHENTICATION_REQUIRED', 'Sign in to Kanava.', 401)
    if kind == 'agent':
        parts = authorization.split(' ', 1)
        if (
            len(parts) != 2
            or parts[0].lower() != 'bearer'
            or not parts[1]
            or any(c.isspace() for c in parts[1])
        ):
            fail('KANAVA_AUTHENTICATION_REQUIRED', 'Supply a valid agent bearer credential.', 401)
        token = parts[1]
    else:
        token = request.cookies.get(COOKIE, '')
    account = accounts.identify(token, kind) if token else None
    if not account:
        fail('KANAVA_AUTHENTICATION_REQUIRED', 'Sign in to Kanava.', 401)
    if account.pop('renewed', False):
        # The browser keeps its cookie as long as the server keeps the session (hosted.py sets it again).
        request.scope['kanava.session_renewed'] = True
    request.scope['kanava.actor'] = 'agent' if kind == 'agent' else 'local-user'
    request.scope['kanava.account'] = account['id']
    request.scope['kanava.credential_id'] = account.pop('legacy_credential_id', None) or account.get(
        'credential', {}
    ).get('id')
    return account


def audit_actor(request):
    return request.scope['kanava.actor'], request.scope['kanava.credential_id']


def register_auth_routes(app, accounts, authenticated):
    @app.get('/login')
    def login_page(error: bool = False):
        styles = sorted((DIST / 'assets').glob('*.css')) if (DIST / 'assets').is_dir() else []
        links = ''.join(f'<link rel="stylesheet" href="/assets/{p.name}">' for p in styles)
        notice = '<p role="alert">The username or password is incorrect.</p>' if error else ''
        return HTMLResponse(
            '<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
            f'            <title>Sign in · Kanava</title>{links}<body>'
            '<main style="max-width:24rem;margin:15vh auto;padding:24px">\n'
            f'            <h1>Kanava</h1><form action="/auth/login" method="post">{notice}\n'
            '            <label class="field">Username'
            '<input name="username" autocomplete="username" required autofocus></label>\n'
            '            <label class="field">Password<input type="password" name="password" '
            'autocomplete="current-password" required></label>\n'
            '            <button class="primary" type="submit">Sign in</button></form></main></body></html>'
        )

    @app.post('/auth/login')
    async def login(request: Request):
        if request.headers.get('authorization') is not None:
            fail('KANAVA_AUTHENTICATION_REQUIRED', 'Sign in to Kanava.', 401)
        body = await request.body()
        if len(body) > 8192:
            fail('LOGIN_REQUEST_INVALID', 'Invalid login request.', 400)
        is_json = request.headers.get('content-type', '').startswith('application/json')
        try:
            data = (
                json.loads(body)
                if is_json
                else {key: value[0] for key, value in parse_qs(body.decode()).items()}
            )
        except (ValueError, UnicodeError):
            fail('LOGIN_REQUEST_INVALID', 'Invalid login request.', 400)
        if not isinstance(data, dict):
            fail('LOGIN_REQUEST_INVALID', 'Invalid login request.', 400)
        try:
            token = await asyncio.to_thread(
                accounts.login,
                str(data.get('username', '')),
                str(data.get('password', '')),
                _login_address(request),
            )
        except KanavaError as exc:
            if not is_json and exc.status == 401:
                return RedirectResponse('/login?error=true', status_code=303)
            raise
        response = JSONResponse({'signed_in': True}) if is_json else RedirectResponse('/', status_code=303)
        session_cookie(response, token)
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
            fail(
                'AGENT_CREDENTIAL_INVALID',
                'Supply a label, existing library, and explicit persistence choice.',
            )
        return accounts.issue_agent(account['id'], **value.model_dump())

    @app.delete('/auth/agents/{credential_id}')
    def revoke_agent(credential_id: str, request: Request):
        account = authenticated(request)
        return accounts.revoke_agent(account['id'], credential_id, audit=audit_actor(request))
