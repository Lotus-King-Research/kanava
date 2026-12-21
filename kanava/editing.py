"""Durable inline drafts, exact suggestion application, history, review and readiness."""

from __future__ import annotations

import json
from contextlib import nullcontext
from difflib import SequenceMatcher
from urllib.parse import urlsplit

from . import passage_options, passage_points
from .contracts import (
    ChangeRecord,
    Diagnostic,
    Draft,
    DraftCommit,
    DraftSave,
    FormattingInput,
    Mark,
    OptionChoice,
    PairRevision,
    PointDecision,
    Proposal,
    ProposalDecision,
    ReadyInput,
    ReviewEvent,
    ReviewResponse,
    SourceTokenAdoption,
    SourceTokenCorrection,
    Token,
    TokenSnapshot,
    TranslationIssue,
    ValidationRecord,
)
from .domain import Workspace
from .errors import KanavaError, fail
from .final_edit import guard_final_edit_proposal
from .integrity import (
    classify,
    digest,
    json_bytes,
    strict_text,
    target_tokens,
    validate_alignment,
    validate_tokens,
)
from .passages import AI_REVIEW, policy_change
from .policies import Policies
from .storage import SHARED_PROJECT, editor_actor, identity, now
from .translation import Translations

REVIEW_RUBRIC = {
    "schema_version": 1,
    "profile_id": "fidelity-review-1",
    "checks": [
        "meaning",
        "unsupported additions",
        "omissions",
        "neighbour contamination",
        "negation",
        "qualifications",
        "names/mantras",
        "ambiguous readings",
        "transliteration",
        "terminology",
        "guidelines",
    ],
}


TERM_FIELDS = (
    'entry_id',
    'collection_id',
    'headword',
    'preferred',
    'aliases',
    'allowed',
    'discouraged',
    'definition',
    'context',
    'mandatory',
)


class Editor:
    def __init__(self, workspace: Workspace, policies: Policies, translations: Translations):
        self.w, self.r, self.p, self.t = workspace, workspace.repo, policies, translations
        self.on_saved = None
        self.ensure_words = (
            None  # (db, version_id, segment_id) -> the source word grouping, made locally if missing.
        )
        self.on_committed = None
        self.review_offer = None
        self.on_reviewed = None
        self.fix_status = None
        self.memory_status = None
        self.realignment = None
        self.word_draft_target = None
        self.settle_notes = (
            None  # (db, project_id, point_id, state, note_ids=None) -> the notes about a point it settled.
        )

    @staticmethod
    def validate_marks(text: str, marks: list[Mark]):
        for mark in marks:
            if not 0 <= mark.start < mark.end <= len(text):
                fail("SCHEMA_INVALID", "A formatting mark extends outside its exact text.")
            if mark.kind == "link":
                if not mark.href or urlsplit(mark.href).scheme.lower() not in {"https", "http", "mailto"}:
                    fail("SCHEMA_INVALID", "Text links must use http, https or mailto.")
            elif mark.href is not None:
                fail("SCHEMA_INVALID", "Only link marks may have a URL.")

    def save_in(self, db, edition_id: str, segment_id: int, request: DraftSave) -> Draft:
        """Validate and save a draft within the caller's transaction."""
        edition = self.w.edition(db, edition_id)
        segment = self.w.segment(db, edition.text_version_id, segment_id)
        current, head = self.w.draft(db, edition_id, segment_id), self.w.head(db, edition_id, segment_id)
        sequence, revision = current["sequence"] if current else 0, head["revision"] if head else 0
        if (sequence, revision) != (request.expected_sequence, request.expected_parent_revision):
            fail(
                "DRAFT_CONFLICT", "This passage changed in another window or after the operation began.", 409
            )
        text = strict_text(request.text)
        self.validate_marks(text, request.marks)
        snapshot_id = request.source_token_snapshot_id
        if snapshot_id is None:
            snapshot_id = (
                current["source_token_snapshot_id"]
                if current
                else head["source_token_snapshot_id"]
                if head
                else None
            )
        if snapshot_id is None:
            snapshot = self.w.latest_source_snapshot(db, edition.text_version_id, segment_id)
            snapshot_id = snapshot.token_snapshot_id if snapshot else None
        diagnostics, valid, alignment = [], False, request.alignment
        if snapshot_id and request.alignment is not None:
            source = self.w.load_snapshot(db, snapshot_id, edition.text_version_id, segment_id, "source")
            validate_tokens(
                segment.source_text, source.tokens, self.w.character(db, source.character_profile_ref)
            )
            tokens = target_tokens(text, edition.target_language, self.w.character(db))
            try:
                diagnostics = validate_alignment(
                    source.tokens, tokens, request.alignment, self.w.phonetic_profiles
                )
                valid = True
            except KanavaError as exc:
                diagnostics = exc.diagnostics or [
                    Diagnostic(code=exc.code, path="alignment", message=str(exc))
                ]
        else:
            diagnostics = [
                Diagnostic(
                    code="ALIGNMENT_INCOMPLETE",
                    path="alignment",
                    message="Text is saved; alignment needs review.",
                )
            ]
        if not valid and not self.w.word_matching(db, edition.project_id):
            alignment, valid, diagnostics = alignment or [], True, []
        actor = editor_actor()
        origin = "agent" if actor == "agent" and request.origin == "human" else request.origin
        if origin not in {"human", "agent"} and request.provenance_ref is None:
            fail("ARTIFACT_DEPENDENCY_MISSING", "Suggestion and memory edits need their retained origin.")
        if request.provenance_ref:
            self.r.content(db, request.provenance_ref)
        previous_row = db.execute(
            'SELECT record_id FROM drafts WHERE edition_id=? AND segment_id=?', (edition_id, segment_id)
        ).fetchone()
        if origin == 'human' or origin == 'agent' and request.provenance_ref is None:
            provenance = {'schema_version': 1, 'kind': origin + '_draft_edit'}
        else:
            provenance = self.r.document(db, request.provenance_ref)
        if request.origin == 'ai_annotation' and actor != 'agent':
            actor = 'translator-ai'
        provenance_ref = self.r.artifact(
            db,
            {
                **provenance,
                'actor': actor,
                'action': request.action,
                'operation_id': request.operation_id,
                'client_id': request.client_id,
                'input_provenance_ref': request.provenance_ref,
                'previous_draft_ref': self.r.reference(db, previous_row[0]) if previous_row else None,
                'previous_pair_ref': self.r.reference(db, head['pair_revision_id']) if head else None,
            },
        )
        draft = Draft(
            project_id=edition.project_id,
            translation_edition_id=edition_id,
            text_version_id=edition.text_version_id,
            segment_id=segment_id,
            client_id=request.client_id,
            sequence=sequence + 1,
            base_revision=revision,
            text=text,
            text_sha256=digest(text),
            source_token_snapshot_id=snapshot_id,
            alignment=alignment,
            alignment_valid=valid,
            diagnostics=diagnostics,
            marks=request.marks,
            origin=origin,
            provenance_ref=provenance_ref,
            updated_at=now(),
        )
        self.write_draft_in(db, draft)
        changed = (
            not head
            or text != head["target_text"]
            or alignment != self._head_alignment(head)
            or snapshot_id != head["source_token_snapshot_id"]
            or [m.model_dump() for m in request.marks] != self.retained_marks(db, head)
        )
        if changed:
            if db.execute(
                "SELECT 1 FROM ready WHERE edition_id=? AND segment_id=? AND ready=1",
                (edition_id, segment_id),
            ).fetchone():
                # What Ready kept belongs to that Ready: an edit that clears it opens those points again.
                self.withdraw_ready_points(db, edition, segment_id, head)
            db.execute(
                "UPDATE ready SET ready=0 WHERE edition_id=? AND segment_id=?", (edition_id, segment_id)
            )
        self.w.audit(
            db,
            edition_id,
            "draft.saved",
            {
                "segment_id": segment_id,
                "sequence": draft.sequence,
                "client_id": request.client_id,
                "action": request.action,
            },
        )
        if self.on_saved:
            self.on_saved(db, edition, draft, current, head)
        return draft

    @staticmethod
    def _head_alignment(head):
        from .contracts import AlignmentGroup

        return [AlignmentGroup.model_validate(g) for g in head["alignment"]]

    def write_draft_in(self, db, draft: Draft):
        """Persist a prepared draft in the caller's transaction."""
        if draft.policy_snapshot_ref is None:
            draft.policy_snapshot_ref = self.p.pin(db, self.w.edition(db, draft.translation_edition_id))
        record_id = identity("draft_")
        self.r.record(db, record_id, "draft", draft)
        db.execute(
            "INSERT INTO drafts VALUES(?,?,?,?,?,?) ON CONFLICT(edition_id,segment_id) DO UPDATE SET "
            "sequence=excluded.sequence,base_revision=excluded.base_revision,data=excluded.data,record_id=excluded.record_id",
            (
                draft.translation_edition_id,
                draft.segment_id,
                draft.sequence,
                draft.base_revision,
                json_bytes(draft).decode(),
                record_id,
            ),
        )
        return record_id

    def save(self, edition_id: str, segment_id: int, request: DraftSave) -> dict:
        if SHARED_PROJECT.get() and request.provenance_ref:
            fail(
                'PROVENANCE_FORBIDDEN',
                'Use a project operation to apply retained suggestions or versions.',
                403,
            )
        payload = {"edition_id": edition_id, "segment_id": segment_id, "request": request.model_dump()}
        with self.r.transaction() as db:
            previous = self.r.operation(db, request.operation_id, payload)
            if previous is not None:
                return previous
            result = self.save_in(db, edition_id, segment_id, request).model_dump()
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def correct_source_tokens(self, edition_id: str, segment_id: int, request: SourceTokenCorrection):
        payload = {'edition_id': edition_id, 'segment_id': segment_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            edition = self.w.edition(db, edition_id)
            segment = self.w.segment(db, edition.text_version_id, segment_id)
            draft, head = self.w.draft(db, edition_id, segment_id), self.w.head(db, edition_id, segment_id)
            sequence, revision = draft['sequence'] if draft else 0, head['revision'] if head else 0
            if (sequence, revision) != (request.expected_sequence, request.expected_parent_revision):
                fail('DRAFT_CONFLICT', 'The translation changed before its word boundaries were saved.', 409)
            preferred = self.w.latest_source_snapshot(db, edition.text_version_id, segment_id)
            snapshot_id = (
                draft['source_token_snapshot_id']
                if draft
                else head['source_token_snapshot_id']
                if head
                else None
            )
            if snapshot_id is None:
                snapshot_id = preferred.token_snapshot_id if preferred else None
            _, preference_version = self.r.setting(
                db, edition.text_version_id, f'source_tokens:{segment_id}', None
            )
            if (
                snapshot_id != request.expected_source_snapshot_id
                or preference_version != request.expected_preference_version
            ):
                fail(
                    'TOKEN_SNAPSHOT_CONFLICT',
                    'The source word grouping changed. Review the current grouping before saving.',
                    409,
                )
            if not request.reason.strip():
                fail('SCHEMA_INVALID', 'Describe the reason for this word grouping.')
            cuts = request.boundaries
            if cuts != sorted(set(cuts)) or any(not 0 < offset < len(segment.source_text) for offset in cuts):
                fail(
                    'TOKEN_SNAPSHOT_INVALID',
                    'Word boundaries must be distinct interior scalar offsets in source order.',
                )
            old = (
                self.w.load_snapshot(db, snapshot_id, edition.text_version_id, segment_id, 'source')
                if snapshot_id
                else None
            )
            if old and cuts == [t.end for t in old.tokens[:-1]]:
                fail('TOKEN_SNAPSHOT_INVALID', 'The proposed word grouping is unchanged.')
            _, manifest_ref = self.w.manifest(db, edition.text_version_id)
            actor = editor_actor()
            provider = 'human' if actor == 'local-user' else 'agent'
            profile_ref = self.r.artifact(
                db,
                {
                    'schema_version': 1,
                    'profile_id': provider + '-source-boundaries-1',
                    'offset_unit': 'unicode-scalar',
                    'canonical_text': 'unchanged',
                    'actor': actor,
                },
            )
            provenance = self.r.artifact(
                db,
                {
                    'schema_version': 1,
                    'kind': 'source_token_correction',
                    'actor': actor,
                    'operation_id': request.operation_id,
                    'reason': request.reason,
                    'translation_edition_id': edition_id,
                    'previous_snapshot_ref': self.r.reference(db, snapshot_id) if snapshot_id else None,
                    'previous_preferred_snapshot_ref': self.r.reference(db, preferred.token_snapshot_id)
                    if preferred
                    else None,
                    'expected_sequence': sequence,
                    'expected_parent_revision': revision,
                    'boundaries': cuts,
                },
            )
            offsets = [0, *cuts, len(segment.source_text)]
            character = self.w.character(db)
            tokens = [
                Token(
                    token_id=i,
                    start=start,
                    end=end,
                    text=segment.source_text[start:end],
                    kind=classify(segment.source_text[start:end], character),
                )
                for i, (start, end) in enumerate(zip(offsets, offsets[1:], strict=False), 1)
            ]
            snapshot = TokenSnapshot(
                token_snapshot_id=identity('tokens_'),
                text_version_id=edition.text_version_id,
                manifest_hash=manifest_ref,
                segment_id=segment_id,
                text_sha256=segment.source_sha256,
                side='source',
                language='bo',
                provider=provider,
                profile_ref=profile_ref,
                character_profile_ref=self.w.character_ref,
                provenance_ref=provenance,
                tokens=tokens,
                created_at=now(),
            )
            self.w.snapshot(db, snapshot, segment.source_text)
            new_preference_version = self.r.save_setting(
                db,
                edition.text_version_id,
                f'source_tokens:{segment_id}',
                {'snapshot_id': snapshot.token_snapshot_id},
                preference_version,
            )
            text = draft['text'] if draft else head['target_text'] if head else ''
            marks = draft['marks'] if draft else self.retained_marks(db, head)
            result = self.save_in(
                db,
                edition_id,
                segment_id,
                DraftSave(
                    client_id=request.client_id,
                    operation_id=request.operation_id,
                    expected_sequence=sequence,
                    expected_parent_revision=revision,
                    text=text,
                    source_token_snapshot_id=snapshot.token_snapshot_id,
                    alignment=None,
                    marks=marks,
                    origin='human',
                    provenance_ref=provenance,
                ),
            )
            self.w.audit(
                db,
                edition.text_version_id,
                'source.tokens.corrected',
                {
                    'segment_id': segment_id,
                    'snapshot_id': snapshot.token_snapshot_id,
                    'previous_snapshot_id': snapshot_id,
                    'reason': request.reason,
                },
            )
            value = {
                'draft': result.model_dump(),
                'source_tokens': snapshot.model_dump(),
                'preference_version': new_preference_version,
            }
            self.r.finish_operation(db, request.operation_id, payload, value)
            return value

    def adopt_source_tokens(self, edition_id: str, segment_id: int, request: SourceTokenAdoption):
        payload = {'edition_id': edition_id, 'segment_id': segment_id, 'request': request.model_dump()}
        with self.r.transaction() as db:
            prior = self.r.operation(db, request.operation_id, payload)
            if prior is not None:
                return prior
            edition = self.w.edition(db, edition_id)
            segment = self.w.segment(db, edition.text_version_id, segment_id)
            draft, head = self.w.draft(db, edition_id, segment_id), self.w.head(db, edition_id, segment_id)
            sequence, revision = draft['sequence'] if draft else 0, head['revision'] if head else 0
            if (sequence, revision) != (request.expected_sequence, request.expected_parent_revision):
                fail(
                    'DRAFT_CONFLICT',
                    'The translation changed. Compare its word groupings again before adopting.',
                    409,
                )
            preferred = self.w.latest_source_snapshot(db, edition.text_version_id, segment_id)
            snapshot_id = (
                draft['source_token_snapshot_id']
                if draft
                else head['source_token_snapshot_id']
                if head
                else None
            )
            shown_id = snapshot_id or (preferred.token_snapshot_id if preferred else None)
            _, preference_version = self.r.setting(
                db, edition.text_version_id, f'source_tokens:{segment_id}', None
            )
            if (
                shown_id != request.expected_source_snapshot_id
                or preference_version != request.expected_preference_version
                or not preferred
                or preferred.token_snapshot_id != request.preferred_snapshot_id
            ):
                fail(
                    'TOKEN_SNAPSHOT_CONFLICT',
                    'The preferred word grouping changed. Reopen Alignment to compare it again.',
                    409,
                )
            if snapshot_id == preferred.token_snapshot_id:
                fail('TOKEN_SNAPSHOT_INVALID', 'This translation already uses the preferred word grouping.')
            validate_tokens(
                segment.source_text, preferred.tokens, self.w.character(db, preferred.character_profile_ref)
            )
            provenance = self.r.artifact(
                db,
                {
                    'schema_version': 1,
                    'kind': 'source_token_adoption',
                    'actor': editor_actor(),
                    'operation_id': request.operation_id,
                    'translation_edition_id': edition_id,
                    'previous_snapshot_ref': self.r.reference(db, snapshot_id) if snapshot_id else None,
                    'adopted_snapshot_ref': self.r.reference(db, preferred.token_snapshot_id),
                    'preference_version': preference_version,
                    'expected_sequence': sequence,
                    'expected_parent_revision': revision,
                },
            )
            result = self.save_in(
                db,
                edition_id,
                segment_id,
                DraftSave(
                    client_id=request.client_id,
                    operation_id=request.operation_id,
                    expected_sequence=sequence,
                    expected_parent_revision=revision,
                    text=draft['text'] if draft else head['target_text'] if head else '',
                    marks=draft['marks'] if draft else self.retained_marks(db, head),
                    source_token_snapshot_id=preferred.token_snapshot_id,
                    alignment=None,
                    origin='human',
                    provenance_ref=provenance,
                ),
            )
            self.w.audit(
                db,
                edition_id,
                'source.tokens.adopted',
                {
                    'segment_id': segment_id,
                    'snapshot_id': preferred.token_snapshot_id,
                    'previous_snapshot_id': snapshot_id,
                },
            )
            value = {
                'draft': result.model_dump(),
                'source_tokens': preferred.model_dump(),
                'preference_version': preference_version,
            }
            self.r.finish_operation(db, request.operation_id, payload, value)
            return value

    def commit_in(
        self,
        db,
        edition_id: str,
        segment_id: int,
        request: DraftCommit,
        *,
        translation_issues: list[TranslationIssue] | None = None,
        queue_review: bool = True,
        linked_draft: Draft | None = None,
    ) -> PairRevision:
        """Validate and commit the draft within the caller's transaction."""
        edition = self.w.edition(db, edition_id)
        segment = self.w.segment(db, edition.text_version_id, segment_id)
        draft_data, head = self.w.draft(db, edition_id, segment_id), self.w.head(db, edition_id, segment_id)
        if not draft_data or (draft_data["sequence"], head["revision"] if head else 0) != (
            request.expected_sequence,
            request.expected_parent_revision,
        ):
            fail("DRAFT_CONFLICT", "The draft or accepted revision changed before this save completed.", 409)
        draft = linked_draft or Draft.model_validate(draft_data)
        word_matching = self.w.word_matching(db, edition.project_id)
        if not word_matching and not draft.source_token_snapshot_id and self.ensure_words:
            draft.source_token_snapshot_id = self.ensure_words(
                db, edition.text_version_id, segment_id
            ).token_snapshot_id
        if not draft.source_token_snapshot_id or draft.alignment is None and word_matching:
            fail("ALIGNMENT_INCOMPLETE", "Draft saved. Complete alignment before accepting the revision.")
        source = self.w.load_snapshot(
            db, draft.source_token_snapshot_id, edition.text_version_id, segment_id, "source"
        )
        validate_tokens(
            segment.source_text, source.tokens, self.w.character(db, source.character_profile_ref)
        )
        tokens = target_tokens(draft.text, edition.target_language, self.w.character(db))
        if word_matching:
            notices = validate_alignment(source.tokens, tokens, draft.alignment, self.w.phonetic_profiles)
            if linked_draft:
                draft.diagnostics = notices
        else:
            # Word matching is off for this project: links that validate are kept, and none are required.
            try:
                notices = validate_alignment(
                    source.tokens, tokens, draft.alignment or [], self.w.phonetic_profiles
                )
            except KanavaError:
                draft.alignment, notices = [], []
            draft.alignment, draft.alignment_valid, draft.diagnostics = draft.alignment or [], True, []
        _, manifest_ref = self.w.manifest(db, edition.text_version_id)
        candidate = {"schema_version": 1, "draft": draft.model_dump(), "operation": request.model_dump()}
        if not word_matching:
            candidate["word_matching"] = "off"
        if translation_issues is not None:
            source_ids = {token.token_id for token in source.tokens if token.kind != 'whitespace'}
            if any(not set(issue.source_token_ids) <= source_ids for issue in translation_issues):
                fail(
                    'ALIGNMENT_REFERENCE_INVALID',
                    'A translation issue references an unavailable source token.',
                )
            candidate['translation_issues'] = [issue.model_dump() for issue in translation_issues]
        candidate_ref = self.r.artifact(db, candidate)
        target = TokenSnapshot(
            token_snapshot_id=identity("tokens_"),
            text_version_id=edition.text_version_id,
            manifest_hash=manifest_ref,
            segment_id=segment_id,
            text_sha256=digest(draft.text),
            side="target",
            language=edition.target_language,
            provider="unicode",
            profile_ref=self.w.target_profile(db, edition.target_language),
            character_profile_ref=self.w.character_ref,
            provenance_ref=candidate_ref,
            tokens=tokens,
            created_at=now(),
        )
        self.w.snapshot(db, target, draft.text)
        request_id, attempt_id = None, None
        if draft.origin == "accepted_suggestion":
            origin = self.r.document(db, draft.provenance_ref)
            if origin.get("kind") != "suggestion_acceptance" or not origin.get("proposal_ids"):
                fail("ARTIFACT_DEPENDENCY_MISSING", "The suggestion acceptance origin is incomplete.")
            for proposal_id in origin["proposal_ids"]:
                proposal = self.r.load(db, proposal_id, Proposal, "proposal")
                if (proposal.translation_edition_id, proposal.segment_id) != (edition_id, segment_id):
                    fail("TARGET_MISMATCH", "Accepted suggestion belongs to another passage.")
                if proposal.request_id:
                    request_id, attempt_id = proposal.request_id, proposal.attempt_id
        if draft.origin == "memory_reuse":
            origin = self.r.document(db, draft.provenance_ref)
            kind = origin.get("kind")
            if kind == "edition_duplication":
                record_id, record_ref = origin.get("source_record_id"), origin.get("source_record_ref")
                record_kinds = {"draft", "pair_revision"}
            elif kind == "memory_reuse":
                record_id, record_ref = origin.get("memory_record_id"), origin.get("memory_record_ref")
                record_kinds = {"draft", "pair_revision", "proposal"}
            else:
                fail(
                    "ARTIFACT_DEPENDENCY_MISSING", "Memory reuse requires the original translation revision."
                )
            if kind == "memory_reuse" and not record_id:
                self.r.load(db, origin.get("pair_revision_id", ""), PairRevision, "pair_revision")
            else:
                if self.r.reference(db, record_id) != record_ref:
                    fail("HASH_MISMATCH", "Memory origin differs from its retained translation.")
                record = db.execute("SELECT kind FROM records WHERE id=?", (record_id,)).fetchone()
                if not record or record[0] not in record_kinds:
                    fail("ARTIFACT_DEPENDENCY_MISSING", "Memory origin must be a retained translation.")
        policy_ref = self.p.pin(db, edition)
        change = ChangeRecord(
            change_id=identity("change_"),
            idempotency_key=request.operation_id,
            actor=editor_actor(),
            kind=draft.origin,
            before_ref=self.r.reference(db, head["pair_revision_id"]) if head else None,
            after_ref=candidate_ref,
            lineage_ref=draft.provenance_ref,
            expected_parent_revision=request.expected_parent_revision,
            expected_draft_sequence=request.expected_sequence,
            created_at=now(),
        )
        change_ref = self.r.record(db, change.change_id, "change", change)
        validation = ValidationRecord(
            validation_record_id=identity("validation_"),
            candidate_ref=candidate_ref,
            operation_id=request.operation_id,
            validator_profile_ref=self.w.validator_ref,
            dependency_refs=[
                manifest_ref,
                self.r.reference(db, source.token_snapshot_id),
                self.r.reference(db, target.token_snapshot_id),
                policy_ref,
            ],
            result="pass",
            diagnostics=notices,
            created_at=now(),
        )
        self.r.record(db, validation.validation_record_id, "validation", validation)
        issues = (
            translation_issues
            if translation_issues is not None
            else head["translation_issues"]
            if head and head["source_token_snapshot_id"] == source.token_snapshot_id
            else []
        )
        pair = PairRevision(
            pair_revision_id=identity("pair_"),
            project_id=edition.project_id,
            translation_edition_id=edition_id,
            target_language=edition.target_language,
            source_edition_id=edition.source_edition_id,
            text_version_id=edition.text_version_id,
            segment_id=segment_id,
            manifest_hash=manifest_ref,
            source_sha256=segment.source_sha256,
            revision=request.expected_parent_revision + 1,
            parent_revision=request.expected_parent_revision,
            origin=draft.origin,
            change_record_ref=change_ref,
            request_id=request_id,
            attempt_id=attempt_id,
            source_token_snapshot_id=source.token_snapshot_id,
            target_token_snapshot_id=target.token_snapshot_id,
            target_text=draft.text,
            alignment=draft.alignment,
            translation_issues=issues,
            policy_snapshot_ref=policy_ref,
            validation_record_id=validation.validation_record_id,
            created_at=now(),
            # The translator's other wordings stay offered while the accepted wording stands; new wording
            # brings its own.
            translation_options=passage_options.carried(
                head.get("translation_options") or [], head["translation_issues"], issues
            )
            if head
            and head["target_text"] == draft.text
            and head["source_token_snapshot_id"] == source.token_snapshot_id
            else [],
        )
        self.t.append_pair(db, pair)
        # Retain rich-text marks as their own exact revision-bound artifact, without changing pair semantics.
        self.r.record(
            db,
            pair.pair_revision_id + "_marks",
            "target_marks",
            {
                "schema_version": 1,
                "pair_revision_id": pair.pair_revision_id,
                "marks": [m.model_dump() for m in draft.marks],
            },
        )
        draft.sequence += 1
        draft.base_revision, draft.updated_at = pair.revision, now()
        self.write_draft_in(db, draft)
        # A person's change to an accepted translation starts no review: one runs when they ask for it
        # (Pipeline.review_passage). A passage's first translation, and wording an agent or Kanava accepts,
        # has been read by no one, so its review follows.
        if self.on_committed and queue_review and not (head and editor_actor() == "local-user"):
            self.on_committed(db, pair, draft.sequence)
        return pair

    def commit(self, edition_id: str, segment_id: int, request: DraftCommit):
        payload = {"edition_id": edition_id, "segment_id": segment_id, "request": request.model_dump()}
        try:
            with self.r.transaction() as db:
                previous = self.r.operation(db, request.operation_id, payload)
                if previous is not None:
                    return previous
                pair = self.commit_in(db, edition_id, segment_id, request)
                result = {"revision": pair.model_dump(), "draft": self.w.draft(db, edition_id, segment_id)}
                self.r.finish_operation(db, request.operation_id, payload, result)
                return result
        except KanavaError as exc:
            self.t.reject(request.operation_id, payload, exc)
            raise

    def add_proposal(self, proposal: Proposal) -> dict:
        with self.r.transaction() as db:
            return self.add_proposal_in(db, proposal)

    def add_proposal_in(self, db, proposal: Proposal) -> dict:
        edition = self.w.edition(db, proposal.translation_edition_id)
        if (edition.project_id, edition.text_version_id) != (proposal.project_id, proposal.text_version_id):
            fail("TARGET_MISMATCH", "Suggestion belongs to a different edition or source.")
        self.w.segment(db, edition.text_version_id, proposal.segment_id)
        self.r.content(db, proposal.policy_snapshot_ref)
        if bool(proposal.request_id) != bool(proposal.attempt_id):
            fail("SCHEMA_INVALID", "AI suggestions require both their request and execution identity.")
        if proposal.attempt_id:
            attempt = self.r.load(db, proposal.attempt_id, kind="execution")
            if attempt["request_id"] != proposal.request_id:
                fail("RESPONSE_ENVELOPE_INVALID", "Suggestion execution has a different request identity.")
        self.r.record(db, proposal.proposal_id, "proposal", proposal)
        head, draft = (
            self.w.head(db, proposal.translation_edition_id, proposal.segment_id),
            self.w.draft(db, proposal.translation_edition_id, proposal.segment_id),
        )
        text = draft["text"] if draft else head["target_text"] if head else ""
        current = (head["revision"] if head else 0, draft["sequence"] if draft else 0, digest(text))
        base = (proposal.base_revision, proposal.base_draft_sequence, proposal.base_text_sha256)
        db.execute(
            "INSERT OR IGNORE INTO proposal_state VALUES(?,?,?,?,?)",
            (
                proposal.proposal_id,
                proposal.translation_edition_id,
                proposal.segment_id,
                "pending" if current == base else "conflicted",
                now(),
            ),
        )
        return proposal.model_dump()

    def decide(self, request: ProposalDecision) -> dict:
        try:
            with self.r.transaction() as db:
                return self.decide_in(db, request)
        except KanavaError as exc:
            if exc.code == "PROPOSAL_STALE":
                with self.r.transaction() as db:
                    for pid in request.proposal_ids:
                        db.execute(
                            (
                                "UPDATE proposal_state SET state='conflicted',updated_at=? WHERE "
                                "proposal_id=? AND state='pending'"
                            ),
                            (now(), pid),
                        )
            raise

    def decline_in(self, db, edition_id, proposal_ids):
        """Keep the current wording instead of these suggestions."""
        for proposal_id in proposal_ids:
            db.execute(
                "UPDATE proposal_state SET state='declined',updated_at=? WHERE proposal_id=?",
                (now(), proposal_id),
            )
            self.w.audit(db, edition_id, "proposal.declined", {"proposal_id": proposal_id})

    def restore_in(self, db, edition_id, proposal_ids):
        """Offer again suggestions a kept point declined, when that point is reopened."""
        for proposal_id in proposal_ids:
            if db.execute(
                (
                    "UPDATE proposal_state SET state='pending',updated_at=? WHERE proposal_id=? AND "
                    "state='declined'"
                ),
                (now(), proposal_id),
            ).rowcount:
                self.w.audit(db, edition_id, "proposal.reopened", {"proposal_id": proposal_id})

    def _suggestions(self, db, edition_id, segment_id):
        rows = db.execute(
            "SELECT proposal_id,state FROM proposal_state WHERE edition_id=? AND segment_id=? ORDER BY rowid",
            (edition_id, segment_id),
        ).fetchall()
        return [
            {**self.r.load(db, proposal_id, kind="proposal"), "state": state} for proposal_id, state in rows
        ]

    def decide_in(self, db, request: ProposalDecision) -> dict:
        """Apply native proposals inside a caller's guarded transaction."""
        previous = self.r.operation(db, request.operation_id, request)
        if previous is not None:
            return previous
        if len(set(request.proposal_ids)) != len(request.proposal_ids):
            fail("PROPOSAL_AMBIGUOUS", "A suggestion appears more than once in this selection.")
        proposals = [self.r.load(db, pid, Proposal, "proposal") for pid in request.proposal_ids]
        states = [
            db.execute("SELECT state FROM proposal_state WHERE proposal_id=?", (pid,)).fetchone()
            for pid in request.proposal_ids
        ]
        if any(s is None or s[0] not in {"pending", "conflicted"} for s in states):
            fail("PROPOSAL_STALE", "One of these suggestions already has a decision.", 409)
        if request.decision == "decline":
            self.decline_in(db, proposals[0].translation_edition_id, request.proposal_ids)
            result = {"decision": "declined", "proposal_ids": request.proposal_ids}
        else:
            first = proposals[0]
            binding = (
                first.translation_edition_id,
                first.text_version_id,
                first.segment_id,
                first.base_revision,
                first.base_draft_sequence,
                first.base_text_sha256,
            )
            if any(
                (
                    p.translation_edition_id,
                    p.text_version_id,
                    p.segment_id,
                    p.base_revision,
                    p.base_draft_sequence,
                    p.base_text_sha256,
                )
                != binding
                for p in proposals
            ):
                fail("PROPOSAL_AMBIGUOUS", "A batch must refer to the same passage and exact edit base.", 409)
            edition_id, segment_id = first.translation_edition_id, first.segment_id
            current, head = self.w.draft(db, edition_id, segment_id), self.w.head(db, edition_id, segment_id)
            text = current["text"] if current else head["target_text"] if head else ""
            revision, sequence = head["revision"] if head else 0, current["sequence"] if current else 0
            if (revision, sequence, digest(text)) != (
                first.base_revision,
                first.base_draft_sequence,
                first.base_text_sha256,
            ):
                fail(
                    "PROPOSAL_STALE",
                    (
                        "The passage changed since this suggestion was generated. Regenerate it against the "
                        "current text."
                    ),
                    409,
                )
            ordered = sorted(proposals, key=lambda p: (p.start, p.end, p.proposal_id))
            final_edit = False
            for index, proposal in enumerate(ordered):
                final_edit |= guard_final_edit_proposal(db, self.w, self.p, proposal)
                if (
                    not 0 <= proposal.start <= proposal.end <= len(text)
                    or text[proposal.start : proposal.end] != proposal.old_text
                ):
                    fail("PROPOSAL_STALE", "The suggestion's exact text range no longer matches.", 409)
                if index and proposal.start <= ordered[index - 1].end:
                    # Adjacent nonempty replacements are compatible; competing boundary insertions aren't.
                    previous_p = ordered[index - 1]
                    if (
                        proposal.start < previous_p.end
                        or proposal.start == proposal.end
                        or previous_p.start == previous_p.end
                    ):
                        fail(
                            "PROPOSAL_AMBIGUOUS",
                            "Selected suggestion ranges overlap or insert at the same boundary.",
                            409,
                        )
            new_text = text
            for proposal in reversed(ordered):
                new_text = new_text[: proposal.start] + proposal.new_text + new_text[proposal.end :]
            provenance = self.r.artifact(
                db,
                {
                    "schema_version": 1,
                    "kind": "suggestion_acceptance",
                    "proposal_ids": request.proposal_ids,
                    "operation_id": request.operation_id,
                    "actor": editor_actor(),
                    "before": text,
                    "after": new_text,
                },
            )
            # Exact full-passage suggestions may carry a complete mapping; partial edits require realignment.
            full = len(proposals) == 1 and first.start == 0 and first.end == len(text)
            alignment = first.proposed_alignment if full else None
            marks = [
                Mark.model_validate(m)
                for m in (current["marks"] if current else self.retained_marks(db, head))
            ]
            adjusted = []
            if marks and full and final_edit:
                adjusted = self.carry_marks(db, edition_id, marks, text, new_text)
            else:
                for mark in marks:
                    if any(
                        p.start < mark.end
                        and p.end > mark.start
                        or p.start == p.end
                        and mark.start < p.start < mark.end
                        for p in proposals
                    ):
                        continue
                    shift = sum(len(p.new_text) - (p.end - p.start) for p in proposals if p.end <= mark.start)
                    adjusted.append(
                        mark.model_copy(update={"start": mark.start + shift, "end": mark.end + shift})
                    )
            draft = self.save_in(
                db,
                edition_id,
                segment_id,
                DraftSave(
                    client_id=request.client_id,
                    operation_id=request.operation_id,
                    expected_sequence=sequence,
                    expected_parent_revision=revision,
                    text=new_text,
                    source_token_snapshot_id=first.source_token_snapshot_id,
                    alignment=alignment,
                    marks=adjusted,
                    origin="accepted_suggestion",
                    provenance_ref=provenance,
                ),
            )
            for proposal in proposals:
                db.execute(
                    "UPDATE proposal_state SET state='accepted',updated_at=? WHERE proposal_id=?",
                    (now(), proposal.proposal_id),
                )
                self.w.audit(
                    db,
                    edition_id,
                    "proposal.accepted",
                    {"proposal_id": proposal.proposal_id, "draft_sequence": draft.sequence},
                )
            result = {
                "decision": "accepted",
                "draft": draft.model_dump(),
                "proposal_ids": request.proposal_ids,
            }
        self.r.finish_operation(db, request.operation_id, request, result)
        return result

    def carry_marks(self, db, edition_id: str, marks: list[Mark], text: str, new_text: str) -> list[Mark]:
        """The marks of `text` that stay on the words `new_text` keeps; a changed word keeps none."""
        language = self.w.edition(db, edition_id).target_language
        profile = self.w.character(db)
        before, after = target_tokens(text, language, profile), target_tokens(new_text, language, profile)
        # Match whole words so a shared letter cannot inherit a changed word's formatting.
        blocks = SequenceMatcher(None, [t.text for t in before], [t.text for t in after], autojunk=False)
        adjusted = []
        for old, new, size in blocks.get_matching_blocks()[:-1]:
            start, end = before[old].start, before[old + size - 1].end
            shift = after[new].start - start
            for mark in marks:
                left, right = max(mark.start, start), min(mark.end, end)
                if left < right:
                    adjusted.append(mark.model_copy(update={"start": left + shift, "end": right + shift}))
        return adjusted

    def options_in(self, db, head, reviews=None):
        """The other wordings offered for the accepted wording (passage_options.py)."""
        if not head:
            return []
        return passage_options.options(
            head, self._reviews(db, head["pair_revision_id"]) if reviews is None else reviews
        )

    def take_option(self, edition_id: str, segment_id: int, request: OptionChoice):
        """Make one of the passage's options its working draft, or its accepted wording again (option_id
        null).

        Like any edit it is an undoable draft attributed to whoever takes it; it clears Ready and is never
        Ready itself. The words the option shares with the current draft keep their formatting."""
        payload = {"edition_id": edition_id, "segment_id": segment_id, "request": request.model_dump()}
        with self.r.transaction() as db:
            previous = self.r.operation(db, request.operation_id, payload)
            if previous is not None:
                return previous
            head, current = self.w.head(db, edition_id, segment_id), self.w.draft(db, edition_id, segment_id)
            if not head:
                fail("NOT_FOUND", "This passage has no accepted wording to offer other wordings for.", 404)
            if head["revision"] != request.expected_parent_revision:
                fail(
                    "DRAFT_CONFLICT",
                    "This passage changed in another window or after the operation began.",
                    409,
                )
            before = current["text"] if current else head["target_text"]
            if request.option_id is None:
                chosen, text, alignment = None, head["target_text"], self._head_alignment(head)
                marks = [Mark.model_validate(m) for m in self.retained_marks(db, head)]
            else:
                chosen = next(
                    (o for o in self.options_in(db, head) if o["option_id"] == request.option_id), None
                )
                if chosen is None:
                    fail("OPTION_UNAVAILABLE", "This wording is no longer offered for the passage.", 409)
                text, alignment = chosen["text"], None
                marks = self.carry_marks(
                    db,
                    edition_id,
                    [
                        Mark.model_validate(m)
                        for m in (current["marks"] if current else self.retained_marks(db, head))
                    ],
                    before,
                    text,
                )
            provenance = self.r.artifact(
                db,
                {
                    "schema_version": 1,
                    "kind": "option_choice",
                    "option_id": request.option_id,
                    "offered_for": head["pair_revision_id"],
                    "by": chosen["by"] if chosen else None,
                    "before": before,
                    "after": text,
                },
            )
            draft = self.save_in(
                db,
                edition_id,
                segment_id,
                DraftSave(
                    operation_id=identity("option_"),
                    client_id=request.client_id,
                    expected_sequence=request.expected_sequence,
                    expected_parent_revision=request.expected_parent_revision,
                    text=text,
                    alignment=alignment,
                    source_token_snapshot_id=head["source_token_snapshot_id"],
                    marks=marks,
                    origin="accepted_suggestion" if chosen else "human",
                    provenance_ref=provenance,
                ),
            )
            result = draft.model_dump()
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def formatting(self, version_id: str, segment_id: int, request: FormattingInput):
        payload = {"text_version_id": version_id, "segment_id": segment_id, "request": request.model_dump()}
        with self.r.transaction() as db:
            previous = self.r.operation(db, request.operation_id, payload)
            if previous is not None:
                return previous
            segment = self.w.segment(db, version_id, segment_id)
            key = f"formatting:{segment_id}"
            old, revision = self.r.setting(db, version_id, key, {"formatting": segment.initial_formatting})
            if revision != request.expected_revision or old["formatting"] != request.old_formatting:
                fail("FORMATTING_CONFLICT", "Formatting changed since this passage was opened.", 409)
            if request.old_formatting == request.new_formatting:
                fail("FORMATTING_AUDIT_REQUIRED", "The formatting action makes no change.")
            result = {"formatting": request.new_formatting, "formatting_revision": revision + 1}
            self.r.save_setting(db, version_id, key, result, revision)
            self.w.audit(
                db,
                version_id,
                "formatting.changed",
                {
                    "segment_id": segment_id,
                    "formatting_revision": revision + 1,
                    "expected_parent_formatting_revision": revision,
                    "old_formatting": request.old_formatting,
                    "new_formatting": request.new_formatting,
                    "reason": request.reason,
                },
            )
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def review(
        self,
        pair_id: str,
        response: ReviewResponse,
        reviewer_kind: str,
        execution_ref: str | None = None,
        operation_id: str | None = None,
        guard=None,
        proposals: list[Proposal] | None = None,
        *,
        db=None,
    ):
        payload = {
            "pair_id": pair_id,
            "response": response.model_dump(),
            "reviewer_kind": reviewer_kind,
            "execution_ref": execution_ref,
            "proposals": [p.model_dump() for p in proposals or []],
        }
        with nullcontext(db) if db is not None else self.r.transaction() as db:
            if guard:
                guard(db)
            if operation_id:
                prior = self.r.operation(db, operation_id, payload)
                if prior is not None:
                    return prior
            result = self._review(db, pair_id, response, reviewer_kind, execution_ref).model_dump()
            for proposal in proposals or []:
                self.add_proposal_in(db, proposal)
            if operation_id:
                self.r.finish_operation(db, operation_id, payload, result)
            return result

    def _review(
        self, db, pair_id: str, response: ReviewResponse, reviewer_kind: str, execution_ref: str | None
    ):
        pair = self.r.load(db, pair_id, PairRevision, "pair_revision")
        policy_ref = None
        reviewer_id = editor_actor()
        if reviewer_kind == "ai":
            if not execution_ref:
                fail("ARTIFACT_DEPENDENCY_MISSING", "AI review requires its retained execution.")
            execution = self.r.document(db, execution_ref)
            reviewer_id = (
                execution["requested_model"]
                if execution.get("transport") in {"cli", "gemini", "antigravity", "claude"}
                else "codex-cli"
            )
            if execution.get("status") != "completed" or not execution.get("context_verified"):
                fail("EXECUTION_INCOMPLETE", "Review execution did not verify its full context.")
            if execution.get("response_ref") != digest(json_bytes(response)):
                fail("RESPONSE_ENVELOPE_INVALID", "The review differs from the retained execution response.")
            request = self.r.load(db, execution["request_id"], kind="model_request")
            context = self.r.document(db, request["context_ref"])
            if context.get("pair", {}).get("pair_revision_id") != pair_id:
                fail("TARGET_MISMATCH", "The review execution belongs to another translation revision.")
            if context.get("policy"):
                policy_ref = self.r.artifact(db, context["policy"])
        else:
            if reviewer_id != 'local-user':
                fail('HUMAN_REVIEW_REQUIRED', 'A human editor must record a human review.', 403)
            policy_ref = self.p.pin(db, self.w.edition(db, pair.translation_edition_id))
        source = self.w.load_snapshot(
            db, pair.source_token_snapshot_id, pair.text_version_id, pair.segment_id, "source"
        )
        source_ids = {t.token_id for t in source.tokens}
        for finding in response.findings:
            if not set(finding.source_token_ids) <= source_ids or any(
                not 0 <= s.start <= s.end <= len(pair.target_text) for s in finding.target_spans
            ):
                fail("ALIGNMENT_REFERENCE_INVALID", "A review finding points outside this revision's text.")
        event = ReviewEvent(
            review_event_id=identity("review_"),
            pair_revision_id=pair_id,
            revision_sha256=self.r.reference(db, pair_id),
            review_sequence=1,
            reviewer_kind=reviewer_kind,
            reviewer_id=reviewer_id,
            rubric_profile_ref=self.r.artifact(db, REVIEW_RUBRIC),
            policy_snapshot_ref=policy_ref,
            outcome=response.outcome,
            findings=response.findings,
            execution_ref=execution_ref,
            created_at=now(),
        )
        return self.record_review(db, event)

    def record_review(self, db, event):
        pair_id = event.pair_revision_id
        sequence = (
            db.execute(
                "SELECT count(*) FROM events WHERE entity_id=? AND kind='review.created'", (pair_id,)
            ).fetchone()[0]
            + 1
        )
        event.review_sequence = sequence
        self.r.record(db, event.review_event_id, "review", event)
        self.w.audit(
            db,
            pair_id,
            "review.created",
            {"review_event_id": event.review_event_id, "review_sequence": sequence},
        )
        if self.on_reviewed:
            self.on_reviewed(db, event.model_dump())
        return event

    def _reviews(self, db, pair_id: str):
        rows = db.execute(
            "SELECT artifact_ref FROM events WHERE entity_id=? AND kind='review.created' ORDER BY sequence",
            (pair_id,),
        ).fetchall()
        reviews = [
            self.r.load(db, self.r.document(db, row[0])["review_event_id"], kind="review") for row in rows
        ]
        if not reviews:
            return reviews
        pair = self.r.load(db, pair_id, PairRevision, "pair_revision")
        edition = self.w.edition(db, pair.translation_edition_id)
        source = self.w.segment(db, pair.text_version_id, pair.segment_id).source_text
        current = self.p.effective(db, edition)
        for review in reviews:
            ref = review.get('policy_snapshot_ref')
            retained = self.r.document(db, ref) if ref else None
            if retained is None and review['reviewer_kind'] == 'ai' and review['execution_ref']:
                execution = self.r.document(db, review['execution_ref'])
                request = self.r.load(db, execution['request_id'], kind='model_request')
                retained = self.r.document(db, request['context_ref']).get('policy')
                ref = digest(json_bytes(retained)) if retained else None
            review['policy_snapshot_ref'] = ref
            review['policy_outdated'] = (
                self.p.currency(retained, source) != self.p.currency(current, source) if retained else None
            )
            # Still current, though the guidelines were reworded since: it counts as it did, and a review
            # under the new text can be asked for (Pipeline.review_offer).
            review['policy_reworded'] = (
                not review['policy_outdated']
                and self.p.fingerprint(retained, source) != self.p.fingerprint(current, source)
                if retained
                else None
            )
            # What changed: the passage's own glossary terms, or instructions the edition says once (weak
            # spots T6).
            review['policy_change'] = (
                policy_change(retained, current, source) if review['policy_outdated'] else None
            )
            review['policy_collections'] = (
                [{'name': c['name'], 'revision': c['revision']} for c in retained['collections']]
                if retained
                else []
            )
        # Only the latest review of each kind is current; an earlier one is history, readable but no longer
        # owed.
        latest = {review['reviewer_kind']: review['review_event_id'] for review in reviews}
        for review in reviews:
            review['superseded'] = latest[review['reviewer_kind']] != review['review_event_id']
        return reviews

    def _unaccepted_draft(self, db, head, draft):
        return bool(
            draft
            and (
                not head
                or draft["text"] != head["target_text"]
                or draft["alignment"] != head["alignment"]
                or draft["source_token_snapshot_id"] != head["source_token_snapshot_id"]
                or not draft["alignment_valid"]
                or draft["marks"] != self.retained_marks(db, head)
            )
        )

    def _accept_ready_draft(self, db, edition, segment_id, head, draft, request, operation_id):
        if edition.purpose != 'readable' or edition.archived:
            fail('TARGET_MISMATCH', 'Open the active Readable edition to approve a draft.')
        acceptance = request.accept_draft
        if (
            not self._unaccepted_draft(db, head, draft)
            or not draft['text'].strip()
            or draft['sequence'] != acceptance.sequence
            or (head['revision'] if head else 0) != request.revision
        ):
            fail(
                'DRAFT_CONFLICT',
                'The Readable draft changed. Review the current draft before marking Ready.',
                409,
            )
        linked = Draft.model_validate(draft)
        uncertainties = []
        if acceptance.alignment_request_id:
            uncertainties = self.realignment.accept_for_ready(
                db, linked, acceptance.alignment_request_id, operation_id
            )
        if self.w.word_matching(db, edition.project_id) and not (
            linked.alignment_valid and linked.alignment and linked.source_token_snapshot_id
        ):
            fail('ALIGNMENT_INCOMPLETE', 'Wait for word links for this draft before marking Ready.')
        pair = self.commit_in(
            db,
            edition.translation_edition_id,
            segment_id,
            DraftCommit(
                operation_id=operation_id,
                expected_sequence=acceptance.sequence,
                expected_parent_revision=request.revision,
                reason='Accepted when marked Ready',
            ),
            linked_draft=linked,
        )
        return pair.model_dump(), uncertainties

    def ready(self, edition_id: str, segment_id: int, request: ReadyInput, operation_id: str):
        # Ready is an explicit human review contract, including direct service callers.
        if request.ready and editor_actor() != "local-user":
            fail("HUMAN_REVIEW_REQUIRED", "A human editor must mark this passage Ready.", 403)
        payload = {"edition_id": edition_id, "segment_id": segment_id, "request": request.model_dump()}
        with self.r.transaction() as db:
            previous = self.r.operation(db, operation_id, payload)
            if previous is not None:
                return previous
            edition = self.w.edition(db, edition_id)
            head, draft = self.w.head(db, edition_id, segment_id), self.w.draft(db, edition_id, segment_id)
            uncertainties = []
            if request.accept_draft:
                head, uncertainties = self._accept_ready_draft(
                    db, edition, segment_id, head, draft, request, operation_id
                )
            elif head is None or head["revision"] != request.revision:
                fail(
                    "REVISION_CONFLICT", "Ready must refer to the current accepted translation revision.", 409
                )
            elif self._unaccepted_draft(db, head, draft):
                fail(
                    "ALIGNMENT_INCOMPLETE",
                    "The unaccepted draft must be resolved before marking this passage Ready.",
                )
            source = self.w.segment(db, edition.text_version_id, segment_id).source_text
            status = self.p.status(db, edition, source, head["policy_snapshot_ref"])
            reviews = self._reviews(db, head["pair_revision_id"])
            latest = {review["reviewer_kind"]: review for review in reviews}
            current = self.points_in(
                db, edition, segment_id, head, source=source, reviews=reviews, status=status
            )
            issues = passage_points.unanswered_issues(head, current)
            findings = bool(
                issues
                or status["outdated"]
                or status["conflicts"]
                or any(r["outcome"] != "pass" or r["findings"] for r in latest.values())
            )
            validation = self.r.load(db, head["validation_record_id"], ValidationRecord, "validation")
            findings |= bool(validation.diagnostics)
            terminology = self.p.checks(self.p.effective(db, edition), source, head["target_text"])
            findings |= bool(terminology or uncertainties)
            if request.ready and findings and not request.acknowledge_findings:
                if request.accept_draft:
                    diagnostics = list(validation.diagnostics)
                    for code, path, messages in (
                        ('ALIGNMENT_UNCERTAIN', 'alignment', uncertainties),
                        ('TRANSLATION_ISSUE', 'translation', [issue['note'] for issue in issues]),
                        (
                            'POLICY_REVIEW',
                            'policy',
                            [finding['message'] for finding in status['conflicts'] + terminology],
                        ),
                    ):
                        diagnostics.extend(
                            Diagnostic(code=code, path=path, message=message, severity='notice')
                            for message in messages
                        )
                    raise KanavaError(
                        "REVIEW_ACKNOWLEDGEMENT_REQUIRED",
                        "Review the outstanding findings and acknowledge them when marking Ready.",
                        409,
                        diagnostics,
                    )
                fail(
                    "REVIEW_ACKNOWLEDGEMENT_REQUIRED",
                    "Review the outstanding findings and acknowledge them when marking Ready.",
                    409,
                )
            policy_ref = self.p.pin(db, edition)
            pair_ref = self.r.reference(db, head["pair_revision_id"])
            event_id = self.record_ready(
                db,
                edition,
                segment_id,
                head["revision"],
                pair_ref,
                policy_ref,
                ready=request.ready,
                acknowledge_findings=request.acknowledge_findings,
            )
            # Ready keeps the wording: what is still open is recorded as kept by it, and withdrawing Ready
            # withdraws that.
            kept = []
            basis = self._basis(db, head)
            if request.ready:
                kept = passage_points.keep_open(
                    self.r, self.w, db, edition_id, segment_id, pair_ref, current, event_id, basis
                )
            else:
                passage_points.withdraw_ready(
                    self.r, self.w, db, edition_id, segment_id, pair_ref, current, basis
                )
            if request.ready:
                self._review(
                    db, head["pair_revision_id"], ReviewResponse(outcome="pass", findings=[]), "human", None
                )
            result = {
                "ready": request.ready,
                "revision": head["revision"],
                "event_id": event_id,
                "policy_snapshot_ref": policy_ref,
                "kept": len(kept),
            }
            if request.accept_draft:
                result.update(pair=head, draft=self.w.draft(db, edition_id, segment_id))
            self.r.finish_operation(db, operation_id, payload, result)
            return result

    def record_ready(
        self,
        db,
        edition,
        segment_id,
        revision,
        pair_ref,
        policy_ref,
        *,
        ready=True,
        acknowledge_findings=False,
        project_approval_event_id=None,
    ):
        """Store the Ready authority and projection inside the caller's validated transaction."""
        edition_id = edition.translation_edition_id
        event = {
            "segment_id": segment_id,
            "revision": revision,
            "actor": editor_actor(),
            "pair_revision_ref": pair_ref,
            "text_version_id": edition.text_version_id,
            "policy_snapshot_ref": policy_ref,
            "ready": ready,
            "acknowledge_findings": acknowledge_findings,
        }
        if project_approval_event_id:
            event["project_approval_event_id"] = project_approval_event_id
        event_id = self.w.audit(db, edition_id, "ready.changed", event)
        db.execute(
            "INSERT INTO ready VALUES(?,?,?,?,?,?) ON CONFLICT(edition_id,segment_id) DO UPDATE SET "
            "revision=excluded.revision,policy_ref=excluded.policy_ref,ready=excluded.ready,event_id=excluded.event_id",
            (edition_id, segment_id, revision, policy_ref, int(ready), event_id),
        )
        return event_id

    def points_in(
        self,
        db,
        edition,
        segment_id,
        head,
        *,
        source=None,
        reviews=None,
        status=None,
        policy=None,
        proposals=None,
    ):
        (
            """The passage's points about its accepted wording, each with the decision recorded on it """
            "(passage_points.py)."
        )
        if not head:
            return []
        if proposals is None:
            proposals = self._suggestions(db, edition.translation_edition_id, segment_id)
        if source is None:
            source = self.w.segment(db, edition.text_version_id, segment_id).source_text
        reviews = reviews if reviews is not None else self._reviews(db, head["pair_revision_id"])
        status = (
            status if status is not None else self.p.status(db, edition, source, head["policy_snapshot_ref"])
        )
        policy = policy if policy is not None else self.p.effective(db, edition)
        validation = self.r.load(db, head["validation_record_id"], ValidationRecord, "validation")
        tokens = [
            t.model_dump()
            for t in target_tokens(head["target_text"], edition.target_language, self.w.character(db))
        ]
        found = passage_points.voices(
            head,
            reviews,
            [d.model_dump() for d in validation.diagnostics],
            self.p.checks(policy, source, head["target_text"], forms=True),
            status["conflicts"],
            proposals,
            target_tokens=tokens,
        )
        return passage_points.points(
            self.r,
            db,
            edition.translation_edition_id,
            segment_id,
            self.r.reference(db, head["pair_revision_id"]),
            found,
        )

    def _basis(self, db, head):
        """The latest AI review of the accepted revision, which the points' open count was made with."""
        row = (
            db.execute(AI_REVIEW.format(revision="?"), (head["pair_revision_id"],)).fetchone()
            if head
            else None
        )
        return json.loads(row[0])["review_event_id"] if row else None

    def unanswered_translation_issues(self, db, edition, segment, head, answers, policy):
        issues = head['translation_issues']
        if issues and segment.segment_id in answers:
            current = self.points_in(
                db, edition, segment.segment_id, head, source=segment.source_text, policy=policy
            )
            return passage_points.unanswered_issues(head, current)
        return issues

    def decide_point(self, edition_id: str, segment_id: int, point_id: str, request: PointDecision):
        """Keep the wording as it is for one point, or withdraw that answer; attributed to whoever made it."""
        payload = {
            "kind": "point_decision",
            "edition_id": edition_id,
            "segment_id": segment_id,
            "point_id": point_id,
            "request": request.model_dump(),
            "actor": editor_actor(),
        }
        with self.r.transaction() as db:
            previous = self.r.operation(db, request.operation_id, payload)
            if previous is not None:
                return previous
            edition = self.w.edition(db, edition_id)
            head = self.w.head(db, edition_id, segment_id)
            suggestions = self._suggestions(db, edition_id, segment_id)
            current = self.points_in(db, edition, segment_id, head, proposals=suggestions)
            point = passage_points.current_point(current, point_id)
            declined = []
            if request.outcome == "keep":
                # Keeping the wording is the answer to the point's suggestions too.
                open_ = {p["proposal_id"] for p in suggestions if p["state"] in {"pending", "conflicted"}}
                declined = [
                    proposal_id for proposal_id in passage_points.suggestions(point) if proposal_id in open_
                ]
                self.decline_in(db, edition_id, declined)
            elif point["decision"]:
                self.restore_in(db, edition_id, point["decision"].get("declined", []))
            # The conversation about the point ends with it, and opens again with it.
            resolved = []
            if self.settle_notes and request.outcome == "keep":
                resolved = self.settle_notes(db, edition.project_id, point_id, "completed")
            elif self.settle_notes and point["decision"] and point["decision"].get("resolved"):
                self.settle_notes(db, edition.project_id, point_id, "open", point["decision"]["resolved"])
            result = passage_points.decide(
                self.r,
                self.w,
                db,
                edition_id,
                segment_id,
                self.r.reference(db, head["pair_revision_id"]),
                current,
                point_id,
                request.outcome,
                request.reason,
                declined=declined,
                resolved=resolved,
                basis=self._basis(db, head),
            )
            self.r.finish_operation(db, request.operation_id, payload, result)
            return result

    def answer_point(self, db, edition, segment_id, point_id, *, note_id, ask, strict=True):
        (
            """A note about a point, in the caller's transaction: asking the translator is recorded as the """
            "point's answer. A\n"
            "note sent to the translator later asks about its point only while that point is current "
            "(strict=False)."
        )
        head = self.w.head(db, edition.translation_edition_id, segment_id)
        current = self.points_in(db, edition, segment_id, head)
        if not any(point["point_id"] == point_id for point in current):
            if not strict:
                return
            fail(
                "POINT_SUPERSEDED",
                "This point changed or a newer review replaced it. Read the passage again.",
                409,
            )
        if ask:
            passage_points.decide(
                self.r,
                self.w,
                db,
                edition.translation_edition_id,
                segment_id,
                self.r.reference(db, head["pair_revision_id"]),
                current,
                point_id,
                "ask",
                note_id=note_id,
                basis=self._basis(db, head),
            )

    def withdraw_ready_points(self, db, edition, segment_id, head):
        """
        Open again the points Ready kept, when something other than a person withdrawing Ready clears it.
        """
        if head:
            passage_points.withdraw_ready(
                self.r,
                self.w,
                db,
                edition.translation_edition_id,
                segment_id,
                self.r.reference(db, head["pair_revision_id"]),
                self.points_in(db, edition, segment_id, head),
                self._basis(db, head),
            )

    def ready_status_in(self, db, edition, segment, head):
        """Return native approval currentness without treating a historical row as approval."""
        row = db.execute(
            "SELECT revision,policy_ref,ready FROM ready WHERE edition_id=? AND segment_id=?",
            (edition.translation_edition_id, segment.segment_id),
        ).fetchone()
        ready = bool(row and row[2] and head and row[0] == head["revision"])
        outdated = bool(ready and self.p.status(db, edition, segment.source_text, row[1])["outdated"])
        return ready and not outdated, outdated

    def state(self, edition_id: str, segment_id: int):
        with self.r.connection() as db:
            edition = self.w.edition(db, edition_id)
            segment = self.w.segment(db, edition.text_version_id, segment_id)
            head, draft = self.w.head(db, edition_id, segment_id), self.w.draft(db, edition_id, segment_id)
            snapshot_id = (
                draft["source_token_snapshot_id"]
                if draft
                else head["source_token_snapshot_id"]
                if head
                else None
            )
            source = (
                self.w.load_snapshot(db, snapshot_id, edition.text_version_id, segment_id, "source")
                if snapshot_id
                else self.w.latest_source_snapshot(db, edition.text_version_id, segment_id)
            )
            policy = (
                self.p.status(db, edition, segment.source_text, head["policy_snapshot_ref"]) if head else None
            )
            ready, ready_outdated = self.ready_status_in(db, edition, segment, head)
            # When the passage was marked Ready: what arrives later is not covered by that decision.
            ready_at = (
                db.execute(
                    "SELECT e.created_at FROM ready r JOIN events e ON e.event_id=r.event_id "
                    "WHERE r.edition_id=? AND r.segment_id=?",
                    (edition_id, segment_id),
                ).fetchone()
                if ready
                else None
            )
            current_policy = self.p.effective(db, edition)
            ready_draft = None
            accept_on_ready = False
            if (
                self.realignment
                and edition.purpose == 'readable'
                and not edition.archived
                and not ready
                and self._unaccepted_draft(db, head, draft)
                and draft['text'].strip()
            ):
                if not self.w.word_matching(db, edition.project_id):
                    accept_on_ready = True
                elif draft['alignment_valid'] and draft['alignment'] and draft['source_token_snapshot_id']:
                    ready_draft = {'status': 'ready', 'alignment_request_id': None}
                else:
                    ready_draft = self.realignment.ready_option(db, edition, segment_id, current_policy)
            proposals = []
            for p in db.execute(
                (
                    "SELECT proposal_id,state FROM proposal_state WHERE edition_id=? AND segment_id=? ORDER "
                    "BY rowid"
                ),
                (edition_id, segment_id),
            ):
                proposal = self.r.load(db, p[0], kind="proposal")
                retained = self.r.document(db, proposal["policy_snapshot_ref"])
                proposal["policy_outdated"] = self.p.currency(
                    retained, segment.source_text
                ) != self.p.currency(current_policy, segment.source_text)
                proposal["policy_change"] = (
                    policy_change(retained, current_policy, segment.source_text)
                    if proposal["policy_outdated"]
                    else None
                )
                proposals.append({**proposal, "state": p[1]})
            if any(p["state"] == "accepted" for p in proposals):
                takers = self._suggestion_takers(db, edition_id, segment_id, draft)
                for p in proposals:
                    if p["state"] == "accepted":
                        p["decided_by"] = takers.get(p["proposal_id"])
            reviews = self._reviews(db, head["pair_revision_id"]) if head else []
            formatting, formatting_revision = self.r.setting(
                db,
                edition.text_version_id,
                f"formatting:{segment_id}",
                {"formatting": segment.initial_formatting},
            )
            target_text = draft["text"] if draft else head["target_text"] if head else ""
            preferred = self.w.latest_source_snapshot(db, edition.text_version_id, segment_id)
            _, preference_version = self.r.setting(
                db, edition.text_version_id, f'source_tokens:{segment_id}', None
            )
            return {
                "segment": segment.model_dump(),
                "formatting": formatting["formatting"],
                "formatting_revision": formatting_revision,
                "source_token_preference_version": preference_version,
                "preferred_source_snapshot_id": preferred.token_snapshot_id if preferred else None,
                "preferred_source_tokens": preferred.model_dump()
                if preferred and (not source or preferred.token_snapshot_id != source.token_snapshot_id)
                else None,
                "transliteration_profile_ref": self.w.phonetic_ref,
                "head": head,
                "draft": draft,
                "source_tokens": source.model_dump() if source else None,
                "target_tokens": [
                    t.model_dump()
                    for t in target_tokens(target_text, edition.target_language, self.w.character(db))
                ],
                "policy": policy,
                "ready": ready and not ready_outdated,
                "needs_policy_review": ready_outdated,
                "ready_at": ready_at[0] if ready_at else None,
                "ready_draft": ready_draft,
                "accept_on_ready": accept_on_ready,
                "word_draft_available": bool(
                    self.word_draft_target and (draft or head) and self.word_draft_target(db, edition)
                ),
                "fix": self.fix_status(db, edition, segment_id, head, draft, current_policy)
                if self.fix_status
                else None,
                # Whether a review of the accepted wording can be asked for, or is on its way.
                "review_request": self.review_offer(db, edition, head, reviews)
                if self.review_offer
                else None,
                # Translation memory carried across a source checkpoint, and the earlier English offered
                # instead.
                "memory": self.memory_status(db, edition, segment, head, draft)
                if self.memory_status
                else None,
                "proposals": proposals,
                "reviews": reviews,
                # The other wordings the translator and the reviewer offer for the accepted wording (Options).
                "options": self.options_in(db, head, reviews),
                # What the review, the translator and the checks raise about the accepted wording, each
                # answerable.
                "points": self.points_in(
                    db,
                    edition,
                    segment_id,
                    head,
                    source=segment.source_text,
                    reviews=reviews,
                    status=policy,
                    policy=current_policy,
                    proposals=proposals,
                ),
                "validation_findings": [
                    d.model_dump()
                    for d in self.r.load(
                        db, head["validation_record_id"], ValidationRecord, "validation"
                    ).diagnostics
                ]
                if head
                else [],
                "marks": draft["marks"] if draft else self.retained_marks(db, head),
                "terminology_findings": self.p.checks(current_policy, segment.source_text, target_text),
                # Glossary terms that occur in this passage, for the inspector's Words tab.
                "terms": [
                    {key: entry.get(key) for key in TERM_FIELDS}
                    for entry in self.p.applicable(current_policy, segment.source_text)
                ],
            }

    def retained_marks(self, db, head):
        if not head:
            return []
        record_id = head["pair_revision_id"] + "_marks"
        row = db.execute("SELECT id FROM records WHERE id=?", (record_id,)).fetchone()
        return self.r.load(db, record_id, kind="target_marks")["marks"] if row else []

    def _actor(self, document):
        actor = document.get("actor")
        return "human" if actor == "local-user" else actor

    def _revision_by(self, db, revision):
        """Who made a revision: for a taken suggestion whoever took it, otherwise whoever committed it."""
        ref = revision.get("change_record_ref")
        if not ref:
            return None
        change = self.r.document(db, ref)
        if revision.get("origin") == "accepted_suggestion" and change.get("lineage_ref"):
            return self._actor(self.r.document(db, change["lineage_ref"]))
        return self._actor(change)

    def _suggestion_takers(self, db, edition_id, segment_id, draft):
        """
        Who took each accepted suggestion of a passage, from the acceptances its draft and revisions retain.
        """
        refs = [draft.get("provenance_ref")] if draft and draft.get("origin") == "accepted_suggestion" else []
        for (record_id,) in db.execute(
            "SELECT id FROM revisions WHERE edition_id=? AND segment_id=?", (edition_id, segment_id)
        ):
            revision = self.r.load(db, record_id, kind="pair_revision")
            if revision.get("origin") == "accepted_suggestion" and revision.get("change_record_ref"):
                refs.append(self.r.document(db, revision["change_record_ref"]).get("lineage_ref"))
        takers = {}
        for ref in filter(None, refs):
            acceptance = self.r.document(db, ref)
            if acceptance.get("kind") == "suggestion_acceptance":
                takers.update(dict.fromkeys(acceptance.get("proposal_ids", []), self._actor(acceptance)))
        return takers

    def attach_ready_history(self, db, edition_id, segment_id, revisions):
        """Add each saved Ready decision to the accepted revision it was made on."""
        if not revisions:
            return
        by_revision = {}
        for row in db.execute(
            """SELECT e.event_id,e.artifact_ref,e.created_at FROM events e
               JOIN artifacts a ON a.hash=e.artifact_ref
               WHERE e.entity_id=? AND e.kind='ready.changed'
               AND json_extract(a.content,'$.segment_id')=?
               AND json_extract(a.content,'$.revision') BETWEEN ? AND ?
               ORDER BY e.sequence""",
            (edition_id, segment_id, revisions[-1]["revision"], revisions[0]["revision"]),
        ):
            event = self.r.document(db, row["artifact_ref"])
            by_revision.setdefault(event["revision"], []).append(
                {
                    "event_id": row["event_id"],
                    "created_at": row["created_at"],
                    "ready": event["ready"],
                    "by": self._actor(event),
                    "credential_id": event.get("credential_id"),
                }
            )
        for revision in revisions:
            revision["ready_events"] = by_revision.get(revision["revision"], [])

    def history(self, edition_id: str, segment_id: int):
        with self.r.connection() as db:
            self.w.edition(db, edition_id)
            rows = db.execute(
                "SELECT id FROM revisions WHERE edition_id=? AND segment_id=? ORDER BY revision DESC",
                (edition_id, segment_id),
            ).fetchall()
            from .imported_acceptance import imported_revision

            history = []
            for row in rows:
                revision = {
                    **self.r.load(db, row[0], kind="pair_revision"),
                    "reviews": self._reviews(db, row[0]),
                }
                revision["by"] = self._revision_by(db, revision)
                if imported := imported_revision(self.r, db, revision):
                    revision["imported"] = imported  # Who supplied the wording, for the History timeline.
                history.append(revision)
            self.attach_ready_history(db, edition_id, segment_id, history)
            return history

    def restore(self, edition_id: str, segment_id: int, revision: int, request: DraftSave):
        with self.r.connection() as db:
            row = db.execute(
                "SELECT id FROM revisions WHERE edition_id=? AND segment_id=? AND revision=?",
                (edition_id, segment_id, revision),
            ).fetchone()
            if row is None:
                fail("NOT_FOUND", "The requested historical revision does not exist.", 404)
            head = self.r.load(db, row[0], kind="pair_revision")
            marks = self.retained_marks(db, head)
        with self.r.transaction() as db:
            provenance = self.r.artifact(
                db,
                {
                    "schema_version": 1,
                    "kind": "history_restore",
                    "pair_revision_id": head["pair_revision_id"],
                    "actor": editor_actor(),
                },
            )
        restored = request.model_copy(
            update={
                "text": head["target_text"],
                "alignment": self._head_alignment(head),
                "source_token_snapshot_id": head["source_token_snapshot_id"],
                "marks": [Mark.model_validate(m) for m in marks],
                "origin": "human",
                "provenance_ref": provenance,
            }
        )
        return self.save(edition_id, segment_id, restored)
