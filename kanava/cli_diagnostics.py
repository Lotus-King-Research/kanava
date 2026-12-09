"""Bounded diagnostics from Codex's local rollout trace."""

from __future__ import annotations

import json
import re
from collections import deque
from pathlib import Path

TRACE_DIRECTORY = "codex-trace"
_TRACE_READ_LIMIT = 256 * 1024
_RESPONSE_READ_LIMIT = 2 * 1024 * 1024
_PAYLOAD_PATH = re.compile(r"payloads/[0-9]+\.json")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_INFERENCE_EVENTS = {"inference_started", "inference_completed", "inference_failed", "inference_cancelled"}
_OUTPUT_ITEM = re.compile(
    rb'^[^\n]* DEBUG codex_core::stream_events_utils: Output item item_type="(reasoning|message)"'
    rb'(?: item_id="([A-Za-z0-9_.:-]+)")?',
    re.MULTILINE,
)
_INFERENCE_FAILURES = (
    ("selected model is at capacity", "model_capacity"),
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


def trace_metadata(trace_dir: Path, *, event_limit=12) -> dict:
    """Keep lifecycle milestones and correlation IDs; never load trace payload files."""
    events = deque(maxlen=event_limit)
    thread_id = None
    truncated = False
    try:
        paths = iter(trace_dir.glob("trace-*/trace.jsonl"))
        path = next(paths, None)
        if path is None:
            return {"trace_available": False}
        with path.open("rb") as stream:
            dropping = False
            while line := stream.readline(_TRACE_READ_LIMIT + 1):
                if dropping or len(line) > _TRACE_READ_LIMIT:
                    truncated = True
                    dropping = not line.endswith(b"\n")
                    continue
                try:
                    entry = json.loads(line)
                except (UnicodeError, ValueError):
                    continue  # An interrupted CLI may leave a partial final line.
                if not isinstance(entry, dict) or entry.get("schema_version") not in (1, 2):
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
                    event["failure"] = next(
                        (code for marker, code in _INFERENCE_FAILURES if marker in error.lower()), "other"
                    )
                events.append(event)
    except OSError:
        return {"trace_available": False}
    return {
        "trace_available": True,
        "trace_truncated": truncated,
        "thread_id": thread_id,
        "inference_events": list(events),
    }


def inference_usage(trace_dir: Path, thread_id: str) -> list[tuple[int, int]]:
    """Read per-request usage from a complete trace for the same CLI thread."""
    try:
        (path,) = trace_dir.glob("trace-*/trace.jsonl")
        with path.open("rb") as stream:
            raw = stream.read(_TRACE_READ_LIMIT + 1)
        if len(raw) > _TRACE_READ_LIMIT:
            return []
        events = [json.loads(line) for line in raw.splitlines() if line.strip()]
        if not events or events[-1]["payload"]["type"] != "recording_completed":
            return []
        usage_by_call = {}
        payloads = path.parent.resolve() / "payloads"
        for event in events:
            payload = event["payload"]
            if payload["type"] != "inference_completed":
                continue
            call_id = payload["inference_call_id"]
            relative = payload["response_payload"]["path"]
            if (
                event["schema_version"] != 2
                or event["thread_id"] != thread_id
                or not _ID.fullmatch(call_id)
                or call_id in usage_by_call
                or not _PAYLOAD_PATH.fullmatch(relative)
            ):
                return []
            response = (path.parent / relative).resolve()
            if response.parent != payloads:
                return []
            with response.open("rb") as stream:
                data = stream.read(_RESPONSE_READ_LIMIT + 1)
            if len(data) > _RESPONSE_READ_LIMIT:
                return []
            usage = json.loads(data)["token_usage"]
            counts = usage["input_tokens"], usage["output_tokens"]
            if any(type(count) is not int or count <= 0 for count in counts):
                return []
            usage_by_call[call_id] = counts
        return list(usage_by_call.values())
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        return []


def transport_recovery_started(trace_dir: Path) -> bool:
    events = trace_metadata(trace_dir).get("inference_events", [])
    return bool(
        events
        and events[-1]["kind"] in {"inference_started", "inference_completed"}
        and any(
            event.get("failure")
            in {
                'websocket_idle_timeout',
                'websocket_send_timeout',
                'http_stream_idle_timeout',
                'stream_disconnected',
            }
            for event in events[:-1]
        )
    )


def model_capacity_wait_seconds(events: list[dict], observed_at: float) -> float:
    started = waiting = None
    total = 0
    for event in events:
        at = event['at_unix_ms'] / 1000
        if event['kind'] == 'inference_started':
            if waiting is not None:
                total += max(0, at - waiting)
                waiting = None
            started = at
        elif event['kind'] == 'inference_failed' and event.get('failure') == 'model_capacity':
            waiting = started if started is not None else at
    return total + (max(0, observed_at - waiting) if waiting is not None else 0)
