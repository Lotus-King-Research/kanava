"""Literal local corpus and bilingual memory over every retained translation version."""
from __future__ import annotations

import json
from difflib import SequenceMatcher

from .contracts import DraftSave, MemoryReuse
from .errors import fail
from .storage import identity


class Memory:
    def __init__(self, workspace, policies, editor):
        self.w, self.r, self.p, self.editor = workspace, workspace.repo, policies, editor
        with self.r.connection() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS memory_index(
                  record_id TEXT PRIMARY KEY REFERENCES records(id), kind TEXT NOT NULL,
                  edition_id TEXT NOT NULL, version_id TEXT NOT NULL, segment_id INTEGER NOT NULL,
                  source_text TEXT NOT NULL, target_text TEXT NOT NULL, search_text TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS memory_edition ON memory_index(edition_id,segment_id);
                CREATE VIRTUAL TABLE IF NOT EXISTS memory_search USING fts5(search_text, tokenize='trigram');
            ''')

    def sync(self, db):
        # Rebuildable projection, indexed in the same transaction as the search snapshot.
        cursor = db.execute("SELECT value FROM metadata WHERE key='memory_cursor'").fetchone()
        after = int(cursor[0]) if cursor else 0
        through = db.execute('SELECT coalesce(max(rowid),0) FROM records').fetchone()[0]
        for row in db.execute("SELECT rowid,id,kind,artifact_ref FROM records WHERE rowid>? AND rowid<=? "
                              "AND kind IN ('draft','pair_revision','proposal') ORDER BY rowid", (after, through)).fetchall():
            value = self.r.document(db, row['artifact_ref'])
            if row['kind'] == 'proposal' and value.get('proposed_alignment') is None:
                continue  # Partial suggestions and invalid raw responses are not translations.
            text = value.get('text', value.get('target_text', value.get('new_text', '')))
            if not text.strip():
                continue
            source = self.w.segment(db, value['text_version_id'], value['segment_id']).source_text
            search = source.casefold() + '\n' + text.casefold()
            inserted = db.execute('INSERT OR IGNORE INTO memory_index VALUES(?,?,?,?,?,?,?,?)',
                (row['id'], row['kind'], value['translation_edition_id'], value['text_version_id'], value['segment_id'], source, text, search))
            if inserted.rowcount:
                memory_row = db.execute('SELECT rowid FROM memory_index WHERE record_id=?', (row['id'],)).fetchone()[0]
                db.execute('INSERT INTO memory_search(rowid,search_text) VALUES(?,?)', (memory_row, search))
        db.execute("INSERT INTO metadata VALUES('memory_cursor',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(through),))

    @staticmethod
    def _score(query, source, target):
        texts = [source.casefold(), target.casefold()]
        if query in texts:
            return 1.0
        if any(query in text for text in texts):
            return .95
        # Approximation is explicitly labeled; it never changes stored text or anchors.
        scores = []
        for text in texts:
            match = SequenceMatcher(None, query, text[:12000], autojunk=False).find_longest_match()
            start = max(0, match.b - match.a)
            scores.append(SequenceMatcher(None, query, text[start:start + len(query)], autojunk=False).ratio() * .9)
        return max(scores)

    def describe(self, db, record_id, policy=None):
        row = db.execute('SELECT * FROM memory_index WHERE record_id=?', (record_id,)).fetchone()
        if not row:
            fail('NOT_FOUND', 'This retained record is not a translation memory entry.', 404)
        value = self.r.load(db, record_id)
        edition = self.w.edition(db, row['edition_id'])
        project, _ = self.r.entity(db, edition.project_id, kind='project')
        head = self.w.head(db, edition.translation_edition_id, row['segment_id'])
        draft = db.execute('SELECT record_id FROM drafts WHERE edition_id=? AND segment_id=?', (row['edition_id'], row['segment_id'])).fetchone()
        current = (draft and draft[0] == record_id) if row['kind'] == 'draft' else bool(head and head['pair_revision_id'] == record_id)
        ready_row = db.execute('SELECT revision,policy_ref,ready FROM ready WHERE edition_id=? AND segment_id=?', (row['edition_id'], row['segment_id'])).fetchone()
        same_head = bool(head and row['target_text'] == head['target_text'])
        ready = bool(same_head and ready_row and ready_row['ready'] and ready_row['revision'] == head['revision'])
        if ready:
            ready = not self.p.status(db, edition, row['source_text'], ready_row['policy_ref'])['outdated']
        was_ready = False
        if row['kind'] == 'pair_revision':
            for event in db.execute("SELECT artifact_ref FROM events WHERE entity_id=? AND kind='ready.changed'", (row['edition_id'],)):
                event_data = self.r.document(db, event[0])
                if event_data.get('segment_id') == row['segment_id'] and event_data.get('revision') == value['revision'] and event_data.get('ready'):
                    was_ready = True
                    break
        policy_ref = value.get('policy_snapshot_ref')
        compatible = None
        if policy is not None and policy_ref:
            compatible = self.p.fingerprint(self.r.document(db, policy_ref), row['source_text']) == self.p.fingerprint(policy, row['source_text'])
        reviewed = bool(row['kind'] == 'pair_revision' and db.execute("SELECT 1 FROM events WHERE entity_id=? AND kind='review.created' LIMIT 1", (record_id,)).fetchone())
        return {'record_id': record_id, 'record_ref': self.r.reference(db, record_id), 'kind': row['kind'],
                'project_id': edition.project_id, 'project_title': project['title'], 'source_edition_id': edition.source_edition_id,
                'text_version_id': row['version_id'], 'segment_id': row['segment_id'], 'translation_edition_id': row['edition_id'],
                'edition_name': edition.name, 'target_language': edition.target_language, 'source_text': row['source_text'],
                'target_text': row['target_text'], 'origin': value.get('origin', 'ai'), 'revision': value.get('revision'),
                'draft_sequence': value.get('sequence'), 'policy_snapshot_ref': policy_ref, 'compatible_policy': compatible,
                'current': bool(current), 'ready': ready if current else False, 'was_ready': was_ready, 'reviewed': reviewed,
                'created_at': value.get('created_at', value.get('updated_at'))}

    def search_in(self, db, query, *, approximate=False, language=None, edition_id=None, policy=None, limit=30, offset=0):
        query = query.strip().casefold()
        if not query or len(query) > 1000:
            fail('SCHEMA_INVALID', 'Search needs between 1 and 1,000 characters.')
        self.sync(db)
        clauses, args = [], []
        if len(query) >= 3:
            terms = [query]
            if approximate:
                step = max(1, (len(query) - 2) // 12)
                terms = list(dict.fromkeys(query[i:i+3] for i in range(0, len(query)-2, step)))[:16]
            expression = ' OR '.join('"' + term.replace('"', '""') + '"' for term in terms)
            clauses.append('m.rowid IN (SELECT rowid FROM memory_search WHERE memory_search MATCH ?)')
            args.append(expression)
        else:
            clauses.append('instr(m.search_text,?)>0')
            args.append(query)
        if not approximate:
            clauses.append('instr(m.search_text,?)>0')
            args.append(query)
        if edition_id:
            clauses.append('m.edition_id=?')
            args.append(edition_id)
        if language:
            clauses.append("json_extract(e.data,'$.target_language')=?")
            args.append(language)
        # Candidate limit is visible; never imply an exhaustive approximate result set.
        rows = db.execute('SELECT m.record_id,m.source_text,m.target_text FROM memory_index m JOIN entities e ON e.id=m.edition_id WHERE '
                          + ' AND '.join(clauses) + ' ORDER BY m.rowid DESC LIMIT 1001', args).fetchall()
        scored = [(self._score(query, row['source_text'], row['target_text']), row['record_id']) for row in rows[:1000]]
        scored.sort(reverse=True)
        values = []
        for score, record_id in scored:
            if score < .3:
                continue
            value = self.describe(db, record_id, policy)
            values.append({**value, 'score': score, 'match': 'exact' if score == 1 else 'literal' if score == .95 else 'approximate'})
        values.sort(key=lambda v: (v['score'], v['compatible_policy'] is True, v['ready'], v['reviewed'], v['current'], v['created_at'] or ''), reverse=True)
        limit, offset = max(1, min(limit, 100)), max(0, offset)
        return {'entries': values[offset:offset+limit], 'matched': len(values), 'candidate_limit_reached': len(rows) > 1000,
                'next_offset': offset + limit if len(values) > offset + limit else None}

    def search(self, query, **kwargs):
        with self.r.transaction() as db:
            return self.search_in(db, query, **kwargs)

    def corpus_in(self, db, query, limit=30, offset=0):
        if not query.strip() or len(query) > 1000:
            fail('SCHEMA_INVALID', 'Search needs between 1 and 1,000 characters.')
        limit, offset = max(1, min(limit, 100)), max(0, offset)
        # Exact source occurrences, including repeated occurrences and retained source editions.
        hits = []
        for source in self.r.entities(db, 'source_edition'):
            project, _ = self.r.entity(db, source['project_id'], kind='project')
            for version_id in dict.fromkeys([source['base_text_version_id'], source['active_text_version_id']]):
                version = self.w.version(db, version_id)
                position = 0
                while (position := version.source_text.find(query, position)) >= 0:
                    segment_row = db.execute('SELECT segment_id,data FROM segments WHERE text_version_id=? '
                        "AND json_extract(data,'$.source_start')<=? AND json_extract(data,'$.source_end')>=? LIMIT 1",
                        (version_id, position, position+len(query))).fetchone()
                    hits.append({'kind': 'corpus', 'project_id': source['project_id'], 'project_title': project['title'],
                        'source_edition_id': source['source_edition_id'], 'source_edition_name': source['name'], 'text_version_id': version_id,
                        'record_ref': self.r.reference(db, version_id), 'segment_id': segment_row[0] if segment_row else None,
                        'source_start': position, 'source_end': position+len(query), 'matched_text': query,
                        'source_text': json.loads(segment_row[1])['source_text'] if segment_row else version.source_text[max(0,position-150):position+len(query)+150]})
                    position += len(query)
        return {'entries': hits[offset:offset+limit], 'matched': len(hits), 'next_offset': offset+limit if len(hits)>offset+limit else None}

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
            provenance = self.r.artifact(db, {'schema_version': 1, 'kind': 'memory_reuse', 'memory_record_id': request.record_id,
                'memory_record_ref': entry['record_ref'], 'entry': entry})
            draft = self.editor._save(db, edition_id, segment_id, DraftSave(operation_id=identity('reuse_'),
                client_id=request.client_id, expected_sequence=request.expected_sequence, expected_parent_revision=request.expected_parent_revision,
                text=entry['target_text'], alignment=None, source_token_snapshot_id=None, marks=[], origin='memory_reuse', provenance_ref=provenance))
            result = draft.model_dump()
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result
