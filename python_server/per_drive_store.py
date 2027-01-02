"""The store of one library: its AWS tape images, their ledgers and the
mounts of its units (PerDriveStore).  It starts no listener."""
from collections import OrderedDict
from contextlib import contextmanager, suppress
import dataclasses
import errno
import hashlib
import itertools
import logging
import os
from pathlib import Path
import threading
import time
import uuid
import weakref

import aws_format
import aws_index
from per_drive_bounded import Bounded
import per_drive_cloudstate as cloudstate
import per_drive_fence as fence
import per_drive_lab
import per_drive_progress as progress
import per_drive_rawio as rawio
import per_drive_reading as reading
import per_drive_room as room
import per_drive_writepoint
from etape_server import AWSTape, TapeBlock
from per_drive_durability import (EvidenceAborted, Ledger, RecoveryRequired, forget_evidence, gone,
                                  image_evidence, record_evidence, shared_identity)
from per_drive_layout import STATE_DIR, state_path
from per_drive_publication import publish_committed
from per_drive_ownership import (FolderLock, OwnershipCatalog, OwnershipError, RecallNeeded,
                                 UntouchedError, unit_key)
from per_drive_policy import LibraryPolicy
from per_drive_protocol import CONTROL_DEVICE, SCRA_NOT_STANDALONE, SMALL_BLOCK, BlockTooLarge
from per_drive_media import CAPACITY_DEVICE, MEDIA_EXTENDED, MountMetadata
from per_drive_compression import Compression, PackedBlock
from per_drive_labels import valid_vol1

# Design 95.12 (95.11 P3-2, card D95M): the room between a cartridge's
# logical and physical ends.  A real drive's early warning leaves tape for
# what its buffer still holds and the trailer labels.  ETAPE's warning is
# the server's, said after a batch is stored, behind what is already on
# its way: the unit's cache (512 KB) and the pipeline's batches (up to
# three of 512 KB).  On z/OS 1.1 MB went past a capacity of 4,000,000
# before the job saw it (D95M-R).  A sixteenth of a small custom capacity
# is less than that: the first warning was already the physical end, and
# the tape mark of the EOV ended ERA 38 (IEC022I 137-04, D95M2 JOB01065).
# So the room is a sixteenth and at least 8 MiB; every capacity of IBM's
# table (200 MB and up) keeps its sixteenth.
MIN_PHYSICAL_MARGIN = 8 << 20


def physical_end(capacity):
    """Design 95.12: the bytes at which a cartridge of this capacity
    reaches its physical end."""
    return capacity + max(capacity // 16, MIN_PHYSICAL_MARGIN)


class StoreUnavailable(OwnershipError):
    """The shared store is closing; no drive can admit a new request."""


class ConversionRefused(RuntimeError):
    """P16 block 3: a volume not converted; its image and ledger unchanged."""


def _fault_append(point, appended, flush=None):
    """P21-4 (design 35.3 point 6): lab fault injection only.  With
    ETAPE_FAULT_APPEND=point[:min_bytes] in the server's environment the
    process ends (os._exit) at that point of an append that has appended
    at least min_bytes: `partial` (some of the new bytes written and
    flushed to the file), `synced` (all of them fsynced, the ledger still
    DIRTY) or `mounted` (the ledger MOUNTED, before the checkpoint).
    Absent, nothing happens."""
    spec = per_drive_lab.get('ETAPE_FAULT_APPEND')
    if not spec:
        return
    name, _, minimum = spec.partition(':')
    if name != point or appended < int(minimum or 0):
        return
    if flush is not None:
        flush()
    logging.error('ETAPE_FAULT_APPEND %s after %d bytes: the server ends now', point, appended)
    logging.shutdown()
    os._exit(97)


class _WriteThrough:
    """S1 (design 62): where a mounted tape's writes since its last commit
    go as they arrive.  kind 'append': VOLSER.aws past its committed bytes
    (or over its final tape mark, D32); 'candidate': a new image file that
    holds every record.  start: the first record that is not committed in
    the destination; end: its size; digest: the running SHA-256 of its
    bytes [0, end); snapshots: (records, offset, digest) at start and every
    SNAPSHOT bytes after, so a rewrite of what is not committed rereads at
    most that much; last_tm: (record, offset, digest before it) of the last
    tape mark written, the cut a new file appends from (D32); original: the
    final tape mark an append over it replaced (put back on a failure); sure:
    (offset, digest) up to where a network folder is known to hold the bytes
    (design 150); owed: (offset, digest) of a candidate's first bytes, which
    are not known yet although sure is past them, or None; grouped: its
    flushes wait for a group, so what is past sure has to be read back;
    flushed: up to where a local folder was asked to have the bytes on its
    disk (D207); index: a candidate's, until the tape takes it."""
    __slots__ = ('kind', 'path', 'start', 'end', 'digest', 'snapshots', 'last_tm',
                 'original', 'original_at', 'committed_size', 'written', 'sure', 'owed',
                 'grouped', 'flushed', 'index')
    SNAPSHOT = 8 << 20

    def __init__(self, kind, path, start, end, digest, original=b'', committed_size=0):
        self.kind, self.path, self.start, self.end = kind, path, start, end
        self.digest = digest
        self.snapshots = [(start, end, digest.copy())]
        self.last_tm = None
        self.original = original
        self.original_at = end - len(original)
        self.committed_size = committed_size
        self.written = 0
        self.sure = (end, digest.copy())
        self.owed = None
        self.grouped = False
        self.flushed = end
        self.index = None


class _Sink:
    """Where a synchronize serializes the blocks it writes: the bytes go to
    `stream`, hashed and counted, and flushed as they go: a tape of gigabytes
    would wait for the last flush without a sign that it moves (D207)."""
    FLUSH_EVERY = 64 << 20

    def __init__(self, stream, digest, wrote=None):
        self.stream, self.digest, self.wrote = stream, digest, wrote
        self.size = self.flushed = 0

    def write(self, data):
        self.stream.write(data)
        self.digest.update(data)
        self.size += len(data)
        progress.tick()
        if self.wrote is not None:
            self.wrote(self.size)
        if self.size - self.flushed >= self.FLUSH_EVERY:
            self.stream.fsync()
            self.flushed = self.size
        return len(data)


def group_for(limits, mounted):
    """Design 150: what each tape may hold unconfirmed with so many mounted
    (limits: a PerDriveStore, or the class)."""
    return max(limits.FLUSH_GROUP_MIN,
               min(limits.FLUSH_GROUP, limits.UNCONFIRMED // max(mounted, 1)))


class Readings:
    """D239: the volumes that mounts want and have to be read whole first,
    each in a thread of its own: with SERVERIP2 the STC waits 15 s for an
    MNTS, and a tape of gigabytes takes minutes.  read(volume, abort)."""

    def __init__(self, read):
        self._read, self._lock = read, threading.Lock()
        self._threads, self._failed = {}, {}
        self.stop = threading.Event()

    def begin(self, volume):
        """A thread that reads it, unless one does; an OSError without one."""
        with self._lock:
            if volume in self._threads or self.stop.is_set():
                return
            thread = threading.Thread(target=self._run, args=(volume,),
                                      name=f'etape-read-{volume}', daemon=True)
            try:
                thread.start()
            except RuntimeError as exc:             # the system gives no more
                raise OSError(errno.EAGAIN, f'{volume}: NO THREAD TO READ IT') from exc
            self._threads[volume] = thread

    def _run(self, volume):
        failed = None
        try:
            self._read(volume, self.stop.is_set)
        except Exception as exc:                    # the next mount's
            failed = exc
        with self._lock:
            self._threads.pop(volume, None)
            if failed is not None:
                self._failed[volume] = time.monotonic(), failed

    def reads(self, volume):
        with self._lock:
            return volume in self._threads

    def failure(self, volume, within):
        """What ended its reading so lately, once; None: nothing did."""
        with self._lock:
            when, failed = self._failed.pop(volume, (0.0, None))
        return failed if failed is not None and time.monotonic() - when < within else None

    def still_running(self):
        with self._lock:
            return [thread.name for thread in self._threads.values()]

    def close(self, wait=5.0):
        self.stop.set()
        with self._lock:
            threads = list(self._threads.values())
        limit = time.monotonic() + wait
        for thread in threads:
            thread.join(max(0.0, limit - time.monotonic()))


class PerDriveStore:
    # Volumes held at once: one per drive of the library (D29, #163: it
    # was 16 for every library; the 32 units of LIB3490 refused the 17th
    # mount).  __init__ sets it from the policy's units; this is the
    # default policy's (0610-061F).
    MOUNT_SLOTS = 16
    # H1 (design 60): the running SHA-256 kept per volume between mounts
    # (two hash objects, well under 1 KB, an entry).
    DIGEST_KEEP = 4096

    def __init__(self, directory, policy=None, compression=None, sync_append=False,
                 write_pipeline=0, indexed=True, write_through=False, lock=True,
                 network=False):
        if policy is not None and not isinstance(policy, LibraryPolicy):
            raise ValueError('Invalid library policy')
        if compression is not None and not isinstance(compression, Compression):
            raise ValueError('Invalid compression policy')
        self._policy = policy if policy is not None else LibraryPolicy()
        # D29: a real library holds one cartridge per drive.
        self.MOUNT_SLOTS = len(self._policy.devices)
        # P16a (design 29): how a durable sync stores the blocks it writes
        # for the first time; mounts and digests never depend on it.
        self._compression = compression if compression is not None else Compression()
        # P21-4 (design 35): a durable sync appends what is new when it can.
        self._sync_append = bool(sync_append)
        # P22 B (design 36.5): the deepest pipeline HELO may grant (0 off).
        self.write_pipeline = int(write_pipeline)
        # D5 (design 39): a mounted tape is served from its file through a
        # block index; False keeps the whole-image load (the tests compare).
        self._indexed = bool(indexed)
        # S1 (design 62): what a WBAS writes goes to the sync's destination
        # as it arrives (indexed tapes with append only).
        self._write_through = bool(write_through) and self._indexed and self._sync_append
        # D202 (design 145.2): on network storage the other machine may
        # restart, or drop a delayed write, between a WBAS and its FSYN: the
        # size stays right and the FSYN, which opens the file again, would
        # see no error.  Each WBAS ends with a flush of the file; once the
        # folder has shown that it can be read past this system's cache
        # (flush_in_groups, design 150), every FLUSH_GROUP bytes and the
        # FSYN do, and what they flushed is read back and compared.  A local
        # disk needs none: this system keeps the pages until the FSYN.
        self._flush_writes = bool(network)
        self._read_back = False
        # D206: MOUNTED, not read at their session's end, or not read at the
        # server's start (D240) -> whether something may have written on them;
        # how often in a row the folder answered and the volume could not be
        # read, and when it is tried again; and the Beat of each one that is
        # being read now, with what it had when it was last seen to move.
        self._unread = {}
        self._unreadable = {}
        self._again = {}
        self._reading = {}
        self._moved = {}
        self.readings = Readings(self._read_apart)
        self.fsyn = {'append': 0, 'candidate': 0, 'write_through_bytes': 0}
        self.directory = Path(directory).resolve(strict=True)
        self._used_folder = reading.present(self.directory / STATE_DIR)
        # Design 103 (S3, HA2_DESIGN 1.5): with "ha" no FolderLock (lock
        # False): the lease keeps the other nodes out, the node's
        # server.lock the other servers of this node.
        self.folder_lock = FolderLock(self.directory).acquire() if lock else None
        self.catalog = OwnershipCatalog()
        # D208: the orders of the STC that read this folder and that are not
        # of a unit of its own (SCRA, SCRV, RMMQ, RMMR), one at a time.
        self.orders = Bounded(f'library folder {self.directory}')
        self._no_tier = cloudstate.NoTier(self.directory)
        self._mounted = {}
        self._digests = OrderedDict()   # H1: volume -> (sha256, size, digest, cut)
        self.mount_hash = {'kept': 0, 'read': 0}   # H1: write mounts by source
        self._condition = threading.Condition()
        self._active = 0
        self._closing = False

    @contextmanager
    def _call(self):
        with self._condition:
            if self._closing:
                raise StoreUnavailable('Store closed')
            self._active += 1
        try:
            yield
        finally:
            with self._condition:
                self._active -= 1
                self._condition.notify_all()

    # Design 69: a stand-alone library's scratch catalog (per_drive_standalone),
    # set by the server; None for a library-mode library.
    standalone = None

    # Design 146: the library's cloud tier (what per_drive_cloudstate.NoTier
    # documents), set by the server; None for a library with no "cloud".
    cloud = None

    @property
    def tier(self):
        """The one to ask: NoTier's answers when there is none."""
        return self._no_tier if self.cloud is None else self.cloud

    @property
    def policy(self):
        return self._policy

    @property
    def max_block(self):
        """Design 78 (D67, #297): the longest block this library stores."""
        return self._policy.max_block

    @property
    def serves_standalone(self):
        return self.standalone is not None

    def add_volumes(self, volumes, media=None):
        """Design 69: volumes a stand-alone library registers while the
        server runs (the management API; their images exist already), on
        the library's base cartridge or, media 'ECCST'/'EHPCT', on that one.
        A policy that admits any volume (None) stays so."""
        volumes = frozenset(volumes)
        with self._condition:
            change = {}
            if self._policy.volumes is not None:
                change['volumes'] = self._policy.volumes | volumes
            if media == 'ECCST':
                change['eccst_volumes'] = self._policy.eccst_volumes | volumes
            elif media == 'EHPCT':
                change['ehpct_volumes'] = self._policy.ehpct_volumes | volumes
            if change:
                self._policy = dataclasses.replace(self._policy, **change)
            return self._policy

    def reserve_scratch(self, device, system=None):
        """Design 69, SCRA: (result, VOLSER or None) for one of this
        library's units; SCRA_NOT_STANDALONE for a library-mode library or a
        unit that is not this library's.  Design 91a: system, the unit's
        system (a shared stand-alone library reserves for (system, unit),
        under its one catalog lock: atomic across the systems).  NotNow
        (per_drive_bounded) when the folder does not answer."""
        def reserve():
            with self._call():
                return self.standalone.reserve(unit_key(system, device))
        with self._call():
            if self.standalone is None or device not in self._policy.devices:
                return SCRA_NOT_STANDALONE, None
        return self.orders.run(reserve)

    def open_session(self, device, wait_timeout=0, system=None):
        with self._call():
            if device != CONTROL_DEVICE:    # design 44: no unit to configure
                self._policy.require_device(device)
            if system is None:
                return self.catalog.open_session(device, wait_timeout)
            # Design 91a: one live session a (system, device).
            return self.catalog.open_session(device, wait_timeout, system=system)

    def begin_session_retirement(self, session):
        with self._call():
            self.catalog.begin_retirement(session)

    def require_image(self, volume, ledger=None):
        """Design 146.9: RecallNeeded when the volume's image is only in the
        cloud.  A volume that is not the library's is mount()'s to refuse; a
        state that could not be read now left the volume as it was (D131)."""
        if self._policy.volumes is not None and volume not in self._policy.volumes:
            return
        try:
            state = cloudstate.in_cloud(self.directory, volume, ledger)
        except OSError as exc:
            late = self._untouched(volume, exc)
            if late is not exc:
                raise late from exc
            raise
        if state is not None:
            raise RecallNeeded(f'{volume} IS IN THE CLOUD, BUCKET {state["copy"]["bucket"]}')

    def _used(self, volume):
        """A session of the volume ended clean, and it is free: the tier
        knows (design 146.5, used_at).  Its failure is not the session's."""
        if self.cloud is None:
            return
        try:
            self.cloud.used(volume)
        except fence.Fenced:
            raise
        except Exception:
            logging.exception('ETAPE cloud: the last use of %s could not be noted', volume)

    def _folder_answers(self):
        """Whether the library is there: its folder, and the server's in it
        once there has been one (a mount point without its disk is a folder
        too, an empty one)."""
        try:
            os.stat(self.directory / STATE_DIR)
        except OSError as exc:
            return gone(exc) and not self._used_folder and self.directory.is_dir()
        self._used_folder = True
        return True

    def _untouched(self, volume, exc):
        """D131: this OSError left volume as it was: the exception to raise,
        which says so, for a temporary refusal.  Windows says 'not found' of
        a file server that it cannot reach, and one that has started without
        its disk says it of every file: that is no missing image."""
        if isinstance(exc, FileNotFoundError) and not (gone(exc) and self._folder_answers()):
            exc = OSError(errno.EIO, f'{volume}: ITS FOLDER CANNOT BE READ YET')
        exc.volume_untouched = True
        return exc

    def _verify_unread(self, volume, abort=None):
        """D206: a session of volume ended with its ledger MOUNTED (nothing
        uncommitted) and its image or its ledger could not be read or
        written then (a file server that had stopped); or the start could
        not read it (D240).  Read it now, as the next start would: the image
        is the committed one, CLEAN, and the volume is free.  An OSError: it
        still cannot be done, and the volume stays as it was; also when
        abort() gives the reading up.  Another image, or a write that was
        cut, stays retained, for the operator."""
        if volume not in self.catalog.snapshot():
            self._forget_unread(volume)         # an order ended it meanwhile
            return True
        if not self.catalog.hold_retained(volume):
            return False                # an order has it, or this check in another thread
        free = False
        self._moved.pop(volume, None)
        beat = progress.current() or progress.Beat()
        with self._condition:
            self._reading[volume] = beat
        try:
            with progress.watched(beat):
                ledger = Ledger(self.directory, volume)
                if ledger.latest is None and reading.absent(ledger.path, self.directory):
                    raise OSError(errno.EIO, f'{volume}: ITS LEDGER IS NOT THERE')
                # One with no record whole (its first write was cut) is made
                # by recover(), as at a start.
                state = 'CLEAN' if ledger.latest is None else ledger.latest['state']
                if state in ('MOUNTED', 'CLEAN'):
                    if (state == 'MOUNTED' and self._unread.get(volume)
                            and shared_identity(self.directory)):
                        # What its session wrote: a file server that restarted may
                        # have lost its end and kept its size and time (R14).
                        forget_evidence(self.directory,
                                        {ledger.latest['image']['name'], volume + '.aws'})
                    try:
                        ledger.recover(abort=abort)
                    except FileNotFoundError:
                        # As the start: one that is only in the cloud is whole.
                        if cloudstate.in_cloud(self.directory, volume, ledger) is None:
                            raise
                        free = True
                else:
                    logging.error('ETAPE %s stays retained: its ledger could be read and it is %s',
                                  volume, state)
                free = free or ledger.latest['state'] == 'CLEAN'
        except EvidenceAborted:
            return True
        except RecoveryRequired as exc:
            logging.error('ETAPE %s stays retained: its image was read and is not the committed '
                          'one (%s)', volume, exc)
        except fence.Fenced:
            raise
        except OSError as exc:
            late = self._untouched(volume, exc)
            if late is not exc:
                raise late from exc
            raise
        finally:
            self.catalog.end_retained(volume, free)
            with self._condition:
                # Another thread may have begun to read it since: that sign is its own.
                if self._reading.get(volume) is beat:
                    del self._reading[volume]
        self._forget_unread(volume)
        if free:
            logging.warning('ETAPE %s is free again: its image was read and is the committed one',
                            volume)
            self._used(volume)
        return True

    def _forget_unread(self, volume):
        for kept in (self._unread, self._unreadable, self._again):
            kept.pop(volume, None)

    def wait_for_folder(self, refused):
        """D240: refused, what recover_ledgers gives.  Those that it could not
        read (a file held by another program, a folder that stopped answering)
        say nothing of the volume: each one waits as a volume whose folder
        failed at its session's end (D206), and is free once it is read.  Not
        one whose image is not there."""
        waiting = [volume for volume, exc in sorted(refused.items())
                   if isinstance(exc, OSError) and not isinstance(exc, fence.Fenced)
                   and not (isinstance(exc, FileNotFoundError)
                            and self._untouched(volume, exc) is exc)]
        for volume in waiting:
            self.catalog.retain(volume)
            self._unread[volume] = True         # by whom it was mounted is not known
        if waiting:
            logging.warning('ETAPE %d volume(s) of %s could not be read at the start: they are '
                            'read again by themselves', len(waiting), self.directory)

    READING_STALLS = 60.0
    UNREADABLE_AFTER = 3

    @staticmethod
    def _not_yet(volume):
        """The temporary refusal of a mount of a volume that waits."""
        late = OSError(errno.EIO, f'{volume}: ITS FOLDER CANNOT BE READ YET')
        late.volume_untouched = True
        return late

    def _goes_on(self, volume):
        """Whether the reading of the volume in another thread moves: False
        when it has not for READING_STALLS seconds, None when there is none."""
        beat, now = self._reading.get(volume), time.monotonic()
        if beat is None:
            return None
        count, since = self._moved.get(volume, (None, now))
        if beat.count != count:
            self._moved[volume] = beat.count, now
            progress.tick()
            return True
        return now - since <= self.READING_STALLS

    def _await_reading(self, volume):
        """Another thread reads the volume whole now (the monitor: minutes for
        a tape of gigabytes): this mount waits for it while it goes on, and
        its request says so (D207)."""
        while True:
            goes_on = self._goes_on(volume)
            if goes_on is None:
                return
            if not goes_on:
                raise self._not_yet(volume)
            time.sleep(0.1)

    # D239: with SERVERIP2 the STC gives an MNTS 15 s, whatever it receives,
    # and a volume that waits for its folder is read whole: an MNTS is told
    # before that to come again (status 7, every few seconds, for as long as
    # it takes and with the unit free for its operator).
    READ_WAIT = 8.0

    def _read_apart(self, volume, abort):
        with self._call():
            self._verify_unread(volume, abort)

    def being_read(self, volume):
        """Before the mount of a volume that waits for its folder: whether it
        is still being read READ_WAIT seconds later.  An OSError: it cannot be
        read now, or its reading has stopped."""
        end, begun = time.monotonic() + self.READ_WAIT, False
        while volume in self._unread:
            # Before its failure: one that fails between the two still counts as
            # read, and its failure is found at the next look.
            reads = self.readings.reads(volume)
            failed = self.readings.failure(volume, self.READING_STALLS / 2)
            if failed is not None:
                raise failed
            if self._goes_on(volume) is False:
                raise self._not_yet(volume)
            if volume not in self._reading and not reads:
                if begun and (self.readings.stop.is_set() or not self.catalog.left(volume)):
                    return False            # an order has it: the mount waits for that
                # Else nobody does: another mount was told of its failure, or
                # the monitor's reading failed.  Again, and not in the mount.
                try:
                    self.readings.begin(volume)
                except OSError as exc:
                    raise self._not_yet(volume) from exc
                begun = True
            if time.monotonic() > end:
                return True
            time.sleep(0.05)
        return False

    def waiting(self):
        """Whether some volume waits for its folder (verify_unread)."""
        return bool(self._unread)

    def verify_unread(self, abort=None):
        """D206: each volume that waits for its folder (RetainedMonitor, every
        pass).  A folder that does not answer ends the pass; abort() too."""
        for volume in sorted(self._unread):
            if abort is not None and abort():
                return
            began = time.monotonic()
            if began < self._again.get(volume, 0.0):
                continue
            try:
                with self._call():
                    self._verify_unread(volume, abort)
            except fence.Fenced:
                raise
            except OSError:
                if not self._folder_answers():
                    return
                failures = self._unreadable[volume] = self._unreadable.get(volume, 0) + 1
                now = time.monotonic()
                if failures >= self.UNREADABLE_AFTER and now - began > 1.0:
                    # It is the volume: one of gigabytes with a bad sector at
                    # its end is not read at every pass for ever.
                    self._again[volume] = now + 10 * (now - began)

    def _claim_volume(self, session, mount, volume, mode, admit=None):
        """The catalog's mount; D206: of a volume that waits for its folder,
        after reading it, or a temporary refusal (an OSError), never the
        RECOVERY REQUIRED that makes a read recovery give up."""
        if volume in self._unread and not self._verify_unread(volume):
            self._await_reading(volume)
        try:
            return self.catalog.mount(session, mount, volume, mode,
                                      **({} if admit is None else {'admit': admit}))
        except OwnershipError as exc:
            if volume in self._unread and 'RECOVERY' in str(exc):
                raise self._not_yet(volume) from exc
            raise

    def mount(self, session, mount, volume, mode='R', admit=None):
        """admit: as the catalog's."""
        with self._call():
            self._policy.require_volume(volume)
            owner = self._claim_volume(session, mount, volume, mode, admit)
            half = False                # its MOUNTED record is on the disk, or may be

            def not_loaded(cause):
                """D206: an image that could not be read now is no bad one."""
                if isinstance(cause, OSError):
                    return cause
                return RecoveryRequired('RECOVERY REQUIRED: AWS load failed')

            def initialize():
                nonlocal half
                with self._condition:
                    if volume in self._mounted:
                        return
                    if len(self._mounted) >= self.MOUNT_SLOTS:
                        # D2: refused before any disk I/O; nothing to recover.
                        raise UntouchedError('Mount buffer capacity exhausted')
                    # Reserve buffer capacity before any disk I/O.
                    self._mounted[volume] = None
                ledger = None
                try:
                    ledger = Ledger(self.directory, volume)
                    self.require_image(volume, ledger)
                    evidence = ledger.recover()
                    published = publish_committed(ledger)
                    evidence = published
                    tape = AWSTape(volume, self.directory / published['name'])
                    if self._indexed:
                        # D5: recover has compared the image with its evidence;
                        # the kept index of that evidence (39.6), or a walk of
                        # the headers.  Nothing expanded or kept in memory.
                        try:
                            walked = tape.open_indexed(
                                evidence, index=self._read_index(volume, evidence))
                        except aws_index.ImageMismatch:
                            raise RecoveryRequired('RECOVERY REQUIRED: loaded image mismatch')
                        except aws_index.LoadRefused as exc:
                            raise not_loaded(exc.__cause__) from None
                        if walked:
                            self._keep_index(volume, tape, evidence)
                        digest = cut = None
                    else:
                        if not tape.load():
                            raise not_loaded(tape.load_cause) from None
                        # Validate the exact serialized in-memory representation too.
                        digest, cut = self._digest(tape, running=True, cut=True)
                        if digest.hexdigest() != evidence['sha256']:
                            raise RecoveryRequired('RECOVERY REQUIRED: loaded image mismatch')
                    # P21-4: the committed image, for a later append (not
                    # one with the scratch template's trailer).
                    appendable = tape.persisted_size == evidence['size']
                    tape.committed_hash = digest if appendable else None
                    tape.committed_cut = cut if appendable and digest is not None else None
                    tape.mode = mode
                    tape.write_through = None
                    tape.write_first, tape.write_note = None, None
                    tape.write_marked = tape.write_tried = tape.request_failed = False
                    tape.held_back = False
                    ledger.append('MOUNTED', evidence, owner)
                    try:
                        self._validate_vol1(tape, volume)
                    except RecoveryRequired:
                        self._record_failure(owner, ledger)
                        raise
                    if (self._indexed and self._sync_append and mode == 'W'
                            and published['name'] == volume + '.aws'
                            and tape.persisted_size == evidence['size']):
                        # 39.6: the running SHA-256 for an append, in the
                        # background; read mounts compute nothing.  D32: and
                        # the one before the final tape mark, for a new file.
                        index = tape.blocks.index
                        cut = (index.offsets[-1] if len(index) and index.kinds[-1] == aws_index.KIND_TM
                               else None)
                        kept = self._take_digest(volume, evidence)
                        if kept is not None:
                            # H1 (design 60): this image's running SHA-256,
                            # kept at its last clean end: nothing to read.
                            tape.committed_hash, tape.committed_cut = kept
                        else:
                            tape.committed_hash = aws_index.PrefixHasher(
                                tape.filepath, evidence['size'], evidence['sha256'], cut=cut)
                        with self._condition:
                            self.mount_hash['kept' if kept is not None else 'read'] += 1
                    self._mounted[volume] = (owner, tape, ledger)
                    self._used_folder = True
                except BaseException as exc:
                    # P19D (10-10): a mount that fails keeps no reservation;
                    # the catalog retains the volume, nothing uses the slot.
                    self._release_buffer(volume)
                    if isinstance(exc, OSError) and not isinstance(exc, fence.Fenced):
                        # D131 (#405): the image or the ledger could not be
                        # read (EMFILE, a file held a moment), or the MOUNTED
                        # record not written: the volume is as a crash at that
                        # point would leave it, which its next mount (recover,
                        # publish_committed) takes; the mount fails, the
                        # volume is not retained.
                        # One that had no ledger yet needs none: its next
                        # mount makes it, for the first record comes whole or
                        # not at all.
                        latest = None if ledger is None else ledger.latest
                        half = latest is not None and (ledger.failed
                                                       or latest['state'] == 'MOUNTED')
                        late = self._untouched(volume, exc)
                        if late is not exc:
                            raise late from exc
                    raise
            try:
                self.catalog.operate(owner, volume, initialize)
            except BaseException as exc:
                if not (isinstance(exc, UntouchedError)
                        or getattr(exc, 'volume_untouched', False)):
                    raise
                # D2 (10-10): the volume was not touched (no I/O, no ledger):
                # release the device's claim instead of retaining it (P19D
                # retained four clean volumes this way).  If the release
                # itself fails the catalog keeps it retained (conservative).
                # D131: nor by a read that failed before the MOUNTED record.
                # One whose record is or may be on the disk is read again
                # before it is free (D206): its ledger would keep it refused.
                if half:
                    self._unread[volume] = False
                try:
                    self.catalog.detach(owner, volume, lambda: True, refused=half)
                except Exception:
                    pass
                raise
            return owner

    def retains(self, volume):
        """32d-1 (11-10): this server refuses volume (RECOVERY REQUIRED):
        the catalog holds it recovery_required, or its ledger is not CLEAN
        (DIRTY, RECOVERY) or cannot be read.  A volume never mounted (no
        ledger) and one mounted now are not retained.  An OSError: it is not
        known now (its folder does not answer, or the volume waits to be read
        since it did not, D206); a RMM told 'retained' takes a good volume
        out of its scratch."""
        looks = 2               # again what refuses it: that may have ended meanwhile
        while looks:
            waited = volume in self._unread
            entry = self.catalog.snapshot().get(volume)
            if entry is not None:
                if (self._unreadable.get(volume, 0) < self.UNREADABLE_AFTER
                        and volume in self._unread):
                    raise OSError(errno.EIO, f'{volume}: ITS FOLDER CANNOT BE READ YET')
                if waited and volume not in self._unread:
                    continue              # its reading has ended since: what it left
                return entry['recovery_required']
            looks -= 1
            try:
                latest = Ledger(self.directory, volume).latest
                if latest is None or latest['state'] == 'CLEAN':
                    return False          # else a mount may have taken it since
            except OSError as exc:
                if isinstance(exc, fence.Fenced) or not self._folder_answers():
                    raise
                # The folder answers: it is this file, if it is so twice.
            except Exception:             # damaged: refused at its mount
                pass
        return True

    def mounted(self, volume):
        """D98 (#360): a live session has volume mounted now (any mode; a
        session that is gone leaves it retained, which retains() says)."""
        return self.catalog.holder(volume) is not None

    def in_service(self, volume):
        """Its image was verified and a session has it mounted now."""
        with self._condition:
            return self._mounted.get(volume) is not None

    def buffered(self, volume):
        """32e-3: this server holds an in-memory buffer of volume."""
        with self._condition:
            return volume in self._mounted

    def _release_buffer(self, volume):
        """P19D (10-10): drop the in-memory buffer of a volume whose session
        or mount has ended without a CLEAN state.  Retention is not touched:
        it lives in the catalog (recovery_required) and in the ledger on
        disk, and the buffer is unreachable once the owner is gone (operate
        validates the session).  A server restart did the same; without it
        every volume cut mid-write kept one of the slots until then."""
        with self._condition:
            entry = self._mounted.pop(volume, None)
        if entry is not None:
            self._cancel_hash(entry[1])

    # -- D5 phase 2 (design 39.6) ------------------------------------------------

    def _index_path(self, volume):
        return state_path(self.directory, f'.{volume}.etape-index')

    def _read_index(self, volume, evidence):
        """The kept index of exactly this evidence, or None (a cache)."""
        try:
            data = reading.read_bytes(self._index_path(volume))
        except BlockingIOError:
            raise               # D210: it was waited for, and a request has time for one
        except OSError:
            return None
        try:
            return aws_index.decode_sidecar(data, evidence)
        except aws_index.LoadRefused as exc:
            logging.info('ETAPE index of %s not used: %s', volume, exc)
            return None

    def _keep_index(self, volume, tape, evidence):
        """Keep the index of an indexed tape whose image is exactly
        evidence; a failure only costs a walk at the next mount."""
        blocks = tape.blocks
        if not isinstance(blocks, aws_index.IndexedBlocks) or not blocks.matches(evidence):
            return
        try:
            fence.write_atomic(self._index_path(volume),
                               aws_index.encode_sidecar(blocks.index, evidence), fsync=False)
        except OSError as exc:
            logging.warning('ETAPE index of %s not kept: %s', volume, exc)

    def _keep_digest(self, volume, tape, evidence):
        """H1 (design 60): at a clean end, keep the committed image's
        running SHA-256 and the cut before its final tape mark for the next
        mount of this volume (hashlib cannot save its state to disk).  Only
        a hash that is exactly the evidence's; a mount hasher still reading
        is not waited for (the next mount reads, as before)."""
        if not (self._indexed and self._sync_append) or evidence['name'] != volume + '.aws':
            return
        digest = getattr(tape, 'committed_hash', None)
        cut = getattr(tape, 'committed_cut', None)
        if isinstance(digest, aws_index.PrefixHasher):
            if digest.alive():
                return
            try:
                digest, cut = digest.result(), digest.cut_digest()
            except aws_index.LoadRefused:
                return
        if digest is None or digest.hexdigest() != evidence['sha256']:
            return
        if cut is not None and cut[0] != evidence['size'] - aws_format.HEADER_SIZE:
            cut = None
        entry = (evidence['sha256'], evidence['size'], digest.copy(),
                 None if cut is None else (cut[0], cut[1].copy()))
        with self._condition:
            self._digests[volume] = entry
            self._digests.move_to_end(volume)
            self._trim_digests()

    def _trim_digests(self):
        while len(self._digests) > self.DIGEST_KEEP:
            self._digests.popitem(last=False)

    def _take_digest(self, volume, evidence):
        """H1: (digest, cut) copies for a mount of exactly that image, or None."""
        with self._condition:
            entry = self._digests.get(volume)
            if entry is None or (entry[0], entry[1]) != (evidence['sha256'], evidence['size']):
                return None
            self._digests.move_to_end(volume)
            _, _, digest, cut = entry
            return digest.copy(), None if cut is None else (cut[0], cut[1].copy())

    @staticmethod
    def _cancel_hash(tape):
        hasher = getattr(tape, 'committed_hash', None)
        if isinstance(hasher, aws_index.PrefixHasher):
            hasher.cancel()

    @staticmethod
    def _settle_hash(tape):
        """Before a sync: the running SHA-256 the background thread
        computed (it holds the file open; Windows cannot replace an open
        file).  A different image is RECOVERY; one it could not read is no
        append (the whole candidate)."""
        hasher = getattr(tape, 'committed_hash', None)
        if not isinstance(hasher, aws_index.PrefixHasher):
            return
        try:
            tape.committed_hash = hasher.result()
            tape.committed_cut = hasher.cut_digest()
        except aws_index.ImageMismatch:
            tape.committed_hash = tape.committed_cut = None
            raise RecoveryRequired('RECOVERY REQUIRED: committed image changed')
        except aws_index.LoadRefused:
            tape.committed_hash = tape.committed_cut = None

    @staticmethod
    def _digest(tape, running=False, cut=False):
        """The SHA-256 of the tape as serialized; with running, the hash
        object itself (P21-4: an append goes on from it); with cut, also
        the cut before a final tape mark (D32, _write_noting_cut)."""
        digest = hashlib.sha256()
        size = [0]
        class Sink:
            def write(self, data):
                digest.update(data)
                size[0] += len(data)
                return len(data)
        noted = PerDriveStore._write_noting_cut(Sink(), tape.blocks, 0, None,
                                                lambda: (size[0], digest.copy()))
        result = digest if running else digest.hexdigest()
        return (result, noted) if cut else result

    @staticmethod
    def _write_noting_cut(sink, blocks, prev_len, compression, here):
        """D32 (design 57): serialize blocks into sink as _write_blocks
        does.  When the last one is a tape mark, here() is taken just
        before it: the offset and running SHA-256 a new file written over
        that tape mark appends from.  Returns that, or None."""
        n = len(blocks)
        if not n or not blocks[n - 1].is_tapemark:
            AWSTape._write_blocks(sink, blocks, prev_len, compression)
            return None
        prev_len = AWSTape._write_blocks(sink, itertools.islice(iter(blocks), n - 1),
                                         prev_len, compression)
        noted = here()
        AWSTape._write_blocks(sink, [blocks[n - 1]], prev_len, compression)
        return noted

    def _operate(self, owner, volume, action, reads=False):
        """reads (D131, #405): the action only reads (a window, a position,
        the mount's metadata, the cartridge's end): it cannot change the
        image nor the ledger."""
        with self._call():
            def run():
                _, tape, ledger = self._mounted[volume]
                before = ledger.latest
                try:
                    return action(tape, ledger)
                except BaseException as exc:
                    if self._request_failure(exc, ledger, before, reads):
                        tape.request_failed = True
                    else:
                        self._record_failure(owner, ledger)
                    raise
            return self.catalog.operate(owner, volume, run)

    @staticmethod
    def _request_failure(exc, ledger, before, reads):
        """D131 (#405, review REV6-1118 P1-2): the failure is the request's,
        not the volume's: an OSError (the image could not be read: EMFILE,
        a file another program holds, EIO of a share) of an action that only
        reads, or of any action while the ledger is MOUNTED (the DIRTY record
        goes before any byte: nothing is uncommitted; D206: z/OS mounts for
        writing nearly every tape it only reads), with the ledger untouched
        by it.  The ledger stays as it
        was (MOUNTED, or DIRTY of a writer: never RECOVERY for it); the
        request fails and its session ends (DriveService), and the end of
        the session (disconnect: retire_clean) or the next start (recover)
        compares the image with its evidence before the CLEAN.  A Fenced
        (HA) is never one."""
        if not isinstance(exc, OSError) or isinstance(exc, fence.Fenced):
            return False
        latest = ledger.latest
        if (ledger.failed or before is None or latest is None
                or (latest['state'], latest['image']) != (before['state'], before['image'])):
            return False        # the ledger moved (a checkpoint's root says the same: kept)
        return reads or before['state'] == 'MOUNTED'

    @staticmethod
    @contextmanager
    def _committed(ledger):
        """D210: what a sync does after its commit.  Its data is on the disk and
        the ledger says so: a read that its folder has cut for so long makes
        no bad image of it.  The disk says how the volume is, as when a record
        could not be written (disconnect: retire_clean); this session cannot
        go on."""
        try:
            yield
        except (BlockingIOError, aws_index.LoadRefused) as exc:
            cause = exc if isinstance(exc, BlockingIOError) else exc.__cause__
            if not isinstance(cause, BlockingIOError):
                raise
            ledger.failed = True
            raise cause from None

    @staticmethod
    def _record_failure(owner, ledger):
        if not ledger.failed and ledger.latest['state'] in ('MOUNTED', 'DIRTY'):
            try:
                ledger.append('RECOVERY', ledger.latest['image'], owner)
            except Exception:
                # The ledger is now sticky-failed; preserve the original error.
                pass

    def _validate_vol1(self, tape, volume):
        if self._policy.require_vol1 and not valid_vol1(tape.blocks, volume):
            raise RecoveryRequired('RECOVERY REQUIRED: invalid VOL1 identity or length')

    # B6 (01-11): the sequential read, position, locate, write and
    # write_batch, which served the ETP2 orders retired in B5 (READ,
    # TPOS/RBID, LBLK, WRIT/WRTM, WBAT), are gone.  A client keeps its own
    # block position and every order carries it: WBAS is write_absolute,
    # RABS absolute_window, AFSP/ABSP/ALOC absolute_position.
    def mount_metadata(self, owner, volume):
        # D26: an extended cartridge (ECCST, design 63.6 EHPCT) says so.
        # Design 95: a capacity above 4 GiB - 1 goes in KiB.
        flags = CAPACITY_DEVICE if self._policy.capacity_mode == 'device' else 0
        if self._policy.media_for(volume) in ('ECCST', 'EHPCT'):
            flags |= MEDIA_EXTENDED
        capacity, unit = MountMetadata.wire_capacity(self._policy.capacity_for(volume))
        flags |= unit

        def metadata(tape, ledger):
            marks = (tape.blocks.tapemarks() if hasattr(tape.blocks, 'tapemarks')
                     else sum(block.is_tapemark for block in tape.blocks))
            return MountMetadata(volume, tape.mode, len(tape.blocks), marks,
                                 tape.position, capacity, flags).encode()
        return self._operate(owner, volume, metadata, reads=True)

    def absolute_window(self, owner, volume, base, count, limit, zlib=False,
                        max_block=SMALL_BLOCK):
        """Design 78: max_block, the longest block the session takes; a
        window that would have to start with a longer block is refused
        (BlockTooLarge) without retaining the volume."""
        from per_drive_window import validate_request, encode_window
        validate_request(base, count, limit)

        def window(tape, ledger):
            self._wt_before_read(volume, tape)
            try:
                return encode_window(tape.blocks, base, count, limit, zlib, max_block)
            except BlockTooLarge as exc:
                return exc
        result = self._operate(owner, volume, window, reads=True)
        if isinstance(result, BlockTooLarge):
            raise result
        return result

    def absolute_position(self, owner, volume, command, base):
        from per_drive_position import validate_request, query
        validate_request(command, base)
        return self._operate(owner, volume, lambda tape, ledger: query(tape, command, base),
                             reads=True)

    @staticmethod
    def _block_data(data):
        """bytes, or a read-only byte view into one request payload."""
        return isinstance(data, bytes) or (
            isinstance(data, memoryview) and data.readonly and data.format == 'B' and data.contiguous)

    @classmethod
    def _valid_entry(cls, b, limit=aws_format.MAX_BLOCK):
        """A data view, None (tape mark) or a PackedBlock (P16b: its
        expanded data and the smaller stream it came as), of at most limit
        logical bytes (design 78: the library's max_block)."""
        if b is None:
            return True
        if isinstance(b, PackedBlock):
            return (cls._block_data(b.data) and cls._block_data(b.stored)
                    and 1 <= len(b.stored) < len(b.data) <= limit)
        return cls._block_data(b) and 1 <= len(b) <= limit

    @staticmethod
    def _wire(b):
        """Bytes the entry took in the WBAS request."""
        if b is None:
            return 4
        if isinstance(b, PackedBlock):
            return 8 + len(b.stored)
        return 4 + len(b)

    @staticmethod
    def _entry_block(b):
        if b is None:
            return TapeBlock(is_tapemark=True)
        if isinstance(b, PackedBlock):
            # P17a: the stream and its length; the expanded data, which
            # only proved the stream, is not kept.
            return TapeBlock(data=None, stored=b.stored, length=len(b.data))
        return TapeBlock(data=b)

    @staticmethod
    def cartridge_bytes(tape):
        """Design 95c: the bytes of a mounted cartridge's image (headers
        and payloads, compressed as stored): the persisted records by their
        index, the tail in memory by its blocks.  The tape's length used,
        what a real drive's position on the tape is."""
        return PerDriveStore._size_of(tape.blocks)

    @staticmethod
    def _size_of(blocks, raw=True):
        """The bytes of these records in an image; raw False: without those
        that are still to be compressed, which nobody knows."""
        if isinstance(blocks, aws_index.IndexedBlocks):
            size, tail = blocks.index.end(blocks.persisted), blocks.tail
        else:
            size, tail = 0, blocks
        for block in tail:
            if block.is_tapemark:
                size += aws_format.HEADER_SIZE
                continue
            if not (raw or block.stored):
                continue
            payload = len(block.stored) if block.stored else block.length
            segments = aws_format.segment_lengths(payload)
            size += aws_format.HEADER_SIZE * len(segments) + payload
        return size

    @property
    def counts_cartridge(self):
        """Design 95c: the cartridge's end is known in device bytes only
        (channel mode counts logical bytes, which the index does not keep
        for a compressed block)."""
        return self._policy.capacity_mode == 'device'

    def cartridge_end(self, owner, volume):
        """Design 95c: WBAS_LOGICAL_END and WBAS_PHYSICAL_END as the
        cartridge's image is now against its capacity (0: none, or no
        limit); the physical end as physical_end() says (design 95.12)."""
        from per_drive_protocol import WBAS_LOGICAL_END, WBAS_PHYSICAL_END
        capacity = self._policy.capacity_for(volume)

        def end(tape, ledger):
            if not capacity:
                return 0
            size = self.cartridge_bytes(tape)
            flags = WBAS_LOGICAL_END if size >= capacity else 0
            if size >= physical_end(capacity):
                flags |= WBAS_PHYSICAL_END
            return flags
        return self._operate(owner, volume, end, reads=True)

    def write_absolute(self, owner, volume, base, blocks):
        blocks = tuple(blocks)
        if (type(base) is not int or not 0 <= base <= 0xffffffff or
                not 1 <= len(blocks) <= 2048 or base + len(blocks) > 0xffffffff or
                not all(self._valid_entry(b, self._policy.max_block) for b in blocks) or
                8 + sum(self._wire(b) for b in blocks) > 524288):
            raise ValueError('Invalid absolute batch')
        def mutate(tape, ledger):
            if tape.mode != 'W' or base > len(tape.blocks):
                return False  # Normal rejection under the volume lock; no dirty state.
            entries = [(base+i, self._entry_block(b)) for i, b in enumerate(blocks)]
            if tape.write_entries_rejection_reason(entries):
                return False
            first, ready = ledger.latest['state'] != 'DIRTY', None
            if first:
                try:
                    ready = self._before_first(volume, tape, ledger, base)
                except room.NoRoom as exc:
                    return exc              # nothing of the volume has changed
            try:
                self._note_write(volume, tape, ledger, owner, base)
                if first:
                    ledger.append('DIRTY', ledger.latest['image'], owner)
                if not tape.write_entries_at(entries):
                    raise RecoveryRequired('RECOVERY REQUIRED: absolute batch rejected')
            except BaseException:
                if ready is not None and ready.kind == 'candidate':
                    self._drop(ready.path)
                raise
            if self._write_through:
                self._wt_write(volume, tape, ledger, ready)
            return True
        done = self._operate(owner, volume, mutate)
        if isinstance(done, room.NoRoom):
            logging.error('ETAPE ERROR: VOLUME %s IS NOT WRITTEN: %s: THE VOLUME IS AS IT WAS',
                          volume, done)
            raise room.WriteRefused('ITS DISK HAS NO ROOM TO COPY THE TAPE') from done
        return done

    def _before_first(self, volume, tape, ledger, base):
        """D279 (design 180): before the DIRTY record of the first write since
        the commit, the destination of what it writes, and whole the copy of
        the tape that it may need (_wt_open).  A copy that does not fit
        (NoRoom) or fails leaves a volume with nothing uncommitted, and none
        of its bytes is in the disk.  None: the copy, if any, is made later,
        and here its room is only asked for."""
        blocks = tape.blocks
        indexed = isinstance(blocks, aws_index.IndexedBlocks)
        if self._write_through and indexed:
            ready = self._wt_open(volume, tape, ledger, base)
            if ready is not None:
                return ready
        if (base < tape.persisted_blocks - 1 or not self._sync_append
                or getattr(tape, 'committed_hash', None) is None):
            room.check(self.directory, blocks.index.end(base) if indexed
                       else self._size_of(blocks[:base], raw=not self._compression.active))
        return None

    @staticmethod
    def _drop(path):
        """The file of a copy that failed, out of the disk at once: for the
        next publication of its volume it may be days."""
        with suppress(OSError):
            fence.remove(path)

    # -- where the writes since the last commit began (per_drive_writepoint) --------

    def _note_write(self, volume, tape, ledger, owner, base):
        """Before a write at `base`, and before its DIRTY record: the mark of
        this mount, once, and where a write inside what is committed begins
        (its final tape mark is not: a new file goes over it).  Kept on the
        tape: write_first, the lowest record written since the commit;
        write_marked, this mount's mark is on disk; write_tried, it may be
        (a note that failed after its rename is there); write_note, the
        ledger record its last note names."""
        dirty = ledger.latest['state'] == 'DIRTY'
        if dirty and tape.write_first is not None and base >= tape.write_first:
            return
        records = tape.persisted_blocks
        at_end = base >= records or (base == records - 1 and tape.blocks[base].is_tapemark)
        after = ledger.latest['previous'] if dirty else ledger.digest
        # At the end only the mark is needed, or again when the last note
        # would be taken for this write's (two commits of the same image
        # leave the same ledger record).
        if not at_end or not tape.write_marked or tape.write_note == after:
            note = () if at_end else (after, base)
            tried, tape.write_tried = tape.write_tried, True
            try:
                per_drive_writepoint.record(self.directory, volume, owner, *note, last=dirty)
                tape.write_marked, tape.write_note = True, note[0] if note else None
            except OSError as exc:
                if isinstance(exc, fence.Fenced) or (tried and not at_end):
                    raise               # the disk may say the end: this write is not done
                # What is there is another mount's (not known: the order
                # refuses) or, at the end, an older note of this one (it
                # began before: it refuses, or asks).
                logging.warning('ETAPE %s: where this write begins could not be noted (%s): if it '
                                'is cut, the volume may not go back to its last committed file',
                                volume, exc)
        tape.write_first = base

    # -- S1 (design 62): what a WBAS writes goes to disk as it arrives ---------------

    def _wt_write(self, volume, tape, ledger, ready=None):
        """Put the tail of a mounted tape in its write-through destination
        (ready: the one that _before_first opened): the end of VOLSER.aws for
        an append, else a candidate image.  The tail waits in memory (as
        before design 62) only while the mount's PrefixHasher is still
        computing the committed image's hash, and the job with it once it is
        long (_wt_open)."""
        blocks = tape.blocks
        if not isinstance(blocks, aws_index.IndexedBlocks) or not blocks.tail:
            return
        wt = getattr(tape, 'write_through', None)
        try:
            if wt is None:
                wt = ready or self._wt_open(volume, tape, ledger, blocks.persisted)
                if wt is None:
                    return
                tape.write_through = wt
                self._wt_adopt(blocks, wt)
            self._wt_relies(wt)
            if blocks.persisted < wt.start:
                # A rewrite under what is not committed (DISP=MOD before
                # the end, a backspace into the committed records): the
                # file goes back to its committed image, the rest to a
                # candidate.
                self._wt_restore(wt)
                wt = tape.write_through = self._wt_candidate(volume, tape, blocks.persisted,
                                                             first=False)
                self._wt_adopt(blocks, wt)
            fence.under_lock(wt.path, lambda: self._wt_put(wt, blocks))
            blocks.persisted = len(blocks.index)
            blocks.tail, blocks.waiting = [], 0
            self._wt_forget_reads(blocks)
        except BaseException:
            self._wt_abandon(volume, tape)
            raise

    def _wt_put(self, wt, blocks):
        """The tail, which stays in memory, after the last record that is in
        the destination for sure: what a try that lost its lock left there
        goes away as in a rewrite."""
        if blocks.persisted < len(blocks.index):
            self._wt_rewind(wt, blocks.index, blocks.persisted)
        prev = self._prev_before(blocks.index, blocks.persisted)
        with fence.open_write(wt.path, 'r+b') as stream:
            stream.seek(wt.end)
            wt.end = self._wt_serialize(stream, wt, blocks.index, blocks.tail, wt.end, prev)
            self._wt_settle(stream, wt)

    # Design 150: what a network folder may hold unconfirmed, of a tape and
    # of all the mounted ones.  A flush costs the folder the same for 5 KB as
    # for megabytes (50 ms on the one measured), and every unit waits for its
    # own.  The driver gives a request up after 60 s without an answer
    # (ETAPETCP), and the units' groups may end at once: 512 MB written and
    # read back are 26 s at 40 MB/s.
    FLUSH_GROUP = 8 << 20
    FLUSH_GROUP_MIN = 512 << 10
    UNCONFIRMED = 512 << 20
    _in_groups = weakref.WeakSet()      # the stores of this process that do

    def flush_in_groups(self):
        """The folder gives a file's bytes past this system's cache
        (per_drive_storage.check): what is written there is read back before
        the ledger has it, and with write-through its flushes may wait for a
        group."""
        self._read_back = self._flush_writes
        self._in_groups.add(self)

    def _flush_group(self):
        return group_for(self, sum(len(store._mounted) for store in self._in_groups))

    def _wt_settle(self, stream, wt):
        """The end of each write to an image before its FSYN: on a network
        folder, to its disk when a group is complete (D202, design 150);
        else to the system, and every FLUSH_EVERY bytes to the disk: with a
        disk slower than z/OS, the FSYN of a tape of gigabytes would be one
        wait of minutes with no sign that it moves (D207)."""
        if self._flush_writes and (not self._read_back
                                   or wt.end - wt.sure[0] >= self._flush_group()):
            stream.fsync()
            self._wt_make_sure(wt, group=True)
        elif not self._flush_writes and wt.end - wt.flushed >= _Sink.FLUSH_EVERY:
            stream.fsync()
            wt.flushed = wt.end
        else:
            stream.flush()

    def _confirm(self, path, at, before, end, digest, last=True, relies=False):
        """Design 150: after a flush of a network folder, the bytes from
        `at` to `end` (last: the file's end), read from it and compared with
        what was written (the running hashes at both).  A file server that
        restarted, or a delayed write that was dropped, answers the flush
        with no error and gives other bytes, or another end, here.  Whether
        it was read; relies: these bytes have only this read to answer for
        them, so a folder that no longer gives it (another tape has just
        found out) is a refusal."""
        if not self._read_back:
            if relies:
                raise RecoveryRequired(self.NOT_READ_BACK)
            return False
        seen = before.copy()
        try:
            for chunk in rawio.read_back(path, at, end + 1 if last else end):
                seen.update(chunk)
                progress.tick()
        except rawio.UnbufferedIOError as exc:
            # Not at the start, but now: this tape's earlier flushes waited
            # for a read that cannot be (and those of the others that have a
            # group open: _wt_relies); from here on each write is flushed.
            self._read_back = False
            logging.error('ETAPE %s: its folder is no longer read past the cache: %s',
                          self.directory, exc)
            raise RecoveryRequired(self.NOT_READ_BACK) from exc
        if seen.digest() != digest.digest():
            raise RecoveryRequired('RECOVERY REQUIRED: THE FILE SERVER DOES NOT HOLD WHAT WAS WRITTEN')
        return True

    NOT_READ_BACK = 'RECOVERY REQUIRED: WHAT WAS WRITTEN CANNOT BE READ BACK'

    def _wt_relies(self, wt):
        """The folder is no longer read past the cache (another tape found
        out): one with a group open, whose flush waited for that read, fails;
        another goes on, with a flush per write."""
        if wt.grouped and not self._read_back:
            if wt.end != wt.sure[0] or wt.owed is not None:
                raise RecoveryRequired(self.NOT_READ_BACK)
            wt.grouped = False

    def _wt_make_sure(self, wt, group=False):
        """What this image's folder has not shown since it was last asked;
        group: but for what a candidate copied (_wt_candidate)."""
        self._wt_relies(wt)
        if wt.owed is not None and not group:
            self._confirm(wt.path, 0, hashlib.sha256(), *wt.owed, last=False, relies=True)
            wt.owed = None
        if self._confirm(wt.path, *wt.sure, wt.end, wt.digest,
                         relies=wt.grouped and wt.end != wt.sure[0]):
            wt.sure = (wt.end, wt.digest.copy())

    def _wt_before_read(self, volume, tape):
        """Design 150: a job that reads what it has just written (after a
        backspace) is given only what the folder is known to hold: a group's
        bytes may still be lost, and read as zeros."""
        wt = getattr(tape, 'write_through', None)
        if wt is None or not wt.grouped or (wt.end == wt.sure[0] and wt.owed is None):
            return
        try:
            fence.sync_file(wt.path)
            self._wt_make_sure(wt)
        except BaseException as exc:
            self._wt_abandon(volume, tape)
            if isinstance(exc, OSError) and not isinstance(exc, fence.Fenced):
                # Of the volume, not of this read (_request_failure).
                raise RecoveryRequired('RECOVERY REQUIRED: WHAT WAS WRITTEN COULD NOT BE FLUSHED: '
                                       f'{exc.strerror or exc}') from exc
            raise

    # What a job appends waits in memory for the hash of its tape, which is
    # read whole for it: gigabytes, with a tape of gigabytes in a folder that
    # is no faster than the job.  Once WAITING bytes do, each write waits
    # HASH_WAIT seconds for that hash before it is answered: its job goes on,
    # slowly.  Not for as long as the hash takes: a request can say that it
    # goes on for some seven minutes (per_drive_loopback) and a big tape is
    # read in more; z/OS would give the write up, and the tape with it.  And
    # the session of a unit that was lost meanwhile has to end before its
    # successor is refused (SUPERSEDE_WAIT, there).
    WAITING = 64 << 20
    HASH_WAIT = 10.0

    def _wt_open(self, volume, tape, ledger, at):
        """The destination of the first write since the commit, at record
        `at`, or None while the committed image's hash is not ready yet."""
        hasher = getattr(tape, 'committed_hash', None)
        blocks = tape.blocks
        committed = ledger.latest['image']
        first = ledger.latest['state'] != 'DIRTY'
        if isinstance(hasher, aws_index.PrefixHasher):
            if hasher.alive() and blocks.waiting >= self.WAITING:
                if not tape.held_back:
                    tape.held_back = True
                    logging.info('ETAPE %s: %d MB of what its job writes wait in memory until the '
                                 'tape has been read whole: the job writes slowly until then',
                                 volume, blocks.waiting >> 20)
                hasher.join(self.HASH_WAIT)
            if hasher.alive():
                return self._wt_early_candidate(volume, tape, committed, at, first)
            self._settle_hash(tape)
        base = tape.persisted_blocks
        path = self.directory / committed['name']
        digest = getattr(tape, 'committed_hash', None)
        cut = getattr(tape, 'committed_cut', None)
        appendable = (committed['name'] == volume + '.aws' and digest is not None
                      and committed['records'] == base == len(blocks.index)
                      and committed['size'] == tape.persisted_size
                      and not path.is_symlink() and os.stat(path).st_size == committed['size'])
        if appendable and at == base:
            wt = _WriteThrough('append', path, base, committed['size'], digest.copy(),
                               committed_size=committed['size'])
            wt.grouped = self._read_back
            return wt
        if (appendable and base > 0 and at == base - 1 and cut is not None
                and cut[0] == committed['size'] - aws_format.HEADER_SIZE
                and blocks.index.kinds[base - 1] == aws_index.KIND_TM):
            # D32 (design 57): a new file over the final tape mark; only if
            # those 6 bytes are that tape mark (else the candidate).
            with reading.open_read(path) as stream:
                stream.seek(cut[0])
                original = stream.read(aws_format.HEADER_SIZE)
            if len(original) == aws_format.HEADER_SIZE:
                length, _, flags = aws_format.unpack_header(original)
                if not length and aws_format.is_tape_mark(flags):
                    wt = _WriteThrough('append', path, base - 1, committed['size'],
                                       digest.copy(), original=original,
                                       committed_size=committed['size'])
                    assert wt.original_at == cut[0]
                    # Its first write rewinds to the cut (_wt_rewind).
                    wt.snapshots = [(base - 1, cut[0], cut[1].copy())]
                    wt.grouped = self._read_back
                    return wt
        return self._wt_candidate(volume, tape, at, first)

    def _wt_early_candidate(self, volume, tape, committed, at, first):
        """While the committed image's hash is being computed: a candidate
        for a write near its end that cannot be an append (a DISP=MOD goes
        over the last labels), or None.  Without it the copy waited for the
        hash, and the synchronize had both to do and the reading back
        (D207).  The copy's own hash and the few bytes after it say what that
        one would have: whether the image is still the committed one."""
        index = tape.blocks.index
        if (at >= tape.persisted_blocks - 1 or committed['records'] != tape.persisted_blocks
                or committed['size'] - index.offsets[at] > self.EARLY_REST):
            return None
        source, start = self.directory / committed['name'], index.offsets[at]
        hasher = tape.committed_hash
        hasher.cancel()
        tape.committed_hash = tape.committed_cut = None
        wt = self._wt_candidate(volume, tape, at, first)

        def committed_with(seen, start):
            with reading.open_read(source) as stream:
                stream.seek(start)
                while start < committed['size']:
                    chunk = stream.read(min(1 << 20, committed['size'] - start))
                    if not chunk:
                        break
                    seen.update(chunk)
                    start += len(chunk)
                    progress.tick()
            return seen.hexdigest() == committed['sha256']
        # The copy may have stored some blocks another way, also in as many
        # bytes (the segments of another program): then the image itself says.
        try:
            if not (wt.end == start and committed_with(wt.digest.copy(), start)
                    or committed_with(hashlib.sha256(), 0)):
                raise RecoveryRequired('RECOVERY REQUIRED: committed image changed')
            # The thread of that hash may still be in its last read, with the
            # image open: on Windows the synchronize could not put this one in
            # its place, and would leave a good tape to be recovered.  So would
            # a refusal here, once the tape has something of its job: then the
            # read may still come back before the synchronize.
            hasher.join(self.HASH_ENDS)
            if first and hasher.alive():
                raise reading.unreached(source)
        except BaseException:
            self._drop(wt.path)
            raise
        return wt

    EARLY_REST = 64 << 20
    # A read that has not come back is no progress: with what the copy may have
    # been silent before it, less than the 60 s that z/OS waits.
    HASH_ENDS = 20.0

    def _wt_candidate(self, volume, tape, upto, first):
        """A candidate image holding records [0, upto) of the tape, written
        the way a sync writes them (the same compression decisions), with
        its index: the tape's once it is taken (_wt_adopt).  For the first
        file of a scratch upto is 1: the VOL1.  first: nothing is uncommitted,
        and a copy that does not fit is refused before it begins (NoRoom); else
        it is tried.  The file of one that fails goes."""
        blocks = tape.blocks
        self._wt_forget_reads(blocks)          # what the append wrote is gone
        path = self.directory / f'.{volume}.{uuid.uuid4().hex}.etape-image.aws'
        wt = _WriteThrough('candidate', path, 0, 0, hashlib.sha256())
        wt.grouped = self._read_back
        wt.index = index = aws_index.Index()
        with room.reserved(self.directory, blocks.index.end(upto), lambda: wt.written,
                           refuse=first):
            try:
                # own_name: no lock, which a cut may take away, and the copy with it.
                with fence.open_write(path, 'xb', own_name=True) as stream:
                    wt.end = self._wt_serialize(stream, wt, index,
                                                (blocks[k] for k in range(upto)), 0, 0)
                    if self._read_back and wt.end >= self._flush_group():
                        # A tape of gigabytes, copied by one request of z/OS: what it
                        # copied is read back by the synchronize, another request.
                        stream.fsync()
                        wt.sure = wt.owed = (wt.end, wt.digest.copy())
                    else:
                        self._wt_settle(stream, wt)
            except BaseException as exc:
                self._drop(path)
                if room.is_full(exc):
                    raise room.NoRoom(wt.written) from exc
                raise
        return wt

    def _wt_adopt(self, blocks, wt):
        """The tape is read from now on in the candidate, which holds what is
        before the tail."""
        if wt.index is None:
            return
        blocks.index, wt.index = wt.index, None
        blocks.path = wt.path
        blocks.persisted = len(blocks.index)
        self._wt_forget_reads(blocks)

    WT_CHUNK = 4 << 20                 # serialized bytes written (and hashed) at once

    def _wt_serialize(self, stream, wt, index, blocks, offset, prev):
        """Write blocks at `offset` of stream as _write_blocks does (the
        same compression decisions), each record in the index; the bytes go
        through one buffer, hashed and written WT_CHUNK at a time (the hash
        is settled only where a copy of it is kept: before a tape mark and
        at a snapshot).  Returns the offset after them."""
        buf = bytearray()
        base = offset                      # file offset of buf[0]
        hashed = 0                         # bytes of buf already in the digest
        flushed = offset

        class Sink:
            def write(self, data):
                buf.extend(data)
                return len(data)
        sink = Sink()

        def settle(upto):
            nonlocal hashed
            if upto > hashed:
                with memoryview(buf) as view:
                    wt.digest.update(view[hashed:upto])
                hashed = upto

        def flush():
            nonlocal base, hashed, flushed
            settle(len(buf))
            stream.write(buf)
            progress.tick()
            wt.written += len(buf)
            base += len(buf)
            buf.clear()
            hashed = 0
            if base - flushed >= _Sink.FLUSH_EVERY:
                stream.fsync()             # as _Sink does
                flushed = base
            _fault_append('batch', wt.written, stream.flush)

        for block in blocks:
            at = len(buf)
            if block.is_tapemark:
                settle(at)
                wt.last_tm = (len(index), base + at, wt.digest.copy())
            prev = AWSTape._write_blocks(sink, [block], prev, self._compression)
            # Design 78: the record may be several segments (its headers
            # read back from what was just serialized).
            stored, segments, last = aws_format.record_layout(buf, at, len(buf))
            if block.is_tapemark:
                index.append(base + at, stored, aws_index.KIND_TM, 0)
            elif block.stored:
                # A file block's logical length may not be known (it would
                # expand it); 0 is "not yet", as the index has it.
                index.append(base + at, stored, aws_index.KIND_ZLIB,
                             0 if isinstance(block, aws_index.FileBlock) else block.length,
                             segments, last)
            else:
                index.append(base + at, stored, aws_index.KIND_DATA, stored, segments, last)
            if base + len(buf) - wt.snapshots[-1][1] >= wt.SNAPSHOT:
                settle(len(buf))
                wt.snapshots.append((len(index), base + len(buf), wt.digest.copy()))
            if len(buf) >= self.WT_CHUNK:
                flush()
        written = base + len(buf) - offset
        if buf:
            flush()
        with self._condition:
            self.fsyn['write_through_bytes'] += written
        return offset + written

    def _wt_rewind(self, wt, index, records):
        """A rewrite of record `records`, written and not committed: the
        destination, its index and its hash go back to just before it.  An
        append over the final tape mark going back to its start puts the
        tape mark back, so the file is never shorter than its committed
        image."""
        target = index.offsets[records]
        with fence.open_write(wt.path, 'r+b') as stream:
            if self._read_back and (target > wt.sure[0] or wt.owed is not None):
                # Below, the hash is taken again from the file: only from
                # bytes that the folder is known to hold.
                stream.fsync()
                self._wt_make_sure(wt)
            if wt.original and records == wt.start:
                stream.seek(target)
                stream.write(wt.original)
                stream.truncate(wt.committed_size)
            else:
                stream.truncate(target)
            if self._flush_writes and not self._read_back:
                stream.fsync()
            else:
                stream.flush()
        snapshot = max((s for s in wt.snapshots if s[0] <= records), key=lambda s: s[0])
        wt.snapshots = [s for s in wt.snapshots if s[0] <= snapshot[0]]
        digest = snapshot[2].copy()
        left = target - snapshot[1]
        if left:
            with reading.open_read(wt.path) as stream:
                stream.seek(snapshot[1])
                while left:
                    chunk = stream.read(min(left, 1 << 20))
                    if not chunk:
                        raise RecoveryRequired('RECOVERY REQUIRED: written image short')
                    digest.update(chunk)
                    left -= len(chunk)
        wt.digest = digest
        wt.end = target
        wt.flushed = min(wt.flushed, target)
        if target < wt.sure[0]:
            wt.sure = (target, digest.copy())
        if wt.last_tm is not None and wt.last_tm[0] >= records:
            wt.last_tm = None
        index.truncate(records)

    @staticmethod
    def _prev_before(index, records):
        """The previous length a record at `records` carries (AWS chain:
        design 78, the last segment of the record before it)."""
        if records == 0 or index.kinds[records - 1] == aws_index.KIND_TM:
            return 0
        return index.last(records - 1)

    @staticmethod
    def _wt_forget_reads(blocks):
        blocks._chunk_start, blocks._chunk, blocks._expanded = 0, b'', None

    def _wt_restore(self, wt):
        """An append's file back to its committed image (the final tape
        mark too); a candidate is left for the sweep of the next
        publication or mount."""
        if wt.kind == 'append':
            self._put_back(wt.path, wt.original_at, wt.original, wt.committed_size)

    @staticmethod
    def _put_back(path, at, original, size):
        """The image at its committed size, with the tape mark (original)
        that an append wrote over at `at`."""
        def write():
            with fence.open_write(path, 'r+b') as back:
                if original:
                    back.seek(at)
                    back.write(original)
                back.truncate(size)
                back.fsync()
        fence.under_lock(path, write)

    def _wt_abandon(self, volume, tape):
        """A failure while writing through: the file back to its committed
        image if that can be done (else the replacement checks the prefix,
        35.3 point 5); the volume goes RECOVERY with the exception."""
        wt = getattr(tape, 'write_through', None)
        tape.write_through = None
        if wt is None:
            return
        try:
            self._wt_restore(wt)
        except OSError:
            logging.warning('ETAPE write-through of %s left an unconfirmed tail', volume)

    def _wt_commit(self, owner, volume, tape, ledger):
        """The sync of a write-through: fsync what is written, its evidence
        from the running hash (nothing reread, but on a network folder what
        it has not shown yet: design 150), the ledger MOUNTED and, for a
        candidate, its publication.  The index is already the image's."""
        wt = tape.write_through
        blocks = tape.blocks
        try:
            fence.sync_file(wt.path)
            _fault_append('synced', wt.written)
            if os.stat(wt.path).st_size != wt.end:
                raise RecoveryRequired('RECOVERY REQUIRED: written image mismatch')
            self._wt_make_sure(wt)
        except BaseException:
            self._wt_abandon(volume, tape)
            raise
        actual = dict(name=wt.path.name, sha256=wt.digest.hexdigest(), size=wt.end,
                      records=len(blocks))
        record_evidence(wt.path, actual)
        ledger.append('MOUNTED', actual, owner)
        _fault_append('mounted', actual['size'])
        with self._committed(ledger):
            published = publish_committed(ledger)
        if wt.kind == 'candidate':
            tape.filepath = self.directory / published['name']
            blocks.path = tape.filepath
            self._wt_forget_reads(blocks)
        n = len(blocks)
        tape.write_through = None
        tape.committed_hash = wt.digest
        tape.committed_cut = (wt.last_tm[1], wt.last_tm[2]) if (
            wt.last_tm is not None and wt.last_tm[0] == n - 1) else None
        tape.persisted_blocks = n
        tape.persisted_prev_len = tape._last_prev_len()
        tape.persisted_size = wt.end
        tape.dirty_from = None
        with self._condition:
            self.fsyn[wt.kind] += 1
        return dict(ledger.latest['image'])

    def _write_candidate(self, volume, blocks, compression, needed=0):
        """Write blocks to a new candidate image of volume, fsynced, and
        return (path, evidence, digest).  P13 F1 (design 26): the candidate's
        evidence (the SHA-256 of the bytes written, their size and records:
        what image_evidence reads back) is taken in the same pass that
        writes them, not by a second walk over memory and a re-read.
        P21-4: digest is that running SHA-256, for a later append.
        needed: its bytes, as far as they are known, for the other copies of
        its disk to count (D279).  The file of one that fails goes."""
        name = f'.{volume}.{uuid.uuid4().hex}.etape-image.aws'
        path = self.directory / name
        digest = hashlib.sha256()
        sink = _Sink(None, digest)
        with room.reserved(self.directory, needed, lambda: sink.size, refuse=False):
            try:
                with fence.open_write(path, 'xb', own_name=True) as sink.stream:
                    cut = self._write_noting_cut(sink, blocks, 0, compression,
                                                 lambda: (sink.size, digest.copy()))
                    sink.stream.fsync()
                actual = dict(name=name, sha256=digest.hexdigest(), size=sink.size,
                              records=len(blocks))
                if os.stat(path).st_size != actual['size']:
                    raise RecoveryRequired('RECOVERY REQUIRED: candidate mismatch')
                self._confirm(path, 0, hashlib.sha256(), sink.size, digest)
            except BaseException as exc:
                self._drop(path)
                if room.is_full(exc):
                    raise room.NoRoom(sink.size) from exc
                raise
        record_evidence(path, actual)
        return path, actual, digest, cut

    def _append_image(self, volume, tape, ledger):
        """_append_once, again if its lock was lost: the image is back at its
        committed bytes after a try that failed."""
        return fence.under_lock(self.directory / ledger.latest['image']['name'],
                                lambda: self._append_once(volume, tape, ledger))

    def _append_once(self, volume, tape, ledger):
        """P21-4 (design 35.3): append to the published image only the
        blocks written since its commit, fsynced; (evidence, digest, offset,
        previous, cut): where the append started, the previous length its
        first record carries and the cut for the next new file; or None
        when the image cannot simply grow (nothing written then).
        The published file's first `size` bytes stay the committed image,
        but for D32 (design 57): a new file starts over the final tape mark
        (OPEN of LABEL=n+1 writes its HDR1 there), whose 6 bytes are then
        replaced; the digest is the one kept before them (committed_cut)."""
        committed = ledger.latest['image']
        base = tape.persisted_blocks
        cut = getattr(tape, 'committed_cut', None)
        over = (cut is not None and base > 0 and tape.dirty_from == base - 1
                and cut[0] == committed['size'] - aws_format.HEADER_SIZE)
        start = base - 1 if over else base
        if (committed['name'] != volume + '.aws' or getattr(tape, 'committed_hash', None) is None
                or committed['records'] != base or committed['size'] != tape.persisted_size
                or tape.dirty_from is None or tape.dirty_from < start
                or len(tape.blocks) <= start):
            return None
        path = self.directory / committed['name']
        if path.is_symlink() or os.stat(path).st_size != committed['size']:
            return None
        offset, previous = committed['size'], tape.persisted_prev_len
        digest, original = tape.committed_hash.copy(), b''
        if over:
            # Only the tape mark the cut was taken before: anything else
            # there is no append (the candidate, nothing written).
            try:
                with aws_index.open_for_reading(path) as stream:
                    stream.seek(cut[0])
                    original = stream.read(aws_format.HEADER_SIZE)
            except PermissionError:
                return None
            length, previous, flags = (aws_format.unpack_header(original)
                                       if len(original) == aws_format.HEADER_SIZE else (1, 0, 0))
            if length or not aws_format.is_tape_mark(flags):
                return None
            offset, digest = cut[0], cut[1].copy()
        stream = None
        for attempt in range(20):              # an indexer may hold it a moment
            try:
                stream = fence.open_write(path, 'r+b')
                break
            except PermissionError:
                time.sleep(0.05)
        if stream is None:
            return None                         # nothing written: the candidate
        before = digest.copy()
        sink = _Sink(stream, digest,
                     lambda size: _fault_append('partial', size, stream.flush))
        try:
            with stream:
                stream.seek(offset)
                noted = self._write_noting_cut(sink, tape.blocks[start:], previous,
                                               self._compression,
                                               lambda: (offset + sink.size, digest.copy()))
                stream.fsync()
            _fault_append('synced', sink.size)
            actual = dict(name=committed['name'], sha256=digest.hexdigest(),
                          size=offset + sink.size, records=len(tape.blocks))
            if os.stat(path).st_size != actual['size']:
                raise RecoveryRequired('RECOVERY REQUIRED: appended image mismatch')
            self._confirm(path, offset, before, actual['size'], digest)
        except BaseException:
            # The ledger still names the committed image (DIRTY): give the
            # file back its committed bytes and size if it can be done (the
            # final tape mark too); if not, the tail is unconfirmed and the
            # replacement checks the prefix.
            try:
                self._put_back(path, offset, original, committed['size'])
            except OSError:
                logging.warning('ETAPE append of %s left an unconfirmed tail', volume)
            raise
        record_evidence(path, actual)
        return actual, digest, offset, previous, noted

    def _sync(self, owner, volume, tape, ledger):
        self._validate_vol1(tape, volume)
        if ledger.latest['state'] == 'DIRTY' and self._write_through:
            # S1 (design 62): what waited for the committed hash goes now.
            self._settle_hash(tape)
            self._wt_write(volume, tape, ledger)
            if getattr(tape, 'write_through', None) is not None:
                return self._wt_commit(owner, volume, tape, ledger)
        if ledger.latest['state'] == 'DIRTY':
            self._settle_hash(tape)
            appended = self._append_image(volume, tape, ledger) if self._sync_append else None
            if appended is not None:
                actual, digest, offset, previous, cut = appended
                ledger.append('MOUNTED', actual, owner)
                _fault_append('mounted', actual['size'])
            else:
                _, actual, digest, cut = self._write_candidate(
                    volume, tape.blocks, self._compression,
                    self._size_of(tape.blocks, raw=not self._compression.active))
                ledger.append('MOUNTED', actual, owner)
            with self._committed(ledger):
                published = publish_committed(ledger)
                if isinstance(tape.blocks, aws_index.IndexedBlocks):
                    # D5: once the ledger has it, index what the sync put in
                    # the file and drop the tail; any other failure here is the
                    # volume's (RECOVERY by _operate): the image is on disk.
                    if appended is not None:
                        tape.blocks.commit_append(offset, previous)
                    else:
                        tape.filepath = self.directory / published['name']
                        tape.open_indexed(published, announce=False)
            # P21-4: what is committed now, for the next append (D32: and
            # the cut before its final tape mark, for the next new file).
            tape.committed_hash = digest
            tape.committed_cut = cut
            tape.persisted_blocks = len(tape.blocks)
            tape.persisted_prev_len = tape._last_prev_len()
            tape.persisted_size = actual['size']
            tape.dirty_from = None
        else:
            started = time.perf_counter()
            actual = image_evidence(self.directory, volume, ledger.latest['image']['name'])
            if actual != ledger.latest['image']:
                raise RecoveryRequired('RECOVERY REQUIRED: image changed')
            checked = time.perf_counter()
            publish_committed(ledger)
            done = time.perf_counter()
            if done - started >= 1.0:
                logging.warning('ETAPE durable sync volume=%s seconds=%.2f evidence=%.2f publish=%.2f',
                                volume, done - started, checked - started, done - checked)
        return dict(ledger.latest['image'])

    def fsync(self, owner, volume):
        return self._operate(owner, volume, lambda tape, ledger: self._sync(owner, volume, tape, ledger))

    def unmount(self, owner, volume):
        """The bytes of its image at the end."""
        with self._call():
            mounted = self._mounted.get(volume)

            def persist():
                _, tape, ledger = self._mounted[volume]
                before = ledger.latest
                try:
                    evidence = self._sync(owner, volume, tape, ledger)
                    ledger.append('CLEAN', evidence)
                except BaseException as exc:
                    # D131: a mount with nothing uncommitted that could not
                    # read its image is left MOUNTED (the session's end
                    # verifies it).
                    if self._request_failure(exc, ledger, before, False):
                        tape.request_failed = True
                    else:
                        self._record_failure(owner, ledger)
                    raise
                # 39.6: the index of the final image, with the logical
                # lengths learned (a cache: a failure is only logged).
                self._keep_digest(volume, tape, evidence)
                self._cancel_hash(tape)
                self._keep_index(volume, tape, evidence)
                # Drop buffers before publishing the device/volume as free.
                with self._condition:
                    self._mounted.pop(volume)
                return True
            self.catalog.detach(owner, volume, persist)
            self._used(volume)
            return None if mounted is None else mounted[2].latest['image']['size']

    def image_size(self, volume):
        """The bytes of the image of a mounted volume in its last record; None
        when it is not mounted.  Only memory is looked at."""
        mounted = self._mounted.get(volume)
        return None if mounted is None else mounted[2].latest['image']['size']

    @staticmethod
    def _same_blocks(left, right):
        """Every logical block equal, in order: tape marks and data bytes."""
        if len(left) != len(right):
            return False
        for a, b in zip(left, right):
            if a.is_tapemark != b.is_tapemark:
                return False
            if not a.is_tapemark and bytes(a.data) != bytes(b.data):
                return False
        return True

    def convert(self, volume, compression, expand=False, apply=False, device=None):
        """P16 block 3 (design 29.4.5): store a CLEAN volume's blocks again,
        with compression for the blocks stored as they are (compress), or
        every block as it is (expand), without changing one logical block.
        For a server that is stopped: this store holds the folder lock.

        Without apply nothing is written: the plan with the exact size of
        the new image.  With apply the candidate is written the way a sync
        writes it, fsynced and verified (loaded again: every block equal,
        its digest the evidence) before the ledger changes, so a refusal
        (ConversionRefused) leaves the image and the ledger as they were.
        The commit is the server's own under one owner: MOUNTED, DIRTY,
        MOUNTED with the candidate, publication as VOLSER.aws, CLEAN; a
        failure there is the server's (RECOVERY, the volume retained).
        The owner of that commit is `device`, by default the lowest unit of
        the library policy (design 51: the configured units)."""
        if not isinstance(compression, Compression):
            raise ValueError('Invalid compression policy')
        if not expand and not compression.active:
            raise ValueError('Compressing needs an active compression')
        with self._call():
            self._policy.require_volume(volume)
            try:
                ledger = Ledger(self.directory, volume)
            except RecoveryRequired as exc:
                raise ConversionRefused(str(exc)) from exc
            if ledger.latest is None:
                raise ConversionRefused('no ledger (never mounted by this server)')
            state = ledger.latest['state']
            if state != 'CLEAN':
                raise ConversionRefused(f'ledger state {state}')
            committed = ledger.latest['image']
            if committed['name'] != volume + '.aws':
                raise ConversionRefused('publication pending (mount it once in the server)')
            if cloudstate.in_cloud(self.directory, volume, ledger) is not None:
                raise ConversionRefused(cloudstate.recall_text(volume))
            try:
                evidence = image_evidence(self.directory, volume, committed['name'])
            except (RecoveryRequired, OSError) as exc:
                raise ConversionRefused(f'image unreadable: {exc}') from exc
            if evidence != committed:
                raise ConversionRefused('image differs from its ledger')
            tape = AWSTape(volume, self.directory / committed['name'])
            if not tape.load() or self._digest(tape) != committed['sha256']:
                raise ConversionRefused('image does not load as its ledger says')
            try:
                self._validate_vol1(tape, volume)
            except RecoveryRequired as exc:
                raise ConversionRefused(str(exc)) from exc
            # The new decisions on copies: the loaded tape stays the original.
            blocks = [TapeBlock(is_tapemark=True) if b.is_tapemark else
                      TapeBlock(data=None, stored=b.stored, length=b.length)
                      if b.stored and not expand else
                      TapeBlock(data=b.data, stored=b'' if expand else b.stored)
                      for b in tape.blocks]
            plan = dict(volume=volume, state=state, records=len(blocks),
                        logical=sum(b.length for b in blocks if not b.is_tapemark),
                        disk=committed['size'])
            if not apply:
                class Count:
                    size = 0
                    def write(self, data):
                        Count.size += len(data)
                        return len(data)
                AWSTape._write_blocks(Count(), blocks, 0, compression)
                return dict(plan, after=Count.size, outcome='would convert'
                            if Count.size != committed['size'] or expand and any(
                                b.stored for b in tape.blocks) else 'unchanged')
            session = self.catalog.open_session(min(self._policy.devices) if device is None else device)
            try:
                owner = self.catalog.mount(session, 1, volume, 'W')
                try:
                    path, actual, _, _ = self._write_candidate(volume, blocks, compression)
                    check = AWSTape(volume, path)
                    if (not check.load() or not self._same_blocks(tape.blocks, check.blocks)
                            or self._digest(check) != actual['sha256']):
                        fence.remove(path)
                        raise ConversionRefused('candidate failed verification')
                except (ConversionRefused, RecoveryRequired, OSError) as exc:
                    # Nothing committed: the volume is free as it was.
                    self.catalog.detach(owner, volume, lambda: True)
                    if isinstance(exc, ConversionRefused):
                        raise
                    raise ConversionRefused(f'candidate not written: {exc}') from exc
                if actual['sha256'] == committed['sha256']:
                    fence.remove(path)
                    self.catalog.detach(owner, volume, lambda: True)
                    return dict(plan, after=committed['size'], outcome='unchanged')
                try:
                    ledger.append('MOUNTED', committed, owner)
                    # Nothing committed is written over: a conversion cut
                    # here goes back to it (per_drive_rollback).
                    per_drive_writepoint.record(self.directory, volume, owner)
                    ledger.append('DIRTY', committed, owner)
                    ledger.append('MOUNTED', actual, owner)
                    published = publish_committed(ledger)
                    ledger.append('CLEAN', published)
                except BaseException:
                    # The server's semantics: RECOVERY, the volume retained.
                    self._record_failure(owner, ledger)
                    raise
                with suppress(OSError):
                    per_drive_writepoint.forget(self.directory, volume)
                self.catalog.detach(owner, volume, lambda: True)
                return dict(plan, after=published['size'], outcome='converted')
            finally:
                self.catalog.disconnect(session)

    def disconnect(self, session):
        with self._call():
            ended = []

            def retire_clean(owner, volume):
                mounted = self._mounted.get(volume)
                if mounted is None:
                    return False
                _, tape, ledger = mounted
                if ledger.failed and ledger.latest['state'] == 'MOUNTED':
                    # D206: a record could not be written, with nothing
                    # uncommitted before it: what reached the disk says how
                    # the volume is (_verify_unread; a DIRTY stays retained).
                    self._unread[volume] = tape.write_first is not None
                    self._release_buffer(volume)
                    return False
                if ledger.latest['state'] != 'MOUNTED':
                    # Retained (DIRTY or RECOVERY): the catalog keeps it,
                    # the buffer goes (P19D: cut mid-write, slot leaked).
                    self._release_buffer(volume)
                    return False
                if (tape.request_failed and tape.write_first is not None
                        and shared_identity(self.directory)):
                    # D206: its folder stopped under a request, and this
                    # session wrote: the file server may have restarted and
                    # lost an end that it had (R14).  The image is read whole,
                    # by the monitor or the next mount: this unit would wait.
                    self._unread[volume] = True
                    logging.warning('ETAPE %s left MOUNTED: its folder failed during its session; '
                                    'it is read before it is free', volume)
                    self._release_buffer(volume)
                    return False
                try:
                    actual = image_evidence(self.directory, volume, ledger.latest['image']['name'])
                    # D5: an indexed tape is its file; its index must be
                    # exactly that image (the evidence read it).
                    same = (tape.blocks.matches(actual)
                            if isinstance(tape.blocks, aws_index.IndexedBlocks)
                            else self._digest(tape) == actual['sha256'])
                    if actual != ledger.latest['image'] or not same:
                        raise RecoveryRequired('RECOVERY REQUIRED: disconnect image mismatch')
                    ledger.append('CLEAN', actual)
                    self._keep_digest(volume, tape, actual)
                    self._cancel_hash(tape)
                    self._keep_index(volume, tape, actual)
                    with self._condition:
                        self._mounted.pop(volume)
                    ended.append(volume)
                    return True
                except Exception as exc:
                    if (isinstance(exc, OSError) and not isinstance(exc, fence.Fenced)
                            and ledger.latest['state'] == 'MOUNTED'):
                        # D131 (#405): the image could not be read now, or its
                        # CLEAN not written; the ledger stays MOUNTED (nothing
                        # uncommitted) and the catalog retains the volume in
                        # this process.  D206: until its next mount or the
                        # monitor's next pass can (_verify_unread).
                        self._unread[volume] = tape.write_first is not None
                        logging.warning('ETAPE %s left MOUNTED: its folder failed at the end '
                                        'of its session (%s); it is tried again', volume, exc)
                    else:
                        self._record_failure(owner, ledger)
                    self._release_buffer(volume)
                    return False
            self.catalog.disconnect(session, retire_clean)
            for volume in ended:
                self._used(volume)

    def close(self):
        # Close admission, drain all accepted local calls, then release OS lock.
        with self._condition:
            self._closing = True
            while self._active:
                self._condition.wait()
            if self.folder_lock is not None:
                self.folder_lock.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
