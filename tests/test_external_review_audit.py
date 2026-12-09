"""Independent protocol regressions and native backup corruption controls."""

import copy

import pytest
import test_external_reviews as protocol

from kanava.backups import audit_database
from kanava.contracts import AnnotationInput, AnnotationSave
from kanava.errors import KanavaError
from kanava.review_contracts import ReviewSessionOpen, ReviewVerificationSubmit

review_work = protocol.review_work


def corrected(work):
    protocol.submit(
        work,
        2,
        "correct",
        exact_edit={
            "start": 6,
            "end": 11,
            "old_text": "error",
            "new_text": "correction",
        },
    )
    return protocol.correct(work, 2)


def test_review_after_a_correction_keeps_changed_scope_and_recoverable_history(review_work):
    service = review_work[0].external_reviews
    applied = corrected(review_work)
    protocol.verify(review_work, 2)
    current = protocol.submit(review_work, 2)
    assert current["outcome"] == "keep" and current["correction"] is None
    assert current["correction_history"][-1]["proposal_id"] == applied["record"]["correction"]["proposal_id"]
    assert service.status(review_work[3])["counts"]["changed"] == 1
    assert not current["independently_verified"]
    assert protocol.verify(review_work, 2)["record"]["independently_verified"]
    audit_database(review_work[0].workspace.repo.path)


@pytest.mark.parametrize("outcome", ["uncertain", "source_limited"])
def test_latest_checker_qualification_cannot_leave_output_verified(review_work, outcome):
    protocol.submit(review_work)
    assert protocol.verify(review_work)["record"]["independently_verified"]
    checked = protocol.verify(review_work, outcome=outcome)
    assert not checked["record"]["independently_verified"]
    state = review_work[0].external_reviews.status(review_work[3])
    assert state["counts"]["independently_verified"] == 0
    assert state["counts"]["verification_" + outcome] == 1
    assert protocol.verify(review_work)["record"]["independently_verified"]
    audit_database(review_work[0].workspace.repo.path)


def test_one_external_execution_cannot_be_registered_as_two_independent_reviewers(review_work):
    services, _, _, run, _ = review_work
    with pytest.raises(KanavaError) as error:
        services.external_reviews.session(
            run,
            ReviewSessionOpen(
                operation_id=protocol.key(),
                reviewer_id="fixture-checker",
                external_session_id="synthetic-execution-lead",
                tool="pytest",
                execution_evidence="Same synthetic execution claiming a second identity.",
            ),
        )
    assert error.value.code == "REVIEW_IDENTITY"


def test_disagreement_requires_named_adjudication_and_a_fresh_independent_check(review_work):
    services, _, eid, _, _ = review_work
    original = protocol.submit(review_work)
    disagreement = protocol.verify(review_work, outcome="disagrees")["verification"]
    ident = disagreement["verification_id"]
    with pytest.raises(KanavaError) as error:
        protocol.submit(
            review_work,
            adjudication_reason="The lead cannot overrule the checker.",
            resolves_verification_ids=[ident],
        )
    assert error.value.code == "REVIEW_ADJUDICATION_REQUIRED"
    with pytest.raises(KanavaError) as error:
        protocol.submit(
            review_work, who="owner", adjudication_reason="An exact disputed check must be named."
        )
    assert error.value.code == "REVIEW_ADJUDICATION_REQUIRED"
    adjudicated = protocol.submit(
        review_work,
        who="owner",
        adjudication_reason=(
            "The retained source supports the selected fixture proposition; resolve the named disagreement."
        ),
        resolves_verification_ids=[ident],
    )
    assert adjudicated["record_id"] == original["record_id"]
    assert ident in adjudicated["resolved_verification_ids"]
    old_check = next(check for check in adjudicated["verifications"] if check["verification_id"] == ident)
    assert old_check["resolved"] and old_check["stale"] and not old_check["effective"]
    assert not adjudicated["independently_verified"]
    own_check = protocol.verify(review_work, who="owner")
    assert own_check["verification"]["independence"] == "self_check"
    assert not own_check["record"]["independently_verified"]
    assert protocol.verify(review_work)["record"]["independently_verified"]
    assert services.editor.state(eid, 1)["head"] is None
    audit_database(services.workspace.repo.path)


def test_latest_checker_context_staleness_does_not_fall_back_to_earlier_green(review_work):
    services, project, eid, run, _ = review_work
    reviewed = protocol.submit(review_work)  # Selected segment only.
    first = protocol.verify(review_work)["verification"]
    opened = protocol.context(review_work, 1, "checker", "verification", radius=1)
    later = services.external_reviews.verify(
        run,
        1,
        ReviewVerificationSubmit(
            operation_id=protocol.key(),
            context_id=opened["context_id"],
            expected_version=protocol.scope(review_work)["entity_version"],
            outcome="verified",
            severity="none",
            confidence=0.7,
            cited_reference_ids=["source_1", "source_2"],
            **protocol.prose(1),
        ),
    )
    assert later["record"]["independently_verified"]
    services.annotations.save(
        project["project"]["project_id"],
        "checker-neighbor-note",
        AnnotationSave(
            operation_id=protocol.key(),
            expected_revision=0,
            annotation=AnnotationInput(
                type="research",
                body="Changed evidence within the latest checker's wider window.",
                text_version_id=project["source_edition"]["active_text_version_id"],
                translation_edition_id=eid,
                segment_id=2,
            ),
        ),
    )
    current = services.external_reviews.detail(reviewed["record_id"])
    assert not current["currentness"]["output_stale"]
    assert not current["independently_verified"]
    checks = {check["verification_id"]: check for check in current["verifications"]}
    assert not checks[first["verification_id"]]["stale"]
    assert not checks[first["verification_id"]]["effective"]
    assert checks[later["verification"]["verification_id"]]["stale"]
    assert not checks[later["verification"]["verification_id"]]["effective"]
    audit_database(services.workspace.repo.path)


def test_target_note_secondary_attachment_uses_its_primary_draft_anchor(review_work):
    services, project, eid, _, _ = review_work
    pid = project["project"]["project_id"]
    tv = project["source_edition"]["active_text_version_id"]
    # Existing imported notes can retain secondary target bindings, although
    # public authoring deliberately permits only whole-source multi-attachment.
    with services.workspace.repo.transaction() as db:
        services.annotations.save_in(
            db,
            pid,
            "secondary-target-audit",
            AnnotationSave(
                operation_id=protocol.key(),
                expected_revision=0,
                annotation=AnnotationInput(
                    type="editorial",
                    body="One note on a two-segment construction.",
                    anchor_side="target",
                    text_version_id=tv,
                    translation_edition_id=eid,
                    segment_id=1,
                    draft_sequence=1,
                    start=0,
                    end=len("Tibetan text."),
                    anchor_text="Tibetan text.",
                ),
            ),
            actor="synthetic-legacy-fixture",
            notify=False,
            extra={"additional_segments": [2]},
        )
    with services.workspace.repo.connection() as db:
        value = services.external_reviews.contexts.build_in(db, eid, 2, neighbor_radius=0)
    notes = [item["content"] for item in value["items"] if item["kind"] == "project_note"]
    note = next(item for item in notes if item["annotation_id"] == "secondary-target-audit")
    assert note["attachment"] == "secondary"
    assert note["anchor_status"] == "attached" and note["anchor_stale_reasons"] == []


def test_changed_shared_analysis_evidence_invalidates_other_participants(review_work):
    services, project, eid, _, _ = review_work
    protocol.submit(
        review_work,
        1,
        context_data=protocol.context(review_work, 1, radius=2),
        shared_analysis={
            "analysis_id": "shared-evidence-audit",
            "segment_ids": [1, 3],
            "analysis": "Synthetic linked construction, with separate dispositions.",
        },
    )
    other = protocol.submit(review_work, 3, shared_analysis_ids=["shared-evidence-audit"])
    assert not other["currentness"]["output_stale"]
    services.annotations.save(
        project["project"]["project_id"],
        "shared-evidence-note",
        AnnotationSave(
            operation_id=protocol.key(),
            expected_revision=0,
            annotation=AnnotationInput(
                type="research",
                body="New evidence for the originating construction.",
                text_version_id=project["source_edition"]["active_text_version_id"],
                segment_id=1,
                translation_edition_id=eid,
            ),
        ),
    )
    assert services.external_reviews.detail(other["record_id"])["currentness"]["output_stale"]
    # Historical evidence remains valid recoverable history, despite being stale.
    audit_database(services.workspace.repo.path)


@pytest.mark.parametrize("damage", ["session", "verification", "shared", "context", "nested_binding"])
def test_native_backup_rejects_missing_review_dependencies_with_intact_other_hashes(review_work, damage):
    services, _, _, run, sessions = review_work
    first = protocol.submit(
        review_work,
        context_data=protocol.context(review_work, 1, radius=1),
        shared_analysis={
            "analysis_id": "shared-backup-audit",
            "segment_ids": [1, 2],
            "analysis": "Synthetic construction used to test retained dependency identity.",
        },
    )
    protocol.submit(review_work, 2, shared_analysis_ids=["shared-backup-audit"])
    check = protocol.verify(review_work)["verification"]
    repo = services.workspace.repo
    audit_database(repo.path)
    with repo.transaction() as db:
        # Damage an isolated fixture while preserving the supported native
        # schema, so the audit tests the dependency rather than a missing gate.
        table = "artifacts" if damage == "nested_binding" else "records"
        trigger_name = f"immutable_{table}_DELETE"
        trigger_sql = None
        if damage != "context":
            trigger_sql = db.execute(
                "SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?",
                (trigger_name,),
            ).fetchone()[0]
            db.execute(f'DROP TRIGGER "{trigger_name}"')
        if damage == "session":
            db.execute("DELETE FROM records WHERE id=?", (sessions["checker"],))
        elif damage == "verification":
            db.execute("DELETE FROM records WHERE id=?", (check["verification_id"],))
        elif damage == "shared":
            db.execute("DELETE FROM records WHERE id='shared-backup-audit'")
        elif damage == "context":
            db.execute("DELETE FROM entities WHERE id=?", (first["context_id"],))
        else:
            retained_run = repo.entity(db, run, kind="review_run")[0]
            entries = repo.document(db, retained_run["inventory_ref"])["entries"]
            # The fourth segment is unreviewed: its binding is nested beneath the
            # inventory artifact, without a direct context-record *_ref edge.
            db.execute("DELETE FROM artifacts WHERE hash=?", (entries[3]["binding_ref"],))
        if trigger_sql:
            db.execute(trigger_sql)
    with pytest.raises(KanavaError) as error:
        audit_database(repo.path)
    assert error.value.code in {"BACKUP_DEPENDENCY_MISSING", "BACKUP_INTEGRITY"}


def test_backup_tolerates_declared_unavailable_reference_data(review_work, monkeypatch):
    service = review_work[0].external_reviews
    original = service.contexts.build_in

    def with_missing_reference(*args, **kwargs):
        value = copy.deepcopy(original(*args, **kwargs))
        value["retrieval"]["unavailable"].append(
            {
                "kind": "external_reference",
                "record_ref": "f" * 64,
                "reason": "Citation was supplied without the referenced text.",
            }
        )
        return value

    monkeypatch.setattr(service.contexts, "build_in", with_missing_reference)
    record = protocol.submit(
        review_work,
        outcome="needs_investigation",
        decision="The exact cited source remains unavailable; further investigation is required.",
    )
    assert record["outcome"] == "needs_investigation"
    audit_database(review_work[0].workspace.repo.path)


@pytest.mark.parametrize("damage", ["verification_identity", "shared_identity", "checker_independence"])
def test_native_backup_rejects_review_identity_corruption_with_valid_hashes(review_work, damage):
    services, _, _, _, _ = review_work
    protocol.submit(
        review_work,
        context_data=protocol.context(review_work, 1, radius=1),
        shared_analysis={
            "analysis_id": "shared-identity-audit",
            "segment_ids": [1, 2],
            "analysis": "Synthetic identity dependency fixture.",
        },
    )
    check = protocol.verify(review_work, who="lead" if damage == "checker_independence" else "checker")[
        "verification"
    ]
    repo = services.workspace.repo
    with repo.transaction() as db:
        target_id = "shared-identity-audit" if damage == "shared_identity" else check["verification_id"]
        value = repo.load(db, target_id)
        if damage == "checker_independence":
            assert value["independence"] == "self_check"
            value["independence"] = "independent_declared_identity"
        else:
            value["analysis_id" if damage == "shared_identity" else "verification_id"] = (
                "different-native-identity"
            )
        replacement = repo.artifact(db, value)
        trigger_sql = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND name='immutable_records_UPDATE'",
        ).fetchone()[0]
        db.execute('DROP TRIGGER "immutable_records_UPDATE"')
        db.execute("UPDATE records SET artifact_ref=? WHERE id=?", (replacement, target_id))
        db.execute(trigger_sql)
    with pytest.raises(KanavaError) as error:
        audit_database(repo.path)
    assert error.value.code == "BACKUP_INTEGRITY"
