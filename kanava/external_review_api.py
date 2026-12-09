"""HTTP boundary shared by the native Review/Notes views and thin agent adapter."""

from .review_contracts import (
    ReviewContextOpen,
    ReviewContextPage,
    ReviewCorrectionApply,
    ReviewInitialReading,
    ReviewRunStart,
    ReviewSessionOpen,
    ReviewUsageReport,
    ReviewVerificationSubmit,
    SegmentReviewSubmit,
)


def routes(app, services):
    review = services.external_reviews

    @app.post("/api/projects/{project_id}/review-runs")
    def start(project_id: str, request: ReviewRunStart):
        return review.start(project_id, request)

    @app.get("/api/projects/{project_id}/review-runs")
    def runs(project_id: str, offset: int = 0, limit: int = 20):
        return review.runs(project_id, offset, limit)

    @app.post("/api/review-runs/{run_id}/sessions")
    def session(run_id: str, request: ReviewSessionOpen):
        return review.session(run_id, request)

    @app.put("/api/review-runs/{run_id}/sessions/{session_id}/usage")
    def report_usage(run_id: str, session_id: str, request: ReviewUsageReport):
        return review.report_usage(run_id, session_id, request)

    @app.get("/api/review-runs/{run_id}/status")
    def status(run_id: str, offset: int = 0, limit: int = 50):
        return review.status(run_id, offset, limit)

    @app.post("/api/review-runs/{run_id}/segments/{segment_id}/contexts")
    def context(run_id: str, segment_id: int, request: ReviewContextOpen):
        return review.open_context(run_id, segment_id, request)

    @app.post("/api/review-contexts/{context_id}/pages")
    def page(context_id: str, request: ReviewContextPage):
        return review.page(context_id, request)

    @app.post("/api/review-contexts/{context_id}/reading")
    def reading(context_id: str, request: ReviewInitialReading):
        return review.initial_reading(context_id, request)

    @app.put("/api/review-runs/{run_id}/segments/{segment_id}/review")
    def submit(run_id: str, segment_id: int, request: SegmentReviewSubmit):
        return review.submit(run_id, segment_id, request)

    @app.post("/api/review-runs/{run_id}/segments/{segment_id}/corrections")
    def correct(run_id: str, segment_id: int, request: ReviewCorrectionApply):
        return review.correct(run_id, segment_id, request)

    @app.post("/api/review-runs/{run_id}/segments/{segment_id}/verifications")
    def verify(run_id: str, segment_id: int, request: ReviewVerificationSubmit):
        return review.verify(run_id, segment_id, request)

    @app.get("/api/editions/{edition_id}/segments/{segment_id}/external-reviews")
    def records(edition_id: str, segment_id: int, offset: int = 0, limit: int = 20):
        return review.records(edition_id, segment_id, offset, limit)

    @app.get("/api/review-records/{record_id}")
    def detail(record_id: str):
        return review.detail(record_id)

    @app.get("/api/review-contexts/{context_id}/evidence")
    def evidence(context_id: str, offset: int = 0, limit: int = 20):
        return review.evidence(context_id, offset, limit)

    @app.get("/api/review-runs/{run_id}/terminology")
    def terminology(run_id: str, offset: int = 0, limit: int = 50):
        from .review_inventory import terminology_inventory

        return terminology_inventory(review, run_id, offset, limit)
