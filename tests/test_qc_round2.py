"""Adversarial checks at annotation execution and retention boundaries."""

import pytest
from test_note_threads import notes as notes
from test_note_threads import post

from kanava.completion_contracts import ProjectManage
from kanava.contracts import Project
from kanava.errors import KanavaError
from kanava.pipeline import Pipeline
from kanava.storage import identity
from scripts.annotation_fixture import NoteCli


def archive(s, pid):
    with s.workspace.repo.connection() as db:
        project, version = s.workspace.repo.entity(db, pid, Project, 'project')
    return s.management.update_project(
        pid,
        ProjectManage(
            operation_id=identity(),
            expected_version=version,
            title=project.title,
            author=project.author,
            description=project.description,
            archived=True,
        ),
    )


def test_qc_archiving_a_project_during_translator_work_prevents_automatic_text_changes(notes):
    s, pid, eid, _ = notes
    note = post(s, pid, eid, segment_id=1, assigned_to='translator')
    assert Pipeline(s, NoteCli(s, during=lambda: archive(s, pid))).run_next()
    assert s.editor.state(eid, 1)['draft'] is None
    thread = s.note_threads.comments(pid, note['annotation_id'])
    assert thread['thread']['state'] == 'open'
    assert thread['entries'][0]['translator_result']['stale']


def test_qc_archived_project_cannot_queue_new_translator_work(notes):
    s, pid, eid, _ = notes
    archive(s, pid)
    with pytest.raises(KanavaError):
        post(s, pid, eid, segment_id=1, assigned_to='translator')


def test_qc_archived_queued_work_does_not_make_a_model_call_and_can_resume_after_restore(notes):
    s, pid, eid, _ = notes
    note = post(s, pid, eid, segment_id=1, assigned_to='translator')
    archived = archive(s, pid)
    cli = NoteCli(s)
    worker = Pipeline(s, cli)
    assert worker.run_next() and cli.calls == []
    thread = s.note_threads.comments(pid, note['annotation_id'])['thread']
    assert thread['task']['state'] == 'blocked' and thread['state'] == 'open'
    s.management.update_project(
        pid,
        ProjectManage(
            operation_id=identity(),
            expected_version=archived['entity_version'],
            title=archived['title'],
            author=archived['author'],
            description=archived['description'],
            archived=False,
        ),
    )
    worker.control(thread['task']['id'], 'resume')
    assert worker.run_next() and len(cli.calls) == 1
    assert s.note_threads.comments(pid, note['annotation_id'])['thread']['state'] == 'completed'


def test_qc_empty_shared_collection_skips_unrelated_reviews_but_clearing_instructions_does_not(
    notes, monkeypatch
):
    from unittest.mock import Mock

    from kanava.contracts import PolicyInput

    s, _, _, _ = notes
    review = Mock(wraps=s.policies.review_context)
    monkeypatch.setattr(s.policies, 'review_context', review)
    s.policies.save('empty-shared', PolicyInput(name='Empty collection', scope='global'), identity())
    review.assert_not_called()
    s.policies.save(
        'empty-shared',
        PolicyInput(name='Renamed empty collection', scope='global', expected_revision=1),
        identity(),
    )
    review.assert_not_called()
    s.policies.save(
        'empty-shared',
        PolicyInput(
            name='Now has instructions',
            scope='global',
            expected_revision=2,
            guidelines={'style': 'Use plain English.'},
        ),
        identity(),
    )
    assert review.call_count == 1
    s.policies.save(
        'empty-shared',
        PolicyInput(name='Instructions removed', scope='global', expected_revision=3),
        identity(),
    )
    assert review.call_count == 2
