from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import response_for, retain_execution

from kanava.contracts import TranslationIssue
from kanava.domain import TARGET_TOKENIZER
from kanava.errors import KanavaError


def prepare(work, segmented, request_id="request1"):
    return work[3].prepare([e["translation_edition_id"] for e in segmented["editions"]], 1, request_id)


def test_initial_two_editions_atomic_and_exact_retry(work, segmented):
    w, _, _, t = work
    request = prepare(work, segmented)
    response = response_for(request)
    attempt = retain_execution(w, request, response)
    result = t.commit(request.request_id, attempt, response)
    assert result["kind"] == "accepted" and len(result["revisions"]) == 2
    assert t.commit(request.request_id, attempt, response) == result
    with w.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM revisions").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM heads").fetchone()[0] == 2
        for edition in segmented["editions"]:
            policy = w.repo.document(
                db, w.head(db, edition["translation_edition_id"], 1)["policy_snapshot_ref"]
            )
            assert policy["guidelines"] == []
            assert w.repo.content(db, request.context_snapshot_ref).find("ཆོས།".encode()) >= 0


def test_invalid_second_output_rolls_back_first_and_retains_failure(work, segmented):
    w, _, _, t = work
    request = prepare(work, segmented)
    response = response_for(request)
    # The second edition's translation doubts a Tibetan word the passage does not have.
    response.outputs[1].translation_issues = [
        TranslationIssue(code='other_uncertainty', source_token_ids=[999], note='A doubt about no word.')
    ]
    attempt = retain_execution(w, request, response)
    with pytest.raises(KanavaError) as refused:
        t.commit(request.request_id, attempt, response)
    assert refused.value.code == 'ALIGNMENT_REFERENCE_INVALID'
    with w.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM revisions").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM token_index WHERE side='target'").fetchone()[0] == 0
        records = db.execute("SELECT id FROM records WHERE kind='validation'").fetchall()
        assert len(records) == 1
        assert w.repo.load(db, records[0][0])["result"] == "fail"


@pytest.mark.parametrize("same_algorithm", [True, False])
def test_pending_request_survives_regex_update_and_records_actual_version(
    work, segmented, monkeypatch, same_algorithm
):
    w, _, _, t = work
    installed = TARGET_TOKENIZER["regex_version"]
    with monkeypatch.context() as old:
        old.setitem(TARGET_TOKENIZER, "regex_version", "2026.1.1")
        if not same_algorithm:
            old.setitem(TARGET_TOKENIZER, "profile_id", "other-algorithm")
        request = prepare(work, segmented)
    response = response_for(request)
    attempt = retain_execution(w, request, response)
    if not same_algorithm:
        with pytest.raises(KanavaError) as exc:
            t.commit(request.request_id, attempt, response)
        assert exc.value.code == "TOKEN_SNAPSHOT_INVALID"
        return
    result = t.commit(request.request_id, attempt, response)
    assert result["kind"] == "accepted"
    with w.repo.connection() as db:
        for pair in result["revisions"]:
            requested = request.target_tokenizer_profile_refs[pair["target_language"]]
            snapshot = w.repo.load(db, pair["target_token_snapshot_id"])
            validation = w.repo.load(db, pair["validation_record_id"])
            assert w.repo.document(db, requested)["regex_version"] == "2026.1.1"
            assert w.repo.document(db, snapshot["profile_ref"])["regex_version"] == installed
            assert {requested, snapshot["profile_ref"]} <= set(validation["dependency_refs"])


def test_two_generations_cannot_overwrite_first(work, segmented):
    w, _, _, t = work
    first, second = prepare(work, segmented, "req1"), prepare(work, segmented, "req2")
    r1, r2 = response_for(first), response_for(second, "Different words.")
    a1, a2 = retain_execution(w, first, r1), retain_execution(w, second, r2)
    with ThreadPoolExecutor(2) as pool:
        calls = [
            pool.submit(t.commit, first.request_id, a1, r1),
            pool.submit(t.commit, second.request_id, a2, r2),
        ]
        results = [f.result() for f in calls]
    assert sorted(r["kind"] for r in results) == ["accepted", "proposals"]
    with w.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM revisions").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM proposal_state WHERE state='conflicted'").fetchone()[0] == 2


def test_response_cannot_be_swapped_after_execution(work, segmented):
    w, _, _, t = work
    request = prepare(work, segmented)
    response = response_for(request)
    attempt = retain_execution(w, request, response)
    response.outputs[0].target_text = "An unrelated substitution."
    with pytest.raises(KanavaError) as exc:
        t.commit(request.request_id, attempt, response)
    assert exc.value.code == "RESPONSE_ENVELOPE_INVALID"
