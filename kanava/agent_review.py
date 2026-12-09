"""Thin external-review commands. The API owns guards, receipts and workflow state."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import quote

from .integrity import digest, json_bytes

EVIDENCE_COMMAND = "review-collect"

# command: method, API route, path arguments, short help
COMMANDS = {
    "review-start": (
        "POST",
        "/api/projects/{project_id}/review-runs",
        ("project_id",),
        "Start a finite external review run for an existing edition.",
    ),
    "review-runs": (
        "GET",
        "/api/projects/{project_id}/review-runs",
        ("project_id",),
        "List retained external review runs for a project.",
    ),
    "review-session": (
        "POST",
        "/api/review-runs/{run_id}/sessions",
        ("run_id",),
        "Retain the actual external reviewer identity and execution session.",
    ),
    "review-usage": (
        "PUT",
        "/api/review-runs/{run_id}/sessions/{session_id}/usage",
        ("run_id", "session_id"),
        "Record cumulative provider usage for the external review session.",
    ),
    "review-status": (
        "GET",
        "/api/review-runs/{run_id}/status",
        ("run_id",),
        "Read run coverage and one bounded page of the frozen inventory.",
    ),
    "review-terminology": (
        "GET",
        "/api/review-runs/{run_id}/terminology",
        ("run_id",),
        "Inspect frozen working-draft terminology occurrences and alignment limitations.",
    ),
    "review-context": (
        "POST",
        "/api/review-runs/{run_id}/segments/{segment_id}/contexts",
        ("run_id", "segment_id"),
        "Open immutable source-first review or verification context.",
    ),
    "review-page": (
        "POST",
        "/api/review-contexts/{context_id}/pages",
        ("context_id",),
        "Retrieve and record one bounded source or reveal evidence page.",
    ),
    "review-reading": (
        "POST",
        "/api/review-contexts/{context_id}/reading",
        ("context_id",),
        "Retain initial source analysis and truthful prior exposure.",
    ),
    "review-submit": (
        "PUT",
        "/api/review-runs/{run_id}/segments/{segment_id}/review",
        ("run_id", "segment_id"),
        "Submit Question, Alternatives, Evidence and Decision with exact supplied guards.",
    ),
    "review-correct": (
        "POST",
        "/api/review-runs/{run_id}/segments/{segment_id}/corrections",
        ("run_id", "segment_id"),
        "Apply an authorized exact correction through the guarded native draft path.",
    ),
    "review-verify": (
        "POST",
        "/api/review-runs/{run_id}/segments/{segment_id}/verifications",
        ("run_id", "segment_id"),
        "Retain a separately attributed verification of the bound current output.",
    ),
    "review-record": (
        "GET",
        "/api/review-records/{record_id}",
        ("record_id",),
        "Read one authoritative external review record with retained history.",
    ),
}


def register(commands):
    for name, (method, _route, arguments, help_text) in COMMANDS.items():
        parser = commands.add_parser(
            name,
            help=help_text,
            description=help_text
            + (
                " Input JSON is sent unchanged; revision guards and operation_id are never refreshed."
                if method != "GET"
                else ""
            ),
        )
        parser.add_argument("--base-url", default=argparse.SUPPRESS)
        for argument in arguments:
            parser.add_argument(argument, type=int if argument == "segment_id" else str)
        if method != "GET":
            parser.add_argument(
                "--input",
                type=Path,
                required=name != "review-usage",
                help="Native operation JSON, including its stable operation_id and exact revision guards.",
            )
            if name == "review-usage":
                parser.add_argument(
                    "--codex-log",
                    type=Path,
                    help="Read only session identity and token counts from this Codex JSONL log.",
                )
                parser.add_argument("--operation-id", help="Stable ID for a Codex log import.")
                parser.add_argument("--expected-version", type=int, default=0)
                parser.add_argument(
                    "--complete", action="store_true", help="The dedicated review session has ended."
                )
        elif name in {"review-status", "review-runs", "review-terminology"}:
            parser.add_argument("--offset", type=int, default=0)
            parser.add_argument("--limit", type=int, default=20 if name == "review-runs" else 50)
    collect = commands.add_parser(
        EVIDENCE_COMMAND, help="Collect and verify all pages of one review evidence stage."
    )
    collect.add_argument("--base-url", default=argparse.SUPPRESS)
    collect.add_argument("context_id")
    collect.add_argument("stage", choices=("source", "reveal"))
    collect.add_argument("--operation-id", required=True)
    collect.add_argument("--output", type=Path, required=True)


def collect(client, args, request, error, key, write_output):
    path = f"/api/review-contexts/{quote(args.context_id, safe='')}/pages"
    offset, context_ref, total = 0, None, None
    items, seen = [], set()
    fragments, metadata = [], None
    while offset is not None:
        operation_id = key(args.operation_id, f"review:{args.context_id}:{args.stage}:{offset}")
        page = request(
            client,
            "POST",
            path,
            operation_id=operation_id,
            json={"operation_id": operation_id, "stage": args.stage, "offset": offset, "limit": 50},
        )
        if context_ref is None:
            context_ref, total = page["context_ref"], page["total"]
        parts = page["items"]
        end = offset + len(parts)
        next_offset = end if end < total else None
        if (
            page["context_id"] != args.context_id
            or page["stage"] != args.stage
            or page["offset"] != offset
            or page["context_ref"] != context_ref
            or page["total"] != total
            or end > total
            or page["next_offset"] != next_offset
            or (not parts and next_offset is not None)
        ):
            raise error(
                "REVIEW_CONTEXT_INCOMPLETE", "Evidence pagination did not match the retained context."
            )
        for item in parts:
            fields = {
                name: value
                for name, value in item.items()
                if name not in {"content", "content_fragment", "part", "parts", "encoding"}
            }
            reference_id = fields["reference_id"]
            if item.get("encoding") == "json-fragment":
                if not fragments:
                    metadata = (fields, item["parts"])
                if metadata != (fields, item["parts"]) or item["part"] != len(fragments) + 1:
                    raise error(
                        "REVIEW_CONTEXT_INCOMPLETE", "Evidence fragments are missing or out of order."
                    )
                fragments.append(item["content_fragment"])
                if len(fragments) < item["parts"]:
                    continue
                content = json.loads("".join(fragments))
                fragments.clear()
            elif not fragments and item["part"] == item["parts"] == 1:
                content = item["content"]
            else:
                raise error("REVIEW_CONTEXT_INCOMPLETE", "Evidence fragments are missing or out of order.")
            if reference_id in seen or digest(json_bytes(content)) != fields["record_ref"]:
                raise error("HASH_MISMATCH", "Evidence does not match its unique retained reference.")
            seen.add(reference_id)
            items.append({**fields, "content": content})
        offset = next_offset
    if fragments:
        raise error("REVIEW_CONTEXT_INCOMPLETE", "Evidence ended with an incomplete fragment.")
    output = {
        "context_id": args.context_id,
        "context_ref": context_ref,
        "stage": args.stage,
        "items": items,
        "supplied_not_consulted": True,
    }
    write_output(args.output, json_bytes(output) + b"\n")
    return {
        "context_id": args.context_id,
        "context_ref": context_ref,
        "stage": args.stage,
        "output": str(args.output),
        "items": len(items),
        "parts": total,
    }


def execute(client, args, request, error):
    method, route, arguments, _help = COMMANDS[args.command]
    path = route.format(**{name: quote(str(getattr(args, name)), safe="") for name in arguments})
    if method == "GET":
        if args.command in {"review-status", "review-runs", "review-terminology"}:
            path += f"?offset={args.offset}&limit={args.limit}"
        return request(client, method, path)
    if args.command == "review-usage" and args.codex_log:
        from .token_usage import codex_session_usage

        if args.input or not args.operation_id:
            raise error("ARGUMENT_ERROR", "Use --codex-log with --operation-id and without --input.")
        with args.codex_log.open("rb") as source:
            session_id, usage = codex_session_usage(source)
        if not session_id or usage is None:
            raise error(
                "USAGE_UNAVAILABLE",
                "No usable cumulative token count and session ID were found in the Codex log.",
            )
        return request(
            client,
            method,
            path,
            operation_id=args.operation_id,
            json={
                "operation_id": args.operation_id,
                "expected_version": args.expected_version,
                "external_session_id": session_id,
                "usage": usage.model_dump(),
                "complete": args.complete,
                "source": "codex_session_log",
            },
        )
    if args.input is None:
        raise error("ARGUMENT_ERROR", "Supply --input or --codex-log for the external usage report.")
    try:
        body = json.loads(args.input.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise error(
            "SCHEMA_INVALID", "The input file must contain a native external-review JSON object."
        ) from exc
    if not isinstance(body, dict):
        raise error("SCHEMA_INVALID", "The input file must contain a native external-review JSON object.")
    # The backend validates all fields, authority and guards. Never inspect current
    # state or alter a request to make a stale operation succeed on retry.
    operation_id = body.get("operation_id")
    return request(
        client, method, path, operation_id=operation_id if isinstance(operation_id, str) else None, json=body
    )
