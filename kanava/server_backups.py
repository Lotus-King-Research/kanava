"""One local hosted restore set backed by the existing complete native library backups."""

from __future__ import annotations

import fcntl
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from . import incremental_backups
from .accounts import Accounts
from .backups import Backups, fsync_directory, hash_file, publish_directory
from .contracts import BackupTask
from .errors import fail
from .file_backups import write_changed
from .integrity import digest, json_bytes
from .storage import identity

FORMAT = 'kanava-native-server-1'
GRANT_FIELDS = ('owner_id', 'owner_library', 'project_id', 'member_id', 'member_library')
SERVER_INDEX = 'server-backup.json'


def library_name(value):
    if not isinstance(value, str) or Path(value).name != value or value in {'', '.', '..'}:
        fail('BACKUP_SCHEMA', 'Unsafe library name in the server restore set.')
    return value


def library_path(root, account_id, name):
    if not isinstance(account_id, str) or not re.fullmatch(r'account_[0-9a-f]{32}', account_id):
        fail('BACKUP_SCHEMA', 'Unsafe account identity in the server restore set.')
    return root / 'accounts' / account_id / library_name(name)


def contained_backup(root, path):
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):
        fail('BACKUP_DEPENDENCY_MISSING', 'A required native library backup is unavailable.')
    return path.resolve()


def latest_backup(root, directory):
    database = directory / 'kanava.sqlite3'
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
        tasks = db.execute(
            "SELECT data FROM entities WHERE kind='backup_task' "
            "AND json_extract(data,'$.state')='completed' AND json_extract(data,'$.action')='create' "
            "AND json_extract(data,'$.library_id')=(SELECT value FROM metadata WHERE key='library_id') "
            "ORDER BY json_extract(data,'$.content_checkpoint') DESC, updated_at DESC, id"
        )
        for (data,) in tasks:
            task = BackupTask.model_validate_json(data)
            if task.archive_path is None or task.archive_sha256 is None:
                continue
            path = Path(task.archive_path)
            if not path.is_file():
                continue
            path = contained_backup(root, path)
            if path.name == incremental_backups.STORE:
                with incremental_backups.connect(path) as store:
                    point = incremental_backups.lookup(store, task.archive_id)
                    if point is None or point[1] != task.archive_sha256 or digest(point[0]) != point[1]:
                        fail('BACKUP_INTEGRITY', 'The native restore point differs from its receipt.')
            return {
                'path': str(path.relative_to(root)),
                'task_id': task.task_id,
                'archive_id': task.archive_id,
                'archive_sha256': task.archive_sha256,
                'library_id': task.library_id,
                'content_checkpoint': task.content_checkpoint,
            }
    fail('BACKUP_NOT_FOUND', 'Every hosted library needs a completed native backup.', 409)


def capture_server(root, manifest):
    """Pin one full native archive or automatic restore point for every hosted library."""
    with manifest.with_suffix('.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fail('BACKUP_RUNNING', 'Another process is pinning the native server backup.', 409)
        return _capture_server(root.resolve(), manifest)


def _capture_server(root, manifest):
    entries, editors = Accounts(root).backup_identities()
    exported = set()
    for entry in entries:
        account_id = entry['id']
        account_root = library_path(root, account_id, 'library').parent
        libraries = {}
        for db in sorted(account_root.glob('*/kanava.sqlite3')):
            library = db.parent
            libraries[library.name] = latest_backup(root, library)
            exported.add((account_id, library.name))
        entry['libraries'] = libraries
    editors = [g for g in editors if (g['owner_id'], g['owner_library']) in exported]
    write_changed(manifest, json_bytes({'format': FORMAT, 'accounts': entries, 'project_editors': editors}))
    fsync_directory(manifest.parent)
    return {'state': 'completed', 'accounts': len(entries), 'libraries': len(exported)}


def restore_server(root, manifest, destination):
    """Restore the complete set atomically into a new root, including account and access bindings."""
    root, destination = root.resolve(), destination.resolve()
    if destination.exists():
        fail('RESTORE_DESTINATION', 'Use a new destination for account recovery.', 409)
    index = json.loads(manifest.read_bytes())
    if not isinstance(index, dict) or index.get('format') != FORMAT:
        fail('BACKUP_SCHEMA', 'Unsupported native server backup format.')
    entries, editors = index['accounts'], index['project_editors']
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.kanava-server-restore-', dir=destination.parent) as tmp:
        stage = Path(tmp) / 'server'
        accounts = Accounts(stage)
        accounts.restore_identities(entries)
        libraries = set()
        for entry in entries:
            for name, point in entry['libraries'].items():
                target = library_path(stage, entry['id'], name)
                final = library_path(destination, entry['id'], name)
                archive = contained_backup(root, root / point['path'])
                if archive.name == incremental_backups.STORE:
                    task = BackupTask(
                        task_id=point['task_id'],
                        library_id=point['library_id'],
                        action='create',
                        directory=str(archive.parent),
                        archive_sha256=point['archive_sha256'],
                        created_at='',
                        updated_at='',
                    )
                    archive, store = Path(tmp) / 'library.kanava', archive
                    incremental_backups.export(store, point['archive_id'], archive, task=task)
                elif hash_file(archive) != point['archive_sha256']:
                    fail('BACKUP_INTEGRITY', 'The native archive differs from its receipt.')
                Backups.restore_archive(
                    archive,
                    target,
                    identity('server_restore_'),
                    backup_directory=final.with_name(final.name + '-backups'),
                )
                if archive.parent == Path(tmp):
                    archive.unlink()
                with closing(
                    sqlite3.connect((target / 'kanava.sqlite3').as_uri() + '?mode=ro', uri=True)
                ) as db:
                    projects = {row[0] for row in db.execute("SELECT id FROM entities WHERE kind='project'")}
                for grant in editors:
                    if (grant['owner_id'], grant['owner_library']) == (entry['id'], name):
                        if grant['project_id'] not in projects:
                            fail(
                                'BACKUP_DEPENDENCY_MISSING',
                                'A project access grant is newer than its library backup.',
                            )
                libraries.add((entry['id'], name))
        if any((grant['owner_id'], grant['owner_library']) not in libraries for grant in editors):
            fail('BACKUP_DEPENDENCY_MISSING', 'A project access grant lacks its owner library.')
        accounts.restore_project_access([{key: grant[key] for key in GRANT_FIELDS} for grant in editors])
        publish_directory(stage, destination)
        fsync_directory(destination.parent)
    return {
        'accounts': len(entries),
        'libraries': len(libraries),
        'destination': str(destination),
        'login': 'operator-password-reset-required',
    }
