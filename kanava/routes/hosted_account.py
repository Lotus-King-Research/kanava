"""Hosted library selection and browser recovery."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Literal

from fastapi import Query, Request
from pydantic import BaseModel, Field, ValidationError

from ..backups import audit_database
from ..errors import fail
from ..integrity import digest, json_bytes


class RecoveryStore(BaseModel):
    keyPath: str | list[str] | None
    autoIncrement: bool
    rows: list[dict[str, Any]]


class RecoveryDatabase(BaseModel):
    name: str
    version: int = Field(ge=1)
    stores: dict[str, RecoveryStore]


class RecoverySnapshot(BaseModel):
    local: dict[str, str]
    databases: list[RecoveryDatabase]


def register_account_routes(app, root, accounts, library, authenticated):
    @app.post('/api/account/editor-timing', status_code=204)
    async def editor_timing(
        request: Request,
        action: Literal['ready', 'reading'],
        phase: Literal['save', 'advance'],
        ms: int = Query(ge=1000),
    ):
        # Slow client timings are visible in the access log. Never write them to the library.
        authenticated(request, session_only=True)

    @app.put('/api/account/library')
    async def select_library(request: Request):
        account = authenticated(request)
        if account.get('credential'):
            fail('AGENT_LIBRARY_FIXED', 'A named agent credential cannot change the account library.', 403)
        body = await request.json()
        name = body.get('name', '')
        if not isinstance(name, str) or Path(name).name != name or name in {'', '.', '..'}:
            fail('LIBRARY_INVALID', 'Choose a restored account library.')
        path = root / 'accounts' / account['id'] / name / 'kanava.sqlite3'
        if not path.is_file():
            fail('LIBRARY_MISSING', 'The account library does not exist.', 404)
        await asyncio.to_thread(audit_database, path)
        accounts.select_library(account['id'], name)
        return {'library': name}

    @app.get('/api/account/recovery')
    async def recovery(request: Request):
        account = authenticated(request, session_only=True)
        inner = await library(account['id'], account.get('library', 'library'))
        repo = inner.state.services.workspace.repo
        with repo.connection() as db:
            entries = repo.entities(db, 'account_recovery')
        # A browser sends each record on its own; an empty snapshot is a record it removed (#445). A removal
        # stays in the answer while the whole snapshot from before, under the key its record keys extend,
        # still holds the record (#468).
        present = {
            entry['key'] for entry in entries if entry['value']['local'] or entry['value']['databases']
        }
        return {
            'entries': [
                entry
                for entry in entries
                if entry['key'] in present or entry['key'].rpartition(':')[0] in present
            ]
        }

    @app.put('/api/account/recovery')
    async def save_recovery(request: Request):
        account = authenticated(request, session_only=True)
        raw = await request.body()
        if len(raw) > 64 * 1024**2:
            fail('RECOVERY_TOO_LARGE', 'This recovery copy exceeds sixty-four megabytes.', 413)
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError('Not an object')
            snapshot = RecoverySnapshot.model_validate(data.get('value'))
        except (ValueError, ValidationError):
            fail('RECOVERY_INVALID', 'Invalid browser recovery snapshot.')
        key = data.get('key')
        if not isinstance(key, str) or not key.startswith('kanava-') or len(key) > 512:
            fail('RECOVERY_INVALID', 'Invalid recovery identity.')
        inner = await library(account['id'], account.get('library', 'library'))
        repo = inner.state.services.workspace.repo
        rid = 'recovery_' + digest(key)
        value = {'recovery_id': rid, 'key': key, 'value': snapshot.model_dump()}
        with repo.transaction() as db:
            existing = db.execute('SELECT data,version FROM entities WHERE id=?', (rid,)).fetchone()
            if existing is None or existing['data'] != json_bytes(value).decode():
                repo.put_entity(db, rid, 'account_recovery', value, existing['version'] if existing else 0)
        return {'saved': True}
