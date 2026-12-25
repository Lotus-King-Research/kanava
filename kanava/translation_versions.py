"""Read every immutable translation checkpoint, including draft autosaves.

The small memory_* index is rebuildable. Original records, not this index, remain history authority. Hashes
describe the exact UTF-8 translated string, not JSON.

Splitting or merging passages gives the ones around them another number in a new edition, and their current
wording a record there. That record `continues` the earlier one: one version, listed once, with the versions
before it."""

from __future__ import annotations

import json

from .errors import fail
from .integrity import digest
from .memory import continues
from .people import name_versions
from .storage import KANAVA_AUTOMATION

_ROLES = {
    'local-user': 'reviewer',
    'agent': 'agent',
    'ai': 'translator',
    'translator-ai': 'translator',
    KANAVA_AUTOMATION: KANAVA_AUTOMATION,
}


# A passage's versions, where it is and where it was before others were split or merged (CarryForward.trail).
_VERSIONS = """WITH trail AS (
        SELECT json_extract(value,'$[0]') edition_id,json_extract(value,'$[1]') segment_id FROM json_each(?)),
    held AS (SELECT v.* FROM trail CROSS JOIN memory_versions v
        ON v.edition_id=trail.edition_id AND v.segment_id=trail.segment_id),
    versions AS (SELECT * FROM held WHERE record_id NOT IN
        (SELECT continues FROM held WHERE continues IS NOT NULL)) """


def install_schema(db):
    existed = db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_versions'").fetchone()
    db.executescript('''CREATE TABLE IF NOT EXISTS memory_versions(
        cursor INTEGER PRIMARY KEY, record_id TEXT NOT NULL UNIQUE REFERENCES records(id),
        edition_id TEXT NOT NULL, segment_id INTEGER NOT NULL, version_id TEXT NOT NULL,
        ordinal INTEGER NOT NULL, text_sha256 TEXT NOT NULL, author TEXT NOT NULL,
        saved_by TEXT NOT NULL, activity TEXT NOT NULL, text_changed INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS memory_versions_pair ON memory_versions(edition_id,segment_id,cursor);
    ''')
    if 'continues' not in {row[1] for row in db.execute('PRAGMA table_info(memory_versions)')}:
        db.execute('ALTER TABLE memory_versions ADD COLUMN continues TEXT')
    if not existed:
        db.execute("DELETE FROM metadata WHERE key='memory_versions_cursor'")


class TranslationVersions:
    def __init__(self, services):
        self.s, self.w, self.r = services, services.workspace, services.workspace.repo

    @staticmethod
    def text(value):
        return value['text'] if 'text' in value else value['target_text']

    def saved_by(self, db, value):
        ref = value.get('change_record_ref') or value.get('provenance_ref')
        actor = self.r.document(db, ref).get('actor') if ref else None
        if actor is not None:
            return _ROLES.get(actor, 'unknown')
        return {'ai': 'translator', 'ai_annotation': 'translator', 'agent': 'agent'}.get(
            value.get('origin'), 'unknown'
        )

    def provenance_author(self, db, value, seen=None):
        seen = set() if seen is None else seen
        origin = value.get('origin')
        if value.get('proposal_id') and value.get('request_id'):
            return 'translator'
        if origin in {'ai', 'ai_annotation'}:
            return KANAVA_AUTOMATION if self.saved_by(db, value) == KANAVA_AUTOMATION else 'translator'
        ref = value.get('provenance_ref')
        if ref and ref not in seen:
            seen.add(ref)
            provenance = self.r.document(db, ref)
            imported = provenance.get('extracted_payload')
            if (
                value.get('client_id') == 'completed-package-import'
                and isinstance(imported, dict)
                and imported.get('text') == self.text(value)
            ):
                return 'imported'
            source = provenance.get('memory_record_id') or provenance.get('pair_revision_id')
            if source:
                indexed = db.execute(
                    'SELECT author FROM memory_versions WHERE record_id=?', (source,)
                ).fetchone()
                return indexed[0] if indexed else self.provenance_author(db, self.r.load(db, source), seen)
            if origin == 'accepted_suggestion':
                proposals = [self.r.load(db, p) for p in provenance.get('proposal_ids', [])]
                if proposals and all(p.get('request_id') for p in proposals):
                    return 'translator'
                # A wording the translator offered among a passage's options is the translator's own.
                if provenance.get('kind') == 'option_choice' and provenance.get('by') == 'translator':
                    return 'translator'
            if provenance.get('actor') == 'translator-ai':
                return 'translator'
        if origin == 'accepted_suggestion':
            return 'accepted_suggestion'
        return self.saved_by(db, value) if origin in {'human', 'agent'} else 'unknown'

    def sync(self, db):
        marker = db.execute(
            "SELECT value FROM metadata WHERE key='memory_versions_cursor' AND EXISTS "
            "(SELECT 1 FROM metadata WHERE key='memory_versions_authors_v2')"
        ).fetchone()
        if marker is None:
            # Rebuild earlier authorship projections from the retained drafts and accepted revisions.
            db.execute("DELETE FROM memory_versions")
            db.execute("INSERT OR IGNORE INTO metadata VALUES('memory_versions_authors_v2','1')")
        after = int(marker[0]) if marker else 0
        through = db.execute('SELECT coalesce(max(rowid),0) FROM records').fetchone()[0]
        if after == through:
            return
        rows = db.execute(
            "SELECT rowid,id,kind FROM records WHERE rowid>? AND rowid<=? "
            "AND kind IN ('draft','pair_revision') ORDER BY rowid",
            (after, through),
        )
        latest = {}
        for row in rows:
            value = self.r.load(db, row['id'], kind=row['kind'])
            key = (value['translation_edition_id'], value['segment_id'])
            if key not in latest:
                latest[key] = db.execute(
                    'SELECT * FROM memory_versions WHERE edition_id=? AND segment_id=? '
                    'ORDER BY cursor DESC LIMIT 1',
                    key,
                ).fetchone()
            earlier_id = continues(self.r, db, value)
            earlier = (
                earlier_id
                and db.execute('SELECT * FROM memory_versions WHERE record_id=?', (earlier_id,)).fetchone()
            )
            if earlier:
                # Its passage was only numbered again: the same version, by whoever made it.
                version = {
                    **earlier,
                    'cursor': row['rowid'],
                    'record_id': row['id'],
                    'continues': earlier['record_id'],
                }
                version.update(edition_id=key[0], segment_id=key[1], version_id=value['text_version_id'])
                marks = ','.join('?' * len(version))
                db.execute(
                    f"INSERT INTO memory_versions({','.join(version)}) VALUES({marks})",
                    tuple(version.values()),
                )
                latest[key] = version
                continue
            previous = latest[key]
            text_hash = digest(self.text(value))
            changed = previous is None or previous['text_sha256'] != text_hash
            author = self.provenance_author(db, value) if changed else previous['author']
            kind, origin = row['kind'], value.get('origin', '')
            saved_by = self.saved_by(db, value)
            activity = (
                'AI translation'
                if origin == 'ai'
                else 'Accepted revision'
                if kind == 'pair_revision'
                else 'Saved draft'
            )
            if kind == 'draft' and value.get('provenance_ref'):
                provenance = self.r.document(db, value['provenance_ref'])
                activity = {'undo': 'Undo', 'redo': 'Redo'}.get(provenance.get('action'), activity)
                activity = {
                    'ai_annotation': 'AI annotation',
                    'accepted_suggestion': 'Applied suggestion',
                    'memory_reuse': 'Reused translation',
                }.get(origin, activity)
                activity = self._passage_change(provenance) or activity
            if kind == 'draft' and not changed and previous['activity'] == 'Accepted revision':
                activity = 'Accepted checkpoint'
            ordinal = previous['ordinal'] + 1 if previous else 1
            latest[key] = {
                'ordinal': ordinal,
                'text_sha256': text_hash,
                'author': author,
                'activity': activity,
            }
            db.execute(
                'INSERT INTO memory_versions VALUES(?,?,?,?,?,?,?,?,?,?,?,NULL)',
                (
                    row['rowid'],
                    row['id'],
                    *key,
                    value['text_version_id'],
                    ordinal,
                    text_hash,
                    author,
                    saved_by,
                    activity,
                    changed,
                ),
            )
        db.execute(
            "INSERT INTO metadata VALUES('memory_versions_cursor',?) "
            'ON CONFLICT(key) DO UPDATE SET value=excluded.value',
            (str(through),),
        )

    @staticmethod
    def _passage_change(provenance):
        """What a passage was split or merged from, for the version that split or merge gave it."""
        if provenance.get('mode') != 'retain_wording':
            return None
        numbers = [origin['segment_id'] for origin in provenance['origins']]
        named = f'passage {numbers[0]}' if len(numbers) == 1 else f'passages {numbers[0]}–{numbers[-1]}'
        return {'split': f'Split from {named}', 'merged': f'Merged from {named}'}.get(provenance['relation'])

    def written(self, db, edition_id, segment_id, ordinal):
        """The version that gave a passage the wording it had at one of its versions."""
        trail = json.dumps(self.s.carry_forward.trail(db, edition_id, segment_id))
        return db.execute(
            _VERSIONS
            + 'SELECT * FROM versions WHERE ordinal<=? AND text_changed=1 ORDER BY ordinal DESC LIMIT 1',
            (trail, ordinal),
        ).fetchone()

    def _target(self, db, edition_id, segment_id):
        edition = self.w.edition(db, edition_id)
        self.w.segment(db, edition.text_version_id, segment_id)
        return edition

    def describe(self, db, row, current_id):
        value = self.r.load(db, row['record_id'])
        text = self.text(value)
        if (value['translation_edition_id'], value['segment_id'], value['text_version_id'], digest(text)) != (
            row['edition_id'],
            row['segment_id'],
            row['version_id'],
            row['text_sha256'],
        ):
            fail('INTEGRITY_CHECK_FAILED', 'The history index differs from its retained translation.', 500)
        pair = 'target_text' in value
        return {
            'record_id': row['record_id'],
            'translation_edition_id': row['edition_id'],
            'segment_id': row['segment_id'],
            'cursor': row['ordinal'],
            'version': row['ordinal'],
            'kind': 'accepted' if pair else 'draft',
            'text': text,
            'text_sha256': digest(text),
            'record_sha256': self.r.reference(db, row['record_id']),
            'timestamp': value['created_at'] if pair else value['updated_at'],
            'author': row['author'],
            'saved_by': self.saved_by(db, value),
            'activity': 'Edited in response to a note'
            if row['activity'] == 'AI annotation'
            else row['activity'],
            'text_changed': bool(row['text_changed']),
            'current': row['record_id'] == current_id,
            'accepted_revision': value.get('revision'),
            'draft_sequence': value.get('sequence'),
            'marks': self.s.editor.retained_marks(db, value) if pair else value.get('marks', []),
        }

    def page(self, edition_id, segment_id, before=0, limit=20):
        if before < 0 or not 1 <= limit <= 50:
            fail('SCHEMA_INVALID', 'Choose a nonnegative history cursor and 1–50 versions.')
        with self.r.transaction() as db:
            edition = self._target(db, edition_id, segment_id)
            self.sync(db)
            current = db.execute(
                'SELECT record_id FROM drafts WHERE edition_id=? AND segment_id=?', (edition_id, segment_id)
            ).fetchone()
            if current is None:
                current = db.execute(
                    'SELECT record_id FROM heads WHERE edition_id=? AND segment_id=?',
                    (edition_id, segment_id),
                ).fetchone()
            current_id = current[0] if current else None
            trail = json.dumps(self.s.carry_forward.trail(db, edition_id, segment_id))
            total = db.execute(_VERSIONS + 'SELECT count(*) FROM versions', (trail,)).fetchone()[0]
            rows = db.execute(
                _VERSIONS + 'SELECT * FROM versions WHERE ?=0 OR ordinal<? ORDER BY ordinal DESC LIMIT ?',
                (trail, before, before, limit + 1),
            ).fetchall()
            return {
                'edition_id': edition_id,
                'edition_name': edition.name,
                'segment_id': segment_id,
                'total': total,
                'current_id': current_id,
                'items': [self.describe(db, row, current_id) for row in rows[:limit]],
                'next_before': rows[limit - 1]['ordinal'] if len(rows) > limit else None,
            }

    def comparison(self, edition_id, segment_id, record_id):
        with self.r.transaction() as db:
            self._target(db, edition_id, segment_id)
            self.sync(db)
            trail = json.dumps(self.s.carry_forward.trail(db, edition_id, segment_id))
            row = db.execute(
                _VERSIONS + 'SELECT * FROM held WHERE record_id=?', (trail, record_id)
            ).fetchone()
            if row is None:
                fail('NOT_FOUND', 'This version does not belong to the selected translation pair.', 404)
            previous = db.execute(
                _VERSIONS + 'SELECT * FROM versions WHERE ordinal<? ORDER BY ordinal DESC LIMIT 1',
                (trail, row['ordinal']),
            ).fetchone()
            return {
                'version': self.describe(db, row, None),
                'previous': self.describe(db, previous, None) if previous else None,
            }


def register_routes(app, services):
    versions = TranslationVersions(services)

    @app.get('/api/editions/{edition_id}/segments/{segment_id}/versions')
    def history(edition_id: str, segment_id: int, before: int = 0, limit: int = 20):
        page = versions.page(edition_id, segment_id, before, limit)
        name_versions(services, edition_id, segment_id, page['items'], versions.written)
        return page

    @app.get('/api/editions/{edition_id}/segments/{segment_id}/versions/{record_id}/comparison')
    def compare(edition_id: str, segment_id: int, record_id: str):
        pair = versions.comparison(edition_id, segment_id, record_id)
        name_versions(services, edition_id, segment_id, [v for v in pair.values() if v], versions.written)
        return pair
