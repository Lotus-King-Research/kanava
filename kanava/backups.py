"""Consistent portable archives, validated restore, and an independent durable worker.

The SQLite online backup is the logical checkpoint. Content-addressed dependencies
cannot change after that checkpoint. Unfinished CLI logs are explicitly partial.
No live database, only copy, or existing destination is ever replaced by restore.
"""

from __future__ import annotations

import ctypes
import errno
import fcntl
import hashlib
import json
import logging
import os
import re
import sqlite3
import stat
import sys
import tempfile
import threading
import zipfile
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime
from functools import lru_cache
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

from pydantic import ValidationError

from . import __version__, artifact_nodes, incremental_backups
from .contracts import (
    BackupFile,
    BackupManifest,
    BackupPreferences,
    BackupTask,
    CharacterProfile,
    Manifest,
    PairRevision,
    PolicyDraft,
    SourceDraft,
    SourceLineage,
    TextVersion,
    TokenSnapshot,
)
from .errors import KanavaError, fail
from .integrity import digest, json_bytes, validate_manifest, validate_tokens
from .storage import SCHEMA_VERSIONS, Repository, identity, now

MAX_ARCHIVE = 64 * 1024**3
MAX_EXPANDED = 256 * 1024**3
MAX_FILES = 100000
HASH = re.compile(r"^[0-9a-f]{64}$")
FONTS = Path(__file__).resolve().parent.parent / "frontend" / "public" / "fonts"
STAGING = ".kanava-backup-"  # prefix of each run's snapshot folder in the backup directory
STAGING_MARK = ".kanava-staging"  # written into each such folder; a sweep removes no folder without it
log = logging.getLogger(__name__)


@contextmanager
def folder_lock(path, operation, *, dir_fd=None):
    """flock a folder, never through a symbolic link; yields its descriptor, or None if busy or unlockable."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
    try:
        try:
            fcntl.flock(fd, operation)
            held = fd
        except OSError:
            held = None
        yield held
    finally:
        os.close(fd)  # releases the lock, as the kernel does for a killed process


@contextmanager
def staging_folder(directory):
    """A run's staging folder, locked until removed, so a sweep can tell it from a killed run's."""
    with ExitStack() as stack:
        # Folders appear only under the directory's shared lock, so no sweep sees one its run has not locked.
        with folder_lock(directory, fcntl.LOCK_SH):
            folder = tempfile.TemporaryDirectory(prefix=STAGING, dir=directory)
            held = stack.enter_context(folder_lock(folder.name, fcntl.LOCK_EX | fcntl.LOCK_NB))
            path = Path(stack.enter_context(folder))  # removed before its lock is released
            # Marked only once locked, so a folder whose lock failed is never swept from under its run (#261).
            if held is not None:
                (path / STAGING_MARK).touch(exist_ok=False)
        yield path


def remove_stale_staging(directory):
    (
        """Remove staging folders, each a full database copy, that runs killed mid-backup left in a """
        "directory.\n"
        "\n"
        "A run marks its folder and holds its lock until the folder is gone; the kernel releases a killed "
        "run's lock.\n"
        "So only an unlocked, marked `.kanava-backup-*` folder directly in this directory, holding nothing "
        "but\n"
        "regular files, is removed, file by file. A live run's folder, a library or any other folder that "
        "merely\n"
        "shares the name is never touched, nor what an older release left unmarked. Where the file system "
        "cannot\n"
        "lock, nothing is removed. Never raises."
    )
    removed = []
    try:
        with folder_lock(
            directory, fcntl.LOCK_EX
        ) as parent:  # no run is between creating and locking a folder
            if parent is None:
                return removed
            with os.scandir(parent) as entries:
                names = [
                    e.name for e in entries if e.name.startswith(STAGING) and e.is_dir(follow_symlinks=False)
                ]
            for name in names:
                path = os.path.join(directory, name)
                try:
                    if remove_staging_folder(parent, name):
                        removed.append(path)
                        log.warning("Removed %s, left behind by a backup that was killed.", path)
                except FileNotFoundError:
                    pass  # its run finished meanwhile
                except OSError as exc:
                    log.warning("Could not remove the backup staging folder %s: %s", path, exc)
    except OSError:
        pass  # e.g. no backup has created the directory yet
    return removed


def remove_staging_folder(parent, name):
    """Remove one folder of the locked directory if no run holds it and it is provably a staging folder."""
    with folder_lock(name, fcntl.LOCK_EX | fcntl.LOCK_NB, dir_fd=parent) as folder:
        if folder is None:
            return False  # a live run's, or the file system cannot tell
        with os.scandir(folder) as it:
            entries = list(it)
        marked = any(e.name == STAGING_MARK for e in entries)
        if not marked or not all(e.is_file(follow_symlinks=False) for e in entries):
            return False  # not provably a staging folder, so never removed
        # The mark goes last, so a folder left partly removed is still recognised next time.
        for entry in sorted(entries, key=lambda e: e.name == STAGING_MARK):
            os.unlink(entry.name, dir_fd=folder)
        os.rmdir(name, dir_fd=parent)
    return True


def fsync_directory(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def hash_file(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def publish_directory(source, destination):
    """Atomic directory rename that fails if any destination already exists."""
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        # macOS sys/stdio.h: RENAME_EXCL = 0x00000004.
        call = libc.renamex_np
        call.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        result = call(os.fsencode(source), os.fsencode(destination), 4)
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        call = libc.renameat2
        call.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        result = call(-100, os.fsencode(source), -100, os.fsencode(destination), 1)
    else:
        fail(
            "RESTORE_UNSUPPORTED",
            "This platform cannot publish a restore atomically without replacing an existing directory.",
        )
    if result:
        code = ctypes.get_errno()
        if code in {errno.EEXIST, errno.ENOTEMPTY}:
            fail(
                "RESTORE_DESTINATION",
                "The destination appeared during validation; nothing was overwritten.",
                409,
            )
        raise OSError(code, os.strerror(code))


def checkpoint(db):
    return db.execute("SELECT coalesce(max(rowid),0) FROM records WHERE kind!='backup_task'").fetchone()[0]


@lru_cache(maxsize=2)
def expected_schema(version=1):
    # Build trusted table/index/trigger definitions for one supported schema version.
    from .memory import Memory

    with tempfile.TemporaryDirectory(prefix="kanava-schema-") as tmp:
        repository = Repository(tmp, schema=version)
        Memory(SimpleNamespace(repo=repository), None, None)
        with repository.connection() as db:
            return {(r[0], r[1]): r[2] for r in db.execute("SELECT type,name,sql FROM sqlite_master")}


def retained_references(value, key=""):
    """Artifact references in native records, including nested and plural references."""
    if isinstance(value, dict):
        for name, child in value.items():
            yield from retained_references(child, key if key.endswith("_refs") else name)
    elif isinstance(value, list):
        for child in value:
            yield from retained_references(child, key)
    elif isinstance(value, str) and HASH.fullmatch(value):
        if key in {"ref", "manifest_hash"} or key.endswith(("_ref", "_refs")):
            yield key, value


def audit_database(path):
    """Hash every artifact; check authority edges and transactional query projections."""
    with closing(sqlite3.connect(f"{Path(path).as_uri()}?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        return audit_snapshot(db)


def audit_snapshot(db):
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        # The schema is read from sqlite_master before any table is queried: `metadata` must be the plain
        # table every supported version has, never a view or anything else an archive could put in its place.
        actual = {(r[0], r[1]): r[2] for r in db.execute("SELECT type,name,sql FROM sqlite_master")}
        if [key for key in actual if key[1] == "metadata"] != [("table", "metadata")] or actual[
            ("table", "metadata")
        ] != expected_schema(SCHEMA_VERSIONS[0])[("table", "metadata")]:
            fail("BACKUP_SCHEMA", "The archive database schema differs from its supported version.")
        version = db.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
        schema_version = version[0] if version else None
        if schema_version not in {str(v) for v in SCHEMA_VERSIONS}:
            fail("BACKUP_SCHEMA", "This archive requires a different Kanava database version.")
        expected = expected_schema(int(schema_version))
        if any(key not in expected or expected[key] != sql for key, sql in actual.items()) or any(
            key not in actual
            for key in expected
            if not key[1].startswith(("memory_", "sqlite_autoindex_memory_"))
        ):
            fail("BACKUP_SCHEMA", "The archive database schema differs from its supported version.")
        if (
            db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            or db.execute("PRAGMA foreign_key_check").fetchall()
        ):
            fail("BACKUP_INTEGRITY", "The archive database failed SQLite integrity or relation checks.")
        hashes = {row[0] for row in db.execute("SELECT hash FROM artifacts")}
        # Shared artifacts are checked node by node from this database, never the process cache.
        nodes = artifact_nodes.Verifier(db) if schema_version != "1" else None
        for row in db.execute("SELECT hash,content FROM artifacts"):
            raw = bytes(row[1])
            if not raw and nodes is not None:
                try:
                    if nodes.artifact(row[0]):
                        continue  # its root node's verified hash is the artifact's
                except artifact_nodes.DamagedNode:
                    fail("BACKUP_INTEGRITY", f"Artifact {row[0]} failed its SHA-256 check.")
            if digest(raw) != row[0]:
                fail("BACKUP_INTEGRITY", f"Artifact {row[0]} failed its SHA-256 check.")
        if nodes is not None:
            try:
                nodes.finish()
            except artifact_nodes.DamagedNode as exc:
                fail("BACKUP_INTEGRITY", f"Shared artifact storage is inconsistent: {exc}.")

        def stored(ref):
            """Verified bytes of an artifact, shared or not; None when it is absent."""
            return artifact_nodes.read_artifact(db, ref) if ref else None

        objects = {}

        def refs(value):
            for key, ref in retained_references(value):
                if ref not in hashes:
                    fail("BACKUP_DEPENDENCY_MISSING", f"Required {key} artifact {ref} is missing.")

        for row in db.execute(
            "SELECT records.id,records.kind,content FROM records JOIN artifacts ON artifact_ref=hash"
        ):
            value = json.loads(row[2])
            # Browser recovery is an opaque working buffer, including stale or incomplete references.
            if row[1] != "account_recovery":
                refs(value)
            if row[1] == "dictionary_resource":
                objects[value["raw_sha256"]] = value["raw_bytes"]
                objects[value["index_sha256"]] = value["index_bytes"]
            if row[1] == "dictionary_task" and value.get("raw_import_sha256"):
                objects.setdefault(value["raw_import_sha256"], None)

        @lru_cache(maxsize=256)
        def record(record_id):
            row = db.execute(
                "SELECT content FROM records JOIN artifacts ON artifact_ref=hash WHERE records.id=?",
                (record_id,),
            ).fetchone()
            if row is None:
                fail("BACKUP_DEPENDENCY_MISSING", f"Required record {record_id} is missing.")
            return json.loads(row[0])

        @lru_cache(maxsize=16)
        def profile(ref):
            raw = stored(ref)
            if raw is None:
                fail("BACKUP_DEPENDENCY_MISSING", "A character profile is missing.")
            return CharacterProfile.model_validate_json(raw)

        for row in db.execute("SELECT id FROM records WHERE kind='text_version'"):
            version = TextVersion.model_validate(record(row[0]))
            artifact = record(version.source_artifact_id)
            raw = stored(artifact["original_bytes_ref"])
            if (
                raw is None
                or raw != version.source_text.encode("utf-8")
                or digest(version.source_text) != version.source_sha256
                or artifact["original_sha256"] != version.source_sha256
            ):
                fail("BACKUP_INTEGRITY", "A source version differs from its retained original bytes.")
        for row in db.execute("SELECT record_id FROM manifests"):
            manifest = Manifest.model_validate(record(row[0]))
            validate_manifest(TextVersion.model_validate(record(manifest.text_version_id)), manifest)
            from .source_content import image_media

            for segment in manifest.segments:
                for asset in segment.source_content.assets if segment.source_content else []:
                    raw = stored(asset.sha256)
                    if raw is None or not image_media(raw):
                        fail(
                            "BACKUP_INTEGRITY",
                            "A source object's retained image is missing, corrupt or active content.",
                        )
        draft_layouts = set()
        for row in db.execute("SELECT id FROM records WHERE kind='source_draft'"):
            draft = SourceDraft.model_validate(record(row[0]))
            version = TextVersion.model_validate(record(draft.base_text_version_id))
            layout = (draft.base_text_version_id, draft.base_manifest_ref)
            if draft.base_manifest_ref and layout not in draft_layouts:
                manifest = Manifest.model_validate_json(stored(draft.base_manifest_ref))
                if manifest.text_version_id != version.text_version_id:
                    fail('BACKUP_INTEGRITY', 'A source draft identifies a different base layout.')
                validate_manifest(version, manifest)
                draft_layouts.add(layout)
            if draft.result_text_version_id:
                child = TextVersion.model_validate(record(draft.result_text_version_id))
                if child.parent_text_version_id != draft.base_text_version_id:
                    fail('BACKUP_INTEGRITY', 'A source checkpoint differs from its draft parent.')
        for row in db.execute("SELECT scope,data FROM settings WHERE key='source_lineage'"):
            ref = json.loads(row['data'])['lineage_ref']
            raw = stored(ref)
            if raw is None:
                fail('BACKUP_DEPENDENCY_MISSING', 'Source correspondence is missing.')
            lineage = SourceLineage.model_validate_json(raw)
            refs(lineage.model_dump())
            child = TextVersion.model_validate(record(lineage.child_text_version_id))
            parent = TextVersion.model_validate(record(lineage.parent_text_version_id))
            if (
                row['scope'] != child.text_version_id
                or child.parent_text_version_id != parent.text_version_id
            ):
                fail('BACKUP_INTEGRITY', 'Source correspondence identifies a different version chain.')
            draft = SourceDraft.model_validate_json(stored(lineage.source_draft_ref))
            if draft.base_text_version_id != parent.text_version_id:
                fail('BACKUP_INTEGRITY', 'Source correspondence differs from its retained draft.')
            if not draft.base_manifest_ref:
                if lineage.entries:
                    fail(
                        'BACKUP_INTEGRITY',
                        (
                            'A source draft with no passage boundaries cannot refer to passages from the '
                            'prior version.'
                        ),
                    )
                continue
            parent_segments = {
                r[0]: r[1]
                for r in db.execute(
                    'SELECT segment_id,source_text FROM segments WHERE text_version_id=?',
                    (parent.text_version_id,),
                )
            }
            child_segments = {
                r[0]: r[1]
                for r in db.execute(
                    'SELECT segment_id,source_text FROM segments WHERE text_version_id=?',
                    (child.text_version_id,),
                )
            }
            seen_parents, seen_children = set(), set()
            for entry in lineage.entries:
                a, b = entry.parent_segment_ids, entry.child_segment_ids
                if (
                    a != sorted(set(a))
                    or b != sorted(set(b))
                    or not set(a) <= parent_segments.keys()
                    or not set(b) <= child_segments.keys()
                    or set(a) & seen_parents
                    or set(b) & seen_children
                ):
                    fail('BACKUP_INTEGRITY', 'The source correspondence repeats or misidentifies a passage.')
                relation = (
                    'removed'
                    if not b
                    else 'split'
                    if len(a) == 1 and len(b) > 1
                    else 'merged'
                    if len(a) > 1 and len(b) == 1
                    else 'split_merged'
                    if len(a) + len(b) > 2
                    else 'unchanged'
                    if parent_segments[a[0]] == child_segments[b[0]]
                    else 'edited'
                )
                if entry.relation != relation:
                    fail('BACKUP_INTEGRITY', 'Source correspondence has an inconsistent relation.')
                seen_parents.update(a)
                seen_children.update(b)
            if seen_parents != parent_segments.keys() or seen_children != child_segments.keys():
                fail('BACKUP_INTEGRITY', 'The source correspondence omits a passage.')
        for row in db.execute("SELECT id FROM records WHERE kind='policy_draft'"):
            draft = PolicyDraft.model_validate(record(row[0]))
            edition_row = db.execute(
                "SELECT data FROM entities WHERE id=? AND kind='translation_edition'",
                (draft.translation_edition_id,),
            ).fetchone()
            if not edition_row or json.loads(edition_row[0])['project_id'] != draft.project_id:
                fail(
                    'BACKUP_INTEGRITY',
                    'A collection draft refers to a different edition or one that is missing.',
                )
            if draft.base_policy_ref:
                base = json.loads(stored(draft.base_policy_ref))
                if (base.get('policy_id'), base.get('revision'), base.get('scope'), base.get('scope_id')) != (
                    draft.policy.policy_id,
                    draft.policy.revision,
                    draft.policy.scope,
                    draft.policy.scope_id,
                ):
                    fail('BACKUP_INTEGRITY', 'A collection draft differs from its retained base revision.')
            elif draft.policy.revision:
                fail('BACKUP_INTEGRITY', 'An existing collection draft requires its retained base.')

        for row in db.execute("SELECT id FROM records WHERE kind='token_snapshot'"):
            snapshot = TokenSnapshot.model_validate(record(row[0]))
            text = "".join(token.text for token in snapshot.tokens)
            if digest(text) != snapshot.text_sha256:
                fail("BACKUP_INTEGRITY", "Token text differs from its retained hash.")
            validate_tokens(text, snapshot.tokens, profile(snapshot.character_profile_ref))
            if snapshot.side == "source":
                segment = db.execute(
                    "SELECT source_text FROM segments WHERE text_version_id=? AND segment_id=?",
                    (snapshot.text_version_id, snapshot.segment_id),
                ).fetchone()
                if segment is None or segment[0] != text:
                    fail("BACKUP_INTEGRITY", "Source tokens differ from the retained passage.")
        for row in db.execute("SELECT id FROM records WHERE kind='pair_revision'"):
            pair = PairRevision.model_validate(record(row[0]))
            source = TokenSnapshot.model_validate(record(pair.source_token_snapshot_id))
            target = TokenSnapshot.model_validate(record(pair.target_token_snapshot_id))
            if (
                (source.text_version_id, source.segment_id, source.side)
                != (pair.text_version_id, pair.segment_id, "source")
                or (target.text_version_id, target.segment_id, target.side)
                != (pair.text_version_id, pair.segment_id, "target")
                or digest(pair.target_text) != target.text_sha256
            ):
                fail("BACKUP_INTEGRITY", "An accepted translation does not match its token snapshots.")
        for table in ["entities", "drafts"]:
            for row in db.execute(
                f"SELECT data,content FROM {table} "
                "JOIN records ON record_id=records.id JOIN artifacts ON artifact_ref=hash"
            ):
                if json.loads(row[0]) != json.loads(row[1]):
                    fail("BACKUP_INTEGRITY", f"{table} projection differs from immutable history.")
        for row in db.execute(
            "SELECT settings.scope,settings.key,settings.data,content FROM settings JOIN records ON "
            "record_id=records.id JOIN artifacts ON artifact_ref=hash"
        ):
            value = json.loads(row[3])
            if (row[0], row[1], json.loads(row[2])) != (value["scope"], value["key"], value["data"]):
                fail("BACKUP_INTEGRITY", "A preference projection differs from immutable history.")
        if db.execute(
            "SELECT 1 FROM heads h JOIN revisions r ON h.record_id=r.id WHERE h.edition_id!=r.edition_id "
            "OR h.segment_id!=r.segment_id OR h.revision!=r.revision"
        ).fetchone():
            fail("BACKUP_INTEGRITY", "An accepted head identifies a different revision.")
        for row in db.execute(
            "SELECT text_version_id,manifests.artifact_ref,content FROM manifests JOIN records ON "
            "record_id=records.id JOIN artifacts ON records.artifact_ref=hash"
        ):
            if digest(bytes(row[2])) != row[1]:
                fail("BACKUP_INTEGRITY", "A manifest projection differs from immutable history.")
            segments = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT data FROM segments WHERE text_version_id=? ORDER BY segment_id", (row[0],)
                )
            ]
            if segments != json.loads(row[2])["segments"]:
                fail("BACKUP_INTEGRITY", "The passage index differs from the immutable manifest.")
        from .completed_packages import audit_completed_packages

        audit_completed_packages(db)
        from .external_review_integrity import audit_external_reviews

        audit_external_reviews(db)
        counts = {
            table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in [
                "artifacts",
                "records",
                "entities",
                "events",
                "drafts",
                "revisions",
                "segments",
                "settings",
                *(["artifact_nodes"] if schema_version != "1" else []),
            ]
        }
        incomplete = []
        for row in db.execute(
            "SELECT content FROM events JOIN artifacts ON artifact_ref=hash WHERE kind='execution.started'"
        ):
            value = json.loads(row[0])
            if not db.execute("SELECT 1 FROM records WHERE id=?", (value["attempt_id"],)).fetchone():
                incomplete.append(value["attempt_id"])
        return {
            "schema_version": int(schema_version),
            "objects": objects,
            "counts": counts,
            "checkpoint": checkpoint(db),
            "incomplete": incomplete,
            "library_id": db.execute("SELECT value FROM metadata WHERE key='library_id'").fetchone()[0],
        }
    except (sqlite3.Error, ValueError, KeyError, TypeError) as exc:
        fail("BACKUP_INTEGRITY", f"The archive database is incomplete or unsupported: {type(exc).__name__}.")


class Backups:
    def __init__(self, workspace):
        self.w, self.r = workspace, workspace.repo
        self.stop_event = threading.Event()
        self.wake = threading.Event()
        self.thread = None
        self.error = None
        with self.r.transaction() as db:
            db.execute("INSERT OR IGNORE INTO metadata VALUES('library_id',?)", (identity("library_"),))
            self.library_id = db.execute("SELECT value FROM metadata WHERE key='library_id'").fetchone()[0]
        self.incoming = self.r.directory / "backup-incoming"
        self.incoming.mkdir(exist_ok=True, mode=0o700)

    def preferences(self, db):
        default = BackupPreferences(
            directory=str(self.r.directory.with_name(self.r.directory.name + "-backups"))
        ).model_dump()
        data, version = self.r.setting(db, "global", "backup", default)
        return BackupPreferences.model_validate(data), version

    def directory(self, value):
        path = Path(value).expanduser()
        if not path.is_absolute():
            fail("BACKUP_DIRECTORY", "Choose an absolute backup directory.")
        path = path.resolve()
        if getattr(self.r, "hosted_root", None) and not path.is_relative_to(self.r.hosted_root):
            fail(
                "BACKUP_DIRECTORY_FORBIDDEN",
                "Hosted backups require a destination in the account directory.",
                403,
            )
        if path == self.r.directory or path.is_relative_to(self.r.directory):
            fail("BACKUP_DIRECTORY", "Backups must be outside the live library directory.")
        return path

    def save_preferences(self, data, expected_version, operation_id=None):
        # A save sent again with its operation, after its answer was lost, is applied once (#120), and gets
        # that answer before its directory is checked again (#221).
        payload = {"data": data, "expected_version": expected_version}
        with self.r.transaction() as db:
            prior = self.r.operation(db, operation_id, payload) if operation_id else None
            if prior is not None:
                return prior
            preferences = BackupPreferences.model_validate(data)
            preferences.directory = str(self.directory(preferences.directory))
            version = self.r.save_setting(db, "global", "backup", preferences.model_dump(), expected_version)
            result = {"data": preferences.model_dump(), "version": version}
            if operation_id:
                self.r.finish_operation(db, operation_id, payload, result)
        self.wake.set()
        return result

    def list(self):
        with self.r.connection() as db:
            return [
                item for item in self.r.entities(db, "backup_task") if item["library_id"] == self.library_id
            ]

    def status(self):
        tasks = self.list()
        with self.r.connection() as db:
            pref, version = self.preferences(db)
        successes = [t for t in tasks if t["action"] == "create" and t["state"] == "completed"]
        for task in successes:
            path = Path(task["archive_path"])
            task["available"] = path.is_file() and not path.is_symlink()
            task["incremental"] = path.name == incremental_backups.STORE
        failures = [t for t in tasks if t["state"] == "failed"]
        git_status = None
        server_root = getattr(self.r, "hosted_server_root", None)
        if server_root:
            path = server_root / "git-backup-status.json"
            if path.is_file():
                status = json.loads(path.read_bytes())
                git_status = {
                    key: status[key] for key in ["state", "completed_at", "commit", "error"] if key in status
                }
            else:
                git_status = {"state": "pending"}
        return {
            "git_backup": git_status,
            "preferences": pref.model_dump(),
            "version": version,
            "tasks": tasks[:100],
            "last_success": next((t for t in successes if t["available"]), None),
            "last_failure": failures[0] if failures else None,
            "worker_error": self.error,
            "library": str(self.r.directory),
            "restore_directory": str(
                self.r.directory.with_name(self.r.directory.name + "-restored-" + identity()[:8])
            ),
        }

    def enqueue(self, operation_id, *, automatic=False, upload_id=None, destination=None):
        action = "restore" if upload_id else "create"
        payload = {
            "action": action,
            "automatic": automatic,
            "upload_id": upload_id,
            "destination": destination,
        }
        with self.r.transaction() as db:
            previous = self.r.operation(db, operation_id, payload)
            if previous is not None:
                return previous
            pref, _ = self.preferences(db)
            directory = str(self.directory(pref.directory))
            archive_path = None
            if upload_id:
                if not re.fullmatch(r"upload_[0-9a-f]{32}", upload_id):
                    fail("BACKUP_UPLOAD_INVALID", "Choose an uploaded Kanava archive.")
                archive = self.incoming / (upload_id + ".kanava")
                if not archive.is_file() or archive.is_symlink():
                    fail("BACKUP_NOT_FOUND", "The uploaded archive is unavailable.", 404)
                archive_path = str(archive)
                target = Path(destination).expanduser()
                if not target.is_absolute():
                    fail("RESTORE_DESTINATION_INVALID", "Choose an absolute path for the new library.")
                target = target.resolve()
                if getattr(self.r, "hosted_root", None) and not target.is_relative_to(self.r.hosted_root):
                    fail(
                        "RESTORE_DESTINATION_FORBIDDEN",
                        "Hosted restores require a destination in the account directory.",
                        403,
                    )
                if target.exists() or target == self.r.directory or target.is_relative_to(self.r.directory):
                    fail(
                        "RESTORE_DESTINATION",
                        "Restore requires a new destination outside the current library.",
                        409,
                    )
                destination = str(target)
            task = BackupTask(
                task_id=identity("backup_"),
                library_id=self.library_id,
                action=action,
                automatic=automatic,
                directory=directory,
                archive_path=archive_path,
                destination=destination,
                created_at=now(),
                updated_at=now(),
            )
            self.r.put_entity(db, task.task_id, "backup_task", task, 0)
            result = task.model_dump()
            self.r.finish_operation(db, operation_id, payload, result)
        self.wake.set()
        return result

    def update(self, task_id, **changes):
        with self.r.transaction() as db:
            task, version = self.r.entity(db, task_id, BackupTask, "backup_task")
            if task.library_id != self.library_id:
                fail("BACKUP_NOT_FOUND", "This task belongs to a different library instance.", 404)
            task = task.model_copy(update={**changes, "updated_at": now()})
            self.r.put_entity(db, task_id, "backup_task", task, version)
            return task

    def retry(self, task_id):
        with self.r.transaction() as db:
            task, version = self.r.entity(db, task_id, BackupTask, "backup_task")
            if task.library_id != self.library_id or task.state != "failed":
                fail("REVISION_CONFLICT", "Only a failed task from this library can be retried.", 409)
            task.state, task.stage, task.error, task.updated_at = "queued", "queued", None, now()
            self.r.put_entity(db, task_id, "backup_task", task, version)
        self.wake.set()
        return task.model_dump()

    @contextmanager
    def ownership(self):
        with (self.r.directory / "backup-worker.lock").open("a") as handle:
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
        self.thread = threading.Thread(target=self._loop, name="kanava-backups", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=10)

    def sweep(self):
        """Remove the copies killed runs left in the configured backup directory; each run sweeps its own."""
        try:
            with self.r.connection() as db:
                directory = self.directory(self.preferences(db)[0].directory)
        except (KanavaError, ValidationError, sqlite3.Error):
            return []  # the worker loop reports a broken preference
        return remove_stale_staging(directory)

    def recover(self):
        for task in self.list():
            if task["state"] == "running":
                # Creation is idempotent by task archive filename. A completed
                # restore is reconciled by its origin marker, never overwritten.
                self.update(task["task_id"], state="queued", stage="recovering")

    def schedule(self):
        tasks = self.list()
        if any(t["state"] in {"queued", "running"} for t in tasks):
            return
        with self.r.connection() as db:
            pref, _ = self.preferences(db)
            current = checkpoint(db)
        if not pref.enabled:
            return
        backups = [t for t in tasks if t["action"] == "create"]
        latest = backups[0] if backups else None
        if (
            latest
            and (
                datetime.fromisoformat(now().replace("Z", "+00:00"))
                - datetime.fromisoformat(latest["updated_at"].replace("Z", "+00:00"))
            ).total_seconds()
            < pref.interval_minutes * 60
        ):
            return
        successful = next((t for t in backups if t["state"] == "completed"), None)
        if successful and current <= successful["content_checkpoint"]:
            return
        self.enqueue(identity("automatic_"), automatic=True)

    def _loop(self):
        with self.ownership() as owned:
            if not owned:
                self.error = "Another Kanava service owns backups for this library."
                return
            self.sweep()
            self.recover()
            while not self.stop_event.is_set():
                try:
                    self.schedule()
                    if not self.run_next():
                        self.wake.wait(2)
                        self.wake.clear()
                except Exception as exc:
                    self.error = f"{type(exc).__name__}: {exc}"
                    self.stop_event.wait(2)

    def check_stop(self):
        if self.stop_event.is_set():
            fail("BACKUP_INTERRUPTED", "Backup paused. It resumes after restart.")

    def run_next(self):
        queued = [t for t in self.list() if t["state"] == "queued"]
        if not queued:
            return False
        task = self.update(queued[-1]["task_id"], state="running", error=None)
        try:
            result = self.create(task) if task.action == "create" else self.restore(task)
            self.update(task.task_id, state="completed", stage="completed", **result)
        except KanavaError as exc:
            self.update(
                task.task_id,
                state="queued" if exc.code == "BACKUP_INTERRUPTED" else "failed",
                error=exc.payload(),
                stage="interrupted" if exc.code == "BACKUP_INTERRUPTED" else "failed",
            )
        except (
            OSError,
            zipfile.BadZipFile,
            sqlite3.Error,
            ValidationError,
            ValueError,
            RuntimeError,
            KeyError,
            TypeError,
        ) as exc:
            self.update(
                task.task_id,
                state="failed",
                stage="failed",
                error={"code": "BACKUP_FAILED", "message": f"{type(exc).__name__}: {exc}"},
            )
        return True

    def file_blocks(self, name, path, expected, block_size, entries):
        sha, size = hashlib.sha256(), 0
        with path.open("rb") as src:
            while chunk := src.read(block_size):
                self.check_stop()
                sha.update(chunk)
                size += len(chunk)
                yield chunk
        if expected and (sha.hexdigest() != expected[0] or expected[1] is not None and size != expected[1]):
            fail("BACKUP_INTEGRITY", f"Required file {name} failed its pinned hash/size check.")
        entries.append(BackupFile(path=name, sha256=sha.hexdigest(), size=size))

    def create(self, task):
        directory = self.directory(task.directory)
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        remove_stale_staging(directory)  # before this run adds another full copy
        destination = directory / (task.task_id + ".kanava")
        if destination.exists():
            # Crash after atomic publication but before the DB completion event.
            with tempfile.TemporaryDirectory(prefix=".kanava-verify-", dir=directory) as tmp:
                manifest = self.extract(destination, Path(tmp))
            if manifest.archive_id != task.task_id or manifest.library_id != self.library_id:
                fail("BACKUP_CONFLICT", "An existing archive has a different identity.")
            return {
                "archive_path": str(destination),
                "archive_id": task.task_id,
                "archive_sha256": hash_file(destination),
                "archive_bytes": destination.stat().st_size,
                "content_checkpoint": manifest.content_checkpoint,
            }
        store = directory / incremental_backups.STORE
        if task.automatic and (saved := incremental_backups.existing(store, task, self.check_stop)):
            return saved
        with staging_folder(directory) as stage:
            database = stage / "kanava.sqlite3"
            self.update(task.task_id, stage="snapshot")
            with self.r.connection() as source, sqlite3.connect(database) as target:
                source.backup(target, pages=256, progress=lambda *_: self.check_stop(), sleep=0.05)
                target.execute("PRAGMA journal_mode=DELETE")
            self.update(task.task_id, stage="validating")
            audit = audit_database(database)
            files = [("kanava.sqlite3", database, None)]
            for sha, size in audit["objects"].items():
                files.append(
                    (
                        "resources/objects/" + sha,
                        self.r.directory / "resources" / "objects" / sha,
                        (sha, size),
                    )
                )
            # Restored fonts are authoritative for this library. Preserve them
            # across later backups even when installed application fonts change.
            fonts = self.r.directory / "fonts"
            if not fonts.is_dir():
                fonts = FONTS
            meta = json.loads((fonts / "manifest.json").read_text())
            files.append(("fonts/manifest.json", fonts / "manifest.json", None))
            for item in meta["resources"]:
                if Path(item["file"]).name != item["file"]:
                    fail("BACKUP_INTEGRITY", "A font manifest contains an unsafe filename.")
                files.append(("fonts/" + item["file"], fonts / item["file"], (item["sha256"], None)))
            for attempt in audit["incomplete"]:
                if not re.fullmatch(r"attempt_[0-9a-f]{32}", attempt):
                    fail("BACKUP_INTEGRITY", "Invalid interrupted attempt identity.")
                for name in ["stdout.jsonl", "stderr.txt", "response.json"]:
                    origin = self.r.directory / "runtime" / attempt / name
                    copied = stage / (attempt + "-" + name)
                    try:
                        with origin.open("rb") as src, copied.open("wb") as out:
                            out.write(src.read(64 * 1024**2))
                        files.append(("runtime/" + attempt + "/" + name, copied, None))
                    except FileNotFoundError:
                        pass  # The execution finished after the logical checkpoint.

            def capture(write, block_size):
                entries = []
                for name, path, expected in files:
                    self.check_stop()
                    if not path.is_file() or path.is_symlink():
                        fail(
                            "BACKUP_DEPENDENCY_MISSING",
                            f"Required file {name} is missing or is a symbolic link.",
                        )
                    write(name, self.file_blocks(name, path, expected, block_size, entries))
                return BackupManifest(
                    archive_id=task.task_id,
                    library_id=self.library_id,
                    app_version=__version__,
                    created_at=now(),
                    content_checkpoint=audit["checkpoint"],
                    files=entries,
                    counts=audit["counts"],
                    incomplete_attempts=audit["incomplete"],
                )

            if task.automatic:
                self.update(task.task_id, stage="saving_changes")
                result = incremental_backups.save(store, task, capture, self.check_stop)
                fsync_directory(directory)
                return result

            self.update(task.task_id, stage="writing_archive")
            archive = stage / "archive.kanava"
            with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as z:

                def write(name, chunks):
                    with z.open(name, "w", force_zip64=True) as out:
                        for chunk in chunks:
                            out.write(chunk)

                manifest = capture(write, 1024**2)
                z.writestr("manifest.json", json_bytes(manifest))
            with archive.open("rb") as handle:
                os.fsync(handle.fileno())
            self.check_stop()
            # Link provides no-clobber atomic publication even under a race.
            os.link(archive, destination)
            fsync_directory(directory)
            return {
                "archive_path": str(destination),
                "archive_id": task.task_id,
                "archive_sha256": hash_file(destination),
                "archive_bytes": destination.stat().st_size,
                "content_checkpoint": audit["checkpoint"],
            }

    def extract(self, archive, destination):
        return self.extract_archive(archive, destination, check_stop=self.check_stop)

    @staticmethod
    def extract_archive(archive, destination, *, check_stop=lambda: None):
        """Extract only declared safe files, then verify the full dependency graph."""
        archive = Path(archive)
        if archive.stat().st_size > MAX_ARCHIVE:
            fail("BACKUP_TOO_LARGE", "The archive exceeds the 64 GiB input limit.")
        with zipfile.ZipFile(archive) as z:
            entries = z.infolist()
            names = [i.filename for i in entries]
            if (
                len(names) != len(set(names))
                or len(names) > MAX_FILES
                or sum(i.file_size for i in entries) > MAX_EXPANDED
            ):
                fail(
                    "BACKUP_INTEGRITY",
                    "The archive has duplicate entries or exceeds the expanded archive limit.",
                )
            if "manifest.json" not in names or z.getinfo("manifest.json").file_size > 16 * 1024**2:
                fail("BACKUP_SCHEMA", "The archive has no supported Kanava manifest.")
            try:
                manifest = BackupManifest.model_validate_json(z.read("manifest.json"))
            except ValidationError:
                fail("BACKUP_SCHEMA", "The archive manifest requires a supported Kanava schema.")
            declared = {f.path: f for f in manifest.files}
            if len(declared) != len(manifest.files) or set(names) != set(declared) | {"manifest.json"}:
                fail("BACKUP_INTEGRITY", "The archive file list differs from its manifest.")
            for item in entries:
                name = item.filename
                path = PurePosixPath(name)
                mode = item.external_attr >> 16
                if (
                    path.is_absolute()
                    or ".." in path.parts
                    or "\\" in name
                    or str(path) != name
                    or item.is_dir()
                    or item.flag_bits & 1
                    or stat.S_ISLNK(mode)
                ):
                    fail("BACKUP_INTEGRITY", "The archive contains an unsafe path or unsupported file.")
                allowed = (
                    name in {"manifest.json", "kanava.sqlite3", "fonts/manifest.json"}
                    or re.fullmatch(r"resources/objects/[0-9a-f]{64}", name)
                    or re.fullmatch(r"fonts/[A-Za-z0-9_.-]+\.(ttf|otf|txt)", name)
                    or re.fullmatch(
                        r"runtime/attempt_[0-9a-f]{32}/(stdout.jsonl|stderr.txt|response.json)", name
                    )
                )
                if not allowed:
                    fail("BACKUP_INTEGRITY", f"The archive contains an unsupported dependency path: {name}.")
                if name == "manifest.json":
                    continue
                expected = declared[name]
                if item.file_size != expected.size:
                    fail("BACKUP_INTEGRITY", f"Archive size differs for {name}.")
                output = destination / name
                output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                sha = hashlib.sha256()
                size = 0
                with z.open(item) as src, output.open("xb") as out:
                    while chunk := src.read(1024**2):
                        check_stop()
                        size += len(chunk)
                        if size > expected.size:
                            fail("BACKUP_INTEGRITY", "An expanded file exceeds its declared size.")
                        sha.update(chunk)
                        out.write(chunk)
                    out.flush()
                    os.fsync(out.fileno())
                if size != expected.size or sha.hexdigest() != expected.sha256:
                    fail("BACKUP_INTEGRITY", f"Archive hash differs for {name}.")
        if "kanava.sqlite3" not in declared or "fonts/manifest.json" not in declared:
            fail("BACKUP_DEPENDENCY_MISSING", "The archive requires its database and font manifest.")
        audit = audit_database(destination / "kanava.sqlite3")
        if (
            audit["library_id"] != manifest.library_id
            or audit["counts"] != manifest.counts
            or audit["checkpoint"] != manifest.content_checkpoint
            or audit["incomplete"] != manifest.incomplete_attempts
        ):
            fail("BACKUP_INTEGRITY", "The database checkpoint differs from the archive manifest.")
        for sha, size in audit["objects"].items():
            item = declared.get("resources/objects/" + sha)
            if item is None or item.sha256 != sha or size is not None and item.size != size:
                fail("BACKUP_DEPENDENCY_MISSING", f"The archive is missing dictionary resource {sha}.")
        font_manifest = json.loads((destination / "fonts" / "manifest.json").read_text())
        required_fonts = {f["file"] for f in json.loads((FONTS / "manifest.json").read_text())["resources"]}
        if font_manifest.get("schema_version") != 1 or not required_fonts <= {
            f["file"] for f in font_manifest["resources"]
        }:
            fail(
                "BACKUP_DEPENDENCY_MISSING", "The archive font set does not support this appearance registry."
            )
        for font in font_manifest["resources"]:
            item = declared.get("fonts/" + font["file"])
            if item is None or item.sha256 != font["sha256"]:
                fail("BACKUP_DEPENDENCY_MISSING", "A pinned font or its license is missing.")
        return manifest

    def restore(self, task):
        return self.restore_archive(
            task.archive_path,
            task.destination,
            task.task_id,
            check_stop=self.check_stop,
            start=lambda: self.update(task.task_id, stage="validating_restore"),
        )

    @staticmethod
    def restore_archive(
        archive, destination, task_id, *, backup_directory=None, check_stop=lambda: None, start=lambda: None
    ):
        """Validate and restore one native archive without starting its copied work."""
        destination = Path(destination)
        marker_name = "restore-origin.json"
        if destination.exists():
            marker = destination / marker_name
            if marker.is_file():
                data = json.loads(marker.read_text())
                if data.get("task_id") == task_id and data.get("archive_sha256") == hash_file(archive):
                    audit_database(destination / "kanava.sqlite3")
                    return {
                        "archive_id": data["archive_id"],
                        "archive_sha256": data["archive_sha256"],
                        "destination": str(destination),
                    }
            fail(
                "RESTORE_DESTINATION", "The restore destination already exists; nothing was overwritten.", 409
            )
        destination.parent.mkdir(parents=True, exist_ok=True)
        start()
        with tempfile.TemporaryDirectory(prefix=".kanava-restore-", dir=destination.parent) as tmp:
            stage = Path(tmp) / "library"
            stage.mkdir(mode=0o700)
            manifest = Backups.extract_archive(archive, stage, check_stop=check_stop)
            archive_sha = hash_file(archive)
            # New mutable projections, preserving every original immutable record.
            restored = Repository(stage)
            from .final_edit import FinalEdits
            from .signoff import SignoffPreparation

            with restored.transaction() as db:
                db.execute("UPDATE metadata SET value=? WHERE key='library_id'", (identity("library_"),))
                for row in db.execute(
                    "SELECT id FROM jobs WHERE state IN ('running','queued','blocked')"
                ).fetchall():
                    db.execute("UPDATE jobs SET state='paused',updated_at=? WHERE id=?", (now(), row[0]))
                    restored.event(db, row[0], "restore.paused", {"archive_id": manifest.archive_id})
                for kind in ["pipeline_run", "dictionary_task", "backup_task", "publication_task"]:
                    states = (
                        {"running", "queued", "blocked"} if kind == "pipeline_run" else {"running", "queued"}
                    )
                    for item in restored.entities(db, kind):
                        if item.get("state") not in states:
                            continue
                        record_id = item.get("pipeline_run_id") or item.get("task_id")
                        value, version = restored.entity(db, record_id, kind=kind)
                        value["state"] = (
                            "paused" if kind in {"pipeline_run", "publication_task"} else "cancelled"
                        )
                        if kind == "publication_task":
                            value["attempt_id"] = None
                        value["updated_at"] = now()
                        restored.put_entity(db, record_id, kind, value, version, value.get("project_id"))
                FinalEdits.hold_restored_cycles(restored, db)
                SignoffPreparation.hold_restored_cycles(restored, db)
                archived, version = restored.setting(db, "global", "backup", {})
                archived["directory"] = str(
                    backup_directory or destination.with_name(destination.name + "-backups")
                )
                prefs = BackupPreferences.model_validate(archived)
                restored.save_setting(db, "global", "backup", prefs.model_dump(), version)
                restored.event(
                    db,
                    "library",
                    "library.restored",
                    {
                        "archive_id": manifest.archive_id,
                        "archive_sha256": archive_sha,
                        "source_library_id": manifest.library_id,
                    },
                )
            with restored.connection() as db:
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            marker = {
                "schema_version": 1,
                "task_id": task_id,
                "archive_id": manifest.archive_id,
                "archive_sha256": archive_sha,
                "restored_at": now(),
            }
            (stage / marker_name).write_bytes(json_bytes(marker))
            with (stage / marker_name).open("rb") as handle:
                os.fsync(handle.fileno())
            for folder, _, _ in os.walk(stage, topdown=False):
                fsync_directory(folder)
            check_stop()
            publish_directory(stage, destination)
            fsync_directory(destination.parent)
        return {
            "archive_id": manifest.archive_id,
            "archive_sha256": archive_sha,
            "destination": str(destination),
        }

    @contextmanager
    def download(self, task_id):
        with self.r.connection() as db:
            task, _ = self.r.entity(db, task_id, BackupTask, "backup_task")
        if task.library_id != self.library_id or task.action != "create" or task.state != "completed":
            fail("BACKUP_NOT_FOUND", "A completed backup from this library is required.", 404)
        path = Path(task.archive_path)
        if task.automatic and path.name == incremental_backups.STORE:
            with tempfile.TemporaryDirectory(prefix=".kanava-download-", dir=path.parent) as tmp:
                archive = Path(tmp) / (task_id + ".kanava")
                incremental_backups.export(path, task_id, archive, task=task)
                yield archive
            return
        if path.is_symlink() or not path.is_file() or hash_file(path) != task.archive_sha256:
            fail("BACKUP_INTEGRITY", "This backup is missing or has changed since it was verified.")
        yield path
