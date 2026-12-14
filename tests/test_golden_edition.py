"""The frozen source, its witnesses and its original Notes stay bound across clients."""

from uuid import uuid4

from fastapi.testclient import TestClient

from kanava.api import create_app
from kanava.contracts import PolicyInput, SegmentProposal
from kanava.golden import Choices, ReviewedBatch, WitnessChecks
from kanava.golden_collation import (
    WitnessText,
    agreed_attestations,
    collate,
    edition_text,
    in_base_layout,
    with_joints,
)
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


def test_a_witness_reading_comes_in_the_base_layout():
    # The Excellent Path's variant 376: Beijing's paragraph ends where the base's list goes on.
    assert in_base_layout("།\n\n", "་དང༌། ") == "། "
    # Where the base's own paragraph ends, its break, and what opens the next paragraph, stay.
    assert in_base_layout("།\n\n", "་སོ།\u00a0།\n\n ") == "།\n\n "
    # A witness's line break after a tsheg, or inside its reading, is its page's, not the text's.
    assert in_base_layout("འདབས་\n\n", "འདབ་") == "འདབས་"
    assert in_base_layout("འཁྱོར་\nབ་", "འཁྱོར་པ་") == "འཁྱོར་བ་"
    assert in_base_layout("ཀ།\nཁ།", "ག") == "ཀ། ཁ།"
    # A space after a shad stays where the base has none there; where it has one, the base's kind of space.
    assert in_base_layout("དྷརྨ་ཀཱིརྟི། ", "") == "དྷརྨ་ཀཱིརྟི། "
    assert in_base_layout("ཀ།\n\n", "") == "ཀ། "
    assert in_base_layout("ཀ། ", "ཁ།\u00a0") == "ཀ།\u00a0"
    assert in_base_layout("ཀ་", "ཁ། ") == "ཀ་"
    # A tsheg keyed twice prints once, and a space keyed after a tsheg inside a word not at all (variants
    # 125, 501 and 786); between words, and after a shad, a space stays.
    assert in_base_layout("བྱ་་", "བྱེད་") == "བྱ་"
    assert in_base_layout("བདུན་་", "འདུན་") == "བདུན་"
    assert in_base_layout("བཅུ་བཞི་ པའོ། ། ", "༌།\u00a0།") == "བཅུ་བཞི་པའོ། ། "
    assert in_base_layout("ཀ༌་ཁ", "") == "ཀ༌ཁ"
    assert in_base_layout("ཀ་ །", "") == "ཀ་ །"


def test_choosing_a_witness_reading_keeps_the_base_layout(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    client = TestClient(app, base_url="http://localhost")
    body = payload([])
    # Beijing leaves out a word, and its paragraph happens to end there; the base's list goes on.
    body["witnesses"][0]["text"] = "ཚེ་རིང་བ་དང༌། འཁོར་མང་བ། ལོངས་སྤྱོད་ཆེ་བ།"
    body["witnesses"][1]["text"] = "ཚེ་རིང་བ།\n\nའཁོར་མང་བ། ལོངས་སྤྱོད་ཆེ་བ།"
    view = api(client, "POST", "/golden-editions", body, "layout")
    route = "/golden-editions/" + view["preparation_id"]
    for action in ("run", "run", "accept", "run"):
        view = step(client, app.state.services, route, view, action)
    site = api(client, "GET", route + "/text")["variants"][0]
    # The omission reads as choosing it prints, and the witness's own text stays exact.
    assert [reading["text"] for reading in site["readings"]] == ["་དང༌། ", "། "]
    assert site["readings"][1]["attestations"][0]["text"] == "།\n\n"
    assert api(client, "GET", route + "/variant?variant_id=1")["variant"]["readings"][1]["text"] == "། "
    choice = {"expected_version": view["entity_version"], "variant_id": 1, "reading": 1, "reason": "Beijing"}
    api(client, "PUT", route + "/reading", choice)
    assert api(client, "GET", route + "/text")["text"] == "ཚེ་རིང་བ། འཁོར་མང་བ། ལོངས་སྤྱོད་ཆེ་བ།"


def joined(base, other, reading=1):
    texts = {"shechen": base, "beijing": other}
    variants = collate(WitnessText.from_text("shechen", base), [WitnessText.from_text("beijing", other)])
    variants = [with_joints(variant, texts, "shechen") for variant in variants]
    (insertion,) = [variant for variant in variants if variant["start"] == variant["end"]]
    text, _ = edition_text(base, variants, {str(insertion["variant_id"]): {"reading": reading}})
    return insertion, text


def test_an_insertion_joins_the_word_before_it_as_its_witness_does():
    # The Excellent Path's variant 35: Beijing runs དོ on from མེད with a tsheg; the base ends མེད with a shad.
    base, other = "པའི་གནས་མེད། དེ་བས་ན་བརྒྱད་པོ།", "པའི་གནས་མེད་དོ། །དེ་བས་ན་བརྒྱད་པོ།"
    insertion, text = joined(base, other)
    assert [(r["text"], r["joint"]) for r in insertion["readings"]] == [("", "། "), ("དོ། །", "་")]
    assert text == other
    # Keeping the base's reading keeps the base's joint.
    assert joined(base, other, reading=0)[1] == base
    # The other way round: a witness that ends the word with a shad before its words, in its own spacing.
    insertion, text = joined("ཐུགས་ལ་ཐིམ་པའོ།", "ཐུགས་ལ་ཐིམ། དེ་ཉིད་པའོ།")
    assert text == "ཐུགས་ལ་ཐིམ། དེ་ཉིད་པའོ།"
    # The same marks in other spacing are the base's layout: the variant stays as it was.
    insertion, text = joined("བཞི་པའོ།\u00a0།དེ་ནས།", "བཞི་པའོ། ། དེ་ཉིད་དེ་ནས།")
    assert all("joint" not in reading for reading in insertion["readings"])
    assert text == "བཞི་པའོ།\u00a0།དེ་ཉིད་དེ་ནས།"


def test_choosing_an_insertion_prints_its_witness_joint(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    client = TestClient(app, base_url="http://localhost")
    body = payload([])
    body["witnesses"][0]["text"] = "ཆོས་སྒྲུབ་པའི་གནས་མེད། དེ་བས་ན་བརྒྱད་པོ་དེར་ད་ལྟར།"
    body["witnesses"][1]["text"] = "ཆོས་སྒྲུབ་པའི་གནས་མེད་དོ། །དེ་བས་ན་བརྒྱད་པོ་དེར་ད་ལྟར།"
    view = api(client, "POST", "/golden-editions", body, "joint")
    route = "/golden-editions/" + view["preparation_id"]
    for action in ("run", "run", "accept", "run"):
        view = step(client, app.state.services, route, view, action)
    site = api(client, "GET", route + "/text")["variants"][0]
    assert [(r["text"], r["joint"]) for r in site["readings"]] == [("", "། "), ("དོ། །", "་")]
    choice = {"expected_version": view["entity_version"], "variant_id": 1, "reading": 1, "reason": ""}
    view = api(client, "PUT", route + "/reading", choice)
    window = api(client, "GET", route + "/text")
    assert window["text"] == body["witnesses"][1]["text"]
    chosen = window["variants"][0]
    assert window["text"][chosen["start"] : chosen["end"]] == "དོ། །"
    phone = api(client, "GET", route + "/variant?variant_id=1")
    assert phone["before"].endswith("གནས་མེད་")
    assert [reading["joint"] for reading in phone["variant"]["readings"]] == ["། ", "་"]
    # An editor's own reading there joins as the base does.
    own = {"expected_version": view["entity_version"], "variant_id": 1, "text": "དོ།"}
    view = api(client, "POST", route + "/readings", own)
    choice = {"expected_version": view["entity_version"], "variant_id": 1, "reading": 2, "reason": "Mine"}
    api(client, "PUT", route + "/reading", choice)
    assert api(client, "GET", route + "/text")["text"].startswith("ཆོས་སྒྲུབ་པའི་གནས་མེད། དོ།")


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
    # Recording advances directly to the page of the next visible undecided reading. Hiding
    # Beijing hides the empty insertion, while an open reading printed in the base stays visible.
    advance = route + "/text?advance=true&variant_id="
    assert api(client, "GET", advance + "1")["next_variant_id"] == 2
    assert api(client, "GET", advance + "1&hidden=beijing")["next_variant_id"] == 3
    assert api(client, "GET", advance + "4")["next_variant_id"] == 2
    assert client.get("/api" + route + "/text?advance=true").status_code == 422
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


def refused(client, method, path, body):
    result = client.request(
        method,
        "/api" + path,
        json=body,
        headers={"x-kanava-client": "test-editor", "x-operation-id": uuid4().hex},
    )
    assert not result.is_success, result.text
    return result.status_code, result.json()["code"]


def test_editors_add_readings_of_their_own_at_a_variant_and_where_the_witnesses_agree(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    client = TestClient(app, base_url="http://localhost")
    services = app.state.services
    view = api(client, "POST", "/golden-editions", payload([]))
    route = "/golden-editions/" + view["preparation_id"]
    for action in ("run", "run", "accept", "run"):
        view = step(client, services, route, view, action)
    assert (view["stage"], view["variant_count"]) == ("choose", 4)

    # At a variant: it joins the witnesses' readings, after them, and nothing is chosen for the editor.
    view = api(
        client,
        "POST",
        route + "/readings",
        {"expected_version": view["entity_version"], "variant_id": 1, "text": "ཝཱ་"},
    )
    assert (view["added"]["variant_id"], view["added"]["reading"], view["variant_count"]) == (1, 2, 4)
    assert "added_readings" not in view and "added_sites" not in view
    window = api(client, "GET", route + "/text")
    first = window["variants"][0]
    assert [reading["text"] for reading in first["readings"]] == ["ཝ་", "བ་", "ཝཱ་"]
    assert (
        first["readings"][2]["attestations"] == [] and first["readings"][2]["added"]["actor"] == "local-user"
    )
    assert (first["decision"], first["reading"], window["text"]) == (None, 0, BASE)
    # Recollation would leave it without its place.
    recollate = {"expected_version": view["entity_version"], "action": "recollate"}
    assert refused(client, "POST", route + "/control", recollate) == (409, "REVISION_CONFLICT")

    # A reading recorded at the third variant stays with it when a variant is added before it.
    view = api(
        client,
        "PUT",
        route + "/reading",
        {
            "expected_version": view["entity_version"],
            "variant_id": 3,
            "reading": 1,
            "reason": "Beijing spells it so.",
        },
    )
    # Where the witnesses agree: the words, widened to whole syllables, become a variant of their own.
    start = BASE.index("པཾ་ཀ")
    words = {"expected_version": view["entity_version"], "start": start, "end": start + len("པཾ་ཀ")}
    view = api(client, "POST", route + "/readings", words | {"text": "པདྨ་ཀ་"})
    assert (view["added"]["variant_id"], view["added"]["reading"]) == (3, 1)
    assert (view["variant_count"], view["decision_count"]) == (5, 1)
    window = api(client, "GET", route + "/text")
    assert [site["variant_id"] for site in window["variants"]] == [1, 2, 3, 4, 5]
    added = window["variants"][2]
    assert [reading["text"] for reading in added["readings"]] == ["པཾ་ཀ་", "པདྨ་ཀ་"]
    assert (added["decision"], added["needs_review"], added["site"]) == (None, True, view["added"]["site"])
    # Every witness has the words, each where it has them.
    places = {a["witness_id"]: a for a in added["readings"][0]["attestations"]}
    assert set(places) == {"shechen", "beijing"}
    assert BASE[places["shechen"]["start"] : places["shechen"]["end"]] == "པཾ་ཀ་"
    assert OTHER[places["beijing"]["start"] : places["beijing"]["end"]] == "པཾ་ཀ་"
    moved = window["variants"][3]
    assert (moved["decision"]["reading"], moved["decision"]["reason"]) == (1, "Beijing spells it so.")
    assert window["text"] == BASE.replace("ཕྱྭ", "ཕྱ")
    alone = api(client, "GET", route + "/variant?variant_id=3")
    assert alone["variant"]["readings"][1]["added"]["actor"] == "local-user"
    assert (alone["previous_id"], alone["next_id"], alone["open_count"]) == (2, 4, 4)
    # Chosen like any other reading.
    view = api(
        client,
        "PUT",
        route + "/reading",
        {"expected_version": view["entity_version"], "variant_id": 3, "reading": 1, "reason": "The metre."},
    )
    edition = BASE.replace("པཾ་ཀ་", "པདྨ་ཀ་").replace("ཕྱྭ", "ཕྱ")
    assert api(client, "GET", route + "/text")["text"] == edition

    version = view["entity_version"]
    crossing = BASE.index("བྷ་ཝ")
    assert refused(
        client,
        "POST",
        route + "/readings",
        {"expected_version": version, "start": crossing, "end": crossing + len("བྷ་ཝ་བཛྲ"), "text": "བྷ་བཛྲ་"},
    ) == (422, "VARIANT_OVERLAP")
    space = BASE.index("། ") + 1
    assert refused(
        client,
        "POST",
        route + "/readings",
        {"expected_version": version, "start": space, "end": space + 1, "text": "ཀ"},
    ) == (422, "SCHEMA_INVALID")
    assert refused(
        client, "POST", route + "/readings", {"expected_version": version, "variant_id": 3, "text": "པདྨ་ཀ་"}
    ) == (422, "WITNESS_READING")
    assert refused(
        client,
        "POST",
        route + "/readings",
        {"expected_version": version, "variant_id": 1, "start": 0, "end": 3, "text": "ཀ་"},
    ) == (422, "SCHEMA_INVALID")
    assert refused(
        client, "POST", route + "/readings", {"expected_version": version - 1, "variant_id": 1, "text": "ཀ་"}
    ) == (409, "REVISION_CONFLICT")

    # An agent adds through the same operation, in its own name.
    view = api(
        client,
        "POST",
        route + "/readings",
        {"expected_version": version, "variant_id": 5, "text": "ཚོད་"},
        identity="agent-cli",
    )
    assert api(client, "GET", route + "/text")["variants"][4]["readings"][2]["added"]["actor"] == "agent"

    # Keep the base elsewhere and confirm the review: a reading added since voids it, so it is reviewed again.
    for action in ("accept", "accept"):
        view = step(client, services, route, view, action)
    assert view["stage"] == "handoff" and view["review"]
    view = api(
        client,
        "POST",
        route + "/readings",
        {"expected_version": view["entity_version"], "variant_id": 2, "text": "ཀ་"},
    )
    assert (view["stage"], view["review"]) == ("review", None)
    for action in ("accept", "run"):
        view = step(client, services, route, view, action)
    source_id = view["result"]["text_version_id"]
    with services.workspace.repo.connection() as db:
        source = services.workspace.version(db, source_id)
        assert source.source_text == edition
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
    translation_id = view["result"]["translation_edition_ids"][0]
    evidence = api(client, "GET", f"/editions/{translation_id}/segments/1/source-evidence")
    frozen = evidence["variants"][2]
    assert frozen["site"] == added["site"] and frozen["decision"]["reading"] == 1
    assert frozen["readings"][1]["added"]["actor"] == "local-user"
    assert source.source_text[frozen["passage_start"] : frozen["passage_end"]] == "པདྨ་ཀ་"
    assert [site["decision"]["reading"] for site in evidence["variants"]] == [0, 0, 1, 1, 0]


def test_a_faithful_edition_takes_no_reading_of_ones_own(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    client = TestClient(app, base_url="http://localhost")
    view = api(client, "POST", "/golden-editions", payload([]) | {"strategy": "faithful"})
    route = "/golden-editions/" + view["preparation_id"]
    for action in ("run", "run", "accept", "run"):
        view = step(client, app.state.services, route, view, action)
    assert refused(
        client,
        "POST",
        route + "/readings",
        {"expected_version": view["entity_version"], "variant_id": 1, "text": "ཝཱ་"},
    ) == (422, "WITNESS_READING")


def test_agreed_words_are_placed_in_each_witness_from_the_variant_before_them():
    base, other = WitnessText.from_text("shechen", BASE), WitnessText.from_text("beijing", OTHER)
    variants = collate(base, [other])
    for words in ("དང་པོ་", "བཛྲ། ", "པཾ་ཀ་ར། ", "ཀྱི་སེང་གེ།"):
        lo = BASE.index(words)
        first = next(index for index, start in enumerate(base.offsets) if start == lo)
        last = next(index for index, start in enumerate(base.offsets) if start >= lo + len(words))
        found = agreed_attestations(base, [other], variants, first, last, base.offsets[last])
        assert [a["witness_id"] for a in found] == ["shechen", "beijing"]
        assert [a["text"] for a in found] == [words, words]
        assert OTHER[found[1]["start"] : found[1]["end"]] == words


def test_a_variant_added_during_review_returns_the_edition_to_choosing(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    client = TestClient(app, base_url="http://localhost")
    services = app.state.services
    view = api(client, "POST", "/golden-editions", payload([]))
    route = "/golden-editions/" + view["preparation_id"]
    for action in ("run", "run", "accept", "run", "accept"):
        view = step(client, services, route, view, action)
    assert (view["stage"], view["decision_count"]) == ("review", 4)
    start = BASE.index("ཀ་ར")
    view = api(
        client,
        "POST",
        route + "/readings",
        {"expected_version": view["entity_version"], "start": start, "end": start + 1, "text": "ཀཱ་"},
    )
    assert (view["stage"], view["variant_count"], view["decision_count"]) == ("choose", 5, 4)
    view = api(
        client,
        "PUT",
        route + "/reading",
        {"expected_version": view["entity_version"], "variant_id": 3, "reading": 1, "reason": "The metre."},
    )
    for action in ("accept", "accept"):
        view = step(client, services, route, view, action)
    assert (view["stage"], view["decision_count"]) == ("handoff", 5)


def test_clearing_a_choice_in_review_or_handoff_returns_the_edition_to_choosing(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    client = TestClient(app, base_url="http://localhost")
    services = app.state.services
    view = api(client, "POST", "/golden-editions", payload([]))
    route = "/golden-editions/" + view["preparation_id"]
    for action in ("run", "run", "accept", "run", "accept"):
        view = step(client, services, route, view, action)

    def clear(view, variant_id):
        body = {"expected_version": view["entity_version"], "variant_id": variant_id}
        return api(client, "POST", route + "/reading/clear", body)

    assert (view["stage"], view["decision_count"]) == ("review", 4)
    view = clear(view, 2)
    assert (view["stage"], view["state"], view["decision_count"]) == ("choose", "paused", 3)
    assert api(client, "GET", route + "/variant")["variant"]["variant_id"] == 2
    # Confirming the choices keeps the base at the open variant, and the edition goes to review again.
    view = step(client, services, route, view, "accept")
    assert (view["stage"], view["decision_count"], view["review"]) == ("review", 4, None)
    view = step(client, services, route, view, "accept")
    assert view["stage"] == "handoff" and view["review"]["actor"] == "local-user"
    # A handed-off edition is no longer reviewed once a choice is cleared: it is chosen again first.
    view = clear(view, 4)
    assert (view["stage"], view["state"], view["decision_count"], view["review"]) == (
        "choose",
        "paused",
        3,
        None,
    )


def test_a_review_that_meets_a_variant_without_a_choice_returns_the_edition_to_choosing(
    tmp_path, monkeypatch
):
    app = create_app(tmp_path, enable_workers=False)
    client = TestClient(app, base_url="http://localhost")
    services = app.state.services
    calls = []

    def execute(_worker, _draft, role, _instructions, context, _output):
        calls.append(role)
        with services.workspace.repo.transaction() as db:
            ref = services.workspace.repo.artifact(db, {"role": role, "sequence": len(calls)})
        if role == "choose":
            kept = [{"variant_id": v["variant_id"], "reading": 0, "reason": ""} for v in context["variants"]]
            return Choices(choices=kept), ref
        return ReviewedBatch(issues=[]), ref

    monkeypatch.setattr(services.golden, "_model", execute)
    view = api(client, "POST", "/golden-editions", payload([]))
    route = "/golden-editions/" + view["preparation_id"]
    for action in ("run", "run", "accept", "run", "accept"):
        view = step(client, services, route, view, action)
    # An edition left in review with a variant that has no choice, as clearing one there once left it.
    repo = services.workspace.repo
    with repo.transaction() as db:
        draft, version = repo.entity(db, view["preparation_id"], kind="golden_preparation")
        del draft["decisions"]["2"]
        services.golden._save(db, draft, version)
    view = api(client, "GET", route)
    assert (view["stage"], view["decision_count"]) == ("review", 3)
    confirm = {"expected_version": view["entity_version"], "action": "accept"}
    assert refused(client, "POST", route + "/control", confirm) == (422, "SOURCE_REVIEW_REQUIRED")
    # The independent review goes back to choosing rather than stall; it reviews nothing yet.
    view = step(client, services, route, view, "run")
    assert (view["stage"], view["state"], view["error"], calls) == ("choose", "paused", None, [])
    # Where choosing runs by itself too, the reading agent takes the open variant, then the review follows.
    configure = {
        "expected_version": view["entity_version"],
        "action": "configure",
        "automatic": ["choose", "review"],
    }
    view = api(client, "POST", route + "/control", configure)
    with repo.transaction() as db:
        draft, version = repo.entity(db, view["preparation_id"], kind="golden_preparation")
        del draft["decisions"]["3"]
        draft["stage"] = "review"
        services.golden._save(db, draft, version)
    view = step(client, services, route, api(client, "GET", route), "run")
    assert (view["stage"], view["state"], calls) == ("choose", "queued", [])
    assert services.pipeline.run_next() and services.pipeline.run_next()
    view = api(client, "GET", route)
    assert (view["stage"], view["state"], view["decision_count"]) == ("handoff", "paused", 4)
    assert view["review"]["actor"] == "agent" and calls == ["choose", "review"]


def test_an_emendation_is_recorded_in_one_step_and_leaves_the_variants_numbers_alone(tmp_path):
    app = create_app(tmp_path, enable_workers=False)
    client = TestClient(app, base_url="http://localhost")
    body = payload([])
    body["witnesses"][0]["text"] = "ཀ་ཁ་ག་ང་ཅ་ཆ་ཇ་ཉ།"
    body["witnesses"][1]["text"] = "ཀ་ཁ་ག་ད་ཅ་ཆ་ཇ་ཏ།"
    view = api(client, "POST", "/golden-editions", body, "emend")
    route = "/golden-editions/" + view["preparation_id"]
    for action in ("run", "run", "accept", "run"):
        view = step(client, app.state.services, route, view, action)
    labels = lambda: [(v["label"], v["variant_id"]) for v in api(client, "GET", route + "/text")["variants"]]  # noqa: E731
    assert labels() == [("1", 1), ("2", 2)]

    # An edit where the witnesses agree: what it changes widens to the whole syllable; it is recorded at once.
    edit = {"expected_version": view["entity_version"], "start": 2, "end": 3, "text": "ཁྱ", "exact": True}
    edit["record"] = True
    view = api(client, "POST", route + "/readings", edit | {"reason": "Spelling"})
    assert view["added"]["label"] == "E1" and view["emendation_count"] == 1
    assert labels() == [("E1", 1), ("1", 2), ("2", 3)]
    assert api(client, "GET", route + "/text")["text"].startswith("ཀ་ཁྱ་ག་")
    # Readers find a variant by the name they know it by, wherever emendations have moved its place.
    assert [
        v["variant_id"] for v in api(client, "GET", route + "/text?label=2")["variants"] if v["label"] == "2"
    ] == [3]
    site = api(client, "GET", route + "/variant?label=e1")["variant"]
    assert (site["label"], site["reading"], site["decision"]["reason"]) == ("E1", 1, "Spelling")
    assert site["readings"][1]["added"]["mine"] is True and "added" not in site["readings"][0]
    reading_id = site["readings"][1]["added"]["reading_id"]

    # Its maker changes the words; the choice follows them, with the reason it had.
    change = {"expected_version": view["entity_version"], "reading_id": reading_id, "text": "ཁྱུ་"}
    view = api(client, "POST", route + "/readings/change", change)
    assert api(client, "GET", route + "/text")["text"].startswith("ཀ་ཁྱུ་ག་")
    site = api(client, "GET", route + "/variant?label=E1")["variant"]
    assert (site["reading"], site["decision"]["reason"]) == (1, "Spelling")
    # No one else may change or remove it: an agent adds a reading of its own instead.
    other = client.post(
        "/api" + route + "/readings/remove",
        json={"expected_version": view["entity_version"], "reading_id": reading_id},
        headers={"x-kanava-client": "agent-cli", "x-operation-id": uuid4().hex},
    )
    assert other.status_code == 403 and other.json()["code"] == "READING_NOT_YOURS"
    assert (
        api(client, "GET", route + "/variant?label=E1", identity="agent-cli")["variant"]["readings"][1][
            "added"
        ]["mine"]
        is False
    )

    # Removed, the emendation is gone and the witnesses' words are back; its number is not given again.
    view = api(
        client,
        "POST",
        route + "/readings/remove",
        {"expected_version": view["entity_version"], "reading_id": reading_id},
    )
    assert view["emendation_count"] == 0 and labels() == [("1", 1), ("2", 2)]
    assert api(client, "GET", route + "/text")["text"].startswith("ཀ་ཁ་ག་")
    view = api(client, "POST", route + "/readings", edit | {"expected_version": view["entity_version"]})
    assert view["added"]["label"] == "E2" and view["stage"] == "choose"

    # An insertion where a syllable begins takes that syllable in; one after a syllable's letters (a vowel
    # sign) and a change in the marks between syllables take in the syllable before.
    words = api(client, "GET", route + "/text")["text"]
    at = words.index("ཅ་")
    insert = {"expected_version": view["entity_version"], "start": at, "end": at, "text": "ཙ་"}
    insert["record"] = insert["exact"] = True
    view = api(client, "POST", route + "/readings", insert)
    assert api(client, "GET", route + "/text")["text"].startswith("ཀ་ཁྱ་ག་ང་ཙ་ཅ་ཆ་")
    site = api(client, "GET", route + "/variant?label=E3")["variant"]
    assert [reading["text"] for reading in site["readings"]] == ["ཅ་", "ཙ་ཅ་"]
    at = api(client, "GET", route + "/text")["text"].index("་ཇ")
    vowel = {"expected_version": view["entity_version"], "start": at, "end": at, "text": "ོ", "exact": True}
    vowel["record"] = True
    view = api(client, "POST", route + "/readings", vowel)
    site = api(client, "GET", route + "/variant?label=E4")["variant"]
    assert [reading["text"] for reading in site["readings"]] == ["ཆ་", "ཆོ་"]
    text = api(client, "GET", route + "/text")["text"]
    at = text.index("ཇ་") + 1
    mark = {"expected_version": view["entity_version"], "start": at, "end": at + 1, "text": "། "}
    mark["record"] = mark["exact"] = True
    view = api(client, "POST", route + "/readings", mark)
    assert api(client, "GET", route + "/text")["text"].endswith("ཆོ་ཇ། ཉ།")
    labels_now = [v["label"] for v in api(client, "GET", route + "/text")["variants"]]
    assert labels_now == ["E2", "1", "E3", "E4", "E5", "2"]

    # At a variant, one's own reading recorded at once and then removed leaves the variant open again.
    place = api(client, "GET", route + "/variant?label=2")["variant"]["variant_id"]
    at = {"expected_version": view["entity_version"], "variant_id": place, "text": "ཉའོ།", "record": True}
    view = api(client, "POST", route + "/readings", at)
    site = api(client, "GET", route + "/variant?label=2")["variant"]
    assert site["reading"] == 2 and site["decision"]["reading"] == 2
    gone = {
        "expected_version": view["entity_version"],
        "reading_id": site["readings"][2]["added"]["reading_id"],
    }
    view = api(client, "POST", route + "/readings/remove", gone)
    site = api(client, "GET", route + "/variant?label=2")["variant"]
    assert site["decision"] is None and len(site["readings"]) == 2 and view["stage"] == "choose"
