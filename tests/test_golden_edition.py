"""The frozen source, its witnesses and its original Notes stay bound across clients."""

from uuid import uuid4

from fastapi.testclient import TestClient

from kanava.api import create_app
from kanava.contracts import PolicyInput, SegmentProposal
from kanava.golden import Choices, ReviewedBatch, WitnessChecks
from kanava.golden_collation import WitnessText, collate, edition_text
from kanava.review_context import ReviewContext

BASE = "དང་པོ་ནི། རཏྣ་བྷ་ཝ་བཛྲ། དཱི་པཾ་ཀ་ར། ཕྱྭ་པ་ཚོས་ཀྱི་སེང་གེ།"
OTHER = "དང་པོ་ནི། རཏྣ་བྷ་བ་བཛྲ། དྷརྨ་ཀཱིརྟི། དཱི་པཾ་ཀ་ར། ཕྱ་པ་ཆོས་ཀྱི་སེང་གེ།"


def payload(automatic):
    return {
        "title": "Lineage excerpt",
        "automatic": automatic,
        "base_witness_id": "shechen",
        "witnesses": [
            {"witness_id": "shechen", "name": "Shechen", "text": BASE, "locator": "p. 287"},
            {"witness_id": "beijing", "name": "Beijing", "text": OTHER, "locator": "Opening lineage list"},
        ],
    }


def api(client, method, path, body=None, operation=None, *, identity="test-editor"):
    result = client.request(
        method,
        "/api" + path,
        json=body,
        headers={"x-kanava-client": identity, "x-operation-id": operation or uuid4().hex},
    )
    assert result.is_success, result.text
    return result.json()


def step(client, services, route, view, action):
    control = {"expected_version": view["entity_version"], "action": action}
    view = api(client, "POST", route + "/control", control)
    if action in {"run", "recollate"}:
        assert services.pipeline.run_next()
        view = api(client, "GET", route)
    assert view["state"] != "blocked", view["error"]
    return view


def test_collation_keeps_insertions_and_exact_attestations():
    base, witness = WitnessText.from_text("shechen", BASE), WitnessText.from_text("beijing", OTHER)
    variants = collate(base, [witness])
    assert len(variants) == 4
    addition = next(v for v in variants if v["start"] == v["end"])
    assert addition["readings"][0]["text"] == ""
    assert addition["readings"][1]["text"] == "དྷརྨ་ཀཱིརྟི། "
    text, mapping = edition_text(BASE, variants, {str(addition["variant_id"]): {"reading": 1}})
    assert text == BASE.replace("དཱི་", "དྷརྨ་ཀཱིརྟི། དཱི་")
    selected = mapping[addition["variant_id"] - 1]
    assert text[selected["start"] : selected["end"]] == addition["readings"][1]["text"]
    for variant in variants:
        for reading in variant["readings"]:
            for a in reading["attestations"]:
                exact = BASE if a["witness_id"] == "shechen" else OTHER
                assert exact[a["start"] : a["end"]] == a["text"]


def test_title_ending_and_invocation_are_independent_sites():
    title = "རྫོགས་པ་ཆེན་པོ་སེམས་ཉིད་ངལ་གསོ་བཞུགས"
    tail = "སིདྡྷཾ། ཚོགས་གཉིས་ས་གཞིར་རྣམ་གྲོལ་དཔག་བསམ་ཤིང༌། །"
    base = title + "་སོ། །\n\n ཨོཾ་སྭ་སྟི་" + tail
    alternate = title + "།\n\nༀ་སྭསྟི་" + tail
    variants = collate(WitnessText.from_text("base", base), [WitnessText.from_text("other", alternate)])
    assert [[r["text"] for r in site["readings"]] for site in variants] == [
        ["་སོ། །\n\n ", "།\n\n"],
        ["ཨོཾ་", "ༀ་"],
        ["སྭ་སྟི་", "སྭསྟི་"],
    ]
    assert edition_text(base, variants, {"1": {"reading": 1}})[0] == title + "།\n\nཨོཾ་སྭ་སྟི་" + tail
    assert edition_text(base, variants, {"2": {"reading": 1}})[0] == title + "་སོ། །\n\n ༀ་སྭ་སྟི་" + tail


def test_witness_list_route_replaces_the_sources_and_rejects_an_older_list(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    with TestClient(app, base_url="http://localhost", headers={"X-Kanava-Client": "test-editor"}) as client:
        initial = payload([])
        view = api(client, "POST", "/golden-editions", initial)
        route = f"/golden-editions/{view['preparation_id']}"
        body = {
            "expected_version": view["entity_version"],
            "witnesses": [initial["witnesses"][0], {**initial["witnesses"][1], "locator": "Verified folio"}],
            "base_witness_id": "beijing",
        }
        updated = api(client, "PUT", route + "/sources", body)
        assert updated["base_witness_id"] == "beijing" and updated["stage"] == "verify"
        assert updated["inputs"][1]["locator"] == "Verified folio"
        refused = client.put(
            "/api" + route + "/sources",
            json={**body, "base_witness_id": "shechen"},
            headers={"X-Operation-Id": "stale-witness-list"},
        )
        assert (refused.status_code, refused.json()["code"]) == (409, "REVISION_CONFLICT")
        assert api(client, "GET", route)["base_witness_id"] == "beijing"


def test_same_native_notes_and_witnesses_follow_the_frozen_source(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    client = TestClient(app, base_url="http://localhost")
    services = app.state.services
    view = api(client, "POST", "/golden-editions", payload([]), "prepare")
    assert api(client, "POST", "/golden-editions", payload([]), "prepare") == view
    route = "/golden-editions/" + view["preparation_id"]
    for action in ("run", "run", "accept", "run"):
        view = step(client, services, route, view, action)
    assert view["stage"] == "choose"
    previous = view
    view = step(client, services, route, view, "recollate")
    assert (view["project_id"], view["source_version_id"], view["stage"], view["state"]) == (
        previous["project_id"],
        previous["source_version_id"],
        "choose",
        "paused",
    )
    window = api(client, "GET", route + "/text")
    variant = next(v for v in window["variants"] if v["start"] == v["end"])
    project, edition = view["project_id"], view["discussion_edition_id"]
    anchor = variant["discussion"]
    api(
        client,
        "POST",
        route + "/control",
        {
            "expected_version": view["entity_version"],
            "action": "recollate",
        },
    )
    note = api(
        client,
        "POST",
        "/projects/" + project + "/threads",
        {
            "operation_id": "source-thread",
            "note_id": "lineage-thread",
            "edition_id": edition,
            "segment_id": anchor["segment_id"],
            "body": "Additional name. Compare the Beijing lineage list.",
            "assigned_to": "reviewer",
            "source_anchor": {key: anchor[key] for key in ("start", "end", "text")},
        },
    )
    assert services.pipeline.run_next()
    recovered = api(client, "GET", route)
    assert (recovered["stage"], recovered["state"], recovered["collation_ref"]) == (
        "choose",
        "blocked",
        view["collation_ref"],
    )
    view = recovered
    rejected = client.post(
        "/api" + route + "/control",
        json={
            "expected_version": view["entity_version"],
            "action": "recollate",
        },
        headers={"x-kanava-client": "test-editor", "x-operation-id": uuid4().hex},
    )
    assert rejected.status_code == 409
    view = api(
        client,
        "PUT",
        route + "/reading",
        {
            "expected_version": view["entity_version"],
            "variant_id": variant["variant_id"],
            "reading": 1,
        },
    )
    for action in ("accept", "accept", "run"):
        view = step(client, services, route, view, action)
    assert view["result"]["project_id"] == project
    source_id = view["result"]["text_version_id"]
    detail = api(client, "GET", "/projects/" + project)
    assert detail["golden_versions"] == [source_id]
    assert [item["translation_edition_id"] for item in detail["editions"] if not item["archived"]] == view[
        "result"
    ]["translation_edition_ids"]
    translation_id = view["result"]["translation_edition_ids"][0]
    with services.workspace.repo.connection() as db:
        source = services.workspace.version(db, source_id)
        assert source.parent_text_version_id == view["source_version_id"]
        assert source.source_text == BASE.replace("དཱི་", "དྷརྨ་ཀཱིརྟི། དཱི་")
        assert len(services.workspace.repo.entities(db, "project")) == 1
        ref = source.golden_edition_ref
    services.projects.segment(
        source_id,
        [
            SegmentProposal(
                text=source.source_text,
                type="prose",
                formatting="body",
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
        ],
        ref,
    )
    services.projects.tokenize(source_id, 1, [source.source_text], ref)
    evidence_path = f"/editions/{translation_id}/segments/1/source-evidence"
    evidence = api(client, "GET", evidence_path)
    assert api(client, "GET", evidence_path, identity="agent-cli") == evidence
    assert evidence["text_version_id"] == source_id
    adopted = next(v for v in evidence["variants"] if v["variant_id"] == variant["variant_id"])
    assert adopted["discussion"]["notes"][0]["annotation_id"] == note["annotation_id"]
    assert evidence["discussion_edition_id"] == edition
    assert adopted["decision"]["reading"] == 1
    assert adopted["decision"]["reason"] == ""
    assert source.source_text[adopted["passage_start"] : adopted["passage_end"]] == "དྷརྨ་ཀཱིརྟི། "
    services.policies.save(
        "pilot-policy",
        PolicyInput(
            name="Pilot policy",
            scope="project",
            scope_id=project,
            guidelines={"style": "Use precise English."},
            entries=[{"entry_id": "dharma", "headword": "ཆོས་", "preferred": "Dharma"}],
        ),
        "policy",
    )
    request = services.translations.prepare([translation_id], 1, "translate-with-evidence")
    with services.workspace.repo.transaction() as db:
        context = services.workspace.repo.document(db, request.context_snapshot_ref)
        review = ReviewContext(services).build_in(db, translation_id, 1, neighbor_radius=0)
        assert db.execute("SELECT COUNT(*) FROM ready").fetchone()[0] == 0
    assert context["golden_source"] == evidence
    golden = next(item for item in review["items"] if item["kind"] == "golden_source")
    assert golden["source_first"] and golden["content"] == evidence


def test_automatic_workflow_retains_separate_review_and_resumes(tmp_path, monkeypatch):
    app = create_app(tmp_path, enable_workers=False)
    services = app.state.services
    client = TestClient(app, base_url="http://localhost")
    calls = []

    def execute(_worker, _draft, role, _instructions, context, _output):
        calls.append(role)
        with services.workspace.repo.transaction() as db:
            ref = services.workspace.repo.artifact(db, {"role": role, "sequence": len(calls)})
        if role == "verify":
            return WitnessChecks(
                checks=[
                    {"witness_id": w["witness_id"], "suitable": True, "reason": "Matching lineage excerpt."}
                    for w in context["witnesses"]
                ]
            ), ref
        if role == "choose":
            return Choices(
                choices=[
                    {"variant_id": v["variant_id"], "reading": 0, "reason": "Keep the base."}
                    for v in context["variants"]
                ]
            ), ref
        first = calls.count("review") == 1
        return ReviewedBatch(
            issues=[{"variant_id": 1, "reason": "Check the spelling."}] if first else []
        ), ref

    monkeypatch.setattr(services.golden, "_model", execute)
    view = api(
        client,
        "POST",
        "/golden-editions",
        payload(["discover", "verify", "extract", "collate", "choose", "review", "handoff"]),
    )
    route = "/golden-editions/" + view["preparation_id"]
    for _ in range(6):
        assert services.pipeline.run_next()
    reconsider = api(client, "GET", route)
    assert reconsider["state"] == "queued" and reconsider["stage"] == "choose"
    assert reconsider["review_issues"][0]["variant_id"] == 1
    assert reconsider["decision_count"] == 3 and reconsider["result"] is None
    assert services.pipeline.run_next()
    assert services.pipeline.run_next()
    review = api(client, "GET", route)
    assert review["review"]["actor"] == "agent" and review["decision_count"] == 4
    assert services.pipeline.run_next()
    finished = api(client, "GET", route)
    assert finished["state"] == "completed" and finished["review"]["execution_refs"]
    assert calls == ["verify", "choose", "review", "choose", "review"]


def test_pages_open_on_the_first_syllable_past_their_length():
    import unicodedata

    from kanava.golden import PAGE_SCALARS, _page_starts

    text = "༄༅། །" + "བཀྲ་ཤིས་བདེ་ལེགས། །ཕུན་སུམ་ཚོགས། " * 200
    starts = _page_starts(text)
    assert starts[0] == 0 and len(starts) > 3
    # No page opens on a shad or a space: those close the page before.
    assert all(
        not unicodedata.category(text[at]).startswith("P") and not text[at].isspace() for at in starts[1:]
    )
    # Each page opens on the very first syllable past the previous page's length, not on any later one.
    letter = lambda c: "\u0f40" <= c <= "\u0fbc"  # noqa: E731
    syllables = [i for i, c in enumerate(text) if letter(c) and (i == 0 or not letter(text[i - 1]))]
    assert starts[1:] == [min(s for s in syllables if s > a + PAGE_SCALARS) for a in starts[:-1]]
    assert not [s for s in syllables if s > starts[-1] + PAGE_SCALARS]
    assert _page_starts("") == [0]


def test_text_pages_keep_their_numbers_and_contents(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    client = TestClient(app, base_url="http://localhost")
    letters = "ཀཁགངཅཆཇཉཏཐདནཔཕབམཙཚཛཝཞཟའཡརལཤསཧཨ"
    lines = [BASE + " " + letters[i % 30] + "་" + letters[i // 30] + "།" for i in range(70)]
    body = payload([])
    body["witnesses"][0]["text"] = "\n".join(lines)
    body["witnesses"][1]["text"] = "\n".join([OTHER] + lines[1:-1] + [lines[-1].replace(BASE, OTHER)])
    view = api(client, "POST", "/golden-editions", body, "pages")
    route = "/golden-editions/" + view["preparation_id"]
    for action in ("run", "run", "accept", "run"):
        view = step(client, app.state.services, route, view, action)
    pages = [api(client, "GET", route + "/text")]
    while pages[-1]["next_offset"] is not None:
        # Each page moves forward; a page that pointed at itself would loop here for ever.
        assert pages[-1]["next_offset"] > pages[-1]["start"] and len(pages) < 40
        pages.append(api(client, "GET", route + "/text?offset=" + str(pages[-1]["next_offset"])))
    assert len(pages) > 2
    assert [(p["page"], p["pages"]) for p in pages] == [(n, len(pages)) for n in range(1, len(pages) + 1)]
    assert [p["previous_offset"] for p in pages] == [None] + [p["start"] for p in pages[:-1]]
    assert "".join(p["text"] for p in pages) == "\n".join(lines)
    # An offset anywhere on a page, or a variant on it, opens that same page.
    middle = pages[1]
    assert api(client, "GET", route + "/text?offset=" + str(middle["start"] + 9)) == middle
    last = pages[-1]["variants"][-1]["variant_id"]
    assert api(client, "GET", route + "/text?variant_id=" + str(last)) == pages[-1]
    # A page asked for by its number, as the folio counts them.
    assert api(client, "GET", route + "/text?page=2") == pages[1]
    assert client.get("/api" + route + "/text?page=" + str(len(pages) + 1)).status_code == 422


def test_variant_view_walks_open_variants_and_clearing_reopens_one(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    client = TestClient(app, base_url="http://localhost")
    # The same long run either side of the lineage, so the context either side of a variant runs past its cap.
    pad = "བཀྲ་ཤིས་བདེ་ལེགས། " * 24
    body = payload([])
    for witness in body["witnesses"]:
        witness["text"] = pad + witness["text"] + " " + pad
    view = api(client, "POST", "/golden-editions", body, "deck")
    route = "/golden-editions/" + view["preparation_id"]
    for action in ("run", "run", "accept", "run"):
        view = step(client, app.state.services, route, view, action)
    window = api(client, "GET", route + "/text")
    first = api(client, "GET", route + "/variant")
    assert (first["variant"]["variant_id"], first["open_count"], first["variant_count"]) == (1, 4, 4)
    assert (first["page"], first["pages"], first["previous_id"], first["next_id"]) == (1, 1, None, 2)
    # The edition text either side of the site, as the page shows it.
    site = window["variants"][0]
    assert first["before"] == window["text"][: site["passage_start"]][-400:]
    assert first["after"] == window["text"][site["passage_end"] :][:400]
    assert len(first["before"]) == len(first["after"]) == 400
    assert first["variant"]["readings"] == [
        {"text": r["text"], "attestations": r["attestations"]} for r in site["readings"]
    ]
    view = api(
        client,
        "PUT",
        route + "/reading",
        {
            "expected_version": view["entity_version"],
            "variant_id": 1,
            "reading": 0,
            "reason": "",
        },
    )
    following = api(client, "GET", route + "/variant?after=1")
    assert (following["variant"]["variant_id"], following["open_count"], following["decision_count"]) == (
        2,
        3,
        1,
    )
    # Past the last open variant the walk wraps to the first open one; a decided variant is passed over.
    assert api(client, "GET", route + "/variant?after=4")["variant"]["variant_id"] == 2
    # Backwards, the last open variant before the one given, wrapping round to the end.
    assert api(client, "GET", route + "/variant?before=4")["variant"]["variant_id"] == 3
    assert api(client, "GET", route + "/variant?before=2")["variant"]["variant_id"] == 4
    assert api(client, "GET", route + "/variant?variant_id=1")["variant"]["decision"]["reading"] == 0
    missing = client.get("/api" + route + "/variant?variant_id=9")
    assert missing.status_code == 404
    # Clearing withdraws the decision and the variant is open again; clearing an open one changes nothing.
    view = api(
        client,
        "POST",
        route + "/reading/clear",
        {"expected_version": view["entity_version"], "variant_id": 1},
    )
    assert view["decision_count"] == 0
    assert api(client, "GET", route + "/variant?after=4")["variant"]["variant_id"] == 1
    again = api(
        client,
        "POST",
        route + "/reading/clear",
        {"expected_version": view["entity_version"], "variant_id": 1},
    )
    assert again["entity_version"] == view["entity_version"]
    for variant_id in range(1, 5):
        view = api(
            client,
            "PUT",
            route + "/reading",
            {
                "expected_version": view["entity_version"],
                "variant_id": variant_id,
                "reading": 0,
                "reason": "",
            },
        )
    done = api(client, "GET", route + "/variant")
    assert (done["variant"], done["open_count"], done["decision_count"]) == (None, 0, 4)


def test_pages_never_open_inside_a_variant():
    from kanava.golden import _page_starts

    text = "༄༅། །" + "བཀྲ་ཤིས་བདེ་ལེགས། །ཕུན་སུམ་ཚོགས། " * 200
    boundary = _page_starts(text)[1]
    # A variant across the page's natural end holds the page open to the variant's end, and no further
    # than the next syllable.
    site = (boundary - 6, boundary + 30)
    starts = _page_starts(text, [site])
    assert not [start for start in starts if site[0] < start < site[1]]
    assert site[1] <= starts[1] < site[1] + 12
    # A variant that ends where the page ends, or opens there, leaves the page as it was.
    assert _page_starts(text, [(boundary - 6, boundary)])[1] == boundary
    assert _page_starts(text, [(boundary, boundary + 12)])[1] == boundary
    # Variants that follow one another hold the page open through all of them; an insertion holds nothing.
    chain = [(boundary - 6, boundary + 10), (boundary + 10, boundary + 40), (boundary + 3, boundary + 3)]
    held = _page_starts(text, chain)
    assert not [start for start in held for low, high in chain if low < start < high]
    assert held[1] >= boundary + 40


def test_readings_that_spell_the_same_letters_say_how_they_differ():
    from kanava.golden_collation import reading_form

    def form(*texts):
        return reading_form([{"text": text} for text in texts])

    assert form("ༀ", "ཨོཾ") == "encoding"
    assert form("ཧཿ ཨ", "ཧཿཨ") == "spacing"
    assert form("གཡངས་", "གཡང་ས་") == "division"
    assert form("ཕྱྭ་པ", "ཕྱ་པ") is None
    assert form("ཀ་", "") is None
    assert form("ཀ་") is None


def test_each_variant_keeps_its_own_state_and_a_kept_base_step_can_be_taken_back(tmp_path, monkeypatch):
    app = create_app(tmp_path, enable_workers=False)
    services = app.state.services
    client = TestClient(app, base_url="http://localhost")
    view = api(client, "POST", "/golden-editions", payload([]), "state")
    route = "/golden-editions/" + view["preparation_id"]
    for action in ("run", "run", "accept", "run"):
        view = step(client, services, route, view, action)
    assert view["stage"] == "choose" and view["last_batch"] is None

    def choose(variant_id, reading, reason):
        body = {
            "expected_version": view["entity_version"],
            "variant_id": variant_id,
            "reading": reading,
            "reason": reason,
        }
        return api(client, "PUT", route + "/reading", body)

    def control(action):
        return api(
            client, "POST", route + "/control", {"expected_version": view["entity_version"], "action": action}
        )

    def variants():
        return {v["variant_id"]: v for v in api(client, "GET", route + "/text")["variants"]}

    # A recorded reading no longer needs the editor; the open variants still do, before any review.
    view = choose(2, 1, "Attested in Beijing.")
    assert {k: v["needs_review"] for k, v in variants().items()} == {1: True, 2: False, 3: True, 4: True}
    assert api(client, "GET", route + "/variant?variant_id=2")["variant"]["needs_review"] is False

    # Keeping the base at the rest is one step, and taking it back leaves the editor's own readings alone,
    # including one recorded over a kept reading since.
    view = control("accept")
    assert view["stage"] == "review" and view["decision_count"] == 4
    assert (view["last_batch"]["count"], view["last_batch"]["remaining"]) == (3, 3)
    assert view["last_batch"]["actor"] == "local-user"
    view = choose(3, 0, "Checked against the print.")
    assert view["last_batch"]["remaining"] == 2
    view = control("withdraw_batch")
    assert (view["stage"], view["state"], view["decision_count"], view["last_batch"]) == (
        "choose",
        "paused",
        2,
        None,
    )
    assert {k: v["needs_review"] for k, v in variants().items()} == {1: True, 2: False, 3: False, 4: True}
    refused = client.post(
        "/api" + route + "/control",
        json={"expected_version": view["entity_version"], "action": "withdraw_batch"},
        headers={"x-kanava-client": "test-editor", "x-operation-id": uuid4().hex},
    )
    assert refused.status_code == 409

    # A review finding marks its own variant; settling one leaves the other finding with its variant.
    def review(_worker, _draft, role, _instructions, _context, _output):
        with services.workspace.repo.transaction() as db:
            ref = services.workspace.repo.artifact(db, {"role": role})
        issues = [
            {"variant_id": 1, "reason": "Check the spelling."},
            {"variant_id": 4, "reason": "Check the witness."},
        ]
        return ReviewedBatch(issues=issues), ref

    monkeypatch.setattr(services.golden, "_model", review)
    view = control("accept")
    view = control("run")
    assert services.pipeline.run_next()
    view = api(client, "GET", route)
    assert view["state"] == "blocked"
    flagged = {k: (v["needs_review"], v["review_issue"]) for k, v in variants().items()}
    assert flagged == {
        1: (True, "Check the spelling."),
        2: (False, None),
        3: (False, None),
        4: (True, "Check the witness."),
    }
    view = choose(1, 0, "Spelling checked.")
    assert [k for k, v in variants().items() if v["needs_review"]] == [4]
    assert [issue["variant_id"] for issue in view["review_issues"]] == [4]
    assert (
        api(client, "GET", route + "/variant?variant_id=4")["variant"]["review_issue"] == "Check the witness."
    )


def test_a_witness_without_a_page_map_says_so_rather_than_seem_to_place_the_reading():
    from kanava.golden_evidence import place_in

    mapped = {
        "locator": "vol. 1",
        "locators": [{"start": 0, "locator": "f. 1a"}, {"start": 10, "locator": "f. 1b"}],
    }
    assert place_in(mapped, 12, 14) == {"locators": ["f. 1b"], "located": True}
    assert place_in(mapped, 8, 12) == {"locators": ["f. 1a", "f. 1b"], "located": True}
    assert place_in({"locator": "vol. 1"}, 12, 14) == {"locators": ["vol. 1"], "located": False}
    assert place_in({}, 12, 14) == {"locators": [], "located": False}
