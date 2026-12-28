#!/usr/bin/env python3
"""
ETAPE AWS tape image helpers (Emuframe Tape Server).

What the ETP2 server (per_drive_server.py) takes from this module, through
per_drive_store and per_drive_labels:
  AWSTape          a tape image in AWS format: load/open_indexed, the
                   absolute write (write_entries_at) and file spacing
                   (forward/backward_space_file_from) primitives and the
                   canonical block serialiser (_write_blocks).
  TapeBlock        one block or tape mark (kept compressed as its image has
                   it, P16a/P17a).
  ascii_to_ebcdic  with its table.
Importing it also sets the root logging format (logging.basicConfig) that
the server's log lines use.

AWS Format (canonical, per aws_format module):
  Each block has a 6-byte header (little-endian):
    - 2 bytes: Current block length  (offset 0)
    - 2 bytes: Previous block length (offset 2)
    - 2 bytes: Flags (offset 4)
      0x0080 = NEWREC (new record / segment start)
      0x0040 = TAPEMARK
      0x0020 = ENDREC (end of record)
      0x00A0 = NEWREC | ENDREC = single-block record
  No EOT record — end of file signals end of tape.

The pre-ETP2 listener that lived here (ETAPEServer and TapeLibrary, its
EBCDIC command set, response builders, console and AWSTape's members only it
used) was retired on 2026-10-31 (dead-code cleanup, batch Python B4); it
stays in the git history.  On 2026-11-01 (batch B6) went the members that
only the sequential orders retired in B5 reached: the cursor reads, writes,
locate and spacing (read_block, write_block, locate_block, rewind, ...),
the 3480 block ID encoding and the state nothing reads any more
(last_access, last_logical_id/last_physical_id, load_failed).  The tape
server is per_drive_server.py.
"""

import logging
from pathlib import Path
from typing import Optional, Tuple, List

import aws_format
from per_drive_durability import absent
from per_drive_listing import prefix_names

# ASCII -> EBCDIC conversion table
ASCII_TO_EBCDIC = bytes([
    0x00,0x01,0x02,0x03,0x37,0x2d,0x2e,0x2f,0x16,0x05,0x25,0x0b,0x0c,0x0d,0x0e,0x0f,
    0x10,0x11,0x12,0x13,0x3c,0x3d,0x32,0x26,0x18,0x19,0x3f,0x27,0x22,0x1d,0x35,0x1f,
    0x40,0x5a,0x7f,0x7b,0x5b,0x6c,0x50,0x7d,0x4d,0x5d,0x5c,0x4e,0x6b,0x60,0x4b,0x61,
    0xf0,0xf1,0xf2,0xf3,0xf4,0xf5,0xf6,0xf7,0xf8,0xf9,0x7a,0x5e,0x4c,0x7e,0x6e,0x6f,
    0x7c,0xc1,0xc2,0xc3,0xc4,0xc5,0xc6,0xc7,0xc8,0xc9,0xd1,0xd2,0xd3,0xd4,0xd5,0xd6,
    0xd7,0xd8,0xd9,0xe2,0xe3,0xe4,0xe5,0xe6,0xe7,0xe8,0xe9,0xad,0xe0,0xbd,0x5f,0x6d,
    0x79,0x81,0x82,0x83,0x84,0x85,0x86,0x87,0x88,0x89,0x91,0x92,0x93,0x94,0x95,0x96,
    0x97,0x98,0x99,0xa2,0xa3,0xa4,0xa5,0xa6,0xa7,0xa8,0xa9,0xc0,0x4f,0xd0,0xa1,0x07,
    0x43,0x20,0x21,0x1c,0x23,0xeb,0x24,0x9b,0x71,0x28,0x38,0x49,0x90,0xba,0xec,0xdf,
    0x45,0x29,0x2a,0x9d,0x72,0x2b,0x8a,0x9a,0x67,0x56,0x64,0x4a,0x53,0x68,0x59,0x46,
    0xea,0xda,0x2c,0xde,0x8b,0x55,0x41,0xfe,0x58,0x51,0x52,0x48,0x69,0xdb,0x8e,0x8d,
    0x73,0x74,0x75,0xfa,0x15,0xb0,0xb1,0xb3,0xb4,0xb5,0x6a,0xb7,0xb8,0xb9,0xcc,0xbc,
    0xab,0x3e,0x3b,0x0a,0xbf,0x8f,0x3a,0x14,0xa0,0x17,0xcb,0xca,0x1a,0x1b,0x9c,0x04,
    0x34,0xef,0x1e,0x00,0x00,0x00,0xfa,0x00,0xbe,0x00,0x00,0x00,0xcd,0xee,0x00,0x42,
    0x00,0x00,0x00,0x00,0x00,0x00,0xe1,0x00,0xa7,0x00,0x00,0x44,0xcf,0x00,0x00,0x00,
    0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00
])

def ascii_to_ebcdic(data: bytes) -> bytes:
    """Convert ASCII bytes to EBCDIC."""
    return bytes([ASCII_TO_EBCDIC[b] for b in data])


# Logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger('ETAPE')


class TapeBlock:
    """Represents a single block or tapemark on tape."""
    
    def __init__(self, data: bytes = b'', is_tapemark: bool = False, stored=None,
                 length: Optional[int] = None):
        self.is_tapemark = is_tapemark
        # P16a (design 29): how the block is on disk.  None: never written
        # by a compressing sync (kept as it is); b'': decided, as it is;
        # otherwise the exact zlib payload, re-serialised as read so that
        # an image's digest never depends on the zlib in use.
        self.stored = stored
        # P17a (design 30.4): a block kept compressed may keep only its
        # stream and its logical length (data None); its data expands when
        # asked, so a mounted tape takes in memory what it takes on disk.
        if data is None:
            if not stored or length is None:
                raise ValueError('a block without its data needs its stream and length')
            self._data = None
            self.length = length
        else:
            self._data = data
            self.length = len(data)

    @property
    def data(self):
        if self._data is None:
            return aws_format.expand(self.stored)
        return self._data

    @data.setter
    def data(self, value):
        self._data = value
        self.length = len(value)

    def drop_data(self) -> None:
        """Keep only the stream (P17a): a compressed block's data expands
        when asked."""
        if self.stored and not self.is_tapemark:
            self._data = None

    def __repr__(self):
        if self.is_tapemark:
            return "<TAPEMARK>"
        return f"<BLOCK {self.length} bytes>"


class AWSTape:
    """
    AWS format virtual tape.

    AWS Header (6 bytes per block, canonical format):
      Offset 0-1: Current block length  (little-endian)
      Offset 2-3: Previous block length (little-endian)
      Offset 4-5: Flags (little-endian)

    Flags (LOW byte of the 2-byte halfword):
      0x0080 = NEWREC (new record / segment start)
      0x0040 = TAPEMARK
      0x0020 = ENDREC (end of record)
      0x00A0 = single-block record (NEWREC | ENDREC)

    See aws_format module for the canonical implementation.
    """
    
    def __init__(self, volser: str, filepath: Path):
        self.volser = volser.upper()
        self.filepath = filepath
        # Set by a refused load: the image is never reloaded or written.
        self.recovery_error: Optional[str] = None
        self.mode = 'R'
        self.position = 0
        self.blocks: List[TapeBlock] = []
        self.persisted_blocks = 0
        self.persisted_prev_len = 0
        self.persisted_size = 0
        self.dirty_from: Optional[int] = None
        self.load_cause: Optional[Exception] = None     # why it was not loaded

    def _pending_rewrite_error(self) -> Optional[str]:
        """Detect preserved rewrite evidence; never promote or remove it.

        This is a fail-closed recovery check, not a cross-process lock.
        """
        try:
            parent = self.filepath.parent
            prefix = f'.{self.volser}.'.casefold()
            # RX (design 36.12): the folder's own search for '.VOLSER.'
            # names (without case), not a listing of the whole folder.
            for found in prefix_names(parent, f'.{self.volser}.'):
                name = found.casefold()
                if name.startswith(prefix) and name.endswith('.pending'):
                    return 'Pending AWS rewrite candidate; inspection required'
        except FileNotFoundError:
            return None
        except OSError as exc:
            self.load_cause = exc
            return 'Cannot inspect AWS rewrite candidates; inspection required'
        return None

    def load(self) -> bool:
        """Load AWS format tape file (canonical format via aws_format module)."""
        if self.recovery_error:
            logger.error(f"Refusing reload of {self.volser}: persistence recovery pending")
            return False
        pending_error = self._pending_rewrite_error()
        if pending_error:
            self.recovery_error = pending_error
            logger.error(f"Refusing load of {self.volser}: {pending_error}")
            return False
        try:
            self.blocks = []
            if absent(self.filepath, self.filepath.parent):     # or an OSError (D206)
                self.persisted_blocks = 0
                self.persisted_prev_len = 0
                self.persisted_size = 0
                self.dirty_from = None
                return True

            load_clean = True
            previous_flags = None
            with open(self.filepath, 'rb') as stream:
                f = aws_format.ImageReader(stream.read())
                while True:
                    record_offset = f.tell()
                    try:
                        # Design 78: one record, its segments joined (a
                        # single segment is the memoryview it always was).
                        record = aws_format.read_block(f)
                    except EOFError:
                        break  # Clean end of tape file
                    except ValueError as e:
                        if aws_format.consume_scratch_trailer(
                                f, record_offset, previous_flags):
                            break
                        # Truncated header or data — stop cleanly, log, don't crash
                        logger.warning(f"Corrupt/truncated block in {self.volser}: {e}")
                        load_clean = False
                        break
                    curr_len, flags, data = record.length, record.flags, record.data

                    if aws_format.is_tape_mark(flags):
                        self.blocks.append(TapeBlock(is_tapemark=True))
                    elif curr_len > 0 and aws_format.is_compressed(flags):
                        # A damaged stream raises ValueError: the load
                        # fails (RECOVERY), never other data.  P17a: each
                        # stream is expanded to check it and to learn its
                        # length, then dropped; the block keeps the stream.
                        logical = len(aws_format.expand(data))
                        self.blocks.append(TapeBlock(data=None, stored=data, length=logical))
                    elif curr_len > 0:
                        self.blocks.append(TapeBlock(data=data))
                    previous_flags = flags
                    # else: zero-length non-TM record — ignore
            stats = self.get_stats()
            self.persisted_blocks = len(self.blocks)
            self.persisted_prev_len = self._last_prev_len()
            self.persisted_size = self.filepath.stat().st_size
            self.dirty_from = None
            if not load_clean:
                self.recovery_error = 'Incomplete AWS image; inspection required'
                logger.error(f"Refusing incomplete AWS image {self.volser}; file preserved")
                return False
            logger.info(f"Loaded AWS tape {self.volser}: {stats['blocks']} blocks, {stats['tapemarks']} tapemarks")
            return True

        except Exception as e:
            self.load_cause = e
            self.recovery_error = 'AWS load failed; inspection required'
            logger.error(f"Error loading AWS tape {self.volser}: {e}")
            return False
    
    def open_indexed(self, evidence: dict, announce: bool = True, index=None) -> bool:
        """D5 (design 39): serve this tape from its file through a block
        index; no block is expanded or kept in memory.  The caller has
        compared the image with its ledger evidence (Ledger.recover).  index:
        a kept one for that evidence (design 39.6); without it the headers
        are walked (records and size checked against the evidence).  Returns
        whether it walked.  aws_index.LoadRefused (ImageMismatch when the
        image is not the evidence's) refuses it, with the same preconditions
        as load()."""
        import aws_index
        if self.recovery_error:
            raise aws_index.LoadRefused('persistence recovery pending')
        pending_error = self._pending_rewrite_error()
        if pending_error:
            self.recovery_error = pending_error
            logger.error(f"Refusing load of {self.volser}: {pending_error}")
            raise aws_index.LoadRefused(pending_error) from self.load_cause
        walked = index is None
        try:
            if walked:
                index = aws_index.scan_index(self.filepath, evidence)
        except aws_index.LoadRefused as exc:
            self.recovery_error = 'AWS load failed; inspection required'
            logger.error(f"Refusing AWS image {self.volser}: {exc}; file preserved")
            raise
        self.blocks = aws_index.IndexedBlocks(self.filepath, index)
        self.persisted_blocks = len(index)
        self.persisted_prev_len = self._last_prev_len()
        self.persisted_size = self.filepath.stat().st_size
        self.dirty_from = None
        if announce:
            tapemarks = self.blocks.tapemarks()
            logger.info(f"Loaded AWS tape {self.volser}: {len(index) - tapemarks} blocks, "
                        f"{tapemarks} tapemarks")
        return walked

    def _last_prev_len(self) -> int:
        if not self.blocks or self.blocks[-1].is_tapemark:
            return 0
        if hasattr(self.blocks, 'last_segment'):
            # D5, design 78: an indexed tape's last record as its file has it.
            return self.blocks.last_segment(len(self.blocks) - 1)
        last = self.blocks[-1]
        # The AWS header's previous length is the record as stored: design
        # 78, its last segment's (the whole record when it is one).
        return aws_format.last_segment(len(last.stored) if last.stored else last.length)

    @staticmethod
    def _write_blocks(f, blocks: List[TapeBlock], prev_len: int,
                      compression=None) -> int:
        """Serialise blocks.  A block already compressed is written as it
        was stored; with an active compression (a durable sync) a block not
        yet decided is compressed when that pays, and the decision is kept
        (P16a, design 29); without one (digests) nothing is decided."""
        decided = []
        for block in blocks:
            if block.is_tapemark:
                aws_format.write_tape_mark(f, prev_len)
                prev_len = 0
            elif block.stored:
                prev_len = aws_format.write_compressed_block(
                    f, block.stored, prev_len)
            else:
                packed = None
                if block.stored is None and compression is not None and compression.active:
                    packed = compression.pack(block.data)
                    decided.append((block, packed))
                if packed:
                    prev_len = aws_format.write_compressed_block(f, packed, prev_len)
                else:
                    prev_len = aws_format.write_data_block(
                        f, block.data, prev_len)
        if decided:
            AWSTape._keep_decisions(decided)
        return prev_len

    @staticmethod
    def _keep_decisions(decided) -> None:
        """Keep each new decision: the compressed payloads in one buffer
        (T82: views, not one live allocation per block), b'' for as is."""
        arena = bytearray()
        places = []
        for block, packed in decided:
            if packed:
                places.append((block, len(arena), len(packed)))
                arena += packed
            else:
                block.stored = b''
        view = memoryview(arena).toreadonly()
        for block, offset, size in places:
            block.stored = view[offset:offset + size]
            block.drop_data()                   # P17a: the stream is enough

    def _mark_dirty(self, position: int):
        if self.dirty_from is None:
            self.dirty_from = position
        else:
            self.dirty_from = min(self.dirty_from, position)

    def write_entries_rejection_reason(
            self, entries: List[Tuple[int, TapeBlock]]) -> Optional[str]:
        """Return the stable reason a write batch cannot be applied, if any."""
        if self.mode == 'R':
            return 'read-only'
        if not entries:
            return 'empty-batch'
        first_pos = entries[0][0]
        if first_pos < 0:
            return 'negative-start'
        if first_pos > len(self.blocks):
            return 'start-after-eot'
        for index, (position, _block) in enumerate(entries):
            if position != first_pos + index:
                return 'noncontiguous'
        return None

    def write_entries_at(self, entries: List[Tuple[int, TapeBlock]]) -> bool:
        """Atomically apply one contiguous, already validated write batch."""
        if self.write_entries_rejection_reason(entries) is not None:
            return False
        first_pos = entries[0][0]

        if hasattr(self.blocks, 'replace_from'):
            # D5: an indexed tape keeps its file; only the tail changes.
            self.blocks.replace_from(first_pos, [block for _, block in entries])
        else:
            self.blocks = self.blocks[:first_pos] + [block for _, block in entries]
        self._mark_dirty(first_pos)
        self.position = first_pos + len(entries)
        return True

    def forward_space_file_from(self, start_pos: int) -> Tuple[bool, int]:
        """Return the position after the next tape mark without moving tape."""
        if start_pos < 0 or start_pos > len(self.blocks):
            raise ValueError("position outside tape")
        if hasattr(self.blocks, 'next_tapemark'):
            # D5: from the index, no block read.
            found = self.blocks.next_tapemark(start_pos)
            return (True, found + 1) if found is not None else (False, len(self.blocks))
        position = start_pos
        while position < len(self.blocks):
            block = self.blocks[position]
            position += 1
            if block.is_tapemark:
                return True, position
        return False, position
    
    def backward_space_file_from(self, start_pos: int) -> Tuple[bool, int]:
        """Return the preceding file-mark position without moving tape."""
        if start_pos < 0 or start_pos > len(self.blocks):
            raise ValueError("position outside tape")
        if start_pos == 0:
            return False, 0
        if hasattr(self.blocks, 'prev_tapemark'):
            # D5: from the index, no block read.
            found = self.blocks.prev_tapemark(start_pos)
            return True, (found if found is not None else 0)
        scan_pos = start_pos - 1
        while scan_pos >= 0:
            if self.blocks[scan_pos].is_tapemark:
                return True, scan_pos
            scan_pos -= 1
        return True, 0
    
    def get_stats(self) -> dict:
        """Get tape statistics."""
        total_bytes = sum(b.length for b in self.blocks if not b.is_tapemark)
        tapemarks = sum(1 for b in self.blocks if b.is_tapemark)
        data_blocks = len(self.blocks) - tapemarks
        
        return {
            'blocks': data_blocks,
            'tapemarks': tapemarks,
            'total_bytes': total_bytes,
            'position': self.position
        }

