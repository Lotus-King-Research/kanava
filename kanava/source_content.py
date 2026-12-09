"""Exact completed-object partitions and inert, hash-bound image resources."""

from .contracts import Segment, SourceContent, SourcePart
from .errors import fail
from .integrity import digest, is_separator


def image_media(raw):
    # Never trust a filename, declared media type, or HTML/SVG content as an image.
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def bound_content(pair, files):
    value = pair.get("source_content")
    if value is None:
        return None
    from .completed_validation import safe_path

    content = SourceContent.model_validate(value)
    if content.external_pair_id != pair["id"] or content.role != pair["role"]:
        fail("COMPLETED_MAPPING", "Source content identity/role differs from its original pair.")
    if content.kind == "image" and pair["source"] != "":
        fail("COMPLETED_MAPPING", "Image-only objects have empty source text.")
    if content.kind == "empty" and not is_separator(pair["source"]):
        fail("COMPLETED_MAPPING", "Empty objects can only retain their exact separator whitespace.")
    if content.kind == "text" and is_separator(pair["source"]):
        fail("SOURCE_EMPTY", "Text source objects must contain non-separator content.")
    if content.kind == "image" and not content.assets:
        fail("COMPLETED_MISSING", "An image source needs a retained image asset.")
    for asset in content.assets:
        safe_path(asset.path)
        raw = files.get(asset.path)
        if raw is None or digest(raw) != asset.sha256:
            fail("HASH_MISMATCH", "A source asset differs from its retained package bytes.")
        if not image_media(raw):
            fail("COMPLETED_SCHEMA", "Source images require inert PNG, JPEG, GIF or WebP bytes.")
    return content


def completed_segments(version, pairs, contents):
    """The projection is an exact join; whitespace never shifts an object's range."""
    segments, parts, cursor = [], [], 0
    for sid, (pair, content) in enumerate(zip(pairs, contents, strict=True), 1):
        if sid > 1:
            parts.append(
                SourcePart(kind="separator", source_start=cursor, source_end=cursor + 2, segment_id=None)
            )
            cursor += 2
        end = cursor + len(pair["source"])
        segments.append(
            Segment(
                text_version_id=version.text_version_id,
                segment_id=sid,
                source_start=cursor,
                source_end=end,
                source_text=pair["source"],
                source_sha256=digest(pair["source"]),
                source_content=content,
                type="verse" if pair["format"] == "verse" else "prose",
                initial_formatting=pair["format"] if pair["format"].startswith("h") else "body",
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
        )
        parts.append(SourcePart(kind="segment", source_start=cursor, source_end=end, segment_id=sid))
        cursor = end
    return segments, parts


def note_asset_paths(note, pairs_by_id, assets):
    paths = list(note.get("asset_paths", []))
    keys = list(note["golden_objects"])
    keys.extend(pairs_by_id[pid]["supplement"] for pid in note["pairs"] if pairs_by_id[pid].get("supplement"))
    for key in keys:
        paths.extend(assets.get(key, []))
    return list(dict.fromkeys(paths))
