import pytest
from fastapi.testclient import TestClient
from test_publications import published as published
from test_publications import ready

from kanava.api import Services, create_app
from kanava.contracts import (
    DraftCommit,
    DraftSave,
    GlossaryEntry,
    Mark,
    PolicyInput,
    ReadingPosition,
    ReadingPositionSave,
    ReadingWindow,
    ReadyInput,
)
from kanava.errors import KanavaError


def test_reading_window_uses_selected_edition_and_exact_ready_authority(published):
    services, project, request = published
    eid = request.translation_edition_id
    index = services.reading.index(eid)
    assert index['total'] == 2 and [r['segment_id'] for r in index['items']] == [1, 2]
    assert not any('source_text' in r or 'target_text' in r for r in index['items'])
    units = services.reading.window(eid, ReadingWindow(segment_ids=[2, 1]))['units']
    assert [u.segment_id for u in units] == [2, 1] and not any(u.ready for u in units)
    assert units[1].source_text == 'བོད་ ཡིག།' and units[1].phonetic_text == 'bö yik.'
    ready(published)
    assert all(u.ready for u in services.reading.window(eid, ReadingWindow(segment_ids=[1, 2]))['units'])
    services.policies.save(
        'new-term',
        PolicyInput(
            name='Changed policy',
            scope='global',
            entries=[GlossaryEntry(entry_id='term', headword='བོད་', preferred='Tibet')],
        ),
        'policy-save',
    )
    units = services.reading.window(eid, ReadingWindow(segment_ids=[1, 2]))['units']
    assert not units[0].ready and units[1].ready
    assert 'POLICY_OUTDATED' in {d.code for d in units[0].diagnostics}
    assert project['source_edition']['active_text_version_id'] == index['text_version_id']


def test_reading_search_finds_latest_draft_and_uses_literal_matching(published):
    services, _, request = published
    eid = request.translation_edition_id
    services.editor.save(
        eid,
        1,
        DraftSave(
            client_id='reader',
            operation_id='draft-search',
            expected_sequence=0,
            expected_parent_revision=1,
            text='Reader [.*] ā',
        ),
    )
    assert [r['segment_id'] for r in services.reading.index(eid, '[.*]', 'target')['items']] == [1]
    assert services.reading.index(eid, '[.*]', 'source')['items'] == []
    assert services.reading.index(eid, 'Does not exist')['items'] == []
    window = services.reading.window(eid, ReadingWindow(segment_ids=[1]))
    assert window['units'][0].target_text == 'Reader [.*] ā' and window['units'][0].draft_ref
    assert not window['units'][0].ready


def test_reading_search_includes_a_draft_before_any_accepted_translation(work, segmented):
    services = Services(work[0].repo.directory)
    eid = segmented['editions'][0]['translation_edition_id']
    services.editor.save(
        eid,
        1,
        DraftSave(
            client_id='reader',
            operation_id='first-draft',
            expected_sequence=0,
            expected_parent_revision=0,
            text='Unaccepted draft',
        ),
    )
    index = services.reading.index(eid, 'Unaccepted', 'target')
    assert len(index['items']) == 1 and index['items'][0]['target_length'] == len('Unaccepted draft')
    assert (
        services.reading.window(eid, ReadingWindow(segment_ids=[1]))['units'][0].target_text
        == 'Unaccepted draft'
    )


def test_logical_reader_position_is_owned_versioned_and_survives_restart(published):
    services, project, request = published
    eid = request.translation_edition_id
    position = ReadingPosition(
        text_version_id=project['source_edition']['active_text_version_id'],
        segment_id=2,
        side='source',
        offset=2,
        inset=-15.0,
        layout='target_phonetics_source',
    )
    saved = services.reading.save_position(eid, ReadingPositionSave(expected_version=0, position=position))
    assert saved['version'] == 1
    assert Services(services.workspace.repo.directory).reading.position(eid) == saved
    with pytest.raises(KanavaError) as conflict:
        services.reading.save_position(eid, ReadingPositionSave(expected_version=0, position=position))
    assert conflict.value.code == 'REVISION_CONFLICT'
    with pytest.raises(KanavaError):
        services.reading.save_position(
            eid,
            ReadingPositionSave(
                expected_version=1, position=position.model_copy(update={'text_version_id': 'another-source'})
            ),
        )
    with pytest.raises(KanavaError):
        services.reading.window(eid, ReadingWindow(segment_ids=[1, 1]))
    with pytest.raises(KanavaError):
        services.reading.window(eid, ReadingWindow(segment_ids=[999]))


def test_reader_http_window_is_bounded_and_returns_no_publication_side_effect(published):
    services, project, request = published
    app = create_app(services.workspace.repo.directory, allowed_hosts={'testserver'}, enable_workers=False)
    with TestClient(app) as client:
        response = client.post(
            f'/api/editions/{request.translation_edition_id}/reading-window',
            json={'segment_ids': [1, 2]},
            headers={'X-Kanava-Client': 'reader'},
        )
        assert response.status_code == 200, response.text
        assert len(response.json()['units']) == 2
        assert (
            client.post(
                f'/api/editions/{request.translation_edition_id}/reading-window',
                json={'segment_ids': list(range(1, 122))},
                headers={'X-Kanava-Client': 'reader'},
            ).status_code
            == 422
        )
        assert services.publications.list(project['project']['project_id']) == []


def test_reader_and_editor_retain_accepted_marks_after_reload(published):
    services, _, request = published
    eid = request.translation_edition_id
    state = services.editor.state(eid, 1)
    text = state['head']['target_text']
    marks = [Mark(start=0, end=len(text), kind='italic', href=None)]
    services.editor.save(
        eid,
        1,
        DraftSave(
            client_id='reader',
            operation_id='marks',
            expected_sequence=0,
            expected_parent_revision=1,
            text=text,
            alignment=services.editor._head_alignment(state['head']),
            marks=marks,
        ),
    )
    services.editor.commit(
        eid,
        1,
        DraftCommit(
            operation_id='commit-marks', expected_sequence=1, expected_parent_revision=1, reason='Italic text'
        ),
    )
    restarted = Services(services.workspace.repo.directory)
    unit = restarted.reading.window(eid, ReadingWindow(segment_ids=[1]))['units'][0]
    assert unit.target_marks == marks and unit.target_text == text
    # The read model must also work when no editable draft projection is present.
    with restarted.workspace.repo.transaction() as db:
        db.execute('DELETE FROM drafts WHERE edition_id=? AND segment_id=1', (eid,))
    app = create_app(restarted.workspace.repo.directory, allowed_hosts={'testserver'}, enable_workers=False)
    with TestClient(app) as client:
        row = client.get(f'/api/editions/{eid}/segments?limit=1').json()['rows'][0]
        assert row['draft'] is None and row['marks'] == [mark.model_dump() for mark in marks]
    assert restarted.reading.window(eid, ReadingWindow(segment_ids=[1]))['units'][0].target_marks == marks


def test_editor_window_and_position_use_exact_rows_and_independent_view_preferences(published):
    services, project, request = published
    eid = request.translation_edition_id
    window = services.reading.window(eid, ReadingWindow(segment_ids=[2, 1]), editable=True)
    assert [row['segment'].segment_id for row in window['rows']] == [2, 1]
    assert all(
        row['head']['target_text'] == unit.target_text
        for row, unit in zip(window['rows'], window['units'], strict=True)
    )
    position = ReadingPosition(
        text_version_id=project['source_edition']['active_text_version_id'], segment_id=2
    )
    services.reading.save_position(eid, ReadingPositionSave(expected_version=0, position=position), 'editor')
    assert services.reading.position(eid)['position'] is None
    assert (
        Services(services.workspace.repo.directory).reading.position(eid, 'editor')['position']['segment_id']
        == 2
    )


def test_undo_is_a_new_audited_draft_and_formatting_changes_clear_ready(published, person_actor):
    services, _, request = published
    eid = request.translation_edition_id
    ready(published)
    head = services.editor.state(eid, 1)['head']
    original = head['target_text']
    changed = services.editor.save(
        eid,
        1,
        DraftSave(
            client_id='writer',
            operation_id='italic',
            expected_sequence=0,
            expected_parent_revision=1,
            text=original,
            alignment=services.editor._head_alignment(head),
            marks=[Mark(start=0, end=len(original), kind='italic')],
        ),
    )
    assert not services.editor.state(eid, 1)['ready']
    with pytest.raises(KanavaError) as unaccepted:
        services.editor.ready(
            eid, 1, ReadyInput(revision=1, acknowledge_findings=True), 'ready-before-format-acceptance'
        )
    assert unaccepted.value.code == 'ALIGNMENT_INCOMPLETE'
    undone = services.editor.save(
        eid,
        1,
        DraftSave(
            client_id='writer',
            operation_id='undo',
            expected_sequence=changed['sequence'],
            expected_parent_revision=1,
            text=original,
            alignment=services.editor._head_alignment(head),
            action='undo',
        ),
    )
    assert undone['sequence'] == changed['sequence'] + 1 and undone['marks'] == []
    assert services.editor.state(eid, 1)['head'] == head
    with services.workspace.repo.connection() as db:
        event = db.execute(
            (
                "SELECT artifact_ref FROM events WHERE entity_id=? AND kind='draft.saved' ORDER BY sequence "
                "DESC LIMIT 1"
            ),
            (eid,),
        ).fetchone()
        assert services.workspace.repo.document(db, event[0])['action'] == 'undo'
