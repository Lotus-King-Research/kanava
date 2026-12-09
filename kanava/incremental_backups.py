"""Automatic restore points share compressed blocks in one transactional SQLite file."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
import zipfile
import zlib
from contextlib import closing, contextmanager, nullcontext
from itertools import batched
from pathlib import Path

from .contracts import BackupManifest
from .errors import KanavaError, fail
from .integrity import digest, json_bytes

STORE = "automatic.kanava-store"
BLOCK = 64 * 1024
GROUP = 128  # Share unchanged sections of the block index between restore points.


def invalid():
    fail("BACKUP_INTEGRITY", "The automatic backup is missing or damaged.")


@contextmanager
def connect(path, *, write=False, recover=False):
    if path.is_symlink() or (not write and not path.is_file()):
        invalid()
    try:
        if write and not path.exists():
            try:
                path.touch(mode=0o600, exist_ok=False)
            except FileExistsError:
                invalid()
        mode = "rw" if write or recover else "ro"
        with closing(sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True, timeout=30)) as db, db:
            db.execute("PRAGMA trusted_schema=OFF")
            if write:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE IF NOT EXISTS blocks(hash TEXT PRIMARY KEY, data BLOB NOT NULL)")
                db.execute(
                    "CREATE TABLE IF NOT EXISTS snapshots(id TEXT PRIMARY KEY, data BLOB, sha TEXT, "
                    "added INTEGER, created TEXT)"
                )
            yield db
    except (sqlite3.DatabaseError, zlib.error, ValueError, KeyError, TypeError) as exc:
        fail("BACKUP_INTEGRITY", f"Cannot read or write the automatic backup store ({type(exc).__name__}).")


def unpack(data, key):
    decoder = zlib.decompressobj()
    raw = decoder.decompress(data, BLOCK + 1)
    if len(raw) > BLOCK or not decoder.eof or decoder.unused_data or digest(raw) != key:
        invalid()
    return raw


def fetch(db, key):
    row = db.execute("SELECT data FROM blocks WHERE hash=?", (key,)).fetchone()
    if not row:
        invalid()
    return unpack(row[0], key)


def file_keys(db, groups):
    for group in groups:
        keys = fetch(db, group)
        if not keys or len(keys) % 32 or len(keys) > GROUP * 32:
            invalid()
        for offset in range(0, len(keys), 32):
            yield keys[offset : offset + 32].hex()


def receipt(path, task, manifest, sha, added):
    return dict(
        archive_path=str(path),
        archive_id=task.task_id,
        archive_sha256=sha,
        archive_bytes=added,
        content_checkpoint=manifest.content_checkpoint,
    )


def read(db, point, row, *, task=None, archive=None, check_stop=lambda: None):
    if not row:
        invalid()
    data, sha, _ = row
    if digest(data) != sha or (task and task.archive_sha256 and task.archive_sha256 != sha):
        invalid()
    index = json.loads(data)
    manifest = BackupManifest.model_validate(index["manifest"])
    if manifest.archive_id != point or (task and manifest.library_id != task.library_id):
        invalid()
    for entry in manifest.files:
        size, checksum = 0, hashlib.sha256()
        with archive.open(entry.path, "w", force_zip64=True) if archive else nullcontext() as output:
            for key in file_keys(db, index["blocks"][entry.path]):
                check_stop()
                raw = fetch(db, key)
                size += len(raw)
                checksum.update(raw)
                if output:
                    output.write(raw)
        if size != entry.size or checksum.hexdigest() != entry.sha256:
            invalid()
    if archive:
        archive.writestr("manifest.json", json_bytes(manifest))
    return manifest


def lookup(db, point):
    return db.execute("SELECT data,sha,added FROM snapshots WHERE id=?", (point,)).fetchone()


def existing(path, task, check_stop):
    if not path.exists():
        return None
    with connect(path, recover=True) as db:
        # A first interrupted transaction may have left an empty SQLite file.
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='snapshots'").fetchone():
            return None
        if row := lookup(db, task.task_id):
            manifest = read(db, task.task_id, row, task=task, check_stop=check_stop)
            return receipt(path, task, manifest, row[1], row[2])
    return None


def save(path, task, capture, check_stop):
    with connect(path, write=True) as db:
        blocks = {}
        added = 0

        def put(raw):
            nonlocal added
            key = digest(raw)
            row = db.execute("SELECT data FROM blocks WHERE hash=?", (key,)).fetchone()
            if row:
                unpack(row[0], key)
            else:
                data = zlib.compress(raw, 1)
                db.execute("INSERT INTO blocks VALUES (?,?)", (key, data))
                added += len(data)
            return key

        def store(name, chunks):
            blocks[name] = [
                put(b"".join(bytes.fromhex(put(raw)) for raw in group)) for group in batched(chunks, GROUP)
            ]

        manifest = capture(store, BLOCK)
        data = json_bytes({"manifest": manifest.model_dump(), "blocks": blocks})
        sha = digest(data)
        added += len(data)
        check_stop()
        db.execute(
            "INSERT INTO snapshots VALUES (?,?,?,?,?)", (task.task_id, data, sha, added, manifest.created_at)
        )
    return receipt(path, task, manifest, sha, added)


def export(path, point, target, *, task=None):
    with (
        connect(path) as db,
        zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive,
    ):
        read(db, point, lookup(db, point), task=task, archive=archive)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Recover portable archives without the original library.")
    parser.add_argument("store", type=Path)
    parser.add_argument("--point", help="Restore point ID. Omit to list available points.")
    parser.add_argument("--output", type=Path, help="New .kanava file")
    args = parser.parse_args(argv)
    if bool(args.point) != bool(args.output):
        parser.error("Supply --point and --output together.")
    path = args.store.absolute()
    try:
        if not args.point:
            with connect(path) as db:
                for point, created in db.execute("SELECT id,created FROM snapshots ORDER BY created"):
                    print(created, point)
        else:
            with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
                archive = Path(tmp) / "portable.kanava"
                export(path, args.point, archive)
                os.link(archive, args.output)
    except (KanavaError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
