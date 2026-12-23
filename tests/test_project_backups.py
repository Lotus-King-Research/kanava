import json
import subprocess
from pathlib import Path

import pytest
from conftest import response_for, retain_execution
from fastapi.testclient import TestClient

from kanava.accounts import Accounts
from kanava.api import Services, create_app
from kanava.backups import Backups
from kanava.contracts import (
    AnnotationInput,
    AnnotationSave,
    DraftSave,
    ProjectCreate,
    ReadyInput,
    SegmentProposal,
)
from kanava.errors import KanavaError
from kanava.project_checkpoints import BRANCH, backup_projects
from kanava.server_backups import capture_server, restore_server


def git(path, *args):
    return subprocess.check_output(['git', '-C', str(path), *args], text=True, stderr=subprocess.PIPE).strip()


@pytest.fixture
def hosted_work(tmp_path, person_actor):
    root = tmp_path / 'hosted'
    accounts = Accounts(root)
    owner = accounts.create('owner', 'long-fixture-credential')
    member = accounts.create('editor', 'other-fixture-credential')
    services = Services(root / 'accounts' / owner / 'library')
    project = services.projects.create(ProjectCreate(title='Accepted work', text='ཆོས།\n\nབོད།'), 'project')
    project_id = project['project']['project_id']
    edition = project['editions'][0]['translation_edition_id']
    source = project['source_edition']['active_text_version_id']
    workspace = services.workspace
    with workspace.repo.transaction() as db:
        provenance = workspace.repo.artifact(db, {'origin': ['fixture' * 100] * 2}, share=True)
    services.projects.segment(
        source,
        [
            SegmentProposal(
                text=text,
                type='prose',
                formatting='body',
                list_item_id=None,
                boundary_uncertain=False,
                boundary_reason=None,
            )
            for text in ['ཆོས།', 'བོད།']
        ],
        provenance,
    )
    services.projects.tokenize(source, 1, ['ཆོས', '།'], provenance)
    request = services.translations.prepare([edition], 1, 'accepted-passage')
    response = response_for(request, 'Accepted English.')
    services.translations.commit(request.request_id, retain_execution(workspace, request, response), response)
    services.editor.ready(edition, 1, ReadyInput(revision=1, acknowledge_findings=True), 'ready-passage')
    services.editor.save(
        edition,
        2,
        DraftSave(
            client_id='test',
            operation_id='working-draft',
            expected_sequence=0,
            expected_parent_revision=0,
            text='Working draft only.',
        ),
    )
    for note_id, attachment in (
        ('accepted-note', {'segment_id': 1}),
        ('draft-note', {'segment_id': 2, 'anchor_side': 'target', 'draft_sequence': 1}),
    ):
        services.annotations.save(
            project_id,
            note_id,
            AnnotationSave(
                operation_id=note_id,
                expected_revision=0,
                annotation=AnnotationInput(
                    type='editorial',
                    body=note_id,
                    state='completed',
                    text_version_id=source,
                    translation_edition_id=edition,
                    **attachment,
                ),
            ),
        )
    accounts.add_project_editor(owner, 'library', project_id, 'editor', member_library='library')
    empty = Services(root / 'accounts' / member / 'library')
    return root, owner, member, services, empty, project_id, edition, source


def test_native_project_archive_round_trips_through_the_api(hosted_work, tmp_path):
    _, _, _, services, _, project_id, edition, source = hosted_work
    other = services.projects.create(ProjectCreate(title='Unrelated work', text='ཡིག།'), 'other-project')
    app = create_app(services.workspace.repo.directory, enable_workers=False)
    with TestClient(app, base_url='http://127.0.0.1:8743', headers={'X-Kanava-Client': 'test'}) as client:
        response = client.get(f'/api/projects/{project_id}/work-backup')
        assert response.status_code == 200, response.text
        assert response.headers['content-disposition'].endswith(f'{project_id}.kanava"')
        upload = client.post('/api/backups/import', content=response.content).raise_for_status().json()
        destination = tmp_path / 'recovered-project'
        restore = client.post(
            '/api/backups/restore',
            headers={'X-Operation-Id': 'restore-project'},
            json={'upload_id': upload['upload_id'], 'destination': str(destination)},
        )
        assert restore.status_code == 200, restore.text
        assert app.state.services.backups.run_next()
        assert app.state.services.backups.list()[0]['state'] == 'completed'
    recovered = Services(destination)
    state = recovered.editor.state(edition, 1)
    assert state['head']['target_text'] == 'Accepted English.' and state['ready']
    assert recovered.editor.state(edition, 2)['draft'] is None
    with recovered.workspace.repo.connection() as db:
        assert recovered.workspace.version(db, source).source_text == 'ཆོས།\n\nབོད།'
        assert (
            db.execute('SELECT project_id FROM entities WHERE kind=?', ('project',)).fetchone()[0]
            == project_id
        )
        assert (
            db.execute('SELECT id FROM entities WHERE id=?', (other['project']['project_id'],)).fetchone()
            is None
        )
        assert db.execute('SELECT ready FROM ready').fetchone()[0] == 1
        assert [row[0] for row in db.execute("SELECT id FROM entities WHERE kind='annotation'")] == [
            'accepted-note'
        ]
        assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
        if services.workspace.repo.schema == 2:
            manifest, _ = recovered.workspace.manifest(db, source)
            content = db.execute('SELECT content FROM artifacts WHERE hash=?', (manifest.provenance_ref,))
            assert content.fetchone()[0] == b''
            assert (
                recovered.workspace.repo.document(db, manifest.provenance_ref)['origin']
                == ['fixture' * 100] * 2
            )

    recovered.editor.save(
        edition,
        1,
        DraftSave(
            client_id='test',
            operation_id='after-restore',
            expected_sequence=0,
            expected_parent_revision=1,
            text='An edit after recovery.',
        ),
    )
    assert recovered.editor.state(edition, 1)['draft']['text'] == 'An edit after recovery.'


def test_private_project_checkpoint_is_incremental_and_restorable_from_git(hosted_work, tmp_path):
    root, _, _, _, _, project_id, edition, _ = hosted_work
    checkout, remote = tmp_path / 'checkpoint', tmp_path / 'remote.git'
    checkout.mkdir()
    remote.mkdir()
    git(checkout, 'init', '--initial-branch=' + BRANCH)
    git(checkout, 'config', 'user.name', 'Backup test')
    git(checkout, 'config', 'user.email', 'backup@example.invalid')
    git(remote, 'init', '--bare')
    git(checkout, 'remote', 'add', 'origin', str(remote))
    hook = remote / 'hooks' / 'pre-receive'
    hook.write_text('#!/bin/sh\nexit 1\n')
    hook.chmod(0o700)
    with pytest.raises(subprocess.CalledProcessError):
        backup_projects(root, checkout)
    candidate = git(checkout, 'rev-parse', 'HEAD')
    hook.unlink()
    first = backup_projects(root, checkout)
    assert first['commit'] == candidate and first['projects'] == 1 and first['accepted'] == 1
    assert backup_projects(root, checkout)['commit'] == first['commit']
    assert not (root / 'git-backup-status.json').exists()
    clone = tmp_path / 'fresh-clone'
    git(tmp_path, 'clone', '-b', BRANCH, str(remote), str(clone))
    index = json.loads((clone / 'projects.json').read_bytes())['projects']
    assert set(index) == {project_id}
    assert sorted(git(clone, 'ls-files').splitlines()) == sorted(['projects.json', index[project_id]['file']])
    recovered = tmp_path / 'from-git'
    Backups.restore_archive(clone / index[project_id]['file'], recovered, 'from-git')
    assert Services(recovered).editor.state(edition, 1)['head']['target_text'] == 'Accepted English.'


def test_native_server_set_recovers_working_state_from_only_the_backups(hosted_work, tmp_path):
    root, owner, member, services, empty, project_id, edition, _ = hosted_work
    for service, automatic in ((services, True), (empty, False)):
        service.backups.enqueue('native-checkpoint', automatic=automatic)
        assert service.backups.run_next()
        assert service.backups.list()[0]['state'] == 'completed'
    manifest = root / 'server-backup.json'
    assert capture_server(root, manifest)['libraries'] == 2

    # A recovery host needs only the catalogue and its native backup files.
    copies = tmp_path / 'backup-media'
    copies.mkdir()
    native = json.loads(manifest.read_bytes())
    for account in native['accounts']:
        for point in account['libraries'].values():
            path = copies / point['path']
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((root / point['path']).read_bytes())
    target = tmp_path / 'restored-server'
    assert restore_server(copies, manifest, target)['libraries'] == 2
    assert Accounts(target).list() == Accounts(root).list()
    assert Accounts(target).project_editors(owner, 'library', project_id)[0]['id'] == member
    restored = Services(target / 'accounts' / owner / 'library')
    assert restored.editor.state(edition, 1)['head']['target_text'] == 'Accepted English.'
    assert restored.editor.state(edition, 2)['draft']['text'] == 'Working draft only.'
    with restored.workspace.repo.connection() as db:
        assert (
            restored.backups.preferences(db)[0].directory
            == str(restored.workspace.repo.directory) + '-backups'
        )
    missing = copies / next(iter(native['accounts'][0]['libraries'].values()))['path']
    missing.unlink()
    with pytest.raises(KanavaError, match='unavailable'):
        restore_server(copies, manifest, tmp_path / 'must-stay-absent')
    assert not (tmp_path / 'must-stay-absent').exists()


def test_native_index_does_not_reuse_a_restored_librarys_original_backup(hosted_work):
    root, owner, _, services, empty, _, _, _ = hosted_work
    for service in (services, empty):
        service.backups.enqueue('native-checkpoint')
        assert service.backups.run_next()
    services.backups.enqueue('native-checkpoint-followup')
    assert services.backups.run_next()
    manifest = root / 'server-backup.json'
    capture_server(root, manifest)
    original = manifest.read_bytes()
    archive = Path(services.backups.list()[0]['archive_path'])
    recovered = root / 'accounts' / owner / 'library-restored'
    Backups.restore_archive(archive, recovered, 'restored-copy')
    with pytest.raises(KanavaError, match='Every hosted library needs a completed native backup'):
        capture_server(root, manifest)
    assert manifest.read_bytes() == original
