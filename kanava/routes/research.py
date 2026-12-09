"""Native concordance, translation memory and research."""

from __future__ import annotations

from typing import Literal

from fastapi import Header, Query

from ..concordance_contracts import ConcordanceQuery, ConcordanceSourceConnect, ConcordanceSourceRecords
from ..contracts import MemoryCarryForward, MemoryReuse, ResearchInput


def register_research_routes(app, services):
    @app.get("/api/memory")
    def memory(
        q: str,
        approximate: bool = False,
        language: str | None = None,
        edition_id: str | None = None,
        limit: int = 30,
        offset: int = 0,
        per_passage: bool = False,
    ):
        return services.memory.search(
            q,
            approximate=approximate,
            language=language,
            edition_id=edition_id,
            limit=limit,
            offset=offset,
            per_passage=per_passage,
        )

    @app.get("/api/concordance")
    def concordance_status():
        return services.concordance.status()

    @app.post("/api/concordance/query")
    def concordance_query(
        body: ConcordanceQuery, representation: Literal["full", "compact"] = Query("full", alias="format")
    ):
        return services.concordance.query(body, representation=representation)

    @app.post("/api/projects/{project_id}/concordance/records")
    def register_concordance_source_records(project_id: str, body: ConcordanceSourceRecords):
        return services.concordance.register_source_records(project_id, body)

    @app.get("/api/concordance/history")
    def concordance_history(
        project_id: str | None = None,
        before: int | None = Query(None, ge=1),
        limit: int = Query(20, ge=1, le=50),
    ):
        return services.concordance.history(project_id, before, limit)

    @app.get("/api/concordance/sources")
    def concordance_sources(project_id: str | None = None):
        return {
            "shared": services.concordance.status(),
            "sources": services.concordance.sources.list(project_id),
        }

    @app.post("/api/concordance/sources", status_code=202)
    def connect_concordance_source(body: ConcordanceSourceConnect):
        return services.concordance.sources.connect(body)

    @app.get("/api/corpus")
    def corpus(q: str, limit: int = 30, offset: int = 0):
        return services.memory.corpus(q, limit=limit, offset=offset)

    @app.post("/api/editions/{edition_id}/segments/{segment_id}/reuse")
    def memory_reuse(edition_id: str, segment_id: int, body: MemoryReuse):
        return services.memory.reuse(edition_id, segment_id, body)

    @app.get("/api/editions/{edition_id}/carry-forward")
    def carry_forward_report(
        edition_id: str,
        after: int = 0,
        limit: int = 100,
        outcome: Literal["carried", "translate", "kept"] | None = None,
    ):
        return services.carry_forward.report(edition_id, after=after, limit=limit, outcome=outcome)

    @app.post("/api/editions/{edition_id}/review-again")
    def review_again(edition_id: str, x_operation_id: str = Header()):
        return services.pipeline.review_again(edition_id, x_operation_id)

    @app.post("/api/editions/{edition_id}/carry-forward")
    def carry_forward(edition_id: str, body: MemoryCarryForward):
        return services.carry_forward.run(edition_id, body)

    @app.post("/api/editions/{edition_id}/segments/{segment_id}/memory-suggestions")
    def use_memory_suggestion(edition_id: str, segment_id: int, body: MemoryReuse):
        return services.carry_forward.use(edition_id, segment_id, body)

    @app.post("/api/projects/{project_id}/research")
    def research(project_id: str, body: ResearchInput):
        return services.research.prepare(project_id, body)

    @app.get("/api/projects/{project_id}/research")
    def research_history(project_id: str, edition_id: str | None = None, segment_id: int | None = None):
        return services.research.list(project_id, edition_id, segment_id)

    @app.get("/api/research/{result_id}")
    def research_result(result_id: str):
        return services.research.detail(result_id)

    @app.post("/api/research/{result_id}/pin")
    def pin_research(result_id: str):
        return services.research.pin(result_id)
