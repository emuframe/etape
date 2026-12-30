"""Whose the files are that a tool makes in the server's folders.

A systemd installation runs the server as an account of its own, and an
administrator runs the tools as root: what they make there would be root's,
0600, and the server could not open it (D217).  What the tool makes is given
to the owner of the folder it is in.  Nothing is done where there are no such
owners (Windows), nor for a user that is not root.
"""
import os
from pathlib import Path

import per_drive_reading as reading


def as_root(euid=None):
    """Whether this process is root's (POSIX)."""
    if euid is None:
        if os.name == 'nt' or not hasattr(os, 'geteuid'):
            return False
        euid = os.geteuid()
    return euid == 0


def tool_owner(folder, euid=None):
    """(uid, gid) of `folder` when this tool runs as root and the folder is
    another user's (a systemd installation runs the server as its own
    account): what the tool makes there is given to that owner.  None when
    not POSIX, not root, the folder is root's or cannot be read."""
    if not as_root(euid):
        return None
    try:
        info = os.stat(folder)
    except OSError:
        return None
    if info.st_uid == 0:
        return None
    return info.st_uid, info.st_gid


def closed(path):
    """What to say of a file or folder that this user may not open.  root is
    nobody on a NAS (NFS, root_squash)."""
    return (f'{path} cannot be opened by this user: run this as the account of the server'
            + (' (on a NAS, root has no rights in its folders)' if as_root() else ''))


def no_folder(folder, do=''):
    """Why `folder` is not one that this tool can work in, or None: to root,
    one on a NAS that is there looks as one that is not.  do: what to do when
    it is not there."""
    try:
        os.listdir(folder)
    except PermissionError:
        return closed(folder)
    except OSError as exc:
        if reading.passing(exc, folder):
            return (f'{folder} cannot be looked at now ({exc.strerror or exc}): does its file '
                    'server answer?')
        return f'{folder} is not a folder{do}'
    return None


def why_not(exc):
    """In a few words, why something could not be read."""
    if isinstance(exc, PermissionError) and exc.filename:
        return closed(exc.filename)
    detail = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
    return f'{exc.__class__.__name__}: {detail}'


def give_back(owner, roots, paths=(), maker=0, chown=None):
    """Every file and folder under `roots` (and each of `paths`) that
    `maker` (root) owns, given to `owner`.  A path that went away is
    skipped.  The names given back."""
    if owner is None:
        return []
    chown = chown or (lambda path, uid, gid: os.chown(path, uid, gid, follow_symlinks=False))
    found = []
    for root in roots:
        root = Path(root)
        if not root.exists():
            continue
        found.append(root)
        for folder, folders, files in os.walk(root):
            found += [Path(folder) / name for name in folders + files]
    found += [Path(p) for p in paths]
    given = []
    for path in found:
        try:
            info = os.lstat(path)
        except OSError:
            continue
        if info.st_uid == maker and (info.st_uid, info.st_gid) != tuple(owner):
            chown(str(path), *owner)
            given.append(path)
    return given
