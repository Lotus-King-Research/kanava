"""Native settings, model catalogue and AI review configuration."""

from __future__ import annotations

from .. import model_catalog
from ..antigravity_review import uses_antigravity
from ..claude import connected
from ..contracts import (
    AppearanceSave,
    DictionaryPreferences,
    ExecutionProfile,
    GeminiKeyInput,
    PhoneticException,
    Project,
    SettingSave,
    SourceEdition,
)
from ..dictionary_access import save
from ..errors import fail
from ..gemini_review import GeminiReview


def register_settings_routes(app, services):
    w, r = services.workspace, services.workspace.repo

    def model_settings(data):
        return {**data, "claude_connected": connected(r)}

    @app.get("/api/settings/models")
    def models():
        with r.connection() as db:
            catalog, version = model_catalog.load(r, db)
        return model_settings(catalog.view(version))

    @app.put("/api/settings/models")
    def save_models(body: model_catalog.SaveModels):
        return model_settings(model_catalog.save(r, body))

    @app.post("/api/settings/models/refresh")
    def refresh_models(body: model_catalog.RefreshModels):
        return model_settings(model_catalog.refresh(w, body.expected_version))

    @app.get("/api/settings/ai-review")
    def ai_review_settings():
        with r.connection() as db:
            reviewer = model_catalog.resolve(r, db, "review")
        if reviewer.transport == "cli":
            return {"model": reviewer.model, "configured": True, "transport": "cli"}
        if reviewer.transport == "claude":
            return {"model": reviewer.model, "configured": connected(r), "transport": "claude"}
        if uses_antigravity(r):
            with r.connection() as db:
                usage, _ = r.setting(db, "global", "antigravity_usage", {})
            return {
                "model": reviewer.model,
                "configured": True,
                "transport": "antigravity",
                **({"usage": usage} if usage else {}),
            }
        return GeminiReview(w).settings()

    @app.put("/api/settings/ai-review")
    def save_ai_review_settings(body: GeminiKeyInput):
        if uses_antigravity(r):
            fail("EXECUTION_FORBIDDEN", "AI review uses the managed Antigravity Google sign-in.")
        return GeminiReview(w).save_key(body.api_key.get_secret_value())

    @app.get("/api/settings/{scope}/{key}")
    def setting(scope: str, key: str):
        with r.connection() as db:
            data, version = r.setting(db, scope, key, {})
            if scope == "global" and key == "execution":
                data = model_catalog.resolve(r, db, "translation").model_dump()
            return {"data": data, "version": version}

    @app.put("/api/settings/{scope}/{key}")
    def save_setting(scope: str, key: str, body: SettingSave):
        data = body.data
        if key == 'reference_dictionaries':
            return save(services, scope, body)
        if key not in {
            "appearance",
            "execution",
            "shared_policies",
            "phonetic_exceptions",
            "view",
            "dictionary_preferences",
        }:
            fail(
                "SCHEMA_INVALID",
                "This internal setting is only writable through its validated domain operation.",
            )
        if key == "execution":
            if scope != "global":
                fail("SCHEMA_INVALID", "Execution settings use the global scope.")
            try:
                supplied = ExecutionProfile.model_validate(data)
            except ValueError:
                fail("SCHEMA_INVALID", "Invalid execution settings.", 422)
            with r.connection() as db:
                active = model_catalog.resolve(r, db, "translation")
                previous, _ = r.setting(db, "global", "execution", {})
            if any(
                field in data and getattr(supplied, field) != getattr(active, field)
                for field in ("model", "reasoning", "transport")
            ):
                fail("SCHEMA_INVALID", "Choose models and reasoning in Settings → Models.", 422)
            data = supplied.model_dump(exclude={"model", "reasoning"})
            if active.transport == "claude":
                data.update(transport="cli", executable=previous.get("executable", "codex"))
            if getattr(r, "hosted_root", None) and data["executable"] != "codex":
                fail("EXECUTION_FORBIDDEN", "Hosted execution uses the installed Codex CLI.", 403)
        elif key == "dictionary_preferences":
            if scope != 'global':
                fail('SCHEMA_INVALID', 'Dictionary preferences use the global scope.')
            data = DictionaryPreferences.model_validate(data).model_dump()
            with r.connection() as db:
                catalog = services.dictionaries.catalog(db)
                if data['selected_sources'] is not None and (
                    len(data['selected_sources']) != len(set(data['selected_sources']))
                    or set(data['selected_sources']) - {entry.label for entry in catalog.entries}
                ):
                    fail('SCHEMA_INVALID', 'Choose distinct sources from the current dictionary catalog.')
        elif key == "phonetic_exceptions":
            if not isinstance(data, list):
                fail("SCHEMA_INVALID", "Phonetic exceptions must be a list.")
            data = [PhoneticException.model_validate(item).model_dump() for item in data]
            with r.connection() as db:
                r.entity(db, scope, SourceEdition, "source_edition")
        if key == "appearance":
            if not isinstance(data, dict):
                fail("SCHEMA_INVALID", "Appearance preferences must be an object.")
            return services.appearance.save(
                AppearanceSave(
                    project_id=None if scope == "global" else scope,
                    layer="global" if scope == "global" else "project",
                    expected_version=body.expected_version,
                    data=data,
                )
            )
        with r.transaction() as db:
            project_policies = key == "shared_policies" and scope != "global"
            if key == "shared_policies":
                if not isinstance(data, list) or any(not isinstance(item, str) for item in data):
                    fail("SCHEMA_INVALID", "Shared collection selection must be a list of collection IDs.")
                if project_policies:
                    r.entity(db, scope, Project, "project")
                for item in data:
                    policy, _ = r.entity(db, item, kind="policy")
                    if policy["scope"] != "global":
                        fail("POLICY_CONFLICT", "Only global collections can be shared across projects.")
            before = services.policies.review_context(db, "project", scope) if project_policies else {}
            version = r.save_setting(db, scope, key, data, body.expected_version)
            if key == "execution":
                data = model_catalog.resolve(r, db, "translation").model_dump()
            if project_policies:
                services.pipeline.policy_changed(db, before)
            return {"data": data, "version": version}
