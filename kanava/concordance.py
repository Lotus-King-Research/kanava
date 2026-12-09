"""Read-only retrieval of Tibetan wording and construction evidence."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import islice, zip_longest
from math import log2
from time import monotonic
from urllib.parse import quote

from .concordance_contracts import (
    SHADS,
    ConcordanceAtom,
    ConcordanceEvidencePin,
    ConcordanceQuery,
    ConcordanceSourceRecords,
    ConcordanceTest,
)
from .concordance_index import (
    INDEX_NAME,
    INDEX_VERSION,
    MAX_MATCH_UNITS,
    PAGE_MARK,
    TIBETAN,
    forms,
    lexical_term,
    pair_terms,
    surface_units,
)
from .concordance_output import compact_concordance
from .concordance_sources import ConcordanceSources
from .errors import KanavaError, fail
from .integrity import digest, json_bytes

CANDIDATE_LIMIT = 128
SAMPLE_LIMIT = 40
PASSAGE_CONTEXT = 140
CLAUSE_SEPARATORS = SHADS | frozenset("\r\n\u2028\u2029")
CLAUSE_BOUNDARY = re.compile("[" + re.escape("".join(sorted(CLAUSE_SEPARATORS))) + "]")


@dataclass(frozen=True)
class Seed:
    text: str
    text_version_id: str | None
    start: int
    focus: tuple[int, int] | None


@dataclass
class Match:
    document_id: int
    path: str
    start: int
    end: int
    rank: tuple
    evidence: dict


def _span(units, start, end):
    if start < end:
        return units[start][1], units[end - 1][2]
    offset = units[start][1] if start < len(units) else units[-1][2]
    return offset, offset


def _sample(seed, units):
    if seed.focus is None:
        return units[:SAMPLE_LIMIT]
    start, end = seed.focus
    line_start = seed.text.rfind("\n", 0, start) + 1
    line_end = seed.text.find("\n", start)
    line_end = len(seed.text) if line_end == -1 else line_end
    if end <= line_end:
        line_units = [unit for unit in units if line_start <= unit[1] < line_end]
        if len(line_units) >= 8:
            units = line_units
    selected = [i for i, (_, a, b) in enumerate(units) if a < end and start < b]
    if not selected or selected[-1] - selected[0] >= SAMPLE_LIMIT:
        fail("CONCORDANCE_FOCUS", "Focus must cover a Tibetan span of at most 40 syllables and marks.")
    spare = SAMPLE_LIMIT - (selected[-1] - selected[0] + 1)
    left = max(0, selected[0] - min(10, spare // 2))
    return units[left : min(selected[-1] + 11, left + SAMPLE_LIMIT)]


def _frequencies(db, terms):
    if not terms:
        return {}
    placeholders = ",".join("?" for _ in terms)
    return dict(
        db.execute(f"SELECT term,windows FROM frequencies WHERE term IN ({placeholders})", tuple(terms))
    )


def _scope_clause(scope):
    fields = [(field, value) for field, value in scope.model_dump(exclude_none=True).items()]
    return "".join(f" AND d.{field}=?" for field, _ in fields), [value for _, value in fields]


def _nearby_windows(db, values, scope):
    terms = pair_terms(values) | {f"form:{value}" for value in values if value not in SHADS}
    counts = _frequencies(db, terms)
    anchors = sorted(counts, key=lambda term: (counts[term], term))[:16]
    if not anchors:
        return []
    weights = [(term, (2 if term.startswith("pair:") else 1) / log2(2 + counts[term])) for term in anchors]
    placeholders = ",".join("(?,?)" for _ in weights)
    filters, args = _scope_clause(scope)
    return db.execute(
        f"""
        WITH anchors(term,weight) AS (VALUES {placeholders}),
        ranked AS (
            SELECT p.window_id,sum(a.weight) AS score FROM anchors a
            JOIN postings p ON p.term=a.term JOIN windows w ON w.id=p.window_id
            JOIN documents d ON d.id=w.document_id WHERE 1=1 {filters}
            GROUP BY p.window_id ORDER BY score DESC,d.path,p.window_id LIMIT ?
        )
        SELECT w.document_id,w.data,d.metadata,d.path FROM ranked
        JOIN windows w ON w.id=ranked.window_id JOIN documents d ON d.id=w.document_id
        ORDER BY ranked.score DESC,d.path,w.id
        """,
        [*(part for pair in weights for part in pair), *args, CANDIDATE_LIMIT + 1],
    ).fetchall()


def _compile(sequence):
    steps, terms, width = [], set(), 0
    previous_form = None
    for atom in sequence:
        ((operator, value),) = atom.model_dump(exclude_none=True).items()
        if operator in {"gap", "mark"}:
            steps.append((operator, value))
            width += value if operator == "gap" else 1
            if operator == "mark" or value:
                previous_form = None
            continue
        values = forms(value)
        if not TIBETAN.search(value) or not values or not any(unit not in SHADS for unit in values):
            fail("CONCORDANCE_PATTERN", "Form, lemma and particle atoms require Tibetan text.")
        width += len(values)
        if operator == "form":
            steps.append((operator, values))
            terms.update(f"form:{unit}" for unit in values if unit not in SHADS)
            terms.update(pair_terms(values))
            if previous_form is not None:
                terms.update(pair_terms((previous_form, values[0])))
            previous_form = values[-1]
        else:
            previous_form = None
            key = lexical_term(operator, value)
            steps.append((operator, key))
            terms.add(key)
    if width > MAX_MATCH_UNITS:
        fail("CONCORDANCE_PATTERN", f"A sequence can cover at most {MAX_MATCH_UNITS} syllables and shads.")
    return steps, terms


def _pattern_windows(db, terms, scope, sample):
    counts = _frequencies(db, terms)
    if not counts or len(counts) != len(terms):
        return []
    anchor, *remaining = sorted(counts, key=lambda term: (counts[term], term))[:12]
    filters, args = _scope_clause(scope)
    required = " AND EXISTS(SELECT 1 FROM postings WHERE term=? AND window_id=p.window_id)" * len(remaining)
    candidates = f"""
        SELECT w.document_id,w.data,d.metadata,d.path,p.window_id FROM postings p
        JOIN windows w ON w.id=p.window_id JOIN documents d ON d.id=w.document_id
        WHERE p.term=? {filters} {required}
    """
    bindings = [anchor, *args, *remaining]
    rows = db.execute(
        candidates + " ORDER BY p.window_id LIMIT ?", [*bindings, CANDIDATE_LIMIT + 1]
    ).fetchall()
    if len(rows) <= CANDIDATE_LIMIT:
        return sorted(rows, key=lambda row: (row["path"], row["window_id"]))
    # A broad construction may have thousands of candidate windows. Prefer
    # rare surrounding phrases from the seed before applying the window cap.
    context = _frequencies(db, pair_terms([unit[0] for unit in sample]) - terms)
    nearby = sorted(context, key=lambda term: (context[term], term))[:8]
    if not nearby:
        return db.execute(
            candidates + " ORDER BY d.path,p.window_id LIMIT ?", [*bindings, CANDIDATE_LIMIT + 1]
        ).fetchall()
    placeholders = ",".join("?" for _ in nearby)
    return db.execute(
        candidates
        + f"""
        ORDER BY (SELECT count(*) FROM postings q WHERE q.window_id=p.window_id
                  AND q.term IN ({placeholders})) DESC,d.path,p.window_id LIMIT ?
        """,
        [*bindings, *nearby, CANDIDATE_LIMIT + 1],
    ).fetchall()


def _aligned_windows(query, target):
    """Edit distance for the whole query against a substring of the window."""
    distance = [[0] * (len(target) + 1)]
    for i, original in enumerate(query, 1):
        previous = distance[-1]
        row = [i]
        for j, found in enumerate(target, 1):
            row.append(min(previous[j - 1] + (original != found), previous[j] + 1, row[-1] + 1))
        distance.append(row)
    final = distance[-1]
    kept = []
    endpoints = (j for j in range(1, len(final)) if final[j] <= len(query) // 3)
    for end in sorted(endpoints, key=lambda j: (final[j], j)):
        i, j, exact = len(query), end, 0
        while i:
            if j and distance[i][j] == distance[i - 1][j - 1] + (query[i - 1] != target[j - 1]):
                exact += query[i - 1] == target[j - 1]
                i, j = i - 1, j - 1
            elif distance[i][j] == distance[i - 1][j] + 1:
                i -= 1
            else:
                j -= 1
        if j < end and exact >= min(3, len(query)) and all(end <= a or j >= b for a, b in kept):
            kept.append((j, end))
            yield j, end, final[end]
            if len(kept) >= 3:
                break


def _differences(query, sample, target, units, focus):
    matcher = SequenceMatcher(None, query, target, autojunk=False)
    changes = []
    for op, a, b, c, d in matcher.get_opcodes():
        if op == "equal":
            continue
        left, right = _span(sample, a, b)
        start, end = _span(units, c, d)
        changes.append(
            {
                "source_span": [left, right],
                "corpus_span": [start, end],
                "touches_focus": bool(focus and left <= focus[1] and focus[0] <= right),
            }
        )
    return changes


def _matches_step(operator, value, units, values, tags, pos, previous_end):
    if operator == "gap":
        yield pos, previous_end, None
        for current in range(pos, min(len(units), pos + value)):
            if values[current] in SHADS:
                break
            yield current + 1, units[current][2], None
        return
    if pos >= len(units):
        return
    if operator in {"lemma", "particle"}:
        for stop, start, end in tags.get((pos, value), ()):
            if previous_end <= units[pos][1] or previous_end == start:
                next_pos = stop if end >= units[stop - 1][2] else stop - 1
                yield next_pos, end, (operator, start, end)
        return
    pattern = (value,) if operator == "mark" else value
    stop = pos + len(pattern)
    if units[pos][1] >= previous_end and values[pos:stop] == pattern:
        start, end = _span(units, pos, stop)
        yield stop, end, (operator, start, end)


def _construction_matches(steps, units, words):
    values = tuple(unit[0] for unit in units)
    tags = {}
    for first, stop, start, end, lemma, particle in words:
        for term in (lemma, particle):
            if term:
                tags.setdefault((first, term), []).append((stop, start, end))
    for first in range(len(units)):
        states = {(first, units[first][1]): ()}
        for operator, value in steps:
            following = {}
            for (pos, previous_end), cues in states.items():
                for advanced, end, cue in _matches_step(
                    operator, value, units, values, tags, pos, previous_end
                ):
                    if advanced - first <= MAX_MATCH_UNITS and end - units[first][1] <= 4000:
                        following.setdefault((advanced, end), (*cues, cue) if cue else cues)
            states = following
            if not states:
                break
        for (last, end), cues in states.items():
            if cues:
                yield first, last, cues[0][1], end, cues


def _same_source(seed, metadata):
    return seed.text_version_id is not None and seed.text_version_id == metadata.get("text_version_id")


def _is_seed(seed, same_source, start, end):
    a, b = seed.focus or (0, len(seed.text))
    return same_source and start < seed.start + b and seed.start + a < end


def _rank_witness(rows, seed, sample):
    values = tuple(unit[0] for unit in sample)
    for row in rows:
        units, _ = json.loads(row["data"])
        target = tuple(unit[0] for unit in units)
        same_source = _same_source(seed, json.loads(row["metadata"]))
        for first, last, edits in _aligned_windows(values, target):
            start, end = _span(units, first, last)
            if end - start > 4000 or _is_seed(seed, same_source, start, end):
                continue
            changes = _differences(values, sample, target[first:last], units[first:last], seed.focus)
            changed = any(change["touches_focus"] for change in changes)
            rank = (edits / len(values) - (0.10 if changed else 0), edits)
            yield Match(row["document_id"], row["path"], start, end, rank, {"changes": changes})


def _rank_construction(rows, seed, sample, steps):
    anchors = {unit[0] for unit in sample if unit[0] not in SHADS}
    for row in rows:
        units, words = json.loads(row["data"])
        same_source = _same_source(seed, json.loads(row["metadata"]))
        values = [unit[0] for unit in units]
        for first, last, start, end, cues in _construction_matches(steps, units, words):
            if _is_seed(seed, same_source, start, end):
                continue
            explicit = sum(kind in {"form", "mark"} for kind, _, _ in cues)
            overlap = len(anchors.intersection(values[max(0, first - 8) : last + 8]))
            distance = abs(seed.start - start) if same_source else 0
            yield Match(
                row["document_id"],
                row["path"],
                start,
                end,
                (-explicit, -overlap, not same_source, distance, end - start),
                {"cues": [{"operator": op, "span": [a, b]} for op, a, b in cues]},
            )


def _best(matches, limit):
    unique = {}
    for hit in matches:
        key = (hit.document_id, hit.start, hit.end)
        if key not in unique or hit.rank < unique[key].rank:
            unique[key] = hit
    return sorted(unique.values(), key=lambda hit: (*hit.rank, hit.path, hit.start, hit.end))[:limit]


def _syllables(text):
    return tuple(value for value in forms(text) if value not in SHADS)


def _target_line(seed):
    text = seed.text
    if seed.focus is not None:
        start, end = seed.focus
        offset, lines = 0, []
        for line in text.splitlines(keepends=True):
            next_offset = offset + len(line)
            if start < next_offset:
                lines.append(line)
            if end <= next_offset:
                break
            offset = next_offset
        text = "".join(lines)
    syllables = _syllables(text)
    clauses = _clause_units(CLAUSE_BOUNDARY.split(text)) if len(syllables) <= 2 else ()
    return syllables, clauses


def _clause_units(clauses):
    return tuple(words for clause in clauses if (words := _syllables(clause)))


def _at_clause_edge(body, offset, step):
    while 0 <= offset < len(body):
        char = body[offset]
        if char in CLAUSE_SEPARATORS:
            return True
        if not char.isspace() and char not in "་༌":
            return False
        offset += step
    return True


def _repeats(source, body, first, last, units):
    syllables, clauses = source
    if not syllables:
        return False
    if clauses:
        visible = CLAUSE_BOUNDARY.split(body[first:last])
        start = int(not _at_clause_edge(body, first - 1, -1))
        end = len(visible) - int(not _at_clause_edge(body, last, 1))
        units = _clause_units(visible[start:end])
    pattern = clauses or syllables
    width = len(pattern)
    return any(units[start : start + width] == pattern for start in range(len(units) - width + 1))


def _context_span(body, start, end):
    return max(0, start - PASSAGE_CONTEXT), min(len(body), end + PASSAGE_CONTEXT)


def _independent_usage(db, ranked, source, limit):
    @lru_cache(maxsize=24)
    def document_body(document_id):
        return db.execute("SELECT body FROM documents WHERE id=?", (document_id,)).fetchone()[0]

    distinct, repeats, duplicates = [], [], []
    seen = set()
    for hit in _best(ranked, None):
        body = document_body(hit.document_id)
        first, last = _context_span(body, hit.start, hit.end)
        context = _syllables(body[first:last])
        repeated = _repeats(source, body, first, last, context)
        signature = context, repeated
        if signature in seen:
            duplicates.append(hit)
        elif repeated:
            repeats.append(hit)
        else:
            distinct.append(hit)
            if len(distinct) == limit:
                return distinct
        seen.add(signature)
    return (distinct + repeats + duplicates)[:limit]


def _locator(document, manifest, start, end):
    body = document["body"]
    first = document["first_line"] + body.count("\n", 0, start)
    last = first + body.count("\n", start, end - 1)
    path = document["path"]
    metadata = json.loads(document["metadata"])
    link = None
    if manifest["repository"]:
        link = (
            f"https://github.com/{manifest['repository']}/blob/{manifest['source_revision']}/"
            f"{quote(path)}#L{first}-L{last}"
        )
    pages = [page[1] for page in PAGE_MARK.finditer(body, 0, end)]
    preceding = [page[1] for page in PAGE_MARK.finditer(body, 0, start)]
    return {
        "path": path,
        "first_line": first,
        "last_line": last,
        "file_url": link,
        "metadata": metadata,
        "first_source_page": preceding[-1] if preceding else None,
        "last_source_page": pages[-1] if pages else None,
    }


def _excerpt(document, manifest, start, end):
    body = document["body"]
    first, last = _context_span(body, start, end)
    return {
        "tibetan": body[first:last],
        "context_start": first,
        "match_span": [start, end],
        "locator": _locator(document, manifest, start, end),
    }


class Concordance:
    def __init__(self, workspace):
        self.workspace = workspace
        self.path = workspace.repo.directory / INDEX_NAME
        self.sources = ConcordanceSources(workspace.repo)

    @contextmanager
    def _index(self, path=None):
        path = self.path if path is None else path
        if not path.is_file():
            fail("CONCORDANCE_UNAVAILABLE", "Install a Tibetan corpus index for this library.", 404)
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
                db.row_factory = sqlite3.Row
                row = db.execute("SELECT data FROM manifest").fetchone()
                manifest = json.loads(row[0]) if row else {}
                if manifest.get("index_version") != INDEX_VERSION:
                    fail(
                        "CONCORDANCE_INDEX", "Rebuild the concordance index for this version of Kanava.", 409
                    )
                yield db, manifest
        except sqlite3.Error:
            fail(
                "CONCORDANCE_INDEX_CORRUPT",
                "The concordance index could not be read. Rebuild it from the source Markdown.",
                500,
            )

    def _indexes(self, stack, project_id):
        paths = self.sources.paths(project_id)
        if not paths:
            fail("CONCORDANCE_UNAVAILABLE", "Install a Tibetan corpus index for this library.", 404)
        return [stack.enter_context(self._index(path)) for path in paths]

    def status(self):
        if not self.path.is_file():
            return {"available": False}
        with self._index() as (_, manifest):
            return {"available": True, **manifest}

    def _seed(self, request):
        text, version, start = request.text, None, 0
        if request.segment:
            version = request.segment.text_version_id
            with self.workspace.repo.connection() as db:
                segment = self.workspace.segment(db, version, request.segment.segment_id)
            text, start = segment.source_text, segment.source_start
        focus = None
        if request.focus_start is not None:
            focus = (request.focus_start, request.focus_start + len(request.focus))
            if text[slice(*focus)] != request.focus:
                fail("CONCORDANCE_FOCUS", "The quoted focus does not match its exact start offset.")
        elif request.focus:
            occurrences = list(re.finditer(re.escape(request.focus), text))
            index = (request.focus_occurrence or 1) - 1
            if index >= len(occurrences) or (request.focus_occurrence is None and len(occurrences) > 1):
                fail("CONCORDANCE_FOCUS", "Quote an exact unique focus or provide its 1-based occurrence.")
            focus = occurrences[index].span()
        return Seed(text, version, start, focus)

    def query(self, request: ConcordanceQuery, *, representation="full"):
        started = monotonic()
        submitted = request.model_dump(mode="json", exclude_unset=True)
        project_id = None
        try:
            project_id = self._project(request)
            result = self._query(request, project_id)
            if representation == "compact":
                result = compact_concordance(result)
        except KanavaError as error:
            self._record_query(
                submitted,
                project_id,
                representation,
                error.payload(),
                error.status,
                round((monotonic() - started) * 1000),
            )
            raise
        self._record_query(
            submitted, project_id, representation, result, 200, round((monotonic() - started) * 1000)
        )
        return result

    def _project(self, request):
        if request.project_id is None and request.segment is None:
            return None
        with self.workspace.repo.connection() as db:
            if request.project_id is not None:
                self.workspace.repo.entity(db, request.project_id, kind="project")
            if request.segment is None:
                return request.project_id
            projects = self._segment_projects(db, request.segment.text_version_id)
            inferred = next(iter(projects)) if len(projects) == 1 else None
            if request.project_id is not None and inferred is not None and request.project_id != inferred:
                fail("CONCORDANCE_PROJECT", "The fixed source passage belongs to a different project.")
            return request.project_id or inferred

    @staticmethod
    def _segment_projects(db, version):
        return {
            row[0]
            for row in db.execute(
                """
            SELECT DISTINCT project_id FROM entities
            WHERE (kind='translation_edition' AND json_extract(data,'$.text_version_id')=?)
               OR (kind='source_edition' AND (json_extract(data,'$.base_text_version_id')=?
                   OR json_extract(data,'$.active_text_version_id')=?))
            """,
                (version, version, version),
            )
        }

    @staticmethod
    def _source_records_key(segment):
        return f"concordance_source_records:{segment.text_version_id}:{segment.segment_id}"

    def register_source_records(self, project_id, request: ConcordanceSourceRecords):
        repo = self.workspace.repo
        with repo.transaction() as db:
            repo.entity(db, project_id, kind="project")
            seen, changes, total = set(), [], 0
            for item in request.segments:
                binding = item.segment
                key = self._source_records_key(binding)
                if key in seen:
                    fail("CONCORDANCE_SOURCE", "Each passage needs one source record list.")
                seen.add(key)
                if project_id not in self._segment_projects(db, binding.text_version_id):
                    fail("CONCORDANCE_PROJECT", "The fixed source passage belongs to a different project.")
                segment = self.workspace.segment(db, binding.text_version_id, binding.segment_id)
                if segment.source_sha256 != item.source_sha256:
                    fail("CONCORDANCE_STALE", "The source record does not match the fixed passage.", 409)
                records = [record.model_dump(mode="json", exclude_unset=True) for record in item.records]
                if len(json_bytes(records)) > 65536:
                    fail(
                        "CONCORDANCE_SOURCE_TOO_LARGE", "Source records exceed 64 KiB for this passage.", 413
                    )
                refs = [repo.artifact(db, record) for record in records]
                total += len(refs)
                value = {"source_sha256": item.source_sha256, "record_refs": refs}
                previous, version = repo.setting(db, project_id, key)
                if previous != value:
                    repo.save_setting(db, project_id, key, value, version)
                    changes.append({"segment": binding.model_dump(), **value})
            if changes:
                self.workspace.audit(
                    db, project_id, "concordance.source_records_registered", {"segments": changes}
                )
        return {
            "project_id": project_id,
            "segments": len(seen),
            "records": total,
            "updated_segments": len(changes),
        }

    def _source_records(self, project_id, segment, seed):
        if not project_id or segment is None:
            return []
        repo = self.workspace.repo
        with repo.connection() as db:
            retained, _ = repo.setting(db, project_id, self._source_records_key(segment))
            if retained is None or retained["source_sha256"] != digest(seed.text):
                return []
            return [repo.document(db, ref) | {"record_ref": ref} for ref in retained["record_refs"]]

    def record_rejected_query(self, body, representation, response):
        try:
            submitted = body if isinstance(body, dict) and len(json_bytes(body)) <= 128 * 1024 else None
        except (TypeError, ValueError):
            submitted = None
        project_id = None
        if submitted and isinstance(candidate := submitted.get("project_id"), str):
            with self.workspace.repo.connection() as db:
                if db.execute(
                    "SELECT 1 FROM entities WHERE kind='project' AND id=?", (candidate,)
                ).fetchone():
                    project_id = candidate
        self._record_query(submitted, project_id, representation[:64], response, 422, None)

    def _record_query(self, submitted, project_id, representation, response, status, elapsed_ms):
        with self.workspace.repo.transaction() as db:
            self.workspace.audit(
                db,
                project_id or "global",
                "concordance.queried",
                {
                    "project_id": project_id,
                    "format": representation,
                    "status": status,
                    "elapsed_ms": elapsed_ms,
                    "request": submitted,
                    "response": response,
                },
            )

    def history(self, project_id, before, limit):
        with self.workspace.repo.connection() as db:
            if project_id is not None:
                self.workspace.repo.entity(db, project_id, kind="project")
            rows = db.execute(
                """
                SELECT sequence,event_id,artifact_ref FROM events WHERE kind='concordance.queried'
                AND (? IS NULL OR entity_id=?) AND (? IS NULL OR sequence<?)
                ORDER BY sequence DESC LIMIT ?
                """,
                (project_id, project_id, before, before, limit + 1),
            ).fetchall()
            items = [
                {
                    "sequence": row["sequence"],
                    "event_id": row["event_id"],
                    **self.workspace.repo.document(db, row["artifact_ref"]),
                }
                for row in rows[:limit]
            ]
            return {"items": items, "next_before": items[-1]["sequence"] if len(rows) > limit else None}

    def _query(self, request, project_id):
        seed = self._seed(request)
        units = surface_units(seed.text)
        if not TIBETAN.search(seed.text):
            fail("CONCORDANCE_PATTERN", "The submitted passage needs Tibetan source text.")
        sample = _sample(seed, units)
        tests = request.tests or self._defaults(seed, sample)
        source_line = _target_line(seed) if request.prefer_independent_usage else None
        extra_tests = []
        for test in request.complementary_tests:
            if any(test.id == existing.id for existing in tests):
                fail("CONCORDANCE_PATTERN", "Each test needs a unique ID, including default tests.")
            if not any(
                test.kind == existing.kind and test.sequence == existing.sequence
                for existing in (*tests, *extra_tests)
            ):
                extra_tests.append(test)
        with ExitStack() as stack:
            indexes = self._indexes(stack, project_id)
            responses = [
                self._search_index(db, manifest, tests, extra_tests, request, seed, sample, source_line)
                for db, manifest in indexes
            ]
            manifests = [manifest for _, manifest in indexes]
            result = (
                responses[0]
                if len(responses) == 1
                else self._combine_corpora(responses, manifests, request.limit)
            )
        if records := self._source_records(project_id, request.segment, seed):
            result["source_records"] = records
        return result

    def _search_index(self, db, manifest, tests, extra_tests, request, seed, sample, source_line):
        results, matches = self._run_tests(db, tests, request, seed, sample, source_line)
        primary = [
            (result, self._describe(db, manifest, hit, seed, request, source_line))
            for result, hit in islice(matches, request.limit)
        ]
        supplemental = []
        if extra_tests:
            line = source_line if source_line is not None else _target_line(seed)
            extra_results, extra_matches = self._run_tests(db, extra_tests, request, seed, sample, line)
            for result in extra_results:
                result["complementary"] = True
            results.extend(extra_results)
            supplemental = self._complementary_hits(db, manifest, extra_matches, primary, request, seed, line)
        for result, hit in primary[: request.limit - len(supplemental)] + supplemental:
            result["hits"].append(hit)
        return {
            "corpus_revision": manifest["corpus_revision"],
            "scope": request.scope.model_dump(exclude_none=True),
            "indexed_documents": manifest["documents"],
            "source_revision": manifest["source_revision"],
            "botok_word_only_lines": manifest["botok_word_only_lines"],
            "botok_surface_only_lines": manifest["botok_surface_only_lines"],
            "source": {
                "text_version_id": seed.text_version_id,
                "source_start": seed.start,
                "focus_span": seed.focus,
                "alignment_span": _span(sample, 0, len(sample)),
            },
            "tests": results,
        }

    @staticmethod
    def _combine_corpora(responses, manifests, limit):
        tests = {test["id"]: test | {"hits": []} for test in responses[0]["tests"]}
        for response in responses[1:]:
            for test in response["tests"]:
                combined = tests[test["id"]]
                combined["windows_examined"] += test["windows_examined"]
                combined["truncated"] |= test["truncated"]
                combined["match_found"] |= test["match_found"]

        def candidates(supplemental):
            def per_corpus(response):
                tests = [
                    test for test in response["tests"] if test.get("complementary", False) == supplemental
                ]
                for hits in zip_longest(*(test["hits"] for test in tests)):
                    yield from (
                        (test["id"], hit) for test, hit in zip(tests, hits, strict=True) if hit is not None
                    )

            streams = [per_corpus(response) for response in responses]
            for group in zip_longest(*streams):
                yield from (item for item in group if item is not None)

        seen = set()

        def distinct(entries):
            for test_id, hit in entries:
                key = (hit["pin"]["document_sha256"], *hit["match_span"])
                if key not in seen:
                    seen.add(key)
                    yield test_id, hit

        primary = list(islice(distinct(candidates(False)), limit))
        supplemental = list(islice(distinct(candidates(True)), min(2, limit - bool(primary))))
        for test_id, hit in primary[: limit - len(supplemental)] + supplemental:
            tests[test_id]["hits"].append(hit)
        totals = {
            key: sum(response[key] for response in responses)
            for key in ("indexed_documents", "botok_word_only_lines", "botok_surface_only_lines")
        }
        return (
            responses[0]
            | totals
            | {
                "tests": list(tests.values()),
                "corpora": [
                    {
                        key: manifest[key]
                        for key in ("repository", "source_revision", "corpus_revision", "documents")
                    }
                    for manifest in manifests
                ],
            }
        )

    @staticmethod
    def _run_tests(db, tests, request, seed, sample, source_line):
        results, matches = [], []
        for test in tests:
            if test.kind == "witness":
                rows = _nearby_windows(db, [unit[0] for unit in sample], request.scope)
                ranked = _rank_witness(rows[:CANDIDATE_LIMIT], seed, sample)
            else:
                steps, terms = _compile(test.sequence)
                rows = _pattern_windows(db, terms, request.scope, sample)
                ranked = _rank_construction(rows[:CANDIDATE_LIMIT], seed, sample, steps)
            if source_line is not None and test.kind == "construction":
                matches.append(_independent_usage(db, ranked, source_line, request.limit))
            else:
                matches.append(_best(ranked, request.limit))
            results.append(
                {
                    "id": test.id,
                    "kind": test.kind,
                    "windows_examined": min(len(rows), CANDIDATE_LIMIT),
                    "truncated": len(rows) > CANDIDATE_LIMIT,
                    "match_found": bool(matches[-1]),
                    "hits": [],
                }
            )
        return results, (
            (result, hit)
            for group in zip_longest(*matches)
            for result, hit in zip(results, group, strict=True)
            if hit is not None
        )

    def _complementary_hits(self, db, manifest, matches, primary, request, seed, source_line):
        limit = min(2, request.limit - bool(primary))
        if not limit:
            return []
        spans = {(h["pin"]["path"], *h["match_span"]) for _, h in primary}
        contexts = {(h["pin"]["path"], h["context_start"], h["tibetan"]) for _, h in primary}
        selected = []
        for result, match in matches:
            span = (match.path, match.start, match.end)
            if span in spans:
                continue
            hit = self._describe(db, manifest, match, seed, request, source_line)
            context = (match.path, hit["context_start"], hit["tibetan"])
            focal_variant = any(change["touches_focus"] for change in hit.get("changes", []))
            if context in contexts or (hit["target_line_repeated"] and not focal_variant):
                continue
            spans.add(span)
            contexts.add(context)
            selected.append((result, hit))
            if len(selected) == limit:
                break
        return selected

    @staticmethod
    def _defaults(seed, sample):
        tests = [ConcordanceTest(id="wording", kind="witness")]
        a, b = seed.focus or _span(sample, 0, min(3, len(sample)))
        if b - a <= 160 and TIBETAN.search(seed.text[a:b]):
            tests.append(
                ConcordanceTest(
                    id="usage", kind="construction", sequence=[ConcordanceAtom(form=seed.text[a:b])]
                )
            )
        return tests

    @staticmethod
    def _describe(db, manifest, hit, seed, request, source_line):
        document = db.execute("SELECT * FROM documents WHERE id=?", (hit.document_id,)).fetchone()
        excerpt = _excerpt(document, manifest, hit.start, hit.end)
        if source_line is not None:
            text = excerpt["tibetan"]
            first = excerpt["context_start"]
            excerpt["target_line_repeated"] = _repeats(
                source_line, document["body"], first, first + len(text), _syllables(text)
            )
        metadata = excerpt["locator"]["metadata"]
        relation = (
            "same_source"
            if _same_source(seed, metadata)
            else "same_work"
            if (request.scope.work_id and request.scope.work_id == metadata.get("work_id"))
            else "corpus_parallel"
        )
        pin = ConcordanceEvidencePin(
            corpus_revision=manifest["corpus_revision"],
            path=document["path"],
            document_sha256=document["sha"],
            start=hit.start,
            end=hit.end,
        )
        for cue in hit.evidence.get("cues", []):
            a, b = cue["span"]
            cue["text"] = document["body"][a:b]
        for change in hit.evidence.get("changes", []):
            a, b = change["source_span"]
            c, d = change["corpus_span"]
            change["source_text"] = seed.text[a:b]
            change["corpus_text"] = document["body"][c:d]
        return {**excerpt, **hit.evidence, "relation": relation, "pin": pin.model_dump()}

    def retain(self, pins, *, project_id=None):
        with ExitStack() as stack:
            active = {
                manifest["corpus_revision"]: (db, manifest)
                for db, manifest in self._indexes(stack, project_id)
            }
            excerpts = []
            for pin in pins:
                if pin.corpus_revision not in active:
                    fail(
                        "CONCORDANCE_STALE", "The corpus revision changed. Retrieve the evidence again.", 409
                    )
                db, manifest = active[pin.corpus_revision]
                document = db.execute("SELECT * FROM documents WHERE path=?", (pin.path,)).fetchone()
                if not document or document["sha"] != pin.document_sha256 or pin.end > len(document["body"]):
                    fail(
                        "CONCORDANCE_STALE",
                        "The selected concordance evidence no longer identifies its exact source.",
                        409,
                    )
                excerpts.append({**_excerpt(document, manifest, pin.start, pin.end), "pin": pin.model_dump()})
            return excerpts
