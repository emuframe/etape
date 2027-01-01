"""Startup recovery of every volume that has a ledger.

14-10: per_drive_server ran it in one thread: 4,020 ledgers, 75 GB of images
verified, about a minute before the server listened (z/OS retries a mount
for some 30 s, P9Z4).  Each volume's recovery touches only that volume's
ledger, images and candidates, so the volumes are recovered by a pool of
threads.  The result is the same as the loop it replaces: the same volumes
refused, logged in volume order, a volume without a ledger skipped, and any
other exception still stops the start.
"""
import logging
import os
from concurrent.futures import ThreadPoolExecutor

import per_drive_cloudstate as cloudstate
from per_drive_durability import (EvidenceAborted, Ledger, RecoveryRequired, forget_evidence,
                                  present)
from per_drive_layout import ledger_path
from per_drive_publication import publish_committed

WORKERS = min(8, os.cpu_count() or 1)


def _go_on(abort, volume):
    if abort is not None and abort():
        raise EvidenceAborted(volume)


def _recover(directory, volume, mounted=None, abort=None):
    _go_on(abort, volume)
    try:
        ledger = Ledger(directory, volume)
        if (mounted is not None and ledger.latest is not None
                and ledger.latest['state'] == 'MOUNTED'):
            # Design 103 (S3, HA2_DESIGN 4.2, invariant 7): a volume left
            # MOUNTED is compared with a full read of its image before its
            # CLEAN, never with the evidence kept for its file identity.
            forget_evidence(directory, {ledger.latest['image']['name'], volume + '.aws'})
            mounted.append(volume)
        try:
            ledger.recover(abort)
        except FileNotFoundError:
            # Design 146.5: a volume that is only in the cloud is whole: not
            # refused, so not held in RMM; its mount brings it.
            if cloudstate.place(directory, volume, ledger) != cloudstate.CLOUD:
                raise
            return None
        publish_committed(ledger)
    except (RecoveryRequired, OSError) as exc:
        return exc
    return None


def recover_ledgers(directory, volumes, workers=WORKERS, verify_mounted=None, abort=None,
                    said=None):
    """Recover each volume with a ledger; {volume: exception} of the refused.
    verify_mounted (S3, with "ha"): a list; each volume whose ledger was
    MOUNTED loses its cached evidence first (a full read) and is appended.
    abort() (design 176.2), asked between two volumes and as an image is read:
    EvidenceAborted, and the next start or the next try does them all.
    said: a list, the lines of the log of the refused in the last try; they are
    not written again while they are the same."""
    names = []
    for volume in sorted(volumes):
        _go_on(abort, volume)                   # a library may have thousands
        if present(ledger_path(directory, volume)):
            names.append(volume)
    with ThreadPoolExecutor(max_workers=max(1, workers),
                            thread_name_prefix='etape-startup') as pool:
        outcomes = list(pool.map(
            lambda volume: _recover(directory, volume, verify_mounted, abort), names))
    refused = {volume: exc for volume, exc in zip(names, outcomes) if exc is not None}
    lines = [f'{volume}: {exc}' for volume, exc in refused.items()]
    if lines != said:
        for line in lines:
            logging.error('ETAPE startup recovery retained %s', line)
    if said is not None:
        said[:] = lines
    cloudstate.say_unrooted(directory, volumes)
    return refused
