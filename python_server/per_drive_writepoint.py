"""S1 (REV6 P2-6): where the writes after a volume's last commit began.

A volume whose write was cut keeps its last committed image, and its ledger
says DIRTY.  Going back to that image (per_drive_rollback) loses nothing
else when the cut write went on from its end; a job that was writing file 1
of a scratch volume again was overwriting an earlier use of it, and that is
what comes back, if the operator accepts it.  Nothing in the image tells the
two apart, and the bytes of a write at the end prove nothing once they are
lost (a power cut, a failed write taken back), so the server says it on disk,
synced, before the DIRTY record:

- every mount that writes leaves its mark, once: "this mount notes its
  writes inside what is committed";
- a write inside what is committed is noted, always before it is done; one
  that a marked mount cannot note is not done.

So a write whose mount left its mark and has no note began at the end.

etape-state/.VOLSER.etape-writing: {"schema": 1, "mount": the owner of the
ledger records of that mount, "after": the digest of the ledger record
before the DIRTY of the last write noted, "first": its first record} (both
null: none yet).  Another mount's, a torn one or none is "not known": the
order and a release (per_drive_release, D163) take it for the worst case,
file 1.  The ledger does not carry it: its records are read strictly, and an
earlier server would reject the volume.
"""
import json
import re

import per_drive_fence as fence
from per_drive_layout import state_path

AT_END = 'end'


def path(directory, volume):
    return state_path(directory, f'.{volume}.etape-writing')


def _mount(owner):
    """The mount as the ledger's records name it (Ledger.append)."""
    return dict(session=owner.session.hex(), device=owner.device, mount=owner.mount)


def record(directory, volume, owner, after=None, first=None, last=False):
    """The mark of the owner's mount; with `after` and `first`, also that
    its writes after the ledger record `after` began at record `first`.
    last: no DIRTY record follows, whose sync takes the new name to disk
    too where a folder cannot be synced (Windows): the file is synced again
    under it, as Ledger.checkpoint does.  OSError when it cannot be written
    (the caller decides; it may be on disk all the same)."""
    data = json.dumps({'schema': 1, 'mount': _mount(owner), 'after': after, 'first': first},
                      sort_keys=True) + '\n'
    fence.write_atomic(path(directory, volume), data.encode('ascii'))
    if last:
        with fence.open_write(path(directory, volume), 'r+b') as stream:
            stream.fsync()


def forget(directory, volume):
    fence.remove(path(directory, volume), missing_ok=True)


def read(directory, volume, dirty):
    """Where the writes of the ledger record `dirty` (a DIRTY) began: a
    record, AT_END, or None: not known."""
    try:
        note = json.loads(path(directory, volume).read_bytes())
    except (OSError, ValueError):
        return None
    if (not isinstance(note, dict) or note.get('schema') != 1 or not dirty.get('owner')
            or note.get('mount') != dirty['owner'] or not {'after', 'first'} <= set(note)):
        return None
    if note['after'] is None and note['first'] is None:
        return AT_END
    if (not isinstance(note['after'], str) or not re.fullmatch('[0-9a-f]{64}', note['after'])
            or type(note['first']) is not int or note['first'] < 0):
        return None
    return note['first'] if note['after'] == dirty['previous'] else AT_END
