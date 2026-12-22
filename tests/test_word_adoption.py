import pytest
from test_research_memory import library as library
from test_token_editing import correction

from kanava.api import Services
from kanava.contracts import DraftSave, ReadyInput, SourceTokenAdoption
from kanava.errors import KanavaError
from kanava.storage import identity


def adoption(state, **overrides):
    return SourceTokenAdoption(
        **(
            dict(
                operation_id=identity(),
                client_id='fixture',
                expected_sequence=state['draft']['sequence'] if state['draft'] else 0,
                expected_parent_revision=state['head']['revision'] if state['head'] else 0,
                expected_source_snapshot_id=state['source_tokens']['token_snapshot_id'],
                expected_preference_version=state['source_token_preference_version'],
                preferred_snapshot_id=state['preferred_source_snapshot_id'],
            )
            | overrides
        )
    )


def change_other(s, p, eid, cuts=None):
    other = next(e['translation_edition_id'] for e in p['editions'] if e['translation_edition_id'] != eid)
    return s.editor.correct_source_tokens(
        other,
        1,
        correction(s.editor.state(other, 1), operation_id=identity(), boundaries=cuts or [2, 4, 5, 8]),
    )


def test_adoption_keeps_text_marks_history_and_preference(library, person_actor):
    s, p, eid, pair = library
    e, r = s.editor, s.workspace.repo
    e.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), 'ready')
    # Exact retained rich text is independent of word segmentation.
    draft = e.save(
        eid,
        1,
        DraftSave(
            operation_id='marks',
            client_id='fixture',
            expected_sequence=0,
            expected_parent_revision=1,
            text=pair['target_text'],
            marks=[{'start': 0, 'end': 7, 'kind': 'italic'}],
        ),
    )
    changed = change_other(s, p, eid)
    state = e.state(eid, 1)
    assert state['preferred_source_tokens'] == changed['source_tokens']
    request = adoption(state)
    result = e.adopt_source_tokens(eid, 1, request)
    assert e.adopt_source_tokens(eid, 1, request) == result
    current = e.state(eid, 1)
    assert current['head'] == pair and current['segment'] == state['segment'] and not current['ready']
    assert current['draft']['text'] == draft['text'] and current['draft']['marks'] == draft['marks']
    # The draft is the same text under the adopted grouping: a change to accept, with nothing queued for it.
    assert current['draft']['source_token_snapshot_id'] == changed['source_tokens']['token_snapshot_id']
    assert (current['draft']['alignment'], current['draft']['alignment_valid']) == ([], True)
    assert current['accept_on_ready']
    assert current['preferred_source_tokens'] is None
    assert current['source_token_preference_version'] == state['source_token_preference_version']
    with r.connection() as db:
        assert db.execute("SELECT count(*) FROM jobs WHERE kind='alignment'").fetchone()[0] == 0
    with r.connection() as db:
        provenance = r.document(db, r.document(db, result['draft']['provenance_ref'])['input_provenance_ref'])
        assert provenance['kind'] == 'source_token_adoption'
        assert provenance['previous_snapshot_ref'] == r.reference(db, pair['source_token_snapshot_id'])
        assert provenance['adopted_snapshot_ref'] == r.reference(
            db, changed['source_tokens']['token_snapshot_id']
        )
    assert Services(r.directory).editor.state(eid, 1) == current


@pytest.mark.parametrize('change', ['preference', 'text', 'marks', 'pinned', 'head', 'identity'])
def test_adoption_rejects_changed_comparison_atomically(library, change):
    s, p, eid, pair = library
    change_other(s, p, eid)
    state = s.editor.state(eid, 1)
    request = adoption(state)
    if change == 'preference':
        change_other(s, p, eid, [1, 4, 5, 8])
    elif change == 'identity':
        request.preferred_snapshot_id = pair['source_token_snapshot_id']
    elif change == 'head':
        request.expected_parent_revision = 0
    else:
        s.editor.save(
            eid,
            1,
            DraftSave(
                client_id='other',
                operation_id='other',
                expected_sequence=0,
                expected_parent_revision=1,
                text='Changed text.' if change == 'text' else pair['target_text'],
                marks=[{'start': 0, 'end': 7, 'kind': 'bold'}] if change == 'marks' else [],
                source_token_snapshot_id=state['preferred_source_snapshot_id']
                if change == 'pinned'
                else pair['source_token_snapshot_id'],
            ),
        )
    before = s.editor.state(eid, 1)
    with pytest.raises(KanavaError) as exc:
        s.editor.adopt_source_tokens(eid, 1, request)
    assert exc.value.code in {'TOKEN_SNAPSHOT_CONFLICT', 'DRAFT_CONFLICT'}
    assert s.editor.state(eid, 1) == before


def test_a_failed_adoption_rolls_back_the_draft_and_ready(library, monkeypatch, person_actor):
    s, p, eid, pair = library
    s.editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), 'ready')
    change_other(s, p, eid)
    state = s.editor.state(eid, 1)
    assert state['ready']
    audit = s.workspace.audit

    def failing(db, entity, action, *args, **kwargs):
        if action == 'source.tokens.adopted':
            raise RuntimeError('write failure')
        return audit(db, entity, action, *args, **kwargs)

    monkeypatch.setattr(s.workspace, 'audit', failing)
    with pytest.raises(RuntimeError):
        s.editor.adopt_source_tokens(eid, 1, adoption(state))
    assert s.editor.state(eid, 1) == state


def test_adoption_clears_ready_and_portable_restore_retains_dependency_graph(library, tmp_path, person_actor):
    from test_backups import completed, upload

    s, p, eid, pair = library
    s.editor.ready(eid, 1, ReadyInput(revision=1, acknowledge_findings=True), 'ready')
    change_other(s, p, eid)
    s.editor.adopt_source_tokens(eid, 1, adoption(s.editor.state(eid, 1)))
    current = s.editor.state(eid, 1)
    assert not current['ready']
    backup = s.backups
    archive = completed(backup, backup.enqueue('backup'))
    target = tmp_path.parent / (tmp_path.name + '-adoption-restore')
    completed(
        backup,
        backup.enqueue('restore', upload_id=upload(backup, archive['archive_path']), destination=str(target)),
    )
    restored = Services(target)
    assert restored.editor.state(eid, 1) == current
