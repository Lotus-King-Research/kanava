"""An API client can install policy before any machine stage, using the existing job controls."""

import pytest
from fastapi.testclient import TestClient
from test_pipeline import FixtureCli

from kanava.api import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path, enable_workers=False, allowed_hosts=["testserver"])
    with TestClient(app, headers={"X-Kanava-Client": "workflow-test"}) as client:
        yield client, app.state.services


def create(client, **extra):
    response = client.post(
        "/api/projects",
        json={"title": "Policy setup", "text": "བོད་ ཡིག།", **extra},
        headers={"X-Operation-Id": "import1"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_default_import_still_queues_and_retries_reuse_the_original_job(client):
    http, _ = client
    project = create(http)
    assert create(http, auto_process=True) == project
    job_id = project["job_id"]
    assert http.get(f"/api/jobs/{job_id}").json()["job"]["state"] == "queued"
    jobs = http.get(f"/api/projects/{project['project']['project_id']}/jobs").json()
    assert len(jobs) == 1


def test_deferred_import_pins_installed_policy_when_resumed(client):
    http, services = client
    fixture = FixtureCli(services)
    services.pipeline.cli = fixture
    project = create(http, auto_process=False)
    assert create(http, auto_process=False) == project
    project_id, job_id = project["project"]["project_id"], project["job_id"]
    assert http.get(f"/api/jobs/{job_id}").json()["job"]["state"] == "paused"
    assert not services.pipeline.run_next()
    assert fixture.calls == []

    guidelines = {"translation": "Preserve qualifications and uncertainty.", "style": "Use clear English."}
    response = http.put(
        "/api/policies/translation-standard",
        headers={"X-Operation-Id": "install-policy"},
        json={
            "name": "Translation standard", "scope": "project", "scope_id": project_id,
            "guidelines": guidelines,
            "entries": [{"entry_id": "tibetan", "headword": "བོད་", "preferred": "Tibetan"}],
        },
    )
    assert response.status_code == 200, response.text
    assert not services.pipeline.run_next()
    assert fixture.calls == []
    response = http.post(f"/api/jobs/{job_id}/control", json={"action": "resume"})
    assert response.status_code == 200 and response.json()["state"] == "queued"
    assert services.pipeline.run_next()
    detail = http.get(f"/api/jobs/{job_id}").json()
    assert detail["run"]["state"] == "completed", detail
    assert detail["run"]["current_stage"] == "awaiting_human_review"

    translation = next(prompt for operation, prompt in fixture.calls if operation == "translation")
    for edition in project["editions"]:
        edition_id = edition["translation_edition_id"]
        binding = translation["context"]["policies"][edition_id]
        retained = translation["context"]["policy_documents"][binding["rules_ref"]]
        glossary = retained["glossary"]
        entry = {**glossary["common_fields"], **dict(zip(glossary["columns"], glossary["rows"][0], strict=True))}
        assert entry["preferred"] == "Tibetan"
        assert retained["guidelines"][0]["sections"] == guidelines
        state = http.get(f"/api/editions/{edition_id}/segments/1").json()
        assert state["head"]["target_text"] == "Tibetan text."
        assert state["reviews"][-1]["policy_collections"] == [{"name": "Translation standard", "revision": 1}]
        assert state["reviews"][-1]["policy_outdated"] is False
        assert state["ready"] is False
    assert create(http, auto_process=False) == project
    assert len(http.get(f"/api/projects/{project_id}/jobs").json()) == 1
    assert http.get(f"/api/jobs/{job_id}").json()["job"]["state"] == "completed"


def test_import_retry_cannot_change_processing_choice(client):
    http, _ = client
    create(http, auto_process=False)
    response = http.post(
        "/api/projects", headers={"X-Operation-Id": "import1"},
        json={"title": "Policy setup", "text": "བོད་ ཡིག།", "auto_process": True},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "IDEMPOTENCY_CONFLICT"
