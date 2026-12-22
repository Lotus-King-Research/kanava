"""Request actors must not leak between the agent, GUI, and native worker."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import two_translations
from fastapi.testclient import TestClient
from test_pipeline import FixtureCli

from kanava.api import Services, create_app
from kanava.contracts import AnnotationInput, AnnotationSave, DraftCommit, DraftSave, ReadyInput
from kanava.errors import KanavaError
from kanava.translation_versions import TranslationVersions
from scripts.serve_test import seed


def events(repo, entity_id, kind):
    with repo.connection() as db:
        return [
            repo.document(db, row[0])
            for row in db.execute(
                "SELECT artifact_ref FROM events WHERE entity_id=? AND kind=? ORDER BY sequence",
                (entity_id, kind),
            )
        ]


def test_writes_without_an_explicit_editor_keep_system_attribution(tmp_path):
    services = Services(tmp_path)
    project = seed(services)
    eid = project['editions'][0]['translation_edition_id']
    head = services.editor.state(eid, 1)['head']
    draft = services.editor.save(
        eid,
        1,
        DraftSave(
            operation_id='system-draft',
            client_id='worker',
            expected_sequence=0,
            expected_parent_revision=1,
            text='Tibetan book.',
            alignment=head['alignment'],
        ),
    )
    committed = services.editor.commit(
        eid,
        1,
        DraftCommit(
            operation_id='system-commit',
            expected_parent_revision=1,
            expected_sequence=draft['sequence'],
            reason='Retained another rendering.',
        ),
    )['revision']
    note = services.annotations.save(
        project['project']['project_id'],
        'system-note',
        AnnotationSave(
            operation_id='note',
            expected_revision=0,
            annotation=AnnotationInput(type='editorial', body='Worker note.'),
        ),
    )
    repo = services.workspace.repo
    with repo.connection() as db:
        assert repo.document(db, draft['provenance_ref'])['actor'] == 'system'
        assert repo.document(db, committed['change_record_ref'])['actor'] == 'system'
    assert note['actor'] == note['last_actor'] == 'system'
    assert services.editor.history(eid, 1)[0]['by'] == 'system'
    latest = TranslationVersions(services).page(eid, 1)['items'][0]
    assert latest['author'] == latest['saved_by'] == 'unknown'
    with pytest.raises(KanavaError) as error:
        services.editor.ready(eid, 1, ReadyInput(revision=2, acknowledge_findings=True), 'system-ready')
    assert error.value.code == 'HUMAN_REVIEW_REQUIRED'
    assert not events(repo, eid, 'ready.changed')


def test_agent_and_gui_setup_events_keep_their_request_actors(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    repo = app.state.services.workspace.repo
    with TestClient(app, base_url="http://127.0.0.1:8743") as client:

        def create(client_id):
            response = client.post(
                "/api/projects",
                json={"text": "བོད་ ཡིག།", "auto_process": False},
                headers={"X-Kanava-Client": client_id, "X-Operation-Id": client_id},
            )
            assert response.status_code == 200, response.text
            result = response.json()
            response = client.put(
                f"/api/policies/{client_id}",
                json={
                    "name": "Guideline",
                    "scope": "project",
                    "scope_id": result["project"]["project_id"],
                    "guidelines": {"translation": "Preserve the supplied Tibetan."},
                },
                headers={"X-Kanava-Client": client_id, "X-Operation-Id": client_id + "-policy"},
            )
            assert response.status_code == 200, response.text
            response = client.post(
                f"/api/jobs/{result['job_id']}/control",
                json={"action": "resume"},
                headers={"X-Kanava-Client": client_id},
            )
            assert response.status_code == 200, response.text
            return result

        with ThreadPoolExecutor(max_workers=2) as pool:
            agent, human = list(pool.map(create, ["agent-cli", "browser-client"]))
    for result, client_id, actor in [(agent, "agent-cli", "agent"), (human, "browser-client", "local-user")]:
        project_id = result["project"]["project_id"]
        for entity, kind in [
            (project_id, "project.saved"),
            (project_id, "pipeline.paused"),
            (client_id, "policy.saved"),
            (result["job_id"], "pipeline.controlled"),
        ]:
            assert events(repo, entity, kind)[-1]["actor"] == actor
    with repo.transaction() as db:
        event_id = app.state.services.workspace.audit(db, "background", "worker.example", {})
        row = db.execute("SELECT artifact_ref FROM events WHERE event_id=?", (event_id,)).fetchone()
        assert repo.document(db, row[0])["actor"] == "system"


def test_background_ai_attribution_and_genuine_human_ready_are_preserved(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    services = app.state.services
    repo = services.workspace.repo
    with TestClient(app, base_url="http://127.0.0.1:8743") as client:
        response = client.post(
            "/api/projects",
            json={"text": "བོད་ ཡིག།"},
            headers={"X-Kanava-Client": "agent-cli", "X-Operation-Id": "agent-import"},
        )
        project = response.json()
        services.pipeline.cli = FixtureCli(services)
        assert services.pipeline.run_next()
        eid = project["editions"][0]["translation_edition_id"]
        with repo.connection() as db:
            head = services.workspace.head(db, eid, 1)
            assert head["origin"] == "ai"
            assert repo.document(db, head["change_record_ref"])["actor"] == "ai"
            reviews = services.editor._reviews(db, head["pair_revision_id"])
            assert reviews and all(
                review["reviewer_kind"] == "ai"
                and review["reviewer_id"] == "codex-cli"
                and review["execution_ref"]
                for review in reviews
            )
            assert db.execute("SELECT count(*) FROM ready").fetchone()[0] == 0
        assert events(repo, eid, "translation.accepted")[-1]["actor"] == "system"
        assert events(repo, head["pair_revision_id"], "review.created")[-1]["actor"] == "system"
        response = client.post(
            f"/api/editions/{eid}/segments/1/ready",
            json={"revision": 1, "ready": True, "acknowledge_findings": True},
            headers={"X-Kanava-Client": "agent-cli", "X-Operation-Id": "agent-ready"},
        )
        assert response.status_code == 403 and response.json()["code"] == "HUMAN_REVIEW_REQUIRED"
        assert events(repo, eid, "ready.changed") == []
        with repo.connection() as db:
            assert db.execute("SELECT count(*) FROM ready").fetchone()[0] == 0
            assert not any(
                review["reviewer_kind"] == "human"
                for review in services.editor._reviews(db, head["pair_revision_id"])
            )
            assert (
                db.execute("SELECT count(*) FROM operations WHERE idempotency_key='agent-ready'").fetchone()[
                    0
                ]
                == 0
            )
        response = client.post(
            f"/api/editions/{eid}/segments/1/ready",
            json={"revision": 1, "ready": True, "acknowledge_findings": True},
            headers={"X-Kanava-Client": "browser-client", "X-Operation-Id": "human-ready"},
        )
        assert response.status_code == 200, response.text
        approval = response.json()["event_id"]
        assert events(repo, eid, "ready.changed")[-1]["actor"] == "local-user"
        with repo.connection() as db:
            reviews = services.editor._reviews(db, head["pair_revision_id"])
            assert reviews[-1]["reviewer_kind"] == "human" and reviews[-1]["reviewer_id"] == "local-user"

        # The agent cannot bypass the human boundary by replaying a human's operation key.
        response = client.post(
            f"/api/editions/{eid}/segments/1/ready",
            json={"revision": 1, "ready": True, "acknowledge_findings": True},
            headers={"X-Kanava-Client": "agent-cli", "X-Operation-Id": "human-ready"},
        )
        assert response.status_code == 403 and response.json()["code"] == "HUMAN_REVIEW_REQUIRED"

        passage = f"/api/editions/{eid}/segments/1"
        request = {"revision": 1, "ready": False}
        headers = {"X-Kanava-Client": "agent-cli", "X-Operation-Id": "agent-reopen"}
        response = client.post(passage + "/ready", json=request, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["ready"] is False
        assert client.post(passage + "/ready", json=request, headers=headers).json() == response.json()
        assert client.get(passage).json()["ready"] is False
        assert [event["actor"] for event in events(repo, eid, "ready.changed")] == ["local-user", "agent"]

        expected = [(approval, True, "human"), (response.json()["event_id"], False, "agent")]
        history = client.get(passage + "/history").json()
        page = client.get(passage + "/history-page?limit=1").json()
        for revision in (history[0], page["items"][0]):
            assert [
                (event["event_id"], event["ready"], event["by"]) for event in revision["ready_events"]
            ] == expected


@pytest.mark.parametrize(
    'client_id,actor,origin',
    [('agent-cli', 'agent', 'accepted_suggestion'), ('browser-client', 'local-user', 'human')],
)
def test_proposal_alignment_commit_preserves_agent_lineage_and_human_behavior(
    tmp_path, client_id, actor, origin
):
    from test_realignment import MappingCli

    app = create_app(tmp_path, enable_workers=False)
    services, repo = app.state.services, app.state.services.workspace.repo
    with TestClient(app, base_url='http://127.0.0.1:8743', headers={'X-Kanava-Client': client_id}) as client:
        response = client.post(
            '/api/projects',
            json={'text': 'བོད་ ཡིག།', 'word_matching': True},
            headers={'X-Operation-Id': 'correction-import'},
        )
        assert response.status_code == 200, response.text
        project = response.json()
        services.pipeline.cli = FixtureCli(services)
        assert services.pipeline.run_next()
        eid = project['editions'][0]['translation_edition_id']
        before = client.get(f'/api/editions/{eid}/segments/1').json()
        proposal = next(item for item in before['proposals'] if item['state'] == 'pending')
        response = client.post(
            '/api/proposals/decide',
            json={
                'operation_id': 'accept-correction',
                'client_id': client_id,
                'proposal_ids': [proposal['proposal_id']],
                'decision': 'accept',
            },
        )
        assert response.status_code == 200, response.text
        corrected = response.json()['draft']
        assert corrected['origin'] == 'accepted_suggestion' and not corrected['alignment_valid']
        versions = client.get(f'/api/editions/{eid}/segments/1/versions').raise_for_status().json()['items']
        assert versions[0]['author'] == 'translator'
        assert versions[0]['saved_by'] == ('agent' if actor == 'agent' else 'reviewer')
        # The conversation names whoever took the suggestion (#328).
        taker = 'agent' if actor == 'agent' else 'human'
        taken = client.get(f'/api/editions/{eid}/segments/1').json()['proposals']
        assert next(p for p in taken if p['proposal_id'] == proposal['proposal_id'])['decided_by'] == taker
        with repo.connection() as db:
            provenance = repo.document(db, corrected['provenance_ref'])
            assert provenance['actor'] == actor and provenance['proposal_ids'] == [proposal['proposal_id']]
            assert repo.document(db, provenance['input_provenance_ref'])['actor'] == actor
        response = client.post(
            f'/api/editions/{eid}/segments/1/alignment-proposals',
            json={
                'operation_id': 'align-correction',
                'expected_sequence': corrected['sequence'],
                'expected_parent_revision': 1,
                'expected_source_snapshot_id': corrected['source_token_snapshot_id'],
            },
        )
        assert response.status_code == 200, response.text
        mapping = response.json()
        services.pipeline.cli = MappingCli(services)
        assert services.pipeline.run_next()
        response = client.post(
            f"/api/alignment-proposals/{mapping['request_id']}/decide",
            json={'operation_id': 'accept-mapping', 'client_id': client_id, 'decision': 'accept'},
        )
        assert response.status_code == 200, response.text
        mapped = response.json()['draft']
        assert (
            mapped['origin'] == origin and mapped['text'] == corrected['text'] and mapped['alignment_valid']
        )
        response = client.post(
            f'/api/editions/{eid}/segments/1/commit',
            json={
                'operation_id': 'commit-correction',
                'expected_sequence': mapped['sequence'],
                'expected_parent_revision': 1,
                'reason': 'Apply the reviewed correction with validated mapping.',
            },
        )
        assert response.status_code == 200, response.text
        committed = response.json()['revision']
        assert committed['revision'] == 2 and committed['origin'] == origin
        history = client.get(f'/api/editions/{eid}/segments/1/history').json()
        assert [(item['revision'], item['by']) for item in history] == [(2, taker), (1, 'ai')]
        if actor == 'agent':
            taken = client.get(f'/api/editions/{eid}/segments/1').json()['proposals']
            assert (
                next(p for p in taken if p['proposal_id'] == proposal['proposal_id'])['decided_by'] == 'agent'
            )
        with repo.connection() as db:
            change = repo.document(db, committed['change_record_ref'])
            lineage = repo.document(db, change['lineage_ref'])
            assert change['actor'] == actor and lineage['actor'] == actor
            if actor == 'agent':
                assert lineage['kind'] == 'suggestion_acceptance' and lineage['proposal_ids'] == [
                    proposal['proposal_id']
                ]
                assert (committed['request_id'], committed['attempt_id']) == (
                    proposal['request_id'],
                    proposal['attempt_id'],
                )
                acceptance = repo.document(db, lineage['alignment_acceptance_ref'])
            else:
                assert committed['request_id'] is None and committed['attempt_id'] is None
                acceptance = repo.document(db, lineage['input_provenance_ref'])
            assert acceptance['kind'] == 'alignment_acceptance' and acceptance['actor'] == actor
            assert acceptance['request_id'] == mapping['request_id']
            assert repo.document(db, acceptance['result_ref'])['execution_ref']
            assert db.execute('SELECT count(*) FROM ready WHERE ready=1').fetchone()[0] == 0
        for kind in ['draft.saved', 'proposal.accepted', 'alignment.accepted']:
            assert events(repo, eid, kind)[-1]['actor'] == actor
        # An agent's committed correction queues a fresh attributed AI review; a person's queues none until
        # they ask for it. Neither is ever human approval.
        fixture = FixtureCli(services)
        fixture.review_outcome = 'uncertain'
        services.pipeline.cli = fixture
        if actor == 'local-user':
            assert not services.pipeline.run_next()
            asked = client.post(
                f'/api/editions/{eid}/segments/1/review', headers={'X-Operation-Id': 'ask-for-review'}
            )
            assert asked.status_code == 200 and asked.json() == {'queued': True}, asked.text
        assert services.pipeline.run_next()
        final = client.get(f'/api/editions/{eid}/segments/1').json()
        assert final['head']['pair_revision_id'] == committed['pair_revision_id'] and not final['ready']
        assert final['reviews'] and all(item['reviewer_kind'] == 'ai' for item in final['reviews'])
        history = client.get(f'/api/editions/{eid}/segments/1/versions').json()['items']
        assert all(item['author'] == 'translator' for item in history)
        assert all(item['saved_by'] == ('agent' if actor == 'agent' else 'reviewer') for item in history[:-1])


@pytest.mark.parametrize(
    'client_id,actor,origin', [('agent-cli', 'agent', 'agent'), ('browser-client', 'local-user', 'human')]
)
def test_arbitrary_draft_alignment_commit_retains_origin_guards_marks_and_issues(
    tmp_path, client_id, actor, origin
):
    from test_realignment import MappingCli

    from kanava.contracts import TranslationIssue

    app = create_app(tmp_path, enable_workers=False)
    services, repo = app.state.services, app.state.services.workspace.repo
    fixture = FixtureCli(services)

    def retain_uncertainty(operation, value):
        if operation == 'translation':
            for output in value.outputs:
                output.translation_issues = [
                    TranslationIssue(
                        code='other_uncertainty', source_token_ids=[1], note='Retain this source uncertainty.'
                    )
                ]
        return value

    fixture.transform_result = retain_uncertainty
    services.pipeline.cli = fixture
    with TestClient(app, base_url='http://127.0.0.1:8743', headers={'X-Kanava-Client': client_id}) as client:
        response = client.post(
            '/api/projects',
            json={'text': 'བོད་ ཡིག།', 'word_matching': True},
            headers={'X-Operation-Id': 'draft-import'},
        )
        assert response.status_code == 200, response.text
        eid = response.json()['editions'][0]['translation_edition_id']
        assert services.pipeline.run_next()
        before = client.get(f'/api/editions/{eid}/segments/1').json()
        marks = [{'start': 0, 'end': 7, 'kind': 'italic', 'href': None}]
        body = {
            'operation_id': 'direct-edit',
            'client_id': client_id,
            'text': 'Written Tibetan text.',
            'expected_sequence': 0,
            'expected_parent_revision': 1,
            'source_token_snapshot_id': before['source_tokens']['token_snapshot_id'],
            'marks': marks,
            'origin': 'human',
        }
        response = client.put(f'/api/editions/{eid}/segments/1/draft', json=body)
        assert response.status_code == 200, response.text
        draft = response.json()
        assert draft['origin'] == origin and draft['marks'] == marks and not draft['alignment_valid']
        # The caller's unchanged human-default payload must replay after effective origin attribution.
        replay = client.put(f'/api/editions/{eid}/segments/1/draft', json=body)
        assert replay.status_code == 200 and replay.json() == draft
        stale = client.put(
            f'/api/editions/{eid}/segments/1/draft', json={**body, 'operation_id': 'stale-edit'}
        )
        assert stale.status_code == 409 and stale.json()['code'] == 'DRAFT_CONFLICT'
        with repo.connection() as db:
            provenance = repo.document(db, draft['provenance_ref'])
            assert provenance['actor'] == actor and provenance['kind'] == origin + '_draft_edit'
        response = client.post(
            f'/api/editions/{eid}/segments/1/alignment-proposals',
            json={
                'operation_id': 'direct-map',
                'expected_sequence': draft['sequence'],
                'expected_parent_revision': 1,
                'expected_source_snapshot_id': draft['source_token_snapshot_id'],
            },
        )
        assert response.status_code == 200, response.text
        request_id = response.json()['request_id']
        services.pipeline.cli = MappingCli(services)
        assert services.pipeline.run_next()
        response = client.post(
            f'/api/alignment-proposals/{request_id}/decide',
            json={'operation_id': 'direct-map-accept', 'client_id': client_id, 'decision': 'accept'},
        )
        assert response.status_code == 200, response.text
        mapped = response.json()['draft']
        assert mapped['origin'] == origin and mapped['text'] == draft['text'] and mapped['marks'] == marks
        commit_body = {
            'operation_id': 'direct-commit',
            'expected_sequence': mapped['sequence'],
            'expected_parent_revision': 1,
            'reason': 'Correct the exact wording.',
        }
        response = client.post(f'/api/editions/{eid}/segments/1/commit', json=commit_body)
        assert response.status_code == 200, response.text
        pair = response.json()['revision']
        assert pair['origin'] == origin and pair['translation_issues'] == before['head']['translation_issues']
        replay = client.post(f'/api/editions/{eid}/segments/1/commit', json=commit_body)
        assert replay.status_code == 200 and replay.json() == response.json()
        with repo.connection() as db:
            change = repo.document(db, pair['change_record_ref'])
            lineage = repo.document(db, change['lineage_ref'])
            assert change['actor'] == actor and lineage['actor'] == actor
            acceptance = repo.document(
                db,
                lineage['alignment_acceptance_ref'] if actor == 'agent' else lineage['input_provenance_ref'],
            )
            assert acceptance['kind'] == 'alignment_acceptance' and acceptance['actor'] == actor
            assert acceptance['request_id'] == request_id
            assert repo.document(db, acceptance['result_ref'])['execution_ref']
            assert services.editor.retained_marks(db, pair) == marks
            assert db.execute('SELECT count(*) FROM revisions WHERE edition_id=?', (eid,)).fetchone()[0] == 2
        final = client.get(f'/api/editions/{eid}/segments/1').json()
        assert not final['ready'] and final['draft']['origin'] == origin
        history = client.get(f'/api/editions/{eid}/segments/1/versions').json()['items']
        assert history[0]['activity'] == 'Accepted checkpoint'
        assert all(
            item['author'] == item['saved_by'] == ('agent' if actor == 'agent' else 'reviewer')
            for item in history[:-1]
        )
        assert history[-1]['author'] == history[-1]['saved_by'] == 'translator'
        if actor == 'agent':
            with repo.transaction() as db:
                db.execute("UPDATE memory_versions SET saved_by='reviewer' WHERE edition_id=?", (eid,))
            recovered = client.get(f'/api/editions/{eid}/segments/1/versions').json()['items']
            assert all(item['saved_by'] == 'agent' for item in recovered[:-1])


@pytest.mark.parametrize("client_id,actor", [("agent-cli", "agent"), ("browser-client", "local-user")])
def test_annotation_authorship_and_subsequent_editor_are_distinct(tmp_path, client_id, actor):
    app = create_app(tmp_path, enable_workers=False)
    with TestClient(app, base_url="http://127.0.0.1:8743") as client:
        response = client.post(
            "/api/projects",
            json={"text": "བོད་ ཡིག།", "auto_process": False},
            headers={"X-Kanava-Client": client_id, "X-Operation-Id": "annotation-import"},
        )
        assert response.status_code == 200, response.text
        project = response.json()
        pid = project["project"]["project_id"]
        path = f"/api/projects/{pid}/annotations/terminology-note"
        body = {
            "operation_id": "term-note",
            "expected_revision": 0,
            "annotation": {"type": "editorial", "body": "This compound needs a terminology decision."},
        }
        response = client.put(path, json=body, headers={"X-Kanava-Client": client_id})
        assert response.status_code == 200, response.text
        saved = response.json()
        assert saved["actor"] == saved["last_actor"] == actor
        assert client.put(path, json=body, headers={"X-Kanava-Client": client_id}).json() == saved
        changed = {
            **body,
            "operation_id": "human-note-edit",
            "expected_revision": 1,
            "annotation": {**body["annotation"], "body": "Reviewed the proposed terminology."},
        }
        response = client.put(path, json=changed, headers={"X-Kanava-Client": "browser-client"})
        assert response.status_code == 200, response.text
        assert response.json()["actor"] == actor and response.json()["last_actor"] == "local-user"
        assert response.json()["annotation_revision"] == 2
        stale = client.put(
            path,
            json={**body, "operation_id": "stale-agent-edit", "expected_revision": 1},
            headers={"X-Kanava-Client": "agent-cli"},
        )
        assert stale.status_code == 409
        listed = client.get(f"/api/projects/{pid}/annotations").json()
        assert len(listed) == 1 and listed[0]["actor"] == actor and listed[0]["last_actor"] == "local-user"


@pytest.mark.parametrize(
    'client_id,actor,provider', [('agent-cli', 'agent', 'agent'), ('browser-client', 'local-user', 'human')]
)
def test_source_tokens_adoption_and_history_restore_retain_request_actor(
    tmp_path, client_id, actor, provider
):
    app = create_app(tmp_path, enable_workers=False)
    services, repo = app.state.services, app.state.services.workspace.repo
    with TestClient(app, base_url='http://127.0.0.1:8743', headers={'X-Kanava-Client': client_id}) as client:
        with two_translations():
            created = client.post(
                '/api/projects',
                json={'text': 'བོད་ ཡིག།', 'word_matching': True},
                headers={'X-Operation-Id': 'source-actor-import'},
            ).json()
        services.pipeline.cli = FixtureCli(services)
        assert services.pipeline.run_next()
        eid, other = [item['translation_edition_id'] for item in created['editions']]
        path = f'/api/editions/{eid}/segments/1'
        before = client.get(path).json()
        restore_body = {
            'operation_id': 'actor-restore',
            'client_id': client_id,
            'expected_sequence': 0,
            'expected_parent_revision': 1,
            'text': '',
        }
        response = client.post(path + '/restore/1', json=restore_body)
        assert response.status_code == 200, response.text
        restored = response.json()
        assert restored['origin'] == provider
        with repo.connection() as db:
            lineage = repo.document(db, restored['provenance_ref'])
            assert lineage['actor'] == repo.document(db, lineage['input_provenance_ref'])['actor'] == actor
        assert client.post(path + '/restore/1', json=restore_body).json() == restored
        body = {
            'operation_id': 'actor-word-correction',
            'client_id': client_id,
            'expected_sequence': restored['sequence'],
            'expected_parent_revision': 1,
            'expected_source_snapshot_id': before['source_tokens']['token_snapshot_id'],
            'expected_preference_version': before['source_token_preference_version'],
            'boundaries': [2, 4, 5, 8],
            'reason': 'Correct word grouping',
        }
        response = client.post(path + '/source-tokens', json=body)
        assert response.status_code == 200, response.text
        corrected = response.json()
        snapshot = corrected['source_tokens']
        assert snapshot['provider'] == provider
        with repo.connection() as db:
            assert repo.document(db, snapshot['provenance_ref'])['actor'] == actor
            profile = repo.document(db, snapshot['profile_ref'])
            assert profile['actor'] == actor and profile['profile_id'] == provider + '-source-boundaries-1'
            assert repo.load(db, before['source_tokens']['token_snapshot_id']) == before['source_tokens']
        assert client.post(path + '/source-tokens', json=body).json() == corrected
        other_path = f'/api/editions/{other}/segments/1'
        state = client.get(other_path).json()
        response = client.post(
            other_path + '/source-tokens/adopt',
            json={
                'operation_id': 'actor-word-adoption',
                'client_id': client_id,
                'expected_sequence': 0,
                'expected_parent_revision': 1,
                'expected_source_snapshot_id': state['source_tokens']['token_snapshot_id'],
                'expected_preference_version': corrected['preference_version'],
                'preferred_snapshot_id': snapshot['token_snapshot_id'],
            },
        )
        assert response.status_code == 200, response.text
        with repo.connection() as db:
            lineage = repo.document(db, response.json()['draft']['provenance_ref'])
            assert lineage['actor'] == repo.document(db, lineage['input_provenance_ref'])['actor'] == actor
            assert db.execute('SELECT count(*) FROM ready WHERE ready=1').fetchone()[0] == 0
        assert client.get(path).json()['segment']['source_text'] == before['segment']['source_text']
    from kanava.backups import audit_database

    audit_database(repo.path)


@pytest.mark.parametrize('client_id,actor', [('agent-cli', 'agent'), ('browser-client', 'local-user')])
def test_source_derivation_and_checkpoint_provenance_follow_request_actor(tmp_path, client_id, actor):
    app = create_app(tmp_path, enable_workers=False)
    services, repo = app.state.services, app.state.services.workspace.repo
    with TestClient(app, base_url='http://127.0.0.1:8743', headers={'X-Kanava-Client': client_id}) as client:
        created = client.post(
            '/api/projects', json={'text': 'བོད་ ཡིག།'}, headers={'X-Operation-Id': 'derive-actor-import'}
        ).json()
        services.pipeline.cli = FixtureCli(services)
        assert services.pipeline.run_next()
        source = created['source_edition']
        response = client.post(
            f"/api/source-editions/{source['source_edition_id']}/derive",
            json={
                'operation_id': 'actor-derive',
                'expected_version': 1,
                'text': 'ཆོས།',
                'name': 'Corrected source',
                'reason': 'Correct transcription',
                'proposals': [
                    {
                        'text': 'ཆོས།',
                        'type': 'prose',
                        'formatting': 'body',
                        'list_item_id': None,
                        'boundary_uncertain': False,
                        'boundary_reason': None,
                    }
                ],
            },
        )
        assert response.status_code == 200, response.text
        derived = response.json()['source_edition']
        with repo.connection() as db:
            manifest, _ = services.workspace.manifest(db, derived['active_text_version_id'])
            assert repo.document(db, manifest.provenance_ref)['actor'] == actor
        draft = client.post(
            f"/api/source-editions/{derived['source_edition_id']}/drafts/open",
            json={
                'operation_id': 'actor-source-open',
                'base_text_version_id': derived['active_text_version_id'],
            },
        ).json()
        draft_path = f"/api/source-drafts/{draft['source_draft_id']}"
        response = client.put(
            draft_path,
            json={
                'operation_id': 'actor-source-save',
                'client_id': client_id,
                'expected_revision': draft['entity_version'],
                'reason': 'Correct transcription again',
                'passages': [{'segment_id': 1, 'text': 'ཆོས་གསར།'}],
            },
        )
        assert response.status_code == 200, response.text
        finish_body = {
            'operation_id': 'actor-source-finish',
            'expected_revision': response.json()['entity_version'],
        }
        response = client.post(draft_path + '/finish', json=finish_body)
        assert response.status_code == 200, response.text
        finished = response.json()
        with repo.connection() as db:
            version_id = finished['source_edition']['active_text_version_id']
            manifest, _ = services.workspace.manifest(db, version_id)
            assert repo.document(db, manifest.provenance_ref)['actor'] == actor
            setting, _ = repo.setting(db, version_id, 'source_lineage')
            assert repo.document(db, setting['lineage_ref'])['actor'] == actor
        assert client.post(draft_path + '/finish', json=finish_body).json() == finished


def test_a_later_review_supersedes_earlier_findings_and_ready_records_when_it_was_decided(tmp_path):
    from kanava.contracts import ReviewEvent, ReviewFinding
    from kanava.storage import now

    app = create_app(tmp_path, enable_workers=False)
    services, repo = app.state.services, app.state.services.workspace.repo
    with TestClient(
        app, base_url='http://127.0.0.1:8743', headers={'X-Kanava-Client': 'browser-client'}
    ) as client:
        project = client.post(
            '/api/projects',
            json={'text': 'བོད་ ཡིག།', 'word_matching': False},
            headers={'X-Operation-Id': 'supersede-import'},
        ).json()
        services.pipeline.cli = FixtureCli(services)
        assert services.pipeline.run_next()
        eid = project['editions'][0]['translation_edition_id']
        passage = f'/api/editions/{eid}/segments/1'
        state = client.get(passage).json()
        base = state['reviews'][-1]
        finding = ReviewFinding(
            code='word_choice',
            note='Check the wording.',
            source_token_ids=[],
            target_spans=[],
            suggestion=None,
        )
        # Two later AI reviews of the same revision: one asks for a change, the newest passes.
        with repo.transaction() as db:
            for n, (outcome, findings) in enumerate([('changes_requested', [finding]), ('pass', [])]):
                services.editor.record_review(
                    db,
                    ReviewEvent.model_validate(
                        {
                            **{k: base[k] for k in ReviewEvent.model_fields if k in base},
                            'review_event_id': f'review_later_{n}',
                            'outcome': outcome,
                            'findings': findings,
                            'created_at': now(),
                        }
                    ),
                )
        # #330: only the latest AI review is owed an answer; the earlier ones stay readable as history.
        reviews = client.get(passage).json()['reviews']
        assert [(r['outcome'], r['superseded']) for r in reviews][-2:] == [
            ('changes_requested', True),
            ('pass', False),
        ]
        assert all(r['superseded'] for r in reviews[:-1])
        assert [r['superseded'] for r in client.get(passage + '/history').json()[0]['reviews']] == [
            r['superseded'] for r in reviews
        ]
        # #332: the state says when Ready was decided, so later threads are not covered by it.
        assert client.get(passage).json()['ready_at'] is None
        response = client.post(
            passage + '/ready',
            json={'revision': 1, 'ready': True, 'acknowledge_findings': True},
            headers={'X-Operation-Id': 'supersede-ready'},
        )
        assert response.status_code == 200, response.text
        state = client.get(passage).json()
        with repo.connection() as db:
            (decided,) = [
                row[0]
                for row in db.execute(
                    "SELECT created_at FROM events WHERE entity_id=? AND kind='ready.changed'", (eid,)
                )
            ]
        assert state['ready'] and state['ready_at'] == decided
        # Ready's own human review replaces no AI review.
        assert [(r['reviewer_kind'], r['superseded']) for r in state['reviews']][-2:] == [
            ('ai', False),
            ('human', False),
        ]
