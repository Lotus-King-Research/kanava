"""Thin external-review commands. The API owns guards, receipts and workflow state."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import quote

# command: method, API route, path arguments, short help
COMMANDS = {
    "review-start": ("POST", "/api/projects/{project_id}/review-runs", ("project_id",),
                     "Start a finite external review run for an existing edition."),
    "review-runs": ("GET", "/api/projects/{project_id}/review-runs", ("project_id",),
                    "List retained external review runs for a project."),
    "review-session": ("POST", "/api/review-runs/{run_id}/sessions", ("run_id",),
                       "Retain the actual external reviewer identity and execution session."),
    "review-status": ("GET", "/api/review-runs/{run_id}/status", ("run_id",),
                      "Read run coverage and one bounded page of the frozen inventory."),
    "review-terminology": ("GET", "/api/review-runs/{run_id}/terminology", ("run_id",),
                           "Inspect frozen working-draft terminology occurrences and alignment limitations."),
    "review-context": ("POST", "/api/review-runs/{run_id}/segments/{segment_id}/contexts", ("run_id", "segment_id"),
                       "Open immutable source-first review or verification context."),
    "review-page": ("POST", "/api/review-contexts/{context_id}/pages", ("context_id",),
                    "Retrieve and record one bounded source or reveal evidence page."),
    "review-reading": ("POST", "/api/review-contexts/{context_id}/reading", ("context_id",),
                       "Retain initial source analysis and truthful prior exposure."),
    "review-submit": ("PUT", "/api/review-runs/{run_id}/segments/{segment_id}/review", ("run_id", "segment_id"),
                      "Submit Question, Alternatives, Evidence and Decision with exact supplied guards."),
    "review-correct": ("POST", "/api/review-runs/{run_id}/segments/{segment_id}/corrections", ("run_id", "segment_id"),
                       "Apply an authorized exact correction through the guarded native draft path."),
    "review-verify": ("POST", "/api/review-runs/{run_id}/segments/{segment_id}/verifications", ("run_id", "segment_id"),
                      "Retain a separately attributed verification of the bound current output."),
    "review-record": ("GET", "/api/review-records/{record_id}", ("record_id",),
                      "Read one authoritative external review record with retained history."),
}


def register(commands):
    for name, (method, _route, arguments, help_text) in COMMANDS.items():
        parser = commands.add_parser(name, help=help_text,
            description=help_text + (" Input JSON is sent unchanged; revision guards and operation_id are never refreshed."
                                     if method != "GET" else ""))
        parser.add_argument("--base-url", default=argparse.SUPPRESS)
        for argument in arguments:
            parser.add_argument(argument, type=int if argument == "segment_id" else str)
        if method != "GET":
            parser.add_argument("--input", type=Path, required=True,
                                help="Native operation JSON, including its stable operation_id and exact revision guards.")
        elif name in {"review-status", "review-runs", "review-terminology"}:
            parser.add_argument("--offset", type=int, default=0)
            parser.add_argument("--limit", type=int, default=20 if name == "review-runs" else 50)


def execute(client, args, request, error):
    method, route, arguments, _help = COMMANDS[args.command]
    path = route.format(**{name: quote(str(getattr(args, name)), safe="") for name in arguments})
    if method == "GET":
        if args.command in {"review-status", "review-runs", "review-terminology"}:
            path += f"?offset={args.offset}&limit={args.limit}"
        return request(client, method, path)
    try:
        body = json.loads(args.input.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise error("SCHEMA_INVALID", "The input file must contain a native external-review JSON object.") from exc
    if not isinstance(body, dict):
        raise error("SCHEMA_INVALID", "The input file must contain a native external-review JSON object.")
    # The backend validates all fields, authority and guards. Never inspect current
    # state or alter a request to make a stale operation succeed on retry.
    operation_id = body.get("operation_id")
    return request(client, method, path,
                   operation_id=operation_id if isinstance(operation_id, str) else None, json=body)
