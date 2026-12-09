"""Thread scope, automatic AI assignment, freshness, and shared annotation history."""

import pytest
from fastapi.testclient import TestClient

from kanava.api import Services, create_app
from kanava.contracts import DraftSave, ExecutionRecord
from kanava.errors import KanavaError
from kanava.note_contracts import AnnotationResponse, ThreadPost, ThreadUpdate
from kanava.pipeline import Pipeline
from kanava.storage import identity
from scripts.annotation_fixture import NoteCli
from scripts.serve_test import seed


@pytest.fixture
def notes(tmp_path):
    s = Services(tmp_path)
    p = seed(s)
    with s.workspace.repo.transaction() as db:
        db.execute("UPDATE jobs SET state='cancelled'")
    return s, p['project']['project_id'], p['editions'][0]['translation_edition_id'], p


def post(s, pid, eid, body='Please clarify this wording.', **kw):
    kw.setdefault('assigned_to', 'reviewer')
    return s.note_threads.post(
        pid, ThreadPost(operation_id=identity(), note_id=identity('note_'), edition_id=eid, body=body, **kw)
    )


def update(s, pid, eid, note, **kw):
    return s.note_threads.update(
        pid,
        note['annotation_id'],
        ThreadUpdate(operation_id=identity(), edition_id=eid, expected_revision=note['entity_version'], **kw),
    )


def test_project_and_pair_views_share_original_posts_and_nested_comments(notes):
    s, pid, eid, p = notes
    project = post(s, pid, eid, 'A project-wide note.')
    pair = post(s, pid, eid, segment_id=1)
    reply = post(s, pid, eid, 'A reply.', parent_id=pair['annotation_id'])
    post(s, pid, eid, 'Nested response.', parent_id=reply['annotation_id'])
    assert s.note_threads.list(pid, eid)['total'] == 2
    assert (
        s.note_threads.list(pid, eid, scope='project')['entries'][0]['annotation_id']
        == project['annotation_id']
    )
    page = s.note_threads.list(pid, eid, scope='pair', segment_id=1)
    assert page['total'] == 1 and page['entries'][0]['reply_count'] == 2
    assert [n['depth'] for n in s.note_threads.comments(pid, pair['annotation_id'])['entries']] == [1, 2]
    other = p['editions'][1]['translation_edition_id']
    assert s.note_threads.list(pid, other, scope='pair', segment_id=1)['total'] == 0
    assert s.note_threads.list(pid, eid, query='NESTED')['total'] == 1
    assert s.note_threads.counts(eid)['counts'] == [{'segment_id': 1, 'total': 1, 'open': 1}]


def test_completed_and_closed_are_distinct_and_history_retains_original(notes):
    s, pid, eid, _ = notes
    note = post(s, pid, eid, segment_id=1)
    done = update(s, pid, eid, note, state='completed')
    with pytest.raises(KanavaError):
        update(s, pid, eid, done, state='closed')
    closed = update(s, pid, eid, done, state='closed', reason='Duplicate discussion.')
    assert closed['closure_reason'] == 'Duplicate discussion.'
    assert len(s.editorial.history(pid, note['annotation_id'])['entries']) == 3
    assert s.note_threads.list(pid, eid, state='completed')['total'] == 0
    assert s.note_threads.list(pid, eid, state='closed')['total'] == 1


def test_translator_automatically_writes_an_attributed_draft_and_thread_reply(notes):
    s, pid, eid, _ = notes
    note = post(s, pid, eid, segment_id=1, assigned_to='translator')
    cli = NoteCli(s)
    pipeline = Pipeline(s, cli)
    assert pipeline.run_next()
    thread = s.note_threads.comments(pid, note['annotation_id'])
    assert thread['thread']['state'] == 'completed', thread
    assert thread['entries'][0]['actor'] == 'translator-ai'
    assert thread['entries'][0]['translator_result']['applied']
    state = s.editor.state(eid, 1)
    assert state['draft']['text'] == 'Written Tibetan.'
    assert state['draft']['origin'] == 'ai_annotation'
    assert state['head']['revision'] == 1 and not state['ready']
    assert cli.calls[0]['context']['whole_source']['source_text'].count('བོད་') == 4
    with s.workspace.repo.connection() as db:
        raw = s.workspace.repo.document(db, thread['entries'][0]['execution_ref'])
        execution = ExecutionRecord.model_validate(raw)
        response = AnnotationResponse.model_validate_json(
            s.workspace.repo.content(db, execution.response_ref)
        )
    result = s.note_tasks.commit(execution.request_id, response, execution, thread['thread']['task']['id'])
    assert result['applied']
    assert s.note_threads.comments(pid, note['annotation_id'])['thread']['reply_count'] == 1
    assert s.editor.state(eid, 1)['draft']['sequence'] == 1


def test_reviewer_assignment_never_queues_ai_and_reassignment_cancels_pending_work(notes):
    s, pid, eid, _ = notes
    note = post(s, pid, eid, segment_id=1)
    assert s.note_threads.list(pid, eid)['entries'][0]['task'] is None
    note = update(s, pid, eid, note, assigned_to='translator')
    assert s.note_threads.list(pid, eid)['entries'][0]['task']['state'] == 'queued'
    update(s, pid, eid, note, assigned_to='reviewer')
    assert s.note_threads.list(pid, eid)['entries'][0]['task']['state'] == 'cancelled'


def test_translator_receives_complete_policy_without_duplicated_collection_payloads(notes):
    from kanava.contracts import GlossaryEntry, Guidelines, PolicyInput
    from kanava.integrity import digest, json_bytes

    s, pid, eid, _ = notes
    s.policies.save(
        'annotation-policy',
        PolicyInput(
            name='Full annotation policy',
            scope='global',
            entries=[
                GlossaryEntry(
                    entry_id='term-a', headword='བོད་', preferred='Tibetan', rationale='First rationale.'
                ),
                GlossaryEntry(entry_id='term-b', headword='ཡིག་', preferred='text', context='Second context.'),
            ],
            guidelines=Guidelines(
                translation='Retain the complete instruction. ' * 30, style='Retain this exact style rule.'
            ),
        ),
        'annotation-policy-import',
    )
    root = post(s, pid, eid, segment_id=1, assigned_to='translator')
    cli = NoteCli(s, edit=False)
    assert Pipeline(s, cli).run_next()
    context = cli.calls[0]['context']
    projected = context['policy']
    with s.workspace.repo.connection() as db:
        reply = s.note_threads.comments(pid, root['annotation_id'])['entries'][0]
        execution = s.workspace.repo.document(db, reply['execution_ref'])
        request = s.workspace.repo.load(db, execution['request_id'], kind='model_request')
        retained = s.workspace.repo.document(db, request['context_ref'])
    raw = retained['policy']
    assert projected['policy_snapshot_ref'] == digest(json_bytes(raw))
    table = projected['glossary']
    reconstructed = [
        {**table['common_fields'], **dict(zip(table['columns'], row, strict=True))} for row in table['rows']
    ]
    assert reconstructed == raw['entries']
    assert projected['guidelines'] == raw['guidelines']
    assert projected['baseline'] == raw['baseline']
    assert all(
        'entries' not in collection and 'guidelines' not in collection
        for collection in projected['collections']
    )
    assert context['whole_source'] == retained['whole_source']
    assert len(json_bytes(projected)) < len(json_bytes(raw))
    assert s.note_threads.comments(pid, root['annotation_id'])['thread']['state'] == 'completed'


@pytest.mark.parametrize('change', ['text', 'comment', 'assignment', 'closed'])
def test_late_ai_never_overwrites_newer_text_or_a_changed_thread(notes, change):
    s, pid, eid, _ = notes
    note = post(s, pid, eid, segment_id=1, assigned_to='translator')

    def during():
        if change == 'text':
            s.editor.save(
                eid,
                1,
                DraftSave(
                    client_id='human',
                    operation_id=identity(),
                    expected_sequence=0,
                    expected_parent_revision=1,
                    text='Human work stays.',
                ),
            )
        elif change == 'comment':
            post(s, pid, eid, 'New instructions supersede the pending task.', parent_id=note['annotation_id'])
        elif change == 'assignment':
            update(s, pid, eid, note, assigned_to='reviewer')
        else:
            update(s, pid, eid, note, state='closed', reason='No longer required.')

    pipeline = Pipeline(s, NoteCli(s, during=during))
    assert pipeline.run_next()
    state = s.editor.state(eid, 1)
    assert state['draft']['text'] == 'Human work stays.' if change == 'text' else state['draft'] is None
    thread = s.note_threads.comments(pid, note['annotation_id'])
    assert thread['thread']['state'] != 'completed'
    if change == 'text':
        assert thread['entries'][0]['translator_result']['stale']
        assert not thread['entries'][0]['translator_result']['applied']


def test_project_wide_translator_work_can_reply_but_cannot_edit_an_unspecified_pair(notes):
    s, pid, eid, _ = notes
    note = post(s, pid, eid, 'Explain the project terminology.', assigned_to='translator')
    assert Pipeline(s, NoteCli(s, edit=False)).run_next()
    assert s.note_threads.comments(pid, note['annotation_id'])['thread']['state'] == 'completed'
    assert s.editor.state(eid, 1)['draft'] is None


def test_needs_review_stays_open_and_ai_comments_do_not_schedule_themselves(notes):
    s, pid, eid, _ = notes
    note = post(s, pid, eid, segment_id=1, assigned_to='translator')
    assert Pipeline(s, NoteCli(s, outcome='needs_review', edit=False)).run_next()
    thread = s.note_threads.comments(pid, note['annotation_id'])
    assert thread['thread']['state'] == 'open' and len(thread['entries']) == 1
    with s.workspace.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM jobs WHERE kind='annotation'").fetchone()[0] == 1
    post(s, pid, eid, 'Here is the requested detail.', parent_id=thread['entries'][0]['annotation_id'])
    assert s.note_threads.comments(pid, note['annotation_id'])['thread']['task']['state'] == 'queued'


def test_thread_retry_route_requeues_blocked_work_without_claiming_completion(notes):
    s, pid, eid, _ = notes
    note = post(s, pid, eid, segment_id=1, assigned_to='translator')
    cli = NoteCli(s)

    def blocked(_profile):
        raise KanavaError('RATE_LIMITED', 'Fixture account unavailable.')

    cli.preflight = blocked
    assert Pipeline(s, cli).run_next()
    thread = s.note_threads.comments(pid, note['annotation_id'])['thread']
    assert thread['state'] == 'open' and thread['task']['state'] == 'blocked'
    app = create_app(s.workspace.repo.directory, enable_workers=False)
    with TestClient(app, base_url='http://localhost', headers={'X-Kanava-Client': 'test'}) as client:
        path = f"/api/projects/{pid}/threads/{note['annotation_id']}/retry"
        body = {
            'operation_id': 'retry-translator',
            'edition_id': eid,
            'expected_revision': note['entity_version'],
        }
        job = client.post(path, json=body).raise_for_status().json()
        assert job['job_id'] != thread['task']['id']
        assert client.post(path, json=body).raise_for_status().json() == job
        refused = client.post(path, json={**body, 'operation_id': 'retry-already-queued'})
        assert (refused.status_code, refused.json()['code']) == (409, 'REVISION_CONFLICT')
    assert Pipeline(s, NoteCli(s, edit=False)).run_next()
    assert s.note_threads.comments(pid, note['annotation_id'])['thread']['state'] == 'completed'


def test_auto_edit_clears_ready_but_never_adds_a_human_review(notes, person_actor):
    from kanava.contracts import ReadyInput

    s, pid, eid, _ = notes
    s.editor.ready(eid, 1, ReadyInput(revision=1, ready=True, acknowledge_findings=True), 'human-ready')
    post(s, pid, eid, segment_id=1, assigned_to='translator')
    assert Pipeline(s, NoteCli(s)).run_next()
    state = s.editor.state(eid, 1)
    assert not state['ready']
    assert len([r for r in state['reviews'] if r['reviewer_kind'] == 'human']) == 1


def test_reply_retains_an_earlier_target_anchor_without_rebinding_it(notes):
    from kanava.contracts import AnnotationInput, AnnotationSave

    s, pid, eid, p = notes
    original = s.annotations.save(
        pid,
        'historical-note',
        AnnotationSave(
            operation_id='historical',
            expected_revision=0,
            annotation=AnnotationInput(
                type='editorial',
                body='Earlier exact wording.',
                anchor_side='target',
                revision=1,
                text_version_id=p['source_edition']['active_text_version_id'],
                translation_edition_id=eid,
                segment_id=1,
                start=0,
                end=7,
                anchor_text='Tibetan',
            ),
        ),
    )
    s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id=identity(),
            client_id='human',
            expected_sequence=0,
            expected_parent_revision=1,
            text='Changed in the meantime.',
        ),
    )
    reply = post(s, pid, eid, 'Discuss the earlier selection.', parent_id=original['annotation_id'])
    assert reply['anchor_ref'] == original['anchor_ref']
    assert reply['anchor_text'] == 'Tibetan'
    assert (
        s.note_threads.list(pid, eid, scope='pair', segment_id=1)['entries'][0]['anchor_status']
        == 'unresolved'
    )


def test_editing_a_comment_changes_thread_activity_without_duplicating_the_root(notes):
    s, pid, eid, _ = notes
    note = post(s, pid, eid, segment_id=1)
    reply = post(s, pid, eid, 'Old reply.', parent_id=note['annotation_id'])
    before = s.note_threads.list(pid, eid)['entries'][0]
    update(s, pid, eid, reply, body='Updated reply.')
    after = s.note_threads.list(pid, eid)['entries'][0]
    assert after['reply_count'] == before['reply_count'] == 1
    assert after['activity'] != before['activity']
    assert s.note_threads.list(pid, eid, query='Updated reply.')['total'] == 1


def test_legacy_resolved_notes_match_completed_in_both_views(notes):
    from kanava.contracts import AnnotationInput, AnnotationSave

    s, pid, eid, _ = notes
    s.annotations.save(
        pid,
        'legacy-resolved',
        AnnotationSave(
            operation_id='legacy-resolved',
            expected_revision=0,
            annotation=AnnotationInput(type='editorial', body='Previously resolved.', state='resolved'),
        ),
    )
    assert s.note_threads.list(pid, eid, state='completed')['total'] == 1
    assert s.editorial.notes(pid, state='completed')['total'] == 1


def test_stale_ai_result_retains_the_exact_unapplied_proposal(notes):
    s, pid, eid, _ = notes
    note = post(s, pid, eid, segment_id=1, assigned_to='translator')

    def during():
        s.editor.save(
            eid,
            1,
            DraftSave(
                operation_id=identity(),
                client_id='human',
                expected_sequence=0,
                expected_parent_revision=1,
                text='Intervening human text.',
            ),
        )

    assert Pipeline(s, NoteCli(s, during=during)).run_next()
    result = s.note_threads.comments(pid, note['annotation_id'])['entries'][0]['translator_result']
    assert result['stale'] and not result['applied']
    assert result['captured_before'] == 'Tibetan text.'
    assert result['proposed_after'] == 'Written Tibetan.'
    assert result['after'] == 'Intervening human text.'


def test_thread_pages_retain_every_original_and_every_nested_comment(notes):
    s, pid, eid, _ = notes
    posts = [post(s, pid, eid, f'Post {i:02d}.', segment_id=1) for i in range(25)]
    page = s.note_threads.list(pid, eid, limit=20)
    older = s.note_threads.list(pid, eid, before=page['next_before'], limit=20)
    assert [n['annotation_id'] for n in page['entries'] + older['entries']] == [
        n['annotation_id'] for n in reversed(posts)
    ]
    parent = posts[0]['annotation_id']
    replies = [post(s, pid, eid, f'Comment {i:02d}.', parent_id=parent) for i in range(35)]
    first = s.note_threads.comments(pid, parent)
    rest = s.note_threads.comments(pid, parent, after=first['next_after'])
    assert [n['annotation_id'] for n in first['entries'] + rest['entries']] == [
        n['annotation_id'] for n in replies
    ]


def test_translator_assignment_cannot_write_to_an_edition_archived_during_execution(notes):
    s, pid, eid, _ = notes
    note = post(s, pid, eid, segment_id=1, assigned_to='translator')

    def during():
        with s.workspace.repo.transaction() as db:
            value, version = s.workspace.repo.entity(db, eid, kind='translation_edition')
            value['archived'] = True
            s.workspace.repo.put_entity(db, eid, 'translation_edition', value, version, pid)

    assert Pipeline(s, NoteCli(s, during=during)).run_next()
    assert s.editor.state(eid, 1)['draft'] is None
    assert s.note_threads.comments(pid, note['annotation_id'])['thread']['state'] == 'open'


def test_backup_restore_keeps_thread_history_ai_provenance_and_draft(notes, tmp_path):
    from test_backups import completed, upload

    s, pid, eid, _ = notes
    note = post(s, pid, eid, segment_id=1, assigned_to='translator')
    assert Pipeline(s, NoteCli(s)).run_next()
    comment = post(s, pid, eid, 'Human response after completion.', parent_id=note['annotation_id'])
    backup = completed(s.backups, s.backups.enqueue('notes-backup'))
    destination = tmp_path.parent / (tmp_path.name + '-restored')
    completed(
        s.backups,
        s.backups.enqueue(
            'notes-restore', upload_id=upload(s.backups, backup['archive_path']), destination=str(destination)
        ),
    )
    restored = Services(destination)
    thread = restored.note_threads.comments(pid, note['annotation_id'])
    assert thread['thread']['state'] == 'completed'
    assert thread['thread']['assigned_to'] == 'translator'
    assert thread['entries'][0]['actor'] == 'translator-ai'
    assert thread['entries'][0]['execution_ref']
    assert thread['entries'][1]['annotation_id'] == comment['annotation_id']
    assert restored.editor.state(eid, 1)['draft']['origin'] == 'ai_annotation'
    assert len(restored.editorial.history(pid, note['annotation_id'])['entries']) == 2


def test_notes_list_filters_by_kind_from_one_store(notes):
    """
    Editorial comments, research references and Pedurma apparatus are one store; Notes filters it by kind.
    """
    from kanava.contracts import AnnotationInput, AnnotationSave

    s, pid, eid, _ = notes
    comment = post(s, pid, eid, 'An editorial comment.', segment_id=1)
    research = s.annotations.save(
        pid,
        identity('note_'),
        AnnotationSave(
            operation_id=identity(),
            expected_revision=0,
            annotation=AnnotationInput(type='research', body='A research reference.'),
        ),
    )
    assert s.note_threads.list(pid, eid)['total'] == 2
    assert [n['annotation_id'] for n in s.note_threads.list(pid, eid, note_type='editorial')['entries']] == [
        comment['annotation_id']
    ]
    assert [n['annotation_id'] for n in s.note_threads.list(pid, eid, note_type='research')['entries']] == [
        research['annotation_id']
    ]
    assert s.note_threads.list(pid, eid, note_type='pedurma')['total'] == 0
    with pytest.raises(KanavaError):
        s.note_threads.list(pid, eid, note_type='other')


def test_a_new_passage_note_carries_the_words_it_was_written_about(notes):
    from kanava.note_contracts import PassageNoteAnchor

    s, pid, eid, _ = notes
    state = s.editor.state(eid, 1)
    source = state['segment']['source_text']
    word = source[:4]
    note = post(
        s,
        pid,
        eid,
        'About these syllables.',
        segment_id=1,
        anchor=PassageNoteAnchor(side='source', start=0, end=4, text=word),
    )
    assert (note['anchor_side'], note['start'], note['end'], note['anchor_text']) == ('source', 0, 4, word)
    assert note['anchor_text_sha256'] and note['segment_id'] == 1
    # The same rules as a reattachment: the words must be exactly where the selection said.
    with pytest.raises(KanavaError) as wrong:
        post(
            s,
            pid,
            eid,
            'Elsewhere.',
            segment_id=1,
            anchor=PassageNoteAnchor(side='source', start=1, end=5, text=word + 'x'),
        )
    assert wrong.value.code == 'ANNOTATION_ANCHOR_UNRESOLVED'
    # Only a new note on a passage has words of its own; a reply keeps its thread's anchor.
    with pytest.raises(KanavaError):
        post(
            s,
            pid,
            eid,
            'A reply.',
            parent_id=note['annotation_id'],
            anchor=PassageNoteAnchor(side='source', start=0, end=4, text=word),
        )
    with pytest.raises(KanavaError):
        post(s, pid, eid, 'Project-wide.', anchor=PassageNoteAnchor(side='source', start=0, end=4, text=word))
    head = state['head']
    if head:
        target = head['target_text']
        anchored = post(
            s,
            pid,
            eid,
            'This English.',
            segment_id=1,
            assigned_to='translator',
            anchor=PassageNoteAnchor(
                side='target', start=0, end=3, text=target[:3], revision=head['revision']
            ),
        )
        assert (anchored['anchor_side'], anchored['anchor_text'], anchored['assigned_to']) == (
            'target',
            target[:3],
            'translator',
        )
    # A request without an anchor is unchanged, so earlier operation receipts still match.
    assert (
        'anchor'
        not in ThreadPost(
            operation_id=identity(), note_id=identity('note_'), edition_id=eid, body='x'
        ).model_dump()
    )
