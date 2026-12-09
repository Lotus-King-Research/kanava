"""Atomic native completed-work import; no synthetic translation/review execution."""

from __future__ import annotations

import base64
import mimetypes

from .artifact_nodes import read_artifact
from .completed_contracts import CompletedImport, CompletedPackage
from .completed_validation import validate
from .contracts import (
    AnnotationInput,
    AnnotationSave,
    Diagnostic,
    Draft,
    EditionCreate,
    Guidelines,
    Manifest,
    PolicyInput,
    Project,
    SourceEdition,
)
from .errors import KanavaError, fail
from .imports import Imported
from .integrity import digest, json_bytes, strict_text
from .source_content import bound_content, completed_segments, image_media, note_asset_paths
from .storage import AUDIT_ACTOR, identity, now


def package_identity(package):
    # Transport file ordering and base64 spelling do not change the package identity.
    return digest(
        json_bytes(
            {
                "manifest": package.manifest.model_dump(),
                "files": sorted(
                    [{"path": f.path, "sha256": f.sha256} for f in package.files], key=lambda f: f["path"]
                ),
            }
        )
    )


def note_body(note):
    """Readable exact field values; source quotations are note text, not source projection."""
    if "body" in note:
        return note["body"], note.get("body_marks", [])
    body, marks = "", []
    for key, value in note.items():
        if key == "pairs":
            value = ", ".join(value)
        elif isinstance(value, dict):
            value = "\n".join(f"{k}\n{v}" for k, v in value.items())
        elif isinstance(value, list):
            value = ", ".join(str(v) for v in value)
        if body:
            body += "\n\n"
        label = key.replace("_", " ").capitalize()
        marks.append({"start": len(body), "end": len(body) + len(label), "kind": "bold"})
        body += label + "\n" + str(value)
    return body, marks


def native_inputs(package, checked):
    """Check native metadata/resources before opening the import transaction."""
    from .completed_validation import safe_path
    from .contracts import Mark, validate_prose_marks

    files, pairs = checked["files"], checked["pairs"]
    contents = [bound_content(pair, files) for pair in pairs]
    if package.manifest.adapter != "blazing-v1" and any(c is None for c in contents):
        fail("COMPLETED_MAPPING", "Each series pair needs explicit source content metadata.")
    pairs_by_id = {p["id"]: p for p in pairs}
    for note in checked["notes"]:
        if len(set(note["pairs"])) != len(note["pairs"]) or not set(note["pairs"]) <= pairs_by_id.keys():
            fail("COMPLETED_NOTES", "Note attachments must identify distinct retained pairs.")
        body, marks = note_body(note)
        try:
            validate_prose_marks(body, [Mark.model_validate(m) for m in marks])
        except ValueError as exc:
            fail("COMPLETED_NOTES", str(exc))
        for path in note_asset_paths(note, pairs_by_id, checked["assets"]):
            safe_path(path)
            if path not in files:
                fail("COMPLETED_MISSING", "A note asset is missing from the retained package.")
    for path in package.manifest.local_context:
        safe_path(path)
        if path not in files:
            fail("COMPLETED_MISSING", "Project instructions are missing from the retained package.")
        strict_text(files[path])
    return contents


class CompletedPackages:
    def __init__(self, services):
        self.s, self.w, self.r = services, services.workspace, services.workspace.repo

    def inspect(self, package: CompletedPackage):
        checked = validate(package)
        native_inputs(package, checked)
        return {
            "valid": True,
            "package_sha256": package_identity(package),
            **checked["summary"],
            "pairs": [
                {
                    "pair_id": p["id"],
                    "source_sha256": digest(p["source"]),
                    "markdown_sha256": digest(p["target_container"]["markdown"]),
                    "payload_sha256": digest(p["target"]["text"]),
                    "format": p["format"],
                    "role": p["role"],
                    "golden": p["golden"],
                    "supplement": p.get("supplement"),
                    **({"source_content": p["source_content"]} if "source_content" in p else {}),
                }
                for p in checked["pairs"]
            ],
        }

    def import_package(self, request: CompletedImport):
        package = request.package
        checked = validate(package)  # all extraction and content checks precede writes
        contents = native_inputs(package, checked)
        fingerprint = package_identity(package)
        payload = {"kind": "completed_package_import", "package_sha256": fingerprint}
        m = package.manifest
        key = "completed_" + digest(
            json_bytes({"source_revision": m.source_revision, "text_id": checked["source_meta"]["text-id"]})
        )
        actor = AUDIT_ACTOR.set("completed-package-import")
        try:
            with self.r.transaction() as db:
                previous = self.r.operation(db, request.operation_id, payload)
                if previous is not None:
                    return previous
                existing = db.execute("SELECT 1 FROM records WHERE id=?", (key,)).fetchone()
                if existing:
                    retained = self.r.load(db, key, kind="completed_package")
                    if retained["package_sha256"] != fingerprint:
                        fail(
                            "COMPLETED_DUPLICATE_CHANGED",
                            (
                                "This pinned work was already imported with different package content or "
                                "passage links."
                            ),
                            409,
                        )
                    result = retained["result"]
                    self.r.finish_operation(db, request.operation_id, payload, result)
                    return result
                refs = {
                    path: self.r.artifact(db, raw, mimetypes.guess_type(path)[0])
                    for path, raw in checked["files"].items()
                }
                provenance = self.r.artifact(
                    db,
                    {
                        "schema_version": 1,
                        "kind": "completed_package_import",
                        "package_id": key,
                        "package_sha256": fingerprint,
                        "source_revision": m.source_revision,
                        "actor": "completed-package-import",
                        "author": "not asserted",
                        "external_review": "delivered evidence only",
                        "alignment": "not supplied",
                        "input_refs": refs,
                        "manifest": m.model_dump(),
                    },
                )
                projected = "\n\n".join(p["source"] for p in checked["pairs"])
                version, original = self.s.projects.create_source_in(
                    db,
                    Imported(
                        text=projected,
                        raw=checked["files"][m.source],
                        kind="completed_package",
                        content_type="text/markdown; charset=utf-8",
                        title=m.title,
                        extraction={
                            "profile": "paired-text/2",
                            "package_ref": provenance,
                            "projection": (
                                (
                                    "golden texts remove one terminal LF; join LF within pairs; blank line "
                                    "between pairs"
                                )
                                if m.adapter == "blazing-v1"
                                else (
                                    "exact adapter source payloads, including empty/whitespace objects; "
                                    "blank line between pairs"
                                )
                            ),
                            "source_container_ref": refs[m.source],
                        },
                    ),
                    None,
                    "Completed-package source projection",
                )
                project_id, source_id = identity("project_"), identity("source_edition_")
                source = SourceEdition(
                    source_edition_id=source_id,
                    project_id=project_id,
                    name=checked["source_meta"]["edition"],
                    parent_source_edition_id=None,
                    base_text_version_id=version.text_version_id,
                    active_text_version_id=version.text_version_id,
                    is_original=True,
                    created_at=now(),
                )
                project = Project(
                    project_id=project_id,
                    title=m.title,
                    original_import_id=original.import_id,
                    selected_source_edition_id=source_id,
                    description=(
                        "Imported reviewed working text; fine alignment and native review not performed."
                    ),
                    created_at=now(),
                    updated_at=now(),
                )
                self.r.put_entity(db, project_id, "project", project, 0, project_id)
                self.r.put_entity(db, source_id, "source_edition", source, 0, project_id)
                policy_id = "policy_completed_" + checked["policy_identity"]
                found = db.execute("SELECT 1 FROM entities WHERE id=?", (policy_id,)).fetchone()
                if found:
                    policy, _ = self.r.entity(db, policy_id, kind="policy")
                    expected = checked["policy"].model_dump(exclude={"expected_revision"})
                    if any(policy.get(k) != v for k, v in expected.items()):
                        fail(
                            "COMPLETED_POLICY_CHANGED",
                            (
                                "The imported glossary or guidelines changed. Select the new collection "
                                "revision."
                            ),
                            409,
                        )
                else:
                    self.s.policies.save_in(db, policy_id, checked["policy"], notify=False)
                    self.r.record(
                        db,
                        policy_id + "_provenance",
                        "completed_policy",
                        {
                            "policy_id": policy_id,
                            "source_revision": m.policy.revision,
                            "input_refs": {
                                p: refs[p] for p in [m.policy.glossary, m.policy.standard, *m.policy.context]
                            },
                        },
                    )
                self.r.save_setting(db, project_id, "shared_policies", [policy_id], 0)
                self.r.save_setting(db, project_id, "glossary_selection", {"collection_id": policy_id}, 0)
                if m.local_context:
                    local_id = key + "_instructions"
                    self.s.policies.save_in(
                        db,
                        local_id,
                        PolicyInput(
                            name=m.title + " — project instructions",
                            scope="project",
                            scope_id=project_id,
                            guidelines=Guidelines(
                                context="\n\n".join(strict_text(checked["files"][p]) for p in m.local_context)
                            ),
                        ),
                        notify=False,
                    )
                    self.r.record(
                        db,
                        local_id + "_provenance",
                        "completed_policy",
                        {
                            "policy_id": local_id,
                            "source_revision": m.source_revision,
                            "input_refs": {p: refs[p] for p in m.local_context},
                        },
                    )
                edition = self.s.projects.add_edition_in(
                    db,
                    project_id,
                    EditionCreate(
                        name="Imported English",
                        purpose="custom",
                        language="en",
                        source_edition_id=source_id,
                        text_version_id=version.text_version_id,
                    ),
                )
                segments, parts = completed_segments(version, checked["pairs"], contents)
                profile = self.r.artifact(
                    db,
                    {
                        "schema_version": 1,
                        "profile_id": "completed-pair-boundaries-1",
                        "authority": "imported explicit pair plan",
                        "fine_alignment": "absent",
                    },
                )
                self.w.freeze(
                    db,
                    Manifest(
                        text_version_id=version.text_version_id,
                        source_sha256=version.source_sha256,
                        segmentation_profile_ref=profile,
                        provenance_ref=provenance,
                        segments=segments,
                        source_parts=parts,
                        created_at=now(),
                    ),
                )
                policy_ref = self.s.policies.pin(db, edition)
                mappings = []
                for sid, pair in enumerate(checked["pairs"], 1):
                    target = pair["target"]
                    baseline_ref = self.r.artifact(
                        db,
                        {
                            "source_pair_id": pair["id"],
                            "package_ref": provenance,
                            "source_container": pair["source_container"],
                            "target_container": pair["target_container"],
                            "plan": {
                                k: v
                                for k, v in pair.items()
                                if k not in {"source_container", "target_container", "target"}
                            },
                            "extracted_payload": target,
                        },
                    )
                    draft = Draft(
                        project_id=project_id,
                        translation_edition_id=edition.translation_edition_id,
                        text_version_id=version.text_version_id,
                        segment_id=sid,
                        client_id="completed-package-import",
                        sequence=1,
                        base_revision=0,
                        text=target["text"],
                        text_sha256=digest(target["text"]),
                        source_token_snapshot_id=None,
                        alignment=None,
                        alignment_valid=False,
                        diagnostics=[
                            Diagnostic(
                                code="ALIGNMENT_INCOMPLETE",
                                path="alignment",
                                message="Imported working baseline; fine alignment was not supplied.",
                            )
                        ],
                        marks=target["marks"],
                        origin="agent",
                        provenance_ref=baseline_ref,
                        policy_snapshot_ref=policy_ref,
                        updated_at=now(),
                    )
                    self.s.editor.write_draft_in(
                        db, draft
                    )  # native persistence; deliberately no job callbacks
                    mappings.append(
                        {
                            "pair_id": pair["id"],
                            "segment_id": sid,
                            "baseline_ref": baseline_ref,
                            "source_sha256": digest(pair["source"]),
                            "payload_sha256": digest(target["text"]),
                            "format": pair["format"],
                            "role": pair["role"],
                            "golden": pair["golden"],
                            "supplement": pair.get("supplement"),
                        }
                    )
                segments_by_pair = {p["pair_id"]: p["segment_id"] for p in mappings}
                pairs_by_id = {p["id"]: p for p in checked["pairs"]}
                notes = []
                source_cache = {}  # Validated membership, scoped to this import transaction.
                for note in checked["notes"]:
                    sites = [segments_by_pair[pid] for pid in note["pairs"]]
                    body, marks = note_body(note)
                    asset_paths = note_asset_paths(note, pairs_by_id, checked["assets"])
                    annotation_id = identity("annotation_")
                    self.s.annotations.save_in(
                        db,
                        project_id,
                        annotation_id,
                        AnnotationSave(
                            operation_id=identity("import_note_"),
                            expected_revision=0,
                            annotation=AnnotationInput(
                                type="editorial",
                                body=body,
                                body_marks=marks,
                                text_version_id=version.text_version_id,
                                segment_id=sites[0] if sites else None,
                                additional_segments=sites[1:],
                                translation_edition_id=edition.translation_edition_id,
                                tags=[note["id"], note["category"], note["status"]],
                                state="open"
                                if note["status"] in {"open-review-flag", "documented-treatment"}
                                else "completed",
                                assigned_to="unassigned",
                            ),
                        ),
                        actor="completed-package-import",
                        notify=False,
                        source_cache=source_cache,
                        extra={
                            "imported_note_id": note["id"],
                            "imported_note_ref": self.r.artifact(db, note),
                            "imported_disposition": note["status"],
                            "package_id": key,
                            "assets": [
                                {"path": p, "bytes_ref": refs[p], "media_type": mimetypes.guess_type(p)[0]}
                                for p in dict.fromkeys(asset_paths)
                            ],
                        },
                    )
                    notes.append(
                        {"note_id": note["id"], "annotation_id": annotation_id, "segment_ids": sites}
                    )
                result = {
                    "package_id": key,
                    "package_sha256": fingerprint,
                    "project_id": project_id,
                    "source_edition_id": source_id,
                    "text_version_id": version.text_version_id,
                    "edition_id": edition.translation_edition_id,
                    "policy_id": policy_id,
                    "mappings": mappings,
                    "notes": notes,
                    **checked["summary"],
                }
                # Distinguish note mapping list from the scalar inventory count.
                result["note_mappings"] = notes
                self.r.record(
                    db,
                    key,
                    "completed_package",
                    {
                        "package_sha256": fingerprint,
                        "manifest": m.model_dump(),
                        "file_refs": refs,
                        "provenance_ref": provenance,
                        "result": result,
                    },
                )
                self.r.event(
                    db,
                    project_id,
                    "completed_package.imported",
                    {"package_id": key, "package_ref": provenance},
                )
                self.r.finish_operation(db, request.operation_id, payload, result)
                return result
        finally:
            AUDIT_ACTOR.reset(actor)

    def get(self, package_id):
        with self.r.connection() as db:
            return self.r.load(db, package_id, kind="completed_package")["result"]

    def export(self, package_id):
        """Exact original portable input. Native edits/history use the native backup API."""
        with self.r.connection() as db:
            retained = self.r.load(db, package_id, kind="completed_package")
            return {
                "manifest": retained["manifest"],
                "files": [
                    {
                        "path": p,
                        "sha256": ref,
                        "data": base64.b64encode(self.r.content(db, ref)).decode("ascii"),
                    }
                    for p, ref in sorted(retained["file_refs"].items())
                ],
            }

    def asset(self, package_id, path):
        with self.r.connection() as db:
            retained = self.r.load(db, package_id, kind="completed_package")
            ref = retained["file_refs"].get(path)
            if ref is None:
                fail("NOT_FOUND", "This retained package has no such file.", 404)
            raw = self.r.content(db, ref)
            if digest(raw) != ref:
                fail("INTEGRITY_CHECK_FAILED", "The retained asset failed its hash check.", 500)
            return raw, image_media(raw) or "application/octet-stream"


def routes(app, services):
    from fastapi.responses import Response

    service = CompletedPackages(services)
    services.completed_packages = service

    @app.post("/api/completed-packages/inspect")
    @app.post("/api/completed-packages/validate")
    def inspect(body: CompletedPackage):
        return service.inspect(body)

    @app.post("/api/completed-packages/import")
    def import_package(body: CompletedImport):
        return service.import_package(body)

    @app.get("/api/completed-packages/{package_id}")
    def package(package_id: str):
        return service.get(package_id)

    @app.get("/api/completed-packages/{package_id}/export")
    def export(package_id: str):
        return service.export(package_id)

    @app.get("/api/completed-packages/{package_id}/files/{path:path}")
    def asset(package_id: str, path: str):
        content, media = service.asset(package_id, path)
        # No active HTML/SVG from the retained container can execute in the account origin.
        inline = media.startswith("image/")
        return Response(
            content,
            media_type=media if inline else "application/octet-stream",
            headers={
                "Cache-Control": "private, no-store",
                "Content-Disposition": "inline" if inline else "attachment",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; sandbox",
            },
        )


def audit_completed_packages(db):
    """Backup/restore checks the portable package and its immutable native mapping."""
    import json

    def content(ref):
        try:
            raw = read_artifact(db, ref)
        except KanavaError:
            raw = None
        if raw is None:
            fail("BACKUP_INTEGRITY", "A completed-package dependency is absent or corrupt.")
        return raw

    for row in db.execute("SELECT artifact_ref FROM records WHERE kind='completed_package'"):
        retained = json.loads(content(row[0]))
        package = CompletedPackage.model_validate(
            {
                "manifest": retained["manifest"],
                "files": [
                    {"path": path, "sha256": ref, "data": base64.b64encode(content(ref)).decode()}
                    for path, ref in retained["file_refs"].items()
                ],
            }
        )
        checked = validate(package)
        contents = native_inputs(package, checked)
        if package_identity(package) != retained["package_sha256"]:
            fail("BACKUP_INTEGRITY", "The completed package fingerprint differs from its retained input.")
        result = retained["result"]
        if len(result["mappings"]) != len(checked["pairs"]):
            fail(
                "BACKUP_INTEGRITY",
                "The completed package is missing links to the passages it created in Kanava.",
            )
        for sid, (mapping, pair) in enumerate(zip(result["mappings"], checked["pairs"], strict=True), 1):
            segment = db.execute(
                "SELECT data FROM segments WHERE text_version_id=? AND segment_id=?",
                (result["text_version_id"], sid),
            ).fetchone()
            baseline = json.loads(content(mapping["baseline_ref"]))
            if (
                not segment
                or json.loads(segment[0])["source_text"] != pair["source"]
                or json.loads(segment[0]).get("source_content")
                != (contents[sid - 1].model_dump() if contents[sid - 1] else None)
                or mapping["pair_id"] != pair["id"]
                or mapping["segment_id"] != sid
                or baseline["extracted_payload"] != pair["target"]
            ):
                fail(
                    "BACKUP_INTEGRITY",
                    "A passage linked to the completed package differs from the original input.",
                )
        expected_notes = {n["id"]: n for n in checked["notes"]}
        pairs_by_id = {p["id"]: p for p in checked["pairs"]}
        segments_by_pair = {p["id"]: i for i, p in enumerate(checked["pairs"], 1)}
        if [n["note_id"] for n in result["note_mappings"]] != list(expected_notes):
            fail("BACKUP_INTEGRITY", "The completed package note inventory differs from its input.")
        for mapping in result["note_mappings"]:
            nrow = db.execute(
                "SELECT data FROM entities WHERE id=? AND kind='annotation' AND project_id=?",
                (mapping["annotation_id"], result["project_id"]),
            ).fetchone()
            if nrow is None:
                fail("BACKUP_INTEGRITY", "An imported native note is missing.")
            note = json.loads(nrow[0])
            expected = expected_notes[mapping["note_id"]]
            if mapping["segment_ids"] != [segments_by_pair[pid] for pid in expected["pairs"]]:
                fail("BACKUP_INTEGRITY", "An imported note's link to its original passage changed.")
            if expected != json.loads(content(note["imported_note_ref"])):
                fail("BACKUP_INTEGRITY", "An imported note lost its original identity/content.")
            paths = note_asset_paths(expected, pairs_by_id, checked["assets"])
            if [(a["path"], a["bytes_ref"]) for a in note.get("assets", [])] != [
                (p, retained["file_refs"][p]) for p in paths
            ]:
                fail("BACKUP_INTEGRITY", "An imported note lost its retained resources.")
