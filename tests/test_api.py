import sys

import pytest
from fastapi.testclient import TestClient

from kanava.api import create_app


def test_local_boundary_and_typed_import_round_trip(tmp_path):
    app = create_app(
        tmp_path, enable_workers=False, allowed_hosts=["testserver"], allowed_origins=["http://testserver"]
    )
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.post("/api/projects", json={"text": "བོད་"}).status_code == 403
        assert client.get("/api/projects", headers={"Origin": "https://untrusted.example"}).status_code == 403
        headers = {"X-Kanava-Client": "test", "X-Operation-Id": "import1"}
        response = client.post("/api/projects", json={"text": "བོད་", "title": "Example"}, headers=headers)
        assert response.status_code == 200
        project = response.json()["project"]
        assert client.get("/api/projects/" + project["project_id"]).json()["project"]["title"] == "Example"
        assert (
            client.post("/api/projects", json={"text": "བོད་", "extra": 1}, headers=headers).status_code == 422
        )
        registry = client.get("/api/appearance/registry").json()
        assert len(registry["parameters"]) > 70
        settings = client.put(
            "/api/settings/global/appearance",
            json={"expected_version": 0, "data": {"schema_version": 1, "values": {"bo-size": 30}}},
            headers=headers,
        )
        assert settings.status_code == 200 and settings.json()["version"] == 1
        invalid = client.put(
            "/api/settings/global/appearance",
            json={"expected_version": 1, "data": {"schema_version": 1, "values": {"bo-size": 3}}},
            headers=headers,
        )
        assert invalid.status_code == 422
        assert client.get("/api/settings/global/appearance").json()["data"]["values"]["bo-size"] == 30


@pytest.mark.parametrize('legacy_model', ['gpt-6-astra', 'gpt-6.1-sol'])
def test_execution_settings_upgrade_and_leave_model_selection_to_catalog(tmp_path, legacy_model):
    from kanava.contracts import ExecutionProfile

    app = create_app(tmp_path, enable_workers=False)
    repo = app.state.services.workspace.repo
    legacy = {
        **ExecutionProfile(enabled=False, retry_limit=0, executable=sys.executable).model_dump(),
        'model': legacy_model,
        'reasoning': 'xhigh',
    }
    with repo.transaction() as db:
        repo.save_setting(db, 'global', 'execution', legacy, 0)
    with TestClient(app, base_url="http://127.0.0.1:8743") as client:
        settings = client.get('/api/settings/global/execution').json()
        assert settings['version'] == 1
        assert settings['data'] == {**legacy, 'model': 'gpt-6.2-sol', 'reasoning': 'max'}
        preflight = client.get('/api/execution/preflight')
        assert preflight.status_code == 422 and preflight.json()['code'] == 'EXECUTION_DISABLED'
        headers = {'X-Kanava-Client': 'test'}
        for data in [
            legacy,
            {**settings['data'], 'reasoning': 'xhigh'},
            {**settings['data'], 'multi_agent': True},
        ]:
            response = client.put(
                '/api/settings/global/execution', json={'expected_version': 1, 'data': data}, headers=headers
            )
            assert response.status_code == 422, response.text
        response = client.put(
            '/api/settings/global/execution',
            json={'expected_version': 1, 'data': settings['data']},
            headers=headers,
        )
        assert response.status_code == 200, response.text
    with repo.connection() as db:
        assert repo.setting(db, 'global', 'execution')[0] == {
            k: v for k, v in legacy.items() if k not in {'model', 'reasoning'}
        }
        assert any(
            repo.document(db, row[0])['data'] == legacy
            for row in db.execute("SELECT artifact_ref FROM records WHERE kind='settings'")
        )
