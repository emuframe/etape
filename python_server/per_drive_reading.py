"""D210: how the server reads a file of a library's folder.

On Linux, in a folder of another machine (SMB), a read that is on its way
when the connection is lost may end with EAGAIN; the same read, a moment
later, is good.  Python says nothing of it: readinto() and read() of a raw
file give None, and readall() (Path.read_bytes(), a buffered file read whole)
gives what had already come, as if the file ended there.  A good image was
one cut short, and its tape was retained; a ledger, an index or a state was
damaged or, worse, an older one.

So each read of such a file goes through here.  One that is cut is made again
from the same place, for LIMIT seconds at most, and then it is an OSError, as
of any folder that does not answer (D131, D206): never the end of the file.
test_d210_read_gate.py refuses a read made any other way.

  open_read(path)     open(path, 'rb')
  read_bytes(path)    Path(path).read_bytes()
  read_text(path)     Path(path).read_text()
  again(call, name)   for the calls of os that raise BlockingIOError

each(), of who reads in the background, is asked before each repeat: it gives
the reading up by raising.

And how it knows that a file is not there (D228, D242).  A file server that
is not reached says 'not found' too: Windows gives 53, 67 or 3 (of a drive
that is not connected) at once, open() makes a FileNotFoundError without a
code of any of them, and exists(), is_file(), is_dir() and glob() say no to
every error.  So a name is not there only when the folder that should hold it
is, and says so; anything else is an OSError that is no FileNotFoundError:

  open_read(path) and the two above    their FileNotFoundError is that answer
  present(path)       whether it is there
  absent(path)        whether it is not, by the word of its folder
  stat(path)          os.stat(path), or None: it is not, by the same word
  plain(path)         whether it is there and is a file, not a link
  entries(folder)     what is in it: nothing, by the word of the one above
  passing(exc, folder)    whether an error of a folder may go by itself

test_d228_there_gate.py refuses a question made any other way.
"""
import errno
import functools
import io
import logging
import os
from pathlib import Path
from stat import S_ISREG
import time

import per_drive_progress as progress
from per_drive_layout import STATE_DIR

# z/OS waits 60 s for a byte of an answer (per_drive_progress), and a read
# that has not come back counts there as no progress.
LIMIT = 30.0
PAUSE, PAUSE_MOST = 0.02, 0.5       # before the first repeat, and the longest
_SMALL = 1 << 16                    # a file read whole is asked for its size past this

# ERROR_BAD_NETPATH and ERROR_BAD_NET_NAME: FileNotFoundError on Windows, of a
# file server it does not reach or of a share that server does not export yet.
_UNREACHABLE = frozenset({53, 67})
# The folders of a library that its server makes when it needs them: where
# they are not, it is the library's own that says what is in them.
_MADE = frozenset({STATE_DIR, 'quarantine'})
_TRIES = 3                          # of the open of a file that is there and is not
# The errors of a folder that stay until somebody mends them; of any other
# (EIO, ETIMEDOUT, ESTALE, EHOSTDOWN...) a file server may be on its way back.
LASTING = frozenset((errno.EROFS, errno.EACCES, errno.EPERM, errno.ENOENT, errno.ENOTDIR,
                     errno.EISDIR, errno.ELOOP, errno.ENAMETOOLONG))
_NO_NAME = 123                      # ERROR_INVALID_NAME: an EINVAL, as those of the network
# ERROR_NOT_READY, ERROR_SHARING_VIOLATION and ERROR_LOCK_VIOLATION: they go by themselves.
_HELD = frozenset({21, 32, 33})


def gone(exc):
    """Whether this error is the folder's answer that a name is not there,
    and not a file server that does not answer."""
    return (isinstance(exc, (FileNotFoundError, NotADirectoryError))
            and getattr(exc, 'winerror', None) not in _UNREACHABLE)


def unreached(path):
    """The error of a file whose folder does not say whether it is there: no
    FileNotFoundError, which its callers take for a missing file."""
    return OSError(errno.EIO, f'{path}: ITS FOLDER DOES NOT ANSWER')


def _asked(path, link=False):
    """What os.stat() gives, or None: its answer was that it is not there."""
    try:
        return os.lstat(path) if link else os.stat(path)
    except OSError as exc:
        if gone(exc):
            return None
        if isinstance(exc, FileNotFoundError):
            raise unreached(path) from exc
        raise


def present(path, link=False):
    """Whether a file or a folder is there; an OSError when that could not
    be known.  Path.exists() says False then too (Python 3.14): a volume
    whose file server had stopped looked like one with no ledger.  link: the
    name itself, not what a link of that name leads to."""
    return _asked(path, link) is not None


def _made(path):
    """The folder of a library that its server makes when it needs it, and
    that this path is or is in; or None.  By its name: a library must not be
    kept under a folder of one of these names (INSTALL, 5)."""
    return next((each for each in (path, *path.parents) if each.name in _MADE), None)


def _holder(path):
    """The folder whose word it is that this path is not there: its own, or
    the library's for what is in a folder that the server makes when it needs
    it.  (Who knows that such a folder has been there names it to absent(): a
    mount point without its disk is a folder too, an empty one.)"""
    folder = Path(path).parent
    made = _made(folder)
    return folder if made is None else made.parent


def _told(path, folder=None):
    """`path` is not there: OSError unless the folder that should hold it
    (`folder`, or _holder()) is."""
    folder = _holder(path) if folder is None else folder
    if not present(folder):
        raise OSError(errno.EIO, f'{folder}: THE FOLDER IS NOT THERE')


def absent(path, folder=None, link=False):
    """Whether a file of a library's folder is not there and the folder that
    should hold it (`folder`, or _holder()) is; an OSError when it could not
    be known, or that folder is not there."""
    if present(path, link):
        return False
    _told(path, folder)
    return True


def stat(path, link=False):
    """os.stat(path), or None when it is not there (absent())."""
    found = _asked(path, link)
    if found is None:
        _told(path)
    return found


def plain(path):
    """Whether there is a file of this name, and it is no link."""
    found = stat(path, link=True)
    return found is not None and S_ISREG(found.st_mode)


def entries(folder):
    """os.scandir(folder).  Nothing, when there is no such folder: only of one
    that the server makes when it needs it, and by the word of the library's
    (absent()).  An OSError, before the first entry or half way, when that is
    not known."""
    folder = Path(folder)
    for _ in range(_TRIES):
        try:
            with os.scandir(folder) as listing:
                yield from listing
            return
        except FileNotFoundError as exc:
            if not gone(exc):
                raise unreached(folder) from exc
            if absent(folder, None if _made(folder) else folder):
                return
    raise unreached(folder)                     # it is there, and it is not listed


def _held(exc):
    """Whether an EACCES is of a file that another program holds for itself,
    or of a disk that is not ready.  open() on Windows gives it for them, for
    one that has no permission and for a damaged disk, without the code of the
    system: the system is asked again."""
    if os.name != 'nt':
        return False
    if exc.winerror is not None or not isinstance(exc.filename, str):
        return exc.winerror in _HELD
    import _winapi
    try:
        _winapi.CloseHandle(_winapi.CreateFile(
            os.fspath(exc.filename), _winapi.GENERIC_READ, 0x7, 0, _winapi.OPEN_EXISTING, 0, 0))
    except OSError as again:
        return again.winerror in _HELD
    return True                                 # it is let now


def passing(exc, folder):
    """Whether this error of a library's folder may go by itself, so that a
    start is tried again: not one that stays until somebody mends it, and
    'not found' only when neither the folder nor one above it is there to
    say so (a file server that is not reached, a drive not connected yet)."""
    if exc.errno == errno.EACCES:
        return _held(exc)
    if not isinstance(exc, FileNotFoundError):
        return exc.errno not in LASTING and getattr(exc, 'winerror', None) != _NO_NAME
    folder = Path(folder)
    try:
        return not any(present(each) for each in (folder, *folder.parents))
    except OSError:
        return True


def _repeat(call, name, each):
    """call(), which was cut, until it is not."""
    began, pause, times = time.monotonic(), PAUSE, 0
    while True:
        if each is not None:
            each()
        time.sleep(pause)
        pause, times = min(2 * pause, PAUSE_MOST), times + 1
        try:
            got = call()
        except BlockingIOError:
            got = None
        seconds = time.monotonic() - began
        if got is not None:
            progress.tick()
            logging.warning('ETAPE %s: a read that its folder cut was made again (%d in %.1f s)',
                            name, times, seconds)
            return got
        if seconds >= LIMIT:
            raise BlockingIOError(errno.EAGAIN, f'ITS FOLDER HAS CUT THIS READ FOR {seconds:.0f} S',
                                  str(name))


def again(call, name, each=None):
    """What call() gives, made again while it is cut (None, or
    BlockingIOError); BlockingIOError after LIMIT seconds of it."""
    try:
        got = call()
    except BlockingIOError:
        got = None
    return _repeat(call, name, each) if got is None else got


class ReadFile(io.FileIO):
    """A raw file open for reading that never gives None, nor a part of
    readall() as the whole."""

    def __init__(self, path, each=None):
        super().__init__(path)
        self._each = each

    def readinto(self, buffer):
        count = super().readinto(buffer)
        if count is None:
            count = _repeat(functools.partial(super().readinto, buffer), self.name, self._each)
        return count

    def read(self, size=-1):
        if size is None or size < 0:
            return self.readall()
        data = super().read(size)
        if data is None:
            data = _repeat(functools.partial(super().read, size), self.name, self._each)
        return data

    def readall(self):
        # Python's own, with one buffer of the file's size, gives what had
        # come before a cut: the read after it says whether that was all.
        parts, want = [super().readall() or b''], _SMALL
        while part := self.read(want):
            parts.append(part)
            want = max(os.fstat(self.fileno()).st_size - self.tell(), 0) + _SMALL
        return parts[0] if len(parts) == 1 else b''.join(parts)


def _open(path, each):
    for _ in range(_TRIES):
        try:
            return again(functools.partial(ReadFile, path, each), path, each)
        except FileNotFoundError:
            if absent(path):
                raise
    raise unreached(path)               # it is there, and it cannot be opened


def open_read(path, buffering=-1, each=None):
    """open(path, 'rb', buffering).  FileNotFoundError: its folder says that
    there is no such file."""
    raw = _open(path, each)
    if buffering == 0:
        return raw
    if buffering < 0:                   # as open() does
        buffering = max(min(raw._blksize, 8 << 20), io.DEFAULT_BUFFER_SIZE)
    return io.BufferedReader(raw, buffering)


def read_bytes(path):
    with open_read(path, buffering=0) as stream:
        return stream.readall()


def read_text(path, encoding='utf-8'):
    with io.TextIOWrapper(open_read(path), encoding=encoding) as stream:
        return stream.read()
