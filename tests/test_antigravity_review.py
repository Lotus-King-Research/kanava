import os
import sys
import textwrap

import pytest
from test_pipeline import FixtureCli

from kanava.api import Services
from kanava.contracts import ExecutionRecord, ProjectCreate
from kanava.token_usage import ledger


@pytest.mark.parametrize(("scenario", "state", "attempts", "warnings"), [
    ("clean", "completed", 1, 0),
    ("denial_with_review", "completed", 1, 1),
    ("retry", "completed", 2, 1),
    ("soft_retry", "completed", 2, 1),
    ("exhausted", "failed", 3, 3),
    ("executed", "blocked", 1, 0),
    ("unverified", "blocked", 1, 0),
    ("wrong_agent", "blocked", 1, 0),
])
def test_retained_review_batch_switches_to_signed_in_cli(tmp_path, monkeypatch, scenario, state, attempts, warnings):
    services = Services(tmp_path / "library")
    repo = services.workspace.repo
    worker = services.pipeline
    project = services.projects.create(ProjectCreate(
        text="\n\n".join(["བོད་ ཡིག།"] * 4), processing={"mode": "batch", "batch_size": 2}), "agy-fixture")
    fixture = FixtureCli(services)
    fixture.fail_operation = "review"
    default = fixture.execute

    def api_quota(request_id, operation, prompt, model, profile, **kwargs):
        result = default(request_id, operation, prompt, model, profile, **kwargs)
        if operation == "review":
            result.error["message"] = "Gemini API review quota is exhausted."
        return result

    def signed_in(request_id, operation, *args, **kwargs):
        execute = native_execute if operation == "review" else default
        return execute(request_id, operation, *args, **kwargs)

    fixture.execute = api_quota
    native_execute = worker.cli.execute
    worker.cli = fixture
    assert worker.run_next()
    job_id = project["job_id"]
    blocked = worker.detail(job_id)
    assert blocked["job"]["state"] == "blocked"
    failed = next(step for step in blocked["steps"] if step["operation"] == "review")
    request_id = failed["request_id"]
    with repo.connection() as db:
        request = repo.load(db, request_id, kind="model_request")
        assert repo.document(db, request["execution_profile_ref"])["transport"] == "gemini"

    agy = tmp_path / "agy"
    agy.write_text("#!" + sys.executable + "\n" + textwrap.dedent('''\
        import json, os, sys
        from pathlib import Path

        args = sys.argv
        schema = json.loads(Path(args[args.index("--json-schema") + 1]).read_bytes())
        assert args[args.index("--model") + 1] == "gemini-4-hydrogen-xhigh"
        agent = args[args.index("--agent") + 1]
        definition = (Path.home() / ".gemini" / "config" / "agents" / f"{agent}.md").read_text()
        assert f"name: {agent}\\n" in definition
        assert "excludeDefaultComponents: true" in definition and "tools: [finish]" in definition
        assert "Copy each request_id" in definition
        assert not {"GEMINI_API_KEY", "GOOGLE_API_KEY", "AGY_ADC_AUTH"} & os.environ.keys()
        assert json.loads(args[args.index("--settings") + 1])["toolPermission"] == "strict"
        assert not list(Path.cwd().iterdir())
        message = json.loads(sys.stdin.readline())
        assert not sys.stdin.read()
        prompt = json.loads(message["message"]["content"])
        assert list(prompt)[:2] == ["available_files", "available_inputs"]
        assert prompt["available_files"] == [] and "no files to open" in prompt["available_inputs"]
        items = prompt["context"]["items"]
        assert len(items) == 2 and all(item["source"] == "བོད་ ཡིག།" for item in items)
        scenario = os.environ["KANAVA_TEST_AGY_SCENARIO"]
        events = [{"event": "init", "init": {"model": "gemini-4-hydrogen-xhigh", "json_schema": schema,
            "permission_mode": "strict", "agent": "default" if scenario == "wrong_agent" else agent}}]
        review = {"items": [{"request_id": i["request_id"], "outcome": "pass", "findings": []} for i in items]}
        seen = Path(sys.argv[0]).with_name("first-review-attempt")
        if (items[0]["passage"] == 1 and scenario not in {"clean", "wrong_agent"}
                and (scenario not in {"retry", "soft_retry"} or not seen.exists())):
            seen.touch()
            info = {"name": "run_command", "parameters": {"CommandLine": "ls -la"}}
            step = {"step_index": 2, "step_type": "tool", "tool_name": "run_command", "tool_info": info}
            events.append({"event": "step_update", "step_update": {**step, "state": "ACTIVE"}})
            terminal = {**step, "state": "DONE"}
            if scenario == "executed":
                terminal["tool_info"] = {**info, "output": "some file"}
            elif scenario != "soft_retry" and scenario != "unverified":
                terminal["state"] = "ERROR"
                terminal["error"] = {"type": "TOOL_ERROR", "message":
                    'permission check failed for command "ls -la": user denied permission to run command:\\nls -la'}
            if scenario in {"soft_retry", "unverified"}:
                print('jetski: no output produced — a tool required the "command" permission '
                      'that headless mode cannot prompt for, so it was auto-denied.', file=sys.stderr)
            if scenario in {"retry", "soft_retry", "exhausted"}:
                review = None
            events.append({"event": "step_update", "step_update": terminal})
        if review is not None:
            events.append({"event": "step_update", "step_update": {"step_type": "finish", "state": "DONE"}})
        events.append({"event": "result", "result": {
            "status": "SUCCESS", "structured_output": review,
            "usage": {"input_tokens": 100, "output_tokens": 40, "thinking_tokens": 20, "cache_read_tokens": 10},
        }})
        for event in events:
            print(json.dumps(event))
        '''))
    agy.chmod(0o700)
    agy_home = tmp_path / "agy-home"
    monkeypatch.setenv("HOME", str(agy_home))
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("KANAVA_AI_REVIEW_TRANSPORT", "antigravity")
    monkeypatch.setenv("KANAVA_TEST_AGY_SCENARIO", scenario)
    monkeypatch.setenv("GEMINI_API_KEY", "must-not-reach-agy")
    monkeypatch.setenv("AGY_ADC_AUTH", "true")
    fixture.execute = signed_in
    worker.recover_review_transport()
    assert worker.detail(job_id)["job"]["state"] == "queued"
    assert worker.run_next()
    assert not list((agy_home / ".gemini" / "config" / "agents").iterdir())
    done = worker.detail(job_id)
    assert done["job"]["state"] == state, done
    step = next(step for step in done["steps"] if step["step_id"] == failed["step_id"])
    assert step["request_id"] == request_id
    with repo.connection() as db:
        assert repo.load(db, request_id, kind="model_request") == request
        execution = repo.load(db, step["attempt_ids"][-1], ExecutionRecord, "execution")
        assert execution.transport == "antigravity" and execution.context_verified == (state == "completed")
        assert execution.requested_model == "gemini-4-hydrogen"
        assert execution.effective_reasoning == ("xhigh" if state == "completed" else None)
        assert execution.token_usage.reasoning_output_tokens == 20
        assert len(step["attempt_ids"]) == attempts + 1  # The original Gemini API attempt is still retained.
        started = repo.document(db, db.execute("SELECT artifact_ref FROM events WHERE entity_id=? "
            "AND kind='execution.started' ORDER BY sequence DESC LIMIT 1", (request_id,)).fetchone()[0])
        definition = repo.content(db, started["antigravity_agent_ref"])
        agent = execution.command[execution.command.index("--agent") + 1]
        assert f"name: {agent}\n".encode() in definition
        finished = [repo.document(db, row[0]) for row in db.execute(
            "SELECT artifact_ref FROM events WHERE entity_id=? AND kind='execution.finished' ORDER BY sequence", (request_id,))]
        assert sum(bool(event.get("warnings")) for event in finished) == warnings
        if warnings:
            assert all(event["warnings"][0]["code"] == "TOOL_PERMISSION_DENIED" for event in finished if "warnings" in event)
        if state != "completed":
            assert finished[-1]["error"]["code"] == ("EXECUTION_FAILED" if state == "failed" else "CONTEXT_UNVERIFIED")
        if scenario == "denial_with_review":
            assert b"run_command" not in repo.content(db, execution.stdout_ref)
    edition = project["editions"][0]["translation_edition_id"]
    for segment in range(1, 5):
        passage = services.editor.state(edition, segment)
        assert passage["head"]
        if state == "completed" or (state == "failed" and segment > 2):
            review = passage["reviews"][-1]
            assert review["reviewer_id"] == "gemini-4-hydrogen" and review["outcome"] == "pass"
        else:
            assert not passage["reviews"]
    usage = ledger(repo, project["project"]["project_id"], 0, 10)["items"]
    assert execution.attempt_id in {item["id"] for item in usage if item["transport"] == "antigravity"}
