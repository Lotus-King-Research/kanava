"""Local and hosted routes for the same source preparation operations."""

from typing import Annotated

from fastapi import Header, Query

from .golden import (
    GoldenChoice,
    GoldenClear,
    GoldenControl,
    GoldenReading,
    GoldenReadingChange,
    GoldenReadingRemove,
    GoldenSources,
    GoldenStart,
)


def routes(app, services):
    golden = services.golden

    @app.get("/api/golden-editions")
    def preparations():
        return golden.list()

    @app.post("/api/golden-editions")
    def prepare(body: GoldenStart, x_operation_id: str = Header()):
        return golden.create(body, x_operation_id)

    @app.get("/api/golden-editions/{preparation_id}")
    def preparation(preparation_id: str):
        return golden.get(preparation_id)

    @app.put("/api/golden-editions/{preparation_id}/sources")
    def sources(preparation_id: str, body: GoldenSources, x_operation_id: str = Header()):
        return golden.sources(preparation_id, body, x_operation_id)

    @app.post("/api/golden-editions/{preparation_id}/control")
    def control(preparation_id: str, body: GoldenControl, x_operation_id: str = Header()):
        return golden.control(preparation_id, body, x_operation_id)

    @app.put("/api/golden-editions/{preparation_id}/reading")
    def reading(preparation_id: str, body: GoldenChoice, x_operation_id: str = Header()):
        return golden.choose(preparation_id, body, x_operation_id)

    @app.post("/api/golden-editions/{preparation_id}/reading/clear")
    def clear_reading(preparation_id: str, body: GoldenClear, x_operation_id: str = Header()):
        return golden.clear(preparation_id, body, x_operation_id)

    @app.post("/api/golden-editions/{preparation_id}/readings")
    def add_reading(preparation_id: str, body: GoldenReading, x_operation_id: str = Header()):
        return golden.add_reading(preparation_id, body, x_operation_id)

    @app.post("/api/golden-editions/{preparation_id}/readings/change")
    def change_reading(preparation_id: str, body: GoldenReadingChange, x_operation_id: str = Header()):
        return golden.change_reading(preparation_id, body, x_operation_id)

    @app.post("/api/golden-editions/{preparation_id}/readings/remove")
    def remove_reading(preparation_id: str, body: GoldenReadingRemove, x_operation_id: str = Header()):
        return golden.remove_reading(preparation_id, body, x_operation_id)

    @app.get("/api/golden-editions/{preparation_id}/text")
    def text(
        preparation_id: str,
        offset: int = 0,
        variant_id: int | None = None,
        page: int | None = None,
        label: str | None = Query(default=None, max_length=12),
        advance: bool = False,
        hidden: Annotated[list[str] | None, Query(max_length=12)] = None,
    ):
        return golden.window(
            preparation_id, offset, variant_id, page, label, advance=advance, hidden=hidden or ()
        )

    @app.get("/api/golden-editions/{preparation_id}/variant")
    def variant(
        preparation_id: str,
        variant_id: int | None = None,
        after: int = 0,
        before: int = 0,
        label: str | None = Query(default=None, max_length=12),
    ):
        return golden.variant(preparation_id, variant_id, after, before, label)

    @app.get("/api/editions/{edition_id}/segments/{segment_id}/source-evidence")
    def evidence(edition_id: str, segment_id: int):
        return golden.evidence(edition_id, segment_id)
