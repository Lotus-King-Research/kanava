import json

import pytest

from kanava.contracts import EditionCreate, ProjectCreate, SourceEdition
from kanava.errors import KanavaError
from kanava.integrity import digest, json_bytes


def test_create_exact_retry_and_defaults(work):
    w, p, *_ = work
    request = ProjectCreate(text="\ufeffབོད་\r\n")
    first = p.create(request, "same")
    assert p.create(request, "same") == first
    assert "include_word_translation" not in first["project"]
    assert first["project"]["word_matching"] is False
    assert [(e["name"], e["target_language"]) for e in first["editions"]] == [("Translation", "en")]
    assert "purpose" not in first["editions"][0]
    with w.repo.connection() as db:
        version = w.version(db, first["source_edition"]["active_text_version_id"])
        assert version.source_text.encode() == request.text.encode()
        assert len(w.repo.entities(db, "project")) == 1
        assert len(w.repo.entities(db, "translation_edition")) == 1
        assert db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1


@pytest.mark.parametrize("recorded", [None, False])
def test_a_retry_replays_a_creation_recorded_with_or_without_the_word_matching_choice(work, recorded):
    w, projects, *_ = work
    request = ProjectCreate(text="བོད་")
    assert "word_matching" not in request.model_dump()
    original = projects.create(request, "retry")
    if recorded is not None:
        # A project made while the choice existed recorded it in its receipt when it was off.
        with w.repo.transaction() as db:
            triggers = db.execute(
                "SELECT name,sql FROM sqlite_master WHERE type='trigger' AND tbl_name='operations'"
            ).fetchall()
            for name, _ in triggers:
                db.execute(f"DROP TRIGGER {name}")
            db.execute(
                "UPDATE operations SET payload_hash=? WHERE idempotency_key='retry'",
                (digest(json_bytes({**request.model_dump(), "word_matching": recorded})),),
            )
            for _, sql in triggers:
                db.execute(sql)
    # A window or agent started before word links were removed still sends its choice; it is ignored.
    for again in (request, ProjectCreate(text=request.text, word_matching=False)):
        assert projects.create(again, "retry") == original
    with pytest.raises(KanavaError) as error:
        projects.create(ProjectCreate(text="ཆོས།"), "retry")
    assert error.value.code == "IDEMPOTENCY_CONFLICT"


def test_setup_choices_sent_from_before_one_translation_per_language_are_ignored(work):
    w, projects, *_ = work
    # A window or agent started earlier still says that it wants no Word translation.
    sent = ProjectCreate.model_validate_json(json.dumps({"text": "བོད་", "include_word_translation": False}))
    plain = ProjectCreate(text="བོད་")
    assert sent.model_dump() == plain.model_dump()
    created = projects.create(sent, "earlier-window")
    assert [e["name"] for e in created["editions"]] == ["Translation"]
    assert "include_word_translation" not in created["project"]
    assert projects.create(plain, "earlier-window") == created

    # It also still gives a new edition a purpose.
    first = created["editions"][0]
    body = {
        "name": "Second",
        "source_edition_id": first["source_edition_id"],
        "text_version_id": first["text_version_id"],
    }
    sent = EditionCreate.model_validate_json(json.dumps({**body, "purpose": "readable"}))
    assert sent.model_dump() == EditionCreate(**body).model_dump()
    added = projects.add_edition(created["project"]["project_id"], sent, "earlier-edition")
    assert "purpose" not in added["edition"]
    assert projects.add_edition(created["project"]["project_id"], sent, "earlier-edition") == added

    # An edition made while editions had a purpose recorded it, "custom" unless its request named another:
    # the same request again is the same edition, from a client that still sends the purpose or one that
    # never did.
    project_id = created["project"]["project_id"]
    plain = EditionCreate(**body)

    def record(purpose):
        with w.repo.transaction() as db:
            triggers = db.execute(
                "SELECT name,sql FROM sqlite_master WHERE type='trigger' AND tbl_name='operations'"
            ).fetchall()
            for name, _ in triggers:
                db.execute(f"DROP TRIGGER {name}")
            payload = {"project_id": project_id, "request": {**plain.model_dump(), "purpose": purpose}}
            db.execute(
                "UPDATE operations SET payload_hash=? WHERE idempotency_key='earlier-edition'",
                (digest(json_bytes(payload)),),
            )
            for _, sql in triggers:
                db.execute(sql)

    def asked(purpose=None):
        request = plain if purpose is None else plain.model_copy(update={"purpose": purpose})
        return projects.add_edition(project_id, request, "earlier-edition")

    record("readable")
    assert asked("readable") == added
    for different in (None, "custom"):
        with pytest.raises(KanavaError) as error:
            asked(different)
        assert error.value.code == "IDEMPOTENCY_CONFLICT"
    record("custom")
    assert asked() == added and asked("custom") == added
    with pytest.raises(KanavaError) as error:
        asked("readable")
    assert error.value.code == "IDEMPOTENCY_CONFLICT"
    with w.repo.connection() as db:
        assert len(w.repo.entities(db, "translation_edition")) == 2


def test_source_edit_derives_without_changing_original_or_editions(work, segmented):
    w, p, *_ = work
    original = segmented["source_edition"]
    result = p.derive_source(
        original["source_edition_id"], "བོད་ ཡིག་གསར།", "Corrected reading", "Correct transcription", 1, "edit1"
    )
    with w.repo.connection() as db:
        retained, revision = w.repo.entity(db, original["source_edition_id"], SourceEdition, "source_edition")
        assert revision == 1 and retained.model_dump() == original
        assert w.version(db, retained.active_text_version_id).source_text == "བོད་ ཡིག།\n\nཆོས།"
        assert len(w.repo.entities(db, "translation_edition")) == 4
        assert all(e["parent_edition_id"] for e in result["editions"])
        assert all(
            w.edition(db, e["translation_edition_id"]).text_version_id == original["active_text_version_id"]
            for e in segmented["editions"]
        )
        assert db.execute("SELECT count(*) FROM heads").fetchone()[0] == 0


def test_freeze_boundary_change_rejected(work, segmented):
    w, _, *_ = work
    version_id = segmented["source_edition"]["active_text_version_id"]
    with w.repo.transaction() as db:
        manifest, ref = w.manifest(db, version_id)
        assert w.freeze(db, manifest) == ref
        manifest.segments[0].initial_formatting = "h1"
        with pytest.raises(KanavaError) as exc:
            w.freeze(db, manifest)
        assert exc.value.code == "BOUNDARY_FROZEN"
