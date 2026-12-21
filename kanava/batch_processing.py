"""Batch model calls with per-passage requests, validation and provenance."""

from __future__ import annotations

import json
import time
from collections import Counter
from contextlib import nullcontext

from pydantic import SkipValidation, ValidationError, field_serializer

from .backfill import POLICY
from .contracts import (
    AlignmentResponse,
    Diagnostic,
    ExecutionProfile,
    GeminiReviewProfile,
    Model,
    ModelRequest,
    PairRevision,
    ReviewResponse,
    RunStep,
    TranslationResponse,
)
from .errors import KanavaError, fail
from .integrity import digest, json_bytes
from .storage import identity


class ReviewItem(ReviewResponse):
    request_id: str


class BatchResponse[Item: Model](Model):
    items: list[Item]


class PartialBatchResponse[Item: Model](BatchResponse[Item]):
    """Keep the provider output intact until each member has been checked."""

    items: list[SkipValidation[Item]]

    @field_serializer('items')
    def serialize_items(self, items):
        return [item.model_dump() if isinstance(item, Model) else item for item in items]


class ReviewBatchResponse(PartialBatchResponse[ReviewItem]):
    @classmethod
    def model_json_schema(cls, *args, **kwargs):
        return BatchResponse[ReviewItem].model_json_schema(*args, **kwargs)


class CorrectionBatchResponse(PartialBatchResponse[TranslationResponse]):
    @classmethod
    def model_json_schema(cls, *args, **kwargs):
        return BatchResponse[TranslationResponse].model_json_schema(*args, **kwargs)


class AlignmentBatchResponse(PartialBatchResponse[AlignmentResponse]):
    @classmethod
    def model_json_schema(cls, *args, **kwargs):
        return BatchResponse[AlignmentResponse].model_json_schema(*args, **kwargs)


MEMBER_SCHEMAS = {'review': ReviewItem, 'alignment': AlignmentResponse}


def passage_of(binding, batch_context):
    """The passage a batch member answers, for diagnostics."""
    if binding.get('target_segment_id'):
        return binding['target_segment_id']
    context = {**batch_context['shared'], **binding['context']}
    return context['pair']['segment_id'] if 'pair' in context else context['binding']['segment_id']


REVIEW_FORMAT_ERRORS = {
    'SCHEMA_INVALID',
    'VALIDATION_FAILED',
    'RESPONSE_ENVELOPE_INVALID',
    'ALIGNMENT_REFERENCE_INVALID',
    'REVIEW_OUTPUT_MISSING',
}


MEMBER_VALIDATION_ERRORS = {
    "VALIDATION_FAILED",
    "RESPONSE_ENVELOPE_INVALID",
    "TARGET_MISMATCH",
    "ALIGNMENT_REFERENCE_INVALID",
    "ALIGNMENT_KIND_INVALID",
    "ALIGNMENT_OWNERSHIP_INVALID",
}

# A policy change or a switch-on check can still replace queued policy reviews. Keep them waiting
# while that check is unfinished, including when it needs a retry.
REVIEW_JOB_AVAILABLE = (
    "NOT EXISTS(SELECT 1 FROM jobs owner\n"
    "    WHERE owner.id=json_extract(j.payload,'$.batch_owner_job_id')\n"
    "      AND owner.state NOT IN ('completed','cancelled'))\n"
    "    AND (json_extract(j.payload,'$.reason') IS NOT 'policy_change' OR j.project_id NOT IN (\n"
    "      SELECT project_id FROM jobs "
    "WHERE state IN ('queued','running','paused','blocked','failed') AND kind='backfill'\n"
    f"        AND json_extract(payload,'$.stage') IN ('auto_review','{POLICY}') AND project_id IS NOT NULL))"
)


def compact_context(items):
    first = items[0]["context"]
    shared = {
        key: value
        for key, value in first.items()
        if all(key in item["context"] and item["context"][key] == value for item in items)
    }
    return {
        "shared": shared,
        "items": [
            {**item, "context": {key: value for key, value in item["context"].items() if key not in shared}}
            for item in items
        ],
    }


# The most passages one translation group sends in a turn. The segmenting agent is told the same limit; a
# longer run is split into balanced parts.
GROUP_PASSAGES = 30


def _balanced(items, limit=GROUP_PASSAGES):
    # Balance adjacent parts so a group does not end with a tiny remainder.
    count = (len(items) + limit - 1) // limit
    size, extra = divmod(len(items), count)
    result, offset = [], 0
    for index in range(count):
        end = offset + size + (index < extra)
        result.append(items[offset:end])
        offset = end
    return result


def translation_groups(segments):
    """Consecutive passages with one group_id, as the segmenting agent marked them; a passage without one
    (segmented before groups existed) is a group of its own."""
    runs = []
    for segment in segments:
        if runs and segment.group_id is not None and runs[-1][-1].group_id == segment.group_id:
            runs[-1].append(segment)
        else:
            runs.append([segment])
    return [part for run in runs for part in _balanced(run)]


def processing_groups(segments, settings):
    if not segments:
        return []
    if settings is not None and settings.mode == "whole":
        return [segments]
    return translation_groups(segments)


def group_members(db, text_version_id, segment_id):
    """The passage IDs of segment_id's translation group, in order: the batch any queued work on that passage
    joins, whatever the project's processing mode."""
    row = db.execute(
        "SELECT json_extract(data,'$.group_id') FROM segments WHERE text_version_id=? AND segment_id=?",
        (text_version_id, segment_id),
    ).fetchone()
    if not row or row[0] is None:
        return [segment_id]
    ids = [
        sid
        for (sid,) in db.execute(
            "SELECT segment_id FROM segments WHERE text_version_id=? AND json_extract(data,'$.group_id')=? "
            "ORDER BY segment_id",
            (text_version_id, row[0]),
        )
    ]
    run = []
    for sid in ids:
        if run and sid != run[-1] + 1:
            if segment_id in run:
                break
            run = []
        run.append(sid)
    return next(part for part in _balanced(run) if segment_id in part)


class BatchProcessing:
    def __init__(self, pipeline, run, profile, preflight, *, halted=None):
        self.p, self.run, self.profile, self.preflight = pipeline, run, profile, preflight
        self.halted = halted
        self.r, self.s, self.w = pipeline.r, pipeline.s, pipeline.w

    def pending_reviews(self, db):
        for step in self.r.entities(db, 'run_step', self.run.pipeline_run_id):
            if step['operation'] != 'review':
                continue
            if step['state'] != 'completed':
                return True
            result = self.r.document(db, step['result_ref'])
            pending = result.get('failed_members', {}) | result.get('deferred_members', {})
            if any(
                not db.execute('SELECT 1 FROM operations WHERE idempotency_key=?', (member,)).fetchone()
                for member in pending
            ):
                return True
        return False

    def prepare(self, operation, instructions, requests, schema, queued_jobs=None, *, role=None):
        contexts = []
        with self.r.connection() as db:
            for request in requests:
                if operation == "translation":
                    context = self.r.document(db, request.context_snapshot_ref)
                    identity_fields = {
                        "target_segment_id": request.target_segment_id,
                        "text_version_id": request.text_version_id,
                        "source_token_snapshot_id": request.source_token_snapshot_id,
                        "transliteration_profile_ref": request.transliteration_profile_ref,
                        "edition_targets": [
                            t.model_dump(include={"translation_edition_id", "target_language"})
                            for t in request.edition_targets
                        ],
                    }
                else:
                    context = self.r.document(db, request.context_ref)
                    identity_fields = {}
                if operation in {"review", "alignment"}:
                    context["policy"] = self.s.policies.model_context(context["policy"])
                if operation == "review":
                    if queued_jobs and request.request_id in queued_jobs:
                        identity_fields["queued_job_id"] = queued_jobs[request.request_id]
                contexts.append({"request_id": request.request_id, "context": context, **identity_fields})
        instructions += (
            (
                "\nThe items are consecutive passages sent together because they belong together: work on "
                "them as one unit, so each item's result fits the others, and keep each result to its own "
                "passage. "
            )
            if operation in {"translation", "review"}
            else "\nProcess every item independently within its surrounding text. "
        ) + (
            "For each item, use shared context together with its own context. "
            "Return one result per item in the items array, copying each request_id. "
            "Never merge, drop or duplicate items."
        )
        # Kept whole: passage_fix finds a saved batch member by reading this context in SQL (json_each).
        return self.p.model_request(
            self.run, operation, None, instructions, compact_context(contexts), schema, role=role, share=False
        )

    def apply(
        self, operation, value, execution, *, apply_member=None, stop_member=None, only_member=None, db=None
    ):
        failure, stopped = None, {}
        with nullcontext(db) if db is not None else self.r.transaction() as db:
            guard = self.p.guard(self.run.job_id, halted=self.halted)
            guard(db)
            parent = self.r.load(db, execution.request_id, ModelRequest, "model_request")
            batch_context = self.r.document(db, parent.context_ref)
            expected = {item["request_id"]: item for item in batch_context["items"]}
            if only_member is not None and only_member not in expected:
                fail('RESPONSE_ENVELOPE_INVALID', 'The batch does not contain this passage request.')
            diagnostics = []
            if operation == 'review' or apply_member:
                member_schema = MEMBER_SCHEMAS.get(operation, TranslationResponse)
                outputs, counts = {}, Counter()
                for index, raw in enumerate(value.items):
                    item_id = (
                        raw.get('request_id') if isinstance(raw, dict) else getattr(raw, 'request_id', None)
                    )
                    if isinstance(item_id, str):
                        counts[item_id] += 1
                    try:
                        item = member_schema.model_validate(raw)
                    except ValidationError as exc:
                        diagnostics.extend(
                            Diagnostic(
                                code='BATCH_ITEM_INVALID',
                                path=f'items.{index}.' + '.'.join(map(str, error['loc'])),
                                message=f'Request {item_id}: {error["msg"]}',
                            )
                            for error in exc.errors(include_input=False)[:20]
                        )
                    else:
                        outputs[item.request_id] = item
            else:
                outputs = {item.request_id: item for item in value.items}
                counts = Counter(item.request_id for item in value.items)
            if diagnostics or len(outputs) != len(value.items) or outputs.keys() != expected.keys():
                for member_id, binding in expected.items():
                    if counts[member_id] == 1:
                        continue
                    passage = passage_of(binding, batch_context)
                    diagnostics.append(
                        Diagnostic(
                            code='BATCH_ITEM_MISSING' if not counts[member_id] else 'BATCH_ITEM_DUPLICATED',
                            path='items',
                            message=f'Passage {passage}, request_id {member_id}: returned '
                            f'{counts[member_id]} times; return exactly once.',
                        )
                    )
                diagnostics.extend(
                    Diagnostic(
                        code='BATCH_ITEM_UNEXPECTED',
                        path='items',
                        message=f'Unexpected request_id {member_id}; remove this result.',
                    )
                    for member_id in sorted(outputs.keys() - expected.keys())
                )
                failure = KanavaError(
                    "RESPONSE_ENVELOPE_INVALID",
                    "Return each requested batch item exactly once.",
                    diagnostics=diagnostics,
                )
                if operation != 'review' and apply_member is None:
                    raise failure
            profile_matches = self.w.execution_profile_matches(
                db, parent.execution_profile_ref, execution.execution_profile_ref, parent.request_id
            )
            if (
                not profile_matches
                and operation == "review"
                and execution.transport in {"gemini", "antigravity", "fixture"}
            ):
                requested = self.r.document(db, parent.execution_profile_ref)
                if requested.get("transport") in {"cli", "gemini"}:
                    current = self.p.review_profile(requested)
                    original = (
                        GeminiReviewProfile.from_execution(ExecutionProfile.from_retained(requested))
                        if requested.get("transport") == "cli"
                        else GeminiReviewProfile.model_validate(requested)
                    )
                    profile_matches = execution.execution_profile_ref in {
                        digest(json_bytes(p)) for p in (current, original)
                    }
            if (
                parent.operation != operation
                or execution.operation != operation
                or execution.status != "completed"
                or execution.exit_code != (None if execution.transport == "gemini" else 0)
                or not execution.context_verified
                or not profile_matches
                or execution.response_ref != digest(json_bytes(value))
            ):
                fail("RESPONSE_ENVELOPE_INVALID", "The batch differs from its verified execution.")
            parent_ref = self.r.reference(db, execution.attempt_id)
            attempts = []
            for member_id, binding in expected.items():
                if only_member is not None and member_id != only_member:
                    continue
                # An older split attempt may have already committed this exact member.
                if db.execute("SELECT 1 FROM operations WHERE idempotency_key=?", (member_id,)).fetchone():
                    continue
                if job_id := binding.get("queued_job_id"):
                    job = db.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
                    if job is None or job[0] != "queued":
                        continue
                if counts[member_id] != 1 or member_id not in outputs:
                    continue
                if (
                    operation == "review"
                    and apply_member is None
                    and self.p.edition_archived(
                        db,
                        {**batch_context["shared"], **binding["context"]}["pair"]["translation_edition_id"],
                    )
                ):
                    # An edition archived while its review ran receives none; the batch's other passages still
                    # do.
                    stopped[member_id] = {
                        "code": "EDITION_ARCHIVED",
                        "message": "The translation edition was archived before this review was accepted.",
                    }
                    continue
                if (
                    operation == "translation"
                    and apply_member is None
                    and all(
                        self.p.edition_archived(db, target["translation_edition_id"])
                        for target in self.r.load(db, member_id)["edition_targets"]
                    )
                ):
                    # Every edition this passage was requested for was archived while the batch ran: none
                    # receives it, and the batch's other passages still do.
                    continue
                item = outputs[member_id]
                if operation == "review":
                    result = ReviewResponse(outcome=item.outcome, findings=item.findings)
                else:
                    result = item
                # The original model call and logs are shared. Each projection
                # binds its exact returned member to the native passage request.
                child = execution.model_copy(
                    update={
                        "attempt_id": "attempt_batch_" + digest(parent_ref + ":" + member_id)[:32],
                        "request_id": member_id,
                        "batch_execution_ref": parent_ref,
                        "token_usage": None,
                        "process_started": None,
                        "response_ref": self.r.artifact(db, result),
                        "response_schema_ref": self.r.artifact(db, type(result).model_json_schema()),
                    }
                )
                db.execute("SAVEPOINT batch_member")
                try:
                    ref = self.r.record(db, child.attempt_id, "execution", child)
                    if operation in {"translation", "alignment"}:
                        # The validated parent executed every member using the same profile.
                        member = self.r.load(db, member_id)
                        if member["execution_profile_ref"] != child.execution_profile_ref:
                            self.w.audit(
                                db,
                                member_id,
                                "execution.routed",
                                {
                                    "batch_execution_ref": parent_ref,
                                    "requested_ref": member["execution_profile_ref"],
                                    "profile_ref": child.execution_profile_ref,
                                },
                            )
                    if apply_member:
                        apply_member(db, result, child)
                    elif operation == 'translation':
                        committed = self.s.translations.commit(
                            member_id, child.attempt_id, result, db=db, retain_unaligned=True
                        )
                        if error := committed.get("alignment_error"):
                            failure = failure or KanavaError(
                                error["code"],
                                f"Batch item {member_id} (passage {binding['target_segment_id']}): "
                                f"{error['message']}",
                                diagnostics=[
                                    Diagnostic.model_validate(item) for item in error["diagnostics"]
                                ],
                            )
                    else:
                        request = self.r.load(db, member_id, ModelRequest, "model_request")
                        context = self.r.document(db, request.context_ref)
                        pair = PairRevision.model_validate(context["pair"])
                        self.s.editor.review(
                            pair.pair_revision_id,
                            result,
                            "ai",
                            ref,
                            operation_id=member_id,
                            proposals=self.p.review_proposals(pair, result, child, db=db),
                            db=db,
                        )
                except KanavaError as exc:
                    db.execute("ROLLBACK TO batch_member")
                    if stop_member and stop_member(db, member_id, exc, child):
                        stopped[member_id] = exc.payload()
                    elif exc.code in MEMBER_VALIDATION_ERRORS:
                        passage = passage_of(binding, batch_context)
                        failure = failure or KanavaError(
                            exc.code,
                            f"Batch item {member_id} (passage {passage}): {exc.message}",
                            diagnostics=exc.diagnostics,
                        )
                    else:
                        raise
                except ValidationError:
                    fail("VALIDATION_FAILED", "A batch member failed its passage contract.")
                else:
                    attempts.append(child.attempt_id)
                db.execute("RELEASE batch_member")
            guard(db)
            result = {"execution_ref": parent_ref, "member_attempt_ids": attempts}
            if operation == 'review' or apply_member:
                result['failed_members'] = {
                    member_id: {}
                    for member_id in expected
                    if member_id not in stopped
                    and not db.execute(
                        'SELECT 1 FROM operations WHERE idempotency_key=?', (member_id,)
                    ).fetchone()
                }
                if stopped:
                    result['stopped_members'] = stopped
                if failure:
                    result['batch_error'] = failure.payload()
                    if operation == 'review' and only_member is None:
                        self.w.audit(
                            db,
                            self.run.job_id,
                            'pipeline.review_batch_warning',
                            {
                                'severity': 'warning',
                                'operation': 'review',
                                'request_id': parent.request_id,
                                'error': failure.payload(),
                                'retry_request_ids': list(result['failed_members']),
                            },
                        )
                if only_member is None:
                    self.r.finish_operation(
                        db, parent.request_id, {"attempt_id": execution.attempt_id}, result
                    )
                return result
            if not failure:
                self.r.finish_operation(db, parent.request_id, {"attempt_id": execution.attempt_id}, result)
                return result
        # Valid passages and suggestions are durable. The parent request remains retryable.
        raise failure

    def _stage(self, operation, key, schema, request_factory):
        key = f"{operation}:batch:{key}"

        def apply(value, execution):
            return self.apply(operation, value, execution)

        try:
            result = self.p.run_step(
                self.run,
                key,
                request_factory,
                schema,
                self.profile,
                self.preflight,
                apply,
                halted=self.halted,
            )
        except KanavaError as exc:
            if operation != 'review' or exc.code not in REVIEW_FORMAT_ERRORS:
                raise
            # A broken batch envelope must not prevent independent passage reviews.
            with self.r.transaction() as db:
                self.p.guard(self.run.job_id)(db)
                step, _ = self.r.entity(db, self.p.step_id(self.run, key), RunStep, 'run_step')
                parent = self.r.load(db, step.request_id, ModelRequest, 'model_request')
                context = self.r.document(db, parent.context_ref)
                result = {
                    'failed_members': {item['request_id']: {} for item in context['items']},
                    'batch_error': exc.payload(),
                }
                self.w.audit(
                    db,
                    self.run.job_id,
                    'pipeline.review_batch_warning',
                    {
                        'severity': 'warning',
                        'operation': 'review',
                        'request_id': parent.request_id,
                        'error': exc.payload(),
                        'retry_request_ids': list(result['failed_members']),
                    },
                )
            self.p.finish_step(step, result)
        unfinished = (result.get("failed_members", {}) | result.get("deferred_members", {})).keys()
        if operation == 'review':
            with self.r.connection() as db:
                step, _ = self.r.entity(db, self.p.step_id(self.run, key), RunStep, 'run_step')
                parent = self.r.load(db, step.request_id, ModelRequest, 'model_request')
                jobs = {
                    item['request_id']: item['queued_job_id']
                    for item in self.r.document(db, parent.context_ref)['items']
                    if item.get('queued_job_id')
                }

            def available(db, member_id):
                if member_id not in jobs:
                    return True
                job = db.execute('SELECT state FROM jobs WHERE id=?', (jobs[member_id],)).fetchone()
                return bool(job and job[0] == 'queued')

            failure = None
            for member_id in unfinished:
                with self.r.connection() as db:
                    if not available(db, member_id):
                        continue
                    if db.execute(
                        'SELECT 1 FROM operations WHERE idempotency_key=?', (member_id,)
                    ).fetchone():
                        continue
                    member = self.r.load(db, member_id, ModelRequest, 'model_request')
                    pair = PairRevision.model_validate(self.r.document(db, member.context_ref)['pair'])

                def apply_member(value, execution, pair=pair, member_id=member_id):
                    def guard(db):
                        self.p.guard(self.run.job_id)(db)
                        if not available(db, member_id):
                            fail('EXECUTION_CANCELLED', 'The companion review was paused or cancelled.')

                    return self.s.editor.review(
                        pair.pair_revision_id,
                        value,
                        'ai',
                        self.p.execution_ref(execution),
                        operation_id=execution.request_id,
                        guard=guard,
                        proposals=self.p.review_proposals(pair, value, execution),
                    )

                try:
                    self.p.run_step(
                        self.run,
                        f'review:member:{member_id}',
                        lambda member=member: member,
                        ReviewResponse,
                        self.profile,
                        self.preflight,
                        apply_member,
                        halted=self.halted,
                        initial_repair={
                            'error': result.get('batch_error'),
                            'candidate': None,
                            'instruction': 'The batch could not supply a valid unique review for this '
                            'request. '
                            'Return only this passage review using its exact retained context and response '
                            'schema.',
                        },
                    )
                except KanavaError as exc:
                    with self.r.connection() as db:
                        if exc.code == 'EXECUTION_CANCELLED' and not available(db, member_id):
                            continue
                    if exc.code not in REVIEW_FORMAT_ERRORS:
                        raise
                    failure = failure or exc
            if failure:
                raise failure
            return
        if unfinished:
            # Older versions could finish the parent step with only some members recorded.
            # Replay its entire input under a new parent while keeping the original members.
            with self.r.connection() as db:
                if all(
                    db.execute("SELECT 1 FROM operations WHERE idempotency_key=?", (member,)).fetchone()
                    for member in unfinished
                ):
                    return
                execution = self.r.document(db, result["execution_ref"])
                parent = self.r.load(db, execution["request_id"], ModelRequest, "model_request")
                context = self.r.document(db, parent.context_ref)
                instructions = self.r.document(db, parent.instructions_ref)["instructions"]
            self.p.run_step(
                self.run,
                key + ":retry",
                lambda: self.p.model_request(self.run, operation, None, instructions, context, schema),
                schema,
                self.profile,
                self.preflight,
                apply,
                halted=self.halted,
            )

    def translate(self, segments, key, instructions):
        with self.r.connection() as db:
            missing = [
                (
                    seg.segment_id,
                    [
                        eid
                        for eid in self.run.edition_ids
                        if self.p.needs_translation(db, eid, seg.segment_id)
                    ],
                )
                for seg in segments
            ]
        if any(eids for _, eids in missing):
            schema = BatchResponse[TranslationResponse]

            def request():
                members = [
                    self.s.translations.prepare(eids, sid, identity("request_"), self.profile)
                    for sid, eids in missing
                    if eids
                ]
                return self.prepare("translation", instructions, members, schema)

            self._stage("translation", key, schema, request)

    def review(self, segments, edition_id, key, instructions):
        candidates, missing = [], []
        with self.r.transaction() as db:
            self.p.guard(self.run.job_id)(db)
            edition = self.w.edition(db, edition_id)
            policy = self.s.policies.effective(db, edition)
            policy_ref = self.r.artifact(db, policy)
            for seg in segments:
                head = self.w.head(db, edition_id, seg.segment_id)
                if not head:
                    continue
                pair = PairRevision.model_validate(head)
                self.p.record_policy_check(db, pair, seg, policy, policy_ref)
                notes = self.s.annotations.review_notes(db, pair)
                candidates.append((pair, notes))
                if not self.p.retain_review(db, pair, policy_ref, notes):
                    missing.append((pair, notes))
        if missing:
            version = digest(
                json_bytes(
                    {
                        "pairs": [p.pair_revision_id for p, _ in candidates],
                        "policy": policy_ref,
                        "notes": [notes for _, notes in candidates],
                    }
                )
            )
            schema = ReviewBatchResponse

            def request():
                members = [
                    self.p.review_request(self.run, pair, policy_ref=policy_ref, editorial_notes=notes)
                    for pair, notes in missing
                ]
                return self.prepare("review", instructions, members, schema)

            self._stage("review", f"{key}:{edition_id}:{version}", schema, request)

    def review_queued(self, pair, policy_ref, notes, draft_sequence, key, instructions):
        batch_key = "queued:" + key.removeprefix("review:")
        members = []
        with self.r.connection() as db:
            resumed = db.execute(
                "SELECT 1 FROM entities WHERE id=?", (self.p.step_id(self.run, f"review:batch:{batch_key}"),)
            ).fetchone()
            if not resumed:
                if db.execute(
                    "SELECT 1 FROM entities WHERE id=?", (self.p.step_id(self.run, key),)
                ).fetchone():
                    return False
                group = [
                    sid
                    for sid in group_members(db, pair.text_version_id, pair.segment_id)
                    if sid != pair.segment_id
                ]
                if not group:
                    return False
                # Different revisions of one passage may need different reviews. Process
                # them in queue order so an equivalent earlier result can be reused.
                seen = {pair.segment_id}
                rows = db.execute(
                    "SELECT j.id, j.run_id, j.payload, v.id AS pair_id, "
                    f"""v.segment_id, v.policy_ref FROM jobs j
                    JOIN revisions v ON v.id=json_extract(j.payload,'$.pair_revision_id')
                    WHERE j.project_id=? AND j.kind='review' AND j.state='queued'
                      AND {REVIEW_JOB_AVAILABLE}
                      AND coalesce(json_extract(j.payload,'$.review_retry_at'),0)<=?
                      AND v.edition_id=? AND v.text_version_id=?
                      AND v.segment_id IN ({",".join("?" * len(group))})
                    ORDER BY j.created_at,j.id""",
                    (pair.project_id, time.time(), pair.translation_edition_id, pair.text_version_id, *group),
                )
                for row in rows:
                    if row["segment_id"] in seen:
                        continue
                    seen.add(row["segment_id"])
                    payload = json.loads(row["payload"])
                    if (
                        payload.get("policy_snapshot_ref", row["policy_ref"]) != policy_ref
                        or payload.get("execution_profile_ref") != self.run.execution_profile_ref
                        or db.execute("SELECT 1 FROM entities WHERE id=?", (row["run_id"],)).fetchone()
                    ):
                        continue
                    candidate = self.r.load(db, row["pair_id"], PairRevision, "pair_revision")
                    candidate_notes = self.s.annotations.review_notes(db, candidate)
                    existing, _ = self.p.existing_review(
                        db, candidate, policy_ref, candidate_notes, exact="policy_snapshot_ref" in payload
                    )
                    if existing:
                        continue
                    members.append((row["id"], candidate, candidate_notes, payload["draft_sequence"]))
        if not resumed and not members:
            return False

        schema = ReviewBatchResponse

        def request():
            anchor = self.p.review_request(self.run, pair, draft_sequence, policy_ref, notes)
            requests, jobs = [anchor], {}
            for job_id, candidate, candidate_notes, sequence in members:
                member = self.p.review_request(self.run, candidate, sequence, policy_ref, candidate_notes)
                requests.append(member)
                jobs[member.request_id] = job_id
            return self.prepare("review", instructions, requests, schema, jobs)

        self._stage("review", batch_key, schema, request)
        return True
