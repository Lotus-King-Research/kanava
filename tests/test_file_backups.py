import json

import pytest
from fastapi.testclient import TestClient

from kanava.api import Services, create_app
from kanava.contracts import ProjectCreate
from kanava.errors import KanavaError
from kanava.file_backups import export_library, restore_library, restore_order
from kanava.server_cli import restore_accounts
from kanava.storage import SCHEMA_VERSIONS, Repository

pytest_plugins = ('test_backups',)


@pytest.mark.parametrize('version', SCHEMA_VERSIONS)
def test_restore_inserts_parents_before_dependent_rows(tmp_path, version):
    with Repository(tmp_path, schema=version).connection() as db:
        tables = [
            row[0]
            for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name!='sqlite_sequence' ORDER BY name"
            )
        ]
        for manifest in (tables, tables[::-1]):
            order = list(restore_order(db, manifest))
            assert sorted(order) == tables
            for table in tables:
                for key in db.execute(f'PRAGMA foreign_key_list("{table}")'):
                    assert order.index(key[2]) < order.index(table)


def test_individual_files_rebuild_history_drafts_resources_and_search(library, tmp_path):
    backup, project, eid = library
    source = backup.r.directory
    # Populate disposable search indexes to exercise rebuilding rather than copying SQLite internals.
    services = Services(source)
    with services.workspace.repo.connection() as db:
        services.memory.sync(db)
    files = tmp_path / 'files'
    exported = export_library(source, files)
    assert not list(files.rglob('*.sqlite3'))
    assert list((files / 'artifacts').rglob('*.json'))
    assert list((files / 'rows' / 'drafts').rglob('*.json'))
    manifest_before = (files / 'manifest.json').read_bytes()
    export_library(source, files)
    assert (files / 'manifest.json').read_bytes() == manifest_before
    target = tmp_path / 'recovered'
    result = restore_library(files, target)
    assert result['library_id'] == exported['library_id']
    restored = Services(target)
    state = restored.editor.state(eid, 1)
    assert state['draft']['text'] == 'Unreviewed edited text.'
    assert state['head']['target_text'] == 'Tibetan text.'
    with services.workspace.repo.connection() as original, restored.workspace.repo.connection() as db:
        assert (
            list(map(tuple, original.execute('SELECT rowid,id,artifact_ref FROM records')))[:10]
            == list(map(tuple, db.execute('SELECT rowid,id,artifact_ref FROM records')))[:10]
        )
        assert db.execute("SELECT count(*) FROM jobs WHERE state IN ('queued','running')").fetchone()[0] == 0
        assert db.execute("SELECT value FROM metadata WHERE key='memory_cursor'").fetchone() is None
        restored.memory.sync(db)
        assert db.execute('SELECT count(*) FROM memory_index').fetchone()[0] > 0
    with TestClient(create_app(target, enable_workers=False), base_url="http://127.0.0.1:8743") as client:
        assert client.get('/api/projects/' + project['project']['project_id']).status_code == 200


def test_corrupt_file_and_existing_destination_fail_safely(library, tmp_path):
    backup, _, _ = library
    files = tmp_path / 'files'
    export_library(backup.r.directory, files)
    manifest = json.loads((files / 'manifest.json').read_bytes())
    artifact = next(name for name in manifest['files'] if name.startswith('artifacts/'))
    (files / artifact).write_bytes(b'corrupted')
    destination = tmp_path / 'recovered'
    with pytest.raises(KanavaError) as error:
        restore_library(files, destination)
    assert error.value.code == 'BACKUP_INTEGRITY'
    assert not destination.exists()
    destination.mkdir()
    with pytest.raises(KanavaError) as error:
        restore_library(files, destination)
    assert error.value.code == 'RESTORE_DESTINATION'


def test_account_identity_recovery_requires_fresh_credentials(tmp_path):
    from kanava.accounts import Accounts
    from kanava.integrity import json_bytes

    root = tmp_path / 'original'
    accounts = Accounts(root)
    aid = accounts.create('mikko', 'long-example-password')
    editor = accounts.create('editor', 'other-example-password')
    library = root / 'accounts' / aid / 'library'
    services = Services(library)
    project = services.projects.create(
        ProjectCreate(title='Shared project', text='ཆོས།', auto_process=False), 'create'
    )['project']['project_id']
    accounts.add_project_editor(aid, 'library', project, 'editor')
    checkout = tmp_path / 'backup'
    export_library(library, checkout / 'accounts' / aid / 'library')
    identities, editors = accounts.backup_identities()
    identities = [entry | {'libraries': ['library'] if entry['id'] == aid else []} for entry in identities]
    (checkout / 'accounts.json').write_bytes(
        json_bytes({'format': 'kanava-accounts-1', 'accounts': identities, 'project_editors': editors})
    )
    destination = tmp_path / 'recovered'
    restore_accounts(checkout, destination)
    recovered = Accounts(destination)
    assert recovered.list() == accounts.list()
    assert recovered.shared_projects(editor, 'library') == accounts.shared_projects(editor, 'library')
    with pytest.raises(KanavaError):
        recovered.login('mikko', 'long-example-password', 'ip')
    recovered.reset('mikko', 'different-long-password')
    assert recovered.login('mikko', 'different-long-password', 'ip')


def test_account_restore_reports_invalid_shared_project_access(tmp_path):
    from kanava.accounts import Accounts
    from kanava.integrity import json_bytes

    accounts = Accounts(tmp_path / 'original')
    aid = accounts.create('mikko', 'long-example-password')
    identities = [entry | {'libraries': []} for entry in accounts.backup_identities()[0]]
    checkout = tmp_path / 'backup'
    checkout.mkdir()
    for grant in (
        {'project_id': 'project_shared', 'member_id': aid, 'member_library': 'library'},
        'project_shared',
    ):
        (checkout / 'accounts.json').write_bytes(
            json_bytes({'format': 'kanava-accounts-1', 'accounts': identities, 'project_editors': [grant]})
        )
        with pytest.raises(KanavaError) as error:
            restore_accounts(checkout, tmp_path / 'recovered')
        assert error.value.code == 'BACKUP_SCHEMA'
    assert not (tmp_path / 'recovered').exists()


def test_incomplete_browser_recovery_is_preserved_without_becoming_domain_authority(work, tmp_path):
    repo = work[0].repo
    Services(repo.directory)
    with repo.transaction() as db:
        repo.put_entity(
            db,
            'recovery_example',
            'account_recovery',
            {'key': 'kanava-browser:test', 'value': {'policy_ref': '0' * 64, 'text': 'Unfinished work'}},
            0,
        )
    files = tmp_path / 'files'
    export_library(repo.directory, files)
    restore_library(files, tmp_path / 'recovered')
    with Services(tmp_path / 'recovered').workspace.repo.connection() as db:
        assert (
            'Unfinished work'
            in db.execute("SELECT data FROM entities WHERE kind='account_recovery'").fetchone()[0]
        )


def test_git_export_keeps_one_read_snapshot_during_concurrent_edit(library, tmp_path, monkeypatch):
    from kanava import file_backups

    backup, _, _ = library
    original = file_backups.audit_snapshot

    def edit_after_audit(db):
        result = original(db)
        with backup.r.transaction() as writer:
            backup.r.save_setting(writer, 'global', 'during-export', {'value': 1}, 0)
        return result

    monkeypatch.setattr(file_backups, 'audit_snapshot', edit_after_audit)
    files = tmp_path / 'files'
    export_library(backup.r.directory, files)
    target = tmp_path / 'recovered'
    restore_library(files, target)
    with Services(target).workspace.repo.connection() as db:
        assert not db.execute("SELECT 1 FROM settings WHERE key='during-export'").fetchone()
    with backup.r.connection() as db:
        assert db.execute("SELECT 1 FROM settings WHERE key='during-export'").fetchone()
