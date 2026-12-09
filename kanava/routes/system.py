"""Native health, operation receipts, request schemas and artifacts."""

from __future__ import annotations

import os

from fastapi.responses import Response

from .. import __version__
from ..contracts import Model
from ..errors import fail
from ..integrity import digest
from ..project_access import project_for_keys
from ..source_content import image_media
from ..storage import SHARED_PROJECT


def register_system_routes(app, services):
    r = services.workspace.repo

    @app.get("/api/health")
    def health():
        return {
            "status": "ok",
            "version": __version__,
            "revision": os.environ.get("KANAVA_REVISION"),
            "library": str(r.directory),
            "worker_running": bool(services.pipeline.thread and services.pipeline.thread.is_alive()),
            "worker_error": services.pipeline.worker_error,
        }

    @app.get("/api/operations/{operation_id}")
    def operation_receipt(operation_id: str):
        with r.connection() as db:
            project = SHARED_PROJECT.get()
            if project and not project_for_keys(db, (('operations', operation_id),), {project: None}):
                return {"found": False, "result": None}
            row = db.execute(
                "SELECT payload_hash,result_ref,created_at FROM operations WHERE idempotency_key=?",
                (operation_id,),
            ).fetchone()
            if row is None:
                return {"found": False, "result": None}
            return {
                "found": True,
                "result": r.document(db, row["result_ref"]),
                "payload_hash": row["payload_hash"],
                "created_at": row["created_at"],
            }

    def request_models():
        models = {}
        for route in app.routes:
            field = getattr(route, "body_field", None)
            model = field.field_info.annotation if field else None
            if isinstance(model, type) and issubclass(model, Model):
                models[model.__name__] = model
        return models

    @app.get("/api/schemas")
    def request_schema_list():
        return {"schemas": sorted(request_models())}

    @app.get("/api/schemas/{name}")
    def request_schema(name: str):
        model = request_models().get(name)
        if model is None:
            fail("NOT_FOUND", "The requested native request schema does not exist.", 404)
        return model.model_json_schema()


def register_artifact_routes(app, services):
    w, r = services.workspace, services.workspace.repo

    @app.get("/api/artifacts/{ref}")
    def artifact(ref: str):
        with r.connection() as db:
            row = db.execute("SELECT media_type FROM artifacts WHERE hash=?", (ref,)).fetchone()
            if not row:
                fail("ARTIFACT_MISSING", "The requested artifact is unavailable.", 404)
            raw = w.repo.content(db, ref)
            if digest(raw) != ref:
                fail("INTEGRITY_CHECK_FAILED", "The retained artifact failed its hash check.", 500)
            media = image_media(raw)
            return Response(
                raw,
                media_type=media or "application/octet-stream",
                headers={
                    "Content-Disposition": "inline" if media else "attachment",
                    "Cache-Control": "private, no-store",
                    "X-Content-Type-Options": "nosniff",
                    "Content-Security-Policy": "default-src 'none'; sandbox",
                },
            )
