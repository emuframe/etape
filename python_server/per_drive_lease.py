"""Design 103 phase 2, step S2 (HA2_DESIGN 1.1-1.6): the lease, as a library
and a command line.  The server takes and renews it through per_drive_ha
(step S3); the node supervisor reads it (per_drive_node).

The lease is a directory, <tape directory of the first library>/etape-state/
lease/, beside .etape-store-id:

- epoch-NNNNNNNN: the record of the holder of epoch N, made by exclusive
  create (whoever creates epoch-(N+1) holds epoch N+1) and rewritten in place
  every H seconds with unbuffered I/O (per_drive_rawio), counter + 1;
- ask-<NODE>: a standby's record, with a nonce the holder copies into its
  "echo" (the proof that the standby's reads are fresh);
- epochs older than the newest 8 are removed by a new holder.

A record is one JSON object, ASCII, padded with spaces to 4095 bytes, then
'\\n': one sector, one write.  Its "sum" is the first 16 hex digits of the
sha256 of the object without "sum" (canonical JSON: sorted keys, no spaces).
A record whose sum is wrong is a torn write and counts as "no change", never
as a release.

The holder's write permit (per_drive_fence.install reads `.deadline` and
`.epoch`): the deadline is clock() at the start of the last renewal that
succeeded plus T_stop.  Every interval is on per_drive_clock.clock(); no
wall-clock time is compared between nodes.

    python per_drive_lease.py show DIR [--watch S] [--buffered] [--json]
    python per_drive_lease.py check DIR [--seconds S] [--config FILE] [--buffered] [--json]

DIR is the lease directory, or a library directory (its etape-state/lease).
"""
import argparse
import hashlib
import json
import logging
import math
import os
import re
import secrets
import statistics
import sys
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path

import per_drive_rawio as rawio
import per_drive_reading as reading
from per_drive_clock import clock as _system_clock
from per_drive_layout import STATE_DIR, state_dir
from per_drive_storeid import FILE as STORE_ID_FILE, SIZE as STORE_ID_SIZE
from per_drive_version import product_version

LEASE_DIR = 'lease'
VERSION = 1
RECORD_SIZE = rawio.RECORD_SIZE
KEEP_EPOCHS = 8
MAX_EPOCH = 99_999_999
MAX_ECHO_NODES = 32
STATES = ('STARTING', 'HELD', 'DRAINING', 'RELEASED')
# S5 (review F1): ABSTAIN is a node in its abstention after its own release,
# or one whose server failed RESTART_LIMIT times; MAINTENANCE one that takes
# no free lease until resume.  Only STANDBY is a node a drain hands over to.
ASK_STATES = ('STANDBY', 'TAKING', 'MAINTENANCE', 'ABSTAIN')
HOWS = ('first', 'released', 'restart', 'operator', 'automatic', 'tool')
HA_KEYS = ('heartbeat_seconds', 'stop_seconds', 'io_seconds', 'margin_seconds', 'take_seconds',
           'takeover', 'fence_command', 'direct_io')
_TRANSITIONS = {('STARTING', 'HELD'), ('HELD', 'DRAINING'), ('DRAINING', 'HELD')}

_NODE = re.compile(r'[A-Z0-9]{1,8}')
_EPOCH_FILE = re.compile(r'epoch-(\d{8})')
_ASK_FILE = re.compile(r'ask-([A-Z0-9]{1,8})')
_HEX32 = re.compile(r'[0-9A-F]{32}')
_NONCE = re.compile(r'[0-9a-f]{16}')


class LeaseError(Exception):
    """A lease rule is broken; the text is for the operator."""


class TornRecord(LeaseError):
    """A record that is not whole (short, not JSON, bad sum): no change."""


class StoreMismatch(LeaseError):
    """A record, or the store identity file, names another store."""


class HeldElsewhere(LeaseError):
    """The newest epoch is another node's and not released: acquiring the
    next one is a take-over, which must say how (a server: exit 75)."""


class EpochTaken(LeaseError):
    """The epoch asked for exists: this process is not its holder (exit 75)."""

    def __init__(self, epoch, text, by_create, created=False):
        super().__init__(text)
        self.epoch = epoch
        self.by_create = by_create       # True: the exclusive create itself refused
        self.created = created           # True: this process made the file, then found a newer epoch


# --------------------------------------------------------------------------
# Names, times
# --------------------------------------------------------------------------

def check_node(name):
    """A node name: 1-8 of A-Z 0-9 (it goes into ETAP592E)."""
    if not isinstance(name, str) or not _NODE.fullmatch(name):
        raise LeaseError(f'NODE NAME {name!r} IS NOT 1-8 OF A-Z 0-9')
    return name


def _number(value, key, minimum=0.0, strict=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise LeaseError(f'"{key}" IS NOT A NUMBER OF SECONDS')
    if value < minimum or (strict and value == minimum):
        raise LeaseError(f'"{key}" MUST BE {"OVER" if strict else "AT LEAST"} {minimum:g}')
    return float(value)


class Times:
    """The times of HA2_DESIGN 1.3.  T_take is T_stop + T_io + margin; an
    explicit `take_seconds` lower than that is refused unless a
    `fence_command` is configured (4.3)."""

    def __init__(self, heartbeat=2.0, stop=10.0, io=60.0, margin=5.0, take=None, fence_command=None):
        self.heartbeat = _number(heartbeat, 'heartbeat_seconds', 0.0, strict=True)
        self.stop = _number(stop, 'stop_seconds', 0.0, strict=True)
        self.io = _number(io, 'io_seconds')
        self.margin = _number(margin, 'margin_seconds')
        if self.heartbeat >= self.stop:
            raise LeaseError(f'HEARTBEAT {self.heartbeat:g} S IS NOT UNDER STOP {self.stop:g} S: '
                             'THE PERMIT WOULD LAPSE BETWEEN TWO BEATS')
        self.fence_command = fence_command
        self.rule = self.stop + self.io + self.margin
        if take is None:
            self.take = self.rule
        else:
            self.take = _number(take, 'take_seconds')
            if self.take < self.rule and not fence_command:
                raise LeaseError(f'T_TAKE {self.take:g} S IS UNDER T_STOP + T_IO + MARGIN = '
                                 f'{self.rule:g} S AND NO fence_command IS CONFIGURED')

    @classmethod
    def from_ha(cls, ha):
        """From the configuration's "ha" object (unknown keys refused)."""
        if not isinstance(ha, dict):
            raise LeaseError('"ha" IS NOT AN OBJECT')
        unknown = sorted(set(ha) - set(HA_KEYS))
        if unknown:
            raise LeaseError(f'"ha" HAS UNKNOWN KEYS {", ".join(unknown)}')
        fence = ha.get('fence_command')
        if fence is not None and (not isinstance(fence, list) or not fence
                                  or not all(isinstance(x, str) and x for x in fence)):
            raise LeaseError('"fence_command" IS NOT A LIST OF STRINGS')
        if ha.get('takeover', 'operator') not in ('operator', 'automatic'):
            raise LeaseError('"takeover" IS NOT "operator" OR "automatic"')
        if not isinstance(ha.get('direct_io', True), bool):
            raise LeaseError('"direct_io" IS NOT true OR false')
        return cls(ha.get('heartbeat_seconds', 2.0), ha.get('stop_seconds', 10.0),
                   ha.get('io_seconds', 60.0), ha.get('margin_seconds', 5.0),
                   ha.get('take_seconds'), fence)

    @classmethod
    def from_record(cls, record):
        return cls(record['h'], record['t_stop'], record['t_io'], record['margin'])

    def describe(self):
        return (f'H {self.heartbeat:g} S, T_STOP {self.stop:g} S, T_IO {self.io:g} S, '
                f'MARGIN {self.margin:g} S, T_TAKE {self.take:g} S')


def _num(value):
    return int(value) if float(value).is_integer() else value


# --------------------------------------------------------------------------
# The record
# --------------------------------------------------------------------------

def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def record_sum(obj):
    """First 16 hex digits of the sha256 of the object without "sum"."""
    body = {k: v for k, v in obj.items() if k != 'sum'}
    return hashlib.sha256(_canonical(body).encode('ascii')).hexdigest()[:16]


def encode_record(obj):
    """The 4096 bytes of a record: JSON (with its sum, last), spaces, '\\n'."""
    body = {k: v for k, v in obj.items() if k != 'sum'}
    body['sum'] = record_sum(body)
    data = json.dumps(body, separators=(',', ':'), ensure_ascii=True).encode('ascii')
    if len(data) > RECORD_SIZE - 1:
        raise LeaseError(f'A RECORD OF {len(data)} BYTES DOES NOT FIT IN {RECORD_SIZE - 1}')
    return data + b' ' * (RECORD_SIZE - 1 - len(data)) + b'\n'


def decode_record(data):
    """The object of a whole record; TornRecord for anything else."""
    if len(data) != RECORD_SIZE:
        raise TornRecord(f'A RECORD OF {len(data)} BYTES, NOT {RECORD_SIZE}')
    if data[-1:] != b'\n':
        raise TornRecord('A RECORD THAT DOES NOT END IN A NEWLINE')
    try:
        obj = json.loads(data.decode('ascii'))
    except (UnicodeDecodeError, ValueError) as exc:
        raise TornRecord(f'A RECORD THAT IS NOT JSON ({exc.__class__.__name__})') from None
    if not isinstance(obj, dict) or not isinstance(obj.get('sum'), str):
        raise TornRecord('A RECORD WITHOUT A SUM')
    if record_sum(obj) != obj['sum']:
        raise TornRecord('A RECORD WITH A BAD SUM')
    return obj


def _need(obj, key, kinds, what):
    value = obj.get(key)
    if isinstance(value, bool) and bool not in kinds or not isinstance(value, kinds):
        raise LeaseError(f'{what}: "{key}" IS MISSING OR NOT {"/".join(k.__name__ for k in kinds)}')
    return value


def check_epoch_record(obj, epoch=None, store=None):
    """A whole epoch record that keeps the rules of 1.2."""
    what = f'EPOCH RECORD {epoch}' if epoch is not None else 'EPOCH RECORD'
    if obj.get('v') != VERSION:
        raise LeaseError(f'{what}: VERSION {obj.get("v")!r}, NOT {VERSION}')
    found = _need(obj, 'store', (str,), what)
    if not _HEX32.fullmatch(found):
        raise LeaseError(f'{what}: "store" IS NOT 32 HEX DIGITS')
    if store is not None and found != store:
        raise StoreMismatch(f'{what} NAMES STORE {found}, NOT {store}')
    number = _need(obj, 'epoch', (int,), what)
    if not 1 <= number <= MAX_EPOCH or (epoch is not None and number != epoch):
        raise LeaseError(f'{what} NAMES EPOCH {number}')
    check_node(_need(obj, 'node', (str,), what))
    if not _need(obj, 'node_id', (str,), what):
        raise LeaseError(f'{what}: "node_id" IS EMPTY')
    if _need(obj, 'state', (str,), what) not in STATES:
        raise LeaseError(f'{what}: STATE {obj["state"]!r}')
    if _need(obj, 'counter', (int,), what) < 0:
        raise LeaseError(f'{what}: A NEGATIVE COUNTER')
    for key in ('h', 't_stop', 't_io', 'margin'):
        _need(obj, key, (int, float), what)
    for key in ('from', 'echo', 'beat_ms'):
        _need(obj, key, (dict,), what)
    for node, nonce in obj['echo'].items():
        if not _NODE.fullmatch(node) or not isinstance(nonce, str) or not _NONCE.fullmatch(nonce):
            raise LeaseError(f'{what}: ECHO {node!r} IS NOT A NODE AND A NONCE')
    # S5 (HA2_DESIGN 5): the holder's drain and its reply to its node's
    # last command, when there are; "to" in a RELEASED one.
    for key in ('drain', 'reply'):
        if key in obj and not isinstance(obj[key], dict):
            raise LeaseError(f'{what}: "{key}" IS NOT AN OBJECT')
    if 'to' in obj and not (isinstance(obj['to'], str) and _NODE.fullmatch(obj['to'])):
        raise LeaseError(f'{what}: "to" IS NOT A NODE')
    return obj


def check_ask_record(obj, node=None):
    """A whole ask-<NODE> record."""
    what = f'ASK RECORD {node}' if node else 'ASK RECORD'
    if obj.get('v') != VERSION:
        raise LeaseError(f'{what}: VERSION {obj.get("v")!r}, NOT {VERSION}')
    name = check_node(_need(obj, 'node', (str,), what))
    if node is not None and name != node:
        raise LeaseError(f'{what} NAMES NODE {name}')
    if not _need(obj, 'node_id', (str,), what):
        raise LeaseError(f'{what}: "node_id" IS EMPTY')
    if not _NONCE.fullmatch(_need(obj, 'nonce', (str,), what)):
        raise LeaseError(f'{what}: "nonce" IS NOT 16 HEX DIGITS')
    if _need(obj, 'state', (str,), what) not in ASK_STATES:
        raise LeaseError(f'{what}: STATE {obj["state"]!r}')
    _need(obj, 'sees', (dict,), what)
    return obj


# --------------------------------------------------------------------------
# Paths and the store identity
# --------------------------------------------------------------------------

def lease_directory(library_directory):
    """<tape directory of the first library>/etape-state/lease."""
    return state_dir(library_directory) / LEASE_DIR


def resolve_directory(path):
    """A lease directory from what the operator typed: the lease directory
    itself, its etape-state folder, or the library's tape directory."""
    path = Path(path)
    if (path / STATE_DIR / LEASE_DIR).is_dir():
        return path / STATE_DIR / LEASE_DIR
    if path.name == STATE_DIR and (path / LEASE_DIR).is_dir():
        return path / LEASE_DIR
    return path


def epoch_path(directory, epoch):
    return Path(directory) / f'epoch-{epoch:08d}'


def ask_path(directory, node):
    return Path(directory) / f'ask-{check_node(node)}'


def store_id_path(directory):
    """.etape-store-id beside the lease directory (both in etape-state)."""
    return Path(directory).parent / STORE_ID_FILE


def read_store_id(directory):
    """The store identity (32 upper hex digits) beside the lease directory,
    or None when there is no file.  Never makes one (per_drive_storeid
    does, at a server's start)."""
    path = store_id_path(directory)
    try:
        text = reading.read_text(path, 'ascii').strip()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise LeaseError(f'{path}: NOT READABLE ({exc})') from None
    try:
        value = bytes.fromhex(text)
    except ValueError:
        value = b''
    if len(value) != STORE_ID_SIZE:
        raise LeaseError(f'{path}: NOT A STORE IDENTITY')
    return value.hex().upper()


def _store_hex(store):
    if isinstance(store, (bytes, bytearray)):
        if len(store) != STORE_ID_SIZE:
            raise LeaseError(f'A STORE IDENTITY IS {STORE_ID_SIZE} BYTES')
        return bytes(store).hex().upper()
    if not isinstance(store, str) or not _HEX32.fullmatch(store.upper()):
        raise LeaseError('A STORE IDENTITY IS 32 HEX DIGITS')
    return store.upper()


# --------------------------------------------------------------------------
# Readers
# --------------------------------------------------------------------------

@dataclass
class Seen:
    """One fresh read of one lease file."""
    name: str
    record: dict = None                  # a whole record that keeps the rules
    torn: bool = False                   # not whole: counts as no change
    missing: bool = False                # no such file
    error: str = None                    # unreadable, or whole but breaking a rule
    at: float = 0.0                      # clock() when the read ended
    read_ms: float = 0.0
    epoch: int = None


def list_epochs(directory):
    """The epoch numbers in the directory, ascending (a listing: the client
    may cache it for a few seconds, which only delays a new epoch).  OSError
    when it cannot be listed, or its folder does not say that it is not
    there: that is never "no epochs"."""
    names = [entry.name for entry in reading.entries(directory)]
    return sorted(int(m.group(1)) for m in map(_EPOCH_FILE.fullmatch, names) if m)


def newest_epoch(directory):
    epochs = list_epochs(directory)
    return epochs[-1] if epochs else None


def list_asks(directory):
    names = [entry.name for entry in reading.entries(directory)]
    return sorted(m.group(1) for m in map(_ASK_FILE.fullmatch, names) if m)


def _look(path, check, direct_io, clock):
    seen = Seen(name=Path(path).name)
    t0 = clock()
    data = None
    try:
        try:
            data = rawio.read_record(path, direct_io=direct_io)
        except FileNotFoundError:
            seen.missing = reading.absent(path)
            if not seen.missing:
                raise reading.unreached(path) from None
    except OSError as exc:
        seen.error = f'{type(exc).__name__}: {exc}'
    seen.at = clock()
    seen.read_ms = (seen.at - t0) * 1000
    if data is not None:
        try:
            seen.record = check(decode_record(data))
        except TornRecord as exc:
            seen.torn = True
            seen.error = str(exc)
        except LeaseError as exc:
            seen.error = str(exc)
    return seen


def look_epoch(directory, epoch, *, direct_io=True, store=None, clock=_system_clock):
    """A fresh read of epoch-N, never raising: see Seen."""
    seen = _look(epoch_path(directory, epoch), lambda o: check_epoch_record(o, epoch, store),
                 direct_io, clock)
    seen.epoch = epoch
    return seen


def look_newest(directory, *, direct_io=True, store=None, clock=_system_clock):
    """A fresh read of the newest epoch (Seen.epoch None: no epoch at all)."""
    epoch = newest_epoch(directory)
    if epoch is None:
        return Seen(name='', missing=True, at=clock())
    return look_epoch(directory, epoch, direct_io=direct_io, store=store, clock=clock)


def read_epoch(directory, epoch, *, direct_io=True, store=None):
    """The record of epoch N, with a fresh unbuffered read.  Raises
    FileNotFoundError, TornRecord, StoreMismatch or LeaseError."""
    data = rawio.read_record(epoch_path(directory, epoch), direct_io=direct_io)
    return check_epoch_record(decode_record(data), epoch, store)


def read_asks(directory, *, direct_io=True, clock=_system_clock):
    """node -> Seen of every ask-<NODE> file."""
    return {node: _look(ask_path(directory, node), lambda o, n=node: check_ask_record(o, n),
                        direct_io, clock)
            for node in list_asks(directory)}


class SilenceWatch:
    """The holder's silence on this node's own clock: the time since this
    node first read the current (epoch, counter).  A torn, missing or
    unreadable read is "no change"."""

    def __init__(self, clock=_system_clock):
        self._clock = clock
        self.epoch = None
        self.counter = None
        self.record = None
        self.since = None
        self.changes = 0

    def observe(self, seen):
        if seen.record is not None:
            key = (seen.epoch, seen.record['counter'])
            if key != (self.epoch, self.counter):
                if self.since is not None:
                    self.changes += 1
                self.epoch, self.counter = key
                self.since = seen.at or self._clock()
            self.record = seen.record
        return self.silence

    @property
    def silence(self):
        return 0.0 if self.since is None else max(0.0, self._clock() - self.since)


def _percentiles(values):
    if not values:
        return {'n': 0}
    ordered = sorted(values)

    def at(q):
        return round(ordered[min(len(ordered) - 1, int(q * len(ordered)))], 3)

    return {'n': len(ordered), 'p50': at(0.50), 'p99': at(0.99), 'p999': at(0.999),
            'max': round(ordered[-1], 3), 'mean': round(statistics.fmean(ordered), 3)}


def watch_counter(directory, seconds, *, interval=0.1, direct_io=True, store=None, clock=_system_clock,
                  sleep=None):
    """Read the newest epoch for `seconds`; whether its counter advances."""
    stop = threading.Event()
    sleep = sleep or stop.wait
    watch = SilenceWatch(clock)
    reads, torn, errors, first = [], 0, [], None
    end = clock() + seconds
    while True:
        seen = look_newest(directory, direct_io=direct_io, store=store, clock=clock)
        if seen.epoch is not None and not seen.missing:
            reads.append(seen.read_ms)
        torn += seen.torn
        if seen.error and not seen.torn:
            errors.append(seen.error)
        watch.observe(seen)
        if first is None and watch.counter is not None:
            first = (watch.epoch, watch.counter)
        left = end - clock()
        if left <= 0:
            break
        sleep(min(interval, left))
    record = watch.record
    return {'epoch': watch.epoch, 'node': record and record['node'], 'state': record and record['state'],
            'first': first and first[1], 'last': watch.counter,
            'advances': watch.changes > 0, 'changes': watch.changes,
            'silence': round(watch.silence, 3), 'seconds': seconds,
            'reads': _percentiles(reads), 'torn': torn, 'errors': errors[-3:], 'record': record}


# --------------------------------------------------------------------------
# The holder
# --------------------------------------------------------------------------

class Lease:
    """The holder's side: acquire an epoch by exclusive create, renew it
    every H through a handle kept open, release it.  `deadline` and `epoch`
    are what the write permit reads."""

    def __init__(self, directory, *, node, node_id, store, times=None, boot=None, door='', api='',
                 config='', product=None, direct_io=True, keep=KEEP_EPOCHS, clock=_system_clock):
        self.directory = Path(directory)
        self.node = check_node(node)
        if not isinstance(node_id, str) or not node_id:
            raise LeaseError('"node_id" IS EMPTY')
        self.node_id = node_id
        self.store = _store_hex(store)
        self.times = times or Times()
        self.boot = boot or uuid.uuid4().hex
        self.door, self.api, self.config = door, api, config
        self.product = product if product is not None else product_version()
        self.direct_io = direct_io
        self.keep = keep
        self._clock = clock
        self._lock = threading.RLock()
        self._handle = None
        self._path = None
        self._epoch = None
        self._deadline = -math.inf
        self.renewed_at = None
        self.counter = 0
        self.state = None
        self.came_from = None
        self.to = None
        self.lapsed = False
        self.released = False
        self.superseded_by = None
        self._echo = {}
        # S5 (HA2_DESIGN 5): what the record says of a drain (its progress)
        # and of the reply to the node's last command; and, per standby,
        # its last nonce, state and when this holder saw the nonce change.
        self.drain = None
        self.reply = None
        self.asks_seen = {}
        self.beat_last_ms = 0.0
        self.beat_max_ms = 0.0
        self.late = 0
        self.failures = 0
        self.reopens = 0
        self.last_error = None
        self._stop = threading.Event()
        self._thread = None

    # -- what the write permit reads ------------------------------------
    @property
    def deadline(self):
        """clock() at the start of the last successful renewal + T_stop;
        -inf before acquire and after release."""
        return self._deadline

    @property
    def epoch(self):
        """The held epoch, or None (before acquire, after release)."""
        return None if self.released else self._epoch

    def remaining(self):
        return self._deadline - self._clock()

    def set_config(self, digest):
        """Review of S4, F2: the configuration file's new sha256 (its
        holder wrote the file); every record from the next renewal on
        carries it.  Nothing is written here."""
        with self._lock:
            self.config = digest

    # -- the record --------------------------------------------------------
    def _record(self, state, counter):
        record = {'v': VERSION, 'store': self.store, 'epoch': self._epoch, 'node': self.node,
                  'node_id': self.node_id, 'boot': self.boot, 'door': self.door, 'api': self.api,
                  'state': state, 'counter': counter, 'h': _num(self.times.heartbeat),
                  't_stop': _num(self.times.stop), 't_io': _num(self.times.io),
                  'margin': _num(self.times.margin), 'config': self.config, 'product': self.product,
                  'from': self.came_from or {}, 'echo': dict(self._echo),
                  'beat_ms': {'last': round(self.beat_last_ms, 3), 'max': round(self.beat_max_ms, 3)}}
        if state == 'RELEASED' and self.to:
            record['to'] = self.to
        if self.drain:
            record['drain'] = dict(self.drain)
        if self.reply:
            record['reply'] = dict(self.reply)
        return encode_record(record)

    def _write(self, data):
        """Through the open handle; on a failure (or a closed handle) reopen
        by path once and write again.  True when one write succeeded."""
        if self._handle is not None and not self._handle.closed:
            try:
                self._handle.write(data)
                return True
            except (OSError, ValueError) as exc:
                self.last_error = f'{type(exc).__name__}: {exc}'
                self._handle.close()
        try:
            self.reopens += 1
            self._handle = rawio.open_record(self._path, direct_io=self.direct_io)
            self._handle.write(data)
            return True
        except OSError as exc:
            self.last_error = f'{type(exc).__name__}: {exc}'
            if self._handle is not None:
                self._handle.close()
            return False

    # -- acquire -------------------------------------------------------------
    def acquire(self, epoch, *, how=None, operator=None, expect=None, note=None):
        """Create epoch-N exclusively, state STARTING, counter 0.  Raises
        EpochTaken when epoch N (or a newer one) exists, StoreMismatch when
        a record or .etape-store-id names another store, LeaseError for a
        broken rule.  `how` says why (HOWS); by default it is "first" (no
        epoch before), "released" (the previous one was released) or
        "restart" (the previous one is this node's); another node's live
        epoch needs it said.  S6 (HA2_DESIGN 4.1): `expect` {epoch,
        node_id, counter}, the previous record as the operator's checks
        left it: any other (a counter that moved, another epoch, a record
        not whole) is HeldElsewhere and nothing is created; `note`, more
        keys for "from" (the take-over's powered_off, fenced, silence)."""
        with self._lock:
            if self._epoch is not None:
                raise LeaseError(f'THIS LEASE ALREADY HOLDS EPOCH {self._epoch}')
            if isinstance(epoch, bool) or not isinstance(epoch, int) or not 1 <= epoch <= MAX_EPOCH:
                raise LeaseError(f'EPOCH {epoch!r} IS NOT 1-{MAX_EPOCH}')
            if how is not None and how not in HOWS:
                raise LeaseError(f'HOW {how!r} IS NOT ONE OF {", ".join(HOWS)}')
            self.directory.mkdir(parents=True, exist_ok=True)
            epochs = list_epochs(self.directory)
            stored = read_store_id(self.directory)
            if stored is None and epochs:
                raise LeaseError('STORE ID MISSING WHILE EPOCHS EXIST')
            if stored is not None and stored != self.store:
                raise StoreMismatch(f'{STORE_ID_FILE} NAMES STORE {stored}, NOT {self.store}')
            if epochs and epochs[-1] >= epoch:
                raise EpochTaken(epoch, f'EPOCH {epoch} IS TAKEN (NEWEST {epochs[-1]})', by_create=False)
            self.came_from = self._origin(epochs, how, operator, expect, note)
            t0 = self._clock()
            self._epoch, self._path = epoch, epoch_path(self.directory, epoch)
            self.state = 'STARTING'
            try:
                self._handle = rawio.create_exclusive(self._path, self._record('STARTING', 0),
                                                      direct_io=self.direct_io)
            except FileExistsError:
                self._epoch = self._path = self.state = None
                raise EpochTaken(epoch, f'EPOCH {epoch} IS TAKEN (EXCLUSIVE CREATE)', by_create=True) from None
            except BaseException:
                self._epoch = self._path = self.state = None
                raise
            self.counter = 0
            self.renewed_at = t0
            self._deadline = t0 + self.times.stop
            newer = [e for e in list_epochs(self.directory) if e > epoch]
            if newer:
                # A stale view let this process create an epoch below a newer
                # one: mark it released (nothing was written under it) and go.
                self.superseded_by = max(newer)
                self._finish('RELEASED')
                raise EpochTaken(epoch, f'EPOCH {epoch} IS OLDER THAN EPOCH {max(newer)}', by_create=False,
                                 created=True)
            self.prune()
            return decode_record(self._record('STARTING', 0))

    def _origin(self, epochs, how, operator, expect=None, note=None):
        before = epochs[-1] if epochs else None
        previous = None
        if before is not None:
            seen = look_epoch(self.directory, before, direct_io=self.direct_io, clock=self._clock)
            if seen.record is not None and seen.record['store'] != self.store:
                raise StoreMismatch(f'EPOCH {before} NAMES STORE {seen.record["store"]}, NOT {self.store}')
            previous = seen.record
        if expect is not None:
            # S6: the epoch the operator's checks saw silent, unchanged.
            found = ('NONE' if before is None else f'EPOCH {before} NOT WHOLE' if previous is None
                     else f'EPOCH {before} COUNTER {previous["counter"]} {previous["state"]}')
            if (before != expect.get('epoch') or previous is None
                    or previous['node_id'] != expect.get('node_id')
                    or previous['counter'] != expect.get('counter')
                    or previous['state'] == 'RELEASED'):
                raise HeldElsewhere(f'THE LEASE CHANGED SINCE THE TAKE-OVER\'S CHECKS (EPOCH '
                                    f'{expect.get("epoch")} COUNTER {expect.get("counter")}, NOW '
                                    f'{found})')
        if how is None:
            if before is None:
                how = 'first'
            elif previous is not None and previous['state'] == 'RELEASED':
                how = 'released'
            elif previous is not None and previous['node_id'] == self.node_id:
                how = 'restart'
            else:
                holder = previous['node'] if previous else 'UNKNOWN (RECORD NOT WHOLE)'
                raise HeldElsewhere(f'EPOCH {before} IS HELD BY {holder}: THE TAKE-OVER MUST SAY HOW')
        origin = {'epoch': before or 0, 'node': previous['node'] if previous else '', 'how': how}
        if operator:
            origin['operator'] = str(operator)
        for key, value in (note or {}).items():
            origin.setdefault(key, value)
        return origin

    # -- renew ----------------------------------------------------------------
    def renew(self, echo=False):
        """Counter + 1, rewritten at offset 0.  True on success: the deadline
        moves to (clock() at this renewal's start) + T_stop.  A permit that
        has lapsed stays lapsed: nothing is written, False."""
        with self._lock:
            if self._epoch is None or self.released:
                raise LeaseError('NO EPOCH IS HELD')
            if self.lapsed or self._clock() >= self._deadline:
                self.lapsed = True
                return False
            if echo:
                self.read_echo()
            t0 = self._clock()
            if t0 >= self._deadline:
                self.lapsed = True
                return False
            ok = self._write(self._record(self.state, self.counter + 1))
            ms = (self._clock() - t0) * 1000
            self.beat_last_ms = ms
            self.beat_max_ms = max(self.beat_max_ms, ms)
            if ms > self.times.stop * 500:
                self.late += 1
                logging.warning('ETAPE HA: LEASE RENEWAL TOOK %d MS', ms)
            if not ok:
                self.failures += 1
                return False
            self.counter += 1
            self.renewed_at = t0
            self._deadline = t0 + self.times.stop
            return True

    def superseded(self):
        """The newer epoch, or None: an open of epoch-(N+1) by name, then a
        listing for any epoch above N."""
        if self._epoch is None:
            return None
        try:
            rawio.read_record(epoch_path(self.directory, self._epoch + 1), direct_io=self.direct_io)
            return self._epoch + 1
        except FileNotFoundError:
            pass
        except OSError:
            pass                       # not readable now: the listing decides
        try:
            newer = [e for e in list_epochs(self.directory) if e > self._epoch]
        except OSError as exc:
            self.last_error = f'LISTING: {exc}'
            return None                # no evidence of a newer epoch
        return max(newer) if newer else None

    def set_state(self, state):
        """STARTING -> HELD, HELD <-> DRAINING, written at once (a renewal).
        RELEASED only through release()."""
        with self._lock:
            if state not in STATES or state == 'RELEASED':
                raise LeaseError(f'STATE {state!r} IS NOT SET HERE (RELEASED IS release())')
            if state != self.state and (self.state, state) not in _TRANSITIONS:
                raise LeaseError(f'STATE {self.state} CANNOT BECOME {state}')
            self.state = state
            return self.renew()

    def release(self, to=None):
        """The last write: state RELEASED (with "to", a hint), then the
        handle is closed and the permit ends.  Refused, with nothing
        written, after a lapse or when a newer epoch exists: a released
        epoch tells the others nothing is pending, which a lapsed holder
        cannot promise."""
        self.stop()
        with self._lock:
            if self._epoch is None or self.released:
                return
            if self.lapsed or self._clock() >= self._deadline:
                self.lapsed = True
                self._drop()
                raise LeaseError(f'THE PERMIT OF EPOCH {self._epoch} LAPSED: NOT RELEASED')
            newer = self.superseded()
            if newer:
                self.superseded_by = newer
                self._drop()
                raise LeaseError(f'EPOCH {self._epoch} IS SUPERSEDED BY EPOCH {newer}: NOT RELEASED')
            self.to = check_node(to) if to else None
            if not self._finish('RELEASED'):
                raise LeaseError(f'RELEASED NOT WRITTEN FOR EPOCH {self._epoch}: {self.last_error}')

    def _finish(self, state):
        ok = self._write(self._record(state, self.counter + 1))
        if ok:
            self.counter += 1
            self.state = state
        self._drop()
        return ok

    def _drop(self):
        self._deadline = -math.inf
        self.released = True
        if self._handle is not None:
            self._handle.close()

    def close(self):
        """End without a last write (a crash, or exit 76): the handle is
        closed, the record stays as it was, the permit ends here."""
        self._stop.set()
        with self._lock:
            self._deadline = -math.inf
            if self._handle is not None:
                self._handle.close()

    # -- the echo and the history -------------------------------------------
    def read_echo(self):
        """Copy the nonce of every ask-* record into the echo; a torn one
        keeps the nonce read before it, a missing one is dropped."""
        try:
            asks = read_asks(self.directory, direct_io=self.direct_io, clock=self._clock)
        except OSError as exc:
            self.last_error = f'ECHO: {exc}'
            return self._echo
        echo = {}
        now = self._clock()
        for node, seen in sorted(asks.items()):
            if node == self.node or len(echo) >= MAX_ECHO_NODES:
                continue
            if seen.record is not None:
                echo[node] = seen.record['nonce']
                self._saw_ask(node, seen.record, now)
            elif node in self._echo and (seen.torn or seen.error):
                echo[node] = self._echo[node]
        self._echo = echo
        return echo

    def _saw_ask(self, node, record, now):
        """S5: a standby is fresh when this holder saw its nonce change (a
        nonce seen only once may be a dead node's last one)."""
        last = self.asks_seen.get(node)
        changed = None if last is None else (
            now if last['nonce'] != record['nonce'] else last['changed'])
        # A new one each time: fresh_standbys() reads it without the lock.
        self.asks_seen = {**self.asks_seen, node: {
            'nonce': record['nonce'], 'state': record['state'], 'door': record.get('door', ''),
            'changed': changed}}

    def fresh_standbys(self, within):
        """S5 (HA2_DESIGN 5): the nodes whose ask-<NODE> says STANDBY and
        whose nonce changed within `within` seconds on this clock, the
        freshest first.  A node that says MAINTENANCE or ABSTAIN (review of
        S5, F1: it would not take the epoch) is none.  D257: without the
        lock, which renew() has for as long as the record's write takes: the
        page of the holder asks this."""
        now = self._clock()
        seen = [(now - ask['changed'], node) for node, ask in self.asks_seen.items()
                if ask['state'] == 'STANDBY' and ask['changed'] is not None
                and now - ask['changed'] <= within and node != self.node]
        return [node for _, node in sorted(seen)]

    def publish(self):
        """S5: write the record now (a renewal), so that the nodes read the
        drain or the reply at their next look.  False when nothing was
        written (a lapse, a failed write, no epoch)."""
        try:
            return self.renew()
        except LeaseError:
            return False

    def prune(self):
        """Remove the epochs older than the newest `keep` (never this one or
        a newer one).  Returns the epochs removed."""
        if not self.keep:
            return []
        removed = []
        epochs = list_epochs(self.directory)
        for epoch in epochs[:-self.keep] if len(epochs) > self.keep else []:
            if self._epoch is not None and epoch >= self._epoch:
                continue
            try:
                os.remove(epoch_path(self.directory, epoch))
                removed.append(epoch)
            except FileNotFoundError:
                pass
            except OSError as exc:
                logging.warning('ETAPE HA: EPOCH %d NOT REMOVED: %s', epoch, exc)
        return removed

    # -- the thread etape-lease ----------------------------------------------
    def beat(self):
        """One beat: look for a newer epoch, read the echo, renew."""
        newer = self.superseded()
        if newer:
            self.superseded_by = newer
            return False
        return self.renew(echo=True)

    def start(self, on_superseded=None, on_lapse=None):
        """Beat every H in a daemon thread `etape-lease`.  `on_superseded(
        reason)` and `on_lapse(reason)` are called once, from that thread,
        which then ends."""
        if self._thread is not None:
            raise LeaseError('THE LEASE THREAD IS RUNNING')
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(on_superseded, on_lapse),
                                        name='etape-lease', daemon=True)
        self._thread.start()

    def _run(self, on_superseded, on_lapse):
        next_at = self.renewed_at if self.renewed_at is not None else self._clock()
        while not self._stop.is_set():
            next_at += self.times.heartbeat
            wait = next_at - self._clock()
            if wait > 0:
                if self._stop.wait(wait):
                    break
            else:
                next_at = self._clock()
            try:
                self.beat()
            except LeaseError:
                break                  # released or closed under the thread
            except Exception as exc:   # never let the beat thread die quietly:
                self.last_error = f'BEAT: {type(exc).__name__}: {exc}'   # no renewal = a lapse
                logging.warning('ETAPE HA: LEASE BEAT FAILED: %s', self.last_error)
            if self.superseded_by:
                if on_superseded:
                    on_superseded(f'SUPERSEDED BY EPOCH {self.superseded_by}')
                break
            if self.lapsed:
                if on_lapse:
                    on_lapse(f'LEASE OF EPOCH {self._epoch} NOT RENEWED FOR {self.times.stop:g} S')
                break

    def stop(self, timeout=None):
        """Stop the beat thread (wait at most `timeout`, default H + 1 s)."""
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(self.times.heartbeat + 1.0 if timeout is None else timeout)

    def __repr__(self):
        return (f'<Lease {self.node} epoch={self._epoch} state={self.state} counter={self.counter} '
                f'remaining={self.remaining():.3f}>')


# --------------------------------------------------------------------------
# The standby
# --------------------------------------------------------------------------

class Standby:
    """A standby's ask-<NODE>: a new nonce each write, and the echo of it in
    the holder's record, with its latency on this node's clock."""

    KEEP_NONCES = 8

    def __init__(self, directory, *, node, node_id, door='', direct_io=True, clock=_system_clock):
        self.directory = Path(directory)
        self.node = check_node(node)
        if not isinstance(node_id, str) or not node_id:
            raise LeaseError('"node_id" IS EMPTY')
        self.node_id = node_id
        self.door = door
        self.direct_io = direct_io
        self._clock = clock
        self._path = ask_path(self.directory, node)
        self._handle = None
        self._pending = {}               # nonce -> clock() at the start of its write
        self.nonce = None
        self.latencies = []              # seconds, one per nonce seen echoed
        self.last_error = None

    def ask(self, state='STANDBY', sees=None):
        """Write ask-<NODE> with a new nonce; returns the nonce."""
        if state not in ASK_STATES:
            raise LeaseError(f'ASK STATE {state!r}')
        nonce = secrets.token_hex(8)
        data = encode_record({'v': VERSION, 'node': self.node, 'node_id': self.node_id, 'door': self.door,
                              'nonce': nonce, 'sees': dict(sees or {}), 'state': state})
        self.directory.mkdir(parents=True, exist_ok=True)
        t0 = self._clock()
        try:
            if self._handle is None or self._handle.closed:
                self._handle = rawio.open_record(self._path, create=True, direct_io=self.direct_io)
            self._handle.write(data)
        except (OSError, ValueError) as exc:
            self.last_error = f'{type(exc).__name__}: {exc}'
            if self._handle is not None:
                self._handle.close()
            self._handle = rawio.open_record(self._path, create=True, direct_io=self.direct_io)
            self._handle.write(data)
        self._pending[nonce] = t0
        while len(self._pending) > self.KEEP_NONCES:
            self._pending.pop(next(iter(self._pending)))
        self.nonce = nonce
        return nonce

    def check_echo(self, seen=None):
        """Read the newest epoch (or use `seen`); when its echo carries one
        of this node's nonces, the seconds from that nonce's write to now
        (recorded once per nonce), else None."""
        seen = seen or look_newest(self.directory, direct_io=self.direct_io, clock=self._clock)
        if seen.record is None:
            return None
        echoed = seen.record['echo'].get(self.node)
        if echoed not in self._pending:
            return None
        latency = (seen.at or self._clock()) - self._pending[echoed]
        for nonce in list(self._pending):          # this one and every older one
            del self._pending[nonce]
            if nonce == echoed:
                break
        self.latencies.append(latency)
        return latency

    def qualified(self, times):
        """The last echo within 2H + 2 s (HA2_DESIGN 1.6)."""
        return bool(self.latencies) and self.latencies[-1] <= 2 * times.heartbeat + 2.0

    def waiting(self, until=None):
        """S4: the seconds the oldest nonce not echoed yet has waited (0.0
        with none): a nonce older than 2H + 2 s is as late as an echo that
        took that long.  D115 (#388): `until`, the clock() of the holder's
        last renewal this node saw, ends the wait there: a holder that
        stopped renewing echoes nothing, and its silence says nothing about
        the store's reads (HA2_DESIGN 1.6: the echoes seen while the holder
        renews)."""
        if not self._pending:
            return 0.0
        end = self._clock() if until is None else min(self._clock(), until)
        return max(0.0, end - min(self._pending.values()))

    def close(self):
        if self._handle is not None:
            self._handle.close()


# --------------------------------------------------------------------------
# The command line
# --------------------------------------------------------------------------

def _times_for(record, config):
    if config:
        data = json.loads(reading.read_text(config))
        ha = data.get('ha', data) if isinstance(data, dict) else data
        return Times.from_ha(ha), f'CONFIGURATION {config}'
    if record is not None:
        return Times.from_record(record), f'RECORD OF EPOCH {record["epoch"]}'
    return Times(), 'DEFAULTS'


def _show(args):
    directory = resolve_directory(args.directory)
    direct_io = not args.buffered
    out = {'directory': str(directory), 'warnings': []}
    try:
        out['store_id'] = read_store_id(directory)
    except LeaseError as exc:
        out['store_id'] = None
        out['warnings'].append(str(exc))
    epochs = list_epochs(directory)
    out['epochs'] = epochs
    if out['store_id'] is None and epochs:
        out['warnings'].append('STORE ID MISSING WHILE EPOCHS EXIST')
    seen = look_newest(directory, direct_io=direct_io)
    record = seen.record
    if seen.epoch is not None and record is None:
        out['warnings'].append(f'EPOCH {seen.epoch}: {"TORN" if seen.torn else "UNREADABLE"}: {seen.error}')
    if record is not None and out['store_id'] and record['store'] != out['store_id']:
        out['warnings'].append(f'EPOCH {seen.epoch} NAMES STORE {record["store"]}, NOT {out["store_id"]}')
    watch = None
    if record is not None and record['state'] != 'RELEASED':
        seconds = args.watch if args.watch is not None else float(record['h']) + 1.0
        watch = watch_counter(directory, seconds, interval=0.1, direct_io=direct_io)
        if watch['record'] is not None:
            record = watch['record']
            seen.epoch = watch['epoch']
    out['newest'] = seen.epoch
    out['record'] = record
    if watch is not None:
        out['watch'] = {k: watch[k] for k in ('seconds', 'advances', 'changes', 'silence', 'first', 'last',
                                              'torn')}
    asks = read_asks(directory, direct_io=direct_io)
    out['asks'] = {}
    for node, ask in asks.items():
        entry = {'torn': ask.torn, 'error': ask.error, 'record': ask.record}
        if ask.record is not None and record is not None:
            entry['echoed'] = record['echo'].get(node) == ask.record['nonce']
        out['asks'][node] = entry
    if args.json:
        print(json.dumps(out, indent=1))
        return 0
    print(f'LEASE DIRECTORY  {directory}')
    print(f'STORE ID         {out["store_id"] or "MISSING"}')
    print(f'EPOCHS           {", ".join(map(str, epochs)) or "NONE"}')
    if record is None:
        print(f'NEWEST EPOCH     {seen.epoch if seen.epoch is not None else "NONE"}')
    else:
        print(f'NEWEST EPOCH     {seen.epoch}')
        print(f'  HOLDER         {record["node"]} (node_id {record["node_id"]}, boot {record.get("boot", "")})')
        print(f'  STATE          {record["state"]}')
        print(f'  COUNTER        {record["counter"]}')
        if watch is not None:
            if watch['advances']:
                print(f'  AGE            {watch["silence"]:.1f} S ON THIS CLOCK '
                      f'(THE COUNTER CHANGED {watch["changes"]} TIMES IN {watch["seconds"]:g} S)')
            else:
                print(f'  AGE            >= {watch["silence"]:.1f} S ON THIS CLOCK '
                      f'(NO CHANGE IN {watch["seconds"]:g} S)')
        else:
            print('  AGE            (RELEASED: NOT WATCHED)')
        try:
            times = Times.from_record(record)
            print(f'  TIMES          {times.describe()}')
        except LeaseError as exc:
            print(f'  TIMES          {exc}')
        came = record['from']
        if came:
            text = f'EPOCH {came.get("epoch")} NODE {came.get("node") or "-"} HOW {came.get("how")}'
            if came.get('operator'):
                text += f' OPERATOR {came["operator"]}'
            if came.get('how') == 'operator':           # S6: what the operator stated
                text += (' FENCED' if came.get('fenced') else ' POWERED OFF' if came.get('powered_off')
                         else f' SILENT {came.get("silence")} S')
            print(f'  FROM           {text}')
        if record.get('to'):
            print(f'  TO             {record["to"]}')
        drain = record.get('drain')
        if isinstance(drain, dict):             # S5: the holder's drain
            print(f'  DRAIN          {drain.get("state")}: {drain.get("answer")}, '
                  f'{drain.get("tries")} TRIES, {drain.get("mounted")} MOUNTED, '
                  f'{drain.get("left")} S LEFT')
        print(f'  DOOR / API     {record.get("door") or "-"} / {record.get("api") or "-"}')
        print(f'  CONFIG         {record.get("config") or "-"}  PRODUCT {record.get("product") or "-"}')
        beat = record['beat_ms']
        print(f'  BEAT MS        LAST {beat.get("last")} MAX {beat.get("max")}')
        echo = record['echo']
        print(f'  ECHO           {", ".join(f"{k}={v}" for k, v in sorted(echo.items())) or "NONE"}')
    print(f'ASK RECORDS      {len(asks) or "NONE"}')
    for node, entry in out['asks'].items():
        ask = entry['record']
        if ask is None:
            print(f'  {node:<8} {"TORN" if entry["torn"] else "UNREADABLE"}: {entry["error"]}')
            continue
        echoed = {True: 'ECHOED', False: 'NOT ECHOED'}.get(entry.get('echoed'), '-')
        sees = ask['sees']
        print(f'  {node:<8} {ask["state"]:<11} NONCE {ask["nonce"]} {echoed:<10} DOOR {ask.get("door") or "-"} '
              f'SEES EPOCH {sees.get("epoch", "-")} COUNTER {sees.get("counter", "-")}')
    for text in out['warnings']:
        print(f'WARNING          {text}')
    return 0


def _check(args):
    directory = resolve_directory(args.directory)
    direct_io = not args.buffered
    out = {'directory': str(directory), 'ok': True}
    probe_dir = directory if directory.is_dir() else directory.parent
    io = rawio.check_directory(probe_dir, direct_io=direct_io)
    out['io'] = io
    if not io['ok']:
        out['ok'] = False
    first = look_newest(directory, direct_io=direct_io)
    try:
        times, source = _times_for(first.record, args.config)
        out['rule'] = {'ok': True, 'source': source, 'h': times.heartbeat, 't_stop': times.stop,
                       't_io': times.io, 'margin': times.margin, 't_take': times.take, 'rule': times.rule}
    except (LeaseError, OSError, ValueError) as exc:
        times, source = Times(), 'DEFAULTS'
        out['rule'] = {'ok': False, 'error': str(exc)}
        out['ok'] = False
    seconds = args.seconds if args.seconds is not None else 2 * times.heartbeat + 1.0
    if first.epoch is None:
        out['holder'] = {'verdict': 'NO EPOCH'}
    else:
        watch = watch_counter(directory, seconds, interval=0.1, direct_io=direct_io)
        record = watch['record']
        if record is None:
            verdict = 'UNREADABLE'
        elif record['state'] == 'RELEASED':
            verdict = 'RELEASED'
        elif watch['advances']:
            verdict = 'ADVANCES'
        else:
            verdict = 'STILL'
        out['holder'] = {'verdict': verdict, **{k: watch[k] for k in ('epoch', 'node', 'state', 'first', 'last',
                                                                     'changes', 'silence', 'seconds', 'reads',
                                                                     'torn', 'errors')}}
        if record is not None:
            out['holder']['beat_ms'] = record['beat_ms']
    if args.json:
        print(json.dumps(out, indent=1))
        return 0 if out['ok'] else 2
    if io['ok']:
        print(f'UNBUFFERED I/O   {"OK" if direct_io else "OK (BUFFERED, --buffered)"} '
              f'(CREATE {io["create_ms"]} MS, WRITE {io["write_ms"]} MS, READ {io["read_ms"]} MS) IN {probe_dir}')
    else:
        print(f'UNBUFFERED I/O   NOT OK IN {probe_dir}: {io["error"]}')
    rule = out['rule']
    if rule['ok']:
        print(f'T_TAKE RULE      OK: T_TAKE {rule["t_take"]:g} S >= T_STOP {rule["t_stop"]:g} + T_IO {rule["t_io"]:g} '
              f'+ MARGIN {rule["margin"]:g} = {rule["rule"]:g} S, H {rule["h"]:g} S ({rule["source"]})')
    else:
        print(f'T_TAKE RULE      NOT OK: {rule["error"]}')
    holder = out['holder']
    verdict = holder['verdict']
    if verdict == 'NO EPOCH':
        print('HOLDER           NO EPOCH IN THE DIRECTORY')
    elif verdict == 'UNREADABLE':
        print(f'HOLDER           NEWEST EPOCH NOT READABLE ({holder["torn"]} TORN READS) {holder["errors"]}')
    else:
        text = {'ADVANCES': f'COUNTER ADVANCES ({holder["first"]} -> {holder["last"]} IN {holder["seconds"]:g} S, '
                            f'{holder["changes"]} CHANGES)',
                'STILL': f'COUNTER STILL AT {holder["last"]} FOR {holder["silence"]:.1f} S ON THIS CLOCK',
                'RELEASED': 'RELEASED'}[verdict]
        print(f'HOLDER           {holder["node"]} EPOCH {holder["epoch"]} {holder["state"]}: {text}')
        reads = holder['reads']
        if reads.get('n'):
            print(f'READS            {reads["n"]} FRESH READS, P50 {reads["p50"]} MS, MAX {reads["max"]} MS, '
                  f'{holder["torn"]} TORN')
        beat = holder.get('beat_ms') or {}
        if beat:
            print(f'BEAT (HOLDER)    LAST {beat.get("last")} MS, MAX {beat.get("max")} MS '
                  f'(A STORAGE QUALIFIES UNDER T_STOP / 4 = {times.stop * 250:g} MS AT P99.9)')
    print(f'RESULT           {"OK" if out["ok"] else "NOT OK"}')
    return 0 if out['ok'] else 2


def main(argv=None):
    parser = argparse.ArgumentParser(prog='per_drive_lease.py', description='The ETAPE lease.')
    sub = parser.add_subparsers(dest='command', required=True)
    show = sub.add_parser('show', help='the newest epoch, its holder, state, counter, age, and the ask-* records')
    show.add_argument('directory')
    show.add_argument('--watch', type=float, help='seconds to watch the counter (default H + 1)')
    show.add_argument('--buffered', action='store_true', help='plain buffered reads (a local-disk test only)')
    show.add_argument('--json', action='store_true')
    check = sub.add_parser('check', help='does the counter advance over 2H + 1 s; the T_take rule; '
                                         'does unbuffered I/O work here')
    check.add_argument('directory')
    check.add_argument('--seconds', type=float, help='seconds to watch (default 2H + 1)')
    check.add_argument('--config', help='a configuration file: its "ha" object gives the times')
    check.add_argument('--buffered', action='store_true', help='plain buffered I/O (a local-disk test only)')
    check.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    if not Path(args.directory).exists():
        parser.error(f'{args.directory} does not exist')
    return _show(args) if args.command == 'show' else _check(args)


if __name__ == '__main__':
    sys.exit(main())
