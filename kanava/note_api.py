"""Shared note-thread routes; no parallel store for pair annotations."""

from .note_contracts import ThreadPost, ThreadRetry, ThreadUpdate
from .people import name_notes


def register_note_routes(app, services):
    notes = services.note_threads

    @app.get('/api/projects/{project_id}/threads')
    def threads(
        project_id: str,
        edition_id: str,
        scope: str = 'all',
        segment_id: int | None = None,
        state: str = 'all',
        query: str = '',
        before: int = 0,
        limit: int = 20,
        source_start: int | None = None,
        source_end: int | None = None,
        type: str = 'all',
    ):
        page = notes.list(
            project_id,
            edition_id,
            scope=scope,
            segment_id=segment_id,
            state=state,
            query=query,
            before=before,
            limit=limit,
            note_type=type,
            source_start=source_start,
            source_end=source_end,
        )
        name_notes(services, project_id, page['entries'])
        return page

    @app.post('/api/projects/{project_id}/threads')
    def post(project_id: str, body: ThreadPost):
        return notes.post(project_id, body)

    @app.patch('/api/projects/{project_id}/threads/{note_id}')
    def update(project_id: str, note_id: str, body: ThreadUpdate):
        return notes.update(project_id, note_id, body)

    @app.get('/api/projects/{project_id}/threads/{note_id}/comments')
    def comments(project_id: str, note_id: str, after: int = 0, limit: int = 30):
        page = notes.comments(project_id, note_id, after, limit)
        name_notes(services, project_id, [page['thread'], *page['entries']])
        return page

    @app.post('/api/projects/{project_id}/threads/{note_id}/retry')
    def retry(project_id: str, note_id: str, body: ThreadRetry):
        return notes.retry(project_id, note_id, body)

    @app.get('/api/editions/{edition_id}/note-counts')
    def counts(edition_id: str):
        return notes.counts(edition_id)
