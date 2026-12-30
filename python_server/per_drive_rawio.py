"""Design 103 phase 2, step S2 (HA2_DESIGN 1.6): unbuffered I/O of one
4096-byte record, for the lease files.

A standby that reads an old counter believes a live holder is dead, so every
lease read and write bypasses the client caches:

- Windows: CreateFileW with FILE_FLAG_NO_BUFFERING | FILE_FLAG_WRITE_THROUGH,
  sharing read, write and delete; ReadFile/WriteFile at offset 0 (an
  OVERLAPPED gives the offset on a synchronous handle) from a buffer aligned
  on 4096 bytes; FlushFileBuffers after a write.
- Linux: O_DIRECT | O_DSYNC with an mmap buffer (page aligned), pwrite and
  preadv at offset 0, fdatasync after a write.
- Anything else: unbuffered I/O is refused (UnbufferedIOError).

The record is always exactly RECORD_SIZE bytes: one sector, one request.
read_back() is the exception: the bytes of a range of any file, read the
same way (design 150: what a flush left on another machine).  It alone makes
a read that its folder cut again (D210): who holds the lease has seconds to
renew it, and looks again at the next beat.
`direct_io=False` gives plain buffered I/O with fsync, only for a local-disk
test (the "ha" key `direct_io`, HA2_DESIGN 1.3).

    create_exclusive(path, record) -> RecordHandle   CREATE_NEW / O_EXCL
    open_record(path, create=False) -> RecordHandle  rewrites offset 0
    read_record(path) -> bytes                       open, read, close
    read_back(path, start, end, each) -> chunks      a file's bytes [start, end)
    check_directory(directory) -> dict               does DIR take it?
"""
import ctypes
import errno
import functools
import os
import secrets
import sys
import threading
from pathlib import Path

import per_drive_reading as reading
from per_drive_clock import clock

RECORD_SIZE = 4096
ALIGN = 4096


class UnbufferedIOError(OSError):
    """The filesystem (or the platform) refuses unbuffered I/O."""


def _refused(path, detail):
    return UnbufferedIOError(errno.EINVAL,
                             f'THE FILESYSTEM REFUSES UNBUFFERED I/O ({detail})', str(path))


def _check_record(record):
    if not isinstance(record, (bytes, bytearray, memoryview)):
        raise TypeError('a record is bytes')
    if len(record) != RECORD_SIZE:
        raise ValueError(f'a record is {RECORD_SIZE} bytes, not {len(record)}')


# --------------------------------------------------------------------------
# Windows
# --------------------------------------------------------------------------

if sys.platform == 'win32':
    from ctypes import wintypes

    _k32 = ctypes.WinDLL('kernel32', use_last_error=True)

    GENERIC_READ = 0x80000000
    GENERIC_WRITE = 0x40000000
    FILE_SHARE_ALL = 0x1 | 0x2 | 0x4          # read, write, delete
    CREATE_NEW = 1
    OPEN_EXISTING = 3
    OPEN_ALWAYS = 4
    FILE_ATTRIBUTE_NORMAL = 0x80
    FILE_FLAG_WRITE_THROUGH = 0x80000000
    FILE_FLAG_NO_BUFFERING = 0x20000000
    _INVALID_HANDLE = ctypes.c_void_p(-1).value
    # Error codes that mean "not like this" rather than "not there".
    _REFUSAL_CODES = {1, 50, 87, 1784}        # INVALID_FUNCTION, NOT_SUPPORTED,
    #                                           INVALID_PARAMETER, INVALID_USER_BUFFER

    class _OVERLAPPED(ctypes.Structure):
        _fields_ = [('Internal', ctypes.c_size_t), ('InternalHigh', ctypes.c_size_t),
                    ('Offset', wintypes.DWORD), ('OffsetHigh', wintypes.DWORD),
                    ('hEvent', wintypes.HANDLE)]

    _CreateFileW = _k32.CreateFileW
    _CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                             wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _CreateFileW.restype = wintypes.HANDLE
    _ReadFile = _k32.ReadFile
    _ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                          ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(_OVERLAPPED)]
    _ReadFile.restype = wintypes.BOOL
    _WriteFile = _k32.WriteFile
    _WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                           ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(_OVERLAPPED)]
    _WriteFile.restype = wintypes.BOOL
    _FlushFileBuffers = _k32.FlushFileBuffers
    _FlushFileBuffers.argtypes = [wintypes.HANDLE]
    _FlushFileBuffers.restype = wintypes.BOOL
    _CloseHandle = _k32.CloseHandle
    _CloseHandle.argtypes = [wintypes.HANDLE]
    _CloseHandle.restype = wintypes.BOOL

    def _winerror(path, what, refusal=True):
        code = ctypes.get_last_error()
        if refusal and code in _REFUSAL_CODES:
            return _refused(path, f'{what}: WinError {code} {ctypes.FormatError(code).strip()}')
        return OSError(None, f'{what}: {ctypes.FormatError(code).strip()}', str(path), code)

    class _AlignedBuffer:
        """size bytes on a 4096 boundary, inside a bigger ctypes buffer that
        this object keeps alive."""

        def __init__(self, size=RECORD_SIZE):
            self.size = size
            self._raw = ctypes.create_string_buffer(size + ALIGN)
            base = ctypes.addressof(self._raw)
            self.address = (base + ALIGN - 1) & ~(ALIGN - 1)
            self.view = (ctypes.c_char * size).from_address(self.address)

        def load(self, record):
            ctypes.memmove(self.address, bytes(record), RECORD_SIZE)

        def take(self, n):
            return ctypes.string_at(self.address, n)

    def _win_open(path, access, disposition):
        handle = _CreateFileW(str(path), access, FILE_SHARE_ALL, None, disposition,
                              FILE_ATTRIBUTE_NORMAL | FILE_FLAG_NO_BUFFERING
                              | FILE_FLAG_WRITE_THROUGH, None)
        if handle == _INVALID_HANDLE or handle is None:
            raise _winerror(path, 'CreateFileW')
        return handle

    def _win_write(handle, buffer, path, flush):
        done = wintypes.DWORD(0)
        overlapped = _OVERLAPPED()                # Offset 0
        if not _WriteFile(handle, buffer.address, RECORD_SIZE, ctypes.byref(done),
                          ctypes.byref(overlapped)):
            raise _winerror(path, 'WriteFile')
        if done.value != RECORD_SIZE:
            raise OSError(errno.EIO, f'WriteFile wrote {done.value} of {RECORD_SIZE} bytes', str(path))
        if flush and not _FlushFileBuffers(handle):
            raise _winerror(path, 'FlushFileBuffers', refusal=False)

    def _win_read(handle, buffer, path, offset=0):
        done = wintypes.DWORD(0)
        overlapped = _OVERLAPPED(Offset=offset & 0xFFFFFFFF, OffsetHigh=offset >> 32)
        if not _ReadFile(handle, buffer.address, buffer.size, ctypes.byref(done),
                         ctypes.byref(overlapped)):
            if ctypes.get_last_error() == 38:     # ERROR_HANDLE_EOF: an empty file
                return b''
            raise _winerror(path, 'ReadFile')
        return buffer.take(done.value)

    def _win_close(handle):
        _CloseHandle(handle)


# --------------------------------------------------------------------------
# Linux
# --------------------------------------------------------------------------

_LINUX = sys.platform.startswith('linux') and hasattr(os, 'O_DIRECT')

if _LINUX:
    import mmap

    def _linux_open(path, flags):
        try:
            return os.open(path, flags | os.O_DIRECT | getattr(os, 'O_DSYNC', 0), 0o644)
        except OSError as exc:
            if exc.errno == errno.EINVAL:
                raise _refused(path, f'open with O_DIRECT: {exc.strerror}') from exc
            raise

    def _linux_write(fd, buffer, path, flush):
        try:
            n = os.pwrite(fd, buffer, 0)
        except OSError as exc:
            if exc.errno == errno.EINVAL:
                raise _refused(path, f'pwrite with O_DIRECT: {exc.strerror}') from exc
            raise
        if n != RECORD_SIZE:
            raise OSError(errno.EIO, f'pwrite wrote {n} of {RECORD_SIZE} bytes', str(path))
        if flush:
            os.fdatasync(fd)

    def _linux_read(fd, buffer, path, offset=0):
        try:
            n = os.preadv(fd, [buffer], offset)
        except OSError as exc:
            if exc.errno == errno.EINVAL:
                raise _refused(path, f'preadv with O_DIRECT: {exc.strerror}') from exc
            raise
        return bytes(buffer[:n])


def _direct_supported():
    return sys.platform == 'win32' or _LINUX


# --------------------------------------------------------------------------
# The handle
# --------------------------------------------------------------------------

class RecordHandle:
    """An open lease file whose offset 0 can be rewritten (and read) many
    times.  One writer thread at a time is assumed; a lock keeps a close
    from racing a write."""

    def __init__(self, path, direct_io, os_handle, buffer):
        self.path = Path(path)
        self.direct_io = direct_io
        self._handle = os_handle
        self._buffer = buffer
        self._lock = threading.Lock()

    @property
    def closed(self):
        return self._handle is None

    def write(self, record, flush=True):
        """Rewrite the record at offset 0 and (by default) flush it to the
        storage.  Raises OSError; nothing is retried here."""
        _check_record(record)
        with self._lock:
            if self._handle is None:
                raise ValueError(f'{self.path}: the record handle is closed')
            if not self.direct_io:
                os.lseek(self._handle, 0, os.SEEK_SET)
                n = os.write(self._handle, bytes(record))
                if n != RECORD_SIZE:
                    raise OSError(errno.EIO, f'write wrote {n} of {RECORD_SIZE} bytes', str(self.path))
                if flush:
                    os.fsync(self._handle)
            elif sys.platform == 'win32':
                self._buffer.load(record)
                _win_write(self._handle, self._buffer, self.path, flush)
            else:
                self._buffer[:] = bytes(record)
                _linux_write(self._handle, self._buffer, self.path, flush)

    def read(self):
        """The bytes at offset 0 through this handle (up to RECORD_SIZE)."""
        with self._lock:
            if self._handle is None:
                raise ValueError(f'{self.path}: the record handle is closed')
            return _read_open(self._handle, self._buffer, self.path, self.direct_io)

    def close(self):
        with self._lock:
            handle, self._handle = self._handle, None
        if handle is not None:
            _close_raw(handle, self.direct_io)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


def _new_buffer(direct_io, size=RECORD_SIZE):
    if not direct_io:
        return None
    if sys.platform == 'win32':
        return _AlignedBuffer(size)
    return mmap.mmap(-1, size)


def _read_open(handle, buffer, path, direct_io, offset=0):
    if not direct_io:
        os.lseek(handle, 0, os.SEEK_SET)
        return os.read(handle, RECORD_SIZE)
    if sys.platform == 'win32':
        return _win_read(handle, buffer, path, offset)
    return _linux_read(handle, buffer, path, offset)


def _open(path, direct_io, *, write, disposition):
    """disposition: 'new' (exclusive), 'existing', 'always'."""
    if direct_io and not _direct_supported():
        raise _refused(path, f'no unbuffered I/O on {sys.platform}')
    if not direct_io:
        flags = (os.O_RDWR if write else os.O_RDONLY) | getattr(os, 'O_BINARY', 0)
        if disposition == 'new':
            flags |= os.O_CREAT | os.O_EXCL
        elif disposition == 'always':
            flags |= os.O_CREAT
        return os.open(path, flags, 0o644)
    if sys.platform == 'win32':
        access = GENERIC_READ | (GENERIC_WRITE if write else 0)
        how = {'new': CREATE_NEW, 'existing': OPEN_EXISTING, 'always': OPEN_ALWAYS}[disposition]
        return _win_open(path, access, how)
    flags = os.O_RDWR if write else os.O_RDONLY
    if disposition == 'new':
        flags |= os.O_CREAT | os.O_EXCL
    elif disposition == 'always':
        flags |= os.O_CREAT
    return _linux_open(path, flags)


def _close_raw(handle, direct_io):
    if not direct_io or sys.platform != 'win32':
        os.close(handle)
    else:
        _win_close(handle)


# --------------------------------------------------------------------------
# The functions
# --------------------------------------------------------------------------

def create_exclusive(path, record, direct_io=True):
    """Create `path` only if it does not exist (CREATE_NEW / O_CREAT|O_EXCL),
    write `record` at offset 0 and flush it.  Raises FileExistsError when
    the file exists.  Returns the open handle; the caller closes it.

    A failure after the create leaves the file (empty or torn): the name is
    taken, whatever happened to the record."""
    _check_record(record)
    handle = _open(path, direct_io, write=True, disposition='new')
    result = RecordHandle(path, direct_io, handle, _new_buffer(direct_io))
    try:
        result.write(record)
    except BaseException:
        result.close()
        raise
    return result


def open_record(path, create=False, direct_io=True):
    """Open an existing record file (or create it with create=True, not
    exclusively) for rewriting at offset 0."""
    handle = _open(path, direct_io, write=True, disposition='always' if create else 'existing')
    return RecordHandle(path, direct_io, handle, _new_buffer(direct_io))


def read_record(path, direct_io=True):
    """Open, read RECORD_SIZE bytes at offset 0, close: a fresh read each
    call.  Returns fewer bytes for a short file (an empty one gives b'')."""
    handle = _open(path, direct_io, write=False, disposition='existing')
    try:
        return _read_open(handle, _new_buffer(direct_io), path, direct_io)
    finally:
        _close_raw(handle, direct_io)


READ_BACK_SIZE = 1 << 20


def read_back(path, start, end, each=None):
    """Design 150: the bytes [start, end) of a file, in chunks, as the
    storage gives them now and never from this system's cache.  A file that
    ends before `end` gives fewer; UnbufferedIOError where there is no such
    read (nothing was given then).  A request may be answered in part in the
    middle of a file (Linux): only one that brings nothing new is its end.
    each: as in per_drive_reading."""
    if start >= end:
        return
    handle = reading.again(lambda: _open(path, True, write=False, disposition='existing'),
                           path, each)
    try:
        first = start & ~(ALIGN - 1)             # both ends of a request are aligned
        buffer = _new_buffer(True, min(READ_BACK_SIZE, (end - first + ALIGN - 1) & ~(ALIGN - 1)))
        while start < end:
            offset = start & ~(ALIGN - 1)
            data = reading.again(functools.partial(_read_open, handle, buffer, path, True, offset),
                                 path, each)[start - offset:end - offset]
            if not data:
                return
            yield data
            start += len(data)
    finally:
        _close_raw(handle, True)


def check_directory(directory, direct_io=True):
    """Whether `directory` takes the lease's I/O: an exclusive create, a
    rewrite through the handle, a fresh read that gives the record back.
    Only its own probe file is made and removed.  Returns a dict with ok,
    error and the times in ms."""
    path = Path(directory) / f'.etape-rawio-probe-{os.getpid()}-{secrets.token_hex(4)}'
    first = (b'ETAPE RAWIO PROBE 1' + b' ' * RECORD_SIZE)[:RECORD_SIZE - 1] + b'\n'
    second = (b'ETAPE RAWIO PROBE 2' + b' ' * RECORD_SIZE)[:RECORD_SIZE - 1] + b'\n'
    result = {'directory': str(directory), 'direct_io': direct_io, 'ok': False, 'error': None}
    made = False
    try:
        t0 = clock()
        handle = create_exclusive(path, first, direct_io=direct_io)
        made = True
        t1 = clock()
        try:
            handle.write(second)
            t2 = clock()
        finally:
            handle.close()
        t3 = clock()
        data = read_record(path, direct_io=direct_io)
        t4 = clock()
        result.update(create_ms=round((t1 - t0) * 1000, 3), write_ms=round((t2 - t1) * 1000, 3),
                      read_ms=round((t4 - t3) * 1000, 3))
        if data != second:
            result['error'] = f'A FRESH READ GAVE {len(data)} BYTES THAT ARE NOT THE RECORD WRITTEN'
        else:
            result['ok'] = True
    except UnbufferedIOError as exc:
        result['error'] = f'{exc.strerror}'
    except OSError as exc:
        result['error'] = f'{type(exc).__name__}: {exc}'
    finally:
        if made or os.path.lexists(path):         # the name is this probe's own
            try:
                os.remove(path)
            except OSError as exc:
                result['cleanup_error'] = str(exc)
    return result
