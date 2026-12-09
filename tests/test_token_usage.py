import json

from fastapi.testclient import TestClient
from test_external_reviews import review_work as review_work

from kanava import agent_cli
from kanava.api import create_app
from kanava.contracts import ExecutionProfile, ExecutionRecord, ModelRequest
from kanava.review_contracts import ReviewSessionOpen
from kanava.storage import now


def test_ledger_counts_physical_attempts_and_backfills_legacy_receipts(review_work):
    services, project, *_ = review_work
    repo = services.workspace.repo
    pid = project['project']['project_id']
    with repo.transaction() as db:
        ref = repo.artifact(db, b'')
        profile_ref = repo.artifact(db, ExecutionProfile())
        request = ModelRequest(
            request_id='request-proof',
            operation='review',
            project_id=pid,
            text_version_id=project['source_edition']['active_text_version_id'],
            segment_id=None,
            context_ref=ref,
            instructions_ref=ref,
            response_schema_ref=ref,
            execution_profile_ref=profile_ref,
            created_at=now(),
        )
        repo.record(db, request.request_id, 'model_request', request)
        stdout_ref = repo.artifact(
            db,
            json.dumps(
                {
                    'type': 'turn.completed',
                    'usage': {
                        'input_tokens': 100,
                        'cached_input_tokens': 25,
                        'output_tokens': 20,
                        'reasoning_output_tokens': 10,
                    },
                }
            ).encode(),
        )
        parent = ExecutionRecord(
            attempt_id='attempt-proof',
            request_id=request.request_id,
            operation='review',
            transport='cli',
            execution_profile_ref=profile_ref,
            prompt_ref=ref,
            response_schema_ref=ref,
            stdout_ref=stdout_ref,
            stderr_ref=ref,
            response_ref=None,
            command=[],
            requested_model='gpt-6.1-sol',
            requested_reasoning='xhigh',
            effective_model=None,
            effective_reasoning=None,
            context_verified=False,
            context_evidence='Rejected response.',
            exit_code=0,
            status='failed',
            started_at=now(),
            completed_at=now(),
        )
        parent_ref = repo.record(db, parent.attempt_id, 'execution', parent)
        for values in (
            {'attempt_id': 'member-proof', 'batch_execution_ref': parent_ref},
            {'attempt_id': 'timed-out-proof', 'process_started': True, 'stdout_ref': ref},
            {'attempt_id': 'preflight-proof', 'process_started': False, 'stdout_ref': ref},
        ):
            attempt = parent.model_copy(update=values)
            repo.record(db, attempt.attempt_id, 'execution', attempt)
        services.workspace.audit(
            db,
            request.request_id,
            'execution.started',
            {
                'attempt_id': 'pending-proof',
                'operation': 'review',
                'profile_ref': profile_ref,
                'started_at': now(),
            },
        )

    app = create_app(repo.directory, enable_workers=False, allowed_hosts=['testserver'])
    with TestClient(app, headers={'X-Kanava-Client': 'test'}) as client:
        response = client.get(f'/api/projects/{pid}/token-usage?limit=1')
        assert response.is_success, response.text
        report = response.json()
    review = report['by_operation']['review']
    assert review['coverage'] == {'reported': 1, 'partial': 0, 'unknown': 2, 'not_started': 1}
    assert review['tokens']['uncached_input_tokens'] == {'reported_tokens': 75, 'unknown_items': 2}
    assert review['tokens']['output_tokens'] == {'reported_tokens': 20, 'unknown_items': 2}
    assert report['totals']['coverage']['unknown'] == 5  # three external sessions plus two native attempts
    assert report['next_offset'] == 1 and len(report['items']) == 1


def test_external_usage_import_is_bound_versioned_and_counted_once(
    review_work, tmp_path, monkeypatch, capsys
):
    services, project, _, run, sessions = review_work
    session = services.external_reviews.session(
        run,
        ReviewSessionOpen(
            operation_id='register-codex-proof',
            reviewer_id='fixture-checker',
            external_session_id='codex-fixture',
            tool='codex',
            model='gpt-6.2-sol',
            execution_evidence='Synthetic Codex usage receipt for this integration test.',
        ),
    )['session_id']
    app = create_app(services.workspace.repo.directory, enable_workers=False)
    monkeypatch.setattr(
        agent_cli.httpx, 'Client', lambda **kwargs: TestClient(app, base_url=kwargs['base_url'])
    )
    report_path = tmp_path / 'codex.jsonl'
    events = [
        {'type': 'session_meta', 'payload': {'id': 'codex-fixture'}},
        {
            'type': 'event_msg',
            'payload': {
                'type': 'token_count',
                'info': {
                    'total_token_usage': {
                        'input_tokens': 300,
                        'cached_input_tokens': 100,
                        'output_tokens': 40,
                        'reasoning_output_tokens': 20,
                    }
                },
            },
        },
        {
            'type': 'event_msg',
            'payload': {
                'type': 'token_count',
                'info': {
                    'total_token_usage': {
                        'input_tokens': 500,
                        'cached_input_tokens': 200,
                        'output_tokens': 70,
                        'reasoning_output_tokens': 30,
                    }
                },
            },
        },
    ]
    report_path.write_text(''.join(json.dumps(event) + '\n' for event in events))
    command = [
        '--no-profile',
        'review-usage',
        run,
        session,
        '--codex-log',
        str(report_path),
        '--operation-id',
        'usage-proof',
    ]
    for _ in range(2):
        assert agent_cli.main(command) == 0
        receipt = json.loads(capsys.readouterr().out)
        assert (
            receipt['usage']['input_tokens'] == 500
            and receipt['version'] == 1
            and receipt['complete'] is False
        )
    assert agent_cli.main(['--no-profile', 'usage', project['project']['project_id']]) == 0
    report = json.loads(capsys.readouterr().out)['by_operation']['external_verification']
    assert report['tokens']['uncached_input_tokens'] == {'reported_tokens': 300, 'unknown_items': 2}

    with TestClient(app, base_url='http://127.0.0.1', headers={'X-Kanava-Client': 'test'}) as client:
        path = f'/api/review-runs/{run}/sessions/'
        body = {key: receipt[key] for key in ('external_session_id', 'usage', 'source')}
        body.update(operation_id='finish-proof', expected_version=1, complete=True)
        assert client.put(path + sessions['lead'] + '/usage', json=body).status_code == 409
        assert client.put(path + session + '/usage', json={**body, 'expected_version': 0}).status_code == 409
        assert client.put(path + session + '/usage', json=body).json()['version'] == 2
        report = client.get('/api/library/token-usage').json()['by_operation']['external_verification']
        assert report['tokens']['input_tokens'] == {'reported_tokens': 500, 'unknown_items': 1}
        assert report['coverage']['reported'] == 1

    from kanava.file_backups import export_library, restore_library

    export_library(services.workspace.repo.directory, tmp_path / 'checkpoint')
    restore_library(tmp_path / 'checkpoint', tmp_path / 'restored')
    restored = create_app(tmp_path / 'restored', enable_workers=False, allowed_hosts=['testserver'])
    with TestClient(restored, headers={'X-Kanava-Client': 'test'}) as client:
        assert (
            client.get('/api/library/token-usage').json()['by_operation']['external_verification'] == report
        )
