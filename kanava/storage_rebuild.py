"""Rebuild one library's database at another storage schema without changing its content.

    python -m kanava.server_cli storage-rebuild LIBRARY [--schema 2|1] [--swap]

A run copies LIBRARY/kanava.sqlite3 into LIBRARY/storage-rebuild/ while Kanava keeps serving
the library. Artifacts are copied in insertion order, shared or whole exactly as the live
writer stores them (see artifact_nodes.py); then every other table. A later run continues
where the previous one stopped: artifacts and immutable history only grow, so only rows
added since are copied, and mutable tables are copied whole.

--swap needs Kanava stopped. It takes the database exclusively, catches up, runs the full
native audit, checks that every table equals the source, and moves the rebuilt database into
place with one atomic rename, so the library path always names a whole database. The
previous database stays next to it as kanava.sqlite3.schema<N>-<time>, and a rebuild back to
schema 1 restores the original layout. An interrupted run can simply be run again.
"""

from __future__ import annotations

import fcntl
import hashlib
import itertools
import json
import os
import shutil
import sqlite3
import stat
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from . import artifact_nodes
from .backups import audit_database, expected_schema, fsync_directory
from .errors import fail
from .integrity import digest
from .storage import IMMUTABLE_TABLES, SCHEMA_VERSIONS, Repository, immutable_trigger

STAGE = "storage-rebuild"
_MARKER = "source.json"
BATCH_BYTES = 64 * 1024**2
# Record kind -> JSON fields naming artifacts the live writer stores shared.
REFERENCES = {
    "model_request": ("context_ref",),
    "translation_request": ("context_snapshot_ref",),
    "execution": ("prompt_ref",),
    "external_review_context": ("context_ref",),
}
# The receipt of a review page (external_reviews._page), shared by the live writer.
PAGE_KEYS = frozenset(
    {
        "context_id",
        "context_ref",
        "stage",
        "items",
        "offset",
        "total",
        "next_offset",
        "page_bytes",
        "byte_limit",
        "supplied_not_consulted",
    }
)
# A saved batch input (batch_processing.compact_context) stays whole: a query reads it.
BATCH_KEYS = frozenset({"shared", "items"})
# What SQLite reports when another connection holds the database: only that is a library in use.
CONTENTION = (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def _derived(name: str) -> bool:
    """Search and memory indexes the application rebuilds on its own."""
    return name.startswith(("memory_", "project_search_"))


def _tables(schema: int) -> tuple[list[str], list[str]]:
    """(append-only, mutable) tables copied besides artifacts and their nodes."""
    names = sorted(
        name
        for kind, name in expected_schema(schema)
        if kind == "table"
        and not _derived(name)
        and name not in {"artifacts", "artifact_nodes", "sqlite_sequence", "metadata"}
    )
    return [n for n in names if n in IMMUTABLE_TABLES], [n for n in names if n not in IMMUTABLE_TABLES]


def _columns(db, schema_name: str, table: str) -> str:
    return ",".join(f'"{row[1]}"' for row in db.execute(f'PRAGMA {schema_name}.table_info("{table}")'))


def _value(db, ref: str) -> dict | list | None:
    data = artifact_nodes.read_artifact(db, ref)
    try:
        return json.loads(data) if data is not None else None
    except (ValueError, RecursionError):
        return None


def _classify(db) -> tuple[set[str], set[str], set[str]]:
    """Artifacts the live writer shares, operation receipts to inspect, and record/event content."""
    authorities = {
        row[0] for row in db.execute("SELECT artifact_ref FROM records UNION SELECT artifact_ref FROM events")
    }
    shared = set()
    for kind, fields in REFERENCES.items():
        for (ref,) in db.execute("SELECT artifact_ref FROM records WHERE kind=?", (kind,)):
            value = _value(db, ref)
            if isinstance(value, dict):
                shared.update(value[f] for f in fields if isinstance(value.get(f), str))
    # An attempt's prompt is named by its execution.started event, which an unfinished attempt has without an
    # execution record.
    for (ref,) in db.execute("SELECT artifact_ref FROM events WHERE kind='execution.started'"):
        value = _value(db, ref)
        if isinstance(value, dict) and isinstance(value.get("prompt_ref"), str):
            shared.add(value["prompt_ref"])
    for (ref,) in db.execute("SELECT artifact_ref FROM records WHERE kind='segment_review'"):
        value = _value(db, ref)
        if isinstance(value, dict):
            corrections = [value.get("correction") or {}, *(value.get("correction_history") or [])]
            shared.update(
                c["output_context_ref"]
                for c in corrections
                if isinstance(c, dict) and isinstance(c.get("output_context_ref"), str)
            )
    receipts = {row[0] for row in db.execute("SELECT result_ref FROM operations")}
    return shared - authorities, receipts - authorities, authorities


def _shareable(data: bytes, media_type: str, ref: str, shared: set[str], receipts: set[str]) -> bool:
    if not artifact_nodes.shareable(media_type) or len(data) < artifact_nodes.THRESHOLD:
        return False
    if ref not in shared and ref not in receipts:
        return False
    try:
        keys = set(json.loads(data))
    except (ValueError, TypeError, RecursionError):
        return False  # what the live writer cannot encode it stores whole
    if ref in receipts and ref not in shared:
        return keys == PAGE_KEYS
    return keys != BATCH_KEYS


def _copy_artifacts(
    db, schema: int, start: int, classification, until: int | None = None, commit=True
) -> tuple[int, dict]:
    """Copy artifacts with rowid > start (up to `until`) into dst. Returns the last rowid copied."""
    shared, receipts, _ = classification
    stats = {"artifacts": 0, "shared": 0, "logical_bytes": 0}
    batch = 0
    sql = "SELECT rowid,hash,content,media_type,created_at FROM main.artifacts WHERE rowid>?"
    args = [start]
    if until is not None:
        sql += " AND rowid<=?"
        args.append(until)
    for rowid, ref, content, media_type, created_at in _batched(db, sql, args):
        data = bytes(content)
        if not data:
            try:
                data = artifact_nodes.expand(db, ref) or b""
            except artifact_nodes.DamagedNode:
                fail("BACKUP_INTEGRITY", f"Artifact {ref} failed its SHA-256 check.")
        if digest(data) != ref:
            fail("BACKUP_INTEGRITY", f"Artifact {ref} failed its SHA-256 check.")
        nodes = (
            artifact_nodes.encode(data)
            if schema >= 2 and _shareable(data, media_type, ref, shared, receipts)
            else None
        )
        if nodes:
            db.executemany(
                "INSERT OR IGNORE INTO dst.artifact_nodes VALUES(?,?,?)",
                [(key, size, body) for key, (size, body) in nodes.items()],
            )
            db.execute(
                "INSERT INTO dst.artifacts(rowid,hash,content,media_type,created_at) VALUES(?,?,?,?,?)",
                (rowid, ref, b"", media_type, created_at),
            )
            stats["shared"] += 1
        else:
            db.execute(
                "INSERT INTO dst.artifacts(rowid,hash,content,media_type,created_at) VALUES(?,?,?,?,?)",
                (rowid, ref, data, media_type, created_at),
            )
        stats["artifacts"] += 1
        stats["logical_bytes"] += len(data)
        start = rowid
        batch += len(data)
        if commit and batch >= BATCH_BYTES:
            db.execute("COMMIT")
            db.execute("BEGIN")
            batch = 0
    return start, stats


def _share_staged(db, start: int, classification) -> int:
    (
        """Share what an earlier pass copied whole (rowid <= start) because nothing named it for sharing """
        "yet, or because an\n"
        "older build did not know the name, so a resumed rebuild ends as a fresh one would. Returns how many "
        "it shared."
    )
    shared, receipts, _ = classification
    count = 0
    for ref in sorted(shared | receipts):
        row = db.execute(
            (
                "SELECT rowid,content,media_type FROM dst.artifacts WHERE hash=? AND rowid<=? AND "
                "length(content)>=?"
            ),
            (ref, start, artifact_nodes.THRESHOLD),
        ).fetchone()
        if row is None:
            continue
        data = bytes(row[1])
        nodes = artifact_nodes.encode(data) if _shareable(data, row[2], ref, shared, receipts) else None
        if not nodes:
            continue
        if (
            not count
        ):  # the stage is this rebuild's own: a row may go from whole to shared, its bytes never change
            db.execute("DROP TRIGGER dst.immutable_artifacts_UPDATE")
        db.executemany(
            "INSERT OR IGNORE INTO dst.artifact_nodes VALUES(?,?,?)",
            [(key, size, body) for key, (size, body) in nodes.items()],
        )
        db.execute("UPDATE dst.artifacts SET content=x'' WHERE rowid=?", (row[0],))
        count += 1
    if count:
        db.execute(immutable_trigger("artifacts", "UPDATE", "dst"))
    return count


def _batched(db, sql, args, size=32):
    """Rows in rowid order, a bounded number at a time, without a read cursor open across commits."""
    last = args[0]
    while True:
        rows = db.execute(sql + " ORDER BY rowid LIMIT ?", [last, *args[1:], size]).fetchall()
        if not rows:
            return
        yield from rows
        last = rows[-1][0]


def _finish(db, schema: int, start: int) -> dict:
    """In one snapshot: copy remaining artifacts and history, then replace every mutable table."""
    db.execute("BEGIN")
    db.execute("PRAGMA defer_foreign_keys=ON")
    classification = _classify(db)
    _, stats = _copy_artifacts(db, schema, start, classification, commit=False)
    if (
        schema >= 2
        and db.execute(
            "SELECT 1 FROM dst.artifacts a WHERE length(a.content)=0 AND a.hash IN (SELECT hash FROM "
            "dst.artifact_nodes) "
            "AND a.hash IN (SELECT artifact_ref FROM main.records UNION SELECT artifact_ref FROM "
            "main.events) LIMIT 1"
        ).fetchone()
    ):
        fail(
            "REBUILD_STALE",
            f"An earlier pass shared content that is now a record or event. Remove {STAGE}/ and "
            "run the rebuild again.",
            409,
        )
    if schema >= 2:
        _share_staged(db, start, classification)
    appended, mutable = _tables(schema)
    for table in appended:
        columns = _columns(db, "dst", table)
        last = db.execute(f'SELECT coalesce(max(rowid),0) FROM dst."{table}"').fetchone()[0]
        db.execute(
            f'INSERT INTO dst."{table}"(rowid,{columns}) SELECT rowid,{columns} FROM main."{table}" '
            "WHERE rowid>? ORDER BY rowid",
            (last,),
        )
    for table in mutable:
        columns = _columns(db, "dst", table)
        db.execute(f'DELETE FROM dst."{table}"')
        db.execute(
            f'INSERT INTO dst."{table}"(rowid,{columns}) '
            f'SELECT rowid,{columns} FROM main."{table}" ORDER BY rowid'
        )
    db.execute("DELETE FROM dst.metadata")
    for key, value in db.execute("SELECT key,value FROM main.metadata").fetchall():
        if key != "schema_version" and not _derived(key):
            db.execute("INSERT INTO dst.metadata VALUES(?,?)", (key, value))
    db.execute("INSERT INTO dst.metadata VALUES('schema_version',?)", (str(schema),))
    db.execute("COMMIT")
    return stats


def _digest(db, schema_name: str, table: str, columns: str) -> tuple[int, str]:
    h, count = hashlib.sha256(), 0
    for row in db.execute(f'SELECT rowid,{columns} FROM {schema_name}."{table}" ORDER BY rowid'):
        h.update(repr(tuple(row)).encode())
        count += 1
    return count, h.hexdigest()


def _compare(db, schema: int):
    """Every copied table, artifact rows (not content: the audit verifies each hash) and metadata."""
    appended, mutable = _tables(schema)
    for table in [*appended, *mutable]:
        columns = _columns(db, "dst", table)
        if _digest(db, "main", table, columns) != _digest(db, "dst", table, columns):
            fail("REBUILD_MISMATCH", f"The rebuilt {table} table differs from the source.")
    columns = '"hash","media_type","created_at"'
    if _digest(db, "main", "artifacts", columns) != _digest(db, "dst", "artifacts", columns):
        fail("REBUILD_MISMATCH", "The rebuilt artifacts differ from the source.")
    kept = {
        k: v
        for k, v in db.execute("SELECT key,value FROM main.metadata")
        if k != "schema_version" and not _derived(k)
    }
    rebuilt = {k: v for k, v in db.execute("SELECT key,value FROM dst.metadata") if k != "schema_version"}
    if kept != rebuilt:
        fail("REBUILD_MISMATCH", "The rebuilt library metadata differs from the source.")


def _marker(stage: Path, library_id: str) -> dict | None:
    path = stage / _MARKER
    try:
        if not stat.S_ISDIR(stage.lstat().st_mode) or not stat.S_ISREG(path.lstat().st_mode):
            return None
        marker = json.loads(path.read_text())
    except (FileNotFoundError, NotADirectoryError, ValueError, RecursionError):
        return None
    if (
        isinstance(marker, dict)
        and marker.get("library_id") == library_id
        and all(
            type(marker.get(key)) is int and marker[key] in SCHEMA_VERSIONS
            for key in ("source_schema", "schema")
        )
        and marker["source_schema"] != marker["schema"]
    ):
        return marker
    return None


def _stage(library: Path, source_schema: int, schema: int, library_id: str) -> Path:
    """This rebuild's staging database: created whole, or resumed once it is known to be ours."""
    stage = library / STAGE
    expected = {"library_id": library_id, "source_schema": source_schema, "schema": schema}
    if not stage.exists() and not stage.is_symlink():
        partial = library / f"{STAGE}.partial-{uuid4().hex}"
        partial.mkdir()
        (partial / _MARKER).write_text(json.dumps(expected))
        Repository(partial, schema=schema)
        os.rename(partial, stage)  # a later run only ever finds a complete stage
        fsync_directory(library)
    elif _marker(stage, library_id) != expected:
        fail("REBUILD_CONFLICT", f"{stage} belongs to another rebuild. Remove it to start over.", 409)
    else:
        Repository(stage, schema=schema)  # anything the schema gained since the stage was made
    return stage / "kanava.sqlite3"


def _remove_stage(stage: Path):
    """Keep the ownership marker until all other contents have been removed."""
    marker = stage / _MARKER
    for path in stage.iterdir():
        if path == marker:
            continue
        if not path.is_symlink() and path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    fsync_directory(stage)
    marker.unlink()
    stage.rmdir()


def _discard(stage: Path):
    """Move a finished stage aside before deleting it so it can never block the next stage."""
    done = stage.with_name(f"{STAGE}.done-{uuid4().hex}")
    done.mkdir()
    try:
        os.rename(stage, done)
    except OSError:
        done.rmdir()
        raise
    fsync_directory(stage.parent)
    _remove_stage(done)


def _clear_finished(library: Path, library_id: str, schema: int):
    """Clear this library's marked leftovers, including stages from older releases."""
    done, partial = f"{STAGE}.done", f"{STAGE}.partial"
    for leftover in library.iterdir():
        is_done = leftover.name == done or leftover.name.startswith(done + "-")
        if not (is_done or leftover.name == partial or leftover.name.startswith(partial + "-")):
            continue
        if _marker(leftover, library_id) is not None and not (
            is_done and (leftover / "kanava.sqlite3").exists()
        ):
            _remove_stage(leftover)
    stage = library / STAGE
    marker = _marker(stage, library_id)
    if marker is not None and marker["schema"] == schema and not (stage / "kanava.sqlite3").exists():
        _discard(stage)


def _library(db) -> tuple[int, str]:
    rows = dict(
        db.execute(
            "SELECT key,value FROM main.metadata WHERE key IN ('schema_version','library_id')"
        ).fetchall()
    )
    if rows.get("schema_version") not in {str(v) for v in SCHEMA_VERSIONS}:
        fail("LIBRARY_SCHEMA_UNSUPPORTED", "This library uses an unsupported database schema.", 409)
    if not rows.get("library_id"):
        fail("REBUILD_SOURCE", "This library has no library_id yet. Open it in Kanava once, then rebuild it.")
    return int(rows["schema_version"]), rows["library_id"]


def rebuild(library: Path, schema: int = 2, swap: bool = False) -> dict:
    library = Path(library).resolve()
    source = library / "kanava.sqlite3"
    if type(schema) is not int or schema not in SCHEMA_VERSIONS or not source.is_file():
        fail("REBUILD_SOURCE", "Name an existing library directory and a supported schema.", 422)
    # One rebuild per library at a time: overlapping runs would prepare the same stage.
    held = os.open(library, os.O_RDONLY)
    try:
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fail("REBUILD_BUSY", "Another storage-rebuild is running for this library.", 409)
        return _rebuild(library, source, schema, swap)
    finally:
        os.close(held)


def _rebuild(library: Path, source: Path, schema: int, swap: bool) -> dict:
    started = time.monotonic()
    if swap:
        db = sqlite3.connect(source.as_uri(), uri=True, isolation_level=None, timeout=1)
        # Nothing else may hold the database: a full checkpoint and leaving WAL mode both need that.
        try:
            exclusive = (
                not db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
                and db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete"
            )
            if exclusive:
                # Another connection may still take a lock before this one does: that, too, is a library in
                # use.
                db.execute("PRAGMA main.locking_mode=EXCLUSIVE")
                db.execute("BEGIN EXCLUSIVE")
                db.execute("COMMIT")  # the exclusive lock stays until this connection closes
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode & 0xFF not in CONTENTION:  # a failure of its own, reported as itself
                db.close()
                raise
            exclusive = False
        if not exclusive:
            db.close()
            fail("LIBRARY_IN_USE", "Stop Kanava for this library before swapping its database.", 409)
    else:
        db = sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True, isolation_level=None)
    try:
        source_schema, library_id = _library(db)
        _clear_finished(library, library_id, source_schema)
        if source_schema == schema:
            return {
                "library": str(library),
                "library_id": library_id,
                "source_schema": source_schema,
                "schema": schema,
                "unchanged": True,
            }
        target = _stage(library, source_schema, schema, library_id)
        db.execute("ATTACH DATABASE ? AS dst", (f"{target.as_uri()}?mode=rw",))
        db.execute("PRAGMA foreign_keys=ON")
        done = db.execute("SELECT coalesce(max(rowid),0) FROM dst.artifacts").fetchone()[0]
        until = db.execute("SELECT coalesce(max(rowid),0) FROM main.artifacts").fetchone()[0]
        db.execute("BEGIN")
        classification = _classify(db)
        done, bulk = _copy_artifacts(db, schema, done, classification, until=until)
        db.execute("COMMIT")
        final = _finish(db, schema, done)
        report = {
            "library": str(library),
            "library_id": library_id,
            "source_schema": source_schema,
            "schema": schema,
            "copied_artifacts": bulk["artifacts"] + final["artifacts"],
            "copied_shared": bulk["shared"] + final["shared"],
        }
        if swap:
            _compare(db, schema)
        db.execute("DETACH DATABASE dst")
        audit = audit_database(target) if swap else None
        stored = sqlite3.connect(f"{target.as_uri()}?mode=ro", uri=True)
        try:
            report |= {
                "artifacts": stored.execute("SELECT count(*) FROM artifacts").fetchone()[0],
                "shared": stored.execute(
                    "SELECT count(*) FROM artifacts WHERE length(content)=0 AND hash IN "
                    "(SELECT hash FROM artifact_nodes)"
                ).fetchone()[0]
                if schema >= 2
                else 0,
                "stored_artifact_bytes": stored.execute(
                    "SELECT coalesce(sum(length(content)),0) FROM artifacts"
                ).fetchone()[0]
                + (
                    stored.execute("SELECT coalesce(sum(length(body)),0) FROM artifact_nodes").fetchone()[0]
                    if schema >= 2
                    else 0
                ),
                "nodes": stored.execute("SELECT count(*) FROM artifact_nodes").fetchone()[0]
                if schema >= 2
                else 0,
            }
        finally:
            stored.close()
        if swap:
            report |= _swap(db, library, source, target, source_schema)
            report["audit_counts"] = audit["counts"]
        report["seconds"] = round(time.monotonic() - started, 1)
        return report
    finally:
        db.close()


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _swap(db, library: Path, source: Path, target: Path, source_schema: int) -> dict:
    """Move the audited rebuild into place while this connection still holds the source exclusively."""
    stage = sqlite3.connect(target, isolation_level=None)
    try:
        stage.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        if stage.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
            fail(
                "REBUILD_SWAP", "The rebuilt database could not be closed cleanly; nothing was replaced.", 500
            )
    finally:
        stage.close()
    if any(Path(f"{path}{suffix}").exists() for path in (source, target) for suffix in ("-wal", "-journal")):
        fail("REBUILD_SWAP", "A database journal is still present; nothing was replaced.", 500)
    for stale in library.glob("kanava.sqlite3.schema*-*"):
        if os.path.samefile(stale, source):  # named by a swap interrupted before its replace
            stale.unlink()
    stamp = _stamp()
    for n in itertools.count(1):
        previous = library / f"kanava.sqlite3.schema{source_schema}-{stamp}{f'-{n}' if n > 1 else ''}"
        try:
            os.link(source, previous)  # the original keeps a name before the live name moves
            break
        except FileExistsError:  # a database retained by an earlier swap in the same second
            continue
    os.replace(target, source)  # atomic: the library path always names a whole database
    fsync_directory(library)
    db.close()
    _discard(target.parent)
    Repository(library)  # back to WAL mode, and the version check passes
    return {"swapped": True, "previous_database": str(previous)}
