import os
import sys
import textwrap

from test_pipeline import FixtureCli

from kanava.api import Services
from kanava.contracts import ExecutionRecord, ProjectCreate
from kanava.token_usage import ledger


def test_retained_review_batch_switches_to_signed_in_cli(tmp_path, monkeypatch):
    services = Services(tmp_path / "library")
    repo = services.workspace.repo
    worker = services.pipeline
    project = services.projects.create(ProjectCreate(
        text="བོད་ ཡིག།\n\nབོད་ ཡིག།", processing={"mode": "batch", "batch_size": 2}), "agy-fixture")
    fixture = FixtureCli(services)
    fixture.fail_operation = "review"
    default = fixture.execute

    def api_quota(request_id, operation, prompt, model, profile, **kwargs):
        result = default(request_id, operation, prompt, model, profile, **kwargs)
        if operation == "review":
            result.error["message"] = "Gemini API review quota is exhausted."
        return result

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
        assert not {"GEMINI_API_KEY", "GOOGLE_API_KEY", "AGY_ADC_AUTH"} & os.environ.keys()
        assert json.loads(args[args.index("--settings") + 1])["toolPermission"] == "strict"
        message = json.loads(sys.stdin.readline())
        assert not sys.stdin.read()
        items = json.loads(message["message"]["content"])["context"]["items"]
        assert len(items) == 2 and all(item["source"] == "བོད་ ཡིག།" for item in items)
        events = [
            {"event": "init", "init": {"model": "gemini-4-hydrogen-xhigh", "json_schema": schema, "permission_mode": "strict"}},
            {"event": "result", "result": {
                "status": "SUCCESS",
                "structured_output": {"items": [{"request_id": i["request_id"], "outcome": "pass", "findings": []} for i in items]},
                "usage": {"input_tokens": 100, "output_tokens": 40, "thinking_tokens": 20, "cache_read_tokens": 10},
            }},
        ]
        for event in events:
            print(json.dumps(event))
        '''))
    agy.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("KANAVA_AI_REVIEW_TRANSPORT", "antigravity")
    monkeypatch.setenv("GEMINI_API_KEY", "must-not-reach-agy")
    monkeypatch.setenv("AGY_ADC_AUTH", "true")
    fixture.execute = native_execute
    worker.recover_review_transport()
    assert worker.detail(job_id)["job"]["state"] == "queued"
    assert worker.run_next()
    done = worker.detail(job_id)
    assert done["job"]["state"] == "completed", done
    step = next(step for step in done["steps"] if step["step_id"] == failed["step_id"])
    assert step["request_id"] == request_id
    with repo.connection() as db:
        assert repo.load(db, request_id, kind="model_request") == request
        execution = repo.load(db, step["attempt_ids"][-1], ExecutionRecord, "execution")
        assert execution.transport == "antigravity" and execution.context_verified
        assert execution.requested_model == "gemini-4-hydrogen" and execution.effective_reasoning == "xhigh"
        assert execution.token_usage.reasoning_output_tokens == 20
    edition = project["editions"][0]["translation_edition_id"]
    for segment in (1, 2):
        review = services.editor.state(edition, segment)["reviews"][-1]
        assert review["reviewer_id"] == "gemini-4-hydrogen" and review["outcome"] == "pass"
    usage = ledger(repo, project["project"]["project_id"], 0, 10)["items"]
    assert [item["id"] for item in usage if item["transport"] == "antigravity"] == [execution.attempt_id]
