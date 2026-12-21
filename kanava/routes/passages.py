"""Native passage reading, editing, word matching and history."""

from __future__ import annotations

import json
from typing import Literal

from fastapi import Header
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from ..case_folding import fold, matcher
from ..case_folding import install as install_folding
from ..completion_contracts import TranslationIssueResolution
from ..contracts import (
    AlignmentDecision,
    AlignmentRepairInput,
    DraftCommit,
    DraftSave,
    EditionCreate,
    FormattingInput,
    OptionChoice,
    PassageFixInput,
    PassageMerge,
    PointDecision,
    ProposalDecision,
    ReadingPositionSave,
    ReadingWindow,
    ReadyInput,
    SourceTokenAdoption,
    SourceTokenCorrection,
    WordDraftSave,
)
from ..passages import Passages
from ..people import name_history, name_state


def register_passage_routes(app, services):
    w, r = services.workspace, services.workspace.repo

    @app.post("/api/projects/{project_id}/editions")
    def add_edition(project_id: str, body: EditionCreate, x_operation_id: str = Header()):
        return services.projects.add_edition(project_id, body, x_operation_id)

    @app.get("/api/editions/{edition_id}/segments")
    def segments(edition_id: str, after: int = 0, limit: int = 60, query: str = ""):
        limit = max(1, min(limit, 200))
        with r.connection() as db:
            edition = w.edition(db, edition_id)
            # Small row summaries keep long documents bounded; full snapshots are loaded for the active range.
            sql = "SELECT segment_id,data FROM segments WHERE text_version_id=? AND segment_id>?"
            args = [edition.text_version_id, after]
            if query:
                # English matches in any case, Tibetan exactly (case_folding.py, #404).
                needle, read = matcher(query)
                source, target = 'source_text', 'revisions.target_text'
                if read is fold:
                    install_folding(db)
                    source, target = f'kanava_fold({source})', f'kanava_fold({target})'
                sql += (
                    f" AND (instr({source},?)>0 OR segment_id IN (SELECT heads.segment_id "
                    "FROM heads JOIN revisions ON heads.record_id=revisions.id"
                    f" WHERE heads.edition_id=? AND instr({target},?)>0))"
                )
                args += [needle, edition_id, needle]
            sql += " ORDER BY segment_id LIMIT ?"
            args.append(limit)
            rows = db.execute(sql, args).fetchall()
            total = db.execute(
                "SELECT count(*) FROM segments WHERE text_version_id=?", (edition.text_version_id,)
            ).fetchone()[0]
            result = []
            for row in rows:
                head = w.head(db, edition_id, row[0])
                draft = w.draft(db, edition_id, row[0])
                segment = json.loads(row[1])
                formatting, formatting_revision = r.setting(
                    db,
                    edition.text_version_id,
                    f"formatting:{row[0]}",
                    {"formatting": segment["initial_formatting"]},
                )
                result.append(
                    {
                        "segment": segment,
                        "head": head,
                        "draft": draft,
                        "marks": draft["marks"] if draft else services.editor.retained_marks(db, head),
                        "formatting": formatting["formatting"],
                        "formatting_revision": formatting_revision,
                    }
                )
            return {"rows": result, "total": total, "next_after": rows[-1][0] if len(rows) == limit else None}

    @app.get('/api/editions/{edition_id}/reading-index')
    def reading_index(
        edition_id: str,
        query: str = '',
        scope: str = 'all',
        status: str = 'all',
        view: Literal['editor', 'reader'] | None = None,
        recovered_segment: int | None = None,
        items: bool = True,
    ):
        # The index already contains JSON values, even for its largest documents.
        if view:
            index, position, first_window = services.reading.opening(
                edition_id, query, scope, status, view, recovered_segment
            )
            return JSONResponse(
                {**index, 'workspace_position': position, 'first_window': jsonable_encoder(first_window)}
            )
        # Without items, only the counts: what the Contents rail reads again after a change (weak spots T6).
        return JSONResponse(services.reading.index(edition_id, query, scope, status, items=items))

    @app.get('/api/editions/{edition_id}/unresolved')
    def unresolved_passage(
        edition_id: str,
        after: int = 0,
        direction: int = 1,
        query: str = '',
        scope: str = 'all',
        status: str = 'all',
        wrap: bool = False,
        include_index: bool = False,
    ):
        return Passages(services).unresolved(
            edition_id, after, direction, query, scope, status, wrap=wrap, include_index=include_index
        )

    @app.post('/api/editions/{edition_id}/reading-window')
    def reading_window(edition_id: str, body: ReadingWindow):
        return services.reading.window(edition_id, body)

    @app.post('/api/editions/{edition_id}/editing-window')
    def editing_window(edition_id: str, body: ReadingWindow):
        return services.reading.window(edition_id, body, editable=True)

    @app.get('/api/editions/{edition_id}/editing-position')
    def editing_position(edition_id: str):
        return services.reading.position(edition_id, 'editor')

    @app.put('/api/editions/{edition_id}/editing-position')
    def save_editing_position(edition_id: str, body: ReadingPositionSave):
        return services.reading.save_position(edition_id, body, 'editor')

    @app.get('/api/editions/{edition_id}/reading-position')
    def reading_position(edition_id: str):
        return services.reading.position(edition_id)

    @app.put('/api/editions/{edition_id}/reading-position')
    def save_reading_position(edition_id: str, body: ReadingPositionSave):
        return services.reading.save_position(edition_id, body)

    @app.post('/api/editions/{edition_id}/segments/merge')
    def merge_passages(edition_id: str, body: PassageMerge):
        return services.source_editing.merge(edition_id, body)

    @app.post("/api/editions/{edition_id}/segments/{segment_id}/fix")
    def fix_passage(edition_id: str, segment_id: int, body: PassageFixInput):
        return services.pipeline.fixes.request(edition_id, segment_id, body)

    @app.post("/api/editions/{edition_id}/segments/{segment_id}/review")
    def review_passage(edition_id: str, segment_id: int, x_operation_id: str = Header()):
        return services.pipeline.review_passage(edition_id, segment_id, x_operation_id)

    @app.get("/api/editions/{edition_id}/segments/{segment_id}")
    def segment_state(edition_id: str, segment_id: int):
        return name_state(services, edition_id, services.editor.state(edition_id, segment_id))

    @app.post("/api/sources/{version_id}/segments/{segment_id}/tokenize")
    def tokenize_source(version_id: str, segment_id: int):
        return services.projects.ensure_words(version_id, segment_id)

    @app.post('/api/editions/{edition_id}/segments/{segment_id}/source-tokens')
    def correct_source_tokens(edition_id: str, segment_id: int, body: SourceTokenCorrection):
        return services.editor.correct_source_tokens(edition_id, segment_id, body)

    @app.post('/api/editions/{edition_id}/segments/{segment_id}/source-tokens/adopt')
    def adopt_source_tokens(edition_id: str, segment_id: int, body: SourceTokenAdoption):
        return services.editor.adopt_source_tokens(edition_id, segment_id, body)

    @app.put("/api/editions/{edition_id}/segments/{segment_id}/draft")
    def save_draft(edition_id: str, segment_id: int, body: DraftSave):
        return services.editor.save(edition_id, segment_id, body)

    @app.post("/api/editions/{edition_id}/segments/{segment_id}/commit")
    def commit_draft(edition_id: str, segment_id: int, body: DraftCommit):
        return services.editor.commit(edition_id, segment_id, body)

    @app.post("/api/editions/{edition_id}/segments/{segment_id}/ready")
    def ready(edition_id: str, segment_id: int, body: ReadyInput, x_operation_id: str = Header()):
        return services.editor.ready(edition_id, segment_id, body, x_operation_id)

    @app.post("/api/editions/{edition_id}/segments/{segment_id}/options")
    def take_option(edition_id: str, segment_id: int, body: OptionChoice):
        return services.editor.take_option(edition_id, segment_id, body)

    @app.post("/api/editions/{edition_id}/segments/{segment_id}/points/{point_id}")
    def decide_point(edition_id: str, segment_id: int, point_id: str, body: PointDecision):
        return services.editor.decide_point(edition_id, segment_id, point_id, body)

    @app.get('/api/editions/{edition_id}/segments/{segment_id}/word-draft')
    def preview_word_draft(edition_id: str, segment_id: int, note_id: str | None = None):
        return services.word_drafts.preview(edition_id, segment_id, note_id)

    @app.post('/api/editions/{edition_id}/segments/{segment_id}/word-draft')
    def save_word_draft(edition_id: str, segment_id: int, body: WordDraftSave):
        return services.word_drafts.save(edition_id, segment_id, body)

    @app.get("/api/editions/{edition_id}/segments/{segment_id}/history")
    def history(edition_id: str, segment_id: int):
        return name_history(services, edition_id, services.editor.history(edition_id, segment_id))

    @app.post("/api/editions/{edition_id}/segments/{segment_id}/restore/{revision}")
    def restore(edition_id: str, segment_id: int, revision: int, body: DraftSave):
        return services.editor.restore(edition_id, segment_id, revision, body)

    @app.post("/api/proposals/decide")
    def decide(body: ProposalDecision):
        return services.editor.decide(body)

    @app.put("/api/sources/{version_id}/segments/{segment_id}/formatting")
    def formatting(version_id: str, segment_id: int, body: FormattingInput):
        return services.editor.formatting(version_id, segment_id, body)

    @app.get('/api/editions/{edition_id}/segments/{segment_id}/alignment-proposals')
    def alignment_proposals(edition_id: str, segment_id: int):
        return services.realignment.list(edition_id, segment_id)

    @app.post('/api/editions/{edition_id}/segments/{segment_id}/alignment-proposals')
    def alignment_prepare(edition_id: str, segment_id: int, body: AlignmentRepairInput):
        return services.realignment.prepare(edition_id, segment_id, body)

    @app.post('/api/alignment-proposals/{request_id}/decide')
    def alignment_decide(request_id: str, body: AlignmentDecision):
        return services.realignment.decide(request_id, body)


def register_translation_issue_route(app, services):
    @app.post('/api/editions/{edition_id}/segments/{segment_id}/translation-issues/resolve')
    def resolve_translation_issues(edition_id: str, segment_id: int, body: TranslationIssueResolution):
        return services.pipeline.fixes.resolve_issues(edition_id, segment_id, body)
