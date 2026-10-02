from fastapi.testclient import TestClient

from kanava.api import create_app


def test_receipt_recovers_import_response_without_repeating_work(tmp_path):
    app = create_app(tmp_path, enable_workers=False, allowed_hosts=["testserver"])
    with TestClient(app) as client:
        assert client.get("/api/operations/import-one").json() == {"found": False, "result": None}
        headers = {"X-Kanava-Client": "agent-cli", "X-Operation-Id": "import-one"}
        body = {"text": "བོད་", "auto_process": False}
        imported = client.post("/api/projects", json=body, headers=headers)
        assert imported.status_code == 200
        receipt = client.get("/api/operations/import-one").json()
        assert receipt["found"] and receipt["result"] == imported.json()
        assert len(receipt["payload_hash"]) == 64 and receipt["created_at"]
        assert client.post("/api/projects", json={**body, "text": "ཆོས་"}, headers=headers).status_code == 409
        assert len(client.get("/api/projects").json()) == 1
