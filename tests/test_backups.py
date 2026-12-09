import errno
import json
import sqlite3
import threading
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

import pytest
from conftest import response_for, retain_execution
from fastapi.testclient import TestClient

from kanava import incremental_backups
from kanava.api import Services, create_app
from kanava.backups import (
    STAGING,
    STAGING_MARK,
    Backups,
    audit_database,
    folder_lock,
    hash_file,
    publish_directory,
    remove_stale_staging,
)
from kanava.contracts import BackupTask, DraftSave
from kanava.domain import Workspace
from kanava.editing import Editor
from kanava.errors import KanavaError
from kanava.integrity import digest
from kanava.storage import Repository, identity


def completed(backup, task):
    backup.run_next()
    result = next(t for t in backup.list() if t["task_id"] == task["task_id"])
    assert result["state"] == "completed", result
    return result


def upload(backup, archive):
    uid = identity("upload_")
    (backup.incoming / (uid + ".kanava")).write_bytes(Path(archive).read_bytes())
    return uid


@pytest.fixture
def library(work, segmented):
    w, _, policies, translations = work
    request = translations.prepare(
        [e["translation_edition_id"] for e in segmented["editions"]], 1, "backup-translation"
    )
    response = response_for(request)
    result = translations.commit(request.request_id, retain_execution(w, request, response), response)
    editor = Editor(w, policies, translations)
    eid = result["revisions"][0]["translation_edition_id"]
    editor.save(
        eid,
        1,
        DraftSave(
            client_id="test",
            operation_id="backup-draft",
            expected_sequence=0,
            expected_parent_revision=1,
            text="Unreviewed edited text.",
        ),
    )
    backup = Backups(w)
    return backup, segmented, eid


def test_backup_restore_preserves_entire_history_and_pauses_duplicated_work(library, tmp_path):
    b, project, eid = library
    task = completed(b, b.enqueue("manual1"))
    archive = Path(task["archive_path"])
    assert archive.parent != b.r.directory
    with zipfile.ZipFile(archive) as z:
        manifest = json.loads(z.read("manifest.json"))
        assert "fonts/NotoSerifTibetan.ttf" in z.namelist()
        assert manifest["counts"]["drafts"] == 1 and manifest["counts"]["revisions"] == 2
    target = tmp_path.parent / (tmp_path.name + "-restored")
    restored = completed(b, b.enqueue("restore1", upload_id=upload(b, archive), destination=str(target)))
    assert restored["destination"] == str(target)
    s = Services(target)
    state = s.editor.state(eid, 1)
    assert (
        state["draft"]["text"] == "Unreviewed edited text."
        and state["head"]["target_text"] == "Tibetan text."
    )
    assert s.backups.library_id != b.library_id
    assert s.backups.list() == []
    with b.r.connection() as original, s.workspace.repo.connection() as restored_db:
        for row in original.execute("SELECT id,artifact_ref FROM records WHERE kind!='backup_task'"):
            assert tuple(
                restored_db.execute("SELECT id,artifact_ref FROM records WHERE id=?", (row[0],)).fetchone()
            ) == tuple(row)
        assert {row[0] for row in restored_db.execute("SELECT state FROM jobs")} == {"paused"}
        assert {row[0] for row in original.execute("SELECT state FROM jobs")} == {"queued"}
        assert s.backups.preferences(restored_db)[0].directory == str(
            target.with_name(target.name + "-backups")
        )
    audit_database(target / "kanava.sqlite3")
    # A second backup preserves the restored fonts and immutable history too.
    second = completed(s.backups, s.backups.enqueue("backup-restored"))
    assert second["archive_bytes"] > 0


def test_dictionary_originals_indexes_and_history_are_required_dependencies(tmp_path):
    s = Services(tmp_path / "library")
    d = s.dictionaries
    with d.r.connection() as db:
        catalog = d.catalog(db)
    data = "Tibetan\tDescription\nཆོས་\tDharma.\n".encode()
    temporary = d.files.temporary()
    temporary.write_bytes(data)
    sha, _ = d.files.put(temporary)
    temporary.unlink(missing_ok=True)
    resource = d.install(catalog.catalog_id, "lotus_king", 0, raw_import_sha=sha, filename="local.csv")
    task = completed(s.backups, s.backups.enqueue("dict-backup"))
    target = tmp_path / "restored"
    completed(
        s.backups,
        s.backups.enqueue(
            "dict-restore", upload_id=upload(s.backups, task["archive_path"]), destination=str(target)
        ),
    )
    restored = Services(target)
    assert (
        restored.dictionaries.search("chos", sources=["lotus_king"])["entries"][0]["description"] == "Dharma."
    )
    d.files.get(resource.raw_sha256).unlink()
    failed = s.backups.enqueue("missing-resource")
    s.backups.run_next()
    state = next(t for t in s.backups.list() if t["task_id"] == failed["task_id"])
    assert state["state"] == "failed" and state["error"]["code"] == "BACKUP_DEPENDENCY_MISSING"
    assert not (Path(state["directory"]) / (state["task_id"] + ".kanava")).exists()
    assert Path(task["archive_path"]).is_file()


def rewrite_archive(archive, destination, change):
    with zipfile.ZipFile(archive) as z:
        files = {n: z.read(n) for n in z.namelist()}
    change(files)
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)


@pytest.mark.parametrize(
    "change,code",
    [
        (lambda f: f.__setitem__("fonts/NotoSerifTibetan.ttf", b"damaged"), "BACKUP_INTEGRITY"),
        (lambda f: f.pop("fonts/Lora.ttf"), "BACKUP_INTEGRITY"),
        (lambda f: f.__setitem__("../escaped", b"bad"), "BACKUP_INTEGRITY"),
        (lambda f: f.__setitem__("manifest.json", b'{"schema_version":99}'), "BACKUP_SCHEMA"),
    ],
)
def test_invalid_archives_leave_source_and_destination_untouched(library, tmp_path, change, code):
    b, _, _ = library
    task = completed(b, b.enqueue("original"))
    bad = tmp_path / "bad.kanava"
    rewrite_archive(task["archive_path"], bad, change)
    target = tmp_path.parent / (tmp_path.name + "-invalid")
    restore = b.enqueue("invalid", upload_id=upload(b, bad), destination=str(target))
    b.run_next()
    failed = next(t for t in b.list() if t["task_id"] == restore["task_id"])
    assert failed["state"] == "failed" and failed["error"]["code"] == code
    assert not target.exists()
    assert hash_file(task["archive_path"]) == task["archive_sha256"]


def test_existing_destination_and_atomic_race_cannot_replace_even_empty_directory(library, tmp_path):
    b, _, _ = library
    task = completed(b, b.enqueue("original"))
    target = tmp_path.parent / (tmp_path.name + "-occupied")
    target.mkdir()
    with pytest.raises(KanavaError, match="new destination"):
        b.enqueue("restore-existing", upload_id=upload(b, task["archive_path"]), destination=str(target))
    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / "sentinel").write_text("restored")
    with pytest.raises(KanavaError) as exc:
        publish_directory(stage, target)
    assert exc.value.code == "RESTORE_DESTINATION" and list(target.iterdir()) == []
    assert (stage / "sentinel").read_text() == "restored"


def test_archive_publish_checkpoint_and_restore_publish_checkpoint_reconcile(library, tmp_path):
    b, _, _ = library
    t = b.enqueue("crash-backup")
    task = b.update(t["task_id"], state="running")
    result = b.create(task)
    assert Path(result["archive_path"]).is_file()
    b2 = Backups(b.w)
    b2.recover()
    finished = completed(b2, t)
    assert finished["archive_sha256"] == result["archive_sha256"]
    target = tmp_path.parent / (tmp_path.name + "-crash-restored")
    t = b2.enqueue("crash-restore", upload_id=upload(b2, finished["archive_path"]), destination=str(target))
    task = b2.update(t["task_id"], state="running")
    b2.restore(task)
    assert target.is_dir()
    b3 = Backups(b.w)
    b3.recover()
    completed(b3, t)
    assert len(list(target.glob("kanava.sqlite3"))) == 1


def test_snapshot_is_consistent_while_editing_continues(library, monkeypatch):
    b, _, eid = library
    captured = threading.Event()
    release = threading.Event()
    real = audit_database

    def audit(path):
        captured.set()
        assert release.wait(5)
        return real(path)

    monkeypatch.setattr("kanava.backups.audit_database", audit)
    task = b.enqueue("concurrent")
    thread = threading.Thread(target=b.run_next)
    thread.start()
    assert captured.wait(5)
    with b.r.transaction() as db:
        b.r.save_setting(db, "global", "test-concurrent", {"value": "after checkpoint"}, 0)
    release.set()
    thread.join(10)
    assert not thread.is_alive()
    finished = next(t for t in b.list() if t["task_id"] == task["task_id"])
    assert finished["state"] == "completed"
    with zipfile.ZipFile(finished["archive_path"]) as z:
        z.extract("kanava.sqlite3", b.r.directory / "verify")
    with sqlite3.connect(b.r.directory / "verify" / "kanava.sqlite3") as db:
        assert not db.execute("SELECT 1 FROM settings WHERE key='test-concurrent'").fetchone()
        assert (
            json.loads(db.execute("SELECT data FROM drafts WHERE edition_id=?", (eid,)).fetchone()[0])["text"]
            == "Unreviewed edited text."
        )


def test_corrupt_live_projection_fails_before_atomic_archive_publish(library):
    b, _, _ = library
    with b.r.transaction() as db:
        db.execute("UPDATE drafts SET data='{}'")
    task = b.enqueue("corrupt")
    b.run_next()
    failed = next(t for t in b.list() if t["task_id"] == task["task_id"])
    assert failed["state"] == "failed" and failed["error"]["code"] == "BACKUP_INTEGRITY"
    assert not (Path(task["directory"]) / (task["task_id"] + ".kanava")).exists()


def test_automatic_schedule_ignores_own_history_and_respects_interval(library):
    b, _, _ = library
    b.schedule()
    first = b.list()[0]
    assert first["automatic"]
    completed(b, first)
    b.schedule()
    assert len(b.list()) == 1
    b.update(first["task_id"], updated_at="old")  # update always writes a real timestamp
    with b.r.transaction() as db:
        task, version = b.r.entity(db, first["task_id"], BackupTask, "backup_task")
        task.updated_at = "2000-01-01T00:00:00Z"
        b.r.put_entity(db, task.task_id, "backup_task", task, version)
    b.schedule()
    assert len(b.list()) == 1
    with b.r.transaction() as db:
        b.r.save_setting(db, "global", "new-work", {"value": 1}, 0)
    b.schedule()
    assert len(b.list()) == 2


def test_backup_settings_paths_and_worker_ownership(library):
    b, _, _ = library
    with pytest.raises(KanavaError):
        b.save_preferences({"directory": str(b.r.directory / "backups")}, 0)
    prefs = b.status()
    b.save_preferences({**prefs["preferences"], "enabled": False}, prefs["version"])
    b.schedule()
    assert b.list() == []
    with b.ownership() as first, Backups(b.w).ownership() as second:
        assert first and not second
    with pytest.raises(KanavaError):
        b.save_preferences(prefs["preferences"], 0)


def test_backup_preferences_sent_again_with_their_operation_apply_once(library):
    b, _, _ = library
    prefs = b.status()
    data = {**prefs["preferences"], "interval_minutes": 120}
    first = b.save_preferences(data, prefs["version"], "backup-preferences-once")
    # Its answer was lost: the same request again returns that answer rather than a version conflict (#120).
    assert b.save_preferences(data, prefs["version"], "backup-preferences-once") == first
    assert b.status()["version"] == first["version"]
    with pytest.raises(KanavaError) as reused:
        b.save_preferences({**data, "interval_minutes": 180}, prefs["version"], "backup-preferences-once")
    assert reused.value.code == "IDEMPOTENCY_CONFLICT"
    later = b.save_preferences(
        {**data, "interval_minutes": 180}, first["version"], "backup-preferences-twice"
    )
    assert (later["data"]["interval_minutes"], later["version"]) == (180, first["version"] + 1)
    # Without an operation, a stale version is still refused.
    with pytest.raises(KanavaError):
        b.save_preferences(data, first["version"])


def test_a_backup_preferences_replay_answers_before_checking_the_directory_again(library, tmp_path_factory):
    b, _, _ = library
    prefs = b.status()
    elsewhere = tmp_path_factory.mktemp("outside") / "elsewhere"
    elsewhere.mkdir()
    data = {**prefs["preferences"], "directory": str(elsewhere)}
    first = b.save_preferences(data, prefs["version"], "backup-directory-once")
    # The directory now resolves inside the live library; the committed save's answer is still its answer
    # (#221).
    elsewhere.rmdir()
    elsewhere.symlink_to(b.r.directory, target_is_directory=True)
    assert b.save_preferences(data, prefs["version"], "backup-directory-once") == first


def test_interrupted_backup_keeps_prior_archive_and_retries(library):
    b, _, _ = library
    old = completed(b, b.enqueue("old"))
    task = b.enqueue("interrupted")
    b.stop_event.set()
    b.run_next()
    state = next(t for t in b.list() if t["task_id"] == task["task_id"])
    assert state["state"] == "queued" and state["error"]["code"] == "BACKUP_INTERRUPTED"
    assert hash_file(old["archive_path"]) == old["archive_sha256"]
    b.stop_event.clear()
    completed(b, task)


def test_a_killed_backups_staging_copy_is_removed_but_a_running_backups_is_kept(library, tmp_path_factory):
    b, _, _ = library
    prefs = b.status()
    # No automatic run joins in.
    b.save_preferences({**prefs["preferences"], "enabled": False}, prefs["version"])
    directory = Path(prefs["preferences"]["directory"])
    # Another library backs up into the same folder; its run pauses mid-snapshot, holding its staging folder.
    other = Backups(Workspace(Repository(tmp_path_factory.mktemp("other-library"))))
    shared = other.status()
    other.save_preferences({**shared["preferences"], "directory": str(directory)}, shared["version"])
    running = other.enqueue("running")
    staged, release = threading.Event(), threading.Event()

    def pause():
        if not staged.is_set():
            staged.set()
            assert release.wait(30)

    other.check_stop = pause
    runner = threading.Thread(target=other.run_next)
    runner.start()
    outside = tmp_path_factory.mktemp("outside")
    (outside / "keep.txt").write_text("not a backup")
    killed = directory / ".kanava-backup-killed01"

    def leave_killed_copy():
        # A run killed mid-backup leaves its marked staging folder, with a full database copy, and no lock on
        # it.
        killed.mkdir()
        (killed / STAGING_MARK).touch()
        (killed / "kanava.sqlite3").write_bytes(b"\0" * 4096)

    try:
        assert staged.wait(30)
        [live] = directory.glob(".kanava-backup-*")
        leave_killed_copy()
        # Only real folders with the staging prefix, directly in the backup directory, are the sweep's.
        (directory / ".kanava-backup-link").symlink_to(outside, target_is_directory=True)
        (directory / ".kanava-verify-keep").mkdir()

        # The worker sweeps the configured directory when it starts.
        b.start()
        deadline = time.monotonic() + 10
        while killed.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        b.stop()
        b.stop_event.clear()
        assert not killed.exists() and live.is_dir()

        # Each run sweeps its directory again before it stages another copy.
        leave_killed_copy()
        completed(b, b.enqueue("after-restart"))
        assert not killed.exists() and live.is_dir()
    finally:
        release.set()
        runner.join(30)
    assert next(t for t in other.list() if t["task_id"] == running["task_id"])["state"] == "completed"
    left = sorted(p.name for p in directory.glob(".kanava-*"))
    assert left == [".kanava-backup-link", ".kanava-verify-keep"]
    assert (outside / "keep.txt").read_text() == "not a backup"


def test_where_folders_cannot_be_locked_backups_run_and_nothing_is_swept(library, monkeypatch):
    b, _, _ = library
    directory = Path(b.status()["preferences"]["directory"])
    unproven = directory / ".kanava-backup-unproven"
    unproven.mkdir(parents=True)
    (unproven / STAGING_MARK).touch()

    def unsupported(fd, operation):
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr("kanava.backups.fcntl.flock", unsupported)
    completed(b, b.enqueue("unlockable"))
    assert unproven.is_dir()
    assert [p.name for p in directory.glob(".kanava-backup-*")] == [unproven.name]


def test_a_run_whose_folder_lock_fails_leaves_its_copy_unmarked_so_no_sweep_takes_it(library, monkeypatch):
    b, _, _ = library

    @contextmanager
    def failed():
        yield None

    def flaky(path, operation, *, dir_fd=None):
        # Only the run's own folder lock fails, transiently; the directory's and the sweep's still work
        # (#261).
        if dir_fd is None and Path(path).name.startswith(STAGING):
            return failed()
        return folder_lock(path, operation, dir_fd=dir_fd)

    monkeypatch.setattr("kanava.backups.folder_lock", flaky)
    task = b.enqueue("unlocked")
    staged, release = threading.Event(), threading.Event()

    def pause():
        if not staged.is_set():
            staged.set()
            assert release.wait(30)

    b.check_stop = pause
    runner = threading.Thread(target=b.run_next)
    runner.start()
    try:
        assert staged.wait(30)
        [live] = Path(task["directory"]).glob(".kanava-backup-*")
        assert remove_stale_staging(live.parent) == [] and live.is_dir()
    finally:
        release.set()
        runner.join(30)
    assert next(t for t in b.list() if t["task_id"] == task["task_id"])["state"] == "completed"


def test_the_sweep_never_removes_a_library_or_a_folder_no_run_staged(tmp_path_factory, caplog):
    # A live library whose folder merely has the staging prefix, backed up into its parent (review of #260).
    parent = tmp_path_factory.mktemp("parent")
    library = parent / ".kanava-backup-library"
    b = Backups(Workspace(Repository(library)))
    prefs = b.status()
    b.save_preferences({**prefs["preferences"], "directory": str(parent)}, prefs["version"])
    # Even a stray mark does not make it one: a run's staging folder holds nothing but files.
    (library / STAGING_MARK).touch()
    # An older release left its copies unmarked, so they are not provably staging folders either.
    legacy = parent / ".kanava-backup-x_pd05c8"
    legacy.mkdir()
    (legacy / "kanava.sqlite3").write_bytes(b"left by an older release")
    killed = parent / ".kanava-backup-killed01"
    killed.mkdir()
    (killed / STAGING_MARK).touch()
    (killed / "kanava.sqlite3").write_bytes(b"\0" * 4096)
    assert [Path(p).name for p in b.sweep()] == [killed.name]
    assert "Could not remove" not in caplog.text  # nothing in the library was even attempted
    assert (library / "kanava.sqlite3").is_file() and (library / "backup-incoming").is_dir()
    assert (legacy / "kanava.sqlite3").read_bytes() == b"left by an older release"
    completed(b, b.enqueue("still-backs-up"))
    assert sorted(p.name for p in parent.glob(".kanava-backup-*")) == [library.name, legacy.name]


def test_http_backup_download_upload_restore_and_preferences(tmp_path):
    app = create_app(tmp_path / "library", enable_workers=False)
    s = app.state.services
    target = tmp_path / "new-library"
    with TestClient(app, base_url="http://127.0.0.1:8743") as client:
        headers = {"X-Kanava-Client": "test", "X-Operation-Id": "http-backup"}
        status = client.get("/api/backups").json()
        assert status["last_success"] is None
        archived = {
            **status["preferences"],
            "enabled": False,
            "interval_minutes": 240,
            "directory": str(tmp_path / "custom-backups"),
        }
        preferences = (
            client.put(
                "/api/backups/preferences",
                headers={**headers, "X-Operation-Id": "preferences-before-backup"},
                json={"data": archived, "expected_version": status["version"]},
            )
            .raise_for_status()
            .json()
        )
        task = client.post("/api/backups", headers=headers).json()
        completed(s.backups, task)
        archive = client.get("/api/backups/" + task["task_id"] + "/download")
        assert archive.status_code == 200
        client.put(
            "/api/backups/preferences",
            headers={**headers, "X-Operation-Id": "preferences-after-backup"},
            json={"data": status["preferences"], "expected_version": preferences["version"]},
        ).raise_for_status()
        uploaded = client.post("/api/backups/import", headers=headers, content=archive.content).json()
        restored = client.post(
            "/api/backups/restore",
            headers={**headers, "X-Operation-Id": "http-restore"},
            json={"upload_id": uploaded["upload_id"], "destination": str(target)},
        ).json()
        completed(s.backups, restored)
        assert client.get("/api/backups").json()["tasks"][0]["state"] == "completed"
        assert client.get("/api/backups/" + restored["task_id"] + "/download").status_code == 404
        assert (
            client.put(
                "/api/settings/global/backup", headers=headers, json={"expected_version": 0, "data": {}}
            ).status_code
            == 422
        )
    with TestClient(create_app(target, enable_workers=False), base_url="http://127.0.0.1:8743") as client:
        assert client.get("/api/backups").raise_for_status().json()["preferences"] == {
            **archived,
            "directory": str(tmp_path / "new-library-backups"),
        }


def test_backup_retry_route_requeues_a_failed_task_once(tmp_path, monkeypatch):
    app = create_app(tmp_path / "library", enable_workers=False)
    backups = app.state.services.backups
    task = backups.enqueue("backup-to-retry")
    task_id = task["task_id"]

    def unavailable(_task):
        raise OSError("Temporary backup destination unavailable.")

    with monkeypatch.context() as patch:
        patch.setattr(backups, "create", unavailable)
        assert backups.run_next()
    with TestClient(app, base_url="http://localhost", headers={"X-Kanava-Client": "test"}) as client:
        assert client.get("/api/backups").json()["tasks"][0]["state"] == "failed"
        path = f"/api/backups/{task_id}/retry"
        retried = client.post(path).raise_for_status().json()
        assert (retried["task_id"], retried["state"], retried["error"]) == (task_id, "queued", None)
        refused = client.post(path)
        assert (refused.status_code, refused.json()["code"]) == (409, "REVISION_CONFLICT")
        completed(backups, retried)


def test_declared_missing_font_dependency_is_rejected_even_with_consistent_zip(library, tmp_path):
    b, _, _ = library
    task = completed(b, b.enqueue("font-graph"))

    def remove_dependency(files):
        files.pop("fonts/Lora.ttf")
        manifest = json.loads(files["manifest.json"])
        manifest["files"] = [f for f in manifest["files"] if f["path"] != "fonts/Lora.ttf"]
        files["manifest.json"] = json.dumps(manifest).encode()

    bad = tmp_path / "missing-font.kanava"
    rewrite_archive(task["archive_path"], bad, remove_dependency)
    dest = tmp_path.parent / (tmp_path.name + "-font-restore")
    task = b.enqueue("bad-font-restore", upload_id=upload(b, bad), destination=str(dest))
    b.run_next()
    result = next(t for t in b.list() if t["task_id"] == task["task_id"])
    assert result["error"]["code"] == "BACKUP_DEPENDENCY_MISSING"
    assert not dest.exists()


def test_unexpected_sqlite_trigger_is_rejected_before_restore_mutations(library, tmp_path):
    b, _, _ = library
    task = completed(b, b.enqueue("schema-check"))

    def add_trigger(files):
        database = tmp_path / "tampered.sqlite3"
        database.write_bytes(files["kanava.sqlite3"])
        with sqlite3.connect(database) as db:
            db.execute("CREATE TRIGGER extra_trigger AFTER INSERT ON events BEGIN DELETE FROM heads; END")
        files["kanava.sqlite3"] = database.read_bytes()
        manifest = json.loads(files["manifest.json"])
        for item in manifest["files"]:
            if item["path"] == "kanava.sqlite3":
                item["sha256"] = digest(files["kanava.sqlite3"])
                item["size"] = len(files["kanava.sqlite3"])
        files["manifest.json"] = json.dumps(manifest).encode()

    bad = tmp_path / "unexpected-schema.kanava"
    rewrite_archive(task["archive_path"], bad, add_trigger)
    dest = tmp_path.parent / (tmp_path.name + "-schema-restore")
    task = b.enqueue("bad-schema-restore", upload_id=upload(b, bad), destination=str(dest))
    b.run_next()
    result = next(t for t in b.list() if t["task_id"] == task["task_id"])
    assert result["error"]["code"] == "BACKUP_SCHEMA" and not dest.exists()


def test_partial_cli_logs_restore_without_live_process_metadata(library, tmp_path):
    b, _, _ = library
    from kanava.contracts import ExecutionProfile

    attempt = identity("attempt_")
    with b.r.transaction() as db:
        profile = b.r.artifact(db, ExecutionProfile())
        prompt = b.r.artifact(db, {"source": "whole source"})
        b.r.event(
            db,
            "request-interrupted",
            "execution.started",
            {
                "attempt_id": attempt,
                "profile_ref": profile,
                "prompt_ref": prompt,
                "response_schema_ref": prompt,
                "operation": "translation",
                "started_at": "2026-09-14T00:00:00Z",
            },
        )
    runtime = b.r.directory / "runtime" / attempt
    runtime.mkdir(parents=True)
    (runtime / "stdout.jsonl").write_bytes(b'{"type":"thread.started"}\n')
    (runtime / "stderr.txt").write_text("partial diagnostic")
    (runtime / "process.json").write_text('{"host_pid":1}')
    task = completed(b, b.enqueue("partial-attempt"))
    with zipfile.ZipFile(task["archive_path"]) as z:
        assert "runtime/" + attempt + "/process.json" not in z.namelist()
    dest = tmp_path.parent / (tmp_path.name + "-partial-restore")
    completed(
        b, b.enqueue("partial-restore", upload_id=upload(b, task["archive_path"]), destination=str(dest))
    )
    restored = Services(dest)
    assert restored.pipeline.cli.recover_interrupted()
    with restored.workspace.repo.connection() as db:
        execution = restored.workspace.repo.load(db, attempt, kind="execution")
        assert execution["status"] == "interrupted"
        assert restored.workspace.repo.content(db, execution["stderr_ref"]) == b"partial diagnostic"
        assert {row[0] for row in db.execute("SELECT state FROM jobs")} == {"paused"}


def test_incremental_points_share_blocks_and_restore_independently(library, tmp_path):
    b, _, eid = library
    first = completed(b, b.enqueue("first-auto", automatic=True))
    path = Path(first["archive_path"])
    with b.r.transaction() as db:
        b.r.save_setting(db, "global", "after-first", {"changed": True}, 0)
    second = completed(b, b.enqueue("second-auto", automatic=True))
    assert second["archive_path"] == str(path)
    assert 0 < second["archive_bytes"] < first["archive_bytes"]
    assert not list(path.parent.glob("*.kanava"))
    with sqlite3.connect(path) as db:
        indices = [json.loads(r[0]) for r in db.execute("SELECT data FROM snapshots")]
        blocks = [{k for keys in index["blocks"].values() for k in keys} for index in indices]
        assert blocks[0] & blocks[1] and blocks[1] - blocks[0]
        groups = set.union(*blocks)
        keys = set(incremental_backups.file_keys(db, groups))
        assert db.execute("SELECT count(*) FROM blocks").fetchone()[0] == len(groups | keys)
    for n, task in enumerate((first, second)):
        with b.download(task["task_id"]) as archive:
            assert archive.suffix == ".kanava"
            uid = upload(b, archive)
        assert not archive.exists()
        target = tmp_path.parent / (tmp_path.name + f"-point-{n}")
        completed(b, b.enqueue(f"restore-{n}", upload_id=uid, destination=str(target)))
        restored = Services(target)
        assert restored.editor.state(eid, 1)["draft"]["text"] == "Unreviewed edited text."
        with restored.workspace.repo.connection() as db:
            assert bool(db.execute("SELECT 1 FROM settings WHERE key='after-first'").fetchone()) == bool(n)


def test_incremental_commit_recovery_and_corrupt_block_rejection(library):
    b, _, _ = library
    t = b.enqueue("recover-auto", automatic=True)
    result = b.create(b.update(t["task_id"], state="running"))
    restarted = Backups(b.w)
    restarted.recover()
    finished = completed(restarted, t)
    assert finished["archive_sha256"] == result["archive_sha256"]
    store = Path(result["archive_path"])
    with sqlite3.connect(store) as db:
        assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 1
        db.execute("UPDATE blocks SET data=x'00'")
    with pytest.raises(KanavaError) as error, restarted.download(t["task_id"]):
        pytest.fail("Corrupt blocks must never be exported")
    assert error.value.code == "BACKUP_INTEGRITY"
    assert not list(store.parent.glob(".kanava-download-*"))
    next_task = restarted.enqueue("damaged-auto", automatic=True)
    restarted.run_next()
    assert next(x for x in restarted.list() if x["task_id"] == next_task["task_id"])["state"] == "failed"
    with sqlite3.connect(store) as db:
        assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 1


def test_automatic_download_is_portable_and_cleans_temporary_files(tmp_path):
    app = create_app(tmp_path / "library", enable_workers=False)
    b = app.state.services.backups
    task = completed(b, b.enqueue("http-auto", automatic=True))
    with TestClient(app, base_url="http://127.0.0.1:8743") as client:
        response = client.get("/api/backups/" + task["task_id"] + "/download")
    assert response.status_code == 200
    assert task["task_id"] + ".kanava" in response.headers["content-disposition"]
    archive = tmp_path / "portable.kanava"
    archive.write_bytes(response.content)
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None and "kanava.sqlite3" in z.namelist()
    assert not list(Path(task["directory"]).glob(".kanava-download-*"))


def test_store_alone_can_recover_after_loss_of_original_library(library, tmp_path, capsys):
    b, _, _ = library
    task = completed(b, b.enqueue("offline", automatic=True))
    store = Path(task["archive_path"])
    copy = tmp_path / "isolated.store"
    copy.write_bytes(store.read_bytes())
    incremental_backups.main([str(copy)])
    assert task["task_id"] in capsys.readouterr().out
    archive = tmp_path / "recovered.kanava"
    args = [str(copy), "--point", task["task_id"], "--output", str(archive)]
    incremental_backups.main(args)
    stage = tmp_path / "verified"
    stage.mkdir()
    assert b.extract(archive, stage).archive_id == task["task_id"]
    with pytest.raises(SystemExit):
        incremental_backups.main(args)
    store.unlink()
    assert b.status()["tasks"][0]["available"] is False
    assert b.status()["last_success"] is None


def test_automatic_interruption_rolls_back_partial_point(library, monkeypatch):
    b, _, _ = library
    first = completed(b, b.enqueue("prior", automatic=True))
    store = Path(first["archive_path"])
    with sqlite3.connect(store) as db:
        before = db.execute("SELECT count(*) FROM blocks").fetchone()[0]
    second = b.enqueue("interrupted", automatic=True)
    original = b.file_blocks

    def stop_after_file(*args):
        yield from original(*args)
        b.stop_event.set()

    monkeypatch.setattr(b, "file_blocks", stop_after_file)
    b.run_next()
    assert b.list()[0]["state"] == "queued"
    with sqlite3.connect(store) as db:
        assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM blocks").fetchone()[0] == before
    b.stop_event.clear()
    monkeypatch.setattr(b, "file_blocks", original)
    completed(b, second)
    with b.download(first["task_id"]) as archive:
        assert archive.is_file()
