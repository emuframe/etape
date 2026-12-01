"""
aws_format — Canonical AWS tape format helpers.

Ground truth: v2/python_server/tape_templates/HD0561 (full SL dataset)
              v2/python_server/tape_templates/HD0562 (initialized scratch)

Record header (6 bytes, little-endian):
  offset 0: cur_len  (2B) — size of data following this header
  offset 2: prev_len (2B) — size of data from previous block (for backspace)
  offset 4: flags    (2B) — BOR/TM/EOR bits in LOW byte

Flag bits (LOW byte of the 2-byte flags halfword):
  0x80 = NEWREC (Beginning Of Record)
  0x40 = TAPEMARK
  0x20 = ENDREC (End Of Record)

  0x01 = ZLIB (P16a, design 29: the payload is the block's zlib stream)

Common combinations:
  0x00A0 = NEWREC + ENDREC = single-block record (normal data or label)
  0x00A1 = NEWREC + ENDREC + ZLIB = one compressed block (P16a)
  0x0040 = tape mark (cur_len must be 0)
  0x0080 = NEWREC only (first segment of multi-segment record)
  0x0000 = neither (a middle segment of a multi-segment record)
  0x0020 = ENDREC only (last segment of multi-segment record)

Design 78 (D67, issue #297): a block longer than one segment can hold
(MAX_SEGMENT, the 2-byte length) is a record of several segments, the
AWSTAPE way: the first NEWREC, the last ENDREC, the middle ones
neither, each with its own length and the previous segment's length; a
compressed block's stream is split the same way with ZLIB on every
segment (the concatenated segments are the one zlib stream).  ETAPE
writes segments of MAX_SEGMENT bytes and a
shorter last one; it reads any split.  A record (one block or one tape
mark) and a segment (one header and its bytes) are different things:
a block of up to MAX_BLOCK bytes is still the single segment it always
was, so an image without big blocks is byte for byte what it was.

Drive-agnostic: same format for 3480, 3490, 3590, 3592.

Byte layout and flag values verified against the hardware reference
templates `tape_templates/HD0561` (full SL dataset) and
`tape_templates/HD0562` (scratch tape initialization), both produced
per IBM documentation for AWS tape containers.
"""

import struct
from typing import BinaryIO, NamedTuple, Tuple
import zlib

# Flag bit definitions (LOW byte of the 2-byte flags halfword)
AWS_NEWREC = 0x0080   # Beginning Of Record
AWS_TM     = 0x0040   # Tape Mark
AWS_ENDREC = 0x0020   # End Of Record
# P16a (design 29): the payload is the zlib (RFC 1950) stream of the block.
# X'01' of the first flag byte marks it: ETAPE's own value (IBM's AWSTAPE
# documentation, SA22-7238-00, describes no file format, compressed or not).
AWS_ZLIB   = 0x0001

# Common compound values
AWS_DATA_SINGLE = AWS_NEWREC | AWS_ENDREC   # 0x00A0 normal single-block record
AWS_DATA_ZLIB = AWS_DATA_SINGLE | AWS_ZLIB  # 0x00A1 one compressed block
# The flags a data segment may carry (design 78): its place in the record
# and whether the record is a zlib stream.
AWS_SEGMENT_FLAGS = AWS_NEWREC | AWS_ENDREC | AWS_ZLIB

# Design 78 (D67, issue #297).  MAX_SEGMENT: the most one segment holds,
# its header's 2-byte length; ETAPE writes a longer block in segments of
# exactly this size and a shorter last one.  65535 and not a round
# 32 KB or 64 KB size: inside a file nothing is aligned anyway (each
# segment starts after a 6-byte header), and the largest segment gives the
# fewest headers (a 262,144-byte block is 5 segments, 4 of 65535 and one
# of 4 bytes) while a block of up to 65535 bytes stays one segment, as it
# always was.
MAX_SEGMENT = 0xFFFF
# The largest block of a 3480 or 3490E (the RDC's maximum: 65535) and the
# default maximum of a library.
MAX_BLOCK = 65535
# The largest block of a 3590: z/OS takes MAXBLKSZ 262,144 (OPTBLKSZ
# 229,376) from ETAPE's 3590 RDC into UCBCX_MAXBLKSZ [MAC IECUCBCX];
# design 78.  No image holds a longer block (MAX_RECORD).
MAX_BLOCK_3590 = 262144
MAX_RECORD = MAX_BLOCK_3590

# The hardware-derived scratch template ends with one LF byte after its final
# tape-mark header. It is outside the AWS record stream and is accepted only
# at that exact boundary.
AWS_SCRATCH_TRAILER = b'\x0a'

# Header structure: <HHH = 3 unsigned 16-bit little-endian integers
_HEADER_STRUCT = struct.Struct('<HHH')
HEADER_SIZE = 6


def pack_header(cur_len: int, prev_len: int, flags: int) -> bytes:
    """Pack a 6-byte AWS record header in canonical [cur][prev][flags] order."""
    return _HEADER_STRUCT.pack(cur_len, prev_len, flags)


def unpack_header(data: bytes) -> Tuple[int, int, int]:
    """Unpack a 6-byte AWS record header. Returns (cur_len, prev_len, flags)."""
    if len(data) != HEADER_SIZE:
        raise ValueError(f"AWS header must be {HEADER_SIZE} bytes, got {len(data)}")
    return _HEADER_STRUCT.unpack(data)


def segment_lengths(length: int) -> Tuple[int, ...]:
    """Design 78: the segments ETAPE writes a record of `length` stored
    bytes in: one up to MAX_SEGMENT (a tape mark or an empty record: one of
    0), else MAX_SEGMENT each and the rest last."""
    if length <= MAX_SEGMENT:
        return (length,)
    full, rest = divmod(length, MAX_SEGMENT)
    return (MAX_SEGMENT,) * full + ((rest,) if rest else ())


def last_segment(length: int) -> int:
    """The length of the last segment of a record of `length` stored bytes
    as ETAPE writes it: the previous length the next record carries."""
    if length <= MAX_SEGMENT:
        return length
    return length % MAX_SEGMENT or MAX_SEGMENT


def _write_record(f: BinaryIO, payload, prev_len: int, zlib_flag: int) -> int:
    """One data record: a single segment (NEWREC + ENDREC) up to
    MAX_SEGMENT bytes, else segments of MAX_SEGMENT (design 78).  Returns
    the last segment's length, the next record's prev_len."""
    length = len(payload)
    if length > MAX_RECORD:
        raise ValueError(f'AWS block of {length} bytes: at most {MAX_RECORD}')
    if length <= MAX_SEGMENT:
        f.write(pack_header(length, prev_len, AWS_DATA_SINGLE | zlib_flag))
        f.write(payload)
        return length
    view = memoryview(payload)
    at = 0
    while at < length:
        size = min(MAX_SEGMENT, length - at)
        flags = zlib_flag | (AWS_NEWREC if at == 0 else 0) | (
            AWS_ENDREC if at + size == length else 0)
        f.write(pack_header(size, prev_len, flags))
        f.write(view[at:at + size])
        prev_len = size
        at += size
    return prev_len


def write_data_block(f: BinaryIO, data: bytes, prev_len: int) -> int:
    """
    Write a data record: one segment (NEWREC + ENDREC) as always for a
    block of up to MAX_SEGMENT bytes, several for a longer one (design 78).

    Args:
        f:        Binary file-like object open for writing.
        data:     Block data bytes.
        prev_len: Length of the previous segment (0 for first block).

    Returns:
        The length of its last segment (for the next record's prev_len);
        for a single segment, the length of this block.
    """
    return _write_record(f, data, prev_len, 0)


def write_compressed_block(f: BinaryIO, stored: bytes, prev_len: int) -> int:
    """Write one block as its zlib stream (AWS_DATA_ZLIB), in segments
    with ZLIB on each when the stream is longer than MAX_SEGMENT.

    Returns the last segment's length: the next record's prev_len is what
    is on disk, as for any record.
    """
    return _write_record(f, stored, prev_len, AWS_ZLIB)


def is_compressed(flags: int) -> bool:
    """True if the record holds the zlib stream of its block."""
    return bool(flags & AWS_ZLIB)


def expand(stored, maximum: int = MAX_RECORD) -> bytes:
    """The block a compressed record holds.

    ValueError unless it is one complete zlib stream (its Adler-32 checked
    by zlib) of 1..maximum bytes (by default MAX_RECORD, the longest
    block of any image) with nothing after it: a damaged image is refused,
    never read as other data.
    """
    inflater = zlib.decompressobj()
    try:
        data = inflater.decompress(stored, maximum + 1)
    except zlib.error as exc:
        raise ValueError(f'Corrupt compressed block: {exc}') from exc
    # FD2 (08-10): the reason names the condition, so a refused stream
    # says whether it ended early, overflowed or carried bytes after it.
    if inflater.unconsumed_tail or len(data) > maximum:
        reason = f'oversized (more than {maximum} bytes)'
    elif not inflater.eof:
        reason = f'incomplete (no end after {len(data)} bytes)'
    elif inflater.unused_data:
        reason = (f'trailing data ({len(inflater.unused_data)} bytes after '
                  f'the stream of {len(data)} bytes)')
    elif not data:
        reason = 'empty'
    else:
        return data
    raise ValueError(f'Corrupt compressed block: {reason}')


def write_tape_mark(f: BinaryIO, prev_len: int) -> int:
    """
    Write a tape mark record.

    Args:
        f:        Binary file-like object open for writing.
        prev_len: Length of the previous block (for backspace).

    Returns:
        0 (tape marks have no data).
    """
    f.write(pack_header(0, prev_len, AWS_TM))
    return 0


def read_record(f: BinaryIO) -> Tuple[int, int, int, bytes]:
    """
    Read one record from the tape file.

    Args:
        f: Binary file-like object open for reading.

    Returns:
        (cur_len, prev_len, flags, data). data is empty for tape marks.

    Raises:
        EOFError: At end of file (clean end).
        ValueError: On truncated header or truncated data.
    """
    header = f.read(HEADER_SIZE)
    if len(header) == 0:
        raise EOFError("End of tape file")
    if len(header) < HEADER_SIZE:
        raise ValueError(f"Truncated AWS header: {len(header)} bytes")
    cur_len, prev_len, flags = unpack_header(header)
    if cur_len > 0:
        data = f.read(cur_len)
        if len(data) < cur_len:
            raise ValueError(f"Truncated data: expected {cur_len}, got {len(data)}")
    else:
        data = b''
    return cur_len, prev_len, flags, data


class DamagedRecord(ValueError):
    """Design 78: segments that do not make one record (a segment without
    NEWREC to start it, NEWREC or a tape mark inside one, ZLIB on some of
    its segments only, an empty segment, a previous length that is not
    the segment before, no ENDREC before the end, more than MAX_RECORD
    bytes): a damaged image, never read as other data."""


class Record(NamedTuple):
    """One record of an image (design 78): a block or a tape mark, of one
    segment or several.  flags: as one segment would carry it (AWS_TM,
    AWS_DATA_SINGLE or AWS_DATA_ZLIB; a single segment keeps its own);
    prev_len: its first segment's previous length; data: its bytes as
    stored (the zlib stream of a compressed one), the segments joined;
    segments: each segment's length."""
    flags: int
    prev_len: int
    data: bytes
    segments: Tuple[int, ...]

    @property
    def length(self) -> int:
        return len(self.data)

    @property
    def last(self) -> int:
        """Its last segment's length: the next record's previous length."""
        return self.segments[-1]


def read_block(f: BinaryIO, maximum: int = MAX_RECORD) -> Record:
    """Read one record (design 78): a single segment as read_record reads
    it (its flags as they are), or the segments of one block from its
    NEWREC to its ENDREC, joined.  EOFError at the clean end of the file;
    ValueError on a truncated header or data (as read_record); DamagedRecord
    on segments that do not make one record (see DamagedRecord).  A
    record's own previous lengths are checked; the one before its first
    segment is the caller's (the AWS chain between records)."""
    cur_len, prev_len, flags, data = read_record(f)
    if flags & AWS_TM or (flags & AWS_DATA_SINGLE) == AWS_DATA_SINGLE:
        return Record(flags, prev_len, data, (cur_len,))
    if not flags & AWS_NEWREC or flags & ~AWS_SEGMENT_FLAGS or not cur_len:
        raise DamagedRecord('segment outside a record')
    pieces, segments, zlib_flag = [data], [cur_len], flags & AWS_ZLIB
    total, previous = cur_len, cur_len
    while not flags & AWS_ENDREC:
        try:
            cur_len, prev, flags, data = read_record(f)
        except EOFError:
            raise DamagedRecord('record without ENDREC') from None
        if flags & ~AWS_SEGMENT_FLAGS or flags & AWS_NEWREC:
            raise DamagedRecord('NEWREC or tape mark inside a record')
        if (flags & AWS_ZLIB) != zlib_flag:
            raise DamagedRecord('ZLIB on some segments of a record only')
        if not cur_len or prev != previous:
            raise DamagedRecord('empty segment or wrong previous length in a record')
        total += cur_len
        if total > maximum:
            raise DamagedRecord(f'record longer than {maximum} bytes')
        pieces.append(data)
        segments.append(cur_len)
        previous = cur_len
    return Record(AWS_DATA_SINGLE | zlib_flag, prev_len, b''.join(pieces), tuple(segments))


def record_layout(buffer, start: int, end: int) -> Tuple[int, int, int]:
    """(stored bytes, segments, last segment's length) of the one record
    serialized in buffer[start:end] (design 78: its headers walked)."""
    stored = segments = last = 0
    at = start
    while at < end:
        last = buffer[at] | buffer[at + 1] << 8
        stored += last
        segments += 1
        at += HEADER_SIZE + last
    if at != end or not segments:
        raise ValueError('not one serialized AWS record')
    return stored, segments, last


def join_segments(buffer, segments: int) -> bytes:
    """The payload of a record of `segments` segments serialized at the
    start of buffer (its headers dropped, the segments joined)."""
    view = memoryview(buffer)
    pieces, at = [], 0
    for _ in range(segments):
        length = view[at] | view[at + 1] << 8
        pieces.append(view[at + HEADER_SIZE:at + HEADER_SIZE + length])
        at += HEADER_SIZE + length
    return b''.join(pieces)


class ImageReader:
    """Read-only file view over a whole AWS image already in memory.

    read() returns zero-copy memoryview slices, so the blocks of a loaded
    tape share one buffer. T82: one 25 KB allocation per block made the
    release of a 257 MB tape cost 3-12 s of Windows heap work.
    """

    def __init__(self, image: bytes):
        self._view = memoryview(image)
        self._position = 0

    def tell(self) -> int:
        return self._position

    def seek(self, position: int) -> int:
        self._position = position
        return position

    def read(self, size: int = -1) -> memoryview:
        end = len(self._view)
        if size >= 0:
            end = min(end, self._position + size)
        piece = self._view[self._position:end]
        self._position = end
        return piece


def consume_scratch_trailer(f: BinaryIO, record_offset: int,
                            previous_flags: int | None) -> bool:
    """Accept the exact hardware-template trailer after a final tape mark."""
    if previous_flags != AWS_TM:
        return False
    f.seek(record_offset)
    return f.read() == AWS_SCRATCH_TRAILER


def is_tape_mark(flags: int) -> bool:
    """True if the flags indicate a tape mark."""
    return bool(flags & AWS_TM)


def is_new_record(flags: int) -> bool:
    """True if this record starts a new logical record (BOR)."""
    return bool(flags & AWS_NEWREC)


def is_end_record(flags: int) -> bool:
    """True if this record ends a logical record (EOR)."""
    return bool(flags & AWS_ENDREC)
