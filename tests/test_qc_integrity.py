"""Adversarial QC cases: exact anchors, pinned bibliography and input boundaries."""

import pytest
from test_completion_workflows import project  # noqa: F401

from kanava.completion_contracts import BibliographySave
from kanava.contracts import AnnotationInput, AnnotationSave, DraftSave, PublicationRequest, Reference
from kanava.errors import KanavaError
from kanava.publication_content import note_text


def test_target_annotation_rejects_invented_base_revision(project):  # noqa: F811
    s, p, pid, eid = project
    s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id='qc-draft',
            client_id='qc',
            expected_sequence=0,
            expected_parent_revision=1,
            text='Exact draft text.',
        ),
    )
    annotation = AnnotationInput(
        type='editorial',
        body='Retained note',
        anchor_side='target',
        text_version_id=p['source_edition']['active_text_version_id'],
        segment_id=1,
        translation_edition_id=eid,
        draft_sequence=1,
        revision=999,
        start=0,
        end=5,
        anchor_text='Exact',
    )
    with pytest.raises(KanavaError) as error:
        s.annotations.save(
            pid, 'qc-note', AnnotationSave(operation_id='qc-note', expected_revision=0, annotation=annotation)
        )
    assert error.value.code == 'TARGET_MISMATCH'


def test_publication_includes_exact_pinned_bibliography_not_newer_revision(project):  # noqa: F811
    s, p, pid, eid = project
    s.editorial.save_reference(
        pid,
        'qc-ref',
        BibliographySave(
            operation_id='qc-ref-1',
            expected_version=0,
            reference=Reference(
                title='Original bibliography title',
                author='Original author',
                locator='folio 12',
                passage='Retained quoted passage.',
            ),
        ),
    )
    s.annotations.save(
        pid,
        'qc-note',
        AnnotationSave(
            operation_id='qc-note',
            expected_revision=0,
            annotation=AnnotationInput(type='research', body='A referenced note.', reference_ids=['qc-ref']),
        ),
    )
    s.editorial.save_reference(
        pid,
        'qc-ref',
        BibliographySave(
            operation_id='qc-ref-2',
            expected_version=1,
            reference=Reference(title='Newer bibliography title', passage='Changed quotation.'),
        ),
    )
    document = s.publications.capture(
        pid,
        PublicationRequest(
            source_edition_id=p['source_edition']['source_edition_id'],
            translation_edition_id=eid,
            layout='target_source',
            mode='draft',
            annotation_types=['research'],
        ),
        'qc-publication',
    )
    rendered = note_text(document.annotations[0])
    assert 'Original bibliography title' in rendered
    assert 'Original author' in rendered and 'folio 12' in rendered
    assert 'Retained quoted passage.' in rendered
    assert 'Newer bibliography title' not in rendered and 'Changed quotation.' not in rendered


@pytest.mark.parametrize('query', ['\x00', 'abc\x00def'])
def test_memory_rejects_nul_without_sql_errors(project, query):  # noqa: F811
    s, _, _, _ = project
    with pytest.raises(KanavaError) as error:
        s.memory.search(query)
    assert error.value.code == 'SCHEMA_INVALID'


def test_isolated_surrogate_note_is_rejected_without_partial_persistence(project):  # noqa: F811
    s, _, pid, _ = project
    r = s.workspace.repo
    with r.connection() as db:
        before = [
            db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            for table in ('records', 'artifacts', 'entities', 'events')
        ]
    with pytest.raises(KanavaError) as error:
        s.annotations.save(
            pid,
            'invalid-unicode',
            AnnotationSave(
                operation_id='bad-note',
                expected_revision=0,
                annotation=AnnotationInput(type='editorial', body='bad \ud800 text'),
            ),
        )
    assert error.value.code == 'SOURCE_INVALID_UTF8'
    with r.connection() as db:
        after = [
            db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            for table in ('records', 'artifacts', 'entities', 'events')
        ]
    assert after == before


def test_bibliography_exports_and_restore_retain_quoted_source(project, tmp_path):  # noqa: F811
    import io

    from docx import Document
    from pypdf import PdfReader
    from test_backups import completed, upload

    from kanava.api import Services
    from kanava.contracts import PublicationDocument, PublicationRender

    s, p, pid, eid = project
    s.editorial.save_reference(
        pid,
        'export-ref',
        BibliographySave(
            operation_id='export-ref',
            expected_version=0,
            reference=Reference(
                title='Pinned bibliography',
                author='QC author',
                locator='folio 12',
                passage='Exact retained quotation.',
            ),
        ),
    )
    s.annotations.save(
        pid,
        'export-note',
        AnnotationSave(
            operation_id='export-note',
            expected_revision=0,
            annotation=AnnotationInput(
                type='research', body='Referenced note.', reference_ids=['export-ref']
            ),
        ),
    )
    document = s.publications.capture(
        pid,
        PublicationRequest(
            source_edition_id=p['source_edition']['source_edition_id'],
            translation_edition_id=eid,
            layout='target_source',
            annotation_types=['research'],
            mode='draft',
        ),
        'export-doc',
    )
    snapshot = s.publications.render(
        pid,
        PublicationRender(
            document_id=document.document_id, formats=['html', 'docx', 'pdf', 'text', 'markdown']
        ),
        'export-snapshot',
    )
    for fmt in ['html', 'docx', 'pdf', 'text', 'markdown']:
        _, data = s.publications.output(snapshot.publication_id, fmt)
        text = (
            '\n'.join(p.text for p in Document(io.BytesIO(data)).paragraphs)
            if fmt == 'docx'
            else '\n'.join(p.extract_text() for p in PdfReader(io.BytesIO(data)).pages)
            if fmt == 'pdf'
            else data.decode()
        )
        for expected in ['Pinned bibliography', 'QC author', 'folio 12', 'Exact retained quotation.']:
            needle = expected.replace('.', r'\.') if fmt == 'markdown' else expected
            assert needle in text, (fmt, expected)
    archive = completed(s.backups, s.backups.enqueue('qc-bibliography-backup'))
    destination = tmp_path / 'qc-restored'
    completed(
        s.backups,
        s.backups.enqueue(
            'qc-bibliography-restore',
            upload_id=upload(s.backups, archive['archive_path']),
            destination=str(destination),
        ),
    )
    restored = Services(destination)
    with restored.workspace.repo.connection() as db:
        assert (
            restored.workspace.repo.load(db, document.document_id, PublicationDocument).model_dump()
            == document.model_dump()
        )


def test_note_type_change_cannot_orphan_existing_replies(project):  # noqa: F811
    s, _, pid, _ = project
    parent = AnnotationInput(type='research', body='Original parent')
    s.annotations.save(
        pid, 'parent', AnnotationSave(operation_id='parent', expected_revision=0, annotation=parent)
    )
    s.annotations.save(
        pid,
        'reply',
        AnnotationSave(
            operation_id='reply',
            expected_revision=0,
            annotation=AnnotationInput(type='research', body='Existing reply', parent_annotation_id='parent'),
        ),
    )
    with pytest.raises(KanavaError) as error:
        s.annotations.save(
            pid,
            'parent',
            AnnotationSave(
                operation_id='reclassify',
                expected_revision=1,
                annotation=parent.model_copy(update={'type': 'editorial'}),
            ),
        )
    assert error.value.code == 'ANNOTATION_TYPE_CONFLICT'
    assert s.editorial.note(pid, 'parent')['type'] == 'research'
    assert s.editorial.note(pid, 'reply')['type'] == 'research'
