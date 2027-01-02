"""Design 146.6 and 146.15: what a library's folder says of all its volumes,
in one pass.

The tier's planner looks at every volume every few minutes and the API asks
where each one is (Inventory).  A pass lists the tape folder and etape-state
once each: the images that are there, and the time and the size of every
ledger and every cloud state.  A ledger or a state is read again only when
its own have changed, so a pass over thousands of closed volumes reads none
of them.  A Library adds what the running server knows of its volumes: which
are mounted, retained or scratch, and when each was used.

What a row says may be a moment old: whoever writes, removes or answers for
a volume reads its ledger and its state again (per_drive_tiercopy, _tierevict,
_tierrecall).
"""
from collections import namedtuple
from contextlib import contextmanager
import json
import logging
import os
from pathlib import Path
import re
import threading
import time

import per_drive_cloudstate as cloudstate
import per_drive_reading as reading
import tape_init
from per_drive_cloudstate import BOTH, CLOUD, DISK, MISSING
from per_drive_durability import Ledger, RecoveryRequired
from per_drive_layout import ledger_path, state_dir, state_path
from per_drive_scratchsync import SCRATCH
from per_drive_times import QUARANTINED, by_age, epoch

# present: VOLSER.aws is there; order: a file of an order cut half way is;
# ledger, state: (mtime_ns, size) of each, or None; indexed: when its index
# was last written (seconds), or None.
Row = namedtuple('Row', 'volume present order ledger state indexed')
# The size of one that is there and gives an error: it is read each time that
# somebody asks for it, and who does gets that error.
UNSEEN = -1

POLL = 0.5                      # seconds between two looks at who has the lock
AHEAD = 3600                    # seconds of difference between two good clocks, at most
_FOLD = re.IGNORECASE if os.name == 'nt' else 0      # as Path.exists() there
_IMAGE = re.compile(r'([A-Z0-9]{6})\.aws', _FOLD)
_ORDER = re.compile(r'\.([A-Z0-9]{6})\.(?:' + '|'.join(cloudstate.ORDERS) + ')', _FOLD)
_STATE = re.compile(r'\.([A-Z0-9]{6})\.etape-(ledger|cloud|index)', _FOLD)


def _names(directory):
    """D242: a file server that is not reached is an OSError, not a library
    without tapes."""
    return reading.entries(directory)


def _key(path):
    found = reading.stat(path)
    return None if found is None else (found.st_mtime_ns, found.st_size)


def _seconds(key):
    """The time of a file, of its key; 0.0: there is no file."""
    return 0.0 if key is None else key[0] / 1e9


def closed(latest, volume):
    """Whether a ledger's last record is a closed volume's, of its image."""
    return (latest is not None and latest['state'] == 'CLEAN'
            and latest['image']['name'] == f'{volume}.aws')


def not_closed(row, latest):
    """Why closed() says no, for the operator."""
    if row.ledger is None:
        return f'{row.volume} HAS NO LEDGER YET: NO JOB HAS USED IT'
    return (f'{row.volume} IS NOT CLOSED: ITS LEDGER IS '
            + ('NOT VALID' if latest is None else latest['state']))


class NoAnswer(OSError):
    """The folder has stopped answering: nobody else waits for it."""


class Inventory:
    """The rows of one library, for any number of threads: one looks at the
    folder at a time (`lock`), and it takes no other lock but the state
    file's.  beat(): called as a look goes on, also by who waits for it;
    silent(): whether the folder has stopped answering (the tier's, which
    knows what its threads wait for).  Then scan() and look() raise NoAnswer,
    and what the files say is what was read before, or not known."""

    def __init__(self, directory, beat=lambda: None, silent=lambda: False):
        self.directory = Path(directory)
        self.beat, self.silent = beat, silent
        self.lock = threading.RLock()
        self.leaving = {}           # volume: its image, with the name of an eviction
        self._rows = {}
        self._ledgers = {}          # volume: (key, its last record or None)
        self._states = {}           # volume: (key, its state or None)
        self._blank = {}            # volume: (key, bool)
        self._signs = 0             # of life of who has the lock
        self._unseen = set()        # the files that gave an error to the last scan
        self._stated = False        # etape-state has been there

    def _is_there(self):
        """OSError when etape-state has been there and is not: a mount point
        without its disk is a folder too, and an empty one."""
        state = state_dir(self.directory)
        if self._stated:
            reading.absent(state, state)
        else:
            self._stated = reading.present(state)

    def _alive(self):
        """The one that has the lock goes on."""
        self._signs += 1
        self.beat()

    @contextmanager
    def _turn(self, patience=None):
        """The lock, or NoAnswer: also after `patience` seconds.  Who waits for
        it is as alive as who has it: that one may have thousands of files to
        look at, or be in a folder that hangs."""
        self.beat()
        limit = None if patience is None else time.monotonic() + patience
        signs = self._signs
        while not self.lock.acquire(timeout=POLL):
            if signs != self._signs:
                signs = self._signs
                self.beat()
            if self.silent() or limit is not None and time.monotonic() >= limit:
                raise NoAnswer(f'{self.directory} does not answer')
        try:
            self.beat()
            if self.silent():
                raise NoAnswer(f'{self.directory} does not answer')
            yield
        finally:
            self.lock.release()

    def scan(self, volumes=None, patience=None):
        """{volume: Row} of the volumes of the library (None: those that have
        a file), looked at now.  A file that gives an error is its volume's;
        OSError when the folder does, or every one of them."""
        with self._turn(patience):
            self._is_there()
            present, orders, leaving = set(), set(), {}
            found, unseen = {'ledger': {}, 'cloud': {}, 'index': {}}, {}
            for entry in _names(self.directory):
                self._alive()
                if match := _IMAGE.fullmatch(entry.name):
                    present.add(match.group(1).upper())
                elif match := _ORDER.fullmatch(entry.name):
                    orders.add(match.group(1).upper())
                elif ((match := cloudstate._LEFTOVER.fullmatch(entry.name))
                      and match.group(2) == 'evict'):
                    leaving[match.group(1)] = entry.name
            state = state_dir(self.directory)
            for entry in _names(state):
                self._alive()
                if match := _STATE.fullmatch(entry.name):
                    volume, kind = match.group(1).upper(), match.group(2).lower()
                    try:
                        at = entry.stat()
                    except OSError as exc:
                        if isinstance(exc, FileNotFoundError) and reading.absent(
                                state / entry.name):
                            continue                # it was removed after it was listed
                        unseen[entry.name] = volume, exc
                        found[kind][volume] = self._last_seen(volume, kind)
                        continue
                    found[kind][volume] = at.st_mtime_ns, at.st_size
            ledgers, states, indexes = found['ledger'], found['cloud'], found['index']
            if unseen and len(unseen) == sum(map(len, found.values())):
                raise next(exc for _, exc in unseen.values())
            for name, (volume, exc) in unseen.items():
                if name not in self._unseen:
                    logging.error('ETAPE cloud: %s not looked at: %s: %s', volume, name, exc)
            self._unseen = set(unseen)
            if volumes is None:
                volumes = present | set(ledgers) | set(states)
            self._rows = {
                volume: Row(volume, volume in present, volume in orders, ledgers.get(volume),
                            states.get(volume),
                            _seconds(indexes[volume]) if indexes.get(volume) else None)
                for volume in volumes}
            self.leaving = {volume: name for volume, name in leaving.items()
                            if volume in self._rows}
            for kept in (self._ledgers, self._states, self._blank):
                for volume in set(kept) - set(self._rows):
                    del kept[volume]
            return dict(self._rows)

    def _last_seen(self, volume, kind):
        """The key of a file that gives an error, with the time that was last
        known of it, or that of now: it stays the same while it does."""
        row = self._rows.get(volume)
        if kind == 'index':
            return (int(row.indexed * 1e9), UNSEEN) if row and row.indexed else None
        before = row and (row.ledger if kind == 'ledger' else row.state)
        return before[0] if before else time.time_ns(), UNSEEN

    def rows(self):
        """Those of the last pass, and of the looks since: a look in course
        is not waited for."""
        return dict(self._rows)

    def row(self, volume):
        return self._rows.get(volume)

    def look(self, volume):
        """One volume's Row, looked at now; OSError when that is not known."""
        with self._turn():
            self._is_there()
            indexed = _key(state_path(self.directory, f'.{volume}.etape-index'))
            row = Row(volume, not reading.absent(self.directory / f'{volume}.aws'),
                      cloudstate.pending_order(self.directory, volume),
                      _key(ledger_path(self.directory, volume)),
                      _key(cloudstate.path(self.directory, volume)),
                      None if indexed is None else indexed[0] / 1e9)
            self._rows[volume] = row
            return row

    # -- what the files say, read once for each content

    def _kept(self, kept, volume, key, read):
        def good():
            found = kept.get(volume)
            return found if found and found[0] == key and key[1] != UNSEEN else None
        found = good()
        if found is None:
            with self._turn():
                found = good()
                if found is None:
                    found = kept[volume] = key, read()
        return found[1]

    def latest(self, row):
        """As ledger(); None too when it is not read now."""
        try:
            return self.ledger(row)
        except OSError:
            return None

    def ledger(self, row):
        """The last record of its ledger, or None: none, or rejected.  OSError
        when it is not read now, which is neither."""
        if row.ledger is None:
            return None

        def read():
            try:
                return Ledger(self.directory, row.volume).latest
            except RecoveryRequired:
                return None
        return self._kept(self._ledgers, row.volume, row.ledger, read)

    def state(self, row):
        """Its cloud state, or None: none, damaged, or not read now."""
        try:
            return self.state_read(row)
        except OSError:
            return None

    def state_read(self, row):
        """Its cloud state, or None: none, or damaged.  OSError when it is
        not read now, which is neither."""
        if row.state is None:
            return None
        return self._kept(self._states, row.volume, row.state,
                          lambda: cloudstate.read(self.directory, row.volume))

    def blank(self, row, latest):
        """Nothing was ever written on it: the image is the blank tape (or
        that is not known now)."""
        if latest['image']['size'] > len(tape_init.scratch_image(row.volume)):
            return False
        image = self.directory / f'{row.volume}.aws'
        try:
            return self._kept(self._blank, row.volume, row.ledger,
                              lambda: tape_init.is_scratch_image(image, row.volume))
        except OSError:
            return True

    # -- where it is

    def place(self, row, where=None):
        """cloudstate.place() of a row.  where: the (endpoint, bucket) that is
        configured; a copy in another one is not the current one of a volume
        that is on the disk, and it is of one that is only there."""
        state = self.state(row)
        copied = state is not None and state['copy'] is not None
        if row.present:
            latest = self.latest(row) if copied else None
            return BOTH if latest is not None and cloudstate.is_current(
                state, latest['image'], *(where or (None, None))) else DISK
        if not copied or row.order:
            return MISSING
        latest = self.latest(row)
        return CLOUD if closed(latest, row.volume) and cloudstate.is_current(
            state, latest['image']) else MISSING


def quarantine_of(root, volume, image):
    """The name of the folder of `root` that keeps what the volume was when
    this was its image, by the ledger in it; None: none, or not known."""
    try:
        folders = [folder for folder in Path(root).iterdir()
                   if (match := QUARANTINED.fullmatch(folder.name)) and match.group(2) == volume]
    except OSError:
        return None
    for folder in reversed(by_age(folders)):
        try:
            data = reading.read_bytes(folder / f'.{volume}.etape-ledger')
            last = data.rstrip(b'\n').rpartition(b'\n')
            kept = json.loads(last[2])['record']['image']
            if all(kept[name] == image[name] for name in cloudstate.IMAGE):
                return folder.name
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return None


class Library:
    """A library as the tier sees it.  entry(): its (configuration, store) of
    now: the API may give a library another configuration while it runs.
    clock(): the tier's.  The fields below `turns` change under its lock."""

    def __init__(self, name, entry, clock):
        self.name, self.entry, self.clock = name, entry, clock
        self.started = clock()
        self.directory = Path(self.store.directory)
        self.inventory = Inventory(self.directory)
        self.pass_at = self.use_at = 0.0        # when its folder, and its disk, are looked at
        self._lock = threading.Lock()
        self._used = {}             # volume: when its last session ended here
        self.draining = False       # by_use() is on its way down to stop_percent
        self.full_said = False      # and it said that nothing can leave
        self.saved = None           # what its library.json says
        self.turns = {}             # volume: its Turn: it has no current copy
        self.fresh = set()          # the volumes to look at again
        self.unsaved = {}           # volume: the last use that is not in its state
        self.stays = {}             # volume: its Stay: it could not leave the disk
        self.elsewhere = []         # the volumes that are only in another store
        self.scanned = None         # when its folder was last looked at whole
        self.errors = {}            # kind of work: the error it goes on giving
        self.failures, self.retry_at = 0, 0.0       # of its copies, in a row
        self.state = None
        self.judging = threading.Lock()     # a change of `state`, until it is said
        self.check, self.check_at = None, 0.0
        self.copied = False         # with no "cloud": something of it is in one
        self.device = None          # its file system (st_dev), when it was last asked
        self.look = None            # of per_drive_tierview: where its volumes are

    @property
    def config(self):
        return self.entry()[0]

    @property
    def store(self):
        return self.entry()[1]

    @property
    def cloud(self):
        """Its "cloud" configuration, or None."""
        return getattr(self.config, 'cloud', None)

    def scan(self, patience=None):
        return self.inventory.scan(self.store.policy.volumes, patience)

    # -- what the server knows

    def owned(self):
        """{volume: 'MOUNTED' or 'RETAINED'}."""
        monitor = getattr(self.store, 'retained_monitor', None)
        out = dict.fromkeys(monitor.volumes if monitor is not None else (), 'RETAINED')
        for volume, entry in self.store.catalog.snapshot().items():
            out[volume] = 'RETAINED' if entry['recovery_required'] else 'MOUNTED'
        return out

    def scratch(self):
        """The SCRATCH volumes, or None: this server does not know them now."""
        state = getattr(self.store, 'scratch', None)
        if state is None:
            return None
        return {volume for volume, entry in state.snapshot().items()
                if entry.get('status') == SCRATCH}

    # -- when a volume was used

    def note_use(self, volume, when):
        with self._lock:
            self._used[volume] = max(when, self._used.get(volume, 0))

    def _uses(self, row):
        """The times that this server's memory, the cloud state and the index
        file give of its last clean end or recall (seconds)."""
        state = self.inventory.state(row)
        with self._lock:
            known = [self._used.get(row.volume), row.indexed,
                     None if state is None else epoch(state['used_at'])]
        return [when for when in known if when is not None]

    def used_at(self, row):
        """The latest of them; without any, the time of its ledger.  One that
        is far ahead was written with a wrong clock and says nothing: the
        volume would wait for that day.  Without any at all, this start."""
        limit = self.clock() + AHEAD
        known = ([when for when in self._uses(row) if when <= limit]
                 or [when for when in [_seconds(row.ledger)] if when <= limit])
        return max(known, default=self.started)

    def touched_at(self, row):
        """No session of it ended after this: each one writes its ledger, and
        one that only read may have left no other mark when the server died.
        A time that is ahead counts: it may be the clock of the storage."""
        return max(*self._uses(row), _seconds(row.ledger), 0.0)
