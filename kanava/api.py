"""Loopback HTTP application. The GUI calls local domain services, never a model API."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from . import __version__
from .annotations import Annotations
from .appearance_settings import PERSONAL_LAYERS, AppearanceSettings
from .backups import Backups
from .carry_forward import CarryForward
from .completed_packages import routes as completed_routes
from .completion_api import register_completion_routes
from .concordance import Concordance
from .dictionaries import Dictionaries
from .domain import Workspace
from .editing import Editor
from .editorial import Editorial
from .errors import KanavaError
from .external_review_api import routes as external_review_routes
from .external_reviews import ExternalReviews
from .golden import GoldenEditions
from .golden_api import routes as golden_routes
from .imported_acceptance import ImportedAcceptance
from .imported_acceptance import routes as imported_routes
from .management import Management
from .memory import Memory
from .note_tasks import NoteTasks
from .note_threads import NoteThreads
from .passage_changes import PassageChanges
from .passage_moves import PassageMoves
from .phonetic_editing import PhoneticEditing
from .pipeline import Pipeline
from .policies import Policies
from .policy_drafts import PolicyDrafts
from .policy_extras import PolicyExtras
from .policy_imports import PolicyImports
from .project_access import api_routes, project_for_keys, request_keys
from .project_policy import ProjectPolicy
from .project_search import ProjectSearch
from .projects import Projects
from .provider_sign_in import ProviderSignIns
from .publication_tasks import PublicationTasks
from .publications import Publications
from .reading import Reading
from .research import Research
from .resource_worker import ResourceWorker
from .routes import (
    appearance,
    backups,
    dictionaries,
    editorial,
    jobs,
    passages,
    phonetics,
    policies,
    projects,
    publications,
    research,
    settings,
    sources,
    system,
)
from .routes.static import RestoredFonts as RestoredFonts
from .routes.static import compressed_static as compressed_static
from .routes.static import register_frontend_routes
from .source_editing import SourceEditing
from .source_tokenization import prepare_tokenizer
from .storage import (
    AUDIT_ACCOUNT,
    AUDIT_ACTOR,
    AUDIT_CREDENTIAL,
    OPERATION_PROJECT,
    SHARED_PROJECT,
    WRITE_GUARD,
    Repository,
)
from .translation import Translations
from .translation_workflow import StatusCache


class Services:
    def __init__(self, directory):
        self.workspace = Workspace(Repository(directory))
        self.projects = Projects(self.workspace)
        self.project_policy = ProjectPolicy(self)
        self.source_editing = SourceEditing(self.projects)
        self.policies = Policies(self.workspace)
        self.policy_imports = PolicyImports(self)
        self.policy_drafts = PolicyDrafts(self)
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
        self.sign_ins = ProviderSignIns(self.workspace, self.pipeline.provider_connected)
        self.imported_acceptance = ImportedAcceptance(self)
        self.editor.ensure_words = lambda db, version_id, segment_id: self.projects.ensure_words(
            version_id, segment_id, db=db
        )
        self.editor.on_committed = self.pipeline.queue_review
        self.editor.review_offer = self.pipeline.review_offer
        self.editor.on_reviewed = self.pipeline.fixes.review_created
        self.editor.fix_status = self.pipeline.fixes.status
        self.policies.on_changed = self.pipeline.policy_changed
        self.carry_forward = CarryForward(self)
        self.source_editing.carry_forward = self.carry_forward
        self.editor.memory_status = self.carry_forward.passage
        self.editor.trail = self.carry_forward.trail
        self.memory.continued = self.carry_forward.continued
        self.phonetics = self.pipeline.phonetics
        self.phonetic_editing = PhoneticEditing(self)
        self.backups = Backups(self.workspace)
        self.appearance = AppearanceSettings(self.workspace)
        self.publications = Publications(self)
        self.publication_tasks = PublicationTasks(self)
        self.reading = Reading(self)
        self.editorial = Editorial(self)
        self.management = Management(self)
        self.project_search = ProjectSearch(self)
        self.note_threads = NoteThreads(self)
        self.editor.settle_notes = self.note_threads.settle_point_in
        self.note_tasks = NoteTasks(self)
        self.passage_moves = PassageMoves(self)
        self.source_editing.passage_moves = self.passage_moves
        self.passage_changes = PassageChanges(self)
        self.annotations.on_saved = self.passage_changes.note_saved
        self.external_reviews = ExternalReviews(self)
        self.golden = GoldenEditions(self)


def create_app(
    directory: str | Path, *, allowed_hosts=None, allowed_origins=None, enable_workers=True
) -> FastAPI:
    services = Services(directory)
    workflow_status = StatusCache(services)

    @asynccontextmanager
    async def lifecycle(_app):
        await asyncio.to_thread(prepare_tokenizer)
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
            await asyncio.to_thread(services.sign_ins.close)
            if enable_workers:
                await asyncio.gather(
                    asyncio.to_thread(services.pipeline.stop),
                    asyncio.to_thread(services.resource_worker.stop),
                    asyncio.to_thread(services.concordance.sources.stop),
                    asyncio.to_thread(services.backups.stop),
                    asyncio.to_thread(services.publication_tasks.stop),
                )

    app = FastAPI(title="Kanava", version=__version__, docs_url=None, redoc_url=None, lifespan=lifecycle)
    app.state.services = services

    completed_routes(app, services)
    external_review_routes(app, services)
    golden_routes(app, services)
    imported_routes(app, services)

    hosts = set(allowed_hosts or ["127.0.0.1", "localhost", "::1"])
    origins = set(
        allowed_origins
        or [
            "http://127.0.0.1:8743",
            "http://localhost:8743",
            "http://127.0.0.1:4173",
            "http://localhost:4173",
        ]
    )

    @app.middleware("http")
    async def local_boundary(request: Request, call_next):
        if request.url.hostname not in hosts:
            return JSONResponse(
                {"code": "HOST_FORBIDDEN", "message": "Kanava serves this computer only."}, status_code=403
            )
        origin = request.headers.get("origin")
        if origin and origin not in origins:
            return JSONResponse(
                {"code": "ORIGIN_FORBIDDEN", "message": "This origin cannot access the local library."},
                status_code=403,
            )
        if request.method not in {"GET", "HEAD", "OPTIONS"} and not request.headers.get("x-kanava-client"):
            return JSONResponse(
                {"code": "CLIENT_HEADER_REQUIRED", "message": "A local client identity is required."},
                status_code=403,
            )
        keys = request.scope.get("kanava.project_keys")
        if keys is None and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            _, keys = await request_keys(app, request)
        operation_token = OPERATION_PROJECT.set(partial(project_for_keys, keys=keys) if keys else None)
        actor_token = AUDIT_ACTOR.set(
            request.scope.get("kanava.actor")
            or ("agent" if request.headers.get("x-kanava-client") == "agent-cli" else "local-user")
        )
        credential_token = AUDIT_CREDENTIAL.set(request.scope.get("kanava.credential_id"))
        account_token = AUDIT_ACCOUNT.set(request.scope.get("kanava.account"))
        project_token = SHARED_PROJECT.set(request.scope.get("kanava.shared_project"))
        appearance_token = PERSONAL_LAYERS.set(request.scope.get("kanava.personal_appearance"))
        writes = keys and request.method in {"POST", "PUT", "PATCH", "DELETE"}
        guard_token = WRITE_GUARD.set(services.passage_changes.write_guard(keys) if writes else None)
        try:
            response = await call_next(request)
        finally:
            AUDIT_ACTOR.reset(actor_token)
            AUDIT_CREDENTIAL.reset(credential_token)
            AUDIT_ACCOUNT.reset(account_token)
            SHARED_PROJECT.reset(project_token)
            OPERATION_PROJECT.reset(operation_token)
            PERSONAL_LAYERS.reset(appearance_token)
            WRITE_GUARD.reset(guard_token)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers.setdefault(
            "Content-Security-Policy",
            (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:;"
                " media-src 'self' blob:;"
                " connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
            ),
        )
        return response

    @app.exception_handler(KanavaError)
    async def domain_error(_request, exc):
        return JSONResponse(exc.payload(), status_code=exc.status)

    @app.exception_handler(ValidationError)
    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        result = {
            "code": "SCHEMA_INVALID",
            "message": "The request does not match the required contract.",
            "diagnostics": [
                {"path": ".".join(map(str, e["loc"])), "message": e["msg"]} for e in exc.errors()
            ],
        }
        if (
            isinstance(exc, RequestValidationError)
            and request.method == "POST"
            and request.url.path == "/api/concordance/query"
        ):
            representation = request.query_params.get("format", "full")
            await asyncio.to_thread(
                services.concordance.record_rejected_query, exc.body, representation, result
            )
        return JSONResponse(result, status_code=422)

    system.register_system_routes(app, services)
    projects.register_project_routes(app, services, workflow_status)
    sources.register_source_routes(app, services)
    passages.register_passage_routes(app, services)
    policies.register_policy_routes(app, services)
    editorial.register_annotation_routes(app, services)
    appearance.register_appearance_routes(app, services)
    settings.register_settings_routes(app, services)
    jobs.register_job_routes(app, services)
    phonetics.register_phonetic_routes(app, services)
    dictionaries.register_dictionary_routes(app, services)
    publications.register_publication_routes(app, services)
    backups.register_backup_routes(app, services)
    research.register_research_routes(app, services)
    system.register_artifact_routes(app, services)
    register_completion_routes(app, services)
    register_frontend_routes(app, services.workspace.repo.directory)

    # Hosted dispatch matches against the complete native route table in registration order.
    app.state.api_routes = api_routes(app)
    return app
