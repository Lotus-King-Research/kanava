"""Loopback HTTP application. The GUI calls local domain services, never a model API."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, appearance
from .annotations import Annotations
from .contracts import (
    AnnotationSave,
    DraftCommit,
    DraftSave,
    EditionCreate,
    FormattingInput,
    PolicyInput,
    Project,
    ProjectCreate,
    ProjectUpdate,
    ProposalDecision,
    ReadyInput,
    SettingSave,
    SourceDerive,
    SourceEdition,
)
from .domain import Workspace
from .editing import Editor
from .errors import KanavaError, fail
from .policies import Policies
from .projects import Projects
from .storage import Repository, now
from .translation import Translations


class Services:
    def __init__(self, directory):
        self.workspace = Workspace(Repository(directory))
        self.projects = Projects(self.workspace)
        self.policies = Policies(self.workspace)
        self.translations = Translations(self.workspace, self.policies)
        self.editor = Editor(self.workspace, self.policies, self.translations)
        self.annotations = Annotations(self.workspace)


def create_app(directory: str | Path, *, allowed_hosts=None, allowed_origins=None) -> FastAPI:
    app = FastAPI(title="Kanava", version=__version__, docs_url=None, redoc_url=None)
    services = Services(directory)
    app.state.services = services
    w, r = services.workspace, services.workspace.repo
    hosts = set(allowed_hosts or ["127.0.0.1", "localhost", "::1"])
    origins = set(allowed_origins or ["http://127.0.0.1:8743", "http://localhost:8743", "http://127.0.0.1:4173", "http://localhost:4173"])

    @app.middleware("http")
    async def local_boundary(request: Request, call_next):
        if request.url.hostname not in hosts:
            return JSONResponse({"code": "HOST_FORBIDDEN", "message": "Kanava serves this computer only."}, status_code=403)
        origin = request.headers.get("origin")
        if origin and origin not in origins:
            return JSONResponse({"code": "ORIGIN_FORBIDDEN", "message": "This origin cannot access the local library."}, status_code=403)
        if request.method not in {"GET", "HEAD", "OPTIONS"} and not request.headers.get("x-kanava-client"):
            return JSONResponse({"code": "CLIENT_HEADER_REQUIRED", "message": "A local client identity is required."}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return response

    @app.exception_handler(KanavaError)
    async def domain_error(_request, exc):
        return JSONResponse(exc.payload(), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, exc):
        return JSONResponse({"code": "SCHEMA_INVALID", "message": "The request does not match the required contract.",
                             "diagnostics": [{"path": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in exc.errors()]}, status_code=422)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": __version__, "library": str(r.directory)}

    @app.get("/api/projects")
    def projects():
        with r.connection() as db:
            return r.entities(db, "project")

    @app.post("/api/projects")
    def create_project(body: ProjectCreate, x_operation_id: str = Header()):
        return services.projects.create(body, x_operation_id)

    @app.get("/api/projects/{project_id}")
    def project(project_id: str):
        with r.connection() as db:
            p, version = r.entity(db, project_id, Project, "project")
            return {"project": {**p.model_dump(), "entity_version": version},
                    "source_editions": r.entities(db, "source_edition", project_id),
                    "language_versions": r.entities(db, "language_version", project_id),
                    "editions": r.entities(db, "translation_edition", project_id)}

    @app.patch("/api/projects/{project_id}")
    def update_project(project_id: str, body: ProjectUpdate):
        with r.transaction() as db:
            p, _ = r.entity(db, project_id, Project, "project")
            source, _ = r.entity(db, body.selected_source_edition_id, SourceEdition, "source_edition")
            if source.project_id != project_id:
                fail("TARGET_MISMATCH", "The selected source edition belongs to a different project.")
            p = p.model_copy(update={**body.model_dump(exclude={"expected_version"}), "updated_at": now()})
            version = r.put_entity(db, project_id, "project", p, body.expected_version, project_id)
            return {**p.model_dump(), "entity_version": version}

    @app.get("/api/sources/{version_id}")
    def source(version_id: str):
        with r.connection() as db:
            version = w.version(db, version_id)
            row = db.execute("SELECT artifact_ref,segment_count FROM manifests WHERE text_version_id=?", (version_id,)).fetchone()
            return {"version": version.model_dump(), "manifest_ref": row[0] if row else None, "segment_count": row[1] if row else 0}

    @app.post("/api/source-editions/{source_id}/derive")
    def derive(source_id: str, body: SourceDerive):
        return services.projects.derive_source(source_id, body.text, body.name, body.reason, body.expected_version, body.operation_id, body.proposals)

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
                sql += " AND (instr(source_text,?)>0 OR segment_id IN (SELECT segment_id FROM heads JOIN revisions ON heads.record_id=revisions.id WHERE heads.edition_id=? AND instr(revisions.target_text,?)>0))"
                args += [query, edition_id, query]
            sql += " ORDER BY segment_id LIMIT ?"
            args.append(limit)
            rows = db.execute(sql, args).fetchall()
            total = db.execute("SELECT count(*) FROM segments WHERE text_version_id=?", (edition.text_version_id,)).fetchone()[0]
            result = []
            for row in rows:
                head = w.head(db, edition_id, row[0])
                draft = w.draft(db, edition_id, row[0])
                result.append({"segment": json.loads(row[1]), "head": head, "draft": draft})
            return {"rows": result, "total": total, "next_after": rows[-1][0] if len(rows) == limit else None}

    @app.get("/api/editions/{edition_id}/segments/{segment_id}")
    def segment_state(edition_id: str, segment_id: int):
        return services.editor.state(edition_id, segment_id)

    @app.put("/api/editions/{edition_id}/segments/{segment_id}/draft")
    def save_draft(edition_id: str, segment_id: int, body: DraftSave):
        return services.editor.save(edition_id, segment_id, body)

    @app.post("/api/editions/{edition_id}/segments/{segment_id}/commit")
    def commit_draft(edition_id: str, segment_id: int, body: DraftCommit):
        return services.editor.commit(edition_id, segment_id, body)

    @app.post("/api/editions/{edition_id}/segments/{segment_id}/ready")
    def ready(edition_id: str, segment_id: int, body: ReadyInput, x_operation_id: str = Header()):
        return services.editor.ready(edition_id, segment_id, body, x_operation_id)

    @app.get("/api/editions/{edition_id}/segments/{segment_id}/history")
    def history(edition_id: str, segment_id: int):
        return services.editor.history(edition_id, segment_id)

    @app.post("/api/editions/{edition_id}/segments/{segment_id}/restore/{revision}")
    def restore(edition_id: str, segment_id: int, revision: int, body: DraftSave):
        return services.editor.restore(edition_id, segment_id, revision, body)

    @app.post("/api/proposals/decide")
    def decide(body: ProposalDecision):
        return services.editor.decide(body)

    @app.put("/api/sources/{version_id}/segments/{segment_id}/formatting")
    def formatting(version_id: str, segment_id: int, body: FormattingInput):
        return services.editor.formatting(version_id, segment_id, body)

    @app.get("/api/policies")
    def policies():
        return services.policies.list()

    @app.put("/api/policies/{policy_id}")
    def save_policy(policy_id: str, body: PolicyInput, x_operation_id: str = Header()):
        return services.policies.save(policy_id, body, x_operation_id)

    @app.get("/api/policies/{policy_id}/impact")
    def impact(policy_id: str):
        return services.policies.impact(policy_id)

    @app.get("/api/projects/{project_id}/annotations")
    def annotations(project_id: str, edition_id: str | None = None, segment_id: int | None = None):
        return services.annotations.list(project_id, edition_id, segment_id)

    @app.put("/api/projects/{project_id}/annotations/{annotation_id}")
    def save_annotation(project_id: str, annotation_id: str, body: AnnotationSave):
        return services.annotations.save(project_id, annotation_id, body)

    @app.get("/api/appearance/registry")
    def registry():
        return {"schema_version": appearance.VERSION, "parameters": [p.model_dump() for p in appearance.REGISTRY]}

    @app.get("/api/settings/{scope}/{key}")
    def setting(scope: str, key: str):
        with r.connection() as db:
            data, version = r.setting(db, scope, key, {})
            return {"data": data, "version": version}

    @app.put("/api/settings/{scope}/{key}")
    def save_setting(scope: str, key: str, body: SettingSave):
        data = body.data
        if key == "appearance":
            if not isinstance(data, dict):
                fail("SCHEMA_INVALID", "Appearance preferences must be an object.")
            data = appearance.migrate(data)
        with r.transaction() as db:
            version = r.save_setting(db, scope, key, data, body.expected_version)
            return {"data": data, "version": version}

    @app.get("/api/projects/{project_id}/jobs")
    def jobs(project_id: str):
        with r.connection() as db:
            return [dict(row) for row in db.execute("SELECT id,run_id,kind,state,error,created_at,updated_at FROM jobs WHERE project_id=? ORDER BY created_at DESC", (project_id,))]

    @app.get("/api/artifacts/{ref}")
    def artifact(ref: str):
        with r.connection() as db:
            row = db.execute("SELECT media_type FROM artifacts WHERE hash=?", (ref,)).fetchone()
            if not row:
                fail("ARTIFACT_MISSING", "The requested artifact is unavailable.", 404)
            from fastapi.responses import Response
            return Response(w.repo.content(db, ref), media_type=row[0], headers={"Content-Disposition": "attachment", "Cache-Control": "no-store"})

    dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")
    if (dist / "fonts").is_dir():
        app.mount("/fonts", StaticFiles(directory=dist / "fonts"), name="fonts")

    @app.get("/{path:path}")
    def frontend(path: str):
        if path.startswith("api/"):
            fail("NOT_FOUND", "Unknown local endpoint.", 404)
        if not (dist / "index.html").is_file():
            return JSONResponse({"message": "Build the interface with npm run build, or run npm run dev on port 4173."}, status_code=503)
        return FileResponse(dist / "index.html")

    return app
