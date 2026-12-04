"""Switch-on backfills: the passages Auto-fix or Auto-review takes up when switched on, found in bounded chunks.

Switching a stage on commits at once with a durable `backfill` job. Checking every current passage of a
project can take minutes, so it runs afterwards, at most CHUNK_HEADS heads (and about CHUNK_SECONDS) per
transaction, and saves by editors and workers never wait long behind it. The job keeps its cursor, so it
resumes after a restart, and each chunk applies the same per-passage rules as before, so redoing one
never queues work twice.
"""
import json
import sqlite3
import time
from contextlib import suppress

from .contracts import Diagnostic, Project
from .errors import KanavaError, fail
from .integrity import json_bytes
from .storage import identity, now

UNFINISHED = ('queued', 'running', 'paused', 'blocked', 'failed')


class Backfills:
    CHUNK_HEADS = 50  # The most heads one transaction checks.
    CHUNK_SECONDS = 0.5  # A chunk also ends once it has held the write lock this long.
    # The worker waits between chunks for longer than SQLite's longest busy-handler sleep (100 ms),
    # so a writer that is waiting always gets the lock before the next chunk does.
    PAUSE = 0.2

    def __init__(self, pipeline):
        self.p, self.s, self.w, self.r = pipeline, pipeline.s, pipeline.w, pipeline.r

    def switched(self, db, project_id, stage, enabled):
        """In the switch's own transaction. Returns the job to start once that transaction commits."""
        self._stop(db, project_id, stage, 'restarted' if enabled else 'switched_off')
        if not enabled:
            return None
        job_id = identity('backfill_job_')
        payload = {'stage': stage, 'after': None, 'checked': 0, 'started': 0}
        db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)', (job_id, project_id, identity('run_'), 'backfill',
                   json_bytes(payload).decode(), 'queued', None, None, now(), now()))
        self.w.audit(db, job_id, 'backfill.queued', {'project_id': project_id, 'stage': stage})
        return job_id

    def _stop(self, db, project_id, stage, reason):
        # Switching on again checks every passage again: what was switched off meanwhile was not taken up.
        marks = ','.join('?' * len(UNFINISHED))
        for row in db.execute(f"""SELECT id FROM jobs WHERE project_id=? AND kind='backfill'
                AND json_extract(payload,'$.stage')=? AND state IN ({marks})""", (project_id, stage, *UNFINISHED)).fetchall():
            db.execute("UPDATE jobs SET state='cancelled',error=NULL,updated_at=? WHERE id=?", (now(), row['id']))
            self.w.audit(db, row['id'], 'backfill.stopped', {'reason': reason})

    def start(self, job_id):
        """After the switch commits: take up the first chunk while the person waits. Small projects finish here."""
        # The worker continues from the retained cursor and records an error that persists on the job.
        with suppress(KanavaError, sqlite3.Error):
            self.advance(job_id)

    def run_next(self):
        """The worker's turn: one chunk of the backfill that waited longest. False when none is waiting."""
        with self.r.connection() as db:
            row = db.execute("""SELECT id FROM jobs WHERE state IN ('queued','running') AND kind='backfill'
                ORDER BY updated_at,id LIMIT 1""").fetchone()
        if row is None:
            return False
        try:
            self.advance(row['id'], worker=True)
        except Exception as exc:
            code = exc.code if isinstance(exc, KanavaError) else 'INTERNAL_ERROR'
            message = str(exc) if isinstance(exc, KanavaError) else f'{type(exc).__name__}: {exc}'
            state = 'blocked' if code == 'PROJECT_ARCHIVED' else 'failed'
            with self.r.transaction() as db:
                changed = db.execute("UPDATE jobs SET state=?,error=?,updated_at=? WHERE id=? AND state IN ('queued','running')",
                    (state, json_bytes(Diagnostic(code=code, path='backfill', message=message)).decode(), now(), row['id']))
                if changed.rowcount:
                    self.w.audit(db, row['id'], 'backfill.' + state, {'code': code, 'message': message})
        return True

    def work(self):
        """The worker's backfill thread, apart from model work so neither waits for the other."""
        while not self.p.stopping.is_set():
            try:
                busy = self.run_next()
            except Exception as exc:
                self.p.worker_error = f'{type(exc).__name__}: {exc}'
                busy = False
            self.p.stopping.wait(self.PAUSE if busy else .5)

    def advance(self, job_id, *, worker=False):
        """Check the next chunk of heads in its own transaction. True while heads remain."""
        with self.r.transaction() as db:
            row = db.execute("SELECT project_id,state,payload FROM jobs WHERE id=? AND kind='backfill'", (job_id,)).fetchone()
            if row is None or row['state'] not in {'queued', 'running'}:
                return False
            payload = json.loads(row['payload'])
            stage = payload['stage']
            project, _ = self.r.entity(db, row['project_id'], Project, 'project')
            if not self.s.projects.pipeline_settings(db, project)[stage]:
                self._stop(db, project.project_id, stage, 'switched_off')
                return False
            if project.archived:
                fail('PROJECT_ARCHIVED', 'Restore this project to finish checking its passages.', 409)
            if stage == 'auto_fix':
                heads, take_up = self.p.fixes.backfill_heads, self.p.fixes.backfill
            else:
                heads, take_up = self.p.review_backfill_heads, self.p.backfill_review
            rows = heads(db, project.project_id, payload['after'] or ('', 0), self.CHUNK_HEADS)
            began, cache, checked = time.monotonic(), {}, 0
            for head in rows:
                payload['started'] += take_up(db, project, head['record_id'], cache)
                payload['after'] = [head['edition_id'], head['segment_id']]
                checked += 1
                if time.monotonic() - began >= self.CHUNK_SECONDS:
                    break
            payload['checked'] += checked
            done = checked == len(rows) and len(rows) < self.CHUNK_HEADS
            state = 'completed' if done else 'running' if worker else row['state']
            db.execute('UPDATE jobs SET state=?,payload=?,updated_at=? WHERE id=?',
                       (state, json_bytes(payload).decode(), now(), job_id))
            if done:
                self.w.audit(db, job_id, 'backfill.completed',
                             {'stage': stage, 'checked': payload['checked'], 'started': payload['started']})
            return not done
