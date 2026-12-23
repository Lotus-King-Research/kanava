"""Route shared project requests to the native application that owns their data."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from functools import partial
from itertools import groupby

from fastapi.routing import APIRoute
from starlette.routing import Match, compile_path

from . import desk, library
from .appearance_settings import PERSONAL
from .concordance_contracts import ConcordanceQuery, ConcordanceSourceConnect
from .contracts import (
    AppearancePresetApply,
    AppearancePresetImport,
    AppearancePresetSave,
    AppearanceSave,
    PolicyDraftSave,
    PolicyInput,
    ProposalDecision,
)
from .errors import KanavaError, fail
from .storage import operation_scope_id

_ENTITY_KINDS = {
    'projects': 'project',
    'editions': 'translation_edition',
    'source-editions': 'source_edition',
    'source-drafts': 'source_draft',
    'phonetic-drafts': 'phonetic_draft',
    'publication-tasks': 'publication_task',
    'review-runs': 'review_run',
    'review-records': 'segment_review',
    'review-contexts': 'external_review_context',
    'policies': 'policy',
    'policy-drafts': 'policy_draft',
    'appearance-presets': 'appearance_preset',
}
_RECORD_KINDS = {
    'publication-documents': 'publication_document',
    'publications': 'publication',
    'research': 'research_result',
}
_PATH_KINDS = (
    _ENTITY_KINDS.keys() | _RECORD_KINDS.keys() | {'golden-editions', 'jobs', 'sources', 'operations'}
)

OWNER_ONLY = {
    ('GET', '/api/projects/{project_id}/access'),
    ('GET', '/api/projects/{project_id}/work-backup'),
    ('PUT', '/api/projects/{project_id}/access'),
    ('DELETE', '/api/projects/{project_id}/access/{member_id}'),
    ('POST', '/api/editions/{edition_id}/imported-acceptance'),
    ('DELETE', '/api/publications/{publication_id}'),
}

# These library endpoints also accept an explicit project or edition. With no
# such target they continue to operate in the caller's library.
_QUERY_KEYS = {
    '/api/appearance/context': ('projects', 'project_id'),
    '/api/dictionaries/access': ('projects', 'project_id'),
    '/api/dictionaries/lookup': ('projects', 'project_id'),
    '/api/concordance/sources': ('projects', 'project_id'),
    '/api/concordance/history': ('projects', 'project_id'),
    '/api/memory': ('editions', 'edition_id'),
}
_BODY_KEYS = {
    ('POST', '/api/proposals/decide'): ProposalDecision,
    ('PUT', '/api/policies/{policy_id}'): PolicyInput,
    ('PUT', '/api/policy-drafts/{draft_id}'): PolicyDraftSave,
    ('PUT', '/api/appearance/preferences'): AppearanceSave,
    ('POST', '/api/appearance/presets'): AppearancePresetSave,
    ('POST', '/api/appearance/presets/import'): AppearancePresetImport,
    ('POST', '/api/appearance/presets/{preset_id}/apply'): AppearancePresetApply,
    ('POST', '/api/concordance/query'): ConcordanceQuery,
    ('POST', '/api/concordance/sources'): ConcordanceSourceConnect,
}
_BODY_PATTERNS = [(method, compile_path(path)[0]) for method, path in _BODY_KEYS]
# The generic settings endpoint can also read arbitrary internal keys. Only
# these public project settings may cross the library boundary.
_PROJECT_SETTINGS = {
    'GET': {'reference_dictionaries', 'shared_policies', 'glossary_selection'},
    'PUT': {'reference_dictionaries'},
}


def owner_required():
    fail('PROJECT_OWNER_REQUIRED', 'Only the project owner can perform this operation.', 403)


def needs_routing_body(method, path):
    return any(method == verb and pattern.match(path) for verb, pattern in _BODY_PATTERNS)


def path_key(path):
    # The first parameter of a project resource URL identifies its owning
    # project. Nested resources are checked by the native domain operation.
    if path.startswith('/api/appearance/presets/{preset_id}'):
        return 'appearance-presets', 'preset_id'
    parts = path.split('/')
    if len(parts) >= 4 and parts[1] == 'api' and parts[2] in _PATH_KINDS and parts[3].startswith('{'):
        return parts[2], parts[3][1:-1].split(':', 1)[0]
    return None


def api_routes(app):
    routes = defaultdict(list)
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path.startswith('/api/'):
            routes[route.path.split('/')[2]].append(route)
    return routes


def _body_keys(model, raw):
    try:
        body = model.model_validate_json(raw)
    except ValueError:
        return ()  # Leave request validation to the native endpoint.
    if isinstance(body, ProposalDecision):
        return tuple(('proposals', key) for key in body.proposal_ids)
    if isinstance(body, PolicyInput):
        group = {'project': 'projects', 'edition': 'editions'}.get(body.scope)
        return ((group, body.scope_id),) if group and body.scope_id else ()
    # A person's own layers stay in their own library, whichever project is open.
    if isinstance(body, (AppearanceSave, AppearancePresetApply)) and body.layer in PERSONAL:
        return ()
    keys = (('projects', body.project_id),) if body.project_id else ()
    if isinstance(body, ConcordanceQuery) and body.segment:
        keys += (('sources', body.segment.text_version_id),)
    return keys


async def request_keys(app, request):
    """Use the native route match before interpreting a path, query or body key."""
    method = request.method
    prefix = request.url.path.split('/', 3)[2:3]
    for route in app.state.api_routes.get(prefix[0] if prefix else '', ()):
        match, scope = route.matches(request.scope)
        if match is not Match.FULL:
            continue
        endpoint = method, route.path
        params = scope['path_params']
        if model := _BODY_KEYS.get(endpoint):
            raw = request.scope.get('kanava.routing_body')
            return endpoint, _body_keys(model, await request.body() if raw is None else raw)
        if method == 'GET' and route.path in _QUERY_KEYS:
            group, param = _QUERY_KEYS[route.path]
            key = request.query_params.get(param)
            return endpoint, ((group, key),) if key else ()
        if route.path == '/api/settings/{scope}/{key}' and params['key'] in _PROJECT_SETTINGS.get(method, ()):
            return endpoint, (('projects', params['scope']),)
        if endpoint == ('GET', '/api/artifacts/{ref}'):
            return endpoint, (('artifacts', params['ref']),)
        if bound := path_key(route.path):
            group, param = bound
            return endpoint, ((group, params[param]),)
        break
    return None, ()


# A source can be an ancestor of an active edition and still belong to the same project.
_SOURCE_VERSIONS = (
    "\n"
    "    WITH RECURSIVE versions(id,project_id) AS (\n"
    "        SELECT json_extract(e.data,'$.active_text_version_id'),e.project_id FROM entities e\n"
    "        WHERE e.kind='source_edition' AND (:projects IS NULL OR e.project_id IN (SELECT value FROM "
    "json_each(:projects)))\n"
    "        UNION SELECT json_extract(e.data,'$.base_text_version_id'),e.project_id FROM entities e\n"
    "        WHERE e.kind='source_edition' AND (:projects IS NULL OR e.project_id IN (SELECT value FROM "
    "json_each(:projects)))\n"
    "        UNION SELECT json_extract(e.data,'$.text_version_id'),e.project_id FROM entities e\n"
    "        WHERE e.kind='translation_edition' AND (:projects IS NULL OR e.project_id IN (SELECT value FROM "
    "json_each(:projects)))\n"
    "        UNION SELECT json_extract(a.content,'$.parent_text_version_id'),v.project_id\n"
    "        FROM versions v JOIN records r ON r.id=v.id AND r.kind='text_version'\n"
    "        JOIN artifacts a ON a.hash=r.artifact_ref\n"
    "        WHERE json_extract(a.content,'$.parent_text_version_id') IS NOT NULL\n"
    "    )\n"
)


def _project_ids(db, group, key, projects=None):
    """Resolve a resource's project from its native records or index."""
    if group == 'golden-editions':
        # A preparation is saved before its project exists, so its indexed project ID can be empty.
        # Freezing clears the project's link to the preparation; the frozen result keeps naming the project.
        rows = db.execute(
            """
            SELECT project.id FROM entities AS preparation
            JOIN entities AS project ON project.id = json_extract(preparation.data, '$.project_id')
              AND project.kind = 'project'
              AND (json_extract(project.data, '$.golden_preparation_id') = preparation.id
                   OR json_extract(preparation.data, '$.result.project_id') = project.id)
            WHERE preparation.id = ? AND preparation.kind = 'golden_preparation'
        """,
            (key,),
        )
    elif group in _ENTITY_KINDS:
        sql = 'SELECT project_id FROM entities WHERE id=? AND kind=?'
        if group == 'policies':
            sql += " AND json_extract(data,'$.scope') IN ('project','edition')"
        rows = db.execute(sql, (key, _ENTITY_KINDS[group]))
    elif group in _RECORD_KINDS:
        rows = db.execute(
            """SELECT json_extract(a.content,'$.project_id') FROM records r
            JOIN artifacts a ON a.hash=r.artifact_ref WHERE r.id=? AND r.kind=?""",
            (key, _RECORD_KINDS[group]),
        )
    elif group == 'jobs':
        rows = db.execute('SELECT project_id FROM jobs WHERE id=?', (key,))
    elif group == 'operations':
        rows = db.execute(
            """SELECT json_extract(a.content,'$.project_id') FROM records r
            JOIN artifacts a ON a.hash=r.artifact_ref WHERE r.id=? AND r.kind='operation_scope'""",
            (operation_scope_id(key),),
        ).fetchall()
        if not rows:
            # Older draft and accepted-revision receipts have the exact same
            # artifact as their retained, typed passage record.
            rows = db.execute(
                (
                    "SELECT DISTINCT e.project_id FROM operations o\n"
                    "                JOIN records r ON r.artifact_ref=o.result_ref AND r.kind IN ('draft',"
                    "'pair_revision')\n"
                    "                JOIN artifacts a ON a.hash=r.artifact_ref\n"
                    "                JOIN entities e ON e.id=json_extract(a.content,"
                    "'$.translation_edition_id') AND e.kind='translation_edition'\n"
                    "                WHERE o.idempotency_key=?"
                ),
                (key,),
            )
    elif group == 'proposals':
        rows = db.execute(
            """SELECT e.project_id FROM proposal_state p JOIN entities e ON e.id=p.edition_id
            WHERE p.proposal_id=? AND e.kind='translation_edition'""",
            (key,),
        )
    elif group in {'sources', 'artifacts'}:
        params = {'projects': None if projects is None else json.dumps(list(projects)), 'key': key}
        if group == 'sources':
            rows = db.execute(_SOURCE_VERSIONS + 'SELECT project_id FROM versions WHERE id=:key', params)
        else:
            # Image downloads for rendered source passages use the existing hash URL.
            rows = db.execute(
                _SOURCE_VERSIONS
                + """
                SELECT v.project_id FROM versions v JOIN segments s ON s.text_version_id=v.id,
                    json_each(s.data,'$.source_content.assets') asset
                WHERE json_extract(asset.value,'$.sha256')=:key
            """,
                params,
            )
    else:
        fail('NOT_FOUND', 'The requested item does not exist.', 404)
    return {row[0] for row in rows if row[0] is not None}


def project_for_keys(db, keys, projects=None):
    candidates = None
    for group, key in keys:
        found = _project_ids(db, group, key, projects)
        candidates = found if candidates is None else candidates & found
    if projects is not None:
        return min(projects.keys() & (candidates or set()), default=None)
    return next(iter(candidates)) if candidates and len(candidates) == 1 else None


def _resolve(services, keys, projects):
    with services.workspace.repo.connection() as db:
        return project_for_keys(db, keys, projects)


def _belongs_to_library(services, keys):
    with services.workspace.repo.connection() as db:
        for group, key in keys:
            if group == 'sources':
                found = db.execute(
                    "SELECT 1 FROM records WHERE kind='text_version' AND id=?", (key,)
                ).fetchone()
            elif group == 'artifacts':
                found = db.execute('SELECT 1 FROM artifacts WHERE hash=?', (key,)).fetchone()
            elif group in _ENTITY_KINDS:
                found = db.execute(
                    'SELECT 1 FROM entities WHERE id=? AND kind=?', (key, _ENTITY_KINDS[group])
                ).fetchone()
            elif group == 'operations':
                found = db.execute('SELECT 1 FROM operations WHERE idempotency_key=?', (key,)).fetchone()
            else:
                found = _project_ids(db, group, key)
            if not found:
                return False
            if group == 'projects':
                # An explicit owned project also owns validation of any
                # secondary key, even when that key is invalid in its library.
                return True
        return True


def _existing_projects(services, ids):
    with services.workspace.repo.connection() as db:
        return {
            row[0]
            for row in db.execute(
                "SELECT id FROM entities WHERE kind='project' AND id IN (SELECT value FROM json_each(?))",
                (json.dumps(list(ids)),),
            )
        }


class SharedProjects:
    def __init__(self, accounts, open_library):
        self.accounts, self.open_library = accounts, open_library

    async def libraries(self, account, own, grants=None):
        if grants is None:
            grants = await asyncio.to_thread(self.accounts.shared_projects, account['id'], account['library'])
        if not grants:
            return
        # A restored copy can retain a project's ID. Keep the active library's
        # own copy and all of its descendants together in that case.
        existing = await asyncio.to_thread(_existing_projects, own, [grant['project_id'] for grant in grants])
        for (owner, name), entries in groupby(
            grants, key=lambda grant: (grant['owner_id'], grant['owner_library'])
        ):
            projects = {
                entry['project_id']: entry['owner']
                for entry in entries
                if entry['project_id'] not in existing
            }
            if not projects:
                continue
            try:
                self.accounts.existing_library(owner, name)
            except KanavaError as exc:
                if exc.code == 'LIBRARY_MISSING':
                    continue
                raise
            app = await self.open_library(owner, name)
            yield app, projects

    async def owns_copy(self, member, project_id):
        """Whether the member's selected library holds its own project with this identity."""
        try:
            self.accounts.existing_library(member['id'], member['library'])
        except KanavaError as exc:
            if exc.code == 'LIBRARY_MISSING':
                return False
            raise
        app = await self.open_library(member['id'], member['library'])
        return bool(await asyncio.to_thread(_existing_projects, app.state.services, [project_id]))

    async def resolve(self, account, request, own):
        endpoint, keys = await request_keys(own, request)
        request.scope['kanava.project_keys'] = keys
        if not keys:
            return None
        services = own.state.services
        group, _ = keys[0]
        # A project hint distinguishes policies that reuse an ID across libraries.
        hint = request.query_params.get('project_id') if group == 'policies' else None
        if hint is not None and await asyncio.to_thread(_existing_projects, services, [hint]):
            return None
        grants = await asyncio.to_thread(self.accounts.shared_projects, account['id'], account['library'])
        if hint is None and (not grants or await asyncio.to_thread(_belongs_to_library, services, keys)):
            return None
        async for app, projects in self.libraries(account, services, grants):
            if hint is not None:
                if hint not in projects:
                    continue
                projects = {hint: projects[hint]}
            project = await asyncio.to_thread(_resolve, app.state.services, keys, projects)
            if project:
                if endpoint in OWNER_ONLY:
                    owner_required()
                method, template = endpoint
                # These native edits retain human attribution.
                if (
                    request.scope.get('kanava.actor') == 'agent'
                    and method != 'GET'
                    and (
                        template.startswith(
                            (
                                '/api/projects/{project_id}/bibliography/',
                                '/api/projects/{project_id}/witnesses/',
                            )
                        )
                        or template.startswith('/api/source-editions/{source_id}/phonetics')
                        and not template.endswith('/generate')
                    )
                ):
                    fail('HUMAN_EDITOR_REQUIRED', 'Sign in as a collaborator to make this change.', 403)
                return app, project, projects[project]
        if hint is not None:
            # Access to the named project ended: never answer from an owned policy that reuses the ID.
            fail('NOT_FOUND', 'The requested item does not exist.', 404)
        return None

    async def inventory(self, account, own):
        def projects(services, allowed=None):
            repo = services.workspace.repo
            with repo.connection() as db:
                if allowed is None:
                    return repo.entities(db, 'project')
                rows = db.execute(
                    "SELECT id FROM entities WHERE kind='project' AND id IN (SELECT value FROM json_each(?))",
                    (json.dumps(list(allowed)),),
                )
                entries = []
                for row in rows:
                    value, version = repo.entity(db, row[0], kind='project')
                    entries.append({**value, 'entity_version': version})
                return entries

        result = {project['project_id']: project for project in await asyncio.to_thread(projects, own)}
        async for app, allowed in self.libraries(account, own):
            for entry in await asyncio.to_thread(projects, app.state.services, allowed):
                result.setdefault(entry['project_id'], {**entry, 'shared_by': allowed[entry['project_id']]})
        return list(result.values())

    async def browse(self, account, own, query, offset, limit, order='activity', show='active'):
        shared = [(app.state.services, allowed) async for app, allowed in self.libraries(account, own)]
        if not shared:
            return await asyncio.to_thread(
                partial(library.browse, own, query, offset, limit, order=order, show=show)
            )
        # Owned and shared matches are paged together in one thread, each library read in one snapshot
        # (library.page).
        return await asyncio.to_thread(
            partial(library.page, [(own, None), *shared], query, offset, limit, order=order, show=show)
        )

    async def desk(self, account, own, ids, overview):
        result = await asyncio.to_thread(desk.desk, own, ids, overview)
        remaining = set(ids) - result['projects'].keys()
        if remaining:
            async for app, allowed in self.libraries(account, own):
                selected = remaining.intersection(allowed)
                if selected:
                    shared = await asyncio.to_thread(desk.desk, app.state.services, selected, overview)
                    result['projects'].update(shared['projects'])
        return result

    async def require_owned(self, account, services, project_id):
        if await asyncio.to_thread(_existing_projects, services, [project_id]):
            return
        grants = await asyncio.to_thread(self.accounts.shared_projects, account['id'], account['library'])
        if any(grant['project_id'] == project_id for grant in grants):
            owner_required()
        fail('NOT_FOUND', 'Open a project that you own to manage its access.', 404)
