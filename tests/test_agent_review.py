"""The external-review adapter forwards native operations without changing their guards."""

import json

import httpx
import pytest

from kanava import agent_cli


@pytest.fixture
def captured_http(monkeypatch):
    requests = []
    responses = []
    client_type = httpx.Client

    def respond(request):
        requests.append(request)
        return responses.pop(0) if responses else httpx.Response(200, json={"record_id": "retained"})

    monkeypatch.setattr(
        agent_cli.httpx,
        "Client",
        lambda **kwargs: client_type(**kwargs, transport=httpx.MockTransport(respond)),
    )
    return requests, responses


@pytest.mark.parametrize(
    "command,arguments,method,path",
    [
        ("review-start", ["project-A"], "POST", "/api/projects/project-A/review-runs"),
        ("review-session", ["run-A"], "POST", "/api/review-runs/run-A/sessions"),
        ("review-context", ["run-A", "17"], "POST", "/api/review-runs/run-A/segments/17/contexts"),
        ("review-page", ["context-A"], "POST", "/api/review-contexts/context-A/pages"),
        ("review-reading", ["context-A"], "POST", "/api/review-contexts/context-A/reading"),
        ("review-submit", ["run-A", "17"], "PUT", "/api/review-runs/run-A/segments/17/review"),
        ("review-correct", ["run-A", "17"], "POST", "/api/review-runs/run-A/segments/17/corrections"),
        ("review-verify", ["run-A", "17"], "POST", "/api/review-runs/run-A/segments/17/verifications"),
    ],
)
def test_writes_forward_exact_json_and_operation_without_preflight(
    tmp_path, captured_http, capsys, command, arguments, method, path
):
    requests, _ = captured_http
    # Deliberately includes fields the adapter does not understand: validation is
    # the native API's responsibility, and no supplied metadata is rewritten.
    body = {
        "operation_id": "review-operation-1",
        "expected_version": 3,
        "expected_binding": "exact-original-binding",
        "session_id": "external-execution-7",
        "question": "What does བོད་ assert?\nKeep this exact wording.",
        "exact_edit": {"before": "Current text.", "after": "Corrected text."},
        "cited_reference_ids": ["source-17"],
        "extension": {"retained": True},
    }
    path_input = tmp_path / "request.json"
    path_input.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    original = path_input.read_bytes()
    assert (
        agent_cli.main(
            [command, *arguments, "--input", str(path_input), "--base-url", "http://review.example:8743/"]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == {"record_id": "retained"}
    assert len(requests) == 1
    request = requests[0]
    assert request.method == method and request.url.path == path
    assert request.url.host == "review.example"
    assert request.headers["X-Operation-Id"] == body["operation_id"]
    assert request.headers["X-Kanava-Client"] == "agent-cli"
    assert json.loads(request.content) == body
    assert path_input.read_bytes() == original


def test_stale_retry_keeps_exact_guard_and_reports_native_conflict(tmp_path, captured_http, capsys):
    requests, responses = captured_http
    conflict = {
        "code": "REVISION_CONFLICT",
        "message": "The reviewed draft changed.",
        "diagnostics": [{"expected_binding": "old", "current_binding": "new"}],
    }
    responses.extend(httpx.Response(409, json=conflict) for _ in range(2))
    body = {
        "operation_id": "apply-once",
        "session_id": "lead",
        "expected_version": 2,
        "expected_binding": "old",
    }
    request_file = tmp_path / "correction.json"
    request_file.write_text(json.dumps(body))
    command = ["review-correct", "run", "1", "--input", str(request_file)]
    for _ in range(2):
        assert agent_cli.main(command) == 1
        result = json.loads(capsys.readouterr().out)["error"]
        assert result == {**conflict, "http_status": 409}
    assert len(requests) == 2
    assert all(request.method == "POST" and json.loads(request.content) == body for request in requests)


@pytest.mark.parametrize(
    "command,arguments,path",
    [
        (
            "review-status",
            ["run-1", "--offset", "50", "--limit", "10"],
            "/api/review-runs/run-1/status?offset=50&limit=10",
        ),
        (
            "review-runs",
            ["project-1", "--offset", "20", "--limit", "5"],
            "/api/projects/project-1/review-runs?offset=20&limit=5",
        ),
        (
            "review-terminology",
            ["run-1", "--offset", "40", "--limit", "20"],
            "/api/review-runs/run-1/terminology?offset=40&limit=20",
        ),
        ("review-record", ["record-1"], "/api/review-records/record-1"),
    ],
)
def test_read_commands_preserve_bounded_pagination(captured_http, capsys, command, arguments, path):
    requests, responses = captured_http
    result = {"items": [], "total": 117, "next_offset": 60}
    responses.append(httpx.Response(200, json=result))
    assert agent_cli.main(["--base-url", "http://review.example", command, *arguments]) == 0
    assert json.loads(capsys.readouterr().out) == result
    assert len(requests) == 1 and requests[0].method == "GET"
    assert requests[0].url.raw_path.decode() == path


@pytest.mark.parametrize("invalid", ["[]", "null", "{not-json}"])
def test_invalid_review_input_is_json_error_without_request(tmp_path, captured_http, capsys, invalid):
    path = tmp_path / "invalid.json"
    path.write_text(invalid)
    assert agent_cli.main(["review-start", "project", "--input", str(path)]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "SCHEMA_INVALID"
    assert not captured_http[0]
