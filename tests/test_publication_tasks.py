"""Publication preview rollback, atomic cancellation and renderer recovery."""

import concurrent.futures
import sys
import time

import pytest
from fastapi.testclient import TestClient
from test_backups import completed, upload

from kanava.api import Services, create_app
from kanava.backups import audit_database
from kanava.completion_contracts import PublicationTaskControl, PublicationTaskCreate
from kanava.contracts import PublicationRender, PublicationRequest
from kanava.errors import KanavaError
from scripts.serve_test import seed


@pytest.fixture
def publication(tmp_path):
    services = Services(tmp_path / 'library')
    p = seed(services)
    project_id = p['project']['project_id']
    request = PublicationRequest(
        source_edition_id=p['source_edition']['source_edition_id'],
        translation_edition_id=p['editions'][0]['translation_edition_id'],
        layout='target_source',
        mode='draft',
    )
    return services, project_id, request


def task_for(s, pid, request, op='capture', formats=None):
    document = s.publications.capture(pid, request, op)
    return s.publication_tasks.enqueue(
        pid,
        PublicationTaskCreate(
            operation_id='task-' + op,
            render=PublicationRender(document_id=document.document_id, formats=formats or ['html', 'text']),
        ),
    )


def authority_counts(s):
    with s.workspace.repo.connection() as db:
        return {
            name: db.execute('SELECT count(*) FROM ' + name).fetchone()[0]
            for name in [
                'artifacts',
                'records',
                'events',
                'operations',
                'entities',
                'settings',
                'heads',
                'ready',
            ]
        }


def claim(s, task, attempt='test-attempt'):
    with s.workspace.repo.transaction() as db:
        value, version = s.publication_tasks._get(db, task['task_id'])
        value.update(state='running', attempt_id=attempt, attempts=1)
        s.workspace.repo.put_entity(
            db, task['task_id'], 'publication_task', value, version, value['project_id']
        )
    return attempt


def test_preview_rolls_back_every_artifact_and_pages_exact_units(publication):
    s, pid, request = publication
    before = authority_counts(s)
    result = s.publications.preview(pid, request, start=1, limit=2)
    assert result['mode'] == 'unsaved_draft_preview'
    assert result['total_units'] == 4 and result['shown_units'] == 2 and result['next_start'] == 3
    assert 'data-segment="2"' in result['html'] and 'data-segment="3"' in result['html']
    assert 'data-segment="1"' not in result['html'] and 'data-segment="4"' not in result['html']
    assert authority_counts(s) == before
    with pytest.raises(KanavaError):
        s.publications.preview(pid, request, start=10)
    assert authority_counts(s) == before
    document = s.publications.capture(pid, request, 'after-preview')
    assert len(document.units) == 4


@pytest.mark.parametrize('mode', ['draft', 'final'])
def test_preview_respects_status_without_publishing_or_weakening_final_checks(publication, mode):
    s, pid, request = publication
    request = request.model_copy(update={'mode': mode})
    app = create_app(s.workspace.repo.directory, enable_workers=False)
    before = authority_counts(s)
    with TestClient(app, base_url='http://127.0.0.1') as client:
        response = client.post(
            f'/api/projects/{pid}/publication-preview?limit=2',
            json=request.model_dump(),
            headers={'X-Kanava-Client': 'local'},
        )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['mode'] == f'unsaved_{mode}_preview' and result['requested_mode'] == mode
    assert bool('Draft publication' in result['html']) == (mode == 'draft')
    assert 'unit-state' not in result['html']
    assert {d['code'] for d in result['diagnostics']} == {'NOT_READY'}
    assert all(d['message'] not in result['html'] for d in result['diagnostics'])
    assert result['shown_units'] == 2 and result['next_start'] == 2
    assert authority_counts(s) == before
    with pytest.raises(KanavaError) as error:
        s.publications.capture(pid, request.model_copy(update={'mode': 'final'}), 'still-not-ready')
    assert error.value.code == 'PUBLICATION_NOT_READY'
    assert len(error.value.diagnostics) == 4
    assert authority_counts(s) == before


def test_publication_control_route_cancels_the_current_task_version(publication):
    s, pid, request = publication
    task = task_for(s, pid, request)
    app = create_app(s.workspace.repo.directory, enable_workers=False)
    with TestClient(app, base_url='http://localhost', headers={'X-Kanava-Client': 'test'}) as client:
        path = f"/api/publication-tasks/{task['task_id']}"
        body = {
            'operation_id': 'cancel-publication',
            'action': 'cancel',
            'expected_version': task['entity_version'],
        }
        refused = client.post(
            path + '/control', json={**body, 'expected_version': task['entity_version'] + 1}
        )
        assert (refused.status_code, refused.json()['code']) == (409, 'REVISION_CONFLICT')

        cancelled = client.post(path + '/control', json=body).raise_for_status().json()
        assert cancelled['state'] == 'cancelled'
        assert client.get(path).raise_for_status().json() == cancelled
        assert not s.publication_tasks.run_next()


def test_real_renderer_commits_task_and_complete_batch_once(publication):
    s, pid, request = publication
    task = task_for(s, pid, request)
    assert s.publication_tasks.run_next()
    finished = s.publication_tasks.get(task['task_id'])
    assert finished['state'] == 'completed', finished
    assert finished['result_ref'] and finished['publication_id']
    assert not s.publication_tasks.run_next()
    replayed = task_for(s, pid, request)
    assert replayed['task_id'] == task['task_id'] and replayed['state'] == 'completed'
    assert replayed['publication_id'] == finished['publication_id']
    assert len(s.publications.list(pid)) == 1
    snapshot = s.publications.list(pid)[0]
    assert {out.format for out in snapshot.outputs} == {'html', 'text'}
    result = s.publication_tasks.control(
        task['task_id'],
        PublicationTaskControl(operation_id='late-cancel', expected_version=1, action='cancel'),
    )
    assert result['state'] == 'completed' and result['already_completed']
    audit_database(s.workspace.repo.path)


def test_cancelled_batch_cannot_commit_even_after_rendering(publication, monkeypatch):
    from kanava import publication_render

    s, pid, request = publication
    task = task_for(s, pid, request)
    attempt = claim(s, task)
    before = authority_counts(s)
    original = publication_render.render_text

    def cancel_after_render(document, **kwargs):
        output = original(document, **kwargs)
        latest = s.publication_tasks.get(task['task_id'])
        s.publication_tasks.control(
            task['task_id'],
            PublicationTaskControl(
                operation_id='cancel-race', expected_version=latest['entity_version'], action='cancel'
            ),
        )
        return output

    monkeypatch.setattr(publication_render, 'render_text', cancel_after_render)
    with pytest.raises(KanavaError, match='no longer authorized'):
        s.publication_tasks.render_attempt(task['task_id'], attempt)
    assert s.publication_tasks.get(task['task_id'])['state'] == 'cancelled'
    assert s.publications.list(pid) == []
    assert authority_counts(s)['heads'] == before['heads'] and authority_counts(s)['ready'] == before['ready']
    with s.workspace.repo.connection() as db:
        assert not db.execute(
            'SELECT 1 FROM operations WHERE idempotency_key=?', ('render:' + task['task_id'],)
        ).fetchone()


def test_active_renderer_process_is_terminated_on_cancellation(publication, monkeypatch):
    s, pid, request = publication
    task = task_for(s, pid, request)
    # Deterministic process-lifetime fixture, separate from the real renderer test.
    monkeypatch.setattr(
        s.publication_tasks,
        'renderer_command',
        lambda *_: [sys.executable, '-c', 'import time; time.sleep(60)'],
    )
    with concurrent.futures.ThreadPoolExecutor() as pool:
        future = pool.submit(s.publication_tasks.run_next)
        deadline = time.monotonic() + 10
        while s.publication_tasks.process is None and time.monotonic() < deadline:
            time.sleep(0.02)
        process = s.publication_tasks.process
        assert process is not None
        latest = s.publication_tasks.get(task['task_id'])
        s.publication_tasks.control(
            task['task_id'],
            PublicationTaskControl(
                operation_id='cancel-running', expected_version=latest['entity_version'], action='cancel'
            ),
        )
        assert future.result(timeout=10)
        assert process.poll() is not None
    assert s.publication_tasks.get(task['task_id'])['state'] == 'cancelled'
    assert not s.publications.list(pid)


def test_restart_pauses_old_attempt_and_explicit_retry_reuses_document(publication):
    s, pid, request = publication
    task = task_for(s, pid, request)
    old = claim(s, task, 'old-owner')
    s.publication_tasks.start()
    try:
        deadline = time.monotonic() + 5
        while s.publication_tasks.get(task['task_id'])['state'] == 'running' and time.monotonic() < deadline:
            time.sleep(0.02)
        paused = s.publication_tasks.get(task['task_id'])
        assert paused['state'] == 'paused'
        with pytest.raises(KanavaError):
            s.publication_tasks.render_attempt(task['task_id'], old)
    finally:
        s.publication_tasks.stop()
    retry = s.publication_tasks.control(
        task['task_id'],
        PublicationTaskControl(
            operation_id='retry', expected_version=paused['entity_version'], action='retry'
        ),
    )
    assert retry['document_ref'] == task['document_ref']
    s.publication_tasks.stop_event.clear()
    assert s.publication_tasks.run_next()
    assert s.publication_tasks.get(task['task_id'])['state'] == 'completed'
    assert len(s.publications.list(pid)) == 1


def test_restore_pauses_queued_publication_and_preserves_its_document(publication, tmp_path):
    s, pid, request = publication
    task = task_for(s, pid, request)
    archive = completed(s.backups, s.backups.enqueue('publication-backup'))
    destination = tmp_path / 'restored'
    completed(
        s.backups,
        s.backups.enqueue(
            'publication-restore',
            upload_id=upload(s.backups, archive['archive_path']),
            destination=str(destination),
        ),
    )
    restored = Services(destination)
    copied = restored.publication_tasks.get(task['task_id'])
    assert copied['state'] == 'paused' and copied['attempt_id'] is None
    assert copied['document_ref'] == task['document_ref']
    audit_database(restored.workspace.repo.path)


def test_cold_html_preview_uses_pinned_variable_fonts_without_static_conversion(publication, monkeypatch):
    from kanava import publication_render

    s, pid, request = publication
    before = authority_counts(s)

    def unexpected_conversion(*_):
        raise AssertionError('Interactive HTML previews must not instantiate static font faces.')

    monkeypatch.setattr(publication_render, 'static_font', unexpected_conversion)
    preview = s.publications.preview(pid, request)
    assert 'font-weight:100 900' in preview['html']
    assert 'font-weight:400 700' in preview['html']
    assert 'data:font/ttf;base64,' in preview['html']
    assert preview['shown_units'] == 4
    workbench = s.publications.preview(pid, request, workbench_fonts=True)
    assert 'url("/fonts/NotoSerifTibetan.ttf")' in workbench['html']
    assert 'data:font/ttf;base64,' not in workbench['html']
    assert workbench['preview_content_sha256'] == preview['preview_content_sha256']
    assert authority_counts(s) == before
