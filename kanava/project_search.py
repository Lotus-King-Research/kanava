"""Incremental, rebuildable project search with exact scalar occurrence cursors."""

from __future__ import annotations

import json

from .case_folding import fold, matcher
from .case_folding import install as install_folding
from .errors import fail
from .integrity import digest, json_bytes

SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_document_index(
 doc_key TEXT PRIMARY KEY, project_id TEXT NOT NULL, kind TEXT NOT NULL,
 edition_id TEXT, version_id TEXT, segment_id INTEGER, record_id TEXT NOT NULL,
 text_hash TEXT NOT NULL, text TEXT NOT NULL, binding TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS memory_document_project ON memory_document_index(project_id,kind,doc_key);
CREATE VIRTUAL TABLE IF NOT EXISTS memory_document_search USING fts5(text,tokenize='trigram');
"""


NOTE_FIELDS_VERSION = '2'


def note_fields(note):
    """Every note field a reader can search for, as the passage Notes filter reads them."""
    variants = [
        str(v) for variant in note.get('variants') or [] for v in variant.values() if v not in (None, '')
    ]
    reference = [str(v) for v in (note.get('reference') or {}).values() if v not in (None, '')]
    return {
        'body': note.get('body', ''),
        'raw_apparatus': note.get('raw_apparatus', ''),
        'anchor_text': note.get('anchor_text', ''),
        'lemma': note.get('lemma') or '',
        'original_marker': note.get('original_marker') or '',
        'tags': '\n'.join(note.get('tags') or []),
        'variants': '\n'.join(variants),
        'reference': '\n'.join(reference),
    }


def install_search_schema(db):
    db.executescript(SCHEMA)


class ProjectSearch:
    def __init__(self, services):
        self.s, self.w, self.r = services, services.workspace, services.workspace.repo

    def _put(self, db, key, project_id, kind, record_id, text, binding):
        encoded = json_bytes(binding).decode()
        fingerprint = digest(text)
        prior = db.execute(
            'SELECT rowid,record_id,text_hash,binding FROM memory_document_index WHERE doc_key=?', (key,)
        ).fetchone()
        if prior and tuple(prior)[1:] == (record_id, fingerprint, encoded):
            return False
        if prior:
            db.execute('DELETE FROM memory_document_search WHERE rowid=?', (prior['rowid'],))
            db.execute(
                'UPDATE memory_document_index SET edition_id=?,version_id=?,segment_id=?,record_id=?,'
                'text_hash=?,text=?,binding=? WHERE doc_key=?',
                (
                    binding.get('translation_edition_id'),
                    binding.get('text_version_id'),
                    binding.get('segment_id'),
                    record_id,
                    fingerprint,
                    text,
                    encoded,
                    key,
                ),
            )
            rowid = prior['rowid']
        else:
            rowid = db.execute(
                'INSERT INTO memory_document_index VALUES(?,?,?,?,?,?,?,?,?,?)',
                (
                    key,
                    project_id,
                    kind,
                    binding.get('translation_edition_id'),
                    binding.get('text_version_id'),
                    binding.get('segment_id'),
                    record_id,
                    fingerprint,
                    text,
                    encoded,
                ),
            ).lastrowid
        db.execute('INSERT INTO memory_document_search(rowid,text) VALUES(?,?)', (rowid, text))
        return True

    def _source(self, db, source, version_id):
        version = self.w.version(db, version_id)
        manifest = db.execute(
            'SELECT record_id FROM manifests WHERE text_version_id=?', (version_id,)
        ).fetchone()
        source_key = 'source:' + version_id + ':'
        full_key = source_key + '000000000000'
        changed = False
        if manifest:
            old = db.execute(
                'SELECT rowid FROM memory_document_index WHERE doc_key=?', (full_key,)
            ).fetchone()
            if old:
                db.execute('DELETE FROM memory_document_search WHERE rowid=?', (old[0],))
                db.execute('DELETE FROM memory_document_index WHERE doc_key=?', (full_key,))
                changed = True
            for row in db.execute(
                'SELECT segment_id,source_text FROM segments WHERE text_version_id=? ORDER BY segment_id',
                (version_id,),
            ):
                key = source_key + str(row['segment_id']).zfill(12)
                if db.execute('SELECT 1 FROM memory_document_index WHERE doc_key=?', (key,)).fetchone():
                    continue
                binding = {
                    'source_edition_id': source['source_edition_id'],
                    'text_version_id': version_id,
                    'translation_edition_id': None,
                    'segment_id': row['segment_id'],
                    'side': 'source',
                }
                changed |= self._put(
                    db,
                    key,
                    source['project_id'],
                    'source',
                    manifest['record_id'],
                    row['source_text'],
                    binding,
                )
        elif not db.execute('SELECT 1 FROM memory_document_index WHERE doc_key=?', (full_key,)).fetchone():
            binding = {
                'source_edition_id': source['source_edition_id'],
                'text_version_id': version_id,
                'translation_edition_id': None,
                'segment_id': None,
                'side': 'source',
            }
            changed |= self._put(
                db, full_key, source['project_id'], 'source', version_id, version.source_text, binding
            )
        return changed

    def _forget(self, db, prefix):
        """Drop an edition's translation, or a version of the source, from the index."""
        docs = 'FROM memory_document_index WHERE doc_key>=? AND doc_key<?'
        keys = (prefix + ':', prefix + ';')
        db.execute(f'DELETE FROM memory_document_search WHERE rowid IN (SELECT rowid {docs})', keys)
        return db.execute(f'DELETE {docs}', keys).rowcount > 0

    @staticmethod
    def _left_behind(db):
        """The editions that others have taken the place of since passages were split or merged, and the
        versions of the source only those were made on. The same text is found where it goes on."""
        editions, behind, used = set(), set(), set()
        for row in db.execute(
            """SELECT id,json_extract(data,'$.text_version_id') version,json_extract(data,'$.archived')
            archived,json_extract(data,'$.continued_by') continued_by FROM entities
            WHERE kind='translation_edition'"""
        ):
            if row['continued_by']:
                editions.add(row['id'])
                behind.add(row['version'])
            elif not row['archived']:
                used.add(row['version'])
        return editions, behind - used

    def sync(self):
        with self.r.transaction() as db:
            saved = db.execute("SELECT value FROM metadata WHERE key='memory_project_cursor'").fetchone()
            after = int(saved[0]) if saved else 0
            through = db.execute('SELECT coalesce(max(rowid),0) FROM records').fetchone()[0]
            fields = db.execute(
                "SELECT value FROM metadata WHERE key='memory_project_note_fields'"
            ).fetchone()
            reindex_notes = not fields or fields[0] != NOTE_FIELDS_VERSION
            if through == after and not reindex_notes:
                return
            changed, targets, sources, annotations = False, set(), {}, set()
            left_editions, left_versions = self._left_behind(db)
            records = db.execute(
                "SELECT id,kind,artifact_ref FROM records WHERE rowid>? AND rowid<=? "
                "AND kind IN ('source_edition','manifest','translation_edition','pair_revision','draft',"
                "'annotation') ORDER BY rowid",
                (after, through),
            )
            for row in records:
                kind = row['kind']
                value = self.r.document(db, row['artifact_ref'])
                if kind == 'source_edition':
                    for version_id in {value['base_text_version_id'], value['active_text_version_id']}:
                        sources.setdefault(version_id, value)
                elif kind == 'manifest':
                    version_id = value['text_version_id']
                    owner = db.execute(
                        "SELECT data FROM entities WHERE kind='source_edition' AND "
                        "(json_extract(data,'$.base_text_version_id')=? OR json_extract(data,"
                        "'$.active_text_version_id')=?) "
                        "ORDER BY json_extract(data,'$.is_original') DESC,rowid LIMIT 1",
                        (version_id, version_id),
                    ).fetchone()
                    if owner:
                        sources.setdefault(version_id, json.loads(owner[0]))
                elif kind == 'translation_edition':
                    if value['translation_edition_id'] in left_editions:
                        changed |= self._forget(db, 'target:' + value['translation_edition_id'])
                    if value['text_version_id'] in left_versions:
                        changed |= self._forget(db, 'source:' + value['text_version_id'])
                    elif not value['archived']:
                        owner, _ = self.r.entity(db, value['source_edition_id'], kind='source_edition')
                        sources.setdefault(value['text_version_id'], owner)
                elif kind in {'draft', 'pair_revision'}:
                    targets.add((value['translation_edition_id'], value['segment_id']))
                else:
                    annotations.add(value['annotation_id'])
            # Notes indexed before every searchable field was included are indexed again once.
            if reindex_notes:
                annotations.update(
                    row[0] for row in db.execute("SELECT id FROM entities WHERE kind='annotation'")
                )
                db.execute(
                    (
                        "INSERT INTO metadata VALUES('memory_project_note_fields',?) ON CONFLICT(key) DO "
                        "UPDATE SET value=excluded.value"
                    ),
                    (NOTE_FIELDS_VERSION,),
                )
            for version_id, owner in sources.items():
                if version_id not in left_versions:
                    changed |= self._source(db, owner, version_id)
            for edition_id, segment_id in sorted(targets):
                if edition_id in left_editions:
                    continue
                edition = self.w.edition(db, edition_id)
                draft = db.execute(
                    'SELECT record_id,data FROM drafts WHERE edition_id=? AND segment_id=?',
                    (edition_id, segment_id),
                ).fetchone()
                head = self.w.head(db, edition_id, segment_id)
                if draft:
                    value, record_id = json.loads(draft['data']), draft['record_id']
                elif head:
                    value, record_id = head, head['pair_revision_id']
                else:
                    continue
                binding = {
                    'source_edition_id': edition.source_edition_id,
                    'text_version_id': edition.text_version_id,
                    'translation_edition_id': edition_id,
                    'segment_id': segment_id,
                    'side': 'target',
                    'revision': value.get('base_revision', value.get('revision', 0)),
                    'draft_sequence': value.get('sequence'),
                }
                changed |= self._put(
                    db,
                    'target:' + edition_id + ':' + str(segment_id).zfill(12),
                    edition.project_id,
                    'target',
                    record_id,
                    value.get('text', value.get('target_text', '')),
                    binding,
                )
            for annotation_id in sorted(annotations):
                note, revision = self.r.entity(db, annotation_id, kind='annotation')
                record_id = db.execute(
                    'SELECT record_id FROM entities WHERE id=?', (annotation_id,)
                ).fetchone()[0]
                binding = {
                    'annotation_id': annotation_id,
                    'annotation_revision': revision,
                    'text_version_id': note['text_version_id'],
                    'segment_id': note['segment_id'],
                    'translation_edition_id': note['translation_edition_id'],
                    'side': 'annotation',
                    'note_type': note['type'],
                }
                for field, text in note_fields(note).items():
                    changed |= self._put(
                        db,
                        'annotation:' + annotation_id + ':' + field,
                        note['project_id'],
                        'annotations',
                        record_id,
                        text,
                        {**binding, 'field': field},
                    )
            db.execute(
                (
                    "INSERT INTO metadata VALUES('memory_project_cursor',?) ON CONFLICT(key) DO UPDATE SET "
                    "value=excluded.value"
                ),
                (str(through),),
            )
            if changed:
                db.execute(
                    "INSERT INTO metadata VALUES('memory_project_generation','1') ON CONFLICT(key) DO "
                    "UPDATE SET value=CAST(value AS INTEGER)+1"
                )

    def search(
        self,
        project_id,
        query,
        *,
        scope='all',
        after_key='',
        after_start=0,
        generation=None,
        limit=30,
        text_version_id=None,
        translation_edition_id=None,
    ):
        if not query or not query.strip() or len(query) > 1000 or '\x00' in query:
            fail('SCHEMA_INVALID', 'Search needs 1–1,000 literal Unicode characters without NUL.')
        if scope not in {'all', 'source', 'target', 'annotations'} or after_start < 0:
            fail('SCHEMA_INVALID', 'Invalid project-search scope or cursor.')
        self.sync()
        with self.r.connection() as db:
            db.execute('BEGIN')
            self.r.entity(db, project_id, kind='project')
            stored = db.execute("SELECT value FROM metadata WHERE key='memory_project_generation'").fetchone()
            current = int(stored[0]) if stored else 0
            if generation is not None and generation != current:
                fail(
                    'SEARCH_STALE',
                    'Project text changed after this search page. Refresh before continuing.',
                    409,
                )
            # English matches in any case, Tibetan exactly (case_folding.py, #404). The trigram index below
            # already ignores case, so it narrows the documents for either.
            needle, read = matcher(query)
            if read is fold:
                install_folding(db)
            clauses, args = (
                ['d.project_id=?', 'instr(kanava_fold(d.text),?)>0' if read is fold else 'instr(d.text,?)>0'],
                [project_id, needle],
            )
            if scope != 'all':
                clauses.append('d.kind=?')
                args.append(scope)
            # Go to asks for one text's passages, so other texts' matches never fill its page.
            if text_version_id:
                clauses.append('d.version_id=?')
                args.append(text_version_id)
            if translation_edition_id:
                clauses.append('d.edition_id=?')
                args.append(translation_edition_id)
            if len(query) >= 3:
                clauses.append(
                    'd.rowid IN (SELECT rowid FROM memory_document_search WHERE memory_document_search '
                    'MATCH ?)'
                )
                args.append('"' + query.replace('"', '""') + '"')
            where = ' AND '.join(clauses)
            total = db.execute(
                'SELECT count(*) FROM memory_document_index d WHERE ' + where, args
            ).fetchone()[0]
            rows = db.execute(
                'SELECT d.* FROM memory_document_index d WHERE '
                + where
                + ' AND d.doc_key>=? ORDER BY d.doc_key',
                [*args, after_key],
            )
            size, matches = max(1, min(limit, 100)), []
            for row in rows:
                at = after_start if row['doc_key'] == after_key else 0
                # Folding keeps every character in place, so a match in the folded text is the same span of
                # the text.
                text = read(row['text'])
                while (at := text.find(needle, at)) >= 0:
                    binding = json.loads(row['binding'])
                    start, end = at, at + len(needle)
                    preview_start = max(0, start - 80)
                    match = {
                        **binding,
                        'project_id': project_id,
                        'kind': row['kind'],
                        'doc_key': row['doc_key'],
                        'record_id': row['record_id'],
                        'record_ref': self.r.reference(db, row['record_id']),
                        'text_sha256': row['text_hash'],
                        'start': start,
                        'end': end,
                        'matched_text': row['text'][start:end],
                        'preview': row['text'][preview_start : end + 80],
                        'preview_start': preview_start,
                        'text_length': len(row['text']),
                    }
                    if binding.get('translation_edition_id'):
                        match['edition_name'] = self.w.edition(db, binding['translation_edition_id']).name
                    if row['kind'] == 'source':
                        owner, _ = self.r.entity(db, binding['source_edition_id'], kind='source_edition')
                        match['source_name'] = owner['name']
                    matches.append(match)
                    if len(matches) > size:
                        previous = matches[size - 1]
                        return {
                            'entries': matches[:size],
                            'matching_documents': total,
                            'generation': current,
                            'next': {'after_key': previous['doc_key'], 'after_start': previous['start'] + 1},
                        }
                    at += 1
            return {'entries': matches, 'matching_documents': total, 'generation': current, 'next': None}
