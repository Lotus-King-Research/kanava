import pytest
from conftest import response_for, retain_execution

from kanava.contracts import DraftCommit, DraftSave, ReadyInput, SourceTokenCorrection
from kanava.editing import Editor
from kanava.errors import KanavaError


@pytest.fixture
def tokens(work, segmented):
    w, _, p, t = work
    ids = [e['translation_edition_id'] for e in segmented['editions']]
    request = t.prepare(ids, 1, 'generate')
    response = response_for(request)
    t.commit(request.request_id, retain_execution(w, request, response), response)
    editor = Editor(w, p, t)
    return editor, w, ids, editor.state(ids[0], 1)


def correction(state, **kw):
    values = dict(
        operation_id='words',
        client_id='fixture',
        expected_sequence=state['draft']['sequence'] if state['draft'] else 0,
        expected_parent_revision=state['head']['revision'] if state['head'] else 0,
        expected_source_snapshot_id=state['source_tokens']['token_snapshot_id']
        if state['source_tokens']
        else None,
        expected_preference_version=state['source_token_preference_version'],
        boundaries=[2, 4, 5, 8],
        reason='Correct the word grouping',
    )
    values.update(kw)
    return SourceTokenCorrection(**values)


def test_human_word_boundaries_preserve_source_and_historical_alignment(tokens, person_actor):
    e, w, ids, state = tokens
    e.ready(ids[0], 1, ReadyInput(revision=1, acknowledge_findings=True), 'ready')
    before_other = e.state(ids[1], 1)
    request = correction(state)
    result = e.correct_source_tokens(ids[0], 1, request)
    assert e.correct_source_tokens(ids[0], 1, request) == result
    assert result['draft']['text'] == state['head']['target_text'] and not result['draft']['alignment_valid']
    assert result['draft']['alignment'] is None and not e.state(ids[0], 1)['ready']
    assert result['source_tokens']['provider'] == 'human'
    assert ''.join(t['text'] for t in result['source_tokens']['tokens']) == state['segment']['source_text']
    assert result['source_tokens']['token_snapshot_id'] != state['source_tokens']['token_snapshot_id']
    after_other = e.state(ids[1], 1)
    assert (
        after_other['head'] == before_other['head']
        and after_other['source_tokens'] == before_other['source_tokens']
    )
    assert after_other['preferred_source_snapshot_id'] == result['source_tokens']['token_snapshot_id']
    assert e.history(ids[0], 1)[0]['source_token_snapshot_id'] == state['source_tokens']['token_snapshot_id']
    with w.repo.connection() as db:
        origin = w.repo.document(db, result['source_tokens']['provenance_ref'])
        assert origin['previous_snapshot_ref'] == w.repo.reference(
            db, state['source_tokens']['token_snapshot_id']
        )
        assert (
            w.segment(db, state['segment']['text_version_id'], 1).source_text
            == state['segment']['source_text']
        )
    with pytest.raises(KanavaError) as invalid:
        e.commit(
            ids[0],
            1,
            DraftCommit(
                operation_id='bad-commit',
                expected_sequence=1,
                expected_parent_revision=1,
                reason='No mapping',
            ),
        )
    assert invalid.value.code == 'ALIGNMENT_INCOMPLETE'


def test_word_correction_checks_draft_and_shared_preference_concurrency(tokens):
    e, w, ids, state = tokens
    e.correct_source_tokens(ids[1], 1, correction(e.state(ids[1], 1), operation_id='other-edition'))
    with pytest.raises(KanavaError) as token_conflict:
        e.correct_source_tokens(ids[0], 1, correction(state))
    assert token_conflict.value.code == 'TOKEN_SNAPSHOT_CONFLICT'
    state = e.state(ids[0], 1)
    e.save(
        ids[0],
        1,
        DraftSave(
            operation_id='typing',
            client_id='writer',
            expected_sequence=0,
            expected_parent_revision=1,
            text='Changed rendering.',
        ),
    )
    with pytest.raises(KanavaError) as draft_conflict:
        e.correct_source_tokens(ids[0], 1, correction(state, operation_id='late'))
    assert draft_conflict.value.code == 'DRAFT_CONFLICT'
    assert e.state(ids[0], 1)['draft']['text'] == 'Changed rendering.'


def test_invalid_boundaries_and_failed_draft_write_are_atomic(tokens, monkeypatch):
    e, w, ids, state = tokens
    for cuts in [[0], [500], [4, 2], [2, 2]]:
        with pytest.raises((KanavaError, ValueError)):
            e.correct_source_tokens(ids[0], 1, correction(state, boundaries=cuts))
    with w.repo.connection() as db:
        before = {
            t: db.execute(f'SELECT count(*) FROM {t}').fetchone()[0]
            for t in ['records', 'artifacts', 'token_index', 'settings', 'drafts']
        }

    def failed(*args):
        raise RuntimeError('fixture draft failure')

    monkeypatch.setattr(e, 'save_in', failed)
    with pytest.raises(RuntimeError):
        e.correct_source_tokens(ids[0], 1, correction(state))
    with w.repo.connection() as db:
        assert {t: db.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in before} == before


def test_corrected_words_require_new_alignment_and_undo_retains_old_snapshot(tokens):
    e, w, ids, state = tokens
    result = e.correct_source_tokens(ids[0], 1, correction(state))
    snapshot = result['source_tokens']
    groups = [
        dict(
            source_token_ids=[t['token_id'] for t in snapshot['tokens'] if t['kind'] != 'whitespace'],
            target_token_ids=[t['token_id'] for t in state['target_tokens'] if t['kind'] != 'whitespace'],
            kind='lexical',
            reason=None,
            transliteration_tag=None,
            transliteration_profile_ref=None,
        )
    ]
    draft = e.save(
        ids[0],
        1,
        DraftSave(
            operation_id='map',
            client_id='fixture',
            expected_sequence=1,
            expected_parent_revision=1,
            text=result['draft']['text'],
            source_token_snapshot_id=snapshot['token_snapshot_id'],
            alignment=groups,
        ),
    )
    accepted = e.commit(
        ids[0],
        1,
        DraftCommit(
            operation_id='accept-map',
            expected_sequence=draft['sequence'],
            expected_parent_revision=1,
            reason='Review new grouping',
        ),
    )
    assert accepted['revision']['source_token_snapshot_id'] == snapshot['token_snapshot_id']
    assert len(e.history(ids[0], 1)) == 2
    restored = e.restore(
        ids[0],
        1,
        1,
        DraftSave(
            operation_id='restore',
            client_id='fixture',
            expected_sequence=accepted['draft']['sequence'],
            expected_parent_revision=2,
            text='',
        ),
    )
    assert (
        restored['source_token_snapshot_id'] == state['source_tokens']['token_snapshot_id']
        and restored['alignment_valid']
    )


def test_word_edit_resolves_an_unbound_draft_after_source_tokenization_arrives(work, person_actor):
    from kanava.contracts import ProjectCreate, SegmentProposal

    w, projects, p, t = work
    project = projects.create(ProjectCreate(title='Token arrival', text='བོད་ ཡིག།'), 'import-arrival')
    version = project['source_edition']['active_text_version_id']
    with w.repo.transaction() as db:
        ref = w.repo.artifact(db, {'schema_version': 1, 'actor': 'test fixture'})
    projects.segment(
        version,
        [
            SegmentProposal(
                text='བོད་ ཡིག།',
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
        ],
        ref,
    )
    eid = project['editions'][0]['translation_edition_id']
    e = Editor(w, p, t)
    initial = e.save(
        eid,
        1,
        DraftSave(
            client_id='fixture',
            operation_id='early',
            expected_sequence=0,
            expected_parent_revision=0,
            text='A draft before tokenization.',
        ),
    )
    assert initial['source_token_snapshot_id'] is None
    projects.tokenize(version, 1, ['བོད་', 'ཡིག', '།'], ref)
    state = e.state(eid, 1)
    result = e.correct_source_tokens(eid, 1, correction(state))
    assert result['draft']['text'] == initial['text'] and result['source_tokens']['provider'] == 'human'


def test_late_generation_retains_old_grouping_as_conflicted_proposal(tokens):
    e, w, ids, state = tokens
    request = e.t.prepare(ids, 1, 'late-generation')
    response = response_for(request)
    changed = e.correct_source_tokens(ids[0], 1, correction(state))
    result = e.t.commit(request.request_id, retain_execution(w, request, response), response)
    assert result['kind'] == 'proposals'
    current = e.state(ids[0], 1)
    assert current['head'] == state['head'] and current['draft'] == changed['draft']
    assert current['proposals'][0]['state'] == 'conflicted'
    assert result['proposals'][0]['source_token_snapshot_id'] == request.source_token_snapshot_id


def test_word_corrections_retain_scalar_offsets_and_exact_unicode(work):
    from kanava.contracts import ProjectCreate, SegmentProposal

    w, projects, p, t = work
    text = '\ufeffབོད་ e\u0301 😀\r\nཆོས།'
    project = projects.create(ProjectCreate(title='Exact word boundaries', text=text), 'unicode-words')
    version = project['source_edition']['active_text_version_id']
    with w.repo.transaction() as db:
        ref = w.repo.artifact(db, {'actor': 'exact Unicode fixture'})
    projects.segment(
        version,
        [
            SegmentProposal(
                text=text,
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
        ],
        ref,
    )
    projects.tokenize(version, 1, [text], ref)
    eid = project['editions'][0]['translation_edition_id']
    e = Editor(w, p, t)
    result = e.correct_source_tokens(eid, 1, correction(e.state(eid, 1), boundaries=[1, 5, 6, 8, 9, 10, 12]))
    tokens = result['source_tokens']['tokens']
    assert ''.join(token['text'] for token in tokens) == text
    assert all(token['text'] == text[token['start'] : token['end']] for token in tokens)
    assert any(token['text'] == '😀' for token in tokens)
    assert any(token['text'] == '\r\n' for token in tokens)


def test_portable_restore_retains_human_word_snapshot_and_unaligned_draft(tokens, tmp_path):
    from test_backups import completed, upload

    from kanava.api import Services
    from kanava.backups import Backups

    e, w, ids, state = tokens
    result = e.correct_source_tokens(ids[0], 1, correction(state))
    backup = Backups(w)
    archive = completed(backup, backup.enqueue('backup-words'))
    target = tmp_path.parent / (tmp_path.name + '-words-restored')
    completed(
        backup,
        backup.enqueue(
            'restore-words', upload_id=upload(backup, archive['archive_path']), destination=str(target)
        ),
    )
    restored = Services(target).editor.state(ids[0], 1)
    assert restored['source_tokens'] == result['source_tokens'] and restored['draft'] == result['draft']
    assert restored['head'] == state['head'] and not restored['ready']
