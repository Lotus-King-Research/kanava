"""Account for actual model executions using retained provider usage."""

from __future__ import annotations

import json

from pydantic import ValidationError

from .contracts import Project, TokenUsage

USAGE_FIELDS = tuple(TokenUsage.model_fields)
TOTAL_FIELDS = (*USAGE_FIELDS, "uncached_input_tokens")


def reported_usage(raw):
    if not isinstance(raw, dict):
        return None
    counts = {}
    for field, total_field in (
        ("cached_input_tokens", "input_tokens"),
        ("cache_write_input_tokens", "input_tokens"),
        ("reasoning_output_tokens", "output_tokens"),
    ):
        count, total = raw.get(field), raw.get(total_field)
        if type(count) is int and type(total) is int and 0 <= count <= total:
            counts[field] = count
    try:
        return TokenUsage(
            input_tokens=raw.get("input_tokens"), output_tokens=raw.get("output_tokens"), **counts
        )
    except ValidationError:
        return None


def completed_turn_usage(stdout):
    """Read a provider receipt even when application validation rejected the response."""
    receipt = None
    for line in stdout.splitlines():
        if b'"turn.completed"' not in line:
            continue
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if isinstance(event, dict) and event.get("type") == "turn.completed":
            if receipt is not None:
                return None
            receipt = event
    return reported_usage(receipt.get("usage")) if receipt else None


def codex_session_usage(lines):
    """Read the cumulative counters once for one dedicated external session."""
    session_id = None
    usage = None
    for line in lines:
        if b'"session_meta"' not in line and b'"token_count"' not in line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            if line.endswith(b"\n"):
                return None, None
            break  # A concurrent append can leave an incomplete final line.
        if not isinstance(event, dict) or not isinstance(payload := event.get("payload"), dict):
            continue
        if event.get("type") == "session_meta":
            current_id = payload.get("id")
            if not isinstance(current_id, str) or (session_id is not None and session_id != current_id):
                return None, None
            session_id = current_id
        if event.get("type") == "event_msg" and payload.get("type") == "token_count":
            info = payload.get("info")
            if isinstance(info, dict):
                raw = info.get("total_token_usage")
                if isinstance(raw, dict) and "total_tokens" in raw:
                    fields = (raw.get("input_tokens"), raw.get("output_tokens"), raw["total_tokens"])
                    if all(type(field) is int for field in fields) and fields[0] + fields[1] != fields[2]:
                        return None, None
                usage = reported_usage(raw)
    return session_id, usage


def usage_counts(usage):
    counts = usage.model_dump() if usage else dict.fromkeys(USAGE_FIELDS)
    cached = counts["cached_input_tokens"]
    counts["uncached_input_tokens"] = counts["input_tokens"] - cached if cached is not None else None
    return counts


def summarize(items):
    statuses = {"reported": 0, "partial": 0, "unknown": 0, "not_started": 0}
    tokens = {field: {"reported_tokens": 0, "unknown_items": 0} for field in TOTAL_FIELDS}
    for item in items:
        statuses[item["usage_status"]] += 1
        if item["usage_status"] == "not_started":
            continue
        for field, value in item["tokens"].items():
            if value is None or item["usage_status"] == "partial":
                tokens[field]["unknown_items"] += 1
            if value is not None:
                tokens[field]["reported_tokens"] += value
    return {"items": len(items), "coverage": statuses, "tokens": tokens}


def ledger(repo, project_id, offset, limit):
    with repo.connection() as db:
        db.execute("BEGIN")
        if project_id is not None:
            repo.entity(db, project_id, Project, "project")
        scope = (project_id, project_id)
        items = []
        for row in db.execute(
            """SELECT e.artifact_ref, json_extract(qa.content,'$.project_id') AS project_id
                FROM records e JOIN artifacts a ON a.hash=e.artifact_ref
                LEFT JOIN records q ON q.id=json_extract(a.content,'$.request_id')
                  AND q.kind IN ('model_request','translation_request')
                LEFT JOIN artifacts qa ON qa.hash=q.artifact_ref
                WHERE e.kind='execution'
                  AND json_extract(a.content,'$.transport') IN ('cli','gemini','antigravity','claude')
                  AND json_extract(a.content,'$.batch_execution_ref') IS NULL
                  AND (? IS NULL OR json_extract(qa.content,'$.project_id')=?)""",
            scope,
        ):
            attempt = repo.document(db, row["artifact_ref"])
            usage = reported_usage(attempt.get("token_usage"))
            source = "execution_record"
            if usage is None and attempt["transport"] == "cli" and "process_started" not in attempt:
                usage = completed_turn_usage(repo.content(db, attempt["stdout_ref"]))
                source = "retained_cli_log"
            usage_status = (
                "reported"
                if usage
                else "not_started"
                if attempt.get("process_started") is False
                else "unknown"
            )
            items.append(
                {
                    "id": attempt["attempt_id"],
                    "request_id": attempt["request_id"],
                    "operation": attempt["operation"],
                    "project_id": row["project_id"],
                    "execution_ref": row["artifact_ref"],
                    "transport": attempt["transport"],
                    "model": attempt["requested_model"],
                    "reasoning": attempt["requested_reasoning"],
                    "status": attempt["status"],
                    "at": attempt["started_at"],
                    "usage_status": usage_status,
                    "usage_source": source if usage else None,
                    "tokens": usage_counts(usage),
                }
            )

        for row in db.execute(
            (
                "SELECT ev.artifact_ref, ev.created_at, ev.entity_id AS request_id,\n"
                "                    json_extract(qa.content,'$.project_id') AS project_id\n"
                "                FROM events ev JOIN artifacts a ON a.hash=ev.artifact_ref\n"
                "                LEFT JOIN records q ON q.id=ev.entity_id AND q.kind IN ('model_request',"
                "'translation_request')\n"
                "                LEFT JOIN artifacts qa ON qa.hash=q.artifact_ref\n"
                "                WHERE ev.kind='execution.started'\n"
                "                  AND (? IS NULL OR json_extract(qa.content,'$.project_id')=?)\n"
                "                  AND NOT EXISTS (SELECT 1 FROM records e WHERE e.id=json_extract(a.content,"
                "'$.attempt_id'))"
            ),
            scope,
        ):
            attempt = repo.document(db, row["artifact_ref"])
            profile = repo.document(db, attempt["profile_ref"])
            items.append(
                {
                    "id": attempt["attempt_id"],
                    "request_id": row["request_id"],
                    "operation": attempt.get("operation", "unknown"),
                    "project_id": row["project_id"],
                    "transport": profile.get("transport", "cli"),
                    "model": profile["model"],
                    "reasoning": profile["reasoning"],
                    "status": "pending",
                    "at": attempt.get("started_at", row["created_at"]),
                    "usage_status": "unknown",
                    "usage_source": None,
                    "tokens": usage_counts(None),
                }
            )

        purposes = {}
        for row in db.execute(
            """SELECT DISTINCT json_extract(data,'$.session_id'), json_extract(data,'$.purpose')
                FROM entities WHERE kind='external_review_context' AND (? IS NULL OR project_id=?)""",
            scope,
        ):
            purposes.setdefault(row[0], []).append(row[1])
        for row in db.execute(
            (
                "SELECT s.artifact_ref, s.created_at, r.project_id FROM records s\n"
                "                JOIN artifacts a ON a.hash=s.artifact_ref JOIN entities r ON "
                "r.id=json_extract(a.content,'$.run_id')\n"
                "                WHERE s.kind='external_review_session' AND r.kind='review_run' AND (? IS "
                "NULL OR r.project_id=?)"
            ),
            scope,
        ):
            session = repo.document(db, row["artifact_ref"])
            report, version = repo.setting(db, session["session_id"], "token_usage", {})
            usage = reported_usage(report.get("usage"))
            session_purposes = sorted(purposes.get(session["session_id"], []))
            operation = {
                "lead": "external_review",
                "checker": "external_verification",
                "adjudicator": "external_adjudication",
            }[session["role"]]
            if session_purposes == ["verification"]:
                operation = "external_verification"
            elif len(session_purposes) > 1:
                operation = "external_mixed"
            items.append(
                {
                    "id": session["session_id"],
                    "run_id": session["run_id"],
                    "role": session["role"],
                    "project_id": row["project_id"],
                    "session_ref": row["artifact_ref"],
                    "purposes": session_purposes,
                    "external_session_id": session["external_session_id"],
                    "transport": "external",
                    "model": session["model"],
                    "operation": operation,
                    "at": row["created_at"],
                    "usage_status": ("reported" if report["complete"] else "partial") if usage else "unknown",
                    "usage_source": report.get("source"),
                    "usage_version": version,
                    "tokens": usage_counts(usage),
                }
            )

    items.sort(key=lambda item: (item["at"], item["id"]), reverse=True)
    by_operation = {}
    for item in items:
        by_operation.setdefault(item["operation"], []).append(item)
    end = offset + limit
    return {
        "project_id": project_id,
        "totals": summarize(items),
        "by_operation": {operation: summarize(rows) for operation, rows in by_operation.items()},
        "items": items[offset:end],
        "next_offset": end if end < len(items) else None,
    }
