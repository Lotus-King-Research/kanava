"""Bounded library navigation over project metadata and retained working text."""
from __future__ import annotations

import json
from contextlib import ExitStack, contextmanager

from .errors import fail
from .integrity import strict_text


@contextmanager
def _matching(services, query, offset, limit, project_ids):
    """Yield a read snapshot and the clause selecting the library's matching, unarchived projects."""
    query = strict_text(query).strip().casefold()
    if len(query) > 1000 or '\x00' in query or offset < 0 or not 1 <= limit <= 100:
        fail('SCHEMA_INVALID', 'Use a valid library page and a query of at most 1,000 characters without NUL.')
    r = services.workspace.repo
    # Empty browsing never builds the text index. Search uses the existing
    # rebuildable projection; it does not alter retained texts or reviews.
    if query:
        services.project_search.sync()
    with r.connection() as db:
        db.execute('BEGIN')
        db.create_function('unicode_fold', 1, lambda value: (value or '').casefold(), deterministic=True)
        clauses, args = ["e.kind='project'", "json_extract(e.data,'$.archived')=0"], []
        if project_ids is not None:
            clauses.append('e.id IN (SELECT value FROM json_each(?))')
            args.append(json.dumps(list(project_ids)))
        if query:
            text_clauses = ["d.kind IN ('source','target')", 'instr(unicode_fold(d.text),?)>0']
            text_args = [query]
            # Only active source versions and non-archived translation editions
            # appear in navigation; historical search stays in the research UI.
            text_clauses.append("""((d.kind='source' AND EXISTS (SELECT 1 FROM entities s
                WHERE s.kind='source_edition' AND s.project_id=d.project_id
                AND json_extract(s.data,'$.active_text_version_id')=d.version_id
                AND coalesce(json_extract(s.data,'$.archived'),0)=0)) OR
                (d.kind='target' AND EXISTS (SELECT 1 FROM entities t WHERE t.id=d.edition_id
                AND coalesce(json_extract(t.data,'$.archived'),0)=0)))""")
            metadata = "unicode_fold(coalesce(json_extract(e.data,'$.title'),'') || char(10) || coalesce(json_extract(e.data,'$.author'),'') || char(10) || coalesce(json_extract(e.data,'$.description'),''))"
            clauses.append(f'(instr({metadata},?)>0 OR e.id IN (SELECT d.project_id FROM memory_document_index d WHERE ' + ' AND '.join(text_clauses) + '))')
            args.extend((query, *text_args))
        yield db, ' AND '.join(clauses), args


def _entries(r, db, ids):
    entries = []
    for project_id in ids:
        value, version = r.entity(db, project_id, kind='project')
        entries.append({**value, 'entity_version': version})
    return entries


def browse(services, query='', offset=0, limit=40, *, project_ids=None):
    with _matching(services, query, offset, limit, project_ids) as (db, where, args):
        total = db.execute('SELECT count(*) FROM entities e WHERE ' + where, args).fetchone()[0]
        rows = db.execute('SELECT e.id FROM entities e WHERE ' + where + ' ORDER BY e.updated_at DESC,e.id LIMIT ? OFFSET ?', [*args, limit, offset]).fetchall()
        entries = _entries(services.workspace.repo, db, [row['id'] for row in rows])
    return {'entries': entries, 'total': total, 'next_offset': offset + limit if offset + limit < total else None}


def page(sources, query='', offset=0, limit=40):
    """Several libraries paged as one, most recently updated first, as one library would page them. `sources` pairs
    each library's services with the projects it shares (None for the caller's own library).

    Each library is read in one snapshot, its search index brought up to date once: its matches are counted and ranked
    there, and only the projects that land on this page are read, from the same snapshot, so a project edited meanwhile
    shows as it matched. A page past the last match reads no projects."""
    with ExitStack() as stack:
        reads = [stack.enter_context(_matching(services, query, offset, limit, allowed)) for services, allowed in sources]
        total, keys = 0, []
        for index, (db, where, args) in enumerate(reads):
            total += db.execute('SELECT count(*) FROM entities e WHERE ' + where, args).fetchone()[0]
            keys += [((row['updated_at'], row['id']), index) for row in db.execute(
                'SELECT e.updated_at,e.id FROM entities e WHERE ' + where + ' ORDER BY e.updated_at DESC,e.id LIMIT ?',
                [*args, offset + limit])]
        if offset >= total:
            return {'entries': [], 'total': total, 'next_offset': None}
        keys.sort(key=lambda item: item[0][1])
        keys.sort(key=lambda item: item[0][0], reverse=True)
        entries = []
        for (_, project_id), index in keys[offset:offset + limit]:
            (services, allowed), (db, _, _) = sources[index], reads[index]
            entry = _entries(services.workspace.repo, db, [project_id])[0]
            entries.append(entry if allowed is None else {**entry, 'shared_by': allowed[project_id]})
    return {'entries': entries, 'total': total, 'next_offset': offset + limit if offset + limit < total else None}
