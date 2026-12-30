"""Design 146.4 and 146.6: once a day, a library's prefix of the bucket
against its cloud states, and its library.json.

  missing    volumes whose only image is in the cloud, and the store that is
             configured does not have it: they are lost unless the bucket
             gives it back, or it is in the endpoint or the bucket of before
  archived   the same, but the object is in a class whose read waits for hours
  unknown    objects under the prefix that no state names: what a cut copy
             left, or another server's with this store identity

The list says what is there; that something is not is asked again with a HEAD
of its version, so an object of a list that was already old is never given
for lost.  The copy of a volume that is on the disk and whose object is gone
is no longer its copy: the volume is copied again.  An old copy whose image
and manifest are both gone leaves the state: the server is its only writer.
Nothing in the store is deleted.
"""
import logging

import per_drive_cloudmanifest as cloudmanifest
import per_drive_cloudstate as cloudstate
import per_drive_fence as fence
import per_drive_s3 as s3
from per_drive_cloudmanifest import ManifestError
from per_drive_cloudstate import CLOUD
from per_drive_s3 import CloudRefused
from per_drive_tierscan import NoAnswer
from per_drive_times import utc_stamp

SHOWN = 20                          # volumes named in a line of the log


def _head(tier, key, version_id, stop):
    """The Head of an object, or None: it is not there."""
    try:
        return tier.client.head(key, version_id, stop)
    except CloudRefused as exc:
        if exc.code == 'InvalidObjectState':
            return s3.Head(None, None, version_id, None, 'GLACIER', True)
        return None


def _names(volumes):
    return ', '.join(volumes[:SHOWN]) + (f' AND {len(volumes) - SHOWN} MORE'
                                         if len(volumes) > SHOWN else '')


def look(tier, library, stop):
    """The check of a library: {at, missing, archived, unknown}.  CloudError
    when the store does not answer: the last one stays."""
    prefix = s3.folder(tier.settings.prefix, tier.store_id(), library.name)
    there = {entry.key: entry for entry in tier.client.list(prefix, stop)}
    # The states after the list: what was copied meanwhile is known.
    rows = tier.scan(library)
    missing, archived, known = [], [], {s3.library_key(tier.settings.prefix, tier.store_id(),
                                                       library.name)}
    for volume, row in sorted(rows.items()):
        tier.beat()
        state = library.inventory.state(row)
        if state is None:
            continue
        for copy in [state['copy'], state['pending'], *state['old']]:
            if copy is not None:
                known.update((copy['key'], copy['manifest']))
        try:
            whole, waits = _one(tier, library, row, state, there, stop)
        except (fence.Fenced, NoAnswer):
            raise
        except OSError as exc:              # of its own files: the others are looked at
            logging.error('ETAPE cloud: %s not checked: %s', volume, exc)
            continue
        if not whole:
            missing.append(volume)
        elif waits:
            archived.append(volume)
    unknown = sorted(key for key in there if key not in known)
    return {'at': utc_stamp(tier.clock()), 'missing': missing, 'archived': archived,
            'unknown': len(unknown)}


def _one(tier, library, row, state, there, stop):
    """(whole, waits): what the store has of a tape that is only there; (True,
    False) of any other.  What it no longer has leaves the state."""
    volume, copy = row.volume, state['copy']
    whole, waits = True, False
    if copy is not None:
        here = (copy['endpoint'], copy['bucket']) == tier.where
        if here:
            found = there.get(copy['key'])
            whole = found is not None and found.size == copy['image']['size']
            waits = found is not None and found.storage_class in s3.ARCHIVE_CLASSES
            if not whole or waits:
                head = _head(tier, copy['key'], copy['version_id'], stop)
                whole = head is not None and head.size in (None, copy['image']['size'])
                waits = head is not None and head.archived
        if library.inventory.place(library.inventory.look(volume), tier.where) == CLOUD:
            whole = whole and here
        else:
            if here and not whole and row.present:
                tier.lose(library, volume, copy, 'ITS OBJECT IS NOT IN THE STORE')
            whole, waits = True, False
    _forget_old(tier, library, volume, state, there, stop)
    return whole, waits


def _forget_old(tier, library, volume, state, there, stop):
    """The old copies whose two objects are gone leave the state."""
    gone = [copy for copy in state['old'] if (copy['endpoint'], copy['bucket']) == tier.where
            and copy['key'] not in there and copy['manifest'] not in there
            and _head(tier, copy['key'], copy['version_id'], stop) is None
            and _head(tier, copy['manifest'], None, stop) is None]
    if not gone:
        return

    def change(state):
        if state is None:
            return None
        return dict(state, old=[copy for copy in state['old'] if copy not in gone])
    cloudstate.update(library.directory, volume, change)
    tier.changed(library, volume)
    logging.info('ETAPE %s: %d old copies are no longer in the store and leave its state', volume,
                 len(gone))


def say(tier, library, check, before):
    """A line and an event when what is missing or archived has changed."""
    told = ([], []) if before is None else (before['missing'], before['archived'])
    if (check['missing'], check['archived']) == told:
        return
    if check['missing']:
        logging.error('ETAPE ERROR: LIBRARY %s: THE CONFIGURED STORE DOES NOT HAVE THE ONLY IMAGE '
                      'OF %d TAPES: %s', library.name, len(check['missing']),
                      _names(check['missing']))
    if check['archived']:
        logging.error('ETAPE ERROR: LIBRARY %s: THE ONLY IMAGE OF %d TAPES IS ARCHIVED IN THE '
                      'STORE, AND ITS MOUNT WOULD FAIL: %s', library.name, len(check['archived']),
                      _names(check['archived']))
    if not check['missing'] and not check['archived']:
        logging.warning('ETAPE: LIBRARY %s: THE STORE HAS EVERY TAPE THAT IS ONLY THERE',
                        library.name)
    tier.emit(dict({'event': 'cloud_check', 'library': library.name}, **check))


def save_library(tier, library, stop):
    """Its library.json, when it no longer says the same.  True: written."""
    key = s3.library_key(tier.settings.prefix, tier.store_id(), library.name)
    state = getattr(library.store, 'scratch', None)
    data = cloudmanifest.build_library(
        tier.store_id(), cloudmanifest.library_entry(library.config),
        None if state is None else state.snapshot(), at=utc_stamp(tier.clock()))
    content = cloudmanifest.library_content(data)
    if library.saved is None:
        # The first time since the start: what the store has says it.
        try:
            head = tier.client.head(key, None, stop)
            if head.size <= cloudmanifest.LIBRARY_LIMIT:
                library.saved = cloudmanifest.library_content(
                    b''.join(tier.client.get(key, 0, head.size, None, stop)))
        except (CloudRefused, ManifestError):
            pass
    if library.saved == content:
        return False
    fence.check(library.directory)          # D223: of who has the folder now, not of this one
    tier.client.put(key, data, stop)
    library.saved = content
    return True
