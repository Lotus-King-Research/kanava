"""Publish linear, lossless backup checkpoints without changing the local history."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

from .errors import fail
from .integrity import json_bytes

LIMIT = 32 * 1024**2
TREE_LIMIT = 32 * 1024**2  # Leave headroom under the remote's 50 MiB tree limit.
PARTS = "manifest.parts"
FORMAT = "kanava-manifest-parts-1"
MAPPING = "refs/kanava/transport/"
BATCH = 8


def split_manifest(raw):
    """Anchor cuts in the numerous hex hashes so an insertion need not shift every later part."""
    start = 0
    while start < len(raw):
        stop = min(start + 4 * 1024**2, len(raw))
        boundary = raw.find(b"0000", start + 512 * 1024, stop)
        if boundary >= 0:
            stop = boundary + 4
        yield f"{PARTS}/{start:012d}", raw[start:stop]
        start = stop


def manifest_files(raw):
    if len(raw) > LIMIT:
        names = []
        for name, part in split_manifest(raw):
            names.append(name)
            yield name, part
        raw = json_bytes({"format": FORMAT, "parts": names, "sha256": hashlib.sha256(raw).hexdigest()})
    yield "manifest.json", raw


def load_manifest(directory: Path):
    manifest = json.loads((directory / "manifest.json").read_bytes())
    if manifest.get("format") != FORMAT:
        return manifest
    raw = bytearray()
    for name in manifest.get("parts", []):
        path = directory / name
        if (
            name != f"{PARTS}/{len(raw):012d}"
            or path.is_symlink()
            or path.parent.is_symlink()
            or not path.is_file()
        ):
            fail("BACKUP_INTEGRITY", "A backup index part is missing or invalid.")
        raw.extend(path.read_bytes())
    if hashlib.sha256(raw).hexdigest() != manifest.get("sha256"):
        fail("BACKUP_INTEGRITY", "The backup index failed its checksum.")
    return json.loads(raw)


def git(checkout, *args, data=None):
    return subprocess.check_output(["git", "-C", str(checkout), *args], input=data)


def row_bucket(filename: bytes) -> str:
    # Row keys include sequential numbers and shared prefixes as well as hashes.
    return hashlib.sha256(filename).hexdigest()[:2]


def partition_rows(checkout, oid):
    """Keep row blobs and manifest names intact, even for checkpoints already waiting to be pushed."""
    groups = {}
    for item in git(checkout, "ls-tree", "-z", oid).split(b"\0"):
        if not item:
            continue
        meta, name = item.split(b"\t", 1)
        if not meta.startswith(b"100644 blob "):
            fail("BACKUP_CONFLICT", "Expected regular files in the backup row directory.")
        group = groups.setdefault(row_bucket(name).encode(), bytearray())
        group.extend(item)
        group.append(0)
    return write_tree(
        checkout,
        {
            name: b"040000 tree " + git(checkout, "mktree", "-z", data=data).strip()
            for name, data in groups.items()
        },
    )


def tree(checkout, oid, depth=0):
    """Visit library roots and their row tables. Reuse all other Git trees."""
    entries = {}
    for item in git(checkout, "ls-tree", "-z", oid).split(b"\0"):
        if item:
            meta, name = item.split(b"\t", 1)
            entries[name] = meta
    changed = False
    for name, meta in list(entries.items()):
        mode, kind, child = meta.split()
        if depth == 4 and kind == b"tree":
            if int(git(checkout, "cat-file", "-s", child)) > TREE_LIMIT:
                entries[name] = b"040000 tree " + partition_rows(checkout, child)
                changed = True
        elif kind == b"tree" and (
            (depth == 0 and name == b"accounts") or depth in (1, 2) or (depth == 3 and name == b"rows")
        ):
            replacement = tree(checkout, child, depth + 1)
            if replacement != child:
                entries[name] = b" ".join((mode, kind, replacement))
                changed = True
        elif depth == 3 and name == b"manifest.json" and int(git(checkout, "cat-file", "-s", child)) > LIMIT:
            if PARTS.encode() in entries:
                fail("BACKUP_CONFLICT", "The backup already contains an index parts directory.")
            parts = {}
            for filename, payload in manifest_files(git(checkout, "cat-file", "blob", child)):
                blob = git(checkout, "hash-object", "-w", "--stdin", data=payload).strip()
                if filename == "manifest.json":
                    entries[name] = b"100644 blob " + blob
                else:
                    parts[Path(filename).name.encode()] = b"100644 blob " + blob
            entries[PARTS.encode()] = b"040000 tree " + write_tree(checkout, parts)
            changed = True
    return write_tree(checkout, entries) if changed else oid


def write_tree(checkout, entries):
    data = b"".join(meta + b"\t" + name + b"\0" for name, meta in entries.items())
    return git(checkout, "mktree", "-z", data=data).strip()


def transport_commit(checkout, source, previous, published):
    original = git(checkout, "cat-file", "commit", source)
    header, message = original.split(b"\n\n", 1)
    lines = header.splitlines()
    if [line[7:].decode() for line in lines if line.startswith(b"parent ")] != (
        [previous] if previous else []
    ):
        fail("BACKUP_CONFLICT", "The backup history is not a linear continuation of the remote checkpoint.")
    old_tree = lines[0].removeprefix(b"tree ")
    new_tree = tree(checkout, old_tree)
    if new_tree == old_tree and previous == published:
        return source
    lines[0] = b"tree " + new_tree
    if previous:
        lines[1] = b"parent " + published.encode()
    raw = b"\n".join(lines) + b"\n\n" + message.rstrip() + b"\n\nKanava-Source: " + source.encode() + b"\n"
    result = git(checkout, "hash-object", "-t", "commit", "-w", "--stdin", data=raw).strip().decode()
    # Save before network I/O so an interrupted push can resume from the remote tip.
    git(checkout, "update-ref", MAPPING + source, result)
    return result


def publish(checkout):
    remote = git(checkout, "ls-remote", "origin", "refs/heads/main").split()
    published = remote[0].decode() if remote else None
    mappings = git(checkout, "for-each-ref", "--format=%(objectname) %(refname:strip=3)", MAPPING)
    sources = dict(line.split() for line in mappings.decode().splitlines())
    previous = sources.get(published, published)
    head = git(checkout, "rev-parse", "HEAD").strip().decode()
    if previous:
        git(checkout, "merge-base", "--is-ancestor", previous, head)
    pending = git(checkout, "rev-list", "--reverse", f"{previous}..{head}" if previous else head)
    batch = []
    commits = pending.decode().splitlines()
    for index, source in enumerate(commits):
        published = transport_commit(checkout, source, previous, published)
        previous = source
        batch.append(published)
        if len(batch) == BATCH or index == len(commits) - 1:
            push(checkout, batch)
            batch = []
    return published


def push(checkout, batch):
    try:
        subprocess.run(
            [
                "git",
                "-C",
                str(checkout),
                "-c",
                "pack.threads=1",
                "-c",
                "pack.windowMemory=128m",
                "push",
                "-q",
                "origin",
                batch[-1] + ":refs/heads/main",
            ],
            check=True,
            timeout=600 if len(batch) == 1 else 180,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        if len(batch) == 1:
            raise
        middle = len(batch) // 2
        push(checkout, batch[:middle])
        push(checkout, batch[middle:])
