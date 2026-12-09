"""Bounded library navigation over project metadata and retained working text."""

from __future__ import annotations

import json
from contextlib import ExitStack, contextmanager

from .errors import fail
from .integrity import strict_text

# Which projects the Library shows: the active ones, those Waiting for you lists, the archived ones, or all of
# them.
SHOWS = {
    'active': "coalesce(json_extract(e.data,'$.archived'),0)=0",
    'waiting': "coalesce(json_extract(e.data,'$.archived'),0)=0 AND e.id IN (SELECT value FROM json_each(?))",
    'archived': "coalesce(json_extract(e.data,'$.archived'),0)=1",
    'all': '1=1',
}
# Last activity, the one rule the Library orders by and the overview reports (desk._overview): the latest of
# the project record, any of its entities, its jobs, and the latest change to each of its unarchived
# translation editions.
ACTIVITY = (
    "max(coalesce(json_extract(e.data,'$.updated_at'),''),\n"
    "    coalesce((SELECT max(x.updated_at) FROM entities x WHERE x.project_id=e.id),''),\n"
    "    coalesce((SELECT max(j.updated_at) FROM jobs j WHERE j.project_id=e.id),''),\n"
    "    coalesce((SELECT max((SELECT v.created_at FROM events v WHERE v.entity_id=t.id ORDER BY v.sequence "
    "DESC LIMIT 1))\n"
    "              FROM entities t WHERE t.kind='translation_edition' AND t.project_id=e.id\n"
    "              AND coalesce(json_extract(t.data,'$.archived'),0)=0),''))"
)
# Open notes as the overview counts them: open root editorial and research threads; replies are not
# obligations.
OPEN_NOTES = (
    "(SELECT count(*) FROM entities a WHERE a.kind='annotation' AND a.project_id=e.id\n"
    "    AND json_extract(a.data,'$.type') IN ('editorial','research') AND json_extract(a.data,"
    "'$.parent_annotation_id') IS NULL\n"
    "    AND json_extract(a.data,'$.state')='open')"
)
TITLE = "unicode_fold(coalesce(json_extract(e.data,'$.title'),''))"
ORDERS = {
    'activity': f'{ACTIVITY} DESC, e.id',
    'title': f'{TITLE}, e.id',
    'notes': f'{OPEN_NOTES} DESC, {ACTIVITY} DESC, e.id',
}


def last_activity(db, project_id):
    """One project's last activity under the Library's rule, or None when nothing has happened."""
    return db.execute(f'SELECT {ACTIVITY} FROM entities e WHERE e.id=?', (project_id,)).fetchone()[0] or None


def _choice(order, show):
    if order not in ORDERS or show not in SHOWS:
        fail(
            'SCHEMA_INVALID',
            (
                'Order the Library by activity, title or notes, and show active, waiting, archived or all '
                'projects.'
            ),
        )


def _shown(services, show, args):
    (
        """The clause and arguments that select the shown projects. Waiting for you shows the projects of """
        "its own list\n"
        "(desk.waiting): the same, bounded read as the Library's strip, so the two always agree."
    )
    if show != 'waiting':
        return SHOWS[show], args
    from .desk import waiting

    return SHOWS[show], [
        *args,
        json.dumps(sorted({text['project_id'] for text in waiting(services)['texts']})),
    ]


@contextmanager
def _matching(services, query, offset, limit, project_ids):
    (
        """Yield a read snapshot and the clause selecting the library's projects that match, archived or """
        "not; callers add\n"
        "which of them to show (SHOWS)."
    )
    query = strict_text(query).strip().casefold()
    if len(query) > 1000 or '\x00' in query or offset < 0 or not 1 <= limit <= 100:
        fail(
            'SCHEMA_INVALID', 'Use a valid library page and a query of at most 1,000 characters without NUL.'
        )
    r = services.workspace.repo
    # Empty browsing never builds the text index. Search uses the existing
    # rebuildable projection; it does not alter retained texts or reviews.
    if query:
        services.project_search.sync()
    with r.connection() as db:
        db.execute('BEGIN')
        db.create_function('unicode_fold', 1, lambda value: (value or '').casefold(), deterministic=True)
        clauses, args = ["e.kind='project'"], []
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
            metadata = (
                "unicode_fold(coalesce(json_extract(e.data,'$.title'),'') || char(10) || "
                "coalesce(json_extract(e.data,'$.author'),'') || char(10) || coalesce(json_extract(e.data,"
                "'$.description'),''))"
            )
            clauses.append(
                f'(instr({metadata},?)>0 OR e.id IN (SELECT d.project_id FROM memory_document_index d WHERE '
                + ' AND '.join(text_clauses)
                + '))'
            )
            args.extend((query, *text_args))
        yield db, ' AND '.join(clauses), args


def _entries(r, db, ids):
    entries = []
    for project_id in ids:
        value, version = r.entity(db, project_id, kind='project')
        entries.append({**value, 'entity_version': version})
    return entries


def _tally(db, where, args, shown, shown_args, show):
    (
        """How many matching projects the active, archived and all choices show (and Waiting for you, when """
        "shown), and the\n"
        "open notes of the ones shown."
    )
    counts = dict.fromkeys(('active', 'archived', 'all'), 0)
    for archived, total in db.execute(
        "SELECT coalesce(json_extract(e.data,'$.archived'),0)=1,count(*) "
        f"FROM entities e WHERE {where} GROUP BY 1",
        args,
    ):
        counts['archived' if archived else 'active'] += total
    counts['all'] = counts['active'] + counts['archived']
    if show == 'waiting':
        counts['waiting'] = db.execute(
            f'SELECT count(*) FROM entities e WHERE {where} AND {shown}', shown_args
        ).fetchone()[0]
    notes = db.execute(
        f'SELECT coalesce(sum({OPEN_NOTES}),0) FROM entities e WHERE {where} AND {shown}', shown_args
    ).fetchone()[0]
    return counts, notes


def browse(services, query='', offset=0, limit=40, *, project_ids=None, order='activity', show='active'):
    (
        """A page of the Library: the projects `show` selects, in `order`, with how many each choice of """
        "`show` would list\n"
        "and how many open notes the shown projects have."
    )
    _choice(order, show)
    with _matching(services, query, offset, limit, project_ids) as (db, where, args):
        shown, shown_args = _shown(services, show, args)
        counts, notes = _tally(db, where, args, shown, shown_args, show)
        rows = db.execute(
            f'SELECT e.id FROM entities e WHERE {where} AND {shown} '
            f'ORDER BY {ORDERS[order]} LIMIT ? OFFSET ?',
            [*shown_args, limit, offset],
        ).fetchall()
        entries = _entries(services.workspace.repo, db, [row['id'] for row in rows])
    total = counts[show]
    return {
        'entries': entries,
        'total': total,
        'next_offset': offset + limit if offset + limit < total else None,
        'counts': counts,
        'open_notes': notes,
        'order': order,
        'show': show,
    }


def page(sources, query='', offset=0, limit=40, *, order='activity', show='active'):
    (
        """Several libraries paged as one, in `order`, as one library would page them. `sources` pairs """
        "each library's\n"
        "services with the projects it shares (None for the caller's own library).\n"
        "\n"
        "Each library is read in one snapshot, its search index brought up to date once: its matches are "
        "counted and ranked\n"
        "there, and only the projects that land on this page are read, from the same snapshot, so a project "
        "edited meanwhile\n"
        "shows as it matched. A page past the last match reads no projects."
    )
    _choice(order, show)
    with ExitStack() as stack:
        reads = [
            stack.enter_context(_matching(services, query, offset, limit, allowed))
            for services, allowed in sources
        ]
        counts, notes, keys, filters = {}, 0, [], []
        for index, (db, where, args) in enumerate(reads):
            shown, shown_args = _shown(sources[index][0], show, args)
            filters.append((shown, shown_args))
            tally, shown_notes = _tally(db, where, args, shown, shown_args, show)
            counts = {key: counts.get(key, 0) + value for key, value in tally.items()}
            notes += shown_notes
        total = counts[show]
        result = {'total': total, 'counts': counts, 'open_notes': notes, 'order': order, 'show': show}
        # Checked before any ranking, so an offset past the last match is never bound as a row count it cannot
        # hold.
        if offset >= total:
            return {'entries': [], 'next_offset': None, **result}
        for index, (db, where, _) in enumerate(reads):
            shown, shown_args = filters[index]
            keys += [
                ((row['activity'], row['notes'], row['title'], row['id']), index)
                for row in db.execute(
                    f'SELECT e.id,{ACTIVITY} AS activity,{OPEN_NOTES} AS notes,{TITLE} AS title '
                    'FROM entities e '
                    f'WHERE {where} AND {shown} ORDER BY {ORDERS[order]} LIMIT ?',
                    [*shown_args, offset + limit],
                )
            ]
        # The same order as ORDERS, across libraries: stable sorts from the last tie-break to the first.
        keys.sort(key=lambda item: item[0][3])
        if order == 'title':
            keys.sort(key=lambda item: item[0][2])
        else:
            keys.sort(key=lambda item: item[0][0], reverse=True)
            if order == 'notes':
                keys.sort(key=lambda item: item[0][1], reverse=True)
        entries = []
        for (_, _, _, project_id), index in keys[offset : offset + limit]:
            (services, allowed), (db, _, _) = sources[index], reads[index]
            entry = _entries(services.workspace.repo, db, [project_id])[0]
            entries.append(entry if allowed is None else {**entry, 'shared_by': allowed[project_id]})
    return {'entries': entries, 'next_offset': offset + limit if offset + limit < total else None, **result}
