"""Table checkpoints preserve exact cells, incomplete rows and policy authority."""

import pytest

from kanava.api import Services
from kanava.backups import audit_database
from kanava.contracts import GlossaryEntry, PolicyInput
from kanava.errors import KanavaError
from kanava.glossary_tables import COLUMNS, FIELDS, TablePatch, TableSave, read, save
from scripts.serve_test import seed


@pytest.fixture
def collection(tmp_path):
    s = Services(tmp_path / 'library')
    p = seed(s)
    policy = s.policies.save(
        'glossary',
        PolicyInput(name='Eight columns', scope='project', scope_id=p['project']['project_id']),
        'create',
    )['policy']
    return s, p, policy


def checkpoint(s, patches, op='checkpoint'):
    return save(s, 'glossary', TableSave(operation_id=op, client_id='test', patches=patches))


def test_empty_and_partial_rows_are_durable_without_invented_terms(collection):
    s, p, policy = collection
    assert read(s, 'glossary')['rows'] == []
    assert read(s, 'glossary')['columns'] == list(COLUMNS)
    result = checkpoint(s, [TablePatch(entry_id='a', before=None, after=[''] * 8)])
    assert result['incomplete'] == 1 and result['revision'] == 1
    assert read(Services(s.workspace.repo.directory), 'glossary')['rows'] == result['rows']
    assert s.policies.revision('glossary', 1)['policy']['entries'] == []
    with s.workspace.repo.connection() as db:
        assert not db.execute('SELECT 1 FROM ready WHERE ready=1').fetchone()
    audit_database(s.workspace.repo.path)


def test_all_eight_cells_apply_exactly_and_replay_only_once(collection):
    s, _, _ = collection
    values = [
        'ཀ་དག་',
        'Primordial purity',
        'Meaning\nwith é 😀',
        'Plural forms',
        'Only in this context',
        'ཀློང་',
        'G, line 3',
        'Open: verify this.',
    ]
    patches = [TablePatch(entry_id='a', before=None, after=values)]
    first = checkpoint(s, patches)
    assert checkpoint(s, patches) == first
    assert first['revision'] == 2 and first['version'] == 1
    entry = s.policies.revision('glossary', 2)['policy']['entries'][0]
    assert [entry.get(key, '') for key in FIELDS] == values
    assert read(s, 'glossary')['rows'][0]['cells'] == values
    audit_database(s.workspace.repo.path)


def test_independent_concurrent_cells_merge_and_conflicting_batch_rolls_back(collection):
    s, _, _ = collection
    base = ['ཀ་དག་', 'Purity', '', '', '', '', '', '']
    checkpoint(s, [TablePatch(entry_id='a', before=None, after=base)])
    one, two = base.copy(), base.copy()
    one[2] = 'Window one meaning'
    two[6] = 'Window two source'
    checkpoint(s, [TablePatch(entry_id='a', before=base, after=one)], 'one')
    combined = checkpoint(s, [TablePatch(entry_id='a', before=base, after=two)], 'two')
    assert combined['rows'][0]['cells'][2:7:4] == ['Window one meaning', 'Window two source']
    conflicting = base.copy()
    conflicting[2] = 'A competing meaning'
    with pytest.raises(KanavaError, match='changed elsewhere'):
        checkpoint(
            s,
            [
                TablePatch(entry_id='new', before=None, after=base),
                TablePatch(entry_id='a', before=base, after=conflicting),
            ],
            'conflict',
        )
    assert read(s, 'glossary') == combined


def test_incomplete_edit_keeps_metadata_and_reappears_on_completion(collection):
    s, p, _ = collection
    s.policies.save(
        'glossary',
        PolicyInput(
            name='Eight columns',
            scope='project',
            scope_id=p['project']['project_id'],
            expected_revision=1,
            entries=[
                GlossaryEntry(
                    entry_id='a',
                    headword='ཀ་དག་',
                    preferred='Purity',
                    aliases=['alias'],
                    allowed=['pure'],
                    mandatory=False,
                    rationale='Retained rationale',
                )
            ],
        ),
        'legacy',
    )
    base = read(s, 'glossary')['rows'][0]['cells']
    partial = base.copy()
    partial[1] = ''
    result = checkpoint(s, [TablePatch(entry_id='a', before=base, after=partial)])
    assert result['incomplete'] == 1
    assert s.policies.revision('glossary', result['revision'])['policy']['entries'] == []
    restored = checkpoint(s, [TablePatch(entry_id='a', before=partial, after=base)], 'restore')
    entry = s.policies.revision('glossary', restored['revision'])['policy']['entries'][0]
    assert entry['aliases'] == ['alias'] and entry['allowed'] == ['pure'] and not entry['mandatory']
    audit_database(s.workspace.repo.path)


@pytest.mark.parametrize('bad', ['bad\x00cell', '\ud800'])
def test_invalid_cells_never_partially_mutate(collection, bad):
    s, _, _ = collection
    with pytest.raises(KanavaError):
        checkpoint(s, [TablePatch(entry_id='a', before=None, after=['ཀ་', bad, '', '', '', '', '', ''])])
    assert read(s, 'glossary')['rows'] == []


def test_removed_rows_can_be_restored_with_their_legacy_metadata(collection):
    s, p, _ = collection
    s.policies.save(
        'glossary',
        PolicyInput(
            name='Eight columns',
            scope='project',
            scope_id=p['project']['project_id'],
            expected_revision=1,
            entries=[
                GlossaryEntry(entry_id='a', headword='ཀ་', preferred='A', aliases=['ka'], mandatory=False)
            ],
        ),
        'legacy',
    )
    base = read(s, 'glossary')['rows'][0]['cells']
    checkpoint(s, [TablePatch(entry_id='a', before=base, after=None)])
    restored = checkpoint(s, [TablePatch(entry_id='a', before=None, after=base)], 'undo')
    entry = s.policies.revision('glossary', restored['revision'])['policy']['entries'][0]
    assert entry['aliases'] == ['ka'] and entry['mandatory'] is False
    audit_database(s.workspace.repo.path)


def test_backup_restore_preserves_partial_table_cells_and_applied_policy(collection, tmp_path):
    from test_backups import completed, upload

    s, _, _ = collection
    checkpoint(
        s,
        [
            TablePatch(entry_id='a', before=None, after=['ཀ་', 'A', '', '', '', '', '', 'Open']),
            TablePatch(
                entry_id='b',
                before=None,
                after=['ཁ་', '', '', '', '', '', 'Unfinished note', ''],
                after_id='a',
            ),
        ],
    )
    before = read(s, 'glossary')
    backup = completed(s.backups, s.backups.enqueue('table-backup'))
    destination = tmp_path / 'restored-table'
    completed(
        s.backups,
        s.backups.enqueue(
            'table-restore', upload_id=upload(s.backups, backup['archive_path']), destination=str(destination)
        ),
    )
    assert read(Services(destination), 'glossary') == before
    audit_database(destination / 'kanava.sqlite3')
