"""The files of a tape image, as its labels or its tape marks tell them.

The two orders that put a volume whose write was cut back in service
(per_drive_rollback, per_drive_release) must say which files come back when
that write was going over them.  Both ask here.  Reads only.
"""
import aws_index

LABELS = 16                     # records of a label group looked at
SHOWN = 200                     # files told to an operator (the last ones; the total is said)


class LabelsMisplaced(ValueError):
    """The labelled groups are not where they should be: its files cannot
    be told apart."""


def label(blocks, i):
    """Record i as an 80 byte label's text, or ''."""
    if blocks.index.kinds[i] == aws_index.KIND_TM or blocks.index.stored[i] > 160:
        return ''
    data = blocks[i].data
    return bytes(data).decode('cp037') if len(data) == 80 else ''


def named(blocks, start, end, *kinds):
    """(record, text) of the first label of one of these kinds in the
    records [start, end); (start, '') without one."""
    for i in range(start, min(end, start + LABELS)):
        text = label(blocks, i)
        if text[:4] in kinds:
            return i, text
    return start, ''


def groups(kinds, start=0):
    """[(first, end, closed)]: the records between tape marks, from
    `start`; end is the mark's own (or the end of the image: not closed)."""
    out = []
    while start < len(kinds):
        mark = kinds.find(aws_index.KIND_TM, start)
        end = len(kinds) if mark < 0 else mark
        out.append((start, end, mark >= 0))
        start = end + 1
    return out


def files(blocks):
    """(standard labels or not, the files): each {number, name, blocks,
    complete, end, first, last, named}, first and last its records and
    named the one with its name (HDR1).  With standard labels a file is its
    three groups (labels, data, trailer), whole with its EOF1 or EOV1 and
    the tape mark after it; without (or labels the server does not read),
    what a tape mark ends.  LabelsMisplaced when labelled groups are not
    where they should be."""
    parts, out = groups(blocks.index.kinds), []
    if not label(blocks, 0).startswith('VOL1'):
        for start, end, closed in parts:
            if start < end:
                out.append(dict(number=len(out) + 1, name=None, blocks=end - start,
                                complete=closed, end='TM' if closed else None, first=start,
                                last=end if closed else end - 1, named=start))
        return False, out
    for g in range(0, len(parts), 3):
        start, end, _ = parts[g]
        if start == end:
            break                                       # the tape mark after the last file
        at, header = named(blocks, start, end, 'HDR1')
        body = parts[g + 1] if g + 1 < len(parts) else None
        tail = parts[g + 2] if g + 2 < len(parts) else None
        ending = named(blocks, tail[0], tail[1], 'EOF1', 'EOV1')[1][:3] if tail else ''
        if (body is not None and not header) or (tail is not None and tail[2] and not ending):
            raise LabelsMisplaced('the labels of its committed files are not where they should be '
                                  f'(record {start})')
        complete = bool(tail and tail[2] and ending)
        final = tail if complete else parts[min(g + 2, len(parts) - 1)]
        out.append(dict(number=len(out) + 1, name=header[4:21].strip() or None,
                        blocks=body[1] - body[0] if body else 0, complete=complete,
                        end=ending if complete else None, first=start, named=at,
                        last=final[1] if final[2] else final[1] - 1))
    return True, out


def returning(found, kinds, first):
    """The files that come back with an image when the write cut after its
    commit had begun at record `first`: {'from': the file it was going over,
    'to': the last one}; None when it went on from the end (over the final
    tape mark too: a new file)."""
    last = len(kinds) - 1
    if first > last or (first == last and kinds[first] == aws_index.KIND_TM):
        return None
    return {'from': max((f['number'] for f in found if f['first'] <= first), default=1),
            'to': found[-1]['number']}


def extends(file, first):
    """Whether a write that began at record `first`, inside this file, went
    on with it (DISP=MOD: past its name), and did not write it again."""
    return first is not None and first > file['named']


def told(found):
    """The files as an operator is told them; `returns` is the caller's."""
    return [{k: f[k] for k in ('number', 'name', 'blocks', 'complete', 'end', 'returns')}
            for f in found[-SHOWN:]]
