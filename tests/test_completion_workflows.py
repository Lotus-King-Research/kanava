"""Exact-identity and recovery checks for the completion workbench."""

import pytest
from fastapi.testclient import TestClient

from kanava.api import Services, create_app
from kanava.backups import audit_database
from kanava.completion_contracts import (
    AnnotationReattach,
    BibliographySave,
    EditionDuplicate,
    EditionUpdate,
    LanguageCreate,
    ProjectManage,
    VariantDraft,
    WitnessSave,
    WorkspacePreferences,
    WorkspaceSave,
)
from kanava.contracts import AnnotationInput, AnnotationSave, DraftSave, Reference, Variant
from kanava.errors import KanavaError
from kanava.passages import Passages
from scripts.serve_test import seed


@pytest.fixture
def project(tmp_path):
    services = Services(tmp_path / 'library')
    data = seed(services)
    return services, data, data['project']['project_id'], data['editions'][0]['translation_edition_id']


def save_note(s, pid, aid, note, revision=0, op=None):
    return s.annotations.save(
        pid,
        aid,
        AnnotationSave(operation_id=op or aid + str(revision), expected_revision=revision, annotation=note),
    )


@pytest.fixture
def editorial_client(project):
    app = create_app(project[0].workspace.repo.directory, enable_workers=False)
    with TestClient(app, base_url='http://localhost', headers={'X-Kanava-Client': 'test'}) as client:
        yield client


def test_duplicate_is_independent_unready_and_replay_safe(project):
    s, p, pid, eid = project
    summary = s.management.edition_summary(eid)
    request = EditionDuplicate(
        operation_id='copy',
        client_id='test',
        expected_version=1,
        expected_content_hash=summary['content_hash'],
        name='Working copy',
    )
    result = s.management.duplicate(eid, request)
    assert s.management.duplicate(eid, request) == result
    new_id = result['edition']['translation_edition_id']
    assert result['copied_drafts'] == 4 and result['ready_marks_copied'] == 0
    state = s.editor.state(new_id, 1)
    assert state['head'] is None and state['draft']['text'] == 'Tibetan text.'
    assert not state['draft']['alignment_valid'] and not state['ready']
    assert s.editor.state(eid, 1)['head']['revision'] == 1
    assert result['edition']['parent_edition_id'] == eid
    audit_database(s.workspace.repo.path)


def test_duplicated_draft_can_be_aligned_and_committed_with_its_source_record(project):
    s, _, _, eid = project
    app = create_app(s.workspace.repo.directory, enable_workers=False)
    path = f'/api/editions/{eid}'
    with TestClient(app, base_url='http://127.0.0.1:8743', headers={'X-Kanava-Client': 'test'}) as client:
        parent = client.get(path + '/segments/1').raise_for_status().json()['head']
        summary = client.get(path + '/summary').raise_for_status().json()
        result = (
            client.post(
                path + '/duplicate',
                json={
                    'operation_id': 'copy-for-commit',
                    'client_id': 'test',
                    'name': 'Working copy',
                    'expected_version': summary['edition']['entity_version'],
                    'expected_content_hash': summary['content_hash'],
                },
            )
            .raise_for_status()
            .json()
        )
        copied_id = result['edition']['translation_edition_id']
        passage = f'/api/editions/{copied_id}/segments/1'
        draft = client.get(passage).raise_for_status().json()['draft']
        saved = (
            client.put(
                passage + '/draft',
                json={
                    'operation_id': 'align-copy',
                    'client_id': 'test',
                    'expected_sequence': draft['sequence'],
                    'expected_parent_revision': 0,
                    'text': draft['text'],
                    'alignment': parent['alignment'],
                    'origin': draft['origin'],
                    'provenance_ref': draft['provenance_ref'],
                },
            )
            .raise_for_status()
            .json()
        )
        assert saved['alignment_valid']
        commit = {
            'operation_id': 'commit-copy',
            'expected_sequence': saved['sequence'],
            'expected_parent_revision': 0,
            'reason': 'Reviewed copied translation and its alignment',
        }
        response = client.post(passage + '/commit', json=commit)
        assert response.status_code == 200, response.json()
        assert client.post(passage + '/commit', json=commit).raise_for_status().json() == response.json()
        pair = response.json()['revision']
        assert pair['origin'] == 'memory_reuse' and pair['alignment'] == parent['alignment']

    with s.workspace.repo.connection() as db:
        change = s.workspace.repo.document(db, pair['change_record_ref'])
        assert change['lineage_ref'] == saved['provenance_ref']
        provenance = s.workspace.repo.document(db, change['lineage_ref'])
        assert provenance['kind'] == 'edition_duplication' and provenance['parent_edition_id'] == eid
        assert provenance['input_provenance_ref'] == draft['provenance_ref']
        assert provenance['source_record_id'] == parent['pair_revision_id']
        assert provenance['source_record_ref'] == s.workspace.repo.reference(db, parent['pair_revision_id'])


def test_duplicate_rejects_intervening_text_and_blank_copy_is_blank(project):
    s, p, pid, eid = project
    summary = s.management.edition_summary(eid)
    request = EditionDuplicate(
        operation_id='copy',
        client_id='test',
        expected_version=1,
        expected_content_hash=summary['content_hash'],
        name='Copy',
    )
    s.editor.save(
        eid,
        1,
        DraftSave(
            client_id='test',
            operation_id='typing',
            expected_sequence=0,
            expected_parent_revision=1,
            text='Changed text.',
        ),
    )
    with pytest.raises(KanavaError, match='changed'):
        s.management.duplicate(eid, request)
    request = request.model_copy(
        update={'expected_content_hash': s.management.edition_summary(eid)['content_hash'], 'mode': 'blank'}
    )
    result = s.management.duplicate(eid, request)
    assert result['copied_drafts'] == 0
    assert s.editor.state(result['edition']['translation_edition_id'], 1)['draft'] is None


def test_archive_restore_is_versioned_and_preserves_history(project):
    s, p, pid, eid = project
    archived = s.management.update_edition(
        eid, EditionUpdate(operation_id='archive', expected_version=1, name='Archived edition', archived=True)
    )
    assert archived['archived']
    with pytest.raises(KanavaError):
        s.management.update_edition(
            eid, EditionUpdate(operation_id='stale', expected_version=1, name='Stale')
        )
    restored = s.management.update_edition(
        eid, EditionUpdate(operation_id='restore', expected_version=2, name='Restored')
    )
    assert not restored['archived'] and s.editor.state(eid, 1)['head']['revision'] == 1
    with s.workspace.repo.connection() as db:
        item, version = s.workspace.repo.entity(db, pid, kind='project')
    archived_project = s.management.update_project(
        pid,
        ProjectManage(
            operation_id='archive-project', expected_version=version, title=item['title'], archived=True
        ),
    )
    assert archived_project['archived']
    assert s.management.edition_summary(eid)['accepted'] == 4


def test_language_starts_with_one_translation_and_workspace_is_portable(project):
    s, p, pid, eid = project
    source = p['source_edition']
    result = s.management.language(
        pid,
        LanguageCreate(
            operation_id='fr',
            language='fr',
            source_edition_id=source['source_edition_id'],
            expected_text_version_id=source['active_text_version_id'],
        ),
    )
    assert [(e['name'], e['target_language']) for e in result['editions']] == [('Translation', 'fr')]
    with pytest.raises(KanavaError):
        s.management.language(
            pid,
            LanguageCreate(
                operation_id='fr-again',
                language='fr',
                source_edition_id=source['source_edition_id'],
                expected_text_version_id=source['active_text_version_id'],
            ),
        )
    prefs = WorkspacePreferences(editionId=eid, inspector_width=600, searchQuery='བོད་')
    saved = s.management.preferences(pid, WorkspaceSave(expected_version=0, preferences=prefs))
    reopened = Services(s.workspace.repo.directory)
    assert reopened.management.preferences(pid) == saved
    with pytest.raises(KanavaError):
        s.management.preferences(pid, WorkspaceSave(expected_version=0, preferences=prefs))


def test_historical_target_note_can_be_edited_and_explicitly_reattached(project):
    s, p, pid, eid = project
    s.editor.save(
        eid,
        1,
        DraftSave(
            client_id='test',
            operation_id='repeat',
            expected_sequence=0,
            expected_parent_revision=1,
            text='😀 same same',
        ),
    )
    note = AnnotationInput(
        type='editorial',
        body='Second occurrence',
        anchor_side='target',
        draft_sequence=1,
        text_version_id=p['source_edition']['active_text_version_id'],
        segment_id=1,
        translation_edition_id=eid,
        revision=1,
        start=7,
        end=11,
        anchor_text='same',
    )
    first = save_note(s, pid, 'note', note)
    s.editor.save(
        eid,
        1,
        DraftSave(
            client_id='test',
            operation_id='later',
            expected_sequence=1,
            expected_parent_revision=1,
            text='😀 same changed',
        ),
    )
    second = save_note(s, pid, 'note', note.model_copy(update={'body': 'Check again'}), 1)
    assert second['annotation_revision'] == 2 and second['revision'] == 1
    assert second['anchor_ref'] == first['anchor_ref']
    assert s.editorial.notes(pid)['entries'][0]['anchor_status'] == 'unresolved'
    request = AnnotationReattach(
        operation_id='reattach',
        expected_revision=2,
        anchor=note.model_copy(update={'draft_sequence': 2, 'start': 2, 'end': 6}),
        reason='Explicitly choose the first occurrence now.',
    )
    attached = s.editorial.reattach(pid, 'note', request)
    assert s.editorial.reattach(pid, 'note', request) == attached
    assert attached['start'] == 2 and attached['body'] == 'Check again'
    assert attached['previous_anchor_ref'] and attached['annotation_revision'] == 3
    history = s.editorial.history(pid, 'note', limit=1)
    assert len(history['entries']) == 1 and history['next_before']
    assert (
        s.editorial.history(pid, 'note', before=history['next_before'])['entries'][1]['value']['start'] == 7
    )


def test_reply_lifecycle_cycles_and_stale_saves(project):
    s, p, pid, eid = project
    first = AnnotationInput(type='editorial', body='Question')
    save_note(s, pid, 'parent', first)
    reply = AnnotationInput(type='editorial', body='Reply', parent_annotation_id='parent')
    save_note(s, pid, 'reply', reply)
    with pytest.raises(KanavaError, match='cycle'):
        save_note(s, pid, 'parent', first.model_copy(update={'parent_annotation_id': 'reply'}), 1, 'cycle')
    saved = save_note(s, pid, 'parent', first.model_copy(update={'state': 'resolved'}), 1, 'resolve')
    assert saved['state'] == 'resolved'
    reopened = save_note(s, pid, 'parent', first, 2, 'reopen')
    assert reopened['state'] == 'open'
    with pytest.raises(KanavaError):
        save_note(s, pid, 'parent', first, 1, 'stale')


def test_witness_bibliography_and_variant_draft_retain_source(project):
    s, p, pid, eid = project
    reference = s.editorial.save_reference(
        pid,
        'ref',
        BibliographySave(
            operation_id='ref',
            expected_version=0,
            reference=Reference(
                title='Witness edition', locator='12a', passage='Actually supplied reference.'
            ),
        ),
    )
    s.editorial.save_witness(
        pid, 'witness', WitnessSave(operation_id='w', expected_version=0, siglum='D', reference_id='ref')
    )
    with pytest.raises(KanavaError, match='siglum'):
        s.editorial.save_witness(
            pid, 'duplicate', WitnessSave(operation_id='w2', expected_version=0, siglum='d')
        )
    source = p['source_edition']
    note = AnnotationInput(
        type='pedurma',
        body='Variant witness',
        text_version_id=source['active_text_version_id'],
        segment_id=1,
        start=0,
        end=4,
        anchor_text='བོད་',
        lemma='བོད་',
        reference_ids=[reference['reference_id']],
        variants=[Variant(witness_id='witness', witness='D', reading='ཆོས་', locator='12a')],
    )
    saved = save_note(s, pid, 'variant', note)
    assert saved['reference_refs'] and saved['witness_refs']
    request = VariantDraft(
        operation_id='variant-draft',
        client_id='test',
        expected_annotation_revision=1,
        source_edition_id=source['source_edition_id'],
        variant_index=0,
    )
    draft = s.editorial.variant_draft(pid, 'variant', request)
    assert s.editorial.variant_draft(pid, 'variant', request) == draft
    assert draft['passages'][0]['text'].startswith('ཆོས་')
    assert draft['working_source_edition_id'] != source['source_edition_id']
    assert s.editor.state(eid, 1)['segment']['source_text'] == 'བོད་ ཡིག།'
    assert s.editor.state(eid, 1)['head']['revision'] == 1
    audit_database(s.workspace.repo.path)


def test_witness_route_rejects_duplicate_sigla(project, editorial_client):
    _, _, pid, _ = project
    root = f'/api/projects/{pid}'
    body = {
        'operation_id': 'save-witness',
        'expected_version': 0,
        'siglum': 'D',
        'description': 'Derge edition.',
    }
    saved = editorial_client.put(root + '/witnesses/derge', json=body).raise_for_status().json()
    assert (saved['witness_id'], saved['siglum'], saved['entity_version']) == ('derge', 'D', 1)

    refused = editorial_client.put(
        root + '/witnesses/duplicate', json={**body, 'operation_id': 'duplicate-siglum', 'siglum': 'd'}
    )
    assert (refused.status_code, refused.json()['code']) == (409, 'WITNESS_CONFLICT')
    witnesses = (
        editorial_client.get(root + '/editorial/resources/witness').raise_for_status().json()['entries']
    )
    assert [witness['witness_id'] for witness in witnesses] == ['derge']


def test_note_reattachment_route_rejects_a_stale_note_revision(project, editorial_client):
    s, p, pid, _ = project
    note = AnnotationInput(
        type='editorial',
        body='Check this term.',
        text_version_id=p['source_edition']['active_text_version_id'],
        segment_id=1,
        start=0,
        end=4,
        anchor_text='བོད་',
    )
    first = save_note(s, pid, 'source-note', note)
    path = f'/api/projects/{pid}/annotations/source-note/reattach'
    anchor = note.model_copy(update={'start': 5, 'end': 8, 'anchor_text': 'ཡིག'})
    body = {
        'operation_id': 'reattach-source-note',
        'expected_revision': first['entity_version'],
        'anchor': anchor.model_dump(),
        'reason': 'Attach to the second word.',
    }
    refused = editorial_client.post(path, json={**body, 'expected_revision': first['entity_version'] + 1})
    assert (refused.status_code, refused.json()['code']) == (409, 'REVISION_CONFLICT')

    saved = editorial_client.post(path, json=body).raise_for_status().json()
    assert saved['anchor_text'] == 'ཡིག' and saved['body'] == note.body
    previous = (
        editorial_client.get(f"/api/artifacts/{saved['previous_anchor_ref']}").raise_for_status().json()
    )
    assert previous['anchor_ref'] == first['anchor_ref']


def test_variant_draft_route_requires_the_current_apparatus(project, editorial_client):
    s, p, pid, eid = project
    source = p['source_edition']
    note = AnnotationInput(
        type='pedurma',
        body='Alternate reading',
        text_version_id=source['active_text_version_id'],
        segment_id=1,
        start=0,
        end=4,
        anchor_text='བོད་',
        variants=[Variant(witness='D', reading='ཆོས་', locator='12a')],
    )
    saved = save_note(s, pid, 'variant-note', note)
    path = f'/api/projects/{pid}/annotations/variant-note/variant-draft'
    body = {
        'operation_id': 'apply-variant',
        'client_id': 'test',
        'expected_annotation_revision': saved['entity_version'],
        'source_edition_id': source['source_edition_id'],
        'variant_index': 0,
    }
    refused = editorial_client.post(
        path, json={**body, 'expected_annotation_revision': saved['entity_version'] + 1}
    )
    assert (refused.status_code, refused.json()['code']) == (409, 'REVISION_CONFLICT')

    draft = editorial_client.post(path, json=body).raise_for_status().json()
    assert draft['passages'][0]['text'] == 'ཆོས་ ཡིག།'
    passage = editorial_client.get(f'/api/editions/{eid}/segments/1').raise_for_status().json()
    assert passage['segment']['source_text'] == 'བོད་ ཡིག།'


def test_project_level_notes_and_resource_pages_are_bounded(project):
    s, p, pid, eid = project
    for i in range(5):
        save_note(s, pid, 'note-' + str(i), AnnotationInput(type='research', body='literal [term] ' + str(i)))
    page = s.editorial.notes(pid, query='[term]', limit=2)
    assert page['total'] == 5 and len(page['entries']) == 2
    assert all(n['anchor_status'] == 'project' for n in page['entries'])
    more = s.editorial.notes(pid, query='[term]', limit=2, before=page['next_before'])
    assert {n['annotation_id'] for n in page['entries']}.isdisjoint(
        n['annotation_id'] for n in more['entries']
    )


def test_completion_http_routes_reject_extra_fields(tmp_path):
    app = create_app(tmp_path / 'http', enable_workers=False)
    p = seed(app.state.services)
    pid = p['project']['project_id']
    with TestClient(app, base_url='http://127.0.0.1:8743') as client:
        assert client.get('/api/projects/' + pid + '/editorial/notes').status_code == 200
        result = client.put(
            '/api/projects/' + pid + '/workspace',
            headers={'X-Kanava-Client': 'test'},
            json={'expected_version': 0, 'preferences': {'unknown': 'forbidden'}},
        )
        assert result.status_code == 422


def test_project_search_exact_occurrences_drafts_notes_and_stale_cursor(project):
    s, p, pid, eid = project
    s.editor.save(
        eid,
        1,
        DraftSave(
            client_id='test',
            operation_id='search-text',
            expected_sequence=0,
            expected_parent_revision=1,
            text='😀 literal [.*] literal [.*]',
        ),
    )
    save_note(s, pid, 'project-note', AnnotationInput(type='research', body='Unanchored literal [.*]'))
    result = s.project_search.search(pid, '[.*]', scope='target', limit=1)
    assert result['entries'][0]['start'] == 10
    assert result['entries'][0]['draft_sequence'] == 1 and result['next']
    second = s.project_search.search(
        pid, '[.*]', scope='target', generation=result['generation'], **result['next']
    )
    assert second['entries'][0]['start'] == 23
    notes = s.project_search.search(pid, '[.*]', scope='annotations')
    assert (
        notes['entries'][0]['annotation_id'] == 'project-note' and notes['entries'][0]['segment_id'] is None
    )
    assert s.project_search.search(pid, 'བོད་', scope='source')['matching_documents'] == 4
    s.editor.save(
        eid,
        1,
        DraftSave(
            client_id='test',
            operation_id='search-later',
            expected_sequence=1,
            expected_parent_revision=1,
            text='Changed literal [.*]',
        ),
    )
    with pytest.raises(KanavaError, match='changed'):
        s.project_search.search(
            pid, '[.*]', scope='target', generation=result['generation'], **result['next']
        )
    assert s.project_search.search(pid, '[.*]', scope='target')['entries'][0]['draft_sequence'] == 2
    audit_database(s.workspace.repo.path)


def test_project_search_ignores_case_in_english_and_keeps_tibetan_exact(project):
    (
        """Project search and ⌘P (#404): an English word is found in any case, at the start of a sentence """
        "too, and each\n"
        "match is the span of the text itself; a Tibetan query matches only the same characters, tsheg "
        "included."
    )
    s, p, pid, eid = project
    s.editor.save(
        eid,
        1,
        DraftSave(
            client_id='test',
            operation_id='case-text',
            expected_sequence=0,
            expected_parent_revision=1,
            text='Primordial wisdom is present. It is primordial.',
        ),
    )

    def found(query, scope='target'):
        within = {'translation_edition_id': eid} if scope == 'target' else {}
        return [
            (m['segment_id'], m['start'], m['end'], m['matched_text'])
            for m in s.project_search.search(pid, query, scope=scope, **within)['entries']
        ]

    assert (
        found('primordial')
        == found('PRIMORDIAL')
        == found('Primordial')
        == [(1, 0, 10, 'Primordial'), (1, 36, 46, 'primordial')]
    )
    # Two letters are below the trigram index: the comparison alone finds them.
    assert found('it') == [(1, 30, 32, 'It')]
    # The other passages' accepted translations open with the words: "Tibetan text."
    assert found('TIBETAN TEXT') == [(segment, 0, 12, 'Tibetan text') for segment in (2, 3, 4)]
    assert found('བོད་', 'source') == [(segment, 0, 4, 'བོད་') for segment in (1, 2, 3, 4)]
    # The non-breaking tsheg is another character, and nothing joins the syllables across the space.
    assert found('བོད༌', 'source') == [] and found('བོད་ཡིག', 'source') == []


def test_passage_list_query_ignores_case_in_english_and_keeps_tibetan_exact(tmp_path):
    """The passage list's query (#404) finds an English word in any case and Tibetan exactly."""
    app = create_app(tmp_path / 'http', enable_workers=False)
    eid = seed(app.state.services)['editions'][0]['translation_edition_id']
    with TestClient(app, base_url='http://127.0.0.1:8743') as client:

        def found(query):
            result = client.get(f'/api/editions/{eid}/segments', params={'query': query})
            assert result.status_code == 200, result.text
            return [row['segment']['segment_id'] for row in result.json()['rows']]

        # Every accepted translation opens with the word: "Tibetan text."
        assert found('tibetan') == found('TIBETAN') == found('Tibetan') == [1, 2, 3, 4]
        assert found('བོད་') == [1, 2, 3, 4]
        assert found('བོད༌') == [] and found('བོད་ཡིག') == []


def test_project_search_cross_edition_unicode_and_cross_project_isolation(project):
    s, p, pid, eid = project
    other = p['editions'][1]['translation_edition_id']
    for index, edition in enumerate([eid, other]):
        s.editor.save(
            edition,
            1,
            DraftSave(
                client_id='test',
                operation_id='isolation-' + str(index),
                expected_sequence=0,
                expected_parent_revision=1,
                text='é 😀 shared phrase',
            ),
        )
    results = s.project_search.search(pid, '😀 shared', scope='target')
    assert len(results['entries']) == 2
    assert {item['translation_edition_id'] for item in results['entries']} == {eid, other}
    assert {item['start'] for item in results['entries']} == {3}
    other_project = seed(s, title='Separate project', operation_id='separate-project')['project'][
        'project_id'
    ]
    assert s.project_search.search(other_project, '😀 shared')['entries'] == []
    with pytest.raises(KanavaError):
        s.editorial.note(other_project, 'not-present')


def test_more_than_one_thousand_memory_versions_are_reachable(project):
    s, p, pid, eid = project
    callback = s.editor.on_saved
    s.editor.on_saved = None
    try:
        with s.workspace.repo.transaction() as db:
            for sequence in range(1005):
                s.editor.save_in(
                    db,
                    eid,
                    1,
                    DraftSave(
                        client_id='test',
                        operation_id='history-' + str(sequence),
                        expected_sequence=sequence,
                        expected_parent_revision=1,
                        text='retained history marker ' + str(sequence),
                    ),
                )
    finally:
        s.editor.on_saved = callback
    result = s.memory.search('retained history marker', edition_id=eid, offset=1000, limit=30)
    assert result['matched'] == 1005 and len(result['entries']) == 5
    assert result['next_offset'] is None and not result['candidate_limit_reached']
    assert s.memory.search('retained history marker 0', edition_id=eid)['entries']


def test_renamed_witness_does_not_rewrite_or_block_historical_note(project):
    s, p, pid, eid = project
    s.editorial.save_witness(
        pid, 'siglum', WitnessSave(operation_id='first-siglum', expected_version=0, siglum='D')
    )
    note = AnnotationInput(
        type='pedurma',
        body='Old witness label',
        variants=[Variant(witness_id='siglum', witness='D', reading='ཆོས་')],
    )
    first = save_note(s, pid, 'old-witness-note', note)
    s.editorial.save_witness(
        pid, 'siglum', WitnessSave(operation_id='rename-siglum', expected_version=1, siglum='D2')
    )
    edited = save_note(s, pid, 'old-witness-note', note.model_copy(update={'body': 'Edited commentary'}), 1)
    assert edited['witness_refs'] == first['witness_refs']
    assert edited['variants'][0]['witness'] == 'D'


def test_portable_restore_keeps_editorial_search_and_workspace_dependencies(project, tmp_path):
    from test_backups import completed, upload

    s, p, pid, eid = project
    save_note(s, pid, 'portable-note', AnnotationInput(type='research', body='Portable project note'))
    s.management.preferences(
        pid,
        WorkspaceSave(
            expected_version=0, preferences=WorkspacePreferences(editionId=eid, inspector_width=570)
        ),
    )
    s.project_search.search(pid, 'Portable')
    backup = completed(s.backups, s.backups.enqueue('completion-backup'))
    destination = tmp_path / 'restored-completion'
    completed(
        s.backups,
        s.backups.enqueue(
            'completion-restore',
            upload_id=upload(s.backups, backup['archive_path']),
            destination=str(destination),
        ),
    )
    restored = Services(destination)
    assert restored.editorial.note(pid, 'portable-note')['body'] == 'Portable project note'
    assert restored.management.preferences(pid)['preferences']['inspector_width'] == 570
    assert restored.project_search.search(pid, 'Portable')['entries'][0]['annotation_id'] == 'portable-note'
    audit_database(restored.workspace.repo.path)


def test_literal_sql_rank_matches_policy_aware_rank_and_backfills_legacy_index(project):
    s, _, _, eid = project
    s.editor.on_saved = None
    for sequence, text in enumerate(['Tibetan Straße.', 'Tibetan strasse.', 'Tibetan text.']):
        s.editor.save(
            eid,
            1,
            DraftSave(
                client_id='fixture',
                operation_id=f'rank-{sequence}',
                expected_sequence=sequence,
                expected_parent_revision=1,
                text=text,
            ),
        )
    with s.workspace.repo.connection() as db:
        policy = s.policies.effective(db, s.workspace.edition(db, eid))
    fast = s.memory.search('Tibetan', edition_id=eid)
    general = s.memory.search('Tibetan', edition_id=eid, policy=policy)
    assert [e['record_id'] for e in fast['entries']] == [e['record_id'] for e in general['entries']]
    assert len(s.memory.search('STRASSE', edition_id=eid)['entries']) == 2
    with s.workspace.repo.transaction() as db:
        db.execute('DROP TABLE memory_rank_index')
        db.execute("DELETE FROM metadata WHERE key='memory_rank_cursor'")
    from kanava.memory import Memory

    s.memory = Memory(s.workspace, s.policies, s.editor)
    restored = s.memory.search('Tibetan', edition_id=eid)
    assert [e['record_id'] for e in restored['entries']] == [e['record_id'] for e in fast['entries']]


def test_project_search_finds_note_references_tags_and_variant_readings(project):
    """#326: Whole project search reads the same note fields as the passage Notes filter."""
    s, p, pid, eid = project
    source = p['source_edition']
    note = AnnotationInput(
        type='pedurma',
        body='Plain body',
        text_version_id=source['active_text_version_id'],
        segment_id=1,
        start=0,
        end=4,
        anchor_text='བོད་',
        tags=['lineage-tag'],
        reference=Reference(title='Snowfield catalogue', locator='4b'),
        variants=[Variant(witness='Peking', reading='ཟླ་བའི་')],
    )
    save_note(s, pid, 'searchable', note)
    for query, field in (
        ('Snowfield catalogue', 'reference'),
        ('lineage-tag', 'tags'),
        ('ཟླ་བའི་', 'variants'),
    ):
        entries = s.project_search.search(pid, query, scope='annotations')['entries']
        assert [(e['annotation_id'], e['field']) for e in entries] == [('searchable', field)], query
        assert [i['segment_id'] for i in Passages(s).index(eid, query, 'annotations')['items']] == [1], query


def test_project_search_notes_index_again_once_for_new_fields(project):
    s, p, pid, eid = project
    save_note(s, pid, 'older', AnnotationInput(type='research', body='Older body', tags=['retro-tag']))
    s.project_search.sync()
    with s.workspace.repo.transaction() as db:  # a library indexed before tags were searchable
        db.execute(
            "DELETE FROM memory_document_search WHERE rowid IN (SELECT rowid FROM memory_document_index "
            "WHERE doc_key LIKE 'annotation:older:tags')"
        )
        db.execute("DELETE FROM memory_document_index WHERE doc_key LIKE 'annotation:older:tags'")
        db.execute("DELETE FROM metadata WHERE key='memory_project_note_fields'")
    assert [
        e['field'] for e in s.project_search.search(pid, 'retro-tag', scope='annotations')['entries']
    ] == ['tags']


def test_project_search_limits_to_one_text_and_edition(project):
    """#329: Go to asks for this text's passages, so other editions and notes never fill the page first."""
    s, p, pid, eid = project
    other = p['editions'][1]['translation_edition_id']
    for index, edition in enumerate([eid, other]):
        s.editor.save(
            edition,
            1,
            DraftSave(
                client_id='test',
                operation_id='limit-' + str(index),
                expected_sequence=0,
                expected_parent_revision=1,
                text='kept phrase',
            ),
        )
    entries = s.project_search.search(pid, 'kept phrase', scope='target', translation_edition_id=eid)[
        'entries'
    ]
    assert [e['translation_edition_id'] for e in entries] == [eid]
    source = p['source_edition']
    version = source['active_text_version_id']
    derived = s.projects.derive_source(
        source['source_edition_id'],
        'བོད་ སྐད།',
        'Alternate reading',
        'Correct transcription',
        1,
        'source-search-scope',
    )
    other_version = derived['source_edition']['active_text_version_id']
    assert other_version != version
    unfiltered = s.project_search.search(pid, 'བོད་', scope='source')['entries']
    assert {e['text_version_id'] for e in unfiltered} == {version, other_version}
    entries = s.project_search.search(pid, 'བོད་', scope='source', text_version_id=version)['entries']
    assert {e['text_version_id'] for e in entries} == {version}
