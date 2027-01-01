"""The disk space of the libraries' folders: a warning per library and, only
where it is configured, no new scratch mounts of one whose disk is too full.

A tape image grows as z/OS writes it.  When the file system that holds a
library's folder is full, the next write of one of its units ends with an
error on z/OS (the job's write fails; the volume is kept as the recovery
leaves it).  The server warns before that: every interval_seconds (60 by
default) it reads the free space of the file system of each library's tape
folder (shutil.disk_usage), each folder in a thread of its own and with a
bounded wait (per_drive_look): one that does not answer stops no other (D256).

A library is "ok", "warning" (its used percent at or above warn_percent,
85 by default) or "critical" (at or above critical_percent, 95), with the
server's thresholds (the top-level "disk_space") or its own (its entry's
"disk_space"); "unknown" before the first reading and while its folder
cannot be read or does not answer, with "error"; silent() says for how long
it has not.  A library whose folder is missing since the start is not one of
them until it opens.  The used percent is what the server cannot write:
(total - free) / total, the space the system keeps for itself included.
A library goes back to a better state only HYSTERESIS (1) point under the
threshold, so a folder that hovers at one does not log a line a minute.

Design 180: with refuse_scratch_percent (absent: never), refusing() is true
from that used percent on, and the server answers a new scratch mount of that
library as one of a library that is missing: temporarily, so that RMM's volume
stays scratch.  A mount of a named tape and what is mounted are not asked.  It
is what the last reading said, also while the folder is not read: a mount asks
nothing to a folder.

Each change of state is one line in the log (the worse state when it is
entered, and the way back) and one JSON event on the standard output
("disk_space"); the management API shows the states (GET /api/v1/status,
"disk"; each library's "disk").  The ETP2 protocol does not change: this
reads, it never writes.
"""
from dataclasses import dataclass
import datetime
from functools import partial
import logging
import math
import os
import shutil
import threading
import time

from per_drive_look import Look

# The states, the worst last (the summary's is the worst of the libraries).
STATES = ('ok', 'unknown', 'warning', 'critical')
RANK = {'ok': 0, 'warning': 1, 'critical': 2}
HYSTERESIS = 1.0              # points under a threshold to leave its state
LIBRARY_KEYS = ('warn_percent', 'critical_percent', 'refuse_scratch_percent')
SERVER_KEYS = (*LIBRARY_KEYS, 'interval_seconds')
# What a folder that was not read says of its disk.
UNREAD = {'state': 'unknown', 'used_percent': None, 'free_bytes': None, 'total_bytes': None}
SILENT = 'its folder does not answer'
SLOW = 20                       # seconds without an answer: 'unknown', and asked again
disk_usage = shutil.disk_usage        # the cloud tier's look at the room (design 146.7)


@dataclass(frozen=True)
class DiskSpacePolicy:
    """The thresholds of a library, in used percent of its file system, and
    the seconds between two readings (the server's, one for all)."""
    warn_percent: float = 85.0
    critical_percent: float = 95.0
    interval_seconds: float = 60.0
    refuse_scratch_percent: float = None        # None: it never refuses


def _within(value, low, high):
    # An integer of any size is compared as it is: math.isfinite of one
    # past the floats is an OverflowError, not a ValueError (REV16, P3-4).
    if type(value) is int:
        return low <= value <= high
    return type(value) is float and math.isfinite(value) and low <= value <= high


def _percent(value):
    return _within(value, 1, 100)


def disk_space_policy(value, base=None, owner=''):
    """The "disk_space" of a configuration.  At the top (base None), the
    server's: {"warn_percent": 85, "critical_percent": 95,
    "interval_seconds": 60, "refuse_scratch_percent": null}, each key
    optional.  In a library's entry (base: the server's policy), its own
    percents, each optional (the others are the server's).  Absent or null:
    the defaults, or the server's.  A percent is 1 to 100, warn_percent not
    above the other two; refuse_scratch_percent may be null, which is off;
    interval_seconds is 5 to 3600.  ValueError, its text after owner
    ("Library LIB3490: "), on anything else."""
    start = base if base is not None else DiskSpacePolicy()
    if value is None:
        return start
    allowed = LIBRARY_KEYS if base is not None else SERVER_KEYS
    if not isinstance(value, dict) or not set(value) <= set(allowed):
        if isinstance(value, dict):
            from per_drive_config import key_problems
            problems = key_problems(value, (), allowed)
        else:
            problems = 'not a JSON object'
        hint = (' (interval_seconds is the server\'s: the top-level disk_space)'
                if base is not None and isinstance(value, dict) and 'interval_seconds' in value
                else '')
        raise ValueError(f'{owner}disk_space takes {", ".join(allowed)}, each optional: '
                         f'{problems}{hint}')
    for key in LIBRARY_KEYS:
        off = key == 'refuse_scratch_percent' and value.get(key) is None
        if key in value and not off and not _percent(value[key]):
            raise ValueError(f'{owner}Invalid disk_space {key}: a used percent, 1 to 100')
    interval = value.get('interval_seconds', start.interval_seconds)
    if not _within(interval, 5, 3600):
        raise ValueError(f'{owner}Invalid disk_space interval_seconds: 5 to 3600')
    warn = float(value.get('warn_percent', start.warn_percent))
    critical = float(value.get('critical_percent', start.critical_percent))
    if warn > critical:
        raise ValueError(f'{owner}disk_space warn_percent ({warn:g}) is above critical_percent '
                         f'({critical:g})')
    refuse = value.get('refuse_scratch_percent', start.refuse_scratch_percent)
    if refuse is not None and warn > refuse:        # nobody is refused without a warning
        raise ValueError(f'{owner}disk_space warn_percent ({warn:g}) is above '
                         f'refuse_scratch_percent ({refuse:g})')
    return DiskSpacePolicy(warn, critical, float(interval),
                           None if refuse is None else float(refuse))


def classify(used, policy, previous=None):
    """The state of a used percent: 'critical' at or above critical_percent,
    'warning' at or above warn_percent, else 'ok'.  From a worse previous
    state it goes back only at HYSTERESIS point or more under the
    threshold (94.0 leaves critical at 95, 94.1 does not)."""
    level = 2 if used >= policy.critical_percent else 1 if used >= policy.warn_percent else 0
    before = RANK.get(previous)
    if before is not None and level < before:
        held = (2 if used > policy.critical_percent - HYSTERESIS
                else 1 if used > policy.warn_percent - HYSTERESIS else 0)
        level = max(level, min(before, held))
    return ('ok', 'warning', 'critical')[level]


def device_of(directory):
    """The file system of a folder (st_dev), or None where the system does
    not give one (0): the cloud tier asks which libraries share one."""
    return os.stat(directory).st_dev or None


def size_text(count):
    """12.7 GIB (the log's style)."""
    value, unit = float(count), 'BYTES'
    for name in ('KIB', 'MIB', 'GIB', 'TIB', 'PIB'):
        if value < 1024:
            break
        value, unit = value / 1024, name
    return f'{int(value)} BYTES' if unit == 'BYTES' else f'{value:.1f} {unit}'


def _utc(seconds):
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).strftime(
        '%Y-%m-%dT%H:%M:%SZ')


class DiskSpaceMonitor:
    """The disk space of every library: libraries, [(name, folder,
    DiskSpacePolicy)] in the configuration's order; emit(event) gets each
    change of state.  usage and clock are shutil.disk_usage and time.time (a
    test gives its own)."""

    def __init__(self, libraries, emit=None, usage=shutil.disk_usage, clock=time.time):
        self.libraries = []
        self.emit = emit or (lambda event: None)
        self.usage, self.clock = usage, clock
        self._lock = threading.Lock()           # of who writes: no folder is read with it
        self._numbers = {}                      # library: its last state that was not unknown
        # An entry is replaced and never changed: who reads takes no lock.
        self._states = {}
        self._said = {}                         # library: the last state reported
        self._looks = {}
        self._pairs = None
        for library in libraries:
            self._add(*library)
        self.interval = (self.libraries[0][2].interval_seconds if self.libraries
                         else DiskSpacePolicy.interval_seconds)
        self._stop = threading.Event()
        self._thread = None

    @classmethod
    def of(cls, configurations, emit=None):
        """The monitor of these LibraryConfiguration (their disk_space)."""
        return cls([(c.name, c.tape_directory, getattr(c, 'disk_space', None))
                    for c in configurations], emit=emit)

    def _add(self, name, folder, policy):
        folder, policy = str(folder), policy or DiskSpacePolicy()
        self._states[name] = dict(UNREAD, checked=None, warn_percent=policy.warn_percent,
                                  critical_percent=policy.critical_percent,
                                  refuse_scratch_percent=policy.refuse_scratch_percent,
                                  refusing_scratch=False)
        # _update() says what is wrong with a folder: the look says nothing.
        self._looks[name] = Look(f'disk-{name}', partial(self._read, name, folder, policy),
                                 lambda why: None)
        self.libraries.append((name, folder, policy))

    def _follow(self):
        """Design 176.2: a library that opened since the last check is one more."""
        for config, _ in self._pairs() if self._pairs is not None else ():
            with self._lock:
                if config.name not in self._states:
                    self._add(config.name, config.tape_directory, config.disk_space)

    # -- the readings ----------------------------------------------------------
    def _read(self, name, folder, policy):
        """One folder, in the thread of its look.  What it says counts when it
        comes, however late: the next check may be an hour away."""
        total = free = error = None
        try:
            usage = self.usage(folder)
            total, free = int(usage.total), int(usage.free)
        except OSError as exc:
            error = f'{type(exc).__name__}: {exc.strerror or exc}'
        except Exception as exc:
            logging.exception('ETAPE disk space check failed')
            error = type(exc).__name__
        if error is None and not total:
            error = 'the file system reports no size'
        if error is None:
            used = round(100.0 * (total - free) / total, 1)
            found = {'state': classify(used, policy, self._numbers.get(name)),
                     'used_percent': used, 'free_bytes': free, 'total_bytes': total,
                     'refusing_scratch': self._refuses(name, used, policy)}
        else:
            found = dict(UNREAD, error=error)
        self._update(name, folder, dict(found, checked=self.clock()))

    def _refuses(self, name, used, policy):
        """Design 180: whether its new scratch mounts are refused from now on."""
        limit = policy.refuse_scratch_percent
        return limit is not None and (
            used >= limit or self.refusing(name) and used > limit - HYSTERESIS)

    def check(self):
        """Read every folder, all at once, and wait for each per_drive_look.WAIT
        seconds at most; {name: state}.  One that has not answered then keeps
        what it said until SLOW: its answer may be on its way each time."""
        self._follow()
        asked = [(name, folder, self._states[name], self._looks[name].ask())
                 for name, folder, _ in list(self.libraries)]
        for name, folder, before, answer in asked:
            if not answer().now and (name not in self._said or self.silent(name) >= SLOW):
                self._update(name, folder, dict(UNREAD, error=SILENT), before)
        return {name: entry['state'] for name, entry in dict(self._states).items()}

    def _update(self, name, folder, found, instead=None):
        """What is known now of a library, and its line if its state is
        another.  instead: only if this is still what was known; if not, its
        folder has answered meanwhile."""
        with self._lock:
            before = self._states[name]
            if instead is not None and before is not instead:
                return
            entry = {key: value for key, value in before.items() if key != 'error'}
            entry.update(found)
            self._states[name] = entry
            previous, self._said[name] = self._said.get(name), entry['state']
            if entry['state'] != 'unknown':
                self._numbers[name] = entry['state']
            if entry['state'] != previous:      # with the lock: the lines in their order
                self._report(name, folder, previous, entry)
            if entry['refusing_scratch'] != before['refusing_scratch']:
                self._report_scratch(name, entry)

    @staticmethod
    def _report_scratch(name, entry):
        if entry['refusing_scratch']:
            logging.error('ETAPE ERROR: LIBRARY %s TAKES NO NEW SCRATCH MOUNTS: ITS DISK IS AT '
                          '%.1f %% (refuse_scratch_percent %g)', name, entry['used_percent'],
                          entry['refuse_scratch_percent'])
        else:
            logging.warning('ETAPE: LIBRARY %s TAKES SCRATCH MOUNTS AGAIN: ITS DISK IS AT %.1f %%',
                            name, entry['used_percent'])

    def _report(self, name, folder, previous, entry):
        """One line in the log for a worse state entered and for the way
        back (none for a start that finds it ok); the event always.
        previous: None at the first."""
        state = entry['state']
        self.emit({'event': 'disk_space', 'library': name, 'state': state,
                   'previous': previous, 'directory': folder,
                   **{key: entry[key] for key in ('used_percent', 'free_bytes', 'total_bytes')},
                   **({'error': entry['error']} if 'error' in entry else {})})
        if state == 'unknown':
            logging.warning('ETAPE WARNING: LIBRARY %s DISK SPACE NOT READ (%s): %s', name,
                            folder, entry['error'])
            return
        if previous is None and state == 'ok':
            return
        numbers = (entry['used_percent'], entry['free_bytes'], size_text(entry['free_bytes']),
                   size_text(entry['total_bytes']), folder)
        if previous in (None, 'unknown') or RANK[state] > RANK[previous]:
            if state == 'critical':
                logging.error('ETAPE ERROR: LIBRARY %s DISK SPACE CRITICAL: %.1f %% USED, %d BYTES '
                              '(%s) FREE OF %s IN %s - A WRITE THAT FINDS IT FULL ENDS WITH AN '
                              'ERROR', name, *numbers)
                return
            if state == 'warning':
                logging.warning('ETAPE WARNING: LIBRARY %s DISK SPACE WARNING: %.1f %% USED, %d '
                                'BYTES (%s) FREE OF %s IN %s', name, *numbers)
                return
        logging.warning('ETAPE: LIBRARY %s DISK SPACE BACK TO %s: %.1f %% USED, %d BYTES (%s) '
                        'FREE OF %s IN %s', name, state.upper(), *numbers)

    # -- what the API shows -----------------------------------------------------
    def _public(self, name, entry):
        body = dict(entry)
        body['checked'] = _utc(entry['checked']) if entry['checked'] is not None else None
        silent = self.silent(name)
        if silent and 'error' in entry:
            body['error'] = f'its folder has not answered in {int(silent)} seconds'
        return body

    def reading(self, name):
        """What is known now of a library, or None (not one of them): as
        library() says it, but "checked" in epoch seconds."""
        entry = self._states.get(name)
        return None if entry is None else dict(entry)

    def refusing(self, name):
        """Design 180: whether a new scratch mount of this library is refused
        now, by its last reading.  It asks nothing and takes no lock."""
        entry = self._states.get(name)
        return entry is not None and entry['refusing_scratch']

    def silent(self, name):
        """For how many seconds the folder of a library has not answered; 0.0
        while it does, though with an error, and before its first check.  It
        asks nothing."""
        look = self._looks.get(name)
        return 0.0 if look is None else look.silent()

    def library(self, name):
        """A library's disk space for the API, or None (not one of them):
        state, used_percent, free_bytes, total_bytes, checked (ISO, UTC: when
        its folder last answered), warn_percent, critical_percent,
        refuse_scratch_percent (None: off), refusing_scratch and, when
        unknown, error."""
        entry = self._states.get(name)
        return None if entry is None else self._public(name, entry)

    def summary(self):
        """GET /api/v1/status's "disk": the worst state of the libraries,
        the last reading, the interval and each library's."""
        entries = dict(self._states)
        worst = max((entry['state'] for entry in entries.values()), key=STATES.index,
                    default='unknown')
        checked = [entry['checked'] for entry in entries.values() if entry['checked'] is not None]
        return {'state': worst, 'checked': _utc(max(checked)) if checked else None,
                'interval_seconds': self.interval,
                'libraries': {name: self._public(name, entry)
                              for name, entry in entries.items()}}

    # -- the thread -------------------------------------------------------------
    def _pause(self):
        """Until the next check: sooner while a folder does not say what it has."""
        well = all(entry['state'] != 'unknown' and not self.silent(name)
                   for name, entry in dict(self._states).items())
        return self.interval if well else min(self.interval, SLOW)

    def _run(self):
        while not self._stop.wait(self._pause()):
            try:
                self.check()
            except Exception:                   # a warning: never stops the service
                logging.exception('ETAPE disk space check failed')

    def start(self, pairs=None):
        """The first reading at once (the API shows it from the start), then
        one every interval.  pairs(): the [(LibraryConfiguration, store)] that
        are open now (LibraryRouter.open), asked at each check; None: always
        those that it was given."""
        self._pairs = pairs
        try:
            self.check()
        except Exception:
            logging.exception('ETAPE disk space check failed')
        self._thread = threading.Thread(target=self._run, name='etape-disk-space', daemon=True)
        self._thread.start()
        return self

    def close(self, timeout=1.0):
        # REV7 P3-10: a short wait (the thread is a daemon and only reads):
        # a stuck disk never delays the stop nor the HA release behind it.
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
