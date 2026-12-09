"""Durable exhaustion alerts; the hosted mail loop never holds a processing slot."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import stat
import time
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from urllib.parse import urlencode

import httpx

from .integrity import digest

log = logging.getLogger(__name__)
KIND = 'processing_alert'
MAX_ATTEMPTS = 3
MAX_AGE = 12 * 3600  # Resend remembers an idempotency key for twenty-four hours.


def queue_exhaustion(repo, db, run, code):
    if not getattr(repo, 'account_id', None):
        return
    reset = db.execute(
        "SELECT event_id FROM events WHERE entity_id=? AND kind='pipeline.retry_budget_reset' "
        "ORDER BY sequence DESC LIMIT 1",
        (run.job_id,),
    ).fetchone()
    alert_id = 'alert_' + digest(run.job_id + ':' + (reset[0] if reset else 'initial'))[:32]
    if db.execute('SELECT 1 FROM entities WHERE id=?', (alert_id,)).fetchone():
        return
    now = time.time()
    repo.put_entity(
        db,
        alert_id,
        KIND,
        {
            'alert_id': alert_id,
            'account_id': repo.account_id,
            'library': repo.directory.name,
            'job_id': run.job_id,
            'project_id': run.project_id,
            'code': code,
            'state': 'queued',
            'created': now,
            'available_at': now,
            'attempts': 0,
        },
        0,
    )


def _private_text(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'r') as handle:
        info = os.fstat(handle.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_mode & 0o077
            or info.st_uid != os.geteuid()
            or info.st_size > 16_384
        ):
            raise ValueError('Invalid private alert configuration file')
        return handle.read()


def _settings(root):
    # The credential lives outside native libraries and their backups.
    bundle = os.environ.get('KANAVA_RESEND_BUNDLE_FILE')
    if bundle:
        data = json.loads(_private_text(Path(bundle)))
        key = data['key']
    else:
        data = json.loads(_private_text(root / 'resend-alerts.json'))
        key_path = Path(os.environ.get('KANAVA_RESEND_KEY_FILE', '/run/secrets/resend_api_key'))
        key = _private_text(key_path).strip()
    sender, admin, recipients = data['from'], data['admin'], data['recipients']
    addresses = (sender, admin, *recipients.values())
    if (
        not isinstance(key, str)
        or not key.startswith('re_')
        or not all(isinstance(a, str) and '@' in a and '\r' not in a and '\n' not in a for a in addresses)
    ):
        raise ValueError('Invalid Resend alert configuration')
    return key, sender, admin, recipients


def _claim(repo, origin, sender, admin, recipient, at):
    recipients = list(dict.fromkeys(a for a in (recipient, admin) if a))
    with repo.connection() as db:
        rows = db.execute(
            """SELECT id FROM entities WHERE project_id IS NULL AND kind=?
            AND json_extract(data,'$.account_id')=? AND json_extract(data,'$.library')=?
            AND json_extract(data,'$.state')='queued' AND json_extract(data,'$.available_at')<=?
            ORDER BY updated_at,id LIMIT 10""",
            (KIND, repo.account_id, repo.directory.name, at),
        ).fetchall()
    if not rows:
        return
    with repo.transaction() as db:
        for (alert_id,) in rows:
            alert, version = repo.entity(db, alert_id, kind=KIND)
            if alert['state'] != 'queued' or alert['available_at'] > at:
                continue
            link = origin + '/?' + urlencode({'project': alert['project_id']})
            message = [
                {
                    'from': sender,
                    'to': [address],
                    'subject': 'Kanava translation needs attention',
                    'text': (
                        f"Translation exhausted its retries ({alert['code']}). "
                        f"Open Processing history: {link}"
                    ),
                }
                for address in recipients
            ]
            if at - alert['created'] >= MAX_AGE or alert['attempts'] >= MAX_ATTEMPTS:
                alert.update(state='failed', error='DELIVERY_BUDGET_EXHAUSTED')
            elif alert.get('message') and alert['message'] != message:
                alert.update(state='failed', error='DELIVERY_ADDRESS_CHANGED')
            else:
                alert.update(
                    message=message,
                    missing_account_address=not recipient,
                    attempts=alert['attempts'] + 1,
                    available_at=at + 60,
                )
                repo.put_entity(db, alert_id, KIND, alert, version)
                return alert
            repo.put_entity(db, alert_id, KIND, alert, version)


def latest_alert(repo, db, job_id):
    row = db.execute(
        """SELECT artifact_ref FROM entities JOIN records ON records.id=entities.record_id
        WHERE entities.project_id IS NULL AND entities.kind=? AND json_extract(data,'$.job_id')=?
        ORDER BY json_extract(data,'$.created') DESC LIMIT 1""",
        (KIND, job_id),
    ).fetchone()
    if row:
        alert = repo.document(db, row[0])
        summary = {key: alert.get(key) for key in ('state', 'attempts', 'error')}
        if alert.get('missing_account_address'):
            summary['missing_account_address'] = True
        return summary


def _finish(repo, alert_id, provider_ids, error, retryable):
    with repo.transaction() as db:
        alert, version = repo.entity(db, alert_id, kind=KIND)
        if provider_ids:
            alert.update(state='sent', provider_ids=provider_ids, error=None)
        else:
            retry = retryable and alert['attempts'] < MAX_ATTEMPTS
            alert.update(state='queued' if retry else 'failed', error=error)
        repo.put_entity(db, alert_id, KIND, alert, version)
    if alert['state'] == 'failed':
        log.warning('Processing alert %s could not be delivered: %s', alert_id, error)


async def deliver_one(client, repo, origin, settings):
    key, sender, admin, recipients = settings
    alert = await asyncio.to_thread(
        _claim, repo, origin, sender, admin, recipients.get(repo.account_id), time.time()
    )
    if not alert:
        return
    provider_ids, retryable = None, True
    try:
        async with asyncio.timeout(10):
            response = await client.post(
                'https://api.resend.com/emails/batch',
                json=alert['message'],
                headers={'Authorization': f'Bearer {key}', 'Idempotency-Key': alert['alert_id']},
            )
        if response.is_success:
            receipts = [item['id'] for item in response.json()['data']]
            if len(receipts) != len(alert['message']) or not all(
                isinstance(receipt, str) and receipt for receipt in receipts
            ):
                raise ValueError('Missing delivery receipt')
            provider_ids, error = receipts, None
        else:
            error = f'RESEND_HTTP_{response.status_code}'
            retryable = response.status_code in (408, 429) or response.status_code >= 500
    except (httpx.TransportError, TimeoutError):
        error = 'RESEND_CONNECTION_FAILED'
    except (ValueError, KeyError, TypeError):
        error = 'RESEND_RECEIPT_UNVERIFIED'
    await asyncio.to_thread(_finish, repo, alert['alert_id'], provider_ids, error, retryable)


async def _deliver(root, origin, accounts, apps):
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as client:
        while True:
            try:
                settings = await asyncio.to_thread(_settings, root)
            except FileNotFoundError:
                settings = None
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                settings = None
                log.warning('Kanava Resend alert configuration is invalid.')
            if settings:
                try:
                    enabled = {
                        account['id']
                        for account in await asyncio.to_thread(accounts.list)
                        if account['enabled']
                    }
                except Exception as exc:
                    enabled = set()
                    log.warning('Could not resolve Kanava alert accounts: %s', type(exc).__name__)
                for (aid, _), app in list(apps.items()):
                    if aid in enabled:
                        try:
                            await deliver_one(client, app.state.services.workspace.repo, origin, settings)
                        except Exception as exc:
                            log.warning('Could not process Kanava alert: %s', type(exc).__name__)
            await asyncio.sleep(15)


@asynccontextmanager
async def hosted_alerts(root, origin, accounts, apps, enabled):
    task = asyncio.create_task(_deliver(root, origin, accounts, apps)) if enabled else None
    try:
        yield
    finally:
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
