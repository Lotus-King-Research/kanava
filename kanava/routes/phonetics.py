"""Native phonetic rows, editing and exceptions."""

from __future__ import annotations

import json

from ..completion_contracts import (
    PhoneticCandidateAccept,
    PhoneticDraftCommit,
    PhoneticDraftRecover,
    PhoneticDraftSave,
    PhoneticExceptionsSave,
)
from ..contracts import Identity, PhoneticEdit, SourceEdition


def register_phonetic_routes(app, services):
    r = services.workspace.repo

    @app.get("/api/source-editions/{source_id}/phonetics")
    def phonetic_rows(source_id: str, after: int = 0, limit: int = 50):
        with r.connection() as db:
            source, _ = r.entity(db, source_id, SourceEdition, "source_edition")
            rows = db.execute(
                "SELECT data FROM settings WHERE scope=? AND key LIKE 'phonetic:%' "
                "AND CAST(substr(key,10) AS INTEGER)>? ORDER BY CAST(substr(key,10) AS INTEGER) LIMIT ?",
                (source.active_text_version_id, after, max(1, min(limit, 200))),
            ).fetchall()
            return [r.load(db, json.loads(row[0])["record_id"], kind="phonetic_revision") for row in rows]

    @app.get("/api/source-editions/{source_id}/phonetics/{segment_id}")
    def phonetics(source_id: str, segment_id: int):
        with r.connection() as db:
            source, _ = r.entity(db, source_id, SourceEdition, "source_edition")
            current = services.phonetics.current(db, source.active_text_version_id, segment_id)
            return {"revision": current.model_dump() if current else None}

    @app.post("/api/source-editions/{source_id}/phonetics/{segment_id}/generate")
    def generate_phonetics(source_id: str, segment_id: int):
        return services.phonetics.generate(source_id, segment_id).model_dump()

    @app.put("/api/source-editions/{source_id}/phonetics/{segment_id}")
    def edit_phonetics(source_id: str, segment_id: int, body: PhoneticEdit, text_version_id: Identity):
        return services.phonetics.edit(source_id, segment_id, body, text_version_id=text_version_id)


def register_phonetic_editing_routes(app, services):
    @app.get('/api/source-editions/{source_id}/phonetics/{segment_id}/editor')
    def phonetic_editor(
        source_id: str,
        segment_id: int,
        text_version_id: str,
        client_id: str,
        before: int = 0,
        limit: int = 20,
        candidate_before: int = 0,
    ):
        return services.phonetic_editing.state(
            source_id, segment_id, text_version_id, client_id, before, limit, candidate_before
        )

    @app.put('/api/source-editions/{source_id}/phonetics/{segment_id}/draft')
    def save_phonetic_draft(source_id: str, segment_id: int, body: PhoneticDraftSave):
        return services.phonetic_editing.save(source_id, segment_id, body)

    @app.post('/api/source-editions/{source_id}/phonetics/{segment_id}/draft/accept')
    def accept_phonetic_draft(source_id: str, segment_id: int, body: PhoneticDraftCommit):
        return services.phonetic_editing.commit(source_id, segment_id, body)

    @app.post('/api/source-editions/{source_id}/phonetics/{segment_id}/draft/recover')
    def recover_phonetic_draft(source_id: str, segment_id: int, body: PhoneticDraftRecover):
        return services.phonetic_editing.recover(source_id, segment_id, body)

    @app.get('/api/phonetic-drafts/{draft_id}')
    def get_phonetic_draft(draft_id: str):
        return services.phonetic_editing.draft(draft_id)

    @app.post('/api/source-editions/{source_id}/phonetics/{segment_id}/candidates/accept')
    def accept_phonetic_candidate(source_id: str, segment_id: int, body: PhoneticCandidateAccept):
        return services.phonetic_editing.accept_candidate(source_id, segment_id, body)

    @app.get('/api/source-editions/{source_id}/phonetic-exceptions')
    def phonetic_exceptions(source_id: str, text_version_id: str):
        return services.phonetic_editing.exceptions(source_id, text_version_id)

    @app.put('/api/source-editions/{source_id}/phonetic-exceptions')
    def save_phonetic_exceptions(source_id: str, body: PhoneticExceptionsSave):
        return services.phonetic_editing.exceptions(source_id, body.text_version_id, body)
