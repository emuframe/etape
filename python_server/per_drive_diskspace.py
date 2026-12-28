"""The disk space of the libraries' folders: a warning per library, never a
refusal.

A tape image grows as z/OS writes it.  When the file system that holds a
library's folder is full, the next write of one of its units ends with an
error on z/OS (the job's write fails; the volume is kept as the recovery
leaves it).  The server warns before that: every interval_seconds (60 by
default) one thread reads the free space of the file system of each
library's tape folder (shutil.disk_usage).  Libraries whose folders are on
the same file system (the same st_dev) share one reading.

A library is "ok", "warning" (its used percent at or above warn_percent,
85 by default) or "critical" (at or above critical_percent, 95), with the
server's thresholds (the top-level "disk_space") or its own (its entry's
"disk_space"); "unknown" before the first reading and while its folder
cannot be read.  The used percent is what the server cannot write:
(total - free) / total, the space the system keeps for itself included.
A library goes back to a better state only HYSTERESIS (1) point under the
threshold, so a folder that hovers at one does not log a line a minute.

Each change of state is one line in the log (the worse state when it is
entered, and the way back) and one JSON event on the standard output
("disk_space"); the management API shows the states (GET /api/v1/status,
"disk"; each library's "disk").  Nothing here refuses a mount or a write,
and the ETP2 protocol does not change: it reads, it never writes.
"""
from dataclasses import dataclass
import datetime
import logging
import math
import os
import shutil
import threading
import time

# The states, the worst last (the summary's is the worst of the libraries).
STATES = ('ok', 'unknown', 'warning', 'critical')
RANK = {'ok': 0, 'warning': 1, 'critical': 2}
HYSTERESIS = 1.0              # points under a threshold to leave its state
SERVER_KEYS = ('warn_percent', 'critical_percent', 'interval_seconds')
LIBRARY_KEYS = ('warn_percent', 'critical_percent')
disk_usage = shutil.disk_usage        # the cloud tier's look at the room (design 146.7)


@dataclass(frozen=True)
class DiskSpacePolicy:
    """The thresholds of a library, in used percent of its file system, and
    the seconds between two readings (the server's, one for all)."""
    warn_percent: float = 85.0
    critical_percent: float = 95.0
    interval_seconds: float = 60.0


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
    "interval_seconds": 60}, each key optional.  In a library's entry (base:
    the server's policy), its own warn_percent and critical_percent, each
    optional (the other is the server's).  Absent or null: the defaults, or
    the server's.  A percent is 1 to 100, warn_percent not above
    critical_percent; interval_seconds is 5 to 3600.  ValueError, its text
    after owner ("Library LIB3490: "), on anything else."""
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
        if key in value and not _percent(value[key]):
            raise ValueError(f'{owner}Invalid disk_space {key}: a used percent, 1 to 100')
    interval = value.get('interval_seconds', start.interval_seconds)
    if not _within(interval, 5, 3600):
        raise ValueError(f'{owner}Invalid disk_space interval_seconds: 5 to 3600')
    warn = float(value.get('warn_percent', start.warn_percent))
    critical = float(value.get('critical_percent', start.critical_percent))
    if warn > critical:
        raise ValueError(f'{owner}disk_space warn_percent ({warn:g}) is above critical_percent '
                         f'({critical:g})')
    return DiskSpacePolicy(warn, critical, float(interval))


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
    not give one (0): that folder then has its own reading."""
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
    change of state.  usage, device and clock are shutil.disk_usage,
    device_of and time.time (a test gives its own)."""

    def __init__(self, libraries, emit=None, usage=shutil.disk_usage, device=device_of,
                 clock=time.time):
        self.libraries = [(name, str(folder), policy or DiskSpacePolicy())
                          for name, folder, policy in libraries]
        self.interval = (self.libraries[0][2].interval_seconds if self.libraries
                         else DiskSpacePolicy.interval_seconds)
        self.emit = emit or (lambda event: None)
        self.usage, self.device, self.clock = usage, device, clock
        self._lock = threading.Lock()
        self._states = {name: {'state': 'unknown', 'used_percent': None, 'free_bytes': None,
                               'total_bytes': None, 'checked': None,
                               'warn_percent': policy.warn_percent,
                               'critical_percent': policy.critical_percent}
                        for name, _, policy in self.libraries}
        self._stop = threading.Event()
        self._thread = None

    @classmethod
    def of(cls, configurations, emit=None):
        """The monitor of these LibraryConfiguration (their disk_space)."""
        return cls([(c.name, c.tape_directory, getattr(c, 'disk_space', None))
                    for c in configurations], emit=emit)

    # -- the readings ----------------------------------------------------------
    def _key(self, folder):
        try:
            device = self.device(folder)
        except OSError:
            device = None
        return ('device', device) if device is not None else ('folder', folder)

    def _read(self, folder):
        """(total, free, None) or (None, None, why)."""
        try:
            usage = self.usage(folder)
            return int(usage.total), int(usage.free), None
        except OSError as exc:
            return None, None, f'{type(exc).__name__}: {exc.strerror or exc}'

    def check(self, now=None):
        """Read every file system once and update each library; {name:
        state}."""
        now = self.clock() if now is None else now
        readings = {}
        for name, folder, policy in self.libraries:
            key = self._key(folder)
            if key not in readings:
                readings[key] = self._read(folder)
            self._update(name, folder, policy, *readings[key], now)
        with self._lock:
            return {name: entry['state'] for name, entry in self._states.items()}

    def _update(self, name, folder, policy, total, free, error, now):
        with self._lock:
            before = self._states[name]
        if error is not None or not total:
            state, used, total, free = 'unknown', None, None, None
            error = error or 'the file system reports no size'
        else:
            used = round(100.0 * (total - free) / total, 1)
            state = classify(used, policy, before['state'])
        entry = {'state': state, 'used_percent': used, 'free_bytes': free, 'total_bytes': total,
                 'checked': now, 'warn_percent': policy.warn_percent,
                 'critical_percent': policy.critical_percent}
        if error is not None:
            entry['error'] = error
        with self._lock:
            self._states[name] = entry
        first = before['checked'] is None
        if state != before['state'] or first:
            self._report(name, folder, before['state'], first, entry)

    def _report(self, name, folder, previous, first, entry):
        """One line in the log for a worse state entered and for the way
        back (none for a start that finds it ok); the event always."""
        state = entry['state']
        self.emit({'event': 'disk_space', 'library': name, 'state': state,
                   'previous': None if first else previous, 'directory': folder,
                   **{key: entry[key] for key in ('used_percent', 'free_bytes', 'total_bytes')},
                   **({'error': entry['error']} if 'error' in entry else {})})
        if state == 'unknown':
            if first or previous != 'unknown':
                logging.warning('ETAPE WARNING: LIBRARY %s DISK SPACE NOT READ (%s): %s', name,
                                folder, entry['error'])
            return
        if first and state == 'ok':
            return
        numbers = (entry['used_percent'], entry['free_bytes'], size_text(entry['free_bytes']),
                   size_text(entry['total_bytes']), folder)
        if previous == 'unknown' or RANK[state] > RANK[previous]:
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
    @staticmethod
    def _public(entry):
        body = dict(entry)
        body['checked'] = _utc(entry['checked']) if entry['checked'] is not None else None
        return body

    def library(self, name):
        """A library's disk space for the API, or None (not one of them):
        state, used_percent, free_bytes, total_bytes, checked (ISO, UTC),
        warn_percent, critical_percent and, when unknown, error."""
        with self._lock:
            entry = self._states.get(name)
        return None if entry is None else self._public(entry)

    def summary(self):
        """GET /api/v1/status's "disk": the worst state of the libraries,
        the last reading, the interval and each library's."""
        with self._lock:
            entries = {name: dict(entry) for name, entry in self._states.items()}
        worst = max((entry['state'] for entry in entries.values()), key=STATES.index,
                    default='unknown')
        checked = [entry['checked'] for entry in entries.values() if entry['checked'] is not None]
        return {'state': worst, 'checked': _utc(max(checked)) if checked else None,
                'interval_seconds': self.interval,
                'libraries': {name: self._public(entry) for name, entry in entries.items()}}

    # -- the thread -------------------------------------------------------------
    def _run(self):
        while not self._stop.wait(self.interval):
            try:
                self.check()
            except Exception:                   # a warning: never stops the service
                logging.exception('ETAPE disk space check failed')

    def start(self):
        """The first reading at once (the API shows it from the start), then
        one every interval."""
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
