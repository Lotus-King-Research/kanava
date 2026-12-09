"""Native annotations, editorial resources and project search."""

from __future__ import annotations

from ..completion_contracts import AnnotationReattach, BibliographySave, VariantDraft, WitnessSave
from ..contracts import AnnotationSave


def register_annotation_routes(app, services):
    @app.get("/api/projects/{project_id}/annotations")
    def annotations(project_id: str, edition_id: str | None = None, segment_id: int | None = None):
        return services.annotations.list(project_id, edition_id, segment_id)

    @app.put("/api/projects/{project_id}/annotations/{annotation_id}")
    def save_annotation(project_id: str, annotation_id: str, body: AnnotationSave):
        return services.annotations.save(project_id, annotation_id, body)


def register_editorial_routes(app, services):
    editorial = services.editorial

    @app.get('/api/projects/{project_id}/editorial/notes')
    def notes(
        project_id: str,
        kind: str | None = None,
        state: str | None = None,
        query: str = '',
        before: int = 0,
        limit: int = 40,
        segment_id: int | None = None,
    ):
        return editorial.notes(
            project_id, kind=kind, state=state, query=query, before=before, limit=limit, segment_id=segment_id
        )

    @app.get('/api/projects/{project_id}/editorial/resources/{kind}')
    def resources(project_id: str, kind: str, before: int = 0, limit: int = 40):
        return editorial.resources(project_id, kind, before, limit)

    @app.put('/api/projects/{project_id}/bibliography/{reference_id}')
    def save_reference(project_id: str, reference_id: str, body: BibliographySave):
        return editorial.save_reference(project_id, reference_id, body)

    @app.put('/api/projects/{project_id}/witnesses/{witness_id}')
    def save_witness(project_id: str, witness_id: str, body: WitnessSave):
        return editorial.save_witness(project_id, witness_id, body)

    @app.get('/api/projects/{project_id}/editorial/{entity_id}/history')
    def history(project_id: str, entity_id: str, before: int = 0, limit: int = 30):
        return editorial.history(project_id, entity_id, before, limit)

    @app.post('/api/projects/{project_id}/annotations/{annotation_id}/reattach')
    def reattach(project_id: str, annotation_id: str, body: AnnotationReattach):
        return editorial.reattach(project_id, annotation_id, body)

    @app.post('/api/projects/{project_id}/annotations/{annotation_id}/variant-draft')
    def variant_draft(project_id: str, annotation_id: str, body: VariantDraft):
        return editorial.variant_draft(project_id, annotation_id, body)

    @app.get('/api/projects/{project_id}/search')
    def project_search(
        project_id: str,
        query: str,
        scope: str = 'all',
        after_key: str = '',
        after_start: int = 0,
        generation: int | None = None,
        limit: int = 30,
        text_version_id: str | None = None,
        translation_edition_id: str | None = None,
    ):
        return services.project_search.search(
            project_id,
            query,
            scope=scope,
            after_key=after_key,
            after_start=after_start,
            generation=generation,
            limit=limit,
            text_version_id=text_version_id,
            translation_edition_id=translation_edition_id,
        )

    @app.get('/api/projects/{project_id}/editorial/notes/{annotation_id}')
    def get_note(project_id: str, annotation_id: str):
        return editorial.note(project_id, annotation_id)
