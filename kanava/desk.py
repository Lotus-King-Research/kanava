"""What the bar and the Library show at a glance: processing, progress, and when a text was last worked on.

Everything here is read with a few indexed queries, so the bar can poll it. Progress counts Ready as the
editor does (passages.py): a person's Ready on each passage's current accepted version, withheld where a
later glossary or guideline change applies to the passage.
"""

from __future__ import annotations

import json
import re

from .errors import KanavaError, fail
from .library import last_activity
from .passages import Passages
from .storage import now

ACTIVE = ('running', 'queued', 'paused', 'blocked', 'failed')
# The job that best describes what is happening now: work under way, then work that needs you.
PURPOSES = {'readable': 0, 'close': 1, 'custom': 2}
FIRST = (
    "CASE state WHEN 'running' THEN 0 WHEN 'blocked' THEN 1 WHEN 'failed' THEN 2 WHEN 'paused' THEN 3 ELSE 4 "
    "END"
)


def _error(text):
    if not text:
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return {'code': 'UNKNOWN', 'message': text}
    if not isinstance(value, dict):
        return {'code': 'UNKNOWN', 'message': str(value)}
    return {'code': str(value.get('code') or 'UNKNOWN'), 'message': str(value.get('message') or '')}


def processing(services, db, project_id, text_version_id=None):
    """Counts of unfinished work, the job that describes it best, and the jobs that need attention."""
    marks = ','.join('?' * len(ACTIVE))
    where, params = 'project_id=?', (project_id,)
    if text_version_id is not None:
        where += " AND kind='pipeline' AND json_extract(payload,'$.text_version_id')=?"
        params += (text_version_id,)
    counts = dict.fromkeys(ACTIVE, 0)
    for state, count in db.execute(
        f'SELECT state,count(*) FROM jobs WHERE {where} AND state IN ({marks}) GROUP BY state',
        (*params, *ACTIVE),
    ):
        counts[state] = count
    row = db.execute(
        f'SELECT id,run_id,kind,state,error,updated_at FROM jobs WHERE {where} AND state IN ({marks}) '
        f'ORDER BY {FIRST},rowid DESC LIMIT 1',
        (*params, *ACTIVE),
    ).fetchone()
    active = None
    if row:
        run = None
        if row['run_id']:
            found = db.execute(
                "SELECT data FROM entities WHERE id=? AND kind='pipeline_run'", (row['run_id'],)
            ).fetchone()
            run = json.loads(found['data']) if found else None
        active = {
            'job_id': row['id'],
            'kind': row['kind'],
            'state': row['state'],
            'updated_at': row['updated_at'],
            'stage': run.get('current_stage') if run else None,
            'segment': run.get('current_segment') if run else None,
            'completed': (run.get('completed_segments') or 0) if run else 0,
            'total': (run.get('total_segments') or 0) if run else 0,
            'failed': (run.get('failed_segments') or 0) if run else 0,
            'error': _error(row['error']),
        }
    attention = [
        {'job_id': item['id'], 'kind': item['kind'], 'state': item['state'], 'error': _error(item['error'])}
        for item in db.execute(
            f"SELECT id,kind,state,error FROM jobs WHERE {where} AND state IN ('blocked','failed') "
            'ORDER BY rowid DESC LIMIT 5',
            params,
        )
    ]
    state = next(
        (name for name in ('running', 'blocked', 'failed', 'queued', 'paused') if counts[name]), 'idle'
    )
    worker = services.pipeline.thread
    return {
        'state': state,
        'counts': counts,
        'active': active,
        'attention': attention,
        'worker_running': bool(worker and worker.is_alive()),
    }


def _title(db, edition_id, text_version_id):
    """
    The edition's translation of the text's title: its first Heading 1 near the start, else its first heading.
    """
    rows = db.execute(
        (
            "\n"
            "        SELECT COALESCE(json_extract(f.data,'$.formatting'),json_extract(s.data,"
            "'$.initial_formatting')) AS formatting,\n"
            "          COALESCE(json_extract(d.data,'$.text'),v.target_text,'') AS target\n"
            "        FROM segments s\n"
            "        LEFT JOIN settings f ON f.scope=s.text_version_id AND "
            "f.key='formatting:'||s.segment_id\n"
            "        LEFT JOIN heads h ON h.edition_id=? AND h.segment_id=s.segment_id\n"
            "        LEFT JOIN revisions v ON v.id=h.record_id\n"
            "        LEFT JOIN drafts d ON d.edition_id=? AND d.segment_id=s.segment_id\n"
            "        WHERE s.text_version_id=? AND s.segment_id<=20 ORDER BY s.segment_id\n"
            "    "
        ),
        (edition_id, edition_id, text_version_id),
    ).fetchall()
    headings = [
        (row['formatting'] or '', ' '.join(row['target'].split()))
        for row in rows
        if (row['formatting'] or '').startswith('h') and row['target'].strip()
    ]
    chosen = [text for formatting, text in headings if formatting == 'h1'] or [text for _, text in headings]
    # A heading's closing full stop is sentence punctuation, not part of the title.
    return re.sub(r'(?<!\.)\.$', '', chosen[0])[:180] if chosen else None


def editions(services, db, project_id):
    """Each current translation edition's size, accepted and Ready counts, title, and last change."""
    passages = Passages(services)
    out = []
    for row in db.execute(
        "SELECT id,data FROM entities WHERE kind='translation_edition' AND project_id=? "
        "ORDER BY json_extract(data,'$.created_at'),id",
        (project_id,),
    ):
        edition = json.loads(row['data'])
        if edition.get('archived'):
            continue
        version = edition['text_version_id']
        manifest = db.execute(
            'SELECT segment_count FROM manifests WHERE text_version_id=?', (version,)
        ).fetchone()
        accepted = db.execute('SELECT count(*) FROM heads WHERE edition_id=?', (row['id'],)).fetchone()[0]
        ready = passages.ready_count(row['id'], db=db)
        last = db.execute(
            'SELECT created_at FROM events WHERE entity_id=? ORDER BY sequence DESC LIMIT 1', (row['id'],)
        ).fetchone()
        out.append(
            {
                'translation_edition_id': row['id'],
                'name': edition['name'],
                'target_language': edition['target_language'],
                'purpose': edition['purpose'],
                'source_edition_id': edition['source_edition_id'],
                'text_version_id': version,
                'total': manifest[0] if manifest else None,
                'accepted': accepted,
                'ready': ready,
                'title': _title(db, row['id'], version) if manifest else None,
                'last_edited_at': last[0] if last else None,
            }
        )
    # Readable first, as the Library lists it.
    return sorted(out, key=lambda item: (PURPOSES.get(item['purpose'], 3), item['name'].casefold()))


def _summary(services, db, project_id, project):
    current = editions(services, db, project_id)
    # The Library's English title is the readable edition's, from the source edition in use.
    selected = [
        edition
        for edition in current
        if edition['source_edition_id'] == project.get('selected_source_edition_id')
    ] or current
    readable = next(
        (edition for edition in selected if edition['purpose'] == 'readable'),
        selected[0] if selected else None,
    )
    edited = [edition['last_edited_at'] for edition in current if edition['last_edited_at']]
    return {
        'project_id': project_id,
        'title': project.get('title'),
        'author': project.get('author') or '',
        'english_title': readable['title'] if readable else None,
        'last_edited_at': max(edited) if edited else None,
        'editions': current,
        'pipeline': services.projects.pipeline_settings(db, project),
        'processing': processing(services, db, project_id),
    }


def status(services, project_id, text_version_id=None):
    """The bar's poll: processing, and each edition's progress and title."""
    r = services.workspace.repo
    with r.connection() as db:
        db.execute('BEGIN')
        row = db.execute("SELECT data FROM entities WHERE id=? AND kind='project'", (project_id,)).fetchone()
        if not row:
            fail('NOT_FOUND', 'Project not found.', 404)
        summary = _summary(services, db, project_id, json.loads(row['data']))
        if text_version_id:
            source = db.execute(
                "SELECT m.segment_count FROM entities e LEFT JOIN manifests m "
                "ON m.text_version_id=json_extract(e.data,'$.text_version_id') "
                "WHERE e.project_id=? AND e.kind='translation_edition' "
                "AND json_extract(e.data,'$.text_version_id')=? LIMIT 1",
                (project_id, text_version_id),
            ).fetchone()
            if source is not None:
                total = source['segment_count']
                summary['source_status'] = {
                    'total': total,
                    'processing': processing(services, db, project_id, text_version_id)
                    if total is None
                    else None,
                }
                # Phonetics and passage styles change no translation count, so an idle Reader needs its own
                # signal (#345).
                summary['text_revision'] = sum(
                    db.execute(
                        "SELECT coalesce(sum(version),0) FROM settings WHERE scope=? AND key>=? AND key<?",
                        (text_version_id, prefix + ':', prefix + ';'),
                    ).fetchone()[0]
                    for prefix in ('formatting', 'phonetic')
                )
        return summary


def place(services, project_id):
    """The Library's Continue card: a text's summary, and where the translator was in it, the edition and
    view last used and the passage there, as the text opens again."""
    r = services.workspace.repo
    with r.connection() as db:
        db.execute('BEGIN')
        row = db.execute("SELECT data FROM entities WHERE id=? AND kind='project'", (project_id,)).fetchone()
        if not row:
            fail('NOT_FOUND', 'Project not found.', 404)
        project = json.loads(row['data'])
        summary = _summary(services, db, project_id, project)
        preferences = r.setting(db, project_id, r.personal_key('workspace'), {})[0] or {}
        view = 'reader' if preferences.get('view') == 'reader' else 'editor'
        current = summary['editions']
        selected = [
            edition
            for edition in current
            if edition['source_edition_id'] == project.get('selected_source_edition_id')
        ] or current
        chosen = (
            next(
                (
                    edition
                    for edition in current
                    if edition['translation_edition_id'] == preferences.get('editionId')
                ),
                None,
            )
            or next((edition for edition in selected if edition['purpose'] == 'readable'), None)
            or (selected[0] if selected else None)
        )
        segment = None
        if chosen:
            position = r.setting(
                db, chosen['translation_edition_id'], r.personal_key(view + '_position'), None
            )[0]
            if isinstance(position, dict) and position.get('text_version_id') == chosen['text_version_id']:
                segment = position.get('segment_id')
        summary['place'] = {
            'translation_edition_id': chosen['translation_edition_id'] if chosen else None,
            'view': view,
            'segment_id': segment,
        }
        return summary


# What the Library table lists under Activity & attention, each with its singular and plural reading.
ATTENTION = (
    ('alignment', '{unit} needs alignment', '{unit}s need alignment'),
    ('draft', 'unaccepted draft', 'unaccepted drafts'),
    ('untranslated', 'untranslated {unit}', 'untranslated {unit}s'),
    ('ai_findings', '{unit} with findings', '{unit}s with findings'),
    # Translated or approved before its glossary, guidelines or dictionaries changed (weak spots T6).
    ('policy_updates', '{unit} whose instructions changed', '{unit}s whose instructions changed'),
)


def attention_counts(totals, editions=1):
    """Count translations when each source passage contributes once per edition."""
    unit = 'translation' if editions > 1 else 'passage'
    across = f' across {editions} editions' if editions > 1 else ''
    return [
        f'{totals[key]} {(one if totals[key] == 1 else many).format(unit=unit)}{across}'
        for key, one, many in ATTENTION
        if totals.get(key)
    ]


def _current_source(db, project, editions):
    source = db.execute(
        "SELECT data FROM entities WHERE id=? AND kind='source_edition'",
        (project['selected_source_edition_id'],),
    ).fetchone()
    source = json.loads(source[0]) if source else {}
    return source, [
        e
        for e in editions
        if e['source_edition_id'] == project['selected_source_edition_id']
        and e['text_version_id'] == source.get('active_text_version_id')
    ]


def _overview(services, db, project, summary, source, current):
    """Current-source coverage and project review debt in the same read snapshot as the desk."""
    from .passages import FILTERS

    project_id = summary['project_id']
    totals = dict.fromkeys(('total', 'with_text', 'accepted', *FILTERS), 0)
    passages, waiting = Passages(services), 0
    for edition in current:
        index = passages.index(
            edition['translation_edition_id'], db=db, include_items=False, include_waiting=True
        )
        counts = index['counts']
        edition['counts'] = counts
        if project.get('archived') or project.get('signoff_cycle') or edition['total'] is None:
            edition['waiting'] = {'count': 0, 'first': None}
        else:
            edition['waiting'] = index['waiting']
        waiting += edition['waiting']['count']
        totals['total'] += edition['total'] or 0
        totals['with_text'] += (edition['total'] or 0) - counts['untranslated']
        totals['accepted'] += edition['accepted']
        for key in FILTERS:
            totals[key] += counts[key]
    if not current or any(e['total'] is None for e in current):
        totals['total'] = None

    assignments = dict.fromkeys(('reviewer', 'translator', 'unassigned'), 0)
    for row in db.execute(
        """SELECT COALESCE(json_extract(data,'$.assigned_to'),'reviewer') assigned_to,count(*) total
            FROM entities WHERE kind='annotation' AND project_id=?
            AND json_extract(data,'$.type') IN ('editorial','research')
            AND json_extract(data,'$.parent_annotation_id') IS NULL AND json_extract(data,'$.state')='open'
            GROUP BY assigned_to""",
        (project_id,),
    ):
        assignments[row['assigned_to']] = row['total']
    # A thread is a project obligation even when attached to an older source or archived edition.
    # Count roots once; additional passage attachments and replies do not create extra obligations.
    # The rule the Library orders by: record, entities, jobs and edition changes (library.ACTIVITY).
    activity = last_activity(db, project_id)
    attention = []
    jobs = summary['processing']['counts']
    for state in ('blocked', 'failed', 'paused'):
        if jobs[state]:
            attention.append(f"{jobs[state]} {state} job{'s' if jobs[state] != 1 else ''}")
    if not current:
        attention.append('No current translation editions')
    elif totals['total'] is None:
        attention.append('Source not divided into passages')
    attention.extend(attention_counts(totals, len(current)))
    priority = (
        0
        if any(jobs[state] for state in ('blocked', 'failed', 'paused'))
        else 1
        if jobs['running'] or jobs['queued']
        else 2
        if sum(assignments.values()) or attention
        else 3
    )
    summary['editions'] = current
    summary['overview'] = {
        **totals,
        'waiting': waiting,
        'open_threads': sum(assignments.values()),
        'assignments': assignments,
        'last_activity_at': activity,
        'attention': attention,
        'priority': priority,
        'source_name': source.get('name'),
        'archived': project.get('archived', False),
    }
    return summary


def desk(services, project_ids, overview=False):
    """The Library's view of a page of texts, one query set per text."""
    ids = [value for value in dict.fromkeys(project_ids) if value]
    limit = 40 if overview else 100
    if len(ids) > limit:
        fail('SCHEMA_INVALID', f'Ask for at most {limit} texts at a time.')
    r = services.workspace.repo
    with r.connection() as db:
        db.execute('BEGIN')
        as_of = now()
        result = {}
        for project_id in ids:
            row = db.execute(
                "SELECT data FROM entities WHERE id=? AND kind='project'", (project_id,)
            ).fetchone()
            if row:
                project = json.loads(row['data'])
                summary = _summary(services, db, project_id, project)
                source, current = _current_source(db, project, summary['editions'])
                if (
                    current
                    and not project.get('archived')
                    and not source.get('archived')
                    and all(e['total'] for e in current)
                ):
                    summary['project_ready'] = {
                        key: sum(e[key] for e in current) for key in ('total', 'accepted', 'ready')
                    }
                result[project_id] = (
                    _overview(services, db, project, summary, source, current) if overview else summary
                )
        return {'projects': result, **({'as_of': as_of} if overview else {})}


def waiting(services, limit=8, read=16):
    (
        """Waiting for you, across the library (coherence review W4): each current edition of a text that """
        "is not archived\n"
        "with passages that are not Ready and have findings, as a passage's inspector foot calls Waiting for "
        "you: how many,\n"
        "and the first, where the Library's band opens the text. Editions are read most recently active "
        "first, until `limit`\n"
        "with passages waiting are found or `read` have been read, so the band costs no more than a page of "
        "the Library's\n"
        "table; `complete` says whether every current edition was read."
    )
    r = services.workspace.repo
    passages = Passages(services)
    with r.connection() as db:
        db.execute('BEGIN')
        projects = {
            row['id']: json.loads(row['data'])
            for row in db.execute("SELECT id,data FROM entities WHERE kind='project'")
        }
        sources = {
            row['id']: json.loads(row['data']).get('active_text_version_id')
            for row in db.execute("SELECT id,data FROM entities WHERE kind='source_edition'")
        }
        current = []
        for row in db.execute(
            "SELECT e.id,e.project_id,e.data,\n"
            "                (SELECT ev.created_at FROM events ev WHERE ev.entity_id=e.id ORDER BY "
            "ev.sequence DESC LIMIT 1) AS last\n"
            "                FROM entities e WHERE e.kind='translation_edition'"
        ):
            edition, project = json.loads(row['data']), projects.get(row['project_id'])
            if (
                not project
                or project.get('archived')
                or project.get('signoff_cycle')
                or edition.get('archived')
            ):
                continue
            # The editions of the source in use, at its current version, as the Library counts them.
            source = project.get('selected_source_edition_id')
            if edition.get('source_edition_id') != source or edition.get('text_version_id') != sources.get(
                source
            ):
                continue
            current.append(
                (
                    row['last'] or project.get('updated_at') or '',
                    row['id'],
                    edition,
                    row['project_id'],
                    project,
                )
            )
        current.sort(key=lambda item: item[0], reverse=True)
        texts, done, complete = [], 0, True
        for updated, edition_id, edition, project_id, project in current:
            version = edition['text_version_id']
            if not db.execute('SELECT 1 FROM manifests WHERE text_version_id=?', (version,)).fetchone():
                continue
            if len(texts) >= limit or done >= read:
                complete = False
                break
            done += 1
            found = passages.waiting(edition_id, db)
            if found['count']:
                texts.append(
                    {
                        'project_id': project_id,
                        'title': project.get('title') or '',
                        'title_en': _title(db, edition_id, version),
                        'translation_edition_id': edition_id,
                        'edition_name': edition.get('name'),
                        'target_language': edition.get('target_language'),
                        'count': found['count'],
                        'segment_id': found['first'],
                        'updated_at': updated,
                    }
                )
        # How many passages and projects the list holds, for the strip that opens it.
        return {
            'texts': texts,
            'complete': complete,
            'passages': sum(text['count'] for text in texts),
            'projects': len({text['project_id'] for text in texts}),
        }


def resume(services, project_id):
    """Retry stopped jobs and release automated passes held by portable restore."""
    r = services.workspace.repo
    with r.connection() as db:
        project = db.execute(
            "SELECT data FROM entities WHERE id=? AND kind='project'", (project_id,)
        ).fetchone()
        if not project:
            fail('NOT_FOUND', 'Project not found.', 404)
        ids = [
            row[0]
            for row in db.execute(
                "SELECT id FROM jobs WHERE project_id=? AND state IN ('blocked','failed') ORDER BY rowid",
                (project_id,),
            )
        ]
    resumed = 0
    for job_id in ids:
        try:
            services.pipeline.control(job_id, 'resume')
            resumed += 1
        except KanavaError:
            # A job that finished or started meanwhile needs nothing more.
            continue
    settings = json.loads(project[0])
    for key, stage in (
        ('final_edit_cycle', services.pipeline.final_edits),
        ('signoff_cycle', services.pipeline.signoff),
    ):
        if cycle := settings.get(key):
            with r.transaction() as db:
                cycle_resumed = stage.resume_restored_cycle(db, project_id, cycle)
            if cycle_resumed:
                resumed += 1
                services.pipeline.wake.set()
    return {'resumed': resumed}
