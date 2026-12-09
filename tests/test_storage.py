import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from kanava.errors import KanavaError
from kanava.storage import Repository


def test_immutable_artifacts_and_transaction_rollback(tmp_path):
    repo = Repository(tmp_path)
    with repo.transaction() as db:
        ref = repo.record(db, "one", "example", {"schema_version": 1, "text": "བོད་"})
    with pytest.raises(sqlite3.IntegrityError), repo.transaction() as db:
        db.execute("UPDATE artifacts SET content=? WHERE hash=?", (b"changed", ref))
    with pytest.raises(RuntimeError), repo.transaction() as db:
        repo.record(db, "two", "example", {"schema_version": 1})
        raise RuntimeError("simulate crash before commit")
    with repo.connection() as db:
        assert repo.load(db, "one")["text"] == "བོད་"
        assert db.execute("SELECT count(*) FROM records WHERE id='two'").fetchone()[0] == 0


def test_settings_compare_and_swap_and_retained_history(tmp_path):
    repo = Repository(tmp_path)
    with repo.transaction() as db:
        assert repo.save_setting(db, "global", "appearance", {"size": 20}, 0) == 1
    with pytest.raises(KanavaError), repo.transaction() as db:
        repo.save_setting(db, "global", "appearance", {"size": 18}, 0)
    with repo.connection() as db:
        assert repo.setting(db, "global", "appearance") == ({"size": 20}, 1)
        assert db.execute("SELECT count(*) FROM records WHERE kind='settings'").fetchone()[0] == 1


def test_exact_idempotency(tmp_path):
    repo = Repository(tmp_path)
    with repo.transaction() as db:
        repo.finish_operation(db, "op1", {"text": "a"}, {"revision": 1})
    with repo.connection() as db:
        assert repo.operation(db, "op1", {"text": "a"}) == {"revision": 1}
        with pytest.raises(KanavaError):
            repo.operation(db, "op1", {"text": "b"})


def test_two_windows_only_one_cas_wins(tmp_path):
    repo = Repository(tmp_path)

    def save(value):
        try:
            with repo.transaction() as db:
                repo.put_entity(db, "item", "example", {"value": value}, 0)
            return "saved"
        except KanavaError as exc:
            return exc.code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(save, [1, 2])) == ["REVISION_CONFLICT", "saved"]
    with repo.connection() as db:
        assert db.execute("SELECT count(*) FROM events").fetchone()[0] == 1


def test_future_schema_rejected_before_creating_tables(tmp_path):
    with sqlite3.connect(tmp_path / "kanava.sqlite3") as db:
        db.execute("CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT)")
        db.execute("INSERT INTO metadata VALUES('schema_version','999')")
    with pytest.raises(KanavaError):
        Repository(tmp_path)
    with sqlite3.connect(tmp_path / "kanava.sqlite3") as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [("metadata",)]
