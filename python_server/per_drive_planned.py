"""Design 187: one server is restarted, or stopped, without failing a job.

per_drive_drain is the drain of two nodes: it hands the lease over.  Here there
is one server and no lease (no "ha"): it goes away and it, or a newer one,
comes back.  POST /api/v1/server/drain asks for it, tools/etape_drain.py too.

What z/OS does meanwhile decides everything here:
- a mount that is asked for while the server is away waits: the driver asks
  for it again every 2.1 s until WINDOW seconds after it lost its session, and
  then it fails (S413; ETAPEMN, MDRWIN).  It is the only thing that waits;
- a unit without a volume has nothing to lose: its session is made again at
  its next use, and the control session in 10 s;
- a tape that is being written does not go on in another session: its job
  fails.  One that is only mounted cannot be told from it.
So the server ends at an instant with no volume mounted in any library, and
what comes next has to take less than WINDOW.  An order of the API in course
(a check of an image, a configuration that is written) counts as a volume:
the stop would wait for it, those mounts too, and then cut it.

The instant is looked for as in two nodes: every TRY_EVERY seconds the
admission of the mounts closes (they wait in the server, and that time is not
of their WINDOW), the catalogs are looked at, and it opens again; hold_seconds
keeps it closed that long for the last unloads.  At the deadline NOTHING is
forced: the service goes on as it was, and the answer names the volumes, the
units and the jobs that it waited for.  A recall from the cloud is shown and not
waited for: the next server begins it again, and its job goes on waiting.

At the instant the admission ends for good: a mount that waits, or comes,
loses its session with no answer, and the driver asks again.  GRACE seconds
later (for the answers that are on their way) the server ends in order, with
the status that says to who supervises it what to do: EXIT_RESTART, start it
again now; 0, leave it stopped.

A restart is refused before anything waits for it when
- nobody is known to start it again: who does it says so in the environment
  of the server, ETAPE_SUPERVISOR=NAME:SECONDS (the seconds it takes to);
- by what the last start took, and the volumes added since, it would not be
  back in LIMIT seconds;
- it would take in changes of the configuration that ETAPESRV has to be stopped
  for (its units, their type): the units would answer what z/OS does not expect;
- the server would not start with the configuration as it is saved now.
"anyway" accepts all but the last one: there would be no server.  The last three
are looked at again at the instant.

If it fails half way, the admission opens and the server goes on.  A stop by a
signal is what it always was, whatever waits here.
"""
import logging
import os
import re
import threading
import time
from typing import NamedTuple

from per_drive_clock import clock as _system_clock
from per_drive_drain import (DEFAULT_DEADLINE, LOOK_EVERY, MAX_DEADLINE, MAX_HOLD, RELEASE_GRACE,
                             TRY_EVERY, VOLUMES_SHOWN, DrainRefused)
from per_drive_times import utc_stamp

ACTIONS = ('restart', 'stop')
KEYS = {'action', 'deadline_seconds', 'hold_seconds', 'started', 'anyway'}
EXIT_RESTART = 80           # of no other end of the server, nor of a signal or a manager
SUPERVISOR = 'ETAPE_SUPERVISOR'
DEFAULT_DELAY = 10.0        # seconds, of who does not say its own
WINDOW = 30                 # seconds that a mount waits for a server that is away
LIMIT = 24.0                # of them, those that a restart may take: the rest is margin
STOP_SECONDS = 3.0          # to end, from the grace on
LAUNCH_SECONDS = 1.5        # of a start, before the server measures it: Python and its modules
VOLUME_SECONDS = 0.007      # of a start, for a volume that it opens for the first time
MEASURED = 100              # volumes, from which the last start says what one takes here
ORDERS_SHOWN = 10
DROPPED = 'ETAPE: THE SERVER ENDS - SESSION DROPPED'
ENDS = {'restart': 'THE SERVER ENDS TO BE STARTED AGAIN', 'stop': 'THE SERVER ENDS'}
NOBODY = (f'NOBODY IS KNOWN TO START THIS SERVER AGAIN ({SUPERVISOR} IS NOT SET BY WHAT RUNS IT): '
          'ACCEPT IT ("anyway") ONLY IF SOMEBODY DOES')
ENDING = 'THE SERVER IS ENDING'
STARTING = 'THE SERVER IS STILL STARTING'


class Saved(NamedTuple):
    """The configuration file, as a server that starts now would find it."""
    fault: str = None       # why it would not start
    volumes: dict = {}      # library: how many
    changes: tuple = ()     # what of it ETAPESRV has to be stopped for


class Supervisor(NamedTuple):
    name: str
    delay: float            # seconds from the end of a server to the start of the next


def supervised(environ=os.environ):
    """Who starts this server again, as it says; None: nobody that is known."""
    text = environ.get(SUPERVISOR) or ''
    found = re.fullmatch(r'([a-z][a-z0-9-]{0,31})(?::(\d{1,4}(?:\.\d+)?))?', text)
    if found is None:
        if text:
            logging.warning('ETAPE WARNING: %s IS NOT NAME:SECONDS: NOBODY IS KNOWN TO START THIS '
                            'SERVER AGAIN', SUPERVISOR)
        return None
    return Supervisor(found[1], DEFAULT_DELAY if found[2] is None else float(found[2]))


def order_fields(body):
    """(action, deadline, hold, started, anyway) of a request; ValueError."""
    if not isinstance(body, dict) or body.get('action') not in ACTIONS:
        raise ValueError('The body is {"action": "restart" or "stop"} and, optionally, '
                         'deadline_seconds, hold_seconds, started and anyway')
    unknown = sorted(set(body) - KEYS)
    if unknown:
        raise ValueError(f'Unknown keys: {", ".join(unknown)} (known: {", ".join(sorted(KEYS))})')
    deadline = body.get('deadline_seconds', DEFAULT_DEADLINE)
    hold = body.get('hold_seconds', 0)
    for name, value, low, high in (('deadline_seconds', deadline, 1, MAX_DEADLINE),
                                   ('hold_seconds', hold, 0, MAX_HOLD)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise ValueError(f'{name} is a number from {low:g} to {high:g}')
    started, anyway = body.get('started'), body.get('anyway', False)
    if 'started' in body and not isinstance(started, str):
        raise ValueError('started is the one that GET /api/v1/server/drain answers')
    if not isinstance(anyway, bool):
        raise ValueError('anyway is true or false')
    return body['action'], float(deadline), float(hold), started, anyway


def waited_text(volumes, orders=()):
    text = f'{volumes} VOLUME{"" if volumes == 1 else "S"} MOUNTED'
    if orders:
        text += f' AND {len(orders)} ORDER{"" if len(orders) == 1 else "S"} OF THE API IN COURSE'
    return text


def recalls_waited_for(cloud):
    """The recalls from the cloud that a mount, or an operator, waits for."""
    if cloud is None:
        return []
    with cloud.cond:
        now = cloud.monotonic()
        jobs = [job for job in (*cloud.recalls.running(), *cloud.recalls.waiting())
                if job.waited(now)]
        return [{'volume': job.volume, 'library': job.library.name, 'bytes': job.bytes,
                 'size': job.size} for job in jobs[:VOLUMES_SHOWN]]


class PlannedEnd:
    """The planned ends of a server, one at a time.

    router: its libraries, and the alerts; stop: its stop event; admission:
    that of its mounts (per_drive_drain.Admission); started: when it did, as
    the API says it; saved: gives the Saved of its configuration file; orders:
    those of the API in course (ManagementApi.in_course); journal: takes a line
    of the administration journal and never waits."""

    def __init__(self, router, stop, admission, started='', supervisor=None, saved=Saved,
                 orders=tuple, emit=None, journal=None, clock=_system_clock, grace=RELEASE_GRACE,
                 try_every=TRY_EVERY):
        self.router, self.stop, self.admission = router, stop, admission
        self.started, self.supervisor = started, supervisor
        self._read_saved, self.orders = saved, orders
        self._saved = None                  # the last that it gave
        self.emit = emit or (lambda event: None)
        self.journal = journal or (lambda entry: None)
        self.clock, self.grace, self.try_every = clock, grace, try_every
        self.start_seconds = None           # what the start of this server took
        self._opened = {}                   # with how many volumes: {library: volumes}
        self.drain = None                   # the last one, a new object each: see _run
        self.ending = None                  # its action, from the instant on
        self.closed = False
        self.thread = None
        self._end = 0.0
        self._lock = threading.Lock()
        self._wake = threading.Event()

    def serving(self, seconds):
        """The server listens, `seconds` after it began to start."""
        self._opened = {config.name: len(config.policy.volumes or ())
                        for config, _ in self.router.open()}
        self.start_seconds = seconds

    def exit_status(self, status):
        """That of the process: `status`, but what was asked for once it ends
        for this, even badly.  A stop that ends with an error would be started
        again by who supervises it."""
        return {None: status, 'restart': EXIT_RESTART, 'stop': 0}[self.ending]

    def saved(self):
        """The Saved of now.  It may take seconds: never under the lock."""
        saved = self._saved = self._read_saved()
        return saved

    # -- what is shown ------------------------------------------------------
    def estimate(self, saved):
        """How long the mounts would wait for a restart: the last start, and
        the volumes of the saved configuration that it did not open.  Those of
        a library that is missing are opened later, and no start waits for them."""
        delay = None if self.supervisor is None else self.supervisor.delay
        last = self.start_seconds or 0.0
        missing = ({config.name for config, _ in self.router.libraries}
                   - {config.name for config, _ in self.router.open()})
        added = sum(max(0, count - self._opened.get(name, 0))
                    for name, count in saved.volumes.items() if name not in missing)
        opened = sum(self._opened.values())
        each = max(VOLUME_SECONDS, last / opened if opened >= MEASURED else 0.0)
        seconds = (self.grace + STOP_SECONDS + (delay or 0.0) + LAUNCH_SECONDS + last
                   + added * each)
        return {'seconds': round(seconds, 1), 'limit_seconds': LIMIT, 'fits': seconds <= LIMIT,
                'start_seconds': round(last, 1), 'delay_seconds': delay, 'volumes_added': added}

    def describe(self, jobs=True):
        """GET /api/v1/server/drain.  Without the lock: what it reads is
        replaced a value at a time.  The file is read again, but while one
        waits: who asks for it asks every second.  jobs: who asks may read the
        audit; the others get no name of a job nor of a user (design 190)."""
        drain, saved = self.drain, self._saved
        if saved is None or not (drain and drain['state'] in ('RUNNING', 'ENDING')):
            saved = self.saved()
        if drain and not jobs:
            drain = dict(drain, waiting_for=[dict(row, job=None, jobid=None, user=None)
                                             for row in drain['waiting_for']])
        fault = saved.fault and f'IT WOULD NOT START AGAIN: {saved.fault}'
        return {'started': self.started, 'jobs': jobs,
                'supervisor': None if self.supervisor is None else self.supervisor.name,
                'restart': {**self.estimate(saved), 'refused': fault or self._note('restart', saved)},
                'drain': drain and dict(drain, left_seconds=self._left(drain),
                                        mounts_waiting=self.admission.describe()['waiting'])}

    def summary(self):
        """The "drain" of GET /api/v1/status: the one that is on, or None."""
        drain = self.drain
        if drain is None or drain['state'] not in ('RUNNING', 'ENDING'):
            return None
        return {key: drain[key] for key in ('action', 'state', 'by', 'ends', 'mounted')}

    def _left(self, drain):
        if drain['state'] != 'RUNNING':
            return 0
        return round(max(0.0, self._end - self.clock()), 1)

    def _waited_for(self):
        """(how many, the first of them): the volumes that a session has, or
        the mounts past the admission when there is none yet.  Those are asked
        first: one that ends between the two looks is in the catalog by then."""
        inside, rows = self.admission.busy(), []
        for config, store in self.router.libraries:
            for system, device, volume, job, since in store.catalog.mounted():
                rows.append({'volume': volume, 'library': config.name, 'system': system,
                             'unit': f'{device:04X}', 'job': job.get('job'),
                             'jobid': job.get('jobid'), 'user': job.get('user'),
                             'since': utc_stamp(since)})
        rows.sort(key=lambda row: (row['since'], row['volume']))
        return len(rows) or inside, rows[:VOLUMES_SHOWN]

    # -- the orders ---------------------------------------------------------
    def order(self, body, by=None):
        """Begin one: describe(), or ValueError or DrainRefused.  Its answer,
        and that of cancel(), is in the administration journal too, which
        others read: it has no names."""
        action, deadline, hold, started, anyway = order_fields(body)
        saved = self.saved() if action == 'restart' else None
        with self._lock:
            if self.ending or self.closed or self.stop.is_set():
                raise DrainRefused(ENDING)
            if self.start_seconds is None:
                raise DrainRefused(STARTING)
            if started not in (None, self.started):
                raise DrainRefused(f'THIS SERVER HAS BEEN STARTED AGAIN SINCE: IT STARTED '
                                   f'{self.started}, NOT {started}')
            if self._running():
                raise DrainRefused(f'A PLANNED {self.drain["action"].upper()} IS ALREADY WAITING '
                                   f'(ASKED BY {self.drain["by"] or "-"})')
            refused = self._refused(action, saved, anyway)
            if refused is not None:
                raise DrainRefused(refused)
            now = time.time()
            drain = self.drain = {
                'id': os.urandom(8).hex(), 'action': action, 'state': 'RUNNING', 'by': by,
                'started': utc_stamp(now), 'ends': utc_stamp(now + deadline),
                'deadline_seconds': deadline, 'hold_seconds': hold, 'tries': 0, 'mounted': None,
                'waiting_for': [], 'orders': [], 'recalls': [], 'answer': 'DRAINING',
                'anyway': anyway, 'note': self._note(action, saved)}
            self._end = self.clock() + deadline
            self._wake.clear()
            logging.warning('ETAPE: A PLANNED %s WAITS FOR NO VOLUME TO BE MOUNTED (ASKED BY %s, '
                            'DEADLINE %g S, HOLD %g S)', action.upper(), by or '-', deadline, hold)
            self._event('server_drain', drain, deadline_seconds=deadline, hold_seconds=hold)
            self.thread = threading.Thread(target=self._run, args=(drain,), name='etape-drain',
                                           daemon=True)
            self.thread.start()
        return self.describe(jobs=False)

    def _refused(self, action, saved, anyway):
        """Why a restart is not made, or None."""
        if action != 'restart':
            return None
        if saved.fault is not None:
            return f'IT WOULD NOT START AGAIN: {saved.fault}'
        return None if anyway else self._note(action, saved)

    def _note(self, action, saved):
        """What who asks has to know, or None.  A restart is refused for it."""
        if action == 'stop':
            return (f'THE MOUNTS THAT z/OS ASKS FOR WHILE IT IS STOPPED FAIL AFTER {WINDOW} S'
                    + ('; DOCKER STARTS IT AGAIN UNLESS ITS RESTART POLICY IS "no" (docker update '
                       '--restart=no NAME)' if self.supervisor and self.supervisor.name == 'docker'
                       else ''))
        if self.supervisor is None:
            return NOBODY
        if saved.changes:
            return (f'IT WOULD TAKE IN CHANGES THAT ETAPESRV HAS TO BE STOPPED FOR '
                    f'({"; ".join(saved.changes)}): THE JOBS OF THOSE UNITS MAY FAIL '
                    '("anyway" ACCEPTS IT)')
        estimate = self.estimate(saved)
        if not estimate['fits']:
            return (f'A RESTART TAKES SOME {estimate["seconds"]:.0f} S AND A MOUNT WAITS {WINDOW} S: '
                    'THOSE OF THAT MOMENT MAY FAIL ("anyway" ACCEPTS IT)')
        return None

    def cancel(self, by=None):
        """DELETE /api/v1/server/drain: the service goes on as it was."""
        with self._lock:
            if self.ending:
                raise DrainRefused(ENDING)
            if not self._running():
                raise DrainRefused('NO PLANNED STOP OR RESTART IS WAITING')
            self._over('CANCELLED', f'CANCELLED BY {by or "-"}')
        return self.describe(jobs=False)

    def close(self, bound=5.0):
        """The server ends, for this or for anything else."""
        self.closed = True
        self._wake.set()
        thread = self.thread
        if thread is not None:
            thread.join(bound)

    def _running(self):
        return self.drain is not None and self.drain['state'] == 'RUNNING'

    def _over(self, state, answer):
        """Under the lock: it ends with nothing done, and the mounts go on."""
        drain = self.drain
        drain.update(state=state, answer=answer)
        self.admission.open()
        self._wake.set()
        logging.warning('ETAPE: THE PLANNED %s IS OVER, THE SERVER GOES ON - %s',
                        drain['action'].upper(), answer)
        self._event('server_drain_over', drain, state=state, answer=answer)

    # -- the instant (the thread etape-drain) -------------------------------
    def _run(self, drain):
        """drain: that of this thread; the one of a later order is another
        object, and this one only sees that its own is not RUNNING."""
        try:
            while self._try(drain):
                pass
        except Exception as exc:
            logging.exception('ETAPE: THE PLANNED %s FAILED', drain['action'].upper())
            with self._lock:
                if drain['state'] == 'RUNNING':
                    self._over('FAILED', f'NOT DONE: IT FAILED ({type(exc).__name__})')
                    self._record(drain, 500)

    def _try(self, drain):
        """A look for the instant; whether another one has to come."""
        with self._lock:
            if self._stopped(drain) or drain['state'] != 'RUNNING':
                return False
            began = self.clock()
            if began >= self._end:
                self._expire(drain)
                return False
            drain['tries'] += 1
            self.admission.close()
        count = self._look(drain)
        hold_end = min(began + drain['hold_seconds'], self._end)
        while (count and self.clock() < hold_end and drain['state'] == 'RUNNING'
               and not self.stop.is_set()):
            self._wake.wait(LOOK_EVERY)
            count = self._look(drain)
        # Its mounts wait for this too, and it is not of their WINDOW.
        refused = None
        if not count and drain['action'] == 'restart':
            refused = self._refused('restart', self.saved(), drain['anyway'])
        with self._lock:
            if self._stopped(drain) or drain['state'] != 'RUNNING':
                return False
            if refused is not None:
                self._over('FAILED', f'NOT DONE: {refused}')
                self._record(drain, 409)
                return False
            if not count and self._finish(drain):
                return False
            self.admission.open()
        # After a hold the mounts go on for a whole try before the next.
        self._wake.wait(max(began + self.try_every - self.clock(),
                            self.try_every if drain['hold_seconds'] else 0.0))
        return True

    def _look(self, drain):
        """How many it waits for now, and it is shown."""
        seen = self._seen()
        with self._lock:
            if drain['state'] == 'RUNNING':
                drain.update(seen, answer='DRAINING: '
                             + waited_text(seen['mounted'], seen['orders']))
        return seen['mounted'] + len(seen['orders'])

    def _seen(self):
        """What it waits for now, and what it does not: the recalls."""
        count, rows = self._waited_for()
        return {'mounted': count, 'waiting_for': rows, 'orders': list(self.orders())[:ORDERS_SHOWN],
                'recalls': recalls_waited_for(getattr(self.router, 'cloud', None))}

    def _stopped(self, drain):
        """Under the lock: the server ends for something else.  A mount that
        waits is dropped, not let into a server that closes its sessions."""
        if self.ending or not (self.closed or self.stop.is_set()):
            return False
        self.admission.end('IT WAS STOPPED')
        if drain['state'] == 'RUNNING':
            drain.update(state='STOPPED', answer='THE SERVER WAS STOPPED')
        return True

    def _expire(self, drain):
        drain.update(self._seen())
        self._over('EXPIRED', f'NOT DONE: STILL {waited_text(drain["mounted"], drain["orders"])}')
        self._record(drain, 409)
        alerts = getattr(self.router, 'alerts', None)
        if alerts is not None:
            alerts.drain_expired(drain['action'], drain['mounted'])

    def _finish(self, drain):
        """Under the lock, with nothing mounted and no mount past the
        admission.  Whether it ends: an order of the API that came since the
        look is waited for, and none comes once `ending` is set.  The stop is
        on its way before the admission ends for good: a server with no thread
        left goes on, and serves."""
        self.ending = drain['action']
        if self.orders():
            self.ending = None
            return False
        try:
            timer = threading.Timer(self.grace, self._end_now)
            timer.name, timer.daemon = 'etape-planned-end', True
            timer.start()
        except BaseException:
            self.ending = None
            raise
        alerts = getattr(self.router, 'alerts', None)
        if alerts is not None and self.ending == 'restart':
            # A slow destination would take seconds of the mounts that wait.
            alerts.grace = 0
        self.admission.end(ENDS[self.ending])
        drain.update(state='ENDING', answer=ENDS[self.ending])
        logging.warning('ETAPE: NO VOLUME IS MOUNTED - %s (ASKED BY %s, %d TRIES)',
                        ENDS[self.ending], drain['by'] or '-', drain['tries'])
        self._event('server_ending', drain, tries=drain['tries'])
        self._record(drain, 200)
        return True

    def _end_now(self):
        with self._lock:            # after _finish, however short the grace
            self.stop.set()

    def _event(self, name, drain, **more):
        self.emit({'event': name, 'id': drain['id'], 'action': drain['action'], 'by': drain['by'],
                   **more})

    def _record(self, drain, status):
        """How it ended; the API journals the requests."""
        self.journal({'operator': drain['by'] or '-', 'client': 'local', 'method': 'SERVER',
                      'path': 'server.drain', 'status': status, 'result': drain['answer'],
                      'request': {key: drain[key] for key in ('id', 'action', 'deadline_seconds',
                                                              'hold_seconds', 'anyway')}})
