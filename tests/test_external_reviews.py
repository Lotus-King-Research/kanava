"""External review protocol: deterministic software fixtures, not Tibetan review."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from test_research_memory import library

from kanava import agent_cli
from kanava.api import Services, create_app
from kanava.contracts import (
    AnnotationInput,
    AnnotationSave,
    DraftCommit,
    DraftSave,
    FormattingInput,
    GlossaryEntry,
    PolicyInput,
    ProjectCreate,
    ReadyInput,
    SegmentProposal,
)
from kanava.errors import KanavaError
from kanava.integrity import digest
from kanava.review_contracts import (
    ReviewContextOpen,
    ReviewContextPage,
    ReviewCorrectionApply,
    ReviewInitialReading,
    ReviewRunStart,
    ReviewSessionOpen,
    ReviewVerificationSubmit,
    SegmentReviewSubmit,
)
from kanava.storage import identity

accepted_work = library


def key():
    return identity("fixture_")


@pytest.fixture
def review_work(tmp_path):
    services = Services(tmp_path / "library")
    sources = ["བོད་ ཡིག།", "ཆོས།", "དགེ་བ།", "བཀྲ་ཤིས།"]
    project = services.projects.create(
        ProjectCreate(
            title="Synthetic external review",
            text="\n\n".join(sources),
            auto_process=False,
        ),
        key(),
    )
    with services.workspace.repo.transaction() as db:
        provenance = services.workspace.repo.artifact(db, {"actor": "synthetic software fixture"})
    services.projects.segment(
        project["source_edition"]["active_text_version_id"],
        [
            SegmentProposal(
                text=text,
                type="prose",
                formatting="body",
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
            for text in sources
        ],
        provenance,
    )
    eid = project["editions"][0]["translation_edition_id"]
    for sid, text in enumerate(
        ["Tibetan text.", "Draft error.", "Ambiguous draft.", "Source-limited draft."], 1
    ):
        services.editor.save(
            eid,
            sid,
            DraftSave(
                operation_id=key(),
                client_id="fixture",
                expected_sequence=0,
                expected_parent_revision=0,
                text=text,
                origin="agent",
            ),
        )
    run_id = services.external_reviews.start(
        project["project"]["project_id"],
        ReviewRunStart(
            operation_id=key(),
            translation_edition_id=eid,
            expected_text_version_id=project["source_edition"]["active_text_version_id"],
            label="Synthetic four-segment review",
            lead_reviewer_id="fixture-lead",
            checker_ids=["fixture-checker"],
            adjudicator_ids=["fixture-owner"],
            edit_authority="draft_corrections",
            expected_segment_count=4,
        ),
    )["run_id"]
    sessions = {}
    for who in ["lead", "checker", "owner"]:
        sessions[who] = services.external_reviews.session(
            run_id,
            ReviewSessionOpen(
                operation_id=key(),
                reviewer_id="fixture-" + who,
                external_session_id="synthetic-execution-" + who,
                tool="pytest",
                model=None,
                execution_evidence="Deterministic protocol fixture; no model or human review.",
            ),
        )["session_id"]
    return services, project, eid, run_id, sessions


def scope(work, sid=1):
    return next(
        item
        for item in work[0].external_reviews.status(work[3], limit=200)["items"]
        if item["segment_id"] == sid
    )


def open_only(work, sid=1, who="lead", purpose="review", radius=0):
    item = scope(work, sid)
    return work[0].external_reviews.open_context(
        work[3],
        sid,
        ReviewContextOpen(
            operation_id=key(),
            session_id=work[4][who],
            expected_binding=item["current_binding"],
            purpose=purpose,
            expected_subject_ref=item["subject_ref"] if purpose == "verification" else None,
            neighbor_radius=radius,
        ),
    )


def pages(work, opened, stage, limit=3):
    offset, seen = 0, []
    while offset is not None:
        page = work[0].external_reviews.page(
            opened["context_id"],
            ReviewContextPage(operation_id=key(), stage=stage, offset=offset, limit=limit),
        )
        assert page["page_bytes"] <= page["byte_limit"]
        seen.extend(page["items"])
        offset = page["next_offset"]
    return seen


def test_cli_collects_complete_source_and_reveal_with_exact_fragments(
    review_work, tmp_path, monkeypatch, capsys
):
    import json

    services, project, *_ = review_work
    project_id = project["project"]["project_id"]
    entry = GlossaryEntry(entry_id="wide-row", headword="ཡིག", preferred="text", definition="ཡིག " * 8000)
    services.policies.save(
        "wide-policy",
        PolicyInput(name="Long row", scope="project", scope_id=project_id, entries=[entry]),
        key(),
    )
    opened = open_only(review_work)
    context_id = opened["context_id"]
    app = create_app(services.workspace.repo.directory, enable_workers=False)
    monkeypatch.setattr(
        agent_cli.httpx, "Client", lambda **kwargs: TestClient(app, base_url=kwargs["base_url"])
    )
    source_path, reveal_path = tmp_path / "source.json", tmp_path / "reveal.json"

    def collect(stage, path):
        return agent_cli.main(
            [
                "--no-profile",
                "review-collect",
                context_id,
                stage,
                "--operation-id",
                "collect-evidence",
                "--output",
                str(path),
            ]
        )

    assert collect("reveal", reveal_path) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "REVIEW_SOURCE_FIRST"
    assert not reveal_path.exists()
    assert collect("source", source_path) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["parts"] == opened["source_total"] and result["parts"] > result["items"]
    delivered = json.loads(source_path.read_bytes())
    assert delivered["supplied_not_consulted"] and all(item["source_first"] for item in delivered["items"])
    assert (
        next(item["content"] for item in delivered["items"] if item["kind"] == "governing_glossary")[
            "definition"
        ]
        == entry.definition
    )
    assert collect("source", source_path) == 0
    assert json.loads(capsys.readouterr().out) == result
    services.external_reviews.initial_reading(
        context_id,
        ReviewInitialReading(
            operation_id=key(),
            initial_analysis="Software test records the initial reading gate.",
            prior_exposure="both",
        ),
    )
    assert collect("reveal", reveal_path) == 0
    assert json.loads(capsys.readouterr().out)["parts"] == opened["reveal_total"]
    assert any(item["kind"] == "current_target" for item in json.loads(reveal_path.read_bytes())["items"])


def context(work, sid=1, who="lead", purpose="review", radius=0):
    opened = open_only(work, sid, who, purpose, radius)
    source = pages(work, opened, "source")
    assert not any(item["kind"] in {"current_target", "prior_review", "project_note"} for item in source)
    work[0].external_reviews.initial_reading(
        opened["context_id"],
        ReviewInitialReading(
            operation_id=key(),
            initial_analysis=(
                f"Synthetic source inspection for segment {sid}; this tests retention, not Tibetan accuracy."
            ),
            prior_exposure="both",
        ),
    )
    opened["revealed"] = pages(work, opened, "reveal")
    return opened


def prose(sid):
    return {
        "question": f"What exact proposition is asserted in fixture segment {sid}?",
        "alternatives": "No additional material reading is asserted by this software fixture.",
        "evidence": f"The exact retained source_{sid} is supplied; this is deterministic test evidence.",
        "decision": "Keep the synthetic fixture wording for this protocol check.",
    }


def submit(work, sid=1, outcome="keep", **kwargs):
    who = kwargs.pop("who", "lead")
    opened = kwargs.pop("context_data", None) or context(work, sid, who)
    item = scope(work, sid)
    body = {
        "operation_id": key(),
        "context_id": opened["context_id"],
        "expected_version": item["entity_version"],
        "outcome": outcome,
        "severity": "none",
        "confidence": 0.7,
        "cited_reference_ids": [f"source_{sid}"],
        **prose(sid),
        **kwargs,
    }
    return work[0].external_reviews.submit(work[3], sid, SegmentReviewSubmit.model_validate(body))


def verify(work, sid=1, who="checker", outcome="verified"):
    opened = context(work, sid, who, "verification")
    return work[0].external_reviews.verify(
        work[3],
        sid,
        ReviewVerificationSubmit(
            operation_id=key(),
            context_id=opened["context_id"],
            expected_version=scope(work, sid)["entity_version"],
            outcome=outcome,
            severity="none",
            confidence=0.7,
            cited_reference_ids=[f"source_{sid}"],
            **prose(sid),
        ),
    )


def correct(work, sid):
    item = scope(work, sid)
    return work[0].external_reviews.correct(
        work[3],
        sid,
        ReviewCorrectionApply(
            operation_id=key(),
            session_id=work[4]["lead"],
            expected_version=item["entity_version"],
            expected_binding=item["current_binding"],
        ),
    )


@pytest.fixture
def review_client(review_work):
    app = create_app(review_work[0].workspace.repo.directory, enable_workers=False)
    with TestClient(app, base_url="http://localhost", headers={"X-Kanava-Client": "agent-cli"}) as client:
        yield client


def test_review_session_route_keeps_one_reviewer_per_execution(review_work, review_client):
    _, _, _, run, _ = review_work
    path = f"/api/review-runs/{run}/sessions"
    body = {
        "operation_id": key(),
        "reviewer_id": "fixture-lead",
        "external_session_id": "fixture-new-session",
        "tool": "pytest",
        "execution_evidence": "Deterministic software fixture.",
    }
    saved = review_client.post(path, json=body).raise_for_status().json()
    assert (saved["external_session_id"], saved["role"], saved["reviewer_kind"]) == (
        "fixture-new-session",
        "lead",
        "external_agent",
    )
    refused = review_client.post(path, json={**body, "operation_id": key(), "reviewer_id": "fixture-checker"})
    assert (refused.status_code, refused.json()["code"]) == (409, "REVIEW_IDENTITY")


def test_review_context_route_binds_to_the_current_passage(review_work, review_client):
    _, _, _, run, sessions = review_work
    path = f"/api/review-runs/{run}/segments/2/contexts"
    body = {
        "operation_id": key(),
        "session_id": sessions["lead"],
        "expected_binding": scope(review_work, 2)["current_binding"],
        "neighbor_radius": 0,
    }
    refused = review_client.post(path, json={**body, "expected_binding": "0" * 64})
    assert (refused.status_code, refused.json()["code"]) == (409, "REVIEW_STALE")

    opened = review_client.post(path, json=body).raise_for_status().json()
    assert opened["binding_ref"] == body["expected_binding"] and opened["source_total"] > 0


def test_initial_reading_route_requires_the_source_pages(review_work, review_client):
    opened = open_only(review_work)
    path = f"/api/review-contexts/{opened['context_id']}/reading"
    body = {
        "operation_id": key(),
        "initial_analysis": "Synthetic source inspection.",
        "prior_exposure": "both",
    }
    refused = review_client.post(path, json=body)
    assert (refused.status_code, refused.json()["code"]) == (409, "REVIEW_CONTEXT_INCOMPLETE")

    pages(review_work, opened, "source")
    reading = review_client.post(path, json=body).raise_for_status().json()
    assert reading["context_ref"] == opened["context_ref"]
    assert reading["reading_ref"] and reading["initial_analysis"] == body["initial_analysis"]


def test_review_submit_route_rejects_an_invented_citation(review_work, review_client):
    _, _, _, run, _ = review_work
    opened = context(review_work)
    path = f"/api/review-runs/{run}/segments/1/review"
    body = {
        "operation_id": key(),
        "context_id": opened["context_id"],
        "expected_version": 0,
        "outcome": "keep",
        "severity": "none",
        "confidence": 0.7,
        "cited_reference_ids": ["source_1"],
        **prose(1),
    }
    refused = review_client.put(path, json={**body, "cited_reference_ids": ["invented-witness"]})
    assert (refused.status_code, refused.json()["code"]) == (422, "REVIEW_REFERENCE")

    saved = review_client.put(path, json=body).raise_for_status().json()
    assert saved["outcome"] == "keep" and saved["reviewer"]["reviewer_id"] == "fixture-lead"
    assert saved["reading"]["context_id"] == opened["context_id"]


def test_review_correction_route_requires_edit_authority(review_work, review_client):
    _, _, _, run, sessions = review_work
    record = submit(
        review_work,
        2,
        "correct",
        exact_edit={"start": 6, "end": 11, "old_text": "error", "new_text": "correction"},
    )
    path = f"/api/review-runs/{run}/segments/2/corrections"
    body = {
        "operation_id": key(),
        "session_id": sessions["lead"],
        "expected_version": 1,
        "expected_binding": record["currentness"]["current_binding"],
    }
    refused = review_client.post(path, json={**body, "session_id": sessions["checker"]})
    assert (refused.status_code, refused.json()["code"]) == (403, "REVIEW_AUTHORITY")

    applied = review_client.post(path, json=body).raise_for_status().json()
    assert applied["draft"]["text"] == "Draft correction." and applied["draft"]["sequence"] == 2
    assert applied["record"]["correction"]["editor_id"] == "fixture-lead"


def test_review_verification_route_requires_the_current_review(review_work, review_client):
    _, _, _, run, _ = review_work
    submit(review_work)
    opened = context(review_work, who="checker", purpose="verification")
    path = f"/api/review-runs/{run}/segments/1/verifications"
    body = {
        "operation_id": key(),
        "context_id": opened["context_id"],
        "expected_version": 1,
        "outcome": "verified",
        "severity": "none",
        "confidence": 0.7,
        "cited_reference_ids": ["source_1"],
        **prose(1),
    }
    refused = review_client.post(path, json={**body, "expected_version": 2})
    assert (refused.status_code, refused.json()["code"]) == (409, "REVIEW_STALE")

    checked = review_client.post(path, json=body).raise_for_status().json()
    assert checked["verification"]["reviewer_id"] == "fixture-checker"
    assert checked["record"]["independently_verified"]


def test_clear_draft_review_does_not_fabricate_acceptance_or_coverage(review_work):
    services, _, eid, run, _ = review_work
    record = submit(review_work)
    assert record["binding"]["draft_sequence"] == 1 and record["binding"]["revision"] == 0
    assert record["reviewer"]["reviewer_kind"] == "external_agent"
    assert record["reading"]["prior_exposure"] == "both"
    state = services.external_reviews.status(run)
    assert state["counts"]["reviewed"] == 1 and state["counts"]["unreviewed"] == 3
    assert not state["full_coverage"] and not state["current_output_independently_verified"]
    native = services.editor.state(eid, 1)
    assert native["head"] is None and not native["ready"] and not native["reviews"]
    with services.workspace.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM records WHERE kind='execution'").fetchone()[0] == 0


def test_context_pagination_and_initial_source_gate(review_work):
    service = review_work[0].external_reviews
    opened = open_only(review_work)
    with pytest.raises(KanavaError, match="source reading"):
        service.evidence(opened["context_id"])
    with pytest.raises(KanavaError) as error:
        service.page(opened["context_id"], ReviewContextPage(operation_id=key(), stage="reveal"))
    assert error.value.code == "REVIEW_SOURCE_FIRST"
    with pytest.raises(KanavaError) as error:
        service.initial_reading(
            opened["context_id"],
            ReviewInitialReading(
                operation_id=key(), initial_analysis="Source inspected.", prior_exposure="none_declared"
            ),
        )
    assert error.value.code == "REVIEW_CONTEXT_INCOMPLETE"
    source_page = ReviewContextPage(operation_id=key(), stage="source", offset=0, limit=1)
    assert service.page(opened["context_id"], source_page) == service.page(opened["context_id"], source_page)
    pages(review_work, opened, "source")
    service.initial_reading(
        opened["context_id"],
        ReviewInitialReading(
            operation_id=key(), initial_analysis="Initial retained analysis.", prior_exposure="both"
        ),
    )
    with pytest.raises(KanavaError) as error:
        submit(review_work, context_data=opened)
    assert error.value.code == "REVIEW_CONTEXT_INCOMPLETE"
    pages(review_work, opened, "reveal")
    with pytest.raises(KanavaError) as error:
        submit(review_work, context_data=opened, cited_reference_ids=["invented-witness"])
    assert error.value.code == "REVIEW_REFERENCE"
    assert submit(review_work, context_data=opened)["outcome"] == "keep"


def test_large_reference_is_completely_enumerated_in_bounded_parts(review_work):
    import json

    services, project, eid, _, _ = review_work
    body = "བོད་ exact retained evidence. " * 5000
    services.annotations.save(
        project["project"]["project_id"],
        "large-note",
        AnnotationSave(
            operation_id=key(),
            expected_revision=0,
            annotation=AnnotationInput(
                type="editorial",
                body=body,
                text_version_id=project["source_edition"]["active_text_version_id"],
                segment_id=1,
                translation_edition_id=eid,
            ),
        ),
    )
    opened = context(review_work)
    parts = [item for item in opened["revealed"] if item["kind"] == "project_note"]
    assert len(parts) > 1 and {item["parts"] for item in parts} == {len(parts)}
    assert json.loads("".join(item["content_fragment"] for item in parts))["body"] == body
    assert submit(review_work, context_data=opened)["outcome"] == "keep"


def test_exact_correction_independent_check_and_native_acceptance_guards(review_work):
    services, _, eid, run, _ = review_work
    record = submit(
        review_work,
        2,
        "correct",
        exact_edit={"start": 6, "end": 11, "old_text": "error", "new_text": "correction"},
    )
    request = ReviewCorrectionApply(
        operation_id=key(),
        session_id=review_work[4]["lead"],
        expected_version=1,
        expected_binding=record["currentness"]["current_binding"],
    )
    result = services.external_reviews.correct(run, 2, request)
    assert services.external_reviews.correct(run, 2, request) == result
    assert result["draft"]["text"] == "Draft correction." and result["draft"]["sequence"] == 2
    assert (
        result["record"]["currentness"]["input_stale"] and not result["record"]["currentness"]["output_stale"]
    )
    checked = verify(review_work, 2, "lead")
    assert (
        checked["verification"]["independence"] == "self_check"
        and not checked["record"]["independently_verified"]
    )
    checked = verify(review_work, 2)
    assert checked["record"]["independently_verified"]
    # Native acceptance takes the corrected draft as it stands, under the usual guards.
    with pytest.raises(KanavaError) as error:
        services.editor.commit(
            eid,
            2,
            DraftCommit(
                operation_id=key(), expected_sequence=1, expected_parent_revision=0, reason="Fixture"
            ),
        )
    assert error.value.code == "DRAFT_CONFLICT"
    assert services.editor.state(eid, 2)["head"] is None
    accepted = services.editor.commit(
        eid,
        2,
        DraftCommit(operation_id=key(), expected_sequence=2, expected_parent_revision=0, reason="Fixture"),
    )["revision"]
    assert (accepted["target_text"], accepted["alignment"]) == ("Draft correction.", [])


def test_stale_draft_and_notes_preserve_history_without_refreshing_guards(review_work):
    services, project, eid, run, _ = review_work
    opened = context(review_work)
    services.editor.save(
        eid,
        1,
        DraftSave(
            operation_id=key(),
            client_id="other",
            expected_sequence=1,
            expected_parent_revision=0,
            text="Tibetan text.",
        ),
    )
    with pytest.raises(KanavaError) as error:
        submit(review_work, context_data=opened)
    assert error.value.code == "REVIEW_STALE"
    record = submit(review_work)
    services.annotations.save(
        project["project"]["project_id"],
        "unrelated",
        AnnotationSave(
            operation_id=key(),
            expected_revision=0,
            annotation=AnnotationInput(
                type="editorial",
                body="Other scoped evidence",
                text_version_id=project["source_edition"]["active_text_version_id"],
                segment_id=4,
                translation_edition_id=eid,
            ),
        ),
    )
    assert not services.external_reviews.detail(record["record_id"])["currentness"]["output_stale"]
    services.annotations.save(
        project["project"]["project_id"],
        "new-evidence",
        AnnotationSave(
            operation_id=key(),
            expected_revision=0,
            annotation=AnnotationInput(
                type="research",
                body="New relevant evidence",
                text_version_id=project["source_edition"]["active_text_version_id"],
                segment_id=1,
                translation_edition_id=eid,
            ),
        ),
    )
    assert services.external_reviews.detail(record["record_id"])["currentness"]["output_stale"]
    assert services.external_reviews.status(run)["counts"]["stale"] == 1


@pytest.mark.parametrize("changed_input", ["policy", "marks"])
def test_policy_or_marks_change_stales_decision_and_checker_without_changing_english(
    review_work, changed_input
):
    services, project, eid, _, _ = review_work
    record = submit(review_work)
    assert verify(review_work)["record"]["independently_verified"]
    pending = context(review_work)
    original = services.editor.state(eid, 1)["draft"]
    if changed_input == "policy":
        services.policies.save(
            "review-policy",
            PolicyInput(
                name="Review policy",
                scope="project",
                scope_id=project["project"]["project_id"],
                guidelines={"style": "Retain the stated uncertainty."},
            ),
            key(),
        )
    else:
        # A draft saved again is another draft, which must invalidate exact review input even though the
        # English bytes and the absence of accepted heads are unchanged.
        services.editor.save(
            eid,
            1,
            DraftSave(
                operation_id=key(),
                client_id="marks-fixture",
                expected_sequence=original["sequence"],
                expected_parent_revision=0,
                text=original["text"],
                marks=[{"start": 0, "end": 5, "kind": "bold"}],
            ),
        )
    assert services.editor.state(eid, 1)["draft"]["text"] == original["text"]
    current = services.external_reviews.detail(record["record_id"])
    assert current["currentness"]["output_stale"] and not current["independently_verified"]
    assert current["verifications"][-1]["stale"]
    with pytest.raises(KanavaError) as error:
        submit(review_work, context_data=pending)
    assert error.value.code == "REVIEW_STALE"


@pytest.mark.parametrize("legacy", [False, True])
def test_source_first_review_pins_current_formatting(review_work, monkeypatch, legacy):
    services, project, _, _, _ = review_work
    version_id = project["source_edition"]["active_text_version_id"]
    with monkeypatch.context() as capture:
        if legacy:
            builder = services.external_reviews.contexts
            build = builder.build_in
            capture.setattr(
                builder,
                "build_in",
                lambda *args, **kwargs: build(*args, **{**kwargs, "legacy_formatting": True}),
            )
        record = submit(review_work)
        verify(review_work)
        pending = context(review_work)
    unchanged = services.external_reviews.detail(record["record_id"])
    assert unchanged["independently_verified"] and not unchanged["currentness"]["output_stale"]
    before = next(item["content"] for item in pending["revealed"] if item["reference_id"] == "source_1")
    if legacy:
        assert "formatting_revision" not in before
    else:
        assert before["formatting"] == "body" and before["formatting_revision"] == 0

    services.editor.formatting(
        version_id,
        1,
        FormattingInput(
            operation_id=key(),
            expected_revision=0,
            old_formatting="body",
            new_formatting="h2",
            reason="Section heading",
        ),
    )

    current = services.external_reviews.detail(record["record_id"])
    assert current["currentness"]["output_stale"] and not current["independently_verified"]
    assert current["verifications"][-1]["stale"]
    with pytest.raises(KanavaError) as error:
        submit(review_work, context_data=pending)
    assert error.value.code == "REVIEW_STALE"

    fresh = pages(review_work, open_only(review_work), "source")
    segment = next(item["content"] for item in fresh if item["reference_id"] == "source_1")
    assert segment["initial_formatting"] == "body"
    assert segment["formatting"] == "h2" and segment["formatting_revision"] == 1


def test_ambiguity_missing_evidence_and_cross_segment_dispositions(review_work):
    services, _, _, run, _ = review_work
    shared = {
        "analysis_id": "shared-fixture",
        "segment_ids": [1, 2],
        "analysis": "One synthetic construction spans both segments; each needs its own disposition.",
    }
    submit(review_work, 1, shared_analysis=shared, context_data=context(review_work, 1, radius=1))
    assert services.external_reviews.status(run)["shared_scope_missing"] == [2]
    submit(review_work, 2, shared_analysis_ids=["shared-fixture"])
    submit(
        review_work,
        3,
        "supported_ambiguity",
        decision="Retain the supported ambiguity; no invented resolution.",
    )
    submit(
        review_work,
        4,
        "needs_investigation",
        decision="The cited witness is unavailable; retrieve the exact page before deciding.",
    )
    state = services.external_reviews.status(run)
    assert state["all_segments_examined"] and state["full_coverage"]
    assert state["counts"]["uncertain"] == 2 and state["counts"]["needs_investigation"] == 1
    assert not state["current_output_independently_verified"]


def test_review_only_authority_and_retry_new_assignment_and_restart(review_work):
    services, project, eid, _, _ = review_work
    request = ReviewRunStart(
        operation_id=key(),
        translation_edition_id=eid,
        expected_text_version_id=project["source_edition"]["active_text_version_id"],
        label="Separate review-only run",
        lead_reviewer_id="read-only",
        edit_authority="review_only",
    )
    started = services.external_reviews.start(project["project"]["project_id"], request)
    assert services.external_reviews.start(project["project"]["project_id"], request) == started
    session = services.external_reviews.session(
        started["run_id"],
        ReviewSessionOpen(
            operation_id=key(),
            reviewer_id="read-only",
            external_session_id="read-only-fixture",
            tool="pytest",
            execution_evidence="Synthetic read-only fixture.",
        ),
    )
    work = (services, project, eid, started["run_id"], {"lead": session["session_id"]})
    submit(
        work, 2, "correct", exact_edit={"start": 6, "end": 11, "old_text": "error", "new_text": "correction"}
    )
    with pytest.raises(KanavaError) as error:
        correct(work, 2)
    assert error.value.code == "REVIEW_AUTHORITY"
    assert services.editor.state(eid, 2)["draft"]["sequence"] == 1
    assert services.external_reviews.status(review_work[3])["counts"]["reviewed"] == 0
    restarted = Services(services.workspace.repo.directory)
    assert restarted.external_reviews.start(project["project"]["project_id"], request) == started
    assert restarted.external_reviews.status(started["run_id"])["counts"]["reviewed"] == 1


def test_large_assignment_returns_receipt_and_resumes_frozen_bindings_between_note_saves(
    tmp_path, monkeypatch
):
    app = create_app(tmp_path / "library", enable_workers=False, allowed_hosts=["testserver"])
    services = app.state.services
    count, source = 2667, "བོད་ ཡིག།"
    project = services.projects.create(
        ProjectCreate(
            title="Large review assignment",
            text="\n\n".join([source] * count),
            auto_process=False,
        ),
        key(),
    )
    pid = project["project"]["project_id"]
    version = project["source_edition"]["active_text_version_id"]
    eid = project["editions"][0]["translation_edition_id"]
    repo = services.workspace.repo
    with repo.transaction() as db:
        provenance = repo.artifact(db, {"actor": "synthetic software fixture"})
    services.projects.segment(
        version,
        [
            SegmentProposal(
                text=source,
                type="prose",
                formatting="body",
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
        ]
        * count,
        provenance,
    )

    draft_path = f"/api/editions/{eid}/segments/{count}/draft"
    run_path = f"/api/projects/{pid}/review-runs"
    request = {
        "operation_id": key(),
        "label": "Large review",
        "lead_reviewer_id": "fixture-lead",
        "translation_edition_id": eid,
        "expected_text_version_id": version,
        "expected_segment_count": count,
    }
    draft = {"client_id": "editor", "expected_parent_revision": 0}
    bound, binding_started, release_binding, saving_note = (
        [],
        threading.Event(),
        threading.Event(),
        threading.Event(),
    )
    hold_chunk = threading.Event()
    bind, save_note = services.external_reviews._binding, services.annotations.save

    def observe_binding(db, edition, segment_id, **kwargs):
        if hold_chunk.is_set() and not bound:
            binding_started.set()
            assert release_binding.wait(10)
        bound.append(segment_id)
        return bind(db, edition, segment_id, **kwargs)

    def observe_note(*args):
        saving_note.set()
        return save_note(*args)

    monkeypatch.setattr(services.external_reviews, "_binding", observe_binding)
    monkeypatch.setattr(services.annotations, "save", observe_note)
    with TestClient(app, headers={"X-Kanava-Client": "agent-cli"}) as client:
        assert (
            client.put(
                draft_path,
                json={
                    **draft,
                    "operation_id": key(),
                    "expected_sequence": 0,
                    "text": "English at assignment.",
                },
            ).status_code
            == 200
        )
        started = time.monotonic()
        response = client.post(run_path, json=request)
        assert response.status_code == 200, response.text
        assert time.monotonic() - started < 30
        assert not bound
        receipt = response.json()
        status_path = f"/api/review-runs/{receipt['run_id']}/status"
        receipt_path = f"/api/operations/{request['operation_id']}"
        assert client.get(receipt_path).json()["result"] == receipt
        assert client.get(status_path).json()["bound"] == 0

        hold_chunk.set()
        with ThreadPoolExecutor(max_workers=2) as pool:
            chunk = pool.submit(services.pipeline.backfills.run_next)
            try:
                assert binding_started.wait(10)
                note = pool.submit(
                    client.put,
                    f"/api/projects/{pid}/annotations/note-during-assignment",
                    headers={"X-Kanava-Client": "browser"},
                    json={
                        "operation_id": key(),
                        "expected_revision": 0,
                        "annotation": {
                            "type": "editorial",
                            "body": "Saving while a review binds.",
                            "text_version_id": version,
                            "translation_edition_id": eid,
                            "segment_id": 1,
                        },
                    },
                )
                assert saving_note.wait(10)
            finally:
                release_binding.set()
            assert chunk.result(10)
            saved = note.result(10)
            assert saved.status_code == 200, saved.text
        progress = client.get(status_path).json()
        assert 0 < progress["bound"] == len(bound) <= services.pipeline.backfills.CHUNK_HEADS
        assert (
            client.put(
                draft_path,
                json={
                    **draft,
                    "operation_id": key(),
                    "expected_sequence": 1,
                    "text": "English after the receipt.",
                },
            ).status_code
            == 200
        )

    reopened = create_app(repo.directory, enable_workers=False, allowed_hosts=["testserver"])
    worker = reopened.state.services.pipeline.backfills
    with TestClient(reopened, headers={"X-Kanava-Client": "agent-cli"}) as client:
        assert client.post(run_path, json=request).json() == receipt
        assert (
            client.post(run_path, json={**request, "expected_segment_count": count - 1}).json()["code"]
            == "IDEMPOTENCY_CONFLICT"
        )
        assert client.get(status_path).json()["bound"] == progress["bound"]
        for _ in range(count):
            if not worker.run_next():
                break
        status = client.get(status_path, params={"offset": count - 1, "limit": 1}).json()
        assert status["counts"]["unreviewed"] == status["total"] == count
        inventory_ref = status["run"]["inventory_ref"]
        inventory = client.get(f"/api/artifacts/{inventory_ref}").json()
        assert [item["segment_id"] for item in inventory["entries"]] == list(range(1, count + 1))
        frozen_ref = inventory["entries"][-1]["binding_ref"]
        frozen = client.get(f"/api/artifacts/{frozen_ref}").json()
        assert frozen["text_sha256"] == digest("English at assignment.")
        (last,) = status["items"]
        assert last["binding"]["text_sha256"] == digest("English after the receipt.")
        assert client.post(run_path, json=request).json() == receipt
        assert client.get(status_path, params={"limit": 1}).json()["run"]["inventory_ref"] == inventory_ref


def test_api_ui_coverage_and_frozen_draft_qc_inventory(review_work):
    services, _, eid, run, _ = review_work
    record = submit(review_work)
    app = create_app(services.workspace.repo.directory, enable_workers=False, allowed_hosts=["testserver"])
    with TestClient(app) as client:
        exposed = client.get(f"/api/editions/{eid}/segments/1/external-reviews").json()
        assert exposed["items"][0]["decision_ref"] == record["decision_ref"]
        assert (
            client.get(f"/api/review-records/{record['record_id']}").json()["question"] == record["question"]
        )
        first = client.get(f"/api/review-runs/{run}/status?limit=2").json()
        second = client.get(f"/api/review-runs/{run}/status?offset=2&limit=2").json()
        assert first["next_offset"] == 2 and second["next_offset"] is None
        qc = client.get(f"/api/review-runs/{run}/terminology").json()
        assert qc["input_kinds"] == {"draft": 4, "accepted_revision": 0, "untranslated": 0}
        assert qc["total"] == 4 and not qc["lexical_qc_complete"]
        assert all(item["findings"][0]["code"] == "LEXICAL_VERDICT_NOT_CHECKED" for item in qc["items"])


def test_review_status_uses_native_current_human_ready_not_historical_row(accepted_work, person_actor):
    services, project, eid, _ = accepted_work
    services.editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), key())
    run = services.external_reviews.start(
        project["project"]["project_id"],
        ReviewRunStart(
            operation_id=key(),
            translation_edition_id=eid,
            expected_text_version_id=project["source_edition"]["active_text_version_id"],
            label="Synthetic approval currentness",
            lead_reviewer_id="fixture-lead",
        ),
    )["run_id"]
    assert services.external_reviews.status(run)["counts"]["human_ready"] == 1
    services.policies.save(
        "changed-policy",
        PolicyInput(
            name="Changed policy",
            scope="project",
            scope_id=project["project"]["project_id"],
            guidelines={"style": "Changed instructions."},
            # A term of the passage's own Tibetan: reworded guidelines alone leave a Ready mark as it is.
            entries=[
                GlossaryEntry(
                    entry_id="term",
                    headword=services.editor.state(eid, 1)["segment"]["source_text"][:3],
                    preferred="term",
                )
            ],
        ),
        key(),
    )
    assert not services.editor.state(eid, 1)["ready"]
    assert services.external_reviews.status(run)["counts"]["human_ready"] == 0
    with services.workspace.repo.connection() as db:
        assert (
            db.execute("SELECT ready FROM ready WHERE edition_id=? AND segment_id=1", (eid,)).fetchone()[0]
            == 1
        )


def test_backup_empty_library_restore_keeps_records_and_exact_receipts(review_work, tmp_path):
    from kanava.file_backups import export_library, restore_library

    services, project, eid, run, sessions = review_work
    record = submit(review_work)
    checked = verify(review_work)
    export_library(services.workspace.repo.directory, tmp_path / "checkpoint")
    restore_library(tmp_path / "checkpoint", tmp_path / "restored")
    restored = Services(tmp_path / "restored")
    retained = restored.external_reviews.detail(record["record_id"])
    assert retained["decision_ref"] == record["decision_ref"]
    assert retained["verifications"] == checked["record"]["verifications"]
    assert retained["independently_verified"] and not retained["currentness"]["output_stale"]
    assert restored.external_reviews.status(run)["counts"]["reviewed"] == 1


from test_completed_nontext import mapped as mapped  # noqa: E402
from test_completed_packages import client as client  # noqa: E402
from test_completed_packages import imported  # noqa: E402
from test_completed_packages import package as package  # noqa: E402


def test_image_only_source_can_retain_four_sections_without_fake_translation(client, mapped):
    package, _ = mapped
    native = imported(client, package)
    services = client.app.state.services
    run = services.external_reviews.start(
        native["project_id"],
        ReviewRunStart(
            operation_id=key(),
            translation_edition_id=native["edition_id"],
            expected_text_version_id=native["text_version_id"],
            label="Image fixture",
            lead_reviewer_id="image-fixture",
        ),
    )["run_id"]
    session = services.external_reviews.session(
        run,
        ReviewSessionOpen(
            operation_id=key(),
            reviewer_id="image-fixture",
            external_session_id="image-software-test",
            tool="pytest",
            execution_evidence="Synthetic image object, no Tibetan accuracy asserted.",
        ),
    )["session_id"]
    work = (
        services,
        {"project": {"project_id": native["project_id"]}},
        native["edition_id"],
        run,
        {"lead": session},
    )
    record = submit(
        work,
        1,
        "source_limited",
        decision="Preserve the image and absent transcription; this fixture does not read the image.",
    )
    assert record["outcome"] == "source_limited" and record["binding"]["revision"] == 0
    assert services.external_reviews.status(run)["counts"]["source_limited"] == 1


def test_external_review_rejects_disallowed_models_and_undeclared_codex(review_work):
    services, _, _, run_id, _ = review_work
    for tool, model in [
        ('Codex', 'gpt-6.2-astra'),
        ('Codex', None),
        ('Claude', 'claude-fable-5'),
        ('external', 'GPT-6 Astra Pro'),
        ('Gemini', 'gemini-4-argon'),
        ('Codex', 'gpt-6-luna'),
    ]:
        with pytest.raises(KanavaError, match='disabled|Declare'):
            services.external_reviews.session(
                run_id,
                ReviewSessionOpen(
                    operation_id=key(),
                    reviewer_id='fixture-lead',
                    external_session_id=key(),
                    tool=tool,
                    model=model,
                    execution_evidence='Synthetic policy check.',
                ),
            )
    accepted = services.external_reviews.session(
        run_id,
        ReviewSessionOpen(
            operation_id=key(),
            reviewer_id='fixture-lead',
            external_session_id=key(),
            tool='Codex',
            model='gpt-7-sol',
            execution_evidence='Synthetic policy check.',
        ),
    )
    assert accepted['model'] == 'gpt-7-sol'
    astra = services.external_reviews.session(
        run_id,
        ReviewSessionOpen(
            operation_id=key(),
            reviewer_id='fixture-lead',
            external_session_id=key(),
            tool='Codex',
            model='gpt-6.3-astra',
            execution_evidence='Synthetic policy check.',
        ),
    )
    assert astra['model'] == 'gpt-6.3-astra'
