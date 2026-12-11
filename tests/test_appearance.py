import json

import pytest
from fastapi.testclient import TestClient

from kanava import appearance
from kanava.api import Services, create_app
from kanava.contracts import AppearancePresetApply, AppearancePresetSave, AppearanceSave, ProjectCreate
from kanava.errors import KanavaError


@pytest.fixture
def appearance_work(tmp_path):
    services = Services(tmp_path)
    first = services.projects.create(ProjectCreate(title="First work", text="བོད།"), "first")
    second = services.projects.create(ProjectCreate(title="Second work", text="ཆོས།"), "second")
    return services.appearance, first["project"]["project_id"], second["project"]["project_id"]


def save(a, project, layer, values, version=0):
    return a.save(
        AppearanceSave(
            project_id=project,
            layer=layer,
            data={"schema_version": 1, "values": values},
            expected_version=version,
        )
    )


def test_precedence_is_global_project_view_with_explicit_origins(appearance_work):
    a, first, second = appearance_work
    save(a, None, "global", {"bo-size": 28, "target-size": 20})
    save(a, first, "project", {"bo-size": 30})
    save(a, first, "reader", {"target-size": 22})
    save(a, first, "publication", {"bo-size": 18, "background": "#FFFFFF", "foreground": "#262421"})
    editor = a.context(first, "editor")["effective"]
    reader = a.context(first, "reader")["effective"]
    publication = a.context(first, "publication")["effective"]
    assert editor["values"]["bo-size"] == 30 and editor["origins"]["bo-size"] == "project"
    assert editor["values"]["target-size"] == 20 and editor["origins"]["target-size"] == "global"
    assert reader["values"]["target-size"] == 22 and reader["origins"]["target-size"] == "reader"
    assert publication["values"]["bo-size"] == 18 and publication["values"]["background"] == "#FFFFFF"
    assert publication["values"]["running-header"] == "none"
    assert a.context(second)["effective"]["values"]["bo-size"] == 28
    assert a.context(None)["effective"]["values"]["bo-size"] == 28
    for key in ["global", "project", "reader", "publication"]:
        assert a.context(first)["layers"][key]["record_ref"] is not None


def test_house_typography_follows_the_person_into_every_project(appearance_work):
    a, first, second = appearance_work
    save(a, None, "global", {"target-size": 20})
    save(a, first, "project", {"target-size": 21, "bo-size": 30})
    # The person's own publication typography: a project named with the save changes nothing, the layer is
    # theirs.
    saved = save(a, first, "house", {"target-size": 23, "rubric-scale": 0.8})
    assert saved["version"] == 1
    assert a.context(None)["layers"]["house"]["data"]["values"] == {"target-size": 23, "rubric-scale": 0.8}
    assert a.context(None)["layers"]["house"]["scope"] == "house"
    for project in [first, second]:
        effective = a.context(project, "publication")["effective"]
        assert [layer["layer"] for layer in effective["layers"]] == [
            "global",
            "project",
            "house",
            "publication",
        ]
        assert effective["values"]["target-size"] == 23 and effective["origins"]["target-size"] == "house"
    # Publications only: the screen keeps the project's own.
    assert a.context(first, "editor")["effective"]["values"]["target-size"] == 21
    assert a.context(first, "publication")["effective"]["values"]["bo-size"] == 30
    # This project only: an exception for one project wins there and nowhere else.
    save(a, first, "publication", {"target-size": 18})
    assert a.context(first, "publication")["effective"]["origins"]["target-size"] == "publication"
    assert a.context(second, "publication")["effective"]["values"]["target-size"] == 23
    # With no project open, a publication starts from the person's own.
    assert a.context(None, "publication")["effective"]["values"]["target-size"] == 23


def test_house_change_is_checked_against_every_projects_publication(appearance_work):
    a, first, second = appearance_work
    save(a, None, "house", {"paper-width": 200})
    save(a, second, "publication", {"margin-left": 60, "margin-right": 60})
    # Narrower paper would leave the second project's own margins no room for text: refused, and nothing
    # changes.
    with pytest.raises(KanavaError) as error:
        save(a, None, "house", {"paper-width": 148}, 1)
    assert "Second work · publication" in error.value.message
    assert a.context(None)["layers"]["house"]["version"] == 1
    assert a.context(first, "publication")["effective"]["values"]["paper-width"] == 200
    with pytest.raises(KanavaError):
        save(a, None, "house", {"paper-width": 200, "bo-size": 999}, 1)
    assert save(a, None, "house", {"paper-width": 210}, 1)["version"] == 2


def test_reset_sparse_override_follows_future_parent_changes(appearance_work):
    a, first, _ = appearance_work
    save(a, None, "global", {"bo-size": 28})
    save(a, first, "project", {"bo-size": 32})
    save(a, first, "project", {}, 1)
    save(a, None, "global", {"bo-size": 30}, 1)
    assert a.context(first)["effective"]["values"]["bo-size"] == 30
    assert a.context(first)["layers"]["project"]["data"]["values"] == {}


def test_invalid_cross_layer_page_geometry_is_atomic_and_has_no_effect(appearance_work):
    a, first, _ = appearance_work
    save(a, None, "global", {"paper-width": 200})
    save(a, first, "publication", {"margin-left": 60, "margin-right": 60})
    with pytest.raises(KanavaError):
        save(a, None, "global", {"paper-width": 148}, 1)
    assert a.context(first, "publication")["effective"]["values"]["paper-width"] == 200
    assert a.context(first)["layers"]["global"]["version"] == 1


def test_import_validates_combined_controls_not_each_against_default(appearance_work):
    a, first, _ = appearance_work
    result = save(a, first, "publication", {"paper-width": 200, "margin-left": 60, "margin-right": 60})
    assert result["version"] == 1
    with pytest.raises(KanavaError):
        save(a, first, "publication", {"paper-width": 100, "margin-left": 45, "margin-right": 45}, 1)
    assert a.context(first)["layers"]["publication"]["version"] == 1


def test_foreign_scope_unknown_fields_and_conflicting_versions_fail(appearance_work):
    a, first, _ = appearance_work
    with pytest.raises(KanavaError):
        save(a, None, "publication", {})
    with pytest.raises(KanavaError):
        save(a, "missing-project", "project", {})
    save(a, first, "editor", {"bo-size": 29})
    with pytest.raises(KanavaError) as exc:
        save(a, first, "editor", {"bo-size": 32})
    assert exc.value.code == "REVISION_CONFLICT"
    for data in [
        {"values": []},
        {"schema_version": True},
        {"schema_version": 2},
        {"junk": 1},
        {"values": {"bo-size": True}},
        {"values": {"bo-size": float("nan")}},
    ]:
        with pytest.raises(KanavaError):
            appearance.migrate(data)


def test_retired_pane_widths_are_kept_aside_not_lost():
    # Stage 3 left one inspector width: research-width and sidebar-width are retired values now.
    assert "research-width" not in appearance.INDEX and "sidebar-width" not in appearance.INDEX
    migrated = appearance.migrate(
        {"schema_version": 1, "values": {"inspector-width": 420, "research-width": 520, "sidebar-width": 240}}
    )
    assert migrated["values"] == {"inspector-width": 420}
    assert migrated["retired_values"] == {"research-width": 520, "sidebar-width": 240}


def test_retired_publication_passage_space_is_kept_aside_not_lost():
    # A publication spaces its passages by the Reader's own controls, so its print-only space is retired.
    assert "publication-unit-spacing" not in appearance.INDEX
    migrated = appearance.migrate(
        {"schema_version": 1, "values": {"segment-spacing": 10, "publication-unit-spacing": 12}}
    )
    assert migrated["values"] == {"segment-spacing": 10}
    assert migrated["retired_values"] == {"publication-unit-spacing": 12}
    # A publication captured earlier keeps the retired value in its style, and still renders.
    assert (
        appearance.current({"segment-spacing": 10, "publication-unit-spacing": 12})["segment-spacing"] == 10
    )


def test_text_controls_reach_further_but_never_overlap_lines():
    wider = {
        "bo-tracking": 0.2,
        "target-tracking": 0.25,
        "target-word-spacing": 0.8,
        "bo-size": 64,
        "heading-scale": 2,
        "bo-leading": 3.5,
        "pair-spacing": 0,
        "segment-spacing": 150,
        "paragraph-rhythm": 3,
        "verse-rhythm": 0,
        "heading-before": 200,
        "heading-after": 0,
        "margin-top": 0,
    }
    assert appearance.validate(wider) == wider
    # Lines closer than their letters reach would run into one another.
    for key, value in {
        "bo-leading": 1.6,
        "target-leading": 1.15,
        "pair-spacing": -1,
        "bo-tracking": -0.01,
    }.items():
        with pytest.raises(KanavaError):
            appearance.validate({key: value})


def test_migration_preserves_valid_and_retired_customizations():
    data = {
        "schema_version": 1,
        "values": {"bo-size": 30, "retired-control": 17},
        "retired_values": {"old-family": "Custom family"},
    }
    migrated = appearance.migrate(data)
    assert migrated["values"] == {"bo-size": 30}
    assert migrated["retired_values"] == {"old-family": "Custom family", "retired-control": 17}
    assert appearance.migrate(json.loads(json.dumps(migrated))) == migrated


def test_named_presets_create_rename_duplicate_and_apply_frozen_values(appearance_work):
    a, first, second = appearance_work
    request = AppearancePresetSave(
        name="Reading", data={"values": {"bo-size": 30, "target-family": "EB Garamond"}}
    )
    preset = a.save_preset(request, "create-preset")
    assert a.save_preset(request, "create-preset") == preset
    old = preset.copy()
    preset = a.save_preset(
        AppearancePresetSave(name="Quiet reading", data=preset["preferences"], expected_version=1),
        "rename-preset",
        preset["preset_id"],
    )
    duplicate = a.save_preset(
        AppearancePresetSave(
            name="Print copy", project_id=first, purpose="publication", data=preset["preferences"]
        ),
        "duplicate-preset",
    )
    assert duplicate["preset_id"] != preset["preset_id"] and duplicate["entity_version"] == 1
    assert duplicate["preset_id"] not in [p["preset_id"] for p in a.context(second)["presets"]]
    a.apply_preset(
        preset["preset_id"],
        AppearancePresetApply(
            project_id=first, layer="reader", expected_version=0, expected_preset_version=2
        ),
    )
    assert a.context(first, "reader")["effective"]["values"]["bo-size"] == 30
    a.save_preset(
        AppearancePresetSave(name="Quiet reading", data={"values": {"bo-size": 34}}, expected_version=2),
        "change-preset",
        preset["preset_id"],
    )
    assert a.context(first, "reader")["effective"]["values"]["bo-size"] == 30
    with a.r.connection() as db:
        revisions = [
            json.loads(row[0])
            for row in db.execute(
                "SELECT content FROM records JOIN artifacts ON artifact_ref=hash WHERE "
                "records.kind='appearance_preset'"
            )
        ]
    assert any(p["name"] == old["name"] for p in revisions)


def test_stale_preset_and_wrong_project_never_advance_preferences(appearance_work):
    a, first, second = appearance_work
    p = a.save_preset(
        AppearancePresetSave(
            name="Private project preset", project_id=first, data={"values": {"bo-size": 28}}
        ),
        "private-preset",
    )
    with pytest.raises(KanavaError):
        a.apply_preset(
            p["preset_id"],
            AppearancePresetApply(
                project_id=first, layer="reader", expected_version=0, expected_preset_version=2
            ),
        )
    with pytest.raises(KanavaError):
        a.apply_preset(
            p["preset_id"],
            AppearancePresetApply(
                project_id=second, layer="reader", expected_version=0, expected_preset_version=1
            ),
        )
    assert a.context(first)["layers"]["reader"]["version"] == 0
    with pytest.raises(KanavaError):
        a.save_preset(
            AppearancePresetSave(name="Moved", project_id=second, data=p["preferences"], expected_version=1),
            "move",
            p["preset_id"],
        )


def test_restart_and_backup_include_layered_values_and_presets(appearance_work, tmp_path):
    a, first, _ = appearance_work
    save(a, first, "publication", {"target-size": 17})
    p = a.save_preset(
        AppearancePresetSave(
            name="Publication style",
            project_id=first,
            purpose="publication",
            data={"values": {"target-size": 17}},
        ),
        "publication-preset",
    )
    restarted = Services(tmp_path)
    assert restarted.appearance.context(first, "publication")["effective"]["values"]["target-size"] == 17
    from kanava.backups import audit_database

    result = audit_database(restarted.workspace.repo.path)
    assert result["counts"]["settings"] >= 1 and p["preset_id"] in [
        p["preset_id"] for p in restarted.appearance.context(first)["presets"]
    ]


def test_context_routes_and_legacy_global_route_use_same_validation(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    with TestClient(app, base_url="http://127.0.0.1:8743") as client:
        headers = {"X-Kanava-Client": "test", "X-Operation-Id": "test-operation"}
        response = client.put(
            "/api/settings/global/appearance",
            headers=headers,
            json={"expected_version": 0, "data": {"values": {"bo-size": 28}}},
        )
        assert response.status_code == 200
        assert client.get("/api/appearance/context").json()["effective"]["values"]["bo-size"] == 28
        assert (
            client.put(
                "/api/settings/imaginary/appearance",
                headers=headers,
                json={"expected_version": 0, "data": {"values": {}}},
            ).status_code
            == 404
        )
        preset = client.post(
            "/api/appearance/presets",
            headers=headers,
            json={"name": "UI preset", "data": {"values": {"bo-size": 30}}},
        ).json()
        applied = client.post(
            "/api/appearance/presets/" + preset["preset_id"] + "/apply",
            headers=headers,
            json={"layer": "global", "expected_version": 1, "expected_preset_version": 1},
        )
        assert (
            applied.status_code == 200
            and client.get("/api/appearance/context").json()["effective"]["values"]["bo-size"] == 30
        )


def test_portable_preset_export_import_keeps_name_purpose_and_retired_values(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    with TestClient(app, base_url="http://127.0.0.1:8743") as client:
        headers = {"X-Kanava-Client": "test", "X-Operation-Id": "preset-file"}
        preset = client.post(
            "/api/appearance/presets",
            headers=headers,
            json={
                "name": "A portable reading style",
                "purpose": "publication",
                "data": {"values": {"bo-size": 26}, "retired_values": {"previous-rule": 12}},
            },
        ).json()
        document = client.get("/api/appearance/presets/" + preset["preset_id"] + "/export").json()
        assert document["kind"] == "kanava-appearance-preset" and document["preferences"][
            "retired_values"
        ] == {"previous-rule": 12}
        imported = client.post(
            "/api/appearance/presets/import",
            headers={**headers, "X-Operation-Id": "preset-import"},
            json={"document": document},
        ).json()
        assert (
            imported["preset_id"] != preset["preset_id"]
            and imported["name"] == preset["name"]
            and imported["purpose"] == "publication"
        )
        assert imported["preferences"] == preset["preferences"]
        bad = client.post(
            "/api/appearance/presets/import",
            headers={**headers, "X-Operation-Id": "bad-import"},
            json={"document": {**document, "schema_version": 99}},
        )
        assert bad.status_code == 422
