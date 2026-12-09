import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from kanava import processing_alerts
from kanava.storage import Repository


def test_read_private_resend_bundle(tmp_path, monkeypatch):
    bundle = tmp_path / 'resend-bundle.json'
    data = {
        'key': 're_test',
        'from': 'Kanava <kanava@alerts.example.com>',
        'admin': 'admin@example.com',
        'recipients': {'account_test': 'owner@example.com'},
    }
    bundle.write_text(json.dumps(data))
    bundle.chmod(0o600)
    monkeypatch.setenv('KANAVA_RESEND_BUNDLE_FILE', str(bundle))
    assert processing_alerts._settings(tmp_path) == (
        data['key'],
        data['from'],
        data['admin'],
        data['recipients'],
    )
    bundle.chmod(0o644)
    with pytest.raises(ValueError, match='Invalid private alert configuration file'):
        processing_alerts._settings(tmp_path)


def test_exhaustion_alert_survives_retry_with_same_delivery_identity(tmp_path, monkeypatch):
    root = tmp_path / 'library'
    repo = Repository(root)
    repo.account_id = 'account_test'
    run = SimpleNamespace(job_id='job_test', project_id='project_test')
    with repo.transaction() as db:
        processing_alerts.queue_exhaustion(repo, db, run, 'EXECUTION_TIMEOUT')
        processing_alerts.queue_exhaustion(repo, db, run, 'EXECUTION_TIMEOUT')
    calls = []
    at = [processing_alerts.time.time()]

    def response(request):
        assert request.url.path == '/emails/batch'
        calls.append((request.headers['Idempotency-Key'], json.loads(request.content)))
        return (
            httpx.Response(429)
            if len(calls) == 1
            else httpx.Response(200, json={'data': [{'id': 'owner-receipt'}, {'id': 'admin-receipt'}]})
        )

    async def deliver(repository):
        settings = (
            're_test',
            'Kanava <kanava@alerts.example.com>',
            'admin@example.com',
            {'account_test': 'owner@example.com'},
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            await processing_alerts.deliver_one(client, repository, 'https://translate.example.com', settings)

    monkeypatch.setattr(processing_alerts.time, 'time', lambda: at[0])
    asyncio.run(deliver(repo))
    with repo.connection() as db:
        assert processing_alerts.latest_alert(repo, db, run.job_id) == {
            'state': 'queued',
            'attempts': 1,
            'error': 'RESEND_HTTP_429',
        }

    restarted = Repository(root)
    restarted.account_id = repo.account_id
    at[0] += 61
    asyncio.run(deliver(restarted))
    asyncio.run(deliver(restarted))
    assert len(calls) == 2 and calls[0] == calls[1]
    assert [mail['to'] for mail in calls[0][1]] == [['owner@example.com'], ['admin@example.com']]
    assert 'https://translate.example.com/?project=project_test' in calls[0][1][0]['text']
    with restarted.connection() as db:
        assert processing_alerts.latest_alert(restarted, db, run.job_id) == {
            'state': 'sent',
            'attempts': 2,
            'error': None,
        }
