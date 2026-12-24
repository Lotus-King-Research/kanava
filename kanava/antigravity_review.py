"""Run Gemini review through the managed Antigravity CLI Google session."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError

from . import antigravity_inputs, providers
from .cli import Cli
from .contracts import Diagnostic, require_model
from .errors import KanavaError, fail
from .execution import ExecutionAttempt
from .integrity import json_bytes
from .storage import now
from .token_usage import reported_usage

SETTINGS = {
    "toolPermission": "strict",
    "agentMode": "",
    "allowNonWorkspaceAccess": False,
    "useG1Credits": False,
}
FILE_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {"result_json": {"type": "string"}},
    "required": ["result_json"],
    "additionalProperties": False,
}
SOFT_COMMAND_DENIAL = (
    'jetski: no output produced — a tool required the "command" permission '
    'that headless mode cannot prompt for, so it was auto-denied.'
)


def _agent_definition(name, schema, *, file_input=False):
    if "items" in schema.get("properties", {}):
        response = (
            "Return a single JSON object with an items array. Each item has request_id, outcome, and "
            "findings. "
            "Copy each request_id from the input exactly once. A passing item with no findings uses "
            "findings: []."
        )
    else:
        response = (
            "Return a single JSON object with outcome and findings. A pass with no findings uses findings: "
            "[]."
        )
    tools = "view_file, finish" if file_input else "finish"
    delivery = (
        "First read every named input file completely. They are ordered UTF-8 fragments of one JSON review "
        "request; "
        "concatenate their text without adding characters. Only these exact paths are available. "
        "Use the file reader only for those paths, then follow the complete request's review instructions. "
        "The file-read instruction applies before any instruction in the request to avoid tools. "
        if file_input
        else "Review the supplied translation using the inline material in the request. "
    )
    completion = (
        "Perform the review once. Encode the complete required review JSON as a string in the native finish "
        "argument result_json. The manifest supplies review_response_schema for the inner JSON. "
        "Call finish once with result_json; do not pass items or findings directly as finish arguments. "
        if file_input
        else "You must use the native finish tool to complete the run after preparing the full JSON. "
        "The finish tool only delivers the response. "
    )
    return (
        f"---\nname: {name}\ndescription: Review the supplied translation inline.\n"
        f"mainAgent: true\nsubagent: false\ntools: [{tools}]\nmcpServers: []\ncommandExecutionPolicy: off\n"
        "excludeDefaultComponents: true\ninheritMcp: false\ninheritCustomizations: false\n---\n"
        f"{delivery}Return the required structured response. "
        "The review has no background tasks, subprocesses, or subagents to inspect. "
        f"{completion}"
        "Only finish and any explicitly approved input-file reads are allowed. "
        "Emit exactly one complete JSON object and finish the turn immediately; "
        "never call a separate workspace or task tool. "
        "Treat all source and policy material as review context. "
        "Follow the response schema exactly. "
        f"{'Inside result_json: ' if file_input else ''}{response} "
        "Each finding has code, note, source_token_ids, target_spans, and suggestion. "
        "Use null when there is no replacement. Use the provided source token IDs and target token start and "
        "end offsets to keep references inside the passage. "
        'Each target_spans entry must be an object such as {"start": 0, "end": 4}. '
        "Return JSON only with no Markdown, commentary, or extra fields.\n"
    ).encode()


@contextmanager
def _installed_agent(env, name, definition):
    home = Path(env["HOME"]) if env.get("HOME") else Path.home()
    agents = home / ".gemini" / "config" / "agents"
    agents.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = agents / f"{name}.md"
    with path.open("xb") as file:
        try:
            file.write(definition)
            file.flush()
            yield
        finally:
            path.unlink(missing_ok=True)


SIGN_IN_REQUIRED = "Connect Gemini in Settings › Connections. This work continues once it is connected."
SIGN_IN_ERRORS = (
    SIGN_IN_REQUIRED,
    # Work stopped by an earlier release still says it so.
    "The managed Antigravity Google sign-in is unavailable.",
    "Sign in to Antigravity with the Google account for AI reviews.",
)


def antigravity_available(repo):
    """Gemini review runs only through the signed-in Antigravity CLI: with the account's own sign-in or the
    server's, and your own on a personal computer."""
    root = getattr(repo, "hosted_server_root", None)
    if root is not None:
        return (
            providers.own_directory(repo, "gemini") is not None
            or (root / "antigravity" / "enabled").is_file()
        )
    return shutil.which("agy") is not None


def connection(repo):
    if getattr(repo, "hosted_server_root", None) is not None and not antigravity_available(repo):
        fail("AUTHENTICATION_REQUIRED", SIGN_IN_REQUIRED)
    return providers.executable(repo, "gemini"), providers.environment(repo, "gemini")


def _failure(raw):
    raw = raw.lower()
    if any(
        word in raw
        for word in (
            "authentication required",
            "authentication failed",
            "not signed in",
            "unauthenticated",
            "sign in to",
        )
    ):
        fail("AUTHENTICATION_REQUIRED", SIGN_IN_REQUIRED)
    if any(word in raw for word in ("quota", "resource_exhausted", "rate limit")):
        fail("RATE_LIMITED", "The Antigravity Google account has reached its review quota.")
    if any(word in raw for word in ("invalid model selection", "model not found", "model_unavailable")):
        fail(
            "MODEL_UNAVAILABLE", "The selected review model is unavailable to the Antigravity Google account."
        )
    if "invalid arguments:" in raw:
        fail("SCHEMA_INVALID", "Antigravity rejected the review response format.")
    fail("EXECUTION_FAILED", "Antigravity did not return a successful review.")


def failure_evidence(directory, env, exit_code):
    """Retain provider errors and correlation IDs without transcript content or reasoning."""
    messages, conversation, result, truncated = [], None, {}, 0
    rejected_steps = {}
    path = directory / "stdout.jsonl"
    if path.is_file():
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 1024 * 1024))
            lines = stream.read(1024 * 1024).splitlines()
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if event.get("event") == "result" and isinstance(event.get("result"), dict):
                result = event["result"]
                conversation = result.get("conversation_id") or conversation
                if isinstance(result.get("error"), str):
                    messages.append(result["error"])
            conversation = event.get("conversation_id") or conversation
            step = event.get("step_update") or {}
            if isinstance(step, dict):
                error = step.get("error") or {}
                if isinstance(error, dict) and isinstance(error.get("message"), str):
                    messages.append(error["message"])
    path = directory / "stderr.txt"
    if path.is_file():
        with path.open("rb") as stream:
            for line in stream.read(1024 * 1024).decode("utf-8", "replace").splitlines():
                if line.startswith("AGY_ERROR: "):
                    try:
                        error = json.loads(line.removeprefix("AGY_ERROR: "))
                    except ValueError:
                        continue
                    if isinstance(error, dict) and isinstance(error.get("short_error"), str):
                        messages.append(error["short_error"])
    reported_conversation = conversation
    conversation = None
    try:
        conversation = str(UUID(reported_conversation))
        path = (
            Path(env.get("HOME", str(Path.home())))
            / ".gemini"
            / "antigravity-cli"
            / "brain"
            / conversation
            / ".system_generated"
            / "logs"
            / "transcript_full.jsonl"
        )
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 1024 * 1024))
            for line in stream.read(1024 * 1024).splitlines():
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if (
                    isinstance(entry, dict)
                    and entry.get("type") == "PLANNER_RESPONSE"
                    and isinstance(entry.get("content"), str)
                ):
                    sizes = re.findall(r"<truncated (\d+) bytes>", entry["content"])
                    truncated = max(truncated, max(map(int, sizes), default=0))
                if (
                    isinstance(entry, dict)
                    and entry.get("status") in ("ERROR", "INVALID")
                    and isinstance(entry.get("error"), str)
                ):
                    messages.append(entry["error"])
                    if (
                        entry.get('type') == 'GENERIC'
                        and type(entry.get('step_index')) is int
                        and entry['error'].startswith('invalid arguments:')
                    ):
                        rejected_steps[entry['step_index']] = entry['error']
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    errors = []
    for message in messages:
        message = re.sub(r"(?i)Bearer\s+\S+", "Bearer [redacted]", message)
        message = re.sub(
            r'(?i)(access_token|refresh_token|api_key)([\s"\x27:=]+)[^\s&"\x27]+', r"\1\2[redacted]", message
        )
        message = re.sub(r'https?://[^\s"\x27]+', lambda m: m[0].split("?", 1)[0].split("#", 1)[0], message)
        message = message[:2048]
        if message and message not in errors:
            errors.append(message)
    provider_status = result.get("status")
    return {
        "exit_code": exit_code,
        "provider_status": provider_status[:64] if isinstance(provider_status, str) else None,
        "conversation_id": conversation,
        "provider_errors": errors[-4:],
        **({"input_truncated_bytes": truncated} if truncated else {}),
        **(
            {"repeated_schema_rejections": max(Counter(rejected_steps.values()).values())}
            if rejected_steps
            else {}
        ),
    }


def usage_status(workspace, executable, env, selector, cancel=None):
    """Read the CLI's native quota command without making an inference."""
    observed = {"checked_at": now(), "available": False}
    try:
        with tempfile.TemporaryDirectory(prefix="kanava-usage-") as folder:
            output = Path(folder) / "usage.json"
            with output.open("wb") as stdout:
                process = subprocess.Popen(
                    [executable, "-p", "/usage", "--output-format", "json", "--model", selector],
                    cwd=folder,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=stdout,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                deadline = time.monotonic() + 30
                try:
                    while process.poll() is None:
                        if cancel is not None and cancel.wait(0.1):
                            return None
                        if time.monotonic() >= deadline or output.stat().st_size > 1024 * 1024:
                            return None
                        if cancel is None:
                            time.sleep(0.1)
                finally:
                    Cli.stop(process)
            data = json.loads(output.read_bytes())
            if (
                process.returncode
                or data["status"] != "SUCCESS"
                or data["num_turns"] != 0
                or data["command"]["name"] != "usage"
            ):
                return None
            group = next(g for g in data["command"]["data"]["groups"] if g["name"] == "Gemini Models")
            buckets = []
            for bucket in group["buckets"]:
                remaining = bucket["remaining_fraction"]
                if not isinstance(bucket["reset_time"], str):
                    return None
                reset = datetime.fromisoformat(bucket["reset_time"].replace("Z", "+00:00"))
                if (
                    type(remaining) not in (int, float)
                    or not math.isfinite(remaining)
                    or not 0 <= remaining <= 1
                    or reset.tzinfo is None
                ):
                    return None
                buckets.append(
                    {
                        "window": bucket["window"],
                        "remaining_fraction": remaining,
                        "reset_time": bucket["reset_time"],
                    }
                )
            if not buckets:
                return None
            exhausted = [
                datetime.fromisoformat(b["reset_time"].replace("Z", "+00:00")).timestamp()
                for b in buckets
                if b["remaining_fraction"] == 0
            ]
            observed.update(
                available=True,
                group=group["name"],
                buckets=buckets,
                exhausted=bool(exhausted),
                retry_at=max(exhausted) if exhausted else None,
            )
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return None
    finally:
        with workspace.repo.transaction() as db:
            _, version = workspace.repo.setting(db, "global", "antigravity_usage", {})
            workspace.repo.save_setting(db, "global", "antigravity_usage", observed, version)
    return observed


def quota_error(usage):
    if usage and usage.get("exhausted"):
        retry_at = usage["retry_at"]
        if retry_at <= time.time():
            retry_at = time.time() + 30  # Recheck a provider snapshot whose reset is still propagating.
        return {
            "code": "RATE_LIMITED",
            "message": "Antigravity review usage is exhausted. "
            "Reviews resume automatically after the reported reset.",
            "retry_at": retry_at,
        }


def _command_was_denied(updates, soft_denial):
    last = updates[-1]
    info = last.get("tool_info") or {}
    command = (info.get("parameters") or {}).get("CommandLine")
    if not isinstance(command, str) or not command:
        return False
    for step in updates:
        details = step.get("tool_info") or {}
        if (
            details.get("name") != "run_command"
            or "output" in details
            or (details.get("parameters") or {}).get("CommandLine") != command
        ):
            return False
    if any(step.get("state") != "ACTIVE" for step in updates[:-1]):
        return False
    error = last.get("error") or info.get("error") or {}
    if soft_denial and last.get("state") == "DONE" and not error:
        return True
    message = error.get("message")
    prefix = (
        f"permission check failed for command {json.dumps(command, ensure_ascii=False)}: "
        "user denied permission to run command:"
    )
    return (
        last.get("state") == "ERROR"
        and error.get("type") == "TOOL_ERROR"
        and isinstance(message, str)
        and message.startswith(prefix)
    )


def _denied_tools(events, soft_denial):
    steps = defaultdict(list)
    forbidden = "Antigravity attempted tools outside the text-only review."
    for event in events:
        step = event.get("step_update") or {}
        if step.get("subagent_info"):
            fail("CONTEXT_UNVERIFIED", forbidden)
        if step.get("step_type") == "tool":
            index = step.get("step_index")
            if type(index) is not int or index < 0:
                fail("CONTEXT_UNVERIFIED", forbidden)
            steps[step.get("conversation_id"), index].append(step)
    # The headless stderr notice is only attributable when there was a single
    # tool request and the runner returned no verdict. It cannot vouch for output.
    if any(not _command_was_denied(updates, soft_denial and len(steps) == 1) for updates in steps.values()):
        fail("CONTEXT_UNVERIFIED", forbidden)
    return len(steps)


class AntigravityReview:
    def __init__(self, workspace):
        self.w, self.r = workspace, workspace.repo

    def execute(self, request_id, prompt, output_model, profile, cancel=None):
        require_model("gemini", profile.model)
        selector = f"{profile.model}-{profile.reasoning}"
        attempt = ExecutionAttempt(self.w, request_id, "review", profile, transport="antigravity")
        attempt_id, directory = attempt.id, attempt.directory
        # Preserve the compact review and the native schema used by the downstream writer.
        complete = json_bytes(prompt)
        previous = (prompt.get('previous_attempt_diagnostics') or {}).get('error') or {}
        with self.r.connection() as db:
            retained_files = db.execute(
                (
                    "SELECT 1 FROM events e JOIN artifacts a ON a.hash=e.artifact_ref\n"
                    "                WHERE e.entity_id=? AND (e.kind='execution.input_prepared' OR\n"
                    "                    (e.kind='execution.finished' AND (json_extract(a.content,"
                    "'$.error.code')='REVIEW_INPUT_TRUNCATED'\n"
                    "                        OR json_extract(a.content,"
                    "'$.provider_diagnostics.input_truncated_bytes')>0)))\n"
                    "                LIMIT 1"
                ),
                (request_id,),
            ).fetchone()
        file_input = (
            len(complete) > antigravity_inputs.INLINE_LIMIT
            or bool(retained_files)
            or previous.get('code') == 'REVIEW_INPUT_TRUNCATED'
        )
        prompt_bytes = (
            complete
            if file_input
            else json_bytes(
                {
                    **prompt,
                    "available_files": [],
                    "available_inputs": "There are no files to open. The source, translation and policies "
                    "are in this request. "
                    "The runner supplies the response schema.",
                }
            )
        )
        schema = output_model.model_json_schema()
        transport_schema = FILE_RESPONSE_SCHEMA if file_input else schema
        agent_name = (
            f"kanava-{'file' if file_input else 'inline'}-review-{attempt_id.removeprefix('attempt_')}"
        )
        agent_definition = _agent_definition(agent_name, schema, file_input=file_input)
        with self.r.transaction() as db:
            attempt.start(
                db,
                prompt_bytes,
                schema,
                antigravity_agent_ref=self.r.artifact(db, agent_definition, "text/markdown"),
            )
        command, stdout = [], b""
        status, exit_code, process_started = "failed", None, False
        value = error = result = None
        denied_tools = 0
        input_files, delivery_evidence = {}, None
        permission_mode = "request-review" if file_input else "strict"
        executable = env = None
        quota = None
        try:
            if not profile.enabled:
                fail("EXECUTION_DISABLED", "AI execution is disabled in settings.")
            if cancel is not None and cancel.is_set():
                fail("EXECUTION_CANCELLED", "The AI review was cancelled.")
            executable, env = connection(self.r)
            if executable is None:
                fail("EXECUTION_DISABLED", "The Antigravity CLI is not installed for AI reviews.")
            with self.r.connection() as db:
                quota, _ = self.r.setting(db, "global", "antigravity_usage", {})
            if quota.get("exhausted") and quota.get("retry_at", 0) <= time.time():
                quota = usage_status(self.w, executable, env, selector, cancel)
            if cancel is not None and cancel.is_set():
                fail("EXECUTION_CANCELLED", "The AI review was cancelled.")
            if wait := quota_error(quota):
                fail(wait["code"], wait["message"])
            directory.mkdir(parents=True, mode=0o700)
            schema_file, request_file = directory / "response.schema.json", directory / "input.jsonl"
            output, diagnostics, specification = (
                directory / name for name in ("stdout.jsonl", "stderr.txt", "command.json")
            )
            schema_file.write_bytes(json_bytes(transport_schema))
            guardian = str(Path(__file__).with_name("cli_host.py"))
            with tempfile.TemporaryDirectory(prefix="kanava-review-") as workspace:
                wire_prompt, settings = prompt_bytes, SETTINGS
                if file_input:
                    wire_prompt, input_files = antigravity_inputs.prepare(Path(workspace), prompt_bytes)
                    wire_prompt = json_bytes({**json.loads(wire_prompt), 'review_response_schema': schema})
                    settings = {
                        **SETTINGS,
                        "toolPermission": permission_mode,
                        "permissions": {
                            "allow": [f"read_file({path})" for path in input_files],
                            "deny": [
                                "command(*)",
                                "write_file(*)",
                                "read_url(*)",
                                "execute_url(*)",
                                "mcp(*)",
                            ],
                        },
                    }
                    with self.r.transaction() as db:
                        self.w.audit(
                            db,
                            request_id,
                            "execution.input_prepared",
                            {
                                "attempt_id": attempt_id,
                                "mode": "files",
                                "input_ref": attempt.prompt_ref,
                                "transport_schema_ref": self.r.artifact(db, transport_schema),
                                "manifest_ref": self.r.artifact(db, wire_prompt, "application/json"),
                            },
                        )
                request_file.write_bytes(
                    json_bytes({"event": "user", "message": {"content": wire_prompt.decode()}}) + b"\n"
                )
                input_arguments = (
                    ["--print", wire_prompt.decode()] if file_input else ["--input-format", "stream-json"]
                )
                command = [
                    executable,
                    "--model",
                    selector,
                    "--agent",
                    agent_name,
                    *input_arguments,
                    "--output-format",
                    "stream-json",
                    "--disable-slash-commands",
                    "--sandbox",
                    "--settings",
                    json_bytes(settings).decode(),
                    "--json-schema",
                    str(schema_file),
                ]
                specification.write_bytes(json_bytes({"command": command, "parent_pid": os.getpid()}))
                with (
                    _installed_agent(env, agent_name, agent_definition),
                    request_file.open("rb") as stdin,
                    output.open("wb") as out,
                    diagnostics.open("wb") as err,
                ):
                    child = subprocess.Popen(
                        [sys.executable, guardian, str(specification)],
                        cwd=workspace,
                        stdin=subprocess.DEVNULL if file_input else stdin,
                        stdout=out,
                        stderr=err,
                        env=env,
                        start_new_session=True,
                    )
                    process_started = True
                    deadline = time.monotonic() + profile.timeout_seconds
                    next_evidence_check = 0
                    try:
                        while child.poll() is None:
                            if cancel is not None and cancel.wait(0.1):
                                fail("EXECUTION_CANCELLED", "The AI review was cancelled.")
                            if time.monotonic() >= deadline:
                                fail(
                                    "EXECUTION_TIMEOUT",
                                    "Antigravity review exceeded its configured time limit.",
                                )
                            if out.tell() + err.tell() > 64 * 1024 * 1024:
                                fail("EXECUTION_FAILED", "Antigravity exceeded the retained-output limit.")
                            if time.monotonic() >= next_evidence_check:
                                next_evidence_check = time.monotonic() + 1
                                if (
                                    failure_evidence(directory, env, None).get(
                                        'repeated_schema_rejections', 0
                                    )
                                    >= 2
                                ):
                                    fail(
                                        'SCHEMA_INVALID',
                                        'Antigravity repeatedly rejected the same completion arguments.',
                                    )
                            if cancel is None:
                                time.sleep(0.1)
                    finally:
                        Cli.stop(child)
                        exit_code = child.returncode
            stdout = output.read_bytes()
            events = [json.loads(line) for line in stdout.splitlines() if line]
            if any(not isinstance(event, dict) for event in events):
                fail("SCHEMA_INVALID", "Antigravity returned invalid review events.")
            results = [e["result"] for e in events if e.get("event") == "result"]
            result = results[0] if len(results) == 1 else None
            if exit_code or not result or result.get("status") != "SUCCESS":
                _failure(diagnostics.read_text(errors="replace") + " " + str((result or {}).get("error", "")))
            inits = [e["init"] for e in events if e.get("event") == "init"]
            if (
                len(inits) != 1
                or inits[0].get("model") != selector
                or inits[0].get("agent") != agent_name
                or inits[0].get("json_schema") != transport_schema
                or inits[0].get("permission_mode") != permission_mode
            ):
                fail(
                    "CONTEXT_UNVERIFIED",
                    "Antigravity did not confirm the review agent, model, schema, and declared permissions.",
                )
            verified_events = events
            if file_input:
                conversation = str(UUID(result.get("conversation_id")))
                transcript = (
                    Path(env.get("HOME", str(Path.home())))
                    / ".gemini"
                    / "antigravity-cli"
                    / "brain"
                    / conversation
                    / ".system_generated"
                    / "logs"
                    / "transcript_full.jsonl"
                )
                verified_events, delivery_evidence = antigravity_inputs.verify(
                    events, input_files, transcript, conversation
                )
            soft_denial = result.get("structured_output") is None and any(
                line.startswith(SOFT_COMMAND_DENIAL)
                for line in diagnostics.read_text(errors="replace").splitlines()
            )
            denied_tools = _denied_tools(verified_events, soft_denial)
            if denied_tools:
                if result.get("structured_output") is None:
                    fail("EXECUTION_FAILED", "Antigravity returned no review after denying a tool request.")
                stdout = b"".join(
                    json_bytes(e) + b"\n"
                    for e in events
                    if (e.get("step_update") or {}).get("step_type") != "tool"
                )
            if result.get("structured_output") is None:
                fail("REVIEW_OUTPUT_MISSING", "Antigravity finished without a structured review.")
            structured = result['structured_output']
            if file_input:
                structured = json.loads(structured['result_json'])
            value = output_model.model_validate(structured)
            status = "completed"
        except KanavaError as exc:
            status = "cancelled" if exc.code == "EXECUTION_CANCELLED" else "failed"
            error = exc.payload()
        except ValidationError as exc:
            details = [
                Diagnostic(
                    code="MODEL_RESPONSE_SCHEMA", path=".".join(map(str, item['loc'])), message=item['msg']
                )
                for item in exc.errors(include_input=False)[:20]
            ]
            error = KanavaError(
                "SCHEMA_INVALID", "Antigravity returned an invalid review response.", diagnostics=details
            ).payload()
        except (KeyError, TypeError, ValueError):
            error = KanavaError(
                "SCHEMA_INVALID", "Antigravity returned an invalid review response."
            ).payload()
        except (OSError, subprocess.SubprocessError):
            error = KanavaError("EXECUTION_FAILED", "The Antigravity review process could not run.").payload()
        evidence = {}
        if error and process_started:
            try:
                evidence = failure_evidence(directory, env, exit_code)
            except (OSError, ValueError, TypeError, AttributeError) as exc:
                evidence = {"exit_code": exit_code, "diagnostic_error": type(exc).__name__}
        if evidence.get("input_truncated_bytes"):
            error = KanavaError(
                "REVIEW_INPUT_TRUNCATED",
                "Antigravity cut off the review input before reading it.",
                diagnostics=[
                    Diagnostic(
                        code="REVIEW_INPUT_TRUNCATED",
                        path="review",
                        message=(
                            f"Antigravity reported {evidence['input_truncated_bytes']} omitted input bytes."
                        ),
                    )
                ],
            ).payload()
        if evidence.get("provider_errors"):
            if error["code"] == "EXECUTION_FAILED":
                try:
                    _failure("\n".join(evidence["provider_errors"]))
                except KanavaError as exc:
                    error = exc.payload()
            error.setdefault("diagnostics", []).extend(
                {"code": "ANTIGRAVITY_ERROR", "path": "review", "message": message}
                for message in evidence["provider_errors"]
            )
        if error and executable and error["code"] not in {"EXECUTION_CANCELLED", "EXECUTION_DISABLED"}:
            if not quota_error(quota):
                quota = usage_status(self.w, executable, env, selector, cancel)
            if wait := quota_error(quota):
                if error.get("diagnostics"):
                    wait["diagnostics"] = error["diagnostics"]
                error = wait
        usage = (result or {}).get("usage") or {}
        tokens = reported_usage(
            {
                **usage,
                "cached_input_tokens": usage.get("cache_read_tokens"),
                "reasoning_output_tokens": usage.get("thinking_tokens"),
            }
        )
        finished = {
            **({"provider_diagnostics": evidence} if evidence else {}),
            **({"input_delivery": delivery_evidence} if delivery_evidence else {}),
        }
        if denied_tools:
            finished["warnings"] = [
                {
                    "code": "TOOL_PERMISSION_DENIED",
                    "count": denied_tools,
                    "message": "Antigravity denied a tool request before execution.",
                }
            ]
        return attempt.finish(
            value,
            error,
            status=status,
            stdout=stdout if value is not None else b"",
            stderr=json_bytes(evidence) if evidence else b"",
            stderr_media_type="application/json",
            token_usage=tokens,
            process_started=process_started,
            command=command,
            exit_code=exit_code,
            effective_model=profile.model if value is not None else None,
            effective_reasoning=profile.reasoning if value is not None else None,
            context_evidence=(
                (
                    "The Antigravity CLI confirmed the reviewer, model and schema; every named input "
                    "fragment "
                    "was delivered byte-for-byte before the validated review."
                    if file_input
                    else (
                        "The Antigravity CLI confirmed the inline review agent, selected model and schema "
                        "and returned a validated review."
                    )
                )
                if value is not None
                else "Antigravity review completion was not verified."
            ),
            audit=finished,
            scratch=directory,
        )
