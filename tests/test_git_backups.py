import json
import subprocess
import sys

import pytest

from kanava.accounts import Accounts
from kanava.api import Services
from kanava.errors import KanavaError
from kanava.server_cli import backup


def git(path, *args):
    return subprocess.check_output(['git', '-C', str(path), *args], text=True, stderr=subprocess.PIPE).strip()


@pytest.fixture
def git_library(tmp_path):
    root = tmp_path / 'server'
    account = Accounts(root).create('backup-test', 'fixture-long-password')
    Services(root / 'accounts' / account / 'library')
    checkout, remote = tmp_path / 'checkout', tmp_path / 'remote.git'
    checkout.mkdir()
    remote.mkdir()
    git(checkout, 'init', '--initial-branch=main')
    git(checkout, 'config', 'user.name', 'Backup test')
    git(checkout, 'config', 'user.email', 'backup@example.invalid')
    git(remote, 'init', '--bare')
    git(checkout, 'remote', 'add', 'origin', str(remote))
    return root, checkout, remote


def test_concurrent_process_cannot_export_or_overwrite_active_status_and_lock_releases(git_library):
    root, checkout, remote = git_library
    first = backup(root, checkout)
    before = (root / 'git-backup-status.json').read_bytes()
    lock = checkout / '.git' / 'kanava-backup.lock'
    code = ('import fcntl,sys; '
            'handle=open(sys.argv[1],"a"); fcntl.flock(handle,fcntl.LOCK_EX); '
            'print("locked",flush=True); sys.stdin.read()')
    with subprocess.Popen([sys.executable, '-c', code, str(lock)],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as holder:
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
