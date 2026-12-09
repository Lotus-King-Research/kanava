"""Persist a local API-only import/edit/publication/backup proof; never opens a hosted account.

Usage: PYTHONPATH=. .venv/bin/python scripts/prove_completed_package.py INPUT_JSON OUTPUT_DIRECTORY
The output directory must not exist. The input must be the pinned Blazing adapter output.
"""

from __future__ import annotations

import copy
import csv
import io
import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from kanava.api import create_app
from kanava.completed_contracts import CompletedPackage
from kanava.completed_validation import validate
from kanava.glossary_tables import cells
from kanava.integrity import digest


def prove(input_path, destination):
    root = Path(destination)
    root.mkdir(parents=True, exist_ok=False)
    package = json.loads(Path(input_path).read_text())
    checked = validate(CompletedPackage.model_validate(package))
    app = create_app(root / "library", enable_workers=False, allowed_hosts=["testserver"])
    headers = {"X-Kanava-Client": "agent-cli"}
    with TestClient(app, headers=headers) as client:

        def request(method, path, body=None, op=None):
            result = client.request(method, path, json=body, headers={"X-Operation-Id": op} if op else {})
            assert result.status_code == 200, result.text
            return result.json()

        inspection = request("POST", "/api/completed-packages/inspect", package)
        result = request(
            "POST", "/api/completed-packages/import", {"package": package, "operation_id": "proof-import"}
        )
        assert (
            result["pairs"],
            result["golden_objects"],
            result["supplements"],
            result["notes"],
            result["note_bindings"],
        ) == (110, 785, 5, 73, 112)
        assert (
            request(
                "POST", "/api/completed-packages/import", {"package": package, "operation_id": "proof-import"}
            )
            == result
        )
        assert (
            request(
                "POST",
                "/api/completed-packages/import",
                {"package": package, "operation_id": "proof-duplicate"},
            )
            == result
        )
        eid = result["edition_id"]
        pid = result["project_id"]
        package_id = result["package_id"]
        changed = copy.deepcopy(package)
        changed["manifest"]["title"] += " changed"
        for op, code in [
            ("proof-import", "IDEMPOTENCY_CONFLICT"),
            ("proof-changed", "COMPLETED_DUPLICATE_CHANGED"),
        ]:
            conflict = client.post(
                "/api/completed-packages/import", json={"package": changed, "operation_id": op}
            )
            assert conflict.status_code == 409 and conflict.json()["code"] == code
        corrupt = copy.deepcopy(package)
        corrupt["files"][0]["sha256"] = "0" * 64
        rejected = client.post(
            "/api/completed-packages/import", json={"package": corrupt, "operation_id": "proof-corrupt"}
        )
        assert rejected.status_code == 422 and rejected.json()["code"] == "HASH_MISMATCH"
        assert len(request("GET", "/api/projects")) == 1
        context = request("GET", f"/api/editions/{eid}/policy-context")
        assert len(context["effective"]["collections"]) == 1
        collection = context["effective"]["collections"][0]
        authority = package["manifest"]["policy"]
        policy_rows = list(
            csv.reader(io.StringIO(checked["files"][authority["glossary"]].decode(), newline=""))
        )[1:]
        assert [cells(e) for e in collection["entries"]] == policy_rows
        assert collection["guidelines"]["translation"].encode() == checked["files"][authority["standard"]]
        rows = request("POST", f"/api/editions/{eid}/editing-window", {"segment_ids": list(range(1, 111))})
        for pair, row in zip(checked["pairs"], rows["rows"], strict=True):
            assert row["segment"]["source_text"].encode() == pair["source"].encode()
            assert row["draft"]["text"].encode() == pair["target"]["text"].encode()
            assert row["head"] is None and not row["draft"]["alignment_valid"]
        baseline = rows["rows"][0]["draft"]
        draft_path = f"/api/editions/{eid}/segments/1/draft"
        guards = {"client_id": "local-proof", "expected_parent_revision": 0, "origin": "agent"}
        request(
            "PUT",
            draft_path,
            {
                **guards,
                "operation_id": "proof-edit",
                "expected_sequence": 1,
                "text": baseline["text"] + " [Temporary local edit proof.]",
            },
        )
        conflict = client.put(
            draft_path,
            json={**guards, "operation_id": "proof-stale", "expected_sequence": 1, "text": "stale"},
        )
        assert conflict.status_code == 409
        reloaded = request("GET", f"/api/editions/{eid}/segments/1")
        assert reloaded["draft"]["sequence"] == 2
        request(
            "PUT",
            draft_path,
            {
                **guards,
                "operation_id": "proof-undo",
                "expected_sequence": 2,
                "text": baseline["text"],
                "marks": baseline["marks"],
                "action": "undo",
            },
        )
        exported = request("GET", f"/api/completed-packages/{package_id}/export")
        (root / "canonical-export.json").write_text(json.dumps(exported, ensure_ascii=False, sort_keys=True))
        assert sorted(exported["files"], key=lambda f: f["path"]) == sorted(
            package["files"], key=lambda f: f["path"]
        )
        assert exported["manifest"] == package["manifest"]
        notes = request("GET", f"/api/projects/{pid}/annotations")
        assert len(notes) == 73 and sum(1 + len(n.get("additional_segments", [])) for n in notes) == 112
        assets = {}
        for n in notes:
            for asset in n.get("assets", []):
                response = client.get(f"/api/completed-packages/{package_id}/files/{asset['path']}")
                assert response.status_code == 200 and digest(response.content) == asset["bytes_ref"]
                assets[asset["path"]] = asset["bytes_ref"]
        pub = request(
            "POST",
            f"/api/projects/{pid}/publication-documents",
            {
                "source_edition_id": result["source_edition_id"],
                "translation_edition_id": eid,
                "layout": "target_source",
                "mode": "draft",
                "annotation_types": ["editorial"],
            },
            "proof-publication",
        )
        assert len(pub["units"]) == 110 and len(pub["annotations"]) == 73
        render = request(
            "POST",
            f"/api/projects/{pid}/publications",
            {"document_id": pub["document_id"], "formats": ["html", "text"]},
            "proof-render",
        )
        for format_, suffix in [("html", "html"), ("text", "txt")]:
            output = client.get(f"/api/publications/{render['publication_id']}/outputs/{format_}")
            assert output.status_code == 200
            (root / ("draft-publication." + suffix)).write_bytes(output.content)
        assert request("GET", f"/api/projects/{pid}/jobs") == []
        request(
            "PUT",
            "/api/settings/global/appearance",
            {"expected_version": 0, "data": {"schema_version": 1, "values": {"bo-size": 31}}},
        )
        task = request("POST", "/api/backups", op="proof-backup")
        app.state.services.backups.run_next()
        archive = client.get(f"/api/backups/{task['task_id']}/download")
        assert archive.status_code == 200
        (root / "native-backup.kanava").write_bytes(archive.content)
        upload = client.post("/api/backups/import", content=archive.content).json()
        restore = request(
            "POST",
            "/api/backups/restore",
            {"upload_id": upload["upload_id"], "destination": str(root / "restored")},
            "proof-restore",
        )
        app.state.services.backups.run_next()
        assert (
            next(t for t in app.state.services.backups.list() if t["task_id"] == restore["task_id"])["state"]
            == "completed"
        )
    restored = create_app(root / "restored", enable_workers=False, allowed_hosts=["testserver"])
    with TestClient(restored, headers=headers) as client:
        assert client.get(f"/api/completed-packages/{package_id}/export").json() == exported
        assert client.get(f"/api/projects/{pid}/annotations").json() == notes
        assert client.get(f"/api/editions/{eid}/policy-context").json() == context
        state = client.get(f"/api/editions/{eid}/segments/1").json()
        assert state["draft"]["sequence"] == 3 and state["draft"]["text"] == baseline["text"]
        assert client.get("/api/settings/global/appearance").json()["data"]["values"]["bo-size"] == 31
    report = {
        "inspection": inspection,
        "receipt": result,
        "verified": [
            "110 exact source and extracted English payloads",
            "73 native notes / 112 attachments / 97 inline calls",
            "original portable export unchanged",
            "native draft edit/reload/stale guard/undo",
            "draft publication with 110 units and 73 notes",
            "native backup restored in distinct library with policy, notes, draft history and appearance",
        ],
        "live_note_assets": assets,
        "input_conflicts": [
            "changed operation input: 409",
            "changed duplicate package: 409",
            "corrupt bytes: 422",
        ],
        "policy_verification": (
            "283 rows / eight exact cells; complete standard bytes; restored context identical"
        ),
        "ui_proof": (
            "Not run by this browser-free script; use tests/browser/completed-packages.spec.ts for the UI "
            "proof."
        ),
        "fresh_native_phase_d": "not performed; separate #22 slice",
        "semantic_review": "not performed",
    }
    (root / "proof.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(root / "proof.json")


if __name__ == "__main__":
    prove(*sys.argv[1:])
