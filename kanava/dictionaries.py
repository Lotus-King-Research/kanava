"""Pinned Padma lookup with immutable resource files and isolated, lazy SQLite indexes."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import sqlite3
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path

import httpx

from .contracts import (
    Diagnostic,
    DictionaryCatalog,
    DictionaryCatalogEntry,
    DictionaryPreferences,
    DictionaryResource,
)
from .errors import KanavaError, fail
from .integrity import digest
from .storage import identity, now
from .vendor.padma.DictionaryLookup import DictionaryLookup
from .vendor.padma.utils.check_if_wylie import check_if_wylie

DATA_REPOSITORY = "https://github.com/Lotus-King-Research/Padma-Dictionary-Data"
RAW_BASE = "https://raw.githubusercontent.com/Lotus-King-Research/Padma-Dictionary-Data/"
API_BASE = "https://api.github.com/repos/Lotus-King-Research/Padma-Dictionary-Data/"
MAX_DOWNLOAD = 128 * 1024 * 1024
MAX_EXPANDED = 512 * 1024 * 1024
INDEX_PROFILE = {
    "schema_version": 1,
    "profile_id": "padma-tsv-sqlite-1",
    "sqlite_version": sqlite3.sqlite_version,
    "encoding": "utf-8-sig",
    "delimiter": "\t",
    "header": ["Tibetan", "Description"],
    "empty_rows": "skip empty headword/description, report count",
    "entry_identity": "one-based logical CSV row including header",
    "query": "literal case-sensitive equality/substrings; trigram candidate index",
    "fts_detail": "column",
    "duplicate_headwords": (
        "retain each row; upstream compatibility result may collapse duplicate partial-match keys"
    ),
}


class ResourceFiles:
    """Files are immutable content-addressed dependencies, included by portable backup."""

    def __init__(self, directory):
        self.root = Path(directory) / "resources" / "objects"
        self.root.mkdir(parents=True, exist_ok=True)
        self.staging = self.root.parent / "staging"
        self.staging.mkdir(exist_ok=True)
        self.verified = {}

    @staticmethod
    def hash(path):
        sha = hashlib.sha256()
        with Path(path).open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                sha.update(block)
        return sha.hexdigest()

    def put(self, path):
        path = Path(path)
        sha = self.hash(path)
        destination = self.root / sha
        with path.open("rb") as handle:
            os.fsync(handle.fileno())
        if destination.exists():
            try:
                self.get(sha)
                path.unlink()
            except KanavaError:
                quarantine = self.staging / ("damaged-" + sha + "-" + identity())
                os.replace(destination, quarantine)
                os.replace(path, destination)
                self.verified.pop(sha, None)
        else:
            # Only complete fsynced files acquire a content address.
            os.replace(path, destination)
            fd = os.open(self.root, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        return sha, destination.stat().st_size

    def get(self, sha):
        if not re.fullmatch("[0-9a-f]{64}", sha):
            fail("RESOURCE_HASH_MISMATCH", "Invalid resource file identity.")
        path = self.root / sha
        if not path.is_file() or path.is_symlink():
            fail(
                "RESOURCE_MISSING",
                "A retained dictionary file is missing. Reinstall or restore its exact resource version.",
                409,
            )
        stat = path.stat()
        signature = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
        if self.verified.get(sha) != signature:
            if self.hash(path) != sha:
                fail(
                    "RESOURCE_CACHE_CORRUPT", "A cached dictionary file failed its retained hash check.", 409
                )
            self.verified[sha] = signature
        return path

    def temporary(self, suffix=""):
        fd, path = tempfile.mkstemp(prefix="resource-", suffix=suffix, dir=self.staging)
        os.close(fd)
        return Path(path)


class IndexedPadma(DictionaryLookup):
    """Run upstream dispatch/conversion; override only network loading and query storage."""

    def __init__(self, resources, files, offset, limit):
        self.dictionaries = {resource.label: resource for resource in resources}
        self.files, self.offset, self.limit = files, offset, limit
        self.records, self.counts = [], {}
        self.normalized_query = ""

    def _query(self, query, dictionary, partial_match=False, fuzzy_match=False, description_match=False):
        if fuzzy_match:
            fail(
                "SCHEMA_INVALID",
                "Dictionary matching is exact, partial, or description; memory has approximate matching.",
            )
        self.normalized_query = query
        resource = self.dictionaries[dictionary]
        column = "definition" if description_match else "headword"
        clauses, args = [], []
        if partial_match or description_match:
            if len(query) >= 3:
                # A single trigram is supported with FTS detail=column. Exact literal filtering is
                # authoritative.
                term = query[:3].replace('"', '""')
                clauses.append("entry_no IN (SELECT rowid FROM search WHERE search MATCH ?)")
                args.append(f'{column}:"{term}"')
            clauses.append(f"instr({column},?)>0")
        else:
            clauses.append("headword=?")
        args.append(query)
        path = self.files.get(resource.index_sha256)
        with sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True) as db:
            db.row_factory = sqlite3.Row
            where = " AND ".join(clauses)
            total = db.execute("SELECT count(*) FROM entries WHERE " + where, args).fetchone()[0]
            self.counts[dictionary] = total
            skip = min(self.offset, total)
            self.offset -= skip
            rows = (
                db.execute(
                    "SELECT entry_no,headword,definition FROM entries WHERE "
                    + where
                    + " ORDER BY entry_no LIMIT ? OFFSET ?",
                    [*args, self.limit, skip],
                ).fetchall()
                if self.limit
                else []
            )
            for row in rows:
                self.records.append(
                    {
                        "entry_id": resource.resource_id + ":" + str(row["entry_no"]),
                        "entry_number": row["entry_no"],
                        "source_label": resource.label,
                        "source_title": resource.title,
                        "headword": row["headword"],
                        "description": row["definition"],
                        "resource_id": resource.resource_id,
                        "catalog_id": resource.catalog_id,
                        "data_revision": resource.data_revision,
                        "data_sha256": resource.raw_sha256,
                        "index_sha256": resource.index_sha256,
                        "lookup_profile_ref": resource.lookup_profile_ref,
                        "matched_text": query,
                        "match_field": column,
                    }
                )
            self.limit -= len(rows)
            # Preserve upstream public return shape while the adapter retains all row identities separately.
            if partial_match or description_match:
                return {row["headword"]: row["definition"] for row in rows}
            return {query: [row["definition"] for row in rows]}


class Dictionaries:
    def __init__(self, workspace):
        self.w, self.r = workspace, workspace.repo
        self.files = ResourceFiles(self.r.directory)
        self.transport = None  # Injectable HTTP transport for isolated integration tests.
        with self.r.transaction() as db:
            package_root = Path(__file__).parent / "vendor"
            resources = []
            for name in ["padma", "pyewts"]:
                meta = json.loads((package_root / name / "PROVENANCE.json").read_text())
                patches = {p["path"]: p["sha256"] for p in meta.get("patches", [])}
                for item in meta["files"]:
                    data = (package_root / name / item["path"]).read_bytes()
                    if digest(data) != patches.get(item["path"], item["sha256"]):
                        fail(
                            "INTEGRITY_CHECK_FAILED",
                            f"The bundled {name} lookup code differs from its provenance.",
                            500,
                        )
                    resources.append({"name": name + "/" + item["path"], "ref": self.r.artifact(db, data)})
                resources.append({"name": name + "/PROVENANCE.json", "ref": self.r.artifact(db, meta)})
                if (package_root / name / "LICENSE").exists():
                    resources.append(
                        {
                            "name": name + "/LICENSE",
                            "ref": self.r.artifact(db, (package_root / name / "LICENSE").read_bytes()),
                        }
                    )
            self.lookup_profile_ref = self.r.artifact(
                db,
                {
                    "schema_version": 1,
                    "profile_id": "padma-indexed-1",
                    "package_commit": "eae8cd6aae13931f8744ca2970b12050323e6545",
                    "pyewts_version": "0.2.0",
                    "resources": resources,
                    "query_normalization": (
                        "upstream trim; auto Wylie conversion adds final tsheg; source is never normalized"
                    ),
                    "literal_matching": True,
                    "duplicate_entries": "all original row identities retained",
                },
            )
            self.index_profile_ref = self.r.artifact(db, INDEX_PROFILE)
            current, _ = self.r.setting(db, "global", "dictionary_catalog", None)
            if current is None:
                root = Path(__file__).parent / "resources" / "padma"
                tree = json.loads((root / "tree.json").read_text())
                self.store_catalog(db, (root / "dictionaries.csv").read_bytes(), tree, activate=True)

    def store_catalog(self, db, data, tree, *, activate):
        commit = tree.get("commit", "")
        if not re.fullmatch("[0-9a-f]{40}", commit):
            fail("RESOURCE_FORMAT_INVALID", "The catalog must bind to an exact repository commit.")
        try:
            rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
        except (UnicodeError, csv.Error) as exc:
            fail("RESOURCE_FORMAT_INVALID", f"The dictionary catalog is not valid UTF-8 CSV: {exc}")
        files = {item["path"]: item for item in tree.get("files", [])}
        entries, labels = [], set()
        for row in rows:
            if set(row) != {"Name", "Title", "Label"}:
                fail("RESOURCE_FORMAT_INVALID", "The catalog needs Name, Title and Label columns.")
            filename = row["Name"]
            if (
                not filename
                or "/" in filename
                or "\\" in filename
                or filename in {".", ".."}
                or not filename.endswith((".csv", ".csv.zip"))
            ):
                fail(
                    "RESOURCE_FORMAT_INVALID",
                    "Catalog filenames must identify a CSV or CSV ZIP in the data directory.",
                )
            item = files.get("data/" + filename)
            if item is None or item.get("type", "blob") != "blob":
                fail("RESOURCE_FORMAT_INVALID", "A catalog file is missing from the pinned repository tree.")
            if row["Label"] in labels:
                fail("RESOURCE_FORMAT_INVALID", "Dictionary labels must be distinct within a catalog.")
            labels.add(row["Label"])
            entries.append(
                DictionaryCatalogEntry(
                    label=row["Label"],
                    title=row["Title"],
                    filename=filename,
                    git_blob_sha=item["sha"],
                    download_bytes=item["size"],
                )
            )
        if not entries or len(entries) > 100:
            fail("RESOURCE_FORMAT_INVALID", "The catalog must contain between one and 100 sources.")
        csv_item = files.get("data/dictionaries.csv")
        if (
            csv_item
            and hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest() != csv_item["sha"]
        ):
            fail("RESOURCE_HASH_MISMATCH", "Catalog CSV does not match its pinned Git tree.")
        catalog_id = "catalog_" + digest(commit + ":" + digest(data))[:32]
        if db.execute("SELECT 1 FROM records WHERE id=?", (catalog_id,)).fetchone():
            catalog = self.r.load(db, catalog_id, DictionaryCatalog, "dictionary_catalog")
        else:
            catalog = DictionaryCatalog(
                catalog_id=catalog_id,
                repository=DATA_REPOSITORY,
                commit=commit,
                csv_ref=self.r.artifact(db, data),
                tree_ref=self.r.artifact(db, tree),
                entries=entries,
                created_at=now(),
            )
            self.r.record(db, catalog_id, "dictionary_catalog", catalog)
        if activate:
            _, version = self.r.setting(db, "global", "dictionary_catalog", None)
            self.r.save_setting(db, "global", "dictionary_catalog", {"catalog_id": catalog_id}, version)
        return catalog

    def catalog(self, db, catalog_id=None):
        if catalog_id is None:
            selected, _ = self.r.setting(db, "global", "dictionary_catalog")
            catalog_id = selected["catalog_id"]
        return self.r.load(db, catalog_id, DictionaryCatalog, "dictionary_catalog")

    def binding(self, db, catalog_id, label):
        key = "dictionary_binding:" + catalog_id + ":" + label
        return self.r.setting(db, "global", key, None)

    def select(self, db, catalog_id, label, resource_id, expected_version):
        resource = self.r.load(db, resource_id, DictionaryResource, "dictionary_resource")
        if (resource.catalog_id, resource.label) != (catalog_id, label):
            fail("TARGET_MISMATCH", "This dictionary version belongs to another source or catalog.")
        self.files.get(resource.raw_sha256)
        self.files.get(resource.index_sha256)
        self.r.save_setting(
            db,
            "global",
            "dictionary_binding:" + catalog_id + ":" + label,
            {"resource_id": resource_id},
            expected_version,
        )

    def preferences(self, db):
        data, version = self.r.setting(db, "global", "dictionary_preferences", {})
        return DictionaryPreferences.model_validate(data), version

    def overview(self):
        with self.r.connection() as db:
            catalog = self.catalog(db)
            preferences, version = self.preferences(db)
            sources = []
            _, catalog_version = self.r.setting(db, "global", "dictionary_catalog")
            catalogs = [
                self.r.load(db, row[0], DictionaryCatalog, "dictionary_catalog").model_dump()
                for row in db.execute(
                    "SELECT id FROM records WHERE kind='dictionary_catalog' ORDER BY created_at DESC"
                )
            ]
            all_versions = [
                self.r.load(db, row[0])
                for row in db.execute("SELECT id FROM records WHERE kind='dictionary_resource'")
            ]
            for entry in catalog.entries:
                binding, binding_version = self.binding(db, catalog.catalog_id, entry.label)
                resource = (
                    self.r.load(db, binding["resource_id"], DictionaryResource, "dictionary_resource")
                    if binding
                    else None
                )
                state, error = "missing", None
                if resource:
                    try:
                        self.files.get(resource.raw_sha256)
                        self.files.get(resource.index_sha256)
                        state = "installed"
                    except KanavaError as exc:
                        state = "damaged"
                        error = exc.payload()
                duplicates = [
                    other.label
                    for other in catalog.entries
                    if other.label != entry.label and other.git_blob_sha == entry.git_blob_sha
                ]
                versions = [
                    v
                    for v in all_versions
                    if v["catalog_id"] == catalog.catalog_id and v["label"] == entry.label
                ]
                sources.append(
                    {
                        **entry.model_dump(),
                        "state": state,
                        "error": error,
                        "resource": resource.model_dump() if resource else None,
                        "binding_version": binding_version,
                        "identical_catalog_sources": duplicates,
                        "versions": versions,
                    }
                )
            return {
                "catalog": catalog.model_dump(),
                "catalog_version": catalog_version,
                "catalogs": catalogs,
                "sources": sources,
                "preferences": {"data": preferences.model_dump(), "version": version},
                "lookup_profile_ref": self.lookup_profile_ref,
            }

    def fetch(
        self,
        url,
        destination,
        *,
        cancel=lambda: False,
        progress=lambda count, total: None,
        max_bytes=MAX_DOWNLOAD,
    ):
        if not (url.startswith(RAW_BASE) or url.startswith(API_BASE)):
            fail("RESOURCE_NETWORK", "Dictionary acquisition is limited to its declared upstream repository.")
        try:
            with httpx.Client(
                transport=self.transport,
                timeout=httpx.Timeout(60, connect=15),
                follow_redirects=False,
                headers={"User-Agent": "Kanava-local-dictionaries", "Accept-Encoding": "identity"},
            ) as client:
                with client.stream("GET", url) as response:
                    if response.status_code != 200:
                        fail("RESOURCE_NETWORK", f"Dictionary download returned HTTP {response.status_code}.")
                    total = int(response.headers.get("content-length", "0"))
                    if total > max_bytes:
                        fail("RESOURCE_TOO_LARGE", "The dictionary exceeds the resource download limit.")
                    count = 0
                    with Path(destination).open("wb") as handle:
                        for chunk in response.iter_bytes(256 * 1024):
                            if cancel():
                                fail("RESOURCE_CANCELLED", "Dictionary acquisition was cancelled.")
                            count += len(chunk)
                            if count > max_bytes:
                                fail(
                                    "RESOURCE_TOO_LARGE",
                                    "The dictionary exceeds the resource download limit.",
                                )
                            handle.write(chunk)
                            progress(count, total)
                        handle.flush()
                        os.fsync(handle.fileno())
                    if total and count != total:
                        fail("RESOURCE_NETWORK", "The dictionary download ended before its declared length.")
            return count
        except (httpx.HTTPError, OSError, ValueError) as exc:
            fail("RESOURCE_NETWORK", f"Dictionary acquisition failed: {exc}")

    def refresh_catalog(self, cancel=lambda: False, expected_version=None):
        if expected_version is None:
            with self.r.connection() as db:
                _, expected_version = self.r.setting(db, "global", "dictionary_catalog")
        paths = []
        try:

            def request_json(url):
                path = self.files.temporary(".json")
                paths.append(path)
                self.fetch(url, path, cancel=cancel, max_bytes=4 * 1024 * 1024)
                return json.loads(path.read_bytes())

            revision = request_json(API_BASE + "commits/main")["sha"]
            if not re.fullmatch("[0-9a-f]{40}", revision):
                fail("RESOURCE_FORMAT_INVALID", "Upstream returned an invalid commit identity.")
            response = request_json(API_BASE + "git/trees/" + revision + "?recursive=1")
            if response.get("truncated"):
                fail("RESOURCE_FORMAT_INVALID", "Upstream returned an incomplete catalog tree.")
            tree = {
                "commit": revision,
                "files": [
                    item
                    for item in response["tree"]
                    if item["path"].startswith("data/") and item["type"] == "blob"
                ],
            }
            path = self.files.temporary(".csv")
            paths.append(path)
            self.fetch(
                RAW_BASE + revision + "/data/dictionaries.csv", path, cancel=cancel, max_bytes=1024 * 1024
            )
            with self.r.transaction() as db:
                if cancel():
                    fail("RESOURCE_CANCELLED", "Catalog refresh was cancelled before acceptance.")
                catalog = self.store_catalog(db, path.read_bytes(), tree, activate=False)
                _, version = self.r.setting(db, "global", "dictionary_catalog")
                if version == expected_version:
                    self.r.save_setting(
                        db, "global", "dictionary_catalog", {"catalog_id": catalog.catalog_id}, version
                    )
                return catalog
        finally:
            for path in paths:
                path.unlink(missing_ok=True)

    @contextmanager
    def tsv_stream(self, raw_path):
        if zipfile.is_zipfile(raw_path):
            with zipfile.ZipFile(raw_path) as archive:
                entries = [entry for entry in archive.infolist() if not entry.is_dir()]
                if (
                    len(entries) != 1
                    or not entries[0].filename.lower().endswith(".csv")
                    or entries[0].flag_bits & 1
                    or entries[0].file_size > MAX_EXPANDED
                ):
                    fail(
                        "RESOURCE_FORMAT_INVALID",
                        "A dictionary archive must contain one unencrypted CSV within the size limit.",
                    )
                if (
                    any(part in {".", ".."} for part in Path(entries[0].filename).parts)
                    or Path(entries[0].filename).is_absolute()
                ):
                    fail("RESOURCE_FORMAT_INVALID", "Unsafe dictionary archive member name.")
                with archive.open(entries[0]) as binary:
                    with io.TextIOWrapper(binary, encoding="utf-8-sig", newline="") as text:
                        yield text
        else:
            if Path(raw_path).stat().st_size > MAX_EXPANDED:
                fail("RESOURCE_TOO_LARGE", "Expanded dictionary exceeds the index size limit.")
            with Path(raw_path).open(encoding="utf-8-sig", newline="") as text:
                yield text

    def build_index(self, raw_sha, *, cancel=lambda: False, progress=lambda count: None):
        raw_path = self.files.get(raw_sha)
        index = self.files.temporary(".sqlite3")
        count, skipped = 0, 0
        try:
            with sqlite3.connect(index) as db:
                db.executescript(
                    "PRAGMA journal_mode=OFF;\n"
                    "                    CREATE TABLE entries(entry_no INTEGER PRIMARY KEY,headword TEXT NOT "
                    "NULL,definition TEXT NOT NULL);\n"
                    "                    CREATE INDEX headwords ON entries(headword);\n"
                    "                    CREATE VIRTUAL TABLE search USING fts5(headword,definition,"
                    "content='entries',content_rowid='entry_no',tokenize='trigram',detail='column');"
                )
                with self.tsv_stream(raw_path) as stream:
                    csv.field_size_limit(MAX_EXPANDED)
                    reader = csv.reader(stream, delimiter="\t", strict=True)
                    header = next(reader, None)
                    if header != ["Tibetan", "Description"]:
                        fail(
                            "RESOURCE_FORMAT_INVALID",
                            "A Padma dictionary needs Tibetan and Description tab-separated headers.",
                        )
                    for row_number, row in enumerate(reader, 2):
                        if row_number % 1000 == 0 and cancel():
                            fail("RESOURCE_CANCELLED", "Dictionary indexing was cancelled.")
                        if not row:
                            skipped += 1
                            continue
                        if len(row) != 2:
                            fail(
                                "RESOURCE_FORMAT_INVALID",
                                f"Dictionary row {row_number} has {len(row)} columns; expected two.",
                            )
                        headword, definition = row
                        if not headword or not definition:
                            skipped += 1
                            continue
                        if "\0" in headword or "\0" in definition:
                            fail(
                                "RESOURCE_FORMAT_INVALID",
                                f"Dictionary row {row_number} contains a NUL character.",
                            )
                        db.execute("INSERT INTO entries VALUES(?,?,?)", (row_number, headword, definition))
                        db.execute(
                            "INSERT INTO search(rowid,headword,definition) VALUES(?,?,?)",
                            (row_number, headword, definition),
                        )
                        count += 1
                        if count % 1000 == 0:
                            progress(count)
                    if count == 0:
                        fail("RESOURCE_FORMAT_INVALID", "The dictionary contains no usable entries.")
                db.execute("INSERT INTO search(search) VALUES('optimize')")
                db.commit()
                if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    fail(
                        "INTEGRITY_CHECK_FAILED", "The new dictionary index failed its integrity check.", 500
                    )
            index_hash, index_bytes = self.files.put(index)
            return index_hash, index_bytes, count, skipped
        except (UnicodeError, csv.Error, zipfile.BadZipFile, sqlite3.Error) as exc:
            fail("RESOURCE_FORMAT_INVALID", f"The dictionary could not be indexed: {exc}")
        finally:
            index.unlink(missing_ok=True)

    def install(
        self,
        catalog_id,
        label,
        expected_version,
        *,
        raw_import_sha=None,
        filename="",
        cancel=lambda: False,
        download_progress=lambda count, total: None,
        index_progress=lambda count: None,
    ):
        with self.r.connection() as db:
            catalog = self.catalog(db, catalog_id)
            entry = next((e for e in catalog.entries if e.label == label), None)
            if entry is None:
                fail("RESOURCE_FORMAT_INVALID", "This dictionary is absent from the selected catalog.")
            existing = [
                self.r.load(db, row[0], DictionaryResource, "dictionary_resource")
                for row in db.execute("SELECT id FROM records WHERE kind='dictionary_resource'")
            ]
        raw_path = self.files.temporary()
        source_url = RAW_BASE + catalog.commit + "/data/" + entry.filename
        try:
            prior = (
                next(
                    (
                        r
                        for r in existing
                        if r.catalog_id == catalog_id
                        and r.label == label
                        and r.origin == "download"
                        and r.data_revision == catalog.commit
                        and r.index_profile_ref == self.index_profile_ref
                    ),
                    None,
                )
                if raw_import_sha is None
                else None
            )
            if prior:
                try:
                    self.files.get(prior.raw_sha256)
                    self.files.get(prior.index_sha256)
                except KanavaError:
                    prior = None
            if prior:
                resource = prior
            else:
                if raw_import_sha is None:
                    self.fetch(source_url, raw_path, cancel=cancel, progress=download_progress)
                    blob = hashlib.sha1(b"blob " + str(raw_path.stat().st_size).encode() + b"\0")
                    with raw_path.open("rb") as handle:
                        for block in iter(lambda: handle.read(1024 * 1024), b""):
                            blob.update(block)
                    if (
                        raw_path.stat().st_size != entry.download_bytes
                        or blob.hexdigest() != entry.git_blob_sha
                    ):
                        fail(
                            "RESOURCE_HASH_MISMATCH",
                            "Downloaded dictionary does not match the selected repository revision.",
                        )
                    raw_sha, raw_bytes = self.files.put(raw_path)
                else:
                    raw_sha, raw_bytes = raw_import_sha, self.files.get(raw_import_sha).stat().st_size
                reused = next(
                    (
                        r
                        for r in existing
                        if r.raw_sha256 == raw_sha and r.index_profile_ref == self.index_profile_ref
                    ),
                    None,
                )
                if reused:
                    try:
                        self.files.get(reused.index_sha256)
                    except KanavaError:
                        reused = None
                index_sha, index_bytes, count, skipped = (
                    (reused.index_sha256, reused.index_bytes, reused.entry_count, reused.skipped_empty_rows)
                    if reused
                    else self.build_index(raw_sha, cancel=cancel, progress=index_progress)
                )
                diagnostics = []
                if skipped:
                    diagnostics.append(
                        Diagnostic(
                            code="DICTIONARY_EMPTY_ROWS",
                            path=label,
                            message=(
                                f"{skipped} rows without a headword/description were excluded; "
                                "raw data is retained."
                            ),
                            severity="notice",
                        )
                    )
                duplicates = [
                    e.label
                    for e in catalog.entries
                    if e.label != label and e.git_blob_sha == entry.git_blob_sha
                ]
                if duplicates and raw_import_sha is None:
                    diagnostics.append(
                        Diagnostic(
                            code="DICTIONARY_IDENTICAL_SOURCE",
                            path=label,
                            message="Upstream catalog file is identical to: " + ", ".join(duplicates),
                            severity="notice",
                        )
                    )
                resource = DictionaryResource(
                    resource_id=identity("dictionary_"),
                    catalog_id=catalog_id,
                    label=label,
                    title=entry.title,
                    origin="import" if raw_import_sha else "download",
                    source_url=None if raw_import_sha else source_url,
                    supplied_filename=filename if raw_import_sha else entry.filename,
                    data_revision="import:" + raw_sha if raw_import_sha else catalog.commit,
                    raw_sha256=raw_sha,
                    raw_bytes=raw_bytes,
                    index_sha256=index_sha,
                    index_bytes=index_bytes,
                    index_profile_ref=self.index_profile_ref,
                    lookup_profile_ref=self.lookup_profile_ref,
                    entry_count=count,
                    skipped_empty_rows=skipped,
                    diagnostics=diagnostics,
                    created_at=now(),
                )
            self.files.get(resource.raw_sha256)
            self.files.get(resource.index_sha256)
            with self.r.transaction() as db:
                if cancel():
                    fail("RESOURCE_CANCELLED", "Dictionary installation was cancelled before acceptance.")
                self.r.record(db, resource.resource_id, "dictionary_resource", resource)
                current, version = self.binding(db, catalog_id, label)
                if version == expected_version:
                    self.select(db, catalog_id, label, resource.resource_id, version)
                elif not current or current["resource_id"] != resource.resource_id:
                    self.r.event(
                        db,
                        resource.resource_id,
                        "dictionary.candidate_retained",
                        {"reason": "The selected resource changed while this version was acquired."},
                    )
            return resource
        finally:
            raw_path.unlink(missing_ok=True)

    def search_in(
        self, db, query, *, sources=None, mode="exact", catalog_id=None, limit=50, offset=0, project_id=None
    ):
        from .dictionary_access import constrain
        from .storage import AUDIT_ACTOR

        if project_id is not None or AUDIT_ACTOR.get() == 'agent':
            sources = constrain(self.r, db, project_id, sources)
        if mode not in {"exact", "partial", "description"} or not query.strip() or len(query) > 1000:
            fail(
                "SCHEMA_INVALID",
                "Dictionary search needs 1–1,000 characters and an exact, partial, or description mode.",
            )
        catalog = self.catalog(db, catalog_id)
        from_preferences = sources is None
        if sources is None:
            preferences, _ = self.preferences(db)
            sources = preferences.selected_sources
        chosen = [entry.label for entry in catalog.entries] if sources is None else sources
        unknown = set(chosen) - {entry.label for entry in catalog.entries}
        if (unknown and not from_preferences) or len(chosen) != len(set(chosen)):
            fail("SCHEMA_INVALID", "Choose distinct source labels present in the current dictionary catalog.")
        selected = []
        unavailable = []
        for label in chosen:
            if label in unknown:
                unavailable.append(
                    {
                        "source_label": label,
                        "state": "not_in_catalog",
                        "message": (
                            "Saved source is absent from this catalog. Its retained catalog/version remains "
                            "available."
                        ),
                    }
                )
                continue
            binding, _ = self.binding(db, catalog.catalog_id, label)
            if not binding:
                unavailable.append(
                    {
                        "source_label": label,
                        "state": "missing",
                        "message": "This dictionary has not been installed.",
                    }
                )
                continue
            resource = self.r.load(db, binding["resource_id"], DictionaryResource, "dictionary_resource")
            try:
                self.files.get(resource.index_sha256)
                self.files.get(resource.raw_sha256)
            except KanavaError as exc:
                unavailable.append({"source_label": label, "state": "damaged", "message": str(exc)})
                continue
            selected.append(resource)
        normalized = query.strip() if mode == "description" else check_if_wylie(query.strip())
        adapter = IndexedPadma(selected, self.files, max(0, offset), max(1, min(limit, 100)))
        if selected:
            result = adapter.lookup(
                query,
                sources=[r.label for r in selected],
                partial_match=mode == "partial",
                description_match=mode == "description",
            )
            if (
                not isinstance(result, dict)
                or set(result) != {r.label for r in selected}
                or any(not isinstance(value, dict) for value in result.values())
            ):
                fail(
                    "RESOURCE_FORMAT_INVALID", "The Padma lookup dispatcher returned an invalid result shape."
                )
            if normalized != adapter.normalized_query:
                fail("RESOURCE_FORMAT_INVALID", "The Padma adapter and upstream query conversion disagree.")
        matched = sum(adapter.counts.values())
        return {
            "query": query,
            "normalized_query": normalized,
            "mode": mode,
            "catalog_id": catalog.catalog_id,
            "lookup_profile_ref": self.lookup_profile_ref,
            "state": "no_sources_selected"
            if not chosen
            else "resources_missing"
            if not selected
            else "matches"
            if matched
            else "no_matches",
            "entries": adapter.records,
            "source_counts": adapter.counts,
            "unavailable": unavailable,
            "matched": matched,
            "next_offset": offset + len(adapter.records) if offset + len(adapter.records) < matched else None,
        }

    def search(self, query, **kwargs):
        with self.r.connection() as db:
            return self.search_in(db, query, **kwargs)
