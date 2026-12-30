"""Who else reads a file on Windows (D244).

There a file takes the access of its folder, and a folder made by hand under
the root of a disk takes one that lets every user of the machine read it.  The
API token, the users and the tapes are in such a folder when nobody narrowed
it.  The server says so when it starts and changes nothing: it does not know
which account will run it next, nor who else was given that folder.
"""
import os
import re

# The groups of every user, as the text form of a descriptor names them.
WIDE = {'WD': 'Everyone', 'AU': 'Authenticated Users', 'BU': 'Users', 'DU': 'Domain Users',
        'IU': 'INTERACTIVE', 'AN': 'ANONYMOUS LOGON', 'BG': 'Guests'}
# The text has DU for the machine's own domain only: of another, and of a
# machine without one (its group None: every local account), the number.
_EVERY_ACCOUNT = re.compile(r'S-1-5-21-\d+-\d+-\d+-513')
_ACE = re.compile(r'\((\w+);(\w*);(\w*);[^;)]*;[^;)]*;([^;)]+)')
_READ = re.compile(r'(?:[A-Z]{2})*?(?:GA|GR|FA|FR|CC)')      # CC: the bit of FILE_READ_DATA


def readers(sddl):
    """The names of WIDE that a file's access list, in text (SDDL), lets
    read it."""
    if not sddl.startswith('D:') or 'NO_ACCESS_CONTROL' in sddl:
        return ['Everyone']                     # no list at all: no limit
    found = []
    for kind, flags, rights, who in _ACE.findall(sddl):
        reads = (int(rights, 16) & 1 if rights.startswith('0x') else _READ.match(rights))
        if _EVERY_ACCOUNT.fullmatch(who):
            who = 'DU'
        if kind == 'A' and 'IO' not in flags and who in WIDE and reads:
            found.append(WIDE[who])
    return sorted(set(found))


def access_list(path):
    """The access list of a file, in text.  OSError when it cannot be read."""
    import ctypes
    from ctypes import wintypes
    advapi, kernel = ctypes.WinDLL('advapi32', use_last_error=True), ctypes.WinDLL('kernel32')
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    descriptor, text = ctypes.c_void_p(), wintypes.LPWSTR()
    by_name = advapi.GetNamedSecurityInfoW
    to_text = advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW
    by_name.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p,
                        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    by_name.restype = wintypes.DWORD
    to_text.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                        ctypes.c_void_p]
    # A file (SE_FILE_OBJECT, 1), its access list (DACL_SECURITY_INFORMATION, 4).
    error = by_name(str(path), 1, 4, None, None, None, None, ctypes.byref(descriptor))
    if error:
        raise ctypes.WinError(error)
    try:
        if not to_text(descriptor, 1, 4, ctypes.byref(text), None):     # SDDL_REVISION_1
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return text.value
        finally:
            kernel.LocalFree(text)
    finally:
        kernel.LocalFree(descriptor)


def read_by_others(path):
    """The groups of every user of the machine that read this file: [] with
    none, and on a system that is not Windows (there the mode says it)."""
    return readers(access_list(path)) if os.name == 'nt' else []
