"""The bar's status and the Library desk: processing, per-edition progress, titles and last change."""
import json

import pytest
from fastapi.testclient import TestClient

from kanava import desk
from kanava.api import Services, create_app
from kanava.contracts import DraftSave, ReadingPositionSave, ReadyInput
from kanava.errors import KanavaError
from scripts.serve_test import rhythm, seed


@pytest.fixture
def library(tmp_path):
    services = Services(tmp_path / 'library')
    return services, seed(services)


def edition(summary, purpose):
    return next(item for item in summary['editions'] if item['purpose'] == purpose)


def test_status_reports_progress_per_edition_and_the_waiting_pipeline(library):
    s, project = library
    pid = project['project']['project_id']
    summary = desk.status(s, pid)
    assert [item['purpose'] for item in summary['editions']] == ['readable', 'close']
    readable = edition(summary, 'readable')
    assert (readable['total'], readable['accepted'], readable['ready']) == (4, 4, 0)
    assert readable['last_edited_at']
    # The seeded project's pipeline job waits for a worker, and no worker runs here.
    assert summary['processing']['state'] == 'queued'
    assert summary['processing']['counts']['queued'] == 1
    assert summary['processing']['worker_running'] is False
    assert summary['english_title'] is None


def test_ready_counts_follow_the_current_accepted_version(library):
    s, project = library
    pid = project['project']['project_id']
    eid = edition(desk.status(s, pid), 'readable')['translation_edition_id']
    s.editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), 'desk-ready-1')
    s.editor.ready(eid, 2, ReadyInput(revision=1, acknowledge_findings=True), 'desk-ready-2')
    assert edition(desk.status(s, pid), 'readable')['ready'] == 2
    # Changing the text withdraws Ready from that passage.
    s.editor.save(eid, 1, DraftSave(operation_id='desk-edit', client_id='desk-test', expected_sequence=0,
                                    expected_parent_revision=1, text='A changed translation.'))
    after = edition(desk.status(s, pid), 'readable')
    assert after['ready'] == 1
    assert after['last_edited_at'] >= edition(desk.status(s, pid), 'close')['last_edited_at']


def test_the_english_title_is_the_readable_editions_first_heading(tmp_path):
    s = Services(tmp_path / 'library')
    project = rhythm(s)
    summary = desk.status(s, project['project']['project_id'])
    assert summary['english_title'] == 'A Bank of Clouds in the Sky'
    assert all(item['title'] == 'A Bank of Clouds in the Sky' for item in summary['editions'])


def test_blocked_work_is_reported_and_resumed_together(library):
    s, project = library
    pid = project['project']['project_id']
    error = json.dumps({'code': 'RATE_LIMITED', 'message': 'Codex reported a usage or rate limit.', 'path': 'run', 'severity': 'error'})
    with s.workspace.repo.transaction() as db:
        db.execute("UPDATE jobs SET state='blocked',error=? WHERE project_id=? AND kind='pipeline'", (error, pid))
    blocked = desk.status(s, pid)['processing']
    assert blocked['state'] == 'blocked'
    assert blocked['active']['error']['code'] == 'RATE_LIMITED'
    assert [item['error']['code'] for item in blocked['attention']] == ['RATE_LIMITED']
    assert desk.resume(s, pid) == {'resumed': 1}
    resumed = desk.status(s, pid)['processing']
    assert resumed['state'] == 'queued' and resumed['attention'] == []
    assert desk.resume(s, pid) == {'resumed': 0}


def test_desk_summarises_a_page_of_texts_and_skips_unknown_ones(library):
    s, project = library
    other = rhythm(s)
    ids = [project['project']['project_id'], 'project_missing', other['project']['project_id']]
    result = desk.desk(s, ids)['projects']
    assert set(result) == {ids[0], ids[2]}
    assert result[ids[2]]['english_title'] == 'A Bank of Clouds in the Sky'
    assert edition(result[ids[2]], 'readable')['total'] == 22
    with pytest.raises(KanavaError):
        desk.desk(s, [f'project_{i}' for i in range(101)])


def test_place_is_the_edition_view_and_passage_last_used(library):
    s, project = library
    pid = project['project']['project_id']
    # Nothing recorded yet: the readable edition, in the editor, with no passage.
    place = desk.place(s, pid)['place']
    readable = edition(desk.status(s, pid), 'readable')
    assert place == {'translation_edition_id': readable['translation_edition_id'], 'view': 'editor', 'segment_id': None}
    close = edition(desk.status(s, pid), 'close')
    with s.workspace.repo.transaction() as db:
        s.workspace.repo.save_setting(db, pid, 'workspace', {'view': 'reader', 'editionId': close['translation_edition_id']}, 0)
    position = {'text_version_id': close['text_version_id'], 'segment_id': 3, 'side': 'target', 'offset': 0, 'inset': 0, 'layout': 'target_source'}
    s.reading.save_position(close['translation_edition_id'], ReadingPositionSave(position=position, expected_version=0))
    assert desk.place(s, pid)['place'] == {'translation_edition_id': close['translation_edition_id'], 'view': 'reader', 'segment_id': 3}
    # A position in the other view is not where the reader was.
    with s.workspace.repo.transaction() as db:
        s.workspace.repo.save_setting(db, pid, 'workspace', {'view': 'editor', 'editionId': close['translation_edition_id']}, 1)
    assert desk.place(s, pid)['place']['segment_id'] is None
    with pytest.raises(KanavaError):
        desk.place(s, 'project_missing')


def test_desk_routes(tmp_path):
    app = create_app(tmp_path / 'library', enable_workers=False)
    project = seed(app.state.services)
    pid = project['project']['project_id']
    with TestClient(app, base_url='http://127.0.0.1') as client:
        headers = {'X-Kanava-Client': 'desk-test'}
        assert client.get(f'/api/projects/{pid}/status', headers=headers).json()['processing']['state'] == 'queued'
        assert set(client.get(f'/api/library/desk?ids={pid}', headers=headers).json()['projects']) == {pid}
        assert client.post(f'/api/projects/{pid}/processing/resume', headers={**headers, 'X-Operation-Id': 'desk-resume'}).json() == {'resumed': 0}
        assert client.get('/api/projects/project_missing/status', headers=headers).status_code == 404
        assert client.get(f'/api/projects/{pid}/place', headers=headers).json()['place']['view'] == 'editor'
        overview = client.get(f'/api/library/desk?ids={pid}&overview=true', headers=headers).json()['projects'][pid]['overview']
        assert (overview['with_text'], overview['accepted'], overview['ready'], overview['total']) == (8, 8, 0, 8)


def test_overview_uses_editor_counts_for_blank_drafts_and_human_ready(library):
    s, project = library
    pid = project['project']['project_id']
    eid = edition(desk.status(s, pid), 'readable')['translation_edition_id']
    s.editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), 'overview-ready')
    s.editor.save(eid, 2, DraftSave(operation_id='overview-empty', client_id='test', expected_sequence=0,
                                  expected_parent_revision=1, text=''))
    summary = desk.desk(s, [pid], overview=True)['projects'][pid]
    assert (summary['overview']['with_text'], summary['overview']['accepted'], summary['overview']['ready']) == (7, 8, 1)
    assert summary['overview']['draft'] == 1
    assert summary['overview']['untranslated'] == 1
    for item in summary['editions']:
        assert item['counts'] == s.reading.index(item['translation_edition_id'])['counts']
        assert item['ready'] == item['counts']['ready']
    # The normal desk poll stays lightweight and does not add management details.
    assert 'overview' not in desk.desk(s, [pid])['projects'][pid]
    with pytest.raises(KanavaError):
        desk.desk(s, [f'project_{i}' for i in range(41)], overview=True)


def test_overview_counts_review_obligations_once_including_archived_editions(library):
    from kanava.completion_contracts import EditionUpdate
    from kanava.contracts import AnnotationInput, AnnotationSave
    from kanava.management import Management
    from kanava.note_contracts import ThreadPost, ThreadUpdate

    s, project = library
    pid = project['project']['project_id']
    eid = edition(desk.status(s, pid), 'readable')['translation_edition_id']
    other = edition(desk.status(s, pid), 'close')['translation_edition_id']
    root = s.note_threads.post(pid, ThreadPost(operation_id='overview-note', note_id='overview-note',
        edition_id=eid, segment_id=1, body='An unresolved review question.', assigned_to='unassigned'))
    s.note_threads.post(pid, ThreadPost(operation_id='overview-reply', note_id='overview-reply',
        edition_id=eid, parent_id=root['annotation_id'], body='A reply is not another obligation.'))
    closed = s.note_threads.post(pid, ThreadPost(operation_id='overview-closed', note_id='overview-closed',
        edition_id=eid, body='Completed question.', assigned_to='reviewer'))
    s.note_threads.update(pid, closed['annotation_id'], ThreadUpdate(operation_id='overview-close', edition_id=eid,
        expected_revision=closed['entity_version'], state='completed'))
    s.note_threads.post(pid, ThreadPost(operation_id='overview-archived-note', note_id='overview-archived-note',
        edition_id=other, segment_id=1, body='Keep this obligation after archiving.', assigned_to='reviewer'))
    with s.workspace.repo.connection() as db:
        value, version = s.workspace.repo.entity(db, other, kind='translation_edition')
    Management(s).update_edition(other, EditionUpdate(operation_id='overview-archive', expected_version=version,
        name=value['name'], archived=True))
    s.annotations.save(pid, 'overview-apparatus', AnnotationSave(operation_id='overview-apparatus', expected_revision=0,
        annotation=AnnotationInput(type='pedurma', body='Source apparatus is not a review task.')))
    summary = desk.desk(s, [pid], overview=True)['projects'][pid]
    assert summary['overview']['open_threads'] == 2
    assert summary['overview']['assignments'] == {'reviewer': 1, 'translator': 0, 'unassigned': 1}
    assert summary['overview']['total'] == 4
    assert summary['overview']['last_activity_at'] >= root['updated_at']


def test_overview_reports_draft_text_without_claiming_acceptance(library):
    from kanava.contracts import EditionCreate

    s, project = library
    pid = project['project']['project_id']
    source = project['source_edition']
    result = s.projects.add_edition(pid, EditionCreate(name='Imported draft', language='en', purpose='custom',
        source_edition_id=source['source_edition_id'], text_version_id=source['active_text_version_id']), 'overview-draft-edition')
    eid = result['edition']['translation_edition_id']
    s.editor.save(eid, 1, DraftSave(operation_id='overview-imported-text', client_id='test', expected_sequence=0,
                                  expected_parent_revision=0, text='Existing translation text.'))
    summary = desk.desk(s, [pid], overview=True)['projects'][pid]
    draft = next(e for e in summary['editions'] if e['translation_edition_id'] == eid)
    assert (draft['accepted'], draft['ready'], draft['counts']['draft'], draft['counts']['untranslated']) == (0, 0, 1, 3)
    assert summary['overview']['with_text'] == 9
    assert summary['overview']['accepted'] == 8


def test_unsegmented_status_tracks_the_requested_source(tmp_path):
    app = create_app(tmp_path / 'library', enable_workers=False)
    with TestClient(app, base_url='http://127.0.0.1') as client:
        headers = {'X-Kanava-Client': 'desk-test', 'X-Operation-Id': 'desk-paused-import'}
        created = client.post('/api/projects', headers=headers, json={'text': 'བོད།', 'auto_process': False}).json()
        pid = created['project']['project_id']
        version = created['source_edition']['active_text_version_id']
        # Another source in the same project can be running while this source remains paused.
        with app.state.services.workspace.repo.transaction() as db:
            db.execute("""INSERT INTO jobs
                SELECT 'other-job', project_id, NULL, kind, json_set(payload,'$.text_version_id','other-version'),
                       'running', NULL, NULL, created_at, updated_at FROM jobs WHERE id=?""", (created['job_id'],))
        status_url = f'/api/projects/{pid}/status'
        summary = client.get(status_url, headers=headers, params={'text_version_id': version}).json()
        assert summary['processing']['state'] == 'running'
        assert summary['source_status']['processing']['state'] == 'paused'
        assert summary['source_status']['processing']['active']['job_id'] == created['job_id']
        assert summary['source_status']['total'] is None
        assert edition(summary, 'readable')['total'] is None
        assert 'source_status' not in client.get(status_url, headers=headers).json()
