"""Every saved string remains reachable, correctly hashed and independently scoped."""

import pytest
from fastapi.testclient import TestClient
from test_editing import proposal

from kanava.api import Services, create_app
from kanava.contracts import DraftCommit, DraftSave
from kanava.errors import KanavaError
from kanava.integrity import digest
from kanava.storage import identity
from kanava.translation_versions import TranslationVersions
from scripts.serve_test import seed


@pytest.fixture
def versions(tmp_path):
    s = Services(tmp_path / 'library')
    p = seed(s)
    return s, p, TranslationVersions(s), p['editions'][0]['translation_edition_id']


def save(s, eid, text, **extra):
    state = s.editor.state(eid, 1)
    return s.editor.save(
        eid,
        1,
        DraftSave(
            operation_id=identity(),
            client_id='human-fixture',
            expected_sequence=state['draft']['sequence'] if state['draft'] else 0,
            expected_parent_revision=state['head']['revision'],
            text=text,
            **extra,
        ),
    )


def test_original_and_every_autosave_have_exact_hash_and_stable_versions(versions, person_actor):
    s, _, history, eid = versions
    original = history.page(eid, 1)['items'][0]
    assert original['author'] == original['saved_by'] == 'translator'
    assert original['text_sha256'] == digest('Tibetan text.')
    assert original['text_sha256'] != original['record_sha256']
    values = ['First human change.', '\ufeffབོད་ e\u0301 😀\r\n\n ', '', '   ', 'Final wording.']
    for text in values:
        save(s, eid, text)
    page = history.page(eid, 1)
    assert [v['text'] for v in reversed(page['items'])] == ['Tibetan text.', *values]
    assert [v['version'] for v in page['items']] == [6, 5, 4, 3, 2, 1]
    assert sum(v['current'] for v in page['items']) == 1
    for v in page['items']:
        assert v['text_sha256'] == digest(v['text']) and v['timestamp'].endswith('Z')
    assert page['items'][0]['author'] == 'reviewer'


def test_checkpoints_and_acceptance_do_not_relabel_ai_written_text(versions, person_actor):
    s, _, history, eid = versions
    state = s.editor.state(eid, 1)
    draft = save(s, eid, 'Tibetan text.', alignment=s.editor._head_alignment(state['head']))
    s.editor.commit(
        eid,
        1,
        DraftCommit(
            operation_id=identity(),
            expected_sequence=draft['sequence'],
            expected_parent_revision=1,
            reason='Accept existing AI text in an isolated test.',
        ),
    )
    page = history.page(eid, 1)
    assert page['total'] == 4
    assert all(v['author'] == 'translator' for v in page['items'])
    assert all(v['saved_by'] == 'reviewer' for v in page['items'][:-1])
    assert page['items'][0]['activity'] == 'Accepted checkpoint'
    assert sum(v['text_changed'] for v in page['items']) == 1


def test_failed_and_replayed_saves_do_not_invent_versions(versions):
    s, _, history, eid = versions
    request = DraftSave(
        operation_id=identity(),
        client_id='fixture',
        expected_sequence=0,
        expected_parent_revision=1,
        text='One durable save.',
    )
    first = s.editor.save(eid, 1, request)
    assert s.editor.save(eid, 1, request) == first
    with pytest.raises(KanavaError):
        s.editor.save(eid, 1, request.model_copy(update={'operation_id': identity(), 'text': 'Stale edit.'}))
    assert history.page(eid, 1)['total'] == 2
    save(s, eid, 'Tibetan text.', action='undo')
    save(s, eid, 'One durable save.', action='redo')
    assert [v['activity'] for v in history.page(eid, 1)['items'][:2]] == ['Redo', 'Undo']


def test_paging_is_complete_and_never_crosses_pair_or_edition(versions):
    s, p, history, eid = versions
    s.editor.on_saved = None
    for n in range(54):
        save(s, eid, f'Wording {n}.')
    first = history.page(eid, 1, limit=20)
    save(s, eid, 'A later concurrent save.')
    second = history.page(eid, 1, before=first['next_before'], limit=20)
    last = history.page(eid, 1, before=second['next_before'], limit=20)
    items = first['items'] + second['items'] + last['items']
    assert [v['version'] for v in items] == list(range(55, 0, -1))
    assert len({v['record_id'] for v in items}) == 55 and last['next_before'] is None
    assert history.page(eid, 2)['total'] == 1
    assert history.page(p['editions'][1]['translation_edition_id'], 1)['total'] == 1


def test_previous_comparison_is_exact_and_scoped(versions):
    s, _, history, eid = versions
    save(s, eid, 'e\u0301 rather than é\n')
    latest = history.page(eid, 1)['items'][0]
    comparison = history.comparison(eid, 1, latest['record_id'])
    assert comparison['version']['text'] == 'e\u0301 rather than é\n'
    assert comparison['previous']['text'] == 'Tibetan text.'
    with pytest.raises(KanavaError):
        history.comparison(eid, 2, latest['record_id'])
    for bad in [-1, 51]:
        with pytest.raises(KanavaError):
            history.page(eid, 1, limit=bad)


def test_index_can_be_rebuilt_without_changing_retained_records(versions):
    s, _, history, eid = versions
    save(s, eid, '')
    before = history.page(eid, 1)
    with s.workspace.repo.transaction() as db:
        records = [tuple(r) for r in db.execute('SELECT * FROM records ORDER BY rowid')]
        db.execute('DROP TABLE memory_versions')
    restarted = Services(s.workspace.repo.directory)
    assert TranslationVersions(restarted).page(eid, 1) == before
    with restarted.workspace.repo.connection() as db:
        assert [tuple(r) for r in db.execute('SELECT * FROM records ORDER BY rowid')] == records


def test_ai_annotation_saves_appear_as_translator_versions(versions):
    from kanava.note_contracts import ThreadPost
    from kanava.pipeline import Pipeline
    from scripts.annotation_fixture import NoteCli

    s, p, history, eid = versions
    with s.workspace.repo.transaction() as db:
        db.execute("UPDATE jobs SET state='cancelled'")
    s.note_threads.post(
        p['project']['project_id'],
        ThreadPost(
            operation_id=identity(),
            note_id=identity(),
            edition_id=eid,
            segment_id=1,
            body='Improve this wording.',
            assigned_to='translator',
        ),
    )
    assert Pipeline(s, NoteCli(s)).run_next()
    latest = history.page(eid, 1)['items'][0]
    assert latest['author'] == latest['saved_by'] == 'translator'
    assert latest['text'] == 'Written Tibetan.' and latest['activity'] == 'Edited in response to a note'


def test_reading_versions_never_changes_translation_or_ready(versions):
    s, _, history, eid = versions
    state = s.editor.state(eid, 1)
    history.page(eid, 1)
    assert s.editor.state(eid, 1) == state
    app = create_app(s.workspace.repo.directory, enable_workers=False)
    with TestClient(app, base_url='http://127.0.0.1:8743') as client:
        result = client.get(f'/api/editions/{eid}/segments/1/versions')
        assert result.status_code == 200 and result.json()['total'] == 1
        assert client.get(f'/api/editions/{eid}/segments/1/versions?before=-1').status_code == 422


def test_versions_names_an_accepted_suggestion_without_a_translator(versions):
    s, _, _, eid = versions
    head = s.editor.state(eid, 1)['head']
    suggestion = proposal(s.editor, head, head['target_text'], 0, 7, 'Written Tibetan', sequence=0)
    app = create_app(s.workspace.repo.directory, enable_workers=False)
    with TestClient(app, base_url='http://127.0.0.1:8743', headers={'X-Kanava-Client': 'test'}) as client:
        client.post(
            '/api/proposals/decide',
            json={
                'operation_id': 'take-suggestion',
                'client_id': 'test',
                'proposal_ids': [suggestion.proposal_id],
                'decision': 'accept',
            },
        ).raise_for_status()
        items = client.get(f'/api/editions/{eid}/segments/1/versions').raise_for_status().json()['items']
    assert [(item['author'], item['saved_by']) for item in items] == [
        ('accepted_suggestion', 'reviewer'),
        ('translator', 'translator'),
    ]


def test_backup_restore_preserves_all_autosaves_and_authorship(versions, tmp_path):
    from test_backups import completed, upload

    s, _, history, eid = versions
    save(s, eid, 'Before backup.\nExact é text.')
    expected = history.page(eid, 1)
    backup = completed(s.backups, s.backups.enqueue(identity()))
    target = tmp_path / 'restored'
    completed(
        s.backups,
        s.backups.enqueue(
            identity(), upload_id=upload(s.backups, backup['archive_path']), destination=str(target)
        ),
    )
    restored = TranslationVersions(Services(target)).page(eid, 1)
    assert restored == expected


def test_an_index_mismatch_is_not_presented_as_valid_history(versions):
    s, _, history, eid = versions
    first = history.page(eid, 1)['items'][0]
    with s.workspace.repo.transaction() as db:
        db.execute(
            'UPDATE memory_versions SET text_sha256=? WHERE record_id=?', ('0' * 64, first['record_id'])
        )
    with pytest.raises(KanavaError) as error:
        history.page(eid, 1)
    assert (error.value.code, error.value.status) == ('INTEGRITY_CHECK_FAILED', 500)


def test_reused_ai_text_keeps_its_author_after_human_acceptance(versions, person_actor):
    s, p, history, eid = versions
    state = s.editor.state(eid, 1)
    draft = save(s, eid, 'Tibetan text.', alignment=s.editor._head_alignment(state['head']))
    accepted = s.editor.commit(
        eid,
        1,
        DraftCommit(
            operation_id=identity(),
            expected_sequence=draft['sequence'],
            expected_parent_revision=1,
            reason='Accept unchanged wording.',
        ),
    )
    other = p['editions'][1]['translation_edition_id']
    save(s, other, 'A different manually written destination.')
    with s.workspace.repo.transaction() as db:
        provenance = s.workspace.repo.artifact(
            db, {'kind': 'memory_reuse', 'memory_record_id': accepted['revision']['pair_revision_id']}
        )
    save(s, other, 'Tibetan text.', origin='memory_reuse', provenance_ref=provenance)
    latest = history.page(other, 1)['items'][0]
    assert latest['author'] == 'translator' and latest['saved_by'] == 'reviewer'
    assert latest['activity'] == 'Reused translation'
