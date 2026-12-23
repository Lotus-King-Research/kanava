"""Partition a native library for operator-controlled project retirement."""

from __future__ import annotations

import fcntl
import hashlib
import json
import re
import sqlite3
import zipfile
from contextlib import ExitStack, closing
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from . import artifact_nodes, incremental_backups
from .accounts import Accounts
from .backups import audit_database, checkpoint, hash_file
from .contracts import BackupManifest
from .errors import fail
from .integrity import digest, json_bytes
from .server_backups import FORMAT, SERVER_INDEX, contained_backup, library_path
from .storage import IMMUTABLE_TABLES, identity, immutable_trigger, now, operation_scope_id

_PROJECT_LINKS = (
    "project_id",
    "source_edition_id",
    "parent_source_edition_id",
    "selected_source_edition_id",
    "discussion_edition_id",
    "translation_edition_id",
    "parent_edition_id",
    "edition_id",
    "language_version_id",
    "text_version_id",
    "base_text_version_id",
    "active_text_version_id",
    "parent_text_version_id",
    "result_text_version_id",
    "source_version_id",
    "original_import_id",
    "import_id",
    "source_artifact_id",
    "preparation_id",
    "golden_preparation_id",
    "pipeline_run_id",
    "run_id",
    "job_id",
    "request_id",
    "attempt_id",
    "step_id",
    "context_id",
    "session_id",
    "annotation_id",
    "parent_annotation_id",
    "publication_id",
    "document_id",
    "pair_revision_id",
    "proposal_id",
    "source_token_snapshot_id",
    "target_token_snapshot_id",
    "token_snapshot_id",
    "validation_record_id",
    "verification_id",
    "review_event_id",
    "record_id",
)
_RECORD_REFS = (
    "change_record_ref",
    "execution_ref",
    "context_ref",
    "prior_review_ref",
    "reading_ref",
    "previous_record_ref",
)
_GLOBAL_RECORDS = {
    "backup_task",
    "completed_policy",
    "dictionary_catalog",
    "dictionary_resource",
    "dictionary_task",
    "gemini_review_setup",
    "policy_import_source",
}
_PROJECT_ID = re.compile(r"project_[a-f0-9]{32}")


class Membership:
    """Track the project roots associated with each native identity."""

    def __init__(self):
        self.parents = {}

    def root(self, identity):
        while identity in self.parents:
            parent = self.parents[identity]
            if parent in self.parents:
                self.parents[identity] = self.parents[parent]
            identity = parent
        return identity

    def connect(self, identity, links):
        first = self.root(identity)
        for value in links:
            if not isinstance(value, str) or not value:
                continue
            other = self.root(value)
            if first != other:
                self.parents[other] = first


def project_links(kind, data):
    if kind in _GLOBAL_RECORDS:
        return ()
    if kind == "account_recovery":
        return _PROJECT_ID.findall(data.get("key", ""))
    if kind in {"settings", "policy"}:
        value = data.get("scope" if kind == "settings" else "scope_id")
        return (value,) if value not in {"global", "library", "session", None} else ()
    if kind == "completed_package":
        data = data["result"]
    return (
        *(data.get(key) for key in _PROJECT_LINKS),
        *(data.get("edition_ids") or ()),
    )


def classify_projects(db, keep):
    """Find the canonical record and event identities belonging to retired projects."""
    project_ids = {row[0] for row in db.execute("SELECT id FROM entities WHERE kind='project'")}
    if not keep <= project_ids:
        fail("RETIRE_PROJECTS", "A project to retain is absent from the source library.", 409)
    if keep == project_ids:
        return set()
    members = Membership()
    for sql in (
        "SELECT id,project_id,record_id FROM entities WHERE project_id IS NOT NULL",
        "SELECT id,project_id,NULL FROM jobs WHERE project_id IS NOT NULL",
        "SELECT id,edition_id,text_version_id FROM revisions",
        "SELECT record_id,edition_id,NULL FROM drafts",
        "SELECT record_id,text_version_id,NULL FROM manifests",
        "SELECT id,text_version_id,NULL FROM token_index",
        "SELECT proposal_id,edition_id,NULL FROM proposal_state",
    ):
        for record_id, *parents in db.execute(sql):
            members.connect(record_id, parents)
    for record_id, kind, ref, raw in db.execute(
        "SELECT r.id,r.kind,r.artifact_ref,a.content FROM records r JOIN artifacts a ON a.hash=r.artifact_ref"
    ):
        if kind in _GLOBAL_RECORDS:
            continue
        data = json.loads(raw)
        if not isinstance(data, dict):
            fail("RETIRE_RECORD", f"Unsupported {kind} record while planning project retirement.", 409)
        members.connect(record_id, project_links(kind, data))
        if kind not in {"account_recovery", "settings", "policy"}:
            members.connect(record_id, ("artifact:" + ref,))
        for key in _RECORD_REFS:
            if ref_value := data.get(key):
                if isinstance(ref_value, str):
                    members.connect(record_id, ("artifact:" + ref_value,))
    for event_id, entity_id, kind, raw in db.execute(
        "SELECT e.event_id,e.entity_id,e.kind,a.content "
        "FROM events e JOIN artifacts a ON a.hash=e.artifact_ref"
    ):
        data = json.loads(raw)
        if kind == "library.restored":
            continue
        members.connect(event_id, (entity_id, *project_links(kind.removesuffix(".saved"), data)))
    retained = {members.root(project_id) for project_id in keep}
    retired = {members.root(project_id) for project_id in project_ids - keep}
    if retained & retired:
        fail("RETIRE_SHARED_HISTORY", "A retained project and a retired project share scoped history.", 409)
    return {
        identity
        for identity in {*members.parents, *members.parents.values(), *project_ids}
        if members.root(identity) in retired
    }


def strings(value):
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str):
            yield item


def retired_scope(columns):
    return " OR ".join(f"{column} IN (SELECT id FROM retirement_ids)" for column in columns)


def remove_search_entries(db):
    tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table, fts, columns in (
        ("memory_index", "memory_search", ("record_id", "edition_id", "version_id")),
        (
            "memory_document_index",
            "memory_document_search",
            ("project_id", "record_id", "edition_id", "version_id"),
        ),
        ("memory_rank_index", None, ("record_id",)),
        ("memory_versions", None, ("record_id", "edition_id", "version_id")),
    ):
        if table not in tables:
            continue
        conditions = retired_scope(columns)
        if fts in tables:
            db.execute(f"DELETE FROM {fts} WHERE rowid IN (SELECT rowid FROM {table} WHERE {conditions})")
        db.execute(f"DELETE FROM {table} WHERE {conditions}")


def retired_operations(db, identities):
    retired = []
    scoped = {key for (key,) in db.execute("SELECT id FROM records WHERE kind='operation_scope'")}
    for result_ref, key in db.execute("SELECT result_ref,idempotency_key FROM operations"):
        scope = operation_scope_id(key)
        if scope in identities:
            retired.append((key,))
        elif scope not in scoped:
            # Older receipts predate operation_scope records.
            raw = artifact_nodes.read_artifact(db, result_ref)
            if raw is not None and any(value in identities for value in strings(json.loads(raw))):
                retired.append((key,))
    return retired


def unused_artifacts(db, schema):
    """Find artifacts beyond the transitive dependencies of retained rows."""
    roots = set()
    for table, column in (
        ("records", "artifact_ref"),
        ("events", "artifact_ref"),
        ("manifests", "artifact_ref"),
        ("revisions", "policy_ref"),
        ("ready", "policy_ref"),
        ("operations", "result_ref"),
        ("jobs", "result_ref"),
    ):
        roots.update(
            row[0] for row in db.execute(f"SELECT DISTINCT {column} FROM {table} WHERE {column} IS NOT NULL")
        )
    known = {row[0] for row in db.execute("SELECT hash FROM artifacts")}
    retained = set()
    node_roots = set()
    empty_hash = digest(b"")
    while roots:
        ref = roots.pop()
        if ref in retained:
            continue
        payload, mime = db.execute("SELECT content,media_type FROM artifacts WHERE hash=?", (ref,)).fetchone()
        retained.add(ref)
        if not payload and schema == 2 and ref != empty_hash:
            node_roots.add(ref)
        if mime == "application/json":
            raw = payload or artifact_nodes.read_artifact(db, ref)
            roots.update(value for value in strings(json.loads(raw)) if len(value) == 64 and value in known)
    unused = []
    if schema == 2:
        visited = set()
        while node_roots:
            ref = node_roots.pop()
            if ref in visited:
                continue
            visited.add(ref)
            row = db.execute("SELECT body FROM artifact_nodes WHERE hash=?", (ref,)).fetchone()
            if row is None:
                fail("RETIRE_ARTIFACT", "A retained artifact is missing a shared node.", 409)
            node_roots.update(
                child.hex() for kind, child in artifact_nodes.segments(row[0]) if kind == artifact_nodes.CHILD
            )
        unused = [(ref,) for (ref,) in db.execute("SELECT hash FROM artifact_nodes") if ref not in visited]
    return known - retained, unused


@dataclass
class RetirementPlan:
    identities: set[str]
    operations: list[tuple[str]] = field(default_factory=list)
    artifacts: set[str] = field(default_factory=set)
    nodes: list[tuple[str]] = field(default_factory=list)


def trim_library(db, keep, *, plan=None, receipt=None):
    """Rehearse or replay a retirement inside a caller-managed write transaction."""
    rehearsing = plan is None
    plan = plan if plan is not None else RetirementPlan(classify_projects(db, keep))
    ids = plan.identities
    projects = {row[0] for row in db.execute("SELECT id FROM entities WHERE kind='project'")}
    if not ids:
        return {"retired": 0}, plan
    schema = int(db.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()[0])
    record_high = db.execute("SELECT coalesce(max(rowid),0) FROM records").fetchone()[0]
    db.execute("PRAGMA secure_delete=ON")
    db.execute("CREATE TEMP TABLE retirement_ids(id TEXT PRIMARY KEY)")
    db.executemany("INSERT INTO retirement_ids VALUES(?)", ((identity,) for identity in ids))
    immutable = IMMUTABLE_TABLES + (("artifact_nodes",) if schema == 2 else ())
    for table in immutable:
        db.execute(f"DROP TRIGGER immutable_{table}_DELETE")
    remove_search_entries(db)
    if rehearsing:
        plan.operations = retired_operations(db, ids)
    db.executemany("DELETE FROM operations WHERE idempotency_key=?", plan.operations)
    for table, columns in (
        ("ready", ("edition_id", "event_id")),
        ("heads", ("edition_id", "record_id")),
        ("drafts", ("edition_id", "record_id")),
        ("proposal_state", ("edition_id", "proposal_id")),
        ("revisions", ("edition_id", "id")),
        ("token_index", ("text_version_id", "id")),
        ("segments", ("text_version_id",)),
        ("manifests", ("text_version_id", "record_id")),
        ("settings", ("scope", "record_id")),
        ("jobs", ("project_id", "id")),
        ("events", ("event_id", "entity_id")),
        ("entities", ("project_id", "id", "record_id")),
        ("records", ("id",)),
    ):
        db.execute(f"DELETE FROM {table} WHERE {retired_scope(columns)}")
    actual = {row[0] for row in db.execute("SELECT id FROM entities WHERE kind='project'")}
    if actual != keep:
        fail("RETIRE_INVENTORY", "The resulting project inventory differs from the requested set.", 409)
    count = len(projects - keep)
    raw = json_bytes({"retirement_id": receipt, "projects_retired": sorted(projects - keep)})
    ref, stamp = digest(raw), now()
    db.execute("INSERT OR IGNORE INTO artifacts VALUES(?,?,?,?)", (ref, raw, "application/json", stamp))
    db.execute(
        "INSERT INTO records(rowid,id,kind,artifact_ref,created_at) VALUES(?,?,?,?,?)",
        (record_high + 1, identity("retirement_"), "project_retirement", ref, stamp),
    )
    if rehearsing:
        plan.artifacts, plan.nodes = unused_artifacts(db, schema)
    if schema == 2:
        db.executemany("DELETE FROM artifact_nodes WHERE hash=?", plan.nodes)
    db.executemany("DELETE FROM artifacts WHERE hash=?", ((ref,) for ref in plan.artifacts))
    for table in immutable:
        db.execute(immutable_trigger(table, "DELETE"))
    db.execute("DROP TABLE retirement_ids")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        fail("RETIRE_INTEGRITY", "The retired library has an incomplete reference.", 409)
    return {"retired": count, "content_checkpoint": checkpoint(db)}, plan


def recovery_checkpoint(root, point):
    archive = contained_backup(root, root / point["path"])
    if archive.name == incremental_backups.STORE:
        with incremental_backups.connect(archive) as store:
            row = incremental_backups.lookup(store, point["archive_id"])
        if not row or digest(row[0]) != point["archive_sha256"] or row[1] != point["archive_sha256"]:
            fail("RETIRE_RECOVERY", "A pinned native recovery receipt failed verification.", 409)
        manifest = BackupManifest.model_validate(json.loads(row[0])["manifest"])
    else:
        if hash_file(archive) != point["archive_sha256"]:
            fail("RETIRE_RECOVERY", "A pinned native archive differs from its receipt.", 409)
        with zipfile.ZipFile(archive) as bundle:
            manifest = BackupManifest.model_validate_json(bundle.read("manifest.json"))
    if (manifest.archive_id, manifest.library_id, manifest.content_checkpoint) != (
        point["archive_id"],
        point["library_id"],
        point["content_checkpoint"],
    ):
        fail("RETIRE_RECOVERY", "A pinned native archive identifies a different library checkpoint.", 409)
    return manifest.library_id, manifest.content_checkpoint


def project_ids(db):
    return {row[0] for row in db.execute("SELECT id FROM entities WHERE kind='project'")}


def version(db):
    """Include mutable job state and other durable activity without a record revision."""
    activity = hashlib.sha256()
    for sql in (
        "SELECT * FROM jobs ORDER BY id",
        "SELECT coalesce(max(sequence),0) FROM events WHERE kind!='backup_task.saved'",
        "SELECT count(*),coalesce(max(rowid),0) FROM operations",
    ):
        for row in db.execute(sql):
            activity.update(json_bytes(list(row)))
    library_id = db.execute("SELECT value FROM metadata WHERE key='library_id'").fetchone()[0]
    return library_id, checkpoint(db), activity.hexdigest()


def require_inactive(db, removed):
    for (project_id,) in db.execute("SELECT DISTINCT project_id FROM jobs WHERE state='running'"):
        if project_id in removed:
            fail("RETIRE_ACTIVE", "Pause the retiring project's active processing before applying.", 409)


@dataclass
class Rehearsal:
    source: Path
    projects: set[str]
    keep: set[str]
    stamp: tuple[str, int, str]
    plan: RetirementPlan


def rehearse(source, path, keep, recovery):
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as live:
        live.execute("BEGIN")
        before = version(live)
        projects = project_ids(live)
        if before[:2] != recovery:
            fail(
                "RETIRE_RECOVERY",
                "Pin a native backup of the current library checkpoint before retirement.",
                409,
            )
        require_inactive(live, projects - keep)
        with closing(sqlite3.connect(path, isolation_level=None)) as stage:
            live.backup(stage)
            stage.execute("BEGIN IMMEDIATE")
            _, plan = trim_library(stage, keep)
            stage.commit()
    audit_database(path)
    return Rehearsal(source, projects, keep, before, plan)


def apply_rehearsals(rehearsals, receipt, remove_access):
    with ExitStack() as stack:
        connections = []
        for rehearsal in rehearsals:
            db = stack.enter_context(
                closing(sqlite3.connect(rehearsal.source, isolation_level=None, timeout=1))
            )
            db.execute("BEGIN IMMEDIATE")
            if version(db) != rehearsal.stamp or project_ids(db) != rehearsal.projects:
                fail(
                    "RETIRE_CHANGED", "A library changed during rehearsal. Refresh its backup and retry.", 409
                )
            require_inactive(db, rehearsal.projects - rehearsal.keep)
            connections.append((db, rehearsal))
        # All libraries are checked and locked before the first live edit.
        for db, rehearsal in connections:
            trim_library(db, rehearsal.keep, plan=rehearsal.plan, receipt=receipt)
        remove_access()
        for db, _ in connections:
            db.commit()


def already_retired(db, receipt):
    return {
        row[0]
        for row in db.execute(
            "SELECT project.value FROM records r JOIN artifacts a ON a.hash=r.artifact_ref "
            "JOIN json_each(a.content,'$.projects_retired') project "
            "WHERE r.kind='project_retirement' AND json_extract(a.content,'$.retirement_id')=?",
            (receipt,),
        )
    }


def retire_server_projects(root, manifest, keep, expected_count, *, apply=False):
    """Keep the supplied projects and move all other hosted projects to native recovery only."""
    root = root.resolve()
    manifest = contained_backup(root, manifest)
    if manifest.name == SERVER_INDEX:
        fail("RETIRE_RECOVERY", "Use a fixed native recovery manifest outside the rolling checkpoint.", 409)
    raw_index = manifest.read_bytes()
    index = json.loads(raw_index)
    if index.get("format") != FORMAT:
        fail("RETIRE_RECOVERY", "Choose a native hosted recovery manifest.", 409)
    points = {
        library_path(root, account["id"], name) / "kanava.sqlite3": point
        for account in index["accounts"]
        for name, point in account["libraries"].items()
    }
    accounts = Accounts(root)
    inventory, grants = accounts.backup_identities()
    libraries = {
        source
        for account in inventory
        for source in library_path(root, account["id"], "library").parent.glob("*/kanava.sqlite3")
    }
    if libraries != points.keys():
        fail("RETIRE_INVENTORY", "The fixed native manifest differs from the current library inventory.", 409)
    receipt = digest(json_bytes({"backup": digest(raw_index), "keep": sorted(keep), "count": expected_count}))
    by_library = {}
    seen = set()
    completed = set()
    for source in sorted(libraries):
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
            projects = project_ids(db)
            completed.update(already_retired(db, receipt))
        if seen & projects:
            fail("RETIRE_INVENTORY", "A project identity appears in multiple libraries.", 409)
        seen.update(projects)
        by_library[source] = projects
    if seen & completed or len(seen | completed) != expected_count or not keep or not keep <= seen:
        fail("RETIRE_INVENTORY", "The live project inventory differs from the requested retirement.", 409)
    outgoing = (seen | completed) - keep

    def remove_access():
        for grant in grants:
            if grant["project_id"] in outgoing:
                accounts.remove_project_editor(
                    grant["owner_id"],
                    grant["owner_library"],
                    grant["project_id"],
                    grant["member_id"],
                )

    rehearsals = []
    with TemporaryDirectory(prefix="kanava-retirement-") as directory:
        for index, (source, projects) in enumerate(by_library.items()):
            retained = projects & keep
            if retained != projects:
                candidate = Path(directory) / f"library-{index}.sqlite3"
                proof = recovery_checkpoint(root, points[source])
                rehearsal = rehearse(source, candidate, retained, proof)
                if rehearsal.projects != projects:
                    fail("RETIRE_CHANGED", "The project inventory changed during rehearsal.", 409)
                rehearsals.append(rehearsal)
        if apply and outgoing:
            with (root / SERVER_INDEX).with_suffix(".lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    fail("BACKUP_RUNNING", "Retry after the rolling server backup releases its lock.", 409)
                apply_rehearsals(rehearsals, receipt, remove_access)
    return {"state": "completed" if apply else "verified", "kept": len(keep), "retired": len(outgoing)}
