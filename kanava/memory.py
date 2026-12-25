"""Literal local corpus and bilingual memory over every retained translation version."""

from __future__ import annotations

import heapq
import json
from collections import OrderedDict
from difflib import SequenceMatcher
from functools import lru_cache
from threading import RLock

from .contracts import DraftSave, MemoryReuse
from .errors import fail
from .integrity import digest, json_bytes
from .policy_matching import PolicyMatcher
from .storage import SHARED_PROJECT, identity


def continues(repo, db, value):
    """The record a draft or an accepted revision goes on from, where splitting or merging other passages only
    gave its passage another number (carry_forward.py)."""
    if value.get('change_record_ref'):
        change = repo.document(db, value['change_record_ref']) if value['origin'] == 'memory_reuse' else {}
        ref = change.get('lineage_ref')
    else:
        ref = value.get('provenance_ref')
    return repo.document(db, ref).get('continues') if ref else None


class Memory:
    def __init__(self, workspace, policies, editor):
        self.w, self.r, self.p, self.editor = workspace, workspace.repo, policies, editor
        self._compiled_policies = OrderedDict()
        self._compiled_lock = RLock()
        # The passages of an edition that were in an earlier one (CarryForward.continued).
        self.continued = lambda _db, _edition_id: []
        with self.r.connection() as db:
            db.executescript(
                '\n'
                '                CREATE TABLE IF NOT EXISTS memory_index(\n'
                '                  record_id TEXT PRIMARY KEY REFERENCES records(id), kind TEXT NOT NULL,\n'
                '                  edition_id TEXT NOT NULL, version_id TEXT NOT NULL, segment_id INTEGER '
                'NOT NULL,\n'
                '                  source_text TEXT NOT NULL, target_text TEXT NOT NULL, search_text TEXT '
                'NOT NULL);\n'
                '                CREATE INDEX IF NOT EXISTS memory_edition ON memory_index(edition_id,'
                'segment_id);\n'
                '                CREATE TABLE IF NOT EXISTS memory_rank_index(\n'
                '                  record_id TEXT PRIMARY KEY REFERENCES records(id), policy_ref TEXT, '
                'created_at TEXT NOT NULL);\n'
                '                CREATE TABLE IF NOT EXISTS memory_continued(\n'
                '                  record_id TEXT PRIMARY KEY REFERENCES records(id)) WITHOUT ROWID;\n'
                '\n'
                '                CREATE VIRTUAL TABLE IF NOT EXISTS memory_search USING fts5(search_text, '
                'tokenize=\'trigram\');\n'
                '            '
            )

        from .translation_versions import install_schema

        with self.r.connection() as db:
            install_schema(db)

        from .project_search import install_search_schema

        with self.r.connection() as db:
            install_search_schema(db)

    def sync(self, db):
        # Rebuildable projection, indexed in the same transaction as the search snapshot.
        cursor = db.execute("SELECT value FROM metadata WHERE key='memory_cursor'").fetchone()
        after = int(cursor[0]) if cursor else 0
        through = db.execute('SELECT coalesce(max(rowid),0) FROM records').fetchone()[0]
        for row in db.execute(
            "SELECT rowid,id,kind,artifact_ref FROM records WHERE rowid>? AND rowid<=? "
            "AND kind IN ('draft','pair_revision','proposal','translation_edition') ORDER BY rowid",
            (after, through),
        ).fetchall():
            value = self.r.document(db, row['artifact_ref'])
            if row['kind'] == 'translation_edition':
                if value.get('continued_by'):
                    self._renumber(db, value['continued_by'])
                continue
            if row['kind'] == 'proposal':
                # A partial suggestion is not a translation (Proposal.proposed_alignment), and one that moved
                # with its passage is found as it was made.
                if value.get('proposed_alignment') is None or value.get('continues_proposal_id'):
                    continue
            elif earlier_id := continues(self.r, db, value):
                db.execute('INSERT OR IGNORE INTO memory_continued VALUES(?)', (earlier_id,))
            text = value.get('text', value.get('target_text', value.get('new_text', '')))
            if not text.strip():
                continue
            source = self.w.segment(db, value['text_version_id'], value['segment_id']).source_text
            search = source.casefold() + '\n' + text.casefold()
            inserted = db.execute(
                'INSERT OR IGNORE INTO memory_index VALUES(?,?,?,?,?,?,?,?)',
                (
                    row['id'],
                    row['kind'],
                    value['translation_edition_id'],
                    value['text_version_id'],
                    value['segment_id'],
                    source,
                    text,
                    search,
                ),
            )
            if inserted.rowcount:
                memory_row = db.execute(
                    'SELECT rowid FROM memory_index WHERE record_id=?', (row['id'],)
                ).fetchone()[0]
                db.execute('INSERT INTO memory_search(rowid,search_text) VALUES(?,?)', (memory_row, search))
        db.execute(
            (
                "INSERT INTO metadata VALUES('memory_cursor',?) ON CONFLICT(key) DO UPDATE SET "
                "value=excluded.value"
            ),
            (str(through),),
        )

        # Immutable rank attributes are decoded once at indexing, not for
        # every candidate on every search. This projection also backfills older
        # libraries without altering their retained translation records.
        rank_cursor = db.execute("SELECT value FROM metadata WHERE key='memory_rank_cursor'").fetchone()
        rank_after = int(rank_cursor[0]) if rank_cursor else 0
        rank_through = db.execute('SELECT coalesce(max(rowid),0) FROM memory_index').fetchone()[0]
        if rank_through > rank_after:
            db.execute(
                (
                    "INSERT OR IGNORE INTO memory_rank_index\n"
                    "                SELECT m.record_id,json_extract(a.content,'$.policy_snapshot_ref'),\n"
                    "                coalesce(json_extract(a.content,'$.created_at'),json_extract(a.content,"
                    "'$.updated_at'),'')\n"
                    "                FROM memory_index m JOIN records r ON r.id=m.record_id JOIN artifacts a "
                    "ON a.hash=r.artifact_ref\n"
                    "                WHERE m.rowid>? AND m.rowid<=?"
                ),
                (rank_after, rank_through),
            )
            db.execute(
                (
                    "INSERT INTO metadata VALUES('memory_rank_cursor',?) ON CONFLICT(key) DO UPDATE SET "
                    "value=excluded.value"
                ),
                (str(rank_through),),
            )

    def _renumber(self, db, edition_id):
        """Splitting or merging passages made this edition: all that its other passages ever said is found
        under their numbers in it."""
        version_id = self.w.edition(db, edition_id).text_version_id
        db.executemany(
            'UPDATE memory_index SET edition_id=?,version_id=?,segment_id=? WHERE edition_id=? AND '
            'segment_id=?',
            [
                (edition_id, version_id, number, *earlier)
                for number, *earlier in self.continued(db, edition_id)
            ],
        )

    @staticmethod
    @lru_cache(maxsize=65536)
    def _score(query, source, target):
        texts = [source.casefold(), target.casefold()]
        if query in texts:
            return 1.0
        if any(query in text for text in texts):
            return 0.95
        # Approximation is explicitly labeled; it never changes stored text or anchors.
        scores = []
        for text in texts:
            match = SequenceMatcher(None, query, text[:12000], autojunk=False).find_longest_match()
            start = max(0, match.b - match.a)
            scores.append(
                SequenceMatcher(None, query, text[start : start + len(query)], autojunk=False).ratio() * 0.9
            )
        return max(scores)

    def compile_policy(self, snapshot, reference=None):
        key = reference or digest(json_bytes(snapshot))
        with self._compiled_lock:
            if key in self._compiled_policies:
                self._compiled_policies.move_to_end(key)
                return self._compiled_policies[key]
        matcher = PolicyMatcher(snapshot)
        with self._compiled_lock:
            self._compiled_policies[key] = matcher
            if len(self._compiled_policies) > 4:
                self._compiled_policies.popitem(last=False)
        return matcher

    def policy_matcher(self, db, reference, matchers):
        if reference not in matchers:
            matchers[reference] = self.compile_policy(self.r.document(db, reference), reference)
        return matchers[reference]

    def _edition_matcher(self, db, edition_id, matchers):
        if edition_id not in matchers:
            edition = self.w.edition(db, edition_id)
            matchers[edition_id] = self.compile_policy(self.p.effective(db, edition))
        return matchers[edition_id]

    def describe(self, db, record_id, policy=None, comparisons=None):
        row = db.execute('SELECT * FROM memory_index WHERE record_id=?', (record_id,)).fetchone()
        if not row:
            fail('NOT_FOUND', 'This retained record is not a translation memory entry.', 404)
        edition = self.w.edition(db, row['edition_id'])
        if SHARED_PROJECT.get() and edition.project_id != SHARED_PROJECT.get():
            fail('NOT_FOUND', 'This retained record is not a translation memory entry.', 404)
        value = self.r.load(db, record_id)
        project, _ = self.r.entity(db, edition.project_id, kind='project')
        head = self.w.head(db, edition.translation_edition_id, row['segment_id'])
        draft = db.execute(
            'SELECT record_id FROM drafts WHERE edition_id=? AND segment_id=?',
            (row['edition_id'], row['segment_id']),
        ).fetchone()
        current = (
            (draft and draft[0] == record_id)
            if row['kind'] == 'draft'
            else bool(head and head['pair_revision_id'] == record_id)
        )
        ready_row = db.execute(
            'SELECT revision,policy_ref,ready FROM ready WHERE edition_id=? AND segment_id=?',
            (row['edition_id'], row['segment_id']),
        ).fetchone()
        same_head = bool(head and row['target_text'] == head['target_text'])
        ready = bool(
            same_head and ready_row and ready_row['ready'] and ready_row['revision'] == head['revision']
        )
        if ready:
            if comparisons is None:
                ready = not self.p.status(db, edition, row['source_text'], ready_row['policy_ref'])[
                    'outdated'
                ]
            else:
                retained = self.policy_matcher(db, ready_row['policy_ref'], comparisons['retained'])
                current_policy = self._edition_matcher(db, row['edition_id'], comparisons['editions'])
                ready = retained.equivalent(current_policy, row['source_text'])
        was_ready = False
        if row['kind'] == 'pair_revision':
            event = db.execute(
                "SELECT ev.artifact_ref FROM events ev JOIN artifacts a ON a.hash=ev.artifact_ref "
                "WHERE ev.entity_id=? AND ev.kind='ready.changed' AND json_extract(a.content,"
                "'$.segment_id')=? "
                "AND json_extract(a.content,'$.revision')=? AND json_extract(a.content,'$.ready')=1 LIMIT 1",
                (row['edition_id'], row['segment_id'], value['revision']),
            ).fetchone()
            if event:
                event_data = self.r.document(db, event[0])
                was_ready = bool(
                    event_data.get('segment_id') == row['segment_id']
                    and event_data.get('revision') == value['revision']
                    and event_data.get('ready')
                )
        policy_ref = value.get('policy_snapshot_ref')
        compatible = None
        if policy is not None and policy_ref:
            if comparisons is None:
                compatible = self.p.currency(
                    self.r.document(db, policy_ref), row['source_text']
                ) == self.p.currency(policy, row['source_text'])
            else:
                retained = self.policy_matcher(db, policy_ref, comparisons['retained'])
                compatible = retained.equivalent(comparisons['query'], row['source_text'])
        reviewed = bool(
            row['kind'] == 'pair_revision'
            and db.execute(
                "SELECT 1 FROM events WHERE entity_id=? AND kind='review.created' LIMIT 1", (record_id,)
            ).fetchone()
        )
        return {
            'record_id': record_id,
            'record_ref': self.r.reference(db, record_id),
            'kind': row['kind'],
            'project_id': edition.project_id,
            'project_title': project['title'],
            'source_edition_id': edition.source_edition_id,
            'text_version_id': row['version_id'],
            'segment_id': row['segment_id'],
            'translation_edition_id': row['edition_id'],
            'edition_name': edition.name,
            'target_language': edition.target_language,
            'source_text': row['source_text'],
            'target_text': row['target_text'],
            'origin': value.get('origin', 'ai'),
            'revision': value.get('revision'),
            'draft_sequence': value.get('sequence'),
            'policy_snapshot_ref': policy_ref,
            'compatible_policy': compatible,
            'current': bool(current),
            'ready': ready if current else False,
            'was_ready': was_ready,
            'reviewed': reviewed,
            'created_at': value.get('created_at', value.get('updated_at')),
        }

    def search_in(
        self,
        db,
        query,
        *,
        approximate=False,
        language=None,
        edition_id=None,
        policy=None,
        limit=30,
        offset=0,
        per_passage=False,
    ):
        """per_passage: each passage once, at its best-ranked version, so one passage's many revisions
        never fill the page (#331)."""
        query = query.strip().casefold()
        if not query or len(query) > 1000 or '\x00' in query:
            fail('SCHEMA_INVALID', 'Search needs 1–1,000 characters without NUL.')
        self.sync(db)
        clauses, args = [], []
        if len(query) >= 3:
            terms = [query]
            if approximate:
                step = max(1, (len(query) - 2) // 12)
                terms = list(dict.fromkeys(query[i : i + 3] for i in range(0, len(query) - 2, step)))[:16]
            expression = ' OR '.join('"' + term.replace('"', '""') + '"' for term in terms)
            clauses.append('m.rowid IN (SELECT rowid FROM memory_search WHERE memory_search MATCH ?)')
            args.append(expression)
        else:
            clauses.append('instr(m.search_text,?)>0')
            args.append(query)
        if not approximate:
            clauses.append('instr(m.search_text,?)>0')
            args.append(query)
        # A passage's wording is found where the passage is now, and once. What passages said before they were
        # split or merged is left behind with their edition.
        clauses.append('m.record_id NOT IN (SELECT record_id FROM memory_continued)')
        clauses.append("json_extract(e.data,'$.continued_by') IS NULL")
        if edition_id:
            clauses.append('m.edition_id=?')
            args.append(edition_id)
        if project := SHARED_PROJECT.get():
            clauses.append('e.project_id=?')
            args.append(project)
        if language:
            clauses.append("json_extract(e.data,'$.target_language')=?")
            args.append(language)
        # Rank lightweight projections; load and verify full historical
        # authorities only for the returned page. No fixed candidate cap hides
        # older work, and repeated policy/source combinations are checked once.
        limit, offset = max(1, min(limit, 100)), max(0, offset)
        sql = (
            "SELECT m.record_id,m.kind,m.edition_id,m.segment_id,m.source_text,m.target_text,\n"
            "            h.record_id head_id,h.revision head_revision,hr.target_text head_text,d.record_id "
            "draft_id,\n"
            "            ready.ready ready_value,ready.revision ready_revision,ready.policy_ref "
            "ready_policy_ref,\n"
            "            rank.policy_ref,rank.created_at,\n"
            "            EXISTS(SELECT 1 FROM events ev WHERE ev.entity_id=m.record_id AND "
            "ev.kind='review.created') reviewed\n"
            "            FROM memory_index m JOIN entities e ON e.id=m.edition_id\n"
            "            JOIN memory_rank_index rank ON rank.record_id=m.record_id\n"
            "            LEFT JOIN heads h ON h.edition_id=m.edition_id AND h.segment_id=m.segment_id\n"
            "            LEFT JOIN revisions hr ON hr.id=h.record_id\n"
            "            LEFT JOIN drafts d ON d.edition_id=m.edition_id AND d.segment_id=m.segment_id\n"
            "            LEFT JOIN ready ON ready.edition_id=m.edition_id AND ready.segment_id=m.segment_id\n"
            "            WHERE "
        ) + ' AND '.join(clauses)
        ready_sql, ready_args = 'SELECT 1 FROM ready WHERE ready=1', []
        if edition_id:
            ready_sql += ' AND edition_id=?'
            ready_args.append(edition_id)
        if (
            not approximate
            and policy is None
            and not db.execute(ready_sql + ' LIMIT 1', ready_args).fetchone()
        ):
            # Without Ready marks or a requested policy comparison, the entire
            # literal ranking is SQL-expressible. Sort/page lightweight rows in
            # SQLite instead of materializing all historical matches in Python.
            db.create_function('unicode_fold', 1, str.casefold, deterministic=True)
            counted = "count(DISTINCT m.edition_id||':'||m.segment_id)" if per_passage else 'count(*)'
            count = db.execute(
                'SELECT '
                + counted
                + ' FROM memory_index m JOIN entities e ON e.id=m.edition_id WHERE '
                + ' AND '.join(clauses),
                args,
            ).fetchone()[0]
            order = """score DESC,(kind='pair_revision' AND reviewed) DESC,
                coalesce(CASE WHEN kind='draft' THEN draft_id=record_id ELSE head_id=record_id END,0) DESC,
                created_at DESC,record_id DESC"""
            scored = (
                (
                    "SELECT *,CASE WHEN unicode_fold(source_text)=? OR unicode_fold(target_text)=? THEN 1.0 "
                    "ELSE 0.95 END score\n"
                    "                FROM ("
                )
                + sql
                + ')'
            )
            if per_passage:
                scored = (
                    'SELECT * FROM (SELECT *,ROW_NUMBER() OVER (PARTITION BY edition_id,segment_id ORDER BY '
                    + order
                    + ') passage_rank FROM ('
                    + scored
                    + ')) WHERE passage_rank=1'
                )
            selected = db.execute(
                'SELECT record_id,score FROM (' + scored + ') ORDER BY ' + order + ' LIMIT ? OFFSET ?',
                [query, query, *args, limit, offset],
            ).fetchall()
            values = [
                {
                    **self.describe(db, row['record_id']),
                    'score': row['score'],
                    'match': 'exact' if row['score'] == 1 else 'literal',
                }
                for row in selected
            ]
            return {
                'entries': values,
                'matched': count,
                'candidate_limit_reached': False,
                'ranking_scope': 'all_literal_matches',
                'next_offset': offset + limit if count > offset + limit else None,
            }
        rows = db.execute(sql, args)
        count, compatible_cache, readiness_cache = 0, {}, {}
        comparisons = {
            'retained': {},
            'editions': {},
            'query': self.compile_policy(policy) if policy is not None else None,
        }

        def candidates():
            nonlocal count
            for row in rows:
                score = (
                    self._score(query, row['source_text'], row['target_text'])
                    if approximate
                    else (
                        1.0
                        if query in (row['source_text'].casefold(), row['target_text'].casefold())
                        else 0.95
                    )
                )
                if score < 0.3:
                    continue
                current = (
                    row['draft_id'] == row['record_id']
                    if row['kind'] == 'draft'
                    else row['head_id'] == row['record_id']
                )
                ready = bool(
                    current
                    and row['target_text'] == row['head_text']
                    and row['ready_value']
                    and row['ready_revision'] == row['head_revision']
                )
                if ready:
                    key = (row['edition_id'], row['source_text'], row['ready_policy_ref'])
                    if key not in readiness_cache:
                        retained = self.policy_matcher(db, row['ready_policy_ref'], comparisons['retained'])
                        current_policy = self._edition_matcher(db, row['edition_id'], comparisons['editions'])
                        readiness_cache[key] = retained.equivalent(current_policy, row['source_text'])
                    ready = readiness_cache[key]
                compatible = None
                if policy is not None and row['policy_ref']:
                    key = (row['policy_ref'], row['source_text'])
                    if key not in compatible_cache:
                        retained = self.policy_matcher(db, row['policy_ref'], comparisons['retained'])
                        compatible_cache[key] = retained.equivalent(comparisons['query'], row['source_text'])
                    compatible = compatible_cache[key]
                reviewed = row['kind'] == 'pair_revision' and bool(row['reviewed'])
                count += 1
                rank = (
                    score,
                    compatible is True,
                    ready,
                    reviewed,
                    bool(current),
                    row['created_at'],
                    row['record_id'],
                )
                yield rank, row['record_id'], score, (row['edition_id'], row['segment_id'])

        ranked = candidates()
        if per_passage:
            best = {}
            for item in ranked:
                if item[3] not in best or item[0] > best[item[3]][0]:
                    best[item[3]] = item
            ranked, count = best.values(), len(best)
        selected = heapq.nlargest(offset + limit, ranked, key=lambda item: item[0])
        values = []
        for _, record_id, score, _ in selected[offset : offset + limit]:
            value = self.describe(db, record_id, policy, comparisons)
            values.append(
                {
                    **value,
                    'score': score,
                    'match': 'exact' if score == 1 else 'literal' if score == 0.95 else 'approximate',
                }
            )
        return {
            'entries': values,
            'matched': count,
            'candidate_limit_reached': False,
            'ranking_scope': 'retrieved_trigrams' if approximate else 'all_literal_matches',
            'next_offset': offset + limit if count > offset + limit else None,
        }

    def search(self, query, **kwargs):
        with self.r.transaction() as db:
            return self.search_in(db, query, **kwargs)

    def corpus_in(self, db, query, limit=30, offset=0):
        if not query.strip() or len(query) > 1000:
            fail('SCHEMA_INVALID', 'Search needs between 1 and 1,000 characters.')
        limit, offset = max(1, min(limit, 100)), max(0, offset)
        # Retain every historical source version, including intermediate
        # ancestors. Page the returned hits without retaining the complete hit set.
        # Versions that only divide the same text otherwise (a split or a merge) are one text.
        hits, matched, texts = [], 0, set()
        for source in self.r.entities(db, 'source_edition', SHARED_PROJECT.get()):
            project, _ = self.r.entity(db, source['project_id'], kind='project')
            pending = list(dict.fromkeys([source['base_text_version_id'], source['active_text_version_id']]))
            seen = set()
            while pending:
                version_id = pending.pop()
                if version_id in seen:
                    continue
                seen.add(version_id)
                version = self.w.version(db, version_id)
                if version.parent_text_version_id:
                    pending.append(version.parent_text_version_id)
                if (source['source_edition_id'], version.source_sha256) in texts:
                    continue
                texts.add((source['source_edition_id'], version.source_sha256))
                position = 0
                while (position := version.source_text.find(query, position)) >= 0:
                    if offset <= matched < offset + limit:
                        segment_row = db.execute(
                            'SELECT segment_id,data FROM segments WHERE text_version_id=? '
                            "AND json_extract(data,'$.source_start')<=? AND json_extract(data,"
                            "'$.source_end')>=? LIMIT 1",
                            (version_id, position, position + len(query)),
                        ).fetchone()
                        hits.append(
                            {
                                'kind': 'corpus',
                                'project_id': source['project_id'],
                                'project_title': project['title'],
                                'source_edition_id': source['source_edition_id'],
                                'source_edition_name': source['name'],
                                'text_version_id': version_id,
                                'record_ref': self.r.reference(db, version_id),
                                'segment_id': segment_row[0] if segment_row else None,
                                'source_start': position,
                                'source_end': position + len(query),
                                'matched_text': query,
                                'source_text': json.loads(segment_row[1])['source_text']
                                if segment_row
                                else version.source_text[
                                    max(0, position - 150) : position + len(query) + 150
                                ],
                            }
                        )
                    matched += 1
                    position += 1
        return {
            'entries': hits,
            'matched': matched,
            'next_offset': offset + limit if matched > offset + limit else None,
        }

    def corpus(self, query, **kwargs):
        with self.r.connection() as db:
            return self.corpus_in(db, query, **kwargs)

    def reuse(self, edition_id, segment_id, request: MemoryReuse):
        payload = {'edition_id': edition_id, 'segment_id': segment_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            previous = self.r.operation(db, request.operation_id, payload)
            if previous is not None:
                return previous
            self.sync(db)
            entry = self.describe(db, request.record_id)
            edition = self.w.edition(db, edition_id)
            if edition.target_language != entry['target_language']:
                fail('TARGET_MISMATCH', 'Memory reuse requires the same target language.')
            provenance = self.r.artifact(
                db,
                {
                    'schema_version': 1,
                    'kind': 'memory_reuse',
                    'memory_record_id': request.record_id,
                    'memory_record_ref': entry['record_ref'],
                    'entry': entry,
                },
            )
            draft = self.editor.save_in(
                db,
                edition_id,
                segment_id,
                DraftSave(
                    operation_id=identity('reuse_'),
                    client_id=request.client_id,
                    expected_sequence=request.expected_sequence,
                    expected_parent_revision=request.expected_parent_revision,
                    text=entry['target_text'],
                    source_token_snapshot_id=None,
                    marks=[],
                    origin='memory_reuse',
                    provenance_ref=provenance,
                ),
            )
            result = draft.model_dump()
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result
