"""Design 100 (review REV4-1111, improvement 4; SRV-11 of the review of
08-11): the image scrub.

A mount checks the image against its ledger (Ledger.recover ->
image_evidence), but image_evidence reuses the evidence it verified while
the file's identity (size, times, inode, device) is unchanged, in memory
and across restarts (H3, .etape-evidence).  A file whose bytes change
without its identity changing (a disk that returns other data, a restore
that kept the times) is then served as it is.  The scrub reads every image
whose ledger is CLEAN again, at a bounded rate, oldest scrubbed first, and
compares what it reads with the ledger's committed evidence (SHA-256,
size, records).  A mismatch is journalled and reported, and the image's
cached evidence is dropped: the next mount reads it, finds the mismatch
and refuses the volume (RECOVERY REQUIRED), the path a damaged image has
always taken (it is then retained, and RMM's flows and the operator's
replacement take over).  The scrub never changes an image or a ledger.

A volume mounted, held or retained is skipped; if the image or the ledger
changes while it is read (a mount wrote it), the reading is discarded and
the volume is tried again later.  One thread for all the libraries, so the
rate is the server's, not each library's.

Design 179.  The rate is kept inside each image, a piece and its pause at a
time (Pace, D265), and whether the server stops or somebody wants the volume
is looked at before each piece and in each pause (D264): an image is open for
as long as its size takes at that rate, and the orders that move it wait for
it to be let go (OwnershipCatalog.reading).  An error of a disk leaves out its
volume, however many there are; only when the folder itself does not answer is
the rest of its library left for the next round.  It is said once, and the
thread goes on with the others (D266).  view() is what it says of itself, from
memory: the API, the metrics and the alert of a check that is late ask for it.
"""
import json
import logging
import os
from pathlib import Path
import threading
import time

import per_drive_cloudstate as cloudstate
import per_drive_durability as durability
import per_drive_evidence
import per_drive_fence as fence
import per_drive_reading as reading
from per_drive_durability import Ledger, RecoveryRequired
from per_drive_layout import ledger_path, state_path
from per_drive_times import epoch, utc_stamp

STATE = '.etape-scrub.json'
MISMATCHES = '.etape-scrub-mismatch.jsonl'
STAMP = '%Y-%m-%dT%H:%M:%S'
IDLE = 300.0                  # seconds between looks when nothing is due
DAY = 86400.0
LATE = 2                      # a check older than this many times its days is late
SAID = 10                     # the volumes with an error that the log names, of a library
VIEW = 'checked', 'never_checked', 'oldest', 'mismatches', 'last_mismatch', 'first_round', 'late'


def _now(now=None):
    return time.strftime(STAMP, time.localtime(now))


def _epoch(text):
    return time.mktime(time.strptime(text, STAMP))


class Pace:
    """D265: the rate, inside the image.  Called after each piece with its
    bytes, it waits for what they take at that rate, so that no second reads
    much more than its share.  It waited after the image: one of 20 GB was
    read as fast as the disk gave it, for minutes.

    The time of the read counts, up to WAIT: a disk that was slow for a while
    is not made up for with a burst.  A wait is never longer than WAIT, for a
    mount to get the image back (each: it gives the reading up by raising)
    within the second that per_drive_durability.replace_file tries for.
    wait(seconds) is that of the stop: True, at once, when it is set."""
    WAIT = 0.25

    def __init__(self, rate, wait, clock=time.monotonic):
        self.rate, self.wait, self.clock = rate, wait, clock
        # What it takes a WAIT to read, or the piece that it always was.
        self.chunk = min(durability._EVIDENCE_CHUNK, max(64 * 1024, int(rate * self.WAIT)))
        self._free = 0.0                        # when the next piece may be read

    def __call__(self, count, each=None):
        now = self.clock()
        self._free = max(self._free, now - self.WAIT) + count / self.rate
        while (left := self._free - now) > 0:
            if self.wait(min(left, self.WAIT)):
                return
            if each is not None:
                each()
            now = self.clock()


class LibraryScrub:
    """One library's part: its directory, its ownership catalog, its
    volumes and its scrub state (volume: {t, result})."""

    def __init__(self, directory, catalog, volumes, buffered=None):
        self.directory = Path(directory)
        self.catalog = catalog
        self.volumes = frozenset(volumes)
        self.buffered = buffered or (lambda volume: False)
        self.path = state_path(self.directory, STATE)
        self.stop = lambda: False       # ImageScrub's: the server stops
        self.away = False               # the last read failed, and its folder does not answer
        self.last_mismatch = None       # {volume, at}, also of one that is good again
        # Until the first list of what is due has been read, whole: what was
        # not read yet, or was read long ago, is not late in it.
        self.first_round = True
        self._kept = None               # when the state that was loaded was written
        self._unchecked = None          # with a ledger and never read, in the last list
        self._gone = frozenset()        # read once, and without a ledger in the last list
        self._aside = set()             # not to be read: retained, or in the cloud
        self._said = set()              # the volumes with an error that was said
        self.state, self.unread = {}, None      # unread: why its file could not be read
        try:
            self.state = self._load()
        except OSError as exc:
            self.unread = exc
            logging.warning('ETAPE image scrub state of %s not read (%s): it is read again before '
                            'it is written', self.directory, exc)

    @property
    def mismatches(self):
        """The volumes that the last read found damaged, for the alerts: they
        ask from their own thread while this one reads.  None: not known."""
        if self.unread is not None:
            return None
        gone = self._gone
        return frozenset(volume for volume, entry in list(self.state.items())
                         if entry['result'] == 'mismatch' and volume not in gone)

    def read_again(self):
        """A folder that failed is asked again: nothing is written over what it
        has (an image found damaged would be a good one), and no image is read
        meanwhile.  OSError while it fails."""
        if self.unread is not None:
            self.state, self.unread = self._load(), None

    def _load(self):
        try:
            body = json.loads(reading.read_text(self.path))
            entries = body['volumes'].items()
        except FileNotFoundError:
            return {}
        except (AttributeError, KeyError, TypeError, ValueError):
            logging.warning('ETAPE image scrub state of %s unreadable: started again',
                            self.directory)
            return {}
        out = {}
        for volume, entry in entries:
            try:
                if volume in self.volumes and entry['result'] in ('ok', 'mismatch'):
                    _epoch(entry['t'])
                    out[volume] = {'t': entry['t'], 'result': entry['result']}
            except (KeyError, TypeError, ValueError):
                continue
        # Design 179: a file of before it has none of these.
        self.first_round = body.get('first_round') is not False
        self._kept = epoch(body.get('generated')) or 0.0
        last = body.get('last_mismatch')
        if (isinstance(last, dict) and last.get('volume') in self.volumes
                and epoch(last.get('at')) is not None):
            self.last_mismatch = {'volume': last['volume'], 'at': last['at']}
        else:
            damaged = [(entry['t'], volume) for volume, entry in out.items()
                       if entry['result'] == 'mismatch']
            if damaged:
                when, volume = max(damaged)
                self.last_mismatch = {'volume': volume, 'at': utc_stamp(_epoch(when))}
        return out

    def save(self):
        self.read_again()
        body = {'schema': 1, 'generated': _now(), 'first_round': self.first_round,
                'last_mismatch': self.last_mismatch,
                'volumes': dict(sorted(list(self.state.items())))}
        wire = (json.dumps(body, sort_keys=True, indent=1) + '\n').encode('utf-8')
        fence.make_dir(self.path.parent, exist_ok=True)
        fence.write_atomic(self.path, wire, remember=True)     # S3: the owned-file guard

    def due(self, cutoff):
        """[(last scrub epoch or 0, volume)] of the volumes with a ledger not
        scrubbed since cutoff; none while its state is not read.  OSError when
        it is the folder that does not say which have one."""
        try:
            self.read_again()
        except OSError:
            return []
        if self._kept is not None and self._kept < cutoff:
            self.first_round = True             # it was off: what is old is no news
        self._kept = None
        out, never, gone = [], set(), set()
        for volume in self.volumes:
            if self.stop():
                return []
            entry = self.state.get(volume)
            last = _epoch(entry['t']) if entry else 0.0
            if last > cutoff:
                continue
            try:
                there = reading.present(ledger_path(self.directory, volume))
            except OSError as exc:
                if not self._answers():
                    raise
                self._failed(volume, 'ledger', exc)
            else:
                if not there:
                    if entry is not None:
                        if not self._answers():     # a mount point without its disk
                            raise reading.unreached(self.directory)
                        gone.add(volume)
                    continue
                out.append((last, volume))
            if entry is None:
                never.add(volume)
        self._unchecked, self._gone = never, frozenset(gone)
        return out

    def busy(self, volume):
        return self.catalog.taken(volume) or self.buffered(volume)

    def _answers(self):
        """Whether the folders of its tapes and of its ledgers do, asked after
        an error of a file: each other one of a folder that does not may take a
        minute to fail."""
        try:
            return all(map(reading.present, (self.directory, self.path.parent)))
        except OSError:
            return False

    def _failed(self, volume, what, exc):
        """An OSError of a file of the volume: said once, until it is read."""
        if volume in self._said:
            return
        self._said.add(volume)
        if len(self._said) <= SAID:
            logging.warning('ETAPE image scrub: the %s of %s could not be read (%s): it is tried '
                            'again at each round', what, volume, exc)
        elif len(self._said) == SAID + 1:
            logging.warning('ETAPE image scrub of %s: there are more of them, which are not named',
                            self.directory)

    def scrub(self, volume, now=None, pace=None):
        """('ok' | 'mismatch' | 'skipped', bytes read, detail).  pace: None,
        at the speed of the disk (an operator waits for it)."""
        self.away = False
        with self.catalog.reading(volume) as free:
            if not free or self.buffered(volume):
                return 'skipped', 0, self._why(volume)
            return self._scrub(volume, now, pace)

    def _why(self, volume):
        return 'taken by another order' if self.catalog.held(volume) else 'mounted'

    def _scrub(self, volume, now, pace):
        try:
            ledger = Ledger(self.directory, volume)
        except (RecoveryRequired, OSError, ValueError) as exc:
            if isinstance(exc, OSError):
                self.away = not self._answers()
                self._failed(volume, 'ledger', exc)
            else:
                self._aside.add(volume)
            return 'skipped', 0, f'ledger: {exc}'
        latest = ledger.latest
        if latest is None or latest['state'] != 'CLEAN':
            self._aside.add(volume)
            return 'skipped', 0, 'not CLEAN'      # retained: its own flows
        committed = latest['image']
        name = committed.get('name')
        if name != f'{volume}.aws':
            return 'skipped', 0, f'image {name}'
        path = self.directory / name
        digest = ledger.digest
        try:
            if cloudstate.in_cloud(self.directory, volume, ledger) is not None:
                self._aside.add(volume)
                return 'skipped', 0, 'in the cloud'     # design 146.10: nothing to read here
            self._aside.discard(volume)
            before = durability._file_identity(path)
            try:
                # D103 (#368): a mount that starts meanwhile, or an order that
                # moves it, gets the image back within one chunk (the first
                # sync of the mount replaces the file, which Windows refuses
                # while it is open).
                actual = durability._compute_evidence(
                    path, name, abort=lambda: self.stop() or self.busy(volume), pace=pace)
            except durability.EvidenceAborted:
                return 'skipped', 0, ('the server stops' if self.stop() else
                                      f'{self._why(volume)} while read')
            except RecoveryRequired as exc:
                actual = {'name': name, 'error': str(exc)}
            after = durability._file_identity(path)
            if (before != after or self.busy(volume)
                    or Ledger(self.directory, volume).digest != digest):
                return 'skipped', 0, 'changed while read'
        except OSError as exc:
            self.away = not self._answers()
            self._failed(volume, 'image', exc)
            return 'skipped', 0, f'read: {exc}'
        self._said.discard(volume)
        read = before[0] if isinstance(before, (list, tuple)) else 0
        if actual == committed:
            self.state[volume] = {'t': _now(now), 'result': 'ok'}
            return 'ok', read, ''
        key = os.path.abspath(path)
        with durability._EVIDENCE_LOCK:
            durability._EVIDENCE_CACHE.pop(key, None)
        # P3-1 (REV5-1111): the kept evidence (H3) without it too, at once.
        # The keeper saves every 10 minutes; a stop before its next save
        # loaded the entry again at the start, and the damaged image was
        # served.  A failed save does not lose the report (forget_mismatches
        # covers the start).
        try:
            per_drive_evidence.save(self.directory)
        except fence.Fenced:
            raise                               # HA2 2.2
        except Exception:
            logging.exception('ETAPE evidence cache of %s not saved after the scrub mismatch '
                              'of %s', self.directory, volume)
        record = {'volume': volume, 't': _now(now), 'committed': committed, 'read': actual,
                  'ledger_seq': latest['seq']}
        _append(state_path(self.directory, MISMATCHES), record)
        self.state[volume] = {'t': _now(now), 'result': 'mismatch'}
        self.last_mismatch = {'volume': volume, 'at': utc_stamp(now)}
        logging.error('ETAPE image scrub: %s does not match its committed evidence (%s, read %s): '
                      'its next mount is refused', volume, committed, actual)
        return 'mismatch', read, json.dumps(actual, sort_keys=True)

    def view(self, now, days):
        """How its check is going, from memory: each None is 'not known'."""
        out = dict.fromkeys(VIEW)
        if self.unread is not None:
            return out
        never, gone = self._unchecked, self._gone
        entries = {volume: entry for volume, entry in dict(self.state).items()
                   if volume not in gone}
        aside = set(self._aside)
        # As texts, which sort as the times they are: there may be 100,000.
        oldest = min((entry['t'] for volume, entry in entries.items() if volume not in aside),
                     default=None)
        when = None if oldest is None else _epoch(oldest)
        out.update(
            last_mismatch=self.last_mismatch, first_round=self.first_round, checked=len(entries),
            never_checked=None if never is None else sum(
                volume not in entries and volume not in aside for volume in set(never)),
            oldest=None if when is None else utc_stamp(when),
            mismatches=len(self.mismatches),
            late=(when is not None and never is not None and not self.first_round
                  and now - when > LATE * days * DAY))
        return out


def forget_mismatches(directory, volumes):
    """P3-1 (REV5-1111): at the start, after the kept evidence is loaded
    and before the recovery, the cached evidence of each volume the scrub
    last found damaged is dropped, so the recovery reads its image and
    refuses it.  The kept file can be older than the mismatch: its save at
    the mismatch failed, or the keeper's save of a snapshot taken just
    before it landed after.  Returns the volumes dropped; OSError when that
    is not known."""
    scrub = LibraryScrub(directory, None, volumes)
    if scrub.unread is not None:
        raise scrub.unread
    base = os.path.abspath(scrub.directory)
    out = sorted(v for v, entry in scrub.state.items() if entry['result'] == 'mismatch')
    with durability._EVIDENCE_LOCK:
        for volume in out:
            durability._EVIDENCE_CACHE.pop(os.path.join(base, f'{volume}.aws'), None)
    return out


def _append(path, record):
    path = Path(path)
    fence.make_dir(path.parent, exist_ok=True)
    fence.append_line(path, (json.dumps(record, sort_keys=True) + '\n').encode('utf-8'))


class ImageScrub:
    """The server's scrub task over all its libraries.  policy: days, a
    volume is read again after this long; mb_per_second, the rate (Pace).
    emit(event) reports each mismatch."""

    SAVE_EVERY = 50

    def __init__(self, libraries, days, mb_per_second, emit=None, clock=time.time,
                 sleep=None):
        self.libraries = []                     # it only grows: the queue has places of it
        self._pairs = None
        self.days, self.rate = float(days), float(mb_per_second) * 1024 * 1024
        self.emit = emit or (lambda event: None)
        self.clock = clock
        self._stop = threading.Event()
        self.sleep = sleep or self._stop.wait
        self.pace = Pace(self.rate, self._stop.wait) if self.rate else None
        self.reading = None                     # (library, volume) that is read now
        self._thread = None
        self._listed = []                       # the libraries of the queue
        self._failing = set()                   # (library, what) that was said
        self.counts = {'ok': 0, 'mismatch': 0, 'skipped': 0}
        for library in libraries:
            self._take(library)

    def _take(self, library):
        library.stop = self._stop.is_set
        self.libraries.append(library)

    def _ask(self, library, what, call):
        """What call() gives, or None: it failed.  D266: nothing of a library
        (None: of none) ends the thread; it is said when it begins to fail
        and when it works again."""
        where = f' of {library.directory}' if library is not None else ''
        try:
            got = call()
        except fence.Fenced:
            raise                                # HA2 2.2: it does
        except Exception as exc:
            if (id(library), what) not in self._failing:
                self._failing.add((id(library), what))
                logging.error('ETAPE image scrub%s: %s failed (%s: %s): it is tried again at each '
                              'round, the others go on', where, what, type(exc).__name__, exc)
            return None
        if (id(library), what) in self._failing:
            self._failing.discard((id(library), what))
            logging.warning('ETAPE image scrub%s: %s works again', where, what)
        return got

    def _save(self, library):
        self._ask(library, 'the save of its state', library.save)

    def run_once(self, now=None, limit=None):
        """Scrub up to limit volumes now (tests); [(volume, result)]."""
        out, dirty = [], set()
        skipped, queue = set(), []
        self._listed = []
        while limit is None or len(out) < limit:
            pick = self._pick(now, skipped, queue)
            if pick is None:
                break
            library, volume = pick
            result, _, _ = self._one(library, volume, now, skipped)
            dirty.add(library)
            out.append((volume, result))
        for library in dirty:
            library.save()
        return out

    def _follow(self):
        """Design 176.2: a library that opened since the last round is one
        more.  Its state is read here, in the thread of the scrub."""
        known = {library.directory for library in self.libraries}
        for config, store in self._pairs() if self._pairs is not None else ():
            if Path(config.tape_directory) not in known:
                self._take(LibraryScrub(
                    config.tape_directory, store.catalog, config.policy.volumes,
                    buffered=store.buffered))

    def _pick(self, now, skipped, queue):
        """The next (library, volume) to scrub, or None: nothing is due.
        P3-3 (REV5-1111): the due volumes of every library are listed once
        a round in queue (oldest scrubbed first, then by name, then by
        library order) and consumed; the list is made again when it is
        empty.  Each pick used to walk every volume of every library (a
        stat of each ledger): quadratic in the volumes, some 3 s a pick
        with 100,000 of them, in the process that serves the tapes.
        (id(library), None) in skipped: the library is left out of the round."""
        while True:
            if not queue:
                self._list(now, skipped, queue)
            if not queue:
                return None
            _, volume, index = queue.pop()
            library = self.libraries[index]
            if (id(library), None) not in skipped:
                return library, volume

    def _list(self, now, skipped, queue):
        for library in self._listed:            # what it had to read, it did
            if (id(library), None) not in skipped:
                library.first_round = False
        self._listed = []
        self._ask(None, 'the look for more libraries', self._follow)
        now = self.clock() if now is None else now
        cutoff = now - self.days * DAY
        for index, library in enumerate(self.libraries):
            if (id(library), None) in skipped:
                continue
            due = self._ask(library, 'the list of its volumes',
                            lambda library=library: library.due(cutoff))
            if due is None:
                skipped.add((id(library), None))
                continue
            if getattr(library, 'unread', None) is None:
                self._listed.append(library)
            queue.extend((last, volume, index) for last, volume in due
                         if (id(library), volume) not in skipped)
        queue.sort(reverse=True)                # the oldest last, for pop()

    def _one(self, library, volume, now=None, skipped=None):
        self.reading = library, volume
        try:
            result, read, detail = library.scrub(volume, now, self.pace)
        except fence.Fenced:
            raise                                # HA2 2.2: it does
        except Exception as exc:                 # never stops the task
            logging.exception('ETAPE image scrub of %s failed', volume)
            result, read, detail = 'skipped', 0, str(exc)
        finally:
            self.reading = None
        self.counts[result] += 1
        if result == 'mismatch':
            self._ask(None, 'the report of a damaged image', lambda: self.emit(
                {'event': 'image_scrub_mismatch', 'volume': volume,
                 'directory': str(library.directory), 'read': detail}))
        elif result == 'skipped' and skipped is not None:
            skipped.add((id(library), volume))
            if getattr(library, 'away', False):
                skipped.add((id(library), None))    # its next list says it, if it goes on
        return result, read, detail

    def _run(self):
        try:
            self._loop()
        except fence.Fenced as exc:              # HA2 2.2: no write permit
            logging.error('ETAPE image scrub ends: %s', exc)

    def _loop(self):
        done = 0
        skipped, queue = set(), []
        self._listed = []
        while not self._stop.is_set():
            pick = self._pick(None, skipped, queue)
            if pick is None:
                for library in self.libraries:
                    if (id(library), None) not in skipped:      # its folder answers
                        self._save(library)
                skipped.clear()
                self.sleep(IDLE)
                continue
            library, volume = pick
            result, _, _ = self._one(library, volume, None, skipped)
            done += 1
            if done % self.SAVE_EVERY == 0 or result == 'mismatch':
                self._save(library)

    def view(self, directory):
        """How the check of the library of this folder is going (the API, the
        metrics and the alerts), from memory; each None: it is not known, as
        all of a library that is not in service."""
        directory, busy = Path(directory), self.reading
        library = next((one for one in self.libraries if one.directory == directory), None)
        seen = (dict.fromkeys(VIEW) if library is None else
                library.view(self.clock(), self.days))
        return {'days': self.days, 'mb_per_second': self.rate / (1024 * 1024), **seen,
                'reading': busy[1] if busy is not None and busy[0] is library else None}

    def start(self, pairs=None):
        """pairs(): the [(LibraryConfiguration, store)] that are open now
        (LibraryRouter.open), asked at each round; None: always those that it
        was given."""
        self._pairs = pairs
        self._thread = threading.Thread(target=self._run, name='etape-image-scrub', daemon=True)
        self._thread.start()
        return self

    def close(self, timeout=30.0):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
        for library in self.libraries:
            try:
                library.save()
            except Exception:
                logging.debug('ETAPE image scrub state not saved at the stop', exc_info=True)
