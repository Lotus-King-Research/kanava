"""Claude Code subscription transport for catalog-assigned work."""

import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import get_args

from . import providers
from .cli import TEXT_ONLY_INSTRUCTIONS, Cli
from .contracts import Reasoning, model_allowed, require_model
from .errors import KanavaError, fail
from .execution import ExecutionAttempt
from .integrity import digest, json_bytes
from .model_catalog import Choice
from .storage import now
from .token_usage import reported_usage

SIGN_IN_REQUIRED = "Connect Claude in Settings › Connections. This work continues once it is connected."
# Work stopped by an earlier release still says it so.
SIGN_IN_ERRORS = (
    SIGN_IN_REQUIRED,
    "Sign in to Claude Code on the Kanava host before using a Claude slot.",
)
CATALOG_SECONDS = 20


def environment(repo):
    return providers.environment(repo, "claude")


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


def _catalogs(repo):
    directory = Path(environment(repo).get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
    files = (directory / "cache/model-catalog").glob("*.json")
    # The command-line tool's own lists come first: the desktop app keeps its own beside them.
    return sorted(files, key=lambda p: (p.name.endswith("-cc.json"), p.stat().st_mtime), reverse=True)


def update_catalog(repo):
    """Have Claude Code fetch its signed-in model list, by starting it without asking it anything. An old list
    that could not be renewed is an error, never passed off as the current one."""

    def newest():
        for path in _catalogs(repo):
            try:
                kept = json.loads(path.read_text())
                return kept["fetchedAt"], kept["staleAt"]
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return None, 0

    fetched, stale = newest()
    if isinstance(stale, (int, float)) and stale / 1000 > time.time():
        return
    env = environment(repo)
    # The list is not fetched under the setting that keeps Kanava's own requests to themselves.
    env.pop("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", None)
    with tempfile.TemporaryDirectory(prefix="kanava-models-") as cwd:
        process = subprocess.Popen(
            [
                "claude",
                "-p",
                "--safe-mode",
                "--strict-mcp-config",
                "--tools",
                "",
                "--no-session-persistence",
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--verbose",
            ],
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            start = {"type": "control_request", "request_id": "models", "request": {"subtype": "initialize"}}
            with suppress(BrokenPipeError):
                process.stdin.write(json_bytes(start) + b"\n")
                process.stdin.flush()
            deadline = time.monotonic() + CATALOG_SECONDS
            while process.poll() is None and time.monotonic() < deadline and newest()[0] == fetched:
                time.sleep(0.1)
        finally:
            with suppress(BrokenPipeError):
                process.stdin.close()
            Cli.stop(process)
    if newest()[0] == fetched:
        raise ValueError("Claude Code did not renew its model list")


def models(repo):
    # Claude Code publishes its signed-in catalog locally, including per-model limits.
    for path in _catalogs(repo):
        try:
            entries = json.loads(path.read_text())["catalog"]["config"]["models"]
            return {
                m["id"]: m["runtime"]
                for m in entries
                if m.get("runtime") and model_allowed("claude", m["id"])
            }
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    fail("MODEL_UNAVAILABLE", "Claude has not listed its models. Refresh them in Settings › Models.", 409)


def choices(repo):
    for model, runtime in models(repo).items():
        for effort in runtime.get("effort_levels", []):
            if effort in get_args(Reasoning):
                yield Choice(provider="claude", model=model, reasoning=effort)


def preflight(repo, profile):
    if not profile.enabled:
        fail("EXECUTION_DISABLED", "AI processing is paused in Kanava settings.")
    if not connected(repo):
        fail("AUTHENTICATION_REQUIRED", SIGN_IN_REQUIRED)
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
    attempt = ExecutionAttempt(cli.w, request_id, operation, profile, transport="claude")
    root = attempt.directory.resolve()
    stdout_path, stderr_path = root / "stdout.jsonl", root / "stderr.txt"
    with repo.transaction() as db:
        attempt.start(
            db,
            wire,
            json_bytes(schema),
            schema_media_type="application/schema+json",
            preflight_ref=repo.artifact(db, checked),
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
            stdout_path.open("wb") as out,
            stderr_path.open("wb") as err,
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
        value, receipt = response(stdout_path.read_bytes(), profile, output_model)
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
    return attempt.finish(
        value,
        error,
        status=status,
        stdout=stdout_path.read_bytes() if stdout_path.exists() else b"",
        stderr=stderr_path.read_bytes() if stderr_path.exists() else b"",
        command=command,
        effective_model=profile.model if value is not None else None,
        context_evidence=(
            "Claude confirmed the requested model without tools or compaction."
            if value is not None
            else "Claude completion was not verified."
        ),
        token_usage=usage(receipt),
        process_started=launched,
        exit_code=code,
        scratch=root,
    )
