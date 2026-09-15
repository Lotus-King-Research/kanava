"""Research, editorial and Pedurma records with explicit immutable text anchors."""
from __future__ import annotations

from .contracts import AnnotationSave, Project
from .domain import Workspace
from .errors import fail
from .integrity import digest
from .storage import now


class Annotations:
    def __init__(self, workspace: Workspace):
        self.w, self.r = workspace, workspace.repo

    def save(self, project_id: str, annotation_id: str, request: AnnotationSave):
        payload = {"project_id": project_id, "annotation_id": annotation_id, "request": request.model_dump()}
        with self.r.transaction() as db:
            previous = self.r.operation(db, request.operation_id, payload)
            if previous is not None:
                return previous
            self.r.entity(db, project_id, Project, "project")
            a = request.annotation
            if not (a.body.strip() or a.raw_apparatus.strip() or a.variants or a.reference):
                fail("SCHEMA_INVALID", "A note needs content, a reference, or a variant reading.")
            if a.parent_annotation_id:
                parent, _ = self.r.entity(db, a.parent_annotation_id, kind="annotation")
                if parent["project_id"] != project_id:
                    fail("TARGET_MISMATCH", "An annotation reply belongs to its parent's project.")
            if a.type != "pedurma" and (a.variants or a.lemma or a.original_marker or a.raw_apparatus):
                fail("SCHEMA_INVALID", "Variant readings and apparatus fields belong to Pedurma notes.")
            if any(not v.witness.strip() or not v.reading.strip() for v in a.variants):
                fail("SCHEMA_INVALID", "Each variant needs a witness and its reading.")
            anchor_ref, text = None, None
            if a.text_version_id:
                sources = self.r.entities(db, "source_edition", project_id)
                pending = [s['active_text_version_id'] for s in sources]
                versions = {s['base_text_version_id'] for s in sources}
                while pending:
                    version_id = pending.pop()
                    if version_id in versions:
                        continue
                    versions.add(version_id)
                    parent = self.w.version(db, version_id).parent_text_version_id
                    if parent:
                        pending.append(parent)
                if a.text_version_id not in versions:
                    fail("TARGET_MISMATCH", "The annotation source version belongs to another project.")
                if a.segment_id is not None:
                    text = self.w.segment(db, a.text_version_id, a.segment_id).source_text
                    anchor_ref = self.r.reference(db, a.text_version_id)
            elif a.segment_id is not None:
                fail("SCHEMA_INVALID", "A segment anchor needs its exact source version.")
            if a.translation_edition_id:
                edition = self.w.edition(db, a.translation_edition_id)
                if edition.project_id != project_id or edition.text_version_id != a.text_version_id:
                    fail("TARGET_MISMATCH", "The annotation edition and source version disagree.")
            if a.anchor_side == "target":
                if not a.translation_edition_id or a.segment_id is None:
                    fail("SCHEMA_INVALID", "A translation anchor needs an edition and segment.")
                if a.draft_sequence is not None:
                    draft = self.w.draft(db, a.translation_edition_id, a.segment_id)
                    if draft is None or draft["sequence"] != a.draft_sequence:
                        fail("DRAFT_CONFLICT", "The translation changed before this annotation was saved.", 409)
                    text, anchor_ref = draft["text"], self.r.artifact(db, draft)
                else:
                    row = db.execute("SELECT id FROM revisions WHERE edition_id=? AND segment_id=? AND revision=?",
                                     (a.translation_edition_id, a.segment_id, a.revision)).fetchone()
                    if row is None:
                        fail("ARTIFACT_MISSING", "The annotation's translation revision is unavailable.")
                    pair = self.r.load(db, row[0], kind="pair_revision")
                    text, anchor_ref = pair["target_text"], self.r.reference(db, row[0])
            if (a.start is None) != (a.end is None):
                fail("SCHEMA_INVALID", "An annotation range needs both start and end offsets.")
            if a.start is not None:
                if text is None or not 0 <= a.start <= a.end <= len(text) or text[a.start:a.end] != a.anchor_text:
                    fail("ANNOTATION_ANCHOR_UNRESOLVED", "The selected passage no longer matches its exact annotation range.", 409)
            elif a.anchor_text:
                fail("SCHEMA_INVALID", "Quoted anchor text needs its exact range.")
            if request.expected_revision:
                current, _ = self.r.entity(db, annotation_id, kind="annotation")
                if current["project_id"] != project_id:
                    fail("TARGET_MISMATCH", "The annotation belongs to another project.")
            record = {"schema_version": 1, "annotation_id": annotation_id, "project_id": project_id,
                      "revision": request.expected_revision + 1, "anchor_ref": anchor_ref,
                      "anchor_text_sha256": digest(text) if text is not None else None,
                      **a.model_dump(), "updated_at": now()}
            revision = self.r.put_entity(db, annotation_id, "annotation", record, request.expected_revision, project_id)
            result = {**record, "entity_version": revision}
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def list(self, project_id: str, edition_id: str | None = None, segment_id: int | None = None):
        with self.r.connection() as db:
            values = self.r.entities(db, "annotation", project_id)
            results = []
            for annotation in values:
                if edition_id and annotation["translation_edition_id"] not in {None, edition_id}:
                    continue
                if segment_id is not None and annotation["segment_id"] != segment_id:
                    continue
                stale = False
                if annotation["anchor_side"] == "target":
                    draft = self.w.draft(db, annotation["translation_edition_id"], annotation["segment_id"])
                    head = self.w.head(db, annotation["translation_edition_id"], annotation["segment_id"])
                    current_text = draft["text"] if draft else head["target_text"] if head else ""
                    stale = digest(current_text) != annotation["anchor_text_sha256"]
                results.append({**annotation, "anchor_status": "unresolved" if stale else "attached" if annotation["anchor_ref"] else "project"})
            return results
