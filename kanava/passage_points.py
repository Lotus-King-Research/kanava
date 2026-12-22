(
    """A passage's points: what the current review, the translator and Kanava's checks raise about its """
    "accepted wording.\n"
    "\n"
    "Every point can be answered the same way (Q13 in docs/history/WEAK-SPOTS-20261207.md): its suggested "
    "wording used, the\n"
    "wording kept as it is (with an optional reason), the translator asked, or a reply written. Points that "
    "name the same\n"
    "words merge into one point with every voice, answered once (T5). A decision is recorded per point and "
    "attributed to\n"
    "whoever made it. It is bound to the accepted revision and to the exact evidence it answered, so a new "
    "revision or a new\n"
    "review makes new points and an old decision never carries over to them. Marking Ready keeps what is "
    "still open and\n"
    "records it so; withdrawing Ready withdraws those records and nothing else (Q14)."
)

import json
import re

from .errors import fail
from .integrity import digest, json_bytes, strict_text
from .storage import editor_actor, now

KEY = "points:{}"
REASON_LIMIT = 2000


def _suggestion(finding, revision, proposals, matched):
    (
        """The suggestion a finding made, among the passage's suggestions: made on the same revision, with """
        "the same reason and\n"
        "wording and, for a finding on one span, the same span. The newest answers first, so an earlier "
        "round's suggestion stays\n"
        "with that round; each suggestion answers one finding."
    )
    if not finding or finding.get("suggestion") is None:
        return None
    spans = finding["target_spans"]
    for proposal in reversed(proposals):
        if (
            proposal["proposal_id"] not in matched
            and proposal.get("base_revision") == revision
            and proposal["reason"] == finding["note"]
            and proposal["new_text"] == finding["suggestion"]
            and (
                len(spans) != 1
                or (proposal["start"], proposal["end"]) == (spans[0]["start"], spans[0]["end"])
            )
        ):
            matched.add(proposal["proposal_id"])
            return proposal["proposal_id"]
    return None


def _linked_words(head, path, tokens):
    (
        """The words a word-link note was about (weak spots T9): its group's Tibetan tokens and English """
        "spans, one span per\n"
        "run of words with only spaces between them. Read only to find the answers recorded while such "
        "notes were points\n"
        "(_from_linked)."
    )
    match = re.fullmatch(r"alignment\[(\d+)\]", path or "")
    groups = head.get("alignment") or []
    if not match or not tokens or int(match.group(1)) >= len(groups):
        return [], []
    group, at = groups[int(match.group(1))], {token["token_id"]: token for token in tokens}
    text, spans = head["target_text"], []
    for token in sorted(
        (at[i] for i in group["target_token_ids"] if i in at), key=lambda token: token["start"]
    ):
        if spans and not text[spans[-1]["end"] : token["start"]].strip():
            spans[-1]["end"] = token["end"]
        else:
            spans.append({"start": token["start"], "end": token["end"]})
    return sorted(group["source_token_ids"]), spans


def voices(head, reviews, terminology, conflicts, proposals=(), *, link_notes=(), target_tokens=None):
    (
        """Everything said about the accepted wording that is still owed an answer, in the order the """
        "Review tab tells it:\n"
        "the current reviews' findings, the translator's own doubts, then Kanava's checks. A glossary "
        "check names its term\n"
        "and rendering (T9).\n"
        "\n"
        "`link_notes` gives the voices as they were while every word was linked: the notes on a revision's "
        "word links were\n"
        "checks then, and one about the same words as a finding made one point with it (T5)."
    )
    found, matched = [], set()
    for review in reviews:
        if review.get("superseded") or (review["outcome"] == "pass" and not review["findings"]):
            continue
        who = "reviewer" if review["reviewer_kind"] == "ai" else "you"
        outcome = (
            "uncertain"
            if review["outcome"] == "uncertain"
            else "changes"
            if review["outcome"] != "pass"
            else None
        )
        # A review that is not a pass but names nothing in particular is one point about the whole passage.
        for index, finding in enumerate(review["findings"] or [None]):
            found.append(
                {
                    "kind": "finding",
                    "who": who,
                    "outcome": outcome,
                    "review_event_id": review["review_event_id"],
                    "index": index,
                    "code": finding["code"] if finding else None,
                    "note": finding["note"] if finding else "",
                    "suggestion": finding.get("suggestion") if finding else None,
                    "proposal_id": _suggestion(finding, head["revision"], proposals, matched),
                    "source_token_ids": sorted(finding["source_token_ids"]) if finding else [],
                    "target_spans": [{"start": s["start"], "end": s["end"]} for s in finding["target_spans"]]
                    if finding
                    else [],
                    "created_at": review.get("created_at"),
                }
            )
    for index, issue in enumerate(head.get("translation_issues") or []):
        found.append(
            {
                "kind": "doubt",
                "who": "translator",
                "index": index,
                "code": issue["code"],
                "note": issue["note"],
                "source_token_ids": sorted(issue["source_token_ids"]),
                "target_spans": [],
                "created_at": head.get("created_at"),
            }
        )
    checks = [
        (d["code"], d["message"], None, {}, _linked_words(head, d.get("path"), target_tokens))
        for d in link_notes
    ]
    checks += [
        (
            t["code"],
            t["message"],
            t.get("entry_id"),
            {"headword": t.get("headword"), "form": t.get("form")},
            ([], []),
        )
        for t in terminology
    ]
    checks += [
        ("POLICY_CONFLICT", c["message"], c.get("entry_id"), {"headword": c.get("headword")}, ([], []))
        for c in conflicts
    ]
    said = set()
    for index, (code, message, entry_id, term, (source_ids, spans)) in enumerate(checks):
        voice = {
            "kind": "check",
            "who": "checks",
            "index": index,
            "code": code,
            "note": message,
            "entry_id": entry_id,
            **{key: value for key, value in term.items() if value},
            "source_token_ids": source_ids,
            "target_spans": spans,
            "created_at": head.get("created_at"),
        }
        # The same check twice is one voice: its place among the checks does not name it (#393).
        if (said_once := json_bytes(_identity(voice))) not in said:
            said.add(said_once)
            found.append(voice)
    return found


def _overlaps(a, b):
    if set(a["source_token_ids"]) & set(b["source_token_ids"]):
        return True
    return any(
        x["start"] < y["end"] and y["start"] < x["end"] for x in a["target_spans"] for y in b["target_spans"]
    )


def merge(found, *, checks_join=True):
    (
        """Voices that name overlapping words are one point (T5). Voices about no words in particular, """
        "the whole\n"
        "passage, stay apart. Without `checks_join`, as points were made before #393, every check stays "
        "apart."
    )
    groups = []
    for order, voice in enumerate(found):
        anchored = (checks_join or voice["kind"] != "check") and bool(
            voice["source_token_ids"] or voice["target_spans"]
        )
        joined = (
            [
                group
                for group in groups
                if group["anchored"]
                and anchored
                and any(_overlaps(voice, other) for _, other in group["voices"])
            ]
            if anchored
            else []
        )
        if not joined:
            groups.append({"anchored": anchored, "voices": [(order, voice)]})
            continue
        first = joined[0]
        first["voices"].append((order, voice))
        for other in joined[1:]:
            first["voices"].extend(other["voices"])
            groups.remove(other)
    return [[voice for _, voice in sorted(group["voices"], key=lambda item: item[0])] for group in groups]


def _identity(voice, *, legacy=False):
    (
        """What a voice says, as its point's id binds it: all but when it was said. A check's place among """
        "the checks is left\n"
        "out, so a new check never renames the points after it (#393); `legacy` keeps it, as ids made before "
        "did."
    )
    return {
        key: value
        for key, value in voice.items()
        if key != "created_at" and (legacy or key != "index" or voice["kind"] != "check")
    }


def _point_id(pair_ref, group, *, legacy=False):
    return digest(
        json_bytes(
            {"pair_revision_ref": pair_ref, "voices": [_identity(voice, legacy=legacy) for voice in group]}
        )
    )


# How far past the passage's voices a check's earlier place among the checks is looked for (#396).
LEGACY_PLACES = 32


def _legacy(decisions, orphans, pair_ref, group, places):
    (
        """The answer recorded on a check before #393, when its place among the checks named its point. """
        "That place may have\n"
        "moved since, or two identical checks become one (#396), so any earlier place counts; the first "
        "answered one wins.\n"
        "Only a point that was one check then is looked for: a finding or a doubt kept its id, and a point "
        "that joins voices\n"
        "was not one point before."
    )
    if not orphans or len(group) != 1 or group[0]["kind"] != "check":
        return None
    for index in range(places + LEGACY_PLACES):
        legacy = _point_id(pair_ref, [{**group[0], "index": index}], legacy=True)
        if legacy in orphans:
            return decisions[legacy]
    return None


def _from_linked(decisions, orphans, pair_ref, groups, linked):
    (
        """The answers recorded while word-link notes were points, by the place of the point that now """
        "holds them. A note\n"
        "about the same words as a finding made one point with it, so that point's id named the note too; "
        "its answer stays\n"
        "with what the finding makes now. An answer to a point that was only link notes answers nothing "
        "any more."
    )
    place = {json_bytes(_identity(voice)): index for index, group in enumerate(groups) for voice in group}
    carried = {}
    for group in merge(linked):
        before = _point_id(pair_ref, group)
        if before in orphans:
            for voice in group:
                if (index := place.get(json_bytes(_identity(voice)))) is not None:
                    carried.setdefault(index, decisions[before])
    return carried


def _record(repo, db, edition_id, segment_id, pair_ref):
    data, version = repo.setting(db, edition_id, KEY.format(segment_id), {})
    decisions = data.get("decisions", {}) if data.get("pair_revision_ref") == pair_ref else {}
    return decisions, version


def points(repo, db, edition_id, segment_id, pair_ref, found, linked=None):
    (
        """The passage's points, each with its stable id and the decision recorded on it, if any. """
        "`linked` gives the\n"
        "voices of a revision that carries word-link notes as they were while those were points."
    )
    decisions, _ = _record(repo, db, edition_id, segment_id, pair_ref)
    groups = merge(found)
    ids = [_point_id(pair_ref, group) for group in groups]
    # Answers no current point claims: recorded under an id from before #393, or about evidence that is gone.
    orphans = set(decisions) - set(ids)
    before = linked() if orphans and linked else None
    carried = _from_linked(decisions, orphans, pair_ref, groups, before) if before else {}
    result = []
    for place, (group, point_id) in enumerate(zip(groups, ids, strict=True)):
        spans = sorted({(s["start"], s["end"]) for voice in group for s in voice["target_spans"]})
        result.append(
            {
                "point_id": point_id,
                "voices": group,
                "source_token_ids": sorted({token for voice in group for token in voice["source_token_ids"]}),
                "target_spans": [{"start": start, "end": end} for start, end in spans],
                "decision": decisions[point_id]
                if point_id in decisions
                else carried.get(place) or _legacy(decisions, orphans, pair_ref, group, len(before or found)),
            }
        )
    return result


def _open(decision):
    """A point nobody has answered, or one the translator was asked about, is still open."""
    return not decision or decision["outcome"] == "ask"


def open_count(current):
    """How many of the passage's points are still open."""
    return sum(1 for point in current if _open(point["decision"]))


def _save(repo, workspace, db, edition_id, segment_id, pair_ref, current, changes, basis):
    (
        """Apply decisions and withdrawals to the current points' record, in the caller's transaction, and """
        "audit them. The\n"
        "record also says how many points stay open, and of which review (basis), for the counts that read "
        "many passages."
    )
    decisions, version = _record(repo, db, edition_id, segment_id, pair_ref)
    # A decision recorded under an id its point had earlier (before #393, or with a word-link note) moves to
    # the point's id.
    decisions = {
        **decisions,
        **{
            point["point_id"]: point["decision"]
            for point in current
            if point["point_id"] not in decisions and point["decision"] is not None
        },
    }
    live = {point["point_id"] for point in current}
    # Only the current points' decisions are kept here; earlier ones stay in the audit history.
    decisions = {point_id: record for point_id, record in decisions.items() if point_id in live}
    for point_id, record in changes.items():
        if record is None:
            decisions.pop(point_id, None)
        else:
            decisions[point_id] = record
    still = sum(1 for point in current if _open(decisions.get(point["point_id"])))
    repo.save_setting(
        db,
        edition_id,
        KEY.format(segment_id),
        {"pair_revision_ref": pair_ref, "decisions": decisions, "open": still, "basis": basis},
        version,
    )
    workspace.audit(
        db,
        edition_id,
        "points.decided",
        {
            "segment_id": segment_id,
            "pair_revision_ref": pair_ref,
            "actor": editor_actor(),
            "changes": [{"point_id": point_id, "decision": record} for point_id, record in changes.items()],
        },
    )


def current_point(current, point_id):
    point = next((point for point in current if point["point_id"] == point_id), None)
    if point is None:
        fail(
            "POINT_SUPERSEDED",
            "This point changed or a newer review replaced it. Read the passage again.",
            409,
        )
    return point


def suggestions(point):
    """The suggestions the point's findings made."""
    return [voice["proposal_id"] for voice in point["voices"] if voice.get("proposal_id")]


def unanswered_issues(head, current):
    """Explicit point answers settle the translator voices they cover on this revision."""
    kept = {
        voice['index']
        for point in current
        if (decision := point['decision'])
        and decision['outcome'] == 'keep'
        and not decision['ready_event_id']
        for voice in point['voices']
        if voice['kind'] == 'doubt'
    }
    return [issue for index, issue in enumerate(head['translation_issues']) if index not in kept]


def decide(
    repo,
    workspace,
    db,
    edition_id,
    segment_id,
    pair_ref,
    current,
    point_id,
    outcome,
    reason="",
    *,
    note_id=None,
    declined=(),
    resolved=(),
    basis=None,
):
    (
        """Record keep or ask on one current point, or withdraw its decision with reopen. Keeping the """
        "wording declines the\n"
        "point's suggestions and resolves the notes about it; the record names them, so reopening can open "
        "them again."
    )
    point = current_point(current, point_id)
    reason = strict_text(reason).strip()
    if len(reason) > REASON_LIMIT:
        fail("SCHEMA_INVALID", f"Keep the reason under {REASON_LIMIT} characters.")
    prior = point["decision"] or {}
    record = (
        None
        if outcome == "reopen"
        else {
            "outcome": outcome,
            "reason": reason,
            "actor": editor_actor(),
            "created_at": now(),
            # A question to the translator stays linked when the wording is kept after all.
            "note_id": note_id or prior.get("note_id"),
            "ready_event_id": None,
            "declined": sorted({*prior.get("declined", []), *declined}),
            "resolved": sorted({*prior.get("resolved", []), *resolved}),
        }
    )
    _save(repo, workspace, db, edition_id, segment_id, pair_ref, current, {point_id: record}, basis)
    return {**point, "decision": record}


def keep_open(repo, workspace, db, edition_id, segment_id, pair_ref, current, ready_event_id, basis=None):
    (
        """Ready keeps the wording: every point still open is recorded as kept by that decision. A point """
        "the translator was\n"
        "asked about keeps its question, to come back if Ready is withdrawn."
    )
    kept = {
        point["point_id"]: {
            "outcome": "keep",
            "reason": "",
            "actor": editor_actor(),
            "created_at": now(),
            "note_id": point["decision"]["note_id"] if point["decision"] else None,
            "ready_event_id": ready_event_id,
            "declined": [],
            "resolved": [],
            "replaced": point["decision"],
        }
        for point in current
        if not point["decision"] or point["decision"]["outcome"] != "keep"
    }
    if kept:
        _save(repo, workspace, db, edition_id, segment_id, pair_ref, current, kept, basis)
    return list(kept)


def withdraw_ready(repo, workspace, db, edition_id, segment_id, pair_ref, current, basis=None):
    """Withdrawing Ready withdraws what Ready recorded; decisions made on their own stay."""
    withdrawn = {
        point["point_id"]: point["decision"].get("replaced")
        for point in current
        if point["decision"] and point["decision"].get("ready_event_id")
    }
    if withdrawn:
        _save(repo, workspace, db, edition_id, segment_id, pair_ref, current, withdrawn, basis)
    return list(withdrawn)


def answered(db, edition_id):
    """The passages of an edition whose points someone answered: their records, by passage."""
    found = {}
    for key, data in db.execute(
        "SELECT key,data FROM settings WHERE scope=? AND key LIKE 'points:%'", (edition_id,)
    ):
        value = json.loads(data)
        if value.get("decisions") and "open" in value:
            found[int(key.split(":", 1)[1])] = value
    return found


def to_review(answered, segment_id, head_ref, review, counted):
    (
        """A passage's findings to review, as the gutter, the passage filter and Waiting for you count """
        "them: once someone\n"
        "answered its points, the points still open; before that, or when a newer review came since, the "
        "findings counted on\n"
        "the revision (passages.finding_count)."
    )
    entry = answered.get(segment_id)
    if (
        entry
        and entry["pair_revision_ref"] == head_ref
        and entry.get("basis") == (review or {}).get("review_event_id")
    ):
        return entry["open"]
    return counted
