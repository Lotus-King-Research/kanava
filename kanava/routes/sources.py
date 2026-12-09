"""Native source editions, drafts and passages."""

from __future__ import annotations

from ..contracts import (
    ReadingPositionSave,
    ReadingWindow,
    SourceDerive,
    SourceDraftAction,
    SourceDraftOpen,
    SourceDraftSave,
    SourceEditionRename,
)


def register_source_routes(app, services):
    w, r = services.workspace, services.workspace.repo

    @app.get("/api/sources/{version_id}")
    def source(version_id: str):
        with r.connection() as db:
            version = w.version(db, version_id)
            row = db.execute(
                "SELECT artifact_ref,segment_count FROM manifests WHERE text_version_id=?", (version_id,)
            ).fetchone()
            return {
                "version": version.model_dump(),
                "manifest_ref": row[0] if row else None,
                "segment_count": row[1] if row else 0,
            }

    @app.post("/api/source-editions/{source_id}/derive")
    def derive(source_id: str, body: SourceDerive):
        return services.projects.derive_source(
            source_id,
            body.text,
            body.name,
            body.reason,
            body.expected_version,
            body.operation_id,
            body.proposals,
        )

    @app.post('/api/source-editions/{source_id}/drafts/open')
    def open_source_draft(source_id: str, body: SourceDraftOpen):
        return services.source_editing.open(source_id, body)

    @app.get('/api/projects/{project_id}/source-drafts')
    def source_drafts(project_id: str):
        return services.source_editing.list(project_id)

    @app.get('/api/source-drafts/{draft_id}')
    def source_draft(draft_id: str):
        return services.source_editing.get(draft_id)

    @app.put('/api/source-drafts/{draft_id}')
    def save_source_draft(draft_id: str, body: SourceDraftSave):
        return services.source_editing.save(draft_id, body)

    @app.get('/api/source-drafts/{draft_id}/index')
    def source_draft_index(draft_id: str):
        return services.source_editing.index(draft_id)

    @app.post('/api/source-drafts/{draft_id}/window')
    def source_draft_window(draft_id: str, body: ReadingWindow):
        return services.source_editing.window(draft_id, body)

    @app.get('/api/source-drafts/{draft_id}/position')
    def source_draft_position(draft_id: str):
        return services.source_editing.position(draft_id)

    @app.put('/api/source-drafts/{draft_id}/position')
    def save_source_draft_position(draft_id: str, body: ReadingPositionSave):
        return services.source_editing.position(draft_id, body)

    @app.get('/api/source-drafts/{draft_id}/preview')
    def preview_source_draft(draft_id: str, after: int = 0, limit: int = 60):
        return services.source_editing.preview(draft_id, after, limit)

    @app.post('/api/source-drafts/{draft_id}/finish')
    def finish_source_draft(draft_id: str, body: SourceDraftAction):
        return services.source_editing.finish(draft_id, body)

    @app.post('/api/source-drafts/{draft_id}/abandon')
    def abandon_source_draft(draft_id: str, body: SourceDraftAction):
        return services.source_editing.abandon(draft_id, body)

    @app.patch('/api/source-editions/{source_id}')
    def rename_source_edition(source_id: str, body: SourceEditionRename):
        return services.source_editing.rename(source_id, body)

    @app.get('/api/sources/{version_id}/lineage')
    def source_lineage(version_id: str, after: int | None = None, limit: int = 60):
        return services.source_editing.lineage(version_id, after, limit)


def register_source_passage_route(app, services):
    @app.get('/api/sources/{version_id}/segments/{segment_id}')
    def source_passage(version_id: str, segment_id: int):
        with services.workspace.repo.connection() as db:
            return services.workspace.segment(db, version_id, segment_id)
