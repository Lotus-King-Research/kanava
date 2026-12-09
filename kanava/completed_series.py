"""Pure backend adapters for three exact reviewed source snapshots.

Raw documents remain originals. Native projections never become replacement originals,
source editions remain unaccepted, and historical review evidence grants no approval.
"""

from __future__ import annotations

import csv
import io
import json
import re

from .completed_series_assets import IMAGE_HASHES
from .completed_series_dtg import review_annotations, target_projection
from .completed_series_markdown import containers, image_references, need, prose
from .completed_series_spec import DTG_LEGACY, DTG_UPDATES, PINNED_FILES, POLICY_HASHES, POLICY_REV, SPECS
from .completed_series_transport import validate_transport
from .contracts import GlossaryEntry, Guidelines, PolicyInput
from .glossary_tables import COLUMNS, FIELDS
from .integrity import digest, is_separator, json_bytes, strict_text

DTG_READING = "diplomatic/release-v1/reading.json"
DTG_BOUNDARY = "diplomatic/chapter-02-v1/DECISIONS.json"


def document(files, path):
    from .completed_validation import unique_object

    need(path in files, path, "Required original is missing.", "COMPLETED_MISSING")
    return json.loads(strict_text(files[path]), object_pairs_hook=unique_object)


def manifest_pair_ids(files, adapter):
    return [
        p["id"]
        for p in containers(strict_text(files["paired/source.md"]), "paired/source.md", adapter, source=True)[
            1
        ]
    ]


def asset_allocations(files, adapter):
    """Shared file-selection information; all source interpretation remains backend-owned."""
    spec = SPECS[adapter]
    repo = spec["repo"]
    assets = {}

    def allocate(ident, value, path):
        paths = image_references(value, path, repo)
        if paths:
            assets[ident] = sorted(set(assets.get(ident, [])) | paths)

    golden = document(files, spec["golden"])
    if adapter == "tashi-v1":
        for g in golden["sequence"] + golden["paratext"]:
            allocate(g["record"]["id"], g["record"], spec["golden"])
        for n in document(files, spec["notes"])["notes"]:
            allocate(n["id"], n, spec["notes"])
    elif adapter == "pearls-v1":
        machine = document(files, spec["notes"])
        for note in machine["endnotes"]:
            allocate(note["id"], note, spec["notes"])
        for chapter in range(1, 9):
            path = f"translations/chapters/{chapter:02}/adzom-audit.json"
            audit = document(files, path)
            for im in audit["images"]:
                for gid in im["anchor_ids"]:
                    allocate(gid, im, path)
    else:
        allocate(
            "G-C2-BOUNDARY-METADATA", document(files, DTG_BOUNDARY)["source_checks"]["C2-END"], DTG_BOUNDARY
        )
        reading = document(files, DTG_READING)
        for insertion in reading["insertions"]:
            allocate(insertion["id"], insertion.get("evidence_images", []), DTG_READING)
        for metadata in golden["additional_preserved_metadata"]:
            graphic = metadata.get("transition_graphic")
            if graphic:
                allocate(graphic.get("id", "chapter-02-transition"), graphic, spec["golden"])
        for path in ["paired/translation.md", DTG_LEGACY, DTG_UPDATES]:
            allocate(path, strict_text(files[path]), path)
    return assets


def required_assets(files, adapter):
    return sorted({path for paths in asset_allocations(files, adapter).values() for path in paths})


def _sections(text, path):
    matches = list(re.finditer(r"^## (N-[A-Za-z0-9-]+)([^\n]*)\n", text, re.M))
    result = {}
    for i, match in enumerate(matches):
        stop = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        need(match[1] not in result, path, "Duplicate legacy note.", "COMPLETED_NOTES")
        result[match[1]] = {
            "path": path,
            "markdown": text[match.start() : stop],
            "slice_start": match.start(),
            "slice_end": stop,
        }
    return result


def _field_prose(value):
    """Readable complete JSON fields; original object remains available separately."""
    if isinstance(value, dict):
        return "\n\n".join(
            "**" + key.replace("_", " ").capitalize() + ":**\n" + _field_prose(v) for key, v in value.items()
        )
    if isinstance(value, list):
        return "\n".join(_field_prose(v) for v in value)
    if value is None:
        return "null"
    return str(value)


def _policy(m, files):
    policy = m.policy
    paths = [policy.glossary, policy.standard, *policy.context]
    need(
        policy.revision == POLICY_REV,
        "policy",
        "The shared glossary and guidelines revision does not match the expected revision.",
    )
    need(
        paths
        == [
            "policy/glossary/expanded_tibetan_english_glossary.csv",
            "policy/guidelines/tibetan_translation_standard_v2.md",
            "policy/AGENTS.md",
            "policy/DECISIONS.md",
            "policy/translations/HANDOFF.md",
        ],
        "policy",
        "The shared glossary and guidelines use different files.",
    )
    for path in paths:
        need(
            path in files and digest(files[path]) == POLICY_HASHES[path.removeprefix("policy/")],
            path,
            "The shared glossary or guidelines file differs from its pinned template.",
            "HASH_MISMATCH",
        )
    rows = list(csv.reader(io.StringIO(strict_text(files[policy.glossary]), newline="")))
    need(
        rows and tuple(rows[0]) == COLUMNS and all(len(r) == 8 for r in rows[1:]),
        policy.glossary,
        "Wrong glossary schema.",
    )
    entries = [
        GlossaryEntry(entry_id=f"row_{i:06}", **dict(zip(FIELDS, row, strict=True)))
        for i, row in enumerate(rows[1:], 1)
    ]
    native = PolicyInput(
        name=policy.name,
        scope="global",
        selected_only=True,
        entries=entries,
        guidelines=Guidelines(
            translation=strict_text(files[policy.standard]),
            context="\n\n".join(strict_text(files[p]) for p in policy.context),
        ),
    )
    identity = digest(
        json_bytes({"revision": policy.revision, "files": {p: digest(files[p]) for p in paths}})
    )
    return native, identity, len(entries)


def _bmd(files, spec, source, target, footnotes):
    edition = document(files, spec["golden"])
    mapping = document(files, spec["plan"])
    records = {g["record"]["id"]: g["record"] for g in edition["sequence"] + edition["paratext"]}
    order = mapping["object_order"]
    need(
        set(records) == set(order) and len(records) == len(order),
        spec["golden"],
        "Golden inventory differs from map.",
    )
    golden = [records[g] for g in order]
    plan = mapping["pairs"]
    need(
        [p["pair"] for p in plan] == [s["id"] for s in source], spec["plan"], "Source order differs from map."
    )
    for s, p in zip(source, plan, strict=True):
        need(s["markdown"] == p["source_projection"], s["id"], "Original source projection changed.")
        need(
            {k: s[k] for k in ["golden", "role", "format"]}
            == {"golden": " ".join(p["golden_ids"]), "role": p["role"], "format": p["format"]},
            s["id"],
            "Source structure differs from map.",
        )
        values = [records[g]["text"] for g in p["golden_ids"]]
        if any(v is None for v in values):
            need(
                p["golden_ids"] == ["BMD-P0002"] and re.fullmatch(r"!\[[^\]]+\]\([^)]+\)", s["markdown"]),
                s["id"],
                "Only the retained title may be image-only.",
            )
        else:
            need(s["markdown"] == "\n".join(values), s["id"], "Golden scalar projection changed.")
        s["chapter"] = p["chapter"]
    notes = []
    for n in document(files, spec["notes"])["notes"]:
        notes.append(
            {
                "id": n["id"],
                "pairs": n["pair_ids"],
                "golden_objects": n["golden_ids"],
                "category": n["category"],
                "original": n,
                "_markdown": _field_prose(n),
                "_path": spec["notes"],
            }
        )
    return (
        golden,
        notes,
        {"original": edition, "unresolved_supplements": [], "annotations": edition["paratext"]},
    )


def _mtp(files, spec, source, target, footnotes):
    edition = document(files, spec["golden"])
    machine = document(files, spec["plan"])
    expected_source, expected_target, expected_notes, expected_plan, expected_maps = [], [], {}, [], []
    for chapter in range(1, 9):
        prefix = f"translations/chapters/{chapter:02}/"
        _, ss, _ = containers(
            strict_text(files[prefix + "source.md"]), prefix + "source.md", "pearls-v1", source=True
        )
        _, tt, nn = containers(
            strict_text(files[prefix + "translation.md"]), prefix + "translation.md", "pearls-v1"
        )
        need(not set(expected_notes) & set(nn), prefix, "Note repeated across chapters.")
        expected_notes.update(nn)
        expected_source.extend(ss)
        expected_target.extend(tt)
        expected_plan.extend(document(files, prefix + "segmentation.json"))
        expected_maps.extend(document(files, prefix + "note-map.json"))
        for s in source:
            if s["id"] in {p["id"] for p in ss}:
                s["chapter"] = chapter

    def content(p):
        return {k: v for k, v in p.items() if k in {"id", "markdown", "golden", "role", "format"}}

    need(
        [content(p) for p in source] == [content(p) for p in expected_source],
        spec["golden"],
        "Aggregate source differs from eight authored chapters.",
    )
    need(
        [content(p) for p in target] == [content(p) for p in expected_target],
        "paired/translation.md",
        "Aggregate English differs from eight authored chapters.",
    )
    need(
        list(footnotes) == list(expected_notes)
        and all(footnotes[n]["raw"] == expected_notes[n]["raw"] for n in footnotes),
        "paired/translation.md",
        "Aggregate notes differ from authored chapters.",
    )
    need(
        [p["id"] for p in machine["pairs"]] == [p["id"] for p in source],
        spec["plan"],
        "Machine pair order changed.",
    )
    for s, t, p, seg in zip(source, target, machine["pairs"], expected_plan, strict=True):
        need(
            s["golden"].split() == p["golden_ids"] == seg["golden_ids"]
            and s["role"] == p["role"] == seg["role"]
            and s["format"] == p["format"] == seg["format"],
            s["id"],
            "Chapter structure differs from machine.",
        )
        need(
            s["markdown"] == p["source"] and t["markdown"] == p["translation"],
            s["id"],
            "Machine/source/authored English scalars differ.",
        )
    need(machine["note_map"] == expected_maps, spec["notes"], "Aggregate note bindings differ from chapters.")
    maps = {n["id"]: n for n in machine["note_map"]}
    need(
        [n["id"] for n in machine["endnotes"]] == list(footnotes) and set(maps) == set(footnotes),
        spec["notes"],
        "Full note inventory differs.",
    )
    notes = []
    for n in machine["endnotes"]:
        ident = n["id"]
        mapped = maps[ident]
        need(
            n["text"] == footnotes[ident]["markdown"] and n["raw"] == footnotes[ident]["raw"],
            ident,
            "Note scalars differ from authored notes.",
        )
        notes.append(
            {
                "id": ident,
                "pairs": mapped["pair_ids"],
                "golden_objects": mapped["golden_ids"],
                "category": mapped["category"],
                "original": {
                    "endnote": n,
                    "map": mapped,
                    "authored": expected_notes[ident],
                    "aggregate": footnotes[ident],
                },
                "_markdown": n["text"] + "\n\n" + _field_prose(mapped),
                "_path": "paired/translation.md",
            }
        )
    return (
        edition["objects"],
        notes,
        {
            "original": edition,
            "unresolved_supplements": [],
            "annotations": [g for g in edition["objects"] if g.get("layers")],
            "chapter_boundaries": machine["chapter_boundaries"],
        },
    )


def _dtg(files, spec, source, target, footnotes):
    edition = document(files, spec["golden"])
    legacy = _sections(strict_text(files[DTG_LEGACY]), DTG_LEGACY)
    updates = _sections(strict_text(files[DTG_UPDATES]), DTG_UPDATES)
    need(set(legacy) == set(updates) and len(legacy) == 341, DTG_LEGACY, "Legacy note inventory changed.")
    records = document(files, spec["notes"])
    note_map = {n["note_id"]: n for n in records["endnotes"]}
    need(
        set(note_map) == set(footnotes) and len(footnotes) == 173,
        spec["notes"],
        "Golden note inventory changed.",
    )
    by_golden = {g: s["id"] for s in source for g in s["golden"].split()}
    notes = []
    for nid, section in legacy.items():
        gids = list(dict.fromkeys(re.findall(r"\bU\d{5}\b", section["markdown"])))
        gids = [g for g in gids if g in by_golden]
        notes.append(
            {
                "id": nid,
                "pairs": list(dict.fromkeys(by_golden[g] for g in gids)),
                "golden_objects": gids,
                "category": "inherited-translation-note",
                "original": {"historical": section, "current": updates[nid]},
                "_markdown": section["markdown"] + "\n\n" + updates[nid]["markdown"],
                "_path": DTG_LEGACY,
            }
        )
    # Historical Current English quotations are note evidence, never target content.
    note_document = strict_text(files["paired/translation.md"])
    preface_start = note_document.index("## Golden-source footnotes and endnotes\n")
    preface_end = min(n["slice_start"] for n in footnotes.values())
    warning = note_document[preface_start:preface_end]
    for nid, section in footnotes.items():
        record = note_map[nid]
        gid = record.get("attach_to", record["id"])
        notes.append(
            {
                "id": nid,
                "pairs": [by_golden[gid]],
                "golden_objects": [gid],
                "category": record.get("kind", record.get("role", "source-reconciliation")),
                "original": {"record": record, **section},
                "_markdown": warning + section["markdown"],
                "_path": "paired/translation.md",
            }
        )
    for s in source:
        part = s["part"]
        need(
            part in [f"chapter-{n:02}" for n in range(1, 7)] + ["closing-material"],
            s["id"],
            "Unknown chapter wrapper.",
        )
        s["chapter"] = int(part[-2:]) if part.startswith("chapter-") else None
    manifest = document(files, spec["plan"])
    need(
        manifest["pair_formats"] == [{"id": s["id"], "format": s["format"]} for s in source],
        spec["plan"],
        "Historical source structure differs.",
    )
    layers = {
        "original": edition,
        "source_annotations": records["source_annotations"],
        "annotations": edition["source_annotation_layers"],
        "unresolved_supplements": [],
        "additional_preserved_metadata": edition["additional_preserved_metadata"],
        "historical_scan_only_records": records["historical_scan_only_records"],
        "note_preamble": {
            "path": "paired/translation.md",
            "markdown": warning,
            "slice_start": preface_start,
            "slice_end": preface_end,
        },
    }
    notes.extend(review_annotations(files, source, target, _field_prose))
    return edition["reading_sequence"], notes, layers


def validate_series(package):
    from .completed_markdown import reject
    from .completed_validation import decode, safe_path

    m = package.manifest
    try:
        spec = SPECS[m.adapter]
        files = decode(package)
        transport = validate_transport(files, m.adapter, spec)
        need(m.source_revision == spec["revision"], "manifest.source_revision", "Wrong source pin.")
        for key in ["golden", "plan", "coverage", "notes", "note_document", "source_layers", "supplements"]:
            need(
                getattr(m, key) == spec[key],
                "manifest." + key,
                "The links to the original input files do not match the package.",
            )
        need(
            m.source == "paired/source.md" and m.translation == "paired/translation.md",
            "manifest",
            "Canonical paths changed.",
        )
        for path, expected in PINNED_FILES[m.adapter].items():
            need(
                path in files and digest(files[path]) == expected,
                path,
                "Required original differs from the reviewed pin.",
                "HASH_MISMATCH",
            )
        for path in [*m.historical_notes, *m.evidence, *m.local_context]:
            safe_path(path)
            need(path in files, path, "Retained evidence is missing.", "COMPLETED_MISSING")
        sm, source, _ = containers(strict_text(files[m.source]), m.source, m.adapter, source=True)
        tm, target, footnotes = containers(strict_text(files[m.translation]), m.translation, m.adapter)
        ids = [s["id"] for s in source]
        need(
            ids == m.pair_ids == [t["id"] for t in target],
            "manifest.pair_ids",
            "Pair identity/order differs.",
            "COMPLETED_IDS",
        )
        need(
            sm["text-id"] == tm["text-id"]
            and sm["edition"] == tm["source-edition"]
            and tm["translation-edition"],
            "manifest",
            "Edition identity differs.",
        )
        loader = {"tashi-v1": _bmd, "pearls-v1": _mtp, "root-v1": _dtg}[m.adapter]
        golden, notes, layers = loader(files, spec, source, target, footnotes)
        if transport:
            layers["transport"] = transport
        golden_ids = [g["id"] for g in golden]
        lookup = {g["id"]: g for g in golden}
        need(len(lookup) == len(golden), m.golden, "Duplicate golden object.")
        need(
            [g for s in source for g in s["golden"].split()] == golden_ids,
            m.source,
            "Every golden must occur once in exact source order.",
        )
        note_ids = {n["id"] for n in notes}
        need(len(note_ids) == len(notes), m.notes, "Duplicate note ID.")
        allocations = asset_allocations(files, m.adapter)
        for paths in allocations.values():
            for path in paths:
                safe_path(path)
                need(path in files, path, "Required local image is missing.", "COMPLETED_MISSING")
                raw = files[path]
                need(
                    not raw.startswith(b"version https://git-lfs.github.com/spec/v1"),
                    path,
                    "Pinned Git LFS pointer has no retained image payload.",
                    "COMPLETED_MISSING",
                )
                need(
                    raw.startswith(b"\x89PNG\r\n\x1a\n")
                    or raw.startswith(b"\xff\xd8\xff")
                    or (raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"),
                    path,
                    "Unsupported image bytes.",
                )
                need(
                    digest(raw) == IMAGE_HASHES[m.adapter][path],
                    path,
                    "Image differs from its pinned source identity.",
                    "HASH_MISMATCH",
                )

        # Check all authoritative evidence hashes, not just the envelope hash.
        def evidence_hashes(value):
            if isinstance(value, dict):
                path = value.get("path")
                if isinstance(path, str) and path in files and value.get("sha256"):
                    need(
                        digest(files[path]) == value["sha256"],
                        path,
                        "Evidence SHA-256 mismatch.",
                        "HASH_MISMATCH",
                    )
                for v in value.values():
                    evidence_hashes(v)
            elif isinstance(value, list):
                for v in value:
                    evidence_hashes(v)

        evidence_hashes(golden)
        evidence_hashes([n["original"] for n in notes])
        if m.adapter == "pearls-v1":
            for c in range(1, 9):
                evidence_hashes(document(files, f"translations/chapters/{c:02}/adzom-audit.json"))
        pairs = []
        called = {n: [] for n in note_ids}
        for s, t in zip(source, target, strict=True):
            members = s["golden"].split()
            values = [lookup[g]["text"] for g in members]
            role = s.get("role", s.get("roles", "").split()[0] if s.get("roles") else "")
            roles = s.get("roles", "").split()
            if roles:
                need(
                    roles == [lookup[g]["role"] for g in members],
                    s["id"],
                    "Positional roles differ from golden.",
                )
            source_text = "" if values == [None] else "\n".join(values)
            if values != [None]:
                need(
                    s["markdown"] == source_text, s["id"], "Golden scalar whitespace differs from container."
                )
            assets = sorted({p for g in members for p in allocations.get(g, [])})
            kind = (
                "image"
                if values == [None]
                else "graphic"
                if role in {"unresolved_source_graphic", "unresolved_inscription"}
                else "empty"
                if is_separator(source_text)
                else "metadata"
                if role == "source_metadata"
                else "text"
            )
            if kind in {"image", "graphic"}:
                need(assets, s["id"], "Nontext source requires its local image.")
            need(s["format"] in {"prose", "verse", "h1", "h2", "h3"}, s["id"], "Unsupported format.")
            target_text = (
                target_projection(t, note_ids, spec)
                if m.adapter == "root-v1"
                else prose(
                    t["markdown"],
                    m.translation,
                    note_ids=note_ids,
                    repo=spec["repo"],
                    revision=spec["revision"],
                )
            )
            for call in target_text["calls"]:
                called[call["note_id"]].append(s["id"])
            pairs.append(
                {
                    "id": s["id"],
                    "source": source_text,
                    "source_sha256": digest(source_text),
                    "golden": members,
                    "role": role,
                    "format": s["format"],
                    "chapter": s.get("chapter"),
                    "part": s.get("part"),
                    "source_container": s,
                    "target_container": t,
                    "target": target_text,
                    "source_content": {
                        "kind": kind,
                        "external_pair_id": s["id"],
                        "role": role,
                        "roles": roles or [role] * len(members),
                        "part": s.get("part"),
                        "chapter": s.get("chapter"),
                        "heading": s.get("heading"),
                        "assets": [
                            {
                                "path": p,
                                "sha256": digest(files[p]),
                                "alt": re.fullmatch(r"!\[([^]]*)\]\([^)]+\)", s["markdown"])[1]
                                if kind == "image"
                                else "Retained source evidence",
                            }
                            for p in assets
                        ],
                    },
                }
            )
        order = {p: i for i, p in enumerate(ids)}
        for n in notes:
            need(
                set(n["pairs"]) <= set(ids) and set(n["golden_objects"]) <= set(golden_ids),
                n["id"],
                "Unknown note binding.",
            )
            n["pairs"] = sorted(set(n["pairs"]) | set(called[n["id"]]), key=order.__getitem__)
            n["status"] = "open-review-flag"
            body = prose(
                n.pop("_markdown"),
                n.pop("_path"),
                note_ids=note_ids,
                repo=spec["repo"],
                revision=spec["revision"],
                note_calls=False,
            )
            n["body"], n["body_marks"] = body["text"], body["marks"]
            paths = set(allocations.get(n["id"], []))
            paths.update(p for g in n["golden_objects"] for p in allocations.get(g, []))
            paths.update(image_references(n["original"], m.note_document, spec["repo"]))
            need(paths <= set(files), n["id"], "Note image is not retained.", "COMPLETED_MISSING")
            n["asset_paths"] = sorted(paths)
        need(
            [len(pairs), len(golden), len(notes)] == spec["counts"],
            "manifest",
            "Reviewed snapshot counts differ.",
        )
        policy, identity, policy_rows = _policy(m, files)
        return {
            "files": files,
            "pairs": pairs,
            "notes": notes,
            "assets": allocations,
            "layers": layers,
            "source_meta": sm,
            "target_meta": tm,
            "policy": policy,
            "policy_identity": identity,
            "summary": {
                "pairs": len(pairs),
                "golden_objects": len(golden),
                "supplements": 0,
                "notes": len(notes),
                "note_bindings": sum(len(n["pairs"]) for n in notes),
                "inline_note_calls": sum(len(p["target"]["calls"]) for p in pairs),
                "historical_note_files": len(m.historical_notes),
                "policy_rows": policy_rows,
                "policy_cells": 8,
                "files": len(files),
                "bytes": sum(map(len, files.values())),
                "fine_alignment": "absent",
                "native_state": "unaccepted_draft",
                "jobs_created": 0,
                "external_review": "retained evidence; not native execution",
            },
        }
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        reject("manifest", f"Invalid series input: {exc}", "COMPLETED_SCHEMA")
