"""Provision a library's concordance from a GitHub source repository."""

from __future__ import annotations

import fcntl
import json
import os
import re
import shlex
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from .backups import fsync_directory
from .concordance_index import (
    GIT_COMMIT,
    INDEX_NAME,
    INDEX_VERSION,
    REPOSITORY,
    build_index,
    refresh_index,
    tokenizer_manifest,
)
from .errors import fail
from .integrity import digest

SOURCE_DIRECTORY = 'concordance-sources'


def add_github_options(parser, sources=None):
    target = parser if sources is None else sources
    target.add_argument(
        '--github',
        metavar='OWNER/REPO',
        required=sources is None,
        help='GitHub repository containing the corpus Markdown.',
    )
    parser.add_argument('--ref', default='HEAD', help='GitHub source ref (default: repository HEAD).')
    parser.add_argument('--ssh-key', type=Path, help='Private read-only deploy key for a private repository.')
    parser.add_argument('--known-hosts', type=Path, help='Trusted GitHub SSH host keys, used with --ssh-key.')


def _git(directory, env, *args):
    try:
        result = subprocess.run(
            [
                'git',
                '-C',
                str(directory),
                '-c',
                'core.hooksPath=/dev/null',
                '-c',
                'submodule.recurse=false',
                *args,
            ],
            env=env,
            capture_output=True,
            check=True,
            timeout=300,
        )
    except (OSError, subprocess.SubprocessError):
        fail(
            'CONCORDANCE_FETCH',
            'Could not fetch the configured GitHub corpus. Check the ref and repository access.',
        )
    return os.fsdecode(result.stdout)


def _connection(repository, ssh_key, known_hosts):
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    env.update(GIT_TERMINAL_PROMPT='0', GIT_ASKPASS='/usr/bin/false', GIT_LFS_SKIP_SMUDGE='1')
    if not ssh_key and not known_hosts:
        env['GIT_ALLOW_PROTOCOL'] = 'https'
        return f'https://github.com/{repository}.git', env
    if not (ssh_key and known_hosts and ssh_key.is_file() and known_hosts.is_file()):
        fail('CONCORDANCE_INPUT', 'Supply both the private deploy key and the trusted GitHub host-key file.')
    env.update(
        GIT_ALLOW_PROTOCOL='ssh',
        GIT_CONFIG_NOSYSTEM='1',
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_SSH_COMMAND=shlex.join(
            [
                'ssh',
                '-F',
                os.devnull,
                '-i',
                str(ssh_key.resolve()),
                '-o',
                'IdentitiesOnly=yes',
                '-o',
                'BatchMode=yes',
                '-o',
                'StrictHostKeyChecking=yes',
                '-o',
                f'UserKnownHostsFile={known_hosts.resolve()}',
            ]
        ),
    )
    return f'git@github.com:{repository}.git', env


def _published_index(library, repository):
    path = library / INDEX_NAME
    if path.is_file():
        try:
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
                row = db.execute('SELECT data FROM manifest').fetchone()
                value = json.loads(row[0]) if row is not None else None
                if (
                    isinstance(value, dict)
                    and value.get('repository') == repository
                    and (
                        GIT_COMMIT.fullmatch(str(value.get('source_revision')))
                        and value.get('index_version') == INDEX_VERSION
                        and value.get('tokenizer') == tokenizer_manifest()
                    )
                ):
                    coverage = db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='git_coverage'"
                    ).fetchone()
                    verified = bool(
                        coverage
                        and db.execute(
                            "SELECT 1 FROM git_coverage WHERE revision=?", (value['source_revision'],)
                        ).fetchone()
                    )
                    return value, verified, dict(db.execute("SELECT path,sha FROM documents"))
        except (sqlite3.Error, ValueError, TypeError):
            pass  # An invalid derived index can be rebuilt from the verified checkout.
    return None, False, {}


def _markdown_tree(source, env):
    entries = {}
    for line in _git(source, env, 'ls-tree', '-rz', 'HEAD').split('\0'):
        if not line:
            continue
        header, name = line.split('\t', 1)
        if header.startswith(('100644 blob ', '100755 blob ')) and name.endswith('.md'):
            entries[name] = header.rsplit(' ', 1)[-1]
    return entries


def _changes(previous, source, env):
    old, new = _markdown_tree(previous, env), _markdown_tree(source, env)
    return {name: name in new for name in old.keys() | new.keys() if old.get(name) != new.get(name)}


def _reconcile(source, env, indexed):
    paths = _markdown_tree(source, env)
    changes = {name: False for name in indexed.keys() - paths.keys()}
    for name in paths:
        if name not in indexed or digest((source / name).read_bytes()) != indexed[name]:
            changes[name] = True
    return changes


def _remote_revision(directory, env, url, ref):
    if GIT_COMMIT.fullmatch(ref):
        return ref
    if ref == 'HEAD' or ref.startswith('refs/heads/'):
        result = _git(directory, env, 'ls-remote', '--exit-code', '--', url, ref)
        revision, _, target = result.rstrip('\n').partition('\t')
        if target == ref and GIT_COMMIT.fullmatch(revision):
            return revision
    return None


def _check_checkout(source, revision, env):
    if _git(source, env, 'rev-parse', '--verify', 'HEAD').strip() != revision or _git(
        source, env, 'status', '--porcelain', '--untracked-files=all', '--ignored'
    ):
        fail(
            'INTEGRITY_CHECK_FAILED',
            'The retained corpus checkout differs from its pinned Git revision.',
            500,
        )


def _fetch_checkout(parent, root, env, url, ref):
    revision = _remote_revision(parent, env, url, ref)
    if revision and (source := parent / revision).exists():
        _check_checkout(source, revision, env)
        return revision, source
    with TemporaryDirectory(prefix='.fetch-', dir=root) as scratch:
        checkout = Path(scratch) / 'checkout'
        checkout.mkdir(mode=0o700)
        _git(checkout, env, 'init', '--quiet', '--template=')
        _git(checkout, env, 'fetch', '--quiet', '--depth=1', '--no-tags', '--', url, revision or ref)
        revision = _git(checkout, env, 'rev-parse', '--verify', 'FETCH_HEAD^{commit}').strip()
        source = parent / revision
        if source.exists():
            _check_checkout(source, revision, env)
        else:
            _git(checkout, env, 'checkout', '--quiet', '--detach', revision)
            checkout.rename(source)
            fsync_directory(parent)
    return revision, source


def sync_index(library: Path, repository: str, *, ref='HEAD', ssh_key=None, known_hosts=None):
    """Fetch one Git revision, retain its checkout, and atomically publish its index."""
    if not REPOSITORY.fullmatch(repository) or any(part in {'.', '..'} for part in repository.split('/')):
        fail('CONCORDANCE_INPUT', 'Use a GitHub repository in owner/name form.')
    if (
        ref != 'HEAD'
        and not GIT_COMMIT.fullmatch(ref)
        and not re.fullmatch(r'refs/(?:heads|tags)/[\w./-]+', ref, re.ASCII)
    ):
        fail('CONCORDANCE_INPUT', 'Use HEAD, a fully qualified branch or tag, or a full Git commit SHA.')
    url, env = _connection(repository, ssh_key, known_hosts)
    library = library.expanduser().resolve()
    root = library / SOURCE_DIRECTORY
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    started = monotonic()
    with (root / '.build.lock').open('a') as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fail('CONCORDANCE_RUNNING', 'A GitHub corpus build already owns this library.', 409)
        parent = root / repository.lower()
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        revision, source = _fetch_checkout(parent, root, env, url, ref)
        fetched = monotonic()
        manifest, verified, inventory = _published_index(library, repository)
        indexed = removed = 0
        mode = 'unchanged'
        if manifest is None:
            manifest = build_index(
                source, library, repository=repository, source_revision=revision, verified_git=True
            )
            indexed = manifest['documents']
            mode = 'full'
        elif not verified or manifest['source_revision'] != revision:
            previous = parent / manifest['source_revision']
            if (
                verified
                and (previous / '.git').is_dir()
                and _git(previous, env, 'rev-parse', '--verify', 'HEAD').strip()
                == manifest['source_revision']
            ):
                changes = _changes(previous, source, env)
            else:
                changes = _reconcile(source, env, inventory)
            manifest, indexed, removed = refresh_index(
                source, library, repository, revision, manifest, changes
            )
            mode = 'incremental'
        ended = monotonic()
        return {
            **manifest,
            'source_directory': str(source),
            'index_path': str(library / INDEX_NAME),
            'rebuilt': mode != 'unchanged',
            'update_mode': mode,
            'documents_indexed': indexed,
            'documents_reused': manifest['documents'] - indexed,
            'documents_removed': removed,
            'fetch_seconds': round(fetched - started, 3),
            'index_seconds': round(ended - fetched, 3) if mode != 'unchanged' else 0.0,
            'elapsed_seconds': round(ended - started, 3),
        }
