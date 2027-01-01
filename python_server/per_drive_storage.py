"""Design 145: what a library's folder is stored on.

A library may live on a disk of this system or on another machine's (NFS,
SMB).  On another machine's four things change (design 144, 145.4 and
150): what is written is flushed in groups and read back from that machine
(D202: it may restart between the write and the synchronize; on NFS, and where
its files cannot be read past this system's cache, each write request ends
with a flush), a file's identity leaves out the device number and the ctime (they
change with a remount), the users database does not use WAL, and mount
options that lose data or locks without a word stop the start.

describe() says which one it is, settle() compares it with the library's
"storage" key and check() tries, at the start, what the store needs of a
file system.  This module never decides on a volume.
"""
from collections import namedtuple
import ntpath
import os
import re
import time
import uuid

import per_drive_durability as durability
import per_drive_fence as fence
import per_drive_rawio as rawio
import per_drive_reading as reading
from per_drive_layout import state_dir

LOCAL, NETWORK, UNKNOWN = 'local', 'network', 'unknown'
KINDS = (LOCAL, NETWORK)                        # what a configuration may say
AUTOMOUNT = 'autofs'            # what a folder is on until somebody enters it

# kind; fstype and source as the system names them; options: the mount
# options (Linux), () elsewhere; mounted: the mount point or drive.
Storage = namedtuple('Storage', 'kind fstype source options mounted')

NETWORK_TYPES = frozenset({'nfs', 'nfs4', 'cifs', 'smb3', 'smbfs', '9p', 'virtiofs', 'ceph',
                           'glusterfs', 'lustre', 'gpfs', 'beegfs', 'afs', 'ocfs2', 'gfs2'})
LOCAL_TYPES = frozenset({'ext2', 'ext3', 'ext4', 'xfs', 'btrfs', 'zfs', 'f2fs', 'jfs', 'reiserfs',
                         'bcachefs', 'ntfs', 'ntfs3', 'fuseblk', 'vfat', 'exfat', 'msdos', 'tmpfs',
                         'ramfs', 'overlay', 'overlayfs', 'aufs'})
# Options under which a write or a lock is lost without an error.  NFS soft:
# a write that timed out may be dropped.  CIFS "soft" is not here: it is the
# client's default, and its error reaches the flush, or the read back.
REFUSED_OPTIONS = {
    'nfs': ('soft', 'softerr', 'nolock', 'nocto', 'local_lock=all', 'local_lock=flock',
            'local_lock=posix'),
    'cifs': ('nobrl', 'nostrictsync', 'cache=loose'),
}
FAMILY = {'nfs': 'nfs', 'nfs4': 'nfs', 'cifs': 'cifs', 'smb3': 'cifs', 'smbfs': 'cifs'}

_DRIVE_KINDS = {2: ('removable', LOCAL), 3: ('fixed', LOCAL), 4: ('remote', NETWORK),
                5: ('cdrom', LOCAL), 6: ('ramdisk', LOCAL)}      # GetDriveTypeW


class StorageRefused(ValueError):
    """A folder that cannot hold a library; its text says why."""


class NotMounted(StorageRefused):
    """The folder is the place where the network one goes, without it."""


# -- which storage ---------------------------------------------------------------

def _unescape(text):
    """mountinfo writes a blank, a tab, a newline and a backslash in octal."""
    return re.sub(r'\\([0-7]{3})', lambda m: chr(int(m.group(1), 8)), text)


def parse_mountinfo(text):
    """[(mount point, fstype, source, options)] of /proc/self/mountinfo
    (proc(5)), in the file's order: a later mount hides an earlier one."""
    out = []
    for line in text.splitlines():
        left, separator, right = line.partition(' - ')
        fields, rest = left.split(' '), right.split(' ')
        if not separator or len(fields) < 6 or len(rest) < 3:
            continue
        options = [o for part in (fields[5], rest[2]) for o in part.split(',') if o]
        out.append((_unescape(fields[4]), rest[0], _unescape(rest[1]),
                    tuple(dict.fromkeys(options))))
    return out


def kind_of(fstype):
    if fstype in NETWORK_TYPES or fstype.startswith('fuse.'):
        return NETWORK
    return LOCAL if fstype in LOCAL_TYPES else UNKNOWN


def _mountinfo():
    try:
        with open('/proc/self/mountinfo', encoding='utf-8', errors='surrogateescape') as stream:
            return stream.read()
    except OSError:
        return ''


def _describe_posix(path, mountinfo):
    if mountinfo is None:
        found = _describe_posix(path, _mountinfo())
        if found.fstype != AUTOMOUNT:
            return found
        # D219: a stat does not mount what an automount has; opening it does.
        try:
            os.scandir(path).close()
        except OSError:
            pass                        # it stays an automount: settle() says it
        mountinfo = _mountinfo()
    found = None
    for mounted, fstype, source, options in parse_mountinfo(mountinfo):
        inside = path == mounted or path.startswith(mounted.rstrip('/') + '/')
        if inside and (found is None or len(mounted) >= len(found.mounted)):
            found = Storage(kind_of(fstype), fstype, source, options, mounted)
    return found or Storage(UNKNOWN, '', '', (), '')


def _windows_drive_type(root):
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root))


def _describe_windows(path, drive_type):
    if path.startswith('\\\\?\\UNC\\'):
        path = '\\\\' + path[8:]
    elif path.startswith('\\\\?\\'):
        path = path[4:]
    drive = ntpath.splitdrive(path)[0]
    if drive.startswith('\\\\'):
        return Storage(NETWORK, 'remote', drive, (), drive)
    name, kind = _DRIVE_KINDS.get((drive_type or _windows_drive_type)(drive + '\\'),
                                  ('', UNKNOWN))
    return Storage(kind, name, drive, (), drive)


def is_share(path):
    """Whether a path of Windows is of another machine by its name
    (\\\\server\\share), which is all that is looked at."""
    return os.name == 'nt' and _describe_windows(str(path), lambda root: 0).kind == NETWORK


def describe(path, *, windows=None, mountinfo=None, drive_type=None):
    """The Storage of a folder that exists.  windows, mountinfo and
    drive_type are for the tests."""
    if os.name == 'nt' if windows is None else windows:
        return _describe_windows(str(path), drive_type)
    return _describe_posix(str(path), mountinfo)


def refused_options(storage):
    """The mount options of this storage that lose data or locks."""
    return [option for option in REFUSED_OPTIONS.get(FAMILY.get(storage.fstype), ())
            if option in storage.options]


def settle(name, directory, declared=None, storage=None):
    """(LOCAL or NETWORK, Storage) for a library's folder, or StorageRefused.

    declared is the library's "storage" key.  Without it, what the system
    says (one it does not know counts as local, as before design 145).  A
    folder declared "network" that is on a disk of this system is most
    likely a mount point with nothing mounted: served, it would be an empty
    library, and then a second one."""
    storage = describe(directory) if storage is None else storage
    if storage.fstype == AUTOMOUNT:
        raise NotMounted(
            f'LIBRARY {name}: NOTHING IS MOUNTED ON {directory} (AN AUTOMOUNT THAT COULD NOT MOUNT '
            'IT): DOES THE FILE SERVER ANSWER?')
    if declared == NETWORK and storage.kind == LOCAL:
        raise NotMounted(
            f'LIBRARY {name}: "storage" IS "network" BUT {directory} IS ON A LOCAL FILE SYSTEM '
            f'({storage.fstype} {storage.source}): IS THE NETWORK FOLDER MOUNTED?')
    if declared == LOCAL and storage.kind == NETWORK:
        raise StorageRefused(
            f'LIBRARY {name}: "storage" IS "local" BUT {directory} IS ON NETWORK STORAGE '
            f'({storage.fstype} {storage.source}): SAY "storage": "network"')
    kind = declared or (NETWORK if storage.kind == NETWORK else LOCAL)
    if kind == NETWORK:
        bad = refused_options(storage)
        if bad:
            raise StorageRefused(
                f'LIBRARY {name}: {directory} IS MOUNTED WITH {", ".join(bad)}, WHICH CAN LOSE '
                f'DATA OR LOCKS WITHOUT AN ERROR: MOUNT IT WITHOUT '
                f'{"IT" if len(bad) == 1 else "THEM"}')
    return kind, storage


def takes_groups(storage):
    """Design 150: whether a flush may wait for a group of writes.  Not on
    NFS: closing a file there already sends it to the server's disk and says
    whether it got there, so a group would save nothing."""
    return FAMILY.get(storage.fstype) != 'nfs'


def drops_unlocked(storage):
    """D223: whether the system throws away what was written under a lock that
    was lost, with an error for who wrote it.  NFS 4 (measured, kernel 6.18):
    each write carries its lock.  NFS 3 has the locks apart, and SMB sends all
    of it when the connection is back."""
    return storage.fstype == 'nfs4'


def own_shared_lock_refuses(storage):
    """D211: whether a process cannot make exclusive the shared lock of a
    range that it has, as SQLite does to write: the SMB client of Linux takes
    the shared one for another's."""
    return FAMILY.get(storage.fstype) == 'cifs'


# -- what the store needs of it ----------------------------------------------------

CHECK_PREFIX = '.etape-storage-check-'


def _expect(condition, what):
    if not condition:
        raise OSError(what)


def _write(path, data, mode='xb'):
    with fence.open_write(path, mode) as stream:
        stream.write(data)
        stream.fsync()


def _read_while_locked(path):
    """Whether a file that is locked and written is read by another open file,
    as the store reads an image that it is writing."""
    with fence.open_write(path, 'r+b', own_name=True) as stream:
        if not fence.lock(stream):
            return False
        stream.write(b'4')
        stream.fsync()
        try:
            return b''.join(rawio.read_back(path, 0, 1)) == b'4'
        except OSError:
            return False


def check(directory):
    """Try in `directory`/etape-state, with small files of its own, what the
    store does with an image and a ledger: create exclusively, append and
    flush, rename over a file, and the identity after a rename.  Returns the
    milliseconds it took and whether a file can be read past this system's
    cache (design 150; not every file system has it, and the store then
    flushes each write); StorageRefused with the first thing that fails.  Where
    a lock keeps a late write out (drops_unlocked), the files of the folder
    are locked from here on while they are written."""
    folder = state_dir(directory)
    started = time.monotonic()
    step = 'CREATE A FOLDER'
    paths = []
    try:
        fence.make_dir(folder, exist_ok=True)
        for old in folder.glob(CHECK_PREFIX + '*'):     # one that a cut left
            fence.remove(old, missing_ok=True)
        token = uuid.uuid4().hex
        first, second = (folder / f'{CHECK_PREFIX}{token}.{n}' for n in (1, 2))
        paths = [first, second]
        step = 'CREATE AND FLUSH A FILE'
        _write(first, b'1' * 4096)
        step = 'REFUSE TO CREATE A FILE THAT EXISTS'
        try:
            _write(first, b'')
        except FileExistsError:
            pass
        else:
            raise OSError('it was created twice')
        step = 'APPEND TO A FILE'
        _write(first, b'2' * 4096, 'ab')
        _expect(os.stat(first).st_size == 8192, 'its size is wrong')
        step = 'READ BACK WHAT WAS FLUSHED'
        try:
            # From past the first 4096: a file system may want requests on a
            # larger boundary, and offset 0 is on every one.
            again = b''.join(rawio.read_back(first, 4500, 8193))
        except rawio.UnbufferedIOError:
            read_back = False
        else:
            _expect(again == b'2' * 3692, 'it gives other bytes')
            read_back = True
        step = 'RENAME A FILE OVER ANOTHER'
        _write(second, b'3')
        before = os.stat(first)
        durability.replace_file(first, second)
        durability.sync_directory(folder)
        _expect(not first.exists(), 'the old name is still there')
        _expect(reading.read_bytes(second) == b'1' * 4096 + b'2' * 4096, 'its bytes are wrong')
        step = 'KEEP A FILE\'S SIZE AND TIME IN A RENAME'
        after = os.stat(second)
        _expect((before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns),
                'they changed')
        step = 'WRITE A FILE THAT IS LOCKED'
        if drops_unlocked(describe(directory)) and _read_while_locked(second):
            fence.lock_files(directory)
    except fence.Fenced:
        raise
    except OSError as exc:
        raise StorageRefused(f'{directory}: ITS STORAGE CANNOT {step}: '
                             f'{exc.strerror or exc}') from exc
    finally:
        for path in paths:
            try:
                fence.remove(path, missing_ok=True)
            except OSError:
                pass
    return round((time.monotonic() - started) * 1000, 1), read_back
