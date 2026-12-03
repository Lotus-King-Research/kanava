import json
from contextlib import contextmanager

from fastapi.testclient import TestClient
from test_manual_review import checkpoint
from test_passage_fix import configure, correction
from test_pipeline import FixtureCli
from test_pipeline import queued as queued
from test_research_memory import library as library

from kanava import model_catalog
from kanava.api import create_app
from kanava.contracts import ExecutionProfile
from kanava.pipeline import Pipeline


def selection(data):
    return dict(expected_version=data['version'], slots=data['slots'].copy(),
                roles=data['roles'].copy(), custom=list(data['custom']))


def test_refresh_discovery_and_atomic_role_settings(tmp_path, monkeypatch):
    monkeypatch.setenv('KANAVA_AI_REVIEW_TRANSPORT', 'antigravity')
    monkeypatch.setattr('kanava.antigravity_review.connection', lambda _: ('agy', {}))
    monkeypatch.setattr('kanava.cli.Cli.executable', lambda _: 'codex')

    def command(args, env):
        if args[0] == 'agy':
            return 'gemini-next-xhigh\tGemini Next\n'
        return json.dumps({'models': [{'slug': 'next', 'context_window': 100000,
                                      'supported_reasoning_levels': [{'effort': 'high'}, {'effort': 'max'}]}]})

    monkeypatch.setattr(model_catalog, 'command', command)
    app = create_app(tmp_path, enable_workers=False)
    with TestClient(app, base_url='http://127.0.0.1', headers={'X-Kanava-Client': 'test'}) as client:
        path = '/api/settings/models'
        old = client.get(path).json()
        updated = client.post(path + '/refresh', json={'expected_version': old['version']}).json()
        assert not updated['warnings'] and len(updated['available']) == 3
        assert client.get('/api/execution/preflight').json()['code'] == 'MODEL_UNAVAILABLE'
        body = selection(updated)
        body['slots'] = dict(primary='codex/next/max', secondary='gemini/gemini-next/xhigh', tertiary='codex/other/high')
        body['custom'].append(dict(provider='codex', model='other', reasoning='high'))
        body['roles']['research'] = 'tertiary'
        assert client.put(path, json=body).is_success
        assert client.put(path, json=body).status_code == 409
        current = client.get(path).json()
        assert current['roles']['research'] == 'tertiary'
        assert client.get('/api/settings/global/execution').json()['data']['model'] == 'next'
        execution = '/api/settings/global/execution'
        changed = client.put(execution, json={'expected_version': 0, 'data': {'timeout_seconds': 300}})
        assert changed.json()['data']['model'] == 'next'
        assert client.put(execution, json={'expected_version': changed.json()['version'],
                                           'data': {'model': 'override'}}).status_code == 422
        assert client.get('/api/settings/ai-review').json()['model'] == 'gemini-next'
        invalid = selection(current)
        invalid['roles']['research'] = 'secondary'
        assert client.put(path, json=invalid).status_code == 422
        assert client.get(path).json() == current
        monkeypatch.setattr(model_catalog, 'command', lambda *_: '')
        retained = client.post(path + '/refresh', json={'expected_version': current['version']}).json()
        assert len(retained['warnings']) == 2 and retained['available'] == current['available']


def assign(repo, role, slot, provider, model, reasoning):
    with repo.connection() as db:
        catalog, version = model_catalog.load(repo, db)
    body = selection(catalog.view(version))
    choice = model_catalog.Choice(provider=provider, model=model, reasoning=reasoning)
    body['custom'].append(choice.model_dump())
    body['slots'][slot] = choice.key
    body['roles'][role] = slot
    model_catalog.save(repo, model_catalog.SaveModels(**body))


def test_queued_fix_and_its_review_resolve_separately(library, monkeypatch):
    s, project, eid, _ = library
    repo = s.workspace.repo
    configure(s, project, enabled=True, rounds=1)
    checkpoint(s, eid)
    fixture = FixtureCli(s)
    correction(fixture, pass_round=1)
    worker = Pipeline(s, fixture)
    calls = []
    execute = fixture.execute

    def record(request_id, operation, prompt, model, profile, **kwargs):
        calls.append((operation, profile.model, profile.reasoning))
        if operation == 'translation':
            assign(repo, 'review', 'secondary', 'gemini', 'gemini-next', 'high')
        return execute(request_id, operation, prompt, model, profile, **kwargs)

    monkeypatch.setattr(fixture, 'execute', record)
    assert worker.run_next()
    assign(repo, 'correction', 'tertiary', 'codex', 'fix-model', 'medium')
    assert worker.run_next()
    assert s.editor.state(eid, 1)['fix']['stage'] == 'fix_passed'
    assert calls[1:] == [('translation', 'fix-model', 'medium'), ('review', 'gemini-next', 'high')]


def test_reviewer_changes_provider_while_waiting_for_capacity(library, monkeypatch):
    s, *_ = library
    worker = Pipeline(s)
    acquired = []

    @contextmanager
    def capacity(cancel, *, review):
        acquired.append(review)
        if review:
            assign(worker.r, 'review', 'secondary', 'codex', 'new-reviewer', 'high')
        yield

    monkeypatch.setattr(worker.cli, 'execution_slot', capacity)
    request = {'request_id': 'waiting', 'execution_profile_ref': 'original'}
    with worker._dispatch(request, 'review', ExecutionProfile(), None) as selected:
        assert selected.model == 'new-reviewer'
        assert acquired == [True, False]


def test_retry_uses_new_slot_and_keeps_the_original_request(queued):
    s, worker, fixture, project = queued
    repo = s.workspace.repo
    fixture.fail_operation = 'translation'
    assert worker.run_next()
    job = project['job_id']
    step = next(v for v in worker.detail(job)['steps'] if v['operation'] == 'translation')
    with repo.connection() as db:
        original = repo.load(db, step['request_id'])
    assign(repo, 'translation', 'primary', 'codex', 'replacement', 'high')
    fixture.fail_operation = None
    worker.control(job, 'retry')
    assert worker.run_next()
    assert worker.detail(job)['run']['state'] == 'completed'
    with repo.connection() as db:
        assert repo.load(db, step['request_id']) == original
        step = repo.entity(db, step['step_id'])[0]
        attempts = [repo.load(db, a) for a in step['attempt_ids']]
        new_ref = attempts[-1]['execution_profile_ref']
        assert repo.document(db, new_ref)['model'] == 'replacement'
        assert attempts[0]['execution_profile_ref'] != new_ref
        assert not s.workspace.execution_profile_matches(db, original['execution_profile_ref'], new_ref, 'another-request')
