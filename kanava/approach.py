"""The translation approach a project chooses: how closely its English follows the Tibetan's words.

Word, Balanced and Expressive each have one text, here and nowhere else. A project's setting picks one;
the edition's policy snapshot carries the choice (absent for Balanced, so snapshots made before the setting
existed read as they did), and every automatic step that writes, checks or edits the English sends that
text: Auto-translate, corrections (Auto-fix and Ask the translator to revise), Auto-review, Final edit,
Prepare for sign-off and the translator's replies to notes.

An approach is not the glossary. Glossary renderings, the policy's terminology rules and the rule for names
bind in all three.
"""

from __future__ import annotations

from typing import Literal

Approach = Literal["word", "balanced", "expressive"]
APPROACHES: tuple[Approach, ...] = ("word", "balanced", "expressive")
DEFAULT: Approach = "balanced"

# Word and Balanced open with the two sentences that set how close the English stays to the Tibetan, moved
# here word for word from Part I §1 of the Tibetan translation standard 2.1.1. Its rules for the glossary's
# terms (families, compounds, pairs, reserved English) stayed in the standard: they bind in every approach.
TEXTS: dict[str, str] = {
    "word": (
        "Translation approach: Word. The English follows the Tibetan word by word, as closely as grammatical "
        "English allows, so that its relationship to the Tibetan stays systematically recognizable. Put "
        "meaningful lexical distinctions, components, pairings, repetition and relationships ahead of "
        "stylistic smoothing. Keep the source's order of phrases and clauses wherever English grammar "
        "permits. Do not merge, split or reorder sentences or clauses, paraphrase, or replace what the "
        "Tibetan says with an English idiom. Render every Tibetan word that carries meaning, and give a "
        "repeated Tibetan word the same English each time unless its sense in context differs. Add only the "
        "words English grammar needs. The English may read as a close translation rather than idiomatic "
        "prose, but it stays grammatical and intelligible."
    ),
    "balanced": (
        "Translation approach: Balanced. The English must keep its relationship to the Tibetan "
        "systematically recognizable. Write grammatical, intelligible English, but put meaningful lexical "
        "distinctions, components, pairings, repetition and relationships ahead of stylistic smoothing. "
        "Within that, the translation may rephrase naturally."
    ),
    "expressive": (
        "Translation approach: Expressive. Write natural, idiomatic English that reads as if it had been "
        "written in English. You may restructure sentences, change the order of phrases and clauses, join or "
        "divide sentences within the passage and choose idiomatic wording, provided the passage still says "
        "everything the Tibetan says and nothing more. A visible word-for-word correspondence with the "
        "Tibetan is not required: smooth English may take precedence over the Tibetan's word order, "
        "repetition and sentence shape. Glossary renderings, the policy's terminology rules and the rule for "
        "names still bind, as in every approach."
    ),
}


def of(policy: dict | None) -> Approach:
    """The approach a policy snapshot, or the model context made from one, was made under."""
    return (policy or {}).get("approach") or DEFAULT


def of_project(db, project_id: str) -> Approach:
    """A project's approach, read from its stored record (Balanced is left out of the record)."""
    row = db.execute(
        "SELECT json_extract(data,'$.approach') FROM entities WHERE id=? AND kind='project'", (project_id,)
    ).fetchone()
    return (row[0] if row else None) or DEFAULT


def instructions(*approaches: str) -> str:
    """The text a step's instructions end with. Steps that handle passages under different approaches
    name each one; their policies then say which applies."""
    named = list(dict.fromkeys(approaches)) or [DEFAULT]
    if len(named) == 1:
        return "\n" + TEXTS[named[0]]
    return (
        "\nThese items do not share one translation approach: each policy names its own in approach.\n"
        + "\n".join(TEXTS[name] for name in named)
    )
