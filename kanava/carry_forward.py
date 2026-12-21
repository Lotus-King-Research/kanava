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
* the same target language, edition name and purpose, and the same Golden Edition witness evidence.

A checkpoint never launders policy currentness: a carried record keeps the policy snapshot it was made
under, so English that was already outdated against the current instructions stays visibly outdated (and its
review stale) in the new edition, exactly as in the parent, while English is never carried into a binding
whose instructions differ from both.

An accepted revision is carried with its marks, translation issues and a rebound, revalidated alignment;
a differing working draft (for example a completed work's imported English) is carried as a draft. Every
carried record keeps explicit memory provenance: the origin record and revision and the new binding. Human
Ready is never carried. Changed or unproven passages follow the normal workflow, and the earlier English is
offered as an explicit suggestion. Review currentness is evaluated under the new binding by the pipeline.
"""

from __future__ import annotations

from collections import Counter, OrderedDict
from threading import RLock

from .contracts import (
    AlignmentGroup,
    ChangeRecord,
    Diagnostic,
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
from .integrity import digest, target_tokens, validate_alignment
from .storage import editor_actor, identity, now
from .word_matching import validate_accepted_alignment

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
    'edition_purpose',
    'source_evidence',
    'mapping_revalidated',
]


class CarryForward:
    def __init__(self, services):
        self.s, self.w, self.r = services, services.workspace, services.workspace.repo
        self._reports, self._lock = OrderedDict(), RLock()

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
                or not draft['alignment_valid']
                or draft['source_token_snapshot_id'] != head['source_token_snapshot_id']
                or draft['alignment'] != head['alignment']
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

    def _plan(self, db, parent, child, lineage, *, preserve_wording=False):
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
        same_purpose = (child.name, child.purpose) == (parent.name, parent.purpose)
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
            for pid in plan['parent_segment_ids']:
                head = self.w.head(db, parent.translation_edition_id, pid)
                draft_id, draft = self._draft(db, parent.translation_edition_id, pid)
                dirty = self._dirty(db, head, draft)
                if head:
                    plan['candidates'].append(head['pair_revision_id'])
                if dirty:
                    plan['candidates'].append(draft_id)
                if preserve_wording and (head or draft):
                    plan['wording'].append((pid, head, draft_id, draft, dirty))
                if len(plan['parent_segment_ids']) == 1:
                    plan['head'], plan['draft'] = head, (draft_id, draft) if dirty else None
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
                elif not same_purpose:
                    reason = 'purpose_changed'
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

    # Carrying -----------------------------------------------------------------------------------------------

    def _source_tokens(self, db, ctx, segment, origin_id, origin_version, origin_segment):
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
            'checks': CHECKS,
            'operation_id': ctx['operation_id'],
            'actor': ctx['actor'],
            'created_at': now(),
        }

    def _check_revision(self, db, ctx, head):
        """Revalidate an accepted revision's mapping, issues and marks before anything is written."""
        origin = PairRevision.model_validate(head)
        source = self.w.load_snapshot(
            db, origin.source_token_snapshot_id, origin.text_version_id, origin.segment_id, 'source'
        )
        tokens = target_tokens(origin.target_text, ctx['child'].target_language, self.w.character(db))
        notices = validate_accepted_alignment(db, origin, source.tokens, tokens, self.w.phonetic_profiles)
        owned = {token.token_id for token in source.tokens if token.kind != 'whitespace'}
        if any(not set(issue.source_token_ids) <= owned for issue in origin.translation_issues):
            fail(
                'ALIGNMENT_REFERENCE_INVALID',
                'A carried translation issue references an unavailable source token.',
            )
        marks = [Mark.model_validate(mark) for mark in self.s.editor.retained_marks(db, head)]
        self.s.editor.validate_marks(origin.target_text, marks)
        return origin, tokens, notices, marks

    def _carry_revision(self, db, ctx, segment, checked):
        origin, tokens, notices, marks = checked
        child = ctx['child']
        snapshot = self._source_tokens(
            db, ctx, segment, origin.source_token_snapshot_id, origin.text_version_id, origin.segment_id
        )
        ready = db.execute(
            'SELECT revision FROM ready WHERE edition_id=? AND segment_id=? AND ready=1',
            (origin.translation_edition_id, origin.segment_id),
        ).fetchone()
        provenance = self._provenance(
            ctx,
            origin.pair_revision_id,
            self.r.reference(db, origin.pair_revision_id),
            {
                'kind': 'pair_revision',
                'translation_edition_id': origin.translation_edition_id,
                'text_version_id': origin.text_version_id,
                'segment_id': origin.segment_id,
                'revision': origin.revision,
                'pair_revision_id': origin.pair_revision_id,
                'origin': origin.origin,
                'policy_snapshot_ref': origin.policy_snapshot_ref,
                'source_token_snapshot_id': origin.source_token_snapshot_id,
                'target_token_snapshot_id': origin.target_token_snapshot_id,
                # Recorded as history only: human Ready is never carried as approval of the new binding.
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
        provenance['policy_current'] = ctx['head_current']
        provenance['carried'] = {
            'alignment_groups': len(origin.alignment),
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
            actor=ctx['actor'],
            kind='memory_reuse',
            before_ref=None,
            after_ref=provenance_ref,
            lineage_ref=provenance_ref,
            expected_parent_revision=0,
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
            diagnostics=notices,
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
            revision=1,
            parent_revision=0,
            origin='memory_reuse',
            change_record_ref=change_ref,
            request_id=None,
            attempt_id=None,
            source_token_snapshot_id=snapshot.token_snapshot_id,
            target_token_snapshot_id=target.token_snapshot_id,
            target_text=origin.target_text,
            alignment=origin.alignment,
            translation_issues=origin.translation_issues,
            translation_options=origin.translation_options,
            policy_snapshot_ref=origin.policy_snapshot_ref,
            validation_record_id=validation.validation_record_id,
            created_at=now(),
        )
        self.s.translations.append_pair(db, pair)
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

    def _check_draft(self, db, ctx, draft):
        """A working draft keeps its words and marks; its mapping travels only when it revalidates."""
        marks = [Mark.model_validate(mark) for mark in draft['marks']]
        self.s.editor.validate_marks(draft['text'], marks)
        source, alignment, diagnostics = (
            None,
            None,
            [Diagnostic.model_validate(d) for d in draft['diagnostics']],
        )
        if draft['source_token_snapshot_id']:
            try:
                source = self.w.load_snapshot(
                    db,
                    draft['source_token_snapshot_id'],
                    draft['text_version_id'],
                    draft['segment_id'],
                    'source',
                )
                if draft['alignment'] is not None and draft['alignment_valid']:
                    groups = [AlignmentGroup.model_validate(group) for group in draft['alignment']]
                    tokens = target_tokens(draft['text'], ctx['child'].target_language, self.w.character(db))
                    if groups:
                        diagnostics, alignment = (
                            validate_alignment(source.tokens, tokens, groups, self.w.phonetic_profiles),
                            groups,
                        )
                    else:
                        alignment = []  # Saved while word matching was off: no links to rebind.
            except KanavaError:
                source, alignment = None, None
                diagnostics = [
                    Diagnostic(
                        code='ALIGNMENT_INCOMPLETE',
                        path='alignment',
                        message=(
                            'The earlier alignment could not be carried forward. Align this passage again.'
                        ),
                    )
                ]
        return marks, source, alignment, diagnostics

    def _carry_draft(self, db, ctx, segment, draft_id, draft, checked, base):
        child = ctx['child']
        text = draft['text']
        marks, source, alignment, diagnostics = checked
        snapshot_id = None
        if source is not None:
            snapshot_id = self._source_tokens(
                db, ctx, segment, source.token_snapshot_id, draft['text_version_id'], draft['segment_id']
            ).token_snapshot_id
        valid = alignment is not None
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
        if alignment is None:  # its mapping was not carried, so no mapping was checked again
            provenance['checks'] = [check for check in CHECKS if check != 'mapping_revalidated']
        provenance['carried'] = {'alignment_groups': len(alignment or []), 'marks': len(marks)}
        record = Draft(
            project_id=child.project_id,
            translation_edition_id=child.translation_edition_id,
            text_version_id=child.text_version_id,
            segment_id=segment.segment_id,
            client_id='memory-carry-forward',
            sequence=1,
            base_revision=base,
            text=text,
            text_sha256=digest(text),
            source_token_snapshot_id=snapshot_id,
            alignment=alignment,
            alignment_valid=valid,
            diagnostics=diagnostics,
            marks=marks,
            origin='memory_reuse',
            provenance_ref=self.r.artifact(db, provenance),
            updated_at=now(),
            policy_snapshot_ref=draft['policy_snapshot_ref'],
        )
        # Native persistence without draft callbacks: a carried draft queues no alignment or review work.
        record_id = self.s.editor.write_draft_in(db, record)
        self.w.audit(
            db,
            child.translation_edition_id,
            'draft.saved',
            {
                'segment_id': segment.segment_id,
                'sequence': 1,
                'client_id': record.client_id,
                'action': 'carry_forward',
            },
        )
        return record_id

    def _retain_wording(self, db, ctx, parent_id, segment, entry, wording):
        """Keep the working target text where a boundary change needs a fresh review or mapping."""
        text, marks, origins = '', [], []
        for parent_segment, head, draft_id, draft, dirty in wording:
            if entry['pair_revision_id'] and (
                not draft or (draft['text'] == head['target_text'] and not dirty)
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
            if text and value and not (text[-1].isspace() or value[0].isspace()):
                text += ' '
            offset = len(text)
            marks.extend(
                Mark.model_validate(span | {'start': span['start'] + offset, 'end': span['end'] + offset})
                for span in spans
            )
            text += value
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
        if not origins or (not text.strip() and not entry['pair_revision_id']):
            return
        child, sid = ctx['child'], segment.segment_id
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
        self.s.editor.save_in(
            db,
            child.translation_edition_id,
            sid,
            DraftSave(
                operation_id=ctx['operation_id'],
                client_id='passage-merge',
                expected_sequence=0,
                expected_parent_revision=int(bool(entry['pair_revision_id'])),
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

    def apply(self, db, parent_id, child_id, lineage_ref, operation_id, *, preserve_wording=False):
        """
        Carry eligible English into a child edition inside the caller's transaction and retain the report.
        """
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
        after, manifest_ref = self.w.manifest(db, child.text_version_id)
        ctx = {
            'child': child,
            'lineage_ref': lineage_ref,
            'operation_id': operation_id,
            'manifest_ref': manifest_ref,
            'policy_ref': self.s.policies.pin(db, child),
            'tokens': {},
            'actor': editor_actor(),
        }
        entries, counts = [], Counter()
        plans = self._plan(db, parent, child, lineage, preserve_wording=preserve_wording)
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
            if prior.get(sid, {}).get('outcome') == 'carried':
                entry = prior[sid]  # A retry or resumed run never carries the same passage twice.
            elif self.w.head(db, child_id, sid) or self._draft(db, child_id, sid)[0]:
                # Never overwrite destination work. Native translation treats it like any passage holding a
                # draft.
                entry.update(outcome='kept', reason='destination_edited')
            elif plan['reason'] is None:
                # Every check precedes the first write, so a passage is carried completely or not at all.
                head_check = draft_check = None
                if plan['carry_head']:
                    try:
                        head_check = self._check_revision(db, ctx, plan['head'])
                    except KanavaError:
                        pass
                if plan['carry_draft']:
                    try:
                        draft_check = self._check_draft(db, ctx, plan['draft'][1])
                    except KanavaError:
                        pass
                ctx['head_current'], ctx['draft_current'] = plan['head_current'], plan['draft_current']
                if head_check:
                    entry['pair_revision_id'] = self._carry_revision(
                        db, ctx, segment, head_check
                    ).pair_revision_id
                    entry['carried_from'].append(plan['head']['pair_revision_id'])
                if draft_check:
                    draft_id, draft = plan['draft']
                    entry['draft_record_id'] = self._carry_draft(
                        db, ctx, segment, draft_id, draft, draft_check, 1 if entry['pair_revision_id'] else 0
                    )
                    entry['carried_from'].append(draft_id)
                if head_check or draft_check:
                    # The passage shows its accepted text when one was carried, otherwise the working draft.
                    entry.update(
                        outcome='carried',
                        policy_current=plan['head_current'] if head_check else plan['draft_current'],
                    )
                else:
                    entry['reason'] = 'mapping_unverified'
            if plan['wording'] and entry['outcome'] != 'kept' and not entry['draft_record_id']:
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

    def passage(self, db, edition, segment, head, draft):
        """Memory provenance and suggestions for one passage, as the workbench and CLI show them."""
        found = self._report(db, edition.translation_edition_id)
        entry = found[1].get(segment.segment_id) if found else None
        if not entry:
            return None
        report = found[0]
        parent = self.w.edition(db, report['parent_edition_id'])
        draft_row = db.execute(
            'SELECT record_id FROM drafts WHERE edition_id=? AND segment_id=?',
            (edition.translation_edition_id, segment.segment_id),
        ).fetchone()
        destination, matchers = self.s.memory.compile_policy(self.s.policies.effective(db, edition)), {}
        carried = {'revision': None, 'draft': None}
        if entry.get('pair_revision_id'):
            carried['revision'] = self._carried_record(
                db,
                entry['pair_revision_id'],
                bool(head and head['pair_revision_id'] == entry['pair_revision_id']),
                segment,
                destination,
                matchers,
            )
        if entry.get('draft_record_id'):
            carried['draft'] = self._carried_record(
                db,
                entry['draft_record_id'],
                bool(draft_row and draft_row[0] == entry['draft_record_id']),
                segment,
                destination,
                matchers,
            )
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
            'report_ref': found[2],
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
            found = None if retried else self._report(db, edition_id)
            entry = found[1].get(segment_id) if found else None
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
