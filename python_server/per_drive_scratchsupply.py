"""The scratch supply of the stand-alone libraries: a warning per medium,
never a refusal.

A stand-alone library is ETAPE's own: no OAM watches its scratch volumes,
and a scratch mount that finds none ends with ETAP522E on z/OS.  As OAM
does for an SMS tape library (the Scratch Threshold of each media type in
ISMF, message CBR3660A), the server warns before that: every
interval_seconds (60) one thread counts the scratch volumes of each medium
of each stand-alone library (MEDIA1 to MEDIA4 of its drive type), those a
scratch mount can still take (SCRATCH in its catalog, neither reserved nor
mounted nor retained).  D156 (27-11): its first look is an interval after
the start; the management API looks at a library when it shows it and at
once after each change it makes to its volumes or scratch.  One look at a
time, so the API's look after a change is the last word.

A medium is "ok" or "low" (fewer scratch volumes than its threshold, 0
included).  Its threshold is the library's "scratch_threshold" of that
medium, or by default 10 % of its configured volumes, rounded up (2 at
least when it has two or more, so a few volumes are low before none; 1
with one; 0 with none, but 1 for the first medium of a library with no
volume at all: empty, as a scratch mount there finds none); 0 is no
warning.  As CBR3660A, a low medium is ok again only above twice its
threshold, so a supply that hovers at it does not log a line a minute; or,
when twice its threshold is more than its volumes, with all of them
scratch (a threshold above half the volumes can be ok again).

D155 (27-11): a scratch mount takes any SCRATCH volume of the library,
whatever its medium (per_drive_standalone.reserve; the SCRA of z/OS names
none), so a medium at 0 is only low while another has one; the library and
its media with a threshold are "empty" when none of its media has one a
scratch mount can take: the ETAP522E case.  An SMS library's scratch is
OAM's: it is counted for the API, never warned about here.

The log says what the web shows: while the library is empty, one ERROR
line for it (not one per medium); when it has scratch again, one line for
it followed by one for each medium still low; otherwise one line for each
medium that turns low or back to ok (none for a first look that finds it ok).
With every threshold of the library at 0 it stays ok: nothing is said.  Each line is one JSON event on the standard
output ("scratch_supply"; "medium" null for the library's own); the
management API shows the states (GET /api/v1/status, "scratch_supply";
each library's "scratch_media" and "scratch_state").  It only reads.
"""
import logging
import math
import threading

from per_drive_policy import CARTRIDGE, DRIVE_MEDIA

DEFAULT_PERCENT = 10
INTERVAL_SECONDS = 60.0
STATES = ('ok', 'low', 'empty')           # the worst last


def medium_of(config, volume):
    """The medium of a volume of this library: MEDIA2 (ECCST) or MEDIA4
    (EHPCT) when its list names it, else its drive type's base one."""
    if volume in config.eccst_volumes:
        return 'MEDIA2'
    if volume in config.ehpct_volumes:
        return 'MEDIA4'
    return DRIVE_MEDIA.get(config.drive_type, DRIVE_MEDIA['3480'])[0]


def _media(config):
    return DRIVE_MEDIA.get(config.drive_type, DRIVE_MEDIA['3480'])


def volumes_by_medium(config):
    """{medium: configured volumes} of each medium of the drive type."""
    counts = {medium: 0 for medium in _media(config)}
    for volume in config.policy.volumes or ():
        medium = medium_of(config, volume)
        counts[medium] = counts.get(medium, 0) + 1
    return counts


def default_threshold(volumes):
    """10 % of a medium's volumes, rounded up; 2 at least with two or more
    (with 1, scratch < 1 is never low: ok, then empty), 1 with one."""
    if volumes <= 0:
        return 0
    return max(min(volumes, 2), math.ceil(volumes * DEFAULT_PERCENT / 100))


def thresholds(config, volumes=None):
    """{medium: (threshold, is_default)} of each medium of the library.  A
    library with no volume at all has the default 1 for its first medium
    (the one a volume takes without a medium list), so it is empty: any
    scratch mount there ends with ETAP522E.  A medium with none in a
    library with volumes of another keeps 0 (no warning)."""
    volumes = volumes_by_medium(config) if volumes is None else volumes
    configured = dict(getattr(config, 'scratch_threshold', ()) or ())
    media = _media(config)
    none_at_all = not any(volumes.values())

    def default(medium):
        if none_at_all and medium == media[0]:
            return 1
        return default_threshold(volumes.get(medium, 0))

    return {medium: ((configured[medium], False) if medium in configured
                     else (default(medium), True))
            for medium in media}


def classify(scratch, threshold, previous=None, volumes=None):
    """'ok', 'low' or 'empty': no threshold is ok; none is empty; under the
    threshold is low; a medium that was low (or empty) stays low until it
    is above twice its threshold (CBR3660A's default) or, with fewer
    volumes than that, until all its volumes (when given) are scratch."""
    if threshold <= 0:
        return 'ok'
    if scratch <= 0:
        return 'empty'
    if scratch < threshold:
        return 'low'
    if (previous in ('low', 'empty') and scratch <= 2 * threshold
            and (volumes is None or scratch < volumes)):
        return 'low'
    return 'ok'


def worst(states):
    """The worst of these states, or None when there is none."""
    states = [state for state in states if state in STATES]
    return max(states, key=STATES.index) if states else None


def _available(config, store):
    """{medium: scratch volumes a scratch mount can take}."""
    counts = {medium: 0 for medium in _media(config)}
    catalog = getattr(store, 'standalone', None)
    if catalog is None:
        return counts
    entries, reserved, _ = catalog.view()
    try:
        mounted = set(store.catalog.snapshot())
    except Exception:
        mounted = set()
    retained = set()
    monitor = getattr(store, 'retained_monitor', None)
    if monitor is not None:
        retained = set(monitor.volumes)     # replaced whole, never changed
    configured = config.policy.volumes or ()
    for volume, entry in entries.items():
        if (volume in configured and entry.get('status') == 'SCRATCH'
                and volume not in reserved and volume not in mounted
                and volume not in retained):
            medium = medium_of(config, volume)
            counts[medium] = counts.get(medium, 0) + 1
    return counts


def evaluate(config, store, previous=None):
    """The scratch supply of a stand-alone library: {"state", "scratch"
    (what a scratch mount can take, every medium), "media": {medium:
    {"cartridge", "volumes", "scratch", "threshold", "threshold_default",
    "state"}}}; previous: {medium: state} of the last look (the way back
    from low).  D155: a medium at 0 is low while the library has scratch
    of another medium (a scratch mount takes it); empty only when the
    library has none."""
    previous = previous or {}
    volumes = volumes_by_medium(config)
    scratch = _available(config, store)
    available = sum(scratch.values())
    media = {}
    for medium, (threshold, default) in thresholds(config, volumes).items():
        state = classify(scratch.get(medium, 0), threshold, previous.get(medium),
                         volumes.get(medium, 0))
        if state == 'empty' and available > 0:
            state = 'low'
        media[medium] = {'cartridge': CARTRIDGE[medium], 'volumes': volumes.get(medium, 0),
                         'scratch': scratch.get(medium, 0), 'threshold': threshold,
                         'threshold_default': default, 'state': state}
    return {'state': worst(m['state'] for m in media.values()) or 'ok', 'scratch': available,
            'media': media}


def notices(before, after):
    """What changed from the last look (before; None: a first one) to
    this one (after), as the web shows it: [(medium, previous)], medium
    None for the library's own line.  While the library is empty, its
    line only (once); when it has scratch again, its line, then each
    medium low now; otherwise each medium that changed (on a first look,
    each one not ok)."""
    was = before['state'] if before else None
    if after['state'] == 'empty':
        return [] if was == 'empty' else [(None, was)]
    seen = {m: e['state'] for m, e in before['media'].items()} if before else {}
    out = [(None, 'empty')] if was == 'empty' else []
    for medium, entry in after['media'].items():
        if before is None or was == 'empty' or medium not in seen:
            if entry['state'] != 'ok':
                out.append((medium, seen.get(medium)))
        elif entry['state'] != seen[medium]:
            out.append((medium, seen[medium]))
    return out


class ScratchSupplyMonitor:
    """The scratch supply of every stand-alone library; emit(event) gets
    each line it logs (notices)."""

    def __init__(self, emit=None):
        self.emit = emit or (lambda event: None)
        self._lock = threading.Lock()
        self._last = {}                     # library -> its last evaluation
        # D156: one look at a time, from the count to its lines, with the
        # configuration the server runs when it counts.  So the look the API
        # makes right after a change is the last word: a look that counted
        # before it (the thread's, or a GET's with the configuration it
        # read before the change) never stores nor logs after it.  Taken
        # before any lock of a store (evaluate takes those) and by no
        # caller that holds one; library() only takes _lock.
        self._looking = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self._pairs = None
        self.interval = INTERVAL_SECONDS

    def _running(self, config, store):
        """The configuration the server runs now for this store (the API
        replaces it when it registers volumes); the one given without
        pairs() (not started) or when pairs() has no such library."""
        if self._pairs is not None:
            for running, other in self._pairs():
                if other is store and running.name == config.name:
                    return running
        return config

    def update(self, config, store):
        """Count the library now, against its last states; report what
        changed (notices).  Returns the evaluation."""
        with self._looking:
            config = self._running(config, store)
            with self._lock:
                before = self._last.get(config.name)
            previous = {m: e['state'] for m, e in before['media'].items()} if before else {}
            result = evaluate(config, store, previous)
            with self._lock:
                self._last[config.name] = result
            for medium, was in notices(before, result):
                self._report(config.name, result, medium, was)
        return result

    def _report(self, name, result, medium, previous):
        if medium is None:                      # the library's own line
            state, count = result['state'], result['scratch']
            self.emit({'event': 'scratch_supply', 'library': name, 'medium': None,
                       'state': state, 'previous': previous, 'scratch': count,
                       'threshold': None})
            if state == 'empty':
                logging.error('ETAPE ERROR: LIBRARY %s HAS NO SCRATCH VOLUMES - A SCRATCH '
                              'MOUNT ENDS WITH ETAP522E', name)
            else:
                logging.warning('ETAPE: LIBRARY %s HAS SCRATCH VOLUMES AGAIN: %d SCRATCH '
                                'VOLUMES', name, count)
            return
        entry = result['media'][medium]
        state, count, threshold = entry['state'], entry['scratch'], entry['threshold']
        self.emit({'event': 'scratch_supply', 'library': name, 'medium': medium, 'state': state,
                   'previous': previous, 'scratch': count, 'threshold': threshold})
        if state == 'low':
            # At 0 the library has scratch of another medium (else it is
            # empty): a scratch mount takes it.
            logging.warning('ETAPE WARNING: LIBRARY %s %s SCRATCH LOW: %d SCRATCH VOLUMES, '
                            'THRESHOLD %d - ADD VOLUMES%s', name, medium, count, threshold,
                            ' (SCRATCH MOUNTS TAKE THE OTHER MEDIA OF THE LIBRARY)'
                            if count == 0 else '')
        else:
            logging.warning('ETAPE: LIBRARY %s %s SCRATCH BACK TO OK: %d SCRATCH VOLUMES, '
                            'THRESHOLD %d', name, medium, count, threshold)

    def library(self, name):
        """The last evaluation of a library, or None (never looked at)."""
        with self._lock:
            result = self._last.get(name)
        if result is None:
            return None
        return {'state': result['state'],
                'media': {m: dict(e) for m, e in result['media'].items()}}

    def check(self):
        """Look at every stand-alone library of pairs() once (each look
        with the configuration running then, update)."""
        for config, store in list(self._pairs() if self._pairs is not None else ()):
            if getattr(config, 'standalone', False):
                self.update(config, store)

    def _run(self):
        while not self._stop.wait(self.interval):
            try:
                self.check()
            except Exception:                   # a warning: never stops the service
                logging.exception('ETAPE scratch supply check failed')

    def start(self, pairs, interval=INTERVAL_SECONDS):
        """pairs(): the [(LibraryConfiguration, store)] of the server now
        that are open (LibraryRouter.open, so a volume registered while running
        is counted, and a library that was missing once it opens).
        D156 (27-11): the first look an interval after the start, then one
        every interval: a start looked at once, and the installer, which
        registers the volumes of a new stand-alone library through the API
        right after the start, left its ERROR alone in the new log.  The
        management API looks at a library (update) when it shows it and
        after each change it makes to its volumes or scratch."""
        self._pairs, self.interval = pairs, float(interval)
        self._thread = threading.Thread(target=self._run, name='etape-scratch-supply',
                                        daemon=True)
        self._thread.start()
        return self

    def close(self, timeout=1.0):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
