"""Native publication documents, outputs and tasks."""

from __future__ import annotations

from fastapi import Header
from fastapi.responses import Response

from ..completion_contracts import PublicationTaskControl, PublicationTaskCreate
from ..contracts import PublicationDocument, PublicationRender, PublicationRequest, ReaderPublicationRequest
from ..storage import SHARED_PROJECT


def register_publication_routes(app, services):
    r = services.workspace.repo

    @app.post('/api/projects/{project_id}/publication-documents')
    def capture_publication(project_id: str, body: PublicationRequest, x_operation_id: str = Header()):
        return services.publications.capture(project_id, body, x_operation_id)

    @app.get('/api/publication-documents/{document_id}')
    def publication_document(document_id: str):
        with r.connection() as db:
            return r.load(db, document_id, PublicationDocument, 'publication_document')

    @app.post('/api/projects/{project_id}/publications')
    def render_publication(project_id: str, body: PublicationRender, x_operation_id: str = Header()):
        return services.publications.render(project_id, body, x_operation_id)

    @app.get('/api/projects/{project_id}/publications')
    def list_publications(project_id: str):
        return services.publications.list(project_id)

    @app.get('/api/projects/{project_id}/publication-history')
    def publication_history(project_id: str):
        return services.publications.history(project_id)

    @app.delete('/api/publications/{publication_id}')
    def delete_publication(publication_id: str, x_operation_id: str = Header()):
        return services.publications.delete(publication_id, x_operation_id)

    @app.post('/api/publications/{publication_id}/reader')
    def publish_to_reader(
        publication_id: str, body: ReaderPublicationRequest, x_operation_id: str = Header()
    ):
        return services.publications.publish_to_reader(publication_id, body, x_operation_id)

    @app.get('/api/publications/{publication_id}/preview')
    def publication_preview(publication_id: str):
        content_ref, content = services.publications.saved_preview(publication_id)
        return Response(
            content,
            media_type='text/html',
            headers={
                'Content-Security-Policy': (
                    "default-src 'none'; style-src 'unsafe-inline'; font-src data:; img-src data:; frame-"
                    "ancestors 'self'; base-uri 'none'; form-action 'none'; sandbox allow-same-origin"
                ),
                'ETag': '"' + content_ref + '"',
            },
        )

    @app.get('/api/publications/{publication_id}/outputs/{format_}')
    def publication_output(publication_id: str, format_: str):
        output, content = services.publications.output(publication_id, format_)
        extension = {'html': 'html', 'text': 'txt', 'markdown': 'md', 'docx': 'docx', 'pdf': 'pdf'}[
            output.format
        ]
        return Response(
            content,
            media_type=output.media_type,
            headers={
                'Content-Disposition': f'attachment; filename="kanava-{output.content_ref[:16]}.{extension}"',
                'ETag': '"' + output.content_ref + '"',
            },
        )


def register_publication_task_routes(app, services):
    @app.post('/api/projects/{project_id}/publication-preview')
    def preview_publication(
        project_id: str,
        body: PublicationRequest,
        start: int = 0,
        limit: int = 30,
        workbench_fonts: bool = False,
    ):
        # A shared project can retain different fonts from the viewing account's library.
        return services.publications.preview(
            project_id, body, start, limit, workbench_fonts=workbench_fonts and not SHARED_PROJECT.get()
        )

    @app.post('/api/projects/{project_id}/publication-problems')
    def publication_problems(project_id: str, body: PublicationRequest):
        return services.publications.problems(project_id, body)

    @app.post('/api/projects/{project_id}/publication-tasks')
    def enqueue_publication(project_id: str, body: PublicationTaskCreate):
        return services.publication_tasks.enqueue(project_id, body)

    @app.get('/api/projects/{project_id}/publication-tasks')
    def publication_tasks(project_id: str, before: int = 0, limit: int = 30):
        return services.publication_tasks.list(project_id, before, limit)

    @app.get('/api/publication-tasks/{task_id}')
    def publication_task(task_id: str):
        return services.publication_tasks.get(task_id)

    @app.post('/api/publication-tasks/{task_id}/control')
    def control_publication(task_id: str, body: PublicationTaskControl):
        return services.publication_tasks.control(task_id, body)
