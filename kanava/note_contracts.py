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


# A voice note is for people to listen to (voice_notes.py): at most five minutes long.
MAX_VOICE_MS = 5 * 60 * 1000


class VoiceClip(Model):
    """A recording uploaded with POST /api/projects/{id}/voice: its reference, its length, and the
    waveform drawn while it was recorded (0–100 per bar), so a thread shows it without the audio."""

    ref: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
    duration_ms: Annotated[int, Field(ge=1, le=MAX_VOICE_MS)]
    peaks: Annotated[list[Annotated[int, Field(ge=0, le=100)]], Field(max_length=64)] = Field(
        default_factory=list
    )


class ThreadPost(Model):
    operation_id: Identity
    note_id: Identity
    edition_id: Identity
    segment_id: Positive | None = None
    parent_id: Identity | None = None
    # Empty only beside a recording: then it is the line that goes with it.
    body: Annotated[str, Field(max_length=100000)] = ''
    voice: VoiceClip | None = Field(default=None, exclude_if=lambda value: value is None)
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
    # Empty only on a voice note, whose recording stays its content.
    body: Annotated[str, Field(max_length=100000)] | None = None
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
