"""Gemini transport for native AI review, with the same retained execution contract."""
from __future__ import annotations

import asyncio
import json
import os
import re
import stat
import time
from collections import Counter
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx
from pydantic import Field, ValidationError, model_validator

from .batch_processing import BatchResponse, ReviewBatchResponse
from .cli import Result
from .contracts import ExecutionRecord, Positive, ReviewFinding, ReviewResponse, require_model
from .errors import KanavaError, fail
from .integrity import digest, json_bytes
from .storage import identity, now
from .token_usage import reported_usage

API_ROOT = "https://generativelanguage.googleapis.com/v1beta"
KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{20,160}")
MAX_OUTPUT_TOKENS = 131_072
MAX_HOPS = MAX_OUTPUT_TOKENS // 65_536  # Hydrogen's foreground streaming limit per hop.
HOP_USAGE_FIELDS = ("total_input_tokens", "total_cached_tokens", "total_output_tokens", "total_thought_tokens")
SETUP_INSTRUCTIONS = (
    'Keep this review policy and glossary as reference for subsequent turns. '
    'There are no passages in this setup turn. Return exactly {"items":[]} immediately. '
    'For each later review turn, apply the retained policy and review only the passages in that turn.\n'
)


class GeminiFinding(ReviewFinding):
    suggestion: str | None = None


class GeminiResponse(ReviewResponse):
    findings: list[GeminiFinding] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_findings_field(self):
        if self.outcome != "pass" and "findings" not in self.model_fields_set:
            raise ValueError("A non-pass verdict requires a findings field.")
        return self


class GeminiItem(GeminiResponse):
    item_id: Positive


def wire_prompt(prompt):
    context = prompt["context"]
    policies, details = {}, {}
    for index, policy in context["policies"].items():
        glossary = policy["glossary"]
        policies[index] = {**policy, "glossary": {k: v for k, v in glossary.items() if k != "details"}}
        details[index] = glossary["details"]
    shared = {"instructions": prompt["instructions"], "formats": context["formats"], "policies": policies}
    variable = {k: v for k, v in context.items() if k not in ("formats", "policies")}
    variable["glossary_details"] = details
    request_ids = {}
    if "items" in variable:
        request_ids = {index: row["request_id"] for index, row in enumerate(variable["items"], 1)}
        variable["items"] = [dict(item_id=index, **{k: v for k, v in row.items() if k != "request_id"})
                             for index, row in enumerate(variable["items"], 1)]
    if "previous_attempt_diagnostics" in prompt:
        variable["previous_attempt_diagnostics"] = prompt["previous_attempt_diagnostics"]
    # Canonicalize the sections separately so all batch-specific fields follow the shared prefix.
    text = b'{"shared":' + json_bytes(shared) + b',"context":' + json_bytes(variable) + b'}'
    return text, request_ids


def review_value(report, wire_model, output_model, request_ids):
    if request_ids and output_model is ReviewBatchResponse:
        raw = json.loads(report)
        if isinstance(raw, dict) and isinstance(raw.get('items'), list):
            items = []
            for item in raw['items']:
                if not isinstance(item, dict):
                    items.append(item)
                    continue
                try:
                    item = GeminiItem.model_validate(item).model_dump()
                except ValidationError:
                    pass  # Preserve the invalid member for native per-passage diagnostics.
                item_id = item.get('item_id')
                member_id = request_ids.get(item_id) if type(item_id) is int else None
                items.append({**{k: v for k, v in item.items() if k != 'item_id'}, 'request_id': member_id})
            return output_model.model_validate({**raw, 'items': items})
    value = wire_model.model_validate_json(report)
    if not request_ids:
        return output_model.model_validate(value.model_dump())
    if Counter(item.item_id for item in value.items) != Counter(request_ids.keys()):
        fail("RESPONSE_ENVELOPE_INVALID", "Return each requested batch item exactly once.")
    return output_model.model_validate({"items": [
        {**item.model_dump(exclude={"item_id"}), "request_id": request_ids[item.item_id]} for item in value.items
    ]})


def user_turn(text):
    return {"type": "user_input", "content": [{"type": "text", "text": text}]}


def usage_counts(interaction):
    reported = interaction.get("usage") or {}
    return {field: reported[field] for field in HOP_USAGE_FIELDS if type(reported.get(field)) is int}


def combined_usage(first, second):
    # A total is available only if both calls reported the field.
    return {field: count + second[field] for field, count in first.items() if field in second}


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

    def configured_model(self):
        from . import model_catalog

        with self.r.connection() as db:
            catalog, _ = model_catalog.load(self.r, db)
        reviewer = catalog.select("review")
        if reviewer.provider == "gemini":
            return reviewer.model
        # A key can be configured before switching the review role to a Gemini slot.
        model = next((c.model for c in catalog.choices().values() if c.provider == "gemini"), None)
        if not model:
            fail("MODEL_UNAVAILABLE", "Add a Gemini model in Settings first.", 409)
        return model

    def settings(self):
        return {"model": self.configured_model(), "configured": self.key() is not None}

    def save_key(self, key: str):
        model = self.configured_model()
        key = key.strip()
        if not KEY_PATTERN.fullmatch(key):
            fail("SCHEMA_INVALID", "Enter a valid Gemini API key.", 422)
        try:
            with httpx.Client(timeout=15, trust_env=False) as client:
                result = client.get(f"{API_ROOT}/models/{model}", headers={"x-goog-api-key": key})
                check_status(result)
                if result.json().get("name") != f"models/{model}":
                    fail("MODEL_UNAVAILABLE", "The selected Gemini model could not be verified.")
        except GeminiUnavailable as exc:
            fail("NETWORK_UNAVAILABLE", str(exc), 503)
        except (httpx.RequestError, ValueError):
            fail("NETWORK_UNAVAILABLE", "Could not verify the selected model with Google.", 503)
        with NamedTemporaryFile(dir=self.key_path.parent, prefix=".gemini-review-", delete=False) as file:
            temporary = Path(file.name)
            try:
                file.write(key.encode("ascii") + b"\n")
                file.flush()
                os.fsync(file.fileno())
                os.replace(temporary, self.key_path)
            finally:
                temporary.unlink(missing_ok=True)
        return {"model": model, "configured": True}

    def execute(self, request_id, prompt, output_model, profile, cancel=None):
        require_model("gemini", profile.model)
        started, attempt_id = now(), identity("attempt_")
        prompt_bytes, request_ids = wire_prompt(prompt)
        wire_model = BatchResponse[GeminiItem] if request_ids else GeminiResponse
        schema = wire_model.model_json_schema()
        with self.r.transaction() as db:
            profile_ref = self.r.artifact(db, profile)
            prompt_ref = self.r.artifact(db, prompt_bytes, "application/json", share=True)
            schema_ref = self.r.artifact(db, schema)
            self.w.audit(db, request_id, "execution.started", {
                "attempt_id": attempt_id, "prompt_ref": prompt_ref, "profile_ref": profile_ref,
                "response_schema_ref": schema_ref, "operation": "review", "started_at": started,
                "max_output_tokens": MAX_OUTPUT_TOKENS,
            })
        status, value, error, evidence = "failed", None, None, {}
        request_started = False
        try:
            if not profile.enabled:
                fail("EXECUTION_DISABLED", "AI execution is disabled in settings.")
            if not (key := self.key()):
                fail("AUTHENTICATION_REQUIRED", "Add a Gemini API key in AI review settings.")
            request_started = True
            report = asyncio.run(self._review(key, prompt_bytes.decode("utf-8"), schema, profile, evidence, cancel))
            try:
                value = review_value(report, wire_model, output_model, request_ids)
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
        # Retain the last checkpoint's usage for diagnosis when a later hop is interrupted.
        usage = evidence.get("usage", {}) if evidence.get("status") != "requires_continuation" else {}
        if "setup_usage" in evidence:
            usage = (combined_usage(evidence["setup_usage"], usage) if evidence.get("review_started")
                     else evidence["setup_usage"])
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

    async def _review(self, key, prompt, schema, profile, evidence, cancel):
        async with asyncio.timeout(profile.timeout_seconds):
            task = asyncio.create_task(self._stream(key, prompt, schema, profile, evidence))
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

    async def _batch_input(self, client, body, headers, evidence):
        prompt = json.loads(body["input"])
        setup = {**body, "input": [user_turn(SETUP_INSTRUCTIONS + json_bytes(prompt.pop("shared")).decode("utf-8"))],
                 "stream": False, "generation_config": {**body["generation_config"], "max_output_tokens": 2048}}
        # Never reuse a setup from a different model, schema, policy, or Google API key.
        setup_id = "gemini_setup_" + digest(json_bytes([setup, digest(headers["x-goog-api-key"])]))
        with self.r.connection() as db:
            row = db.execute("SELECT artifact_ref FROM records WHERE id=?", (setup_id,)).fetchone()
            if row:
                history = self.r.document(db, row[0])["history"]
        if not row:
            response = await client.post(f"{API_ROOT}/interactions", json=setup, headers=headers, timeout=60)
            check_status(response)
            interaction = response.json()
            evidence["setup_usage"] = usage_counts(interaction)
            if interaction.get("model") != setup["model"] or interaction.get("status") != "completed":
                fail("EXECUTION_FAILED", "Gemini did not finish preparing the instructions for the batch.")
            steps = interaction["steps"]
            if any(step["type"] not in {"thought", "model_output"} for step in steps):
                fail("RESPONSE_ENVELOPE_INVALID", "Gemini returned an unexpected batch setup step.")
            reply = "".join(part["text"] for step in steps if step["type"] == "model_output"
                            for part in step["content"] if part["type"] == "text")
            if json.loads(reply) != {"items": []}:
                fail("RESPONSE_ENVELOPE_INVALID", "Gemini returned an invalid setup for the batch instructions.")
            with self.r.transaction() as db:
                row = db.execute("SELECT artifact_ref FROM records WHERE id=?", (setup_id,)).fetchone()
                if row:
                    history = self.r.document(db, row[0])["history"]
                else:
                    history = [*setup["input"], *steps]
                    row = (self.r.record(db, setup_id, "gemini_review_setup", {"history": history}),)
        evidence["setup_ref"] = row[0]
        return [*history, user_turn(json_bytes(prompt).decode("utf-8"))]

    async def _stream(self, key, prompt, schema, profile, evidence):
        body = {
            "model": profile.model,
            "input": prompt,
            "generation_config": {"thinking_level": profile.reasoning, "max_output_tokens": MAX_OUTPUT_TOKENS},
            "response_format": {"type": "text", "mime_type": "application/json", "schema": schema},
            "stream": True,
            "store": False,
        }
        headers = {"x-goog-api-key": key, "Api-Revision": "2026-05-20"}
        parts, usage = [], {}
        async with httpx.AsyncClient(timeout=httpx.Timeout(20, read=None), trust_env=False) as client:
            if schema.get("required") == ["items"]:
                body["input"] = await self._batch_input(client, body, headers, evidence)
            evidence["review_started"] = True
            for hop in range(MAX_HOPS):
                part, interaction = await GeminiReview._stream_hop(client, body, headers)
                if interaction.get("model") != profile.model:
                    fail("RESPONSE_ENVELOPE_INVALID", "The review has an unexpected Gemini model.")
                parts.append(part)
                hop_usage = usage_counts(interaction)
                usage = combined_usage(usage, hop_usage) if hop else hop_usage
                evidence.update({"id": interaction.get("id"), "model": profile.model,
                                 "status": interaction.get("status"), "usage": usage})
                if interaction.get("status") != "requires_continuation":
                    break
                token = interaction.get("continuation_token")
                if not isinstance(token, str) or not token or token == body.get("continuation_token"):
                    fail("RESPONSE_ENVELOPE_INVALID", "Gemini did not supply a new continuation token.")
                body = {**body, "continuation_token": token}
        if evidence["status"] in {"incomplete", "requires_continuation"}:
            fail("EXECUTION_FAILED", f"Gemini reached the {MAX_OUTPUT_TOKENS:,}-token review limit.")
        if evidence["status"] != "completed" or not any(parts):
            fail("EXECUTION_TIMEOUT", "Gemini ended the stream before returning a complete review.")
        return "".join(parts)

    @staticmethod
    async def _stream_hop(client, body, headers):
        outputs, interaction, size = {}, {}, 0
        ended = False
        async with client.stream("POST", f"{API_ROOT}/interactions", json=body, headers=headers) as response:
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
                if kind in {"interaction.created", "interaction.completed", "interaction.status_update"}:
                    interaction.update(event.get("interaction", {}))
                    interaction.update({k: event[k] for k in ("status", "usage", "continuation_token") if k in event})
                    ended |= kind == "interaction.completed"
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
        if not ended:
            fail("EXECUTION_TIMEOUT", "Gemini ended the stream before returning a complete review.")
        return "".join(part for index in sorted(outputs) for part in outputs[index]), interaction


class GeminiUnavailable(KanavaError):
    def __init__(self, retry_after):
        super().__init__("EXECUTION_FAILED", "Gemini is temporarily unavailable.")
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
        403: ("AUTHENTICATION_REQUIRED", "The Gemini API key cannot access the selected model."),
        404: ("MODEL_UNAVAILABLE", "The selected Gemini model is unavailable for this API project."),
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
    fail(code, message)
