import csv
import hashlib
import io
import threading
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from kanava.api import Services, create_app
from kanava.contracts import (
    ProjectCreate,
    ResearchInput,
    SegmentProposal,
)
from kanava.dictionaries import API_BASE, RAW_BASE
from kanava.errors import KanavaError
from kanava.integrity import digest
from kanava.resource_worker import ResourceWorker


def tsv(rows):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter="\t")
    writer.writerow(["Tibetan", "Description"])
    writer.writerows(rows)
    return buffer.getvalue().encode()


def git_hash(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def catalog_files(data, labels=("fixture",), commit="1" * 40):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(["Name", "Title", "Label"])
    files = []
    for label in labels:
        writer.writerow([label + ".csv", label.title(), label])
        files.append(
            {"path": "data/" + label + ".csv", "type": "blob", "sha": git_hash(data), "size": len(data)}
        )
    catalog = buffer.getvalue().encode()
    files.append(
        {"path": "data/dictionaries.csv", "type": "blob", "sha": git_hash(catalog), "size": len(catalog)}
    )
    return catalog, {"commit": commit, "files": files}


@pytest.fixture
def fixture(tmp_path):
    s = Services(tmp_path)
    data = tsv(
        [
            ("ཆོས་", "Dharma, meaning one."),
            ("ཆོས་", "A second reading, with [.*] literal punctuation."),
            ("སེམས་", "Mind.\nA second line."),
            ("རྡོ་རྗེ་", "Vajra."),
        ]
    )
    csv_data, tree = catalog_files(data, ("first", "second"))
    with s.workspace.repo.transaction() as db:
        catalog = s.dictionaries.store_catalog(db, csv_data, tree, activate=True)
    requests = []

    def response(request):
        requests.append(str(request.url))
        return httpx.Response(200, content=data, headers={"content-length": str(len(data))})

    s.dictionaries.transport = httpx.MockTransport(response)
    return s, catalog, data, requests


@pytest.fixture
def dictionary_http(fixture):
    s, catalog, _, _ = fixture
    app = create_app(s.workspace.repo.directory, enable_workers=False)
    services = app.state.services
    services.dictionaries.transport = s.dictionaries.transport
    with TestClient(app, base_url="http://localhost", headers={"X-Kanava-Client": "test"}) as client:
        yield client, services, catalog


def test_builtin_catalog_is_pinned_offline_and_preserves_duplicate_upstream_sources(tmp_path):
    d = Services(tmp_path).dictionaries
    overview = d.overview()
    assert len(overview["sources"]) == 21
    assert overview["catalog"]["commit"] == "10d87f02e108aa5e527d71463faa4e0a3963f40a"
    assert all(row["state"] == "missing" for row in overview["sources"])
    duplicate = next(row for row in overview["sources"] if row["label"] == "laine_abbreviations")
    assert duplicate["identical_catalog_sources"] == ["84000"]


def test_upstream_dispatcher_converts_wylie_and_retains_duplicate_row_identities(fixture):
    s, catalog, _, requests = fixture
    d = s.dictionaries
    resource = d.install(catalog.catalog_id, "first", 0)
    assert requests == [RAW_BASE + catalog.commit + "/data/first.csv"]
    result = d.search(" chos ", sources=["first"])
    assert result["normalized_query"] == "ཆོས་" and result["matched"] == 2
    assert [e["entry_number"] for e in result["entries"]] == [2, 3]
    assert len({e["entry_id"] for e in result["entries"]}) == 2
    assert all(e["data_sha256"] == resource.raw_sha256 for e in result["entries"])
    assert d.search("rdo rje", sources=["first"])["entries"][0]["headword"] == "རྡོ་རྗེ་"
    assert d.search("སེམས་", sources=["first"])["entries"][0]["description"] == "Mind.\nA second line."
    assert d.search("[.*]", sources=["first"], mode="description")["matched"] == 1
    assert d.search("D.*", sources=["first"], mode="description")["matched"] == 0
    assert d.search("ཆོས", sources=["first"], mode="partial")["matched"] == 2


def test_missing_none_selected_no_matches_and_corrupted_resources_are_distinct(fixture):
    s, catalog, _, _ = fixture
    d = s.dictionaries
    assert d.search("chos")["state"] == "resources_missing"
    assert d.search("chos", sources=[])["state"] == "no_sources_selected"
    resource = d.install(catalog.catalog_id, "first", 0)
    assert d.search("No such entry", sources=["first"], mode="description")["state"] == "no_matches"
    d.files.get(resource.index_sha256).write_bytes(b"damaged index")
    result = d.search("chos", sources=["first"])
    assert result["state"] == "resources_missing" and result["unavailable"][0]["state"] == "damaged"
    assert d.overview()["sources"][0]["state"] == "damaged"
    repaired = d.install(catalog.catalog_id, "first", 1)
    assert d.search("chos", sources=["first"])["matched"] == 2
    assert repaired.raw_sha256 == resource.raw_sha256
    assert list(d.files.staging.glob("damaged-*"))


def test_cached_reinstall_never_downloads_or_duplicates_resource(fixture):
    s, catalog, _, requests = fixture
    first = s.dictionaries.install(catalog.catalog_id, "first", 0)
    second = s.dictionaries.install(catalog.catalog_id, "first", 1)
    assert first.resource_id == second.resource_id and len(requests) == 1


def test_bad_download_cannot_advance_resource_binding(fixture):
    s, catalog, _, _ = fixture
    s.dictionaries.transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=b"wrong bytes")
    )
    with pytest.raises(KanavaError) as error:
        s.dictionaries.install(catalog.catalog_id, "first", 0)
    assert error.value.code == "RESOURCE_HASH_MISMATCH"
    with s.workspace.repo.connection() as db:
        assert s.dictionaries.binding(db, catalog.catalog_id, "first")[0] is None
        assert db.execute("SELECT count(*) FROM records WHERE kind='dictionary_resource'").fetchone()[0] == 0


def test_late_download_preserves_selected_user_import_and_retains_candidate(fixture):
    s, catalog, _, _ = fixture
    d = s.dictionaries
    imported = tsv([("ཆོས་", "User-provided reference.")])
    path = d.files.temporary()
    path.write_bytes(imported)
    sha, _ = d.files.put(path)
    manual = d.install(catalog.catalog_id, "first", 0, raw_import_sha=sha, filename="my-dictionary.csv")
    later = d.install(catalog.catalog_id, "first", 0)
    assert manual.resource_id != later.resource_id
    assert d.search("chos", sources=["first"])["entries"][0]["description"] == "User-provided reference."
    with s.workspace.repo.transaction() as db:
        binding, version = d.binding(db, catalog.catalog_id, "first")
        assert binding["resource_id"] == manual.resource_id
        d.select(db, catalog.catalog_id, "first", later.resource_id, version)
    assert d.search("chos", sources=["first"])["matched"] == 2
    with pytest.raises(KanavaError):
        with s.workspace.repo.transaction() as db:
            d.select(db, catalog.catalog_id, "first", manual.resource_id, version)


def test_pagination_across_sources_keeps_all_occurrences(fixture):
    s, catalog, _, _ = fixture
    for label in ["first", "second"]:
        s.dictionaries.install(catalog.catalog_id, label, 0)
    first = s.dictionaries.search("chos", limit=3)
    second = s.dictionaries.search("chos", limit=3, offset=first["next_offset"])
    assert first["matched"] == 4 and len(first["entries"]) == 3 and len(second["entries"]) == 1
    assert len({e["entry_id"] for e in first["entries"] + second["entries"]}) == 4


@pytest.mark.parametrize(
    "payload",
    [b"Tibetan\tWrong\nword\tdefinition", b"\xff\xfe", b"Tibetan\tDescription\nword\textra\tcolumn"],
)
def test_invalid_import_shape_or_unicode_never_publishes_index(fixture, payload):
    s, catalog, _, _ = fixture
    path = s.dictionaries.files.temporary()
    path.write_bytes(payload)
    sha, _ = s.dictionaries.files.put(path)
    with pytest.raises(KanavaError):
        s.dictionaries.install(catalog.catalog_id, "first", 0, raw_import_sha=sha, filename="invalid.csv")
    assert s.dictionaries.overview()["sources"][0]["state"] == "missing"


def test_archive_rejects_multiple_members_and_unsafe_names_but_retains_valid_zip(fixture):
    s, catalog, data, _ = fixture
    for names in [["../bad.csv"], ["a.csv", "b.csv"]]:
        path = s.dictionaries.files.temporary()
        with zipfile.ZipFile(path, "w") as zip_file:
            for name in names:
                zip_file.writestr(name, data)
        sha, _ = s.dictionaries.files.put(path)
        with pytest.raises(KanavaError):
            s.dictionaries.install(catalog.catalog_id, "first", 0, raw_import_sha=sha)
    path = s.dictionaries.files.temporary()
    with zipfile.ZipFile(path, "w") as zip_file:
        zip_file.writestr("dictionary.csv", data)
    sha, _ = s.dictionaries.files.put(path)
    resource = s.dictionaries.install(catalog.catalog_id, "first", 0, raw_import_sha=sha)
    assert resource.entry_count == 4


def test_worker_failure_retry_and_commit_checkpoint_recovery(fixture, monkeypatch):
    s, catalog, _, requests = fixture
    worker = s.resource_worker
    task = worker.enqueue("install", catalog.catalog_id, ["first", "second"], "install1")
    old = worker.update
    crashed = False

    def fail_after_install(task_id, **changes):
        nonlocal crashed
        if not crashed and changes.get("completed"):
            crashed = True
            raise RuntimeError("Crash after resource acceptance, before task checkpoint")
        return old(task_id, **changes)

    monkeypatch.setattr(worker, "update", fail_after_install)
    worker.run_next()
    assert worker.list()[0]["state"] == "failed"
    monkeypatch.setattr(worker, "update", old)
    worker.control(task["task_id"], "retry")
    worker.run_next()
    assert worker.list()[0]["state"] == "completed"
    assert len(requests) == 2
    with s.workspace.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM records WHERE kind='dictionary_resource'").fetchone()[0] == 2


def test_cancellation_prevents_resource_acceptance(fixture):
    s, catalog, _, _ = fixture
    worker = s.resource_worker
    task = worker.enqueue("install", catalog.catalog_id, ["first"], "cancel1")

    def response(request):
        worker.control(task["task_id"], "cancel")
        return httpx.Response(200, content=tsv([("ཆོས་", "Too late.")]))

    s.dictionaries.transport = httpx.MockTransport(response)
    worker.run_next()
    assert worker.list()[0]["state"] == "cancelled"
    assert s.dictionaries.overview()["sources"][0]["state"] == "missing"


def test_resource_worker_ownership_is_separate_and_exclusive(fixture):
    s, _, _, _ = fixture
    second = ResourceWorker(s.dictionaries)
    with s.resource_worker.ownership() as owned:
        assert owned
        with second.ownership() as also_owned:
            assert not also_owned
        with s.pipeline.ownership() as model_owned:
            assert model_owned


def test_catalog_refresh_binds_csv_to_new_revision_and_keeps_old_catalog(fixture):
    s, old, data, _ = fixture
    catalog, tree = catalog_files(data, ("new_source",), commit="2" * 40)

    def response(request):
        url = str(request.url)
        if url == API_BASE + "commits/main":
            return httpx.Response(200, json={"sha": tree["commit"]})
        if "/git/trees/" in url:
            return httpx.Response(200, json={"tree": tree["files"], "truncated": False})
        return httpx.Response(200, content=catalog)

    s.dictionaries.transport = httpx.MockTransport(response)
    fresh = s.dictionaries.refresh_catalog()
    assert fresh.commit != old.commit
    with s.workspace.repo.connection() as db:
        assert s.dictionaries.catalog(db).catalog_id == fresh.catalog_id
        assert s.dictionaries.catalog(db, old.catalog_id).entries[0].label == "first"


def test_lookup_reference_snapshot_survives_resource_switch(fixture):
    s, catalog, _, _ = fixture
    s.dictionaries.install(catalog.catalog_id, "first", 0)
    project = s.projects.create(ProjectCreate(title="Dictionary context", text="ཆོས་"), "project")
    from kanava.contracts import SettingSave
    from kanava.dictionary_access import save

    for scope in ('global', project['project']['project_id']):
        save(s, scope, SettingSave(expected_version=0, data={'sources': ['first']}))
    version = project["source_edition"]["active_text_version_id"]
    with s.workspace.repo.transaction() as db:
        ref = s.workspace.repo.artifact(db, {"actor": "fixture"})
    s.projects.segment(
        version,
        [
            SegmentProposal(
                text="ཆོས་",
                type="prose",
                formatting="body",
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
        ],
        ref,
    )
    edition = project["editions"][0]["translation_edition_id"]
    research = s.research.prepare(
        project["project"]["project_id"],
        ResearchInput(
            operation_id="lookup",
            action="lookup_word",
            translation_edition_id=edition,
            segment_id=1,
            side="source",
            start=0,
            end=4,
            selected_text="ཆོས་",
            base_text_sha256=digest("ཆོས་"),
            expected_revision=0,
            expected_draft_sequence=0,
        ),
    )
    with s.workspace.repo.connection() as db:
        request = s.workspace.repo.load(db, research["request_id"])
        context = s.workspace.repo.document(db, request["context_ref"])
        entry = next(r for r in context["supplied_references"] if r["kind"] == "dictionary_entry")
    raw = s.dictionaries.files.temporary()
    raw.write_bytes(tsv([("ཆོས་", "New version.")]))
    sha, _ = s.dictionaries.files.put(raw)
    s.dictionaries.install(catalog.catalog_id, "first", 1, raw_import_sha=sha)
    with s.workspace.repo.connection() as db:
        assert s.workspace.repo.document(db, entry["record_ref"])["description"] == "Dharma, meaning one."
    assert s.dictionaries.search("chos", sources=["first"])["entries"][0]["description"] == "New version."


def test_http_import_and_download_do_not_block_source_editing(tmp_path, monkeypatch):
    app = create_app(tmp_path, enable_workers=False)
    s = app.state.services
    headers = {"X-Kanava-Client": "fixture", "X-Operation-Id": "import1"}
    with TestClient(app, base_url="http://127.0.0.1:8743") as client:
        overview = client.get("/api/dictionaries").json()
        response = client.post(
            "/api/dictionaries/lotus_king/import?catalog_id=" + overview["catalog"]["catalog_id"],
            headers=headers,
            content=tsv([("ཆོས་", "Fixture.")]),
        )
        assert response.status_code == 200
        assert s.resource_worker.run_next()
        assert (
            client.get("/api/dictionaries/lookup", params={"q": "chos", "sources": "lotus_king"}).json()[
                "matched"
            ]
            == 1
        )
        body = {"schema_version": 1, "selected_sources": ["lotus_king"], "mode": "exact"}
        assert (
            client.put(
                "/api/settings/global/dictionary_preferences",
                headers=headers,
                json={"expected_version": 0, "data": body},
            ).status_code
            == 200
        )
        started = threading.Event()
        release = threading.Event()
        original = s.dictionaries.fetch

        def pending_download(*args, **kwargs):
            started.set()
            release.wait(5)
            raise KanavaError("RESOURCE_NETWORK", "Fixture unavailable", 400)

        monkeypatch.setattr(s.dictionaries, "fetch", pending_download)
        task = s.resource_worker.enqueue(
            "install", overview["catalog"]["catalog_id"], ["tony_duff"], "download2"
        )
        thread = threading.Thread(target=s.resource_worker.run_next)
        thread.start()
        assert started.wait(2)
        response = client.post(
            "/api/projects",
            headers={**headers, "X-Operation-Id": "project3"},
            json={"title": "Editing remains available", "text": "ཆོས།"},
        )
        assert response.status_code == 200
        release.set()
        thread.join(timeout=3)
        assert not thread.is_alive()
        assert s.resource_worker.list()[0]["task_id"] == task["task_id"]
        monkeypatch.setattr(s.dictionaries, "fetch", original)


def test_install_route_queues_only_sources_from_the_catalog(dictionary_http):
    client, _, catalog = dictionary_http
    path = "/api/dictionaries/install"
    headers = {"X-Operation-Id": "dictionary-install"}
    body = {"catalog_id": catalog.catalog_id, "labels": ["first"]}
    refused = client.post(path, headers=headers, json={**body, "labels": ["unknown-source"]})
    assert (refused.status_code, refused.json()["code"]) == (422, "SCHEMA_INVALID")

    task = client.post(path, headers=headers, json=body).raise_for_status().json()
    assert (task["action"], task["state"], task["labels"]) == ("install", "queued", ["first"])
    (queued,) = client.get("/api/dictionaries").raise_for_status().json()["tasks"]
    assert (queued["task_id"], queued["state"]) == (task["task_id"], "queued")


def test_catalog_selection_route_refuses_to_replace_a_newer_selection(dictionary_http):
    client, _, catalog = dictionary_http
    overview = client.get("/api/dictionaries").raise_for_status().json()
    alternate = next(
        item["catalog_id"] for item in overview["catalogs"] if item["catalog_id"] != catalog.catalog_id
    )
    body = {"expected_version": overview["catalog_version"]}
    selected = (
        client.post(f"/api/dictionaries/catalogs/{alternate}/select", json=body).raise_for_status().json()
    )
    assert selected == {"catalog_id": alternate}
    refused = client.post(f"/api/dictionaries/catalogs/{catalog.catalog_id}/select", json=body)
    assert (refused.status_code, refused.json()["code"]) == (409, "REVISION_CONFLICT")
    assert client.get("/api/dictionaries").json()["catalog"]["catalog_id"] == alternate


def test_catalog_refresh_route_queues_once_and_refuses_a_reused_operation_id(dictionary_http):
    client, s, catalog = dictionary_http
    existing = s.resource_worker.enqueue("install", catalog.catalog_id, ["first"], "install-first")
    path = "/api/dictionaries/refresh"
    refused = client.post(path, headers={"X-Operation-Id": "install-first"})
    assert (refused.status_code, refused.json()["code"]) == (409, "IDEMPOTENCY_CONFLICT")

    headers = {"X-Operation-Id": "refresh-catalog"}
    task = client.post(path, headers=headers).raise_for_status().json()
    assert (task["action"], task["state"], task["catalog_id"]) == (
        "refresh_catalog",
        "queued",
        catalog.catalog_id,
    )
    assert client.post(path, headers=headers).raise_for_status().json() == task
    tasks = client.get("/api/dictionaries").json()["tasks"]
    assert {item["task_id"] for item in tasks} == {existing["task_id"], task["task_id"]}


def test_dictionary_task_control_route_keeps_completed_installations(dictionary_http):
    client, s, catalog = dictionary_http
    task = s.resource_worker.enqueue("install", catalog.catalog_id, ["first"], "install-first")
    path = f"/api/dictionaries/tasks/{task['task_id']}/control"
    assert client.post(path, json={"action": "cancel"}).raise_for_status().json()["state"] == "cancelled"
    assert client.post(path, json={"action": "retry"}).raise_for_status().json()["state"] == "queued"
    assert s.resource_worker.run_next()
    refused = client.post(path, json={"action": "cancel"})
    assert (refused.status_code, refused.json()["code"]) == (409, "REVISION_CONFLICT")
    assert client.get("/api/dictionaries").json()["tasks"][0]["state"] == "completed"


def test_dictionary_version_route_selects_only_a_version_of_that_source(dictionary_http):
    client, s, catalog = dictionary_http
    original = s.dictionaries.install(catalog.catalog_id, "first", 0)
    imported = s.dictionaries.files.temporary()
    imported.write_bytes(tsv([("ཆོས་", "Locally supplied version.")]))
    sha, _ = s.dictionaries.files.put(imported)
    s.dictionaries.install(catalog.catalog_id, "first", 1, raw_import_sha=sha)
    body = {"catalog_id": catalog.catalog_id, "resource_id": original.resource_id, "expected_version": 2}
    refused = client.post("/api/dictionaries/second/select", json=body)
    assert (refused.status_code, refused.json()["code"]) == (422, "TARGET_MISMATCH")

    selected = client.post("/api/dictionaries/first/select", json=body).raise_for_status().json()
    assert selected == {"resource_id": original.resource_id}
    result = client.get("/api/dictionaries/lookup", params={"q": "chos", "sources": "first"}).json()
    assert result["entries"][0]["description"] == "Dharma, meaning one."


def test_catalog_updates_preserve_obsolete_preferences_and_allow_historical_selection(fixture):
    from kanava.contracts import DictionaryPreferences

    s, old, data, _ = fixture
    with s.workspace.repo.transaction() as db:
        s.workspace.repo.save_setting(
            db,
            "global",
            "dictionary_preferences",
            DictionaryPreferences(selected_sources=["first"]).model_dump(),
            0,
        )
        csv_data, tree = catalog_files(data, ("new_source",), commit="2" * 40)
        fresh = s.dictionaries.store_catalog(db, csv_data, tree, activate=True)
    lookup = s.dictionaries.search("chos")
    assert lookup["unavailable"][0]["state"] == "not_in_catalog"
    assert lookup["state"] == "resources_missing"
    with s.workspace.repo.transaction() as db:
        _, version = s.workspace.repo.setting(db, "global", "dictionary_catalog")
        s.workspace.repo.save_setting(
            db, "global", "dictionary_catalog", {"catalog_id": old.catalog_id}, version
        )
    assert s.dictionaries.overview()["catalog"]["catalog_id"] == old.catalog_id
    assert {c["catalog_id"] for c in s.dictionaries.overview()["catalogs"]} >= {
        old.catalog_id,
        fresh.catalog_id,
    }
    with s.workspace.repo.connection() as db:
        prefs, _ = s.dictionaries.preferences(db)
        assert prefs.selected_sources == ["first"]


def test_refresh_cannot_overwrite_a_newer_catalog_selection(fixture):
    s, old, data, _ = fixture
    csv_data, tree = catalog_files(data, ("new_source",), commit="3" * 40)
    with s.workspace.repo.connection() as db:
        _, expected = s.workspace.repo.setting(db, "global", "dictionary_catalog")

    def response(request):
        url = str(request.url)
        if url == API_BASE + "commits/main":
            with s.workspace.repo.transaction() as db:
                s.workspace.repo.save_setting(
                    db, "global", "dictionary_catalog", {"catalog_id": old.catalog_id}, expected
                )
            return httpx.Response(200, json={"sha": tree["commit"]})
        if "/git/trees/" in url:
            return httpx.Response(200, json={"tree": tree["files"], "truncated": False})
        return httpx.Response(200, content=csv_data)

    s.dictionaries.transport = httpx.MockTransport(response)
    fresh = s.dictionaries.refresh_catalog(expected_version=expected)
    with s.workspace.repo.connection() as db:
        assert s.dictionaries.catalog(db).catalog_id == old.catalog_id
        assert s.dictionaries.catalog(db, fresh.catalog_id).commit == "3" * 40
