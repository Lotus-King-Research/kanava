"""Portable native archives of committed source and accepted translation work."""

from __future__ import annotations

import hashlib
import json
import shutil
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from . import artifact_nodes
from .backups import FONTS, Backups, hash_file, retained_references
from .dictionary_access import KEY as DICTIONARY_SELECTION
from .domain import Workspace
from .errors import fail
from .integrity import digest, json_bytes
from .policies import governs, selection
from .storage import Repository, identity

# GitHub's ordinary Git file limit. Fail before publishing an incomplete checkpoint.
MAX_PROJECT_ARCHIVE = 100 * 1024**2


def related(db, table, column, keys):
    # Table/column pairs are fixed by the native snapshot below.
    return db.execute(
        f'SELECT * FROM "{table}" WHERE "{column}" IN (SELECT value FROM json_each(?)) ORDER BY rowid',
        (json.dumps(sorted(keys)),),
    ).fetchall()


def insert(db, table, rows):
    if rows:
        db.executemany(f'INSERT INTO "{table}" VALUES ({",".join("?" * len(rows[0]))})', rows)


def source_versions(repository, db, sources, editions):
    pending = {
        source[key] for source in sources for key in ('base_text_version_id', 'active_text_version_id')
    } | {edition['text_version_id'] for edition in editions}
    versions = {}
    while pending:
        version_id = pending.pop()
        version = repository.load(db, version_id, kind='text_version')
        versions[version_id] = version
        parent = version['parent_text_version_id']
        if parent and parent not in versions:
            pending.add(parent)
    return versions


def done_settings(db, project_id, versions):
    project_settings = db.execute(
        "SELECT * FROM settings WHERE (scope=? AND key IN ('shared_policies','glossary_selection',?)) "
        "OR (scope='global' AND key=?) ORDER BY scope,key",
        (project_id, DICTIONARY_SELECTION, DICTIONARY_SELECTION),
    ).fetchall()
    source_settings = db.execute(
        "SELECT * FROM settings WHERE scope IN (SELECT value FROM json_each(?)) "
        "AND key LIKE 'formatting:%' ORDER BY scope,key",
        (json.dumps(sorted(versions)),),
    ).fetchall()
    return [*project_settings, *source_settings]


def completed_note(data):
    note = json.loads(data)
    return note['state'] != 'open' and note.get('draft_sequence') is None


def copy_artifacts(source, destination, refs, *, shared):
    """Keep the original shared pieces of selected artifacts, once per piece."""
    pending = set()
    empty = digest(b'')
    for ref in sorted(refs):
        row = source.execute(
            'SELECT content,media_type,created_at FROM artifacts WHERE hash=?', (ref,)
        ).fetchone()
        if row is None:
            fail('BACKUP_DEPENDENCY_MISSING', 'Accepted work is missing a retained artifact.')
        destination.execute('INSERT INTO artifacts VALUES (?,?,?,?)', (ref, *row))
        if shared and not row[0] and ref != empty:
            pending.add(ref)

    copied = set()
    while pending:
        ref = pending.pop()
        if ref in copied:
            continue
        row = source.execute('SELECT size,body FROM artifact_nodes WHERE hash=?', (ref,)).fetchone()
        if row is None:
            fail('BACKUP_DEPENDENCY_MISSING', 'Accepted work is missing a shared artifact piece.')
        try:
            pending.update(
                child.hex()
                for kind, child in artifact_nodes.segments(row['body'])
                if kind == artifact_nodes.CHILD
            )
        except artifact_nodes.DamagedNode:
            fail('BACKUP_INTEGRITY', 'Accepted work has an invalid shared artifact piece.')
        destination.execute('INSERT INTO artifact_nodes VALUES (?,?,?)', (ref, *row))
        copied.add(ref)


def project_snapshot(repository, db, project_id, destination):
    """Build a native library in an empty staging directory from one read transaction."""
    project, _ = repository.entity(db, project_id, kind='project')
    owned = related(db, 'entities', 'project_id', {project_id})
    sources = [json.loads(row['data']) for row in owned if row['kind'] == 'source_edition']
    editions = [json.loads(row['data']) for row in owned if row['kind'] == 'translation_edition']
    edition_ids = {edition['translation_edition_id'] for edition in editions}
    versions = source_versions(repository, db, sources, editions)
    shared, chosen, _ = selection(repository, db, project_id)
    policies = [
        row
        for row in db.execute("SELECT * FROM entities WHERE kind='policy' AND project_id IS NULL ORDER BY id")
        if governs(json.loads(row['data']), project_id, None, shared, chosen, include_inactive=True)
    ]
    entities = [
        row
        for row in owned
        if row['kind']
        in {'source_edition', 'translation_edition', 'language_version', 'bibliography', 'witness', 'policy'}
        or row['kind'] == 'annotation'
        and completed_note(row['data'])
    ]
    notes = {row['id']: row for row in owned if row['kind'] == 'annotation'}
    included = {row['id'] for row in entities}
    for row in tuple(entities):
        if row['kind'] != 'annotation':
            continue
        parent = json.loads(row['data']).get('parent_annotation_id')
        while parent and parent not in included:
            if parent not in notes:
                fail('BACKUP_DEPENDENCY_MISSING', 'A completed note is missing its parent.')
            included.add(parent)
            entities.append(notes[parent])
            parent = json.loads(notes[parent]['data']).get('parent_annotation_id')

    import_id = project['original_import_id']
    original = repository.load(db, import_id, kind='import')
    record_ids = {import_id, original['source_artifact_id'], *versions}
    record_ids.update(v['source_artifact_id'] for v in versions.values())
    record_ids.update(row['record_id'] for row in [*entities, *policies])

    manifests = related(db, 'manifests', 'text_version_id', versions)
    segments = related(db, 'segments', 'text_version_id', versions)
    settings = done_settings(db, project_id, versions)
    record_ids.update(row['record_id'] for row in [*manifests, *settings])
    revisions = related(db, 'revisions', 'edition_id', edition_ids)
    heads = related(db, 'heads', 'edition_id', edition_ids)
    token_ids = set()
    for row in revisions:
        revision_id = row['id']
        pair = repository.load(db, revision_id, kind='pair_revision')
        token_ids.update((pair['source_token_snapshot_id'], pair['target_token_snapshot_id']))
        record_ids.update((revision_id, pair['validation_record_id']))
        marks = revision_id + '_marks'
        if db.execute('SELECT 1 FROM records WHERE id=?', (marks,)).fetchone():
            record_ids.add(marks)
    record_ids.update(token_ids)

    current = {(row['edition_id'], row['segment_id']): row['revision'] for row in heads}
    ready = [
        row
        for row in related(db, 'ready', 'edition_id', edition_ids)
        if current.get((row['edition_id'], row['segment_id'])) == row['revision']
    ]
    events = related(db, 'events', 'event_id', {row['event_id'] for row in ready})
    approvals = {
        value['project_approval_event_id']
        for row in events
        if (value := repository.document(db, row['artifact_ref'])).get('project_approval_event_id')
    }
    events.extend(related(db, 'events', 'event_id', approvals))
    records = related(db, 'records', 'id', record_ids)
    if {row['id'] for row in records} != record_ids:
        fail('BACKUP_DEPENDENCY_MISSING', 'Accepted work is missing a native record.')
    refs = {row['artifact_ref'] for row in [*records, *events]}
    for row in records:
        refs.update(ref for _, ref in retained_references(repository.document(db, row['artifact_ref'])))
    for row in segments:
        content = json.loads(row['data']).get('source_content') or {}
        refs.update(asset['sha256'] for asset in content.get('assets', []))
    refs.update(row['policy_ref'] for row in [*revisions, *ready])

    projected = Repository(destination, schema=repository.schema)
    with projected.transaction() as target:
        target.execute(
            'INSERT INTO metadata VALUES (?,?)', ('library_id', 'library_' + digest(project_id)[:32])
        )
        copy_artifacts(db, target, refs, shared=repository.schema == 2)
        insert(target, 'records', records)
        insert(target, 'entities', [*entities, *policies])
        insert(target, 'manifests', manifests)
        insert(target, 'segments', segments)
        insert(target, 'settings', settings)
        insert(target, 'token_index', related(db, 'token_index', 'id', token_ids))
        insert(target, 'revisions', revisions)
        insert(target, 'heads', heads)
        insert(target, 'events', events)
        insert(target, 'ready', ready)
        # Work recovered into a new workspace starts with automation disabled.
        project.update(auto_translate=False, auto_review=False)
        for key in ('auto_fix', 'final_edit_cycle', 'signoff_cycle', 'golden_preparation_id'):
            project.pop(key, None)
        projected.put_entity(target, project_id, 'project', project, 0, project_id)
    fonts = repository.directory / 'fonts'
    if (fonts / 'manifest.json').is_file():
        target = destination / 'fonts'
        target.mkdir()
        manifest = json.loads((fonts / 'manifest.json').read_bytes())
        for name in ['manifest.json', *(item['file'] for item in manifest['resources'])]:
            if Path(name).name != name or name in {'', '.', '..'}:
                fail('BACKUP_INTEGRITY', 'The font manifest contains an unsafe filename.')
            shutil.copyfile(fonts / name, target / name)
    return projected, {
        'title': project['title'],
        'accepted': len(heads),
        'ready': sum(r['ready'] for r in ready),
    }


def snapshot_key(repository):
    """Fingerprint the work rather than the temporary project's creation time."""
    checksum = hashlib.sha256()
    with repository.connection() as db:
        for table in (
            'artifacts',
            'records',
            'entities',
            'manifests',
            'segments',
            'settings',
            'token_index',
            'revisions',
            'heads',
            'events',
            'ready',
        ):
            checksum.update(table.encode())
            if table == 'artifacts':
                query = (
                    "SELECT hash FROM artifacts WHERE hash NOT IN "
                    "(SELECT artifact_ref FROM events WHERE kind='project.saved') ORDER BY hash"
                )
            elif table == 'records':
                query = "SELECT id,kind,artifact_ref FROM records WHERE kind!='project' ORDER BY id"
            elif table == 'entities':
                query = 'SELECT id,kind,data FROM entities ORDER BY id'
            elif table == 'events':
                query = (
                    "SELECT event_id,entity_id,kind,artifact_ref FROM events "
                    "WHERE kind!='project.saved' ORDER BY sequence"
                )
            else:
                query = f'SELECT * FROM "{table}" ORDER BY rowid'
            for row in db.execute(query):
                checksum.update(json_bytes(list(row)))
    fonts = repository.directory / 'fonts' / 'manifest.json'
    checksum.update(hash_file(fonts if fonts.is_file() else FONTS / 'manifest.json').encode())
    return checksum.hexdigest()


def write_project_archive(repository):
    backups = Backups(Workspace(repository))
    backups.enqueue(identity('project_backup_'))
    backups.run_next()
    result = backups.list()[0]
    if result['state'] != 'completed':
        error = result.get('error') or {}
        fail(error.get('code', 'BACKUP_FAILED'), error.get('message', 'Could not archive the accepted work.'))
    return Path(result['archive_path']), result['archive_sha256']


@contextmanager
def project_archive(repository, project_id):
    """Temporary standalone archive served by the native API and restored through Backups."""
    with TemporaryDirectory(prefix='kanava-project-work-') as tmp:
        with repository.connection() as db:
            db.execute('BEGIN')
            projected, _ = project_snapshot(repository, db, project_id, Path(tmp) / 'library')
        path, _ = write_project_archive(projected)
        yield path
