"""Verify durable project controls and Final Edit through the native API and worker."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from kanava.api import create_app
from kanava.contracts import GlossaryEntry, PolicyInput
from kanava.pipeline import Interrupted
from tests.test_pipeline import FixtureCli


class EditorialCli(FixtureCli):
    questions = False
    edit = 'A Tibetan text.'

    def value(self, request_id, operation, prompt, model):
        if operation == 'review' and 'items' not in prompt['context']:
            return model.model_validate({'outcome': 'pass', 'findings': []})
        if operation == 'final_edit':
            return model.model_validate({'coverage': [p['segment_id'] for p in prompt['context']['passages']],
                'edits': [] if self.questions or prompt['context']['passages'][0]['read_only'] else [
                    {'segment_id': 1, 'text': self.edit, 'reason': 'Plain phrasing.'}],
                'queries': [{'segment_id': 1, 'affected_text': 'Tibetan text', 'question': 'Confirm the register.'}]
                if self.questions else []})
        return super().value(request_id, operation, prompt, model)


@pytest.fixture
def app(tmp_path):
    api = create_app(tmp_path, allowed_hosts=['testserver'], enable_workers=False)
    services = api.state.services
    services.pipeline.cli = EditorialCli(services)
    with TestClient(api, headers={'X-Kanava-Client': 'pipeline-fixture'}) as client:
        yield client, services.pipeline


def create(client, **options):
    response = client.post('/api/projects', headers={'X-Operation-Id': str(uuid4())},
        json={'title': 'Final edit fixture', 'text': 'བོད་ ཡིག།\n\nབོད་ ཡིག།', **options})
    assert response.status_code == 200, response.text
    return response.json()


def toggle(client, project, stage, enabled, operation_id=None):
    result = client.patch(f'/api/projects/{project}/pipeline', json={
        'operation_id': operation_id or str(uuid4()), 'stage': stage, 'enabled': enabled})
    assert result.status_code == 200, result.text
    return result.json()


def run_all(pipeline):
    for _ in range(12):
        if not pipeline.run_next():
            return
    pytest.fail('Pipeline did not settle.')


def final_jobs(client, project):
    return [j for j in client.get(f'/api/projects/{project}/jobs').json() if j['kind'] == 'final_edit']


def test_translate_and_review_switches_use_the_same_durable_state(app):
    client, pipeline = app
    project = create(client, auto_translate=False, auto_review=False, auto_fix={'enabled': False, 'rounds': 5})
    pid = project['project']['project_id']
    jid = project['job_id']
    assert client.get(f'/api/projects/{pid}/status').json()['pipeline'] == {
        'auto_translate': False, 'auto_review': False, 'auto_fix': False, 'final_edit': False}
    assert not pipeline.run_next()
    enabled = toggle(client, pid, 'auto_translate', True, 'start-translation')
    assert toggle(client, pid, 'auto_translate', True, 'start-translation') == enabled
    assert pipeline.run_next()
    assert pipeline.detail(jid)['run']['current_stage'] == 'translation_complete'
    assert {kind for kind, _ in pipeline.cli.calls} == {'segmentation', 'translation'}
    assert not pipeline.run_next()
    toggle(client, pid, 'auto_review', True)
    run_all(pipeline)
    assert [op for op, _ in pipeline.cli.calls].count('translation') == 2
    eid = project['editions'][0]['translation_edition_id']
    assert client.get(f'/api/editions/{eid}/segments/1').json()['reviews'][0]['outcome'] == 'pass'
    assert toggle(client, pid, 'auto_fix', True)['project']['auto_fix'] == {'enabled': True, 'rounds': 5}
    assert client.get(f'/api/projects/{pid}/pipeline').json() == client.get(f'/api/projects/{pid}').json()['pipeline']


def test_legacy_paused_initial_job_and_explicit_manual_pause(app):
    client, pipeline = app
    project = create(client, auto_process=False)
    pid, jid = project['project']['project_id'], project['job_id']
    assert not client.get(f'/api/projects/{pid}/pipeline').json()['auto_translate']
    toggle(client, pid, 'auto_translate', True)
    pipeline.control(jid, 'pause')
    toggle(client, pid, 'auto_translate', False)
    toggle(client, pid, 'auto_translate', True)
    assert pipeline.detail(jid)['job']['state'] == 'paused'
    pipeline.control(jid, 'resume')
    toggle(client, pid, 'auto_translate', False)
    assert pipeline.detail(jid)['job']['state'] == 'queued'


def test_final_edit_carries_open_comments_and_keeps_reviewed_text(app):
    client, pipeline = app
    project = create(client, final_edit=True, include_word_translation=True)
    pid = project['project']['project_id']
    edition = next(e for e in project['editions'] if e['purpose'] == 'readable')
    eid, version = edition['translation_edition_id'], edition['text_version_id']
    note_path = f'/api/projects/{pid}/annotations/note-final-edit'
    annotation = {'type': 'editorial', 'body': 'Confirm the register.', 'text_version_id': version,
                  'segment_id': 1, 'translation_edition_id': eid}
    assert pipeline.run_next()
    note = client.put(note_path, json={'operation_id': 'note-open', 'expected_revision': 0, 'annotation': annotation})
    assert note.status_code == 200, note.text
    run_all(pipeline)
    job, = final_jobs(client, pid)
    assert pipeline.detail(job['id'])['run']['current_stage'] == 'final_edit_ready'
    state = client.get(f'/api/editions/{eid}/segments/1').json()
    suggestion, = state['proposals']
    assert suggestion['old_text'] == state['head']['target_text'] == 'Tibetan text.'
    assert suggestion['reason'].startswith('Final edit')
    assert suggestion['new_text'] == 'A Tibetan text.'
    assert state['draft'] is None and not state['ready']
    word, = [e['translation_edition_id'] for e in project['editions'] if e['purpose'] == 'close']
    assert not client.get(f'/api/editions/{word}/segments/1').json()['proposals']
    assert not pipeline.run_next()


def test_model_queries_are_retained_without_repeating_the_final_edit(app):
    client, pipeline = app
    pipeline.cli.questions = True
    project = create(client, final_edit=True)
    pid = project['project']['project_id']
    eid = project['editions'][0]['translation_edition_id']
    run_all(pipeline)
    job, = final_jobs(client, pid)
    assert pipeline.detail(job['id'])['run']['current_stage'] == 'final_edit_held'
    assert not client.get(f'/api/editions/{eid}/segments/1').json()['proposals']
    notes = pipeline.s.annotations.list(pid, eid, 1)
    note, = notes
    assert note['actor'] == 'agent' and note['state'] == 'open' and note['execution_ref']
    assert not pipeline.run_next()


@pytest.mark.parametrize('review_state', ['pass', 'uncertain', 'missing', 'discouraged'])
def test_final_edit_carries_reviewed_policy_findings_and_waits_only_for_missing_coverage(app, review_state):
    client, pipeline = app
    pipeline.s.policies.save('plural-policy', PolicyInput(name='Policy with a singular term', scope='global',
        entries=[GlossaryEntry(entry_id='text-term', headword='ཡིག', preferred='text',
            discouraged=['texts'] if review_state == 'discouraged' else [])]), 'plural-policy-import')
    pipeline.cli.edit = 'These Tibetan texts.'

    def inflected(operation, value):
        if operation == 'translation':
            for output in value.outputs:
                output.target_text = 'Tibetan texts.'
                output.alignment[0].target_spans[0].end = len(output.target_text)
        elif operation == 'review' and review_state == 'uncertain':
            value = type(value).model_validate({**value.model_dump(), 'outcome': 'uncertain',
                'findings': [{'code': 'terminology', 'note': 'This usage is unresolved.',
                    'source_token_ids': [2], 'target_spans': [], 'suggestion': None}]})
        return value

    pipeline.cli.transform_result = inflected
    project = create(client, final_edit=True, auto_review=review_state != 'missing')
    pid, eid = project['project']['project_id'], project['editions'][0]['translation_edition_id']
    run_all(pipeline)
    jobs = final_jobs(client, pid)
    assert bool(jobs) == (review_state != 'missing')
    if review_state in {'uncertain', 'discouraged'}:
        assert jobs[0]['state'] == 'completed'
        assert not client.get(f'/api/editions/{eid}/segments/1').json()['proposals']
    state = client.get(f'/api/editions/{eid}/segments/1').json()
    assert state['terminology_findings'] and not state['ready']
    if review_state == 'discouraged':
        assert any(f['code'] == 'DISCOURAGED_RENDERING' for f in state['terminology_findings'])
    if review_state == 'pass':
        context = next(prompt['context'] for operation, prompt in pipeline.cli.calls if operation == 'final_edit')
        passage = context['passages'][0]
        assert passage['reviewed_policy_warnings'] == state['terminology_findings']
        assert passage['review_event_id'] == state['reviews'][-1]['review_event_id']
        assert passage['english'] == 'Tibetan texts.'


def test_in_flight_edit_cannot_publish_after_a_new_comment(app):
    client, pipeline = app
    project = create(client, final_edit=True)
    pid = project['project']['project_id']
    eid = project['editions'][0]['translation_edition_id']
    assert pipeline.run_next()

    def add_comment(operation):
        if operation == 'final_edit':
            response = client.put(f'/api/projects/{pid}/annotations/late-comment', json={
                'operation_id': 'open-late', 'expected_revision': 0,
                'annotation': {'type': 'editorial', 'body': 'Hold for source review.'}})
            assert response.status_code == 200, response.text

    pipeline.cli.during_call = add_comment
    run_all(pipeline)
    jobs = final_jobs(client, pid)
    assert sorted(job['state'] for job in jobs) == ['cancelled', 'completed']
    assert len(client.get(f'/api/editions/{eid}/segments/1').json()['proposals']) == 1


def test_final_edit_retry_after_suggestion_commit_reuses_the_result(app, monkeypatch):
    client, pipeline = app
    project = create(client, final_edit=True)
    pid = project['project']['project_id']
    eid = project['editions'][0]['translation_edition_id']
    assert pipeline.run_next()
    step_finish = pipeline._step_finish

    def interrupt(step, result):
        if step.operation == 'final_edit':
            raise Interrupted()
        return step_finish(step, result)

    with monkeypatch.context() as crash:
        crash.setattr(pipeline, '_step_finish', interrupt)
        assert pipeline.run_next()
    pipeline.recover_jobs()
    run_all(pipeline)
    assert [op for op, _ in pipeline.cli.calls].count('final_edit') == 1
    assert len(client.get(f'/api/editions/{eid}/segments/1').json()['proposals']) == 1
    job, = final_jobs(client, pid)
    assert job['state'] == 'completed'


def test_review_reopened_after_an_edit_makes_its_suggestion_stale(app):
    client, pipeline = app
    project = create(client, final_edit=True)
    pid = project['project']['project_id']
    eid = project['editions'][0]['translation_edition_id']
    run_all(pipeline)
    state_path = f'/api/editions/{eid}/segments/1'
    state = client.get(state_path).json()
    proposal, = state['proposals']
    note = client.put(f'/api/projects/{pid}/annotations/reopened-review', json={
        'operation_id': 'reopen-review', 'expected_revision': 0,
        'annotation': {'type': 'editorial', 'body': 'Check this reading again.'}})
    assert note.is_success, note.text
    decision = client.post('/api/proposals/decide', json={
        'operation_id': 'try-stale-edit', 'client_id': 'editor', 'decision': 'accept',
        'proposal_ids': [proposal['proposal_id']]})
    assert decision.status_code == 409 and decision.json()['code'] == 'PROPOSAL_STALE'
    assert client.get(state_path).json()['draft'] is None


def test_final_edit_cannot_change_locked_glossary_case_or_count(app):
    client, pipeline = app
    pipeline.cli.edit = 'A tibetan text.'
    project = create(client, final_edit=True)
    pid = project['project']['project_id']
    eid = project['editions'][0]['translation_edition_id']
    pipeline.s.policies.save('locked', PolicyInput(name='Glossary', scope='project', scope_id=pid,
        entries=[GlossaryEntry(entry_id='tibetan', headword='བོད་', preferred='Tibetan', mandatory=True)]), 'locked-op')
    run_all(pipeline)
    job, = final_jobs(client, pid)
    assert job['state'] == 'failed' and 'locked wording' in job['error']
    assert not client.get(f'/api/editions/{eid}/segments/1').json()['proposals']


@pytest.mark.parametrize('outcome', ['uncertain', 'changes_requested'])
def test_repeat_cap_carries_findings_into_final_edit_without_holding_other_edits(app, outcome):
    client, pipeline = app
    base = pipeline.cli.value
    final_packets = []
    def value(request_id, operation, prompt, model):
        if operation == 'review' and prompt['context']['pair']['segment_id'] == 1:
            return model.model_validate({'outcome': outcome, 'findings': [{
                'code': 'meaning', 'note': 'The source permits two readings.', 'source_token_ids': [1],
                'target_spans': [], 'suggestion': None}]})
        if operation == 'final_edit':
            final_packets.append(prompt['context'])
            assert prompt['context']['passages'][0]['read_only']
            assert prompt['context']['passages'][0]['review_findings']
            return model.model_validate({'coverage': [1, 2],
                'edits': [{'segment_id': 2, 'text': 'A Tibetan text.', 'reason': 'Plain phrasing.'}],
                'queries': [{'segment_id': 1, 'affected_text': 'Tibetan text',
                             'question': 'Which reading does this construction support?'}]})
        return base(request_id, operation, prompt, model)
    pipeline.cli.value = value
    project = create(client, final_edit=True, auto_translate=False, auto_fix={'enabled': True, 'rounds': 1})
    pid, eid = project['project']['project_id'], project['editions'][0]['translation_edition_id']
    response = client.put(f'/api/projects/{pid}/annotations/source-reading', json={
        'operation_id': 'retain-source-reading', 'expected_revision': 0,
        'annotation': {'type': 'research', 'body': 'The printed source supports both readings.',
                       'translation_edition_id': eid, 'text_version_id': project['editions'][0]['text_version_id']}})
    assert response.status_code == 200, response.text
    toggle(client, pid, 'auto_translate', True)
    run_all(pipeline)
    job, = final_jobs(client, pid)
    assert job['state'] == 'completed' and len(final_packets) == 1
    assert pipeline.detail(job['id'])['run']['completed_segments'] == 2
    first = client.get(f'/api/editions/{eid}/segments/1').json()
    second = client.get(f'/api/editions/{eid}/segments/2').json()
    assert first['reviews'][-1]['outcome'] == outcome and not first['ready']
    assert first['head']['target_text'] == 'Tibetan text.'
    assert first['fix']['state'] == 'completed'
    repair, = [prompt for operation, prompt in pipeline.cli.calls
               if operation == 'translation' and prompt['context'].get('repair')]
    assert any(note['body'] == 'The printed source supports both readings.'
               for note in repair['context']['repair']['editorial_notes'])
    assert pipeline.detail(first['fix']['job_id'])['run']['completed_segments'] == 1
    report = client.get(f'/api/projects/{pid}/translation-workflow').json()
    assert report['ready_for_review'], report['blockers']
    proposal, = second['proposals']
    # Its valid edit remains usable while the other passage's final-edit question stays open.
    accepted = client.post('/api/proposals/decide', json={
        'operation_id': 'apply-unblocked-final-edit', 'client_id': 'editor', 'decision': 'accept',
        'proposal_ids': [proposal['proposal_id']]})
    assert accepted.status_code == 200, accepted.text
    assert client.get(f'/api/editions/{eid}/segments/2').json()['draft']['text'] == 'A Tibetan text.'
    assert not pipeline.run_next()  # The final edit's own query never creates another automatic edit cycle.
