"""Layered preferences and immutable named preset revisions for screen and print."""

from __future__ import annotations

from contextvars import ContextVar

from . import appearance
from .contracts import AppearancePreset, AppearancePresetSave, AppearanceSave, Project
from .errors import KanavaError, fail
from .storage import SHARED_PROJECT, identity, now

LAYERS = ["global", "project", "editor", "reader", "house", "publication"]
# The layers a library keeps for the person it belongs to, whichever project is open. "house" is their
# publication typography: set once, it is what every project's publications start from.
PERSONAL = ["global", "house"]
# A shared project is published with the typography of the person publishing it: hosting supplies their own
# layers here for the request, since the project's library holds its owner's.
PERSONAL_LAYERS = ContextVar[dict | None]("kanava_personal_appearance", default=None)


def order(project_id, view):
    """The layers a view resolves through, each over the one before it."""
    if view == "publication":
        return [
            "global",
            *(["project"] if project_id else []),
            "house",
            *(["publication"] if project_id else []),
        ]
    return ["global"] + (["project", view] if project_id else [])


class AppearanceSettings:
    def __init__(self, workspace):
        self.w, self.r = workspace, workspace.repo
        with self.r.transaction() as db:
            self.registry_ref = self.r.artifact(
                db,
                {
                    "schema_version": appearance.VERSION,
                    "parameters": [p.model_dump() for p in appearance.REGISTRY],
                },
            )

    def scope(self, db, project_id, layer):
        if layer in PERSONAL:
            return layer
        if layer not in LAYERS or project_id is None:
            fail("SCHEMA_INVALID", "Choose a project before setting project, view or publication appearance.")
        self.r.entity(db, project_id, Project, "project")
        return project_id if layer == "project" else f"{project_id}:{layer}"

    def layer(self, db, project_id, layer):
        scope = self.scope(db, project_id, layer)
        data, version = self.r.setting(db, scope, "appearance", {})
        document = appearance.migrate(data, check_layout=False)
        row = db.execute(
            (
                "SELECT artifact_ref FROM settings JOIN records ON record_id=records.id WHERE scope=? AND "
                "key='appearance'"
            ),
            (scope,),
        ).fetchone()
        return {
            "layer": layer,
            "scope": scope,
            "data": document,
            "version": version,
            "record_ref": row[0] if row else None,
        }

    def resolve(self, db, project_id=None, view="editor", *, layers=None, check_layout=True):
        if view not in {"editor", "reader", "publication"}:
            fail("SCHEMA_INVALID", "Unknown appearance view.")
        keys = order(project_id, view)
        if layers is None:
            layers = {key: self.layer(db, project_id, key) for key in keys}
            layers.update({key: layer for key, layer in (PERSONAL_LAYERS.get() or {}).items() if key in keys})
        values = dict(appearance.DEFAULTS)
        origins = {key: "default" for key in values}
        for key in keys:
            values.update(layers[key]["data"]["values"])
            origins.update({p: key for p in layers[key]["data"]["values"]})
        appearance.validate(values, partial=False, check_layout=check_layout)
        return {
            "schema_version": appearance.VERSION,
            "values": values,
            "origins": origins,
            "registry_ref": self.registry_ref,
            "layers": [layers[key] for key in keys],
        }

    def personal(self):
        """The layers this library keeps for its own person, as hosting hands them to a project shared with
        them."""
        with self.r.connection() as db:
            return {key: self.layer(db, None, key) for key in PERSONAL}

    def context(self, project_id=None, view="editor", *, personal=None):
        with self.r.connection() as db:
            layers = {key: self.layer(db, project_id, key) for key in LAYERS if project_id or key in PERSONAL}
            presets = [
                p
                for p in self.r.entities(db, "appearance_preset")
                if p["project_id"] is None or p["project_id"] == project_id
            ]
            library = db.execute("SELECT value FROM metadata WHERE key='library_id'").fetchone()
            if personal:
                layers.update({key: personal["layers"][key] for key in PERSONAL})
                presets = personal["presets"] + [
                    preset for preset in presets if preset["project_id"] == project_id
                ]
            return {
                "library_id": personal["library_id"] if personal else library[0],
                "project_id": project_id,
                "view": view,
                "layers": layers,
                "effective": self.resolve(db, project_id, view, layers=layers, check_layout=personal is None),
                "presets": presets,
            }

    def save_in(self, db, request):
        scope = self.scope(db, request.project_id, request.layer)
        data = appearance.migrate(request.data, check_layout=False)
        # Validate inherited combinations in every affected view/project. A
        # global change cannot silently make an existing print preset unusable.
        projects = (
            [p["project_id"] for p in self.r.entities(db, "project")]
            if request.layer in PERSONAL
            else [request.project_id]
        )
        if request.layer in PERSONAL:
            # What the person's own layers come to with no project over them: the screen, then a publication.
            own = {key: self.layer(db, None, key)["data"]["values"] for key in PERSONAL}
            own[request.layer] = data["values"]
            appearance.validate(own["global"], partial=False)
            appearance.validate({**own["global"], **own["house"]}, partial=False)
        for project_id in projects:
            for view in ["editor", "reader", "publication"]:
                layers = {key: self.layer(db, project_id, key) for key in order(project_id, view)}
                if request.layer not in layers:
                    continue
                layers[request.layer] = {**layers[request.layer], "data": data}
                try:
                    self.resolve(db, project_id, view, layers=layers)
                except KanavaError as error:
                    project, _ = self.r.entity(db, project_id, Project, "project")
                    fail(error.code, f"{project.title} · {view}: {error.message}")
        version = self.r.save_setting(db, scope, "appearance", data, request.expected_version)
        return {"data": data, "version": version}

    def save(self, request: AppearanceSave):
        with self.r.transaction() as db:
            return self.save_in(db, request)

    def save_preset(self, request: AppearancePresetSave, operation_id, preset_id=None):
        if SHARED_PROJECT.get() and request.project_id != SHARED_PROJECT.get():
            fail('TARGET_MISMATCH', 'The preset belongs to a different project.')
        payload = {"preset_id": preset_id, "request": request.model_dump()}
        with self.r.transaction() as db:
            previous = self.r.operation(db, operation_id, payload)
            if previous is not None:
                return previous
            if request.project_id:
                self.r.entity(db, request.project_id, Project, "project")
            name = request.name.strip()
            if not name:
                fail("SCHEMA_INVALID", "Give this appearance preset a name.")
            data = appearance.migrate(request.data)
            if preset_id:
                existing, version = self.r.entity(db, preset_id, AppearancePreset, "appearance_preset")
                if existing.project_id != request.project_id:
                    fail(
                        "TARGET_MISMATCH",
                        "A saved preset cannot move to a different project. Duplicate it instead.",
                    )
                created_at = existing.created_at
            else:
                preset_id = identity("appearance_")
                created_at = now()
            value = AppearancePreset(
                preset_id=preset_id,
                project_id=request.project_id,
                name=name,
                purpose=request.purpose,
                preferences=data,
                archived=request.archived,
                created_at=created_at,
                updated_at=now(),
            )
            version = self.r.put_entity(
                db, preset_id, "appearance_preset", value, request.expected_version, request.project_id
            )
            result = {**value.model_dump(), "entity_version": version}
            self.r.finish_operation(db, operation_id, payload, result)
            return result

    def apply_preset(self, preset_id, request):
        with self.r.transaction() as db:
            preset, version = self.r.entity(db, preset_id, AppearancePreset, "appearance_preset")
            if SHARED_PROJECT.get() and preset.project_id != SHARED_PROJECT.get():
                fail('NOT_FOUND', 'The requested preset does not exist in this project.', 404)
            if version != request.expected_preset_version:
                fail("REVISION_CONFLICT", "The selected preset changed. Reload it before applying.", 409)
            if preset.archived or preset.project_id not in {None, request.project_id}:
                fail("TARGET_MISMATCH", "Choose an active preset available to this project.")
            actual = AppearanceSave(
                project_id=request.project_id,
                layer=request.layer,
                expected_version=request.expected_version,
                data=preset.preferences,
            )
            result = self.save_in(db, actual)
            self.r.event(
                db,
                request.project_id or "global",
                "appearance.preset_applied",
                {
                    "preset_id": preset_id,
                    "preset_ref": self.r.reference(
                        db,
                        db.execute("SELECT record_id FROM entities WHERE id=?", (preset_id,)).fetchone()[0],
                    ),
                    "layer": request.layer,
                },
            )
            return result
