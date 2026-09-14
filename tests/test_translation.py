from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import response_for, retain_execution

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
            policy = w.repo.document(db, w.head(db, edition["translation_edition_id"], 1)["policy_snapshot_ref"])
            assert policy["guidelines"] == []
            assert w.repo.content(db, request.context_snapshot_ref).find("ཆོས།".encode()) >= 0


def test_invalid_second_output_rolls_back_first_and_retains_failure(work, segmented):
    w, _, _, t = work
    request = prepare(work, segmented)
    response = response_for(request)
    response.outputs[1].alignment[0].source_token_ids = [1]
    attempt = retain_execution(w, request, response)
    with pytest.raises(KanavaError):
        t.commit(request.request_id, attempt, response)
    with w.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM revisions").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM token_index WHERE side='target'").fetchone()[0] == 0
        records = db.execute("SELECT id FROM records WHERE kind='validation'").fetchall()
        assert len(records) == 1
        assert w.repo.load(db, records[0][0])["result"] == "fail"


def test_two_generations_cannot_overwrite_first(work, segmented):
    w, _, _, t = work
    first, second = prepare(work, segmented, "req1"), prepare(work, segmented, "req2")
    r1, r2 = response_for(first), response_for(second, "Different words.")
    a1, a2 = retain_execution(w, first, r1), retain_execution(w, second, r2)
    with ThreadPoolExecutor(2) as pool:
        calls = [pool.submit(t.commit, first.request_id, a1, r1), pool.submit(t.commit, second.request_id, a2, r2)]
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
