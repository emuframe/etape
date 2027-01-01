"""Design 190: what each unit does now, and one line of the audit for each mount.

An operator who looks at a unit asks which job has it, since when, whether it
reads or writes and how much.  The server knows it in pieces, and each at its
own moment:

  the mount (MNTS)       the volume, and the job, its number and its user when
                         z/OS could say whose request it was (design 42.8);
                         never the step nor the data set
  the opening of a file  the job again, its step and its data set: the record of
                         z/OS (AUDT) that comes a second or two after it
  each WBAS and RABS     the bytes, not compressed, and the blocks
  the unload (UMNT)      the end; or the end of its session

So a unit may have a tape and no job that is known: job_from says where the
name came from (mount, open, or before: that of the mount that this one goes on
with), and null that nobody has said it.

Two threads change a Use and none waits.  The thread of the sockets adds to its
counters, as it does to those of the metrics (one writer, no lock); the rest is
changed under a lock that is never held while a folder is asked.

When the volume leaves the unit its line goes to the journal of the audit, the
same files and the same chain: {"event": "USE"}, with the bytes, the seconds of
unit and the job.  A thread of this module writes it, DELAY seconds later: the
answer to a UMNT never waits for a folder, and the opening of a file that comes
after it is still in time to name its job.  All those that are due go in one
write: a stop with every unit mounted has a few seconds for them.  What z/OS
tells later than that is in its own records, not in this line.

Nobody sends a line again, as the STC does with a record: while the journal
does not take them, for it hangs or for it fails, they wait here.  Those that
do not fit in PENDING are lost, and so are those that wait when the server
ends: the log says how many.  A server that dies leaves no line of what was
mounted then (its openings are there).
"""
from collections import deque
import logging
import re
import threading
import time

from per_drive_audit import _parse
from per_drive_journals import Damaged
from per_drive_times import epoch, utc_stamp

EVENT = 'USE'
DELAY = 5.0                 # seconds from the unload to its line
PENDING = 10000             # lines that wait for the journal
BATCH = 256                 # of them, in one write
RETRY, RETRY_MOST = 5.0, 300.0      # seconds until one that failed is tried again
CLOSE_TRIES, CLOSE_PAUSE = 2, 0.2   # and at the end of the server
ASKED = 60.0                # z/OS asks every few seconds for a mount that waits
HISTORY = 8                 # the mounts of a unit that a late record may be of
LEARN = 20000               # lines of the journal looked at, at the start
CLOSE_WAIT = 5.0
NAMES = ('job', 'jobid', 'user', 'step', 'procstep', 'dsn', 'file', 'open', 'opened')
UNLOADED, LOST = 'unloaded', 'lost'
LEARNT = -1                 # the mgen of a use that is known by its line: no record is of it
# Why a mount waits, by what the service raised for it (its class).
WAITS = {'InTheCloud': 'recall', 'BeingRead': 'image', 'LibraryMissing': 'library'}
# Of whom a line of the journal is, without its parse.
LINE_DEVICE = re.compile(rb'"device":"([0-9A-F]{4})"')
LINE_SYSTEM = re.compile(rb'"system":"([^"]*)"')


def _stamp(when):
    return None if when is None else utc_stamp(when)


class Use:
    """A volume in a unit, from its mount to its end."""

    def __init__(self, unit, library, volume, mode=None, since=None, size=None):
        self.system, self.device = unit
        self.library, self.volume, self.mode, self.since = library, volume, mode, since
        self.size = size            # of its image when it was mounted
        self.ended = self.how = self.image_bytes = None
        self.again = False          # it began with the remount of a read recovery
        self.lined = False          # it has a line in the journal, or one that waits
        self.resumed = False        # it goes on with one that has a line of its own
        self.mgen = None            # the number of the mount in the records of z/OS
        self.job = self.jobid = self.user = self.step = self.procstep = None
        self.dsn = self.file = self.open = self.opened = self.job_from = None
        self.opens = 0
        self.file_open = False
        self.bytes_written = self.bytes_read = self.blocks_written = self.blocks_read = 0
        self.moved_at = self.moving = None

    def moved(self, command, size, blocks, now):
        """A WBAS or a RABS was answered.  Only the thread of the sockets."""
        if command == b'WBAS':
            self.bytes_written += size
            self.blocks_written += blocks
            self.moving = 'write'
        elif command == b'RABS':
            self.bytes_read += size
            self.blocks_read += blocks
            self.moving = 'read'
        else:
            return
        self.moved_at = now

    def named(self, names, source):
        """The job of a mount or of an opening: what it does not say stays."""
        for name in ('job', 'jobid', 'user'):
            if names.get(name):
                setattr(self, name, names[name])
                self.job_from = source

    def opening(self, entry):
        self.named(entry, 'open')
        for name in ('step', 'procstep', 'dsn', 'file', 'open'):
            setattr(self, name, entry.get(name))
        self.opened = entry.get('time') or entry.get('received')
        self.opens += 1
        self.file_open = True

    def view(self, now, jobs=True):
        """As the management API gives it; jobs: who asks may read the audit."""
        ended = self.ended or None          # 0.0: it is not known when
        out = {'volume': self.volume, 'library': self.library, 'mode': self.mode,
               'since': _stamp(self.since), 'ended': _stamp(ended), 'how': self.how,
               'seconds': None if self.since is None
               else max(0, round((now if ended is None else ended) - self.since)),
               'job_from': self.job_from, 'opens': self.opens, 'file_open': self.file_open,
               'moving': self.moving, 'moved_at': _stamp(self.moved_at),
               'bytes_written': self.bytes_written, 'bytes_read': self.bytes_read,
               'blocks_written': self.blocks_written, 'blocks_read': self.blocks_read}
        out.update((name, getattr(self, name) if jobs else None) for name in NAMES)
        return out

    def line(self):
        """The fields of its line in the audit."""
        out = {'device': self.device, 'library': self.library, 'volume': self.volume,
               'mode': self.mode, 'job': self.job, 'jobid': self.jobid, 'user': self.user,
               'step': self.step, 'dsn': self.dsn, 'opens': self.opens,
               'mounted': _stamp(self.since), 'ended': _stamp(self.ended),
               'seconds': max(0, round(self.ended - self.since)),
               'bytes_written': self.bytes_written, 'bytes_read': self.bytes_read,
               'blocks_written': self.blocks_written, 'blocks_read': self.blocks_read,
               'image_bytes': self.image_bytes,
               'grown_bytes': None if None in (self.image_bytes, self.size)
               else self.image_bytes - self.size,
               'how': self.how, 'resumed': self.resumed}
        return out if self.system is None else dict(out, system=self.system)


class _Unit:
    """What is known of a unit: the mounts it had, the one that waits and the
    last that was refused."""

    def __init__(self):
        self.uses = deque(maxlen=HISTORY)       # the oldest first
        self.waiting = self.refused = None

    @property
    def last(self):
        return self.uses[-1] if self.uses else None


class Uses:
    """The uses of every unit of a server (LibraryRouter.uses).  A unit is
    (its system or None, its four digits)."""

    def __init__(self, clock=time.time, monotonic=time.monotonic, delay=DELAY, pending=PENDING):
        self.clock, self.monotonic, self.delay = clock, monotonic, delay
        self.pending = pending
        self._cond = threading.Condition()
        self._units = {}
        self._due = deque()         # (when, Use) of the lines that are not written yet
        self._writing = []          # and the uses of those that are being written
        self._refused = False       # the last write failed
        self._closing = False
        self._journal = self._lines = self.directory = None
        self._thread = None
        self.missed = 0             # mounts without a line since the last one written

    # -- what the sessions say -------------------------------------------------
    def mounted(self, unit, library, volume, mode, names=None, size=None, again=False):
        """A mount was answered well: its Use, to which the thread of the
        sockets counts.  again: the remount of a read recovery, whose job
        has not noticed that its session was lost."""
        now = self.clock()
        with self._cond:
            of = self._units.setdefault(unit, _Unit())
            of.waiting = of.refused = None
            last = of.last
            if last is not None and last.ended is None:
                self._end(last, LOST, None, now)        # its session never said its end
            goes_on = (again and last is not None and last.volume == volume
                       and last.how != UNLOADED)
            if goes_on and self._withdraw(last):
                last.ended = last.how = last.image_bytes = None
                return last
            use = Use(unit, library, volume, mode, now, size)
            use.named(names or {}, 'mount')
            use.again = again
            if goes_on:
                self._after(use, last)
            of.uses.append(use)
        return use

    @staticmethod
    def _after(use, last):
        """use goes on with last: the job is the same one, and so is the mount
        for who counts them, when last has its line."""
        use.resumed = last.lined
        if use.job is not None:
            return                              # an opening said it meanwhile
        for name in NAMES:
            setattr(use, name, getattr(last, name))
        if last.mgen != LEARNT:
            use.mgen = last.mgen
        use.job_from = None if use.job is None else 'before'

    def refused(self, unit, library, volume, status, text, names=None, why=None):
        """A mount was not done.  why: one of WAITS' values, and z/OS asks
        again; None, and its job is told."""
        now, at = self.clock(), self.monotonic()
        with self._cond:
            of = self._units.setdefault(unit, _Unit())
            told = dict({'job': None, 'jobid': None, 'user': None}, **(names or {}),
                        volume=volume, library=library, text=text)
            if why is None:
                of.waiting, of.refused = None, dict(told, status=status, at=now)
                return
            before = of.waiting
            same = (before is not None and before['volume'] == volume
                    and at - before['asked'] < ASKED)
            of.waiting = dict(told, why=why, asked=at, since=before['since'] if same else now)

    def ended(self, use, how, size=None):
        """The volume left the unit.  size: the bytes of its image, or None."""
        with self._cond:
            if use.ended is None:
                self._end(use, how, size, self.clock())

    def _end(self, use, how, size, now):
        use.ended, use.how, use.image_bytes, use.file_open = now, how, size, False
        if self._thread is None:
            return                              # no journal: only what is asked now
        if len(self._due) >= self.pending:
            self._due.popleft()[1].lined = False
            if not self.missed:
                logging.error('ETAPE: %d lines of use wait for the audit journal, and no more fit: '
                              'the oldest are lost, and the use report has none of their mounts',
                              self.pending)
            self.missed += 1
        use.lined = True
        self._due.append((self.monotonic() + self.delay, use))
        self._cond.notify_all()

    def _withdraw(self, use):
        """Its line has not been written: it is not, for the use goes on."""
        for entry in self._due:
            if entry[1] is use:
                self._due.remove(entry)
                return True
        return self._thread is None

    # -- what the records of z/OS say ------------------------------------------
    def heard(self, entry):
        """A record that the journal has just stored (AuditJournal.on_record).
        It never raises."""
        try:
            if entry.get('event') in ('START', 'END'):
                with self._cond:
                    self._hear(entry)
        except Exception:
            logging.exception('ETAPE: a record of the audit was not told to its unit')

    def _hear(self, entry):
        of = self._units.get((entry.get('system'), entry['device']))
        if of is None:
            return
        def of_its_job(use):
            return use.jobid in (None, entry.get('jobid') or use.jobid)
        uses = [use for use in of.uses if use.volume == entry['volume']]
        same = [use for use in reversed(uses) if use.mgen == entry['mgen']]
        # A new mount for z/OS is the oldest of this volume that no record has
        # been of, as in the mount log (per_drive_audit.MountLog).  The last:
        # a tape that stays in its unit from one job to the next.
        use = (next(filter(of_its_job, same), None)
               or next((use for use in uses if use.mgen is None and of_its_job(use)), None)
               or next((use for use in same if use.ended is None), None))
        if use is None:
            return
        use.mgen = entry['mgen']
        if entry['event'] == 'START':
            use.opening(entry)
            use.file_open = use.ended is None
        else:
            use.file_open = False

    # -- who asks --------------------------------------------------------------
    def unit(self, system, device, jobs=True):
        """{'use', 'last_use', 'waiting', 'refused'} of a unit, each of them
        None when there is none."""
        now, at = self.clock(), self.monotonic()
        out = dict.fromkeys(('use', 'last_use', 'waiting', 'refused'))
        with self._cond:
            of = self._units.get((system, device))
            if of is None:
                return out
            uses = list(of.uses)
            waits = of.waiting is not None and at - of.waiting['asked'] < ASKED
            out['waiting'] = self._told(of.waiting, jobs) if waits else None
            out['refused'] = self._told(of.refused, jobs)
            if uses and uses[-1].ended is None:
                out['use'] = uses.pop().view(now, jobs)
            if uses:
                out['last_use'] = uses[-1].view(now, jobs)
        return out

    @staticmethod
    def _told(told, jobs):
        """A mount that waits or that was refused, as it is given."""
        if told is None:
            return None
        out = {key: _stamp(value) if key in ('since', 'at') else value
               for key, value in told.items() if key != 'asked'}
        return out if jobs else dict(out, job=None, jobid=None, user=None)

    def of_volume(self, library, volume, jobs=True):
        """(the use of now of a volume, with its system and its device, or
        None; the mounts of it that wait, the same)."""
        now, at, use, waiting = self.clock(), self.monotonic(), None, []
        with self._cond:
            for (system, device), of in self._units.items():
                last, told = of.last, of.waiting
                if (last is not None and last.ended is None
                        and (last.library, last.volume) == (library, volume)):
                    use = dict(last.view(now, jobs), system=system, device=device)
                if (told is not None and (told['library'], told['volume']) == (library, volume)
                        and at - told['asked'] < ASKED):
                    waiting.append(dict(self._told(told, jobs), system=system, device=device))
        return use, waiting

    # -- the journal -----------------------------------------------------------
    def start(self, journal, lines=None, directory=None):
        """journal: the audit's (AuditJournal), told each record from now on.
        lines(): its lines, the newest first, from which the last job of each
        unit is learnt.  directory: of the library whose folder it is in."""
        self._journal, self._lines, self.directory = journal, lines, directory
        journal.on_record = self.heard
        self._thread = threading.Thread(target=self._run, name='etape-uses', daemon=True)
        self._thread.start()
        return self

    def close(self):
        """The lines that wait are written now, and no more is waited for the
        folder than for the others."""
        with self._cond:
            self._closing = True
            self._cond.notify_all()
        if self._thread is None:
            return
        self._thread.join(CLOSE_WAIT)
        with self._cond:
            left = len(self._writing) + len(self._due)
        if left and self._thread.is_alive():
            logging.error('ETAPE: %d lines of use are not written yet: the folder of the audit '
                          'journal does not answer', left)

    def _run(self):
        try:
            self._learn()
        except Exception:
            logging.exception('ETAPE: the last job of each unit is not known')
        pause = tries = 0
        while lines := self._next():
            if self._journal.events(EVENT, lines):
                self._written()
                pause = 0
                continue
            with self._cond:
                if not self._refused:
                    self._refused = True
                    logging.error('ETAPE: the audit journal does not take the lines of use: they '
                                  'wait, and the use report has none of these mounts until it does')
                if not self._closing:
                    pause = min(2 * pause, RETRY_MOST) or RETRY
                    self._cond.wait_for(lambda: self._closing, pause)
                    continue
                tries += 1
                if tries < CLOSE_TRIES:
                    self._cond.wait(CLOSE_PAUSE)
                    continue
                lost = len(self._writing) + len(self._due)
                self._writing = []
                self._due.clear()
            logging.error('ETAPE: %d mounts have no line of use: the audit journal did not take '
                          'them before the end of the server', lost)

    def _written(self):
        with self._cond:
            missed, self.missed, refused, self._refused = self.missed, 0, self._refused, False
            self._writing = []
        if missed or refused:
            logging.warning('ETAPE: the audit journal takes the lines of use again%s',
                            f': {missed} mounts did not fit, and have none' if missed else '')

    def _next(self):
        """The lines of the uses that go to the journal now, _writing: those of
        the last write, if it failed, or those that are due.  None at the end."""
        with self._cond:
            while not self._writing:
                now = self.monotonic()
                while (self._due and len(self._writing) < BATCH
                       and (self._closing or self._due[0][0] <= now)):
                    self._writing.append(self._due.popleft()[1])
                if self._writing:
                    break
                if self._closing:
                    return None
                self._cond.wait(self._due[0][0] - now if self._due else None)
            return [use.line() for use in self._writing]

    def _learn(self):
        """After a restart, the last use of each unit, as the journal has it:
        its line, or the last opening that the server that died left."""
        found = {}
        try:
            self._look_for(found)
        except (OSError, Damaged) as exc:
            logging.warning('ETAPE: the last job of each unit is not known from the audit '
                            'journal: %s', exc)
        with self._cond:
            for unit, use in found.items():
                of = self._units.setdefault(unit, _Unit())
                if not of.uses:
                    of.uses.append(use)
                elif (of.uses[0].again and of.uses[0].volume == use.volume
                        and use.how != UNLOADED):
                    self._after(of.uses[0], use)

    def _look_for(self, found):
        for n, line in enumerate(self._lines() if self._lines is not None else ()):
            if n >= LEARN or self._closing:
                break
            if b'"event":"USE"' not in line and b'"event":"START"' not in line:
                continue
            device, system = LINE_DEVICE.search(line), LINE_SYSTEM.search(line)
            if device is None:
                continue
            unit = system and system[1].decode('ascii', 'replace'), device[1].decode('ascii')
            if unit in found:
                continue
            try:
                found[unit] = self._from(unit, _parse(line + b'\n')[0])
            except (ValueError, KeyError, TypeError):
                continue                        # a torn or damaged line

    @staticmethod
    def _from(unit, entry):
        """The Use that a line of the journal is of."""
        use = Use(unit, entry.get('library'), entry['volume'], entry.get('mode'))
        if entry['event'] == 'START':
            use.opening(entry)
            use.mgen, use.file_open, use.ended, use.how = entry['mgen'], False, 0.0, LOST
            return use
        use.named(entry, 'before')
        use.mgen, use.lined = LEARNT, True
        use.since, use.how = epoch(entry['mounted']), entry['how']
        use.ended = epoch(entry['ended'])
        use.step, use.dsn, use.opens = entry.get('step'), entry.get('dsn'), entry['opens']
        for name in ('bytes_written', 'bytes_read', 'blocks_written', 'blocks_read'):
            setattr(use, name, entry[name])
        return use
