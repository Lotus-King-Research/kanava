import json
import stat
from datetime import UTC, datetime
from email.utils import format_datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from test_manual_review import checkpoint, review_jobs
from test_research_memory import library as library

from kanava.api import create_app
from kanava.gemini_review import MODEL, GeminiReview, check_status
from kanava.pipeline import JobCancellation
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


def test_native_review_executes_hydrogen_without_codex_preflight(library, monkeypatch):
    services, _, edition, _ = library
    checkpoint(services, edition, "Tibetan text.")
    worker = services.pipeline
    monkeypatch.setattr(GeminiReview, "key", lambda self: KEY)

    def unexpected_preflight(*_):
        raise AssertionError("Hydrogen should not use Codex authentication")

    monkeypatch.setattr(worker.cli, "preflight", unexpected_preflight)

    async def review(key, prompt, schema, profile):
        assert key == KEY
        assert profile.model == MODEL and profile.reasoning == "xhigh"
        assert prompt["context"]["pair"]["target_text"] == "Tibetan text."
        assert "whole_source" in prompt["context"]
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
        record = services.workspace.repo.document(db, state["reviews"][-1]["execution_ref"])
    assert record["transport"] == "gemini" and record["context_verified"]
    receipt = ledger(services.workspace.repo, None, 0, 10)["items"][0]
    assert receipt["transport"] == "gemini" and receipt["usage_status"] == "reported"
    assert receipt["tokens"]["output_tokens"] == 76
    assert receipt["tokens"]["cached_input_tokens"] == 58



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
