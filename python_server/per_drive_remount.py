"""The remount loop guard: a mount z/OS keeps rejecting is refused.

An ETAPE cartridge always carries an IBM VOL1 (require_vol1).  A job that
asks for it with a label type the product does not serve (NL, AL, NSL)
gets it mounted; z/OS reads the VOL1 at load point, rejects the cartridge
(IEC502E K dddd,volser,SL) and asks for it again (IEC501A M
dddd,volser,NL), and the STC, the operator of the library, mounts the
same cartridge again: about eight mounts a second until somebody cancels
the job (seen on z/OS on 23-11: 1,017 mounts of SA0996 on the 0D03 in
two minutes).  A real operator would stop after a few; so does the
server.

What the server sees of one turn of that loop (the relay's frames of
23-11) is a mount like any other that reads little: MNTS, the two read
windows every mount starts with (the STC's label read at load point and
its first read-ahead), an FSYN with nothing written, UMNT, and the next
MNTS of the same volume on the same unit some 30 ms later, the whole
turn in 120 ms.  A BLP read of the header labels looks the same, and so
do job steps that allocate the volume and never open it (D154, issue
#430: six IEFBR14 steps with the DD and a seventh that reads were refused,
NLGH3 JOB09439; the same with BLP, NLGH3N JOB09510).  On the wire nothing
tells them apart.

What does is what z/OS says on the unit (design 132.16).  The operator of
a real drive knows z/OS rejected a cartridge by what the drive shows: once
it is loaded and read, z/OS writes the serial number and label type of a
volume "that has been accepted for processing" on its display, steady
(MSGDISP VERIFY; LOAD DISPLAY format 001, a blank, the VOLSER and the
label type); a rejected one never gets it, and the mount message comes
again.  z/OS writes it after the tape management system's verdict and
only when the volume is accepted (seen on z/OS on 25-11: a volume
DFSMSrmm rejected, EDG4006E, was read at load point and unloaded with no
such display; an accepted one had it right after its label reads).  The
STC says, at the unload of each mount, what z/OS did with it
(per_drive_protocol.Unloaded: it read the tape, it wrote VERIFY of the
volume; CAP_VERIFY), and the guard counts turns by it:

  a cycle     a mount z/OS read and did not accept, whatever its label
              type, unloaded within unmount_s, with nothing written, no
              positioning, no read past the mount's first windows and no
              file start in the audit trail (the OCE exit records one
              when an OPEN accepts the volume; a rejected volume never
              has one), followed within gap_s by the next mount of the
              same volume on the same unit by the same job with the same
              label type;
  the count   the cycles in a row of one (unit, volume); anything else
              starts again from zero: a mount z/OS never read (a step
              that allocates the volume and does not open it), one it
              accepted (VERIFY), one whose unload says nothing (the STC
              could not tell), a mount that was used, one that stayed
              longer or was not unloaded (a lost session), a mount that
              failed, a longer gap, another volume on the unit, the
              volume on another unit, another job, a request with another
              label type (another request of z/OS, not the one that
              repeats), a file start of that volume on that unit, a GAP
              record of that unit (audit records lost: one may have been
              a file start);
  the limit   when `limit` cycles have gone by, the mount that closes the
              last one is refused, and so is every mount of that volume
              on that unit by that job for cooldown_s; then everything is
              as before.

So steps that allocate a volume and never open it are no loop, with any
label type (H3 of review REV16 is gone), nor are steps whose OPEN z/OS
accepts, and a loop of SL remounts would end like the NL one, with a
reason of its own (reason_of).  None of those is documented or seen where
the library checks the VOL1 of what it mounts: z/OS and DFSMSrmm end the
job of a specific request they reject (EDG4006E, IEC145I 413-08; design
132.15, docs/reviews/AN_REV18_P21_20261125.md), but a tape management
system or an installation exit may reject the right volume and have it
mounted again (the volume mount exit: return code 8, DFSMS Installation
Exits), and the operator would see exactly what is counted here.

The label type of the request (position 8 of z/OS's mount message, which
the STC sends in the MNTS: CAP_MNTLBL, design 132) decides nothing of what
is counted.  It tells one request from another: a request with another
label type ends the row, and an SL request of a library that checks the
VOL1 of every cartridge it mounts (require_vol1) is served in the
cool-down of a loop of requests of another kind (NLGH1C: the step that
looped asked NL; the next step of the job reads the same volume with SL:
it is not that loop), with a row of its own.

The cool-down is the job's that looped (review REV16, H1): another job
that wants the volume on that unit is served at once and starts a row of
its own, as a library that keeps no memory from one job to the next; the
job that looped stays refused until its cool-down ends.  A job is the
MNTS job fields (name, JOBID and user; the system is in the unit).  When
either side has none (a session without CAP_MNTJOB) two jobs cannot be
told apart and the mount is refused: the safe default.

The audit trail comes late: the STC sends its records at most once a
second (ETAPEMN ETAPMAU: MAGAP, 1 s between two AUDT, on a manager pass
every 100 ms), so the file start of a quick job step can arrive after the
next step's mount.  Before it refuses, the mount that closes the last
cycle waits up to AUDIT_SETTLE_S for one: a file start (or a GAP) of that
unit in that time means z/OS opened the volume, and the mount is served
and the row starts again.  A loop never has one (1,017 mounts of 23-11,
not a single file start); the refusal comes that much later, once.

And the guard refuses only what the audit trail could have cleared (review
REV16, H2), should a VERIFY ever go unseen (an installation exit may
change its text: IGXMSGEX).  The trail is best effort (per_drive_audit:
"Tape service never depends on the audit trail"), so the guard does not
refuse, and the mount is served (Unproven: one WARNING line, never silent)

  - while no live session of the unit's system has accepted CAP_AUDIT: a
    server whose audit journal could not be opened offers none, and an
    STC that asks for none sends no record (audit_session);
  - for AUDIT_PAUSE_S after an AUDT of that system that the server
    refused or answered later than the STC waits (audit_trouble): the STC
    then sends nothing for 60 s (ETAPETCP TDAUDT, AXPAUSET), and the file
    starts of those 60 s come after it.

The STC and the server are of one level: the guard has no rule for a STC
that does not say what z/OS did.  The service does not tell the guard of
the mounts of a session without CAP_VERIFY (it says so once, a WARNING at
its HELO): they are neither counted nor refused.  "enabled": false turns
the guard off for every unit; what each unload says stays in the server's
log either way (ETP2 UMNT ... read= verify=).

A unit is the session's (per_drive_ownership.unit_key): the device, or
(system, device) in a server of several z/OS systems, so the 0D03 of two
systems are two units.  Other volumes on the unit and the volume on other
units are served during the cool-down, and so is another job.

The refusal is the server's ordinary one (status 5, the session kept, no
ledger, catalog or scratch state touched): the STC says ETAP593W with the
reason, a specific mount ends (IEC145I 413-08) with the unit free and a
scratch candidate is replaced by another (designs 32d-4 and 91.17).  The
reason fits the 40 bytes ETAP593W shows.

Nothing is kept on disk: a server that starts again counts from zero.
"""
from dataclasses import dataclass
import math
import threading
import time

from per_drive_protocol import LABEL_SL

KEYS = ('enabled', 'limit', 'unmount_s', 'gap_s', 'cooldown_s')
# ETAP593W shows the first 40 bytes of the server's reason (design 91.17).
REASON_LENGTH = 40
LIMITS = (2, 100)
SECONDS = (0.1, 60)
COOLDOWN = (1, 3600)
# The longest a refusal waits for a late file start: the STC's AUDT pace
# (1 s) and its manager pass (100 ms), with room.  An MNTS has 60 s to be
# answered (15 s with SERVERIP2; ETAPETCP A_MSUB).
AUDIT_SETTLE_S = 1.5
# How long the audit trail of a system is taken as paused after an AUDT
# the server refused or answered late: the STC's pause (ETAPETCP TDAUDT,
# AXPAUSET, 60 s), its exchange (AXLIMIT, 5 s) and its pace (1 s), with
# room.  And what "late" is: the STC gives the whole exchange AXLIMIT (5
# s); the server sees only its own part of it, so a second less.
AUDIT_PAUSE_S = 75.0
AUDIT_SLOW_S = 4.0
NO_AUDIT_SESSION = 'no session of its system accepted CAP_AUDIT'
AUDIT_PAUSED = 'its audit trail is paused after an AUDT that failed'


@dataclass(frozen=True)
class RemountPolicy:
    """The "remount_loop" of a configuration: enabled; limit, the cycles
    in a row after which the next mount is refused; unmount_s, the longest
    a mount of a cycle stays; gap_s, the longest from its unload to the
    next mount; cooldown_s, how long the refusal lasts."""
    enabled: bool = True
    limit: int = 5
    unmount_s: float = 2.0
    gap_s: float = 2.0
    cooldown_s: float = 30.0

    @property
    def reason(self):
        """The refusal's text, for the operator's ETAP593W: the loop of
        a request that is not SL (a cartridge with a VOL1 asked as NL is
        the one known)."""
        return f'REMOUNT LOOP: {self.limit} REJECTIONS (NL LABEL?)'

    def reason_of(self, label):
        """The refusal's text for a loop of requests of that label type:
        the volume of an SL request is no NL question (design 132.16)."""
        if label == LABEL_SL:
            return f'REMOUNT LOOP: {self.limit} REJECTIONS BY Z/OS'
        return self.reason

    def describe(self, audit_journal=None):
        """What the start line says of it.  audit_journal: whether the
        server has its audit journal (None: not said); without one the
        guard is armed and refuses nothing (REV16, H2), and the line says
        so: "refuses": false, "because": "no audit journal"."""
        if not self.enabled:
            return {'enabled': False}
        out = {'enabled': True, 'limit': self.limit, 'unmount_s': self.unmount_s,
               'gap_s': self.gap_s, 'cooldown_s': self.cooldown_s}
        if audit_journal is not None:
            out['refuses'] = bool(audit_journal)
            if not audit_journal:
                out['because'] = 'no audit journal'
        return out


def _seconds(value, low, high):
    # An integer of any size is compared as it is: math.isfinite of one
    # past the floats is an OverflowError, not a ValueError (REV16, P3-4).
    if type(value) is int:
        return low <= value <= high
    return type(value) is float and math.isfinite(value) and low <= value <= high


def remount_policy(value):
    """The "remount_loop" of a configuration: {"enabled": true | false,
    "limit": 2-100, "unmount_s": 0.1-60, "gap_s": 0.1-60, "cooldown_s":
    1-3600}, each key optional.  Absent or null: the defaults (on, 5, 2, 2
    and 30).  ValueError on anything else."""
    if value is None:
        return RemountPolicy()
    if not isinstance(value, dict) or not set(value) <= set(KEYS):
        if isinstance(value, dict):
            from per_drive_config import key_problems
            problems = key_problems(value, (), KEYS)
        else:
            problems = 'not a JSON object'
        raise ValueError(f'remount_loop takes {", ".join(KEYS)}, each optional: {problems}')
    enabled = value.get('enabled', RemountPolicy.enabled)
    if type(enabled) is not bool:
        raise ValueError('remount_loop enabled must be true or false')
    limit = value.get('limit', RemountPolicy.limit)
    if type(limit) is not int or not LIMITS[0] <= limit <= LIMITS[1]:
        raise ValueError(f'Invalid remount_loop limit: {LIMITS[0]} to {LIMITS[1]} cycles')
    times = {}
    for key, (low, high) in (('unmount_s', SECONDS), ('gap_s', SECONDS),
                             ('cooldown_s', COOLDOWN)):
        times[key] = value.get(key, getattr(RemountPolicy, key))
        if not _seconds(times[key], low, high):
            raise ValueError(f'Invalid remount_loop {key}: {low:g} to {high:g} seconds')
    return RemountPolicy(enabled, limit, float(times['unmount_s']), float(times['gap_s']),
                         float(times['cooldown_s']))


@dataclass(frozen=True)
class Refusal:
    """A mount the guard refuses: reason, the answer's text; first, the
    mount that closed the last cycle (the others fall in its cool-down);
    cycles, how many went by; seconds, what is left of the cool-down."""
    reason: str
    first: bool
    cycles: int
    seconds: float


@dataclass(frozen=True)
class Unproven:
    """A loop the guard counted and does not refuse (REV16, H2): the mount
    is served.  why: what is missing for a file start to have cleared it
    (NO_AUDIT_SESSION, AUDIT_PAUSED); first: say it (those of the next
    cooldown_s are not said again); cycles, how many went by."""
    why: str
    first: bool
    cycles: int


class _Run:
    """The mounts in a row of one volume on one unit."""
    __slots__ = ('volume', 'job', 'label', 'count', 'mounted', 'unmounted', 'used')

    def __init__(self, volume, job, label):
        self.volume, self.job, self.label = volume, job, label
        self.count = 0              # the cycles in a row so far
        self.mounted = None         # when its last mount was served
        self.unmounted = None       # when that mount was unloaded
        self.used = False           # that mount was used


class RemountGuard:
    """One for the whole server (every library's sessions share it).  The
    service tells it each mount asked (arriving), served (mounted) and
    unloaded (unmounted, with whether it was used and what the STC says
    z/OS did with it) of a session with CAP_VERIFY, each file start of
    the audit trail (opened), and what becomes of that trail: each session
    that accepted CAP_AUDIT and its end (audit_session) and each AUDT that
    failed (audit_trouble).  clock: seconds that never go back; settle_s:
    the longest a refusal waits for a late file start (AUDIT_SETTLE_S);
    pause_s: how long a failed AUDT keeps it from refusing
    (AUDIT_PAUSE_S)."""

    def __init__(self, policy=None, clock=time.monotonic, settle_s=AUDIT_SETTLE_S,
                 pause_s=AUDIT_PAUSE_S):
        self.policy = policy if policy is not None else RemountPolicy()
        self.clock = clock
        self.settle_s = settle_s
        self.pause_s = pause_s
        self._lock = threading.Condition()
        self._runs = {}             # unit -> _Run
        self._units = {}            # volume -> the unit of its run
        # (unit, volume) -> (when its cool-down ends, its job, the label
        # type of the request that looped)
        self._refused = {}
        self._settling = {}         # (unit, volume) -> [flag] of each refusal waiting
        self._audit = {}            # system -> its live sessions with CAP_AUDIT
        self._paused = {}           # system -> until when its audit trail is paused
        self._said = {}             # (unit, volume) -> until when its Unproven is not said

    def arriving(self, unit, volume, job='', label=None, vol1=False):
        """A mount of volume asked on unit by job (the MNTS job fields; ''
        without them), before it is served; label: the label type of the
        request (per_drive_protocol.mount_label: 'S', 'N', 'A', 'X', ' ',
        '?'), None when the MNTS has none; vol1: the unit's library
        checks, at every mount, that the cartridge has the VOL1 of the
        volume asked (its require_vol1).  None: go on.  A Refusal: this
        mount is refused; nothing else is to be done with it.  An
        Unproven: go on too; a loop that is not refused, for the caller to
        say.  The mount that closes the last cycle may wait here up to
        settle_s."""
        policy = self.policy
        if not policy.enabled:
            return None
        key = (unit, volume)
        with self._lock:
            now = self.clock()
            held = self._refused.get(key)
            if held is not None:
                until, looper, looped = held
                if now >= until:
                    del self._refused[key]
                elif label == LABEL_SL and vol1 and looped != LABEL_SL:
                    # The loop was of requests of another kind, and this
                    # one, SL on a library that checks the VOL1, is not
                    # that loop (NLGH1C).  Served, with a row of its own
                    # from mounted(), where what z/OS does with it is
                    # counted; the cool-down stays.
                    pass
                elif not job or not looper or job == looper:
                    # The job that looped, or a job that cannot be named
                    # (no CAP_MNTJOB on either side: two jobs are not told
                    # apart, so the refusal stays, the safe default).
                    return Refusal(policy.reason_of(looped), False, policy.limit,
                                   until - now)
                # Another job (REV16, H1): served, with a row of its own
                # from mounted(); the cool-down stays the looper's.
            run = self._runs.get(unit)
            if run is None:
                return None         # mounted() starts its run
            if run.volume != volume or run.job != job or run.label != label:
                # Another volume, another job or another label type
                # (another request of z/OS): the row ends.
                self._drop(unit)
                return None
            cycle = (run.mounted is not None and run.unmounted is not None and not run.used
                     and run.unmounted - run.mounted <= policy.unmount_s
                     and now - run.unmounted <= policy.gap_s)
            run.count = run.count + 1 if cycle else 0
            # Until mounted() says it was served, this arrival is no mount:
            # a mount that fails for a reason of its own ends the row.
            run.mounted = run.unmounted = None
            run.used = False
            if run.count < policy.limit:
                return None
            cycles = run.count
            # REV16, H2: no refusal that a file start could not have
            # cleared.  Without the trail there is nothing to wait for.
            system = unit[0] if isinstance(unit, tuple) else None
            why = self._no_trail(system, now)
            if why is None:
                if self._file_start_came(key):
                    return None     # z/OS opened it: opened() started the row again
                if (self._runs.get(unit) is not run or run.count != cycles
                        or run.mounted is not None):
                    # The lock was free while it waited and another session
                    # of the unit (a successor) asked or mounted meanwhile:
                    # the row is that one's now, and this is no refusal of
                    # its mounts (REV16, the second review's F3).
                    return None
                now = self.clock()
                why = self._no_trail(system, now)   # an AUDT failed meanwhile
            self._drop(unit)
            if why is not None:
                first = now >= self._said.get(key, now)
                if first:
                    self._said = {other: end for other, end in self._said.items() if end > now}
                    self._said[key] = now + policy.cooldown_s
                return Unproven(why, first, cycles)
            # The cool-downs that ended and nobody asked about again go.
            self._refused = {other: kept for other, kept in self._refused.items()
                             if kept[0] > now}
            self._refused[key] = (now + policy.cooldown_s, job, label)
            return Refusal(policy.reason_of(label), True, cycles, policy.cooldown_s)

    def _no_trail(self, system, now):
        """With the lock held: why no file start of system's units can be
        expected now (NO_AUDIT_SESSION, AUDIT_PAUSED), or None."""
        if not self._audit.get(system):
            return NO_AUDIT_SESSION
        until = self._paused.get(system)
        if until is not None:
            if now < until:
                return AUDIT_PAUSED
            del self._paused[system]
        return None

    def audit_session(self, system, session, live):
        """A session of system (None in a server that names none) accepted
        CAP_AUDIT (live True) or ended (False); session: what names it
        (its token).  The records of a system's units come by any of its
        sessions that has the capability (the control session first)."""
        if not self.policy.enabled:
            return
        with self._lock:
            if live:
                self._audit.setdefault(system, set()).add(session)
            else:
                sessions = self._audit.get(system)
                if sessions is not None:
                    sessions.discard(session)
                    if not sessions:
                        del self._audit[system]

    def audit_trouble(self, system):
        """An AUDT of system was refused or answered late: its STC pauses
        the audit (60 s) and its file starts come after that; no refusal
        on its units for pause_s."""
        if not self.policy.enabled:
            return
        with self._lock:
            self._paused[system] = self.clock() + self.pause_s

    def _file_start_came(self, key):
        """With the lock held: wait up to settle_s for opened() of key (the
        lock is released while waiting).  True: one came."""
        if self.settle_s <= 0:
            return False
        flag = [False]
        self._settling.setdefault(key, []).append(flag)
        try:
            deadline = time.monotonic() + self.settle_s
            while not flag[0]:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._lock.wait(left)
            return flag[0]
        finally:
            waiting = self._settling[key]
            waiting.remove(flag)
            if not waiting:
                del self._settling[key]

    def mounted(self, unit, volume, job='', label=None):
        """The mount arriving() let go on was served (label as there)."""
        if not self.policy.enabled:
            return
        with self._lock:
            now = self.clock()
            other = self._units.get(volume)
            if other is not None and other != unit:
                self._drop(other)   # the volume went to another unit
            run = self._runs.get(unit)
            if run is None or run.volume != volume or run.job != job or run.label != label:
                self._drop(unit)    # another volume, another job's mount or request
                run = self._runs[unit] = _Run(volume, job, label)
                self._units[volume] = unit
            run.mounted, run.unmounted, run.used = now, None, False

    def unmounted(self, unit, volume, used, zos=None):
        """The volume was unloaded from unit (UMNT); used: something was
        written, the tape was positioned or read past its first windows;
        zos: what the STC says z/OS did with the mount (design 132.16:
        per_drive_protocol.Unloaded), None when its UMNT says nothing (it
        could not tell).  The mount can be a cycle only if z/OS read the
        tape and did not accept the volume; one that says nothing is
        none."""
        if not self.policy.enabled:
            return
        with self._lock:
            now = self.clock()
            run = self._runs.get(unit)
            if run is None or run.volume != volume or run.mounted is None:
                return
            if run.unmounted is None:
                run.unmounted = now
            rejected = zos is not None and zos.rejected
            run.used = run.used or bool(used) or not rejected

    def opened(self, unit, volume=None):
        """The audit trail has a file start of volume on unit (or the end
        of a file that was open): an OPEN accepted it, so z/OS is not
        rejecting it.  volume None: a GAP record of the unit (records lost;
        one may have been that), taken as one of each volume.  The record
        may come a moment after its mount was unloaded, or while a refusal
        waits for it: the row ends either way, the waiting mount is served
        and a refusal in force is lifted, whoever's job the record is.  A
        record that comes late can lift a refusal that began after it:
        that only serves `limit` mounts more.  A record sent again is not
        said here: the service leaves it out (REV16, P3-3)."""
        if not self.policy.enabled:
            return

        def hit(key):
            return key[0] == unit and (volume is None or key[1] == volume)
        with self._lock:
            woken = False
            for key, waiting in self._settling.items():
                if hit(key):
                    for flag in waiting:
                        flag[0] = woken = True
            if woken:
                self._lock.notify_all()
            for key in [key for key in self._refused if hit(key)]:
                del self._refused[key]
            run = self._runs.get(unit)
            if run is not None and (volume is None or run.volume == volume):
                run.count = 0
                run.used = True

    def refused(self):
        """{(unit, volume): seconds left} of the refusals in force."""
        with self._lock:
            now = self.clock()
            return {key: held[0] - now for key, held in self._refused.items() if held[0] > now}

    def _drop(self, unit):
        run = self._runs.pop(unit, None)
        if run is not None and self._units.get(run.volume) == unit:
            del self._units[run.volume]
