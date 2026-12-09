"""Native dictionary lookup, catalogues and resource tasks."""

from __future__ import annotations

import asyncio
from pathlib import Path
from urllib.parse import unquote

from fastapi import Header, Request

from ..contracts import (
    DictionaryCatalogSelection,
    DictionaryInstall,
    DictionarySelectVersion,
    DictionaryTaskControl,
)
from ..dictionaries import MAX_DOWNLOAD
from ..dictionary_access import overview
from ..errors import fail


def register_dictionary_routes(app, services):
    r = services.workspace.repo

    @app.get('/api/dictionaries')
    def dictionary_overview():
        return {
            **services.dictionaries.overview(),
            'tasks': services.resource_worker.list(),
            'worker_error': services.resource_worker.error,
        }

    @app.get('/api/dictionaries/access')
    def dictionary_access(project_id: str | None = None):
        return overview(services, project_id)

    @app.get('/api/dictionaries/lookup')
    def dictionary_lookup(
        q: str,
        mode: str = 'exact',
        sources: str | None = None,
        catalog_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
        project_id: str | None = None,
    ):
        return services.dictionaries.search(
            q,
            mode=mode,
            sources=sources.split(',') if sources else [] if sources == '' else None,
            catalog_id=catalog_id,
            limit=limit,
            offset=offset,
            project_id=project_id,
        )

    @app.post('/api/dictionaries/install')
    def dictionary_install(body: DictionaryInstall, x_operation_id: str = Header()):
        return services.resource_worker.enqueue('install', body.catalog_id, body.labels, x_operation_id)

    @app.post('/api/dictionaries/catalogs/{catalog_id}/select')
    def dictionary_catalog_select(catalog_id: str, body: DictionaryCatalogSelection):
        with r.transaction() as db:
            services.dictionaries.catalog(db, catalog_id)
            r.save_setting(
                db, 'global', 'dictionary_catalog', {'catalog_id': catalog_id}, body.expected_version
            )
        return {'catalog_id': catalog_id}

    @app.post('/api/dictionaries/refresh')
    def dictionary_catalog_refresh(x_operation_id: str = Header()):
        with r.connection() as db:
            catalog = services.dictionaries.catalog(db)
        return services.resource_worker.enqueue('refresh_catalog', catalog.catalog_id, [], x_operation_id)

    @app.post('/api/dictionaries/tasks/{task_id}/control')
    def dictionary_control(task_id: str, body: DictionaryTaskControl):
        return services.resource_worker.control(task_id, body.action)

    @app.post('/api/dictionaries/{label}/select')
    def dictionary_version_select(label: str, body: DictionarySelectVersion):
        with r.transaction() as db:
            services.dictionaries.select(db, body.catalog_id, label, body.resource_id, body.expected_version)
        return {'resource_id': body.resource_id}

    @app.post('/api/dictionaries/{label}/import')
    async def dictionary_import(
        label: str,
        request: Request,
        catalog_id: str,
        x_operation_id: str = Header(),
        x_kanava_filename: str = Header(default='import.csv'),
    ):
        path = services.dictionaries.files.temporary('.upload')
        try:
            count = 0
            with path.open('wb') as handle:
                async for chunk in request.stream():
                    count += len(chunk)
                    if count > MAX_DOWNLOAD:
                        fail(
                            'RESOURCE_TOO_LARGE',
                            'Dictionary import exceeds the 128 MiB compressed-file limit.',
                        )
                    await asyncio.to_thread(handle.write, chunk)
            raw_sha, _ = await asyncio.to_thread(services.dictionaries.files.put, path)
            return services.resource_worker.enqueue(
                'import',
                catalog_id,
                [label],
                x_operation_id,
                raw_import_sha=raw_sha,
                filename=Path(unquote(x_kanava_filename)).name,
            )
        finally:
            path.unlink(missing_ok=True)
