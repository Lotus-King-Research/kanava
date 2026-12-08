"""Loopback HTTP application. The GUI calls local domain services, never a model API."""
from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Literal
from urllib.parse import unquote

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.middleware.gzip import GZipMiddleware

from . import __version__, appearance, model_catalog
from .annotations import Annotations
from .appearance_settings import AppearanceSettings
from .backups import MAX_ARCHIVE, Backups, fsync_directory
from .case_folding import fold, matcher
from .case_folding import install as install_folding
from .concordance import Concordance
from .concordance_contracts import ConcordanceQuery, ConcordanceSourceConnect, ConcordanceSourceRecords
from .contracts import (
    AlignmentDecision,
    AlignmentRepairInput,
    AnnotationSave,
    AppearancePresetApply,
    AppearancePresetFile,
    AppearancePresetImport,
    AppearancePresetSave,
    AppearanceSave,
    DictionaryCatalogSelection,
    DictionaryInstall,
    DictionaryPreferences,
    DictionarySelectVersion,
    DictionaryTaskControl,
    DraftCommit,
    DraftSave,
    EditionCreate,
    ExecutionProfile,
    FormattingInput,
    GeminiKeyInput,
    Identity,
    JobControl,
    MemoryCarryForward,
    MemoryReuse,
    Model,
    PassageFixInput,
    PhoneticEdit,
    PhoneticException,
    PointDecision,
    PolicyDraftAction,
    PolicyDraftMerge,
    PolicyDraftRecover,
    PolicyDraftSave,
    PolicyImportAccept,
    PolicyImportInput,
    PolicyImportMapping,
    PolicyInput,
    PolicyRestore,
    ProcessInput,
    Project,
    ProjectCreate,
    ProjectPipelineUpdate,
    ProjectReadyInput,
    ProjectSignoffDecisions,
    ProjectUpdate,
    ProposalDecision,
    PublicationDocument,
    PublicationRender,
    PublicationRequest,
    ReaderPublicationRequest,
    ReadingPositionSave,
    ReadingWindow,
    ReadyInput,
    ResearchInput,
    RestoreInput,
    SettingSave,
    SharedPolicySelection,
    SourceDerive,
    SourceDraftAction,
    SourceDraftOpen,
    SourceDraftSave,
    SourceEdition,
    SourceEditionRename,
    SourceTokenAdoption,
    SourceTokenCorrection,
    WordDraftSave,
)
from .dictionaries import MAX_DOWNLOAD, Dictionaries
from .domain import Workspace
from .editing import Editor
from .errors import KanavaError, fail
from .gemini_review import GeminiReview
from .memory import Memory
from .people import name_history, name_state
from .pipeline import Pipeline
from .policies import Policies
from .policy_drafts import PolicyDrafts
from .policy_imports import PolicyImports
from .project_access import api_routes, project_for_keys, request_keys
from .project_policy import ProjectPolicy, ProjectPolicyImport, ProjectPolicyStart
from .projects import Projects
from .publications import Publications
from .reading import Reading
from .realignment import Realignment
from .research import Research
from .resource_worker import ResourceWorker
from .source_editing import SourceEditing
from .storage import (
    AUDIT_ACCOUNT,
    AUDIT_ACTOR,
    AUDIT_CREDENTIAL,
    OPERATION_PROJECT,
    SHARED_PROJECT,
    Repository,
    identity,
    now,
)
from .translation import Translations
from .word_drafts import WordDrafts


class Services:
    def __init__(self, directory):
        self.workspace = Workspace(Repository(directory))
        self.projects = Projects(self.workspace)
        self.project_policy = ProjectPolicy(self)
        self.source_editing = SourceEditing(self.projects)
        self.policies = Policies(self.workspace)
        self.policy_imports = PolicyImports(self)
        self.policy_drafts = PolicyDrafts(self)
        from .policy_extras import PolicyExtras
        self.policy_extras = PolicyExtras(self)
        self.translations = Translations(self.workspace, self.policies)
        self.editor = Editor(self.workspace, self.policies, self.translations)
        self.annotations = Annotations(self.workspace)
        self.memory = Memory(self.workspace, self.policies, self.editor)
        self.concordance = Concordance(self.workspace)
        self.dictionaries = Dictionaries(self.workspace)
        self.resource_worker = ResourceWorker(self.dictionaries)
        self.research = Research(self)
        self.pipeline = Pipeline(self)
        self.realignment = Realignment(self)
        from .imported_acceptance import ImportedAcceptance
        self.imported_acceptance = ImportedAcceptance(self)
        self.editor.on_saved = self.realignment.on_saved
        self.editor.realignment = self.realignment
        self.word_drafts = WordDrafts(self)
        self.editor.word_draft_target = self.word_drafts.target
        self.projects.on_tokenized = self.realignment.on_tokenized
        self.editor.ensure_words = lambda db, version_id, segment_id: self.projects.ensure_words(version_id, segment_id, db=db)
        self.editor.on_committed = self.pipeline.queue_review
        self.editor.on_reviewed = self.pipeline.fixes.review_created
        self.editor.fix_status = self.pipeline.fixes.status
        self.policies.on_changed = self.pipeline.policy_changed
        from .carry_forward import CarryForward
        self.carry_forward = CarryForward(self)
        self.source_editing.carry_forward = self.carry_forward
        self.editor.memory_status = self.carry_forward.passage
        self.phonetics = self.pipeline.phonetics
        from .phonetic_editing import PhoneticEditing
        self.phonetic_editing = PhoneticEditing(self)
        self.backups = Backups(self.workspace)
        self.appearance = AppearanceSettings(self.workspace)
        self.publications = Publications(self)
        from .publication_tasks import PublicationTasks
        self.publication_tasks = PublicationTasks(self)
        self.reading = Reading(self)
        from .editorial import Editorial
        from .management import Management
        self.editorial = Editorial(self)
        self.management = Management(self)
        from .project_search import ProjectSearch
        self.project_search = ProjectSearch(self)
        from .note_tasks import NoteTasks
        from .note_threads import NoteThreads
        self.note_threads = NoteThreads(self)
        self.editor.settle_notes = self.note_threads.settle_point_in
        self.note_tasks = NoteTasks(self)
        self.annotations.on_saved = self.note_tasks.changed
        from .external_reviews import ExternalReviews
        self.external_reviews = ExternalReviews(self)
        from .golden import GoldenEditions
        self.golden = GoldenEditions(self)


class RestoredFonts(StaticFiles):
    """Use a bundled webfont only when it represents the library's exact retained face."""

    def __init__(self, directory, bundled):
        super().__init__(directory=directory)
        self.bundled = StaticFiles(directory=bundled, check_dir=False)

    def lookup_path(self, path):
        found = super().lookup_path(path)
        if found[1] is not None or path != "NotoSerifTibetan.woff2":
            return found
        retained, retained_stat = super().lookup_path("NotoSerifTibetan.ttf")
        original, original_stat = self.bundled.lookup_path("NotoSerifTibetan.ttf")
        if retained_stat and original_stat and retained_stat.st_size == original_stat.st_size:
            try:
                if Path(retained).read_bytes() == Path(original).read_bytes():
                    return self.bundled.lookup_path(path)
            except OSError:
                pass  # The browser can still try the library's TrueType route.
        return found


def compressed_static(directory, *, bundled_fonts=None):
    files = RestoredFonts(directory, bundled_fonts) if bundled_fonts else StaticFiles(directory=directory)
    return GZipMiddleware(files, compresslevel=4, exclude_content_types=("font/woff2",))


def create_app(directory: str | Path, *, allowed_hosts=None, allowed_origins=None, enable_workers=True) -> FastAPI:
    from .translation_workflow import StatusCache

    services = Services(directory)
    workflow_status = StatusCache(services)

    @asynccontextmanager
    async def lifecycle(_app):
        if enable_workers:
            services.pipeline.start()
            services.resource_worker.start()
            services.concordance.sources.start()
            services.backups.start()
            services.publication_tasks.start()
        try:
            yield
        finally:
            workflow_status.close()
            if enable_workers:
                await asyncio.gather(asyncio.to_thread(services.pipeline.stop), asyncio.to_thread(services.resource_worker.stop),
                                     asyncio.to_thread(services.concordance.sources.stop), asyncio.to_thread(services.backups.stop),
                                     asyncio.to_thread(services.publication_tasks.stop))

    app = FastAPI(title="Kanava", version=__version__, docs_url=None, redoc_url=None, lifespan=lifecycle)
    app.state.services = services
    w, r = services.workspace, services.workspace.repo
    from .completed_packages import routes as completed_routes
    completed_routes(app, services)
    from .external_review_api import routes as external_review_routes
    external_review_routes(app, services)
    from .golden_api import routes as golden_routes
    golden_routes(app, services)
    from .imported_acceptance import routes as imported_routes
    imported_routes(app, services)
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
        keys = request.scope.get("kanava.project_keys")
        if keys is None and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            _, keys = await request_keys(app, request)
        operation_token = OPERATION_PROJECT.set(partial(project_for_keys, keys=keys) if keys else None)
        actor_token = AUDIT_ACTOR.set(request.scope.get("kanava.actor") or ("agent" if request.headers.get("x-kanava-client") == "agent-cli" else "local-user"))
        credential_token = AUDIT_CREDENTIAL.set(request.scope.get("kanava.credential_id"))
        account_token = AUDIT_ACCOUNT.set(request.scope.get("kanava.account"))
        project_token = SHARED_PROJECT.set(request.scope.get("kanava.shared_project"))
        try:
            response = await call_next(request)
        finally:
            AUDIT_ACTOR.reset(actor_token)
            AUDIT_CREDENTIAL.reset(credential_token)
            AUDIT_ACCOUNT.reset(account_token)
            SHARED_PROJECT.reset(project_token)
            OPERATION_PROJECT.reset(operation_token)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers.setdefault("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        return response

    @app.exception_handler(KanavaError)
    async def domain_error(_request, exc):
        return JSONResponse(exc.payload(), status_code=exc.status)

    @app.exception_handler(ValidationError)
    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        result = {"code": "SCHEMA_INVALID", "message": "The request does not match the required contract.",
                  "diagnostics": [{"path": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in exc.errors()]}
        if isinstance(exc, RequestValidationError) and request.method == "POST" and request.url.path == "/api/concordance/query":
            representation = request.query_params.get("format", "full")
            await asyncio.to_thread(services.concordance.record_rejected_query, exc.body, representation, result)
        return JSONResponse(result, status_code=422)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": __version__, "revision": os.environ.get("KANAVA_REVISION"), "library": str(r.directory),
                "worker_running": bool(services.pipeline.thread and services.pipeline.thread.is_alive()), "worker_error": services.pipeline.worker_error}

    @app.get("/api/operations/{operation_id}")
    def operation_receipt(operation_id: str):
        with r.connection() as db:
            project = SHARED_PROJECT.get()
            if project and not project_for_keys(db, (('operations', operation_id),), {project: None}):
                return {"found": False, "result": None}
            row = db.execute("SELECT payload_hash,result_ref,created_at FROM operations WHERE idempotency_key=?", (operation_id,)).fetchone()
            if row is None:
                return {"found": False, "result": None}
            return {"found": True, "result": r.document(db, row["result_ref"]),
                    "payload_hash": row["payload_hash"], "created_at": row["created_at"]}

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

    @app.get("/api/projects")
    def projects():
        with r.connection() as db:
            return r.entities(db, "project")

    @app.post("/api/projects")
    def create_project(body: ProjectCreate, x_operation_id: str = Header()):
        return services.projects.create(body, x_operation_id)

    @app.post("/api/projects/policy-setup")
    def create_project_with_policy(body: ProjectPolicyImport, x_operation_id: str = Header()):
        return services.project_policy.create(body, x_operation_id)

    @app.get("/api/projects/{project_id}/start-context")
    def project_start_context(project_id: str):
        return services.project_policy.context(project_id)

    @app.post("/api/projects/{project_id}/start")
    def start_project_with_policy(project_id: str, body: ProjectPolicyStart, x_operation_id: str = Header()):
        return services.project_policy.start(project_id, body, x_operation_id)

    @app.get("/api/projects/{project_id}")
    def project(project_id: str, request: Request):
        with r.connection() as db:
            p, version = r.entity(db, project_id, Project, "project")
            editions = r.entities(db, "translation_edition", project_id)
            golden_versions = [row[0] for row in db.execute("""
                SELECT json_extract(data, '$.result.text_version_id') FROM entities
                WHERE kind='golden_preparation' AND json_extract(data, '$.project_id')=?
                  AND json_extract(data, '$.result.text_version_id') IS NOT NULL
            """, (project_id,))]
            return {"project": {**p.model_dump(), "entity_version": version},
                    "pipeline": services.projects.pipeline_settings(db, p),
                    "source_editions": r.entities(db, "source_edition", project_id),
                    "language_versions": r.entities(db, "language_version", project_id),
                    "editions": editions, **({"golden_versions": golden_versions} if golden_versions else {}),
                    **({"shared_by": owner} if (owner := request.scope.get("kanava.shared_owner")) else {})}

    @app.get("/api/projects/{project_id}/translation-workflow")
    def translation_workflow(project_id: str):
        return Response(workflow_status.read(project_id), media_type="application/json")

    @app.get("/api/projects/{project_id}/ready")
    def project_readiness(project_id: str):
        from .project_ready import check
        return check(services, project_id)

    @app.post("/api/projects/{project_id}/ready")
    def approve_project(project_id: str, body: ProjectReadyInput, x_operation_id: str = Header()):
        from .project_ready import approve
        return approve(services, project_id, body, x_operation_id)

    @app.put("/api/projects/{project_id}/ready-decisions")
    def record_signoff_decisions(project_id: str, body: ProjectSignoffDecisions):
        return services.pipeline.signoff.record(project_id, body)

    @app.get("/api/projects/{project_id}/pipeline")
    def project_pipeline(project_id: str):
        with r.connection() as db:
            project, _ = r.entity(db, project_id, Project, "project")
            return services.projects.pipeline_settings(db, project)

    @app.patch("/api/projects/{project_id}/pipeline")
    def update_project_pipeline(project_id: str, body: ProjectPipelineUpdate):
        return services.management.update_pipeline(project_id, body)

    @app.patch("/api/projects/{project_id}")
    def update_project(project_id: str, body: ProjectUpdate):
        with r.transaction() as db:
            p, _ = r.entity(db, project_id, Project, "project")
            if SHARED_PROJECT.get() and body.archived != p.archived:
                fail("PROJECT_OWNER_REQUIRED", "Only the owner can archive or restore the project.", 403)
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

    @app.post('/api/source-editions/{source_id}/drafts/open')
    def open_source_draft(source_id: str, body: SourceDraftOpen):
        return services.source_editing.open(source_id, body)

    @app.get('/api/projects/{project_id}/source-drafts')
    def source_drafts(project_id: str):
        return services.source_editing.list(project_id)

    @app.get('/api/source-drafts/{draft_id}')
    def source_draft(draft_id: str):
        return services.source_editing.get(draft_id)

    @app.put('/api/source-drafts/{draft_id}')
    def save_source_draft(draft_id: str, body: SourceDraftSave):
        return services.source_editing.save(draft_id, body)

    @app.get('/api/source-drafts/{draft_id}/index')
    def source_draft_index(draft_id: str):
        return services.source_editing.index(draft_id)

    @app.post('/api/source-drafts/{draft_id}/window')
    def source_draft_window(draft_id: str, body: ReadingWindow):
        return services.source_editing.window(draft_id, body)

    @app.get('/api/source-drafts/{draft_id}/position')
    def source_draft_position(draft_id: str):
        return services.source_editing.position(draft_id)

    @app.put('/api/source-drafts/{draft_id}/position')
    def save_source_draft_position(draft_id: str, body: ReadingPositionSave):
        return services.source_editing.position(draft_id, body)

    @app.get('/api/source-drafts/{draft_id}/preview')
    def preview_source_draft(draft_id: str, after: int = 0, limit: int = 60):
        return services.source_editing.preview(draft_id, after, limit)

    @app.post('/api/source-drafts/{draft_id}/finish')
    def finish_source_draft(draft_id: str, body: SourceDraftAction):
        return services.source_editing.finish(draft_id, body)

    @app.post('/api/source-drafts/{draft_id}/abandon')
    def abandon_source_draft(draft_id: str, body: SourceDraftAction):
        return services.source_editing.abandon(draft_id, body)

    @app.patch('/api/source-editions/{source_id}')
    def rename_source_edition(source_id: str, body: SourceEditionRename):
        return services.source_editing.rename(source_id, body)

    @app.get('/api/sources/{version_id}/lineage')
    def source_lineage(version_id: str, after: int | None = None, limit: int = 60):
        return services.source_editing.lineage(version_id, after, limit)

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
                sql += (f" AND (instr({source},?)>0 OR segment_id IN (SELECT heads.segment_id FROM heads JOIN revisions ON heads.record_id=revisions.id"
                        f" WHERE heads.edition_id=? AND instr({target},?)>0))")
                args += [needle, edition_id, needle]
            sql += " ORDER BY segment_id LIMIT ?"
            args.append(limit)
            rows = db.execute(sql, args).fetchall()
            total = db.execute("SELECT count(*) FROM segments WHERE text_version_id=?", (edition.text_version_id,)).fetchone()[0]
            result = []
            for row in rows:
                head = w.head(db, edition_id, row[0])
                draft = w.draft(db, edition_id, row[0])
                segment = json.loads(row[1])
                formatting, formatting_revision = r.setting(db, edition.text_version_id, f"formatting:{row[0]}", {"formatting": segment["initial_formatting"]})
                result.append({"segment": segment, "head": head, "draft": draft, "marks": draft["marks"] if draft else services.editor._retained_marks(db, head), "formatting": formatting["formatting"], "formatting_revision": formatting_revision})
            return {"rows": result, "total": total, "next_after": rows[-1][0] if len(rows) == limit else None}

    @app.get('/api/editions/{edition_id}/reading-index')
    def reading_index(edition_id: str, query: str = '', scope: str = 'all', status: str = 'all',
                      view: Literal['editor', 'reader'] | None = None, recovered_segment: int | None = None, items: bool = True):
        # The index already contains JSON values, even for its largest documents.
        if view:
            index, position, first_window = services.reading.opening(edition_id, query, scope, status, view, recovered_segment)
            return JSONResponse({**index, 'workspace_position': position, 'first_window': jsonable_encoder(first_window)})
        # Without items, only the counts: what the Contents rail reads again after a change (weak spots T6).
        return JSONResponse(services.reading.index(edition_id, query, scope, status, items=items))

    @app.get('/api/editions/{edition_id}/unresolved')
    def unresolved_passage(edition_id: str, after: int = 0, direction: int = 1, query: str = '',
                           scope: str = 'all', status: str = 'all', wrap: bool = False, include_index: bool = False):
        from .passages import Passages
        return Passages(services).unresolved(edition_id, after, direction, query, scope, status, wrap=wrap, include_index=include_index)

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

    @app.post("/api/editions/{edition_id}/segments/{segment_id}/fix")
    def fix_passage(edition_id: str, segment_id: int, body: PassageFixInput):
        return services.pipeline.fixes.request(edition_id, segment_id, body)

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

    @app.post("/api/policy-imports/sources")
    def inspect_policy_import(body: PolicyImportInput, x_operation_id: str = Header()):
        return services.policy_imports.inspect(body, x_operation_id)

    @app.post("/api/policy-imports/previews")
    def preview_policy_import(body: PolicyImportMapping, x_operation_id: str = Header()):
        return services.policy_imports.preview(body, x_operation_id)

    @app.get("/api/policy-imports/previews/{preview_id}/rows")
    def policy_import_rows(preview_id: str, after: int = 0, limit: int = 50):
        return services.policy_imports.rows(preview_id, after, limit)

    @app.get("/api/policy-imports/previews/{preview_id}/report")
    def policy_import_report(preview_id: str):
        document = services.policy_imports.report(preview_id)
        return Response(json.dumps(document, ensure_ascii=False, indent=2), media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="kanava-import-report.json"'})

    @app.post("/api/policy-imports/previews/{preview_id}/accept")
    def accept_policy_import(preview_id: str, body: PolicyImportAccept, x_operation_id: str = Header()):
        return services.policy_imports.accept(preview_id, body.acknowledge_findings, x_operation_id)

    @app.get("/api/editions/{edition_id}/policy-drafts")
    def policy_draft_list(edition_id: str, before: int = 0, limit: int = 30):
        return services.policy_drafts.list(edition_id, before, limit)

    @app.get("/api/policy-drafts/{draft_id}")
    def policy_draft(draft_id: str):
        return services.policy_drafts.get(draft_id)

    @app.put("/api/policy-drafts/{draft_id}")
    def save_policy_draft(draft_id: str, body: PolicyDraftSave, x_operation_id: str = Header()):
        return services.policy_drafts.save(draft_id, body, x_operation_id)

    @app.post("/api/policy-drafts/{draft_id}/apply")
    def apply_policy_draft(draft_id: str, body: PolicyDraftAction, x_operation_id: str = Header()):
        return services.policy_drafts.action(draft_id, body, x_operation_id, 'apply')

    @app.post("/api/policy-drafts/{draft_id}/discard")
    def discard_policy_draft(draft_id: str, body: PolicyDraftAction, x_operation_id: str = Header()):
        return services.policy_drafts.action(draft_id, body, x_operation_id, 'discard')

    @app.post("/api/policy-drafts/{draft_id}/copy")
    def copy_policy_draft(draft_id: str, body: PolicyDraftRecover, x_operation_id: str = Header()):
        return services.policy_drafts.action(draft_id, body, x_operation_id, 'copy')

    @app.post("/api/policy-drafts/{draft_id}/compare")
    def compare_policy_draft(draft_id: str, body: PolicyDraftAction, x_operation_id: str = Header()):
        return services.policy_drafts.compare(draft_id, body, x_operation_id)

    @app.post("/api/policy-drafts/{draft_id}/merge")
    def merge_policy_draft(draft_id: str, body: PolicyDraftMerge, x_operation_id: str = Header()):
        return services.policy_drafts.merge(draft_id, body, x_operation_id)

    @app.get("/api/policies")
    def policies(summary: bool = False):
        return services.policies.list(summary)

    @app.put("/api/policies/{policy_id}")
    def save_policy(policy_id: str, body: PolicyInput, x_operation_id: str = Header()):
        return services.policies.save(policy_id, body, x_operation_id)

    @app.get("/api/policies/{policy_id}/history")
    def policy_history(policy_id: str, before: int = 0, limit: int = 50):
        return services.policies.history(policy_id, before, limit)

    @app.get("/api/policies/{policy_id}/revisions/{revision}")
    def policy_revision(policy_id: str, revision: int):
        return services.policies.revision(policy_id, revision)

    @app.post("/api/policies/{policy_id}/restore")
    def restore_policy(policy_id: str, body: PolicyRestore, x_operation_id: str = Header()):
        return services.policies.restore(policy_id, body.revision, body.expected_revision, x_operation_id)

    @app.get("/api/policies/{policy_id}/usage")
    def policy_usage(policy_id: str):
        return services.policies.usage(policy_id)

    @app.put("/api/projects/{project_id}/shared-policies")
    def select_shared_policies(project_id: str, body: SharedPolicySelection, x_operation_id: str = Header()):
        return services.policies.select_shared(project_id, body.collection_ids, body.expected_version, x_operation_id)

    @app.get("/api/editions/{edition_id}/policy-context")
    def policy_context(edition_id: str, summary: bool = False):
        return services.policies.context(edition_id, summary)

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

    @app.get('/api/appearance/context')
    def appearance_context(project_id: str | None = None, view: str = 'editor'):
        return services.appearance.context(project_id, view)

    @app.put('/api/appearance/preferences')
    def appearance_save(body: AppearanceSave):
        return services.appearance.save(body)

    @app.post('/api/appearance/presets')
    def appearance_create_preset(body: AppearancePresetSave, x_operation_id: str = Header()):
        return services.appearance.save_preset(body, x_operation_id)

    @app.get('/api/appearance/presets/{preset_id}/export')
    def appearance_export_preset(preset_id: str):
        with r.connection() as db:
            value, _ = r.entity(db, preset_id, kind='appearance_preset')
            return AppearancePresetFile(name=value['name'], purpose=value['purpose'], preferences=value['preferences']).model_dump()

    @app.post('/api/appearance/presets/import')
    def appearance_import_preset(body: AppearancePresetImport, x_operation_id: str = Header()):
        document = body.document
        request = AppearancePresetSave(name=document.name, purpose=document.purpose, data=document.preferences, project_id=body.project_id)
        return services.appearance.save_preset(request, x_operation_id)

    @app.put('/api/appearance/presets/{preset_id}')
    def appearance_update_preset(preset_id: str, body: AppearancePresetSave, x_operation_id: str = Header()):
        return services.appearance.save_preset(body, x_operation_id, preset_id)

    @app.post('/api/appearance/presets/{preset_id}/apply')
    def appearance_apply_preset(preset_id: str, body: AppearancePresetApply):
        return services.appearance.apply_preset(preset_id, body)

    def model_settings(data):
        from .claude import connected
        return {**data, "claude_connected": connected(r)}

    @app.get("/api/settings/models")
    def models():
        with r.connection() as db:
            catalog, version = model_catalog.load(r, db)
        return model_settings(catalog.view(version))

    @app.put("/api/settings/models")
    def save_models(body: model_catalog.SaveModels):
        return model_settings(model_catalog.save(r, body))

    @app.post("/api/settings/models/refresh")
    def refresh_models(body: model_catalog.RefreshModels):
        return model_settings(model_catalog.refresh(w, body.expected_version))

    @app.get("/api/settings/ai-review")
    def ai_review_settings():
        from .antigravity_review import uses_antigravity

        with r.connection() as db:
            reviewer = model_catalog.resolve(r, db, "review")
        if reviewer.transport == "cli":
            return {"model": reviewer.model, "configured": True, "transport": "cli"}
        if reviewer.transport == "claude":
            from .claude import connected
            return {"model": reviewer.model, "configured": connected(r), "transport": "claude"}
        if uses_antigravity(r):
            with r.connection() as db:
                usage, _ = r.setting(db, "global", "antigravity_usage", {})
            return {"model": reviewer.model, "configured": True, "transport": "antigravity",
                    **({"usage": usage} if usage else {})}
        return GeminiReview(w).settings()

    @app.put("/api/settings/ai-review")
    def save_ai_review_settings(body: GeminiKeyInput):
        from .antigravity_review import uses_antigravity

        if uses_antigravity(r):
            fail("EXECUTION_FORBIDDEN", "AI review uses the managed Antigravity Google sign-in.")
        return GeminiReview(w).save_key(body.api_key.get_secret_value())

    @app.get("/api/settings/{scope}/{key}")
    def setting(scope: str, key: str):
        with r.connection() as db:
            data, version = r.setting(db, scope, key, {})
            if scope == "global" and key == "execution":
                data = model_catalog.resolve(r, db, "translation").model_dump()
            return {"data": data, "version": version}

    @app.put("/api/settings/{scope}/{key}")
    def save_setting(scope: str, key: str, body: SettingSave):
        data = body.data
        if key == 'reference_dictionaries':
            from .dictionary_access import save
            return save(services, scope, body)
        if key not in {"appearance", "execution", "shared_policies", "phonetic_exceptions", "view", "dictionary_preferences"}:
            fail("SCHEMA_INVALID", "This internal setting is only writable through its validated domain operation.")
        if key == "execution":
            if scope != "global":
                fail("SCHEMA_INVALID", "Execution settings use the global scope.")
            try:
                supplied = ExecutionProfile.model_validate(data)
            except ValueError:
                fail("SCHEMA_INVALID", "Invalid execution settings.", 422)
            with r.connection() as db:
                active = model_catalog.resolve(r, db, "translation")
                previous, _ = r.setting(db, "global", "execution", {})
            if any(field in data and getattr(supplied, field) != getattr(active, field)
                   for field in ("model", "reasoning", "transport")):
                fail("SCHEMA_INVALID", "Choose models and reasoning in Settings → Models.", 422)
            data = supplied.model_dump(exclude={"model", "reasoning"})
            if active.transport == "claude":
                data.update(transport="cli", executable=previous.get("executable", "codex"))
            if getattr(r, "hosted_root", None) and data["executable"] != "codex":
                fail("EXECUTION_FORBIDDEN", "Hosted execution uses the installed Codex CLI.", 403)
        elif key == "dictionary_preferences":
            if scope != 'global':
                fail('SCHEMA_INVALID', 'Dictionary preferences use the global scope.')
            data = DictionaryPreferences.model_validate(data).model_dump()
            with r.connection() as db:
                catalog = services.dictionaries.catalog(db)
                if data['selected_sources'] is not None and (len(data['selected_sources']) != len(set(data['selected_sources'])) or set(data['selected_sources']) - {entry.label for entry in catalog.entries}):
                    fail('SCHEMA_INVALID', 'Choose distinct sources from the current dictionary catalog.')
        elif key == "phonetic_exceptions":
            if not isinstance(data, list):
                fail("SCHEMA_INVALID", "Phonetic exceptions must be a list.")
            data = [PhoneticException.model_validate(item).model_dump() for item in data]
            with r.connection() as db:
                r.entity(db, scope, SourceEdition, "source_edition")
        elif key == "shared_policies":
            if not isinstance(data, list) or any(not isinstance(item, str) for item in data):
                fail("SCHEMA_INVALID", "Shared collection selection must be a list of collection IDs.")
            with r.connection() as db:
                r.entity(db, scope, Project, "project")
                for item in data:
                    policy, _ = r.entity(db, item, kind="policy")
                    if policy["scope"] != "global":
                        fail("POLICY_CONFLICT", "Only global collections can be shared across projects.")
        if key == "appearance":
            if not isinstance(data, dict):
                fail("SCHEMA_INVALID", "Appearance preferences must be an object.")
            return services.appearance.save(AppearanceSave(project_id=None if scope == "global" else scope, layer="global" if scope == "global" else "project", expected_version=body.expected_version, data=data))
        with r.transaction() as db:
            before = services.policies.review_context(db, "project", scope) if key == "shared_policies" else {}
            version = r.save_setting(db, scope, key, data, body.expected_version)
            if key == "execution":
                data = model_catalog.resolve(r, db, "translation").model_dump()
            if key == "shared_policies":
                services.pipeline.policy_changed(db, before)
            return {"data": data, "version": version}

    @app.get("/api/projects/{project_id}/jobs")
    def jobs(project_id: str):
        with r.connection() as db:
            return [dict(row) for row in db.execute("SELECT id,run_id,kind,state,error,created_at,updated_at FROM jobs WHERE project_id=? ORDER BY created_at DESC", (project_id,))]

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
        return {**result, "role": "translation", "provider": providers["translation"], "review_provider": providers["review"]}

    @app.get("/api/source-editions/{source_id}/phonetics")
    def phonetic_rows(source_id: str, after: int = 0, limit: int = 50):
        with r.connection() as db:
            source, _ = r.entity(db, source_id, SourceEdition, "source_edition")
            rows = db.execute("SELECT data FROM settings WHERE scope=? AND key LIKE 'phonetic:%' "
                "AND CAST(substr(key,10) AS INTEGER)>? ORDER BY CAST(substr(key,10) AS INTEGER) LIMIT ?",
                (source.active_text_version_id, after, max(1, min(limit, 200)))).fetchall()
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

    @app.get('/api/dictionaries')
    def dictionary_overview():
        return {**services.dictionaries.overview(), 'tasks': services.resource_worker.list(), 'worker_error': services.resource_worker.error}

    @app.get('/api/dictionaries/access')
    def dictionary_access(project_id: str | None = None):
        from .dictionary_access import overview
        return overview(services, project_id)

    @app.get('/api/dictionaries/lookup')
    def dictionary_lookup(q: str, mode: str = 'exact', sources: str | None = None, catalog_id: str | None = None, limit: int = 50, offset: int = 0, project_id: str | None = None):
        return services.dictionaries.search(q, mode=mode, sources=sources.split(',') if sources else [] if sources == '' else None,
                                           catalog_id=catalog_id, limit=limit, offset=offset, project_id=project_id)

    @app.post('/api/dictionaries/install')
    def dictionary_install(body: DictionaryInstall, x_operation_id: str = Header()):
        return services.resource_worker.enqueue('install', body.catalog_id, body.labels, x_operation_id)

    @app.post('/api/dictionaries/catalogs/{catalog_id}/select')
    def dictionary_catalog_select(catalog_id: str, body: DictionaryCatalogSelection):
        with r.transaction() as db:
            services.dictionaries.catalog(db, catalog_id)
            r.save_setting(db, 'global', 'dictionary_catalog', {'catalog_id': catalog_id}, body.expected_version)
        return {'catalog_id': catalog_id}

    @app.post('/api/dictionaries/refresh')
    def dictionary_catalog_refresh(x_operation_id: str = Header()):
        with r.connection() as db:
            catalog = services.dictionaries.catalog(db)
        return services.resource_worker.enqueue('refresh_catalog', catalog.catalog_id, [], x_operation_id)

    @app.post('/api/dictionaries/tasks/{task_id}/control')
    def dictionary_control(task_id: str, body: DictionaryTaskControl):
        return services.resource_worker.control(task_id, body.action)

    @app.post('/api/dictionaries/{label}/select')
    def dictionary_version_select(label: str, body: DictionarySelectVersion):
        with r.transaction() as db:
            services.dictionaries.select(db, body.catalog_id, label, body.resource_id, body.expected_version)
        return {'resource_id': body.resource_id}

    @app.post('/api/dictionaries/{label}/import')
    async def dictionary_import(label: str, request: Request, catalog_id: str, x_operation_id: str = Header(), x_kanava_filename: str = Header(default='import.csv')):
        path = services.dictionaries.files.temporary('.upload')
        try:
            count = 0
            with path.open('wb') as handle:
                async for chunk in request.stream():
                    count += len(chunk)
                    if count > MAX_DOWNLOAD:
                        fail('RESOURCE_TOO_LARGE', 'Dictionary import exceeds the 128 MiB compressed-file limit.')
                    await asyncio.to_thread(handle.write, chunk)
            raw_sha, _ = await asyncio.to_thread(services.dictionaries.files.put, path)
            return services.resource_worker.enqueue('import', catalog_id, [label], x_operation_id, raw_import_sha=raw_sha, filename=Path(unquote(x_kanava_filename)).name)
        finally:
            path.unlink(missing_ok=True)

    @app.post('/api/projects/{project_id}/publication-documents')
    def capture_publication(project_id: str, body: PublicationRequest, x_operation_id: str = Header()):
        return services.publications.capture(project_id, body, x_operation_id)

    @app.get('/api/publication-documents/{document_id}')
    def publication_document(document_id: str):
        with r.connection() as db:
            return r.load(db, document_id, PublicationDocument, 'publication_document')

    @app.post('/api/projects/{project_id}/publications')
    def render_publication(project_id: str, body: PublicationRender, x_operation_id: str = Header()):
        return services.publications.render(project_id, body, x_operation_id)

    @app.get('/api/projects/{project_id}/publications')
    def list_publications(project_id: str):
        return services.publications.list(project_id)

    @app.get('/api/projects/{project_id}/publication-history')
    def publication_history(project_id: str):
        return services.publications.history(project_id)

    @app.delete('/api/publications/{publication_id}')
    def delete_publication(publication_id: str, x_operation_id: str = Header()):
        return services.publications.delete(publication_id, x_operation_id)

    @app.post('/api/publications/{publication_id}/reader')
    def publish_to_reader(publication_id: str, body: ReaderPublicationRequest, x_operation_id: str = Header()):
        return services.publications.publish_to_reader(publication_id, body, x_operation_id)

    @app.get('/api/publications/{publication_id}/preview')
    def publication_preview(publication_id: str):
        content_ref, content = services.publications.saved_preview(publication_id)
        return Response(content, media_type='text/html', headers={
            'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; font-src data:; img-src data:; frame-ancestors 'self'; base-uri 'none'; form-action 'none'; sandbox allow-same-origin",
            'ETag': '"' + content_ref + '"',
        })

    @app.get('/api/publications/{publication_id}/outputs/{format_}')
    def publication_output(publication_id: str, format_: str):
        output, content = services.publications.output(publication_id, format_)
        extension = {'html': 'html', 'text': 'txt', 'markdown': 'md', 'docx': 'docx', 'pdf': 'pdf'}[output.format]
        return Response(content, media_type=output.media_type, headers={
            'Content-Disposition': f'attachment; filename="kanava-{output.content_ref[:16]}.{extension}"',
            'ETag': '"' + output.content_ref + '"',
        })

    @app.get('/api/backups')
    def backup_status():
        return services.backups.status()

    @app.put('/api/backups/preferences')
    def backup_preferences(body: SettingSave, x_operation_id: str | None = Header(None)):
        return services.backups.save_preferences(body.data, body.expected_version, x_operation_id)

    @app.post('/api/backups')
    def create_backup(x_operation_id: str = Header()):
        return services.backups.enqueue(x_operation_id)

    @app.post('/api/backups/{task_id}/retry')
    def retry_backup(task_id: str):
        return services.backups.retry(task_id)

    def backup_file(task_id: str):
        with services.backups.download(task_id) as path:
            yield path

    prepared_backup = Depends(backup_file)

    @app.get('/api/backups/{task_id}/download')
    def download_backup(path: Path = prepared_backup):
        return FileResponse(path, media_type='application/zip', filename=path.name)

    @app.post('/api/backups/import')
    async def upload_backup(request: Request):
        upload_id = identity('upload_')
        path = services.backups.incoming / (upload_id + '.partial')
        complete = path.with_suffix('.kanava')
        try:
            count = 0
            with path.open('xb') as handle:
                async for chunk in request.stream():
                    count += len(chunk)
                    if count > MAX_ARCHIVE:
                        fail('BACKUP_TOO_LARGE', 'The archive exceeds the 64 GiB input limit.')
                    await asyncio.to_thread(handle.write, chunk)
                await asyncio.to_thread(handle.flush)
                await asyncio.to_thread(os.fsync, handle.fileno())
            os.rename(path, complete)
            fsync_directory(complete.parent)
            return {'upload_id': upload_id, 'bytes': count}
        finally:
            path.unlink(missing_ok=True)

    @app.post('/api/backups/restore')
    def restore_backup(body: RestoreInput, x_operation_id: str = Header()):
        return services.backups.enqueue(x_operation_id, upload_id=body.upload_id, destination=body.destination)

    @app.get("/api/memory")
    def memory(q: str, approximate: bool = False, language: str | None = None, edition_id: str | None = None, limit: int = 30, offset: int = 0,
               per_passage: bool = False):
        return services.memory.search(q, approximate=approximate, language=language, edition_id=edition_id, limit=limit, offset=offset,
                                      per_passage=per_passage)

    @app.get("/api/concordance")
    def concordance_status():
        return services.concordance.status()

    @app.post("/api/concordance/query")
    def concordance_query(body: ConcordanceQuery, representation: Literal["full", "compact"] = Query("full", alias="format")):
        return services.concordance.query(body, representation=representation)

    @app.post("/api/projects/{project_id}/concordance/records")
    def register_concordance_source_records(project_id: str, body: ConcordanceSourceRecords):
        return services.concordance.register_source_records(project_id, body)

    @app.get("/api/concordance/history")
    def concordance_history(project_id: str | None = None, before: int | None = Query(None, ge=1),
                            limit: int = Query(20, ge=1, le=50)):
        return services.concordance.history(project_id, before, limit)

    @app.get("/api/concordance/sources")
    def concordance_sources(project_id: str | None = None):
        return {"shared": services.concordance.status(), "sources": services.concordance.sources.list(project_id)}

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
    def carry_forward_report(edition_id: str, after: int = 0, limit: int = 100,
                             outcome: Literal["carried", "translate", "kept"] | None = None):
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

    @app.get("/api/artifacts/{ref}")
    def artifact(ref: str):
        with r.connection() as db:
            row = db.execute("SELECT media_type FROM artifacts WHERE hash=?", (ref,)).fetchone()
            if not row:
                fail("ARTIFACT_MISSING", "The requested artifact is unavailable.", 404)
            from fastapi.responses import Response

            from .integrity import digest
            from .source_content import image_media
            raw = w.repo.content(db, ref)
            if digest(raw) != ref:
                fail("INTEGRITY_CHECK_FAILED", "The retained artifact failed its hash check.", 500)
            media = image_media(raw)
            return Response(raw, media_type=media or "application/octet-stream", headers={
                "Content-Disposition": "inline" if media else "attachment", "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox"})

    from .completion_api import register_completion_routes
    register_completion_routes(app, services)

    dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if (dist / "assets").is_dir():
        app.mount("/assets", compressed_static(dist / "assets"), name="assets")
    bundled_fonts = dist / "fonts"
    fonts = r.directory / "fonts" if (r.directory / "fonts" / "manifest.json").is_file() else bundled_fonts
    if fonts.is_dir():
        app.mount("/fonts", compressed_static(fonts, bundled_fonts=bundled_fonts if fonts != bundled_fonts else None), name="fonts")
    # The installable window (stage 6): its icons, its manifest, the service worker that explains a stopped
    # server, and the script that opens the page in its last theme. They live beside index.html.
    if (dist / "icons").is_dir():
        app.mount("/icons", StaticFiles(directory=dist / "icons"), name="icons")
    beside = {"manifest.webmanifest": "application/manifest+json", "sw.js": "text/javascript", "theme.js": "text/javascript"}

    @app.get("/{path:path}")
    def frontend(path: str):
        if path.startswith("api/"):
            fail("NOT_FOUND", "Unknown local endpoint.", 404)
        if path in beside and (dist / path).is_file():
            return FileResponse(dist / path, media_type=beside[path], headers={"Cache-Control": "no-cache"})
        if not (dist / "index.html").is_file():
            return JSONResponse({"message": "Build the interface with npm run build, or run npm run dev on port 4173."}, status_code=503)
        return FileResponse(dist / "index.html")

    app.state.api_routes = api_routes(app)
    return app
