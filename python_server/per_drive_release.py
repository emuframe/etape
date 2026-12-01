"""D131 (#405, review REV6-1118 P1-2): the operator's way out of a retained
volume whose image is still its last committed one.

The ledger state RECOVERY (the answer to a failure that may have changed
the image or the ledger) had no transition out of it, and a ledger the
server rejects (a line damaged by a crash or a disk) neither: the volume
was refused for good, also when its image was intact.  Here the operator
asks to release it, naming the exact state it read (the ledger's digest,
or for a rejected ledger the SHA-256 of the file), as for a replacement
(P14b, design 69):

  - the image is read whole, never the evidence kept for its file
    identity, and must be exactly the last committed one (the evidence of
    the last record that verifies; with a candidate never published, that
    candidate or VOLSER.aws after its rename): no tail, no difference;
  - when writes after that commit were cut (a DIRTY since it: the RECOVERY
    of a write that failed), they are lost by the release, as on a real
    drive the earlier files stay and the job that wrote failed; so the
    operator says it (discard_uncommitted), once that job has ended (the
    reason of design 24: never hand back the last commit while a job may
    still wait on the volume);
  - the old ledger is copied to quarantine/<stamp>-VOLSER-release/ and the
    leftovers of the volume moved there (nothing deleted); a committed
    candidate becomes VOLSER.aws; a new ledger roots CLEAN on the verified
    image and is published as at a mount; it is journalled in
    etape-state/.etape-released.jsonl.

A volume whose image is not its last commit is not released: the
replacement (stand-alone, the operator; RMM's flow, a DIRTY one) is the
way then.  The caller holds the volume (OwnershipCatalog.hold_retained)
and no buffer of it is in memory.  A cut at any point leaves a state a
second release (or the start's recovery) takes: the old ledger names the
candidate until the new one is written, and a candidate already renamed is
found as VOLSER.aws.
"""
import hashlib
import json
import time
from pathlib import Path

import per_drive_fence as fence
from per_drive_durability import (Ledger, RecoveryRequired, _compute_evidence, canonical,
                                  committed_prefix, forget_evidence, record_evidence,
                                  replace_file, sync_directory, validate_volume)
from per_drive_layout import state_path
from per_drive_publication import publish_committed
from per_drive_replacement import QUARANTINE, volume_files

RELEASED = '.etape-released.jsonl'
RETAINED_STATES = ('DIRTY', 'RECOVERY', 'REJECTED')


class ReleaseRefused(Exception):
    """The volume is not released; status (an HTTP one) and the text."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def _uncommitted(records):
    """Writes after the last commit: a DIRTY no MOUNTED (a commit) or CLEAN
    followed (RECOVERY changes nothing)."""
    dirty = False
    for record, _ in records:
        if record['state'] == 'DIRTY':
            dirty = True
        elif record['state'] in ('MOUNTED', 'CLEAN'):
            dirty = False
    return dirty


def _state(ledger):
    """state_of() of a Ledger.scan()."""
    if ledger.file_sha256 is None:
        return {'state': 'NONE', 'digest': None, 'before': None, 'uncommitted': False,
                'damage': None, 'torn': False}
    records = ledger.records
    if ledger.damage is not None or (ledger.latest is None and ledger.torn is None):
        damage = ledger.damage or {'line': 1, 'offset': 0, 'reason': 'Empty ledger',
                                   'last': True}
        return {'state': 'REJECTED', 'digest': ledger.file_sha256,
                'before': ledger.latest['state'] if ledger.latest else None,
                'uncommitted': _uncommitted(records),
                'damage': {key: damage[key] for key in ('line', 'reason', 'last')},
                'torn': False}
    if ledger.latest is None:                   # only a torn first append
        return {'state': 'NONE', 'digest': None, 'before': None, 'uncommitted': False,
                'damage': None, 'torn': True}
    state = ledger.latest['state']
    before = records[-2][0]['state'] if state == 'RECOVERY' and len(records) > 1 else None
    return {'state': state, 'digest': ledger.digest, 'before': before,
            'uncommitted': _uncommitted(records), 'damage': None,
            'torn': ledger.torn is not None}


def state_of(directory, volume):
    """What a release or a replacement names: {'state': CLEAN, MOUNTED,
    DIRTY, RECOVERY, REJECTED or NONE (no ledger), 'digest': the ledger's
    digest (REJECTED: the SHA-256 of its file; NONE: None), 'before': the
    state before a RECOVERY or the last that verifies of a REJECTED one,
    'uncommitted': writes after the last commit were cut, 'damage': where a
    REJECTED one stops verifying ({line, reason, last}), 'torn': a torn
    last append is dropped}.  OSError propagates (it could not be read)."""
    return _state(Ledger.scan(directory, volume))


def retained_digest(directory, volume):
    """The digest that names a retained state (DIRTY, RECOVERY, REJECTED),
    else None; never raises (unreadable: None)."""
    try:
        state = state_of(directory, volume)
    except (OSError, RecoveryRequired, ValueError):
        return None
    return state['digest'] if state['state'] in RETAINED_STATES else None


def _root(volume, image):
    """The bytes of a new ledger: one CLEAN record (schema 1, seq 1)."""
    record = dict(schema=1, seq=1, previous='0' * 64, volume=volume, state='CLEAN',
                  image=dict(image), owner=None)
    checksum = hashlib.sha256(canonical(record)).hexdigest()
    return canonical(dict(record=record, sha256=checksum)) + b'\n'


def _journal(directory, record):
    path = state_path(directory, RELEASED)
    fence.make_dir(path.parent, parents=True, exist_ok=True)
    fence.append_record(path, (json.dumps(record, sort_keys=True) + '\n').encode('utf-8'),
                        short='Short release journal write')


def release(directory, volume, digest, discard_uncommitted=False, operator=None, now=None):
    """Release one retained volume (the module's doc).  Returns the journal
    record; ReleaseRefused (nothing changed) when the state is not the one
    named, the ledger is damaged before its last line, writes would be
    lost without discard_uncommitted, or the image is not its last commit."""
    directory = Path(directory)
    validate_volume(volume)
    ledger = Ledger.scan(directory, volume)
    found = _state(ledger)
    if found['state'] == 'NONE':
        raise ReleaseRefused(409, f'{volume} has no ledger: never mounted, nothing to release')
    if found['digest'] != digest:
        raise ReleaseRefused(409, f'{volume} is not in that state now ({found["state"]}): read '
                                  'it again')
    if found['state'] == 'DIRTY':
        raise ReleaseRefused(409, f'{volume} is DIRTY (a write cut short): it is replaced, not '
                                  'released')
    if found['state'] == 'REJECTED' and not found['damage']['last']:
        raise ReleaseRefused(409, f'{volume}: its ledger is damaged before its last line (line '
                                  f'{found["damage"]["line"]}: {found["damage"]["reason"]}): '
                                  'it is replaced, not released')
    if ledger.latest is None:
        raise ReleaseRefused(409, f'{volume}: no record of its ledger verifies: it is replaced, '
                                  'not released')
    if found['uncommitted'] and not discard_uncommitted:
        raise ReleaseRefused(409, f'{volume}: writes after its last commit were cut; the release '
                                  'keeps the last commit and drops them: once the job that wrote '
                                  'has ended, ask again with discard_uncommitted')
    committed = dict(ledger.latest['image'])
    stable = directory / f'{volume}.aws'
    candidate = directory / committed['name']
    if committed['name'] != stable.name and candidate.is_file() and not candidate.is_symlink():
        path, expected = candidate, committed
    else:
        path, expected = stable, dict(committed, name=stable.name)
    if not path.is_file() or path.is_symlink():
        raise ReleaseRefused(409, f'{volume}: its image {path.name} is missing: it is replaced, '
                                  'not released')
    # The whole image read now: never the evidence kept for its identity.
    forget_evidence(directory, {path.name})
    try:
        actual = _compute_evidence(path, path.name)
    except RecoveryRequired as exc:
        actual = {'error': str(exc)}
    if actual != expected:
        prefix = (committed_prefix(directory, volume, expected)
                  if path == stable else {'prefix': 'mismatch', 'tail_bytes': 0})
        detail = prefix['prefix'] + (f', {prefix["tail_bytes"]} bytes after it'
                                     if prefix.get('tail_bytes') else '')
        raise ReleaseRefused(409, f'{volume}: its image is not its last committed one ({detail}): '
                                  'it is replaced, not released')
    record = {'volume': volume, 'state': found['state'], 'before': found['before'],
              'digest': digest, 'operator': operator,
              'uncommitted_discarded': bool(found['uncommitted']),
              't': time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(now)),
              'image': dict(actual, name=stable.name)}
    if found['state'] == 'CLEAN' and not found['torn']:
        # A start that could not read its image refused it: verified now,
        # nothing to change.
        record_evidence(path, actual)
        record['changed'] = False
        _journal(directory, record)
        return record
    stamp = time.strftime('%Y%m%d-%H%M%S', time.localtime(now))
    target = directory / QUARANTINE / f'{stamp}-{volume}-release'
    fence.make_dir(target, parents=True, exist_ok=True)
    moved = {}
    if ledger.path.exists():
        old = ledger.path.read_bytes()
        fence.write_atomic(target / ledger.path.name, old)
        moved[ledger.path.name] = {'size': len(old), 'sha256': hashlib.sha256(old).hexdigest(),
                                   'copied': True}
    for leftover in volume_files(directory, volume):
        if leftover in (stable, ledger.path, path):
            continue
        moved[leftover.name] = {'size': leftover.stat().st_size}
        replace_file(leftover, target / leftover.name, attempts=1)
    if path != stable:
        # The committed candidate becomes VOLSER.aws (an older commit goes),
        # as a publication does; the new ledger then names VOLSER.aws.
        replace_file(path, stable)
        with fence.open_write(stable, 'r+b') as stream:
            stream.fsync()
        sync_directory(directory)
    image = dict(actual, name=stable.name)
    record_evidence(stable, image)
    fence.make_dir(ledger.path.parent, exist_ok=True)
    fence.write_atomic(ledger.path, _root(volume, image))
    fresh = Ledger(directory, volume)
    if fresh.latest is None or fresh.latest['image'] != image or fresh.latest['state'] != 'CLEAN':
        raise RecoveryRequired('RECOVERY REQUIRED: release readback mismatch')
    published = publish_committed(fresh)
    record.update(changed=True, quarantine=str(target.relative_to(directory)), moved=moved,
                  image=published)
    _journal(directory, record)
    return record
