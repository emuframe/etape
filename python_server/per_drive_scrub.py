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

STATE = '.etape-scrub.json'
MISMATCHES = '.etape-scrub-mismatch.jsonl'
STAMP = '%Y-%m-%dT%H:%M:%S'
IDLE = 300.0                  # seconds between looks when nothing is due


def _now(now=None):
    return time.strftime(STAMP, time.localtime(now))


def _epoch(text):
    return time.mktime(time.strptime(text, STAMP))


class LibraryScrub:
    """One library's part: its directory, its ownership catalog, its
    volumes and its scrub state (volume: {t, result})."""

    def __init__(self, directory, catalog, volumes, buffered=None):
        self.directory = Path(directory)
        self.catalog = catalog
        self.volumes = frozenset(volumes)
        self.buffered = buffered or (lambda volume: False)
        self.path = state_path(self.directory, STATE)
        self.state = self._load()

    def _load(self):
        try:
            body = json.loads(reading.read_text(self.path))
            entries = body.get('volumes', {}) if isinstance(body, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            logging.warning('ETAPE image scrub state of %s unreadable: started again', self.directory)
            return {}
        out = {}
        for volume, entry in entries.items():
            try:
                if volume in self.volumes and entry['result'] in ('ok', 'mismatch'):
                    _epoch(entry['t'])
                    out[volume] = {'t': entry['t'], 'result': entry['result']}
            except (KeyError, TypeError, ValueError):
                continue
        return out

    def save(self):
        body = {'schema': 1, 'generated': _now(), 'volumes': dict(sorted(self.state.items()))}
        wire = (json.dumps(body, sort_keys=True, indent=1) + '\n').encode('utf-8')
        fence.make_dir(self.path.parent, exist_ok=True)
        fence.write_atomic(self.path, wire, remember=True)     # S3: the owned-file guard

    def due(self, cutoff):
        """[(last scrub epoch or 0, volume)] of the volumes with a ledger not
        scrubbed since cutoff."""
        out = []
        for volume in self.volumes:
            entry = self.state.get(volume)
            last = _epoch(entry['t']) if entry else 0.0
            if last <= cutoff and ledger_path(self.directory, volume).exists():
                out.append((last, volume))
        return out

    def busy(self, volume):
        return self.catalog.holder(volume) is not None or self.buffered(volume)

    def scrub(self, volume, now=None):
        """('ok' | 'mismatch' | 'skipped', bytes read, detail)."""
        if self.busy(volume):
            return 'skipped', 0, 'mounted'
        try:
            ledger = Ledger(self.directory, volume)
        except (RecoveryRequired, OSError, ValueError) as exc:
            return 'skipped', 0, f'ledger: {exc}'
        latest = ledger.latest
        if latest is None or latest['state'] != 'CLEAN':
            return 'skipped', 0, 'not CLEAN'      # retained: its own flows
        committed = latest['image']
        name = committed.get('name')
        if name != f'{volume}.aws':
            return 'skipped', 0, f'image {name}'
        path = self.directory / name
        digest = ledger.digest
        try:
            if cloudstate.in_cloud(self.directory, volume, ledger) is not None:
                return 'skipped', 0, 'in the cloud'     # design 146.10: nothing to read here
            before = durability._file_identity(path)
            try:
                # D103 (#368): a mount that starts meanwhile gets the image
                # back within one chunk (its first sync replaces the file,
                # which Windows refuses while it is open).
                actual = durability._compute_evidence(path, name,
                                                      abort=lambda: self.busy(volume))
            except durability.EvidenceAborted:
                return 'skipped', 0, 'mounted while read'
            except RecoveryRequired as exc:
                actual = {'name': name, 'error': str(exc)}
            after = durability._file_identity(path)
        except OSError as exc:
            return 'skipped', 0, f'read: {exc}'
        if before != after or self.busy(volume) or Ledger(self.directory, volume).digest != digest:
            return 'skipped', 0, 'changed while read'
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
        logging.error('ETAPE image scrub: %s does not match its committed evidence (%s, read %s): '
                      'its next mount is refused', volume, committed, actual)
        return 'mismatch', read, json.dumps(actual, sort_keys=True)


def forget_mismatches(directory, volumes):
    """P3-1 (REV5-1111): at the start, after the kept evidence is loaded
    and before the recovery, the cached evidence of each volume the scrub
    last found damaged is dropped, so the recovery reads its image and
    refuses it.  The kept file can be older than the mismatch: its save at
    the mismatch failed, or the keeper's save of a snapshot taken just
    before it landed after.  Returns the volumes dropped."""
    scrub = LibraryScrub(directory, None, volumes)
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
    volume is read again after this long; mb_per_second, the rate (the
    thread sleeps after each image as long as reading it at that rate would
    take).  emit(event) reports each mismatch."""

    SAVE_EVERY = 50

    def __init__(self, libraries, days, mb_per_second, emit=None, clock=time.time,
                 sleep=None):
        self.libraries = list(libraries)
        self.days, self.rate = float(days), float(mb_per_second) * 1024 * 1024
        self.emit = emit or (lambda event: None)
        self.clock = clock
        self._stop = threading.Event()
        self.sleep = sleep or self._stop.wait
        self._thread = None
        self.counts = {'ok': 0, 'mismatch': 0, 'skipped': 0}

    def run_once(self, now=None, limit=None):
        """Scrub up to limit volumes now (tests); [(volume, result)]."""
        out, dirty = [], set()
        skipped, queue = set(), []
        while limit is None or len(out) < limit:
            pick = self._pick(now, skipped, queue)
            if pick is None:
                break
            library, volume = pick
            result, _, _ = self._one(library, volume, now)
            if result == 'skipped':
                skipped.add((id(library), volume))
            dirty.add(library)
            out.append((volume, result))
        for library in dirty:
            library.save()
        return out

    def _pick(self, now, skipped, queue):
        """The next (library, volume) to scrub, or None: nothing is due.
        P3-3 (REV5-1111): the due volumes of every library are listed once
        a round in queue (oldest scrubbed first, then by name, then by
        library order) and consumed; the list is made again when it is
        empty.  Each pick used to walk every volume of every library (a
        stat of each ledger): quadratic in the volumes, some 3 s a pick
        with 100,000 of them, in the process that serves the tapes."""
        if not queue:
            now = self.clock() if now is None else now
            cutoff = now - self.days * 86400
            for index, library in enumerate(self.libraries):
                queue.extend((last, volume, index) for last, volume in library.due(cutoff)
                             if (id(library), volume) not in skipped)
            queue.sort(reverse=True)            # the oldest last, for pop()
        if not queue:
            return None
        _, volume, index = queue.pop()
        return self.libraries[index], volume

    def _one(self, library, volume, now=None):
        try:
            result, read, detail = library.scrub(volume, now)
        except fence.Fenced:
            raise                                # HA2 2.2: it does
        except Exception as exc:                 # never stops the task
            logging.exception('ETAPE image scrub of %s failed', volume)
            result, read, detail = 'skipped', 0, str(exc)
        self.counts[result] += 1
        if result == 'mismatch':
            self.emit({'event': 'image_scrub_mismatch', 'volume': volume,
                       'directory': str(library.directory), 'read': detail})
        return result, read, detail

    def _run(self):
        try:
            self._loop()
        except fence.Fenced as exc:              # HA2 2.2: no write permit
            logging.error('ETAPE image scrub ends: %s', exc)

    def _loop(self):
        done = 0
        skipped, queue = set(), []
        while not self._stop.is_set():
            pick = self._pick(None, skipped, queue)
            if pick is None:
                for library in self.libraries:
                    try:
                        library.save()
                    except fence.Fenced:
                        raise
                    except OSError:
                        logging.exception('ETAPE image scrub state not saved')
                skipped.clear()
                self.sleep(IDLE)
                continue
            library, volume = pick
            result, read, _ = self._one(library, volume)
            if result == 'skipped':
                skipped.add((id(library), volume))
            done += 1
            if done % self.SAVE_EVERY == 0 or result == 'mismatch':
                try:
                    library.save()
                except fence.Fenced:
                    raise
                except OSError:
                    logging.exception('ETAPE image scrub state not saved')
            if read and self.rate:
                self.sleep(read / self.rate)

    def start(self):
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
            except OSError:
                pass
