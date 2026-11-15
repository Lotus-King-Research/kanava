"""Bounded metadata from Codex's local rollout trace, without its payloads."""
from __future__ import annotations

import json
import re
from collections import deque
from pathlib import Path

TRACE_DIRECTORY = "codex-trace"
_TRACE_READ_LIMIT = 256 * 1024
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_INFERENCE_EVENTS = {"inference_started", "inference_completed", "inference_failed", "inference_cancelled"}
_OUTPUT_ITEM = re.compile(
    rb'^[^\n]* DEBUG codex_core::stream_events_utils: Output item item_type="(reasoning|message)"'
    rb'(?: item_id="([A-Za-z0-9_.:-]+)")?', re.MULTILINE,
)
_INFERENCE_FAILURES = (
    ("idle timeout waiting for websocket", "websocket_idle_timeout"),
    ("idle timeout sending websocket", "websocket_send_timeout"),
    ("idle timeout waiting for sse", "http_stream_idle_timeout"),
    ("stream disconnected before completion", "stream_disconnected"),
    ("stream closed before response.completed", "stream_disconnected"),
)


def completed_output_items(stderr: bytes) -> dict:
    """Count completed provider items even if exec's JSONL has no final message."""
    items: dict[str, int] = {}
    seen = set()
    for match in _OUTPUT_ITEM.finditer(stderr):
        kind = match[1].decode("ascii")
        if identifier := match[2]:
            if identifier in seen:
                continue
            seen.add(identifier)
        items[kind] = items.get(kind, 0) + 1
    return items


def trace_metadata(trace_dir: Path) -> dict:
    """Keep lifecycle milestones and correlation IDs; never load trace payload files."""
    events = deque(maxlen=12)
    thread_id = None
    try:
        paths = iter(trace_dir.glob("trace-*/trace.jsonl"))
        path = next(paths, None)
        if path is None:
            return {"trace_available": False}
        with path.open("rb") as stream:
            trace = stream.read(_TRACE_READ_LIMIT + 1)
    except OSError:
        return {"trace_available": False}
    truncated = len(trace) > _TRACE_READ_LIMIT
    for line in trace[:_TRACE_READ_LIMIT].splitlines():
        try:
            entry = json.loads(line)
        except (UnicodeError, ValueError):
            continue  # An interrupted CLI may leave a partial final line.
        if not isinstance(entry, dict) or entry.get("schema_version") != 1:
            continue
        payload = entry.get("payload")
        if not isinstance(payload, dict):
            continue
        candidate = entry.get("thread_id")
        if not thread_id and isinstance(candidate, str) and _ID.fullmatch(candidate):
            thread_id = candidate
        kind, at = payload.get("type"), entry.get("wall_time_unix_ms")
        if not isinstance(kind, str) or kind not in _INFERENCE_EVENTS or type(at) is not int:
            continue
        event = {"kind": kind, "at_unix_ms": at}
        for key in ("upstream_request_id", "response_id"):
            identifier = payload.get(key)
            if isinstance(identifier, str) and _ID.fullmatch(identifier):
                event[key] = identifier
        if payload.get("partial_response_payload"):
            event["partial_response"] = True
        if kind == "inference_failed" and isinstance(error := payload.get("error"), str):
            event["failure"] = next((code for marker, code in _INFERENCE_FAILURES if marker in error.lower()), "other")
        events.append(event)
    return {"trace_available": True, "trace_truncated": truncated, "thread_id": thread_id,
            "inference_events": list(events)}


def transport_recovery_started(trace_dir: Path) -> bool:
    events = trace_metadata(trace_dir).get("inference_events", [])
    return bool(events and events[-1]["kind"] in {"inference_started", "inference_completed"}
                and any(event.get("failure") not in {None, "other"} for event in events[:-1]))
