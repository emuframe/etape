"""A library whose folder is not there yet, as the rest of the server sees it.

The server serves the libraries that answer while the network folder of another
one does not (a NAS that is off), and that one comes in by itself when it is
back.  Until then the router has an AwaitedLibrary in the place of its store, so
that a question about its units or its volumes still finds whose they are: one
that forgot it would tell z/OS that a good volume does not exist.

It answers from the configuration and from memory.  It has no folder and nothing
here waits, so a missing library slows no other one.  What z/OS is told with it:

  HELO of its units    as if it were open, with the capabilities of its type: a
                       unit that is refused can make the ACTIVATE of all fail;
  MNTS of its volumes  that it waits, and z/OS asks again until it is open; 1 for
                       a scratch candidate and for the remount of a read
                       recovery, which cannot wait (per_drive_service);
  SCRV of its volumes  ignored (3).  The volume stays private, the safe side;
                       they are counted, and when it opens, or this server ends,
                       the log says how many and which job sends them again
                       (say_notices);
  SCRA of its units    not now (5): neither "none is left" nor a session cut;
  RMMQ and RMMR        no step, and not the one that was asked for (1).

Never that a volume needs recovery (4: DFSMSrmm would hold a good one) nor
StoreUnavailable (it closes the port of every library).
"""
import logging
import threading
import time

from per_drive_bounded import GIVE_UP, NotNow
from per_drive_ownership import OwnershipCatalog
from per_drive_protocol import CONTROL_DEVICE, SCRA_NOT_STANDALONE
from per_drive_times import utc_stamp

# Why it is missing: the code, and the words of the alert.
REASONS = {
    'unreached': 'ITS FOLDER IS NOT REACHED',
    'not_mounted': 'ITS FOLDER IS NOT MOUNTED',
    'empty': 'ITS FOLDER IS EMPTY',
    'held': 'ANOTHER SERVER HAS ITS FOLDER',
    'failed': 'IT COULD NOT BE OPENED',
}
MISSING, OPENING = 'missing', 'opening'
IGNORED, NOT_OURS = 3, 2            # of a scratch notice (SCRV)
SAID_EVERY = 300                    # seconds between two lines of a mount that waits


class AwaitedLibrary:
    """config: its LibraryConfiguration, whose folder may not be resolved;
    reason (one of REASONS) and text: why it is missing.  Who opens it says how
    it goes with opening() and failed(), and LibraryRouter.publish puts the
    store in its place: opened is then true, and the sessions that began here
    begin again."""

    # What a store has of its folder, or gets before anybody sees it.
    audit = standalone = cloud = storage = retained_monitor = None
    store_id = None                 # the server's, as in every store: the HELO gives it
    folder = None                   # resolved by who opens it, once that is known

    def __init__(self, config, reason='unreached', text='', clock=time.monotonic):
        self.name, self.policy, self.clock = config.name, config.policy, clock
        self.write_pipeline = config.write_pipeline
        self.MOUNT_SLOTS = len(config.policy.devices) * (len(config.systems) or 1)
        self.catalog = OwnershipCatalog()       # of its sessions: in memory
        self.scratch = _Scratch(self, config.standalone)
        self.rmm = _Rmm()
        self.state, self.reason, self.text = MISSING, reason, text
        self.since, self._began = utc_stamp(time.time()), clock()
        self.notices = 0                        # of a return to scratch, not applied
        self._submit = None                     # the job that sends them again, once it is said
        self.opened = False
        self._lock, self._said = threading.Lock(), {}

    # -- for who opens it
    def opening(self):
        """A try begins."""
        self.state = OPENING

    def failed(self, reason, text):
        """And this is how it went: it is still missing."""
        self.reason, self.text, self.state = reason, text, MISSING

    def lasted(self):
        """For how many seconds it has been missing, in this process."""
        return self.clock() - self._began

    # -- what the operator is told
    def missing(self):
        """Why it is not in service and since when."""
        return {'reason': self.reason, 'text': self.text, 'since': self.since}

    def answer(self):
        """The text of a mount that is not done: 40 characters at most, as
        every one that a message of z/OS shows."""
        if self.state == OPENING:
            return f'LIBRARY {self.name} IS BEING OPENED'
        return f'LIBRARY {self.name} IS MISSING: {self.reason.replace("_", " ").upper()}'

    def say_notices(self, submit):
        """The scratch notices that were not applied, if there are any."""
        with self._lock:
            self._submit, notices = submit, self.notices
        self._warn(notices, submit)

    def ignored(self):
        """One more.  Who sent it may have found this library just before the
        store took its place: after say_notices() it is said on its own."""
        with self._lock:
            self.notices += 1
            submit = self._submit
        if submit is not None:
            self._warn(1, submit)

    def _warn(self, notices, submit):
        if notices:
            logging.warning(
                'ETAPE WARNING: LIBRARY %s: %d SCRATCH NOTICE%s OF DFSMSRMM CAME WHILE IT WAS '
                'MISSING AND %s NOT APPLIED: SUBMIT %s', self.name, notices,
                *(('', 'WAS') if notices == 1 else ('S', 'WERE')), submit)

    def says(self, volume):
        """Whether the log has to say now that a mount of this volume waits:
        z/OS asks every few seconds, for as long as it takes."""
        now = self.clock()
        with self._lock:
            if now - self._said.get(volume, float('-inf')) < SAID_EVERY:
                return False
            self._said[volume] = now
            return True

    # -- what a session asks of its store
    @property
    def max_block(self):
        return self.policy.max_block

    @property
    def counts_cartridge(self):
        return self.policy.capacity_mode == 'device'

    def open_session(self, device, wait_timeout=0, system=None):
        if device != CONTROL_DEVICE:
            self.policy.require_device(device)
        return self.catalog.open_session(device, wait_timeout, system=system)

    def begin_session_retirement(self, session):
        self.catalog.begin_retirement(session)

    def disconnect(self, session):
        self.catalog.disconnect(session)

    def retains(self, volume):
        return False

    def mounted(self, volume):
        return False

    def reserve_scratch(self, device, system=None):
        if not self.scratch.standalone or device not in self.policy.devices:
            return SCRA_NOT_STANDALONE, None
        raise NotNow(f'LIBRARY {self.name} IS NOT OPEN', GIVE_UP)


class _Scratch:
    """In the place of its scratch state, or of its catalog."""

    def __init__(self, library, standalone):
        self._library, self.standalone = library, standalone
        self.volumes = library.policy.volumes or frozenset()

    def known(self):
        return {}

    def released(self, name, rmm_time=None):
        if name not in self.volumes:
            return NOT_OURS
        self._library.ignored()
        return IGNORED


class _Rmm:
    """In the place of its RMM agent: a new step comes of the next listing."""
    enabled, outstanding = False, None

    def next_step(self):
        return None

    def result(self, *_):
        return 1
