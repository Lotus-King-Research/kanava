import json
import os
import sys
import textwrap
import threading
import time

import pytest
from fastapi.testclient import TestClient
from test_pipeline import FixtureCli

from kanava.antigravity_review import AntigravityReview, failure_evidence, quota_error
from kanava.api import Services, create_app
from kanava.contracts import (
    ExecutionProfile,
    ExecutionRecord,
    GeminiReviewProfile,
    ProjectCreate,
    ReviewResponse,
)
from kanava.pipeline import JobCancellation, Pipeline
from kanava.token_usage import ledger


@pytest.fixture
def quota_cli(tmp_path, monkeypatch):
    script = tmp_path / "agy"
    script.write_text(
        "#!"
        + sys.executable
        + "\n"
        + textwrap.dedent('''\
        import json, os, sys, time
        from pathlib import Path

        marker = Path(os.environ["KANAVA_TEST_USAGE_STATE"])
        state = json.loads(marker.read_text())
        args = sys.argv
        if "-p" in args:
            assert args[args.index("-p") + 1] == "/usage"
            assert "--disable-slash-commands" not in args
            state["usage_calls"] += 1
            marker.write_text(json.dumps(state))
            print(json.dumps({"status": "SUCCESS", "num_turns": 0, "command": {"name": "usage", "data": {
                "groups": [{"name": "Gemini Models", "buckets": state["buckets"]}]}}}))
            raise SystemExit(0)
        state["review_calls"] += 1
        marker.write_text(json.dumps(state))
        if not state.get("successful"):
            result = {"status": "ERROR", "error": state.get("error", "Review unavailable")}
            if state.get("native_error"):
                result["conversation_id"] = "3c19bf01-b621-4954-b769-420b541db31b"
                transcript = (Path.home() / ".gemini" / "antigravity-cli" / "brain" / result["conversation_id"]
                              / ".system_generated" / "logs" / "transcript_full.jsonl")
                transcript.parent.mkdir(parents=True, exist_ok=True)
                transcript.write_text(json.dumps({"status": "INVALID", "error": state["native_error"],
                                                 "thinking": "Private reasoning must not be retained."}) + "\\n")
                if state.get('native_retry_loop'):
                    transcript.write_text(''.join(json.dumps({'type':'GENERIC','status':'INVALID',
                        'step_index':n,'error':state['native_error']})+'\\n' for n in (1,2)))
                    print(json.dumps({'event':'init','conversation_id':result['conversation_id']}),flush=True)
                    time.sleep(30)
            if state.get("large_stream"):
                print(json.dumps({"event": "step_update", "step_update": {"thinking": "x" * (1024 * 1024)}}))
            print(json.dumps({"event": "result", "result": result}))
            raise SystemExit(1)
        schema = json.loads(Path(args[args.index("--json-schema") + 1]).read_bytes())
        prompt = json.loads(json.loads(sys.stdin.readline())["message"]["content"])
        results = [{"request_id": item["request_id"], "outcome": "pass", "findings": []}
                   for item in prompt["context"]["items"]]
        print(json.dumps({"event": "init", "init": {"model": args[args.index("--model") + 1],
            "agent": args[args.index("--agent") + 1], "json_schema": schema, "permission_mode": "strict"}}))
        result = {"status": "SUCCESS", "structured_output": {"items": results}}
        if state.get("malformed_output"):
            results[0]["outcome"] = "not-a-verdict"
        if state.get("missing_output"):
            result = {"status": "SUCCESS", "conversation_id": "3c19bf01-b621-4954-b769-420b541db31b"}
            transcript = (Path.home() / ".gemini" / "antigravity-cli" / "brain" / result["conversation_id"]
                          / ".system_generated" / "logs" / "transcript_full.jsonl")
            transcript.parent.mkdir(parents=True, exist_ok=True)
            transcript.write_text(json.dumps({"type": "PLANNER_RESPONSE", "status": "DONE",
                "content": "Sensitive quotation: the input was <truncated " + str(state.get("truncated_bytes", 0)) + " bytes>",
                "thinking": "Private reasoning <truncated 99999999 bytes>"}) + "\\n")
        print(json.dumps({"event": "result", "result": result}))
        ''')  # noqa: E501
    )
    script.chmod(0o700)
    marker = tmp_path / "usage-state.json"
    reset = int(time.time()) + 300
    from datetime import UTC, datetime

    marker.write_text(
        json.dumps(
            {
                "review_calls": 0,
                "usage_calls": 0,
                "buckets": [
                    {
                        "window": "5h",
                        "remaining_fraction": 0,
                        "reset_time": datetime.fromtimestamp(reset, UTC).isoformat(),
                    }
                ],
            }
        )
    )
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("KANAVA_AI_REVIEW_TRANSPORT", "antigravity")
    monkeypatch.setenv("KANAVA_TEST_USAGE_STATE", str(marker))
    return marker, reset


@pytest.mark.parametrize("remaining", [0, 0.5])
def test_failed_review_checks_native_usage_and_only_waits_when_exhausted(
    tmp_path, quota_cli, remaining, failed_attempt_cleanup
):
    marker, reset = quota_cli
    data = json.loads(marker.read_text())
    data["buckets"][0]["remaining_fraction"] = remaining
    marker.write_text(json.dumps(data))
    services = Services(tmp_path / "library")
    failed = failed_attempt_cleanup(services.workspace.repo)
    review = AntigravityReview(services.workspace)
    profile = GeminiReviewProfile.from_execution(ExecutionProfile())
    result = review.execute("request-quota", {}, ReviewResponse, profile)
    assert result.execution.transport == "antigravity"
    assert result.error["code"] == ("RATE_LIMITED" if remaining == 0 else "EXECUTION_FAILED")
    if remaining == 0:
        assert result.error["retry_at"] == reset
        again = review.execute("request-quota-next", {}, ReviewResponse, profile)
        assert again.error == {key: value for key, value in result.error.items() if key != "diagnostics"}
        assert not again.execution.process_started
    calls = json.loads(marker.read_text())
    assert failed == [result.execution.attempt_id]
    assert (calls["review_calls"], calls["usage_calls"]) == (1, 1)
    with services.workspace.repo.connection() as db:
        status, _ = services.workspace.repo.setting(db, "global", "antigravity_usage", {})
        assert status["available"] and status["exhausted"] == (remaining == 0)
        assert status["buckets"] == calls["buckets"]
        if remaining == 0:
            assert quota_error({**status, "retry_at": time.time() - 1})["retry_at"] > time.time()


@pytest.mark.parametrize('truncated,code', [(0, 'REVIEW_OUTPUT_MISSING'), (378653, 'REVIEW_INPUT_TRUNCATED')])
def test_success_without_a_review_retains_input_truncation_signal(tmp_path, quota_cli, truncated, code):
    from kanava.batch_processing import BatchResponse, ReviewItem

    marker, _ = quota_cli
    state = json.loads(marker.read_text())
    state.update(successful=True, missing_output=True, truncated_bytes=truncated)
    state['buckets'][0]['remaining_fraction'] = 0.5
    marker.write_text(json.dumps(state))
    services = Services(tmp_path / 'library')
    result = AntigravityReview(services.workspace).execute(
        'request-missing-output',
        {'context': {'items': [{'request_id': 'item-1'}]}},
        BatchResponse[ReviewItem],
        GeminiReviewProfile.from_execution(ExecutionProfile()),
    )
    assert result.error['code'] == code
    assert not result.execution.context_verified
    with services.workspace.repo.connection() as db:
        assert services.workspace.repo.content(db, result.execution.stdout_ref) == b''
        evidence = services.workspace.repo.document(db, result.execution.stderr_ref)
    assert evidence.get('input_truncated_bytes', 0) == truncated
    assert 'Sensitive quotation' not in json.dumps(evidence)
    assert 'Private reasoning' not in json.dumps(evidence)
    assert json.loads(marker.read_text())['usage_calls'] == 1


def test_invalid_review_reports_exact_contract_paths(tmp_path, quota_cli):
    from kanava.batch_processing import BatchResponse, ReviewItem

    marker, _ = quota_cli
    state = json.loads(marker.read_text())
    state.update(successful=True, malformed_output=True)
    state['buckets'][0]['remaining_fraction'] = 0.5
    marker.write_text(json.dumps(state))
    result = AntigravityReview(Services(tmp_path / 'library').workspace).execute(
        'request-invalid-output',
        {'context': {'items': [{'request_id': 'item-1'}]}},
        BatchResponse[ReviewItem],
        GeminiReviewProfile.from_execution(ExecutionProfile()),
    )
    assert result.error['code'] == 'SCHEMA_INVALID'
    assert result.error['diagnostics'][0]['path'] == 'items.0.outcome'
    assert result.error['diagnostics'][0]['code'] == 'MODEL_RESPONSE_SCHEMA'


def test_review_quota_wait_is_visible_and_resumes_after_restart(tmp_path, monkeypatch, quota_cli):
    marker, reset = quota_cli
    app = create_app(tmp_path / "library", enable_workers=False)
    services = app.state.services
    worker = services.pipeline
    native_execute = worker.cli.execute
    fixture = FixtureCli(services)
    original = fixture.execute
    fixture.execute = lambda request, operation, *args, **kwargs: (
        native_execute if operation == "review" else original
    )(request, operation, *args, **kwargs)
    worker.cli = fixture
    project = services.projects.create(
        ProjectCreate(text="བོད་ ཡིག།\n\nབོད་ ཡིག།", processing={"mode": "batch", "batch_size": 2}), "quota-wait"
    )
    job = project["job_id"]
    assert worker.run_next()
    blocked = worker.detail(job)
    assert blocked["job"]["state"] == "blocked" and blocked["run"]["error"]["code"] == "RATE_LIMITED"
    assert json.loads(blocked["job"]["payload"])["review_retry_at"] == reset
    request = next(s["request_id"] for s in blocked["steps"] if s["operation"] == "review")
    client = TestClient(app, base_url="http://127.0.0.1:8743", headers={"X-Kanava-Client": "agent-cli"})
    usage = client.get("/api/settings/ai-review").json()["usage"]
    assert usage["retry_at"] == reset and usage["buckets"][0]["window"] == "5h"

    worker = Pipeline(services, fixture)
    worker.recover_review_quota()
    assert worker.detail(job)["job"]["state"] == "blocked"
    data = json.loads(marker.read_text())
    data["successful"] = True
    data["buckets"][0]["remaining_fraction"] = 1
    marker.write_text(json.dumps(data))
    with monkeypatch.context() as clock:
        clock.setattr("kanava.antigravity_review.time.time", lambda: reset + 1)
        worker.recover_review_quota()
        assert worker.detail(job)["job"]["state"] == "queued"
        assert "review_retry_at" not in json.loads(worker.detail(job)["job"]["payload"])
        assert worker.run_next()
    done = worker.detail(job)
    assert done["job"]["state"] == "completed"
    step = next(s for s in done["steps"] if s["operation"] == "review")
    assert step["request_id"] == request and len(step["attempt_ids"]) == 2
    calls = json.loads(marker.read_text())
    assert (calls["review_calls"], calls["usage_calls"]) == (2, 2)


def test_malformed_usage_keeps_the_original_review_failure(tmp_path, quota_cli):
    marker, _ = quota_cli
    data = json.loads(marker.read_text())
    data["buckets"][0]["reset_time"] = None
    marker.write_text(json.dumps(data))
    services = Services(tmp_path / "library")
    result = AntigravityReview(services.workspace).execute(
        "request-malformed", {}, ReviewResponse, GeminiReviewProfile.from_execution(ExecutionProfile())
    )
    assert result.error["code"] == "EXECUTION_FAILED"
    with services.workspace.repo.connection() as db:
        finished = services.workspace.repo.document(
            db,
            db.execute(
                "SELECT artifact_ref FROM events WHERE entity_id='request-malformed' AND "
                "kind='execution.finished'"
            ).fetchone()[0],
        )
        assert finished["error"]["code"] == "EXECUTION_FAILED"


@pytest.mark.parametrize("large_stream", [False, True])
@pytest.mark.parametrize("remaining", [0, 0.5])
def test_native_review_errors_are_retained_when_the_stream_omits_the_reason(
    tmp_path, quota_cli, large_stream, remaining
):
    marker, _ = quota_cli
    data = json.loads(marker.read_text())
    data.update(
        error="",
        native_error="invalid arguments:\n- at '/findings/0/target_spans/0': got array, want object",
        large_stream=large_stream,
    )
    data["buckets"][0]["remaining_fraction"] = remaining
    marker.write_text(json.dumps(data))
    services = Services(tmp_path / "library")
    result = AntigravityReview(services.workspace).execute(
        "request-native-error", {}, ReviewResponse, GeminiReviewProfile.from_execution(ExecutionProfile())
    )
    assert result.error["code"] == ("RATE_LIMITED" if remaining == 0 else "SCHEMA_INVALID")
    assert result.error["diagnostics"][0]["message"] == data["native_error"]
    with services.workspace.repo.connection() as db:
        evidence = services.workspace.repo.document(db, result.execution.stderr_ref)
        assert evidence["provider_errors"] == [data["native_error"]]
        assert evidence["conversation_id"] == "3c19bf01-b621-4954-b769-420b541db31b"
        assert "Private reasoning" not in json.dumps(evidence)
        event = services.workspace.repo.document(
            db,
            db.execute(
                "SELECT artifact_ref FROM events WHERE entity_id='request-native-error' AND "
                "kind='execution.finished'"
            ).fetchone()[0],
        )
        assert event["error"] == result.error


def test_repeated_long_provider_errors_do_not_displace_distinct_errors(tmp_path):
    messages = ["A distinct failure", *("x" * 3000 for _ in range(5))]
    (tmp_path / "stdout.jsonl").write_text(
        "\n".join(
            json.dumps({"event": "result", "result": {"status": "ERROR", "error": message}})
            for message in messages
        )
    )
    assert failure_evidence(tmp_path, {"HOME": str(tmp_path)}, 1)["provider_errors"] == [
        messages[0],
        "x" * 2048,
    ]


def test_repeated_native_schema_rejection_fails_before_the_execution_deadline(tmp_path, quota_cli):
    marker, _ = quota_cli
    state = json.loads(marker.read_text())
    state.update(
        native_retry_loop=True,
        native_error="invalid arguments:\n- at '/items/0/findings/0': got null, want object",
    )
    state['buckets'][0]['remaining_fraction'] = 0.5
    marker.write_text(json.dumps(state))
    services = Services(tmp_path / 'library')
    started = time.monotonic()
    result = AntigravityReview(services.workspace).execute(
        'repeated-completion', {}, ReviewResponse, GeminiReviewProfile.from_execution(ExecutionProfile())
    )
    assert time.monotonic() - started < 10
    assert result.error['code'] == 'SCHEMA_INVALID'
    assert result.error['diagnostics'][0]['message'] == state['native_error']
    assert not result.execution.context_verified and result.value is None
    with services.workspace.repo.connection() as db:
        evidence = services.workspace.repo.document(db, result.execution.stderr_ref)
    assert evidence['repeated_schema_rejections'] == 2
    assert 'Private reasoning' not in json.dumps(evidence)
    assert json.loads(marker.read_text())['usage_calls'] == 1


def test_duplicate_native_step_updates_do_not_count_as_repeated_rejections(tmp_path):
    cid = '3c19bf01-b621-4954-b769-420b541db31b'
    (tmp_path / 'stdout.jsonl').write_text(json.dumps({'event': 'init', 'conversation_id': cid}) + '\n')
    log = tmp_path / '.gemini/antigravity-cli/brain' / cid / '.system_generated/logs/transcript_full.jsonl'
    log.parent.mkdir(parents=True)
    error = {
        'type': 'GENERIC',
        'status': 'INVALID',
        'step_index': 1,
        'error': "invalid arguments:\n- at '/items': got null, want array",
    }
    log.write_text(
        ''.join(
            json.dumps(x) + '\n'
            for x in (
                error,
                error,
                {**error, 'step_index': 2, 'error': "invalid arguments:\n- at '/outcome': invalid value"},
            )
        )
    )
    assert failure_evidence(tmp_path, {'HOME': str(tmp_path)}, None)['repeated_schema_rejections'] == 1


def test_cancel_during_usage_refresh_never_starts_a_review(tmp_path, monkeypatch, quota_cli):
    marker, _ = quota_cli
    services = Services(tmp_path / "library")
    repo = services.workspace.repo
    with repo.transaction() as db:
        repo.save_setting(db, "global", "antigravity_usage", {"exhausted": True, "retry_at": 0}, 0)
    cancelled = threading.Event()
    monkeypatch.setattr("kanava.antigravity_review.usage_status", lambda *args: cancelled.set())
    result = AntigravityReview(services.workspace).execute(
        "request-cancelled",
        {},
        ReviewResponse,
        GeminiReviewProfile.from_execution(ExecutionProfile()),
        cancelled,
    )
    assert result.error["code"] == "EXECUTION_CANCELLED" and not result.execution.process_started
    assert json.loads(marker.read_text())["review_calls"] == 0


@pytest.mark.parametrize("crash", [False, True])
def test_review_wait_survives_a_crossed_deadline_or_interrupted_checkpoint(
    tmp_path, monkeypatch, quota_cli, crash
):
    marker, _ = quota_cli
    services = Services(tmp_path / "library")
    worker = services.pipeline
    native_execute = worker.cli.execute
    fixture = FixtureCli(services)
    original = fixture.execute

    def execute(request, operation, *args, **kwargs):
        if operation != "review":
            return original(request, operation, *args, **kwargs)
        result = native_execute(request, operation, *args, **kwargs)
        if crash:
            raise SystemExit("Worker interrupted after committing execution.finished.")
        result.error["retry_at"] = time.time() - 1
        return result

    fixture.execute = execute
    worker.cli = fixture
    project = services.projects.create(ProjectCreate(text="བོད་ ཡིག།"), "interrupted-quota")
    job = project["job_id"]
    if crash:
        with pytest.raises(SystemExit):
            worker.run_next()
        assert "review_retry_at" not in json.loads(worker.detail(job)["job"]["payload"])
        worker = Pipeline(services, fixture)
        worker.recover_jobs()

        def no_wait(*args):
            raise AssertionError("A retained quota wait must release the worker.")

        monkeypatch.setattr(JobCancellation, "wait", no_wait)
    assert worker.run_next()
    blocked = worker.detail(job)
    assert blocked["job"]["state"] == "blocked" and blocked["run"]["error"]["code"] == "RATE_LIMITED"
    assert "review_retry_at" in json.loads(blocked["job"]["payload"])
    assert json.loads(marker.read_text())["review_calls"] == 1
    if not crash:
        worker.recover_review_quota()
        assert worker.detail(job)["job"]["state"] == "queued"
    else:
        fixture.execute = original
        other = services.projects.create(ProjectCreate(text="བོད་ ཡིག།"), "unrelated")
        assert worker.run_next()
        assert worker.detail(other["job_id"])["job"]["state"] == "completed"


@pytest.mark.parametrize(
    ("scenario", "state", "attempts", "warnings"),
    [
        ("clean", "completed", 1, 0),
        ("denial_with_review", "completed", 1, 1),
        ("retry", "completed", 2, 1),
        ("soft_retry", "completed", 2, 1),
        ("exhausted", "failed", 3, 3),
        ("executed", "blocked", 1, 0),
        ("unverified", "blocked", 1, 0),
        ("wrong_agent", "blocked", 1, 0),
    ],
)
def test_retained_review_batch_switches_to_signed_in_cli(
    tmp_path, monkeypatch, scenario, state, attempts, warnings
):
    services = Services(tmp_path / "library")
    repo = services.workspace.repo
    worker = services.pipeline
    project = services.projects.create(
        ProjectCreate(text="\n\n".join(["བོད་ ཡིག།"] * 4), processing={"mode": "batch", "batch_size": 2}),
        "agy-fixture",
    )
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
    agy.write_text(
        "#!"
        + sys.executable
        + "\n"
        + textwrap.dedent('''\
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
        assert 'target_spans entry must be an object such as {"start": 0, "end": 4}' in definition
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
        ''')  # noqa: E501
    )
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
        started = repo.document(
            db,
            db.execute(
                "SELECT artifact_ref FROM events WHERE entity_id=? "
                "AND kind='execution.started' ORDER BY sequence DESC LIMIT 1",
                (request_id,),
            ).fetchone()[0],
        )
        definition = repo.content(db, started["antigravity_agent_ref"])
        agent = execution.command[execution.command.index("--agent") + 1]
        assert f"name: {agent}\n".encode() in definition
        finished = [
            repo.document(db, row[0])
            for row in db.execute(
                (
                    "SELECT artifact_ref FROM events WHERE entity_id=? AND kind='execution.finished' ORDER "
                    "BY sequence"
                ),
                (request_id,),
            )
        ]
        assert sum(bool(event.get("warnings")) for event in finished) == warnings
        if warnings:
            assert all(
                event["warnings"][0]["code"] == "TOOL_PERMISSION_DENIED"
                for event in finished
                if "warnings" in event
            )
        if state != "completed":
            assert finished[-1]["error"]["code"] == (
                "EXECUTION_FAILED" if state == "failed" else "CONTEXT_UNVERIFIED"
            )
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
