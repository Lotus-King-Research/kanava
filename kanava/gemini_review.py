"""Gemini transport for native AI review, with the same retained execution contract."""
from __future__ import annotations

import asyncio
import json
import os
import re
import stat
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx
from pydantic import ValidationError

from .cli import Result
from .contracts import ExecutionRecord, GeminiReviewProfile
from .errors import KanavaError, fail
from .integrity import json_bytes
from .storage import identity, now
from .token_usage import reported_usage

MODEL = GeminiReviewProfile.model_fields["model"].default
API_ROOT = "https://generativelanguage.googleapis.com/v1beta"
KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{20,160}")


class GeminiReview:
    def __init__(self, workspace):
        self.w = workspace
        self.r = workspace.repo
        # Only explicitly selected library dependencies go into native or Git backups.
        self.key_path = self.r.directory / ".gemini-review-key"

    def key(self) -> str | None:
        try:
            with os.fdopen(os.open(self.key_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
                info = os.fstat(file.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or stat.S_IMODE(info.st_mode) != 0o600):
                    fail("AUTHENTICATION_REQUIRED", "The Gemini review key file must be owner-only.")
                raw = file.read(162)
        except FileNotFoundError:
            return None
        except OSError:
            fail("AUTHENTICATION_REQUIRED", "The Gemini review key file could not be read.")
        value = raw.decode("ascii", errors="replace").strip()
        if not KEY_PATTERN.fullmatch(value):
            fail("AUTHENTICATION_REQUIRED", "The Gemini review key file is invalid.")
        return value

    def settings(self):
        return {"model": MODEL, "configured": self.key() is not None}

    def save_key(self, key: str):
        key = key.strip()
        if not KEY_PATTERN.fullmatch(key):
            fail("SCHEMA_INVALID", "Enter a valid Gemini API key.", 422)
        try:
            with httpx.Client(timeout=15, trust_env=False) as client:
                result = client.get(f"{API_ROOT}/models/{MODEL}", headers={"x-goog-api-key": key})
                check_status(result)
                if result.json().get("name") != f"models/{MODEL}":
                    fail("MODEL_UNAVAILABLE", "Gemini 4 Hydrogen could not be verified.")
        except (httpx.RequestError, ValueError):
            fail("NETWORK_UNAVAILABLE", "Could not verify Gemini 4 Hydrogen with Google.", 503)
        with NamedTemporaryFile(dir=self.key_path.parent, prefix=".gemini-review-", delete=False) as file:
            temporary = Path(file.name)
            try:
                file.write(key.encode("ascii") + b"\n")
                file.flush()
                os.fsync(file.fileno())
                os.replace(temporary, self.key_path)
            finally:
                temporary.unlink(missing_ok=True)
        return {"model": MODEL, "configured": True}

    def execute(self, request_id, prompt, output_model, profile, cancel=None):
        started, attempt_id = now(), identity("attempt_")
        schema = output_model.model_json_schema()
        with self.r.transaction() as db:
            profile_ref = self.r.artifact(db, profile)
            prompt_ref = self.r.artifact(db, prompt)
            schema_ref = self.r.artifact(db, schema)
            self.w.audit(db, request_id, "execution.started", {
                "attempt_id": attempt_id, "prompt_ref": prompt_ref, "profile_ref": profile_ref,
                "response_schema_ref": schema_ref, "operation": "review", "started_at": started,
            })
        status, value, error, evidence = "failed", None, None, {}
        request_started = False
        try:
            if not profile.enabled:
                fail("EXECUTION_DISABLED", "AI execution is disabled in settings.")
            if not (key := self.key()):
                fail("AUTHENTICATION_REQUIRED", "Add a Gemini API key in AI review settings.")
            request_started = True
            report, evidence = asyncio.run(self._review(key, prompt, schema, profile, cancel))
            try:
                value = output_model.model_validate_json(report)
            except ValidationError as exc:
                fail("SCHEMA_INVALID", f"Gemini review failed the response contract ({len(exc.errors())} errors).")
            status = "completed"
        except KanavaError as exc:
            error = exc.payload()
            if isinstance(exc, GeminiUnavailable):
                error["retry_at"] = exc.retry_at
            if exc.code == "EXECUTION_CANCELLED":
                status = "cancelled"
        except (TimeoutError, httpx.TimeoutException):
            error = KanavaError("EXECUTION_TIMEOUT", "Gemini review exceeded its configured time limit.").payload()
        except httpx.RequestError:
            error = KanavaError("EXECUTION_FAILED", "Gemini review lost its API connection.").payload()
        except (KeyError, TypeError, ValueError):
            error = KanavaError("EXECUTION_FAILED", "Gemini returned an invalid interaction response.").payload()
        usage = evidence.get("usage", {})
        output, thought = usage.get("total_output_tokens"), usage.get("total_thought_tokens")
        tokens = reported_usage({
            "input_tokens": usage.get("total_input_tokens"),
            "output_tokens": output + thought if type(output) is int and type(thought) is int else None,
            "cached_input_tokens": usage.get("total_cached_tokens"),
            "reasoning_output_tokens": thought,
        })
        with self.r.transaction() as db:
            record = ExecutionRecord(
                token_usage=tokens, process_started=request_started,
                attempt_id=attempt_id, request_id=request_id, operation="review", transport="gemini",
                execution_profile_ref=profile_ref, prompt_ref=prompt_ref, response_schema_ref=schema_ref,
                stdout_ref=self.r.artifact(db, evidence), stderr_ref=self.r.artifact(db, b""),
                response_ref=self.r.artifact(db, value) if value is not None else None, command=[],
                requested_model=profile.model, requested_reasoning=profile.reasoning,
                effective_model=evidence.get("model"), effective_reasoning=None, context_verified=value is not None,
                context_evidence=("Complete request sent directly to Gemini, with attributed completion and validated JSON."
                                  if value is not None else "Gemini review completion was not verified."),
                exit_code=None, status=status, started_at=started, completed_at=now(),
            )
            self.r.record(db, attempt_id, "execution", record)
            self.w.audit(db, request_id, "execution.finished", {
                "attempt_id": attempt_id, "status": status, "error": error,
            })
        return Result(record, value, error)

    async def _review(self, key, prompt, schema, profile, cancel):
        async with asyncio.timeout(profile.timeout_seconds):
            task = asyncio.create_task(self._stream(key, prompt, schema, profile))
            try:
                while not task.done():
                    if cancel and cancel.is_set():
                        fail("EXECUTION_CANCELLED", "The Gemini review request was cancelled.")
                    await asyncio.wait({task}, timeout=.2)
                return task.result()
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    @staticmethod
    async def _stream(key, prompt, schema, profile):
        body = {
            "model": profile.model,
            "input": json_bytes(prompt).decode("utf-8"),
            "generation_config": {"thinking_level": profile.reasoning},
            "response_format": {"type": "text", "mime_type": "application/json", "schema": schema},
            "stream": True,
            "store": False,
        }
        headers = {"x-goog-api-key": key, "Api-Revision": "2026-05-20"}
        outputs, interaction, size = {}, {}, 0
        async with (httpx.AsyncClient(timeout=httpx.Timeout(20, read=None), trust_env=False) as client,
                    client.stream("POST", f"{API_ROOT}/interactions", json=body, headers=headers) as response):
            if response.status_code >= 400:
                await response.aread()
                check_status(response)
            async for line in response.aiter_lines():
                if not line.startswith("data: "):
                    continue
                payload = line[6:]
                if payload == "[DONE]":
                    break
                size += len(payload)
                if size > 64 * 1024**2:
                    fail("EXECUTION_FAILED", "The Gemini review exceeded the response size limit.")
                event = json.loads(payload)
                kind = event.get("event_type")
                if kind in {"interaction.created", "interaction.completed"}:
                    interaction.update(event.get("interaction", {}))
                elif kind == "step.start":
                    step = event["step"]
                    if step["type"] == "model_output":
                        outputs[event["index"]] = [part["text"] for part in step.get("content", [])
                                                   if part.get("type") == "text"]
                    elif step["type"] != "thought":
                        fail("RESPONSE_ENVELOPE_INVALID", "Gemini returned an unexpected review step.")
                elif kind == "step.delta" and event["index"] in outputs:
                    if event["delta"]["type"] == "text":
                        outputs[event["index"]].append(event["delta"]["text"])
                elif kind in {"interaction.failed", "error"}:
                    fail("EXECUTION_FAILED", "Google reported that the Gemini review failed.")
        if interaction.get("status") != "completed" or not outputs:
            fail("EXECUTION_TIMEOUT", "Gemini ended the stream before returning a complete review.")
        if interaction.get("model") != profile.model:
            fail("RESPONSE_ENVELOPE_INVALID", "The completed review has an unexpected Gemini model.")
        evidence = {name: interaction[name] for name in ("id", "model", "status", "usage") if name in interaction}
        return "".join(part for index in sorted(outputs) for part in outputs[index]), evidence


class GeminiUnavailable(KanavaError):
    def __init__(self, retry_after):
        super().__init__("EXECUTION_FAILED", "Gemini is temporarily unavailable.", 503)
        self.retry_at = time.time() + 2
        if not retry_after:
            return
        try:
            if retry_after.isascii() and retry_after.isdecimal():
                self.retry_at = time.time() + int(retry_after)
            else:
                self.retry_at = parsedate_to_datetime(retry_after).timestamp()
        except (ValueError, TypeError, OSError, OverflowError):
            pass


def check_status(response):
    if response.status_code < 400:
        return
    status = response.status_code
    if status == 503:
        raise GeminiUnavailable(response.headers.get("retry-after"))
    code, message = {
        401: ("AUTHENTICATION_REQUIRED", "Google rejected the Gemini API key."),
        402: ("BILLING_REQUIRED", "Check Gemini billing or available credits in Google AI Studio."),
        403: ("AUTHENTICATION_REQUIRED", "The Gemini API key cannot access Hydrogen."),
        404: ("MODEL_UNAVAILABLE", "Gemini 4 Hydrogen is unavailable for this API project."),
        408: ("EXECUTION_TIMEOUT", "Google timed out during AI review."),
        429: ("RATE_LIMITED", "Gemini API review quota is exhausted."),
        504: ("EXECUTION_TIMEOUT", "Google timed out during AI review."),
    }.get(status, ("EXECUTION_FAILED", f"Gemini API review failed with HTTP {status}."))
    if status == 400:
        error = response.text.lower()
        if "api key" in error or "api_key_invalid" in error:
            code, message = "AUTHENTICATION_REQUIRED", "Google rejected the Gemini API key."
        elif "token" in error and any(word in error for word in ("exceed", "too large", "too long")):
            code, message = "CONTEXT_TOO_LARGE", "The AI review exceeds the Gemini context window."
    fail(code, message, status)
