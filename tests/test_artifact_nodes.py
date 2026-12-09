"""Shared JSON pieces in schema-2 libraries: byte-exact reads, unchanged hashes, audited storage."""

import hashlib
import json
import random
import sqlite3

import pytest

from kanava import artifact_nodes, storage
from kanava.artifact_nodes import THRESHOLD
from kanava.backups import audit_database
from kanava.errors import KanavaError
from kanava.file_backups import FORMAT_SHARED, export_library, restore_library
from kanava.git_checkpoints import load_manifest
from kanava.integrity import digest, json_bytes
from kanava.storage import Repository


@pytest.fixture(autouse=True)
def empty_cache():
    """Node bytes are cached per process by hash; each test starts from the database."""
    with artifact_nodes._cache.lock:
        artifact_nodes._cache.items.clear()
        artifact_nodes._cache.used = 0


@pytest.fixture
def repo(tmp_path):
    repository = Repository(tmp_path / "library", schema=2)
    with repository.transaction() as db:
        db.execute("INSERT INTO metadata VALUES('library_id','library_test')")
    return repository


def store(repo, value, media_type=None, share=True):
    with repo.transaction() as db:
        return repo.artifact(db, value, media_type, share=share)


def read(repo, ref):
    with repo.connection() as db:
        return repo.content(db, ref)


def stored_row(repo, ref):
    with repo.connection() as db:
        return bytes(db.execute("SELECT content FROM artifacts WHERE hash=?", (ref,)).fetchone()[0])


def node_count(repo):
    with repo.connection() as db:
        return db.execute("SELECT count(*) FROM artifact_nodes").fetchone()[0]


def damage(repo, *statements):
    """Simulate damaged storage: bypass the immutable-history triggers, then restore them."""
    db = sqlite3.connect(repo.path, isolation_level=None)
    for action in ("UPDATE", "DELETE"):
        db.execute(f"DROP TRIGGER immutable_artifact_nodes_{action}")
    for sql, args in statements:
        db.execute(sql, args)
    db.close()
    Repository(repo.directory)


def random_json(rng, depth=0):
    kind = rng.choice(["str", "int", "float", "bool", "null"] + (["list", "dict"] * 3 if depth < 5 else []))
    if kind == "str":
        alphabet = "ab z\"\\/\n\t\x01\x1f \u0000ཀཁགང་།é😀𝄞"
        return "".join(rng.choice(alphabet) for _ in range(rng.choice([0, 1, 7, 60, 400, 900])))
    if kind == "int":
        return rng.choice([0, -1, 7, 2**53 + 1, -(10**30)])
    if kind == "float":
        return rng.choice([0.0, -0.0, 1.5, 1e-7, 1e300, 3.141592653589793, -2.5e-12])
    if kind == "bool":
        return rng.random() < 0.5
    if kind == "null":
        return None
    if kind == "list":
        return [random_json(rng, depth + 1) for _ in range(rng.randrange(6))]
    return {
        rng.choice(["a", "B", "ཀ", "😀", '"q"', "key "]) + str(i): random_json(rng, depth + 1)
        for i in range(rng.randrange(6))
    }


def test_shared_artifacts_read_back_byte_exact_with_unchanged_hashes(repo):
    rng = random.Random(20261204)
    piece = {"source": "བོད་ཡིག་" * 40, "nested": random_json(rng)}
    for index in range(250):
        value = {"index": index, "document": random_json(rng), "repeated": piece}
        ref = store(repo, value)
        assert ref == digest(json_bytes(value))
        assert read(repo, ref) == json_bytes(value)
        assert store(repo, value) == ref
        assert stored_row(repo, ref) == b""


def test_threshold_decides_what_is_shared(repo):
    for length, expect_shared in [(THRESHOLD - 1, False), (THRESHOLD, True)]:
        value = {"t": "x" * (length - len(b'{"t":""}'))}
        assert len(json_bytes(value)) == length
        ref = store(repo, value)
        assert (stored_row(repo, ref) == b"") is expect_shared
        assert read(repo, ref) == json_bytes(value)


def test_repeated_pieces_are_stored_once(repo):
    source = {"source_text": "བོད་ཡིག་" * 2000, "segments": [{"id": i, "text": "ཆོས། " * 40} for i in range(50)]}
    store(repo, {"whole_source": source, "target_segment": 1})
    with repo.connection() as db:
        first = db.execute("SELECT count(*), sum(length(body)) FROM artifact_nodes").fetchone()
    store(repo, {"whole_source": source, "target_segment": 2})
    with repo.connection() as db:
        second = db.execute("SELECT count(*), sum(length(body)) FROM artifact_nodes").fetchone()
    assert second[0] == first[0] + 1  # only the new root
    assert second[1] - first[1] < 200
    assert len(json_bytes(source)) > 50_000


def test_compact_json_in_insertion_order_is_shared_exactly(repo):
    shared = {"glossary": [{"term": f"ཆོས{i}", "english": "dharma " * 20} for i in range(20)]}
    data = b'{"shared":' + json_bytes(shared) + b',"context":{"segment":3}}'
    ref = store(repo, data, "application/json")
    assert stored_row(repo, ref) == b""
    assert read(repo, ref) == data


def test_other_content_stays_raw(repo, tmp_path):
    big = {"items": [{"text": "ཀ" * 100, "n": i} for i in range(20)]}
    cases = [
        (json.dumps(big, indent=2, ensure_ascii=False).encode(), "application/json", True),
        (b"{" + b"x" * 1000, "application/json", True),
        (json_bytes(big), "text/plain; charset=utf-8", True),
        (json_bytes({**big, "unshared": True}), "application/json", False),
        (json.dumps({"n": float("nan"), "pad": "x" * 600}).encode(), "application/json", True),
    ]
    before = node_count(repo)
    for data, media, share in cases:
        ref = store(repo, data, media, share)
        assert stored_row(repo, ref) == data
        assert read(repo, ref) == data
    assert node_count(repo) == before
    old = Repository(tmp_path / "schema1", schema=1)
    ref = store(old, big)
    assert stored_row(old, ref) == json_bytes(big)


def test_repeat_unshared_write_of_shared_bytes_is_accepted(repo):
    value = {"context": "ཀ" * 400}
    ref = store(repo, value)
    assert store(repo, value, share=False) == ref
    assert stored_row(repo, ref) == b""


def test_records_and_events_always_stay_raw(repo):
    value = {"schema_version": 1, "body": "བོད་" * 300}
    with repo.transaction() as db:
        ref = repo.record(db, "record_raw", "test", value)
    assert stored_row(repo, ref) == json_bytes(value)
    shared = {"schema_version": 1, "body": "ཆོས་" * 300}
    store(repo, shared)
    with pytest.raises(KanavaError) as error, repo.transaction() as db:
        repo.record(db, "record_shared", "test", shared)
    assert error.value.code == "ARTIFACT_SHARED"


def test_damaged_nodes_fail_reads(repo):
    value = {"whole_source": {"text": "ཀ" * 2000}, "pair": {"english": "x" * 900}}
    ref = store(repo, value)
    with repo.connection() as db:
        child = db.execute(
            "SELECT hash FROM artifact_nodes WHERE hash!=? ORDER BY size LIMIT 1", (ref,)
        ).fetchone()[0]
        body = bytearray(db.execute("SELECT body FROM artifact_nodes WHERE hash=?", (child,)).fetchone()[0])
    body[-2] ^= 1
    looped = bytes((artifact_nodes.VERSION, artifact_nodes.CHILD)) + bytes.fromhex(ref)
    for statement in [
        ("UPDATE artifact_nodes SET body=? WHERE hash=?", (bytes(body), child)),
        ("DELETE FROM artifact_nodes WHERE hash=?", (child,)),
        ("UPDATE artifact_nodes SET body=? WHERE hash=?", (looped, ref)),
    ]:
        damage(repo, statement)
        with pytest.raises(KanavaError) as error:
            read(repo, ref)
        assert (error.value.code, error.value.status) == ("INTEGRITY_CHECK_FAILED", 500)


def test_nodes_are_immutable(repo):
    store(repo, {"context": "ཀ" * 400})
    with repo.connection() as db:
        for statement in ("UPDATE artifact_nodes SET size=0", "DELETE FROM artifact_nodes"):
            with pytest.raises(sqlite3.DatabaseError, match="immutable history"):
                db.execute(statement)


def test_artifact_size_without_reading(repo):
    raw, shared = {"n": 1}, {"context": "ཀ" * 400}
    with repo.transaction() as db:
        refs = [repo.artifact(db, raw), repo.artifact(db, shared, share=True)]
        assert [artifact_nodes.artifact_size(db, ref) for ref in refs] == [
            len(json_bytes(raw)),
            len(json_bytes(shared)),
        ]
        assert artifact_nodes.artifact_size(db, "0" * 64) is None


def test_schema_versions(tmp_path):
    repository = Repository(tmp_path / "two", schema=2)
    assert Repository(tmp_path / "two").schema == 2
    with pytest.raises(KanavaError) as error:
        Repository(tmp_path / "two", schema=1)
    assert (error.value.code, error.value.status) == ("LIBRARY_SCHEMA_UNSUPPORTED", 409)
    with repository.connection() as db:
        db.execute("UPDATE metadata SET value='3' WHERE key='schema_version'")
    with pytest.raises(KanavaError) as error:
        Repository(tmp_path / "two")
    assert (error.value.code, error.value.status) == ("LIBRARY_SCHEMA_UNSUPPORTED", 409)
    default = Repository(tmp_path / "default")
    assert default.schema == storage.SCHEMA_VERSION
    with default.connection() as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert ("artifact_nodes" in tables) is (default.schema == 2)


def test_audit_accepts_shared_storage_and_rejects_damage(repo):
    source = {"text": "བོད་" * 1000}
    refs = [store(repo, {"whole_source": source, "n": n}) for n in range(3)]
    with repo.transaction() as db:
        repo.record(db, "record_1", "test", {"schema_version": 1, "context_ref": refs[0]})
    audit = audit_database(repo.path)
    assert audit["schema_version"] == 2
    assert audit["counts"]["artifact_nodes"] == node_count(repo)

    with repo.connection() as db:
        db.execute(
            "INSERT INTO artifact_nodes VALUES(?,?,?)",
            ("f" * 64, 3, bytes((artifact_nodes.VERSION, artifact_nodes.LITERAL, 3)) + b"abc"),
        )
    with pytest.raises(KanavaError, match="belongs to no artifact"):
        audit_database(repo.path)
    damage(repo, ("DELETE FROM artifact_nodes WHERE hash=?", ("f" * 64,)))
    audit_database(repo.path)
    with repo.connection() as db:
        db.execute("INSERT INTO records VALUES('record_2','test',?,'2026-12-04T00:00:00Z')", (refs[1],))
    with pytest.raises(KanavaError, match="a record is stored as shared nodes"):
        audit_database(repo.path)


def test_audit_rejects_a_missing_node(repo):
    ref = store(repo, {"whole_source": {"text": "བོད་" * 1000}})
    damage(repo, ("DELETE FROM artifact_nodes WHERE hash=?", (ref,)))
    with pytest.raises(KanavaError, match="failed its SHA-256 check"):
        audit_database(repo.path)


def test_files2_checkpoint_round_trip_keeps_shared_storage(repo, tmp_path):
    values = [{"whole_source": {"text": "བོད་" * 1000}, "n": n} for n in range(3)]
    refs = [store(repo, value) for value in values]
    empty = store(repo, b"", share=False)
    with repo.transaction() as db:
        repo.record(db, "record_1", "test", {"schema_version": 1, "context_ref": refs[0]})
    checkpoint = tmp_path / "checkpoint"
    export_library(repo.directory, checkpoint)
    manifest = load_manifest(checkpoint)
    assert (manifest["format"], manifest["schema_version"]) == (FORMAT_SHARED, 2)
    assert not any((checkpoint / "artifacts").rglob(refs[0] + ".*"))
    assert len(list((checkpoint / "nodes").rglob("*.bin"))) == node_count(repo)
    restore_library(checkpoint, tmp_path / "restored")
    restored = Repository(tmp_path / "restored")
    assert restored.schema == 2 and node_count(restored) == node_count(repo)
    for ref, value in zip(refs, values, strict=True):
        assert stored_row(restored, ref) == b""
        assert read(restored, ref) == json_bytes(value)
    assert read(restored, empty) == b""


def test_files2_restore_rejects_a_missing_piece(repo, tmp_path):
    store(repo, {"whole_source": {"text": "བོད་" * 1000}})
    checkpoint = tmp_path / "checkpoint"
    export_library(repo.directory, checkpoint)
    manifest = load_manifest(checkpoint)
    node = next(name for name in manifest["files"] if name.startswith("nodes/"))
    (checkpoint / node).unlink()
    with pytest.raises(KanavaError) as error:
        restore_library(checkpoint, tmp_path / "restored")
    assert error.value.code == "BACKUP_INTEGRITY"
    assert not (tmp_path / "restored").exists()


@pytest.fixture
def schema2(monkeypatch):
    monkeypatch.setattr(storage, "SCHEMA_VERSION", 2)


def test_translation_input_is_shared_and_the_workflow_reads_it_exactly(schema2, work, segmented):
    from conftest import response_for, retain_execution

    w, _, _, translations = work
    assert w.repo.schema == 2
    request = translations.prepare(
        [e["translation_edition_id"] for e in segmented["editions"]], 1, "request_shared"
    )
    with w.repo.connection() as db:
        row = db.execute(
            "SELECT content FROM artifacts WHERE hash=?", (request.context_snapshot_ref,)
        ).fetchone()
        context = w.repo.content(db, request.context_snapshot_ref)
    assert bytes(row[0]) == b"" and digest(context) == request.context_snapshot_ref
    assert "ཆོས།".encode() in context
    response = response_for(request)
    result = translations.commit(request.request_id, retain_execution(w, request, response), response)
    assert result["kind"] == "accepted" and len(result["revisions"]) == 2


def test_audit_checks_every_node_itself_even_with_a_warm_cache(repo):
    text = "ཀཁགང" * 500 + "audit"
    ref = store(repo, {"whole_source": {"text": text}, "n": 1})
    assert json.loads(read(repo, ref))["n"] == 1  # the process cache now holds every piece
    key = hashlib.sha256(json.dumps(text, ensure_ascii=False).encode()).hexdigest()
    with repo.connection() as db:
        body = bytes(db.execute("SELECT body FROM artifact_nodes WHERE hash=?", (key,)).fetchone()[0])
    damaged = body.replace("ཀ".encode(), "ཁ".encode(), 1)
    assert damaged != body and len(damaged) == len(body)
    damage(repo, ("UPDATE artifact_nodes SET body=? WHERE hash=?", (damaged, key)))
    assert json.loads(read(repo, ref))["n"] == 1  # reads are still served exactly from verified pieces
    with pytest.raises(KanavaError, match="failed its SHA-256 check"):
        audit_database(repo.path)


def test_audit_rejects_nodes_that_only_reference_each_other(repo):
    store(repo, {"whole_source": {"text": "བོད་" * 1000}})
    a, b = "a" * 64, "b" * 64
    with repo.connection() as db:
        for key, other in ((a, b), (b, a)):
            db.execute(
                "INSERT INTO artifact_nodes VALUES(?,?,?)",
                (key, 3, bytes((artifact_nodes.VERSION, artifact_nodes.CHILD)) + bytes.fromhex(other)),
            )
    with pytest.raises(KanavaError, match="belongs to no artifact"):
        audit_database(repo.path)


def test_verifier_recomputes_pieces_it_cannot_keep(repo):
    refs = [store(repo, {"whole_source": {"text": "བོད་" * 1000}, "n": n}) for n in range(3)]
    with repo.connection() as db:
        nodes = artifact_nodes.Verifier(db, capacity=1)
        assert all(nodes.artifact(ref) for ref in refs) and not nodes.artifact(digest(b"x"))
        nodes.finish()


def test_only_pieces_matching_their_own_hash_are_cached(repo, tmp_path):
    text = "ཀ" * 400 + "ཁ" * 400
    piece = json.dumps(text, ensure_ascii=False).encode()
    child = hashlib.sha256(piece).digest()
    ref = store(repo, {"a": text})

    def literal(data):
        return bytes((artifact_nodes.LITERAL,)) + artifact_nodes._uvarint(len(data)) + data

    # Root and child altered together: the artifact still reassembles exactly, the child does not.
    root_body = (
        bytes((artifact_nodes.VERSION,))
        + literal(b'{"a":"')
        + bytes((artifact_nodes.CHILD,))
        + child
        + literal(b"}")
    )
    damage(
        repo,
        ("UPDATE artifact_nodes SET body=? WHERE hash=?", (root_body, ref)),
        (
            "UPDATE artifact_nodes SET body=?,size=? WHERE hash=?",
            (bytes((artifact_nodes.VERSION,)) + literal(piece[1:]), len(piece) - 1, child.hex()),
        ),
    )
    assert read(repo, ref) == json_bytes({"a": text})
    other = Repository(tmp_path / "other", schema=2)
    other_ref = store(other, {"b": text})
    assert read(other, other_ref) == json_bytes({"b": text})


def test_audit_requires_hashes_spelled_as_kanava_writes_them(repo):
    ref = store(repo, {"whole_source": {"text": "བོད་" * 1000}})
    with repo.connection() as db:
        db.execute(
            "INSERT INTO artifacts(hash,content,media_type,created_at) VALUES(?,?,?,?)",
            (ref.upper(), b"", "application/json", "2026-12-04T00:00:00Z"),
        )
    with pytest.raises(KanavaError, match="failed its SHA-256 check"):
        audit_database(repo.path)

    other = Repository(repo.directory.parent / "other", schema=2)
    with other.transaction() as db:
        db.execute("INSERT INTO metadata VALUES('library_id','library_other')")
    ref = store(other, {"whole_source": {"text": "ཆོས་" * 1000}})
    with other.connection() as db:
        child = db.execute("SELECT hash FROM artifact_nodes WHERE hash<>? LIMIT 1", (ref,)).fetchone()[0]
        db.execute(
            "INSERT INTO artifact_nodes VALUES(?,?,?)",
            (child.upper(), 3, bytes((artifact_nodes.VERSION, artifact_nodes.LITERAL, 3)) + b"abc"),
        )
    with pytest.raises(KanavaError, match="hash is malformed"):
        audit_database(other.path)


def test_audit_limits_depth_however_pieces_were_reached(repo, monkeypatch):
    inner = {"x": {"y": {"z": "ཀ" * 300}}}  # four levels of nodes: the string and three objects
    data = json_bytes(inner)
    inner_ref = store(repo, inner)

    def literal(piece):
        return bytes((artifact_nodes.LITERAL,)) + artifact_nodes._uvarint(len(piece)) + piece

    outer = b'{"w":' + data + b"}"  # a fifth level, written by hand: the encoder would refuse it
    outer_ref = digest(outer)
    body = (
        bytes((artifact_nodes.VERSION,))
        + literal(b'{"w":')
        + bytes((artifact_nodes.CHILD,))
        + bytes.fromhex(inner_ref)
        + literal(b"}")
    )
    with repo.connection() as db:
        db.execute("INSERT INTO artifact_nodes VALUES(?,?,?)", (outer_ref, len(outer), body))
        db.execute(
            "INSERT INTO artifacts(hash,content,media_type,created_at) VALUES(?,?,?,?)",
            (outer_ref, b"", "application/json", "2026-12-04T00:00:00Z"),
        )
    audit_database(repo.path)
    monkeypatch.setattr(artifact_nodes, "MAX_DEPTH", 3)
    with repo.connection() as db:
        verifier = artifact_nodes.Verifier(db)
        assert verifier.artifact(inner_ref)  # populate memo before checking the deeper artifact
        with pytest.raises(artifact_nodes.DamagedNode, match="node references are too deep"):
            verifier.artifact(outer_ref)
    with pytest.raises(KanavaError, match="failed its SHA-256 check"):
        audit_database(repo.path)
    with pytest.raises(KanavaError):
        read(repo, outer_ref)  # a read from the database refuses it too


# Review follow-up for #233 (#234).
def _insert_node(repo, key: bytes, size: int, body: bytes):
    with repo.transaction() as db:
        db.execute("INSERT INTO artifact_nodes VALUES(?,?,?)", (key.hex(), size, body))


def test_a_node_never_assembles_more_than_it_declares(repo):
    """A small damaged snapshot cannot make an audit or a read assemble more bytes than a node declares."""
    import tracemalloc

    piece = b"a" * 1_000_000
    child = hashlib.sha256(piece).digest()
    _insert_node(repo, child, len(piece), bytes((1, 0)) + artifact_nodes._uvarint(len(piece)) + piece)
    root = hashlib.sha256(b"root").digest()
    _insert_node(repo, root, 10, bytes((1,)) + (bytes((1,)) + child) * 200)
    with repo.connection() as db:
        db.execute("BEGIN")
        tracemalloc.start()
        try:
            with pytest.raises(artifact_nodes.DamagedNode, match="beyond its declared size"):
                artifact_nodes.Verifier(db).artifact(root.hex())
            with pytest.raises(artifact_nodes.DamagedNode, match="beyond its declared size"):
                artifact_nodes.expand(db, root.hex())
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    assert peak < 20 * 1024**2


def test_a_node_declaring_more_than_any_stored_value_is_damaged(repo):
    root = hashlib.sha256(b"huge").digest()
    _insert_node(repo, root, artifact_nodes.MAX_NODE_BYTES + 1, bytes((1, 0, 1)) + b"a")
    with repo.connection() as db:
        with pytest.raises(artifact_nodes.DamagedNode, match="declared size is out of range"):
            artifact_nodes.Verifier(db).artifact(root.hex())


def test_audit_checks_the_metadata_table_before_reading_it(repo):
    """A view standing in for `metadata` is a schema error, found before anything queries it."""
    db = sqlite3.connect(repo.path, isolation_level=None)
    db.execute("ALTER TABLE metadata RENAME TO metadata_kept")
    db.execute("CREATE VIEW metadata AS SELECT key, value FROM table_that_is_missing")
    db.close()
    with pytest.raises(KanavaError) as error:
        audit_database(repo.path)
    assert error.value.code == "BACKUP_SCHEMA"


def test_restore_reports_a_schema_version_that_is_not_a_number(repo, tmp_path):
    store(repo, {"whole_source": {"text": "བོད་" * 1000}})
    checkpoint = tmp_path / "checkpoint"
    export_library(repo.directory, checkpoint)
    manifest = load_manifest(checkpoint)
    manifest["schema_version"] = [2]
    (checkpoint / "manifest.json").write_bytes(json_bytes(manifest))
    with pytest.raises(KanavaError) as error:
        restore_library(checkpoint, tmp_path / "restored")
    assert error.value.code == "BACKUP_SCHEMA"


def test_restore_reports_a_piece_named_by_anything_but_a_file_name(repo, tmp_path):
    store(repo, {"whole_source": {"text": "བོད་" * 1000}})
    checkpoint = tmp_path / "checkpoint"
    export_library(repo.directory, checkpoint)
    manifest = load_manifest(checkpoint)
    name = manifest["tables"]["artifact_nodes"]["rows"][0]
    row = json.loads((checkpoint / name).read_bytes())
    row["body_file"] = [row["body_file"]]
    data = json_bytes(row)
    (checkpoint / name).write_bytes(data)
    manifest["files"][name] = {
        **manifest["files"][name],
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    (checkpoint / "manifest.json").write_bytes(json_bytes(manifest))
    with pytest.raises(KanavaError) as error:
        restore_library(checkpoint, tmp_path / "restored")
    assert error.value.code == "BACKUP_INTEGRITY"


def test_an_explicit_schema_zero_is_refused(tmp_path):
    with pytest.raises(KanavaError) as error:
        Repository(tmp_path / "library", schema=0)
    assert (error.value.code, error.value.status) == ("LIBRARY_SCHEMA_UNSUPPORTED", 409)


def test_libraries_created_at_once_keep_the_tables_of_their_recorded_schema(tmp_path):
    import threading

    for attempt in range(12):
        directory, barrier, outcomes = tmp_path / f"library{attempt}", threading.Barrier(2), {}
        # An empty database already in WAL mode: both openers find no recorded version, and only the version
        # races.
        directory.mkdir()
        sqlite3.connect(directory / "kanava.sqlite3").execute("PRAGMA journal_mode=WAL").connection.close()

        def open_at(schema, directory=directory, barrier=barrier, outcomes=outcomes):
            barrier.wait()
            try:
                outcomes[schema] = str(Repository(directory, schema=schema).schema)
            except KanavaError as error:
                outcomes[schema] = error.code

        threads = [threading.Thread(target=open_at, args=(schema,)) for schema in (1, 2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        db = sqlite3.connect(directory / "kanava.sqlite3")
        recorded = db.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()[0]
        nodes = db.execute("SELECT 1 FROM sqlite_master WHERE name='artifact_nodes'").fetchone()
        db.close()
        assert sorted(outcomes.values()) == sorted([recorded, "LIBRARY_SCHEMA_UNSUPPORTED"])
        assert (nodes is not None) == (recorded == "2")


def test_a_damaged_node_already_stored_under_a_hash_is_never_reused(repo):
    value = {"whole_source": {"text": "བོད་" * 1000}}
    data = json_bytes(value)
    nodes, root = artifact_nodes.encode(data), digest(data)
    size, body = nodes[root]
    _insert_node(repo, bytes.fromhex(root), size, body[:-1] + bytes((body[-1] ^ 1,)))
    with pytest.raises(KanavaError) as error:
        store(repo, value)
    assert (error.value.code, error.value.status) == ("INTEGRITY_CHECK_FAILED", 500)
    with repo.connection() as db:
        assert db.execute("SELECT 1 FROM artifacts WHERE hash=?", (root,)).fetchone() is None


# Review follow-up for #249 (#250).
def test_an_artifact_larger_than_any_node_may_declare_stays_whole(repo, monkeypatch):
    """
    The reader refuses a node declaring more than MAX_NODE_BYTES, so the writer never shares such an artifact.
    """
    monkeypatch.setattr(artifact_nodes, "MAX_NODE_BYTES", 4096)
    value = {"pieces": ["ཀ" * 600, "ཁ" * 600, "ག" * 600]}  # each piece fits a node; the whole does not
    ref = store(repo, value)
    assert stored_row(repo, ref) == json_bytes(value) and node_count(repo) == 0
    assert read(repo, ref) == json_bytes(value)
    audit_database(repo.path)


def test_a_child_larger_than_its_parent_has_left_is_refused_before_it_is_read(repo):
    import tracemalloc

    piece = b"a" * 8_000_000
    child = hashlib.sha256(piece).digest()
    _insert_node(repo, child, len(piece), bytes((1, 0)) + artifact_nodes._uvarint(len(piece)) + piece)
    root = hashlib.sha256(b"root").digest()
    _insert_node(repo, root, 10, bytes((1, 1)) + child)
    with repo.connection() as db:
        db.execute("BEGIN")
        tracemalloc.start()
        try:
            with pytest.raises(artifact_nodes.DamagedNode, match="beyond its declared size"):
                artifact_nodes.Verifier(db).artifact(root.hex())
            with pytest.raises(artifact_nodes.DamagedNode, match="beyond its declared size"):
                artifact_nodes.expand(db, root.hex())
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    assert peak < 1024**2


@pytest.mark.parametrize("name", ["metadata", "METADATA"])
def test_a_metadata_view_is_refused_before_any_table_is_made(tmp_path, name):
    directory = tmp_path / "library"
    directory.mkdir()
    db = sqlite3.connect(directory / "kanava.sqlite3")
    db.execute(f"CREATE VIEW {name} AS SELECT 'schema_version' AS key, '2' AS value")
    db.commit()
    db.close()
    with pytest.raises(KanavaError) as error:
        Repository(directory)
    assert (error.value.code, error.value.status) == ("LIBRARY_SCHEMA_UNSUPPORTED", 409)
    db = sqlite3.connect(directory / "kanava.sqlite3")
    assert db.execute("SELECT type,name FROM sqlite_master").fetchall() == [("view", name)]
    db.close()


@pytest.mark.parametrize("schema", [True, 2.0, "2"])
def test_a_schema_that_is_not_an_integer_is_refused(tmp_path, schema):
    with pytest.raises(KanavaError) as error:
        Repository(tmp_path / "library", schema=schema)
    assert (error.value.code, error.value.status) == ("LIBRARY_SCHEMA_UNSUPPORTED", 409)
    assert Repository(tmp_path / "library").schema == storage.SCHEMA_VERSION  # nothing was recorded for it


@pytest.mark.parametrize(
    "insert",
    [
        ("INSERT INTO artifact_nodes VALUES(?,?,?)", "not a node body"),
        ("INSERT INTO artifact_nodes VALUES(?,?,CAST(? AS TEXT))", b"\x01\xff\xfe"),  # not even UTF-8
    ],
)
def test_a_node_body_stored_as_text_is_a_hash_mismatch(repo, insert):
    value = {"whole_source": {"text": "བོད་" * 1000}}
    data = json_bytes(value)
    sql, body = insert
    with repo.transaction() as db:
        db.execute(sql, (digest(data), len(data), body))
    with pytest.raises(KanavaError) as error:
        store(repo, value)
    assert (error.value.code, error.value.status) == ("INTEGRITY_CHECK_FAILED", 500)
    with repo.connection() as db:
        assert db.execute("SELECT 1 FROM artifacts WHERE hash=?", (digest(data),)).fetchone() is None
        with pytest.raises(artifact_nodes.DamagedNode):
            artifact_nodes.Verifier(db).artifact(digest(data))


def test_a_reused_node_never_takes_a_new_artifact_past_the_depth_limit(repo):
    (
        """A stored node verified on its own may already be as deep as reads allow: one more parent would """
        "be too deep."
    )
    piece = "a" * 600
    data = json.dumps(piece).encode()

    def literal(run):
        return bytes((artifact_nodes.LITERAL,)) + artifact_nodes._uvarint(len(run)) + run

    # The piece as a chain of MAX_DEPTH + 1 nodes, each one byte and a reference to the rest: valid, at the
    # limit.
    with repo.transaction() as db:
        for start in range(artifact_nodes.MAX_DEPTH, -1, -1):
            if start == artifact_nodes.MAX_DEPTH:
                body = literal(data[start:])
            else:
                body = (
                    literal(data[start : start + 1])
                    + bytes((artifact_nodes.CHILD,))
                    + hashlib.sha256(data[start + 1 :]).digest()
                )
            db.execute(
                "INSERT INTO artifact_nodes VALUES(?,?,?)",
                (digest(data[start:]), len(data) - start, bytes((artifact_nodes.VERSION,)) + body),
            )
        db.execute(
            "INSERT INTO artifacts VALUES(?,?,?,?)",
            (digest(data), b"", "application/json", "2026-12-04T00:00:00Z"),
        )
    audit_database(repo.path)
    value = {"embeds": piece}
    ref = store(repo, value)
    assert read(repo, ref) == json_bytes(value)
    audit_database(repo.path)


def test_restore_reports_an_artifact_row_without_its_content_file(repo, tmp_path):
    store(repo, {"whole_source": {"text": "བོད་" * 1000}})
    store(repo, {"n": 1})
    checkpoint = tmp_path / "checkpoint"
    export_library(repo.directory, checkpoint)
    manifest = load_manifest(checkpoint)
    for name in manifest["tables"]["artifacts"]["rows"]:
        row = json.loads((checkpoint / name).read_bytes())
        if row["content_file"] is not None:
            break
    del row["content_file"]
    data = json_bytes(row)
    (checkpoint / name).write_bytes(data)
    manifest["files"][name] = {
        **manifest["files"][name],
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
    (checkpoint / "manifest.json").write_bytes(json_bytes(manifest))
    with pytest.raises(KanavaError) as error:
        restore_library(checkpoint, tmp_path / "restored")
    assert error.value.code == "BACKUP_INTEGRITY"
