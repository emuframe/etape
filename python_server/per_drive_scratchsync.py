"""Design 32: what the z/OS side says about scratch volumes.

The STC tells the server two things: a mount whose volume came from the
scratch selector (MNTS flag X'80'), and each volume RMM returns to scratch
(SCRV, 32b-2, on a session with nothing mounted).  This module keeps, per
configured volume, SCRATCH or PRIVATE with the time and the source, in one
JSON file in etape-state replaced atomically (the format of
per_drive_retained).  A volume never reported is UNKNOWN (absent).  B5
(01-11): the full list (SCRB/SCRL/SCRE), which the STC never sends, is
retired with its apply(); a file may still hold entries of source SYNC.

Reclaim (optional, off by default): a volume SCRATCH for at least
grace_hours whose ledger is CLEAN is reclaimed like a P14b replacement: its
image and ledger go to quarantine/, the old image's label stub (VOL1 and
the first file's labels: RMM checks HDR1 at a scratch mount) becomes the
new image and its CLEAN ledger is rooted; every reclaim is journalled.  32c (11-10): a periodic task
of the server does it while the server runs, each volume held in the
ownership catalog against mounts, and deletes quarantine folders older
than quarantine_days (journalled first): the product's only deletion.
Design 188: which leave, and when, is per_drive_quarantine's to say; a tape
that went to scratch by mistake comes back from there (per_drive_restore).
"""
import calendar
import io
import logging
import threading
import time
from contextlib import nullcontext
from pathlib import Path

import aws_format
import per_drive_cloudstate as cloudstate
import per_drive_cutorder as cutorder
import per_drive_fence as fence
import per_drive_quarantine as quarantine
import per_drive_reading as reading
from per_drive_durability import (Ledger, RecoveryRequired, image_evidence, replace_file,
                                  validate_volume)
from per_drive_layout import state_path
from per_drive_replacement import QUARANTINE, _sha256, append, volume_files
from per_drive_retained import publish, read
from per_drive_rmmflow import UNLISTED
from per_drive_times import QUARANTINED, entry_epoch, folder_stamp, stamps, utc_stamp

FILE = '.etape-scratch.json'
RECLAIMED = '.etape-scratch-reclaimed.jsonl'
SCRATCH, PRIVATE = 'SCRATCH', 'PRIVATE'
# Design 69: ADMIN, the management API of a stand-alone library (a volume
# registered, or returned to scratch, by the operator).
SOURCES = ('SYNC', 'MOUNT', 'RMM', 'ADMIN')
RMM_STAMP = '%Y%m%d%H%M%S'
# D98 (#360): a notice without RMM's time (the exit's, sent as RMM returns
# the volume: its time is now) is ignored for a volume mounted within this
# many seconds of now; MGCRE is asynchronous, and a scratch mount may take
# the volume before the notice arrives.
RMM_MARGIN = 600
# D98 (#360): a write mount stamps PRIVATE/MOUNT unless the volume's stamp
# is younger than this (seconds): far inside RMM_MARGIN, and the state file
# is not rewritten at every mount of a volume in use.
MOUNT_REFRESH = 60
# A notice carrying RMM's time (the safety net, 32b-2d) is ignored for a
# volume this server saw mounted from that time on, or of which RMM itself
# said later that it has data (disputed()).  RMM's time is the z/OS clock
# and 'since' this PC's: the margin covers their difference (about 27 s in
# the lab; a minute allowed) and a stamp up to MOUNT_REFRESH older than the
# volume's last write, and errs on the safe side, PRIVATE.  P3-2
# (REV5-1111): it was RMM_MARGIN, and a volume really returned within ten
# minutes of its stamp was ignored by every SCRDELTA (RMM's time is the same
# in each): PRIVATE for ever, never reclaimed.
RMM_TIME_MARGIN = MOUNT_REFRESH + 60
# That time comes in UTC, and its hour says so: with 40 added, 40 to 63.  An
# hour 00-23 is the local time of z/OS, sent by a job of before, and this
# server cannot know its zone: it is read as the earliest instant it can be,
# z/OS in the easternmost zone there is (UTC+14).  Never later than the real
# return, it never makes a volume written again scratch; a volume written
# less than those hours before its return stays PRIVATE.
UTC_HOUR = 40
EARLIEST_ZONE = 14 * 3600.0


def _valid(entry):
    return (isinstance(entry, dict) and entry.get('status') in (SCRATCH, PRIVATE)
            and isinstance(entry.get('since'), str) and entry.get('source') in SOURCES)


class ScratchState:
    """The scratch/private view of the configured volumes.

    Every change is written before it is adopted: a failed write leaves
    the previous state in memory and on disk, and the caller sees OSError.
    """

    def __init__(self, path, volumes):
        self.path = Path(path)
        self.volumes = frozenset(volumes)
        self.lock = threading.Lock()
        self.unreadable = None
        try:
            loaded = read(self.path)
        except (OSError, ValueError) as exc:
            if isinstance(exc, OSError) and reading.passing(exc, self.path.parent):
                raise               # D258: the file is there, its folder fails now
            # RMM's next notices rebuild it; until then every volume is
            # UNKNOWN and nothing is reclaimed.  The file is left as it is
            # until the first change, which keeps it aside.
            logging.error('ETAPE scratch state not read (%s): every volume UNKNOWN', exc)
            self.unreadable = str(exc)
            loaded = {}
        self.entries = {v: dict(e) for v, e in loaded.items()
                        if v in self.volumes and _valid(e)}
        # Volume: when RMM last returned it (the exit's notice) while it was
        # SCRATCH already.  A listing of RMM's from before that is not its
        # last word (reclaim_scratch).  Not kept: neither are the listings.
        self.returned_again = {}

    def snapshot(self):
        with self.lock:
            return {v: dict(e) for v, e in self.entries.items()}

    def known(self):
        """snapshot() for who only shows it: without the lock, which a change
        holds while it is written, for as long as the folder takes.  `entries`
        is replaced whole, never changed."""
        return {v: dict(e) for v, e in self.entries.items()}

    def add_volumes(self, volumes):
        """74d: volumes the library takes while the server runs (the
        management API).  UNKNOWN until RMM reports them (its notice or
        SCRDELTA), as at a start; nothing is written."""
        with self.lock:
            self.volumes = self.volumes | frozenset(volumes)

    # D200: the file is older than the memory: claimed() could not write it.
    unsaved = False

    def _set_aside(self):
        """D258: the file that could not be read is not written over."""
        aside = self.path.with_name(f'{self.path.name}.unread-{folder_stamp()}')
        if not reading.absent(self.path):       # or somebody took it away
            replace_file(self.path, aside)
            logging.warning('ETAPE scratch state: the file that could not be read is kept as %s',
                            aside.name)
        self.unreadable = None

    def _adopt(self, entries):
        if self.unreadable is not None:
            self._set_aside()
        publish(self.path, entries)
        self.entries = entries
        self.unsaved = False

    def save_again(self):
        """D200: a volume a job wrote is PRIVATE in memory even when the file
        could not be written, and a restart would read it as SCRATCH: written
        again (every 2 s, and at the server's end: RetainedMonitor) until it
        is.  True when this call wrote it; OSError while it still cannot."""
        with self.lock:
            if not self.unsaved:
                return False
            self._adopt(self.entries)
        logging.warning('ETAPE scratch state %s written: the change that had failed is saved',
                        self.path)
        return True

    def fresh_mount(self, volume, now=None):
        """D98 (#360): volume is PRIVATE through a mount stamped within
        MOUNT_REFRESH of now, so a write mount need not stamp it again (the
        state file is rewritten at most once a minute for a volume)."""
        with self.lock:
            entry = self.entries.get(volume, {})
            if self.unsaved or entry.get('status') != PRIVATE or entry.get('source') != 'MOUNT':
                return False
            current = time.time() if now is None else now
            since = entry_epoch(entry)          # S2: unreadable, stamped again
            return since is not None and since >= current - MOUNT_REFRESH

    def claimed(self, volume, now=None):
        """A scratch mount of volume: PRIVATE from now (source MOUNT).
        D98 (#360): every write mount too.  False for a volume the library
        does not have."""
        if volume not in self.volumes:
            return False
        with self.lock:
            entries = {v: dict(e) for v, e in self.entries.items()}
            entries[volume] = dict(stamps('since', now), status=PRIVATE, source='MOUNT',
                                   **({'restored': True} if self.came_back(volume) else {}))
            try:
                self._adopt(entries)
            except OSError:
                # 32c: a written volume must never stay reclaimable; PRIVATE
                # in memory even when the file could not be written.
                self.entries, self.unsaved = entries, True      # D200: save_again()
                raise
        return True

    def released(self, volume, now=None, rmm_time=None):
        """32b-2: RMM returns volume to scratch (the EDG_EXIT200 notice).
        0 marked SCRATCH (source RMM), 1 already SCRATCH (kept from the
        first time seen), 2 a volume the library does not have, 3 ignored:
        rmm_time (epoch, when RMM returned it: the safety net's notice
        carries it) is not later than a mount this server recorded, so
        the volume was taken again after that return (RMM_TIME_MARGIN), or
        than RMM's own word that it has data (disputed()), so the return
        is an old one.  Nor is a time in the future taken: RMM returns no
        volume then, and the two clocks differ.
        D98 (#360): a volume mounted within RMM_MARGIN of now is not marked,
        whatever the time says; a notice without RMM's time (the exit's,
        sent as RMM returns the volume: its time is now) has only that rule:
        MGCRE is asynchronous, and a scratch mount may take the volume
        before the notice arrives."""
        if volume not in self.volumes:
            return 2
        with self.lock:
            entry = self.entries.get(volume, {})
            if entry.get('status') == SCRATCH:
                if rmm_time is None:
                    self.returned_again[volume] = time.time() if now is None else now
                return 1
            judged = ('MOUNT',) if rmm_time is None else ('MOUNT', 'SYNC')
            if entry.get('status') == PRIVATE and entry.get('source') in judged:
                arrived = time.time() if now is None else now
                since = entry_epoch(entry)
                if since is None:
                    # S2: PRIVATE since when is not known: PRIVATE stays, the
                    # safe side (a scratch volume it is not would be written).
                    logging.warning('ETAPE scratch notice of %s ignored: since when it is '
                                    'PRIVATE (%r) cannot be read', volume, entry['since'])
                    return 3
                if since >= arrived - RMM_MARGIN:
                    return 3
                if rmm_time is not None:
                    if since >= rmm_time - RMM_TIME_MARGIN:
                        return 3
                    if rmm_time > arrived + RMM_TIME_MARGIN:
                        logging.warning('ETAPE scratch notice of %s ignored: its return is %d s '
                                        'in the future: the UTC time of z/OS (D T) and that of '
                                        'this server are not the same', volume,
                                        rmm_time - arrived)
                        return 3
            entries = {v: dict(e) for v, e in self.entries.items()}
            entries[volume] = dict(stamps('since', now), status=SCRATCH, source='RMM')
            self._adopt(entries)
        return 0

    def disputed(self, volume, status, now=None):
        """Design 99: RMM's listing says the SCRATCH volume is `status`
        (MASTER or USER: it has data for RMM): PRIVATE again, from `now`,
        the time of that listing (source SYNC, RMM's word), so no reclaim
        takes it and released() knows a return RMM made after it.  False if
        the entry is no longer SCRATCH."""
        with self.lock:
            entry = self.entries.get(volume)
            if entry is None or entry['status'] != SCRATCH:
                return False
            entries = {v: dict(e) for v, e in self.entries.items()}
            entries[volume] = dict(stamps('since', now), status=PRIVATE, source='SYNC')
            self._adopt(entries)
        logging.warning('ETAPE scratch reclaim of %s refused by RMM: %s; PRIVATE again',
                        volume, status)
        return True

    def restored(self, volume, now=None):
        """Design 188: its old image comes back from quarantine.  PRIVATE from
        `now`, as after a mount: a notice of the return that was a mistake
        carries an earlier time and is ignored (released()).  RMM may still
        have it as scratch, and z/OS ask for it as such, until the operator
        puts RMM right: the mark "restored" refuses that mount (came_back())
        until RMM returns the volume again.  Gives the entry that it had;
        OSError: nothing changed."""
        with self.lock:
            return self._restored(volume, now)

    def _restored(self, volume, now, **more):
        before = self.entries.get(volume)
        entries = {v: dict(e) for v, e in self.entries.items()}
        entries[volume] = dict(stamps('since', now), status=PRIVATE, source='MOUNT',
                               restored=True, **more)
        self._adopt(entries)
        return before

    def came_back(self, volume):
        """An image of it came back from quarantine and RMM has not returned
        the volume to scratch since.  Without the lock: who asks has the
        catalog's."""
        entry = self.entries.get(volume)
        return entry is not None and entry['status'] == PRIVATE and entry.get('restored') is True

    def not_restored(self, volume, before):
        """The order that restored() was for ended with nothing moved: the
        volume has again the entry that it had (None: none)."""
        with self.lock:
            entries = {v: dict(e) for v, e in self.entries.items()}
            entries.pop(volume, None)
            if before is not None:
                entries[volume] = dict(before)
            self._adopt(entries)

    def mark_reclaimed(self, volume, when):
        with self.lock:
            entry = self.entries.get(volume)
            if entry is None or entry['status'] != SCRATCH:
                return
            entries = {v: dict(e) for v, e in self.entries.items()}
            entries[volume]['reclaimed'] = when
            self._adopt(entries)


def open_state(directory, volumes):
    return ScratchState(state_path(directory, FILE), volumes)


def rmm_epoch(digits):
    """RMM's time of a notice, 'YYYYMMDDHHMMSS', as epoch; ValueError when it
    is not one.  An hour with UTC_HOUR added is UTC; without it, z/OS local
    time, as the earliest instant it can be (EARLIEST_ZONE).  This server's
    own time zone never counts."""
    if len(digits) != 14 or not digits.isdigit():
        raise ValueError('not YYYYMMDDHHMMSS')
    hour, zone = int(digits[8:10]), EARLIEST_ZONE
    if hour >= UTC_HOUR:
        digits, zone = f'{digits[:8]}{hour - UTC_HOUR:02d}{digits[10:]}', 0.0
    return calendar.timegm(time.strptime(digits, RMM_STAMP)) - zone


STUB_LABELS = 12            # VOL1 and up to 11 HDR/UHL/UVL labels


def _label_group(stream, volume):
    """The label group that `stream`, an AWS image, begins with (VOL1, its
    HDR/UHL labels and their tape mark), uncompressed; the stream is left
    after that tape mark.  None when it does not begin with one."""
    out = bytearray()
    prev = 0
    for index in range(STUB_LABELS + 1):
        try:
            _, _, flags, data = aws_format.read_record(stream)
        except (EOFError, ValueError):
            return None
        if aws_format.is_tape_mark(flags):
            out += aws_format.pack_header(0, prev, aws_format.AWS_TM)
            return bytes(out)
        if flags == aws_format.AWS_DATA_ZLIB:
            data = aws_format.expand(data)
        elif flags != aws_format.AWS_DATA_SINGLE:
            return None
        label = bytes(data).decode('cp037', errors='replace')
        if len(data) != 80 or (label[:10] != 'VOL1' + volume if index == 0
                               else label[:3] not in ('HDR', 'UHL', 'UVL', 'VOL')):
            return None
        out += aws_format.pack_header(80, prev, aws_format.AWS_DATA_SINGLE) + bytes(data)
        prev = 80
    return None                                 # no tapemark after the labels


def first_labels(path, volume):
    """Design 146.5: what the cloud state keeps in "labels" when an image is
    copied: its first label group, in hexadecimal; None without one."""
    with reading.open_read(path) as stream:
        group = _label_group(stream, volume)
    return None if group is None else group.hex()


def kept_stub(labels, volume):
    """The label stub of a volume whose image is only in the cloud, from its
    first_labels(); None when there is none, or it is not this volume's."""
    if labels is None:
        return None
    stub = bytes.fromhex(labels)
    return stub if _label_group(io.BytesIO(stub), volume) == stub else None


def label_texts(stream, volume):
    """The first labels of an image as texts of 80 characters, or None."""
    group = _label_group(stream, volume)
    if group is None:
        return None
    one = aws_format.HEADER_SIZE + 80
    return [group[at + aws_format.HEADER_SIZE:at + one].decode('cp037', errors='replace')
            for at in range(0, len(group) - aws_format.HEADER_SIZE, one)]


def _labels_and_more(path, volume):
    """(the first label group of an image or None, whether anything follows
    it but the trailer of a blank tape)."""
    with reading.open_read(path) as stream:
        group = _label_group(stream, volume)
        return group, (group is None or len(stream.read(len(aws_format.AWS_SCRATCH_TRAILER) + 1))
                       > len(aws_format.AWS_SCRATCH_TRAILER))


def only_labels(path, volume):
    """Nobody has written a data set on it: a blank tape, or the label stub of
    a reclaim."""
    group, more = _labels_and_more(path, volume)
    return group is not None and not more


def label_stub(path, volume):
    """The image a reclaim leaves: the first file's label group of the
    current image (VOL1, its HDR/UHL labels, the tapemark after them),
    uncompressed.  None when the image has no such group (not reclaimed)
    or nothing after it (nothing to free).

    32c-3 (11-10): RMM keeps the first data set name of a scratch volume
    and rejects a mount whose HDR1 differs (EDG4026I) unless RMM itself
    initialised the volume; a blank image made every reclaimed volume
    unusable for scratch.  A real scratch cartridge keeps its old labels
    until it is overwritten; so does this one, without the data."""
    group, more = _labels_and_more(path, volume)
    return group if more else None              # labels only: nothing to free


def _moved_digest(directory, volume, path):
    """S7 (review of 23-10): the SHA-256 of a file going to quarantine and
    where it came from.  The image's is its verified evidence when that
    covers the whole file: the cache (H3/S5) keeps it by file identity, so
    nothing is read; a reclaim pass read every image in full (O(GB) with
    real data) while each volume was held against mounts.  Otherwise (bytes
    past the last record, a damaged image) and for the other files (the
    ledger, a leftover candidate), it reads the file, as before."""
    if path.name == f'{volume}.aws':
        try:
            evidence = image_evidence(directory, volume, path.name)
        except RecoveryRequired:
            evidence = None
        if evidence is not None and evidence['size'] == path.stat().st_size:
            return evidence['sha256'], 'evidence'
    return _sha256(path), 'read'


def _pending_stub(directory, volume):
    """D64: where a reclaim keeps its label stub until the moves are done."""
    return cutorder.pending_file(directory, volume, cutorder.RECLAIM)


def _whole_stub(directory, volume, folder):
    """The pending stub of a cut reclaim is whole, or is written again (an
    earlier version wrote it under this name): from the image that it took to
    `folder`, or from the labels kept of one that is only in the cloud."""
    pending = _pending_stub(directory, volume)
    data = reading.read_bytes(pending)
    if _label_group(io.BytesIO(data), volume) == data:
        return pending
    old = folder / f'{volume}.aws'
    if not reading.absent(old):
        with reading.open_read(old) as stream:
            stub = _label_group(stream, volume)
    else:
        state = cloudstate.read(directory, volume)
        stub = None if state is None else kept_stub(state['labels'], volume)
    if stub is None:
        raise RecoveryRequired(f'RECOVERY REQUIRED: {pending.name} is not whole, and there are no '
                               'labels to write it again from')
    fence.write_atomic(pending, stub)
    return pending


def _finish_reclaim(directory, volume, now=None):
    """D64: finish a reclaim cut after (some of) its moves: what is left of
    the volume (its ledger, a leftover) joins its newest quarantine folder,
    or a new one; the pending stub becomes the image; a fresh ledger; and the
    journal record, marked resumed, with what the folder holds (read: the
    cut lost the digests it had taken)."""
    directory = Path(directory)
    image = directory / f'{volume}.aws'
    target = cutorder.join_folder(directory, volume, '-scratch', now)
    pending = _whole_stub(directory, volume, target)
    for path in volume_files(directory, volume):
        replace_file(path, target / path.name, attempts=cutorder.tries(path))
    cutorder.take_place(directory, volume, pending)
    Ledger(directory, volume).recover()
    cloudstate.retire_copy(directory, volume, target, now)
    moved = {path.name: {'size': path.stat().st_size, 'sha256': _sha256(path), 'from': 'read'}
             for path in sorted(target.iterdir()) if reading.plain(path)}
    record = {'volume': volume, 't': utc_stamp(now),
              'quarantine': str(target.relative_to(directory)), 'moved': moved,
              'last_record': None, 'resumed': True,
              'new_image': {'size': image.stat().st_size, 'sha256': _sha256(image)}}
    append(state_path(directory, RECLAIMED), record)
    logging.warning('ETAPE scratch reclaim of %s finished after a cut (quarantine %s)',
                    volume, record['quarantine'])
    return record


def finish_reclaims(directory, state, now=None):
    """D64, at the server's start: every reclaim cut in its moves is finished,
    whatever the library reclaims now: RMM's word was taken for it, and until
    then the volume has no image, or a ledger whose image is gone, which the
    recovery would retain.  state: the library's scratch state, or None.
    Returns the volumes finished; a failure is logged and the volume stays
    as it was."""
    done = []
    for volume in cutorder.volumes(directory, cutorder.RECLAIM):
        try:
            if not cutorder.cut(directory, volume, cutorder.RECLAIM):
                continue
            record = _finish_reclaim(directory, volume, now)
            if state is not None:
                state.mark_reclaimed(volume, record['t'])
        except fence.Fenced:
            raise
        except (RecoveryRequired, OSError, ValueError) as exc:
            logging.error('ETAPE scratch reclaim of %s not finished: %s', volume, exc)
            continue
        done.append(volume)
    return done


def reclaim_kind(directory, volume):
    """Design 99: what reclaim_one would do, without doing it: 'finish' (a
    reclaim cut in its moves, already confirmed then), 'reclaim' (a
    CLEAN image with data past its label group), or None (nothing to free:
    never written, labels only, not CLEAN, unreadable).  Only a 'reclaim'
    asks RMM for its word: a volume with nothing to free costs no listing.
    Design 146.10: a volume whose image is only in the cloud is a 'reclaim'
    too, with the labels kept of it, or a 'recall' without them: its image
    has to come back, for a scratch mount never waits for one.  A reclaim cut
    before its moves had not begun: RMM is asked again."""
    directory = Path(directory)
    image = directory / f'{volume}.aws'
    try:
        validate_volume(volume)
        if reading.absent(image):
            if not reading.absent(_pending_stub(directory, volume)):
                return ('finish' if cutorder.began(directory, volume, cutorder.RECLAIM)
                        else 'reclaim')
            state = cloudstate.in_cloud(directory, volume)
            if state is None:
                return None
            return 'recall' if kept_stub(state['labels'], volume) is None else 'reclaim'
        ledger = Ledger(directory, volume)
        if ledger.latest is not None and ledger.latest['state'] != 'CLEAN':
            return None
        return 'reclaim' if label_stub(image, volume) is not None else None
    except (RecoveryRequired, OSError, ValueError):
        return None


def reclaim_one(directory, volume, now=None):
    """Reclaim one SCRATCH volume; the journal record, or None when skipped
    (no image, a ledger that is not CLEAN, no label group, or nothing past
    it).  The new image is the old one's label stub (label_stub), or the one
    kept of an image that is only in the cloud: its copy stays there, an old
    one."""
    directory = Path(directory)
    validate_volume(volume)
    image = directory / f'{volume}.aws'
    if cutorder.cut(directory, volume, cutorder.RECLAIM):
        return _finish_reclaim(directory, volume, now)       # D64: a cut one
    cloud = None
    if reading.absent(image):
        cloud = cloudstate.in_cloud(directory, volume)
        if cloud is None:
            return None
    ledger = Ledger(directory, volume)          # RecoveryRequired if unreadable
    if ledger.latest is not None and ledger.latest['state'] != 'CLEAN':
        return None
    stub = label_stub(image, volume) if cloud is None else kept_stub(cloud['labels'], volume)
    if stub is None:
        return None
    # D64 (the review of 31-10): the stub first (the labels, never the data),
    # on the disk beside the image (a name volume_files does not take), then
    # the moves, then the stub in the image's place in one rename.  Cut in the
    # moves, the next start or pass finishes it (_finish_reclaim); cut before
    # them, the reclaim had not begun, and starts again (per_drive_cutorder).
    files = volume_files(directory, volume)
    moved = {}
    with cutorder.moves(directory, volume, cutorder.RECLAIM, stub,
                        folder_stamp(now)) as (pending, target):
        for path in files:
            digest, source = _moved_digest(directory, volume, path)
            moved[path.name] = {'size': path.stat().st_size, 'sha256': digest, 'from': source}
            replace_file(path, target / path.name, attempts=cutorder.tries(path))
        cutorder.take_place(directory, volume, pending)
    Ledger(directory, volume).recover()
    cloudstate.retire_copy(directory, volume, target, now)
    record = {'volume': volume, 't': utc_stamp(now),
              'quarantine': str(target.relative_to(directory)), 'moved': moved,
              'last_record': ledger.latest,
              'new_image': {'size': image.stat().st_size, 'sha256': _sha256(image)}}
    if cloud is not None:                       # where its data is, and only there
        record['cloud'] = {name: cloud['copy'][name] for name in ('generation', 'bucket', 'key')}
    append(state_path(directory, RECLAIMED), record)
    return record


# Design 99: RMM's status that means the volume holds data for RMM.
RMM_HAS_DATA = ('MASTER', 'USER')


def _bring_back(directory, volume, recall):
    """Design 146.10: a SCRATCH volume that no reclaim will make its label
    stub, and whose image is only in the cloud: its image is asked for."""
    try:
        if cloudstate.in_cloud(directory, volume) is not None:
            recall(volume)
    except fence.Fenced:
        raise
    except (OSError, ValueError) as exc:
        logging.error('ETAPE scratch %s: its image could not be asked for: %s', volume, exc)


def recall_scratch(directory, state, recall, cancelled=None):
    """Design 146.10: in a library with no reclaim, or none that RMM can
    confirm, every SCRATCH volume whose image is only in the cloud: a scratch
    mount of it would be refused for ever."""
    copied = cloudstate.volumes(directory)
    for volume, entry in sorted(state.snapshot().items()) if copied else ():
        if cancelled and cancelled():
            break
        if entry['status'] == SCRATCH and volume in copied:
            _bring_back(directory, volume, recall)


def reclaim_scratch(directory, state, grace_hours, now=None, limit=None, hold=None,
                    cancelled=None, confirm=None, disputed=None, waiting=None, recall=None):
    """Volumes SCRATCH for at least grace_hours and not reclaimed since,
    oldest first, at most limit reclaimed.  None = off.  hold(volume) is a
    context manager giving True while nobody may mount the volume (32c:
    the catalog's maintenance hold; without it, the caller guarantees no
    session, as the startup did in 32a).  Under the hold the volume's
    state must still be the one chosen: a mount made it PRIVATE, or a
    notice changed it, and it is left alone.  cancelled() is asked before
    each volume (a closing server).  A failure on one volume is logged and
    the others go on.  Design 99: confirm(volume, since) is the second key,
    RMM's status from a listing taken after `since` (SCRATCH since then, or
    returned again by RMM), and the time of that listing (None: not known
    yet, asked for; the volume's name goes to `waiting`, a list, when
    given); only 'SCRATCH' lets the volume be reclaimed; MASTER or USER
    puts it PRIVATE again (ScratchState.disputed) and calls
    disputed(volume, status); anything else leaves it alone.  confirm
    None: the server's word alone (scratch_reclaim confirm "none").
    recall(volume) (design 146.10): asks for the image of one that is only in
    the cloud and is not reclaimed: no labels kept of it, or RMM cannot list
    it."""
    if grace_hours is None:
        return []
    recall = recall or (lambda volume: None)
    hold = hold or (lambda volume: nullcontext(True))
    cutoff = (time.time() if now is None else now) - grace_hours * 3600
    chosen = []
    for volume, entry in state.snapshot().items():
        if entry['status'] != SCRATCH or entry.get('reclaimed'):
            continue
        since = entry_epoch(entry)
        if since is not None and since <= cutoff:
            chosen.append((since, volume, entry))
    out = []
    for since, volume, entry in sorted(chosen):
        if (limit is not None and len(out) >= limit) or (cancelled and cancelled()):
            break
        said = 'SCRATCH', None
        if confirm is not None:
            kind = reclaim_kind(directory, volume)
            if kind is None:
                continue                        # nothing to free: RMM not asked
            if kind == 'recall':
                _bring_back(directory, volume, recall)
                continue
            if kind != 'finish':
                said = confirm(volume, max(since, state.returned_again.get(volume, since)))
        if said is None:
            if waiting is not None:
                waiting.append(volume)
            continue                            # RMM's word asked for: next pass
        word, listed = said
        if word != 'SCRATCH' and word not in RMM_HAS_DATA:
            if word != UNLISTED:                # P3-5: the agent said it once
                logging.info('ETAPE scratch reclaim of %s waits: RMM says %s', volume, word)
            else:
                _bring_back(directory, volume, recall)
            continue
        with hold(volume) as held:
            if not held or state.snapshot().get(volume) != entry:
                continue                        # mounted, retained, or changed
            if word in RMM_HAS_DATA:
                try:
                    # Nothing of a reclaim that failed stands in its owner's way.
                    cutorder.cut(directory, volume, cutorder.RECLAIM)
                    if state.disputed(volume, word, listed) and disputed is not None:
                        disputed(volume, word)
                except fence.Fenced:
                    raise                       # HA2 2.2: the pass ends
                except OSError as exc:
                    logging.error('ETAPE scratch state of %s not saved (RMM says %s): %s',
                                  volume, word, exc)
                continue
            try:
                record = reclaim_one(directory, volume, now)
            except fence.Fenced:
                raise
            except (RecoveryRequired, OSError, ValueError) as exc:
                logging.error('ETAPE scratch reclaim of %s not done: %s', volume, exc)
                continue
            if record is None:
                _bring_back(directory, volume, recall)
                continue
            try:
                state.mark_reclaimed(volume, record['t'])
            except fence.Fenced:
                raise
            except OSError as exc:
                # Reclaimed and journalled; only the marker is missing, so
                # the next pass finds a CLEAN fresh image and reclaims
                # nothing of value.
                logging.error('ETAPE scratch state of %s not marked: %s', volume, exc)
        logging.warning('ETAPE reclaimed scratch volume %s (quarantine %s)',
                        volume, record['quarantine'])
        out.append(record)
    return out


PURGED = '.etape-quarantine-purged.jsonl'


def _count_released(directory, root, days, now):
    """Design 188: since when the -release folders are counted, said the
    first time to who has some; None: not known, and none is purged."""
    try:
        if quarantine.counted_since(directory) is not None:
            return quarantine.counted_since(directory)
        since = quarantine.count_from(directory, now)
    except fence.Fenced:
        raise
    except OSError as exc:
        logging.error('ETAPE quarantine: %s not read or written (%s): no %s folder is purged',
                      quarantine.STATE, exc, quarantine.RELEASE)
        return None
    kept = sum(folder.name.endswith(quarantine.RELEASE) for folder in root.iterdir())
    if kept:
        logging.warning('ETAPE quarantine of %s: %d folders of released volumes (%s), which '
                        'nothing deleted before, will be deleted from %s on (quarantine_days %s)',
                        directory, kept, quarantine.RELEASE, utc_stamp(since + days * 86400), days)
    return since


def purge_quarantine(directory, days, now=None, cancelled=None):
    """32c: delete the quarantine folders whose days are over
    (per_drive_quarantine.Terms).  Each one is journalled before its files go;
    a folder holding anything but plain files is left alone.  None = off.  The
    product's only deletion.  What it could not delete is told to who asks
    (per_drive_quarantine.last_purge)."""
    if days is None:
        return []
    now = time.time() if now is None else now
    root = Path(directory) / QUARANTINE
    out, failed = [], {}
    if not root.is_dir():
        quarantine.purged(directory, days, now, out, failed)
        return out
    terms = quarantine.Terms(directory, days, _count_released(directory, root, days, now))
    for name, exc in terms.unread:
        logging.error('ETAPE quarantine: %s not read (%s): no folder that depends on it is purged',
                      name, exc)

    def due(terms, folder):
        leaves, _ = terms.leaves(folder.name)
        return leaves is not None and leaves <= now
    for folder in sorted(root.iterdir()):
        if cancelled and cancelled():
            break
        match = QUARANTINED.fullmatch(folder.name)
        if (match is None or match.group(3) not in quarantine.PURGEABLE or folder.is_symlink()
                or not folder.is_dir()):
            continue
        if not due(terms, folder):
            continue
        try:
            with quarantine.gate(directory):    # no restore takes it meanwhile
                if not due(quarantine.Terms(directory, days, terms.counted), folder):
                    continue                    # one began since
                files = sorted(folder.iterdir())
                if any(f.is_symlink() or not f.is_file() for f in files):
                    logging.error('ETAPE quarantine %s holds more than files: not purged',
                                  folder.name)
                    failed[folder.name] = 'it holds more than files'
                    continue
                record = {'folder': folder.name, 'volume': match.group(2), 't': utc_stamp(now),
                          'files': {f.name: f.stat().st_size for f in files}}
                append(state_path(directory, PURGED), record)
                for f in files:
                    fence.remove(f)
                fence.remove_dir(folder)
        except fence.Fenced:
            raise                               # HA2 2.2: the pass ends
        except (OSError, ValueError) as exc:
            logging.error('ETAPE quarantine %s not purged: %s', folder.name, exc)
            failed[folder.name] = str(exc)
            continue
        logging.warning('ETAPE purged quarantine %s (%d bytes)', folder.name,
                        sum(record['files'].values()))
        out.append(record)
    quarantine.purged(directory, days, now, out, failed)
    return out


class ScratchMaintenance:
    """32c: the server's periodic task.  Each pass reclaims up to
    policy.batch volumes (held in the catalog against mounts) and purges
    the old quarantine.  First pass after first_delay seconds, then every
    interval_minutes, or after busy_delay while a full batch suggests more
    work.  emit(event) reports each reclaim and purge."""

    CONFIRM_DELAY = 120.0     # design 99: the next pass while RMM's word is awaited

    def __init__(self, directory, state, catalog, policy, emit=None,
                 first_delay=60.0, busy_delay=30.0, rmm=None, guard=None, recall=None):
        self.directory, self.state, self.catalog, self.policy = directory, state, catalog, policy
        # Design 146.10: the cloud tier's queue(), for a SCRATCH volume whose
        # image is only there and that is not reclaimed.
        self.recall = recall
        # Design 103 (S3, HA2_DESIGN 4.3): with "ha", the owned-file guard
        # looks before each pass; a late write it found skips the pass.
        self.guard = guard
        self.emit = emit or (lambda event: None)
        self.first_delay, self.busy_delay = first_delay, busy_delay
        self._stop = threading.Event()
        self._thread = None
        self.waiting = []
        # Design 99: the second key, the library's RMM agent.  Without an
        # enabled one a confirm 'rmm' policy reclaims nothing (it still
        # purges the quarantine); confirm 'none' is the server's word alone.
        self.confirm = None
        self.reclaim_hours = policy.grace_hours
        if policy.confirm == 'rmm' and policy.grace_hours is not None:
            if rmm is not None and getattr(rmm, 'enabled', False):
                self.confirm = rmm.scratch_word
                rmm.reclaim_every = policy.interval_minutes * 60        # design 181.4
            else:
                self.reclaim_hours = None
                logging.warning("ETAPE scratch reclaim of %s needs RMM's word (rmm_agent "
                                "enabled): nothing is reclaimed", directory)

    def run_once(self, now=None):
        self.waiting = []
        if self.guard is not None and self.guard():
            self.emit({'event': 'scratch_pass_skipped', 'reason': 'ha late write'})
            return [], []
        # Design 146.10: a tape that is only in the cloud cannot come back
        # while the file of an order that failed is there.
        cutorder.settle(self.directory, self.catalog.maintenance)
        reclaimed = reclaim_scratch(self.directory, self.state, self.reclaim_hours, now,
                                    limit=self.policy.batch, hold=self.catalog.maintenance,
                                    cancelled=self._stop.is_set, confirm=self.confirm,
                                    disputed=self._disputed, waiting=self.waiting,
                                    recall=self.recall)
        if self.recall is not None and self.reclaim_hours is None:
            recall_scratch(self.directory, self.state, self.recall, self._stop.is_set)
        for r in reclaimed:
            self.emit({'event': 'scratch_reclaimed', 'volume': r['volume'],
                       'quarantine': r['quarantine'], 'moved': sorted(r['moved'])})
        purged = purge_quarantine(self.directory, self.policy.quarantine_days, now,
                                  cancelled=self._stop.is_set)
        for r in purged:
            self.emit({'event': 'quarantine_purged', 'folder': r['folder'],
                       'bytes': sum(r['files'].values())})
        return reclaimed, purged

    def _disputed(self, volume, status):
        self.emit({'event': 'scratch_disputed', 'volume': volume, 'rmm': status})

    def _run(self):
        delay = self.first_delay
        while not self._stop.wait(delay):
            try:
                reclaimed, _ = self.run_once()
            except fence.Fenced as exc:          # HA2 2.2: no write permit
                logging.error('ETAPE scratch maintenance ends: %s', exc)
                return
            except Exception:
                logging.exception('ETAPE scratch maintenance pass failed')
                reclaimed = []
            if len(reclaimed) >= self.policy.batch:
                delay = self.busy_delay
            elif self.waiting:
                delay = min(self.CONFIRM_DELAY, self.policy.interval_minutes * 60)
            else:
                delay = self.policy.interval_minutes * 60

    def start(self):
        self._thread = threading.Thread(target=self._run, name='etape-scratch-maintenance',
                                        daemon=True)
        self._thread.start()
        return self

    def close(self, timeout=60.0):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
