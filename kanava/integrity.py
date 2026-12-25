"""Pure, deterministic validation over exact text and retained profiles."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from collections.abc import Callable
from functools import lru_cache

import regex
from pydantic import BaseModel

from .contracts import (
    CharacterProfile,
    Diagnostic,
    Manifest,
    Segment,
    SegmentProposal,
    SourcePart,
    TextVersion,
    Token,
)
from .errors import checked, fail

SEPARATOR_POINTS = [
    *range(0x9, 0xE),
    0x20,
    0x85,
    0xA0,
    0x1680,
    *range(0x2000, 0x200B),
    0x2028,
    0x2029,
    0x202F,
    0x205F,
    0x3000,
]
WHITESPACE = frozenset(map(chr, SEPARATOR_POINTS))


def strict_text(data: bytes | str) -> str:
    try:
        value = data.decode("utf-8", "strict") if isinstance(data, bytes) else data
        value.encode("utf-8", "strict")
        return value
    except UnicodeError:
        fail("SOURCE_INVALID_UTF8", "Text contains invalid UTF-8 or an isolated surrogate.")


def digest(data: bytes | str) -> str:
    return hashlib.sha256(data.encode("utf-8") if isinstance(data, str) else data).hexdigest()


def json_bytes(value: BaseModel | dict | list) -> bytes:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except UnicodeError:
        fail(
            "SOURCE_INVALID_UTF8",
            "Structured text contains an isolated surrogate and cannot be retained as UTF-8.",
        )


@lru_cache(maxsize=1)
def character_profile() -> CharacterProfile:
    return CharacterProfile(
        profile_id=f"unicode-{unicodedata.unidata_version}-kanava-1",
        unicode_version=unicodedata.unidata_version,
        whitespace=SEPARATOR_POINTS,
        punctuation=[p for p in range(0x110000) if unicodedata.category(chr(p)).startswith("P")],
    )


def classifier(profile: CharacterProfile) -> Callable[[str], str]:
    """What kind each piece of a text is. The profile's long lists are read once for the whole text."""
    spaces = set(profile.whitespace)
    marks = spaces.union(profile.punctuation)

    def kind(text: str) -> str:
        points = set(map(ord, text))
        return "whitespace" if points <= spaces else "punctuation" if points <= marks else "lexical"

    return kind


def is_separator(text: str, start: int = 0) -> bool:
    return all(c in WHITESPACE or (c == "\ufeff" and start + i == 0) for i, c in enumerate(text))


def valid_boundary_reason(uncertain: bool, reason: str | None) -> bool:
    return bool(reason and reason.strip()) if uncertain else reason is None


def validate_manifest(version: TextVersion, manifest: Manifest) -> list[Diagnostic]:
    ds: list[Diagnostic] = []

    def error(code: str, path: str, message: str):
        ds.append(Diagnostic(code=code, path=path, message=message))

    text = strict_text(version.source_text)
    if digest(text) != version.source_sha256 or manifest.source_sha256 != version.source_sha256:
        error("HASH_MISMATCH", "source_sha256", "Source hashes disagree.")
    if manifest.text_version_id != version.text_version_id:
        error("SEGMENT_MISMATCH", "text_version_id", "Manifest belongs to another source version.")
    if not manifest.segments:
        error("SOURCE_EMPTY", "segments", "No segmentable source content.")
    segment_map = {s.segment_id: s for s in manifest.segments}
    for i, segment in enumerate(manifest.segments, 1):
        path = f"segments[{i - 1}]"
        content = segment.source_content
        nontext = content is not None and content.kind != "text"
        if segment.segment_id != i or segment.text_version_id != version.text_version_id:
            error("SEGMENT_MISMATCH", path, "Passage IDs must be unique and follow source order.")
        if not (0 <= segment.source_start <= segment.source_end <= len(text)) or (
            segment.source_start == segment.source_end and not nontext
        ):
            error("PARTITION_INVALID", path, "Source range is out of bounds or empty.")
            continue
        actual = text[segment.source_start : segment.source_end]
        if segment.source_text != actual or segment.source_sha256 != digest(actual):
            error("SEGMENT_MISMATCH", path, "A passage’s text and hash must match its exact source range.")
        if is_separator(actual, segment.source_start) and not nontext:
            error("SOURCE_EMPTY", path, "A passage must contain text beyond separators.")
        if content and content.kind == "image" and actual != "":
            error("SEGMENT_MISMATCH", path, "Image-only objects have empty source text.")
        if content and content.kind == "empty" and not is_separator(actual, segment.source_start):
            error("SEGMENT_MISMATCH", path, "Empty objects can only retain separator whitespace.")
        if content and content.kind == "image" and not content.assets:
            error("SCHEMA_INVALID", path, "An image source needs a retained asset.")
        if not valid_boundary_reason(segment.boundary_uncertain, segment.boundary_reason):
            error(
                "SCHEMA_INVALID",
                path + ".boundary_reason",
                "Only uncertain boundaries require a nonempty reason.",
            )
        elif segment.boundary_uncertain:
            ds.append(
                Diagnostic(
                    code="BOUNDARY_UNCERTAIN",
                    path=path,
                    message=segment.boundary_reason or "",
                    severity="notice",
                )
            )
    cursor, seen = 0, []
    for i, part in enumerate(manifest.source_parts):
        path = f"source_parts[{i}]"
        segment = segment_map.get(part.segment_id) if part.kind == "segment" else None
        nontext = (
            segment is not None
            and segment.source_content is not None
            and segment.source_content.kind != "text"
        )
        if (
            part.source_start != cursor
            or not 0 <= part.source_start <= part.source_end <= len(text)
            or (part.source_start == part.source_end and not nontext)
        ):
            error(
                "PARTITION_INVALID", path, "Parts must be nonempty, ordered, contiguous, and within source."
            )
        cursor = part.source_end
        if part.kind == "separator":
            if part.segment_id is not None or not is_separator(
                text[part.source_start : part.source_end], part.source_start
            ):
                error("SEPARATOR_CONTENT", path, "Non-whitespace content cannot be hidden in a separator.")
        else:
            seen.append(part.segment_id)
            segment = segment_map.get(part.segment_id)
            if segment is None or (segment.source_start, segment.source_end) != (
                part.source_start,
                part.source_end,
            ):
                error("SEGMENT_MISMATCH", path, "This part does not match its exact passage range.")
    if cursor != len(text) or seen != list(range(1, len(manifest.segments) + 1)):
        error(
            "PARTITION_INVALID",
            "source_parts",
            "Cover the full source and include each passage exactly once.",
        )
    return checked(ds)


def materialize_segments(
    version: TextVersion, proposals: list[SegmentProposal]
) -> tuple[list[Segment], list[SourcePart]]:
    """Resolve literal model proposals without rewriting or dropping any source content."""
    text, cursor, segments, parts = version.source_text, 0, [], []
    for i, proposal in enumerate(proposals, 1):
        start = text.find(proposal.text, cursor)
        if start < 0 or not is_separator(text[cursor:start], cursor):
            fail("SEGMENT_MISMATCH", f"Proposed passage {i} omits or changes source content.")
        if start > cursor:
            parts.append(SourcePart(kind="separator", source_start=cursor, source_end=start, segment_id=None))
        end = start + len(proposal.text)
        segments.append(
            Segment(
                text_version_id=version.text_version_id,
                segment_id=i,
                source_start=start,
                source_end=end,
                source_text=proposal.text,
                source_sha256=digest(proposal.text),
                type=proposal.type,
                initial_formatting=proposal.formatting,
                list_item_id=proposal.list_item_id,
                boundary_uncertain=proposal.boundary_uncertain,
                boundary_reason=proposal.boundary_reason,
                group_id=proposal.group_id,
            )
        )
        parts.append(SourcePart(kind="segment", source_start=start, source_end=end, segment_id=i))
        cursor = end
    if cursor < len(text):
        if not is_separator(text[cursor:], cursor):
            fail("PARTITION_INVALID", "The proposals omitted the end of the source.")
        parts.append(SourcePart(kind="separator", source_start=cursor, source_end=len(text), segment_id=None))
    return segments, parts


def validate_tokens(text: str, tokens: list[Token], profile: CharacterProfile) -> list[Diagnostic]:
    ds, cursor, kind = [], 0, classifier(profile)
    for i, token in enumerate(tokens, 1):
        valid = (
            token.token_id == i
            and token.start == cursor
            and cursor < token.end <= len(text)
            and token.text == text[token.start : token.end]
            and token.kind == kind(token.text)
        )
        if not valid:
            ds.append(
                Diagnostic(
                    code="TOKEN_SNAPSHOT_INVALID",
                    path=f"tokens[{i - 1}]",
                    message="Token IDs, slices, classes, and partition must match retained text/profile.",
                )
            )
        cursor = token.end
    if cursor != len(text) or (text and not tokens):
        ds.append(
            Diagnostic(
                code="TOKEN_SNAPSHOT_INVALID", path="tokens", message="Tokens must cover the entire text."
            )
        )
    return checked(ds)


def tokens_from_chunks(text: str, chunks: list[str], profile: CharacterProfile) -> list[Token]:
    tokens, cursor, kind = [], 0, classifier(profile)
    for index, chunk in enumerate(chunks, 1):
        if not chunk:
            fail("TOKEN_SNAPSHOT_INVALID", "Empty proposed token.")
        start = text.find(chunk, cursor)
        if start < 0 or any(c not in WHITESPACE for c in text[cursor:start]):
            fail(
                "TOKEN_SNAPSHOT_INVALID",
                f"Proposed token {index} starts {json.dumps(chunk[:64], ensure_ascii=True)} "
                f"and changed or omitted non-whitespace source at scalar {cursor}. "
                "Exact next source (up to 64 scalars): "
                f"{json.dumps(text[cursor : cursor + 64], ensure_ascii=True)}. "
                "Copy exact source chunks; omit whitespace-only chunks because "
                "the application restores them.",
            )
        if start > cursor:
            tokens.append(
                Token(
                    token_id=len(tokens) + 1,
                    start=cursor,
                    end=start,
                    text=text[cursor:start],
                    kind="whitespace",
                )
            )
        end = start + len(chunk)
        tokens.append(Token(token_id=len(tokens) + 1, start=start, end=end, text=chunk, kind=kind(chunk)))
        cursor = end
    if cursor < len(text):
        if any(c not in WHITESPACE for c in text[cursor:]):
            fail("TOKEN_SNAPSHOT_INVALID", "Proposed tokens omitted the end of the source.")
        tokens.append(
            Token(
                token_id=len(tokens) + 1, start=cursor, end=len(text), text=text[cursor:], kind="whitespace"
            )
        )
    validate_tokens(text, tokens, profile)
    return tokens


# Han and Kana are deliberately grapheme-tokenized, not forced through an English word splitter.
_WORD = r"[[\p{L}\p{M}\p{N}]--[\p{Han}\p{Hiragana}\p{Katakana}]]"
_TARGET_PATTERN = regex.compile(
    rf"(?:\p{{Han}}|\p{{Hiragana}}|\p{{Katakana}})\p{{M}}*|{_WORD}+(?:['’\-]{_WORD}+)*|\s+|\X",
    regex.VERSION1,
)


def target_tokens(text: str, language: str, profile: CharacterProfile) -> list[Token]:
    strict_text(text)
    if not language:
        fail("TOKEN_SNAPSHOT_INVALID", "A target-language profile is required.")
    kind = classifier(profile)
    tokens = [
        Token(token_id=i, start=m.start(), end=m.end(), text=m.group(), kind=kind(m.group()))
        for i, m in enumerate(_TARGET_PATTERN.finditer(text), 1)
    ]
    validate_tokens(text, tokens, profile)
    return tokens
