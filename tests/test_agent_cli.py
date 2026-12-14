import json
from hashlib import sha256
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_pipeline import FixtureCli

from kanava import agent_cli
from kanava.api import create_app
from kanava.contracts import SegmentProposal
from kanava.imports import pasted


@pytest.fixture
def native_cli(tmp_path, monkeypatch):
    app = create_app(tmp_path / "library", enable_workers=False)
    monkeypatch.setattr("kanava.projects.fetch_lotsawa", lambda _url: pasted("བོད་ ཡིག།"))
    monkeypatch.setattr(
        agent_cli.httpx, "Client", lambda **kwargs: TestClient(app, base_url=kwargs["base_url"])
    )
    policy = tmp_path / "policy.json"
    policy.write_bytes(
        json.dumps(
            {
                "name": "Exact standard",
                "scope": "global",
                "entries": [
                    {
                        "entry_id": "term1",
                        "headword": "བོད་",
                        "preferred": "Tibetan",
                        "status": "Established",
                        "grammatical_forms": "Proposal only; not approved",
                        "related_entries": "Preserve the family",
                    }
                ],
                "guidelines": {
                    "translation": "First line.\r\nSecond line.",
                    "context": "Pinned source revision.",
                },
            },
            ensure_ascii=False,
        ).encode()
    )
    return app.state.services, policy


def translate(policy):
    return [
        "--no-profile",
        "translate",
        "--url",
        "https://www.lotsawahouse.org/bo/example",
        "--policy",
        str(policy),
        "--operation-id",
        "demonstration",
    ]


def test_prepare_and_export_run_without_model(native_cli, capsys, tmp_path, monkeypatch):
    services, policy = native_cli
    source = tmp_path / "source.txt"
    source.write_bytes("ཡུལ།\r\n".encode())
    args = [
        "--no-profile",
        "prepare",
        "--text",
        str(source),
        "--policy",
        str(policy),
        "--operation-id",
        "offline-book",
    ]
    monkeypatch.setattr(
        services.pipeline.cli, "preflight", lambda *_: pytest.fail("Unexpected model preflight")
    )
    assert agent_cli.main(args) == 0
    project = json.loads(capsys.readouterr().out)
    assert project["job_state"] == "paused" and not services.pipeline.run_next()
    assert agent_cli.main(args) == 0
    assert json.loads(capsys.readouterr().out) == project
    source_id, project_id = project["source_edition_id"], project["project_id"]
    repo = services.workspace.repo
    with repo.transaction() as db:
        edition, _ = repo.entity(db, source_id, kind="source_edition")
        version = services.workspace.version(db, edition["active_text_version_id"])
        assert version.source_text.encode() == source.read_bytes()
        provenance = repo.artifact(db, {"actor": "provided source boundaries"})
    services.projects.segment(
        version.text_version_id,
        [
            SegmentProposal(
                text="ཡུལ།",
                type="prose",
                formatting="body",
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
        ],
        provenance,
    )
    services.projects.tokenize(version.text_version_id, 1, ["ཡུལ", "།"], provenance)
    assert agent_cli.main(["--no-profile", "phonetics-generate", source_id, "1"]) == 0
    assert json.loads(capsys.readouterr().out)["output_text"] == "yul."
    assert agent_cli.main(["--no-profile", "status", project_id]) == 1  # The translation job is paused.
    coverage = json.loads(capsys.readouterr().out)
    assert coverage["manifest_ref"] and coverage["total_segments"] == 1
    assert agent_cli.main(["--no-profile", "api-get", "/api/corpus?q=%E0%BD%A1%E0%BD%B4%E0%BD%A3"]) == 0
    assert json.loads(capsys.readouterr().out)["matched"] == 1

    request = tmp_path / "publication.json"
    request.write_text(json.dumps({"source_edition_id": source_id, "layout": "source", "mode": "draft"}))
    output = tmp_path / "publication.txt"
    export = [
        "--no-profile",
        "export",
        project_id,
        "--input",
        str(request),
        "--format",
        "text",
        "--operation-id",
        "offline-export",
        "--output",
        str(output),
    ]
    assert agent_cli.main([*export, "--timeout", "0"]) == 1
    queued = json.loads(capsys.readouterr().out)
    assert queued["timed_out"] and not output.exists()
    assert services.publication_tasks.run_next()
    assert agent_cli.main(export) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["task_id"] == queued["task_id"]
    assert result["sha256"] == sha256(output.read_bytes()).hexdigest()
    assert "ཡུལ།" in output.read_text()
    assert agent_cli.main(export) == 0
    assert json.loads(capsys.readouterr().out) == result
    output.write_text("existing")
    assert agent_cli.main(export) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "OUTPUT_EXISTS"
    assert output.read_text() == "existing"


@pytest.mark.parametrize('include_word', [False, True])
def test_translate_installs_exact_policy_before_processing_and_retry_does_not_restart(
    native_cli, capsys, include_word
):
    services, path = native_cli
    args = translate(path)
    assert agent_cli.main([*args, '--word-translation'] if include_word else args) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["job_state"] == "queued"
    assert len(first["edition_ids"]) == 1 + include_word
    assert (
        json.loads(services.pipeline.detail(first["job_id"])["job"]["payload"])["max_parallel_segments"] == 4
    )
    repo = services.workspace.repo
    with repo.connection() as db:
        policy, _ = repo.entity(db, first["policy_id"])
        assert policy["scope"] == "project" and policy["scope_id"] == first["project_id"]
        original_entry = json.loads(path.read_text())["entries"][0]
        assert {key: policy["entries"][0][key] for key in original_entry} == original_entry
        assert policy["entries"][0]["grammatical_forms"] == "Proposal only; not approved"
        assert policy["guidelines"]["translation"] == "First line.\r\nSecond line."
        source = repo.load(db, first["policy_source_id"])
        assert repo.content(db, source["original_text_ref"]) == path.read_bytes()
    assert agent_cli.main(translate(path)) == 0
    second = json.loads(capsys.readouterr().out)
    assert second == first
    fixture = FixtureCli(services)
    services.pipeline.cli = fixture
    assert services.pipeline.run_next()
    before = len(fixture.calls)
    assert agent_cli.main(translate(path)) == 0
    third = json.loads(capsys.readouterr().out)
    assert third["job_id"] == first["job_id"] and third["job_state"] == "completed"
    assert not services.pipeline.run_next() and len(fixture.calls) == before
    with repo.connection() as db:
        assert len(repo.entities(db, "project")) == 1
        assert len(repo.entities(db, "policy")) == 1
        assert db.execute("SELECT count(*) FROM ready WHERE ready=1").fetchone()[0] == 0


@pytest.mark.parametrize("command,rounds,job_state", [("translate", 3, "queued"), ("prepare", 5, "paused")])
def test_fully_automatic_project_creation_and_retry(native_cli, capsys, command, rounds, job_state):
    _, policy = native_cli
    args = ["--no-profile", command, *translate(policy)[2:]]
    preset = ["--fully-automatic"]
    if command == "prepare":
        preset += ["--auto-fix", str(rounds)]
    assert agent_cli.main([*args, *preset]) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["job_state"] == job_state
    assert agent_cli.main(["--no-profile", "api-get", f"/api/projects/{first['project_id']}"]) == 0
    detail = json.loads(capsys.readouterr().out)
    # The translation preset keeps sign-off preparation and word matching independent.
    assert detail["pipeline"] == {
        "auto_translate": True,
        "auto_review": True,
        "auto_fix": True,
        "final_edit": True,
        "prepare_signoff": False,
        "word_matching": False,
    }
    assert detail["project"]["auto_fix"] == {"enabled": True, "rounds": rounds}
    assert agent_cli.main(args) == 0
    assert json.loads(capsys.readouterr().out) == first
    assert agent_cli.main([*args, "--auto-fix", "4"]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_translate_finishes_legacy_import_interrupted_before_first_resume(native_cli, capsys):
    from kanava.contracts import ProjectCreate

    services, path = native_cli
    imported = services.projects.create(
        ProjectCreate(
            url="https://www.lotsawahouse.org/bo/example", auto_process=False, max_parallel_segments=4
        ),
        agent_cli._key("demonstration", "import"),
    )
    assert agent_cli.main(translate(path)) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["job_id"] == imported["job_id"] and result["job_state"] == "queued"
    assert result["policy_revision"] == 1


def test_selected_standard_excludes_global_policies_and_retry_preserves_later_choices(native_cli, capsys):
    from kanava.contracts import PolicyInput

    services, path = native_cli
    services.policies.save(
        "unrelated_global",
        PolicyInput(
            name="Unrelated global policy",
            scope="global",
            entries=[
                {
                    "entry_id": "different_term",
                    "headword": "བོད་",
                    "preferred": "Different vocabulary",
                    "context": "A distinct context must not leak into this project",
                }
            ],
            guidelines={"translation": "Use unrelated translation instructions."},
        ),
        "seed-global",
    )
    assert agent_cli.main(translate(path)) == 0
    result = json.loads(capsys.readouterr().out)
    repo = services.workspace.repo
    with repo.connection() as db:
        edition = services.workspace.edition(db, result["edition_ids"][0])
        effective = services.policies.effective(db, edition)
        assert [entry["preferred"] for entry in effective["entries"]] == ["Tibetan"]
        assert [guide["collection_id"] for guide in effective["guidelines"]] == [result["policy_id"]]
        assert repo.setting(db, result["project_id"], "shared_policies")[0] == []
    # A later human choice must survive replay of the original import command.
    with agent_cli.httpx.Client(base_url="http://127.0.0.1:8743") as http:
        agent_cli.api_request(
            http,
            "PUT",
            f"/api/projects/{result['project_id']}/glossary",
            operation_id="human-glossary-choice",
            json={"collection_id": "unrelated_global", "expected_version": 1},
        )
        agent_cli.api_request(
            http,
            "PUT",
            f"/api/projects/{result['project_id']}/shared-policies",
            operation_id="human-guideline-choice",
            json={"collection_ids": ["unrelated_global"], "expected_version": 1},
        )
    assert agent_cli.main(translate(path)) == 0
    capsys.readouterr()
    with repo.connection() as db:
        assert (
            repo.setting(db, result["project_id"], "glossary_selection")[0]["collection_id"]
            == "unrelated_global"
        )
        assert repo.setting(db, result["project_id"], "shared_policies")[0] == ["unrelated_global"]


@pytest.mark.parametrize("command", ["prepare", "translate"])
def test_invalid_policy_leaves_no_import_and_can_be_corrected(native_cli, capsys, command):
    services, path = native_cli
    original = path.read_bytes()
    value = json.loads(original)
    del value["entries"][0]["preferred"]
    path.write_text(json.dumps(value))
    args = ["--no-profile", command, *translate(path)[2:]]
    assert agent_cli.main(args) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "SCHEMA_INVALID"
    with agent_cli.httpx.Client(base_url="http://127.0.0.1:8743") as client:
        assert client.get("/api/projects").json() == []
        with services.workspace.repo.connection() as db:
            assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0
        path.write_bytes(original)
        assert agent_cli.main(args) == 0
        result = json.loads(capsys.readouterr().out)
        assert len(client.get("/api/projects").json()) == 1
        assert len(client.get(f"/api/projects/{result['project_id']}/jobs").json()) == 1
        effective = client.get(f"/api/editions/{result['edition_ids'][0]}/policy-context").json()["effective"]
        assert [entry["preferred"] for entry in effective["entries"]] == ["Tibetan"]


def test_translate_replay_preserves_pause_from_another_client(native_cli, capsys):
    _, path = native_cli
    assert agent_cli.main(translate(path)) == 0
    first = json.loads(capsys.readouterr().out)
    with agent_cli.httpx.Client(base_url="http://127.0.0.1:8743") as browser:
        url = f"/api/jobs/{first['job_id']}/control"
        headers = {"X-Kanava-Client": "web"}
        assert browser.post(url, json={"action": "pause"}, headers=headers).json()["state"] == "paused"
        assert agent_cli.main(translate(path)) == 0
        assert json.loads(capsys.readouterr().out) == {**first, "job_state": "paused"}
        assert browser.post(url, json={"action": "resume"}, headers=headers).json()["state"] == "queued"


def test_changed_policy_cannot_reuse_operation_id(native_cli, capsys):
    _, path = native_cli
    assert agent_cli.main(translate(path)) == 0
    capsys.readouterr()
    value = json.loads(path.read_text())
    value["guidelines"]["translation"] = "Changed instructions"
    path.write_text(json.dumps(value))
    assert agent_cli.main(translate(path)) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "IDEMPOTENCY_CONFLICT"


def mock_api(monkeypatch, handler):
    client_class = httpx.Client
    monkeypatch.setattr(
        agent_cli.httpx,
        "Client",
        lambda **kwargs: client_class(**kwargs, transport=httpx.MockTransport(handler)),
    )


@pytest.mark.parametrize("name", [*agent_cli._WRITES, *agent_cli._WRITE_ALIASES])
def test_native_write_reaches_its_route_as_agent(name, tmp_path, monkeypatch, capsys):
    operation = agent_cli._WRITES[agent_cli._WRITE_ALIASES.get(name, name)]
    arguments = {
        key: "3" if key in {"segment_id", "revision"} else f"test-{key}" for key in operation.arguments
    }
    params = {key: f"test-{key}" for key in (*operation.query, *operation.required_query)}
    body = {"operation_id": "body-key", "expected_version": 2, "text": "ཆོས།"}
    content = b"\x00archive\xff"
    argv = ["--no-profile", name, *arguments.values()]
    for key, value in params.items():
        argv.extend(["--" + key.replace("_", "-"), value])
    if operation.operation_id:
        argv.extend(["--operation-id", "header-key"])
    if operation.model:
        path = tmp_path / "request.json"
        path.write_text(json.dumps(body), encoding="utf-8")
        argv.extend(["--input", str(path)])
    if operation.upload:
        path = tmp_path / "test archive.csv"
        path.write_bytes(content)
        argv.extend(["--file", str(path)])

    def handler(request):
        assert request.method == operation.method
        assert request.url.path == operation.path.format(**arguments)
        assert dict(request.url.params) == params
        assert request.headers["X-Kanava-Client"] == "agent-cli"
        assert request.headers.get("X-Operation-Id") == ("header-key" if operation.operation_id else None)
        if operation.model:
            assert json.loads(request.read()) == body
        elif operation.upload:
            assert request.headers["Content-Type"] == "application/octet-stream"
            assert request.read() == content
            expected_filename = "test%20archive.csv" if operation.filename_header else None
            assert request.headers.get("X-Kanava-Filename") == expected_filename
        else:
            assert not request.read()
        return httpx.Response(200, json={"dispatched": True})

    mock_api(monkeypatch, handler)
    assert agent_cli.main(argv) == 0
    assert json.loads(capsys.readouterr().out) == {"dispatched": True}


def test_legacy_command_names_are_hidden_from_help(capsys):
    help_text = agent_cli._parser().format_help()
    aliases = [*agent_cli._WRITE_ALIASES.items(), ("project-editor-list", "project-collaborator-list")]
    for legacy, name in aliases:
        assert name in help_text
        assert legacy not in help_text
    with pytest.raises(SystemExit) as exit:
        agent_cli.main(["--no-profile", "project-editor-add", "--help"])
    assert exit.value.code == 0
    alias_help = capsys.readouterr().out
    assert "project-collaborator-add" in alias_help and "collaborator's username" in alias_help
    assert "project-editor-" not in alias_help


def test_reopen_passage_sends_only_reopening(monkeypatch, capsys):
    def handler(request):
        assert request.method == "POST"
        assert request.url.path == "/api/editions/english/segments/1/ready"
        assert request.headers["X-Kanava-Client"] == "agent-cli"
        assert request.headers["X-Operation-Id"] == "reopen"
        assert json.loads(request.read()) == {"revision": 7, "ready": False}
        return httpx.Response(200, json={"ready": False})

    mock_api(monkeypatch, handler)
    assert (
        agent_cli.main(
            ["--no-profile", "reopen-passage", "english", "1", "--revision", "7", "--operation-id", "reopen"]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == {"ready": False}


@pytest.mark.parametrize("command", ["wait", "status"])
@pytest.mark.parametrize(
    "state,ready,code",
    [("ready_for_review", True, 0), ("blocked", False, 1), ("revision_required", False, 1)],
)
def test_terminal_states(monkeypatch, capsys, command, state, ready, code):
    monkeypatch.setattr(
        agent_cli.time, "sleep", lambda _: pytest.fail("Terminal status must return immediately.")
    )

    def handler(request):
        assert request.url.path == "/api/projects/project1/translation-workflow"
        return httpx.Response(
            200,
            json={
                "project_id": "project1",
                "state": state,
                "source_edition_id": "source1",
                "text_version_id": "text1",
                "ready_for_review": ready,
                "blockers": [],
            },
        )

    mock_api(monkeypatch, handler)
    assert agent_cli.main([command, "project1"]) == code
    assert json.loads(capsys.readouterr().out)["state"] == state


@pytest.mark.parametrize("timeout,expected_calls", [(2, 1), (3, 2)])
def test_wait_timeout_is_bounded_and_preserves_last_progress(monkeypatch, capsys, timeout, expected_calls):
    clock = [0.0]
    monkeypatch.setattr(agent_cli.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(agent_cli.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    calls = []

    def handler(request):
        assert clock[0] < timeout, "Do not issue another request after the deadline."
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "project_id": "project1",
                "state": "processing",
                "source_edition_id": "source1",
                "text_version_id": "text1",
                "ready_for_review": False,
                "editions": [{"translated": 3}],
            },
        )

    mock_api(monkeypatch, handler)
    assert agent_cli.main(["wait", "project1", "--timeout", str(timeout)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["timed_out"] and result["error"]["code"] == "WAIT_TIMEOUT"
    assert result["editions"] == [{"translated": 3}]
    assert clock[0] == timeout and len(calls) == expected_calls


def test_wait_detects_source_selection_changed_by_another_client(native_cli, monkeypatch, capsys):
    services, policy = native_cli
    assert agent_cli.main(translate(policy)) == 0
    project = json.loads(capsys.readouterr().out)
    services.pipeline.cli = FixtureCli(services)
    services.pipeline.cli.review_outcome = "pass"
    assert services.pipeline.run_next()
    project_path = f"/api/projects/{project['project_id']}"
    status_path = project_path + "/translation-workflow"

    with agent_cli.httpx.Client(base_url="http://127.0.0.1:8743") as other_client:
        other_client.headers["X-Kanava-Client"] = "local-editor"
        original = other_client.get(status_path).raise_for_status().json()
        assert original["ready_for_review"]
        response = other_client.post(
            f"/api/source-editions/{original['source_edition_id']}/derive",
            json={
                "expected_version": 1,
                "operation_id": "derive-corrected-source",
                "name": "Corrected source",
                "reason": "Corrected reading",
                "text": "ཡུལ།",
            },
        ).raise_for_status()
        other_client.post(
            f"/api/jobs/{response.json()['job_id']}/control", json={"action": "resume"}
        ).raise_for_status()
        corrected = other_client.get(status_path).json()
        assert corrected["state"] == "processing"
        assert corrected["source_edition_id"] != original["source_edition_id"]

        def switch_source(_seconds):
            current = other_client.get(project_path).json()["project"]
            response = other_client.patch(
                project_path,
                json={
                    **{field: current[field] for field in ("title", "author", "description", "archived")},
                    "expected_version": current["entity_version"],
                    "selected_source_edition_id": original["source_edition_id"],
                },
            )
            assert response.is_success, response.text
            assert other_client.get(status_path).json()["ready_for_review"]

        monkeypatch.setattr(agent_cli.time, "sleep", switch_source)
        assert agent_cli.main(["--no-profile", "wait", project["project_id"]]) == 1

    error = json.loads(capsys.readouterr().out)["error"]
    assert error["code"] == "WORKFLOW_BINDING_CHANGED"
    for label, status in (("expected", corrected), ("actual", original)):
        assert error[label] == {field: status[field] for field in ("source_edition_id", "text_version_id")}


def test_control_and_custom_base_url_are_forwarded(monkeypatch, capsys):
    def handler(request):
        assert str(request.url) == "http://localhost:9999/api/jobs/job1/control"
        assert request.headers["x-kanava-client"] == "agent-cli"
        assert json.loads(request.content) == {"action": "pause"}
        return httpx.Response(200, json={"job_id": "job1", "state": "paused"})

    mock_api(monkeypatch, handler)
    assert agent_cli.main(["control", "job1", "pause", "--base-url", "http://localhost:9999"]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "paused"


def test_fix_passage_custom_base_url_and_exact_binding_are_forwarded(monkeypatch, capsys):
    def handler(request):
        assert str(request.url) == "http://localhost:9999/api/editions/edition1/segments/4/fix"
        assert json.loads(request.content) == {
            "operation_id": "fix1",
            "review_event_id": "review1",
            "expected_revision": 2,
            "expected_draft_sequence": 8,
        }
        return httpx.Response(200, json={"job_id": "job1", "state": "queued"})

    mock_api(monkeypatch, handler)
    assert (
        agent_cli.main(
            [
                "fix-passage",
                "edition1",
                "4",
                "--review-event-id",
                "review1",
                "--expected-revision",
                "2",
                "--expected-draft-sequence",
                "8",
                "--operation-id",
                "fix1",
                "--base-url",
                "http://localhost:9999",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["state"] == "queued"


@pytest.mark.parametrize("argv", [[], ["wait", "p", "--timeout", "nan"], ["wait", "p", "--timeout", "-1"]])
def test_argument_errors_are_json(argv, capsys):
    assert agent_cli.main(argv) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "ARGUMENT_ERROR"


def test_launch_dispatch_preserves_existing_server_arguments(monkeypatch, tmp_path):
    from kanava import __main__

    monkeypatch.setattr(__main__.sys, "argv", ["kanava", "agent", "status", "p"])
    monkeypatch.setattr(agent_cli, "main", lambda argv: 17 if argv == ["status", "p"] else 18)
    assert __main__.main() == 17
    app = object()
    calls = []
    monkeypatch.setattr(__main__.sys, "argv", ["kanava", "--library", str(tmp_path), "--port", "8749"])
    monkeypatch.setattr(
        __main__, "create_app", lambda path, **kwargs: app if path == Path(tmp_path) else None
    )
    monkeypatch.setattr(__main__.uvicorn, "run", lambda *args, **kwargs: calls.append((args, kwargs)))
    assert __main__.main() is None
    assert calls == [((app,), {"host": "127.0.0.1", "port": 8749})]


def existing_project(services, *, auto_process=False):
    from kanava.contracts import ProjectCreate

    return services.projects.create(
        ProjectCreate(text="བོད་ ཡིག།", auto_process=auto_process), "existing-edition"
    )


def start(project_id, path):
    return ["--no-profile", "start", project_id, "--policy", str(path), "--operation-id", "existing-workflow"]


def test_start_refuses_when_another_client_resumes_and_finishes_during_setup(native_cli, capsys, monkeypatch):
    from kanava.contracts import PolicyInput

    services, path = native_cli
    existing = existing_project(services)
    project_id, job_id = existing["project"]["project_id"], existing["job_id"]
    services.policies.save(
        "old-guidelines",
        PolicyInput(
            name="Previous standard",
            scope="project",
            scope_id=project_id,
            guidelines={"translation": "Use the prior policy."},
        ),
        "old-policy",
    )
    services.pipeline.cli = FixtureCli(services)
    request = agent_cli.api_request
    raced = False

    def race(client, method, route, **kwargs):
        nonlocal raced
        result = request(client, method, route, **kwargs)
        if (
            not raced
            and method == "GET"
            and route in {f"/api/projects/{project_id}/jobs", f"/api/projects/{project_id}/start-context"}
        ):
            raced = True
            with agent_cli.httpx.Client(base_url="http://127.0.0.1:8743") as browser:
                resume = browser.post(
                    f"/api/jobs/{job_id}/control",
                    json={"action": "resume"},
                    headers={"X-Kanava-Client": "web"},
                )
                assert resume.json()["state"] == "queued"
                assert services.pipeline.run_next()
                assert browser.get(f"/api/jobs/{job_id}").json()["job"]["state"] == "completed"
        return result

    monkeypatch.setattr(agent_cli, "api_request", race)
    assert agent_cli.main(start(project_id, path)) == 1
    assert raced and json.loads(capsys.readouterr().out)["error"]["http_status"] == 409
    with services.workspace.repo.connection() as db:
        assert [p["policy_id"] for p in services.workspace.repo.entities(db, "policy")] == ["old-guidelines"]
        assert db.execute("SELECT count(*) FROM jobs WHERE kind='pipeline'").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM heads").fetchone()[0] == 1


def test_stale_resume_cannot_revive_run_replaced_by_start(native_cli, capsys, monkeypatch):
    services, path = native_cli
    existing = existing_project(services, auto_process=True)
    project_id, job_id = existing["project"]["project_id"], existing["job_id"]
    control_url = f"/api/jobs/{job_id}/control"
    headers = {"X-Kanava-Client": "web"}
    worker = FixtureCli(services)
    services.pipeline.cli = worker
    request = agent_cli.api_request
    with agent_cli.httpx.Client(base_url="http://127.0.0.1:8743") as browser:

        def pause_translation(operation):
            if operation == "translation":
                assert (
                    browser.post(control_url, json={"action": "pause"}, headers=headers).json()["state"]
                    == "paused"
                )

        worker.during_call = pause_translation
        assert services.pipeline.run_next()
        assert [operation for operation, _ in worker.calls].count("translation") == 1
        worker.during_call = None
        rejected = []

        def race(client, method, route, **kwargs):
            result = request(client, method, route, **kwargs)
            if method == "POST" and route == f"/api/projects/{project_id}/start":
                resume = browser.post(control_url, json={"action": "resume"}, headers=headers)
                assert resume.status_code == 409 and result["job_id"] in resume.json()["message"]
                rejected.append(resume.json()["code"])
            return result

        monkeypatch.setattr(agent_cli, "api_request", race)
        assert agent_cli.main(start(project_id, path)) == 0
        result = json.loads(capsys.readouterr().out)
        assert rejected == ["REVISION_CONFLICT"]
        assert services.pipeline.run_next()
        passage = browser.get(f"/api/editions/{result['edition_ids'][0]}/segments/1").json()
        policy_ref = passage["head"]["policy_snapshot_ref"]
        applied = browser.get(f"/api/artifacts/{policy_ref}").json()["guidelines"]
        assert [guide["collection_id"] for guide in applied] == [result["policy_id"]]


@pytest.mark.parametrize("command", ["prepare", "start"])
def test_installed_policy_revision_keeps_source_through_replay_and_backup(
    native_cli, capsys, tmp_path, monkeypatch, command
):
    from test_backups import completed, upload

    services, path = native_cli
    args = (
        ["--no-profile", "prepare", *translate(path)[2:]]
        if command == "prepare"
        else start(existing_project(services)["project"]["project_id"], path)
    )
    assert agent_cli.main(args) == 0
    first = json.loads(capsys.readouterr().out)
    assert agent_cli.main(args) == 0
    assert json.loads(capsys.readouterr().out) == first
    policy_path = f"/api/policies/{first['policy_id']}"

    def check_source(client):
        revision = client.get(f"{policy_path}/revisions/{first['policy_revision']}").json()["policy"]
        source_ref = revision["source_ref"]
        assert client.get(f"{policy_path}/history").json()["items"][0]["source_ref"] == source_ref
        source = client.get(f"/api/artifacts/{source_ref}").json()
        assert source["source_id"] == first["policy_source_id"] and source["filename"] == path.name
        assert client.get(f"/api/artifacts/{source['original_text_ref']}").content == path.read_bytes()
        return source_ref

    with agent_cli.httpx.Client(base_url="http://127.0.0.1:8743") as client:
        source_ref = check_source(client)
    backup = services.backups
    archive = completed(backup, backup.enqueue("provenance-backup"))["archive_path"]
    target = tmp_path / "restored"
    completed(
        backup,
        backup.enqueue("provenance-restore", upload_id=upload(backup, archive), destination=str(target)),
    )
    restored = create_app(target, enable_workers=False)
    monkeypatch.setattr(
        agent_cli.httpx, "Client", lambda **kwargs: TestClient(restored, base_url=kwargs["base_url"])
    )
    assert agent_cli.main(args) == 0
    assert json.loads(capsys.readouterr().out) == {**first, "job_state": "paused"}
    with agent_cli.httpx.Client(base_url="http://127.0.0.1:8743") as client:
        assert check_source(client) == source_ref


def test_start_existing_project_replays_one_job_and_preserves_completed_translations(native_cli, capsys):
    services, path = native_cli
    existing = existing_project(services)
    project_id = existing["project"]["project_id"]
    assert agent_cli.main(start(project_id, path)) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["project_id"] == project_id
    assert (
        json.loads(services.pipeline.detail(first["job_id"])["job"]["payload"])["max_parallel_segments"] == 4
    )
    assert first["source_edition_id"] == existing["source_edition"]["source_edition_id"]
    assert first["edition_ids"] == sorted(e["translation_edition_id"] for e in existing["editions"])
    assert agent_cli.main(start(project_id, path)) == 0  # Replaying its own queued job is allowed.
    assert json.loads(capsys.readouterr().out) == first
    services.pipeline.cli = FixtureCli(services)
    services.pipeline.cli.review_outcome = "pass"
    assert services.pipeline.run_next()
    repo = services.workspace.repo
    with repo.connection() as db:
        heads = [tuple(row) for row in db.execute("SELECT * FROM heads ORDER BY edition_id")]
        assert len(heads) == 1
        assert (
            db.execute("SELECT state FROM jobs WHERE id=?", (existing["job_id"],)).fetchone()[0]
            == "cancelled"
        )
    from kanava.translation_workflow import status

    assert status(services, project_id)["ready_for_review"]
    with agent_cli.httpx.Client(base_url="http://127.0.0.1:8743") as http:
        agent_cli.api_request(
            http,
            "PUT",
            f"/api/projects/{project_id}/glossary",
            operation_id="later-human-choice",
            json={"collection_id": None, "expected_version": 1},
        )
    assert agent_cli.main(start(project_id, path)) == 0
    last = json.loads(capsys.readouterr().out)
    assert last["job_id"] == first["job_id"] and last["job_state"] == "completed"
    with repo.connection() as db:
        assert [tuple(row) for row in db.execute("SELECT * FROM heads ORDER BY edition_id")] == heads
        assert len(repo.entities(db, "project")) == len(repo.entities(db, "source_edition")) == 1
        assert db.execute("SELECT count(*) FROM jobs WHERE kind='pipeline'").fetchone()[0] == 2
        assert repo.setting(db, project_id, "glossary_selection")[0]["collection_id"] is None
    changed = json.loads(path.read_text())
    changed["guidelines"]["translation"] = "Changed input may not replay the original operation."
    path.write_text(json.dumps(changed))
    assert agent_cli.main(start(project_id, path)) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "IDEMPOTENCY_CONFLICT"


@pytest.mark.parametrize("state", ["queued", "running"])
def test_start_refuses_active_source_job_before_policy_mutation(native_cli, capsys, state):
    services, path = native_cli
    existing = existing_project(services, auto_process=True)
    with services.workspace.repo.transaction() as db:
        db.execute("UPDATE jobs SET state=? WHERE id=?", (state, existing["job_id"]))
    assert agent_cli.main(start(existing["project"]["project_id"], path)) == 1
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["code"] == "PROJECT_PROCESSING" and error["job_id"] == existing["job_id"]
    assert f"control {existing['job_id']} pause" in error["message"]
    with services.workspace.repo.connection() as db:
        assert services.workspace.repo.entities(db, "policy") == []


def test_start_legacy_interrupted_setup_respects_subsequent_policy_selection(native_cli, capsys):
    services, path = native_cli
    existing = existing_project(services)
    project_id = existing["project"]["project_id"]
    request = agent_cli.api_request
    policy_id = "policy_agent_" + sha256(project_id.encode()).hexdigest()[:32]
    key = agent_cli._key
    with agent_cli.httpx.Client(base_url="http://127.0.0.1:8743") as http:
        request(
            http,
            "POST",
            "/api/policy-imports/sources",
            operation_id=key("existing-workflow", "policy-source"),
            json={"text": path.read_bytes().decode(), "format": "json", "filename": path.name},
        )
        request(
            http,
            "PUT",
            f"/api/policies/{policy_id}",
            operation_id=key("existing-workflow", "policy-save"),
            json={**json.loads(path.read_bytes()), "scope": "project", "scope_id": project_id},
        )
        request(
            http,
            "PUT",
            f"/api/projects/{project_id}/glossary",
            operation_id=key("existing-workflow", "glossary-selection"),
            json={"collection_id": policy_id, "expected_version": 0},
        )
        request(
            http,
            "PUT",
            f"/api/projects/{project_id}/glossary",
            operation_id="human-intervenes",
            json={"collection_id": None, "expected_version": 1},
        )
    assert agent_cli.main(start(project_id, path)) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "POLICY_SELECTION_CHANGED"
    with services.workspace.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
        assert (
            services.workspace.repo.setting(db, project_id, "glossary_selection")[0]["collection_id"] is None
        )


def test_start_fills_missing_work_without_replacing_existing_translations(native_cli, capsys):
    services, path = native_cli
    existing = existing_project(services, auto_process=True)
    services.pipeline.cli = FixtureCli(services)
    assert services.pipeline.run_next()
    repo = services.workspace.repo
    with repo.connection() as db:
        heads = [tuple(row) for row in db.execute("SELECT * FROM heads ORDER BY edition_id")]
    translations_before = sum(operation == "translation" for operation, _ in services.pipeline.cli.calls)
    assert agent_cli.main(start(existing["project"]["project_id"], path)) == 0
    result = json.loads(capsys.readouterr().out)
    for _ in range(5):  # Two policy reviews plus the existing-source processing job.
        if not services.pipeline.run_next():
            break
    with repo.connection() as db:
        assert [tuple(row) for row in db.execute("SELECT * FROM heads ORDER BY edition_id")] == heads
        assert (
            db.execute("SELECT state FROM jobs WHERE id=?", (result["job_id"],)).fetchone()[0] == "completed"
        )
    assert (
        sum(operation == "translation" for operation, _ in services.pipeline.cli.calls) == translations_before
    )


def test_superseded_cleanup_leaves_other_jobs_untouched(native_cli, capsys):
    services, path = native_cli
    existing = existing_project(services)
    project_id, original_id = existing["project"]["project_id"], existing["job_id"]
    repo = services.workspace.repo
    original = services.pipeline.detail(original_id)["job"]
    payload = json.loads(original["payload"])
    with repo.transaction() as db:
        other_jobs = [
            (
                "broader",
                "pipeline",
                {**payload, "edition_ids": [*payload["edition_ids"], "other"]},
                original["created_at"],
            ),
            ("source", "pipeline", {**payload, "source_edition_id": "other"}, original["created_at"]),
            ("version", "pipeline", {**payload, "text_version_id": "other"}, original["created_at"]),
            ("review", "review", payload, original["created_at"]),
            ("newer", "pipeline", payload, "2999-01-01T00:00:00Z"),
        ]
        for job_id, kind, job_payload, created_at in other_jobs:
            db.execute(
                "INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    job_id,
                    project_id,
                    "run_" + job_id,
                    kind,
                    json.dumps(job_payload),
                    "paused",
                    None,
                    None,
                    created_at,
                    created_at,
                ),
            )
    assert agent_cli.main(start(project_id, path)) == 0
    capsys.readouterr()
    with repo.connection() as db:
        assert db.execute("SELECT state FROM jobs WHERE id=?", (original_id,)).fetchone()[0] == "cancelled"
        assert {row[0] for row in db.execute("SELECT id FROM jobs WHERE state='paused'")} == {
            job_id for job_id, *_ in other_jobs
        }


def test_start_retries_interrupted_atomic_setup(native_cli, capsys, monkeypatch):
    services, path = native_cli
    existing = existing_project(services)
    project_id = existing["project"]["project_id"]
    control = services.pipeline.control

    def interrupt(job_id, action, **kwargs):
        if action == "cancel":
            raise httpx.ConnectError("Fixture interruption during superseded-job cleanup")
        return control(job_id, action, **kwargs)

    monkeypatch.setattr(services.pipeline, "control", interrupt)
    assert agent_cli.main(start(project_id, path)) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "API_UNAVAILABLE"
    with services.workspace.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
        assert services.workspace.repo.entities(db, "policy") == []
    monkeypatch.setattr(services.pipeline, "control", control)
    assert agent_cli.main(start(project_id, path)) == 0
    capsys.readouterr()
    with services.workspace.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM jobs WHERE kind='pipeline'").fetchone()[0] == 2
        assert (
            db.execute("SELECT state FROM jobs WHERE id=?", (existing["job_id"],)).fetchone()[0]
            == "cancelled"
        )


def test_new_start_operation_versions_one_project_policy_without_duplicate_guidelines(native_cli, capsys):
    services, path = native_cli
    existing = existing_project(services)
    project_id = existing["project"]["project_id"]
    assert agent_cli.main(start(project_id, path)) == 0
    first = json.loads(capsys.readouterr().out)
    services.pipeline.cli = FixtureCli(services)
    assert services.pipeline.run_next()
    policy = json.loads(path.read_text())
    policy["guidelines"]["translation"] = "Revised complete standard."
    path.write_text(json.dumps(policy))
    second_args = start(project_id, path)
    second_args[-1] = "new-workflow-operation"
    assert agent_cli.main(second_args) == 0
    second = json.loads(capsys.readouterr().out)
    assert second["policy_id"] == first["policy_id"]
    assert second["policy_revision"] == 2 and first["policy_revision"] == 1
    assert second["guideline_collection_count"] == 1 and second["additional_guidelines"] == []
    assert agent_cli.main(second_args) == 0
    assert json.loads(capsys.readouterr().out) == second
    assert services.policies.history(first["policy_id"])["current_revision"] == 2
    assert (
        services.policies.revision(first["policy_id"], 1)["policy"]["guidelines"]["translation"]
        == "First line.\r\nSecond line."
    )
    with services.workspace.repo.connection() as db:
        assert len(services.workspace.repo.entities(db, "policy", project_id)) == 1


def test_start_reports_other_effective_project_guidelines_without_retiring_them(native_cli, capsys):
    from kanava.contracts import PolicyInput

    services, path = native_cli
    existing = existing_project(services)
    project_id = existing["project"]["project_id"]
    services.policies.save(
        "human-guidelines",
        PolicyInput(
            name="Human project instructions",
            scope="project",
            scope_id=project_id,
            guidelines={"context": "Preserve these separately authored project instructions."},
        ),
        "human-policy",
    )
    assert agent_cli.main(start(project_id, path)) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["guideline_collection_count"] == 2
    assert result["additional_guidelines"] == [
        {
            "policy_id": "human-guidelines",
            "name": "Human project instructions",
            "edition_ids": result["edition_ids"],
        }
    ]
    with services.workspace.repo.connection() as db:
        assert services.workspace.repo.entity(db, "human-guidelines")[0]["active"] is True


@pytest.mark.parametrize("parallel", [1, 16])
@pytest.mark.parametrize("command", ["translate", "start"])
def test_commands_accept_explicit_parallel_bounds(native_cli, capsys, parallel, command):
    services, path = native_cli
    args = (
        translate(path)
        if command == "translate"
        else start(existing_project(services)["project"]["project_id"], path)
    )
    assert agent_cli.main(args + ["--parallel", str(parallel)]) == 0
    result = json.loads(capsys.readouterr().out)
    payload = json.loads(services.pipeline.detail(result['job_id'])['job']['payload'])
    assert payload.get('max_parallel_segments', 1) == parallel
    services.pipeline.cli = FixtureCli(services)
    assert services.pipeline.run_next()
    assert services.pipeline.detail(result['job_id'])['run'].get('max_parallel_segments', 1) == parallel


@pytest.mark.parametrize("parallel", [0, 17])
def test_cli_rejects_invalid_parallel_before_import(native_cli, capsys, parallel):
    services, path = native_cli
    assert agent_cli.main(translate(path) + ["--parallel", str(parallel)]) != 0
    assert json.loads(capsys.readouterr().out)['error']['code'] == 'ARGUMENT_ERROR'
    with services.workspace.repo.connection() as db:
        assert services.workspace.repo.entities(db, 'project') == []


@pytest.mark.parametrize("command", ["translate", "start"])
def test_omitted_parallel_replays_retained_width_and_explicit_change_conflicts(native_cli, capsys, command):
    services, path = native_cli
    args = (
        translate(path)
        if command == 'translate'
        else start(existing_project(services)['project']['project_id'], path)
    )
    assert agent_cli.main(args + ['--parallel', '1']) == 0
    first = json.loads(capsys.readouterr().out)
    assert agent_cli.main(args) == 0
    assert json.loads(capsys.readouterr().out) == first
    assert agent_cli.main(args + ['--parallel', '8']) == 1
    assert json.loads(capsys.readouterr().out)['error']['code'] == 'IDEMPOTENCY_CONFLICT'


def test_wait_request_exhausting_overall_budget_preserves_last_progress(monkeypatch, capsys):
    clock = [0.0]
    monkeypatch.setattr(agent_cli.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(agent_cli.time, 'sleep', lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(
                200,
                json={
                    'project_id': 'project1',
                    'state': 'processing',
                    'source_edition_id': 'source1',
                    'text_version_id': 'text1',
                    'ready_for_review': False,
                    'editions': [{'translated': 3}],
                },
            )
        assert request.extensions['timeout']['read'] == 1
        clock[0] = 3
        raise httpx.ReadTimeout('Overall wait budget exhausted.', request=request)

    mock_api(monkeypatch, handler)
    assert agent_cli.main(['wait', 'project1', '--timeout', '3']) == 1
    result = json.loads(capsys.readouterr().out)
    assert result['error']['code'] == 'WAIT_TIMEOUT' and result['timed_out']
    assert result['state'] == 'processing' and result['editions'] == [{'translated': 3}]
    assert len(calls) == 2 and clock[0] == 3


@pytest.mark.parametrize(
    'failure,elapsed', [(httpx.ReadTimeout, 0.2), (httpx.ConnectError, 0.2), (httpx.ConnectError, 1)]
)
def test_wait_does_not_mask_transport_failure_as_budget_expiry(monkeypatch, capsys, failure, elapsed):
    clock = [0.0]
    monkeypatch.setattr(agent_cli.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(agent_cli.time, 'sleep', lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(
                200,
                json={
                    'project_id': 'project1',
                    'state': 'processing',
                    'source_edition_id': 'source1',
                    'text_version_id': 'text1',
                    'ready_for_review': False,
                },
            )
        clock[0] += elapsed
        raise failure('Genuine transport failure.', request=request)

    mock_api(monkeypatch, handler)
    assert agent_cli.main(['wait', 'project1', '--timeout', '3']) == 1
    result = json.loads(capsys.readouterr().out)
    assert result['error']['code'] == 'API_UNAVAILABLE'
    assert 'timed_out' not in result and len(calls) == 2


def test_wait_zero_budget_does_not_issue_an_expired_request(monkeypatch, capsys):
    def handler(request):
        pytest.fail('An exhausted wait budget must not send a request.')

    mock_api(monkeypatch, handler)
    assert agent_cli.main(['wait', 'project1', '--timeout', '0']) == 1
    result = json.loads(capsys.readouterr().out)
    assert result['project_id'] == 'project1' and result['error']['code'] == 'WAIT_TIMEOUT'


@pytest.fixture
def reviewed_cli(native_cli, capsys):
    services, policy = native_cli
    assert agent_cli.main([*translate(policy), '--word-matching']) == 0
    project = json.loads(capsys.readouterr().out)
    services.pipeline.cli = FixtureCli(services)
    assert services.pipeline.run_next()
    return services, project['edition_ids'][0]


def test_selected_proposal_alignment_and_commit_queue_native_review(reviewed_cli, capsys, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from test_realignment import MappingCli

    services, eid = reviewed_cli
    assert agent_cli.main(['passage', eid, '1']) == 0
    passage = json.loads(capsys.readouterr().out)
    assert passage['reviews'][-1]['outcome'] == 'changes_requested'
    selected = passage['proposals'][0]['proposal_id']
    accept = ['accept-proposals', selected, '--operation-id', 'selected-correction']
    assert agent_cli.main(accept) == 0
    accepted = json.loads(capsys.readouterr().out)
    assert accepted['draft']['text'] == 'Written Tibetan text.'
    assert accepted['draft']['client_id'] == 'agent-cli'
    assert not accepted['draft']['alignment_valid']
    assert agent_cli.main(accept) == 0
    assert json.loads(capsys.readouterr().out) == accepted
    assert (
        agent_cli.main(
            [
                'commit',
                eid,
                '1',
                '--operation-id',
                'unaligned-commit',
                '--expected-sequence',
                str(accepted['draft']['sequence']),
                '--expected-parent-revision',
                '1',
            ]
        )
        == 1
    )
    assert json.loads(capsys.readouterr().out)['error']['code'] == 'ALIGNMENT_INCOMPLETE'
    assert agent_cli.main(['alignments', eid, '1']) == 0
    queued = json.loads(capsys.readouterr().out)
    assert len(queued) == 1 and queued[0]['state'] == 'queued' and queued[0]['automatic']
    services.pipeline.cli = MappingCli(services)
    # Advance the worker clock past automatic alignment's two-second debounce.
    available = (
        (datetime.now(UTC) + timedelta(seconds=3)).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    )
    with monkeypatch.context() as clock:
        clock.setattr('kanava.pipeline.now', lambda: available)
        assert services.pipeline.run_next()
    assert agent_cli.main(['alignments', eid, '1']) == 0
    alignment = json.loads(capsys.readouterr().out)[0]
    assert alignment['state'] == 'pending' and alignment['result']['response']['alignment']
    accept_alignment = ['accept-alignment', alignment['request_id'], '--operation-id', 'selected-alignment']
    assert agent_cli.main(accept_alignment) == 0
    mapped = json.loads(capsys.readouterr().out)
    assert mapped['draft']['alignment_valid'] and mapped['draft']['text'] == accepted['draft']['text']
    assert agent_cli.main(accept_alignment) == 0
    assert json.loads(capsys.readouterr().out) == mapped
    commit = [
        'commit',
        eid,
        '1',
        '--operation-id',
        'accepted-correction',
        '--expected-sequence',
        str(mapped['draft']['sequence']),
        '--expected-parent-revision',
        '1',
        '--reason',
        'Resolve selected review finding',
    ]
    assert agent_cli.main(commit) == 0
    committed = json.loads(capsys.readouterr().out)
    assert committed['revision']['revision'] == 2
    assert committed['revision']['target_text'] == accepted['draft']['text']
    assert agent_cli.main(commit) == 0
    assert json.loads(capsys.readouterr().out) == committed
    assert agent_cli.main([*commit[:-1], 'Changed reason']) == 1
    assert json.loads(capsys.readouterr().out)['error']['code'] == 'IDEMPOTENCY_CONFLICT'
    changed_guards = commit.copy()
    changed_guards[changed_guards.index('--expected-sequence') + 1] = '999'
    assert agent_cli.main(changed_guards) == 1
    assert json.loads(capsys.readouterr().out)['error']['code'] == 'IDEMPOTENCY_CONFLICT'
    with services.workspace.repo.connection() as db:
        repo = services.workspace.repo
        change = repo.document(db, committed['revision']['change_record_ref'])
        assert change['actor'] == 'agent'
        assert db.execute('SELECT count(*) FROM ready WHERE ready=1').fetchone()[0] == 0
        assert (
            db.execute("SELECT count(*) FROM jobs WHERE kind='review' AND state='queued'").fetchone()[0] == 1
        )
    services.pipeline.cli = FixtureCli(services)
    services.pipeline.cli.review_outcome = 'pass'
    assert services.pipeline.run_next()
    assert agent_cli.main(['passage', eid, '1']) == 0
    reviewed = json.loads(capsys.readouterr().out)
    assert reviewed['head']['pair_revision_id'] == committed['revision']['pair_revision_id']
    assert reviewed['reviews'][-1]['outcome'] == 'pass'
    assert reviewed['reviews'][-1]['reviewer_kind'] == 'ai' and not reviewed['ready']


def test_commit_guard_preserves_edits_made_after_inspection(reviewed_cli, capsys):
    from kanava.contracts import DraftSave

    services, eid = reviewed_cli
    head = services.editor.state(eid, 1)['head']
    services.editor.save(
        eid,
        1,
        DraftSave(
            client_id='human-window',
            operation_id='seed-edit',
            expected_sequence=0,
            expected_parent_revision=1,
            text='Written text.',
            alignment=head['alignment'],
        ),
    )
    assert agent_cli.main(['passage', eid, '1']) == 0
    inspected = json.loads(capsys.readouterr().out)
    services.editor.save(
        eid,
        1,
        DraftSave(
            client_id='human-window',
            operation_id='later-edit',
            expected_sequence=inspected['draft']['sequence'],
            expected_parent_revision=1,
            text='Human revision.',
            alignment=head['alignment'],
        ),
    )
    command = [
        'commit',
        eid,
        '1',
        '--operation-id',
        'stale-commit',
        '--expected-sequence',
        str(inspected['draft']['sequence']),
        '--expected-parent-revision',
        str(inspected['head']['revision']),
    ]
    for _ in range(2):
        assert agent_cli.main(command) == 1
        assert json.loads(capsys.readouterr().out)['error']['code'] == 'DRAFT_CONFLICT'
    after = services.editor.state(eid, 1)
    assert after['draft']['text'] == 'Human revision.'
    assert after['head']['pair_revision_id'] == head['pair_revision_id']


def test_commit_forwards_supplied_guards_without_reading_current_state(monkeypatch, capsys):
    calls = []

    def handler(request):
        calls.append(request)
        assert request.method == 'POST' and request.url.path == '/api/editions/edition1/segments/1/commit'
        assert json.loads(request.content) == {
            'operation_id': 'exact-commit',
            'expected_sequence': 7,
            'expected_parent_revision': 3,
            'reason': 'Reviewed draft 7',
        }
        return httpx.Response(200, json={'revision': {'revision': 4}})

    mock_api(monkeypatch, handler)
    assert (
        agent_cli.main(
            [
                'commit',
                'edition1',
                '1',
                '--operation-id',
                'exact-commit',
                '--expected-sequence',
                '7',
                '--expected-parent-revision',
                '3',
                '--reason',
                'Reviewed draft 7',
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert len(calls) == 1


def test_commit_requires_inspected_guards_before_http(monkeypatch, capsys):
    mock_api(monkeypatch, lambda _: pytest.fail('Missing guards must not reach the API.'))
    assert agent_cli.main(['commit', 'edition1', '1', '--operation-id', 'missing-guards']) == 1
    assert json.loads(capsys.readouterr().out)['error']['code'] == 'ARGUMENT_ERROR'


def test_accept_proposals_forwards_only_explicit_selection(monkeypatch, capsys):
    def handler(request):
        assert request.method == 'POST' and request.url.path == '/api/proposals/decide'
        assert request.headers['X-Kanava-Client'] == 'agent-cli'
        assert json.loads(request.content) == {
            'proposal_ids': ['proposal_a', 'proposal_b'],
            'operation_id': 'select-two',
            'decision': 'accept',
            'client_id': 'agent-cli',
        }
        return httpx.Response(
            200, json={'decision': 'accepted', 'proposal_ids': ['proposal_a', 'proposal_b']}
        )

    mock_api(monkeypatch, handler)
    assert (
        agent_cli.main(['accept-proposals', 'proposal_a', 'proposal_b', '--operation-id', 'select-two']) == 0
    )
    assert json.loads(capsys.readouterr().out)['proposal_ids'] == ['proposal_a', 'proposal_b']


def test_save_draft_preserves_full_native_payload_and_supplied_guards(tmp_path, monkeypatch, capsys):
    body = {
        'action': 'edit',
        'client_id': 'agent-cli',
        'operation_id': 'exact-draft',
        'expected_sequence': 7,
        'expected_parent_revision': 3,
        'text': 'བོད་\nWritten text.',
        'source_token_snapshot_id': 'tokens_source',
        'alignment': [
            {
                'source_token_ids': [1],
                'target_token_ids': [1],
                'kind': 'lexical',
                'reason': None,
                'transliteration_tag': None,
                'transliteration_profile_ref': None,
            }
        ],
        'marks': [{'start': 0, 'end': 4, 'kind': 'italic', 'href': None}],
        'origin': 'agent',
        'provenance_ref': 'a' * 64,
    }
    path = tmp_path / 'draft.json'
    path.write_text(json.dumps(body, ensure_ascii=False))
    calls = []

    def handler(request):
        calls.append(request)
        assert request.method == 'PUT' and request.url.path == '/api/editions/edition1/segments/57/draft'
        assert request.headers['X-Kanava-Client'] == 'agent-cli'
        assert request.headers['X-Operation-Id'] == body['operation_id']
        assert json.loads(request.content) == body
        return httpx.Response(200, json={'sequence': 8})

    mock_api(monkeypatch, handler)
    assert agent_cli.main(['save-draft', 'edition1', '57', '--input', str(path)]) == 0
    assert json.loads(capsys.readouterr().out) == {'sequence': 8}
    assert len(calls) == 1  # No latest-state read can replace the supplied guards.


@pytest.mark.parametrize(
    'invalid',
    [
        '{',
        '{}',
        json.dumps(
            {
                'client_id': 'agent-cli',
                'operation_id': 'invalid-draft',
                'expected_sequence': '7',
                'expected_parent_revision': 3,
                'text': 'Draft',
            }
        ),
    ],
)
def test_save_draft_rejects_invalid_native_input_before_http(tmp_path, monkeypatch, capsys, invalid):
    path = tmp_path / 'invalid.json'
    path.write_text(invalid)
    mock_api(monkeypatch, lambda _: pytest.fail('Invalid DraftSave must not reach the API.'))
    assert agent_cli.main(['save-draft', 'edition1', '57', '--input', str(path)]) == 1
    error = json.loads(capsys.readouterr().out)['error']
    assert error['code'] == 'SCHEMA_INVALID' and error['diagnostics']


def test_save_draft_native_receipt_retries_and_stale_guards(reviewed_cli, tmp_path, capsys):
    services, eid = reviewed_cli
    head = services.editor.state(eid, 1)['head']
    body = {
        'client_id': 'agent-cli',
        'operation_id': 'native-draft',
        'expected_sequence': 0,
        'expected_parent_revision': 1,
        'text': 'Corrected Tibetan text.',
        'origin': 'agent',
        'source_token_snapshot_id': head['source_token_snapshot_id'],
        'alignment': None,
        'marks': [],
    }
    path = tmp_path / 'draft.json'
    path.write_text(json.dumps(body))
    command = ['save-draft', eid, '1', '--input', str(path)]
    assert agent_cli.main(command) == 0
    saved = json.loads(capsys.readouterr().out)
    assert saved['sequence'] == 1 and saved['text'] == body['text'] and saved['origin'] == 'agent'
    assert not saved['alignment_valid']
    assert agent_cli.main(command) == 0
    assert json.loads(capsys.readouterr().out) == saved
    with agent_cli.httpx.Client(base_url='http://127.0.0.1:8743') as http:
        receipt = agent_cli.api_request(http, 'GET', '/api/operations/native-draft')
    assert receipt['found'] and receipt['result'] == saved
    path.write_text(json.dumps({**body, 'text': 'Different text.'}))
    assert agent_cli.main(command) == 1
    assert json.loads(capsys.readouterr().out)['error']['code'] == 'IDEMPOTENCY_CONFLICT'
    path.write_text(json.dumps({**body, 'operation_id': 'stale-draft', 'text': 'Different text.'}))
    assert agent_cli.main(command) == 1
    assert json.loads(capsys.readouterr().out)['error']['code'] == 'DRAFT_CONFLICT'
    current = services.editor.state(eid, 1)
    assert current['draft'] == saved and current['head']['pair_revision_id'] == head['pair_revision_id']


@pytest.mark.parametrize('name', [None, 'DraftSave', 'ReviewCorrectionApply'])
def test_schema_command_uses_native_api(native_cli, capsys, name):
    from kanava.contracts import DraftSave
    from kanava.review_contracts import ReviewCorrectionApply

    command = ['schema', *([name] if name else [])]
    assert agent_cli.main(command) == 0
    result = json.loads(capsys.readouterr().out)
    if name is None:
        assert {'DraftCommit', 'DraftSave', 'ReviewCorrectionApply', 'SegmentReviewSubmit'} <= set(
            result['schemas']
        )
    else:
        model = {'DraftSave': DraftSave, 'ReviewCorrectionApply': ReviewCorrectionApply}[name]
        assert result == model.model_json_schema()
        assert result['additionalProperties'] is False
    assert agent_cli.main(['schema', 'NoSuchRequest']) == 1
    error = json.loads(capsys.readouterr().out)['error']
    assert error['code'] == 'NOT_FOUND' and error['http_status'] == 404


def test_batch_size_is_explicit_and_replays_original_setup(native_cli, capsys):
    services, policy = native_cli
    args = [
        '--no-profile',
        'prepare',
        '--url',
        'https://www.lotsawahouse.org/bo/example',
        '--policy',
        str(policy),
        '--operation-id',
        'prepare-batch',
    ]
    assert agent_cli.main([*args, '--batch-size', '8']) == 0
    result = json.loads(capsys.readouterr().out)
    payload = json.loads(services.pipeline.detail(result['job_id'])['job']['payload'])
    assert payload['processing'] == {'mode': 'batch', 'batch_size': 8}
    assert agent_cli.main(args) == 0
    assert json.loads(capsys.readouterr().out) == result
    assert agent_cli.main([*args, '--batch-size', '4']) == 1
    assert json.loads(capsys.readouterr().out)['error']['code'] == 'IDEMPOTENCY_CONFLICT'

    start = [
        '--no-profile',
        'start',
        result['project_id'],
        '--policy',
        str(policy),
        '--operation-id',
        'start-batch',
    ]
    assert agent_cli.main([*start, '--batch-size', '4']) == 0
    started = json.loads(capsys.readouterr().out)
    payload = json.loads(services.pipeline.detail(started['job_id'])['job']['payload'])
    assert payload['processing'] == {'mode': 'batch', 'batch_size': 4}
    assert agent_cli.main(start) == 0
    assert json.loads(capsys.readouterr().out) == started
