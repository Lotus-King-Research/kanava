"""Authenticated account and project routing around native library applications."""

from __future__ import annotations

import asyncio
import os
import re
import threading
from contextlib import AsyncExitStack, asynccontextmanager
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from . import model_catalog, providers
from .accounts import Accounts, AccountSettings
from .api import create_app
from .codex_updates import codex_updates
from .errors import KanavaError, fail
from .processing_alerts import hosted_alerts
from .project_access import SharedProjects, needs_routing_body
from .routes.hosted_account import RecoveryDatabase as RecoveryDatabase
from .routes.hosted_account import RecoverySnapshot as RecoverySnapshot
from .routes.hosted_account import RecoveryStore as RecoveryStore
from .routes.hosted_account import register_account_routes
from .routes.hosted_auth import COOKIE as COOKIE
from .routes.hosted_auth import AgentGrantInput as AgentGrantInput
from .routes.hosted_auth import authenticate, register_auth_routes, session_cookie
from .routes.hosted_dispatch import register_dispatch_routes
from .routes.hosted_library import ProjectEditorInput as ProjectEditorInput
from .routes.hosted_library import register_shared_routes
from .routes.static import DIST as DIST

ACCOUNT_ID = re.compile(r'^account_[0-9a-f]{32}$')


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
                inner = create_app(
                    account_root / name,
                    allowed_hosts=[urlsplit(origin).hostname],
                    allowed_origins=[origin],
                    enable_workers=enable_workers,
                )
                repo = inner.state.services.workspace.repo
                repo.account_id = aid
                repo.hosted_root = account_root
                repo.hosted_server_root = root
                # The person's choice of models follows them, whichever of their libraries is open.
                await asyncio.to_thread(accounts.adopt_setting, aid, model_catalog.SETTING)
                repo.account_settings = AccountSettings(accounts, aid)
                # Usernames of the people who can open one of its projects, to name their work there
                # (people.py).
                repo.project_people = lambda project_id, aid=aid, name=name: accounts.project_people(
                    aid, name, project_id
                )
                # Which agent a hosted grant is, by its label, to say which agent reopened a passage
                # (people.py).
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
                await asyncio.to_thread(providers.sweep, root / 'accounts' / account['id'])
                if account['enabled']:
                    await library(account['id'], account.get('library', 'library'))
            yield

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.accounts = accounts
    app.state.libraries = apps

    authenticated = partial(authenticate, accounts)

    @app.middleware('http')
    async def boundary(request, next_call):
        if request.url.hostname != urlsplit(origin).hostname:
            return JSONResponse({'code': 'HOST_FORBIDDEN', 'message': 'Invalid host.'}, status_code=403)
        supplied = request.headers.get('origin')
        if supplied and supplied != origin:
            return JSONResponse({'code': 'ORIGIN_FORBIDDEN', 'message': 'Invalid origin.'}, status_code=403)
        if (
            request.method not in {'GET', 'HEAD', 'OPTIONS'}
            and request.headers.get('authorization', '')[:7].lower() != 'bearer '
        ):
            # Normal form login and cookie-authenticated writes require a same-origin browser request.
            if supplied != origin:
                return JSONResponse(
                    {'code': 'ORIGIN_REQUIRED', 'message': 'A same-origin request is required.'},
                    status_code=403,
                )
        try:
            if needs_routing_body(request.method, request.url.path):
                authenticated(request)
                # The outer middleware keeps the request body available to the native app.
                request.scope['kanava.routing_body'] = await request.body()
            response = await next_call(request)
        except KanavaError as exc:
            response = JSONResponse(exc.payload(), status_code=exc.status)
        if request.scope.get('kanava.session_renewed') and not any(
            value.startswith(COOKIE + '=') for value in response.headers.getlist('set-cookie')
        ):
            # The server renewed a sign-in in use; its cookie runs as long. Signing out clears it instead.
            session_cookie(response, request.cookies.get(COOKIE, ''))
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
        response.headers.setdefault(
            'Content-Security-Policy',
            (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:;"
                " media-src 'self' blob:;"
                " connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
            ),
        )
        return response

    @app.exception_handler(KanavaError)
    async def error(_request, exc):
        return JSONResponse(exc.payload(), status_code=exc.status)

    register_auth_routes(app, accounts, authenticated)
    register_shared_routes(app, accounts, library, shared, authenticated)
    register_account_routes(app, root, accounts, library, authenticated)
    register_dispatch_routes(app, library, shared, authenticated)
    return app
