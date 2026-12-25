"""Translation memory across source checkpoints: carry English only where lineage proves its inputs unchanged.

Finishing a source edit creates one child translation edition per parent edition. A child passage starts
from its parent's English only when the source lineage proves that every governing input of the
translation prompt is unchanged for that passage:

* a one-to-one ``unchanged`` lineage entry: the exact Tibetan, with the same passage type and formatting;
* the same adjoining passages and separators, because the prompt plans a sentence across adjoining lines
  (``TRANSLATION_INSTRUCTIONS``), so a change next door changes this passage's context;
* the same governing glossary and guidelines for the passage: the child edition's effective policy must be
  equivalent, by the passage fingerprint, either to the policy the English was made under or to the parent
  edition's effective policy (effective snapshots are compared, never just the copied collection references);
* the same target language and edition name, and the same Golden Edition witness evidence.

A checkpoint never launders policy currentness: a carried record keeps the policy snapshot it was made
under, so English that was already outdated against the current instructions stays visibly outdated (and its
review stale) in the new edition, exactly as in the parent, while English is never carried into a binding
whose instructions differ from both.

An accepted revision is carried with its marks and translation issues;
a differing working draft (for example a completed work's imported English) is carried as a draft. Every
carried record keeps explicit memory provenance: the origin record and revision and the new binding. Human
Ready is never carried. Changed or unproven passages follow the normal workflow, and the earlier English is
offered as an explicit suggestion. Review currentness is evaluated under the new binding by the pipeline.

Splitting or merging passages in Translate (passage_changes.py) also makes a checkpoint, but it corrects no
Tibetan: only the passages it names change. Every other passage continues as it was, with the same revision
and draft numbers, whatever happened next door, and passage_moves.py brings the rest of its work, Ready
included. The English of the passages it names is kept as a working draft: joined where they were merged, and
where one was split divided at the break nearest the Tibetan's own division. Undoing either is one more
checkpoint: the passages it brings back continue from the edition that still has them as they were, and
wording someone gave the passages it replaces is their working draft."""

from __future__ import annotations

import json
import re
from collections import Counter, OrderedDict
from contextlib import suppress
from threading import RLock

from .contracts import (
    ChangeRecord,
    Draft,
    DraftSave,
    Mark,
    MemoryCarryForward,
    MemoryReuse,
    PairRevision,
    TokenSnapshot,
    ValidationRecord,
)
from .errors import KanavaError, fail
from .golden_collation import passage_variants
from .integrity import digest, target_tokens
from .storage import KANAVA_AUTOMATION, SYSTEM_ACTOR, editor_actor, identity, now

SETTING = 'carry_forward'
# Segment fields the translation prompt reads besides the Tibetan itself.
LAYOUT = ('type', 'initial_formatting', 'list_item_id')
POSITIONS = {'start', 'end', 'passage_start', 'passage_end', 'base_start', 'base_end'}
CHANGED = {'edited': 'source_edited', 'split': 'split', 'merged': 'merged', 'split_merged': 'split_merged'}
CHECKS = [
    'exact_tibetan',
    'passage_layout',
    'adjoining_passages',
    'governing_policy',
    'target_language',
    'edition_name',
    'source_evidence',
]
# Whose saved wording nobody has read yet: Kanava's own work.
AUTOMATIC = {SYSTEM_ACTOR, KANAVA_AUTOMATION}
# What a split or merge of other passages is checked for: it leaves a passage's own inputs as they were.
UNTOUCHED = [check for check in CHECKS if check not in {'adjoining_passages', 'source_evidence'}]
# Where wording can divide, the strongest place first, and how far from the Tibetan's own proportion each is
# worth going, as a share of the wording: a new line, a sentence, a clause, a phrase, a word.
BREAKS = [
    (re.compile(pattern), reach)
    for pattern, reach in (
        (r'\s*\n\s*', 0.35),
        (r'[.!?…]["”’»)\]]*\s+|[。！？][」』”’)]*', 0.25),
        (r'[;:]["”’»)\]]*\s+|\s*[—–]\s*|[；：]', 0.15),
        (r',["”’»)\]]*\s+|[，、]', 0.1),
        (r'\s+', 0),
    )
]


def divided(text, sizes):
    """The ranges of `text` that go with each part of its Tibetan, whose sizes are given: in proportion, each
    division at the best break near its place. Nothing is left out; wording with no break left to use stays
    whole in the earlier part."""
    places = {}
    for pattern, reach in BREAKS:
        for match in pattern.finditer(text):
            if 0 < match.end() < len(text):
                places.setdefault(match.end(), reach)
    cuts, done = [0], 0
    for size in sizes[:-1]:
        done += size
        ideal = len(text) * done / sum(sizes)
        later = [place for place in places if place > cuts[-1]]
        cuts.append(
            max(later, key=lambda place: (places[place] - abs(place - ideal) / len(text), -place))
            if later
            else len(text)
        )
    return list(zip(cuts, [*cuts[1:], len(text)], strict=True))


def letters(text):
    return sum(not character.isspace() for character in text)


class CarryForward:
    def __init__(self, services):
        self.s, self.w, self.r = services, services.workspace, services.workspace.repo
        self._reports, self._runs, self._lock = OrderedDict(), OrderedDict(), RLock()

    # Retained reports ---------------------------------------------------------------------------------------

    def _report(self, db, edition_id):
        value, version = self.r.setting(db, edition_id, SETTING, None)
        if not value:
            return None
        ref = value['report_ref']
        with self._lock:
            if ref in self._reports:
                self._reports.move_to_end(ref)
                return self._reports[ref] + (version,)
        report = self.r.document(db, ref)
        cached = (report, {entry['segment_id']: entry for entry in report['entries']}, ref)
        with self._lock:
            self._reports[ref] = cached
            while len(self._reports) > 8:
                self._reports.popitem(last=False)
        return cached + (version,)

    def report(self, edition_id, *, after=0, limit=100, outcome=None):
        with self.r.connection() as db:
            self.w.edition(db, edition_id)
            found = self._report(db, edition_id)
            if not found:
                return None
            report, _, ref, version = found
            entries = [
                e
                for e in report['entries']
                if e['segment_id'] > after and (outcome is None or e['outcome'] == outcome)
            ]
            limit = max(1, min(limit, 500))
            page = entries[:limit]
            return {
                **{k: v for k, v in report.items() if k != 'entries'},
                'report_ref': ref,
                'report_version': version,
                'entries': page,
                'matched': len(entries),
                'next_after': page[-1]['segment_id'] if len(entries) > limit else None,
            }

    def carried(self, db, edition_id, segment_id):
        """Whether this passage's English was carried, so native translation must not replace it."""
        found = self._report(db, edition_id)
        entry = found[1].get(segment_id) if found else None
        return bool(entry and entry['outcome'] == 'carried')

    # Planning -----------------------------------------------------------------------------------------------

    def _draft(self, db, edition_id, segment_id):
        row = db.execute(
            'SELECT record_id FROM drafts WHERE edition_id=? AND segment_id=?', (edition_id, segment_id)
        ).fetchone()
        return (row[0], self.w.draft(db, edition_id, segment_id)) if row else (None, None)

    def _dirty(self, db, head, draft):
        return bool(
            draft
            and draft['text'].strip()
            and (
                not head
                or draft['text'] != head['target_text']
                or draft['source_token_snapshot_id'] != head['source_token_snapshot_id']
                or draft['marks'] != self.s.editor.retained_marks(db, head)
            )
        )

    def _evidence(self, db, version):
        return self.r.document(db, version.golden_edition_ref) if version.golden_edition_ref else None

    @staticmethod
    def _variants(evidence, version, segment):
        if evidence is None:
            return []
        selected = passage_variants(
            evidence['variants'], segment.source_start, segment.source_end, len(version.source_text)
        )
        return [{k: v for k, v in item.items() if k not in POSITIONS} for item in selected]

    @staticmethod
    def _adjoining(old, new, parents, children, unchanged, pid, cid):
        """The passage keeps its layout, both adjoining passages and the separators between them."""
        p, c = parents[pid - 1], children[cid - 1]
        if any(getattr(p, field) != getattr(c, field) for field in LAYOUT):
            return False
        for step in (-1, 1):
            pn, cn = pid + step, cid + step
            has_p, has_c = 1 <= pn <= len(parents), 1 <= cn <= len(children)
            if (
                has_p != has_c
                or has_p
                and (unchanged.get(cn) != pn or parents[pn - 1].type != children[cn - 1].type)
            ):
                return False
            if step < 0:
                gaps = (
                    old.source_text[parents[pn - 1].source_end if has_p else 0 : p.source_start],
                    new.source_text[children[cn - 1].source_end if has_c else 0 : c.source_start],
                )
            else:
                gaps = (
                    old.source_text[
                        p.source_end : parents[pn - 1].source_start if has_p else len(old.source_text)
                    ],
                    new.source_text[
                        c.source_end : children[cn - 1].source_start if has_c else len(new.source_text)
                    ],
                )
            if gaps[0] != gaps[1]:
                return False
        return True

    def _equivalent(self, db, ref, destination, source, matchers):
        if not ref:
            return False
        try:
            return self.s.memory.policy_matcher(db, ref, matchers).equivalent(destination, source)
        except KanavaError:
            return False

    def _written(self, db, edition_id, segment_id, left_id, events):
        """Whether someone worked on a passage's wording since a split or a merge left it there, in the
        edition `left_id`."""
        head, (_, draft) = self.w.head(db, edition_id, segment_id), self._draft(db, edition_id, segment_id)
        entry = self.entries(db, left_id).get(segment_id) or {}
        left = self.r.load(db, entry['draft_record_id'])['text'] if entry.get('draft_record_id') else ''
        if not (head or draft) or (draft['text'] if draft else head['target_text']) == left:
            return False
        event = events.get(
            ('draft', edition_id, segment_id, draft['sequence'])
            if draft
            else ('pair', head['pair_revision_id'])
        )
        return bool(event) and json.loads(event['content'])['actor'] not in AUTOMATIC

    def _plan(self, db, parent, child, lineage, *, change=None, restored=None, events=None):
        before, _ = self.w.manifest(db, parent.text_version_id)
        after, _ = self.w.manifest(db, child.text_version_id)
        parents, children = before.segments, after.segments
        old, new = self.w.version(db, parent.text_version_id), self.w.version(db, child.text_version_id)
        entry_of, unchanged = {}, {}
        for entry in lineage['entries']:
            for cid in entry['child_segment_ids']:
                entry_of[cid] = entry
            if entry['relation'] == 'unchanged':
                unchanged[entry['child_segment_ids'][0]] = entry['parent_segment_ids'][0]
        same_language = child.target_language == parent.target_language
        same_name = child.name == parent.name
        if not change:
            destination = self.s.memory.compile_policy(self.s.policies.effective(db, child))
            parent_policy = self.s.memory.compile_policy(self.s.policies.effective(db, parent))
            old_evidence, new_evidence = self._evidence(db, old), self._evidence(db, new)
        matchers, plans = {}, []
        for segment in children:
            cid = segment.segment_id
            entry = entry_of.get(cid)
            plan = {
                'segment_id': cid,
                'relation': entry['relation'] if entry else None,
                'parent_segment_ids': entry['parent_segment_ids'] if entry else [],
                'candidates': [],
                'head': None,
                'draft': None,
                'carry_head': False,
                'carry_draft': False,
                'head_current': False,
                'draft_current': False,
                'wording': [],
            }
            if restored and cid in restored['passages']:
                self._bring_back(db, plan, parent.translation_edition_id, restored, events)
                plans.append(plan)
                continue
            for pid in plan['parent_segment_ids']:
                head = self.w.head(db, parent.translation_edition_id, pid)
                draft_id, draft = self._draft(db, parent.translation_edition_id, pid)
                dirty = self._dirty(db, head, draft)
                if head:
                    plan['candidates'].append(head['pair_revision_id'])
                if dirty:
                    plan['candidates'].append(draft_id)
                if change and (head or draft):
                    plan['wording'].append((pid, head, draft_id, draft, dirty))
                if len(plan['parent_segment_ids']) == 1:
                    plan['head'] = head
                    plan['draft'] = (draft_id, draft) if dirty or change and draft else None
            reason = None
            if entry is None:
                reason = 'no_lineage'
            elif entry['relation'] != 'unchanged':
                reason = CHANGED.get(entry['relation'], 'source_edited')
            else:
                pid = entry['parent_segment_ids'][0]
                previous = parents[pid - 1]
                if (previous.source_text, previous.source_sha256) != (
                    segment.source_text,
                    segment.source_sha256,
                ):
                    reason = 'source_edited'
                elif not plan['head'] and not plan['draft']:
                    reason = 'no_translation'
                elif not same_language:
                    reason = 'language_changed'
                elif not same_name:
                    reason = 'name_changed'
                elif change:
                    plan['carry_head'], plan['carry_draft'] = bool(plan['head']), bool(plan['draft'])
                elif not self._adjoining(old, new, parents, children, unchanged, pid, cid):
                    reason = 'context_changed'
                elif self._variants(old_evidence, old, previous) != self._variants(
                    new_evidence, new, segment
                ):
                    reason = 'evidence_changed'
                else:
                    head, draft = plan['head'], plan['draft']
                    # The checkpoint must not change the passage's governing instructions. English made under
                    # earlier instructions remains as outdated as it already was; it is never made current
                    # here.
                    preserved = parent_policy.equivalent(destination, segment.source_text)
                    head_current = bool(
                        head
                        and self._equivalent(
                            db, head['policy_snapshot_ref'], destination, segment.source_text, matchers
                        )
                    )
                    draft_current = bool(
                        draft
                        and self._equivalent(
                            db,
                            draft[1].get('policy_snapshot_ref'),
                            destination,
                            segment.source_text,
                            matchers,
                        )
                    )
                    plan['carry_head'] = bool(
                        head and (head_current or preserved and head['policy_snapshot_ref'])
                    )
                    plan['carry_draft'] = bool(
                        draft and (draft_current or preserved and draft[1].get('policy_snapshot_ref'))
                    )
                    plan['head_current'], plan['draft_current'] = head_current, draft_current
                    if not plan['carry_head'] and not plan['carry_draft']:
                        reason = 'policy_changed'
            plan['reason'] = reason
            plans.append(plan)
        return plans

    def _bring_back(self, db, plan, parent_id, restored, events):
        """A passage an undo brings back continues from the edition that has it as it was."""
        number = restored['passages'][plan['segment_id']]
        head = self.w.head(db, restored['edition_id'], number)
        draft_id, draft = self._draft(db, restored['edition_id'], number)
        plan.update(
            relation='restored',
            restored_from=[restored['edition_id'], number],
            head=head,
            draft=(draft_id, draft) if draft else None,
            carry_head=bool(head),
            carry_draft=bool(draft),
            reason=None if head or draft else 'no_translation',
        )
        if any(
            self._written(db, parent_id, pid, restored['left_id'], events)
            for pid in plan['parent_segment_ids']
        ):
            for pid in plan['parent_segment_ids']:
                head, (draft_id, draft) = self.w.head(db, parent_id, pid), self._draft(db, parent_id, pid)
                if head or draft:
                    plan['wording'].append((pid, head, draft_id, draft, True))

    # Carrying -----------------------------------------------------------------------------------------------

    def source_tokens(self, db, ctx, segment, origin_id, origin_version, origin_segment):
        """The passage's word groups as another version of the source has them: its own, when they are the
        same there already. The first it gets are the ones in use."""
        key = (segment.segment_id, origin_id)
        if key in ctx['tokens']:
            return ctx['tokens'][key]
        origin = self.w.load_snapshot(db, origin_id, origin_version, origin_segment, 'source')
        current = self.w.latest_source_snapshot(db, segment.text_version_id, segment.segment_id)
        if current and current.tokens == origin.tokens:
            ctx['tokens'][key] = current
            return current
        provenance = self.r.artifact(
            db,
            {
                'schema_version': 1,
                'kind': 'source_tokens_carried',
                'origin_snapshot_id': origin_id,
                'origin_snapshot_ref': self.r.reference(db, origin_id),
                'lineage_ref': ctx['lineage_ref'],
                'text_version_id': segment.text_version_id,
                'segment_id': segment.segment_id,
            },
        )
        snapshot = TokenSnapshot(
            token_snapshot_id=identity('tokens_'),
            text_version_id=segment.text_version_id,
            manifest_hash=ctx['manifest_ref'],
            segment_id=segment.segment_id,
            text_sha256=segment.source_sha256,
            side='source',
            language='bo',
            provider=origin.provider,
            profile_ref=origin.profile_ref,
            character_profile_ref=origin.character_profile_ref,
            provenance_ref=provenance,
            tokens=origin.tokens,
            created_at=now(),
        )
        self.w.snapshot(db, snapshot, segment.source_text)
        if current is None:
            key_name = f'source_tokens:{segment.segment_id}'
            _, version = self.r.setting(db, segment.text_version_id, key_name, None)
            self.r.save_setting(
                db, segment.text_version_id, key_name, {'snapshot_id': snapshot.token_snapshot_id}, version
            )
        self.w.audit(
            db,
            segment.text_version_id,
            'source.tokens.created',
            {
                'snapshot_id': snapshot.token_snapshot_id,
                'segment_id': segment.segment_id,
                'provider': origin.provider,
                'carried_from_snapshot_id': origin_id,
            },
        )
        ctx['tokens'][key] = snapshot
        return snapshot

    def _provenance(self, ctx, record_id, record_ref, origin, binding):
        return {
            'schema_version': 1,
            'kind': 'memory_reuse',
            'mode': 'carry_forward',
            'memory_record_id': record_id,
            'memory_record_ref': record_ref,
            'origin': origin,
            'binding': binding,
            'lineage_ref': ctx['lineage_ref'],
            'relation': 'unchanged',
            'checks': UNTOUCHED if ctx['change'] else CHECKS,
            'operation_id': ctx['operation_id'],
            'actor': ctx['actor'],
            'created_at': now(),
        }

    def _check_revision(self, db, ctx, head):
        """Revalidate an accepted revision's issues and marks before anything is written."""
        origin = PairRevision.model_validate(head)
        source = self.w.load_snapshot(
            db, origin.source_token_snapshot_id, origin.text_version_id, origin.segment_id, 'source'
        )
        tokens = target_tokens(origin.target_text, ctx['child'].target_language, self.w.character(db))
        owned = {token.token_id for token in source.tokens if token.kind != 'whitespace'}
        if any(not set(issue.source_token_ids) <= owned for issue in origin.translation_issues):
            fail(
                'ALIGNMENT_REFERENCE_INVALID',
                'A carried translation issue references an unavailable source token.',
            )
        marks = [Mark.model_validate(mark) for mark in self.s.editor.retained_marks(db, head)]
        self.s.editor.validate_marks(origin.target_text, marks)
        return origin, tokens, marks

    def _first(self, db, pair):
        """The revision a passage's reviews are kept with: this one, or the one it goes on from through any
        number of splits and merges of other passages, until one was reviewed anew."""
        while pair.origin == 'memory_reuse':
            made = self.r.document(db, pair.change_record_ref)
            provenance = self.r.document(db, made['lineage_ref'])
            if (
                not provenance.get('change')
                or db.execute(
                    """SELECT 1 FROM events ev JOIN artifacts ea ON ea.hash=ev.artifact_ref
                    JOIN records rr ON rr.id=json_extract(ea.content,'$.review_event_id')
                    JOIN artifacts ar ON ar.hash=rr.artifact_ref
                    WHERE ev.entity_id=? AND ev.kind='review.created'
                    AND json_extract(ar.content,'$.reused_from_review_id') IS NULL
                    AND json_extract(ar.content,'$.continues_review_id') IS NULL LIMIT 1""",
                    (pair.pair_revision_id,),
                ).fetchone()
            ):
                break
            pair = self.r.load(db, provenance['memory_record_id'], PairRevision, 'pair_revision')
        return pair

    def _carry_revision(self, db, ctx, segment, checked):
        origin, tokens, marks = checked
        # An untouched passage goes on from the revision it had, made when and by whom it was made.
        child, continues = ctx['child'], ctx['events'].get(('pair', origin.pair_revision_id))
        first = not ctx['change']
        kept = origin if first else self._first(db, origin)
        snapshot = self.source_tokens(
            db, ctx, segment, origin.source_token_snapshot_id, origin.text_version_id, origin.segment_id
        )
        ready = db.execute(
            'SELECT revision FROM ready WHERE edition_id=? AND segment_id=? AND ready=1',
            (origin.translation_edition_id, origin.segment_id),
        ).fetchone()
        provenance = self._provenance(
            ctx,
            kept.pair_revision_id,
            self.r.reference(db, kept.pair_revision_id),
            {
                'kind': 'pair_revision',
                'translation_edition_id': kept.translation_edition_id,
                'text_version_id': kept.text_version_id,
                'segment_id': kept.segment_id,
                'revision': kept.revision,
                'pair_revision_id': kept.pair_revision_id,
                'origin': kept.origin,
                'policy_snapshot_ref': kept.policy_snapshot_ref,
                'source_token_snapshot_id': kept.source_token_snapshot_id,
                'target_token_snapshot_id': kept.target_token_snapshot_id,
                # Recorded as history only: this is never approval of the new binding.
                'human_ready_revision': ready[0] if ready and ready[0] == origin.revision else None,
            },
            {
                'translation_edition_id': child.translation_edition_id,
                'text_version_id': child.text_version_id,
                'segment_id': segment.segment_id,
                'manifest_hash': ctx['manifest_ref'],
                'source_sha256': segment.source_sha256,
                'source_token_snapshot_id': snapshot.token_snapshot_id,
                'policy_snapshot_ref': origin.policy_snapshot_ref,
                'effective_policy_ref': ctx['policy_ref'],
            },
        )
        if not first:
            provenance.update(change=ctx['change'], continues=origin.pair_revision_id)
        provenance['policy_current'] = ctx['head_current']
        provenance['carried'] = {
            'marks': len(marks),
            'translation_issues': len(origin.translation_issues),
        }
        provenance_ref = self.r.artifact(db, provenance)
        target = TokenSnapshot(
            token_snapshot_id=identity('tokens_'),
            text_version_id=child.text_version_id,
            manifest_hash=ctx['manifest_ref'],
            segment_id=segment.segment_id,
            text_sha256=digest(origin.target_text),
            side='target',
            language=child.target_language,
            provider='unicode',
            profile_ref=self.w.target_profile(db, child.target_language),
            character_profile_ref=self.w.character_ref,
            provenance_ref=provenance_ref,
            tokens=tokens,
            created_at=now(),
        )
        self.w.snapshot(db, target, origin.target_text)
        change = ChangeRecord(
            change_id=identity('change_'),
            idempotency_key=ctx['operation_id'],
            # Whoever made the wording, not whoever split or merged the passages around it.
            actor=ctx['actor'] if first else self._made_by(db, origin),
            kind='memory_reuse',
            before_ref=None,
            after_ref=provenance_ref,
            lineage_ref=provenance_ref,
            expected_parent_revision=0 if first else origin.parent_revision,
            expected_draft_sequence=0,
            created_at=now(),
        )
        change_ref = self.r.record(db, change.change_id, 'change', change)
        validation = ValidationRecord(
            validation_record_id=identity('validation_'),
            candidate_ref=provenance_ref,
            operation_id=ctx['operation_id'],
            validator_profile_ref=self.w.validator_ref,
            dependency_refs=[
                ctx['manifest_ref'],
                self.r.reference(db, snapshot.token_snapshot_id),
                self.r.reference(db, target.token_snapshot_id),
                origin.policy_snapshot_ref,
                ctx['policy_ref'],
                provenance['memory_record_ref'],
            ],
            result='pass',
            diagnostics=[],
            created_at=now(),
        )
        self.r.record(db, validation.validation_record_id, 'validation', validation)
        pair = PairRevision(
            pair_revision_id=identity('pair_'),
            project_id=child.project_id,
            translation_edition_id=child.translation_edition_id,
            target_language=child.target_language,
            source_edition_id=child.source_edition_id,
            text_version_id=child.text_version_id,
            segment_id=segment.segment_id,
            manifest_hash=ctx['manifest_ref'],
            source_sha256=segment.source_sha256,
            revision=1 if first else origin.revision,
            parent_revision=0 if first else origin.parent_revision,
            origin='memory_reuse',
            change_record_ref=change_ref,
            request_id=None,
            attempt_id=None,
            source_token_snapshot_id=snapshot.token_snapshot_id,
            target_token_snapshot_id=target.token_snapshot_id,
            target_text=origin.target_text,
            alignment=[],
            translation_issues=origin.translation_issues,
            translation_options=origin.translation_options,
            policy_snapshot_ref=origin.policy_snapshot_ref,
            validation_record_id=validation.validation_record_id,
            created_at=now() if first else origin.created_at,
        )
        self.s.translations.append_pair(db, pair, continues=continues)
        if marks:
            self.r.record(
                db,
                pair.pair_revision_id + '_marks',
                'target_marks',
                {
                    'schema_version': 1,
                    'pair_revision_id': pair.pair_revision_id,
                    'marks': [m.model_dump() for m in marks],
                },
            )
        return pair

    def _saved_before(self, db, plan):
        """Whether a passage's draft is older than its accepted revision."""
        first = db.execute(
            'SELECT id FROM records WHERE id IN (?,?) ORDER BY rowid LIMIT 1',
            (plan['draft'][0], plan['head']['pair_revision_id']),
        ).fetchone()
        return first[0] == plan['draft'][0]

    def _made_by(self, db, revision):
        made = self.r.document(db, revision.change_record_ref)
        if revision.origin == 'accepted_suggestion' and made.get('lineage_ref'):
            made = self.r.document(db, made['lineage_ref'])
        return made.get('actor') or editor_actor()

    def _check_draft(self, db, ctx, draft):
        """A working draft keeps its words and marks, and its Tibetan word grouping when that still loads."""
        marks = [Mark.model_validate(mark) for mark in draft['marks']]
        self.s.editor.validate_marks(draft['text'], marks)
        source = None
        if draft['source_token_snapshot_id']:
            try:
                source = self.w.load_snapshot(
                    db,
                    draft['source_token_snapshot_id'],
                    draft['text_version_id'],
                    draft['segment_id'],
                    'source',
                )
            except KanavaError:
                source = None
        return marks, source

    def _carry_draft(self, db, ctx, segment, draft_id, draft, checked, base):
        child, first = ctx['child'], not ctx['change']
        text = draft['text']
        marks, source = checked
        snapshot_id = None
        if source is not None:
            snapshot_id = self.source_tokens(
                db, ctx, segment, source.token_snapshot_id, draft['text_version_id'], draft['segment_id']
            ).token_snapshot_id
        provenance = self._provenance(
            ctx,
            draft_id,
            self.r.reference(db, draft_id),
            {
                'kind': 'draft',
                'translation_edition_id': draft['translation_edition_id'],
                'text_version_id': draft['text_version_id'],
                'segment_id': draft['segment_id'],
                'sequence': draft['sequence'],
                'base_revision': draft['base_revision'],
                'origin': draft['origin'],
                'policy_snapshot_ref': draft.get('policy_snapshot_ref'),
                'source_token_snapshot_id': draft['source_token_snapshot_id'],
            },
            {
                'translation_edition_id': child.translation_edition_id,
                'text_version_id': child.text_version_id,
                'segment_id': segment.segment_id,
                'manifest_hash': ctx['manifest_ref'],
                'source_sha256': segment.source_sha256,
                'source_token_snapshot_id': snapshot_id,
                'policy_snapshot_ref': draft['policy_snapshot_ref'],
                'effective_policy_ref': ctx['policy_ref'],
                'base_revision': base,
            },
        )
        provenance['policy_current'] = ctx['draft_current']
        provenance['carried'] = {'marks': len(marks)}
        if not first:
            # Someone's draft goes on being theirs. A suggestion they took belongs to the earlier passage.
            made = self.r.document(db, draft['provenance_ref']) if draft['provenance_ref'] else {}
            provenance.update(
                change=ctx['change'], continues=draft_id, actor=made.get('actor') or ctx['actor']
            )
        kept = not first and draft['origin'] in {'human', 'agent', 'ai_annotation'}
        record = Draft(
            project_id=child.project_id,
            translation_edition_id=child.translation_edition_id,
            text_version_id=child.text_version_id,
            segment_id=segment.segment_id,
            client_id='memory-carry-forward' if first else draft['client_id'],
            sequence=1 if first else draft['sequence'],
            base_revision=base,
            text=text,
            text_sha256=digest(text),
            source_token_snapshot_id=snapshot_id,
            alignment=[],
            alignment_valid=True,
            diagnostics=[],
            marks=marks,
            origin=draft['origin'] if kept else 'memory_reuse',
            provenance_ref=self.r.artifact(db, provenance),
            updated_at=now() if first else draft['updated_at'],
            policy_snapshot_ref=draft['policy_snapshot_ref'],
        )
        # Native persistence without draft callbacks: a carried draft queues no review work.
        record_id = self.s.editor.write_draft_in(db, record)
        saved = {
            'segment_id': segment.segment_id,
            'sequence': record.sequence,
            'client_id': record.client_id,
            'action': 'carry_forward',
        }
        if continues := ctx['events'].get(
            ('draft', draft['translation_edition_id'], draft['segment_id'], draft['sequence'])
        ):
            self.r.continue_event(db, child.translation_edition_id, continues, saved)
        else:
            self.w.audit(db, child.translation_edition_id, 'draft.saved', saved)
        return record_id

    def _retain_wording(self, db, ctx, parent_id, segment, entry, wording):
        """Keep the working target text where a boundary change needs a fresh review or mapping."""
        child, sid = ctx['child'], segment.segment_id
        # What someone wrote since goes over a passage an undo brought back, as its next draft.
        restored = entry['relation'] == 'restored'
        text, marks, origins, placed = '', [], [], []
        for parent_segment, head, draft_id, draft, dirty in wording:
            if (
                entry['pair_revision_id']
                and not restored
                and (not draft or (draft['text'] == head['target_text'] and not dirty))
            ):
                continue  # The accepted version is already present, and there is no differing working text.
            if draft is not None:
                value, spans, record_id = draft['text'], draft['marks'], draft_id
            else:
                value, spans, record_id = (
                    head['target_text'],
                    self.s.editor.retained_marks(db, head),
                    head['pair_revision_id'],
                )
            start, end = 0, len(value)
            if parts := ctx['parts'].get(parent_segment):
                # This passage is one part of the one that was split: its share of the wording, trimmed.
                start, end = divided(value, [size for _, size in parts])[
                    next(place for place, (part, _) in enumerate(parts) if part == sid)
                ]
                share = value[start:end]
                start, end = end - len(share.lstrip()), start + len(share.rstrip())
                if start >= end:
                    continue
                value = value[start:end]
            if text and value and not (text[-1].isspace() or value[0].isspace()):
                text += ' '
            offset = len(text)
            marks.extend(
                Mark.model_validate(
                    span
                    | {
                        'start': max(span['start'], start) - start + offset,
                        'end': min(span['end'], end) - start + offset,
                    }
                )
                for span in spans
                if span['start'] < end and span['end'] > start
            )
            text += value
            placed.append(
                {
                    'parent_segment_id': parent_segment,
                    'start': start,
                    'end': end,
                    'segment_id': sid,
                    'offset': offset,
                }
            )
            origins.append(
                {
                    'kind': 'draft' if draft is not None else 'pair_revision',
                    'translation_edition_id': parent_id,
                    'text_version_id': (draft or head)['text_version_id'],
                    'policy_snapshot_ref': (draft or head).get('policy_snapshot_ref'),
                    'segment_id': parent_segment,
                    'record_id': record_id,
                    'record_ref': self.r.reference(db, record_id),
                }
            )
        if not origins or (not text.strip() and (restored or not entry['pair_revision_id'])):
            return
        provenance = self._provenance(
            ctx,
            origins[0]['record_id'],
            origins[0]['record_ref'],
            origins[0],
            {
                'translation_edition_id': child.translation_edition_id,
                'text_version_id': child.text_version_id,
                'segment_id': sid,
                'source_sha256': segment.source_sha256,
                'manifest_hash': ctx['manifest_ref'],
            },
        )
        provenance.update(
            mode='retain_wording',
            relation=entry['relation'],
            origins=origins,
            checks=[],
            policy_current=False,
        )
        draft = self.w.draft(db, child.translation_edition_id, sid)
        self.s.editor.save_in(
            db,
            child.translation_edition_id,
            sid,
            DraftSave(
                operation_id=ctx['operation_id'],
                client_id='passage-' + ctx['change'],
                expected_sequence=draft['sequence'] if draft else 0,
                expected_parent_revision=self._revision(db, child.translation_edition_id, sid),
                text=text,
                marks=marks,
                origin='memory_reuse',
                provenance_ref=self.r.artifact(db, provenance),
            ),
        )
        draft_id, _ = self._draft(db, child.translation_edition_id, sid)
        entry.update(outcome='carried', draft_record_id=draft_id)
        if not entry['pair_revision_id']:
            entry['policy_current'] = False
        entry['carried_from'].extend(origin['record_id'] for origin in origins)
        entry['wording'] = placed

    def _revision(self, db, edition_id, segment_id):
        head = self.w.head(db, edition_id, segment_id)
        return head['revision'] if head else 0

    def _events(self, db, edition_id):
        """The event of each accepted revision and saved draft of an edition: who made it, and when."""
        found = {}
        for row in db.execute(
            """SELECT e.event_id,e.kind,e.artifact_ref,e.created_at,a.content FROM events e
            JOIN artifacts a ON a.hash=e.artifact_ref
            WHERE e.entity_id=? AND e.kind IN ('translation.accepted','draft.saved') ORDER BY e.sequence""",
            (edition_id,),
        ):
            data = json.loads(row['content'])
            found[
                ('pair', data['pair_revision_id'])
                if row['kind'] == 'translation.accepted'
                else ('draft', edition_id, data['segment_id'], data['sequence'])
            ] = row
        return found

    def apply(self, db, parent_id, child_id, lineage_ref, operation_id, *, change=None, restored=None):
        """Carry eligible English into a child edition inside the caller's transaction and retain the report.
        `change` is 'split' or 'merge' where that is all the checkpoint did, or 'undo' where it took one back.
        `restored` then names the edition that has the passages it brings back (`edition_id`), their numbers
        now and there (`passages`), and the edition the change it takes back made (`left_id`)."""
        parent, child = self.w.edition(db, parent_id), self.w.edition(db, child_id)
        lineage = self.r.document(db, lineage_ref)
        if (
            child.parent_edition_id != parent.translation_edition_id
            or child.project_id != parent.project_id
            or (lineage['parent_text_version_id'], lineage['child_text_version_id'])
            != (parent.text_version_id, child.text_version_id)
        ):
            fail(
                'TARGET_MISMATCH',
                'Translation memory carries forward only from the parent edition of this source checkpoint.',
            )
        previous = self._report(db, child_id)
        prior = previous[1] if previous else {}
        if previous and previous[0].get('change'):
            # What a split or a merge did is complete. Carrying again would add nothing.
            return {
                'translation_edition_id': child_id,
                'parent_edition_id': parent_id,
                'report_ref': previous[2],
                **previous[0]['counts'],
            }
        after, manifest_ref = self.w.manifest(db, child.text_version_id)
        ctx = {
            'child': child,
            'lineage_ref': lineage_ref,
            'operation_id': operation_id,
            'manifest_ref': manifest_ref,
            'policy_ref': self.s.policies.pin(db, child),
            'tokens': {},
            'actor': editor_actor(),
            'change': change,
            'events': {
                key: event
                for edition_id in (
                    [parent_id, *([restored['edition_id']] if restored else [])] if change else ()
                )
                for key, event in self._events(db, edition_id).items()
            },
            # The parts each split passage became, with the size of their Tibetan.
            'parts': {
                entry['parent_segment_ids'][0]: [
                    (part, letters(after.segments[part - 1].source_text))
                    for part in entry['child_segment_ids']
                ]
                for entry in lineage['entries']
                if change and entry['relation'] == 'split'
            },
        }
        entries, counts = [], Counter()
        plans = self._plan(db, parent, child, lineage, change=change, restored=restored, events=ctx['events'])
        for plan, segment in zip(plans, after.segments, strict=True):
            sid = segment.segment_id
            entry = {
                'segment_id': sid,
                'outcome': 'translate',
                'reason': plan['reason'] or 'unchanged',
                'relation': plan['relation'],
                'parent_segment_ids': plan['parent_segment_ids'],
                'candidates': plan['candidates'],
                'carried_from': [],
                'pair_revision_id': None,
                'draft_record_id': None,
                'policy_current': None,
            }
            if 'restored_from' in plan:
                entry['restored_from'] = plan['restored_from']
            if change and plan['relation'] in {'unchanged', 'restored'}:
                # Where its English was last decided about, however many times it is numbered again.
                earlier = plan.get('restored_from') or [parent_id, plan['parent_segment_ids'][0]]
                decided = self.entries(db, earlier[0]).get(earlier[1])
                if decided:
                    entry['settled'] = decided.get('settled') or earlier
            if prior.get(sid, {}).get('outcome') == 'carried':
                entry = prior[sid]  # A retry or resumed run never carries the same passage twice.
            elif self.w.head(db, child_id, sid) or self._draft(db, child_id, sid)[0]:
                # Never overwrite destination work. Native translation treats it like any passage holding a
                # draft.
                entry.update(outcome='kept', reason='destination_edited')
            elif plan['reason'] is None:
                # Every check precedes the first write, so a passage is carried completely or not at all.
                head_check = draft_check = None
                # An undo brings back exactly what was there, or changes nothing.
                unproven = () if plan['relation'] == 'restored' else KanavaError
                if plan['carry_head']:
                    with suppress(unproven):
                        head_check = self._check_revision(db, ctx, plan['head'])
                if plan['carry_draft']:
                    with suppress(unproven):
                        draft_check = self._check_draft(db, ctx, plan['draft'][1])
                ctx['head_current'], ctx['draft_current'] = plan['head_current'], plan['draft_current']
                kinds = ['head'] * bool(head_check) + ['draft'] * bool(draft_check)
                if change and len(kinds) == 2 and self._saved_before(db, plan):
                    kinds.reverse()  # History lists what goes on in the order it was made.
                for kind in kinds:
                    if kind == 'head':
                        entry['pair_revision_id'] = self._carry_revision(
                            db, ctx, segment, head_check
                        ).pair_revision_id
                    else:
                        draft_id, draft = plan['draft']
                        base = 0 if not head_check else plan['head']['revision'] if change else 1
                        entry['draft_record_id'] = self._carry_draft(
                            db,
                            ctx,
                            segment,
                            draft_id,
                            draft,
                            draft_check,
                            min(draft['base_revision'], base) if change else base,
                        )
                if head_check:
                    entry['carried_from'].append(plan['head']['pair_revision_id'])
                if draft_check:
                    entry['carried_from'].append(plan['draft'][0])
                if head_check or draft_check:
                    # The passage shows its accepted text when one was carried, otherwise the working draft.
                    entry.update(
                        outcome='carried',
                        policy_current=None
                        if change
                        else plan['head_current']
                        if head_check
                        else plan['draft_current'],
                    )
                else:
                    entry['reason'] = 'mapping_unverified'
            if (
                plan['wording']
                and entry['outcome'] != 'kept'
                and (not entry['draft_record_id'] or plan['relation'] == 'restored')
            ):
                self._retain_wording(db, ctx, parent_id, segment, entry, plan['wording'])
            counts[entry['outcome']] += 1
            counts['revisions'] += int(bool(entry['pair_revision_id']))
            counts['drafts'] += int(bool(entry['draft_record_id']))
            counts['policy_outdated'] += int(
                entry['outcome'] == 'carried' and entry.get('policy_current') is False
            )
            counts['suggested'] += int(
                any(candidate not in entry['carried_from'] for candidate in entry['candidates'])
            )
            entries.append(entry)
        summary = {
            'carried': counts['carried'],
            'translate': counts['translate'],
            'kept': counts['kept'],
            'revisions': counts['revisions'],
            'drafts': counts['drafts'],
            'suggested': counts['suggested'],
            'policy_outdated': counts['policy_outdated'],
        }
        report = {
            'schema_version': 1,
            'kind': 'memory_carry_forward',
            'translation_edition_id': child_id,
            'parent_edition_id': parent_id,
            'parent_text_version_id': parent.text_version_id,
            'text_version_id': child.text_version_id,
            'lineage_ref': lineage_ref,
            'policy_snapshot_ref': ctx['policy_ref'],
            'operation_id': operation_id,
            **({'change': change} if change else {}),
            'actor': ctx['actor'],
            'created_at': now(),
            'counts': summary,
            'entries': entries,
        }
        report_ref = self.r.artifact(db, report)
        self.r.save_setting(
            db,
            child_id,
            SETTING,
            {'report_ref': report_ref, 'operation_id': operation_id},
            previous[3] if previous else 0,
        )
        self.w.audit(
            db,
            child_id,
            'memory.carried_forward',
            {
                'report_ref': report_ref,
                'parent_edition_id': parent_id,
                'lineage_ref': lineage_ref,
                'operation_id': operation_id,
                **summary,
            },
        )
        return {
            'translation_edition_id': child_id,
            'parent_edition_id': parent_id,
            'report_ref': report_ref,
            **summary,
        }

    def entries(self, db, edition_id):
        """What became of each passage of an edition at its checkpoint, by passage."""
        found = self._report(db, edition_id)
        return found[1] if found else {}

    def run(self, edition_id, request: MemoryCarryForward):
        """
        Carry (or resume carrying) eligible English into an existing child edition. Idempotent per operation.
        """
        payload = {'edition_id': edition_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            child = self.w.edition(db, edition_id)
            lineage, _ = self.r.setting(db, child.text_version_id, 'source_lineage', None)
            if child.archived or not child.parent_edition_id or not lineage:
                fail(
                    'CARRY_UNAVAILABLE', 'This edition has no parent edition across a source checkpoint.', 409
                )
            result = self.apply(
                db, child.parent_edition_id, edition_id, lineage['lineage_ref'], request.operation_id
            )
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    # Passage view and suggestions ---------------------------------------------------------------------------

    def _carried_record(self, db, record_id, current, segment, destination, matchers):
        value = self.r.load(db, record_id)
        provenance_ref = value.get('provenance_ref')
        if 'pair_revision_id' in value:
            provenance_ref = self.r.document(db, value['change_record_ref'])['lineage_ref']
        provenance = self.r.document(db, provenance_ref)
        origin = provenance['origin']
        edition = self.w.edition(db, origin['translation_edition_id'])
        # Whether the carried English matches the edition's glossary and guidelines as they are now: a later
        # edit to them makes it outdated, whatever the checkpoint found. The checkpoint's own finding stays as
        # history.
        policy_current = provenance.get('mode') != 'retain_wording' and self._equivalent(
            db, value.get('policy_snapshot_ref'), destination, segment.source_text, matchers
        )
        return {
            'record_id': record_id,
            'current': current,
            'provenance_ref': provenance_ref,
            'origin': {**origin, 'record_id': provenance['memory_record_id'], 'edition_name': edition.name},
            'binding': provenance['binding'],
            'checks': provenance['checks'],
            'carried': provenance.get('carried', {}),
            'policy_current': policy_current,
            'policy_current_when_carried': provenance.get('policy_current'),
            'actor': provenance['actor'],
            'created_at': provenance['created_at'],
        }

    def _suggestion(self, db, record_id, segment, destination, matchers, current_text):
        row = db.execute('SELECT kind FROM records WHERE id=?', (record_id,)).fetchone()
        value = self.r.load(db, record_id)
        text = value['target_text'] if row[0] == 'pair_revision' else value['text']
        origin_segment = self.w.segment(db, value['text_version_id'], value['segment_id'])
        edition = self.w.edition(db, value['translation_edition_id'])
        return {
            'record_id': record_id,
            'record_ref': self.r.reference(db, record_id),
            'kind': row[0],
            'target_text': text,
            'translation_edition_id': edition.translation_edition_id,
            'edition_name': edition.name,
            'text_version_id': value['text_version_id'],
            'segment_id': value['segment_id'],
            'revision': value.get('revision'),
            'draft_sequence': value.get('sequence'),
            'origin': value.get('origin'),
            'source_text': origin_segment.source_text,
            'same_source': origin_segment.source_text == segment.source_text,
            'compatible_policy': self._equivalent(
                db, value.get('policy_snapshot_ref'), destination, segment.source_text, matchers
            ),
            'current': text == current_text,
        }

    def before(self, db, edition_id, segment_id):
        """Where a passage was before others were split or merged: the edition, and its number there. None
        where this edition holds the passage from its beginning."""
        for first, last, earlier_id, moved in self._continuing(db, edition_id):
            if first <= segment_id <= last:
                return earlier_id, segment_id - moved
        return None

    def _continuing(self, db, edition_id):
        """The runs of passages that were in an earlier edition: the first and the last number of each, the
        edition, and how far the numbers moved. A few for each split or merge, so all of them are kept."""
        value, _ = self.r.setting(db, edition_id, SETTING, None)
        if not value:
            return []
        with self._lock:
            if (runs := self._runs.get(value['report_ref'])) is not None:
                self._runs.move_to_end(value['report_ref'])
                return runs
        report, entries, ref, _ = self._report(db, edition_id)
        runs = []
        for number, entry in sorted(entries.items()) if report.get('change') else []:
            if entry['relation'] == 'restored':
                earlier_id, earlier = entry['restored_from']
            elif entry['relation'] == 'unchanged':
                earlier_id, earlier = report['parent_edition_id'], entry['parent_segment_ids'][0]
            else:
                continue
            if runs and runs[-1][1:] == [number - 1, earlier_id, number - earlier]:
                runs[-1][1] = number
            else:
                runs.append([number, number, earlier_id, number - earlier])
        with self._lock:
            self._runs[ref] = runs
            while len(self._runs) > 2048:
                self._runs.popitem(last=False)
        return runs

    def continued(self, db, edition_id):
        """Every passage of an edition that was in an earlier one: its number, that edition, its number
        there."""
        return [
            (number, earlier_id, number - moved)
            for first, last, earlier_id, moved in self._continuing(db, edition_id)
            for number in range(first, last + 1)
        ]

    def trail(self, db, edition_id, segment_id):
        """A passage where it is and everywhere it was before others were split or merged, the latest first:
        each an edition and a number."""
        found = [(edition_id, segment_id)]
        while earlier := self.before(db, *found[-1]):
            found.append(earlier)
        return found

    def _settled(self, db, edition_id, segment_id):
        """The report that decided about a passage's English, and the passage's entry: splitting or merging
        others since then only numbered it again."""
        found = self._report(db, edition_id)
        if entry := found and found[1].get(segment_id):
            if 'settled' in entry:
                return self._settled(db, *entry['settled'])
            if not self.before(db, edition_id, segment_id):
                return found[0], entry, found[2]
        return None, None, None

    def passage(self, db, edition, segment, head, draft):
        """Memory provenance and suggestions for one passage, as the workbench and CLI show them."""
        report, entry, report_ref = self._settled(db, edition.translation_edition_id, segment.segment_id)
        if not entry:
            return None
        parent = self.w.edition(db, report['parent_edition_id'])
        destination, matchers = self.s.memory.compile_policy(self.s.policies.effective(db, edition)), {}
        carried = {'revision': None, 'draft': None}
        for kind, record_id, working, number in (
            ('revision', entry.get('pair_revision_id'), head, 'revision'),
            ('draft', entry.get('draft_record_id'), draft, 'sequence'),
        ):
            if record_id:
                # A passage keeps its numbers when others are split or merged, so they tell whether it moved
                # on.
                current = bool(working and working[number] == self.r.load(db, record_id)[number])
                carried[kind] = self._carried_record(db, record_id, current, segment, destination, matchers)
        sources = set(entry['carried_from'])
        current_text = draft['text'] if draft else head['target_text'] if head else ''
        suggestions = [
            self._suggestion(db, record_id, segment, destination, matchers, current_text)
            for record_id in entry['candidates']
            if record_id not in sources
        ]
        return {
            'outcome': entry['outcome'],
            'reason': entry['reason'],
            'relation': entry['relation'],
            'parent_segment_ids': entry['parent_segment_ids'],
            'report_ref': report_ref,
            # The passage was itself split or merged in Translate, or brought back by undoing that.
            **({'change': report['change']} if report.get('change') else {}),
            'parent': {
                'translation_edition_id': parent.translation_edition_id,
                'name': parent.name,
                'text_version_id': parent.text_version_id,
            },
            'carried': carried,
            'suggestions': suggestions,
        }

    def use(self, edition_id, segment_id, request: MemoryReuse):
        """Apply one offered suggestion through native memory reuse; its draft guards protect newer work."""
        with self.r.connection() as db:
            # A retry of an operation already applied gets its answer from native reuse, even once a later
            # report no longer offers the wording.
            retried = db.execute(
                'SELECT 1 FROM operations WHERE idempotency_key=?', (request.operation_id,)
            ).fetchone()
            _, entry, _ = (None, None, None) if retried else self._settled(db, edition_id, segment_id)
            # Offered means what the passage view offers: a candidate that was not itself carried here.
            if not retried and (
                not entry
                or request.record_id not in entry['candidates']
                or request.record_id in entry['carried_from']
            ):
                fail(
                    'MEMORY_SUGGESTION_MISSING',
                    'That wording is not a translation memory suggestion for this passage.',
                    404,
                )
        return self.s.memory.reuse(edition_id, segment_id, request)
