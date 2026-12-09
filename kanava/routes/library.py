"""Native library browsing and workbench summaries."""

from __future__ import annotations

from .. import desk
from ..library import browse


def register_library_routes(app, services):
    @app.get("/api/library")
    def library(
        query: str = "", offset: int = 0, limit: int = 40, order: str = "activity", show: str = "active"
    ):
        return browse(services, query, offset, limit, order=order, show=show)


def register_desk_routes(app, services):
    @app.get('/api/projects/{project_id}/status')
    def project_status(project_id: str, text_version_id: str | None = None):
        return desk.status(services, project_id, text_version_id)

    @app.post('/api/projects/{project_id}/processing/resume')
    def resume_processing(project_id: str):
        return desk.resume(services, project_id)

    @app.get('/api/library/desk')
    def library_desk(ids: str = '', overview: bool = False):
        return desk.desk(services, ids.split(','), overview)

    @app.get('/api/library/waiting')
    def library_waiting():
        # Waiting for you across every text (coherence review W4); the Library's band and agents read the same
        # list.
        return desk.waiting(services)

    @app.get('/api/projects/{project_id}/place')
    def project_place(project_id: str):
        return desk.place(services, project_id)
