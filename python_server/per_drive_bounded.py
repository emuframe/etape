"""An order of the STC that reads a library's folder, for as long as the STC
waits and no longer (D208, design 154).

SCRA, SCRV, RMMQ, RMMR and AUDT come by the control session, one for all the
libraries of a system, or by an idle unit session that the STC borrows.  It
gives each of them 5 seconds and then takes the session for lost and opens it
again; but the thread that reads a folder on the network that does not answer
stays in it, its unit (or the control session) is DEVICE IN USE until it
does, and the scratch mounts of the libraries whose folder answers fail.

So that work runs in a thread of its own, one at a time a library, and who
asks waits WAIT seconds at most: from then on, until the folder answers, the
next ones are not even begun and are told at once.  The work given up ends by
itself when the folder answers; what it did is what an order whose answer was
lost did before.
"""
import logging
import threading
import time

WAIT = 4.0              # seconds; the STC gives 5 (ETAPETCP SALIMIT)
# A scratch mount waits for a server that it loses and asks again for some 30
# s (D111); a folder silent for longer than that is said, not waited for.
GIVE_UP = 30.0


class NotNow(OSError):
    """The folder does not answer.  silent: for how many seconds."""

    def __init__(self, text, silent):
        super().__init__(text)
        self.silent = silent


def ended_within(seconds, works):
    """works: {key: callable}, each in a thread of its own and all at once,
    `seconds` at most: the keys of those that ended.  What waits longer waits
    for a folder that does not answer, and is left to it."""
    ended = {}

    def run(key, work):
        try:
            work()
        except Exception:
            logging.exception('ETAPE %s: its end failed', key)
        ended[key] = True
    threads = [threading.Thread(target=run, args=one, name=f'etape-end-{one[0]}', daemon=True)
               for one in works.items()]
    limit = time.monotonic() + seconds
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(max(0.0, limit - time.monotonic()))
    return [key for key in works if key in ended]


def bounded(owner, work):
    """work(), as an order of what has `orders` (a store, an audit journal);
    one that has none runs it here."""
    orders = getattr(owner, 'orders', None)
    return work() if orders is None else orders.run(work)


class Bounded:
    """wait: who asks waits these seconds (None: WAIT, the STC's).  lost: what
    the log says there is none of while the folder does not answer."""

    def __init__(self, name, clock=time.monotonic, wait=None,
                 lost='no scratch volume and no notice of it'):
        self.name, self.clock, self.wait, self.lost = name, clock, wait, lost
        self._cond = threading.Condition()
        self._began = None              # when the work in course did
        self._said = False

    def run(self, work):
        """What work() gives or raises; NotNow when it, or the one before it,
        does not end in time."""
        wait = WAIT if self.wait is None else self.wait
        end, done = self.clock() + wait, []
        with self._cond:
            while self._began is not None:
                self._wait_until(min(end, self._began + wait))
            self._began = self.clock()

        def go():
            try:
                done.append((work(), None))
            except BaseException as exc:        # the caller's, whatever it is
                done.append((None, exc))
            with self._cond:
                self._began, said, self._said = None, self._said, False
                self._cond.notify_all()
            if said:
                logging.warning('ETAPE %s: its folder answers again', self.name)
        try:
            threading.Thread(target=go, name=f'etape-order-{self.name}', daemon=True).start()
        except RuntimeError:                    # the system gives no more: here, as before
            go()
        with self._cond:
            while not done:
                self._wait_until(end)
        result, error = done[0]
        if error is not None:
            raise error
        return result

    def at_work(self):
        """A work has begun and has not ended (one that was given up, too)."""
        with self._cond:
            return self._began is not None

    def _wait_until(self, end):
        """A change, or NotNow at `end` (with _cond held)."""
        now = self.clock()
        if now < end:
            self._cond.wait(end - now)
            return
        silent = now - self._began
        if not self._said:
            self._said = True
            logging.error('ETAPE %s: its folder has not answered in %.0f s: %s until it does',
                          self.name, silent, self.lost)
        raise NotNow(f'{self.name}: its folder does not answer', silent)
