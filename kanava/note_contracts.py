"""Commands for the shared project/pair note threads and their bounded AI work."""

from typing import Annotated, Literal

from pydantic import Field

from .contracts import Identity, Model, Offset, Positive, ResearchEdit


class SourceNoteAnchor(Model):
    start: Offset
    end: Offset
    text: str


class PassageNoteAnchor(Model):
    (
        """The words a new passage note is about, as selected: in the Tibetan or in the translation. A """
        "translation anchor\n"
        "names the accepted revision, or the working draft, its offsets count in; the annotation rules check "
        "them exactly."
    )

    side: Literal['source', 'target']
    start: Offset
    end: Offset
    text: Annotated[str, Field(min_length=1)]
    revision: Offset | None = None
    draft_sequence: Offset | None = None


class ThreadPost(Model):
    operation_id: Identity
    note_id: Identity
    edition_id: Identity
    segment_id: Positive | None = None
    parent_id: Identity | None = None
    body: Annotated[str, Field(min_length=1, max_length=100000)]
    assigned_to: Literal['reviewer', 'translator', 'unassigned'] = 'translator'
    source_anchor: SourceNoteAnchor | None = Field(default=None, exclude_if=lambda value: value is None)
    anchor: PassageNoteAnchor | None = Field(default=None, exclude_if=lambda value: value is None)
    # The passage point this note answers (passage_points.py): to the translator it is the point's question;
    # to no one, a reply.
    point_id: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class ThreadUpdate(Model):
    operation_id: Identity
    edition_id: Identity
    expected_revision: Positive
    body: Annotated[str, Field(min_length=1, max_length=100000)] | None = None
    assigned_to: Literal['reviewer', 'translator', 'unassigned'] | None = None
    state: Literal['open', 'completed', 'closed'] | None = None
    reason: str = ''


class ThreadRetry(Model):
    operation_id: Identity
    edition_id: Identity
    expected_revision: Offset


class AnnotationResponse(Model):
    body: Annotated[str, Field(min_length=1, max_length=100000)]
    outcome: Literal['completed', 'needs_review']
    edits: Annotated[list[ResearchEdit], Field(max_length=50)]
