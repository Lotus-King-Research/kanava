"""Native appearance and preset routes."""

from __future__ import annotations

from fastapi import Header

from .. import appearance
from ..contracts import (
    AppearancePresetApply,
    AppearancePresetFile,
    AppearancePresetImport,
    AppearancePresetSave,
    AppearanceSave,
)


def register_appearance_routes(app, services):
    r = services.workspace.repo

    @app.get("/api/appearance/registry")
    def registry():
        return {
            "schema_version": appearance.VERSION,
            "parameters": [p.model_dump() for p in appearance.REGISTRY],
        }

    @app.get('/api/appearance/context')
    def appearance_context(project_id: str | None = None, view: str = 'editor'):
        return services.appearance.context(project_id, view)

    @app.put('/api/appearance/preferences')
    def appearance_save(body: AppearanceSave):
        return services.appearance.save(body)

    @app.post('/api/appearance/presets')
    def appearance_create_preset(body: AppearancePresetSave, x_operation_id: str = Header()):
        return services.appearance.save_preset(body, x_operation_id)

    @app.get('/api/appearance/presets/{preset_id}/export')
    def appearance_export_preset(preset_id: str):
        with r.connection() as db:
            value, _ = r.entity(db, preset_id, kind='appearance_preset')
            return AppearancePresetFile(
                name=value['name'], purpose=value['purpose'], preferences=value['preferences']
            ).model_dump()

    @app.post('/api/appearance/presets/import')
    def appearance_import_preset(body: AppearancePresetImport, x_operation_id: str = Header()):
        document = body.document
        request = AppearancePresetSave(
            name=document.name,
            purpose=document.purpose,
            data=document.preferences,
            project_id=body.project_id,
        )
        return services.appearance.save_preset(request, x_operation_id)

    @app.put('/api/appearance/presets/{preset_id}')
    def appearance_update_preset(preset_id: str, body: AppearancePresetSave, x_operation_id: str = Header()):
        return services.appearance.save_preset(body, x_operation_id, preset_id)

    @app.post('/api/appearance/presets/{preset_id}/apply')
    def appearance_apply_preset(preset_id: str, body: AppearancePresetApply):
        return services.appearance.apply_preset(preset_id, body)
