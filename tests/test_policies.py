import pytest
from conftest import response_for, retain_execution

from kanava.contracts import GlossaryEntry, Guidelines, PolicyInput, ReadyInput
from kanava.editing import Editor
from kanava.errors import KanavaError


def entry(word="བོད་", preferred="Tibetan", eid="e1"):
    return GlossaryEntry(entry_id=eid, headword=word, preferred=preferred)


def test_precedence_conflict_and_empty_default_style(work, segmented):
    w, _, p, t = work
    project = segmented["project"]["project_id"]
    eid = segmented["editions"][0]["translation_edition_id"]
    p.save("global1", PolicyInput(name="Shared", scope="global", entries=[entry()]), "p1")
    p.save("global2", PolicyInput(name="Other", scope="global", entries=[entry(preferred="Tibet")]), "p2")
    with w.repo.connection() as db:
        policy = p.effective(db, w.edition(db, eid))
        assert len(policy["conflicts"]) == 1
        assert policy["guidelines"] == []
    with pytest.raises(KanavaError) as exc:
        t.prepare([eid], 1, "blocked")
    assert exc.value.code == "POLICY_CONFLICT"
    p.save(
        "local",
        PolicyInput(
            name="Project override", scope="project", scope_id=project, entries=[entry(preferred="Tibetan")]
        ),
        "p3",
    )
    with w.repo.connection() as db:
        policy = p.effective(db, w.edition(db, eid))
        assert policy["conflicts"] == []
        assert len(policy["entries"]) == 1 and policy["entries"][0]["preferred"] == "Tibetan"


def test_unrelated_entry_update_keeps_ready_relevant_update_flags(work, segmented, person_actor):
    w, _, policies, translations = work
    editor = Editor(w, policies, translations)
    eid = segmented["editions"][0]["translation_edition_id"]
    policies.save("global", PolicyInput(name="Glossary", scope="global", entries=[entry()]), "p1")
    request = translations.prepare([eid], 1, "req")
    response = response_for(request)
    translations.commit(request.request_id, retain_execution(w, request, response), response)
    editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), "ready1")
    policies.save(
        "global",
        PolicyInput(
            name="Glossary",
            scope="global",
            expected_revision=1,
            entries=[entry(), entry("ཆོས", "Dharma", "e2")],
        ),
        "p2",
    )
    assert editor.state(eid, 1)["ready"]
    policies.save(
        "global",
        PolicyInput(
            name="Glossary",
            scope="global",
            expected_revision=2,
            entries=[entry(preferred="Tibet"), entry("ཆོས", "Dharma", "e2")],
        ),
        "p3",
    )
    state = editor.state(eid, 1)
    assert state["needs_policy_review"] and not state["ready"]
    assert state["head"]["target_text"] == "Tibetan text."
    assert len(policies.impact("global")["affected"]) == 1
    editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), "ready2")
    assert editor.state(eid, 1)["ready"]


def test_guideline_updates_leave_passages_current_and_preserve_history(work, segmented):
    w, _, p, _ = work
    eid = segmented["editions"][0]["translation_edition_id"]
    with w.repo.transaction() as db:
        before = p.pin(db, w.edition(db, eid))
    p.save(
        "style",
        PolicyInput(name="Voice", scope="global", guidelines=Guidelines(style="Keep sentences concise.")),
        "p1",
    )
    with w.repo.connection() as db:
        # Reworded guidelines put nothing out of date; the exact comparison still tells the two apart.
        assert not p.status(db, w.edition(db, eid), "anything", before)["outdated"]
        retained, current = w.repo.document(db, before), p.effective(db, w.edition(db, eid))
        assert p.fingerprint(retained, "anything") != p.fingerprint(current, "anything")
        assert retained["guidelines"] == []
