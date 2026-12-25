"""What goes with a passage when others are split or merged.

A split, a merge or undoing one (passage_changes.py) numbers the passages after its place again, in a new
version of the source and a new edition of each translation: records name the passage they are about and never
change. carry_forward.py brings the English. This brings the rest of what a passage has, so one nobody touched
is what it was: its word groups and phonetics, its reviews, its suggestions and its points with what was
decided about them, its Ready mark, and the place where each person was reading. All of it stays the work of
whoever did it, at the time they did it (Repository.continue_event).

Notes and research are one conversation each, so they move along rather than being copied.

A passage that was itself split or merged keeps what is about its Tibetan: its words, its phonetics and its
notes, each at its place. Its reviews, points, suggestions and Ready mark were about wording that is a draft
now, so they stay with the earlier edition, and an undo brings them back from there.

Splitting or merging changes no Tibetan, so a place in the source is the same place in every one of these
versions."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from .contracts import Proposal, ReviewEvent, Segment
from .errors import KanavaError
from .final_edit import BASIS, annotation_state, guard_final_edit_proposal
from .integrity import digest, json_bytes
from .passage_fix import CARRIED
from .phonetic_editing import PhoneticEditing
from .phonetics import input_fingerprint
from .signoff import kept_evidence, retain_evidence
from .storage import identity

# Where in its passage a note is.
PLACE = (
    'segment_id',
    'additional_segments',
    'start',
    'end',
    'anchor_text',
    'draft_sequence',
    'revision',
)


@dataclass
class Layout:
    """How the passages of one version of the source stand in another with the same Tibetan."""

    before_id: str
    after_id: str
    before: list[Segment]
    after: list[Segment]
    # The passages that are only numbered again: earlier number, number now.
    same: dict[int, int]
    # The others, as the passages they were and the passages they are.
    changed: list[tuple[list[int], list[int]]]
    lineage_ref: str
    manifest_ref: str
    tokens: dict = field(default_factory=dict)

    def at(self, number, offset):
        """The passage that holds a place in an earlier passage, and where in it."""
        place = self.before[number - 1].source_start + offset
        now = next((s for s in self.after if place < s.source_end), self.after[-1])
        return now.segment_id, max(0, min(place, now.source_end) - now.source_start)

    def parts(self, number):
        """The passages an earlier one is now, or is now part of."""
        if number in self.same:
            return [self.same[number]]
        return next(now for earlier, now in self.changed if number in earlier)


@dataclass
class Change:
    """A split, a merge, or one of them being taken back, while its passages move."""

    kind: str
    undone: dict | None = None  # The account of the change being taken back (passage_changes.py).
    layout: Layout | None = None
    earlier: Layout | None = None  # The passages an undo brings back, from the version that has them.
    # What each of these is now: a translation's edition, an accepted revision, a review, a suggestion.
    editions: dict[str, str] = field(default_factory=dict)
    pairs: dict[str, str] = field(default_factory=dict)
    reviews: dict[str, str] = field(default_factory=dict)
    suggestions: dict[str, str] = field(default_factory=dict)
    # By earlier edition: the final edit's suggestions that could still be taken up, and under what policy.
    final_edits: dict[str, dict] = field(default_factory=dict)
    # The jobs about passages that were split or merged, each with the state it was in.
    stopped: dict[str, str] = field(default_factory=dict)


@dataclass
class Wording:
    """Where the working English of the passages that were split or merged is now, in one edition."""

    earlier: dict[int, dict]  # The draft or accepted revision each earlier passage showed.
    drafts: dict[int, dict]  # The one each passage shows now.
    pieces: list[dict]  # carry_forward.py's account: a range of the earlier wording, and its place now.

    def at(self, number, offset):
        pieces = [piece for piece in self.pieces if piece['parent_segment_id'] == number]
        piece = next((p for p in pieces if offset < p['end']), pieces[-1] if pieces else None)
        if piece is None:
            return None
        inside = min(max(offset, piece['start']), piece['end']) - piece['start']
        return piece['segment_id'], piece['offset'] + inside, piece


def _words(value):
    return value['text'] if 'text' in value else value['target_text']


def _divided_like(text, first, second):
    """`text` at the space where its two sides read most like `first` and `second`."""
    ideal = len(text) * len(first) / (len(first) + len(second) or 1)
    places = sorted((m.start() for m in re.finditer(r'\s+', text)), key=lambda at: abs(at - ideal))[:16]

    def likeness(at):
        return (
            SequenceMatcher(None, text[:at], first, autojunk=False).ratio()
            + SequenceMatcher(None, text[at:].strip(), second, autojunk=False).ratio()
        )

    at = max(places, key=likeness, default=len(text))
    return text[:at].strip(), text[at:].strip()


class PassageMoves:
    def __init__(self, services):
        self.s, self.w, self.r = services, services.workspace, services.workspace.repo

    def begin(self, db, change, lineage_ref):
        """Set out where the passages stand, from the lineage the change left."""
        lineage = self.r.document(db, lineage_ref)
        before_id, after_id = lineage['parent_text_version_id'], lineage['child_text_version_id']
        after, manifest_ref = self.w.manifest(db, after_id)
        entries = [
            (e['parent_segment_ids'], e['child_segment_ids'], e['relation']) for e in lineage['entries']
        ]
        change.layout = layout = Layout(
            before_id,
            after_id,
            self.w.manifest(db, before_id)[0].segments,
            after.segments,
            {before[0]: now[0] for before, now, relation in entries if relation == 'unchanged'},
            [(before, now) for before, now, relation in entries if relation != 'unchanged'],
            lineage_ref,
            manifest_ref,
        )
        if change.undone:
            earlier_id = change.undone['before_version_id']
            change.earlier = Layout(
                earlier_id,
                after_id,
                self.w.manifest(db, earlier_id)[0].segments,
                after.segments,
                dict(zip(change.undone['before'], layout.changed[0][1], strict=True)),
                [],
                lineage_ref,
                manifest_ref,
                layout.tokens,
            )

    def as_they_were(self, db, change, pieces):
        """The passages an undo brings back, with the kind, style and grouping they had."""
        earlier = self.w.manifest(db, change.undone['before_version_id'])[0].segments
        places = {
            (s.source_start, s.source_end): s for s in (earlier[n - 1] for n in change.undone['before'])
        }
        for piece in pieces:
            if segment := places.get((piece['start'], piece['end'])):
                formatting, _ = self.r.setting(
                    db,
                    segment.text_version_id,
                    f'formatting:{segment.segment_id}',
                    {'formatting': segment.initial_formatting},
                )
                kept = ('type', 'list_item_id', 'group_id', 'boundary_uncertain', 'boundary_reason')
                piece.update(
                    {key: getattr(segment, key) for key in kept}, formatting=formatting['formatting']
                )

    def _origin(self, db, change, edition_id):
        """The edition this translation had before the change an undo takes back, and the one that change
        made. None for a translation that was added since."""
        made_id = None
        while (edition := self.w.edition(db, edition_id)).text_version_id != change.earlier.before_id:
            made_id, edition_id = edition_id, edition.parent_edition_id
            if not edition_id or self.w.edition(db, edition_id).continued_by != made_id:
                return None
        return edition_id, made_id

    def restored(self, db, change, edition_id):
        """What carry_forward.py brings back of an edition's English when a change is undone."""
        origin = change.earlier and self._origin(db, change, edition_id)
        if not origin:
            return None
        return {
            'edition_id': origin[0],
            'left_id': origin[1],
            'passages': {now: number for number, now in change.earlier.same.items()},
        }

    # The Tibetan's own: word groups and phonetics -------------------------------------------------

    def source(self, db, change, project_id, before_source_id, after_source_id):
        """Before any edition's English, so that the word groups in use stay in use."""
        self._source(db, change.layout, project_id, before_source_id, after_source_id)
        if change.earlier:
            self._source(db, change.earlier, project_id, change.undone['before_source_id'], after_source_id)
            return
        for parents, children in change.layout.changed:
            self._regroup(db, change.layout, parents, children)
            self._reread(db, change.layout, after_source_id, parents, children)

    def _source(self, db, layout, project_id, before_source_id, after_source_id):
        phonetics = self.s.phonetics
        exceptions = [
            (value, self.r.artifact(db, value))
            for value in (
                phonetics.exceptions(db, project_id, before_source_id),
                phonetics.exceptions(db, project_id, after_source_id),
            )
        ]
        kept, current = {}, {}
        for earlier, number in layout.same.items():
            if words := self.w.latest_source_snapshot(db, layout.before_id, earlier):
                self._tokens(db, layout, number, words.token_snapshot_id, earlier)
            if reading := phonetics.current(db, layout.before_id, earlier):
                current[earlier] = (
                    reading,
                    self._read_aloud(db, layout, number, earlier, reading, exceptions, kept),
                )
        self._phonetic_drafts(db, layout, after_source_id, current)
        # The Tibetan editions a passage's concordance was built from.
        prefix = f'concordance_source_records:{layout.before_id}:'
        for row in db.execute(
            'SELECT key,data FROM settings WHERE scope=? AND substr(key,1,?)=?',
            (project_id, len(prefix), prefix),
        ).fetchall():
            if number := layout.same.get(int(row['key'][len(prefix) :])):
                key = f'concordance_source_records:{layout.after_id}:{number}'
                self.r.save_setting(db, project_id, key, json.loads(row['data']), 0)

    def _tokens(self, db, layout, number, snapshot_id, earlier):
        context = {
            'tokens': layout.tokens,
            'lineage_ref': layout.lineage_ref,
            'manifest_ref': layout.manifest_ref,
        }
        segment = layout.after[number - 1]
        return self.s.carry_forward.source_tokens(
            db, context, segment, snapshot_id, layout.before_id, earlier
        )

    def _read_aloud(self, db, layout, number, earlier, reading, exceptions, kept):
        (before, before_ref), (_, after_ref) = exceptions
        words = self._tokens(db, layout, number, reading.source_token_snapshot_id, earlier)
        # Phonetics that were up to date are up to date; others stay as far behind as they were.
        ref = self.r.reference(db, reading.source_token_snapshot_id)
        made = self.s.phonetics.made_from(db, reading, ref, before, before_ref, kept)
        exceptions_ref = after_ref if made else reading.exceptions_ref
        revision = reading.model_copy(
            update={
                'phonetic_revision_id': identity('phonetic_'),
                'text_version_id': layout.after_id,
                'segment_id': number,
                'parent_revision': 0,
                'source_token_snapshot_id': words.token_snapshot_id,
                'exceptions_ref': exceptions_ref,
                'input_fingerprint': input_fingerprint(
                    self.r.reference(db, words.token_snapshot_id), reading.profile_ref, exceptions_ref
                ),
            }
        )
        self.s.phonetics.store_in(db, revision)
        return revision

    def _phonetic_drafts(self, db, layout, source_id, current):
        for row in db.execute(
            """SELECT data FROM entities WHERE kind='phonetic_draft' AND json_extract(data,'$.state')='active'
            AND json_extract(data,'$.text_version_id')=? ORDER BY rowid""",
            (layout.before_id,),
        ).fetchall():
            draft = json.loads(row['data'])
            if draft['segment_id'] not in current:
                continue
            earlier, revision = current[draft['segment_id']]
            draft_id = PhoneticEditing.draft_id(layout.after_id, revision.segment_id, draft['client_id'])
            draft.update(
                draft_id=draft_id,
                source_edition_id=source_id,
                text_version_id=layout.after_id,
                segment_id=revision.segment_id,
            )
            if draft['base_ref'] == self.r.reference(db, earlier.phonetic_revision_id):
                draft.update(
                    base_revision=revision.revision,
                    base_ref=self.r.reference(db, revision.phonetic_revision_id),
                )
            self.r.put_entity(db, draft_id, 'phonetic_draft', draft, 0, draft['project_id'])

    def _regroup(self, db, layout, parents, children):
        """The word groups of split or merged passages are those they had; a word the split went through is
        two words. A passage whose words were never grouped gets them when they are first needed."""
        words, snapshots = [], []
        for number in parents:
            snapshot = self.w.latest_source_snapshot(db, layout.before_id, number)
            if snapshot is None:
                return
            start = layout.before[number - 1].source_start
            words += [(start + t.start, t.text) for t in snapshot.tokens if t.kind != 'whitespace']
            snapshots.append(snapshot)
        kept = next((s for s in snapshots if s.provider == 'human'), snapshots[0])
        for number in children:
            segment = layout.after[number - 1]
            chunks = [
                text[max(segment.source_start - at, 0) : segment.source_end - at]
                for at, text in words
                if at < segment.source_end and at + len(text) > segment.source_start
            ]
            provenance = self.r.artifact(
                db,
                {
                    'schema_version': 1,
                    'kind': 'source_tokens_carried',
                    'origin_snapshot_ids': [s.token_snapshot_id for s in snapshots],
                    'origin_snapshot_refs': [self.r.reference(db, s.token_snapshot_id) for s in snapshots],
                    'lineage_ref': layout.lineage_ref,
                    'text_version_id': layout.after_id,
                    'segment_id': number,
                },
            )
            self.s.projects.tokenize(
                layout.after_id,
                number,
                chunks,
                provenance,
                provider=kept.provider,
                profile_ref=kept.profile_ref,
                db=db,
            )

    def _reread(self, db, layout, source_id, parents, children):
        """Split or merged passages are read aloud again. Where someone had corrected the reading, their words
        stay theirs: joined, or divided where the two parts read most like them."""
        phonetics = self.s.phonetics
        earlier = [phonetics.current(db, layout.before_id, number) for number in parents]
        if not all(earlier):
            return
        try:
            readings = [phonetics.generate_in(db, source_id, number, layout.after_id) for number in children]
        except KanavaError:
            return  # It says why when the passage's phonetics are next asked for.
        corrected = next((reading for reading in earlier if reading.origin != 'engine'), None)
        if corrected is None:
            return
        if len(children) == 1:
            texts, end = [''], layout.before[parents[0] - 1].source_start
            for number, reading in zip(parents, earlier, strict=True):
                segment = layout.before[number - 1]
                between = layout.after[children[0] - 1]
                gap = between.source_text[
                    end - between.source_start : segment.source_start - between.source_start
                ]
                texts[0] += gap + reading.output_text
                end = segment.source_end
        elif len(children) == 2:
            texts = _divided_like(corrected.output_text, *(reading.output_text for reading in readings))
        else:
            return
        for reading, text in zip(readings, texts, strict=True):
            if text and text != reading.output_text:
                phonetics.correct_in(
                    db,
                    reading,
                    text,
                    corrected.change_reason,
                    origin=corrected.origin,
                    actor=corrected.actor,
                    created_at=corrected.created_at,
                )

    # Each translation's own: reviews, suggestions, points, sign-off, Ready and places -------------

    def edition(self, db, change, parent_id, child_id):
        change.editions[parent_id] = child_id
        entries = self.s.carry_forward.entries(db, child_id)
        origins = [(change.layout, parent_id)]
        if change.earlier and (origin := self._origin(db, change, parent_id)):
            origins.append((change.earlier, origin[0]))
        child = self.w.edition(db, child_id)
        for layout, origin_id in origins:
            origin = self.w.edition(db, origin_id)
            # The accepted wording of each passage that goes on as it was, in both editions.
            pairs = {
                earlier: (entries[number]['carried_from'][0], entries[number]['pair_revision_id'])
                for earlier, number in layout.same.items()
                if number in entries and entries[number]['pair_revision_id']
            }
            self._policy_checks(db, pairs)
            reviews = self._reviews(db, pairs)
            suggestions = self._suggestions(db, layout, origin_id, child)
            ready = self._ready(db, layout, origin_id, child, pairs)
            self._points(db, layout, origin, child, pairs, reviews, suggestions, ready)
            self._signoff(db, layout, origin_id, child_id, pairs, reviews)
            self._fixes(db, layout, origin_id, child_id, pairs)
            change.pairs.update(pairs.values())
            change.reviews.update(reviews)
            change.suggestions.update(suggestions)
        self._places(db, change.layout, parent_id, child_id, self._wording(db, change, parent_id, child_id))

    def _reviews(self, db, pairs):
        """Every review of a passage's accepted wording, still by whoever made it. Earlier review, review
        now."""
        moved = {}
        for earlier_id, pair_id in pairs.values():
            pair_ref = self.r.reference(db, pair_id)
            for event in db.execute(
                "SELECT * FROM events WHERE entity_id=? AND kind='review.created' ORDER BY sequence",
                (earlier_id,),
            ).fetchall():
                data = self.r.document(db, event['artifact_ref'])
                review = self.r.load(db, data['review_event_id'], kind='review')
                review_id = identity('review_')
                self.r.record(
                    db,
                    review_id,
                    'review',
                    ReviewEvent.model_validate(
                        {
                            **review,
                            'review_event_id': review_id,
                            'pair_revision_id': pair_id,
                            'revision_sha256': pair_ref,
                            'continues_review_id': review.get('continues_review_id')
                            or review['review_event_id'],
                        }
                    ),
                )
                self.r.continue_event(db, pair_id, event, {'review_event_id': review_id})
                moved[review['review_event_id']] = review_id
        return moved

    def _policy_checks(self, db, pairs):
        """What the glossary and guideline checks found when the wording was reviewed."""
        for earlier_id, pair_id in pairs.values():
            if db.execute('SELECT 1 FROM records WHERE id=?', ('policy_check_' + earlier_id,)).fetchone():
                check = self.r.load(db, 'policy_check_' + earlier_id, kind='policy_check')
                self.r.record(
                    db, 'policy_check_' + pair_id, 'policy_check', {**check, 'pair_revision_id': pair_id}
                )

    def _suggestions(self, db, layout, parent_id, child):
        """Every suggestion for an untouched passage, open or decided. Earlier suggestion, suggestion now."""
        moved = {}
        for row in db.execute(
            'SELECT proposal_id,segment_id,state,updated_at FROM proposal_state WHERE edition_id=? '
            'ORDER BY rowid',
            (parent_id,),
        ).fetchall():
            if row['segment_id'] not in layout.same:
                continue
            earlier = self.r.load(db, row['proposal_id'], Proposal, 'proposal')
            proposal = self.suggestion(db, layout, earlier, child)
            self.r.record(db, proposal.proposal_id, 'proposal', proposal)
            db.execute(
                'INSERT INTO proposal_state VALUES(?,?,?,?,?)',
                (
                    proposal.proposal_id,
                    child.translation_edition_id,
                    proposal.segment_id,
                    row['state'],
                    row['updated_at'],
                ),
            )
            moved[earlier.proposal_id] = proposal.proposal_id
        if moved:
            for event in self._events(
                db, parent_id, 'proposal.accepted', 'proposal.declined', 'proposal.reopened'
            ):
                if now_id := moved.get(event['data'].get('proposal_id')):
                    self.r.continue_event(
                        db, child.translation_edition_id, event['row'], {'proposal_id': now_id}
                    )
        return moved

    def suggestion(self, db, layout, earlier, child):
        """The suggestion on its passage under the number it has now, if the passage was not split or
        merged."""
        number = layout.same.get(earlier.segment_id)
        if number is None:
            return None
        words = earlier.source_token_snapshot_id
        if words:
            words = self._tokens(db, layout, number, words, earlier.segment_id).token_snapshot_id
        return earlier.model_copy(
            update={
                'proposal_id': identity('proposal_'),
                'translation_edition_id': child.translation_edition_id,
                'text_version_id': child.text_version_id,
                'segment_id': number,
                'source_token_snapshot_id': words,
                'continues_proposal_id': earlier.continues_proposal_id or earlier.proposal_id,
            }
        )

    def final_edits(self, db, edition_id):
        """The open suggestions of a final edit that can still be taken up. One stands only while the text it
        was made on stands, and a split or a merge elsewhere in the text is no reason to make them again."""
        standing = []
        for row in db.execute(
            "SELECT proposal_id FROM proposal_state WHERE edition_id=? AND state='pending' ORDER BY rowid",
            (edition_id,),
        ).fetchall():
            proposal = self.r.load(db, row[0], Proposal, 'proposal')
            try:
                if guard_final_edit_proposal(db, self.w, self.s.policies, proposal):
                    standing.append(proposal.proposal_id)
            except KanavaError:
                continue
        if not standing:
            return None
        return {'policy_ref': self._policy(db, edition_id), 'proposals': standing}

    def _policy(self, db, edition_id):
        return digest(json_bytes(self.s.policies.effective(db, self.w.edition(db, edition_id))))

    def _keep_final_edits(self, db, change, parent_id, child_id):
        """Once the notes have moved: these suggestions stand for as long as the edition stays as it is
        now."""
        standing = list((change.final_edits.get(parent_id) or {}).get('proposals', []))
        if change.earlier and (origin := self._origin(db, change, parent_id)):
            earlier = change.undone['final_edits'].get(origin[0])
            if earlier and earlier['policy_ref'] == self._policy(db, origin[0]):
                standing += earlier['proposals']
        edition, kept = self.w.edition(db, child_id), {}
        for now_id in filter(None, map(change.suggestions.get, standing)):
            key = f"formatting:{self.r.load(db, now_id, Proposal, 'proposal').segment_id}"
            kept[now_id] = self.r.setting(db, edition.text_version_id, key)[1]
        if kept:
            basis = {
                'proposals': kept,
                'policy_ref': self._policy(db, child_id),
                'annotation_state_ref': annotation_state(
                    db, edition.project_id, edition.text_version_id, child_id
                ),
            }
            self.r.save_setting(db, child_id, BASIS, basis, 0)

    def _fixes(self, db, layout, parent_id, child_id, pairs):
        """The automatic correction that finished with a passage stays finished with it."""
        jobs = {}
        for row in db.execute(
            """SELECT id,state,payload FROM jobs WHERE project_id=(SELECT project_id FROM entities WHERE id=?)
            AND kind='passage_fix' AND json_extract(payload,'$.edition_ids[0]')=? ORDER BY rowid""",
            (parent_id, parent_id),
        ):
            payload = json.loads(row['payload'])
            about = payload.get('latest_pair_id', payload['initial_pair_id'])
            jobs[payload['segment_id']] = (row['id'], about) if row['state'] == 'completed' else None
        for earlier, (before_id, pair_id) in pairs.items():
            if earlier not in jobs:
                carried, _ = self.r.setting(db, parent_id, f'{CARRIED}:{earlier}', None)
                jobs[earlier] = (carried['job_id'], carried['pair_revision_id']) if carried else None
            if jobs[earlier] and jobs[earlier][1] == before_id:
                self.r.save_setting(
                    db,
                    child_id,
                    f'{CARRIED}:{layout.same[earlier]}',
                    {'job_id': jobs[earlier][0], 'pair_revision_id': pair_id},
                    0,
                )

    def _events(self, db, entity_id, *kinds):
        return [
            {'row': row, 'data': json.loads(row['content'])}
            for row in db.execute(
                f"""SELECT e.*,a.content FROM events e JOIN artifacts a ON a.hash=e.artifact_ref
                WHERE e.entity_id=? AND e.kind IN ({','.join('?' * len(kinds))}) ORDER BY e.sequence""",
                (entity_id, *kinds),
            ).fetchall()
        ]

    def _ready(self, db, layout, parent_id, child, pairs):
        """The Ready marks of untouched passages and their reopenings: whoever approved the wording approved
        this very wording of this very Tibetan. Earlier event, event now."""
        moved = {}
        for event in self._events(db, parent_id, 'ready.changed'):
            data = event['data']
            earlier = data['segment_id']
            if earlier not in pairs:
                continue
            before_id, pair_id = pairs[earlier]
            if data.get('pair_revision_ref') != self.r.reference(db, before_id):
                continue
            moved[event['row']['event_id']] = self.r.continue_event(
                db,
                child.translation_edition_id,
                event['row'],
                {
                    'segment_id': layout.same[earlier],
                    'text_version_id': child.text_version_id,
                    'pair_revision_ref': self.r.reference(db, pair_id),
                },
            )
        for row in db.execute('SELECT * FROM ready WHERE edition_id=?', (parent_id,)).fetchall():
            if event_id := moved.get(row['event_id']):
                db.execute(
                    'INSERT INTO ready VALUES(?,?,?,?,?,?)',
                    (
                        child.translation_edition_id,
                        layout.same[row['segment_id']],
                        row['revision'],
                        row['policy_ref'],
                        row['ready'],
                        event_id,
                    ),
                )
        return moved

    def _points(self, db, layout, parent, child, pairs, reviews, suggestions, ready):
        """What was answered about a passage's points. A point is named after the wording and what was said
        about it, so the same point has another name in the new edition."""
        parent_id, child_id = parent.translation_edition_id, child.translation_edition_id
        for earlier, (before_id, _) in pairs.items():
            saved, _ = self.r.setting(db, parent_id, f'points:{earlier}', None)
            before_ref = self.r.reference(db, before_id)
            if not saved or saved.get('pair_revision_ref') != before_ref or not saved.get('decisions'):
                continue
            number, names, decisions = layout.same[earlier], {}, {}

            def continued(decision):
                if not decision:
                    return decision
                return {
                    **decision,
                    'ready_event_id': ready.get(decision.get('ready_event_id'))
                    or decision.get('ready_event_id'),
                    'declined': sorted(suggestions.get(p, p) for p in decision.get('declined', [])),
                    **({'replaced': continued(decision['replaced'])} if 'replaced' in decision else {}),
                }

            for was, point in self._same_points(db, parent, child, earlier, number):
                names[was['point_id']] = point['point_id']
                if was['decision']:
                    decisions[point['point_id']] = continued(was['decision'])
            pair_ref = self.r.reference(db, pairs[earlier][1])
            self.r.save_setting(
                db,
                child_id,
                f'points:{number}',
                {
                    **saved,
                    'pair_revision_ref': pair_ref,
                    'decisions': decisions,
                    'basis': reviews.get(saved.get('basis'), saved.get('basis')),
                },
                0,
            )
            for event in self._events(db, parent_id, 'points.decided'):
                data = event['data']
                changes = [
                    {'point_id': names[c['point_id']], 'decision': continued(c['decision'])}
                    for c in data['changes']
                    if c['point_id'] in names
                ]
                if data['segment_id'] == earlier and data['pair_revision_ref'] == before_ref and changes:
                    self.r.continue_event(
                        db,
                        child_id,
                        event['row'],
                        {'segment_id': number, 'pair_revision_ref': pair_ref, 'changes': changes},
                    )

    def _same_points(self, db, parent, child, earlier, number):
        """An untouched passage's points in the earlier edition, each with the same point in the new one."""
        heads = [
            (edition, sid, self.w.head(db, edition.translation_edition_id, sid))
            for edition, sid in ((parent, earlier), (child, number))
        ]
        if not all(head for _, _, head in heads):
            return []
        before, after = (self.s.editor.points_in(db, edition, sid, head) for edition, sid, head in heads)
        return list(zip(before, after, strict=True)) if len(before) == len(after) else []

    def _signoff(self, db, layout, parent_id, child_id, pairs, reviews):
        """The editorial decisions that prepared an untouched passage for its project's approval."""
        for earlier, (before_id, pair_id) in pairs.items():
            decision, _ = self.r.setting(db, parent_id, f'signoff:{earlier}', None)
            evidence = kept_evidence(self.r, db, decision['input_ref']) if decision else None
            if not evidence or evidence['pair_revision_ref'] != self.r.reference(db, before_id):
                continue
            number = layout.same[earlier]
            evidence = {
                **evidence,
                'translation_edition_id': child_id,
                'segment_id': number,
                'pair_revision_ref': self.r.reference(db, pair_id),
                'review_event_id': reviews.get(evidence['review_event_id'], evidence['review_event_id']),
            }
            input_ref = digest(json_bytes(evidence))
            retain_evidence(self.r, db, {**evidence, 'input_ref': input_ref})
            self.r.save_setting(db, child_id, f'signoff:{number}', {**decision, 'input_ref': input_ref}, 0)

    def _places(self, db, layout, before_edition, after_edition, wording):
        """Where each person was in this translation."""
        for row in db.execute(
            """SELECT key,data FROM settings WHERE scope=? AND
            (key LIKE 'reader\\_position%' ESCAPE '\\' OR key LIKE 'editor\\_position%' ESCAPE '\\')""",
            (before_edition,),
        ).fetchall():
            place = json.loads(row['data'])
            if not isinstance(place, dict) or place.get('text_version_id') != layout.before_id:
                continue
            number, offset = place['segment_id'], place.get('offset', 0)
            if number in layout.same:
                number = layout.same[number]
            elif place.get('side') == 'source':
                number, offset = layout.at(number, offset)
            elif found := wording.at(number, offset):
                number, offset = found[0], found[1]
            else:
                number, offset = layout.parts(number)[0], 0
            _, version = self.r.setting(db, after_edition, row['key'], None)
            self.r.save_setting(
                db,
                after_edition,
                row['key'],
                {**place, 'text_version_id': layout.after_id, 'segment_id': number, 'offset': offset},
                version,
            )

    # Conversations: they move ---------------------------------------------------------------------

    def _wording(self, db, change, parent_id, child_id):
        """Where the working English of split or merged passages went, from the account carrying it left. An
        undo puts it back where it came from, for the passages whose English is still what the change made
        it."""
        carry, pieces = self.s.carry_forward, []
        for entry in carry.entries(db, child_id).values():
            pieces += entry.get('wording') or []
        origin = change.earlier and not pieces and self._origin(db, change, parent_id)
        if origin:
            for number, entry in carry.entries(db, origin[1]).items():
                made = self.r.load(db, entry['draft_record_id']) if entry.get('wording') else None
                if made and made['text'] == _words(self._shown(db, parent_id, number)):
                    pieces += [
                        {
                            'parent_segment_id': number,
                            'start': piece['offset'],
                            'end': piece['offset'] + piece['end'] - piece['start'],
                            'segment_id': change.earlier.same[piece['parent_segment_id']],
                            'offset': piece['start'],
                        }
                        for piece in entry['wording']
                    ]
        return Wording(
            {n: self._shown(db, parent_id, n) for n in {piece['parent_segment_id'] for piece in pieces}},
            {n: self._shown(db, child_id, n) for n in {piece['segment_id'] for piece in pieces}},
            sorted(pieces, key=lambda piece: (piece['parent_segment_id'], piece['start'])),
        )

    def _shown(self, db, edition_id, number):
        return self.w.draft(db, edition_id, number) or self.w.head(db, edition_id, number)

    def conversations(self, db, change, project_id):
        """Once every edition has its passages. Returns the notes that were on the passages split or merged:
        each one's record before and after, for an undo to put them back exactly."""
        moved = self.notes(db, change, project_id)
        for row in db.execute(
            "SELECT id,version,updated_at,data FROM entities WHERE project_id=? AND kind='research_request'",
            (project_id,),
        ).fetchall():
            # What was asked about a passage is listed with the passage.
            item = json.loads(row['data'])
            if item['translation_edition_id'] in change.editions:
                item.update(
                    translation_edition_id=change.editions[item['translation_edition_id']],
                    segment_id=change.layout.parts(item['segment_id'])[0],
                )
                self._put(db, row, 'research_request', item, project_id)
        for parent_id, child_id in change.editions.items():
            self._keep_final_edits(db, change, parent_id, child_id)
        return moved

    def notes(self, db, change, project_id):
        """Move the notes about these editions' passages, replies included, to where their passages are
        now."""
        layout, editions = change.layout, change.editions
        rows = [
            (row, json.loads(row['data']))
            for row in db.execute(
                """SELECT id,version,record_id,updated_at,data FROM entities WHERE project_id=?
                AND kind='annotation' AND json_extract(data,'$.text_version_id')=? ORDER BY rowid""",
                (project_id, layout.before_id),
            ).fetchall()
        ]
        rows = [(row, note) for row, note in rows if note.get('translation_edition_id') in {None, *editions}]
        names = self._point_names(db, change, [note for _, note in rows])
        wordings, moved = {}, {}
        for row, note in rows:
            parent_id = note.get('translation_edition_id')
            if parent_id and parent_id not in wordings:
                wordings[parent_id] = self._wording(db, change, parent_id, editions[parent_id])
            value = self._put_back(db, change, row['id'], note) or self._moved(
                db, layout, note, editions.get(parent_id), wordings.get(parent_id)
            )
            value['tags'] = [names.get(tag, tag) for tag in note.get('tags', [])]
            if not value.get('additional_segments'):
                value.pop('additional_segments', None)
            value['annotation_revision'] = row['version'] + 1
            self._put(db, row, 'annotation', value, project_id)
            if {note.get('segment_id'), *note.get('additional_segments', [])} - layout.same.keys() - {None}:
                now_ref = db.execute('SELECT record_id FROM entities WHERE id=?', (row['id'],)).fetchone()[0]
                moved[row['id']] = [row['record_id'], now_ref]
            chosen, version = self.r.setting(db, row['id'], 'annotation_edition', None)
            if chosen in editions:
                self.r.save_setting(db, row['id'], 'annotation_edition', editions[chosen], version)
        return moved

    def _put(self, db, row, kind, value, project_id):
        """Save something that moved. It says nothing new, so it is listed where it was."""
        self.r.put_entity(db, row['id'], kind, value, row['version'], project_id)
        db.execute('UPDATE entities SET updated_at=? WHERE id=?', (row['updated_at'], row['id']))

    def _put_back(self, db, change, note_id, note):
        """The note exactly where it was before the change an undo takes back, if it is where that left it."""
        records = change.undone and change.undone['notes'].get(note_id)
        if not records:
            return None
        before, after = (self.r.load(db, record_id, kind='annotation') for record_id in records)
        if any(note.get(key) != after.get(key) for key in PLACE):
            return None
        edition_id = change.editions.get(note.get('translation_edition_id'))
        value = {
            **note,
            **{key: before.get(key) for key in PLACE},
            'text_version_id': change.layout.after_id,
            'translation_edition_id': edition_id,
            'anchor_text_sha256': before['anchor_text_sha256'],
        }
        if note.get('anchor_side', 'source') == 'target':
            self._target_anchor(db, value, edition_id)
        else:
            value['anchor_ref'] = self.r.reference(db, change.layout.after_id)
        return value

    def _point_names(self, db, change, notes):
        """The tag of each point a note is about, as the point is named now."""
        names, about = {}, defaultdict(set)
        for note in notes:
            if any(tag.startswith('point:') for tag in note.get('tags', [])):
                about[note.get('translation_edition_id')].add(note.get('segment_id'))
        for edition_id in about.keys() & change.editions.keys():
            child = self.w.edition(db, change.editions[edition_id])
            passages = [
                (edition_id, n, change.layout.same[n]) for n in about[edition_id] & change.layout.same.keys()
            ]
            if change.earlier and (origin := self._origin(db, change, edition_id)):
                passages += [(origin[0], number, now) for number, now in change.earlier.same.items()]
            for origin_id, number, now in passages:
                for was, point in self._same_points(db, self.w.edition(db, origin_id), child, number, now):
                    names['point:' + was['point_id']] = 'point:' + point['point_id']
        return names

    def _moved(self, db, layout, note, edition_id, wording):
        """The note at its place among the passages as they are now."""
        value = {**note, 'text_version_id': layout.after_id, 'translation_edition_id': edition_id}
        number = note.get('segment_id')
        if number is None:
            if note.get('anchor_ref') == self.r.reference(db, layout.before_id):
                value['anchor_ref'] = self.r.reference(db, layout.after_id)
            return value
        target = note.get('anchor_side', 'source') == 'target'
        others = [now_ for other in note.get('additional_segments', []) for now_ in layout.parts(other)]
        if number in layout.same:
            value['segment_id'] = layout.same[number]
            if target:
                self._target_anchor(db, value, edition_id)
        elif target:
            self._reworded(db, layout, value, edition_id, wording)
        elif note.get('start') is None:
            value['segment_id'], *rest = layout.parts(number)
            others = [*rest, *others]
        else:
            value['segment_id'], start = layout.at(number, note['start'])
            passage = layout.after[value['segment_id'] - 1]
            end = layout.before[number - 1].source_start + note['end'] - passage.source_start
            value['start'], value['end'] = start, max(start, min(end, len(passage.source_text)))
            value['anchor_text'] = passage.source_text[start : value['end']]
        if not target:
            value['anchor_ref'] = self.r.reference(db, layout.after_id)
            value['anchor_text_sha256'] = layout.after[value['segment_id'] - 1].source_sha256
        value['additional_segments'] = sorted({other for other in others if other != value['segment_id']})
        return value

    def _target_anchor(self, db, value, edition_id):
        """The same words in the same wording, where that wording is still held under its number."""
        if value.get('draft_sequence') is not None:
            draft = self.w.draft(db, edition_id, value['segment_id'])
            if draft and draft['sequence'] == value['draft_sequence']:
                value['anchor_ref'] = self.r.artifact(db, draft)
        elif row := db.execute(
            'SELECT id FROM revisions WHERE edition_id=? AND segment_id=? AND revision=?',
            (edition_id, value['segment_id'], value.get('revision')),
        ).fetchone():
            value['anchor_ref'] = self.r.reference(db, row[0])

    def _reworded(self, db, layout, value, edition_id, wording):
        """Words of a passage that was split or merged, in the draft that holds them now. A note on wording
        that had already changed keeps its quotation, and stays the note of a passage that says something
        else."""
        number, start = value['segment_id'], value.get('start') or 0
        current = wording.earlier.get(number) if wording else None
        found = wording.at(number, start) if current else None
        value['segment_id'] = found[0] if found else layout.parts(number)[0]
        if not found or digest(_words(current)) != value.get('anchor_text_sha256'):
            return
        segment_id, place, piece = found
        words = wording.drafts[segment_id]
        text = _words(words)
        drafted = 'sequence' in words
        value.update(
            draft_sequence=words['sequence'] if drafted else None,
            revision=words['base_revision'] if drafted else words['revision'],
            anchor_ref=self.r.artifact(db, words)
            if drafted
            else self.r.reference(db, words['pair_revision_id']),
            anchor_text_sha256=digest(text),
        )
        if value.get('start') is not None:
            end = min(value['end'], piece['end']) - piece['start'] + piece['offset']
            value['start'], value['end'] = place, max(place, end)
            value['anchor_text'] = text[place : value['end']]
