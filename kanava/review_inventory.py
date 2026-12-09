"""Frozen current-working-text inventory for the terminology QC integration.

This exposes existing literal policy candidates and exact source occurrences.
It does not turn missing/coarse alignment or similarity into a lexical verdict.
"""

from .errors import fail
from .integrity import digest, json_bytes


def terminology_inventory(review, run_id, offset=0, limit=50):
    if offset < 0 or not 1 <= limit <= 200:
        fail("SCHEMA_INVALID", "Terminology inventory pages require offset >= 0 and limit 1–200.")
    with review.r.connection() as db:
        run = review.load_run(db, run_id)
        entries = review.r.document(db, run["inventory_ref"])["entries"]
        items, kinds = [], {"draft": 0, "accepted_revision": 0, "untranslated": 0}
        for entry in entries:
            kinds[entry["input_kind"]] += 1
        for entry in entries[offset : offset + limit]:
            binding = review.r.document(db, entry["binding_ref"])
            segment = review.r.document(db, binding["segment_ref"])
            current = (
                review.r.document(db, binding["draft_ref"] or binding["revision_ref"])
                if binding["draft_ref"] or binding["revision_ref"]
                else None
            )
            target = (current["text"] if binding["draft_ref"] else current["target_text"]) if current else ""
            policy = review.r.document(db, binding["policy_ref"])
            applicable = review.s.policies.applicable(policy, segment["source_text"])
            occurrences = []
            for row in applicable:
                for word in dict.fromkeys([row["headword"], *row["aliases"]]):
                    if not word:
                        continue
                    start = segment["source_text"].find(word)
                    while start >= 0:
                        occurrence = {
                            "entry_id": row["entry_id"],
                            "collection_id": row["collection_id"],
                            "source_start": start,
                            "source_end": start + len(word),
                            "source_text": word,
                            "governing_row": row,
                            "governing_row_ref": review.r.artifact(db, row),
                        }
                        occurrence["occurrence_id"] = digest(
                            json_bytes({"binding_ref": entry["binding_ref"], **occurrence})
                        )
                        occurrences.append(occurrence)
                        start = segment["source_text"].find(word, start + 1)
            alignment = current.get("alignment") if current else None
            if alignment is None:
                state, code = "missing", "ALIGNMENT_INCOMPLETE"
            elif binding["draft_ref"] and not current.get("alignment_valid"):
                state, code = "invalid", "ALIGNMENT_INVALID"
            else:
                state, code = "present_not_independently_validated", "ALIGNMENT_REVIEW_REQUIRED"
            findings = [
                {
                    "category": "alignment",
                    "code": code,
                    "message": (
                        "Fine source-to-target alignment has not been established for this frozen review "
                        "input; no occurrence-level lexical verdict is asserted."
                    ),
                }
            ]
            candidates = review.s.policies.checks(policy, segment["source_text"], target) if current else []
            items.append(
                {
                    **entry,
                    "binding": binding,
                    "source_text": segment["source_text"],
                    "target_text": target,
                    "occurrences": occurrences,
                    "alignment": alignment,
                    "alignment_state": state,
                    "findings": findings,
                    "segment_presence_candidates": candidates,
                    "candidate_method": "existing literal segment presence check",
                    "calibrated": False,
                    "lexical_verdict": "not_checked",
                    "unlisted_word_consistency": "not_checked",
                    "contextual_departures": "review_record_required",
                }
            )
        return {
            "run_id": run_id,
            "inventory_ref": run["inventory_ref"],
            "selection": "frozen_current_working_edition",
            "input_kinds": kinds,
            "items": items,
            "total": len(entries),
            "offset": offset,
            "next_offset": offset + len(items) if offset + len(items) < len(entries) else None,
            "alignment_aware_qc_complete": False,
            "semantic_review_may_proceed": True,
            "not_checked": [
                "alignment-aware lexical meaning",
                "unlisted-word consistency",
                "ranking calibration",
            ],
            "historical_revisions_counted_as_independent_usages": False,
        }
