import json

import pytest
from fastapi.testclient import TestClient

from kanava.api import Services, create_app
from kanava.backups import audit_database
from kanava.contracts import GlossaryEntry, PolicyImportInput, PolicyImportMapping, PolicyInput, ProjectCreate
from kanava.errors import KanavaError


@pytest.fixture
def library(tmp_path):
    s = Services(tmp_path)
    project = s.projects.create(ProjectCreate(title="Import destination", text="བོད་ ཡིག།"), "project")
    return s, project


def source(s, text="Tibetan,English\r\nབོད་,Tibetan\r\n", format="csv", op="input"):
    return s.policy_imports.inspect(
        PolicyImportInput(text=text, format=format, filename="glossary." + format), op
    )


def preview(s, project, document, **kwargs):
    return s.policy_imports.preview(
        PolicyImportMapping(
            source_id=document["source_id"],
            name="Imported terms",
            scope="project",
            scope_id=project["project"]["project_id"],
            mapping={"headword": "Tibetan", "preferred": "English"},
            **kwargs,
        ),
        "preview",
    )


def test_csv_mapping_retains_exact_input_multiline_references_and_unicode(library, person_actor):
    s, project = library
    text = (
        '\ufeffTibetan,English,Quote,Alias,Required,Ignored\r\nབོད་,Tibetan,"First line\r\nSecond é 😀",bod; '
        'tibet,no,untouched\r\n'
    )
    document = source(s, text)
    result = s.policy_imports.preview(
        PolicyImportMapping(
            source_id=document["source_id"],
            name="Terms",
            scope="project",
            scope_id=project["project"]["project_id"],
            mapping={
                "headword": "Tibetan",
                "preferred": "English",
                "reference_passage": "Quote",
                "aliases": "Alias",
                "mandatory": "Required",
            },
        ),
        "preview",
    )
    assert result["unmapped_columns"] == ["Ignored"]
    assert result["errors_count"] == 0 and result["import_count"] == 1
    rows = s.policy_imports.rows(result["preview_id"])["items"]
    assert rows[0]["entry"]["references"][0]["passage"] == "First line\r\nSecond é 😀"
    assert rows[0]["entry"]["aliases"] == ["bod", "tibet"] and rows[0]["entry"]["mandatory"] is False
    accepted = s.policy_imports.accept(result["preview_id"], False, "accept")
    assert accepted["policy"]["entries"][0] == rows[0]["entry"]
    with s.workspace.repo.connection() as db:
        assert s.workspace.repo.content(db, document["original_text_ref"]) == text.encode("utf-8")
        acceptance = s.workspace.repo.load(db, result["preview_id"] + "_accepted")
        assert acceptance["actor"] == "local-user"
        assert s.workspace.repo.load(db, acceptance["policy_record_id"]) == accepted["policy"]


def test_native_json_round_trip_keeps_ids_guidelines_references_and_retirement(library):
    s, project = library
    entry = GlossaryEntry(
        entry_id="retained-id",
        headword="བོད་",
        preferred="Tibetan",
        aliases=["bod"],
        active=False,
        references=[{"title": "Note", "passage": "Exact quote."}],
    ).model_dump()
    data = {"name": "Native collection", "entries": [entry], "guidelines": {"style": "User-supplied voice."}}
    document = source(s, json.dumps(data), "json")
    result = s.policy_imports.preview(
        PolicyImportMapping(
            source_id=document["source_id"],
            name=document["name"],
            scope="project",
            scope_id=project["project"]["project_id"],
            include_guidelines=True,
            mapping={key: key for key in document["columns"]},
        ),
        "preview",
    )
    accepted = s.policy_imports.accept(result["preview_id"], False, "accept")["policy"]
    assert accepted["entries"] == [entry] and accepted["guidelines"]["style"] == "User-supplied voice."
    restarted = Services(s.workspace.repo.path.parent)
    assert restarted.policy_imports.accept(result["preview_id"], False, "retry") == {
        "policy": accepted,
        "entity_version": 1,
    }
    assert audit_database(s.workspace.repo.path)["counts"]["records"] > 0


def test_duplicate_ids_require_explicit_mapping_or_skipping_and_conflicts_stay_visible(library):
    s, project = library
    document = source(
        s,
        json.dumps(
            [
                {"entry_id": "same", "headword": "བོད་", "preferred": "Tibetan"},
                {"entry_id": "same", "headword": "བོད་", "preferred": "Tibet"},
            ]
        ),
        "json",
    )
    config = PolicyImportMapping(
        source_id=document["source_id"],
        name="Duplicate IDs",
        scope="project",
        scope_id=project["project"]["project_id"],
        mapping={key: key for key in document["columns"]},
    )
    invalid = s.policy_imports.preview(config, "invalid")
    assert invalid["errors_count"] == 1
    with pytest.raises(KanavaError):
        s.policy_imports.accept(invalid["preview_id"], True, "invalid-accept")
    config.mapping.pop("entry_id")
    valid = s.policy_imports.preview(config, "fixed")
    assert valid["errors_count"] == 0 and valid["conflicts_count"] >= 1
    with pytest.raises(KanavaError) as exc:
        s.policy_imports.accept(valid["preview_id"], False, "unacknowledged")
    assert exc.value.code == "POLICY_IMPORT_ACKNOWLEDGEMENT"
    accepted = s.policy_imports.accept(valid["preview_id"], True, "acknowledged")
    assert len({entry["entry_id"] for entry in accepted["policy"]["entries"]}) == 2
    eid = project["editions"][0]["translation_edition_id"]
    assert s.policies.context(eid)["effective"]["conflicts"]


def test_append_skips_identical_rows_without_replacing_guidelines(library):
    s, project = library
    first = preview(s, project, source(s))
    original = s.policy_imports.accept(first["preview_id"], False, "first")["policy"]
    original = s.policies.save(
        original["policy_id"],
        PolicyInput(
            name=original["name"],
            scope=original["scope"],
            scope_id=original["scope_id"],
            expected_revision=1,
            entries=original["entries"],
            guidelines={"style": "Existing voice."},
        ),
        "style",
    )["policy"]
    data = {
        "entries": [
            original["entries"][0],
            GlossaryEntry(entry_id="new-id", headword="ཆོས་", preferred="Dharma").model_dump(),
        ],
        "guidelines": {"style": "Imported voice."},
    }
    document = source(s, json.dumps(data), "json", "second-source")
    config = PolicyImportMapping(
        source_id=document["source_id"],
        policy_id=original["policy_id"],
        name="Ignored name",
        scope=original["scope"],
        scope_id=original["scope_id"],
        mapping={key: key for key in document["columns"]},
        duplicates="skip_identical",
    )
    result = s.policy_imports.preview(config, "second-preview")
    assert (result["import_count"], result["skipped_count"], result["errors_count"]) == (1, 1, 0)
    accepted = s.policy_imports.accept(result["preview_id"], True, "second-accept")["policy"]
    assert (
        accepted["entries"] == data["entries"]
        and accepted["guidelines"]["style"] == "Existing voice."
        and accepted["revision"] == 3
    )
    assert s.policies.revision(original["policy_id"], 2)["policy"] == original


@pytest.mark.parametrize("change", ["policy", "selection"])
def test_changed_policy_context_rejects_reviewed_import(library, change):
    s, project = library
    result = preview(s, project, source(s))
    if change == "policy":
        s.policies.save("another", PolicyInput(name="Another collection", scope="global"), "other")
    else:
        s.policies.select_shared(project["project"]["project_id"], [], 0, "selection")
    with pytest.raises(KanavaError) as exc:
        s.policy_imports.accept(result["preview_id"], False, "accept")
    assert exc.value.code == "REVISION_CONFLICT"
    assert not any(p["policy_id"] == result["policy_id"] for p in s.policies.list())


def test_acceptance_and_provenance_roll_back_together_and_retries_do_not_duplicate(library, monkeypatch):
    s, project = library
    result = preview(s, project, source(s))
    record = s.workspace.repo.record

    def interrupted(db, record_id, kind, value):
        if kind == "policy_import_acceptance":
            raise OSError("fixture interruption")
        return record(db, record_id, kind, value)

    monkeypatch.setattr(s.workspace.repo, "record", interrupted)
    with pytest.raises(OSError):
        s.policy_imports.accept(result["preview_id"], False, "accept")
    assert s.policies.list() == []
    monkeypatch.setattr(s.workspace.repo, "record", record)
    accepted = s.policy_imports.accept(result["preview_id"], False, "accept")
    assert s.policy_imports.accept(result["preview_id"], False, "accept") == accepted
    assert s.policy_imports.accept(result["preview_id"], True, "new-operation") == accepted
    assert len(s.policies.history(result["policy_id"])["items"]) == 1


def test_conflicts_respect_selected_collections_and_edition_precedence(library):
    s, project = library
    pid = project["project"]["project_id"]
    eid = project["editions"][0]["translation_edition_id"]
    s.policies.save(
        "shared",
        PolicyInput(
            name="Shared",
            scope="global",
            entries=[GlossaryEntry(entry_id="shared-term", headword="བོད་", preferred="Tibet")],
        ),
        "shared",
    )
    doc = source(s)
    config = PolicyImportMapping(
        source_id=doc["source_id"],
        name="Other shared",
        scope="global",
        mapping={"headword": "Tibetan", "preferred": "English"},
    )
    conflict = s.policy_imports.preview(config, "conflict")
    assert conflict["conflicts_count"] == 1
    s.policies.select_shared(pid, [], 0, "none")
    assert s.policy_imports.preview(config, "unselected")["conflicts_count"] == 0
    s.policies.select_shared(pid, None, 1, "all")
    config.scope = "edition"
    config.scope_id = eid
    assert s.policy_imports.preview(config, "override")["conflicts_count"] == 0


@pytest.mark.parametrize(
    "text,format", [("A,A\n1,2", "csv"), ("A,B\n1", "csv"), ("[1]", "json"), ('A\n"unclosed', "csv")]
)
def test_malformed_sources_are_rejected_without_a_collection(library, text, format):
    s, _ = library
    with pytest.raises(KanavaError):
        source(s, text, format)
    assert s.policies.list() == []


def test_all_rows_are_validated_and_preview_pages_do_not_drop_late_errors(library):
    s, project = library
    doc = source(
        s, "Tibetan\tEnglish\n" + "\n".join(f"བོད་ {i}\tTibetan {i}" for i in range(125)) + "\nཆོས་\t", "tsv"
    )
    result = preview(s, project, doc)
    assert result["row_count"] == 126 and result["import_count"] == 125 and result["errors"][0]["row"] == 126
    first = s.policy_imports.rows(result["preview_id"], limit=100)
    assert len(first["items"]) == 100 and first["next_after"] == 100
    last = s.policy_imports.rows(result["preview_id"], after=100)
    assert len(last["items"]) == 26 and last["items"][-1]["state"] == "invalid" and last["next_after"] is None


def test_http_import_routes_preserve_preview_and_acceptance(tmp_path):
    app = create_app(
        tmp_path, enable_workers=False, allowed_hosts=["testserver"], allowed_origins=["http://testserver"]
    )
    headers = {"X-Kanava-Client": "fixture", "X-Operation-Id": "source"}
    with TestClient(app) as client:
        doc = client.post(
            "/api/policy-imports/sources",
            headers=headers,
            json={"text": "headword,preferred\nབོད་,Tibetan", "format": "csv"},
        ).json()
        preview = client.post(
            "/api/policy-imports/previews",
            headers={**headers, "X-Operation-Id": "preview"},
            json={
                "source_id": doc["source_id"],
                "name": "Imported",
                "scope": "global",
                "mapping": {"headword": "headword", "preferred": "preferred"},
            },
        ).json()
        assert (
            client.get(f"/api/policy-imports/previews/{preview['preview_id']}/rows").json()["items"][0][
                "entry"
            ]["headword"]
            == "བོད་"
        )
        report = client.get(f"/api/policy-imports/previews/{preview['preview_id']}/report")
        assert (
            "attachment" in report.headers["content-disposition"]
            and report.json()["configuration"]["source_id"] == doc["source_id"]
        )
        accepted = client.post(
            f"/api/policy-imports/previews/{preview['preview_id']}/accept",
            headers={**headers, "X-Operation-Id": "accept"},
            json={},
        )
        assert (
            accepted.status_code == 200 and accepted.json()["policy"]["entries"][0]["preferred"] == "Tibetan"
        )


@pytest.mark.parametrize('actor', ['agent', 'local-user'])
def test_import_acceptance_and_policy_restore_keep_request_actor(library, actor):
    from kanava.storage import AUDIT_ACTOR

    services, project = library
    token = AUDIT_ACTOR.set(actor)
    try:
        document = source(services)
        candidate = preview(services, project, document)
        accepted = services.policy_imports.accept(candidate['preview_id'], False, 'actor-accept')
        policy_id = accepted['policy']['policy_id']
        services.policies.restore(policy_id, 1, 1, 'actor-restore')
    finally:
        AUDIT_ACTOR.reset(token)
    with services.workspace.repo.connection() as db:
        repo = services.workspace.repo
        acceptance = repo.load(db, candidate['preview_id'] + '_accepted')
        assert acceptance['actor'] == actor
        row = db.execute(
            "SELECT artifact_ref FROM events WHERE entity_id=? AND kind='policy.restored'", (policy_id,)
        ).fetchone()
        assert repo.document(db, row[0])['actor'] == actor
