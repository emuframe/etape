"""The names in one folder that begin with a prefix, without listing it.

RX (12-10, design 36.12): the publication sweep and the load's .pending
check looked for '.VOLSER.' names by listing tapes and etape-state whole
(~9,500 entries, ~57 ms; sixteen mounts or FSYNs at once, 0.7-1.3 s each,
because concurrent listings of one folder do not scale).  On Windows the
kernel filters a wildcard search (FindFirstFileW '<prefix>*'): 0.3 ms, about
1 ms with sixteen at once.  NTFS compares names without case, so the search
may return more than the exact prefix; the names are filtered again here,
without case, and each caller keeps its own exact test.  Elsewhere,
os.scandir with the same filter.
"""
import os

import per_drive_reading as reading

if os.name == 'nt':
    import ctypes
    from ctypes import wintypes

    _KERNEL32 = ctypes.WinDLL('kernel32', use_last_error=True)

    class _FindData(ctypes.Structure):
        _fields_ = [('attributes', wintypes.DWORD), ('created', wintypes.FILETIME),
                    ('accessed', wintypes.FILETIME), ('written', wintypes.FILETIME),
                    ('size_high', wintypes.DWORD), ('size_low', wintypes.DWORD),
                    ('reserved0', wintypes.DWORD), ('reserved1', wintypes.DWORD),
                    ('name', wintypes.WCHAR * 260), ('short_name', wintypes.WCHAR * 14)]

    _KERNEL32.FindFirstFileW.restype = wintypes.HANDLE
    _KERNEL32.FindFirstFileW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_FindData)]
    _KERNEL32.FindNextFileW.restype = wintypes.BOOL
    _KERNEL32.FindNextFileW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_FindData)]
    _KERNEL32.FindClose.restype = wintypes.BOOL
    _KERNEL32.FindClose.argtypes = [wintypes.HANDLE]
    _INVALID = wintypes.HANDLE(-1).value
    _FILE_NOT_FOUND, _PATH_NOT_FOUND, _NO_MORE_FILES = 2, 3, 18


def prefix_names(directory, prefix):
    """Every entry name of `directory` that starts with `prefix` (compared
    without case).  FileNotFoundError if the folder does not exist; any other
    failure is an OSError, never a shorter answer, and that of a file server
    that is not reached no FileNotFoundError (D242)."""
    if not prefix or any(c in prefix for c in '*?<>"/\\'):
        raise ValueError('Invalid listing prefix')
    folded = prefix.casefold()
    if os.name != 'nt':
        with os.scandir(directory) as entries:
            return [e.name for e in entries if e.name.casefold().startswith(folded)]
    found = _FindData()
    handle = _KERNEL32.FindFirstFileW(os.path.join(os.fspath(directory), prefix + '*'),
                                      ctypes.byref(found))
    if handle == _INVALID:
        error = ctypes.get_last_error()
        if error == _FILE_NOT_FOUND:
            if not reading.present(directory):
                raise FileNotFoundError(2, 'No such folder', os.fspath(directory))
            return []
        if error == _PATH_NOT_FOUND:
            raise FileNotFoundError(2, 'No such folder', os.fspath(directory))
        failed = ctypes.WinError(error)
        if isinstance(failed, FileNotFoundError):
            raise reading.unreached(directory) from failed
        raise failed
    names = []
    try:
        while True:
            name = found.name
            if name not in ('.', '..') and name.casefold().startswith(folded):
                names.append(name)
            if not _KERNEL32.FindNextFileW(handle, ctypes.byref(found)):
                error = ctypes.get_last_error()
                if error != _NO_MORE_FILES:
                    raise ctypes.WinError(error)
                return names
    finally:
        _KERNEL32.FindClose(handle)
