
import pytest

from kanava.api import Services
from kanava.cli import Result
from kanava.contracts import (
    ExecutionRecord,
    ProjectCreate,
    ReviewResponse,
    SegmentationResponse,
    TokenizationResponse,
    TranslationResponse,
)
from kanava.pipeline import Pipeline
from kanava.storage import identity, now


class FixtureCli:
    def __init__(self, services):
        self.s = services
        self.calls = []
        self.fail_operation = None
        self.during_call = None

    def preflight(self, profile):
        return {'fixture': True}

    def recover_interrupted(self):
        return True

    def execute(self, request_id, operation, prompt, model, profile, cancel=None, preflight=None):
        self.calls.append((operation, prompt))
        context = prompt['context']
        if self.during_call:
            self.during_call(operation)
        error = None
        if operation == 'segmentation':
            result = SegmentationResponse.model_validate({'segments': [{'text': part, 'type': 'prose', 'formatting': 'body', 'list_item_id': None,
                'boundary_uncertain': False, 'boundary_reason': None} for part in context['whole_source']['source_text'].split('\n\n')]})
        elif operation == 'tokenization':
            result = TokenizationResponse(tokens=['བོད་', 'ཡིག', '།'])
        elif operation == 'translation':
            request = prompt['request']
            ids = [t['token_id'] for t in context['source_tokens']['tokens'] if t['kind'] != 'whitespace']
            result = TranslationResponse.model_validate({'request_id': request_id, 'text_version_id': request['text_version_id'],
                'target_segment_id': request['target_segment_id'], 'source_token_snapshot_id': request['source_token_snapshot_id'],
                'outputs': [{'translation_edition_id': e['translation_edition_id'], 'target_language': e['target_language'],
                    'target_text': 'Tibetan text.', 'alignment': [{'source_token_ids': ids, 'target_spans': [{'start': 0, 'end': 13}],
                      'kind': 'lexical', 'reason': None, 'transliteration_tag': None, 'transliteration_profile_ref': None}], 'translation_issues': []} for e in request['edition_targets']]})
        elif operation == 'review':
            result = ReviewResponse.model_validate({'outcome': 'changes_requested', 'findings': [{'code': 'word_choice',
                'note': 'Consider an alternative rendering.', 'source_token_ids': [1], 'target_spans': [{'start': 0, 'end': 7}], 'suggestion': 'Written Tibetan'}]})
        else:
            raise AssertionError(operation)
        if operation == self.fail_operation:
            error = {'code': getattr(self, 'fail_code', 'RATE_LIMITED'), 'message': 'Fixture recoverable failure'}
        with self.s.workspace.repo.transaction() as db:
            r = self.s.workspace.repo
            response_ref = r.artifact(db, result)
            execution = ExecutionRecord(attempt_id=identity('attempt_'), request_id=request_id, operation=operation, transport='fixture',
                execution_profile_ref=r.artifact(db, profile), prompt_ref=r.artifact(db, prompt), response_schema_ref=r.artifact(db, model.model_json_schema()),
                stdout_ref=response_ref, stderr_ref=r.artifact(db, b''), response_ref=response_ref, command=[], requested_model='fixture', requested_reasoning='fixture',
                effective_model=None, effective_reasoning=None, context_verified=not error, context_evidence='Deterministic fixture; not live execution.',
                exit_code=1 if error else 0, status='failed' if error else 'completed', started_at=now(), completed_at=now())
            r.record(db, execution.attempt_id, 'execution', execution)
        return Result(execution, None if error else result, error)


@pytest.fixture
def queued(tmp_path):
    s = Services(tmp_path)
    fixture = FixtureCli(s)
    p = Pipeline(s, fixture)
    result = s.projects.create(ProjectCreate(title='Pipeline fixture', text='བོད་ ཡིག།\n\nབོད་ ཡིག།'), 'import1')
    return s, p, fixture, result


def test_full_automatic_machine_run_never_marks_ready_and_has_attributed_suggestions(queued):
    s, pipeline, fixture, project = queued
    assert pipeline.run_next()
    detail = pipeline.detail(project['job_id'])
    assert detail['run']['state'] == 'completed', detail
    assert detail['run']['completed_segments'] == 2
    assert len([c for c in fixture.calls if c[0] == 'segmentation']) == 1
    assert len([c for c in fixture.calls if c[0] == 'translation']) == 2
    with s.workspace.repo.connection() as db:
        r = s.workspace.repo
        assert db.execute('SELECT count(*) FROM revisions').fetchone()[0] == 4
        assert db.execute('SELECT count(*) FROM ready').fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM records WHERE kind='review'").fetchone()[0] == 4
        assert db.execute("SELECT count(*) FROM proposal_state WHERE state='pending'").fetchone()[0] == 4
        phonetic = pipeline.phonetics.current(db, project['source_edition']['active_text_version_id'], 1)
        assert phonetic.output_text and not phonetic.unresolved_token_ids
        assert r.load(db, detail['steps'][0]['request_id'])
    for _, prompt in fixture.calls:
        context = prompt['context']
        full = context.get('whole_source', context.get('source'))
        assert full['source_text'] == 'བོད་ ཡིག།\n\nབོད་ ཡིག།'


@pytest.mark.parametrize("failure_code", ["RATE_LIMITED", "NETWORK_UNAVAILABLE"])
def test_blocked_run_retries_with_valid_prerequisites_and_no_duplicate_revisions(queued, failure_code):
    s, pipeline, fixture, project = queued
    fixture.fail_operation = 'translation'
    fixture.fail_code = failure_code
    pipeline.run_next()
    assert pipeline.detail(project['job_id'])['run']['state'] == 'blocked'
    assert pipeline.detail(project['job_id'])['run']['error']['code'] == failure_code
    assert len([c for c in fixture.calls if c[0] == 'segmentation']) == 1
    fixture.fail_operation = None
    pipeline.control(project['job_id'], 'retry')
    pipeline.run_next()
    assert pipeline.detail(project['job_id'])['run']['state'] == 'completed'
    assert len([c for c in fixture.calls if c[0] == 'segmentation']) == 1
    with s.workspace.repo.connection() as db:
        assert db.execute('SELECT count(*) FROM revisions').fetchone()[0] == 4


def test_pause_during_model_response_prevents_acceptance_and_resume_keeps_source(queued):
    s, pipeline, fixture, project = queued
    def pause(operation):
        if operation == 'translation':
            pipeline.control(project['job_id'], 'pause')
            fixture.during_call = None
    fixture.during_call = pause
    pipeline.run_next()
    assert pipeline.detail(project['job_id'])['job']['state'] == 'paused'
    with s.workspace.repo.connection() as db:
        assert db.execute('SELECT count(*) FROM revisions').fetchone()[0] == 0
    pipeline.control(project['job_id'], 'resume')
    pipeline.run_next()
    assert pipeline.detail(project['job_id'])['job']['state'] == 'completed'


def test_crash_after_atomic_translation_commit_reconciles_without_regeneration(queued, monkeypatch):
    s, pipeline, fixture, project = queued
    original = pipeline._step_finish
    crashed = False
    def crash_after_commit(step, result):
        nonlocal crashed
        if step.operation == 'translation' and not crashed:
            crashed = True
            raise RuntimeError('Simulated service death between accepted commit and step checkpoint')
        return original(step, result)
    monkeypatch.setattr(pipeline, '_step_finish', crash_after_commit)
    pipeline.run_next()
    assert pipeline.detail(project['job_id'])['run']['state'] == 'failed'
    monkeypatch.setattr(pipeline, '_step_finish', original)
    pipeline.control(project['job_id'], 'retry')
    pipeline.run_next()
    assert pipeline.detail(project['job_id'])['run']['state'] == 'completed'
    assert len([c for c in fixture.calls if c[0] == 'translation']) == 2
    assert all(step['state'] == 'completed' for step in pipeline.detail(project['job_id'])['steps'])
    with s.workspace.repo.connection() as db:
        assert db.execute('SELECT count(*) FROM revisions').fetchone()[0] == 4


def test_worker_library_lock_is_exclusive(queued):
    _, first, fixture, _ = queued
    second = Pipeline(first.s, fixture)
    with first.ownership() as owned:
        assert owned
        with second.ownership() as also_owned:
            assert not also_owned


def test_shutdown_queues_interrupted_run_for_restart(queued):
    _, pipeline, fixture, project = queued
    fixture.during_call = lambda operation: pipeline.stopping.set() if operation == 'translation' else None
    pipeline.run_next()
    assert pipeline.detail(project['job_id'])['job']['state'] == 'queued'


def test_interactive_research_runs_between_completed_pipeline_segments(queued):
    from test_research_memory import ResearchCli

    from kanava.contracts import ResearchInput
    from kanava.integrity import digest
    s,pipeline,fixture,project=queued
    research_job=None
    def enqueue(operation):
        nonlocal research_job
        if operation=='review' and research_job is None:
            eid=project['editions'][0]['translation_edition_id']
            research_job=s.research.prepare(project['project']['project_id'],ResearchInput(operation_id='interactive',action='lookup_word',
                translation_edition_id=eid,segment_id=1,side='source',start=0,end=4,selected_text='བོད་',base_text_sha256=digest('བོད་ ཡིག།'),
                expected_revision=1,expected_draft_sequence=0))
    fixture.during_call=enqueue
    pipeline.run_next()
    assert pipeline.detail(project['job_id'])['run']['state']=='queued'
    assert pipeline.detail(project['job_id'])['run']['completed_segments']==1
    research_cli=ResearchCli(s)
    pipeline.cli=research_cli
    pipeline.run_next()
    assert pipeline.detail(research_job['job_id'])['job']['state']=='completed'
    pipeline.cli=fixture
    pipeline.run_next()
    assert pipeline.detail(project['job_id'])['job']['state']=='completed'
    assert len([c for c in fixture.calls if c[0]=='translation'])==2


def test_mapping_requests_run_between_translation_passages(queued):
    from test_realignment import MappingCli, request
    s, pipeline, fixture, project = queued
    item = None

    def enqueue(operation):
        nonlocal item
        if operation == 'review' and item is None:
            item = request(s, project['editions'][0]['translation_edition_id'])

    fixture.during_call = enqueue
    assert pipeline.run_next()
    assert pipeline.detail(project['job_id'])['run']['completed_segments'] == 1
    assert pipeline.detail(project['job_id'])['run']['state'] == 'queued'
    mapping_cli = MappingCli(s)
    pipeline.cli = mapping_cli
    assert pipeline.run_next()
    assert pipeline.detail(item['job_id'])['job']['state'] == 'completed'
    pipeline.cli = fixture
    assert pipeline.run_next()
    assert pipeline.detail(project['job_id'])['job']['state'] == 'completed'
    assert len([c for c in fixture.calls if c[0] == 'translation']) == 2


def test_instructions_changed_during_first_translation_apply_to_its_review(queued):
    from kanava.contracts import PolicyInput

    s, pipeline, fixture, project = queued
    updated = False

    def change_instructions(operation):
        nonlocal updated
        if operation == 'translation' and not updated:
            updated = True
            with s.workspace.repo.connection() as db:
                assert db.execute('SELECT count(*) FROM heads').fetchone()[0] == 0
            s.policies.save('new-instructions', PolicyInput(
                name='Instructions', scope='project', scope_id=project['project']['project_id'],
                guidelines={'style': 'Use the newly revised instructions.'}), 'change-during-generation')

    fixture.during_call = change_instructions
    assert pipeline.run_next()
    assert pipeline.detail(project['job_id'])['job']['state'] == 'completed'
    first_translation = next(prompt['context'] for operation, prompt in fixture.calls if operation == 'translation')
    reviews = [prompt['context'] for operation, prompt in fixture.calls if operation == 'review']
    assert len(reviews) == 4
    for context in reviews:
        assert context['policy']['guidelines'][0]['sections']['style'] == 'Use the newly revised instructions.'
        assert context['whole_source']['source_text'] == 'བོད་ ཡིག།\n\nབོད་ ཡིག།'
    for edition in project['editions']:
        state = s.editor.state(edition['translation_edition_id'], 1)
        with s.workspace.repo.connection() as db:
            generated_policy = s.workspace.repo.document(db, state['head']['policy_snapshot_ref'])
        assert generated_policy['guidelines'] == []
        assert state['head']['target_text'] == 'Tibetan text.'
        assert state['draft'] is None and not state['ready']
        assert not state['reviews'][-1]['policy_outdated']
        assert state['reviews'][-1]['policy_snapshot_ref'] != state['head']['policy_snapshot_ref']
    assert first_translation['source']['source_text'] == reviews[0]['whole_source']['source_text']
