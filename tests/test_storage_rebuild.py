"""storage-rebuild moves a library between storage schemas without changing any content."""

import errno
import fcntl
import json
import os
import shutil
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import response_for, retain_execution

from kanava import artifact_nodes, storage, storage_rebuild
from kanava.backups import audit_database
from kanava.errors import KanavaError
from kanava.external_reviews import ExternalReviews
from kanava.integrity import json_bytes
from kanava.server_cli import main as server_cli
from kanava.storage import Repository
from kanava.storage_rebuild import STAGE, rebuild

OTHER = 2 if storage.SCHEMA_VERSION == 1 else 1


@pytest.fixture
def library(work, segmented):
    """A library with an accepted translation: requests, executions, history and settings."""
    w, _, _, translations = work
    request = translations.prepare(
        [e["translation_edition_id"] for e in segmented["editions"]], 1, "request_rebuild"
    )
    response = response_for(request)
    translations.commit(request.request_id, retain_execution(w, request, response), response)
    with w.repo.transaction() as db:
        db.execute("INSERT OR IGNORE INTO metadata VALUES('library_id','library_rebuild')")
    return w.repo.directory, request


def contents(directory):
    repository = Repository(directory)
    with repository.connection() as db:
        refs = [row[0] for row in db.execute("SELECT hash FROM artifacts ORDER BY rowid")]
        tables = {
            t: db.execute(f'SELECT rowid,* FROM "{t}" ORDER BY rowid').fetchall()
            for t in ("records", "events", "entities", "revisions", "heads", "settings", "jobs", "operations")
        }
        return {ref: repository.content(db, ref) for ref in refs}, {
            t: [tuple(r) for r in rows] for t, rows in tables.items()
        }


def stored(directory, ref):
    with Repository(directory).connection() as db:
        return bytes(db.execute("SELECT content FROM artifacts WHERE hash=?", (ref,)).fetchone()[0])


def test_rebuild_round_trip_keeps_every_artifact_and_row(library):
    directory, request = library
    before = contents(directory)
    live = rebuild(directory, schema=OTHER)
    assert (directory / STAGE).exists() and "swapped" not in live
    assert Repository(directory).schema == storage.SCHEMA_VERSION
    swapped = rebuild(directory, schema=OTHER, swap=True)
    assert swapped["swapped"] and not (directory / STAGE).exists()
    assert Repository(directory).schema == OTHER
    assert contents(directory) == before
    assert (stored(directory, request.context_snapshot_ref) == b"") is (OTHER == 2)
    audit_database(directory / "kanava.sqlite3")
    back = rebuild(directory, schema=storage.SCHEMA_VERSION, swap=True)
    assert back["swapped"] and Repository(directory).schema == storage.SCHEMA_VERSION
    assert contents(directory) == before
    assert len(list(directory.glob("kanava.sqlite3.schema*-*"))) == 2


def test_swap_refuses_a_library_in_use(library):
    directory, _ = library
    with Repository(directory).connection() as db:
        db.execute("BEGIN")
        db.execute("SELECT count(*) FROM artifacts").fetchone()
        with pytest.raises(KanavaError) as error:
            rebuild(directory, schema=OTHER, swap=True)
        db.execute("COMMIT")
    assert error.value.code == "LIBRARY_IN_USE"
    assert Repository(directory).schema == storage.SCHEMA_VERSION


def test_a_later_run_copies_only_what_was_added(library):
    directory, _ = library
    first = rebuild(directory, schema=OTHER)
    repository = Repository(directory)
    with repository.connection() as db:
        assert first["copied_artifacts"] == db.execute("SELECT count(*) FROM artifacts").fetchone()[0]
    with repository.transaction() as db:
        repository.record(db, "record_added", "test", {"schema_version": 1, "note": "added later"})
    second = rebuild(directory, schema=OTHER)
    assert second["copied_artifacts"] == 1
    assert rebuild(directory, schema=OTHER, swap=True)["swapped"]


def test_another_rebuild_in_progress_is_not_overwritten(library):
    directory, _ = library
    (directory / STAGE).mkdir()
    (directory / STAGE / "source.json").write_text(
        json.dumps({"library_id": "other", "source_schema": 1, "schema": 2})
    )
    with pytest.raises(KanavaError) as error:
        rebuild(directory, schema=OTHER)
    assert error.value.code == "REBUILD_CONFLICT"


@pytest.mark.parametrize("marked", [False, True])
def test_rebuild_keeps_an_unrelated_done_directory(library, marked):
    directory, _ = library
    done = directory / f"{STAGE}.done"
    done.mkdir()
    backup = done / "backup"
    backup.write_bytes(b"keep this backup")
    if marked:
        (done / "source.json").write_text(
            json.dumps(
                {"library_id": "another_library", "source_schema": storage.SCHEMA_VERSION, "schema": OTHER}
            )
        )

    assert rebuild(directory, schema=storage.SCHEMA_VERSION)["unchanged"]
    assert backup.read_bytes() == b"keep this backup"
    assert rebuild(directory, schema=OTHER, swap=True)["swapped"]
    assert backup.read_bytes() == b"keep this backup"


def test_rebuild_shares_what_the_live_writer_shares(tmp_path):
    source = Repository(tmp_path / "library", schema=1)
    big = {"whole_source": {"text": "བོད་" * 300}}
    with source.transaction() as db:
        db.execute("INSERT INTO metadata VALUES('library_id','library_classes')")
        context = source.artifact(db, {**big, "target_segment": 1})
        batch = source.artifact(db, {"shared": big, "items": [{"request_id": "r1"}]})
        unreferenced = source.artifact(db, {**big, "target_segment": 2})
        # A review page receipt exactly as the live writer makes it, so the classifier follows its real shape.
        reviews = object.__new__(ExternalReviews)
        reviews._parts = lambda db, context, stage: [big]
        page = source.artifact(
            db, reviews._page(db, {"context_id": "context_1", "context_ref": "0" * 64}, "source", 0, 1)
        )
        receipt = source.artifact(db, {"result": big})
        source.record(db, "request_1", "model_request", {"context_ref": context})
        source.record(db, "request_2", "model_request", {"context_ref": batch})
        # An unfinished attempt names its prompt only in its execution.started event.
        prompt = source.artifact(db, {**big, "prompt": "an unfinished attempt"})
        source.event(db, "request_4", "execution.started", {"attempt_id": "attempt_1", "prompt_ref": prompt})
        small = source.artifact(db, {"n": 1})
        authority = source.record(db, "request_3", "model_request", {"context_ref": small, **big})
        for key, ref in (("page", page), ("other", receipt)):
            db.execute("INSERT INTO operations VALUES(?,?,?,?)", (key, "0" * 64, ref, "2026-12-04T00:00:00Z"))
    assert server_cli(["storage-rebuild", str(source.directory), "--swap"]) == 0
    assert Repository(source.directory).schema == 2
    shared = {
        ref
        for ref in (context, batch, unreferenced, page, receipt, authority, prompt)
        if stored(source.directory, ref) == b""
    }
    assert shared == {context, page, prompt}
    with Repository(source.directory).connection() as db:
        assert Repository(source.directory).content(db, context) == json_bytes({**big, "target_segment": 1})


def test_an_interrupted_swap_always_leaves_a_whole_database(library, monkeypatch):
    directory, _ = library
    before = contents(directory)
    rebuild(directory, schema=OTHER)
    replace, rename, rmtree = os.replace, os.rename, shutil.rmtree
    stage = directory / STAGE

    def interrupted(real, at):
        def call(*args, **kwargs):
            if at(*args, **kwargs):
                raise OSError("interrupted")
            return real(*args, **kwargs)

        return call

    # Before the rebuilt database moves in: the original is still in place.
    monkeypatch.setattr(os, "replace", interrupted(replace, lambda _, to: to == directory / "kanava.sqlite3"))
    with pytest.raises(OSError):
        rebuild(directory, schema=OTHER, swap=True)
    monkeypatch.undo()
    assert Repository(directory).schema == storage.SCHEMA_VERSION and contents(directory) == before

    # After it moved in, before its stage was taken away.
    monkeypatch.setattr(os, "rename", interrupted(rename, lambda source, *_: source == directory / STAGE))
    with pytest.raises(OSError):
        rebuild(directory, schema=OTHER, swap=True)
    monkeypatch.undo()
    assert Repository(directory).schema == OTHER and contents(directory) == before
    assert (stage / "source.json").is_file()
    again = rebuild(directory, schema=OTHER, swap=True)
    assert again["unchanged"] and not stage.exists()
    assert len(list(directory.glob("kanava.sqlite3.schema*-*"))) == 1

    # While the stage's files were being deleted: nothing named as a stage is left behind.
    rebuild(directory, schema=storage.SCHEMA_VERSION)
    leftovers = stage / "leftovers"
    leftovers.mkdir()
    (leftovers / "removed").touch()
    (leftovers / "remaining").touch()

    def remove_partway(path, *args, **kwargs):
        if path.name == leftovers.name:
            (path / "removed").unlink(missing_ok=True)
            raise PermissionError("unfinished cleanup")
        return rmtree(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", remove_partway)
    with pytest.raises(PermissionError, match="unfinished cleanup"):
        rebuild(directory, schema=storage.SCHEMA_VERSION, swap=True)
    (done,) = directory.glob(f"{STAGE}.done-*")
    assert not (done / "leftovers" / "removed").exists()
    assert (done / "leftovers" / "remaining").is_file()
    assert (done / "source.json").is_file()
    assert Repository(directory).schema == storage.SCHEMA_VERSION and not stage.exists()
    with pytest.raises(PermissionError, match="unfinished cleanup"):
        rebuild(directory, schema=storage.SCHEMA_VERSION)
    with pytest.raises(PermissionError, match="unfinished cleanup"):
        rebuild(directory, schema=OTHER, swap=True)
    assert Repository(directory).schema == storage.SCHEMA_VERSION and contents(directory) == before
    monkeypatch.undo()
    assert rebuild(directory, schema=storage.SCHEMA_VERSION)["unchanged"] and not done.exists()
    assert rebuild(directory, schema=OTHER, swap=True)["swapped"]
    assert contents(directory) == before


def test_rebuild_clears_a_marked_done_directory_from_an_older_run(library, monkeypatch):
    directory, _ = library
    done = directory / f"{STAGE}.done"
    done.mkdir()
    marker = done / "source.json"
    marker.write_text(
        json.dumps(
            {"library_id": "library_rebuild", "source_schema": OTHER, "schema": storage.SCHEMA_VERSION}
        )
    )
    (done / "kanava.sqlite3-shm").touch()
    read_text = Path.read_text

    def unreadable_marker(path, *args, **kwargs):
        if path == marker:
            raise PermissionError("stage marker unreadable")
        return read_text(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", unreadable_marker)
        with pytest.raises(PermissionError, match="stage marker unreadable"):
            rebuild(directory, schema=storage.SCHEMA_VERSION)
        with pytest.raises(PermissionError, match="stage marker unreadable"):
            rebuild(directory, schema=OTHER, swap=True)
    assert Repository(directory).schema == storage.SCHEMA_VERSION
    assert rebuild(directory, schema=storage.SCHEMA_VERSION)["unchanged"]
    assert not done.exists()


def test_rebuild_reports_directory_scan_failure_before_continuing(library, monkeypatch):
    directory, _ = library
    partial = directory / f"{STAGE}.partial-interrupted"
    partial.mkdir()
    (partial / "source.json").write_text(
        json.dumps(
            {"library_id": "library_rebuild", "source_schema": storage.SCHEMA_VERSION, "schema": OTHER}
        )
    )

    def reject_scan(scan):
        def guarded(path):
            if path in (directory, str(directory)):
                raise PermissionError("cannot scan the library")
            return scan(path)

        return guarded

    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", reject_scan(os.scandir))
        patch.setattr(os, "listdir", reject_scan(os.listdir))
        with pytest.raises(PermissionError, match="cannot scan the library"):
            rebuild(directory, schema=storage.SCHEMA_VERSION)
        with pytest.raises(PermissionError, match="cannot scan the library"):
            rebuild(directory, schema=OTHER, swap=True)
    assert partial.is_dir() and Repository(directory).schema == storage.SCHEMA_VERSION
    assert rebuild(directory, schema=storage.SCHEMA_VERSION)["unchanged"] and not partial.exists()


def test_cleanup_interrupted_after_marker_removal_allows_the_next_swap(library, monkeypatch):
    directory, _ = library
    rmdir = Path.rmdir

    def interrupt_rmdir(path):
        if path.parent == directory and path.name.startswith(f"{STAGE}.done-"):
            assert list(path.iterdir()) == []
            raise PermissionError("interrupted after marker removal")
        return rmdir(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rmdir", interrupt_rmdir)
        with pytest.raises(PermissionError, match="interrupted after marker removal"):
            rebuild(directory, schema=OTHER, swap=True)
    (done,) = directory.glob(f"{STAGE}.done-*")
    assert rebuild(directory, schema=OTHER)["unchanged"] and done.is_dir()
    assert rebuild(directory, schema=storage.SCHEMA_VERSION, swap=True)["swapped"]


def test_a_stopped_rebuild_resumes_and_an_unreadable_stage_is_refused(library):
    directory, _ = library
    stage = directory / STAGE
    stage.mkdir()  # an older run stopped before creating its database
    (stage / "source.json").write_text(
        json.dumps(
            {"library_id": "library_rebuild", "source_schema": storage.SCHEMA_VERSION, "schema": OTHER}
        )
    )
    assert rebuild(directory, schema=OTHER)["copied_artifacts"] > 0
    shutil.rmtree(stage)
    partial = directory / f"{STAGE}.partial"
    partial.mkdir()
    backup = partial / "backup"
    backup.write_bytes(b"keep this backup")
    stopped = directory / f"{STAGE}.partial-stopped"
    stopped.mkdir()
    (stopped / "source.json").write_text(
        json.dumps(
            {"library_id": "library_rebuild", "source_schema": storage.SCHEMA_VERSION, "schema": OTHER}
        )
    )
    (stopped / "kanava.sqlite3").touch()
    assert rebuild(directory, schema=OTHER)["copied_artifacts"] > 0 and not stopped.exists()
    assert backup.read_bytes() == b"keep this backup"
    (stage / "source.json").write_text("{")
    with pytest.raises(KanavaError) as error:
        rebuild(directory, schema=OTHER)
    assert error.value.code == "REBUILD_CONFLICT"


def test_content_an_earlier_pass_shared_that_became_a_record_needs_a_new_rebuild(tmp_path):
    source = Repository(tmp_path / "library", schema=1)
    value = {"whole_source": {"text": "བོད་" * 300}, "target_segment": 1}
    with source.transaction() as db:
        db.execute("INSERT INTO metadata VALUES('library_id','library_stale')")
        context = source.artifact(db, value)
        source.record(db, "request_1", "model_request", {"context_ref": context})
    rebuild(source.directory, schema=2)
    with source.transaction() as db:
        assert source.record(db, "record_same", "test", value) == context
    with pytest.raises(KanavaError) as error:
        rebuild(source.directory, schema=2)
    assert error.value.code == "REBUILD_STALE"


def test_one_rebuild_per_library_at_a_time(library):
    directory, _ = library
    held = os.open(directory, os.O_RDONLY)
    try:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(KanavaError) as error:
            rebuild(directory, schema=OTHER)
        assert error.value.code == "REBUILD_BUSY" and not (directory / STAGE).exists()
    finally:
        os.close(held)
    assert rebuild(directory, schema=OTHER)["copied_artifacts"] > 0


def test_a_failed_flock_closes_the_library_descriptor(library, monkeypatch):
    directory, _ = library
    held = []

    def fail_flock(fd, _):
        held.append(fd)
        raise OSError("flock failed")

    monkeypatch.setattr(fcntl, "flock", fail_flock)
    with pytest.raises(OSError, match="flock failed"):
        rebuild(directory, schema=OTHER)
    (fd,) = held
    try:
        os.fstat(fd)
    except OSError as error:
        assert error.errno == errno.EBADF
    else:
        os.close(fd)
        pytest.fail("the library directory descriptor is still open")


def test_a_swap_keeps_a_database_retained_under_the_same_name(library, monkeypatch):
    directory, _ = library
    monkeypatch.setattr(storage_rebuild, "_stamp", lambda: "20261204T000000Z")
    retained = directory / f"kanava.sqlite3.schema{storage.SCHEMA_VERSION}-20261204T000000Z"
    retained.write_bytes(b"retained by an earlier swap")
    swapped = rebuild(directory, schema=OTHER, swap=True)
    assert (
        swapped["previous_database"] == f"{retained}-2"
        and retained.read_bytes() == b"retained by an earlier swap"
    )


# Review follow-up for #233 (#234).
def test_a_lock_taken_after_the_checks_is_a_library_in_use(library, monkeypatch):
    directory, _ = library
    opened = []

    class Swapping:
        """The swap's own connection, which another connection beats to the exclusive lock."""

        def __init__(self, connection):
            self.connection = connection

        def execute(self, sql, *args):
            if sql == "BEGIN EXCLUSIVE":  # another connection takes the library first
                other = sqlite3.connect(directory / "kanava.sqlite3", isolation_level=None)
                other.execute("BEGIN IMMEDIATE")
                try:
                    return self.connection.execute(sql, *args)
                finally:
                    other.rollback()
                    other.close()
            return self.connection.execute(sql, *args)

        def __getattr__(self, name):
            return getattr(self.connection, name)

    def connect(*args, **kwargs):
        opened.append(sqlite3.connect(*args, **kwargs))
        return Swapping(opened[-1]) if len(opened) == 1 else opened[-1]

    monkeypatch.setattr(
        storage_rebuild,
        "sqlite3",
        SimpleNamespace(connect=connect, OperationalError=sqlite3.OperationalError),
    )
    with pytest.raises(KanavaError) as error:
        rebuild(directory, schema=OTHER, swap=True)
    assert error.value.code == "LIBRARY_IN_USE"
    assert Repository(directory).schema == storage.SCHEMA_VERSION


def test_a_damaged_shared_node_fails_the_rebuild_as_an_integrity_error(tmp_path):
    source = Repository(tmp_path / "library", schema=2)
    with source.transaction() as db:
        db.execute("INSERT INTO metadata VALUES('library_id','library_damaged')")
        ref = source.artifact(db, {"whole_source": {"text": "བོད་" * 300}, "n": 1}, share=True)
    db = sqlite3.connect(source.path, isolation_level=None)
    db.execute("DROP TRIGGER immutable_artifact_nodes_UPDATE")
    db.execute("UPDATE artifact_nodes SET size=size+1 WHERE hash=?", (ref,))
    db.close()
    with artifact_nodes._cache.lock:
        artifact_nodes._cache.items.clear()
        artifact_nodes._cache.used = 0
    with pytest.raises(KanavaError) as error:
        rebuild(source.directory, schema=1)
    assert error.value.code == "BACKUP_INTEGRITY"


def test_deeply_nested_json_stays_whole_through_a_rebuild(tmp_path):
    source = Repository(tmp_path / "library", schema=1)
    nested = b"[" * 100_000 + b"]" * 100_000  # deeper than Python's JSON parser goes
    with source.transaction() as db:
        db.execute("INSERT INTO metadata VALUES('library_id','library_nested')")
        ref = source.artifact(db, nested, "application/json")
        source.record(db, "request_nested", "model_request", {"context_ref": ref})
    assert rebuild(source.directory, schema=2, swap=True)["swapped"]
    assert stored(source.directory, ref) == nested


def test_only_node_backed_artifacts_count_as_shared(tmp_path):
    source = Repository(tmp_path / "library", schema=1)
    with source.transaction() as db:
        db.execute("INSERT INTO metadata VALUES('library_id','library_empty')")
        empty = source.artifact(db, b"")
    there = rebuild(source.directory, schema=2, swap=True)
    assert there["shared"] == 0 and stored(source.directory, empty) == b""
    assert rebuild(source.directory, schema=1, swap=True)["shared"] == 0


# Review follow-up for #249 (#250).
def test_a_resumed_rebuild_shares_what_an_earlier_pass_staged_whole(tmp_path):
    (
        """An earlier pass copies an artifact whole when nothing names it for sharing yet (or when an """
        "older build did not\n"
        "know the name); the finished rebuild still shares it as the live writer does."
    )
    source = Repository(tmp_path / "library", schema=1)
    big = {"whole_source": {"text": "བོད་" * 300}}
    with source.transaction() as db:
        db.execute("INSERT INTO metadata VALUES('library_id','library_resumed')")
        prompt = source.artifact(db, {**big, "prompt": "an attempt named after the first pass"})
    stage = source.directory / STAGE
    rebuild(source.directory, schema=2)
    assert stored(stage, prompt) != b""
    with source.transaction() as db:
        source.event(db, "request_1", "execution.started", {"attempt_id": "attempt_1", "prompt_ref": prompt})
    rebuild(source.directory, schema=2)
    assert stored(stage, prompt) == b""
    assert rebuild(source.directory, schema=2, swap=True)["swapped"]
    assert stored(source.directory, prompt) == b""
    with Repository(source.directory).connection() as db:
        assert Repository(source.directory).content(db, prompt) == json_bytes(
            {**big, "prompt": "an attempt named after the first pass"}
        )
    audit_database(source.directory / "kanava.sqlite3")


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes to a read-only file")
def test_a_database_error_while_taking_the_library_is_not_reported_as_in_use(library):
    directory, _ = library
    path = directory / "kanava.sqlite3"
    path.chmod(
        0o444
    )  # SQLite then fails with a disk I/O error, which is no other process holding the library
    try:
        with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
            rebuild(directory, schema=OTHER, swap=True)
    finally:
        for name in directory.glob(
            "kanava.sqlite3*"
        ):  # SQLite gives its -wal and -shm files the database's mode
            name.chmod(0o644)
    assert Repository(directory).schema == storage.SCHEMA_VERSION
