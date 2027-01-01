"""H3 (review of 22-10, design 59): the verified evidence kept across restarts.

Startup verified every volume with a ledger by its SHA-256
(Ledger.recover -> image_evidence -> _compute_evidence): ~135 s after the
campaign of 22-10, while z/OS retries a mount for some 30 s.  Inside one
process the evidence cache already reuses verified evidence while the file
identity (size, mtime, ctime, inode, device) is unchanged (T82).  This
module keeps that cache for a library's published images (VOLSER.aws) in
etape-state/.etape-evidence and loads it before the recovery: an image
whose identity changed (written after the last save, replaced, copied) is
read again, exactly as in a running process.  The file carries its own
SHA-256; a damaged or foreign one is ignored (everything is read).
"""
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import threading

import per_drive_durability as durability
import per_drive_fence as fence
import per_drive_reading as reading
from per_drive_layout import state_path

STATE = '.etape-evidence'
FORMAT = 'etape-evidence'
VERSION = 1
_IMAGE = re.compile(r'[A-Z0-9]{6}\.aws')
_FIELDS = {'name', 'sha256', 'size', 'records'}


def _valid(name, identity, evidence):
    return (isinstance(name, str) and _IMAGE.fullmatch(name)
            and isinstance(identity, list) and len(identity) == 5
            and all(type(v) is int for v in identity)
            and isinstance(evidence, dict) and set(evidence) == _FIELDS
            and evidence['name'] == name
            and isinstance(evidence['sha256'], str)
            and re.fullmatch('[0-9a-f]{64}', evidence['sha256'])
            and all(type(evidence[k]) is int and evidence[k] >= 0 for k in ('size', 'records')))


def save(directory):
    """Write this library's published-image entries; returns how many."""
    directory = Path(directory)
    base = os.path.abspath(directory)
    with durability._EVIDENCE_LOCK:
        snapshot = list(durability._EVIDENCE_CACHE.items())
    entries = {}
    for path, (identity, evidence) in snapshot:
        folder, name = os.path.split(path)
        if (folder == base and _valid(name, list(identity), evidence)
                and durability.keepable(identity)):
            entries[name] = [list(identity), dict(evidence)]
    body = durability.canonical({'format': FORMAT, 'version': VERSION, 'entries': entries})
    wire = body + b'\n' + hashlib.sha256(body).hexdigest().encode('ascii') + b'\n'
    target = state_path(directory, STATE)
    fence.make_dir(target.parent, exist_ok=True)
    fence.write_atomic(target, wire)
    return len(entries)


def load(directory):
    """Put the kept entries in the evidence cache; returns how many.  A
    missing, damaged or foreign file loads nothing (the images are read)."""
    return load_counted(directory)[0]


def load_counted(directory):
    """load(), and how many valid entries did not fit in the cache (S5: they
    used to be dropped without a word; their images are read again)."""
    directory = Path(directory)
    try:
        data = reading.read_bytes(state_path(directory, STATE))
    except OSError:
        return 0, 0
    try:
        body, check, rest = data.split(b'\n', 2)
        if rest or hashlib.sha256(body).hexdigest().encode('ascii') != check:
            raise ValueError('checksum')
        document = json.loads(body)
        if document.get('format') != FORMAT or document.get('version') != VERSION:
            raise ValueError('format')
        entries = document['entries']
        if not isinstance(entries, dict):
            raise ValueError('entries')
    except (ValueError, KeyError, TypeError) as exc:
        logging.warning('ETAPE evidence cache of %s ignored: %s', directory, exc)
        return 0, 0
    base = os.path.abspath(directory)
    loaded = truncated = 0
    shared = durability.shared_identity(base)
    with durability._EVIDENCE_LOCK:
        for name, item in entries.items():
            if not (isinstance(item, list) and len(item) == 2 and _valid(name, item[0], item[1])):
                continue
            identity = tuple(item[0])
            if shared:
                # S3 (HA2_DESIGN 4.2) and design 145.4: the identity another
                # node, or this one after a remount, sees too (no ctime, no
                # device); none without a file id.
                identity = (identity[0], identity[1], 0, identity[3], 0)
                if not durability.keepable(identity):
                    continue
            if len(durability._EVIDENCE_CACHE) >= durability._EVIDENCE_MAX:
                truncated += 1
                continue
            durability._EVIDENCE_CACHE[os.path.join(base, name)] = (identity, dict(item[1]))
            loaded += 1
    if truncated:
        logging.warning('ETAPE evidence cache full (%d entries): %d kept entries of %s not '
                        'loaded, their images are read', durability._EVIDENCE_MAX, truncated,
                        directory)
    return loaded, truncated


class Keeper:
    """Saves the libraries' evidence every `every` seconds and at close, so
    a restart after a crash reads only what changed since the last save: that
    of these folders or, with pairs() (start), of the libraries that are open
    then."""

    def __init__(self, directories=(), every=600.0):
        self.directories = [Path(d) for d in directories]
        self.every = every
        self._pairs = None
        self._stop = threading.Event()
        self._thread = None

    def _save_all(self):
        for directory in self.directories if self._pairs is None else [
                config.tape_directory for config, _ in self._pairs()]:
            try:
                save(directory)
            except fence.Fenced:
                raise                         # HA2 2.2: no write permit
            except Exception:                 # a cache: never stops the service
                logging.exception('ETAPE evidence cache of %s not saved', directory)

    def _run(self):
        while not self._stop.wait(self.every):
            try:
                self._save_all()
            except fence.Fenced as exc:
                logging.error('ETAPE evidence keeper ends: %s', exc)
                return

    def start(self, pairs=None):
        """pairs(): the [(LibraryConfiguration, store)] that are open now
        (LibraryRouter.open)."""
        self._pairs = pairs
        self._thread = threading.Thread(target=self._run, daemon=True, name='etape-evidence')
        self._thread.start()
        return self

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(10)
        try:
            self._save_all()
        except fence.Fenced as exc:
            logging.error('ETAPE evidence cache not saved at close: %s', exc)
