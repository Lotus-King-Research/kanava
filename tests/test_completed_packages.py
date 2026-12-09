"""Import trust-boundary and native workflow tests; no model execution fixtures."""

import base64
import copy
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kanava.api import create_app
from kanava.completed_contracts import CompletedPackage
from kanava.completed_validation import validate
from kanava.integrity import digest


def file(path, value):
    raw = (
        value
        if isinstance(value, bytes)
        else value.encode()
        if isinstance(value, str)
        else json.dumps(value, ensure_ascii=False).encode()
    )
    return {"path": path, "sha256": digest(raw), "data": base64.b64encode(raw).decode()}


def replace(package, path, transform):
    f = next(f for f in package["files"] if f["path"] == path)
    raw = base64.b64decode(f["data"])
    f.update(file(path, transform(raw)))


@pytest.fixture
def package():
    src = ["བོད།", "ཆོས།"]
    eng = ["*Tibetan.* [N-1](notes.md#n-1)", "Dharma. [N-1](notes.md#n-1)"]
    ids = ["WORK-1", "WORK-2"]
    note = {
        "id": "N-1",
        "pairs": ids,
        "source_edition": "fixed",
        "golden_objects": ["G1", "G2"],
        "exact_tibetan": {"G1": src[0]},
        "printed_pages": [1],
        "category": "uncertainty",
        "problem_and_evidence": "Unresolved reading.",
        "working_treatment": "Preserve.",
        "uncertainty": "Not resolved.",
        "review_action": "External evidence only.",
        "status": "open-review-flag",
    }
    plan = [
        {
            "id": pid,
            "golden": [f"G{i}"],
            "role": "source-title" if i == 1 else "root-main-text",
            "format": "h1" if i == 1 else "verse",
            "source": s,
            "source_sha256": digest(s),
        }
        for i, (pid, s) in enumerate(zip(ids, src, strict=True), 1)
    ]
    source = "---\nschema: paired-text/2\ntext-id: WORK\nedition: fixed\nlanguage: bo\n---\n\n"
    source += "".join(
        f"<!-- pair: {p['id']} | golden: {p['golden'][0]} | role: {p['role']} "
        f"| format: {p['format']} -->\n{p['source']}\n\n"
        for p in plan
    )
    target = (
        "---\nschema: paired-text/2\ntext-id: WORK\nsource-edition: fixed\ntranslation-edition: "
        "working\nlanguage: en\n---\n\n"
    )
    target += "".join(f"<!-- pair: {pid} -->\n{e}\n\n" for pid, e in zip(ids, eng, strict=True))
    coverage = [
        {
            "pair": p["id"],
            "golden": p["golden"],
            "format": p["format"],
            "source_sha256": digest(p["source"]),
            "english_sha256": digest(e),
            "notes": ["N-1"],
        }
        for p, e in zip(plan, eng, strict=True)
    ]
    from kanava.glossary_tables import COLUMNS

    values = {
        "source.md": source,
        "translation.md": target,
        "plan.json": plan,
        "notes.json": [note],
        "notes.md": "# Notes",
        "golden.jsonl": "\n".join(
            json.dumps({"id": f"G{i}", "text": s}, ensure_ascii=False) for i, s in enumerate(src, 1)
        ),
        "coverage.json": coverage,
        "layers.json": {"unresolved_supplements": []},
        "supplements.md": "",
        "glossary.csv": ",".join(COLUMNS) + "\nབོད་,Tibetan,,,,,,Established\n",
        "standard.md": "# Standard\nPreserve uncertainty.\n",
        "context.md": "P1/P2/P3 test context",
        "review.md": "External reviewer evidence.",
    }
    return {
        "manifest": {
            "schema": "kanava-completed/1",
            "profile": "paired-text/2",
            "title": "Completed test work",
            "source_revision": "pinned-test",
            "source": "source.md",
            "translation": "translation.md",
            "plan": "plan.json",
            "golden": "golden.jsonl",
            "coverage": "coverage.json",
            "notes": "notes.json",
            "note_document": "notes.md",
            "historical_notes": [],
            "source_layers": "layers.json",
            "supplements": "supplements.md",
            "evidence": ["review.md"],
            "pair_ids": ids,
            "policy": {
                "name": "Shared policy",
                "revision": "fixed-policy",
                "glossary": "glossary.csv",
                "standard": "standard.md",
                "context": ["context.md"],
            },
        },
        "files": [file(p, v) for p, v in values.items()],
    }


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path / "library", enable_workers=False, allowed_hosts=["testserver"])
    with TestClient(app, headers={"X-Kanava-Client": "agent-cli"}) as client:
        yield client


def imported(client, package, operation="import"):
    r = client.post("/api/completed-packages/import", json={"operation_id": operation, "package": package})
    assert r.status_code == 200, r.text
    return r.json()


def counts(client):
    r = client.app.state.services.workspace.repo
    with r.connection() as db:
        return {
            t: db.execute("SELECT count(*) FROM " + t).fetchone()[0]
            for t in ["entities", "records", "artifacts", "operations", "jobs", "heads", "drafts", "ready"]
        }


def test_atomic_native_import_retry_duplicate_and_conflict(client, package):
    before = counts(client)
    assert client.post("/api/completed-packages/inspect", json=package).json()["valid"]
    assert client.post("/api/completed-packages/validate", json=package).json()["valid"]
    assert counts(client) == before
    result = imported(client, package)
    assert result["pairs"] == 2 and result["notes"] == 1 and result["note_bindings"] == 2
    assert imported(client, package) == result
    assert imported(client, package, "another-operation") == result
    changed = copy.deepcopy(package)
    changed["manifest"]["title"] += "!"
    for op, code in [("import", "IDEMPOTENCY_CONFLICT"), ("new-op", "COMPLETED_DUPLICATE_CHANGED")]:
        response = client.post(
            "/api/completed-packages/import", json={"operation_id": op, "package": changed}
        )
        assert response.status_code == 409 and response.json()["code"] == code
    assert counts(client)["jobs"] == counts(client)["heads"] == counts(client)["ready"] == 0
    project = client.get("/api/projects/" + result["project_id"]).json()
    assert len(project["editions"]) == 1 and project["project"]["author"] == ""
    export = client.get("/api/completed-packages/" + result["package_id"] + "/export").json()
    assert export["manifest"] == package["manifest"]
    assert sorted(export["files"], key=lambda f: f["path"]) == sorted(
        package["files"], key=lambda f: f["path"]
    )
    assert client.post("/api/completed-packages/validate", json=export).status_code == 200


@pytest.mark.parametrize(
    "damage",
    [
        "path",
        "duplicate-file",
        "hash",
        "missing",
        "order",
        "duplicate-id",
        "html",
        "golden",
        "notes",
        "wrapper",
        "multicall",
        "image",
    ],
)
def test_rejects_before_any_write(client, package, damage):
    if damage == "path":
        package["files"][0]["path"] = "../escape"
    elif damage == "duplicate-file":
        package["files"].append(package["files"][0])
    elif damage == "hash":
        package["files"][0]["sha256"] = "0" * 64
    elif damage == "missing":
        package["files"].pop(0)
    elif damage == "order":
        package["manifest"]["pair_ids"].reverse()
    elif damage == "duplicate-id":
        replace(package, "translation.md", lambda b: b.replace(b"WORK-2", b"WORK-1"))
    elif damage == "html":
        replace(package, "translation.md", lambda b: b.replace(b"Dharma.", b"<script>bad</script>"))
    elif damage == "golden":
        replace(package, "golden.jsonl", lambda b: b.replace(b"G2", b"G1"))
    elif damage == "notes":
        replace(package, "notes.json", lambda b: b.replace(b"WORK-2", b"MISSING"))
    elif damage == "wrapper":
        replace(package, "source.md", lambda b: b.replace(b"<!-- pair:", b"## Wrapper\n<!-- pair:", 1))
    elif damage == "multicall":
        replace(package, "translation.md", lambda b: b.replace(b"Dharma.", b"Dharma. [N-1](notes.md#n-1)"))
    elif damage == "image":
        replace(package, "translation.md", lambda b: b.replace(b"Dharma.", b"![image](scan.png)"))
    before = counts(client)
    response = client.post(
        "/api/completed-packages/import", json={"operation_id": "reject", "package": package}
    )
    assert response.status_code == 422, response.text
    assert response.json()["diagnostics"]
    assert counts(client) == before


def test_native_edit_reader_notes_policy_and_final_guard(client, package):
    # Existing inheritance must remain unchanged when a selected-only shared collection is installed.
    existing = client.post(
        "/api/projects", headers={"X-Operation-Id": "existing"}, json={"text": "བོད།"}
    ).json()
    other = existing["editions"][0]["translation_edition_id"]
    original_policy = client.get(f"/api/editions/{other}/policy-context").json()
    result = imported(client, package)
    assert client.get(f"/api/editions/{other}/policy-context").json() == original_policy
    eid, pid = result["edition_id"], result["project_id"]
    for sid in [1, 2]:
        notes = client.get(
            f"/api/projects/{pid}/annotations", params={"edition_id": eid, "segment_id": sid}
        ).json()
        assert len(notes) == 1 and notes[0]["imported_note_id"] == "N-1"
        assert notes[0]["actor"] == "completed-package-import" and notes[0]["body_marks"]
    rows = client.post(f"/api/editions/{eid}/editing-window", json={"segment_ids": [1, 2]}).json()
    assert [r["draft"]["text"] for r in rows["rows"]] == ["Tibetan. ", "Dharma. "]
    assert rows["rows"][0]["draft"]["marks"][0]["kind"] == "italic"
    assert all(r["head"] is None for r in rows["rows"])
    body = {
        "client_id": "test",
        "operation_id": "edit",
        "expected_sequence": 1,
        "expected_parent_revision": 0,
        "text": "Guarded edit.",
    }
    route = f"/api/editions/{eid}/segments/1/draft"
    assert client.put(route, json=body).status_code == 200
    assert client.put(route, json={**body, "operation_id": "stale", "text": "Overwrite"}).status_code == 409
    assert client.get(f"/api/editions/{eid}/segments/1").json()["draft"]["text"] == "Guarded edit."
    publication = {
        "source_edition_id": result["source_edition_id"],
        "translation_edition_id": eid,
        "layout": "target_source",
        "mode": "draft",
        "annotation_types": ["editorial"],
    }
    s = client.app.state.services
    from kanava.contracts import PublicationRequest

    doc = s.publications.capture(pid, PublicationRequest.model_validate(publication), "publication")
    assert doc.units[0].target_text == "Guarded edit." and len(doc.annotations) == 1
    from kanava.errors import KanavaError

    with pytest.raises(KanavaError, match="Final publication"):
        s.publications.capture(
            pid, PublicationRequest.model_validate({**publication, "mode": "final"}), "final"
        )


def test_actual_pinned_blazing_package(client):
    path = os.environ.get("KANAVA_BLAZING_PACKAGE")
    if not path:
        pytest.skip("Set KANAVA_BLAZING_PACKAGE to the pinned adapter output for actual-book proof.")
    package = json.loads(Path(path).read_text())
    checked = validate(CompletedPackage.model_validate(package))
    result = imported(client, package)
    assert (
        result["pairs"],
        result["golden_objects"],
        result["supplements"],
        result["notes"],
        result["note_bindings"],
        result["inline_note_calls"],
    ) == (110, 785, 5, 73, 112, 97)
    assert result["policy_rows"] == 283
    eid = result["edition_id"]
    s = client.app.state.services
    windows = client.post(f"/api/editions/{eid}/editing-window", json={"segment_ids": list(range(1, 111))})
    assert windows.status_code == 200, windows.text
    for row, pair in zip(windows.json()["rows"], checked["pairs"], strict=True):
        assert row["segment"]["source_text"].encode() == pair["source"].encode()
        assert row["draft"]["text"].encode() == pair["target"]["text"].encode()
        assert row["draft"]["marks"] == [{**m, "href": m.get("href")} for m in pair["target"]["marks"]]
        assert row["head"] is None and not row["draft"]["alignment_valid"]
    notes = s.annotations.list(result["project_id"])
    assert len(notes) == 73 and sum(1 + len(n.get("additional_segments", [])) for n in notes) == 112
    with s.workspace.repo.connection() as db:
        for n in notes:
            assert s.workspace.repo.document(db, n["imported_note_ref"]) == next(
                v for v in checked["notes"] if v["id"] == n["imported_note_id"]
            )
        policy = s.policies.effective(db, s.workspace.edition(db, eid))
        assert len(policy["collections"]) == 1
        import csv
        import io

        from kanava.glossary_tables import cells

        authority = package["manifest"]["policy"]
        expected_cells = list(
            csv.reader(io.StringIO(checked["files"][authority["glossary"]].decode(), newline=""))
        )[1:]
        assert [cells(entry) for entry in policy["collections"][0]["entries"]] == expected_cells
        assert (
            policy["collections"][0]["guidelines"]["translation"].encode()
            == checked["files"][authority["standard"]]
        )
        assert (
            digest(checked["files"][authority["glossary"]])
            == "f767cd8af409bc16a6ed41bb086d23d1f204cb6db76c48189c168a9a95401da7"
        )
        assert (
            digest(checked["files"][authority["standard"]])
            == "dba2654f0790ffb3e3c59a71097588a11d18b0122d26a3e46beb82045d0cc32f"
        )
    for n in notes:
        for asset in n.get("assets", []):
            response = client.get(f"/api/completed-packages/{result['package_id']}/files/{asset['path']}")
            assert response.status_code == 200 and digest(response.content) == asset["bytes_ref"]
    assert counts(client)["jobs"] == counts(client)["heads"] == counts(client)["ready"] == 0


def test_backup_restore_keeps_import_drafts_notes_policy_assets_appearance(client, package, tmp_path):
    path = os.environ.get("KANAVA_BLAZING_PACKAGE")
    if path:
        package = json.loads(Path(path).read_text())
    result = imported(client, package)
    client.put(
        "/api/settings/global/appearance",
        json={"expected_version": 0, "data": {"schema_version": 1, "values": {"bo-size": 31}}},
    )
    s = client.app.state.services
    created = client.post("/api/backups", headers={"X-Operation-Id": "backup"}).json()
    s.backups.run_next()
    archive = client.get(f"/api/backups/{created['task_id']}/download")
    assert archive.status_code == 200, archive.text[:100] if archive.status_code != 200 else ""
    incoming = client.post("/api/backups/import", content=archive.content).json()
    destination = tmp_path / "restored"
    restored = client.post(
        "/api/backups/restore",
        headers={"X-Operation-Id": "restore"},
        json={"upload_id": incoming["upload_id"], "destination": str(destination)},
    )
    assert restored.status_code == 200, restored.text
    s.backups.run_next()
    task = next(t for t in s.backups.list() if t["task_id"] == restored.json()["task_id"])
    assert task["state"] == "completed", task
    app = create_app(destination, enable_workers=False, allowed_hosts=["testserver"])
    with TestClient(app, headers={"X-Kanava-Client": "agent-cli"}) as other:
        export = other.get(f"/api/completed-packages/{result['package_id']}/export").json()
        assert sorted(export["files"], key=lambda f: f["path"]) == sorted(
            package["files"], key=lambda f: f["path"]
        )
        assert other.get(f"/api/completed-packages/{result['package_id']}").json() == result
        assert other.get("/api/settings/global/appearance").json()["data"]["values"]["bo-size"] == 31
        for endpoint in [
            f"/api/editions/{result['edition_id']}/policy-context",
            f"/api/projects/{result['project_id']}/annotations",
            f"/api/editions/{result['edition_id']}/segments/1",
        ]:
            assert other.get(endpoint).json() == client.get(endpoint).json()
        assert other.app.state.services.backups.library_id != s.backups.library_id


def test_shared_policy_reused_and_native_note_edits_keep_provenance(client, package):
    one = imported(client, package)
    second = copy.deepcopy(package)
    second["manifest"]["source_revision"] = "another-work-revision"
    two = imported(client, second, "second")
    assert one["policy_id"] == two["policy_id"]
    assert one["project_id"] != two["project_id"]
    note_id = one["note_mappings"][0]["annotation_id"]
    s = client.app.state.services
    original = s.editorial.note(one["project_id"], note_id)
    from kanava.contracts import AnnotationInput, AnnotationSave, PolicyInput

    value = AnnotationInput.model_validate(
        {k: v for k, v in original.items() if k in AnnotationInput.model_fields}
    )
    value.body = "Edited note."
    value.body_marks = []
    edited = s.annotations.save(
        one["project_id"],
        note_id,
        AnnotationSave(operation_id="note-edit", expected_revision=1, annotation=value),
    )
    assert edited["additional_segments"] == [2]
    assert edited["imported_note_ref"] == original["imported_note_ref"]
    assert edited["actor"] == "completed-package-import"
    with s.workspace.repo.connection() as db:
        saved, _ = s.workspace.repo.entity(db, one["policy_id"], kind="policy")
    # Legacy clients omit selection semantics when changing a label.
    request = {k: v for k, v in saved.items() if k in PolicyInput.model_fields and k != "selected_only"}
    request.update(name="Renamed collection", expected_revision=1)
    changed = s.policies.save(one["policy_id"], PolicyInput.model_validate(request), "rename")
    assert changed["policy"]["selected_only"]
    other = create_app(
        s.workspace.repo.directory.parent / "empty-other-library",
        enable_workers=False,
        allowed_hosts=["testserver"],
    )
    with TestClient(other) as isolated:
        assert isolated.get(f"/api/completed-packages/{one['package_id']}/files/source.md").status_code == 404


def test_completed_cli_is_only_an_http_adapter(client, package, tmp_path, monkeypatch, capsys):
    from kanava import agent_cli

    monkeypatch.delenv("KANAVA_TOKEN_FILE", raising=False)
    monkeypatch.delenv("KANAVA_TOKEN", raising=False)
    monkeypatch.setattr(
        agent_cli.httpx, "Client", lambda **kw: TestClient(client.app, base_url="http://testserver")
    )
    path = tmp_path / "package.json"
    path.write_text(json.dumps(package))
    for action in ["inspect", "validate", "import"]:
        args = ["--no-profile", "completed-" + action, "--input", str(path)]
        if action == "import":
            args += ["--operation-id", "cli-import"]
        assert agent_cli.main(args) == 0
        result = json.loads(capsys.readouterr().out)
    output = tmp_path / "export.json"
    package_id = result["package_id"]
    command = ["--no-profile", "completed-export", package_id, "--output", str(output)]

    def interrupt_write(_package, destination, **_kwargs):
        destination.write('{"manifest":')
        destination.flush()
        raise KeyboardInterrupt

    with monkeypatch.context() as interruption:
        interruption.setattr(agent_cli.json, "dump", interrupt_write)
        assert agent_cli.main(command) == 1
        assert json.loads(capsys.readouterr().out)["error"]["code"] == "INTERRUPTED"
    assert not output.exists()

    assert agent_cli.main(command) == 0
    capsys.readouterr()
    exported = client.get(f"/api/completed-packages/{package_id}/export").raise_for_status().json()
    assert json.loads(output.read_text(encoding="utf-8")) == exported
    assert agent_cli.main(command) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "FILE_ERROR"


def test_imported_note_search_and_threads_include_secondary_sites(client, package):
    result = imported(client, package)
    eid, pid = result["edition_id"], result["project_id"]
    index = client.get(
        f"/api/editions/{eid}/reading-index", params={"scope": "annotations", "query": "Unresolved reading."}
    ).json()
    assert [row["segment_id"] for row in index["items"]] == [1, 2]
    for sid in [1, 2]:
        response = client.get(
            f"/api/projects/{pid}/threads", params={"edition_id": eid, "scope": "pair", "segment_id": sid}
        )
        assert response.status_code == 200, response.text
        assert response.json()["total"] == 1
    counts = client.app.state.services.note_threads.counts(eid)["counts"]
    assert counts == [{"segment_id": 1, "total": 1, "open": 1}, {"segment_id": 2, "total": 1, "open": 1}]


def test_native_backup_audit_rejects_missing_package_note_mapping(client, package, tmp_path):
    import sqlite3

    from kanava.backups import audit_database
    from kanava.errors import KanavaError

    result = imported(client, package)
    r = client.app.state.services.workspace.repo
    copy_path = tmp_path / "corrupted.sqlite3"
    with r.connection() as source, sqlite3.connect(copy_path) as target:
        source.backup(target)
    # Entities are mutable projections. Deleting a note must not make its imported identity disappear
    # silently.
    with sqlite3.connect(copy_path) as db:
        db.execute("DELETE FROM entities WHERE id=?", (result["note_mappings"][0]["annotation_id"],))
    with pytest.raises(KanavaError, match="imported native note is missing"):
        audit_database(copy_path)


@pytest.mark.parametrize(
    "damage", ["missing-edition", "control-path", "empty-golden", "underscore", "duplicate-json-key"]
)
def test_unsupported_container_and_markdown_reject_before_writes(client, package, damage):
    if damage == "missing-edition":
        replace(package, "source.md", lambda b: b.replace(b"edition: fixed\n", b""))
    elif damage == "control-path":
        package["files"][0]["path"] = "unsafe\nname"
    elif damage == "empty-golden":
        replace(package, "golden.jsonl", lambda b: b"")
    elif damage == "underscore":
        replace(package, "translation.md", lambda b: b.replace(b"Dharma.", b"_Dharma._"))
    else:
        replace(
            package,
            "notes.json",
            lambda b: b.replace(b'"status":', b'"status":"open-review-flag", "status":'),
        )
    before = counts(client)
    response = client.post(
        "/api/completed-packages/import", json={"operation_id": "unsupported", "package": package}
    )
    assert response.status_code == 422, response.text
    assert counts(client) == before


def test_imported_collection_can_be_explicitly_selected_as_native_glossary(client, package):
    result = imported(client, package)
    existing = client.post(
        "/api/projects", headers={"X-Operation-Id": "choose-existing"}, json={"text": "བོད།"}
    ).json()
    pid = existing["project"]["project_id"]
    eid = existing["editions"][0]["translation_edition_id"]
    r = client.app.state.services.workspace.repo
    # Use the existing settings application operation, with its revision guard.
    response = client.put(
        f"/api/projects/{pid}/glossary",
        headers={"X-Operation-Id": "choose-glossary"},
        json={"collection_id": result["policy_id"], "expected_version": 0},
    )
    assert response.status_code == 200, response.text
    with r.connection() as db:
        context = client.app.state.services.policies.effective(
            db, client.app.state.services.workspace.edition(db, eid)
        )
    assert [c["policy_id"] for c in context["collections"]] == [result["policy_id"]]
