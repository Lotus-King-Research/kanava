"""Build a replaceable, library-local index from Tibetan Markdown editions."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from bisect import bisect_left, bisect_right
from collections import Counter
from contextlib import closing
from importlib.metadata import version
from pathlib import Path
from shutil import copyfile
from tempfile import NamedTemporaryFile
from unicodedata import normalize

import yaml

from .backups import fsync_directory
from .concordance_contracts import SHADS
from .errors import fail
from .integrity import digest, json_bytes
from .source_tokenization import PACK_SHA, word_tokens

INDEX_NAME = "concordance.sqlite3"
INDEX_VERSION = 2
WINDOW_SIZE = 200
MAX_MATCH_UNITS = 72
WINDOW_STEP = WINDOW_SIZE - MAX_MATCH_UNITS
MAX_DOCUMENT_BYTES = 32 * 1024 * 1024
TIBETAN = re.compile(r"[\u0f40-\u0f6c]")
UNIT = re.compile(r"[\u0f00\u0f35\u0f37\u0f39\u0f40-\u0f6c\u0f71-\u0fbc]+|[།༎༏༐༑༒༓༔]")
FRONTMATTER = re.compile(r"\A---[ \t]*\r?\n(.*?)^(?:---|\.\.\.)[ \t]*(?:\r?\n|\Z)", re.M | re.S)
REPOSITORY = re.compile(r"[\w.-]+/[\w.-]+", re.ASCII)
GIT_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
PAGE_MARK = re.compile(r"(?m)^<!-- source-page: ([^\r\n<>]{1,80}) -->[ \t]*\r?$")
METADATA = (
    "id",
    "title",
    "title_bo",
    "title_en",
    "title_wylie",
    "work_id",
    "edition_id",
    "edition",
    "witness",
    "collection",
    "series",
    "genre",
    "period",
    "volume",
    "folio",
    "page",
    "coverage",
    "source_url",
    "text_version_id",
)
PROVENANCE = ("provider", "edition", "url", "artifact_url", "locator", "license", "license_url", "credit")
SCHEMA = """
CREATE TABLE manifest (data TEXT NOT NULL);
CREATE TABLE documents (
    id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, sha TEXT NOT NULL,
    metadata TEXT NOT NULL, work_id TEXT, source_id TEXT, collection TEXT,
    first_line INTEGER NOT NULL, body TEXT NOT NULL
);
CREATE TABLE windows (id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL, data TEXT NOT NULL);
CREATE TABLE postings (
    term TEXT NOT NULL, window_id INTEGER NOT NULL,
    PRIMARY KEY (term, window_id)
) WITHOUT ROWID;
CREATE TABLE frequencies (term TEXT PRIMARY KEY, windows INTEGER NOT NULL) WITHOUT ROWID;
"""


def surface_units(text):
    return [(normalize("NFC", match[0]), match.start(), match.end()) for match in UNIT.finditer(text)]


def forms(text):
    return tuple(unit[0] for unit in surface_units(text))


def lexical_term(operator, text):
    return operator + ":" + "་".join(forms(text))


def pair_terms(values):
    return {
        f"pair:{left}་{right}"
        for left, right in zip(values, values[1:], strict=False)
        if left not in SHADS and right not in SHADS
    }


def _read_markdown(path):
    if path.stat().st_size > MAX_DOCUMENT_BYTES:
        fail("CONCORDANCE_INPUT", f"Split Markdown over 32 MiB before indexing: {path.name}")
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        fail("CONCORDANCE_INPUT", f"Markdown must be UTF-8: {path.name}")
    front = FRONTMATTER.match(text)
    if not front:
        if TIBETAN.search(text) and text.startswith("---"):
            fail("CONCORDANCE_INPUT", f"Unclosed YAML frontmatter: {path.name}")
        return None
    body = text[front.end() :]
    if not TIBETAN.search(body):
        return None
    if len(front[1]) > 64000:
        fail("CONCORDANCE_INPUT", f"Frontmatter exceeds 64,000 characters: {path.name}")
    try:
        values = yaml.safe_load(front[1])
    except yaml.YAMLError:
        fail("CONCORDANCE_INPUT", f"Invalid YAML frontmatter: {path.name}")
    if not isinstance(values, dict):
        fail("CONCORDANCE_INPUT", f"The YAML front matter in {path.name} must contain key–value pairs.")
    if values.get("language", "bo") != "bo":
        return None
    start = front.end()
    if "body_sha256" in values:
        blank = re.match(r"\r?\n", body)
        if blank is None or digest(body[blank.end() :]) != values["body_sha256"]:
            fail("CONCORDANCE_INPUT", f"Corpus body hash mismatch: {path.name}")
        start += blank.end()
        body = text[start:]
    metadata = _metadata(values, METADATA)
    for field in ("source", "related_sources"):
        value = values.get(field)
        if isinstance(value, dict):
            metadata[field] = _metadata(value, PROVENANCE)
        elif isinstance(value, list):
            metadata[field] = [_metadata(item, PROVENANCE) for item in value[:20] if isinstance(item, dict)]
    for field in ("authors", "gaps"):
        if isinstance(values.get(field), list):
            metadata[field] = [item[:1000] for item in values[field][:20] if isinstance(item, str)]
    return digest(raw), metadata, body, 1 + text.count("\n", 0, start)


def _metadata(values, fields):
    return {
        key: str(value).strip()[:1000]
        for key in fields
        if isinstance(value := values.get(key), (str, int))
        and not isinstance(value, bool)
        and str(value).strip()
    }


def _annotations(text, units):
    # Splitting affixes supplies both their actual spelling and Botok's
    # annotation. The separate syllable layer remains the authority for form.
    starts = [unit[1] for unit in units]
    ends = [unit[2] for unit in units]
    annotations = []
    word_only = surface_only = offset = 0
    for line in text.splitlines(keepends=True):
        if TIBETAN.search(line):
            try:
                tokens, _ = word_tokens(line, split_affixes=True)
            except IndexError:
                # Botok can misaddress a syllable after splitting an affix.
                # Preserve word tags where the unsplit pass can read that line.
                try:
                    tokens, _ = word_tokens(line)
                    word_only += 1
                except IndexError:
                    tokens = []
                    surface_only += 1
            for token in tokens:
                start = offset + token.start
                end = start + token.len
                if not offset <= start < end <= offset + len(line):
                    fail("CONCORDANCE_INPUT", "Botok returned a token outside its source line.")
                surface = text[start:end]
                if not TIBETAN.search(surface) or not token.lemma:
                    continue
                first = bisect_right(ends, start)
                last = bisect_left(starts, end)
                if first >= last or units[first][0] in SHADS:
                    continue
                lemma = lexical_term("lemma", token.lemma)
                particle = lexical_term("particle", surface) if token.pos in {"PART", "ADP"} else None
                annotations.append((first, last, start, end, lemma, particle))
        offset += len(line)
    return annotations, word_only, surface_only


def _window_terms(units, words):
    values = [unit[0] for unit in units]
    terms = {f"form:{value}" for value in values if value not in SHADS} | pair_terms(values)
    terms.update(term for _, _, _, _, lemma, particle in words for term in (lemma, particle) if term)
    return terms


def _index_document(db, root, path, document, delta):
    sha, metadata, body, first_line = document
    relative = path.relative_to(root).as_posix()
    unit_list = surface_units(body)
    annotations, word_only, surface_only = _annotations(body, unit_list)
    if word_only or surface_only:
        metadata["botok_word_only_lines"] = word_only
        metadata["botok_surface_only_lines"] = surface_only
    document_id = db.execute(
        (
            "INSERT INTO documents(path,sha,metadata,work_id,source_id,collection,first_line,body) VALUES (?,"
            "?,?,?,?,?,?,?)"
        ),
        (
            relative,
            sha,
            json.dumps(metadata, ensure_ascii=False),
            metadata.get("work_id"),
            metadata.get("id"),
            metadata.get("collection"),
            first_line,
            body,
        ),
    ).lastrowid
    annotation_starts = [row[0] for row in annotations]
    for begin in range(0, len(unit_list), WINDOW_STEP):
        end = min(len(unit_list), begin + WINDOW_SIZE)
        units = unit_list[begin:end]
        first = bisect_right(annotation_starts, begin - 1)
        last = bisect_right(annotation_starts, end - 1)
        words = [
            (a - begin, b - begin, start, stop, lemma, particle)
            for a, b, start, stop, lemma, particle in annotations[first:last]
            if b <= end
        ]
        terms = _window_terms(units, words)
        if delta is not None:
            delta.update(terms)
        window_id = db.execute(
            "INSERT INTO windows(document_id,data) VALUES (?,?)",
            (document_id, json.dumps([units, words], ensure_ascii=False, separators=(",", ":"))),
        ).lastrowid
        db.executemany(
            "INSERT INTO postings(term,window_id) VALUES (?,?)", ((term, window_id) for term in sorted(terms))
        )
        if end == len(unit_list):
            break


def tokenizer_manifest():
    return {"engine": "botok", "version": version("botok"), "dictionary_sha256": PACK_SHA}


def _inventory(db):
    """Recover manifest counts from the persisted windows, including version 2 indexes."""
    rows = db.execute("""
        SELECT d.path, d.sha, d.metadata, totals.windows, w.data
        FROM documents d
        JOIN (
            SELECT document_id, count(*) AS windows, max(id) AS last_window
            FROM windows GROUP BY document_id
        ) totals ON totals.document_id=d.id
        JOIN windows w ON w.id=totals.last_window
    """)
    inventory = []
    for path, sha, meta, windows, last in rows:
        metadata = json.loads(meta)
        units, _ = json.loads(last)
        inventory.append(
            (
                path,
                sha,
                windows,
                (windows - 1) * WINDOW_STEP + len(units),
                metadata.get("botok_word_only_lines", 0),
                metadata.get("botok_surface_only_lines", 0),
            )
        )
    return sorted(inventory, key=lambda row: Path(row[0]))


def _remove_document(db, path, delta):
    item = db.execute("SELECT id FROM documents WHERE path=?", (path,)).fetchone()
    if item is None:
        return False
    (doc_id,) = item
    for window_id, data in db.execute("SELECT id,data FROM windows WHERE document_id=?", (doc_id,)):
        terms = _window_terms(*json.loads(data))
        delta.subtract(terms)
        db.executemany(
            "DELETE FROM postings WHERE term=? AND window_id=?", ((term, window_id) for term in terms)
        )
    db.execute("DELETE FROM windows WHERE document_id=?", (doc_id,))
    db.execute("DELETE FROM documents WHERE id=?", (doc_id,))
    return True


def _indexable(path, corpus):
    return (
        path.is_file()
        and not path.is_symlink()
        and not any(part.startswith(".") for part in path.relative_to(corpus).parts)
    )


def _populate(db, corpus, previous, changes):
    indexed = removed = 0
    if previous is None:
        db.executescript(SCHEMA)
        db.execute("CREATE INDEX windows_by_document ON windows(document_id)")
        for path in sorted(corpus.rglob("*.md")):
            if _indexable(path, corpus) and (document := _read_markdown(path)) is not None:
                _index_document(db, corpus, path, document, None)
                indexed += 1
        db.execute("INSERT INTO frequencies SELECT term,count(*) FROM postings GROUP BY term")
    else:
        current = json.loads(db.execute("SELECT data FROM manifest").fetchone()[0])
        if current != previous:
            fail("CONCORDANCE_RUNNING", "The corpus index changed during sync. Retry the refresh.", 409)
        db.execute("CREATE INDEX IF NOT EXISTS windows_by_document ON windows(document_id)")
        delta = Counter()
        for name, incoming in sorted(changes.items()):
            existed = _remove_document(db, name, delta)
            path = corpus / name
            if incoming and _indexable(path, corpus) and (document := _read_markdown(path)) is not None:
                _index_document(db, corpus, path, document, delta)
                indexed += 1
            elif existed:
                removed += 1
        db.executemany(
            """
            INSERT INTO frequencies(term,windows) VALUES (?,?)
            ON CONFLICT(term) DO UPDATE SET windows=windows+excluded.windows
        """,
            sorted((term, change) for term, change in delta.items() if change),
        )
        db.executemany(
            "DELETE FROM frequencies WHERE term=? AND windows=0",
            ((term,) for term, change in delta.items() if change < 0),
        )
    return indexed, removed


def build_index(corpus: Path, library: Path, *, repository=None, source_revision=None, verified_git=False):
    return _publish_index(corpus, library, repository, source_revision, verified_git=verified_git)[0]


def refresh_index(corpus, library, repository, source_revision, previous, changes):
    """Apply changed relative Markdown paths to a staged copy of the published index."""
    return _publish_index(corpus, library, repository, source_revision, previous, changes, verified_git=True)


def _publish_index(
    corpus, library, repository, source_revision, previous=None, changes=None, *, verified_git=False
):
    corpus, library = corpus.resolve(), library.expanduser().resolve()
    if not corpus.is_dir():
        fail("CONCORDANCE_INPUT", "Choose an existing directory containing Markdown corpus files.")
    if repository and (
        not REPOSITORY.fullmatch(repository) or not GIT_COMMIT.fullmatch(source_revision or "")
    ):
        fail("CONCORDANCE_INPUT", "A GitHub repository citation needs owner/name and a full Git commit SHA.")
    library.mkdir(parents=True, exist_ok=True)
    index = library / INDEX_NAME
    with NamedTemporaryFile(prefix="concordance-", suffix=".sqlite3", dir=library, delete=False) as output:
        temporary = Path(output.name)
    try:
        if previous is not None:
            copyfile(index, temporary)
        with closing(sqlite3.connect(temporary)) as db, db:
            indexed, removed = _populate(db, corpus, previous, changes)
            inventory = _inventory(db)
            if not inventory:
                fail("CONCORDANCE_INPUT", "No Tibetan Markdown files with YAML frontmatter were found.")
            manifest = {
                "index_version": INDEX_VERSION,
                "repository": repository,
                "source_revision": source_revision,
                "tokenizer": tokenizer_manifest(),
                "documents": len(inventory),
                "windows": sum(row[2] for row in inventory),
                "syllables_and_marks": sum(row[3] for row in inventory),
                "botok_word_only_lines": sum(row[4] for row in inventory),
                "botok_surface_only_lines": sum(row[5] for row in inventory),
            }
            manifest["corpus_revision"] = digest(json_bytes([manifest, inventory]))
            db.execute("DELETE FROM manifest")
            db.execute("INSERT INTO manifest VALUES (?)", (json.dumps(manifest, ensure_ascii=False),))
            if verified_git:
                db.execute("CREATE TABLE IF NOT EXISTS git_coverage (revision TEXT PRIMARY KEY)")
                db.execute("DELETE FROM git_coverage")
                db.execute("INSERT INTO git_coverage VALUES (?)", (source_revision,))
        with temporary.open("rb") as handle:
            os.fsync(handle.fileno())
        os.replace(temporary, index)
        fsync_directory(library)
    finally:
        temporary.unlink(missing_ok=True)
    return manifest, indexed, removed
