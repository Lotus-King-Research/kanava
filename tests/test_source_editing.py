import json
from pathlib import Path

import pytest
from conftest import response_for, retain_execution
from fastapi.testclient import TestClient

from kanava.api import Services, create_app
from kanava.contracts import (
    PolicyInput,
    ProjectCreate,
    ReadyInput,
    SegmentProposal,
    SourceDraftAction,
    SourceDraftOpen,
    SourceDraftSave,
    SourceEdition,
    SourceEditionRename,
    SourceLineage,
    SourcePassageEdit,
)
from kanava.errors import KanavaError
from kanava.source_editing import SourceEditing
from kanava.storage import KANAVA_AUTOMATION


@pytest.fixture
def edits(work, segmented):
    w, projects, _, _ = work
    editor = SourceEditing(projects)
    source = segmented['source_edition']
    draft = editor.open(
        source['source_edition_id'],
        SourceDraftOpen(operation_id='open-source', base_text_version_id=source['active_text_version_id']),
    )
    return editor, draft, w, segmented


def save(editor, draft, **changes):
    return editor.save(
        draft['source_draft_id'],
        SourceDraftSave(
            operation_id=f"save-{draft['source_draft_id']}-{draft['entity_version']}",
            expected_revision=draft['entity_version'],
            client_id='fixture',
            **changes,
        ),
    )


def finish(editor, draft):
    return editor.finish(
        draft['source_draft_id'],
        SourceDraftAction(
            operation_id=f"finish-{draft['source_draft_id']}-{draft['entity_version']}",
            expected_revision=draft['entity_version'],
        ),
    )


def test_source_draft_autosave_branch_restart_conflict_and_abandon(edits):
    editor, draft, w, original = edits
    assert draft['working_source_edition_id'] is None
    changed = save(editor, draft, passages=[SourcePassageEdit(segment_id=1, text='བོད་ ཡིག་གསར།')])
    assert changed['working_source_edition_id'] != original['source_edition']['source_edition_id']
    assert Services(w.repo.directory).source_editing.get(draft['source_draft_id']) == changed
    with pytest.raises(KanavaError) as conflict:
        editor.save(
            draft['source_draft_id'],
            SourceDraftSave(
                operation_id='other-window',
                expected_revision=draft['entity_version'],
                client_id='other',
                reason='late',
            ),
        )
    assert conflict.value.code == 'DRAFT_CONFLICT'
    abandoned = editor.abandon(
        draft['source_draft_id'],
        SourceDraftAction(operation_id='abandon', expected_revision=changed['entity_version']),
    )
    assert abandoned['state'] == 'abandoned'
    with w.repo.connection() as db:
        source, version = w.repo.entity(
            db, original['source_edition']['source_edition_id'], SourceEdition, 'source_edition'
        )
        assert source.model_dump() == original['source_edition'] and version == 1
        assert w.version(db, source.active_text_version_id).source_text == 'བོད་ ཡིག།\n\nཆོས།'
        assert w.repo.entity(db, changed['working_source_edition_id'], SourceEdition, 'source_edition')[
            0
        ].archived
        assert len(w.repo.entities(db, 'translation_edition')) == 2


def test_a_source_rename_sent_again_with_its_operation_applies_once(edits):
    editor, _, w, original = edits
    source_id = original['source_edition']['source_edition_id']
    with w.repo.connection() as db:
        _, version = w.repo.entity(db, source_id, SourceEdition, 'source_edition')
    request = SourceEditionRename(
        operation_id='rename-source-once', expected_revision=version, name='Renamed source'
    )
    first = editor.rename(source_id, request)
    # Its answer was lost: the same request again returns that answer rather than a revision conflict (#120).
    assert editor.rename(source_id, request) == first
    later = editor.rename(
        source_id,
        SourceEditionRename(
            operation_id='rename-source-twice',
            expected_revision=first['entity_version'],
            name='Renamed again',
        ),
    )
    assert (later['name'], later['entity_version']) == ('Renamed again', first['entity_version'] + 1)
    with pytest.raises(KanavaError) as reused:
        editor.rename(source_id, request.model_copy(update={'name': 'Other name'}))
    assert reused.value.code == 'IDEMPOTENCY_CONFLICT'
    # A rename without an operation keeps its revision check.
    with pytest.raises(KanavaError) as stale:
        editor.rename(
            source_id, SourceEditionRename(expected_revision=first['entity_version'], name='Stale rename')
        )
    assert stale.value.code == 'REVISION_CONFLICT'


def test_source_lineage_schema_documents_automation():
    schema_file = Path(__file__).resolve().parents[1] / 'schemas' / 'SourceLineage.json'
    schema = json.loads(schema_file.read_text())
    assert schema == SourceLineage.model_json_schema()
    assert KANAVA_AUTOMATION in schema['properties']['actor']['examples']


def test_finish_exact_unicode_source_lineage_and_translation_branches(edits):
    editor, draft, w, original = edits
    changed = save(
        editor,
        draft,
        name='Corrected reading',
        reason='Transcription correction',
        passages=[SourcePassageEdit(segment_id=1, text='བོད་ e\u0301 😀\r\nཡིག།', split_offsets=[12])],
    )
    preview = editor.preview(draft['source_draft_id'])
    assert preview['total'] == 3
    result = finish(editor, changed)
    assert finish(editor, changed) == result
    with w.repo.connection() as db:
        version = w.version(db, result['source_edition']['active_text_version_id'])
        assert version.source_text == 'བོད་ e\u0301 😀\r\nཡིག།\n\nཆོས།'
        assert version.parent_text_version_id == original['source_edition']['active_text_version_id']
        manifest, _ = w.manifest(db, version.text_version_id)
        assert (
            ''.join(version.source_text[p.source_start : p.source_end] for p in manifest.source_parts)
            == version.source_text
        )
        lineage = editor.lineage(version.text_version_id)
        assert lineage['entries'] == [
            {'parent_segment_ids': [1], 'child_segment_ids': [1, 2], 'relation': 'split'},
            {'parent_segment_ids': [2], 'child_segment_ids': [3], 'relation': 'unchanged'},
        ]
        assert len(result['editions']) == 2
        assert {e['parent_edition_id'] for e in result['editions']} == {
            e['translation_edition_id'] for e in original['editions']
        }
        assert all(e['text_version_id'] == version.text_version_id for e in result['editions'])
        assert db.execute('SELECT count(*) FROM heads').fetchone()[0] == 0
        assert db.execute('SELECT state FROM jobs WHERE id=?', (result['job_id'],)).fetchone()[0] == 'queued'


def test_join_preserves_separators_and_records_many_to_one_lineage(edits):
    editor, draft, w, original = edits
    changed = save(editor, draft, join_after=[1], reason='One syntactic unit')
    preview = editor.preview(draft['source_draft_id'])
    assert preview['total'] == 1 and preview['rows'][0]['segment'].source_text == 'བོད་ ཡིག།\n\nཆོས།'
    result = finish(editor, changed)
    assert editor.lineage(result['source_edition']['active_text_version_id'])['entries'] == [
        {'parent_segment_ids': [1, 2], 'child_segment_ids': [1], 'relation': 'merged'}
    ]
    with w.repo.connection() as db:
        assert (
            w.version(db, original['source_edition']['active_text_version_id']).source_sha256
            == w.version(db, result['source_edition']['active_text_version_id']).source_sha256
        )


def test_translate_merge_keeps_source_bytes_and_working_wording(tmp_path):
    app = create_app(tmp_path, enable_workers=False, allowed_hosts=['testserver'])
    services = app.state.services
    lines = ['བོད།', 'ཡིག།\nགསར།', 'ཆོས།', 'སྐད།']
    text = f'{lines[0]}\r\n{lines[1]}\r\n\n{lines[2]}\n\n{lines[3]}'
    original = services.projects.create(
        ProjectCreate(text=text, word_matching=False, auto_process=False), 'import'
    )
    version_id = original['source_edition']['active_text_version_id']
    parent = next(edition for edition in original['editions'] if edition['purpose'] == 'readable')
    parent_path = f"/api/editions/{parent['translation_edition_id']}/segments"
    with services.workspace.repo.transaction() as db:
        provenance = services.workspace.repo.artifact(db, {'schema_version': 1, 'actor': 'fixture'})
    services.projects.segment(
        version_id,
        [
            SegmentProposal(
                text=line,
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
            for line in lines
        ],
        provenance,
    )
    with TestClient(app, headers={'X-Kanava-Client': 'test'}) as client:
        for sid, target in enumerate(['Before', 'A 😀', 'second', 'After'], 1):
            saved = client.put(
                f'{parent_path}/{sid}/draft',
                json={
                    'operation_id': f'initial-{sid}',
                    'client_id': 'test',
                    'expected_sequence': 0,
                    'expected_parent_revision': 0,
                    'text': target,
                },
            )
            assert saved.status_code == 200, saved.text
            accepted = client.post(
                f'{parent_path}/{sid}/commit',
                json={
                    'operation_id': f'accept-{sid}',
                    'expected_sequence': 1,
                    'expected_parent_revision': 0,
                    'reason': 'Fixture wording',
                },
            )
            assert accepted.status_code == 200, accepted.text
        current = client.get(f'{parent_path}/3').json()['draft']
        saved = client.put(
            f'{parent_path}/3/draft',
            json={
                'operation_id': 'work-in-progress',
                'client_id': 'test',
                'expected_sequence': current['sequence'] if current else 0,
                'expected_parent_revision': 1,
                'text': 'working',
                'marks': [{'kind': 'italic', 'start': 0, 'end': 7}],
            },
        )
        assert saved.status_code == 200, saved.text
        merge = parent_path + '/merge'
        for invalid in ([2, 2], [1, 3], [4, 5]):
            rejected = client.post(merge, json={'operation_id': 'invalid', 'segment_ids': invalid})
            assert rejected.json()['code'] == 'PARTITION_INVALID'
        response = client.post(merge, json={'operation_id': 'merge', 'segment_ids': [3, 2]})
        assert response.status_code == 200, response.text
        result = response.json()
        assert client.post(merge, json={'operation_id': 'merge', 'segment_ids': [2, 3]}).json() == result
        assert client.post(merge, json={'operation_id': 'stale', 'segment_ids': [1, 2]}).status_code == 409

        child_id = result['translation_edition_id']
        window = client.post(f'/api/editions/{child_id}/editing-window', json={'segment_ids': [1, 2, 3]})
        assert window.status_code == 200, window.text
        before, joined, after = window.json()['rows']
        assert joined['segment']['source_text'] == f'{lines[1]}\r\n\n{lines[2]}'
        assert joined['source_joins'] == [[len(lines[1]), len(lines[1]) + 3]]
        assert 'source_joins' not in before and 'source_joins' not in after
        assert joined['head'] is None
        assert joined['draft']['text'] == 'A 😀 working'
        assert joined['draft']['marks'] == [{'kind': 'italic', 'start': 4, 'end': 11, 'href': None}]
        assert before['draft']['text'] == 'Before' and after['draft']['text'] == 'After'
        assert client.get(f'{parent_path}/3').json()['draft']['text'] == 'working'
        assert client.get(f'{parent_path}/4').json()['head']['target_text'] == 'After'
        with services.workspace.repo.connection() as db:
            child_version = result['source_edition']['active_text_version_id']
            assert services.workspace.version(db, child_version).source_text == text
            assert len(services.workspace.manifest(db, child_version)[0].segments) == 3
            assert not services.pipeline.needs_translation(db, child_id, 2)
        state = client.get(f'/api/editions/{child_id}/segments/2').json()
        assert not state['ready']
        assert state['memory']['parent_segment_ids'] == [2, 3]
        assert not state['memory']['carried']['draft']['policy_current']
        accepted = client.post(
            f'/api/editions/{child_id}/segments/2/commit',
            json={
                'operation_id': 'accept-merged',
                'expected_sequence': 1,
                'expected_parent_revision': 0,
                'reason': 'Accept the joined wording',
            },
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()['revision']['target_text'] == 'A 😀 working'
        merged_again = client.post(
            f'/api/editions/{child_id}/segments/merge',
            json={'operation_id': 'merge-again', 'segment_ids': [1, 2]},
        )
        assert merged_again.status_code == 200, merged_again.text
        next_id = merged_again.json()['translation_edition_id']
        window = client.post(f'/api/editions/{next_id}/editing-window', json={'segment_ids': [1]})
        assert window.status_code == 200, window.text
        removed = window.json()['rows'][0]['source_joins']
        start = len(lines[0])
        second = start + 2 + len(lines[1])
        assert removed == [[start, start + 2], [second, second + 3]]


def test_derived_branch_advances_without_rebinding_historical_translations(edits):
    editor, draft, w, original = edits
    first = finish(
        editor,
        save(
            editor,
            draft,
            passages=[SourcePassageEdit(segment_id=2, text='ཆོས་གསར།')],
            reason='First correction',
        ),
    )
    source = first['source_edition']
    second_draft = editor.open(
        source['source_edition_id'],
        SourceDraftOpen(operation_id='open-second', base_text_version_id=source['active_text_version_id']),
    )
    second = finish(
        editor,
        save(
            editor,
            second_draft,
            passages=[SourcePassageEdit(segment_id=2, text='ཆོས་གསར་པ།')],
            reason='Second correction',
        ),
    )
    assert second['source_edition']['source_edition_id'] == source['source_edition_id']
    assert second['source_edition']['active_text_version_id'] != source['active_text_version_id']
    with w.repo.connection() as db:
        assert all(
            w.edition(db, e['translation_edition_id']).text_version_id == source['active_text_version_id']
            for e in first['editions']
        )
        assert {e['parent_edition_id'] for e in second['editions']} == {
            e['translation_edition_id'] for e in first['editions']
        }
        assert w.repo.entity(
            db, original['source_edition']['source_edition_id'], SourceEdition, 'source_edition'
        )[0].is_original


def test_derivation_after_finish_queues_only_the_current_target(tmp_path):
    s = Services(tmp_path)
    original = s.projects.create(ProjectCreate(text='བོད།', include_word_translation=False), 'import')
    branch = s.projects.derive_source(
        original['source_edition']['source_edition_id'],
        'བོད་ ཡིག།',
        'Reading',
        'First correction',
        1,
        'derive-branch',
    )
    source = branch['source_edition']
    source_id, version_id = source['source_edition_id'], source['active_text_version_id']
    editor = s.source_editing
    draft = editor.open(source_id, SourceDraftOpen(operation_id='open', base_text_version_id=version_id))
    advanced = finish(
        editor,
        save(
            editor,
            draft,
            reason='Second correction',
            passages=[SourcePassageEdit(segment_id=1, text='བོད་ སྐད།')],
        ),
    )

    derived = s.projects.derive_source(
        source_id, 'བོད་ སྐད་ཡིག།', 'New reading', 'Third correction', 2, 'derive-again'
    )
    assert len(derived['editions']) == 1
    (target,) = derived['editions']
    assert target['parent_edition_id'] == advanced['editions'][0]['translation_edition_id']
    assert target['text_version_id'] == derived['source_edition']['active_text_version_id']
    job = s.pipeline.detail(derived['job_id'])['job']
    assert job['state'] == 'queued'
    assert json.loads(job['payload'])['edition_ids'] == [target['translation_edition_id']]
    with s.workspace.repo.connection() as db:
        historical = s.workspace.edition(db, branch['editions'][0]['translation_edition_id'])
        assert historical.text_version_id == version_id and not historical.archived


def test_delayed_direct_phonetic_correction_is_bound_to_the_source_version(edits):
    editor, draft, w, _ = edits
    first = finish(
        editor,
        save(
            editor,
            draft,
            reason='First correction',
            passages=[SourcePassageEdit(segment_id=1, text='བོད་ སྐད།')],
        ),
    )
    source = first['source_edition']
    source_id, old_version = source['source_edition_id'], source['active_text_version_id']
    path = f'/api/source-editions/{source_id}/phonetics/1'
    app = create_app(w.repo.directory, enable_workers=False)
    with TestClient(app, base_url='http://127.0.0.1:8743', headers={'X-Kanava-Client': 'test'}) as client:
        client.post(f'/api/sources/{old_version}/segments/1/tokenize').raise_for_status()
        old = client.post(path + '/generate').raise_for_status().json()
        correction = {
            'operation_id': 'delayed-correction',
            'expected_revision': old['revision'],
            'text': 'Corrected phonetics.',
            'reason': 'Reviewed pronunciation',
        }

        draft = editor.open(
            source_id, SourceDraftOpen(operation_id='open-next', base_text_version_id=old_version)
        )
        advanced = finish(
            editor,
            save(
                editor,
                draft,
                reason='Second correction',
                passages=[SourcePassageEdit(segment_id=1, text='བོད་ ཡིག།')],
            ),
        )
        new_version = advanced['source_edition']['active_text_version_id']
        client.post(f'/api/sources/{new_version}/segments/1/tokenize').raise_for_status()
        new = client.post(path + '/generate').raise_for_status().json()
        assert new['revision'] == old['revision'] == 1
        assert new['text_version_id'] != old['text_version_id']

        delayed = client.put(path, params={'text_version_id': old['text_version_id']}, json=correction)
        assert delayed.status_code == 409, delayed.json()
        assert delayed.json()['code'] == 'TARGET_STALE'
        assert client.put(path, json=correction).status_code == 422
        assert client.get(path).json()['revision'] == new

        current = {'text_version_id': new['text_version_id']}
        fresh = {**correction, 'operation_id': 'current-correction'}
        accepted = client.put(path, params=current, json=fresh).raise_for_status().json()
        assert accepted['text_version_id'] == new_version and accepted['revision'] == 2
        assert client.put(path, params=current, json=fresh).raise_for_status().json() == accepted


def test_source_checkpoint_copies_edition_policy_but_not_ready_or_heads(edits, work, person_actor):
    editor, draft, w, original = edits
    _, _, policies, translations = work
    editions = [e['translation_edition_id'] for e in original['editions']]
    policies.save(
        'special-policy',
        PolicyInput(
            name='Edition style',
            scope='edition',
            scope_id=editions[0],
            guidelines={'style': 'Clear modern prose.'},
        ),
        'policy',
    )
    request = translations.prepare(editions, 1, 'translation')
    response = response_for(request)
    translations.commit(request.request_id, retain_execution(w, request, response), response)
    from kanava.editing import Editor

    original_editor = Editor(w, policies, translations)
    original_editor.ready(editions[0], 1, ReadyInput(revision=1, acknowledge_findings=True), 'ready')
    head = original_editor.state(editions[0], 1)['head']
    result = finish(
        editor,
        save(
            editor, draft, passages=[SourcePassageEdit(segment_id=2, text='ཆོས་གསར།')], reason='Correct source'
        ),
    )
    with w.repo.connection() as db:
        child = next(e for e in result['editions'] if e['parent_edition_id'] == editions[0])
        inherited = policies.effective(db, w.edition(db, child['translation_edition_id']))
        assert inherited['guidelines'][0]['sections']['style'] == 'Clear modern prose.'
        assert w.head(db, editions[0], 1) == head
        assert all(w.head(db, e['translation_edition_id'], 1) is None for e in result['editions'])
        assert db.execute('SELECT count(*) FROM ready WHERE ready=1').fetchone()[0] == 1


def test_direct_derivation_copies_edition_glossary_and_guidelines(work, segmented):
    """
    A derived source's editions keep their edition's own glossary terms and guidelines, as Finish does (#121).
    """
    w, projects, policies, _ = work
    from kanava.contracts import GlossaryEntry, SegmentProposal

    edition_id = segmented['editions'][0]['translation_edition_id']
    term = GlossaryEntry(entry_id='term', headword='ཆོས', preferred='Dharma')
    parent_policy = policies.save(
        'edition-policy',
        PolicyInput(
            name='Edition terms',
            scope='edition',
            scope_id=edition_id,
            entries=[term],
            guidelines={'style': 'Clear modern prose.'},
        ),
        'edition-policy',
    )['policy']
    source = segmented['source_edition']
    with w.repo.connection() as db:
        version = w.repo.entity(db, source['source_edition_id'], SourceEdition, 'source_edition')[1]
    derived = projects.derive_source(
        source['source_edition_id'],
        'བོད་ ཡིག།\n\nཆོས་གསར།',
        'Corrected source',
        'Correct transcription',
        version,
        'derive-with-policy',
        [
            SegmentProposal(
                text=text,
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
            for text in ('བོད་ ཡིག།', 'ཆོས་གསར།')
        ],
    )
    child = next(e for e in derived['editions'] if e['parent_edition_id'] == edition_id)
    with w.repo.connection() as db:
        inherited = policies.effective(db, w.edition(db, child['translation_edition_id']))
        assert [entry['entry_id'] for entry in inherited['entries']] == ['term']
        assert inherited['guidelines'][0]['sections']['style'] == 'Clear modern prose.'
        copy = next(c for c in inherited['collections'] if c['scope'] == 'edition')
        assert copy['policy_id'] != 'edition-policy' and copy['scope_id'] == child['translation_edition_id']
        event = db.execute(
            "SELECT a.content FROM events e JOIN artifacts a ON a.hash=e.artifact_ref "
            "WHERE e.entity_id=? AND e.kind='policy.copied'",
            (copy['policy_id'],),
        ).fetchone()
        import json

        assert json.loads(event[0])['parent_edition_id'] == edition_id
        # The parent edition keeps its own collection, unchanged.
        assert w.repo.entity(db, 'edition-policy', kind='policy')[0] == parent_policy
    sibling = next(e for e in derived['editions'] if e['parent_edition_id'] != edition_id)
    with w.repo.connection() as db:
        assert policies.effective(db, w.edition(db, sibling['translation_edition_id']))['entries'] == []


def test_invalid_splits_and_empty_source_never_checkpoint(edits):
    editor, draft, w, _ = edits
    with pytest.raises(KanavaError):
        save(editor, draft, passages=[SourcePassageEdit(segment_id=1, text='ཆོས།', split_offsets=[50])])
    changed = save(
        editor,
        draft,
        passages=[SourcePassageEdit(segment_id=1, text=''), SourcePassageEdit(segment_id=2, text='')],
        reason='Empty',
    )
    with pytest.raises(KanavaError) as empty:
        finish(editor, changed)
    assert empty.value.code == 'SOURCE_EMPTY'
    assert editor.get(draft['source_draft_id'])['state'] == 'editing'
    with w.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM records WHERE kind='text_version'").fetchone()[0] == 1


def test_unsegmented_draft_pins_its_layout_while_segmentation_arrives(work):
    from kanava.contracts import ProjectCreate, SegmentProposal

    w, projects, *_ = work
    project = projects.create(ProjectCreate(text='བོད།\n\nཆོས།'), 'unsegmented')
    source = project['source_edition']
    editor = SourceEditing(projects)
    draft = editor.open(
        source['source_edition_id'],
        SourceDraftOpen(operation_id='open', base_text_version_id=source['active_text_version_id']),
    )
    assert draft['base_manifest_ref'] is None
    changed = save(
        editor,
        draft,
        passages=[SourcePassageEdit(segment_id=1, text='བོད་གསར།\n\nཆོས།')],
        reason='Before segmentation',
    )
    with w.repo.transaction() as db:
        ref = w.repo.artifact(db, {'actor': 'fixture'})
    projects.segment(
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
            for text in ['བོད།', 'ཆོས།']
        ],
        ref,
    )
    assert editor.index(draft['source_draft_id'])['total'] == 1
    assert editor.preview(draft['source_draft_id'])['segmentation_pending']
    result = finish(editor, changed)
    with w.repo.connection() as db:
        version = result['source_edition']['active_text_version_id']
        assert w.version(db, version).source_text == 'བོད་གསར།\n\nཆོས།'
        assert db.execute('SELECT 1 FROM manifests WHERE text_version_id=?', (version,)).fetchone() is None
    assert editor.lineage(version)['entries'] == []


def test_removal_and_duplicate_source_lineage_preserve_exact_occurrences(edits):
    editor, draft, w, original = edits
    changed = save(
        editor,
        draft,
        passages=[
            SourcePassageEdit(segment_id=1, text=''),
            SourcePassageEdit(segment_id=2, text='ཆོས།ཆོས།', split_offsets=[4]),
        ],
        reason='Remove repeated insertion',
    )
    result = finish(editor, changed)
    lineage = editor.lineage(result['source_edition']['active_text_version_id'])
    assert lineage['entries'] == [
        {'parent_segment_ids': [1], 'child_segment_ids': [], 'relation': 'removed'},
        {'parent_segment_ids': [2], 'child_segment_ids': [1, 2], 'relation': 'split'},
    ]
    with w.repo.connection() as db:
        assert w.version(db, result['source_edition']['active_text_version_id']).source_text == '\n\nཆོས།ཆོས།'
    page = editor.lineage(result['source_edition']['active_text_version_id'], 0, 1)
    assert len(page['entries']) == 1 and page['next_after'] == 1 and page['total'] == 2


def test_historical_source_annotations_remain_editable_after_two_checkpoints(edits, work):
    from kanava.annotations import Annotations
    from kanava.contracts import AnnotationInput, AnnotationSave, ProjectCreate

    editor, draft, w, original = edits
    first = finish(
        editor,
        save(
            editor,
            draft,
            passages=[SourcePassageEdit(segment_id=2, text='ཆོས་གསར།')],
            reason='First correction',
        ),
    )
    source = first['source_edition']
    next_draft = editor.open(
        source['source_edition_id'],
        SourceDraftOpen(operation_id='next-open', base_text_version_id=source['active_text_version_id']),
    )
    finish(
        editor,
        save(
            editor,
            next_draft,
            passages=[SourcePassageEdit(segment_id=2, text='ཆོས་གསར་པ།')],
            reason='Second correction',
        ),
    )
    note = AnnotationInput(
        type='editorial',
        body='Historical note.',
        text_version_id=source['active_text_version_id'],
        segment_id=2,
        start=0,
        end=4,
        anchor_text='ཆོས་',
    )
    notes = Annotations(w)
    saved = notes.save(
        original['project']['project_id'],
        'history-note',
        AnnotationSave(operation_id='note', expected_revision=0, annotation=note),
    )
    assert saved['anchor_ref']
    foreign = work[1].create(ProjectCreate(title='Other project', text='ཆོས།'), 'foreign')
    with pytest.raises(KanavaError) as caught:
        notes.save(
            foreign['project']['project_id'],
            'foreign-note',
            AnnotationSave(operation_id='note-foreign', expected_revision=0, annotation=note),
        )
    assert caught.value.code == 'TARGET_MISMATCH'


def test_source_checkpoint_rolls_back_all_writes_when_queue_fails(edits, monkeypatch):
    editor, draft, w, _ = edits
    changed = save(
        editor, draft, passages=[SourcePassageEdit(segment_id=2, text='ཆོས་གསར།')], reason='Atomic correction'
    )
    with w.repo.connection() as db:
        before = {
            table: db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            for table in ['records', 'artifacts', 'entities', 'jobs', 'manifests', 'segments']
        }

    def fail_queue(*args):
        raise RuntimeError('fixture queue failure')

    monkeypatch.setattr(editor.projects, 'enqueue_processing_in', fail_queue)
    with pytest.raises(RuntimeError):
        finish(editor, changed)
    assert editor.get(draft['source_draft_id']) == changed
    with w.repo.connection() as db:
        assert {
            table: db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in before
        } == before


def test_portable_backup_retains_open_source_draft_and_checkpoint_lineage(edits, tmp_path):
    from pathlib import Path

    from test_backups import completed, upload

    from kanava.backups import Backups, audit_database

    editor, draft, w, _ = edits
    first = finish(editor, save(editor, draft, join_after=[1], reason='Join one reading'))
    source = first['source_edition']
    next_draft = editor.open(
        source['source_edition_id'],
        SourceDraftOpen(operation_id='next-open', base_text_version_id=source['active_text_version_id']),
    )
    pending = save(
        editor,
        next_draft,
        passages=[SourcePassageEdit(segment_id=1, text='ཆོས།')],
        reason='Pending correction',
    )
    backup = Backups(w)
    archive = completed(backup, backup.enqueue('backup-source'))
    target = tmp_path.parent / (tmp_path.name + '-source-restored')
    completed(
        backup,
        backup.enqueue(
            'restore-source', upload_id=upload(backup, Path(archive['archive_path'])), destination=str(target)
        ),
    )
    restored = Services(target).source_editing
    assert restored.get(pending['source_draft_id']) == pending
    assert restored.lineage(source['active_text_version_id']) == editor.lineage(
        source['active_text_version_id']
    )
    audit_database(target / 'kanava.sqlite3')
    result = finish(restored, pending)
    with restored.r.connection() as db:
        assert restored.w.version(db, result['source_edition']['active_text_version_id']).source_text == 'ཆོས།'


def test_bounded_source_windows_and_position_use_pinned_source_identity(edits):
    from pydantic import ValidationError

    from kanava.contracts import ReadingPosition, ReadingPositionSave, ReadingWindow

    editor, draft, _, _ = edits
    window = editor.window(draft['source_draft_id'], ReadingWindow(segment_ids=[2]))
    assert len(window['rows']) == 1 and window['rows'][0]['segment'].source_text == 'ཆོས།'
    with pytest.raises(ValidationError):
        ReadingWindow(segment_ids=list(range(1, 122)))
    with pytest.raises(KanavaError):
        editor.window(draft['source_draft_id'], ReadingWindow(segment_ids=[3]))
    position = ReadingPosition(
        text_version_id=draft['base_text_version_id'], segment_id=2, side='source', offset=2
    )
    saved = editor.position(
        draft['source_draft_id'], ReadingPositionSave(expected_version=0, position=position)
    )
    assert editor.position(draft['source_draft_id']) == saved
    with pytest.raises(KanavaError) as conflict:
        editor.position(draft['source_draft_id'], ReadingPositionSave(expected_version=0, position=position))
    assert conflict.value.code == 'REVISION_CONFLICT'
    position.text_version_id = 'another-version'
    with pytest.raises(KanavaError) as foreign:
        editor.position(draft['source_draft_id'], ReadingPositionSave(expected_version=1, position=position))
    assert foreign.value.code == 'TARGET_MISMATCH'


def test_backup_rejects_semantically_invalid_source_lineage(edits):
    from kanava.backups import audit_database

    editor, draft, w, _ = edits
    result = finish(editor, save(editor, draft, join_after=[1], reason='Join reading'))
    version = result['source_edition']['active_text_version_id']
    lineage = editor.lineage(version)
    lineage['entries'][0]['parent_segment_ids'] = [999]
    with w.repo.transaction() as db:
        ref = w.repo.artifact(db, lineage)
        w.repo.save_setting(db, version, 'source_lineage', {'lineage_ref': ref}, 1)
    with pytest.raises(KanavaError) as invalid:
        audit_database(w.repo.path)
    assert invalid.value.code == 'BACKUP_INTEGRITY'


def test_lineage_maps_twenty_thousand_independent_occurrences_in_order():
    from types import SimpleNamespace

    segments = [SimpleNamespace(segment_id=i, source_text='ཆོས།') for i in range(1, 20001)]
    pieces = [{'parent_segment_ids': [i]} for i in range(1, 20001)]
    lineage = SourceEditing._lineage(segments, segments, pieces)
    assert len(lineage) == 20000
    assert all(
        entry == {'parent_segment_ids': [i], 'child_segment_ids': [i], 'relation': 'unchanged'}
        for i, entry in enumerate(lineage, 1)
    )


def test_finishing_a_correction_keeps_fixed_source_lines(tmp_path):
    """A source imported with fixed lines keeps them through a correction made before segmentation (#120)."""
    from kanava.contracts import ProjectCreate

    s = Services(tmp_path / 'library')
    created = s.projects.create(
        ProjectCreate(title='Lines', text='བོད་ ཡིག།\nཆོས།', preserve_source_lines=True, auto_process=False),
        'lines-import',
    )
    source = created['source_edition']
    with s.workspace.repo.connection() as db:
        assert s.workspace.version(db, source['active_text_version_id']).preserve_source_lines
    draft = s.source_editing.open(
        source['source_edition_id'],
        SourceDraftOpen(operation_id='lines-open', base_text_version_id=source['active_text_version_id']),
    )
    assert draft['base_manifest_ref'] is None
    draft = save(
        s.source_editing,
        draft,
        passages=[SourcePassageEdit(segment_id=1, text='བོད་ ཡིག།\nཆོས་གསར།')],
        reason='Correct the second line',
    )
    finished = finish(s.source_editing, draft)
    with s.workspace.repo.connection() as db:
        version = s.workspace.version(db, finished['source_edition']['active_text_version_id'])
        assert version.source_text == 'བོད་ ཡིག།\nཆོས་གསར།' and version.preserve_source_lines
