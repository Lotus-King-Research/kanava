"""Strict additive contracts for editorial and completion workflows."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, field_validator

from .approach import Approach
from .contracts import (
    AnnotationInput,
    AutoFixSettings,
    Guidelines,
    Hash,
    Identity,
    Language,
    Model,
    Offset,
    PhoneticException,
    Positive,
    ProcessingSettings,
    PublicationRender,
    Reference,
)


class EditionUpdate(Model):
    operation_id: Identity
    expected_version: Positive
    name: Annotated[str, Field(min_length=1, max_length=500)]
    archived: bool = False


class EditionDuplicate(Model):
    operation_id: Identity
    client_id: Identity
    expected_version: Positive
    expected_content_hash: Hash
    name: Annotated[str, Field(min_length=1, max_length=500)]
    mode: Literal['drafts', 'blank'] = 'drafts'


class LanguageCreate(Model):
    operation_id: Identity
    language: Language
    source_edition_id: Identity
    expected_text_version_id: Identity


class ProjectManage(Model):
    auto_fix: AutoFixSettings | None = Field(default=None, exclude_if=lambda value: value is None)
    processing: ProcessingSettings | None = Field(default=None, exclude_if=lambda value: value is None)
    # Left out by a window opened before the setting existed: the project keeps its approach.
    approach: Approach | None = Field(default=None, exclude_if=lambda value: value is None)
    operation_id: Identity
    expected_version: Positive
    title: Annotated[str, Field(min_length=1, max_length=1000)]
    author: str = ''
    description: str = ''
    archived: bool = False


class BibliographySave(Model):
    operation_id: Identity
    expected_version: Offset
    reference: Reference
    active: bool = True


class TranslationIssueResolution(Model):
    operation_id: Identity
    expected_revision: Positive
    expected_draft_sequence: Offset
    review_event_id: Identity
    issue_indexes: Annotated[list[Offset], Field(min_length=1)]
    evidence_annotation_ids: Annotated[list[Identity], Field(min_length=1, max_length=20)]
    reason: Annotated[str, Field(min_length=1)]


class WitnessSave(Model):
    operation_id: Identity
    expected_version: Offset
    siglum: Annotated[str, Field(min_length=1, max_length=120)]
    description: str = ''
    reference_id: Identity | None = None
    active: bool = True


class AnnotationReattach(Model):
    operation_id: Identity
    expected_revision: Positive
    anchor: AnnotationInput
    reason: Annotated[str, Field(min_length=1)]


class VariantDraft(Model):
    operation_id: Identity
    client_id: Identity
    expected_annotation_revision: Positive
    source_edition_id: Identity
    variant_index: Offset
    expected_source_draft_id: Identity | None = None
    expected_source_draft_revision: Offset = 0


class WorkspacePreferences(Model):
    view: Literal['editor', 'reader'] = 'editor'
    editionId: Identity | None = None
    projectSourceId: Identity | None = None
    projectSourceVersion: Identity | None = None
    sourceDraftId: Identity | None = None
    searchQuery: Annotated[str, Field(max_length=1000)] = ''
    searchScope: Literal['all', 'source', 'target', 'annotations'] = 'all'
    passageFilter: Literal[
        'all', 'untranslated', 'draft', 'ai_findings', 'policy_updates', 'not_ready', 'ready'
    ] = 'all'
    sidebar_width: Annotated[int, Field(ge=180, le=480)] | None = None
    inspector_width: Annotated[int, Field(ge=300, le=900)] | None = None
    sidebar_collapsed: bool = False

    @field_validator('passageFilter', mode='before')
    @classmethod
    def former_filter(cls, value):
        # A workspace saved on the passages that needed word links opens on every passage.
        return 'all' if value == 'alignment' else value


class WorkspaceSave(Model):
    expected_version: Offset
    preferences: WorkspacePreferences


class GuidelinePresetSave(Model):
    operation_id: Identity
    expected_version: Offset = 0
    name: Annotated[str, Field(min_length=1, max_length=200)]
    guidelines: Guidelines
    active: bool = True


class HistoryRecover(Model):
    operation_id: Identity
    client_id: Identity
    record_id: Identity
    expected_version: Positive


class PhoneticDraftSave(Model):
    text_version_id: Identity
    operation_id: Identity
    client_id: Identity
    expected_version: Offset
    base_revision: Positive
    text: str
    reason: str = ''


class PhoneticDraftCommit(Model):
    text_version_id: Identity
    operation_id: Identity
    client_id: Identity
    expected_version: Positive


class PhoneticCandidateAccept(Model):
    text_version_id: Identity
    operation_id: Identity
    expected_revision: Positive
    candidate_id: Identity
    reason: Annotated[str, Field(min_length=1)]


class PhoneticExceptionsSave(Model):
    text_version_id: Identity
    operation_id: Identity
    expected_version: Offset
    entries: list[PhoneticException]


class PublicationTaskCreate(Model):
    operation_id: Identity
    render: PublicationRender


class PublicationTaskControl(Model):
    operation_id: Identity
    expected_version: Positive
    action: Literal['cancel', 'retry']


class PresetDraftUse(Model):
    operation_id: Identity
    client_id: Identity
    expected_sequence: Positive
    preset_id: Identity
    preset_revision: Positive


class PolicyCheckpointRecover(Model):
    operation_id: Identity
    client_id: Identity
    project_id: Identity
    translation_edition_id: Identity
    record_id: Identity
    expected_version: Positive


class GuidelinePresetFile(Model):
    schema_version: Literal[1] = 1
    name: Annotated[str, Field(min_length=1, max_length=200)]
    guidelines: Guidelines


class GuidelinePresetImport(Model):
    operation_id: Identity
    text: Annotated[str, Field(min_length=1, max_length=8_388_608)]
    filename: Annotated[str, Field(max_length=500)] = 'guidelines.json'


class PhoneticDraftRecover(Model):
    operation_id: Identity
    client_id: Identity
    text_version_id: Identity
    expected_version: Offset
    expected_head_revision: Positive
    recovery_draft_id: Identity
    expected_recovery_version: Positive
