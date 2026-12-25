"""Splitting a passage and merging passages where they are read, and undoing either.

One step each: there is no draft of the source to open and finish (source_editing.py), and no reason to give.
The Tibetan stays the same to the character; only where the named passages begin and end changes. Every other
passage goes on as it was under its new number, with its translation, reviews, Ready mark, notes and history
(carry_forward.py, passage_moves.py). The passages named keep their English as a working draft.

Each step is a new version of the source with an edition of each translation. That edition takes the place of
the one before it, which stays behind as history: it is in no list, and nothing more can be written to it.

Undo is a step too. It takes back the last split or merge that still stands, whatever was done to other
passages since, and brings the passages concerned back as they were. What someone wrote in them since is not
lost: it is their working draft."""

from __future__ import annotations

import json
import re
import unicodedata

from .backfill import UNFINISHED
from .contracts import PairRevision, PassageMerge, PassageSplit, Project, SourceEdition, SourcePassageEdit
from .errors import fail
from .integrity import digest, json_bytes
from .passage_moves import Change
from .source_editing import SOURCE_WHITESPACE
from .storage import editor_actor, identity, now

# The account of what a split, a merge or an undo did. Setting on the version of the source it made.
ACCOUNT = 'passage_change'
# Signs that end what stands before them: the marks between syllables and after clauses, closing brackets.
CLOSING = '་༌།༎༏༐༑༒༔༴༻༽)]}〕〉》」』】’”»'
_CLOSED = re.compile(f'(?:[{re.escape(SOURCE_WHITESPACE)}]*[{re.escape(CLOSING)}])+')
VERBS = {'split': 'splitting', 'merge': 'merging', 'undo': 'changing'}


def cut(text, offset):
    """Where a passage divides at a place in its Tibetan: the end of the first part, and the start of the
    second. Signs that close the first part stay with it, and white space between the two belongs to
    neither."""
    if closing := _CLOSED.match(text, offset):
        offset = closing.end()
    end = len(text[:offset].rstrip(SOURCE_WHITESPACE))
    start = len(text) - len(text[offset:].lstrip(SOURCE_WHITESPACE))
    if not (any(map(str.isalnum, text[:end])) and any(map(str.isalnum, text[start:]))):
        fail('PARTITION_INVALID', 'Choose a place with Tibetan on both sides of it.')
    if unicodedata.category(text[start]).startswith('M'):
        fail('PARTITION_INVALID', 'Choose a place between two letters.')
    return end, start


def named(numbers):
    return f'passage {numbers[0]}' if len(numbers) == 1 else f'passages {numbers[0]}–{numbers[-1]}'


class PassageChanges:
    def __init__(self, services):
        self.s, self.w, self.r = services, services.workspace, services.workspace.repo
        self.editing, self.moves = services.source_editing, services.passage_moves

    # Splitting, merging, undoing ------------------------------------------------------------------

    def split(self, edition_id, request: PassageSplit):
        def arrange(_db, draft, segments, _change):
            number = request.segment_id
            if number > len(segments):
                fail('PASSAGE_NOT_FOUND', 'This passage is not in the edition.')
            text = segments[number - 1].source_text
            self._fixed(segments, [number], 'split')
            offsets = sorted(set(cut(text, request.offset)))
            draft.passages = [SourcePassageEdit(segment_id=number, text=text, split_offsets=offsets)]
            draft.reason = f'Split passage {number} in Translate.'
            return [number]

        payload = {'edition_id': edition_id, 'split_passage': [request.segment_id, request.offset]}
        return self._change(edition_id, request.operation_id, payload, 'split', arrange)

    def merge(self, edition_id, request: PassageMerge):
        numbers = sorted(request.segment_ids)

        def arrange(_db, draft, segments, _change):
            if numbers != list(range(numbers[0], numbers[0] + len(numbers))) or numbers[-1] > len(segments):
                fail('PARTITION_INVALID', 'Choose passages of this edition that follow one another.')
            self._fixed(segments, numbers, 'merged')
            draft.join_after = numbers[:-1]
            draft.reason = f'Merged {named(numbers)} in Translate.'
            return numbers

        payload = {'edition_id': edition_id, 'merge_segments': numbers}
        return self._change(edition_id, request.operation_id, payload, 'merge', arrange)

    def undo(self, edition_id, request):
        def arrange(db, draft, segments, change):
            undone = self.standing(db, draft.base_text_version_id)
            if not undone:
                fail(
                    'NOTHING_TO_UNDO',
                    'No passages of this source were split or merged since it was last corrected.',
                )
            numbers, made = undone['after'], self.w.manifest(db, undone['after_version_id'])[0].segments
            earlier = self.w.manifest(db, undone['before_version_id'])[0].segments
            if [(s.source_start, s.source_end) for s in made] != [
                (s.source_start, s.source_end) for s in segments
            ]:
                fail('INTEGRITY_CHECK_FAILED', 'The passages are not where the last change left them.', 500)
            change.undone = undone
            if undone['kind'] == 'split':
                draft.join_after = numbers[:-1]
            else:
                whole = segments[numbers[0] - 1]
                parts = [earlier[number - 1] for number in undone['before']]
                bounds = {place for part in parts for place in (part.source_start, part.source_end)}
                offsets = sorted(place - whole.source_start for place in bounds)[1:-1]
                draft.passages = [
                    SourcePassageEdit(segment_id=numbers[0], text=whole.source_text, split_offsets=offsets)
                ]
            draft.reason = f"Undid the {undone['kind']} of {named(undone['before'])} in Translate."
            return numbers

        payload = {'edition_id': edition_id, 'undo_passage_change': True}
        return self._change(edition_id, request.operation_id, payload, 'undo', arrange)

    @staticmethod
    def _fixed(segments, numbers, done):
        if any(segments[number - 1].source_content for number in numbers):
            fail('PARTITION_INVALID', f'Passages that keep the layout of the original cannot be {done}.')

    def _change(self, edition_id, operation_id, payload, kind, arrange):
        # A repeated request is answered before anything else, also on the edition it has left behind.
        with self.r.transaction(guarded=False) as db:
            prior = self.r.operation(db, operation_id, payload)
            if prior is not None:
                return prior
            edition = self.w.working_edition(db, edition_id)
            project, _ = self.r.entity(db, edition.project_id, Project, 'project')
            source, _ = self.r.entity(db, edition.source_edition_id, SourceEdition, 'source_edition')
            if project.archived or edition.archived or source.archived:
                fail('PROJECT_ARCHIVED', f'Restore the project and edition before {VERBS[kind]} passages.')
            if (source.source_edition_id, source.active_text_version_id) != (
                project.selected_source_edition_id,
                edition.text_version_id,
            ):
                fail('REVISION_CONFLICT', f'Open the current source edition before {VERBS[kind]} passages.')
            if project.golden_preparation_id:
                fail('SOURCE_PREPARATION', f'Finish the Golden Edition before {VERBS[kind]} passages.', 409)
            manifest, manifest_ref = self.w.manifest(db, edition.text_version_id)
            self._close_drafts(db, source)
            draft, change = self.editing.new_draft(source, manifest_ref), Change(kind)
            before = arrange(db, draft, manifest.segments, change)
            if source.is_original:
                self.editing.fork_in(db, draft)
            revision = self.r.put_entity(
                db, draft.source_draft_id, 'source_draft', draft, 0, edition.project_id
            )
            change.final_edits = {
                item['translation_edition_id']: found
                for item in self.r.entities(db, 'translation_edition', edition.project_id)
                if item['text_version_id'] == edition.text_version_id
                and not item['archived']
                and (found := self.moves.final_edits(db, item['translation_edition_id']))
            }
            result = self.editing.finish_in(db, draft, revision, operation_id, change=change)
            notes = self.moves.conversations(db, change, edition.project_id)
            self._succeed(db, change)
            result['job_id'] = self._go_on(db, change, project, draft.working_source_edition_id)
            after = change.layout.changed[0][1]
            account = {
                'schema_version': 1,
                'kind': kind,
                'operation_id': operation_id,
                'before_version_id': edition.text_version_id,
                'after_version_id': change.layout.after_id,
                'before_source_id': source.source_edition_id,
                'before': before,
                'after': after,
                'undoes': change.undone and change.undone['after_version_id'],
                'lineage_ref': change.layout.lineage_ref,
                'editions': change.editions,
                'final_edits': change.final_edits,
                'stopped': change.stopped,
                'notes': notes,
                'actor': editor_actor(),
                'created_at': now(),
            }
            self.r.save_setting(db, change.layout.after_id, ACCOUNT, account, 0)
            result.update(
                kind=kind,
                undid=change.undone and change.undone['kind'],
                translation_edition_id=change.editions[edition_id],
                segment_id=after[0],
                segment_ids=after,
                earlier_segment_ids=before,
            )
            self.r.finish_operation(db, operation_id, payload, result, project_id=edition.project_id)
            self.r.after_commit(db, self.s.pipeline.wake.set)
            return result

    def _close_drafts(self, db, source):
        """An Edit source window left open without a correction holds nothing back. One with corrections does:
        finishing it later would bring back the passages as they were when it was opened."""
        for item in self.r.entities(db, 'source_draft', source.project_id):
            if item['state'] != 'editing' or source.source_edition_id not in {
                item['parent_source_edition_id'],
                item['working_source_edition_id'],
            }:
                continue
            if item['passages'] or item['join_after']:
                fail(
                    'DRAFT_CONFLICT',
                    'Edit source has changes that are not finished. Finish or discard them first.',
                )
            draft, revision = self.editing.get_in(db, item['source_draft_id'])
            self.editing.abandon_in(db, draft, revision)

    def _succeed(self, db, change):
        """Each new edition takes the place of the one it came from."""
        for parent_id, child_id in change.editions.items():
            parent, version = self.r.entity(db, parent_id, kind='translation_edition')
            parent.update(archived=True, continued_by=child_id)
            self.r.put_entity(db, parent_id, 'translation_edition', parent, version, parent['project_id'])

    # Where things are now -------------------------------------------------------------------------

    def standing(self, db, version_id):
        """The account of the split or merge that undoing takes back next: the last one not yet undone."""
        account, _ = self.r.setting(db, version_id, ACCOUNT, None)
        while account and account['kind'] == 'undo':
            # An undo leaves the passages as they were before the change it took back.
            undone, _ = self.r.setting(db, account['undoes'], ACCOUNT, None)
            account, _ = self.r.setting(db, undone['before_version_id'], ACCOUNT, None)
        return account

    def undoable(self, db, source_id):
        """What an undo would take back in a source, for whoever offers it."""
        source, _ = self.r.entity(db, source_id, SourceEdition, 'source_edition')
        account = self.standing(db, source.active_text_version_id)
        return account and {'kind': account['kind'], 'before': account['before'], 'after': account['after']}

    def successor(self, db, edition_id, segment_id=None, offset=None):
        """The edition a translation goes on in, the splits, merges and undos on the way there, and where one
        of its passages is now. `same` says the passage was only numbered again. With a place in its Tibetan,
        that place."""
        edition, same, changes = self.w.edition(db, edition_id), True, []
        while edition.continued_by:
            child = self.w.edition(db, edition.continued_by)
            account, _ = self.r.setting(db, child.text_version_id, ACCOUNT)
            changes.append({key: account[key] for key in ('kind', 'before', 'after')})
            if segment_id is not None:
                lineage, _ = self.r.setting(db, child.text_version_id, 'source_lineage')
                entry = next(
                    entry
                    for entry in self.r.document(db, lineage['lineage_ref'])['entries']
                    if segment_id in entry['parent_segment_ids']
                )
                if entry['relation'] == 'unchanged':
                    segment_id = entry['child_segment_ids'][0]
                else:
                    before = self.w.segment(db, edition.text_version_id, segment_id)
                    place = before.source_start + (offset or 0)
                    parts = [self.w.segment(db, child.text_version_id, n) for n in entry['child_segment_ids']]
                    now_in = next((part for part in parts if place < part.source_end), parts[-1])
                    segment_id, same = now_in.segment_id, False
                    offset = None if offset is None else max(0, place - now_in.source_start)
            edition = child
        return {
            'translation_edition_id': edition.translation_edition_id,
            'source_edition_id': edition.source_edition_id,
            'text_version_id': edition.text_version_id,
            'segment_id': segment_id,
            'offset': offset,
            'same': same,
            'changes': changes,
        }

    def place_now(self, edition_id, segment_id=None, offset=None):
        with self.r.connection() as db:
            return self.successor(db, edition_id, segment_id, offset)

    def write_guard(self, keys):
        """What a request to change an edition checks in each of its transactions: nothing more is written to
        one that another has taken the place of. None for a request about anything else."""
        group, key = keys[0]
        if group not in {'editions', 'proposals'}:
            return None

        def check(db):
            edition_id = key
            if group == 'proposals':
                row = db.execute(
                    'SELECT edition_id FROM proposal_state WHERE proposal_id=?', (key,)
                ).fetchone()
                edition_id = row and row[0]
            if db.execute(
                """SELECT 1 FROM entities WHERE id=? AND kind='translation_edition'
                AND json_extract(data,'$.continued_by') IS NOT NULL""",
                (edition_id,),
            ).fetchone():
                self.w.working_edition(db, edition_id)

        return self.r, check

    # What arrives late ----------------------------------------------------------------------------

    def _since(self, db, project_id, version_id):
        """The splits and merges made since a version of the source, in their order."""
        while row := db.execute(
            """SELECT json_extract(child.data,'$.text_version_id') FROM entities e
            JOIN entities child ON child.id=json_extract(e.data,'$.continued_by')
            WHERE e.project_id=? AND e.kind='translation_edition'
            AND json_extract(e.data,'$.text_version_id')=? LIMIT 1""",
            (project_id, version_id),
        ).fetchone():
            version_id = row[0]
            account, _ = self.r.setting(db, version_id, ACCOUNT)
            change = Change(account['kind'], editions=account['editions'])
            self.moves.begin(db, change, account['lineage_ref'])
            yield change

    def catch_up(self, db, project_id, version_id):
        """Bring notes that were just made on passages as they were before a split or a merge to where those
        are."""
        for change in self._since(db, project_id, version_id):
            self.moves.notes(db, change, project_id)

    def arrived(self, db, proposals):
        """What research suggests for a passage as it was when it was asked, on the passage where it is now.
        One that was split or merged since has other wording: its suggestions stay with the answer."""
        for proposal in proposals:
            moved = proposal
            for change in self._since(db, proposal.project_id, proposal.text_version_id):
                child_id = change.editions.get(moved.translation_edition_id)
                moved = child_id and self.moves.suggestion(
                    db, change.layout, moved, self.w.edition(db, child_id)
                )
                if not moved:
                    break
            if moved and moved is not proposal:
                self.s.editor.add_proposal_in(db, moved)

    def note_saved(self, db, old, saved):
        """A note from a window that is still where the passages were goes to where they are."""
        if saved.get('text_version_id'):
            self.catch_up(db, saved['project_id'], saved['text_version_id'])
            row = db.execute(
                'SELECT data,version FROM entities WHERE id=?', (saved['annotation_id'],)
            ).fetchone()
            saved = {**json.loads(row['data']), 'entity_version': row['version']}
        self.s.note_tasks.changed(db, old, saved)

    # Work under way -------------------------------------------------------------------------------

    def _go_on(self, db, change, project, source_id):
        """What was being done for the earlier editions is done for the new ones. Work on a passage that was
        split or merged stops, and an undo takes it up again. Work on the translation as a whole starts again
        by itself when its text is ready for it."""
        translating = None
        for row in db.execute(
            f"""SELECT * FROM jobs WHERE project_id=? AND state IN ({','.join('?' * len(UNFINISHED))})
            ORDER BY created_at,rowid""",
            (project.project_id, *UNFINISHED),
        ).fetchall():
            payload = json.loads(row['payload'])
            if row['kind'] == 'backfill':
                self._go_on_looking(db, change, row, payload)
                continue
            editions = [change.editions[e] for e in payload.get('edition_ids', []) if e in change.editions]
            # Research runs on as it was asked: its answer comes to the passage where it is (arrived).
            if not editions or row['kind'] in {'research', 'review_inventory'}:
                continue
            if row['kind'] == 'annotation':
                self._go_on_with_note(db, row, payload['thread_id'], editions[0])
                continue
            job_id, payload = self._same_work(db, change, row, payload, editions, source_id)
            self.s.pipeline.control(row['id'], 'cancel', db=db, superseded_by=job_id)
            if not job_id:
                change.stopped[row['id']] = row['state']
                continue
            self._follow(db, row, payload, job_id, row['state'])
            translating = job_id if row['kind'] == 'pipeline' else translating
        for stopped_id, state in (change.undone or {}).get('stopped', {}).items():
            row = db.execute('SELECT * FROM jobs WHERE id=?', (stopped_id,)).fetchone()
            job_id, payload = self._same_work(db, change, row, json.loads(row['payload']), [], source_id)
            if job_id:
                self._follow(db, row, payload, job_id, state)
        return translating or self._translate_the_rest(db, change, project, source_id)

    def _same_work(self, db, change, row, payload, editions, source_id):
        """A job as it is done for the new editions: its id, and what it says. No id where it was about the
        wording of a passage that is not there as it was."""
        job_id, pair_id = None, None
        payload = {key: value for key, value in payload.items() if key != 'batch_owner_job_id'}
        if row['kind'] in {'pipeline', 'alignment'} and editions:
            job_id = identity('job_')
        elif row['kind'] == 'review' and (pair_id := change.pairs.get(payload['pair_revision_id'])):
            plain = row['id'] == 'review_job_' + digest(payload['pair_revision_id'])[:32]
            job_id = 'review_job_' + digest(pair_id)[:32] if plain else identity('review_job_')
            payload['pair_revision_id'] = pair_id
        elif row['kind'] == 'passage_fix':
            pair_id = change.pairs.get(payload.pop('latest_pair_id', payload['initial_pair_id']))
            review_id = change.reviews.get(payload['review_event_id'])
            if pair_id and review_id:
                job_id = identity('fix_job_')
                payload.update(initial_pair_id=pair_id, review_event_id=review_id)
        if job_id and pair_id:
            pair = self.r.load(db, pair_id, PairRevision, 'pair_revision')
            editions = [pair.translation_edition_id]
            if 'segment_id' in payload:
                payload['segment_id'] = pair.segment_id
        return job_id, {
            **payload,
            'source_edition_id': source_id,
            'text_version_id': change.layout.after_id,
            'edition_ids': editions,
        }

    def _follow(self, db, row, payload, job_id, state):
        state = 'queued' if state == 'running' else state
        db.execute(
            'INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)',
            (
                job_id,
                row['project_id'],
                identity('run_'),
                row['kind'],
                json_bytes(payload).decode(),
                state,
                None,
                None if state == 'queued' else row['error'],
                row['created_at'],
                now(),
            ),
        )
        self.w.audit(db, job_id, 'pipeline.continued', {'continues_job_id': row['id'], 'state': state})

    def _go_on_looking(self, db, change, row, payload):
        """A check of every passage starts over: what it has already found it finds again, and leaves
        alone."""
        text = json.dumps(payload)
        if not any(edition_id in text for edition_id in change.editions):
            if payload.get('edition_id') or payload.get('editions'):
                return
        for edition_id, now_id in change.editions.items():
            text = text.replace(edition_id, now_id)
        payload = {**json.loads(text), 'after': None, 'checked': 0, 'started': 0}
        for entry in payload.get('editions', []):
            for item in entry['changes']:
                item['after'] = 0
        payload.get('editions', []).sort(key=lambda entry: entry['edition_id'])
        db.execute(
            'UPDATE jobs SET payload=?,updated_at=? WHERE id=?',
            (json_bytes(payload).decode(), now(), row['id']),
        )

    def _go_on_with_note(self, db, row, root_id, edition_id):
        root, _ = self.r.entity(db, root_id, kind='annotation')
        work = self.s.note_tasks.enqueue(db, root, edition_id)
        if row['state'] in {'paused', 'failed'}:
            db.execute(
                'UPDATE jobs SET state=?,error=? WHERE id=?', (row['state'], row['error'], work['job_id'])
            )

    def _translate_the_rest(self, db, change, project, source_id):
        """A part of a split passage that got none of its English is translated, where the project translates
        by itself."""
        if not self.s.projects.pipeline_settings(db, project)['auto_translate']:
            return None
        without = [
            edition_id
            for edition_id in change.editions.values()
            if any(entry.get('wording') for entry in self._made(db, change, edition_id))
            and not all(self._has_wording(db, edition_id, n) for _, now in change.layout.changed for n in now)
        ]
        if not without:
            return None
        return self.s.projects.enqueue_processing_in(db, project.project_id, source_id, without)

    def _made(self, db, change, edition_id):
        entries = self.s.carry_forward.entries(db, edition_id)
        return [entries[number] for _, now in change.layout.changed for number in now if number in entries]

    def _has_wording(self, db, edition_id, number):
        return bool(self.w.head(db, edition_id, number) or self.w.draft(db, edition_id, number))
