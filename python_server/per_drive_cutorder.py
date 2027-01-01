"""D64, D100 and design 146.10: how far an order that puts a new tape in a
volume's place got, read from the disk after a failure or a cut.

Three orders do it: a reclaim (its label stub), a replacement and a return to
scratch (the blank template).  Each writes the new tape first, whole, beside
the image under a pending name (per_drive_cloudstate.ORDERS); then it moves
what the volume was to a folder of its own in quarantine, the image before
the ledger; then the pending file takes the image's name.

A pending file says that an order was given, never that it moved anything:
the image of a tape that is only in the cloud is missing before the order as
well.  began() looks for what was taken away.  An order that took nothing
away has not begun: its file is removed, at once when it fails (moves()) and
by the next one, the maintenance or the next start after a cut (cut(),
settle()), and the volume is what it was.  One that began is finished by its
own module; until then nobody can mount the volume.
"""
from contextlib import contextmanager, nullcontext
import logging
import os
from pathlib import Path
import re

import per_drive_cloudstate as cloudstate
import per_drive_fence as fence
import per_drive_reading as reading
from per_drive_durability import (Ledger, RecoveryRequired, _compute_evidence, replace_file,
                                  sync_directory)
from per_drive_layout import ledger_path, state_dir
from per_drive_times import by_age, folder_stamp

QUARANTINE = 'quarantine'
RECLAIM, REPLACE, RETURN = cloudstate.ORDERS
# How the name of the folder that each makes ends, after the VOLSER.
SUFFIX = {RECLAIM: '-scratch', REPLACE: '', RETURN: '-scratch'}
# A pending file, or what a cut left of the temporary one that becomes it
# (per_drive_fence.temporary_name).
_LEFT = re.compile(r'\.([A-Z0-9]{6})\.(' + '|'.join(cloudstate.ORDERS)
                   + r')(\.[A-Z0-9]{1,8}\.[0-9a-f]{32}\.tmp)?')


def pending_file(directory, volume, order):
    return Path(directory) / f'.{volume}.{order}'


def _there(path):
    """OSError when that cannot be known: it is neither yes nor no."""
    return not reading.absent(path, link=True)


def _folder(directory, volume, suffix):
    """The folder of quarantine that a cut order was filling: the newest of
    its kind, or None.  Not one that has a ledger already while the volume's
    is still in its place: that is of another order, whatever its stamp says
    (the clock may have been put back)."""
    ledger, quarantine = ledger_path(directory, volume), Path(directory) / QUARANTINE
    folders = by_age(quarantine / entry.name for entry in reading.entries(quarantine)
                     if entry.name.endswith(f'-{volume}{suffix}'))
    if _there(ledger):
        folders = [folder for folder in folders if not _there(folder / ledger.name)]
    return folders[-1] if folders else None


def tries(path):
    """The attempts of the move of one of the volume's files.  The image is
    tried once: whoever has it open may keep it.  The others are open for a
    moment, for who only reads them, and an order that took the image must
    not stop there."""
    return 1 if path.suffix == '.aws' else None


def join_folder(directory, volume, suffix, now=None):
    """Where the rest of the volume goes when its order is finished."""
    target = _folder(directory, volume, suffix)
    if target is None:
        target = Path(directory) / QUARANTINE / f'{folder_stamp(now)}-{volume}{suffix}'
        fence.make_dir(target, parents=True, exist_ok=False)
    return target


def began(directory, volume, order):
    """Whether the order whose pending file is there took anything away.  The
    image goes first, and then the ledger.  With the ledger there and no
    image, a volume that could not be only in the cloud had its image here,
    and it went: one that never had a copy (all those of before the cloud),
    or whose CLEAN ledger names another image than its copy's.  Of the others
    the image is in the order's folder, and is the ledger's when that one is
    CLEAN: without it the tape is in the cloud all the same, and the order can
    be given again."""
    directory = Path(directory)
    image = directory / f'{volume}.aws'
    if _there(image):
        return False
    if not _there(ledger_path(directory, volume)):
        return True
    if not _there(cloudstate.path(directory, volume)):
        return True
    try:
        latest = Ledger(directory, volume).latest
    except RecoveryRequired:
        latest = None
    clean = latest is not None and latest['state'] == 'CLEAN'
    if clean:
        state = cloudstate.read(directory, volume)      # None: damaged, it says nothing
        if state is not None and not cloudstate.is_current(state, latest['image']):
            return True
    folder = _folder(directory, volume, SUFFIX[order])
    if folder is None or not _there(folder / image.name):
        return False
    if not clean:
        return True
    moved, committed = folder / image.name, latest['image']
    if moved.stat().st_size < committed['size']:
        return False
    try:
        evidence = _compute_evidence(moved, image.name)
    except RecoveryRequired:
        return False
    return all(evidence[name] == committed[name] for name in cloudstate.IMAGE)


def cut(directory, volume, order):
    """An order of this kind that a cut left and that has to be finished.
    What is left of one that never began is removed.  For who holds the
    volume."""
    if not _there(pending_file(directory, volume, order)):
        return False
    if began(directory, volume, order):
        return True
    _drop(directory, volume, order)
    return False


def _drop(directory, volume, order):
    """The order took nothing away: its empty folder goes, then its file."""
    folder = _folder(directory, volume, SUFFIX[order])
    if folder is not None and not any(folder.iterdir()):
        fence.remove_dir(folder)
    fence.remove(pending_file(directory, volume, order), missing_ok=True)
    logging.warning('ETAPE %s: an order (%s) was cut %s', volume, order,
                    'before it moved anything: it is not done, and the volume is what it was'
                    if _there(Path(directory) / f'{volume}.aws') else
                    'before it took the ledger: it is not done, and what it had moved, if '
                    'anything, is in quarantine')


@contextmanager
def keeping(target):
    """What fails here says in which folder is what the volume held (`kept`,
    its name), for who answers for the order."""
    try:
        yield
    except OSError as exc:
        exc.kept = Path(target).name
        raise


@contextmanager
def moves(directory, volume, order, tape, stamp):
    """An order's moves: gives (its pending file, with the new `tape` whole;
    its folder of quarantine, of this stamp, empty).  A failure before
    anything is moved leaves nothing of the order: what was answered as failed
    is not done later.  After that the failure says where the volume's files
    are (keeping()), the pending file stays, and the order is finished."""
    pending = pending_file(directory, volume, order)
    target = Path(directory) / QUARANTINE / f'{stamp}-{volume}{SUFFIX[order]}'
    made = False
    try:
        fence.write_atomic(pending, tape)
        fence.make_dir(target, parents=True, exist_ok=False)
        made = True
        yield pending, target
    except fence.Fenced:
        raise
    except Exception as failed:
        try:
            if made and any(target.iterdir()):
                failed.kept = target.name
            else:
                if made:
                    fence.remove_dir(target)
                fence.remove(pending, missing_ok=True)
        except fence.Fenced:
            raise
        except OSError as exc:
            logging.error('ETAPE %s: what is left of an order that failed (%s) could not be looked '
                          'at or removed: %s.  The maintenance of the library, or the next start '
                          'of the server, does it', volume, pending.name, exc)
        raise


def take_place(directory, volume, pending):
    """The moves are done: the pending file takes the image's name.  Design
    186: what was moved is on the disk before it, and it before the fresh
    ledger that comes next.  A file system that does not write the names of
    two folders in their order could leave the new tape with the old ledger
    after a power cut, or the old one with the new: a volume retained for
    nothing."""
    image = Path(directory) / f'{volume}.aws'
    sync_directory(state_dir(directory))
    replace_file(pending, image, attempts=1)
    sync_directory(directory)
    return image


def _left(directory):
    """(name, volume, order, whether it is a temporary) of each file left."""
    with os.scandir(directory) as entries:
        found = [_LEFT.fullmatch(entry.name) for entry in entries]
    return sorted((m.group(), m[1], m[2], m[3] is not None) for m in found if m)


def volumes(directory, order):
    """The volumes that have a pending file of this order."""
    return [volume for _, volume, name, temporary in _left(directory)
            if name == order and not temporary]


def settle(directory, hold=None):
    """What is left of the orders that did not begin is removed: at the
    server's start, when those that began have been finished, and by the
    maintenance, when the file of one that failed could not be removed then
    (hold: the catalog's maintenance(); a volume that somebody has is left as
    it is, for its order may be in course).  {file name: 'removed', or 'kept':
    it could not be looked at, or began and is not finished}."""
    done = {}
    for name, volume, order, temporary in _left(directory):
        done[name] = 'removed'
        try:
            with nullcontext(True) if hold is None else hold(volume) as mine:
                if not mine:
                    done[name] = 'kept'
                elif temporary:
                    fence.remove(Path(directory) / name, missing_ok=True)
                elif cut(directory, volume, order):
                    done[name] = 'kept'
                    if hold is None:
                        logging.error('ETAPE %s: its order (%s) began and is not finished: the '
                                      'volume cannot be mounted', volume, order)
        except fence.Fenced:
            raise
        except OSError as exc:
            logging.error('ETAPE %s not settled: %s', name, exc)
            done[name] = 'kept'
    return done
