"""Design 188: what the quarantine of a library holds, and until when.

A reclaim, a return to scratch, a replacement, an order back to the last
committed file, a release and a restore leave what the volume was in
quarantine/<stamp>-<VOLSER>[-<kind>]/, and only the purge of the maintenance
(per_drive_scratchsync.purge_quarantine) ever deletes it.  Nobody could see
what was there, until when, nor how much of the disk it took, and an image
that had gone to it by mistake could only be taken back by hand.

One rule, Terms, says when each folder leaves, for who shows it and for who
deletes it: what the operator is told is what is done.

  replacement, reclaim, return   quarantine_days from its stamp
  -rollback, -restored           from the end of its order, and never while
                                 that has not ended
  -release                       from its stamp or, if that is later, from
                                 the first pass that counts them: until
                                 design 188 nothing deleted these folders,
                                 and those of years would go before anybody
                                 had been told

Without quarantine_days nothing leaves.  A folder whose image an order is
putting back (per_drive_restore) stays until that ends.  An answer that
cannot be read (a journal, the state file) keeps the folder.

The purge and a restore take the same folder by turns (gate()).  Monitor
measures the folders of each library now and then, for the metrics: a page of
metrics never waits for a disk.
"""
from functools import partial
import io
import json
import logging
import os
from pathlib import Path
import threading
import time

import per_drive_fence as fence
import per_drive_reading as reading
import per_drive_rollback as rollback
from per_drive_layout import ledger_path, state_path
from per_drive_look import Look
from per_drive_release import RELEASED
from per_drive_replacement import QUARANTINE, RESTORED, whole_lines
from per_drive_times import QUARANTINED, epoch, folder_epoch, utc_stamp

STATE = '.etape-quarantine.json'
SCRATCH, RELEASE, RESTORE = '-scratch', '-release', '-restored'
# What put a folder there, by the end of its name.
EVENTS = {None: 'replacement', SCRATCH: 'scratch', rollback.SUFFIX: 'rollback',
          RELEASE: 'release', RESTORE: 'restore'}
PURGEABLE = frozenset(EVENTS)
# Why a folder has no date to leave.
OFF, ORDER, UNREAD, UNCOUNTED, OTHER = 'OFF', 'ORDER', 'UNREAD', 'UNCOUNTED', 'OTHER'
LABELS = 4096                   # bytes that hold the first labels of any image
INTERVAL = 600.0                # seconds between two measures
FRESH = 5 * 10 ** 9             # nanoseconds: what a folder may take to tell its time


class _Kept:
    """What this process knows of the quarantine of one library."""

    def __init__(self):
        self.lock = threading.RLock()
        self.shapes = {}                # folder: (its time, what it holds)
        self.unread = set()             # the folders whose image could not be read, and it was said
        self.purge = None               # the last pass that deleted, or tried


_ALL = {}


def _of(directory):
    return _ALL.setdefault(os.path.abspath(directory), _Kept())


def gate(directory):
    """The turn of who takes a folder of quarantine: the purge, folder by
    folder, or a restore."""
    return _of(directory).lock


# -- the orders that a folder waits for -----------------------------------------------

def restores(directory, records=None):
    """The orders of per_drive_restore that have not ended: {volume: the line
    that opened it}.  OSError: not known."""
    if records is None:
        path = state_path(directory, RESTORED)
        try:
            records = whole_lines(reading.read_bytes(path), path)
        except FileNotFoundError:
            return {}
    out = {}
    for record in records:
        if record['event'] == 'open':
            out[record['volume']] = record
        elif out.get(record['volume'], {}).get('id') == record['id']:
            del out[record['volume']]
    return out


def _releases(directory):
    """The volumes whose last release began and did not end."""
    path = state_path(directory, RELEASED)
    try:
        records = whole_lines(reading.read_bytes(path), path)
    except FileNotFoundError:
        return frozenset()
    last = {r['volume']: r for r in records if isinstance(r.get('volume'), str)}
    return frozenset(volume for volume, r in last.items() if r.get('begun'))


def _restored(directory):
    """{folder: when the restore that filled it ended, or None: it has not}."""
    path = state_path(directory, RESTORED)
    try:
        records = whole_lines(reading.read_bytes(path), path)
    except FileNotFoundError:
        return {}
    out = {r['aside']: epoch(r.get('t')) for r in records
           if r['event'] == 'done' and isinstance(r.get('aside'), str)}
    for order in restores(directory, records).values():
        out.update({order[key]: None for key in ('folder', 'aside')
                    if isinstance(order.get(key), str)})
    return out


# -- since when the released ones are counted -------------------------------------------

def counted_since(directory):
    """The first pass that counted the days of the -release folders, or None:
    none has, or it is not known (they are counted again from the next)."""
    try:
        state = json.loads(reading.read_bytes(state_path(directory, STATE)))
    except FileNotFoundError:
        return None
    except ValueError:
        return None
    return epoch(state.get('release_since')) if isinstance(state, dict) else None


def count_from(directory, now):
    """The purge's: the instant from which they are counted, noted the first
    time."""
    since = counted_since(directory)
    if since is None:
        since, path = float(int(now)), state_path(directory, STATE)
        fence.make_dir(path.parent, exist_ok=True)
        fence.write_atomic(path, json.dumps(
            {'release_since': utc_stamp(since)}).encode('ascii') + b'\n')
    return since


class Terms:
    """When each folder leaves (the module's doc), by the journals of now."""

    def __init__(self, directory, days, counted=None):
        """counted: count_from()'s, for who deletes; else it is read."""
        self.days = days
        self.unread = []                # the journals that could not be read
        self.rollbacks = self._asked(rollback.JOURNAL, lambda: rollback.folders(directory))
        self.restores = self._asked(RESTORED, lambda: _restored(directory))
        self.releasing = self._asked(RELEASED, lambda: _releases(directory))
        self.counted = counted if counted is not None else self._asked(
            STATE, lambda: counted_since(directory))

    def _asked(self, name, read):
        try:
            return read()
        except OSError as exc:
            self.unread.append((name, exc))
            return None

    def leaves(self, name):
        """(the instant, None), or (None, why it has none)."""
        match = QUARANTINED.fullmatch(name)
        if match is None or match.group(3) not in PURGEABLE:
            return None, OTHER
        kind, put = match.group(3), folder_epoch(name)
        if self.restores is None:
            return None, UNREAD
        if name in self.restores and self.restores[name] is None:
            return None, ORDER
        if kind == rollback.SUFFIX:
            if self.rollbacks is None:
                return None, UNREAD
            ended = self.rollbacks.get(name, put)
            if name in self.rollbacks and ended is None:
                return None, ORDER
            put = None if put is None or ended is None else max(put, ended)
        elif kind == RESTORE and put is not None:
            put = max(put, self.restores.get(name) or put)
        elif kind == RELEASE:
            if self.releasing is None:
                return None, UNREAD
            if match.group(2) in self.releasing:
                return None, ORDER
        if put is None:
            return None, UNREAD
        if self.days is None:
            return None, OFF
        if kind == RELEASE:
            if self.counted is None:
                return None, UNCOUNTED
            put = max(put, self.counted)
        return put + self.days * 86400, None


def purged(directory, days, now, done, failed):
    """The purge's word on its last pass, for who asks (last_purge())."""
    _of(directory).purge = {
        'at': utc_stamp(now), 'days': days, 'folders': len(done),
        'bytes': sum(sum(r['files'].values()) for r in done),
        'failed': [{'folder': name, 'reason': why} for name, why in sorted(failed.items())]}


def last_purge(directory):
    """The last pass of this server, or None: none yet."""
    return _of(directory).purge


# -- what is there -------------------------------------------------------------------

def first_dataset(path, volume):
    """The name in the first HDR1 of an image: the last 17 characters of the
    name of its first data set; None when it has none."""
    from per_drive_scratchsync import label_texts               # it imports this module
    with reading.open_read(path) as stream:
        labels = label_texts(io.BytesIO(stream.read(LABELS)), volume)
    text = next((one for one in labels or () if one.startswith('HDR1')), '')
    name = text[4:21].strip(' \0')
    return name if name and name.isprintable() and set(name) != {'0'} else None


def _shape(folder, volume):
    """What a folder holds: files, bytes, image (whether VOLSER.aws is in it)
    and dataset; unread: why this one cannot be known now, or None."""
    files, image = {}, False
    for entry in reading.entries(folder):
        found = entry.stat(follow_symlinks=False)
        files[entry.name] = found.st_size
        image = image or entry.name == f'{volume}.aws'
    dataset = unread = None
    if image:
        try:
            dataset = first_dataset(folder / f'{volume}.aws', volume)
        except (OSError, ValueError) as exc:
            unread = str(exc)
    return {'files': len(files), 'bytes': sum(files.values()), 'image': image,
            'ledger': ledger_path(folder, volume).name in files, 'dataset': dataset,
            'unread': unread}


def folders(directory, volume=None):
    """[(name, volume, kind, what _shape() says)] of the folders of quarantine
    that the server made (of one volume, or of all), by name.  What a folder
    holds changes only with the folder's own time: what was read of it is
    kept.  An image that cannot be read hides neither its folder nor the
    others.  OSError: not known."""
    root, kept = Path(directory) / QUARANTINE, _of(directory)
    out, shapes = [], {}
    for entry in sorted(reading.entries(root), key=lambda e: e.name):
        match = QUARANTINED.fullmatch(entry.name)
        if (match is None or volume not in (None, match.group(2))
                or not entry.is_dir(follow_symlinks=False)):
            continue
        # Of the folder, not of its entry: Windows gives the entry an old time.
        found = reading.stat(root / entry.name)
        if found is None:
            continue                            # purged meanwhile
        mark, before = found.st_mtime_ns, kept.shapes.get(entry.name)
        if before is None or before[0] != mark:
            try:
                before = mark, _shape(root / entry.name, match.group(2))
            except (FileNotFoundError, ValueError):
                continue
        unread = before[1]['unread']
        if unread is not None and entry.name not in kept.unread:
            logging.warning('ETAPE quarantine: the labels of %s cannot be read now: %s', entry.name,
                            unread)
        (kept.unread.discard if unread is None else kept.unread.add)(entry.name)
        # Else it may change within the same instant, or answer the next time.
        if unread is None and time.time_ns() - mark > FRESH:
            shapes[entry.name] = before
        out.append((entry.name, match.group(2), match.group(3), before[1]))
    if volume is None:
        kept.shapes = shapes                    # those that went are forgotten
    else:
        kept.shapes.update(shapes)
    return out


def listing(directory, days, volume=None):
    """The folders of quarantine, the last that came first: {folder, volume,
    event, at, files, bytes, dataset, delete_at, stays (why it has no date, or
    null), image}; and what they take.  volume: only its own."""
    terms, rows = Terms(directory, days), []
    for name, whose, kind, shape in folders(directory, volume):
        leaves, why = terms.leaves(name)
        put = folder_epoch(name)
        rows.append({'folder': name, 'volume': whose, 'event': EVENTS.get(kind, 'other'),
                     'at': None if put is None else utc_stamp(put), 'files': shape['files'],
                     'bytes': shape['bytes'], 'image': shape['image'],
                     'dataset': shape['dataset'],
                     'delete_at': None if leaves is None else utc_stamp(leaves), 'stays': why})
    rows.sort(key=lambda row: (folder_epoch(row['folder']) or 0.0, row['folder']), reverse=True)
    return {'folders': rows, 'count': len(rows), 'bytes': sum(row['bytes'] for row in rows),
            'last_purge': last_purge(directory)}


class QuarantineMonitor:
    """What the quarantine of each library takes, measured every INTERVAL
    seconds, each library in a thread of its own (per_drive_look): one whose
    folder does not answer keeps what it said, with its age.  pairs(): the
    (configuration, store) of the libraries of now."""

    def __init__(self, pairs, interval=INTERVAL, clock=time.time):
        self.pairs, self.interval, self.clock = pairs, interval, clock
        self._looks, self._said = {}, {}
        self._stop, self._thread = threading.Event(), None

    def _read(self, name, directory):
        found = folders(directory)
        self._said[name] = {'folders': len(found), 'bytes': sum(f[3]['bytes'] for f in found),
                            'checked': self.clock()}

    def check(self):
        """Every library is asked; the answers of a slow one come later."""
        asked = []
        for config, _ in self.pairs():
            look = self._looks.get(config.name)
            if look is None:
                name = config.name
                look = self._looks[name] = Look(
                    f'quarantine-{name}', partial(self._read, name, config.tape_directory),
                    partial(logging.warning, 'ETAPE quarantine of library %s not measured now: %s',
                            name))
            asked.append(look.ask())
        for answer in asked:
            answer()

    def reading(self, name):
        """{folders, bytes, checked} of a library, or None: not measured yet."""
        return self._said.get(name)

    def start(self):
        self._thread = threading.Thread(target=self._run, name='etape-quarantine', daemon=True)
        self._thread.start()
        return self

    def _run(self):
        while True:
            try:
                self.check()
            except Exception:
                logging.exception('ETAPE quarantine check failed')
            if self._stop.wait(self.interval):
                return

    def close(self, timeout=5.0):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
