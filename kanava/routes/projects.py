"""Native project configuration, readiness and edition management."""

from __future__ import annotations

from fastapi import Header, Request
from fastapi.responses import Response

from ..completion_contracts import (
    EditionDuplicate,
    EditionUpdate,
    LanguageCreate,
    ProjectManage,
    WorkspaceSave,
)
from ..contracts import (
    Project,
    ProjectCreate,
    ProjectPipelineUpdate,
    ProjectPriorityUpdate,
    ProjectReadyInput,
    ProjectSignoffDecisions,
    ProjectUpdate,
    SourceEdition,
)
from ..errors import fail
from ..project_policy import ProjectPolicyImport, ProjectPolicyStart
from ..project_ready import approve, check
from ..projects import listed
from ..storage import SHARED_PROJECT, now


def register_project_routes(app, services, workflow_status):
    r = services.workspace.repo

    @app.get("/api/projects")
    def projects():
        with r.connection() as db:
            return r.entities(db, "project")

    @app.post("/api/projects")
    def create_project(body: ProjectCreate, x_operation_id: str = Header()):
        return services.projects.create(body, x_operation_id)

    @app.post("/api/projects/policy-setup")
    def create_project_with_policy(body: ProjectPolicyImport, x_operation_id: str = Header()):
        return services.project_policy.create(body, x_operation_id)

    @app.get("/api/projects/{project_id}/start-context")
    def project_start_context(project_id: str):
        return services.project_policy.context(project_id)

    @app.post("/api/projects/{project_id}/start")
    def start_project_with_policy(project_id: str, body: ProjectPolicyStart, x_operation_id: str = Header()):
        return services.project_policy.start(project_id, body, x_operation_id)

    @app.get("/api/projects/{project_id}")
    def project(project_id: str, request: Request):
        with r.connection() as db:
            p, version = r.entity(db, project_id, Project, "project")
            priority_project, priority_version = services.projects.processing_priority(db)
            editions = listed(r.entities(db, "translation_edition", project_id))
            golden_versions = [
                row[0]
                for row in db.execute(
                    """
                SELECT json_extract(data, '$.result.text_version_id') FROM entities
                WHERE kind='golden_preparation' AND json_extract(data, '$.project_id')=?
                  AND json_extract(data, '$.result.text_version_id') IS NOT NULL
            """,
                    (project_id,),
                )
            ]
            change = services.passage_changes.undoable(db, p.selected_source_edition_id)
            return {
                "project": {**p.model_dump(), "entity_version": version},
                "pipeline": services.projects.pipeline_settings(db, p),
                "processing_priority": {
                    "enabled": priority_project == project_id,
                    "version": priority_version,
                },
                "source_editions": r.entities(db, "source_edition", project_id),
                "language_versions": r.entities(db, "language_version", project_id),
                "editions": editions,
                # The last split or merge of passages that Undo takes back in the source in use.
                **({"passage_change": change} if change else {}),
                **({"golden_versions": golden_versions} if golden_versions else {}),
                **({"shared_by": owner} if (owner := request.scope.get("kanava.shared_owner")) else {}),
            }

    @app.get("/api/projects/{project_id}/translation-workflow")
    def translation_workflow(project_id: str):
        return Response(workflow_status.read(project_id), media_type="application/json")

    @app.get("/api/projects/{project_id}/ready")
    def project_readiness(project_id: str):
        return check(services, project_id)

    @app.post("/api/projects/{project_id}/ready")
    def approve_project(project_id: str, body: ProjectReadyInput, x_operation_id: str = Header()):
        return approve(services, project_id, body, x_operation_id)

    @app.put("/api/projects/{project_id}/ready-decisions")
    def record_signoff_decisions(project_id: str, body: ProjectSignoffDecisions):
        return services.pipeline.signoff.record(project_id, body)

    @app.get("/api/projects/{project_id}/pipeline")
    def project_pipeline(project_id: str):
        with r.connection() as db:
            project, _ = r.entity(db, project_id, Project, "project")
            return services.projects.pipeline_settings(db, project)

    @app.patch("/api/projects/{project_id}/pipeline")
    def update_project_pipeline(project_id: str, body: ProjectPipelineUpdate):
        return services.management.update_pipeline(project_id, body)

    @app.put("/api/projects/{project_id}/processing-priority")
    def set_project_priority(project_id: str, body: ProjectPriorityUpdate, x_operation_id: str = Header()):
        return services.management.set_processing_priority(project_id, body, x_operation_id)

    @app.patch("/api/projects/{project_id}")
    def update_project(project_id: str, body: ProjectUpdate):
        with r.transaction() as db:
            p, _ = r.entity(db, project_id, Project, "project")
            if SHARED_PROJECT.get() and body.archived != p.archived:
                fail("PROJECT_OWNER_REQUIRED", "Only the owner can archive or restore the project.", 403)
            source, _ = r.entity(db, body.selected_source_edition_id, SourceEdition, "source_edition")
            if source.project_id != project_id:
                fail("TARGET_MISMATCH", "The selected source edition belongs to a different project.")
            p = p.model_copy(update={**body.model_dump(exclude={"expected_version"}), "updated_at": now()})
            version = r.put_entity(db, project_id, "project", p, body.expected_version, project_id)
            return {**p.model_dump(), "entity_version": version}


def register_management_routes(app, services):
    management = services.management

    @app.patch('/api/projects/{project_id}/management')
    def manage_project(project_id: str, body: ProjectManage):
        return management.update_project(project_id, body)

    @app.get('/api/editions/{edition_id}/summary')
    def edition_summary(edition_id: str):
        return management.edition_summary(edition_id)

    @app.patch('/api/editions/{edition_id}')
    def manage_edition(edition_id: str, body: EditionUpdate):
        return management.update_edition(edition_id, body)

    @app.post('/api/editions/{edition_id}/duplicate')
    def duplicate_edition(edition_id: str, body: EditionDuplicate):
        return management.duplicate(edition_id, body)

    @app.post('/api/projects/{project_id}/languages')
    def add_language(project_id: str, body: LanguageCreate):
        return management.language(project_id, body)

    @app.get('/api/projects/{project_id}/workspace')
    def workspace(project_id: str):
        return management.preferences(project_id)

    @app.put('/api/projects/{project_id}/workspace')
    def save_workspace(project_id: str, body: WorkspaceSave):
        return management.preferences(project_id, body)

    @app.get('/api/projects/{project_id}/sources/{version_id}/comparison')
    def compare_source(project_id: str, version_id: str, after: int = 0, limit: int = 40):
        return management.source_comparison(project_id, version_id, after, limit)
