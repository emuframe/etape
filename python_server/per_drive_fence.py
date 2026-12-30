"""Design 103 phase 2 (HA2_DESIGN 2): the write permit.

Every durable write of the server (a tape image, a ledger, a state file, a
journal, the configuration, the users database, a rename, a removal, a new
folder) passes this module, whose check() refuses once the holder's lease
has lapsed.  It is the only place in python_server that opens a file for
writing (test_ha2_write_gate.py walks the code for any other).

With no lease installed check() always passes: one node, the offline tools
and the tests write exactly as before.  install(lease, on_trip) gives the
process its permit: `lease` is any object with `.deadline` (a value of
per_drive_clock.clock(): the permit lasts until then) and `.epoch`; a lapse
trips the fence for good and calls on_trip(reason) once.  In the server
on_trip ends the process (os._exit(76), HA2_DESIGN 2.3); in tests it is a
recorder.  A watchdog thread, 'etape-fence', looks every 0.5 s, so an idle
process whose permit lapsed also trips.

Fenced is an OSError: the paths that restore a file on an OSError still do,
and the ones that log an OSError and go on stay quiet.  It is never retried
and never answered to z/OS (DriveService._handle re-raises it: the session
drops, HA2_DESIGN 2.2).

A check is a clock read and a compare: no I/O and no lock.

D223, a library's folder on network storage with no lease: after a silence of
the file server the folder may be another server's, and this one is told by
its watch only seconds later (per_drive_owner).  So a folder can have an owner
(own): what says, before each write in it, that it is still this server's; it
reads the owner record when its last look is old, and raises Fenced.  And what
was already given to the system and waits there for the file server: on NFS
(lock_files) a file is locked while it is open for writing, and the system
throws away, with an error, what is written under a lock that was lost.
"""
import contextlib
import errno
import hashlib
import logging
import os
from pathlib import Path
import re
import sqlite3
import threading
import uuid

import per_drive_reading as reading
from per_drive_clock import clock
from per_drive_layout import STATE_DIR

MESSAGE = 'ETAPE HA: NO WRITE PERMIT'
LAPSED = 'PERMIT LAPSED'
LOCAL = 'LOCAL'                 # the node name in a temporary name, with no node
SLICE = 4 << 20                 # a longer write goes in slices, a check before each
WATCH = 0.5                     # the watchdog's period, seconds
POSIX = os.name != 'nt'         # files have modes (restrict)

_lock = threading.Lock()
_lease = None
_on_trip = None
_tripped = None                 # the reason, once tripped
_wake = threading.Event()
_watchdog = None
# The owned-file guard (HA2_DESIGN 4.3): absolute path -> (sha256, bytes) of
# what write_atomic(remember=True) last wrote there under an installed
# permit: the scratch state, the stand-alone catalog, the retained list
# and the scrub state.  Nothing else (HA2_S1 review F3), nothing with no
# permit.  _owned_lock() covers a remembered write and the guard's look at
# that file, so the guard never takes a write in progress for a late one: a
# lock a file, because it is held while the file is written or read, and a
# folder that does not answer holds no other library's.
_written = {}
_owned_locks = {}
FINISHED = 'RELEASED'           # finish(): the holder released its epoch
# D223, by the folder's absolute name with a separator at its end: what says
# that it is still this server's, and the folders whose files are locked.
_owners = {}
_locking = set()
_said_modes = set()             # restrict(): the mounts whose modes were said


class Fenced(OSError):
    """'ETAPE HA: NO WRITE PERMIT': never retried, never answered to z/OS."""


def install(lease, on_trip=None):
    """The process's permit (once).  The watchdog starts here."""
    global _lease, _on_trip, _watchdog
    with _lock:
        if _lease is not None:
            raise RuntimeError('a write permit is already installed')
        _lease, _on_trip = lease, on_trip
        _wake.clear()
        _watchdog = threading.Thread(target=_watch, name='etape-fence', daemon=True)
        _watchdog.start()


def _watch():
    while not _wake.wait(WATCH):
        lease = _lease
        if lease is None or _tripped is not None:
            return
        if clock() >= lease.deadline:
            trip(LAPSED)
            return


def check(path=None):
    """Raise Fenced unless the permit holds (always holds with none
    installed); a lapse trips the fence.  path: what is to be written, or its
    folder, which must be this server's too (own)."""
    if _tripped is None:
        lease = _lease
        if lease is None or clock() < lease.deadline:
            if path is not None and _owners:
                confirm = _owner_of(path)
                if confirm is not None:
                    confirm()
            return
        trip(LAPSED)
    raise Fenced(f'{MESSAGE} ({_tripped})')


def permitted():
    """check() as a truth value (a lapse still trips)."""
    try:
        check()
    except Fenced:
        return False
    return True


def _names(folder):
    return {os.path.join(os.path.normcase(name), '')
            for name in (os.path.abspath(folder), os.path.realpath(folder))}


def _under(path, names):
    """Which of those folders path is, or is in; None."""
    path = os.path.join(os.path.normcase(os.path.abspath(path)), '')
    return next((name for name in names if path.startswith(name)), None)


def _owner_of(path):
    return _owners.get(_under(path, list(_owners)))


def own(folder, confirm):
    """D223: confirm() before each write in the folder: it raises Fenced when
    the folder is no longer this server's."""
    _owners.update(dict.fromkeys(_names(folder), confirm))


def disown(folder):
    for name in _names(folder):
        _owners.pop(name, None)


def lock_files(folder):
    """D223: each file of the folder is locked while it is open for writing."""
    _locking.update(_names(folder))


def locks_files(folder):
    return _under(folder, list(_locking)) is not None


def lock(stream):
    """Whether this open file has its lock now.  It keeps nobody out (another
    open file of this server may have it): it is for the system to know that
    what is written here is not to be sent once the lock is lost."""
    import fcntl
    try:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def trip(reason):
    """One way: this process never writes again.  on_trip(reason) once."""
    global _tripped
    with _lock:
        if _tripped is not None:
            return
        _tripped = str(reason)
        hook = _on_trip
    _wake.set()
    if hook is not None:
        hook(_tripped)


def tripped():
    """The reason the fence tripped, or None."""
    return _tripped


def finish():
    """The holder is releasing its epoch (S3): from now no write is
    permitted, but nothing trips: on_trip is not called and the watchdog
    ends.  Called before Lease.release(), whose deadline then drops."""
    global _tripped
    with _lock:
        if _tripped is None:
            _tripped = FINISHED
    _wake.set()


def fenced_in(exc):
    """The Fenced that exc is, or was raised from or while handling (its
    cause or context, all the way down), or None."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, Fenced):
            return exc
        seen.add(id(exc))
        exc = exc.__cause__ if exc.__cause__ is not None else exc.__context__
    return None


def epoch():
    """The held epoch, or None (no permit, or a tripped one)."""
    lease = _lease
    if lease is None or _tripped is not None:
        return None
    return lease.epoch


def node():
    """The node name for temporary names: the lease's, else LOCAL."""
    return getattr(_lease, 'node', None) or LOCAL


def reset():
    """Tests only: no permit, not tripped, nothing remembered."""
    global _lease, _on_trip, _tripped, _watchdog
    with _lock:
        _lease = _on_trip = None
        _tripped = None
        watchdog, _watchdog = _watchdog, None
        _written.clear()
        _owned_locks.clear()
        _owners.clear()
        _locking.clear()
        _said_modes.clear()
    _wake.set()
    if watchdog is not None and watchdog is not threading.current_thread():
        watchdog.join(5)


# -- files ---------------------------------------------------------------------

class PermitFile:
    """A file open for writing whose write, writelines, truncate, flush and
    fsync each check the permit first; a write longer than SLICE goes in
    slices, a check before each, so a lapse stops the bytes within one.
    path: its name, for the owner of its folder (D223), who is asked once more
    after an fsync: it may have waited for the folder meanwhile.  close() of a
    file whose permit has gone, or cannot be asked for, drops what its buffer
    still holds."""

    def __init__(self, stream, path=None):
        self._stream = stream
        self._confirm = None if path is None or not _owners else _owner_of(path)
        self._silent = None             # why its folder did not say, the last time

    def _check(self):
        check()
        self._ask()

    def _ask(self):
        if self._confirm is not None:
            try:
                self._confirm()
            except Fenced:
                raise
            except OSError as exc:
                self._silent = exc.errno, exc.strerror or str(exc)
                raise
            self._silent = None

    def write(self, data):
        self._check()
        if isinstance(data, str):
            if len(data) <= SLICE:
                return self._stream.write(data)
            total = 0
            for at in range(0, len(data), SLICE):
                if at:
                    self._check()
                total += self._stream.write(data[at:at + SLICE])
            return total
        with memoryview(data) as view:
            if view.nbytes <= SLICE:
                return self._stream.write(data)
            with view.cast('B') as flat:
                total = 0
                for at in range(0, len(flat), SLICE):
                    if at:
                        self._check()
                    with flat[at:at + SLICE] as piece:
                        total += self._stream.write(piece)
        return total

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def truncate(self, size=None):
        self._check()
        return self._stream.truncate(size)

    def flush(self):
        self._check()
        self._stream.flush()

    def fsync(self):
        """Flush and os.fsync the file."""
        self._check()
        self._stream.flush()
        os.fsync(self._stream.fileno())
        self._ask()

    def close(self):
        if self._stream.closed:
            return
        try:
            if self._silent is not None:        # a minute more would say the same
                raise OSError(*self._silent)
            self._check()
        except OSError:                         # Fenced, or a folder that does not say
            # The buffer's bytes were handed over under the permit but
            # never reached the system: they stay out.  A buffered file
            # whose raw file is closed closes without a flush.
            inner = getattr(self._stream, 'buffer', self._stream)
            raw = getattr(inner, 'raw', None)
            try:
                if raw is not None:
                    raw.close()
            finally:
                self._stream.close()
            raise
        self._stream.close()

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        try:
            self.close()
        except OSError:                         # the first error says more
            if value is None:
                raise
        return False

    # Positioning passes through.  Nothing is read here: a read that the
    # folder cuts would be the end of the file (D210, per_drive_reading).
    def seek(self, *args):
        return self._stream.seek(*args)

    def tell(self):
        return self._stream.tell()

    def fileno(self):
        return self._stream.fileno()

    def seekable(self):
        return self._stream.seekable()

    def readable(self):
        return self._stream.readable()

    def writable(self):
        return self._stream.writable()

    @property
    def closed(self):
        return self._stream.closed

    @property
    def name(self):
        return self._stream.name

    @property
    def mode(self):
        return self._stream.mode


def open_write(path, mode='wb', *, own_name=False, **kwargs):
    """The only write-mode open: a PermitFile.  own_name: of a name that no
    other server gives, which needs no lock (lock_files)."""
    if not any(c in mode for c in 'wax+'):
        raise ValueError(f'open_write needs a write mode, not {mode!r}')
    check(path)
    stream = open(path, mode, **kwargs)
    if _locking and not own_name and locks_files(path):
        lock(stream)
    return PermitFile(stream, path)


def replace(source, target):
    """os.replace under the permit (per_drive_durability.replace_file's
    retry loop calls it)."""
    check(target)
    os.replace(source, target)


def link(source, target):
    """os.link (a second name of the same file) under the permit."""
    check(target)
    os.link(source, target)


def remove(path, missing_ok=False):
    check(path)
    try:
        Path(path).unlink()
    except FileNotFoundError:
        if not missing_ok or not reading.absent(path, link=True):
            raise


def remove_dir(path):
    check(path)
    Path(path).rmdir()


def make_dir(path, parents=False, exist_ok=False):
    check(path)
    Path(path).mkdir(parents=parents, exist_ok=exist_ok)


def set_time(path, ns):
    """Both times of a file, in nanoseconds."""
    check(path)
    os.utime(path, ns=(ns, ns))


def sync_file(path):
    """What a file that was written and closed has, on disk.  Nothing is
    written here, so it takes no lock, whose loss would be an error."""
    with open_write(path, 'r+b', own_name=True) as stream:
        stream.fsync()


LOCKED_TRIES = 4


def under_lock(path, write):
    """write(), which writes path and can be called again, once more when its
    lock was lost under it.  A cut of a few seconds does it on NFS 4, with
    nobody else in the folder (measured, D223): the lock lives in what the
    client holds of the file (a delegation), the call of the file server to
    give it back is lost with the connection, 90 s later the file server takes
    it, and the system ends with EIO what was being written (a cut to another
    size, with EBADF).  Whose the folder is is asked again, as for any
    write."""
    for left in reversed(range(LOCKED_TRIES)):
        try:
            return write()
        except OSError as exc:
            if (exc.errno not in (errno.EIO, errno.EBADF) or not left or isinstance(exc, Fenced)
                    or not locks_files(path)):
                raise
            logging.warning('ETAPE %s: the file server took its lock back, and what was being '
                            'written is written again', path)


def append_record(path, data, short='Short write'):
    """Append data (bytes) to path, flush and fsync: the journals' and the
    ledgers' one append."""
    at = None

    def append():
        nonlocal at
        with open_write(path, 'ab') as stream:
            if at is None:
                at = stream.tell()
            else:
                with reading.open_read(path) as there:
                    there.seek(at)
                    left = there.read(len(data) + 1)
                # What the last try left, whole or in part, and nothing of
                # another writer (etape_users.py beside the server).
                if len(left) > len(data) or any(a not in (0, b) for a, b in zip(left, data)):
                    raise OSError(f'{path}: another one wrote there meanwhile')
                stream.truncate(at)
            if stream.write(data) != len(data):
                raise OSError(short)
            stream.fsync()
    under_lock(path, append)


def append_line(path, line, short='Short write'):
    """append_record in a journal of lines.  One that a cut left half done
    stays as it is, on a line of its own: the new one would join it, and be
    lost with it."""
    try:
        with reading.open_read(path) as there:
            end = there.seek(0, os.SEEK_END)
            there.seek(max(end - 1, 0))
            half = there.read(1) not in (b'', b'\n')
    except FileNotFoundError:
        half = False
    append_record(path, b'\n' + line if half else line, short=short)


def temporary_name(path):
    """'.<name>.<node>.<uuid>.tmp' beside path (one dot when the name
    already starts with one)."""
    path = Path(path)
    name = path.name if path.name.startswith('.') else '.' + path.name
    return path.with_name(f'{name}.{node()}.{uuid.uuid4().hex}.tmp')


TEMPORARY = re.compile(r'\..+\.[A-Z0-9]{1,8}\.[0-9a-f]{32}\.tmp')


def temporaries(folder):
    """The temporary files (temporary_name) that are left in a library's
    folder, its state folder and the folders of that one."""
    state = Path(folder) / STATE_DIR
    folders = [Path(folder), state] + [state / entry.name for entry in reading.entries(state)
                                       if entry.is_dir()]
    return [each / entry.name for each in folders for entry in reading.entries(each)
            if TEMPORARY.fullmatch(entry.name)]


def _owned_lock(path):
    """The lock of a remembered file, by its absolute path."""
    return _owned_locks.setdefault(path, threading.RLock())


def write_atomic(path, data, fsync=True, *, verify=None, keep_failed=False, attempts=None,
                 remember=False, mode=None):
    """Write data (bytes) to a temporary file beside path, fsync it (with
    fsync), call verify(temporary) when given (its error stops it), rename
    it over path (per_drive_durability.replace_file, `attempts` tries) and
    sync the folder.  A failure removes the temporary file unless
    keep_failed.  remember (the owned-file guard, HA2_DESIGN 4.3): under an
    installed permit, what was written is kept for verify_owned().  mode
    (D132, a secret): on POSIX the file's permissions (0o600), set before
    a byte is written, whatever the umask.  Returns the temporary name
    used."""
    if remember and _lease is not None:
        key = os.path.abspath(path)
        with _owned_lock(key):
            temporary = _write_atomic(path, data, fsync, verify, keep_failed, attempts, mode)
            _written[key] = (hashlib.sha256(data).hexdigest(), bytes(data))
        return temporary
    return _write_atomic(path, data, fsync, verify, keep_failed, attempts, mode)


def _write_atomic(path, data, fsync, verify, keep_failed, attempts, mode=None):
    import per_drive_durability                 # it imports this module
    path = Path(path)
    temporary = temporary_name(path)
    done = False
    try:
        with open_write(temporary, 'xb', own_name=True) as stream:
            if mode is not None:
                restrict(stream.fileno(), mode, path)   # D132: before the bytes
            if stream.write(data) != len(data):
                raise OSError('Short write')
            if fsync:
                stream.fsync()
        if verify is not None:
            verify(temporary)
        per_drive_durability.replace_file(temporary, path, attempts=attempts)
        done = True
    finally:
        if not done and not keep_failed:
            try:
                remove(temporary, missing_ok=True)
            except OSError:
                pass
    per_drive_durability.sync_directory(path.parent)
    return temporary


def restrict(target, mode=0o600, name=None):
    """D132 (#406): a secret file (a path, or an open file called `name`)
    narrowed to `mode` on POSIX; nothing on Windows.  Under the permit, as
    any change of the store.  D215: a mount may refuse it (an SMB folder that
    shows another owner) or take it and change nothing (its modes are the
    mount's); neither is an error, for the file is as good as any other: a
    warning, once a mount.  True when no other user can read the file."""
    if not POSIX:
        return True
    check()
    try:
        os.chmod(target, mode)
    except OSError as exc:
        if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOTSUP):
            raise
    now = os.stat(target)
    if not now.st_mode & 0o077:
        return True
    if now.st_dev not in _said_modes:
        _said_modes.add(now.st_dev)
        logging.warning('ETAPE: %s can be read by others than its owner (mode %04o), and its '
                        'mount decides that: for an SMB folder, mount it with uid= and gid= of '
                        'the user of the server and file_mode=0600,dir_mode=0700',
                        target if name is None else name, now.st_mode & 0o7777)
    return False


def written(path):
    """The SHA-256 write_atomic(remember=True) last wrote to path under the
    permit in this process, or None."""
    entry = _written.get(os.path.abspath(path))
    return entry[0] if entry is not None else None


def owned_folders():
    """The folders of the remembered files."""
    return {os.path.dirname(path) for path in list(_written)}


def verify_owned(before_write=None, folder=None):
    """The owned-file guard (HA2_DESIGN 4.3): read again every remembered
    file (with folder, those under it); one whose bytes are not those
    written last (changed or gone: a late write of another holder) is
    written again from memory.  Returns the paths found late, each
    republished.  An unreadable file is looked at next time; Fenced (no
    permit) goes to the caller.  Review of S3, F3: before each republish
    before_write(path) (the guard's look for a newer epoch: the file may be
    a newer holder's, which raises Fenced), then the permit, then the
    write."""
    late = []
    under = None if folder is None else os.path.join(os.path.abspath(folder), '')
    for path in list(_written):
        if under is not None and not path.startswith(under):
            continue
        with _owned_lock(path):
            entry = _written.get(path)
            if entry is None:
                continue
            try:
                found = hashlib.sha256(reading.read_bytes(path)).hexdigest()
            except FileNotFoundError:
                found = None
            except OSError:
                continue
            if found == entry[0]:
                continue
            if before_write is not None:
                before_write(path)
            check(path)
            late.append(path)
            write_atomic(path, entry[1], remember=True)
    return late


# -- sqlite --------------------------------------------------------------------

def sqlite_connect(database, path=None, **kwargs):
    """sqlite3.connect under the permit (it may create the file, `path` when
    database is a URI)."""
    check(database if path is None else path)
    return sqlite3.connect(database, **kwargs)


@contextlib.contextmanager
def sqlite_write(connection, transaction=True, path=None):
    """A change of a sqlite database (path: its file): check() before BEGIN
    IMMEDIATE and before COMMIT; any error rolls back.  transaction False: one check
    before statements that cannot run in a transaction (a journal mode)."""
    check(path)
    if not transaction:
        yield connection
        return
    connection.execute('BEGIN IMMEDIATE')
    try:
        yield connection
        check(path)
    except BaseException:
        connection.execute('ROLLBACK')
        raise
    connection.execute('COMMIT')
