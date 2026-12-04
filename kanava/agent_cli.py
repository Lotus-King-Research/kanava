"""Small JSON command-line adapter for Kanava's supported HTTP operations."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import quote, urlencode

import httpx
from pydantic import ValidationError

from . import agent_connections, agent_review
from .concordance_output import compact_concordance
from .contracts import DraftSave, PublicationRequest


class AgentError(Exception):
    def __init__(self, code, message, **details):
        self.payload = {"code": code, "message": message, **details}
        super().__init__(message)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise AgentError("ARGUMENT_ERROR", message)


def _timeout(value):
    try:
        seconds = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("timeout must be a finite nonnegative number") from exc
    if not math.isfinite(seconds) or seconds < 0:
        raise argparse.ArgumentTypeError("timeout must be a finite nonnegative number")
    return seconds


def _parser():
    parser = Parser(prog="kanava agent", description="Operate Kanava through its native API; output is JSON. Saved connections work across projects and sessions.")
    parser.add_argument("--base-url", help="Exact server origin; defaults to the selected profile, then loopback.")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--profile", help="Saved connection name (otherwise KANAVA_PROFILE or the saved default).")
    selection.add_argument("--no-profile", action="store_true", help="Ignore saved profiles for intentional local or explicit legacy-token use.")
    commands = parser.add_subparsers(dest="command", required=True)
    agent_connections.register(commands)
    api_get = commands.add_parser("api-get", help="GET one native /api/ path, with an optional query, using the selected connection.")
    api_get.add_argument("path")
    api_get.add_argument("--base-url", default=argparse.SUPPRESS)
    gemini_key = commands.add_parser("review-key-set", help="Set the Gemini AI review key from a private file.")
    gemini_key.add_argument("--key-file", type=Path, required=True)
    schema = commands.add_parser("schema", help="List native request schemas, or retrieve one complete JSON Schema by name.")
    schema.add_argument("name", nargs="?", help="Native request model, for example DraftSave or ReviewCorrectionApply.")
    schema.add_argument("--base-url", default=argparse.SUPPRESS)
    agent_review.register(commands)
    concordance = commands.add_parser("concordance", help="Find citable Tibetan witnesses and constructions. See schema ConcordanceQuery.")
    concordance.add_argument("--input", type=Path, required=True)
    concordance.add_argument("--base-url", default=argparse.SUPPRESS)
    concordance.add_argument("--compact", action="store_true", help="Use compact evidence output for agent context.")
    concordance_records = commands.add_parser("concordance-register-records", help="Register citable records on fixed project segments.")
    concordance_records.add_argument("--project-id", required=True)
    concordance_records.add_argument("--input", type=Path, required=True)
    for action in ('inspect', 'validate', 'import', 'export'):
        command = commands.add_parser('completed-' + action,
            help='Completed-work package: ' + ('export retained ORIGINAL input (native edits/history use backup).' if action == 'export' else action + ' through the native API; no translation jobs.'))
        command.add_argument('--base-url', default=argparse.SUPPRESS)
        if action == 'export':
            command.add_argument('package_id')
            command.add_argument('--output', type=Path, required=True)
        else:
            command.add_argument('--input', type=Path, required=True)
        if action == 'import':
            command.add_argument('--operation-id', required=True)
    imported_status = commands.add_parser("imported-status", help="Read what an imported English edition still needs before review.")
    imported_accept = commands.add_parser("imported-accept",
        help="Align imported English with the alignment model and accept it unchanged; no translation, AI review or Ready.")
    for command in (imported_status, imported_accept):
        command.add_argument("edition_id")
        command.add_argument("--base-url", default=argparse.SUPPRESS)
    imported_accept.add_argument("--operation-id", required=True)
    imported_accept.add_argument("--batch-size", type=int, metavar="PASSAGES", choices=range(1, 41),
                                 help="Passages per alignment model call (1–40, default 8).")
    imported_accept.add_argument("--parallel", type=int, choices=range(1, 5),
                                 help="Concurrent alignment calls (1–4, default 2).")
    translate = commands.add_parser("translate", help="Import Tibetan, install policy, and start native processing.")
    translate.add_argument("--url", required=True)
    prepare = commands.add_parser("prepare", help="Import Tibetan and install policy with processing paused.")
    source = prepare.add_mutually_exclusive_group(required=True)
    source.add_argument("--url")
    source.add_argument("--text", type=Path, help="UTF-8 Tibetan source file.")
    for command in (translate, prepare):
        command.add_argument("--policy", type=Path, required=True)
        command.add_argument("--operation-id", required=True)
        command.add_argument("--parallel", type=int, choices=range(1, 17),
                             help="Concurrent passages (default: 4; retries retain the recorded value).")
    for command in (translate, prepare):
        command.add_argument("--word-translation", action="store_true", default=None,
                             help="Include Word translation during project setup.")
        command.add_argument("--no-word-matching", dest="word_matching", action="store_false", default=None,
                             help="Set up the project without word matching: no word links are made or required.")
        command.add_argument("--fully-automatic", action="store_true",
                             help="Enable Auto-translate, Auto-review, Auto-fix, and Final edit.")
        command.add_argument("--auto-fix", nargs="?", const=3, type=int, choices=range(1, 6), metavar="ROUNDS",
                             help="Automatically correct AI findings; default 3 rounds when enabled.")
    start = commands.add_parser("start", help="Translate the selected source of an existing project.")
    start.add_argument("project_id")
    start.add_argument("--policy", type=Path, required=True)
    start.add_argument("--operation-id", required=True)
    start.add_argument("--parallel", type=int, choices=range(1, 17), help="Concurrent passages (default: 4; retries retain the recorded value).")
    for command in (prepare, translate, start):
        command.add_argument("--batch-size", type=int, metavar="PASSAGES", choices=range(1, 101),
                             help="Maximum passages per model batch (1–100).")
    status = commands.add_parser("status", help="Read translation coverage and review readiness.")
    status.add_argument("project_id")
    pipeline = commands.add_parser("pipeline", help="Read project pipeline switches or set one switch.")
    pipeline.add_argument("project_id")
    pipeline.add_argument("--set", nargs=2, metavar=("STAGE", "on|off"))
    pipeline.add_argument("--operation-id")
    usage = commands.add_parser("usage", help="Report model token usage and coverage for a project or library.")
    usage.add_argument("project_id", nargs="?")
    usage.add_argument("--offset", type=int, default=0)
    usage.add_argument("--limit", type=int, default=50)
    usage.add_argument("--base-url", default=argparse.SUPPRESS)
    control = commands.add_parser("control", help="Control an existing processing job.")
    control.add_argument("job_id")
    control.add_argument("action", choices=("pause", "cancel", "resume", "retry"))
    control.add_argument("--expected-state", help="Apply only if the job still has this state.")
    wait = commands.add_parser("wait", help="Wait a bounded time for a project to be ready for human review.")
    wait.add_argument("project_id")
    wait.add_argument("--timeout", type=_timeout, default=60)
    passage = commands.add_parser("passage", help="Inspect exact passage text, findings and proposals.")
    alignments = commands.add_parser("alignments", help="Inspect retained alignment proposals for a passage.")
    commit = commands.add_parser("commit", help="Accept the current aligned draft and queue fresh AI review.")
    save_draft = commands.add_parser("save-draft", help="Save native DraftSave JSON with its exact supplied revision guards.")
    save_draft.add_argument("--input", type=Path, required=True)
    fix = commands.add_parser("fix-passage", help="Queue one agent correction and a fresh AI review.")
    fix.add_argument("--review-event-id", required=True)
    fix.add_argument("--expected-revision", type=int, required=True)
    fix.add_argument("--expected-draft-sequence", type=int, required=True)
    for command in (passage, alignments, commit, save_draft, fix):
        command.add_argument("edition_id")
        command.add_argument("segment_id", type=int)
    proposals = commands.add_parser("accept-proposals", help="Apply explicitly selected suggestions to their draft.")
    proposals.add_argument("proposal_ids", nargs="+")
    alignment = commands.add_parser("accept-alignment", help="Apply an explicitly selected alignment to its draft.")
    alignment.add_argument("request_id")
    for command in (proposals, alignment, commit, fix):
        command.add_argument("--operation-id", required=True)
    commit.add_argument("--expected-sequence", type=int, required=True, help="Exact draft sequence inspected by the caller.")
    commit.add_argument("--expected-parent-revision", type=int, required=True, help="Exact accepted revision inspected by the caller (0 if absent).")
    commit.add_argument("--reason", default="Agent correction")
    phonetics = commands.add_parser("phonetics-generate", help="Generate or compare deterministic LKT phonetics for a passage.")
    phonetics.add_argument("source_id")
    phonetics.add_argument("segment_id", type=int)
    carry = commands.add_parser("carry-forward", help="Read which passages kept their English across a source checkpoint, and why others did not.")
    carry.add_argument("edition_id")
    carry.add_argument("--outcome", choices=("carried", "translate", "kept"))
    carry.add_argument("--after", type=int, default=0, help="Return passages after this segment ID.")
    carry.add_argument("--limit", type=int, default=100)
    carry_run = commands.add_parser("carry-forward-run", help="Carry, or resume carrying, eligible English from the parent edition; edited passages are never overwritten.")
    carry_run.add_argument("edition_id")
    carry_run.add_argument("--operation-id", required=True)
    suggestion = commands.add_parser("use-memory-suggestion", help="Apply one offered translation memory suggestion as a guarded draft (no human Ready).")
    suggestion.add_argument("edition_id")
    suggestion.add_argument("segment_id", type=int)
    suggestion.add_argument("record_id", help="A suggestion record_id from the passage's memory.suggestions.")
    suggestion.add_argument("--operation-id", required=True)
    suggestion.add_argument("--expected-sequence", type=int, required=True, help="Exact draft sequence inspected by the caller.")
    suggestion.add_argument("--expected-parent-revision", type=int, required=True, help="Exact accepted revision inspected by the caller (0 if absent).")
    export = commands.add_parser("export", help="Render and download a publication through the native task queue.")
    export.add_argument("project_id")
    export.add_argument("--input", type=Path, required=True, help="Native PublicationRequest JSON.")
    export.add_argument("--format", choices=("html", "text", "markdown", "docx", "pdf"), required=True)
    export.add_argument("--operation-id", required=True)
    export.add_argument("--output", type=Path, required=True)
    export.add_argument("--timeout", type=_timeout, default=120)
    for command in (translate, prepare, start, status, control, wait, passage, alignments, proposals, alignment,
                    commit, save_draft, fix, phonetics, export, carry, carry_run, suggestion):
        command.add_argument("--base-url", default=argparse.SUPPRESS)
    return parser


def _key(operation_id, step):
    return "agent_" + hashlib.sha256(f"{operation_id}:{step}".encode()).hexdigest()


def _id(value):
    return quote(value, safe="")


def _redact(value, token):
    """Never echo the active credential, including nested server diagnostics."""
    if not token:
        return value
    if isinstance(value, str):
        return value.replace(token, "[credential redacted]")
    if isinstance(value, list):
        return [_redact(item, token) for item in value]
    if isinstance(value, dict):
        return {_redact(key, token): _redact(item, token) for key, item in value.items()}
    return value


def _request(client, method, path, *, operation_id=None, timeout=None, raw=False, **kwargs):
    headers = {"X-Kanava-Client": "agent-cli"}
    if operation_id:
        headers["X-Operation-Id"] = operation_id
    if timeout is not None:
        kwargs["timeout"] = timeout
    response = client.request(method, path, headers=headers, **kwargs)
    if response.is_redirect:
        raise AgentError("API_REDIRECT_REFUSED", "Kanava returned a redirect. Configure the final exact origin explicitly; no redirect was followed.",
                         http_status=response.status_code)
    if response.status_code == 401:
        raise AgentError("AUTHENTICATION_REQUIRED", "Kanava requires a valid credential. The selected grant may be revoked, expired or disabled; check connection-status or reconfigure it explicitly.",
                         http_status=401)
    if raw and response.is_success:
        return response
    authorization = client.headers.get("Authorization", "")
    token = authorization.removeprefix("Bearer ") if authorization.startswith("Bearer ") else ""
    try:
        value = response.json()
    except ValueError as exc:
        raise AgentError("API_RESPONSE_INVALID", "Kanava returned a non-JSON response.",
                         http_status=response.status_code) from exc
    if not response.is_success:
        if isinstance(value, dict):
            safe = _redact(value, token)
            code = safe.get("code", "API_ERROR")
            if not isinstance(code, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", code):
                code = "API_ERROR"
            message = safe.get("message")
            raise AgentError(code, message if isinstance(message, str) else "Kanava rejected the operation.",
                             http_status=response.status_code, diagnostics=safe.get("diagnostics", []))
        raise AgentError("API_ERROR", "Kanava rejected the operation.", http_status=response.status_code)
    # Identity metadata is validated before it can be stored or displayed; a
    # credential echo there must fail validation instead of becoming a label.
    return value if path == "/auth/session" else _redact(value, token)


def _load_policy(args):
    original = args.policy.read_bytes().decode("utf-8")
    try:
        policy = json.loads(original)
    except ValueError as exc:
        raise AgentError("POLICY_INVALID", "The policy file must contain a native PolicyInput JSON object.") from exc
    if not isinstance(policy, dict):
        raise AgentError("POLICY_INVALID", "The policy file must contain a native PolicyInput JSON object.")
    if not args.operation_id.strip():
        raise AgentError("ARGUMENT_ERROR", "operation-id must not be empty")
    return original, policy


def _install_policy(client, args, project_id, original, policy):
    source = _request(client, "POST", "/api/policy-imports/sources",
                      operation_id=_key(args.operation_id, "policy-source"),
                      json={"text": original, "format": "json", "filename": args.policy.name})
    receipt = _receipt(client, args.operation_id, "policy-save")
    if receipt["found"]:
        prior = receipt["result"]["policy"]
        policy_id, revision = prior["policy_id"], prior["revision"] - 1
    else:
        policy_id = "policy_agent_" + hashlib.sha256(project_id.encode()).hexdigest()[:32]
        try:
            revision = _request(client, "GET", f"/api/policies/{policy_id}/history?limit=1")["current_revision"]
        except AgentError as exc:
            if exc.payload.get("http_status") != 404:
                raise
            revision = 0
    policy = {**policy, "scope": "project", "scope_id": project_id, "expected_revision": revision}
    saved = _request(client, "PUT", f"/api/policies/{policy_id}",
                     operation_id=_key(args.operation_id, "policy-save"), json=policy)
    return {"policy_id": policy_id, "policy_revision": saved["policy"]["revision"],
            "policy_source_id": source["source_id"]}


def _parallel(args, job=None):
    if args.parallel is not None:
        return args.parallel
    if job is None:
        return 4
    payload = json.loads(job["payload"]) if isinstance(job["payload"], str) else job["payload"]
    return payload.get("max_parallel_segments", 1)


def _prepare(client, args):
    original, policy = _load_policy(args)
    prior = _receipt(client, args.operation_id, "import")
    previous_job = _request(client, "GET", f"/api/jobs/{_id(prior['result']['job_id'])}/summary")["job"] if prior["found"] else None
    source = {"url": args.url} if args.url is not None else {"text": args.text.read_bytes().decode("utf-8")}
    rounds = args.auto_fix
    retained = prior["result"]["project"] if prior["found"] else {}
    auto_fix = {"enabled": True, "rounds": rounds} if rounds is not None else retained.get("auto_fix")
    include_word = args.word_translation
    if include_word is None:
        include_word = retained.get("include_word_translation")
    word_matching = args.word_matching if args.word_matching is not None else retained.get("word_matching")
    stages = {key: retained[key] for key in ("auto_translate", "auto_review") if key in retained}
    if retained.get("final_edit_cycle"):
        stages["final_edit"] = True
    if args.fully_automatic:
        stages["fully_automatic"] = True
    project = _request(client, "POST", "/api/projects", operation_id=_key(args.operation_id, "import"),
                       json={**source, "auto_process": False, "max_parallel_segments": _parallel(args, previous_job),
                             **stages,
                             **({"auto_fix": auto_fix} if auto_fix else {}),
                             **({"include_word_translation": include_word} if include_word is not None else {}),
                             **({"word_matching": False} if word_matching is False else {}),
                             **_processing(args, prior)})
    project_id, job_id = project["project"]["project_id"], project["job_id"]
    installed = _install_policy(client, args, project_id, original, policy)
    policy_id = installed["policy_id"]
    _request(client, "PUT", f"/api/projects/{_id(project_id)}/glossary",
             operation_id=_key(args.operation_id, "glossary-selection"),
             json={"collection_id": policy_id, "expected_version": 0})
    _request(client, "PUT", f"/api/projects/{_id(project_id)}/shared-policies",
             operation_id=_key(args.operation_id, "shared-policies"),
             json={"collection_ids": [], "expected_version": 0})
    job_path = f"/api/jobs/{_id(job_id)}"
    job = _request(client, "GET", job_path + "/summary")["job"]
    if args.command == "translate" and job["state"] in {"paused", "interrupted"}:
        try:
            job = _request(client, "POST", job_path + "/control",
                           json={"action": "resume", "expected_state": job["state"]})
        except AgentError as exc:
            # Concurrent retries can both read paused; the later one must not restart active/completed work.
            if exc.payload.get("http_status") != 409:
                raise
            job = _request(client, "GET", job_path + "/summary")["job"]
            if job["state"] not in {"queued", "running", "completed"}:
                raise
    return {"project_id": project_id, "source_edition_id": project["source_edition"]["source_edition_id"],
            "edition_ids": [edition["translation_edition_id"] for edition in project["editions"]],
            "job_id": job_id, "job_state": job["state"], **installed,
            "operation_id": args.operation_id}


def _receipt(client, operation_id, step):
    return _request(client, "GET", f"/api/operations/{_key(operation_id, step)}")


def _processing(args, prior):
    size = args.batch_size
    if size is None and prior["found"]:
        result = prior["result"]
        project = result.get("project", {})
        size = result.get("requested_batch_size")
        if project.get("processing", {}).get("mode") == "batch":
            size = project["processing"]["batch_size"]
    return {"processing": {"mode": "batch", "batch_size": size}} if size is not None else {}


def _select_existing(client, args, policy_id):
    choices = (("glossary-selection", "glossary_selection", "glossary", "collection_id", policy_id),
               ("shared-policies", "shared_policies", "shared-policies", "collection_ids", []))
    for step, setting, route, field, wanted in choices:
        current = _request(client, "GET", f"/api/settings/{_id(args.project_id)}/{setting}")
        value = current["data"].get("collection_id") if setting == "glossary_selection" else current["data"]
        if value == wanted:
            continue
        if _receipt(client, args.operation_id, step)["found"]:
            raise AgentError("POLICY_SELECTION_CHANGED", "Project policy selection changed after this operation prepared it. "
                             "Use a new operation-id to begin a new workflow with the supplied policy.")
        _request(client, "PUT", f"/api/projects/{_id(args.project_id)}/{route}",
                 operation_id=_key(args.operation_id, step),
                 json={field: wanted, "expected_version": current["version"]})


def _guard_active_source_jobs(client, project_id, source_id):
    jobs = _request(client, "GET", f"/api/projects/{_id(project_id)}/jobs")
    for job in jobs:
        if job["kind"] != "pipeline" or job["state"] not in {"queued", "running"}:
            continue
        retained = _request(client, "GET", f"/api/jobs/{_id(job['id'])}")["job"]
        payload = json.loads(retained["payload"]) if isinstance(retained["payload"], str) else retained["payload"]
        if payload["source_edition_id"] == source_id and retained["state"] in {"queued", "running"}:
            raise AgentError("PROJECT_PROCESSING", f"Pause the active job with `kanava agent control {job['id']} pause`, "
                             "then retry start to install the policy before processing.", job_id=job["id"])



def _cancel_superseded_jobs(client, project_id, current_job, source_id, version_id, edition_ids):
    covered = set(edition_ids)
    jobs = _request(client, "GET", f"/api/projects/{_id(project_id)}/jobs")
    for item in jobs:
        if (item["id"] == current_job["id"] or item["kind"] != "pipeline"
                or item["state"] not in {"paused", "blocked", "failed", "interrupted"}
                or item["created_at"] > current_job["created_at"]):
            continue
        job = _request(client, "GET", f"/api/jobs/{_id(item['id'])}")["job"]
        payload = json.loads(job["payload"]) if isinstance(job["payload"], str) else job["payload"]
        if (job["state"] not in {"paused", "blocked", "failed", "interrupted"}
                or payload.get("source_edition_id") != source_id or payload.get("text_version_id") != version_id
                or not payload.get("edition_ids") or not set(payload["edition_ids"]) <= covered):
            continue
        _request(client, "POST", f"/api/jobs/{_id(item['id'])}/control",
                 json={"action": "cancel", "expected_state": job["state"]})



def _guideline_collections(client, edition_ids):
    collections = {}
    for eid in edition_ids:
        context = _request(client, "GET", f"/api/editions/{_id(eid)}/policy-context?summary=true")["effective"]
        names = {item["policy_id"]: item["name"] for item in context["collections"]}
        for guide in context["guidelines"]:
            cid = guide["collection_id"]
            if cid not in collections:
                collections[cid] = {"policy_id": cid, "name": names[cid], "edition_ids": []}
            collections[cid]["edition_ids"].append(eid)
    return list(collections.values())


def _start(client, args):
    original, policy = _load_policy(args)
    project = _request(client, "GET", f"/api/projects/{_id(args.project_id)}")
    source_id = project["project"]["selected_source_edition_id"]
    source = next((item for item in project["source_editions"] if item["source_edition_id"] == source_id), None)
    if source is None or source["archived"] or project["project"]["archived"]:
        raise AgentError("PROJECT_NOT_ACTIVE", "Start requires an active project and selected source edition.")
    edition_ids = sorted(item["translation_edition_id"] for item in project["editions"]
                         if not item["archived"] and item["source_edition_id"] == source_id
                         and item["text_version_id"] == source["active_text_version_id"])
    if not edition_ids:
        raise AgentError("NO_ACTIVE_EDITIONS", "The selected source has no active translation editions.")
    prior = _receipt(client, args.operation_id, "process")
    job = None
    if not prior["found"]:
        _guard_active_source_jobs(client, args.project_id, source_id)
    else:
        job = _request(client, "GET", f"/api/jobs/{_id(prior['result']['job_id'])}")["job"]
        if job["project_id"] != args.project_id:
            raise AgentError("IDEMPOTENCY_CONFLICT", "This operation-id belongs to a different project.")
    # Reissue native idempotent operations to reject changed input, even on a completed replay.
    installed = _install_policy(client, args, args.project_id, original, policy)
    if not prior["found"]:
        _select_existing(client, args, installed["policy_id"])
        _guard_active_source_jobs(client, args.project_id, source_id)
    result = _request(client, "POST", f"/api/projects/{_id(args.project_id)}/process",
                      operation_id=_key(args.operation_id, "process"),
                      json={"source_edition_id": source_id, "edition_ids": edition_ids,
                            "max_parallel_segments": _parallel(args, job), **_processing(args, prior)})
    job_id = result["job_id"]
    job = _request(client, "GET", f"/api/jobs/{_id(job_id)}")["job"]
    _cancel_superseded_jobs(client, args.project_id, job, source_id, source["active_text_version_id"], edition_ids)
    guides = _guideline_collections(client, edition_ids)
    return {"project_id": args.project_id, "source_edition_id": source_id, "edition_ids": edition_ids,
            "job_id": job_id, "job_state": job["state"], **installed, "operation_id": args.operation_id,
            "guideline_collection_count": len(guides),
            "additional_guidelines": [item for item in guides if item["policy_id"] != installed["policy_id"]]}


def _passage(client, args):
    return _request(client, "GET", f"/api/editions/{_id(args.edition_id)}/segments/{args.segment_id}")


def _save_draft(client, args):
    try:
        draft = DraftSave.model_validate_json(args.input.read_bytes().decode("utf-8"))
    except ValidationError as exc:
        raise AgentError("SCHEMA_INVALID", "The input file must contain a native DraftSave JSON object.",
                         diagnostics=[{"path": ".".join(map(str, error["loc"])), "message": error["msg"]}
                                      for error in exc.errors()]) from exc
    return _request(client, "PUT", f"/api/editions/{_id(args.edition_id)}/segments/{args.segment_id}/draft",
                    operation_id=draft.operation_id, json=draft.model_dump(mode="json"))


def _commit(client, args):
    return _request(client, "POST", f"/api/editions/{_id(args.edition_id)}/segments/{args.segment_id}/commit",
                    operation_id=args.operation_id, json={"operation_id": args.operation_id,
                        "expected_sequence": args.expected_sequence,
                        "expected_parent_revision": args.expected_parent_revision, "reason": args.reason})


def _status(client, project_id, *, timeout=None):
    return _request(client, "GET", f"/api/projects/{_id(project_id)}/translation-workflow", timeout=timeout)


def _wait(client, args):
    deadline = time.monotonic() + args.timeout
    result = {"project_id": args.project_id}
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            result = _status(client, args.project_id, timeout=min(30, remaining))
        except httpx.TimeoutException:
            # Only an HTTP wait clipped by the exhausted overall budget is a
            # workflow timeout. Earlier transport timeouts remain API failures.
            if remaining > 30 or time.monotonic() < deadline:
                raise
            break
        if result["ready_for_review"] or result["state"] in {"blocked", "revision_required"}:
            return result
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(2, remaining))
    return {**result, "timed_out": True, "error": {"code": "WAIT_TIMEOUT",
            "message": "The project is not ready for review within the requested wait."}}


def _export(client, args):
    request = PublicationRequest.model_validate_json(args.input.read_bytes())
    project_path = f"/api/projects/{_id(args.project_id)}"
    document = _request(client, "POST", project_path + "/publication-documents",
                        operation_id=_key(args.operation_id, "document"), json=request.model_dump(mode="json"))
    task = _request(client, "POST", project_path + "/publication-tasks",
                    json={"operation_id": _key(args.operation_id, "render"),
                          "render": {"document_id": document["document_id"], "formats": [args.format]}})
    deadline = time.monotonic() + args.timeout
    while task["state"] in {"queued", "running"}:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"timed_out": True, "task_id": task["task_id"], "state": task["state"]}
        time.sleep(min(1, remaining))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            continue
        try:
            task = _request(client, "GET", f"/api/publication-tasks/{_id(task['task_id'])}",
                            timeout=min(30, remaining))
        except httpx.TimeoutException:
            if time.monotonic() < deadline:
                raise
    if task["state"] != "completed":
        raise AgentError("PUBLICATION_TASK_INCOMPLETE", "Publication rendering did not complete.",
                         task_id=task["task_id"], state=task["state"], error=task.get("error"))
    publication_id = task["publication_id"]
    response = _request(client, "GET", f"/api/publications/{_id(publication_id)}/outputs/{args.format}", raw=True)
    expected = response.headers.get("ETag")
    content = response.content
    checksum = hashlib.sha256(content).hexdigest()
    if not content or expected != f'"{checksum}"':
        raise AgentError("HASH_MISMATCH", "The downloaded publication differs from its retained output.")
    _write_output(args.output, content)
    return {"publication_id": publication_id, "task_id": task["task_id"],
            "output": str(args.output), "sha256": checksum}


def _write_output(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent) as temporary:
        temporary.write(content)
        temporary.flush()
        try:
            os.link(temporary.name, path)
        except FileExistsError:
            if path.read_bytes() != content:
                raise AgentError("OUTPUT_EXISTS", "Choose a different output path. The existing file differs.") from None


def _execute(client, args):
    if args.command == agent_review.EVIDENCE_COMMAND:
        return agent_review.collect(client, args, _request, AgentError, _key, _write_output)
    if args.command in agent_review.COMMANDS:
        return agent_review.execute(client, args, _request, AgentError)
    if args.command == "api-get":
        return _request(client, "GET", args.path)
    if args.command == "concordance":
        path = "/api/concordance/query" + ("?format=compact" if args.compact else "")
        result = _request(client, "POST", path, json=json.loads(args.input.read_text(encoding="utf-8")))
        return compact_concordance(result) if args.compact and "documents" not in result else result
    if args.command == "concordance-register-records":
        return _request(client, "POST", f"/api/projects/{_id(args.project_id)}/concordance/records",
                        json=json.loads(args.input.read_text(encoding="utf-8")))
    if args.command == "review-key-set":
        if args.key_file.stat().st_mode & 0o077:
            raise AgentError("FILE_ERROR", "The key file must be owner-only.")
        return _request(client, "PUT", "/api/settings/ai-review",
                        json={"api_key": args.key_file.read_text(encoding="ascii").strip()})
    if args.command == "schema":
        return _request(client, "GET", "/api/schemas" + ("/" + _id(args.name) if args.name else ""))
    if args.command.startswith('completed-'):
        action = args.command.removeprefix('completed-')
        if action == 'export':
            result = _request(client, 'GET', f'/api/completed-packages/{_id(args.package_id)}/export')
            with args.output.open('x', encoding='utf-8') as output:
                json.dump(result, output, ensure_ascii=False, sort_keys=True)
            return {'output': str(args.output), 'content': 'original input package; native edits require backup'}
        body = json.loads(args.input.read_text(encoding='utf-8'))
        if action == 'import':
            body = {'operation_id': args.operation_id, 'package': body}
        return _request(client, 'POST', '/api/completed-packages/' + action, json=body, timeout=120)
    if args.command == "imported-status":
        return _request(client, "GET", f"/api/editions/{_id(args.edition_id)}/imported-acceptance")
    if args.command == "imported-accept":
        body = {"operation_id": args.operation_id}
        for name in ("batch_size", "parallel"):
            if getattr(args, name) is not None:
                body[name] = getattr(args, name)
        return _request(client, "POST", f"/api/editions/{_id(args.edition_id)}/imported-acceptance", json=body)
    if args.command in {"prepare", "translate"}:
        return _prepare(client, args)
    if args.command == "start":
        return _start(client, args)
    if args.command == "status":
        return _status(client, args.project_id)
    if args.command == "pipeline":
        path = f"/api/projects/{_id(args.project_id)}/pipeline"
        if args.set is None:
            return _request(client, "GET", path)
        stage, value = args.set
        if stage not in {"auto_translate", "auto_review", "auto_fix", "final_edit", "word_matching"} or value not in {"on", "off"} or not args.operation_id:
            raise AgentError("ARGUMENT_ERROR", "Use --set STAGE on|off and --operation-id for a pipeline update.")
        return _request(client, "PATCH", path,
                        json={"operation_id": args.operation_id, "stage": stage, "enabled": value == "on"})["pipeline"]
    if args.command == "usage":
        scope = f"projects/{_id(args.project_id)}" if args.project_id else "library"
        return _request(client, "GET", f"/api/{scope}/token-usage?offset={args.offset}&limit={args.limit}")
    if args.command == "control":
        body = {"action": args.action}
        if args.expected_state is not None:
            body["expected_state"] = args.expected_state
        return _request(client, "POST", f"/api/jobs/{_id(args.job_id)}/control", json=body)
    if args.command == "phonetics-generate":
        return _request(client, "POST", f"/api/source-editions/{_id(args.source_id)}/phonetics/{args.segment_id}/generate")
    if args.command == "export":
        return _export(client, args)
    if args.command == "passage":
        return _passage(client, args)
    if args.command == "carry-forward":
        query = urlencode({key: value for key, value in (("after", args.after), ("limit", args.limit), ("outcome", args.outcome))
                           if value is not None})
        return _request(client, "GET", f"/api/editions/{_id(args.edition_id)}/carry-forward?{query}")
    if args.command == "carry-forward-run":
        return _request(client, "POST", f"/api/editions/{_id(args.edition_id)}/carry-forward", operation_id=args.operation_id,
                        json={"operation_id": args.operation_id})
    if args.command == "use-memory-suggestion":
        return _request(client, "POST", f"/api/editions/{_id(args.edition_id)}/segments/{args.segment_id}/memory-suggestions",
                        operation_id=args.operation_id, json={"operation_id": args.operation_id, "record_id": args.record_id,
                            "client_id": "agent-cli", "expected_sequence": args.expected_sequence,
                            "expected_parent_revision": args.expected_parent_revision})
    if args.command == "fix-passage":
        return _request(client, "POST", f"/api/editions/{_id(args.edition_id)}/segments/{args.segment_id}/fix",
                        json={"operation_id": args.operation_id, "review_event_id": args.review_event_id,
                              "expected_revision": args.expected_revision,
                              "expected_draft_sequence": args.expected_draft_sequence})
    if args.command == "alignments":
        return _request(client, "GET", f"/api/editions/{_id(args.edition_id)}/segments/{args.segment_id}/alignment-proposals")
    if args.command == "accept-proposals":
        return _request(client, "POST", "/api/proposals/decide", operation_id=args.operation_id,
                        json={"operation_id": args.operation_id, "proposal_ids": args.proposal_ids,
                              "decision": "accept", "client_id": "agent-cli"})
    if args.command == "accept-alignment":
        return _request(client, "POST", f"/api/alignment-proposals/{_id(args.request_id)}/decide",
                        operation_id=args.operation_id, json={"operation_id": args.operation_id,
                              "decision": "accept", "client_id": "agent-cli"})
    if args.command == "save-draft":
        return _save_draft(client, args)
    if args.command == "commit":
        return _commit(client, args)
    return _wait(client, args)


def main(argv=None):
    try:
        args = _parser().parse_args(argv)
        if args.command == "api-get":
            agent_connections.api_path(args.path)  # Validate before opening any credential.
        if args.command in agent_connections.COMMANDS:
            result = agent_connections.execute(args, _request)
        else:
            connection = agent_connections.resolve(args)
            with httpx.Client(base_url=connection.base_url, timeout=30,
                              headers=connection.headers(), follow_redirects=False) as client:
                if connection.profile:
                    agent_connections.verify(client, connection, _request)
                result = _execute(client, args)
        separators = (",", ":") if args.command == "concordance" and args.compact else None
        print(json.dumps(result, ensure_ascii=False, separators=separators))
        return int(isinstance(result, dict) and (result.get("state") in {"blocked", "revision_required"}
                   or result.get("timed_out", False) or result.get("job_state") in {"blocked", "failed", "cancelled"}))
    except (AgentError, agent_connections.ConnectionError) as exc:
        error = exc.payload
    except (OSError, UnicodeError):
        error = {"code": "FILE_ERROR", "message": "A local file operation failed. Check the selected file's existence and permissions."}
    except (httpx.RequestError, httpx.InvalidURL):
        error = {"code": "API_UNAVAILABLE", "message": "Kanava could not be reached at the selected origin. Check connection-status and the server's availability."}
    except (KeyError, TypeError, ValueError):
        error = {"code": "API_RESPONSE_INVALID", "message": "Kanava returned an invalid response or the supplied JSON has an invalid shape."}
    except KeyboardInterrupt:
        error = {"code": "INTERRUPTED", "message": "Client interrupted; server processing continues independently."}
    print(json.dumps({"error": error}, ensure_ascii=False))
    return 1
