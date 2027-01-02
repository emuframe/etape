"""Who serves a library's folder that is on network storage (D212).

The folder lock (per_drive_ownership.FolderLock) is of the file server that
has the folder, and it goes with the connection: that machine restarted, or
the network was cut for longer than it waits, and nothing here is told.  A
second server, on another machine, then gets the lock, and both write the
same tapes.  So, on network storage:

- the owner record, etape-state/.etape-owner.json: the start that has the
  folder (an id of its own, its machine and process) and whether it ended
  well.  Who takes the lock writes its own over the one that it finds.  When
  that one is of another machine and did not end, it then waits TAKE seconds
  before it writes anything else: a server that is alive there reads the
  record meanwhile, and stops;
- a watch, a thread for each library, for one whose folder does not answer
  waits in it: every PERIOD seconds it reads the record and looks at the
  lock.  A lock that was lost is taken again.  A record that is another's
  ends this process, exit status 2, with nothing more written: the folder is
  the other's from then on;
- D223: a write in the folder waits for a look when the last one is of FRESH
  seconds ago (per_drive_fence.own): after a silence, what waited for the
  folder goes on before the watch does, and the folder may be another's.

With "ha" the lease does all this between the nodes.  A node leaves the owner
record too (NodeClaim, D290), for a server without "ha" that lost its lock with
the connection: it looks at this record, and not at the lease.
"""
import datetime
import errno
import json
import logging
import os
import socket
import threading
import time
import uuid

import per_drive_fence as fence
from per_drive_bounded import ended_within
from per_drive_clock import clock
from per_drive_durability import remove_file
from per_drive_ha import exit_now
from per_drive_layout import state_dir, state_path
import per_drive_reading as reading

FILE = '.etape-owner.json'
PERIOD = 5.0                    # seconds between two looks
FRESH = 2 * PERIOD              # a write needs a look that began less than this ago
TAKE = FRESH + 2.0              # what a server that is alive has to see the record
LOOKS = 3                       # of one write, when each answer takes FRESH to come
END_WAIT = 3.0                  # for the last record of a folder, at the stop
EXIT_TAKEN = 2                  # as a start on a folder that another server holds


class Taken(Exception):
    """The folder is another server's; the text is the operator's."""


def machine():
    """(name, id) of this system: the id is of its running kernel (Linux: the
    containers of one machine share it, and its locks) or of its network
    card, for two machines may have one name."""
    try:
        with open('/proc/sys/kernel/random/boot_id', encoding='ascii') as stream:
            return socket.gethostname(), stream.read().strip()
    except OSError:
        return socket.gethostname(), f'{uuid.getnode():012x}'


def _runs(pid, since=None):
    """Whether that process, another one of this system, is there.  since: the
    time of its record; one that began later only has its number (Windows,
    where machine() is the same after a restart of it)."""
    if not isinstance(pid, int) or pid <= 0 or pid == os.getpid():
        return False
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = wintypes.DWORD, wintypes.BOOL, wintypes.DWORD
        kernel.GetExitCodeProcess.argtypes = wintypes.HANDLE, wintypes.LPDWORD
        kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + 4 * (
            ctypes.POINTER(wintypes.FILETIME),)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x1000, False, pid)     # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5             # ERROR_ACCESS_DENIED: it is there
        try:
            code = wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle, code) or code.value != 259:
                return False
            began, *others = (wintypes.FILETIME() for _ in range(4))
            if not kernel.GetProcessTimes(handle, began, *others):
                return True
            ticks = (began.dwHighDateTime << 32) + began.dwLowDateTime      # of 100 ns
            try:
                written = datetime.datetime.fromisoformat(since).timestamp()
            except (TypeError, ValueError):
                return True
            return ticks / 1e7 - 11644473600 <= written + 1     # 1601 to 1970; it has no parts
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')


def text_of(record):
    node = f'node {record["node"]} of ' if record.get('node') else ''
    return (f'{node}{record.get("host") or "?"}, process {record.get("pid") or "?"}, since '
            f'{record.get("time") or "?"}')


def _found(directory):
    """The owner record of a folder, or None: there is none that can be read."""
    try:
        record = json.loads(reading.read_bytes(state_path(directory, FILE)))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def left(directory):
    """Whether the last server of the folder ended well and nobody has made
    anything in etape-state since: a folder lock that is still held is then
    nobody's, of a connection that was lost and whose end the file server has
    not seen (Samba: until its TCP keepalive, minutes or two hours).  The last
    record has the time of etape-state itself: a server that writes no record
    (0.1.4 and before) changes that time when it starts, and it is seen here
    when the mount asks again for the attributes (actimeo, 1 s by default)."""
    record, path = _found(directory), state_path(directory, FILE)
    try:
        return (record is not None and record.get('released') is True
                and os.stat(path).st_mtime_ns == os.stat(path.parent).st_mtime_ns)
    except OSError:
        return False


def is_of(directory, claim):
    """Whether the owner record of the folder is the one of the Claim of this
    id.  The process would not tell: in containers it is often the same one."""
    return (_found(directory) or {}).get('id') == claim


def kept(directory):
    """Design 176.2: the text of a server that has a folder to which this one
    comes late, or None.  A file server that starts again lets the lock of that
    one go for a moment, and to take the folder then would end it whole: so its
    record decides, while it does not say that it let the folder go.  One of
    this machine does while its process runs.  OSError: the folder does not say."""
    path, (host, system) = state_path(directory, FILE), machine()
    if reading.absent(path):
        return None
    try:
        record = json.loads(reading.read_bytes(path))
    except ValueError:                      # of whom, nobody can tell: Claim.take waits
        return None
    if not isinstance(record, dict) or record.get('released') is True:
        return None
    if record.get('host') == host and not (record.get('system') == system
                                           and _runs(record.get('pid'), record.get('time'))):
        return None
    return (f'{text_of(record)}, HAS NOT LET IT GO.  IF NO SERVER RUNS THERE ANY MORE, START THIS '
            'ONE AGAIN ONCE THE FILE SERVER HAS LET THE LOCK OF THAT ONE GO: IT TAKES THE FOLDER '
            'THEN')


def who_holds(directory):
    """For the refusal of a start on a folder whose lock is held: whose the
    owner record says that it is, or ''."""
    record = _found(directory)
    if record is None:
        return ''
    ended = record.get('released') is True
    text = f': {text_of(record)}' + (f', ENDED {record.get("ended") or "?"}' if ended else '')
    if ended or (record.get('host'), record.get('system')) == machine():
        text += ('.  IF NO SERVER RUNS THERE ANY MORE, THE FILE SERVER STILL HAS THE LOCK OF A '
                 'CONNECTION THAT WAS LOST: START AGAIN LATER, OR RESTART ITS FILE SHARING')
    return text


def end_process(event, text):
    """The folder is another server's: no more writes, and the end."""
    fence.trip(text)
    exit_now(EXIT_TAKEN, [('out', json.dumps(event)), ('log', text)])


class Claim:
    """A library's folder, whose lock (a FolderLock that is held) this process
    has: take() before anything of it is written, settle() before the rest."""

    def __init__(self, name, directory, lock, taken=end_process):
        self.name, self.directory, self.lock, self.taken = name, directory, lock, taken
        self.path = state_path(directory, FILE)
        self.id = uuid.uuid4().hex
        host, system = machine()
        self.record = {'id': self.id, 'library': name, 'host': host, 'system': system,
                       'pid': os.getpid(), 'time': _now(), 'released': False}
        self.until = None               # take() found one that did not end: settle() waits
        self.found = None
        self._stop = threading.Event()
        self._thread = None
        self._said = set()              # what the watch said, until all is well
        self._made = False              # etape-state is there: take() made it
        self.seen = clock()             # when a look that found it ours began
        self._failed = None             # the last look of confirm() that failed: (its end, why)
        self._looking = threading.Lock()
        self._told = threading.Lock()   # taken() was called: once
        self._ending = threading.Lock()
        self.ended = False              # release() did all of it

    # -- the record --------------------------------------------------------
    def _read(self):
        """The record of now, or None: there is none.  ValueError: it is not
        one; OSError: the folder does not give it.  D228: 'not found' is also
        what Windows says of a file server that it does not reach, and a
        mount point without its disk of every file: there is no record only
        by the word of the folder that has it."""
        try:
            record = json.loads(reading.read_bytes(self.path))
        except FileNotFoundError:
            if self._made and not reading.absent(self.path, self.path.parent):
                raise reading.unreached(self.path) from None    # it is there again
            return None
        if not isinstance(record, dict):
            raise ValueError('not an object')
        return record

    def _ask(self):
        """A question to the file server itself.  With a delegation, an NFS 4
        client answers the open and the read of the record on its own while
        the server is silent (measured), and statvfs never."""
        if hasattr(os, 'statvfs'):
            try:
                reading.again(lambda: os.statvfs(self.path.parent), self.path)
            except FileNotFoundError as exc:
                raise OSError(errno.EIO, f'{self.path.parent}: THE FOLDER IS NOT THERE') from exc

    def _write(self):
        fence.write_atomic(self.path, json.dumps(self.record, sort_keys=True).encode() + b'\n')

    def _put(self):
        """This start's record, over the one that it finds.  Whether the server
        of that one may be alive."""
        try:
            self.found = self._read()
        except ValueError:                      # of whom, nobody can tell
            self.found = {'released': False}
        fence.make_dir(state_dir(self.directory), exist_ok=True)
        self._made = True
        self.seen = clock()
        self._write()
        found = self.found
        return found is not None and found.get('released') is not True and (
            (found.get('host'), found.get('system'))
            != (self.record['host'], self.record['system'])
            or _runs(found.get('pid'), found.get('time')))

    def _wait_for_it(self):
        self.until = time.monotonic() + TAKE
        logging.warning('ETAPE LIBRARY %s: the last server of %s (%s) did not end well, or is '
                        'still there without the folder\'s lock: nothing is written for %g s, in '
                        'which it stops if it is there', self.name, self.directory,
                        text_of(self.found), TAKE)

    def take(self):
        """This start has the folder: its record, and the watch.  OSError:
        the record was not written."""
        lives = self._put()
        fence.own(self.directory, self.confirm)
        if self.lock.fd is None:                # left(): the watch takes it when it is free
            self.until = time.monotonic() + TAKE
            self._said.add('lost')
            logging.warning('ETAPE LIBRARY %s: the last server of %s ended (%s), and the file '
                            'server still has its lock, of a connection that was lost.  Nothing '
                            'is written for %g s, in which another server would be seen; the '
                            'lock is taken when it is free', self.name, self.directory,
                            text_of(self.found or {}), TAKE)
        elif lives:
            self._wait_for_it()
        self._thread = threading.Thread(target=self._watch, name=f'etape-owner-{self.name}',
                                        daemon=True)
        self._thread.start()
        return self

    def settle(self):
        """Wait for the last server, if it may be alive; Taken when another
        one took the folder meanwhile."""
        if self.until is None:
            return
        time.sleep(max(0.0, self.until - time.monotonic()))
        self.until = None
        try:
            other = self._another()
        except (OSError, ValueError):           # the start's own work says it
            return
        if other is not None:
            raise Taken(self._text(other))
        self._sweep()

    def _sweep(self):
        """The temporary files of the last server.  A rename that it had asked
        for as its file server went silent is made when that one answers it
        again, in this server's folder: with no file to rename, it is not."""
        gone = []
        try:
            left = fence.temporaries(self.directory)
        except OSError as exc:
            left = []
            logging.warning('ETAPE LIBRARY %s: the temporary files of the last server stay in %s '
                            '(%s)', self.name, self.directory, exc)
        for path in left:
            try:
                remove_file(path)
                gone.append(path.name)
            except fence.Fenced:
                raise
            except OSError as exc:
                logging.warning('ETAPE LIBRARY %s: a temporary file of the last server stays: %s '
                                '(%s)', self.name, path, exc)
        if gone:
            logging.info('ETAPE LIBRARY %s: temporary files of the last server removed: %s',
                         self.name, ', '.join(gone))

    # -- the watch ---------------------------------------------------------
    def _another(self):
        """The record when it is of another start, or None."""
        began = clock()
        self._ask()
        record = self._read()
        if record is not None and record.get('id') != self.id:
            return record
        self.seen = began
        return None

    def confirm(self):
        """D223: before a write in the folder: nothing when the last look is
        FRESH; else a look, for the folder may have been silent since, and
        who takes it writes TAKE seconds after its record.  Fenced: it is
        another's; OSError: the folder does not say."""
        asked = clock()
        if asked - self.seen < FRESH:
            return
        with self._looking:             # the others wait for this one's look
            other = self._look_now(asked)
        if other is not None:
            self._gone(other)
            raise fence.Fenced(self._text(other))

    def _look_now(self, asked):
        """confirm()'s look, under _looking: the record of another start, or
        None.  An answer that took FRESH to come says nothing of now."""
        for _ in range(LOOKS):
            began = clock()
            if began - self.seen < FRESH:
                return None
            if self._failed is not None and self._failed[0] >= asked:
                raise OSError(*self._failed[1])     # as the one this thread waited for
            try:
                other = self._another()
            except ValueError:          # of no server: as the watch, which says it
                other, self.seen = None, began
            except OSError as exc:
                self._failed = clock(), (exc.errno, exc.strerror or str(exc))
                raise
            if other is not None or clock() - began < FRESH:
                return other
        why = errno.ETIMEDOUT, f'{self.directory} takes more than {FRESH:g} s to say whose it is'
        self._failed = clock(), why
        raise OSError(*why)

    def _gone(self, other):
        """The folder is another server's: taken(), once."""
        if not self._stop.is_set() and self._told.acquire(blocking=False):
            self.taken({'event': 'folder_taken', 'library': self.name,
                        'folder': str(self.directory), 'by': other.get('host'),
                        'pid': other.get('pid')}, self._text(other))

    def _text(self, other):
        return (f'ETAPE LIBRARY {self.name}: ANOTHER SERVER HAS TAKEN {self.directory} '
                f'({text_of(other)}): THIS ONE WRITES NOTHING MORE AND STOPS')

    def _watch(self):
        while not self._stop.wait(PERIOD):
            try:
                if not self.look():
                    return
            except Exception:
                logging.exception('ETAPE LIBRARY %s: the watch of its folder failed', self.name)

    def look(self):
        """One look; False when the folder is another's."""
        why, other = None, None                 # why: (what it is, its text)
        try:
            other = self._another()
        except (OSError, ValueError) as exc:
            why = 'record', f'its owner record cannot be read ({exc})'
        if other is None and not self._stop.is_set():
            again, lost = self._look_at_lock()
            why = lost or why
            if again:
                try:                            # had while it was lost, and let go
                    other = self._another()
                except (OSError, ValueError):
                    pass
                if other is None:
                    logging.warning('ETAPE LIBRARY %s: the folder lock was lost with the '
                                    'connection and is taken again', self.name)
        if other is not None:
            self._gone(other)
            return False
        if why is None:
            self._said.clear()
        elif why[0] not in self._said:
            self._said.add(why[0])
            logging.warning('ETAPE LIBRARY %s: %s; it is looked at again every %g s', self.name,
                            why[1], PERIOD)
        return True

    def _look_at_lock(self):
        """(whether it was lost and is held again, or why it is not held)."""
        try:
            if self.lock.held():
                return False, None
            return True, None
        except OSError:
            pass
        try:
            self.lock.retake()
        except PermissionError:
            return False, ('lost', 'the folder lock was lost, and it is not free: the file server '
                           'still has the one of the lost connection, or another server takes it')
        except OSError as exc:
            return False, ('lock', f'its folder lock cannot be looked at, nor taken again, now '
                           f'({exc})')
        return True, None

    # -- the end -----------------------------------------------------------
    def release(self, wait=None):
        """The orderly end, once nothing writes there: "released", with the
        lock still held.  False: the folder does not take it in time, and
        nothing else that asks for the folder may be waited for."""
        with self._ending:
            if self.ended:
                return True
            self._stop.set()
            if not ended_within(wait or END_WAIT, {self.name: self._release}):
                logging.warning('ETAPE LIBRARY %s: its folder does not answer: the next server '
                                'of another machine will wait %g s', self.name, TAKE)
                return False
            self.ended = True
            fence.disown(self.directory)
            return True

    def _release(self):
        if self._thread is not None:
            self._thread.join()                 # it may be waiting for the folder
        try:
            if self._another() is None:
                self.record.update(released=True, ended=_now())
                self._write()
                fence.set_time(self.path, os.stat(self.path.parent).st_mtime_ns)      # left()
        except (OSError, ValueError) as exc:
            logging.warning('ETAPE LIBRARY %s: the end of this server is not in its owner record '
                            '(%s)', self.name, exc)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.release()


class NodeClaim(Claim):
    """A node's: its owner record, with no lock and no watch.  The lease tells
    it of another node, and no server without "ha" starts while it advances."""

    def __init__(self, name, directory, node, epoch):
        super().__init__(name, directory, None)
        self.record.update(node=node, epoch=epoch)

    def take(self):
        # A node that was here before has been waited for with its lease.
        if self._put() and 'epoch' not in self.found:
            self._wait_for_it()
        return self

    def settle(self):
        """Wait for the server without "ha" that had the folder, if it may be
        alive.  The record may be another's afterwards, of one that began
        meanwhile and saw the lease: that one goes, and the first too."""
        if self.until is not None:
            time.sleep(max(0.0, self.until - time.monotonic()))
            self.until = None
            self._sweep()
