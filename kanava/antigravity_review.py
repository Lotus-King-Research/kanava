"""Run Hydrogen review through the managed Antigravity CLI Google session."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .cli import Cli, Result
from .contracts import ExecutionRecord
from .errors import KanavaError, fail
from .integrity import json_bytes
from .storage import identity, now
from .token_usage import reported_usage

MODEL = "gemini-4-hydrogen-xhigh"
SETTINGS = {"toolPermission": "strict", "agentMode": "", "allowNonWorkspaceAccess": False, "useG1Credits": False}


def uses_antigravity(repo):
    root = getattr(repo, "hosted_server_root", None)
    if root is not None:
        return (root / "antigravity" / "enabled").is_file()
    return os.environ.get("KANAVA_AI_REVIEW_TRANSPORT") == "antigravity"


def connection(repo):
    env = dict(os.environ)
    for key in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "AGY_ADC_AUTH", "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_GEMINI_BASE_URL"):
        env.pop(key, None)
    if (root := getattr(repo, "hosted_server_root", None)) is not None:
        if not uses_antigravity(repo):
            fail("AUTHENTICATION_REQUIRED", "The managed Antigravity Google sign-in is unavailable.")
        directory = root / "antigravity"
        env["HOME"] = str(directory / "home")
        return shutil.which(str(directory / "agy")), env
    return shutil.which("agy"), env


def _failure(raw):
    raw = raw.lower()
    if any(word in raw for word in ("authentication required", "authentication failed", "not signed in", "unauthenticated", "sign in to")):
        fail("AUTHENTICATION_REQUIRED", "Sign in to Antigravity with the Google account for AI reviews.")
    if any(word in raw for word in ("quota", "resource_exhausted", "rate limit")):
        fail("RATE_LIMITED", "The Antigravity Google account has reached its review quota.")
    if any(word in raw for word in ("invalid model selection", "model not found", "model_unavailable")):
        fail("MODEL_UNAVAILABLE", "Hydrogen XHigh is unavailable to the Antigravity Google account.")
    fail("EXECUTION_FAILED", "Antigravity did not return a successful review.")


class AntigravityReview:
    def __init__(self, workspace):
        self.w, self.r = workspace, workspace.repo

    def execute(self, request_id, prompt, output_model, profile, cancel=None):
        started, attempt_id = now(), identity("attempt_")
        directory = self.r.directory / "runtime" / attempt_id
        # Preserve the compact review and the native schema used by the downstream writer.
        prompt_bytes, schema = json_bytes(prompt), output_model.model_json_schema()
        with self.r.transaction() as db:
            profile_ref = self.r.artifact(db, profile)
            prompt_ref = self.r.artifact(db, prompt_bytes, "application/json")
            schema_ref = self.r.artifact(db, schema)
            self.w.audit(db, request_id, "execution.started", {
                "attempt_id": attempt_id, "prompt_ref": prompt_ref, "profile_ref": profile_ref,
                "response_schema_ref": schema_ref, "operation": "review", "started_at": started,
            })
        command, stdout = [], b""
        status, exit_code, process_started = "failed", None, False
        value = error = result = None
        try:
            if not profile.enabled:
                fail("EXECUTION_DISABLED", "AI execution is disabled in settings.")
            if cancel is not None and cancel.is_set():
                fail("EXECUTION_CANCELLED", "The AI review was cancelled.")
            executable, env = connection(self.r)
            if executable is None:
                fail("EXECUTION_DISABLED", "The Antigravity CLI is not installed for AI reviews.")
            directory.mkdir(parents=True, mode=0o700)
            schema_file, request_file = directory / "response.schema.json", directory / "input.jsonl"
            output, diagnostics, specification = (directory / name for name in ("stdout.jsonl", "stderr.txt", "command.json"))
            schema_file.write_bytes(json_bytes(schema))
            request_file.write_bytes(json_bytes({"event": "user", "message": {"content": prompt_bytes.decode()}}) + b"\n")
            command = [executable, "--model", MODEL, "--input-format", "stream-json", "--output-format", "stream-json",
                       "--disable-slash-commands", "--sandbox", "--settings", json_bytes(SETTINGS).decode(),
                       "--json-schema", str(schema_file)]
            specification.write_bytes(json_bytes({"command": command, "parent_pid": os.getpid()}))
            guardian = str(Path(__file__).with_name("cli_host.py"))
            with request_file.open("rb") as stdin, output.open("wb") as out, diagnostics.open("wb") as err:
                child = subprocess.Popen([sys.executable, guardian, str(specification)], cwd=directory,
                                         stdin=stdin, stdout=out, stderr=err, env=env, start_new_session=True)
                process_started = True
                deadline = time.monotonic() + profile.timeout_seconds
                try:
                    while child.poll() is None:
                        if cancel is not None and cancel.wait(.1):
                            fail("EXECUTION_CANCELLED", "The AI review was cancelled.")
                        if time.monotonic() >= deadline:
                            fail("EXECUTION_TIMEOUT", "Antigravity review exceeded its configured time limit.")
                        if out.tell() + err.tell() > 64 * 1024 * 1024:
                            fail("EXECUTION_FAILED", "Antigravity exceeded the retained-output limit.")
                        if cancel is None:
                            time.sleep(.1)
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
            if (len(inits) != 1 or inits[0].get("model") != MODEL or inits[0].get("json_schema") != schema
                    or inits[0].get("permission_mode") != "strict"):
                fail("CONTEXT_UNVERIFIED", "Antigravity did not confirm the review model, schema, and strict permissions.")
            if any(e.get("step_update", {}).get("step_type") == "tool" or e.get("step_update", {}).get("subagent_info") for e in events):
                fail("CONTEXT_UNVERIFIED", "Antigravity attempted tools outside the text-only review.")
            value = output_model.model_validate(result["structured_output"])
            status = "completed"
        except KanavaError as exc:
            status = "cancelled" if exc.code == "EXECUTION_CANCELLED" else "failed"
            error = exc.payload()
        except (KeyError, TypeError, ValueError):
            error = KanavaError("SCHEMA_INVALID", "Antigravity returned an invalid review response.").payload()
        except (OSError, subprocess.SubprocessError):
            error = KanavaError("EXECUTION_FAILED", "The Antigravity review process could not run.").payload()
        usage = (result or {}).get("usage") or {}
        tokens = reported_usage({**usage, "cached_input_tokens": usage.get("cache_read_tokens"),
                                 "reasoning_output_tokens": usage.get("thinking_tokens")})
        with self.r.transaction() as db:
            record = ExecutionRecord(
                token_usage=tokens, process_started=process_started, attempt_id=attempt_id, request_id=request_id,
                operation="review", transport="antigravity", execution_profile_ref=profile_ref,
                prompt_ref=prompt_ref, response_schema_ref=schema_ref,
                stdout_ref=self.r.artifact(db, stdout if value is not None else b"", "application/x-ndjson"),
                stderr_ref=self.r.artifact(db, b""), response_ref=self.r.artifact(db, value) if value is not None else None,
                command=command, requested_model=profile.model, requested_reasoning=profile.reasoning,
                effective_model=profile.model if value is not None else None,
                effective_reasoning=profile.reasoning if value is not None else None,
                context_verified=value is not None,
                context_evidence=("The Antigravity CLI confirmed the pinned model and schema and returned a validated review."
                                  if value is not None else "Antigravity review completion was not verified."),
                exit_code=exit_code, status=status, started_at=started, completed_at=now(),
            )
            self.r.record(db, attempt_id, "execution", record)
            self.w.audit(db, request_id, "execution.finished", {
                "attempt_id": attempt_id, "status": status, "error": error,
            })
        if directory.is_dir():
            shutil.rmtree(directory)
        return Result(record, value, error)
