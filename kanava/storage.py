"""SQLite transactions, immutable content-addressed artifacts, and revision projections."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from . import artifact_nodes
from .errors import fail
from .integrity import digest, json_bytes

T = TypeVar("T", bound=BaseModel)
# New libraries start at SCHEMA_VERSION. Schema 2 adds artifact_nodes, where shared JSON
# artifacts keep their bytes (see artifact_nodes.py); libraries move to it only by rebuild.
SCHEMA_VERSION = 1
SCHEMA_VERSIONS = (1, 2)
# HTTP request context is copied into FastAPI worker threads; unattributed workers use system.
SYSTEM_ACTOR = "system"
KANAVA_AUTOMATION = "kanava-automation"
AUDIT_ACTOR = ContextVar[str]("kanava_audit_actor", default=SYSTEM_ACTOR)
AUDIT_CREDENTIAL = ContextVar[str | None]("kanava_audit_credential", default=None)
AUDIT_ACCOUNT = ContextVar[str | None]("kanava_audit_account", default=None)
SHARED_PROJECT = ContextVar[str | None]("kanava_shared_project", default=None)
OPERATION_PROJECT = ContextVar[Callable[[sqlite3.Connection], str | None] | None](
    "kanava_operation_project", default=None
)
# What a request to change an edition checks first in each write transaction of its library.
WRITE_GUARD = ContextVar[tuple["Repository", Callable[[sqlite3.Connection], None]] | None](
    "kanava_write_guard", default=None
)
# Work to run once a transaction() commits, by its connection; dropped when it rolls back.
_AFTER_COMMIT: dict[int, list] = {}


def editor_actor() -> str:
    """Retain the request or worker's identity, including the system default."""
    return AUDIT_ACTOR.get()


@contextmanager
def automated_editor():
    token = AUDIT_ACTOR.set(KANAVA_AUTOMATION)
    try:
        yield
    finally:
        AUDIT_ACTOR.reset(token)


def identity(prefix: str = "") -> str:
    return prefix + uuid.uuid4().hex


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def operation_scope_id(key: str) -> str:
    return "operation_scope_" + digest(key)


_SCHEMA = (
    "\n"
    "CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);\n"
    "CREATE TABLE IF NOT EXISTS artifacts(\n"
    " hash TEXT PRIMARY KEY, content BLOB NOT NULL, media_type TEXT NOT NULL, created_at TEXT NOT NULL\n"
    ");\n"
    "CREATE TABLE IF NOT EXISTS records(\n"
    " id TEXT PRIMARY KEY, kind TEXT NOT NULL, artifact_ref TEXT NOT NULL REFERENCES artifacts(hash), "
    "created_at TEXT NOT NULL\n"
    ");\n"
    "CREATE INDEX IF NOT EXISTS records_kind ON records(kind);\n"
    "CREATE TABLE IF NOT EXISTS entities(\n"
    " id TEXT PRIMARY KEY, kind TEXT NOT NULL, project_id TEXT, version INTEGER NOT NULL,\n"
    " record_id TEXT NOT NULL REFERENCES records(id), data TEXT NOT NULL, updated_at TEXT NOT NULL\n"
    ");\n"
    "CREATE INDEX IF NOT EXISTS entity_project ON entities(project_id,kind);\n"
    "CREATE INDEX IF NOT EXISTS translation_edition_project_order ON entities(project_id,id) WHERE "
    "kind='translation_edition';\n"
    "CREATE INDEX IF NOT EXISTS alignment_request_target ON entities(\n"
    " json_extract(data,'$.translation_edition_id'),json_extract(data,'$.segment_id')) WHERE "
    "kind='alignment_request';\n"
    "CREATE INDEX IF NOT EXISTS annotation_thread_parent ON entities(json_extract(data,"
    "'$.parent_annotation_id')) WHERE kind='annotation';\n"
    "CREATE INDEX IF NOT EXISTS annotation_pair ON entities(project_id,json_extract(data,'$.text_version_id')"
    ",json_extract(data,'$.segment_id')) WHERE kind='annotation';\n"
    "CREATE TABLE IF NOT EXISTS events(\n"
    " sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE,\n"
    " entity_id TEXT NOT NULL, kind TEXT NOT NULL, artifact_ref TEXT NOT NULL REFERENCES artifacts(hash), "
    "created_at TEXT NOT NULL\n"
    ");\n"
    "CREATE INDEX IF NOT EXISTS events_entity ON events(entity_id,sequence);\n"
    "CREATE INDEX IF NOT EXISTS events_concordance ON events(sequence) WHERE kind='concordance.queried';\n"
    "CREATE TABLE IF NOT EXISTS manifests(\n"
    " text_version_id TEXT PRIMARY KEY REFERENCES records(id), record_id TEXT NOT NULL REFERENCES records(id)"
    ",\n"
    " artifact_ref TEXT NOT NULL REFERENCES artifacts(hash), segment_count INTEGER NOT NULL\n"
    ");\n"
    "CREATE TABLE IF NOT EXISTS segments(\n"
    " text_version_id TEXT NOT NULL REFERENCES manifests(text_version_id), segment_id INTEGER NOT NULL,\n"
    " source_text TEXT NOT NULL, data TEXT NOT NULL,\n"
    " PRIMARY KEY(text_version_id,segment_id)\n"
    ");\n"
    "CREATE TABLE IF NOT EXISTS token_index(\n"
    " id TEXT PRIMARY KEY REFERENCES records(id), text_version_id TEXT NOT NULL,\n"
    " segment_id INTEGER NOT NULL, side TEXT NOT NULL, text_hash TEXT NOT NULL, created_at TEXT NOT NULL,\n"
    " FOREIGN KEY(text_version_id,segment_id) REFERENCES segments(text_version_id,segment_id)\n"
    ");\n"
    "CREATE INDEX IF NOT EXISTS token_lookup ON token_index(text_version_id,segment_id,side,created_at DESC);"
    "\n"
    "CREATE TABLE IF NOT EXISTS revisions(\n"
    " id TEXT PRIMARY KEY REFERENCES records(id), edition_id TEXT NOT NULL REFERENCES entities(id),\n"
    " text_version_id TEXT NOT NULL, segment_id INTEGER NOT NULL, revision INTEGER NOT NULL,\n"
    " target_text TEXT NOT NULL, policy_ref TEXT NOT NULL REFERENCES artifacts(hash), created_at TEXT NOT "
    "NULL,\n"
    " UNIQUE(edition_id,segment_id,revision),\n"
    " FOREIGN KEY(text_version_id,segment_id) REFERENCES segments(text_version_id,segment_id)\n"
    ");\n"
    "CREATE TABLE IF NOT EXISTS heads(\n"
    " edition_id TEXT NOT NULL REFERENCES entities(id), segment_id INTEGER NOT NULL,\n"
    " revision INTEGER NOT NULL, record_id TEXT NOT NULL REFERENCES revisions(id), PRIMARY KEY(edition_id,"
    "segment_id)\n"
    ");\n"
    "CREATE TABLE IF NOT EXISTS drafts(\n"
    " edition_id TEXT NOT NULL REFERENCES entities(id), segment_id INTEGER NOT NULL, sequence INTEGER NOT "
    "NULL,\n"
    " base_revision INTEGER NOT NULL, data TEXT NOT NULL, record_id TEXT NOT NULL REFERENCES records(id),\n"
    " PRIMARY KEY(edition_id,segment_id)\n"
    ");\n"
    "CREATE TABLE IF NOT EXISTS operations(\n"
    " idempotency_key TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, result_ref TEXT NOT NULL REFERENCES "
    "artifacts(hash), created_at TEXT NOT NULL\n"
    ");\n"
    "CREATE TABLE IF NOT EXISTS ready(\n"
    " edition_id TEXT NOT NULL, segment_id INTEGER NOT NULL, revision INTEGER NOT NULL,\n"
    " policy_ref TEXT NOT NULL REFERENCES artifacts(hash), ready INTEGER NOT NULL, event_id TEXT NOT NULL,\n"
    " PRIMARY KEY(edition_id,segment_id), FOREIGN KEY(edition_id,segment_id) REFERENCES heads(edition_id,"
    "segment_id)\n"
    ");\n"
    "CREATE TABLE IF NOT EXISTS proposal_state(\n"
    " proposal_id TEXT PRIMARY KEY REFERENCES records(id), edition_id TEXT NOT NULL,\n"
    " segment_id INTEGER NOT NULL, state TEXT NOT NULL, updated_at TEXT NOT NULL\n"
    ");\n"
    "CREATE INDEX IF NOT EXISTS proposals_target ON proposal_state(edition_id,segment_id,state);\n"
    "CREATE TABLE IF NOT EXISTS jobs(\n"
    " id TEXT PRIMARY KEY, project_id TEXT, run_id TEXT, kind TEXT NOT NULL, payload TEXT NOT NULL,\n"
    " state TEXT NOT NULL, result_ref TEXT REFERENCES artifacts(hash), error TEXT,\n"
    " created_at TEXT NOT NULL, updated_at TEXT NOT NULL\n"
    ");\n"
    "CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(state,created_at);\n"
    "CREATE INDEX IF NOT EXISTS jobs_project ON jobs(project_id,created_at);\n"
    "CREATE TABLE IF NOT EXISTS settings(\n"
    " scope TEXT NOT NULL, key TEXT NOT NULL, version INTEGER NOT NULL,\n"
    " data TEXT NOT NULL, record_id TEXT NOT NULL REFERENCES records(id), PRIMARY KEY(scope,key)\n"
    ");\n"
)
# Created first and alone, so the version is recorded before any table that depends on it.
_METADATA = "CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);"
assert _METADATA in _SCHEMA
_NODES = """
CREATE TABLE IF NOT EXISTS artifact_nodes(hash TEXT PRIMARY KEY, size INTEGER NOT NULL, body BLOB NOT NULL);
"""
IMMUTABLE_TABLES = (
    "artifacts",
    "records",
    "events",
    "manifests",
    "segments",
    "token_index",
    "revisions",
    "operations",
)


def immutable_trigger(table: str, action: str, schema: str = "") -> str:
    (
        """The trigger that refuses `action` (UPDATE or DELETE) on a history table, in `schema` (an """
        "attached database) or the\n"
        "main one. SQLite stores the same definition either way."
    )
    return (
        f"CREATE TRIGGER IF NOT EXISTS {schema + '.' if schema else ''}immutable_{table}_{action} "
        f"BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT, 'immutable history'); END"
    )


class Repository:
    def __init__(self, directory: str | Path, schema: int | None = None):
        """Open a library, or create one at `schema` (default SCHEMA_VERSION). An existing
        library keeps its own version; asking for a different one is refused."""
        if schema is not None and (type(schema) is not int or schema not in SCHEMA_VERSIONS):
            fail("LIBRARY_SCHEMA_UNSUPPORTED", "This library uses an unsupported database schema.", 409)
        self.directory = Path(directory).expanduser().resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "kanava.sqlite3"
        with self.connection() as db:
            # One opener at a time reads or records the version, and the tables follow the version recorded:
            # two creating a library at once never leave schema-2 tables under metadata that says schema 1.
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(_METADATA)
                # CREATE TABLE IF NOT EXISTS leaves a view or anything else named metadata in place (names are
                # case-insensitive), and a version read from it would decide the tables.
                if (
                    db.execute(
                        "SELECT group_concat(type) FROM sqlite_master WHERE lower(name)='metadata'"
                    ).fetchone()[0]
                    != "table"
                ):
                    fail(
                        "LIBRARY_SCHEMA_UNSUPPORTED", "This library uses an unsupported database schema.", 409
                    )
                version = db.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
                stored = version[0] if version else None
                if stored is not None and (
                    stored not in {str(v) for v in SCHEMA_VERSIONS}
                    or schema is not None
                    and stored != str(schema)
                ):
                    fail(
                        "LIBRARY_SCHEMA_UNSUPPORTED", "This library uses an unsupported database schema.", 409
                    )
                self.schema = (
                    int(stored) if stored is not None else SCHEMA_VERSION if schema is None else schema
                )
                if self.schema not in SCHEMA_VERSIONS:
                    fail(
                        "LIBRARY_SCHEMA_UNSUPPORTED", "This library uses an unsupported database schema.", 409
                    )
                if stored is None:
                    db.execute("INSERT INTO metadata VALUES('schema_version',?)", (str(self.schema),))
                db.commit()
            except BaseException:
                db.rollback()
                raise
            db.executescript(_SCHEMA + (_NODES if self.schema >= 2 else ""))
            for table in IMMUTABLE_TABLES + (("artifact_nodes",) if self.schema >= 2 else ()):
                for action in ("UPDATE", "DELETE"):
                    db.execute(immutable_trigger(table, action))

    @contextmanager
    def connection(self, busy_ms: int = 30000) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=busy_ms / 1000, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(f"PRAGMA busy_timeout={int(busy_ms)}")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def transaction(self, busy_ms: int = 30000, *, guarded: bool = True) -> Iterator[sqlite3.Connection]:
        """A write transaction. `busy_ms` is how long it waits for another writer before SQLite gives up. An
        operation that sees to what WRITE_GUARD checks itself is not `guarded`."""
        with self.connection(busy_ms) as db:
            db.execute("BEGIN IMMEDIATE")
            _AFTER_COMMIT[id(db)] = []
            try:
                if guarded and (guard := WRITE_GUARD.get()) and guard[0] is self:
                    guard[1](db)
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise
            finally:
                committed = _AFTER_COMMIT.pop(id(db))
        for callback in committed:
            callback()

    @staticmethod
    def after_commit(db: sqlite3.Connection, callback) -> bool:
        """Run `callback` once the transaction() that `db` belongs to has committed, never if it rolls back.
        False for any other connection: there, durable state must carry the work on its own."""
        callbacks = _AFTER_COMMIT.get(id(db))
        if callbacks is None:
            return False
        callbacks.append(callback)
        return True

    def artifact(
        self,
        db: sqlite3.Connection,
        value: bytes | str | BaseModel | dict | list,
        media_type: str | None = None,
        *,
        share: bool = False,
    ) -> str:
        """Store value once by its SHA-256. `share` lets a schema-2 library keep repeated JSON
        pieces once (artifact_nodes.py); only use it for content no SQL query reads."""
        return self._store(db, value, media_type, share)[0]

    def _store(self, db: sqlite3.Connection, value, media_type: str | None, share: bool) -> tuple[str, bool]:
        """The artifact's hash, and whether its row holds the bytes (False: shared nodes do)."""
        if isinstance(value, bytes):
            data = value
            media_type = media_type or "application/octet-stream"
        elif isinstance(value, str):
            data = value.encode("utf-8", "strict")
            media_type = media_type or "text/plain; charset=utf-8"
        else:
            data = json_bytes(value)
            media_type = media_type or "application/json"
        ref = digest(data)
        existing = db.execute("SELECT content FROM artifacts WHERE hash=?", (ref,)).fetchone()
        if existing:
            stored = bytes(existing[0])
            if stored == data:
                return ref, True
            # An empty row in schema 2 is a shared artifact: its nodes must give back these bytes.
            if stored or self.schema < 2 or artifact_nodes.read_artifact(db, ref) != data:
                fail("INTEGRITY_CHECK_FAILED", "A stored artifact does not match its hash.", 500)
            return ref, False
        nodes = (
            artifact_nodes.encode(data)
            if share and self.schema >= 2 and artifact_nodes.shareable(media_type)
            else None
        )
        if nodes and self._nodes(db, nodes):
            db.execute("INSERT INTO artifacts VALUES(?,?,?,?)", (ref, b"", media_type, now()))
            return ref, False
        db.execute("INSERT INTO artifacts VALUES(?,?,?,?)", (ref, data, media_type, now()))
        return ref, True

    @staticmethod
    def _nodes(db: sqlite3.Connection, nodes: dict[str, tuple[int, bytes]]) -> bool:
        (
            """Store an artifact's nodes (children first, the root last), or return False when it must """
            "stay whole.\n"
            "\n"
            "A node already stored under a hash is reused only when it is the same node, or verifies from "
            "its own bytes: a\n"
            "damaged one would let the artifact commit and then fail its first read. A verified node can be "
            "deeper than the\n"
            "one encoded here, so the artifact is shared only while reads still reach its deepest node."
        )
        keys, existing = list(nodes), {}
        for start in range(0, len(keys), 500):
            chunk = keys[start : start + 500]
            # A body stored as anything but bytes comes back as None, so it differs and is verified (and
            # refused).
            existing.update(
                {
                    row[0]: (row[1], row[2])
                    for row in db.execute(
                        "SELECT hash,size,CASE WHEN typeof(body)='blob' THEN body END FROM artifact_nodes "
                        f"WHERE hash IN ({','.join('?' * len(chunk))})",
                        chunk,
                    )
                }
            )
        reused = [key for key, stored in existing.items() if stored != nodes[key]]
        if reused:
            verifier = artifact_nodes.Verifier(db)
            for key in reused:
                try:
                    verified = verifier.artifact(key)
                except artifact_nodes.DamagedNode:
                    verified = False
                if not verified:
                    fail(
                        "INTEGRITY_CHECK_FAILED",
                        "A stored shared artifact piece does not match its hash.",
                        500,
                    )
            heights = {}  # each node's levels, itself included, with reused nodes as stored
            for key, (_, body) in nodes.items():
                heights[key] = (
                    verifier.heights[bytes.fromhex(key)]
                    if key in reused
                    else 1
                    + max(
                        (
                            heights[piece.hex()]
                            for tag, piece in artifact_nodes.segments(body)
                            if tag == artifact_nodes.CHILD
                        ),
                        default=0,
                    )
                )
            if (
                heights[keys[-1]] > artifact_nodes.MAX_DEPTH + 1
            ):  # a read reaches at most MAX_DEPTH levels below the root
                return False
        # A node another writer adds meanwhile comes from the same encoder, so it is these bytes.
        db.executemany(
            "INSERT OR IGNORE INTO artifact_nodes VALUES(?,?,?)",
            [(key, size, body) for key, (size, body) in nodes.items() if key not in existing],
        )
        return True

    def _authority(self, db: sqlite3.Connection, value) -> str:
        """Queries read and json_extract record and event content, so it always stays raw."""
        ref, raw = self._store(db, value, None, False)
        if not raw:
            fail("ARTIFACT_SHARED", "Record and event content cannot be stored as shared pieces.", 500)
        return ref

    def content(self, db: sqlite3.Connection, ref: str) -> bytes:
        content = artifact_nodes.read_artifact(db, ref)
        if content is None:
            fail("ARTIFACT_MISSING", f"Required artifact {ref} is missing.", 404)
        return content

    def document(self, db: sqlite3.Connection, ref: str) -> dict | list:
        return json.loads(self.content(db, ref))

    def record(self, db: sqlite3.Connection, record_id: str, kind: str, value: BaseModel | dict) -> str:
        ref = self._authority(db, value)
        existing = db.execute("SELECT kind,artifact_ref FROM records WHERE id=?", (record_id,)).fetchone()
        if existing:
            if tuple(existing) != (kind, ref):
                fail("IDEMPOTENCY_CONFLICT", "The record ID already identifies different data.", 409)
        else:
            db.execute("INSERT INTO records VALUES(?,?,?,?)", (record_id, kind, ref, now()))
        return ref

    def load(
        self, db: sqlite3.Connection, record_id: str, model: type[T] | None = None, kind: str | None = None
    ) -> T | dict:
        row = db.execute("SELECT artifact_ref,kind FROM records WHERE id=?", (record_id,)).fetchone()
        if row is None or (kind and row[1] != kind):
            fail("ARTIFACT_MISSING", f"Record {record_id} was not found.", 404)
        data = self.content(db, row[0])
        return model.model_validate_json(data) if model else json.loads(data)

    def reference(self, db: sqlite3.Connection, record_id: str) -> str:
        row = db.execute("SELECT artifact_ref FROM records WHERE id=?", (record_id,)).fetchone()
        if row is None:
            fail("ARTIFACT_MISSING", f"Record {record_id} was not found.", 404)
        return row[0]

    def event(self, db: sqlite3.Connection, entity_id: str, kind: str, data: dict) -> str:
        event_id = identity("evt_")
        data = {"schema_version": 1, "actor": editor_actor(), **data}
        account = AUDIT_ACCOUNT.get() or getattr(self, "account_id", None)
        if account:
            data["account_id"] = account
        data.pop("credential_id", None)
        if AUDIT_CREDENTIAL.get():
            data["credential_id"] = AUDIT_CREDENTIAL.get()
        ref = self._authority(db, data)
        db.execute(
            "INSERT INTO events(event_id,entity_id,kind,artifact_ref,created_at) VALUES(?,?,?,?,?)",
            (event_id, entity_id, kind, ref, now()),
        )
        return event_id

    def continue_event(self, db: sqlite3.Connection, entity_id: str, origin, changes: dict) -> str:
        """Record on another entity what someone already did: still theirs, at the time they did it. Splitting
        or merging passages renumbers the ones around them, and whoever did that decided nothing about those.
        `origin` is the earlier event's row; `continued` names that event, and who carried it over when."""
        data = self.document(db, origin["artifact_ref"])
        carrier = {"actor": editor_actor(), "created_at": now()}
        if account := AUDIT_ACCOUNT.get() or getattr(self, "account_id", None):
            carrier["account_id"] = account
        data = {**data, **changes, "continued": {"event_id": origin["event_id"], **carrier}}
        event_id = identity("evt_")
        db.execute(
            "INSERT INTO events(event_id,entity_id,kind,artifact_ref,created_at) VALUES(?,?,?,?,?)",
            (event_id, entity_id, origin["kind"], self._authority(db, data), origin["created_at"]),
        )
        return event_id

    def personal_key(self, key: str) -> str:
        account = AUDIT_ACCOUNT.get()
        return f"{key}:{account}" if account and SHARED_PROJECT.get() else key

    def entity(
        self, db: sqlite3.Connection, entity_id: str, model: type[T] | None = None, kind: str | None = None
    ) -> tuple[T | dict, int]:
        row = db.execute(
            "SELECT data,version,kind,record_id FROM entities WHERE id=?", (entity_id,)
        ).fetchone()
        if row is None or (kind and row[2] != kind):
            fail("NOT_FOUND", "The requested item does not exist.", 404)
        # Read the immutable authority, not only the mutable query projection.
        value = self.load(db, row[3], model)
        if json_bytes(value).decode() != row[0]:
            fail("INTEGRITY_CHECK_FAILED", "An entity projection does not match its retained revision.", 500)
        return value, row[1]

    def put_entity(
        self,
        db: sqlite3.Connection,
        entity_id: str,
        kind: str,
        value: BaseModel | dict,
        expected_version: int,
        project_id: str | None = None,
    ) -> int:
        current = db.execute("SELECT version,kind FROM entities WHERE id=?", (entity_id,)).fetchone()
        if (current[0] if current else 0) != expected_version or (current and current[1] != kind):
            fail("REVISION_CONFLICT", "This item changed since it was opened.", 409)
        version = expected_version + 1
        snapshot_id = identity("state_")
        self.record(db, snapshot_id, kind, value)
        db.execute(
            "INSERT INTO entities VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
            "version=excluded.version,record_id=excluded.record_id,data=excluded.data,updated_at=excluded.updated_at",
            (entity_id, kind, project_id, version, snapshot_id, json_bytes(value).decode(), now()),
        )
        self.event(db, entity_id, kind + ".saved", {"version": version, "record_id": snapshot_id})
        return version

    def entities(self, db: sqlite3.Connection, kind: str, project_id: str | None = None) -> list[dict]:
        sql, args = "SELECT id,version,data FROM entities WHERE kind=?", [kind]
        if project_id is not None:
            sql += " AND project_id=?"
            args.append(project_id)
        sql += " ORDER BY updated_at DESC,id"
        return [{**json.loads(row[2]), "entity_version": row[1]} for row in db.execute(sql, args)]

    def operation(self, db: sqlite3.Connection, key: str, payload: BaseModel | dict) -> dict | list | None:
        row = db.execute(
            "SELECT payload_hash,result_ref FROM operations WHERE idempotency_key=?", (key,)
        ).fetchone()
        if not row:
            return None
        if row[0] != digest(json_bytes(payload)):
            fail("IDEMPOTENCY_CONFLICT", "This operation ID was already used with different input.", 409)
        return self.document(db, row[1])

    def finish_operation(
        self,
        db: sqlite3.Connection,
        key: str,
        payload: BaseModel | dict,
        result: dict | list,
        *,
        share: bool = False,
        project_id: str | None = None,
    ):
        ref = self.artifact(db, result, share=share)
        db.execute("INSERT INTO operations VALUES(?,?,?,?)", (key, digest(json_bytes(payload)), ref, now()))
        project_id = project_id or SHARED_PROJECT.get()
        if project_id is None and (resolve := OPERATION_PROJECT.get()):
            project_id = resolve(db)
        if project_id:
            self.record(db, operation_scope_id(key), "operation_scope", {"project_id": project_id})

    def setting(self, db: sqlite3.Connection, scope: str, key: str, default=None):
        row = db.execute("SELECT data,version FROM settings WHERE scope=? AND key=?", (scope, key)).fetchone()
        return (json.loads(row[0]), row[1]) if row else (default, 0)

    def save_setting(
        self, db: sqlite3.Connection, scope: str, key: str, data: dict | list, expected_version: int
    ) -> int:
        _, version = self.setting(db, scope, key)
        if version != expected_version:
            fail("REVISION_CONFLICT", "Settings changed in another window.", 409)
        record_id = identity("pref_")
        self.record(
            db, record_id, "settings", {"schema_version": 1, "scope": scope, "key": key, "data": data}
        )
        db.execute(
            "INSERT INTO settings VALUES(?,?,?,?,?) ON CONFLICT(scope,key) DO UPDATE SET "
            "version=excluded.version,data=excluded.data,record_id=excluded.record_id",
            (scope, key, version + 1, json_bytes(data).decode(), record_id),
        )
        return version + 1
