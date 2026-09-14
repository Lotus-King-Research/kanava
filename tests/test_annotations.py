import pytest
from conftest import response_for, retain_execution

from kanava.annotations import Annotations
from kanava.contracts import AnnotationInput, AnnotationSave, DraftSave, Variant
from kanava.editing import Editor
from kanava.errors import KanavaError


def test_target_note_becomes_unresolved_after_edit_and_history_is_retained(work, segmented):
    w, _, p, t = work
    editor, notes = Editor(w, p, t), Annotations(w)
    edition_id = segmented["editions"][0]["translation_edition_id"]
    project_id = segmented["project"]["project_id"]
    req = t.prepare([edition_id], 1, "req")
    resp = response_for(req)
    t.commit(req.request_id, retain_execution(w, req, resp), resp)
    note = AnnotationInput(type="editorial", body="Check this rendering.", anchor_side="target", text_version_id=req.text_version_id,
                           segment_id=1, translation_edition_id=edition_id, revision=1, start=0, end=7, anchor_text="Tibetan")
    notes.save(project_id, "note1", AnnotationSave(operation_id="n1", expected_revision=0, annotation=note))
    editor.save(edition_id, 1, DraftSave(client_id="test", operation_id="edit", expected_sequence=0, expected_parent_revision=1, text="Different text."))
    assert notes.list(project_id)[0]["anchor_status"] == "unresolved"
    note.body = "Recheck terminology."
    notes.save(project_id, "note1", AnnotationSave(operation_id="n2", expected_revision=1, annotation=note))
    with w.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM records WHERE kind='annotation'").fetchone()[0] == 2


def test_pedurma_retains_witness_and_raw_apparatus_and_rejects_wrong_range(work, segmented):
    w, *_ = work
    project_id = segmented["project"]["project_id"]
    version = segmented["source_edition"]["active_text_version_id"]
    notes = Annotations(w)
    annotation = AnnotationInput(type="pedurma", body="Variant reading", text_version_id=version, segment_id=1,
                                 start=0, end=4, anchor_text="བོད་", lemma="བོད་", original_marker="①", raw_apparatus="D: བོད་ཡིག",
                                 variants=[Variant(witness="D", reading="བོད་ཡིག", locator="12a")])
    saved = notes.save(project_id, "apparatus1", AnnotationSave(operation_id="a1", expected_revision=0, annotation=annotation))
    assert saved["raw_apparatus"] == "D: བོད་ཡིག"
    annotation.start = 1
    with pytest.raises(KanavaError):
        notes.save(project_id, "apparatus2", AnnotationSave(operation_id="a2", expected_revision=0, annotation=annotation))
