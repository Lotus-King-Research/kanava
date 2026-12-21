"""Preserve exact source slices for AI-selected boundaries and supplied lines."""

from __future__ import annotations

import re
import unicodedata
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .contracts import Formatting, Model, Positive, SegmentProposal
from .errors import fail
from .integrity import WHITESPACE, strict_text, valid_boundary_reason


class Grouped(Model):
    # The translation group: consecutive passages translated, reviewed and fixed in one turn. Required of the
    # model, so its strict response schema lists it; a response retained before groups existed has none, and
    # each of its passages is a group of its own.
    group_id: str | None

    @model_validator(mode='before')
    @classmethod
    def _retained_without_group(cls, value):
        if isinstance(value, dict) and 'group_id' not in value:
            return {**value, 'group_id': None}
        return value


class IndexedSegmentProposal(Grouped):
    first_atom: Positive
    last_atom: Positive
    type: Literal['verse', 'prose']
    formatting: Formatting
    list_item_id: str | None
    boundary_uncertain: bool
    boundary_reason: str | None


class IndexedSegmentationResponse(Model):
    segments: Annotated[list[IndexedSegmentProposal], Field(min_length=1)]


class IndexedSegmentationWindow(IndexedSegmentationResponse):
    defer_from: Positive | None


class SourceLineStyle(Grouped):
    line: Positive
    type: Literal['verse', 'prose']
    formatting: Formatting
    list_item_id: str | None


class SourceLineStyles(Model):
    lines: Annotated[list[SourceLineStyle], Field(min_length=1)]


def indexed_lines(text: str) -> list[tuple[int, str]]:
    """Keep blank lines and edge whitespace in the source, outside passages."""
    whitespace = ''.join(WHITESPACE)
    lines = re.split(r'\r\n|[\r\n\v\f\x85\u2028\u2029]', text.removeprefix('\ufeff'))
    return [(number, content) for number, line in enumerate(lines, 1) if (content := line.strip(whitespace))]


def proposals_from_line_styles(
    lines: list[tuple[int, str]], response: SourceLineStyles
) -> list[SegmentProposal]:
    if [style.line for style in response.lines] != [number for number, _ in lines]:
        fail('PARTITION_INVALID', 'Return one style for each supplied source line in order.')
    return [
        SegmentProposal(
            text=text, **style.model_dump(exclude={'line'}), boundary_uncertain=False, boundary_reason=None
        )
        for (_, text), style in zip(lines, response.lines, strict=True)
    ]


def source_atom_spans(text: str) -> list[tuple[int, int]]:
    """Syllable/word and punctuation addresses, not passage or word boundaries."""
    strict_text(text)
    spans, start = [], None
    for i, character in enumerate(text):
        separator = character in WHITESPACE or (i == 0 and character == '\ufeff')
        # Keep tsheg attached to its syllable. Shad and other punctuation get
        # their own addresses, allowing the model to choose either side.
        tsheg = character in '་༌'
        punctuation = not tsheg and unicodedata.category(character).startswith('P')
        if separator or punctuation:
            if start is not None:
                spans.append((start, i))
                start = None
            if punctuation:
                spans.append((i, i + 1))
        else:
            if start is None:
                start = i
            if tsheg:
                spans.append((start, i + 1))
                start = None
    if start is not None:
        spans.append((start, len(text)))
    return spans


def indexed_source(
    text: str, spans: list[tuple[int, int]] | None = None, *, first: int = 1, last: int | None = None
) -> list[list[int | str]]:
    """Return one-based [id, literal text] pairs for the segmentation prompt.

    Whitespace is not an atom. The retained original source remains authoritative
    for whitespace, line breaks and the exact scalar slices selected by the AI.
    """
    if spans is None:
        spans = source_atom_spans(text)
    return [[i, text[start:end]] for i, (start, end) in enumerate(spans[first - 1 : last], first)]


def validate_ranges(segments: list[IndexedSegmentProposal], first: int, last: int) -> None:
    expected = first
    for segment in segments:
        if segment.first_atom != expected or segment.last_atom < expected or segment.last_atom > last:
            fail(
                'PARTITION_INVALID',
                f'The passage’s source atom range {segment.first_atom}–{segment.last_atom} '
                f'must start at {expected} and end between {expected} and {last}.',
            )
        expected = segment.last_atom + 1
    if expected != last + 1:
        fail('PARTITION_INVALID', f'The passage ranges omitted source atoms {expected}–{last}.')


def validate_window(response: IndexedSegmentationWindow, first: int, last: int, final: bool) -> None:
    if response.defer_from is not None:
        if final or not first < response.defer_from <= last:
            fail(
                'PARTITION_INVALID',
                'Only a non-final window can defer a suffix after at least one complete passage.',
            )
        last = response.defer_from - 1
    validate_ranges(response.segments, first, last)
    for segment in response.segments:
        if not valid_boundary_reason(segment.boundary_uncertain, segment.boundary_reason):
            fail(
                'SCHEMA_INVALID',
                f'Passage starting at atom {segment.first_atom}: '
                'provide a nonempty boundary_reason for uncertainty, and null otherwise.',
            )


def proposals_from_indices(text: str, response: IndexedSegmentationResponse) -> list[SegmentProposal]:
    """Expand complete, consecutive AI-selected ranges to original source slices.

    Whitespace inside a range is retained verbatim. Inter-range whitespace and a
    leading BOM remain source separators in the existing manifest materializer.
    """
    spans = source_atom_spans(text)
    if not spans:
        fail('SOURCE_EMPTY', 'The source contains no segmentable content.')
    validate_ranges(response.segments, 1, len(spans))
    proposals = []
    for segment in response.segments:
        first, last = segment.first_atom, segment.last_atom
        start, end = spans[first - 1][0], spans[last - 1][1]
        proposals.append(
            SegmentProposal(text=text[start:end], **segment.model_dump(exclude={'first_atom', 'last_atom'}))
        )
    return proposals
