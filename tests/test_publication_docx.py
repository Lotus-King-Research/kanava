import io
import uuid
import zipfile
from pathlib import PurePosixPath

import docx
import pytest
from docx.oxml.ns import qn
from fontTools.ttLib import TTFont
from lxml import etree
from test_publications import capture
from test_publications import published as published

from kanava import publication_docx, publication_render
from kanava.backups import audit_database
from kanava.contracts import (
    AppearanceSave,
    DraftSave,
    EditionCreate,
    FormattingInput,
    Mark,
    PublicationRender,
)

NS = {
    'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
    'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
}


def exported(published, **changes):
    services, project, request = published
    doc = capture(
        published,
        translation_edition_id=None if changes.get('layout') == 'source' else request.translation_edition_id,
        **changes,
    )
    snapshot = services.publications.render(
        project['project']['project_id'],
        PublicationRender(document_id=doc.document_id, formats=['docx']),
        'word',
    )
    output, content = services.publications.output(snapshot.publication_id, 'docx')
    return doc, snapshot, output, content


@pytest.mark.parametrize(
    'layout', ['target', 'target_phonetics', 'target_phonetics_source', 'source', 'target_source']
)
def test_word_is_editable_and_preserves_exact_components_and_order(published, layout):
    original, snapshot, output, content = exported(published, layout=layout)
    assert output.byte_count == len(content) and output.media_type == publication_docx.MEDIA_TYPE
    word = docx.Document(io.BytesIO(content))
    paragraphs = [p.text for p in word.paragraphs]
    cursor = 0
    for unit in original.units:
        for _, text in publication_render.components(original, unit):
            index = paragraphs.index(text, cursor)
            assert index >= cursor
            cursor = index + 1
    assert word.core_properties.identifier == original.document_id
    word.paragraphs[-1].add_run(' Editable after export.')
    changed = io.BytesIO()
    word.save(changed)
    assert (
        docx.Document(io.BytesIO(changed.getvalue())).paragraphs[-1].text.endswith(' Editable after export.')
    )
    services, *_ = published
    assert services.publications.output(snapshot.publication_id, 'docx')[1] == content
    with services.workspace.repo.connection() as db:
        renderer = services.workspace.repo.document(db, snapshot.renderer_ref)
        assert {'docx_template', 'docx_adapter', 'shared_content'} <= renderer['implementation_refs'].keys()
    audit_database(services.workspace.repo.path)


def test_french_publication_tags_translation_source_and_phonetics_in_html_and_word(published):
    from bs4 import BeautifulSoup

    services, project, request = published
    pid = project['project']['project_id']
    edition = services.projects.add_edition(
        pid,
        EditionCreate(
            name='Français',
            language='fr',
            source_edition_id=request.source_edition_id,
            text_version_id=project['source_edition']['active_text_version_id'],
        ),
        'french-edition',
    )['edition']['translation_edition_id']
    services.editor.save(
        edition,
        1,
        DraftSave(
            client_id='writer',
            operation_id='french-draft',
            expected_sequence=0,
            expected_parent_revision=0,
            text='Un texte tibétain.',
        ),
    )
    document = capture(published, translation_edition_id=edition, layout='target_phonetics_source')
    snapshot = services.publications.render(
        pid, PublicationRender(document_id=document.document_id, formats=['html', 'docx']), 'export-french'
    )
    html = BeautifulSoup(services.publications.output(snapshot.publication_id, 'html')[1], 'html.parser')
    word = docx.Document(io.BytesIO(services.publications.output(snapshot.publication_id, 'docx')[1]))
    languages = {'target': 'fr', 'source': 'bo', 'phonetic': 'bo-Latn'}
    for role, text in publication_render.components(document, document.units[0]):
        assert html.select_one(f'#unit-1 .{role}')['lang'] == languages[role]
        paragraph = next(p for p in word.paragraphs if p.text == text)
        assert set(paragraph._p.xpath('.//w:lang/@w:val')) == {languages[role]}


def test_word_embeds_static_fonts_with_correct_obfuscation_and_native_weight_aliases(published):
    services, project, _ = published
    services.appearance.save(
        AppearanceSave(
            project_id=project['project']['project_id'],
            layer='publication',
            expected_version=0,
            data={'values': {'target-weight': 600, 'bo-weight': 300, 'phonetic-weight': 500}},
        )
    )
    _, _, _, content = exported(published, layout='target_phonetics_source')
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        table = etree.fromstring(archive.read('word/fontTable.xml'))
        relations = etree.fromstring(archive.read('word/_rels/fontTable.xml.rels'))
        targets = {r.get('Id'): 'word/' + r.get('Target') for r in relations}
        aliases = table.xpath('//w:font/@w:name', namespaces=NS)
        assert {'Kanava Lora W600', 'Kanava Lora W500', 'Kanava Noto Serif Tibetan W300'} <= set(aliases)
        for family in table:
            alias = family.get(qn('w:name'))
            for face in family:
                if not etree.QName(face).localname.startswith('embed'):
                    continue
                key = uuid.UUID(face.get(qn('w:fontKey')))
                raw = bytearray(archive.read(str(PurePosixPath(targets[face.get(qn('r:id'))]))))
                for index in range(32):
                    raw[index] ^= key.bytes[::-1][index % 16]
                font = TTFont(io.BytesIO(raw))
                assert 'fvar' not in font and font['name'].getDebugName(1) == alias
                assert not font['OS/2'].fsType & 2  # Embedding is permitted.
                assert 'SIL' in font['name'].getDebugName(13)
                assert ord('ཀ') in font.getBestCmap() or ord('A') in font.getBestCmap()
        body = etree.fromstring(archive.read('word/document.xml'))
        used = body.xpath('//w:rFonts/@w:ascii', namespaces=NS)
        assert set(used) <= set(aliases)
        assert 'Kanava Noto Serif Tibetan W600' in aliases  # Mixed-script fallback at target weight.


def test_word_sets_a_rubric_small_in_its_own_face_and_keeps_its_tibetan_upright(published):
    services, project, _ = published
    pid, version = project['project']['project_id'], project['source_edition']['active_text_version_id']
    services.editor.formatting(
        version,
        2,
        FormattingInput(
            operation_id='rubric',
            expected_revision=0,
            old_formatting='body',
            new_formatting='rubric',
            reason='An instruction, not recited.',
        ),
    )
    services.appearance.save(
        AppearanceSave(
            project_id=pid,
            layer='publication',
            expected_version=0,
            data={
                'values': {
                    'rubric-family': 'EB Garamond',
                    'rubric-weight': 500,
                    'rubric-scale': 0.8,
                    'rubric-emphasis': 0.5,
                    'background': '#ffffff',
                    'foreground': '#000000',
                    'target-size': 20,
                    'bo-size': 30,
                }
            },
        )
    )
    original, _, _, content = exported(published)
    assert [unit.formatting for unit in original.units] == ['body', 'rubric']
    word = docx.Document(io.BytesIO(content))

    def set_in(paragraph):
        return [
            (run.font.name, run.italic, run.font.size.pt, str(run.font.color.rgb)) for run in paragraph.runs
        ]

    recited, rubric = [p for p in word.paragraphs if p.text == 'Tibetan text.']
    (small_letters,) = [p for p in word.paragraphs if p.text == 'ཆོས།']
    assert set_in(recited) == [('Kanava Lora W400', False, 15, '000000')]
    assert set_in(rubric) == [('Kanava EB Garamond W500', True, 12, '808080')]
    assert set_in(small_letters) == [('Kanava Noto Serif Tibetan W400', False, 18, '808080')]
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        table = etree.fromstring(archive.read('word/fontTable.xml'))
        assert table.xpath('//w:font[@w:name="Kanava EB Garamond W500"]/w:embedItalic', namespaces=NS)


def test_word_page_geometry_and_marks_use_explicit_native_styles(published):
    services, project, request = published
    text = 'ā ī ū ś ṇ ཧཱུྃ།\nSecond line\tend'
    marks = [
        Mark(start=0, end=1, kind='bold'),
        Mark(start=2, end=3, kind='italic'),
        Mark(start=16, end=22, kind='link', href='https://example.org/reference'),
    ]
    services.editor.save(
        request.translation_edition_id,
        1,
        DraftSave(
            client_id='word',
            operation_id='marked',
            expected_sequence=0,
            expected_parent_revision=1,
            text=text,
            marks=marks,
        ),
    )
    services.appearance.save(
        AppearanceSave(
            project_id=project['project']['project_id'],
            layer='publication',
            expected_version=0,
            data={
                'values': {
                    'paper-width': 210,
                    'paper-height': 297,
                    'margin-left': 25,
                    'margin-right': 20,
                    'target-leading': 1.9,
                    'pair-spacing': 30,
                    'target-word-spacing': 0.1,
                }
            },
        )
    )
    original, _, _, content = exported(published)
    word = docx.Document(io.BytesIO(content))
    assert abs(word.sections[0].page_width.mm - 210) < 0.1 and abs(word.sections[0].left_margin.mm - 25) < 0.1
    assert original.units[0].target_text == text
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        body = etree.fromstring(archive.read('word/document.xml'))
        styles = etree.fromstring(archive.read('word/styles.xml'))
        assert not styles.xpath('//w:style[@w:styleId="Title"]//w:pBdr', namespaces=NS)
        assert styles.xpath('//w:style[@w:styleId="Heading2"]/w:pPr/w:keepNext', namespaces=NS)
        assert body.xpath('//w:u[@w:val="single"]', namespaces=NS)
        assert body.xpath('//w:hyperlink[@r:id]', namespaces=NS)
        assert body.xpath('//w:br', namespaces=NS) and body.xpath('//w:tab', namespaces=NS)
        assert body.xpath('//w:spacing[@w:lineRule="atLeast"]', namespaces=NS)
        # A passage's texts are parted by the space within a passage, on the Reader's 4-pixel steps: 30 is 32.
        assert body.xpath('//w:spacing[@w:after="480"]', namespaces=NS)
        assert body.xpath('//w:background/@w:color', namespaces=NS) == ['262421']
        for p in body.xpath('//w:p[w:pPr]', namespaces=NS):
            assert p[0].tag == qn('w:pPr')


def test_word_failure_leaves_no_partial_publication(published, monkeypatch):
    services, project, _ = published
    doc = capture(published)
    with services.workspace.repo.connection() as db:
        before = db.execute('SELECT count(*) FROM artifacts').fetchone()[0]

    def fail(*args):
        raise OSError('Fixture font preparation failure')

    monkeypatch.setattr(publication_render, 'docx_fonts', fail)
    with pytest.raises(OSError, match='Fixture'):
        services.publications.render(
            project['project']['project_id'],
            PublicationRender(document_id=doc.document_id, formats=['text', 'docx']),
            'failed',
        )
    assert services.publications.list(project['project']['project_id']) == []
    with services.workspace.repo.connection() as db:
        assert db.execute('SELECT count(*) FROM artifacts').fetchone()[0] == before


def test_word_notes_preserve_typed_apparatus_and_internal_references(published):
    from kanava.contracts import AnnotationInput, AnnotationSave

    services, project, request = published
    version = project['source_edition']['active_text_version_id']
    services.annotations.save(
        project['project']['project_id'],
        'reference',
        AnnotationSave(
            operation_id='reference',
            expected_revision=0,
            annotation=AnnotationInput(
                type='research', text_version_id=version, segment_id=1, body='A note with ཧཱུྃ། and ā.'
            ),
        ),
    )
    original, _, _, content = exported(published, annotation_types=['research'])
    assert len(original.annotations) == 1
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        body = etree.fromstring(archive.read('word/document.xml'))
        assert body.xpath('//w:hyperlink/@w:anchor', namespaces=NS) == ['note_1']
        assert 'note_1' in body.xpath('//w:bookmarkStart/@w:name', namespaces=NS)
        text = ''.join(body.xpath('//w:t/text()', namespaces=NS))
        assert 'A note with ཧཱུྃ། and ā.' in text


def test_word_preserves_exact_line_endings_without_duplicate_visual_breaks_or_excluded_source(published):
    services, _, request = published
    text = 'First\r\nSecond\rThird\nFourth\tā\ufeff'
    services.editor.save(
        request.translation_edition_id,
        1,
        DraftSave(
            client_id='word',
            operation_id='line-endings',
            expected_sequence=0,
            expected_parent_revision=1,
            text=text,
        ),
    )
    original, _, _, content = exported(published, layout='target')
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        import json

        retained = json.loads(etree.fromstring(archive.read('customXml/kanava-publication-text.xml')).text)
        assert retained['units'][0]['components'] == {'target': text}
        assert all('source' not in unit['components'] for unit in retained['units'])
        body = etree.fromstring(archive.read('word/document.xml'))
        assert len(body.xpath('//w:br', namespaces=NS)) == 3
        assert original.units[0].target_text == text
    rebuilt = docx.Document(io.BytesIO(content))
    out = io.BytesIO()
    rebuilt.save(out)
    with zipfile.ZipFile(io.BytesIO(out.getvalue())) as archive:
        assert (
            json.loads(etree.fromstring(archive.read('customXml/kanava-publication-text.xml')).text)
            == retained
        )


def test_word_rejects_unrepresentable_controls_without_changing_captured_text(published):
    from kanava.errors import KanavaError

    services, project, request = published
    text = 'Retain this control: \x00'
    services.editor.save(
        request.translation_edition_id,
        1,
        DraftSave(
            client_id='word',
            operation_id='control',
            expected_sequence=0,
            expected_parent_revision=1,
            text=text,
        ),
    )
    doc = capture(published)
    with pytest.raises(KanavaError) as exc:
        services.publications.render(
            project['project']['project_id'],
            PublicationRender(document_id=doc.document_id, formats=['text', 'docx']),
            'control-word',
        )
    assert exc.value.code == 'PUBLICATION_TEXT_UNREPRESENTABLE'
    assert services.publications.list(project['project']['project_id']) == []
    assert services.editor.state(request.translation_edition_id, 1)['draft']['text'] == text
