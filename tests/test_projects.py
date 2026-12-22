import pytest

from kanava.contracts import ProjectCreate, SourceEdition
from kanava.errors import KanavaError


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


def test_legacy_readable_retry_keeps_matching_and_rejects_changed_input(work):
    _, projects, *_ = work
    request = ProjectCreate(text="བོད་", word_matching=True)
    assert request.model_dump()["word_matching"] is True
    original = projects.create(request, "legacy")
    # Older clients omitted the switch and their receipts omitted true.
    assert projects.create(ProjectCreate(text=request.text), "legacy") == original
    for changed in (ProjectCreate(text="ཆོས།"), ProjectCreate(text=request.text, word_matching=False)):
        with pytest.raises(KanavaError) as error:
            projects.create(changed, "legacy")
        assert error.value.code == "IDEMPOTENCY_CONFLICT"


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
