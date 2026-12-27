"""The store of one library: its AWS tape images, their ledgers and the
mounts of its units (PerDriveStore).  It starts no listener."""
from collections import OrderedDict
from contextlib import contextmanager, suppress
import dataclasses
import hashlib
import itertools
import logging
import os
from pathlib import Path
import threading
import time
import uuid

import aws_format
import aws_index
import per_drive_fence as fence
import per_drive_lab
import per_drive_writepoint
from etape_server import AWSTape, TapeBlock
from per_drive_durability import Ledger, RecoveryRequired, image_evidence, record_evidence
from per_drive_layout import ledger_path, state_path
from per_drive_publication import publish_committed
from per_drive_ownership import (FolderLock, OwnershipCatalog, OwnershipError, UntouchedError,
                                 unit_key)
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
    final tape mark an append over it replaced (put back on a failure)."""
    __slots__ = ('kind', 'path', 'start', 'end', 'digest', 'snapshots', 'last_tm',
                 'original', 'original_at', 'committed_size', 'written')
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
                 write_pipeline=0, indexed=True, write_through=False, lock=True):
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
        self.fsyn = {'append': 0, 'candidate': 0, 'write_through_bytes': 0}
        self.directory = Path(directory).resolve(strict=True)
        # Design 103 (S3, HA2_DESIGN 1.5): with "ha" no FolderLock (lock
        # False): the lease keeps the other nodes out, the node's
        # server.lock the other servers of this node.
        self._folder_lock = FolderLock(self.directory).acquire() if lock else None
        self.catalog = OwnershipCatalog()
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
        under its one catalog lock: atomic across the systems)."""
        with self._call():
            if self.standalone is None or device not in self._policy.devices:
                return SCRA_NOT_STANDALONE, None
            return self.standalone.reserve(unit_key(system, device))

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

    def mount(self, session, mount, volume, mode='R'):
        with self._call():
            self._policy.require_volume(volume)
            owner = self.catalog.mount(session, mount, volume, mode)
            stage = {'mounted': False}      # D131: the MOUNTED record was asked for

            def initialize():
                with self._condition:
                    if volume in self._mounted:
                        return
                    if len(self._mounted) >= self.MOUNT_SLOTS:
                        # D2: refused before any disk I/O; nothing to recover.
                        raise UntouchedError('Mount buffer capacity exhausted')
                    # Reserve buffer capacity before any disk I/O.
                    self._mounted[volume] = None
                try:
                    ledger = Ledger(self.directory, volume)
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
                        except aws_index.LoadRefused:
                            raise RecoveryRequired('RECOVERY REQUIRED: AWS load failed')
                        if walked:
                            self._keep_index(volume, tape, evidence)
                        digest = cut = None
                    else:
                        if not tape.load():
                            raise RecoveryRequired('RECOVERY REQUIRED: AWS load failed')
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
                    tape.write_marked = tape.write_tried = False
                    stage['mounted'] = True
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
                except BaseException as exc:
                    # P19D (10-10): a mount that fails keeps no reservation;
                    # the catalog retains the volume, nothing uses the slot.
                    self._release_buffer(volume)
                    if (isinstance(exc, OSError) and not isinstance(exc, fence.Fenced)
                            and not stage['mounted']):
                        # D131 (#405): the image or the ledger could not be
                        # read (EMFILE, a file held a moment): the volume is
                        # as a crash at that point would leave it, which its
                        # next mount (recover, publish_committed) takes; the
                        # mount fails, the volume is not retained.
                        exc.volume_untouched = True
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
                try:
                    self.catalog.detach(owner, volume, lambda: True)
                except Exception:
                    pass
                raise
            return owner

    def retains(self, volume):
        """32d-1 (11-10): this server refuses volume (RECOVERY REQUIRED):
        the catalog holds it recovery_required, or its ledger is not CLEAN
        (DIRTY, RECOVERY) or cannot be read.  A volume never mounted (no
        ledger) and one mounted now are not retained."""
        entry = self.catalog.snapshot().get(volume)
        if entry is not None:
            return entry['recovery_required']
        if not ledger_path(self.directory, volume).exists():
            return False
        try:
            latest = Ledger(self.directory, volume).latest
        except Exception:                 # unreadable: refused at its mount
            return True
        return latest is not None and latest['state'] != 'CLEAN'

    def mounted(self, volume):
        """D98 (#360): a live session has volume mounted now (any mode; a
        session that is gone leaves it retained, which retains() says)."""
        return self.catalog.holder(volume) is not None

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
            data = self._index_path(volume).read_bytes()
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
                    if not self._request_failure(exc, tape, ledger, before, reads):
                        self._record_failure(owner, ledger)
                    raise
            return self.catalog.operate(owner, volume, run)

    @staticmethod
    def _request_failure(exc, tape, ledger, before, reads):
        """D131 (#405, review REV6-1118 P1-2): the failure is the request's,
        not the volume's: an OSError (the image could not be read: EMFILE,
        a file another program holds, EIO of a share) of an action that only
        reads, or of any action of a read-only mount whose ledger is
        MOUNTED, with the ledger untouched by it.  The ledger stays as it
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
        if reads:
            return True
        return getattr(tape, 'mode', None) == 'R' and before['state'] == 'MOUNTED'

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
        blocks = tape.blocks
        if isinstance(blocks, aws_index.IndexedBlocks):
            size, tail = blocks.index.end(blocks.persisted), blocks.tail
        else:
            size, tail = 0, blocks
        for block in tail:
            if block.is_tapemark:
                size += aws_format.HEADER_SIZE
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
            self._note_write(volume, tape, ledger, owner, base)
            if ledger.latest['state'] != 'DIRTY':
                ledger.append('DIRTY', ledger.latest['image'], owner)
            if not tape.write_entries_at(entries):
                raise RecoveryRequired('RECOVERY REQUIRED: absolute batch rejected')
            if self._write_through:
                self._wt_write(volume, tape, ledger)
            return True
        return self._operate(owner, volume, mutate)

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

    def _wt_write(self, volume, tape, ledger):
        """Put the tail of a mounted tape in its write-through destination:
        the end of VOLSER.aws for an append, else a candidate image.  The
        tail waits in memory (as before design 62) only while the mount's
        PrefixHasher is still computing the committed image's hash."""
        blocks = tape.blocks
        if not isinstance(blocks, aws_index.IndexedBlocks) or not blocks.tail:
            return
        wt = getattr(tape, 'write_through', None)
        try:
            if wt is None:
                wt = self._wt_open(volume, tape, ledger)
                if wt is None:
                    return
                tape.write_through = wt
            if blocks.persisted < wt.start:
                # A rewrite under what is not committed (DISP=MOD before
                # the end, a backspace into the committed records): the
                # file goes back to its committed image, the rest to a
                # candidate.
                self._wt_restore(wt)
                wt = tape.write_through = self._wt_candidate(volume, tape, blocks.persisted)
            elif blocks.persisted < len(blocks.index):
                self._wt_rewind(wt, blocks.index, blocks.persisted)
            prev = self._prev_before(blocks.index, blocks.persisted)
            with fence.open_write(wt.path, 'r+b') as stream:
                stream.seek(wt.end)
                wt.end = self._wt_serialize(stream, wt, blocks.index, blocks.tail, wt.end, prev)
                stream.flush()
            blocks.persisted = len(blocks.index)
            blocks.tail = []
            self._wt_forget_reads(blocks)
        except BaseException:
            self._wt_abandon(volume, tape)
            raise

    def _wt_open(self, volume, tape, ledger):
        """The destination of the first write since the commit, or None
        while the committed image's hash is not ready yet."""
        hasher = getattr(tape, 'committed_hash', None)
        if isinstance(hasher, aws_index.PrefixHasher):
            if hasher.alive():
                return None
            self._settle_hash(tape)
        blocks = tape.blocks
        at = blocks.persisted                  # the first record written
        committed = ledger.latest['image']
        base = tape.persisted_blocks
        path = self.directory / committed['name']
        digest = getattr(tape, 'committed_hash', None)
        cut = getattr(tape, 'committed_cut', None)
        appendable = (committed['name'] == volume + '.aws' and digest is not None
                      and committed['records'] == base == len(blocks.index)
                      and committed['size'] == tape.persisted_size
                      and not path.is_symlink() and os.stat(path).st_size == committed['size'])
        if appendable and at == base:
            return _WriteThrough('append', path, base, committed['size'], digest.copy(),
                                 committed_size=committed['size'])
        if (appendable and base > 0 and at == base - 1 and cut is not None
                and cut[0] == committed['size'] - aws_format.HEADER_SIZE
                and blocks.index.kinds[base - 1] == aws_index.KIND_TM):
            # D32 (design 57): a new file over the final tape mark; only if
            # those 6 bytes are that tape mark (else the candidate).
            with path.open('rb') as stream:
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
                    return wt
        return self._wt_candidate(volume, tape, at)

    def _wt_candidate(self, volume, tape, upto):
        """A candidate image holding records [0, upto) of the tape, written
        the way a sync writes them (the same compression decisions), and
        the tape's index made the candidate's.  For the first file of a
        scratch upto is 1: the VOL1."""
        blocks = tape.blocks
        self._wt_forget_reads(blocks)          # what the append wrote is gone
        path = self.directory / f'.{volume}.{uuid.uuid4().hex}.etape-image.aws'
        wt = _WriteThrough('candidate', path, 0, 0, hashlib.sha256())
        index = aws_index.Index()
        with fence.open_write(path, 'xb') as stream:
            wt.end = self._wt_serialize(stream, wt, index, (blocks[k] for k in range(upto)), 0, 0)
            stream.flush()
        blocks.index = index
        blocks.path = path
        blocks.persisted = upto
        self._wt_forget_reads(blocks)
        return wt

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
            nonlocal base, hashed
            settle(len(buf))
            stream.write(buf)
            wt.written += len(buf)
            base += len(buf)
            buf.clear()
            hashed = 0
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
            if wt.original and records == wt.start:
                stream.seek(target)
                stream.write(wt.original)
                stream.truncate(wt.committed_size)
            else:
                stream.truncate(target)
        snapshot = max((s for s in wt.snapshots if s[0] <= records), key=lambda s: s[0])
        wt.snapshots = [s for s in wt.snapshots if s[0] <= snapshot[0]]
        digest = snapshot[2].copy()
        left = target - snapshot[1]
        if left:
            with wt.path.open('rb') as stream:
                stream.seek(snapshot[1])
                while left:
                    chunk = stream.read(min(left, 1 << 20))
                    if not chunk:
                        raise RecoveryRequired('RECOVERY REQUIRED: written image short')
                    digest.update(chunk)
                    left -= len(chunk)
        wt.digest = digest
        wt.end = target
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
        if wt.kind != 'append':
            return
        with fence.open_write(wt.path, 'r+b') as back:
            if wt.original:
                back.seek(wt.original_at)
                back.write(wt.original)
            back.truncate(wt.committed_size)
            back.fsync()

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
        from the running hash (nothing reread), the ledger MOUNTED and, for a
        candidate, its publication.  The index is already the image's."""
        wt = tape.write_through
        blocks = tape.blocks
        try:
            with fence.open_write(wt.path, 'r+b') as stream:
                stream.fsync()
            _fault_append('synced', wt.written)
            if os.stat(wt.path).st_size != wt.end:
                raise RecoveryRequired('RECOVERY REQUIRED: written image mismatch')
        except BaseException:
            self._wt_abandon(volume, tape)
            raise
        actual = dict(name=wt.path.name, sha256=wt.digest.hexdigest(), size=wt.end,
                      records=len(blocks))
        record_evidence(wt.path, actual)
        ledger.append('MOUNTED', actual, owner)
        _fault_append('mounted', actual['size'])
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

    def _write_candidate(self, volume, blocks, compression):
        """Write blocks to a new candidate image of volume, fsynced, and
        return (path, evidence, digest).  P13 F1 (design 26): the candidate's
        evidence (the SHA-256 of the bytes written, their size and records:
        what image_evidence reads back) is taken in the same pass that
        writes them, not by a second walk over memory and a re-read.
        P21-4: digest is that running SHA-256, for a later append."""
        name = f'.{volume}.{uuid.uuid4().hex}.etape-image.aws'
        path = self.directory / name
        digest = hashlib.sha256()
        written = [0]
        with fence.open_write(path, 'xb') as stream:
            class Tee:
                def write(self, data):
                    stream.write(data)
                    digest.update(data)
                    written[0] += len(data)
                    return len(data)
            cut = self._write_noting_cut(Tee(), blocks, 0, compression,
                                         lambda: (written[0], digest.copy()))
            stream.fsync()
        actual = dict(name=name, sha256=digest.hexdigest(), size=written[0],
                      records=len(blocks))
        if os.stat(path).st_size != actual['size']:
            raise RecoveryRequired('RECOVERY REQUIRED: candidate mismatch')
        record_evidence(path, actual)
        return path, actual, digest, cut

    def _append_image(self, volume, tape, ledger):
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
        stream = None
        for attempt in range(20):              # an indexer may hold it a moment
            try:
                stream = fence.open_write(path, 'r+b')
                break
            except PermissionError:
                time.sleep(0.05)
        if stream is None:
            return None                         # nothing written: the candidate
        offset, previous = committed['size'], tape.persisted_prev_len
        digest, original = tape.committed_hash.copy(), b''
        if over:
            # Only the tape mark the cut was taken before: anything else
            # there is no append (the candidate, nothing written).
            try:
                stream.seek(cut[0])
                original = stream.read(aws_format.HEADER_SIZE)
            except BaseException:
                stream.close()
                raise
            length, previous, flags = (aws_format.unpack_header(original)
                                       if len(original) == aws_format.HEADER_SIZE else (1, 0, 0))
            if length or not aws_format.is_tape_mark(flags):
                stream.close()
                return None
            offset, digest = cut[0], cut[1].copy()
        written = [0]
        try:
            with stream:
                stream.seek(offset)
                class Tee:
                    def write(self, data):
                        stream.write(data)
                        digest.update(data)
                        written[0] += len(data)
                        _fault_append('partial', written[0], stream.flush)
                        return len(data)
                noted = self._write_noting_cut(Tee(), tape.blocks[start:], previous,
                                               self._compression,
                                               lambda: (offset + written[0], digest.copy()))
                stream.fsync()
            _fault_append('synced', written[0])
            actual = dict(name=committed['name'], sha256=digest.hexdigest(),
                          size=offset + written[0], records=len(tape.blocks))
            if os.stat(path).st_size != actual['size']:
                raise RecoveryRequired('RECOVERY REQUIRED: appended image mismatch')
        except BaseException:
            # The ledger still names the committed image (DIRTY): give the
            # file back its committed bytes and size if it can be done (the
            # final tape mark too); if not, the tail is unconfirmed and the
            # replacement checks the prefix.
            try:
                with fence.open_write(path, 'r+b') as back:
                    if original:
                        back.seek(offset)
                        back.write(original)
                    back.truncate(committed['size'])
                    back.fsync()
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
                _, actual, digest, cut = self._write_candidate(volume, tape.blocks, self._compression)
                ledger.append('MOUNTED', actual, owner)
            published = publish_committed(ledger)
            if isinstance(tape.blocks, aws_index.IndexedBlocks):
                # D5: once the ledger has it, index what the sync put in the
                # file and drop the tail; a failure here is the volume's
                # (RECOVERY by _operate): the committed image is on disk.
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
        with self._call():
            def persist():
                _, tape, ledger = self._mounted[volume]
                before = ledger.latest
                try:
                    evidence = self._sync(owner, volume, tape, ledger)
                    ledger.append('CLEAN', evidence)
                except BaseException as exc:
                    # D131: a read-only mount that could not read its image
                    # is left MOUNTED (the session's end verifies it).
                    if not self._request_failure(exc, tape, ledger, before, False):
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
                except (ConversionRefused, OSError) as exc:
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
            def retire_clean(owner, volume):
                mounted = self._mounted.get(volume)
                if mounted is None:
                    return False
                _, tape, ledger = mounted
                if ledger.failed or ledger.latest['state'] != 'MOUNTED':
                    # Retained (DIRTY or RECOVERY): the catalog keeps it,
                    # the buffer goes (P19D: cut mid-write, slot leaked).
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
                    return True
                except Exception as exc:
                    if (isinstance(exc, OSError) and not isinstance(exc, fence.Fenced)
                            and not ledger.failed and ledger.latest['state'] == 'MOUNTED'):
                        # D131 (#405): the image could not be read now; the
                        # ledger stays MOUNTED (nothing uncommitted), the
                        # catalog retains the volume in this process, and the
                        # operator's release or the next start verifies it.
                        logging.warning('ETAPE %s left MOUNTED: its image could not be read at '
                                        'the end of its session (%s)', volume, exc)
                    else:
                        self._record_failure(owner, ledger)
                    self._release_buffer(volume)
                    return False
            self.catalog.disconnect(session, retire_clean)

    def close(self):
        # Close admission, drain all accepted local calls, then release OS lock.
        with self._condition:
            self._closing = True
            while self._active:
                self._condition.wait()
            if self._folder_lock is not None:
                self._folder_lock.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
