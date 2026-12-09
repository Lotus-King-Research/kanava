"""Hosted library inventory, project sharing and appearance."""

from __future__ import annotations

import asyncio

from fastapi import Request
from pydantic import BaseModel, Field

from ..errors import fail
from .hosted_auth import audit_actor


class ProjectEditorInput(BaseModel):
    model_config = {'extra': 'forbid'}
    username: str = Field(min_length=1, max_length=100)


def register_shared_routes(app, accounts, library, shared, authenticated):
    async def own_library(request):
        account = authenticated(request)
        inner = await library(account['id'], account['library'])
        return account, inner.state.services

    @app.get('/api/projects')
    async def project_inventory(request: Request):
        account, services = await own_library(request)
        return await shared.inventory(account, services)

    @app.get('/api/library')
    async def browse_library(
        request: Request,
        query: str = '',
        offset: int = 0,
        limit: int = 40,
        order: str = 'activity',
        show: str = 'active',
    ):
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
        editors = await asyncio.to_thread(
            accounts.project_editors,
            account['id'],
            account['library'],
            project_id,
            audit=audit_actor(request),
        )
        return {'owner': account['username'], 'editors': editors}

    @app.put('/api/projects/{project_id}/access')
    async def add_project_editor(project_id: str, request: Request, body: ProjectEditorInput):
        account = await managing_account(project_id, request)
        member = await asyncio.to_thread(accounts.project_member, account['id'], body.username)
        # Routing keeps an account's own copy of a project, so a grant to it would never take effect.
        if await shared.owns_copy(member, project_id):
            fail(
                'PROJECT_EDITOR_CONFLICT',
                'This account already has its own copy of this project in its library.',
                409,
            )
        await asyncio.to_thread(
            accounts.add_project_editor,
            account['id'],
            account['library'],
            project_id,
            body.username,
            member_library=member['library'],
            audit=audit_actor(request),
        )
        return {'granted': True}

    @app.delete('/api/projects/{project_id}/access/{member_id}')
    async def remove_project_editor(project_id: str, member_id: str, request: Request):
        account = await managing_account(project_id, request)
        await asyncio.to_thread(
            accounts.remove_project_editor,
            account['id'],
            account['library'],
            project_id,
            member_id,
            audit=audit_actor(request),
        )
        return {'removed': True}

    @app.get('/api/appearance/context')
    async def appearance_context(request: Request, project_id: str | None = None, view: str = 'editor'):
        account, services = await own_library(request)
        if project_id:
            target = await shared.resolve(
                account, request, app.state.libraries[account['id'], account['library']]
            )
            if target:
                appearance = target[0].state.services.appearance
                personal = await asyncio.to_thread(services.appearance.context)
                return await asyncio.to_thread(appearance.context, project_id, view, personal=personal)
        return await asyncio.to_thread(services.appearance.context, project_id, view)
