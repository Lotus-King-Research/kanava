"""Claude Code subscription transport for catalog-assigned work."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import get_args

from .cli import TEXT_ONLY_INSTRUCTIONS, Result
from .contracts import ExecutionRecord, Reasoning, model_allowed, require_model
from .errors import KanavaError, fail
from .integrity import digest, json_bytes
from .model_catalog import Choice
from .storage import identity, now
from .token_usage import reported_usage


def environment(repo):
    env = dict(os.environ)
    # Use the service's own Claude login. Never silently switch billing or providers.
    for key in list(env):
        if key.startswith(("ANTHROPIC_", "CLAUDE_CODE_USE_")) or key == "CLAUDE_CODE_OAUTH_TOKEN":
            env.pop(key)
    if root := getattr(repo, "hosted_server_root", None):
        env["CLAUDE_CONFIG_DIR"] = str(root / "claude")
    env["DISABLE_AUTOUPDATER"] = "1"
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    return env


def connected(repo):
    try:
        result = subprocess.run(
            ["claude", "auth", "status", "--json"],
            env=environment(repo),
            capture_output=True,
            timeout=10,
            check=True,
        )
        status = json.loads(result.stdout)
        return status.get("loggedIn") is True and status.get("authMethod") == "claude.ai"
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return False


def models(repo):
    # Claude Code publishes its signed-in catalog locally, including per-model limits.
    directory = Path(environment(repo).get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
    try:
        latest = max((directory / "cache/model-catalog").glob("*.json"), key=lambda p: p.stat().st_mtime)
        entries = json.loads(latest.read_text())["catalog"]["config"]["models"]
        return {m["id"]: m["runtime"] for m in entries if m.get("runtime") and model_allowed("claude", m["id"])}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        fail(
            "MODEL_UNAVAILABLE",
            "Open Claude Code once to populate its model catalog, then refresh Models.",
            409,
        )


def choices(repo):
    for model, runtime in models(repo).items():
        for effort in runtime.get("effort_levels", []):
            if effort in get_args(Reasoning):
                yield Choice(provider="claude", model=model, reasoning=effort)


def preflight(repo, profile):
    if not profile.enabled:
        fail("EXECUTION_DISABLED", "AI processing is paused in Kanava settings.", 409)
    if not connected(repo):
        fail(
            "AUTHENTICATION_REQUIRED",
            "Sign in to Claude Code on the Kanava host before using a Claude slot.",
            409,
        )
    runtime = models(repo).get(profile.model, {})
    window = runtime.get("max_input_tokens")
    if (
        not isinstance(window, int)
        or window <= 0
        or profile.reasoning not in runtime.get("effort_levels", [])
    ):
        fail(
            "MODEL_UNAVAILABLE",
            "Claude Code does not offer this model and effort. Refresh Settings → Models.",
            409,
        )
    return {
        "schema_version": 1,
        "executable": "claude",
        "authentication": "Claude Code",
        "requested_model": profile.model,
        "requested_reasoning": profile.reasoning,
        "context_window": window,
        "effective_context_window": window,
        "model_metadata": runtime,
        "model_metadata_ref": digest(json_bytes(runtime)),
        "checked_at": now(),
    }


def response(stdout, profile, output_model):
    try:
        events = [json.loads(line) for line in stdout.splitlines() if line.strip()]
        starts = [e for e in events if e.get("type") == "system" and e.get("subtype") == "init"]
        messages = [e["message"] for e in events if e.get("type") == "assistant"]
        results = [e for e in events if e.get("type") == "result"]
        if (
            len(starts) != 1
            or starts[0].get("model") != profile.model
            or len(results) != 1
            or any(e.get("subtype") == "compact_boundary" for e in events)
            or not messages
            or any(m.get("model") != profile.model for m in messages)
            or any(b["type"] == "tool_use" for m in messages for b in m["content"])
        ):
            fail("CONTEXT_UNVERIFIED", "Claude did not confirm a single model and intact text-only context.")
        result = results[0]
        if result.get("is_error") or result.get("subtype") != "success":
            fail("EXECUTION_FAILED", "Claude did not complete the request.")
        if set(result.get("modelUsage", {})) != {profile.model}:
            fail("CONTEXT_UNVERIFIED", "Claude reported an unexpected model.")
        return output_model.model_validate_json(result["result"]), result.get("usage", {})
    except (ValueError, TypeError, AttributeError, KeyError):
        fail("SCHEMA_INVALID", "Claude did not return a valid response for this operation.")


def usage(receipt):
    inputs = [
        receipt.get(k, 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    ]
    if "input_tokens" not in receipt or not all(type(n) is int and n >= 0 for n in inputs):
        return None
    return reported_usage(
        {
            "input_tokens": sum(inputs),
            "output_tokens": receipt.get("output_tokens"),
            "cached_input_tokens": inputs[1],
            "cache_write_input_tokens": inputs[2],
        }
    )


def execute(cli, request_id, operation, prompt, output_model, profile, cancel, checked):
    require_model("claude", profile.model)
    repo = cli.r
    checked = checked or cli.preflight(profile)
    schema = output_model.model_json_schema()
    wire = json_bytes({"task": prompt, "response_schema": schema})
    cli.budget(json_bytes(prompt), json_bytes(schema), checked, profile)
    command = [
        "claude",
        "-p",
        "--safe-mode",
        "--strict-mcp-config",
        "--tools",
        "",
        "--permission-mode",
        "dontAsk",
        "--no-session-persistence",
        "--output-format",
        "stream-json",
        "--verbose",
        "--model",
        profile.model,
        "--effort",
        profile.reasoning,
        "--system-prompt",
        TEXT_ONLY_INSTRUCTIONS
        + "Return only the JSON object matching response_schema. No Markdown or tools.",
    ]
    attempt, started = identity("attempt_"), now()
    root = (repo.directory / "runtime" / attempt).resolve()
    with repo.transaction() as db:
        refs = {
            "profile_ref": repo.artifact(db, profile),
            "prompt_ref": repo.artifact(db, wire, "application/json", share=True),
            "response_schema_ref": repo.artifact(db, json_bytes(schema), "application/schema+json"),
        }
        cli.w.audit(
            db,
            request_id,
            "execution.started",
            {
                **refs,
                "attempt_id": attempt,
                "operation": operation,
                "started_at": started,
                "preflight_ref": repo.artifact(db, checked),
            },
        )
    value = error = code = None
    receipt = {}
    launched = False
    try:
        root.mkdir(parents=True, mode=0o700)
        spec = root / "command.json"
        spec.write_bytes(json_bytes({"command": command, "parent_pid": os.getpid()}))
        (root / "prompt.json").write_bytes(wire)
        with (
            (root / "prompt.json").open("rb") as inp,
            (root / "stdout.jsonl").open("wb") as out,
            (root / "stderr.txt").open("wb") as err,
        ):
            process = subprocess.Popen(
                [sys.executable, str(Path(__file__).with_name("cli_host.py")), str(spec)],
                cwd=root,
                env=environment(repo),
                stdin=inp,
                stdout=out,
                stderr=err,
                start_new_session=True,
            )
            launched = True
            try:
                deadline = time.monotonic() + profile.timeout_seconds
                while process.poll() is None:
                    if cancel and cancel.is_set():
                        fail("EXECUTION_CANCELLED", "The Claude request was cancelled.")
                    if time.monotonic() >= deadline:
                        fail("EXECUTION_TIMEOUT", "Claude exceeded its configured time limit.")
                    time.sleep(0.1)
                code = process.returncode
            finally:
                cli.stop(process)
        if code:
            fail("EXECUTION_FAILED", "Claude Code did not complete the request. Check the retained attempt.")
        value, receipt = response((root / "stdout.jsonl").read_bytes(), profile, output_model)
    except KanavaError as exc:
        error = exc.payload()
    except OSError:
        error = {"code": "EXECUTION_FAILED", "message": "Could not run Claude Code."}

    status = (
        "completed"
        if value is not None
        else "cancelled"
        if error["code"] == "EXECUTION_CANCELLED"
        else "failed"
    )
    with repo.transaction() as db:

        def retain(name, media):
            path = root / name
            return repo.artifact(db, path.read_bytes() if path.exists() else b"", media)

        record = ExecutionRecord(
            attempt_id=attempt,
            request_id=request_id,
            operation=operation,
            transport="claude",
            execution_profile_ref=refs["profile_ref"],
            prompt_ref=refs["prompt_ref"],
            response_schema_ref=refs["response_schema_ref"],
            stdout_ref=retain("stdout.jsonl", "application/x-ndjson"),
            stderr_ref=retain("stderr.txt", "text/plain"),
            response_ref=repo.artifact(db, value) if value is not None else None,
            command=command,
            requested_model=profile.model,
            requested_reasoning=profile.reasoning,
            effective_model=profile.model if value is not None else None,
            effective_reasoning=None,
            context_verified=value is not None,
            context_evidence="Claude confirmed the requested model without tools or compaction."
            if value is not None
            else "Claude completion was not verified.",
            token_usage=usage(receipt),
            process_started=launched,
            exit_code=code,
            status=status,
            started_at=started,
            completed_at=now(),
        )
        repo.record(db, attempt, "execution", record)
        cli.w.audit(
            db, request_id, "execution.finished", {"attempt_id": attempt, "status": status, "error": error}
        )
    shutil.rmtree(root, ignore_errors=True)
    return Result(record, value, error)
