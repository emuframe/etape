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
anywhere, for everyone for 5 (D84, below).  The failures of one address never
keep out another user who comes from it (D269, below).

Design 182: a password that somebody else set, or one that is too old where the
configuration says so, opens a session that may only change it.

A role is a set of permissions; every route of the API names one (76.5).
While the file has no user the API keeps the single token of 53b (76.6).
"""
from collections import deque
import contextlib
from dataclasses import dataclass
import hashlib
import hmac
import logging
import os
import random
import re
import secrets
import sqlite3
import threading
import time
from typing import NamedTuple

from per_drive_bounded import NotNow
import per_drive_fence as fence
from per_drive_passwords import MIN_PASSWORD, PasswordRules, problem  # noqa: F401
import per_drive_storage
from per_drive_ownership import Turn
import per_drive_reading as reading

PERMISSIONS = frozenset({
    'read', 'audit.read', 'adminlog.read', 'volume.scratch', 'volume.replace', 'volume.add',
    'volume.verify',                    # design 100: read an image against its ledger
    'volume.cloud',                     # design 146: copy, recall and evict; stop the copies
    'alert.test',                       # design 175.6: a test message to where the alerts go
    'library.create', 'library.change', 'library.delete', 'user.manage',
    'server.manage'})                   # 76.12: the registered servers
ROLES = {
    'consulta': frozenset({'read'}),
    'operador': frozenset({'read', 'audit.read', 'volume.scratch', 'volume.replace',
                           'volume.verify', 'volume.cloud', 'alert.test'}),
    'admin-librerias': frozenset({'read', 'audit.read', 'adminlog.read', 'volume.add',
                                  'volume.verify', 'volume.cloud', 'library.create',
                                  'library.change', 'library.delete', 'alert.test'}),
    # 76.4: separation of duties, the security administrator touches no tape.
    'admin-seguridad': frozenset({'read', 'adminlog.read', 'user.manage', 'server.manage'}),
    'auditor': frozenset({'read', 'audit.read', 'adminlog.read', 'volume.verify'}),
}
SECURITY_ROLE = 'admin-seguridad'
NAME = re.compile(r'[a-z0-9][a-z0-9._-]{0,31}')
# D84 (#340): one source can no longer lock an account for everyone.
# LOCK_AFTER failed logins of a user from one address lock that user from
# that address (in memory); GLOBAL_AFTER of a user from anywhere lock it for
# everyone GLOBAL_SECONDS (the users table, a second line).  `unlock` clears
# them.
# D269 (#582): an address may be of many (a tunnel, a proxy, the bridge of a
# container), so its failures refuse nobody else.  What they would cost is
# bounded: a user that exists gives LOCK_AFTER hashes from it each LOCK_SECONDS,
# also when they are asked for at once, and after SOURCE_AFTER failures, for
# SOURCE_SECONDS, a name that does not exist gives none: its answer is only told
# to wait as long as one (AuthError.hold; design 182.3).
LOCK_AFTER = 5
LOCK_SECONDS = 15 * 60
SOURCE_AFTER = 20
SOURCE_SECONDS = 15 * 60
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
KEY_OVERLAP_MAX = 720                   # hours that a tool's old key may go on (design 182.6)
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
# D269: names that do not exist never have all the turns, wherever they come from.
_STRANGERS = threading.BoundedSemaphore(HASHES_AT_ONCE - 1)
_TOOK = deque(maxlen=32)                # the seconds of the last hashes, in their turn

BUSY = 'Too many logins at once: try again in a moment'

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
# Added to a database made before, and each with a value for the rows of a
# server that does not know it (design 182.8).  Block 2: a key's name (of one
# that its user made; NULL: made with the tool).  Design 182: whether somebody
# else set the password, when it was set, and of which password both speak
# (_which(): that server changes it and leaves them as they were); and when its
# locks were last lifted, which a server with them in memory reads.
_COLUMNS = (('credentials', 'label', 'TEXT'),
            ('users', 'must_change', 'INTEGER NOT NULL DEFAULT 0'),
            ('users', 'password_set', 'REAL'),
            ('users', 'password_of', 'TEXT'),
            ('users', 'unlocked', 'REAL NOT NULL DEFAULT 0'))


class AuthError(Exception):
    def __init__(self, status, message, retry_after=None, lock=None, hold=0):
        super().__init__(message)
        self.status = status
        # D269: the seconds that who answers waits first, or the time would
        # say that the password was not even looked at.
        self.hold = hold
        self.message = message
        self.retry_after = retry_after  # seconds, for Retry-After (429, 423)
        # 423: 'address' (LOCK_AFTER from this address, in memory) or
        # 'user' (GLOBAL_AFTER from anywhere, for everyone, in the table).
        self.lock = lock


class DatabaseAway(AuthError):
    """D245: the users database does not answer, or gives an error, now.  It is
    never a reason to let anybody in, nor a refusal of who asks: 503."""
    TEXT = ('The users cannot be looked at now: the folder of the first library, where they are, '
            'does not answer.  Try later (a change asked for now may still be made when it '
            'answers)')

    def __init__(self):
        super().__init__(503, self.TEXT)


class DatabaseDamaged(DatabaseAway):
    """D270: its file answers, and SQLite does not understand what is in it."""
    TEXT = ('The file of the users, etape-users.db, is damaged, and nobody can sign in.  Put it '
            'back from a copy, with the server stopped (administration guide, 7.2.2)')


@dataclass(frozen=True)
class Principal:
    """Who is asking: a user (by a session or a service key), or the single
    token of 53b while there is no user (76.6)."""
    name: str
    roles: frozenset
    kind: str                           # session, key or token
    key: dict = None                    # of a key: {id, name (None: made with the tool)}
    # Of a session: why its user has to change the password before anything
    # else, 'given' (somebody else set it) or 'expired'; None, it has not.
    change: str = None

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
        raise AuthError(503, BUSY)
    try:
        began = time.perf_counter()
        key = hashlib.scrypt(password.encode('utf-8'), salt=salt, n=n, r=r, p=p,
                             dklen=dklen, maxmem=_SCRYPT['maxmem'])
        _TOOK.append(time.perf_counter() - began)
        return key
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


def _which(hashed):
    """A name of the password with that hash, which has a salt of its own."""
    return _digest(hashed)[:16]


def check_name(name):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise AuthError(400, 'A user name is 1 to 32 of a-z, 0-9, . _ - (a letter or digit first)')
    return name


def check_roles(roles):
    if (not isinstance(roles, (list, tuple, set, frozenset)) or not roles
            or any(role not in ROLES for role in roles)):
        raise AuthError(400, f'Roles are one or more of {", ".join(sorted(ROLES))}')
    return frozenset(roles)


def check_password(password, name=None, rules=PasswordRules()):
    why = problem(password, name, rules)
    if why:
        raise AuthError(400, why)
    return password


class _User(NamedTuple):
    """A row of the table."""
    name: str
    hash: str
    active: int
    failures: int
    locked_until: float
    changed: float
    must_change: int
    password_set: float
    password_of: str
    unlocked: float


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
    def __init__(self, path, clock=time.time, journal_mode='WAL', rules=PasswordRules()):
        # Design 103 (S3, HA2_DESIGN 4.2, D5): with "ha" the database is in
        # rollback-journal mode, DELETE (WAL needs shared memory, which a
        # network share does not give); its one writer is the holder.
        if journal_mode not in JOURNAL_MODES:
            raise ValueError(f'journal_mode is one of {", ".join(JOURNAL_MODES)}')
        self.clock = clock
        self.path = path
        self.rules = rules
        # D245: in the API, who bounds the wait for the database
        # (per_drive_bounded.Bounded); a tool waits for it as long as it takes.
        self.orders = None
        self.some = None                # has_users(), as it was last seen; None, never
        self.damaged = False            # its file, since the start of this process
        # D84: failed logins by (user, address) and by address, in memory.
        self._throttle = threading.Condition()      # an attempt is over
        self._pairs = {}                # (name, address): [failures, locked until, in course]
        # D269: those of a name that is no user, apart: whoever sends many
        # names never puts a real lock out of the table.
        self._strangers = {}
        self._sources = {}              # address: [failures, no hash for a stranger until]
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
            try:
                if uri:
                    _leave_wal(path)
                self._open(database, uri, path, journal_mode)
            except sqlite3.DatabaseError as exc:
                if hasattr(self, '_db'):
                    self._db.close()            # it is to be set aside
                self._damage(exc)
                raise

    def _damage(self, exc):
        """DatabaseDamaged, said once in the log, if that is what this error of
        SQLite is; it stays so until the file is another."""
        if type(exc) is not sqlite3.DatabaseError:      # of what was asked, not of the file
            return
        said, self.damaged = self.damaged, True
        if not said:
            logging.error('ETAPE users database: %s: %s.  %s', self.path, exc,
                          DatabaseDamaged.TEXT)
        raise DatabaseDamaged() from exc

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
        try:
            return alone() if self.orders is None else self.orders.run(alone)
        except fence.Fenced:
            raise
        except (OSError, sqlite3.OperationalError) as exc:
            if self.orders is None:
                raise
            if not isinstance(exc, NotNow):             # that one is said once by orders
                logging.error('ETAPE users database: %s', exc)
            raise DatabaseAway() from exc
        except sqlite3.DatabaseError as exc:
            self._damage(exc)
            raise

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
        rows = self._rows(f'SELECT {", ".join(_User._fields)} FROM users WHERE name = ?', name)
        return _User(*rows[0]) if rows else None

    def roles_of(self, name):
        return frozenset(row[0] for row in self._rows('SELECT role FROM roles WHERE name = ?', name))

    def users(self):
        """Each user; "locked" while it is locked for everyone (the table,
        "lock" 'user') or from at least one address (D84, in this
        process's memory: "lock" 'address', "locked_addresses" how many);
        unlock() lifts both."""
        now = self.clock()
        with self._throttle:
            until = {}
            for (who, _), (_, end, _) in self._pairs.items():
                until.setdefault(who, []).append(end)
        out = []
        for created, *row in self._rows(
                f'SELECT created, {", ".join(_User._fields)} FROM users ORDER BY name'):
            user = _User(*row)
            name = user.name
            keys = self._rows("SELECT COUNT(*) FROM credentials WHERE name = ? AND kind = 'key'",
                              name)[0][0]
            # The keys without a name are made only by the server's tool
            # (create_key): a user that has one is a tools account.
            tool_keys = self._rows("SELECT COUNT(*) FROM credentials WHERE name = ? "
                                   "AND kind = 'key' AND label IS NULL", name)[0][0]
            held = sum(self._holds(end, user, now) for end in until.get(name, ()))
            lock = 'user' if user.locked_until > now else 'address' if held else None
            out.append({'name': name, 'active': bool(user.active),
                        'roles': sorted(self.roles_of(name)),
                        'locked': lock is not None, 'lock': lock,
                        'locked_addresses': held, 'keys': keys, 'tool_keys': tool_keys,
                        'change_password': self._change(user, now),
                        'created': _iso(created), 'changed': _iso(user.changed)})
        return out

    def _change(self, user, when):
        """Why the user has to change its password, if a session of it began
        then (Principal.change)."""
        known = user.password_of == _which(user.hash)
        if known and user.must_change:
            return 'given'
        since = user.password_set if known else user.changed
        if self.rules.days and when - since > self.rules.days * 86400:
            return 'expired'
        return None

    def create_user(self, name, password, roles, given=False):
        """given: who asks is not the user, who has to change the password."""
        check_name(name)
        roles = check_roles(roles)
        hashed = hash_password(check_password(password, name, self.rules))
        if self._user(name) is not None:
            raise AuthError(409, f'User {name} exists')
        now = self.clock()
        self._write(('INSERT INTO users (name, hash, created, changed, must_change, password_set, '
                     'password_of) VALUES (?, ?, ?, ?, ?, ?, ?)',
                     (name, hashed, now, now, int(given), now, _which(hashed))),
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

    def set_password(self, name, password, given=False):
        """A new password ends the user's sessions (not its service keys) and
        its locks.  given: who sets it is not the user, who has to change it."""
        self._known(name)
        hashed = hash_password(check_password(password, name, self.rules))
        now = self.clock()
        self._write(('UPDATE users SET hash = ?, failures = 0, locked_until = 0, changed = ?, '
                     'must_change = ?, password_set = ?, password_of = ?, unlocked = ? '
                     'WHERE name = ?',
                     (hashed, now, int(given), now, _which(hashed), now, name)),
                    ("DELETE FROM credentials WHERE name = ? AND kind = 'session'", (name,)))

    def unlock(self, name):
        """Lifts the locks of the user: in the table and, from every address,
        in this process; one that runs beside it reads `unlocked`."""
        self._known(name)
        self._write(('UPDATE users SET failures = 0, locked_until = 0, unlocked = ? '
                     'WHERE name = ?', (self.clock(), name)))
        with self._throttle:            # D84: its locks from every address too
            for key in [k for k in self._pairs if k[0] == name]:
                del self._pairs[key]
                self._sources.pop(key[1], None)

    @staticmethod
    def _holds(until, user, now):
        """Whether a lock of a name from an address still is: until then, or
        until somebody lifted that of the user (None: it is none) with the tool."""
        return until > now and (user is None or until - LOCK_SECONDS >= user.unlocked)

    @staticmethod
    def _entry(table, key, new, now):
        """The entry of a table of failures; one that is full gives up those
        that say nothing and, if they are few, the oldest half."""
        if key not in table and len(table) >= _THROTTLE_KEEP:
            for old in [k for k, (failures, until, *trying) in table.items()
                        if until <= now and not failures and not any(trying)]:
                del table[old]
            if len(table) > _THROTTLE_KEEP // 2:
                for old in list(table)[:len(table) // 2]:
                    del table[old]
        return table.setdefault(key, new)

    def _begin(self, name, address, user, stranger, now):
        """D84, D269: the count of a name from an address, with one attempt
        more in course; AuthError 423 while it is locked.  No more are looked at
        together than the failures that there may be: the next waits for the end
        of one, which may have been right."""
        table, end = self._strangers if stranger else self._pairs, time.monotonic() + HASH_WAIT
        with self._throttle:
            while True:
                count = self._entry(table, (name, address), [0, 0.0, 0], now)
                if self._holds(count[1], user, now):
                    raise AuthError(423, 'The user is locked for a while from this address: '
                                         'too many failed logins',
                                    retry_after=_seconds(count[1] - now), lock='address')
                if count[0] + count[2] < LOCK_AFTER:
                    count[2] += 1
                    return count
                left = end - time.monotonic()
                if left <= 0:
                    raise AuthError(503, BUSY)
                self._throttle.wait(left)

    def _end(self, count, address, now, right):
        """That attempt is over (right None: it was not looked at): the count of
        its name (LOCK_AFTER failures lock it from that address) and that of the
        address (after SOURCE_AFTER, no hash for a stranger)."""
        with self._throttle:
            count[2] -= 1
            self._throttle.notify_all()
            if right is None:
                return
            if right:
                count[0] = 0
                if address in self._sources:
                    self._sources[address][0] = 0
                return
            source = self._entry(self._sources, address, [0, 0.0], now)
            for one, after, seconds in ((count, LOCK_AFTER, LOCK_SECONDS),
                                        (source, SOURCE_AFTER, SOURCE_SECONDS)):
                one[0] += 1
                if one[0] >= after:
                    one[0], one[1] = 0, now + seconds

    def _look_at_nobody(self, password, address, now):
        """D269: a name that does not exist costs a hash, as one that does, only
        while its address has not failed much and no other such name has one: the
        seconds that the answer waits instead, or 0."""
        with self._throttle:
            flooded = self._sources.get(address, (0, 0.0))[1] > now
        if flooded or not _STRANGERS.acquire(blocking=False):
            return random.choice(_TOOK)
        try:
            _check_password(password, _DUMMY)
        finally:
            _STRANGERS.release()
        return 0

    def security_administrators(self, besides=None):
        """Active users with the security role, but `besides`."""
        return [row[0] for row in self._rows(
            'SELECT users.name FROM users JOIN roles ON roles.name = users.name '
            'WHERE users.active = 1 AND roles.role = ?', SECURITY_ROLE) if row[0] != besides]

    # -- credentials -----------------------------------------------------
    def login(self, name, password, client=None):
        """(session, Principal), or AuthError: 401 that does not tell the
        user from the password, 423 while locked (from that address, or
        for everyone).  A name that is no user is locked as one that is, so
        that a few attempts do not tell which are (D269).  The error may say
        how long its answer has to wait (AuthError.hold)."""
        now = self.clock()
        address = client or '-'
        password = password if isinstance(password, str) else ''
        named = isinstance(name, str) and NAME.fullmatch(name) is not None
        user = self._user(name) if named else None
        stranger = user is None or not user.active
        if not stranger and user.locked_until > now:
            raise AuthError(423, 'The user is locked for a while: too many failed logins',
                            retry_after=_seconds(user.locked_until - now), lock='user')
        count, right, hold = [0, 0.0, 1], None, 0
        if named:
            count = self._begin(name, address, user, stranger, now)
        try:
            if stranger:
                hold = self._look_at_nobody(password, address, now)
                right = False
            else:
                right = _check_password(password, user.hash)
        finally:
            self._end(count, address, now, right)
        if not right:
            if not stranger:
                self._write((
                    'UPDATE users SET '
                    'locked_until = CASE WHEN failures + 1 >= ? THEN ? ELSE locked_until END, '
                    'failures = CASE WHEN failures + 1 >= ? THEN 0 ELSE failures + 1 END '
                    'WHERE name = ?', (GLOBAL_AFTER, now + GLOBAL_SECONDS, GLOBAL_AFTER, name)))
            raise AuthError(401, 'Wrong user or password', hold=hold)
        session = secrets.token_urlsafe(32)
        self._write(('UPDATE users SET failures = 0 WHERE name = ?', (name,)),
                    # D268: those that ended without a logout, of any user.
                    ("DELETE FROM credentials WHERE kind = 'session' "
                     'AND (expires < ? OR last_used < ?)', (now, now - IDLE_SECONDS)),
                    # None if the password was changed, or the user disabled,
                    # while this one was looked at: that ended the sessions.
                    ('INSERT INTO credentials (digest, name, kind, created, last_used, expires) '
                     "SELECT ?, name, 'session', ?, ?, ? FROM users "
                     'WHERE name = ? AND hash = ? AND active = 1',
                     (_digest(session), now, now, now + SESSION_SECONDS, name, user.hash)))
        if not self._rows('SELECT 1 FROM credentials WHERE digest = ?', _digest(session)):
            raise AuthError(401, 'Wrong user or password')
        return session, Principal(name, self.roles_of(name), 'session',
                                  change=self._change(user, now))

    def authenticate(self, credential, touch=True):
        """The Principal of a live session or service key, or AuthError 401.
        touch False (the web's background poll, X-ETAPE-Background): a
        session's last use is not renewed, so one left unattended ends after
        IDLE_SECONDS; a key's always is."""
        if not isinstance(credential, str) or not credential:
            raise AuthError(401, 'Missing credential')
        digest = _digest(credential)
        rows = self._rows('SELECT kind, last_used, expires, label, credentials.created, '
                          + ', '.join(f'users.{field}' for field in _User._fields)
                          + ' FROM credentials JOIN users ON users.name = credentials.name '
                          'WHERE digest = ?', digest)
        if not rows:
            raise AuthError(401, 'Wrong or ended credential')
        kind, last_used, expires, label, created, *row = rows[0]
        user = _User(*row)
        name = user.name
        now = self.clock()
        if not user.active:
            raise AuthError(401, 'Wrong or ended credential')
        if kind == 'session' and (now > expires or now - last_used > IDLE_SECONDS):
            self._write(('DELETE FROM credentials WHERE digest = ?', (digest,)))
            raise AuthError(401, 'The session has ended')
        if kind == 'key' and expires is not None and now > expires:
            # Block 2: an ended self-made key is refused, and kept (its
            # owner sees it ended in the list until revoking it).
            raise AuthError(401, 'The API key has expired')
        # A key's first use is written at once: who changes a key looks at
        # it.  HA2 2.2: a node without the write permit answers reads but
        # never touches last_used.
        first = kind == 'key' and last_used == created
        if ((touch or kind != 'session') and (first or now - last_used >= _TOUCH_EVERY)
                and fence.permitted()):
            self._write(('UPDATE credentials SET last_used = ? WHERE digest = ?', (now, digest)))
        if kind == 'key':
            return Principal(name, self.roles_of(name), kind,
                             {'id': digest[:KEY_ID_LENGTH], 'name': label})
        return Principal(name, self.roles_of(name), kind, change=self._change(user, created))

    def logout(self, credential):
        if isinstance(credential, str) and credential:
            self._write(("DELETE FROM credentials WHERE digest = ? AND kind = 'session'",
                         (_digest(credential),)))

    def create_key(self, name):
        """A new service key of user `name` (76.3), without an end: only
        the server's tool.  Those of the tool that have ended are not kept."""
        self._known(name)
        key = secrets.token_urlsafe(32)
        now = self.clock()
        self._write(("DELETE FROM credentials WHERE name = ? AND kind = 'key' AND label IS NULL "
                     'AND expires < ?', (name, now)),
                    ('INSERT INTO credentials (digest, name, kind, created, last_used, expires) '
                     "VALUES (?, ?, 'key', ?, ?, NULL)", (_digest(key), name, now, now)))
        return key

    @staticmethod
    def key_id(key):
        """The id that keys_of() gives of a key."""
        return _digest(key)[:KEY_ID_LENGTH]

    def end_tool_keys(self, name, hours, but=None):
        """SEC-11 (design 182.6): the keys of the user made with the tool,
        but this one, end in `hours` (0: now); how many.  One that ends
        before stays as it is."""
        self._known(name)
        end = self.clock() + hours * 3600
        which = ("name = ? AND kind = 'key' AND label IS NULL AND digest != ? "
                 'AND (expires IS NULL OR expires > ?)')
        those = (name, _digest(but) if but else '', end)
        count = self._rows(f'SELECT COUNT(*) FROM credentials WHERE {which}', *those)[0][0]
        if count and hours:
            self._write((f'UPDATE credentials SET expires = ? WHERE {which}', (end, *those)))
        elif count:
            self._write((f'DELETE FROM credentials WHERE {which}', those))
        return count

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
            live = [k for k in self.keys_of(name) if k['name'] is not None and not k['expired']]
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
        """REV7 P3-2: the keys the user made for itself (with a name); the
        tool's keys (without one) stay.  The number revoked."""
        self._known(name)
        with self._keys_lock:
            count = self._rows("SELECT COUNT(*) FROM credentials WHERE name = ? AND kind = 'key' "
                               'AND label IS NOT NULL', name)[0][0]
            if count:
                self._write(("DELETE FROM credentials WHERE name = ? AND kind = 'key' "
                             'AND label IS NOT NULL', (name,)))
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
        used (None while never used), expires (None: no end; a key made with
        the tool has one only while another takes its place) and whether it
        has ended."""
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
