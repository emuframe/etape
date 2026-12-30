"""
tape_init — SL scratch tape initialization.

Produces IBM Standard Label scratch tape files that are byte-identical
to the output of IBM's tape initialization utility. The format is
derived from IBM documentation for tape volume initialization.

A canonical SL scratch tape consists of exactly 3 AWS records followed
by a single trailing marker byte:

    +--------+---------------------------------+-----------+
    | Offset | Contents                        | Size      |
    +========+=================================+===========+
    | 0      | VOL1 AWS record header          | 6 B       |
    |        |   cur_len=80, prev_len=0,       |           |
    |        |   flags=0x00A0 (NEWREC+ENDREC)  |           |
    +--------+---------------------------------+-----------+
    | 6      | 'VOL1' in EBCDIC                | 4 B       |
    +--------+---------------------------------+-----------+
    | 10     | volser in EBCDIC (6 chars)      | 6 B       |
    +--------+---------------------------------+-----------+
    | 16     | VOL1 filler: 70 × EBCDIC space  | 70 B      |
    +--------+---------------------------------+-----------+
    | 86     | HDR1 AWS record header          | 6 B       |
    |        |   cur_len=80, prev_len=80,      |           |
    |        |   flags=0x00A0 (NEWREC+ENDREC)  |           |
    +--------+---------------------------------+-----------+
    | 92     | 'HDR1' in EBCDIC                | 4 B       |
    +--------+---------------------------------+-----------+
    | 96     | HDR1 body: 76 × EBCDIC '0'      | 76 B      |
    +--------+---------------------------------+-----------+
    | 172    | TM AWS record header            | 6 B       |
    |        |   cur_len=0, prev_len=80,       |           |
    |        |   flags=0x0040 (TAPEMARK)       |           |
    +--------+---------------------------------+-----------+
    | 178    | Trailing marker byte (0x0A)     | 1 B       |
    +--------+---------------------------------+-----------+
    Total: 179 bytes

Notes on the format (all per IBM documentation):

1. VOL1 is a standard IBM Standard Label with 'VOL1' + volser and the
   remaining 70 bytes as EBCDIC space (0x40). Byte 79 (the last) is
   BLANK for IBM Standard Labels — ISO/ANSI labels would have '3' or
   '4' there.

2. HDR1 is a "dummy" scratch label: 'HDR1' followed by 76 bytes of
   EBCDIC '0' (0xF0). The volser is NOT embedded in HDR1 — only in
   VOL1. IFG0196N recognizes this zero-filled HDR1 as a scratch label
   and accepts the tape for overwrite.

3. TM is a 6-byte AWS record header with cur_len=0 and
   flags=0x0040 (TAPEMARK). No data follows the header.

4. The trailing byte 0x0A is stored in the IBM reference template
   immediately after the TM header. It sits outside the AWS container
   format proper: parsers that use aws_format.read_record will see a
   clean EOF after the TM, plus a benign ValueError on the 1-byte tail
   that signals "this is a scratch tape produced by the IBM utility".
   We include it for byte-parity with the IBM reference so any
   byte-level comparison against a ground-truth tape matches exactly.

Drive-agnostic: same format works for 3480, 3490, 3590, 3592. The
drive and media type are DFRMM/SMS properties, not tape content.

Uses Python's built-in 'cp037' codec (IBM US EBCDIC) for ASCII→EBCDIC
translation.
"""

import io
from pathlib import Path
from typing import Union

import aws_format
import per_drive_fence
import per_drive_reading as reading

# IBM z/OS volser character set: strictly uppercase A-Z and digits 0-9.
# Python's str.isalnum() accepts Unicode letters (e.g. 'Ñ'.isalnum() is True)
# which would then crash inside cp037.encode(). We enforce the strict set
# here so the error is raised at the validation gate, not deep in the codec.
_VOLSER_CHARS = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789')

# Trailing marker byte written immediately after the TM record to match
# the byte-for-byte layout of the IBM reference template. Not part of
# the AWS container format proper — see module docstring point 4.
_TRAILING_MARKER = b'\x0a'


def _to_ebcdic(text: str) -> bytes:
    """Translate ASCII string to EBCDIC bytes (IBM code page 037)."""
    return text.encode('cp037')


def _validate_volser(volser: str) -> None:
    """
    Verify a volser is exactly 6 uppercase alphanumeric characters.

    IBM z/OS volume serial numbers are A-Z and 0-9 only, always
    uppercase. This matches the 6-byte EBCDIC field in VOL1 labels
    and the behavior of real tape hardware.

    Raises:
        ValueError: If volser is not exactly 6 chars, or contains
            any character outside A-Z 0-9 (e.g. lowercase letters,
            punctuation, Unicode letters).
    """
    if len(volser) != 6:
        raise ValueError(f"volser must be exactly 6 chars, got {len(volser)!r}")
    if not all(c in _VOLSER_CHARS for c in volser):
        raise ValueError(
            f"volser must be uppercase A-Z 0-9 only, got {volser!r}"
        )


def build_vol1(volser: str) -> bytes:
    """
    Build an 80-byte IBM SL VOL1 label in EBCDIC.

    Per IBM documentation, byte 79 is BLANK for IBM Standard Labels
    (ISO/ANSI labels would have '3' or '4' there).

    Layout (all EBCDIC):

        bytes 0-3:  'VOL1'
        bytes 4-9:  volser
        bytes 10-79: 70 × space (0x40)

    Args:
        volser: 6-character volume serial (uppercase A-Z 0-9 only).
            No lowercase, no special chars, no silent uppercasing.

    Returns:
        80-byte EBCDIC label.

    Raises:
        ValueError: If volser is not exactly 6 chars or contains
            any character outside A-Z 0-9.
    """
    _validate_volser(volser)
    label = (
        'VOL1'          # 0-3:  label ID
        + volser        # 4-9:  volume serial number
        + ' ' * 70      # 10-79: filler (70 bytes of EBCDIC space)
    )
    assert len(label) == 80, f"VOL1 length wrong: {len(label)}"
    return _to_ebcdic(label)


def build_hdr1_dummy() -> bytes:
    """
    Build an 80-byte dummy HDR1 label for a scratch tape in EBCDIC.

    Per IBM documentation, the scratch dummy HDR1 is 'HDR1' followed
    by 76 bytes of EBCDIC '0' (0xF0). The volser is NOT embedded in
    HDR1 — only VOL1 carries it. IFG0196N treats this zero-filled
    HDR1 as "this tape is available for scratch writes".

    Layout (all EBCDIC):

        bytes 0-3:  'HDR1'          (0xc8 0xc4 0xd9 0xf1)
        bytes 4-79: 76 × '0'         (0xf0 repeated)

    Returns:
        80-byte EBCDIC label. Deterministic — same output every call.
    """
    return b'\xc8\xc4\xd9\xf1' + b'\xf0' * 76


def scratch_image(volser: str) -> bytes:
    """The whole scratch tape file, as write_scratch_tape writes it."""
    image = io.BytesIO()
    prev_len = aws_format.write_data_block(image, build_vol1(volser), 0)        # VOL1
    prev_len = aws_format.write_data_block(image, build_hdr1_dummy(), prev_len) # HDR1 dummy
    aws_format.write_tape_mark(image, prev_len)                                 # TM
    image.write(_TRAILING_MARKER)                                               # 0x0A tail
    return image.getvalue()


def is_scratch_image(path: Union[str, Path], volser: str) -> bool:
    """The file is that blank tape, byte by byte: nothing was written on it."""
    blank = scratch_image(volser)
    with reading.open_read(path) as f:
        return f.read(len(blank) + 1) == blank


def write_scratch_tape(path: Union[str, Path], volser: str,
                       overwrite: bool = False) -> None:
    """
    Create an SL scratch tape file byte-identical to the IBM reference.

    The produced file is exactly what an IBM tape initialization utility
    writes to a physical cartridge when preparing a fresh scratch tape.
    See the module docstring for the full byte layout table.

    Structure (3 AWS records + 1 trailing marker byte = 179 bytes total):

        [AWS header 6B][VOL1 80B: 'VOL1' + volser + 70 spaces]
        [AWS header 6B][HDR1 80B: 'HDR1' + 76 × '0']
        [AWS TM header 6B]
        [0x0A trailing marker 1B]

    Args:
        path:      Output file path (e.g. 'tapes/ET0640.aws').
        volser:    6-character volume serial (uppercase A-Z 0-9 only).
        overwrite: If False (default), raise FileExistsError if path
                   exists.

    Raises:
        FileExistsError: If path exists and overwrite=False.
        ValueError:      If volser is invalid.
    """
    from per_drive_durability import present        # it imports aws_format, as this one
    p = Path(path)
    if not overwrite and present(p):
        raise FileExistsError(f"{p} already exists (use overwrite=True)")
    # In a file of its own, renamed: an open that a silent file server does
    # when the folder is another server's empties no tape of that one.
    per_drive_fence.write_atomic(p, scratch_image(volser))
