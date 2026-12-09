"""Persistent GitHub corpus connections and background synchronization."""

from __future__ import annotations

import fcntl
import json
import sqlite3
import threading
from contextlib import closing
from time import time
from urllib.parse import urlsplit

from .concordance_index import INDEX_NAME, REPOSITORY
from .concordance_repository import sync_index
from .errors import KanavaError, fail
from .integrity import digest
from .storage import SHARED_PROJECT, now

KIND = "concordance_source"
CHECK_INTERVAL = 24 * 60 * 60


def github_repository(url):
    value = url.strip()
    if value.startswith("git@github.com:"):
        slug = value.removeprefix("git@github.com:")
    else:
        try:
            parts = urlsplit(value)
        except ValueError:
            fail("CONCORDANCE_INPUT", "Use the root URL of a GitHub repository.")
        if not (
            (parts.scheme in {"http", "https"} and parts.netloc.lower() == "github.com")
            or (parts.scheme == "ssh" and parts.netloc.lower() == "git@github.com")
        ):
            fail("CONCORDANCE_INPUT", "Use the root URL of a GitHub repository.")
        slug = parts.path.strip("/")
    slug = slug.lower().removesuffix(".git")
    if not REPOSITORY.fullmatch(slug) or any(part in {".", ".."} for part in slug.split("/")):
        fail("CONCORDANCE_INPUT", "Use the root URL of a GitHub repository.")
    return slug


class ConcordanceSources:
    def __init__(self, repository):
        self.repo = repository
        self.root = repository.directory / "connected-corpora"
        self.shared = repository.directory / INDEX_NAME
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.thread = None

    def _shared_repository(self):
        if self.shared.is_file():
            with closing(sqlite3.connect(self.shared.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
                row = db.execute("SELECT data FROM manifest").fetchone()
                return json.loads(row[0]).get("repository") if row else None
        return None

    def connect(self, request):
        repository = github_repository(request.url)
        shared = self._shared_repository()
        source_id = "concordance_source_" + digest(repository)[:32]
        with self.repo.transaction() as db:
            if request.project_id is not None:
                self.repo.entity(db, request.project_id, kind="project")
            if shared and repository == shared.lower():
                return {
                    "repository": shared,
                    "url": "https://github.com/" + shared,
                    "shared": True,
                    "state": "ready",
                }
            value = {
                "source_id": source_id,
                "repository": repository,
                "url": "https://github.com/" + repository,
                "organization": False,
                "projects": [],
                "state": "queued",
                "next_check_at": 0,
            }
            existing = db.execute("SELECT 1 FROM entities WHERE id=?", (source_id,)).fetchone()
            if existing:
                value, version = self.repo.entity(db, source_id, kind=KIND)
            else:
                version = 0
            updated = value | (
                {"organization": True}
                if request.project_id is None
                else {"projects": sorted(set(value["projects"]) | {request.project_id})}
            )
            if updated["state"] == "failed":
                updated.update(state="queued", next_check_at=0)
            if not version or updated != value:
                self.repo.put_entity(db, source_id, KIND, updated, version)
        self.wake.set()
        if project := SHARED_PROJECT.get():
            return {**updated, "projects": [project]}
        return updated

    def list(self, project_id):
        with self.repo.connection() as db:
            if project_id is not None:
                self.repo.entity(db, project_id, kind="project")
            rows = self.repo.entities(db, KIND)
        if project_id is not None:
            rows = [row for row in rows if row["organization"] or project_id in row["projects"]]
        if SHARED_PROJECT.get():
            rows = [
                {**row, "projects": [project_id] if project_id in row["projects"] else []} for row in rows
            ]
        return sorted(rows, key=lambda row: row["repository"])

    def paths(self, project_id):
        paths = [self.shared] if self.shared.is_file() else []
        for row in self.list(project_id):
            if row["organization"] or project_id in row["projects"]:
                path = self.root / row["source_id"] / INDEX_NAME
                if path.is_file():
                    paths.append(path)
        return paths

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._loop, name="kanava-concordance-sync", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=5)

    def _loop(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (self.root / "worker.lock").open("a") as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            while not self.stop_event.is_set():
                try:
                    ran = self.run_next()
                except (KanavaError, sqlite3.Error):
                    ran = False
                if not ran:
                    self.wake.wait(10)
                    self.wake.clear()

    def run_next(self):
        with self.repo.connection() as db:
            rows = self.repo.entities(db, KIND)
        checked_at = time()
        due = [
            row
            for row in rows
            if row["state"] == "syncing"
            or row["next_check_at"] <= checked_at
            or (row["state"] == "ready" and not (self.root / row["source_id"] / INDEX_NAME).is_file())
        ]
        if not due:
            return False
        source = min(due, key=lambda row: (row["next_check_at"], row["source_id"]))
        source_id = source["source_id"]
        with self.repo.transaction() as db:
            source, version = self.repo.entity(db, source_id, kind=KIND)
            source["state"] = "syncing"
            self.repo.put_entity(db, source_id, KIND, source, version)
        try:
            snapshot = self._sync(source)
            update = {
                "state": "ready",
                "error": None,
                "snapshot": {
                    key: snapshot[key]
                    for key in (
                        "source_revision",
                        "corpus_revision",
                        "documents",
                        "update_mode",
                        "documents_indexed",
                        "index_seconds",
                    )
                },
            }
        except KanavaError as exc:
            update = {"state": "failed", "error": exc.payload()}
        except Exception:
            update = {
                "state": "failed",
                "error": {"code": "CONCORDANCE_SYNC", "message": "The corpus update failed."},
            }
        with self.repo.transaction() as db:
            latest, version = self.repo.entity(db, source_id, kind=KIND)
            updated = latest | update | {"checked_at": now(), "next_check_at": int(time()) + CHECK_INTERVAL}
            self.repo.put_entity(db, source_id, KIND, updated, version)
        return True

    def _sync(self, source):
        repository = source["repository"]
        credentials = self.repo.directory / "concordance-credentials"
        key = credentials / repository / "deploy_key"
        options = {"ssh_key": key, "known_hosts": credentials / "known_hosts"} if key.is_file() else {}
        return sync_index(self.root / source["source_id"], repository, **options)
