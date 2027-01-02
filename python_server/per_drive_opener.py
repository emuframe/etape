"""Opens the libraries on network storage, and waits for the folder of each.

One folder that did not answer (a NAS that was off) left every library without
service: the start ended.  Now a library on network storage that is not the
first is always opened by a thread of its own, at a start with every folder
there too: there is one way of opening it, and a folder that hangs, fails or is
another server's keeps nobody else waiting.  The start comes to each one in its
turn, so that with every folder there it does, and says, what it always did in
the same order; and it goes on without the one that fails, or whose folder has
not answered for SILENT seconds, or answers and has not moved on for STUCK (a
file server whose disks are gone answers from its memory, and no write ends).
That one is then tried again every RETRY seconds, for as long as it takes, with
an AwaitedLibrary in its place in the router (per_drive_awaited), and it comes in
with one assignment (LibraryRouter.publish) once its store has all that a store
needs.

A try that fails is undone, whole and with no limit of time, before the next one
begins: a thread of it that was still writing would write over what the next one
does, or end the server with an owner record that is not its own.

Nothing is taken of any folder until it is known of the leases of all those that
answer, by the start (LibraryOpeners.start) or by one that comes late (_whose):
of the libraries of a high-availability store only the first has it, and the
others look like nobody's.  And all of them are asked again once a folder is
taken, before anything else is written in it (_still_unleased): a node that began
in between may have found it free.

A folder that comes late is not taken from the server, or the node, that has it.
A file server that starts again lets the locks go for a moment, and silences the
one that is serving: only its own word that it let the folder go, or a new start
of this server, which finds the folder there, takes it.

The first library has the token, the users, the audit journal and the identity of
the store: a server is nothing without it.  So the start waits for it, without
its port, for FIRST_WAIT seconds (wait_for_first), and then ends to be started
again: a service manager gives up after five quick failures, and what is mounted
after a container started is not seen in it.  One that comes back in the hands of
another server is waited for HELD_WAIT seconds more, if there were fewer left: the
time in which that one, if it runs, takes its lock again.

An empty folder is not a new library.  A NAS may export its folder before it
mounts the disk of it, and a second library would be made in its place: whoever
wants a new one makes its folder etape-state.
"""
from contextlib import suppress
from dataclasses import replace
import errno
from functools import partial
import logging
import os
import stat
import threading
import time

from per_drive_awaited import REASONS, AwaitedLibrary
from per_drive_config import nested
from per_drive_ha import LeaseHeld
from per_drive_layout import state_dir
from per_drive_look import WAIT, Look
import per_drive_owner as owner
from per_drive_process import FolderHeld, StartRefused
import per_drive_reading as reading
import per_drive_storage as storage

RETRY = 15.0            # seconds between two tries
PAUSE_MOST = 600.0      # and at most, after one that worked for long (_pause)
SAME = 3                # tries in a row that fail in the same: it does not go by itself
REMINDER = 600.0        # between two lines of the log about one that is still missing
SILENT = 25.0           # a NAS whose disks sleep takes 12 to 20 seconds to answer
STUCK = 120.0           # and one that answers may be slow in a step of the opening
FIRST_WAIT = 300.0
HELD_WAIT = 60.0
# What a stop gives, of its own time, to those that are in a folder: more than
# the wait for the last server of one (Claim.settle), which a stop does not cut.
# Its record would say that the folder was let go, and the next start would not
# wait for a server that may be alive.
CLOSE = owner.TAKE + 3.0


class NotOpened(Exception):
    """The library is missing; reason: one of per_drive_awaited.REASONS.
    folder: its folder as resolved, when that is known."""

    def __init__(self, reason, text, folder=None):
        super().__init__(text)
        self.reason, self.folder = reason, folder


class _Stopped(Exception):
    """The server ends."""


def look(config):
    """The configuration of a library that is there, with its folder resolved;
    NotOpened when it is not.  Nothing is made in the folder."""
    folder = config.tape_directory
    try:
        found = folder.resolve(strict=True)
        if not stat.S_ISDIR(os.stat(found).st_mode):
            raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), str(found))
        storage.settle(config.name, found, config.storage)
        if reading.absent(state_dir(found)):
            raise NotOpened('empty', f'{found} HAS NO FOLDER {state_dir(found).name}: IS ITS DISK '
                                     'THERE?  FOR A NEW LIBRARY, MAKE THAT FOLDER IN IT', found)
    except storage.NotMounted as exc:
        raise NotOpened('not_mounted', str(exc) + (
            '  A CONTAINER DOES NOT SEE WHAT IS MOUNTED AFTER ITS START: START IT AGAIN'
            if os.name == 'posix' else ''), found) from exc
    except storage.StorageRefused:
        pass                                    # for settle_storage of the server to say
    except OSError as exc:
        why = NotOpened('unreached', f'{folder}: {exc.strerror or exc}')
        with suppress(OSError):                 # where its path leads may be known all the same
            why.folder = folder.resolve()
        raise why from exc
    return replace(config, tape_directory=found, found=True)


def _left_alone(config):
    """NotOpened while the server that has this folder, to which this one comes
    late, does not say that it let it go."""
    folder = config.tape_directory
    try:
        text = owner.kept(folder)
    except OSError as exc:
        raise NotOpened('unreached', f'{folder}: {exc.strerror or exc}') from exc
    if text is not None:
        raise NotOpened('held', f'{folder}: {text}')


def _held_by_a_node(held, more=''):
    """The NotOpened of a LeaseHeld."""
    return NotOpened('held', f'LIBRARY {held.library}: {str(held).removeprefix("ETAPE: ")}{more}')


def _span(seconds):
    minutes = int(seconds // 60)
    if minutes < 2:
        return f'{seconds:.0f} S'
    return f'{minutes} MIN' if minutes < 120 else f'{minutes // 60} H {minutes % 60} MIN'


def _event(name, why):
    return {'event': 'library_missing', 'library': name, 'reason': why.reason, 'text': str(why)}


def wait_for_first(config, stop, emit, clock=time.monotonic, sleep=time.sleep):
    """(what look() gives of the first library, once it is there; whether it
    was waited for); None: the server was told to stop; StartRefused after
    FIRST_WAIT.  The main thread calls it, which never waits on `stop`
    (per_drive_process.stop_on_signals) nor goes into the folder."""
    began, asking, why, said = clock(), None, None, None
    limit, answer = began + FIRST_WAIT, []

    def ask():
        try:
            found = look(config)
            if said is not None:
                _left_alone(found)
            answer[:] = [found]
        except Exception as exc:
            answer[:] = [exc]
    while not stop.is_set():
        if asking is None:
            asking, asked = threading.Thread(target=ask, name='etape-first', daemon=True), clock()
            asking.start()
        asking.join(1.0)
        if asking.is_alive():
            if clock() - asked >= WAIT:
                why = NotOpened('unreached', f'{config.tape_directory}: NO ANSWER')
        else:
            asking, found = None, answer[0]
            if not isinstance(found, Exception):
                if said is not None:
                    logging.warning('ETAPE WARNING: LIBRARY %s, THE FIRST ONE, IS THERE AFTER %s: '
                                    'THE SERVER STARTS', config.name, _span(clock() - began))
                return found, said is not None
            if not isinstance(found, NotOpened):
                raise found
            why = found
        if why is not None and why.reason != said:
            said = why.reason
            if said == 'held':
                limit = max(limit, clock() + HELD_WAIT)
            logging.error('ETAPE ERROR: LIBRARY %s: %s (%s).  IT IS THE FIRST ONE, AND NO LIBRARY '
                          'IS SERVED WITHOUT IT: THE START WAITS FOR IT FOR %s', config.name,
                          REASONS[said], why, _span(limit - began))
            emit(_event(config.name, why))
        if said is not None and clock() >= limit:
            raise StartRefused(f'LIBRARY {config.name}: {REASONS[said]} ({why}).  IT IS THE FIRST '
                               'ONE, AND NO LIBRARY IS SERVED WITHOUT IT', passing=True)
        if asking is None:
            sleep(1.0)
    return None


def _ask(folder):
    """A question that the file server has to answer itself (Claim._ask)."""
    if hasattr(os, 'statvfs'):
        os.statvfs(folder)
    else:
        os.stat(folder)


def _epochs(openers):
    """What their folders said of their leases, for still_unleased().  Read
    before the _leased of each, which _ask_lease writes first: what one that
    asks again meanwhile finds is then seen in one of the two."""
    return {one.name: one._epoch for one in openers if one._asked}


def _ask_again(openers, known):
    """LeaseHeld when a node has taken the lease of one of these libraries since
    `known`.  None of them is the one of who asks, and a folder may go silent
    now: each is asked by a thread of its own, they are waited for SILENT seconds
    at most, and one that says nothing is as one that has not answered.  One that
    was asked with its folder taken is no node's."""
    said = [one._leased for one in openers if one._leased is not None and not one._leased.silent]

    def ask(one):
        try:
            one.server.still_unleased([one.config], known)
        except LeaseHeld as exc:
            said.append(exc)
        except OSError:
            pass
    threads = [threading.Thread(target=ask, args=(one,), name=f'etape-lease-{one.name}',
                                daemon=True)
               for one in openers if one.name in known and not one._sure and one._quiet() is None]
    limit = time.monotonic() + SILENT
    for thread in threads:
        thread.start()
    for thread in threads:
        while (thread.is_alive() and time.monotonic() < limit
               and not any(one._over() for one in openers)):
            thread.join(0.2)
    if said:
        raise said[0]


class LibraryOpener:
    """One library.  config: its LibraryConfiguration, whose folder nobody has
    looked at; folders: {name: folder} of all of them; server: the module
    per_drive_server, which has the steps of an opening and is not imported here
    (it runs as __main__); args: its command line; stop: the event of its stop;
    waited: the first library was waited for, and this one may come back now."""

    def __init__(self, config, folders, server, args, stop, emit, clock=time.monotonic,
                 waited=False):
        self.name, self.config, self.folders = config.name, config, folders
        self.server, self.args, self.stop, self.clock = server, args, stop, clock
        self.emit = emit
        self.awaited = AwaitedLibrary(config, clock=clock)
        # What the try in course has, and then the server's: the configuration
        # with the folder resolved, the PerDriveStore, the Claim, the Storage.
        self.library = self.store = self.claim = self.storage = None
        self.services = []              # the tasks of one that opened late
        self.open = False               # it is in service: what happens to it is the server's
        self.handed = False             # since the start (at_start), and so with the others
        self.holds = False              # there is something of it that a stop waits for
        self._router = self._tasks = None
        self._cond = threading.Condition()      # never held in a folder, nor to log
        self.others = ()                # the openers of the other libraries
        self._asked = 0.0               # when its folder last said of its lease
        self._free = False              # free() came
        self._tried = 0.0               # when the last try that failed began
        self._turn = self._ready = self._ending = False
        self._trying = self._missed = False
        self._late = waited             # it may have come back a moment ago: it is asked who has it
        self._slow = False              # so it may, by how long it took to answer in this try
        self._leased = None             # the LeaseHeld of its folder
        self._epoch = None              # and the newest epoch there
        self._known = {}                # _epochs() of all, when this try found no node
        self._sure = False              # its folder is taken, and no node had its lease then
        self._lost = None               # another server took the folder while it was opened
        self._claimed = None            # the id of its last Claim
        self._step, self._moved = '', time.monotonic()  # what the try does, its last sign of life
        self._began = None              # when the try had the folder and began to work in it
        self._worked = False            # one did: what check_storage has to say is said
        # What the last try failed in, (the step, its errno), how many in a row
        # did, and what does not go by itself (_passes).
        self._failed, self._times, self._lasting = None, 0, set()
        self._refused = []              # recover_ledgers's said
        self._said = None               # (the reason, when) of the last line of the log
        self._look = Look(f'open-{self.name}', partial(_ask, config.tape_directory),
                          lambda why: None)
        self._thread = threading.Thread(target=self._run, name=f'etape-open-{self.name}',
                                        daemon=True)

    def start(self):
        self._look.ask()                # from now on its silence is counted
        self._thread.start()
        return self

    # -- the main thread

    def unleased(self):
        """Its folder says whether a node has its lease: LeaseHeld, one that
        is alive does.  Or it says nothing, or that one had it, and the start
        goes on without it."""
        self._wait_for(lambda: self._asked)
        if self._leased is not None and not self._leased.silent:
            raise self._leased

    def free(self):
        """It may take its folder: the first library is this start's."""
        with self._cond:
            self._free = True
            self._cond.notify_all()

    def at_start(self):
        """The start comes to this library: True, it is open, and what it has is
        the caller's; False, the server goes on without it."""
        with self._cond:
            self._turn = True
            self._cond.notify_all()
        if not self._wait_for(self._hand):
            return False
        if self._said is not None:          # it failed, before the start came to it
            self._is_back()
        return True

    def _hand(self):
        """With _cond held: it is ready, and the caller's from now on."""
        if self._ready and self._lost is None:
            self.handed = self.open = True
            self._cond.notify_all()
        return self.open

    def _wait_for(self, done):
        """Until done(), while the try works.  False: it has failed, or it does
        not move on, or the server stops."""
        while True:
            self._look.ask()
            why = self._quiet()
            with self._cond:
                if done():
                    return True
                if self._missed and not self._trying or self.stop.is_set():
                    return False
                if why is None:
                    self._cond.wait(1.0)
                    continue
            self._missing(why)
            return False

    def serve(self, router, tasks):
        """The server listens, without this library: it goes into the router
        when it opens, and then tasks(config, store, services) starts what
        works in its folder, and puts it in services."""
        with self._cond:
            self._router, self._tasks = router, tasks
            self._cond.notify_all()

    def watch(self):
        """Every second, by a thread that goes into no folder, for the one of
        this library may be in it for hours."""
        if self.open:
            return
        if self._trying:
            self._look.ask()
            why = self._quiet()
            if why is not None:
                self._missing(why)
        with self._cond:
            if self._said is None or self.clock() - self._said[1] < REMINDER:
                return
            self._said = self._said[0], self.clock()
            reason, text = self.awaited.reason, self.awaited.text
        logging.error('ETAPE ERROR: LIBRARY %s IS STILL NOT IN SERVICE AFTER %s: %s (%s)',
                      self.name, _span(self.awaited.lasted()), REASONS[reason], text)

    def end(self):
        """The server ends: this one opens nothing from now on."""
        with self._cond:
            self._ending = True
            self._cond.notify_all()

    def join(self, seconds):
        if self.holds:
            self._thread.join(seconds)

    def stuck(self):
        return self.holds and self._thread.is_alive()

    # -- how it goes

    def _quiet(self):
        """The NotOpened of a try that gives no sign of life, or None."""
        folder, silent = self.config.tape_directory, self._look.silent()
        if silent >= SILENT:
            return NotOpened('unreached', f'{folder}: NO ANSWER IN {silent:.0f} S')
        still = time.monotonic() - self._moved
        if still >= STUCK:
            return NotOpened('failed', f'{folder} ANSWERS, BUT {self._step} HAS NOT MOVED ON IN '
                                       f'{still:.0f} S')
        return None

    def _missing(self, why, trace=None):
        """It is not in service: a line for each reason, not for each try."""
        with self._cond:
            if self.open or self._over():
                return
            self.awaited.failed(why.reason, str(why).removeprefix(f'LIBRARY {self.name}: '))
            self._missed = self._late = True
            new = self._said is None or self._said[0] != why.reason
            if new:
                self._said = why.reason, self.clock()
            text = self.awaited.text
            self._cond.notify_all()
        if new:
            logging.error('ETAPE ERROR: LIBRARY %s IS NOT IN SERVICE: %s (%s).  THE OTHERS ARE, '
                          'AND A MOUNT OF ITS TAPES WAITS.  IT IS TRIED AGAIN UNTIL IT OPENS',
                          self.name, REASONS[why.reason], text, exc_info=trace)
            self._do('ITS EVENT WAS NOT SAID', self.emit,
                     _event(self.name, NotOpened(why.reason, text)))

    def _is_back(self):
        logging.warning('ETAPE WARNING: LIBRARY %s IS IN SERVICE: IT WAS MISSING FOR %s', self.name,
                        _span(self.awaited.lasted()))

    def _why(self, exc):
        """(the NotOpened of what a try ended with, its trace: nobody expected it)."""
        if self._lost is not None:
            return NotOpened('held', self._lost), None
        if isinstance(exc, NotOpened):
            return exc, None
        if isinstance(exc, (FolderHeld, owner.Taken)):
            return NotOpened('held', str(exc)), None
        if isinstance(exc, (StartRefused, OSError)):
            return NotOpened('failed', str(exc)), None
        return NotOpened('failed', f'{type(exc).__name__}: {exc}'), exc

    def _over(self):
        return self._ending or self.stop.is_set()

    def _gives_up(self):
        """What the recovery of its ledgers asks between two volumes, and as it
        reads an image."""
        self._moved = time.monotonic()
        return self._over() or self._lost is not None

    def _passes(self, what, exc):
        """Whether an error of this step of _open_library fails the try, for
        another one soon: a file server that comes back gives a few.  The same
        one in SAME tries in a row is no such error, nor any of a start that
        found the folder there: it is what it always was, a line of the log
        and a library in service."""
        error = what, exc.errno
        if not self._missed or error in self._lasting:
            return False
        if error == self._failed and self._times >= SAME - 1:
            self._lasting.add(error)
            return False
        self._step = what
        return True

    def _go_on(self):
        if self._over():
            raise _Stopped()
        if self._lost is not None:
            raise NotOpened('held', self._lost)

    def _next(self, step, holds=False):
        """Between two steps of a try: the next one is `step`.  holds: it takes
        something that a stop has to wait for."""
        with self._cond:
            self._go_on()
            self._step, self._moved = step, time.monotonic()
            self.holds = self.holds or holds
            self.awaited.opening()

    def _wait(self, ready, seconds=None):
        """Until ready(), or those seconds."""
        limit = None if seconds is None else self.clock() + seconds
        with self._cond:
            while not ready():
                self._moved = time.monotonic()
                self._go_on()
                left = 1.0 if limit is None else min(1.0, limit - self.clock())
                if left <= 0:
                    return
                self._cond.wait(left)

    def _rest(self, seconds):
        self._wait(lambda: False, seconds)

    def _pause(self):
        """Before the next try.  The recovery takes the processor and the disks
        from the libraries in service: a fifth of the time, not most of it.
        The silence of a folder that went away meanwhile is no work."""
        if self._began is None:
            return RETRY
        return min(PAUSE_MOST, max(RETRY, 4 * (self._moved - self._began)))

    # -- its thread

    def _run(self):
        try:
            while True:
                self._trying, self._began, began = True, None, time.monotonic()
                try:
                    self._try()
                    return
                except Exception as exc:
                    self._trying, self._tried = False, began
                    failed = self._step, getattr(exc, 'errno', None)
                    self._times = self._times + 1 if failed == self._failed else 1
                    self._failed = failed
                    if not self._over():
                        self._missing(*self._why(exc))
                pause = self._pause()
                self._undo()
                self._rest(pause)
        except _Stopped:
            pass

    def _try(self):
        server = self.server
        began = self._moved = time.monotonic()
        self._step = 'THE LOOK AT IT'
        try:
            config = look(self.config)
        except NotOpened as exc:
            self.awaited.folder = exc.folder or self.awaited.folder
            raise
        self._slow = time.monotonic() - began >= WAIT
        self.awaited.folder = config.tape_directory
        self._next('THE LOOK FOR WHO HAS IT')
        self._place(config)
        self._whose(config)
        network, self.storage = server.settle_storage(config)
        self._next('TAKING IT (ITS LOCK AND ITS OWNER RECORD)', holds=True)
        self.store = self._open_store(config, network)
        self.store.storage = server.stored_on(network, self.storage)
        self._still_unleased(config)
        self.claim = server.claim_folder(config, self.store, self._taken)
        self._claimed = self.claim.id
        self.claim.settle()
        # At the start, what follows is done and said in the server's order.
        self._wait(lambda: self._turn)
        self._next('THE TRIAL OF ITS STORAGE')
        self._began = time.monotonic()
        server.check_storage(config, self.storage, self.store, said=self._worked)
        self._worked = True
        server.library_mount_slots(config, self.store)
        self._next('THE RECOVERY OF ITS VOLUMES')
        server._open_library(config, self.store, self.args, False, late=self._passes,
                             abort=self._gives_up, said=self._refused)
        self.library = config
        self._next('PUTTING IT IN SERVICE')
        with self._cond:
            self._ready = True
            self._cond.notify_all()
        self._wait(lambda: self.handed or self._router is not None)
        if not self.handed:
            self._publish(time.monotonic() - self._began)

    def _place(self, config):
        """Its folder is of no other library."""
        found = self.folders[self.name] = config.tape_directory
        other = next((name for name, folder in list(self.folders.items())
                      if name != self.name and nested(found, folder)), None)
        if other is not None:
            raise NotOpened('failed', f'{found} IS THE FOLDER OF LIBRARY {other}, OR ONE OF THEM '
                                      'IS IN THE OTHER')

    def _whose(self, config):
        """No node has the lease of its store, and no other server the folder.
        At the start, nothing is taken before free()."""
        if not self._free:
            self._ask_lease(config)
            self._wait(lambda: self._free)
        if self._late:
            since = time.monotonic()
            self._ask_lease(config)
            self._wait(lambda: all(other._told(since) for other in self.others))
        self._known = _epochs((self, *self.others))
        # A lease that nobody renews keeps out only what comes late.
        leased = next((one._leased for one in (self, *self.others) if one._leased is not None
                       and (self._late or not one._leased.silent)), None)
        if leased is not None:
            raise _held_by_a_node(leased, '' if leased.silent else '.  THIS SERVER TAKES NO FOLDER '
                                  'THAT IT HAS NOT YET UNTIL IT IS STARTED AGAIN')
        if self._late or self._slow:
            _left_alone(config)

    def _still_unleased(self, config):
        """With the lock of its folder: no node has taken a lease since _whose().
        If one has, the next try asks again: that node may have found a folder of
        its store taken, and let the lease go (Holder.start)."""
        try:
            self.server.still_unleased([config], self._known)
            self._sure = True
            _ask_again(self.others, self._known)
        except LeaseHeld as exc:
            raise _held_by_a_node(exc) from None

    def _ask_lease(self, config):
        """A node that is alive has it, or the one that takes its place: what
        its record says afterwards is for that one, and nobody asks again."""
        if self._leased is None or self._leased.silent:
            try:
                known = self.server.check_unleased([config], late=self._late, sleep=self._rest)
                self._leased, self._epoch = None, known[self.name]
            except LeaseHeld as exc:
                self._leased, self._epoch = exc, exc.epoch
        with self._cond:
            self._asked = time.monotonic()
            self._cond.notify_all()

    def _told(self, since):
        """For another one that wants to take its folder: this one has said since
        then what it knows of its lease, or its folder has not answered.  No
        node takes a store with a folder that this server has."""
        if self.open or self.holds or max(self._asked, self._tried) >= since:
            return True
        self._look.ask()
        return self._quiet() is not None

    def _open_store(self, config, network):
        try:
            return self.server.open_store(config, None, network)
        except FolderHeld:
            if self._claimed is None or not owner.is_of(config.tape_directory, self._claimed):
                raise
            raise NotOpened('failed', f'{config.tape_directory}: THE FILE SERVER STILL HAS THE LOCK '
                                      'OF THIS SERVER\'S OWN LOST CONNECTION: IT IS TRIED AGAIN '
                                      'UNTIL IT IS FREE') from None

    def _taken(self, event, text):
        """The watch of the Claim: the folder is another server's.  While it is
        opened, that ends this try and nothing else."""
        with self._cond:
            if not self.open:
                self._lost = text
                self._cond.notify_all()
                return
        owner.end_process(event, text)

    def _publish(self, seconds):
        """What a store has before anybody sees it, and the library is served."""
        router, config, store = self._router, self.library, self.store
        store.mount_log, store.remount_guard = router.primary.mount_log, router.remount_guard
        store.store_id = router.store_id
        if router.cloud is not None:
            # Before: a mount that has waited for hours may want a tape that is
            # only in the cloud, and would be refused.
            router.cloud.add(self.name, config, store)
            store.cloud = router.cloud.library(self.name)
        if not router.publish(self.name, config, store, self._still):
            self._go_on()                       # it raises why
        # Nothing below may undo it: it is served.
        self._is_back()
        self._do('ITS EVENT WAS NOT SAID', self.emit, {
            'event': 'library_open', 'library': self.name, 'seconds': round(seconds, 3),
            'late': True, 'missing_seconds': round(self.awaited.lasted())})
        self._do('IT IS IN SERVICE, BUT NOT ALL ITS TASKS STARTED', self._tasks, config, store,
                 self.services)
        self.holds = False              # the next one may wait for the folder of another library
        self._do('ITS DISK SPACE WAS NOT LOOKED AT', router.disk_space.check)

    def _still(self):
        """Right before it is served, under the router's lock."""
        with self._cond:
            if self._gives_up():
                return False
            self.open = True
            return True

    def _undo(self):
        """Nothing of a try that failed is alive when this ends."""
        self._sure = False                      # before its lock is let go
        for step in (self._end_readings, self._leave_tier, self._let_go, self._unlock):
            self._do('A TRY TO OPEN IT WAS NOT UNDONE', step)
        self.library = self.store = self.claim = None
        with self._cond:
            self.holds = self._ready = False
            self._lost = None

    def _end_readings(self):
        for each in (getattr(self.store, 'retained_monitor', None),
                     getattr(self.store, 'readings', None)):
            if each is not None:
                each.close()
                self._until(lambda each=each: not each.still_running())

    def _leave_tier(self):
        cloud = getattr(self._router, 'cloud', None)
        library = None if cloud is None else cloud.of(self.name)
        if library is not None:
            cloud.remove(self.name)
            self._until(lambda: not cloud.inside(library))

    def _let_go(self):
        if self.claim is not None:
            # One release, for as long as it takes: its last write, of one that
            # was given up, would go over the record of the next try.
            self.claim.release(threading.TIMEOUT_MAX / 2)

    def _unlock(self):
        if self.store is not None:
            self.store.close()

    def _do(self, failed, step, *args):
        """What does not end the thread of the library when it fails."""
        try:
            step(*args)
        except Exception:
            logging.exception('ETAPE ERROR: LIBRARY %s: %s', self.name, failed)

    @staticmethod
    def _until(done):
        while not done():
            time.sleep(0.2)


class LibraryOpeners:
    """Those of a server, in the order of its configuration."""

    def __init__(self, openers=()):
        self._openers = {opener.name: opener for opener in openers}
        self._known = {}                # _epochs() of all, when start() found no node
        for opener in self._openers.values():
            opener.others = [other for other in self._openers.values() if other is not opener]
        self._closing = threading.Event()

    def start(self):
        """They look at their folders, and none is taken before free() of each:
        LeaseHeld, for the whole start, when a node has the lease of one."""
        for opener in self._openers.values():
            opener.start()
        for opener in self._openers.values():
            opener.unleased()
        self._known = _epochs(self._openers.values())

    def still_unleased(self):
        """With the locks of the libraries that the main thread opens, and before
        it opens a ledger of theirs: LeaseHeld, for the whole start, when a node
        has taken the lease of one of these since start()."""
        _ask_again(self._openers.values(), self._known)

    def get(self, name):
        return self._openers.get(name)

    def serve(self, router, tasks):
        """Once the server listens: the ones that are missing go on alone."""
        missing = [opener for opener in self._openers.values() if not opener.open]
        for opener in missing:
            opener.serve(router, tasks)
        if missing:
            threading.Thread(target=self._watch, args=(missing,), name='etape-missing',
                             daemon=True).start()

    def _watch(self, missing):
        while not self._closing.wait(1.0) and any(not opener.open for opener in missing):
            for opener in missing:
                opener.watch()

    def late(self):
        """Those that opened after the start: once this is closed, all of them."""
        return [opener for opener in self._openers.values()
                if opener.open and not opener.handed]

    def stuck(self):
        """Those of a try that has not ended, whose folder is still taken."""
        return [opener for opener in self._openers.values() if opener.stuck()]

    def close(self):
        """No library opens from now on, and what the tries in course have is
        let go: CLOSE seconds for all of them together."""
        self._closing.set()
        for opener in self._openers.values():
            opener.end()
        limit = time.monotonic() + CLOSE
        for opener in self._openers.values():
            opener.join(max(0.0, limit - time.monotonic()))
