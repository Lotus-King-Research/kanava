import json
import subprocess
import sys

import pytest

from kanava.accounts import Accounts
from kanava.api import Services
from kanava.contracts import ProjectCreate
from kanava.errors import KanavaError
from kanava.server_cli import backup, restore_accounts


def git(path, *args):
    return subprocess.check_output(['git', '-C', str(path), *args], text=True, stderr=subprocess.PIPE).strip()


@pytest.fixture
def git_checkout(tmp_path):
    checkout, remote = tmp_path / 'checkout', tmp_path / 'remote.git'
    checkout.mkdir()
    remote.mkdir()
    git(checkout, 'init', '--initial-branch=main')
    git(checkout, 'config', 'user.name', 'Backup test')
    git(checkout, 'config', 'user.email', 'backup@example.invalid')
    git(remote, 'init', '--bare')
    git(checkout, 'remote', 'add', 'origin', str(remote))
    return checkout, remote


@pytest.fixture
def git_library(tmp_path, git_checkout):
    root = tmp_path / 'server'
    account = Accounts(root).create('backup-test', 'fixture-long-password')
    Services(root / 'accounts' / account / 'library')
    checkout, remote = git_checkout
    return root, checkout, remote


def test_first_checkpoint_restores_an_account_before_any_library_exists(git_checkout, tmp_path):
    checkout, remote = git_checkout
    root = tmp_path / 'server'
    accounts = Accounts(root)
    account = accounts.create('backup-test', 'fixture-long-password')

    first = backup(root, checkout)
    assert git(remote, 'rev-parse', 'main') == first['commit']
    assert git(remote, 'ls-tree', '--name-only', 'main') == 'accounts.json'
    clone, recovered = tmp_path / 'remote-copy', tmp_path / 'recovered'
    git(tmp_path, 'clone', '-b', 'main', str(remote), str(clone))
    restore_accounts(clone, recovered)
    assert Accounts(recovered).list() == accounts.list()
    assert not (recovered / 'accounts').exists()

    Services(root / 'accounts' / account / 'library')
    second = backup(root, checkout)
    assert git(remote, 'rev-parse', 'main') == second['commit']
    assert git(remote, 'rev-parse', 'main^') == first['commit']
    assert (
        f'accounts/{account}/library/manifest.json'
        in git(remote, 'ls-tree', '-r', '--name-only', 'main').splitlines()
    )


def test_concurrent_process_cannot_export_or_overwrite_active_status_and_lock_releases(git_library):
    root, checkout, remote = git_library
    first = backup(root, checkout)
    before = (root / 'git-backup-status.json').read_bytes()
    lock = checkout / '.git' / 'kanava-backup.lock'
    code = (
        'import fcntl,sys; '
        'handle=open(sys.argv[1],"a"); fcntl.flock(handle,fcntl.LOCK_EX); '
        'print("locked",flush=True); sys.stdin.read()'
    )
    with subprocess.Popen(
        [sys.executable, '-c', code, str(lock)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    ) as holder:
        try:
            assert holder.stdout.readline().strip() == 'locked'
            with pytest.raises(KanavaError) as error:
                backup(root, checkout)
            assert error.value.code == 'BACKUP_RUNNING'
            assert (root / 'git-backup-status.json').read_bytes() == before
            assert git(remote, 'rev-parse', 'refs/heads/main') == first['commit']
        finally:
            holder.stdin.close()
            holder.wait(timeout=10)
    # A new process invocation resumes normally after the previous owner exits.
    assert backup(root, checkout)['commit'] == first['commit']


def test_failed_push_is_retried_without_new_library_changes(git_library, tmp_path):
    root, checkout, remote = git_library
    git(checkout, 'remote', 'set-url', 'origin', str(tmp_path / 'missing.git'))
    with pytest.raises(subprocess.CalledProcessError):
        backup(root, checkout)
    committed = git(checkout, 'rev-parse', 'HEAD')
    assert json.loads((root / 'git-backup-status.json').read_bytes())['state'] == 'failed'
    git(checkout, 'remote', 'set-url', 'origin', str(remote))
    result = backup(root, checkout)
    assert result['state'] == 'completed'
    assert result['commit'] == committed == git(remote, 'rev-parse', 'refs/heads/main')


def test_large_legacy_checkpoints_resume_without_rewriting_history(git_library, monkeypatch, tmp_path):
    from kanava import git_checkpoints as transport
    from kanava.file_backups import restore_library

    root, checkout, remote = git_library
    first = backup(root, checkout)["commit"]
    directory = next((checkout / "accounts").glob("*/library"))
    original = json.loads((directory / "manifest.json").read_bytes())
    commits = []
    for n in range(4):
        manifest = {**original, "extra": str(n) + "a" * (5 * 1024**2)}
        (directory / "manifest.json").write_text(json.dumps(manifest))
        git(checkout, "add", "accounts")
        git(checkout, "commit", "-qm", f"Checkpoint {n}")
        commits.append(git(checkout, "rev-parse", "HEAD"))
    monkeypatch.setattr(transport, "LIMIT", 1024**2)
    monkeypatch.setattr(transport, "BATCH", 2)
    push = transport.push
    calls = []

    def interrupt(checkout, batch):
        calls.append(batch)
        if len(calls) == 2:
            raise subprocess.TimeoutExpired("git", 180)
        push(checkout, batch)

    monkeypatch.setattr(transport, "push", interrupt)
    with pytest.raises(subprocess.TimeoutExpired):
        transport.publish(checkout)
    halfway = git(remote, "rev-parse", "main")
    assert halfway == calls[0][-1]
    monkeypatch.setattr(transport, "push", push)
    published = transport.publish(checkout)
    assert transport.publish(checkout) == published == git(remote, "rev-parse", "main")
    assert git(checkout, "rev-parse", "HEAD") == commits[-1]
    assert git(remote, "rev-list", "--count", first + "..main") == "4"
    assert git(remote, "rev-list", "--count", halfway + "..main") == "2"
    clone = tmp_path / "remote-copy"
    git(tmp_path, "clone", "-b", "main", str(remote), str(clone))
    copied = clone / directory.relative_to(checkout)
    for n, point in enumerate(git(clone, "rev-list", "--reverse", first + "..main").splitlines()):
        git(clone, "checkout", "-q", point)
        assert git(clone, "log", "-1", "--format=%B").endswith("Kanava-Source: " + commits[n])
        assert transport.load_manifest(copied) == {**original, "extra": str(n) + "a" * (5 * 1024**2)}
    assert restore_library(copied, tmp_path / "restored")["library_id"] == original["library_id"]
    next((copied / transport.PARTS).iterdir()).write_bytes(b"broken")
    with pytest.raises(KanavaError) as exc:
        restore_library(copied, tmp_path / "broken")
    assert exc.value.code == "BACKUP_INTEGRITY"
    # A new small checkpoint can still follow the projected history.
    next_commit = backup(root, checkout)["commit"]
    assert git(remote, "rev-parse", "main^") == published
    assert git(remote, "rev-parse", "main") == next_commit


def test_new_split_export_is_restorable_and_does_not_need_projection(git_library, monkeypatch, tmp_path):
    from kanava import git_checkpoints as transport
    from kanava.file_backups import restore_library

    root, checkout, remote = git_library
    monkeypatch.setattr(transport, "LIMIT", 2048)
    result = backup(root, checkout)
    directory = next((checkout / "accounts").glob("*/library"))
    assert (directory / transport.PARTS).is_dir()
    assert result["commit"] == git(checkout, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")
    restore_library(directory, tmp_path / "recovered")


def test_oversized_row_trees_in_pending_history_restore_from_a_fresh_clone(
    git_library, tmp_path, monkeypatch
):
    from kanava import git_checkpoints as transport

    root, checkout, remote = git_library
    before = backup(root, checkout)['commit']
    library = next((checkout / 'accounts').glob('*/library'))
    table = library / 'rows' / 'artifacts'
    row = next(table.glob('*.json'))
    original = row.read_bytes()
    git(checkout, 'commit', '--allow-empty', '-qm', 'Unpublished checkpoint')
    pending = git(checkout, 'rev-parse', 'HEAD')
    monkeypatch.setattr(transport, 'TREE_LIMIT', 1)
    git(checkout, 'commit', '--allow-empty', '-qm', 'Next checkpoint')
    latest = git(checkout, 'rev-parse', 'HEAD')
    published = transport.publish(checkout)
    assert transport.publish(checkout) == published
    assert git(checkout, 'rev-parse', 'HEAD') == latest
    assert git(remote, 'rev-parse', 'main~2') == before
    assert git(remote, 'log', '-1', '--format=%B', 'main^').endswith('Kanava-Source: ' + pending)
    assert git(remote, 'log', '-1', '--format=%B', 'main').endswith('Kanava-Source: ' + latest)
    assert row.read_bytes() == original
    clone = tmp_path / 'clone'
    git(tmp_path, 'clone', '-b', 'main', str(remote), str(clone))
    flat = clone / row.relative_to(checkout)
    assert not flat.exists()
    bucket = flat.parent / transport.row_bucket(row.name.encode()) / flat.name
    assert bucket.read_bytes() == original
    assert restore_accounts(clone, tmp_path / 'recovered')['accounts'] == 1
    bucket.write_bytes(b'changed')
    with pytest.raises(KanavaError) as exc:
        restore_accounts(clone, tmp_path / 'corrupt')
    assert exc.value.code == 'BACKUP_INTEGRITY'
    assert not (tmp_path / 'corrupt').exists()


def test_diverged_remote_is_never_replaced(git_library, tmp_path):
    from kanava.git_checkpoints import publish

    root, checkout, remote = git_library
    backup(root, checkout)
    other = tmp_path / "other"
    git(tmp_path, "clone", "-b", "main", str(remote), str(other))
    git(
        other,
        "-c",
        "user.name=Other",
        "-c",
        "user.email=other@example.invalid",
        "commit",
        "--allow-empty",
        "-qm",
        "Independent checkpoint",
    )
    git(other, "push", "origin", "main")
    with pytest.raises(subprocess.CalledProcessError):
        publish(checkout)
    assert git(remote, "rev-parse", "main") == git(other, "rev-parse", "HEAD")


def test_timed_out_batch_splits_in_order_and_preserves_every_checkpoint(git_library, monkeypatch):
    from kanava import git_checkpoints as transport

    root, checkout, remote = git_library
    backup(root, checkout)
    pending = []
    for n in range(3):
        git(checkout, "commit", "--allow-empty", "-qm", f"Checkpoint {n}")
        pending.append(git(checkout, "rev-parse", "HEAD"))
    original = subprocess.run
    sent = []

    def timeout_once(command, **kwargs):
        if "push" in command:
            sent.append(command[-1].split(":")[0])
            if len(sent) == 1:
                raise subprocess.TimeoutExpired(command, 180)
        return original(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", timeout_once)
    assert transport.publish(checkout) == pending[-1]
    assert sent == [pending[-1], pending[0], pending[-1]]
    assert git(remote, "rev-parse", "main") == pending[-1]


def test_backup_leaves_out_access_to_a_removed_owner_library(git_library, tmp_path):
    root, checkout, _ = git_library
    accounts = Accounts(root)
    (owner,) = (account['id'] for account in accounts.list())
    editor = accounts.create('editor', 'fixture-long-password')
    services = Services(root / 'accounts' / owner / 'library')
    project = services.projects.create(
        ProjectCreate(title='Shared project', text='ཆོས།', auto_process=False), 'shared-project'
    )['project']['project_id']
    accounts.add_project_editor(owner, 'library', project, 'editor')
    # This grant outlived its owner library, which is no longer on disk.
    accounts.add_project_editor(owner, 'removed', 'project_removed', 'editor')
    backup(root, checkout)
    manifest = json.loads((checkout / 'accounts.json').read_bytes())
    assert [(grant['owner_library'], grant['project_id']) for grant in manifest['project_editors']] == [
        ('library', project)
    ]
    restore_accounts(checkout, tmp_path / 'recovered')
    assert Accounts(tmp_path / 'recovered').shared_projects(editor, 'library') == [
        {'owner_id': owner, 'owner_library': 'library', 'project_id': project, 'owner': 'backup-test'}
    ]
