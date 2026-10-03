"""Invite-only identities and revocable credentials, separate from translation libraries."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .errors import fail
from .storage import identity

_PASSWORD_SLOTS = threading.BoundedSemaphore(2)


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
        with self.connection() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS accounts(
                    id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL, enabled INTEGER NOT NULL, created_at REAL NOT NULL, library TEXT NOT NULL DEFAULT 'library');
                CREATE TABLE IF NOT EXISTS credentials(
                    hash TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id),
                    kind TEXT NOT NULL, expires_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS login_attempts(ip TEXT NOT NULL, attempted_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS login_attempt_ip ON login_attempts(ip,attempted_at);
            ''')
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
            return [dict(row) for row in db.execute('SELECT id,username,enabled,created_at,library FROM accounts ORDER BY id')]

    def create(self, username: str, password: str, *, account_id=None):
        username = username.strip().lower()
        if not username or len(username) > 100 or any(c.isspace() for c in username):
            fail('ACCOUNT_INVALID', 'Use a username without spaces, up to 100 characters.')
        encoded = password_hash(password)
        aid = account_id or identity('account_')
        with self.connection() as db:
            try:
                db.execute('INSERT INTO accounts(id,username,password_hash,enabled,created_at) VALUES(?,?,?,?,?)', (aid, username, encoded, 1, time.time()))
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
            db.commit()

    def login(self, username: str, password: str, ip: str):
        stamp = time.time()
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM login_attempts WHERE attempted_at<?', (stamp - 900,))
            keys = ['ip:' + ip, 'user:' + username.strip().lower()]
            attempts = [db.execute('SELECT count(*) FROM login_attempts WHERE ip=?', (key,)).fetchone()[0] for key in keys]
            if max(attempts) >= 10:
                fail('LOGIN_RATE_LIMIT', 'Too many sign-in attempts. Try again in fifteen minutes.', 429)
            db.executemany('INSERT INTO login_attempts VALUES(?,?)', [(key, stamp) for key in keys])
            row = db.execute('SELECT * FROM accounts WHERE username=?', (username.strip().lower(),)).fetchone()
            db.commit()
        if not password_matches(password, row['password_hash'] if row else '') or not row or not row['enabled']:
            fail('LOGIN_FAILED', 'The username or password is incorrect.', 401)
        return self.issue(row['id'], 'session', days=7)

    def issue(self, account_id: str, kind='agent', *, days=30):
        if kind not in {'agent', 'session'}:
            fail('TOKEN_INVALID', 'Unknown credential type.')
        token = secrets.token_urlsafe(32)
        with self.connection() as db:
            db.execute('DELETE FROM credentials WHERE expires_at<?', (time.time(),))
            db.execute('INSERT INTO credentials VALUES(?,?,?,?)',
                       (hashlib.sha256(token.encode()).hexdigest(), account_id, kind, time.time() + days * 86400))
        return token

    def identify(self, token: str, kind: str):
        with self.connection() as db:
            row = db.execute('''SELECT a.id,a.username,a.library FROM credentials c JOIN accounts a ON a.id=c.account_id
                WHERE c.hash=? AND c.kind=? AND c.expires_at>? AND a.enabled=1''',
                (hashlib.sha256(token.encode()).hexdigest(), kind, time.time())).fetchone()
            return dict(row) if row else None

    def revoke(self, token: str):
        with self.connection() as db:
            db.execute('DELETE FROM credentials WHERE hash=?', (hashlib.sha256(token.encode()).hexdigest(),))

    def restore_identities(self, entries):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            for entry in entries:
                # Passwords and tokens never enter the backup repo. Operator resets login after recovery.
                db.execute('INSERT INTO accounts VALUES(?,?,?,?,?,?)',
                           (entry['id'], entry['username'], 'reset-required', entry['enabled'], entry['created_at'], entry.get('library', 'library')))
            db.commit()

    def select_library(self, account_id, name):
        with self.connection() as db:
            db.execute('UPDATE accounts SET library=? WHERE id=?', (name, account_id))
