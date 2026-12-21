"""Small JSON command-line adapter for Kanava's supported HTTP operations."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote, urlencode

import httpx
from pydantic import ValidationError

from . import agent_connections, agent_review
from .concordance_output import compact_concordance
from .contracts import DraftSave, PublicationRequest
from .project_policy import operation_key as _key


@dataclass(frozen=True)
class _Write:
    method: str
    path: str
    model: str | None
    help: str
    operation_id: Literal["required", "optional"] | None = None
    query: tuple[str, ...] = ()
    required_query: tuple[str, ...] = ()
    upload: bool = False
    filename_header: bool = False
    timeout: int | None = None
    input_help: str | None = None

    @property
    def arguments(self):
        return re.findall(r"\{(\w+)\}", self.path)


_WRITES = {
    "project-create": _Write(
        "POST",
        "/api/projects",
        "ProjectCreate",
        "Create a project with a source edition.",
        operation_id="required",
    ),
    "project-update": _Write(
        "PATCH",
        "/api/projects/{project_id}",
        "ProjectUpdate",
        "Edit project details or select a source edition.",
    ),
    "project-manage": _Write(
        "PATCH",
        "/api/projects/{project_id}/management",
        "ProjectManage",
        "Change a project's name or archive state.",
    ),
    "project-process": _Write(
        "POST",
        "/api/projects/{project_id}/process",
        "ProcessInput",
        "Queue processing for the selected source and editions.",
        operation_id="required",
    ),
    "project-priority": _Write(
        "PUT",
        "/api/projects/{project_id}/processing-priority",
        "ProjectPriorityUpdate",
        "Change a project's priority in the library processing queue.",
        operation_id="required",
    ),
    "workspace-save": _Write(
        "PUT", "/api/projects/{project_id}/workspace", "WorkspaceSave", "Save project workspace preferences."
    ),
    "project-collaborator-add": _Write(
        "PUT",
        "/api/projects/{project_id}/access",
        "ProjectEditorInput",
        "Give a collaborator access to an owned hosted project.",
        input_help="JSON with the collaborator's username.",
    ),
    "project-collaborator-remove": _Write(
        "DELETE",
        "/api/projects/{project_id}/access/{member_id}",
        None,
        "Remove a collaborator from an owned hosted project.",
    ),
    "library-select": _Write(
        "PUT",
        "/api/account/library",
        "library selection",
        "Select a restored account library with a legacy credential.",
    ),
    "agent-credential-revoke": _Write(
        "DELETE",
        "/auth/agents/{credential_id}",
        None,
        "Revoke a hosted agent credential in the connected account by public ID.",
    ),
    "agent-token-revoke": _Write(
        "DELETE", "/auth/tokens", None, "Revoke the bearer credential used by this connection."
    ),
    "source-edition-derive": _Write(
        "POST", "/api/source-editions/{source_id}/derive", "SourceDerive", "Derive a source edition."
    ),
    "source-edition-rename": _Write(
        "PATCH", "/api/source-editions/{source_id}", "SourceEditionRename", "Rename a source edition."
    ),
    "source-draft-open": _Write(
        "POST", "/api/source-editions/{source_id}/drafts/open", "SourceDraftOpen", "Open a source draft."
    ),
    "source-draft-save": _Write(
        "PUT", "/api/source-drafts/{draft_id}", "SourceDraftSave", "Save edits to a source draft."
    ),
    "source-draft-window": _Write(
        "POST", "/api/source-drafts/{draft_id}/window", "ReadingWindow", "Read a window of a source draft."
    ),
    "source-draft-position-save": _Write(
        "PUT",
        "/api/source-drafts/{draft_id}/position",
        "ReadingPositionSave",
        "Save the current source draft position.",
    ),
    "source-draft-finish": _Write(
        "POST",
        "/api/source-drafts/{draft_id}/finish",
        "SourceDraftAction",
        "Finish a source draft and save its source edition.",
    ),
    "source-draft-abandon": _Write(
        "POST", "/api/source-drafts/{draft_id}/abandon", "SourceDraftAction", "Abandon a source draft."
    ),
    "edition-create": _Write(
        "POST",
        "/api/projects/{project_id}/editions",
        "EditionCreate",
        "Create a translation edition.",
        operation_id="required",
    ),
    "edition-update": _Write(
        "PATCH",
        "/api/editions/{edition_id}",
        "EditionUpdate",
        "Edit a translation edition's name or archive state.",
    ),
    "edition-duplicate": _Write(
        "POST", "/api/editions/{edition_id}/duplicate", "EditionDuplicate", "Duplicate a translation edition."
    ),
    "merge-passages": _Write(
        "POST",
        "/api/editions/{edition_id}/segments/merge",
        "PassageMerge",
        "Merge two adjacent passages, keeping their translation as a draft.",
    ),
    "language-add": _Write(
        "POST",
        "/api/projects/{project_id}/languages",
        "LanguageCreate",
        "Add a translation language to a project.",
    ),
    "reading-window": _Write(
        "POST",
        "/api/editions/{edition_id}/reading-window",
        "ReadingWindow",
        "Read a window of a paired edition.",
    ),
    "editing-window": _Write(
        "POST",
        "/api/editions/{edition_id}/editing-window",
        "ReadingWindow",
        "Read a window of an edition for editing.",
    ),
    "reading-position-save": _Write(
        "PUT",
        "/api/editions/{edition_id}/reading-position",
        "ReadingPositionSave",
        "Save a position in Read.",
    ),
    "editing-position-save": _Write(
        "PUT",
        "/api/editions/{edition_id}/editing-position",
        "ReadingPositionSave",
        "Save a position in Translate.",
    ),
    "passage-tokenize": _Write(
        "POST",
        "/api/sources/{version_id}/segments/{segment_id}/tokenize",
        None,
        "Generate word boundaries for a source passage.",
    ),
    "word-boundaries-correct": _Write(
        "POST",
        "/api/editions/{edition_id}/segments/{segment_id}/source-tokens",
        "SourceTokenCorrection",
        "Correct a passage's word boundaries.",
    ),
    "word-boundaries-adopt": _Write(
        "POST",
        "/api/editions/{edition_id}/segments/{segment_id}/source-tokens/adopt",
        "SourceTokenAdoption",
        "Adopt updated word boundaries for a passage.",
    ),
    "word-draft-save": _Write(
        "POST",
        "/api/editions/{edition_id}/segments/{segment_id}/word-draft",
        "WordDraftSave",
        "Save a Word translation draft.",
    ),
    "passage-restore": _Write(
        "POST",
        "/api/editions/{edition_id}/segments/{segment_id}/restore/{revision}",
        "DraftSave",
        "Restore prior wording to a passage draft.",
    ),
    "passage-style-save": _Write(
        "PUT",
        "/api/sources/{version_id}/segments/{segment_id}/formatting",
        "FormattingInput",
        "Save passage style.",
    ),
    "suggestions-decide": _Write(
        "POST", "/api/proposals/decide", "ProposalDecision", "Accept or dismiss selected suggestions."
    ),
    "alignment-prepare": _Write(
        "POST",
        "/api/editions/{edition_id}/segments/{segment_id}/alignment-proposals",
        "AlignmentRepairInput",
        "Prepare an alignment for a passage draft.",
    ),
    "alignment-decide": _Write(
        "POST",
        "/api/alignment-proposals/{request_id}/decide",
        "AlignmentDecision",
        "Accept or dismiss a proposed alignment.",
    ),
    "point-answer": _Write(
        "POST",
        "/api/editions/{edition_id}/segments/{segment_id}/points/{point_id}",
        "PointDecision",
        "Keep or reopen a passage point.",
    ),
    "translation-issues-resolve": _Write(
        "POST",
        "/api/editions/{edition_id}/segments/{segment_id}/translation-issues/resolve",
        "TranslationIssueResolution",
        "Resolve translator questions using completed investigations.",
    ),
    "note-post": _Write("POST", "/api/projects/{project_id}/threads", "ThreadPost", "Add a note or reply."),
    "note-update": _Write(
        "PATCH",
        "/api/projects/{project_id}/threads/{note_id}",
        "ThreadUpdate",
        "Edit a note or change its assignment or state.",
    ),
    "note-retry": _Write(
        "POST",
        "/api/projects/{project_id}/threads/{note_id}/retry",
        "ThreadRetry",
        "Retry Translator work on a note.",
    ),
    "note-save": _Write(
        "PUT",
        "/api/projects/{project_id}/annotations/{annotation_id}",
        "AnnotationSave",
        "Save an anchored editorial note.",
    ),
    "note-reattach": _Write(
        "POST",
        "/api/projects/{project_id}/annotations/{annotation_id}/reattach",
        "AnnotationReattach",
        "Reattach an editorial note to its source.",
    ),
    "note-variant-draft": _Write(
        "POST",
        "/api/projects/{project_id}/annotations/{annotation_id}/variant-draft",
        "VariantDraft",
        "Open a source draft from a variant in a note.",
    ),
    "bibliography-save": _Write(
        "PUT",
        "/api/projects/{project_id}/bibliography/{reference_id}",
        "BibliographySave",
        "Save a bibliography entry.",
    ),
    "witness-save": _Write(
        "PUT", "/api/projects/{project_id}/witnesses/{witness_id}", "WitnessSave", "Save a source witness."
    ),
    "collection-import-inspect": _Write(
        "POST",
        "/api/policy-imports/sources",
        "PolicyImportInput",
        "Inspect a glossary or guidelines import.",
        operation_id="required",
    ),
    "collection-import-preview": _Write(
        "POST",
        "/api/policy-imports/previews",
        "PolicyImportMapping",
        "Preview a collection import with the supplied column choices.",
        operation_id="required",
    ),
    "collection-import-accept": _Write(
        "POST",
        "/api/policy-imports/previews/{preview_id}/accept",
        "PolicyImportAccept",
        "Accept a collection import preview.",
        operation_id="required",
    ),
    "collection-draft-save": _Write(
        "PUT",
        "/api/policy-drafts/{draft_id}",
        "PolicyDraftSave",
        "Save a collection draft.",
        operation_id="required",
    ),
    "collection-draft-apply": _Write(
        "POST",
        "/api/policy-drafts/{draft_id}/apply",
        "PolicyDraftAction",
        "Apply a collection draft.",
        operation_id="required",
    ),
    "collection-draft-discard": _Write(
        "POST",
        "/api/policy-drafts/{draft_id}/discard",
        "PolicyDraftAction",
        "Discard a collection draft.",
        operation_id="required",
    ),
    "collection-draft-copy": _Write(
        "POST",
        "/api/policy-drafts/{draft_id}/copy",
        "PolicyDraftRecover",
        "Recover a collection draft as a copy.",
        operation_id="required",
    ),
    "collection-draft-compare": _Write(
        "POST",
        "/api/policy-drafts/{draft_id}/compare",
        "PolicyDraftAction",
        "Compare a collection draft with its saved revision.",
        operation_id="required",
    ),
    "collection-draft-merge": _Write(
        "POST",
        "/api/policy-drafts/{draft_id}/merge",
        "PolicyDraftMerge",
        "Merge retained changes into a collection draft.",
        operation_id="required",
    ),
    "collection-save": _Write(
        "PUT",
        "/api/policies/{policy_id}",
        "PolicyInput",
        "Save a glossary or guidelines collection.",
        operation_id="required",
    ),
    "collection-restore": _Write(
        "POST",
        "/api/policies/{policy_id}/restore",
        "PolicyRestore",
        "Restore a collection revision.",
        operation_id="required",
    ),
    "shared-collections-select": _Write(
        "PUT",
        "/api/projects/{project_id}/shared-policies",
        "SharedPolicySelection",
        "Choose shared collections for a project.",
        operation_id="required",
    ),
    "glossary-select": _Write(
        "PUT",
        "/api/projects/{project_id}/glossary",
        "GlossarySelection",
        "Choose glossary collections for a project.",
        operation_id="required",
    ),
    "glossary-collection-create": _Write(
        "POST",
        "/api/projects/{project_id}/glossary/collections",
        "GlossaryCreate",
        "Create a glossary collection.",
        operation_id="required",
    ),
    "glossary-table-save": _Write(
        "PATCH", "/api/policies/{policy_id}/table", "TableSave", "Save edits to a glossary table."
    ),
    "guideline-preset-save": _Write(
        "PUT", "/api/guideline-presets/{preset_id}", "GuidelinePresetSave", "Save a guidelines preset."
    ),
    "guideline-preset-use": _Write(
        "POST",
        "/api/policy-drafts/{draft_id}/preset-use",
        "PresetDraftUse",
        "Apply a guidelines preset to a collection draft.",
    ),
    "guideline-preset-import": _Write(
        "POST", "/api/guideline-presets/import", "GuidelinePresetImport", "Import a guidelines preset."
    ),
    "collection-checkpoint-recover": _Write(
        "POST",
        "/api/policy-drafts/{draft_id}/recover-checkpoint",
        "PolicyCheckpointRecover",
        "Recover a collection draft checkpoint.",
    ),
    "appearance-save": _Write(
        "PUT", "/api/appearance/preferences", "AppearanceSave", "Save appearance preferences."
    ),
    "appearance-preset-create": _Write(
        "POST",
        "/api/appearance/presets",
        "AppearancePresetSave",
        "Create an appearance preset.",
        operation_id="required",
    ),
    "appearance-preset-import": _Write(
        "POST",
        "/api/appearance/presets/import",
        "AppearancePresetImport",
        "Import an appearance preset.",
        operation_id="required",
    ),
    "appearance-preset-update": _Write(
        "PUT",
        "/api/appearance/presets/{preset_id}",
        "AppearancePresetSave",
        "Update an appearance preset.",
        operation_id="required",
    ),
    "appearance-preset-apply": _Write(
        "POST",
        "/api/appearance/presets/{preset_id}/apply",
        "AppearancePresetApply",
        "Apply an appearance preset.",
    ),
    "settings-save": _Write(
        "PUT", "/api/settings/{scope}/{key}", "SettingSave", "Save a library or project setting."
    ),
    "models-save": _Write(
        "PUT", "/api/settings/models", "SaveModels", "Save the library's model assignments."
    ),
    "models-refresh": _Write(
        "POST",
        "/api/settings/models/refresh",
        "RefreshModels",
        "Refresh the library's model catalogue.",
        timeout=120,
    ),
    "phonetics-edit": _Write(
        "PUT",
        "/api/source-editions/{source_id}/phonetics/{segment_id}",
        "PhoneticEdit",
        "Edit a passage's phonetics.",
        required_query=("text_version_id",),
    ),
    "phonetics-draft-save": _Write(
        "PUT",
        "/api/source-editions/{source_id}/phonetics/{segment_id}/draft",
        "PhoneticDraftSave",
        "Save a phonetic draft.",
    ),
    "phonetics-draft-accept": _Write(
        "POST",
        "/api/source-editions/{source_id}/phonetics/{segment_id}/draft/accept",
        "PhoneticDraftCommit",
        "Accept an exact phonetic draft.",
    ),
    "phonetics-draft-recover": _Write(
        "POST",
        "/api/source-editions/{source_id}/phonetics/{segment_id}/draft/recover",
        "PhoneticDraftRecover",
        "Recover a phonetic draft.",
    ),
    "phonetics-candidate-accept": _Write(
        "POST",
        "/api/source-editions/{source_id}/phonetics/{segment_id}/candidates/accept",
        "PhoneticCandidateAccept",
        "Accept a phonetic candidate.",
    ),
    "phonetics-exceptions-save": _Write(
        "PUT",
        "/api/source-editions/{source_id}/phonetic-exceptions",
        "PhoneticExceptionsSave",
        "Save phonetic exceptions for a source edition.",
    ),
    "golden-edition-create": _Write(
        "POST",
        "/api/golden-editions",
        "GoldenStart",
        "Start preparing a Golden Edition.",
        operation_id="required",
    ),
    "golden-edition-sources-save": _Write(
        "PUT",
        "/api/golden-editions/{preparation_id}/sources",
        "GoldenSources",
        "Save the witnesses for a Golden Edition.",
        operation_id="required",
    ),
    "golden-edition-control": _Write(
        "POST",
        "/api/golden-editions/{preparation_id}/control",
        "GoldenControl",
        "Run or steer Golden Edition preparation.",
        operation_id="required",
    ),
    "golden-reading-save": _Write(
        "PUT",
        "/api/golden-editions/{preparation_id}/reading",
        "GoldenChoice",
        "Record a Golden Edition reading decision.",
        operation_id="required",
    ),
    "golden-reading-add": _Write(
        "POST",
        "/api/golden-editions/{preparation_id}/readings",
        "GoldenReading",
        "Add your own reading at a Golden Edition variant, or an emendation where the witnesses agree; "
        "`record` records it at once.",
        operation_id="required",
    ),
    "golden-reading-change": _Write(
        "POST",
        "/api/golden-editions/{preparation_id}/readings/change",
        "GoldenReadingChange",
        "Change the words of a Golden Edition reading you added.",
        operation_id="required",
    ),
    "golden-reading-remove": _Write(
        "POST",
        "/api/golden-editions/{preparation_id}/readings/remove",
        "GoldenReadingRemove",
        "Remove a Golden Edition reading you added; an emendation with none left is gone.",
        operation_id="required",
    ),
    "golden-reading-clear": _Write(
        "POST",
        "/api/golden-editions/{preparation_id}/reading/clear",
        "GoldenClear",
        "Clear a Golden Edition reading decision.",
        operation_id="required",
    ),
    "dictionary-install": _Write(
        "POST",
        "/api/dictionaries/install",
        "DictionaryInstall",
        "Queue dictionary installation.",
        operation_id="required",
    ),
    "dictionary-catalog-select": _Write(
        "POST",
        "/api/dictionaries/catalogs/{catalog_id}/select",
        "DictionaryCatalogSelection",
        "Select a dictionary catalogue.",
    ),
    "dictionary-refresh": _Write(
        "POST",
        "/api/dictionaries/refresh",
        None,
        "Refresh the dictionary catalogue.",
        operation_id="required",
    ),
    "dictionary-task-control": _Write(
        "POST",
        "/api/dictionaries/tasks/{task_id}/control",
        "DictionaryTaskControl",
        "Control a dictionary installation task.",
    ),
    "dictionary-version-select": _Write(
        "POST",
        "/api/dictionaries/{label}/select",
        "DictionarySelectVersion",
        "Select an installed dictionary version.",
    ),
    "dictionary-import": _Write(
        "POST",
        "/api/dictionaries/{label}/import",
        None,
        "Upload a dictionary file for import.",
        operation_id="required",
        required_query=("catalog_id",),
        upload=True,
        filename_header=True,
    ),
    "publication-capture": _Write(
        "POST",
        "/api/projects/{project_id}/publication-documents",
        "PublicationRequest",
        "Capture a publication document.",
        operation_id="required",
    ),
    "publication-render": _Write(
        "POST",
        "/api/projects/{project_id}/publications",
        "PublicationRender",
        "Render and save a captured publication.",
        operation_id="required",
    ),
    "publication-delete": _Write(
        "DELETE",
        "/api/publications/{publication_id}",
        None,
        "Delete a saved publication.",
        operation_id="required",
    ),
    "publication-preview": _Write(
        "POST",
        "/api/projects/{project_id}/publication-preview",
        "PublicationRequest",
        "Preview a publication with the supplied layout.",
        query=("start", "limit", "workbench_fonts"),
    ),
    "publication-problems": _Write(
        "POST",
        "/api/projects/{project_id}/publication-problems",
        "PublicationRequest",
        "Check for publication problems.",
    ),
    "publication-task-create": _Write(
        "POST",
        "/api/projects/{project_id}/publication-tasks",
        "PublicationTaskCreate",
        "Queue rendering of a publication.",
    ),
    "publication-task-control": _Write(
        "POST",
        "/api/publication-tasks/{task_id}/control",
        "PublicationTaskControl",
        "Control a publication task.",
    ),
    "backup-preferences-save": _Write(
        "PUT", "/api/backups/preferences", "SettingSave", "Save backup preferences.", operation_id="optional"
    ),
    "backup-create": _Write(
        "POST", "/api/backups", None, "Queue a backup of this library.", operation_id="required"
    ),
    "backup-retry": _Write("POST", "/api/backups/{task_id}/retry", None, "Retry a backup task."),
    "backup-import": _Write("POST", "/api/backups/import", None, "Upload a backup archive.", upload=True),
    "backup-restore": _Write(
        "POST",
        "/api/backups/restore",
        "RestoreInput",
        "Restore a backup to a separate library.",
        operation_id="required",
    ),
    "concordance-source-connect": _Write(
        "POST", "/api/concordance/sources", "ConcordanceSourceConnect", "Connect a concordance source."
    ),
    "memory-reuse": _Write(
        "POST",
        "/api/editions/{edition_id}/segments/{segment_id}/reuse",
        "MemoryReuse",
        "Reuse retained wording in a passage draft.",
    ),
    "research-start": _Write(
        "POST", "/api/projects/{project_id}/research", "ResearchInput", "Start passage research."
    ),
    "research-pin": _Write("POST", "/api/research/{result_id}/pin", None, "Pin a research result as a note."),
}

_WRITE_ALIASES = {
    "thread-post": "note-post",
    "thread-update": "note-update",
    "thread-retry": "note-retry",
    "project-editor-add": "project-collaborator-add",
    "project-editor-remove": "project-collaborator-remove",
}
_AGENT_HEADER = {"X-Kanava-Client": "agent-cli"}


class AgentError(Exception):
    def __init__(self, code, message, **details):
        self.payload = {"code": code, "message": message, **details}
        super().__init__(message)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise AgentError("ARGUMENT_ERROR", message)


def _timeout(value):
    try:
        seconds = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("timeout must be a finite nonnegative number") from exc
    if not math.isfinite(seconds) or seconds < 0:
        raise argparse.ArgumentTypeError("timeout must be a finite nonnegative number")
    return seconds


def _register_write(parser, operation):
    parser.add_argument("--base-url", default=argparse.SUPPRESS)
    for argument in operation.arguments:
        parser.add_argument(
            argument,
            type=int if argument in {"segment_id", "revision"} else str,
            metavar="passage" if argument == "segment_id" else None,
        )
    if operation.model:
        parser.add_argument(
            "--input",
            type=Path,
            required=True,
            help=operation.input_help or f"Native {operation.model} JSON.",
        )
    if operation.operation_id:
        parser.add_argument(
            "--operation-id",
            required=operation.operation_id == "required",
            help="Stable operation ID to send in X-Operation-Id.",
        )
    for query in (*operation.query, *operation.required_query):
        parser.add_argument("--" + query.replace("_", "-"), required=query in operation.required_query)
    if operation.upload:
        parser.add_argument("--file", type=Path, required=True, help="File to upload.")


def _parser():
    parser = Parser(
        prog="kanava agent",
        description=(
            "Operate Kanava through its native API; output is JSON. Saved connections work across projects "
            "and sessions."
        ),
    )
    parser.add_argument(
        "--base-url", help="Exact server origin; defaults to the selected profile, then loopback."
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--profile", help="Saved connection name (otherwise KANAVA_PROFILE or the saved default)."
    )
    selection.add_argument(
        "--no-profile",
        action="store_true",
        help="Ignore saved profiles for intentional local or explicit legacy-token use.",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    agent_connections.register(commands)
    api_get = commands.add_parser(
        "api-get", help="GET one native /api/ path, with an optional query, using the selected connection."
    )
    api_get.add_argument("path")
    api_get.add_argument(
        "--output",
        type=Path,
        help="Save the response body to a file. Artifact downloads are verified by SHA-256.",
    )
    api_get.add_argument("--base-url", default=argparse.SUPPRESS)
    collaborators = commands.add_parser(
        "project-collaborator-list", help="List collaborators on an owned hosted project."
    )
    list_alias = commands.add_parser("project-editor-list", prog=f"{parser.prog} project-collaborator-list")
    list_alias.set_defaults(command="project-collaborator-list")
    for command in (collaborators, list_alias):
        command.add_argument("project_id")
    credentials = commands.add_parser(
        "agent-credential-list", help="List public agent credential metadata for the connected account."
    )
    for command in (collaborators, list_alias, credentials):
        command.add_argument("--base-url", default=argparse.SUPPRESS)
    decisions = commands.add_parser(
        "signoff-decisions", help="Record editorial decisions for the project's current sign-off findings."
    )
    decisions.add_argument("project_id")
    decisions.add_argument("--input", type=Path, required=True)
    gemini_key = commands.add_parser(
        "review-key-set", help="Set the Gemini AI review key from a private file."
    )
    gemini_key.add_argument("--key-file", type=Path, required=True)
    schema = commands.add_parser(
        "schema", help="List native request schemas, or retrieve one complete JSON Schema by name."
    )
    schema.add_argument(
        "name", nargs="?", help="Native request model, for example DraftSave or ReviewCorrectionApply."
    )
    schema.add_argument("--base-url", default=argparse.SUPPRESS)
    agent_review.register(commands)
    concordance = commands.add_parser(
        "concordance", help="Find citable Tibetan witnesses and constructions. See schema ConcordanceQuery."
    )
    concordance.add_argument("--input", type=Path, required=True)
    concordance.add_argument("--base-url", default=argparse.SUPPRESS)
    concordance.add_argument(
        "--compact", action="store_true", help="Use compact evidence output for agent context."
    )
    concordance_records = commands.add_parser(
        "concordance-register-records", help="Register citable records on fixed project segments."
    )
    concordance_records.add_argument("--project-id", required=True)
    concordance_records.add_argument("--input", type=Path, required=True)
    for action in ('inspect', 'validate', 'import', 'export'):
        command = commands.add_parser(
            'completed-' + action,
            help='Completed-work package: '
            + (
                'export retained ORIGINAL input (native edits/history use backup).'
                if action == 'export'
                else action + ' through the native API; no translation jobs.'
            ),
        )
        command.add_argument('--base-url', default=argparse.SUPPRESS)
        if action == 'export':
            command.add_argument('package_id')
            command.add_argument('--output', type=Path, required=True)
        else:
            command.add_argument('--input', type=Path, required=True)
        if action == 'import':
            command.add_argument('--operation-id', required=True)
    imported_status = commands.add_parser(
        "imported-status", help="Read what an imported English edition still needs before review."
    )
    imported_accept = commands.add_parser(
        "imported-accept",
        help=(
            "Align imported English with the alignment model and accept it unchanged; no translation, AI "
            "review or Ready."
        ),
    )
    for command in (imported_status, imported_accept):
        command.add_argument("edition_id")
        command.add_argument("--base-url", default=argparse.SUPPRESS)
    imported_accept.add_argument("--operation-id", required=True)
    imported_accept.add_argument(
        "--batch-size",
        type=int,
        metavar="PASSAGES",
        choices=range(1, 41),
        help="Passages per alignment model call (1–40, default 8).",
    )
    imported_accept.add_argument(
        "--parallel", type=int, choices=range(1, 5), help="Concurrent alignment calls (1–4, default 2)."
    )
    translate = commands.add_parser(
        "translate", help="Import Tibetan, install policy, and start native processing."
    )
    translate.add_argument("--url", required=True)
    prepare = commands.add_parser("prepare", help="Import Tibetan and install policy with processing paused.")
    source = prepare.add_mutually_exclusive_group(required=True)
    source.add_argument("--url")
    source.add_argument("--text", type=Path, help="UTF-8 Tibetan source file.")
    for command in (translate, prepare):
        command.add_argument("--policy", type=Path, required=True)
        command.add_argument("--operation-id", required=True)
        command.add_argument(
            "--parallel",
            type=int,
            choices=range(1, 17),
            help="Concurrent passages (default: 4; retries retain the recorded value).",
        )
    for command in (translate, prepare):
        command.add_argument(
            "--word-translation",
            action="store_true",
            default=None,
            help="Include Word translation during project setup.",
        )
        command.add_argument(
            "--word-matching",
            action=argparse.BooleanOptionalAction,
            help="Require word links (defaults to on with --word-translation, otherwise off).",
        )
        command.add_argument(
            "--fully-automatic",
            action="store_true",
            help="Enable Auto-translate, Auto-review, Auto-fix, and Final edit.",
        )
        command.add_argument(
            "--prepare-signoff",
            action="store_true",
            default=None,
            help="Prepare the project for one human sign-off after processing.",
        )
        command.add_argument(
            "--auto-fix",
            nargs="?",
            const=3,
            type=int,
            choices=range(1, 6),
            metavar="ROUNDS",
            help="Automatically correct AI findings; default 3 rounds when enabled.",
        )
    start = commands.add_parser("start", help="Translate the selected source of an existing project.")
    start.add_argument("project_id")
    start.add_argument("--policy", type=Path, required=True)
    start.add_argument("--operation-id", required=True)
    start.add_argument(
        "--parallel",
        type=int,
        choices=range(1, 17),
        help="Concurrent passages (default: 4; retries retain the recorded value).",
    )
    for command in (prepare, translate, start):
        command.add_argument(
            "--processing",
            choices=("group", "whole"),
            help=(
                "One model turn per translation group, the passages that belong together (default), or the "
                "whole text in one turn."
            ),
        )
    status = commands.add_parser("status", help="Read translation coverage and review readiness.")
    status.add_argument("project_id")
    pipeline = commands.add_parser("pipeline", help="Read project pipeline switches or set one switch.")
    pipeline.add_argument("project_id")
    pipeline.add_argument("--set", nargs=2, metavar=("STAGE", "on|off"))
    pipeline.add_argument("--operation-id")
    usage = commands.add_parser(
        "usage", help="Report model token usage and coverage for a project or library."
    )
    usage.add_argument("project_id", nargs="?")
    usage.add_argument("--offset", type=int, default=0)
    usage.add_argument("--limit", type=int, default=50)
    usage.add_argument("--base-url", default=argparse.SUPPRESS)
    control = commands.add_parser("control", help="Control an existing processing job.")
    control.add_argument("job_id")
    control.add_argument("action", choices=("pause", "cancel", "resume", "retry"))
    control.add_argument("--expected-state", help="Apply only if the job still has this state.")
    resume = commands.add_parser("processing-resume", help="Resume stopped processing for a project.")
    resume.add_argument("project_id")
    review_again = commands.add_parser(
        "review-again", help="Review an edition under its current instructions."
    )
    review_again.add_argument("edition_id")
    review_again.add_argument("--operation-id", required=True)
    for name, operation in _WRITES.items():
        _register_write(commands.add_parser(name, help=operation.help), operation)
    for alias, name in _WRITE_ALIASES.items():
        command = commands.add_parser(alias, prog=f"{parser.prog} {name}")
        _register_write(command, _WRITES[name])
        command.set_defaults(command=name)
    wait = commands.add_parser("wait", help="Wait a bounded time for a project to be ready for human review.")
    wait.add_argument("project_id")
    wait.add_argument("--timeout", type=_timeout, default=60)
    passage = commands.add_parser("passage", help="Inspect exact passage text, findings and proposals.")
    alignments = commands.add_parser("alignments", help="Inspect retained alignment proposals for a passage.")
    commit = commands.add_parser("commit", help="Accept the current aligned draft and queue fresh AI review.")
    reopen = commands.add_parser("reopen-passage", help="Reopen the inspected accepted passage revision.")
    reopen.add_argument("--revision", type=int, required=True)
    reopen.add_argument("--operation-id", required=True)
    save_draft = commands.add_parser(
        "save-draft", help="Save native DraftSave JSON with its exact supplied revision guards."
    )
    save_draft.add_argument("--input", type=Path, required=True)
    fix = commands.add_parser("fix-passage", help="Queue one agent correction and a fresh AI review.")
    fix.add_argument("--review-event-id", required=True)
    fix.add_argument("--expected-revision", type=int, required=True)
    fix.add_argument("--expected-draft-sequence", type=int, required=True)
    review_passage = commands.add_parser(
        "review-passage", help="Ask for an AI review of a passage's accepted translation."
    )
    review_passage.add_argument("--operation-id", required=True)
    for command in (passage, alignments, commit, reopen, save_draft, fix, review_passage):
        command.add_argument("edition_id")
        command.add_argument("segment_id", type=int)
    proposals = commands.add_parser(
        "accept-proposals", help="Apply explicitly selected suggestions to their draft."
    )
    proposals.add_argument("proposal_ids", nargs="+")
    alignment = commands.add_parser(
        "accept-alignment", help="Apply an explicitly selected alignment to its draft."
    )
    alignment.add_argument("request_id")
    for command in (proposals, alignment, commit, fix):
        command.add_argument("--operation-id", required=True)
    commit.add_argument(
        "--expected-sequence", type=int, required=True, help="Exact draft sequence inspected by the caller."
    )
    commit.add_argument(
        "--expected-parent-revision",
        type=int,
        required=True,
        help="Exact accepted revision inspected by the caller (0 if absent).",
    )
    commit.add_argument("--reason", default="Agent correction")
    phonetics = commands.add_parser(
        "phonetics-generate", help="Generate or compare deterministic LKT phonetics for a passage."
    )
    phonetics.add_argument("source_id")
    phonetics.add_argument("segment_id", type=int)
    carry = commands.add_parser(
        "carry-forward",
        help="Read which passages kept their English across a source checkpoint, and why others did not.",
    )
    carry.add_argument("edition_id")
    carry.add_argument("--outcome", choices=("carried", "translate", "kept"))
    carry.add_argument("--after", type=int, default=0, help="Return passages after this segment ID.")
    carry.add_argument("--limit", type=int, default=100)
    carry_run = commands.add_parser(
        "carry-forward-run",
        help=(
            "Carry, or resume carrying, eligible English from the parent edition; edited passages are never "
            "overwritten."
        ),
    )
    carry_run.add_argument("edition_id")
    carry_run.add_argument("--operation-id", required=True)
    suggestion = commands.add_parser(
        "use-memory-suggestion",
        help="Apply one offered translation memory suggestion as a guarded draft (no human Ready).",
    )
    suggestion.add_argument("edition_id")
    suggestion.add_argument("segment_id", type=int)
    suggestion.add_argument("record_id", help="A suggestion record_id from the passage's memory.suggestions.")
    suggestion.add_argument("--operation-id", required=True)
    suggestion.add_argument(
        "--expected-sequence", type=int, required=True, help="Exact draft sequence inspected by the caller."
    )
    suggestion.add_argument(
        "--expected-parent-revision",
        type=int,
        required=True,
        help="Exact accepted revision inspected by the caller (0 if absent).",
    )
    option = commands.add_parser(
        "take-option",
        help=(
            "Make one of a passage's offered wordings (its options) the working draft, or the accepted "
            "wording again (no human Ready)."
        ),
    )
    option.add_argument("edition_id")
    option.add_argument("segment_id", type=int)
    option.add_argument(
        "option_id",
        help="An option_id from the passage's options, or 'accepted' for the accepted wording as it stands.",
    )
    option.add_argument("--operation-id", required=True)
    option.add_argument(
        "--expected-sequence", type=int, required=True, help="Exact draft sequence inspected by the caller."
    )
    option.add_argument(
        "--expected-parent-revision",
        type=int,
        required=True,
        help="Exact accepted revision the options were read for.",
    )
    export = commands.add_parser(
        "export", help="Render and download a publication through the native task queue."
    )
    export.add_argument("project_id")
    export.add_argument("--input", type=Path, required=True, help="Native PublicationRequest JSON.")
    export.add_argument("--format", choices=("html", "text", "markdown", "docx", "pdf"), required=True)
    export.add_argument("--operation-id", required=True)
    export.add_argument("--output", type=Path, required=True)
    export.add_argument("--timeout", type=_timeout, default=120)
    reader = commands.add_parser(
        "publish-reader", help="Open a public Padma Reader pull request for a saved Final publication."
    )
    reader.add_argument("publication_id")
    reader.add_argument("--operation-id", required=True)
    reader.add_argument(
        "--restricted",
        action="store_true",
        help="Ask readers to acknowledge authorization before opening the public files.",
    )
    for command in (
        translate,
        prepare,
        start,
        status,
        control,
        resume,
        review_again,
        wait,
        passage,
        alignments,
        proposals,
        alignment,
        commit,
        reopen,
        save_draft,
        fix,
        review_passage,
        phonetics,
        export,
        reader,
        carry,
        carry_run,
        suggestion,
    ):
        command.add_argument("--base-url", default=argparse.SUPPRESS)
    return parser


def _id(value):
    return quote(value, safe="")


def _redact(value, token):
    """Never echo the active credential, including nested server diagnostics."""
    if not token:
        return value
    if isinstance(value, str):
        return value.replace(token, "[credential redacted]")
    if isinstance(value, list):
        return [_redact(item, token) for item in value]
    if isinstance(value, dict):
        return {_redact(key, token): _redact(item, token) for key, item in value.items()}
    return value


def api_request(client, method, path, *, operation_id=None, timeout=None, raw=False, headers=None, **kwargs):
    headers = (headers or {}) | _AGENT_HEADER
    if operation_id:
        headers["X-Operation-Id"] = operation_id
    if timeout is not None:
        kwargs["timeout"] = timeout
    request = client.build_request(method, path, headers=headers, **kwargs)
    return _response(client, path, client.send(request), raw=raw)


def _response(client, path, response, *, raw=False):
    if response.is_redirect:
        raise AgentError(
            "API_REDIRECT_REFUSED",
            (
                "Kanava returned a redirect. Configure the final exact origin explicitly; no redirect was "
                "followed."
            ),
            http_status=response.status_code,
        )
    if response.status_code == 401:
        raise AgentError(
            "AUTHENTICATION_REQUIRED",
            (
                "Kanava requires a valid credential. The selected grant may be revoked, expired or disabled; "
                "check connection-status or reconfigure it explicitly."
            ),
            http_status=401,
        )
    if raw and response.is_success:
        return response
    authorization = client.headers.get("Authorization", "")
    token = authorization.removeprefix("Bearer ") if authorization.startswith("Bearer ") else ""
    try:
        response.read()
        value = response.json()
    except ValueError as exc:
        raise AgentError(
            "API_RESPONSE_INVALID", "Kanava returned a non-JSON response.", http_status=response.status_code
        ) from exc
    if not response.is_success:
        if isinstance(value, dict):
            safe = _redact(value, token)
            code = safe.get("code", "API_ERROR")
            if not isinstance(code, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", code):
                code = "API_ERROR"
            message = safe.get("message")
            raise AgentError(
                code,
                message if isinstance(message, str) else "Kanava rejected the operation.",
                http_status=response.status_code,
                diagnostics=safe.get("diagnostics", []),
            )
        raise AgentError("API_ERROR", "Kanava rejected the operation.", http_status=response.status_code)
    # Identity metadata is validated before it can be stored or displayed; a
    # credential echo there must fail validation instead of becoming a label.
    return value if path == "/auth/session" else _redact(value, token)


def _native_write(client, args, operation):
    path = operation.path.format(**{name: _id(str(getattr(args, name))) for name in operation.arguments})
    params = {
        name: getattr(args, name)
        for name in (*operation.query, *operation.required_query)
        if getattr(args, name) is not None
    }
    kwargs = {"operation_id": getattr(args, "operation_id", None), "timeout": operation.timeout}
    if params:
        kwargs["params"] = params
    if operation.upload:
        headers = {"Content-Type": "application/octet-stream"}
        if operation.filename_header:
            headers["X-Kanava-Filename"] = _id(args.file.name)
        with args.file.open("rb") as source:
            return api_request(client, operation.method, path, content=source, headers=headers, **kwargs)
    if operation.model:
        kwargs["json"] = json.loads(args.input.read_text(encoding="utf-8"))
    return api_request(client, operation.method, path, **kwargs)


def _load_policy(args):
    if not args.operation_id.strip():
        raise AgentError("ARGUMENT_ERROR", "operation-id must not be empty")
    return {"text": args.policy.read_bytes().decode("utf-8"), "filename": args.policy.name}


def _parallel(args, job=None):
    if args.parallel is not None:
        return args.parallel
    if job is None:
        return 4
    payload = json.loads(job["payload"]) if isinstance(job["payload"], str) else job["payload"]
    return payload.get("max_parallel_segments", 1)


def _prepare(client, args):
    policy = _load_policy(args)
    prior = _receipt(client, args.operation_id, "import")
    previous_job = (
        api_request(client, "GET", f"/api/jobs/{_id(prior['result']['job_id'])}/summary")["job"]
        if prior["found"]
        else None
    )
    source = {"url": args.url} if args.url is not None else {"text": args.text.read_bytes().decode("utf-8")}
    rounds = args.auto_fix
    retained = prior["result"]["project"] if prior["found"] else {}
    auto_fix = {"enabled": True, "rounds": rounds} if rounds is not None else retained.get("auto_fix")
    include_word = args.word_translation
    if include_word is None:
        include_word = retained.get("include_word_translation")
    word_matching = args.word_matching if args.word_matching is not None else retained.get("word_matching")
    stages = {key: retained[key] for key in ("auto_translate", "auto_review") if key in retained}
    if retained.get("final_edit_cycle"):
        stages["final_edit"] = True
    if args.prepare_signoff or retained.get("signoff_cycle"):
        stages["prepare_signoff"] = True
    if args.fully_automatic:
        stages["fully_automatic"] = True
    project = {
        **source,
        "max_parallel_segments": _parallel(args, previous_job),
        **stages,
        **({"auto_fix": auto_fix} if auto_fix else {}),
        **({"include_word_translation": include_word} if include_word is not None else {}),
        **({"word_matching": word_matching} if word_matching is not None else {}),
        **_processing(args, prior),
    }
    result = api_request(
        client,
        "POST",
        "/api/projects/policy-setup",
        operation_id=args.operation_id,
        json={"project": project, "policy": policy, "start": args.command == "translate"},
    )
    return {**result, "operation_id": args.operation_id}


def _receipt(client, operation_id, step):
    return api_request(client, "GET", f"/api/operations/{_key(operation_id, step)}")


def _processing(args, prior):
    mode = args.processing
    if mode is None and prior["found"]:
        # A retry keeps the mode its first attempt recorded.
        result = prior["result"]
        recorded = result.get("project", {}).get("processing", {})
        mode = result.get("requested_processing") or recorded.get("mode")
    return {"processing": {"mode": mode}} if mode is not None else {}


def _guideline_collections(client, edition_ids):
    collections = {}
    for eid in edition_ids:
        context = api_request(client, "GET", f"/api/editions/{_id(eid)}/policy-context?summary=true")[
            "effective"
        ]
        names = {item["policy_id"]: item["name"] for item in context["collections"]}
        for guide in context["guidelines"]:
            cid = guide["collection_id"]
            if cid not in collections:
                collections[cid] = {"policy_id": cid, "name": names[cid], "edition_ids": []}
            collections[cid]["edition_ids"].append(eid)
    return list(collections.values())


def _start(client, args):
    policy = _load_policy(args)
    route = f"/api/projects/{_id(args.project_id)}"
    context = api_request(client, "GET", route + "/start-context")
    prior = _receipt(client, args.operation_id, "process")
    job = None
    if prior["found"]:
        job = api_request(client, "GET", f"/api/jobs/{_id(prior['result']['job_id'])}")["job"]
        if job["project_id"] != args.project_id:
            raise AgentError("IDEMPOTENCY_CONFLICT", "This operation-id belongs to a different project.")
    elif job_id := context["active_job_id"]:
        raise AgentError(
            "PROJECT_PROCESSING",
            f"Pause the active job with `kanava agent control {job_id} pause`, "
            "then retry start to install the policy before processing.",
            job_id=job_id,
        )
    request = {
        "source_edition_id": context["source_edition_id"],
        "edition_ids": context["edition_ids"],
        "max_parallel_segments": _parallel(args, job),
        **_processing(args, prior),
    }
    result = api_request(
        client,
        "POST",
        route + "/start",
        operation_id=args.operation_id,
        json={"process": request, "policy": policy, "job_guard": context["job_guard"]},
    )
    guides = _guideline_collections(client, result["edition_ids"])
    return {
        **result,
        "operation_id": args.operation_id,
        "guideline_collection_count": len(guides),
        "additional_guidelines": [item for item in guides if item["policy_id"] != result["policy_id"]],
    }


def _passage(client, args):
    return api_request(client, "GET", f"/api/editions/{_id(args.edition_id)}/segments/{args.segment_id}")


def _save_draft(client, args):
    try:
        draft = DraftSave.model_validate_json(args.input.read_bytes().decode("utf-8"))
    except ValidationError as exc:
        raise AgentError(
            "SCHEMA_INVALID",
            "The input file must contain a native DraftSave JSON object.",
            diagnostics=[
                {"path": ".".join(map(str, error["loc"])), "message": error["msg"]} for error in exc.errors()
            ],
        ) from exc
    return api_request(
        client,
        "PUT",
        f"/api/editions/{_id(args.edition_id)}/segments/{args.segment_id}/draft",
        operation_id=draft.operation_id,
        json=draft.model_dump(mode="json"),
    )


def _commit(client, args):
    return api_request(
        client,
        "POST",
        f"/api/editions/{_id(args.edition_id)}/segments/{args.segment_id}/commit",
        operation_id=args.operation_id,
        json={
            "operation_id": args.operation_id,
            "expected_sequence": args.expected_sequence,
            "expected_parent_revision": args.expected_parent_revision,
            "reason": args.reason,
        },
    )


def _status(client, project_id, *, timeout=None):
    return api_request(
        client, "GET", f"/api/projects/{_id(project_id)}/translation-workflow", timeout=timeout
    )


def _wait(client, args):
    deadline = time.monotonic() + args.timeout
    result = {"project_id": args.project_id}
    binding = None
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            result = _status(client, args.project_id, timeout=min(30, remaining))
        except httpx.TimeoutException:
            # Only an HTTP wait clipped by the exhausted overall budget is a
            # workflow timeout. Earlier transport timeouts remain API failures.
            if remaining > 30 or time.monotonic() < deadline:
                raise
            break
        current = {key: result[key] for key in ("source_edition_id", "text_version_id")}
        if binding is None:
            binding = current
        elif current != binding:
            raise AgentError(
                "WORKFLOW_BINDING_CHANGED",
                "The selected source edition or text version changed during the wait.",
                expected=binding,
                actual=current,
            )
        if result["ready_for_review"] or result["state"] in {"blocked", "revision_required"}:
            return result
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(2, remaining))
    return {
        **result,
        "timed_out": True,
        "error": {
            "code": "WAIT_TIMEOUT",
            "message": "The project is not ready for review within the requested wait.",
        },
    }


def _export(client, args):
    request = PublicationRequest.model_validate_json(args.input.read_bytes())
    project_path = f"/api/projects/{_id(args.project_id)}"
    document = api_request(
        client,
        "POST",
        project_path + "/publication-documents",
        operation_id=_key(args.operation_id, "document"),
        json=request.model_dump(mode="json"),
    )
    task = api_request(
        client,
        "POST",
        project_path + "/publication-tasks",
        json={
            "operation_id": _key(args.operation_id, "render"),
            "render": {"document_id": document["document_id"], "formats": [args.format]},
        },
    )
    deadline = time.monotonic() + args.timeout
    while task["state"] in {"queued", "running"}:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"timed_out": True, "task_id": task["task_id"], "state": task["state"]}
        time.sleep(min(1, remaining))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            continue
        try:
            task = api_request(
                client, "GET", f"/api/publication-tasks/{_id(task['task_id'])}", timeout=min(30, remaining)
            )
        except httpx.TimeoutException:
            if time.monotonic() < deadline:
                raise
    if task["state"] != "completed":
        raise AgentError(
            "PUBLICATION_TASK_INCOMPLETE",
            "Publication rendering did not complete.",
            task_id=task["task_id"],
            state=task["state"],
            error=task.get("error"),
        )
    publication_id = task["publication_id"]
    response = api_request(
        client, "GET", f"/api/publications/{_id(publication_id)}/outputs/{args.format}", raw=True
    )
    expected = response.headers.get("ETag")
    content = response.content
    checksum = hashlib.sha256(content).hexdigest()
    if not content or expected != f'"{checksum}"':
        raise AgentError("HASH_MISMATCH", "The downloaded publication differs from its retained output.")
    _write_output(args.output, content)
    return {
        "publication_id": publication_id,
        "task_id": task["task_id"],
        "output": str(args.output),
        "sha256": checksum,
    }


def _write_output(path, content, *, expected=None):
    checksum = hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=path.parent) as temporary:
        for chunk in (content,) if isinstance(content, bytes) else content:
            temporary.write(chunk)
            checksum.update(chunk)
        digest = checksum.hexdigest()
        if expected is not None and digest != expected:
            raise AgentError("HASH_MISMATCH", "The downloaded artifact differs from the SHA-256 in its path.")
        temporary.flush()
        try:
            os.link(temporary.name, path)
        except FileExistsError:
            with path.open("rb") as existing:
                if hashlib.file_digest(existing, "sha256").hexdigest() != digest:
                    raise AgentError(
                        "OUTPUT_EXISTS", "Choose a different output path. The existing file differs."
                    ) from None
    return digest


def _execute(client, args):
    if args.command == agent_review.EVIDENCE_COMMAND:
        return agent_review.collect(client, args, api_request, AgentError, _key, _write_output)
    if args.command in agent_review.COMMANDS:
        return agent_review.execute(client, args, api_request, AgentError)
    if args.command in _WRITES:
        return _native_write(client, args, _WRITES[args.command])
    if args.command == "project-collaborator-list":
        return api_request(client, "GET", f"/api/projects/{_id(args.project_id)}/access")
    if args.command == "agent-credential-list":
        return api_request(client, "GET", "/auth/agents")
    if args.command == "processing-resume":
        return api_request(client, "POST", f"/api/projects/{_id(args.project_id)}/processing/resume")
    if args.command == "review-again":
        return api_request(
            client,
            "POST",
            f"/api/editions/{_id(args.edition_id)}/review-again",
            operation_id=args.operation_id,
        )
    if args.command == "api-get":
        if args.output is None:
            return api_request(client, "GET", args.path)
        match = re.fullmatch(r"/api/artifacts/([0-9a-f]{64})", unquote(args.path.partition("?")[0]))
        with client.stream("GET", args.path, headers=_AGENT_HEADER) as response:
            _response(client, args.path, response, raw=True)
            checksum = _write_output(args.output, response.iter_bytes(), expected=match[1] if match else None)
        return {"output": str(args.output), "sha256": checksum}
    if args.command == "concordance":
        path = "/api/concordance/query" + ("?format=compact" if args.compact else "")
        result = api_request(client, "POST", path, json=json.loads(args.input.read_text(encoding="utf-8")))
        return compact_concordance(result) if args.compact and "documents" not in result else result
    if args.command == "concordance-register-records":
        return api_request(
            client,
            "POST",
            f"/api/projects/{_id(args.project_id)}/concordance/records",
            json=json.loads(args.input.read_text(encoding="utf-8")),
        )
    if args.command == "review-key-set":
        if args.key_file.stat().st_mode & 0o077:
            raise AgentError("FILE_ERROR", "The key file must be owner-only.")
        return api_request(
            client,
            "PUT",
            "/api/settings/ai-review",
            json={"api_key": args.key_file.read_text(encoding="ascii").strip()},
        )
    if args.command == "schema":
        return api_request(client, "GET", "/api/schemas" + ("/" + _id(args.name) if args.name else ""))
    if args.command.startswith('completed-'):
        action = args.command.removeprefix('completed-')
        if action == 'export':
            result = api_request(client, 'GET', f'/api/completed-packages/{_id(args.package_id)}/export')
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=args.output.parent) as output:
                json.dump(result, output, ensure_ascii=False, sort_keys=True)
                output.flush()
                os.link(output.name, args.output)
            return {
                'output': str(args.output),
                'content': 'original input package; native edits require backup',
            }
        body = json.loads(args.input.read_text(encoding='utf-8'))
        if action == 'import':
            body = {'operation_id': args.operation_id, 'package': body}
        return api_request(client, 'POST', '/api/completed-packages/' + action, json=body, timeout=120)
    if args.command == "imported-status":
        return api_request(client, "GET", f"/api/editions/{_id(args.edition_id)}/imported-acceptance")
    if args.command == "imported-accept":
        body = {"operation_id": args.operation_id}
        for name in ("batch_size", "parallel"):
            if getattr(args, name) is not None:
                body[name] = getattr(args, name)
        return api_request(
            client, "POST", f"/api/editions/{_id(args.edition_id)}/imported-acceptance", json=body
        )
    if args.command in {"prepare", "translate"}:
        return _prepare(client, args)
    if args.command == "start":
        return _start(client, args)
    if args.command == "status":
        return _status(client, args.project_id)
    if args.command == "signoff-decisions":
        return api_request(
            client,
            "PUT",
            f"/api/projects/{_id(args.project_id)}/ready-decisions",
            json=json.loads(args.input.read_bytes()),
        )
    if args.command == "pipeline":
        path = f"/api/projects/{_id(args.project_id)}/pipeline"
        if args.set is None:
            return api_request(client, "GET", path)
        stage, value = args.set
        if (
            stage
            not in {
                "auto_translate",
                "auto_review",
                "auto_fix",
                "final_edit",
                "prepare_signoff",
                "word_matching",
            }
            or value not in {"on", "off"}
            or not args.operation_id
        ):
            raise AgentError(
                "ARGUMENT_ERROR", "Use --set STAGE on|off and --operation-id for a pipeline update."
            )
        return api_request(
            client,
            "PATCH",
            path,
            json={"operation_id": args.operation_id, "stage": stage, "enabled": value == "on"},
        )["pipeline"]
    if args.command == "usage":
        scope = f"projects/{_id(args.project_id)}" if args.project_id else "library"
        return api_request(client, "GET", f"/api/{scope}/token-usage?offset={args.offset}&limit={args.limit}")
    if args.command == "control":
        body = {"action": args.action}
        if args.expected_state is not None:
            body["expected_state"] = args.expected_state
        return api_request(client, "POST", f"/api/jobs/{_id(args.job_id)}/control", json=body)
    if args.command == "phonetics-generate":
        return api_request(
            client, "POST", f"/api/source-editions/{_id(args.source_id)}/phonetics/{args.segment_id}/generate"
        )
    if args.command == "export":
        return _export(client, args)
    if args.command == "publish-reader":
        try:
            credential = subprocess.run(
                ["gh", "auth", "token", "--hostname", "github.com"],
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            raise AgentError(
                "READER_GITHUB_ACCESS", "GitHub CLI authentication for the Reader repository is required."
            ) from None
        return api_request(
            client,
            "POST",
            f"/api/publications/{_id(args.publication_id)}/reader",
            operation_id=args.operation_id,
            timeout=120,
            json={"github_token": credential, "restricted": args.restricted},
        )
    if args.command == "passage":
        return _passage(client, args)
    if args.command == "carry-forward":
        query = urlencode(
            {
                key: value
                for key, value in (("after", args.after), ("limit", args.limit), ("outcome", args.outcome))
                if value is not None
            }
        )
        return api_request(client, "GET", f"/api/editions/{_id(args.edition_id)}/carry-forward?{query}")
    if args.command == "carry-forward-run":
        return api_request(
            client,
            "POST",
            f"/api/editions/{_id(args.edition_id)}/carry-forward",
            operation_id=args.operation_id,
            json={"operation_id": args.operation_id},
        )
    if args.command == "use-memory-suggestion":
        return api_request(
            client,
            "POST",
            f"/api/editions/{_id(args.edition_id)}/segments/{args.segment_id}/memory-suggestions",
            operation_id=args.operation_id,
            json={
                "operation_id": args.operation_id,
                "record_id": args.record_id,
                "client_id": "agent-cli",
                "expected_sequence": args.expected_sequence,
                "expected_parent_revision": args.expected_parent_revision,
            },
        )
    if args.command == "take-option":
        return api_request(
            client,
            "POST",
            f"/api/editions/{_id(args.edition_id)}/segments/{args.segment_id}/options",
            operation_id=args.operation_id,
            json={
                "operation_id": args.operation_id,
                "option_id": None if args.option_id == "accepted" else args.option_id,
                "client_id": "agent-cli",
                "expected_sequence": args.expected_sequence,
                "expected_parent_revision": args.expected_parent_revision,
            },
        )
    if args.command == "fix-passage":
        return api_request(
            client,
            "POST",
            f"/api/editions/{_id(args.edition_id)}/segments/{args.segment_id}/fix",
            json={
                "operation_id": args.operation_id,
                "review_event_id": args.review_event_id,
                "expected_revision": args.expected_revision,
                "expected_draft_sequence": args.expected_draft_sequence,
            },
        )
    if args.command == "review-passage":
        return api_request(
            client,
            "POST",
            f"/api/editions/{_id(args.edition_id)}/segments/{args.segment_id}/review",
            operation_id=args.operation_id,
        )
    if args.command == "alignments":
        return api_request(
            client,
            "GET",
            f"/api/editions/{_id(args.edition_id)}/segments/{args.segment_id}/alignment-proposals",
        )
    if args.command == "accept-proposals":
        return api_request(
            client,
            "POST",
            "/api/proposals/decide",
            operation_id=args.operation_id,
            json={
                "operation_id": args.operation_id,
                "proposal_ids": args.proposal_ids,
                "decision": "accept",
                "client_id": "agent-cli",
            },
        )
    if args.command == "accept-alignment":
        return api_request(
            client,
            "POST",
            f"/api/alignment-proposals/{_id(args.request_id)}/decide",
            operation_id=args.operation_id,
            json={"operation_id": args.operation_id, "decision": "accept", "client_id": "agent-cli"},
        )
    if args.command == "save-draft":
        return _save_draft(client, args)
    if args.command == "commit":
        return _commit(client, args)
    if args.command == "reopen-passage":
        return api_request(
            client,
            "POST",
            f"/api/editions/{_id(args.edition_id)}/segments/{args.segment_id}/ready",
            operation_id=args.operation_id,
            json={"revision": args.revision, "ready": False},
        )
    return _wait(client, args)


def main(argv=None):
    try:
        args = _parser().parse_args(argv)
        if args.command == "api-get":
            agent_connections.api_path(args.path)  # Validate before opening any credential.
        if args.command in agent_connections.COMMANDS:
            result = agent_connections.execute(args, api_request)
        else:
            connection = agent_connections.resolve(args)
            with httpx.Client(
                base_url=connection.base_url, timeout=30, headers=connection.headers(), follow_redirects=False
            ) as client:
                if connection.profile:
                    agent_connections.verify(client, connection, api_request)
                result = _execute(client, args)
        separators = (",", ":") if args.command == "concordance" and args.compact else None
        print(json.dumps(result, ensure_ascii=False, separators=separators))
        return int(
            isinstance(result, dict)
            and (
                result.get("state") in {"blocked", "revision_required"}
                or result.get("timed_out", False)
                or result.get("job_state") in {"blocked", "failed", "cancelled"}
            )
        )
    except (AgentError, agent_connections.ConnectionError) as exc:
        error = exc.payload
    except (OSError, UnicodeError):
        error = {
            "code": "FILE_ERROR",
            "message": "A local file operation failed. Check the selected file's existence and permissions.",
        }
    except (httpx.RequestError, httpx.InvalidURL):
        error = {
            "code": "API_UNAVAILABLE",
            "message": (
                "Kanava could not be reached at the selected origin. Check connection-status and the "
                "server's availability."
            ),
        }
    except (KeyError, TypeError, ValueError):
        error = {
            "code": "API_RESPONSE_INVALID",
            "message": "Kanava returned an invalid response or the supplied JSON has an invalid shape.",
        }
    except KeyboardInterrupt:
        error = {
            "code": "INTERRUPTED",
            "message": "Client interrupted; server processing continues independently.",
        }
    print(json.dumps({"error": error}, ensure_ascii=False))
    return 1
