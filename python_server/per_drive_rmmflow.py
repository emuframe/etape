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
  errors  one permanent write error per DIRTY/RECOVERY instance
  P14b    the replacement of a DIRTY volume: mark, release-open, approve,
          confirm-replace, confirm-init (return-scratch without data)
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
import json
import logging
import re
import threading
import time
from pathlib import Path

import per_drive_fence as fence
import per_drive_lab
import per_drive_retained
from per_drive_layout import ledger_path, state_path

JOURNAL = '.etape-rmm-journal.jsonl'
ERRORS = '.etape-rmm-errors.jsonl'
APPROVALS = '.etape-replace-approvals.jsonl'
REPLACED = '.etape-replaced.jsonl'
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

def stamp():
    return time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime())


# S8 (review of 23-10): each journal kept parsed while its file keeps its
# size and modification time; path -> (mtime_ns, size, records).
_LINES = {}
_LINES_LOCK = threading.Lock()


def read_lines(path):
    """The JSON records of a journal, one a line ([] without the file).
    S8: the agent read every journal again at each RMMQ (~1,300 records,
    5 ms, in the laboratory's 3480 library); now only a file that changed
    is read.  The stat comes before the read, so a record appended in
    between is read now and the next call, seeing another size, reads it
    again.  The list is shared: callers never change it nor its records."""
    path = Path(path)
    try:
        stat = path.stat()
    except FileNotFoundError:
        return []
    key, mark = str(path), (stat.st_mtime_ns, stat.st_size)
    with _LINES_LOCK:
        cached = _LINES.get(key)
    if cached is not None and cached[0] == mark:
        return cached[1]
    try:
        text = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        return []
    records = [json.loads(line) for line in text.splitlines() if line.strip()]
    with _LINES_LOCK:
        _LINES[key] = (mark, records)
    return records


def append_lines(path, records):
    path = Path(path)
    fence.make_dir(path.parent, exist_ok=True)
    fence.append_record(path, ''.join(json.dumps(record, sort_keys=True) + '\n'
                                      for record in records).encode('utf-8'))


P14B_IN_FLIGHT = ('mark', 'release-open', 'approve', 'confirm-replace')


def expired(fields, today=None):
    """RMM's expiration date is before today ('' never is)."""
    today = time.strftime('%Y/%j') if today is None else today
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
            replaced_at[r['volume']] = max(replaced_at.get(r['volume'], ''), r.get('t', ''))
        if not generated:
            return dict(volumes)
        # The guard's 10-10 rule: an entry older than that volume's
        # replacement is stale (the list predates the server's start).
        return {v: e for v, e in volumes.items() if not replaced_at.get(v, '') > generated}

    def journal(self):
        return {r['volume']: r for r in read_lines(self.path(JOURNAL))}

    def errors(self):
        return {(r['volume'], r['digest']) for r in read_lines(self.path(ERRORS))}

    def replaced(self):
        return {(r['volume'], r['digest']) for r in read_lines(self.path(REPLACED))}

    def ledger(self, volume):
        """(state, digest) of the volume's ledger; (None, None) unreadable,
        ('NONE', None) without one (never mounted by this server: D2)."""
        from per_drive_durability import Ledger
        if not ledger_path(self.directory, volume).exists():
            return 'NONE', None
        try:
            ledger = Ledger(self.directory, volume)
            return ledger.latest['state'], ledger.digest
        except Exception:     # unreadable now (or being appended): not CLEAN
            return None, None

    def clean(self, volume):
        return self.ledger(volume)[0] in ('CLEAN', 'NONE')

    # Which volumes need a look.
    def due(self, now=None):
        """The volumes some flow needs RMM's word on now, in flow order."""
        now = time.time() if now is None else now
        retained, journal = self.retained(), self.journal()
        out = []

        def add(volume):
            if volume not in out:
                out.append(volume)
        held = {v for v, r in journal.items() if r['action'] == 'hold'}
        seen = {v for v, r in journal.items() if r['action'] in ('observed',) + P14B_IN_FLIGHT}
        for volume in sorted(set(retained) - held - seen):
            add(volume)                                     # P14a: hold it
        for volume in sorted(held - set(retained)):
            if self.clean(volume):
                add(volume)                                 # P14a: undo the hold
        errors = self.errors()
        for volume in sorted(retained):
            if (volume, self.ledger(volume)[1]) in errors:
                continue
            if now - self.error_checked.get(volume, -1e18) >= self.PENDING_EVERY:
                add(volume)                                 # errors: mark it
        replaced = self.replaced()
        for volume, record in sorted(journal.items()):
            # The journal keeps every volume ever handled: a ledger is read
            # only for the actions that depend on it.
            action = record['action']
            waited = now - self.checked.get(volume, -1e18) >= self.PENDING_EVERY
            if action == 'approve':
                if (volume, record.get('digest')) in replaced:
                    add(volume)                             # replaced: confirm
            elif action == 'confirm-replace':
                add(volume)                                 # INIT may be pending now
            elif action in ('mark', 'release-open'):
                if ((record.get('basis') == 'no-data' or action == 'release-open' or waited)
                        and self.ledger(volume)[0] == 'DIRTY'):
                    add(volume)                             # waiting for RMM's release
            elif action in ('hold', 'observed') and volume in retained:
                if waited and self.ledger(volume)[0] == 'DIRTY':
                    add(volume)                             # P14b: mark it
        return out

    # One decision from one listing.
    def decide(self, volume, fields, now=None):
        """The next Action for `volume` given RMM's fields, or None."""
        now = time.time() if now is None else now
        retained, journal = self.retained(), self.journal()
        record = journal.get(volume)
        action = record['action'] if record else None
        status, hold = fields['status'], fields['hold']
        reason = retained.get(volume, {}).get('reason', '')
        # P14a: out of scratch and held.
        in_flight = action in ('observed',) + P14B_IN_FLIGHT
        if volume in retained and action != 'hold' and not in_flight:
            before = [status, hold]
            if status == 'SCRATCH':
                return Action('p14a', 'hold', HOLDOUT, {'status': 'USER', 'hold': 'Y'},
                              dict(before=before, after=['USER', 'Y'], reason=reason))
            if status != 'UNKNOWN' and hold == 'N':
                return Action('p14a', 'hold', HOLD, {'status': status, 'hold': 'Y'},
                              dict(before=before, after=[status, 'Y'], reason=reason))
            return Action('p14a', 'observed', record=dict(before=before, after=before, reason=reason))
        # P14a: its own hold undone.
        if action == 'hold' and volume not in retained and self.clean(volume):
            now_ = [status, hold]
            if now_ != record['after']:
                return Action('p14a', 'abandoned', record=dict(before=now_, after=now_, reason=(
                    f"RMM now {now_}, the guard set {record['after']}: not undone")))
            verb = NOHOLDREL if record['before'][0] == 'SCRATCH' else NOHOLD
            return Action('p14a', 'release', verb, {'status': status, 'hold': 'N'},
                          dict(before=now_, after=[status, 'N'], reason='no longer retained, CLEAN'))
        # Errors: one permanent write error per DIRTY/RECOVERY instance; a
        # mark RMM refused is tried again only after PENDING_EVERY, and the
        # replacement flow goes on meanwhile (the guard's flows were apart).
        state, digest = self.ledger(volume)
        if (volume in retained and (volume, digest) not in self.errors()
                and now - self.error_checked.get(volume, -1e18) >= self.PENDING_EVERY):
            self.error_checked[volume] = now
            if fields['perm_write'] > 0:
                return Action('errors', 'already', record=dict(digest=digest, perm_write=fields['perm_write']))
            if status != 'UNKNOWN':
                return Action('errors', 'marked', ERROR, {'perm_write': 1}, dict(digest=digest))
        # P14b: the replacement of a DIRTY volume.
        if record is None:
            return None
        if action in ('hold', 'observed') and volume in retained and state == 'DIRTY':
            self.checked[volume] = now
            if fields['datasets'] == 0:
                if status == 'SCRATCH':
                    return Action('p14b', 'mark', HOLDOUT, {'status': 'USER', 'hold': 'Y'},
                                  dict(digest=digest, basis='no-data'))
                return Action('p14b', 'mark', record=dict(digest=digest, basis='no-data'))
            if fields['datasets'] > 0:
                return Action('p14b', 'mark', MARKREPL, {'release_replace': 'Y', 'hold': 'N'},
                              dict(digest=digest, basis='rmm-replace'))
            return None
        if action in ('mark', 'release-open') and state == 'DIRTY':
            self.checked[volume] = now
            if record.get('digest') != digest:
                return None                                 # another DIRTY now
            if record.get('basis') == 'no-data' or fields['pending_replace'] == 'Y':
                return Action('p14b', 'approve', record=dict(digest=digest, basis=record.get('basis')),
                              approval=True)
            if action == 'mark' and fields['availability'] == 'Open' and expired(fields):
                # A job cut before CLOSE leaves the volume Open, and RMM never
                # releases an Open volume itself (EDG2404W); IBM's answer is
                # DELETEVOLUME RELEASE, only once RMM's own date has passed.
                return Action('p14b', 'release-open', RELEASE,
                              {'availability': 'Pending Release', 'pending_replace': 'Y'},
                              dict(digest=digest, basis=record.get('basis')))
            return None
        if action == 'approve' and (volume, record.get('digest')) in self.replaced():
            if state != 'CLEAN':
                return None                                 # the new ledger first
            if record.get('basis') == 'no-data':
                return Action('p14b', 'return-scratch', NOHOLDREL,
                              {'hold': 'N', 'availability': 'Pending Release'},
                              dict(digest=record.get('digest')))
            if fields['pending_replace'] == 'Y':
                return Action('p14b', 'confirm-replace', CONFREPL, {'pending_replace': 'N'},
                              dict(digest=record.get('digest')))
            return None
        if action == 'confirm-replace':
            if fields['pending_init'] == 'Y':
                return Action('p14b', 'confirm-init', CONFINIT, {'pending_init': 'N'},
                              dict(digest=record.get('digest')))
            if fields['pending_init'] == 'N':
                return Action('p14b', 'confirm-init', record=dict(digest=record.get('digest')))
        return None

    def commit(self, volume, action, step=None):
        """Journal a decided (and, with a verb, verified) action."""
        t = stamp()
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
        record = dict(t=t, volume=volume, action=action.kind, command=command,
                      digest=action.record.get('digest'),
                      basis=action.record.get('basis') or previous.get('basis'),
                      before=previous.get('after'), after=None, job=tag, verify=tag)
        if action.approval:
            append_lines(self.path(APPROVALS), [dict(t=t, volume=volume, digest=record['digest'],
                                                     basis=record['basis'])])
        append_lines(self.path(JOURNAL), [record])


class RmmAgent:
    """Hands the STC one step at a time (RMMQ) and takes its result (RMMR).

    enabled False: every RMMQ answers 'nothing' (the PC guard still works;
    never both at once).  Thread-safe: RMMQ/RMMR come on any unit session."""

    STEP_TIMEOUT = 120.0      # a step whose result has not come back
    LOOK_GAP = 60.0           # between two listings of one volume
    MAX_PASSIVE = 4           # passive records journalled from one listing
    CONFIRM_AGE = 3600.0      # design 99: a listing is RMM's word this long
    UNLISTED_AFTER = 3        # P3-5: failed listings before the reclaim lets a volume be
    UNLISTED_AGAIN = 86400.0  # P3-5: and how long it is let be before it is asked again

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
        self.ready = None           # (volume, action): the change to issue next
        self.unverified = {}        # volume: action of a step given up
        self.looked = {}            # volume: last listing
        self.retry = {}             # volume: not before
        self.listings = {}          # design 99: volume: (when, fields) of its last listing
        self.wanted = {}            # design 99: volume: when the reclaim asked for a listing
        self.asked = {}             # P3-5: volume: [scratch mark asked about, failed listings, let be at]

    def next_step(self):
        """(step id, volume, verb), or None: nothing to do now."""
        if not self.enabled:
            return None
        with self.lock:
            now = self.clock()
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
                volume, action = self.ready
                self.ready = None
                return self._issue(volume, action.verb, action, now)
            for volume in self.flow.due(now):
                if now < self.retry.get(volume, 0) or now - self.looked.get(volume, -1e18) < self.LOOK_GAP:
                    continue
                return self._issue(volume, LIST, None, now)
            # Design 99: then the listings the reclaim waits for, in order.
            for volume in list(self.wanted):
                if now < self.retry.get(volume, 0) or now - self.looked.get(volume, -1e18) < self.LOOK_GAP:
                    continue
                return self._issue(volume, LIST, None, now)
            return None

    def scratch_word(self, volume, since, now=None):
        """Design 99, the reclaim's second key: RMM's status of volume
        ('SCRATCH', 'MASTER', ...) from a listing taken at or after `since`
        (when the server marked it SCRATCH, epoch) and at most CONFIRM_AGE
        old; else None, and the listing is asked for (the STC lists it at
        its next RMMQ that has nothing else).  Disabled: None, never asked.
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
                return listing[1]['status']
            asked = self.asked.get(volume)
            if asked is None or asked[0] != since:
                self.asked[volume] = asked = [since, 0, None]
            if asked[1] >= self.UNLISTED_AFTER:
                if now - asked[2] < self.UNLISTED_AGAIN:
                    return UNLISTED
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
            if verb != LIST and change_rc:
                logging.warning('ETAPE RMM step %d %s: RMM RC %d reason %d (%s)', step, volume,
                                change_rc, change_reason, command_text(verb, volume))
                self.retry[volume] = now + self.flow.RETRY_GAP
            try:
                if list_rc:
                    raise ValueError(f'LISTVOLUME RC {list_rc} reason {list_reason}')
                fields = volume_fields(stream, volume)
            except ValueError as exc:
                logging.warning('ETAPE RMM step %d %s: no listing: %s', step, volume, exc)
                if action is not None:
                    self.unverified[volume] = action
                self.retry[volume] = now + self.flow.RETRY_GAP
                self._unlisted(volume, now)
                return 0
            # Design 99: every listing is RMM's word for the reclaim too.
            self.listings[volume] = (now, fields)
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
                self.flow.commit(volume, late, step)        # done before; seen now
                logging.warning('ETAPE RMM %s %s verified late', volume, late.kind)
            if action is not None:
                if not change_rc and verified(fields, action.expect):
                    self.flow.commit(volume, action, step)
                    logging.warning('ETAPE RMM %s %s done (%s)', volume, action.kind,
                                    command_text(action.verb, volume))
                else:
                    logging.warning('ETAPE RMM %s %s NOT VERIFIED: RMM %s, expected %s', volume,
                                    action.kind, fields, action.expect)
                    self.retry[volume] = now + self.flow.RETRY_GAP
                    return 0
            for _ in range(self.MAX_PASSIVE):
                decision = self.flow.decide(volume, fields, now)
                if decision is None:
                    return 0
                if decision.verb == NONE:
                    self.flow.commit(volume, decision, step)
                    logging.warning('ETAPE RMM %s %s (no RMM change)', volume, decision.kind)
                    continue
                self.ready = (volume, decision)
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
