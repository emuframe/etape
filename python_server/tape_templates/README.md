# Tape Templates — Format Reference

**Purpose:** Authoritative byte-level reference for the AWS tape format
used by IBM z/OS tape subsystems. Derived from IBM documentation for
tape volume initialization and Standard Label structure.

These files are **ground truth** for the ETAPE project: do not change
their structure, labels or lengths.  They are used to validate the Python
server's AWS format implementation and `tape_inspect.py`'s parser, and are
kept here as a format-verification baseline.  The five data records of
`HD0561` hold neutral sample text (80 bytes each, the same lengths as
written); nothing reads that text.

ETAPE's own tape initialization (`tape_init.py`) produces output that is
byte-identical to these references.

## Files

| File | Size | Description |
|------|------|-------------|
| `HD0561` | 884 B | Full SL dataset from real hardware. Layout: `VOL1 + HDR1 + HDR2 + TM + 5×data + TM + EOF1 + EOF2 + TM + TM`. Contains the canonical single-dataset/single-volume SL structure per IBM documentation. |
| `HD0562` | 179 B | Initialized scratch tape. Layout: `VOL1 + HDR1 (zero-filled) + TM + trailing 0x0A`. The internal volser is `HD0561` (file was produced by initializing volser HD0561 and then re-used as the scratch reference). This is the byte-exact format used by IBM z/OS scratch tape initialization. |

## Canonical AWS record header (verified against HD0561)

```
offset 0: cur_len   (2 bytes LE)
offset 2: prev_len  (2 bytes LE)
offset 4: flags     (2 bytes LE)
offset 6: data      (cur_len bytes, EBCDIC)
```

Flag byte (low byte of the halfword at offset 4):

| Bit | Hex | Meaning |
|-----|-----|---------|
| 0x80 | NEWREC | Beginning Of Record (start of logical record) |
| 0x40 | TAPEMARK | Tape mark (cur_len must be 0) |
| 0x20 | ENDREC | End Of Record (end of logical record) |

Common combinations:
- `0x00A0` (BOR+EOR) — single-block record (data or label)
- `0x0040` — tape mark
- `0x0080` — beginning of multi-segment record (continuation follows)
- `0x0020` — end of multi-segment record

## Scratch tape layout (verified against HD0562)

Per IBM documentation for tape volume initialization, a scratch tape
contains exactly 3 AWS records followed by a single trailing marker
byte. Total size: **179 bytes**.

| Offset | Size | Contents |
|--------|------|----------|
| 0 | 6 B | VOL1 AWS record header (`cur=80 prev=0 flags=0x00A0`) |
| 6 | 4 B | `'VOL1'` in EBCDIC (`e5 d6 d3 f1`) |
| 10 | 6 B | Volser in EBCDIC (6 chars, `A-Z` or `0-9`) |
| 16 | 70 B | VOL1 filler: 70 × EBCDIC space (`0x40`) |
| 86 | 6 B | HDR1 AWS record header (`cur=80 prev=80 flags=0x00A0`) |
| 92 | 4 B | `'HDR1'` in EBCDIC (`c8 c4 d9 f1`) |
| 96 | 76 B | HDR1 body: 76 × EBCDIC `'0'` (`0xF0`) |
| 172 | 6 B | TM AWS record header (`cur=0 prev=80 flags=0x0040`) |
| 178 | 1 B | Trailing marker byte `0x0A` |
| — | **179 B** | **Total** |

Notes:

- **HDR1 is zero-filled.** IBM's scratch-init format for the dummy HDR1
  is literally `'HDR1' + 76 × EBCDIC '0'`. The volser is NOT embedded
  in HDR1 — only VOL1 carries it. IFG0196N recognizes this zero-filled
  HDR1 as "tape available for scratch writes".

- **The trailing `0x0A` is intentional.** It sits immediately after the
  TM record header and is NOT part of the AWS container format proper.
  Parsers that use `aws_format.read_record` will see a clean EOF after
  the TM, plus a benign `ValueError` on the 1-byte tail. The trailing
  byte is present for byte-parity with IBM reference tapes produced by
  real hardware initialization utilities.

- **Byte 79 of VOL1 is BLANK.** IBM Standard Labels have a space at
  byte 79; ISO/ANSI labels would have `'3'` or `'4'` there. ETAPE is
  SL-only.

Our `python_server/tape_init.py` produces output that is byte-identical
to HD0562 for any volser, except for the 6 volser bytes at file offsets
10-15.

## How to verify a tape matches the format

```bash
# Dump first 6 bytes and decode
python -c "
import struct
with open('HD0561','rb') as f:
    h = f.read(6)
cur,prev,flags = struct.unpack('<HHH', h)
print(f'cur={cur}, prev={prev}, flags=0x{flags:04X}')
# Expected for HD0561: cur=80, prev=0, flags=0x00A0
"

# Verify a scratch tape matches HD0562 byte-for-byte (except volser)
python -c "
with open('HD0562','rb') as f:
    ref = f.read()
with open('../tapes/ET0640.aws','rb') as f:
    ours = f.read()
diffs = [i for i in range(len(ref)) if ref[i] != ours[i]]
print(f'diffs: {diffs}  (expected: [10, 11, 12, 13, 14, 15])')
"
```

## Relationship to ETAPE's own tools

`python_server/tape_init.py` produces output that is byte-identical to
HD0562 for any volser, except for the 6 volser bytes at file offsets
10-15. `python_server/tape_inspect.py` parses both our output and these
reference files with the same code path (the trailing `0x0A` byte is
tolerated as a benign tail after the TM record).

All format decisions are derived from IBM documentation for AWS tape
containers and Standard Label structure. No runtime dependency on any
external initialization or inspection tool.
