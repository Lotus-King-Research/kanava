"""Strict additive routes for editorial workflows."""

from __future__ import annotations

from .completion_contracts import (
    AnnotationReattach,
    BibliographySave,
    EditionDuplicate,
    EditionUpdate,
    GuidelinePresetImport,
    GuidelinePresetSave,
    LanguageCreate,
    PhoneticCandidateAccept,
    PhoneticDraftCommit,
    PhoneticDraftRecover,
    PhoneticDraftSave,
    PhoneticExceptionsSave,
    PolicyCheckpointRecover,
    PresetDraftUse,
    ProjectManage,
    PublicationTaskControl,
    PublicationTaskCreate,
    TranslationIssueResolution,
    VariantDraft,
    WitnessSave,
    WorkspaceSave,
)
from .contracts import PublicationRequest
from .glossary_tables import TableSave
from .people import name_history
from .storage import SHARED_PROJECT


def register_completion_routes(app, services):
    from .translation_versions import register_routes as register_versions
    register_versions(app, services)
    from .note_api import register_note_routes
    register_note_routes(app, services)
    from .glossary_browser import register_routes
    register_routes(app, services)
    management, editorial = services.management, services.editorial

    @app.post('/api/editions/{edition_id}/segments/{segment_id}/translation-issues/resolve')
    def resolve_translation_issues(edition_id: str, segment_id: int, body: TranslationIssueResolution):
        return services.pipeline.fixes.resolve_issues(edition_id, segment_id, body)

    @app.get("/api/policies/{policy_id}/table")
    def glossary_table(policy_id: str):
        from .glossary_tables import read
        return read(services, policy_id)

    @app.patch("/api/policies/{policy_id}/table")
    def save_glossary_table(policy_id: str, body: TableSave):
        from .glossary_tables import save
        return save(services, policy_id, body)

    @app.get("/api/library")
    def library(query: str = "", offset: int = 0, limit: int = 40, order: str = "activity", show: str = "active"):
        from .library import browse
        return browse(services, query, offset, limit, order=order, show=show)

    @app.patch('/api/projects/{project_id}/management')
    def manage_project(project_id: str, body: ProjectManage):
        return management.update_project(project_id, body)

    @app.get('/api/editions/{edition_id}/summary')
    def edition_summary(edition_id: str):
        return management.edition_summary(edition_id)

    @app.patch('/api/editions/{edition_id}')
    def manage_edition(edition_id: str, body: EditionUpdate):
        return management.update_edition(edition_id, body)

    @app.post('/api/editions/{edition_id}/duplicate')
    def duplicate_edition(edition_id: str, body: EditionDuplicate):
        return management.duplicate(edition_id, body)

    @app.post('/api/projects/{project_id}/languages')
    def add_language(project_id: str, body: LanguageCreate):
        return management.language(project_id, body)

    @app.get('/api/projects/{project_id}/workspace')
    def workspace(project_id: str):
        return management.preferences(project_id)

    @app.put('/api/projects/{project_id}/workspace')
    def save_workspace(project_id: str, body: WorkspaceSave):
        return management.preferences(project_id, body)

    @app.get('/api/projects/{project_id}/sources/{version_id}/comparison')
    def compare_source(project_id: str, version_id: str, after: int = 0, limit: int = 40):
        return management.source_comparison(project_id, version_id, after, limit)

    @app.get('/api/projects/{project_id}/editorial/notes')
    def notes(project_id: str, kind: str | None = None, state: str | None = None,
              query: str = '', before: int = 0, limit: int = 40, segment_id: int | None = None):
        return editorial.notes(project_id, kind=kind, state=state, query=query,
                               before=before, limit=limit, segment_id=segment_id)

    @app.get('/api/projects/{project_id}/editorial/resources/{kind}')
    def resources(project_id: str, kind: str, before: int = 0, limit: int = 40):
        return editorial.resources(project_id, kind, before, limit)

    @app.put('/api/projects/{project_id}/bibliography/{reference_id}')
    def save_reference(project_id: str, reference_id: str, body: BibliographySave):
        return editorial.save_reference(project_id, reference_id, body)

    @app.put('/api/projects/{project_id}/witnesses/{witness_id}')
    def save_witness(project_id: str, witness_id: str, body: WitnessSave):
        return editorial.save_witness(project_id, witness_id, body)

    @app.get('/api/projects/{project_id}/editorial/{entity_id}/history')
    def history(project_id: str, entity_id: str, before: int = 0, limit: int = 30):
        return editorial.history(project_id, entity_id, before, limit)

    @app.post('/api/projects/{project_id}/annotations/{annotation_id}/reattach')
    def reattach(project_id: str, annotation_id: str, body: AnnotationReattach):
        return editorial.reattach(project_id, annotation_id, body)

    @app.post('/api/projects/{project_id}/annotations/{annotation_id}/variant-draft')
    def variant_draft(project_id: str, annotation_id: str, body: VariantDraft):
        return editorial.variant_draft(project_id, annotation_id, body)

    @app.get('/api/projects/{project_id}/search')
    def project_search(project_id: str, query: str, scope: str = 'all', after_key: str = '',
                       after_start: int = 0, generation: int | None = None, limit: int = 30,
                       text_version_id: str | None = None, translation_edition_id: str | None = None):
        return services.project_search.search(project_id, query, scope=scope, after_key=after_key,
            after_start=after_start, generation=generation, limit=limit,
            text_version_id=text_version_id, translation_edition_id=translation_edition_id)

    @app.get('/api/projects/{project_id}/editorial/notes/{annotation_id}')
    def get_note(project_id: str, annotation_id: str):
        return editorial.note(project_id, annotation_id)

    @app.post('/api/projects/{project_id}/publication-preview')
    def preview_publication(project_id: str, body: PublicationRequest, start: int = 0, limit: int = 30,
                            workbench_fonts: bool = False):
        # A shared project can retain different fonts from the viewing account's library.
        return services.publications.preview(project_id, body, start, limit,
                                             workbench_fonts=workbench_fonts and not SHARED_PROJECT.get())

    @app.post('/api/projects/{project_id}/publication-problems')
    def publication_problems(project_id: str, body: PublicationRequest):
        return services.publications.problems(project_id, body)

    @app.post('/api/projects/{project_id}/publication-tasks')
    def enqueue_publication(project_id: str, body: PublicationTaskCreate):
        return services.publication_tasks.enqueue(project_id, body)

    @app.get('/api/projects/{project_id}/publication-tasks')
    def publication_tasks(project_id: str, before: int = 0, limit: int = 30):
        return services.publication_tasks.list(project_id, before, limit)

    @app.get('/api/publication-tasks/{task_id}')
    def publication_task(task_id: str):
        return services.publication_tasks.get(task_id)

    @app.post('/api/publication-tasks/{task_id}/control')
    def control_publication(task_id: str, body: PublicationTaskControl):
        return services.publication_tasks.control(task_id, body)

    @app.get('/api/guideline-presets')
    def guideline_presets(before: int = 0, limit: int = 30):
        return services.policy_extras.presets(before, limit)

    @app.put('/api/guideline-presets/{preset_id}')
    def save_guideline_preset(preset_id: str, body: GuidelinePresetSave):
        return services.policy_extras.save_preset(preset_id, body)

    @app.post('/api/policy-drafts/{draft_id}/preset-use')
    def use_guideline_preset(draft_id: str, body: PresetDraftUse):
        return services.policy_extras.preset_use(draft_id, body)

    @app.get('/api/editions/{edition_id}/policy-recovery-history')
    def policy_recovery_history(edition_id: str, before: int = 0, limit: int = 30):
        return services.policy_extras.history_list(edition_id, before, limit)

    @app.get('/api/policy-drafts/{draft_id}/checkpoints')
    def policy_checkpoints(draft_id: str, before: int = 0, limit: int = 30):
        return services.policy_extras.checkpoints(draft_id, before, limit)

    @app.get('/api/policy-drafts/{draft_id}/checkpoints/{record_id}')
    def policy_checkpoint(draft_id: str, record_id: str):
        return services.policy_extras.checkpoint(draft_id, record_id)

    @app.post('/api/policy-drafts/{draft_id}/recover-checkpoint')
    def recover_policy_checkpoint(draft_id: str, body: PolicyCheckpointRecover):
        return services.policy_extras.recover(draft_id, body)

    @app.post('/api/guideline-presets/import')
    def import_guideline_preset(body: GuidelinePresetImport):
        return services.policy_extras.import_preset(body)

    @app.get('/api/sources/{version_id}/segments/{segment_id}')
    def source_passage(version_id: str, segment_id: int):
        with services.workspace.repo.connection() as db:
            return services.workspace.segment(db, version_id, segment_id)

    @app.get('/api/policies/{policy_id}/impact-page')
    def policy_impact_page(policy_id: str, expected_revision: int, after_edition: str = '', after_segment: int = 0, limit: int = 40):
        return services.policy_extras.impact_page(policy_id, expected_revision, after_edition, after_segment, limit)

    @app.get('/api/source-editions/{source_id}/phonetics/{segment_id}/editor')
    def phonetic_editor(source_id: str, segment_id: int, text_version_id: str, client_id: str, before: int = 0, limit: int = 20, candidate_before: int = 0):
        return services.phonetic_editing.state(source_id, segment_id, text_version_id, client_id, before, limit, candidate_before)

    @app.put('/api/source-editions/{source_id}/phonetics/{segment_id}/draft')
    def save_phonetic_draft(source_id: str, segment_id: int, body: PhoneticDraftSave):
        return services.phonetic_editing.save(source_id, segment_id, body)

    @app.post('/api/source-editions/{source_id}/phonetics/{segment_id}/draft/accept')
    def accept_phonetic_draft(source_id: str, segment_id: int, body: PhoneticDraftCommit):
        return services.phonetic_editing.commit(source_id, segment_id, body)

    @app.post('/api/source-editions/{source_id}/phonetics/{segment_id}/draft/recover')
    def recover_phonetic_draft(source_id: str, segment_id: int, body: PhoneticDraftRecover):
        return services.phonetic_editing.recover(source_id, segment_id, body)

    @app.get('/api/phonetic-drafts/{draft_id}')
    def get_phonetic_draft(draft_id: str):
        return services.phonetic_editing.draft(draft_id)

    @app.post('/api/source-editions/{source_id}/phonetics/{segment_id}/candidates/accept')
    def accept_phonetic_candidate(source_id: str, segment_id: int, body: PhoneticCandidateAccept):
        return services.phonetic_editing.accept_candidate(source_id, segment_id, body)

    @app.get('/api/source-editions/{source_id}/phonetic-exceptions')
    def phonetic_exceptions(source_id: str, text_version_id: str):
        return services.phonetic_editing.exceptions(source_id, text_version_id)

    @app.put('/api/source-editions/{source_id}/phonetic-exceptions')
    def save_phonetic_exceptions(source_id: str, body: PhoneticExceptionsSave):
        return services.phonetic_editing.exceptions(source_id, body.text_version_id, body)

    from .history_pages import HistoryPages
    histories = HistoryPages(services)

    @app.get('/api/projects/{project_id}/jobs-page')
    def job_history_page(project_id: str, before: int = 0, limit: int = 30, kind: str | None = None):
        return histories.jobs(project_id, before, limit, kind)

    @app.get('/api/projects/{project_id}/token-usage')
    def token_usage(project_id: str, offset: int = 0, limit: int = 50):
        from .token_usage import ledger
        histories.bounds(offset, limit)
        return ledger(services.workspace.repo, project_id, offset, limit)

    @app.get('/api/library/token-usage')
    def library_token_usage(offset: int = 0, limit: int = 50):
        from .token_usage import ledger
        histories.bounds(offset, limit)
        return ledger(services.workspace.repo, None, offset, limit)

    from . import desk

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
        # Waiting for you across every text (coherence review W4); the Library's band and agents read the same list.
        return desk.waiting(services)

    @app.get('/api/projects/{project_id}/place')
    def project_place(project_id: str):
        return desk.place(services, project_id)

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
