"""Strict wire/artifact contracts. Schema changes require an explicit version."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from pydantic.json_schema import SkipJsonSchema

from .approach import Approach

Positive = Annotated[int, Field(ge=1)]
Offset = Annotated[int, Field(ge=0)]
Identity = Annotated[str, Field(min_length=1, max_length=160)]
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Language = Annotated[str, Field(pattern=r"^[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*$", max_length=63)]
# A rubric is an instruction among recited lines (Tibetan yig chung, "small letters"): said by no one, done by
# the reader.
Formatting = Literal["body", "h1", "h2", "h3", "h4", "h5", "colophon", "citation", "rubric"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, validate_default=True)


class ArtifactModel(Model):
    schema_version: Literal[1] = 1


class Diagnostic(Model):
    code: str
    path: str
    message: str
    severity: Literal["error", "notice"] = "error"


class Span(Model):
    start: Offset
    end: Offset


class CharacterProfile(ArtifactModel):
    profile_id: str
    unicode_version: str
    whitespace: list[int]
    punctuation: list[int]


class SourceArtifact(ArtifactModel):
    source_artifact_id: Identity
    original_bytes_ref: Hash
    original_sha256: Hash
    encoding: Literal["utf-8"] = "utf-8"
    created_at: str


class TextVersion(ArtifactModel):
    text_version_id: Identity
    parent_text_version_id: Identity | None
    version_reason: Annotated[str, Field(min_length=1)]
    source_artifact_id: Identity
    canonicalization_profile_id: Literal["identity-utf8-v1"] = "identity-utf8-v1"
    source_text: str
    source_sha256: Hash
    created_at: str
    preserve_source_lines: bool = Field(default=False, exclude_if=lambda value: value is False)
    golden_edition_ref: Hash | None = Field(default=None, exclude_if=lambda value: value is None)


class SourceAsset(Model):
    path: Annotated[str, Field(min_length=1)]
    sha256: Hash
    alt: str


class SourceContent(Model):
    """Original object identity and presentation; never a substitute transcription."""

    kind: Literal["text", "image", "empty", "metadata", "graphic"]
    external_pair_id: Identity
    role: str
    roles: list[str] = Field(default_factory=list)
    part: str | None = None
    chapter: int | None = None
    heading: str | None = None
    assets: list[SourceAsset] = Field(default_factory=list)


class Segment(Model):
    text_version_id: Identity
    segment_id: Positive
    source_start: Offset
    source_end: Offset
    source_text: str
    source_sha256: Hash
    source_content: SourceContent | None = Field(default=None, exclude_if=lambda v: v is None)
    type: Literal["verse", "prose"]
    initial_formatting: Formatting
    list_item_id: str | None
    boundary_uncertain: bool
    boundary_reason: str | None
    # Hidden: the translation group, the consecutive passages that must be translated together. Translation,
    # review and fixes run one group per turn. A passage without one (segmented before groups) is its own.
    group_id: str | None = Field(default=None, exclude_if=lambda v: v is None)


class SourcePart(Model):
    kind: Literal["segment", "separator"]
    source_start: Offset
    source_end: Offset
    segment_id: Positive | None


class Manifest(ArtifactModel):
    text_version_id: Identity
    source_sha256: Hash
    segmentation_profile_ref: Hash
    provenance_ref: Hash
    segments: list[Segment]
    source_parts: list[SourcePart]
    created_at: str


class SegmentProposal(Model):
    text: Annotated[str, Field(min_length=1)]
    type: Literal["verse", "prose"]
    formatting: Formatting
    list_item_id: str | None
    boundary_uncertain: bool
    boundary_reason: str | None
    group_id: str | None = Field(default=None, exclude_if=lambda v: v is None)


class SegmentationResponse(Model):
    segments: Annotated[list[SegmentProposal], Field(min_length=1)]


class Token(Model):
    token_id: Positive
    start: Offset
    end: Offset
    text: Annotated[str, Field(min_length=1)]
    kind: Literal["lexical", "punctuation", "whitespace"]


class TokenSnapshot(ArtifactModel):
    token_snapshot_id: Identity
    text_version_id: Identity
    manifest_hash: Hash
    segment_id: Positive
    text_sha256: Hash
    side: Literal["source", "target"]
    language: Language
    provider: Literal["ai", "agent", "botok", "human", "unicode"]
    profile_ref: Hash
    character_profile_ref: Hash
    provenance_ref: Hash
    tokens: list[Token]
    created_at: str


class TokenizationResponse(Model):
    tokens: Annotated[list[str], Field(min_length=1)]


# Word links. A translation once linked each of its words to the Tibetan words it renders; none are made
# now. These shapes stay so that revisions, drafts and responses retained from then still load as saved.
class AlignmentFields(Model):
    source_token_ids: list[Positive]
    kind: Literal["lexical", "transliteration", "target_grammar", "source_implicit", "punctuation"]
    reason: str | None
    transliteration_tag: Literal["name", "mantra", "unknown", "untranslatable"] | None
    transliteration_profile_ref: Hash | None


class AlignmentGroup(AlignmentFields):
    target_token_ids: list[Positive]


class ProposedAlignment(AlignmentFields):
    target_spans: list[Span]


class TranslationIssue(Model):
    code: Literal[
        "ambiguous_reading",
        "damaged_source",
        "unknown_term",
        "terminology_conflict",
        "guideline_conflict",
        "other_uncertainty",
    ]
    source_token_ids: list[Positive]
    note: Annotated[str, Field(min_length=1)]


class EditionTarget(Model):
    translation_edition_id: Identity
    language_version_id: Identity
    target_language: Language
    edition_policy_ref: Hash
    expected_parent_revision: Offset
    expected_draft_sequence: Offset


class TranslationRequest(ArtifactModel):
    request_id: Identity
    idempotency_key: Identity
    project_id: Identity
    source_edition_id: Identity
    text_version_id: Identity
    manifest_hash: Hash
    target_segment_id: Positive
    source_sha256: Hash
    source_token_snapshot_id: Identity
    edition_targets: Annotated[list[EditionTarget], Field(min_length=1)]
    context_snapshot_ref: Hash
    prompt_snapshot_ref: Hash
    execution_profile_ref: Hash
    target_tokenizer_profile_refs: dict[Language, Hash]
    transliteration_profile_ref: Hash
    validator_profile_ref: Hash
    policy_snapshot_ref: Hash


class TranslationOption(Model):
    """Another complete wording of the passage that the translator offers, and the doubts (translation_issues,
    by index) it answers another way."""

    text: Annotated[str, Field(min_length=1)]
    issues: list[Offset]


class TranslationOutput(Model):
    translation_edition_id: Identity
    target_language: Language
    target_text: Annotated[str, Field(min_length=1)]
    # Retained from responses made while translations carried word links. No model is asked for it (its
    # response schema leaves it out) and nothing reads it.
    alignment: SkipJsonSchema[list[ProposedAlignment] | None] = Field(
        default=None, exclude_if=lambda value: value is None
    )
    translation_issues: list[TranslationIssue]
    # Required of the model, so its strict response schema lists it; a response retained before options
    # existed has none.
    options: list[TranslationOption]

    @model_validator(mode="before")
    @classmethod
    def _retained_without_options(cls, value):
        if isinstance(value, dict) and "options" not in value:
            return {**value, "options": []}
        return value


class TranslationResponse(Model):
    request_id: Identity
    text_version_id: Identity
    target_segment_id: Positive
    source_token_snapshot_id: Identity
    outputs: Annotated[list[TranslationOutput], Field(min_length=1)]


class ValidationRecord(ArtifactModel):
    validation_record_id: Identity
    candidate_ref: Hash
    operation_id: Identity
    validator_profile_ref: Hash
    dependency_refs: list[Hash]
    result: Literal["pass", "fail"]
    diagnostics: list[Diagnostic]
    created_at: str


class PairRevision(ArtifactModel):
    pair_revision_id: Identity
    project_id: Identity
    translation_edition_id: Identity
    target_language: Language
    source_edition_id: Identity
    text_version_id: Identity
    segment_id: Positive
    manifest_hash: Hash
    source_sha256: Hash
    revision: Positive
    parent_revision: Offset
    origin: Literal["ai", "human", "agent", "accepted_suggestion", "memory_reuse", "ai_annotation"]
    change_record_ref: Hash
    request_id: Identity | None
    attempt_id: Identity | None
    source_token_snapshot_id: Identity
    target_token_snapshot_id: Identity
    target_text: str
    # Retained: the word links of a revision accepted while they were made. Empty on every revision since.
    alignment: list[AlignmentGroup]
    translation_issues: list[TranslationIssue]
    policy_snapshot_ref: Hash
    validation_record_id: Identity
    created_at: str
    # The other wordings the translator offered for this revision (passage_options.py); a revision without
    # any keeps the form it always had.
    translation_options: list[TranslationOption] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )


class Mark(Model):
    start: Offset
    end: Offset
    kind: Literal["bold", "italic", "link"]
    href: str | None = None


class DraftSave(Model):
    action: Literal["edit", "undo", "redo"] = "edit"
    client_id: Identity
    operation_id: Identity
    expected_sequence: Offset
    expected_parent_revision: Offset
    text: str
    source_token_snapshot_id: Identity | None = None
    # Ignored. A window opened before word links were removed still sends it with every save.
    alignment: list[AlignmentGroup] | None = None
    marks: list[Mark] = Field(default_factory=list)
    origin: Literal["human", "agent", "accepted_suggestion", "memory_reuse", "ai_annotation"] = "human"
    provenance_ref: Hash | None = None


class Proposal(ArtifactModel):
    proposal_id: Identity
    request_id: Identity | None
    attempt_id: Identity | None
    project_id: Identity
    translation_edition_id: Identity
    text_version_id: Identity
    segment_id: Positive
    base_revision: Offset
    base_draft_sequence: Offset
    base_text_sha256: Hash
    target_field: Literal["target_text"] = "target_text"
    start: Offset
    end: Offset
    old_text: str
    new_text: str
    reason: str
    policy_snapshot_ref: Hash
    source_token_snapshot_id: Identity | None = None
    # The suggestion this one continues, where splitting or merging other passages gave its passage a new
    # number and edition.
    continues_proposal_id: Identity | None = Field(default=None, exclude_if=lambda value: value is None)
    # The word links a suggestion once carried. A whole generated translation still holds an empty list,
    # which tells it from a partial suggestion (None) where translation memory is indexed.
    proposed_alignment: list[AlignmentGroup] | None = None
    created_at: str


class ReviewFinding(Model):
    code: str
    note: str
    source_token_ids: list[Positive]
    target_spans: list[Span]
    suggestion: str | None


class ReviewResponse(Model):
    outcome: Literal["pass", "changes_requested", "uncertain"]
    findings: list[ReviewFinding]


class ReviewEvent(ArtifactModel):
    reused_from_review_id: Identity | None = Field(default=None, exclude_if=lambda value: value is None)
    # The review this one is, where splitting or merging other passages gave its passage another number.
    continues_review_id: Identity | None = Field(default=None, exclude_if=lambda value: value is None)
    review_event_id: Identity
    pair_revision_id: Identity
    revision_sha256: Hash
    review_sequence: Positive
    reviewer_kind: Literal["human", "ai"]
    reviewer_id: Identity
    rubric_profile_ref: Hash
    policy_snapshot_ref: Hash | None = None
    outcome: Literal["pass", "changes_requested", "uncertain"]
    findings: list[ReviewFinding]
    execution_ref: Hash | None
    created_at: str


class ReadyDraftAcceptance(Model):
    sequence: Positive
    # Ignored. A window opened before word links were removed may still send it.
    alignment_request_id: Identity | None = None


class ReadyInput(Model):
    revision: Offset
    acknowledge_findings: bool = False
    ready: bool = True
    accept_draft: ReadyDraftAcceptance | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def requires_revision_or_draft(self):
        if self.accept_draft and not self.ready or not self.accept_draft and not self.revision:
            raise ValueError("Ready requires an accepted revision or an exact draft to approve.")
        return self


class ProjectReadyInput(Model):
    snapshot_ref: Hash


class SignoffDecision(Model):
    input_ref: Hash
    outcome: Literal["keep", "needs_work"]
    reason: Annotated[str, Field(min_length=1, max_length=2000)]


class SignoffDecisions(Model):
    decisions: Annotated[list[SignoffDecision], Field(min_length=1, max_length=50)]


class ProjectSignoffDecisions(SignoffDecisions):
    operation_id: Identity


def validate_prose_marks(text: str, marks: list[Mark]) -> None:
    """Presentation ranges are scalar offsets into exact retained plain text."""
    from urllib.parse import urlsplit

    for mark in marks:
        if not 0 <= mark.start < mark.end <= len(text):
            raise ValueError("A prose formatting range must lie within its exact text.")
        if mark.kind == "link":
            if not mark.href or urlsplit(mark.href).scheme.lower() not in {"https", "http", "mailto"}:
                raise ValueError("Prose links require an http, https or mailto URL.")
        elif mark.href is not None:
            raise ValueError("Only a link mark may have a URL.")


class Reference(Model):
    title: str
    author: str = ""
    url: str = ""
    locator: str = ""
    passage: str = ""
    passage_marks: list[Mark] = Field(default_factory=list, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def valid_prose(self):
        validate_prose_marks(self.passage, self.passage_marks)
        return self


class Variant(Model):
    witness_id: Identity | None = None
    witness: str
    reading: str
    locator: str = ""


class AnnotationInput(Model):
    anchor_side: Literal["source", "target"] = "source"
    draft_sequence: Offset | None = None
    type: Literal["research", "editorial", "pedurma"]
    body: str
    body_marks: list[Mark] = Field(default_factory=list, exclude_if=lambda v: not v)
    additional_segments: list[Positive] = Field(default_factory=list, exclude_if=lambda v: not v)
    text_version_id: Identity | None = None
    segment_id: Positive | None = None
    translation_edition_id: Identity | None = None
    revision: Offset | None = None
    start: Offset | None = None
    end: Offset | None = None
    anchor_text: str = ""
    reference: Reference | None = None
    tags: list[str] = Field(default_factory=list)
    lemma: str = ""
    original_marker: str = ""
    raw_apparatus: str = ""
    variants: list[Variant] = Field(default_factory=list)
    reference_ids: list[Identity] = Field(default_factory=list)
    reattachment_reason: str = ""
    parent_annotation_id: Identity | None = None
    state: Literal["open", "resolved", "completed", "closed"] = "open"
    assigned_to: Literal["reviewer", "translator", "unassigned"] = Field(
        default="reviewer", exclude_if=lambda v: v == "reviewer"
    )
    closure_reason: str = Field(default="", exclude_if=lambda v: not v)


class GlossaryEntry(Model):
    entry_id: Identity
    headword: Annotated[str, Field(min_length=1)]
    aliases: list[str] = Field(default_factory=list)
    language: Language = "en"
    preferred: Annotated[str, Field(min_length=1)]
    allowed: list[str] = Field(default_factory=list)
    discouraged: list[str] = Field(default_factory=list)
    definition: str = ""
    grammatical_forms: str = Field(default="", exclude_if=lambda value: not value)
    related_entries: str = Field(default="", exclude_if=lambda value: not value)
    status: str = Field(default="", exclude_if=lambda value: not value)
    context: str = ""
    rationale: str = ""
    references: list[Reference] = Field(default_factory=list)
    phonetic: str = ""
    mandatory: bool = True
    active: bool = True
    prose_marks: dict[Literal["definition", "context", "rationale"], list[Mark]] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )

    @model_validator(mode="after")
    def valid_prose(self):
        for name, marks in self.prose_marks.items():
            validate_prose_marks(getattr(self, name), marks)
        return self


class Guidelines(Model):
    translation: str = ""
    terminology: str = ""
    style: str = ""
    context: str = ""
    prose_marks: dict[Literal["translation", "terminology", "style", "context"], list[Mark]] = Field(
        default_factory=dict, exclude_if=lambda value: not value
    )

    @model_validator(mode="after")
    def valid_prose(self):
        for name, marks in self.prose_marks.items():
            validate_prose_marks(getattr(self, name), marks)
        return self


class PolicyInput(Model):
    name: str
    scope: Literal["global", "project", "edition"]
    scope_id: Identity | None = None
    expected_revision: Offset = 0
    entries: list[GlossaryEntry] = Field(default_factory=list)
    guidelines: Guidelines = Field(default_factory=Guidelines)
    active: bool = True
    selected_only: bool = Field(default=False, exclude_if=lambda v: not v)

    @model_validator(mode="after")
    def unique_entry_ids(self):
        if len({entry.entry_id for entry in self.entries}) != len(self.entries):
            raise ValueError("Glossary entry IDs must be unique within a collection.")
        return self


class GlossaryDraftEntry(GlossaryEntry):
    headword: str = ""
    preferred: str = ""
    language: str = "en"


class PolicyDraftContent(Model):
    policy_id: Identity
    name: str
    scope: Literal["global", "project", "edition"]
    scope_id: Identity | None = None
    revision: Offset = 0
    entries: list[GlossaryDraftEntry] = Field(default_factory=list)
    guidelines: Guidelines = Field(default_factory=Guidelines)
    active: bool = True
    selected_only: bool = Field(default=False, exclude_if=lambda v: not v)


class PolicyDraftSave(Model):
    client_id: Identity
    project_id: Identity
    translation_edition_id: Identity
    expected_sequence: Offset
    policy: PolicyDraftContent


class PolicyDraftAction(Model):
    client_id: Identity
    expected_sequence: Positive


class PolicyDraftRecover(PolicyDraftAction):
    project_id: Identity
    translation_edition_id: Identity


class PolicyDraftMerge(PolicyDraftAction):
    preview_id: Identity
    choices: dict[str, Literal["local", "current"]] = Field(default_factory=dict)


class PolicyDraft(ArtifactModel):
    draft_id: Identity
    client_id: Identity
    project_id: Identity
    translation_edition_id: Identity
    sequence: Positive
    state: Literal["active", "applied", "discarded"]
    policy: PolicyDraftContent
    base_policy_ref: Hash | None
    recovered_from_ref: Hash | None = None
    merge_preview_ref: Hash | None = None
    applied_result_ref: Hash | None = None
    applied_from_sequence: Positive | None = None
    created_at: str
    updated_at: str


class PolicyImportInput(Model):
    text: str
    format: Literal["csv", "tsv", "json"]
    filename: str = "Pasted glossary"


class PolicyImportMapping(Model):
    source_id: Identity
    name: str
    scope: Literal["global", "project", "edition"]
    scope_id: Identity | None = None
    policy_id: Identity | None = None
    language: Language = "en"
    mapping: dict[str, str]
    duplicates: Literal["keep", "skip_identical", "reject"] = "keep"
    include_guidelines: bool = False


class PolicyImportAccept(Model):
    acknowledge_findings: bool = False


class SharedPolicySelection(Model):
    expected_version: Offset
    collection_ids: list[Identity] | None


class PolicyRestore(Model):
    revision: Positive
    expected_revision: Positive


class ProcessingSettings(Model):
    """How agent work reaches the model. ``group``: one turn per translation group, the consecutive passages
    the segmenting agent marked as belonging together; translation, review and fixes all follow it.
    ``whole``: the whole text in one turn."""

    mode: Literal["group", "whole"] = "group"

    @model_validator(mode="before")
    @classmethod
    def _retained_modes(cls, value):
        # Passage-by-passage and fixed-size batches were replaced by translation groups.
        if isinstance(value, dict) and ("batch_size" in value or value.get("mode") in {"segment", "batch"}):
            return {"mode": "whole" if value.get("mode") == "whole" else "group"}
        return value


class RetainedProcessing(Model):
    """A processing setting a project or run saved before translation groups. The stored record keeps it as
    saved, since reading a record checks it against its retained revision; the work runs as ``current``."""

    mode: Literal["segment", "batch", "whole"]
    batch_size: Annotated[int, Field(strict=True, ge=1, le=100)]

    @property
    def current(self) -> ProcessingSettings:
        return ProcessingSettings(mode="whole" if self.mode == "whole" else "group")


def current_processing(value: ProcessingSettings | RetainedProcessing | None) -> ProcessingSettings | None:
    return value.current if isinstance(value, RetainedProcessing) else value


class AutoFixSettings(Model):
    enabled: bool = False
    rounds: Annotated[int, Field(ge=1, le=5)] = 3


PipelineStage = Literal["auto_translate", "auto_review", "auto_fix", "final_edit", "prepare_signoff"]


class ProjectPipelineUpdate(Model):
    operation_id: Identity
    stage: PipelineStage
    enabled: bool


class ProjectPriorityUpdate(Model):
    expected_version: Offset
    enabled: bool


class PassageFixInput(Model):
    operation_id: Identity
    expected_revision: Positive
    expected_draft_sequence: Offset
    review_event_id: Identity


class ProjectCreate(Model):
    # A window or agent started while a Word translation could be included still says it wants none. That is
    # ignored; asking for one is refused.
    include_word_translation: SkipJsonSchema[Literal[False] | None] = Field(default=None, exclude=True)
    reference_dictionaries: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)
    fully_automatic: bool = Field(
        default=False,
        exclude=True,
        description="Enable translation through Final edit and preserve the Auto-fix round limit.",
    )
    auto_fix: AutoFixSettings | None = Field(default=None, exclude_if=lambda value: value is None)
    auto_translate: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    auto_review: bool = Field(default=True, exclude_if=lambda value: value is True)
    final_edit: bool = Field(default=False, exclude_if=lambda value: value is False)
    prepare_signoff: bool = Field(default=False, exclude_if=lambda value: value is False)
    processing: ProcessingSettings | None = Field(default=None, exclude_if=lambda value: value is None)
    # How closely the English follows the Tibetan's words (kanava.approach). The default is left out of
    # retained payloads so earlier import retries replay unchanged.
    approach: Approach = Field(default="balanced", exclude_if=lambda value: value == "balanced")
    title: str = ""
    text: str | None = None
    url: str | None = None
    author: str = ""
    target_language: Language = "en"
    preserve_source_lines: bool = Field(default=False, exclude_if=lambda value: value is False)
    # Omit the legacy default from retained payloads so pre-existing import retries remain valid.
    auto_process: bool = Field(default=True, exclude_if=lambda value: value is True)
    max_parallel_segments: int = Field(default=1, ge=1, le=16, exclude_if=lambda value: value == 1)
    # Ignored. A window or agent started before word links were removed may still send its choice.
    word_matching: SkipJsonSchema[bool | None] = Field(default=None, exclude=True)

    @model_validator(mode="after")
    def apply_pipeline_preset(self):
        # Retain the effective switches in operation receipts so equivalent requests replay.
        if self.fully_automatic:
            self.auto_translate = True
            self.auto_review = True
            self.auto_fix = (self.auto_fix or AutoFixSettings()).model_copy(update={"enabled": True})
            self.final_edit = True
        return self


class EditionCreate(Model):
    name: Annotated[str, Field(min_length=1)]
    language: Language = "en"
    source_edition_id: Identity
    text_version_id: Identity
    parent_edition_id: Identity | None = None
    # A window or agent started while editions had a purpose still sends one. It is ignored; the purpose that
    # meant a Word translation is refused.
    purpose: SkipJsonSchema[Literal["readable", "custom"] | None] = Field(default=None, exclude=True)


# Bootstrap new libraries and decode older artifacts. Live assignments belong to Settings.
DEFAULT_MODELS = json.loads(Path(__file__).with_name("default_models.json").read_text())
ModelName = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")]
Reasoning = Literal["minimal", "low", "medium", "high", "xhigh", "max", "ultra"]


# These family rules apply to new choices and execution only. Historical records
# must still decode with the original provider and model.
MODEL_PATTERNS = {
    # Sol, and Astra from 6.3 only: older Astra releases stay excluded.
    "codex": r"^gpt-(?:(?:[0-9]+(?:\.[0-9]+)*-)?sol|6\.3-astra)(?:-[0-9]+)*$",
    "gemini": r"^gemini-(?:[0-9]+(?:\.[0-9]+)*-)?(?:hydrogen|carbon|neon)(?:-(?:preview|latest|[0-9]+))*$",
    "claude": r"^claude-(?![a-z0-9._-]*(?:astra|fable))[a-z0-9][a-z0-9._-]*$",
}


def model_allowed(provider: str, name: str) -> bool:
    return provider in MODEL_PATTERNS and re.fullmatch(MODEL_PATTERNS[provider], name, re.ASCII) is not None


def require_model(provider: str, name: str):
    from .errors import fail

    if not model_allowed(provider, name):
        fail("MODEL_UNAVAILABLE", "This model family is disabled in Kanava.", 409)


class ExecutionProfile(ArtifactModel):
    transport: Literal["cli", "claude"] = "cli"
    executable: str = "codex"
    model: ModelName = DEFAULT_MODELS["primary"]["model"]
    reasoning: Reasoning = DEFAULT_MODELS["primary"]["reasoning"]
    timeout_seconds: Annotated[int, Field(ge=30, le=7200)] = 900
    retry_limit: Annotated[int, Field(ge=0, le=5)] = 2
    output_reserve_tokens: Annotated[int, Field(ge=4096, le=131072)] = 32768
    enabled: bool = True

    @classmethod
    def from_retained(cls, data: dict) -> ExecutionProfile:
        """Upgrade execution policy without rewriting immutable request/history artifacts."""
        if data.get("model") in ("gpt-6-astra", "gpt-6.1-sol"):
            data = {
                **data,
                "model": cls.model_fields["model"].default,
                "reasoning": cls.model_fields["reasoning"].default,
            }
        return cls.model_validate(data)


class GeminiReviewProfile(ArtifactModel):
    # "gemini" is the retired direct API route. Retained profiles load as saved; new work uses Antigravity.
    transport: Literal["gemini", "antigravity"] = "gemini"
    model: ModelName = DEFAULT_MODELS["secondary"]["model"]
    reasoning: Reasoning = DEFAULT_MODELS["secondary"]["reasoning"]
    timeout_seconds: int
    retry_limit: int
    enabled: bool

    @classmethod
    def from_execution(cls, profile: ExecutionProfile, transport="antigravity") -> GeminiReviewProfile:
        return cls(
            transport=transport,
            timeout_seconds=profile.timeout_seconds,
            retry_limit=profile.retry_limit,
            enabled=profile.enabled,
        )


class Project(ArtifactModel):
    golden_preparation_id: Identity | None = Field(default=None, exclude_if=lambda value: value is None)
    auto_fix: AutoFixSettings | None = Field(default=None, exclude_if=lambda value: value is None)
    auto_translate: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    auto_review: bool = Field(default=True, exclude_if=lambda value: value is True)
    final_edit_cycle: Identity | None = Field(default=None, exclude_if=lambda value: value is None)
    signoff_cycle: Identity | None = Field(default=None, exclude_if=lambda value: value is None)
    processing: RetainedProcessing | ProcessingSettings | None = Field(
        default=None, union_mode="left_to_right", exclude_if=lambda value: value is None
    )
    # How closely the English follows the Tibetan's words: Word, Balanced or Expressive (kanava.approach).
    # Balanced is left out of the record, so a project saved before the setting existed reads back as stored.
    approach: Approach = Field(default="balanced", exclude_if=lambda value: value == "balanced")
    # Retained from projects set up while a Word translation could be included. Nothing reads it.
    include_word_translation: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    # Retained from projects that chose whether every translation word was linked to its source words.
    # No project links words now and nothing reads it. A new project still records False, the value that
    # meant no links, so an earlier revision of Kanava would treat it the same way.
    word_matching: bool = Field(default=True, exclude_if=lambda value: value is True)
    project_id: Identity
    title: str
    author: str = ""
    description: str = ""
    source_language: Literal["bo"] = "bo"
    original_import_id: Identity
    selected_source_edition_id: Identity
    archived: bool = False
    created_at: str
    updated_at: str


class SourceEdition(ArtifactModel):
    source_edition_id: Identity
    project_id: Identity
    name: str
    parent_source_edition_id: Identity | None
    base_text_version_id: Identity
    active_text_version_id: Identity
    is_original: bool
    archived: bool = False
    created_at: str


class LanguageVersion(ArtifactModel):
    language_version_id: Identity
    project_id: Identity
    language: Language
    display_name: str
    created_at: str


class TranslationEdition(ArtifactModel):
    translation_edition_id: Identity
    project_id: Identity
    language_version_id: Identity
    target_language: Language
    source_edition_id: Identity
    text_version_id: Identity
    name: str
    # Retained from editions made while Word, Readable and other translations were told apart. Every
    # edition is now one translation in its language: nothing reads this and new editions omit it.
    purpose: Literal["close", "readable", "custom"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    parent_edition_id: Identity | None
    archived: bool = False
    # The edition this translation goes on in, since passages of its source were split or merged
    # (passage_changes.py). An edition that has one is archived, keeps its history and is in no list.
    continued_by: Identity | None = Field(default=None, exclude_if=lambda value: value is None)
    created_at: str


class Draft(ArtifactModel):
    project_id: Identity
    translation_edition_id: Identity
    text_version_id: Identity
    segment_id: Positive
    client_id: Identity
    sequence: Positive
    base_revision: Offset
    text: str
    text_sha256: Hash
    source_token_snapshot_id: Identity | None
    # Retained from drafts saved while word links were made. Every draft since is saved with no links and
    # as valid, and nothing reads either field.
    alignment: list[AlignmentGroup] | None
    alignment_valid: bool
    diagnostics: list[Diagnostic]
    marks: list[Mark]
    origin: Literal["human", "agent", "accepted_suggestion", "memory_reuse", "ai_annotation"]
    provenance_ref: Hash | None
    updated_at: str
    policy_snapshot_ref: Hash | None = None


class ImportRecord(ArtifactModel):
    import_id: Identity
    kind: Literal["paste", "lotsawa", "source_edit", "completed_package"]
    supplied_url: str | None
    final_url: str | None
    retrieved_at: str
    content_type: str
    original_response_ref: Hash
    extractor_profile_ref: Hash
    extraction_manifest_ref: Hash
    source_artifact_id: Identity
    title: str
    author: str
    notes: list[dict]
    diagnostics: list[Diagnostic]


class ChangeRecord(ArtifactModel):
    change_id: Identity
    idempotency_key: Identity
    actor: str
    kind: str
    before_ref: Hash | None
    after_ref: Hash
    lineage_ref: Hash | None
    expected_parent_revision: Offset
    expected_draft_sequence: Offset
    created_at: str


class TokenUsage(Model):
    input_tokens: Offset
    output_tokens: Offset
    cached_input_tokens: Offset | None = None
    cache_write_input_tokens: Offset | None = None
    reasoning_output_tokens: Offset | None = None

    @model_validator(mode="after")
    def counts_within_totals(self):
        if any(
            value is not None and value > self.input_tokens
            for value in (self.cached_input_tokens, self.cache_write_input_tokens)
        ):
            raise ValueError("Cache counts cannot exceed total input tokens.")
        if self.reasoning_output_tokens is not None and self.reasoning_output_tokens > self.output_tokens:
            raise ValueError("Reasoning tokens cannot exceed total output tokens.")
        return self


class ExecutionRecord(ArtifactModel):
    batch_execution_ref: Hash | None = Field(default=None, exclude_if=lambda value: value is None)
    token_usage: TokenUsage | None = Field(default=None, exclude_if=lambda value: value is None)
    process_started: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    attempt_id: Identity
    request_id: Identity
    operation: str
    transport: Literal["cli", "fixture", "gemini", "antigravity", "claude"]
    execution_profile_ref: Hash
    prompt_ref: Hash
    response_schema_ref: Hash
    stdout_ref: Hash
    stderr_ref: Hash
    response_ref: Hash | None
    command: list[str]
    requested_model: str
    requested_reasoning: str
    effective_model: str | None
    effective_reasoning: str | None
    context_verified: bool
    context_evidence: str
    exit_code: int | None
    status: Literal["completed", "failed", "cancelled", "interrupted"]
    started_at: str
    completed_at: str


class DraftCommit(Model):
    operation_id: Identity
    expected_sequence: Positive
    expected_parent_revision: Offset
    reason: Annotated[str, Field(min_length=1)]


class FormattingInput(Model):
    operation_id: Identity
    expected_revision: Offset
    old_formatting: Formatting
    new_formatting: Formatting
    reason: Annotated[str, Field(min_length=1)]


class ProposalDecision(Model):
    operation_id: Identity
    proposal_ids: Annotated[list[Identity], Field(min_length=1)]
    decision: Literal["accept", "decline"]
    client_id: Identity


class PointDecision(Model):
    (
        """An answer to one of a passage's points (passage_points.py): keep the accepted wording as it is, """
        "with an optional\n"
        "reason, or withdraw that answer. Asking the translator is a note about the point "
        "(ThreadPost.point_id)."
    )

    operation_id: Identity
    outcome: Literal["keep", "reopen"]
    reason: Annotated[str, Field(max_length=2000)] = ""


class AnnotationSave(Model):
    operation_id: Identity
    expected_revision: Offset
    annotation: AnnotationInput


class SourceDerive(Model):
    operation_id: Identity
    expected_version: Positive
    text: str
    name: Annotated[str, Field(min_length=1)]
    reason: Annotated[str, Field(min_length=1)]
    proposals: list[SegmentProposal] | None = None


class ProjectUpdate(Model):
    expected_version: Positive
    title: Annotated[str, Field(min_length=1)]
    author: str
    description: str
    archived: bool
    selected_source_edition_id: Identity


class SettingSave(Model):
    expected_version: Offset
    data: dict | list


class ProviderCode(Model):
    """The code a model provider's sign-in page gives. It is passed to that provider's CLI and never kept."""

    code: Annotated[SecretStr, Field(min_length=1, max_length=4096)]


class PhoneticUnit(Model):
    source_token_ids: list[Positive]
    source_start: Offset
    source_end: Offset
    output_start: Offset
    output_end: Offset
    output_text: str
    origin: Literal["engine", "exception", "punctuation", "whitespace", "verbatim", "human", "agent"]
    unresolved: bool


class PhoneticRevision(ArtifactModel):
    phonetic_revision_id: Identity
    text_version_id: Identity
    segment_id: Positive
    revision: Positive
    parent_revision: Offset
    source_token_snapshot_id: Identity
    source_sha256: Hash
    profile_ref: Hash
    exceptions_ref: Hash
    input_fingerprint: Hash
    output_text: str
    units: list[PhoneticUnit]
    unresolved_token_ids: list[Positive]
    origin: Literal["engine", "human", "agent"]
    actor: str
    change_reason: str
    created_at: str


class PhoneticEdit(Model):
    operation_id: Identity
    expected_revision: Offset
    text: Annotated[str, Field(min_length=1)]
    reason: Annotated[str, Field(min_length=1)]


class ModelRequest(ArtifactModel):
    request_id: Identity
    operation: str
    project_id: Identity
    text_version_id: Identity
    segment_id: Positive | None
    context_ref: Hash
    instructions_ref: Hash
    execution_profile_ref: Hash
    response_schema_ref: Hash
    created_at: str


RunState = Literal["queued", "running", "paused", "cancelled", "blocked", "failed", "completed"]


class PipelineRun(ArtifactModel):
    processing: RetainedProcessing | ProcessingSettings | None = Field(
        default=None, union_mode="left_to_right", exclude_if=lambda value: value is None
    )
    max_parallel_segments: int = Field(default=1, ge=1, le=16, exclude_if=lambda value: value == 1)
    pipeline_run_id: Identity
    job_id: Identity
    project_id: Identity
    source_edition_id: Identity
    text_version_id: Identity
    edition_ids: list[Identity]
    execution_profile_ref: Hash
    state: RunState
    current_stage: str
    current_segment: Offset
    total_segments: Offset
    completed_segments: Offset
    failed_segments: Offset
    error: Diagnostic | None
    created_at: str
    updated_at: str


class RunStep(ArtifactModel):
    step_id: Identity
    pipeline_run_id: Identity
    key: str
    operation: str
    input_ref: Hash
    request_id: Identity | None
    state: Literal["running", "completed", "failed", "interrupted"]
    attempt_ids: list[Identity]
    result_ref: Hash | None
    error: Diagnostic | None
    created_at: str
    updated_at: str


class JobControl(Model):
    action: Literal["pause", "cancel", "resume", "retry"]
    expected_state: RunState | None = None


class PhoneticException(Model):
    entry_id: Identity
    source: Annotated[str, Field(min_length=1)]
    phonetic: Annotated[str, Field(min_length=1)]


class ProcessInput(Model):
    processing: ProcessingSettings | None = Field(default=None, exclude_if=lambda value: value is None)
    max_parallel_segments: int = Field(default=1, ge=1, le=16, exclude_if=lambda value: value == 1)
    source_edition_id: Identity
    edition_ids: Annotated[list[Identity], Field(min_length=1)]


class MemoryReuse(Model):
    operation_id: Identity
    record_id: Identity
    client_id: Identity
    expected_sequence: Offset
    expected_parent_revision: Offset


class OptionChoice(Model):
    """Take one of the wordings the agents offer for a passage's accepted wording (passage_options.py) as its
    working draft, or the accepted wording back (option_id null). The guards are the draft and revision the
    options were read with, so newer work is never replaced."""

    operation_id: Identity
    option_id: Identity | None
    client_id: Identity
    expected_sequence: Offset
    expected_parent_revision: Offset


class MemoryCarryForward(Model):
    """Carry, or resume carrying, eligible English from the parent edition across a source checkpoint."""

    operation_id: Identity


ResearchOperation = Literal[
    'keyword', 'suggest_translation', 'lookup_word', 'find_examples', 'explain_grammar'
]


class ResearchInput(Model):
    operation_id: Identity
    action: ResearchOperation
    translation_edition_id: Identity
    segment_id: Positive
    side: Literal['source', 'target']
    start: Offset
    end: Offset
    selected_text: Annotated[str, Field(min_length=1, max_length=20000)]
    base_text_sha256: Hash
    expected_revision: Offset
    expected_draft_sequence: Offset


class ResearchSection(Model):
    heading: Annotated[str, Field(min_length=1)]
    text: Annotated[str, Field(min_length=1)]
    reference_ids: list[Identity]


class ResearchEdit(Model):
    start: Offset
    end: Offset
    old_text: str
    new_text: str
    reason: Annotated[str, Field(min_length=1)]


class ResearchResponse(Model):
    title: Annotated[str, Field(min_length=1)]
    sections: Annotated[list[ResearchSection], Field(min_length=1)]
    alternatives: list[str]
    uncertainty: list[str]
    proposals: list[ResearchEdit]


class ResearchResult(ArtifactModel):
    research_result_id: Identity
    request_id: Identity
    project_id: Identity
    translation_edition_id: Identity
    text_version_id: Identity
    segment_id: Positive
    action: ResearchOperation
    context_ref: Hash
    policy_snapshot_ref: Hash
    execution_ref: Hash | None
    response: ResearchResponse | None
    proposal_ids: list[Identity]
    created_at: str


class DictionaryCatalogEntry(Model):
    label: Annotated[str, Field(pattern=r'^[a-z0-9_]+$', max_length=100)]
    title: Annotated[str, Field(min_length=1, max_length=500)]
    filename: Annotated[str, Field(min_length=1, max_length=200)]
    git_blob_sha: Annotated[str, Field(pattern=r'^[0-9a-f]{40}$')]
    download_bytes: Offset


class DictionaryCatalog(ArtifactModel):
    catalog_id: Identity
    repository: str
    commit: Annotated[str, Field(pattern=r'^[0-9a-f]{40}$')]
    csv_ref: Hash
    tree_ref: Hash
    entries: list[DictionaryCatalogEntry]
    created_at: str


class DictionaryResource(ArtifactModel):
    resource_id: Identity
    catalog_id: Identity
    label: str
    title: str
    origin: Literal['download', 'import']
    source_url: str | None
    supplied_filename: str
    data_revision: str
    raw_sha256: Hash
    raw_bytes: Offset
    index_sha256: Hash
    index_bytes: Offset
    index_profile_ref: Hash
    lookup_profile_ref: Hash
    entry_count: Offset
    skipped_empty_rows: Offset
    diagnostics: list[Diagnostic]
    created_at: str


class DictionaryTask(ArtifactModel):
    task_id: Identity
    action: Literal['install', 'refresh_catalog', 'import']
    catalog_id: Identity
    labels: list[str]
    expected_bindings: dict[str, Offset]
    raw_import_sha256: Hash | None = None
    supplied_filename: str = ''
    state: Literal['queued', 'running', 'completed', 'failed', 'cancelled']
    stage: str
    current_label: str | None = None
    completed: dict[str, Identity] = Field(default_factory=dict)
    failures: dict[str, Diagnostic] = Field(default_factory=dict)
    download_bytes: Offset = 0
    download_total: Offset = 0
    indexed_entries: Offset = 0
    error: Diagnostic | None = None
    created_at: str
    updated_at: str


class DictionaryPreferences(ArtifactModel):
    selected_sources: list[str] | None = None
    mode: Literal['exact', 'partial', 'description'] = 'exact'


class ReferenceDictionarySelection(Model):
    sources: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list)


class DictionaryInstall(Model):
    catalog_id: Identity
    labels: Annotated[list[str], Field(min_length=1, max_length=100)]


class DictionaryTaskControl(Model):
    action: Literal['cancel', 'retry']


class DictionarySelectVersion(Model):
    catalog_id: Identity
    resource_id: Identity
    expected_version: Offset


class DictionaryCatalogSelection(Model):
    expected_version: Offset


class BackupPreferences(ArtifactModel):
    enabled: bool = True
    directory: Annotated[str, Field(min_length=1, max_length=4096)]
    interval_minutes: Annotated[int, Field(ge=15, le=10080)] = 60


class BackupFile(Model):
    path: Annotated[str, Field(min_length=1, max_length=512)]
    sha256: Hash
    size: Offset


class BackupManifest(ArtifactModel):
    archive_id: Identity
    library_id: Identity
    database_schema: Literal[1] = 1
    app_version: str
    created_at: str
    content_checkpoint: Offset
    files: list[BackupFile]
    counts: dict[str, int]
    incomplete_attempts: list[str] = Field(default_factory=list)


class BackupTask(ArtifactModel):
    task_id: Identity
    library_id: Identity
    action: Literal['create', 'restore']
    automatic: bool = False
    state: Literal['queued', 'running', 'completed', 'failed', 'cancelled'] = 'queued'
    stage: str = 'queued'
    directory: str
    archive_path: str | None = None
    archive_sha256: Hash | None = None
    archive_bytes: Offset = 0
    archive_id: str | None = None
    destination: str | None = None
    content_checkpoint: Offset = 0
    error: dict | None = None
    created_at: str
    updated_at: str


class RestoreInput(Model):
    upload_id: Annotated[str, Field(pattern=r'^upload_[0-9a-f]{32}$')]
    destination: Annotated[str, Field(min_length=1, max_length=4096)]


# 'house' is a person's own publication typography, for every project; 'publication' is one project's
# exceptions to it.
AppearanceLayer = Literal['global', 'project', 'editor', 'reader', 'house', 'publication']


class AppearanceSave(Model):
    project_id: Identity | None = None
    layer: AppearanceLayer
    expected_version: Offset
    data: dict


class AppearancePresetSave(Model):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    project_id: Identity | None = None
    purpose: Literal['all', 'editor', 'reader', 'publication'] = 'all'
    expected_version: Offset = 0
    data: dict
    archived: bool = False


class AppearancePreset(ArtifactModel):
    preset_id: Identity
    project_id: Identity | None
    name: str
    purpose: Literal['all', 'editor', 'reader', 'publication']
    preferences: dict
    archived: bool = False
    created_at: str
    updated_at: str


class AppearancePresetApply(Model):
    project_id: Identity | None = None
    layer: AppearanceLayer
    expected_version: Offset
    expected_preset_version: Positive


class AppearancePresetFile(ArtifactModel):
    kind: Literal['kanava-appearance-preset'] = 'kanava-appearance-preset'
    name: Annotated[str, Field(min_length=1, max_length=120)]
    purpose: Literal['all', 'editor', 'reader', 'publication']
    preferences: dict


class AppearancePresetImport(Model):
    project_id: Identity | None = None
    document: AppearancePresetFile


PublicationLayout = Literal[
    'target', 'target_phonetics', 'target_phonetics_source', 'source', 'target_source'
]


class PublicationRequest(Model):
    source_edition_id: Identity
    translation_edition_id: Identity | None = None
    layout: PublicationLayout = 'target_source'
    mode: Literal['draft', 'final'] = 'draft'
    annotation_types: list[Literal['research', 'editorial', 'pedurma']] = Field(default_factory=list)
    include_metadata: bool = Field(default=False, exclude_if=lambda value: not value)
    print_friendly_pdf: bool = Field(default=True, exclude_if=lambda value: value)


class PublicationUnit(Model):
    segment_id: Positive
    source_start: Offset
    source_end: Offset
    source_text: str
    source_content: SourceContent | None = Field(default=None, exclude_if=lambda v: v is None)
    type: Literal['prose', 'verse']
    formatting: Formatting
    formatting_ref: Hash | None
    list_item_id: str | None
    target_text: str | None
    target_marks: list[Mark]
    pair_revision_ref: Hash | None
    draft_ref: Hash | None
    policy_snapshot_ref: Hash | None
    ready_event_ref: Hash | None
    ready: bool
    phonetic_revision_ref: Hash | None
    phonetic_text: str | None
    diagnostics: list[Diagnostic]


class PublicationAnnotation(Model):
    annotation_id: Identity
    annotation_ref: Hash
    segment_id: Positive | None
    anchor_status: Literal['attached', 'project', 'unresolved']
    data: dict
    bibliography: list[Reference] = Field(default_factory=list, exclude_if=lambda value: not value)


class PublicationFont(Model):
    filename: str
    content_ref: Hash
    media_type: str


class PublicationDocument(ArtifactModel):
    document_id: Identity
    project_id: Identity
    project_ref: Hash
    title: str
    author: str
    source_edition_id: Identity
    source_edition_ref: Hash
    source_name: str
    text_version_id: Identity
    text_version_ref: Hash
    manifest_ref: Hash
    translation_edition_id: Identity | None
    translation_edition_ref: Hash | None
    edition_name: str | None
    target_language: Language | None
    layout: PublicationLayout
    mode: Literal['draft', 'final']
    policy_snapshot_ref: Hash | None
    style_profile_ref: Hash
    font_manifest_ref: Hash
    fonts: list[PublicationFont]
    units: list[PublicationUnit]
    annotations: list[PublicationAnnotation]
    diagnostics: list[Diagnostic]
    created_at: str
    # Documents captured before these choices existed used the project heading and publication palette.
    include_metadata: bool = Field(default=True, exclude_if=lambda value: value)
    print_friendly_pdf: bool = Field(default=False, exclude_if=lambda value: not value)


class PublicationOutput(Model):
    format: Literal['html', 'text', 'markdown', 'docx', 'pdf']
    media_type: str
    content_ref: Hash
    byte_count: Offset


class PublicationSnapshot(ArtifactModel):
    publication_id: Identity
    project_id: Identity
    document_ref: Hash
    renderer_ref: Hash
    outputs: list[PublicationOutput]
    created_at: str


class PublicationRender(Model):
    document_id: Identity
    formats: Annotated[
        list[Literal['html', 'text', 'markdown', 'docx', 'pdf']], Field(min_length=1, max_length=5)
    ] = Field(default_factory=lambda: ['html', 'text', 'markdown'])


class ReaderPublicationRequest(Model):
    github_token: Annotated[SecretStr, Field(min_length=1, max_length=512)]
    restricted: bool = False


class ReadingWindow(Model):
    segment_ids: Annotated[list[Positive], Field(min_length=1, max_length=120)]


class ReadingPosition(Model):
    text_version_id: Identity
    segment_id: Positive
    side: Literal['source', 'target', 'phonetic'] = 'target'
    offset: Offset = 0
    inset: Annotated[float, Field(ge=-2000, le=2000)] = 0
    layout: PublicationLayout = 'target_source'


class ReadingPositionSave(Model):
    expected_version: Offset
    position: ReadingPosition


class SourceDraftOpen(Model):
    operation_id: Identity
    base_text_version_id: Identity


class SourcePassageEdit(Model):
    segment_id: Positive
    text: str
    split_offsets: list[Positive] = Field(default_factory=list)


class SourceDraftSave(Model):
    operation_id: Identity
    expected_revision: Positive
    client_id: Identity
    passages: list[SourcePassageEdit] = Field(default_factory=list)
    replace_passages: bool = False
    join_after: list[Positive] | None = None
    name: str | None = None
    reason: str | None = None


class SourceDraftAction(Model):
    operation_id: Identity
    expected_revision: Positive


class PassageSplit(Model):
    operation_id: Identity
    segment_id: Positive
    # Where the second passage begins, in the passage's Tibetan. White space at the place belongs to neither.
    offset: Positive


class PassageMerge(Model):
    operation_id: Identity
    # Passages that follow one another, two or more.
    segment_ids: Annotated[list[Positive], Field(min_length=2, max_length=100)]


class PassageChangeUndo(Model):
    operation_id: Identity


class SourceDraft(ArtifactModel):
    source_draft_id: Identity
    project_id: Identity
    parent_source_edition_id: Identity
    working_source_edition_id: Identity | None
    base_text_version_id: Identity
    base_manifest_ref: Hash | None
    name: str
    reason: str = ""
    passages: list[SourcePassageEdit] = Field(default_factory=list)
    join_after: list[Positive] = Field(default_factory=list)
    state: Literal["editing", "completed", "abandoned"] = "editing"
    result_text_version_id: Identity | None = None
    client_id: str = ""
    created_at: str
    updated_at: str


class SourceEditionRename(Model):
    operation_id: Identity | None = Field(default=None, exclude_if=lambda value: value is None)
    expected_revision: Positive
    name: Annotated[str, Field(min_length=1)]


class SourceLineageEntry(Model):
    parent_segment_ids: Annotated[list[Positive], Field(min_length=1)]
    child_segment_ids: list[Positive]
    relation: Literal['unchanged', 'edited', 'split', 'merged', 'split_merged', 'removed']


class SourceLineage(ArtifactModel):
    parent_text_version_id: Identity
    child_text_version_id: Identity
    source_draft_ref: Hash
    entries: list[SourceLineageEntry]
    actor: str = Field(examples=['local-user', 'agent', 'system', 'kanava-automation'])
    created_at: str


class SourceTokenCorrection(Model):
    operation_id: Identity
    client_id: Identity
    expected_sequence: Offset
    expected_parent_revision: Offset
    expected_source_snapshot_id: Identity | None
    expected_preference_version: Offset
    boundaries: list[Positive]
    reason: Annotated[str, Field(min_length=1)]


class SourceTokenAdoption(Model):
    operation_id: Identity
    client_id: Identity
    expected_sequence: Offset
    expected_parent_revision: Offset
    expected_source_snapshot_id: Identity | None
    expected_preference_version: Offset
    preferred_snapshot_id: Identity
