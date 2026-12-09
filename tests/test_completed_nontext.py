"""Core adapter boundary, native nontext objects and immutable resource regression tests."""

import base64
import copy
import io
import sys
import types
import zipfile

import pytest
import test_completed_packages as blazing
import test_hosted as hosted_tests
from fastapi.testclient import TestClient
from test_completed_packages import counts, file, imported

from kanava.api import create_app
from kanava.backups import audit_database
from kanava.completed_contracts import CompletedPackage
from kanava.completed_packages import audit_completed_packages, package_identity
from kanava.completed_validation import validate
from kanava.contracts import Manifest, PublicationRender, PublicationRequest, ReadingWindow, SegmentProposal
from kanava.errors import KanavaError
from kanava.integrity import digest, json_bytes, validate_manifest

client = blazing.client
package = blazing.package
hosted = hosted_tests.hosted

PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII='
)


@pytest.fixture
def mapped(package, monkeypatch):
    """An explicit adapter-result fixture; real series extraction has separate ownership."""
    checked = validate(CompletedPackage.model_validate(package))
    package['manifest'].update(adapter='root-v1', local_context=['book.md'])
    package['files'] += [
        file('image.png', PNG),
        file('book.md', 'Local instructions, independent of shared policy.'),
        file('active.svg', '<svg onload="alert(1)"></svg>'),
    ]
    checked['files'].update(
        {
            'image.png': PNG,
            'book.md': b'Local instructions, independent of shared policy.',
            'active.svg': b'<svg onload="alert(1)"></svg>',
        }
    )
    pairs = []
    for i, (kind, text) in enumerate(
        [
            ('image', ''),
            ('empty', ''),
            ('empty', '\n'),
            ('metadata', ' \t\n'),
            ('graphic', 'ཨ།'),
            ('text', '  བོད།\n'),
        ],
        1,
    ):
        pid = f'EXTERNAL-{i:06d}'
        pairs.append(
            {
                'id': pid,
                'source': text,
                'source_sha256': digest(text),
                'golden': [f'G{i}'],
                'role': 'source_annotation_anchor' if kind == 'empty' else 'original-role',
                'format': 'prose',
                'source_container': {'markdown': text, 'slice_start': i, 'slice_end': i + len(text)},
                'target_container': {'markdown': 'English.'},
                'target': {
                    'text': 'English.',
                    'marks': [],
                    'calls': [{'note_id': 'N-1', 'offset': 2}, {'note_id': 'N-1', 'offset': 4}],
                },
                'source_content': {
                    'kind': kind,
                    'external_pair_id': pid,
                    'role': 'source_annotation_anchor' if kind == 'empty' else 'original-role',
                    'roles': ['original-role'],
                    'chapter': 1,
                    'part': None,
                    'heading': 'Chapter One' if i == 1 else 'Closing' if i == 6 else None,
                    'assets': [{'path': 'image.png', 'sha256': digest(PNG), 'alt': 'Original facsimile'}]
                    if kind in {'image', 'graphic'}
                    else [],
                },
            }
        )
    checked['pairs'] = pairs
    checked['notes'] = [
        {
            'id': nid,
            'pairs': [] if nid == 'PROJECT' else [p['id'] for p in pairs],
            'golden_objects': [],
            'category': 'uncertainty',
            'status': 'open-review-flag',
            'original': {'exact': '<b>untrusted original</b>', 'history': ['old', 'current']},
            'body': 'Retained note <script>alert(1)</script>',
            'body_marks': [{'start': 0, 'end': 8, 'kind': 'bold'}],
            'asset_paths': ['image.png', 'active.svg'],
        }
        for nid in ['N-1', 'PROJECT']
    ]
    checked['summary'].update(pairs=6, golden_objects=6, notes=2, note_bindings=6, inline_note_calls=12)
    package['manifest']['pair_ids'] = [p['id'] for p in pairs]
    # The adapter's responsibility ends at this checked dict. Core must not rewrite it.
    monkeypatch.setattr('kanava.completed_packages.validate', lambda _: copy.deepcopy(checked))
    return package, checked


def test_manifest_defaults_keep_blazing_identity_and_dispatch(package, monkeypatch):
    old = digest(
        json_bytes(
            {
                'manifest': package['manifest'],
                'files': sorted(
                    [{'path': f['path'], 'sha256': f['sha256']} for f in package['files']],
                    key=lambda f: f['path'],
                ),
            }
        )
    )
    parsed = CompletedPackage.model_validate(package)
    assert package_identity(parsed) == old
    assert parsed.manifest.model_dump() == package['manifest']
    package['manifest'].update(adapter='blazing-v1', local_context=[])
    assert package_identity(CompletedPackage.model_validate(package)) == old
    fake = types.ModuleType('kanava.completed_series')
    sentinel = {'adapter': 'called'}
    fake.validate_series = lambda _: sentinel
    monkeypatch.setitem(sys.modules, 'kanava.completed_series', fake)
    package['manifest']['adapter'] = 'root-v1'
    assert validate(CompletedPackage.model_validate(package)) is sentinel


def test_native_nontext_notes_policy_windows_and_restore(client, mapped, tmp_path):
    package, checked = mapped
    result = imported(client, package)
    assert imported(client, package, 'retry') == result
    assert counts(client)['jobs'] == counts(client)['heads'] == counts(client)['ready'] == 0
    s, eid = client.app.state.services, result['edition_id']
    project = client.get('/api/projects/' + result['project_id']).json()
    assert len(project['editions']) == 1 and project['editions'][0]['target_language'] == 'en'
    response = client.post(f'/api/editions/{eid}/editing-window', json={'segment_ids': list(range(1, 7))})
    assert response.status_code == 200, response.text
    for row, unit, pair in zip(
        response.json()['rows'], response.json()['units'], checked['pairs'], strict=True
    ):
        assert row['segment']['source_text'] == pair['source']
        assert row['segment']['source_content'] == unit['source_content'] == pair['source_content']
        assert row['draft']['alignment'] is None and row['head'] is None and not unit['ready']
    notes = s.annotations.list(result['project_id'])
    assert len(notes) == 2
    assert {n['anchor_status'] for n in notes} == {'project', 'attached'}
    for note in notes:
        assert note['body'] == checked['notes'][0]['body'] and note['body_marks'][0]['kind'] == 'bold'
        assert note['state'] == 'open' and note['actor'] == 'completed-package-import'
        assert len(note['assets']) == 2
    with s.workspace.repo.connection() as db:
        policy, _ = s.workspace.repo.entity(db, result['policy_id'], kind='policy')
        assert policy['guidelines'] == checked['policy'].guidelines.model_dump()
        effective = s.policies.effective(db, s.workspace.edition(db, eid))
        assert len(effective['collections']) == 2
        assert any(
            c['scope'] == 'project' and c['guidelines']['context'] == checked['files']['book.md'].decode()
            for c in effective['collections']
        )
        for note in notes:
            assert s.workspace.repo.document(db, note['imported_note_ref']) == next(
                n for n in checked['notes'] if n['id'] == note['imported_note_id']
            )
        for mapping in result['mappings']:
            assert (
                len(s.workspace.repo.document(db, mapping['baseline_ref'])['extracted_payload']['calls']) == 2
            )
    index = s.reading.index(eid)
    assert index['items'][0]['source_content']['heading'] == 'Chapter One'
    assert index['items'][-1]['source_content']['heading'] == 'Closing'
    audit_database(s.workspace.repo.path)
    from test_backups import completed, upload

    backup = completed(s.backups, s.backups.enqueue('backup'))
    destination = tmp_path / 'restored'
    completed(
        s.backups,
        s.backups.enqueue(
            'restore', upload_id=upload(s.backups, backup['archive_path']), destination=str(destination)
        ),
    )
    with TestClient(
        create_app(destination, enable_workers=False, allowed_hosts=['testserver']),
        headers={'X-Kanava-Client': 'agent-cli'},
    ) as other:
        assert (
            other.get(f'/api/completed-packages/{result["package_id"]}/export').json()['manifest']
            == package['manifest']
        )
        assert (
            other.post(f'/api/editions/{eid}/editing-window', json={'segment_ids': list(range(1, 7))}).json()
            == response.json()
        )


@pytest.mark.parametrize(
    'damage',
    [
        'image-text',
        'empty-text',
        'text-empty',
        'asset-hash',
        'active-image',
        'note-mark',
        'missing-note-asset',
    ],
)
def test_nontext_boundary_rejects_before_writes(client, mapped, damage):
    package, checked = mapped
    pair = checked['pairs'][0]
    if damage == 'image-text':
        pair['source'] = 'fake Tibetan'
    elif damage == 'empty-text':
        checked['pairs'][1]['source'] = 'fake Tibetan'
    elif damage == 'text-empty':
        pair['source_content']['kind'] = 'text'
    elif damage == 'asset-hash':
        pair['source_content']['assets'][0]['sha256'] = '0' * 64
    elif damage == 'active-image':
        pair['source_content']['assets'] = [
            {'path': 'active.svg', 'sha256': digest(checked['files']['active.svg']), 'alt': 'unsafe'}
        ]
    elif damage == 'note-mark':
        checked['notes'][0]['body_marks'][0]['end'] = 10000
    else:
        checked['notes'][0]['asset_paths'].append('missing.png')
    before = counts(client)
    for endpoint, body in [('inspect', package), ('import', {'operation_id': 'bad', 'package': package})]:
        response = client.post('/api/completed-packages/' + endpoint, json=body)
        assert 400 <= response.status_code < 500, response.text
    assert counts(client) == before


def test_scoped_manifest_partition_and_no_empty_model_proposals(client, mapped):
    package, _ = mapped
    result = imported(client, package)
    w = client.app.state.services.workspace
    with w.repo.connection() as db:
        version = w.version(db, result['text_version_id'])
        manifest, _ = w.manifest(db, result['text_version_id'])
    validate_manifest(version, manifest)
    assert [(s.source_start, s.source_end) for s in manifest.segments[:3]] == [(0, 0), (2, 2), (4, 5)]
    for index in [0, 1, 2, 3]:
        damaged = Manifest.model_validate(manifest.model_dump())
        damaged.segments[index].source_content = None
        with pytest.raises(KanavaError):
            validate_manifest(version, damaged)
    damaged = Manifest.model_validate(manifest.model_dump())
    damaged.source_parts[0].kind = 'separator'
    damaged.source_parts[0].segment_id = None
    with pytest.raises(KanavaError):
        validate_manifest(version, damaged)
    with pytest.raises(ValueError):
        SegmentProposal(
            text='',
            type='prose',
            formatting='body',
            list_item_id=None,
            boundary_uncertain=False,
            boundary_reason=None,
        )


def test_draft_publication_embeds_only_inert_images_and_original_metadata(client, mapped):
    package, _ = mapped
    result = imported(client, package)
    s = client.app.state.services
    request = PublicationRequest(
        source_edition_id=result['source_edition_id'],
        translation_edition_id=result['edition_id'],
        annotation_types=['editorial'],
    )
    document = s.publications.capture(result['project_id'], request, 'capture')
    with pytest.raises(KanavaError, match='Final publication'):
        s.publications.capture(result['project_id'], request.model_copy(update={'mode': 'final'}), 'final')
    preview = s.publications.preview(result['project_id'], request)
    assert 'data:image/png;base64,' in preview['html'] and '<script>' not in preview['html']
    output = s.publications.render(
        result['project_id'],
        PublicationRender(document_id=document.document_id, formats=['html', 'text', 'docx']),
        'render',
    )
    saved = client.get(f'/api/publications/{output.publication_id}/preview')
    assert saved.status_code == 200
    assert 'img-src data:' in saved.headers['content-security-policy']
    assert 'sandbox allow-same-origin' in saved.headers['content-security-policy']
    assert 'allow-scripts' not in saved.headers['content-security-policy']
    with s.workspace.repo.connection() as db:
        raw = {o.format: s.workspace.repo.content(db, o.content_ref) for o in output.outputs}
    assert b'EXTERNAL-000001' in raw['html'] and b'Chapter One' in raw['html'] and b'Closing' in raw['html']
    assert b'&lt;script&gt;' in raw['html'] and b'<svg' not in raw['html']
    with zipfile.ZipFile(io.BytesIO(raw['docx'])) as archive:
        assert any(n.startswith('word/media/') for n in archive.namelist())
        assert b'Chapter One' in archive.read('word/document.xml')
    for path in [
        f'/api/artifacts/{digest(PNG)}',
        f'/api/completed-packages/{result["package_id"]}/files/image.png',
    ]:
        response = client.get(path)
        assert response.content == PNG and response.headers['content-type'] == 'image/png'
        assert response.headers['x-content-type-options'] == 'nosniff'
    for path in [
        f'/api/artifacts/{digest(b"<svg onload=\"alert(1)\"></svg>")}',
        f'/api/completed-packages/{result["package_id"]}/files/active.svg',
    ]:
        response = client.get(path)
        assert response.headers['content-type'] == 'application/octet-stream'
        assert response.headers['content-disposition'] == 'attachment'
        assert 'sandbox' in response.headers['content-security-policy']


@pytest.mark.parametrize(
    ('layout', 'includes_source'),
    [
        ('target', False),
        ('target_phonetics', False),
        ('target_source', True),
    ],
)
def test_text_publication_lists_source_images_only_with_the_source(client, mapped, layout, includes_source):
    package, _ = mapped
    result = imported(client, package)
    publications = client.app.state.services.publications
    request = PublicationRequest(
        source_edition_id=result['source_edition_id'],
        translation_edition_id=result['edition_id'],
        layout=layout,
    )
    document = publications.capture(result['project_id'], request, 'capture')
    snapshot = publications.render(
        result['project_id'],
        PublicationRender(document_id=document.document_id, formats=['text', 'markdown']),
        'render',
    )
    for format_, path in [('text', 'image.png'), ('markdown', r'image\.png')]:
        text = publications.output(snapshot.publication_id, format_)[1].decode()
        assert 'Chapter One' in text
        assert (path in text) == includes_source
        assert (digest(PNG) in text) == includes_source


def test_backup_rejects_changed_source_metadata(client, mapped):
    package, checked = mapped
    imported(client, package)
    repo = client.app.state.services.workspace.repo
    # A changed adapter interpretation must not silently validate old native metadata.
    checked['pairs'][0]['source_content']['heading'] = 'invented'
    with repo.connection() as db, pytest.raises(KanavaError, match='differs from the original input'):
        audit_completed_packages(db)


def test_hosted_source_assets_are_account_bound_and_keep_inert_preview_policy(hosted, mapped):
    _, http, _, _ = hosted
    package, _ = mapped
    asset_path = f'/api/artifacts/{digest(PNG)}'
    assert http.get(asset_path).status_code == 401
    hosted_tests.login(http)
    headers = {'Origin': hosted_tests.ORIGIN, 'X-Kanava-Client': 'browser', 'X-Operation-Id': 'core-import'}
    result = http.post(
        '/api/completed-packages/import', headers=headers, json={'operation_id': 'import', 'package': package}
    )
    assert result.status_code == 200, result.text
    result = result.json()
    assert http.get(asset_path).content == PNG
    assert 'sandbox' in http.get(asset_path).headers['content-security-policy']
    doc = http.post(
        f'/api/projects/{result["project_id"]}/publication-documents',
        headers=headers,
        json={
            'source_edition_id': result['source_edition_id'],
            'translation_edition_id': result['edition_id'],
        },
    )
    assert doc.status_code == 200, doc.text
    rendered = http.post(
        f'/api/projects/{result["project_id"]}/publications',
        headers={**headers, 'X-Operation-Id': 'render'},
        json={'document_id': doc.json()['document_id'], 'formats': ['html']},
    )
    assert rendered.status_code == 200, rendered.text
    preview_path = f'/api/publications/{rendered.json()["publication_id"]}/preview'
    policy = http.get(preview_path).headers['content-security-policy']
    assert "default-src 'none'" in policy and 'img-src data:' in policy
    assert 'sandbox allow-same-origin' in policy and 'allow-scripts' not in policy
    hosted_tests.login(http, 'second')
    assert http.get(asset_path).status_code == http.get(preview_path).status_code == 404


def test_core_scale_2667_pairs_2597_notes(client, mapped):
    package, checked = mapped
    template = copy.deepcopy(checked['pairs'][-1])
    pairs = []
    for i in range(2667):
        pair = copy.deepcopy(template)
        pair['id'] = f'SCALE-{i:06d}'
        pair['source_content']['external_pair_id'] = pair['id']
        pair['source_content']['heading'] = None
        pairs.append(pair)
    checked['pairs'] = pairs
    package['manifest']['pair_ids'] = [p['id'] for p in pairs]
    note = copy.deepcopy(checked['notes'][0])
    note['asset_paths'] = []
    checked['notes'] = [
        {**note, 'id': f'NOTE-{i}', 'pairs': [pairs[i]['id'], pairs[i + 1]['id']]} for i in range(2597)
    ]
    checked['summary'].update(pairs=2667, notes=2597, note_bindings=5194)
    result = imported(client, package)
    assert len(result['mappings']) == 2667 and len(result['note_mappings']) == 2597
    s = client.app.state.services
    window = s.reading.window(result['edition_id'], ReadingWindow(segment_ids=[1, 2, 2667]))
    assert len(window['units']) == 3 and len(window['annotations']) == 2
    assert counts(client)['jobs'] == counts(client)['ready'] == counts(client)['heads'] == 0


def _source_draft(s, project_id, operation):
    from kanava.contracts import SourceDraftOpen

    with s.workspace.repo.connection() as db:
        source = next(e for e in s.workspace.repo.entities(db, 'source_edition', project_id))
    return source, s.source_editing.open(
        source['source_edition_id'],
        SourceDraftOpen(operation_id=operation, base_text_version_id=source['active_text_version_id']),
    )


def test_finishing_a_source_edit_keeps_every_original_object(client, mapped):
    """
    A one-character correction keeps images, empty and graphic objects and every object's identity (#121).
    """
    from kanava.contracts import SourceDraftAction, SourceDraftSave, SourcePassageEdit

    package, checked = mapped
    result = imported(client, package)
    s = client.app.state.services
    source, draft = _source_draft(s, result['project_id'], 'nontext-open')
    with s.workspace.repo.connection() as db:
        before, _ = s.workspace.manifest(db, source['active_text_version_id'])
    draft = s.source_editing.save(
        draft['source_draft_id'],
        SourceDraftSave(
            operation_id='nontext-save',
            client_id='one',
            expected_revision=draft['entity_version'],
            reason='Correct one letter',
            passages=[SourcePassageEdit(segment_id=6, text='  བོད་།\n')],
        ),
    )
    finished = s.source_editing.finish(
        draft['source_draft_id'],
        SourceDraftAction(operation_id='nontext-finish', expected_revision=draft['entity_version']),
    )
    version = finished['source_edition']['active_text_version_id']
    with s.workspace.repo.connection() as db:
        after, _ = s.workspace.manifest(db, version)
        lineage = s.workspace.repo.document(
            db, s.workspace.repo.setting(db, version, 'source_lineage')[0]['lineage_ref']
        )
    assert len(after.segments) == len(before.segments) == 6
    assert [seg.source_content for seg in after.segments] == [seg.source_content for seg in before.segments]
    assert [seg.source_text for seg in after.segments] == ['', '', '\n', ' \t\n', 'ཨ།', '  བོད་།\n']
    assert after.segments[0].source_content.assets[0].sha256 == digest(PNG)
    assert [entry['relation'] for entry in lineage['entries']] == ['unchanged'] * 5 + ['edited']
    index = s.reading.index(next(e['translation_edition_id'] for e in finished['editions']))
    assert index['items'][0]['source_content']['heading'] == 'Chapter One' and index['total'] == 6


@pytest.mark.parametrize(
    'change', ['edit-image', 'split-object', 'join-objects', 'blank-object', 'empty-object']
)
def test_source_edits_that_would_break_an_original_object_are_refused(client, mapped, change):
    from kanava.contracts import SourceDraftSave, SourcePassageEdit

    package, _ = mapped
    result = imported(client, package)
    s = client.app.state.services
    _, draft = _source_draft(s, result['project_id'], 'refuse-open-' + change)
    request = {
        'edit-image': {'passages': [SourcePassageEdit(segment_id=1, text='ཀ')]},
        'split-object': {'passages': [SourcePassageEdit(segment_id=6, text='  བོད།\n', split_offsets=[3])]},
        'join-objects': {'join_after': [5]},
        # Removing an imported text object would drop its pair ID, wrappers and assets.
        'blank-object': {'passages': [SourcePassageEdit(segment_id=6, text='  \n')]},
        'empty-object': {'passages': [SourcePassageEdit(segment_id=6, text='')]},
    }[change]
    with pytest.raises(KanavaError) as refused:
        s.source_editing.save(
            draft['source_draft_id'],
            SourceDraftSave(
                operation_id='refuse-' + change,
                client_id='one',
                expected_revision=draft['entity_version'],
                reason='Change the object',
                **request,
            ),
        )
    assert refused.value.code == 'PARTITION_INVALID'


def test_the_source_draft_index_marks_each_original_object_as_fixed(client, mapped):
    (
        """The editor offers no split or join of an original object; its draft index says which passages """
        "are objects (#222)."
    )
    package, _ = mapped
    result = imported(client, package)
    s = client.app.state.services
    _, draft = _source_draft(s, result['project_id'], 'fixed-open')
    index = s.source_editing.index(draft['source_draft_id'])
    with s.workspace.repo.connection() as db:
        manifest, _ = s.workspace.manifest(db, draft['base_text_version_id'])
    objects = {segment.segment_id for segment in manifest.segments if segment.source_content}
    assert (
        objects and {item['segment_id'] for item in index['items'] if item.get('fixed_boundaries')} == objects
    )
