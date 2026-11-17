"""Preserve exact source slices for AI-selected boundaries and supplied lines."""
from __future__ import annotations

import re
import unicodedata
from typing import Annotated, Literal

from pydantic import Field

from .contracts import Formatting, Model, Positive, SegmentProposal
from .errors import fail
from .integrity import WHITESPACE, strict_text


class IndexedSegmentProposal(Model):
    first_atom: Positive
    last_atom: Positive
    type: Literal['verse', 'prose']
    formatting: Formatting
    list_item_id: str | None
    boundary_uncertain: bool
    boundary_reason: str | None


class IndexedSegmentationResponse(Model):
    segments: Annotated[list[IndexedSegmentProposal], Field(min_length=1)]


class SourceLineStyle(Model):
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


def proposals_from_line_styles(lines: list[tuple[int, str]], response: SourceLineStyles) -> list[SegmentProposal]:
    if [style.line for style in response.lines] != [number for number, _ in lines]:
        fail('PARTITION_INVALID', 'Return one style for each supplied source line in order.')
    return [SegmentProposal(text=text, **style.model_dump(exclude={'line'}), boundary_uncertain=False,
                            boundary_reason=None) for (_, text), style in zip(lines, response.lines, strict=True)]


def _atom_spans(text: str) -> list[tuple[int, int]]:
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


def indexed_source(text: str) -> list[list[int | str]]:
    """Return one-based [id, literal text] pairs for the segmentation prompt.

    Whitespace is not an atom. The retained original source remains authoritative
    for whitespace, line breaks and the exact scalar slices selected by the AI.
    """
    return [[i, text[start:end]] for i, (start, end) in enumerate(_atom_spans(text), 1)]


def proposals_from_indices(text: str, response: IndexedSegmentationResponse) -> list[SegmentProposal]:
    """Expand complete, consecutive AI-selected ranges to original source slices.

    Whitespace inside a range is retained verbatim. Inter-range whitespace and a
    leading BOM remain source separators in the existing manifest materializer.
    """
    spans = _atom_spans(text)
    if not spans:
        fail('SOURCE_EMPTY', 'The source contains no segmentable content.')
    expected, proposals = 1, []
    for segment in response.segments:
        first, last = segment.first_atom, segment.last_atom
        if first != expected or last < first or last > len(spans):
            fail('PARTITION_INVALID', f'Segment atom range {first}–{last} must start at {expected} '
                 f'and end between {expected} and {len(spans)}.')
        start, end = spans[first - 1][0], spans[last - 1][1]
        proposals.append(SegmentProposal(text=text[start:end],
            **segment.model_dump(exclude={'first_atom', 'last_atom'})))
        expected = last + 1
    if expected != len(spans) + 1:
        fail('PARTITION_INVALID', f'Segment ranges omitted source atoms {expected}–{len(spans)}.')
    return proposals
