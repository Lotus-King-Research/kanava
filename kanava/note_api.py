"""Shared note-thread routes; no parallel store for pair annotations."""

import asyncio

from fastapi import Header, Request, Response

from .errors import fail
from .note_contracts import ThreadPost, ThreadRetry, ThreadUpdate
from .people import name_notes
from .voice_notes import MAX_VOICE_BYTES, byte_range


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

    @app.post('/api/projects/{project_id}/voice')
    async def upload_voice(project_id: str, request: Request):
        """A recording for a voice note, as the raw audio bytes; post the note with the reference returned."""
        chunks, count = [], 0
        async for chunk in request.stream():
            count += len(chunk)
            if count > MAX_VOICE_BYTES:
                fail('VOICE_TOO_LARGE', 'A voice note can be at most 16 MB. Record a shorter one.')
            chunks.append(chunk)
        return await asyncio.to_thread(notes.upload_voice, project_id, b''.join(chunks))

    @app.get('/api/projects/{project_id}/threads/{note_id}/voice')
    def voice(project_id: str, note_id: str, range: str | None = Header(None)):
        data, media = notes.recording(project_id, note_id)
        headers = {
            'Accept-Ranges': 'bytes',
            'Cache-Control': 'private, no-store',
            'Content-Security-Policy': "default-src 'none'; sandbox",
        }
        part = byte_range(range, len(data))
        if part is None:
            return Response(data, media_type=media, headers=headers)
        first, last = part
        headers['Content-Range'] = f'bytes {first}-{last}/{len(data)}'
        return Response(data[first : last + 1], status_code=206, media_type=media, headers=headers)

    @app.post('/api/projects/{project_id}/threads/{note_id}/retry')
    def retry(project_id: str, note_id: str, body: ThreadRetry):
        return notes.retry(project_id, note_id, body)

    @app.get('/api/editions/{edition_id}/note-counts')
    def counts(edition_id: str):
        return notes.counts(edition_id)
