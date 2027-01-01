"""Design 69 (27-10): the scratch catalog of a stand-alone library.

Units in no tape library (MODE=STANDALONE on the z/OS side) have no RMM and
no OAM: this catalog is the only authority on which of the library's
volumes are scratch.  It keeps the file and format of design 32
(per_drive_scratchsync: .etape-scratch.json in the library's etape-state,
replaced atomically), but nothing RMM says changes it:

  SCRV (RMM returns a volume)   answers 2, not the library's;
  SCRA (design 69)              reserves a SCRATCH volume for one unit;
  MNTS with MNTS_SCRATCH        consumes it: PRIVATE (source MOUNT);
  MNTS to write a SCRATCH one   PRIVATE too (a specific write, VOL=SER=:
                                without a tape manager the job's data
                                makes the tape private);
  MNTS to write any other       PRIVATE from its first write: every mount
                                that writes gives it another "since", which
                                the operator's return to scratch names;
  the management API            registers new volumes and returns a
                                PRIVATE one to scratch (source ADMIN).

A volume with no entry is UNKNOWN, never scratch.  Reservations live in
memory only (volume -> unit and deadline, RESERVE_SECONDS) and are lost on
a restart: a MNTS_SCRATCH mount of a SCRATCH volume nobody holds is
admitted as this unit's.  Rotation (27-10, the STC retries SCRA when it
cannot use a candidate): a SCRA takes the eligible SCRATCH volume least
recently reserved or mounted (never used first, then the oldest use, ties
by VOLSER); the use time is kept in memory and, whenever the entry is
written anyway (a mount, a return to scratch), in the entry ("last_used").

A volume is eligible when it is SCRATCH, not reserved, not mounted on any
unit, its image exists and the server does not retain it (store.retains:
the catalog's recovery_required, a ledger that is not CLEAN or cannot be
read), the same refusal a MNTS would meet.

Return to scratch (the operator's, by the API): the old image and ledger go
to quarantine/<stamp>-<volser>-scratch (the 32c reclaim's folder, purged
after quarantine_days), a fresh scratch template (tape_init: VOL1 and a
zero HDR1, no unexpired data set: z/OS without a tape manager asks IEC507D
only before overwriting an unexpired one) takes its place with a CLEAN
ledger, and the journal .etape-standalone.jsonl records it.
"""
import logging
import threading
import time
import uuid
from pathlib import Path

import per_drive_cloudstate as cloudstate
import per_drive_cutorder as cutorder
import per_drive_fence as fence
import per_drive_reading as reading
import tape_init
from per_drive_durability import Ledger, RecoveryRequired, absent, replace_file, validate_volume
from per_drive_layout import ledger_path, state_path
from per_drive_ownership import OwnershipError, unit_label
from per_drive_policy import EligibilityError
from per_drive_protocol import SCRA_EMPTY, SCRA_RESERVED
from per_drive_release import retained_digest
from per_drive_replacement import (APPROVALS, QUARANTINE, _sha256, append, cut_after_moves, finish_cut,
                                   install_template, refuse_unrooted, replace_one,
                                   volume_files)
from per_drive_scratchsync import FILE, PRIVATE, SCRATCH, ScratchState, _valid, read
from per_drive_times import entry_epoch, folder_stamp, stamps, utc_stamp

JOURNAL = '.etape-standalone.jsonl'
RESERVE_SECONDS = 300.0
MAX_ADD = 1000
# D43 (27-10): z/OS can reject every scratch a unit mounts (RMM without an
# OPENRULE IGNORE for these volumes: EDG4027I, SASCR JOB00317) and asks
# again each time.  Nothing written, none is consumed, so the rotation would
# mount them forever: as an operator gives up after a few rejected tapes, a
# unit that unloaded REJECT_LIMIT scratches in a row unwritten, each within
# REJECT_WINDOW seconds of the last, is answered none until it writes or
# the window passes.
REJECT_LIMIT = 8
REJECT_WINDOW = 120.0


def is_blank(directory, volume):
    """D200: no job wrote on the volume: its image is the blank one, byte by
    byte, and its ledger names no other (a commit whose rename to VOLSER.aws
    did not happen: the next mount puts it in place)."""
    name = f'{volume}.aws'
    latest = Ledger(directory, volume).latest
    return ((latest is None or latest['image']['name'] == name)
            and tape_init.is_scratch_image(Path(directory) / name, volume))


class StandaloneCatalog(ScratchState):
    """The authoritative scratch state of one stand-alone library.

    store: the library's PerDriveStore (mounted and retained volumes, the
    folder of the images); clock: monotonic seconds of the reservations'
    deadlines; wall: epoch seconds of the uses (rotation).

    Design 91a: a unit is its device number, or (system, device) when the
    server names systems (per_drive_ownership.unit_key): a stand-alone
    library shared by two systems (91.15) keeps its one catalog and its
    one lock, so a reservation stays atomic across the systems, and the
    0D00 of one system never takes the reservation of the other's."""

    standalone = True

    def __init__(self, path, volumes, store=None, clock=time.monotonic, wall=time.time,
                 reserve_seconds=RESERVE_SECONDS):
        self.path = Path(path)
        self.volumes = frozenset(volumes)
        self.lock = threading.Lock()
        self.store = store
        self.clock, self.wall = clock, wall
        self.reserve_seconds = float(reserve_seconds)
        self.reserved = {}          # volume -> (device, deadline)
        self.used = {}              # volume -> epoch of its last reservation or mount
        self.unwritten = {}         # D43: device -> (scratches in a row unwritten, last)
        self.unreadable = None
        try:
            loaded = read(self.path)
        except (OSError, ValueError) as exc:
            if isinstance(exc, OSError) and reading.passing(exc, self.path.parent):
                raise               # D258: the file is there, its folder fails now
            # No volume is scratch until the file is repaired: it is never
            # rewritten from an empty view (the operator's registrations
            # would be lost).
            logging.error('ETAPE stand-alone catalog %s not read (%s): no volume is scratch, '
                          'the file is kept as it is', self.path, exc)
            self.unreadable = str(exc)
            loaded = {}
        self.entries = {v: dict(e) for v, e in loaded.items() if v in self.volumes and _valid(e)}
        for volume, entry in self.entries.items():
            used = entry_epoch(entry, 'last_used')
            if used is not None:
                self.used[volume] = used

    def _adopt(self, entries):
        if self.unreadable is not None:
            raise OSError(f'stand-alone catalog not readable at start ({self.unreadable}): '
                          'not rewritten')
        super()._adopt(entries)

    # -- RMM never reaches it ---------------------------------------------------
    def released(self, volume, now=None, rmm_time=None):
        """SCRV: RMM's notice is never about a stand-alone volume."""
        return 2

    def mark_reclaimed(self, volume, when):
        """Never reclaimed (the operator returns volumes to scratch)."""

    # -- reservations ---------------------------------------------------------------
    def _expire(self, now):
        for volume, (device, deadline) in list(self.reserved.items()):
            if deadline <= now:
                del self.reserved[volume]
                logging.info('ETAPE stand-alone scratch %s: reservation for unit %s expired',
                             volume, unit_label(device))

    def _eligible(self, volume, mounted, written):
        """written: takes the volumes that are not blank (D200)."""
        if volume in mounted or volume in self.reserved:
            return False
        store = self.store
        if store is None:
            return True
        try:
            if store.retains(volume):
                return False
            if is_blank(store.directory, volume):
                return True
            written.append(volume)
        except Exception:                   # no image or unreadable: refused at its mount
            pass
        return False

    def _not_scratch(self, volumes, now=None):
        """D200: SCRATCH volumes that hold what a job wrote, whose PRIVATE was
        lost: PRIVATE again, or a scratch mount would write over it.  Every
        scratch volume here has the blank image: the operator's registration
        and return write it, and a mount z/OS gives back unwritten does not
        change it.  With the lock held.  A file that cannot be written leaves
        them PRIVATE in memory (save_again)."""
        if not volumes:
            return
        entries = {v: dict(e) for v, e in self.entries.items()}
        for volume in volumes:
            entries[volume] = dict(entries[volume], **stamps('since', now), status=PRIVATE,
                                   source='MOUNT')
            self.reserved.pop(volume, None)
        try:
            self._adopt(entries)
        except OSError as exc:
            self.entries, self.unsaved = entries, True
            logging.error('ETAPE stand-alone catalog %s not written: %s', self.path, exc)
        for volume in volumes:
            logging.warning('ETAPE stand-alone volume %s was SCRATCH with files on it: PRIVATE '
                            '(return it to scratch if they are not needed)', volume)

    def reserve(self, device):
        """SCRA for `device`: (SCRA_RESERVED, volume) or (SCRA_EMPTY, None).
        A reservation the unit still holds is given up after the new one is
        chosen (the STC asks again only when it could not use it), keeping
        its use time so the rotation goes past it."""
        with self.lock:
            now = self.clock()
            self._expire(now)
            count, last = self.unwritten.get(device, (0, now))
            if count >= REJECT_LIMIT and now - last <= REJECT_WINDOW:
                logging.warning('ETAPE stand-alone scratch for unit %s refused: its last %d '
                                'came back unwritten (z/OS rejected them: an RMM OPENRULE '
                                'IGNORE for these volumes?)', unit_label(device), count)
                return SCRA_EMPTY, None
            held = sorted(v for v, (d, _) in self.reserved.items() if d == device)
            mounted = set(self.store.catalog.snapshot()) if self.store is not None else set()
            candidates = sorted((v for v, e in self.entries.items()
                                 if e['status'] == SCRATCH and v not in held),
                                key=lambda v: (v in self.used, self.used.get(v, 0.0), v))
            written = []
            chosen = next((v for v in candidates if self._eligible(v, mounted, written)), None)
            self._not_scratch(written)
            for volume in held:
                del self.reserved[volume]
            if chosen is not None:
                self.reserved[chosen] = (device, now + self.reserve_seconds)
                self.used[chosen] = self.wall()
        if chosen is None:
            logging.warning('ETAPE stand-alone scratch for unit %s: none available%s', unit_label(device),
                            f' (released {" ".join(held)})' if held else '')
            return SCRA_EMPTY, None
        logging.info('ETAPE stand-alone scratch %s reserved for unit %s%s', chosen, unit_label(device),
                     f' (released {" ".join(held)})' if held else '')
        return SCRA_RESERVED, chosen

    def admit(self, volume, device, scratch):
        """Before the store mounts `volume` on `device` (nothing written).
        scratch (MNTS_SCRATCH): the volume must be SCRATCH (else INELIGIBLE,
        status 5) and reserved for this unit or for none (it becomes this
        unit's: a reservation lost with a restart); another unit's
        reservation refuses VOLUME IN USE (status 1).  A specific mount
        (no flag) is the store's as for any library.  Every mount of a
        registered volume counts as a use for the rotation."""
        with self.lock:
            now = self.clock()
            self._expire(now)
            if scratch:
                entry = self.entries.get(volume) if volume in self.volumes else None
                if entry is None or entry['status'] != SCRATCH:
                    raise EligibilityError('INELIGIBLE DEVICE OR VOLUME: not a stand-alone scratch')
                holder = self.reserved.get(volume)
                if holder is not None and holder[0] != device:
                    raise OwnershipError(f'VOLUME IN USE: reserved for unit {unit_label(holder[0])}')
                try:                        # one that cannot be read: not mounted
                    blank = self.store is None or is_blank(self.store.directory, volume)
                except FileNotFoundError:
                    blank = True            # no image: the store refuses it
                if not blank:
                    self._not_scratch([volume])
                    raise EligibilityError('INELIGIBLE DEVICE OR VOLUME: scratch, but not blank')
                self.reserved[volume] = (device, now + self.reserve_seconds)
            if volume in self.volumes:
                self.used[volume] = self.wall()

    def release(self, volume, device, rejected=True):
        """D43: the unit unloaded volume (or lost its session) with nothing
        written: its reservation ends and the volume stays SCRATCH, behind
        the others in the rotation (its use time stays).  rejected: a scratch
        mount z/OS gave back unwritten, counted towards REJECT_LIMIT; a
        specific mount or a lost session is not (review 27-10)."""
        with self.lock:
            holder = self.reserved.get(volume)
            if holder is not None and holder[0] == device:
                del self.reserved[volume]
            if not rejected:
                return
            now = self.clock()
            count, last = self.unwritten.get(device, (0, now))
            self.unwritten[device] = (count + 1 if now - last <= REJECT_WINDOW else 1, now)

    def written(self, device):
        """D43: the unit wrote a scratch: its unwritten run ends."""
        with self.lock:
            self.unwritten.pop(device, None)

    def reservations(self):
        """{volume: device} of the live reservations, without the lock: a
        change holds it while it is written."""
        now = self.clock()
        return {v: d for v, (d, until) in self.reserved.copy().items() if until > now}

    # -- state changes ----------------------------------------------------------------
    def claimed(self, volume, now=None):
        """A mount made volume PRIVATE (source MOUNT): a scratch mount, or a
        write of a SCRATCH volume.  Its reservation ends."""
        if volume not in self.volumes:
            return False
        with self.lock:
            self.reserved.pop(volume, None)
            used = self.wall() if now is None else now
            self.used[volume] = used
            entries = {v: dict(e) for v, e in self.entries.items()}
            entries[volume] = dict(stamps('since', now), **stamps('last_used', used),
                                   status=PRIVATE, source='MOUNT')
            try:
                self._adopt(entries)
            except OSError:
                # 32c: a written volume never stays scratch, even in memory.
                self.entries, self.unsaved = entries, True      # D200: save_again()
                raise
        return True

    def restored(self, volume, now=None):
        """Design 188.  Under the lock of admit(): one that a scratch mount has
        reserved is refused, and from here none can."""
        with self.lock:
            self._expire(self.clock())
            holder = self.reserved.get(volume)
            if holder is not None:
                raise OwnershipError(f'{volume} IS RESERVED FOR UNIT {unit_label(holder[0])}')
            return self._restored(volume, now, **(
                stamps('last_used', self.used[volume]) if volume in self.used else {}))

    def save_again(self):
        """D200.  A file not readable at the start is never rewritten: with
        it no volume is scratch."""
        return self.unreadable is None and super().save_again()

    def replaced(self, volume, now=None):
        """D200: the server carried out the operator's replacement after its
        order failed (HotReplacement, or the next start): SCRATCH, as the
        order leaves it when it is done at once; not if a job has written on
        the new image since (the replacement done, its record not)."""
        try:
            if is_blank(self.store.directory, volume):
                self.returned(volume, now)
        except (RecoveryRequired, OSError, ValueError) as exc:
            logging.error('ETAPE stand-alone volume %s replaced but not marked SCRATCH (return '
                          'it to scratch): %s', volume, exc)

    def used_scratch(self, directory, refused=(), now=None):
        """D200: at the server's start, once the ledgers are recovered (that
        may put a job's image in place): the SCRATCH volumes that a job wrote,
        PRIVATE.  Its image is not blank, or its ledger ends in a write that
        was cut (refused: those the recovery retained).  Returns them."""
        directory, used = Path(directory), []
        with self.lock:
            for volume in sorted(v for v, e in self.entries.items() if e['status'] == SCRATCH):
                try:
                    if not is_blank(directory, volume) or volume in refused and (
                            Ledger(directory, volume).latest or {}).get('state') in (
                            'DIRTY', 'RECOVERY'):
                        used.append(volume)
                except (OSError, RecoveryRequired):
                    continue                # looked at again before it is given
            self._not_scratch(used, now)
        return used

    def register(self, volumes, now=None):
        """The management API's new volumes, SCRATCH (source ADMIN).  The
        file is written first; on OSError nothing changes."""
        volumes = list(volumes)
        with self.lock:
            known = [v for v in volumes if v in self.volumes]
            if known:
                raise ValueError(f'Volume {known[0]} is already in the catalog')
            entries = {v: dict(e) for v, e in self.entries.items()}
            stamp = stamps('since', now)
            for volume in volumes:
                entries[volume] = dict(stamp, status=SCRATCH, source='ADMIN')
            self._adopt(entries)
            self.volumes = self.volumes | frozenset(volumes)

    def returned(self, volume, now=None):
        """The operator returned volume to scratch (a fresh image is in
        place): SCRATCH (source ADMIN), keeping its last use."""
        with self.lock:
            if volume not in self.volumes:
                raise ValueError(f'Volume {volume} is not in the catalog')
            entries = {v: dict(e) for v, e in self.entries.items()}
            entry = dict(stamps('since', now), status=SCRATCH, source='ADMIN')
            if volume in self.used:
                entry.update(stamps('last_used', self.used[volume]))
            entries[volume] = entry
            self._adopt(entries)
            self.reserved.pop(volume, None)

    def view(self):
        """(entries, {volume: device} reserved, volumes), without the lock:
        known() says why."""
        return self.known(), self.reservations(), self.volumes


def open_catalog(directory, volumes, store=None):
    return StandaloneCatalog(state_path(directory, FILE), volumes, store)


# -- images (the management API) ----------------------------------------------------

def write_template(path, volume):
    """A fresh scratch image (tape_init's: VOL1 with the VOLSER, a zero HDR1
    and a tape mark), never over an existing file; fsynced (tape_init)."""
    tape_init.write_scratch_tape(path, volume, overwrite=False)


def create_images(directory, volumes):
    """Write a template for each volume; on any failure the images this call
    made are removed again and the error is raised (no file existed
    before: the caller checked)."""
    directory = Path(directory)
    created = []
    try:
        for volume in volumes:
            validate_volume(volume)
            write_template(directory / f'{volume}.aws', volume)
            created.append(volume)
    except BaseException:
        for volume in created:
            try:
                fence.remove(directory / f'{volume}.aws')
            except OSError:
                logging.error('ETAPE stand-alone image %s of a failed registration not removed',
                              volume)
        raise
    return created


def occupied(directory, volume):
    """A file of `volume` already exists in the library's folder (an image or
    a ledger), or it has a copy in the cloud: a registration must never take
    it over.  An OSError when its folder does not say (D206)."""
    directory = Path(directory)
    return (not absent(directory / f'{volume}.aws', directory)
            or not absent(ledger_path(directory, volume), directory)
            or cloudstate.unrooted_copy(directory, volume) is not None)


def root_ledgers(directory, volumes):
    """The CLEAN ledger of each new image (as a P14b replacement does); a
    failure is logged, the first mount roots it."""
    for volume in volumes:
        try:
            Ledger(directory, volume).recover()
        except (RecoveryRequired, OSError, ValueError) as exc:
            logging.error('ETAPE stand-alone ledger of %s not rooted: %s', volume, exc)


def journal(directory, record, now=None):
    append(state_path(directory, JOURNAL), dict(record, t=utc_stamp(now)))


def dirty_digest(directory, volume):
    """The digest of the volume's ledger when its last record is DIRTY (a
    write cut short: the server retains it), else None.  The operator's
    replacement names it, as RMM's approval does (P14b)."""
    try:
        ledger = Ledger(directory, volume)
    except (RecoveryRequired, OSError, ValueError):
        return None
    return ledger.digest if ledger.latest is not None and ledger.latest['state'] == 'DIRTY' \
        else None


def replaceable(directory, volume, digest, ledger=None):
    """Whether the volume is in the retained state that this digest names,
    which the operator's replacement ends (DIRTY, RECOVERY or a rejected
    ledger); RecoveryRequired: only its copy in the cloud does.  ledger: as
    in per_drive_release.state_of()."""
    if retained_digest(directory, volume, ledger) != digest:
        return False
    refuse_unrooted(directory, volume)
    return True


def replace_dirty(directory, volume, digest, now=None):
    """The operator approves replacing this exact DIRTY state (no tape
    manager can: design 69) and it is done at once, as P14b does for RMM's
    approval: the approval and the replacement are journalled in the same
    files (basis 'operator'), the image and ledger go to quarantine and a
    fresh template with a CLEAN ledger takes their place.  The caller holds
    the volume (hold_retained).  Returns replace_one's record, None when
    the ledger is no longer that DIRTY."""
    refuse_unrooted(directory, volume)          # before its approval, which would stand
    approval = {'digest': digest, 'basis': 'operator', 'id': uuid.uuid4().hex}
    append(state_path(directory, APPROVALS), dict(t=utc_stamp(now), volume=volume, **approval))
    return replace_one(directory, volume, approval, now)


def return_to_scratch(directory, volume, now=None):
    """Quarantine the volume's image, ledger and leftovers, put a fresh
    template with a CLEAN ledger in their place and journal it.  The caller
    holds the volume (the ownership catalog's maintenance hold) and has
    checked that it is not retained.  Returns the journal record.  D100
    (#362): D64's order (the new template synced under a pending name, the
    moves, one rename); a call after a cut in the moves finishes it
    (finish_returns at the server's start does it too), and one that fails
    before them leaves the volume as it was."""
    directory = Path(directory)
    validate_volume(volume)
    if cut_after_moves(directory, volume, 'return'):
        return _finish_return(directory, volume, now)
    refuse_unrooted(directory, volume)
    ledger = Ledger(directory, volume)          # RecoveryRequired if unreadable
    if ledger.latest is not None and ledger.latest['state'] != 'CLEAN':
        raise RecoveryRequired(f'RECOVERY REQUIRED: {volume} is {ledger.latest["state"]}')
    files = volume_files(directory, volume)
    moved = {}
    with cutorder.moves(directory, volume, cutorder.RETURN, tape_init.scratch_image(volume),
                        folder_stamp(now)) as (pending, target):
        for path in files:
            moved[path.name] = {'size': path.stat().st_size, 'sha256': _sha256(path)}
            replace_file(path, target / path.name, attempts=cutorder.tries(path))
        image = install_template(directory, volume, pending)
        cloudstate.retire_copy(directory, volume, target, now)
        record = {'event': 'returned_to_scratch', 'volume': volume,
                  'quarantine': str(target.relative_to(directory)), 'moved': moved,
                  'last_record': ledger.latest,
                  'new_image': {'size': image.stat().st_size, 'sha256': _sha256(image)}}
        journal(directory, record, now)
    return record


def not_returned(directory, volume, exc):
    """What a return to scratch that failed (exc) answers: how far it got,
    and what ends it.  exc.kept: something of the volume was moved, to that
    folder (cutorder.keeping)."""
    kept = getattr(exc, 'kept', None)
    try:
        began = (not absent(cutorder.pending_file(directory, volume, cutorder.RETURN))
                 and (kept is not None or cutorder.began(directory, volume, cutorder.RETURN)))
    except OSError:                             # not known: what was moved is in that folder
        began = kept is not None
    if began:
        return (f'Volume {volume} not returned yet: {exc}.  It has begun, and what it held is '
                'kept: order it again, or the next start of the server ends it')
    if kept is not None:
        return (f'Volume {volume} has a fresh image (what it held is in {QUARANTINE}/{kept}) but '
                f'is not marked SCRATCH: {exc}.  Order it again')
    return f'Volume {volume} not returned: {exc}.  Order it again'


def _finish_return(directory, volume, now=None):
    """D100: a return to scratch cut after its moves, finished: the
    journal record, marked resumed."""
    target, moved, image = finish_cut(directory, volume, 'return', '-scratch', now)
    with cutorder.keeping(target):
        cloudstate.retire_copy(directory, volume, target, now)
        record = {'event': 'returned_to_scratch', 'volume': volume,
                  'quarantine': str(target.relative_to(directory)), 'moved': moved,
                  'last_record': None, 'resumed': True,
                  'new_image': {'size': image.stat().st_size, 'sha256': _sha256(image)}}
        journal(directory, record, now)
    logging.warning('ETAPE stand-alone return to scratch of %s finished after a cut '
                    '(quarantine %s)', volume, record['quarantine'])
    return record


def finish_returns(directory, catalog, now=None):
    """D100: at the server's start, every return to scratch cut in its moves
    is finished and the volume marked SCRATCH: the operator's order, which
    the API had checked (not mounted, not retained), done.  One cut before
    them had not begun: the volume is what it was.  Returns the volumes
    finished; a failure is logged and the volume stays as it was (no image:
    not eligible)."""
    directory = Path(directory)
    done = []
    for volume in sorted(catalog.volumes):
        try:
            if not cut_after_moves(directory, volume, 'return'):
                continue
            _finish_return(directory, volume, now)
            catalog.returned(volume, now)
        except (RecoveryRequired, OSError, ValueError) as exc:
            logging.error('ETAPE stand-alone return of %s not finished: %s', volume, exc)
            continue
        done.append(volume)
    return done
