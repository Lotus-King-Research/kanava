"""Bounded history readers; accepted records remain immutable and reachable."""

from __future__ import annotations

import json

from .errors import fail
from .imported_acceptance import imported_revision
from .processing_alerts import latest_alert


class HistoryPages:
    def __init__(self, services):
        self.s, self.r = services, services.workspace.repo

    @staticmethod
    def bounds(before, limit):
        if before < 0 or not 1 <= limit <= 100:
            fail('SCHEMA_INVALID', 'History requires a nonnegative cursor and a page size of 1–100.')

    def jobs(self, project_id, before=0, limit=30, kind=None):
        self.bounds(before, limit)
        if kind not in {None, 'pipeline', 'research', 'alignment', 'review', 'annotation', 'passage_fix'}:
            fail('SCHEMA_INVALID', 'Unknown processing-history kind.')
        with self.r.connection() as db:
            self.r.entity(db, project_id, kind='project')
            where, args = 'project_id=?', [project_id]
            if kind:
                where += ' AND kind=?'
                args.append(kind)
            total = db.execute('SELECT count(*) FROM jobs WHERE ' + where, args).fetchone()[0]
            rows = db.execute(
                'SELECT rowid,id,run_id,kind,state,error,created_at,updated_at FROM jobs WHERE '
                + where
                + ' AND (?=0 OR rowid<?) ORDER BY rowid DESC LIMIT ?',
                [*args, before, before, limit + 1],
            ).fetchall()
            return {
                'items': [dict(row) for row in rows[:limit]],
                'total': total,
                'next_before': rows[limit - 1]['rowid'] if len(rows) > limit else None,
            }

    def failures(self, job_id, after=0, limit=40):
        self.bounds(after, limit)
        with self.r.connection() as db:
            job = db.execute('SELECT run_id FROM jobs WHERE id=?', (job_id,)).fetchone()
            if not job:
                fail('NOT_FOUND', 'Run not found.', 404)
            rows = db.execute(
                """SELECT sequence,artifact_ref,created_at FROM events
                WHERE entity_id=? AND kind IN ('pipeline.step_attempt_failed',
                    'pipeline.review_batch_warning','pipeline.review_format_warning') AND sequence>?
                UNION ALL
                SELECT sequence,artifact_ref,created_at FROM events
                WHERE kind='execution.inference_failed' AND sequence>? AND entity_id IN (
                    SELECT json_extract(data,'$.request_id') FROM entities
                    WHERE kind='run_step' AND project_id=?)
                ORDER BY sequence LIMIT ?""",
                (job_id, after, after, job['run_id'], limit),
            ).fetchall()
            return {
                'items': [{'sequence': row[0], 'at': row[2], **self.r.document(db, row[1])} for row in rows],
                'next_after': rows[-1][0] if rows else after,
            }

    def job(self, job_id, before=0, limit=40, include_steps=True, include_attempts=False):
        self.bounds(before, limit)
        with self.r.connection() as db:
            job = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            if not job:
                fail('NOT_FOUND', 'Run not found.', 404)
            run = None
            if job['run_id'] and db.execute('SELECT 1 FROM entities WHERE id=?', (job['run_id'],)).fetchone():
                run, _ = self.r.entity(db, job['run_id'], kind='pipeline_run')
            rows = (
                db.execute(
                    "SELECT rowid,id FROM entities WHERE project_id=? AND kind='run_step' "
                    'AND (?=0 OR rowid<?) ORDER BY rowid DESC LIMIT ?',
                    (job['run_id'], before, before, limit + 1),
                ).fetchall()
                if include_steps
                else []
            )
            steps = [self.r.entity(db, row['id'], kind='run_step')[0] for row in rows[:limit]]
            if include_attempts:
                for step in steps:
                    attempts = []
                    for (ref,) in db.execute(
                        "SELECT artifact_ref FROM events WHERE entity_id=? "
                        "AND kind IN ('execution.finished','execution.recovered') ORDER BY sequence DESC "
                        "LIMIT 6",
                        (step['request_id'],),
                    ):
                        event = self.r.document(db, ref)
                        attempt_id = event['attempt_id']
                        row = db.execute(
                            "SELECT artifact_ref FROM records WHERE id=? AND kind='execution'", (attempt_id,)
                        ).fetchone()
                        record = self.r.document(db, row[0]) if row else {}
                        diagnostics = event.get('cli_diagnostics', {})
                        attempts.append(
                            {
                                'attempt_id': attempt_id,
                                'status': event['status'],
                                'error_code': (event.get('error') or {}).get('code'),
                                **({'error': event['error']} if event.get('error') else {}),
                                **(
                                    {'provider_diagnostics': event['provider_diagnostics']}
                                    if event.get('provider_diagnostics')
                                    else {}
                                ),
                                **{
                                    key: record[key]
                                    for key in ('transport', 'stdout_ref', 'stderr_ref', 'response_ref')
                                    if key in record
                                },
                                **diagnostics,
                            }
                        )
                    if attempts:
                        step['attempts'] = list(reversed(attempts))
            return {
                'job': dict(job),
                'run': run,
                'steps': steps,
                **self._scope(db, job),
                'alert': latest_alert(self.r, db, job_id),
                'next_before': rows[limit - 1]['rowid'] if len(rows) > limit else None,
                'worker_error': self.s.pipeline.worker_error,
            }

    def _scope(self, db, job):
        (
            """What a run worked on, from its payload: the editions by name and, for a run about one """
            "passage (a review,\n"
            "a fix, an alignment, a note reply), that passage, so each Processing line says which run was "
            "which\n"
            "(coherence review W5)."
        )
        try:
            payload = json.loads(job['payload'] or '{}')
        except (TypeError, ValueError):
            return {'editions': []}
        ids = payload.get('edition_ids') or [
            payload.get(key) for key in ('translation_edition_id', 'edition_id')
        ]
        names = []
        for edition_id in dict.fromkeys(value for value in ids if isinstance(value, str)):
            row = db.execute(
                "SELECT json_extract(data,'$.name') FROM entities WHERE id=? AND kind='translation_edition'",
                (edition_id,),
            ).fetchone()
            if row and row[0]:
                names.append(row[0])
        segment = payload.get('segment_id')
        if segment is None and isinstance(payload.get('pair_revision_id'), str):
            row = db.execute(
                'SELECT segment_id FROM revisions WHERE id=?', (payload['pair_revision_id'],)
            ).fetchone()
            segment = row[0] if row else None
        for key in ('alignment_request_id', 'thread_id'):
            if segment is None and isinstance(payload.get(key), str):
                row = db.execute(
                    "SELECT json_extract(data,'$.segment_id') FROM entities WHERE id=?", (payload[key],)
                ).fetchone()
                segment = row[0] if row else None
        return {
            'editions': names,
            **({'segment_id': segment} if isinstance(segment, int) else {}),
            # A run that accepts imported English is queued under the kind word linking had: its line says
            # which.
            **({'imported': True} if payload.get('imported_acceptance') else {}),
        }

    def revisions(self, edition_id, segment_id, before=0, limit=30):
        self.bounds(before, limit)
        with self.r.connection() as db:
            edition = self.s.workspace.edition(db, edition_id)
            self.s.workspace.segment(db, edition.text_version_id, segment_id)
            rows = db.execute(
                'SELECT id,revision FROM revisions WHERE edition_id=? AND segment_id=? '
                'AND (?=0 OR revision<?) ORDER BY revision DESC LIMIT ?',
                (edition_id, segment_id, before, before, limit + 1),
            ).fetchall()
            items = [self.r.load(db, row['id'], kind='pair_revision') for row in rows[:limit]]
            for item in items:
                if imported := imported_revision(self.r, db, item):
                    item['imported'] = imported
            self.s.editor.attach_ready_history(db, edition_id, segment_id, items)
            return {'items': items, 'next_before': rows[limit - 1]['revision'] if len(rows) > limit else None}
