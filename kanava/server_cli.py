"""Small operator interface for hosted accounts, Git checkpoints and disaster recovery."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import subprocess
from pathlib import Path

from .accounts import Accounts
from .api import create_app
from .backups import hash_file
from .concordance_repository import add_github_options, sync_index
from .errors import KanavaError, fail
from .file_backups import export_library, restore_library, write_changed
from .git_checkpoints import git, publish
from .integrity import json_bytes
from .project_checkpoints import backup_projects
from .server_backups import SERVER_INDEX, capture_server, restore_server

GRANT_FIELDS = ('owner_id', 'owner_library', 'project_id', 'member_id', 'member_library')


def credential_file(accounts, output: Path, issue):
    """Reserve a private output before issuing; never retain an inaccessible live secret."""
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    issued = None
    try:
        with os.fdopen(fd, 'w') as stream:
            os.fchmod(stream.fileno(), 0o600)
            issued = issue()
            stream.write(issued['token'] + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        return {'token_file': str(output), **{key: value for key, value in issued.items() if key != 'token'}}
    except BaseException:
        try:
            if issued:
                accounts.revoke(issued['token'])
        finally:
            output.unlink(missing_ok=True)
        raise


def backup(root: Path, checkout: Path):
    if not (checkout / '.git').is_dir():
        fail('BACKUP_REPOSITORY', 'Use a checkout of the private backup repository.')
    # The lock belongs to the shared checkout, including manual/container callers.
    with (checkout / '.git' / 'kanava-backup.lock').open('a') as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fail('BACKUP_RUNNING', 'Another Git backup owns this checkout.', 409)
        return _backup(root, checkout)


def _backup(root: Path, checkout: Path):
    accounts = Accounts(root)
    try:
        # No pulls or unreviewed merges: this server is the only backup writer.
        entries, project_editors = accounts.backup_identities()
        summaries = {}
        for account in entries:
            account_root = root / 'accounts' / account['id']
            libraries = sorted(path.parent for path in account_root.glob('*/kanava.sqlite3'))
            account['libraries'] = [path.name for path in libraries]
            summaries[account['id']] = {
                path.name: export_library(path, checkout / 'accounts' / account['id'] / path.name)
                for path in libraries
            }
        # Access to an owner library that no longer exists has nothing to restore and would invalidate the
        # checkpoint.
        exported = {(account['id'], name) for account in entries for name in account['libraries']}
        project_editors = [
            grant for grant in project_editors if (grant['owner_id'], grant['owner_library']) in exported
        ]
        write_changed(
            checkout / 'accounts.json',
            json_bytes(
                {
                    'format': 'kanava-accounts-1',
                    'accounts': entries,
                    **({'project_editors': project_editors} if project_editors else {}),
                }
            ),
        )
        paths = ['accounts.json']
        if (checkout / 'accounts').exists() or git(checkout, 'ls-files', '--', 'accounts'):
            paths.append('accounts')
        subprocess.run(['git', '-C', str(checkout), 'add', '--', *paths], check=True)
        changed = subprocess.run(['git', '-C', str(checkout), 'diff', '--cached', '--quiet']).returncode
        if changed:
            subprocess.run(
                ['git', '-C', str(checkout), 'commit', '-q', '-m', 'Checkpoint Kanava account work'],
                check=True,
            )
        # Push even with no new changes: failed earlier pushes must be retried.
        published = publish(checkout)
        import time

        result = {
            'state': 'completed',
            'completed_at': time.time(),
            'accounts': summaries,
            'commit': published,
        }
        write_changed(root / 'git-backup-status.json', json_bytes(result))
        return result
    except Exception as exc:
        write_changed(
            root / 'git-backup-status.json', json_bytes({'state': 'failed', 'error': type(exc).__name__})
        )
        raise


def restore_accounts(checkout: Path, destination: Path):
    if destination.exists():
        fail('RESTORE_DESTINATION', 'Use a new destination for account recovery.', 409)
    manifest = json.loads((checkout / 'accounts.json').read_bytes())
    if manifest.get('format') != 'kanava-accounts-1':
        fail('BACKUP_SCHEMA', 'Unsupported account backup format.')
    entries = manifest['accounts']
    # Stage the whole account datastore; a failed account does not expose a partial restore.
    import tempfile

    from .backups import publish_directory
    from .hosted import ACCOUNT_ID

    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.kanava-account-restore-', dir=destination.parent) as tmp:
        stage = Path(tmp) / 'server'
        accounts = Accounts(stage)
        accounts.restore_identities(entries)
        libraries = set()
        for account in entries:
            if not ACCOUNT_ID.fullmatch(account['id']):
                fail('BACKUP_SCHEMA', 'Unsafe account identity in backup.')
            for name in account.get('libraries', ['library']):
                if not isinstance(name, str) or Path(name).name != name or name in {'.', '..'}:
                    fail('BACKUP_SCHEMA', 'Unsafe library identity in backup.')
                source = checkout / 'accounts' / account['id'] / name
                restore_library(source, stage / 'accounts' / account['id'] / name)
                libraries.add((account['id'], name))
        project_editors = manifest.get('project_editors', [])
        if not isinstance(project_editors, list) or not all(
            isinstance(editor, dict) and all(isinstance(editor.get(key), str) for key in GRANT_FIELDS)
            for editor in project_editors
        ):
            fail('BACKUP_SCHEMA', 'Shared project access in this account backup is incomplete.')
        if any((editor['owner_id'], editor['owner_library']) not in libraries for editor in project_editors):
            fail('BACKUP_SCHEMA', 'A shared project library is missing from this account backup.')
        accounts.restore_project_access(
            [{key: editor[key] for key in GRANT_FIELDS} for editor in project_editors]
        )
        publish_directory(stage, destination)
    return {
        'accounts': len(entries),
        'destination': str(destination),
        'login': 'operator-password-reset-required',
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--root', type=Path, default=Path(os.environ.get('KANAVA_SERVER_ROOT', '/var/lib/kanava'))
    )
    commands = parser.add_subparsers(dest='command', required=True)
    for name, help_text in [
        ('add-user', 'Create a hosted account.'),
        ('reset-password', 'Set a new password for a hosted account.'),
    ]:
        command = commands.add_parser(name, help=help_text)
        command.add_argument('username')
        command.add_argument('--password-file', required=True, type=Path)
    commands.add_parser('list-users', help='List hosted accounts.')
    token = commands.add_parser('issue-token', help='Issue an account token to a private file.')
    token.add_argument('username')
    token.add_argument('--output', required=True, type=Path)
    agent = commands.add_parser('issue-agent', help='Issue a named, revocable agent credential.')
    agent.add_argument('username')
    agent.add_argument('--label', required=True)
    agent.add_argument('--library', required=True)
    agent.add_argument('--persistent', action='store_true', required=True)
    agent.add_argument('--output', required=True, type=Path)
    agents = commands.add_parser('list-agents', help='List public agent credential metadata for an account.')
    agents.add_argument('username')
    revoke = commands.add_parser(
        'revoke-agent', help='Revoke an agent credential in an account by public ID.'
    )
    revoke.add_argument('username')
    revoke.add_argument('credential_id')
    attach = commands.add_parser('import-library', help='Import a local library into a hosted account.')
    attach.add_argument('username')
    attach.add_argument('library', type=Path)
    concordance = commands.add_parser(
        'concordance-sync', help='Build or refresh an account library’s GitHub corpus.'
    )
    concordance.add_argument('username')
    concordance.add_argument('--library', required=True)
    add_github_options(concordance)
    export = commands.add_parser('backup', help='Save account and library backups to Git.')
    export.add_argument('--checkout', required=True, type=Path)
    restore = commands.add_parser('restore', help='Recover accounts and libraries from a Git backup.')
    restore.add_argument('--checkout', required=True, type=Path)
    restore.add_argument('--destination', required=True, type=Path)
    native = commands.add_parser('backup-native', help='Pin a complete local native server restore set.')
    native.add_argument('--manifest', type=Path)
    recover = commands.add_parser('restore-native', help='Restore a complete native server backup.')
    recover.add_argument('--manifest', type=Path)
    recover.add_argument('--destination', required=True, type=Path)
    projects = commands.add_parser('backup-projects', help='Publish one accepted-work archive per project.')
    projects.add_argument('--checkout', required=True, type=Path)
    projects.add_argument(
        '--report-status',
        action='store_true',
        help='Publish production checkpoint status after the verified cutover.',
    )
    retire = commands.add_parser(
        'retire-projects', help='Rehearse removing hosted projects covered by a fixed native recovery set.'
    )
    retire.add_argument('--manifest', required=True, type=Path)
    retire.add_argument('--keep', required=True, action='append', metavar='PROJECT_ID')
    retire.add_argument('--expected-project-count', required=True, type=int)
    retire.add_argument(
        '--apply', action='store_true', help='Apply the retirement after the rehearsal passes.'
    )
    rebuild = commands.add_parser(
        'storage-rebuild', help='Rebuild a library database at another storage schema.'
    )
    rebuild.add_argument('library', type=Path, help='The library directory (it holds kanava.sqlite3).')
    rebuild.add_argument('--schema', type=int, choices=[1, 2], default=2)
    rebuild.add_argument(
        '--swap', action='store_true', help='With Kanava stopped: catch up, audit and replace the database.'
    )
    args = parser.parse_args(argv)
    try:
        if args.command == 'retire-projects':
            from .project_retirement import retire_server_projects

            print(
                json.dumps(
                    retire_server_projects(
                        args.root,
                        args.manifest,
                        set(args.keep),
                        args.expected_project_count,
                        apply=args.apply,
                    )
                )
            )
            return 0
        if args.command == 'storage-rebuild':
            from .storage_rebuild import rebuild as rebuild_storage

            print(json.dumps(rebuild_storage(args.library, args.schema, args.swap)))
            return 0
        if args.command in {'backup-native', 'restore-native', 'backup-projects'}:
            if args.command == 'backup-native':
                result = capture_server(args.root, args.manifest or args.root / SERVER_INDEX)
            elif args.command == 'restore-native':
                result = restore_server(
                    args.root, args.manifest or args.root / SERVER_INDEX, args.destination
                )
            else:
                result = backup_projects(args.root, args.checkout, report_status=args.report_status)
            print(json.dumps(result))
            return 0
        accounts = Accounts(args.root)
        if args.command == 'add-user':
            result = {'account_id': accounts.create(args.username, args.password_file.read_text().strip())}
        elif args.command == 'reset-password':
            accounts.reset(args.username, args.password_file.read_text().strip())
            result = {'reset': True}
        elif args.command == 'list-users':
            result = {'accounts': accounts.list()}
        elif args.command in {'issue-token', 'issue-agent', 'list-agents', 'revoke-agent'}:
            account = next((a for a in accounts.list() if a['username'] == args.username), None)
            if not account:
                fail('ACCOUNT_MISSING', 'The account does not exist.', 404)
            if args.command == 'issue-token':
                result = credential_file(
                    accounts, args.output, lambda: {'token': accounts.issue(account['id'])}
                )
            elif args.command == 'issue-agent':
                result = credential_file(
                    accounts,
                    args.output,
                    lambda: accounts.issue_agent(
                        account['id'], label=args.label, library=args.library, persistent=args.persistent
                    ),
                )
            elif args.command == 'list-agents':
                result = {'account_id': account['id'], 'credentials': accounts.list_agents(account['id'])}
            else:
                result = accounts.revoke_agent(account['id'], args.credential_id)
        elif args.command == 'import-library':
            account = next((a for a in accounts.list() if a['username'] == args.username), None)
            if not account:
                fail('ACCOUNT_MISSING', 'The account does not exist.', 404)
            destination = args.root / 'accounts' / account['id'] / 'library'
            if destination.exists():
                fail('RESTORE_DESTINATION', 'Account already has a library.', 409)
            import tempfile

            with tempfile.TemporaryDirectory(prefix='kanava-account-import-') as tmp:
                export_library(args.library, Path(tmp))
                restore_library(Path(tmp), destination)
            # Install runtime state only after lossless native verification.
            create_app(destination, enable_workers=False)
            result = {
                'library': str(destination),
                'database_sha256': hash_file(destination / 'kanava.sqlite3'),
            }
        elif args.command == 'concordance-sync':
            account = next((a for a in accounts.list() if a['username'] == args.username), None)
            if not account:
                fail('ACCOUNT_MISSING', 'The account does not exist.', 404)
            library = accounts.existing_library(account['id'], args.library)
            result = sync_index(
                library, args.github, ref=args.ref, ssh_key=args.ssh_key, known_hosts=args.known_hosts
            )
        elif args.command == 'backup':
            result = backup(args.root, args.checkout)
        else:
            result = restore_accounts(args.checkout, args.destination)
        print(json.dumps(result))
        return 0
    except KanavaError as exc:
        print(json.dumps(exc.payload()))
        return 1
    except (OSError, subprocess.SubprocessError):
        print(
            json.dumps(
                {
                    'code': 'OPERATOR_FILE_ERROR',
                    'message': 'Could not read or write the requested operator file.',
                }
            )
        )
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
