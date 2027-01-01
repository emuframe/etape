"""M1 (design 42): the audit trail of tape use.

The OCE exit (IFG019VM, ETAPOCMN) records every file start and file end on
an ETAPE unit in a ring in common storage: the job, its JOBID, user and
step (TIOT, IAZXJSAB), the data set and its file number (JFCB), the volume
and the OPEN option (TEPM), and at the end its block count or its ABEND.
The STC sends the records with AUDT on a session with nothing mounted;
the server keeps them in its own journal, never in a volume ledger (the
ledger accepts only its own fields: anything else would make the volume
RECOVERY REQUIRED).

Journal: tapes/etape-state/audit/etape-audit-YYYYMM[.k].jsonl, append
only, one line per record, each line the ledger's envelope
{"record": ..., "sha256": ...} with "previous" chaining every line of
every file; fsynced before the answer.  A record is stored once per
(ring epoch, unit, sequence number): the STC sends again what it did not
see acknowledged.  A torn last line (a crash during a write, never
acknowledged) is left as it is: the next write starts a new segment whose
first line says so.  Tape service never depends on the audit trail.

Design 189: a month that the site had archived (per_drive_archive) is read and
proved as the others; the server never writes in it again.

Design 91a (07-11, 91.13 question 9: one journal): with a server of several
z/OS systems each record carries its "system" (the one of the session that
sent it) and is stored once per (system, ring epoch, unit, sequence
number): the 0D00 of two systems are two units.  The server's own events
(a mount refused because the volume is another system's, or held by
another system's unit) go to the same journal, with both systems
(AuditJournal.event).  Without systems the records are as before.
"""
import collections
import datetime
import hashlib
import json
import logging
import os
import re
import struct
import threading
import time

import per_drive_archive as archive
import per_drive_fence as fence
import per_drive_journals as journals
import per_drive_reading as reading
from per_drive_bounded import Bounded
from per_drive_durability import canonical
from per_drive_layout import state_dir
from per_drive_protocol import CONTROL_DEVICE


def _via(device):
    """The session a record came by: its unit, or CTL (design 44)."""
    return 'CTL' if device == CONTROL_DEVICE else f'{device:04X}'

# The 128-byte record, the same in the ring and on the wire (big-endian):
# seq, event, TEPMFUNC, TEPMOPENOP, TEPMFLAG1, STCK, unit, DEVSMGEN,
# TEPMVSEQ, JFCBFLSQ, volume, valid bits, TEPEFLAG1, TEPMABCODE,
# TEPMRSNCODE, TEPETBLK, TIOCNJOB, TIOCSTEP, JOBID, user, JFCBDSNM.
RECORD = struct.Struct('!IBBBBQHHHH6sBBIII8s16s8s8s44s')
# version, count, the leap seconds the TOD counts (CVTLSO, so that a
# record's time is UTC), ring epoch (the STCK of the ring's creation).
HEADER = struct.Struct('!BBHQ')
VERSION = 1
MAX_RECORDS = 32

START, END, GAP = 1, 2, 0xFF
EVENTS = {START: 'START', END: 'END', GAP: 'GAP'}
FUNCS = {1: 'OPEN', 2: 'EOV', 3: 'CLOSE_T', 4: 'CLOSE'}
# idac700, OCE main parameter list, TEPMOPENOP (low four bits).
OPEN_OPTIONS = {0x0: 'INPUT', 0x1: 'RDBACK', 0x3: 'INOUT', 0x6: 'OUTINX', 0x7: 'OUTIN',
                0xE: 'EXTEND', 0xF: 'OUTPUT'}
# Valid bits: what the exit could read.
V_TIOT, V_JSAB, V_JFCB, V_TEPE = 0x80, 0x40, 0x20, 0x10
ABEND_FLAGS = 0x0C          # TEPMSAB, TEPMAB
TOD_UNIX = 2208988800       # seconds from 1900 (the TOD epoch) to 1970
NAME = re.compile(r'etape-audit-(\d{6})(?:\.(\d+))?\.jsonl')
# What a start reads of the last file, for the records that the STC may send
# again: more than the lines of use (design 190) that a stop with every unit
# of a big installation mounted leaves after them.
TAIL = 1 << 20


def _text(raw):
    text = raw.rstrip(b'\x00\x40').decode('cp500')
    return ''.join(char if char.isprintable() else '?' for char in text)


def _tod(value, leap=0):
    if not value:
        return None
    micro = (value >> 12) - (TOD_UNIX + leap) * 1000000
    when = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc) + \
        datetime.timedelta(microseconds=micro)
    return when.strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def _abend(code):
    system, user = (code >> 12) & 0xFFF, code & 0xFFF
    return f'S{system:03X}' if system else f'U{user:04d}'


# D57 (issue #267): a VOLSER is one to six of A-Z, 0-9 and the national
# characters @ # $.  The exit copies TEPMMTVOL/TEPMVOL as it finds them, and
# a file end of an OPEN that ended before the volume was verified (its job
# cancelled or ended while the OPEN waited for the mount) leaves whatever
# was there: the journal said '???ë??'.  What is not a VOLSER is no volume.
VOLSER = re.compile(r'[A-Z0-9@#$]{1,6}')


def volume_or_none(text):
    """The VOLSER, or None when the record carries none."""
    return text if isinstance(text, str) and VOLSER.fullmatch(text) else None


def decode_record(raw, leap=0):
    """One record as the journal keeps it.  Fields the exit could not read
    (their valid bit off) are None."""
    (seq, event, func, openop, flag1, stck, device, mgen, vseq, fseq, volser, valid, _eflag,
     abcode, rsn, blocks, job, step16, jobid, user, dsn) = RECORD.unpack(raw)
    out = dict(device=f'{device:04X}', seq=seq, event=EVENTS.get(event, f'X{event:02X}'))
    if event == GAP:
        out.update(lost=blocks, time=_tod(stck, leap))
        return out
    first, second = _text(step16[:8]), _text(step16[8:])
    tiot, jsab, jfcb = valid & V_TIOT, valid & V_JSAB, valid & V_JFCB
    out.update(func=FUNCS.get(func, f'X{func:02X}'),
               open=OPEN_OPTIONS.get(openop & 0x0F, f'X{openop:02X}'),
               job=_text(job) if tiot else None,
               jobid=_text(jobid) if jsab else None,
               user=_text(user) if jsab else None,
               step=(second or first) if tiot else None,
               procstep=(first if second else '') if tiot else None,
               dsn=_text(dsn) if jfcb else None,
               file=fseq if jfcb else None,
               vseq=vseq, volume=volume_or_none(_text(volser)), mgen=mgen,
               time=_tod(stck, leap))
    if event == END:
        out['result'] = 'ABEND' if flag1 & ABEND_FLAGS else 'NORMAL'
        out['blocks'] = blocks if valid & V_TEPE else None
        if flag1 & ABEND_FLAGS:
            # D57: the abend flags with no code (TEPMABCODE 0: the abend of
            # another task ended the OPEN; D56K1's U0056 came as 0) is an
            # unknown code, never U0000.  D158 (#439): its reason then is
            # unknown too unless z/OS gave one (WEBTCUT's 714-0C came with
            # code 0 and reason 0): never a 00000000 that looks known.
            out.update(code=_abend(abcode) if abcode else None,
                       rsn=f'{rsn:08X}' if abcode or rsn else None)
    return out


def decode_payload(payload):
    """(ring epoch, records) of an AUDT request; ValueError if malformed."""
    if len(payload) < HEADER.size:
        raise ValueError('Short AUDT payload')
    version, count, leap, epoch = HEADER.unpack_from(payload)
    if version != VERSION or not 1 <= count <= MAX_RECORDS or leap > 255 or not epoch:
        raise ValueError('Invalid AUDT header')
    if len(payload) != HEADER.size + count * RECORD.size:
        raise ValueError('Invalid AUDT length')
    records = []
    for index in range(count):
        raw = payload[HEADER.size + index * RECORD.size:HEADER.size + (index + 1) * RECORD.size]
        seq, event = struct.unpack_from('!IB', raw)
        # Design 51 (step 2): the unit is any device number (u16): the
        # configured units change with DEVICES=, and a record sent late
        # keeps the unit that wrote it.
        if not seq or event not in EVENTS:
            raise ValueError('Invalid AUDT record')
        records.append(decode_record(raw, leap))
    return epoch, records


LOG_ORDER = ('func', 'open', 'job', 'jobid', 'user', 'step', 'procstep', 'dsn', 'file', 'vseq',
             'volume', 'mgen', 'time', 'via', 'result', 'code', 'rsn', 'blocks', 'system')


def _unit(system, device):
    """Design 91a: a unit of the mount log: its device ('0D00'), or
    'SYSB/0D00' when the record names its system."""
    return device if system is None else f'{system}/{device}'


def log_line(entry):
    def show(value):
        return '-' if value is None else str(value)
    keys = (('lost', 'note', 'time', 'via', 'system') if entry['event'] == 'GAP' else LOG_ORDER)
    return 'ETP2 AUDT ' + ' '.join(
        [f"device={entry['device']}", f"seq={entry['seq']}", f"event={entry['event']}"] +
        [f'{key}={show(entry[key])}' for key in keys if key in entry])


LINE = re.compile(rb'\{"record":(\{.*\}),"sha256":"([0-9a-f]{64})"\}\n', re.DOTALL)


def _parse(line):
    """The record of one journal line, or ValueError."""
    match = LINE.fullmatch(line)
    if match is not None and hashlib.sha256(match[1]).hexdigest() == match[2].decode():
        # The bytes that were signed as they were written: a third of the time.
        return json.loads(match[1]), match[2].decode()
    envelope = json.loads(line)
    if not isinstance(envelope, dict) or set(envelope) != {'record', 'sha256'}:
        raise ValueError('Invalid audit envelope')
    record = envelope['record']
    if (canonical(envelope) + b'\n' != line
            or hashlib.sha256(canonical(record)).hexdigest() != envelope['sha256']):
        raise ValueError('Audit checksum or encoding mismatch')
    return record, envelope['sha256']


def _files(folder):
    """The files of the journal, in order; OSError when its folder does not
    say: a chain is never begun again beside the one that is there."""
    found = []
    for entry in reading.entries(folder):
        match = NAME.fullmatch(entry.name)
        if match:
            found.append(((match.group(1), int(match.group(2) or 0)), folder / entry.name))
    return [path for _, path in sorted(found)]


def _shown(record):
    """D57: a line written before the fix keeps what the exit sent (the journal
    is chained, never rewritten); shown as no volume."""
    if record.get('volume') is not None and volume_or_none(record['volume']) is None:
        return dict(record, volume=None, volume_raw=record['volume'])
    return record


# Design 189: the audit, for who looks for something in it.
JOURNAL = journals.Kind('audit', NAME, 'received', lambda line: _parse(line)[0],
                        lambda line: json.loads(line)['record'], _shown, chained=True)


def verify(directory):
    """The number of records of the chain, which is whole, or ValueError
    (checked())."""
    return checked(directory)[0]


def checked(directory):
    """Check every line of every journal file in order: (the records, {month:
    how many of them only the seal of a month that is not here says}), or
    ValueError.  A torn last line of a file is allowed (it was never
    acknowledged)."""
    previous, count, away = '0' * 64, 0, {}
    for source in archive.sources(state_dir(directory) / 'audit', JOURNAL, strict=True):
        name, seal = source.path.name, getattr(source, 'seal', None)
        if source.window is None:
            if seal['first'] is None:
                continue
            if (seal['first']['previous'], seal['first']['n']) != (previous, count + 1):
                raise ValueError(f'Audit chain broken in the seal of {name}')
            away[source.key[0]] = away.get(source.key[0], 0) + seal['last']['n'] - count
            previous, count = seal['last']['sha256'], seal['last']['n']
            continue
        for line in journals.lines(source):
            record, digest = _parse(line)
            if record.get('previous') != previous or record.get('n') != count + 1:
                raise ValueError(f'Audit chain broken in {name} at line {count + 1}')
            previous, count = digest, count + 1
        if seal and seal['last'] and (seal['last']['sha256'],
                                      seal['last']['n']) != (previous, count):
            raise ValueError(f'{name}: its seal does not say its last record')
    return count, away


class MountLog:
    """The mount log with the job (user 15-10: "quiero ver el log de
    montajes con el job name, job id"): each MNTS of a unit, joined with
    the first audit record of that mount on that unit.  The record's mgen
    (DEVSMGEN) tells one mount from the next: a START with a new mgen takes
    the oldest MNTS of its volume on its unit still without one, so a job
    that mounts the same tape again (SOAK's W, then C) gets a second line
    and a late record still finds its own mount.  Log only: the journal
    keeps the records themselves."""

    def __init__(self, depth=32):
        # D13: as many mounts a unit as the ring holds (32 slots); with the
        # audit minutes late, 4 lost 981 lines in campaign SU.
        self.lock = threading.Lock()
        self.depth = depth
        self.units = {}

    def mounted(self, device, mount, volume, mode, system=None):
        """Design 91a: system, the system of the unit (two systems' 0D00
        are two units)."""
        with self.lock:
            self.units.setdefault(_unit(system, f'{device:04X}'),
                                  collections.deque(maxlen=self.depth)).append(
                dict(mount=mount, volume=volume, mode=mode, mgen=None, jobid=None))

    def audited(self, entry):
        """The ETP2 MOUNT line this record completes, or None."""
        if entry.get('event') != 'START' or not entry.get('jobid'):
            return None
        with self.lock:
            history = self.units.get(_unit(entry.get('system'), entry['device']), ())
            mount = next((m for m in history if m['mgen'] == entry['mgen']
                          and m['volume'] == entry['volume']), None)
            if mount is not None:
                if mount['jobid'] == entry['jobid']:
                    return None                 # a later file of a mount logged
            else:
                mount = next((m for m in history if m['mgen'] is None
                              and m['volume'] == entry['volume']), None)
                if mount is None:
                    return None
                mount['mgen'] = entry['mgen']
            mount['jobid'] = entry['jobid']
            return ('ETP2 MOUNT ' + ' '.join(
                [f"device={entry['device']}", f"mount={mount['mount']}",
                 f"volume={mount['volume']}", f"mode={mount['mode']}",
                 # mode: how the tape is mounted (always W, as a library
                 # mounts it); open: what the job's OPEN asked (user 15-10).
                 f"open={entry['open']}"] +
                [f'{key}={"-" if entry[key] is None else entry[key]}'
                 for key in ('job', 'jobid', 'user', 'step', 'procstep', 'dsn', 'file', 'mgen')] +
                ([f"system={entry['system']}"] if entry.get('system') is not None else [])))


def _key(system, epoch, device):
    """The dedupe key of a record: (epoch, unit), and design 91a's
    (system, epoch, unit) when it names its system."""
    return (epoch, device) if system is None else (system, epoch, device)


class AuditJournal:
    def __init__(self, directory, clock=time.time):
        self.folder = state_dir(directory) / 'audit'
        self.clock = clock
        self.lock = threading.Lock()
        self.orders = Bounded(f'audit journal {self.folder}')      # D208
        self.previous, self.count = '0' * 64, 0
        self.high = {}              # (epoch, unit) -> last sequence number stored
        self.note = None            # why the next write starts a new segment
        self.mounts = MountLog()    # the MNTS the server saw, for ETP2 MOUNT
        self.failed = None
        self.again = False          # the failure may have passed: _ready() looks
        self.unasked = False        # it was at the start, and no write has looked since
        self.on_gap = None          # design 175: told each GAP that is stored; it never raises
        self.on_record = None       # design 190: and this one each other record; nor does it
        # Of the events() that failed last: {the hash of each line: how many of
        # them are in the file if it is}, and how many _recover() found there.
        self.tried, self.there = {}, 0
        try:
            self._recover()
        except (OSError, journals.Damaged) as exc:
            if isinstance(exc, OSError) and not reading.passing(exc, self.folder):
                raise
            self.failed, self.again = f'it could not be read at the start: {exc}', True
            self.unasked = True
            logging.error('ETP2 audit journal %s: %s', self.folder, self.failed)

    def _ready(self):
        """Before a write, under self.lock: OSError after one that failed.
        But an append on NFS 4 also fails, once, when a silence of the NAS
        took its lock (D223): what the file has now says how to go on."""
        self.unasked = False
        if self.again:
            try:
                self._recover()
            except journals.Damaged as exc:
                raise OSError(f'Audit journal: {exc}') from exc
            self.failed, self.again = None, False
        if self.failed:
            raise OSError(f'Audit journal write failed earlier: {self.failed}')

    def _recover(self):
        files = _files(self.folder)
        for index, path in enumerate(reversed(files)):
            with reading.open_read(path) as stream:
                size = stream.seek(0, os.SEEK_END)
                stream.seek(max(0, size - TAIL))
                data = stream.read()
            lines = data.split(b'\n')
            if size > TAIL:
                lines = lines[1:]                  # the first is a part of a line
            if index == 0 and lines and lines[-1]:
                self.note = f'torn tail in {path.name}'
            found = False
            for line in lines[:-1]:
                try:
                    record, digest = _parse(line + b'\n')
                except ValueError:
                    if index == 0:
                        self.note = f'damaged line in {path.name}'
                    continue
                found = True
                self.previous, self.count = digest, record['n']
                self.there = max(self.there, self.tried.get(digest, 0))
                if 'seq' in record and 'epoch' in record:
                    key = _key(record.get('system'), record['epoch'], record['device'])
                    last = record['seq'] + max(record.get('lost', 1), 1) - 1
                    self.high[key] = max(self.high.get(key, 0), last)
            if found:
                return
        for source in reversed(archive.sources(self.folder, JOURNAL, strict=True)):
            seal = getattr(source, 'seal', None)        # no file has a line: the last seal
            if seal and seal['last']:
                self.previous, self.count = seal['last']['sha256'], seal['last']['n']
                return

    def _write(self, entries, now, high):
        """Chain, write and fsync `entries` (under self.lock)."""
        previous, count, wire = self.previous, self.count, b''
        for entry in entries:
            count += 1
            entry.update(n=count, previous=previous)
            previous = hashlib.sha256(canonical(entry)).hexdigest()
            wire += canonical(dict(record=entry, sha256=previous)) + b'\n'
        path = self._target(now)
        try:
            fence.make_dir(self.folder, parents=True, exist_ok=True)
            fence.append_record(path, wire, short='Short audit write')
        except OSError as exc:
            self.failed = f'{path.name}: {exc}'
            self.again = not isinstance(exc, fence.Fenced) and fence.locks_files(self.folder)
            raise
        self.previous, self.count, self.high, self.note = previous, count, high, None

    def event(self, kind, **fields):
        """Design 91a: one event of the server itself (no ring record: no
        seq, no epoch), e.g. a mount refused because its volume is another
        system's: {"event": kind, fields..., "received"}, chained and
        fsynced like the records.  Never raises: the tape service does not
        depend on it (a failure is logged)."""
        return self.events(kind, (fields,), once=True)

    def events(self, kind, many, once=False):
        """Design 190: several events of a kind in one write, as event().  A
        write that fails may have left them in the file, all or some: who
        gives the same ones again, after a False, does not have them twice
        (once: nobody will)."""
        try:
            with self.lock:
                self._ready()
                now, there = self.clock(), 0 if once else self.there
                received = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime(
                    '%Y-%m-%dT%H:%M:%S.%fZ')
                entries = [dict(fields, event=kind, received=received) for fields in many[there:]]
                if entries:
                    note = ([dict(event='JOURNAL', note=self.note, received=received)]
                            if self.note else [])
                    try:
                        self._write(note + entries, now, dict(self.high))
                    except OSError:
                        if not once:
                            self.tried = {hashlib.sha256(canonical(entry)).hexdigest(): place
                                          for place, entry in enumerate(entries, there + 1)}
                        raise
                if not once:
                    self.tried, self.there = {}, 0
        except Exception as exc:
            logging.error('ETP2 audit event %s not saved: %s', kind, exc)
            return False
        for fields in many:
            logging.info('ETP2 AUDT event=%s %s', kind,
                         ' '.join(f'{k}={"-" if v is None else v}' for k, v in fields.items()))
        return True

    def _target(self, now):
        month = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime('%Y%m')
        files = _files(self.folder)
        same = [p for p in files if NAME.fullmatch(p.name).group(1) == month]
        # The last of all was never archived; an earlier one, of a clock put back, may be.
        if same and not self.note and (same[-1] is files[-1]
                                       or not archive.sealed(self.folder, same[-1].name)):
            return same[-1]
        k = int(NAME.fullmatch(same[-1].name).group(2) or 0) + 1 if same else 0
        while True:
            name = f'etape-audit-{month}{f".{k}" if k else ""}.jsonl'
            if not archive.sealed(self.folder, name):   # a clock put back to an archived month
                return self.folder / name
            k += 1

    def known(self, epoch, record, system=None):
        """Whether `record` (one of an AUDT of ring `epoch`, of `system`) is
        already stored whole: record() would leave it out as sent again.
        It reads only (the remount loop guard's, per_drive_service), and
        without the lock: a write in a folder that does not answer keeps it,
        and who asks is the session of an AUDT, before the time that D208
        gives it.  A write changes `high` whole."""
        last = record['seq'] + max(record.get('lost', 1), 1) - 1
        return last <= self.high.get(_key(system, f'{epoch:016X}', record['device']), 0)

    def record(self, via, epoch, records, system=None):
        """Store the new ones of `records` (one AUDT frame) durably; the
        number of records answered (new and already stored).  Design 91a:
        system, the system of the session that sent them (None: a server
        that names no systems)."""
        with self.lock:
            self._ready()
            now = self.clock()
            received = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime(
                '%Y-%m-%dT%H:%M:%S.%fZ')
            epoch_text = f'{epoch:016X}'
            entries, high = [], dict(self.high)
            if self.note:
                entries.append(dict(event='JOURNAL', note=self.note, received=received))
            for record in records:
                if system is not None:
                    record = dict(record, system=system)
                key = _key(system, epoch_text, record['device'])
                last, seen = record['seq'] + max(record.get('lost', 1), 1) - 1, high.get(key, 0)
                if last <= seen:
                    logging.debug('ETP2 AUDT duplicate device=%s seq=%d', record['device'],
                                  record['seq'])
                    continue
                if record['seq'] <= seen:
                    # A gap sent again, longer (its answer was lost): its new part.
                    record = dict(record, seq=seen + 1, lost=last - seen)
                elif seen and record['seq'] > seen + 1:
                    # Numbers the STC skipped without a gap: say so.
                    gap = dict(device=record['device'], seq=seen + 1, event='GAP',
                               lost=record['seq'] - seen - 1, note='missing',
                               time=None, epoch=epoch_text, via=_via(via),
                               received=received)
                    if system is not None:
                        gap['system'] = system
                    entries.append(gap)
                high[key] = last
                entries.append(dict(record, epoch=epoch_text, via=_via(via), received=received))
            if not entries:
                return len(records)
            self._write(entries, now, high)
        for entry in entries:
            if entry['event'] == 'JOURNAL':
                logging.warning('ETP2 AUDT journal %s', entry['note'])
            else:
                logging.info('%s', log_line(entry))
                if entry['event'] == 'GAP' and self.on_gap is not None:
                    self.on_gap(entry)
                elif self.on_record is not None:
                    self.on_record(entry)
                line = self.mounts.audited(entry)
                if line:
                    logging.info('%s', line)
        return len(records)


def entries(directory, missing=None):
    """Every journal record in order (no check: verify() does that).  missing:
    a set that gets the months that were archived and are not here, or cannot be
    read; without it, one that cannot be read is an error (journals.Damaged)."""
    for source in archive.sources(state_dir(directory) / 'audit', JOURNAL):
        month = source.key[0]
        if source.window is None:
            if missing is not None:
                missing.add(month)
            continue
        try:
            for line in journals.lines(source):
                try:
                    yield _parse(line)[0]
                except ValueError:
                    continue
        except journals.Damaged:
            if missing is None:
                raise
            missing.add(month)


def mounts(directory, missing=None):
    """The mounts of the journal: per unit, a run of records with the same
    ring epoch, mgen and volume.  missing: as of entries()."""
    out, current = [], {}
    for record in entries(directory, missing):
        if record.get('event') not in ('START', 'END'):
            continue
        key = (record['epoch'], record['mgen'], record['volume'])
        unit = (record.get('system'), record['device'])         # design 91a
        group = current.get(unit)
        if group is None or group['key'] != key:
            group = dict(key=key, device=record['device'], volume=record['volume'],
                         mgen=record['mgen'], jobs=[], jobids=[], users=[], steps=[], opens=[],
                         files=0, first=record['time'], last=record['time'], result='OPEN')
            if record.get('system') is not None:
                group['system'] = record['system']
            current[unit] = group
            out.append(group)
        for name, value in (('jobs', record['job']), ('jobids', record['jobid']),
                            ('users', record['user']), ('opens', record['open'])):
            if value and value not in group[name]:
                group[name].append(value)
        step = record['step'] if not record['procstep'] else f"{record['step']}.{record['procstep']}"
        if step and step not in group['steps']:
            group['steps'].append(step)
        group['last'] = record['time']
        if record['event'] == 'START':
            group['files'] += 1
            group['result'] = 'OPEN'
        else:
            group['result'] = record['result']
    return out


def mount_line(group):
    return ('MOUNT ' + ' '.join([
        f"device={group['device']}", f"volume={group['volume']}", f"mgen={group['mgen']}",
        f"job={','.join(group['jobs']) or '-'}", f"jobid={','.join(group['jobids']) or '-'}",
        f"user={','.join(group['users']) or '-'}", f"steps={','.join(group['steps']) or '-'}",
        f"open={','.join(group['opens']) or '-'}", f"files={group['files']}",
        f"first={group['first']}", f"last={group['last']}",
        f"result={group['result']}"] +
        ([f"system={group['system']}"] if group.get('system') is not None else [])))


def main(argv=None):
    """verify DIR: check the chain; show [--job J] [--volume V] DIR: the
    records, as the server logs them; mounts [--job J] [--volume V] DIR:
    one line per mount.  DIR is the tape folder.  It ends with 1 when the chain
    is broken, or when it could not look at a month or at DIR, which it says;
    and with 2 when DIR has no journal: a chain of nothing is not a good one."""
    import argparse
    import sys
    parser = argparse.ArgumentParser(prog='per_drive_audit')
    parser.add_argument('action', choices=('verify', 'show', 'mounts'))
    parser.add_argument('--job')
    parser.add_argument('--volume')
    parser.add_argument('directory')
    args = parser.parse_args(argv)
    try:
        there = reading.present(state_dir(args.directory) / 'audit')
    except OSError as exc:
        print(f'{args.directory} could not be looked at: {exc}', file=sys.stderr)
        return 1
    if not there:
        print(f'{args.directory} has no audit journal: give the tape folder of the first library',
              file=sys.stderr)
        return 2
    if args.action == 'verify':
        try:
            count, away = checked(args.directory)
            print(f'{count} records, chain OK' + (
                f'; {sum(away.values())} of them by the seals of months that are not here: '
                f'{", ".join(sorted(away))}' if away else ''))
            return 0
        except ValueError as exc:
            print(f'BROKEN: {exc}')
            return 1
    missing = set()

    def ended():
        if not missing:
            return 0
        print(f'These months were archived and are not here, or cannot be read, and were not '
              f'looked at: {", ".join(sorted(missing))}', file=sys.stderr)
        return 1
    if args.action == 'mounts':
        for group in mounts(args.directory, missing):
            if args.job and args.job not in group['jobs']:
                continue
            if args.volume and args.volume != group['volume']:
                continue
            print(mount_line(group))
        return ended()
    for record in entries(args.directory, missing):
        if 'seq' not in record:
            continue
        if args.job and record.get('job') != args.job:
            continue
        if args.volume and record.get('volume') != args.volume:
            continue
        print(log_line(record))
    return ended()


if __name__ == '__main__':
    raise SystemExit(main())
