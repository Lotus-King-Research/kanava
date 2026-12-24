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
    return dict(
        expected_version=data['version'],
        slots=data['slots'].copy(),
        roles=data['roles'].copy(),
        custom=list(data['custom']),
    )


def test_refresh_discovery_and_atomic_role_settings(tmp_path, monkeypatch):
    monkeypatch.setattr('kanava.claude.connected', lambda _: False)
    monkeypatch.setattr('kanava.antigravity_review.connection', lambda _: ('agy', {}))
    monkeypatch.setattr('kanava.cli.Cli.executable', lambda _: 'codex')

    def command(args, env):
        if args[0] == 'agy':
            return 'gemini-9-neon-xhigh\tGemini Next\n'
        return json.dumps(
            {
                'models': [
                    {
                        'slug': 'gpt-9-sol',
                        'context_window': 100000,
                        'supported_reasoning_levels': [{'effort': 'high'}, {'effort': 'max'}],
                    }
                ]
            }
        )

    monkeypatch.setattr(model_catalog, 'command', command)
    app = create_app(tmp_path, enable_workers=False)
    with TestClient(app, base_url='http://127.0.0.1', headers={'X-Kanava-Client': 'test'}) as client:
        path = '/api/settings/models'
        old = client.get(path).json()
        updated = client.post(path + '/refresh', json={'expected_version': old['version']}).json()
        assert len(updated['available']) == 4
        # A provider that is not connected says so, rather than quietly keeping an old list.
        assert updated['warnings'] == [
            'Claude is not connected, so its models were not refreshed. Connect it in Settings › Connections.'
        ]
        assert client.get('/api/execution/preflight').json()['code'] == 'MODEL_UNAVAILABLE'
        body = selection(updated)
        body['slots'] = dict(
            primary='codex/gpt-9-sol/max',
            secondary='gemini/gemini-9-neon/xhigh',
            tertiary='codex/gpt-8-sol/high',
        )
        body['custom'].append(dict(provider='codex', model='gpt-8-sol', reasoning='high'))
        body['roles']['research'] = 'tertiary'
        assert client.put(path, json=body).is_success
        assert client.put(path, json=body).status_code == 409
        current = client.get(path).json()
        assert current['roles']['research'] == 'tertiary'
        assert client.get('/api/settings/global/execution').json()['data']['model'] == 'gpt-9-sol'
        execution = '/api/settings/global/execution'
        changed = client.put(execution, json={'expected_version': 0, 'data': {'timeout_seconds': 300}})
        assert changed.json()['data']['model'] == 'gpt-9-sol'
        assert (
            client.put(
                execution, json={'expected_version': changed.json()['version'], 'data': {'model': 'override'}}
            ).status_code
            == 422
        )
        invalid = selection(current)
        invalid['roles']['research'] = 'secondary'
        assert client.put(path, json=invalid).status_code == 422
        assert client.get(path).json() == current
        monkeypatch.setattr(model_catalog, 'command', lambda *_: '')
        retained = client.post(path + '/refresh', json={'expected_version': current['version']}).json()
        assert len(retained['warnings']) == 3 and retained['available'] == current['available']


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
            assign(repo, 'review', 'secondary', 'gemini', 'gemini-9-neon', 'high')
        return execute(request_id, operation, prompt, model, profile, **kwargs)

    monkeypatch.setattr(fixture, 'execute', record)
    assert worker.run_next()
    assign(repo, 'correction', 'tertiary', 'codex', 'gpt-8-sol', 'medium')
    assert worker.run_next()
    assert s.editor.state(eid, 1)['fix']['stage'] == 'fix_passed'
    assert calls[1:] == [('translation', 'gpt-8-sol', 'medium'), ('review', 'gemini-9-neon', 'high')]


def test_reviewer_changes_provider_while_waiting_for_capacity(library, monkeypatch):
    s, *_ = library
    worker = Pipeline(s)
    acquired = []

    @contextmanager
    def capacity(cancel, *, review):
        acquired.append(review)
        if review:
            assign(worker.r, 'review', 'secondary', 'codex', 'gpt-9-sol', 'high')
        yield

    monkeypatch.setattr(worker.cli, 'execution_slot', capacity)
    request = {'request_id': 'waiting', 'execution_profile_ref': 'original'}
    with worker._dispatch(request, 'review', ExecutionProfile(), None) as selected:
        assert selected.model == 'gpt-9-sol'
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
    assign(repo, 'translation', 'primary', 'codex', 'gpt-9-sol', 'high')
    fixture.fail_operation = None
    worker.control(job, 'retry')
    assert worker.run_next()
    assert worker.detail(job)['run']['state'] == 'completed'
    with repo.connection() as db:
        assert repo.load(db, step['request_id']) == original
        step = repo.entity(db, step['step_id'])[0]
        attempts = [repo.load(db, a) for a in step['attempt_ids']]
        new_ref = attempts[-1]['execution_profile_ref']
        assert repo.document(db, new_ref)['model'] == 'gpt-9-sol'
        assert attempts[0]['execution_profile_ref'] != new_ref
        assert not s.workspace.execution_profile_matches(
            db, original['execution_profile_ref'], new_ref, 'another-request'
        )


def test_policy_filters_old_settings_refresh_and_manual_choices(library, monkeypatch):
    import pytest

    from kanava.errors import KanavaError

    s, *_ = library
    repo = s.workspace.repo
    blocked = [
        ('codex', 'gpt-6.2-astra'),
        ('codex', 'gpt-6.4-astra'),
        ('codex', 'gpt-6.3-astra-sol'),
        ('codex', 'gpt-6-luna'),
        ('codex', 'gpt-7-terra'),
        ('codex', 'gpt-8-sol-astra'),
        ('claude', 'claude-fable-5-1'),
        ('claude', 'claude-FABLE'),
        ('gemini', 'gemini-4-argon'),
        ('gemini', 'gemini-4-carbon-fable'),
        ('claude', 'gpt-6.2-astra'),
    ]
    with repo.transaction() as db:
        catalog, version = model_catalog.load(repo, db)
        assert catalog.slots['tertiary'] == 'claude/claude-opus-5-5/max'
        old = [model_catalog.Choice(provider=p, model=m, reasoning='max') for p, m in blocked]
        catalog.available = [c for c in catalog.available if c.provider != 'claude'] + old
        catalog.custom.append(old[0])
        catalog.slots['tertiary'] = old[0].key
        catalog.roles['research'] = 'tertiary'
        version = repo.save_setting(db, 'global', 'model_catalog', catalog.model_dump(), version)
    with repo.connection() as db:
        current, _ = model_catalog.load(repo, db)
        assert 'astra' not in current.model_dump_json().lower()
        assert not current.custom
        assert 'claude/claude-opus-5-5/max' in current.choices()
        with pytest.raises(KanavaError, match='unavailable'):
            model_catalog.resolve(repo, db, 'research')
    monkeypatch.setattr('kanava.claude.connected', lambda _: True)
    monkeypatch.setattr(
        'kanava.claude.choices',
        lambda _: [
            *[c for c in catalog.available if c.provider == 'claude'],
            model_catalog.Choice(provider='claude', model='claude-opus-5-5', reasoning='max'),
        ],
    )
    monkeypatch.setattr(
        model_catalog, 'codex_choices', lambda _: [c for c in catalog.available if c.provider == 'codex']
    )
    monkeypatch.setattr(
        model_catalog, 'gemini_choices', lambda _: [c for c in catalog.available if c.provider == 'gemini']
    )
    refreshed = model_catalog.refresh(s.workspace, version)
    assert {c['model'] for c in refreshed['available']} == {
        'gpt-6.2-sol',
        'gemini-4-hydrogen',
        'claude-opus-5-5',
    }
    body = selection(refreshed)
    body['slots']['tertiary'] = 'claude/claude-opus-5-5/max'
    for choice in old:
        with pytest.raises(KanavaError, match='disabled'):
            model_catalog.save(repo, model_catalog.SaveModels(**{**body, 'custom': [choice]}))
    model_catalog.save(repo, model_catalog.SaveModels(**body))
    with repo.connection() as db:
        selected = model_catalog.resolve(repo, db, 'research')
        assert (selected.transport, selected.model, selected.reasoning) == (
            'claude',
            'claude-opus-5-5',
            'max',
        )
    for provider, name in [
        ('codex', 'gpt-10.4-sol'),
        ('codex', 'gpt-6.3-astra'),
        ('claude', 'claude-sonnet-6'),
        ('gemini', 'gemini-5.1-carbon'),
        ('gemini', 'gemini-5-neon'),
    ]:
        assert model_catalog.model_allowed(provider, name)


def test_preflight_names_the_provider_it_checked_and_the_reviewer(tmp_path, monkeypatch):
    """#325: a passing check says it checked the translation provider, and which provider reviews use."""
    app = create_app(tmp_path / 'library', enable_workers=False)
    checked = []
    monkeypatch.setattr(
        app.state.services.pipeline.cli,
        'preflight',
        lambda profile: checked.append(profile) or {'schema_version': 1, 'cli_version': 'codex-cli 0.170.0'},
    )
    repo = app.state.services.workspace.repo
    with repo.connection() as db:
        catalog, _ = model_catalog.load(repo, db)
    with TestClient(app, base_url='http://127.0.0.1') as client:
        result = client.get('/api/execution/preflight').json()
    assert result['role'] == 'translation' and result['cli_version'] == 'codex-cli 0.170.0'
    assert (
        result['provider'] == catalog.select('translation').provider
        and checked[0].model == catalog.select('translation').model
    )
    assert result['review_provider'] == catalog.select('review').provider
