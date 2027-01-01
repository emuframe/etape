"""What a folder says, for who cannot wait for it (design 146.14).

A folder on the network may stop answering, and a read of it then never comes
back: an answer of the management API that read it would keep its thread, and
one of the API's few connections, for as long, and with a page that asks every
few seconds the API would soon have none.  So a thread reads it, one a folder,
and who asks waits until WAIT seconds after that read began: a folder that does
not answer costs that once, and from then on the answer is the last that it
gave, with its age.
"""
from collections import namedtuple
import logging
import threading
import time

WAIT = 5                        # seconds

# seen: what the last read that went well gave, or None: none has.  age: the
# seconds since it began, or None.  now: it began after the question.
Answer = namedtuple('Answer', 'seen age now')


class Look:
    """read(): what is asked for, in the thread of the look, one at a time.
    say(why): it did not answer in time, or gave an OSError; once, until it
    answers in time again."""

    def __init__(self, name, read, say, clock=time.monotonic):
        self.name, self.read, self.say, self.clock = name, read, say, clock
        self._seen = self._at = None
        self._cond = threading.Condition()
        self._asked = self._ended = 0       # the reads asked for, and those that ended
        self._well = 0                      # the last of them that went well
        self._began = None                  # when the one in course did (time.monotonic())
        self._unwell = False

    def ask(self):
        """A read begins, or will when the one in course ends: that one may
        have passed already what was changed before this question.  What this
        gives waits for it: Answer."""
        why = None
        with self._cond:
            want = self._ended + (1 if self._began is None else 2)
            if self._began is None:
                try:
                    threading.Thread(target=self._run, name=f'etape-look-{self.name}',
                                     daemon=True).start()
                except RuntimeError as exc:         # the system gives no more
                    why = self._first(str(exc))
                else:
                    self._began = time.monotonic()
            if self._began is not None:
                self._asked = max(self._asked, want)
        if why is not None:
            self.say(why)
        return lambda: self._answer(want)

    def _answer(self, want):
        why = None
        with self._cond:
            while self._ended < want and self._began is not None:
                left = self._began + WAIT - time.monotonic()
                if left <= 0:
                    why = self._first(f'the disk has not answered in {WAIT:g} seconds')
                    break
                self._cond.wait(left)
            answer = Answer(self._seen, self._age(), self._well >= want)
        if why is not None:
            self.say(why)
        return answer

    def age(self):
        with self._cond:
            return self._age()

    def last(self):
        """Answer, of the last read that went well: nothing is asked."""
        with self._cond:
            return Answer(self._seen, self._age(), False)

    def silent(self):
        """For how many seconds it has not answered: those of the read in
        course once they are WAIT, and 0.0 before.  It asks nothing."""
        with self._cond:
            lasts = 0.0 if self._began is None else time.monotonic() - self._began
        return lasts if lasts >= WAIT else 0.0

    def at_work(self):
        """A read is in course."""
        with self._cond:
            return self._began is not None

    def _age(self):
        return None if self._at is None else max(0, int(self.clock() - self._at))

    def _run(self):
        again = True
        while again:
            at, began, seen, well = self.clock(), time.monotonic(), None, False
            try:
                seen, well = self.read(), True
            except OSError as exc:
                with self._cond:
                    why = self._first(str(exc))
                if why is not None:
                    self.say(why)
            except Exception:
                logging.exception('ETAPE: the look at %s failed', self.name)
            with self._cond:
                self._ended += 1
                if well:
                    self._seen, self._at, self._well = seen, at, self._ended
                    if time.monotonic() - began < WAIT:
                        self._unwell = False
                again = self._asked > self._ended
                self._began = time.monotonic() if again else None
                self._cond.notify_all()

    def _first(self, why):
        """why, if it has not been said yet (with _cond held)."""
        said, self._unwell = self._unwell, True
        return None if said else why
