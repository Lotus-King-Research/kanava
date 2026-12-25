"""Bounded correction cycles on the native worker, pinned to an attributed review."""

import json
import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import partial

from pydantic import ValidationError

from .backfill import next_heads, switch_editions
from .batch_processing import (
    MEMBER_VALIDATION_ERRORS,
    REVIEW_FORMAT_ERRORS,
    BatchProcessing,
    CorrectionBatchResponse,
    ReviewBatchResponse,
    group_members,
)
from .contracts import (
    AnnotationInput,
    AnnotationSave,
    Diagnostic,
    Draft,
    DraftCommit,
    DraftSave,
    ExecutionProfile,
    ExecutionRecord,
    ModelRequest,
    PairRevision,
    PipelineRun,
    Project,
    Reference,
    ReviewResponse,
    RunStep,
    TranslationRequest,
    TranslationResponse,
)
from .errors import KanavaError, fail
from .integrity import digest, json_bytes, strict_text
from .storage import automated_editor, editor_actor, identity, now

MEMBER_STOP_ERRORS = {'FIX_SUPERSEDED', 'FIX_FORMATTING', 'EXECUTION_CANCELLED'}
SPLIT_BATCH_ERRORS = (
    MEMBER_VALIDATION_ERRORS | REVIEW_FORMAT_ERRORS | {'CONTEXT_TOO_LARGE', 'REVIEW_INPUT_TRUNCATED'}
)


@dataclass(frozen=True)
class FixStep:
    run: PipelineRun
    key: str
    schema: type[TranslationResponse] | type[ReviewResponse]
    prepare: Callable
    apply: Callable


# The finished correction of a passage that another split or merge only numbered again (passage_moves.py): the
# job, and the revision it is about now. Setting on the edition, with the passage's number.
CARRIED = 'passage_fix'


class PassageFixes:
    def __init__(self, pipeline):
        self.p = pipeline
        self.s, self.w, self.r = pipeline.s, pipeline.w, pipeline.r

    def _latest_job(self, db, edition_id, segment_id, *, active=False):
        states = "AND state IN ('queued','running','paused','blocked','failed')" if active else ""
        job = db.execute(
            f"""SELECT id, state, error, payload, run_id FROM jobs
            WHERE project_id=(SELECT project_id FROM entities WHERE id=?)
            AND kind='passage_fix' AND json_extract(payload,'$.edition_ids[0]')=?
            AND json_extract(payload,'$.segment_id')=? {states} ORDER BY rowid DESC LIMIT 1""",
            (edition_id, edition_id, segment_id),
        ).fetchone()
        carried = None
        if not job and not active:
            carried, _ = self.r.setting(db, edition_id, f'{CARRIED}:{segment_id}', None)
        if not carried:
            return job
        job = dict(
            db.execute(
                'SELECT id, state, error, payload, run_id FROM jobs WHERE id=?', (carried['job_id'],)
            ).fetchone()
        )
        payload = {**json.loads(job['payload']), 'latest_pair_id': carried['pair_revision_id']}
        return {**job, 'payload': json_bytes(payload).decode()}

    def _base(self, db, edition, segment_id, head, draft, current_policy):
        if not head or edition.archived:
            return None, None
        current, _ = self.p.existing_review(db, PairRevision.model_validate(head), current_policy)
        if not current or current['outcome'] not in {'changes_requested', 'uncertain'}:
            return None, None
        project, _ = self.r.entity(db, edition.project_id, Project, 'project')
        source, _ = self.r.entity(db, edition.source_edition_id, kind='source_edition')
        if project.archived or source.get('archived'):
            return None, 'This text or Tibetan source is archived.'
        if self.s.editor.ready_status_in(
            db, edition, self.w.segment(db, edition.text_version_id, segment_id), head
        )[0]:
            return None, 'This passage has already been marked Ready.'
        if draft and (
            draft['base_revision'] != head['revision']
            or draft['text'] != head['target_text']
            or draft['source_token_snapshot_id'] != head['source_token_snapshot_id']
            or draft['marks'] != self.s.editor.retained_marks(db, head)
        ):
            return None, 'Accept or discard the open draft before asking AI to fix this passage.'
        return current, None

    def status(self, db, edition, segment_id, head, draft, current_policy):
        job = self._latest_job(db, edition.translation_edition_id, segment_id)
        if job and head:
            payload = json.loads(job['payload'])
            if payload.get('latest_pair_id', payload['initial_pair_id']) != head['pair_revision_id']:
                job = None
        review, reason = (
            self._base(db, edition, segment_id, head, draft, current_policy) if head else (None, None)
        )
        error, stage = None, None
        if job:
            if job['error']:
                error = json.loads(job['error']).get('message')
            run = db.execute('SELECT data FROM entities WHERE id=?', (job['run_id'],)).fetchone()
            if run:
                stage = json.loads(run[0])['current_stage']
        return {
            'review_event_id': review['review_event_id'] if review else None,
            'unavailable_reason': reason,
            'job_id': job['id'] if job else None,
            'state': job['state'] if job else None,
            'stage': stage,
            'error': error,
        }

    def _queue(self, db, pair, review, sequence, rounds, automatic):
        last = self._latest_job(db, pair.translation_edition_id, pair.segment_id)
        if automatic and last and last['state'] == 'completed':
            bound = json.loads(last['payload'])
            previous = self.r.load(db, bound['review_event_id'], kind='review')
            prior_run, _ = self.r.entity(db, last['run_id'], PipelineRun, 'pipeline_run')
            if (
                bound.get('latest_pair_id', bound['initial_pair_id']) == pair.pair_revision_id
                and previous.get('policy_snapshot_ref') == review.get('policy_snapshot_ref')
                and prior_run.current_stage != 'fix_stopped'
            ):
                return {'job_id': last['id'], 'state': last['state']}
        active = self._latest_job(db, pair.translation_edition_id, pair.segment_id, active=True)
        if active:
            bound = json.loads(active['payload'])
            if bound.get('latest_pair_id', bound['initial_pair_id']) == pair.pair_revision_id:
                return {'job_id': active['id'], 'state': active['state']}
            db.execute("UPDATE jobs SET state='cancelled',updated_at=? WHERE id=?", (now(), active['id']))
            if db.execute('SELECT 1 FROM entities WHERE id=?', (active['run_id'],)).fetchone():
                old, version = self.r.entity(db, active['run_id'], PipelineRun, 'pipeline_run')
                old.state, old.current_stage, old.updated_at = 'cancelled', 'fix_stopped', now()
                self.r.put_entity(db, old.pipeline_run_id, 'pipeline_run', old, version, old.project_id)
            self.w.audit(
                db, active['id'], 'passage_fix.superseded', {'pair_revision_id': pair.pair_revision_id}
            )
        job_id = identity('fix_job_')
        payload = {
            'source_edition_id': pair.source_edition_id,
            'text_version_id': pair.text_version_id,
            'edition_ids': [pair.translation_edition_id],
            'segment_id': pair.segment_id,
            'initial_pair_id': pair.pair_revision_id,
            'review_event_id': review['review_event_id'],
            'draft_sequence': sequence,
            'rounds': rounds,
            'automatic': automatic,
        }
        db.execute(
            'INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)',
            (
                job_id,
                pair.project_id,
                identity('run_'),
                'passage_fix',
                json_bytes(payload).decode(),
                'queued',
                None,
                None,
                now(),
                now(),
            ),
        )
        self.w.audit(db, job_id, 'passage_fix.queued', payload)
        return {'job_id': job_id, 'state': 'queued'}

    def request(self, edition_id, segment_id, request):
        payload = {'edition_id': edition_id, 'segment_id': segment_id, **request.model_dump()}
        with self.r.transaction() as db:
            if (previous := self.r.operation(db, request.operation_id, payload)) is not None:
                return previous
            edition = self.w.edition(db, edition_id)
            head, draft = self.w.head(db, edition_id, segment_id), self.w.draft(db, edition_id, segment_id)
            if (head['revision'] if head else 0, draft['sequence'] if draft else 0) != (
                request.expected_revision,
                request.expected_draft_sequence,
            ):
                fail('FIX_SUPERSEDED', 'The passage changed. Open its current review to request a fix.', 409)
            review, reason = self._base(
                db, edition, segment_id, head, draft, self.s.policies.effective(db, edition)
            )
            if not review or review['review_event_id'] != request.review_event_id:
                fail('FIX_SUPERSEDED', reason or 'This finding is no longer from the current AI review.', 409)
            result = self._queue(
                db, PairRevision.model_validate(head), review, request.expected_draft_sequence, 1, False
            )
            self.r.finish_operation(db, request.operation_id, payload, result)
        self.p.wake.set()
        return result

    def resolve_issues(self, edition_id, segment_id, request):
        payload = {'edition_id': edition_id, 'segment_id': segment_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            if (prior := self.r.operation(db, request.operation_id, payload)) is not None:
                return prior
            edition = self.w.edition(db, edition_id)
            project, _ = self.r.entity(db, edition.project_id, Project, 'project')
            source, _ = self.r.entity(db, edition.source_edition_id, kind='source_edition')
            if project.archived or edition.archived or source.get('archived'):
                fail('PROJECT_ARCHIVED', 'Restore this text and edition before resolving its questions.', 409)
            head, draft = self.w.head(db, edition_id, segment_id), self.w.draft(db, edition_id, segment_id)
            if (
                not head
                or head['revision'] != request.expected_revision
                or (draft['sequence'] if draft else 0) != request.expected_draft_sequence
            ):
                fail(
                    'ISSUE_RESOLUTION_SUPERSEDED',
                    'The passage changed. Read its current questions again.',
                    409,
                )
            if draft and (
                draft['base_revision'] != head['revision']
                or draft['text'] != head['target_text']
                or draft['source_token_snapshot_id'] != head['source_token_snapshot_id']
                or draft['marks'] != self.s.editor.retained_marks(db, head)
            ):
                fail(
                    'DRAFT_CONFLICT', 'Accept or discard the open draft before resolving its questions.', 409
                )
            segment = self.w.segment(db, edition.text_version_id, segment_id)
            if self.s.editor.ready_status_in(db, edition, segment, head)[0]:
                fail('ISSUE_RESOLUTION_SUPERSEDED', 'This passage is already Ready.', 409)
            pair = PairRevision.model_validate(head)
            notes = self.s.annotations.review_notes(db, pair)
            review, _ = self.p.existing_review(db, pair, self.s.policies.effective(db, edition), notes)
            if (
                not review
                or review['review_event_id'] != request.review_event_id
                or review['outcome'] != 'pass'
                or review['findings']
            ):
                fail('ISSUE_RESOLUTION_REVIEW_REQUIRED', 'A current passing AI review is required.', 409)
            indexes = request.issue_indexes
            if len(set(indexes)) != len(indexes) or any(
                index >= len(pair.translation_issues) for index in indexes
            ):
                fail('ISSUE_RESOLUTION_INVALID', 'Select distinct current translator questions.')
            strict_text(request.reason)
            if not request.reason.strip():
                fail('ISSUE_RESOLUTION_INVALID', 'Record the supported reading or decision.')
            evidence = {note['annotation_id']: note for note in notes}
            evidence_refs = []
            for note_id in request.evidence_annotation_ids:
                note = evidence.get(note_id)
                if (
                    not note
                    or note['anchor_status'] not in {'attached', 'project'}
                    or note['disposition']['thread_state'] not in {'completed', 'resolved', 'closed'}
                    or note.get('actor') != 'translator-ai'
                    or not note.get('execution_ref')
                ):
                    fail(
                        'ISSUE_RESOLUTION_EVIDENCE_REQUIRED',
                        'Use completed, attributed investigation in this passage.',
                    )
                execution = self.r.document(db, note['execution_ref'])
                if (
                    execution.get('status') != 'completed'
                    or not execution.get('context_verified')
                    or execution.get('operation') != 'annotation'
                    or not execution.get('response_ref')
                ):
                    fail('ISSUE_RESOLUTION_EVIDENCE_REQUIRED', 'The investigation execution is not verified.')
                response = self.r.document(db, execution['response_ref'])
                if response.get('outcome') != 'completed' or response.get('body') != note['body']:
                    fail('ISSUE_RESOLUTION_EVIDENCE_REQUIRED', 'The investigation execution is not verified.')
                model_request = self.r.load(db, execution['request_id'], ModelRequest, 'model_request')
                if (model_request.project_id, model_request.text_version_id) != (
                    pair.project_id,
                    pair.text_version_id,
                ):
                    fail('ISSUE_RESOLUTION_EVIDENCE_REQUIRED', 'The investigation belongs to another source.')
                evidence_refs.append(note['annotation_ref'])
            remaining = [issue for index, issue in enumerate(pair.translation_issues) if index not in indexes]
            old_ref = self.r.reference(db, pair.pair_revision_id)
            annotation_id = 'annotation_issue_resolution_' + digest(request.operation_id)[:32]
            actor = editor_actor()
            self.s.annotations.save_in(
                db,
                pair.project_id,
                annotation_id,
                AnnotationSave(
                    operation_id=annotation_id,
                    expected_revision=0,
                    annotation=AnnotationInput(
                        type='editorial',
                        body=request.reason,
                        anchor_side='source',
                        text_version_id=pair.text_version_id,
                        translation_edition_id=edition_id,
                        segment_id=segment_id,
                        assigned_to='unassigned',
                        state='completed',
                        reference=Reference(
                            title='Translator questions before resolution',
                            locator=f'Passage {segment_id}, accepted revision {pair.revision}',
                            passage='\n\n'.join(
                                f'[{index}] {pair.translation_issues[index].note}' for index in indexes
                            ),
                        ),
                    ),
                ),
                actor=actor,
                notify=False,
                extra={
                    'issue_resolution': {
                        'pair_revision_ref': old_ref,
                        'issue_indexes': indexes,
                        'evidence_annotation_refs': evidence_refs,
                        'review_event_id': review['review_event_id'],
                    }
                },
            )
            provenance = self.r.artifact(
                db,
                {
                    'kind': 'translation_issue_resolution',
                    'request': request.model_dump(),
                    'pair_revision_ref': old_ref,
                    'evidence_annotation_refs': evidence_refs,
                    'resolution_annotation_id': annotation_id,
                },
            )
            saved = self.s.editor.save_in(
                db,
                edition_id,
                segment_id,
                DraftSave(
                    operation_id=request.operation_id,
                    client_id='translation-issue-resolution',
                    expected_sequence=request.expected_draft_sequence,
                    expected_parent_revision=pair.revision,
                    text=pair.target_text,
                    source_token_snapshot_id=pair.source_token_snapshot_id,
                    marks=self.s.editor.retained_marks(db, head),
                    origin='agent' if actor == 'agent' else 'human',
                    provenance_ref=provenance,
                ),
            )
            revised = self.s.editor.commit_in(
                db,
                edition_id,
                segment_id,
                DraftCommit(
                    operation_id=request.operation_id,
                    expected_sequence=saved.sequence,
                    expected_parent_revision=pair.revision,
                    reason=request.reason,
                ),
                translation_issues=remaining,
            )
            result = {'revision': revised.model_dump(), 'resolution_annotation_id': annotation_id}
            self.r.finish_operation(db, request.operation_id, payload, result)
        self.p.wake.set()
        return result

    def review_created(self, db, review):
        if (
            review['reviewer_kind'] != 'ai'
            or review['outcome'] not in {'changes_requested', 'uncertain'}
            or review.get('reused_from_review_id')
        ):
            return
        pair = self.r.load(db, review['pair_revision_id'], PairRevision, 'pair_revision')
        project, _ = self.r.entity(db, pair.project_id, Project, 'project')
        if not project.auto_fix or not project.auto_fix.enabled:
            return
        source, _ = self.r.entity(db, pair.source_edition_id, kind='source_edition')
        if source['active_text_version_id'] != pair.text_version_id:
            return
        edition = self.w.edition(db, pair.translation_edition_id)
        head, draft = (
            self.w.head(db, edition.translation_edition_id, pair.segment_id),
            self.w.draft(db, edition.translation_edition_id, pair.segment_id),
        )
        if not head or head['pair_revision_id'] != pair.pair_revision_id:
            return
        current, _ = self._base(
            db, edition, pair.segment_id, head, draft, self.s.policies.effective(db, edition)
        )
        if current and current['review_event_id'] == review['review_event_id']:
            self._queue(db, pair, review, draft['sequence'] if draft else 0, project.auto_fix.rounds, True)

    @staticmethod
    def backfill_heads(db, project_id, after, limit, edition_id):
        """The next current heads with an AI review, in key order: what switching Auto-fix on can take up."""
        # Every current head is returned, `reviewed` saying whether an AI review exists to start from: a
        # sparsely reviewed project then costs a chunk its heads, never a scan for the next reviewed one.
        editions = switch_editions(db, project_id, after, edition_id)
        return next_heads(
            db,
            editions,
            after,
            limit,
            columns="h.edition_id,h.segment_id,h.record_id,"
            "EXISTS(SELECT 1 FROM events WHERE entity_id=h.record_id AND kind='review.created') AS reviewed",
        )

    def backfill(self, db, project, record_id, policies):
        """Start an unresolved current passage, while preserving a previously exhausted cap."""
        pair = self.r.load(db, record_id, PairRevision, 'pair_revision')
        edition = self.w.edition(db, pair.translation_edition_id)
        if edition.translation_edition_id not in policies:
            policies[edition.translation_edition_id] = self.s.policies.effective(db, edition)
        head, draft = pair.model_dump(), self.w.draft(db, pair.translation_edition_id, pair.segment_id)
        current, _ = self._base(
            db, edition, pair.segment_id, head, draft, policies[edition.translation_edition_id]
        )
        if not current:
            return False
        last = self._latest_job(db, pair.translation_edition_id, pair.segment_id)
        bound = json.loads(last['payload']) if last else {}
        if (
            bound.get('automatic')
            and bound.get('latest_pair_id', bound.get('initial_pair_id')) == pair.pair_revision_id
        ):
            if last['state'] != 'completed':
                return False
            run, _ = self.r.entity(db, last['run_id'], PipelineRun, 'pipeline_run')
            if run.current_stage != 'fix_stopped':
                return False
        self._queue(db, pair, current, draft['sequence'] if draft else 0, project.auto_fix.rounds, True)
        return True

    def _check(self, db, run, pair, review, sequence, *, policy_ref=None, automatic=False):
        self.p.guard(run.job_id)(db)
        eid, sid = pair.translation_edition_id, pair.segment_id
        edition = self.w.edition(db, eid)
        if automatic:
            project, _ = self.r.entity(db, pair.project_id, Project, 'project')
            source, _ = self.r.entity(db, pair.source_edition_id, kind='source_edition')
            if not project.auto_fix or not project.auto_fix.enabled:
                fail('FIX_SUPERSEDED', 'Auto-fix was switched off before this correction was applied.', 409)
            if source['active_text_version_id'] != pair.text_version_id:
                fail('FIX_SUPERSEDED', 'A newer Tibetan source version replaced this one.', 409)
        head, draft = self.w.head(db, eid, sid), self.w.draft(db, eid, sid)
        policy = self.s.policies.effective(db, edition)
        if not head or (head['pair_revision_id'], draft['sequence'] if draft else 0) != (
            pair.pair_revision_id,
            sequence,
        ):
            fail('FIX_SUPERSEDED', 'This passage was edited while the correction was pending.', 409)
        if review:
            current, reason = self._base(db, edition, sid, head, draft, policy)
            if not current or current['review_event_id'] != review['review_event_id']:
                fail(
                    'FIX_SUPERSEDED',
                    reason or 'The review or its instructions changed during correction.',
                    409,
                )
        if policy_ref and digest(json_bytes(policy)) != policy_ref:
            fail('FIX_SUPERSEDED', 'The glossary or guidelines changed during correction.', 409)
        return eid, sid, draft, head

    def _apply(self, run, pair, review, sequence, value, execution, automatic, *, db=None):
        with automated_editor(), nullcontext(db) if db is not None else self.r.transaction() as db:
            request = self.r.load(db, execution.request_id, kind='translation_request')
            target = request['edition_targets'][0]
            eid, sid, draft, head = self._check(
                db, run, pair, review, sequence, policy_ref=target['edition_policy_ref'], automatic=automatic
            )
            result = self.s.translations.commit(
                execution.request_id,
                execution.attempt_id,
                value,
                guard=self.p.guard(run.job_id),
                db=db,
                accept_repair=True,
            )
            if result['kind'] != 'accepted':
                return result
            revised = result['revisions'][0]
            marks = self.s.editor.retained_marks(db, head)
            # Carry only unambiguously unchanged marked spans. Never drop formatting on an automatic edit.
            if marks:
                blocks = SequenceMatcher(
                    None, head['target_text'], revised['target_text'], autojunk=False
                ).get_matching_blocks()
                for mark in marks:
                    match = next(
                        (b for b in blocks if b.a <= mark['start'] < mark['end'] <= b.a + b.size), None
                    )
                    if match is None:
                        fail(
                            'FIX_FORMATTING',
                            'The correction overlaps marked text. Resolve it in the editor.',
                            409,
                        )
                    mark['start'] += match.b - match.a
                    mark['end'] += match.b - match.a
                self.r.record(
                    db,
                    revised['pair_revision_id'] + '_marks',
                    'target_marks',
                    {'schema_version': 1, 'pair_revision_id': revised['pair_revision_id'], 'marks': marks},
                )
            db.execute(
                "UPDATE jobs SET payload=json_set(payload,'$.latest_pair_id',?) WHERE id=?",
                (revised['pair_revision_id'], run.job_id),
            )
            if draft:
                updated = Draft.model_validate(
                    {
                        **draft,
                        'sequence': sequence + 1,
                        'base_revision': revised['revision'],
                        'text': revised['target_text'],
                        'text_sha256': digest(revised['target_text']),
                        'alignment': [],
                        'alignment_valid': True,
                        'marks': marks,
                        'origin': 'agent',
                        'diagnostics': [],
                        'client_id': 'translation-agent',
                        'policy_snapshot_ref': target['edition_policy_ref'],
                        'provenance_ref': self.r.artifact(
                            db,
                            {
                                'kind': 'review_correction',
                                'actor': editor_actor(),
                                'execution_ref': self.r.reference(db, execution.attempt_id),
                            },
                        ),
                        'updated_at': now(),
                    }
                )
                self.s.editor.write_draft_in(db, updated)
            self.p.record_policy_check(
                db,
                PairRevision.model_validate(revised),
                self.w.segment(db, pair.text_version_id, sid),
                self.r.document(db, target['edition_policy_ref']),
                target['edition_policy_ref'],
            )
            return result

    def _companions(self, run, payload):
        if not payload['automatic']:
            return []
        with self.r.transaction() as db:
            self.p.guard(run.job_id)(db)
            group = [
                sid
                for sid in group_members(db, run.text_version_id, payload['segment_id'])
                if sid != payload['segment_id']
            ]
            if not group:
                return []
            settings, _ = self.r.setting(db, 'global', 'execution', {})
            current_profile = digest(json_bytes(ExecutionProfile.from_retained(settings)))
            rows = db.execute(
                f"""SELECT j.* FROM jobs j LEFT JOIN entities r ON r.id=j.run_id
                WHERE j.project_id=? AND j.kind='passage_fix' AND j.state='queued'
                AND json_extract(j.payload,'$.automatic')=1
                AND json_extract(j.payload,'$.edition_ids[0]')=?
                AND json_extract(j.payload,'$.text_version_id')=?
                AND json_extract(j.payload,'$.segment_id') IN ({','.join('?' * len(group))})
                AND coalesce(json_extract(j.payload,'$.review_retry_at'),0)<=?
                AND coalesce(json_extract(r.data,'$.execution_profile_ref'),
                             json_extract(j.payload,'$.execution_profile_ref'),?)=?
                ORDER BY j.created_at,j.rowid LIMIT ?""",
                (
                    run.project_id,
                    run.edition_ids[0],
                    run.text_version_id,
                    *group,
                    time.time(),
                    current_profile,
                    run.execution_profile_ref,
                    len(group),
                ),
            ).fetchall()
            return [self.p.start_job_in(db, row)[1:] for row in rows]

    @staticmethod
    def _advance(cycle, result=None):
        try:
            return cycle.send(result)
        except StopIteration:
            return None

    def process(self, run, profile, preflight, payload):
        companions = self._companions(run, payload)
        cycles, pending = {}, []
        try:
            for member, binding in [(run, payload), *companions]:
                with self.p.handle_job_errors(member, 'passage_fix'):
                    cycle = self._cycle(member, profile, binding)
                    cycles[member.job_id] = cycle
                    if step := self._advance(cycle):
                        pending.append(step)
            while pending:
                remaining = []
                for schema in (TranslationResponse, ReviewResponse):
                    group = [action for action in pending if action.schema is schema]
                    group, errors = (
                        self._batch_steps(group, profile, preflight) if len(group) > 1 else (group, {})
                    )
                    for action in group:
                        with self.p.handle_job_errors(action.run, 'passage_fix'):
                            job_id = action.run.job_id
                            if error := errors.get(job_id):
                                raise error
                            step = self.p.prepare_step(action.run, action.key, action.prepare)
                            self._resume_batch_member(action, step, profile, preflight)
                            result = self.p.run_step(
                                action.run,
                                action.key,
                                action.prepare,
                                action.schema,
                                profile,
                                preflight,
                                action.apply,
                            )
                            if step := self._advance(cycles[job_id], result):
                                remaining.append(step)
                pending = remaining
        finally:
            if companions:
                with self.r.transaction() as db:
                    for member, _ in companions:
                        row = db.execute(
                            'SELECT id,run_id,state FROM jobs WHERE id=?', (member.job_id,)
                        ).fetchone()
                        if row['state'] == 'running':
                            self.p.move_job_in(db, row, 'queued')

    def _member_attempt(self, db, step, execution):
        """Keep a member's share of a batch execution in its step's attempt history, once."""
        self.r.record(db, execution.attempt_id, 'execution', execution)
        if execution.attempt_id not in step.attempt_ids:
            step.attempt_ids.append(execution.attempt_id)
        if not db.execute(
            (
                "SELECT 1 FROM events e JOIN artifacts a ON a.hash=e.artifact_ref\n"
                "                WHERE e.entity_id=? AND e.kind='execution.finished' AND "
                "json_extract(a.content,'$.attempt_id')=?"
            ),
            (step.request_id, execution.attempt_id),
        ).fetchone():
            self.w.audit(
                db,
                step.request_id,
                'execution.finished',
                {'attempt_id': execution.attempt_id, 'status': 'completed', 'error': None},
            )

    def _accept_batch_member(self, db, action, step, value, execution):
        result = action.apply(value, execution, db=db)
        self._member_attempt(db, step, execution)
        self.p.finish_step(step, result, db=db)

    def _stop_batch_member(self, db, step, error, execution=None):
        if error.code not in MEMBER_STOP_ERRORS:
            return False
        current, version = self.r.entity(db, step.step_id, RunStep, 'run_step')
        if current.state != 'completed':
            if execution is not None:
                # The job history shows the member's attempt and why it stopped, as for an unbatched
                # correction.
                self._member_attempt(db, current, execution)
                # A pause is not a failed attempt: resuming applies the same saved response.
                if error.code != 'EXECUTION_CANCELLED':
                    run, _ = self.r.entity(db, current.pipeline_run_id, PipelineRun, 'pipeline_run')
                    self.p.record_attempt_failure(
                        db, run, current, self.r.load(db, current.request_id), error, execution
                    )
            current.state, current.updated_at = 'interrupted', now()
            current.error = Diagnostic(code=error.code, message=error.message, path=step.key)
            self.r.put_entity(db, current.step_id, 'run_step', current, version, current.pipeline_run_id)
        return True

    def _finish_batch_step(self, db, step_id, result, execution):
        parent, _ = self.r.entity(db, step_id, RunStep, 'run_step')
        if parent.state == 'completed':
            # Members replayed later from the same saved response settle their entries in its checkpoint.
            saved = self.r.document(db, parent.result_ref)
            if saved.get('execution_ref') != result['execution_ref']:
                return
            result = self._settle_batch_members(saved, result)
        elif execution.attempt_id not in parent.attempt_ids:
            parent.attempt_ids.append(execution.attempt_id)
        self.p.finish_step(parent, result, db=db)

    @staticmethod
    def _settle_batch_members(saved, replayed):
        """Merge a replay into the saved checkpoint, keeping what still lacks a receipt failed or stopped."""
        pending = replayed.get('failed_members', {})
        stopped = {
            member: error
            for member, error in (
                saved.get('stopped_members', {}) | replayed.get('stopped_members', {})
            ).items()
            if member in pending or member in replayed.get('stopped_members', {})
        }
        settled = {key: value for key, value in saved.items() if key != 'stopped_members'} | {
            'member_attempt_ids': list(
                dict.fromkeys(saved['member_attempt_ids'] + replayed['member_attempt_ids'])
            ),
            'failed_members': {member: {} for member in pending if member not in stopped},
        }
        if stopped:
            settled['stopped_members'] = stopped
        if 'batch_error' in replayed:
            settled.setdefault('batch_error', replayed['batch_error'])
        return settled

    def _resume_batch_member(self, action, step, profile, preflight):
        """Apply an already delivered member before considering a new provider call."""
        if step.state == 'completed':
            return True
        if (
            step.state == 'interrupted'
            and step.error
            and step.error.code in {'FIX_SUPERSEDED', 'FIX_FORMATTING'}
        ):
            fail(step.error.code, step.error.message)
        with self.r.connection() as db:
            # Match the exact child request in saved batch inputs, independent of
            # which passages are claimed together after a restart or settings change.
            retained = db.execute(
                (
                    "SELECT json_extract(response.content,'$.attempt_id') AS attempt_id,\n"
                    "                    parent_step.id AS step_id, receipt.result_ref AS receipt\n"
                    "                FROM jobs j JOIN entities parent_step ON "
                    "parent_step.project_id=j.run_id AND parent_step.kind='run_step'\n"
                    "                JOIN records request ON request.id=json_extract(parent_step.data,"
                    "'$.request_id')\n"
                    "                JOIN artifacts input ON input.hash=request.artifact_ref\n"
                    "                JOIN artifacts context ON context.hash=json_extract(input.content,"
                    "'$.context_ref')\n"
                    "                JOIN events done ON done.entity_id=request.id AND "
                    "done.kind='execution.finished'\n"
                    "                JOIN artifacts response ON response.hash=done.artifact_ref\n"
                    "                LEFT JOIN operations receipt ON receipt.idempotency_key=request.id\n"
                    "                WHERE j.project_id=? AND j.kind='passage_fix'\n"
                    "                  AND json_extract(parent_step.data,'$.key') LIKE ?\n"
                    "                  AND json_extract(response.content,'$.status')='completed'\n"
                    "                  AND EXISTS (SELECT 1 FROM json_each(context.content,'$.items') m\n"
                    "                              WHERE json_extract(m.value,'$.request_id')=?)\n"
                    "                ORDER BY done.sequence DESC LIMIT 1"
                ),
                (action.run.project_id, f'{step.operation}:fix:batch:%', step.request_id),
            ).fetchone()
            if not retained:
                return False
            paused = step.state == 'interrupted' and step.error and step.error.code == 'EXECUTION_CANCELLED'
            if retained['receipt'] and not paused:
                # This member already fell through the saved batch. Retry just its own request.
                return True
            execution = self.r.load(db, retained['attempt_id'], ExecutionRecord, 'execution')
            if not execution.context_verified or not execution.response_ref:
                return False
            schema = CorrectionBatchResponse if step.operation == 'translation' else ReviewBatchResponse
            try:
                response = schema.model_validate_json(self.r.content(db, execution.response_ref))
            except ValidationError:
                return True
        batch = BatchProcessing(self.p, action.run, profile, preflight)
        try:
            with self.r.transaction() as db:
                result = batch.apply(
                    step.operation,
                    response,
                    execution,
                    only_member=step.request_id,
                    db=db,
                    apply_member=lambda db, value, child: self._accept_batch_member(
                        db, action, step, value, child
                    ),
                    stop_member=lambda db, _, error, child: self._stop_batch_member(db, step, error, child),
                )
                self._finish_batch_step(db, retained['step_id'], result, execution)
        except KanavaError as error:
            if error.code == 'EXECUTION_CANCELLED':
                with self.r.transaction() as db:
                    self._stop_batch_member(db, step, error)
            if error.code not in SPLIT_BATCH_ERRORS:
                raise
            return True
        if error := result.get('stopped_members', {}).get(step.request_id):
            fail(error['code'], error['message'])
        return True

    def _batch_steps(self, actions, profile, preflight):
        from .pipeline import Interrupted

        translation = actions[0].schema is TranslationResponse
        request_model = TranslationRequest if translation else ModelRequest
        prepared, runnable = {}, []
        for action in actions:
            with self.p.handle_job_errors(action.run, 'passage_fix'):
                step = self.p.prepare_step(action.run, action.key, action.prepare)
                recovered = self._resume_batch_member(action, step, profile, preflight)
                with self.r.connection() as db:
                    self.p.guard(action.run.job_id)(db)
                    # Resume already attempted individual steps through their own retained execution.
                    if (
                        not recovered
                        and not step.attempt_ids
                        and not db.execute(
                            "SELECT 1 FROM events WHERE entity_id=? AND kind='execution.finished'",
                            (step.request_id,),
                        ).fetchone()
                    ):
                        request = self.r.load(db, step.request_id, request_model)
                        prepared[step.request_id] = (action, step, request)
                runnable.append(action)
        if len(prepared) < 2:
            return runnable, {}
        prompt_refs = {
            request.prompt_snapshot_ref if translation else request.instructions_ref
            for _, _, request in prepared.values()
        }
        if len(prompt_refs) != 1:
            return runnable, {}
        with self.r.connection() as db:
            instructions = self.r.document(db, next(iter(prompt_refs)))['instructions']
        owner = next(iter(prepared.values()))[0].run
        operation = 'translation' if translation else 'review'
        schema = CorrectionBatchResponse if translation else ReviewBatchResponse
        batch = BatchProcessing(self.p, owner, profile, preflight)
        key = f'{operation}:fix:batch:' + digest(json_bytes(list(prepared)))

        parent_step_id = self.p.step_id(owner, key)

        def prepare():
            return batch.prepare(
                operation,
                instructions,
                [request for _, _, request in prepared.values()],
                schema,
                role='correction' if translation else None,
            )

        def apply_member(db, value, execution):
            action, step, _ = prepared[execution.request_id]
            self._accept_batch_member(db, action, step, value, execution)

        def apply(value, execution):
            with self.r.transaction() as db:
                result = batch.apply(
                    operation,
                    value,
                    execution,
                    db=db,
                    apply_member=apply_member,
                    stop_member=lambda db, member_id, error, child: self._stop_batch_member(
                        db, prepared[member_id][1], error, child
                    ),
                )
                self._finish_batch_step(db, parent_step_id, result, execution)
                return result

        try:
            result = self.p.run_step(owner, key, prepare, schema, profile, preflight, apply)
        except Interrupted:
            return runnable, {}
        except KanavaError as error:
            if error.code in SPLIT_BATCH_ERRORS or error.code == 'EXECUTION_CANCELLED':
                # The exact per-passage requests are still available for individual execution.
                return runnable, {}
            if error.code == 'RATE_LIMITED' and not translation:
                with self.r.transaction() as db:
                    retry_at = db.execute(
                        "SELECT json_extract(payload,'$.review_retry_at') FROM jobs WHERE id=?",
                        (owner.job_id,),
                    ).fetchone()[0]
                    if retry_at is not None:
                        db.executemany(
                            (
                                "UPDATE jobs SET payload=json_set(payload,'$.review_retry_at',?) WHERE id=? "
                                "AND state='running'"
                            ),
                            ((retry_at, action.run.job_id) for action, _, _ in prepared.values()),
                        )
            return runnable, {action.run.job_id: error for action, _, _ in prepared.values()}
        return runnable, {
            prepared[request_id][0].run.job_id: KanavaError(error['code'], error['message'])
            for request_id, error in result.get('stopped_members', {}).items()
        }

    def _cycle(self, run, profile, payload):
        with self.r.connection() as db:
            pair = self.r.load(db, payload['initial_pair_id'], PairRevision, 'pair_revision')
            review = self.r.load(db, payload['review_event_id'], kind='review')
        sequence = payload['draft_sequence']
        automatic = payload['automatic']
        stage = 'fix_limit' if automatic else 'fix_changes_requested'
        completed = 0
        for index in range(1, payload['rounds'] + 1):
            run = self.p.update_run(
                run,
                current_stage='fix_translation',
                current_segment=pair.segment_id,
                total_segments=payload['rounds'],
                completed_segments=completed,
            )

            def prepare(run=run, pair=pair, review=review, sequence=sequence, index=index):
                with self.r.connection() as db:
                    self._check(db, run, pair, review, sequence, automatic=automatic)
                    notes = self.s.annotations.review_notes(db, pair)
                repair = {
                    'pair_revision_id': pair.pair_revision_id,
                    'review_event_id': review['review_event_id'],
                    'outcome': review['outcome'],
                    'findings': review['findings'],
                    'editorial_notes': notes,
                    'round': index,
                    'round_limit': payload['rounds'],
                }
                return self.s.translations.prepare(
                    [pair.translation_edition_id],
                    pair.segment_id,
                    identity('request_'),
                    profile,
                    repair=repair,
                )

            result = yield FixStep(
                run,
                f'translation:fix:{index}',
                TranslationResponse,
                prepare,
                partial(self._apply, run, pair, review, sequence, automatic=automatic),
            )
            completed = index
            if result['kind'] == 'unchanged':
                stage = 'fix_unchanged'
                break
            previous_text = pair.target_text
            pair = PairRevision.model_validate(result['revisions'][0])
            unchanged_text = pair.target_text == previous_text
            sequence += bool(sequence)
            run = self.p.update_run(run, current_stage='fix_review')
            with self.r.connection() as db:
                notes = self.s.annotations.review_notes(db, pair)

            def apply_review(value, execution, *, db=None, run=run, pair=pair, sequence=sequence):
                with nullcontext(db) if db is not None else self.r.transaction() as db:
                    self._check(db, run, pair, None, sequence, policy_ref=pair.policy_snapshot_ref)
                    request = self.r.load(db, execution.request_id, kind='model_request')
                    bound = self.r.document(db, request['context_ref']).get('editorial_notes', [])
                    if bound != self.s.annotations.review_notes(db, pair):
                        fail('FIX_SUPERSEDED', 'Editorial notes changed during the review.', 409)
                    return self.s.editor.review(
                        pair.pair_revision_id,
                        value,
                        'ai',
                        self.r.reference(db, execution.attempt_id),
                        operation_id=execution.request_id,
                        proposals=self.p.review_proposals(pair, value, execution, db=db),
                        db=db,
                    )

            review = yield FixStep(
                run,
                f'review:fix:{index}',
                ReviewResponse,
                partial(self.p.review_request, run, pair, sequence, pair.policy_snapshot_ref, notes),
                apply_review,
            )
            if review['outcome'] == 'pass':
                stage = 'fix_passed'
                break
            if automatic and unchanged_text and review['outcome'] == 'uncertain':
                with self.r.connection() as db:
                    head = self.w.head(db, pair.translation_edition_id, pair.segment_id)
                    # Replayed reviews of older revisions must not stop a resumed correction.
                    if head and head['pair_revision_id'] == pair.pair_revision_id:
                        self._check(db, run, pair, review, sequence, automatic=True)
                        stage = 'fix_unchanged'
                        break
            if not automatic and review['outcome'] == 'uncertain':
                stage = 'fix_uncertain'
        self.p.update_run(run, state='completed', current_stage=stage, completed_segments=completed)
