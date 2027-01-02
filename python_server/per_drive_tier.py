"""Design 146: the cloud tier of the server.  The closed tapes of the libraries
that have "cloud" are copied to an S3 compatible store; a copied one may leave
the disk, and comes back when a job mounts it.

CloudTier is what the server, the API and the stores see (146.15).  It always
exists: in a server with no "cloud" it starts no thread and only says where
the tapes are.  Its threads, each a service's:

  plan     which volumes have no current copy, from one look at each folder
           (per_drive_tierscan) at the start, every PASS seconds and after
           each session; saves used_at; a copy that is no longer the tape's
           goes to the old ones
  copy     `transfers` of them (per_drive_tiercopy)
  recall   AT_ONCE of them (per_drive_tierrecall)
  evict    an operator's orders, and each library's use of its disk
           (per_drive_tierevict)
  check    what a cut left begun in the store, once a day the store against
           the states, and library.json (per_drive_tiercheck)
  watch    the threads that a folder does not give back: that library is said
           to be failing, and for each of them, but a recall, another one goes
           on with the other libraries

A library is "off" (it does not copy), "ok", "behind" (the closed tape that
has waited longest for its copy has for more than behind_hours) or "failing"
(the store or its credentials, a folder that is not looked at, tapes that are
only in another store: the last error, and since when).  Each change is one
line in the log and one event, as the disk space's.  What fails in one tape is
that tape's: it is said by its name and tried again, later each time.

One operation a volume at a time (claim()): copy, evict and recall never meet.

LOCKS, always in this order, and none is held while the network is used but
the first (_pausing, of pause() and resume(), is taken before cond alone):
  1  Evictions._room()               one recall makes room at a time in a file
                                     system
  2  the catalog's maintenance hold  of one volume; local work only
  3  Inventory.lock                  one look at a folder at a time
  4  per_drive_cloudstate's          of one volume: one change of its state at
                                     a time
  5  CloudTier.cond, Library._lock, Budget._lock   memory only: nothing is
     read, written nor asked with one of them held, so used() and recall(),
     which the sessions call, never wait for the disk or the network of
     another volume, nor touch the folder of another library
The administration journal has its own, and is in the first library's folder:
an eviction of another library waits for it a bounded time (Evictions._journal)
and with no volume held.
"""
from collections import namedtuple
from contextlib import contextmanager
import json
import logging
import threading
import time

import per_drive_cloudstate as cloudstate
import per_drive_fence as fence
import per_drive_reading as reading
import per_drive_s3 as s3
import per_drive_tiercheck as tiercheck
import per_drive_tierview as tierview
from per_drive_cloudstate import BOTH, CLOUD, RECALLING
from per_drive_durability import canonical
from per_drive_layout import state_path
from per_drive_replacement import QUARANTINE
from per_drive_s3 import CloudError, CloudRefused, CloudStopped, S3Client
from per_drive_storeid import store_identity
from per_drive_tiercopy import (Budget, Copy, ImageMoved, WrongImage, last_record, retired,
                                settle)
from per_drive_tierevict import Evictions, NotEvicted
from per_drive_tierrecall import AT_ONCE, MOUNT, ORDER, QUEUE, Recalls
from per_drive_tierscan import (AHEAD, Library, NoAnswer, closed, not_closed,
                                quarantine_of)
from per_drive_times import epoch, utc_stamp

PAUSED = '.etape-cloud-paused'
PASS = 600                          # seconds between two looks at every folder
USE = 60                            # seconds between two looks at the disk's use
CHECK, CHECK_AGAIN = 86400, 600     # seconds to the next check, after one that failed
DAY = 86400
# Seconds with no sign of life of a thread that is in a library's folder: the
# folder does not answer; and seconds between two looks at that.
SILENT, WATCH = 120, 15
PATIENCE = 5                        # seconds for a look at a folder of another thread
# What a success of one kind says of the others: the store answers again.
CLEARS = {'copy': ('copy', 'recall', 'evict'), 'check': ('check', 'recall', 'evict')}


# A copy that waits: its Turn, and when it is its turn.
Queued = namedtuple('Queued', 'library volume turn when')
Staying = namedtuple('Staying', 'library volume stay')


class OrderRefused(ValueError):
    """Why an order cannot be done now: the text of the API's 409."""


class NotLookedAt(Exception):
    """Why a library is failing with no word of the store."""


class OnlyElsewhere(Exception):
    """The same: it has tapes that this server cannot bring back."""


class Turn:
    """A volume that has no current copy.  Its fields change under the tier's
    lock."""

    def __init__(self):
        self.open = False           # closed and with no copy, at the last look
        self.since = self.due = 0.0
        self.ordered = self.running = False
        self.aborts = self.attempts = 0
        self.error, self.retry_at = None, 0.0

    def wait(self, after):
        """Seconds to its copy: `after`, and twice as many after each copy
        that ended because the image was not, or was no longer, the ledger's."""
        if not self.aborts:
            return after
        return min(max(after, 60) * 2 ** min(self.aborts, 20), max(after, DAY))


class Stay:
    """A tape that could not leave the disk, for a reason of its own.  marks:
    what its files were (Row.ledger, Row.state): once they are others, it is
    as any other tape.  why: the reason, the same for every tape that stays
    for it."""

    def __init__(self, now):
        self.since, self.until, self.attempts, self.tried = now, now, 0, now
        self.error = self.marks = self.why = None


class Visit:
    """A thread at one kind of work in a library's folder, which may never
    give it back.  at: its last sign of life (monotonic)."""

    def __init__(self, library, kind, now):
        self.library, self.kind, self.at = library, kind, now


class Transfer:
    """A copy in course."""

    def __init__(self, library, volume, attempt, now):
        self.library, self.volume, self.attempt, self.started = library, volume, attempt, now
        self.size = self.bytes = 0
        self.cancel = threading.Event()


class LibraryTier:
    """store.cloud of a library: what NoTier says each one is."""

    def __init__(self, tier, library):
        self.tier, self.library = tier, library
        self._said = {}

    def recall(self, volume):
        return self.tier.recalls.ask(self.library, volume, MOUNT)

    def used(self, volume):
        """Only noted: the planner writes it."""
        tier, library, now = self.tier, self.library, self.tier.clock()
        library.note_use(volume, now)
        with tier.cond:
            library.unsaved[volume] = now
            library.fresh.add(volume)
            tier.wake()

    def queue(self, volume):
        status, text = self.tier.recalls.ask(self.library, volume, QUEUE)
        taken = status == RECALLING and not self.tier.closing.is_set()
        with self.tier.cond:
            said = self._said.pop(volume, None)
            if not taken:
                self._said[volume] = text
        if not taken and said != text:
            logging.warning('ETAPE %s has to come back from the cloud: %s', volume, text)
        return taken


def _error(exc, before, now):
    """An error as the API shows it.  before: the one it follows, or None."""
    code = getattr(exc, 'code', None) or type(exc).__name__
    text = str(exc)
    if text.startswith(code):
        text = text.partition(': ')[2]
    at = utc_stamp(now)
    return {'code': code, 'text': text[:300], 'since': before['since'] if before else at,
            'at': at}


class CloudTier:
    """settings: ServerConfiguration.cloud, or None; credentials: its
    CredentialSource; libraries: {name: (config, store)}, the router's live
    view; guard(): a newer epoch of the store's lease, or None; journal: the
    administration journal (record()); emit(event)."""

    def __init__(self, settings, credentials, libraries, *, guard=None, journal=None, emit=None,
                 clock=time.time):
        self.settings, self.journal, self.clock = settings, journal, clock
        self.guard = guard or (lambda: None)
        self.emit = emit or (lambda event: None)
        self.monotonic = time.monotonic
        self.cond = threading.Condition()
        self.closing = threading.Event()
        self.client = None if settings is None else S3Client(settings, credentials)
        self.where = None if settings is None else (settings.endpoint, settings.bucket)
        self.budget = Budget(0 if settings is None else settings.mb_per_second,
                             sleep=self.closing.wait)
        self.evictions, self.recalls = Evictions(self), Recalls(self)
        self._given, self._added, self._removed = libraries, {}, set()
        self._libraries, self._ports = {}, {}
        self._claims, self.transfers, self._orders = {}, [], []
        self._threads, self._wakes, self._store_id = [], 0, None
        self._bodies = {}               # a thread of these: its body
        self._visits = {}               # a thread: its Visit
        self._replaced = set()          # those that another one goes on for
        self._pausing = threading.Lock()        # one pause or resume at a time, before any other
        self._primary = next(iter(libraries.values()))[1].directory if libraries else None
        self.paused = None if settings is None else self._read_pause()
        for library in self.all():
            tierview.learn(self, library)

    # -- a service of the server

    def start(self):
        if self.settings is None:
            return self
        bodies = [('plan', self.plan_next), ('evict', self.evict_next), ('check', self.check_next)]
        bodies += [(f'copy-{n}', self.copy_next) for n in range(1, self.settings.transfers + 1)]
        bodies += [(f'recall-{n}', self.recalls.next) for n in range(1, AT_ONCE + 1)]
        bodies += [('watch', self.watch_next)]
        for name, body in bodies:
            self._begin(f'etape-cloud-{name}', body)
        return self

    def _begin(self, name, body):
        thread = threading.Thread(target=self._loop, args=(body,), name=name, daemon=True)
        with self.cond:
            if self.closing.is_set():
                return
            self._bodies[thread] = body
            self._threads.append(thread)
            thread.start()

    def _loop(self, body):
        """body() does one thing and says how many seconds there is nothing
        else to do; a change (wake()) ends the wait."""
        while not self.closing.is_set() and threading.current_thread() not in self._replaced:
            with self.cond:
                seen = self._wakes
            try:
                wait = body()
            except fence.Fenced as exc:
                logging.error('ETAPE cloud: %s ends: %s', threading.current_thread().name, exc)
                return
            except CloudStopped:
                continue
            except Exception:
                logging.exception('ETAPE cloud: %s failed', threading.current_thread().name)
                self.rest(30)
                continue
            if wait:
                with self.cond:
                    self.cond.wait_for(lambda: self.closing.is_set() or self._wakes != seen, wait)

    def close(self, timeout=15.0):
        """Within its bound with a transfer in course: its socket is cut, and
        what it leaves (an upload, a temporary file) the next start settles."""
        limit = time.monotonic() + timeout
        self.closing.set()
        with self.cond:
            self.wake()
        if self.client is not None:
            self.client.close()
        for thread in self._threads:
            thread.join(max(0.0, limit - time.monotonic()))
        if self.settings is not None and not self.still_running():
            # In a thread too: a folder that does not answer keeps no stop.
            thread = threading.Thread(target=self._last_uses, name='etape-cloud-uses', daemon=True)
            self._threads.append(thread)
            thread.start()
            thread.join(max(0.0, limit - time.monotonic()))

    def _last_uses(self):
        for library in self.all():
            try:
                self._keep(library, 'the last uses', self._save_used, library)
            except fence.Fenced:                # the index file has the time
                return

    def left(self, thread):
        """One that a folder does not give back, and may write in it later:
        the stop knows of it."""
        self._threads.append(thread)

    def still_running(self):
        return [thread.name for thread in self._threads if thread.is_alive()]

    # -- a folder that does not answer

    @contextmanager
    def visit(self, library, kind):
        """This thread works in the library's folder.  False: another one is
        at the same kind of work in it, or the folder does not answer, or the
        library was removed after this thread was given it."""
        me, mine = threading.current_thread(), None
        with self.cond:
            if (self._libraries.get(library.name) is library and self._silence(library) is None
                    and not any(visit.library is library and visit.kind == kind
                                for visit in self._visits.values())):
                mine = self._visits[me] = Visit(library, kind, self.monotonic())
        try:
            yield mine is not None
        finally:
            if mine is not None:
                with self.cond:
                    del self._visits[me]
                    if self.monotonic() - mine.at > SILENT:
                        # It answers again: what it has now is not known.
                        library.pass_at = 0.0
                        self.wake()

    def beat(self):
        """This thread is alive: what it waits for is not a folder."""
        visit = self._visits.get(threading.current_thread())
        if visit is not None:
            visit.at = self.monotonic()

    def _silence(self, library):
        """Since when (monotonic) a thread is in its folder with no sign of
        life; None: in none for longer than SILENT (with `cond` held)."""
        now = self.monotonic()
        return min((visit.at for visit in self._visits.values()
                    if visit.library is library and now - visit.at > SILENT), default=None)

    def silent(self, library):
        """Its folder does not answer: nobody else goes into it."""
        with self.cond:
            return self._silence(library) is not None

    def watch_next(self):
        """The body of a thread that looks at no folder and at no store: the
        library whose folder does not answer says so by itself, and another
        thread goes on with the others for each one that is lost in it."""
        for library in self.all():
            if self.serves(library):
                self.judge(library)
        with self.cond:
            now = self.monotonic()
            lost = [(thread, visit.library) for thread, visit in self._visits.items()
                    if now - visit.at > SILENT and thread in self._bodies
                    and thread not in self._replaced]
            self._replaced.update(thread for thread, _ in lost)
        for thread, library in lost:
            logging.error('ETAPE cloud: the folder of library %s does not answer (%s): another '
                          'thread goes on with the other libraries', library.name, thread.name)
            self._begin(f'{thread.name}-more', self._bodies[thread])
        self.closing.wait(WATCH)
        return 0

    # -- what its parts share

    def wake(self):
        """Something changed (with `cond` held)."""
        self._wakes += 1
        self.cond.notify_all()

    def rest(self, seconds):
        self.closing.wait(seconds)

    def stopper(self, transfer=None):
        """What an operation of the client asks between two bytes: the
        permit (Fenced goes through), the stop, and a copy's own."""
        def stop():
            self.beat()
            fence.check()
            return self.closing.is_set() or transfer is not None and transfer.cancel.is_set()
        return stop

    def store_id(self):
        if self._store_id is None:
            given = next((library.store.store_id for library in self.all()
                          if getattr(library.store, 'store_id', None)), None)
            self._store_id = given or store_identity(self._primary)
        return self._store_id

    @contextmanager
    def claim(self, library, volume, kind):
        """The volume for one operation: False when another has it."""
        key = library.name, volume
        with self.cond:
            mine = key not in self._claims
            if mine:
                self._claims[key] = kind
        try:
            yield mine
        finally:
            if mine:
                with self.cond:
                    del self._claims[key]
                    self.wake()

    def claimed(self, library, volume):
        with self.cond:
            return self._claims.get((library.name, volume))

    def changed(self, library, volume):
        """The planner looks at it again."""
        with self.cond:
            library.fresh.add(volume)
            self.wake()

    # -- the libraries

    def add(self, name, config, store):
        with self.cond:
            self._removed.discard(name)
            self._added[name] = config, store
            if name in self._libraries:
                self._libraries[name].pass_at = 0.0
            self.wake()
        library = self.of(name)
        if library is not None:
            tierview.learn(self, library)

    def remove(self, name):
        with self.cond:
            self._removed.add(name)
            self._added.pop(name, None)
            library = self._libraries.pop(name, None)
            self._ports.pop(name, None)
            for transfer in self.transfers:
                if transfer.library is library:
                    transfer.cancel.set()
            self._orders = [order for order in self._orders if order[0] is not library]
        if library is not None:
            self.recalls.drop(library)

    def inside(self, library):
        """Whether one of these threads is still in the folder of a Library:
        one that was removed is let go when none is."""
        with self.cond:
            return any(visit.library is library for visit in self._visits.values())

    def all(self):
        given = dict(self._given)
        with self.cond:
            names = [name for name in {**given, **self._added} if name not in self._removed]
            for name in names:
                if name not in self._libraries:
                    entry = given.get(name) or self._added[name]
                    library = self._libraries[name] = Library(
                        name, lambda name=name, entry=entry:
                        self._given.get(name) or self._added.get(name) or entry,
                        lambda: self.clock())
                    library.inventory.beat = self.beat
                    library.inventory.silent = lambda library=library: self.silent(library)
            return [self._libraries[name] for name in names]

    def of(self, name):
        return next((library for library in self.all() if library.name == name), None)

    def serves(self, library):
        return self.settings is not None and library is not None and library.cloud is not None

    def library(self, name):
        library = self.of(name)
        if not self.serves(library):
            return None
        with self.cond:
            return self._ports.setdefault(name, LibraryTier(self, library))

    def scan(self, library, patience=None):
        rows = library.scan(patience)
        device = self.recalls._device(library)
        with self.cond:
            library.scanned, library.device = self.monotonic(), device
        return rows

    def scanned_since(self, library, age):
        """Whether its folder was looked at whole in the last `age` seconds."""
        with self.cond:
            return library.scanned is not None and self.monotonic() - library.scanned < age

    def rows(self, library, age, strict=False):
        """The rows of a look at most `age` seconds old; the last ones when
        the folder does not answer, or another look takes long, and also when
        it gives an error (strict: NoAnswer): the planner says it."""
        if not self.scanned_since(library, age):
            try:
                return self.scan(library, PATIENCE)
            except NoAnswer:
                pass
            except OSError as exc:
                if strict:
                    raise NoAnswer(str(exc)) from exc
        return library.inventory.rows()

    # -- the planner

    def plan_next(self):
        wait = PASS
        for library in self.all():
            if self.serves(library):
                with self.cond:
                    whole = self.monotonic() >= library.pass_at
                wait = min(wait, self._planned(library, whole))
        return wait

    def plan(self, whole=True):
        """Look at every volume, or at those that changed."""
        for library in self.all():
            if self.serves(library):
                self._planned(library, whole)

    def _planned(self, library, whole):
        """The seconds to the next look at the whole library.  What fails in
        it keeps no other library from its own."""
        with self.visit(library, 'plan') as mine:
            if mine:
                with self.cond:
                    if whole:
                        library.pass_at = self.monotonic() + PASS
                    fresh, library.fresh = library.fresh, set()
                try:
                    self._plan(library, whole, fresh)
                except fence.Fenced:
                    raise
                except Exception as exc:
                    self._not_looked_at(library, fresh, exc)
        if not mine:
            self.judge(library)
            return USE
        with self.cond:
            return max(1.0, library.pass_at - self.monotonic())

    def _not_looked_at(self, library, fresh, exc):
        """None of its tapes is copied meanwhile: the library is failing, and
        looked at again soon."""
        logging.warning('ETAPE cloud: library %s not looked at: %s', library.name, exc,
                        exc_info=not isinstance(exc, OSError))
        with self.cond:
            library.fresh |= fresh
            library.pass_at = min(library.pass_at, self.monotonic() + USE)
        why = getattr(exc, 'strerror', None) or type(exc).__name__
        self.failed(library, 'folder', NotLookedAt(
            f'ITS FOLDER CANNOT BE LOOKED AT ({why}): NONE OF ITS TAPES IS COPIED MEANWHILE'))

    @staticmethod
    def _looked(library, volumes):
        """{volume: Row} of those; None when one gives an error: a look at the
        whole folder says whether it is only that one's."""
        try:
            return {volume: library.inventory.look(volume) for volume in volumes}
        except NoAnswer:
            raise
        except OSError:
            return None

    def _plan(self, library, whole, fresh):
        if not whole and not fresh:
            self.judge(library)
            return
        self._keep(library, 'the last uses', self._save_used, library)
        rows = None if whole else self._looked(library, fresh)
        if rows is None:
            whole, rows = True, self.scan(library)
            self._only_elsewhere(library, rows)
        owned, scratch = library.owned(), library.scratch() or ()
        found = {volume: self._wants(library, row, owned, scratch) for volume, row in rows.items()}
        after = library.cloud.copy_after_minutes * 60
        with self.cond:
            turns = library.turns
            for volume, since in found.items():
                turn = turns.get(volume)
                if since is BOTH:
                    if turn is not None and not turn.running:
                        del turns[volume]
                elif since is not None:
                    turn = turns.setdefault(volume, Turn())
                    turn.open, turn.since = True, since
                    turn.due = max(since + turn.wait(after), turn.retry_at)
                elif turn is not None and not turn.running:
                    # Its aborts stay: it is being written again.
                    turn.open = turn.ordered = False
                    turn.error = None
            if whole:
                for volume in [v for v in turns if v not in rows and not turns[v].running]:
                    del turns[volume]
            if not any(turn.open or turn.error for turn in turns.values()):
                library.errors.pop('copy', None)    # nothing left to try it with
            library.errors.pop('folder', None)
            self.wake()
        self.judge(library)

    def _only_elsewhere(self, library, rows):
        """The tapes whose only image is in an endpoint or a bucket that is
        not the one configured: their mounts fail.  Said when they change,
        from the first look at the folder on, whether the store answers or
        not."""
        away = []
        for volume, row in sorted(rows.items()):
            state = None if row.present else library.inventory.state(row)
            if (state is not None and state['copy'] is not None
                    and (state['copy']['endpoint'], state['copy']['bucket']) != self.where
                    and library.inventory.place(row, self.where) == CLOUD):
                away.append(volume)
        with self.cond:
            before, library.elsewhere = library.elsewhere, away
            if not away:
                library.errors.pop('elsewhere', None)
        if not away:
            if before:
                logging.warning('ETAPE: LIBRARY %s: NO TAPE IS ONLY IN ANOTHER STORE', library.name)
            return
        text = (f'THE ONLY IMAGE OF {len(away)} TAPES IS IN ANOTHER ENDPOINT OR BUCKET, NOT IN THE '
                f'ONE CONFIGURED, AND THEIR MOUNTS FAIL: {tiercheck._names(away)}')
        if away != before:
            logging.error('ETAPE ERROR: LIBRARY %s: %s', library.name, text)
            self.emit({'event': 'cloud_elsewhere', 'library': library.name, 'count': len(away),
                       'volumes': away[:tiercheck.SHOWN]})
        with self.cond:
            library.errors['elsewhere'] = _error(OnlyElsewhere(text),
                                                 library.errors.get('elsewhere'), self.clock())

    @staticmethod
    def _keep(library, what, write, *args):
        """A state that cannot be written (a full disk) keeps no volume from
        its copy nor from its turn: the next look writes it."""
        try:
            write(*args)
        except fence.Fenced:
            raise
        except OSError as exc:
            logging.warning('ETAPE cloud: library %s: %s not saved: %s', library.name, what, exc)

    def _wants(self, library, row, owned, scratch):
        """Since when a volume waits for its copy; BOTH, it has it; None: it
        is not to be copied now."""
        volume, inventory = row.volume, library.inventory
        self.beat()
        try:
            latest, unread = inventory.ledger(row), False
        except NoAnswer:
            raise
        except OSError:
            # Nobody knows whether it has its copy: it waits for one, which
            # fails for the same reason and says it.
            latest, unread = None, True
        state = inventory.state(row)
        if volume in owned or not unread and not closed(latest, volume):
            return None
        if unread:
            pass
        elif state is not None and state['copy'] is not None and not cloudstate.is_current(
                state, latest['image']):
            self._keep(library, f'the old copy of {volume}', self._retire, library, volume)
        elif (cloudstate.is_current(state, latest['image'], *self.where)
              and not (row.present and cloudstate.overtaken(state))):
            return BOTH
        # An order that a cut left pending beside the image has not begun
        # (per_drive_cutorder): the image is the tape, and it is copied,
        # unless the order is in course now.
        if (not row.present or volume in scratch or not library.cloud.copy
                or not unread and inventory.blank(row, latest)
                or self._in_course(library, row)):
            return None
        return library.used_at(row)

    @staticmethod
    def _in_course(library, row):
        """An order that takes the image away is reading it now: a copy would
        be of a tape that goes, and has the image open when it is moved."""
        return row.order and library.store.catalog.held(row.volume)

    def _retire(self, library, volume):
        """The tape is another one since its copy: that is an old copy.  With
        the volume held, or it would go before the order that is putting the
        tape in quarantine says in which folder."""
        with library.store.catalog.maintenance(volume) as held:
            latest = last_record(library.directory, volume) if held else None
            if not closed(latest, volume):
                return

            def change(state):
                if (state is None or state['copy'] is None
                        or cloudstate.is_current(state, latest['image'])):
                    return None
                return retired(state, self.clock(), quarantine_of(
                    library.directory / QUARANTINE, volume, state['copy']['image']))
            cloudstate.update(library.directory, volume, change)
        library.inventory.look(volume)

    def lose(self, library, volume, copy, why):
        """The store does not have a copy: with the image on the disk it is
        not one, and the volume is copied again.  Without it the state keeps
        it: it is the only name the tape has."""
        with library.store.catalog.maintenance(volume) as held:
            if not held:
                return

            def change(state):
                if (state is None or state['copy'] is None or state['copy']['key'] != copy['key']
                        or not (library.directory / f'{volume}.aws').exists()):
                    return None
                return retired(state, self.clock())
            before = cloudstate.read(library.directory, volume)
            after = cloudstate.update(library.directory, volume, change)
        if after != before:
            logging.error('ETAPE %s: ITS COPY IN THE CLOUD IS NOT GOOD, %s: IT IS COPIED AGAIN',
                          volume, why)
        self.changed(library, volume)

    def _save_used(self, library):
        with self.cond:
            unsaved, library.unsaved = library.unsaved, {}
        for volume, when in sorted(unsaved.items()):
            self.beat()

            def change(state, volume=volume, when=when):
                state = state or cloudstate.new(library.name, volume)
                if int(when) <= (epoch(state['used_at']) or 0) <= self.clock() + AHEAD:
                    return None
                return dict(state, used_at=utc_stamp(when))
            try:
                cloudstate.update(library.directory, volume, change)
            except BaseException:
                with self.cond:
                    for name, at in unsaved.items():
                        library.unsaved.setdefault(name, at)
                raise

    # -- the copies

    def queued(self, now):
        """The Queued copies, the next one first (with `cond` held)."""
        out = []
        for library in self._libraries.values():
            for volume, turn in library.turns.items():
                if turn.open and not turn.running:
                    out.append(Queued(library, volume, turn, now if turn.ordered
                                      else max(turn.due, library.retry_at)))
        return sorted(out, key=lambda one: (not one.turn.ordered, max(one.when, now),
                                            one.turn.since, one.volume))

    def copy_next(self):
        """The body of a copy thread."""
        with self.cond:
            now = self.clock()
            if self.paused is not None:
                return PASS
            silent = {library for library in self._libraries.values()
                      if self._silence(library) is not None}
            waiting = [one for one in self.queued(now) if one.library not in silent]
            one = next((one for one in waiting if one.when <= now
                        and (one.library.name, one.volume) not in self._claims), None)
            if one is None:
                return min([max(1.0, one.when - now) for one in waiting] + [PASS])
            library, volume, turn, _ = one
            turn.running = True
            turn.attempts += 1
            transfer = Transfer(library, volume, turn.attempts, now)
            self.transfers.append(transfer)
        try:
            with self.claim(library, volume, 'copy') as mine, \
                    self.visit(library, f'copy {volume}') as answers:
                if mine and answers:
                    self._copy(library, volume, turn, transfer)
        finally:
            with self.cond:
                # Closed until the planner has looked at it again: what ended
                # this copy may be that it was written.
                turn.running = turn.open = False
                self.transfers.remove(transfer)
                library.fresh.add(volume)
                self.wake()
        return 0

    def _copy(self, library, volume, turn, transfer):
        def progress(count):
            with self.cond:
                transfer.bytes = count
        try:
            copy = Copy(self, library, volume, self.stopper(transfer), progress)
            state = cloudstate.read(library.directory, volume)
            if (cloudstate.is_current(state, copy.image, *self.where)
                    and not cloudstate.overtaken(state)):
                # A file of it could not be read when the planner looked at it:
                # when it can, the planner takes it out of the queue.
                with self.cond:
                    turn.retry_at = self.clock() + PASS
                return
            with self.cond:
                transfer.size = copy.image['size']
            copy.run()
        except (fence.Fenced, CloudStopped):
            raise
        except (ImageMoved, WrongImage) as exc:
            (logging.error if isinstance(exc, WrongImage) else logging.info)('ETAPE %s', exc)
            with self.cond:
                turn.aborts += 1
                # From now too: its last use may be from days ago.
                turn.retry_at = self.clock() + turn.wait(library.cloud.copy_after_minutes * 60)
                turn.ordered = False
                turn.error = _error(exc, turn.error, self.clock())
        except CloudError as exc:
            logging.warning('ETAPE %s not copied now: %s', volume, exc)
            with self.cond:
                now = self.clock()
                library.failures += 1
                library.retry_at = now + min(600, 30 * 2 ** min(library.failures - 1, 10))
                self._try_later(turn, exc, now)
            self.failed(library, 'copy', exc)
        except Exception as exc:
            if not isinstance(exc, OSError):
                logging.exception('ETAPE %s could not be copied', volume)
            else:
                logging.error('ETAPE %s could not be copied: %s', volume, exc)
            with self.cond:
                self._try_later(turn, exc, self.clock())
        else:
            with self.cond:
                library.turns.pop(volume, None)
            logging.info('ETAPE %s: copied to the cloud, %d bytes', volume, transfer.size)
            self.emit({'event': 'cloud_copied', 'library': library.name, 'volume': volume,
                       'bytes': transfer.size})
            self.worked(library, 'copy')

    @staticmethod
    def _try_later(turn, exc, now):
        """Later each time, so one volume that fails does not keep the turn
        of the others."""
        turn.ordered = False
        turn.error = _error(exc, turn.error, now)
        turn.retry_at = now + min(3600, 60 * 2 ** min(turn.attempts - 1, 10))

    # -- the evictions

    def evict_next(self):
        """The body of the evict thread: an order, or the use of the disks."""
        with self.cond:
            busy = {visit.library for visit in self._visits.values() if visit.kind == 'evict'}
            order = next((order for order in self._orders if order[0] not in busy
                          and self._silence(order[0]) is None), None)
        if order is not None:
            with self.visit(order[0], 'evict') as mine:
                if mine:
                    try:
                        self._evict(*order)
                    finally:
                        with self.cond:
                            if order in self._orders:
                                self._orders.remove(order)
            return 0
        wait = USE
        for library in self.all():
            if not self.serves(library):
                continue
            with self.cond:
                left = library.use_at - self.monotonic()
            if left > 0:
                wait = min(wait, left)
                continue
            with self.visit(library, 'evict') as mine:
                if mine:
                    with self.cond:
                        library.use_at = self.monotonic() + USE
                    self._use(library)
        return wait

    def _use(self, library):
        """Down to its stop_percent, and what an eviction of another node
        left.  What fails in a library keeps no other from its own."""
        try:
            if library.inventory.leaving:
                self.evictions.give_back(library)
            if library.stays:
                self.staying(library)
            if library.cloud.evict is not None and self.evictions.by_use(library):
                self.worked(library, 'evict')
        except (fence.Fenced, CloudStopped):
            raise
        except NoAnswer:                        # said already, by who looks at the folder
            pass
        except Exception as exc:
            if not isinstance(exc, (CloudError, OSError)):
                logging.exception('ETAPE cloud: evictions of library %s failed', library.name)
            self.failed(library, 'evict', exc)

    def stays(self, library, volume, exc):
        """A tape could not leave the disk, for a reason of its own: later
        each time, and the others leave meanwhile."""
        with self.cond:
            row, now = library.inventory.row(volume), self.clock()
            stay = library.stays.setdefault(volume, Stay(now))
            stay.attempts += 1
            stay.tried = now
            stay.marks = None if row is None else (row.ledger, row.state)
            stay.error = _error(exc, stay.error, now)
            stay.why = (stay.error['code'], str(exc).replace(volume, '')
                        if isinstance(exc, NotEvicted) else None)
            wait = min(DAY, 60 * 2 ** min(stay.attempts - 1, 20))
            stay.until = now + wait
        logging.error('ETAPE %s STAYS ON THE DISK, AND IS TRIED AGAIN IN %d MINUTES: %s', volume,
                      wait // 60, exc,
                      exc_info=not isinstance(exc, (NotEvicted, CloudError, OSError)))
        self.emit({'event': 'cloud_not_evicted', 'library': library.name, 'volume': volume,
                   'by': 'SERVER', 'reason': str(exc)})

    def staying(self, library):
        """Its tapes that are not tried again yet.  One that has changed, or
        that nothing has tried for a day, is no longer one of them."""
        with self.cond:
            now = self.clock()
            for volume, stay in list(library.stays.items()):
                row = library.inventory.row(volume)
                if (row is None or not row.present or (row.ledger, row.state) != stay.marks
                        or now - stay.until > DAY):
                    del library.stays[volume]
            return {volume for volume, stay in library.stays.items() if stay.until > now}

    def all_stays(self):
        """The Staying tapes, those tried most times first (with `cond` held)."""
        return sorted((Staying(library, volume, stay) for library in self._libraries.values()
                       for volume, stay in library.stays.items()),
                      key=lambda one: (-one.stay.attempts, one.stay.since, one.volume))

    def _evict(self, library, volume, who):
        try:
            self.evictions.run(library, volume, who)
        except (fence.Fenced, CloudStopped):
            raise
        except (NotEvicted, CloudError, OSError) as exc:
            logging.error('ETAPE %s STAYS ON THE DISK (EVICT, BY %s): %s', volume, who, exc)
            self.emit({'event': 'cloud_not_evicted', 'library': library.name, 'volume': volume,
                       'by': who, 'reason': str(exc)})
            if isinstance(exc, CloudError):
                self.failed(library, 'evict', exc)
        else:
            self.worked(library, 'evict')

    # -- the check

    def check_next(self):
        """The body of the check thread: each library when it is its time."""
        wait = CHECK
        for library in self.all():
            if not self.serves(library):
                continue
            with self.cond:
                due = library.check_at <= self.monotonic()
                if due:
                    library.check_at = self.monotonic() + CHECK     # failed() makes it sooner
            if due:
                with self.visit(library, 'check') as mine:
                    good = mine and self.check(library)
                if not good:
                    with self.cond:
                        library.check_at = min(library.check_at, self.monotonic() + CHECK_AGAIN)
            with self.cond:
                wait = min(wait, max(1.0, library.check_at - self.monotonic()))
        return wait

    def check(self, library):
        """False when the store did not answer: again soon."""
        stop = self.stopper()
        try:
            for volume, row in sorted(self.scan(library).items()):
                self.beat()
                state = library.inventory.state(row)
                if state is not None and state['pending'] is not None:
                    with self.claim(library, volume, 'check') as mine:
                        if mine:
                            self._settle(library, volume, stop)
            found = tiercheck.look(self, library, stop)
            if library.cloud.copy:
                # Else it is another server's to write: this one may be a trial
                # over a restored folder, with the scratch state of that day.
                tiercheck.save_library(self, library, stop)
        except CloudStopped:
            raise
        except CloudError as exc:
            self.failed(library, 'check', exc)
            return False
        except fence.Fenced:
            raise
        except (OSError, ValueError) as exc:
            logging.error('ETAPE cloud: library %s not checked: %s', library.name, exc)
            return False
        with self.cond:
            before, library.check = library.check, found
        tiercheck.say(self, library, found, before)
        self.worked(library, 'check')
        return True

    def _settle(self, library, volume, stop):
        """The next copy of the volume, or the next check, tries it again."""
        try:
            if settle(self, library, volume, stop):
                logging.info('ETAPE %s: the copy that a cut left was aborted', volume)
        except (fence.Fenced, CloudStopped):
            raise
        except (CloudError, OSError) as exc:
            if isinstance(exc, CloudError) and not self.answers(library, stop):
                raise
            logging.warning('ETAPE %s: the copy that a cut left is not aborted yet: %s', volume,
                            exc)

    def answers(self, library, stop):
        """The store answers about another object of the library, if only that
        it is not there: what it said of a tape is that tape's."""
        try:
            self.client.head(s3.library_key(self.settings.prefix, self.store_id(), library.name),
                             None, stop)
        except CloudStopped:
            raise
        except CloudError as exc:
            return isinstance(exc, CloudRefused)
        return True

    # -- the state of a library

    def failed(self, library, kind, exc):
        with self.cond:
            library.errors[kind] = _error(exc, library.errors.get(kind), self.clock())
            if kind in CLEARS['check']:
                # Nothing else may ask the store for a day: the check says
                # whether it answers again.
                library.check_at = min(library.check_at, self.monotonic() + CHECK_AGAIN)
                self.wake()
        self.judge(library)

    def worked(self, library, kind):
        with self.cond:
            for name in CLEARS.get(kind, (kind,)):
                library.errors.pop(name, None)
            if kind == 'copy':
                library.failures, library.retry_at = 0, 0.0
        self.judge(library)

    @staticmethod
    def oldest(library):
        """The closed volume that has waited longest (with `cond` held)."""
        return min(((turn.since, volume) for volume, turn in library.turns.items() if turn.open),
                   default=None)

    def last_error(self, library):
        """The last one that it goes on giving; before any, that its folder
        does not answer (with `cond` held)."""
        since = self._silence(library)
        if since is not None:
            now = self.clock()
            return {'code': 'NotLookedAt',
                    'text': 'ITS FOLDER DOES NOT ANSWER: NONE OF ITS TAPES IS COPIED NOR LEAVES '
                            'THE DISK MEANWHILE',
                    'since': utc_stamp(now - (self.monotonic() - since)), 'at': utc_stamp(now)}
        return max(library.errors.values(), key=lambda error: error['at'], default=None)

    def judge(self, library):
        """The state of now; a change is said, once, and before the next one
        is made: the last one said is the state.  Not with `cond` held: an
        output that is slow would hold the whole tier."""
        with library.judging:
            return self._judge(library)

    def _judge(self, library):
        cloud = library.cloud
        with self.cond:
            oldest, error = self.oldest(library), self.last_error(library)
            if cloud is None or not cloud.copy:
                state = 'off'
            elif error is not None:
                state = 'failing'
            elif oldest is not None and self.clock() - oldest[0] > cloud.behind_hours * 3600:
                state = 'behind'
            else:
                state = 'ok'
            previous, library.state = library.state, state
        if state == previous:
            return state
        waits = None if oldest is None else {'volume': oldest[1], 'since': utc_stamp(oldest[0])}
        self.emit({'event': 'cloud_state', 'library': library.name, 'state': state,
                   'previous': previous, 'oldest': waits,
                   'error': error if state == 'failing' else None})
        if state == 'failing':
            logging.error('ETAPE ERROR: LIBRARY %s CLOUD FAILING: %s: %s', library.name,
                          error['code'], error['text'])
        elif state == 'behind':
            logging.warning('ETAPE WARNING: LIBRARY %s CLOUD BEHIND: %s, CLOSED SINCE %s, HAS NO '
                            'COPY', library.name, waits['volume'], waits['since'])
        elif previous in ('failing', 'behind'):
            logging.warning('ETAPE: LIBRARY %s CLOUD BACK TO %s', library.name, state.upper())
        return state

    # -- the pause of the copies

    def _pause_path(self):
        return state_path(self._primary, PAUSED)

    def _read_pause(self):
        """Who stopped the copies, and when; a file that is not read stops
        them too: they were stopped by somebody."""
        try:
            data = json.loads(reading.read_bytes(self._pause_path()))
            return {name: data[name] if isinstance(data[name], str) else None
                    for name in ('by', 'at')}
        except FileNotFoundError:
            return None
        except (OSError, ValueError, TypeError, KeyError) as exc:
            logging.error('ETAPE cloud: %s not read (%s): the copies stay stopped', PAUSED, exc)
            return {'by': None, 'at': None}

    def _configured(self):
        if self.settings is None:
            raise OrderRefused('THIS SERVER HAS NO CLOUD CONFIGURED')

    def pause(self, who):
        """The copies in course are cut and no other begins; the recalls go
        on: a job waits for them."""
        self._configured()
        with self._pausing:
            with self.cond:
                if self.paused is None:
                    self.paused = {'by': who, 'at': utc_stamp(self.clock())}
                paused = self.paused
                for transfer in self.transfers:
                    transfer.cancel.set()
            try:
                fence.make_dir(self._pause_path().parent, exist_ok=True)
                fence.write_atomic(self._pause_path(), canonical(paused) + b'\n')
            except fence.Fenced:
                raise
            except OSError as exc:
                logging.error('ETAPE cloud: %s not written (%s): the copies are stopped, but a '
                              'restart of the server begins them again', PAUSED, exc)
        logging.warning('ETAPE: THE COPIES TO THE CLOUD ARE STOPPED, BY %s', paused['by'])
        self.emit({'event': 'cloud_paused', 'by': paused['by']})
        return {'paused': True}

    def resume(self, who):
        self._configured()
        with self._pausing:
            fence.remove(self._pause_path(), missing_ok=True)
            with self.cond:
                self.paused = None
                self.wake()
        logging.warning('ETAPE: THE COPIES TO THE CLOUD GO ON, BY %s', who)
        self.emit({'event': 'cloud_resumed', 'by': who})
        return {'paused': False}

    # -- the orders

    def order(self, name, volume, order, who):
        """copy, recall or evict a volume.  The answer is that it was taken:
        the network comes later.  OrderRefused: why it cannot be."""
        self._configured()
        library = self.of(name)
        if library is None:
            raise OrderRefused(f'THERE IS NO LIBRARY {name}')
        if library.cloud is None:
            raise OrderRefused(f'LIBRARY {name} HAS NO CLOUD CONFIGURED')
        if self.closing.is_set():
            raise OrderRefused('THE SERVER IS STOPPING')
        if self.silent(library):
            raise OrderRefused(f'THE FOLDER OF LIBRARY {name} DOES NOT ANSWER: TRY AGAIN')
        take = {'copy': self._order_copy, 'recall': self._order_recall,
                'evict': self._order_evict}.get(order)
        if take is None:
            raise OrderRefused(f'{order} IS NOT AN ORDER OF THE CLOUD')
        try:
            position = take(library, volume, who)
            place = library.inventory.place(library.inventory.look(volume), self.where)
        except fence.Fenced:
            raise
        except OSError as exc:
            raise OrderRefused(f'{volume} CANNOT BE LOOKED AT NOW ({type(exc).__name__}): TRY '
                               'AGAIN') from exc
        return {'library': name, 'volume': volume, 'order': order, 'place': place,
                'position': position}

    @staticmethod
    def _free(library, volume):
        owned = library.owned().get(volume)
        if owned is not None:
            raise OrderRefused(f'{volume} IS {owned}')

    def _order_copy(self, library, volume, who):
        if not library.cloud.copy:
            raise OrderRefused(f'LIBRARY {library.name} DOES NOT COPY ITS TAPES (cloud.copy)')
        if self.paused is not None:
            raise OrderRefused('THE COPIES TO THE CLOUD ARE STOPPED: RESUME THEM FIRST')
        self._free(library, volume)
        row, scratch = library.inventory.look(volume), library.scratch() or ()
        if volume in scratch:
            raise OrderRefused(f'{volume} IS SCRATCH')
        if not row.present:
            raise OrderRefused(f'{volume} IS NOT ON THE DISK')
        latest = library.inventory.ledger(row)
        if not closed(latest, volume):
            raise OrderRefused(not_closed(row, latest))
        if self._in_course(library, row):
            raise OrderRefused(f'{volume} HAS AN ORDER IN COURSE')
        since = self._wants(library, row, {}, scratch)
        if since is BOTH:
            raise OrderRefused(f'THE COPY OF {volume} IN THE CLOUD IS THE CURRENT ONE')
        if since is None:
            raise OrderRefused(f'{volume} IS BLANK')
        with self.cond:
            turn = library.turns.setdefault(volume, Turn())
            turn.open, turn.ordered, turn.since = True, True, since
            self.wake()
            return self._position(library, volume)

    def _position(self, library, volume):
        """Its place in the queue of the copies, or None: it has begun (with
        `cond` held)."""
        return next((n for n, one in enumerate(self.queued(self.clock()), 1)
                     if one.library is library and one.volume == volume), None)

    def _order_recall(self, library, volume, who):
        self._free(library, volume)
        if not reading.absent(library.directory / f'{volume}.aws'):
            raise OrderRefused(f'{volume} IS ON THE DISK ALREADY')
        status, text = self.recalls.ask(library, volume, ORDER)
        if status != RECALLING:
            raise OrderRefused(text)
        logging.warning('ETAPE %s: ITS RECALL FROM THE CLOUD WAS ORDERED BY %s', volume, who)
        with self.cond:
            return next((n for n, job in enumerate(self.recalls.waiting(), 1)
                         if job.library is library and job.volume == volume), None)

    def _order_evict(self, library, volume, who):
        try:
            self.evictions.look(library, volume)
        except NotEvicted as exc:
            raise OrderRefused(str(exc)) from None
        doing = self.claimed(library, volume)
        if doing in ('copy', 'recall'):
            raise OrderRefused(f'{volume} IS BEING COPIED OR BROUGHT BACK')
        with self.cond:
            if not any(one[0] is library and one[1] == volume for one in self._orders):
                self._orders.append((library, volume, who))
            self.wake()
            position = next((n for n, one in enumerate(self._orders, 1)
                             if one[0] is library and one[1] == volume), None)
        return None if doing == 'evict' else position

    # -- what it shows

    def places(self, name):
        """{volume: (place, copied_at)} as the last look at its folder saw
        them; {}: none has ended yet; None: nothing of it is in a cloud."""
        library = self.of(name)
        if library is None or not tierview.shown(self, library):
            return None
        seen = tierview.ask(self, library)().seen
        return {} if seen is None else seen.places

    def places_seen(self, name):
        """places(), without waiting for its folder; {}: not known yet."""
        library = self.of(name)
        if library is None or not tierview.shown(self, library):
            return None
        seen = tierview.remembered(self, library)
        return {} if seen is None else seen.places

    def places_age(self, name):
        """The seconds since that look, or None."""
        library = self.of(name)
        return None if library is None or library.look is None else library.look.age()

    def place_of(self, name, volume):
        """(place, copied_at) of one volume, looked at now, or None as
        places()."""
        library = self.of(name)
        if library is None or not tierview.shown(self, library):
            return None
        return tierview.place(self, library, library.inventory.look(volume))

    def summary(self):
        """"cloud" of GET /api/v1/status, or None."""
        return tierview.summary(self)

    def view(self):
        """The body of GET /api/v1/cloud (146.14)."""
        return tierview.view(self)
