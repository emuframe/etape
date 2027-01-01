"""Absolute fetch: no consumer cursor updates or implicit EOT record."""
import struct

import per_drive_progress as progress
from per_drive_protocol import COMPRESSED, SMALL_BLOCK, BlockTooLarge


def validate_request(base, count, limit):
    if (type(base) is not int or not 0 <= base <= 0xffffffff or
            type(count) is not int or not 1 <= count <= 2048 or
            type(limit) is not int or not 65552 <= limit <= 524288):
        raise ValueError('Invalid absolute window request')


def encode_window(blocks, base, count, limit, zlib=False, max_block=SMALL_BLOCK):
    """P16b (design 29.4.2): to a session that accepted CAP_ZREAD a block
    kept compressed (TapeBlock.stored) goes as it is: length COMPRESSED +
    stored, the logical length, the zlib stream.  The limit still counts
    what the entry takes in the client's window (logical bytes) and the
    payload never passes it either.

    Design 78 (D67, #297): max_block, the longest block this session takes
    (65535 without CAP_BIGBLK).  The window ends before a longer block; if
    that block is the first one asked for, BlockTooLarge (nothing has been
    read: the client refuses it as a real drive's unreadable block).  So
    does a first block longer than 65535 that does not fit in the limit
    (the most a window carries, 524,288, fits a 262,144-byte block)."""
    validate_request(base, count, limit)
    # Header and data pieces go straight into one join: no per-entry copy.
    pieces, count_out, size, carried = [b''], 0, 12, 0
    for block in blocks[base:base+count]:
        # P17a: the logical length without expanding; the data only when
        # the entry goes as it is (a ZREAD session takes the stream).
        logical = 0 if block.is_tapemark else block.length
        if not block.is_tapemark and not 1 <= logical <= max_block:
            if logical > max_block:
                if count_out:
                    break
                raise BlockTooLarge(f'BLOCK OF {logical} BYTES: THIS SESSION TAKES '
                                    f'AT MOST {max_block}')
            raise ValueError('Invalid AWS window block')
        stored = block.stored if zlib and not block.is_tapemark else None
        cost = 5 + logical if not stored else max(5 + logical, 9 + len(stored))
        if size + cost > limit:
            if not count_out and logical > SMALL_BLOCK:
                raise BlockTooLarge(f'BLOCK OF {logical} BYTES: WINDOW LIMIT {limit} '
                                    f'TOO SMALL')
            break
        if stored:
            pieces.append(struct.pack('!BII', 0, COMPRESSED | len(stored), logical))
            pieces.append(stored)
        else:
            data = b'' if block.is_tapemark else block.data
            pieces.append(struct.pack('!BI', int(block.is_tapemark), len(data)))
            pieces.append(data)
        count_out += 1
        size += cost
        carried += logical
    pieces[0] = struct.pack('!III', base, len(blocks), count_out)
    progress.carried(carried, count_out)
    return b''.join(pieces)
