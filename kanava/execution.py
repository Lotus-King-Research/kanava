"""Retain the inputs and outcome of a model provider attempt."""

import shutil
from dataclasses import dataclass

from pydantic import BaseModel

from .contracts import ExecutionRecord
from .storage import identity, now


@dataclass
class Result:
    execution: ExecutionRecord
    value: BaseModel | None
    error: dict | None


def clean_scratch(path):
    # The attempt is already durable. Filesystem cleanup must not change its outcome.
    shutil.rmtree(path, ignore_errors=True)


class ExecutionAttempt:
    def __init__(self, workspace, request_id, operation, profile, *, transport):
        self.w, self.r = workspace, workspace.repo
        self.request_id, self.operation = request_id, operation
        self.profile, self.transport = profile, transport
        self.started_at, self.id = now(), identity("attempt_")
        self.directory = self.r.directory / "runtime" / self.id

    def start(self, db, prompt_bytes, schema, *, schema_media_type=None, **details):
        self.profile_ref = self.r.artifact(db, self.profile)
        self.prompt_ref = self.r.artifact(db, prompt_bytes, "application/json", share=True)
        self.schema_ref = self.r.artifact(db, schema, schema_media_type)
        self.w.audit(
            db,
            self.request_id,
            "execution.started",
            {
                "attempt_id": self.id,
                "operation": self.operation,
                "started_at": self.started_at,
                "profile_ref": self.profile_ref,
                "prompt_ref": self.prompt_ref,
                "response_schema_ref": self.schema_ref,
                **details,
            },
        )

    def finish(
        self,
        value,
        error,
        *,
        status,
        stdout,
        stderr,
        token_usage,
        process_started,
        context_evidence,
        command=None,
        exit_code=None,
        effective_model=None,
        effective_reasoning=None,
        raw_response=None,
        stdout_media_type="application/x-ndjson",
        stderr_media_type="text/plain",
        audit=None,
        scratch=None,
    ) -> Result:
        response = value if value is not None else raw_response
        with self.r.transaction() as db:
            response_ref = self.r.artifact(db, response) if response is not None else None
            record = ExecutionRecord(
                attempt_id=self.id,
                request_id=self.request_id,
                operation=self.operation,
                transport=self.transport,
                execution_profile_ref=self.profile_ref,
                prompt_ref=self.prompt_ref,
                response_schema_ref=self.schema_ref,
                stdout_ref=self.r.artifact(db, stdout, stdout_media_type),
                stderr_ref=self.r.artifact(db, stderr, stderr_media_type),
                response_ref=response_ref,
                command=command if command is not None else [],
                requested_model=self.profile.model,
                requested_reasoning=self.profile.reasoning,
                effective_model=effective_model,
                effective_reasoning=effective_reasoning,
                context_verified=value is not None,
                context_evidence=context_evidence,
                token_usage=token_usage,
                process_started=process_started,
                exit_code=exit_code,
                status=status,
                started_at=self.started_at,
                completed_at=now(),
            )
            self.r.record(db, self.id, "execution", record)
            self.w.audit(
                db,
                self.request_id,
                "execution.finished",
                {
                    "attempt_id": self.id,
                    "status": status,
                    "error": error,
                    **(audit or {}),
                },
            )
        if scratch is not None:
            clean_scratch(scratch)
        return Result(record, value, error)
