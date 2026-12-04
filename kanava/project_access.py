"""Route shared project requests to the native application that owns their data."""
from __future__ import annotations

import asyncio
import json
from itertools import groupby

from starlette.routing import compile_path

from . import desk, library
from .errors import KanavaError, fail

# Expose project-bound operations explicitly. Library-wide endpoints (including
# generic settings, backups, and raw artifacts) stay in the caller's library.
_ROUTES = {
    'projects': {
        'GET': ('', 'translation-workflow', 'pipeline', 'status', 'place', 'workspace',
                'source-drafts', 'sources/{version_id}/comparison', 'search', 'annotations',
                'editorial/notes', 'editorial/notes/{annotation_id}', 'editorial/resources/{kind}',
                'threads', 'threads/{note_id}/comments', 'jobs', 'jobs-page', 'token-usage',
                'glossary', 'glossary/search', 'publication-tasks', 'publications', 'publication-history',
                'review-runs'),
        'PUT': ('workspace', 'annotations/{annotation_id}', 'bibliography/{reference_id}', 'witnesses/{witness_id}', 'glossary'),
        'PATCH': ('', 'management', 'pipeline', 'threads/{note_id}'),
        'POST': ('editions', 'languages', 'threads', 'threads/{note_id}/retry', 'process', 'processing/resume',
                 'publication-preview', 'publication-documents', 'publication-tasks', 'publications', 'glossary/collections'),
    },
    'editions': {
        'GET': ('summary', 'segments', 'reading-index', 'unresolved', 'reading-position', 'editing-position',
                'policy-context', 'note-counts', 'segments/{segment_id}', 'segments/{segment_id}/history',
                'segments/{segment_id}/history-page', 'segments/{segment_id}/versions',
                'segments/{segment_id}/versions/{record_id}/comparison', 'segments/{segment_id}/alignment-proposals',
                'segments/{segment_id}/external-reviews', 'segments/{segment_id}/source-evidence', 'carry-forward',
                'imported-acceptance'),
        'PUT': ('reading-position', 'editing-position', 'segments/{segment_id}/draft'),
        'PATCH': ('',),
        'POST': ('duplicate', 'reading-window', 'editing-window', 'segments/{segment_id}/commit',
                 'segments/{segment_id}/ready', 'segments/{segment_id}/restore/{revision}',
                 'segments/{segment_id}/alignment-proposals', 'segments/{segment_id}/source-tokens',
                 'segments/{segment_id}/source-tokens/adopt', 'segments/{segment_id}/fix',
                 'segments/{segment_id}/translation-issues/resolve', 'segments/{segment_id}/memory-suggestions',
                 'carry-forward'),
    },
    'source-editions': {
        'GET': ('phonetics', 'phonetics/{segment_id}', 'phonetics/{segment_id}/editor', 'phonetic-exceptions'),
        'PATCH': ('',),
        'PUT': ('phonetics/{segment_id}', 'phonetics/{segment_id}/draft', 'phonetic-exceptions'),
        'POST': ('drafts/open', 'derive', 'phonetics/{segment_id}/generate', 'phonetics/{segment_id}/draft/accept',
                 'phonetics/{segment_id}/draft/recover', 'phonetics/{segment_id}/candidates/accept'),
    },
    'source-drafts': {
        'GET': ('', 'index', 'position', 'preview'),
        'PUT': ('', 'position'),
        'POST': ('window', 'finish', 'abandon'),
    },
    'sources': {
        'GET': ('', 'lineage', 'segments/{segment_id}'),
        'PUT': ('segments/{segment_id}/formatting',),
        'POST': ('segments/{segment_id}/tokenize',),
    },
    'jobs': {'GET': ('', 'summary', 'steps-page', 'failures-page'), 'POST': ('control',)},
    'alignment-proposals': {'POST': ('decide',)},
    'phonetic-drafts': {'GET': ('',)},
    'publication-tasks': {'GET': ('',), 'POST': ('control',)},
    'publication-documents': {'GET': ('',)},
    'publications': {'GET': ('preview', 'outputs/{format_}')},
    'policies': {'GET': ('table',), 'PATCH': ('table',)},
    'golden-editions': {'GET': ('', 'text')},
    'review-runs': {'GET': ('status', 'terminology')},
    'review-records': {'GET': ('',)},
    'review-contexts': {'GET': ('evidence',)},
    'settings': {'GET': ('reference_dictionaries', 'shared_policies', 'glossary_selection'),
                 'PUT': ('reference_dictionaries',)},
}
_PATTERNS = {
    group: {method: tuple(compile_path('/api/' + group + '/{key}' + ('/' + path if path else ''))[0]
                          for path in paths) for method, paths in methods.items()}
    for group, methods in _ROUTES.items()
}
_ENTITY_KINDS = {
    'projects': 'project', 'editions': 'translation_edition', 'source-editions': 'source_edition',
    'source-drafts': 'source_draft', 'alignment-proposals': 'alignment_request',
    'phonetic-drafts': 'phonetic_draft', 'publication-tasks': 'publication_task',
    'review-runs': 'review_run',
    'review-records': 'segment_review', 'review-contexts': 'external_review_context', 'policies': 'policy',
    'appearance-presets': 'appearance_preset',
}
_RECORD_KINDS = {'publication-documents': 'publication_document', 'publications': 'publication'}

# A source can be an ancestor of an active edition and still belong to the same project.
_SOURCE_VERSIONS = """
    WITH RECURSIVE versions(id,project_id) AS (
        SELECT json_extract(e.data,'$.active_text_version_id'),e.project_id FROM entities e
        WHERE e.kind='source_edition' AND e.project_id IN (SELECT value FROM json_each(?))
        UNION SELECT json_extract(e.data,'$.base_text_version_id'),e.project_id FROM entities e
        WHERE e.kind='source_edition' AND e.project_id IN (SELECT value FROM json_each(?))
        UNION SELECT json_extract(a.content,'$.parent_text_version_id'),v.project_id
        FROM versions v JOIN records r ON r.id=v.id AND r.kind='text_version'
        JOIN artifacts a ON a.hash=r.artifact_ref
        WHERE json_extract(a.content,'$.parent_text_version_id') IS NOT NULL
    )
"""


def _project_ids(db, group, key, projects):
    """Resolve the primary resource, then check its project against the grant."""
    if group == 'settings':
        group = 'projects'
    if group == 'golden-editions':
        # A preparation is saved before its project exists, so its indexed project ID can be empty.
        # Freezing clears the project's link to the preparation; the frozen result keeps naming the project.
        rows = db.execute("""
            SELECT project.id FROM entities AS preparation
            JOIN entities AS project ON project.id = json_extract(preparation.data, '$.project_id')
              AND project.kind = 'project'
              AND (json_extract(project.data, '$.golden_preparation_id') = preparation.id
                   OR json_extract(preparation.data, '$.result.project_id') = project.id)
            WHERE preparation.id = ? AND preparation.kind = 'golden_preparation'
        """, (key,))
    elif group in _ENTITY_KINDS:
        sql = 'SELECT project_id FROM entities WHERE id=? AND kind=?'
        if group == 'policies':
            sql += " AND json_extract(data,'$.scope') IN ('project','edition')"
        rows = db.execute(sql, (key, _ENTITY_KINDS[group]))
    elif group in _RECORD_KINDS:
        rows = db.execute("""SELECT json_extract(a.content,'$.project_id') FROM records r
            JOIN artifacts a ON a.hash=r.artifact_ref WHERE r.id=? AND r.kind=?""", (key, _RECORD_KINDS[group]))
    elif group == 'jobs':
        rows = db.execute('SELECT project_id FROM jobs WHERE id=?', (key,))
    elif group == 'proposals':
        rows = db.execute('''SELECT e.project_id FROM proposal_state p JOIN entities e ON e.id=p.edition_id
            WHERE p.proposal_id=? AND e.kind='translation_edition' ''', (key,))
    else:
        selected = json.dumps(list(projects))
        if group == 'sources':
            rows = db.execute(_SOURCE_VERSIONS + 'SELECT project_id FROM versions WHERE id=?', (selected, selected, key))
        else:
            # Image downloads for rendered source passages use the existing hash URL.
            rows = db.execute(_SOURCE_VERSIONS + """
                SELECT v.project_id FROM versions v JOIN segments s ON s.text_version_id=v.id,
                    json_each(s.data,'$.source_content.assets') asset
                WHERE json_extract(asset.value,'$.sha256')=?
            """, (selected, selected, key))
    return {row[0] for row in rows}


def _resolve(services, group, keys, projects):
    with services.workspace.repo.connection() as db:
        candidates = set(projects)
        for key in keys:
            candidates.intersection_update(_project_ids(db, group, key, projects))
        return min(candidates, default=None)


def _belongs_to_library(services, group, keys):
    with services.workspace.repo.connection() as db:
        if group == 'sources':
            return bool(db.execute("SELECT 1 FROM records WHERE kind='text_version' AND id=?", (keys[0],)).fetchone())
        if group == 'artifacts':
            return bool(db.execute('SELECT 1 FROM artifacts WHERE hash=?', (keys[0],)).fetchone())
        if group == 'policies':
            return bool(db.execute("SELECT 1 FROM entities WHERE kind='policy' AND id=?", (keys[0],)).fetchone())
        return all(_project_ids(db, group, key, ()) for key in keys)


def _existing_projects(services, ids):
    with services.workspace.repo.connection() as db:
        return {row[0] for row in db.execute(
            "SELECT id FROM entities WHERE kind='project' AND id IN (SELECT value FROM json_each(?))",
            (json.dumps(list(ids)),))}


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
        for (owner, name), entries in groupby(grants, key=lambda grant: (grant['owner_id'], grant['owner_library'])):
            projects = {entry['project_id']: entry['owner'] for entry in entries if entry['project_id'] not in existing}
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
        path, method = request.url.path, request.method
        parts = path.split('/')
        if path in {'/api/appearance/context', '/api/dictionaries/access', '/api/dictionaries/lookup',
                    '/api/concordance/sources'} and method == 'GET':
            group, key = 'projects', request.query_params.get('project_id')
            keys = [key] if key else []
        elif path == '/api/proposals/decide' and method == 'POST':
            from .contracts import ProposalDecision

            try:
                keys = ProposalDecision.model_validate_json(request.scope['kanava.routing_body']).proposal_ids
            except ValueError:
                return None
            group = 'proposals'
        elif path == '/api/appearance/preferences' and method == 'PUT':
            from .contracts import AppearanceSave

            try:
                body = AppearanceSave.model_validate_json(request.scope['kanava.routing_body'])
            except ValueError:
                return None
            group, keys = 'projects', [body.project_id] if body.project_id and body.layer != 'global' else []
        elif method == 'GET' and len(parts) == 6 and parts[1:4] == ['api', 'appearance', 'presets'] and parts[5] == 'export':
            group, keys = 'appearance-presets', [parts[4]]
        elif len(parts) >= 4 and parts[1] == 'api':
            group = parts[2]
            if group == 'artifacts' and method == 'GET' and len(parts) == 4:
                keys = [parts[3]]
            else:
                patterns = _PATTERNS.get(group, {}).get(method, ())
                keys = [parts[3]] if any(pattern.fullmatch(path) for pattern in patterns) else []
        else:
            return None
        if not keys:
            return None
        # A glossary table is opened from a project, and an owned project may reuse a shared policy's ID.
        hint = request.query_params.get('project_id') if group == 'policies' else None
        # The account's own resources are resolved first and never depend on a collaborator's library.
        if hint is not None and await asyncio.to_thread(_existing_projects, own, [hint]):
            return None
        grants = await asyncio.to_thread(self.accounts.shared_projects, account['id'], account['library'])
        if hint is None and (not grants or await asyncio.to_thread(_belongs_to_library, own, group, keys)):
            return None
        async for app, projects in self.libraries(account, own, grants):
            if hint is not None:
                if hint not in projects:
                    continue
                projects = {hint: projects[hint]}
            project = await asyncio.to_thread(_resolve, app.state.services, group, keys, projects)
            if project:
                # These native edits retain human attribution.
                if request.scope.get('kanava.actor') == 'agent' and method != 'GET' and len(parts) > 4 and (
                    group == 'projects' and parts[4] in {'bibliography', 'witnesses'}
                    or group == 'source-editions' and parts[4] == 'phonetics' and not path.endswith('/generate')
                ):
                    fail('HUMAN_EDITOR_REQUIRED', 'Sign in as an editor to make this change.', 403)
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
                rows = db.execute("SELECT id FROM entities WHERE kind='project' AND id IN (SELECT value FROM json_each(?))",
                                  (json.dumps(list(allowed)),))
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

    async def browse(self, account, own, query, offset, limit):
        shared = [(app.state.services, allowed) async for app, allowed in self.libraries(account, own)]
        if not shared:
            return await asyncio.to_thread(library.browse, own, query, offset, limit)
        sources = [(own, None), *shared]
        # A page past the last match reads no projects.
        total = sum([await asyncio.to_thread(library.total, services, query, offset, limit, project_ids=allowed)
                     for services, allowed in sources])
        if offset >= total:
            return {'entries': [], 'total': total, 'next_offset': None}
        # Page the owned and shared matches together, most recently updated first, as one library would. Each library
        # ranks and reads its matches in one snapshot, so a concurrent edit cannot put a non-match on the page.
        pages = [await asyncio.to_thread(library.ranked, services, query, offset, limit, project_ids=allowed)
                 for services, allowed in sources]
        order = sorted(((key, entry if allowed is None else {**entry, 'shared_by': allowed[entry['project_id']]})
                        for page, (_, allowed) in zip(pages, sources, strict=True) for key, entry in page['entries']),
                       key=lambda item: item[0][1])
        order.sort(key=lambda item: item[0][0], reverse=True)
        total = sum(page['total'] for page in pages)
        return {'entries': [entry for _, entry in order[offset:offset + limit]], 'total': total,
                'next_offset': offset + limit if offset + limit < total else None}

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

    @staticmethod
    def require_owned(services, project_id):
        repo = services.workspace.repo
        with repo.connection() as db:
            if not db.execute("SELECT 1 FROM entities WHERE id=? AND kind='project'", (project_id,)).fetchone():
                fail('NOT_FOUND', 'Open a project that you own to manage its access.', 404)
