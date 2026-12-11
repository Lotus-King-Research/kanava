import json

import pytest
from conftest import response_for, retain_execution
from fastapi.testclient import TestClient

from kanava.api import Services, create_app
from kanava.backups import audit_database
from kanava.contracts import (
    AnnotationInput,
    AnnotationSave,
    AppearanceSave,
    DraftSave,
    FormattingInput,
    GlossaryEntry,
    PolicyInput,
    ProjectCreate,
    PublicationDocument,
    PublicationRequest,
    ReadyInput,
    TranslationResponse,
)
from kanava.errors import KanavaError


@pytest.fixture
def published(work, segmented, person_actor):
    w, _, _, translations = work
    services = Services(w.repo.directory)
    source = segmented['source_edition']['source_edition_id']
    editions = [e['translation_edition_id'] for e in segmented['editions']]
    for segment_id in [1, 2]:
        request = translations.prepare(editions, segment_id, f'request-{segment_id}')
        response = response_for(request).model_dump()
        with w.repo.connection() as db:
            snapshot = w.load_snapshot(
                db, request.source_token_snapshot_id, request.text_version_id, segment_id, 'source'
            )
        for output in response['outputs']:
            output['alignment'] = [
                {
                    **output['alignment'][0],
                    'source_token_ids': [t.token_id for t in snapshot.tokens if t.kind != 'whitespace'],
                }
            ]
        response = TranslationResponse.model_validate(response)
        translations.commit(request.request_id, retain_execution(w, request, response), response)
        services.phonetics.generate(source, segment_id)
    request = PublicationRequest(source_edition_id=source, translation_edition_id=editions[0])
    return services, segmented, request


def capture(published, operation='capture', **changes):
    services, project, request = published
    return services.publications.capture(
        project['project']['project_id'], request.model_copy(update=changes), operation
    )


def ready(published):
    services, _, request = published
    for segment_id in [1, 2]:
        services.editor.ready(
            request.translation_edition_id,
            segment_id,
            ReadyInput(revision=1, acknowledge_findings=True),
            f'ready-{segment_id}',
        )


def test_draft_pins_complete_ordered_source_editions_policies_and_fonts(published):
    services, project, request = published
    doc = capture(published)
    assert doc.mode == 'draft' and [u.segment_id for u in doc.units] == [1, 2]
    assert [u.source_text for u in doc.units] == ['བོད་ ཡིག།', 'ཆོས།']
    assert all(u.pair_revision_ref and not u.ready for u in doc.units)
    assert {d.code for d in doc.diagnostics} == {'NOT_READY'}
    assert doc.translation_edition_id == request.translation_edition_id
    assert len(doc.fonts) == 8 and all(f.content_ref for f in doc.fonts)
    with services.workspace.repo.connection() as db:
        assert services.workspace.repo.load(db, doc.document_id, PublicationDocument) == doc
        assert (
            services.workspace.repo.document(db, doc.policy_snapshot_ref)['translation_edition_id']
            == request.translation_edition_id
        )
    assert capture(published) == doc
    with pytest.raises(KanavaError) as exc:
        capture(published, layout='target')
    assert exc.value.code == 'IDEMPOTENCY_CONFLICT'
    assert (
        Services(services.workspace.repo.directory).publications.capture(
            project['project']['project_id'], request, 'capture'
        )
        == doc
    )
    audit_database(services.workspace.repo.path)


@pytest.mark.parametrize(
    'layout', ['target', 'target_phonetics', 'target_phonetics_source', 'source', 'target_source']
)
def test_final_layout_components_and_human_ready_requirement(published, layout):
    kwargs = {'layout': layout, 'mode': 'final'}
    if layout == 'source':
        kwargs['translation_edition_id'] = None
    else:
        with pytest.raises(KanavaError) as exc:
            capture(published, 'not-ready', **kwargs)
        assert exc.value.code == 'PUBLICATION_NOT_READY'
        assert all(d.code == 'NOT_READY' for d in exc.value.diagnostics)
        ready(published)
    doc = capture(published, **kwargs)
    assert not doc.diagnostics
    assert all((u.target_text is not None) == (layout != 'source') for u in doc.units)
    assert all((u.phonetic_text is not None) == ('phonetics' in layout) for u in doc.units)
    assert (
        all(u.ready_event_ref for u in doc.units)
        if layout != 'source'
        else not any(u.ready_event_ref for u in doc.units)
    )


def test_problems_count_the_whole_text_saving_nothing_and_holding_no_write_lock(published, monkeypatch):
    (
        """Weak spots E2: Publish counts what keeps the whole text from a final publication, not one """
        "preview page, and\n"
        "says it in one word everywhere."
    )
    services, project, request = published
    pid, repo, final = (
        project['project']['project_id'],
        services.workspace.repo,
        request.model_copy(update={'mode': 'final'}),
    )

    def stored():
        with repo.connection() as db:
            return [
                db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                for table in ('records', 'artifacts', 'operations')
            ]

    before = stored()
    with monkeypatch.context() as patched:
        # Counting reads one snapshot: the automated work and other windows can write meanwhile.
        patched.setattr(
            repo, 'transaction', lambda *args, **kwargs: pytest.fail('Counting problems took the write lock.')
        )
        found = services.publications.problems(pid, final)
    assert stored() == before and found['total_units'] == 2
    assert [(d['code'], d['path'], d['message']) for d in found['diagnostics']] == [
        ('NOT_READY', 'segments.1', 'Not Ready under the current instructions.'),
        ('NOT_READY', 'segments.2', 'Not Ready under the current instructions.'),
    ]
    # The problems a final publication is refused for, over the whole text, where a preview page holds one
    # passage.
    with pytest.raises(KanavaError) as refused:
        capture(published, 'not-ready', mode='final')
    assert refused.value.message == 'Final publication blocked. Resolve the listed problems for this layout.'
    assert [d.model_dump() for d in refused.value.diagnostics] == found['diagnostics']
    assert len(services.publications.preview(pid, final, 0, 1)['diagnostics']) == 1
    page = services.publications.preview(pid, request, 1, 1)['html']
    assert 'Draft publication · 1 problem for a final publication in passage 2.' in page
    assert (
        'Draft publication · 2 problems for a final publication in passages 1–2.'
        in services.publications.preview(pid, request)['html']
    )
    app = create_app(repo.directory, allowed_hosts={'testserver'}, enable_workers=False)
    with TestClient(app, headers={'X-Kanava-Client': 'local'}) as client:
        over_http = client.post(f'/api/projects/{pid}/publication-problems', json=final.model_dump())
    assert over_http.status_code == 200 and over_http.json() == found, over_http.text
    ready(published)
    assert services.publications.problems(pid, final)['diagnostics'] == []
    # A page counts its own passages, also when none has a problem (#393).
    assert (
        'Draft publication · no problems for a final publication in passages 1–2.'
        in services.publications.preview(pid, request, 0, 2)['html']
    )


def test_final_rejects_an_unaccepted_draft_and_draft_snapshot_retains_exact_text(published):
    import io

    import docx
    from bs4 import BeautifulSoup
    from pypdf import PdfReader

    from kanava.contracts import PublicationRender

    ready(published)
    services, _, request = published
    services.editor.save(
        request.translation_edition_id,
        1,
        DraftSave(
            client_id='writer',
            operation_id='draft',
            expected_sequence=0,
            expected_parent_revision=1,
            text='Fresh draft with ā and ཆོས།',
        ),
    )
    with pytest.raises(KanavaError) as exc:
        capture(published, mode='final')
    assert 'UNACCEPTED_DRAFT' in {d.code for d in exc.value.diagnostics}
    doc = capture(published)
    assert doc.units[0].target_text == 'Fresh draft with ā and ཆོས།'
    assert doc.units[0].draft_ref and not doc.units[0].ready and doc.units[1].ready
    snapshot = services.publications.render(
        doc.project_id,
        PublicationRender(document_id=doc.document_id, formats=['html', 'pdf', 'docx', 'text', 'markdown']),
        'clean-draft',
    )
    outputs = {
        fmt: services.publications.output(snapshot.publication_id, fmt)[1]
        for fmt in ['html', 'pdf', 'docx', 'text', 'markdown']
    }
    soup = BeautifulSoup(outputs['html'], 'html.parser')
    assert not soup.select('.unit-state')
    rendered = [
        soup.get_text(),
        '\n'.join(p.extract_text() for p in PdfReader(io.BytesIO(outputs['pdf'])).pages),
        '\n'.join(p.text for p in docx.Document(io.BytesIO(outputs['docx'])).paragraphs),
        outputs['text'].decode(),
        outputs['markdown'].decode(),
    ]
    for text in rendered:
        assert 'draft publication' in text.lower()
        assert 'Fresh draft with ā and ཆོས།' in text
        assert '[Draft]' not in text and '[Ready]' not in text
        assert all(d.message not in text for d in doc.diagnostics)
    assert services.publications.history(doc.project_id)[0]['diagnostics'] == doc.diagnostics


def test_human_acknowledgement_of_new_policy_is_authority_for_final(published):
    ready(published)
    services, _, request = published
    services.policies.save(
        'policy',
        PolicyInput(
            name='Terminology',
            scope='global',
            entries=[GlossaryEntry(entry_id='term', headword='བོད་', preferred='Tibet')],
        ),
        'policy-save',
    )
    with pytest.raises(KanavaError) as exc:
        capture(published, mode='final')
    assert 'POLICY_OUTDATED' in {d.code for d in exc.value.diagnostics}
    services.editor.ready(
        request.translation_edition_id,
        1,
        ReadyInput(revision=1, acknowledge_findings=True),
        'ready-new-policy',
    )
    assert not capture(published, mode='final').diagnostics


def test_source_edition_and_project_identity_are_enforced(published):
    services, _, request = published
    other = services.projects.create(ProjectCreate(title='Other', text='བོད།'), 'other')
    with pytest.raises(KanavaError) as exc:
        services.publications.capture(other['project']['project_id'], request, 'wrong-owner')
    assert exc.value.code == 'TARGET_MISMATCH'
    with pytest.raises(KanavaError):
        capture(published, source_edition_id=other['source_edition']['source_edition_id'])
    with pytest.raises(KanavaError):
        capture(published, translation_edition_id=None)
    with pytest.raises(KanavaError):
        capture(published, layout='source')


def test_typography_formatting_and_annotations_remain_frozen_after_changes(published):
    services, project, request = published
    pid = project['project']['project_id']
    version = project['source_edition']['active_text_version_id']
    services.editor.formatting(
        version,
        1,
        FormattingInput(
            operation_id='heading',
            expected_revision=0,
            old_formatting='body',
            new_formatting='h1',
            reason='Title',
        ),
    )
    services.appearance.save(
        AppearanceSave(
            project_id=pid, layer='publication', expected_version=0, data={'values': {'bo-size': 28}}
        )
    )
    services.annotations.save(
        pid,
        'note',
        AnnotationSave(
            operation_id='note-save',
            expected_revision=0,
            annotation=AnnotationInput(
                type='research', body='A retained reference.', text_version_id=version, segment_id=1
            ),
        ),
    )
    doc = capture(published, annotation_types=['research'])
    assert doc.units[0].formatting == 'h1' and doc.units[0].formatting_ref
    assert doc.annotations[0].data['body'] == 'A retained reference.'
    services.editor.formatting(
        version,
        1,
        FormattingInput(
            operation_id='body',
            expected_revision=1,
            old_formatting='h1',
            new_formatting='body',
            reason='Body',
        ),
    )
    services.appearance.save(
        AppearanceSave(
            project_id=pid, layer='publication', expected_version=1, data={'values': {'bo-size': 32}}
        )
    )
    services.annotations.save(
        pid,
        'note',
        AnnotationSave(
            operation_id='note-change',
            expected_revision=1,
            annotation=AnnotationInput(
                type='research', body='Changed reference.', text_version_id=version, segment_id=1
            ),
        ),
    )
    with services.workspace.repo.connection() as db:
        retained = services.workspace.repo.load(db, doc.document_id, PublicationDocument)
        assert retained == doc
        assert services.workspace.repo.document(db, doc.style_profile_ref)['values']['bo-size'] == 28
    rebuilt = capture(published, 'rebuild', annotation_types=['research'])
    assert rebuilt.units[0].formatting == 'body'
    assert rebuilt.annotations[0].data['body'] == 'Changed reference.'


def test_unresolved_phonetics_block_final_but_remain_in_draft(published):
    ready(published)
    services, project, request = published
    with services.workspace.repo.transaction() as db:
        p = services.phonetics.current(db, project['source_edition']['active_text_version_id'], 1)
        from kanava.storage import identity

        p.phonetic_revision_id = identity('phonetic_')
        p.unresolved_token_ids = [1]
        p.units[0].unresolved = True
        services.phonetics.store_in(db, p)
    with pytest.raises(KanavaError) as exc:
        capture(published, mode='final', layout='target_phonetics')
    assert 'PHONETICS_UNRESOLVED' in {d.code for d in exc.value.diagnostics}
    assert capture(published, layout='target_phonetics').units[0].phonetic_revision_ref
    assert not capture(published, 'without-phonetics', mode='final').diagnostics


def test_http_capture_is_local_strict_and_retrievable(published):
    services, project, request = published
    app = create_app(services.workspace.repo.directory, allowed_hosts={'testserver'}, enable_workers=False)
    with TestClient(app) as client:
        response = client.post(
            f"/api/projects/{project['project']['project_id']}/publication-documents",
            json=request.model_dump(),
            headers={'X-Kanava-Client': 'local', 'X-Operation-ID': 'http-capture'},
        )
        assert response.status_code == 200, response.text
        doc = response.json()
        assert client.get('/api/publication-documents/' + doc['document_id']).json() == doc
        bad = client.post(
            f"/api/projects/{project['project']['project_id']}/publication-documents",
            json={**request.model_dump(), 'extra': True},
            headers={'X-Kanava-Client': 'local', 'X-Operation-ID': 'bad'},
        )
        assert bad.status_code == 422
    assert json.dumps(doc, ensure_ascii=False).find('བོད་') >= 0


def test_a_rubric_is_styled_through_the_api_and_published_in_its_own_type(published):
    from bs4 import BeautifulSoup

    from kanava.contracts import PublicationRender

    services, project, _ = published
    pid, version = project['project']['project_id'], project['source_edition']['active_text_version_id']
    app = create_app(services.workspace.repo.directory, allowed_hosts={'testserver'}, enable_workers=False)
    with TestClient(app) as client:
        registry = {p['key']: p for p in client.get('/api/appearance/registry').json()['parameters']}
        # A rubric's controls sit with the others of their kind: its size among the sizes, its face among the
        # faces.
        rubric = {
            key: (parameter['group'], parameter['label'])
            for key, parameter in registry.items()
            if key.startswith('rubric-')
        }
        assert rubric == {
            'rubric-scale': ('Text size', 'Rubrics'),
            'rubric-family': ('Typefaces', 'Rubrics'),
            'rubric-style': ('Typefaces', 'Rubrics style'),
            'rubric-weight': ('Typefaces', 'Rubrics weight'),
            'rubric-emphasis': ('Emphasis', 'Rubrics'),
        }
        # Every layer holds them, a publication's among them, so Settings and Publish offer the same controls.
        assert all(
            registry[key]['scope'] == ['global', 'project', 'editor', 'reader', 'house', 'publication']
            for key in rubric
        )
        styled = client.put(
            f'/api/sources/{version}/segments/2/formatting',
            headers={'X-Kanava-Client': 'local', 'X-Operation-ID': 'rubric'},
            json={
                'operation_id': 'rubric',
                'expected_revision': 0,
                'old_formatting': 'body',
                'new_formatting': 'rubric',
                'reason': 'An instruction, not recited.',
            },
        )
        assert styled.status_code == 200 and styled.json()['formatting'] == 'rubric', styled.text

    def page(operation, values, expected_version):
        services.appearance.save(
            AppearanceSave(
                project_id=pid,
                layer='publication',
                expected_version=expected_version,
                data={'values': values},
            )
        )
        doc = capture(published, operation)
        assert [unit.formatting for unit in doc.units] == ['body', 'rubric']
        snapshot = services.publications.render(
            pid, PublicationRender(document_id=doc.document_id, formats=['html']), 'render-' + operation
        )
        soup = BeautifulSoup(services.publications.output(snapshot.publication_id, 'html')[1], 'html.parser')
        assert [unit['data-format'] for unit in soup.select('.unit')] == ['body', 'rubric']
        return soup.style.string

    css = page('own-face', {'rubric-family': 'EB Garamond', 'rubric-scale': 0.8, 'rubric-emphasis': 0.6}, 0)
    assert (
        '--rubric-family:"EB Garamond"' in css
        and '--rubric-scale:0.8' in css
        and '--rubric-emphasis:0.6' in css
    )
    # The slant is a keyword, so it reaches the stylesheet unquoted and the rule reads it like the rest.
    assert '--rubric-style:italic;' in css and 'font-style:var(--rubric-style);' in css
    # Whole pixels, as the Reader sizes it.
    assert (
        '.unit[data-format=rubric] .source{font-size:round(var(--bo-size) * var(--rubric-scale),1px)}' in css
    )
    # Nothing else is set in EB Garamond: the rubric alone brings its upright and italic faces into the file.
    assert css.count('@font-face{font-family:"EB Garamond"') == 2
    css = page('upright', {'rubric-style': 'normal'}, 1)
    assert '--rubric-style:normal;' in css and 'font-family:"EB Garamond"' not in css
    # A saved file stands still: only Publish's live preview carries the faces and the motion to follow a
    # control.
    assert 'transition:' not in css and 'overflow-anchor' not in css
    with pytest.raises(KanavaError):
        services.appearance.save(
            AppearanceSave(
                project_id=pid,
                layer='publication',
                expected_version=2,
                data={'values': {'rubric-style': 'oblique'}},
            )
        )


@pytest.mark.parametrize(
    'layout', ['target', 'target_phonetics', 'target_phonetics_source', 'source', 'target_source']
)
def test_html_and_text_exports_preserve_component_order_and_embedded_fonts(published, layout):
    from bs4 import BeautifulSoup

    from kanava.contracts import PublicationRender

    services, project, request = published
    doc = capture(
        published,
        layout=layout,
        translation_edition_id=None if layout == 'source' else request.translation_edition_id,
    )
    snapshot = services.publications.render(
        project['project']['project_id'], PublicationRender(document_id=doc.document_id), 'render'
    )
    assert [o.format for o in snapshot.outputs] == ['html', 'text', 'markdown']
    html_output = services.publications.output(snapshot.publication_id, 'html')[1]
    soup = BeautifulSoup(html_output, 'html.parser')
    units = soup.select('.unit')
    assert len(units) == 2
    expected = {
        'target': ['target'],
        'target_phonetics': ['target', 'phonetic'],
        'target_phonetics_source': ['target', 'phonetic', 'source'],
        'source': ['source'],
        'target_source': ['target', 'source'],
    }[layout]
    assert [e['class'][0] for e in units[0].select('.target,.source,.phonetic')] == expected
    for unit, original in zip(units, doc.units, strict=True):
        if 'source' in expected:
            assert unit.select_one('.source').get_text() == original.source_text
        if 'target' in expected:
            assert unit.select_one('.target').get_text() == original.target_text
        if 'phonetic' in expected:
            assert unit.select_one('.phonetic').get_text() == original.phonetic_text
    assert 'data:font/ttf;base64,' in soup.style.string
    assert 'SIL OPEN FONT LICENSE' in html_output.decode()
    assert not soup.select('script,iframe,object,link')
    text = services.publications.output(snapshot.publication_id, 'text')[1].decode()
    assert 'DRAFT PUBLICATION' in text
    assert ('བོད་ ཡིག།' in text) == ('source' in expected)
    assert (
        services.publications.render(
            project['project']['project_id'], PublicationRender(document_id=doc.document_id), 'render'
        )
        == snapshot
    )
    audit_database(services.workspace.repo.path)


def test_html_marks_and_markdown_cannot_execute_source_or_note_markup(published):
    from bs4 import BeautifulSoup

    from kanava.contracts import Mark, PublicationRender

    services, project, request = published
    text = '<script>alert(1)</script> ā & ཆོས།'
    services.editor.save(
        request.translation_edition_id,
        1,
        DraftSave(
            client_id='writer',
            operation_id='markup',
            expected_sequence=0,
            expected_parent_revision=1,
            text=text,
            marks=[Mark(start=0, end=8, kind='bold'), Mark(start=4, end=15, kind='italic')],
        ),
    )
    doc = capture(published)
    snapshot = services.publications.render(
        project['project']['project_id'], PublicationRender(document_id=doc.document_id), 'render'
    )
    soup = BeautifulSoup(services.publications.output(snapshot.publication_id, 'html')[1], 'html.parser')
    node = soup.select_one('.target')
    assert node.get_text() == text and node.select('strong') and node.select('em')
    assert not soup.select('script')
    markdown = services.publications.output(snapshot.publication_id, 'markdown')[1].decode()
    assert '<script>' not in markdown and '&lt;script&gt;' in markdown


def test_publication_keeps_editorial_replies_with_their_question(published):
    import io

    import docx
    from bs4 import BeautifulSoup

    from kanava.contracts import PublicationRender
    from kanava.note_contracts import ThreadPost

    services, project, request = published
    pid = project['project']['project_id']
    for note_id, parent_id, body in [
        ('note-z', None, 'Which term should we use?'),
        ('note-y', None, 'Separate question'),
        ('a-reply-c', 'note-z', 'First answer'),
        ('a-reply-b', 'note-z', 'Second answer'),
        ('a-reply-a', 'a-reply-c', 'Details on the first answer'),
    ]:
        services.note_threads.post(
            pid,
            ThreadPost(
                operation_id='post-' + note_id,
                note_id=note_id,
                edition_id=request.translation_edition_id,
                segment_id=1 if parent_id is None else None,
                parent_id=parent_id,
                body=body,
                assigned_to='reviewer',
            ),
        )

    document = capture(published, annotation_types=['editorial'])
    assert [a.annotation_id for a in document.annotations] == [
        'note-y',
        'note-z',
        'a-reply-c',
        'a-reply-b',
        'a-reply-a',
    ]
    snapshot = services.publications.render(
        pid,
        PublicationRender(document_id=document.document_id, formats=['html', 'text', 'markdown', 'docx']),
        'render-thread',
    )
    outputs = {
        output.format: services.publications.output(snapshot.publication_id, output.format)[1]
        for output in snapshot.outputs
    }
    soup = BeautifulSoup(outputs['html'], 'html.parser')
    word = docx.Document(io.BytesIO(outputs['docx']))
    for text in [
        soup.select_one('.notes').get_text(),
        outputs['text'].decode(),
        outputs['markdown'].decode(),
        '\n'.join(p.text for p in word.paragraphs),
    ]:
        entries = [
            'Which term should we use?',
            'Editorial reply to note 2\nFirst answer',
            'Editorial reply to note 2\nSecond answer',
            'Editorial reply to note 3\nDetails on the first answer',
        ]
        positions = [text.index(entry) for entry in entries]
        assert positions == sorted(positions)


def test_preview_explains_the_print_friendly_pdf_palette(published):
    from bs4 import BeautifulSoup

    from kanava.publication_render import render_html

    services, project, request = published
    pid = project['project']['project_id']
    preview = services.publications.preview(pid, request)['html']
    page = BeautifulSoup(preview, 'html.parser')
    notice = 'Print-friendly PDF uses white pages with dark text.'
    assert notice in page.select_one('.preview-note').get_text() and '--background:#262421' in preview
    assert not page.select('.title,.meta')

    doc = capture(published)
    repo = services.workspace.repo
    with repo.connection() as db:
        style = repo.document(db, doc.style_profile_ref)
        fonts = {font.filename: repo.content(db, font.content_ref) for font in doc.fonts}
    pdf_html = render_html(doc, style, fonts, for_pdf=True).decode()
    assert '--background:#ffffff' in pdf_html and '--foreground:#000000' in pdf_html
    assert notice not in pdf_html
    html = render_html(doc, style, fonts).decode()
    assert '--background:#262421' in html and notice not in html


def test_paged_preview_keeps_publication_note_numbers_and_links(published):
    from bs4 import BeautifulSoup

    from kanava.contracts import PublicationRender

    services, project, request = published
    pid = project['project']['project_id']
    version_id = project['source_edition']['active_text_version_id']
    for note_id, segment_id, additional_segments, body in [
        ('project-note', None, [], 'About the edition'),
        ('early-note', 1, [], 'First passage only'),
        ('shared-note', 1, [2], 'Both passages'),
        ('later-note', 2, [], 'Second passage only'),
    ]:
        services.annotations.save(
            pid,
            note_id,
            AnnotationSave(
                operation_id='save-' + note_id,
                expected_revision=0,
                annotation=AnnotationInput(
                    type='research',
                    body=body,
                    text_version_id=version_id if segment_id else None,
                    segment_id=segment_id,
                    additional_segments=additional_segments,
                ),
            ),
        )
    request = request.model_copy(update={'annotation_types': ['research']})
    app = create_app(services.workspace.repo.directory, allowed_hosts={'testserver'}, enable_workers=False)
    with TestClient(app, headers={'X-Kanava-Client': 'local'}) as client:
        response = client.post(
            f'/api/projects/{pid}/publication-preview?start=1&limit=1', json=request.model_dump()
        )
        assert response.status_code == 200, response.text
        preview = BeautifulSoup(response.json()['html'], 'html.parser')
        document = capture(published, annotation_types=['research'])
        snapshot = services.publications.render(
            pid, PublicationRender(document_id=document.document_id, formats=['html']), 'save-html'
        )
        response = client.get(f'/api/publications/{snapshot.publication_id}/preview')
        assert response.status_code == 200, response.text
        saved = BeautifulSoup(response.content, 'html.parser')

    assert not preview.select_one('#unit-1')
    # The page's first passage meets the passage before the page, as it does in the whole publication.
    assert preview.select_one('#unit-2')['data-join'] == 'paragraph'
    assert [entry['id'] for entry in preview.select('.notes li')] == ['note-1', 'note-3', 'note-4']
    for html in [preview, saved]:
        calls = html.select('#unit-2 .note-calls a')
        assert [(link.get_text(), link['href']) for link in calls] == [('3', '#note-3'), ('4', '#note-4')]
        for link, body in zip(calls, ['Both passages', 'Second passage only'], strict=True):
            entry = html.select_one(link['href'])
            assert body in entry.get_text()
            assert entry['value'] == link.get_text()


def test_render_failure_publishes_no_partial_artifacts_or_snapshot(published, monkeypatch):
    from kanava import publication_render
    from kanava.contracts import PublicationRender

    services, project, _ = published
    doc = capture(published)
    with services.workspace.repo.connection() as db:
        before = db.execute('SELECT count(*) FROM artifacts').fetchone()[0]

    def failure(*args, **kwargs):
        raise OSError('Fixture interrupted renderer')

    monkeypatch.setattr(publication_render, 'render_text', failure)
    with pytest.raises(OSError):
        services.publications.render(
            project['project']['project_id'], PublicationRender(document_id=doc.document_id), 'render'
        )
    with services.workspace.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM records WHERE kind='publication'").fetchone()[0] == 0
        assert db.execute('SELECT count(*) FROM artifacts').fetchone()[0] == before
        assert db.execute("SELECT count(*) FROM operations WHERE idempotency_key='render'").fetchone()[0] == 0


def test_rendered_outputs_survive_restart_restore_and_font_removal(published, monkeypatch, tmp_path):
    from pathlib import Path

    from test_backups import completed, upload

    import kanava.publications
    from kanava.contracts import PublicationRender

    services, project, _ = published
    doc = capture(published)
    render = PublicationRender(document_id=doc.document_id, formats=['html', 'docx'])
    snapshot = services.publications.render(project['project']['project_id'], render, 'render')
    original = services.publications.output(snapshot.publication_id, 'html')[1]
    original_word = services.publications.output(snapshot.publication_id, 'docx')[1]
    task = completed(services.backups, services.backups.enqueue('publication-backup'))
    target = tmp_path.parent / (tmp_path.name + '-publication-restore')
    completed(
        services.backups,
        services.backups.enqueue(
            'publication-restore',
            upload_id=upload(services.backups, task['archive_path']),
            destination=str(target),
        ),
    )
    restored = Services(target)
    assert restored.publications.output(snapshot.publication_id, 'html')[1] == original
    assert restored.publications.output(snapshot.publication_id, 'docx')[1] == original_word
    assert restored.publications.list(project['project']['project_id']) == [snapshot]
    monkeypatch.setattr(kanava.publications, 'FONTS', Path('/missing-fonts-fixture'))
    # Rebuilding the same retained document uses captured font bytes, not installation resources.
    second = restored.publications.render(project['project']['project_id'], render, 'render-again')
    assert restored.publications.output(second.publication_id, 'html')[1] == original
    audit_database(restored.workspace.repo.path)


def test_phonetic_exception_change_requires_new_phonetics_for_new_final_document(published):
    ready(published)
    services, project, request = published
    original = capture(published, mode='final', layout='target_phonetics_source')
    with services.workspace.repo.transaction() as db:
        services.workspace.repo.save_setting(
            db,
            request.source_edition_id,
            'phonetic_exceptions',
            [{'entry_id': 'exception', 'source': 'བོད', 'phonetic': 'Bö'}],
            0,
        )
    with pytest.raises(KanavaError) as exc:
        capture(published, 'rebuild', mode='final', layout='target_phonetics_source')
    assert 'PHONETICS_OUTDATED' in {d.code for d in exc.value.diagnostics}
    with services.workspace.repo.connection() as db:
        assert services.workspace.repo.load(db, original.document_id, PublicationDocument) == original
    for segment in [1, 2]:
        services.phonetics.generate(request.source_edition_id, segment)
    assert not capture(published, 'rebuild', mode='final', layout='target_phonetics_source').diagnostics


def test_unresolved_note_is_explicit_in_draft_and_blocks_final_inclusion(published):
    ready(published)
    services, project, request = published
    pid = project['project']['project_id']
    version = project['source_edition']['active_text_version_id']
    services.annotations.save(
        pid,
        'target-note',
        AnnotationSave(
            operation_id='note-save',
            expected_revision=0,
            annotation=AnnotationInput(
                type='editorial',
                body='Check this rendering.',
                anchor_side='target',
                text_version_id=version,
                translation_edition_id=request.translation_edition_id,
                segment_id=1,
                revision=1,
                start=0,
                end=7,
                anchor_text='Tibetan',
            ),
        ),
    )
    from kanava.contracts import DraftCommit

    head = services.editor.state(request.translation_edition_id, 1)['head']
    services.editor.save(
        request.translation_edition_id,
        1,
        DraftSave(
            client_id='writer',
            operation_id='replace',
            expected_sequence=0,
            expected_parent_revision=1,
            text='Different text.',
            alignment=services.editor._head_alignment(head),
        ),
    )
    services.editor.commit(
        request.translation_edition_id,
        1,
        DraftCommit(
            operation_id='commit-replace',
            expected_sequence=1,
            expected_parent_revision=1,
            reason='Revised wording',
        ),
    )
    services.editor.ready(
        request.translation_edition_id, 1, ReadyInput(revision=2, acknowledge_findings=True), 'ready-new-text'
    )
    with pytest.raises(KanavaError) as exc:
        capture(published, mode='final', annotation_types=['editorial'])
    assert 'ANNOTATION_ANCHOR_UNRESOLVED' in {d.code for d in exc.value.diagnostics}
    doc = capture(published, annotation_types=['editorial'])
    assert doc.annotations[0].anchor_status == 'unresolved'
    assert not capture(published, 'without-note', mode='final').diagnostics


@pytest.mark.parametrize('layout', ['target_source', 'target_phonetics_source'])
@pytest.mark.parametrize(('paper_width', 'paper_height', 'target_size'), [(148, 210, 20), (210, 148, 24)])
def test_pdf_keeps_complete_pairs_on_one_page_without_default_running_headers(
    published, layout, paper_width, paper_height, target_size
):
    import io

    from pypdf import PdfReader

    from kanava.publication_pdf import render
    from kanava.publication_render import render_html

    services, *_ = published
    original = capture(published, layout=layout)
    # Renderer-only boundary cases; these are never stored as accepted translations.
    units = [
        original.units[0].model_copy(
            update={
                'segment_id': index,
                'target_text': f'Pair {index:03d} translation start.\n'
                + 'Extra translation line.\n' * (index % 3)
                + f'Pair {index:03d} translation end.',
                'source_text': f'Pair {index:03d} Tibetan start བོད་ ཡིག།\nPair {index:03d} Tibetan end.',
                'phonetic_text': f'Pair {index:03d} phonetics start bö yik.\nPair {index:03d} phonetics end.',
                'target_marks': [],
            }
        )
        for index in range(1, 25)
    ]
    document = original.model_copy(update={'units': units})
    with services.workspace.repo.connection() as db:
        style = services.workspace.repo.document(db, document.style_profile_ref)
        style['values'].update(
            {'paper-width': paper_width, 'paper-height': paper_height, 'target-size': target_size}
        )
        fonts = {
            font.filename: services.workspace.repo.content(db, font.content_ref) for font in document.fonts
        }
    pdf, _ = render(render_html(document, style, fonts, for_pdf=True))
    pages = [' '.join(page.extract_text().split()) for page in PdfReader(io.BytesIO(pdf)).pages]
    assert len(pages) >= 3
    assert not any(document.title in page for page in pages)
    for unit in units:
        markers = [
            f'Pair {unit.segment_id:03d} translation start.',
            f'Pair {unit.segment_id:03d} translation end.',
            f'Pair {unit.segment_id:03d} Tibetan start',
            f'Pair {unit.segment_id:03d} Tibetan end.',
        ]
        if 'phonetics' in layout:
            markers.extend(
                [f'Pair {unit.segment_id:03d} phonetics start', f'Pair {unit.segment_id:03d} phonetics end.']
            )
        locations = [[index for index, page in enumerate(pages) if marker in page] for marker in markers]
        assert all(len(found) == 1 for found in locations), (unit.segment_id, locations)
        assert all(found == locations[0] for found in locations), (unit.segment_id, locations)


@pytest.mark.parametrize(
    ('pair', 'passages', 'prose', 'verse', 'leading'),
    [(10, 8, 1, 0.75, 2), (4, 20, 1.2, 0.6, 2), (12, 4, 1, 0.75, 1.75), (0, 0, 0, 0, 1.65)],
)
def test_pdf_spaces_passages_as_the_reader_does(published, pair, passages, prose, verse, leading):
    """On paper as in the Reader, a passage's texts sit close and passages stand apart, set by the same
    controls in the same 4-pixel steps: the lines of a stanza sit between the two, and a stanza or a gap in
    the passages opens a break. Each control moves the text all the way down, and a space stops only where
    Tibetan letters would reach the next line; the editor's own space after each kind of text stays on
    screen."""
    import io
    import math
    import re

    from pypdf import PdfReader

    from kanava.publication_pdf import render
    from kanava.publication_render import render_html

    services, *_ = published
    original = capture(published, layout='target_source')
    assert not original.units[0].formatting.startswith('h')
    # Renderer-only boundary cases; these are never stored as accepted translations. Passages 1-3 are prose,
    # 4-6 a stanza, and 8 follows a gap.
    kinds = {1: 'prose', 2: 'prose', 3: 'prose', 4: 'verse', 5: 'verse', 6: 'verse', 8: 'prose'}
    units = [
        original.units[0].model_copy(
            update={
                'segment_id': index,
                'type': kind,
                'target_text': f'Pair {index:03d} translation.',
                'source_text': 'བོད་ཡིག།',
                'target_marks': [],
                'list_item_id': None,
                'source_content': None,
            }
        )
        for index, kind in kinds.items()
    ]
    document = original.model_copy(update={'units': units})
    sizes = {'target-size': 20, 'target-leading': 1.5, 'bo-size': 24, 'bo-leading': leading}
    with services.workspace.repo.connection() as db:
        style = services.workspace.repo.document(db, document.style_profile_ref)
        style['values'].update(
            {
                **sizes,
                'paper-height': 550,
                'pair-spacing': pair,
                'segment-spacing': passages,
                'paragraph-rhythm': prose,
                'verse-rhythm': verse,
                # The editor rows' own spaces, which paper leaves to the screen as the Reader does.
                'target-spacing': 60,
                'bo-spacing': 60,
            }
        )
        fonts = {
            font.filename: services.workspace.repo.content(db, font.content_ref) for font in document.fonts
        }
    html = render_html(document, style, fonts, for_pdf=True)
    joins = [join.decode() for join in re.findall(rb'class="unit"[^>]*data-join="(\w+)"', html)]
    assert joins == ['first', 'paragraph', 'paragraph', 'break', 'line', 'line', 'break']
    pdf, _ = render(html)
    baselines = {}
    for number, page in enumerate(PdfReader(io.BytesIO(pdf)).pages):
        lines = {}

        def visit(text, cm, tm, font, size, lines=lines):
            # A line comes in pieces that share its baseline, in PDF points from the foot of the page.
            y = round(tm[4] * cm[1] + tm[5] * cm[3] + cm[5], 2)
            lines[y] = lines.get(y, '') + text

        page.extract_text(visitor_text=visit)
        for y, text in lines.items():
            for index in kinds:
                if f'Pair{index:03d}translation.' in ''.join(text.split()):
                    baselines[index] = (number, y)
    assert sorted(baselines) == list(kinds)
    assert len({number for number, _ in baselines.values()}) == 1

    def step(value):
        # CSS round(value, 4px): the Reader's tokens set every space on the 4-pixel grid.
        return math.floor(value / 4 + 0.5) * 4

    # Noto Serif Tibetan's marks rise and its stacks fall past a line set this tight by this much: the
    # translation above a passage's Tibetan clears its marks, and the next passage its stacks.
    rise = math.ceil(round(max(0, 1.14 - leading / 2) * sizes['bo-size'], 6))
    fall = math.ceil(round(max(0, 0.906 - leading / 2) * sizes['bo-size'], 6))
    apart = max(step(passages * prose * 5), fall)
    line = max(step(passages * verse * 4), fall)
    space = {'paragraph': apart, 'break': apart, 'line': line}
    # One passage to the next, in CSS pixels: its translation line, the space within it, its Tibetan line,
    # then the space above the next passage.
    ids = list(kinds)
    found = [(baselines[a][1] - baselines[b][1]) * 4 / 3 for a, b in zip(ids, ids[1:], strict=False)]
    expected = [
        sizes['target-size'] * sizes['target-leading']
        + max(step(pair), rise)
        + sizes['bo-size'] * sizes['bo-leading']
        + space[join]
        for join in joins[1:]
    ]
    assert all(abs(a - b) < 0.75 for a, b in zip(found, expected, strict=True)), (expected, found)


def test_a_space_stops_only_where_tibetan_letters_would_reach_another_line():
    from kanava.appearance import DEFAULTS
    from kanava.publication_content import reach, rhythm, within

    # Where the letters keep within their lines, as at the defaults, the controls alone set every space.
    space = rhythm(DEFAULTS, 'target_source')
    assert {key: space[key] for key in ['inner', 'apart', 'line', 'heading-before', 'heading-after']} == {
        'inner': 12,
        'apart': 40,
        'line': 24,
        'heading-before': 32,
        'heading-after': 20,
    }
    assert within(space, 'target', 'source') == 12
    assert reach(DEFAULTS['bo-size'], 2.3) == {'rise': 0, 'fall': 0}
    # The lines of a stanza follow Passages down: they no longer wait for twice the space within a passage.
    assert rhythm({**DEFAULTS, 'segment-spacing': 4}, 'target_source')['line'] == 12
    # Large Tibetan at its tightest line spacing: its marks rise 23 px past its line and its stacks fall 6 px.
    # The translation above it keeps 23 px, what follows it 6 px, and the passage after it 6 px; where each
    # passage is Tibetan alone, a passage keeps clear of both, and without Tibetan nothing stops a space.
    tight = {**DEFAULTS, 'bo-size': 72, 'bo-leading': 1.65, 'pair-spacing': 0, 'segment-spacing': 0}
    assert reach(72, 1.65) == {'rise': 23, 'fall': 6}
    space = rhythm(tight, 'target_source')
    assert space['inner'] == within(space, 'target', 'phonetic') == 0
    assert within(space, 'target', 'source') == 23
    assert within(space, 'source', 'note') == 6
    assert space['apart'] == space['line'] == 6
    assert rhythm(tight, 'source')['apart'] == rhythm(tight, 'source')['line'] == 29
    assert rhythm(tight, 'target_phonetics')['line'] == rhythm(tight, 'target')['apart'] == 0


def test_a_heading_keeps_its_own_tibetan_clear_of_its_translation(published):
    """A heading's Tibetan is larger and set tighter than a passage's, so its marks reach further past its
    line: on paper and in Word its translation keeps clear of them at the heading's own size, as the Reader
    does (--tibetan-rise), and the space within a passage takes over above that."""
    import io
    import math

    import docx
    from pypdf import PdfReader

    from kanava import publication_docx
    from kanava.publication_pdf import render
    from kanava.publication_render import docx_fonts, render_html

    services, *_ = published
    original = capture(published, layout='target_source')
    units = [
        original.units[0].model_copy(
            update={
                'segment_id': index,
                'formatting': formatting,
                'target_text': f'Pair {index:03d} translation.',
                'source_text': 'བོད་ཡིག།',
                'target_marks': [],
                'list_item_id': None,
                'source_content': None,
            }
        )
        for index, formatting in [(1, 'h1'), (2, 'body')]
    ]  # Renderer-only boundary case; never stored as an accepted translation.
    document = original.model_copy(update={'units': units})
    with services.workspace.repo.connection() as db:
        style = services.workspace.repo.document(db, document.style_profile_ref)
        fonts = {
            font.filename: services.workspace.repo.content(db, font.content_ref) for font in document.fonts
        }
    sizes = {'bo-size': 24, 'bo-leading': 2, 'heading-bo-leading': 1.5, 'heading-scale': 1, 'h1-ratio': 1.85}
    # The heading's Tibetan is set at 44 px, line spacing 1.5: its marks rise 18 px past its line, where a
    # passage's, at 24 px and 2, rise 4 px.
    heading = math.floor(24 * 1.85 + 0.5)
    rise = {
        'h1': math.ceil(round((1.14 - 1.5 / 2) * heading, 6)),
        'body': math.ceil(round((1.14 - 2 / 2) * 24, 6)),
    }
    assert (heading, rise) == (44, {'h1': 18, 'body': 4})
    distance, after = {}, {}
    for pair in [0, 24]:
        current = {**style, 'values': {**style['values'], **sizes, 'pair-spacing': pair}}
        pdf, _ = render(render_html(document, current, fonts, for_pdf=True))
        (page,) = PdfReader(io.BytesIO(pdf)).pages
        lines = {}

        def visit(text, cm, tm, font, size, lines=lines):
            # A line comes in pieces that share its baseline, in PDF points from the foot of the page.
            y = round(tm[4] * cm[1] + tm[5] * cm[3] + cm[5], 2)
            lines[y] = lines.get(y, '') + text

        page.extract_text(visitor_text=visit)
        baselines = {
            index: y
            for y, text in lines.items()
            for index in [1, 2]
            if f'Pair{index:03d}translation.' in ''.join(text.split())
        }
        # From the heading's translation to the next passage's, in CSS pixels.
        distance[pair] = (baselines[1] - baselines[2]) * 4 / 3
        content = publication_docx.render(document, current, docx_fonts(current, fonts))
        word = docx.Document(io.BytesIO(content))
        after[pair] = {
            p.text: p.paragraph_format.space_after.pt for p in word.paragraphs if p.text.startswith('Pair ')
        }
    # Within 0 leaves the heading's translation 18 px above its Tibetan, Within 24 leaves 24 px.
    assert abs(distance[24] - distance[0] - (24 - rise['h1'])) < 0.75, distance
    assert after == {
        0: {'Pair 001 translation.': rise['h1'] * 0.75, 'Pair 002 translation.': rise['body'] * 0.75},
        24: {'Pair 001 translation.': 18, 'Pair 002 translation.': 18},
    }


def test_pdf_requires_a_full_page_for_bilingual_pairs(published, tmp_path):
    import io

    from pypdf import PdfReader

    from kanava.publication_pdf import render
    from kanava.publication_render import render_html

    doc = capture(published, layout='target_phonetics_source')
    services, *_ = published
    text = '\n'.join(f'Line {i:03d}: The expanse of reality ā ś ṇ.' for i in range(60))
    unit = doc.units[0].model_copy(update={'target_text': text, 'target_marks': []})
    doc = doc.model_copy(
        update={'units': [unit]}
    )  # Explicit renderer fixture; never written as an accepted translation.
    with services.workspace.repo.connection() as db:
        style = services.workspace.repo.document(db, doc.style_profile_ref)
        style['values'].update(
            {'running-header': 'none', 'running-footer': 'edition', 'page-numbers': 'center'}
        )
        fonts = {font.filename: services.workspace.repo.content(db, font.content_ref) for font in doc.fonts}
    with pytest.raises(KanavaError) as error:
        render(render_html(doc, style, fonts, for_pdf=True))
    assert error.value.code == 'PUBLICATION_PAIR_TOO_TALL'
    assert 'Passage 1' in str(error.value)
    single_language = doc.model_copy(update={'layout': 'target_phonetics'})
    pdf, runtime = render(render_html(single_language, style, fonts, for_pdf=True))
    reader = PdfReader(io.BytesIO(pdf))
    assert len(reader.pages) >= 3
    pages = [page.extract_text() for page in reader.pages]
    extracted = '\n'.join(pages)
    for i in range(60):
        assert extracted.count(f'Line {i:03d}:') == 1
    assert 'bö yik.' in extracted
    # PDF text extraction can insert a space between adjacent glyphs.
    edition = ''.join(doc.edition_name.split())
    for number, page_text in enumerate(pages, 1):
        assert f'{edition}·{number}' in ''.join(page_text.split())
    assert runtime['network'] == 'disabled' and runtime['engine_version']
    (tmp_path / 'long-unit.pdf').write_bytes(pdf)


def test_pdf_failure_keeps_a_multiformat_publication_absent(published, monkeypatch):
    from kanava import publication_pdf
    from kanava.contracts import PublicationRender

    services, project, _ = published
    doc = capture(published)
    monkeypatch.setattr(publication_pdf.shutil, 'which', lambda name: None)
    with pytest.raises(KanavaError) as exc:
        services.publications.render(
            project['project']['project_id'],
            PublicationRender(document_id=doc.document_id, formats=['html', 'pdf']),
            'render',
        )
    assert exc.value.code == 'RENDERER_UNAVAILABLE'
    assert services.publications.list(project['project']['project_id']) == []


def test_running_header_cannot_escape_the_standalone_style_element(published):
    from bs4 import BeautifulSoup

    from kanava.publication_render import render_html

    services, *_ = published
    doc = capture(published, include_metadata=True).model_copy(
        update={'title': '</style><script>alert(1)</script>'}
    )
    with services.workspace.repo.connection() as db:
        style = services.workspace.repo.document(db, doc.style_profile_ref)
        style['values']['running-header'] = 'title'
        fonts = {font.filename: services.workspace.repo.content(db, font.content_ref) for font in doc.fonts}
    soup = BeautifulSoup(render_html(doc, style, fonts), 'html.parser')
    assert 'alert(1)' in soup.style.string
    assert not soup.select('script')
    assert soup.select_one('.title').get_text() == doc.title


def test_publication_history_and_preview_expose_only_retained_content(published):
    from kanava.contracts import PublicationRender

    services, project, _ = published
    doc = capture(published)
    snapshot = services.publications.render(
        project['project']['project_id'], PublicationRender(document_id=doc.document_id), 'web-preview'
    )
    app = create_app(services.workspace.repo.directory, allowed_hosts={'testserver'}, enable_workers=False)
    with TestClient(app) as client:
        history = client.get(f"/api/projects/{project['project']['project_id']}/publication-history").json()
        assert len(history) == 1 and history[0]['document']['document_id'] == doc.document_id
        assert history[0]['unit_count'] == 2 and history[0]['ready_count'] == 0
        assert history[0]['snapshot']['publication_id'] == snapshot.publication_id
        preview = client.get(f'/api/publications/{snapshot.publication_id}/preview')
        assert preview.status_code == 200
        assert preview.content == services.publications.output(snapshot.publication_id, 'html')[1]
        assert "frame-ancestors 'self'" in preview.headers['content-security-policy']
        assert "font-src data:" in preview.headers['content-security-policy']
        assert 'sandbox allow-same-origin' in preview.headers['content-security-policy']
        assert 'allow-scripts' not in preview.headers['content-security-policy']
        assert 'content-disposition' not in preview.headers
        assert "frame-ancestors 'none'" in client.get('/api/health').headers['content-security-policy']


def test_saved_publication_preview_and_deletion_without_html_output(published):
    from bs4 import BeautifulSoup

    from kanava.contracts import PublicationRender

    services, _, _ = published
    document = capture(published)
    snapshot = services.publications.render(
        document.project_id,
        PublicationRender(document_id=document.document_id, formats=['text']),
        'text-only',
    )
    url = f'/api/publications/{snapshot.publication_id}'
    app = create_app(services.workspace.repo.directory, allowed_hosts={'testserver'}, enable_workers=False)
    with TestClient(app) as client:
        response = client.get(url + '/preview')
        assert response.status_code == 200
        soup = BeautifulSoup(response.content, 'html.parser')
        assert not soup.select('.title,.meta')
        assert [node.get_text() for node in soup.select('.unit .source')] == [
            u.source_text for u in document.units
        ]
        assert client.get(url + '/outputs/html').status_code == 404
        for _ in range(2):
            removed = client.delete(
                url, headers={'X-Kanava-Client': 'local', 'X-Operation-Id': 'delete-text'}
            )
            assert removed.status_code == 200 and removed.json()['deleted']
        assert client.get(url + '/preview').status_code == 404
        assert client.get(url + '/outputs/text').status_code == 404
        assert client.get(f'/api/projects/{document.project_id}/publication-history').json() == []
    assert Services(services.workspace.repo.directory).publications.list(document.project_id) == []


def test_reader_publication_requires_final_and_resumes_a_github_branch(published, monkeypatch):
    from types import SimpleNamespace

    import httpx

    from kanava import reader_publication
    from kanava.contracts import PublicationRender

    services, _, _ = published
    draft = capture(published)
    ready(published)
    final = capture(published, 'capture-final', mode='final')

    def save(document):
        return services.publications.render(
            document.project_id,
            PublicationRender(document_id=document.document_id, formats=['text']),
            f'render-{document.mode}',
        )

    draft_snapshot, snapshot = save(draft), save(final)
    branch = f'kanava/publish-{snapshot.publication_id}'
    plain_token = 'fixture-token-not-for-output'
    remote = {'branch': False, 'attempts': 0}
    uploads = {}

    def github(request):
        assert request.url.host == 'api.github.com'
        assert request.headers['Authorization'] == 'Bearer ' + plain_token
        path = request.url.path.removeprefix('/repos/Lotus-King-Research/Reader')
        if request.method == 'GET':
            if path == '/pulls':
                assert request.url.params['head'] == 'Lotus-King-Research:' + branch
                return httpx.Response(200, json=[])
            if path == f'/git/ref/heads/{branch}':
                return (
                    httpx.Response(200, json={'object': {'sha': 'branch-sha'}})
                    if remote['branch']
                    else httpx.Response(404)
                )
            if path == '/git/ref/heads/main':
                return httpx.Response(200, json={'object': {'sha': 'main-sha'}})
            if path == '/git/commits/main-sha':
                return httpx.Response(200, json={'tree': {'sha': 'main-tree'}})
            if path == '/git/commits/branch-sha':
                return httpx.Response(200, json={'message': remote['message']})
            assert request.url.params['ref'] == 'main-sha'
            assert request.headers['Accept'] == 'application/vnd.github.raw+json'
            if path == '/contents/public/reader-config.json':
                return httpx.Response(200, content=b'{"works":[{"id":"existing"}]}')
            assert path == '/contents/public/index.html'
            return httpx.Response(
                200, content=b'<script id="reader-config" type="application/json">{}</script>'
            )
        data = json.loads(request.content)
        if path == '/git/trees':
            assert not uploads and data['base_tree'] == 'main-tree'
            uploads.update({file['path']: file['content'] for file in data['tree']})
            return httpx.Response(201, json={'sha': 'new-tree'})
        if path == '/git/commits':
            assert data['parents'] == ['main-sha'] and data['tree'] == 'new-tree'
            remote['message'] = data['message']
            return httpx.Response(201, json={'sha': 'branch-sha'})
        if path == '/git/refs':
            assert data == {'ref': f'refs/heads/{branch}', 'sha': 'branch-sha'} and not remote['branch']
            remote['branch'] = True
            return httpx.Response(201, json=data)
        assert path == '/pulls' and data['head'] == branch and data['base'] == 'main' and not data['draft']
        remote['attempts'] += 1
        return httpx.Response(503) if remote['attempts'] == 1 else httpx.Response(201, json={'number': 42})

    def client(**kwargs):
        return httpx.Client(transport=httpx.MockTransport(github), **kwargs)

    monkeypatch.setattr(
        reader_publication, 'httpx', SimpleNamespace(Client=client, RequestError=httpx.RequestError)
    )
    native = create_app(services.workspace.repo.directory, allowed_hosts={'testserver'}, enable_workers=False)
    with TestClient(native) as app:
        headers = {'X-Kanava-Client': 'local', 'X-Operation-Id': 'reader-publication'}
        body = {'github_token': plain_token, 'restricted': True}
        assert (
            app.post(
                f'/api/publications/{draft_snapshot.publication_id}/reader', headers=headers, json=body
            ).status_code
            == 409
        )
        path = f'/api/publications/{snapshot.publication_id}/reader'
        assert app.post(path, headers=headers, json=body).status_code == 502
        result = app.post(path, headers=headers, json=body)
        assert result.status_code == 200
        assert result.json()['pull_request_url'] == 'https://github.com/Lotus-King-Research/Reader/pull/42'
        assert app.post(path, headers=headers, json=body).json() == result.json()
        history = app.get(f'/api/projects/{final.project_id}/publication-history')
        assert history.json()[0]['reader_publication'] == result.json()
        assert plain_token not in result.text + history.text
    assert remote['attempts'] == 2 and len(uploads) == 5
    original, published_work = json.loads(uploads['public/reader-config.json'])['works']
    assert original == {'id': 'existing'} and published_work['restricted']
    assert uploads['public/reader-config.json'] in uploads['public/index.html']
    assert (
        '?work=existing' in uploads['public/sitemap.xml']
        and published_work['id'] not in uploads['public/sitemap.xml']
    )
    for role, name in [('source', 'source.md'), ('english', 'translation.md')]:
        path = published_work[role + 'Url'].split('/main/', 1)[1]
        assert path.endswith('/' + name) and 'schema: paired-text/2' in uploads[path]
    source, english = [text for path, text in uploads.items() if path.endswith('.md')]

    def pair_ids(text):
        return [line.split()[2] for line in text.splitlines() if line.startswith('<!-- pair:')]

    assert pair_ids(source) == pair_ids(english) and len(pair_ids(source)) == len(final.units)
    assert 'བོད་ ཡིག།' in source and r'Tibetan text\.' in english
