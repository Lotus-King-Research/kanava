"""Hosted dispatch to the caller or shared project library."""

from __future__ import annotations

import html

from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.requests import Request as ASGIRequest

from ..errors import KanavaError
from .static import DIST, compressed_static


def register_dispatch_routes(app, library, shared, authenticated):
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
                response = (
                    JSONResponse(exc.payload(), status_code=exc.status)
                    if request.url.path.startswith('/api/')
                    else RedirectResponse('/login', status_code=303)
                )
                return await response(scope, receive, send)
            inner = await library(account['id'], account.get('library', 'library'))
            if request.method == 'GET' and request.url.path == '/sw.js':
                code = (
                    (DIST / 'sw.js')
                    .read_text()
                    .replace(
                        (
                            'Start it on this computer, for example with <code>uv run kanava</code> in its '
                            'folder.'
                        ),
                        'The server cannot be reached.',
                    )
                )
                return await Response(code, media_type='text/javascript')(scope, receive, send)
            if (
                request.method == 'GET'
                and not request.url.path.startswith(('/api/', '/auth/', '/fonts/', '/icons/'))
                and request.url.path.rsplit('/', 1)[-1] not in {'theme.js', 'sw.js', 'manifest.webmanifest'}
            ):
                if not (DIST / 'index.html').is_file():
                    return await inner(scope, receive, send)
                content = (
                    (DIST / 'index.html')
                    .read_text()
                    .replace(
                        '<head>', f'<head><meta name="kanava-account" content="{html.escape(account["id"])}">'
                    )
                )
                return await HTMLResponse(content)(scope, receive, send)
            if request.url.path.startswith('/api/'):
                target = await shared.resolve(account, request, inner)
                if target:
                    inner, scope['kanava.shared_project'], scope['kanava.shared_owner'] = target
            await inner(scope, receive, send)

    app.mount('/', Dispatch())
