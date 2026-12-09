"""Revalidate word links using the accepted revision's retained mode."""

import json

from .artifact_nodes import read_artifact
from .contracts import PairRevision
from .errors import fail
from .integrity import validate_alignment


def _document(db, ref):
    raw = read_artifact(db, ref)
    if raw is None:
        fail("ARTIFACT_MISSING", f"Required artifact {ref} is missing.", 404)
    return json.loads(raw)


def _accepted_with_matching_off(db, pair):
    while True:
        change = _document(db, pair.change_record_ref)
        candidate = _document(db, change["after_ref"])
        if candidate.get("word_matching") == "off":
            return True
        if candidate.get("mode") != "carry_forward":
            break
        pair = PairRevision.model_validate(_document(db, candidate["memory_record_ref"]))

    if pair.origin != "ai":
        return False
    # Older AI revisions used the project setting at acceptance without recording it on the change.
    # Event sequence identifies the exact project state even when a switch shares the same timestamp.
    row = db.execute(
        (
            "SELECT json_extract(project.content, '$.word_matching')\n"
            "        FROM events accepted JOIN artifacts acceptance ON "
            "acceptance.hash=accepted.artifact_ref\n"
            "        JOIN events saved ON saved.entity_id=? AND saved.kind='project.saved' AND "
            "saved.sequence<accepted.sequence\n"
            "        JOIN artifacts snapshot ON snapshot.hash=saved.artifact_ref\n"
            "        JOIN records record ON record.id=json_extract(snapshot.content, '$.record_id') AND "
            "record.kind='project'\n"
            "        JOIN artifacts project ON project.hash=record.artifact_ref\n"
            "        WHERE accepted.entity_id=? AND accepted.kind='translation.accepted'\n"
            "            AND json_extract(acceptance.content, '$.pair_revision_id')=?\n"
            "        ORDER BY saved.sequence DESC LIMIT 1"
        ),
        (pair.project_id, pair.translation_edition_id, pair.pair_revision_id),
    ).fetchone()
    return row is not None and row[0] == 0


def validate_accepted_alignment(db, pair, source, target, profiles):
    if not pair.alignment and _accepted_with_matching_off(db, pair):
        return []
    return validate_alignment(source, target, pair.alignment, profiles)
