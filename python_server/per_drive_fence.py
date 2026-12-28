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
"""
import contextlib
import hashlib
import os
from pathlib import Path
import sqlite3
import threading
import uuid

from per_drive_clock import clock

MESSAGE = 'ETAPE HA: NO WRITE PERMIT'
LAPSED = 'PERMIT LAPSED'
LOCAL = 'LOCAL'                 # the node name in a temporary name, with no node
SLICE = 4 << 20                 # a longer write goes in slices, a check before each
WATCH = 0.5                     # the watchdog's period, seconds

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


def check():
    """Raise Fenced unless the permit holds (always holds with none
    installed); a lapse trips the fence."""
    if _tripped is None:
        lease = _lease
        if lease is None or clock() < lease.deadline:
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
    _wake.set()
    if watchdog is not None and watchdog is not threading.current_thread():
        watchdog.join(5)


# -- files ---------------------------------------------------------------------

class PermitFile:
    """A file open for writing whose write, writelines, truncate, flush and
    fsync each check the permit first; a write longer than SLICE goes in
    slices, a check before each, so a lapse stops the bytes within one.
    close() of a file whose permit has gone drops what its buffer still
    holds."""

    def __init__(self, stream):
        self._stream = stream

    def write(self, data):
        check()
        if isinstance(data, str):
            if len(data) <= SLICE:
                return self._stream.write(data)
            total = 0
            for at in range(0, len(data), SLICE):
                if at:
                    check()
                total += self._stream.write(data[at:at + SLICE])
            return total
        with memoryview(data) as view:
            if view.nbytes <= SLICE:
                return self._stream.write(data)
            with view.cast('B') as flat:
                total = 0
                for at in range(0, len(flat), SLICE):
                    if at:
                        check()
                    with flat[at:at + SLICE] as piece:
                        total += self._stream.write(piece)
        return total

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def truncate(self, size=None):
        check()
        return self._stream.truncate(size)

    def flush(self):
        check()
        self._stream.flush()

    def fsync(self):
        """Flush and os.fsync the file."""
        check()
        self._stream.flush()
        os.fsync(self._stream.fileno())

    def close(self):
        if self._stream.closed:
            return
        try:
            check()
        except Fenced:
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
        except Fenced:
            if value is None:
                raise
        return False

    # Reading and positioning pass through.
    def read(self, *args):
        return self._stream.read(*args)

    def readinto(self, buffer):
        return self._stream.readinto(buffer)

    def readline(self, *args):
        return self._stream.readline(*args)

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


def open_write(path, mode='wb', **kwargs):
    """The only write-mode open: a PermitFile."""
    if not any(c in mode for c in 'wax+'):
        raise ValueError(f'open_write needs a write mode, not {mode!r}')
    check()
    return PermitFile(open(path, mode, **kwargs))


def replace(source, target):
    """os.replace under the permit (per_drive_durability.replace_file's
    retry loop calls it)."""
    check()
    os.replace(source, target)


def link(source, target):
    """os.link (a second name of the same file) under the permit."""
    check()
    os.link(source, target)


def remove(path, missing_ok=False):
    check()
    Path(path).unlink(missing_ok=missing_ok)


def remove_dir(path):
    check()
    Path(path).rmdir()


def make_dir(path, parents=False, exist_ok=False):
    check()
    Path(path).mkdir(parents=parents, exist_ok=exist_ok)


def append_record(path, data, new=False, short='Short write'):
    """Append data (bytes) to path ('xb' with new: the file must not exist),
    flush and fsync: the journals' and the ledgers' one append."""
    with open_write(path, 'xb' if new else 'ab') as stream:
        if stream.write(data) != len(data):
            raise OSError(short)
        stream.fsync()


def temporary_name(path):
    """'.<name>.<node>.<uuid>.tmp' beside path (one dot when the name
    already starts with one)."""
    path = Path(path)
    name = path.name if path.name.startswith('.') else '.' + path.name
    return path.with_name(f'{name}.{node()}.{uuid.uuid4().hex}.tmp')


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
        with open_write(temporary, 'xb') as stream:
            if mode is not None and os.name != 'nt':
                os.fchmod(stream.fileno(), mode)        # D132: before the bytes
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


def restrict(path, mode=0o600):
    """D132 (#406): a secret file this process made before (or an older
    server made with its umask) narrowed to `mode` on POSIX; nothing on
    Windows.  Under the permit, as any change of the store."""
    if os.name == 'nt':
        return
    check()
    os.chmod(path, mode)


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
                found = hashlib.sha256(Path(path).read_bytes()).hexdigest()
            except FileNotFoundError:
                found = None
            except OSError:
                continue
            if found == entry[0]:
                continue
            if before_write is not None:
                before_write(path)
            check()
            late.append(path)
            write_atomic(path, entry[1], remember=True)
    return late


# -- sqlite --------------------------------------------------------------------

def sqlite_connect(database, **kwargs):
    """sqlite3.connect under the permit (it may create the file)."""
    check()
    return sqlite3.connect(database, **kwargs)


@contextlib.contextmanager
def sqlite_write(connection, transaction=True):
    """A change of a sqlite database: check() before BEGIN IMMEDIATE and
    before COMMIT; any error rolls back.  transaction False: one check
    before statements that cannot run in a transaction (a journal mode)."""
    check()
    if not transaction:
        yield connection
        return
    connection.execute('BEGIN IMMEDIATE')
    try:
        yield connection
        check()
    except BaseException:
        connection.execute('ROLLBACK')
        raise
    connection.execute('COMMIT')
