"""Design 103 phase 2, step S5 (HA2_DESIGN 5, SRV-04): the drain and the
planned release, the server's side.

A holder hands its epoch over in order only at a quiet instant: no volume
mounted in any library.  The drain (POST /api/v1/ha/drain of the server's
management API, or its node's command on the pipe, per_drive_node.py
drain) writes DRAINING in the record and, while service goes on (mounts
included), tries the quiet instant every TRY_EVERY seconds until its
deadline:

- it closes the MNTS admission (Admission): a MNTS that arrives waits in
  its worker, as for a volume held for maintenance (per_drive_ownership
  OwnershipCatalog.mount);
- it looks at every library's catalog: a live session with a volume, or a
  MNTS past the admission, is a volume mounted; then admission opens again
  (the waiting MNTS go on: the wait was milliseconds) and it tries again;
  `hold_seconds` (at most MAX_HOLD) keeps admission closed that long first,
  waiting for the last unloads;
- none mounted: the release.  The admission ends for good (a MNTS that
  waits or comes is HandOver: its session drops with no answer, and z/OS
  retries the mount on a new session, which the next holder serves); the
  record says the drain is RELEASING (the doors hold new lines from then
  on); RELEASE_GRACE seconds later the server stops in order (sessions
  closed with nothing mounted, so no ledger is written; the Keeper and
  the scrub save under the permit); then the lease's last write is
  RELEASED with "to", the freshest standby (Holder.release, the rule of
  the review of S3, F2: RELEASED only when no writer is left, else exit
  76); exit 0.

At the deadline the answer is DRAIN: n VOLUMES STILL MOUNTED and the state
goes back to HELD (the user's decision D3: the operator then forces or
waits).  The forced release (release --force) is the release at once,
without the quiet instant: the sessions with a volume are closed by the
stop, a writer's volume retained (ERA 47 in z/OS), a reader's CLEAN.

A drain is refused NO STANDBY NODE TO HAND OVER TO when no ask-<NODE>
says STANDBY with a nonce that changed in the last FRESH_STANDBY seconds,
unless it stops the service ("stop": true; release without --force).

Review of S5, F1: the standbys are looked at again at the quiet instant.
A drain without stop that finds it with no fresh STANDBY does not release
(nobody would take the epoch): admission opens, its answer says DRAINING -
NO STANDBY NODE TO HAND OVER TO, and the tries go on; at the deadline the
answer is DRAIN: NO STANDBY NODE TO HAND OVER TO and the state HELD again.
A node in its abstention, one that gave up, or one in maintenance says
ABSTAIN or MAINTENANCE in its ask, never STANDBY (per_drive_node.py).
"""
import contextlib
import logging
import os
import threading
import time

from per_drive_clock import clock as _system_clock
import per_drive_lab
from per_drive_protocol import CONTROL_DEVICE
from per_drive_times import utc_stamp

TRY_EVERY = 1.0             # seconds between two tries of the quiet instant
LOOK_EVERY = 0.1            # seconds between two looks within a hold
MAX_HOLD = 10.0             # hold_seconds, at most
DEFAULT_DEADLINE = 600.0
MAX_DEADLINE = 86400.0
FRESH_STANDBY = 15.0        # a standby whose nonce changed within this many seconds
RELEASE_GRACE = 1.5         # seconds from RELEASING in the record to the stop
ADMISSION_WAIT = 30.0       # a MNTS never waits at a closed admission longer
VOLUMES_SHOWN = 32
# Lab tests only: the grace above, in seconds.
TEST_GRACE = 'ETAPE_TEST_RELEASE_GRACE'
NO_STANDBY = 'NO STANDBY NODE TO HAND OVER TO'
WAITING_STANDBY = f'DRAINING - {NO_STANDBY}'     # review of S5, F1: quiet, nobody to take it
HANDED_OVER = 'ETAPE HA: THE SERVER HANDS ITS EPOCH OVER - SESSION DROPPED'
DRAIN_KEYS = {'deadline_seconds', 'hold_seconds', 'stop'}
RELEASE_KEYS = {'force', 'maintenance', 'deadline_seconds', 'hold_seconds'}


class HandOver(OSError):
    """A MNTS at an admission that ended: never answered to z/OS (a status
    would be a refusal), the worker's exception drops the session."""


class DrainRefused(Exception):
    """A drain or a release not started; the text is the operator's."""


def drain_fields(body, release=False):
    """(deadline_seconds, hold_seconds, stop, force) of a request body;
    ValueError for one that is not."""
    body = {} if body is None else body
    if not isinstance(body, dict):
        raise ValueError('The body is a JSON object')
    keys = RELEASE_KEYS if release else DRAIN_KEYS
    unknown = sorted(set(body) - keys)
    if unknown:
        raise ValueError(f'Unknown keys: {", ".join(unknown)} (known: {", ".join(sorted(keys))})')
    deadline = body.get('deadline_seconds', DEFAULT_DEADLINE)
    hold = body.get('hold_seconds', 0)
    for name, value, low, high in (('deadline_seconds', deadline, 1, MAX_DEADLINE),
                                   ('hold_seconds', hold, 0, MAX_HOLD)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise ValueError(f'{name} is a number from {low:g} to {high:g}')
    flags = {}
    for name in ('stop', 'force', 'maintenance'):
        value = body.get(name, False)
        if not isinstance(value, bool):
            raise ValueError(f'{name} is true or false')
        flags[name] = value
    if release and flags['maintenance']:
        raise ValueError("maintenance is the node's (per_drive_node.py release --maintenance)")
    return float(deadline), float(hold), (flags['stop'] or release), flags['force']


class Admission:
    """The MNTS admission of one server (every library): open; closed (an
    arriving MNTS waits in its worker); or ended (it raises HandOver).
    `inside` counts the MNTS past it: a drain counts them as mounted."""

    def __init__(self, wait=ADMISSION_WAIT, text=HANDED_OVER):
        self.text = text            # of the HandOver
        self._condition = threading.Condition()
        self.wait_bound = wait
        self.closed = False
        self.ended = None
        self.inside = 0
        self.waiting = 0
        self.held = 0               # MNTS that waited, in all

    @contextlib.contextmanager
    def entered(self):
        with self._condition:
            if self.closed and self.ended is None:
                self.waiting += 1
                self.held += 1
                end = time.monotonic() + self.wait_bound
                try:
                    while self.closed and self.ended is None:
                        left = end - time.monotonic()
                        if left <= 0:
                            raise HandOver(f'{self.text} (THE ADMISSION STAYED CLOSED '
                                           f'{self.wait_bound:g} S)')
                        self._condition.wait(left)
                finally:
                    self.waiting -= 1
            if self.ended is not None:
                raise HandOver(f'{self.text} ({self.ended})')
            self.inside += 1
        try:
            yield
        finally:
            with self._condition:
                self.inside -= 1
                self._condition.notify_all()

    def close(self):
        with self._condition:
            self.closed = True

    def open(self):
        with self._condition:
            if self.ended is None:
                self.closed = False
                self._condition.notify_all()

    def end(self, reason):
        with self._condition:
            self.ended = str(reason)
            self.closed = True
            self._condition.notify_all()

    def busy(self):
        with self._condition:
            return self.inside

    def describe(self):
        with self._condition:
            return {'closed': self.closed, 'ended': self.ended, 'inside': self.inside,
                    'waiting': self.waiting, 'held': self.held}


class Drain:
    """The server's drain: one at a time, a thread etape-drain while it
    tries the quiet instant.  `holder` is the per_drive_ha.Holder (its
    lease and release_to), `router` the LibraryRouter (its stores'
    catalogs), `stop` the server's stop event."""

    def __init__(self, holder, router, stop, admission, emit=None, journal=None,
                 clock=_system_clock, grace=None, try_every=TRY_EVERY):
        self.holder = holder
        self.router = router
        self.stop = stop
        self.admission = admission
        self.emit = emit or (lambda event: None)
        self.journal = journal
        self._clock = clock
        if grace is None:
            text = per_drive_lab.get(TEST_GRACE)
            grace = float(text) if text else RELEASE_GRACE
        self.grace = grace
        self.try_every = try_every
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self.status = None              # the current (or last) drain
        self.thread = None
        self.releasing = False
        self.closed = False
        self._end = None

    def close(self, bound=5.0):
        """The server stops (any stop): a drain still trying ends where it
        is, nothing written (the stop releases the epoch, or fences)."""
        with self._lock:
            self.closed = True
        self._wake.set()
        thread = self.thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(bound)

    @property
    def lease(self):
        return self.holder.lease

    # -- what is mounted -----------------------------------------------
    def mounted(self):
        """[(system, device, volume)] of the live sessions with a volume, in
        every library."""
        found = []
        for store in self.router.stores():
            catalog = getattr(store, 'catalog', None)
            if catalog is None:
                continue
            for system, device, volume in catalog.sessions():
                if volume is not None and device != CONTROL_DEVICE:
                    found.append((system, device, volume))
        return found

    def _busy(self):
        """(count, volumes): the volumes mounted, or the MNTS past the
        admission when there is none yet.  Those are read first: one that ends
        between the two reads is then in the catalog.  One still inside may be
        there already: it is one volume, not two."""
        inside = self.admission.busy()
        volumes = self.mounted()
        return len(volumes) or inside, volumes

    # -- the record's view -----------------------------------------------
    def _publish(self, write=False):
        """The drain as the record carries it (the nodes read it); written
        at the next beat, or now."""
        status = self.status
        if status is None:
            return
        view = {key: status[key] for key in ('id', 'state', 'stop', 'force', 'tries', 'mounted',
                                             'deadline', 'hold', 'answer') if key in status}
        view['left'] = self._left()
        if status.get('to'):
            view['to'] = status['to']
        self.lease.drain = view                 # one assignment: the beat thread reads it whole
        if write:
            self.lease.publish()

    def _left(self):
        if self._end is None or self.status is None or self.status['state'] != 'RUNNING':
            return 0
        return round(max(0.0, self._end - self._clock()), 1)

    def describe(self):
        """D257: without the lock, which start() and the release have for as
        long as the record's write takes: the page of the holder asks this."""
        status = self.status
        return None if status is None else dict(status, left=self._left(),
                                                admission=self.admission.describe())

    # -- start -------------------------------------------------------------
    def start(self, deadline_seconds=DEFAULT_DEADLINE, hold_seconds=0.0, stop=False,
              origin='api', ident=None, force=False):
        """Start a drain (force: release at once).  The drain's status, or
        DrainRefused."""
        if force:
            return self.release_now(origin, ident)
        with self._lock:
            state = self.lease.state
            if self.releasing:
                raise DrainRefused('THE EPOCH IS BEING RELEASED')
            if state == 'DRAINING':     # (the thread of one that is over may live a moment more)
                raise DrainRefused('A DRAIN IS ALREADY RUNNING')
            if state != 'HELD':
                raise DrainRefused(f'THE EPOCH IS NOT HELD ({state})')
            fresh = self.lease.fresh_standbys(FRESH_STANDBY)
            if not stop and not fresh:
                raise DrainRefused(NO_STANDBY)
            self.status = self._new(ident, origin, deadline_seconds, hold_seconds, stop, False)
            self.status['standbys'] = fresh
            self._end = self._clock() + deadline_seconds
            self._publish()
            if origin == 'node':
                # The node's reply in the drain's first write: the release
                # (the thread, at once if nothing is mounted) writes no more
                # than RELEASED after the grace.
                self.lease.reply = {'id': self.status['id'], 'ok': True, 'text': 'DRAINING'}
            if not self.lease.set_state('DRAINING'):
                text = (f'DRAINING NOT WRITTEN FOR EPOCH {self.holder.epoch}: '
                        f'{self.lease.last_error}')
                self.status['state'] = 'FAILED'
                self.status['answer'] = 'DRAINING NOT WRITTEN IN THE RECORD'
                self._publish()
                if origin == 'node':
                    self.lease.reply = None     # command() writes the refusal
                # No drain runs: HELD again, or the next beat would write
                # DRAINING, and every later drain would be refused.
                self.lease.set_state('HELD')
                raise DrainRefused(text)
            self._wake.clear()
            self.thread = threading.Thread(target=self._run, args=(self.status['id'],),
                                           name='etape-drain', daemon=True)
            self.thread.start()
            status = dict(self.status)
            # Told under the lock, which its first try waits for: with nothing
            # mounted the release comes at once, and is told after this.
            logging.warning('ETAPE HA: EPOCH %d DRAINS (DEADLINE %g S, HOLD %g S%s)',
                            self.holder.epoch, deadline_seconds, hold_seconds,
                            ', STOP' if stop else '')
            self.emit({'event': 'ha_drain', 'epoch': self.holder.epoch, 'id': status['id'],
                       'deadline': deadline_seconds, 'hold': hold_seconds, 'stop': stop,
                       'origin': origin, 'standbys': status['standbys']})
            if origin == 'node':                # the API journals its own requests
                self._journal('ha.drain', status, 202, 'DRAINING')
        return status

    def _new(self, ident, origin, deadline, hold, stop, force):
        now = time.time()
        return {'id': ident or os.urandom(8).hex(), 'state': 'RUNNING', 'origin': origin,
                'epoch': self.holder.epoch, 'deadline': deadline, 'hold': hold, 'stop': stop,
                'force': force, 'started': utc_stamp(now), 'ends': utc_stamp(now + deadline),
                'tries': 0, 'mounted': None, 'volumes': [], 'answer': 'DRAINING', 'to': None}

    # -- the quiet instant (thread etape-drain) ---------------------------
    def _run(self, ident):
        try:
            self._tries(ident)
        except Exception as exc:                    # never a drain left with admission closed
            logging.exception('ETAPE HA: THE DRAIN FAILED')
            with self._lock:
                if self.releasing or self.status is None or self.status['id'] != ident:
                    return
                self.admission.open()
                self.status.update(state='FAILED', answer=f'DRAIN FAILED: {type(exc).__name__}')
                if self.closed:
                    return
                self._publish()
                try:
                    self.lease.set_state('HELD')
                except Exception:
                    logging.exception('ETAPE HA: HELD NOT WRITTEN AFTER THE DRAIN FAILED')

    def _tries(self, ident):
        while True:
            with self._lock:
                if self.releasing or self.status is None or self.status['id'] != ident:
                    return
                if self.closed:                     # the server stops: nothing more
                    self.admission.open()
                    self.status.update(state='STOPPED', answer='THE SERVER STOPPED')
                    return
                started = self._clock()
                if started >= self._end:
                    self._expire()
                    return
                self.status['tries'] += 1
                self.admission.close()
            count, volumes = self._busy()
            hold_end = min(started + self.status['hold'], self._end)
            while count and self._clock() < hold_end and not self.releasing and not self.closed:
                self._wake.wait(LOOK_EVERY)
                count, volumes = self._busy()
            with self._lock:
                if self.releasing:
                    return
                quiet = not count and not self.closed
                if quiet and self._release('DRAINED'):
                    return
                # Review of S5, F1: quiet, but no node would take the
                # epoch: no release; admission opens and the tries go on.
                self.admission.open()
                self.status['mounted'] = count
                self.status['volumes'] = [_name(v) for v in volumes[:VOLUMES_SHOWN]]
                if quiet:
                    self._no_standby()
                else:
                    self.status['answer'] = 'DRAINING'
                self._publish()
            # Admission stays open a whole try after a hold: the MNTS that
            # waited go on before it closes again.
            now = self._clock()
            left = max(started + self.try_every - now, self.try_every if self.status['hold'] else 0.0)
            if left > 0:
                self._wake.wait(left)

    def _no_standby(self):
        """Review of S5, F1: a try that found the quiet instant and no fresh
        standby (said when it starts to be so, not at every try)."""
        if self.status['answer'] == WAITING_STANDBY:
            return
        self.status['answer'] = WAITING_STANDBY
        logging.warning('ETAPE HA: EPOCH %d IS QUIET BUT %s - THE DRAIN GOES ON', self.holder.epoch,
                        NO_STANDBY)
        self.emit({'event': 'ha_drain_no_standby', 'epoch': self.holder.epoch,
                   'id': self.status['id'], 'tries': self.status['tries']})

    def _expire(self):
        count, volumes = self._busy()
        if count or self.status['stop'] or self.lease.fresh_standbys(FRESH_STANDBY):
            answer = f'DRAIN: {count} VOLUMES STILL MOUNTED'
        else:
            answer = f'DRAIN: {NO_STANDBY}'         # review of S5, F1
        self.admission.open()
        self.status.update(state='EXPIRED', answer=answer, mounted=count,
                           volumes=[_name(v) for v in volumes[:VOLUMES_SHOWN]])
        self._publish()
        if not self.lease.set_state('HELD'):
            logging.error('ETAPE HA: HELD NOT WRITTEN AFTER THE DRAIN: %s', self.lease.last_error)
        logging.warning('ETAPE HA: EPOCH %d STAYS HELD - %s', self.holder.epoch, answer)
        self.emit({'event': 'ha_drain_expired', 'epoch': self.holder.epoch,
                   'id': self.status['id'], 'mounted': count, 'tries': self.status['tries'],
                   'answer': answer})
        self._journal('ha.drain', self.status, 409, answer)

    # -- the release --------------------------------------------------------
    def release_now(self, origin='api', ident=None):
        """release --force: the release at once, without the quiet instant."""
        with self._lock:
            if self.releasing:
                return dict(self.status)
            state = self.lease.state
            if state not in ('HELD', 'DRAINING'):
                raise DrainRefused(f'THE EPOCH IS NOT HELD ({state})')
            if self.status is None or self.status['state'] != 'RUNNING':
                self.status = self._new(ident, origin, 0.0, 0.0, True, True)
            else:
                self.status.update(force=True, origin=origin)
            if origin == 'node' and ident:
                # The reply in the release's own write (RELEASING).
                self.lease.reply = {'id': ident, 'ok': True,
                                    'text': f'RELEASING EPOCH {self.holder.epoch} (FORCED)'}
            self._release('FORCED')
            status = dict(self.status)
        self._wake.set()
        if origin == 'node':
            self._journal('ha.release', status, 202, status['answer'])
        return status

    def _release(self, how):
        """Under the lock: the admission ends, RELEASING in the record, and
        the server's stop after the grace.  Review of S5, F1: the standbys
        are looked at again here; a drain that hands over (DRAINED, no
        stop) with none fresh releases nothing and returns False (the tries
        go on).  A forced release or a stop goes on without one."""
        fresh = self.lease.fresh_standbys(FRESH_STANDBY)
        if how == 'DRAINED' and not self.status['stop'] and not fresh:
            return False
        self.releasing = True
        try:
            self._tell_release(how, fresh[0] if fresh else None)
        except Exception:
            # The admission has ended, and it does not open again: a server
            # that went on would keep its epoch and drop every MNTS.
            logging.exception('ETAPE HA: THE RELEASE WAS NOT TOLD WHOLE - THE SERVER STOPS')
        timer = threading.Timer(self.grace, self.stop.set)
        timer.name = 'etape-release'
        timer.daemon = True
        timer.start()
        return True

    def _tell_release(self, how, to):
        """The admission ends; the release in the record, the log, the event
        and the journal."""
        epoch = self.holder.epoch
        self.admission.end(f'EPOCH {epoch} RELEASED')
        self.holder.release_to = to
        count, volumes = self._busy()
        answer = f'RELEASING EPOCH {epoch} TO {to or "NO NODE"} ({how})'
        self.status.update(state='RELEASING', answer=answer, to=to, how=how, mounted=count,
                           volumes=[_name(v) for v in volumes[:VOLUMES_SHOWN]])
        self._publish()
        written = (self.lease.set_state('DRAINING') if self.lease.state == 'HELD'
                   else self.lease.publish())
        if not written:
            logging.error('ETAPE HA: RELEASING NOT WRITTEN IN THE RECORD: %s', self.lease.last_error)
        logging.warning('ETAPE HA: EPOCH %d IS RELEASED TO %s (%s, %d VOLUMES MOUNTED) - THE '
                        'SERVER STOPS', epoch, to or 'NO NODE', how, count)
        self.emit({'event': 'ha_releasing', 'epoch': epoch, 'to': to, 'how': how,
                   'mounted': count, 'tries': self.status['tries'], 'id': self.status['id']})
        if how == 'DRAINED':
            self._journal('ha.drain', self.status, 200, answer)

    # -- the node's commands (the pipe) ------------------------------------
    def command(self, command):
        """One command of the node (per_drive_server.watch_parent): drain or
        release.  The reply goes in the record (the node reads it there)."""
        ident = command.get('id') if isinstance(command, dict) else None
        if not isinstance(ident, str) or not 1 <= len(ident) <= 32 or not ident.isalnum():
            logging.warning('ETAPE HA: A NODE COMMAND WITHOUT AN ID: %r', command)
            return None
        op = command.get('op')
        body = {k: v for k, v in command.items() if k not in ('op', 'id')}
        try:
            if op == 'drain':
                deadline, hold, stop, _ = drain_fields(body)
                status = self.start(deadline, hold, stop, origin='node', ident=ident)
            elif op == 'release':
                deadline, hold, _, force = drain_fields(body, release=True)
                status = (self.release_now('node', ident) if force else
                          self.start(deadline, hold, True, origin='node', ident=ident))
            else:
                raise DrainRefused(f'UNKNOWN COMMAND {op!r}')
        except (DrainRefused, ValueError) as exc:
            text = str(exc)
            self._reply(ident, False, text)
            self._journal(f'ha.{op}' if op in ('drain', 'release') else 'ha.command',
                          {'id': ident, 'origin': 'node', **body}, 409, text)
            return None
        self._reply(ident, True, status['answer'])
        return status

    def _reply(self, ident, ok, text):
        self.lease.reply = {'id': ident, 'ok': ok, 'text': str(text)[:120]}
        self.lease.publish()

    def _journal(self, path, status, code, result):
        if self.journal is None:
            return
        request = {k: status.get(k) for k in ('id', 'origin', 'deadline', 'hold', 'stop', 'force')
                   if k in status}
        try:
            self.journal.record({'operator': 'NODE' if status.get('origin') == 'node' else 'SERVER',
                                 'client': 'local', 'method': 'HA', 'path': path,
                                 'request': request, 'status': code, 'result': result})
        except Exception:
            logging.exception('ETAPE HA: %s not journalled', path)


def _name(entry):
    system, device, volume = entry
    return f'{volume}@{system + ":" if system else ""}{device:04X}'
