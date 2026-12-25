"""One revision-bound evidence projection for readers, translators and reviewers."""

from __future__ import annotations

from bisect import bisect_right

from .errors import fail
from .golden_collation import passage_variants, reading_form


def place_in(witness, start, end):
    """
    Where a reading is in its witness: the page locators its range covers, and whether the witness has a
    page map at all. Without one, the witness's own locator stands for the whole of it and does not place
    the reading.
    """
    return {"locators": locators_at(witness, start, end), "located": bool(witness.get("locators"))}


def locators_at(witness, start, end):
    labels = witness.get("locators", [])
    if not labels:
        return [witness["locator"]] if witness.get("locator") else []
    positions = [label["start"] for label in labels]
    first = max(0, bisect_right(positions, start) - 1)
    last = max(first + 1, bisect_right(positions, max(start, end - 1)))
    return list(dict.fromkeys(label["locator"] for label in labels[first:last]))


def discussion_target(segments, positions, start, end):
    section = segments[max(0, bisect_right(positions, start) - 1)]
    lo = min(len(section.source_text), start - section.source_start)
    hi = min(len(section.source_text), end - section.source_start)
    return {"segment_id": section.segment_id, "start": lo, "end": hi, "text": section.source_text[lo:hi]}


def discussion_notes(repo, db, edition_id, discussion):
    # Bind the project and source too, so annotation_pair seeks just this passage. The discussion
    # edition still identifies the base after handoff, even when it has since been archived.
    rows = db.execute(
        """SELECT n.record_id FROM entities e JOIN entities n ON n.project_id=e.project_id
        AND json_extract(n.data,'$.text_version_id')=json_extract(e.data,'$.text_version_id')
        WHERE e.id=? AND n.kind='annotation' AND json_extract(n.data,'$.segment_id')=?
        AND json_extract(n.data,'$.translation_edition_id')=e.id
        AND json_extract(n.data,'$.anchor_side')='source' AND json_extract(n.data,'$.start')=?
        AND json_extract(n.data,'$.end')=? ORDER BY n.updated_at,n.id""",
        (edition_id, discussion["segment_id"], discussion["start"], discussion["end"]),
    )
    notes = []
    for row in rows:
        note = repo.load(db, row[0], kind="annotation")
        notes.append(
            {key: note[key] for key in ("annotation_id", "parent_annotation_id", "body", "actor", "state")}
            | {"annotation_ref": repo.reference(db, row[0])}
        )
    return notes


def source_evidence(workspace, db, source, segment):
    if not source.golden_edition_ref:
        return None
    if source.text_version_id != segment.text_version_id:
        fail("TARGET_MISMATCH", "The source evidence must bind to the exact passage version.")
    repo = workspace.repo
    evidence = repo.document(db, source.golden_edition_ref)
    if evidence["source_sha256"] != source.source_sha256:
        fail("INTEGRITY_CHECK_FAILED", "The Golden Edition evidence identifies different source text.", 500)
    witnesses = {item["witness_id"]: item for item in evidence["witnesses"]}
    variants = passage_variants(
        evidence["variants"], segment.source_start, segment.source_end, len(source.source_text)
    )
    comparison = []
    base_version_id, edition_id = evidence["base_version_id"], evidence["discussion_edition_id"]
    if edition_id:
        # Where the base's passages were split or merged since, its notes went along (passage_moves.py).
        discussion = workspace.latest_edition(db, edition_id)
        if discussion.translation_edition_id != edition_id:
            base_version_id, edition_id = discussion.text_version_id, discussion.translation_edition_id
    base, _ = workspace.manifest(db, base_version_id)
    starts = [item.source_start for item in base.segments]
    for variant in variants:
        decision = evidence["decisions"][str(variant["variant_id"])]
        readings = []
        for reading in variant["readings"]:
            readings.append(
                {
                    **reading,
                    "attestations": [
                        {
                            **attestation,
                            **place_in(
                                witnesses[attestation["witness_id"]], attestation["start"], attestation["end"]
                            ),
                        }
                        for attestation in reading["attestations"]
                    ],
                }
            )
        discussion = discussion_target(base.segments, starts, variant["base_start"], variant["base_end"])
        discussion["notes"] = discussion_notes(repo, db, edition_id, discussion)
        comparison.append(
            {
                **variant,
                "readings": readings,
                "decision": decision,
                "discussion": discussion,
                "form": reading_form(variant["readings"]),
            }
        )
    relevant = {
        a["witness_id"]
        for variant in comparison
        for reading in variant["readings"]
        for a in reading["attestations"]
    }
    relevant.add(evidence["base_witness_id"])
    return {
        "edition_ref": source.golden_edition_ref,
        "text_version_id": source.text_version_id,
        "source_sha256": source.source_sha256,
        "segment_id": segment.segment_id,
        "strategy": evidence["strategy"],
        "base_witness_id": evidence["base_witness_id"],
        "preparation_id": evidence["preparation_id"],
        "review": evidence["review"],
        "witnesses": [
            {key: value for key, value in item.items() if key != "locators"} for item in evidence["witnesses"]
        ],
        "variants": comparison,
        "discussion_edition_id": evidence.get("discussion_edition_id"),
    }
