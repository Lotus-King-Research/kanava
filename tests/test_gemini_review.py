import json
import stat
from datetime import UTC, datetime
from email.utils import format_datetime
from types import SimpleNamespace

import httpx
import pytest
from conftest import response_for, retain_execution
from fastapi.testclient import TestClient
from test_manual_review import checkpoint, review_jobs
from test_research_memory import library as library

from kanava.api import create_app
from kanava.completion_contracts import ProjectManage
from kanava.contracts import GlossaryEntry, Guidelines, PolicyInput, ProjectCreate, SegmentProposal
from kanava.gemini_review import MODEL, GeminiReview, check_status
from kanava.pipeline import JobCancellation
from kanava.review_prompt import _glossary, _surrounding
from kanava.storage import identity
from kanava.token_usage import ledger

KEY = "fixture-key-only-for-testing"


def test_key_can_be_replaced_without_returning_or_backing_it_up(tmp_path, monkeypatch):
    def verify(client, url, *, headers):
        assert url.endswith(f"/models/{MODEL}")
        key = headers["x-goog-api-key"]
        if key != KEY:
            return httpx.Response(403, json={"error": {"message": key}})
        return httpx.Response(200, json={"name": f"models/{MODEL}"})

    monkeypatch.setattr(httpx.Client, "get", verify)
    api = create_app(tmp_path, enable_workers=False)
    expected = {"model": MODEL, "configured": True}
    with TestClient(api, base_url="http://127.0.0.1", headers={"x-kanava-client": "test"}) as client:
        endpoint = "/api/settings/ai-review"
        assert client.request("GET", endpoint).json() == {**expected, "configured": False}
        assert client.put(endpoint, json={"api_key": KEY}).json() == expected
        rejected = client.put(endpoint, json={"api_key": KEY + "-replacement"})
        assert not rejected.is_success and KEY not in rejected.text
        assert client.request("GET", endpoint).json() == expected
    workspace = api.state.services.workspace
    reviewer = GeminiReview(workspace)
    assert reviewer.key() == KEY
    assert stat.S_IMODE(reviewer.key_path.stat().st_mode) == 0o600
    with workspace.repo.connection() as db:
        assert not db.execute("SELECT 1 FROM artifacts WHERE instr(content, ?) > 0", (KEY.encode(),)).fetchone()


@pytest.mark.parametrize('language', ['en', 'fr'])
def test_native_review_executes_hydrogen_without_codex_preflight(library, monkeypatch, language):
    services, _, edition, _ = library
    if language != 'en':
        project = services.projects.create(ProjectCreate(title='French edition', text='བོད་ ཡིག།\n\nཆོས།',
            target_language=language, auto_process=False), identity())
        edition = project['editions'][0]['translation_edition_id']
        version = project['source_edition']['active_text_version_id']
        with services.workspace.repo.transaction() as db:
            provenance = services.workspace.repo.artifact(db, {'actor': 'test fixture'})
        services.projects.segment(version, [SegmentProposal(text=text, type='prose', formatting='body',
            list_item_id=None, boundary_uncertain=False, boundary_reason=None) for text in ('བོད་ ཡིག།', 'ཆོས།')], provenance)
        services.projects.tokenize(version, 1, ['བོད་', 'ཡིག', '།'], provenance)
        request = services.translations.prepare([edition], 1, identity())
        response = response_for(request)
        services.translations.commit(request.request_id, retain_execution(services.workspace, request, response), response)
    accepted = checkpoint(services, edition, "Tibetan text.")
    worker = services.pipeline
    monkeypatch.setattr(GeminiReview, "key", lambda self: KEY)

    def unexpected_preflight(*_):
        raise AssertionError("Hydrogen should not use Codex authentication")

    monkeypatch.setattr(worker.cli, "preflight", unexpected_preflight)

    async def review(key, prompt, schema, profile):
        assert key == KEY
        assert profile.model == MODEL and profile.reasoning == "xhigh"
        context = prompt["context"]
        assert context["item"]["source"] == "བོད་ ཡིག།"
        assert context["item"]["target"] == "Tibetan text."
        assert context["item"]["target_language"] == language
        assert context["item"]["target_tokens"] == [[1, 0, 7], [3, 8, 12], [4, 12, 13]]
        assert context["surrounding_tibetan"] == [[2, "ཆོས།"]]
        assert "whole_source" not in context
        assert schema["title"] == "ReviewResponse"
        return json.dumps({"outcome": "pass", "findings": []}), {
            "model": MODEL, "status": "completed", "usage": {
                "total_input_tokens": 170, "total_output_tokens": 24, "total_thought_tokens": 52,
                "total_cached_tokens": 58,
            },
        }

    monkeypatch.setattr(GeminiReview, "_stream", staticmethod(review))
    assert worker.run_next()
    assert review_jobs(services)[0]["state"] == "completed"
    state = services.editor.state(edition, 1)
    assert not state["ready"]
    assert state["reviews"][-1]["reviewer_id"] == MODEL
    with services.workspace.repo.connection() as db:
        repo = services.workspace.repo
        record = repo.document(db, state["reviews"][-1]["execution_ref"])
        request = repo.load(db, record["request_id"])
        original = repo.document(db, request["context_ref"])
        assert original["pair"] == accepted["revision"]
        assert original["whole_source"]["source_text"] == "བོད་ ཡིག།\n\nཆོས།"
        assert repo.document(db, record["prompt_ref"])["context"]["item"]["passage"] == 1
    assert record["transport"] == "gemini" and record["context_verified"]
    receipt = ledger(services.workspace.repo, None, 0, 10)["items"][0]
    assert receipt["transport"] == "gemini" and receipt["usage_status"] == "reported"
    assert receipt["tokens"]["output_tokens"] == 76
    assert receipt["tokens"]["cached_input_tokens"] == 58


def test_native_review_projects_batch_with_exact_bindings_and_custom_policy(library, monkeypatch):
    services, project, edition, _ = library
    project_id = project['project']['project_id']
    services.management.update_project(project_id, ProjectManage(operation_id=identity(), expected_version=1,
        title='Batch review', processing={'mode': 'batch', 'batch_size': 2}))
    guidance = '## Independent QC\nApply this instruction and its project-specific exception.'
    services.policies.save('review-guidance', PolicyInput(name='Guidance', scope='project', scope_id=project_id,
        guidelines=Guidelines(context=guidance), entries=[GlossaryEntry(entry_id='dharma', headword='ཆོས་', preferred='Dharma')]),
        identity())
    services.projects.ensure_words(project['source_edition']['active_text_version_id'], 2)
    request = services.translations.prepare([edition], 2, identity())
    response = response_for(request)
    response.outputs[0].alignment[0].source_token_ids = [1]
    response.outputs[0].alignment[1].source_token_ids = [2]
    services.translations.commit(request.request_id, retain_execution(services.workspace, request, response), response)
    first = checkpoint(services, edition, 'Tibetan text.')
    second = checkpoint(services, edition, 'The Dharma.', segment_id=2)
    monkeypatch.setattr(GeminiReview, 'key', lambda self: KEY)
    calls = []

    async def review(_key, prompt, schema, _profile):
        context = prompt['context']
        calls.append(context)
        assert context['surrounding_tibetan'] == []
        assert [(i['passage'], i['source'], i['target']) for i in context['items']] == [
            (1, 'བོད་ ཡིག།', 'Tibetan text.'), (2, 'ཆོས།', 'The Dharma.')]
        assert all(item['target_language'] == 'en' for item in context['items'])
        assert context['policies'][1]['guidelines'] == [{'precedence': 1, 'sections': {'context': guidance}}]
        assert context['policies'][1]['glossary']['details'][0]['headword'] == 'ཆོས་'
        assert schema['title'] == 'BatchResponse[ReviewItem]'
        return json.dumps({'items': [{'request_id': i['request_id'], 'outcome': 'pass', 'findings': []}
                                     for i in reversed(context['items'])]}), {'model': MODEL, 'status': 'completed'}

    monkeypatch.setattr(GeminiReview, '_stream', staticmethod(review))
    while services.pipeline.run_next():
        pass
    assert len(calls) == 1
    assert all(job['state'] == 'completed' for job in review_jobs(services))
    for segment_id, accepted in enumerate((first, second), 1):
        state = services.editor.state(edition, segment_id)
        review = state['reviews'][-1]
        assert review['pair_revision_id'] == accepted['revision']['pair_revision_id']
        assert review['reviewer_id'] == MODEL and not state['ready']


def test_review_glossary_keeps_gap_matches_and_explicitly_related_terms():
    entries = [
        {'headword': 'ཅོག་གཞག་', 'preferred': 'Leaving as it is', 'related_entries': 'རང་སར་གྲོལ་'},
        {'headword': 'རང་སར་གྲོལ་', 'preferred': 'Liberated in its own place'},
        {'headword': 'ཡེ་ཤེས་', 'preferred': 'Primordial knowing'},
        {'headword': 'རྒྱུད་', 'preferred': 'Continuum', 'status': 'Proposed'},
        {'headword': 'ཤེས་', 'preferred': 'Know'},
    ]
    glossary, candidates = _glossary(entries, ['སོར་གཞག།ཡེ་ ཤེས།'],
                                    [(1, 'Leaving natural settling as it is.'), (2, 'The primordial'), (3, 'knowing')])
    assert [entry['headword'] for entry in glossary['details']] == ['ཅོག་གཞག་', 'རང་སར་གྲོལ་', 'ཡེ་ཤེས་', 'ཤེས་']
    assert glossary['index'][3][:3] == ['རྒྱུད་', 'Continuum', glossary['statuses'].index('Proposed')]
    assert candidates == {1: [['leaving natural settling as it is', 'ཅོག་གཞག་', 'Leaving as it is']]}
    glossary, candidates = _glossary(entries[:1], [], [(1, 'Leaving natural'), (2, 'settling as it is')])
    assert not glossary['details'] and not candidates


def test_review_padding_clips_to_edition_and_omits_distant_gaps():
    segments = [SimpleNamespace(segment_id=i, source_text=str(i)) for i in range(1, 26)]
    assert [i for i, _ in _surrounding(segments, {1, 2, 24})] == [3, 4, 5, 21, 22, 23, 25]


@pytest.mark.parametrize("retry_after", [
    "3",
    format_datetime(datetime.fromtimestamp(103, UTC), usegmt=True),
])
def test_gemini_retry_after_delays_native_review(library, monkeypatch, retry_after):
    services, _, edition, _ = library
    checkpoint(services, edition, "Tibetan text.")
    monkeypatch.setattr(GeminiReview, "key", lambda self: KEY)
    clock = [100.0]
    attempts = []
    monkeypatch.setattr("kanava.gemini_review.time.time", lambda: clock[0])

    def wait(cancel, seconds):
        clock[0] += seconds
        return cancel.is_set()

    monkeypatch.setattr(JobCancellation, "wait", wait)

    async def review(*_):
        attempts.append(clock[0])
        if len(attempts) == 1:
            check_status(httpx.Response(503, headers={"Retry-After": retry_after}))
        return json.dumps({"outcome": "pass", "findings": []}), {"model": MODEL, "status": "completed"}

    monkeypatch.setattr(GeminiReview, "_stream", staticmethod(review))
    assert services.pipeline.run_next()
    assert review_jobs(services)[0]["state"] == "completed"
    assert attempts == [100, 103]
