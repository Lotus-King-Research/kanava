"""Batch model calls with per-passage requests, validation and provenance."""
from __future__ import annotations

import json

from pydantic import ValidationError

from .contracts import (
    ExecutionProfile,
    GeminiReviewProfile,
    Model,
    ModelRequest,
    PairRevision,
    Project,
    ReviewResponse,
    TranslationResponse,
)
from .errors import KanavaError, fail
from .integrity import digest, json_bytes
from .storage import identity


class ReviewItem(ReviewResponse):
    request_id: str


class BatchResponse[Item: Model](Model):
    items: list[Item]

MEMBER_VALIDATION_ERRORS = {
    "VALIDATION_FAILED", "RESPONSE_ENVELOPE_INVALID", "TARGET_MISMATCH",
    "ALIGNMENT_REFERENCE_INVALID", "ALIGNMENT_KIND_INVALID", "ALIGNMENT_OWNERSHIP_INVALID",
}


def compact_context(items):
    first = items[0]["context"]
    shared = {key: value for key, value in first.items()
              if all(key in item["context"] and item["context"][key] == value for item in items)}
    return {"shared": shared, "items": [
        {**item, "context": {key: value for key, value in item["context"].items() if key not in shared}}
        for item in items]}


def subset_context(context, items):
    return compact_context([{**item, "context": {**context["shared"], **item["context"]}} for item in items])


def processing_groups(segments, settings):
    if not segments:
        return []
    if settings is None or settings.mode == "segment":
        return [(segment,) for segment in segments]
    if settings.mode == "whole":
        return [segments]
    # Balance adjacent groups so a run does not end with a tiny remainder.
    groups = (len(segments) + settings.batch_size - 1) // settings.batch_size
    size, extra = divmod(len(segments), groups)
    result = []
    offset = 0
    for index in range(groups):
        end = offset + size + (index < extra)
        result.append(segments[offset:end])
        offset = end
    return result


class BatchProcessing:
    def __init__(self, pipeline, run, profile, preflight):
        self.p, self.run, self.profile, self.preflight = pipeline, run, profile, preflight
        self.r, self.s, self.w = pipeline.r, pipeline.s, pipeline.w

    def _prepare(self, operation, instructions, requests, schema, queued_jobs=None):
        contexts = []
        with self.r.connection() as db:
            for request in requests:
                if operation == "translation":
                    context = self.r.document(db, request.context_snapshot_ref)
                    identity_fields = {"target_segment_id": request.target_segment_id,
                                       "text_version_id": request.text_version_id,
                                       "source_token_snapshot_id": request.source_token_snapshot_id,
                                       "transliteration_profile_ref": request.transliteration_profile_ref,
                                       "edition_targets": [t.model_dump(include={"translation_edition_id", "target_language"})
                                                           for t in request.edition_targets]}
                else:
                    context = self.r.document(db, request.context_ref)
                    identity_fields = {}
                if operation == "review":
                    context["policy"] = self.s.policies.model_context(context["policy"])
                    if queued_jobs and request.request_id in queued_jobs:
                        identity_fields["queued_job_id"] = queued_jobs[request.request_id]
                contexts.append({"request_id": request.request_id, "context": context, **identity_fields})
        instructions += ("\nProcess every item independently within its surrounding text. "
                         "For each item, use shared context together with its own context. "
                         "Return one result per item in the items array, copying each request_id. "
                         "Never merge, drop or duplicate items.")
        return self.p._request(self.run, operation, None, instructions, compact_context(contexts), schema)

    def _apply(self, operation, value, execution):
        with self.r.transaction() as db:
            self.p.guard(self.run.job_id)(db)
            parent = self.r.load(db, execution.request_id, ModelRequest, "model_request")
            expected = {item["request_id"]: item for item in self.r.document(db, parent.context_ref)["items"]}
            outputs = {item.request_id: item for item in value.items}
            if len(outputs) != len(value.items) or outputs.keys() != expected.keys():
                fail("RESPONSE_ENVELOPE_INVALID", "Return each requested batch item exactly once.")
            profile_matches = self.w.execution_profile_matches(db, parent.execution_profile_ref, execution.execution_profile_ref)
            if not profile_matches and operation == "review" and execution.transport in {"gemini", "fixture"}:
                requested = self.r.document(db, parent.execution_profile_ref)
                if requested.get("transport") == "cli":
                    upgraded = GeminiReviewProfile.from_execution(ExecutionProfile.from_retained(requested))
                    profile_matches = execution.execution_profile_ref == digest(json_bytes(upgraded))
            if (parent.operation != operation or execution.operation != operation or execution.status != "completed"
                    or execution.exit_code != (None if execution.transport == "gemini" else 0)
                    or not execution.context_verified or not profile_matches
                    or execution.response_ref != digest(json_bytes(value))):
                fail("RESPONSE_ENVELOPE_INVALID", "The batch differs from its verified execution.")
            parent_ref = self.r.reference(db, execution.attempt_id)
            attempts, failures, deferred = [], {}, {}
            for member_id, binding in expected.items():
                if job_id := binding.get("queued_job_id"):
                    job = db.execute("SELECT state FROM jobs WHERE id=?", (job_id,)).fetchone()
                    if job is None or job[0] != "queued":
                        continue
                item = outputs[member_id]
                if operation == "review":
                    result = ReviewResponse(outcome=item.outcome, findings=item.findings)
                else:
                    result = item
                # The original model call and logs are shared. Each projection
                # binds its exact returned member to the native passage request.
                child = execution.model_copy(update={
                    "attempt_id": "attempt_batch_" + digest(parent_ref + ":" + member_id)[:32],
                    "request_id": member_id,
                    "batch_execution_ref": parent_ref,
                    "token_usage": None,
                    "process_started": None,
                    "response_ref": self.r.artifact(db, result),
                    "response_schema_ref": self.r.artifact(db, type(result).model_json_schema()),
                })
                db.execute("SAVEPOINT batch_member")
                try:
                    ref = self.r.record(db, child.attempt_id, "execution", child)
                    if operation == "translation":
                        self.s.translations.commit(member_id, child.attempt_id, result, db=db)
                    else:
                        request = self.r.load(db, member_id, ModelRequest, "model_request")
                        context = self.r.document(db, request.context_ref)
                        pair = PairRevision.model_validate(context["pair"])
                        self.s.editor.review(pair.pair_revision_id, result, "ai", ref, operation_id=member_id,
                                             proposals=self.p.review_proposals(pair, result, child, db=db), db=db)
                except (KanavaError, ValidationError) as exc:
                    if isinstance(exc, KanavaError) and exc.code not in MEMBER_VALIDATION_ERRORS:
                        raise
                    db.execute("ROLLBACK TO batch_member")
                    error = exc if isinstance(exc, KanavaError) else KanavaError(
                        "VALIDATION_FAILED", "The batch member failed its passage contract.")
                    if binding.get("queued_job_id"):
                        # The queued job owns its own retry and can use its normal path.
                        deferred[member_id] = error.payload()
                    else:
                        failures[member_id] = error
                else:
                    attempts.append(child.attempt_id)
                db.execute("RELEASE batch_member")
            if failures and not attempts and not deferred:
                raise next(iter(failures.values()))
            result = {"execution_ref": parent_ref, "member_attempt_ids": attempts}
            if failures:
                result["failed_members"] = {member_id: exc.payload() for member_id, exc in failures.items()}
            if deferred:
                result["deferred_members"] = deferred
            self.r.finish_operation(db, parent.request_id, {"attempt_id": execution.attempt_id}, result)
            return result

    def _stage(self, operation, key, schema, request_factory):
        def step(key, request):
            result = self.p._step(self.run, key, request, schema, self.profile, self.preflight,
                                  lambda value, execution: self._apply(operation, value, execution),
                                  recover_batch=split)
            if not (failures := result.get("failed_members")):
                return result
            with self.r.connection() as db:
                execution = self.r.document(db, result["execution_ref"])
                parent = self.r.load(db, execution["request_id"], ModelRequest, "model_request")
                context = self.r.document(db, parent.context_ref)
                retained_instructions = self.r.document(db, parent.instructions_ref)["instructions"]
            subset = [item for item in context["items"] if item["request_id"] in failures]
            retry_context = subset_context(context, subset)
            recovered = step(key + ":invalid", lambda: self.p._request(
                self.run, operation, None, retained_instructions, retry_context, schema))
            return {"recovered_parts": [result, recovered]}

        def split(key, context, instructions):
            # Companion jobs are still queued. Let them retain their own retry and
            # failure state when this shared call could not produce a response.
            items = [item for item in context["items"] if not item.get("queued_job_id")]
            if len(items) == 1 and len(context["items"]) > 1:
                recovered = step(f"{key}:part:1", lambda: self.p._request(
                    self.run, operation, None, instructions, subset_context(context, items), schema))
                return {"recovered_parts": [recovered]}
            if len(items) < 2:
                return None
            # Slice the retained request so members keep their original bindings.
            midpoint = len(items) // 2
            results, failure = [], None
            for part, subset in enumerate((items[:midpoint], items[midpoint:]), 1):
                try:
                    subcontext = subset_context(context, subset)
                    results.append(step(f"{key}:part:{part}", lambda subcontext=subcontext: self.p._request(
                        self.run, operation, None, instructions, subcontext, schema)))
                except KanavaError as exc:
                    if exc.code not in {"EXECUTION_TIMEOUT", "CONTEXT_TOO_LARGE"}:
                        raise
                    failure = exc
            if failure is not None:
                raise failure
            return {"recovered_parts": results}

        step(f"{operation}:batch:{key}", request_factory)

    def translate(self, segments, key, instructions):
        with self.r.connection() as db:
            missing = [(seg.segment_id, [eid for eid in self.run.edition_ids if self.w.head(db, eid, seg.segment_id) is None])
                       for seg in segments]
        if any(eids for _, eids in missing):
            schema = BatchResponse[TranslationResponse]

            def request():
                members = [self.s.translations.prepare(eids, sid, identity("request_"), self.profile)
                           for sid, eids in missing if eids]
                return self._prepare("translation", instructions, members, schema)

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
                self.p._policy_check(db, pair, seg, policy, policy_ref)
                notes = self.s.annotations.review_notes(db, pair)
                candidates.append((pair, notes))
                if not self.p._retain_review(db, pair, policy_ref, notes):
                    missing.append((pair, notes))
        if missing:
            version = digest(json_bytes({"pairs": [p.pair_revision_id for p, _ in candidates], "policy": policy_ref,
                                         "notes": [notes for _, notes in candidates]}))
            schema = BatchResponse[ReviewItem]

            def request():
                members = [self.p._review_request(self.run, pair, policy_ref=policy_ref, editorial_notes=notes)
                           for pair, notes in missing]
                return self._prepare("review", instructions, members, schema)

            self._stage("review", f"{key}:{edition_id}:{version}", schema, request)

    def review_queued(self, pair, policy_ref, notes, draft_sequence, key, instructions):
        batch_key = "queued:" + key.removeprefix("review:")
        members = []
        with self.r.connection() as db:
            resumed = db.execute("SELECT 1 FROM entities WHERE id=?",
                                 (self.p._step_id(self.run, f"review:batch:{batch_key}"),)).fetchone()
            if not resumed:
                if db.execute("SELECT 1 FROM entities WHERE id=?", (self.p._step_id(self.run, key),)).fetchone():
                    return False
                project, _ = self.r.entity(db, pair.project_id, Project, "project")
                settings = project.processing
                if settings is None or settings.mode == "segment" or settings.batch_size == 1:
                    return False
                # Different revisions of one passage may need different reviews. Process
                # them in queue order so an equivalent earlier result can be reused.
                seen = {pair.segment_id}
                rows = db.execute("""SELECT j.id, j.run_id, j.payload, v.id AS pair_id, v.segment_id, v.policy_ref FROM jobs j
                    JOIN revisions v ON v.id=json_extract(j.payload,'$.pair_revision_id')
                    WHERE j.project_id=? AND j.kind='review' AND j.state='queued'
                      AND v.edition_id=? AND v.text_version_id=?
                    ORDER BY j.created_at,j.id""", (pair.project_id, pair.translation_edition_id, pair.text_version_id))
                for row in rows:
                    if row["segment_id"] in seen:
                        continue
                    seen.add(row["segment_id"])
                    payload = json.loads(row["payload"])
                    if (payload.get("policy_snapshot_ref", row["policy_ref"]) != policy_ref
                            or payload.get("execution_profile_ref") != self.run.execution_profile_ref
                            or db.execute("SELECT 1 FROM entities WHERE id=?", (row["run_id"],)).fetchone()):
                        continue
                    candidate = self.r.load(db, row["pair_id"], PairRevision, "pair_revision")
                    candidate_notes = self.s.annotations.review_notes(db, candidate)
                    existing, _ = self.p._existing_review(db, candidate, policy_ref, candidate_notes)
                    if existing:
                        continue
                    members.append((row["id"], candidate, candidate_notes, payload["draft_sequence"]))
                    if len(members) + 1 == settings.batch_size:
                        break
        if not resumed and not members:
            return False

        schema = BatchResponse[ReviewItem]

        def request():
            anchor = self.p._review_request(self.run, pair, draft_sequence, policy_ref, notes)
            requests, jobs = [anchor], {}
            for job_id, candidate, candidate_notes, sequence in members:
                member = self.p._review_request(self.run, candidate, sequence, policy_ref, candidate_notes)
                requests.append(member)
                jobs[member.request_id] = job_id
            return self._prepare("review", instructions, requests, schema, jobs)

        self._stage("review", batch_key, schema, request)
        return True
