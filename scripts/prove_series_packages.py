"""Supervisor proof of actual prepared packages, using an isolated native library.

Reads only prepared packages. Does not authenticate to or mutate hosted Kanava.
Original source reconstructions use independent book-format checks, not the adapter.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from kanava.api import create_app
from kanava.completed_contracts import CompletedPackage
from kanava.completed_validation import validate


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def originals(package: dict) -> dict[str, bytes]:
    result = {}
    for item in package["files"]:
        raw = base64.b64decode(item["data"], validate=True)
        assert sha(raw) == item["sha256"], item["path"]
        assert item["path"] not in result
        result[item["path"]] = raw
    return result


def mtp_pairs(text: str) -> list[tuple[str, dict, str]]:
    """Independent implementation of the book's explicit blank-line framing."""
    end = text.index("\n---\n", 4)
    body = text[end + 5 :]
    has_notes = "<!-- endnotes -->" in body
    body = body.split("<!-- endnotes -->")[0]
    markers = list(re.finditer(r"^<!-- pair: ([A-Za-z0-9-]+)(.*?) -->$", body, re.M))
    output = []
    for i, marker in enumerate(markers):
        meta = {}
        for part in marker[2].split("|"):
            if part.strip():
                key, value = part.strip().split(":", 1)
                assert key not in meta
                meta[key] = value.strip()
        raw = body[marker.end() : markers[i + 1].start() if i + 1 < len(markers) else len(body)]
        trailer = "\n\n" if i + 1 < len(markers) or has_notes else "\n"
        assert raw.startswith("\n\n") and raw.endswith(trailer)
        output.append((marker[1], meta, raw[2 : -len(trailer)]))
    return output


def independent_source(package: dict, raw: dict[str, bytes]) -> list[tuple[str, str, str]]:
    adapter = package["manifest"]["adapter"]
    if adapter == "tashi-v1":
        source_map = json.loads(raw["paired/SOURCE-MAP.json"])
        rows = source_map["pairs"]
        assert len(rows) == 117 and len(source_map["object_order"]) == 539
        assert [g for p in rows for g in p["golden_ids"]] == source_map["object_order"]
        return [
            (p["pair"], "" if p["pair"] == "BMD-000002" else p["source_projection"], p["format"])
            for p in rows
        ]
    if adapter == "pearls-v1":
        rows = mtp_pairs(raw["paired/source.md"].decode())
        golden = json.loads(raw["golden/reading.json"])["objects"]
        lookup = {p["id"]: p["text"] for p in golden}
        ids = [g for _, meta, _ in rows for g in meta["golden"].split()]
        assert ids == [g["id"] for g in golden] and len(ids) == 2053
        for pid, meta, text in rows:
            assert text == "\n".join(lookup[g] for g in meta["golden"].split()), pid
        authored = []
        for chapter in range(1, 9):
            authored.extend(mtp_pairs(raw[f"translations/chapters/{chapter:02}/translation.md"].decode()))
        aggregate = mtp_pairs(raw["paired/translation.md"].decode())
        assert authored == aggregate, "MTP current authored chapters differ from aggregate"
        assert len(rows) == 674
        assert len(re.findall(rb"^\[\^([^\]]+)\]:", raw["paired/translation.md"], re.M)) == 2597
        return [(pid, text, meta["format"]) for pid, meta, text in rows]
    text = raw["paired/source.md"].decode()
    rows = list(re.finditer(r"^<!-- pair: (DTG-\d{6})(.*?) -->\n(.*?)\n<!-- /pair -->", text, re.M | re.S))
    golden = json.loads(raw["diplomatic/root-tantra-v1/release/reading.json"])["reading_sequence"]
    lookup = {p["id"]: p for p in golden}
    ids, output = [], []
    for marker in rows:
        meta = dict(part.strip().split(": ", 1) for part in marker[2].split("|") if part.strip())
        members = meta["golden"].split()
        assert [lookup[g]["role"] for g in members] == meta["roles"].split()
        assert marker[3] == "\n".join(lookup[g]["text"] for g in members), marker[1]
        ids.extend(members)
        output.append((marker[1], marker[3], meta["format"]))
    assert len(rows) == 2667 and ids == [p["id"] for p in golden] and len(ids) == 5484
    assert [p[0] for p in output] != sorted(p[0] for p in output), "DTG must retain nonnumeric file order"
    assert (
        sha(raw["paired/translation.md"])
        == "aaab16250bfb25a835a32e3ffb79ba8d946e07b2aa3b1ba251b1c1b62f68ae79"
    )
    return output


def request(client, method: str, url: str, **kwargs):
    response = getattr(client, method)(url, **kwargs)
    assert response.status_code == 200, (url, response.status_code, response.text[:1800])
    return response.json()


def prove(inputs: list[Path], destination: Path):
    destination.mkdir(parents=True, exist_ok=False)
    app = create_app(destination / "library", enable_workers=False, allowed_hosts=["testserver"])
    report = {"packages": [], "mode": "isolated local preparation; no hosted import", "human_ready": 0}
    with TestClient(app, headers={"X-Kanava-Client": "agent-cli"}) as client:
        receipts = []
        for input_path in inputs:
            package = json.loads(input_path.read_bytes())
            raw = originals(package)
            expected = independent_source(package, raw)
            checked = validate(CompletedPackage.model_validate(package))
            if package["manifest"]["adapter"] == "root-v1":
                for pair in checked["pairs"]:
                    assert not re.search(r"(?m)^(Earlier notes|Review note):", pair["target"]["text"]), pair[
                        "id"
                    ]
                whitespace = next(pair for pair in checked["pairs"] if pair["id"] == "DTG-002666")
                assert whitespace["source"] == "\n" and whitespace["source_content"]["kind"] in {
                    "empty",
                    "metadata",
                }
            inspected = request(client, "post", "/api/completed-packages/inspect", json=package)
            operation = "prove-series-" + sha(input_path.read_bytes())[:24]
            body = {"operation_id": operation, "package": package}
            result = request(client, "post", "/api/completed-packages/import", json=body)
            assert request(client, "post", "/api/completed-packages/import", json=body) == result
            assert result["pairs"] == len(expected)
            assert [m["pair_id"] for m in result["mappings"]] == [x[0] for x in expected]
            pid, eid = result["project_id"], result["edition_id"]
            project = request(client, "get", f"/api/projects/{pid}")
            assert len(project["editions"]) == 1
            for start in range(0, len(expected), 100):
                window = request(
                    client,
                    "post",
                    f"/api/editions/{eid}/editing-window",
                    json={"segment_ids": list(range(start + 1, min(start + 100, len(expected)) + 1))},
                )
                for row, (pair_id, source, format_), extracted in zip(
                    window["rows"],
                    expected[start : start + 100],
                    checked["pairs"][start : start + 100],
                    strict=True,
                ):
                    assert row["segment"]["source_text"] == source, pair_id
                    assert row["draft"]["text"] == extracted["target"]["text"], pair_id
                    assert row["head"] is None and not row["draft"]["alignment_valid"]
                    assert row["segment"]["type"] == ("verse" if format_ == "verse" else "prose")
            notes = request(client, "get", f"/api/projects/{pid}/annotations")
            assert len(notes) == len(checked["notes"])
            assert sum(
                (1 if n["segment_id"] is not None else 0) + len(n.get("additional_segments", []))
                for n in notes
            ) == sum(len(n["pairs"]) for n in checked["notes"])
            assert all(n["actor"] == "completed-package-import" for n in notes)
            assert not request(client, "get", f"/api/projects/{pid}/jobs")
            exported = request(client, "get", f"/api/completed-packages/{result['package_id']}/export")
            assert originals(exported) == raw
            # An immutable source package is not silently changed by import.
            assert exported["manifest"] == package["manifest"]
            publication = request(
                client,
                "post",
                f"/api/projects/{pid}/publication-documents",
                headers={"X-Operation-Id": operation + "-publication"},
                json={
                    "source_edition_id": result["source_edition_id"],
                    "translation_edition_id": eid,
                    "layout": "target_source",
                    "mode": "draft",
                    "annotation_types": ["editorial"],
                },
            )
            assert len(publication["units"]) == len(expected) and len(publication["annotations"]) == len(
                notes
            )
            (destination / (input_path.stem + "-receipt.json")).write_text(
                json.dumps(result, ensure_ascii=False, indent=2)
            )
            summary = {k: v for k, v in inspected.items() if k != "pairs"}
            summary.update(
                {
                    "title": package["manifest"]["title"],
                    "source_revision": package["manifest"]["source_revision"],
                    "pairs": len(expected),
                    "native_receipt": result["package_id"],
                    "policy_id": result["policy_id"],
                    "filename": input_path.name,
                    "package_bytes": input_path.stat().st_size,
                    "package_sha256": sha(input_path.read_bytes()),
                }
            )
            report["packages"].append(summary)
            receipts.append((result, raw, expected))
            print(
                json.dumps(
                    {
                        "verified": summary["title"],
                        "pairs": len(expected),
                        "notes": len(notes),
                        "bytes": input_path.stat().st_size,
                    }
                ),
                flush=True,
            )
        assert len({r["policy_id"] for r, _, _ in receipts}) == 1, (
            "Expected one reused series glossary/standard"
        )
        task = request(client, "post", "/api/backups", headers={"X-Operation-Id": "series-proof-backup"})
        app.state.services.backups.run_next()
        archive = client.get(f"/api/backups/{task['task_id']}/download")
        assert archive.status_code == 200
        (destination / "series-proof.kanava").write_bytes(archive.content)
        upload = request(client, "post", "/api/backups/import", content=archive.content)
        restore = request(
            client,
            "post",
            "/api/backups/restore",
            headers={"X-Operation-Id": "series-proof-restore"},
            json={"upload_id": upload["upload_id"], "destination": str(destination / "restored")},
        )
        app.state.services.backups.run_next()
        restored_task = next(
            t for t in app.state.services.backups.list() if t["task_id"] == restore["task_id"]
        )
        assert restored_task["state"] == "completed", restored_task
        rebuilt = create_app(destination / "restored", enable_workers=False, allowed_hosts=["testserver"])
        with TestClient(rebuilt, headers={"X-Kanava-Client": "agent-cli"}) as other:
            for result, raw, _expected in receipts:
                assert (
                    originals(request(other, "get", f"/api/completed-packages/{result['package_id']}/export"))
                    == raw
                )
                assert request(other, "get", f"/api/completed-packages/{result['package_id']}") == result
                for suffix in ["annotations"]:
                    route = f"/api/projects/{result['project_id']}/{suffix}"
                    assert request(other, "get", route) == request(client, "get", route)
                route = f"/api/editions/{result['edition_id']}/policy-context"
                assert request(other, "get", route) == request(client, "get", route)
        report["native_backup_restore"] = (
            "passed; distinct empty library; all original files, mappings, notes and effective policies equal"
        )
        report["shared_policy_count"] = 1
    (destination / "verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(destination / "verification.json", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("packages", nargs=3, type=Path)
    args = parser.parse_args()
    prove(args.packages, args.output_dir)
