from fastapi.testclient import TestClient

from kanava.api import create_app


def test_local_boundary_and_typed_import_round_trip(tmp_path):
    app = create_app(tmp_path, enable_workers=False, allowed_hosts=["testserver"], allowed_origins=["http://testserver"])
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.post("/api/projects", json={"text": "བོད་"}).status_code == 403
        assert client.get("/api/projects", headers={"Origin": "https://untrusted.example"}).status_code == 403
        headers = {"X-Kanava-Client": "test", "X-Operation-Id": "import1"}
        response = client.post("/api/projects", json={"text": "བོད་", "title": "Example"}, headers=headers)
        assert response.status_code == 200
        project = response.json()["project"]
        assert client.get("/api/projects/" + project["project_id"]).json()["project"]["title"] == "Example"
        assert client.post("/api/projects", json={"text": "བོད་", "extra": 1}, headers=headers).status_code == 422
        registry = client.get("/api/appearance/registry").json()
        assert len(registry["parameters"]) > 70
        settings = client.put("/api/settings/global/appearance", json={"expected_version": 0, "data": {"schema_version": 1, "values": {"bo-size": 30}}}, headers=headers)
        assert settings.status_code == 200 and settings.json()["version"] == 1
        invalid = client.put("/api/settings/global/appearance", json={"expected_version": 1, "data": {"schema_version": 1, "values": {"bo-size": 3}}}, headers=headers)
        assert invalid.status_code == 422
        assert client.get("/api/settings/global/appearance").json()["data"]["values"]["bo-size"] == 30
