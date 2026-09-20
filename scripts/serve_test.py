"""Isolated browser-test server. Fixture translations are never added to a user's library."""
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from kanava.api import create_app
from kanava.contracts import (
    ExecutionRecord,
    ModelRequest,
    ProjectCreate,
    ResearchResponse,
    SegmentProposal,
    TranslationResponse,
)
from kanava.storage import identity, now


def seed(services, title="Typography and editing fixture", operation_id="fixture-import", uncertainty=False):
    r = services.workspace.repo
    source = "བོད་ ཡིག།"
    project = services.projects.create(ProjectCreate(title=title, author="Browser acceptance fixture", text='\n\n'.join([source] * 4)), operation_id)
    version_id = project["source_edition"]["active_text_version_id"]
    with r.transaction() as db:
        provenance = r.artifact(db, {"schema_version": 1, "actor": "browser-test fixture"})
    services.projects.segment(version_id, [SegmentProposal(text=source, type="prose", formatting="body", list_item_id=None,
                                                        boundary_uncertain=False, boundary_reason=None) for _ in range(4)], provenance)
    for segment_id in range(1, 5):
        services.projects.tokenize(version_id, segment_id, ["བོད་", "ཡིག", "།"], provenance)
        request = services.translations.prepare([e["translation_edition_id"] for e in project["editions"]], segment_id, f"{operation_id}-req-{segment_id}")
        text = "Tibetan text."
        response = TranslationResponse.model_validate({"request_id": request.request_id, "text_version_id": version_id,
                    "target_segment_id": segment_id, "source_token_snapshot_id": request.source_token_snapshot_id,
                    "outputs": [{"translation_edition_id": e.translation_edition_id, "target_language": e.target_language,
                                 "target_text": text, "translation_issues": ([{"code": "ambiguous_reading", "source_token_ids": [1], "note": "Retained source uncertainty from the initial translation fixture."}] if uncertainty and segment_id == 1 else []), "alignment": [
                                     {"source_token_ids": [1, 3, 4], "target_spans": [{"start": 0, "end": len(text)}], "kind": "lexical", "reason": None,
                                      "transliteration_tag": None, "transliteration_profile_ref": None}]} for e in request.edition_targets]})
        with r.transaction() as db:
            response_ref, empty = r.artifact(db, response), r.artifact(db, b'')
            execution = ExecutionRecord(attempt_id=identity('fixture_'), request_id=request.request_id, operation='translation', transport='fixture',
                execution_profile_ref=request.execution_profile_ref, prompt_ref=request.prompt_snapshot_ref,
                response_schema_ref=r.artifact(db, TranslationResponse.model_json_schema()), stdout_ref=response_ref, stderr_ref=empty,
                response_ref=response_ref, command=[], requested_model='test fixture', requested_reasoning='fixture', effective_model=None,
                effective_reasoning=None, context_verified=True, context_evidence='Isolated browser-test fixture, no claim of model execution.',
                exit_code=0, status='completed', started_at=now(), completed_at=now())
            r.record(db, execution.attempt_id, 'execution', execution)
        services.translations.commit(request.request_id, execution.attempt_id, response)
    return project


if __name__ == '__main__':
    with TemporaryDirectory(prefix='kanava-browser-test-') as temp:
        app = create_app(Path(temp) / "library", enable_workers=False, allowed_origins=['http://127.0.0.1:8754'])
        seed(app.state.services)

        @app.post('/__test/annotations/run')
        def run_annotation_fixture():
            from kanava.pipeline import Pipeline
            from scripts.annotation_fixture import NoteCli
            return {'processed': Pipeline(app.state.services, NoteCli(app.state.services)).run_next()}

        @app.post('/__test/appearance/project')
        def create_appearance_fixture(unique: bool = False):
            s = app.state.services
            title = identity('Position recovery fixture ') if unique else 'Appearance acceptance fixture'
            operation_id = identity('appearance-fixture_') if unique else 'appearance-fixture'
            p = s.projects.create(ProjectCreate(title=title, text='\n\n'.join(['ཆོས་ཀྱི་དབྱིངས།'] * 30)), operation_id)
            with s.workspace.repo.transaction() as db:
                ref = s.workspace.repo.artifact(db, {'schema_version': 1, 'actor': 'appearance browser fixture'})
            version = p['source_edition']['active_text_version_id']
            if not s.workspace.repo.path.exists():
                raise RuntimeError('Fixture database unavailable')
            with s.workspace.repo.connection() as db:
                segmented = db.execute('SELECT 1 FROM manifests WHERE text_version_id=?', (version,)).fetchone()
            if not segmented:
                s.projects.segment(version, [SegmentProposal(text='ཆོས་ཀྱི་དབྱིངས།', type='prose', formatting='body', list_item_id=None, boundary_uncertain=False, boundary_reason=None)] * 30, ref)
                for segment in range(1,31):
                    s.projects.tokenize(version, segment, ['ཆོས་','ཀྱི་','དབྱིངས','།'],ref)
            return p

        @app.post('/__test/context/overflow')
        def create_context_overflow_fixture():
            from scripts.acceptance_fixtures import context_overflow
            return context_overflow(app.state.services)

        @app.post('/__test/typography/boundaries')
        def create_typography_boundary_fixture():
            from scripts.acceptance_fixtures import typography_fixture
            return typography_fixture(app.state.services)

        @app.post('/__test/alignment/project')
        def create_alignment_fixture():
            return seed(app.state.services, identity('Alignment fixture '), identity('alignment-fixture_'))

        @app.post('/__test/search/uncertain')
        def create_uncertain_search_fixture():
            return seed(app.state.services, identity('Uncertainty fixture '), identity('uncertainty-fixture_'), uncertainty=True)

        @app.post('/__test/source/project')
        def create_source_fixture():
            s = app.state.services
            source = ['བོད་ ཡིག།', 'ཆོས་ཀྱི་དབྱིངས།']
            p = s.projects.create(ProjectCreate(title=identity('Source fixture '), text='\n\n'.join(source)), identity('source-fixture_'))
            with s.workspace.repo.transaction() as db:
                ref = s.workspace.repo.artifact(db, {'schema_version': 1, 'actor': 'source browser fixture; no model output'})
            s.projects.segment(p['source_edition']['active_text_version_id'], [SegmentProposal(text=text, type='prose', formatting='body', list_item_id=None, boundary_uncertain=False, boundary_reason=None) for text in source], ref)
            return p

        @app.post('/__test/reader/scale')
        def create_scale_fixture():
            from scale_fixture import seed_scale
            return seed_scale(app.state.services)

        @app.post('/__test/reader/segment/{project_id}/{version_id}')
        def segment_waiting_reader(project_id: str, version_id: str):
            s = app.state.services
            with s.workspace.repo.transaction() as db:
                text = s.workspace.version(db, version_id).source_text
                ref = s.workspace.repo.artifact(db, {'schema_version': 1, 'actor': 'synthetic segmentation arrival; no model output'})
            s.projects.segment(version_id, [SegmentProposal(text=text, type='prose', formatting='body', list_item_id=None, boundary_uncertain=False, boundary_reason=None)], ref)
            with s.workspace.repo.transaction() as db:
                db.execute("UPDATE jobs SET state='completed',updated_at=? WHERE project_id=?", (now(), project_id))
            return {'segmented': True}

        @app.post('/__test/backups/run')
        def run_backup_fixture():
            return {'ran': app.state.services.backups.run_next()}

        @app.post('/__test/restored/{task_id}')
        def inspect_restored_fixture(task_id: str):
            from kanava.api import Services
            task = next(t for t in app.state.services.backups.list() if t['task_id'] == task_id)
            restored = Services(task['destination'])
            with restored.workspace.repo.connection() as db:
                return {'projects': restored.workspace.repo.entities(db, 'project'),
                        'drafts': [dict(r) for r in db.execute('SELECT edition_id,segment_id,data FROM drafts')],
                        'jobs': [dict(r) for r in db.execute('SELECT state FROM jobs')]}

        @app.post('/__test/resources/run')
        def run_resource_fixture():
            return {'ran': app.state.services.resource_worker.run_next()}

        @app.post('/__test/alignment/complete/{request_id}')
        def complete_alignment_fixture(request_id: str):
            from kanava.contracts import AlignmentResponse
            services = app.state.services
            r = services.workspace.repo
            request = services.realignment.model_request(request_id)
            with r.transaction() as db:
                context = r.document(db, request.context_ref)
                item = context['binding']
                value = AlignmentResponse(request_id=request_id, translation_edition_id=item['translation_edition_id'],
                    text_version_id=item['text_version_id'], segment_id=item['segment_id'], source_token_snapshot_id=item['base']['source_snapshot_id'],
                    target_text_sha256=item['base']['text_sha256'], alignment=[{'source_token_ids':[t['token_id'] for t in context['source_tokens']['tokens'] if t['kind']!='whitespace'],
                    'target_token_ids':[t['token_id'] for t in context['target_tokens'] if t['kind']!='whitespace'], 'kind':'lexical',
                    'reason':None, 'transliteration_tag':None, 'transliteration_profile_ref':None}], reason='Browser fixture mapping; not live AI.', uncertainty=['Human semantic review remains required.'])
                response_ref = r.artifact(db, value)
                execution = ExecutionRecord(attempt_id=identity('fixture_'), request_id=request_id, operation='alignment', transport='fixture',
                    execution_profile_ref=request.execution_profile_ref, prompt_ref=r.artifact(db,context), response_schema_ref=request.response_schema_ref,
                    stdout_ref=response_ref, stderr_ref=r.artifact(db,b''), response_ref=response_ref, command=[], requested_model='fixture',
                    requested_reasoning='fixture', effective_model=None, effective_reasoning=None, context_verified=True,
                    context_evidence='Isolated browser fixture, not live AI.', exit_code=0, status='completed', started_at=now(), completed_at=now())
                r.record(db,execution.attempt_id,'execution',execution)
            result = services.realignment.commit(request_id,value,execution)
            with r.transaction() as db:
                db.execute("UPDATE jobs SET state='completed' WHERE id=?",(item['job_id'],))
            return result

        @app.post('/__test/review/{edition_id}/{segment_id}')
        def complete_review_fixture(edition_id: str, segment_id: int):
            from kanava.contracts import ExecutionProfile, PairRevision, ReviewResponse
            services = app.state.services
            r = services.workspace.repo
            with r.transaction() as db:
                pair = PairRevision.model_validate(services.workspace.head(db, edition_id, segment_id))
                draft = services.workspace.draft(db, edition_id, segment_id)
                value = ReviewResponse.model_validate({'outcome': 'changes_requested', 'findings': [{
                    'code': 'fixture_word_choice', 'note': 'Review the proposed wording in this retained fixture.',
                    'source_token_ids': [1], 'target_spans': [{'start': 0, 'end': 7}], 'suggestion': 'Written Tibetan'}]})
                request = ModelRequest(request_id=identity('fixture_request_'), operation='review', project_id=pair.project_id,
                    text_version_id=pair.text_version_id, segment_id=segment_id,
                    context_ref=r.artifact(db, {'pair': pair.model_dump(), 'policy': services.policies.effective(db, services.workspace.edition(db, edition_id)), 'target_base': {'draft_sequence': draft['sequence'] if draft else 0}}),
                    instructions_ref=r.artifact(db, {'fixture': 'Synthetic review for browser tests; no model call'}),
                    execution_profile_ref=r.artifact(db, ExecutionProfile()), response_schema_ref=r.artifact(db, ReviewResponse.model_json_schema()), created_at=now())
                r.record(db, request.request_id, 'model_request', request)
                ref = r.artifact(db, value)
                execution = ExecutionRecord(attempt_id=identity('fixture_'), request_id=request.request_id, operation='review',
                    transport='fixture', execution_profile_ref=request.execution_profile_ref, prompt_ref=request.context_ref,
                    response_schema_ref=request.response_schema_ref, stdout_ref=ref, stderr_ref=r.artifact(db, b''), response_ref=ref,
                    command=[], requested_model='fixture', requested_reasoning='fixture', effective_model=None, effective_reasoning=None,
                    context_verified=True, context_evidence='Synthetic retained review; not live AI.', exit_code=0, status='completed', started_at=now(), completed_at=now())
                execution_ref = r.record(db, execution.attempt_id, 'execution', execution)
            return services.editor.review(pair.pair_revision_id, value, 'ai', execution_ref,
                proposals=services.pipeline.review_proposals(pair, value, execution))

        @app.post('/__test/research/complete/{request_id}')
        def complete_research_fixture(request_id: str):
            services = app.state.services
            r = services.workspace.repo
            with r.transaction() as db:
                request = r.load(db, request_id, ModelRequest, 'model_request')
                context = r.document(db, request.context_ref)
                span = context['allowed_target_spans'][0]
                value = ResearchResponse.model_validate({'title': 'Browser research fixture', 'sections': [{'heading': 'Rendering',
                    'text': 'This fixture demonstrates selection-bound suggestions. It is not live AI output.', 'reference_ids': []}],
                    'alternatives': [], 'uncertainty': [], 'proposals': [{'start': span['start'], 'end': span['end'],
                        'old_text': context['target_base']['text'][span['start']:span['end']], 'new_text': 'Tibetan writing.', 'reason': 'Browser acceptance fixture.'}]})
                response_ref = r.artifact(db, value)
                execution = ExecutionRecord(attempt_id=identity('fixture_'), request_id=request_id, operation='research', transport='fixture',
                    execution_profile_ref=request.execution_profile_ref, prompt_ref=r.artifact(db,context), response_schema_ref=request.response_schema_ref,
                    stdout_ref=response_ref, stderr_ref=r.artifact(db,b''), response_ref=response_ref, command=[], requested_model='fixture',
                    requested_reasoning='fixture', effective_model=None, effective_reasoning=None, context_verified=True,
                    context_evidence='Isolated browser fixture, not live AI.', exit_code=0, status='completed', started_at=now(), completed_at=now())
                r.record(db,execution.attempt_id,'execution',execution)
            result = services.research.commit(request_id,value,execution)
            with r.transaction() as db:
                row,_ = r.entity(db,request_id,kind='research_request')
                db.execute("UPDATE jobs SET state='completed' WHERE id=?",(row['job_id'],))
            return result

        @app.post('/__test/history/project')
        def history_fixture():
            services = app.state.services
            project = seed(services, title=identity('Bounded history fixture '), operation_id=identity('history-fixture_'))
            pid = project['project']['project_id']
            with services.workspace.repo.transaction() as db:
                for index in range(65):
                    job_id, run_id = identity('fixture_job_'), identity('fixture_run_')
                    run = {'schema_version': 1, 'current_stage': 'retained_fixture', 'current_segment': 1,
                        'total_segments': 1, 'completed_segments': 1, 'failed_segments': 0, 'state': 'completed', 'error': None}
                    services.workspace.repo.put_entity(db, run_id, 'pipeline_run', run, 0, pid)
                    db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)', (job_id, pid, run_id, 'review', '{}', 'completed', None, None, now(), now()))
                    if index == 64:
                        for step in range(85):
                            services.workspace.repo.put_entity(db, identity('fixture_step_'), 'run_step',
                                {'key': f'fixture-step-{step}', 'operation': 'fixture', 'state': 'completed', 'error': None, 'attempt_ids': []}, 0, run_id)
            return project

        # Only publication work is enabled in this temporary fixture library.
        # Keep the server and its renderer inside the TemporaryDirectory lifetime.
        app.state.services.publication_tasks.start()
        try:
            uvicorn.run(app, host='127.0.0.1', port=8754, log_level='warning')
        finally:
            app.state.services.publication_tasks.stop()
