"""32e (design 32.11): the RMM side of the volumes this server retains.

Until 32e the PC guard (tools/rmm_retained_guard.py) did it with TSO jobs
through z/OSMF; the product must not use z/OSMF (user, 11-10).  Now the
server decides and the STC executes: on its manager pass the STC asks for
work (RMMQ), runs one step of a closed list through the RMM API (EDGXCI,
OUTPUT=FIELDS), lists the volume and sends both results back (RMMR) with
the structured fields (SFIs) of that listing.  The STC builds each RMM
subcommand from its own template: the server only names a verb.

The flows and journals are the guard's, so what it wrote stays valid:
  P14a    a retained volume out of scratch and held; that change undone
          once the volume is CLEAN and no longer retained
  errors  one permanent write error per DIRTY/RECOVERY instance; none for a
          volume retained in another state, which has no write that was cut
  P14b    the replacement of a DIRTY volume, or of a RECOVERY or REJECTED
          one that the operator ordered (RmmAgent.order): mark,
          release-open, approve, confirm-replace, confirm-init
          (return-scratch without data).  A mark whose state is gone,
          whose order was cancelled, or that RMM no longer shows, is called
          off: the HOLD goes on again and the log gives the commands that
          put RMM back
A mark takes off the server's own HOLD, never one of the installation's: the
volume waits until that one is removed, a DIRTY one too.  A volume RMM is
releasing takes no HOLD: it is looked at until it is scratch.
A volume goes to scratch from here only while RMM shows no data set on it
and nothing says that it is wanted: one used again since its replacement, or
whose files the operator took back, does not.  Nor is one with those files
replaced by itself because RMM shows no data set on it (taken_back), nor any
while an order back to its last committed file is half way (wanted).
A volume released with REPLACE as its action, which RMM's own policy sets for
the write error recorded here, has its replacement confirmed before it can be
scratch; one that was not replaced, only the operator's REPLACE(NO).
One step at a time: a volume is listed, at most one change is decided
from that listing, and the listing that comes back with the change
verifies it before anything is journalled.  A step whose result never
comes back is given up after STEP_TIMEOUT; the next listing of that
volume journals it if RMM shows what it expected.

SFIs (DFSMSrmm API, SC23-6872 z/OS 3.1, appendix A 17948e2bffd24d40 and
C 00b0b07d1c641d02): an 8-byte header (length 2, identifier 3, type at +5,
data type at +7) and the data at +8; a field with no data is 8 long.
Dates are packed yyyydddC (chapter 5, 8b065fc326eab95c); the special
values (PERMANENT, WHILECATLG, CYCL, CATRETPD, KeptByCatlg) are no date.
"""
import logging
import re
import threading
import time
import uuid
from functools import partial
from pathlib import Path
from typing import NamedTuple

import per_drive_cloudstate as cloudstate
import per_drive_fence as fence
import per_drive_lab
import per_drive_reading as reading
import per_drive_release
import per_drive_retained
import per_drive_rollback
from per_drive_durability import RecoveryRequired
from per_drive_layout import ledger_path, state_path
from per_drive_release import (as_left, holds_again, old_use, own_hold, retention, taken_off,
                               was_scratch)
from per_drive_replacement import (APPROVALS, ORDERS, REPLACED, RMM_ERRORS as ERRORS,
                                   RMM_JOURNAL as JOURNAL, append, carried_out, mark_key, ordered,
                                   orders, read_lines)
from per_drive_times import epoch, utc_stamp

RETAINED = '.etape-retained.json'

# -- the structured fields -----------------------------------------------------

VOL = bytes.fromhex('8BC000')     # volume serial
VST = bytes.fromhex('8C2000')     # volume status, Bit(8)
HLD = bytes.fromhex('838F40')     # hold, Binary(8)
DSC = bytes.fromhex('828000')     # data set count, Binary(32)
AVL = bytes.fromhex('808000')     # availability, Bit(8)
ACT = bytes.fromhex('802000')     # actions on release, Bit(8)
PEND = bytes.fromhex('874000')    # actions pending, Bit(8)
PWT = bytes.fromhex('880000')     # permanent write errors, Binary(32)
XDTJ = bytes.fromhex('8C6000')    # expiration date, packed yyyydddC
STATUS_BITS = ((0x80, 'MASTER'), (0x40, 'SCRATCH'), (0x20, 'USER'), (0x10, 'INIT'), (0x08, 'ENTRY'))
# P3-5 (REV5-1111): the scratch reclaim's word for a volume RMM could not
# list (RmmAgent.scratch_word); not a status of RMM's.
UNLISTED = 'UNLISTED'
AVAILABILITY_BITS = ((0x40, 'Pending Release'), (0x04, 'Open'), (0x08, 'On Loan'), (0x20, 'Vital Record'))
REPLACE, INIT = 0x40, 0x20
MAX_SFI_STREAM = 16384
UNKNOWN = (12, 18)              # LISTVOLUME's RC and reason: not defined to RMM
CUT = ('DIRTY', 'RECOVERY')     # the ledger of a volume whose last write was cut


def sfis(stream):
    """[(identifier, data)] of a stream of SFIs; ValueError if malformed."""
    out, at = [], 0
    while at < len(stream):
        if len(stream) - at < 8:
            raise ValueError('Truncated SFI')
        length = int.from_bytes(stream[at:at + 2], 'big')
        if length < 8 or at + length > len(stream):
            raise ValueError('Invalid SFI length')
        out.append((bytes(stream[at + 2:at + 5]), bytes(stream[at + 8:at + length])))
        at += length
    return out


def sfi(identifier, data=b'', dtype=0):
    """One SFI (the header as EDGXSF maps it); for tests and tools."""
    return (8 + len(data)).to_bytes(2, 'big') + identifier + bytes([0, 0, dtype]) + data


def julian(data):
    """'yyyy/ddd' of a packed yyyydddC date, or '' (no date, or a special
    retention value that is not a calendar date)."""
    if len(data) != 4:
        return ''
    digits = data.hex().upper()
    if digits[7] not in 'CDF' or not digits[:7].isdigit():
        return ''
    year, day = int(digits[:4]), int(digits[4:7])
    if year < 1900 or year >= 9800 or not 1 <= day <= 366:
        return ''
    return f'{year:04d}/{day:03d}'


def volume_fields(stream, volume):
    """The fields the flows use, as the guard's parse_details names them,
    from the SFIs of one LISTVOLUME of `volume` (the first occurrence of
    each field).  ValueError if the stream is malformed or is another
    volume's."""
    first = {}
    for identifier, data in sfis(stream):
        first.setdefault(identifier, data)
    serial = first.get(VOL, b'')[:6]
    if serial.decode('cp500', 'replace') != volume:
        raise ValueError(f'Listing of {serial!r}, not of {volume}')

    def byte(identifier):
        data = first.get(identifier, b'')
        return data[0] if len(data) == 1 else None

    def word(identifier, default):
        data = first.get(identifier, b'')
        return int.from_bytes(data, 'big') if len(data) == 4 else default

    status_bits, hold = byte(VST), byte(HLD)
    availability = byte(AVL) or 0
    release, pending = byte(ACT), byte(PEND)
    return {
        'status': next((name for bit, name in STATUS_BITS if status_bits is not None
                        and status_bits & bit), 'UNKNOWN'),
        'availability': next((name for bit, name in AVAILABILITY_BITS if availability & bit), ''),
        'hold': {0: 'N', 1: 'Y'}.get(hold, '?'),
        'datasets': word(DSC, -1),
        'release_replace': '?' if release is None else 'NY'[bool(release & REPLACE)],
        'pending_replace': '?' if pending is None else 'NY'[bool(pending & REPLACE)],
        'pending_init': '?' if pending is None else 'NY'[bool(pending & INIT)],
        'perm_write': word(PWT, 0),
        'expiration': julian(first.get(XDTJ, b'')),
    }


# -- the steps the STC knows ---------------------------------------------------

NONE, LIST, HOLDOUT, HOLD, NOHOLD, ERROR, MARKREPL, RELEASE, CONFREPL, CONFINIT, NOHOLDREL = range(11)
COMMANDS = {   # the journal's text, as the guard wrote it (the STC has its own templates)
    LIST: ('RMM LISTVOLUME {v} ALL',),
    HOLDOUT: ('RMM CHANGEVOLUME {v} STATUS(USER) HOLD',),
    HOLD: ('RMM CHANGEVOLUME {v} HOLD',),
    NOHOLD: ('RMM CHANGEVOLUME {v} NOHOLD',),
    ERROR: ('RMM CHANGEVOLUME {v} ERROR(WRITE(+1)) FORCE',),
    MARKREPL: ('RMM CHANGEVOLUME {v} RELEASEACTION(REPLACE) NOHOLD',),
    RELEASE: ('RMM DELETEVOLUME {v} RELEASE',),
    CONFREPL: ('RMM CHANGEVOLUME {v} CONFIRMRELEASE(REPLACE)',),
    CONFINIT: ('RMM CHANGEVOLUME {v} CONFIRMRELEASE(INIT)',),
    NOHOLDREL: ('RMM CHANGEVOLUME {v} NOHOLD', 'RMM DELETEVOLUME {v} RELEASE'),
}


def command_text(verb, volume):
    return ' ; '.join(c.format(v=volume) for c in COMMANDS[verb])


# -- journals ------------------------------------------------------------------

class Journals:
    """The journals of a library as one pass over many of its volumes reads
    them: each file once, and of each volume only its own records."""

    def __init__(self):
        self._read = {}             # path -> {volume: its records}

    def of(self, volume):
        """read_lines() for what is asked of this volume alone."""
        return partial(self._of, volume)

    def _of(self, volume, path):
        if path not in self._read:
            kept = {}
            for record in read_lines(path):
                kept.setdefault(str(record.get('volume')), []).append(record)
            self._read[path] = kept
        return self._read[path].get(volume, [])


def append_lines(path, records):
    append(path, *records)


P14B_IN_FLIGHT = ('mark', 'release-open', 'approve', 'confirm-replace')
# The last steps a volume that went back to its last committed file must
# not be left at: due() would leave it out for ever.
ROLLED_BACK_FROM = ('observed', 'mark', 'release-open', 'approve')
UNREAD = (OSError, RecoveryRequired)    # a ledger that cannot be read now


def expired(fields, today=None):
    """RMM's expiration date is before today ('' never is).  Today is the day
    of the westernmost zone, UTC-12: a day of z/OS, whatever its zone, is
    over by then."""
    if today is None:
        today = time.strftime('%Y/%j', time.gmtime(time.time() - 12 * 3600))
    date = fields.get('expiration', '')
    return len(date) == 8 and date < today


def verified(fields, expect):
    """RMM shows what the step expected (perm_write: at least)."""
    for key, value in expect.items():
        if key == 'perm_write':
            if fields.get(key, 0) < value:
                return False
        elif fields.get(key) != value:
            return False
    return True


class Action:
    """One decision for one volume: a journal record, maybe after a verb."""

    def __init__(self, flow, kind, verb=NONE, expect=None, record=None, approval=False):
        self.flow, self.kind, self.verb = flow, kind, verb
        self.expect = expect or {}
        self.record = record or {}
        self.approval = approval

    def __repr__(self):
        return f'Action({self.flow}, {self.kind}, {self.verb})'


class RmmFlow:
    """The decisions; RmmAgent below drives them through the STC.

    directory: the tape directory (journals in its etape-state); retained:
    a callable giving {volume: entry} of the volumes the server retains."""

    PENDING_EVERY = 1800.0    # seconds between looks at a volume waiting for RMM
    RETRY_GAP = 300.0         # after a step that failed or was not verified

    def __init__(self, directory, retained=None, retained_path=None):
        self.directory = Path(directory)
        self.retained_path = Path(retained_path) if retained_path else self.path(RETAINED)
        self.retained = retained or self.published
        self.checked = {}     # P14b: the last look at a waiting volume
        self.releasing = {}   # P14a: the same, at a retained one that RMM is releasing
        self.came_back = {}   # in service with files taken back: until when RMM is asked
        self.error_checked = {}

    # The files.
    def path(self, name):
        return state_path(self.directory, name)

    def published(self):
        volumes = self._published()
        # 32e-2, test only: ETAPE_TEST_RETAINED names volumes (comma-
        # separated) the flow treats as retained, with no ledger or catalog
        # change, so the z/OS test drives the steps on volumes it chose.
        for name in per_drive_lab.get('ETAPE_TEST_RETAINED', '').split(','):
            name = name.strip()
            if re.fullmatch(r'[A-Z0-9]{6}', name):
                volumes.setdefault(name, {'reason': 'test (ETAPE_TEST_RETAINED)'})
        return volumes

    def _published(self):
        generated, volumes = per_drive_retained.read_published(self.retained_path)
        replaced_at = {}
        for r in read_lines(self.path(REPLACED)):
            replaced_at[r['volume']] = max(replaced_at.get(r['volume'], 0.0),
                                           epoch(r.get('t')) or 0.0)
        listed = epoch(generated)
        if listed is None:
            return dict(volumes)
        # The guard's 10-10 rule: an entry older than that volume's
        # replacement is stale (the list predates the server's start).  S2:
        # compared as instants (a journal of 0.1.1 has local times).
        return {v: e for v, e in volumes.items() if not replaced_at.get(v, 0.0) > listed}

    # lines, here and below: as in per_drive_replacement.ordered().
    def journal(self, lines=read_lines):
        return {r['volume']: r for r in lines(self.path(JOURNAL))}

    def errors(self):
        return {(r['volume'], r.get('digest')) for r in read_lines(self.path(ERRORS))}

    def approved(self, step):
        """This very mark has its approval (carried out or not)."""
        return mark_key(step) in {mark_key(r) for r in read_lines(self.path(APPROVALS))}

    def replaced(self, step):
        """What this mark approved is done."""
        return mark_key(step) in carried_out(self.directory, read_lines)

    def cancelled(self):
        """{volume: order id} of the orders cancelled that no step names yet:
        RMM is listed once more after a cancel, whatever ended in between."""
        noted = {r.get('order') for r in read_lines(self.path(JOURNAL))}
        return {volume: last['id'] for volume, last in orders(self.directory, read_lines).items()
                if last.get('event') == 'cancel' and last['id'] not in noted}

    def present(self, volume):
        """(state, digest) of the volume now, as an order names them.
        UNREAD: not known now."""
        state, digest = self.ledger(volume)
        if state is None:                   # rejected, or not read
            found = per_drive_release.state_of(self.directory, volume)
            state, digest = found['state'], found['digest']
        return state, digest

    def replaceable(self, volume):
        """The digest of the state of the volume that may be replaced now:
        a DIRTY one, or a RECOVERY or REJECTED one with the operator's order
        for exactly that state; else None.  UNREAD: not known now."""
        state, digest = self.present(volume)
        if state == 'DIRTY' or (state in ('RECOVERY', 'REJECTED')
                                and ordered(self.directory, volume, digest, read_lines)):
            return digest
        return None

    def another_use(self, volume, step):
        """A retained volume whose last step approved a state that is not
        its present one: gone, or replaced and retained again since."""
        try:
            state, digest = self.present(volume)
        except UNREAD:
            return False
        return (state not in ('CLEAN', 'NONE')
                and (digest != step.get('digest') or self.replaced(step)))

    def every(self, volume, lines=read_lines):
        """Its steps, of this retention and of those before."""
        return [r for r in lines(self.path(JOURNAL)) if r['volume'] == volume]

    def steps(self, volume, lines=read_lines):
        """Its steps in this retention."""
        return retention(self.every(volume, lines))

    def taken_back(self, volume, after=0.0, lines=read_lines):
        """Files that the operator took back (after that instant) are on it
        still."""
        return per_drive_rollback.taken_back(self.directory, volume, lines, after)

    def tell(self, volume, fields, why, back=None):
        """In the log, the commands that leave RMM as it was, and what to
        look at in it: its policy, the operator's to give.  back: as in
        per_drive_release.look_at."""
        steps = self.every(volume)
        errors = [r for r in read_lines(self.path(ERRORS)) if r['volume'] == volume]
        codes = per_drive_release.look_at(steps, fields, back)
        commands = per_drive_release.put_back(volume, steps, errors, fields,
                                              given='GIVEN_BACK' in codes, back=bool(back))
        if commands:
            logging.warning('ETAPE %s %s.  To put it back: %s', volume, why, ' ; '.join(commands))
        for code in codes:
            logging.warning('ETAPE %s: %s', volume, per_drive_release.NOTES[code].format(v=volume))

    def rolled_back(self, journal):
        """The volumes the operator took back to their last committed file
        (per_drive_rollback) after their last step here, or in the very
        state that step was about: that retention is over."""
        out = set()
        for order in per_drive_rollback.done(self.directory):
            last = journal.get(order['volume'])
            if last is None or last['action'] not in ROLLED_BACK_FROM:
                continue
            if (last.get('digest') == order['digest']
                    or (epoch(order['t']) or 0.0) >= (epoch(last.get('t')) or 0.0)):
                out.add(order['volume'])
        return out

    def ledger(self, volume):
        """(state, digest) of the volume's ledger; (None, None) unreadable,
        or not known (its folder does not say), ('NONE', None) without one
        (never mounted by this server: D2)."""
        from per_drive_durability import Ledger
        try:
            if reading.absent(ledger_path(self.directory, volume)):
                return 'NONE', None
            ledger = Ledger(self.directory, volume)
            return ledger.latest['state'], ledger.digest
        except Exception:     # unreadable now (or being appended): not CLEAN
            return None, None

    def clean(self, volume):
        return self.ledger(volume)[0] in ('CLEAN', 'NONE')

    def cut_write(self, volume):
        """D241: the digest of the state in which a write of the volume was
        cut, or None.  One retained because its folder did not answer
        (MOUNTED, CLEAN), or whose ledger is not read, may be a good tape,
        and RMM's own policy replaces it for its write error."""
        state, digest = self.ledger(volume)
        return digest if state in CUT else None

    # Which volumes need a look.
    def due(self, now=None):
        """The volumes some flow needs RMM's word on now, in flow order."""
        now = time.time() if now is None else now
        retained, journal = self.retained(), self.journal()
        out = []

        def add(volume):
            if volume not in out:
                out.append(volume)
        for volume in sorted(self.rolled_back(journal)) + sorted(self.cancelled()):
            if volume in retained or self.clean(volume):    # else when its job ends
                add(volume)                                 # its last step undone here
        held = {v for v, r in journal.items() if r['action'] == 'hold'}
        seen = {v for v, r in journal.items() if r['action'] in ('observed',) + P14B_IN_FLIGHT}
        for volume in sorted(set(retained) - held - seen):
            if now - self.releasing.get(volume, -1e18) >= self.PENDING_EVERY:
                add(volume)                                 # P14a: hold it
        for volume in sorted(v for v, r in journal.items() if v not in retained
                             and r['action'] in ('hold', 'observed', 'called-off')):
            if self.clean(volume):
                add(volume)                                 # P14a: undo the hold
        errors = self.errors()
        for volume in sorted(retained):
            digest = self.cut_write(volume)
            if digest is None or (volume, digest) in errors:
                continue
            if now - self.error_checked.get(volume, -1e18) >= self.PENDING_EVERY:
                add(volume)                                 # errors: mark it
        for volume, record in sorted(journal.items()):
            # The journal keeps every volume ever handled: a ledger is read
            # only for the actions that depend on it.
            action = record['action']
            waited = now - self.checked.get(volume, -1e18) >= self.PENDING_EVERY
            if action == 'approve':
                if (self.replaced(record) or (volume in retained and self.another_use(volume, record))
                        or (waited and not self.approved(record)
                            and self.wanted(volume) == record.get('digest'))):
                    add(volume)                             # replaced: confirm
            elif action == 'confirm-replace':
                add(volume)                                 # INIT may be pending now
            elif action in ('mark', 'release-open'):
                if ((record.get('basis') == 'no-data' or action == 'release-open' or waited)
                        and self.wanted(volume) is not False):
                    add(volume)                             # waiting for RMM's release, or over
            elif action in ('hold', 'observed') and volume in retained:
                if waited and self.wanted(volume):
                    add(volume)                             # P14b: mark it
        return out

    def wanted(self, volume):
        """replaceable, or False: its ledger cannot be read now, or the
        operator is taking a DIRTY one back and a cut left that half way; and
        nothing that depends on it is decided."""
        try:
            digest = self.replaceable(volume)
            return False if digest and self.half_way(volume, digest) else digest
        except UNREAD:
            return False

    def half_way(self, volume, digest, lines=read_lines):
        """That order is of a DIRTY volume: an operator's order to replace one
        in another state came after it, and stands."""
        return (per_drive_rollback.half_way(self.directory, volume, digest, lines=lines)
                and ordered(self.directory, volume, digest, lines) is None)

    def own_hold(self, volume, steps, lines=read_lines):
        """own_hold(), unless the operator gave the volume back to service
        after the server put it and it is retained again (rmm_agent was off
        meanwhile): whose the HOLD of now is, is not known."""
        own = own_hold(steps)
        if own:
            put = epoch(own.get('t')) or 0.0
            given = (*lines(self.path(per_drive_release.RELEASED)),
                     *per_drive_rollback.done(self.directory, lines))
            if any(line.get('volume') == volume and (epoch(line.get('t')) or 0.0) > put
                   for line in given) and volume in self.retained():    # it reads the whole list
                return {}
        return own

    def files_back(self, volume, fields, lines=read_lines):
        """RMM shows no data set on it because it never knew the files that
        the operator took back, and has not given it up since: it does not
        say that nobody needs them.  Nor do those that it had as scratch; nor
        any, while it has a HOLD that may be for those files: the server's,
        put for them or left on when it was scratch, or the operator's, given
        as he was told.  Only one that the server put on a volume in use is
        not."""
        if (fields.get('status') == 'SCRATCH' or fields.get('availability') == 'Pending Release'
                or not self.taken_back(volume, lines=lines)):
            return False
        every = self.every(volume, lines)
        own = own_hold(retention(every))
        return fields.get('datasets') == 0 or (fields.get('status') == 'USER' and (
            old_use(every, fields) or (fields.get('hold') == 'Y' and (
                not own or was_scratch(own) or own.get('returned')))))

    # One decision from one listing.
    def decide(self, volume, fields, now=None):
        """The next Action for `volume` given RMM's fields, or None."""
        now = time.time() if now is None else now
        retained, journal = self.retained(), self.journal()
        record = journal.get(volume)
        action = record['action'] if record else None
        status, hold = fields['status'], fields['hold']
        reason = retained.get(volume, {}).get('reason', '')
        gone = volume not in retained and self.clean(volume)
        cancelled = self.cancelled().get(volume)
        order = {} if cancelled is None else {'order': cancelled}      # looked at after it
        as_it_is = dict(before=[status, hold], after=[status, hold],
                        release_replace=fields['release_replace'], **order)
        every = self.every(volume)
        steps = retention(every)
        own = self.own_hold(volume, steps)                  # the HOLD is the server's
        back = self.taken_back(volume) if gone else None
        rolled = action in ROLLED_BACK_FROM and volume in self.rolled_back(journal)
        # Files came back, and RMM would hand it out over them: now, or at the
        # date of a use that is over, its own mark having taken the HOLD off.
        out = status == 'SCRATCH' and (volume in self.came_back
                                       or action in ('mark', 'release-open', 'called-off'))
        if gone and back and (out or holds_again(every, fields)):
            return Action('p14a', 'hold', HOLDOUT if out else HOLD, {'status': 'USER', 'hold': 'Y'},
                          dict(before=[status, hold], after=['USER', 'Y'],
                               reason='files of it came back', returned=True,
                               perm_write=fields['perm_write'], datasets=fields['datasets'], **order))
        # P14a: its own hold undone.
        if gone and (action == 'hold' or (own and hold == 'Y' and (
                rolled or action in ('called-off', 'mark', 'release-open')))):
            return self.unhold(volume, fields, own or record, order, back)
        if rolled and not gone and volume not in retained:
            self.checked[volume] = now
            return None                                     # a job has it: looked at when it ends
        if rolled:
            # Recorded, no RMM change: what to do with the release action
            # its mark left is RMM policy, the user's.  Every command is
            # said: the order's answer had none if the mark's result came
            # after it.
            self.tell(volume, fields, 'went back to its last committed file', back=True)
            return Action('p14a', 'rolled-back', record=dict(
                as_it_is, reason='back to its last committed file'))
        wanted = self.wanted(volume)
        replaced = action == 'approve' and self.replaced(record)
        over = again = None
        if action in ('mark', 'release-open'):
            if self.approved(record):
                # D173: the approval was written and a cut lost this step.
                return Action('p14b', 'approve', record=dict(digest=record.get('digest'),
                                                             basis=record.get('basis')))
            if wanted not in (False, record.get('digest')):     # another state, or no order now
                over = 'its state changed'
        elif action == 'approve':
            if volume in retained and self.another_use(volume, record):
                if not replaced:
                    over = 'its state changed'
                elif record.get('basis') == 'no-data':
                    # Used again, and cut again, before it was given back.
                    logging.warning('ETAPE %s is in use again since its replacement: held again', volume)
                    return Action('p14a', 'abandoned', record=dict(
                        as_it_is, own=bool(own), reason='in use again since its replacement'))
        elif gone and action in ('observed', 'called-off'):
            over = 'no longer retained, CLEAN'
        waits = action in ('mark', 'release-open') or (
            action == 'approve' and not replaced and not self.approved(record))
        if waits and not (over or cancelled) and wanted == record.get('digest') and (
                fields['datasets'] > 0 if record.get('basis') == 'no-data' else
                fields['pending_replace'] != 'Y' and (fields['release_replace'] == 'N'
                                                      or status == 'SCRATCH')):
            logging.warning('ETAPE %s: its mark is no longer in RMM (its release action or its data '
                            'sets changed): it begins again', volume)
            over = again = 'its mark is no longer in RMM'
        if cancelled and action in ('hold', 'observed') and hold == 'Y':
            return Action('p14a', action, record=dict(      # nothing was marked: as it was
                before=record.get('before'), after=record.get('after'),
                reason='its replacement was cancelled', **order))
        if cancelled or over:
            # The HOLD goes on again below, unless the volume is in service.
            if not again:
                self.tell(volume, fields if gone else dict(fields, hold='Y'),
                          'is back in service' if gone else 'is not to be replaced now', back)
            return Action('p14a', 'abandoned' if gone else 'called-off', record=dict(
                as_it_is, reason='no longer retained, CLEAN' if gone else
                'its replacement was cancelled' if cancelled else over))
        # P14a: out of scratch and held.  One that RMM is releasing takes no
        # HOLD: it is looked at again.
        in_flight = action in ('observed',) + P14B_IN_FLIGHT
        released = status != 'SCRATCH' and fields['availability'] == 'Pending Release'
        self.releasing.pop(volume, None)
        if volume in retained and action != 'hold' and not in_flight:
            before = [status, hold]
            if status == 'SCRATCH':
                # CLEAN: the list names it still, and files may have come back
                # (not those of a retention that ended: given up since).
                ended = max((epoch(s.get('t')) or 0.0 for s in every
                             if s['action'] in per_drive_release.ENDED), default=0.0)
                returned = {'returned': True} if (
                    self.clean(volume) and self.taken_back(volume, ended)) else {}
                return Action('p14a', 'hold', HOLDOUT, {'status': 'USER', 'hold': 'Y'},
                              dict(before=before, after=['USER', 'Y'], reason=reason, seen=utc_stamp(),
                                   perm_write=fields['perm_write'], datasets=fields['datasets'],
                                   **returned))
            if released:
                self.releasing[volume] = now
            elif status != 'UNKNOWN' and hold == 'N':
                # After a mark called off it is the HOLD that the mark took
                # off, the installation's if it was.  One that somebody else
                # removed is not put for him: this one is the server's.
                was = taken_off(steps)
                return Action('p14a', 'observed' if per_drive_release.had_hold(was) else 'hold', HOLD,
                              {'status': status, 'hold': 'Y'},
                              dict(before=was.get('before', before), after=[status, 'Y'],
                                   reason=reason, perm_write=fields['perm_write']))
            elif hold == 'Y' and (own or (record and record.get('own'))):
                return Action('p14a', 'hold', record=dict(          # on all the time
                    before=own.get('before', [status, 'N']), after=before, reason=reason,
                    perm_write=fields['perm_write']))
            else:
                return Action('p14a', 'observed', record=dict(
                    before=before, after=before, reason=reason, perm_write=fields['perm_write']))
        # Errors: one permanent write error per DIRTY/RECOVERY instance; a
        # mark RMM refused is tried again only after PENDING_EVERY, and the
        # replacement flow goes on meanwhile (the guard's flows were apart).
        state, digest = self.ledger(volume)
        if (volume in retained and state in CUT and (volume, digest) not in self.errors()
                and now - self.error_checked.get(volume, -1e18) >= self.PENDING_EVERY):
            self.error_checked[volume] = now
            if fields['perm_write'] > 0:
                return Action('errors', 'already', record=dict(digest=digest, perm_write=fields['perm_write']))
            if status != 'UNKNOWN':
                return Action('errors', 'marked', ERROR, {'perm_write': 1}, dict(digest=digest))
        # P14b: the replacement of a DIRTY volume, or of one ordered.
        if wanted and volume in retained and (action in ('hold', 'observed')
                                              or volume in self.releasing):
            self.checked[volume] = now
            by_rmm = dict(digest=wanted, basis='rmm-replace')
            if fields['pending_replace'] == 'Y':
                return Action('p14b', 'mark', record=by_rmm)        # released with it already
            if action in ('hold', 'observed') and hold != 'N' and not as_left(own, fields):
                return None                                 # the installation's HOLD: it waits
            if state == 'DIRTY' and self.files_back(volume, fields):
                return None                                 # the operator decides
            if fields['datasets'] == 0:
                if status == 'SCRATCH':
                    return Action('p14b', 'mark', HOLDOUT, {'status': 'USER', 'hold': 'Y'},
                                  dict(digest=wanted, basis='no-data', seen=utc_stamp(),
                                       datasets=0))
                return Action('p14b', 'mark', record=dict(digest=wanted, basis='no-data'))
            if fields['datasets'] < 0 or released:
                return None
            scratch = status == 'SCRATCH'
            if hold == 'N' and fields['release_replace'] == 'Y' and not scratch and own:
                return Action('p14b', 'mark', record=by_rmm)        # done; its answer was lost
            if hold == 'N' and status != 'UNKNOWN':
                # The mark takes off a HOLD that must be there (NOHOLD), and a
                # scratch volume takes none: it is taken out of there first.
                # Nor did a mark take the installation's off: it was removed,
                # whatever the action that RMM's own policy set.
                after = ['USER' if scratch else status, 'Y']
                return Action('p14a', 'hold', HOLDOUT if scratch else HOLD,
                              {'status': after[0], 'hold': 'Y'},
                              dict(before=[status, hold], after=after, reason=reason, seen=utc_stamp(),
                                   perm_write=fields['perm_write'], datasets=fields['datasets']))
            return Action('p14b', 'mark', MARKREPL, {'release_replace': 'Y', 'hold': 'N'}, by_rmm)
        if record is None:
            return None
        if waits:
            self.checked[volume] = now
            if not wanted or wanted != record.get('digest'):
                return None
            if fields['pending_replace'] == 'Y' or (record.get('basis') == 'no-data'
                                                    and fields['datasets'] == 0):
                # From an 'approve' too (D172): its approval was a line cut
                # half way, written again.
                return Action('p14b', 'approve', record=dict(digest=wanted, basis=record.get('basis')),
                              approval=True)
            if action == 'mark' and fields['availability'] == 'Open' and expired(fields):
                # A job cut before CLOSE leaves the volume Open, and RMM never
                # releases an Open volume itself (EDG2404W); IBM's answer is
                # DELETEVOLUME RELEASE, only once RMM's own date has passed.
                return Action('p14b', 'release-open', RELEASE,
                              {'availability': 'Pending Release', 'pending_replace': 'Y'},
                              dict(digest=wanted, basis=record.get('basis')))
            return None
        if replaced:
            if state != 'CLEAN' and not (volume in retained and self.another_use(volume, record)):
                return None                                 # the new ledger first
            if record.get('basis') == 'no-data' and (fields['datasets']
                                                     or fields['pending_replace'] != 'Y'):
                return self.give_back(volume, fields, record, own)
            if fields['pending_replace'] == 'Y':
                return Action('p14b', 'confirm-replace', CONFREPL, {'pending_replace': 'N'},
                              dict(digest=record.get('digest')))
            if fields['pending_replace'] == 'N':
                return Action('p14b', 'confirm-replace', record=dict(digest=record.get('digest')))
            return None
        if action == 'confirm-replace':
            self.left(volume, fields)
            if fields['pending_init'] == 'Y':
                return Action('p14b', 'confirm-init', CONFINIT, {'pending_init': 'N'},
                              dict(digest=record.get('digest')))
            if fields['pending_init'] == 'N':
                return Action('p14b', 'confirm-init', record=dict(digest=record.get('digest')))
        return None

    def unhold(self, volume, fields, step, order, back):
        """The HOLD that the server put (step) undone, the volume back in
        service.  One that it took out of scratch goes back there, unless RMM
        has a data set on it now or the operator took files of it back (back):
        RMM would hand it out over them, now or on the date of a use that is
        over (old_use), so its HOLD stays; and one that was put for them does,
        whatever a job has added since."""
        now, datasets = [fields['status'], fields['hold']], fields['datasets']
        if datasets < 0 and (was_scratch(step) or back):
            return None
        self.tell(volume, fields, 'is back in service', back)
        if now != step.get('after'):
            return Action('p14a', 'abandoned', record=dict(before=now, after=now, reason=(
                f"RMM now {now}, the guard set {step.get('after')}: not undone"), **order))
        if back and (step.get('returned') or old_use(self.every(volume), fields)):
            return Action('p14a', 'abandoned', record=dict(
                before=now, after=now, reason='files of it came back: its HOLD stays', **order))
        verb = NOHOLDREL if was_scratch(step) and datasets == 0 else NOHOLD
        return Action('p14a', 'release', verb, {'status': now[0], 'hold': 'N'},
                      dict(before=now, after=[now[0], 'N'], reason='no longer retained, CLEAN', **order))

    def give_back(self, volume, fields, record, own):
        """The last step of a replacement of no data: to scratch, only while
        RMM shows the volume as that flow left it.  One used again since is
        let be, but for the server's own HOLD.  With REPLACE as its action
        (RMM's own policy, for its write error) that is not the last step:
        RMM asks for the confirmation, as for any other."""
        status, hold, digest = fields['status'], fields['hold'], record.get('digest')
        released = hold == 'N' and (fields['availability'] == 'Pending Release'
                                    or status == 'SCRATCH')
        replace = not (fields['datasets'] or released) and fields['release_replace'] == 'Y'
        if not replace:
            self.left(volume, fields)
        if fields['datasets'] < 0:
            return None
        if fields['datasets']:
            logging.warning('ETAPE %s is in use again since its replacement: it is not given back to '
                            'scratch in RMM', volume)
            verb = NOHOLD if own and hold == 'Y' else NONE
            return Action('p14a', 'abandoned', verb, {'hold': 'N'} if verb else None, dict(
                before=[status, hold], after=[status, 'N' if verb else hold],
                reason='in use again since its replacement'))
        if released:                    # its answer was lost, or the confirmation's: INIT is next
            return Action('p14b', 'confirm-replace' if fields['pending_init'] == 'Y' else
                          'return-scratch', record=dict(digest=digest))
        return Action('p14b', 'approve' if replace else 'return-scratch',
                      NOHOLDREL if hold == 'Y' else RELEASE,
                      {'hold': 'N', 'availability': 'Pending Release',
                       'pending_replace': 'NY'[replace]}, dict(digest=digest))

    def unknown(self, volume):
        """RMM has no such volume, and it is in service: what the last step
        left there is gone with it.  The Action, or None."""
        action = self.journal().get(volume, {}).get('action')
        cancelled = self.cancelled().get(volume)
        if (action in (None, *per_drive_release.ENDED) and cancelled is None) \
                or volume in self.retained() or not self.clean(volume):
            return None
        logging.warning('ETAPE %s: RMM does not know it: it is not listed again', volume)
        return Action('p14a', 'abandoned', record=dict(
            reason='RMM does not know it', **({} if cancelled is None else {'order': cancelled})))

    def left(self, volume, fields):
        """The write errors of the cartridge that was replaced, if RMM counts
        them still: its policy would have the new one replaced for them."""
        if fields['perm_write']:
            logging.warning('ETAPE %s was replaced and RMM counts %d write errors.  To put it back: '
                            'RMM CHANGEVOLUME %s ERROR(WRITE(0)) FORCE', volume,
                            fields['perm_write'], volume)

    def commit(self, volume, action, step=None):
        """Journal a decided (and, with a verb, verified) action."""
        t = utc_stamp()
        tag = None if step is None else f'STC:{step}'
        command = command_text(action.verb, volume) if action.verb else None
        if action.flow == 'errors':
            append_lines(self.path(ERRORS), [dict(t=t, volume=volume, action=action.kind, job=tag,
                                                  verify=tag, **action.record)])
            return
        if action.flow == 'p14a':
            append_lines(self.path(JOURNAL), [dict(t=t, volume=volume, action=action.kind, command=command,
                                                   job=tag, verify=tag, **action.record)])
            return
        previous = self.journal().get(volume, {})
        # The mark's id, up to its last step: the approval and the
        # replacement carry it, so another mark of the same state is another.
        mark = uuid.uuid4().hex if action.kind == 'mark' else previous.get('id')
        mark = {'id': mark} if mark else {}
        seen = {k: action.record[k] for k in ('seen', 'datasets') if k in action.record}
        record = dict(t=t, volume=volume, action=action.kind, command=command,
                      digest=action.record.get('digest'),
                      basis=action.record.get('basis') or previous.get('basis'),
                      before=previous.get('after'), after=None, job=tag, verify=tag, **mark, **seen)
        if action.approval:
            order = ordered(self.directory, volume, record['digest'], read_lines)
            append_lines(self.path(APPROVALS), [dict(
                t=t, volume=volume, digest=record['digest'], basis=record['basis'], **mark,
                **({'order': order['id']} if order else {}))])
        append_lines(self.path(JOURNAL), [record])


class OrderRefused(per_drive_release.ReleaseRefused):
    """The order to replace a volume, or its cancel, is not taken; status (an
    HTTP one) and the text."""


class Refusal(NamedTuple):
    """Design 181.4: a command that RMM refuses for a volume.  From since to
    last it was so, with z/OS asking all that time."""
    since: float
    last: float
    times: int                      # since then, with none that was done
    rc: int
    reason: int


class RmmAgent:
    """Hands the STC one step at a time (RMMQ) and takes its result (RMMR);
    takes the operator's orders to replace a volume (order, cancel).

    enabled False: every RMMQ answers 'nothing' (the PC guard still works;
    never both at once).  Thread-safe: RMMQ/RMMR come on any unit session."""

    STEP_TIMEOUT = 120.0      # a step whose result has not come back
    LOOK_GAP = 60.0           # between two listings of one volume
    MAX_PASSIVE = 4           # passive records journalled from one listing
    CONFIRM_AGE = 3600.0      # design 99: a listing is RMM's word this long
    UNLISTED_AFTER = 3        # P3-5: failed listings before the reclaim lets a volume be
    UNLISTED_AGAIN = 86400.0  # P3-5: and how long it is let be before it is asked again
    REFUSED_LATE = 1800.0     # 181.4: how late a command may be tried again
    SILENCE = 300.0           # 181.4: with no RMMQ for this long, z/OS was away
    WATCH = 900.0             # a volume listed again to see the installation's HOLD removed

    def __init__(self, directory, enabled=False, retained=None, clock=time.time, retained_path=None,
                 pending_every=None):
        self.flow = RmmFlow(directory, retained, retained_path)
        if pending_every is not None:
            self.flow.PENDING_EVERY = float(pending_every)
        self.enabled = enabled
        self.clock = clock
        self.lock = threading.Lock()
        self.next_id = 1
        self.outstanding = None     # (id, volume, verb, action, issued)
        self.ready = None           # (volume, action, its ledger): the change to issue next
        self.unverified = {}        # volume: action of a step given up
        self.looked = {}            # volume: last listing
        self.retry = {}             # volume: not before
        self.listings = {}          # design 99: volume: (when, fields, was it retained) of its last one
        self.wanted = {}            # design 99: volume: when the reclaim asked for a listing
        self.asked = {}             # P3-5: volume: [scratch mark asked about, failed listings, let be at]
        self.watch = {}             # volume: until when its HOLD is looked at (an order refused)
        self.failed = {}            # volume: {t, text} of what RMM last refused
        self.unknown = {}           # volume: listings in a row that said RMM has none
        self.refused = {}           # 181.4: (volume, verb): its Refusal
        self.let_be = {}            # 181.4: volume: when the reclaim passed over it, unlisted
        self.reclaim_every = 0.0    # 181.4: seconds between two passes of it (ScratchMaintenance)
        self.asking = None          # 181.4: (the first RMMQ, the last one), as in _asks()

    def next_step(self):
        """(step id, volume, verb), or None: nothing to do now."""
        if not self.enabled:
            return None
        with self.lock:
            now = self.clock()
            self._asks(now)
            if self.outstanding is not None:
                if now - self.outstanding[4] < self.STEP_TIMEOUT:
                    return None
                step, volume, verb, action, _ = self.outstanding
                logging.warning('ETAPE RMM step %d (%s verb %d) got no result: given up', step, volume, verb)
                if action is not None:
                    self.unverified[volume] = action
                self.retry[volume] = now + self.flow.RETRY_GAP
                self.outstanding = None
            if self.ready is not None:
                volume, action, ledger = self.ready
                self.ready = None
                if self._stands(volume, action, ledger):
                    return self._issue(volume, action.verb, action, now)
                logging.warning('ETAPE RMM %s %s not sent: the volume is no longer in the state it '
                                'was decided for', volume, action.kind)
            for asked in (self.watch, self.flow.came_back):
                for volume in [v for v, until in asked.items() if now >= until]:
                    del asked[volume]
            # A step with no answer of a volume in service now is in no journal:
            # its listing says whether it was done.  Design 99: at the end the
            # listings the reclaim waits for, in order.
            for volume in [*self.flow.due(now), *self.unverified, *self.watch,
                           *self.flow.came_back, *self.wanted]:
                if now < self.retry.get(volume, 0) or now - self.looked.get(volume, -1e18) < self.LOOK_GAP:
                    continue
                return self._issue(volume, LIST, None, now)
            return None

    def _asks(self, now):
        """An RMMQ.  The time in which z/OS did not ask (it was down, or the
        STC) is taken out of what is known of the refusals: in it RMM refused
        nothing, and nothing was forgotten."""
        began, last = self.asking or (now, now)
        away = now - last
        if not 0 <= away <= self.SILENCE:           # or this clock was put back
            began += away
            self.refused = {key: one._replace(since=one.since + away, last=one.last + away)
                            for key, one in self.refused.items()}
        self.asking = began, now
        self._forget_refusals(now)

    def _refusal(self, volume, verb, rc=0, reason=0):
        """RMM refused that verb of the volume, or (RC 0) it is done."""
        before = self.refused.pop((volume, verb), None)
        if rc:
            now = self.asking[1] if self.asking else self.clock()
            self.refused[volume, verb] = Refusal(before.since if before else now, now,
                                                 before.times + 1 if before else 1, rc, reason)

    def _needs_only(self, volume, decision):
        """What the volume needs now, as RMM has it: a command that was refused
        and is not that one was done by hand, or is needed no more.  But the
        write error, which waits its turn while the others go on."""
        for key in [key for key in self.refused if key[0] == volume
                    and key[1] not in (ERROR, decision and decision.verb)]:
            del self.refused[key]

    def _forget_refusals(self, now):
        """What nobody asks for any more is not refused: a command is tried
        again each PENDING_EVERY at the latest, but a listing of a volume that
        the reclaim leaves alone, which is refused for as long as the reclaim
        goes on wanting it, at each of its passes."""
        limit = now - self.flow.PENDING_EVERY - self.REFUSED_LATE
        passed = now - max(self.flow.PENDING_EVERY, self.reclaim_every) - self.REFUSED_LATE
        for volume in [volume for volume, when in self.let_be.items() if when < passed]:
            del self.let_be[volume]
        for volume, verb in [key for key, one in self.refused.items() if one.last < limit
                             and not (key[1] == LIST and key[0] in self.let_be)]:
            del self.refused[volume, verb]

    def refusals(self):
        """Design 181.4, for the alerts: {volume: its Refusal, the one that has
        lasted the longest} of what RMM refuses now; {}, nothing; None: it has
        not been asked for long enough to say so.  With no lock."""
        if self.asking is None:
            return None
        found, (began, now) = {}, self.asking
        for (volume, _), one in self.refused.copy().items():
            if (volume not in found
                    or one.last - one.since > found[volume].last - found[volume].since):
                found[volume] = one
        return found if found or now - began > self.flow.PENDING_EVERY + self.REFUSED_LATE else None

    def _stands(self, volume, action, ledger):
        """A step that gives a volume up is sent only while the volume is in
        that very state: since it was decided, the operator may have taken it
        back to its last committed file, released it, or cancelled its order;
        one that sends it to scratch, or holds it for the files that came
        back, only if nothing has mounted it since (its ledger is the one it
        was decided with: `ledger`); and a write error is of the
        state it was decided for: RMM's policy would replace the volume for
        it.  Nothing of it is in the journal yet, so the next listing decides
        again."""
        if action.kind in ('mark', 'release-open'):
            return self.flow.wanted(volume) == action.record['digest']
        if action.flow == 'errors':
            return (volume in self.flow.retained()
                    and self.flow.cut_write(volume) == action.record['digest'])
        return (not (action.verb in (RELEASE, NOHOLDREL) or action.record.get('returned'))
                or (self.flow.clean(volume) and self.flow.ledger(volume) == ledger))

    # The operator's order for a volume that is not DIRTY.  The API holds the
    # volume meanwhile (hold_retained), as a release does.
    def _named(self, volume, digest):
        found = per_drive_release.state_of(self.flow.directory, volume)
        if found['digest'] != digest:
            raise OrderRefused(409, f'{volume} is not in that state now ({found["state"]}): read '
                                    'it again')
        return found['state']

    def _again(self, volume):
        """RMM is listed for it at the next RMMQ."""
        for asked in (self.flow.checked, self.flow.releasing, self.looked, self.retry):
            asked.pop(volume, None)

    def _listed(self, volume):
        """The fields of RMM's last listing (None: none since the start, or
        since the volume is retained: before, it is of another use); a mark
        sent whose answer is not here yet is taken as done."""
        _, fields, retained = self.listings.get(volume, (None, None, False))
        fields = fields if retained else None
        if self._sent(volume) == MARKREPL:
            return dict(fields or {}, release_replace='Y', hold='N')
        return fields

    def _sent(self, volume):
        """The verb of the change sent whose answer is not here yet, or None."""
        sent = self.unverified.get(volume)
        if self.outstanding is not None and self.outstanding[1] == volume:
            sent = self.outstanding[3] or sent
        return sent and sent.verb

    def listed(self, volume):
        """_listed() for per_drive_release.rmm_left: {}, none since the start
        (none ever, with the agent off).  A HOLD sent is told as on: undone
        with the next listing, unless the server ends first."""
        with self.lock:
            fields = self._listed(volume) or {}
            return dict(fields, hold='Y') if self._sent(volume) in (HOLD, HOLDOUT) else fields

    def returned(self, volume):
        """The operator took files of it back, and it is in service: for a
        while RMM is asked for it, and one that it has as scratch is taken out
        and held, as a retained one is.  The answer to the operator says what
        to look at besides: a restart forgets this."""
        with self.lock:
            if self.enabled:
                self.flow.came_back[volume] = self.clock() + self.WATCH
                self._again(volume)

    def _step(self, volume, lines=read_lines):
        """The last step of its present retention, or {}."""
        last = self.flow.journal(lines).get(volume, {})
        return {} if last.get('action') in per_drive_release.ENDED else last

    def _not_ours(self, volume, lines=read_lines):
        """RMM has a HOLD on it that the server has no record of having put,
        or has changed the volume since."""
        fields = self._listed(volume)
        if as_left(self.flow.own_hold(volume, self.flow.steps(volume, lines), lines),
                   fields or {}):
            return False
        return (per_drive_release.had_hold(self._step(volume, lines)) if fields is None else
                fields.get('hold') == 'Y')

    def _too_late(self, volume, digest, lines=read_lines):
        """RMM gave it up for its replacement, or was asked to."""
        sent = [self.unverified.get(volume)]
        if self.outstanding is not None and self.outstanding[1] == volume:
            sent.append(self.outstanding[3])
        return (any(action is not None and action.verb == RELEASE for action in sent)
                or per_drive_rollback.given_up(self.flow.directory, volume, digest,
                                               lines) is not None)

    def _orderable(self, volume, state):
        """True, or OrderRefused: no order replaces a volume in this state
        (its name, state_of()'s), or none here."""
        if not self.enabled:
            raise OrderRefused(409, 'The RMM agent of this library (rmm_agent) is not enabled: '
                                    'nothing would carry the order out')
        if state == 'DIRTY':
            waits, step = self._not_ours(volume), self._step(volume).get('action')
            raise OrderRefused(409, f"{volume} is DIRTY: RMM's flow replaces it by itself, no "
                                    f'order is needed (its step: {step or "none yet"})' + (
                                        '.  It waits: it has a HOLD in RMM that the server has '
                                        'no record of having put, or RMM has changed the volume '
                                        'since.  If its data may expire, remove it (RMM '
                                        f'CHANGEVOLUME {volume} NOHOLD) and it goes on within '
                                        'minutes' if waits else ''))
        if state not in ('RECOVERY', 'REJECTED'):
            raise OrderRefused(409, f'{volume} is {state}: no order replaces it.  If its image '
                                    'is its last committed one, release it (it is read whole '
                                    'and verified); if not, put its good image back from a '
                                    'copy, with the server stopped')
        if cloudstate.unrooted_copy(self.flow.directory, volume) is not None:
            # Design 146.5: refused here, before RMM gives the volume up.
            raise OrderRefused(409, f'{volume}: {cloudstate.rebuild_text(volume)} (its ledger '
                                    'is not valid): it is not replaced')
        return True

    def orderable(self, volume, state):
        """order() takes a volume in this state, if it is not ordered yet and
        but for a HOLD that is not the server's (replacement()'s waiting): it
        is that refusal what has RMM listed again (watch)."""
        with self.lock:
            return self._orderable(volume, state)

    def order(self, volume, digest, operator):
        """The operator orders the replacement of a RECOVERY or REJECTED
        volume, named by the digest of that state: RMM's flow does it from
        there, once RMM releases the volume.  The order's record, with
        `already`: it was there (one order, the first one's).  OrderRefused:
        nothing is written."""
        with self.lock:
            state = self._named(volume, digest)
            if state == 'DIRTY' and self.enabled and self._not_ours(volume):
                self.watch[volume] = self.clock() + self.WATCH
            self._orderable(volume, state)
            if not operator:
                raise OrderRefused(400, 'The operator that orders it is needed (X-ETAPE-Operator)')
            order = ordered(self.flow.directory, volume, digest)
            already = order is not None
            if not already:
                if self._not_ours(volume):
                    self.watch[volume] = self.clock() + self.WATCH
                    raise OrderRefused(409, f'{volume} has a HOLD in RMM that the server has no '
                                            'record of having put, or RMM has changed the volume '
                                            'since: the order would take it off, and RMM could '
                                            'expire its data.  Remove it first (RMM '
                                            f'CHANGEVOLUME {volume} NOHOLD) and order again a minute '
                                            'later')
                order = dict(event='order', id=uuid.uuid4().hex, volume=volume, digest=digest,
                             state=state, operator=operator, t=utc_stamp())
                append(self.flow.path(ORDERS), order)
                logging.warning('ETAPE %s: its replacement was ordered by %s', volume, operator)
            self._again(volume)
            return dict(order, already=already)

    def cancel(self, volume, digest, operator):
        """The order is cancelled, with the agent off too, until RMM gives
        the volume up.  {'marked': True, or None: not known until the listing
        that follows every cancel, 'commands' and 'notes': what puts RMM back
        (per_drive_release.rmm_left)}."""
        with self.lock:
            state = self._named(volume, digest)
            if not operator:
                raise OrderRefused(400, 'The operator that orders it is needed (X-ETAPE-Operator)')
            order = ordered(self.flow.directory, volume, digest)
            if order is None:
                raise OrderRefused(409, f'{volume}: its replacement is not ordered')
            if self._too_late(volume, digest):
                raise OrderRefused(409, f'{volume}: its replacement is already approved (RMM '
                                        'released it, or has no data set on it): it cannot be '
                                        'cancelled' + ('' if self.enabled else '; it goes on once '
                                        'the RMM agent of this library (rmm_agent) is enabled'))
            append(self.flow.path(ORDERS), dict(order, event='cancel', state=state,
                                                operator=operator, t=utc_stamp()))
            self._again(volume)
            logging.warning('ETAPE %s: its replacement was cancelled by %s', volume, operator)
            left = per_drive_release.rmm_left(self.flow.directory, volume,
                                              self._listed(volume) or {})
            return {'marked': True if left['step'] == 'mark' else None,
                    'commands': left['commands'], 'notes': left['notes']}

    def replacement(self, volume, state, lines=read_lines):
        """Who replaces a retained volume (state: per_drive_release.state_of)
        and where it is: {agent: enabled, by: 'flow' (DIRTY), 'order' or None
        (it may be ordered), operator, since (of the order), step, basis,
        waiting: what stops it or, not ordered yet, would, as RMM was last
        listed: 'ROLLBACK' (an order back to its last committed file that a
        cut left half way), 'RETURNED' (files that the operator took back, of
        which RMM has no data set), 'HOLD' (one that is not the server's),
        'OPEN' (marked, and RMM releases no open volume by itself) or None,
        cancel: the order may still be cancelled, error: {t, text} of RMM or
        None}."""
        with self.lock:
            order = ordered(self.flow.directory, volume, state['digest'], lines) or {}
            last, waiting = self._step(volume, lines), None
            dirty = state['state'] == 'DIRTY'
            if dirty and self.flow.half_way(volume, state['digest'], lines):
                waiting = 'ROLLBACK'
            elif dirty and last.get('action') in ('hold', 'observed') and self.flow.files_back(
                    volume, self._listed(volume) or {}, lines):
                waiting = 'RETURNED'
            elif ((state['state'] in per_drive_release.RETAINED_STATES
                   or last.get('action') == 'mark') and self._not_ours(volume, lines)):
                waiting = 'HOLD'                            # no order replaces another state
            elif last.get('action') == 'mark' and (self._listed(volume) or {}).get(
                    'availability') == 'Open':
                waiting = 'OPEN'
            return {'agent': self.enabled,
                    'by': 'flow' if dirty else 'order' if order else None,
                    'operator': order.get('operator'), 'since': order.get('t'),
                    'step': last.get('action'), 'basis': last.get('basis'),
                    'waiting': waiting,
                    'cancel': bool(order) and not self._too_late(volume, state['digest'],
                                                                 lines),
                    'error': self.failed.get(volume)}

    def scratch_word(self, volume, since, now=None):
        """Design 99, the reclaim's second key: RMM's status of volume
        ('SCRATCH', 'MASTER', ...) from a listing taken at or after `since`
        (when the server marked it SCRATCH, epoch) and at most CONFIRM_AGE
        old, with the time of that listing; else None, and the listing is
        asked for (the STC lists it at its next RMMQ that has nothing else).
        Disabled: None, never asked.
        P3-5 (REV5-1111): UNLISTED once UNLISTED_AFTER listings of it
        failed in a row (_unlisted), not asked again until the server
        marks it SCRATCH at another time (`since` changes) or for
        UNLISTED_AGAIN: an RMM that was down for a while (every listing
        fails) does not leave its candidates unreclaimed until a restart."""
        if not self.enabled:
            return None
        with self.lock:
            now = self.clock() if now is None else now
            listing = self.listings.get(volume)
            if listing is not None and listing[0] >= since and now - listing[0] <= self.CONFIRM_AGE:
                return listing[1]['status'], listing[0]
            asked = self.asked.get(volume)
            if asked is None or asked[0] != since:
                self.asked[volume] = asked = [since, 0, None]
            if asked[1] >= self.UNLISTED_AFTER:
                if now - asked[2] < self.UNLISTED_AGAIN:
                    self.let_be[volume] = now
                    one = self.refused.get((volume, LIST))
                    if one is not None:             # it still wants it, and still has not got it
                        self.refused[volume, LIST] = one._replace(last=self.asking[1])
                    return UNLISTED, None
                asked[1] = 0                    # a day on: asked again
            self.wanted.setdefault(volume, now)
            return None

    def _unlisted(self, volume, now):
        """P3-5 (REV5-1111): a listing of a volume the reclaim waits for
        failed (the caller holds the lock).  After UNLISTED_AFTER in a row
        it is no longer asked for, and that is said once: RMM cannot list
        it (deleted from RMM, a pool the STC's user cannot list), and
        asking kept the scratch maintenance on its two-minute pass and the
        STC on a LISTVOLUME every RETRY_GAP, for ever.  Nothing is
        reclaimed without RMM's word, as before."""
        asked = self.asked.get(volume)
        if volume not in self.wanted or asked is None:
            return
        asked[1] += 1
        if asked[1] >= self.UNLISTED_AFTER:
            asked[2] = now
            del self.wanted[volume]
            logging.warning('ETAPE RMM %s: no listing in %d tries; the scratch reclaim leaves it '
                            'alone until the server marks it SCRATCH again', volume, asked[1])

    def _commit(self, volume, action, step, now):
        """Journalled; else (a full disk) a change done in RMM is kept, and
        written with the next listing that shows it: forgotten, the server's
        own HOLD would pass for the installation's.  Whether it is written."""
        try:
            self.flow.commit(volume, action, step)
        except OSError as exc:
            if action.verb != NONE:
                self.unverified[volume] = action
            self.retry[volume] = now + self.flow.RETRY_GAP
            if isinstance(exc, fence.Fenced):
                raise
            logging.error('ETAPE RMM %s %s not journalled: %s; tried again with its next listing',
                          volume, action.kind, exc)
            return False
        return True

    def _not_known(self, volume, now):
        """RMM said again that it has no such volume: one in service is not
        asked for any more after UNLISTED_AFTER in a row."""
        self.unknown[volume] = self.unknown.get(volume, 0) + 1
        if self.unknown[volume] >= self.UNLISTED_AFTER:
            self.unverified.pop(volume, None)
            action = self.flow.unknown(volume)
            if action is not None and self._commit(volume, action, None, now):
                del self.unknown[volume]
                self._refusal(volume, LIST)

    def _issue(self, volume, verb, action, now):
        step = self.next_id
        self.next_id = self.next_id % 0xFFFFFFFF + 1
        self.outstanding = (step, volume, verb, action, now)
        logging.info('ETAPE RMM step %d: %s verb %d (%s)', step, volume, verb,
                     command_text(verb, volume))
        return step, volume, verb

    def result(self, step, volume, verb, change_rc, change_reason, list_rc, list_reason, stream):
        """Take one RMMR.  Returns 0 accepted, 1 not the outstanding step."""
        with self.lock:
            now = self.clock()
            if self.outstanding is None or self.outstanding[:3] != (step, volume, verb):
                logging.warning('ETAPE RMM result of step %d (%s verb %d) is not the outstanding one',
                                step, volume, verb)
                return 1
            action = self.outstanding[3]
            self.outstanding = None
            self.looked[volume] = now
            self.failed.pop(volume, None)
            if verb != LIST and change_rc:
                self.failed[volume] = {'t': utc_stamp(now), 'text': (
                    f'{command_text(verb, volume)}: RC {change_rc} reason {change_reason}')}
                logging.warning('ETAPE RMM step %d %s: RMM RC %d reason %d (%s)', step, volume,
                                change_rc, change_reason, command_text(verb, volume))
                self.retry[volume] = now + self.flow.RETRY_GAP
                self._refusal(volume, verb, change_rc, change_reason)
            self._refusal(volume, LIST, list_rc, list_reason)
            try:
                if list_rc:
                    raise ValueError(f'LISTVOLUME RC {list_rc} reason {list_reason}')
                fields = volume_fields(stream, volume)
            except ValueError as exc:
                logging.warning('ETAPE RMM step %d %s: no listing: %s', step, volume, exc)
                self.failed[volume] = {'t': utc_stamp(now), 'text': str(exc)}
                if action is not None and not change_rc:    # refused: it was not done
                    self.unverified[volume] = action
                self.retry[volume] = now + self.flow.RETRY_GAP
                self._unlisted(volume, now)
                if (list_rc, list_reason) == UNKNOWN:
                    self._not_known(volume, now)
                return 0
            # Design 99: every listing is RMM's word for the reclaim too.
            self.listings[volume] = (now, fields, volume in self.flow.retained())
            self.unknown.pop(volume, None)
            if fields['hold'] != 'Y':
                self.watch.pop(volume, None)
            if fields['status'] != 'SCRATCH':
                self.flow.came_back.pop(volume, None)
            self.asked.pop(volume, None)
            if self.wanted.pop(volume, None) is not None:
                logging.info('ETAPE RMM %s listed for the scratch reclaim: %s', volume,
                             fields['status'])
            if fields['datasets'] < 0:
                # 32e-2 (z/OS, 11-10): a listing came without its STAT
                # group (DSC, PWT): say what did come, to find out why.
                logging.warning('ETAPE RMM step %d %s: listing of %d bytes without DSC (list RC %d '
                                'reason %d); SFIs %s', step, volume, len(stream), list_rc, list_reason,
                                ' '.join(i.hex() for i, _ in sfis(stream)))
            late = self.unverified.pop(volume, None)
            if late is not None and verified(fields, late.expect):
                self._refusal(volume, late.verb)
                if not self._commit(volume, late, step, now):   # done before; seen now
                    return 0
                logging.warning('ETAPE RMM %s %s verified late', volume, late.kind)
            elif (late is not None and late.verb == MARKREPL and fields['release_replace'] == 'Y'
                    and fields['hold'] == 'Y'):
                # The mark was done, it may be, and this HOLD put since: it is
                # not the server's any more, and an order waits for it.
                was = [fields['status'], 'Y']
                if not self._commit(volume, Action('p14a', 'observed', record=dict(
                        before=was, after=was, reason='it has a HOLD after the mark, whose answer '
                                                      'was lost')), step, now):
                    self.unverified[volume] = late
                    return 0
            if action is not None:
                if not change_rc and verified(fields, action.expect):
                    self._refusal(volume, verb)
                    if not self._commit(volume, action, step, now):
                        return 0
                    logging.warning('ETAPE RMM %s %s done (%s)', volume, action.kind,
                                    command_text(action.verb, volume))
                else:
                    logging.warning('ETAPE RMM %s %s NOT VERIFIED: RMM %s, expected %s', volume,
                                    action.kind, fields, action.expect)
                    self.retry[volume] = now + self.flow.RETRY_GAP
                    return 0
            for _ in range(self.MAX_PASSIVE):
                decision = self.flow.decide(volume, fields, now)
                if decision is None or decision.verb != NONE:
                    self._needs_only(volume, decision)
                if decision is None:
                    return 0
                if decision.verb == NONE:
                    if not self._commit(volume, decision, step, now):
                        return 0
                    logging.warning('ETAPE RMM %s %s (no RMM change)', volume, decision.kind)
                    continue
                self.ready = (volume, decision, self.flow.ledger(volume))
                return 0
            return 0


# -- the wire ------------------------------------------------------------------

def encode_step(step):
    """RMMQ's answer: step id u32, VOLSER (6 ASCII), verb u8; zeros = none."""
    if step is None:
        return bytes(11)
    number, volume, verb = step
    return number.to_bytes(4, 'big') + volume.encode('ascii') + bytes([verb])


RESULT_HEAD = 27


def decode_result(payload):
    """RMMR: step id u32, VOLSER, verb u8, change RC and reason u32, list RC
    and reason u32, then the SFI stream of the listing (at most
    MAX_SFI_STREAM).  ValueError if malformed."""
    if not RESULT_HEAD <= len(payload) <= RESULT_HEAD + MAX_SFI_STREAM:
        raise ValueError('Invalid RMMR length')
    step = int.from_bytes(payload[:4], 'big')
    volume = payload[4:10]
    verb = payload[10]
    if not step or any(c not in b'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789' for c in volume) \
            or not LIST <= verb <= NOHOLDREL:
        raise ValueError('Invalid RMMR step')
    words = [int.from_bytes(payload[11 + 4 * i:15 + 4 * i], 'big') for i in range(4)]
    return (step, volume.decode('ascii'), verb, *words, bytes(payload[RESULT_HEAD:]))
