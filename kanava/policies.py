"""Versioned terminology/guidelines, explicit precedence and segment-level impact."""
from __future__ import annotations

import json

import regex

from .contracts import Guidelines, PolicyInput, Project, TranslationEdition
from .domain import Workspace
from .errors import fail
from .integrity import digest, json_bytes
from .storage import now

BASELINE = "Preserve the source's meaning, qualifications, negation and uncertainty. Use modern, readable language. User style is otherwise unspecified."


class Policies:
    def __init__(self, workspace: Workspace):
        self.w, self.r = workspace, workspace.repo

    def save(self, policy_id: str, request: PolicyInput, operation_id: str) -> dict:
        payload = {"policy_id": policy_id, "request": request.model_dump()}
        with self.r.transaction() as db:
            previous = self.r.operation(db, operation_id, payload)
            if previous is not None:
                return previous
            project_id = None
            if request.scope == "global":
                if request.scope_id is not None:
                    fail("SCHEMA_INVALID", "Global collections do not have a project or edition scope ID.")
            elif request.scope == "project":
                project, _ = self.r.entity(db, request.scope_id, Project, "project")
                project_id = project.project_id
            else:
                edition = self.w.edition(db, request.scope_id)
                project_id = edition.project_id
            if len({e.entry_id for e in request.entries}) != len(request.entries):
                fail("SCHEMA_INVALID", "Glossary entry IDs must be unique within a collection.")
            existing = db.execute("SELECT kind FROM entities WHERE id=?", (policy_id,)).fetchone()
            if existing:
                old, _ = self.r.entity(db, policy_id, kind="policy")
                if (old["scope"], old["scope_id"]) != (request.scope, request.scope_id):
                    fail("POLICY_CONFLICT", "A collection's scope is fixed; copy it to create another scope.")
            record = {"schema_version": 1, "policy_id": policy_id, **request.model_dump(exclude={"expected_revision"}),
                      "revision": request.expected_revision + 1, "updated_at": now()}
            revision = self.r.put_entity(db, policy_id, "policy", record, request.expected_revision, project_id)
            result = {"policy": record, "entity_version": revision}
            self.r.finish_operation(db, operation_id, payload, result)
            return result

    def effective(self, db, edition: TranslationEdition) -> dict:
        selection, _ = self.r.setting(db, edition.project_id, "shared_policies", None)
        collections = []
        for item in self.r.entities(db, "policy"):
            if not item["active"]:
                continue
            scope = item["scope"]
            if ((scope == "project" and item["scope_id"] != edition.project_id)
                    or (scope == "edition" and item["scope_id"] != edition.translation_edition_id)
                    or (scope == "global" and selection is not None and item["policy_id"] not in selection)):
                continue
            item.pop("entity_version", None)
            # An exact copy is retained in every effective snapshot, independently of mutable selection.
            collections.append(item)
        collections.sort(key=lambda c: ({"global": 0, "project": 1, "edition": 2}[c["scope"]], c["policy_id"]))
        candidates: dict[tuple, list] = {}
        guides, conflicts = [], []
        for collection in collections:
            rank = {"global": 0, "project": 1, "edition": 2}[collection["scope"]]
            for entry in collection["entries"]:
                if not entry["active"] or entry["language"].lower() != edition.target_language.lower():
                    continue
                key = (entry["headword"], entry["context"])
                item = {**entry, "collection_id": collection["policy_id"], "collection_revision": collection["revision"], "precedence": rank}
                current = candidates.get(key, [])
                if not current or current[0]["precedence"] < rank:
                    candidates[key] = [item]
                elif current[0]["precedence"] == rank:
                    candidates[key].append(item)
            sections = {key: value for key, value in collection["guidelines"].items() if value.strip()}
            if sections:
                guides.append({"collection_id": collection["policy_id"], "precedence": rank, "sections": sections})
        entries = []
        for key in sorted(candidates):
            items = candidates[key]
            mandatory = {e["preferred"] for e in items if e["mandatory"]}
            if len(mandatory) > 1:
                conflicts.append({"headword": key[0], "context": key[1], "entry_ids": [e["entry_id"] for e in items],
                                  "message": "Equal-precedence mandatory renderings disagree."})
            entries.extend(items)
        return {"schema_version": 1, "translation_edition_id": edition.translation_edition_id,
                "target_language": edition.target_language, "baseline": BASELINE, "collections": collections,
                "entries": entries, "guidelines": guides, "conflicts": conflicts}

    def pin(self, db, edition: TranslationEdition) -> str:
        return self.r.artifact(db, self.effective(db, edition))

    @staticmethod
    def applicable(snapshot: dict, source: str) -> list[dict]:
        return [entry for entry in snapshot["entries"] if any(term and term in source for term in [entry["headword"], *entry["aliases"]])]

    def fingerprint(self, snapshot: dict, source: str) -> str:
        # Collection version changes alone do not invalidate unrelated segments.
        entries = [{k: v for k, v in e.items() if k not in {"collection_revision", "collection_id", "entry_id"}}
                   for e in self.applicable(snapshot, source)]
        sections = [{"precedence": g["precedence"], "sections": g["sections"]} for g in snapshot["guidelines"]]
        return digest(json_bytes({"baseline": snapshot["baseline"], "language": snapshot["target_language"],
                                  "entries": sorted(entries, key=lambda e: json_bytes(e)), "guidelines": sections}))

    def status(self, db, edition: TranslationEdition, source: str, policy_ref: str) -> dict:
        retained = self.r.document(db, policy_ref)
        current = self.effective(db, edition)
        return {"outdated": self.fingerprint(retained, source) != self.fingerprint(current, source),
                "current_ref": digest(json_bytes(current)), "retained_ref": policy_ref,
                "conflicts": [c for c in current["conflicts"] if c["headword"] in source]}

    def checks(self, snapshot: dict, source: str, target: str) -> list[dict]:
        findings = []
        folded = target.casefold()
        def occurs(form):
            return bool(form and regex.search(r"(?<![\p{L}\p{M}\p{N}])" + regex.escape(form.casefold()) + r"(?![\p{L}\p{M}\p{N}])", folded))
        for entry in self.applicable(snapshot, source):
            forms = [entry["preferred"], *entry["allowed"]]
            if entry["mandatory"] and not any(occurs(form) for form in forms):
                findings.append({"code": "TERMINOLOGY_REVIEW", "entry_id": entry["entry_id"],
                                 "headword": entry["headword"], "message": f"Preferred rendering '{entry['preferred']}' was not found; review context and inflection."})
            for form in entry["discouraged"]:
                if occurs(form):
                    findings.append({"code": "DISCOURAGED_RENDERING", "entry_id": entry["entry_id"],
                                     "headword": entry["headword"], "message": f"Discouraged rendering '{form}' occurs in the translation."})
        return findings

    def impact(self, policy_id: str) -> dict:
        with self.r.connection() as db:
            policy, _ = self.r.entity(db, policy_id, kind="policy")
            affected = []
            for row in db.execute("SELECT h.edition_id,h.segment_id,h.record_id FROM heads h ORDER BY h.edition_id,h.segment_id"):
                edition = self.w.edition(db, row[0])
                if policy["scope"] == "project" and policy["scope_id"] != edition.project_id:
                    continue
                if policy["scope"] == "edition" and policy["scope_id"] != edition.translation_edition_id:
                    continue
                head = self.r.load(db, row[2], kind="pair_revision")
                source = self.w.segment(db, edition.text_version_id, row[1]).source_text
                status = self.status(db, edition, source, head["policy_snapshot_ref"])
                if status["outdated"]:
                    affected.append({"project_id": edition.project_id, "edition_id": edition.translation_edition_id,
                                     "edition_name": edition.name, "segment_id": row[1], "revision": head["revision"],
                                     "source": source, "target": head["target_text"], **status})
            return {"policy_id": policy_id, "affected": affected}

    def list(self):
        with self.r.connection() as db:
            return self.r.entities(db, "policy")

    def import_json(self, text: str, scope: str, scope_id: str | None, accept: bool = False,
                    operation_id: str | None = None):
        try:
            data = json.loads(text)
            if isinstance(data, list):
                data = {"name": "Imported glossary", "entries": data, "guidelines": Guidelines().model_dump()}
            request = PolicyInput.model_validate({"name": data.get("name", "Imported glossary"), "scope": scope,
                                                  "scope_id": scope_id, "entries": data.get("entries", []),
                                                  "guidelines": data.get("guidelines", {})})
        except (ValueError, TypeError, AttributeError) as exc:
            fail("SCHEMA_INVALID", f"Glossary import could not be read: {exc}")
        seen, duplicates = {}, []
        for e in request.entries:
            key = (e.headword, e.language, e.context)
            if key in seen:
                duplicates.append({"headword": e.headword, "entry_ids": [seen[key], e.entry_id]})
            seen[key] = e.entry_id
        preview = {"request": request.model_dump(), "duplicates": duplicates, "count": len(request.entries)}
        if accept:
            if not operation_id:
                fail("SCHEMA_INVALID", "A stable import operation ID is required.")
            return self.save("policy_" + digest(operation_id)[:32], request, operation_id)
        return preview
