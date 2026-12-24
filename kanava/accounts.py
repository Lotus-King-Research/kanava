"""Invite-only identities and revocable credentials, separate from translation libraries."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import time
from collections import defaultdict
from contextlib import closing, contextmanager
from pathlib import Path
from weakref import WeakValueDictionary

from .errors import KanavaError, fail
from .integrity import json_bytes
from .storage import identity

_PASSWORD_SLOTS = threading.BoundedSemaphore(2)
_LOGIN_FAILURE_LIMIT = 10
_LOGIN_WINDOW_SECONDS = 15 * 60
_ACCOUNT_INVENTORY = 'SELECT id,username,enabled,created_at,library FROM accounts ORDER BY id'
# A browser sign-in ends only after this long without use: every use renews it (Accounts.identify), at most
# once in _SESSION_RENEWAL seconds, so it never ends while someone is working.
SESSION_DAYS = 30
SESSION_SECONDS = SESSION_DAYS * 86400
_SESSION_RENEWAL = 3600


def _legacy_agent_id(token_hash):
    # Legacy rows have no public ID. Use a separate digest without exposing the stored verifier.
    return 'agent_token_' + hashlib.sha256(f'kanava legacy agent ID:{token_hash}'.encode()).hexdigest()


def password_hash(password: str, salt: bytes | None = None) -> str:
    if not 12 <= len(password) <= 256:
        fail('PASSWORD_INVALID', 'Use a password between 12 and 256 characters.')
    salt = salt or secrets.token_bytes(16)
    with _PASSWORD_SLOTS:
        value = hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=256 * 1024**2)
    return f'scrypt:{salt.hex()}:{value.hex()}'


def password_matches(password: str, encoded: str) -> bool:
    # Unknown and disabled accounts incur the same password work.
    parts = encoded.split(':')
    valid = len(parts) == 3 and parts[0] == 'scrypt'
    expected = encoded if valid else 'scrypt:' + '00' * 16 + ':' + '00' * 64
    if not 12 <= len(password) <= 256:
        password = 'invalid-password'
    actual = password_hash(password, bytes.fromhex(expected.split(':')[1]))
    return hmac.compare_digest(actual, expected) and valid


class Accounts:
    def __init__(self, directory: Path):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.directory / 'accounts.sqlite3'
        self._login_locks = WeakValueDictionary()
        self._login_locks_guard = threading.Lock()
        with self.connection() as db:
            db.executescript(
                '\n'
                '                CREATE TABLE IF NOT EXISTS accounts(\n'
                '                    id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL,\n'
                '                    password_hash TEXT NOT NULL, enabled INTEGER NOT NULL, created_at REAL '
                'NOT NULL, library TEXT NOT NULL DEFAULT \'library\');\n'
                '                CREATE TABLE IF NOT EXISTS credentials(\n'
                '                    hash TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id),'
                '\n'
                '                    kind TEXT NOT NULL, expires_at REAL NOT NULL);\n'
                '                CREATE TABLE IF NOT EXISTS agent_grants(\n'
                '                    id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id),\n'
                '                    library TEXT NOT NULL, label TEXT NOT NULL, hash TEXT UNIQUE NOT NULL,\n'
                '                    created_at REAL NOT NULL, last_used_at REAL, revoked_at REAL);\n'
                '                CREATE INDEX IF NOT EXISTS agent_grants_account ON agent_grants(account_id,'
                'created_at);\n'
                '                CREATE TABLE IF NOT EXISTS project_editors(\n'
                '                    owner_id TEXT NOT NULL REFERENCES accounts(id), owner_library TEXT NOT '
                'NULL, project_id TEXT NOT NULL,\n'
                '                    member_id TEXT NOT NULL REFERENCES accounts(id), member_library TEXT '
                'NOT NULL,\n'
                '                    PRIMARY KEY(owner_id,owner_library,project_id,member_id),\n'
                '                    UNIQUE(member_id,member_library,project_id), CHECK(owner_id<>member_id))'
                ';\n'
                '                CREATE TABLE IF NOT EXISTS access_audit(\n'
                '                    sequence INTEGER PRIMARY KEY, kind TEXT NOT NULL, actor TEXT NOT NULL,\n'
                '                    account_id TEXT NOT NULL, credential_id TEXT, library TEXT, project_id '
                'TEXT,\n'
                '                    target_id TEXT, created_at REAL NOT NULL);\n'
                '                CREATE TABLE IF NOT EXISTS login_attempts(ip TEXT NOT NULL, attempted_at '
                'REAL NOT NULL);\n'
                '                CREATE INDEX IF NOT EXISTS login_attempt_ip ON login_attempts(ip,'
                'attempted_at);\n'
                '                CREATE TABLE IF NOT EXISTS account_settings(\n'
                '                    account_id TEXT NOT NULL REFERENCES accounts(id), key TEXT NOT NULL,\n'
                '                    version INTEGER NOT NULL, data TEXT NOT NULL,\n'
                '                    PRIMARY KEY(account_id,key));\n'
                '            '
            )
            if 'library' not in {row[1] for row in db.execute('PRAGMA table_info(accounts)')}:
                db.execute("ALTER TABLE accounts ADD COLUMN library TEXT NOT NULL DEFAULT 'library'")
        self.path.chmod(0o600)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA synchronous=FULL')
        try:
            yield db
        finally:
            db.close()

    def list(self):
        with self.connection() as db:
            return [dict(row) for row in db.execute(_ACCOUNT_INVENTORY)]

    def create(self, username: str, password: str, *, account_id=None):
        username = username.strip().lower()
        if not username or len(username) > 100 or any(c.isspace() for c in username):
            fail('ACCOUNT_INVALID', 'Use a username without spaces, up to 100 characters.')
        encoded = password_hash(password)
        aid = account_id or identity('account_')
        with self.connection() as db:
            try:
                db.execute(
                    'INSERT INTO accounts(id,username,password_hash,enabled,created_at) VALUES(?,?,?,?,?)',
                    (aid, username, encoded, 1, time.time()),
                )
            except sqlite3.IntegrityError:
                fail('ACCOUNT_EXISTS', 'That account already exists.', 409)
        return aid

    def reset(self, username: str, password: str):
        encoded = password_hash(password)
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT id FROM accounts WHERE username=?', (username.lower(),)).fetchone()
            if not row:
                fail('ACCOUNT_MISSING', 'The account does not exist.', 404)
            db.execute('UPDATE accounts SET password_hash=? WHERE id=?', (encoded, row['id']))
            db.execute('DELETE FROM credentials WHERE account_id=?', (row['id'],))
            db.execute(
                'UPDATE agent_grants SET revoked_at=? WHERE account_id=? AND revoked_at IS NULL',
                (time.time(), row['id']),
            )
            db.commit()

    def login(self, username: str, password: str, ip: str):
        # Earlier releases counted successful sign-ins too. Those rows expire under their old keys.
        username = username.strip().lower()
        address_key = 'failed:' + ip
        target_key = 'failed-user:' + ip + '/' + hashlib.sha256(username.encode()).hexdigest()
        keys = (address_key, target_key)
        # Keep concurrent sign-ins from checking the same budget without holding a SQLite write lock during
        # scrypt.
        with self._login_locks_guard:
            address_lock = self._login_locks.setdefault(address_key, threading.Lock())
        with address_lock, self.connection() as db:
            cutoff = time.time() - _LOGIN_WINDOW_SECONDS
            exhausted = db.execute(
                'SELECT 1 FROM login_attempts WHERE ip IN (?,?) AND attempted_at>=? '
                'GROUP BY ip HAVING count(*)>=?',
                (*keys, cutoff, _LOGIN_FAILURE_LIMIT),
            ).fetchone()
            if exhausted:
                fail('LOGIN_RATE_LIMIT', 'Too many sign-in attempts. Try again in fifteen minutes.', 429)
            db.execute('DELETE FROM login_attempts WHERE attempted_at<?', (cutoff,))
            row = db.execute(
                'SELECT id,password_hash,enabled FROM accounts WHERE username=?', (username,)
            ).fetchone()
            if password_matches(password, row['password_hash'] if row else '') and row and row['enabled']:
                db.execute('DELETE FROM login_attempts WHERE ip IN (?,?)', keys)
                return self.issue(row['id'], 'session', days=SESSION_DAYS)
            stamp = time.time()
            db.execute(
                'INSERT INTO login_attempts VALUES(?,?),(?,?)', (address_key, stamp, target_key, stamp)
            )
        fail('LOGIN_FAILED', 'The username or password is incorrect.', 401)

    def issue(self, account_id: str, kind='agent', *, days=30):
        if kind not in {'agent', 'session'}:
            fail('TOKEN_INVALID', 'Unknown credential type.')
        token = secrets.token_urlsafe(32)
        with self.connection() as db:
            db.execute('DELETE FROM credentials WHERE expires_at<?', (time.time(),))
            db.execute(
                'INSERT INTO credentials VALUES(?,?,?,?)',
                (hashlib.sha256(token.encode()).hexdigest(), account_id, kind, time.time() + days * 86400),
            )
        return token

    def existing_library(self, account_id: str, library: str) -> Path:
        if (
            not isinstance(library, str)
            or not library
            or library in {'.', '..'}
            or any(c in '/\\' or ord(c) < 32 or ord(c) == 127 for c in library)
        ):
            fail('LIBRARY_INVALID', 'Choose an existing account library.')
        libraries = (self.directory / 'accounts').resolve()
        owner = (libraries / account_id).resolve()
        if owner != libraries / account_id:
            fail('ACCOUNT_INVALID', 'The account library path is invalid.')
        database = owner / library / 'kanava.sqlite3'
        if not database.is_file() or not database.resolve().is_relative_to(owner):
            fail('LIBRARY_MISSING', 'The named account library does not exist.', 404)
        return database.parent

    @staticmethod
    def _agent_metadata(row):
        return {key: row[key] for key in ('id', 'label', 'library', 'created_at', 'last_used_at')} | {
            'kind': 'agent',
            'expires_at': None,
            'persistent': True,
        }

    @staticmethod
    def _audit_access(db, audit, kind, account_id, *, library=None, project_id=None, target_id=None):
        if audit is not None:
            actor, credential_id = audit
            db.execute(
                (
                    'INSERT INTO access_audit\n'
                    '                (kind,actor,account_id,credential_id,library,project_id,target_id,'
                    'created_at) VALUES(?,?,?,?,?,?,?,?)'
                ),
                (kind, actor, account_id, credential_id, library, project_id, target_id, time.time()),
            )

    def issue_agent(self, account_id: str, *, label: str, library: str, persistent: bool = False):
        """Create an explicitly persistent agent grant; only this return contains its secret."""
        if persistent is not True:
            fail(
                'PERSISTENCE_REQUIRED',
                'Explicitly authorize a persistent agent credential, valid until revoked.',
            )
        if (
            not isinstance(label, str)
            or not label.strip()
            or len(label) > 160
            or any(ord(c) < 32 for c in label)
        ):
            fail('AGENT_LABEL_INVALID', 'Use a nonblank agent label of up to 160 characters.')
        stamp, token = time.time(), secrets.token_urlsafe(32)
        grant = {
            'id': identity('agent_credential_'),
            'account_id': account_id,
            'label': label.strip(),
            'library': library,
            'created_at': stamp,
            'last_used_at': None,
            'revoked_at': None,
        }
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            account = db.execute('SELECT enabled FROM accounts WHERE id=?', (account_id,)).fetchone()
            if not account:
                fail('ACCOUNT_MISSING', 'The account does not exist.', 404)
            if not account['enabled']:
                fail('ACCOUNT_DISABLED', 'The account is disabled.', 403)
            self.existing_library(account_id, library)
            db.execute(
                'INSERT INTO agent_grants(id,account_id,library,label,hash,created_at) VALUES(?,?,?,?,?,?)',
                (
                    grant['id'],
                    account_id,
                    library,
                    grant['label'],
                    hashlib.sha256(token.encode()).hexdigest(),
                    stamp,
                ),
            )
            db.commit()
        return {'token': token, 'account_id': account_id, 'credential': self._agent_metadata(grant)}

    @staticmethod
    def _legacy_agents(db, account_id):
        return db.execute(
            '''SELECT hash,expires_at FROM credentials WHERE account_id=? AND kind='agent' AND expires_at>?
            ORDER BY expires_at,hash''',
            (account_id, time.time()),
        )

    def list_agents(self, account_id: str, *, audit=None):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            agents = [
                self._agent_metadata(row) | {'revoked_at': row['revoked_at']}
                for row in db.execute(
                    'SELECT * FROM agent_grants WHERE account_id=? ORDER BY created_at,id', (account_id,)
                )
            ]
            agents.extend(
                {
                    'id': _legacy_agent_id(row['hash']),
                    'kind': 'agent',
                    'persistent': False,
                    'expires_at': row['expires_at'],
                }
                for row in self._legacy_agents(db, account_id)
            )
            self._audit_access(db, audit, 'agent.credentials_listed', account_id)
            db.commit()
            return agents

    def revoke_agent(self, account_id: str, credential_id: str, *, audit=None):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            updated = db.execute(
                'UPDATE agent_grants SET revoked_at=COALESCE(revoked_at,?) WHERE id=? AND account_id=?',
                (time.time(), credential_id, account_id),
            )
            if not updated.rowcount:
                legacy_hash = next(
                    (
                        row['hash']
                        for row in self._legacy_agents(db, account_id)
                        if _legacy_agent_id(row['hash']) == credential_id
                    ),
                    None,
                )
                if legacy_hash is None:
                    fail(
                        'AGENT_CREDENTIAL_MISSING',
                        'The agent credential does not exist in this account.',
                        404,
                    )
                db.execute(
                    "DELETE FROM credentials WHERE hash=? AND account_id=? AND kind='agent'",
                    (legacy_hash, account_id),
                )
            self._audit_access(db, audit, 'agent.credential_revoked', account_id, target_id=credential_id)
            db.commit()
        return {'credential_id': credential_id, 'revoked': True}

    def identify(self, token: str, kind: str):
        token_hash, stamp = hashlib.sha256(token.encode()).hexdigest(), time.time()
        with self.connection() as db:
            row = db.execute(
                '''SELECT a.id,a.username,a.library,c.expires_at FROM credentials c
                JOIN accounts a ON a.id=c.account_id
                WHERE c.hash=? AND c.kind=? AND c.expires_at>? AND a.enabled=1''',
                (token_hash, kind, stamp),
            ).fetchone()
            if row:
                account = {key: row[key] for key in ('id', 'username', 'library')}
                if kind == 'agent':
                    return account | {'legacy_credential_id': _legacy_agent_id(token_hash)}
                if row['expires_at'] < stamp + SESSION_SECONDS - _SESSION_RENEWAL:
                    # In use: the sign-in runs SESSION_DAYS from now; the caller renews its cookie to match.
                    db.execute(
                        '''UPDATE credentials SET expires_at=?
                        WHERE hash=? AND kind='session' AND expires_at>?''',
                        (stamp + SESSION_SECONDS, token_hash, stamp),
                    )
                    account['renewed'] = True
                return account
            if kind != 'agent':
                return None
            grant = db.execute(
                '''SELECT g.*,a.username FROM agent_grants g JOIN accounts a ON a.id=g.account_id
                WHERE g.hash=? AND g.revoked_at IS NULL AND a.enabled=1''',
                (token_hash,),
            ).fetchone()
            if not grant:
                return None
            try:
                self.existing_library(grant['account_id'], grant['library'])
            except (KanavaError, ValueError, OSError):
                return None
            # Coarsen activity bookkeeping; every request still checks revocation.
            if grant['last_used_at'] is None or grant['last_used_at'] < stamp - 60:
                db.execute(
                    'UPDATE agent_grants SET last_used_at=? WHERE id=? AND revoked_at IS NULL',
                    (stamp, grant['id']),
                )
                grant = dict(grant) | {'last_used_at': stamp}
            return {
                'id': grant['account_id'],
                'username': grant['username'],
                'library': grant['library'],
                'credential': self._agent_metadata(grant),
            }

    def revoke(self, token: str):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            token_hash = hashlib.sha256(token.encode()).hexdigest()
            db.execute('DELETE FROM credentials WHERE hash=?', (token_hash,))
            db.execute(
                'UPDATE agent_grants SET revoked_at=COALESCE(revoked_at,?) WHERE hash=?',
                (time.time(), token_hash),
            )
            db.commit()

    def restore_identities(self, entries):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            for entry in entries:
                # Passwords and tokens never enter the backup repo. Operator resets login after recovery.
                db.execute(
                    'INSERT INTO accounts VALUES(?,?,?,?,?,?)',
                    (
                        entry['id'],
                        entry['username'],
                        'reset-required',
                        entry['enabled'],
                        entry['created_at'],
                        entry.get('library', 'library'),
                    ),
                )
                for key, setting in entry.get('settings', {}).items():
                    db.execute(
                        'INSERT INTO account_settings VALUES(?,?,?,?)',
                        (entry['id'], key, setting['version'], json_bytes(setting['data']).decode()),
                    )
            db.commit()

    def setting(self, account_id, key, default=None):
        with self.connection() as db:
            row = db.execute(
                'SELECT data,version FROM account_settings WHERE account_id=? AND key=?', (account_id, key)
            ).fetchone()
        return (json.loads(row['data']), row['version']) if row else (default, 0)

    def save_setting(self, account_id, key, data, expected_version):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute(
                'SELECT version FROM account_settings WHERE account_id=? AND key=?', (account_id, key)
            ).fetchone()
            version = row['version'] if row else 0
            if version != expected_version:
                fail('REVISION_CONFLICT', 'Settings changed in another window.', 409)
            db.execute(
                'INSERT INTO account_settings VALUES(?,?,?,?) ON CONFLICT(account_id,key) '
                'DO UPDATE SET version=excluded.version,data=excluded.data',
                (account_id, key, version + 1, json_bytes(data).decode()),
            )
            db.commit()
        return version + 1

    def adopt_setting(self, account_id, key):
        """Take up, once, a setting the account's selected library kept before it was the account's."""
        if self.setting(account_id, key)[1]:
            return
        with self.connection() as db:
            library = db.execute('SELECT library FROM accounts WHERE id=?', (account_id,)).fetchone()
        try:
            database = self.existing_library(account_id, library['library'] if library else 'library')
        except KanavaError:
            return  # A new account has no library yet.
        with closing(
            sqlite3.connect((database / 'kanava.sqlite3').as_uri() + '?mode=ro', uri=True, timeout=30)
        ) as kept:
            if not kept.execute("SELECT 1 FROM sqlite_master WHERE name='settings'").fetchone():
                return
            row = kept.execute(
                "SELECT version,data FROM settings WHERE scope='global' AND key=?", (key,)
            ).fetchone()
        if row:
            with self.connection() as db:
                db.execute('INSERT OR IGNORE INTO account_settings VALUES(?,?,?,?)', (account_id, key, *row))

    def select_library(self, account_id, name):
        with self.connection() as db:
            db.execute('UPDATE accounts SET library=? WHERE id=?', (name, account_id))

    def project_editors(self, owner_id, library, project_id, *, audit=None):
        with self.connection() as db:
            editors = [
                dict(row)
                for row in db.execute(
                    '''
                SELECT a.id,a.username,a.enabled FROM project_editors e JOIN accounts a ON a.id=e.member_id
                WHERE e.owner_id=? AND e.owner_library=? AND e.project_id=? ORDER BY a.username
            ''',
                    (owner_id, library, project_id),
                )
            ]
            self._audit_access(
                db, audit, 'project.editors_listed', owner_id, library=library, project_id=project_id
            )
            return editors

    def project_people(self, owner_id, library, project_id):
        (
            """Who can open a project, by account: its owner and its editors, each while their account is """
            "enabled. Only\n"
            "their usernames are ever shown, to name another person's work in the project (people.py)."
        )
        with self.connection() as db:
            return {
                row['id']: row['username']
                for row in db.execute(
                    '''
                SELECT id,username FROM accounts WHERE id=? AND enabled=1
                UNION SELECT a.id,a.username FROM project_editors e JOIN accounts a ON a.id=e.member_id
                WHERE e.owner_id=? AND e.owner_library=? AND e.project_id=? AND a.enabled=1
            ''',
                    (owner_id, owner_id, library, project_id),
                )
            }

    def agent_grant(self, credential_id):
        """
        The account and label of an agent grant, revoked or not, or None: to say which agent did something, by
        the label its account gave it (people.py).
        """
        with self.connection() as db:
            row = db.execute(
                'SELECT account_id,label FROM agent_grants WHERE id=?', (credential_id,)
            ).fetchone()
            return {'account_id': row['account_id'], 'label': row['label']} if row else None

    @staticmethod
    def _project_member(db, owner_id, username):
        member = db.execute(
            'SELECT id,library FROM accounts WHERE username=? AND enabled=1', (username.strip().lower(),)
        ).fetchone()
        if not member or member['id'] == owner_id:
            fail('PROJECT_EDITOR_INVALID', 'Enter the username of another active Kanava account.', 404)
        return dict(member)

    def project_member(self, owner_id, username):
        with self.connection() as db:
            return self._project_member(db, owner_id, username)

    def add_project_editor(self, owner_id, library, project_id, username, *, member_library=None, audit=None):
        """Grant access in the member's selected library, which a repeated grant moves the access to."""
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            member = self._project_member(db, owner_id, username)
            if member_library is not None and member['library'] != member_library:
                fail(
                    'PROJECT_EDITOR_CONFLICT',
                    'This account switched libraries while access was being added. Try again.',
                    409,
                )
            try:
                db.execute(
                    (
                        'INSERT INTO project_editors VALUES(?,?,?,?,?)\n'
                        '                    ON CONFLICT(owner_id,owner_library,project_id,member_id) DO '
                        'UPDATE SET member_library=excluded.member_library'
                    ),
                    (owner_id, library, project_id, member['id'], member['library']),
                )
            except sqlite3.IntegrityError:
                fail(
                    'PROJECT_EDITOR_CONFLICT',
                    'This account already has access to a project with this identity.',
                    409,
                )
            self._audit_access(
                db,
                audit,
                'project.editor_added',
                owner_id,
                library=library,
                project_id=project_id,
                target_id=member['id'],
            )
            db.commit()

    def remove_project_editor(self, owner_id, library, project_id, member_id, *, audit=None):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            removed = db.execute(
                '''DELETE FROM project_editors WHERE owner_id=? AND owner_library=? AND project_id=?
                AND member_id=? RETURNING member_id''',
                (owner_id, library, project_id, member_id),
            ).fetchone()
            self._audit_access(
                db,
                audit,
                'project.editor_removed',
                owner_id,
                library=library,
                project_id=project_id,
                target_id=removed['member_id'] if removed else None,
            )
            db.commit()

    def shared_projects(self, member_id, library):
        with self.connection() as db:
            return [
                dict(row)
                for row in db.execute(
                    '''
                SELECT e.owner_id,e.owner_library,e.project_id,a.username AS owner
                FROM project_editors e JOIN accounts a ON a.id=e.owner_id
                WHERE e.member_id=? AND e.member_library=? AND a.enabled=1
                ORDER BY e.owner_id,e.owner_library,e.project_id
            ''',
                    (member_id, library),
                )
            ]

    def backup_identities(self):
        with self.connection() as db:
            db.execute('BEGIN')
            accounts = [dict(row) for row in db.execute(_ACCOUNT_INVENTORY)]
            settings = defaultdict(dict)
            for row in db.execute('SELECT * FROM account_settings ORDER BY account_id,key'):
                settings[row['account_id']][row['key']] = {
                    'version': row['version'],
                    'data': json.loads(row['data']),
                }
            for account in accounts:
                if account['id'] in settings:
                    account['settings'] = settings[account['id']]
            editors = [
                dict(row)
                for row in db.execute(
                    'SELECT * FROM project_editors ORDER BY owner_id,owner_library,project_id,member_id'
                )
            ]
            return accounts, editors

    def restore_project_access(self, entries):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            db.executemany(
                (
                    'INSERT INTO project_editors VALUES(:owner_id,:owner_library,:project_id,:member_id,'
                    ':member_library)'
                ),
                entries,
            )
            db.commit()


class AccountSettings:
    """One account's own settings, for the libraries that belong to it."""

    def __init__(self, accounts, account_id):
        self.accounts, self.account_id = accounts, account_id

    def read(self, key, default=None):
        return self.accounts.setting(self.account_id, key, default)

    def save(self, key, data, expected_version):
        return self.accounts.save_setting(self.account_id, key, data, expected_version)
