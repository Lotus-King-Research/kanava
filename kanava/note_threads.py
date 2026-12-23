"""One annotation store: project notes and pair notes are views of the same threads."""

from __future__ import annotations

import json

from . import voice_notes
from .annotations import ANCHOR_FIELDS
from .contracts import AnnotationInput, AnnotationSave, Project
from .errors import fail
from .integrity import strict_text
from .storage import AUDIT_ACTOR
from .voice_notes import VOICE_TYPES

# The translator reads a thread's words; nothing transcribes a recording for it yet.
VOICE_FOR_PEOPLE = 'A voice note is for people to listen to. The translator only reads written notes.'
# Golden Edition commentary is evidence for the source's readings, which models read: it stays written.
VOICE_NOT_SOURCE = 'Source commentary in the Golden Edition is written. Leave voice notes on passages.'


def note_input(note):
    return {key: note[key] for key in AnnotationInput.model_fields if key in note}


def thread_state(note):
    return 'completed' if note['state'] == 'resolved' else note['state']


class NoteThreads:
    def __init__(self, services):
        self.s, self.w, self.r = services, services.workspace, services.workspace.repo

    def upload_voice(self, project_id, data):
        """Keep a recording for a voice note about to be posted; the same bytes are kept once."""
        media = voice_notes.checked(data)
        with self.r.transaction() as db:
            self.r.entity(db, project_id, Project, 'project')
            ref = self.r.artifact(db, data, media)
        return {'voice_ref': ref, 'media_type': media, 'bytes': len(data)}

    def recording(self, project_id, note_id):
        """A voice note's recording, for listening: its bytes and container."""
        with self.r.connection() as db:
            note, _ = self.r.entity(db, note_id, kind='annotation')
            if note['project_id'] != project_id:
                fail('TARGET_MISMATCH', 'This note belongs to another project.')
            if not note.get('voice'):
                fail('VOICE_MISSING', 'This note has no recording.')
            return self.r.content(db, note['voice']['ref']), note['voice']['media_type']

    def voice(self, db, clip):
        """The recording a voice note names: uploaded to this library as audio (voice_notes.py)."""
        row = db.execute('SELECT media_type FROM artifacts WHERE hash=?', (clip.ref,)).fetchone()
        if row is None or row['media_type'] not in VOICE_TYPES:
            fail('VOICE_MISSING', 'The recording was not uploaded. Record it again.')
        return {**clip.model_dump(), 'media_type': row['media_type']}

    def edition(self, db, project_id, edition_id):
        edition = self.w.edition(db, edition_id)
        if edition.project_id != project_id:
            fail('TARGET_MISMATCH', 'This note belongs to a different project.')
        return edition

    def root(self, db, note_id):
        note, version = self.r.entity(db, note_id, kind='annotation')
        seen = set()
        while note.get('parent_annotation_id'):
            if note_id in seen:
                fail('ANNOTATION_CYCLE', 'The replies to this note form a cycle.')
            seen.add(note_id)
            note_id = note['parent_annotation_id']
            note, version = self.r.entity(db, note_id, kind='annotation')
        return note, version

    def messages(self, db, root_id, *, after=None, limit=None):
        sql = """WITH RECURSIVE thread(id,depth) AS (
            SELECT ?,0 UNION ALL SELECT e.id,t.depth+1 FROM entities e JOIN thread t
            ON json_extract(e.data,'$.parent_annotation_id')=t.id WHERE e.kind='annotation')
            SELECT e.rowid,e.id,e.version,e.data,t.depth FROM thread t JOIN entities e ON e.id=t.id"""
        args = [root_id]
        if after is not None:
            sql += ' WHERE t.depth>0 AND e.rowid>?'
            args.append(after)
        sql += ' ORDER BY e.rowid'
        if limit is not None:
            sql += ' LIMIT ?'
            args.append(limit)
        return db.execute(sql, args).fetchall()

    def count(self, db, root_id):
        return db.execute(
            """WITH RECURSIVE thread(id) AS (
            SELECT ? UNION ALL SELECT e.id FROM entities e JOIN thread t
            ON json_extract(e.data,'$.parent_annotation_id')=t.id WHERE e.kind='annotation')
            SELECT count(*)-1 FROM thread""",
            (root_id,),
        ).fetchone()[0]

    def describe(self, db, note, version):
        value = self.s.editorial.describe_note(db, note, version)
        activity = db.execute(
            """WITH RECURSIVE thread(id) AS (
            SELECT ? UNION ALL SELECT e.id FROM entities e JOIN thread t
            ON json_extract(e.data,'$.parent_annotation_id')=t.id WHERE e.kind='annotation')
            SELECT count(*)-1 replies,sum(e.version) revision,max(e.updated_at) updated
            FROM thread t JOIN entities e ON e.id=t.id""",
            (note['annotation_id'],),
        ).fetchone()
        count = activity['replies']
        work, _ = self.r.setting(db, note['annotation_id'], 'annotation_work', {})
        job = db.execute(
            'SELECT id,state,error,updated_at FROM jobs WHERE id=?', (work.get('job_id'),)
        ).fetchone()
        task = dict(job) if job else None
        if task:
            task['error'] = json.loads(task['error']) if task['error'] else None
        return {
            **value,
            'state': thread_state(note),
            'assigned_to': note.get('assigned_to', 'reviewer'),
            'reply_count': count,
            'task': task,
            'activity': f"{count}:{activity['revision']}:{activity['updated']}",
            'edition_name': self.w.edition(db, note['translation_edition_id']).name
            if note.get('translation_edition_id')
            else None,
        }

    def list(
        self,
        project_id,
        edition_id,
        *,
        scope='all',
        segment_id=None,
        state='all',
        query='',
        before=0,
        limit=20,
        source_start=None,
        source_end=None,
        note_type='all',
    ):
        if (
            scope not in {'all', 'project', 'pair'}
            or state not in {'all', 'open', 'completed', 'closed'}
            or before < 0
            or not 1 <= limit <= 50
            or note_type not in {'all', 'editorial', 'research', 'pedurma'}
        ):
            fail('SCHEMA_INVALID', 'Choose a valid note filter and page.')
        query = strict_text(query)
        if len(query) > 1000 or '\x00' in query:
            fail('SCHEMA_INVALID', 'Search with at most 1,000 characters.')
        with self.r.connection() as db:
            db.execute('BEGIN')
            edition = self.edition(db, project_id, edition_id)
            clauses = [
                "e.project_id=?",
                "e.kind='annotation'",
                "json_extract(e.data,'$.parent_annotation_id') IS NULL",
            ]
            args = [project_id]
            if scope == 'pair':
                if segment_id is None:
                    fail('SCHEMA_INVALID', 'Choose a passage for pair notes.')
                self.w.segment(db, edition.text_version_id, segment_id)
                clauses.extend(
                    [
                        (
                            "(json_extract(e.data,'$.segment_id')=? OR EXISTS(SELECT 1 FROM json_each(e.data,"
                            "'$.additional_segments') WHERE value=?))"
                        ),
                        "json_extract(e.data,'$.text_version_id')=?",
                        (
                            "(json_extract(e.data,'$.translation_edition_id') IS NULL OR json_extract(e.data,"
                            "'$.translation_edition_id')=?)"
                        ),
                    ]
                )
                args.extend([segment_id, segment_id, edition.text_version_id, edition_id])
            elif scope == 'project':
                clauses.append("json_extract(e.data,'$.segment_id') IS NULL")
            if source_start is not None or source_end is not None:
                if (
                    scope != 'pair'
                    or source_start is None
                    or source_end is None
                    or not 0 <= source_start <= source_end
                ):
                    fail('SCHEMA_INVALID', 'A source note filter needs the exact passage and range.')
                clauses.extend(
                    [
                        "json_extract(e.data,'$.anchor_side')='source'",
                        "json_extract(e.data,'$.start')=?",
                        "json_extract(e.data,'$.end')=?",
                    ]
                )
                args.extend([source_start, source_end])
            if note_type != 'all':
                clauses.append("json_extract(e.data,'$.type')=?")
                args.append(note_type)
            if state != 'all':
                clauses.append(
                    "json_extract(e.data,'$.state') IN ('completed','resolved')"
                    if state == 'completed'
                    else "json_extract(e.data,'$.state')=?"
                )
                if state != 'completed':
                    args.append(state)
            db.create_function('unicode_fold', 1, lambda v: (v or '').casefold(), deterministic=True)
            if query:
                clauses.append(
                    "e.id IN (WITH RECURSIVE matches(id,parent) AS (\n"
                    "                    SELECT id,json_extract(data,'$.parent_annotation_id') FROM entities "
                    "WHERE kind='annotation' AND project_id=?\n"
                    "                    AND instr(unicode_fold(json_extract(data,'$.body')),?)>0 UNION\n"
                    "                    SELECT p.id,json_extract(p.data,'$.parent_annotation_id') FROM "
                    "entities p JOIN matches m ON p.id=m.parent)\n"
                    "                    SELECT id FROM matches)"
                )
                args.extend([project_id, query.casefold()])
            where = ' AND '.join(clauses)
            total = db.execute('SELECT count(*) FROM entities e WHERE ' + where, args).fetchone()[0]
            rows = db.execute(
                'SELECT e.rowid,e.id FROM entities e WHERE '
                + where
                + ' AND (?=0 OR e.rowid<?) ORDER BY e.rowid DESC LIMIT ?',
                [*args, before, before, limit + 1],
            ).fetchall()
            entries = [
                self.describe(db, *self.r.entity(db, row['id'], kind='annotation')) for row in rows[:limit]
            ]
            return {
                'entries': entries,
                'total': total,
                'next_before': rows[limit - 1]['rowid'] if len(rows) > limit else None,
            }

    def comments(self, project_id, note_id, after=0, limit=30):
        if after < 0 or not 1 <= limit <= 100:
            fail('SCHEMA_INVALID', 'Choose a valid page of replies.')
        with self.r.connection() as db:
            db.execute('BEGIN')
            root, version = self.root(db, note_id)
            if root['project_id'] != project_id:
                fail('TARGET_MISMATCH', 'This note belongs to another project.')
            rows = self.messages(db, root['annotation_id'], after=after, limit=limit + 1)
            entries = [
                {
                    **json.loads(row['data']),
                    'entity_version': row['version'],
                    'depth': row['depth'],
                    'cursor': row['rowid'],
                }
                for row in rows[:limit]
            ]
            return {
                'thread': self.describe(db, root, version),
                'entries': entries,
                'next_after': rows[limit - 1]['rowid'] if len(rows) > limit else None,
            }

    def post(self, project_id, request):
        payload = {'action': 'thread_post', 'project_id': project_id, **request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            edition = self.edition(db, project_id, request.edition_id)
            value = {'type': 'editorial', 'body': request.body, 'assigned_to': request.assigned_to}
            voice = self.voice(db, request.voice) if request.voice else None
            if voice and not request.parent_id and request.assigned_to == 'translator':
                fail('VOICE_UNAVAILABLE', VOICE_FOR_PEOPLE)
            if voice and request.source_anchor:
                fail('VOICE_UNAVAILABLE', VOICE_NOT_SOURCE)
            if request.parent_id:
                parent, _ = self.r.entity(db, request.parent_id, kind='annotation')
                if parent['project_id'] != project_id:
                    fail('TARGET_MISMATCH', 'A reply must belong to this project.')
                if voice:
                    root, _ = self.root(db, request.parent_id)
                    if root.get('assigned_to') == 'translator':
                        fail('VOICE_UNAVAILABLE', VOICE_FOR_PEOPLE)
                    if 'golden-edition' in root.get('tags', []):
                        fail('VOICE_UNAVAILABLE', VOICE_NOT_SOURCE)
                value.update({key: parent.get(key) for key in ANCHOR_FIELDS})
                value.update(
                    type=parent['type'], parent_annotation_id=request.parent_id, assigned_to='reviewer'
                )
            elif request.segment_id is not None:
                self.w.segment(db, edition.text_version_id, request.segment_id)
                value.update(
                    text_version_id=edition.text_version_id,
                    segment_id=request.segment_id,
                    translation_edition_id=edition.translation_edition_id,
                )
            if request.source_anchor:
                if request.segment_id is None or request.parent_id or request.assigned_to == 'translator':
                    fail(
                        'TARGET_MISMATCH',
                        'Source commentary belongs to an exact source passage and uses editorial roles.',
                    )
                anchor = request.source_anchor
                value.update(
                    start=anchor.start, end=anchor.end, anchor_text=anchor.text, tags=['golden-edition']
                )
            if request.anchor:
                # A note made from a selection is anchored from the start, under the same exact-range rules as
                # a reattachment.
                if request.segment_id is None or request.parent_id or request.source_anchor:
                    fail('TARGET_MISMATCH', 'Words selected for a note belong to one passage, on a new note.')
                anchor = request.anchor
                value.update(
                    anchor_side=anchor.side,
                    start=anchor.start,
                    end=anchor.end,
                    anchor_text=anchor.text,
                    revision=anchor.revision,
                    draft_sequence=anchor.draft_sequence if anchor.side == 'target' else None,
                )
            if request.point_id:
                # A note about one of the passage's points joins that point's conversation
                # (passage_points.py).
                if request.segment_id is None or request.parent_id or request.source_anchor:
                    fail('TARGET_MISMATCH', 'A note about a point belongs to its passage, on a new note.')
                value['tags'] = [*value.get('tags', []), f'point:{request.point_id}']
            if not request.parent_id:
                self.r.save_setting(db, request.note_id, 'annotation_edition', request.edition_id, 0)
            result = self.s.annotations.save_in(
                db,
                project_id,
                request.note_id,
                AnnotationSave(
                    operation_id='post_' + request.note_id,
                    expected_revision=0,
                    annotation=AnnotationInput.model_validate(value),
                ),
                actor=AUDIT_ACTOR.get(),
                extra={'voice': voice} if voice else None,
            )
            if request.point_id:
                # Asking the translator is the point's answer until it replies; a reply to no one decides
                # nothing.
                self.s.editor.answer_point(
                    db,
                    edition,
                    request.segment_id,
                    request.point_id,
                    note_id=request.note_id,
                    ask=request.assigned_to == 'translator',
                )
            self.r.finish_operation(db, request.operation_id, payload, result)
        self.s.pipeline.wake.set()
        return result

    def update(self, project_id, note_id, request):
        payload = {
            'action': 'thread_update',
            'project_id': project_id,
            'note_id': note_id,
            **request.model_dump(),
        }
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            self.edition(db, project_id, request.edition_id)
            note, version = self.r.entity(db, note_id, kind='annotation')
            if note['project_id'] != project_id:
                fail('TARGET_MISMATCH', 'This note belongs to another project.')
            if request.assigned_to == 'translator' and 'golden-edition' in note.get('tags', []):
                fail('TARGET_MISMATCH', 'Source commentary uses editorial roles.')
            if (
                request.assigned_to == 'translator'
                and note.get('assigned_to') != 'translator'
                and any(json.loads(row['data']).get('voice') for row in self.messages(db, note_id))
            ):
                fail('VOICE_UNAVAILABLE', VOICE_FOR_PEOPLE)
            if note.get('parent_annotation_id') and (
                request.state is not None or request.assigned_to is not None
            ):
                fail('SCHEMA_INVALID', 'Set the assignment and status on the original note.')
            if version != request.expected_revision:
                fail(
                    'REVISION_CONFLICT',
                    'This note changed in another window. Refresh it before deciding.',
                    409,
                )
            value = note_input(note)
            for name in ('body', 'assigned_to', 'state'):
                if getattr(request, name) is not None:
                    value[name] = getattr(request, name)
            if request.body is not None and request.body != note['body']:
                value['body_marks'] = []  # This composer explicitly edits plain text.
            if request.state == 'closed' and not request.reason.strip():
                fail('SCHEMA_INVALID', 'Explain why you are closing this note without resolving it.')
            if request.state is not None:
                value['closure_reason'] = request.reason if request.state == 'closed' else ''
            if value == note_input(note):
                result = {**note, 'entity_version': version}
                self.r.finish_operation(db, request.operation_id, payload, result)
                return result
            if request.assigned_to == 'translator':
                eid = note.get('translation_edition_id') or request.edition_id
                _, setting_version = self.r.setting(db, note_id, 'annotation_edition', None)
                self.r.save_setting(db, note_id, 'annotation_edition', eid, setting_version)
            result = self.s.annotations.save_in(
                db,
                project_id,
                note_id,
                AnnotationSave(
                    operation_id='update_' + request.operation_id,
                    expected_revision=request.expected_revision,
                    annotation=AnnotationInput.model_validate(value),
                ),
                actor=AUDIT_ACTOR.get(),
            )
            point = next((tag[6:] for tag in note.get('tags', []) if tag.startswith('point:')), None)
            if (
                point
                and request.assigned_to == 'translator'
                and note.get('segment_id')
                and note.get('translation_edition_id')
            ):
                # A note about a point, sent to the translator: the point is asked about, while it is current.
                self.s.editor.answer_point(
                    db,
                    self.w.edition(db, note['translation_edition_id']),
                    note['segment_id'],
                    point,
                    note_id=note_id,
                    ask=True,
                    strict=False,
                )
            self.r.finish_operation(db, request.operation_id, payload, result)
        self.s.pipeline.wake.set()
        return result

    def settle_point_in(self, db, project_id, point_id, state, note_ids=None):
        (
            """The notes about a point, in the caller's transaction: keeping the point's wording resolves """
            "the open ones, and\n"
            "reopening the point opens again those it resolved (note_ids). Returns the notes it changed."
        )
        if note_ids is None:
            note_ids = [
                row[0]
                for row in db.execute(
                    "SELECT id FROM entities WHERE kind='annotation' AND project_id=? AND json_extract(data,"
                    "'$.parent_annotation_id') IS NULL "
                    "AND EXISTS (SELECT 1 FROM json_each(entities.data,'$.tags') WHERE value=?) ORDER BY "
                    "rowid",
                    (project_id, f'point:{point_id}'),
                )
            ]
        changed = []
        for note_id in note_ids:
            note, version = self.r.entity(db, note_id, kind='annotation')
            if thread_state(note) != ('open' if state == 'completed' else 'completed'):
                continue
            value = {**note_input(note), 'state': state, 'closure_reason': ''}
            self.s.annotations.save_in(
                db,
                project_id,
                note_id,
                AnnotationSave(
                    operation_id=f'point_{state}_{note_id}_{version}',
                    expected_revision=version,
                    annotation=AnnotationInput.model_validate(value),
                ),
                actor=AUDIT_ACTOR.get(),
            )
            changed.append(note_id)
        return changed

    def counts(self, edition_id):
        with self.r.connection() as db:
            db.execute('BEGIN')
            edition = self.w.edition(db, edition_id)
            rows = db.execute(
                (
                    "WITH notes AS (SELECT data FROM entities WHERE kind='annotation'\n"
                    "                AND project_id=? AND json_extract(data,'$.text_version_id')=?\n"
                    "                AND (json_extract(data,'$.translation_edition_id') IS NULL OR "
                    "json_extract(data,'$.translation_edition_id')=?)\n"
                    "                AND json_extract(data,'$.parent_annotation_id') IS NULL AND "
                    "json_extract(data,'$.segment_id') IS NOT NULL\n"
                    "                ), sites AS (SELECT json_extract(data,'$.segment_id') segment_id,data "
                    "FROM notes\n"
                    "                UNION ALL SELECT j.value segment_id,n.data FROM notes n,"
                    "json_each(n.data,'$.additional_segments') j)\n"
                    "                SELECT segment_id,count(*) total,sum(json_extract(data,'$.state')"
                    "='open') open FROM sites\n"
                    "                GROUP BY segment_id"
                ),
                (edition.project_id, edition.text_version_id, edition_id),
            ).fetchall()
            return {'counts': [dict(row) for row in rows]}

    def retry(self, project_id, note_id, request):
        payload = {
            'action': 'thread_retry',
            'project_id': project_id,
            'note_id': note_id,
            **request.model_dump(),
        }
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            self.edition(db, project_id, request.edition_id)
            note, version = self.root(db, note_id)
            if note['project_id'] != project_id or version != request.expected_revision:
                fail('REVISION_CONFLICT', 'The note changed. Refresh it before retrying.', 409)
            if thread_state(note) != 'open' or note.get('assigned_to') != 'translator':
                fail(
                    'REVISION_CONFLICT', 'Reopen this note and assign it to Translator before retrying.', 409
                )
            result = self.s.note_tasks.enqueue(db, note, request.edition_id, explicit=True)
            self.r.finish_operation(db, request.operation_id, payload, result)
        self.s.pipeline.wake.set()
        return result
