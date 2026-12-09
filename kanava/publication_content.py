"""Logical publication components shared by every output format."""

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
