import json

import pytest
from conftest import response_for, retain_execution
from fastapi.testclient import TestClient

from kanava.api import create_app
from kanava.backups import Backups, audit_database
from kanava.contracts import GlossaryEntry, Guidelines, PolicyInput, ProjectCreate, ReadyInput
from kanava.editing import Editor
from kanava.errors import KanavaError
from kanava.policies import Policies
from kanava.storage import Repository


def save(policies, scope="global", scope_id=None, revision=0, name="Collection", style="", entries=()):
    return policies.save(
        "policy-test",
        PolicyInput(
            name=name,
            scope=scope,
            scope_id=scope_id,
            expected_revision=revision,
            guidelines=Guidelines(style=style),
            entries=list(entries),
        ),
        f"save-{revision}",
    )["policy"]


def test_restoration_retains_history_and_does_not_rewrite_translation(work, segmented, person_actor):
    w, _, policies, translations = work
    eid = segmented["editions"][0]["translation_edition_id"]
    first = save(policies, style="Original style.")
    request = translations.prepare([eid], 1, "translation")
    response = response_for(request)
    translations.commit(request.request_id, retain_execution(w, request, response), response)
    editor = Editor(w, policies, translations)
    editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), "ready")
    before = editor.state(eid, 1)["head"]
    # A term of the passage's own Tibetan puts its Ready mark out of date; reworded guidelines would not.
    second = save(
        policies,
        revision=1,
        style="Revised style.",
        entries=[GlossaryEntry(entry_id="term", headword="བོད་", preferred="Tibet")],
    )
    assert editor.state(eid, 1)["needs_policy_review"]
    restored = policies.restore("policy-test", 1, 2, "restore")
    assert restored["policy"]["guidelines"] == first["guidelines"]
    assert restored["policy"]["revision"] == 3
    assert policies.restore("policy-test", 1, 2, "restore") == restored
    assert policies.revision("policy-test", 1)["policy"] == first
    assert policies.revision("policy-test", 2)["policy"] == second
    assert editor.state(eid, 1)["head"] == before
    assert editor.state(eid, 1)["ready"]  # Applicable instructions match the retained human decision again.
    with w.repo.connection() as db:
        event = db.execute(
            "SELECT a.content FROM events e JOIN artifacts a ON a.hash=e.artifact_ref WHERE "
            "e.kind='policy.restored'"
        ).fetchone()
        provenance = json.loads(event[0])
        assert provenance["actor"] == "local-user"
        assert w.repo.load(db, provenance["restored_record_id"]) == first
    w.repo = Repository(w.repo.path.parent)
    assert Policies(w).revision("policy-test", 3)["policy"] == restored["policy"]
    Backups(w)
    assert audit_database(w.repo.path)["counts"]["records"] > 0


def test_restore_rejects_concurrent_changes_missing_revision_and_operation_reuse(work):
    _, _, policies, _ = work
    save(policies)
    save(policies, revision=1, name="Changed")
    with pytest.raises(KanavaError) as exc:
        policies.restore("policy-test", 1, 1, "stale")
    assert exc.value.code == "REVISION_CONFLICT"
    with pytest.raises(KanavaError) as exc:
        policies.restore("policy-test", 99, 2, "missing")
    assert exc.value.code == "NOT_FOUND"
    restored = policies.restore("policy-test", 1, 2, "restore")
    with pytest.raises(KanavaError) as exc:
        policies.restore("policy-test", 2, 3, "restore")
    assert exc.value.code == "IDEMPOTENCY_CONFLICT"
    assert policies.list()[0]["revision"] == restored["policy"]["revision"]


def test_history_pages_are_stable_when_new_revisions_arrive(work):
    _, _, policies, _ = work
    for revision in range(6):
        save(policies, revision=revision, name=f"Name {revision + 1}")
    page = policies.history("policy-test", limit=2)
    assert [p["revision"] for p in page["items"]] == [6, 5]
    assert page["next_before"] == 5
    save(policies, revision=6)
    second = policies.history("policy-test", before=page["next_before"], limit=2)
    assert [p["revision"] for p in second["items"]] == [4, 3]
    assert policies.history("policy-test", before=3, limit=2)["next_before"] is None
    with pytest.raises(KanavaError):
        policies.history("policy-test", limit=0)


def test_restore_is_one_transaction_with_its_provenance(work, monkeypatch):
    w, _, policies, _ = work
    save(policies)
    save(policies, revision=1, style="Current style")
    event = w.repo.event

    def fail_provenance(db, entity, kind, data, *args, **kwargs):
        if kind == "policy.restored":
            raise OSError("fixture transaction interruption")
        return event(db, entity, kind, data, *args, **kwargs)

    monkeypatch.setattr(w.repo, "event", fail_provenance)
    with pytest.raises(OSError):
        policies.restore("policy-test", 1, 2, "interrupted")
    assert policies.history("policy-test")["current_revision"] == 2
    assert policies.list()[0]["guidelines"]["style"] == "Current style"
    monkeypatch.setattr(w.repo, "event", event)
    assert policies.restore("policy-test", 1, 2, "interrupted")["policy"]["revision"] == 3


def test_shared_selection_distinguishes_all_none_and_explicit_with_usage(work, segmented):
    w, projects, policies, _ = work
    save(policies)
    pid = segmented["project"]["project_id"]
    eid = segmented["editions"][0]["translation_edition_id"]
    other = projects.create(ProjectCreate(title="Another project", text="ཆོས།"), "another")
    assert policies.context(eid)["selection"] is None
    assert len(policies.usage("policy-test")["editions"]) == 3
    none = policies.select_shared(pid, [], 0, "none")
    assert policies.select_shared(pid, [], 0, "none") == none
    assert policies.context(eid)["effective"]["collections"] == []
    assert {e["project_id"] for e in policies.usage("policy-test")["editions"]} == {
        other["project"]["project_id"]
    }
    policies.select_shared(pid, ["policy-test"], 1, "one")
    assert policies.context(eid)["effective"]["collections"][0]["policy_id"] == "policy-test"
    policies.select_shared(pid, None, 2, "all")
    assert policies.context(eid)["selection"] is None
    with w.repo.connection() as db:
        assert w.repo.setting(db, pid, "shared_policies") == (None, 3)
    Backups(w)
    assert audit_database(w.repo.path)["counts"]["settings"] >= 1


def test_shared_selection_validates_scope_duplicates_and_concurrent_edit(work, segmented):
    _, _, policies, _ = work
    pid = segmented["project"]["project_id"]
    save(policies, scope="project", scope_id=pid)
    with pytest.raises(KanavaError) as exc:
        policies.select_shared(pid, ["policy-test"], 0, "local")
    assert exc.value.code == "POLICY_CONFLICT"
    with pytest.raises(KanavaError) as exc:
        policies.select_shared(pid, ["policy-test", "policy-test"], 0, "duplicate")
    assert exc.value.code == "SCHEMA_INVALID"
    policies.select_shared(pid, [], 0, "empty")
    with pytest.raises(KanavaError) as exc:
        policies.select_shared(pid, None, 0, "stale")
    assert exc.value.code == "REVISION_CONFLICT"
    assert policies.context(segmented["editions"][0]["translation_edition_id"])["selection"] == []


def test_management_http_contracts_and_shared_policy_restore(tmp_path):
    app = create_app(
        tmp_path, enable_workers=False, allowed_hosts=["testserver"], allowed_origins=["http://testserver"]
    )
    headers = {"X-Kanava-Client": "fixture", "X-Operation-Id": "create"}
    with TestClient(app) as client:
        project = client.post("/api/projects", headers=headers, json={"text": "བོད་"}).json()
        pid = project["project"]["project_id"]
        eid = project["editions"][0]["translation_edition_id"]
        for revision in [0, 1]:
            response = client.put(
                "/api/policies/sample",
                headers={**headers, "X-Operation-Id": f"policy-{revision}"},
                json={"name": f"Policy {revision}", "scope": "global", "expected_revision": revision},
            )
            assert response.status_code == 200
        assert len(client.get("/api/policies/sample/history?limit=1").json()["items"]) == 1
        assert client.get("/api/policies/sample/revisions/1").json()["policy"]["name"] == "Policy 0"
        assert (
            client.post(
                "/api/policies/sample/restore",
                headers={**headers, "X-Operation-Id": "restore"},
                json={"revision": 1, "expected_revision": 2},
            ).json()["policy"]["revision"]
            == 3
        )
        assert len(client.get("/api/policies/sample/usage").json()["editions"]) == 1
        for version, selection in enumerate([[], None]):
            assert (
                client.put(
                    f"/api/projects/{pid}/shared-policies",
                    headers={**headers, "X-Operation-Id": f"select-{version}"},
                    json={"expected_version": version, "collection_ids": selection},
                ).status_code
                == 200
            )
            assert client.get(f"/api/editions/{eid}/policy-context").json()["selection"] == selection


def test_usage_includes_the_directly_selected_global_glossary(tmp_path):
    app = create_app(
        tmp_path, enable_workers=False, allowed_hosts=["testserver"], allowed_origins=["http://testserver"]
    )
    headers = {"X-Kanava-Client": "fixture"}
    policy_path = "/api/policies/selected-glossary"
    policy = {
        "name": "Selected glossary",
        "scope": "global",
        "selected_only": True,
        "expected_revision": 0,
        "entries": [{"entry_id": "dharma", "headword": "ཆོས་", "preferred": "Dharma"}],
    }
    with TestClient(app) as client:
        source = {"text": "ཆོས།", "auto_process": False}
        assert client.post(
            "/api/projects",
            headers={**headers, "X-Operation-Id": "other"},
            json={**source, "title": "Other project"},
        ).is_success
        project = client.post(
            "/api/projects",
            headers={**headers, "X-Operation-Id": "create"},
            json={**source, "title": "Glossary project"},
        ).json()
        pid = project["project"]["project_id"]
        eid = project["editions"][0]["translation_edition_id"]
        assert client.put(policy_path, headers={**headers, "X-Operation-Id": "save"}, json=policy).is_success
        assert client.put(
            f"/api/projects/{pid}/shared-policies",
            headers={**headers, "X-Operation-Id": "exclude"},
            json={"collection_ids": [], "expected_version": 0},
        ).is_success
        assert client.get(f"{policy_path}/usage").json()["editions"] == []

        assert client.put(
            f"/api/projects/{pid}/glossary",
            headers={**headers, "X-Operation-Id": "choose"},
            json={"collection_id": "selected-glossary", "expected_version": 0},
        ).is_success
        context = client.get(f"/api/editions/{eid}/policy-context").json()["effective"]
        assert [entry["preferred"] for entry in context["entries"]] == ["Dharma"]
        usage = client.get(f"{policy_path}/usage").json()
        assert [edition["edition_id"] for edition in usage["editions"]] == [eid]

        assert client.put(
            policy_path,
            headers={**headers, "X-Operation-Id": "retire"},
            json={**policy, "expected_revision": 1, "active": False},
        ).is_success
        retired_usage = client.get(f"{policy_path}/usage").json()
        assert retired_usage == {**usage, "active": False}
