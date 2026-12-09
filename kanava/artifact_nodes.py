"""Shared JSON pieces for schema-2 libraries, with every artifact hash unchanged.

An artifact's hash stays the SHA-256 of its exact bytes. In a schema-2 library a shared
JSON artifact keeps its `artifacts` row, with empty content. Its bytes live in
`artifact_nodes` as a rope of literal byte runs and references to child nodes. Each node is
keyed by the SHA-256 of the exact bytes it expands to. Every object, array or string of at
least THRESHOLD bytes becomes a node, so a repeated piece (a whole source, a policy, a
glossary entry) is stored once per library however many model inputs embed it.

Encoding re-emits the parsed JSON compactly in its original key order. It applies only when
that reproduces the input exactly. Anything else (indented JSON, other formats) stays raw.
Reading reassembles the bytes and checks the artifact's SHA-256, so a missing or damaged
node fails the read; it never returns different bytes. The process cache keeps only pieces
whose bytes match their own hash. Audits (Verifier) check every node from the database
itself, never the cache.

Queries read and json_extract the content of records and events, so those artifacts are
never shared (see Repository._authority). Sharing is requested per write, for model inputs,
prompts, review contexts and review pages.

Node body: VERSION, then segments: LITERAL uvarint(length) bytes | CHILD 32-byte SHA-256.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections import OrderedDict

from .errors import fail
from .integrity import digest

THRESHOLD = 512
MAX_DEPTH = 64
VERSION, LITERAL, CHILD = 1, 0, 1
JSON_MEDIA = {"application/json", "application/schema+json"}
CACHE_BYTES = 32 * 1024**2
# The most bytes one node may expand to: SQLite's default limit for one stored value, which bounds every
# artifact the writer could also have stored whole. The encoder leaves anything larger whole, so a larger
# declared size marks a damaged node, never one to assemble.
MAX_NODE_BYTES = 1_000_000_000


class DamagedNode(ValueError):
    """A node is missing, malformed, too deep, or expands to the wrong length."""


class _Pairs(list):
    """A JSON object as its (key, value) pairs in their original order."""


class _Child(bytes):
    """The SHA-256 of a child node inside a rope."""


def shareable(media_type: str) -> bool:
    return media_type.split(";")[0].strip() in JSON_MEDIA


def encode(data: bytes) -> dict[str, tuple[int, bytes]] | None:
    """Nodes (hash -> size, body) that store data exactly, children first and the root last.

    None means data stays raw: it is short, larger than a node may declare (MAX_NODE_BYTES),
    not JSON, or not compact JSON that re-emits to the same bytes.
    """
    if not THRESHOLD <= len(data) <= MAX_NODE_BYTES:
        return None
    nodes: dict[str, tuple[int, bytes]] = {}
    try:
        emitted, _, depth = _encode(json.loads(data, object_pairs_hook=_Pairs), nodes)
    except (ValueError, UnicodeEncodeError, RecursionError):
        return None
    if emitted != data or depth > MAX_DEPTH or digest(data) not in nodes:
        return None
    return nodes


def _dumps(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")


def _encode(value, nodes):
    """The exact compact bytes of value, its rope as a parent sees it, and its node depth."""
    kind = type(value)
    if kind is _Pairs or kind is list:
        opening, closing = (b"{", b"}") if kind is _Pairs else (b"[", b"]")
        parts, rope, depth = [opening], [opening], 0
        for index, item in enumerate(value):
            prefix = b"," if index else b""
            if kind is _Pairs:
                key, item = item
                prefix += _dumps(key) + b":"
            data, inner, child_depth = _encode(item, nodes)
            parts += (prefix, data)
            rope.append(prefix)
            rope.extend(inner)
            depth = max(depth, child_depth)
        parts.append(closing)
        rope.append(closing)
        data = b"".join(parts)
    elif kind is str:
        data = _dumps(value)
        rope, depth = [data], 0
    else:
        data = _dumps(value)
        return data, (data,), 0
    if len(data) < THRESHOLD:
        return data, rope, depth
    key = hashlib.sha256(data).digest()
    nodes.setdefault(key.hex(), (len(data), _body(rope)))
    return data, (_Child(key),), depth + 1


def _body(rope) -> bytes:
    out, literal = [bytes((VERSION,))], []

    def flush():
        run = b"".join(literal)
        if run:
            out.append(bytes((LITERAL,)) + _uvarint(len(run)) + run)
        literal.clear()

    for piece in rope:
        if type(piece) is _Child:
            flush()
            out.append(bytes((CHILD,)) + piece)
        else:
            literal.append(piece)
    flush()
    return b"".join(out)


def _uvarint(value: int) -> bytes:
    out = bytearray()
    while value >= 0x80:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def segments(body: bytes):
    """Yield (LITERAL, bytes) and (CHILD, 32-byte hash) pieces of a node body."""
    if type(body) is not bytes:
        raise DamagedNode("a node body is not stored as bytes")
    if not body or body[0] != VERSION:
        raise DamagedNode("unknown node version")
    index, end = 1, len(body)
    while index < end:
        tag = body[index]
        index += 1
        if tag == LITERAL:
            length = shift = 0
            while True:
                if index >= end or shift > 63:
                    raise DamagedNode("truncated literal length")
                byte = body[index]
                index += 1
                length |= (byte & 0x7F) << shift
                shift += 7
                if byte < 0x80:
                    break
            if not length or index + length > end:
                raise DamagedNode("truncated literal")
            yield LITERAL, body[index : index + length]
            index += length
        elif tag == CHILD:
            if index + 32 > end:
                raise DamagedNode("truncated child reference")
            yield CHILD, body[index : index + 32]
            index += 32
        else:
            raise DamagedNode("unknown segment")


class _Cache:
    """Expanded node bytes by hash. Identical hashes are identical bytes in every library."""

    def __init__(self, capacity: int, item_limit: int | None = None):
        self.capacity, self.item_limit = capacity, capacity // 8 if item_limit is None else item_limit
        self.used, self.items, self.lock = 0, OrderedDict(), threading.Lock()

    def get(self, key: bytes) -> bytes | None:
        with self.lock:
            value = self.items.get(key)
            if value is not None:
                self.items.move_to_end(key)
            return value

    def add(self, entries):
        with self.lock:
            for key, value in entries:
                if key in self.items or len(value) > self.item_limit:
                    continue
                self.items[key] = value
                self.used += len(value)
            while self.used > self.capacity:
                _, value = self.items.popitem(last=False)
                self.used -= len(value)


_cache = _Cache(CACHE_BYTES)


def _node(db, key: bytes, budget: int | None = None):
    (
        """A node's (size, body). The body is read only when it is stored as bytes and the node declares """
        "at most `budget`\n"
        "bytes (default MAX_NODE_BYTES); otherwise it comes back as None, unread."
    )
    budget = MAX_NODE_BYTES if budget is None else budget
    try:
        return db.execute(
            "SELECT size,CASE WHEN typeof(body)='blob' AND size BETWEEN 0 AND ? THEN body END "
            "FROM artifact_nodes WHERE hash=?",
            (budget, key.hex()),
        ).fetchone()
    except sqlite3.OperationalError as error:
        if "no such table" in str(error):  # schema 1 has no shared artifacts
            return None
        raise


def _declared(row, budget: int | None = None) -> int:
    (
        """A node's declared size. A child declaring more than its parent has left (`budget`) is refused """
        "before its body\n"
        "is read or expanded."
    )
    size = row[0]
    if type(size) is not int or not 0 <= size <= MAX_NODE_BYTES:
        raise DamagedNode("a node's declared size is out of range")
    if budget is not None and size > budget:
        raise DamagedNode("a node expands beyond its declared size")
    return size


class _Parts(list):
    """
    A node's pieces, refused as soon as they outgrow its declared size, so a damaged node never assembles more
    bytes than it declares.
    """

    def __init__(self, size: int):
        super().__init__()
        self.size, self.length = size, 0

    def add(self, piece: bytes):
        self.length += len(piece)
        if self.length > self.size:
            raise DamagedNode("a node expands beyond its declared size")
        self.append(piece)

    def joined(self) -> bytes:
        if self.length != self.size:
            raise DamagedNode("a node expands to a different length")
        return b"".join(self)


def _expand(db, key: bytes, row, pending: dict, depth: int, budget: int | None = None) -> bytes:
    parts = _Parts(_declared(row, budget))
    for tag, piece in segments(row[1]):
        if tag == CHILD:
            child = pending.get(piece)
            if child is None:
                child = _cache.get(piece)
            if child is None:
                if depth >= MAX_DEPTH:
                    raise DamagedNode("node references are too deep")
                left = parts.size - parts.length
                child_row = _node(db, piece, left)
                if child_row is None:
                    raise DamagedNode("missing node")
                child = _expand(db, piece, child_row, pending, depth + 1, left)
            piece = child
        parts.add(piece)
    value = parts.joined()
    pending[key] = value
    return value


def expand(db, ref: str) -> bytes | None:
    """The bytes a shared artifact's nodes expand to, or None when it is not shared.

    Raises DamagedNode when they cannot be assembled. Pieces are cached only once the whole
    artifact matches ref, and each only when its bytes match its own hash.
    """
    key = bytes.fromhex(ref)
    cached = _cache.get(key)
    if cached is not None:
        return cached
    row = _node(db, key)
    if row is None:
        return None
    pending: dict[bytes, bytes] = {}
    data = _expand(db, key, row, pending, 0)
    if digest(data) == ref:
        _cache.add(
            [
                (piece, value)
                for piece, value in pending.items()
                if piece == key or hashlib.sha256(value).digest() == piece
            ]
        )
    return data


def read_artifact(db, ref: str) -> bytes | None:
    """An artifact's verified bytes from any connection, or None when it has no row."""
    row = db.execute("SELECT content FROM artifacts WHERE hash=?", (ref,)).fetchone()
    if row is None:
        return None
    data = bytes(row[0])
    if not data:
        try:
            data = expand(db, ref) or b""
        except DamagedNode:
            data = None
    if data is None or digest(data) != ref:
        fail("INTEGRITY_CHECK_FAILED", "A retained artifact failed integrity verification.", 500)
    return data


def artifact_size(db, ref: str) -> int | None:
    """An artifact's length in bytes without reading it, or None when it has no row."""
    row = db.execute("SELECT length(content) FROM artifacts WHERE hash=?", (ref,)).fetchone()
    if row is None:
        return None
    if row[0]:
        return row[0]
    node = _node(db, bytes.fromhex(ref))
    return node[0] if node else 0


class Verifier:
    """Checks one database's shared storage from its own node bytes, never the process cache.

    artifact() expands a shared artifact and checks every node it reaches against that node's
    SHA-256 and size; the root node's hash is the artifact's. finish() then requires every node
    to belong to a shared artifact and no record or event authority (which queries read
    directly) to be shared. Expanded pieces are kept only for this check, up to `capacity`,
    and recomputed when evicted. Use it inside one read transaction.
    """

    def __init__(self, db, capacity: int = 2 * CACHE_BYTES):
        # heights: each verified node's levels, itself included, so depth holds however a
        # piece was reached (expanded here or taken from memo).
        self.db, self.memo, self.heights = db, _Cache(capacity, capacity // 2), {}

    def artifact(self, ref: str) -> bool:
        """True when ref is stored as nodes and they all verify; False when it has none."""
        key = _key(ref)
        if key not in self.heights:
            row = _node(self.db, key)
            if row is None:
                return False
            self._expand(key, row, 0, keep=False)
        if self.heights[key] > MAX_DEPTH + 1:  # a read reaches at most MAX_DEPTH levels below its root
            raise DamagedNode("node references are too deep")
        return True

    def _expand(self, key: bytes, row, depth: int, keep: bool = True, budget: int | None = None) -> bytes:
        parts, height = _Parts(_declared(row, budget)), 1
        for tag, piece in segments(row[1]):
            if tag == CHILD:
                child = self.memo.get(piece)
                if child is None:
                    if depth >= MAX_DEPTH:
                        raise DamagedNode("node references are too deep")
                    left = parts.size - parts.length
                    child_row = _node(self.db, piece, left)
                    if child_row is None:
                        raise DamagedNode("a referenced node is missing")
                    child = self._expand(piece, child_row, depth + 1, budget=left)
                height = max(height, self.heights[piece] + 1)
                piece = child
            parts.add(piece)
        value = parts.joined()
        if key not in self.heights:  # rows cannot change within one read transaction
            if hashlib.sha256(value).digest() != key:
                raise DamagedNode("a node's bytes differ from its hash")
            self.heights[key] = height
        if keep:
            self.memo.add([(key, value)])
        return value

    def finish(self):
        for (ref,) in self.db.execute("SELECT hash FROM artifact_nodes"):
            if _key(ref) not in self.heights:
                raise DamagedNode("a node belongs to no artifact")
        for table, name in (("records", "a record"), ("events", "an event")):
            if self.db.execute(
                f"SELECT 1 FROM {table} t JOIN artifacts a ON a.hash=t.artifact_ref "
                "WHERE length(a.content)=0 AND a.hash IN (SELECT hash FROM artifact_nodes) LIMIT 1"
            ).fetchone():
                raise DamagedNode(f"{name} is stored as shared nodes")


def _key(ref) -> bytes:
    """The 32 bytes a stored hash names. It must be spelled exactly as Kanava writes it: lowercase hex."""
    try:
        key = bytes.fromhex(ref)
    except (TypeError, ValueError):
        key = b""
    if len(key) != 32 or key.hex() != ref:
        raise DamagedNode("a hash is malformed")
    return key
