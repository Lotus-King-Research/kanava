"""A passage's options: other complete wordings the translator and reviewer offer for its accepted wording.

The translator offers its own with a translation, each answering one or more of its doubts
(translation_issues). The reviewer's are the replacements its findings suggest, set into the accepted wording.
One wording is one option: the reviewer is shown the translator's and asked not to repeat them, and a wording
it offers anyway, or the accepted wording itself, is not added again. Options belong to the accepted revision
they were offered for; taking one makes it the working draft (Editor.take_option), and a new wording brings
its own.
"""

import re

from .contracts import TranslationOption
from .errors import KanavaError
from .integrity import digest, json_bytes, strict_text

# A revision keeps at most this many of the translator's options.
TRANSLATOR_LIMIT = 4


def wording(text):
    """What two wordings are compared by: their words, whatever spacing is between them."""
    return re.sub(r"\s+", " ", text).strip()


def offered(options, target_text, issues):
    """The translator's options as its revision keeps them.

    Each is a wording other than the translation that answers at least one of its `issues` doubts (by index).
    A wording offered twice is kept once and answers both doubts; at most TRANSLATOR_LIMIT are kept.
    """
    kept: list[TranslationOption] = []
    at: dict[str, int | None] = {wording(target_text): None}
    for option in options:
        key, answers = wording(option.text), {index for index in option.issues if index < issues}
        try:
            strict_text(option.text)
        except KanavaError:
            continue
        if not key or not answers:
            continue
        if key in at:
            place = at[key]
            if place is not None:
                kept[place] = kept[place].model_copy(
                    update={"issues": sorted({*kept[place].issues, *answers})}
                )
            continue
        if len(kept) < TRANSLATOR_LIMIT:
            at[key] = len(kept)
            kept.append(TranslationOption(text=option.text, issues=sorted(answers)))
    return kept


def _plain(issue):
    return issue if isinstance(issue, dict) else issue.model_dump()


def carried(options, before, after):
    """The translator's options that a new revision of the same wording keeps.

    Each still answers the doubts that remain (`after`, renumbered from `before`); an option whose doubts were
    all resolved is no longer offered.
    """
    renumbered, at = {}, 0
    after = [_plain(issue) for issue in after]
    for index, issue in enumerate(before):
        if at < len(after) and after[at] == _plain(issue):
            renumbered[index], at = at, at + 1
    kept = []
    for option in options:
        option = option if isinstance(option, TranslationOption) else TranslationOption.model_validate(option)
        answers = sorted({renumbered[index] for index in option.issues if index in renumbered})
        if answers:
            kept.append(option.model_copy(update={"issues": answers}))
    return kept


def _option_id(head, text):
    return "option_" + digest(json_bytes({"pair_revision_id": head["pair_revision_id"], "text": text}))[:32]


def options(head, reviews):
    """The options for the accepted wording, as the Options tab shows them: the translator's, then the
    reviewer's.

    Each says who offers it (translator, reviewer, or you for a person's review) and why: the doubts or
    findings it answers. Only the current reviews of the accepted wording count.
    """
    if not head:
        return []
    text, found = head["target_text"], []
    at: dict[str, int | None] = {wording(text): None}

    def offer(words, by, reason):
        key = wording(words)
        if not key:
            return
        place = at.get(key, -1)
        if place == -1:
            at[key] = len(found)
            found.append({"option_id": _option_id(head, words), "text": words, "by": by, "reasons": [reason]})
        elif place is not None and found[place]["by"] == by:
            # The same voice offering one wording twice gives it both reasons; another voice adds nothing.
            found[place]["reasons"].append(reason)

    issues = head.get("translation_issues") or []
    for option in head.get("translation_options") or []:
        for index in option["issues"]:
            if index < len(issues):
                issue = issues[index]
                offer(
                    option["text"],
                    "translator",
                    {"kind": "doubt", "index": index, "code": issue["code"], "note": issue["note"]},
                )
    for review in reviews:
        if review.get("superseded"):
            continue
        by = "reviewer" if review["reviewer_kind"] == "ai" else "you"
        for index, finding in enumerate(review["findings"] or []):
            spans = finding["target_spans"]
            if finding.get("suggestion") is None or len(spans) != 1:
                continue
            start, end = spans[0]["start"], spans[0]["end"]
            if not 0 <= start <= end <= len(text):
                continue
            offer(
                text[:start] + finding["suggestion"] + text[end:],
                by,
                {
                    "kind": "finding",
                    "index": index,
                    "review_event_id": review["review_event_id"],
                    "code": finding["code"],
                    "note": finding["note"],
                },
            )
    return found
