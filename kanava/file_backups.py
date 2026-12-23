"""Lossless individual-file checkpoints and empty-datastore recovery for Git transport."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from graphlib import TopologicalSorter
from pathlib import Path

from .backups import FONTS, audit_database, audit_snapshot, expected_schema, hash_file, publish_directory
from .errors import fail
from .git_checkpoints import load_manifest, manifest_files, row_bucket
from .integrity import digest, json_bytes
from .storage import Repository
from .voice_notes import VOICE_TYPES

FORMAT = 'kanava-files-1'
# Schema-2 libraries: shared artifacts keep empty rows; their pieces are nodes/ files.
FORMAT_SHARED = 'kanava-files-2'
FORMATS = {1: FORMAT, 2: FORMAT_SHARED}


def write_changed(path: Path, data: bytes):
    try:
        if path.read_bytes() == data:
            return
    except FileNotFoundError:
        pass
    # Unchanged checkpoint files need neither a stat nor repeated mkdir calls.
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.pending')
    temporary.write_bytes(data)
    temporary.replace(path)


def export_library(directory: Path, destination: Path):
    """Audit and export the same WAL read transaction without copying the entire database."""
    directory, destination = Path(directory), Path(destination)
    files, tables = {}, {}

    def retain(name, data):
        write_changed(destination / name, data)
        files[name] = {'sha256': digest(data), 'size': len(data)}

    database = (directory / 'kanava.sqlite3').resolve().as_uri()
    with closing(sqlite3.connect(database + '?mode=ro', uri=True)) as db:
        db.execute('BEGIN')
        audit = audit_snapshot(db)
        version = audit['schema_version']
        for table in sorted(
            {
                name
                for (kind, name) in expected_schema(version)
                if kind == 'table' and not name.startswith('memory_')
            }
            - {'sqlite_sequence'}
        ):
            info = db.execute(f'PRAGMA table_info("{table}")').fetchall()
            if not info:
                continue
            columns = [row[1] for row in info]
            keys = [row[1] for row in sorted(info, key=lambda x: x[5]) if row[5]]
            paths = []
            for row in db.execute(f'SELECT rowid AS _rowid_,* FROM "{table}" ORDER BY rowid'):
                data = dict(row)
                if table == 'metadata' and data['key'].startswith(('memory_', 'project_search_')):
                    continue
                key = [data[k] for k in keys] or [data['_rowid_']]
                row_name = (
                    str(key[0])
                    if len(key) == 1 and re.fullmatch(r'[A-Za-z0-9_-]{1,120}', str(key[0]))
                    else digest(json_bytes(key))
                )
                name = f'rows/{table}/{row_name}.json'
                if table == 'artifacts':
                    media = data['media_type'].split(';')[0]
                    extension = {
                        'application/json': 'json',
                        'application/schema+json': 'json',
                        'text/plain': 'txt',
                        'text/html': 'html',
                        'application/x-ndjson': 'jsonl',
                        **VOICE_TYPES,  # voice notes, so a backup's recordings open in any player
                    }.get(media, 'bin')
                    content = bytes(data.pop('content'))
                    if content or version == 1:
                        artifact_name = f'artifacts/{data["hash"][:2]}/{data["hash"]}.{extension}'
                        retain(artifact_name, content)
                        data['content_file'] = artifact_name
                    else:  # empty or shared: its node files hold any bytes
                        data['content_file'] = None
                elif table == 'artifact_nodes':
                    node_name = f'nodes/{data["hash"][:2]}/{data["hash"]}.bin'
                    retain(node_name, bytes(data.pop('body')))
                    data['body_file'] = node_name
                retain(name, json_bytes(data))
                paths.append(name)
            tables[table] = {'columns': columns, 'rows': paths}
        for sha, size in audit['objects'].items():
            data = (directory / 'resources' / 'objects' / sha).read_bytes()
            if digest(data) != sha or size is not None and len(data) != size:
                fail('BACKUP_INTEGRITY', 'Dictionary dependency differs from its pinned hash or size.')
            retain(f'resources/objects/{sha}', data)
        fonts = directory / 'fonts' if (directory / 'fonts' / 'manifest.json').is_file() else FONTS
        font_manifest = json.loads((fonts / 'manifest.json').read_bytes())
        retain('fonts/manifest.json', (fonts / 'manifest.json').read_bytes())
        for entry in font_manifest['resources']:
            if Path(entry['file']).name != entry['file']:
                fail('BACKUP_INTEGRITY', 'Unsafe font filename.')
            data = (fonts / entry['file']).read_bytes()
            if digest(data) != entry['sha256']:
                fail('BACKUP_INTEGRITY', 'Font does not match its retained hash.')
            retain('fonts/' + entry['file'], data)
        for attempt in audit['incomplete']:
            for filename in ['stdout.jsonl', 'stderr.txt', 'response.json']:
                source = directory / 'runtime' / attempt / filename
                if source.is_file():
                    retain(f'runtime/{attempt}/{filename}', source.read_bytes()[: 64 * 1024**2])
        # Manifest is published last. Git commits only after every account has been exported successfully.
        manifest = {
            'format': FORMATS[version],
            'schema_version': version,
            'library_id': audit['library_id'],
            'counts': audit['counts'],
            'tables': tables,
            'files': files,
        }
        retained = set(files)
        for name, data in manifest_files(json_bytes(manifest)):
            write_changed(destination / name, data)
            retained.add(name)
        # Prune superseded projections, preserving immutable revisions still in the snapshot.
        for path in destination.rglob('*'):
            if path.is_file() and path.relative_to(destination).as_posix() not in retained:
                path.unlink()
        return {'library_id': audit['library_id'], 'counts': audit['counts'], 'files': len(files)}


def checkpoint_file(source: Path, name: str):
    """Local and older checkpoints keep flat tables. Git may partition a large table by filename."""
    path = source / name
    if name.startswith('rows/') and not path.exists() and not path.is_symlink():
        return path.parent / row_bucket(path.name.encode()) / path.name
    return path


def restore_order(db, tables):
    # Inserting parents after their children makes SQLite scan the existing children
    # for every parent, even with deferred foreign keys. Use the local schema, not JSON order.
    order = TopologicalSorter()
    for table in tables:
        parents = db.execute(f'PRAGMA foreign_key_list("{table}")')
        order.add(table, *(row[2] for row in parents if row[2] in tables))
    return order.static_order()


def restore_library(source: Path, destination: Path):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if destination.exists():
        fail('RESTORE_DESTINATION', 'Restore requires a new, empty destination.', 409)
    manifest = load_manifest(source)
    version = manifest.get('schema_version')
    # Decoded JSON may hold any type: only an integer can name a format (an array or object cannot even be
    # looked up).
    if type(version) is not int or version not in FORMATS or manifest.get('format') != FORMATS[version]:
        fail('BACKUP_SCHEMA', 'Unsupported individual-file backup format.')
    schemas = expected_schema(version)
    trusted_tables = {
        name for kind, name in schemas if kind == 'table' and not name.startswith('memory_')
    } - {'sqlite_sequence'}
    if not set(manifest['tables']) <= trusted_tables:
        fail('BACKUP_SCHEMA', 'Backup contains unsupported tables.')
    for name, info in manifest['files'].items():
        path = checkpoint_file(source, name)
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(source):
            fail('BACKUP_INTEGRITY', 'A required backup file is missing or unsafe.')
        if path.stat().st_size != info['size'] or hash_file(path) != info['sha256']:
            fail('BACKUP_INTEGRITY', f'Backup file failed integrity verification: {name}')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.kanava-rebuild-', dir=destination.parent) as tmp:
        stage = Path(tmp) / 'library'
        repository = Repository(stage, schema=version)
        with repository.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('PRAGMA defer_foreign_keys=ON')
            db.execute('DELETE FROM metadata')
            for table in restore_order(db, manifest['tables']):
                description = manifest['tables'][table]
                actual = [row[1] for row in db.execute(f'PRAGMA table_info("{table}")')]
                if description['columns'] != actual:
                    fail('BACKUP_SCHEMA', 'Backup columns differ from the supported schema.')
                columns = ['rowid', *actual]
                quoted = ','.join('"' + name + '"' for name in columns)
                placeholders = ','.join('?' for _ in columns)
                for name in description['rows']:
                    if not isinstance(name, str) or name not in manifest['files']:
                        fail('BACKUP_INTEGRITY', 'A table row is not included in the checkpoint.')
                    value = json.loads(checkpoint_file(source, name).read_bytes())
                    if table == 'artifacts':
                        # A row without the key names no file at all; None (schema 2) means shared pieces hold
                        # it.
                        content_name = value.pop('content_file', False)
                        if content_name is None and version >= 2:
                            value['content'] = b''
                        elif not isinstance(content_name, str) or content_name not in manifest['files']:
                            fail('BACKUP_INTEGRITY', 'An artifact is not included in the checkpoint.')
                        else:
                            value['content'] = (source / content_name).read_bytes()
                    elif table == 'artifact_nodes':
                        body_name = value.pop('body_file', None)
                        if not isinstance(body_name, str) or body_name not in manifest['files']:
                            fail(
                                'BACKUP_INTEGRITY',
                                'A shared artifact piece is not included in the checkpoint.',
                            )
                        value['body'] = (source / body_name).read_bytes()
                    values = [value.pop('_rowid_'), *[value[column] for column in actual]]
                    db.execute(f'INSERT INTO "{table}" ({quoted}) VALUES ({placeholders})', values)
            db.commit()
        for name in manifest['files']:
            if name.startswith(('fonts/', 'resources/', 'runtime/')):
                target = stage / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / name, target)
        # Full native validation covers source coverage, hashes, relations, drafts, reviews and dependencies.
        audit = audit_database(repository.path)
        if audit['counts'] != manifest['counts'] or audit['library_id'] != manifest['library_id']:
            fail('BACKUP_INTEGRITY', 'Restored library differs from its declared checkpoint.')
        # Recovery never silently launches jobs or model processes from the lost server.
        with repository.transaction() as db:
            db.execute("UPDATE jobs SET state='paused' WHERE state IN ('running','queued')")
            for kind in ['pipeline_run', 'publication_task', 'dictionary_task', 'backup_task']:
                for entry in repository.entities(db, kind):
                    if entry.get('state') in {'running', 'queued'}:
                        eid = entry.get('pipeline_run_id') or entry.get('task_id')
                        value, version = repository.entity(db, eid, kind=kind)
                        value['state'] = (
                            'paused' if kind in {'pipeline_run', 'publication_task'} else 'cancelled'
                        )
                        if kind == 'publication_task':
                            value['attempt_id'] = None
                        repository.put_entity(db, eid, kind, value, version, value.get('project_id'))
            pref, version = repository.setting(db, 'global', 'backup')
            if pref:
                pref['directory'] = str(destination.with_name(destination.name + '-backups'))
                repository.save_setting(db, 'global', 'backup', pref, version)
        audit_database(repository.path)
        publish_directory(stage, destination)
    return {'library_id': audit['library_id'], 'counts': audit['counts']}
