"""Who has each volume: the lock of a library's folder, which one server at a
time holds (FolderLock), and the sessions of the units with the volume that each
one has mounted (OwnershipCatalog).  The catalog is only in memory: what a
volume is when the server starts again is in its ledger (per_drive_durability)."""
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
import errno
import os
import math
from pathlib import Path
import re
import struct
import sys
import threading
import time
import uuid

import per_drive_reading as reading
from per_drive_protocol import CONTROL_DEVICE


class OwnershipError(RuntimeError):
    pass


class UntouchedError(OwnershipError):
    """D2 (10-10): the action failed before touching the volume (no disk
    I/O, no ledger record), so there is nothing to recover: operate() does
    not mark the volume recovery_required for it."""


class RecallNeeded(UntouchedError):
    """Design 146.9: the volume's image is only in the cloud: nothing is
    mounted until it is back."""


def _posix_try_lock(fd):
    """D128 (#401): the folder lock on Linux and other POSIX systems.
    flock(), not lockf()/fcntl(): a flock lock belongs to the open file
    description, so closing another descriptor of the same file in this
    process (folder_lock_held does) does not let it go, and the system
    lets it go when the process ends, as msvcrt.locking does on Windows.
    A lock held elsewhere is PermissionError on both systems (D214: an SMB
    folder answers EACCES, the others EAGAIN)."""
    import fcntl
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, PermissionError) as exc:
        raise PermissionError(errno.EACCES, 'Folder lock held by another process') from exc


def _try_lock(fd):
    """The folder lock taken now on this open file; PermissionError: it is
    held elsewhere."""
    if os.name == 'nt':
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        _posix_try_lock(fd)


def _nobody_has(fd, directory):
    """D212: whether the file server says that nobody has the folder lock
    that this open file holds; False when it cannot be asked.  Linux: with
    F_GETLK, whose owner is the process and not the open file, so that our own
    flock is another's (NFS and SMB; a local disk does not know of a flock and
    says that nobody has it).  Windows: with another open file."""
    if os.name == 'nt':
        return not folder_lock_held(directory)
    if sys.platform != 'linux':
        return False
    import fcntl
    # struct flock: type, whence, start, length (0: to the end), pid
    ask = struct.pack('hhqqi4x', fcntl.F_WRLCK, os.SEEK_SET, 0, 0, 0)
    try:
        answer = fcntl.fcntl(fd, fcntl.F_GETLK, ask)
    except OSError as exc:
        if exc.errno in (errno.EINVAL, errno.ENOLCK, errno.ENOSYS, errno.ENOTSUP, errno.EACCES):
            return False
        raise
    return struct.unpack_from('h', answer)[0] == fcntl.F_UNLCK


class FolderLock:
    """Descriptor-held lock of a tape store (msvcrt on Windows, flock
    elsewhere). Never writes/truncates/deletes its file.  D212: on network
    storage it goes with the connection to the file server: per_drive_owner
    looks at it (held) and takes it again (retake), in one thread."""
    def __init__(self, directory):
        self.directory = Path(directory).resolve(strict=True)
        self.fd = None

    def _open(self):
        fd = os.open(self.directory / '.etape-server.lock', os.O_CREAT | os.O_RDWR, 0o600)
        os.set_inheritable(fd, False)
        return fd

    def acquire(self):
        if self.fd is not None:
            raise OwnershipError('Folder lock already acquired')
        # D212: the SMB client of Linux gives two open files of one kind one
        # handle, and closing either lets the lock of both go at the file
        # server: a start that is refused never opens the file that way.
        if os.name != 'nt' and folder_lock_held(self.directory):
            raise PermissionError(errno.EACCES, 'Folder lock held by another process')
        self._lock(self._open())
        return self

    def _lock(self, fd):
        try:
            _try_lock(fd)
        except BaseException:
            os.close(fd)
            raise
        self.fd = fd

    def held(self):
        """D212: True: it is held, as far as this system can tell.  False: it
        had gone, and this same open file has it again.  OSError: it is lost
        with the connection (or it cannot be told now): retake()."""
        if self.fd is None:
            raise OSError(errno.EBADF, 'The folder lock is lost')
        os.fsync(self.fd)           # SMB: the handle of a lost connection is not valid
        if not _nobody_has(self.fd, self.directory):
            return True
        _try_lock(self.fd)          # harmless when it is held: it stays
        return _nobody_has(self.fd, self.directory)     # still: a system that cannot tell

    def retake(self):
        """D212: the lock with the file opened again.  The lost one is closed
        only when the folder answers: to this system it is still held.
        PermissionError: it is held elsewhere (at the file server, maybe by the
        lost connection); any other OSError: not now."""
        fd = self._open()
        lost, self.fd = self.fd, None
        if lost is not None:
            with suppress(OSError):
                os.close(lost)
        self._lock(fd)

    def close(self):
        fd, self.fd = self.fd, None
        if fd is not None:
            with suppress(OSError):         # one of a lost connection may say so
                os.close(fd)

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *_):
        self.close()


def folder_lock_held(directory):
    """Design 103 (review of S3, F1): whether another process holds the
    FolderLock of `directory` (a server without "ha").  Its lock file is
    never made (no file, by the word of the folder: nobody holds it) nor
    written; its byte is tried and let go at once.  D203: opened for reading
    and writing, for NFSv4 refuses an exclusive lock of a file opened to read
    (EBADF).  D128 (#401): the same off Windows, with flock (a lock of another
    open file description, this process's own included, is held)."""
    # O_BINARY exists only on Windows.
    path = Path(directory) / '.etape-server.lock'
    try:
        if os.name == 'nt':
            fd = os.open(path, os.O_RDWR | os.O_BINARY)
        else:
            fd = os.open(path, os.O_RDWR | os.O_SYNC)   # D212: a handle of its own (acquire)
    except FileNotFoundError:
        if reading.absent(path):
            return False
        raise reading.unreached(path) from None
    try:
        try:
            _try_lock(fd)
        except OSError as exc:
            if os.name == 'nt' or isinstance(exc, PermissionError):
                return True
            raise
        if os.name == 'nt':
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


class Turn:
    """D211: who works on a file that several processes of this machine
    share, one at a time: `with turn:`, a lock of the file `path`, which has
    nothing in it.  TimeoutError after WAIT seconds.  It is opened each time:
    one kept open is lost with the connection to its folder."""
    WAIT = 5.0
    EVERY = 0.02

    def __init__(self, path):
        self.path, self._fd = path, None

    def __enter__(self):
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            end = time.monotonic() + self.WAIT
            while True:
                try:
                    _try_lock(fd)
                    break
                except PermissionError:
                    if time.monotonic() >= end:
                        raise TimeoutError(errno.ETIMEDOUT, 'Another process has it',
                                           str(self.path)) from None
                time.sleep(self.EVERY)
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd
        return self

    def __exit__(self, *_):
        fd, self._fd = self._fd, None
        os.close(fd)


@dataclass(frozen=True)
class Owner:
    session: bytes
    device: int
    mount: int


@dataclass
class _Session:
    device: int
    last_mount: int = 0
    volume: str | None = None
    # Design 91a: the z/OS system of the session (None: a server that names
    # no systems, as before).  One live session a (system, device).
    system: str | None = None
    # Design 187: whose the mounted volume is, as its MNTS said, and since when.
    job: dict = field(default_factory=dict)
    since: float = 0.0

    @property
    def key(self):
        return unit_key(self.system, self.device)


def unit_key(system, device):
    """Design 91a: what identifies a unit's session: its device number, or
    (system, device) when the server names systems (two LPARs both have a
    0D00, IOCP and HCD: the number is the host's, not the library's)."""
    return device if system is None else (system, device)


def unit_label(unit):
    """A unit key for a log line or the API: '0D00', or 'SYSB/0D00'."""
    if isinstance(unit, tuple):
        return f'{unit[0]}/{unit[1]:04X}'
    return f'{unit:04X}'


@dataclass
class Mount:
    owner: Owner
    volume: str
    mode: str
    recovery_required: bool = False
    lock: object = field(default_factory=threading.Lock, repr=False)
    system: str | None = None       # design 91a: the system that mounted it


class OwnershipCatalog:
    """Atomic ownership only; callers must supply validated durable persistence."""
    # 32c (11-10): a mount of a volume held for maintenance (the periodic
    # scratch reclaim, under 2 s per volume) waits this long, then fails.
    MAINTENANCE_WAIT = 60.0
    RETIREMENT_WAIT = 10.0      # under the 15 s an MNTS has with SERVERIP2
    READER_WAIT = 5.0           # a reader lets go within a second (reading())

    def __init__(self):
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self._sessions = {}
        self._volumes = {}
        self._retiring_devices = set()
        self._maintenance = set()
        self._readers = {}          # volume -> how many read its image in the background

    def hold_for_maintenance(self, volume):
        """32c: reserve volume while nobody owns it.  False when it is
        mounted, retained (recovery_required) or already held."""
        with self._condition:
            if volume in self._volumes or volume in self._maintenance:
                return False
            self._hold(volume)
            return True

    def _hold(self, volume):
        """The caller has the lock, which others take while it waits."""
        self._maintenance.add(volume)
        self._condition.wait_for(lambda: volume not in self._readers, self.READER_WAIT)

    def taken(self, volume):
        """A live session has it mounted, or it is reserved."""
        with self._lock:
            return self._taken(volume)

    def _taken(self, volume):
        entry = self._volumes.get(volume)
        return volume in self._maintenance or (
            entry is not None and entry.owner.session in self._sessions)

    @contextmanager
    def reading(self, volume):
        """Design 179: the image is read in the background (the periodic check)
        inside this; whether it may be: nobody has the volume (taken()).  It is
        no reservation: who reads asks taken() at each piece and lets go.  A
        reservation waits for that (READER_WAIT at most, then as ever): Windows
        does not rename an open file, and the orders that move one try once."""
        with self._lock:
            free = not self._taken(volume)
            if free:
                self._readers[volume] = self._readers.get(volume, 0) + 1
        try:
            yield free
        finally:
            if free:
                with self._condition:
                    self._readers[volume] -= 1
                    if not self._readers[volume]:
                        del self._readers[volume]
                    self._condition.notify_all()

    def end_maintenance(self, volume):
        with self._condition:
            self._maintenance.discard(volume)
            self._condition.notify_all()

    def held(self, volume):
        """Reserved now (hold_for_maintenance, hold_retained)."""
        with self._lock:
            return volume in self._maintenance

    def _left(self, volume):
        """Nobody has the volume (the caller holds the lock)."""
        entry = self._volumes.get(volume)
        return volume not in self._maintenance and (entry is None or (
            entry.recovery_required and entry.owner.session not in self._sessions))

    def left(self, volume):
        """hold_retained() would reserve it now."""
        with self._lock:
            return self._left(volume)

    def hold_retained(self, volume):
        """32e-3: reserve a retained volume for its replacement: its entry
        is recovery_required and its session is gone, or it has none (a
        startup refusal).  False when it is mounted, held or its session
        still lives.  A MNTS of it waits meanwhile, as for maintenance."""
        with self._condition:
            if not self._left(volume):
                return False
            self._hold(volume)
            return True

    def end_retained(self, volume, replaced):
        """End hold_retained's reservation; once the volume is replaced its
        retained entry goes too (the new image is CLEAN: the next MNTS
        mounts it)."""
        with self._condition:
            if replaced:
                entry = self._volumes.get(volume)
                if entry is not None and entry.recovery_required:
                    del self._volumes[volume]
            self._maintenance.discard(volume)
            self._condition.notify_all()

    def retain(self, volume):
        """Inside hold_retained's reservation: the volume stays refused
        after it (recovery_required) although its ledger may be CLEAN
        already: an order on it did not end (per_drive_rollback).  One
        refused since the start of the server has no entry: it gets one,
        of no session."""
        with self._lock:
            if volume not in self._volumes:
                self._volumes[volume] = Mount(Owner(b'', 0, 0), volume, 'W',
                                              recovery_required=True)

    @contextmanager
    def maintenance(self, volume):
        held = self.hold_for_maintenance(volume)
        try:
            yield held
        finally:
            if held:
                self.end_maintenance(volume)

    def open_session(self, device, wait_timeout=0, system=None):
        # Design 44: CONTROL_DEVICE is the control session, one live, never
        # mounted (mount refuses it).  Design 51: any device number; the
        # store admits only the configured units (LibraryPolicy).  Design
        # 91a: with a system, one live session a (system, device): the 0D00
        # of two LPARs are two units (and two 0600s two control sessions).
        if type(device) is not int or not 0 <= device <= 0xffff:
            raise OwnershipError('Ineligible device')
        if system is not None and not isinstance(system, str):
            raise OwnershipError('Invalid system')
        if (type(wait_timeout) not in (int, float) or
                not math.isfinite(wait_timeout) or wait_timeout < 0):
            raise OwnershipError('Invalid session handoff timeout')
        key = unit_key(system, device)
        deadline = time.monotonic() + wait_timeout
        with self._condition:
            while (key in self._retiring_devices or
                   any(s.key == key for s in self._sessions.values())):
                # A second live connection is a protocol conflict.  Waiting
                # is reserved for an EOF-marked predecessor being retired.
                if key not in self._retiring_devices:
                    raise OwnershipError('DEVICE IN USE')
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise OwnershipError('DEVICE IN USE')
                self._condition.wait(remaining)
            token = uuid.uuid4().bytes
            while token in self._sessions:
                token = uuid.uuid4().bytes
            self._sessions[token] = _Session(device, system=system)
            return token

    def begin_retirement(self, session):
        with self._condition:
            state = self._sessions.get(session)
            if state is not None:
                self._retiring_devices.add(state.key)
                self._condition.notify_all()

    def _being_retired(self, volume, session):
        """True while the session that has the volume is ending."""
        entry = self._volumes.get(volume)
        return (entry is not None and not entry.recovery_required
                and entry.owner.session != session
                and unit_key(entry.system, entry.owner.device) in self._retiring_devices)

    def mount(self, session, mount, volume, mode='R', admit=None):
        """admit(): raises what refuses the mount, asked once nobody holds the
        volume and before it is anybody's (design 188): what a mount that waited
        was asked for may be another tape since."""
        if not isinstance(volume, str) or not re.fullmatch(r'[A-Z0-9]{6}', volume):
            raise OwnershipError('Invalid volume')
        if type(mount) is not int or not 0 < mount < 2**64 or mode not in ('R', 'W'):
            raise OwnershipError('Invalid mount identity or mode')
        with self._lock:
            started = time.monotonic()
            while True:
                if volume in self._maintenance:
                    # 32c: being reclaimed; it ends in a moment, then the mount
                    # gets the fresh image (RMM picks scratch from that pool).
                    bound = self.MAINTENANCE_WAIT
                elif self._being_retired(volume, session):
                    # Design 145.1 (R8): its last session is ending in a
                    # worker; before D201 no other request ran meanwhile.
                    bound = self.RETIREMENT_WAIT
                else:
                    break
                remaining = started + bound - time.monotonic()
                if remaining <= 0:
                    raise OwnershipError('VOLUME IN USE')
                self._condition.wait(remaining)
            if admit is not None:
                admit()
            state = self._sessions.get(session)
            if state is None:
                raise OwnershipError('Session closed')
            if state.device == CONTROL_DEVICE:
                raise OwnershipError('The control session never mounts')
            owner = Owner(session, state.device, mount)
            active = self._volumes.get(volume)
            if active is not None:
                if active.recovery_required:
                    raise OwnershipError('RECOVERY REQUIRED')
                if active.owner == owner and active.mode == mode:
                    return owner
                raise OwnershipError('VOLUME IN USE')
            if state.volume is not None:
                raise OwnershipError('DEVICE IN USE')
            if mount <= state.last_mount:
                raise OwnershipError('Stale mount identity')
            self._volumes[volume] = Mount(owner, volume, mode, system=state.system)
            state.volume, state.last_mount = volume, mount
            state.job, state.since = {}, time.time()
            return owner

    def _lookup(self, owner, volume):
        with self._lock:
            entry = self._volumes.get(volume)
            if entry is None or entry.owner != owner:
                raise OwnershipError('Stale mount identity')
            return entry

    def _validate(self, entry):
        with self._lock:
            state = self._sessions.get(entry.owner.session)
            if self._volumes.get(entry.volume) is not entry or state is None:
                raise OwnershipError('Session closed or stale mount')
            if entry.recovery_required:
                raise OwnershipError('RECOVERY REQUIRED')

    def operate(self, owner, volume, action):
        entry = self._lookup(owner, volume)
        with entry.lock:
            self._validate(entry)
            try:
                return action()
            except UntouchedError:
                raise
            except BaseException as exc:
                # D131 (#405): nor a failure the store says left the volume
                # as it was (volume_untouched: a mount whose reads failed).
                if not getattr(exc, 'volume_untouched', False):
                    with self._lock:
                        entry.recovery_required = True
                raise

    def detach(self, owner, volume, persist_and_validate, refused=False):
        """The mount ends and the volume is free; refused: free of this
        session, and retained with none (as retain() leaves it)."""
        entry = self._lookup(owner, volume)
        with entry.lock:
            self._validate(entry)
            try:
                if persist_and_validate() is not True:
                    raise OwnershipError('RECOVERY REQUIRED: persistence not confirmed')
            except BaseException:
                with self._lock:
                    entry.recovery_required = True
                raise
            with self._lock:
                # Disconnect may have closed admission while persistence ran.
                state = self._sessions.get(owner.session)
                if state is None:
                    entry.recovery_required = True
                    raise OwnershipError('RECOVERY REQUIRED: session closed during detach')
                if refused:
                    self._volumes[volume] = Mount(Owner(b'', 0, 0), volume, entry.mode,
                                                  recovery_required=True)
                else:
                    del self._volumes[volume]
                state.volume = None

    def disconnect(self, session, retire_clean=None):
        device = None
        with self._condition:
            state = self._sessions.pop(session, None)
            entry = self._volumes.get(state.volume) if state else None
            if state is not None:
                device = state.key
                self._retiring_devices.add(device)
        try:
            if entry is not None:
                with entry.lock:
                    retired = False
                    if retire_clean is not None:
                        try:
                            retired = retire_clean(entry.owner, entry.volume) is True
                        except Exception:
                            retired = False
                    with self._lock:
                        if retired and self._volumes.get(entry.volume) is entry:
                            del self._volumes[entry.volume]
                        else:
                            entry.recovery_required = True
        finally:
            if device is not None:
                with self._condition:
                    self._retiring_devices.discard(device)
                    self._condition.notify_all()

    def snapshot(self):
        with self._lock:
            return {volume: {'owner': entry.owner, 'mode': entry.mode,
                             'recovery_required': entry.recovery_required}
                    for volume, entry in self._volumes.items()}

    def devices(self):
        """Design 53b (management API): {device: volume or None} of the
        live sessions, read under the lock; nothing changes."""
        with self._lock:
            return {session.device: session.volume for session in self._sessions.values()}

    def sessions(self):
        """Design 91a: [(system, device, volume or None)] of the live
        sessions (devices() keeps one a device number: a shared library's
        0D00 of two systems are two sessions)."""
        with self._lock:
            return [(session.system, session.device, session.volume)
                    for session in self._sessions.values()]

    def note_job(self, session, job):
        """Design 187: whose the volume that this session has mounted is: job,
        jobid and user, those that its MNTS had."""
        with self._lock:
            state = self._sessions.get(session)
            if state is not None:
                state.job = dict(job)

    def mounted(self):
        """Design 187: [(system, device, volume, job, since)] of the live
        sessions with a volume."""
        with self._lock:
            return [(session.system, session.device, session.volume, session.job, session.since)
                    for session in self._sessions.values() if session.volume is not None]

    def holder(self, volume):
        """Design 91a: (system, device) of the live session that has volume
        mounted, or None (not mounted, or its session is gone: retained)."""
        with self._lock:
            entry = self._volumes.get(volume)
            if entry is None:
                return None
            state = self._sessions.get(entry.owner.session)
            if state is None:
                return None
            return state.system, state.device
