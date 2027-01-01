"""Append-only volume ledger and validated AWS evidence for staged M1."""
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import struct
import threading
import time

import aws_format
import per_drive_fence as fence
import per_drive_progress as progress
import per_drive_rawio as rawio
import per_drive_reading as reading
from per_drive_protocol import CONTROL_DEVICE
from per_drive_reading import absent, gone, present  # noqa: F401 (its importers')


class RecoveryRequired(RuntimeError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')


def validate_volume(volume):
    if not isinstance(volume, str) or not re.fullmatch(r'[A-Z0-9]{6}', volume):
        raise ValueError('Invalid volume')


# T82: FSYN/UMNT of a read-only 257 MB tape parsed and hashed the same
# unchanged image about four times each; four concurrent closes exceeded the
# manager's 10 s no-progress deadline.  Verified evidence is reused only
# while the file identity (size, mtime, ctime, inode, device) is unchanged.
# ETAPE writes new files and os.replace()s them, so its own writes miss.
_EVIDENCE_CACHE = {}
_EVIDENCE_LOCK = threading.Lock()
# D5 phase 2 (design 39.6): the startup computes every volume's evidence;
# with 256 entries almost every mount read its image again.  ~700 bytes
# an entry: the inventory (5,438 volumes) fits with room.
# S5 (review of 23-10): 16,384 is only the floor.  The cap was global and
# fixed: once the libraries' volumes passed it, H3's load stopped and the
# libraries loaded last read every image again, without a word.  The server
# now sizes it by the configured inventory before loading them.
_EVIDENCE_FLOOR = 16384
_EVIDENCE_MAX = _EVIDENCE_FLOOR


def size_evidence_cache(volumes):
    """S5: room for every configured volume twice (its published image and
    the candidate that replaces it), never under the floor; it only grows (a
    live add of volumes raises it, nothing lowers it).  Returns the cap."""
    global _EVIDENCE_MAX
    with _EVIDENCE_LOCK:
        _EVIDENCE_MAX = max(_EVIDENCE_MAX, _EVIDENCE_FLOOR, 2 * int(volumes))
        return _EVIDENCE_MAX


# Design 103 phase 2, step S3 (HA2_DESIGN 4.2): with "ha" the identity is
# what another node sees of the same file too: size, mtime and the file id,
# without the device and the ctime (a second node may see another st_dev);
# the tuple keeps its five places (ctime and device 0), so the kept file and
# its readers do not change.  An identity with no file id (st_ino 0) is not
# kept: size and time alone never stand for the evidence.
_HA_IDENTITY = False


def set_ha_identity(on):
    """S3: the server with "ha" sets it before it loads the kept evidence."""
    global _HA_IDENTITY
    _HA_IDENTITY = bool(on)


def ha_identity():
    return _HA_IDENTITY


# Design 145.4: the same identity for the files of a folder on network
# storage, whose device number changes with every mount and whose ctime is
# the other machine's: without it, a remount had every image read again.
_NETWORK_FOLDERS = frozenset()


def set_network_folder(directory, on=True):
    """The server says it before it loads that library's kept evidence."""
    global _NETWORK_FOLDERS
    folder = {os.path.abspath(directory)}
    with _EVIDENCE_LOCK:
        _NETWORK_FOLDERS = _NETWORK_FOLDERS | folder if on else _NETWORK_FOLDERS - folder


def shared_identity(directory):
    """Whether the files of this folder have the identity without a device
    and a ctime ("ha", or network storage)."""
    return _HA_IDENTITY or bool(_NETWORK_FOLDERS
                                and os.path.abspath(directory) in _NETWORK_FOLDERS)


def _file_identity(path):
    st = os.stat(path)
    if shared_identity(os.path.dirname(os.path.abspath(path))):
        return (st.st_size, st.st_mtime_ns, 0, st.st_ino, 0)
    return (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino, st.st_dev)


def keepable(identity):
    """False for an identity the cache must not keep: a shared one (no ctime
    and no device: S3 and design 145.4) with no file id."""
    return bool(identity[3]) or bool(identity[2] or identity[4])


def forget_evidence(directory, names):
    """Drop the cached evidence of these files of `directory` (S3, the
    invariant 7 of HA103: a MOUNTED volume is read whole at the start)."""
    base = os.path.abspath(directory)
    with _EVIDENCE_LOCK:
        for name in names:
            _EVIDENCE_CACHE.pop(os.path.join(base, name), None)


def record_evidence(path, evidence):
    """P13 F1 (design 26): evidence ETAPE computed while writing the file
itself, in the same pass (the bytes, their SHA-256, size and records), is
kept for the file's current identity, so the publication that follows
does not read the image back.  A later change of the file is a miss."""
    identity = _file_identity(path)
    if not keepable(identity):
        return
    with _EVIDENCE_LOCK:
        if len(_EVIDENCE_CACHE) >= _EVIDENCE_MAX:
            _EVIDENCE_CACHE.pop(next(iter(_EVIDENCE_CACHE)))
        _EVIDENCE_CACHE[os.path.abspath(path)] = (identity, dict(evidence))


def confirm_written(path, evidence, folder, each=None):
    """Design 150: whether the library's folder, or one inside it, holds a
    whole file just written and flushed there.  On network storage it is
    read from it, past this system's cache; elsewhere, or where there is no
    such read, the flush said so.  each() is called for every chunk (it may
    raise)."""
    if not shared_identity(folder):
        return True
    digest = hashlib.sha256()
    try:
        for chunk in rawio.read_back(path, 0, evidence['size'] + 1, each):
            digest.update(chunk)
            progress.tick()
            if each is not None:
                each()
    except rawio.UnbufferedIOError:
        return True
    return digest.hexdigest() == evidence['sha256']


def carry_evidence(identity, path, evidence):
    """Reuse verified evidence for a file that os.replace() only renamed.

Plan 8.1: the verified candidate becomes VOLSER.aws by rename.  It is the
same file when size, mtime, inode and device are unchanged (a rename may
change ctime).  Returns False, so the caller re-reads, when that cannot be
shown (for example a file system without file ids)."""
    after = _file_identity(path)
    if not after[3] or (after[0], after[1], after[3], after[4]) != (
            identity[0], identity[1], identity[3], identity[4]):
        return False
    with _EVIDENCE_LOCK:
        if len(_EVIDENCE_CACHE) >= _EVIDENCE_MAX:
            _EVIDENCE_CACHE.pop(next(iter(_EVIDENCE_CACHE)))
        _EVIDENCE_CACHE[os.path.abspath(path)] = (after, dict(evidence))
    return True


# os.replace on Windows fails with PermissionError (WinError 5 or 32) while
# another process (an indexer, an antivirus) holds either file a moment.
# PH4BIG9 (30-09) lost a publication that a replay on a copy completed.
REPLACE_ATTEMPTS = 20
REPLACE_DELAY = 0.05


def replace_file(source, target, attempts=None, delay=None, sleep=None):
    """os.replace, retried a bounded number of times on PermissionError only.
    HA2 (design 103 phase 2): the only rename, under the write permit
    (per_drive_fence.replace); attempts=1 is a single try."""
    return _patiently(lambda: fence.replace(source, target), attempts, delay, sleep)


def remove_file(path):
    """A file less, tried as often as a rename: someone (an antivirus) may
    have it open for a moment."""
    _patiently(lambda: fence.remove(path, missing_ok=True))


def _patiently(call, attempts=None, delay=None, sleep=None):
    attempts = REPLACE_ATTEMPTS if attempts is None else attempts
    delay = REPLACE_DELAY if delay is None else delay
    if sleep is None:
        import time
        sleep = time.sleep
    for attempt in range(1, attempts + 1):
        try:
            call()
            return attempt
        except PermissionError:
            if attempt == attempts:
                raise
            sleep(delay)


def sync_directory(directory):
    """Make a rename durable on POSIX; NTFS journals it with the file."""
    if os.name == 'nt':
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def leftover(volume):
    """The names of a volume's leftovers: a sync candidate, a staged ledger
    of before HA2, or one of write_atomic ('.VOLSER.etape-ledger.<node>.
    <uuid>.tmp', HA2_DESIGN 2.1)."""
    return re.compile(r'\.' + re.escape(volume) + r'\.(?:[0-9a-f]{32}\.etape-(?:image\.aws|ledger\.tmp)'
                      r'|etape-ledger\.[A-Z0-9]{1,8}\.[0-9a-f]{32}\.tmp)')


def image_evidence(directory, volume, name, abort=None):
    """The evidence of a volume's image: the kept one while the file is the
    same, else read whole.  abort: as _compute_evidence's."""
    validate_volume(volume)
    if name != volume + '.aws' and not re.fullmatch(r'\.' + volume + r'\.[0-9a-f]{32}\.etape-image\.aws', name):
        raise RecoveryRequired('RECOVERY REQUIRED: invalid image reference')
    path = Path(directory) / name
    if path.is_symlink():
        raise RecoveryRequired('RECOVERY REQUIRED: symlink image')
    key = os.path.abspath(path)
    before = _file_identity(path)
    with _EVIDENCE_LOCK:
        cached = _EVIDENCE_CACHE.get(key)
    if cached is not None and cached[0] == before and keepable(before):
        return dict(cached[1])
    began = time.perf_counter()
    evidence = (_compute_evidence(path, name) if abort is None
                else _compute_evidence(path, name, abort))
    progress.image_read(evidence['size'], time.perf_counter() - began)
    if _file_identity(path) == before and keepable(before):
        with _EVIDENCE_LOCK:
            if len(_EVIDENCE_CACHE) >= _EVIDENCE_MAX:
                _EVIDENCE_CACHE.pop(next(iter(_EVIDENCE_CACHE)))
            _EVIDENCE_CACHE[key] = (before, dict(evidence))
    return evidence


_EVIDENCE_CHUNK = 4 * 1024 * 1024
_HEADER = struct.Struct('<HHH')


class EvidenceAborted(Exception):
    """D103 (#368): a background reader gave the image up (abort() said so)."""


def unless(abort, name):
    """The each() of per_drive_reading for a reader with an abort (or None)."""
    if abort is None:
        return None

    def each():
        if abort():
            raise EvidenceAborted(name)
    return each


def _compute_evidence(path, name, abort=None, pace=None):
    """SHA-256, size and record count of the valid AWS records of an image.

    14-10: a header packs back to its own six bytes, so the evidence is the
    SHA-256 of the file's bytes up to the end of its last valid record.  The
    file is read in large chunks, the headers are checked in memory and the
    digest takes whole chunks (it releases the GIL); record by record it was
    1.2 GB/s in one thread and the startup of 75 GB took a minute.  Same
    checks, in the same order, and the same refusals as before.

    Design 78 (D67, #297): `records` counts records (blocks and tape
    marks), not segments: a block longer than one segment is the segments
    from its NEWREC to its ENDREC, ZLIB on all of them or none, at most
    MAX_RECORD bytes; anything else is the unsupported geometry it always
    was.  An image of single segments has the evidence it always had.

    D103 (#368): `abort`, for a background reader (the image scrub, design
    100), is asked before each chunk; True closes the file at once and
    raises EvidenceAborted.  On Windows an open image cannot be replaced
    (os.replace: WinError 5, FILE_SHARE_DELETE does not help), so a mount
    that publishes would fail after replace_file's ~1 s of retries; between
    chunks (4 MB) the reader lets go of the image within that time.

    D265: `pace` (per_drive_scrub.Pace) is told the bytes of each chunk and
    waits; its `chunk` is how many to read at a time, never more than 4 MB."""
    digest = hashlib.sha256()
    chunk = _EVIDENCE_CHUNK if pace is None else min(pace.chunk, _EVIDENCE_CHUNK)
    give_up = unless(abort, name)
    count = size = previous = 0
    previous_flags = None
    # buffer[:start] verified (not yet hashed), buffer[start:end] unparsed.
    # A segment is at most 6 + 65535 bytes, so one chunk plus one segment
    # always fits and no chunk is copied: only the unparsed tail moves.
    buffer = bytearray(_EVIDENCE_CHUNK + 6 + aws_format.MAX_SEGMENT)
    view = memoryview(buffer)
    start = end = 0
    eof = False
    with reading.open_read(path, buffering=0, each=give_up) as stream:

        def have(need):
            """At least `need` bytes after `start`, unless the file ends."""
            nonlocal start, end, eof
            while end - start < need and not eof:
                if start:
                    digest.update(view[:start])
                    tail = end - start
                    # Under one record; through bytes, as the two ranges
                    # can overlap.
                    buffer[:tail] = bytes(view[start:end])
                    start, end = 0, tail
                if give_up is not None:
                    give_up()
                got = stream.readinto(view[end:end + max(chunk, need - end)])
                progress.tick()
                if got:
                    end += got
                    if pace is not None:
                        pace(got, give_up)
                else:
                    eof = True
            return end - start >= need

        def truncated():
            # At the end of the file: what follows the last record is the
            # template's 0x0A after a final tape mark, or a damaged image.
            if previous_flags == aws_format.AWS_TM and view[start:end] == aws_format.AWS_SCRATCH_TRAILER:
                return
            raise RecoveryRequired('RECOVERY REQUIRED: truncated AWS image')

        single = (aws_format.AWS_DATA_SINGLE, aws_format.AWS_DATA_ZLIB)
        # Design 78: inside a record of several segments, its bytes so far
        # and its ZLIB flag (None outside one).
        record = zlib_flag = None
        while True:
            if not have(6):
                if end > start:
                    truncated()
                break
            length, prev, flags = _HEADER.unpack_from(buffer, start)
            if length and not have(6 + length):
                truncated()
                break
            # P16a (design 29): a compressed block is one record too; its
            # stream is checked when the image is loaded (aws_format.expand).
            if prev != previous:
                raise RecoveryRequired('RECOVERY REQUIRED: unsupported AWS geometry')
            if record is None and ((flags == aws_format.AWS_TM and length == 0)
                                   or (flags in single and length > 0)):
                count += 1
            elif (length == 0 or flags & ~aws_format.AWS_SEGMENT_FLAGS
                  or (record is None) != bool(flags & aws_format.AWS_NEWREC)
                  or (record is not None and (flags & aws_format.AWS_ZLIB) != zlib_flag)):
                raise RecoveryRequired('RECOVERY REQUIRED: unsupported AWS geometry')
            elif record is None:
                record, zlib_flag = length, flags & aws_format.AWS_ZLIB
            else:
                record += length
                if record > aws_format.MAX_RECORD:
                    raise RecoveryRequired('RECOVERY REQUIRED: unsupported AWS geometry')
                if flags & aws_format.AWS_ENDREC:
                    count += 1
                    record = None
            start += 6 + length
            size += 6 + length
            previous = length
            previous_flags = flags
        if record is not None:                  # design 78: no ENDREC
            raise RecoveryRequired('RECOVERY REQUIRED: unsupported AWS geometry')
        digest.update(view[:start])
    view.release()
    return dict(name=name, sha256=digest.hexdigest(), size=size, records=count)


def committed_prefix(directory, volume, image, abort=None):
    """P21-4 (design 35.3 point 5): whether VOLSER.aws begins with the
    committed image `image` (a ledger's evidence): its first `size` bytes
    hash to `sha256`.  An append the server did not live to commit leaves
    a tail after them.  {'prefix': 'ok' | 'mismatch' | 'short' | 'absent' |
    'not published', 'tail_bytes': n}.  D32 (design 57): a new file the
    server did not live to commit replaced the final tape mark first; its
    first record carries that tape mark's previous length, so the committed
    image is rebuilt from it: 'ok' with 'final_tapemark_replaced' and the
    tail counted from that tape mark.  Reads only; never repairs.  abort:
    as in _compute_evidence (EvidenceAborted, the file closed)."""
    validate_volume(volume)
    path = Path(directory) / (volume + '.aws')
    if image['name'] != path.name:
        return {'prefix': 'not published', 'tail_bytes': 0}
    if not reading.plain(path):
        return {'prefix': 'absent', 'tail_bytes': 0}
    size = path.stat().st_size
    if size < image['size']:
        return {'prefix': 'short', 'tail_bytes': 0}
    header = aws_format.HEADER_SIZE
    head = max(image['size'] - header, 0)
    digest, left = hashlib.sha256(), head
    with reading.open_read(path, each=unless(abort, path.name)) as stream:
        while left:
            if abort is not None and abort():
                raise EvidenceAborted(path.name)
            chunk = stream.read(min(left, 1024 * 1024))
            if not chunk:
                break
            digest.update(chunk)
            left -= len(chunk)
        last = stream.read(image['size'] - head)
        tail = stream.read(len(aws_format.AWS_SCRATCH_TRAILER) + 1)
    whole = digest.copy()
    whole.update(last)
    ok = not left and len(last) == image['size'] - head and whole.hexdigest() == image['sha256']
    result = {'prefix': 'ok' if ok else 'mismatch', 'tail_bytes': size - image['size']}
    if not ok and not left and len(last) == header:
        _, previous, _ = aws_format.unpack_header(last)
        rebuilt = digest.copy()
        rebuilt.update(aws_format.pack_header(0, previous, aws_format.AWS_TM))
        if rebuilt.hexdigest() == image['sha256']:
            return {'prefix': 'ok', 'final_tapemark_replaced': True, 'tail_bytes': size - head}
    # A scratch image as initialized (tape_templates/README.md): after its
    # final tape mark the template's 0x0A byte, which the ledger's evidence
    # never counts (178 bytes recorded, 179 on disk).  Not a tail.
    if (result['prefix'] == 'ok' and tail == aws_format.AWS_SCRATCH_TRAILER and len(last) == 6
            and aws_format.is_tape_mark(int.from_bytes(last[4:6], 'little'))):
        result.update(tail_bytes=0, template_trailer=True)
    return result


from per_drive_layout import ledger_path


# D131 (#405): what the start of a ledger record's bytes always is (the
# canonical envelope, its keys sorted: "record" before "sha256").
RECORD_HEAD = b'{"record":'
MAX_LINE = 4096


def torn_fragment(fragment):
    """D131 (#405): bytes after a ledger's last newline that are the start
    of an append a crash cut before its fsync returned (so never answered):
    a beginning of a record's bytes, or zeros (blocks a file system had not
    written yet), shorter than a line.  Anything else is damage, and so is
    what may have been the DIRTY of a cut write (Ledger._never_ended)."""
    if not fragment or len(fragment) >= MAX_LINE:
        return False
    if not fragment.strip(b'\x00'):
        return True
    return fragment[:len(RECORD_HEAD)] == RECORD_HEAD[:len(fragment)]


class Ledger:
    """Caller holds folder lock and serializes this volume.  D131 (#405):
    one repair only, a torn last append (torn_fragment): the record that
    was never answered is dropped, and cut from the file before the next
    append."""

    def __init__(self, directory, volume):
        validate_volume(volume)
        self.directory, self.volume = Path(directory), volume
        self.path = ledger_path(self.directory, volume)    # 09-10: etape-state/
        self.latest = None
        self.digest = '0' * 64
        self.failed = False
        self.swept = False      # RV (design 36.11): leftovers cleaned in this load
        # D131: (offset, length) of a torn last append, cut before the next.
        self.torn = None
        # D131: every valid record, in order (record, its digest), and the
        # damage that stopped a load (scan()), for the operator's release.
        self.records = []
        self.damage = None
        if self.path.is_symlink():
            raise RecoveryRequired('RECOVERY REQUIRED: symlink ledger')
        if not absent(self.path, self.directory):
            self._load()

    def _validate(self, record):
        if set(record) != {'schema', 'seq', 'previous', 'volume', 'state', 'owner', 'image'}:
            raise ValueError('Invalid ledger fields')
        if record['schema'] not in (1, 2) or record['volume'] != self.volume:
            raise ValueError('Invalid ledger schema or volume')
        if type(record['seq']) is not int or record['seq'] != (self.latest['seq'] + 1 if self.latest else 1):
            raise ValueError('Invalid ledger sequence')
        if record['previous'] != self.digest or record['state'] not in ('CLEAN', 'MOUNTED', 'DIRTY', 'RECOVERY'):
            raise ValueError('Invalid ledger chain or state')
        owner = record['owner']
        # Design 51 (step 2): any unit number (the configured units change
        # with DEVICES=, and a ledger keeps the owner that wrote it); never
        # the control session, which never mounts.
        if record['state'] == 'CLEAN':
            if owner is not None:
                raise ValueError('CLEAN has an owner')
        elif (not isinstance(owner, dict) or set(owner) != {'session', 'device', 'mount'}
              or not isinstance(owner['session'], str)
              or not re.fullmatch('[0-9a-f]{32}', owner['session']) or int(owner['session'], 16) == 0
              or type(owner['device']) is not int or not 0 <= owner['device'] <= 0xffff
              or owner['device'] == CONTROL_DEVICE
              or type(owner['mount']) is not int or not 0 < owner['mount'] < 2**64):
            raise ValueError('Invalid durable owner')
        evidence = record['image']
        if not isinstance(evidence, dict) or set(evidence) != {'name', 'sha256', 'size', 'records'}:
            raise ValueError('Invalid image evidence')
        if (not isinstance(evidence['name'], str) or not isinstance(evidence['sha256'], str)
                or not re.fullmatch('[0-9a-f]{64}', evidence['sha256'])
                or any(type(evidence[key]) is not int or evidence[key] < 0 for key in ('size', 'records'))):
            raise ValueError('Invalid image evidence values')
        before = self.latest['state'] if self.latest else None
        checkpoint = (record['schema'] == 2 and before is None
                      and record['previous'] == '0' * 64 and record['seq'] == 1
                      and evidence['name'] == self.volume + '.aws'
                      and record['state'] in ('CLEAN', 'MOUNTED'))
        if record['schema'] == 2 and not checkpoint:
            raise ValueError('Invalid durable checkpoint')
        allowed = {None: {'CLEAN'}, 'CLEAN': {'MOUNTED'},
                   'MOUNTED': {'DIRTY', 'CLEAN', 'RECOVERY'},
                   'DIRTY': {'MOUNTED', 'RECOVERY'}, 'RECOVERY': set()}
        if not checkpoint and record['state'] not in allowed[before]:
            raise ValueError('Invalid durable transition')
        if self.latest:
            if before != 'DIRTY' and evidence != self.latest['image']:
                raise ValueError('Image changed without DIRTY')
            if before in ('MOUNTED', 'DIRTY') and record['state'] != 'CLEAN' and owner != self.latest['owner']:
                raise ValueError('Owner changed without detach')

    def _load(self):
        # D131 (#405): a read that fails (EMFILE, a file held a moment) is
        # an OSError, not a rejected ledger: the volume is not refused for
        # it, the request is.
        data = reading.read_bytes(self.path)
        self._parse(data)
        if self.damage is not None:
            raise RecoveryRequired('RECOVERY REQUIRED: ledger rejected: ' + self.damage['reason'])
        if self.latest is None and self.torn is None:
            raise RecoveryRequired('RECOVERY REQUIRED: ledger rejected: Empty ledger')

    def _parse(self, data):
        """Every record of `data` in order, each verified (its envelope,
        checksum and transition), into latest, digest and records; the
        first that does not verify stops it and is described in damage
        ({line, offset, reason, last: it is the file's last line, length:
        the bytes from it to the end of the file}).  A torn
        last append (torn_fragment) is no damage: torn says where it is.
        Before D131 the reader stopped the same way at the first bad line
        and a torn one was a rejection too."""
        offset = line_number = 0
        while offset < len(data):
            line_number += 1
            newline = data.find(b'\n', offset, offset + MAX_LINE)
            if newline < 0:
                fragment = data[offset:]
                if torn_fragment(fragment) and self._never_ended(fragment):
                    self.torn = (offset, len(fragment))
                    return
                self.damage = {'line': line_number, 'offset': offset,
                               'reason': 'Incomplete or oversized ledger record',
                               'last': data.find(b'\n', offset) < 0,
                               'length': len(data) - offset}
                return
            line = data[offset:newline + 1]
            try:
                envelope = json.loads(line)
                if not isinstance(envelope, dict) or set(envelope) != {'record', 'sha256'}:
                    raise ValueError('Invalid ledger envelope')
                record, checksum = envelope['record'], envelope['sha256']
                if canonical(envelope) + b'\n' != line or hashlib.sha256(canonical(record)).hexdigest() != checksum:
                    raise ValueError('Ledger checksum or encoding mismatch')
                self._validate(record)
            except (ValueError, TypeError, KeyError) as exc:
                self.damage = {'line': line_number, 'offset': offset, 'reason': str(exc),
                               'last': newline + 1 == len(data), 'length': len(data) - offset}
                return
            self.latest, self.digest = record, checksum
            self.records.append((record, checksum))
            offset = newline + 1

    def next_line(self, state, owner=None):
        """The bytes of the record that would follow the latest one with this
        state and owner, its image unchanged."""
        record = dict(self.latest, schema=1, seq=self.latest['seq'] + 1, previous=self.digest,
                      state=state, owner=owner)
        checksum = hashlib.sha256(canonical(record)).hexdigest()
        return canonical(dict(record=record, sha256=checksum)) + b'\n'

    def may_hold_dirty(self, length):
        """D163 (#451): whether the `length` bytes after the records that
        verify may hold a DIRTY.  Damage writes over bytes and moves none, so
        their length says what they were: after a MOUNTED, no DIRTY only when
        they are as long as the CLEAN or the RECOVERY that could follow;
        after a CLEAN, whose next record is a MOUNTED, a DIRTY needs a second
        record in them.  Nothing follows a RECOVERY."""
        state = self.latest['state'] if self.latest else None
        if state == 'CLEAN':
            return length >= 2 * len(self.next_line('CLEAN'))
        return state == 'MOUNTED' and length not in (
            len(self.next_line('CLEAN')), len(self.next_line('RECOVERY', self.latest['owner'])))

    def _never_ended(self, fragment):
        """D163: whether what looks like a torn append was one, and not what
        a damage (the last sector of the file lost) left of the DIRTY of a
        cut write: dropped, that volume would be back on its last commit
        without a word.  Where there may have been a DIRTY, only the exact
        beginning of a record that could follow is an append that never
        ended."""
        return not self.may_hold_dirty(len(fragment)) or any(
            self.next_line(state, owner).startswith(fragment)
            for state, owner in (('CLEAN', None), ('DIRTY', self.latest['owner']),
                                 ('RECOVERY', self.latest['owner'])))

    @classmethod
    def scan(cls, directory, volume, path=None):
        """D131 (#405): the ledger read for the operator, never refused for
        its damage: a Ledger whose records are the ones that verify before
        the damage (damage None when there is none), plus file_sha256, the
        SHA-256 of the file's bytes (what names a rejected ledger).  An
        absent file: no records and file_sha256 None.  OSError propagates.
        path: another file with a ledger of the volume (one in quarantine)."""
        validate_volume(volume)
        path = ledger_path(directory, volume) if path is None else Path(path)
        if path.is_symlink():
            raise RecoveryRequired('RECOVERY REQUIRED: symlink ledger')
        return cls.of(directory, volume, reading.read_bytes(path) if present(path) else None,
                      path)

    @classmethod
    def of(cls, directory, volume, data, path=None):
        """scan() of a ledger whose bytes were read already, or are in a copy
        (design 186); None: there is no file."""
        ledger = cls.__new__(cls)
        validate_volume(volume)
        ledger.directory, ledger.volume = Path(directory), volume
        ledger.path = Path(path) if path is not None else ledger_path(ledger.directory, volume)
        ledger.latest, ledger.digest, ledger.failed, ledger.swept = None, '0' * 64, False, False
        ledger.torn, ledger.records, ledger.damage = None, [], None
        ledger.file_sha256 = None
        if data is not None:
            ledger.file_sha256 = hashlib.sha256(data).hexdigest()
            ledger._parse(data)
        return ledger

    def _cut_torn(self):
        """D131: cut a torn last append off the file before the next one
        (fsynced), only if the file is still exactly as it was read."""
        valid, length = self.torn
        with fence.open_write(self.path, 'r+b') as stream:
            stream.seek(0, os.SEEK_END)
            if stream.tell() != valid + length:
                raise RecoveryRequired('RECOVERY REQUIRED: ledger changed since it was read')
            stream.truncate(valid)
            stream.fsync()
        logging.warning('ETAPE ledger of %s: a torn last record (%d bytes, never answered) cut',
                        self.volume, length)
        self.torn = None

    def append(self, state, image, owner=None):
        if self.failed:
            raise RecoveryRequired('RECOVERY REQUIRED: ledger write previously failed')
        record = dict(schema=1, seq=self.latest['seq'] + 1 if self.latest else 1,
                      previous=self.digest, volume=self.volume, state=state,
                      image=dict(image), owner=None if owner is None else
                      dict(session=owner.session.hex(), device=owner.device, mount=owner.mount))
        self._validate(record)
        checksum = hashlib.sha256(canonical(record)).hexdigest()
        wire = canonical(dict(record=record, sha256=checksum)) + b'\n'
        try:
            new = not self.latest
            if self.torn is not None:
                self._cut_torn()            # D131: the file stays, without it
                new = False
            if new:
                fence.make_dir(self.path.parent, exist_ok=True)
            if new:
                # The first record and its file appear together: a cut between
                # the two, or a create that a silent file server does when the
                # folder is another server's, would leave an empty ledger, and
                # a good volume retained.
                if present(self.path):
                    raise FileExistsError(f'{self.path.name} was made since it was read')
                fence.write_atomic(self.path, wire)
            else:
                fence.append_record(self.path, wire, short='Short ledger write')
        except BaseException:
            self.failed = True
            raise
        self.latest, self.digest = record, checksum
        self.records.append((record, checksum))

    def checkpoint(self, image):
        """Atomically anchor a verified stable AWS; preserve state and owner.

Schema 2 is an explicit chain root. Older readers reject it, rather than
following historical references to images that are now eligible for cleanup.
Caller holds the folder lock and exclusive volume ownership.
"""
        if self.failed or not self.latest or self.latest['state'] not in ('CLEAN', 'MOUNTED'):
            raise RecoveryRequired('RECOVERY REQUIRED: checkpoint is not committed')
        if image != dict(self.latest['image'], name=self.volume + '.aws'):
            raise RecoveryRequired('RECOVERY REQUIRED: checkpoint changes content')
        if image_evidence(self.directory, self.volume, image['name']) != image:
            raise RecoveryRequired('RECOVERY REQUIRED: checkpoint image mismatch')
        record = dict(self.latest, schema=2, seq=1, previous='0' * 64, image=dict(image))
        checksum = hashlib.sha256(canonical(record)).hexdigest()
        wire = canonical(dict(record=record, sha256=checksum)) + b'\n'
        # 14-10: every restart after the first found this exact root and
        # rewrote it (two fsyncs, ~3.5 ms a volume, ~14 s for 4,020).  The
        # bytes on disk are already the durable checkpoint: keep them.
        try:
            if reading.read_bytes(self.path) == wire:
                self.latest, self.digest = record, checksum
                self.records = [(record, checksum)]
                return
        except BlockingIOError:
            # D210: it was waited for, and a request has no time for the two
            # reads below.  As when they fail: the disk says how the volume is.
            self.failed = True
            raise
        except OSError:
            pass
        fence.make_dir(self.path.parent, exist_ok=True)
        try:
            # HA2: a failed one keeps its staged copy for the sweep of the
            # next publication (leftover()), as before.
            fence.write_atomic(self.path, wire, keep_failed=True)
            fence.sync_file(self.path)
            verified = Ledger(self.directory, self.volume)
            if verified.latest != record or verified.digest != checksum:
                raise RecoveryRequired('RECOVERY REQUIRED: checkpoint readback mismatch')
        except BaseException:
            self.failed = True
            raise
        self.latest, self.digest = record, checksum
        self.torn, self.records = None, [(record, checksum)]

    def adopt_renamed_publication(self):
        """Plan 8.1: a restart after the committed candidate became VOLSER.aws
by rename, but before the checkpoint, finds the ledger naming a candidate
that no longer exists.  Adopt VOLSER.aws only when its evidence (SHA-256,
size, records) is exactly the committed one; anything else stays RECOVERY
REQUIRED.  Returns True when it re-rooted the ledger on VOLSER.aws."""
        if self.failed or not self.latest or self.latest['state'] not in ('CLEAN', 'MOUNTED'):
            return False
        image = self.latest['image']
        stable = self.volume + '.aws'
        if image['name'] == stable or present(self.directory / image['name']):
            return False
        if not present(self.directory / stable):
            raise RecoveryRequired('RECOVERY REQUIRED: committed image missing')
        expected = dict(image, name=stable)
        if image_evidence(self.directory, self.volume, stable) != expected:
            raise RecoveryRequired('RECOVERY REQUIRED: renamed publication mismatch')
        self.checkpoint(expected)
        return True

    def recover(self, abort=None):
        """Only at initial mount in a newly locked process, before admitting I/O.
        abort: as image_evidence's."""
        if self.latest is None:
            image = image_evidence(self.directory, self.volume, self.volume + '.aws', abort=abort)
            self.append('CLEAN', image)
        elif self.latest['state'] in ('DIRTY', 'RECOVERY'):
            raise RecoveryRequired('RECOVERY REQUIRED: ' + self.latest['state'])
        self.adopt_renamed_publication()
        actual = image_evidence(self.directory, self.volume, self.latest['image']['name'],
                                abort=abort)
        if actual != self.latest['image']:
            raise RecoveryRequired('RECOVERY REQUIRED: committed image mismatch')
        if self.latest['state'] == 'MOUNTED':
            self.append('CLEAN', actual)
        return actual
