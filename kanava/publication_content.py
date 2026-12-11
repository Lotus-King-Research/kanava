"""Logical publication components shared by every output format."""

import math
import re
from pathlib import Path

SOURCE_AT_IMPORT = Path(__file__).read_bytes()


def draft_status(document, scope=None):
    (
        """What keeps a draft from being final, in the word Publish uses: problems (weak spots E2). """
        "`scope` says which\n"
        "passages a preview page counts."
    )
    count = len(document.diagnostics)
    problems = f"{count} problem{'' if count == 1 else 's'}" if count else "no problems"
    return f"{problems} for a final publication{' ' + scope if scope else ''}."


def object_identity(content):
    return " · ".join(
        [
            content.external_pair_id,
            *(content.roles or [content.role]),
            *([content.kind.capitalize() + " source object"] if content.kind != "text" else []),
        ]
    )


def note_segment(data, segments):
    primary = data['segment_id']
    if primary in segments:
        return primary
    return next((sid for sid in data.get('additional_segments', []) if sid in segments), None)


def note_order_fields(data, segment_id):
    return (
        segment_id,
        data['type'],
        data.get('parent_annotation_id'),
        data.get('created_at') or data.get('updated_at', ''),
    )


def order_note_ids(notes):
    def order(note_id):
        segment_id, kind, parent_id, created_at = notes[note_id]
        root_id = note_id
        if kind == 'editorial':
            while parent_id in notes:
                root_id = parent_id
                segment_id, _, parent_id, _ = notes[root_id]
        return segment_id or 0, root_id, note_id != root_id, created_at

    return sorted(notes, key=order)


def note_numbers(document):
    return {note.annotation_id: index for index, note in enumerate(document.annotations, 1)}


def note_label(annotation, numbers):
    label = annotation.data['type'].capitalize()
    parent_id = annotation.data.get('parent_annotation_id')
    if label == 'Editorial' and parent_id:
        parent_number = numbers.get(parent_id)
        return f'Editorial reply to note {parent_number}' if parent_number is not None else 'Editorial reply'
    return label


def notes_by_segment(document, numbers=None):
    if numbers is None:
        numbers = note_numbers(document)
    values = {}
    for note in document.annotations:
        if note.anchor_status == "unresolved":
            continue
        for sid in {note.segment_id, *note.data.get("additional_segments", [])} - {None}:
            values.setdefault(sid, []).append((numbers[note.annotation_id], note))
    return values


def component_language(document, role):
    if role == 'source':
        return 'bo'
    if role == 'phonetic':
        return 'bo-Latn'
    return document.target_language or 'en'


def components(document, unit):
    values = []
    if document.layout != "source":
        values.append(("target", unit.target_text if unit.target_text else "[Translation unavailable]"))
    if "phonetics" in document.layout:
        values.append(
            (
                "phonetic",
                unit.phonetic_text if unit.phonetic_text is not None else "[Phonetics unavailable]",
            )
        )
    if document.layout in {"source", "target_source", "target_phonetics_source"}:
        values.append(("source", unit.source_text))
    return values


def part_count(layout):
    """How many texts a passage shows in this layout (as `components` gives them)."""
    return (
        (layout != "source")
        + ("phonetics" in layout)
        + (layout in {"source", "target_source", "target_phonetics_source"})
    )


def _run(unit):
    # A list's items share an id prefix ("l7-2" is item 2 of list 7); ids without that convention all count as
    # one list.
    if unit.list_item_id:
        return "list " + (
            re.sub(r"-\d+$", "", unit.list_item_id) if re.search(r"-\d+$", unit.list_item_id) else ""
        )
    return "verse" if unit.type == "verse" else ""


def joins(units):
    """How each passage meets the one before it, as the Reader sets it (`join` in frontend/src/viewport.ts):
    the lines of a stanza and the items of a list sit close, paragraphs stand apart, a stanza, a list or a gap
    in the passages opens a break, and the passage after a heading leads on from it."""
    values, before = [], None
    for unit in units:
        if unit.formatting.startswith("h") or (unit.source_content and unit.source_content.heading):
            join = "heading"
        elif before is None:
            join = "first"
        elif before.segment_id != unit.segment_id - 1:
            join = "break"
        elif before.formatting.startswith("h"):
            join = "lead"
        else:
            a, b = _run(before), _run(unit)
            join = (
                "line"
                if a and a == b and before.formatting == unit.formatting
                else "break"
                if a or b
                else "paragraph"
            )
        values.append(join)
        before = unit
    return values


def quarter(value):
    """CSS round(value, 4px): the nearest multiple of 4, a half going up."""
    return math.floor(value / 4 + 0.5) * 4


def reach(size, leading):
    """How far Tibetan letters reach past their line, in whole CSS pixels (--bo-rise and --bo-fall in
    tokens.css, --tibetan-rise and --tibetan-fall at a passage's own size): Noto Serif Tibetan's marks rise
    1.2 em and its stacks fall 0.85 em from the baseline, in a face 1.47 em up and 1.35 em down, so at line
    spacing L they pass the line by 1.14 - L/2 above (none from 2.28) and 0.906 - L/2 below (none from
    1.82). Rounded up as CSS round(up, …, 1px) is, after six places, so float error never adds a pixel."""

    def past(top):
        return math.ceil(round(max(0, top - leading / 2) * size, 6))

    return {"rise": past(1.14), "fall": past(0.906)}


def rhythm(values, layout):
    """The Reader's spacing in CSS pixels, from the same controls (tokens.css and workbench.css): a passage's
    texts sit close, passages stand apart, and the lines of a stanza sit between the two, closer still
    when each line is a single text. Each control moves the text all the way down. A space stops only
    where a Tibetan line meets another line, at how far its letters reach past it, so no setting runs one
    line's letters into the next: a passage's Tibetan, below its other texts, keeps its marks clear of the
    line above it ("rise"), what follows it keeps clear of its stacks ("fall"), and a passage after one
    that ends in Tibetan keeps clear of its stacks, and of its marks too when each passage is Tibetan
    alone ("floor"). The publication stylesheet derives the same values in CSS, so the live preview can
    follow a control as it moves."""
    parts, tibetan = part_count(layout), reach(values["bo-size"], values["bo-leading"])
    floor = (
        tibetan["rise"] + tibetan["fall"]
        if layout == "source"
        else tibetan["fall"]
        if layout in {"target_source", "target_phonetics_source"}
        else 0
    )
    return {
        "inner": quarter(values["pair-spacing"]),
        **tibetan,
        "apart": max(quarter(values["segment-spacing"] * values["paragraph-rhythm"] * 5), floor),
        "line": max(
            quarter(values["segment-spacing"] * values["verse-rhythm"] * (4 if parts > 1 else 1)), floor
        ),
        "heading-before": quarter(values["heading-before"]),
        "heading-after": quarter(values["heading-after"]),
    }


def within(space, upper, lower):
    """The space between two lines of one passage, by their roles: the space within a passage, or more where a
    Tibetan line meets the other, so its marks clear the line above it and its stacks the line below it. Give
    space the passage's own reach() where its Tibetan is not the body's size, as a heading's is."""
    return max(
        space["inner"], space["rise"] if lower == "source" else 0, space["fall"] if upper == "source" else 0
    )


def space_before(join, after_heading, space):
    """The space above a passage, in CSS pixels: a heading's own space after it belongs to what follows it."""
    if join == "heading":
        return space["heading-before"] + (space["heading-after"] if after_heading else 0)
    return {"first": 0, "lead": space["heading-after"], "line": space["line"]}.get(join, space["apart"])


def note_text(annotation):
    data = annotation.data
    parts = [data.get("body", "")]
    reference = data.get("reference")
    if reference:
        parts.extend(reference.get(key, "") for key in ["author", "title", "locator", "passage", "url"])
    for reference in annotation.bibliography:
        parts.extend(getattr(reference, key) for key in ['author', 'title', 'locator', 'passage', 'url'])
    parts.extend(data.get(key, "") for key in ["original_marker", "lemma", "raw_apparatus"])
    parts.extend(
        f"{v['witness']}: {v['reading']}" + (f" ({v['locator']})" if v.get("locator") else "")
        for v in data.get("variants", [])
    )
    return "\n".join(str(part) for part in parts if part)
