"""Pure completed-package validation, before any native transaction or persistence."""

from __future__ import annotations

import base64
import binascii
import csv
import io
import json
import posixpath
import re
from pathlib import PurePosixPath

from .completed_contracts import CompletedPackage
from .completed_markdown import inline, paired, reject
from .contracts import GlossaryEntry, Guidelines, PolicyInput
from .glossary_tables import COLUMNS, FIELDS
from .integrity import digest, json_bytes, strict_text

MAX_BYTES = 64 * 1024 * 1024


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def safe_path(path):
    if (
        not path
        or any(ord(c) < 32 or ord(c) == 127 for c in path)
        or "\\" in path
        or "\x00" in path
        or ":" in path
        or "%" in path
        or path.startswith("/")
        or any(p in {"", ".", ".."} for p in path.split("/"))
        or str(PurePosixPath(path)) != path
    ):
        reject(path, "Unsafe package path.", "COMPLETED_PATH")
    return path


def decode(package):
    files, total = {}, 0
    for file in package.files:
        safe_path(file.path)
        if file.path in files:
            reject(file.path, "Duplicate file path.", "COMPLETED_PATH")
        if len(file.data) > MAX_BYTES * 4 // 3 + 4:
            reject(file.path, "Package exceeds 64 MiB.", "COMPLETED_SIZE")
        try:
            raw = base64.b64decode(file.data, validate=True)
        except (binascii.Error, ValueError):
            reject(file.path, "Invalid base64.", "COMPLETED_BYTES")
        total += len(raw)
        if total > MAX_BYTES:
            reject(file.path, "Package exceeds 64 MiB.", "COMPLETED_SIZE")
        if digest(raw) != file.sha256:
            reject(file.path, "Original bytes differ from declared SHA-256.", "HASH_MISMATCH")
        files[file.path] = raw
    return files


def validate(package: CompletedPackage):
    if package.manifest.adapter != "blazing-v1":
        from .completed_series import validate_series

        return validate_series(package)
    files = decode(package)
    m = package.manifest

    def raw(path):
        safe_path(path)
        if path not in files:
            reject(path, "Required input is missing.", "COMPLETED_MISSING")
        return files[path]

    def text(path):
        return strict_text(raw(path))

    def document(path):
        try:
            return json.loads(text(path), object_pairs_hook=unique_object)
        except ValueError:
            reject(path, "Invalid JSON.", "COMPLETED_SCHEMA")

    try:
        sm, source = paired(text(m.source), m.source, source=True)
        tm, target = paired(text(m.translation), m.translation, source=False)
        ids = m.pair_ids
        if len(ids) != len(set(ids)) or [p["id"] for p in source] != ids or [p["id"] for p in target] != ids:
            reject("manifest.pair_ids", "Missing, duplicate, or reordered pair IDs.", "COMPLETED_IDS")
        if (
            sm.get("text-id") != tm.get("text-id")
            or sm.get("edition") != tm.get("source-edition")
            or not tm.get("translation-edition")
        ):
            reject(m.translation, "Source edition or work identity mismatch.", "COMPLETED_IDENTITY")
        plan, coverage, notes = document(m.plan), document(m.coverage), document(m.notes)
        if [p["id"] for p in plan] != ids or [p["pair"] for p in coverage] != ids:
            reject(m.plan, "Plan/coverage do not match exact pair order.", "COMPLETED_IDS")
        golden = [
            json.loads(line, object_pairs_hook=unique_object) for line in text(m.golden).splitlines() if line
        ]
        if not golden or any(not isinstance(g.get("text"), str) or not g["text"] for g in golden):
            reject(m.golden, "Image-only or empty golden objects require a different adapter.")
        golden_ids = [g["id"] for g in golden]
        if len(golden_ids) != len(set(golden_ids)):
            reject(m.golden, "Duplicate golden object IDs.", "COMPLETED_IDS")
        lookup = {g["id"]: g for g in golden}
        layers = document(m.source_layers)
        supplements = layers["unresolved_supplements"]
        if len({s["id"] for s in supplements}) != len(supplements) or any(
            s["text"] is not None for s in supplements
        ):
            reject(m.source_layers, "Supplements must retain unique IDs and unresolved null transcription.")
        supplement_map = {s["id"]: s for s in supplements}
        supplement_doc = text(m.supplements)
        assets = {}
        # All live supplemental facsimiles must be present. Archive documents remain exact evidence.
        for s in supplements:
            section = re.search(
                r"^## " + re.escape(s["id"]) + r"\n(.*?)(?=^## |\Z)", supplement_doc, re.M | re.S
            )
            if not section:
                reject(m.supplements, "Missing supplement description.", "COMPLETED_MISSING")
            paths = []
            for link in re.findall(r"\[[^\]]*\]\(([^)]+)\)", section[1]):
                path = posixpath.normpath(posixpath.join(posixpath.dirname(m.supplements), link))
                safe_path(path)
                raw(path)
                if not path.endswith(".png") or not raw(path).startswith(b"\x89PNG\r\n\x1a\n"):
                    reject(path, "Only retained PNG facsimiles are supported.")
                paths.append(path)
            if not paths:
                reject(m.supplements, "An unresolved supplement needs its retained facsimile.")
            assets[s["id"]] = paths
        # Source restorations/annotations have live evidence too, including the Sanskrit title.
        for g in [*golden, *layers.get("annotations", [])]:
            paths = []
            for e in g.get("evidence", []):
                path = e["path"]
                if digest(raw(path)) != e["sha256"]:
                    reject(path, "Source evidence hash mismatch.", "HASH_MISMATCH")
                paths.append(path)
            if paths:
                assets[g["id"]] = paths
        note_ids = [n["id"] for n in notes]
        if len(note_ids) != len(set(note_ids)):
            reject(m.notes, "Duplicate note identities.", "COMPLETED_NOTES")
        note_map = {n["id"]: n for n in notes}
        pairs, seen_golden, seen_supplements, bindings = [], [], [], []
        relative_notes = posixpath.relpath(m.note_document, posixpath.dirname(m.translation))
        raw(m.note_document)
        for s, t, p, c in zip(source, target, plan, coverage, strict=True):
            pid = s["id"]
            fmt = s.get("format")
            if fmt not in {"verse", "prose", "h1", "h2", "h3"}:
                reject(pid, "Missing or unsupported source format.")
            members = [] if s.get("golden") == "none" else s.get("golden", "").split()
            if (
                members != p["golden"]
                or s.get("role") != p["role"]
                or fmt != p["format"]
                or s.get("supplement") != p.get("supplement")
            ):
                reject(pid, "The source passages differ from the plan.", "COMPLETED_MAPPING")
            if members:
                projection = "\n".join(lookup[g]["text"].removesuffix("\n") for g in members)
                seen_golden.extend(members)
            else:
                sid = s.get("supplement")
                if sid not in supplement_map or s["role"] != "unresolved_source_graphic":
                    reject(pid, "golden:none needs an explicitly unresolved supplement.")
                projection = f"⟦{sid}⟧"
                seen_supplements.append(sid)
            if (
                s["markdown"] != projection
                or p["source"] != projection
                or p["source_sha256"] != digest(projection)
            ):
                reject(pid, "Source projection differs from retained objects/plan.", "COMPLETED_MAPPING")
            extracted = inline(t["markdown"], pid, note_ids, relative_notes)
            calls = [n["note_id"] for n in extracted["calls"]]
            if len(calls) != len(set(calls)):
                reject(pid, "Repeated note calls within one pair are unsupported (MTP multi-call).")
            if (
                c["source_sha256"] != digest(projection)
                or c["english_sha256"] != digest(t["markdown"])
                or c["notes"] != calls
                or c["golden"] != members
                or c["format"] != fmt
                or c.get("supplement") != s.get("supplement")
            ):
                reject(pid, "Coverage hashes, structure, or note calls differ.", "COMPLETED_COVERAGE")
            for nid in calls:
                if pid not in note_map[nid]["pairs"]:
                    reject(pid, "Note call lacks the reciprocal note binding.", "COMPLETED_NOTES")
                bindings.append((nid, pid))
            pairs.append({**p, "source_container": s, "target_container": t, "target": extracted})
        if seen_golden != golden_ids or seen_supplements != list(supplement_map):
            reject(
                m.golden,
                "Golden objects/supplements must be covered once in exact order.",
                "COMPLETED_COVERAGE",
            )
        known_fields = {
            "id",
            "pairs",
            "source_edition",
            "golden_objects",
            "exact_tibetan",
            "printed_pages",
            "category",
            "problem_and_evidence",
            "working_treatment",
            "uncertainty",
            "review_action",
            "status",
        }
        for n in notes:
            if set(n) - known_fields or not set(n) >= known_fields - {"review_action"}:
                reject(m.notes, "Unsupported note schema; content would be lost.")
            if (
                not n["pairs"]
                or len(n["pairs"]) != len(set(n["pairs"]))
                or n["source_edition"] != sm["edition"]
            ):
                reject(n["id"], "Invalid note bindings or source edition.", "COMPLETED_NOTES")
            if n["status"] not in {
                "open-review-flag",
                "documented-treatment",
                "reviewed-construction",
                "reviewed-policy-resolved",
                "reviewed-conforming",
                "reviewed-conforming-source-difference",
            }:
                reject(n["id"], "Unknown note disposition; no native completion is inferred.")
            for pid in n["pairs"]:
                if pid not in ids:
                    reject(n["id"], "Missing bound pair.", "COMPLETED_NOTES")
            if any(
                g not in lookup and g not in {a["id"] for a in layers.get("annotations", [])}
                for g in n["golden_objects"]
            ):
                reject(n["id"], "Unknown note source object.", "COMPLETED_NOTES")
        for path in [*m.historical_notes, *m.evidence, *m.local_context]:
            raw(path)
        for path in m.historical_notes:
            historical = document(path)
            if not isinstance(historical, list) or any(
                not isinstance(n, dict) or not n.get("id") for n in historical
            ):
                reject(path, "Invalid historical note inventory.")
        policy = m.policy
        rows = list(csv.reader(io.StringIO(text(policy.glossary), newline="")))
        if not rows or tuple(rows[0]) != COLUMNS or any(len(row) != 8 for row in rows[1:]):
            reject(policy.glossary, "Glossary requires the native eight-column schema.")
        entries = [
            GlossaryEntry(entry_id=f"row_{i:06}", **dict(zip(FIELDS, row, strict=True)))
            for i, row in enumerate(rows[1:], 1)
        ]
        native_policy = PolicyInput(
            name=policy.name,
            scope="global",
            selected_only=True,
            entries=entries,
            guidelines=Guidelines(
                translation=text(policy.standard), context="\n\n".join(text(p) for p in policy.context)
            ),
        )
        policy_identity = digest(
            json_bytes(
                {
                    "revision": policy.revision,
                    "files": {p: digest(raw(p)) for p in [policy.glossary, policy.standard, *policy.context]},
                }
            )
        )
        return {
            "files": files,
            "pairs": pairs,
            "notes": notes,
            "assets": assets,
            "layers": layers,
            "source_meta": sm,
            "target_meta": tm,
            "policy": native_policy,
            "policy_identity": policy_identity,
            "summary": {
                "pairs": len(pairs),
                "golden_objects": len(golden),
                "supplements": len(supplements),
                "notes": len(notes),
                "note_bindings": sum(len(n["pairs"]) for n in notes),
                "inline_note_calls": len(bindings),
                "historical_note_files": len(m.historical_notes),
                "policy_rows": len(entries),
                "policy_cells": 8,
                "files": len(files),
                "bytes": sum(map(len, files.values())),
                "fine_alignment": "absent",
                "native_state": "unaccepted_draft",
                "jobs_created": 0,
                "external_review": "retained evidence; not native execution",
            },
        }
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        reject("manifest", f"Invalid or unsupported mapped input: {exc}", "COMPLETED_SCHEMA")
