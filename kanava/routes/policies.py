"""Native policies, imports, drafts, glossary tables and presets."""

from __future__ import annotations

import json

from fastapi import Header
from fastapi.responses import Response

from ..completion_contracts import (
    GuidelinePresetImport,
    GuidelinePresetSave,
    PolicyCheckpointRecover,
    PresetDraftUse,
)
from ..contracts import (
    PolicyDraftAction,
    PolicyDraftMerge,
    PolicyDraftRecover,
    PolicyDraftSave,
    PolicyImportAccept,
    PolicyImportInput,
    PolicyImportMapping,
    PolicyInput,
    PolicyRestore,
    SharedPolicySelection,
)
from ..glossary_tables import TableSave, read, save


def register_policy_routes(app, services):
    @app.post("/api/policy-imports/sources")
    def inspect_policy_import(body: PolicyImportInput, x_operation_id: str = Header()):
        return services.policy_imports.inspect(body, x_operation_id)

    @app.post("/api/policy-imports/previews")
    def preview_policy_import(body: PolicyImportMapping, x_operation_id: str = Header()):
        return services.policy_imports.preview(body, x_operation_id)

    @app.get("/api/policy-imports/previews/{preview_id}/rows")
    def policy_import_rows(preview_id: str, after: int = 0, limit: int = 50):
        return services.policy_imports.rows(preview_id, after, limit)

    @app.get("/api/policy-imports/previews/{preview_id}/report")
    def policy_import_report(preview_id: str):
        document = services.policy_imports.report(preview_id)
        return Response(
            json.dumps(document, ensure_ascii=False, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="kanava-import-report.json"'},
        )

    @app.post("/api/policy-imports/previews/{preview_id}/accept")
    def accept_policy_import(preview_id: str, body: PolicyImportAccept, x_operation_id: str = Header()):
        return services.policy_imports.accept(preview_id, body.acknowledge_findings, x_operation_id)

    @app.get("/api/editions/{edition_id}/policy-drafts")
    def policy_draft_list(edition_id: str, before: int = 0, limit: int = 30):
        return services.policy_drafts.list(edition_id, before, limit)

    @app.get("/api/policy-drafts/{draft_id}")
    def policy_draft(draft_id: str):
        return services.policy_drafts.get(draft_id)

    @app.put("/api/policy-drafts/{draft_id}")
    def save_policy_draft(draft_id: str, body: PolicyDraftSave, x_operation_id: str = Header()):
        return services.policy_drafts.save(draft_id, body, x_operation_id)

    @app.post("/api/policy-drafts/{draft_id}/apply")
    def apply_policy_draft(draft_id: str, body: PolicyDraftAction, x_operation_id: str = Header()):
        return services.policy_drafts.action(draft_id, body, x_operation_id, 'apply')

    @app.post("/api/policy-drafts/{draft_id}/discard")
    def discard_policy_draft(draft_id: str, body: PolicyDraftAction, x_operation_id: str = Header()):
        return services.policy_drafts.action(draft_id, body, x_operation_id, 'discard')

    @app.post("/api/policy-drafts/{draft_id}/copy")
    def copy_policy_draft(draft_id: str, body: PolicyDraftRecover, x_operation_id: str = Header()):
        return services.policy_drafts.action(draft_id, body, x_operation_id, 'copy')

    @app.post("/api/policy-drafts/{draft_id}/compare")
    def compare_policy_draft(draft_id: str, body: PolicyDraftAction, x_operation_id: str = Header()):
        return services.policy_drafts.compare(draft_id, body, x_operation_id)

    @app.post("/api/policy-drafts/{draft_id}/merge")
    def merge_policy_draft(draft_id: str, body: PolicyDraftMerge, x_operation_id: str = Header()):
        return services.policy_drafts.merge(draft_id, body, x_operation_id)

    @app.get("/api/policies")
    def policies(summary: bool = False):
        return services.policies.list(summary)

    @app.put("/api/policies/{policy_id}")
    def save_policy(policy_id: str, body: PolicyInput, x_operation_id: str = Header()):
        return services.policies.save(policy_id, body, x_operation_id)

    @app.get("/api/policies/{policy_id}/history")
    def policy_history(policy_id: str, before: int = 0, limit: int = 50):
        return services.policies.history(policy_id, before, limit)

    @app.get("/api/policies/{policy_id}/revisions/{revision}")
    def policy_revision(policy_id: str, revision: int):
        return services.policies.revision(policy_id, revision)

    @app.post("/api/policies/{policy_id}/restore")
    def restore_policy(policy_id: str, body: PolicyRestore, x_operation_id: str = Header()):
        return services.policies.restore(policy_id, body.revision, body.expected_revision, x_operation_id)

    @app.get("/api/policies/{policy_id}/usage")
    def policy_usage(policy_id: str):
        return services.policies.usage(policy_id)

    @app.put("/api/projects/{project_id}/shared-policies")
    def select_shared_policies(project_id: str, body: SharedPolicySelection, x_operation_id: str = Header()):
        return services.policies.select_shared(
            project_id, body.collection_ids, body.expected_version, x_operation_id
        )

    @app.get("/api/editions/{edition_id}/policy-context")
    def policy_context(edition_id: str, summary: bool = False):
        return services.policies.context(edition_id, summary)

    @app.get("/api/policies/{policy_id}/impact")
    def impact(policy_id: str):
        return services.policies.impact(policy_id)


def register_glossary_table_routes(app, services):
    @app.get("/api/policies/{policy_id}/table")
    def glossary_table(policy_id: str):
        return read(services, policy_id)

    @app.patch("/api/policies/{policy_id}/table")
    def save_glossary_table(policy_id: str, body: TableSave):
        return save(services, policy_id, body)


def register_policy_recovery_routes(app, services):
    @app.get('/api/guideline-presets')
    def guideline_presets(before: int = 0, limit: int = 30):
        return services.policy_extras.presets(before, limit)

    @app.put('/api/guideline-presets/{preset_id}')
    def save_guideline_preset(preset_id: str, body: GuidelinePresetSave):
        return services.policy_extras.save_preset(preset_id, body)

    @app.post('/api/policy-drafts/{draft_id}/preset-use')
    def use_guideline_preset(draft_id: str, body: PresetDraftUse):
        return services.policy_extras.preset_use(draft_id, body)

    @app.get('/api/editions/{edition_id}/policy-recovery-history')
    def policy_recovery_history(edition_id: str, before: int = 0, limit: int = 30):
        return services.policy_extras.history_list(edition_id, before, limit)

    @app.get('/api/policy-drafts/{draft_id}/checkpoints')
    def policy_checkpoints(draft_id: str, before: int = 0, limit: int = 30):
        return services.policy_extras.checkpoints(draft_id, before, limit)

    @app.get('/api/policy-drafts/{draft_id}/checkpoints/{record_id}')
    def policy_checkpoint(draft_id: str, record_id: str):
        return services.policy_extras.checkpoint(draft_id, record_id)

    @app.post('/api/policy-drafts/{draft_id}/recover-checkpoint')
    def recover_policy_checkpoint(draft_id: str, body: PolicyCheckpointRecover):
        return services.policy_extras.recover(draft_id, body)

    @app.post('/api/guideline-presets/import')
    def import_guideline_preset(body: GuidelinePresetImport):
        return services.policy_extras.import_preset(body)


def register_policy_impact_route(app, services):
    @app.get('/api/policies/{policy_id}/impact-page')
    def policy_impact_page(
        policy_id: str,
        expected_revision: int,
        after_edition: str = '',
        after_segment: int = 0,
        limit: int = 40,
    ):
        return services.policy_extras.impact_page(
            policy_id, expected_revision, after_edition, after_segment, limit
        )
