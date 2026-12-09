"""Dictionary acquisition runs independently of model work and never blocks the editor."""

from __future__ import annotations

import fcntl
import threading
import time
from contextlib import contextmanager

from .contracts import Diagnostic, DictionaryTask
from .errors import KanavaError, fail
from .storage import identity, now


class ResourceWorker:
    def __init__(self, dictionaries):
        self.d = dictionaries
        self.r = dictionaries.r
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.thread = None
        self.error = None

    @contextmanager
    def ownership(self):
        with (self.r.directory / "resources" / "worker.lock").open("a") as handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            try:
                yield True
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._loop, name="kanava-dictionary-resources", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=10)

    def _loop(self):
        with self.ownership() as owned:
            if not owned:
                self.error = "Another Kanava service owns dictionary acquisition for this library."
                return
            with self.r.transaction() as db:
                for item in self.r.entities(db, "dictionary_task"):
                    if item["state"] == "running":
                        task, version = self.r.entity(db, item["task_id"], DictionaryTask, "dictionary_task")
                        task.state = "queued"
                        task.updated_at = now()
                        self.r.put_entity(db, task.task_id, "dictionary_task", task, version)
            while not self.stop_event.is_set():
                try:
                    if not self.run_next():
                        self.wake.wait(0.5)
                        self.wake.clear()
                except Exception as exc:
                    self.error = f"{type(exc).__name__}: {exc}"
                    self.stop_event.wait(1)

    def enqueue(self, action, catalog_id, labels, operation_id, *, raw_import_sha=None, filename=""):
        payload = {
            "action": action,
            "catalog_id": catalog_id,
            "labels": labels,
            "raw_import_sha": raw_import_sha,
            "filename": filename,
        }
        with self.r.transaction() as db:
            previous = self.r.operation(db, operation_id, payload)
            if previous is not None:
                return previous
            catalog = self.d.catalog(db, catalog_id)
            if (
                action not in {"install", "refresh_catalog", "import"}
                or len(labels) != len(set(labels))
                or set(labels) - {e.label for e in catalog.entries}
            ):
                fail("SCHEMA_INVALID", "Choose distinct dictionary sources from this catalog.")
            if (
                action in {"install", "import"}
                and not labels
                or action == "import"
                and (len(labels) != 1 or raw_import_sha is None)
            ):
                fail(
                    "SCHEMA_INVALID",
                    "Dictionary installation needs sources; an import needs one source and a retained file.",
                )
            expected = {label: self.d.binding(db, catalog_id, label)[1] for label in labels}
            if action == "refresh_catalog":
                expected["catalog"] = self.r.setting(db, "global", "dictionary_catalog")[1]
            task = DictionaryTask(
                task_id=identity("resource_task_"),
                action=action,
                catalog_id=catalog_id,
                labels=labels,
                expected_bindings=expected,
                raw_import_sha256=raw_import_sha,
                supplied_filename=filename,
                state="queued",
                stage="queued",
                created_at=now(),
                updated_at=now(),
            )
            self.r.put_entity(db, task.task_id, "dictionary_task", task, 0)
            result = task.model_dump()
            self.r.finish_operation(db, operation_id, payload, result)
        self.wake.set()
        return result

    def control(self, task_id, action):
        with self.r.transaction() as db:
            task, version = self.r.entity(db, task_id, DictionaryTask, "dictionary_task")
            if task.state == "completed":
                fail("REVISION_CONFLICT", "This resource task is already complete.", 409)
            if action == "retry" and task.state == "running":
                fail("REVISION_CONFLICT", "The resource task is still running.", 409)
            if action not in {"cancel", "retry"}:
                fail("SCHEMA_INVALID", "Unknown resource task action.")
            task.state = "cancelled" if action == "cancel" else "queued"
            task.error = None
            task.updated_at = now()
            self.r.put_entity(db, task_id, "dictionary_task", task, version)
        self.wake.set()
        return task.model_dump()

    def cancelled(self, task_id):
        if self.stop_event.is_set():
            return True
        with self.r.connection() as db:
            task, _ = self.r.entity(db, task_id, DictionaryTask, "dictionary_task")
            return task.state != "running"

    def update(self, task_id, **changes):
        with self.r.transaction() as db:
            task, version = self.r.entity(db, task_id, DictionaryTask, "dictionary_task")
            if task.state != "running":
                fail("RESOURCE_CANCELLED", "Resource task was cancelled before the next checkpoint.")
            task = task.model_copy(update={**changes, "updated_at": now()})
            self.r.put_entity(db, task_id, "dictionary_task", task, version)
            return task

    def run_next(self):
        with self.r.transaction() as db:
            row = db.execute(
                "SELECT id FROM entities WHERE kind='dictionary_task' AND json_extract(data,"
                "'$.state')='queued' ORDER BY updated_at,id LIMIT 1"
            ).fetchone()
            if not row:
                return False
            task, version = self.r.entity(db, row[0], DictionaryTask, "dictionary_task")
            task.state = "running"
            task.error = None
            task.updated_at = now()
            self.r.put_entity(db, task.task_id, "dictionary_task", task, version)
        try:
            if task.action == "refresh_catalog":
                self.update(task.task_id, stage="refreshing_catalog")
                catalog = self.d.refresh_catalog(
                    cancel=lambda: self.cancelled(task.task_id),
                    expected_version=task.expected_bindings.get("catalog"),
                )
                self.update(
                    task.task_id,
                    state="completed",
                    stage="catalog_updated",
                    completed={"catalog": catalog.catalog_id},
                )
                return True
            completed, failures = dict(task.completed), {}
            last_progress = 0.0

            def download_progress(count, total):
                nonlocal last_progress
                if time.monotonic() - last_progress >= 0.5:
                    self.update(task.task_id, stage="downloading", download_bytes=count, download_total=total)
                    last_progress = time.monotonic()

            def index_progress(count):
                nonlocal last_progress
                if time.monotonic() - last_progress >= 0.5:
                    self.update(task.task_id, stage="indexing", indexed_entries=count)
                    last_progress = time.monotonic()

            for label in task.labels:
                if self.cancelled(task.task_id):
                    fail("RESOURCE_CANCELLED", "Dictionary task was cancelled.")
                if label in completed:
                    continue
                self.update(
                    task.task_id,
                    current_label=label,
                    stage="preparing",
                    download_bytes=0,
                    download_total=0,
                    indexed_entries=0,
                )
                try:
                    resource = self.d.install(
                        task.catalog_id,
                        label,
                        task.expected_bindings[label],
                        raw_import_sha=task.raw_import_sha256,
                        filename=task.supplied_filename,
                        cancel=lambda: self.cancelled(task.task_id),
                        download_progress=download_progress,
                        index_progress=index_progress,
                    )
                    completed[label] = resource.resource_id
                except KanavaError as exc:
                    if exc.code == "RESOURCE_CANCELLED":
                        raise
                    failures[label] = Diagnostic(code=exc.code, path=label, message=str(exc))
                self.update(task.task_id, completed=completed, failures=failures)
            self.update(
                task.task_id,
                state="failed" if failures else "completed",
                stage="resource_failures" if failures else "available",
                error=Diagnostic(
                    code="RESOURCE_FAILURES",
                    path="sources",
                    message=(
                        f"{len(failures)} dictionaries need attention. Retry preserves installed sources."
                    ),
                )
                if failures
                else None,
            )
        except KanavaError as exc:
            if exc.code != "RESOURCE_CANCELLED":
                self.update(
                    task.task_id,
                    state="failed",
                    error=Diagnostic(code=exc.code, path="resource", message=str(exc)),
                )
        except Exception as exc:
            self.update(
                task.task_id,
                state="failed",
                error=Diagnostic(
                    code="RESOURCE_FAILED", path="resource", message=f"{type(exc).__name__}: {exc}"
                ),
            )
        finally:
            if self.stop_event.is_set():
                with self.r.transaction() as db:
                    value, version = self.r.entity(db, task.task_id, DictionaryTask, "dictionary_task")
                    if value.state == "running":
                        value.state = "queued"
                        value.updated_at = now()
                        self.r.put_entity(db, value.task_id, "dictionary_task", value, version)
        return True

    def list(self):
        with self.r.connection() as db:
            return self.r.entities(db, "dictionary_task")
