import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from conftest import two_translations
from fastapi.testclient import TestClient

from kanava.api import Services, create_app
from kanava.cli import CODEX_SESSION_REJECTED, Result
from kanava.contracts import (
    Diagnostic,
    ExecutionRecord,
    PipelineRun,
    ProjectCreate,
    ProjectPipelineUpdate,
    ReviewResponse,
    SegmentationResponse,
    SourceDraftAction,
    SourceDraftOpen,
    SourceDraftSave,
    SourcePassageEdit,
    TokenizationResponse,
    TranslationResponse,
)
from kanava.errors import fail
from kanava.pipeline import Pipeline
from kanava.segmentation import (
    IndexedSegmentationResponse,
    IndexedSegmentationWindow,
    SourceLineStyles,
    indexed_source,
    validate_ranges,
)
from kanava.storage import identity, now


class FixtureCli:
    def __init__(self, services):
        self.s = services
        self.calls = []
        self.fail_operation = None
        self.fail_request = lambda operation, prompt: False
        self.transform_result = None
        self.during_call = None
        # Translation groups the fixture's segmentation marks: consecutive passages in runs of this size.
        self.group_size: int | None = None

    def preflight(self, profile):
        return {'fixture': True}

    def recover_interrupted(self):
        return True

    def execute(self, request_id, operation, prompt, model, profile, cancel=None, preflight=None):
        self.calls.append((operation, prompt))
        if self.during_call:
            self.during_call(operation)
        error = None
        result = self.value(request_id, operation, prompt, model)
        if self.transform_result:
            result = self.transform_result(operation, result)
        if operation == self.fail_operation or self.fail_request(operation, prompt):
            error = {
                'code': getattr(self, 'fail_code', 'RATE_LIMITED'),
                'message': 'Fixture recoverable failure',
            }
        with self.s.workspace.repo.transaction() as db:
            r = self.s.workspace.repo
            response_ref = r.artifact(db, result)
            execution = ExecutionRecord(
                attempt_id=identity('attempt_'),
                request_id=request_id,
                operation=operation,
                transport='fixture',
                execution_profile_ref=r.artifact(db, profile),
                prompt_ref=r.artifact(db, prompt),
                response_schema_ref=r.artifact(db, model.model_json_schema()),
                stdout_ref=response_ref,
                stderr_ref=r.artifact(db, b''),
                response_ref=response_ref,
                command=[],
                requested_model='fixture',
                requested_reasoning='fixture',
                effective_model=None,
                effective_reasoning=None,
                context_verified=not error,
                context_evidence='Deterministic fixture; not live execution.',
                exit_code=1 if error else 0,
                status='failed' if error else 'completed',
                started_at=now(),
                completed_at=now(),
            )
            r.record(db, execution.attempt_id, 'execution', execution)
            self.s.workspace.audit(
                db,
                request_id,
                'execution.finished',
                {'attempt_id': execution.attempt_id, 'status': execution.status, 'error': error},
            )
        return Result(execution, None if error else result, error)

    def value(self, request_id, operation, prompt, model):
        context = prompt['context']
        if 'items' in context:
            items = []
            for item in context['items']:
                member_prompt = {'request': item, 'context': {**context['shared'], **item['context']}}
                member = self.value(item['request_id'], operation, member_prompt, model)
                items.append({**member.model_dump(), 'request_id': item['request_id']})
            return model.model_validate({'items': items})
        if operation == 'segmentation':
            proposals, cursor = [], 1
            for index, part in enumerate(context['whole_source']['source_text'].split('\n\n')):
                size = len(indexed_source(part))
                address = (
                    {'first_atom': cursor, 'last_atom': cursor + size - 1}
                    if model is IndexedSegmentationResponse
                    else {'text': part}
                )
                proposals.append(
                    {
                        **address,
                        'type': 'prose',
                        'formatting': 'body',
                        'list_item_id': None,
                        'boundary_uncertain': False,
                        'boundary_reason': None,
                        **(
                            {'group_id': str(index // self.group_size + 1)}
                            if self.group_size and model is IndexedSegmentationResponse
                            else {}
                        ),
                    }
                )
                cursor += size
            result = model.model_validate({'segments': proposals})
        elif operation == 'tokenization':
            result = TokenizationResponse(tokens=['བོད་', 'ཡིག', '།'])
        elif operation == 'translation':
            request = prompt['request']
            ids = [t['token_id'] for t in context['source_tokens']['tokens'] if t['kind'] != 'whitespace']
            result = TranslationResponse.model_validate(
                {
                    'request_id': request_id,
                    'text_version_id': request['text_version_id'],
                    'target_segment_id': request['target_segment_id'],
                    'source_token_snapshot_id': request['source_token_snapshot_id'],
                    'outputs': [
                        {
                            'translation_edition_id': e['translation_edition_id'],
                            'target_language': e['target_language'],
                            'target_text': 'Tibetan text.',
                            'alignment': [
                                {
                                    'source_token_ids': ids,
                                    'target_spans': [{'start': 0, 'end': 13}],
                                    'kind': 'lexical',
                                    'reason': None,
                                    'transliteration_tag': None,
                                    'transliteration_profile_ref': None,
                                }
                            ],
                            'translation_issues': [],
                        }
                        for e in request['edition_targets']
                    ],
                }
            )
        elif operation == 'review':
            result = ReviewResponse.model_validate(
                {
                    'outcome': getattr(self, 'review_outcome', 'changes_requested'),
                    'findings': [
                        {
                            'code': 'word_choice',
                            'note': 'Consider an alternative rendering.',
                            'source_token_ids': [1],
                            'target_spans': [{'start': 0, 'end': 7}],
                            'suggestion': 'Written Tibetan',
                        }
                    ],
                }
            )
        else:
            raise AssertionError(operation)
        return result


@pytest.fixture
def queued(tmp_path):
    s = Services(tmp_path)
    fixture = FixtureCli(s)
    p = Pipeline(s, fixture)
    with two_translations():
        result = s.projects.create(
            ProjectCreate(title='Pipeline fixture', text='བོད་ ཡིག།\n\nབོད་ ཡིག།', word_matching=True), 'import1'
        )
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


def test_retained_literal_segmentation_request_resumes_without_migration(queued, monkeypatch):
    s, pipeline, fixture, project = queued
    original = pipeline.model_request

    def legacy_request(run, operation, segment_id, instructions, context, model):
        if operation == 'segmentation':
            context = {'whole_source': context['whole_source']}
            model, instructions = SegmentationResponse, 'Retained literal-text segmentation instructions.'
        return original(run, operation, segment_id, instructions, context, model)

    monkeypatch.setattr(pipeline, 'model_request', legacy_request)
    fixture.fail_operation = 'segmentation'
    pipeline.run_next()
    first = next(prompt for operation, prompt in fixture.calls if operation == 'segmentation')
    assert 'source_atoms' not in first['context']
    assert pipeline.detail(project['job_id'])['run']['state'] == 'blocked'
    monkeypatch.setattr(pipeline, 'model_request', original)
    fixture.fail_operation = None
    pipeline.control(project['job_id'], 'retry')
    pipeline.run_next()
    assert pipeline.detail(project['job_id'])['run']['state'] == 'completed'
    assert [prompt for operation, prompt in fixture.calls if operation == 'segmentation'] == [first, first]


def test_attempt_failure_history_keeps_errors_after_a_successful_retry(queued):
    services, pipeline, fixture, project = queued

    def invalid_first(operation, value):
        if operation == 'translation' and sum(op == 'translation' for op, _ in fixture.calls) == 1:
            value = value.model_copy(deep=True)
            value.outputs[0].alignment[0].kind = 'source_implicit'
            value.outputs[0].alignment[0].source_token_ids = []
            value.outputs[0].alignment[0].reason = 'its'
        return value

    fixture.transform_result = invalid_first
    assert pipeline.run_next()
    assert pipeline.detail(project['job_id'])['job']['state'] == 'completed'
    app = create_app(services.workspace.repo.directory, enable_workers=False)
    client = TestClient(app, base_url='http://127.0.0.1:8743', headers={'X-Kanava-Client': 'agent-cli'})
    url = f"/api/jobs/{project['job_id']}/failures-page"
    response = client.get(url)
    assert response.status_code == 200
    page = response.json()
    assert len(page['items']) == 1
    failure = page['items'][0]
    assert failure['segment_id'] == 1 and failure['operation'] == 'translation'
    assert failure['attempt_id'] and failure['error']['code'] == 'VALIDATION_FAILED'
    assert any(d['code'] == 'ALIGNMENT_KIND_INVALID' for d in failure['error']['diagnostics'])
    assert client.get(url, params={'after': page['next_after']}).json()['items'] == []


def test_automatic_segmentation_carries_unfinished_passages_across_resumed_windows(tmp_path, monkeypatch):
    monkeypatch.setattr('kanava.pipeline.SEGMENTATION_WINDOW_ATOMS', 5)
    services = Services(tmp_path)
    line = 'བོད་ ཡིག།'
    text = f'\ufeff{line}\r\n\r\n{line}\n{line} \r\n'
    project = services.projects.create(ProjectCreate(text=text), 'windowed-import')
    job, version = project['job_id'], project['source_edition']['active_text_version_id']
    requests = []

    class WindowCli(FixtureCli):
        def value(self, request_id, operation, prompt, model):
            if model is not IndexedSegmentationWindow:
                return super().value(request_id, operation, prompt, model)
            context = prompt['context']
            first, last = context['source_atoms'][0][0], context['source_atoms'][-1][0]
            requests.append((request_id, first, last))
            assert (
                context['window']
                == {
                    1: {'final': False, 'carried_through': None},
                    4: {'final': False, 'carried_through': 5},
                    7: {'final': True, 'carried_through': 8},
                }[first]
            )
            if first > 1:
                assert context['previous_passage']['text'] == line
                assert context['whole_source']['source_text'].startswith(line)
            defer_from = {1: 4, 4: 7, 7: None}[first]
            uncertain = False
            if first == 7:
                repair = prompt.get('previous_attempt_diagnostics')
                if not repair:
                    defer_from = 9
                else:
                    assert repair['candidate'] is None
                    uncertain = repair['error']['code'] == 'PARTITION_INVALID'
            return model.model_validate(
                {
                    'segments': [
                        {
                            'first_atom': first,
                            'last_atom': defer_from - 1 if defer_from else last,
                            'type': 'prose',
                            'formatting': 'h1' if first == 1 else 'body',
                            'list_item_id': None,
                            'boundary_uncertain': uncertain,
                            'boundary_reason': None,
                        }
                    ],
                    'defer_from': defer_from,
                }
            )

    fixture = WindowCli(services)
    fixture.fail_request = lambda op, prompt: (
        op == 'segmentation' and prompt['context']['source_atoms'][0][0] == 4
    )
    pipeline = Pipeline(services, fixture)
    assert pipeline.run_next()
    assert pipeline.detail(job)['job']['state'] == 'blocked'
    with services.workspace.repo.connection() as db:
        assert not db.execute('SELECT 1 FROM manifests WHERE text_version_id=?', (version,)).fetchone()

    monkeypatch.setattr('kanava.pipeline.SEGMENTATION_WINDOW_ATOMS', 7)
    fixture.fail_request = lambda op, prompt: False
    pipeline = Pipeline(services, fixture)
    pipeline.control(job, 'retry', expected_state='blocked')
    assert pipeline.run_next()
    assert pipeline.detail(job)['job']['state'] == 'completed'
    assert [(first, last) for _, first, last in requests] == [(1, 5), (4, 8), (4, 8), (7, 9), (7, 9), (7, 9)]
    assert requests[1] == requests[2] and requests[3] == requests[4] == requests[5]

    with services.workspace.repo.connection() as db:
        manifest, _ = services.workspace.manifest(db, version)
        evidence = services.workspace.repo.document(db, manifest.provenance_ref)
        assert [
            services.workspace.repo.document(db, ref)['request_id'] for ref in evidence['execution_refs']
        ] == [requests[index][0] for index in (0, 2, 5)]
    assert ''.join(text[part.source_start : part.source_end] for part in manifest.source_parts) == text
    assert [segment.source_text for segment in manifest.segments] == [line] * 3
    assert manifest.segments[0].initial_formatting == 'h1'


def test_retry_replaces_legacy_invalid_window_and_its_dependents(tmp_path, monkeypatch):
    monkeypatch.setattr('kanava.pipeline.SEGMENTATION_WINDOW_ATOMS', 5)
    services = Services(tmp_path)
    line = 'བོད་ ཡིག།'
    project = services.projects.create(ProjectCreate(text='\n'.join([line] * 3)), 'legacy-window-import')
    job, version = project['job_id'], project['source_edition']['active_text_version_id']

    class WindowCli(FixtureCli):
        legacy = True

        def value(self, request_id, operation, prompt, model):
            if model is not IndexedSegmentationWindow:
                return super().value(request_id, operation, prompt, model)
            first = prompt['context']['source_atoms'][0][0]
            last = first + 2
            return model.model_validate(
                {
                    'segments': [
                        {
                            'first_atom': first,
                            'last_atom': last,
                            'type': 'prose',
                            'formatting': 'body',
                            'list_item_id': None,
                            'boundary_uncertain': self.legacy and first == 4,
                            'boundary_reason': None,
                        }
                    ],
                    'defer_from': None if prompt['context']['window']['final'] else last + 1,
                }
            )

    fixture = WindowCli(services)
    pipeline = Pipeline(services, fixture)
    with monkeypatch.context() as old_release:
        old_release.setattr(
            'kanava.pipeline.validate_window',
            lambda value, first, last, final: validate_ranges(
                value.segments, first, value.defer_from - 1 if value.defer_from else last
            ),
        )
        assert pipeline.run_next()
    assert pipeline.detail(job)['run']['error']['code'] == 'VALIDATION_FAILED'
    fixture.legacy = False
    pipeline.control(job, 'retry')
    assert pipeline.run_next()
    detail = pipeline.detail(job)
    assert detail['job']['state'] == 'completed'
    windows = {s['key']: s['request_id'] for s in detail['steps'] if s['operation'] == 'segmentation'}
    with services.workspace.repo.connection() as db:
        manifest, _ = services.workspace.manifest(db, version)
        evidence = services.workspace.repo.document(db, manifest.provenance_ref)
        assert [
            services.workspace.repo.document(db, ref)['request_id'] for ref in evidence['execution_refs']
        ] == [
            windows[key]
            for key in (
                'segmentation:window:1',
                'segmentation:window:4:recovery',
                'segmentation:window:7:recovery',
            )
        ]
    assert [segment.source_text for segment in manifest.segments] == [line] * 3


def test_pasted_sources_can_keep_fixed_lines_with_model_assigned_styles(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    client = TestClient(app, base_url='http://127.0.0.1:8743', headers={'X-Kanava-Client': 'agent-cli'})
    line = 'བོད་ ཡིག།'
    text = f'\ufeff {line}\r\n\r\n{line}\r\n{line} \n'
    response = client.post(
        '/api/projects',
        json={'text': text, 'preserve_source_lines': True},
        headers={'X-Operation-ID': 'fixed-lines'},
    )
    assert response.status_code == 200, response.text
    project = response.json()

    class StylingCli(FixtureCli):
        def value(self, request_id, operation, prompt, model):
            if model is not SourceLineStyles:
                return super().value(request_id, operation, prompt, model)
            assert prompt['context']['source_lines'] == [[1, line], [3, line], [4, line]]
            styles = [
                {'line': number, 'formatting': formatting, 'type': kind, 'list_item_id': None}
                for number, formatting, kind in [(1, 'h1', 'prose'), (3, 'h2', 'prose'), (4, 'body', 'verse')]
            ]
            if sum(op == 'segmentation' for op, _ in self.calls) == 1:
                styles.reverse()
            return model.model_validate({'lines': styles})

    services = app.state.services
    fixture = StylingCli(services)
    pipeline = Pipeline(services, fixture)
    assert pipeline.run_next()
    detail = pipeline.detail(project['job_id'])
    assert detail['job']['state'] == 'completed', detail
    assert len([call for call in fixture.calls if call[0] == 'segmentation']) == 2

    version_id = project['source_edition']['active_text_version_id']
    source = client.get(f'/api/sources/{version_id}').json()
    assert source['version']['source_text'] == text and source['segment_count'] == 3
    with services.workspace.repo.connection() as db:
        manifest, _ = services.workspace.manifest(db, version_id)
        assert [(s.source_text, s.initial_formatting, s.type) for s in manifest.segments] == [
            (line, 'h1', 'prose'),
            (line, 'h2', 'prose'),
            (line, 'body', 'verse'),
        ]
        assert ''.join(text[p.source_start : p.source_end] for p in manifest.source_parts) == text
        assert all(
            services.workspace.latest_source_snapshot(db, version_id, s.segment_id).provider == 'botok'
            for s in manifest.segments
        )


def test_job_control_rejects_a_changed_observed_state(queued):
    from kanava.errors import KanavaError

    _, pipeline, _, project = queued
    job_id = project['job_id']
    pipeline.control(job_id, 'pause', expected_state='queued')
    pipeline.control(job_id, 'resume', expected_state='paused')
    with pytest.raises(KanavaError) as caught:
        pipeline.control(job_id, 'cancel', expected_state='paused')
    assert caught.value.code == 'REVISION_CONFLICT'
    assert pipeline.detail(job_id)['job']['state'] == 'queued'


@pytest.mark.parametrize(
    ('failure_code', 'state'), [('RATE_LIMITED', 'blocked'), ('EXECUTION_FAILED', 'failed')]
)
def test_pause_keeps_a_failed_run_error_and_resume_resets_its_retry_budget(queued, failure_code, state):
    services, pipeline, fixture, project = queued
    job_id = project['job_id']
    fixture.fail_operation, fixture.fail_code = 'translation', failure_code
    assert pipeline.run_next()
    stopped = pipeline.detail(job_id)
    assert stopped['job']['state'] == state
    assert stopped['job']['error'] and stopped['run']['error']

    pipeline.control(job_id, 'pause', expected_state=state)
    paused = pipeline.detail(job_id)
    for key in ('job', 'run'):
        assert paused[key]['state'] == 'paused'
        assert paused[key]['error'] == stopped[key]['error']

    pipeline.control(job_id, 'resume', expected_state='paused')
    resumed = pipeline.detail(job_id)
    for key in ('job', 'run'):
        assert resumed[key]['state'] == 'queued'
        assert resumed[key]['error'] is None
    with services.workspace.repo.connection() as db:
        assert db.execute(
            "SELECT 1 FROM events WHERE entity_id=? AND kind='pipeline.retry_budget_reset'", (job_id,)
        ).fetchone()

    fixture.fail_operation = None
    assert pipeline.run_next()
    assert pipeline.detail(job_id)['job']['state'] == 'completed'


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


def test_worker_requeues_legacy_codex_block_only_after_new_sign_in(queued, monkeypatch, tmp_path):
    _, pipeline, fixture, project = queued
    monkeypatch.setenv('CODEX_HOME', str(tmp_path))
    auth = tmp_path / 'auth.json'
    auth.touch()

    original = fixture.preflight

    def expired(_):
        fail('AUTHENTICATION_REQUIRED', CODEX_SESSION_REJECTED)

    monkeypatch.setattr(fixture, 'preflight', expired)
    jid = project['job_id']
    assert pipeline.run_next()
    blocked = pipeline.detail(jid)
    request_id = blocked['steps'][0]['request_id']
    at = datetime.fromisoformat(blocked['job']['updated_at']).timestamp()
    os.utime(auth, (at - 60, at - 60))
    pipeline.recover_codex_sign_in()
    assert pipeline.detail(jid)['job']['state'] == 'blocked'

    # The existing job is requeued automatically and resumes its retained request.
    os.utime(auth, (at + 1, at + 1))
    # The outer job repeats the same blocker after parallel requests exit.
    after_credential_refresh = datetime.fromtimestamp(at + 2, UTC).isoformat().replace('+00:00', 'Z')
    with monkeypatch.context() as clock:
        clock.setattr('kanava.pipeline.now', lambda: after_credential_refresh)
        pipeline.update_run(
            PipelineRun.model_validate(blocked['run']),
            state='blocked',
            error=Diagnostic.model_validate(blocked['run']['error']),
        )
    assert pipeline.detail(jid)['job']['updated_at'] == blocked['job']['updated_at']
    monkeypatch.setattr(fixture, 'preflight', original)
    pipeline.recover_codex_sign_in()
    resumed = pipeline.detail(jid)
    assert resumed['job']['state'] == resumed['run']['state'] == 'queued'
    assert resumed['job']['error'] is None and resumed['run']['error'] is None
    assert pipeline.run_next()
    finished = pipeline.detail(jid)
    assert finished['job']['state'] == 'completed'
    assert (
        next(step for step in finished['steps'] if step['operation'] == 'segmentation')['request_id']
        == request_id
    )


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


def test_resumed_run_generates_phonetics_on_its_pinned_source_after_finish(queued):
    s, pipeline, fixture, project = queued
    pipeline.control(project['job_id'], 'pause')
    branch = s.projects.derive_source(
        project['source_edition']['source_edition_id'],
        'བོད་ ཡིག།',
        'Working source',
        'First correction',
        1,
        'derive-branch',
    )
    job_id = branch['job_id']
    source = branch['source_edition']
    source_id, pinned_version = source['source_edition_id'], source['active_text_version_id']

    def pause(operation):
        if operation == 'translation':
            pipeline.control(job_id, 'pause')
            fixture.during_call = None

    fixture.during_call = pause
    assert pipeline.run_next()
    run = pipeline.detail(job_id)['run']
    assert run['state'] == 'paused' and run['text_version_id'] == pinned_version

    draft = s.source_editing.open(
        source_id, SourceDraftOpen(operation_id='open-source', base_text_version_id=pinned_version)
    )
    draft_id = draft['source_draft_id']
    saved = s.source_editing.save(
        draft_id,
        SourceDraftSave(
            operation_id='edit-source',
            expected_revision=draft['entity_version'],
            client_id='test',
            reason='Second correction',
            passages=[SourcePassageEdit(segment_id=1, text='ཆོས་གསར།')],
        ),
    )
    advanced = s.source_editing.finish(
        draft_id, SourceDraftAction(operation_id='finish-source', expected_revision=saved['entity_version'])
    )
    new_version = advanced['source_edition']['active_text_version_id']
    assert new_version != pinned_version and advanced['source_edition']['source_edition_id'] == source_id
    s.projects.ensure_words(new_version, 1)
    pipeline.control(advanced['job_id'], 'pause')

    pipeline.control(job_id, 'resume', expected_state='paused')
    assert pipeline.run_next()
    assert pipeline.detail(job_id)['run']['state'] == 'completed'
    with s.workspace.repo.connection() as db:
        phonetics = s.phonetics.current(db, pinned_version, 1)
        snapshot = s.workspace.latest_source_snapshot(db, pinned_version, 1)
        assert phonetics is not None
        assert (
            phonetics.text_version_id == pinned_version
            and phonetics.source_token_snapshot_id == snapshot.token_snapshot_id
        )
        assert s.phonetics.current(db, new_version, 1) is None


def test_crash_after_atomic_translation_commit_reconciles_without_regeneration(queued, monkeypatch):
    s, pipeline, fixture, project = queued
    original = pipeline.finish_step
    crashed = False

    def crash_after_commit(step, result):
        nonlocal crashed
        if step.operation == 'translation' and not crashed:
            crashed = True
            raise RuntimeError('Simulated service death between accepted commit and step checkpoint')
        return original(step, result)

    monkeypatch.setattr(pipeline, 'finish_step', crash_after_commit)
    pipeline.run_next()
    assert pipeline.detail(project['job_id'])['run']['state'] == 'failed'
    monkeypatch.setattr(pipeline, 'finish_step', original)
    pipeline.control(project['job_id'], 'retry')
    pipeline.run_next()
    assert pipeline.detail(project['job_id'])['run']['state'] == 'completed'
    assert len([c for c in fixture.calls if c[0] == 'translation']) == 2
    assert all(step['state'] == 'completed' for step in pipeline.detail(project['job_id'])['steps'])
    with s.workspace.repo.connection() as db:
        assert db.execute('SELECT count(*) FROM revisions').fetchone()[0] == 4


def test_batch_recovers_verified_execution_before_step_checkpoint(tmp_path, monkeypatch):
    services = Services(tmp_path)
    fixture = FixtureCli(services)
    fixture.group_size = 2
    pipeline = Pipeline(services, fixture)
    with two_translations():
        project = services.projects.create(
            ProjectCreate(title='Batch recovery', text='བོད་ ཡིག།\n\nབོད་ ཡིག།', word_matching=True),
            'batch-import',
        )
    job_id = project['job_id']
    execute = fixture.execute
    interrupted_attempt = None

    def interrupt_after_execution(request_id, operation, prompt, *args, **kwargs):
        nonlocal interrupted_attempt
        result = execute(request_id, operation, prompt, *args, **kwargs)
        if operation == 'translation' and interrupted_attempt is None:
            interrupted_attempt = result.execution.attempt_id
            raise RuntimeError('Simulated service death before the pipeline records the attempt')
        return result

    monkeypatch.setattr(fixture, 'execute', interrupt_after_execution)
    assert pipeline.run_next()
    detail = pipeline.detail(job_id)
    assert detail['run']['state'] == 'failed'
    assert next(step for step in detail['steps'] if step['operation'] == 'translation')['attempt_ids'] == []
    pipeline.control(job_id, 'retry')
    assert pipeline.run_next()
    detail = pipeline.detail(job_id)
    assert detail['run']['state'] == 'completed'
    assert [op for op, _ in fixture.calls].count('translation') == 1
    step = next(step for step in detail['steps'] if step['operation'] == 'translation')
    assert step['attempt_ids'] == [interrupted_attempt]


def test_retained_review_request_recovers_under_legacy_key(queued, monkeypatch):
    _, pipeline, fixture, project = queued
    job_id = project['job_id']
    review_key = pipeline._review_key
    monkeypatch.setattr(
        pipeline, '_review_key', lambda run, pair, policy, notes: 'review:' + pair.pair_revision_id
    )
    execute = fixture.execute
    interrupted_attempt = None

    def interrupt_after_review(request_id, operation, prompt, *args, **kwargs):
        nonlocal interrupted_attempt
        result = execute(request_id, operation, prompt, *args, **kwargs)
        if operation == 'review' and interrupted_attempt is None:
            interrupted_attempt = result.execution.attempt_id
            raise RuntimeError('Simulated service death before the pipeline records the review attempt')
        return result

    monkeypatch.setattr(fixture, 'execute', interrupt_after_review)
    assert pipeline.run_next()
    assert pipeline.detail(job_id)['run']['state'] == 'failed'
    monkeypatch.setattr(pipeline, '_review_key', review_key)
    pipeline.control(job_id, 'retry')
    assert pipeline.run_next()
    detail = pipeline.detail(job_id)
    assert detail['run']['state'] == 'completed'
    assert [op for op, _ in fixture.calls].count('review') == 4
    assert any(
        step['attempt_ids'] == [interrupted_attempt] and step['state'] == 'completed'
        for step in detail['steps']
    )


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


def test_interactive_research_runs_between_translations_before_review(queued, monkeypatch):
    from test_research_memory import ResearchCli

    from kanava.contracts import ResearchInput
    from kanava.integrity import digest

    s, pipeline, fixture, project = queued
    research_job = None
    generate = pipeline.phonetics.generate

    def enqueue(source_id, segment_id, **kwargs):
        nonlocal research_job
        result = generate(source_id, segment_id, **kwargs)
        if segment_id == 1 and research_job is None:
            eid = project['editions'][0]['translation_edition_id']
            research_job = s.research.prepare(
                project['project']['project_id'],
                ResearchInput(
                    operation_id='interactive',
                    action='lookup_word',
                    translation_edition_id=eid,
                    segment_id=1,
                    side='source',
                    start=0,
                    end=4,
                    selected_text='བོད་',
                    base_text_sha256=digest('བོད་ ཡིག།'),
                    expected_revision=1,
                    expected_draft_sequence=0,
                ),
            )
        return result

    monkeypatch.setattr(pipeline.phonetics, 'generate', enqueue)
    pipeline.run_next()
    assert pipeline.detail(project['job_id'])['run']['state'] == 'queued'
    assert pipeline.detail(project['job_id'])['run']['completed_segments'] == 0
    assert s.editor.state(project['editions'][0]['translation_edition_id'], 1)['head']
    research_cli = ResearchCli(s)
    pipeline.cli = research_cli
    pipeline.run_next()
    assert pipeline.detail(research_job['job_id'])['job']['state'] == 'completed'
    pipeline.cli = fixture
    pipeline.run_next()
    assert pipeline.detail(project['job_id'])['job']['state'] == 'completed'
    assert len([c for c in fixture.calls if c[0] == 'translation']) == 2


def test_mapping_requests_run_between_translation_passages(queued, monkeypatch):
    from test_realignment import MappingCli, request

    s, pipeline, fixture, project = queued
    item = None

    generate = pipeline.phonetics.generate

    def enqueue(source_id, segment_id, **kwargs):
        nonlocal item
        result = generate(source_id, segment_id, **kwargs)
        if segment_id == 1 and item is None:
            item = request(s, project['editions'][0]['translation_edition_id'])
        return result

    monkeypatch.setattr(pipeline.phonetics, 'generate', enqueue)
    assert pipeline.run_next()
    assert pipeline.detail(project['job_id'])['run']['completed_segments'] == 0
    assert s.editor.state(project['editions'][0]['translation_edition_id'], 1)['head']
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
            s.policies.save(
                'new-instructions',
                PolicyInput(
                    name='Instructions',
                    scope='project',
                    scope_id=project['project']['project_id'],
                    guidelines={'style': 'Use the newly revised instructions.'},
                ),
                'change-during-generation',
            )

    fixture.during_call = change_instructions
    assert pipeline.run_next()
    assert pipeline.detail(project['job_id'])['job']['state'] == 'completed'
    first_translation = next(
        prompt['context'] for operation, prompt in fixture.calls if operation == 'translation'
    )
    reviews = [prompt['context'] for operation, prompt in fixture.calls if operation == 'review']
    assert len(reviews) == 4
    for context in reviews:
        assert (
            context['policy']['guidelines'][0]['sections']['style'] == 'Use the newly revised instructions.'
        )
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


def parallel_project(tmp_path, width, segments):
    services = Services(tmp_path)
    with two_translations():
        project = services.projects.create(
            ProjectCreate(
                title='Bounded parallel fixture',
                text='\n\n'.join(['བོད་ ཡིག།'] * segments),
                max_parallel_segments=width,
                word_matching=True,
            ),
            'parallel-import',
        )
    return services, project


def queue_project_corrections(services, title, segments):
    project = services.projects.create(
        ProjectCreate(
            title=title, text='\n\n'.join(['བོད་ ཡིག།'] * segments), auto_fix={'enabled': True, 'rounds': 1}
        ),
        title,
    )
    assert services.pipeline.run_next(repairs=False)
    return project['project']['project_id']


def test_corrections_start_in_another_project_and_keep_a_paused_claim_reserved(tmp_path, monkeypatch):
    services = Services(tmp_path)
    worker = services.pipeline
    worker.cli = FixtureCli(services)
    older = queue_project_corrections(services, 'Older project', 2)
    newer = queue_project_corrections(services, 'Newer project', 1)
    entered = {older: threading.Event(), newer: threading.Event()}
    claimed = {}
    release, resumed = threading.Event(), threading.Event()
    process = worker.fixes.process

    def hold_first_correction(run, profile, preflight, payload):
        if run.project_id not in claimed:
            claimed[run.project_id] = run.job_id
            entered[run.project_id].set()
            assert release.wait(15)
        process(run, profile, preflight, payload)
        if run.job_id == claimed.get(older):
            resumed.set()

    monkeypatch.setattr(worker.fixes, 'process', hold_first_correction)
    worker.start()
    try:
        assert entered[older].wait(10)
        assert entered[newer].wait(10), 'An older project must not occupy every correction slot.'
        older_job = claimed[older]
        assert worker.detail(older_job)['job']['state'] == 'running'
        worker.control(older_job, 'pause', expected_state='running')
        worker.control(older_job, 'resume', expected_state='paused')
        assert not worker.run_next(repairs=True), (
            'The paused worker must return before its project is claimed again.'
        )
        assert worker.detail(older_job)['job']['state'] == 'queued'
        release.set()
        assert resumed.wait(10)
        assert worker.detail(older_job)['job']['state'] == 'completed'
    finally:
        release.set()
        worker.stop()


def test_correction_turns_use_retained_job_history(tmp_path):
    services = Services(tmp_path)
    worker = services.pipeline
    worker.cli = FixtureCli(services)
    older = queue_project_corrections(services, 'Older project', 2)
    newer = queue_project_corrections(services, 'Newer project', 1)
    assert worker.run_next(repairs=True)
    with services.workspace.repo.connection() as db:
        assert [
            row['project_id']
            for row in db.execute(
                "SELECT project_id FROM jobs WHERE kind='passage_fix' AND state='completed'"
            )
        ] == [older]
    restarted = Pipeline(services, worker.cli)
    assert restarted.run_next(repairs=True)
    with services.workspace.repo.connection() as db:
        assert [
            row['project_id']
            for row in db.execute("SELECT project_id FROM jobs WHERE kind='passage_fix' AND state='queued'")
        ] == [older]
        assert (
            db.execute(
                "SELECT state FROM jobs WHERE project_id=? AND kind='passage_fix'", (newer,)
            ).fetchone()[0]
            == 'completed'
        )


def test_new_batches_keep_translating_while_review_and_repair_run(tmp_path):
    services = Services(tmp_path)
    project = services.projects.create(
        ProjectCreate(
            title='Overlapping stages',
            text='\n\n'.join(['བོད་ ཡིག།'] * 6),
            auto_fix={'enabled': True, 'rounds': 1},
        ),
        'overlapping-stages',
    )
    first_review, next_review = threading.Event(), threading.Event()
    release_first, release_all = threading.Event(), threading.Event()
    new_translation, repair_started = threading.Event(), threading.Event()

    class OverlappingCli(FixtureCli):
        def execute(self, request_id, operation, prompt, *args, **kwargs):
            context = prompt['context']
            first_item = context.get('items', [{}])[0]
            member_context = {**context.get('shared', {}), **first_item.get('context', context)}
            if operation == 'translation' and member_context.get('repair'):
                repair_started.set()
                assert release_all.wait(10)
            if operation == 'translation' and context.get('items', [{}])[0].get('target_segment_id') == 5:
                new_translation.set()
                assert release_all.wait(10)
            if operation == 'review' and 'items' in context:
                item = {**context['shared'], **context['items'][0]['context']}
                if item['pair']['segment_id'] == 1 and not first_review.is_set():
                    first_review.set()
                    assert release_first.wait(10)
                if item['pair']['segment_id'] == 3:
                    next_review.set()
                    assert release_all.wait(10)
            return super().execute(request_id, operation, prompt, *args, **kwargs)

    worker = services.pipeline
    worker.cli = OverlappingCli(services)
    worker.cli.group_size = 2
    worker.start()
    try:
        assert first_review.wait(10)
        assert new_translation.wait(10), 'A later batch must start while the first review is still active.'
        release_first.set()
        assert next_review.wait(10)
        assert repair_started.wait(10), 'A repair must start while a new batch and a review are active.'
        assert worker.detail(project['job_id'])['job']['state'] == 'running'
    finally:
        release_first.set()
        release_all.set()
        worker.stop()


@pytest.mark.parametrize(('batch_size', 'yield_to_research'), [(2, False), (1, False), (2, True)])
def test_failed_review_keeps_other_editions_and_batches_moving(tmp_path, batch_size, yield_to_research):
    from test_research_memory import ResearchCli

    from kanava.contracts import ResearchInput
    from kanava.integrity import digest

    services = Services(tmp_path)
    with two_translations():
        project = services.projects.create(
            ProjectCreate(
                title='Failure isolation',
                text='\n\n'.join(['བོད་ ཡིག།'] * 4),
                max_parallel_segments=1,
                word_matching=True,
            ),
            'review-failure',
        )
    failed_edition, other_edition = [e['translation_edition_id'] for e in project['editions']]
    fixture = FixtureCli(services)
    fixture.group_size = batch_size
    fixture.fail_code = 'EXECUTION_TIMEOUT'
    fixture.review_outcome = 'pass'

    def fails(operation, prompt):
        if operation != 'review':
            return False
        context = prompt['context']
        pair = (
            {**context['shared'], **context['items'][0]['context']}['pair']
            if 'items' in context
            else context['pair']
        )
        return (pair['translation_edition_id'], pair['segment_id']) == (failed_edition, 1)

    def fail_and_queue(operation, prompt):
        failed = fails(operation, prompt)
        if yield_to_research and failed and sum(fails(op, p) for op, p in fixture.calls) == 3:
            services.research.prepare(
                project['project']['project_id'],
                ResearchInput(
                    operation_id='research-after-exhaustion',
                    action='lookup_word',
                    translation_edition_id=failed_edition,
                    segment_id=1,
                    side='source',
                    start=0,
                    end=4,
                    selected_text='བོད་',
                    base_text_sha256=digest('བོད་ ཡིག།'),
                    expected_revision=1,
                    expected_draft_sequence=0,
                ),
            )
        return failed

    fixture.fail_request = fail_and_queue
    worker = Pipeline(services, fixture)
    assert worker.run_next()
    if yield_to_research:
        assert worker.detail(project['job_id'])['job']['state'] == 'queued'
        worker.cli = ResearchCli(services)
        assert worker.run_next()
        worker.cli = fixture
        assert worker.run_next()
    detail = worker.detail(project['job_id'])
    assert detail['job']['state'] == 'failed' and detail['run']['error']['code'] == 'EXECUTION_TIMEOUT'
    assert detail['run']['completed_segments'] == 4 - batch_size
    for edition in (failed_edition, other_edition):
        for segment in range(1, 5):
            passage = services.editor.state(edition, segment)
            assert passage['head']
            assert bool(passage['reviews']) == (edition != failed_edition or segment > batch_size)
    reviews = [prompt for operation, prompt in fixture.calls if fails(operation, prompt)]
    assert len(reviews) == 3
    assert all(
        (prompt['request'], prompt['context']) == (reviews[0]['request'], reviews[0]['context'])
        for prompt in reviews
    )
    assert len(reviews[0]['context'].get('items', [None])) == batch_size
    fixture.fail_request = lambda *_: False
    fixture.calls.clear()
    worker.control(project['job_id'], 'retry')
    assert worker.run_next()
    assert worker.detail(project['job_id'])['job']['state'] == 'completed'
    assert len(fixture.calls) == 1 and fixture.calls[0][0] == 'review'
    assert (fixture.calls[0][1]['request'], fixture.calls[0][1]['context']) == (
        reviews[0]['request'],
        reviews[0]['context'],
    )
    assert fixture.calls[0][1]['previous_attempt_diagnostics']['error']['code'] == 'EXECUTION_TIMEOUT'


@pytest.mark.parametrize('interrupt', [False, True])
def test_failed_translation_batch_yields_to_other_groups_and_keeps_retry_budget(tmp_path, interrupt):
    services = Services(tmp_path)
    services.workspace.repo.account_id = 'account_test'
    project = services.projects.create(
        ProjectCreate(
            title='Failure isolation',
            text='\n\n'.join(['བོད་ ཡིག།'] * 4),
        ),
        'translation-failure',
    )
    fixture = FixtureCli(services)
    fixture.group_size = 2
    fixture.fail_code = 'EXECUTION_TIMEOUT'
    worker = Pipeline(services, fixture)
    interrupted = False

    def fails(operation, prompt):
        nonlocal interrupted
        if operation != 'translation' or prompt['context']['items'][0]['target_segment_id'] != 1:
            return False
        if interrupt and not interrupted:
            interrupted = True
            # Stop after the executor retained its evidence, before the step handles the result.
            worker.stopping.set()
        return True

    fixture.fail_request = fails
    assert worker.run_next()
    if interrupt:
        worker = Pipeline(services, fixture)
        worker.recover_jobs()
        assert worker.run_next()
    detail = worker.detail(project['job_id'])
    assert detail['run']['state'] == 'failed' and detail['run']['error']['code'] == 'EXECUTION_TIMEOUT'
    edition = project['editions'][0]['translation_edition_id']
    assert services.editor.state(edition, 1)['head'] is None
    assert services.editor.state(edition, 4)['head']
    translations = [p for op, p in fixture.calls if op == 'translation']
    starts = [p['context']['items'][0]['target_segment_id'] for p in translations]
    assert starts == ([1, 1, 3, 1] if interrupt else [1, 3, 1, 1])
    assert all(p == translations[0] for p, first in zip(translations, starts, strict=True) if first == 1)
    from kanava.history_pages import HistoryPages

    assert HistoryPages(services).job(project['job_id'], include_steps=False)['alert'] == {
        'state': 'queued',
        'attempts': 0,
        'error': None,
    }

    fixture.fail_request = lambda *_: False
    fixture.calls.clear()
    worker.control(project['job_id'], 'resume')
    assert worker.run_next()
    assert worker.detail(project['job_id'])['job']['state'] == 'completed'
    assert [p for op, p in fixture.calls if op == 'translation'] == [translations[0]]


@pytest.mark.parametrize('interrupt', [False, True])
def test_translation_batch_repair_receives_retained_candidate_and_validation_errors(tmp_path, interrupt):
    services = Services(tmp_path)
    project = services.projects.create(
        ProjectCreate(
            title='Batch repair evidence',
            word_matching=True,
            text='\n\n'.join(['བོད་ ཡིག།'] * 4),
        ),
        'batch-repair',
    )
    fixture = FixtureCli(services)
    fixture.group_size = 2
    worker = Pipeline(services, fixture)
    original = None

    def invalid_first(operation, result):
        nonlocal original
        if operation == 'translation' and original is None:
            result = result.model_copy(deep=True)
            group = result.items[0].outputs[0].alignment[0]
            group.kind, group.source_token_ids, group.reason = 'source_implicit', [], 'its'
            original = result.model_dump()
            if interrupt:
                worker.stopping.set()
        return result

    fixture.transform_result = invalid_first
    assert worker.run_next()
    if interrupt:
        worker = Pipeline(services, fixture)
        worker.recover_jobs()
        assert worker.run_next()
    assert worker.detail(project['job_id'])['job']['state'] == 'completed'
    translations = [prompt for operation, prompt in fixture.calls if operation == 'translation']
    retry = next(prompt for prompt in translations if 'previous_attempt_diagnostics' in prompt)
    repair = retry['previous_attempt_diagnostics']
    assert repair['error']['code'] == 'VALIDATION_FAILED'
    assert original['items'][0]['request_id'] in repair['error']['message']
    assert 'passage 1' in repair['error']['message']
    assert any(d['code'] == 'ALIGNMENT_KIND_INVALID' for d in repair['error']['diagnostics'])
    assert repair['candidate']['items'][0]['request_id'] == original['items'][0]['request_id']
    assert repair['candidate']['items'][0]['outputs'][0]['alignment'][0]['kind'] == 'source_implicit'
    assert retry['context'] == translations[0]['context'] and retry['request'] == translations[0]['request']
    edition = project['editions'][0]['translation_edition_id']
    assert services.editor.state(edition, 2)['head']['revision'] == 1


@pytest.mark.parametrize('interrupt', [False, True])
@pytest.mark.parametrize('failure', ['missing', 'duplicate', 'unexpected', 'malformed', 'invalid_anchor'])
def test_review_batch_retries_only_bad_members_with_retained_bindings(tmp_path, interrupt, failure):
    services = Services(tmp_path)
    project = services.projects.create(
        ProjectCreate(
            title='Review batch repair',
            text='\n\n'.join(['བོད་ ཡིག།'] * 4),
        ),
        'review-batch',
    )
    fixture = FixtureCli(services)
    fixture.group_size = 2
    worker = Pipeline(services, fixture)
    original = None

    def invalid_first(operation, result):
        nonlocal original
        if operation == 'review' and original is None:
            result = result.model_copy(deep=True)
            if failure == 'missing':
                result.items.pop()
            elif failure == 'duplicate':
                result.items.append(result.items[0].copy())
            elif failure == 'unexpected':
                result.items[0]['request_id'] = 'unrequested-item'
            elif failure == 'malformed':
                result.items[0]['findings'] = None
            else:
                result.items[0]['findings'][0]['source_token_ids'] = [999]
            original = result.model_dump()
            if interrupt:
                worker.stopping.set()
        return result

    fixture.transform_result = invalid_first
    assert worker.run_next()
    if interrupt:
        worker = Pipeline(services, fixture)
        worker.recover_jobs()
        assert worker.run_next()
    assert worker.detail(project['job_id'])['job']['state'] == 'completed'
    reviews = [p for op, p in fixture.calls if op == 'review']
    retry = next(p for p in reviews if 'items' not in p['context'])
    binding = reviews[0]['context']['items'][1 if failure == 'missing' else 0]
    assert retry['request']['request_id'] == binding['request_id']
    repair = retry['previous_attempt_diagnostics']
    expected_code = (
        'ALIGNMENT_REFERENCE_INVALID' if failure == 'invalid_anchor' else 'RESPONSE_ENVELOPE_INVALID'
    )
    assert repair['error']['code'] == expected_code
    assert len(reviews) == 3  # Two original batches and one individual recovery; no valid review is repeated.
    eid = project['editions'][0]['translation_edition_id']
    assert all(len(services.editor.state(eid, i)['reviews']) == 1 for i in range(1, 5))
    with services.workspace.repo.connection() as db:
        request = services.workspace.repo.load(db, binding['request_id'], kind='model_request')
        assert request == retry['request']
        warning = db.execute(
            "SELECT artifact_ref FROM events WHERE kind='pipeline.review_batch_warning'"
        ).fetchone()
        assert warning
        data = services.workspace.repo.document(db, warning[0])
        assert data['retry_request_ids'] == [binding['request_id']]
    client = TestClient(
        create_app(tmp_path, enable_workers=False),
        base_url='http://127.0.0.1:8743',
        headers={'X-Kanava-Client': 'agent-cli'},
    )
    page = client.get(f"/api/jobs/{project['job_id']}/failures-page").json()
    assert any(
        item.get('severity') == 'warning' and item['retry_request_ids'] == [binding['request_id']]
        for item in page['items']
    )
    assert (
        client.get(f"/api/jobs/{project['job_id']}/failures-page?after={page['next_after']}").json()['items']
        == []
    )


@pytest.mark.parametrize('job_kind', ['pipeline', 'review'])
@pytest.mark.parametrize('wake', ['automatic', 'retry', 'resume', 'pause_due'])
def test_review_format_exhaustion_requeues_automatically_without_repeating_valid_work(
    tmp_path, monkeypatch, job_kind, wake
):
    services = Services(tmp_path)
    project = services.projects.create(
        ProjectCreate(
            title='Automatic format recovery',
            text='\n\n'.join(['བོད་ ཡིག།'] * 4),
            auto_review=job_kind != 'review',
        ),
        'format-retry',
    )
    fixture = FixtureCli(services)
    fixture.group_size = 4 if job_kind == 'review' else 2
    fixture.review_outcome = 'pass'
    worker = Pipeline(services, fixture)
    if job_kind == 'review':
        # Use the normal post-commit review queue, including companion jobs.
        assert worker.run_next()
        services.management.update_pipeline(
            project['project']['project_id'],
            ProjectPipelineUpdate(operation_id='enable-reviews', stage='auto_review', enabled=True),
        )
        with services.workspace.repo.transaction() as db:
            job_id = db.execute(
                "SELECT id FROM jobs WHERE kind='review' ORDER BY created_at,id LIMIT 1"
            ).fetchone()[0]
    else:
        job_id = project['job_id']
    clock = 1000.0
    monkeypatch.setattr('kanava.pipeline.time.time', lambda: clock)
    fixture.fail_code = 'SCHEMA_INVALID'
    fixture.fail_request = lambda operation, prompt: (
        operation == 'review'
        and ('items' in prompt['context'] or prompt['context']['pair']['segment_id'] == 1)
    )
    assert worker.run_next()
    detail = worker.detail(job_id)
    assert detail['job']['state'] == 'queued' and detail['run']['current_stage'] == 'review_retry_wait'
    assert detail['run']['error'] is None
    eid = project['editions'][0]['translation_edition_id']
    assert not services.editor.state(eid, 1)['reviews']
    assert services.editor.state(eid, 2)['reviews']  # Its sibling finishes despite the format failure.
    for _ in range(8):
        if not worker.run_next():
            break
    else:
        pytest.fail('Format recovery spun instead of yielding the worker.')
    calls_before_wait = len(fixture.calls)
    assert not worker.run_next()  # Neither this job nor its owned companions can spin during the delay.
    assert len(fixture.calls) == calls_before_wait
    other = services.projects.create(
        ProjectCreate(title='Other work continues', text='བོད་ ཡིག།', auto_review=False), 'other-work'
    )
    assert worker.run_next() and worker.detail(other['job_id'])['job']['state'] == 'completed'
    calls_before_wait = len(fixture.calls)
    if wake == 'automatic':
        clock += 3600
    elif wake == 'retry':
        worker.control(
            job_id, 'retry', expected_state='queued'
        )  # Explicit retry bypasses the future deadline.
    else:
        worker.control(job_id, 'pause', expected_state='queued')
        if wake == 'pause_due':
            clock += 3600
        assert not worker.run_next()  # Even a due retry never overrides an explicit pause.
        worker.control(job_id, 'resume', expected_state='paused')
    worker = Pipeline(services, fixture)
    worker.recover_jobs()
    fixture.fail_request = lambda *_: False
    assert worker.run_next()
    assert worker.detail(job_id)['job']['state'] == 'completed'
    new_reviews = [prompt for op, prompt in fixture.calls[calls_before_wait:] if op == 'review']
    assert len(new_reviews) == 1 and new_reviews[0]['context']['pair']['segment_id'] == 1
    assert all(len(services.editor.state(eid, sid)['reviews']) == 1 for sid in range(1, 5))


def test_review_batch_wire_schema_stays_strict_while_invalid_members_are_retained():
    from kanava.batch_processing import BatchResponse, ReviewBatchResponse, ReviewItem
    from kanava.integrity import json_bytes

    assert ReviewBatchResponse.model_json_schema() == BatchResponse[ReviewItem].model_json_schema()
    raw = {'items': [{'request_id': 'bad-member', 'outcome': None, 'findings': None}]}
    assert json.loads(json_bytes(ReviewBatchResponse.model_validate(raw))) == raw


def test_sign_in_during_saved_review_requeues_failed_translation(tmp_path, monkeypatch):
    services, project = parallel_project(tmp_path, 1, 2)
    review_started, finish_review, auth_failed = (threading.Event() for _ in range(3))
    auth = tmp_path / 'auth.json'
    auth.touch()
    monkeypatch.setenv('CODEX_HOME', str(tmp_path))
    failed_at = datetime(2026, 1, 1, tzinfo=UTC).timestamp()
    clock = failed_at
    monkeypatch.setattr(
        'kanava.pipeline.now',
        lambda: datetime.fromtimestamp(clock, UTC).isoformat(timespec='milliseconds').replace('+00:00', 'Z'),
    )
    os.utime(auth, (failed_at - 1, failed_at - 1))

    class RefreshingCli(FixtureCli):
        signed_in = False

        def execute(self, request_id, operation, prompt, *args, **kwargs):
            if operation == 'review':
                review_started.set()
                assert finish_review.wait(15)
            if (
                operation == 'translation'
                and prompt['request']['target_segment_id'] == 2
                and not self.signed_in
            ):
                assert review_started.wait(15)
                fail('AUTHENTICATION_REQUIRED', CODEX_SESSION_REJECTED)
            return super().execute(request_id, operation, prompt, *args, **kwargs)

    fixture = RefreshingCli(services)
    worker = Pipeline(services, fixture)
    update = worker.update_run

    def observe(run, **changes):
        result = update(run, **changes)
        if changes.keys() == {'error'} and changes['error'].message == CODEX_SESSION_REJECTED:
            auth_failed.set()
        return result

    monkeypatch.setattr(worker, 'update_run', observe)
    jid = project['job_id']
    with ThreadPoolExecutor(max_workers=1) as driver:
        future = driver.submit(worker.run_next)
        try:
            assert auth_failed.wait(15), worker.detail(jid)
            assert worker.detail(jid)['job']['state'] == 'running'
            os.utime(auth, (failed_at + 1, failed_at + 1))
            clock = failed_at + 2
            fixture.signed_in = True
        finally:
            finish_review.set()
        assert future.result(15)
    queued = worker.detail(jid)
    assert queued['job']['state'] == queued['run']['state'] == 'queued'
    assert queued['run']['completed_segments'] == 1 and queued['run']['error'] is None
    failed_step = next(step for step in queued['steps'] if step['key'] == 'translation:2')
    assert worker.run_next()
    finished = worker.detail(jid)
    assert finished['job']['state'] == 'completed'
    resumed_step = next(step for step in finished['steps'] if step['key'] == 'translation:2')
    assert resumed_step['request_id'] == failed_step['request_id']


def test_parallel_window_bounds_requests_and_covers_every_passage(tmp_path):
    services, project = parallel_project(tmp_path, 3, 6)

    class ConcurrentCli(FixtureCli):
        def __init__(self, services):
            super().__init__(services)
            self.barrier, self.lock = threading.Barrier(3), threading.Lock()
            self.active = {'translation': 0, 'review': 0}
            self.maximum = self.active.copy()

        def execute(self, request_id, operation, prompt, *args, **kwargs):
            if operation not in self.active:
                return super().execute(request_id, operation, prompt, *args, **kwargs)
            with self.lock:
                self.active[operation] += 1
                self.maximum[operation] = max(self.maximum[operation], self.active[operation])
            try:
                if operation == 'translation':
                    self.barrier.wait(timeout=5)
                return super().execute(request_id, operation, prompt, *args, **kwargs)
            finally:
                with self.lock:
                    self.active[operation] -= 1

    fixture = ConcurrentCli(services)
    pipeline = Pipeline(services, fixture)
    assert pipeline.run_next()
    detail = pipeline.detail(project['job_id'])
    assert detail['run']['state'] == 'completed', detail
    assert detail['run']['max_parallel_segments'] == 3
    assert detail['run']['completed_segments'] == 6
    assert fixture.maximum == {'translation': 3, 'review': 1}
    assert not any(fixture.active.values())
    assert [op for op, _ in fixture.calls].count('translation') == 6
    with services.workspace.repo.connection() as db:
        assert db.execute('SELECT count(*) FROM revisions').fetchone()[0] == 12
        assert db.execute("SELECT count(*) FROM records WHERE kind='review'").fetchone()[0] == 12
        assert db.execute('SELECT count(*) FROM ready').fetchone()[0] == 0


def test_parallel_pause_rejects_all_inflight_responses_and_resume_reuses_work(tmp_path):
    services, project = parallel_project(tmp_path, 3, 6)

    class PausingCli(FixtureCli):
        gated = True
        barrier, release = threading.Barrier(4), threading.Event()

        def execute(self, request_id, operation, prompt, *args, **kwargs):
            if self.gated and operation == 'translation':
                self.barrier.wait(timeout=5)
                assert self.release.wait(timeout=5)
            return super().execute(request_id, operation, prompt, *args, **kwargs)

    fixture = PausingCli(services)
    pipeline = Pipeline(services, fixture)
    with ThreadPoolExecutor(max_workers=1) as driver:
        future = driver.submit(pipeline.run_next)
        fixture.barrier.wait(timeout=5)
        try:
            pipeline.control(project['job_id'], 'pause')
        finally:
            fixture.release.set()
        assert future.result(timeout=5)
    assert pipeline.detail(project['job_id'])['run']['state'] == 'paused'
    with services.workspace.repo.connection() as db:
        assert db.execute('SELECT count(*) FROM revisions').fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM token_index WHERE side='source'").fetchone()[0] == 3
    fixture.gated = False
    pipeline.control(project['job_id'], 'resume')
    assert pipeline.run_next()
    assert pipeline.detail(project['job_id'])['run']['state'] == 'completed'
    assert [op for op, _ in fixture.calls].count('translation') == 6
    with services.workspace.repo.connection() as db:
        assert db.execute('SELECT count(*) FROM revisions').fetchone()[0] == 12


def test_parallel_block_cancels_sibling_before_join_and_retry_keeps_completed_passages(tmp_path):
    services, project = parallel_project(tmp_path, 2, 4)

    class BlockingCli(FixtureCli):
        blocked = True
        barrier = threading.Barrier(2)
        sibling_cancelled = threading.Event()

        def execute(self, request_id, operation, prompt, *args, **kwargs):
            segment = prompt['request'].get('target_segment_id')
            if self.blocked and operation == 'translation' and segment in {3, 4}:
                self.barrier.wait(timeout=5)
                if segment == 4:
                    assert self._await_cancel(kwargs['cancel'])
                    self.sibling_cancelled.set()
            return super().execute(request_id, operation, prompt, *args, **kwargs)

        @staticmethod
        def _await_cancel(cancel):
            for _ in range(100):
                if cancel.wait(0.05):
                    return True
            return False

    fixture = BlockingCli(services)
    fixture.fail_request = lambda operation, prompt: (
        fixture.blocked and operation == 'translation' and prompt['request']['target_segment_id'] == 3
    )
    pipeline = Pipeline(services, fixture)
    assert pipeline.run_next()
    detail = pipeline.detail(project['job_id'])
    assert detail['run']['state'] == 'blocked', detail
    assert detail['run']['error']['code'] == 'RATE_LIMITED'
    assert fixture.sibling_cancelled.is_set()
    with services.workspace.repo.connection() as db:
        assert db.execute('SELECT count(*) FROM revisions').fetchone()[0] == 4
        assert db.execute("SELECT count(*) FROM token_index WHERE side='source'").fetchone()[0] == 4
    fixture.blocked = False
    pipeline.control(project['job_id'], 'retry')
    assert pipeline.run_next()
    detail = pipeline.detail(project['job_id'])
    assert detail['run']['state'] == 'completed', detail
    assert detail['run']['completed_segments'] == 4
    assert sorted(
        prompt['request']['target_segment_id'] for op, prompt in fixture.calls if op == 'translation'
    ) == [1, 2, 3, 3, 4]
    with services.workspace.repo.connection() as db:
        assert db.execute('SELECT count(*) FROM revisions').fetchone()[0] == 8
        assert db.execute("SELECT count(*) FROM records WHERE kind='review'").fetchone()[0] == 8


def test_parallel_default_keeps_existing_request_hashes_and_payloads(queued):
    from pydantic import ValidationError

    from kanava.contracts import ProcessInput

    _, pipeline, _, project = queued
    assert 'max_parallel_segments' not in ProjectCreate(text='བོད་').model_dump()
    assert (
        'max_parallel_segments'
        not in ProcessInput(source_edition_id='source', edition_ids=['edition']).model_dump()
    )
    for invalid in (0, 17):
        with pytest.raises(ValidationError):
            ProjectCreate(text='བོད་', max_parallel_segments=invalid)
        with pytest.raises(ValidationError):
            ProcessInput(source_edition_id='source', edition_ids=['edition'], max_parallel_segments=invalid)
    assert pipeline.run_next()
    detail = pipeline.detail(project['job_id'])
    assert 'max_parallel_segments' not in json.loads(detail['job']['payload'])
    assert 'max_parallel_segments' not in detail['run']


def test_pause_between_stage_check_and_phonetics_write_prevents_promotion(queued, monkeypatch):
    services, pipeline, _, project = queued
    generate = pipeline.phonetics.generate

    def paused_before_write(*args, **kwargs):
        pipeline.control(project['job_id'], 'pause')
        return generate(*args, **kwargs)

    monkeypatch.setattr(pipeline.phonetics, 'generate', paused_before_write)
    assert pipeline.run_next()
    assert pipeline.detail(project['job_id'])['job']['state'] == 'paused'
    with services.workspace.repo.connection() as db:
        assert db.execute('SELECT count(*) FROM revisions').fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM records WHERE kind='phonetic_revision'").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM records WHERE kind='policy_check'").fetchone()[0] == 0


def test_rolling_window_uses_free_slot_while_earliest_passage_remains_busy(tmp_path):
    services, project = parallel_project(tmp_path, 2, 4)

    class SlowFirstCli(FixtureCli):
        advanced, release = threading.Event(), threading.Event()

        def execute(self, request_id, operation, prompt, *args, **kwargs):
            if operation == 'translation' and prompt['request']['target_segment_id'] == 1:
                assert self.release.wait(timeout=5)
            if operation == 'translation' and prompt['request']['target_segment_id'] == 3:
                self.advanced.set()
            return super().execute(request_id, operation, prompt, *args, **kwargs)

    fixture = SlowFirstCli(services)
    pipeline = Pipeline(services, fixture)
    with ThreadPoolExecutor(max_workers=1) as driver:
        future = driver.submit(pipeline.run_next)
        try:
            assert fixture.advanced.wait(timeout=5), (
                'A free slot must process passage 3 while passage 1 is still busy.'
            )
            detail = pipeline.detail(project['job_id'])
            assert detail['run']['current_segment'] == 1
            assert services.editor.state(project['editions'][0]['translation_edition_id'], 2)['head']
        finally:
            fixture.release.set()
        assert future.result(timeout=5)
    assert pipeline.detail(project['job_id'])['run']['state'] == 'completed'
    assert [op for op, _ in fixture.calls].count('translation') == 4


def test_rolling_window_stops_dispatch_for_interactive_work_and_drains_before_yield(tmp_path, monkeypatch):
    from test_research_memory import ResearchCli

    from kanava.contracts import ResearchInput
    from kanava.integrity import digest

    services, project = parallel_project(tmp_path, 2, 4)

    class InteractiveCli(FixtureCli):
        queued, release = threading.Event(), threading.Event()
        research_job = None

        def execute(self, request_id, operation, prompt, *args, **kwargs):
            if operation == 'translation' and prompt['request']['target_segment_id'] == 1:
                assert self.release.wait(timeout=5)
            return super().execute(request_id, operation, prompt, *args, **kwargs)

    fixture = InteractiveCli(services)
    pipeline = Pipeline(services, fixture)
    generate = pipeline.phonetics.generate

    def enqueue(source_id, segment_id, **kwargs):
        result = generate(source_id, segment_id, **kwargs)
        if segment_id == 2 and fixture.research_job is None:
            fixture.research_job = services.research.prepare(
                project['project']['project_id'],
                ResearchInput(
                    operation_id='interactive-window',
                    action='lookup_word',
                    translation_edition_id=project['editions'][0]['translation_edition_id'],
                    segment_id=2,
                    side='source',
                    start=0,
                    end=4,
                    selected_text='བོད་',
                    base_text_sha256=digest('བོད་ ཡིག།'),
                    expected_revision=1,
                    expected_draft_sequence=0,
                ),
            )
            fixture.queued.set()
        return result

    monkeypatch.setattr(pipeline.phonetics, 'generate', enqueue)
    with ThreadPoolExecutor(max_workers=1) as driver:
        future = driver.submit(pipeline.run_next)
        try:
            assert fixture.queued.wait(timeout=5)
            assert not future.done(), 'The pipeline must retain ownership until the slow passage drains.'
            assert pipeline.detail(project['job_id'])['job']['state'] == 'running'
        finally:
            fixture.release.set()
        assert future.result(timeout=5)
    detail = pipeline.detail(project['job_id'])
    assert detail['job']['state'] == 'queued'
    assert services.editor.state(project['editions'][0]['translation_edition_id'], 1)['head']
    assert services.editor.state(project['editions'][0]['translation_edition_id'], 2)['head']
    assert {
        prompt['request']['target_segment_id'] for op, prompt in fixture.calls if op == 'translation'
    } == {1, 2}
    pipeline.cli = ResearchCli(services)
    assert pipeline.run_next()
    assert pipeline.detail(fixture.research_job['job_id'])['job']['state'] == 'completed'
    pipeline.cli = fixture
    assert pipeline.run_next()
    assert pipeline.detail(project['job_id'])['job']['state'] == 'completed'
    assert [op for op, _ in fixture.calls].count('translation') == 4


def test_interactive_job_runs_before_saved_review_backlog(tmp_path, monkeypatch):
    from test_research_memory import ResearchCli

    from kanava.contracts import ResearchInput
    from kanava.integrity import digest

    services, project = parallel_project(tmp_path, 1, 4)
    edition_id = project['editions'][0]['translation_edition_id']
    last_translation, reviewing, release = (threading.Event() for _ in range(3))

    class SlowReviewCli(FixtureCli):
        def execute(self, request_id, operation, prompt, *args, **kwargs):
            if operation == 'review' and not reviewing.is_set():
                reviewing.set()
                assert release.wait(15)
            return super().execute(request_id, operation, prompt, *args, **kwargs)

    fixture = SlowReviewCli(services)
    worker = Pipeline(services, fixture)
    generate = worker.phonetics.generate

    def track(source_id, segment_id, **kwargs):
        result = generate(source_id, segment_id, **kwargs)
        if segment_id == 4:
            last_translation.set()
        return result

    monkeypatch.setattr(worker.phonetics, 'generate', track)
    with ThreadPoolExecutor(max_workers=1) as driver:
        future = driver.submit(worker.run_next)
        try:
            assert reviewing.wait(15) and last_translation.wait(15)
            research_job = services.research.prepare(
                project['project']['project_id'],
                ResearchInput(
                    operation_id='interactive-review-backlog',
                    action='lookup_word',
                    translation_edition_id=edition_id,
                    segment_id=4,
                    side='source',
                    start=0,
                    end=4,
                    selected_text='བོད་',
                    base_text_sha256=digest('བོད་ ཡིག།'),
                    expected_revision=1,
                    expected_draft_sequence=0,
                ),
            )
        finally:
            release.set()
        assert future.result(15)
    detail = worker.detail(project['job_id'])
    assert detail['job']['state'] == 'queued' and detail['run']['completed_segments'] == 1
    worker.cli = ResearchCli(services)
    assert worker.run_next()
    assert worker.detail(research_job['job_id'])['job']['state'] == 'completed'
    worker.cli = fixture
    assert worker.run_next()
    assert worker.detail(project['job_id'])['job']['state'] == 'completed'
    assert [op for op, _ in fixture.calls].count('translation') == 4
    assert [op for op, _ in fixture.calls].count('review') == 8


def test_repair_projection_preserves_every_nonnull_value_without_mutation():
    from pydantic import BaseModel

    from kanava.errors import KanavaError
    from kanava.pipeline import _repair_diagnostics

    class Candidate(BaseModel):
        data: dict

    original = {
        'text': 'བོད་ \u00a0its',
        'optional': None,
        'empty': '',
        'zero': 0,
        'flag': False,
        'list': [None, {'reason': None, 'source_token_ids': [], 'target_spans': [{'start': 0, 'end': 3}]}],
        'nested': {'null': None, 'other': {'null': None, 'kept': 'exact'}},
    }
    candidate = Candidate(data=original)
    before = candidate.model_dump_json()
    repair = _repair_diagnostics(KanavaError('VALIDATION_FAILED', 'Fresh validation.'), candidate)
    assert repair['candidate']['data'] == {
        'text': original['text'],
        'empty': '',
        'zero': 0,
        'flag': False,
        'list': [None, {'source_token_ids': [], 'target_spans': [{'start': 0, 'end': 3}]}],
        'nested': {'other': {'kept': 'exact'}},
    }
    assert candidate.model_dump_json() == before
    assert 'mean null' in repair['instruction'] and 'full response schema' in repair['instruction']


@pytest.mark.parametrize('retained_valid,repair_timeout', [(False, False), (False, True), (True, False)])
def test_failed_step_reuses_completed_candidate_before_failed_preflight(
    queued, monkeypatch, retained_valid, repair_timeout
):
    from kanava.errors import KanavaError

    services, pipeline, fixture, project = queued
    commit = services.translations.commit
    checked = []

    def validate(request_id, attempt_id, value, **kwargs):
        checked.append(attempt_id)
        if retained_valid and len(checked) == 1:
            # A valid response can outlive a temporary acceptance failure too.
            raise KanavaError('VALIDATION_FAILED', 'Temporary fixture validation failure.')
        return commit(request_id, attempt_id, value, **kwargs)

    monkeypatch.setattr(services.translations, 'commit', validate)

    def invalid_first(operation, result):
        if (
            not retained_valid
            and operation == 'translation'
            and len([op for op, _ in fixture.calls if op == 'translation']) == 1
        ):
            result = result.model_copy(deep=True)
            result.outputs[0].alignment[0].kind = 'source_implicit'
            result.outputs[0].alignment[0].source_token_ids = []
            result.outputs[0].alignment[0].reason = 'its'
        return result

    fixture.transform_result = invalid_first
    fixture.fail_request = lambda operation, prompt: (
        operation == 'translation' and len([op for op, _ in fixture.calls if op == 'translation']) == 2
    )
    fixture.fail_code = 'CONTEXT_TOO_LARGE'
    assert pipeline.run_next()
    detail = pipeline.detail(project['job_id'])
    assert detail['job']['state'] == 'blocked', detail
    step = next(item for item in detail['steps'] if item['key'] == 'translation:1')
    assert step['state'] == 'failed' and step['error']['code'] == 'CONTEXT_TOO_LARGE'
    assert len(step['attempt_ids']) == 2
    with services.workspace.repo.connection() as db:
        retained = services.workspace.repo.load(db, step['attempt_ids'][0], ExecutionRecord, 'execution')
        retained_bytes = services.workspace.repo.content(db, retained.response_ref)
        original_candidate = json.loads(retained_bytes)
        preflight_failure = services.workspace.repo.load(
            db, step['attempt_ids'][1], ExecutionRecord, 'execution'
        )
        assert retained.status == 'completed' and retained.context_verified
        assert preflight_failure.status == 'failed'
    calls_before = len(fixture.calls)
    fixture.transform_result = None
    fixture.fail_request = lambda operation, prompt: (
        repair_timeout
        and operation == 'translation'
        and len([op for op, _ in fixture.calls if op == 'translation']) == 3
    )
    fixture.fail_code = 'EXECUTION_TIMEOUT'
    pipeline.control(project['job_id'], 'retry')
    assert pipeline.run_next()
    assert pipeline.detail(project['job_id'])['job']['state'] == 'completed'
    # The exact retained execution is revalidated before any new model call.
    assert checked[:2] == [retained.attempt_id, retained.attempt_id]
    resumed_translations = [prompt for op, prompt in fixture.calls[calls_before:] if op == 'translation']
    if retained_valid:
        assert [prompt['request']['target_segment_id'] for prompt in resumed_translations] == [2]
    else:
        repair = resumed_translations[0]['previous_attempt_diagnostics']
        assert repair['error']['code'] == 'VALIDATION_FAILED'
        if repair_timeout:
            assert resumed_translations[1]['previous_attempt_diagnostics'] == repair
        assert (
            repair['candidate']['outputs'][0]['target_text']
            == original_candidate['outputs'][0]['target_text']
        )
        alignment = repair['candidate']['outputs'][0]['alignment'][0]
        assert (
            alignment['kind'] == 'source_implicit'
            and alignment['source_token_ids'] == []
            and alignment['reason'] == 'its'
        )
        assert 'transliteration_tag' not in alignment
        original_prompt = next(prompt for op, prompt in fixture.calls if op == 'translation')
        assert resumed_translations[0]['context'] == original_prompt['context']
        assert resumed_translations[0]['request'] == original_prompt['request']
    with services.workspace.repo.connection() as db:
        assert services.workspace.repo.content(db, retained.response_ref) == retained_bytes
        assert db.execute('SELECT count(*) FROM revisions').fetchone()[0] == 4


@pytest.mark.parametrize('legacy_model', ['gpt-6-astra', 'gpt-6.1-sol'])
def test_legacy_translation_request_resumes_on_sol_max_without_rewriting_history(
    queued, monkeypatch, legacy_model
):
    from kanava.contracts import ExecutionProfile

    s, pipeline, fixture, project = queued
    repo = s.workspace.repo
    original = repo.artifact

    def legacy_artifact(db, value, media_type=None, **options):
        if isinstance(value, ExecutionProfile):
            value = {**value.model_dump(), 'model': legacy_model, 'reasoning': 'xhigh'}
        return original(db, value, media_type, **options)

    fixture.fail_operation = 'translation'
    with monkeypatch.context() as legacy:
        legacy.setattr(repo, 'artifact', legacy_artifact)
        assert pipeline.run_next()
    detail = pipeline.detail(project['job_id'])
    assert detail['run']['state'] == 'blocked'
    step = next(step for step in detail['steps'] if step['operation'] == 'translation')
    with repo.connection() as db:
        request = repo.load(db, step['request_id'])
        legacy_ref = request['execution_profile_ref']
        legacy_profile = repo.document(db, legacy_ref)
        assert (legacy_profile['model'], legacy_profile['reasoning']) == (legacy_model, 'xhigh')
    fixture.fail_operation = None
    pipeline.control(project['job_id'], 'retry')
    assert pipeline.run_next()
    detail = pipeline.detail(project['job_id'])
    assert detail['run']['state'] == 'completed', detail
    with repo.connection() as db:
        assert repo.load(db, step['request_id']) == request
        assert repo.document(db, legacy_ref) == legacy_profile
        step = repo.entity(db, step['step_id'])[0]
        execution = repo.load(db, step['attempt_ids'][-1])
        profile = repo.document(db, execution['execution_profile_ref'])
        assert (profile['model'], profile['reasoning']) == ('gpt-6.2-sol', 'max')
        assert execution['execution_profile_ref'] != legacy_ref
        assert db.execute('SELECT count(*) FROM ready').fetchone()[0] == 0
