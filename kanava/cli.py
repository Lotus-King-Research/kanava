"""Noninteractive Codex CLI transport. No model SDK, API key, shell interpolation or tool execution."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ValidationError

from .contracts import ExecutionProfile, ExecutionRecord
from .domain import Workspace
from .errors import KanavaError, fail
from .integrity import digest, json_bytes
from .storage import identity, now

HARNESS_RESERVE_TOKENS = 16384
_ALLOWED_EVENTS = {"thread.started", "turn.started", "turn.completed", "item.started", "item.updated", "item.completed"}
_ALLOWED_ITEMS = {"agent_message", "reasoning", "todo_list"}


@dataclass
class Result:
    execution: ExecutionRecord
    value: BaseModel | None
    error: dict | None


class Cli:
    def __init__(self, workspace: Workspace):
        self.w, self.r = workspace, workspace.repo

    @staticmethod
    def environment() -> dict:
        environment = dict(os.environ)
        # Saved ChatGPT authentication belongs to Codex. Never switch to API-key billing implicitly.
        environment.pop("OPENAI_API_KEY", None)
        environment.pop("CODEX_API_KEY", None)
        return environment

    def preflight(self, profile: ExecutionProfile) -> dict:
        executable = shutil.which(profile.executable)
        if not executable:
            fail("EXECUTION_FAILED", "Codex CLI is not installed or its executable is unavailable.", 409)
        if not profile.enabled:
            fail("EXECUTION_DISABLED", "CLI execution is paused in Kanava settings.", 409)
        try:
            version = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=15, env=self.environment(), check=True)
            login = subprocess.run([executable, "login", "status"], capture_output=True, text=True, timeout=20, env=self.environment())
        except (subprocess.SubprocessError, OSError) as exc:
            fail("EXECUTION_FAILED", f"Codex CLI preflight failed: {type(exc).__name__}.", 409)
        if not version.stdout.startswith("codex-cli "):
            fail("EXECUTION_FAILED", "The configured executable did not identify itself as Codex CLI.", 409)
        if login.returncode or "Logged in using ChatGPT" not in login.stdout + login.stderr:
            fail("AUTHENTICATION_REQUIRED", "Sign in to Codex CLI with ChatGPT before running translations. Kanava does not use API keys.", 409)
        codex_directory = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
        try:
            metadata = json.loads((codex_directory / "models_cache.json").read_text())
            models = metadata.get("models", []) if isinstance(metadata, dict) else metadata
            model = next(m for m in models if m.get("slug") == profile.model)
        except (OSError, ValueError, StopIteration, TypeError):
            fail("CONTEXT_UNVERIFIED", "Codex model metadata is unavailable. Open Codex CLI once to refresh its model catalog.", 409)
        if profile.reasoning not in [level.get("effort") for level in model.get("supported_reasoning_levels", [])]:
            fail("EXECUTION_FAILED", "The installed Codex model catalog does not support Astra 6 extra-high reasoning.", 409)
        window = model.get("context_window")
        percentage = model.get("effective_context_window_percent")
        if not isinstance(window, int) or not isinstance(percentage, (float, int)) or not 1 <= percentage <= 100:
            fail("CONTEXT_UNVERIFIED", "The model catalog does not declare a usable context window.", 409)
        return {"schema_version": 1, "executable": executable, "cli_version": version.stdout.strip(),
                "authentication": "ChatGPT", "requested_model": profile.model, "requested_reasoning": profile.reasoning,
                "context_window": window, "effective_context_window": int(window * percentage / 100),
                "model_metadata_ref": digest(json_bytes({k: model.get(k) for k in ["slug", "context_window", "effective_context_window_percent", "supported_reasoning_levels"]})),
                "model_metadata": {k: model.get(k) for k in ["slug", "context_window", "effective_context_window_percent", "supported_reasoning_levels"]}, "checked_at": now()}

    @staticmethod
    def budget(prompt: bytes, schema: bytes, preflight: dict, profile: ExecutionProfile) -> dict:
        # UTF-8 byte count upper-bounds byte-level tokenizer tokens. A separate reserve covers CLI system
        # instructions/schema framing; actual completed usage is checked before accepting the result.
        input_upper_bound = len(prompt) + len(schema) + HARNESS_RESERVE_TOKENS
        effective = preflight["effective_context_window"]
        if input_upper_bound + profile.output_reserve_tokens > effective:
            fail("CONTEXT_TOO_LARGE", "The complete source, policies and response budget exceed the verified CLI context. No source was omitted or compacted.", 409)
        return {"schema_version": 1, "method": "UTF-8 byte upper bound plus retained harness reserve",
                "prompt_bytes": len(prompt), "schema_bytes": len(schema), "harness_reserve_tokens": HARNESS_RESERVE_TOKENS,
                "input_upper_bound": input_upper_bound, "output_reserve_tokens": profile.output_reserve_tokens,
                "effective_context_window": effective}

    @staticmethod
    def inspect_events(raw: bytes, budget: dict) -> dict:
        try:
            events = [json.loads(line) for line in raw.decode("utf-8", "strict").splitlines() if line.strip()]
        except (UnicodeError, ValueError):
            fail("EXECUTION_INCOMPLETE", "Codex stdout was not complete UTF-8 JSONL.")
        if not events or events[0].get("type") != "thread.started":
            fail("CONTEXT_UNVERIFIED", "The execution did not establish a new isolated CLI thread.")
        completed, messages = [], []
        for event in events:
            kind = event.get("type")
            if kind not in _ALLOWED_EVENTS:
                fail("CONTEXT_UNVERIFIED", f"Unexpected CLI event '{kind}'; the one-shot context contract could not be verified.")
            if kind == "turn.completed":
                completed.append(event)
            if kind.startswith("item."):
                item = event.get("item", {})
                if item.get("type") not in _ALLOWED_ITEMS:
                    fail("CONTEXT_UNVERIFIED", "The model attempted a tool operation or compaction during a text-only request.")
                if item.get("type") == "agent_message" and kind == "item.completed":
                    messages.append(item.get("text", ""))
        if len(completed) != 1:
            fail("EXECUTION_INCOMPLETE", "A text-only request must complete exactly one CLI turn.")
        usage = completed[0].get("usage", {})
        input_tokens, output_tokens = usage.get("input_tokens"), usage.get("output_tokens")
        if not isinstance(input_tokens, int) or not isinstance(output_tokens, int) or input_tokens <= 0 or output_tokens <= 0:
            fail("CONTEXT_UNVERIFIED", "The completed CLI turn did not report verifiable input/output usage.")
        if input_tokens > budget["input_upper_bound"] or input_tokens + output_tokens > budget["effective_context_window"]:
            fail("CONTEXT_UNVERIFIED", "Reported CLI usage exceeds the retained context bound.")
        return {"usage": usage, "messages": messages, "events": len(events),
                "context_evidence": "New one-shot thread; bounded whole-source prompt; no tools/compaction events; reported input/output fit the retained context budget."}

    @staticmethod
    def stop(process: subprocess.Popen):
        if process.poll() is not None:
            return
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=3)
        except ProcessLookupError:
            return
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=3)

    def execute(self, request_id: str, operation: str, prompt: dict, output_model: type[BaseModel],
                profile: ExecutionProfile, cancel: threading.Event | None = None,
                preflight: dict | None = None) -> Result:
        started = now()
        attempt_id = identity("attempt_")
        prompt_bytes = json_bytes(prompt)
        schema_bytes = json_bytes(output_model.model_json_schema())
        # Execution artifacts survive every path, including timeout, malformed output and cancellation.
        with self.r.transaction() as db:
            profile_ref = self.r.artifact(db, profile)
            prompt_ref = self.r.artifact(db, prompt_bytes, "application/json")
            schema_ref = self.r.artifact(db, schema_bytes, "application/schema+json")
            self.w.audit(db, request_id, "execution.started", {"attempt_id": attempt_id, "prompt_ref": prompt_ref, "profile_ref": profile_ref})
        stdout, stderr, raw_response = b"", b"", None
        value, error, response_ref, command = None, None, None, []
        status, exit_code, verified, evidence = "failed", None, False, "Whole-context execution was not verified."
        try:
            preflight = preflight or self.preflight(profile)
            budget = self.budget(prompt_bytes, schema_bytes, preflight, profile)
            with self.r.transaction() as db:
                self.r.artifact(db, preflight["model_metadata"])
                self.w.audit(db, request_id, "execution.context_checked", {"attempt_id": attempt_id,
                    "preflight_ref": self.r.artifact(db, preflight), "budget_ref": self.r.artifact(db, budget)})
            with tempfile.TemporaryDirectory(prefix="kanava-cli-") as directory:
                root = Path(directory)
                schema_path, prompt_path, response_path = root / "response.schema.json", root / "prompt.json", root / "response.json"
                schema_path.write_bytes(schema_bytes)
                prompt_path.write_bytes(prompt_bytes)
                command = [preflight["executable"], "exec", "--ignore-user-config", "--ephemeral", "--skip-git-repo-check",
                           "--sandbox", "read-only", "--cd", directory, "--model", profile.model,
                           "-c", f'model_reasoning_effort="{profile.reasoning}"',
                           "-c", f'model_context_window={preflight["context_window"]}',
                           "-c", f'model_auto_compact_token_limit={preflight["effective_context_window"]}',
                           "-c", 'web_search="disabled"', "--disable", "shell_tool", "--disable", "multi_agent",
                           "--disable", "memories", "--disable", "skill_search", "--disable", "enable_mcp_apps",
                           "--output-schema", str(schema_path), "--output-last-message", str(response_path), "--json", "--color", "never", "-"]
                with prompt_path.open("rb") as stdin, (root / "stdout.jsonl").open("wb") as out, (root / "stderr.txt").open("wb") as err:
                    process = subprocess.Popen(command, stdin=stdin, stdout=out, stderr=err, env=self.environment(), start_new_session=True)
                    deadline = time.monotonic() + profile.timeout_seconds
                    try:
                        while process.poll() is None:
                            if cancel and cancel.is_set():
                                status = "cancelled"
                                self.stop(process)
                                break
                            if time.monotonic() > deadline:
                                self.stop(process)
                                error = {"code": "EXECUTION_TIMEOUT", "message": "The CLI exceeded its configured time limit."}
                                break
                            if (root / "stdout.jsonl").stat().st_size + (root / "stderr.txt").stat().st_size > 64 * 1024 * 1024:
                                self.stop(process)
                                error = {"code": "EXECUTION_FAILED", "message": "CLI logs exceeded the retained-output limit."}
                                break
                            if cancel:
                                cancel.wait(.1)
                            else:
                                time.sleep(.1)
                    finally:
                        self.stop(process)
                        exit_code = process.returncode
                stdout, stderr = (root / "stdout.jsonl").read_bytes(), (root / "stderr.txt").read_bytes()
                raw_response = response_path.read_bytes() if response_path.is_file() else None
                if status == "cancelled":
                    fail("EXECUTION_CANCELLED", "The CLI request was cancelled.")
                if error:
                    fail(error["code"], error["message"])
                if exit_code != 0:
                    fail("EXECUTION_FAILED", f"Codex CLI exited with status {exit_code}. Execution logs are retained.")
                events = self.inspect_events(stdout, budget)
                if raw_response is None:
                    fail("EXECUTION_INCOMPLETE", "Codex CLI did not write a structured response.")
                try:
                    value = output_model.model_validate_json(raw_response)
                except ValidationError as exc:
                    fail("SCHEMA_INVALID", f"CLI output failed the response contract ({len(exc.errors())} errors).")
                # The last-message file and JSONL final message must describe the same accepted JSON.
                if not events["messages"]:
                    fail("EXECUTION_INCOMPLETE", "No completed model message was retained in the execution stream.")
                try:
                    streamed = output_model.model_validate_json(events["messages"][-1])
                except ValidationError:
                    fail("EXECUTION_INCOMPLETE", "The streamed final message does not satisfy the output schema.")
                if json_bytes(streamed) != json_bytes(value):
                    fail("RESPONSE_ENVELOPE_INVALID", "The CLI stream and last-message file disagree.")
                status, verified, evidence = "completed", True, events["context_evidence"]
        except KanavaError as exc:
            error = exc.payload()
            value = None
        except (OSError, subprocess.SubprocessError) as exc:
            error = {"code": "EXECUTION_FAILED", "message": f"CLI process failed: {type(exc).__name__}."}
            value = None
        with self.r.transaction() as db:
            if value is not None:
                response_ref = self.r.artifact(db, value)
            elif raw_response is not None:
                response_ref = self.r.artifact(db, raw_response)
            record = ExecutionRecord(attempt_id=attempt_id, request_id=request_id, operation=operation, transport="cli",
                                     execution_profile_ref=profile_ref, prompt_ref=prompt_ref, response_schema_ref=schema_ref,
                                     stdout_ref=self.r.artifact(db, stdout, "application/x-ndjson"), stderr_ref=self.r.artifact(db, stderr, "text/plain"),
                                     response_ref=response_ref, command=command, requested_model=profile.model, requested_reasoning=profile.reasoning,
                                     effective_model=None, effective_reasoning=None, context_verified=verified, context_evidence=evidence,
                                     exit_code=exit_code, status=status, started_at=started, completed_at=now())
            self.r.record(db, attempt_id, "execution", record)
            self.w.audit(db, request_id, "execution.finished", {"attempt_id": attempt_id, "status": status, "error": error})
        return Result(record, value, error)
