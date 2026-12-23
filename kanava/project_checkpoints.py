"""Publish the project archives to their own fast-forward-only Git branch."""

from __future__ import annotations

import fcntl
import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from .accounts import Accounts
from .backups import hash_file
from .errors import fail
from .file_backups import write_changed
from .git_checkpoints import git
from .integrity import digest, json_bytes
from .project_backups import MAX_PROJECT_ARCHIVE, project_snapshot, snapshot_key, write_project_archive
from .storage import Repository

BRANCH = 'project-work'
REF = f'refs/heads/{BRANCH}'
INDEX = 'projects.json'
FORMAT = 'kanava-project-work-1'


def remote_tip(checkout):
    result = git(checkout, 'ls-remote', 'origin', REF)
    return result.split()[0].decode() if result else None


def project_filename(project_id):
    name = project_id if re.fullmatch(r'project_[a-f0-9]{32}', project_id) else digest(project_id)
    return name + '.kanava'


def update_projects(root, checkout):
    index = checkout / INDEX
    if index.exists():
        value = json.loads(index.read_bytes())
        if value.get('format') != FORMAT:
            fail('BACKUP_SCHEMA', 'Unsupported project checkpoint index.')
        projects = value['projects']
    else:
        projects = {}
    seen = set()
    entries, _ = Accounts(root).backup_identities()
    with TemporaryDirectory(prefix='kanava-project-checkpoint-', dir=checkout / '.git') as pending:
        pending = Path(pending)
        for entry in entries:
            account = root / 'accounts' / entry['id']
            databases = sorted(
                account.glob('*/kanava.sqlite3'), key=lambda p: (p.parent.name != entry['library'], p)
            )
            for database in databases:
                repository = Repository(database.parent)
                with repository.connection() as db:
                    ids = [
                        row[0]
                        for row in db.execute("SELECT id FROM entities WHERE kind='project' ORDER BY id")
                    ]
                for project_id in ids:
                    if project_id in seen:
                        continue
                    seen.add(project_id)
                    with TemporaryDirectory(prefix='kanava-project-build-') as build:
                        with repository.connection() as db:
                            db.execute('BEGIN')
                            projected, receipt = project_snapshot(
                                repository, db, project_id, Path(build) / 'library'
                            )
                        state = snapshot_key(projected)
                        filename = project_filename(project_id)
                        previous = projects.get(project_id, {})
                        archived = checkout / 'projects' / filename
                        if (
                            previous.get('checkpoint') == state
                            and archived.is_file()
                            and hash_file(archived) == previous.get('archive_sha256')
                        ):
                            continue
                        archive, sha = write_project_archive(projected)
                        if archive.stat().st_size > MAX_PROJECT_ARCHIVE:
                            fail(
                                'PROJECT_BACKUP_TOO_LARGE',
                                f'The archive for {project_id} exceeds the 100 MiB Git file limit.',
                            )
                        shutil.move(archive, pending / filename)
                        projects[project_id] = {
                            **receipt,
                            'checkpoint': state,
                            'archive_sha256': sha,
                            'archive_bytes': (pending / filename).stat().st_size,
                            'file': 'projects/' + filename,
                        }
        (checkout / 'projects').mkdir(exist_ok=True)
        for archive in pending.glob('*.kanava'):
            archive.replace(checkout / 'projects' / archive.name)
        write_changed(index, json_bytes({'format': FORMAT, 'projects': projects}))
    return {'projects': len(seen), 'accepted': sum(projects[item]['accepted'] for item in seen)}


def backup_projects(root, checkout, *, report_status=False):
    if not (checkout / '.git').is_dir() or git(checkout, 'symbolic-ref', 'HEAD').strip() != REF.encode():
        fail('BACKUP_REPOSITORY', f'Use a dedicated checkout of the {BRANCH} branch.')
    status = root / 'git-backup-status.json'
    with (checkout / '.git' / 'kanava-project-backup.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fail('BACKUP_RUNNING', 'Another project backup owns this checkout.', 409)
        try:
            tracked = git(checkout, 'ls-files', '-z').decode().split('\x00')
            if any(path and path != INDEX and not path.startswith('projects/') for path in tracked):
                fail('BACKUP_REPOSITORY', 'The project checkout contains other tracked files.')
            remote = remote_tip(checkout)
            if (
                remote
                and subprocess.run(
                    ['git', '-C', str(checkout), 'merge-base', '--is-ancestor', remote, 'HEAD'], check=False
                ).returncode
            ):
                fail('BACKUP_CONFLICT', 'The remote project checkpoint diverged from this checkout.', 409)
            counts = update_projects(root, checkout)
            git(checkout, 'add', '--', INDEX, 'projects')
            if subprocess.run(
                ['git', '-C', str(checkout), 'diff', '--cached', '--quiet'], check=False
            ).returncode:
                git(checkout, 'commit', '-q', '-m', 'Checkpoint Kanava project work')
            head = git(checkout, 'rev-parse', 'HEAD').strip().decode()
            if head != remote:
                subprocess.run(
                    ['git', '-C', str(checkout), 'push', '-q', 'origin', f'HEAD:{REF}'],
                    check=True,
                    timeout=600,
                )
            if head != remote_tip(checkout):
                fail('BACKUP_CONFLICT', 'GitHub did not confirm the project checkpoint.')
            result = {'state': 'completed', 'completed_at': time.time(), 'commit': head, **counts}
            if report_status:
                write_changed(status, json_bytes(result))
            return result
        except Exception as exc:
            if report_status:
                previous = json.loads(status.read_bytes()) if status.is_file() else {}
                write_changed(
                    status, json_bytes({**previous, 'state': 'failed', 'error': type(exc).__name__})
                )
            raise
