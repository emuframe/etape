"""D5 (design 39, issue #79): a mounted tape served from its file.

A real library keeps the volume on disk and the drive keeps only its
position and a buffer.  The store used to load the whole image, expand every
compressed block and keep the tape in memory until the unmount.  Here one
streaming pass checks an image against its ledger evidence and builds a
block index (~15 bytes a block); IndexedBlocks then behaves as the list
AWSTape.load() gives (len, [i], [a:b], iteration) and reads a block from the
file when it is asked for.  What is written and not yet synced stays in
memory (the tail) until a durable sync puts it in the file.

No file handle is kept between reads: Windows refuses os.replace onto an
open file, and a rewrite publishes the new image that way.
"""
from array import array
import hashlib
import operator
from pathlib import Path
import struct
import sys
import threading

import aws_format
import per_drive_progress as progress
import per_drive_reading as reading

KIND_DATA, KIND_ZLIB, KIND_TM = 0, 1, 2

_CHUNK = 4 * 1024 * 1024          # the scan's reads (design 37)
_READ = 1024 * 1024               # a block read brings its neighbours too
# D131 (#405): an open for reading that Windows refuses while another
# program (an indexer, an antivirus, a backup) holds the image a moment is
# tried again, as the append's open is (per_drive_store).
OPEN_ATTEMPTS = 20
OPEN_DELAY = 0.05


def open_for_reading(path, attempts=None, delay=None, sleep=None):
    """per_drive_reading.open_read(path), retried a bounded number of times
    on PermissionError only."""
    attempts = OPEN_ATTEMPTS if attempts is None else attempts
    delay = OPEN_DELAY if delay is None else delay
    if sleep is None:
        import time
        sleep = time.sleep
    for attempt in range(1, attempts + 1):
        try:
            return reading.open_read(path)
        except PermissionError:
            if attempt == attempts:
                raise
            sleep(delay)


_HEADER = struct.Struct('<HHH')


class LoadRefused(ValueError):
    """The image cannot be served (the store: AWS load failed)."""


class ImageMismatch(LoadRefused):
    """The image is not the one its ledger evidence names."""


class Index:
    """Per record: its offset in the file (its first segment's header), its
    stored length (every segment's bytes), its kind and its logical length
    (for a compressed block 0 until it is known).  Design 78: a record may
    be several segments; `segments` (their number) and `lasts` (the last
    one's length, the previous length the next record carries) exist only
    once a record of more than one segment is added, so an index of single
    segments is what it always was."""
    __slots__ = ('offsets', 'stored', 'kinds', 'logical', 'segments', 'lasts')

    def __init__(self):
        self.offsets = array('q')
        self.stored = array('I')
        self.kinds = bytearray()
        self.logical = array('I')
        self.segments = None
        self.lasts = None

    def __len__(self):
        return len(self.kinds)

    def append(self, offset, stored, kind, logical, segments=1, last=None):
        """One record: segments and last (by default stored) for a record of
        several segments."""
        if segments != 1 and self.segments is None:
            self.segments = array('I', [1]) * len(self)
            self.lasts = array('I', self.stored)
        self.offsets.append(offset)
        self.stored.append(stored)
        self.kinds.append(kind)
        self.logical.append(logical)
        if self.segments is not None:
            self.segments.append(segments)
            self.lasts.append(stored if last is None else last)

    def add(self, offset, length, flags, segments=1, last=None):
        """A record by its flags (AWS_TM, AWS_DATA_ZLIB or data) and its
        stored length."""
        if flags == aws_format.AWS_TM:
            self.append(offset, length, KIND_TM, 0)
        elif flags & aws_format.AWS_ZLIB:
            self.append(offset, length, KIND_ZLIB, 0, segments, last)
        else:
            self.append(offset, length, KIND_DATA, length, segments, last)

    def copy_record(self, other, k, logical):
        """Record k of another index, with its logical length."""
        self.append(other.offsets[k], other.stored[k], other.kinds[k], logical,
                    other.segment_count(k), other.last(k))

    def segment_count(self, i):
        return 1 if self.segments is None else self.segments[i]

    def last(self, i):
        """The last segment's length of record i."""
        return self.stored[i] if self.lasts is None else self.lasts[i]

    def span(self, i):
        """The bytes record i takes in the file: its headers and data."""
        return self.stored[i] + 6 * self.segment_count(i)

    def end(self, records=None):
        """The file offset just after record records-1 (all by default)."""
        n = len(self) if records is None else records
        if n == 0:
            return 0
        return self.offsets[n - 1] + self.span(n - 1)

    def truncate(self, records):
        del self.offsets[records:]
        del self.stored[records:]
        del self.kinds[records:]
        del self.logical[records:]
        if self.segments is not None:
            del self.segments[records:]
            del self.lasts[records:]


def _walk(stream, offset, previous, previous_flags, index, digest):
    """Check and index the records from `offset` to the end of the file, as
    per_drive_durability._compute_evidence checks them (the same rules, in
    the same order: previous lengths, flags, the template's 0x0A after a
    final tape mark; design 78: the segments of a record from its NEWREC
    to its ENDREC, ZLIB on all of them or none, at most MAX_RECORD bytes).
    digest (or None) takes the bytes of the valid records.  Returns
    (records, bytes)."""
    count = size = 0
    # One chunk and one segment always fit (a segment is at most 6 + 65535).
    buffer = bytearray(_CHUNK + 6 + aws_format.MAX_SEGMENT)
    view = memoryview(buffer)
    base = offset                  # file offset of buffer[0]
    start = end = 0
    eof = False
    stream.seek(offset)

    def have(need):
        nonlocal start, end, eof, base
        while end - start < need and not eof:
            if start:
                if digest is not None:
                    digest.update(view[:start])
                tail = end - start
                buffer[:tail] = bytes(view[start:end])
                base += start
                start, end = 0, tail
            got = stream.readinto(view[end:end + max(_CHUNK, need - end)])
            progress.tick()
            if got:
                end += got
            else:
                eof = True
        return end - start >= need

    def truncated():
        if previous_flags == aws_format.AWS_TM and view[start:end] == aws_format.AWS_SCRATCH_TRAILER:
            return
        raise LoadRefused('truncated AWS image')

    single = (aws_format.AWS_DATA_SINGLE, aws_format.AWS_DATA_ZLIB)
    # Design 78: the record of several segments being walked: the offset
    # of its first header, its bytes so far, its segments and its ZLIB.
    record = None
    try:
        while True:
            if not have(6):
                if end > start:
                    truncated()
                break
            length, prev, flags = _HEADER.unpack_from(buffer, start)
            if length and not have(6 + length):
                truncated()
                break
            if prev != previous:
                raise LoadRefused('unsupported AWS geometry')
            if record is None and ((flags == aws_format.AWS_TM and length == 0)
                                   or (flags in single and length > 0)):
                index.add(base + start, length, flags)
                count += 1
            elif length == 0 or flags & ~aws_format.AWS_SEGMENT_FLAGS:
                raise LoadRefused('unsupported AWS geometry')
            elif record is None:
                if not flags & aws_format.AWS_NEWREC:
                    raise LoadRefused('unsupported AWS geometry')
                record = [base + start, length, 1, flags & aws_format.AWS_ZLIB]
            elif flags & aws_format.AWS_NEWREC or (flags & aws_format.AWS_ZLIB) != record[3]:
                raise LoadRefused('unsupported AWS geometry')
            else:
                record[1] += length
                record[2] += 1
                if record[1] > aws_format.MAX_RECORD:
                    raise LoadRefused('unsupported AWS geometry')
                if flags & aws_format.AWS_ENDREC:
                    index.add(record[0], record[1], aws_format.AWS_DATA_SINGLE | record[3],
                              record[2], length)
                    count += 1
                    record = None
            start += 6 + length
            size += 6 + length
            previous = length
            previous_flags = flags
        if record is not None:
            raise LoadRefused('unsupported AWS geometry')     # no ENDREC
        if digest is not None:
            digest.update(view[:start])
    finally:
        view.release()
    return count, size


def scan_index(path, evidence):
    """Phase 2 (design 39.6): walk an image's headers into its index.  Its
    SHA-256 is not computed again: Ledger.recover has just compared the
    image with its evidence.  Its records and size must be the evidence's."""
    index = Index()
    try:
        with reading.open_read(path, buffering=0) as stream:
            count, size = _walk(stream, 0, 0, None, index, None)
    except OSError as exc:
        raise LoadRefused(f'image unreadable: {exc}') from exc
    if size != evidence['size'] or count != evidence['records']:
        raise ImageMismatch('loaded image mismatch')
    return index


# -- the index kept beside the ledger (design 39.6) ---------------------------------
#
# etape-state/.VOLSER.etape-index: a cache, never an authority.  Valid only
# for the evidence Ledger.recover has just checked (its sha256, size and
# records are in the header) and only if its own SHA-256 holds.  Per record
# its offset, stored length, kind and logical length (0: not yet known).
# Design 78: version 2, only for an index with a record of several
# segments, adds per record its segments and its last segment's length;
# an index of single segments is still version 1, byte for byte as before
# (and a version 1 file is read as it always was).

_SIDECAR_MAGIC = b'ETIX'
_SIDECAR_VERSION = 1
_SIDECAR_SEGMENTS = 2
_SIDECAR_HEAD = struct.Struct('<4sHHQQ32s')


def _little(values):
    if sys.byteorder == 'big':
        values = array(values.typecode, values)
        values.byteswap()
    return values.tobytes()


def _from_little(typecode, data):
    values = array(typecode)
    values.frombytes(data)
    if sys.byteorder == 'big':
        values.byteswap()
    return values


def encode_sidecar(index, evidence):
    multi = index.segments is not None and any(n != 1 for n in index.segments)
    head = _SIDECAR_HEAD.pack(_SIDECAR_MAGIC, _SIDECAR_SEGMENTS if multi else _SIDECAR_VERSION,
                              0, len(index), evidence['size'], bytes.fromhex(evidence['sha256']))
    body = (head + _little(index.offsets) + _little(index.stored) + bytes(index.kinds)
            + _little(index.logical))
    if multi:
        body += _little(index.segments) + _little(index.lasts)
    return body + hashlib.sha256(body).digest()


def decode_sidecar(data, evidence):
    """The Index kept in data, if it is exactly the evidence's image and
    intact; LoadRefused otherwise."""
    head_size = _SIDECAR_HEAD.size
    if len(data) < head_size + 32:
        raise LoadRefused('index file too short')
    body, check = data[:-32], data[-32:]
    if hashlib.sha256(body).digest() != check:
        raise LoadRefused('index file damaged')
    magic, version, _, records, size, sha = _SIDECAR_HEAD.unpack_from(body)
    if magic != _SIDECAR_MAGIC or version not in (_SIDECAR_VERSION, _SIDECAR_SEGMENTS):
        raise LoadRefused('index file of another format')
    if (records != evidence['records'] or size != evidence['size']
            or sha != bytes.fromhex(evidence['sha256'])):
        raise LoadRefused('index file of another image')
    per_record = 17 if version == _SIDECAR_VERSION else 25
    if len(body) != head_size + records * per_record:
        raise LoadRefused('index file length')
    index = Index()
    at = head_size
    index.offsets = _from_little('q', body[at:at + 8 * records])
    at += 8 * records
    index.stored = _from_little('I', body[at:at + 4 * records])
    at += 4 * records
    index.kinds = bytearray(body[at:at + records])
    at += records
    index.logical = _from_little('I', body[at:at + 4 * records])
    at += 4 * records
    if version == _SIDECAR_SEGMENTS:
        index.segments = _from_little('I', body[at:at + 4 * records])
        at += 4 * records
        index.lasts = _from_little('I', body[at:at + 4 * records])
        if any(not n for n in index.segments):
            raise LoadRefused('index file geometry')
    if index.end() != size:
        raise LoadRefused('index file geometry')
    return index


class PrefixHasher:
    """Phase 2 (design 39.6): the running SHA-256 of a committed image,
    which a P21-4 append goes on from, computed by a thread while the job
    reads and writes; only a mount that may append starts one.  result()
    waits for it: the digest, ImageMismatch if the image is not its
    evidence, LoadRefused if it could not be read (or was cancelled).
    D32 (design 57): with `cut` (the offset of the image's final tape mark)
    it also keeps the digest of the bytes before it, which a new file
    written over that tape mark appends from (cut_digest())."""

    def __init__(self, path, size, expected, cut=None):
        self._path = Path(path)
        self._size = size
        self._expected = expected
        self._cut = cut
        self._cut_digest = None
        self._cancelled = threading.Event()
        self._digest = None
        self._error = None
        self._position = 0
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name=f'etape-hash-{self._path.stem}')
        self._thread.start()

    def _wanted(self):
        if self._cancelled.is_set():
            raise LoadRefused('hash cancelled')

    def _run(self):
        try:
            digest = hashlib.sha256()
            remaining = self._size
            position = 0
            buffer = bytearray(min(_CHUNK, max(remaining, 1)))
            view = memoryview(buffer)
            try:
                with reading.open_read(self._path, buffering=0, each=self._wanted) as stream:
                    while True:
                        if position == self._cut and self._cut_digest is None:
                            self._cut_digest = digest.copy()
                        if not remaining or self._cancelled.is_set():
                            break
                        want = min(len(buffer), remaining)
                        if self._cut is not None and position < self._cut:
                            want = min(want, self._cut - position)
                        got = stream.readinto(view[:want])
                        if not got:
                            raise LoadRefused('image shorter than its evidence')
                        digest.update(view[:got])
                        remaining -= got
                        position += got
                        self._position = position
            finally:
                view.release()
            self._wanted()
            if digest.hexdigest() != self._expected:
                raise ImageMismatch('committed image changed')
            self._digest = digest
        except OSError as exc:
            self._error = LoadRefused(f'image unreadable: {exc}')
        except BaseException as exc:          # kept for result(), never lost
            self._error = exc

    def result(self):
        seen = 0
        while self._thread.is_alive():
            self._thread.join(1.0)
            if self._position != seen:          # D207: it goes on, and so does the request
                seen = self._position
                progress.tick()
        if self._error is not None:
            raise self._error
        return self._digest

    def cut_digest(self):
        """After result(): (cut, the digest of the bytes before it), or
        None without a cut inside the image."""
        self.result()
        if self._cut_digest is None:
            return None
        return self._cut, self._cut_digest

    def cancel(self):
        self._cancelled.set()

    def join(self, timeout=None):
        self._thread.join(timeout)

    def alive(self):
        return self._thread.is_alive()


class FileBlock:
    """A block of the file, shaped as AWSTape.load() shapes it: a data block
    keeps stored None (never decided by a compressing sync), a compressed
    one its stream and logical length, a tape mark no data."""
    __slots__ = ('_owner', '_i', 'is_tapemark', '_decided')
    _UNSET = object()

    def __init__(self, owner, i):
        self._owner = owner
        self._i = i
        self.is_tapemark = owner.index.kinds[i] == KIND_TM
        self._decided = FileBlock._UNSET

    @property
    def length(self):
        return 0 if self.is_tapemark else self._owner.logical(self._i)

    @property
    def data(self):
        if self.is_tapemark:
            return b''
        if self._owner.index.kinds[self._i] == KIND_ZLIB:
            return self._owner.expanded(self._i)
        return self._owner._payload(self._i)

    @property
    def stored(self):
        if self._decided is not FileBlock._UNSET:
            return self._decided
        if self._owner.index.kinds[self._i] == KIND_ZLIB:
            return self._owner._payload(self._i)
        return None

    @stored.setter
    def stored(self, value):
        # A compressing rewrite decides a data block (_keep_decisions).
        self._decided = value

    def drop_data(self):
        pass

    def __eq__(self, other):
        # The same block of the same mounted tape (each access makes a new
        # FileBlock; a list of loaded blocks compares by identity).
        if not isinstance(other, FileBlock):
            return NotImplemented
        return (other._owner is self._owner and other._i == self._i
                and other._decided is self._decided)

    __hash__ = None

    def __repr__(self):
        return '<TAPEMARK>' if self.is_tapemark else f'<FILE BLOCK {self._i}>'


class IndexedBlocks:
    """The blocks of a mounted tape: `persisted` of them in the file
    (through the index), then the tail in memory, which takes `waiting`
    bytes of it."""
    BESIDE = 300            # what the objects of a block take beside its data

    def __init__(self, path, index):
        self.path = Path(path)
        self.index = index
        self.persisted = len(index)
        self.tail = []
        self.waiting = 0
        self._chunk_start = 0
        self._chunk = b''
        self._expanded = None

    # -- the list's protocol ----------------------------------------------------

    def __len__(self):
        return self.persisted + len(self.tail)

    def __bool__(self):
        return len(self) > 0

    def __getitem__(self, key):
        if isinstance(key, slice):
            return [self._block(i) for i in range(*key.indices(len(self)))]
        i = operator.index(key)
        n = len(self)
        if i < 0:
            i += n
        if not 0 <= i < n:
            raise IndexError('tape block index out of range')
        return self._block(i)

    def __iter__(self):
        for i in range(len(self)):
            yield self._block(i)

    def __eq__(self, other):
        """The same blocks, in order, as another sequence of blocks."""
        if other is self:
            return True
        try:
            n = len(other)
        except TypeError:
            return NotImplemented
        return n == len(self) and all(a == b for a, b in zip(self, other))

    __hash__ = None

    def _block(self, i):
        if i < self.persisted:
            return FileBlock(self, i)
        return self.tail[i - self.persisted]

    # -- reading the file ---------------------------------------------------------

    def _read(self, offset, size):
        start = self._chunk_start
        if start <= offset and offset + size <= start + len(self._chunk):
            return memoryview(self._chunk)[offset - start:offset - start + size]
        # Forward reads bring what follows; a backward one what precedes.
        first = offset if offset >= start else max(0, offset + size - _READ)
        with open_for_reading(self.path) as stream:
            stream.seek(first)
            data = stream.read(max(_READ, offset + size - first))
        if len(data) < offset + size - first:
            raise OSError(f'short read of {self.path.name} at {offset}')
        self._chunk_start, self._chunk = first, data
        return memoryview(data)[offset - first:offset - first + size]

    def _payload(self, i):
        index = self.index
        segments = index.segment_count(i)
        if segments == 1:
            return self._read(index.offsets[i] + 6, index.stored[i])
        # Design 78: a record of several segments, its headers dropped.
        return aws_format.join_segments(self._read(index.offsets[i], index.span(i)), segments)

    def expanded(self, i):
        """A compressed block's data (aws_format.expand: a damaged stream
        is a ValueError, never other data); the last one is kept."""
        if self._expanded is not None and self._expanded[0] == i:
            return self._expanded[1]
        data = aws_format.expand(self._payload(i))
        self._expanded = (i, data)
        if not self.index.logical[i]:
            self.index.logical[i] = len(data)
        return data

    def logical(self, i):
        length = self.index.logical[i]
        if not length and self.index.kinds[i] == KIND_ZLIB:
            length = len(self.expanded(i))
        return length

    # -- answers from the index alone ----------------------------------------------

    def tapemarks(self):
        return (self.index.kinds.count(KIND_TM, 0, self.persisted)
                + sum(1 for b in self.tail if b.is_tapemark))

    def next_tapemark(self, start):
        """The first tape mark at or after start, or None."""
        if start < self.persisted:
            found = self.index.kinds.find(KIND_TM, start, self.persisted)
            if found >= 0:
                return found
        for i in range(max(start, self.persisted), len(self)):
            if self.tail[i - self.persisted].is_tapemark:
                return i
        return None

    def prev_tapemark(self, before):
        """The last tape mark before `before`, or None."""
        for i in range(before - 1, self.persisted - 1, -1):
            if self.tail[i - self.persisted].is_tapemark:
                return i
        found = self.index.kinds.rfind(KIND_TM, 0, min(before, self.persisted))
        return found if found >= 0 else None

    def last_segment(self, i):
        """Design 78: the length of block i's last segment (the previous
        length the record after it carries): the file's for a block of the
        file, else as ETAPE will write it."""
        if i < self.persisted:
            return 0 if self.index.kinds[i] == KIND_TM else self.index.last(i)
        block = self.tail[i - self.persisted]
        if block.is_tapemark:
            return 0
        return aws_format.last_segment(len(block.stored) if block.stored else block.length)

    def matches(self, evidence):
        """Nothing unsynced and the index is exactly the evidence's image."""
        return (not self.tail and self.persisted == len(self.index) == evidence['records']
                and self.index.end() == evidence['size'])

    # -- writing ------------------------------------------------------------------

    def replace_from(self, i, blocks):
        """A write at position i: what followed is gone (tape semantics).
        The file is not touched until a sync."""
        if not 0 <= i <= len(self):
            raise IndexError('write position outside the tape')
        kept = max(0, i - self.persisted)
        self.waiting += self._taken(blocks) - self._taken(self.tail[kept:])
        self.persisted = min(i, self.persisted)
        self.tail = self.tail[:kept] + list(blocks)

    @classmethod
    def _taken(cls, blocks):
        return sum(cls.BESIDE + (len(b.stored) if b.stored else b.length) for b in blocks)

    def commit_append(self, offset, previous):
        """After a durable append of the tail at `offset` of the file: index
        what was appended (read back, checked as at mount) and drop the
        tail from memory.  `offset` is where the kept records end: the end
        of the file, or (D32, design 57) the start of the final tape mark a
        new file was written over."""
        if self.persisted > len(self.index) or offset != self.index.end(self.persisted):
            raise LoadRefused('append not where the kept records end')
        appended = Index()
        with reading.open_read(self.path, buffering=0) as stream:
            count, _ = _walk(stream, offset, previous, None, appended, None)
        if count != len(self.tail) or any(
                (appended.kinds[k] == KIND_TM) != block.is_tapemark
                for k, block in enumerate(self.tail)):
            raise LoadRefused('appended records differ from the tail')
        self.index.truncate(self.persisted)
        for k in range(count):
            block = self.tail[k]
            self.index.copy_record(appended, k, 0 if block.is_tapemark else block.length)
        self.persisted = len(self.index)
        self.tail, self.waiting = [], 0
        self._chunk_start, self._chunk, self._expanded = 0, b'', None
