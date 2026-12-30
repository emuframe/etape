"""Design 76 (76.3-76.6): the users, roles and live credentials of the
management API, in one SQLite file of the server
(etape-state/admin/etape-users.db, beside the admin journal of 74c).

Passwords are kept as scrypt hashes (salt of their own; never stored, never
recoverable).  A login gives a session: a random key that ends after 30
minutes unused and 12 hours in any case; a GET the web sends on its own
(X-ETAPE-Background: 1, no user activity) is not a use.  A service key (for the tools and
scripts) made with the server's tool has no end and is revoked by hand;
one a user makes for itself from the web (block 2, "my API keys") has a
name and ends after 1 to 365 days, and the user lists and revokes its own.  Both are kept by their SHA-256
only: a copy of the file gives no live credential.  Five failed logins in a
row from one address lock the user from there for 15 minutes; fifty from
anywhere, for everyone for 5 (D84, below).

A role is a set of permissions; every route of the API names one (76.5).
While the file has no user the API keeps the single token of 53b (76.6).
"""
import contextlib
from dataclasses import dataclass
import hashlib
import hmac
import logging
import os
import re
import secrets
import sqlite3
import threading
import time

from per_drive_bounded import NotNow
import per_drive_fence as fence
import per_drive_storage
from per_drive_ownership import Turn
import per_drive_reading as reading

PERMISSIONS = frozenset({
    'read', 'audit.read', 'adminlog.read', 'volume.scratch', 'volume.replace', 'volume.add',
    'volume.verify',                    # design 100: read an image against its ledger
    'volume.cloud',                     # design 146: copy, recall and evict; stop the copies
    'library.create', 'library.change', 'library.delete', 'user.manage',
    'server.manage'})                   # 76.12: the registered servers
ROLES = {
    'consulta': frozenset({'read'}),
    'operador': frozenset({'read', 'audit.read', 'volume.scratch', 'volume.replace',
                           'volume.verify', 'volume.cloud'}),
    'admin-librerias': frozenset({'read', 'audit.read', 'adminlog.read', 'volume.add',
                                  'volume.verify', 'volume.cloud', 'library.create',
                                  'library.change', 'library.delete'}),
    # 76.4: separation of duties, the security administrator touches no tape.
    'admin-seguridad': frozenset({'read', 'adminlog.read', 'user.manage', 'server.manage'}),
    'auditor': frozenset({'read', 'audit.read', 'adminlog.read', 'volume.verify'}),
}
SECURITY_ROLE = 'admin-seguridad'
NAME = re.compile(r'[a-z0-9][a-z0-9._-]{0,31}')
MIN_PASSWORD = 12
# D84 (#340): one source can no longer lock an account for everyone.
# LOCK_AFTER failed logins of a user from one address lock that user from
# that address (in memory); SOURCE_AFTER from one address, whatever the
# users, throttle the address (429), SOURCE_SECONDS doubled each time up
# to SOURCE_MAX; GLOBAL_AFTER of a user from anywhere lock it for everyone
# GLOBAL_SECONDS (the users table, a second line).  `unlock` clears them.
LOCK_AFTER = 5
LOCK_SECONDS = 15 * 60
SOURCE_AFTER = 20
SOURCE_SECONDS = 15 * 60
SOURCE_MAX = 4 * 3600
GLOBAL_AFTER = 50
GLOBAL_SECONDS = 5 * 60
_THROTTLE_KEEP = 4096                   # entries kept before the stale ones go
IDLE_SECONDS = 30 * 60
SESSION_SECONDS = 12 * 3600
# Block 2: the keys a user makes for itself (web, "my API keys").
KEY_DAYS_DEFAULT = 90
KEY_DAYS_MAX = 365
KEYS_PER_USER = 10                      # live self-made keys of one user
KEY_LABEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9 ._:/()+-]{0,63}')
KEY_ID_LENGTH = 12                      # the first hex digits of the key's SHA-256
# scrypt n=2^15, r=8: 32 MiB a hash, about 0.1 s.
_SCRYPT = dict(n=2 ** 15, r=8, p=1, dklen=32, maxmem=64 * 1024 * 1024)
_TOUCH_EVERY = 60.0                     # last_used is written at most once a minute
# D101 (#363): at most HASHES_AT_ONCE scrypt computations at once (32 MiB
# each): D85's 32 connections, all unauthenticated logins, would hold 1 GiB
# in the process that serves the tapes.  One that waits longer than
# HASH_WAIT seconds is refused, 503, before it allocates anything.
HASHES_AT_ONCE = 2
HASH_WAIT = 10.0
_HASHES = threading.BoundedSemaphore(HASHES_AT_ONCE)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    name TEXT PRIMARY KEY,
    hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    failures INTEGER NOT NULL DEFAULT 0,
    locked_until REAL NOT NULL DEFAULT 0,
    created REAL NOT NULL,
    changed REAL NOT NULL);
CREATE TABLE IF NOT EXISTS roles (
    name TEXT NOT NULL REFERENCES users(name),
    role TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT 'server',
    PRIMARY KEY (name, role, scope));
CREATE TABLE IF NOT EXISTS credentials (
    digest TEXT PRIMARY KEY,
    name TEXT NOT NULL REFERENCES users(name),
    kind TEXT NOT NULL,
    created REAL NOT NULL,
    last_used REAL NOT NULL,
    expires REAL);
"""
# Block 2: a key's name (self-made keys); added to a database made before.
_COLUMNS = (('credentials', 'label', 'TEXT'),)


class AuthError(Exception):
    def __init__(self, status, message, retry_after=None, lock=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.retry_after = retry_after  # seconds, for Retry-After (429, 423)
        # 423: 'address' (LOCK_AFTER from this address, in memory) or
        # 'user' (GLOBAL_AFTER from anywhere, for everyone, in the table).
        self.lock = lock


class DatabaseAway(AuthError):
    """D245: the users database does not answer, or gives an error, now.  It is
    never a reason to let anybody in, nor a refusal of who asks: 503."""

    def __init__(self):
        super().__init__(503, 'The users cannot be looked at now: the folder of the first '
                              'library, where they are, does not answer.  Try later (a change '
                              'asked for now may still be made when it answers)')


@dataclass(frozen=True)
class Principal:
    """Who is asking: a user (by a session or a service key), or the single
    token of 53b while there is no user (76.6)."""
    name: str
    roles: frozenset
    kind: str                           # session, key or token

    @property
    def permissions(self):
        return frozenset().union(*(ROLES.get(role, frozenset()) for role in self.roles))

    def can(self, permission):
        return permission in self.permissions


def token_principal(operator):
    """53b/74c: the single token can do everything; the journal keeps the
    name the operator typed."""
    return Principal(operator or '-', frozenset(ROLES), 'token')


def _scrypt(password, salt, n, r, p, dklen):
    """D101 (#363): one scrypt, at most HASHES_AT_ONCE at a time; AuthError
    503 after HASH_WAIT seconds without a turn."""
    if not _HASHES.acquire(timeout=HASH_WAIT):
        raise AuthError(503, 'Too many logins at once: try again in a moment')
    try:
        return hashlib.scrypt(password.encode('utf-8'), salt=salt, n=n, r=r, p=p,
                              dklen=dklen, maxmem=_SCRYPT['maxmem'])
    finally:
        _HASHES.release()


def hash_password(password):
    salt = secrets.token_bytes(16)
    key = _scrypt(password, salt, _SCRYPT['n'], _SCRYPT['r'], _SCRYPT['p'], _SCRYPT['dklen'])
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${salt.hex()}${key.hex()}"


def _check_password(password, stored):
    try:
        kind, n, r, p, salt, key = stored.split('$')
        if kind != 'scrypt':
            return False
        got = _scrypt(password, bytes.fromhex(salt), int(n), int(r), int(p),
                      len(bytes.fromhex(key)))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, bytes.fromhex(key))


# Checked against an unknown user too, so the time does not tell who exists.
_DUMMY = hash_password(secrets.token_urlsafe(16))


def _digest(credential):
    return hashlib.sha256(credential.encode('utf-8')).hexdigest()


def check_name(name):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise AuthError(400, 'A user name is 1 to 32 of a-z, 0-9, . _ - (a letter or digit first)')
    return name


def check_roles(roles):
    if (not isinstance(roles, (list, tuple, set, frozenset)) or not roles
            or any(role not in ROLES for role in roles)):
        raise AuthError(400, f'Roles are one or more of {", ".join(sorted(ROLES))}')
    return frozenset(roles)


def check_password(password):
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise AuthError(400, f'A password has {MIN_PASSWORD} characters at least')
    return password


JOURNAL_MODES = ('WAL', 'DELETE')


def _owner_only(path):
    """D132 (#406): the users database and its journal files 0600 on POSIX
    (SQLite makes -wal and -shm with the database's own mode), whatever
    the umask of the process that made them."""
    if not fence.POSIX:
        return
    for name in (str(path), *(str(path) + suffix for suffix in ('-wal', '-shm', '-journal'))):
        try:
            if os.stat(name).st_mode & 0o077:
                fence.restrict(name)
        except FileNotFoundError:
            continue


class _OneAtATime(Turn):
    """D211: the lock of a database that SQLite opens with none (nolock=1).
    It reads the file's change counter as each transaction begins, with a lock
    or without, so what another process wrote is seen."""
    def __enter__(self):
        try:
            return super().__enter__()
        except TimeoutError as exc:             # as SQLite says it, after as long
            raise sqlite3.OperationalError('database is locked') from exc


def _leave_wal(path):
    """D211: a database that a server on a local disk left in WAL mode, which
    SQLite does not open without its locks: its two version bytes (18 and 19
    of the file, 2 for WAL) are made 1, which is all there is to it when its
    -wal file is empty or gone."""
    try:
        with reading.open_read(path) as stream:
            if 2 not in stream.read(20)[18:]:
                return
    except FileNotFoundError:
        return
    wal = path.with_name(path.name + '-wal')
    found = reading.stat(wal)
    if found is not None and found.st_size:
        raise sqlite3.OperationalError(
            f'{path.name} has changes that are only in {wal.name}, of a server that did not end '
            'well: open it once where that server had it (etape_users.py list), and bring it again')
    with fence.open_write(path, 'r+b') as stream:
        stream.seek(18)
        stream.write(b'\1\1')
        stream.fsync()
    fence.remove(wal, missing_ok=True)


class UserStore:
    def __init__(self, path, clock=time.time, journal_mode='WAL'):
        # Design 103 (S3, HA2_DESIGN 4.2, D5): with "ha" the database is in
        # rollback-journal mode, DELETE (WAL needs shared memory, which a
        # network share does not give); its one writer is the holder.
        if journal_mode not in JOURNAL_MODES:
            raise ValueError(f'journal_mode is one of {", ".join(JOURNAL_MODES)}')
        self.clock = clock
        self.path = path
        # D245: in the API, who bounds the wait for the database
        # (per_drive_bounded.Bounded); a tool waits for it as long as it takes.
        self.orders = None
        self.some = None                # has_users(), as it was last seen; None, never
        # D84: failed logins by (user, address) and by address, in memory.
        self._throttle = threading.Lock()
        self._pairs = {}                # (name, address): [failures, locked_until]
        self._sources = {}              # address: [failures, blocked_until, next_seconds]
        fence.make_dir(path.parent, parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._keys_lock = threading.Lock()  # REV7 P3-2: count and insert of an own key together
        # D211: in an SMB folder mounted on Linux SQLite cannot use its own
        # locks: it takes none, and each read and each transaction has ours.
        self._turn = contextlib.nullcontext()
        database, uri = str(path), {}
        if per_drive_storage.own_shared_lock_refuses(
                per_drive_storage.describe(path.parent.resolve())):
            self._turn = _OneAtATime(path.with_name(path.name + '.lock'))
            journal_mode = 'DELETE'
            database, uri = path.absolute().as_uri() + '?nolock=1', {'uri': True}
        with self._turn:
            if uri:
                _leave_wal(path)
            self._open(database, uri, path, journal_mode)

    def _open(self, database, uri, path, journal_mode):
        # HA2 (design 103 phase 2): the database is opened and changed under
        # the write permit (per_drive_fence: sqlite_connect, sqlite_write).
        self._db = fence.sqlite_connect(database, path, timeout=5, isolation_level=None,
                                        check_same_thread=False, **uri)
        _owner_only(path)               # D132: before its journal files are made
        # A journal mode cannot change inside a transaction: these three
        # run as before, after one check.
        with fence.sqlite_write(self._db, transaction=False, path=path):
            mode = self._db.execute(f'PRAGMA journal_mode={journal_mode}').fetchone()[0]
            if journal_mode == 'DELETE' and str(mode).upper() != 'DELETE':
                # Still WAL (another connection holds it): never WAL on a share.
                self._db.close()
                raise sqlite3.OperationalError(f'users database journal mode {mode}, not DELETE')
            self._db.execute('PRAGMA foreign_keys=ON')
            self._db.executescript(_SCHEMA)
            for table, column, kind in _COLUMNS:
                have = {row[1] for row in self._db.execute(f'PRAGMA table_info({table})')}
                if column not in have:
                    self._db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {kind}')

    def close(self):
        with self._lock:
            self._db.close()

    def _asked(self, work):
        """work(), alone in the database; with `orders`, DatabaseAway when it
        does not end in time or its folder gives an error."""
        def alone():
            with self._lock, self._turn:
                return work()
        if self.orders is None:
            return alone()
        try:
            return self.orders.run(alone)
        except fence.Fenced:
            raise
        except (OSError, sqlite3.OperationalError) as exc:
            if not isinstance(exc, NotNow):             # that one is said once by orders
                logging.error('ETAPE users database: %s', exc)
            raise DatabaseAway() from exc

    def _rows(self, sql, *args):
        return self._asked(lambda: self._db.execute(sql, args).fetchall())

    def _write(self, *statements):
        """Statements (sql, args) in one transaction (BEGIN IMMEDIATE, any
        error a ROLLBACK, COMMIT), the permit checked before BEGIN and
        before COMMIT."""
        def write():
            with fence.sqlite_write(self._db, path=self.path):
                for sql, args in statements:
                    self._db.execute(sql, args)
        self._asked(write)

    # -- users -----------------------------------------------------------
    def has_users(self):
        """A user is never deleted: once there is one, it is asked no more
        (D245: every request of the API asks)."""
        if not self.some:
            if self._rows('SELECT 1 FROM users LIMIT 1'):
                self.some = True
            elif self.some is None:
                self.some = False
        return self.some

    def _user(self, name):
        rows = self._rows('SELECT name, hash, active, failures, locked_until FROM users '
                          'WHERE name = ?', name)
        return rows[0] if rows else None

    def roles_of(self, name):
        return frozenset(row[0] for row in self._rows('SELECT role FROM roles WHERE name = ?', name))

    def users(self):
        """Each user; "locked" while it is locked for everyone (the table,
        "lock" 'user') or from at least one address (D84, in this
        process's memory: "lock" 'address', "locked_addresses" how many);
        unlock() lifts both."""
        now = self.clock()
        with self._throttle:
            held = {}
            for (who, _), (_, until) in self._pairs.items():
                if until > now:
                    held[who] = held.get(who, 0) + 1
        out = []
        for name, active, locked, created, changed in self._rows(
                'SELECT name, active, locked_until, created, changed FROM users ORDER BY name'):
            keys = self._rows("SELECT COUNT(*) FROM credentials WHERE name = ? AND kind = 'key'",
                              name)[0][0]
            # The keys with no end are made only by the server's tool
            # (create_key): a user that has one is a tools account.
            tool_keys = self._rows("SELECT COUNT(*) FROM credentials WHERE name = ? "
                                   "AND kind = 'key' AND expires IS NULL", name)[0][0]
            lock = 'user' if locked > now else 'address' if name in held else None
            out.append({'name': name, 'active': bool(active), 'roles': sorted(self.roles_of(name)),
                        'locked': lock is not None, 'lock': lock,
                        'locked_addresses': held.get(name, 0), 'keys': keys,
                        'tool_keys': tool_keys, 'created': _iso(created), 'changed': _iso(changed)})
        return out

    def create_user(self, name, password, roles):
        check_name(name)
        roles = check_roles(roles)
        hashed = hash_password(check_password(password))
        if self._user(name) is not None:
            raise AuthError(409, f'User {name} exists')
        now = self.clock()
        self._write(('INSERT INTO users (name, hash, created, changed) VALUES (?, ?, ?, ?)',
                     (name, hashed, now, now)),
                    *(('INSERT INTO roles (name, role) VALUES (?, ?)', (name, role))
                      for role in sorted(roles)))

    def _known(self, name):
        check_name(name)
        if self._user(name) is None:
            raise AuthError(404, f'No user {name}')

    def set_roles(self, name, roles):
        self._known(name)
        roles = check_roles(roles)
        self._write(('DELETE FROM roles WHERE name = ?', (name,)),
                    *(('INSERT INTO roles (name, role) VALUES (?, ?)', (name, role))
                      for role in sorted(roles)),
                    ('UPDATE users SET changed = ? WHERE name = ?', (self.clock(), name)))

    def set_active(self, name, active):
        """A user is never deleted (its history stays in the journal); an
        inactive one has no live credential."""
        self._known(name)
        statements = [('UPDATE users SET active = ?, changed = ? WHERE name = ?',
                       (1 if active else 0, self.clock(), name))]
        if not active:
            statements.append(('DELETE FROM credentials WHERE name = ?', (name,)))
        self._write(*statements)

    def set_password(self, name, password):
        """A new password ends the user's sessions (not its service keys)."""
        self._known(name)
        hashed = hash_password(check_password(password))
        self._write(('UPDATE users SET hash = ?, failures = 0, locked_until = 0, changed = ? '
                     'WHERE name = ?', (hashed, self.clock(), name)),
                    ("DELETE FROM credentials WHERE name = ? AND kind = 'session'", (name,)))

    def unlock(self, name):
        self._known(name)
        self._write(('UPDATE users SET failures = 0, locked_until = 0 WHERE name = ?', (name,)))
        with self._throttle:            # D84: its locks from every address too
            for key in [k for k in self._pairs if k[0] == name]:
                del self._pairs[key]

    def _failed(self, name, address, now):
        """D84: a failed login from `address` (for `name`, None if no such
        user): the pair's count (LOCK_AFTER locks the user from that
        address) and the address's (SOURCE_AFTER throttles it, the time
        doubled each time up to SOURCE_MAX)."""
        with self._throttle:
            if len(self._pairs) + len(self._sources) > _THROTTLE_KEEP:
                for table in (self._pairs, self._sources):
                    for key in [k for k, v in table.items() if v[1] <= now and v[0] == 0]:
                        del table[key]
                    if len(table) > _THROTTLE_KEEP // 2:    # still too many: the oldest half
                        for key in list(table)[:len(table) // 2]:
                            del table[key]
            if name is not None:
                pair = self._pairs.setdefault((name, address), [0, 0.0])
                pair[0] += 1
                if pair[0] >= LOCK_AFTER:
                    pair[0], pair[1] = 0, now + LOCK_SECONDS
            source = self._sources.setdefault(address, [0, 0.0, SOURCE_SECONDS])
            source[0] += 1
            if source[0] >= SOURCE_AFTER:
                source[0], source[1] = 0, now + source[2]
                source[2] = min(source[2] * 2, SOURCE_MAX)

    def security_administrators(self, besides=None):
        """Active users with the security role, but `besides`."""
        return [row[0] for row in self._rows(
            'SELECT users.name FROM users JOIN roles ON roles.name = users.name '
            'WHERE users.active = 1 AND roles.role = ?', SECURITY_ROLE) if row[0] != besides]

    # -- credentials -----------------------------------------------------
    def login(self, name, password, client=None):
        """(session, Principal), or AuthError: 401 that does not tell the
        user from the password, 423 while locked (from that address, or
        for everyone), 429 while the address is throttled (D84)."""
        now = self.clock()
        address = client or '-'
        with self._throttle:
            source = self._sources.get(address)
            if source is not None and source[1] > now:
                raise AuthError(429, 'Too many failed logins from this address: try later',
                                retry_after=_seconds(source[1] - now))
        row = self._user(name) if isinstance(name, str) and NAME.fullmatch(name) else None
        if row is None or not row[2] or not isinstance(password, str):
            _check_password(password if isinstance(password, str) else '', _DUMMY)
            self._failed(None, address, now)
            raise AuthError(401, 'Wrong user or password')
        _, stored, _, failures, locked_until = row
        if locked_until > now:
            raise AuthError(423, 'The user is locked for a while: too many failed logins',
                            retry_after=_seconds(locked_until - now), lock='user')
        with self._throttle:
            pair = self._pairs.get((name, address))
            if pair is not None and pair[1] > now:
                raise AuthError(423, 'The user is locked for a while from this address: '
                                     'too many failed logins',
                                retry_after=_seconds(pair[1] - now), lock='address')
        if not _check_password(password, stored):
            self._failed(name, address, now)
            failures += 1
            if failures >= GLOBAL_AFTER:
                self._write(('UPDATE users SET failures = 0, locked_until = ? WHERE name = ?',
                             (now + GLOBAL_SECONDS, name)))
            else:
                self._write(('UPDATE users SET failures = ? WHERE name = ?', (failures, name)))
            raise AuthError(401, 'Wrong user or password')
        with self._throttle:
            self._pairs.pop((name, address), None)
            source = self._sources.get(address)
            if source is not None:
                source[0] = 0
        session = secrets.token_urlsafe(32)
        self._write(('UPDATE users SET failures = 0 WHERE name = ?', (name,)),
                    ('INSERT INTO credentials (digest, name, kind, created, last_used, expires) '
                     "VALUES (?, ?, 'session', ?, ?, ?)",
                     (_digest(session), name, now, now, now + SESSION_SECONDS)))
        return session, Principal(name, self.roles_of(name), 'session')

    def authenticate(self, credential, touch=True):
        """The Principal of a live session or service key, or AuthError 401.
        touch False (the web's background poll, X-ETAPE-Background): a
        session's last use is not renewed, so one left unattended ends after
        IDLE_SECONDS; a key's always is."""
        if not isinstance(credential, str) or not credential:
            raise AuthError(401, 'Missing credential')
        digest = _digest(credential)
        rows = self._rows('SELECT credentials.name, kind, last_used, expires, users.active '
                          'FROM credentials JOIN users ON users.name = credentials.name '
                          'WHERE digest = ?', digest)
        if not rows:
            raise AuthError(401, 'Wrong or ended credential')
        name, kind, last_used, expires, active = rows[0]
        now = self.clock()
        if not active:
            raise AuthError(401, 'Wrong or ended credential')
        if kind == 'session' and (now > expires or now - last_used > IDLE_SECONDS):
            self._write(('DELETE FROM credentials WHERE digest = ?', (digest,)))
            raise AuthError(401, 'The session has ended')
        if kind == 'key' and expires is not None and now > expires:
            # Block 2: an ended self-made key is refused, and kept (its
            # owner sees it ended in the list until revoking it).
            raise AuthError(401, 'The API key has expired')
        # HA2 2.2: a node without the write permit answers reads but
        # never touches last_used.
        if ((touch or kind != 'session') and now - last_used >= _TOUCH_EVERY
                and fence.permitted()):
            self._write(('UPDATE credentials SET last_used = ? WHERE digest = ?', (now, digest)))
        return Principal(name, self.roles_of(name), kind)

    def logout(self, credential):
        if isinstance(credential, str) and credential:
            self._write(("DELETE FROM credentials WHERE digest = ? AND kind = 'session'",
                         (_digest(credential),)))

    def create_key(self, name):
        """A new service key of user `name` (76.3), without an end: only
        the server's tool."""
        self._known(name)
        key = secrets.token_urlsafe(32)
        now = self.clock()
        self._write(('INSERT INTO credentials (digest, name, kind, created, last_used, expires) '
                     "VALUES (?, ?, 'key', ?, ?, NULL)", (_digest(key), name, now, now)))
        return key

    def create_own_key(self, name, label, days=None):
        """Block 2: a key the user makes for itself, with a name and an
        end (KEY_DAYS_DEFAULT days, 1 to KEY_DAYS_MAX), at most
        KEYS_PER_USER live ones.  (key, its description): the key itself
        is given only here, once; the server keeps its SHA-256."""
        self._known(name)
        if not isinstance(label, str) or not KEY_LABEL.fullmatch(label.strip()):
            raise AuthError(400, 'A key name is 1 to 64 of letters, digits, space and '
                                 '. _ : / ( ) + - (a letter or digit first)')
        label = label.strip()
        if days is None:
            days = KEY_DAYS_DEFAULT
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= KEY_DAYS_MAX:
            raise AuthError(400, f'A key lasts 1 to {KEY_DAYS_MAX} days')
        with self._keys_lock:
            live = [k for k in self.keys_of(name) if k['expires'] is not None and not k['expired']]
            if len(live) >= KEYS_PER_USER:
                raise AuthError(409, f'{KEYS_PER_USER} live API keys at most: revoke one first')
            now = self.clock()
            key = secrets.token_urlsafe(32)
            digest = _digest(key)
            expires = now + days * 86400
            self._write(('INSERT INTO credentials (digest, name, kind, created, last_used, '
                         "expires, label) VALUES (?, ?, 'key', ?, ?, ?, ?)",
                         (digest, name, now, 0.0, expires, label)))     # 0: never used
        return key, self._key_row(digest, label, now, None, expires, now)

    def revoke_own_keys(self, name):
        """REV7 P3-2: the keys the user made for itself (with an end); the
        tool's keys (no end) stay.  The number revoked."""
        self._known(name)
        with self._keys_lock:
            count = self._rows("SELECT COUNT(*) FROM credentials WHERE name = ? AND kind = 'key' "
                               'AND expires IS NOT NULL', name)[0][0]
            if count:
                self._write(("DELETE FROM credentials WHERE name = ? AND kind = 'key' "
                             'AND expires IS NOT NULL', (name,)))
        return count

    @staticmethod
    def _key_row(digest, label, created, last_used, expires, now):
        return {'id': digest[:KEY_ID_LENGTH], 'name': label, 'created': _iso(created),
                'last_used': _iso(last_used) if last_used is not None else None,
                'expires': _iso(expires) if expires is not None else None,
                'expired': expires is not None and now > expires}

    def keys_of(self, name):
        """The service keys of `name`, newest first: id (the first hex
        digits of the key's SHA-256, never the key), name, created, last
        used (None while never used), expires (None: made with the tool,
        no end) and whether it has ended."""
        self._known(name)
        now = self.clock()
        return [self._key_row(digest, label, created,
                              None if not last_used or last_used == created else last_used,
                              expires, now)
                for digest, label, created, last_used, expires in self._rows(
                    'SELECT digest, label, created, last_used, expires FROM credentials '
                    "WHERE name = ? AND kind = 'key' ORDER BY created DESC", name)]

    def revoke_key(self, name, key_id):
        """Block 2: one key of `name` by its id; AuthError 404 if none."""
        self._known(name)
        if not isinstance(key_id, str) or not re.fullmatch(f'[0-9a-f]{{{KEY_ID_LENGTH}}}', key_id):
            raise AuthError(404, 'No such API key')
        rows = self._rows("SELECT digest FROM credentials WHERE name = ? AND kind = 'key' "
                          'AND substr(digest, 1, ?) = ?', name, KEY_ID_LENGTH, key_id)
        if not rows:
            raise AuthError(404, 'No such API key')
        self._write(*(('DELETE FROM credentials WHERE digest = ?', (row[0],)) for row in rows))

    def revoke_keys(self, name):
        self._known(name)
        self._write(("DELETE FROM credentials WHERE name = ? AND kind = 'key'", (name,)))


def _iso(t):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(t))


def _seconds(delta):
    """Whole seconds to wait (Retry-After), at least 1."""
    return max(1, int(delta + 0.999))
