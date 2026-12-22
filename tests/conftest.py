import os
from pathlib import Path

import pytest

from kanava import storage
from kanava.contracts import ExecutionRecord, ProjectCreate, SegmentProposal, TranslationResponse
from kanava.domain import Workspace
from kanava.policies import Policies
from kanava.projects import Projects
from kanava.storage import Repository, identity, now
from kanava.translation import Translations
from scripts.fixture_editions import two_translations as two_translations

# KANAVA_TEST_SCHEMA=2 creates every new test library at schema 2, so shared artifacts are
# exercised by the whole suite. Libraries created by subprocesses keep the default.
if os.environ.get("KANAVA_TEST_SCHEMA"):
    storage.SCHEMA_VERSION = int(os.environ["KANAVA_TEST_SCHEMA"])


def pytest_addoption(parser):
    parser.addoption("--ci-shard", metavar="INDEX/TOTAL", help="Run one file-based test shard.")


def pytest_collection_modifyitems(config, items):
    shard = config.getoption("--ci-shard")
    if shard is None:
        return
    message = "--ci-shard requires INDEX/TOTAL with 1 <= INDEX <= TOTAL"
    try:
        index, total = map(int, shard.split("/"))
    except ValueError:
        raise pytest.UsageError(message) from None
    if not 1 <= index <= total:
        raise pytest.UsageError(message)

    files = sorted({item.path for item in items})
    selected = set(files[index - 1 :: total])
    config.hook.pytest_deselected(items=[item for item in items if item.path not in selected])
    items[:] = [item for item in items if item.path in selected]


@pytest.fixture(autouse=True)
def isolated_agent_connections(tmp_path, monkeypatch):
    """No test may discover a real user's hosted profile or ambient credential."""
    monkeypatch.setenv("KANAVA_CONFIG_DIR", str(tmp_path / "agent-config"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    for name in ("KANAVA_TOKEN", "KANAVA_TOKEN_FILE", "KANAVA_BASE_URL", "KANAVA_PROFILE"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def person_actor():
    """Direct service calls that stand in for an editor's authenticated request."""
    token = storage.AUDIT_ACTOR.set('local-user')
    try:
        yield
    finally:
        storage.AUDIT_ACTOR.reset(token)


@pytest.fixture
def failed_attempt_cleanup(monkeypatch):
    def fail_for(repo):
        removed = []
        rmdir = os.rmdir

        def fail_rmdir(path, *args, **kwargs):
            folder = Path(path)
            if folder.parent == repo.directory / "runtime":
                with repo.connection() as db:
                    repo.load(db, folder.name, kind="execution")
                removed.append(folder.name)
                raise PermissionError("test attempt directory could not be removed")
            return rmdir(path, *args, **kwargs)

        monkeypatch.setattr(os, "rmdir", fail_rmdir)
        return removed

    return fail_for


@pytest.fixture
def work(tmp_path):
    w = Workspace(Repository(tmp_path))
    p = Projects(w)
    policies = Policies(w)
    t = Translations(w, policies)
    return w, p, policies, t


@pytest.fixture
def segmented(work):
    w, projects, policies, translations = work
    with two_translations():
        result = projects.create(
            ProjectCreate(title="Example", text="བོད་ ཡིག།\n\nཆོས།", word_matching=True), "import1"
        )
    version = result["source_edition"]["active_text_version_id"]
    with w.repo.transaction() as db:
        provenance = w.repo.artifact(db, {"schema_version": 1, "actor": "test fixture"})
    proposals = [
        SegmentProposal(
            text=text,
            type="prose",
            formatting="body",
            list_item_id=None,
            boundary_uncertain=False,
            boundary_reason=None,
        )
        for text in ["བོད་ ཡིག།", "ཆོས།"]
    ]
    projects.segment(version, proposals, provenance)
    projects.tokenize(version, 1, ["བོད་", "ཡིག", "།"], provenance)
    projects.tokenize(version, 2, ["ཆོས", "།"], provenance)
    return result


def response_for(request, text="Tibetan text."):
    return TranslationResponse.model_validate(
        {
            "request_id": request.request_id,
            "text_version_id": request.text_version_id,
            "target_segment_id": request.target_segment_id,
            "source_token_snapshot_id": request.source_token_snapshot_id,
            "outputs": [
                {
                    "translation_edition_id": t.translation_edition_id,
                    "target_language": t.target_language,
                    "target_text": text,
                    "alignment": [
                        {
                            "source_token_ids": [1, 3],
                            "target_spans": [{"start": 0, "end": len(text)}],
                            "kind": "lexical",
                            "reason": None,
                            "transliteration_tag": None,
                            "transliteration_profile_ref": None,
                        },
                        {
                            "source_token_ids": [4],
                            "target_spans": [],
                            "kind": "punctuation",
                            "reason": (
                                "Tibetan terminal shad represented by target punctuation attached to the "
                                "lexical group."
                            ),
                            "transliteration_tag": None,
                            "transliteration_profile_ref": None,
                        },
                    ],
                    "translation_issues": [],
                }
                for t in request.edition_targets
            ],
        }
    )


def retain_execution(w, request, response):
    with w.repo.transaction() as db:
        ref = w.repo.artifact(db, response)
        empty = w.repo.artifact(db, b"")
        attempt = ExecutionRecord(
            attempt_id=identity("attempt_"),
            request_id=request.request_id,
            operation="translation",
            transport="fixture",
            execution_profile_ref=request.execution_profile_ref,
            prompt_ref=request.prompt_snapshot_ref,
            response_schema_ref=w.repo.artifact(db, TranslationResponse.model_json_schema()),
            stdout_ref=ref,
            stderr_ref=empty,
            response_ref=ref,
            command=[],
            requested_model="fixture",
            requested_reasoning="fixture",
            effective_model=None,
            effective_reasoning=None,
            context_verified=True,
            context_evidence="Deterministic test fixture; does not claim live model integration.",
            exit_code=0,
            status="completed",
            started_at=now(),
            completed_at=now(),
        )
        w.repo.record(db, attempt.attempt_id, "execution", attempt)
        return attempt.attempt_id
