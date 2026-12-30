#!/usr/bin/env python3
"""
tape_inspect.py — AWS Tape Inspector for ETAPE

Dumps the contents of an AWS tape file block by block.
Shows hex + EBCDIC decode for each block.
Useful for verifying tape contents after z/OS writes.

Usage:
  python tape_inspect.py tapes/ET0610.aws
  python tape_inspect.py tapes/ET0610.aws --blocks 0-5
  python tape_inspect.py tapes/ET0610.aws --labels
  python tape_inspect.py tapes/ET0610.aws --hex
"""

import argparse
from pathlib import Path

import aws_format
import per_drive_reading as reading

# EBCDIC to ASCII
EBCDIC_TO_ASCII = bytes([
    0x00,0x01,0x02,0x03,0x1a,0x09,0x1a,0x7f,0x1a,0x1a,0x1a,0x0b,0x0c,0x0d,0x0e,0x0f,
    0x10,0x11,0x12,0x13,0x1a,0x0a,0x08,0x1a,0x18,0x19,0x1a,0x1a,0x1c,0x1d,0x1e,0x1f,
    0x1a,0x1a,0x1c,0x1a,0x1a,0x0a,0x17,0x1b,0x1a,0x1a,0x1a,0x1a,0x1a,0x05,0x06,0x07,
    0x1a,0x1a,0x16,0x1a,0x1a,0x1e,0x1a,0x04,0x1a,0x1a,0x1a,0x1a,0x14,0x15,0x1a,0x1a,
    0x20,0xa6,0xe1,0x80,0xeb,0x90,0x9f,0xe2,0xab,0x8b,0x9b,0x2e,0x3c,0x28,0x2b,0x7c,
    0x26,0xa9,0xaa,0x9c,0xdb,0xa5,0x99,0xe3,0xa8,0x9e,0x21,0x24,0x2a,0x29,0x3b,0x5e,
    0x2d,0x2f,0xdf,0xdc,0x9a,0xdd,0xde,0x98,0x9d,0xac,0xba,0x2c,0x25,0x5f,0x3e,0x3f,
    0xd7,0x88,0x94,0xb0,0xb1,0xb2,0xfc,0xd6,0xfb,0x60,0x3a,0x23,0x40,0x27,0x3d,0x22,
    0xf8,0x61,0x62,0x63,0x64,0x65,0x66,0x67,0x68,0x69,0x96,0xa4,0xf3,0xaf,0xae,0xc5,
    0x8c,0x6a,0x6b,0x6c,0x6d,0x6e,0x6f,0x70,0x71,0x72,0x97,0x87,0xce,0x93,0xf1,0xfe,
    0xc8,0x7e,0x73,0x74,0x75,0x76,0x77,0x78,0x79,0x7a,0xef,0xc0,0xda,0x5b,0xf2,0xf9,
    0xb5,0xb6,0xfd,0xb7,0xb8,0xb9,0xe6,0xbb,0xbc,0xbd,0x8d,0xd9,0xbf,0x5d,0xd8,0xc4,
    0x7b,0x41,0x42,0x43,0x44,0x45,0x46,0x47,0x48,0x49,0xcb,0xca,0xbe,0xe8,0xec,0xed,
    0x7d,0x4a,0x4b,0x4c,0x4d,0x4e,0x4f,0x50,0x51,0x52,0xa1,0xad,0xf5,0xf4,0xa3,0x8f,
    0x5c,0xe7,0x53,0x54,0x55,0x56,0x57,0x58,0x59,0x5a,0xa0,0x85,0x8e,0xe9,0xe4,0xd1,
    0x30,0x31,0x32,0x33,0x34,0x35,0x36,0x37,0x38,0x39,0xb3,0xf7,0xf0,0xfa,0xa2,0xff
])

LABEL_IDS = {b'\xe5\xd6\xd3\xf1': 'VOL1', b'\xc8\xc4\xd9\xf1': 'HDR1',
             b'\xc8\xc4\xd9\xf2': 'HDR2', b'\xc5\xd6\xc6\xf1': 'EOF1',
             b'\xc5\xd6\xc6\xf2': 'EOF2', b'\xe4\xc8\xd3\xf1': 'UHL1',
             b'\xe4\xe3\xd3\xf1': 'UTL1'}


def ebcdic_to_ascii(data: bytes) -> str:
    return ''.join(chr(EBCDIC_TO_ASCII[b]) if 0x20 <= EBCDIC_TO_ASCII[b] < 0x7f
                   else '.' for b in data)


def format_hex(data: bytes, width: int = 16) -> str:
    lines = []
    for off in range(0, len(data), width):
        chunk = data[off:off+width]
        hx = ' '.join(f'{b:02X}' for b in chunk)
        asc = ebcdic_to_ascii(chunk)
        lines.append(f'  {off:04X}  {hx:<{width*3}}  |{asc}|')
    return '\n'.join(lines)


def decode_label(data: bytes) -> dict:
    """Decode an 80-byte SL tape label."""
    if len(data) < 80:
        return {}
    label_id = ebcdic_to_ascii(data[0:4])
    info = {'type': label_id}
    if label_id == 'VOL1':
        info['volser'] = ebcdic_to_ascii(data[4:10]).strip()
        info['owner'] = ebcdic_to_ascii(data[37:51]).strip()
        info['version'] = ebcdic_to_ascii(data[79:80])
    elif label_id in ('HDR1', 'EOF1'):
        info['dsname'] = ebcdic_to_ascii(data[4:21]).strip()
        info['volser'] = ebcdic_to_ascii(data[21:27]).strip()
        info['volseq'] = ebcdic_to_ascii(data[27:31]).strip()
        info['dsseq'] = ebcdic_to_ascii(data[31:35]).strip()
        info['genno'] = ebcdic_to_ascii(data[35:39]).strip()
        info['credt'] = ebcdic_to_ascii(data[41:47]).strip()
        info['expdt'] = ebcdic_to_ascii(data[47:53]).strip()
        info['blkcount'] = ebcdic_to_ascii(data[54:60]).strip()
        info['syscode'] = ebcdic_to_ascii(data[60:73]).strip()
    elif label_id in ('HDR2', 'EOF2'):
        info['recfm'] = ebcdic_to_ascii(data[4:5])
        info['blksize'] = ebcdic_to_ascii(data[5:10]).strip()
        info['lrecl'] = ebcdic_to_ascii(data[10:15]).strip()
        info['jobname'] = ebcdic_to_ascii(data[17:25]).strip()
    return info


def inspect_tape(filepath: str, block_range=None, labels_only=False,
                 show_hex=False):
    path = Path(filepath)
    if not path.exists():
        print(f"Error: {filepath} not found")
        return

    print(f"\n{'='*70}")
    print(f"AWS Tape: {path.name}  ({path.stat().st_size} bytes)")
    print(f"{'='*70}")

    block_num = 0
    total_data = 0
    total_tms = 0

    start, end = 0, 99999
    if block_range:
        parts = block_range.split('-')
        start = int(parts[0])
        end = int(parts[1]) if len(parts) > 1 else start

    with reading.open_read(path) as f:
        while True:
            try:
                # Design 78: one block, of one segment or several.
                record = aws_format.read_block(f)
            except EOFError:
                break  # Clean end of tape file
            except ValueError as e:
                # File-level diagnostic, not a block-level warning — de-indent
                # and leading newline so it visually separates from the last
                # successfully-decoded block. HD0562 trips this with its
                # benign 1-byte tail after the last tape mark.
                print(f"\nNote: {e} (tail bytes after last record)")
                break
            curr_block_len, prev_block_len = record.length, record.prev_len
            flags, data = record.flags, record.data

            flag_str = []
            if len(record.segments) > 1:
                flag_str.append(f'SEGMENTS({len(record.segments)})')
            if aws_format.is_new_record(flags):
                flag_str.append('NEWREC')
            if aws_format.is_tape_mark(flags):
                flag_str.append('TM')
            if aws_format.is_end_record(flags):
                flag_str.append('ENDREC')
            if aws_format.is_compressed(flags):
                # P16a (design 29): show the block, not its zlib stream.
                flag_str.append(f'ZLIB({curr_block_len})')
                data = aws_format.expand(data)
                curr_block_len = len(data)

            in_range = start <= block_num <= end

            if aws_format.is_tape_mark(flags):
                total_tms += 1
                if in_range and not labels_only:
                    print(f"\nBlock {block_num:4d}: *** TAPE MARK ***"
                          f"  (prev={prev_block_len})")
            elif curr_block_len > 0:
                total_data += len(data)

                # Check if this is a label
                is_label = len(data) == 80 and data[:4] in LABEL_IDS
                label_info = decode_label(data) if is_label else None

                if in_range:
                    if labels_only and not is_label:
                        block_num += 1
                        continue

                    flags_s = '+'.join(flag_str) if flag_str else '-'
                    print(f"\nBlock {block_num:4d}: {curr_block_len:6d} bytes"
                          f"  flags={flags_s}  prev={prev_block_len}")

                    if label_info:
                        ltype = label_info.pop('type')
                        print(f"  LABEL: {ltype}")
                        for k, v in label_info.items():
                            print(f"    {k}: {v}")

                    if show_hex or (is_label and not show_hex):
                        print(format_hex(data))
                    elif not is_label:
                        # Show first 32 bytes preview
                        preview = data[:32]
                        hx = ' '.join(f'{b:02X}' for b in preview)
                        asc = ebcdic_to_ascii(preview)
                        dots = '...' if len(data) > 32 else ''
                        print(f"  {hx}{dots}")
                        print(f"  |{asc}|{dots}")

            block_num += 1

    print(f"\n{'='*70}")
    print(f"Summary: {block_num} blocks, {total_tms} tape marks, "
          f"{total_data:,} bytes data")
    print(f"{'='*70}\n")


def main():
    parser = argparse.ArgumentParser(
        description='ETAPE AWS Tape Inspector',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s tapes/ET0610.aws              Show all blocks
  %(prog)s tapes/ET0610.aws --labels     Show only labels
  %(prog)s tapes/ET0610.aws --blocks 0-5 Show blocks 0-5
  %(prog)s tapes/ET0610.aws --hex        Full hex dump
""")
    parser.add_argument('file', help='AWS tape file to inspect')
    parser.add_argument('--blocks', '-b', help='Block range (e.g., 0-5)')
    parser.add_argument('--labels', '-l', action='store_true',
                        help='Show only label blocks (VOL1/HDR1/etc)')
    parser.add_argument('--hex', '-x', action='store_true',
                        help='Full hex dump of all blocks')
    args = parser.parse_args()

    inspect_tape(args.file, block_range=args.blocks,
                 labels_only=args.labels, show_hex=args.hex)


if __name__ == '__main__':
    main()
