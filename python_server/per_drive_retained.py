"""The volumes this server retains, published in a file (P14a).

A volume is retained when startup recovery refused it (DIRTY, RECOVERY,
an unreadable ledger or image) or when the ownership catalog marks it
recovery_required (a session died with uncommitted writes, an operation
failed).  Every MNTS of it gets RECOVERY until a restart recovers it or
the manual maintenance repairs it; RMM must not offer it as scratch
(design 24).  The set is written to one JSON file, replaced atomically
whenever it changes; the server's RMM agent (per_drive_rmmflow) reads it.

A DIRTY ledger alone is not a signal: every volume being written is DIRTY
between two FSYNs.  Only the server knows which ones have no live owner.
"""
import json
import logging
import os
import threading
from pathlib import Path

import per_drive_fence as fence
from per_drive_times import utc_stamp

SCHEMA = 1


def publish(path, volumes, pid=None):
    """Write {volume: {source, reason, since}} to path, atomically."""
    path = Path(path)
    body = {'schema': SCHEMA, 'generated': utc_stamp(), 'pid': os.getpid() if pid is None else pid,
            'volumes': {v: dict(volumes[v]) for v in sorted(volumes)}}
    wire = (json.dumps(body, sort_keys=True, indent=1) + '\n').encode('utf-8')
    fence.make_dir(path.parent, exist_ok=True)
    # The retained list, the scratch state and the stand-alone catalog
    # (ScratchState._adopt): the owned-file guard watches them (S3, 4.3).
    fence.write_atomic(path, wire, remember=True)


def read(path):
    """The published volumes, or {} when the file does not exist."""
    return read_published(path)[1]


def read_published(path):
    """(generated, volumes) of one read of the file, or (None, {}) when it
    does not exist.  The guard needs both from the same version (10-10)."""
    try:
        body = json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None, {}
    if body.get('schema') != SCHEMA or not isinstance(body.get('volumes'), dict):
        raise ValueError('Unsupported retained-volume file')
    return body.get('generated'), body['volumes']


class RetainedMonitor:
    """Startup refusals plus the catalog's recovery_required entries.

    The catalog is read through its snapshot() (a short lock); nothing here
    touches a ledger or a tape, so the commit path is unchanged.  Entries
    keep the time they were first seen; the file is rewritten only when
    the set or a reason changes.
    """

    def __init__(self, catalog, path, startup, interval=2.0, scratch=None, unread=None,
                 waiting=lambda: True):
        self.catalog = catalog
        self.unread = unread              # D206: the store's verify_unread, before each pass
        self.waiting = waiting            # whether it has something to do
        self.reader = self.problem = None
        self.scratch = scratch            # D200: its state, written again if that failed
        self.path = Path(path)
        self.interval = interval
        self.volumes = {v: dict(source='startup', reason=str(r), since=utc_stamp())
                        for v, r in startup.items()}
        self.stop = threading.Event()
        self.thread = None
        self.failures = 0
        self.failing = False              # said once, until a pass goes well
        self.unwritten = False            # the last publication failed: the file is an older one
        self.lock = threading.RLock()     # 32e-3: forget() comes from another thread

    def current(self):
        merged = {v: dict(e) for v, e in self.volumes.items() if e['source'] == 'startup'}
        for volume, entry in self.catalog.snapshot().items():
            if not entry['recovery_required'] or volume in merged:
                continue
            owner = entry['owner']
            reason = f"recovery required (device {owner.device:04X}, mode {entry['mode']})"
            previous = self.volumes.get(volume)
            since = previous['since'] if previous and previous['source'] == 'catalog' else utc_stamp()
            merged[volume] = dict(source='catalog', reason=reason, since=since)
        return merged

    def refresh(self, force=False):
        """Publish when the set changed (always with force); True when it
        wrote the file.  start() forces it: a file left by an earlier
        process may name catalog entries this one no longer retains."""
        with self.lock:
            merged = self.current()
            if merged == self.volumes and not (force or self.unwritten):
                return False
            self.unwritten = True
            publish(self.path, merged)
            self.unwritten = False
            added = sorted(set(merged) - set(self.volumes))
            if added:
                logging.warning('ETAPE retained volumes published: %s (total %d)',
                                ' '.join(added), len(merged))
            self.volumes = merged
            return True

    def forget(self, volume):
        """32e-3: the server replaced volume (a new CLEAN image): it is no
        longer retained from startup.  Published at once."""
        with self.lock:
            entry = self.volumes.get(volume)
            if entry is not None and entry['source'] == 'startup':
                self.volumes = {v: e for v, e in self.volumes.items() if v != volume}
            self.refresh(force=True)

    def start(self):
        try:
            self.refresh(force=True)
        except fence.Fenced:
            raise
        except Exception:                 # D200: a full disk; each pass tries it again
            self._failed('ETAPE retained-volume file not published yet')
        self.thread = threading.Thread(target=self._run, name='etape-retained', daemon=True)
        self.thread.start()
        return self

    def _run(self):
        while not self.stop.wait(self.interval):
            try:
                self._read()
                self.refresh()
            except fence.Fenced as exc:          # HA2 2.2: no write permit
                logging.error('ETAPE retained-volume publication ends: %s', exc)
                return
            except Exception:
                self._failed('ETAPE retained-volume publication failed')
            else:
                self.failing = False
            self._scratch()

    def _read(self):
        """D206: the volumes that wait for their folder, in a thread of its
        own: a tape of gigabytes takes minutes, and the list and the scratch
        state do not wait for it.  A quick one ends before the list is
        published, which then does not name it."""
        if self.unread is None:
            return
        if self.reader is None:
            if not self.waiting():
                return
            self.reader = threading.Thread(target=self._reader, name='etape-unread', daemon=True)
            self.reader.start()
        self.reader.join(self.interval)
        if self.reader.is_alive():
            return
        self.reader = None
        problem, self.problem = self.problem, None
        if problem is not None:
            raise problem

    def _reader(self):
        try:
            self.unread(self.stop.is_set)
        except BaseException as exc:      # _run says it, as of its own
            self.problem = exc

    def _failed(self, text):
        self.failures += 1
        if not self.failing:
            logging.exception('%s: tried again every %g s', text, self.interval)
        self.failing = True

    def _scratch(self, last=False):
        """D200: ScratchState.save_again.  Its failure was logged at the
        mount: said again only at the server's end."""
        try:
            if self.scratch is not None:
                self.scratch.save_again()
        except Exception as exc:
            if last:
                logging.error('ETAPE scratch state not saved: a volume just written may be '
                              'SCRATCH in the file when the server starts again: %s', exc)

    def still_running(self):
        """per_drive_ha.still_running: the threads that a stop may not leave
        behind a closed store (the reading of an image that has not come back)."""
        return [thread.name for thread in (self.thread, self.reader)
                if thread is not None and thread.is_alive()]

    def close(self):
        self.stop.set()
        if self.thread is not None:
            self.thread.join(timeout=5)
            if self.reader is not None and not self.thread.is_alive():
                self.reader.join(timeout=5)
            if self.thread.is_alive():          # its write has not come back: do not wait
                logging.error('ETAPE retained-volume publication still writing at the end')
                return
        self._scratch(last=True)
