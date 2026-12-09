"""Native backup integrity for external review records, including historical work.

Only declared record/dependency edges are authority. Quoted reference prose and
explicit unavailable-reference disclosures are data, not additional dependencies.
This verifies recoverability and identity, never interpretation or currentness.
"""

from __future__ import annotations

import json
from functools import lru_cache

from .artifact_nodes import read_artifact
from .concordance_contracts import ConcordanceEvidencePin
from .errors import KanavaError, fail
from .integrity import digest
from .review_contracts import FourPartReview, SegmentReviewRecord

KINDS = (
    "review_run",
    "external_review_session",
    "external_review_context",
    "external_review_reading",
    "segment_review",
    "external_review_verification",
    "review_shared_analysis",
)


def audit_external_reviews(db):
    """Check the retained graph without constructing services or changing storage."""
    rows = db.execute(
        "SELECT id,kind,artifact_ref FROM records WHERE kind IN (" + ",".join("?" for _ in KINDS) + ")",
        KINDS,
    ).fetchall()
    if not rows:
        return
    # This audit reads one snapshot. Resolve retained edges once instead of
    # repeatedly scanning a kind's entire history for each dependency hash.
    retained_records = {}
    for record_id, kind, ref in db.execute('SELECT id,kind,artifact_ref FROM records ORDER BY rowid'):
        retained_records.setdefault((ref, kind), record_id)
    executions = {}

    def require(condition, message):
        if not condition:
            fail("BACKUP_INTEGRITY", "External review: " + message)

    @lru_cache(maxsize=512)
    def document(ref):
        try:
            raw = read_artifact(db, ref)
        except KanavaError:
            raw = b""
        if raw is None:
            fail("BACKUP_DEPENDENCY_MISSING", f"External review artifact {ref} is missing.")
        require(digest(raw) == ref, "a retained artifact differs from its hash.")
        value = json.loads(raw)
        require(isinstance(value, dict), "a structured dependency is not an object.")
        return value

    @lru_cache(maxsize=512)
    def record(record_id, kind):
        row = db.execute("SELECT kind,artifact_ref FROM records WHERE id=?", (record_id,)).fetchone()
        if row is None:
            fail("BACKUP_DEPENDENCY_MISSING", f"External review record {record_id} is missing.")
        require(row[0] == kind, "a record dependency has the wrong kind.")
        return document(row[1]), row[1]

    def retained(ref, kind):
        record_id = retained_records.get((ref, kind))
        if record_id is None:
            fail("BACKUP_DEPENDENCY_MISSING", f"External review requires a retained {kind} record for {ref}.")
        return record(record_id, kind)[0]

    @lru_cache(maxsize=256)
    def entity(entity_id, kind):
        row = db.execute("SELECT kind,record_id,data FROM entities WHERE id=?", (entity_id,)).fetchone()
        if row is None:
            fail("BACKUP_DEPENDENCY_MISSING", f"External review entity {entity_id} is missing.")
        require(row[0] == kind, "a current entity has the wrong kind.")
        value, _ = record(row[1], kind)
        require(value == json.loads(row[2]), "a current projection differs from retained history.")
        return value

    def schema(value):
        require(value.get("schema_version") == 1, "unsupported record schema version.")

    def scope(value, run, sid=None):
        for key in ("project_id", "translation_edition_id", "text_version_id"):
            require(value.get(key) == run[key], f"a dependency has a different {key}.")
        if sid is not None:
            require(value.get("segment_id") == sid, "a dependency belongs to another passage.")

    @lru_cache(maxsize=128)
    def run_for(run_id):
        run = entity(run_id, "review_run")
        schema(run)
        require(run.get("run_id") == run_id, "a run has a different identity.")
        return run

    def member(run, sid):
        return next(
            (entry for entry in document(run["inventory_ref"])["entries"] if entry["segment_id"] == sid), None
        )

    def binding(ref, run, sid):
        value = document(ref)
        schema(value)
        scope(value, run, sid)
        require(
            value.get("source_edition_id") == run["source_edition_id"],
            "a binding has a different source edition.",
        )
        require(member(run, sid) is not None, "a binding lies outside the finite inventory.")
        source = retained(value["source_ref"], "text_version")
        require(
            source["text_version_id"] == run["text_version_id"], "a binding has a different source version."
        )
        segment = document(value["segment_ref"])
        require(
            (segment["text_version_id"], segment["segment_id"], segment["source_sha256"])
            == (run["text_version_id"], sid, value["source_sha256"]),
            "the reference to a passage is inconsistent.",
        )
        require(
            digest(segment["source_text"]) == value["source_sha256"], "a source passage hash is inconsistent."
        )
        for key in ("source_snapshot_ref", "preferred_source_snapshot_ref"):
            if value.get(key):
                snapshot = retained(value[key], "token_snapshot")
                require(
                    (snapshot["text_version_id"], snapshot["segment_id"], snapshot["side"])
                    == (run["text_version_id"], sid, "source"),
                    "source tokens have a different scope.",
                )
        draft = retained(value["draft_ref"], "draft") if value.get("draft_ref") else None
        head = retained(value["revision_ref"], "pair_revision") if value.get("revision_ref") else None
        for text in (draft, head):
            if text:
                scope(text, run, sid)
        require(
            value["draft_sequence"] == (draft["sequence"] if draft else 0),
            "a draft sequence is inconsistent.",
        )
        require(
            value["revision"] == (head["revision"] if head else 0), "an accepted revision is inconsistent."
        )
        text = draft["text"] if draft else head["target_text"] if head else ""
        require(digest(text) == value["text_sha256"], "the bound English text hash is inconsistent.")
        document(value["policy_ref"])
        return value

    def evidence(ref, run, sid):
        value = document(ref)
        schema(value)
        scope(value["scope"], run, sid)
        require(
            value["scope"]["source_edition_id"] == run["source_edition_id"],
            "evidence has another source edition.",
        )
        require(0 <= value["scope"]["neighbor_radius"] <= 10, "evidence has an unsupported neighbor scope.")
        document(value["policy_ref"])
        ids = []
        for item in value["items"]:
            ids.append(item["reference_id"])
            require(
                document(item["record_ref"]) == item["content"], "evidence differs from its retained content."
            )
            # These are application-produced dependency fields. Do not recurse
            # through imported originals, quoted bibliography or unavailable lists.
            for key in (
                "policy_ref",
                "baseline_ref",
                "imported_note_ref",
                "manifest_ref",
                "source_version_ref",
            ):
                if item.get(key):
                    document(item[key])
            for key in ("annotation_ref", "attribution_audit_ref"):
                if item.get(key):
                    document(item[key])
            content, kind = item["content"], item["kind"]
            if kind in {"current_target", "alignment"} and content.get("current_record_ref"):
                target = document(content["current_record_ref"])
                scope(target, run, content["segment_id"])
            if kind in {"source_image", "note_asset"} and content.get("availability") != "unavailable":
                raw = db.execute(
                    "SELECT 1 FROM artifacts WHERE hash=?", (content.get("bytes_ref"),)
                ).fetchone()
                if raw is None:
                    fail("BACKUP_DEPENDENCY_MISSING", "A retained external review image is missing.")
            if kind in {"bibliography", "witness"}:
                for key in ("original_record_ref", "current_record_ref"):
                    if content.get(key):
                        document(content[key])
        require(len(ids) == len(set(ids)), "an evidence inventory repeats a reference identity.")
        require(value["retrieval"]["item_count"] == len(ids), "an evidence inventory count is inconsistent.")
        return value

    def session_for(session_id, run):
        value, ref = record(session_id, "external_review_session")
        schema(value)
        roles = {
            run["lead_reviewer_id"]: "lead",
            **dict.fromkeys(run["checker_ids"], "checker"),
            **dict.fromkeys(run["adjudicator_ids"], "adjudicator"),
        }
        require(
            value.get("session_id") == session_id and value.get("run_id") == run["run_id"],
            "a session has a different run or identity.",
        )
        expected_id = (
            "review_session_"
            + digest(f"{run['run_id']}:{value['reviewer_id']}:{value['external_session_id']}")[:32]
        )
        require(
            session_id == expected_id, "a session differs from its canonical external execution identity."
        )
        require(
            roles.get(value["reviewer_id"]) == value["role"], "a session has an undeclared reviewer role."
        )
        require(
            value["reviewer_kind"] == "external_agent"
            and value["transport"] == "external"
            and value["identity_assurance"] == "external_session_declared",
            "external execution has misleading provenance.",
        )
        require(bool(value["execution_evidence"].strip()), "external execution evidence is empty.")
        execution = (run["run_id"], value["external_session_id"])
        require(
            executions.setdefault(execution, value["reviewer_id"]) == value["reviewer_id"],
            "one external execution claims two independent reviewer identities.",
        )
        return value, ref

    def context_for(context_id):
        value = entity(context_id, "external_review_context")
        require(value.get("context_id") == context_id, "a context has a different identity.")
        return value

    def correction(value, run, sid):
        before = binding(value["input_binding_ref"], run, sid)
        after = binding(value["output_binding_ref"], run, sid)
        evidence(value["output_context_ref"], run, sid)
        actor, actor_ref = session_for(value["session_id"], run)
        require(
            actor_ref == value["session_ref"]
            and actor["reviewer_id"] == value["editor_id"] == run["lead_reviewer_id"],
            "a correction has a different editor identity.",
        )
        require(
            run["edit_authority"] == "draft_corrections", "a review-only run contains an English correction."
        )
        proposal, proposal_ref = record(value["proposal_id"], "proposal")
        require(proposal_ref == value["proposal_ref"], "a correction has a different proposal reference.")
        scope(proposal, run, sid)
        require(
            proposal["request_id"] is None and proposal["attempt_id"] is None,
            "an external correction impersonates native execution.",
        )
        require(
            (proposal["base_revision"], proposal["base_draft_sequence"], proposal["base_text_sha256"])
            == (before["revision"], before["draft_sequence"], before["text_sha256"]),
            "a proposal differs from its reviewed input.",
        )
        require(
            after["draft_sequence"] == value["draft_sequence"] == before["draft_sequence"] + 1,
            "a correction has an inconsistent output sequence.",
        )

    for record_id, kind, ref in rows:
        value = document(ref)
        schema(value)
        run_id = value.get("run_id") or context_for(value["context_id"])["run_id"]
        run = run_for(run_id)
        if kind == "review_run":
            require(value == run, "a retained run differs from its immutable declaration.")
            participants = [run["lead_reviewer_id"], *run["checker_ids"], *run["adjudicator_ids"]]
            require(len(participants) == len(set(participants)), "a run repeats a participant identity.")
            project = entity(run["project_id"], "project")
            edition = entity(run["translation_edition_id"], "translation_edition")
            source = entity(run["source_edition_id"], "source_edition")
            require(
                project["project_id"] == edition["project_id"] == source["project_id"] == run["project_id"],
                "a run's native identities belong to different projects.",
            )
            inventory = document(run["inventory_ref"])
            schema(inventory)
            manifest = retained(inventory["manifest_ref"], "manifest")
            require(
                manifest["text_version_id"] == run["text_version_id"],
                "the inventory has a different source manifest.",
            )
            available = {item["segment_id"] for item in manifest["segments"]}
            ids = [item["segment_id"] for item in inventory["entries"]]
            require(
                len(ids) == run["expected"] > 0 and len(ids) == len(set(ids)) and set(ids) <= available,
                "the passage inventory is incomplete or inconsistent.",
            )
            document(run["instructions_ref"])
            for entry in inventory["entries"]:
                bound = binding(entry["binding_ref"], run, entry["segment_id"])
                expected_kind = (
                    "draft"
                    if bound["draft_ref"]
                    else "accepted_revision"
                    if bound["revision_ref"]
                    else "untranslated"
                )
                require(
                    entry["input_kind"] == expected_kind, "an inventory misstates its working input kind."
                )
                if entry.get("external_pair"):
                    mapped = entry["external_pair"]
                    package, package_ref = record(mapped["package_id"], "completed_package")
                    require(
                        package_ref == mapped["package_ref"],
                        "an external pair has a different package reference.",
                    )
                    require(
                        package["result"]["edition_id"] == run["translation_edition_id"],
                        "an external pair maps to another edition.",
                    )
                    require(
                        any(
                            item["segment_id"] == entry["segment_id"]
                            and item["pair_id"] == mapped["pair_id"]
                            and item["baseline_ref"] == mapped["baseline_ref"]
                            for item in package["result"]["mappings"]
                        ),
                        "an imported source and translation pair has different links.",
                    )
                    document(mapped["baseline_ref"])
        elif kind == "external_review_session":
            session_for(record_id, run)
        elif kind == "external_review_context":
            current = context_for(value["context_id"])
            # Old exposure/page snapshots remain valid after later pages arrive.
            require(
                all(
                    current[key] == value[key]
                    for key in ("run_id", "segment_id", "context_ref", "binding_ref", "session_ref")
                ),
                "historical context identity changed.",
            )
            sid = value["segment_id"]
            require(value["project_id"] == run["project_id"], "a context has another project.")
            actor, actor_ref = session_for(value["session_id"], run)
            require(
                actor_ref == value["session_ref"] and actor["reviewer_id"] == value["reviewer_id"],
                "a context has another reviewer.",
            )
            binding(value["binding_ref"], run, sid)
            evidence(value["context_ref"], run, sid)
            concordance_ref = value.get("concordance_evidence_ref")
            require(
                concordance_ref == current.get("concordance_evidence_ref"),
                "historical concordance evidence changed.",
            )
            if concordance_ref:
                cited = document(concordance_ref)
                schema(cited)
                entries = cited["items"]
                require(1 <= len(entries) <= 5, "a context has an invalid concordance evidence count.")
                for item in entries:
                    excerpt = document(item["record_ref"])
                    pin = ConcordanceEvidencePin.model_validate(excerpt["pin"])
                    require(
                        item["reference_id"] == "concordance_" + item["record_ref"]
                        and item["kind"] == "concordance"
                        and item["source_first"] is True
                        and excerpt == item["content"],
                        "concordance evidence differs from the retained excerpt.",
                    )
                    start = excerpt["context_start"]
                    require(
                        excerpt["locator"]["path"] == pin.path
                        and excerpt["match_span"] == [pin.start, pin.end]
                        and 0 <= start <= pin.start < pin.end <= start + len(excerpt["tibetan"]),
                        "concordance evidence has inconsistent source offsets.",
                    )
            require(
                value["instructions_ref"] == run["instructions_ref"],
                "a context uses different review instructions.",
            )
            if value.get("reading_ref"):
                reading = retained(value["reading_ref"], "external_review_reading")
                require(
                    (reading["context_id"], reading["context_ref"], reading["session_ref"])
                    == (value["context_id"], value["context_ref"], value["session_ref"]),
                    "an initial reading has another context.",
                )
            if value.get("prior_review_ref"):
                prior = retained(value["prior_review_ref"], "segment_review")
                require(
                    (prior["run_id"], prior["segment_id"]) == (run["run_id"], sid),
                    "a previous decision has another scope.",
                )
            if value.get("subject_ref"):
                subject = document(value["subject_ref"])
                document(subject["decision_ref"])
                evidence(subject["output_context_ref"], run, sid)
                require(
                    bool(value.get("prior_review_ref")),
                    "an output subject has no retained prior disposition.",
                )
                prior = retained(value["prior_review_ref"], "segment_review")
                prior_output = (
                    prior["correction"]["output_context_ref"]
                    if prior.get("correction")
                    else prior["context_ref"]
                )
                require(
                    subject == {"decision_ref": prior["decision_ref"], "output_context_ref": prior_output},
                    "an output subject differs from its retained prior disposition.",
                )
        elif kind == "external_review_reading":
            ctx = context_for(value["context_id"])
            require(
                (ctx["context_ref"], ctx["session_ref"], ctx["reading_ref"])
                == (value["context_ref"], value["session_ref"], ref),
                "an initial reading has another context or session.",
            )
        elif kind == "segment_review":
            SegmentReviewRecord.model_validate(value)
            expected_id = "segment_review_" + digest(f"{run['run_id']}:{value['segment_id']}")[:32]
            require(value["record_id"] == expected_id, "a disposition refers to a different passage.")
            scope(value, run, value["segment_id"])
            ctx = context_for(value["context_id"])
            require(
                (ctx["run_id"], ctx["segment_id"], ctx["context_ref"], ctx["session_ref"], ctx["purpose"])
                == (run["run_id"], value["segment_id"], value["context_ref"], value["session_ref"], "review"),
                "a disposition has another review context.",
            )
            actor = retained(value["session_ref"], "external_review_session")
            require(
                actor["reviewer_id"] == value["reviewer_id"], "a disposition has another reviewer identity."
            )
            decision = document(value["decision_ref"])
            schema(decision)
            for key in (
                "question",
                "alternatives",
                "evidence",
                "decision",
                "outcome",
                "severity",
                "confidence",
                "cited_reference_ids",
                "exact_edit",
                "context_id",
                "session_ref",
            ):
                require(decision[key] == value[key], f"a disposition differs from its retained {key}.")
            require(
                decision["binding_ref"] == ctx["binding_ref"]
                and decision["reading_ref"] == ctx["reading_ref"],
                "a disposition has another input binding or reading.",
            )
            require(bool(ctx["reading_ref"]), "a disposition has no retained initial source reading.")
            for ident in value["shared_analysis_ids"]:
                shared, _ = record(ident, "review_shared_analysis")
                require(
                    shared["run_id"] == run["run_id"] and value["segment_id"] in shared["segment_ids"],
                    "a shared analysis has another scope.",
                )
            for ident in value["verification_ids"]:
                check, _ = record(ident, "external_review_verification")
                require(
                    (check["run_id"], check["segment_id"], check["record_id"])
                    == (run["run_id"], value["segment_id"], value["record_id"]),
                    "a verification has another disposition scope.",
                )
            require(
                set(value["resolved_verification_ids"]) <= set(value["verification_ids"]),
                "an adjudication resolves an unknown check.",
            )
            for item in [
                *value.get("correction_history", []),
                *([value["correction"]] if value.get("correction") else []),
            ]:
                correction(item, run, value["segment_id"])
            if value.get("previous_record_ref"):
                previous = retained(value["previous_record_ref"], "segment_review")
                require(
                    previous["record_id"] == value["record_id"],
                    "disposition history crosses authoritative records.",
                )
            require(
                entity(value["record_id"], "segment_review")["record_id"] == value["record_id"],
                "a disposition has no authoritative current record.",
            )
        elif kind == "external_review_verification":
            require(
                value["verification_id"] == record_id, "a check differs from its immutable record identity."
            )
            FourPartReview.model_validate(
                {key: value[key] for key in ("question", "alternatives", "evidence", "decision")}
            )
            ctx = context_for(value["context_id"])
            require(
                (
                    ctx["run_id"],
                    ctx["segment_id"],
                    ctx["context_ref"],
                    ctx["binding_ref"],
                    ctx["reading_ref"],
                    ctx["session_ref"],
                    ctx["subject_ref"],
                    ctx["purpose"],
                )
                == (
                    run["run_id"],
                    value["segment_id"],
                    value["context_ref"],
                    value["binding_ref"],
                    value["reading_ref"],
                    value["session_ref"],
                    value["subject_ref"],
                    "verification",
                ),
                "a check has another source reading, output or session.",
            )
            canonical = entity(value["record_id"], "segment_review")
            require(
                (canonical["run_id"], canonical["segment_id"]) == (run["run_id"], value["segment_id"]),
                "a check has another canonical disposition.",
            )
            actor = retained(value["session_ref"], "external_review_session")
            require(actor["reviewer_id"] == value["reviewer_id"], "a check has another reviewer identity.")
            require(
                bool(ctx["reading_ref"]) and bool(ctx["prior_review_ref"]),
                "a check has no retained source reading or disposition.",
            )
            prior = retained(ctx["prior_review_ref"], "segment_review")
            history = prior.get("correction_history", [])
            editor = history[-1]["editor_id"] if history else prior["reviewer_id"]
            independence = (
                "self_check"
                if value["reviewer_id"] in {editor, prior["reviewer_id"]}
                else "independent_declared_identity"
            )
            require(
                value["independence"] == independence
                and value["identity_assurance"] == "external_session_declared",
                "a check misstates its declared reviewer independence.",
            )
        elif kind == "review_shared_analysis":
            require(
                value["analysis_id"] == record_id,
                "a shared analysis differs from its immutable record identity.",
            )
            ids = value["segment_ids"]
            require(
                len(ids) >= 2 and len(ids) == len(set(ids)), "a shared construction has an invalid scope."
            )
            require(
                sorted(ids) == sorted(item["segment_id"] for item in value["bindings"]),
                "shared construction bindings are incomplete.",
            )
            ctx = context_for(value["context_id"])
            require(
                ctx["run_id"] == run["run_id"] and ctx["segment_id"] in ids,
                "a shared construction has another originating context.",
            )
            require(
                (value["context_ref"], value["session_ref"], value["reading_ref"])
                == (ctx["context_ref"], ctx["session_ref"], ctx["reading_ref"]),
                "a shared construction has another source reading or external session.",
            )
            require(
                bool(ctx["reading_ref"])
                and set(ids) <= set(document(ctx["context_ref"])["scope"]["segment_ids"]),
                "shared construction members were not in the retained source window.",
            )
            for item in value["bindings"]:
                binding(item["binding_ref"], run, item["segment_id"])
