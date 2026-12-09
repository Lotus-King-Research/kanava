from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import response_for, retain_execution

from kanava.contracts import DraftCommit, DraftSave, FormattingInput, Proposal, ProposalDecision, ReadyInput
from kanava.editing import Editor
from kanava.errors import KanavaError
from kanava.integrity import digest
from kanava.storage import now


@pytest.fixture
def accepted(work, segmented):
    w, _, policies, translations = work
    request = translations.prepare([e["translation_edition_id"] for e in segmented["editions"]], 1, "req")
    response = response_for(request)
    result = translations.commit(request.request_id, retain_execution(w, request, response), response)
    return Editor(w, policies, translations), result["revisions"][0]


def save_input(text, sequence=0, revision=1, operation="save1", alignment=None, **kwargs):
    return DraftSave(
        client_id="window1",
        operation_id=operation,
        expected_sequence=sequence,
        expected_parent_revision=revision,
        text=text,
        alignment=alignment,
        **kwargs,
    )


def test_draft_survives_restart_even_without_alignment(work, accepted):
    editor, pair = accepted
    eid = pair["translation_edition_id"]
    draft = editor.save(eid, 1, save_input("A new inline edit."))
    assert draft["alignment_valid"] is False
    editor2 = Editor(work[0], work[2], work[3])
    state = editor2.state(eid, 1)
    assert state["draft"]["text"] == "A new inline edit."
    assert state["head"]["revision"] == 1
    with pytest.raises(KanavaError) as exc:
        editor2.commit(
            eid,
            1,
            DraftCommit(
                operation_id="commit", expected_sequence=1, expected_parent_revision=1, reason="Save edit"
            ),
        )
    assert exc.value.code == "ALIGNMENT_INCOMPLETE"
    assert editor2.state(eid, 1)["draft"]["text"] == "A new inline edit."


def test_late_model_result_cannot_replace_unsaved_head_draft(work, segmented):
    w, _, policies, t = work
    editor = Editor(w, policies, t)
    request = t.prepare([e["translation_edition_id"] for e in segmented["editions"]], 1, "late")
    eid = segmented["editions"][0]["translation_edition_id"]
    editor.save(eid, 1, save_input("Typing while AI runs", revision=0))
    response = response_for(request)
    result = t.commit(request.request_id, retain_execution(w, request, response), response)
    assert result["kind"] == "proposals"
    assert editor.state(eid, 1)["head"] is None
    assert editor.state(eid, 1)["draft"]["text"] == "Typing while AI runs"
    assert editor.state(eid, 1)["proposals"][0]["state"] == "conflicted"
    other = editor.state(segmented["editions"][1]["translation_edition_id"], 1)
    assert other["head"] is None and other["proposals"][0]["state"] == "pending"


def test_draft_two_windows_detect_conflict(accepted):
    editor, pair = accepted
    eid = pair["translation_edition_id"]

    def save(i):
        try:
            return editor.save(eid, 1, save_input(str(i), operation=f"save{i}"))["sequence"]
        except KanavaError as exc:
            return exc.code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(save, [1, 2]))
    assert set(results) == {1, "DRAFT_CONFLICT"}


def test_valid_manual_alignment_creates_revision_without_fabricated_ai(accepted):
    editor, pair = accepted
    eid = pair["translation_edition_id"]
    groups = editor._head_alignment(pair)
    draft = editor.save(eid, 1, save_input("Different words.", alignment=groups))
    assert draft["alignment_valid"]
    result = editor.commit(
        eid,
        1,
        DraftCommit(
            operation_id="commit1", expected_sequence=1, expected_parent_revision=1, reason="Human revision"
        ),
    )
    assert result["revision"]["revision"] == 2
    assert result["revision"]["origin"] == "human"
    assert result["revision"]["request_id"] is None
    assert result["draft"]["sequence"] == 2
    history = editor.history(eid, 1)
    assert [r["target_text"] for r in history] == ["Different words.", "Tibetan text."]


def proposal(editor, pair, text, start, end, replacement, pid="proposal1", sequence=1):
    p = Proposal(
        proposal_id=pid,
        request_id=None,
        attempt_id=None,
        project_id=pair["project_id"],
        translation_edition_id=pair["translation_edition_id"],
        text_version_id=pair["text_version_id"],
        segment_id=1,
        base_revision=1,
        base_draft_sequence=sequence,
        base_text_sha256=digest(text),
        start=start,
        end=end,
        old_text=text[start:end],
        new_text=replacement,
        reason="Test exact anchored edit",
        policy_snapshot_ref=pair["policy_snapshot_ref"],
        source_token_snapshot_id=pair["source_token_snapshot_id"],
        created_at=now(),
    )
    editor.add_proposal(p)
    return p


def test_suggestion_uses_scalar_range_with_repeated_strings(accepted):
    editor, pair = accepted
    text = "😃 the word, the word"
    editor.save(pair["translation_edition_id"], 1, save_input(text))
    p = proposal(editor, pair, text, 16, 20, "phrase")
    result = editor.decide(
        ProposalDecision(
            operation_id="accept1", proposal_ids=[p.proposal_id], decision="accept", client_id="window1"
        )
    )
    assert result["draft"]["text"] == "😃 the word, the phrase"
    assert not result["draft"]["alignment_valid"]
    assert result["draft"]["origin"] == "accepted_suggestion"
    assert (
        editor.decide(
            ProposalDecision(
                operation_id="accept1", proposal_ids=[p.proposal_id], decision="accept", client_id="window1"
            )
        )
        == result
    )


def test_suggestion_stale_never_fuzzy_relocated(accepted):
    editor, pair = accepted
    eid = pair["translation_edition_id"]
    editor.save(eid, 1, save_input("word word"))
    p = proposal(editor, pair, "word word", 5, 9, "second")
    editor.save(eid, 1, save_input("new word word", sequence=1, operation="save2"))
    with pytest.raises(KanavaError) as exc:
        editor.decide(
            ProposalDecision(
                operation_id="accept", proposal_ids=[p.proposal_id], decision="accept", client_id="window1"
            )
        )
    assert exc.value.code == "PROPOSAL_STALE"
    state = editor.state(eid, 1)
    assert state["draft"]["text"] == "new word word" and state["proposals"][0]["state"] == "conflicted"


def test_overlapping_batch_is_atomic(accepted):
    editor, pair = accepted
    eid = pair["translation_edition_id"]
    editor.save(eid, 1, save_input("abcdef"))
    proposal(editor, pair, "abcdef", 0, 3, "X", "p1")
    proposal(editor, pair, "abcdef", 2, 4, "Y", "p2")
    with pytest.raises(KanavaError) as exc:
        editor.decide(
            ProposalDecision(
                operation_id="accept", proposal_ids=["p1", "p2"], decision="accept", client_id="window1"
            )
        )
    assert exc.value.code == "PROPOSAL_AMBIGUOUS"
    state = editor.state(eid, 1)
    assert state["draft"]["text"] == "abcdef"
    assert all(p["state"] == "pending" for p in state["proposals"])


def test_ready_is_human_exact_revision_and_changes_clear_it(accepted, person_actor):
    editor, pair = accepted
    eid = pair["translation_edition_id"]
    assert not editor.state(eid, 1)["ready"]
    editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), "ready1")
    assert editor.state(eid, 1)["ready"]
    assert editor.state(eid, 1)["reviews"][-1]["reviewer_kind"] == "human"
    editor.save(eid, 1, save_input("Changed text."))
    assert not editor.state(eid, 1)["ready"]
    with pytest.raises(KanavaError):
        editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), "ready2")


def test_formatting_cas_audit_leaves_manifest_immutable(work, accepted):
    editor, pair = accepted
    w = work[0]
    with w.repo.connection() as db:
        before = w.manifest(db, pair["text_version_id"])[1]
    change = FormattingInput(
        operation_id="format1",
        expected_revision=0,
        old_formatting="body",
        new_formatting="h1",
        reason="Title",
    )
    assert editor.formatting(pair["text_version_id"], 1, change)["formatting_revision"] == 1
    with pytest.raises(KanavaError):
        editor.formatting(pair["text_version_id"], 1, change.model_copy(update={"operation_id": "format2"}))
    with w.repo.connection() as db:
        assert w.manifest(db, pair["text_version_id"])[1] == before
