"""Concordance transport, exact source references and retention."""

import json
from pathlib import Path

import pytest
import test_external_reviews as protocol
from fastapi.testclient import TestClient

from kanava import agent_cli, concordance
from kanava.api import create_app
from kanava.backups import audit_database
from kanava.concordance_index import INDEX_NAME, PAGE_MARK, build_index
from kanava.contracts import ProjectCreate
from kanava.errors import KanavaError
from kanava.integrity import digest
from kanava.review_contracts import ReviewContextOpen, ReviewInitialReading, SegmentReviewSubmit

review_work = protocol.review_work

QUERY = "ཞེས་བཀྲ་ཤིས་མཛེས་ལྡན་དཔལ་ནམ་མཁའ་མེད་པའི་རྒྱུད་ཆེན་པོ་ལས\nདབང་པོ་ཀུན་སྣང་གི་འཁྲུལ་གཞི་བསྟན་པའི་ལེའུ་སྟེ་ལྔ་པའོ"
CARRIER = QUERY.splitlines()[-1].replace("སྣང", "སང")
GRAMMAR = "དེ་བཞིན་གནས་པ་གང་གིས་ལགས\nའདི་ལ་མཐུན་དཔེ་གང་གིས་མཛད\nསྒོ་ནི་འཆར་བྱེད་གང་ལ་སྣང\nགང། ལ་སྣང"
COMMIT = "a" * 40


def markdown(path, body, source_id="record"):
    path.write_text(
        f"""---
schema_version: 1
id: "{source_id}"
language: bo
title_bo: "བོད་ཡིག"
collection: "test"
source:
  edition: "Print witness"
  locator: "catalogue"
  license: "CC-BY-3.0"
body_sha256: "{digest(body)}"
---

{body}""",
        encoding="utf-8",
    )


def test_github_sync_rejects_ignored_markdown_before_rebuilding(tmp_path, monkeypatch):
    import subprocess

    from kanava import concordance_repository

    origin = tmp_path / "corpus"
    origin.mkdir()
    subprocess.run(["git", "-C", str(origin), "init", "-q"], check=True)
    (origin / ".gitignore").write_text("ignored.md\n")
    markdown(origin / "source.md", GRAMMAR)
    subprocess.run(["git", "-C", str(origin), "add", "--all"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(origin),
            "-c",
            "user.name=Corpus test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "Corpus revision",
        ],
        check=True,
    )
    revision = subprocess.check_output(["git", "-C", str(origin), "rev-parse", "HEAD"], text=True).strip()
    monkeypatch.setattr(
        concordance_repository, "_connection", lambda *_: (origin.as_uri(), {"GIT_ALLOW_PROTOCOL": "file"})
    )
    library = tmp_path / "library"
    installed = concordance_repository.sync_index(library, "example/corpus", ref=revision)
    retained = Path(installed["source_directory"])
    markdown(retained / "ignored.md", "བཀྲ་ཤིས།", "ignored")
    index = library / INDEX_NAME
    index.write_bytes(b"invalid existing index")
    with pytest.raises(KanavaError) as error:
        concordance_repository.sync_index(library, "example/corpus", ref=revision)
    assert (error.value.code, error.value.status) == ("INTEGRITY_CHECK_FAILED", 500)
    assert index.read_bytes() == b"invalid existing index"


def test_empty_github_source_is_a_structured_input_error(tmp_path, monkeypatch, capsys):
    from kanava import __main__ as cli

    monkeypatch.setattr(
        "sys.argv", ["kanava", "concordance-index", "--github", "", "--library", str(tmp_path)]
    )
    assert cli.main() == 1
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "CONCORDANCE_INPUT"


@pytest.mark.parametrize(("first_break", "second_break"), [("\n", "\n"), ("\r\n", "\r\n"), ("\n", "\r\n")])
def test_page_locators_keep_lf_crlf_and_mixed_endings(tmp_path, first_break, second_break):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    body = (
        f"<!-- source-page: 3b -->{first_break}བོད།{first_break}<!-- source-page: 4a --> \t{second_break}ཆོས།"
    )
    markdown(corpus / "record.md", body)
    library = tmp_path / "library"
    build_index(corpus, library, repository="example/corpus", source_revision=COMMIT)
    client = TestClient(
        create_app(library, enable_workers=False),
        base_url="http://127.0.0.1",
        headers={"X-Kanava-Client": "agent-cli"},
    )
    query = {"text": "ཆོས།", "tests": [{"id": "wording", "kind": "witness"}]}
    full = client.post("/api/concordance/query", json=query).raise_for_status().json()["tests"][0]["hits"][0]
    compact = (
        client.post("/api/concordance/query?format=compact", json=query)
        .raise_for_status()
        .json()["tests"][0]["hits"][0]
    )
    assert full["locator"]["first_source_page"] == full["locator"]["last_source_page"] == "4a"
    assert compact["pages"] == ["4a", "4a"]
    start, end = full["match_span"]
    assert body[start:end] == "ཆོས།"
    assert PAGE_MARK.findall("<!-- source-page: eof --> \t") == ["eof"]


def test_concordance_cli_finds_both_kinds_and_retains_exact_provenance(tmp_path, monkeypatch, capsys):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    body = "<!-- source-page: 3b -->\n" + CARRIER + "\n" + GRAMMAR
    markdown(corpus / "record.md", body)
    directory = tmp_path / "library"
    app = create_app(directory, enable_workers=False)
    client = TestClient(app, base_url="http://127.0.0.1")
    assert client.get("/api/concordance").json() == {"available": False}
    manifest = build_index(corpus, directory, repository="example/corpus", source_revision=COMMIT)
    monkeypatch.setattr(
        agent_cli.httpx,
        "Client",
        lambda **kwargs: TestClient(app, base_url=kwargs["base_url"], headers=kwargs["headers"]),
    )
    payload = tmp_path / "query.json"
    payload.write_text(
        json.dumps(
            {
                "text": QUERY,
                "focus": "ཀུན་སྣང",
                "scope": {"source_id": "record"},
                "tests": [
                    {"id": "wording", "kind": "witness"},
                    {
                        "id": "instrumental",
                        "kind": "construction",
                        "sequence": [{"form": "གང"}, {"lemma": "གིས"}, {"form": "མཛད"}],
                    },
                    {
                        "id": "locative",
                        "kind": "construction",
                        "sequence": [{"form": "གང"}, {"gap": 2}, {"particle": "ལ"}, {"form": "སྣང"}],
                    },
                    {"id": "absent", "kind": "construction", "sequence": [{"form": "མཚོ་སྔོན"}]},
                ],
            },
            ensure_ascii=False,
        )
    )
    assert agent_cli.main(["--no-profile", "concordance", "--input", str(payload)]) == 0
    response = json.loads(capsys.readouterr().out)
    wording, instrumental, locative, absent = response["tests"]
    assert response["corpus_revision"] == manifest["corpus_revision"]
    hit = wording["hits"][0]
    assert hit["locator"]["first_source_page"] == "3b"
    assert f"/blob/{COMMIT}/record.md#L" in hit["locator"]["file_url"]
    assert hit["locator"]["metadata"]["source"]["license"] == "CC-BY-3.0"
    start, end = hit["match_span"]
    assert body[start:end] == CARRIER
    assert [(c["source_text"], c["corpus_text"]) for c in hit["changes"] if c["touches_focus"]] == [
        ("སྣང", "སང")
    ]
    assert instrumental["hits"][0]["cues"][1]["text"] == "གིས་"
    assert len(locative["hits"]) == 1 and locative["hits"][0]["cues"][1]["text"] == "ལ་"
    assert absent["hits"] == [] and absent["match_found"] is False
    assert client.get("/api/schemas/ConcordanceQuery").status_code == 200

    assert agent_cli.main(["--no-profile", "concordance", "--input", str(payload), "--compact"]) == 0
    compact = json.loads(capsys.readouterr().out)
    assert compact["corpus_revision"] == response["corpus_revision"]
    assert compact["scope"] == response["scope"]
    (document,) = compact["documents"]
    assert document["title_bo"] == "བོད་ཡིག"
    assert compact["repository_url"] == "https://github.com/example/corpus"
    assert compact["tests_without_displayed_hits"] == {"no_match": ["absent"]}
    for full_test, compact_test in zip((wording, instrumental, locative), compact["tests"], strict=True):
        assert all(compact_test[field] == full_test[field] for field in ("id", "kind", "truncated"))
        for original, excerpt in zip(full_test["hits"], compact_test["hits"], strict=True):
            assert (
                excerpt["tibetan"] == original["tibetan"]
                and excerpt["context_start"] == original["context_start"]
            )
            assert excerpt["document"] == 0
            left, right = excerpt["match_span"]
            assert original["pin"] == {
                "corpus_revision": compact["corpus_revision"],
                "path": document["path"],
                "document_sha256": document["sha256"],
                "start": left,
                "end": right,
            }
    assert compact["tests"][0]["hits"][0]["pages"][0] == "3b"
    assert compact["tests"][0]["hits"][0]["focal_changes"] == [{"target": "སྣང", "witness": "སང"}]
    assert compact["tests"][1]["hits"][0]["matched_cues"][1] == "གིས་"

    request = json.loads(payload.read_text(encoding="utf-8"))
    payload.write_text(json.dumps(request | {"limit": 1}, ensure_ascii=False), encoding="utf-8")
    assert agent_cli.main(["--no-profile", "concordance", "--input", str(payload), "--compact"]) == 0
    limited = json.loads(capsys.readouterr().out)
    assert limited["tests_without_displayed_hits"] == {
        "match_found": ["instrumental", "locative"],
        "no_match": ["absent"],
    }


def test_bad_corpus_body_hash_preserves_installed_index(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    path = corpus / "record.md"
    markdown(path, GRAMMAR)
    library = tmp_path / "library"
    before = build_index(corpus, library)
    path.write_text(path.read_text() + "ཆོས།")
    with pytest.raises(KanavaError, match="body hash mismatch"):
        build_index(corpus, library)
    client = TestClient(create_app(library, enable_workers=False), base_url="http://127.0.0.1")
    assert client.get("/api/concordance").json() == {"available": True, **before}


def test_complementary_search_reserves_two_slots_for_distinct_excerpts(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    target = "སྐྱེ་བ་མེད་པའི་དགོངས་པ།"
    for index, word in enumerate(("སྔོན", "དཀར", "དམར", "སེར", "ལྗང")):
        markdown(corpus / f"primary-{index}.md", f"གཞི་དབྱིངས་{word}།", f"primary-{index}")
    markdown(corpus / "repeat.md", target, "repeat")
    markdown(corpus / "supplement-a.md", "གང་ལ་སྣང་བ་དེ་ཉིད།", "extra-a")
    markdown(corpus / "supplement-b.md", "དག་པའི་ཞིང་ཁམས།", "extra-b")
    library = tmp_path / "library"
    build_index(corpus, library)
    app = create_app(library, enable_workers=False)
    client = TestClient(app, base_url="http://127.0.0.1", headers={"X-Kanava-Client": "agent-cli"})

    def test(ident, form):
        return {"id": ident, "kind": "construction", "sequence": [{"form": form}]}

    request = {"text": target, "tests": [test("primary", "གཞི་དབྱིངས")]}
    baseline = client.post("/api/concordance/query", json=request).raise_for_status().json()
    request["complementary_tests"] = [
        test("repeats-target", target[:-1]),
        test("alternative-a", "གང་ལ་སྣང་བ"),
        test("alternative-b", "ཞིང་ཁམས"),
    ]
    expanded = client.post("/api/concordance/query", json=request).raise_for_status().json()
    assert expanded["tests"][0]["hits"] == baseline["tests"][0]["hits"][:3]
    assert [(test["id"], len(test["hits"])) for test in expanded["tests"][1:]] == [
        ("repeats-target", 0),
        ("alternative-a", 1),
        ("alternative-b", 1),
    ]
    assert all(test["complementary"] for test in expanded["tests"][1:])
    assert (
        client.post("/api/concordance/query", json=request | {"limit": 1})
        .raise_for_status()
        .json()["tests"][0]["hits"]
        == baseline["tests"][0]["hits"][:1]
    )


def test_concordance_history_retains_the_exact_compact_response_and_actor(review_work, tmp_path):
    services, project, *_ = review_work
    library = services.workspace.repo.directory
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    markdown(corpus / "record.md", GRAMMAR)
    build_index(corpus, library)
    client = TestClient(
        create_app(library, enable_workers=False),
        base_url="http://127.0.0.1",
        headers={"X-Kanava-Client": "agent-cli"},
    )
    version = project["source_edition"]["active_text_version_id"]
    pid = project["project"]["project_id"]
    query = {
        "segment": {"text_version_id": version, "segment_id": 1},
        "agent_role": "editor",
        "tests": [{"id": "alternate", "kind": "construction", "sequence": [{"form": "གང་ལ་སྣང"}]}],
    }
    response = client.post("/api/concordance/query?format=compact", json=query).raise_for_status().json()
    failure = client.post("/api/concordance/query", json=query | {"focus": "མཚོ་སྔོན"})
    assert failure.status_code >= 400
    newest = (
        client.get("/api/concordance/history", params={"project_id": pid, "limit": 1})
        .raise_for_status()
        .json()
    )
    (bad,) = newest["items"]
    assert bad["response"] == failure.json() and bad["status"] == failure.status_code
    earlier = client.get(
        "/api/concordance/history", params={"project_id": pid, "before": newest["next_before"]}
    ).json()
    (good,) = earlier["items"]
    assert (good["actor"], good["project_id"], good["format"], good["request"], good["response"]) == (
        "agent",
        pid,
        "compact",
        query,
        response,
    )
    assert earlier["next_before"] is None
    invalid = query | {"project_id": pid, "limit": 6}
    rejected = client.post("/api/concordance/query", json=invalid)
    assert rejected.status_code == 422
    (entry,) = client.get("/api/concordance/history", params={"project_id": pid, "limit": 1}).json()["items"]
    assert entry["request"] == invalid and entry["response"] == rejected.json()


def test_concordance_source_records_bind_to_the_exact_project_segment(review_work, tmp_path):
    services, project, eid, *_ = review_work
    library = services.workspace.repo.directory
    corpus = tmp_path / "source-record-corpus"
    corpus.mkdir()
    markdown(corpus / "record.md", GRAMMAR)
    build_index(corpus, library)
    other = services.projects.create(
        ProjectCreate(title="Other project", text="བོད་ ཡིག།", auto_process=False), protocol.key()
    )
    other_id = other["project"]["project_id"]
    client = TestClient(
        create_app(library, enable_workers=False),
        base_url="http://127.0.0.1",
        headers={"X-Kanava-Client": "agent-cli"},
    )
    pid = project["project"]["project_id"]
    path = f"/api/projects/{pid}/concordance/records"
    fixed = client.get(f"/api/editions/{eid}/segments/1").raise_for_status().json()["segment"]
    binding = {key: fixed[key] for key in ("text_version_id", "segment_id")}
    record = {
        "id": "fixture-annotation",
        "kind": "print_annotation",
        "url": "https://iiif.bdrc.io/folio",
        "sha256": "a" * 64,
        "quotes": {"carrier": "བོད་", "annotation": "ཡིག"},
        "source_scope": "Smaller note at the fixture locus",
        "source_locator": "p. 1, row 2",
    }
    entry = {"segment": binding, "source_sha256": fixed["source_sha256"], "records": [record]}
    body = {"segments": [entry]}
    assert client.post(f"/api/projects/{other_id}/concordance/records", json=body).status_code == 422
    assert client.post(path, json={"segments": [entry | {"source_sha256": "0" * 64}]}).status_code == 409
    assert client.post(path, json=body).raise_for_status().json() == {
        "project_id": pid,
        "segments": 1,
        "records": 1,
        "updated_segments": 1,
    }
    assert client.post(path, json=body).raise_for_status().json()["updated_segments"] == 0
    for role in ("translator", "reviewer", "editor"):
        query = {"segment": binding, "agent_role": role}
        full = client.post("/api/concordance/query", json=query).raise_for_status().json()
        compact = client.post("/api/concordance/query?format=compact", json=query).raise_for_status().json()
        (selected,) = full["source_records"]
        assert compact["source_records"] == [selected]
        assert {k: v for k, v in selected.items() if k != "record_ref"} == record
        assert client.get(f"/api/artifacts/{selected['record_ref']}").raise_for_status().json() == record
        (event,) = client.get("/api/concordance/history", params={"project_id": pid, "limit": 1}).json()[
            "items"
        ]
        assert event["request"] == query and event["response"] == compact
    unbound = client.post("/api/concordance/query", json={"text": fixed["source_text"], "project_id": pid})
    assert "source_records" not in unbound.raise_for_status().json()
    different_segment = client.post("/api/concordance/query", json={"segment": binding | {"segment_id": 2}})
    assert "source_records" not in different_segment.raise_for_status().json()


def test_multiple_corpora_preserve_competing_tests_under_the_global_limit():
    def hit(corpus, reading, index):
        return {"pin": {"document_sha256": f"{corpus}-{reading}-{index}"}, "match_span": [0, 1]}

    def response(corpus):
        return {
            "indexed_documents": 5,
            "botok_word_only_lines": 0,
            "botok_surface_only_lines": 0,
            "tests": [
                {
                    "id": reading,
                    "windows_examined": 5,
                    "truncated": False,
                    "match_found": True,
                    "hits": [hit(corpus, reading, index) for index in range(count)],
                }
                for reading, count in (("a", 3), ("b", 2))
            ],
        }

    manifests = [
        {"repository": corpus, "source_revision": corpus, "corpus_revision": corpus, "documents": 5}
        for corpus in ("first", "second")
    ]
    combined = concordance.Concordance._combine_corpora([response("first"), response("second")], manifests, 5)
    hits = {test["id"]: test["hits"] for test in combined["tests"]}
    assert len(hits["a"]) + len(hits["b"]) == 5
    assert hits["a"] and hits["b"]
    assert {hit["pin"]["document_sha256"].split("-")[0] for group in hits.values() for hit in group} == {
        "first",
        "second",
    }


def test_multiple_corpora_return_competing_readings_through_api(review_work, tmp_path, monkeypatch):
    services, *_ = review_work
    library = services.workspace.repo.directory

    def corpus(name):
        directory = tmp_path / name
        directory.mkdir()
        for index, word in enumerate(("དཀར", "དཀར", "དཀར", "དམར", "དམར")):
            markdown(directory / f"{index}.md", f"གང་ལ་སྣང་བ་{word}། {name} {index}", f"{name}-{index}")
        return directory

    build_index(corpus("first"), library, repository="example/first", source_revision=COMMIT)
    second = corpus("second")
    monkeypatch.setattr(
        "kanava.concordance_sources.sync_index",
        lambda directory, repository, **kwargs: (
            build_index(second, directory, repository=repository, source_revision="b" * 40)
            | {"update_mode": "full", "documents_indexed": 5, "index_seconds": 0}
        ),
    )
    app = create_app(library, enable_workers=False)
    client = TestClient(app, base_url="http://127.0.0.1", headers={"X-Kanava-Client": "agent-cli"})
    client.post(
        "/api/concordance/sources", json={"url": "https://github.com/example/second"}
    ).raise_for_status()
    assert app.state.services.concordance.sources.run_next()
    query = {
        "text": "སྣང་བ་གསལ།",
        "limit": 5,
        "tests": [
            {"id": reading, "kind": "construction", "sequence": [{"form": word}]}
            for reading, word in (("a", "དཀར"), ("b", "དམར"))
        ],
    }
    for suffix in ("", "?format=compact"):
        result = client.post(f"/api/concordance/query{suffix}", json=query).raise_for_status().json()
        assert sum(len(test["hits"]) for test in result["tests"]) == 5
        assert all(test["hits"] for test in result["tests"])


def test_connected_github_corpora_search_by_project_and_retain_source_pins(
    review_work, tmp_path, monkeypatch
):
    services, project, *_ = review_work
    library = services.workspace.repo.directory
    pid = project["project"]["project_id"]
    shared = tmp_path / "shared"
    shared.mkdir()
    markdown(shared / "same.md", "གང་ལ་སྣང་བ་དཀར།")
    build_index(shared, library, repository="example/shared", source_revision=COMMIT)

    calls = []

    def sync_index(directory, repository, **kwargs):
        calls.append((directory, repository))
        corpus = tmp_path / repository.rsplit("/", 1)[-1]
        corpus.mkdir(exist_ok=True)
        word = {"example/one": "དམར", "example/two": "སེར"}[repository]
        markdown(corpus / "same.md", f"གང་ལ་སྣང་བ་{word}།")
        manifest = build_index(corpus, directory, repository=repository, source_revision="b" * 40)
        return manifest | {"update_mode": "full", "documents_indexed": 1, "index_seconds": 0}

    monkeypatch.setattr("kanava.concordance_sources.sync_index", sync_index)
    app = create_app(library, enable_workers=False)
    client = TestClient(app, base_url="http://127.0.0.1", headers={"X-Kanava-Client": "agent-cli"})
    path = "/api/concordance/sources"
    assert client.post(path, json={"url": "https://github.com.example/Example/One"}).status_code == 422
    first = (
        client.post(path, json={"url": "https://github.com/Example/One.git", "project_id": pid})
        .raise_for_status()
        .json()
    )
    assert first["state"] == "queued" and not calls
    duplicate = (
        client.post(path, json={"url": "git@github.com:example/one.git", "project_id": pid})
        .raise_for_status()
        .json()
    )
    assert duplicate["source_id"] == first["source_id"]
    client.post(path, json={"url": "https://github.com/example/two"}).raise_for_status()
    sources = app.state.services.concordance.sources
    assert sources.run_next() and sources.run_next() and not sources.run_next()
    assert {name for _, name in calls} == {"example/one", "example/two"}
    assert all(
        item["state"] == "ready" for item in client.get(path, params={"project_id": pid}).json()["sources"]
    )

    query = {
        "text": "སྣང་བ་གསལ།",
        "tests": [{"id": "context", "kind": "construction", "sequence": [{"form": "གང་ལ་སྣང"}]}],
    }
    for role in ("translator", "reviewer", "editor"):
        response = (
            client.post("/api/concordance/query", json=query | {"project_id": pid, "agent_role": role})
            .raise_for_status()
            .json()
        )
        assert {item["repository"] for item in response["corpora"]} == {
            "example/shared",
            "example/one",
            "example/two",
        }
        assert len(response["tests"][0]["hits"]) == 3
    unscoped = client.post("/api/concordance/query", json=query).raise_for_status().json()
    assert {item["repository"] for item in unscoped["corpora"]} == {"example/shared", "example/two"}
    compact = (
        client.post("/api/concordance/query?format=compact", json=query | {"project_id": pid})
        .raise_for_status()
        .json()
    )
    pins = []
    for hit in compact["tests"][0]["hits"]:
        document = compact["documents"][hit["document"]]
        corpus = compact["corpora"][document["corpus"]]
        start, end = hit["match_span"]
        pins.append(
            concordance.ConcordanceEvidencePin(
                corpus_revision=corpus["corpus_revision"],
                path=document["path"],
                document_sha256=document["sha256"],
                start=start,
                end=end,
            )
        )
    extracts = app.state.services.concordance.retain(pins, project_id=pid)
    assert [hit["tibetan"] for hit in extracts] == [hit["tibetan"] for hit in compact["tests"][0]["hits"]]
    with pytest.raises(KanavaError) as error:
        app.state.services.concordance.retain(pins)
    assert error.value.code == "CONCORDANCE_STALE"
    directory, _ = next(item for item in calls if item[1] == "example/one")
    (directory / INDEX_NAME).unlink()
    restored = create_app(library, enable_workers=False).state.services.concordance.sources
    assert restored.run_next() and not restored.run_next()
    assert [name for _, name in calls].count("example/one") == 2


def test_concordance_pin_survives_index_rebuild_and_can_be_cited(review_work, tmp_path):
    services, project, _, run, sessions = review_work
    repository = services.workspace.repo
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    markdown(corpus / "record.md", "བོད་ཡིག།\n" + GRAMMAR)
    build_index(corpus, repository.directory)
    client = TestClient(create_app(repository.directory, enable_workers=False), base_url="http://127.0.0.1")
    version = project["source_edition"]["active_text_version_id"]
    response = client.post(
        "/api/concordance/query",
        headers={"X-Kanava-Client": "test"},
        json={
            "segment": {"text_version_id": version, "segment_id": 1},
            "tests": [{"id": "marker", "kind": "construction", "sequence": [{"form": "གང་ལ་སྣང"}]}],
        },
    ).json()
    hit = response["tests"][0]["hits"][0]
    request = ReviewContextOpen(
        operation_id=protocol.key(),
        session_id=sessions["lead"],
        expected_binding=protocol.scope(review_work)["current_binding"],
        concordance_pins=[hit["pin"]],
    )
    opened = services.external_reviews.open_context(run, 1, request)

    markdown(corpus / "record.md", "བཀྲ་ཤིས།")
    build_index(corpus, repository.directory)
    assert services.external_reviews.open_context(run, 1, request) == opened
    with pytest.raises(KanavaError) as error:
        services.external_reviews.open_context(
            run, 1, request.model_copy(update={"operation_id": protocol.key()})
        )
    assert error.value.code == "CONCORDANCE_STALE"
    stored = next(
        item for item in protocol.pages(review_work, opened, "source") if item["kind"] == "concordance"
    )
    assert stored["content"]["pin"] == hit["pin"] and stored["content"]["tibetan"] == hit["tibetan"]
    services.external_reviews.initial_reading(
        opened["context_id"],
        ReviewInitialReading(
            operation_id=protocol.key(),
            initial_analysis="Exact Tibetan evidence supplied.",
            prior_exposure="none_declared",
        ),
    )
    protocol.pages(review_work, opened, "reveal")
    services.external_reviews.submit(
        run,
        1,
        SegmentReviewSubmit(
            operation_id=protocol.key(),
            context_id=opened["context_id"],
            expected_version=0,
            outcome="keep",
            severity="none",
            confidence=0.9,
            cited_reference_ids=[stored["reference_id"]],
            **protocol.prose(1),
        ),
    )
    (repository.directory / INDEX_NAME).unlink()
    audit_database(repository.path)


def test_adjacent_atoms_shortlist_observed_sequences_before_candidate_cap(tmp_path, monkeypatch):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    markdown(corpus / "a.md", "བསོད་ནམས་ཡོད་པ། དང་གཞན་ལས་གཟུགས།", "a")
    markdown(corpus / "b.md", "བསོད་ནམས་དང་ལས་ཀྱི་སྟོབས།", "b")
    library = tmp_path / "library"
    build_index(corpus, library)
    monkeypatch.setattr("kanava.concordance.CANDIDATE_LIMIT", 1)
    client = TestClient(create_app(library, enable_workers=False), base_url="http://127.0.0.1")
    result = client.post(
        "/api/concordance/query",
        headers={"X-Kanava-Client": "test"},
        json={
            "text": "བསོད་ནམས་ལས",
            "tests": [
                {
                    "id": "joined",
                    "kind": "construction",
                    "sequence": [{"form": "བསོད་ནམས"}, {"form": "དང"}, {"form": "ལས"}],
                }
            ],
        },
    ).json()["tests"][0]
    assert result["windows_examined"] == 1 and not result["truncated"]
    assert result["hits"][0]["locator"]["path"] == "b.md"


def test_hosted_github_sync_initializes_the_selected_library_and_recovers(tmp_path, monkeypatch, capsys):
    import sqlite3
    import subprocess

    from kanava import concordance_index, concordance_repository, server_cli
    from kanava.accounts import Accounts

    origin = tmp_path / 'tracked-corpus'
    origin.mkdir()

    def git(*args):
        return subprocess.check_output(['git', '-C', str(origin), *args], text=True).strip()

    def commit():
        git('add', '--all')
        git(
            '-c',
            'user.name=Corpus test',
            '-c',
            'user.email=corpus@example.test',
            'commit',
            '-qm',
            'Corpus revision',
        )
        return git('rev-parse', 'HEAD')

    git('init', '-q')
    markdown(origin / 'source.md', GRAMMAR)
    markdown(origin / 'unchanged.md', GRAMMAR, 'unchanged')
    markdown(origin / 'removed.md', GRAMMAR, 'removed')
    first = commit()
    repository = 'example/corpus'
    assert (
        concordance_repository._connection(repository, None, None)[0]
        == 'https://github.com/example/corpus.git'
    )
    monkeypatch.setattr(
        concordance_repository, '_connection', lambda *_: (origin.as_uri(), {'GIT_ALLOW_PROTOCOL': 'file'})
    )
    root = tmp_path / 'server'
    owner = Accounts(root).create('translator', 'test-only-long-password')
    directory = root / 'accounts' / owner / 'library'
    app = create_app(directory, enable_workers=False)
    client = TestClient(app, base_url='http://127.0.0.1')
    args = [
        '--root',
        str(root),
        'concordance-sync',
        'translator',
        '--library',
        'library',
        '--github',
        repository,
    ]
    assert server_cli.main([*args[:-3], 'another-library', '--github', repository]) == 1
    assert json.loads(capsys.readouterr().out)['code'] == 'LIBRARY_MISSING'

    assert server_cli.main(args) == 0
    manifest = json.loads(capsys.readouterr().out)
    assert manifest['source_revision'] == first and manifest['rebuilt'] and manifest['index_seconds'] > 0
    assert (manifest['update_mode'], manifest['documents_indexed'], manifest['documents_reused']) == (
        'full',
        3,
        0,
    )
    assert (directory / 'concordance-sources' / repository / first / 'source.md').read_bytes() == (
        origin / 'source.md'
    ).read_bytes()
    assert client.get('/api/concordance').json()['source_revision'] == first

    assert server_cli.main(args) == 0
    status = json.loads(capsys.readouterr().out)
    assert not status['rebuilt'] and status['documents_indexed'] == 0
    with sqlite3.connect(directory / INDEX_NAME) as db:
        db.execute('DROP INDEX windows_by_document')  # Previously published version 2 index.
    (origin / 'source.md').write_text('---\nid: broken\nbody_sha256: invalid\n---\n\n' + GRAMMAR)
    commit()
    assert server_cli.main(args) == 1
    assert json.loads(capsys.readouterr().out)['code'] == 'CONCORDANCE_INPUT'
    assert client.get('/api/concordance').json()['source_revision'] == first

    markdown(origin / 'source.md', CARRIER)
    markdown(origin / 'added.md', GRAMMAR, 'added')
    (origin / 'removed.md').unlink()
    (origin / 'README.txt').write_text('Unindexed repository metadata.')
    repaired = commit()
    reads = []
    original_read = concordance_index._read_markdown

    def counted_read(path):
        reads.append(path.name)
        return original_read(path)

    monkeypatch.setattr(concordance_index, '_read_markdown', counted_read)
    assert server_cli.main(args) == 0
    status = json.loads(capsys.readouterr().out)
    assert status['source_revision'] == repaired and status['update_mode'] == 'incremental'
    assert (status['documents_indexed'], status['documents_reused'], status['documents_removed']) == (2, 1, 1)
    assert reads == ['added.md', 'source.md']
    installed = client.get('/api/concordance').json()
    assert installed['source_revision'] == repaired

    fresh = tmp_path / 'fresh'
    fresh_manifest = build_index(origin, fresh, repository=repository, source_revision=repaired)
    assert installed == {'available': True, **fresh_manifest}
    queries = [
        {'text': QUERY, 'focus': 'ཀུན་སྣང'},
        {
            'text': GRAMMAR,
            'tests': [{'id': 'phrase', 'kind': 'construction', 'sequence': [{'form': 'གང་ལ་སྣང'}]}],
        },
    ]
    fresh_api = TestClient(create_app(fresh, enable_workers=False), base_url='http://127.0.0.1')
    for request in queries:
        headers = {'X-Kanava-Client': 'test'}
        a = client.post('/api/concordance/query', json=request, headers=headers).raise_for_status().json()
        b = fresh_api.post('/api/concordance/query', json=request, headers=headers).raise_for_status().json()
        assert a == b
    with sqlite3.connect(directory / INDEX_NAME) as db:
        counts = db.execute('SELECT term,windows FROM frequencies ORDER BY term').fetchall()
        assert (
            counts == db.execute('SELECT term,count(*) FROM postings GROUP BY term ORDER BY term').fetchall()
        )

    # A manual local build can cite the same commit while omitting tracked texts.
    subset = tmp_path / 'subset'
    subset.mkdir()
    (subset / 'unchanged.md').write_bytes((origin / 'unchanged.md').read_bytes())
    for advance in (False, True):
        build_index(subset, directory, repository=repository, source_revision=repaired)
        expected = repaired
        if advance:
            (origin / 'README.txt').write_text('Documentation changed without modifying the corpus Markdown.')
            expected = commit()
        reads.clear()
        assert server_cli.main(args) == 0
        recovered = json.loads(capsys.readouterr().out)
        assert recovered['source_revision'] == expected and recovered['documents'] == 3
        assert (recovered['update_mode'], recovered['documents_indexed'], recovered['documents_reused']) == (
            'incremental',
            2,
            1,
        )
        assert reads == ['added.md', 'source.md']
        assert client.get('/api/concordance').json()['documents'] == 3


def test_independent_usage_prefers_new_context_and_marks_recurrence(tmp_path):
    original = 'རིགས་ལྔར་སྨིན་ནས་འགྲོ།'
    other = 'ཕུང་པོ་རིགས་ལྔར་སྨིན་པ།'
    corpus = tmp_path / 'corpus'
    corpus.mkdir()
    for name, body in [('a', original), ('b', original), ('c', other), ('d', other)]:
        markdown(corpus / (name + '.md'), body, name)
    directory = tmp_path / 'library'
    build_index(corpus, directory)
    with TestClient(create_app(directory, enable_workers=False), base_url='http://127.0.0.1') as client:
        tests = [{'id': 'maturation', 'kind': 'construction', 'sequence': [{'form': 'རིགས་ལྔར་སྨིན'}]}]
        request = {'text': original, 'focus': 'རིགས་ལྔར་སྨིན', 'limit': 2, 'tests': tests}
        headers = {'X-Kanava-Client': 'test'}
        ordinary = (
            client.post('/api/concordance/query', json=request, headers=headers).raise_for_status().json()
        )
        assert [hit['pin']['path'] for hit in ordinary['tests'][0]['hits']] == ['a.md', 'b.md']
        assert all('target_line_repeated' not in hit for hit in ordinary['tests'][0]['hits'])

        selected = (
            client.post(
                '/api/concordance/query', json=request | {'prefer_independent_usage': True}, headers=headers
            )
            .raise_for_status()
            .json()['tests'][0]['hits']
        )
        assert [(hit['pin']['path'], hit['target_line_repeated']) for hit in selected] == [
            ('c.md', False),
            ('a.md', True),
        ]
        assert [hit['tibetan'] for hit in selected] == [other, original]

        witness_request = request | {'tests': [{'id': 'witness', 'kind': 'witness'}]}
        normal = (
            client.post('/api/concordance/query', json=witness_request, headers=headers)
            .raise_for_status()
            .json()
        )
        opted = (
            client.post(
                '/api/concordance/query',
                json=witness_request | {'prefer_independent_usage': True},
                headers=headers,
            )
            .raise_for_status()
            .json()
        )
        assert [hit['pin'] for hit in normal['tests'][0]['hits']] == [
            hit['pin'] for hit in opted['tests'][0]['hits']
        ]

        decoy = 'རིགས་ལྔར་སྨིན་དེ་ལ་བཞུགས།'
        multiline = request | {'text': decoy + '\n' + original, 'prefer_independent_usage': True}
        for locator in ({'focus_occurrence': 2}, {'focus_start': len(decoy) + 1}):
            reply = client.post('/api/concordance/query', json=multiline | locator, headers=headers)
            hits = reply.raise_for_status().json()['tests'][0]['hits']
            assert [(hit['pin']['path'], hit['target_line_repeated']) for hit in hits] == [
                ('c.md', False),
                ('a.md', True),
            ]


@pytest.mark.parametrize('short', ['རིགས', 'རིགས་ལྔར'])
def test_independent_usage_recognizes_short_complete_repeats(tmp_path, short):
    original = short + '།'
    other = 'ཕུང་པོ་' + short + '་སྨིན་པ།'
    corpus = tmp_path / 'corpus'
    corpus.mkdir()
    markdown(corpus / 'original.md', original, 'original')
    markdown(corpus / 'other.md', other, 'other')
    directory = tmp_path / 'library'
    build_index(corpus, directory)
    with TestClient(create_app(directory, enable_workers=False), base_url='http://127.0.0.1') as client:
        request = {
            'text': original,
            'focus': short,
            'limit': 2,
            'prefer_independent_usage': True,
            'tests': [{'id': 'usage', 'kind': 'construction', 'sequence': [{'form': short}]}],
        }
        reply = client.post('/api/concordance/query', json=request, headers={'X-Kanava-Client': 'test'})
        hits = reply.raise_for_status().json()['tests'][0]['hits']
        assert [(hit['pin']['path'], hit['target_line_repeated']) for hit in hits] == [
            ('other.md', False),
            ('original.md', True),
        ]


@pytest.mark.parametrize(
    ('line', 'original', 'other', 'flank'),
    [
        ('རིགས། ལྔར།', 'རིགས། ལྔར།', 'རིགས་ལྔར།', 140),
        ('རིགས།', 'ཕུང་པོ། རིགས། ལྔར།', 'ཕུང་པོ་ རིགས་ ལྔར།', 0),
    ],
)
def test_short_repeat_preserves_clause_edges(tmp_path, monkeypatch, line, original, other, flank):
    monkeypatch.setattr(concordance, 'PASSAGE_CONTEXT', flank)
    corpus = tmp_path / 'corpus'
    corpus.mkdir()
    markdown(corpus / 'original.md', original, 'original')
    markdown(corpus / 'other.md', other, 'other')
    directory = tmp_path / 'library'
    build_index(corpus, directory)
    request = {
        'text': line + '\n' + line,
        'focus': 'རིགས',
        'focus_occurrence': 2,
        'limit': 2,
        'prefer_independent_usage': True,
        'tests': [{'id': 'usage', 'kind': 'construction', 'sequence': [{'form': 'རིགས'}]}],
    }
    with TestClient(create_app(directory, enable_workers=False), base_url='http://127.0.0.1') as client:
        reply = client.post('/api/concordance/query', json=request, headers={'X-Kanava-Client': 'test'})
        hits = reply.raise_for_status().json()['tests'][0]['hits']
        assert [(hit['pin']['path'], hit['target_line_repeated']) for hit in hits] == [
            ('other.md', False),
            ('original.md', True),
        ]
