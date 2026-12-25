"""Project glossary choice and paged search, with separately attributed Padma references."""

from __future__ import annotations

import sqlite3
from contextlib import nullcontext

from .contracts import DictionaryResource, Identity, Model, Offset
from .errors import KanavaError, fail
from .glossary_tables import FIELDS, cells, table_state
from .integrity import strict_text
from .policies import listed_collections
from .storage import SHARED_PROJECT
from .vendor.padma.utils.check_if_wylie import check_if_wylie


class GlossarySelection(Model):
    expected_version: Offset
    collection_id: Identity | None


def _editable(policy, project_id, edition_id):
    return (
        policy['scope_id'] in (project_id, edition_id)
        or policy['scope'] == 'global'
        and not SHARED_PROJECT.get()
    )


def _in_project(db, policy, project_id):
    if policy['scope'] == 'edition':
        edition = db.execute(
            "SELECT project_id FROM entities WHERE id=? AND kind='translation_edition'", (policy['scope_id'],)
        ).fetchone()
        return bool(edition) and edition[0] == project_id
    return (policy['scope'], policy['scope_id']) == ('project', project_id)


def _visible(policy, project_id, edition_id, applied):
    return (
        not SHARED_PROJECT.get()
        or policy['scope_id'] in (project_id, edition_id)
        or policy['policy_id'] in applied
    )


def overview(services, project_id, edition_id):
    r = services.workspace.repo
    with r.connection() as db:
        db.execute('BEGIN')
        edition = services.workspace.edition(db, edition_id)
        if edition.project_id != project_id:
            fail('TARGET_MISMATCH', 'Open a translation from this project.')
        choice, version = r.setting(db, project_id, 'glossary_selection', {})
        policies = listed_collections(r, db)
        effective = services.policies.effective(db, edition)
        applied = {p['policy_id'] for p in effective['collections']}
        selected = choice.get('collection_id') if version else None
        candidates = [p for p in policies if p['policy_id'] in applied and p['active']]
        if not version and candidates:
            # Prefer a project glossary over a guidelines-only or shared collection.
            candidates.sort(key=lambda p: (p['scope'] != 'project', not bool(p['entries']), p['name']))
            selected = candidates[0]['policy_id']
        collections = []
        for policy in policies:
            if not _visible(policy, project_id, edition_id, applied):
                continue
            table, _ = r.setting(db, policy['policy_id'], 'glossary_table', {})
            collections.append(
                {
                    'id': policy['policy_id'],
                    'name': policy['name'],
                    'kind': 'glossary',
                    'scope': policy['scope'],
                    'scope_id': policy['scope_id'],
                    'active': policy['active'],
                    'editable': _editable(policy, project_id, edition_id),
                    'revision': policy['revision'],
                    'count': len(policy['entries']) + len(table.get('incomplete_rows', [])),
                    'incomplete': len(table.get('incomplete_rows', [])),
                    'in_use': policy['policy_id'] in applied
                    and (not version or policy['policy_id'] == selected or policy['scope'] == 'edition'),
                }
            )
        catalog = services.dictionaries.catalog(db)
        if catalog:
            from .dictionary_access import allowed

            visible_sources = allowed(r, db, project_id) if SHARED_PROJECT.get() else None
            for source in catalog.entries:
                if visible_sources is not None and source.label not in visible_sources:
                    continue
                binding, _ = services.dictionaries.binding(db, catalog.catalog_id, source.label)
                resource = (
                    r.load(db, binding['resource_id'], DictionaryResource, 'dictionary_resource')
                    if binding
                    else None
                )
                collections.append(
                    {
                        'id': 'padma:' + source.label,
                        'name': source.title,
                        'kind': 'padma',
                        'editable': False,
                        'active': True,
                        'installed': bool(resource),
                        'catalog_id': catalog.catalog_id,
                        'count': resource.entry_count if resource else None,
                        'download_bytes': source.download_bytes,
                    }
                )
        return {
            'collections': collections,
            'selected_id': selected,
            'selection_version': version,
            'legacy_selection': not bool(version),
        }


def choose(services, project_id, request, operation_id, *, db=None):
    r = services.workspace.repo
    payload = {'project_id': project_id, 'glossary_selection': request.model_dump()}
    with r.transaction() if db is None else nullcontext(db) as db:
        prior = r.operation(db, operation_id, payload)
        if prior is not None:
            return prior
        r.entity(db, project_id, kind='project')
        if request.collection_id is not None:
            policy, _ = r.entity(db, request.collection_id, kind='policy')
            if (
                not policy['active']
                or policy['scope'] not in ('global', 'project')
                or policy['scope'] == 'project'
                and policy['scope_id'] != project_id
                or SHARED_PROJECT.get()
                and policy['scope'] == 'global'
            ):
                fail('GLOSSARY_SCOPE', 'Choose an active shared glossary or one belonging to this project.')
        before = services.policies.review_context(db, 'project', project_id)
        data = {'schema_version': 1, 'collection_id': request.collection_id}
        version = r.save_setting(db, project_id, 'glossary_selection', data, request.expected_version)
        if services.policies.on_changed:
            services.policies.on_changed(db, before)
        result = {'selected_id': request.collection_id, 'selection_version': version}
        r.finish_operation(db, operation_id, payload, result)
        return result


def search(services, project_id, edition_id, query='', collection='all', offset=0, limit=30):
    query = strict_text(query).strip()
    if len(query) > 1000 or '\x00' in query or offset < 0 or not 1 <= limit <= 100:
        fail('SCHEMA_INVALID', 'Use a glossary search of at most 1,000 characters and a valid result page.')
    r = services.workspace.repo
    matches, total, unavailable = [], 0, []
    folded = query.casefold()
    with r.connection() as db:
        db.execute('BEGIN')
        edition = services.workspace.edition(db, edition_id)
        if edition.project_id != project_id:
            fail('TARGET_MISMATCH', 'Search from a translation in this project.')
        policies = listed_collections(r, db)
        applied = (
            {p['policy_id'] for p in services.policies.effective(db, edition)['collections']}
            if SHARED_PROJECT.get()
            else set()
        )
        for policy in sorted(policies, key=lambda p: (p['name'].casefold(), p['policy_id'])):
            if (
                not policy['active']
                or collection not in ('all', policy['policy_id'])
                or not _visible(policy, project_id, edition_id, applied)
            ):
                continue
            _, entries, _ = table_state(services, db, policy['policy_id'])
            for index, entry in enumerate(entries):
                if folded and not any(folded in entry.get(key, '').casefold() for key in FIELDS):
                    continue
                if offset <= total < offset + limit:
                    matches.append(
                        {
                            'kind': 'glossary',
                            'collection_id': policy['policy_id'],
                            'collection_name': policy['name'],
                            'entry_id': entry['entry_id'],
                            'row': index + 1,
                            'cells': cells(entry),
                            'editable': _editable(policy, project_id, edition_id),
                        }
                    )
                total += 1
        catalog = services.dictionaries.catalog(db)
        normalized = (check_if_wylie(query) or query).casefold() if query else ''
        from .dictionary_access import allowed, constrain
        from .storage import AUDIT_ACTOR

        permitted = (
            allowed(r, db, project_id) if AUDIT_ACTOR.get() == 'agent' or SHARED_PROJECT.get() else None
        )
        if permitted is not None and collection.startswith('padma:'):
            constrain(r, db, project_id, [collection.removeprefix('padma:')])
        for source in catalog.entries if catalog else []:
            if permitted is not None and source.label not in permitted:
                continue
            if collection not in ('all', 'padma:' + source.label):
                continue
            binding, _ = services.dictionaries.binding(db, catalog.catalog_id, source.label)
            if not binding:
                unavailable.append(
                    {'id': 'padma:' + source.label, 'name': source.title, 'state': 'not_downloaded'}
                )
                continue
            resource = r.load(db, binding['resource_id'], DictionaryResource, 'dictionary_resource')
            try:
                path = services.dictionaries.files.get(resource.index_sha256)
                with sqlite3.connect(f'file:{path}?mode=ro&immutable=1', uri=True) as source_db:
                    source_db.row_factory = sqlite3.Row
                    source_db.create_function('fold', 1, lambda text: text.casefold(), deterministic=True)
                    clause = (
                        '1'
                        if not query
                        else (
                            '(instr(fold(headword),?)>0 OR instr(fold(headword),?)>0 OR '
                            'instr(fold(definition),?)>0)'
                        )
                    )
                    args = [] if not query else [folded, normalized, folded]
                    count = source_db.execute(
                        'SELECT count(*) FROM entries WHERE ' + clause, args
                    ).fetchone()[0]
                    skip = max(0, offset - total)
                    take = max(0, min(limit - len(matches), count - skip))
                    rows = (
                        source_db.execute(
                            'SELECT entry_no,headword,definition FROM entries WHERE '
                            + clause
                            + ' ORDER BY entry_no LIMIT ? OFFSET ?',
                            [*args, take, skip],
                        ).fetchall()
                        if take
                        else []
                    )
                    for row in rows:
                        matches.append(
                            {
                                'kind': 'padma',
                                'collection_id': 'padma:' + source.label,
                                'collection_name': source.title,
                                'entry_id': resource.resource_id + ':' + str(row['entry_no']),
                                'headword': row['headword'],
                                'description': row['definition'],
                                'editable': False,
                                'resource_id': resource.resource_id,
                                'entry_number': row['entry_no'],
                                'data_revision': resource.data_revision,
                                'data_sha256': resource.raw_sha256,
                                'source_label': source.label,
                                'source_title': source.title,
                                'catalog_id': resource.catalog_id,
                                'index_sha256': resource.index_sha256,
                                'lookup_profile_ref': resource.lookup_profile_ref,
                                'matched_text': query,
                                'match_field': 'headword_or_description',
                            }
                        )
                    total += count
            except KanavaError:
                unavailable.append(
                    {'id': 'padma:' + source.label, 'name': source.title, 'state': 'needs_repair'}
                )
        return {
            'entries': matches,
            'total': total,
            'unavailable': unavailable,
            'next_offset': offset + len(matches) if offset + len(matches) < total else None,
        }


def register_routes(app, services):
    from fastapi import Header

    @app.get('/api/projects/{project_id}/glossary')
    def glossary_overview(project_id: str, edition_id: str):
        return overview(services, project_id, edition_id)

    @app.put('/api/projects/{project_id}/glossary')
    def glossary_selection(project_id: str, body: GlossarySelection, x_operation_id: str = Header()):
        return choose(services, project_id, body, x_operation_id)

    @app.post('/api/projects/{project_id}/glossary/collections')
    def glossary_create(project_id: str, body: GlossaryCreate, x_operation_id: str = Header()):
        return create_collection(services, project_id, body, x_operation_id)

    @app.get('/api/projects/{project_id}/glossary/search')
    def glossary_search(
        project_id: str,
        edition_id: str,
        query: str = '',
        collection: str = 'all',
        offset: int = 0,
        limit: int = 30,
    ):
        return search(services, project_id, edition_id, query, collection, offset, limit)


class GlossaryCreate(Model):
    name: str
    source_id: Identity | None = None
    expected_selection_version: Offset


def create_collection(services, project_id, request, operation_id):
    """Create or duplicate the eight-column collection and select it atomically."""
    from copy import deepcopy

    from .contracts import PolicyInput
    from .storage import identity

    name = strict_text(request.name)
    if not name.strip() or '\x00' in name:
        fail('SCHEMA_INVALID', 'Give this glossary a nonempty name without NUL.')
    r = services.workspace.repo
    payload = {'kind': 'create_glossary', 'project_id': project_id, **request.model_dump()}
    with r.transaction() as db:
        prior = r.operation(db, operation_id, payload)
        if prior is not None:
            return prior
        r.entity(db, project_id, kind='project')
        before = services.policies.review_context(db, 'project', project_id)
        entries, rows = [], []
        if request.source_id:
            source, rows, _ = table_state(services, db, request.source_id)
            if SHARED_PROJECT.get() and not _in_project(db, source, project_id):
                fail('GLOSSARY_SCOPE', 'Choose a glossary belonging to this project.')
            entries = deepcopy(source['entries'])
        collection_id = identity('glossary_')
        services.policies.save_in(
            db,
            collection_id,
            PolicyInput(name=name, scope='project', scope_id=project_id, entries=entries),
            notify=False,
        )
        if rows:
            incomplete = [row for row in rows if not row['headword'].strip() or not row['preferred'].strip()]
            r.save_setting(
                db,
                collection_id,
                'glossary_table',
                {
                    'schema_version': 1,
                    'policy_revision': 1,
                    'order': [row['entry_id'] for row in rows],
                    'incomplete_rows': incomplete,
                },
                0,
            )
        version = r.save_setting(
            db,
            project_id,
            'glossary_selection',
            {'schema_version': 1, 'collection_id': collection_id},
            request.expected_selection_version,
        )
        if services.policies.on_changed:
            services.policies.on_changed(db, before)
        services.workspace.audit(
            db, collection_id, 'glossary.created', {'source_id': request.source_id, 'project_id': project_id}
        )
        result = {'selected_id': collection_id, 'selection_version': version}
        r.finish_operation(db, operation_id, payload, result)
        return result
