import pytest
from test_backups import completed, upload

from kanava.api import Services
from kanava.backups import audit_database
from kanava.contracts import (
    PolicyDraftAction,
    PolicyDraftContent,
    PolicyDraftMerge,
    PolicyDraftRecover,
    PolicyDraftSave,
    PolicyInput,
    ProjectCreate,
)
from kanava.errors import KanavaError
from kanava.storage import identity


@pytest.fixture
def library(tmp_path):
    s = Services(tmp_path / 'library')
    project = s.projects.create(ProjectCreate(title='Policy drafts', text='བོད་'), 'project')
    return s, project['project']['project_id'], project['editions'][0]['translation_edition_id']


def content(pid, **changes):
    return PolicyDraftContent(
        policy_id='policy', name='Terminology', scope='project', scope_id=pid, **changes
    )


def save(s, pid, eid, policy, sequence=0, draft_id='draft', client='first', op=None):
    return s.policy_drafts.save(
        draft_id,
        PolicyDraftSave(
            client_id=client,
            project_id=pid,
            translation_edition_id=eid,
            expected_sequence=sequence,
            policy=policy,
        ),
        op or identity(),
    )


def action(sequence=1, client='first'):
    return PolicyDraftAction(expected_sequence=sequence, client_id=client)


def test_incomplete_drafts_are_durable_separate_from_effective_policy_and_idempotent(library):
    s, pid, eid = library
    policy = content(
        pid,
        entries=[{'entry_id': 'new', 'headword': '', 'preferred': '', 'language': ''}],
        guidelines={'style': '\ufeffExact\r\nབོད་  '},
    )
    draft = save(s, pid, eid, policy, op='save')
    assert save(s, pid, eid, policy, op='save') == draft
    restarted = Services(s.workspace.repo.directory)
    assert restarted.policy_drafts.get('draft').policy == policy
    assert s.policies.list() == [] and s.policies.context(eid)['effective']['collections'] == []
    assert s.policy_drafts.list(eid)['items'][0]['id'] == 'draft'
    applied = s.policy_drafts.action('draft', action(), 'apply-incomplete', 'apply')
    assert applied['policy']['entries'] == []
    from kanava.glossary_tables import read

    table = read(s, 'policy')
    assert table['incomplete'] == 1 and table['rows'][0]['cells'][:2] == ['', '']
    assert s.policy_drafts.get('draft').state == 'applied'
    with s.workspace.repo.connection() as db:
        assert db.execute("SELECT count(*) FROM jobs WHERE kind='review'").fetchone()[0] == 0


def test_conflicting_draft_clients_and_sequences_cannot_overwrite(library):
    s, pid, eid = library
    policy = content(pid)
    save(s, pid, eid, policy)
    for client, seq in [('second', 1), ('first', 0)]:
        with pytest.raises(KanavaError) as error:
            save(s, pid, eid, policy, sequence=seq, client=client)
        assert error.value.code == 'REVISION_CONFLICT'
    copied = s.policy_drafts.action(
        'draft',
        PolicyDraftRecover(
            **action(client='second').model_dump(), project_id=pid, translation_edition_id=eid
        ),
        'copy',
        'copy',
    )
    assert copied['client_id'] == 'second' and copied['sequence'] == 1 and copied['recovered_from_ref']
    assert s.policy_drafts.get('draft').state == 'active'


def test_apply_is_atomic_with_policy_and_review_queue_and_replays_lost_ack(library, monkeypatch):
    s, pid, eid = library
    save(s, pid, eid, content(pid, guidelines={'style': 'Explicit supplied style.'}))
    original = s.policies.on_changed
    monkeypatch.setattr(s.policies, 'on_changed', lambda *_: (_ for _ in ()).throw(OSError('queue failure')))
    with pytest.raises(OSError):
        s.policy_drafts.action('draft', action(), 'apply', 'apply')
    assert s.policies.list() == [] and s.policy_drafts.get('draft').state == 'active'
    monkeypatch.setattr(s.policies, 'on_changed', original)
    result = s.policy_drafts.action('draft', action(), 'apply', 'apply')
    assert s.policy_drafts.action('draft', action(), 'apply', 'apply') == result
    assert s.policy_drafts.action('draft', action(), 'same-result', 'apply') == result
    assert len(s.policies.history('policy')['items']) == 1 and s.policy_drafts.list(eid)['items'] == []
    assert s.policy_drafts.get('draft').state == 'applied'


def base_and_conflict(s, pid, eid):
    s.policies.save(
        'policy',
        PolicyInput(
            name='Terminology',
            scope='project',
            scope_id=pid,
            entries=[{'entry_id': 'term', 'headword': 'བོད་', 'preferred': 'Tibetan'}],
            guidelines={'style': 'Initial style.'},
        ),
        'base',
    )
    local = content(
        pid,
        revision=1,
        entries=[
            {
                'entry_id': 'term',
                'headword': 'བོད་',
                'preferred': 'My rendering',
                'definition': 'My definition.',
            }
        ],
        guidelines={'style': 'My style.', 'context': 'My context.'},
    )
    save(s, pid, eid, local)
    s.policies.save(
        'policy',
        PolicyInput(
            name='Terminology',
            scope='project',
            scope_id=pid,
            expected_revision=1,
            entries=[
                {
                    'entry_id': 'term',
                    'headword': 'བོད་',
                    'preferred': 'Saved rendering',
                    'rationale': 'Saved rationale.',
                }
            ],
            guidelines={'style': 'Saved style.', 'translation': 'Saved instructions.'},
        ),
        'other-window',
    )


def test_three_way_merge_preserves_both_nonconflicting_edits_and_requires_every_conflict_choice(library):
    s, pid, eid = library
    base_and_conflict(s, pid, eid)
    with pytest.raises(KanavaError):
        s.policy_drafts.action('draft', action(), 'stale-apply', 'apply')
    preview = s.policy_drafts.compare('draft', action(), 'compare')
    assert [c['path'] for c in preview['conflicts']] == [
        ['guidelines', 'style'],
        ['entries', 'term', 'preferred'],
    ]
    request = PolicyDraftMerge(**action().model_dump(), preview_id=preview['preview_id'])
    with pytest.raises(KanavaError) as error:
        s.policy_drafts.merge('draft', request, 'incomplete')
    assert error.value.code == 'POLICY_MERGE_CHOICES'
    request.choices = {
        c['conflict_id']: 'local' if c['path'][0] == 'guidelines' else 'current' for c in preview['conflicts']
    }
    merged = s.policy_drafts.merge('draft', request, 'merge')
    assert merged['policy']['revision'] == 2 and merged['sequence'] == 2
    assert merged['policy']['guidelines'] == {
        'style': 'My style.',
        'context': 'My context.',
        'translation': 'Saved instructions.',
        'terminology': '',
    }
    term = merged['policy']['entries'][0]
    assert (term['preferred'], term['definition'], term['rationale']) == (
        'Saved rendering',
        'My definition.',
        'Saved rationale.',
    )
    assert s.policy_drafts.merge('draft', request, 'merge') == merged
    assert (
        len(s.policies.history('policy')['items']) == 2
    )  # Merging is a draft, not an applied policy revision.
    assert s.policy_drafts.action('draft', action(2), 'apply-merged', 'apply')['policy']['revision'] == 3


def test_merge_rejects_changed_saved_policy_and_changed_draft(library):
    s, pid, eid = library
    base_and_conflict(s, pid, eid)
    preview = s.policy_drafts.compare('draft', action(), 'compare')
    request = PolicyDraftMerge(
        **action().model_dump(),
        preview_id=preview['preview_id'],
        choices={c['conflict_id']: 'local' for c in preview['conflicts']},
    )
    s.policies.restore('policy', 1, 2, 'restore')
    with pytest.raises(KanavaError) as error:
        s.policy_drafts.merge('draft', request, 'stale-policy')
    assert error.value.code == 'REVISION_CONFLICT'
    save(s, pid, eid, s.policy_drafts.get('draft').policy, sequence=1)
    request.expected_sequence = 2
    with pytest.raises(KanavaError):
        s.policy_drafts.merge('draft', request, 'stale-draft')


def test_discard_retains_history_and_backup_restore_exposes_drafts_to_a_new_client(library, tmp_path):
    s, pid, eid = library
    save(s, pid, eid, content(pid, guidelines={'style': 'Portable unfinished work.'}))
    save(s, pid, eid, content(pid), draft_id='discarded')
    s.policy_drafts.action('discarded', action(), 'discard', 'discard')
    assert s.policy_drafts.get('discarded').state == 'discarded'
    task = completed(s.backups, s.backups.enqueue('backup'))
    target = tmp_path / 'restored'
    completed(
        s.backups,
        s.backups.enqueue(
            'restore', upload_id=upload(s.backups, task['archive_path']), destination=str(target)
        ),
    )
    restored = Services(target)
    assert restored.policy_drafts.list(eid)['items'][0]['id'] == 'draft'
    copied = restored.policy_drafts.action(
        'draft',
        PolicyDraftRecover(
            **action(client='new-browser').model_dump(), project_id=pid, translation_edition_id=eid
        ),
        'copy',
        'copy',
    )
    assert copied['policy']['guidelines']['style'] == 'Portable unfinished work.'
    assert restored.backups.library_id != s.backups.library_id
    audit_database(restored.workspace.repo.path)


def test_entry_deletion_conflicts_preserve_saved_additions_and_chosen_local_fields(library):
    s, pid, eid = library
    first = {'entry_id': 'first', 'headword': 'བོད་', 'preferred': 'Tibetan'}
    second = {'entry_id': 'second', 'headword': 'ཆོས་', 'preferred': 'Dharma'}
    s.policies.save(
        'policy', PolicyInput(name='Terms', scope='project', scope_id=pid, entries=[first, second]), 'base'
    )
    save(s, pid, eid, content(pid, revision=1, entries=[{**second, 'definition': 'Local definition.'}]))
    s.policies.save(
        'policy',
        PolicyInput(
            name='Terms',
            scope='project',
            scope_id=pid,
            expected_revision=1,
            entries=[
                {**first, 'preferred': 'Saved rendering'},
                {'entry_id': 'new', 'headword': 'New term', 'preferred': 'New'},
            ],
        ),
        'remote',
    )
    preview = s.policy_drafts.compare('draft', action(), 'compare')
    assert {tuple(c['path']) for c in preview['conflicts']} == {('entries', 'first'), ('entries', 'second')}
    merged = s.policy_drafts.merge(
        'draft',
        PolicyDraftMerge(
            **action().model_dump(),
            preview_id=preview['preview_id'],
            choices={
                c['conflict_id']: 'local' if c['path'][1] == 'second' else 'current'
                for c in preview['conflicts']
            },
        ),
        'merge',
    )
    terms = {e['entry_id']: e for e in merged['policy']['entries']}
    assert set(terms) == {'first', 'second', 'new'}
    assert (
        terms['first']['preferred'] == 'Saved rendering'
        and terms['second']['definition'] == 'Local definition.'
    )


def test_recovery_pages_and_copy_validate_the_new_editing_context(library):
    s, pid, eid = library
    other = s.projects.create(ProjectCreate(title='Other', text='Other source'), 'other')
    other_pid, other_eid = other['project']['project_id'], other['editions'][0]['translation_edition_id']
    for i in range(4):
        save(s, pid, eid, content(pid), draft_id=f'draft{i}')
    first = s.policy_drafts.list(eid, limit=2)
    second = s.policy_drafts.list(eid, before=first['next_before'], limit=2)
    assert len({d['id'] for d in first['items'] + second['items']}) == 4 and second['next_before'] is None
    assert s.policy_drafts.list(other_eid)['items'] == []
    with pytest.raises(KanavaError):
        s.policy_drafts.action(
            'draft0',
            PolicyDraftRecover(
                **action(client='new').model_dump(), project_id=other_pid, translation_edition_id=other_eid
            ),
            'wrong-project',
            'copy',
        )
    shared = content(pid).model_copy(update={'scope': 'global', 'scope_id': None})
    save(s, pid, eid, shared, draft_id='shared-draft')
    copied = s.policy_drafts.action(
        'shared-draft',
        PolicyDraftRecover(
            **action(client='new').model_dump(), project_id=other_pid, translation_edition_id=other_eid
        ),
        'shared-copy',
        'copy',
    )
    assert copied['project_id'] == other_pid and copied['translation_edition_id'] == other_eid
