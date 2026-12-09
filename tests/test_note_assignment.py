"""Assignment is optional; only an open Translator thread starts AI work."""

import pytest
from test_note_threads import notes as notes
from test_note_threads import post, update

from kanava.api import Services
from kanava.contracts import AnnotationInput
from kanava.note_contracts import ThreadPost, ThreadRetry, ThreadUpdate
from kanava.pipeline import Pipeline
from kanava.storage import identity
from scripts.annotation_fixture import NoteCli


def test_new_threads_default_to_translator_without_reassigning_legacy_notes(notes):
    s, pid, eid, _ = notes
    request = ThreadPost(
        operation_id=identity(), note_id=identity(), edition_id=eid, segment_id=1, body='Clarify the wording.'
    )
    note = s.note_threads.post(pid, request)
    assert note['assigned_to'] == 'translator'
    assert s.note_threads.comments(pid, note['annotation_id'])['thread']['task']['state'] == 'queued'
    assert AnnotationInput(type='editorial', body='Earlier annotation.').assigned_to == 'reviewer'


@pytest.mark.parametrize('role', ['reviewer', 'unassigned'])
def test_non_translator_threads_and_comments_do_not_queue_work(notes, role):
    s, pid, eid, _ = notes
    note = post(s, pid, eid, segment_id=1, assigned_to=role)
    post(s, pid, eid, 'A later comment.', parent_id=note['annotation_id'])
    thread = s.note_threads.comments(pid, note['annotation_id'])['thread']
    assert thread['assigned_to'] == role and thread['task'] is None


def test_unassignment_cancels_once_persists_and_keeps_history(notes):
    s, pid, eid, _ = notes
    note = post(s, pid, eid, segment_id=1, assigned_to='translator')
    request = ThreadUpdate(
        operation_id=identity(),
        edition_id=eid,
        expected_revision=note['entity_version'],
        assigned_to='unassigned',
    )
    cleared = s.note_threads.update(pid, note['annotation_id'], request)
    assert s.note_threads.update(pid, note['annotation_id'], request) == cleared
    restarted = Services(s.workspace.repo.directory)
    thread = restarted.note_threads.comments(pid, note['annotation_id'])['thread']
    assert thread['state'] == 'open' and thread['assigned_to'] == 'unassigned'
    assert thread['task']['state'] == 'cancelled'
    assert len(s.editorial.history(pid, note['annotation_id'])['entries']) == 2
    assert not Pipeline(s, NoteCli(s)).run_next()
    post(s, pid, eid, 'Still unassigned.', parent_id=note['annotation_id'])
    assert s.note_threads.comments(pid, note['annotation_id'])['thread']['task']['state'] == 'cancelled'
    with pytest.raises(ValueError):
        ThreadUpdate(operation_id=identity(), edition_id=eid, expected_revision=2, assigned_to='both')
    reassigned = update(s, pid, eid, cleared, assigned_to='translator')
    assert reassigned['assigned_to'] == 'translator'
    assert s.note_threads.comments(pid, note['annotation_id'])['thread']['task']['state'] == 'queued'


def test_unassignment_while_ai_runs_rejects_its_late_result(notes):
    s, pid, eid, _ = notes
    note = post(s, pid, eid, segment_id=1, assigned_to='translator')
    cli = NoteCli(s, during=lambda: update(s, pid, eid, note, assigned_to='unassigned'))
    assert Pipeline(s, cli).run_next()
    thread = s.note_threads.comments(pid, note['annotation_id'])
    assert thread['thread']['assigned_to'] == 'unassigned'
    assert thread['thread']['task']['state'] == 'cancelled' and thread['entries'] == []
    assert s.editor.state(eid, 1)['draft'] is None


def test_unassigned_thread_cannot_retry_until_explicitly_reassigned(notes):
    from kanava.errors import KanavaError

    s, pid, eid, _ = notes
    note = post(s, pid, eid, segment_id=1, assigned_to='unassigned')
    with pytest.raises(KanavaError):
        s.note_threads.retry(
            pid,
            note['annotation_id'],
            ThreadRetry(operation_id=identity(), edition_id=eid, expected_revision=note['entity_version']),
        )
    complete = update(s, pid, eid, note, state='completed')
    assert complete['assigned_to'] == 'unassigned'
    reopened = update(s, pid, eid, complete, state='open')
    assert reopened['assigned_to'] == 'unassigned'
    assert s.note_threads.comments(pid, note['annotation_id'])['thread']['task'] is None
