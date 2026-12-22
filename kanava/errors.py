from __future__ import annotations

from .contracts import Diagnostic

# Most errors report invalid input. Keep the other statuses available when a worker
# reconstructs an error from its saved code and message.
_HTTP_STATUS = {
    "ACCOUNT_DISABLED": 403,
    "ACCOUNT_EXISTS": 409,
    "ACCOUNT_MISSING": 404,
    "AGENT_CREDENTIAL_MISSING": 404,
    "AGENT_LIBRARY_FIXED": 403,
    "ALREADY_RUNNING": 409,
    "ANNOTATION_ANCHOR_UNRESOLVED": 409,
    "ANNOTATION_TYPE_CONFLICT": 409,
    "ARTIFACT_MISSING": 404,
    "ARTIFACT_SHARED": 500,
    "BACKUP_DIRECTORY_FORBIDDEN": 403,
    "BACKUP_NOT_FOUND": 404,
    "BACKUP_RUNNING": 409,
    "BILLING_REQUIRED": 402,
    "BOUNDARY_FROZEN": 409,
    "CARRY_UNAVAILABLE": 409,
    "COMPLETED_DUPLICATE_CHANGED": 409,
    "COMPLETED_POLICY_CHANGED": 409,
    "CONCORDANCE_INDEX": 409,
    "CONCORDANCE_INDEX_CORRUPT": 500,
    "CONCORDANCE_RUNNING": 409,
    "CONCORDANCE_SOURCE_TOO_LARGE": 413,
    "CONCORDANCE_STALE": 409,
    "CONCORDANCE_UNAVAILABLE": 404,
    "CONTEXT_TOO_LARGE": 409,
    "DICTIONARY_ACCESS_CHANGED": 409,
    "DICTIONARY_FORBIDDEN": 403,
    "DICTIONARY_SCOPE_REQUIRED": 403,
    "DRAFT_CONFLICT": 409,
    "EDITION_ARCHIVED": 409,
    "EXECUTION_FORBIDDEN": 403,
    "FINAL_EDIT_SUPERSEDED": 409,
    "FIX_FORMATTING": 409,
    "FIX_SUPERSEDED": 409,
    "FORMATTING_CONFLICT": 409,
    "HUMAN_EDITOR_REQUIRED": 403,
    "HUMAN_REVIEW_REQUIRED": 403,
    "IDEMPOTENCY_CONFLICT": 409,
    "IMPORTED_CHANGED": 409,
    "IMPORTED_ENGLISH": 409,
    "IMPORT_RETRIEVAL_FAILED": 502,
    "INTEGRITY_CHECK_FAILED": 500,
    "ISSUE_RESOLUTION_REVIEW_REQUIRED": 409,
    "ISSUE_RESOLUTION_SUPERSEDED": 409,
    "KANAVA_AUTHENTICATION_REQUIRED": 401,
    "LIBRARY_IN_USE": 409,
    "LIBRARY_MISSING": 404,
    "LIBRARY_SCHEMA_UNSUPPORTED": 409,
    "LOGIN_FAILED": 401,
    "LOGIN_RATE_LIMIT": 429,
    "LOGIN_REQUEST_INVALID": 400,
    "MANIFEST_MISSING": 409,
    "MEMORY_SUGGESTION_MISSING": 404,
    "MODEL_UNAVAILABLE": 409,
    "NETWORK_UNAVAILABLE": 503,
    "NOT_FOUND": 404,
    "NOT_IMPORTED": 409,
    "NO_ACTIVE_EDITIONS": 409,
    "OPTION_UNAVAILABLE": 409,
    "PASSAGE_NOT_FOUND": 404,
    "POINT_SUPERSEDED": 409,
    "POLICY_SELECTION_CHANGED": 409,
    "PROJECT_ARCHIVED": 409,
    "PROJECT_EDITOR_CONFLICT": 409,
    "PROJECT_EDITOR_INVALID": 404,
    "PROJECT_NOT_ACTIVE": 409,
    "PROJECT_NOT_READY": 409,
    "PROJECT_OWNER_REQUIRED": 403,
    "PROJECT_PROCESSING": 409,
    "PROPOSAL_AMBIGUOUS": 409,
    "PROPOSAL_STALE": 409,
    "PROVENANCE_FORBIDDEN": 403,
    "PUBLICATION_CANCELLED": 409,
    "PUBLICATION_NOT_READY": 409,
    "READER_ASSET_MISSING": 409,
    "READER_BRANCH_CONFLICT": 409,
    "READER_CATALOGUE_CONFLICT": 409,
    "READER_CATALOGUE_INVALID": 502,
    "READER_GITHUB_ACCESS": 403,
    "READER_GITHUB_FAILED": 502,
    "READER_LANGUAGE_UNSUPPORTED": 409,
    "READER_TEXT_TOO_LARGE": 409,
    "READING_NOT_FOUND": 404,
    "READING_NOT_YOURS": 403,
    "REBUILD_BUSY": 409,
    "REBUILD_CONFLICT": 409,
    "REBUILD_STALE": 409,
    "REBUILD_SWAP": 500,
    "RECOVERY_TOO_LARGE": 413,
    "RESOURCE_CACHE_CORRUPT": 409,
    "RESOURCE_MISSING": 409,
    "RESTORE_DESTINATION": 409,
    "RESTORE_DESTINATION_FORBIDDEN": 403,
    "REVIEW_ACKNOWLEDGEMENT_REQUIRED": 409,
    "REVIEW_ADJUDICATION_REQUIRED": 409,
    "REVIEW_AUTHORITY": 403,
    "REVIEW_CONTEXT_INCOMPLETE": 409,
    "REVIEW_CORRECTION": 409,
    "REVIEW_CORRECTION_REQUIRED": 409,
    "REVIEW_EDIT_RANGE": 409,
    "REVIEW_IDENTITY": 409,
    "REVIEW_IDENTITY_FORBIDDEN": 403,
    "REVIEW_INVENTORY_CHANGED": 409,
    "REVIEW_READING_RETAINED": 409,
    "REVIEW_SOURCE_FIRST": 409,
    "REVIEW_STALE": 409,
    "REVISION_CONFLICT": 409,
    "SEARCH_STALE": 409,
    "SELECTION_STALE": 409,
    "SIGNOFF_DISABLED": 409,
    "SIGNOFF_SUPERSEDED": 409,
    "SOURCE_PAUSED": 409,
    "SOURCE_POLICY_REQUIRED": 409,
    "SOURCE_PREPARATION": 409,
    "SOURCE_REVIEW_FORBIDDEN": 403,
    "TABLE_CONFLICT": 409,
    "TARGET_STALE": 409,
    "TASK_STATE_INVALID": 409,
    "TOKEN_SNAPSHOT_CONFLICT": 409,
    "VARIANT_NOT_FOUND": 404,
    "WITNESS_CONFLICT": 409,
    "WITNESS_RATE_LIMIT": 429,
    "WITNESS_RETRIEVAL": 502,
    "WITNESS_VERIFICATION_FORBIDDEN": 403,
}


class KanavaError(Exception):
    def __init__(
        self, code: str, message: str, status: int | None = None, diagnostics: list[Diagnostic] | None = None
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = _HTTP_STATUS.get(code, 422) if status is None else status
        self.diagnostics = diagnostics or []

    def payload(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "diagnostics": [d.model_dump() for d in self.diagnostics],
        }


def fail(code: str, message: str, status: int | None = None) -> None:
    raise KanavaError(code, message, status)


def checked(diagnostics: list[Diagnostic]) -> list[Diagnostic]:
    diagnostics.sort(key=lambda d: (d.path, d.code, d.message))
    if any(d.severity == "error" for d in diagnostics):
        raise KanavaError(
            "VALIDATION_FAILED", "The candidate failed structural validation.", diagnostics=diagnostics
        )
    return diagnostics
