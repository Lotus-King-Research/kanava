"""Verify durable project controls and Final Edit through the native API and worker."""

import time
from uuid import uuid4

import pytest
from conftest import two_translations
from fastapi.testclient import TestClient
from test_backups import completed, upload

from kanava.api import create_app
from kanava.cli import CODEX_SESSION_REJECTED
from kanava.contracts import GlossaryEntry, PolicyInput
from kanava.errors import fail
from kanava.pipeline import Interrupted
from kanava.storage import KANAVA_AUTOMATION
from tests.test_pipeline import FixtureCli


class EditorialCli(FixtureCli):
    questions = False
    edit = 'A Tibetan text.'

    def value(self, request_id, operation, prompt, model):
        if operation == 'review' and 'items' not in prompt['context']:
            return model.model_validate({'outcome': 'pass', 'findings': []})
        if operation == 'final_edit':
            return model.model_validate(
                {
                    'coverage': [p['segment_id'] for p in prompt['context']['passages']],
                    'edits': []
                    if self.questions
                    else [{'segment_id': 1, 'text': self.edit, 'reason': 'Plain phrasing.'}],
                    'queries': [
                        {
                            'segment_id': 1,
                            'affected_text': 'Tibetan text',
                            'question': 'Confirm the register.',
                        }
                    ]
                    if self.questions
                    else [],
                }
            )
        return super().value(request_id, operation, prompt, model)


@pytest.fixture
def app(tmp_path):
    api = create_app(tmp_path / 'library', allowed_hosts=['testserver'], enable_workers=False)
    services = api.state.services
    services.pipeline.cli = EditorialCli(services)
    with TestClient(api, headers={'X-Kanava-Client': 'pipeline-fixture'}) as client:
        yield client, services.pipeline


def create(client, **options):
    response = client.post(
        '/api/projects',
        headers={'X-Operation-Id': str(uuid4())},
        json={'title': 'Final edit fixture', 'text': 'བོད་ ཡིག།\n\nབོད་ ཡིག།', **options},
    )
    assert response.status_code == 200, response.text
    return response.json()


def toggle(client, project, stage, enabled, operation_id=None):
    result = client.patch(
        f'/api/projects/{project}/pipeline',
        json={'operation_id': operation_id or str(uuid4()), 'stage': stage, 'enabled': enabled},
    )
    assert result.status_code == 200, result.text
    return result.json()


def run_all(pipeline):
    for _ in range(12):
        if not pipeline.run_next():
            return
    pytest.fail('Pipeline did not settle.')


def final_jobs(client, project):
    return [j for j in client.get(f'/api/projects/{project}/jobs').json() if j['kind'] == 'final_edit']


def restored_app(pipeline, target):
    backups = pipeline.s.backups
    backup = completed(backups, backups.enqueue('processing-backup'))
    completed(
        backups,
        backups.enqueue(
            'processing-restore', upload_id=upload(backups, backup['archive_path']), destination=str(target)
        ),
    )
    api = create_app(target, allowed_hosts=['testserver'], enable_workers=False)
    services = api.state.services
    services.pipeline.cli = EditorialCli(services)
    return TestClient(api, headers={'X-Kanava-Client': 'pipeline-fixture'}), services.pipeline


def test_portable_restore_waits_for_resume_after_provider_recovery(app, tmp_path, monkeypatch):
    client, pipeline = app
    project = create(client)
    job = project['job_id']

    def expired(_):
        fail('AUTHENTICATION_REQUIRED', CODEX_SESSION_REJECTED)

    monkeypatch.setattr(pipeline.cli, 'preflight', expired)
    monkeypatch.setattr(pipeline, '_codex_sign_in_at', lambda: None)
    assert pipeline.run_next()
    before = pipeline.detail(job)
    assert before['job']['state'] == before['run']['state'] == 'blocked'

    restored, worker = restored_app(pipeline, tmp_path / 'restored')
    with restored:
        monkeypatch.setattr(worker, '_codex_sign_in_at', lambda: '2099-01-01T00:00:00.000Z')
        worker.recover_codex_sign_in()
        state = restored.get(f'/api/jobs/{job}/summary').json()
        assert state['job']['state'] == state['run']['state'] == 'paused'
        assert state['run']['error'] == before['run']['error']
        assert not worker.run_next()
        assert not worker.cli.calls
        assert (
            restored.post(
                f'/api/jobs/{job}/control', json={'action': 'resume', 'expected_state': 'paused'}
            ).status_code
            == 200
        )
        run_all(worker)
        after = worker.detail(job)
        assert after['job']['state'] == 'completed'
        segmentation = next(step for step in after['steps'] if step['operation'] == 'segmentation')
        assert segmentation['request_id'] == before['steps'][0]['request_id']
    assert pipeline.detail(job)['job']['state'] == 'blocked'


def test_portable_restore_holds_the_enabled_unscheduled_final_edit(app, tmp_path):
    client, pipeline = app
    project = create(client)
    pid = project['project']['project_id']
    eid = project['editions'][0]['translation_edition_id']
    run_all(pipeline)
    assert all(
        client.get(f'/api/editions/{eid}/segments/{sid}').json()['reviews'][0]['outcome'] == 'pass'
        for sid in (1, 2)
    )
    original = toggle(client, pid, 'final_edit', True)
    assert not final_jobs(client, pid)

    restored, worker = restored_app(pipeline, tmp_path / 'restored')
    with restored:
        assert restored.get(f'/api/projects/{pid}/pipeline').json()['final_edit']
        assert not worker.run_next()
        assert not worker.cli.calls
        assert not final_jobs(restored, pid)
        assert restored.post(f'/api/projects/{pid}/processing/resume').json() == {'resumed': 1}
        run_all(worker)
        (job,) = final_jobs(restored, pid)
        assert job['state'] == 'completed'
        assert worker.detail(job['id'])['run']['current_stage'] == 'final_edit_ready'
        assert [operation for operation, _ in worker.cli.calls] == ['final_edit']
        assert (
            restored.get(f'/api/projects/{pid}').json()['project']['final_edit_cycle']
            == original['project']['final_edit_cycle']
        )
        assert restored.post(f'/api/projects/{pid}/processing/resume').json() == {'resumed': 0}


def test_translate_and_review_switches_use_the_same_durable_state(app):
    client, pipeline = app
    project = create(
        client, auto_translate=False, auto_review=False, auto_fix={'enabled': False, 'rounds': 5}
    )
    pid = project['project']['project_id']
    jid = project['job_id']
    assert client.get(f'/api/projects/{pid}/status').json()['pipeline'] == {
        'auto_translate': False,
        'auto_review': False,
        'auto_fix': False,
        'final_edit': False,
        'prepare_signoff': False,
        'word_matching': False,
    }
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
    assert (
        client.get(f'/api/projects/{pid}/pipeline').json()
        == client.get(f'/api/projects/{pid}').json()['pipeline']
    )


def set_priority(client, project_id, enabled, version, operation_id):
    return client.put(
        f'/api/projects/{project_id}/processing-priority',
        headers={'X-Operation-Id': operation_id},
        json={'enabled': enabled, 'expected_version': version},
    )


def test_project_priority_runs_translation_and_final_edit_before_other_reviews(app):
    client, pipeline = app
    older = create(client, auto_review=False)
    older_id = older['project']['project_id']
    assert pipeline.run_next()
    toggle(client, older_id, 'auto_review', True)
    older_reviews = [
        job['id'] for job in client.get(f'/api/projects/{older_id}/jobs').json() if job['kind'] == 'review'
    ]
    assert older_reviews

    urgent = create(client, fully_automatic=True)
    urgent_id = urgent['project']['project_id']
    saved = set_priority(client, urgent_id, True, 0, 'prioritize')
    assert saved.status_code == 200 and saved.json() == {'enabled': True, 'version': 1}
    assert set_priority(client, urgent_id, True, 0, 'prioritize').json() == saved.json()
    with TestClient(client.app) as other:
        assert other.get(f'/api/projects/{urgent_id}').json()['processing_priority'] == saved.json()
    stale = set_priority(client, older_id, True, 0, 'stale-priority')
    assert stale.status_code == 409 and stale.json()['code'] == 'REVISION_CONFLICT'

    assert pipeline.run_next()
    assert pipeline.detail(urgent['job_id'])['job']['state'] == 'completed'
    assert pipeline.run_next()
    (final,) = final_jobs(client, urgent_id)
    assert final['state'] == 'completed'
    assert all(pipeline.detail(job_id)['job']['state'] == 'queued' for job_id in older_reviews)

    moved = set_priority(client, older_id, True, 1, 'move-priority')
    assert moved.status_code == 200 and moved.json() == {'enabled': True, 'version': 2}
    assert client.get(f'/api/projects/{urgent_id}').json()['processing_priority'] == {
        'enabled': False,
        'version': 2,
    }
    run_all(pipeline)
    assert all(pipeline.detail(job_id)['job']['state'] == 'completed' for job_id in older_reviews)


def test_running_translation_yields_after_its_batch_when_another_project_gets_priority(app, monkeypatch):
    client, pipeline = app
    earlier = create(client, auto_review=False)
    urgent = create(client, auto_review=False)
    urgent_id = urgent['project']['project_id']
    value = pipeline.cli.value
    changed = False

    def prioritize_after_dispatch(request_id, kind, prompt, model):
        nonlocal changed
        if kind == 'translation' and not changed:
            response = set_priority(client, urgent_id, True, 0, 'priority-during-translation')
            assert response.status_code == 200
            changed = True
        return value(request_id, kind, prompt, model)

    monkeypatch.setattr(pipeline.cli, 'value', prioritize_after_dispatch)
    assert pipeline.run_next()
    interrupted = pipeline.detail(earlier['job_id'])
    assert interrupted['job']['state'] == 'queued'
    earlier_id = earlier['project']['project_id']
    state = client.get(f'/api/projects/{earlier_id}/translation-workflow').json()
    assert state['editions'][0]['translated'] == 1
    assert pipeline.run_next()
    assert pipeline.detail(urgent['job_id'])['job']['state'] == 'completed'
    assert pipeline.run_next()
    assert pipeline.detail(earlier['job_id'])['job']['state'] == 'completed'
    assert sum(kind == 'translation' for kind, _ in pipeline.cli.calls) == 4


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
    with two_translations('fr'):
        project = create(client, fully_automatic=True, auto_fix={'rounds': 5}, word_matching=True)
    pid = project['project']['project_id']
    assert client.get(f'/api/projects/{pid}/pipeline').json() == {
        'auto_translate': True,
        'auto_review': True,
        'auto_fix': True,
        'final_edit': True,
        'prepare_signoff': False,
        'word_matching': True,
    }
    assert project['project']['auto_fix'] == {'enabled': True, 'rounds': 5}
    french, edition = project['editions']
    eid, version = edition['translation_edition_id'], edition['text_version_id']
    note_path = f'/api/projects/{pid}/annotations/note-final-edit'
    annotation = {
        'type': 'editorial',
        'body': 'Confirm the register.',
        'text_version_id': version,
        'segment_id': 1,
        'translation_edition_id': eid,
    }
    assert pipeline.run_next()
    note = client.put(
        note_path, json={'operation_id': 'note-open', 'expected_revision': 0, 'annotation': annotation}
    )
    assert note.status_code == 200, note.text
    run_all(pipeline)
    (job,) = final_jobs(client, pid)
    assert pipeline.detail(job['id'])['run']['current_stage'] == 'final_edit_ready'
    state = client.get(f'/api/editions/{eid}/segments/1').json()
    (suggestion,) = state['proposals']
    assert suggestion['old_text'] == state['head']['target_text'] == 'Tibetan text.'
    assert suggestion['reason'].startswith('Final edit')
    assert suggestion['new_text'] == 'A Tibetan text.'
    assert state['draft'] is None and not state['ready']
    # Final edit is for English: the French translation of the same source gets no suggestion.
    assert not client.get(f"/api/editions/{french['translation_edition_id']}/segments/1").json()['proposals']
    assert not pipeline.run_next()


def test_model_queries_are_retained_without_repeating_the_final_edit(app):
    client, pipeline = app
    pipeline.cli.questions = True
    project = create(client, final_edit=True)
    pid = project['project']['project_id']
    eid = project['editions'][0]['translation_edition_id']
    run_all(pipeline)
    (job,) = final_jobs(client, pid)
    assert pipeline.detail(job['id'])['run']['current_stage'] == 'final_edit_held'
    assert not client.get(f'/api/editions/{eid}/segments/1').json()['proposals']
    notes = pipeline.s.annotations.list(pid, eid, 1)
    (note,) = notes
    assert note['actor'] == KANAVA_AUTOMATION and note['state'] == 'open' and note['execution_ref']
    (thread,) = (
        client.get(f'/api/projects/{pid}/threads', params={'edition_id': eid})
        .raise_for_status()
        .json()['entries']
    )
    assert thread['actor'] == 'agent' and thread['audit_actor'] == KANAVA_AUTOMATION
    assert not pipeline.run_next()


@pytest.mark.parametrize('review_state', ['pass', 'uncertain', 'missing', 'discouraged'])
def test_final_edit_uses_review_and_policy_evidence_without_freezing_passages(app, review_state):
    client, pipeline = app
    pipeline.s.policies.save(
        'plural-policy',
        PolicyInput(
            name='Policy with a singular term',
            scope='global',
            entries=[
                GlossaryEntry(
                    entry_id='text-term',
                    headword='ཡིག',
                    preferred='text',
                    discouraged=['texts'] if review_state == 'discouraged' else [],
                )
            ],
        ),
        'plural-policy-import',
    )
    pipeline.cli.edit = 'These Tibetan texts.'

    def inflected(operation, value):
        if operation == 'translation':
            for output in value.outputs:
                output.target_text = 'Tibetan texts.'
                output.alignment[0].target_spans[0].end = len(output.target_text)
        elif operation == 'review' and review_state == 'uncertain':
            value = type(value).model_validate(
                {
                    **value.model_dump(),
                    'outcome': 'uncertain',
                    'findings': [
                        {
                            'code': 'terminology',
                            'note': 'This usage is unresolved.',
                            'source_token_ids': [2],
                            'target_spans': [],
                            'suggestion': None,
                        }
                    ],
                }
            )
        return value

    pipeline.cli.transform_result = inflected
    project = create(client, final_edit=True, auto_review=review_state != 'missing')
    pid, eid = project['project']['project_id'], project['editions'][0]['translation_edition_id']
    run_all(pipeline)
    (job,) = final_jobs(client, pid)
    assert job['state'] == 'completed'
    state = client.get(f'/api/editions/{eid}/segments/1').json()
    assert not state['ready']
    (proposal,) = state['proposals']
    assert proposal['new_text'] == 'These Tibetan texts.'
    # The plural of the entry's own rendering raises nothing; only a rendering it discourages does.
    assert [f['code'] for f in state['terminology_findings']] == (
        ['DISCOURAGED_RENDERING'] if review_state == 'discouraged' else []
    )
    context = next(prompt['context'] for operation, prompt in pipeline.cli.calls if operation == 'final_edit')
    passage = context['passages'][0]
    assert passage['reviewed_policy_warnings'] == state['terminology_findings']
    assert passage['review_event_id'] == (
        state['reviews'][-1]['review_event_id'] if state['reviews'] else None
    )
    assert passage['english'] == 'Tibetan texts.'


@pytest.mark.parametrize('state', ['queued', 'blocked'])
def test_final_edit_waits_for_a_scheduled_review_retry(app, state):
    client, pipeline = app
    project = create(client, auto_review=False)
    pid = project['project']['project_id']
    assert pipeline.run_next()
    toggle(client, pid, 'auto_review', True)
    jobs = client.get(f'/api/projects/{pid}/jobs').json()
    job = next(j for j in jobs if j['kind'] == 'review')
    with pipeline.r.transaction() as db:
        db.execute(
            """UPDATE jobs SET state=?,error=?,payload=json_set(payload,'$.review_retry_at',?)
            WHERE id=?""",
            (
                state,
                '{"code":"RATE_LIMITED","message":"Awaiting review quota."}',
                time.time() + 3600,
                job['id'],
            ),
        )
    toggle(client, pid, 'final_edit', True)
    assert pipeline.run_next()  # The other review can finish while this one waits.
    assert not pipeline.run_next()
    assert final_jobs(client, pid) == []
    pipeline.control(job['id'], 'retry')
    run_all(pipeline)
    (final,) = final_jobs(client, pid)
    assert final['state'] == 'completed'
    assert [op for op, _ in pipeline.cli.calls][-3:] == ['review', 'review', 'final_edit']


def test_a_paused_review_batch_does_not_hold_final_edit(app):
    client, pipeline = app
    project = create(client, auto_review=False)
    pid = project['project']['project_id']
    assert pipeline.run_next()
    toggle(client, pid, 'auto_review', True)
    owner, member = [job for job in client.get(f'/api/projects/{pid}/jobs').json() if job['kind'] == 'review']
    pipeline.control(owner['id'], 'pause')
    with pipeline.r.transaction() as db:
        db.execute(
            "UPDATE jobs SET payload=json_set(payload,'$.batch_owner_job_id',?) WHERE id=?",
            (owner['id'], member['id']),
        )
    toggle(client, pid, 'final_edit', True)
    run_all(pipeline)
    (job,) = final_jobs(client, pid)
    assert job['state'] == 'completed'
    assert pipeline.detail(owner['id'])['job']['state'] == 'paused'


def test_a_queued_final_edit_yields_to_corrections_on_the_same_source(app):
    client, pipeline = app
    with two_translations('fr'):
        project = create(client, final_edit=True, word_matching=True)
    pid = project['project']['project_id']
    # Final edit takes the English translation; the French one on the same source has a correction to make.
    french = project['editions'][0]
    base = pipeline.cli.value

    def needs_fix(request_id, operation, prompt, model):
        if (
            operation == 'review'
            and prompt['context']['pair']['translation_edition_id'] == french['translation_edition_id']
        ):
            return model.model_validate(
                {
                    'outcome': 'changes_requested',
                    'findings': [
                        {
                            'code': 'word_choice',
                            'note': 'Check the wording.',
                            'source_token_ids': [1],
                            'target_spans': [],
                            'suggestion': None,
                        }
                    ],
                }
            )
        return base(request_id, operation, prompt, model)

    pipeline.cli.value = needs_fix
    assert pipeline.run_next(repairs=False)
    with pipeline.r.transaction() as db:
        pipeline.final_edits.enqueue_ready(db)
    (final,) = final_jobs(client, pid)
    assert final['state'] == 'queued'
    toggle(client, pid, 'auto_fix', True)
    assert not pipeline.run_next(repairs=False)
    assert pipeline.detail(final['id'])['job']['state'] == 'queued'
    assert pipeline.run_next(repairs=True)
    assert pipeline.run_next(repairs=True)
    assert pipeline.run_next(repairs=False)
    assert pipeline.detail(final['id'])['run']['state'] == 'completed'


@pytest.mark.parametrize('changes_english', [False, True])
def test_final_edit_resumes_after_a_correction_restarts_during_inference(app, changes_english):
    client, pipeline = app
    project = create(client, final_edit=True, auto_fix={'enabled': True, 'rounds': 1})
    pid = project['project']['project_id']
    eid = project['editions'][0]['translation_edition_id']
    base = pipeline.cli.value

    def needs_fix(request_id, operation, prompt, model):
        pair = prompt['context'].get('pair')
        if operation == 'review' and pair and pair['segment_id'] == 1 and pair['revision'] == 1:
            return model.model_validate(
                {
                    'outcome': 'changes_requested',
                    'findings': [
                        {
                            'code': 'word_choice',
                            'note': 'Check the wording.',
                            'source_token_ids': [1],
                            'target_spans': [],
                            'suggestion': None,
                        }
                    ],
                }
            )
        return base(request_id, operation, prompt, model)

    pipeline.cli.value = needs_fix
    assert pipeline.run_next(repairs=False)
    (repair,) = [
        job for job in client.get(f'/api/projects/{pid}/jobs').json() if job['kind'] == 'passage_fix'
    ]
    path = f"/api/jobs/{repair['id']}/control"
    paused = client.post(path, json={'action': 'pause', 'expected_state': 'queued'})
    assert paused.is_success, paused.text

    def resume_correction(operation):
        if operation == 'final_edit':
            resumed = client.post(path, json={'action': 'resume', 'expected_state': 'paused'})
            assert resumed.is_success, resumed.text
            pipeline.cli.during_call = None

    pipeline.cli.during_call = resume_correction
    assert pipeline.run_next(repairs=False)
    (final,) = final_jobs(client, pid)
    assert final['state'] == 'queued'
    passage = f'/api/editions/{eid}/segments/1'
    assert not client.get(passage).json()['proposals']
    assert not pipeline.run_next(repairs=False)

    english = 'Tibetan writing.' if changes_english else 'Tibetan text.'

    def correct(operation, result):
        if operation == 'translation':
            (output,) = result.outputs
            output.target_text = english
            output.alignment[0].target_spans[0].end = len(english)
        return result

    pipeline.cli.transform_result = correct
    pipeline.cli.edit = 'A ' + english
    run_all(pipeline)
    states = sorted(job['state'] for job in final_jobs(client, pid))
    assert states == (['cancelled', 'completed'] if changes_english else ['completed'])
    assert [op for op, _ in pipeline.cli.calls].count('final_edit') == 1 + changes_english
    state = client.get(passage).json()
    (proposal,) = state['proposals']
    assert proposal['old_text'] == state['head']['target_text'] == english
    assert proposal['new_text'] == 'A ' + english


def test_final_edit_revises_a_marked_title_in_the_saved_draft(app):
    client, pipeline = app
    project = create(client)
    assert pipeline.run_next()
    pid = project['project']['project_id']
    edition = project['editions'][0]
    eid, vid = edition['translation_edition_id'], edition['text_version_id']
    path = f'/api/editions/{eid}/segments/1'
    head = client.get(path).json()['head']
    formatting = client.put(
        f'/api/sources/{vid}/segments/1/formatting',
        json={
            'operation_id': 'title-format',
            'expected_revision': 0,
            'old_formatting': 'body',
            'new_formatting': 'h1',
            'reason': 'Title.',
        },
    )
    assert formatting.is_success, formatting.text
    updated = client.put(
        path + '/draft',
        json={
            'operation_id': 'marked-draft',
            'client_id': 'editor',
            'expected_sequence': 0,
            'expected_parent_revision': head['revision'],
            'text': 'Tibetan prose.',
            'alignment': head['alignment'],
            'marks': [{'kind': 'italic', 'start': 0, 'end': len('Tibetan prose')}],
        },
    )
    assert updated.is_success, updated.text
    pipeline.cli.edit = 'A passage of Tibetan writing.'
    toggle(client, pid, 'final_edit', True)
    run_all(pipeline)
    context = next(prompt['context'] for operation, prompt in pipeline.cli.calls if operation == 'final_edit')
    passage = context['passages'][0]
    assert passage['formatting'] == 'h1' and not passage['review_current']
    assert passage['english'] == 'Tibetan prose.'
    state = client.get(path).json()
    (proposal,) = state['proposals']
    assert state['head']['target_text'] == 'Tibetan text.' and state['draft']['text'] == 'Tibetan prose.'
    accepted = client.post(
        '/api/proposals/decide',
        json={
            'operation_id': 'accept-title-edit',
            'client_id': 'editor',
            'decision': 'accept',
            'proposal_ids': [proposal['proposal_id']],
        },
    )
    assert accepted.is_success, accepted.text
    draft = accepted.json()['draft']
    assert draft['text'] == 'A passage of Tibetan writing.'
    (mark,) = draft['marks']
    assert mark['kind'] == 'italic' and draft['text'][mark['start'] : mark['end']] == 'Tibetan '


def test_in_flight_edit_cannot_publish_after_a_new_comment(app):
    client, pipeline = app
    project = create(client, final_edit=True)
    pid = project['project']['project_id']
    eid = project['editions'][0]['translation_edition_id']
    assert pipeline.run_next()

    def add_comment(operation):
        if operation == 'final_edit':
            response = client.put(
                f'/api/projects/{pid}/annotations/late-comment',
                json={
                    'operation_id': 'open-late',
                    'expected_revision': 0,
                    'annotation': {'type': 'editorial', 'body': 'Hold for source review.'},
                },
            )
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
    step_finish = pipeline.finish_step

    def interrupt(step, result):
        if step.operation == 'final_edit':
            raise Interrupted()
        return step_finish(step, result)

    with monkeypatch.context() as crash:
        crash.setattr(pipeline, 'finish_step', interrupt)
        assert pipeline.run_next()
    pipeline.recover_jobs()
    run_all(pipeline)
    assert [op for op, _ in pipeline.cli.calls].count('final_edit') == 1
    assert len(client.get(f'/api/editions/{eid}/segments/1').json()['proposals']) == 1
    (job,) = final_jobs(client, pid)
    assert job['state'] == 'completed'


def test_review_reopened_after_an_edit_makes_its_suggestion_stale(app):
    client, pipeline = app
    project = create(client, final_edit=True)
    pid = project['project']['project_id']
    eid = project['editions'][0]['translation_edition_id']
    run_all(pipeline)
    state_path = f'/api/editions/{eid}/segments/1'
    state = client.get(state_path).json()
    (proposal,) = state['proposals']
    note = client.put(
        f'/api/projects/{pid}/annotations/reopened-review',
        json={
            'operation_id': 'reopen-review',
            'expected_revision': 0,
            'annotation': {'type': 'editorial', 'body': 'Check this reading again.'},
        },
    )
    assert note.is_success, note.text
    decision = client.post(
        '/api/proposals/decide',
        json={
            'operation_id': 'try-stale-edit',
            'client_id': 'editor',
            'decision': 'accept',
            'proposal_ids': [proposal['proposal_id']],
        },
    )
    assert decision.status_code == 409 and decision.json()['code'] == 'PROPOSAL_STALE'
    assert client.get(state_path).json()['draft'] is None


def test_final_edit_cannot_change_locked_glossary_case_or_count(app):
    client, pipeline = app
    pipeline.cli.edit = 'A tibetan text.'
    project = create(client, final_edit=True)
    pid = project['project']['project_id']
    eid = project['editions'][0]['translation_edition_id']
    pipeline.s.policies.save(
        'locked',
        PolicyInput(
            name='Glossary',
            scope='project',
            scope_id=pid,
            entries=[GlossaryEntry(entry_id='tibetan', headword='བོད་', preferred='Tibetan', mandatory=True)],
        ),
        'locked-op',
    )
    run_all(pipeline)
    (job,) = final_jobs(client, pid)
    assert job['state'] == 'failed' and 'locked wording' in job['error']
    assert not client.get(f'/api/editions/{eid}/segments/1').json()['proposals']


@pytest.mark.parametrize('outcome', ['uncertain', 'changes_requested'])
def test_final_edit_can_improve_the_same_passage_that_needs_a_query_after_the_correction_cap(app, outcome):
    client, pipeline = app
    base = pipeline.cli.value
    final_packets = []

    def value(request_id, operation, prompt, model):
        if operation == 'review' and prompt['context']['pair']['segment_id'] == 1:
            return model.model_validate(
                {
                    'outcome': outcome,
                    'findings': [
                        {
                            'code': 'meaning',
                            'note': 'The source permits two readings.',
                            'source_token_ids': [1],
                            'target_spans': [],
                            'suggestion': None,
                        }
                    ],
                }
            )
        if operation == 'final_edit':
            final_packets.append(prompt['context'])
            assert prompt['context']['passages'][0]['review_findings']
            return model.model_validate(
                {
                    'coverage': [1, 2],
                    'edits': [
                        {'segment_id': sid, 'text': 'A Tibetan text.', 'reason': 'Plain phrasing.'}
                        for sid in (1, 2)
                    ],
                    'queries': [
                        {
                            'segment_id': 1,
                            'affected_text': 'Tibetan text',
                            'question': 'Which reading does this construction support?',
                        }
                    ],
                }
            )
        return base(request_id, operation, prompt, model)

    pipeline.cli.value = value
    project = create(client, final_edit=True, auto_translate=False, auto_fix={'enabled': True, 'rounds': 1})
    pid, eid = project['project']['project_id'], project['editions'][0]['translation_edition_id']
    response = client.put(
        f'/api/projects/{pid}/annotations/source-reading',
        json={
            'operation_id': 'retain-source-reading',
            'expected_revision': 0,
            'annotation': {
                'type': 'research',
                'body': 'The printed source supports both readings.',
                'translation_edition_id': eid,
                'text_version_id': project['editions'][0]['text_version_id'],
            },
        },
    )
    assert response.status_code == 200, response.text
    toggle(client, pid, 'auto_translate', True)
    run_all(pipeline)
    (job,) = final_jobs(client, pid)
    assert job['state'] == 'completed' and len(final_packets) == 1
    assert pipeline.detail(job['id'])['run']['completed_segments'] == 2
    first = client.get(f'/api/editions/{eid}/segments/1').json()
    second = client.get(f'/api/editions/{eid}/segments/2').json()
    assert first['reviews'][-1]['outcome'] == outcome and not first['ready']
    assert first['head']['target_text'] == 'Tibetan text.'
    assert any(p['new_text'] == 'A Tibetan text.' for p in first['proposals'])
    assert first['fix']['state'] == 'completed'
    (repair,) = [
        prompt
        for operation, prompt in pipeline.cli.calls
        if operation == 'translation' and prompt['context'].get('repair')
    ]
    assert any(
        note['body'] == 'The printed source supports both readings.'
        for note in repair['context']['repair']['editorial_notes']
    )
    assert pipeline.detail(first['fix']['job_id'])['run']['completed_segments'] == 1
    report = client.get(f'/api/projects/{pid}/translation-workflow').json()
    assert report['ready_for_review'], report['blockers']
    (proposal,) = second['proposals']
    # Its valid edit remains usable while the other passage's final-edit question stays open.
    accepted = client.post(
        '/api/proposals/decide',
        json={
            'operation_id': 'apply-unblocked-final-edit',
            'client_id': 'editor',
            'decision': 'accept',
            'proposal_ids': [proposal['proposal_id']],
        },
    )
    assert accepted.status_code == 200, accepted.text
    assert client.get(f'/api/editions/{eid}/segments/2').json()['draft']['text'] == 'A Tibetan text.'
    assert not pipeline.run_next()  # The final edit's own query never creates another automatic edit cycle.
