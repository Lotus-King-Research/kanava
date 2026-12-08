"""Pinned Git LFS transport: offline cache reads, exact pointers, verified payloads."""

from __future__ import annotations

import json
import re
from pathlib import Path

from .completed_series_markdown import need
from .integrity import digest, json_bytes

TRANSPORT_PATH = "transport/git-lfs.json"
POINTER_ROOT = "transport/git-lfs-pointers/"
SELECTION_PATH = "transport/selection.json"
LFS_HEADER = b"version https://git-lfs.github.com/spec/v1"
POINTER = re.compile(
    rb"version https://git-lfs.github.com/spec/v1\noid sha256:([0-9a-f]{64})\nsize (0|[1-9][0-9]*)\n"
)


def parse_pointer(raw, path):
    match = POINTER.fullmatch(raw)
    need(match is not None, path, "Malformed pinned Git LFS pointer.", "COMPLETED_SCHEMA")
    return match[1].decode("ascii"), int(match[2])


def cached_payload(repo, pointer, path):
    """Read only the exact existing object; never invoke Git LFS, fetch or credentials."""
    oid, size = parse_pointer(pointer, path)
    cache = Path(repo) / ".git" / "lfs" / "objects"
    candidate = cache / oid[:2] / oid[2:4] / oid
    # Do not follow a cache entry redirected outside its explicitly authorized directory.
    need(candidate.resolve().is_relative_to(cache.resolve()), path, "LFS object escapes its local cache.")
    try:
        with candidate.open("rb") as stream:
            raw = stream.read(size + 1)
    except FileNotFoundError:
        need(
            False,
            path,
            f"Pinned LFS object {oid} is not present in the local cache; no fetch attempted.",
            "COMPLETED_MISSING",
        )
    need(
        len(raw) == size and digest(raw) == oid,
        path,
        "Local LFS object differs from pinned SHA-256 or size.",
        "HASH_MISMATCH",
    )
    return raw


def resolve_assets(files, repo, revision, paths, *, resolve_local_lfs=False):
    """Attach resolved payloads with separately labelled original transport blobs."""
    entries = []
    for path in paths:
        pointer = files[path]
        if not pointer.startswith(LFS_HEADER):
            continue
        need(
            resolve_local_lfs,
            path,
            "Pinned asset is Git LFS; enable --resolve-local-lfs for verified offline cache reads.",
            "COMPLETED_MISSING",
        )
        oid, size = parse_pointer(pointer, path)
        raw = cached_payload(repo, pointer, path)
        pointer_path = POINTER_ROOT + path
        need(pointer_path not in files, pointer_path, "Transport pointer path collision.")
        files[pointer_path] = pointer
        files[path] = raw
        entries.append(
            {
                "git_path": path,
                "git_commit": revision,
                "pointer_path": pointer_path,
                "pointer_sha256": digest(pointer),
                "oid_sha256": oid,
                "size": size,
                "payload_path": path,
            }
        )
    if entries:
        files[TRANSPORT_PATH] = json_bytes(
            {"schema": "kanava-series-transport/1", "source_repository": Path(repo).name, "entries": entries}
        )
    return entries


def validate_transport(files, adapter, spec):
    from .completed_series_assets import LFS_POINTERS
    from .completed_validation import safe_path, unique_object

    expected = LFS_POINTERS.get(adapter, {})
    if not expected:
        need(TRANSPORT_PATH not in files, TRANSPORT_PATH, "Unexpected LFS transport inventory.")
        return []
    need(
        TRANSPORT_PATH in files,
        TRANSPORT_PATH,
        "Pinned LFS transport provenance is missing.",
        "COMPLETED_MISSING",
    )
    transport = json.loads(files[TRANSPORT_PATH], object_pairs_hook=unique_object)
    need(
        transport.get("schema") == "kanava-series-transport/1"
        and transport.get("source_repository") == spec["repo"],
        TRANSPORT_PATH,
        "Wrong LFS transport identity.",
    )
    entries = transport["entries"]
    need(
        len(entries) == len(expected) and {e["git_path"] for e in entries} == set(expected),
        TRANSPORT_PATH,
        "LFS transport inventory differs from the pinned pointers.",
    )
    for entry in entries:
        path = safe_path(entry["git_path"])
        pointer_path = safe_path(entry["pointer_path"])
        need(
            entry["git_commit"] == spec["revision"]
            and entry["payload_path"] == path
            and pointer_path == POINTER_ROOT + path,
            path,
            "The LFS pointer path or commit does not match.",
        )
        need(
            pointer_path in files and path in files,
            path,
            "LFS pointer or payload is missing.",
            "COMPLETED_MISSING",
        )
        pointer = files[pointer_path]
        oid, size = parse_pointer(pointer, pointer_path)
        need(
            digest(pointer) == expected[path]["pointer_sha256"] == entry["pointer_sha256"]
            and oid == expected[path]["oid_sha256"] == entry["oid_sha256"]
            and size == expected[path]["size"] == entry["size"],
            path,
            "LFS pointer differs from pinned transport provenance.",
            "HASH_MISMATCH",
        )
        raw = files[path]
        need(
            len(raw) == size and digest(raw) == oid,
            path,
            "LFS payload differs from pinned SHA-256 or size.",
            "HASH_MISMATCH",
        )
    need(
        {p for p in files if p.startswith(POINTER_ROOT)} == {POINTER_ROOT + p for p in expected},
        TRANSPORT_PATH,
        "Unmapped LFS pointer blobs.",
    )
    return entries
