"""Publish a committed standard AWS image under the stable VOLSER.aws name.

The ledger remains the commit authority. Its immutable image is recovery
evidence, not the path loaded by the tape adapter. Caller holds the folder
lock and exclusive volume ownership. Cleanup follows a verified checkpoint.
"""
import os
import json
import logging

import per_drive_fence as fence
from per_drive_listing import prefix_names
from per_drive_durability import (RecoveryRequired, _file_identity, carry_evidence, present,
                                  image_evidence, leftover, replace_file, sync_directory)


def finish_publication(ledger, expected, moved=True):
    # Replacing the ledger is the commit point for retiring auxiliary images.
    # No cleanup is allowed until its durable readback and AWS validation pass.
    ledger.checkpoint(expected)
    # RV (12-10, design 36.11): the sweep lists both folders (~9,500
    # entries, ~57 ms) and concurrent listings serialize: sixteen tapes
    # closing together waited 0.7-1.3 s per FSYN.  Only a failure leaves a
    # candidate behind, and a failed volume is not published again in this
    # load: a loaded ledger (startup, mount) sweeps once, then only after a
    # publication that moved a candidate or a sweep that did not finish.
    if ledger.swept and not moved:
        return expected
    # 09-10: image candidates beside the tapes, ledger ones in etape-state.
    roots = [ledger.directory.resolve(strict=True)]
    if ledger.path.parent.exists():
        roots.append(ledger.path.parent.resolve(strict=True))
    pattern = leftover(ledger.volume)
    try:
        # RX (design 36.12): only the '.VOLSER.' names, filtered by the
        # folder's own search, not a listing of every tape and ledger.
        candidates = [root / name for root in roots
                      for name in prefix_names(root, '.' + ledger.volume + '.')]
    except OSError as exc:
        logging.warning('ETAPE cleanup scan pending for %s: %s', ledger.volume, exc)
        return expected
    swept = True
    for path in candidates:
        if not pattern.fullmatch(path.name):
            continue
        try:
            if path.is_symlink() or path.resolve().parent not in roots or not path.is_file():
                logging.warning('ETAPE cleanup skipped unsafe path: %s', path.name)
                continue
            fence.remove(path)
        except OSError as exc:
            # Data are already committed. Retry at next sync/mount/startup;
            # a garbage-collection error must not turn a successful write
            # into an uncertain write that a caller might repeat.
            logging.warning('ETAPE cleanup pending for %s: %s', path.name, exc)
            swept = False
    ledger.swept = swept
    return expected


def publish_committed(ledger):
    """Return verified stable-path evidence; never publish DIRTY/RECOVERY.

Restart after a committed ledger record can repeat this publication without
repeating a tape write.  Plan 8.1 (option A): the verified candidate becomes
VOLSER.aws by os.replace; no copy of the previous stable image or of the
candidate is made, and committed files are never modified.  A restart after
the rename and before the checkpoint adopts VOLSER.aws only when its
evidence is exactly the committed one (Ledger.adopt_renamed_publication).
"""
    if ledger.failed or ledger.latest is None or ledger.latest['state'] not in ('CLEAN', 'MOUNTED'):
        raise RecoveryRequired('RECOVERY REQUIRED: image is not committed')
    directory, volume = ledger.directory, ledger.volume
    if ledger.adopt_renamed_publication():
        return finish_publication(ledger, dict(ledger.latest['image']))
    committed = ledger.latest['image']
    actual = image_evidence(directory, volume, committed['name'])
    if actual != committed:
        raise RecoveryRequired('RECOVERY REQUIRED: publication source mismatch')
    stable = directory / (volume + '.aws')
    expected = dict(committed, name=stable.name)
    if stable.is_symlink():
        raise RecoveryRequired('RECOVERY REQUIRED: symlink publication target')
    if present(stable):
        # Reject malformed geometry; never silently repair an unknown image.
        previous = image_evidence(directory, volume, stable.name)
        if previous == expected:
            return finish_publication(ledger, expected, moved=False)
        # Only an evidenced predecessor can be an interrupted publication.
        # Unknown external writes must not be overwritten as recovery.
        # D131 (#405): a torn last append (no newline) is no evidence.
        with ledger.path.open('rb') as stream:
            known = any(dict(json.loads(line)['record']['image'], name=stable.name) == previous
                        for line in stream if line.endswith(b'\n'))
        if not known:
            raise RecoveryRequired('RECOVERY REQUIRED: unknown stable image')
    # The candidate is committed (ledger MOUNTED/CLEAN) and verified above;
    # the previous stable image is only an older, superseded commit.
    source = directory / committed['name']
    identity = _file_identity(source)
    replace_file(source, stable)
    with fence.open_write(stable, 'r+b') as stream:
        stream.fsync()
    sync_directory(directory)
    if (not carry_evidence(identity, stable, expected)
            and image_evidence(directory, volume, stable.name) != expected):
        raise RecoveryRequired('RECOVERY REQUIRED: published image mismatch')
    return finish_publication(ledger, expected)
