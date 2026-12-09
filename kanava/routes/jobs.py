"""Native processing jobs, execution checks and paged history."""

from __future__ import annotations

from fastapi import Header

from .. import model_catalog
from ..contracts import JobControl, ProcessInput
from ..errors import KanavaError
from ..people import name_history
from ..token_usage import ledger


def register_job_routes(app, services):
    r = services.workspace.repo

    @app.get("/api/projects/{project_id}/jobs")
    def jobs(project_id: str):
        with r.connection() as db:
            return [
                dict(row)
                for row in db.execute(
                    (
                        "SELECT id,run_id,kind,state,error,created_at,updated_at FROM jobs WHERE "
                        "project_id=? ORDER BY created_at DESC"
                    ),
                    (project_id,),
                )
            ]

    @app.get("/api/jobs/{job_id}")
    def job_detail(job_id: str):
        return services.pipeline.detail(job_id)

    @app.post("/api/jobs/{job_id}/control")
    def control_job(job_id: str, body: JobControl):
        return services.pipeline.control(job_id, body.action, body.expected_state)

    @app.post("/api/projects/{project_id}/process")
    def process_project(project_id: str, body: ProcessInput, x_operation_id: str = Header()):
        return services.pipeline.enqueue(project_id, body, x_operation_id)

    @app.get("/api/execution/preflight")
    def preflight():
        # The check is of the translation provider; it names that provider and the reviewer's, so a passing
        # check never reads as the reviewer being connected too (#325).
        with r.connection() as db:
            catalog, _ = model_catalog.load(r, db)
            profile = model_catalog.resolve(r, db, "translation", catalog=catalog)
            providers = {}
            for role in ("translation", "review"):
                try:
                    providers[role] = catalog.select(role).provider
                except KanavaError:
                    providers[role] = None
        result = services.pipeline.cli.preflight(profile)
        return {
            **result,
            "role": "translation",
            "provider": providers["translation"],
            "review_provider": providers["review"],
        }


def register_job_usage_routes(app, services, histories):
    @app.get('/api/projects/{project_id}/jobs-page')
    def job_history_page(project_id: str, before: int = 0, limit: int = 30, kind: str | None = None):
        return histories.jobs(project_id, before, limit, kind)

    @app.get('/api/projects/{project_id}/token-usage')
    def token_usage(project_id: str, offset: int = 0, limit: int = 50):
        histories.bounds(offset, limit)
        return ledger(services.workspace.repo, project_id, offset, limit)

    @app.get('/api/library/token-usage')
    def library_token_usage(offset: int = 0, limit: int = 50):
        histories.bounds(offset, limit)
        return ledger(services.workspace.repo, None, offset, limit)


def register_history_routes(app, services, histories):
    @app.get('/api/jobs/{job_id}/summary')
    def job_summary(job_id: str):
        return histories.job(job_id, include_steps=False)

    @app.get('/api/jobs/{job_id}/steps-page')
    def job_steps_page(job_id: str, before: int = 0, limit: int = 40):
        return histories.job(job_id, before, limit, include_attempts=True)

    @app.get('/api/jobs/{job_id}/failures-page')
    def job_failures_page(job_id: str, after: int = 0, limit: int = 40):
        return histories.failures(job_id, after, limit)

    @app.get('/api/editions/{edition_id}/segments/{segment_id}/history-page')
    def translation_history_page(edition_id: str, segment_id: int, before: int = 0, limit: int = 30):
        page = histories.revisions(edition_id, segment_id, before, limit)
        name_history(services, edition_id, page['items'])
        return page
