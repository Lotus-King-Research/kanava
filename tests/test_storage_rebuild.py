"""storage-rebuild moves a library between storage schemas without changing any content."""

import fcntl
import json
import os
import shutil

import pytest
from conftest import response_for, retain_execution

from kanava import storage, storage_rebuild
from kanava.backups import audit_database
from kanava.errors import KanavaError
from kanava.integrity import json_bytes
from kanava.server_cli import main as server_cli
from kanava.storage import Repository
from kanava.storage_rebuild import PAGE_KEYS, STAGE, rebuild

OTHER = 2 if storage.SCHEMA_VERSION == 1 else 1


@pytest.fixture
def library(work, segmented):
    """A library with an accepted translation: requests, executions, history and settings."""
    w, _, _, translations = work
    request = translations.prepare([e["translation_edition_id"] for e in segmented["editions"]], 1, "request_rebuild")
    response = response_for(request)
    translations.commit(request.request_id, retain_execution(w, request, response), response)
    with w.repo.transaction() as db:
        db.execute("INSERT OR IGNORE INTO metadata VALUES('library_id','library_rebuild')")
    return w.repo.directory, request


def contents(directory):
    repository = Repository(directory)
    with repository.connection() as db:
        refs = [row[0] for row in db.execute("SELECT hash FROM artifacts ORDER BY rowid")]
        tables = {t: db.execute(f'SELECT rowid,* FROM "{t}" ORDER BY rowid').fetchall()
                  for t in ("records", "events", "entities", "revisions", "heads", "settings", "jobs", "operations")}
        return {ref: repository.content(db, ref) for ref in refs}, {t: [tuple(r) for r in rows] for t, rows in tables.items()}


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
    (directory / STAGE / "source.json").write_text(json.dumps({"library_id": "other", "source_schema": 1, "schema": 2}))
    with pytest.raises(KanavaError) as error:
        rebuild(directory, schema=OTHER)
    assert error.value.code == "REBUILD_CONFLICT"


def test_rebuild_shares_what_the_live_writer_shares(tmp_path):
    source = Repository(tmp_path / "library", schema=1)
    big = {"whole_source": {"text": "བོད་" * 300}}
    with source.transaction() as db:
        db.execute("INSERT INTO metadata VALUES('library_id','library_classes')")
        context = source.artifact(db, {**big, "target_segment": 1})
        batch = source.artifact(db, {"shared": big, "items": [{"request_id": "r1"}]})
        unreferenced = source.artifact(db, {**big, "target_segment": 2})
        page = source.artifact(db, {key: big if key == "items" else None for key in PAGE_KEYS})
        receipt = source.artifact(db, {"result": big})
        source.record(db, "request_1", "model_request", {"context_ref": context})
        source.record(db, "request_2", "model_request", {"context_ref": batch})
        small = source.artifact(db, {"n": 1})
        authority = source.record(db, "request_3", "model_request", {"context_ref": small, **big})
        for key, ref in (("page", page), ("other", receipt)):
            db.execute("INSERT INTO operations VALUES(?,?,?,?)", (key, "0" * 64, ref, "2026-12-04T00:00:00Z"))
    assert server_cli(["storage-rebuild", str(source.directory), "--swap"]) == 0
    assert Repository(source.directory).schema == 2
    shared = {ref for ref in (context, batch, unreferenced, page, receipt, authority) if stored(source.directory, ref) == b""}
    assert shared == {context, page}
    with Repository(source.directory).connection() as db:
        assert Repository(source.directory).content(db, context) == json_bytes({**big, "target_segment": 1})


def test_an_interrupted_swap_always_leaves_a_whole_database(library, monkeypatch):
    directory, _ = library
    before = contents(directory)
    rebuild(directory, schema=OTHER)
    replace, rename, rmtree = os.replace, os.rename, shutil.rmtree
    done = directory / f"{STAGE}.done"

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
    assert (directory / STAGE / "source.json").is_file()
    again = rebuild(directory, schema=OTHER, swap=True)
    assert again["unchanged"] and not (directory / STAGE).exists() and not done.exists()
    assert len(list(directory.glob("kanava.sqlite3.schema*-*"))) == 1

    # While the stage's files were being deleted: nothing named as a stage is left behind.
    rebuild(directory, schema=storage.SCHEMA_VERSION)
    monkeypatch.setattr(shutil, "rmtree", interrupted(
        rmtree, lambda path, *_, **options: path == done and not options.get("ignore_errors")))
    with pytest.raises(OSError):
        rebuild(directory, schema=storage.SCHEMA_VERSION, swap=True)
    monkeypatch.undo()
    assert Repository(directory).schema == storage.SCHEMA_VERSION and not (directory / STAGE).exists()
    assert rebuild(directory, schema=storage.SCHEMA_VERSION)["unchanged"] and not done.exists()
    assert rebuild(directory, schema=OTHER)["copied_artifacts"] > 0


def test_a_stopped_rebuild_resumes_and_an_unreadable_stage_is_refused(library):
    directory, _ = library
    stage = directory / STAGE
    stage.mkdir()  # an older run stopped before creating its database
    (stage / "source.json").write_text(json.dumps(
        {"library_id": "library_rebuild", "source_schema": storage.SCHEMA_VERSION, "schema": OTHER}))
    assert rebuild(directory, schema=OTHER)["copied_artifacts"] > 0
    shutil.rmtree(stage)
    partial = directory / f"{STAGE}.partial"  # a run stopped while preparing its stage
    partial.mkdir()
    (partial / "kanava.sqlite3").write_bytes(b"not a database")
    assert rebuild(directory, schema=OTHER)["copied_artifacts"] > 0 and not partial.exists()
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


def test_a_swap_keeps_a_database_retained_under_the_same_name(library, monkeypatch):
    directory, _ = library
    monkeypatch.setattr(storage_rebuild, "_stamp", lambda: "20261204T000000Z")
    retained = directory / f"kanava.sqlite3.schema{storage.SCHEMA_VERSION}-20261204T000000Z"
    retained.write_bytes(b"retained by an earlier swap")
    swapped = rebuild(directory, schema=OTHER, swap=True)
    assert swapped["previous_database"] == f"{retained}-2" and retained.read_bytes() == b"retained by an earlier swap"
