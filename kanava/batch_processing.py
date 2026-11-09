"""Batch model calls with per-passage requests, validation and provenance."""
from __future__ import annotations

from typing import Generic, TypeVar

from .contracts import Model, ModelRequest, PairRevision, ReviewResponse, TokenizationResponse, TranslationResponse
from .errors import KanavaError, fail
from .integrity import digest, json_bytes
from .storage import identity


class TokenizationItem(TokenizationResponse):
    request_id: str


class ReviewItem(ReviewResponse):
    request_id: str


Item = TypeVar("Item", bound=Model)


class BatchResponse(Model, Generic[Item]):
    items: list[Item]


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

    def _prepare(self, operation, instructions, requests, schema):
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
                contexts.append({"request_id": request.request_id, "context": context, **identity_fields})
        first = contexts[0]["context"]
        shared = {key: value for key, value in first.items()
                  if all(key in item["context"] and item["context"][key] == value for item in contexts)}
        for item in contexts:
            item["context"] = {key: value for key, value in item["context"].items() if key not in shared}
        instructions += ("\nProcess every item independently within its surrounding text. "
                         "For each item, use shared context together with its own context. "
                         "Return one result per item in the items array, copying each request_id. "
                         "Never merge, drop or duplicate items.")
        return self.p._request(self.run, operation, None, instructions, {"shared": shared, "items": contexts}, schema)

    def _apply(self, operation, value, execution):
        with self.r.transaction() as db:
            self.p.guard(self.run.job_id)(db)
            parent = self.r.load(db, execution.request_id, ModelRequest, "model_request")
            expected = [item["request_id"] for item in self.r.document(db, parent.context_ref)["items"]]
            outputs = {item.request_id: item for item in value.items}
            if len(outputs) != len(value.items) or set(outputs) != set(expected):
                fail("RESPONSE_ENVELOPE_INVALID", "Return each requested batch item exactly once.")
            if (parent.operation != operation or execution.operation != operation or execution.status != "completed"
                    or execution.exit_code != 0 or not execution.context_verified
                    or not self.w.execution_profile_matches(db, parent.execution_profile_ref, execution.execution_profile_ref)
                    or execution.response_ref != digest(json_bytes(value))):
                fail("RESPONSE_ENVELOPE_INVALID", "The batch differs from its verified execution.")
            parent_ref = self.r.reference(db, execution.attempt_id)
            attempts = []
            for member_id in expected:
                item = outputs[member_id]
                if operation == "tokenization":
                    result = TokenizationResponse(tokens=item.tokens)
                elif operation == "review":
                    result = ReviewResponse(outcome=item.outcome, findings=item.findings)
                else:
                    result = item
                # The original model call and logs are shared. Each projection
                # binds its exact returned member to the native passage request.
                child = execution.model_copy(update={
                    "attempt_id": "attempt_batch_" + digest(parent_ref + ":" + member_id)[:32],
                    "request_id": member_id,
                    "batch_execution_ref": parent_ref,
                    "response_ref": self.r.artifact(db, result),
                    "response_schema_ref": self.r.artifact(db, type(result).model_json_schema()),
                })
                ref = self.r.record(db, child.attempt_id, "execution", child)
                try:
                    if operation == "translation":
                        self.s.translations.commit(member_id, child.attempt_id, result, db=db)
                    else:
                        request = self.r.load(db, member_id, ModelRequest, "model_request")
                        if operation == "tokenization":
                            self.s.projects.tokenize(request.text_version_id, request.segment_id, result.tokens,
                                                     ref, operation_id=member_id, db=db)
                        else:
                            context = self.r.document(db, request.context_ref)
                            pair = PairRevision.model_validate(context["pair"])
                            self.s.editor.review(pair.pair_revision_id, result, "ai", ref, operation_id=member_id,
                                                 proposals=self.p.review_proposals(pair, result, child, db=db), db=db)
                except KanavaError as exc:
                    raise KanavaError(exc.code, f"Batch member {member_id}: {exc.message}",
                                      exc.status, exc.diagnostics) from exc
                attempts.append(child.attempt_id)
            result = {"execution_ref": parent_ref, "member_attempt_ids": attempts}
            self.r.finish_operation(db, parent.request_id, {"attempt_id": execution.attempt_id}, result)
            return result

    def _stage(self, operation, key, instructions, schema, prepare):
        def step(key, request):
            return self.p._step(self.run, key, request, schema, self.profile, self.preflight,
                                lambda value, execution: self._apply(operation, value, execution),
                                recover_timeout=split)

        def split(key, context, instructions):
            items = context["items"]
            if len(items) < 2:
                return None
            # Slice the retained request so members keep their original bindings.
            midpoint = len(items) // 2
            results, timeout = [], None
            for part, subset in enumerate((items[:midpoint], items[midpoint:]), 1):
                try:
                    results.append(step(f"{key}:part:{part}", lambda: self.p._request(
                        self.run, operation, None, instructions, {**context, "items": subset}, schema)))
                except KanavaError as exc:
                    if exc.code != "EXECUTION_TIMEOUT":
                        raise
                    timeout = exc
            if timeout is not None:
                raise timeout
            return {"recovered_parts": results}

        step(f"{operation}:batch:{key}", lambda: self._prepare(operation, instructions, prepare(), schema))

    def tokenize(self, source, segments, key, instructions):
        with self.r.connection() as db:
            missing = [seg for seg in segments if self.w.latest_source_snapshot(db, self.run.text_version_id, seg.segment_id) is None]
        if missing:
            self._stage("tokenization", key, instructions, BatchResponse[TokenizationItem],
                        lambda: [self.p._request(self.run, "tokenization", seg.segment_id, instructions,
                                                 {"whole_source": source.model_dump(), "target_segment": seg.model_dump()},
                                                 TokenizationResponse) for seg in missing])

    def translate(self, segments, key, instructions):
        with self.r.connection() as db:
            missing = [(seg.segment_id, [eid for eid in self.run.edition_ids if self.w.head(db, eid, seg.segment_id) is None])
                       for seg in segments]
        if any(eids for _, eids in missing):
            self._stage("translation", key, instructions, BatchResponse[TranslationResponse],
                        lambda: [self.s.translations.prepare(eids, sid, identity("request_"), self.profile)
                                 for sid, eids in missing if eids])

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
                if not self.p._existing_review(db, pair, policy_ref, notes):
                    missing.append((pair, notes))
        if missing:
            version = digest(json_bytes({"pairs": [p.pair_revision_id for p, _ in candidates], "policy": policy_ref,
                                         "notes": [notes for _, notes in candidates]}))
            self._stage("review", f"{key}:{edition_id}:{version}", instructions, BatchResponse[ReviewItem],
                        lambda: [self.p._review_request(self.run, pair, policy_ref=policy_ref, editorial_notes=notes)
                                 for pair, notes in missing])
