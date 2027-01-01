"""The counters of the tape protocol (design 175.2): requests, sessions, bytes
and times since the start, kept in memory for the metrics page.

One writer: only the thread of the sockets (DriveSocketServer.run) changes a
Meter, so a count is a plain += and no unit waits for another.  Nobody else
may: in a Python without the GIL two threads that add to one number lose more
than half of what they add, and the usual Python never shows it.  A worker
writes what only it knows (the bytes and blocks of a tape, the reading of an
image) in the Beat of its own request (per_drive_progress), and the thread of
the sockets takes it with the request's result.

There is a Meter for each library of each system, one for the control session
of each system and one for what comes before an accepted HELO.  All are made
at the start: a series is there with a 0 before its first count.  No name
comes from a client: a command that is not known is 'other'.

Any thread reads (Meters.rows, Meter.table, Histogram.buckets) without a lock
and without waiting: a count that is being made is in this reading or in the
next one.  Nothing here opens a file or names a volume, a job or a unit.  A
count that fails is one more in Meters.errors and nothing else: its request is
answered and its session goes on (DriveSocketServer._count).
"""
from bisect import bisect_left

COMMANDS = (b'HELO', b'MNTS', b'UMNT', b'WBAS', b'RABS', b'FSYN', b'AFSP', b'ABSP', b'ALOC',
            b'SCRA', b'SCRV', b'RMMQ', b'RMMR', b'AUDT')
OTHER = 'other'

# The status of an answer, or that there was none: a folder that does not
# answer, a fenced server and a protocol error end the session without one.
STATUSES = ('0', '1', '2', '3', '4', '5', '6', '7', 'none')
NO_ANSWER = 8

# Why a session ended.
CLOSED = 'closed'               # its client closed it, with nothing running
LOST = 'lost'                   # its connection failed: a reset, or nobody at the other end
SUPERSEDED = 'superseded'       # a newer session of its unit took its place
TIMEOUT = 'timeout'             # a request that did not come whole in time
PROTOCOL = 'protocol'           # what it sent is not ETP2, or not when it may
REFUSED = 'refused'             # with an answer that ends it (a volume that needs recovery)
GIVEN_UP = 'given_up'           # its client closed it with a request running
ERROR = 'error'                 # its request could not be answered
STOP = 'stop'                   # the server stops
UNSAID = 'other'
REASONS = (CLOSED, LOST, SUPERSEDED, TIMEOUT, PROTOCOL, REFUSED, GIVEN_UP, ERROR, STOP, UNSAID)

# The bounds of the histograms, in seconds.  z/OS gives an exchange up at 60;
# a mount waits up to 8 for an image that is being read, and has 15 with a
# second address (SERVERIP2).
SYNC_BOUNDS = (0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)
MOUNT_BOUNDS = (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 8, 15, 30, 60, 120, 300)


class Histogram:
    """How many times took at most each bound, and their sum."""
    __slots__ = ('bounds', 'counts', 'sum')

    def __init__(self, bounds):
        self.bounds, self.counts, self.sum = bounds, [0] * (len(bounds) + 1), 0.0

    def observe(self, seconds):
        self.counts[bisect_left(self.bounds, seconds)] += 1
        self.sum += seconds

    def buckets(self):
        """([(bound, how many took at most that)], how many in all, their
        sum).  The count is of the buckets that were copied, so that no bucket
        is ever above it; the sum may have one more or one less."""
        counts, total = list(self.counts), self.sum
        out, count = [], 0
        for bound, more in zip(self.bounds, counts):
            count += more
            out.append((bound, count))
        return out, count + counts[-1], total


class Meter:
    """The counts of one row (a system and a library).  The methods are for
    the thread of the sockets, but table(): anyone reads it, and the fields."""
    __slots__ = ('system', 'library', 'answers', 'other', 'times', 'write_seconds', 'read_seconds',
                 'received', 'sent', 'written', 'read', 'blocks_written', 'blocks_read',
                 'verify', 'verified', 'kept',
                 'opened', 'sessions', 'ended', 'mounts', 'unloaded', 'lost')

    def __init__(self, system='', library=''):
        self.system, self.library = system, library
        self.answers = {command: [0] * len(STATUSES) for command in COMMANDS}
        self.other = [0] * len(STATUSES)
        self.times = {b'FSYN': Histogram(SYNC_BOUNDS), b'UMNT': Histogram(SYNC_BOUNDS),
                      b'MNTS': Histogram(MOUNT_BOUNDS)}
        self.write_seconds = self.read_seconds = 0.0    # of every WBAS and every RABS
        self.received = self.sent = 0                   # ETP2 frames, as they travel
        # The tape's own bytes, not compressed, and its blocks, tape marks
        # too: what the WBAS wrote and what the RABS gave, which z/OS may not
        # read (the STC reads ahead).
        self.written = self.read = self.blocks_written = self.blocks_read = 0
        # The mounts that read an image whole to verify it, its bytes, and
        # the mounts that had nothing to read.
        self.verify, self.verified, self.kept = Histogram(MOUNT_BOUNDS), 0, 0
        self.opened = self.sessions = 0                 # ever, and now
        self.ended = dict.fromkeys(REASONS, 0)
        self.mounts = self.unloaded = self.lost = 0     # now; ended by UMNT, by the session

    def came(self, count):
        self.received += count

    def went(self, count):
        self.sent += count

    def done(self, command, status, seconds, beat):
        """A request has ended: status, an index of STATUSES; beat, what its
        worker says of it."""
        self.answers.get(command, self.other)[status] += 1
        if command == b'WBAS':
            self.write_seconds += seconds
            if not status:
                self.written += beat.size
                self.blocks_written += beat.blocks
        elif command == b'RABS':
            self.read_seconds += seconds
            if not status:
                self.read += beat.size
                self.blocks_read += beat.blocks
        elif command in self.times:
            self.times[command].observe(seconds)
            if command == b'MNTS':
                if beat.image_size:
                    self.verify.observe(beat.image_seconds)
                    self.verified += beat.image_size
                elif not status:
                    self.kept += 1

    def begin(self):
        """A session."""
        self.opened += 1
        self.sessions += 1

    def end(self, why):
        self.ended[why] += 1
        self.sessions -= 1

    def mounted(self):
        self.mounts += 1

    def unmounted(self, lost=False):
        """lost: by the end of its session, not by a UMNT."""
        self.mounts -= 1
        if lost:
            self.lost += 1
        else:
            self.unloaded += 1

    def table(self):
        """{command: {status: count}}, of every command, OTHER and status."""
        rows = [(command.decode('ascii'), counts) for command, counts in self.answers.items()]
        return {name: dict(zip(STATUSES, list(counts)))
                for name, counts in (*rows, (OTHER, self.other))}


class Meters:
    """The Meter of every library and control session of a LibraryRouter;
    without one, a single row."""

    def __init__(self, router=None):
        self.errors = 0                     # counts that failed
        self.unknown = Meter()              # what comes before an accepted HELO
        self._of, meters = {}, [self.unknown]
        systems = () if router is None else tuple(router.systems) or (None,)
        for system in systems:
            # Without systems the control session has no name of its own: its
            # row is the one of what is not known yet, for two rows with the
            # same labels would be one series twice.
            control = self.unknown
            if system is not None:
                control = Meter(system)
                meters.append(control)
            self._of[system, router.control(system)] = control
            for config, store in router.libraries_of(system):
                self._of[system, store] = each = Meter(system or '', config.name)
                meters.append(each)
        self._all = tuple(meters)

    def of(self, system, store):
        """The Meter of a session: its system (None: the server names none)
        and the store its HELO was given (LibraryRouter.route)."""
        return self._of.get((system, store), self.unknown)

    def opened(self, awaited, store):
        """A library that was missing is `store` now: it counts where it did."""
        for (system, known), meter in list(self._of.items()):
            if known is awaited:
                self._of[system, store] = meter

    def rows(self):
        """(system, library, Meter) of each, always the same and in the same
        order; '' for a system or a library that it does not have."""
        return ((each.system, each.library, each) for each in self._all)
