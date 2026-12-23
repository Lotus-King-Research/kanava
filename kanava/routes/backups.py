"""Native backup creation, download and restore."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from fastapi import Depends, Header, Request
from fastapi.responses import FileResponse

from ..backups import MAX_ARCHIVE, fsync_directory
from ..contracts import RestoreInput, SettingSave
from ..errors import fail
from ..project_backups import project_archive
from ..storage import identity


def register_backup_routes(app, services):
    @app.get('/api/backups')
    def backup_status():
        return services.backups.status()

    @app.put('/api/backups/preferences')
    def backup_preferences(body: SettingSave, x_operation_id: str | None = Header(None)):
        return services.backups.save_preferences(body.data, body.expected_version, x_operation_id)

    @app.post('/api/backups')
    def create_backup(x_operation_id: str = Header()):
        return services.backups.enqueue(x_operation_id)

    @app.post('/api/backups/{task_id}/retry')
    def retry_backup(task_id: str):
        return services.backups.retry(task_id)

    def backup_file(task_id: str):
        with services.backups.download(task_id) as path:
            yield path

    prepared_backup = Depends(backup_file)

    @app.get('/api/backups/{task_id}/download')
    def download_backup(path: Path = prepared_backup):
        return FileResponse(path, media_type='application/zip', filename=path.name)

    def completed_project_file(project_id: str):
        with project_archive(services.workspace.repo, project_id) as path:
            yield path

    prepared_project = Depends(completed_project_file)

    @app.get('/api/projects/{project_id}/work-backup')
    def download_project(project_id: str, path: Path = prepared_project):
        return FileResponse(path, media_type='application/zip', filename=f'{project_id}.kanava')

    @app.post('/api/backups/import')
    async def upload_backup(request: Request):
        upload_id = identity('upload_')
        path = services.backups.incoming / (upload_id + '.partial')
        complete = path.with_suffix('.kanava')
        try:
            count = 0
            with path.open('xb') as handle:
                async for chunk in request.stream():
                    count += len(chunk)
                    if count > MAX_ARCHIVE:
                        fail('BACKUP_TOO_LARGE', 'The archive exceeds the 64 GiB input limit.')
                    await asyncio.to_thread(handle.write, chunk)
                await asyncio.to_thread(handle.flush)
                await asyncio.to_thread(os.fsync, handle.fileno())
            os.rename(path, complete)
            fsync_directory(complete.parent)
            return {'upload_id': upload_id, 'bytes': count}
        finally:
            path.unlink(missing_ok=True)

    @app.post('/api/backups/restore')
    def restore_backup(body: RestoreInput, x_operation_id: str = Header()):
        return services.backups.enqueue(
            x_operation_id, upload_id=body.upload_id, destination=body.destination
        )
