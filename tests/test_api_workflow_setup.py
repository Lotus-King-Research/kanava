"""An API client can install policy before any machine stage, using the existing job controls."""

from contextlib import nullcontext

import pytest
from conftest import two_translations
from fastapi.testclient import TestClient
from test_pipeline import FixtureCli

from kanava.api import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path, enable_workers=False, allowed_hosts=["testserver"])
    with TestClient(app, headers={"X-Kanava-Client": "workflow-test"}) as client:
        yield client, app.state.services


def create(client, **extra):
    response = client.post(
        "/api/projects",
        json={"title": "Policy setup", "text": "བོད་ ཡིག།", **extra},
        headers={"X-Operation-Id": "import1"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_default_import_still_queues_and_retries_reuse_the_original_job(client):
    http, _ = client
    project = create(http)
    assert create(http, auto_process=True) == project
    job_id = project["job_id"]
    assert http.get(f"/api/jobs/{job_id}").json()["job"]["state"] == "queued"
    jobs = http.get(f"/api/projects/{project['project']['project_id']}/jobs").json()
    assert len(jobs) == 1


def test_a_project_and_each_added_language_start_with_one_translation(client):
    http, _ = client
    project = create(http, auto_process=False)
    pid = project['project']['project_id']
    source = project['source_edition']
    path = f'/api/projects/{pid}'
    assert [edition['name'] for edition in project['editions']] == ['Translation']
    assert 'purpose' not in project['editions'][0]
    assert 'include_word_translation' not in http.get(path).json()['project']

    # A second English text is no longer a setup choice, and an edition has no purpose to choose. A window
    # opened earlier still says it wants no Word translation and gives an edition a purpose: only asking
    # for a Word translation is refused.
    refused = http.post(
        '/api/projects',
        headers={'X-Operation-Id': 'import2'},
        json={'title': 'Policy setup', 'text': 'བོད་ ཡིག།', 'include_word_translation': True},
    )
    assert refused.status_code == 422
    earlier = http.post(
        '/api/projects',
        headers={'X-Operation-Id': 'import3'},
        json={'title': 'Earlier window', 'text': 'བོད་ ཡིག།', 'include_word_translation': False},
    )
    assert earlier.status_code == 200, earlier.text
    assert [edition['name'] for edition in earlier.json()['editions']] == ['Translation']

    language = http.post(
        path + '/languages',
        json={
            'operation_id': 'add-french',
            'language': 'fr',
            'source_edition_id': source['source_edition_id'],
            'expected_text_version_id': source['active_text_version_id'],
        },
    )
    assert language.status_code == 200, language.text
    assert [(e['name'], e['target_language']) for e in language.json()['editions']] == [('Translation', 'fr')]

    body = {
        'name': 'Second rendering',
        'source_edition_id': source['source_edition_id'],
        'text_version_id': source['active_text_version_id'],
    }
    purposed = http.post(
        path + '/editions', headers={'X-Operation-Id': 'add-close'}, json={**body, 'purpose': 'close'}
    )
    assert purposed.status_code == 422
    added = http.post(path + '/editions', headers={'X-Operation-Id': 'add-second'}, json=body)
    assert added.status_code == 200, added.text
    assert 'purpose' not in added.json()['edition']
    earlier = http.post(
        path + '/editions',
        headers={'X-Operation-Id': 'add-third'},
        json={**body, 'name': 'Third rendering', 'purpose': 'custom'},
    )
    assert earlier.status_code == 200, earlier.text
    assert 'purpose' not in earlier.json()['edition']


def test_deferred_import_pins_installed_policy_when_resumed(client):
    http, services = client
    fixture = FixtureCli(services)
    services.pipeline.cli = fixture
    project = create(http, auto_process=False)
    assert create(http, auto_process=False) == project
    project_id, job_id = project["project"]["project_id"], project["job_id"]
    assert http.get(f"/api/jobs/{job_id}").json()["job"]["state"] == "paused"
    assert not services.pipeline.run_next()
    assert fixture.calls == []

    guidelines = {"translation": "Preserve qualifications and uncertainty.", "style": "Use clear English."}
    response = http.put(
        "/api/policies/translation-standard",
        headers={"X-Operation-Id": "install-policy"},
        json={
            "name": "Translation standard",
            "scope": "project",
            "scope_id": project_id,
            "guidelines": guidelines,
            "entries": [{"entry_id": "tibetan", "headword": "བོད་", "preferred": "Tibetan"}],
        },
    )
    assert response.status_code == 200, response.text
    assert not services.pipeline.run_next()
    assert fixture.calls == []
    response = http.post(f"/api/jobs/{job_id}/control", json={"action": "resume"})
    assert response.status_code == 200 and response.json()["state"] == "queued"
    assert services.pipeline.run_next()
    detail = http.get(f"/api/jobs/{job_id}").json()
    assert detail["run"]["state"] == "completed", detail
    assert detail["run"]["current_stage"] == "awaiting_human_review"

    translation = next(prompt for operation, prompt in fixture.calls if operation == "translation")
    for edition in project["editions"]:
        edition_id = edition["translation_edition_id"]
        binding = translation["context"]["policies"][edition_id]
        retained = translation["context"]["policy_documents"][binding["rules_ref"]]
        glossary = retained["glossary"]
        entry = {
            **glossary["common_fields"],
            **dict(zip(glossary["columns"], glossary["rows"][0], strict=True)),
        }
        assert entry["preferred"] == "Tibetan"
        assert retained["guidelines"][0]["sections"] == guidelines
        state = http.get(f"/api/editions/{edition_id}/segments/1").json()
        assert state["head"]["target_text"] == "Tibetan text."
        assert state["reviews"][-1]["policy_collections"] == [{"name": "Translation standard", "revision": 1}]
        assert state["reviews"][-1]["policy_outdated"] is False
        assert state["ready"] is False
    assert create(http, auto_process=False) == project
    assert len(http.get(f"/api/projects/{project_id}/jobs").json()) == 1
    assert http.get(f"/api/jobs/{job_id}").json()["job"]["state"] == "completed"


def test_import_retry_cannot_change_processing_choice(client):
    http, _ = client
    create(http, auto_process=False)
    response = http.post(
        "/api/projects",
        headers={"X-Operation-Id": "import1"},
        json={"title": "Policy setup", "text": "བོད་ ཡིག།", "auto_process": True},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "IDEMPOTENCY_CONFLICT"


@pytest.mark.parametrize(('mode', 'expected_groups'), [('group', 2), ('whole', 1)])
@pytest.mark.parametrize('second_translation', [False, True])
def test_project_processing_groups_model_calls_and_retains_per_passage_evidence(
    client, mode, expected_groups, second_translation
):
    http, services = client
    fixture = FixtureCli(services)
    fixture.review_outcome = 'pass'
    fixture.group_size = 2
    services.pipeline.cli = fixture
    with two_translations() if second_translation else nullcontext():
        project = create(
            http,
            text='\n\n'.join(['བོད་ ཡིག།'] * 4),
            processing={'mode': mode},
            word_matching=second_translation,
        )
    project_id, job_id = project['project']['project_id'], project['job_id']
    assert project['project']['processing'] == {'mode': mode}
    # A project edit changes later runs without rebinding a queued run.
    other = 'whole' if mode == 'group' else 'group'
    patch = http.patch(
        f'/api/projects/{project_id}/management',
        json={
            'operation_id': 'change-mode',
            'expected_version': 1,
            'title': 'Policy setup',
            'processing': {'mode': other},
        },
    )
    assert patch.status_code == 200, patch.text
    assert patch.json()['processing']['mode'] == other
    assert services.pipeline.run_next()
    detail = http.get(f'/api/jobs/{job_id}').json()
    assert detail['run']['state'] == 'completed', detail
    assert detail['run']['processing']['mode'] == mode
    assert detail['run']['completed_segments'] == 4
    assert [operation for operation, _ in fixture.calls].count('segmentation') == 1
    assert [operation for operation, _ in fixture.calls].count('tokenization') == 0
    assert [operation for operation, _ in fixture.calls].count('translation') == expected_groups
    assert [operation for operation, _ in fixture.calls].count('review') == (
        1 + second_translation
    ) * expected_groups
    assert all(
        'policy_documents' in prompt['context']['shared']
        for operation, prompt in fixture.calls
        if operation == 'translation'
    )
    for edition in project['editions']:
        eid = edition['translation_edition_id']
        for sid in range(1, 5):
            state = http.get(f'/api/editions/{eid}/segments/{sid}').json()
            assert state['head']['target_text'] == 'Tibetan text.'
            assert state['reviews'][0]['outcome'] == 'pass'
            ref = state['reviews'][0]['execution_ref']
            execution = http.get(f'/api/artifacts/{ref}').json()
            assert execution['batch_execution_ref']
            assert state['ready'] is False


@pytest.mark.parametrize('scenario', ['exhaustion', 'restart', 'rate_limit'])
def test_batch_saves_translation_and_suggestions_before_retries_finish(client, monkeypatch, scenario):
    from kanava.batch_processing import BatchProcessing
    from kanava.errors import KanavaError

    http, services = client
    fixture = FixtureCli(services)
    fixture.review_outcome = 'pass'
    services.pipeline.cli = fixture
    with two_translations():
        project = create(http, text='བོད་ ཡིག།\n\nབོད་ ཡིག།', processing={'mode': 'whole'}, word_matching=True)
    job_id = project['job_id']

    def break_alignment(operation, value):
        if operation == 'translation':
            value.items[-1].outputs[-1].alignment[0].target_spans[0].end = 1
        return value

    fixture.transform_result = break_alignment
    if scenario == 'restart':
        apply = BatchProcessing.apply

        def stop_after_apply(batch, operation, value, execution):
            try:
                return apply(batch, operation, value, execution)
            except KanavaError:
                services.pipeline.stopping.set()
                raise

        with monkeypatch.context() as patch:
            patch.setattr(BatchProcessing, 'apply', stop_after_apply)
            assert services.pipeline.run_next()
        assert http.get(f'/api/jobs/{job_id}').json()['run']['state'] == 'queued'
        for edition in project['editions']:
            eid = edition['translation_edition_id']
            assert http.get(f'/api/editions/{eid}/segments/1').json()['head']
            assert http.get(f'/api/editions/{eid}/segments/2').json()['proposals']
        services.pipeline.stopping.clear()
    elif scenario == 'rate_limit':
        fixture.fail_request = lambda operation, _: (
            operation == 'translation' and sum(op == 'translation' for op, _ in fixture.calls) > 1
        )

    assert services.pipeline.run_next()
    run = http.get(f'/api/jobs/{job_id}').json()['run']
    assert run['state'] == ('blocked' if scenario == 'rate_limit' else 'failed')
    assert (run['completed_segments'], run['failed_segments']) == (1, 1)
    translated_revisions = {}
    for edition in project['editions']:
        eid = edition['translation_edition_id']
        saved = http.get(f'/api/editions/{eid}/segments/1').json()
        assert saved['head']['target_text'] == 'Tibetan text.' and saved['reviews'][0]['outcome'] == 'pass'
        translated_revisions[eid] = saved['head']['pair_revision_id']
        waiting = http.get(f'/api/editions/{eid}/segments/2').json()
        assert waiting['head'] is None and not waiting['ready']
        (proposal,) = waiting['proposals']
        assert proposal['state'] == 'pending' and proposal['new_text'] == 'Tibetan text.'
        assert proposal['request_id'] and proposal['attempt_id']
        if edition is project['editions'][-1]:
            # The translation whose word links were broken keeps its text and loses only the links.
            assert proposal['proposed_alignment'] is None

    assert len([1 for operation, _ in fixture.calls if operation == 'translation']) == (
        2 if scenario == 'rate_limit' else 3
    )
    fixture.fail_request = lambda *_: False
    fixture.transform_result = None
    assert http.post(f'/api/jobs/{job_id}/control', json={'action': 'retry'}).status_code == 200
    assert services.pipeline.run_next()
    detail = http.get(f'/api/jobs/{job_id}').json()
    assert detail['run']['state'] == 'completed', detail
    calls = [prompt for operation, prompt in fixture.calls if operation == 'translation']
    assert all(
        {key: value for key, value in prompt.items() if key != 'previous_attempt_diagnostics'} == calls[0]
        for prompt in calls
    )
    repair = calls[-1]['previous_attempt_diagnostics']
    assert repair['error']['code'] in {'ALIGNMENT_REFERENCE_INVALID', 'VALIDATION_FAILED'}
    assert 'passage 2' in repair['error']['message']
    assert len(repair['candidate']['items']) == 2
    assert [item['target_segment_id'] for item in calls[0]['context']['items']] == [1, 2]
    for eid, retained in translated_revisions.items():
        assert http.get(f'/api/editions/{eid}/segments/1').json()['head']['pair_revision_id'] == retained
        recovered = http.get(f'/api/editions/{eid}/segments/2').json()
        assert recovered['head']['target_text'] == 'Tibetan text.'
        assert recovered['proposals'][0]['state'] == 'conflicted'


def test_single_unaligned_translation_can_be_taken_into_a_draft(client):
    http, services = client
    fixture = FixtureCli(services)
    services.pipeline.cli = fixture
    project = create(http, processing={'mode': 'segment'}, word_matching=True)
    eid = project['editions'][0]['translation_edition_id']

    def break_alignment(operation, value):
        if operation == 'translation':
            value.outputs[0].alignment[0].target_spans[0].end = 1
        return value

    fixture.transform_result = break_alignment
    assert services.pipeline.run_next()
    state = http.get(f'/api/editions/{eid}/segments/1').json()
    (proposal,) = state['proposals']
    assert state['head'] is None and not state['ready']
    accepted = http.post(
        '/api/proposals/decide',
        json={
            'decision': 'accept',
            'client_id': 'operator',
            'operation_id': 'take-generated-text',
            'proposal_ids': [proposal['proposal_id']],
        },
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()['draft']['text'] == 'Tibetan text.'
    assert not accepted.json()['draft']['alignment_valid']


@pytest.mark.parametrize('stage', ['translation', 'review'])
def test_batch_timeout_retries_the_exact_retained_request(client, stage):
    http, services = client
    fixture = FixtureCli(services)
    fixture.review_outcome = 'pass'
    fixture.fail_code = 'EXECUTION_TIMEOUT'
    services.pipeline.cli = fixture
    project = create(http, text='\n\n'.join(['བོད་ ཡིག།'] * 4), processing={'mode': 'whole'})
    job_id = project['job_id']
    eid = project['editions'][0]['translation_edition_id']

    def belongs(operation, prompt):
        if operation != stage:
            return False
        context = prompt['context']
        if stage == 'translation':
            return True
        first = {**context['shared'], **context['items'][0]['context']}
        return first['pair']['translation_edition_id'] == eid

    fixture.fail_request = belongs
    assert services.pipeline.run_next()
    detail = http.get(f'/api/jobs/{job_id}').json()
    assert detail['run']['state'] == 'failed', detail
    assert detail['run']['error']['code'] == 'EXECUTION_TIMEOUT'
    calls = [prompt for operation, prompt in fixture.calls if belongs(operation, prompt)]

    def retained(prompt):
        return {key: value for key, value in prompt.items() if key != 'previous_attempt_diagnostics'}

    assert len(calls) == 3 and all(retained(prompt) == calls[0] for prompt in calls)
    if stage == 'review':
        assert calls[1]['previous_attempt_diagnostics']['error']['code'] == 'EXECUTION_TIMEOUT'
    assert len(calls[0]['context']['items']) == 4
    assert all(':part:' not in step['key'] for step in detail['steps'])

    def state(sid):
        return http.get(f'/api/editions/{eid}/segments/{sid}').json()

    if stage == 'translation':
        assert all(state(sid)['head'] is None for sid in range(1, 5))
    else:
        assert all(not state(sid)['reviews'] for sid in range(1, 5))

    fixture.calls.clear()
    fixture.fail_request = lambda operation, prompt: False
    assert http.post(f'/api/jobs/{job_id}/control', json={'action': 'retry'}).status_code == 200
    assert services.pipeline.run_next()
    detail = http.get(f'/api/jobs/{job_id}').json()
    assert detail['run']['state'] == 'completed', detail
    assert detail['run']['completed_segments'] == 4
    assert [retained(prompt) for operation, prompt in fixture.calls if belongs(operation, prompt)] == [
        calls[0]
    ]
    assert all(len(state(sid)['reviews']) == 1 for sid in range(1, 5))


def test_native_botok_tokenization_preserves_exact_source_and_reuses_snapshot(client):
    http, services = client
    text = '༄༅། བཀྲ་ཤིས་\r\nབདེ་ལེགས།'
    project = create(http, text=text, auto_process=False)
    version = project['source_edition']['active_text_version_id']
    repo = services.workspace.repo
    with repo.transaction() as db:
        provenance = repo.artifact(db, {'actor': 'test source boundaries'})
    from kanava.contracts import SegmentProposal

    services.projects.segment(
        version,
        [
            SegmentProposal(
                text=text,
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
        ],
        provenance,
    )
    path = f'/api/sources/{version}/segments/1/tokenize'
    response = http.post(path)
    assert response.status_code == 200, response.text
    snapshot = response.json()
    assert snapshot['provider'] == 'botok'
    assert ''.join(token['text'] for token in snapshot['tokens']) == text
    assert any(token['text'] == '\r\n' and token['kind'] == 'whitespace' for token in snapshot['tokens'])
    assert http.post(path).json() == snapshot
    with repo.connection() as db:
        assert db.execute("SELECT count(*) FROM records WHERE kind='execution'").fetchone()[0] == 0


def test_batch_that_cannot_fit_reports_context_error_without_splitting(client, monkeypatch):
    from kanava.errors import fail

    http, services = client
    fixture = FixtureCli(services)
    fixture.review_outcome = 'pass'
    services.pipeline.cli = fixture
    project = create(http, text='\n\n'.join(['བོད་ ཡིག།'] * 4), processing={'mode': 'whole'})
    checked = []
    execute = fixture.execute

    def check(request_id, operation, prompt, *args, **kwargs):
        ids = [
            item['target_segment_id']
            for item in prompt['context'].get('items', [])
            if 'target_segment_id' in item
        ]
        checked.append(ids)
        if len(ids) > 2:
            fail('CONTEXT_TOO_LARGE', 'Complete request exceeds the configured context window.')
        return execute(request_id, operation, prompt, *args, **kwargs)

    monkeypatch.setattr(fixture, 'execute', check)
    assert services.pipeline.run_next()
    result = services.pipeline.detail(project['job_id'])
    assert result['job']['state'] == 'blocked'
    assert result['run']['error']['code'] == 'CONTEXT_TOO_LARGE'
    assert [ids for ids in checked if ids] == [[1, 2, 3, 4]]
    assert all(op != 'translation' for op, _ in fixture.calls)
