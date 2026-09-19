"""Logical publication components shared by every output format."""

from pathlib import Path

SOURCE_AT_IMPORT = Path(__file__).read_bytes()


def components(document, unit):
    values = []
    if document.layout != "source":
        values.append(("target", unit.target_text if unit.target_text else "[Translation unavailable]"))
    if "phonetics" in document.layout:
        values.append(
            (
                "phonetic",
                unit.phonetic_text if unit.phonetic_text is not None else "[KVP phonetics unavailable]",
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
