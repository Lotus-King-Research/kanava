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
    note = AnnotationInput(
        type="editorial",
        body="Check this rendering.",
        anchor_side="target",
        text_version_id=req.text_version_id,
        segment_id=1,
        translation_edition_id=edition_id,
        revision=1,
        start=0,
        end=7,
        anchor_text="Tibetan",
    )
    notes.save(project_id, "note1", AnnotationSave(operation_id="n1", expected_revision=0, annotation=note))
    editor.save(
        edition_id,
        1,
        DraftSave(
            client_id="test",
            operation_id="edit",
            expected_sequence=0,
            expected_parent_revision=1,
            text="Different text.",
        ),
    )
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
    annotation = AnnotationInput(
        type="pedurma",
        body="Variant reading",
        text_version_id=version,
        segment_id=1,
        start=0,
        end=4,
        anchor_text="བོད་",
        lemma="བོད་",
        original_marker="①",
        raw_apparatus="D: བོད་ཡིག",
        variants=[Variant(witness="D", reading="བོད་ཡིག", locator="12a")],
    )
    saved = notes.save(
        project_id,
        "apparatus1",
        AnnotationSave(operation_id="a1", expected_revision=0, annotation=annotation),
    )
    assert saved["raw_apparatus"] == "D: བོད་ཡིག"
    annotation.start = 1
    with pytest.raises(KanavaError):
        notes.save(
            project_id,
            "apparatus2",
            AnnotationSave(operation_id="a2", expected_revision=0, annotation=annotation),
        )


@pytest.fixture
def joined(tmp_path):
    """A note on passages 1 and 2 of a three-passage source, then a source checkpoint that joins 1 and 2."""
    from kanava.api import Services
    from kanava.contracts import (
        ProjectCreate,
        SegmentProposal,
        SourceDraftAction,
        SourceDraftOpen,
        SourceDraftSave,
    )

    s = Services(tmp_path / 'library')
    texts = ['བོད་ ཡིག།', 'ཆོས།', 'སངས་རྒྱས།']
    project = s.projects.create(ProjectCreate(title='Joined', text='\n\n'.join(texts)), 'joined-import')
    pid, source = project['project']['project_id'], project['source_edition']
    with s.workspace.repo.transaction() as db:
        provenance = s.workspace.repo.artifact(db, {'schema_version': 1, 'actor': 'test fixture'})
    s.projects.segment(
        source['active_text_version_id'],
        [
            SegmentProposal(
                text=text,
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
            for text in texts
        ],
        provenance,
    )
    note = AnnotationInput(
        type='research',
        body='One reading spans both lines.',
        text_version_id=source['active_text_version_id'],
        segment_id=1,
        additional_segments=[2],
    )
    s.annotations.save(
        pid, 'annotation_both', AnnotationSave(operation_id='note-both', expected_revision=0, annotation=note)
    )
    draft = s.source_editing.open(
        source['source_edition_id'],
        SourceDraftOpen(operation_id='join-open', base_text_version_id=source['active_text_version_id']),
    )
    draft = s.source_editing.save(
        draft['source_draft_id'],
        SourceDraftSave(
            operation_id='join-save',
            client_id='one',
            expected_revision=draft['entity_version'],
            join_after=[1],
            reason='One syntactic unit',
        ),
    )
    finished = s.source_editing.finish(
        draft['source_draft_id'],
        SourceDraftAction(operation_id='join-finish', expected_revision=draft['entity_version']),
    )
    return s, pid, finished['source_edition']['active_text_version_id']


def test_reattaching_after_a_join_applies_the_requested_passages(joined):
    """An explicit list of other passages replaces the old one (#121)."""
    from kanava.completion_contracts import AnnotationReattach

    s, pid, version = joined
    anchor = AnnotationInput(
        type='research',
        body='One reading spans both lines.',
        text_version_id=version,
        segment_id=1,
        additional_segments=[],
    )
    moved = s.editorial.reattach(
        pid,
        'annotation_both',
        AnnotationReattach(
            operation_id='reattach-joined',
            expected_revision=1,
            anchor=anchor,
            reason='Passages 1 and 2 are now one passage.',
        ),
    )
    assert (moved['text_version_id'], moved['segment_id'], moved.get('additional_segments', [])) == (
        version,
        1,
        [],
    )
    # Passage 2 of the new version is the old third line, so it is attached only when asked for.
    again = s.editorial.reattach(
        pid,
        'annotation_both',
        AnnotationReattach(
            operation_id='reattach-third',
            expected_revision=2,
            anchor=anchor.model_copy(update={'additional_segments': [2]}),
            reason='Also the next line.',
        ),
    )
    assert again['additional_segments'] == [2]
    with pytest.raises(KanavaError) as missing:
        s.editorial.reattach(
            pid,
            'annotation_both',
            AnnotationReattach(
                operation_id='reattach-missing',
                expected_revision=3,
                anchor=anchor.model_copy(update={'additional_segments': [5]}),
                reason='No such passage.',
            ),
        )
    assert (missing.value.code, missing.value.status) == ('PASSAGE_NOT_FOUND', 404)


def test_moving_a_note_never_carries_its_other_passage_numbers_into_another_source(joined):
    """Passage numbers belong to one source version; an update that omits them may keep them only there."""
    from kanava.completion_contracts import AnnotationReattach

    s, pid, version = joined
    old = s.annotations.list(pid)[0]
    moved = AnnotationInput(
        type='research',
        body='One reading spans both lines.',
        text_version_id=version,
        segment_id=1,
        reattachment_reason='Passages 1 and 2 are now one passage.',
    )
    for attempt in (
        lambda: s.annotations.save(
            pid,
            'annotation_both',
            AnnotationSave(operation_id='generic-move', expected_revision=1, annotation=moved),
        ),
        lambda: s.editorial.reattach(
            pid,
            'annotation_both',
            AnnotationReattach(
                operation_id='reattach-omitted',
                expected_revision=1,
                anchor=moved,
                reason='Passages 1 and 2 are now one passage.',
            ),
        ),
    ):
        with pytest.raises(KanavaError) as refused:
            attempt()
        assert refused.value.code == 'ANNOTATION_ANCHOR_UNRESOLVED'
    assert s.annotations.list(pid)[0]['additional_segments'] == old['additional_segments'] == [2]
    # Within its own source version an edit that omits them keeps them.
    kept = s.annotations.save(
        pid,
        'annotation_both',
        AnnotationSave(
            operation_id='generic-body',
            expected_revision=1,
            annotation=AnnotationInput(
                type='research',
                body='Both lines, one reading.',
                text_version_id=old['text_version_id'],
                segment_id=1,
            ),
        ),
    )
    assert kept['additional_segments'] == [2]


def test_a_reused_request_never_carries_inherited_passages_into_another_source(joined):
    """Inheriting the other passages fills in the saved note, not the caller's request (#213)."""
    s, pid, version = joined
    old = s.annotations.list(pid)[0]
    request = AnnotationInput(
        type='research', body='Both lines, one reading.', text_version_id=old['text_version_id'], segment_id=1
    )
    assert s.annotations.save(
        pid,
        'annotation_both',
        AnnotationSave(operation_id='reuse-edit', expected_revision=1, annotation=request),
    )['additional_segments'] == [2]
    assert 'additional_segments' not in request.model_fields_set
    request.text_version_id, request.reattachment_reason = version, 'Passages 1 and 2 are now one passage.'
    with pytest.raises(KanavaError) as refused:
        s.annotations.save(
            pid,
            'annotation_both',
            AnnotationSave(operation_id='reuse-move', expected_revision=2, annotation=request),
        )
    assert refused.value.code == 'ANNOTATION_ANCHOR_UNRESOLVED'


def test_an_explicit_clear_is_a_different_operation_from_keeping_the_passages(joined):
    from kanava.completion_contracts import AnnotationReattach

    s, pid, _ = joined
    old = s.annotations.list(pid)[0]
    keep = AnnotationInput(
        type='research', body='Both lines.', text_version_id=old['text_version_id'], segment_id=1
    )
    kept = s.annotations.save(
        pid,
        'annotation_both',
        AnnotationSave(operation_id='same-operation', expected_revision=1, annotation=keep),
    )
    assert kept['additional_segments'] == [2]
    clear = keep.model_copy(update={'additional_segments': []})
    with pytest.raises(KanavaError) as conflict:
        s.annotations.save(
            pid,
            'annotation_both',
            AnnotationSave(operation_id='same-operation', expected_revision=1, annotation=clear),
        )
    assert conflict.value.code == 'IDEMPOTENCY_CONFLICT'
    anchor = AnnotationInput(
        type='research', body='Both lines.', text_version_id=old['text_version_id'], segment_id=1
    )
    s.editorial.reattach(
        pid,
        'annotation_both',
        AnnotationReattach(
            operation_id='same-reattach', expected_revision=2, anchor=anchor, reason='Keep both lines.'
        ),
    )
    with pytest.raises(KanavaError) as conflict:
        s.editorial.reattach(
            pid,
            'annotation_both',
            AnnotationReattach(
                operation_id='same-reattach',
                expected_revision=2,
                anchor=anchor.model_copy(update={'additional_segments': []}),
                reason='Keep both lines.',
            ),
        )
    assert conflict.value.code == 'IDEMPOTENCY_CONFLICT'


def test_a_retried_clear_recorded_before_clears_were_named_returns_its_receipt(joined, monkeypatch):
    (
        """An operation applied before its explicit clear entered the fingerprint is retried to its """
        "receipt (#227); a clear\n"
        "still never takes the receipt of a keep (#224)."
    )
    from kanava import annotations
    from kanava.completion_contracts import AnnotationReattach

    s, pid, _ = joined
    old = s.annotations.list(pid)[0]
    clear = AnnotationInput(
        type='research',
        body='Both lines.',
        text_version_id=old['text_version_id'],
        segment_id=1,
        additional_segments=[],
    )
    with monkeypatch.context() as earlier:  # as the version before #224 recorded it
        earlier.setattr(annotations, 'attachment_fingerprint', lambda payload, annotation: payload)
        moved = s.editorial.reattach(
            pid,
            'annotation_both',
            AnnotationReattach(
                operation_id='reattached-before', expected_revision=1, anchor=clear, reason='One line only.'
            ),
        )
        cleared = s.annotations.save(
            pid,
            'annotation_both',
            AnnotationSave(operation_id='cleared-before', expected_revision=2, annotation=clear),
        )
    # Both were recorded before clears were named.
    monkeypatch.setattr(
        annotations, 'NAMED_SINCE', dict.fromkeys(annotations.NAMED_SINCE, '9999-01-01T00:00:00.000Z')
    )
    assert not moved.get('additional_segments') and not cleared.get('additional_segments')
    assert (
        s.editorial.reattach(
            pid,
            'annotation_both',
            AnnotationReattach(
                operation_id='reattached-before', expected_revision=1, anchor=clear, reason='One line only.'
            ),
        )
        == moved
    )
    assert (
        s.annotations.save(
            pid,
            'annotation_both',
            AnnotationSave(operation_id='cleared-before', expected_revision=2, annotation=clear),
        )
        == cleared
    )


def test_a_keep_recorded_today_never_answers_a_clear_that_reuses_its_id(joined):
    (
        """A save that omits its lists today has the same fingerprint an old clear had, but it was """
        "recorded after clears\n"
        "were named, so a clear reusing its ID conflicts instead of taking its empty receipt (#256)."
    )
    from kanava.contracts import Mark

    s, pid, _ = joined
    old = s.annotations.list(pid)[0]
    one = AnnotationInput(
        type='research',
        body='Both lines.',
        text_version_id=old['text_version_id'],
        segment_id=1,
        additional_segments=[],
        reattachment_reason='One line only.',
    )
    s.annotations.save(
        pid, 'annotation_both', AnnotationSave(operation_id='one-line', expected_revision=1, annotation=one)
    )
    keep = AnnotationInput(
        type='research', body='Both lines.', text_version_id=old['text_version_id'], segment_id=1
    )
    kept = s.annotations.save(
        pid,
        'annotation_both',
        AnnotationSave(operation_id='kept-today', expected_revision=2, annotation=keep),
    )
    assert not kept.get('additional_segments') and not kept.get('body_marks')
    # Since then the note gained another passage and marks.
    s.annotations.save(
        pid,
        'annotation_both',
        AnnotationSave(
            operation_id='both-again',
            expected_revision=3,
            annotation=keep.model_copy(
                update={
                    'additional_segments': [2],
                    'body_marks': [Mark(start=0, end=4, kind='italic')],
                    'reattachment_reason': 'Both lines again.',
                }
            ),
        ),
    )
    for field in ('additional_segments', 'body_marks'):
        with pytest.raises(KanavaError) as conflict:
            s.annotations.save(
                pid,
                'annotation_both',
                AnnotationSave(
                    operation_id='kept-today',
                    expected_revision=2,
                    annotation=keep.model_copy(update={field: []}),
                ),
            )
        assert conflict.value.code == 'IDEMPOTENCY_CONFLICT'
    now = s.annotations.list(pid)[0]
    assert now['additional_segments'] == [2] and now['body_marks']


def test_an_explicit_marks_clear_is_a_different_operation_from_keeping_the_marks(joined):
    """Omitted marks are kept while the body is unchanged; an explicit empty list clears them (#228)."""
    from kanava.contracts import Mark

    s, pid, _ = joined
    old = s.annotations.list(pid)[0]
    marked = AnnotationInput(
        type='research',
        body='Both lines.',
        text_version_id=old['text_version_id'],
        segment_id=1,
        body_marks=[Mark(start=0, end=4, kind='italic')],
    )
    s.annotations.save(
        pid, 'annotation_both', AnnotationSave(operation_id='marked', expected_revision=1, annotation=marked)
    )
    keep = AnnotationInput(
        type='research', body='Both lines.', text_version_id=old['text_version_id'], segment_id=1
    )
    kept = s.annotations.save(
        pid,
        'annotation_both',
        AnnotationSave(operation_id='marks-operation', expected_revision=2, annotation=keep),
    )
    assert kept['body_marks']
    with pytest.raises(KanavaError) as conflict:
        s.annotations.save(
            pid,
            'annotation_both',
            AnnotationSave(
                operation_id='marks-operation',
                expected_revision=2,
                annotation=keep.model_copy(update={'body_marks': []}),
            ),
        )
    assert conflict.value.code == 'IDEMPOTENCY_CONFLICT'
