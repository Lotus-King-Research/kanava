(
    """Backfills: the passages a switch or a policy change takes up, found in bounded chunks.\n"""
    "\n"
    "Switching Auto-fix or Auto-review on, or changing a glossary, guidelines, shared collections or "
    "Reference\n"
    "dictionary permissions, commits at once with a durable `backfill` job. Checking every current passage "
    "of a\n"
    "project can take minutes, so it runs afterwards, at most CHUNK_HEADS heads or skipped editions (and "
    "about CHUNK_SECONDS) per\n"
    "transaction, and saves by editors and workers never wait long behind it. The job keeps its cursor, so "
    "it\n"
    "resumes after a restart, and each chunk applies the same per-passage rules as before, so redoing one\n"
    "never queues work twice."
)

import json
import sqlite3
import time
from contextlib import suppress

from .contracts import Diagnostic, Project
from .errors import KanavaError
from .integrity import json_bytes
from .storage import identity, now

UNFINISHED = ('queued', 'running', 'paused', 'blocked', 'failed')
# The stage that reviews the passages a policy change affects. It follows Auto-review.
POLICY = 'policy_review'


def _carried(change, edition_id, cursor):
    (
        """The passage up to which a pending check has applied `change` in its edition; None once it """
        "covered all of it."
    )
    if cursor is None or cursor[0] < edition_id:
        return change['after']
    return max(change['after'], cursor[1]) if cursor[0] == edition_id and cursor[1] is not None else None


def _pruned(changes):
    (
        """Drop changes a newer one replaces for every passage they still cover: a newer global change """
        "with a lower bound."
    )
    kept, bound = [], None
    for change in reversed(changes):
        if bound is not None and bound <= change['after']:
            continue
        kept.append(change)
        if change['global']:
            bound = change['after'] if bound is None else min(bound, change['after'])
    return kept[::-1]


def switch_editions(db, project_id, after, edition_id, *, for_review=False):
    """Stream editions in cursor order, including ones that only need to be skipped."""
    bound = 'e.id=?' if edition_id else 'e.id>=?'
    start = edition_id or (after[0] if after else '')
    return db.execute(
        f"""SELECT e.id, coalesce(json_extract(e.data,'$.archived'),?)=0
            AND (NOT ? OR NOT coalesce(json_extract(source.data,'$.archived'),0))
            AND json_extract(source.data,'$.active_text_version_id')=json_extract(e.data,'$.text_version_id')
            FROM entities e LEFT JOIN entities source ON source.id=json_extract(e.data,'$.source_edition_id')
            WHERE e.kind='translation_edition' AND e.project_id=? AND {bound} ORDER BY e.id""",
        (not for_review, for_review, project_id, start),
    )


def next_heads(db, editions, after, limit, *, columns='h.edition_id,h.segment_id,h.record_id', joins=''):
    (
        """Read at most `limit` heads or empty edition markers in key order. A null segment means the """
        "edition is done."
    )
    rows = []
    for edition_id, eligible in editions:
        if after and (edition_id < after[0] or (edition_id == after[0] and after[1] is None)):
            continue
        start = after[1] if after and edition_id == after[0] else 0
        found = []
        if eligible:
            found = db.execute(
                f'SELECT {columns} FROM heads h {joins} WHERE h.edition_id=? AND h.segment_id>? '
                'ORDER BY h.segment_id LIMIT ?',
                (edition_id, start, limit - len(rows)),
            ).fetchall()
        rows.extend(found or [{'edition_id': edition_id, 'segment_id': None}])
        if len(rows) >= limit:
            break
    return rows


def _transient(error):
    """
    A write lock another connection held too long: the chunk is tried again later, the job left as it was.
    """
    return isinstance(error, sqlite3.OperationalError) and ('locked' in str(error) or 'busy' in str(error))


def _policy_for(changes, segment_id, source_text):
    """The policy a passage is reviewed under: the newest change that still covers it and applies to it."""
    for change in reversed(changes):
        if segment_id > change['after'] and (
            change['global'] or any(term in source_text for term in change['terms'])
        ):
            return change['policy_snapshot_ref']
    return None


class Backfills:
    CHUNK_HEADS = 50  # An edition with no remaining head also spends one slot.
    CHUNK_SECONDS = 0.5  # A chunk also ends once it has held the write lock this long.
    # The worker waits between chunks for longer than SQLite's longest busy-handler sleep (100 ms),
    # so a writer that is waiting always gets the lock before the next chunk does.
    PAUSE = 0.2
    # The first chunk runs while the person waits for the change to save: it takes the write lock only if it
    # is free.
    START_WAIT_MS = 100

    def __init__(self, pipeline):
        self.p, self.s, self.w, self.r = pipeline, pipeline.s, pipeline.w, pipeline.r

    def switched(self, db, project_id, stage, enabled):
        """In the switch's own transaction. Returns the job to start once that transaction commits."""
        self._stop(db, project_id, stage, 'restarted' if enabled else 'switched_off')
        if not enabled:
            if stage == 'auto_review':
                # The switch-on check takes over: it rechecks the policy for waiting reviews before they can
                # run.
                self._stop(db, project_id, POLICY, 'switched_off')
            return None
        return self._queue(db, project_id, {'stage': stage, 'after': None, 'checked': 0, 'started': 0})

    def _queue(self, db, project_id, payload, job_id=None):
        job_id = job_id or identity('backfill_job_')
        db.execute(
            'INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)',
            (
                job_id,
                project_id,
                identity('run_'),
                'backfill',
                json_bytes(payload).decode(),
                'queued',
                None,
                None,
                now(),
                now(),
            ),
        )
        self.w.audit(db, job_id, 'backfill.queued', {'project_id': project_id, 'stage': payload['stage']})
        return job_id

    def policy_changed(self, db, project_id, editions):
        """In a policy save's transaction: review the passages it affects in bounded chunks, once it commits.

        `editions` maps each affected edition to its change: the current policy's snapshot ref, whether it
        applies to every passage (`global`), and otherwise the changed glossary terms. A policy check still
        pending in the project hands over what it has not yet done, so a newer change neither loses that work
        nor queues it twice. Returns the job to start once the transaction commits."""
        job_id, changes = identity('backfill_job_'), {}
        marks = ','.join('?' * len(UNFINISHED))
        for row in db.execute(
            f"""SELECT id,payload FROM jobs WHERE project_id=? AND kind='backfill'
                AND json_extract(payload,'$.stage')=? AND state IN ({marks}) ORDER BY created_at,rowid""",
            (project_id, POLICY, *UNFINISHED),
        ).fetchall():
            pending = json.loads(row['payload'])
            for entry in pending['editions']:
                for change in entry['changes']:
                    after = _carried(change, entry['edition_id'], pending['after'])
                    if after is not None:
                        changes.setdefault(entry['edition_id'], []).append({**change, 'after': after})
            db.execute(
                "UPDATE jobs SET state='cancelled',error=NULL,updated_at=? WHERE id=?", (now(), row['id'])
            )
            self.w.audit(
                db, row['id'], 'backfill.stopped', {'reason': 'superseded', 'replacement_job_id': job_id}
            )
        for edition_id, change in editions.items():
            changes.setdefault(edition_id, []).append({**change, 'after': 0})
        return self._queue(
            db,
            project_id,
            {
                'stage': POLICY,
                'after': None,
                'checked': 0,
                'started': 0,
                'editions': [
                    {'edition_id': edition_id, 'changes': _pruned(changes[edition_id])}
                    for edition_id in sorted(changes)
                ],
            },
            job_id,
        )

    def restored(self, db, project_id, edition_id):
        """Include a restored edition in the current switch check, preserving any pending retry or resume."""
        project, _ = self.r.entity(db, project_id, Project, 'project')
        settings = self.s.projects.pipeline_settings(db, project)
        for stage in ('auto_fix', 'auto_review'):
            if not settings[stage]:
                continue
            row = db.execute(
                """SELECT id,state,payload FROM jobs WHERE project_id=? AND kind='backfill'
                AND json_extract(payload,'$.stage')=? AND (json_extract(payload,'$.edition_id') IS NULL
                    OR json_extract(payload,'$.edition_id')=?) ORDER BY rowid DESC LIMIT 1""",
                (project_id, stage, edition_id),
            ).fetchone()
            if row is None:
                continue
            payload = json.loads(row['payload'])
            if row['state'] == 'completed':
                self._queue(
                    db,
                    project_id,
                    {'stage': stage, 'edition_id': edition_id, 'after': None, 'checked': 0, 'started': 0},
                )
            elif row['state'] in UNFINISHED and payload['after'] and payload['after'][0] >= edition_id:
                payload['after'] = [edition_id, 0]
                db.execute(
                    'UPDATE jobs SET payload=?,updated_at=? WHERE id=?',
                    (json_bytes(payload).decode(), now(), row['id']),
                )

    def _stop(self, db, project_id, stage, reason):
        # Switching on again checks every passage again: what was switched off meanwhile was not taken up.
        marks = ','.join('?' * len(UNFINISHED))
        for row in db.execute(
            f"""SELECT id FROM jobs WHERE project_id=? AND kind='backfill'
                AND json_extract(payload,'$.stage')=? AND state IN ({marks})""",
            (project_id, stage, *UNFINISHED),
        ).fetchall():
            db.execute(
                "UPDATE jobs SET state='cancelled',error=NULL,updated_at=? WHERE id=?", (now(), row['id'])
            )
            self.w.audit(db, row['id'], 'backfill.stopped', {'reason': reason})

    def start(self, *job_ids):
        """
        After the change commits: take up a first chunk while the person waits. Small projects finish here.
        """
        began = time.monotonic()
        for job_id in job_ids:
            if time.monotonic() - began >= self.CHUNK_SECONDS:
                break  # A change across many projects leaves the rest to the worker.
            # The worker continues from the retained cursor and records an error that persists on the job.
            # Another writer holding the lock leaves the chunk to the worker rather than holding up the saved
            # change.
            with suppress(KanavaError, sqlite3.Error):
                self.advance(job_id, busy_ms=self.START_WAIT_MS)

    def run_next(self):
        """Take one chunk of the next waiting scan. False when none is waiting."""
        with self.r.connection() as db:
            priority_project, _ = self.s.projects.processing_priority(db)
            row = db.execute(
                "SELECT id,kind FROM jobs WHERE state IN ('queued','running') AND kind IN ('backfill',"
                "'review_inventory')\n"
                "                ORDER BY CASE WHEN project_id=? THEN 0 ELSE 1 END,updated_at,id LIMIT 1",
                (priority_project,),
            ).fetchone()
        if row is None:
            return False
        try:
            self.advance(row['id'], worker=True)
        except Exception as exc:
            if _transient(exc):
                return True  # The lock clears; the next turn continues from the same cursor.
            code = exc.code if isinstance(exc, KanavaError) else 'INTERNAL_ERROR'
            message = str(exc) if isinstance(exc, KanavaError) else f'{type(exc).__name__}: {exc}'
            state = 'failed'
            with self.r.transaction() as db:
                changed = db.execute(
                    (
                        "UPDATE jobs SET state=?,error=?,updated_at=? WHERE id=? AND state IN ('queued',"
                        "'running')"
                    ),
                    (
                        state,
                        json_bytes(Diagnostic(code=code, path=row['kind'], message=message)).decode(),
                        now(),
                        row['id'],
                    ),
                )
                if changed.rowcount:
                    self.w.audit(db, row['id'], row['kind'] + '.' + state, {'code': code, 'message': message})
        return True

    def work(self):
        """The worker's backfill thread, apart from model work so neither waits for the other."""
        while not self.p.stopping.is_set():
            try:
                busy = self.run_next()
            except Exception as exc:
                self.p.worker_error = f'{type(exc).__name__}: {exc}'
                busy = False
            self.p.stopping.wait(self.PAUSE if busy else 0.5)

    def advance(self, job_id, *, worker=False, busy_ms=30000):
        """Advance a bounded scan in its own transaction. True while work remains."""
        with self.r.transaction(busy_ms) as db:
            row = db.execute(
                (
                    "SELECT id,kind,project_id,state,payload FROM jobs WHERE id=? AND kind IN ('backfill',"
                    "'review_inventory')"
                ),
                (job_id,),
            ).fetchone()
            if row is None or row['state'] not in {'queued', 'running'}:
                return False
            if row['kind'] == 'review_inventory':
                return self.s.external_reviews.advance_inventory(
                    db, row, self.CHUNK_HEADS, self.CHUNK_SECONDS
                )
            payload = json.loads(row['payload'])
            stage = payload['stage']
            project, _ = self.r.entity(db, row['project_id'], Project, 'project')
            if not (
                self.p.review_enabled(db, project.project_id)
                if stage == POLICY
                else self.s.projects.pipeline_settings(db, project)[stage]
            ):
                self._stop(db, project.project_id, stage, 'switched_off')
                return False
            # A policy check follows on from its save, which reviews archived projects' passages too. A
            # switch's check waits for the project's restore, blocked in the same transaction that saw it
            # archived, so a restore and resume in between cannot leave it blocked behind them.
            if project.archived and stage != POLICY:
                message = 'Restore this project to finish checking its passages.'
                db.execute(
                    "UPDATE jobs SET state='blocked',error=?,updated_at=? WHERE id=?",
                    (
                        json_bytes(
                            Diagnostic(code='PROJECT_ARCHIVED', path='backfill', message=message)
                        ).decode(),
                        now(),
                        job_id,
                    ),
                )
                self.w.audit(db, job_id, 'backfill.blocked', {'code': 'PROJECT_ARCHIVED', 'message': message})
                return False
            if stage == POLICY:
                changes = {entry['edition_id']: entry['changes'] for entry in payload['editions']}

                def heads(db, _project_id, after, limit, _edition_id):
                    return self.p.policy_review_heads(db, sorted(changes), after, limit)

                def take_up(db, _project, head, _cache):
                    policy_ref = _policy_for(
                        changes[head['edition_id']], head['segment_id'], head['source_text']
                    )
                    return policy_ref is not None and self.p.policy_review(db, head['record_id'], policy_ref)
            elif stage == 'auto_fix':
                heads, take_up = self.p.fixes.backfill_heads, self.p.fixes.backfill
            else:
                heads, take_up = self.p.review_backfill_heads, self.p.backfill_review
            began, cache, scanned = time.monotonic(), {}, 0
            rows = heads(
                db, project.project_id, payload['after'], self.CHUNK_HEADS, payload.get('edition_id')
            )
            for head in rows:
                scanned += 1
                if head['segment_id'] is not None:
                    payload['checked'] += 1
                    if stage != 'auto_fix' or head['reviewed']:
                        payload['started'] += take_up(
                            db, project, head if stage == POLICY else head['record_id'], cache
                        )
                payload['after'] = [head['edition_id'], head['segment_id']]
                if time.monotonic() - began >= self.CHUNK_SECONDS:
                    break
            done = scanned == len(rows) and scanned < self.CHUNK_HEADS
            state = 'completed' if done else 'running' if worker else row['state']
            db.execute(
                'UPDATE jobs SET state=?,payload=?,updated_at=? WHERE id=?',
                (state, json_bytes(payload).decode(), now(), job_id),
            )
            if done:
                self.w.audit(
                    db,
                    job_id,
                    'backfill.completed',
                    {'stage': stage, 'checked': payload['checked'], 'started': payload['started']},
                )
            return not done
