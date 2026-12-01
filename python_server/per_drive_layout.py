"""Where the server keeps its own files beside the tapes (user 09-10).

The tape directory holds the volumes (VOLSER.aws), the folder lock, the
transient sync candidates and quarantine/.  The ledgers and the state files
of the server and of its tools go to STATE_DIR, so the directory sorted by
date shows the tapes.  The folder lock stays beside the tapes: it guards the
directory.

check() is the start's guard: a STATE_DIR that is not a directory refuses
the start.  (Until 26-11-2026 a start also moved the ledgers and state files
a server of before 09-10 had left beside the tapes; that server is long
gone, and a file in the old place is not read.)
"""
from pathlib import Path

STATE_DIR = 'etape-state'


class LayoutConflict(ValueError):
    """STATE_DIR exists and is not a directory: the server has no place
    for its ledgers and state files."""


def state_dir(directory):
    return Path(directory) / STATE_DIR


def state_path(directory, name):
    return state_dir(directory) / name


def ledger_path(directory, volume):
    return state_dir(directory) / f'.{volume}.etape-ledger'


def check(directory):
    """Refuse (LayoutConflict) a tape directory whose STATE_DIR is a file
    or a link: nothing is chosen for it and nothing is written."""
    target = state_dir(directory)
    if target.is_symlink() or (target.exists() and not target.is_dir()):
        raise LayoutConflict(f'{STATE_DIR} is not a directory')
