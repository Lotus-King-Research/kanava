"""The bounded, source-only concordance query language."""

from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, JsonValue, field_validator, model_validator

from .contracts import Hash, Identity, Model, Offset, Positive

SHADS = frozenset("།༎༏༐༑༒༓༔")
PatternText = Annotated[str, Field(min_length=1, max_length=160)]


class ConcordanceSegment(Model):
    text_version_id: Identity
    segment_id: Positive


class ConcordanceAtom(Model):
    form: PatternText | None = None
    lemma: PatternText | None = None
    particle: PatternText | None = None
    mark: PatternText | None = None
    gap: Annotated[int, Field(ge=0, le=20)] | None = None

    @model_validator(mode="after")
    def one_operator(self):
        defined = self.model_dump(exclude_none=True)
        if len(defined) != 1:
            raise ValueError("Each sequence element uses one of form, lemma, particle, mark, or gap.")
        if self.mark is not None and self.mark not in SHADS:
            raise ValueError("A mark is one literal Tibetan shad.")
        return self


class ConcordanceTest(Model):
    id: Identity
    kind: Literal["witness", "construction"]
    sequence: list[ConcordanceAtom] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def valid_sequence(self):
        if self.kind == "witness" and self.sequence:
            raise ValueError("A witness test aligns the submitted passage around its focus.")
        if self.kind == "construction" and (
            not self.sequence
            or self.sequence[0].gap is not None
            or self.sequence[-1].gap is not None
            or not any(atom.form or atom.lemma or atom.particle for atom in self.sequence)
        ):
            raise ValueError("A construction needs a Tibetan anchor and must start and end with a match.")
        return self


class ConcordanceScope(Model):
    work_id: Identity | None = None
    source_id: Identity | None = None
    collection: Identity | None = None


class ConcordanceSourceConnect(Model):
    url: Annotated[str, Field(min_length=1, max_length=512)]
    project_id: Identity | None = None


class ConcordanceQuery(Model):
    project_id: Identity | None = None
    agent_role: Literal["translator", "reviewer", "editor"] | None = None
    segment: ConcordanceSegment | None = None
    text: Annotated[str, Field(min_length=1, max_length=8000)] | None = None
    focus: Annotated[str, Field(min_length=1, max_length=500)] | None = None
    focus_occurrence: Positive | None = None
    focus_start: Offset | None = None
    scope: ConcordanceScope = Field(default_factory=ConcordanceScope)
    tests: list[ConcordanceTest] = Field(default_factory=list, max_length=5)
    complementary_tests: list[ConcordanceTest] = Field(
        default_factory=list,
        max_length=3,
        description=(
            "Alternative evidence searches that can add up to two distinct hits to the shared result budget."
        ),
    )
    limit: Annotated[int, Field(ge=1, le=5)] = 5
    prefer_independent_usage: bool = Field(
        default=False,
        strict=True,
        description="Rank distinct construction contexts before occurrences that repeat the target line.",
    )

    @model_validator(mode="after")
    def valid_query(self):
        if (self.segment is None) == (self.text is None):
            raise ValueError("Provide one fixed passage reference or exact Tibetan text.")
        if (self.focus_occurrence is not None or self.focus_start is not None) and self.focus is None:
            raise ValueError("A focus locator needs an exact quoted focus.")
        if self.focus_occurrence is not None and self.focus_start is not None:
            raise ValueError("Locate a focus by occurrence or start offset.")
        tests = self.tests + self.complementary_tests
        if len({test.id for test in tests}) != len(tests):
            raise ValueError("Each test needs a unique ID.")
        return self


class ConcordanceEvidencePin(Model):
    corpus_revision: Hash
    path: Annotated[str, Field(min_length=1, max_length=1000)]
    document_sha256: Hash
    start: Offset
    end: Positive

    @model_validator(mode="after")
    def valid_span(self):
        if not self.start < self.end <= self.start + 4000:
            raise ValueError("A concordance citation needs a nonempty source span of up to 4,000 characters.")
        return self


class ConcordanceSourceRecord(Model):
    id: Identity
    kind: Identity
    sha256: Hash
    url: Annotated[str, Field(min_length=1, max_length=1200)]
    quotes: Annotated[dict[str, JsonValue], Field(min_length=1, max_length=12)]
    source_scope: str | dict[str, JsonValue]
    path: Annotated[str, Field(min_length=1, max_length=1000)] | None = None
    commit: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")] | None = None
    title: Annotated[str, Field(max_length=300)] | None = None
    source_locator: Annotated[str, Field(max_length=500)] | None = None
    transcription_pin: ConcordanceEvidencePin | None = None

    @field_validator("url")
    @classmethod
    def source_link(cls, value):
        url = urlsplit(value)
        if url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None:
            raise ValueError("Source records need an HTTPS citation without credentials.")
        return value


class ConcordanceSegmentRecords(Model):
    segment: ConcordanceSegment
    source_sha256: Hash
    records: Annotated[list[ConcordanceSourceRecord], Field(min_length=1, max_length=4)]


class ConcordanceSourceRecords(Model):
    segments: Annotated[list[ConcordanceSegmentRecords], Field(min_length=1, max_length=50)]
