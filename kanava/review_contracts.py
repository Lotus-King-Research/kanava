"""Version-one external segment review operations and retained native records.

These supplement accepted-pair ReviewEvent; they never fabricate an accepted pair
or a native worker ExecutionRecord for an external session.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from .concordance_contracts import ConcordanceEvidencePin
from .contracts import ArtifactModel, Hash, Identity, Model, Offset, Positive, TokenUsage

Prose = Annotated[str, Field(min_length=1, max_length=24000)]
Confidence = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Severity = Literal["none", "minor", "material", "critical"]
Disposition = Literal["keep", "correct", "supported_ambiguity", "needs_investigation", "source_limited"]


class FourPartReview(Model):
    question: Prose
    alternatives: Prose
    evidence: Prose
    decision: Prose

    @model_validator(mode="after")
    def substantive_fields(self):
        if any(
            not getattr(self, name).strip() for name in ("question", "alternatives", "evidence", "decision")
        ):
            raise ValueError(
                "All four review sections require nonblank prose; this checks structure, not interpretation."
            )
        return self


class ReviewRunStart(Model):
    operation_id: Identity
    translation_edition_id: Identity
    expected_text_version_id: Identity
    label: Annotated[str, Field(min_length=1, max_length=240)]
    lead_reviewer_id: Identity
    checker_ids: list[Identity] = Field(default_factory=list, max_length=20)
    adjudicator_ids: list[Identity] = Field(default_factory=list, max_length=10)
    edit_authority: Literal["review_only", "draft_corrections"] = "review_only"
    segment_ids: list[Positive] | None = Field(default=None, min_length=1, max_length=10000)
    expected_segment_count: Positive | None = None

    @model_validator(mode="after")
    def unique_roles(self):
        ids = [self.lead_reviewer_id, *self.checker_ids, *self.adjudicator_ids]
        if len(ids) != len(set(ids)) or any(not value.strip() for value in ids):
            raise ValueError("Each declared reviewer has one distinct identity and role.")
        if self.segment_ids is not None and len(self.segment_ids) != len(set(self.segment_ids)):
            raise ValueError("A review inventory cannot repeat a passage.")
        return self


class ReviewSessionOpen(Model):
    operation_id: Identity
    reviewer_id: Identity
    external_session_id: Identity
    tool: Annotated[str, Field(min_length=1, max_length=160)]
    model: Annotated[str, Field(min_length=1, max_length=160)] | None = None
    execution_evidence: Prose


class ReviewUsageReport(Model):
    operation_id: Identity
    expected_version: Offset
    external_session_id: Identity
    usage: TokenUsage
    complete: bool
    source: Literal["provider_report", "codex_session_log"] = "provider_report"


class ReviewContextOpen(Model):
    operation_id: Identity
    session_id: Identity
    expected_binding: Hash
    purpose: Literal["review", "verification"] = "review"
    expected_subject_ref: Hash | None = None
    neighbor_radius: Annotated[int, Field(ge=0, le=10)] = 1
    concordance_pins: list[ConcordanceEvidencePin] | None = Field(default=None, min_length=1, max_length=5)


class ReviewContextPage(Model):
    operation_id: Identity
    stage: Literal["source", "reveal"]
    offset: Offset = 0
    limit: Annotated[int, Field(ge=1, le=50)] = 20


class ReviewInitialReading(Model):
    operation_id: Identity
    initial_analysis: Prose
    prior_exposure: Literal["none_declared", "current_translation", "prior_conclusions", "both"]


class ReviewExactEdit(Model):
    start: Offset
    end: Offset
    old_text: str
    new_text: str

    @model_validator(mode="after")
    def changed(self):
        if self.end < self.start or self.old_text == self.new_text:
            raise ValueError("An exact correction needs an ordered range and changed wording.")
        return self


class ReviewSharedAnalysis(Model):
    analysis_id: Identity
    segment_ids: Annotated[list[Positive], Field(min_length=2, max_length=100)]
    analysis: Prose


class SegmentReviewSubmit(FourPartReview):
    operation_id: Identity
    context_id: Identity
    expected_version: Offset
    outcome: Disposition
    severity: Severity
    confidence: Confidence
    cited_reference_ids: Annotated[list[Identity], Field(min_length=1, max_length=2000)]
    exact_edit: ReviewExactEdit | None = None
    shared_analysis: ReviewSharedAnalysis | None = None
    shared_analysis_ids: list[Identity] = Field(default_factory=list, max_length=100)
    adjudication_reason: Prose | None = None
    resolves_verification_ids: list[Identity] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def edit_disposition(self):
        if (self.outcome == "correct") != (self.exact_edit is not None):
            raise ValueError(
                "A correction disposition needs its exact edit; other dispositions cannot apply wording."
            )
        return self


class ReviewCorrectionApply(Model):
    operation_id: Identity
    session_id: Identity
    expected_version: Positive
    expected_binding: Hash


class ReviewVerificationSubmit(FourPartReview):
    operation_id: Identity
    context_id: Identity
    expected_version: Positive
    outcome: Literal["verified", "disagrees", "uncertain", "source_limited"]
    severity: Severity
    confidence: Confidence
    cited_reference_ids: Annotated[list[Identity], Field(min_length=1, max_length=2000)]


class SegmentReviewRecord(ArtifactModel):
    record_id: Identity
    run_id: Identity
    project_id: Identity
    translation_edition_id: Identity
    text_version_id: Identity
    segment_id: Positive
    context_id: Identity
    context_ref: Hash
    decision_ref: Hash
    session_ref: Hash
    reviewer_id: Identity
    outcome: Disposition
    question: Prose
    alternatives: Prose
    evidence: Prose
    decision: Prose
    severity: Severity
    confidence: Confidence
    cited_reference_ids: list[Identity]
    shared_analysis_ids: list[Identity]
    exact_edit: ReviewExactEdit | None
    correction: dict | None = None
    correction_history: list[dict] = Field(default_factory=list)
    verification_ids: list[Identity] = Field(default_factory=list)
    resolved_verification_ids: list[Identity] = Field(default_factory=list)
    adjudication_reason: str | None = None
    previous_record_ref: Hash | None = None
    created_at: str
    updated_at: str
