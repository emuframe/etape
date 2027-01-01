"""D279 (design 180): is there room for a copy of a tape?

New data that goes over the labels at the end of a tape, or anywhere inside
it, is written in a copy of the tape made first: the image that is committed
never changes.  A tape of gigabytes was copied without a look at the disk: it
failed when the disk was full, after filling it for everybody else, and left
there what it had written.

A copy starts only when the disk has its bytes and a part more (what others
write meanwhile), and what the other copies of the same disk still have to
write is not free.  Nothing here waits: whoever asks for a copy that does not
fit gets NoRoom at once.  A disk that does not say how much it has free is
tried, as before.

That is while nothing of the volume has changed.  Once its ledger says DIRTY a
refusal loses what the job wrote as surely as a full disk does, and the disk
may take the copy without the part more, or compress it: it is tried, and the
others count its bytes (refuse=False).
"""
from contextlib import contextmanager
import errno
import os
import shutil
import threading

MARGIN = 256 << 20            # the most that a copy asks over its own bytes: else an eighth
SMALL = 1 << 20               # a shorter copy is not worth the question
FULL = (errno.ENOSPC, errno.EDQUOT)
disk_usage = shutil.disk_usage

_lock = threading.Lock()      # of _copies, never held in a call to the disk
_copies = []                  # [disk, bytes, callable: how many are written] of each one


class NoRoom(OSError):
    """The disk has no room for this copy of `needed` bytes or, without its
    `free` ones, was full once that many were written."""

    def __init__(self, needed, free=None, others=0):
        super().__init__(errno.ENOSPC, 'NO ROOM TO COPY THE TAPE')
        self.needed, self.free, self.others = needed, free, others

    def __str__(self):
        if self.free is None:
            return f'THE DISK WAS FULL AFTER {self.needed} BYTES OF A COPY OF THE TAPE'
        rest = f' ({self.others} OF THEM FOR OTHER COPIES)' if self.others else ''
        return f'IT NEEDS A COPY OF {self.needed} BYTES, AND ITS DISK HAS {self.free} FREE{rest}'


def is_full(exc):
    return isinstance(exc, OSError) and exc.errno in FULL


class WriteRefused(ValueError):
    """A write that was refused for want of room with nothing of its volume
    changed: not its image, nor its ledger."""


def _disk(folder):
    return os.stat(folder).st_dev


@contextmanager
def reserved(folder, needed, written, refuse=True):
    """Room for a copy of `needed` bytes in this folder's disk while the body
    makes it, or NoRoom (never without `refuse`); written: how many it has
    written."""
    if needed < SMALL:
        yield
        return
    try:
        disk, usage = _disk(folder), disk_usage(folder) if refuse else None
    except OSError:
        yield
        return
    mine = [disk, needed, written]
    with _lock:
        if usage is not None and usage.total:
            others = sum(max(size - done(), 0) for where, size, done in _copies if where == disk)
            if usage.free < needed + min(needed // 8, MARGIN) + others:
                raise NoRoom(needed, usage.free, others)
        _copies.append(mine)
    try:
        yield
    finally:
        with _lock:
            _copies[:] = [each for each in _copies if each is not mine]


def check(folder, needed):
    """NoRoom, when a copy of `needed` bytes that is made later would not fit now."""
    with reserved(folder, needed, int):
        pass
