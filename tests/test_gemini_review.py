import asyncio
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
from kanava.batch_processing import BatchResponse, ReviewBatchResponse, ReviewItem
from kanava.completion_contracts import ProjectManage
from kanava.contracts import (
    GeminiReviewProfile,
    GlossaryEntry,
    Guidelines,
    PolicyInput,
    ProjectCreate,
    ReviewResponse,
    SegmentProposal,
)
from kanava.errors import KanavaError
from kanava.gemini_review import GeminiItem, GeminiReview, check_status, review_value, wire_prompt
from kanava.pipeline import JobCancellation
from kanava.review_prompt import _glossary, _surrounding
from kanava.storage import identity
from kanava.token_usage import ledger

MODEL = GeminiReviewProfile.model_fields["model"].default
KEY = "fixture-key-only-for-testing"


def test_key_can_be_replaced_without_returning_or_backing_it_up(tmp_path, monkeypatch):
    def verify(client, url, *, headers):
        assert url.endswith(f"/models/{MODEL}")
        key = headers["x-goog-api-key"]
        if key != KEY:
            return httpx.Response(401, json={"error": {"message": key}})
        return httpx.Response(200, json={"name": f"models/{MODEL}"})

    monkeypatch.setattr(httpx.Client, "get", verify)
    api = create_app(tmp_path, enable_workers=False)
    expected = {"model": MODEL, "configured": True}
    with TestClient(api, base_url="http://127.0.0.1", headers={"x-kanava-client": "test"}) as client:
        endpoint = "/api/settings/ai-review"
        assert client.request("GET", endpoint).json() == {**expected, "configured": False}
        assert client.put(endpoint, json={"api_key": KEY}).json() == expected
        rejected = client.put(endpoint, json={"api_key": KEY + "-replacement"})
        assert (rejected.status_code, rejected.json()["code"]) == (422, "AUTHENTICATION_REQUIRED")
        assert KEY not in rejected.text
        assert client.request("GET", endpoint).json() == expected
    workspace = api.state.services.workspace
    reviewer = GeminiReview(workspace)
    assert reviewer.key() == KEY
    assert stat.S_IMODE(reviewer.key_path.stat().st_mode) == 0o600
    with workspace.repo.connection() as db:
        assert not db.execute(
            "SELECT 1 FROM artifacts WHERE instr(content, ?) > 0", (KEY.encode(),)
        ).fetchone()


@pytest.mark.parametrize('language', ['en', 'fr'])
@pytest.mark.parametrize('complete_source', [True, False])
def test_native_review_executes_hydrogen_without_codex_preflight(
    library, monkeypatch, language, complete_source
):
    services, *_ = library
    paragraphs = ('བོད་ ཡིག།', 'ཆོས།', 'རིག་པ།', 'གནས།', 'རང་རིག།')
    text = '\n\n'.join(paragraphs)
    # Exercise the exact UTF-8 boundary and a referent beyond the immediate neighbor.
    monkeypatch.setattr(
        'kanava.review_prompt.WHOLE_SOURCE_MAX_BYTES', len(text.encode('utf-8')) - (not complete_source)
    )
    project = services.projects.create(
        ProjectCreate(title='Review context', text=text, target_language=language, auto_process=False),
        identity(),
    )
    edition = project['editions'][0]['translation_edition_id']
    version = project['source_edition']['active_text_version_id']
    with services.workspace.repo.transaction() as db:
        provenance = services.workspace.repo.artifact(db, {'actor': 'test fixture'})
    services.projects.segment(
        version,
        [
            SegmentProposal(
                text=part,
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
            for part in paragraphs
        ],
        provenance,
    )
    services.projects.tokenize(version, 1, ['བོད་', 'ཡིག', '།'], provenance)
    request = services.translations.prepare([edition], 1, identity())
    response = response_for(request)
    services.translations.commit(
        request.request_id, retain_execution(services.workspace, request, response), response
    )
    accepted = checkpoint(services, edition, "Tibetan text.")
    worker = services.pipeline
    monkeypatch.setattr(GeminiReview, "key", lambda self: KEY)

    def unexpected_preflight(*_):
        raise AssertionError("Hydrogen should not use Codex authentication")

    monkeypatch.setattr(worker.cli, "preflight", unexpected_preflight)

    async def review(key, prompt, schema, profile, evidence):
        assert key == KEY
        assert profile.model == MODEL and profile.reasoning == "xhigh"
        context = json.loads(prompt)["context"]
        assert context["item"]["source"] == "བོད་ ཡིག།"
        assert context["item"]["target"] == "Tibetan text."
        assert context["item"]["target_language"] == language
        assert context["item"]["target_tokens"] == [[1, 0, 7], [3, 8, 12], [4, 12, 13]]
        assert context["surrounding_tibetan"] == [[2, "ཆོས།"]]
        assert context['source_context'] == {
            'scope': 'complete' if complete_source else 'nearby',
            'passage_count': 5,
        }
        if complete_source:
            assert context['whole_source']['source_text'] == text
            assert context['whole_source']['text_version_id'] == version
            assert paragraphs[-1] in context['whole_source']['source_text']
        else:
            assert 'whole_source' not in context
        assert schema["required"] == ["outcome"]
        evidence.update(
            {
                "model": MODEL,
                "status": "completed",
                "usage": {
                    "total_input_tokens": 170,
                    "total_output_tokens": 24,
                    "total_thought_tokens": 52,
                    "total_cached_tokens": 58,
                },
            }
        )
        return '{"outcome":"pass"}'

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
        assert original["whole_source"]["source_text"] == text
        assert repo.document(db, record["prompt_ref"])["context"]["item"]["passage"] == 1
    assert record["transport"] == "gemini" and record["context_verified"]
    receipt = ledger(services.workspace.repo, None, 0, 10)["items"][0]
    assert receipt["transport"] == "gemini" and receipt["usage_status"] == "reported"
    assert receipt["tokens"]["output_tokens"] == 76
    assert receipt["tokens"]["cached_input_tokens"] == 58


def test_native_review_projects_batch_with_exact_bindings_and_custom_policy(library, monkeypatch):
    services, project, edition, _ = library
    project_id = project['project']['project_id']
    services.management.update_project(
        project_id,
        ProjectManage(
            operation_id=identity(),
            expected_version=1,
            title='Batch review',
            processing={'mode': 'batch', 'batch_size': 2},
        ),
    )
    guidance = '## Independent QC\nApply this instruction and its project-specific exception.'
    services.policies.save(
        'review-guidance',
        PolicyInput(
            name='Guidance',
            scope='project',
            scope_id=project_id,
            guidelines=Guidelines(context=guidance),
            entries=[GlossaryEntry(entry_id='dharma', headword='ཆོས་', preferred='Dharma')],
        ),
        identity(),
    )
    services.projects.ensure_words(project['source_edition']['active_text_version_id'], 2)
    request = services.translations.prepare([edition], 2, identity())
    response = response_for(request)
    response.outputs[0].alignment[0].source_token_ids = [1]
    response.outputs[0].alignment[1].source_token_ids = [2]
    services.translations.commit(
        request.request_id, retain_execution(services.workspace, request, response), response
    )
    first = checkpoint(services, edition, 'Tibetan text.')
    second = checkpoint(services, edition, 'The Dharma.', segment_id=2)
    monkeypatch.setattr(GeminiReview, 'key', lambda self: KEY)
    calls = []

    async def review(_key, prompt, schema, _profile, evidence):
        prompt = json.loads(prompt)
        context = prompt['context']
        calls.append(context)
        from kanava.dictionary_access import NO_DICTIONARIES

        assert context['reference_dictionary_access']['instructions'] == NO_DICTIONARIES
        assert context['surrounding_tibetan'] == []
        assert [(i['passage'], i['source'], i['target']) for i in context['items']] == [
            (1, 'བོད་ ཡིག།', 'Tibetan text.'),
            (2, 'ཆོས།', 'The Dharma.'),
        ]
        assert all(item['target_language'] == 'en' for item in context['items'])
        assert prompt['shared']['policies']['1']['guidelines'] == [
            {'precedence': 1, 'sections': {'context': guidance}}
        ]
        assert context['glossary_details']['1'][0]['headword'] == 'ཆོས་'
        assert schema['$defs']['GeminiItem']['required'] == ['outcome', 'item_id']
        assert [item['item_id'] for item in context['items']] == [1, 2]
        assert all('request_id' not in item for item in context['items'])
        evidence.update(model=MODEL, status='completed')
        return json.dumps(
            {'items': [{'item_id': i['item_id'], 'outcome': 'pass'} for i in reversed(context['items'])]}
        )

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
    glossary, candidates = _glossary(
        entries,
        ['སོར་གཞག།ཡེ་ ཤེས།'],
        [(1, 'Leaving natural settling as it is.'), (2, 'The primordial'), (3, 'knowing')],
    )
    assert [entry['headword'] for entry in glossary['details']] == ['ཅོག་གཞག་', 'རང་སར་གྲོལ་', 'ཡེ་ཤེས་', 'ཤེས་']
    assert glossary['index'][3][:3] == ['རྒྱུད་', 'Continuum', glossary['statuses'].index('Proposed')]
    assert candidates == {1: [['leaving natural settling as it is', 'ཅོག་གཞག་', 'Leaving as it is']]}
    glossary, candidates = _glossary(entries[:1], [], [(1, 'Leaving natural'), (2, 'settling as it is')])
    assert not glossary['details'] and not candidates


def test_review_padding_clips_to_edition_and_omits_distant_gaps():
    segments = [SimpleNamespace(segment_id=i, source_text=str(i)) for i in range(1, 26)]
    assert [i for i, _ in _surrounding(segments, {1, 2, 24})] == [3, 4, 5, 21, 22, 23, 25]


@pytest.mark.parametrize(
    "retry_after",
    [
        "3",
        format_datetime(datetime.fromtimestamp(103, UTC), usegmt=True),
    ],
)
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

    async def review(_key, _prompt, _schema, _profile, evidence):
        attempts.append(clock[0])
        if len(attempts) == 1:
            check_status(httpx.Response(503, headers={"Retry-After": retry_after}))
        evidence.update(model=MODEL, status="completed")
        return '{"outcome":"pass"}'

    monkeypatch.setattr(GeminiReview, "_stream", staticmethod(review))
    assert services.pipeline.run_next()
    assert review_jobs(services)[0]["state"] == "completed"
    assert attempts == [100, 103]


def test_review_wire_prefix_excludes_passage_data_and_selected_terms():
    def render(request_id, term):
        return wire_prompt(
            {
                "instructions": "Review the selected passages.",
                "context": {
                    "formats": {},
                    "policies": {1: {"glossary": {"index": ["ཆོས་"], "details": [term]}}},
                    "items": [{"request_id": request_id, "source": term}],
                },
            }
        )

    first, first_ids = render("first", "ཆོས་")
    second, second_ids = render("second", "བོད་")
    assert first.split(b',"context":', 1)[0] == second.split(b',"context":', 1)[0]
    assert json.loads(second)["context"]["glossary_details"] == {"1": ["བོད་"]}
    assert first_ids == {1: "first"} and second_ids == {1: "second"}


def test_review_wire_restores_compact_fields_and_rejects_wrong_coverage():
    wire_model, output_model = BatchResponse[GeminiItem], BatchResponse[ReviewItem]
    request_ids = {1: "first", 2: "second"}
    finding = {
        "code": "meaning",
        "note": "The adjective is absent.",
        "source_token_ids": [2],
        "target_spans": [{"start": 4, "end": 6}],
    }
    items = [{"item_id": 2, "outcome": "uncertain", "findings": [finding]}, {"item_id": 1, "outcome": "pass"}]
    assert review_value(json.dumps({"items": items}), wire_model, output_model, request_ids).model_dump() == {
        "items": [
            {"request_id": "second", "outcome": "uncertain", "findings": [{**finding, "suggestion": None}]},
            {"request_id": "first", "outcome": "pass", "findings": []},
        ],
    }
    for bad in ([items[0]], [items[0], items[0]], [items[0], {**items[1], "item_id": 3}]):
        with pytest.raises(KanavaError, match="each requested batch item exactly once"):
            review_value(json.dumps({"items": bad}), wire_model, output_model, request_ids)


@pytest.mark.parametrize(
    'bad',
    [
        None,
        {'item_id': 2, 'outcome': None, 'findings': None},
        {'item_id': ['unbound'], 'outcome': 'pass'},
        {'item_id': 4, 'outcome': 'pass'},
    ],
)
def test_review_wire_preserves_valid_sibling_and_invalid_member_for_native_recovery(bad):
    raw = {'items': [{'item_id': 1, 'outcome': 'pass'}, bad]}
    value = review_value(
        json.dumps(raw), BatchResponse[GeminiItem], ReviewBatchResponse, {1: 'first', 2: 'second'}
    )
    assert value.items[0] == {'request_id': 'first', 'outcome': 'pass', 'findings': []}
    assert len(value.items) == 2
    if isinstance(bad, dict) and bad['item_id'] == 2:
        assert value.items[1] == {'request_id': 'second', 'outcome': None, 'findings': None}


def test_gemini_continues_stateless_stream_and_counts_each_hop_once(monkeypatch, library):
    requests = []

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        first = len(requests) == 1
        interaction = {"model": MODEL, "id": str(len(requests)), "status": "in_progress"}
        usage = {
            "total_input_tokens": 5000,
            "initial_input_tokens": 5000,
            "total_cached_tokens": 4096,
            "total_thought_tokens": 65536 if first else 7200,
            "total_output_tokens": 0 if first else 7,
        }
        events = [
            {"event_type": "interaction.created", "interaction": interaction},
            {"event_type": "interaction.status_update", "usage": usage},
        ]
        completion = {"event_type": "interaction.completed", "interaction": {"usage": usage}}
        if first:
            completion["interaction"].update(status="requires_continuation", continuation_token="checkpoint")
        else:
            events.extend(
                [
                    {"event_type": "step.start", "index": 0, "step": {"type": "model_output", "content": []}},
                    {
                        "event_type": "step.delta",
                        "index": 0,
                        "delta": {"type": "text", "text": '{"outcome":"pass"}'},
                    },
                ]
            )
            completion["interaction"]["status"] = "completed"
        events.append(completion)
        return httpx.Response(200, text="".join(f"data: {json.dumps(event)}\n\n" for event in events))

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_: client)
    profile = GeminiReviewProfile(timeout_seconds=30, retry_limit=0, enabled=True)
    workspace = library[0].workspace
    reviewer = GeminiReview(workspace)
    monkeypatch.setattr(reviewer, "key", lambda: KEY)
    prompt = {"instructions": "Review this wording.", "context": {"formats": {}, "policies": {}}}
    result = reviewer.execute("gemini-continuation", prompt, ReviewResponse, profile)
    assert result.error is None and result.value.outcome == "pass"
    record = result.execution
    assert record.context_verified and record.effective_model == MODEL and record.transport == "gemini"
    assert (
        record.token_usage.input_tokens,
        record.token_usage.cached_input_tokens,
        record.token_usage.output_tokens,
        record.token_usage.reasoning_output_tokens,
    ) == (10000, 8192, 72743, 72736)
    with workspace.repo.connection() as db:
        assert workspace.repo.load(db, record.attempt_id, kind="execution") == record.model_dump()
        evidence = workspace.repo.document(db, record.stdout_ref)
    assert requests[0]["generation_config"] == {"thinking_level": "xhigh", "max_output_tokens": 131072}
    assert requests[0]["stream"] and not requests[0]["store"]
    assert requests[1] == {**requests[0], "continuation_token": "checkpoint"}
    assert evidence["usage"] == {
        "total_input_tokens": 10000,
        "total_cached_tokens": 8192,
        "total_thought_tokens": 72736,
        "total_output_tokens": 7,
    }


def test_batch_setup_survives_a_new_reviewer_and_only_reuses_unchanged_policy(library):
    workspace = library[0].workspace
    requests, evidence = [], [{}, {}, {}]
    steps = [
        {"type": "thought", "signature": "example-signature"},
        {"type": "model_output", "content": [{"type": "text", "text": '{"items":[]}'}]},
    ]

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        assert not body['stream'] and not body['store']
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "model": MODEL,
                "steps": steps,
                "usage": {"total_input_tokens": 4300, "total_cached_tokens": 0},
            },
        )

    async def review_inputs():
        payload = {
            "model": MODEL,
            "stream": True,
            "store": False,
            "generation_config": {"thinking_level": "xhigh", "max_output_tokens": 131072},
            "response_format": {"schema": BatchResponse[GeminiItem].model_json_schema()},
        }
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            inputs = []
            for index, policy in enumerate(("same", "same", "changed")):
                body = {
                    **payload,
                    "input": json.dumps({"shared": {"policy": policy}, "context": {"passage": index}}),
                }
                inputs.append(
                    await GeminiReview(workspace)._batch_input(
                        client, body, {"x-goog-api-key": KEY}, evidence[index]
                    )
                )
            return inputs

    first, second, changed = asyncio.run(review_inputs())
    assert len(requests) == 2
    assert first[:-1] == second[:-1] == [*requests[0]["input"], *steps]
    assert first[-1] != second[-1]
    assert changed[0] != first[0]
    assert first[-1]["content"][0]["text"] == '{"context":{"passage":0}}'
    assert evidence[0]['setup_usage']['total_input_tokens'] == 4300
    assert evidence[0]['setup_ref'] == evidence[1]['setup_ref'] != evidence[2]['setup_ref']
    assert 'setup_usage' not in evidence[1]
