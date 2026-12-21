import json

import pytest
from test_pipeline import FixtureCli
from test_research_memory import library as library

from kanava.api import Services
from kanava.contracts import DraftSave, GlossaryEntry, PolicyInput, ProjectPipelineUpdate, ReadyInput
from kanava.integrity import digest, json_bytes
from kanava.pipeline import Pipeline
from kanava.storage import identity


def jobs(s):
    with s.workspace.repo.connection() as db:
        return [dict(row) for row in db.execute("SELECT * FROM jobs WHERE kind='review' ORDER BY rowid")]


def test_dictionary_permission_changes_queue_current_review_and_preserve_accepted_text(library, person_actor):
    from kanava.contracts import SettingSave
    from kanava.dictionary_access import NO_DICTIONARIES, save

    s, project, eid, pair = library
    s.editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), 'ready-before-permissions')
    save(s, 'global', SettingSave(expected_version=0, data={'sources': ['lotus_king']}))
    assert not jobs(s)  # An organization option alone grants nothing to this project.
    save(
        s, project['project']['project_id'], SettingSave(expected_version=0, data={'sources': ['lotus_king']})
    )
    assert jobs(s)[-1]['state'] == 'queued'
    assert not s.editor.state(eid, 1)['ready']
    save(s, 'global', SettingSave(expected_version=1, data={'sources': []}))
    queued = [job for job in jobs(s) if job['state'] == 'queued']
    assert len(queued) == 1
    with s.workspace.repo.connection() as db:
        policy = s.workspace.repo.document(db, json.loads(queued[0]['payload'])['policy_snapshot_ref'])
        assert policy['reference_dictionaries']['instructions'] == NO_DICTIONARIES
    assert s.editor.state(eid, 1)['head']['target_text'] == pair['target_text']


def policy(s, project, revision=0, style="Use concise English.", entries=None, again=None):
    """Save the project's instructions. Guideline text starts no review of its own, so a test of the review
    under changed instructions names the edition to review again after the save."""
    saved = s.policies.save(
        "instructions",
        PolicyInput(
            name="Translation instructions",
            scope="project",
            scope_id=project["project"]["project_id"],
            expected_revision=revision,
            guidelines={"style": style},
            entries=entries or [],
        ),
        identity(),
    )["policy"]
    if again:
        s.pipeline.review_again(again, identity())
    return saved


def test_review_again_after_a_rewording_reviews_under_the_new_text_and_leaves_accepted_text_and_ready(
    library, person_actor
):
    s, project, eid, pair = library
    s.editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), "ready")
    policy(s, project)
    assert jobs(s) == []  # Guideline text alone starts no review.
    assert s.editor.state(eid, 1)["ready"]  # And it leaves the Ready mark as it is.
    s.pipeline.review_again(eid, identity())
    assert len(jobs(s)) == 1 and jobs(s)[0]["state"] == "queued"
    payload = json.loads(jobs(s)[0]["payload"])
    assert (
        payload["pair_revision_id"] == pair["pair_revision_id"]
        and payload["policy_snapshot_ref"] != pair["policy_snapshot_ref"]
    )
    assert s.editor.state(eid, 1)["ready"]
    fixture = FixtureCli(s)
    assert Pipeline(s, fixture).run_next()
    context = fixture.calls[0][1]["context"]
    assert context["pair"] == pair and context["whole_source"]["source_text"] == "བོད་ ཡིག།\n\nཆོས།"
    assert context["policy"]["guidelines"][0]["sections"]["style"] == "Use concise English."
    state = s.editor.state(eid, 1)
    assert state["head"] == pair and state["draft"] is None and state["ready"]
    assert (
        state["reviews"][-1]["policy_snapshot_ref"] == payload["policy_snapshot_ref"]
        and not state["reviews"][-1]["policy_outdated"]
        and not state["reviews"][-1]["policy_reworded"]
    )
    assert state["proposals"][-1]["policy_snapshot_ref"] == payload["policy_snapshot_ref"]
    with s.workspace.repo.connection() as db:
        assert (
            db.execute("SELECT count(*) FROM ready WHERE ready=1").fetchone()[0] == 1
        )  # Historical evidence remains.


def test_reenabling_auto_review_respects_a_manually_paused_review(library):
    s, project, eid, _ = library
    policy(s, project, again=eid)
    (original,) = jobs(s)
    worker = Pipeline(s, FixtureCli(s))
    worker.control(original['id'], 'pause', expected_state='queued')
    project_id = project['project']['project_id']
    for enabled in (False, True):
        s.management.update_pipeline(
            project_id,
            ProjectPipelineUpdate(
                operation_id=f'toggle-review-{enabled}', stage='auto_review', enabled=enabled
            ),
        )
    assert [(job['id'], job['state']) for job in jobs(s)] == [(original['id'], 'paused')]
    assert not worker.run_next()


def test_unrelated_term_and_metadata_changes_do_not_queue_reviews(library):
    s, project, _, _ = library
    term = GlossaryEntry(entry_id="term", headword="unrelated-source-term", preferred="Other")
    policy(s, project, style="", entries=[term])
    assert jobs(s) == []
    term.headword = "བོད་"
    policy(s, project, revision=1, style="", entries=[term])
    assert len(jobs(s)) == 1
    policy(s, project, revision=2, style="", entries=[term])
    assert len(jobs(s)) == 1


def test_new_policy_coalesces_unstarted_reviews_and_retains_running_inputs(library):
    s, project, eid, _ = library

    def term(rendering):
        # A term of the passage's own Tibetan: each new rendering puts its review out of date.
        return [GlossaryEntry(entry_id="term", headword="བོད་", preferred=rendering)]

    policy(s, project, style="First instructions.", entries=term("One"), again=eid)
    first = jobs(s)[0]
    policy(s, project, revision=1, style="Second instructions.", entries=term("Two"), again=eid)
    assert (
        jobs(s)[0]["state"] == "cancelled" and json.loads(jobs(s)[0]["error"])["code"] == "POLICY_SUPERSEDED"
    )
    fixture = FixtureCli(s)

    def update(operation):
        if operation == "review":
            policy(s, project, revision=2, style="Third instructions.", entries=term("Three"), again=eid)

    fixture.during_call = update
    assert Pipeline(s, fixture).run_next()
    state = s.editor.state(eid, 1)
    assert state["reviews"][-1]["policy_outdated"] and state["proposals"][-1]["policy_outdated"]
    assert (
        fixture.calls[0][1]["context"]["policy"]["guidelines"][0]["sections"]["style"]
        == "Second instructions."
    )
    assert [job["state"] for job in jobs(s)] == ["cancelled", "completed", "queued"]
    fixture.during_call = None
    assert Pipeline(s, fixture).run_next()
    assert not s.editor.state(eid, 1)["reviews"][-1]["policy_outdated"]
    assert jobs(s)[0]["id"] == first["id"]


def test_restoring_reviewed_instructions_reuses_review_and_cancels_obsolete_queue(library):
    s, project, eid, _ = library
    policy(s, project, style="Reviewed instructions.", again=eid)
    fixture = FixtureCli(s)
    assert Pipeline(s, fixture).run_next()
    policy(s, project, revision=1, style="Obsolete pending instructions.", again=eid)
    s.policies.restore("instructions", 1, 2, "restore")
    s.pipeline.review_again(eid, identity())
    assert [job["state"] for job in jobs(s)] == ["completed", "cancelled"]
    assert not Pipeline(s, fixture).run_next()


def test_policy_change_queue_is_atomic_with_collection_revision(library, monkeypatch):
    s, project, _, _ = library
    monkeypatch.setattr(
        s.policies, "on_changed", lambda *args: (_ for _ in ()).throw(OSError("fixture queue failure"))
    )
    with pytest.raises(OSError):
        policy(s, project)
    assert s.policies.list() == [] and jobs(s) == []


def test_shared_selection_change_schedules_only_affected_retained_editions(library):
    s, project, _, _ = library
    pid = project["project"]["project_id"]
    s.policies.select_shared(pid, [], 0, "none")
    s.policies.save(
        "shared",
        PolicyInput(
            name="Shared",
            scope="global",
            entries=[GlossaryEntry(entry_id="term", headword="བོད་", preferred="Tibet")],
        ),
        "shared",
    )
    assert jobs(s) == []
    s.policies.select_shared(pid, ["shared"], 1, "select")
    assert len(jobs(s)) == 1


def test_policy_review_draft_binding_survives_restart_and_marks_intervening_suggestion_stale(library):
    s, project, eid, pair = library
    draft = s.editor.save(
        eid,
        1,
        DraftSave(
            client_id="first",
            operation_id="draft",
            expected_sequence=0,
            expected_parent_revision=1,
            text=pair["target_text"],
            alignment=pair["alignment"],
        ),
    )
    policy(s, project, again=eid)
    snapshot = json.loads(jobs(s)[0]["payload"])
    assert snapshot["draft_sequence"] == draft["sequence"]
    s.editor.save(
        eid,
        1,
        DraftSave(
            client_id="second",
            operation_id="later",
            expected_sequence=draft["sequence"],
            expected_parent_revision=1,
            text=pair["target_text"],
            alignment=pair["alignment"],
            marks=[{"start": 0, "end": 7, "kind": "italic"}],
        ),
    )
    restarted = Services(s.workspace.repo.path.parent)
    fixture = FixtureCli(restarted)
    assert Pipeline(restarted, fixture).run_next()
    state = restarted.editor.state(eid, 1)
    assert state["proposals"][-1]["state"] == "conflicted" and state["draft"]["marks"][0]["kind"] == "italic"
    prompt = fixture.calls[0][1]
    assert prompt["context"]["policy"]["policy_snapshot_ref"] == snapshot["policy_snapshot_ref"]
    with restarted.workspace.repo.connection() as db:
        retained = restarted.workspace.repo.document(db, prompt["request"]["context_ref"])
        assert digest(json_bytes(retained["policy"])) == snapshot["policy_snapshot_ref"]


@pytest.mark.parametrize('started', [False, True])
def test_reselecting_same_policy_reactivates_superseded_review_without_duplicate_request(library, started):
    s, project, eid, _ = library
    pid = project['project']['project_id']
    s.policies.select_shared(pid, [], 0, 'none')
    s.policies.save(
        'shared',
        PolicyInput(name='Shared', scope='global', guidelines={'style': 'Selected instructions.'}),
        'shared',
    )
    s.policies.select_shared(pid, ['shared'], 1, 'first-selection')
    s.pipeline.review_again(eid, identity())
    job_id = jobs(s)[0]['id']
    fixture = FixtureCli(s)
    pipeline = Pipeline(s, fixture)
    if started:
        fixture.during_call = lambda operation: pipeline.control(job_id, 'pause')
        assert pipeline.run_next()
        pipeline.control(job_id, 'resume')
    s.policies.select_shared(pid, [], 2, 'deselection')
    s.pipeline.review_again(eid, identity())
    assert jobs(s)[0]['state'] == 'cancelled'
    s.policies.select_shared(pid, ['shared'], 3, 'reselection')
    s.pipeline.review_again(eid, identity())
    assert [(job['id'], job['state']) for job in jobs(s)] == [
        (job_id, 'queued'),
        (jobs(s)[1]['id'], 'cancelled'),
    ]
    fixture.during_call = None
    assert pipeline.run_next()
    assert jobs(s)[0]['state'] == 'completed'
    assert not s.editor.state(eid, 1)['reviews'][-1]['policy_outdated']
    assert len(fixture.calls) == 1  # A previously completed response is reconciled, not executed again.
    assert not pipeline.run_next()
