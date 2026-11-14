"""An API client can install policy before any machine stage, using the existing job controls."""


import json

import pytest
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
            "name": "Translation standard", "scope": "project", "scope_id": project_id,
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
        entry = {**glossary["common_fields"], **dict(zip(glossary["columns"], glossary["rows"][0], strict=True))}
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
        "/api/projects", headers={"X-Operation-Id": "import1"},
        json={"title": "Policy setup", "text": "བོད་ ཡིག།", "auto_process": True},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "IDEMPOTENCY_CONFLICT"


@pytest.mark.parametrize(('mode', 'expected_groups'), [('batch', 2), ('whole', 1)])
def test_project_processing_groups_model_calls_and_retains_per_passage_evidence(client, mode, expected_groups):
    http, services = client
    fixture = FixtureCli(services)
    fixture.review_outcome = 'pass'
    services.pipeline.cli = fixture
    project = create(http, text='\n\n'.join(['བོད་ ཡིག།'] * 4), processing={'mode': mode, 'batch_size': 2})
    project_id, job_id = project['project']['project_id'], project['job_id']
    assert project['project']['processing'] == {'mode': mode, 'batch_size': 2}
    # A project edit changes later runs without rebinding a queued run.
    patch = http.patch(f'/api/projects/{project_id}/management', json={
        'operation_id': 'change-mode', 'expected_version': 1, 'title': 'Policy setup',
        'processing': {'mode': 'segment', 'batch_size': 2},
    })
    assert patch.status_code == 200, patch.text
    assert patch.json()['processing']['mode'] == 'segment'
    assert services.pipeline.run_next()
    detail = http.get(f'/api/jobs/{job_id}').json()
    assert detail['run']['state'] == 'completed', detail
    assert detail['run']['processing']['mode'] == mode
    assert detail['run']['completed_segments'] == 4
    assert [operation for operation, _ in fixture.calls].count('segmentation') == 1
    assert [operation for operation, _ in fixture.calls].count('tokenization') == 0
    assert [operation for operation, _ in fixture.calls].count('translation') == expected_groups
    assert [operation for operation, _ in fixture.calls].count('review') == 2 * expected_groups
    assert all('policy_documents' in prompt['context']['shared']
               for operation, prompt in fixture.calls if operation == 'translation')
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


def test_invalid_batch_member_preserves_valid_passages_and_retries_only_failure(client):
    http, services = client
    fixture = FixtureCli(services)
    services.pipeline.cli = fixture
    project = create(http, text='བོད་ ཡིག།\n\nབོད་ ཡིག།', processing={'mode': 'whole'})
    job_id = project['job_id']

    def break_alignment(operation, value):
        if operation == 'translation':
            value.items[-1].outputs[-1].alignment[0].target_spans[0].end = 1
        return value

    fixture.transform_result = break_alignment
    assert services.pipeline.run_next()
    assert http.get(f'/api/jobs/{job_id}').json()['run']['state'] == 'failed'
    for edition in project['editions']:
        eid = edition['translation_edition_id']
        assert http.get(f"/api/editions/{eid}/segments/1").json()['head']
        assert http.get(f"/api/editions/{eid}/segments/2").json()['head'] is None
    fixture.transform_result = None
    assert http.post(f'/api/jobs/{job_id}/control', json={'action': 'retry'}).status_code == 200
    assert services.pipeline.run_next()
    detail = http.get(f'/api/jobs/{job_id}').json()
    assert detail['run']['state'] == 'completed', detail
    calls = [tuple(item['target_segment_id'] for item in prompt['context']['items'])
             for operation, prompt in fixture.calls if operation == 'translation']
    assert calls[0] == (1, 2) and all(call == (2,) for call in calls[1:])


@pytest.mark.parametrize('stage', ['translation', 'review'])
def test_batch_timeout_splits_and_retry_reuses_accepted_parts(client, stage):
    http, services = client
    fixture = FixtureCli(services)
    fixture.review_outcome = 'pass'
    fixture.fail_code = 'EXECUTION_TIMEOUT'
    services.pipeline.cli = fixture
    project = create(http, text='\n\n'.join(['བོད་ ཡིག།'] * 4), processing={'mode': 'whole'})
    job_id = project['job_id']
    eid = project['editions'][0]['translation_edition_id']

    def members(operation, prompt):
        if operation != stage:
            return ()
        context = prompt['context']
        if stage == 'translation':
            return tuple(item['target_segment_id'] for item in context['items'])
        items = [{**context['shared'], **item['context']} for item in context['items']]
        if stage == 'review':
            if items[0]['pair']['translation_edition_id'] != eid:
                return ()
            return tuple(item['pair']['segment_id'] for item in items)
        return tuple(item['target_segment']['segment_id'] for item in items)

    def fail_request(operation, prompt):
        ids = members(operation, prompt)
        return ids == (1, 2, 3, 4) or 3 in ids

    fixture.fail_request = fail_request
    assert services.pipeline.run_next()
    detail = http.get(f'/api/jobs/{job_id}').json()
    assert detail['run']['state'] == 'failed', detail
    calls = [(ids, prompt) for operation, prompt in fixture.calls if (ids := members(operation, prompt))]
    assert [ids for ids, _ in calls[:3]] == [(1, 2, 3, 4), (1, 2), (3, 4)]
    assert all(ids == (3,) for ids, _ in calls[3:-1])
    assert calls[-1][0] == (4,)
    def expand(prompt):
        context = prompt['context']
        return [{**item, 'context': {**context['shared'], **item['context']}} for item in context['items']]

    root_items = expand(calls[0][1])
    for ids, prompt in calls[1:]:
        assert expand(prompt) == [root_items[sid - 1] for sid in ids]

    def state(sid):
        return http.get(f'/api/editions/{eid}/segments/{sid}').json()

    if stage == 'translation':
        assert state(3)['head'] is None
        assert all(state(sid)['head'] for sid in (1, 2, 4))
    elif stage == 'review':
        assert not state(3)['reviews']
        assert all(state(sid)['reviews'] for sid in (1, 2, 4))

    fixture.calls.clear()
    fixture.fail_request = lambda operation, prompt: False
    assert http.post(f'/api/jobs/{job_id}/control', json={'action': 'retry'}).status_code == 200
    assert services.pipeline.run_next()
    detail = http.get(f'/api/jobs/{job_id}').json()
    assert detail['run']['state'] == 'completed', detail
    assert detail['run']['completed_segments'] == 4
    resumed = [(ids, prompt) for operation, prompt in fixture.calls if (ids := members(operation, prompt))]
    assert [ids for ids, _ in resumed] == [(3,)]
    assert expand(resumed[0][1]) == [root_items[2]]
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

    services.projects.segment(version, [SegmentProposal(text=text, type='prose', formatting='body',
        list_item_id=None, boundary_uncertain=False, boundary_reason=None)], provenance)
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


def test_batch_that_cannot_fit_splits_before_model_execution(client, monkeypatch):
    from kanava.cli import Cli
    from kanava.errors import fail

    http, services = client
    fixture = FixtureCli(services)
    fixture.preflight = lambda profile: {'effective_context_window': 475000}
    fixture.review_outcome = 'pass'
    services.pipeline.cli = fixture
    project = create(http, text='\n\n'.join(['བོད་ ཡིག།'] * 4), processing={'mode': 'whole'})
    checked = []

    def check(prompt, schema, preflight, profile):
        data = json.loads(prompt)['context']
        ids = [item['target_segment_id'] for item in data.get('items', []) if 'target_segment_id' in item]
        checked.append(ids)
        if len(ids) > 2:
            fail('CONTEXT_TOO_LARGE', 'Complete request exceeds the configured context window.')

    monkeypatch.setattr(Cli, 'budget', staticmethod(check))
    assert services.pipeline.run_next()
    assert services.pipeline.detail(project['job_id'])['job']['state'] == 'completed'
    assert [ids for ids in checked if ids] == [[1, 2, 3, 4], [1, 2], [3, 4]]
    calls = [prompt['context'] for op, prompt in fixture.calls if op == 'translation']
    assert [len(context['items']) for context in calls] == [2, 2]
    assert all('source' in context['shared'] and 'policy_documents' in context['shared'] for context in calls)
