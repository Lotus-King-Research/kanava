"""Durable, cancellable publication batches with an owned renderer subprocess."""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

from .cli import Cli
from .contracts import PublicationDocument, PublicationRender
from .errors import fail
from .storage import identity, now


class PublicationTasks:
    def __init__(self, services):
        self.s, self.r = services, services.workspace.repo
        self.stop_event, self.wake = threading.Event(), threading.Event()
        self.thread = None
        self.process = None
        self.process_task = None
        self.error = None

    def _get(self, db, task_id):
        return self.r.entity(db, task_id, kind='publication_task')

    def get(self, task_id):
        with self.r.connection() as db:
            value, version = self._get(db, task_id)
            return {**value, 'entity_version': version}

    def enqueue(self, project_id, request):
        payload = {'project_id': project_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                # A replay must not make a completed task appear newly queued.
                current, version = self._get(db, prior['task_id'])
                return {**current, 'entity_version': version}
            document = self.r.load(
                db, request.render.document_id, PublicationDocument, 'publication_document'
            )
            if document.project_id != project_id:
                fail('TARGET_MISMATCH', 'The publication document belongs to another project.')
            if not request.render.formats or len(request.render.formats) != len(set(request.render.formats)):
                fail('SCHEMA_INVALID', 'Choose each publication format exactly once.')
            task = {
                'schema_version': 1,
                'task_id': identity('publication_task_'),
                'project_id': project_id,
                'document_id': document.document_id,
                'document_ref': self.r.reference(db, document.document_id),
                'formats': request.render.formats,
                'title': document.title,
                'mode': document.mode,
                'state': 'queued',
                'attempt_id': None,
                'attempts': 0,
                'publication_id': None,
                'result_ref': None,
                'error': None,
                'created_at': now(),
                'updated_at': now(),
            }
            version = self.r.put_entity(db, task['task_id'], 'publication_task', task, 0, project_id)
            result = {**task, 'entity_version': version}
            self.r.finish_operation(db, request.operation_id, payload, result)
        self.wake.set()
        return result

    def list(self, project_id, before=0, limit=30):
        if before < 0 or not 1 <= limit <= 100:
            fail('SCHEMA_INVALID', 'Choose a valid publication-task page.')
        with self.r.connection() as db:
            self.r.entity(db, project_id, kind='project')
            rows = db.execute(
                "SELECT rowid,id FROM entities WHERE project_id=? AND kind='publication_task' "
                'AND (?=0 OR rowid<?) ORDER BY rowid DESC LIMIT ?',
                (project_id, before, before, limit + 1),
            ).fetchall()
            items = []
            for row in rows[:limit]:
                task, version = self._get(db, row['id'])
                removed = bool(
                    task['publication_id'] and self.s.publications.removed(db, task['publication_id'])
                )
                items.append({**task, 'entity_version': version, 'publication_removed': removed})
            return {'items': items, 'next_before': rows[limit - 1]['rowid'] if len(rows) > limit else None}

    def control(self, task_id, request):
        payload = {'task_id': task_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            task, version = self._get(db, task_id)
            if task['state'] == 'completed':
                # The atomic publication won the race. Never relabel it cancelled.
                result = {**task, 'entity_version': version, 'already_completed': True}
            else:
                if version != request.expected_version:
                    fail(
                        'REVISION_CONFLICT', 'The export task changed. Refresh its status before acting.', 409
                    )
                if request.action == 'cancel':
                    if task['state'] not in {'queued', 'running', 'paused'}:
                        fail('TASK_STATE_INVALID', 'This task is no longer active.', 409)
                    task.update(state='cancelled', error=None, attempt_id=None, updated_at=now())
                else:
                    if task['state'] not in {'failed', 'cancelled', 'paused'}:
                        fail(
                            'TASK_STATE_INVALID', 'Only a stopped or failed publication can be retried.', 409
                        )
                    task.update(state='queued', error=None, attempt_id=None, updated_at=now())
                version = self.r.put_entity(
                    db, task_id, 'publication_task', task, version, task['project_id']
                )
                result = {**task, 'entity_version': version}
            self.r.finish_operation(db, request.operation_id, payload, result)
        if request.action == 'cancel' and self.process_task == task_id and self.process is not None:
            Cli.stop(self.process)
        self.wake.set()
        return result

    def guard(self, db, task_id, attempt_id):
        task, _ = self._get(db, task_id)
        if task['state'] != 'running' or task['attempt_id'] != attempt_id:
            fail('PUBLICATION_CANCELLED', 'This renderer attempt is no longer authorized to publish.', 409)
        return task

    def completed(self, db, task_id, attempt_id, snapshot):
        self.guard(db, task_id, attempt_id)
        task, version = self._get(db, task_id)
        task.update(
            state='completed',
            publication_id=snapshot.publication_id,
            result_ref=self.r.reference(db, snapshot.publication_id),
            error=None,
            updated_at=now(),
        )
        self.r.put_entity(db, task_id, 'publication_task', task, version, task['project_id'])

    def render_attempt(self, task_id, attempt_id):
        with self.r.connection() as db:
            task = self.guard(db, task_id, attempt_id)
        return self.s.publications.render(
            task['project_id'],
            PublicationRender(document_id=task['document_id'], formats=task['formats']),
            'render:' + task_id,
            guard=lambda db: self.guard(db, task_id, attempt_id),
            completed=lambda db, snapshot: self.completed(db, task_id, attempt_id, snapshot),
        )

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._loop, name='kanava-publications', daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.wake.set()
        if self.process is not None:
            Cli.stop(self.process)
        if self.thread:
            self.thread.join(timeout=10)

    def _loop(self):
        with (self.r.directory / 'publication-worker.lock').open('a') as handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                self.error = 'Another service owns publication rendering for this library.'
                return
            try:
                # Old attempts lose authority immediately. Their process guardians
                # also stop them after parent death; retries get a new attempt ID.
                with self.r.transaction() as db:
                    for row in db.execute(
                        "SELECT id FROM entities WHERE kind='publication_task' AND json_extract(data,"
                        "'$.state')='running'"
                    ).fetchall():
                        task, version = self._get(db, row['id'])
                        task.update(
                            state='paused',
                            attempt_id=None,
                            error='Export interrupted. Retry from the saved document.',
                            updated_at=now(),
                        )
                        self.r.put_entity(
                            db, task['task_id'], 'publication_task', task, version, task['project_id']
                        )
                while not self.stop_event.is_set():
                    try:
                        if not self.run_next():
                            self.wake.wait(0.5)
                            self.wake.clear()
                    except Exception as exc:
                        self.error = f'{type(exc).__name__}: {exc}'
                        self.stop_event.wait(0.5)
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def renderer_command(self, task_id, attempt_id):
        return [sys.executable, '-m', 'kanava.publication_worker', str(self.r.directory), task_id, attempt_id]

    def run_next(self):
        with self.r.transaction() as db:
            row = db.execute(
                "SELECT id FROM entities WHERE kind='publication_task' AND json_extract(data,"
                "'$.state')='queued' ORDER BY rowid LIMIT 1"
            ).fetchone()
            if not row:
                return False
            task, version = self._get(db, row['id'])
            attempt_id = identity('publication_attempt_')
            task.update(
                state='running',
                attempt_id=attempt_id,
                attempts=task['attempts'] + 1,
                error=None,
                updated_at=now(),
            )
            self.r.put_entity(db, task['task_id'], 'publication_task', task, version, task['project_id'])
        folder = self.r.directory / 'runtime' / task['task_id'] / attempt_id
        command = self.renderer_command(task['task_id'], attempt_id)
        spec = folder / 'command.json'
        reason = None
        try:
            folder.mkdir(parents=True, exist_ok=True)
            spec.write_text(json.dumps({'command': command, 'parent_pid': os.getpid()}))
            with (folder / 'stdout.txt').open('wb') as stdout, (folder / 'stderr.txt').open('wb') as stderr:
                self.process_task = task['task_id']
                self.process = subprocess.Popen(
                    [sys.executable, str(Path(__file__).with_name('cli_host.py')), str(spec)],
                    stdout=stdout,
                    stderr=stderr,
                    start_new_session=True,
                )
                while self.process.poll() is None:
                    if self.stop_event.wait(0.1):
                        Cli.stop(self.process)
                        break
                    with self.r.connection() as db:
                        current, _ = self._get(db, task['task_id'])
                    if current['state'] != 'running' or current['attempt_id'] != attempt_id:
                        Cli.stop(self.process)
                        break
                if self.process.poll() not in {0, None}:
                    reason = (
                        'The renderer stopped without publishing a complete batch. Its logs are retained.'
                    )
        except Exception as exc:
            reason = f'{type(exc).__name__}: {exc}'
        finally:
            if self.process is not None:
                Cli.stop(self.process)
            self.process = self.process_task = None
        with self.r.transaction() as db:
            current, version = self._get(db, task['task_id'])
            if current['state'] == 'running' and current['attempt_id'] == attempt_id:
                current.update(
                    state='paused' if self.stop_event.is_set() else 'failed',
                    attempt_id=None,
                    error=reason or 'Export completion unconfirmed. Retry from the saved document.',
                    updated_at=now(),
                )
                self.r.put_entity(
                    db, task['task_id'], 'publication_task', current, version, current['project_id']
                )
        return True
