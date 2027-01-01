"""Design 146.5: what the server keeps, per volume, of its copies in the
cloud, and where the volume is.

etape-state/.VOLSER.etape-cloud, canonical JSON and its SHA-256 on a second
line, replaced atomically:

  schema      1
  library     the library's name, as the keys of its copies have it
  volume      the VOLSER
  generation  of the last copy begun: next_generation(), never a counter
  copy        the last copy finished, or null: {generation, endpoint, bucket,
              key, manifest, version_id, image, at, read_back}; image is
              {sha256, size, records}, the ledger's evidence without its name;
              read_back, when it was read whole and compared, or null
  pending     a copy begun: {generation, key, manifest, upload_id}, or null
  old         the copies that are no longer the current one: as `copy`, with
              since and, after a reclaim, a return to scratch or a
              replacement, quarantine: the name of the folder that keeps what
              the volume was
  labels      the first label group of the copied image, as an AWS image in
              hexadecimal (per_drive_scratchsync.first_labels), or null: what
              a reclaim leaves of a volume whose image is not here
  used_at     its last clean end or its last recall, or null

The ledger rules and does not change: a copy is the current one only while
its image is the ledger's last committed one, so the record that commits a
write makes the copy old with nothing written here.  Nothing says "evicted":
place() looks at the disk.  All of it works in a server with no "cloud"
configured: it knows that the tape is in the cloud, and in which bucket.

The tier that copies, evicts and recalls is another module; NoTier says what
the rest of the server asks of it.
"""
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import stat
import threading
import time

import per_drive_fence as fence
import per_drive_reading as reading
from per_drive_durability import (Ledger, RecoveryRequired, _compute_evidence, canonical,
                                  record_evidence, replace_file, sync_directory, validate_volume)
from per_drive_layout import state_dir, state_path
from per_drive_times import utc_stamp

SCHEMA = 1
DISK, BOTH, CLOUD, MISSING = 'disk', 'both', 'cloud', 'missing'
FIELDS = frozenset(('schema', 'library', 'volume', 'generation', 'copy', 'pending', 'old',
                    'labels', 'used_at'))
COPY = {'generation': int, 'endpoint': str, 'bucket': str, 'key': str, 'manifest': str,
        'version_id': (str, type(None)), 'image': dict, 'at': str,
        'read_back': (str, type(None))}
PENDING = {'generation': int, 'key': str, 'manifest': str, 'upload_id': (str, type(None))}
IMAGE = ('sha256', 'size', 'records')
# The orders of a volume that a cut may leave half done, beside its image: a
# reclaim's label stub (per_drive_scratchsync), a replacement's and a return's
# new template (per_drive_replacement.pending_template).  How far one got:
# per_drive_cutorder.
ORDERS = ('etape-reclaim-stub', 'etape-replace-template', 'etape-return-template')

READ_ATTEMPTS = 5 if os.name == 'nt' else 1     # of a state that is being replaced
READ_DELAY = 0.02
_NAME = re.compile(r'\.([A-Z0-9]{6})\.etape-cloud')
_LEFTOVER = re.compile(r'\.([A-Z0-9]{6})\.[0-9a-f]{32}\.etape-(evict|recall)\.aws')
# One change of a state file at a time: the tier's threads and the library's
# maintenance change different fields of the same file.  A lock a volume (it is
# of one library only): it is held while its file is read and written, and a
# folder that does not answer holds no other library's.
_LOCKS = {}
_SAID = set()                   # (file, why) of the damaged ones already said


def path(directory, volume):
    return state_path(directory, f'.{volume}.etape-cloud')


def new(library, volume):
    """The state of a volume that was never copied."""
    return dict(schema=SCHEMA, library=library, volume=volume, generation=0, copy=None,
                pending=None, old=[], labels=None, used_at=None)


def next_generation(previous, now=None):
    """Of a new copy: the UTC seconds, and always above the previous one.  A
    counter kept on the disk would go with the disk, and the library built
    again from the bucket would take an old copy for the last."""
    return max(int(previous or 0) + 1, int(time.time() if now is None else now))


# -- the file ----------------------------------------------------------------------

def _fields(value, wanted):
    return isinstance(value, dict) and all(
        name in value and isinstance(value[name], kind) and not isinstance(value[name], bool)
        for name, kind in wanted.items())


def _valid_image(image):
    return (isinstance(image, dict) and set(image) == set(IMAGE)
            and isinstance(image['sha256'], str) and re.fullmatch('[0-9a-f]{64}', image['sha256'])
            and all(type(image[name]) is int and image[name] >= 0 for name in ('size', 'records')))


def _validate(state, volume):
    """ValueError unless it is a state of this volume."""
    if not isinstance(state, dict) or set(state) != FIELDS:
        raise ValueError('its fields are not those of a cloud state')
    if type(state['schema']) is not int or state['schema'] != SCHEMA:
        raise ValueError(f'schema {state["schema"]!r}, not {SCHEMA}')
    if state['volume'] != volume:
        raise ValueError('it is of another volume')
    if not isinstance(state['library'], str) or type(state['generation']) is not int:
        raise ValueError('invalid library or generation')
    copies = ([] if state['copy'] is None else [state['copy']])
    if not isinstance(state['old'], list) or not all(
            _fields(c, COPY) and _valid_image(c['image']) for c in copies + state['old']):
        raise ValueError('invalid copy')
    if any(not isinstance(c.get('since'), str)
           or not isinstance(c.get('quarantine', ''), str) for c in state['old']):
        raise ValueError('invalid old copy')
    if state['pending'] is not None and not _fields(state['pending'], PENDING):
        raise ValueError('invalid pending copy')
    labels = state['labels']
    if labels is not None and not (isinstance(labels, str) and re.fullmatch('(?:[0-9a-f]{2})+',
                                                                          labels)):
        raise ValueError('invalid labels')
    if not isinstance(state['used_at'], (str, type(None))):
        raise ValueError('invalid used_at')


def _decode(data, volume):
    body, check, rest = data.split(b'\n', 2)
    if rest or hashlib.sha256(body).hexdigest().encode('ascii') != check:
        raise ValueError('its sum does not match')
    state = json.loads(body)
    _validate(state, volume)
    return state


def _bytes(where):
    """Windows refuses a file for the moment in which another thread puts the
    next one in its place: the tier changes the states while others read."""
    for attempt in range(1, READ_ATTEMPTS + 1):
        try:
            return reading.read_bytes(where)
        except PermissionError:
            if attempt == READ_ATTEMPTS:
                raise
            time.sleep(READ_DELAY)


def read(directory, volume):
    """The state, or None: no file (most volumes: one failed open), or a
    damaged one, which is said once and counts as none.  OSError when it
    could not be read now: that is not the same as having no copy (D242: nor
    is the 'not found' of a file server that is not reached, which reading
    gives as an OSError)."""
    where = path(directory, volume)
    try:
        data = _bytes(where)
    except FileNotFoundError:
        return None
    try:
        return _decode(data, volume)
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        said = (str(where), hashlib.sha256(data).hexdigest())
        if said not in _SAID:
            _SAID.add(said)
            logging.error('ETAPE cloud state of %s damaged (%s): %s counts as absent', volume,
                          exc, where)
        return None


def write(directory, state):
    """The state of state['volume'], on disk before it returns."""
    volume = state['volume']
    validate_volume(volume)
    _validate(state, volume)
    body = canonical(state)
    where = path(directory, volume)
    fence.make_dir(where.parent, exist_ok=True)
    fence.write_atomic(where, body + b'\n' + hashlib.sha256(body).hexdigest().encode('ascii')
                       + b'\n')


def update(directory, volume, change):
    """change(the state, or None) gives the state to write, or None: nothing
    to write.  One at a time in this process; returns what is on the disk."""
    with _LOCKS.setdefault(volume, threading.RLock()):
        before = read(directory, volume)
        after = change(None if before is None else json.loads(canonical(before)))
        if after is None or after == before:
            return before
        write(directory, after)
        return after


def volumes(directory):
    """The volumes that have a state file, from one listing of etape-state."""
    names = (entry.name for entry in reading.entries(state_dir(directory)))
    return {match.group(1) for match in map(_NAME.fullmatch, names) if match}


# -- where a volume is ----------------------------------------------------------------

def is_current(state, image, endpoint=None, bucket=None):
    """Whether the state's copy is of `image` (the ledger's evidence) and is
    in that endpoint and bucket (None: in any, for who only asks whether the
    tape is lost)."""
    copy = None if state is None else state['copy']
    return (copy is not None and all(copy['image'][name] == image[name] for name in IMAGE)
            and endpoint in (None, copy['endpoint']) and bucket in (None, copy['bucket']))


def overtaken(state):
    """Whether a later copy of the volume than its own is in the same bucket:
    a library built again from there takes the last one made.  Of a tape that
    came back from quarantine and was only in the cloud (take_back()): it is
    copied again as soon as its image is on the disk."""
    copy = None if state is None else state['copy']
    return copy is not None and any(
        old['generation'] > copy['generation']
        and all(old[name] == copy[name] for name in ('endpoint', 'bucket')) for old in state['old'])


def pending_order(directory, volume):
    """An order of the volume cut half way left its file: it is finished, or
    removed if it had not begun (per_drive_cutorder, without looking at
    place); until then the volume is never recalled."""
    return any(not reading.absent(Path(directory) / f'.{volume}.{name}', link=True)
               for name in ORDERS)


def _absent(image):
    """The image is not there: False too when that could not be known."""
    try:
        return reading.absent(image, link=True)
    except OSError:
        return False


def _hidden(image):
    """There is something of this name that cannot be looked at (stat() did
    not see it): not the same as an image that is not there."""
    try:
        return not reading.absent(image, link=True)
    except PermissionError:
        return True


def place(directory, volume, ledger, where=None):
    """DISK, BOTH (and a current copy), CLOUD or MISSING, which is treated as
    it was before there was a cloud.  ledger: its Ledger, or None when it is
    rejected (one of Ledger.scan with damage is); where: the (endpoint,
    bucket) configured, or None: any.  OSError when the folder does not say
    whether the image, or the copy's state, is there."""
    image = Path(directory) / f'{volume}.aws'
    latest = None if ledger is None or ledger.damage is not None else ledger.latest
    present = not reading.absent(image)
    if latest is None:
        return DISK if present else MISSING
    if not present and (latest['state'] != 'CLEAN' or latest['image']['name'] != image.name
                        or _hidden(image)):
        return MISSING
    current = is_current(read(directory, volume), latest['image'], *(where or (None, None)))
    if present:
        return BOTH if current else DISK
    return CLOUD if current and not pending_order(directory, volume) else MISSING


def in_cloud(directory, volume, ledger=None):
    """The state of a volume that is only in the cloud, or None.  The usual
    volume costs one look at its image.  ledger: when the caller has it.
    OSError: as place()'s."""
    if (not reading.absent(Path(directory) / f'{volume}.aws')
            or reading.absent(path(directory, volume))):
        return None
    if ledger is None:
        try:
            ledger = Ledger(directory, volume)
        except RecoveryRequired:
            return None
    return read(directory, volume) if place(directory, volume, ledger) == CLOUD else None


def unrooted_copy(directory, volume):
    """The state of a volume that has a copy and no valid ledger to say
    whether it is the last one: neither made blank nor replaced, or the copy
    would be forgotten.  With no ledger at all, only while its image is
    missing (the first mount roots one on an image that is there) and no order
    cut half way will put one in its place."""
    state = read(directory, volume)
    if state is None or state['copy'] is None:
        return None
    try:
        if Ledger(directory, volume).latest is not None:
            return None
    except RecoveryRequired:
        return state
    return (state if _absent(Path(directory) / f'{volume}.aws')
            and not pending_order(directory, volume) else None)


def rebuild_text(volume):
    return f'COPY IN THE CLOUD: REBUILD {volume}'


def recall_text(volume):
    """Why an order that needs the image does nothing."""
    return f'{volume} IS IN THE CLOUD: RECALL IT FIRST'


def half_way_text(volume):
    """Why nothing takes its image away nor puts one there."""
    return (f'{volume} HAS AN ORDER THAT A CUT LEFT HALF WAY: THE NEXT PASS OF THE MAINTENANCE, OR '
            'THE NEXT START OF THE SERVER, ENDS IT')


# -- what the orders and the start do with it --------------------------------------------

def retire_copy(directory, volume, folder, now=None):
    """After a reclaim, a return to scratch or a replacement: the copy of what
    the volume was is an old one, tied to the quarantine folder (its name)
    that keeps the rest of it.  The order is done: a failure is said, and the
    copy is not the current one all the same."""
    def change(state):
        if state is None or state['copy'] is None:
            return None
        latest = Ledger(directory, volume).latest
        if latest is not None and is_current(state, latest['image']):
            return None                     # the same image again: still its copy
        state['old'].append(dict(state['copy'], since=utc_stamp(now),
                                 quarantine=Path(folder).name))
        return dict(state, copy=None, labels=None)
    try:
        if not reading.absent(path(directory, volume)):
            update(directory, volume, change)
    except fence.Fenced:
        raise
    except (RecoveryRequired, OSError, ValueError) as exc:
        logging.error('ETAPE cloud state of %s: its copy could not be noted as an old one: %s',
                      volume, exc)


def kept_copy(state, folder, image):
    """The old copy of what that folder of quarantine keeps (its name), when
    it is of this image; or None."""
    return next((copy for copy in reversed([] if state is None else state['old'])
                 if copy.get('quarantine') == folder
                 and all(copy['image'][name] == image[name] for name in IMAGE)), None)


def take_back(directory, volume, folder, aside, image, labels, now=None):
    """Design 188: `image`, that `folder` of quarantine kept, is the volume's
    again, and so is the copy that was made of it; the copy of what the volume
    was until now is an old one, tied to the folder `aside`.  labels: the
    first ones of the image, or None: it is only in the cloud.  One on the
    disk whose copy is not the last made of the volume (the library built
    again from the bucket would take the other) is left to be copied again;
    one that is not keeps its copy, its only image, until it is (overtaken())."""
    def change(state):
        if state is None or (state['copy'] is not None and is_current(state, image)):
            return None                         # done before a cut
        back = kept_copy(state, folder, image)
        old = list(state['old'])
        if state['copy'] is not None:
            old.append(dict(state['copy'], since=utc_stamp(now), quarantine=aside))
        if back is None or (labels is not None and back['generation'] < state['generation']):
            return dict(state, copy=None, labels=None, old=old)
        old.remove(back)
        return dict(state, labels=labels, old=old, copy={
            name: value for name, value in back.items() if name not in ('since', 'quarantine')})
    if not reading.absent(path(directory, volume)):
        return update(directory, volume, change)
    return None


def _settle_evicted(directory, volume, leftover, abort=None):
    """An eviction cut after it renamed the image and before it removed it.
    abort: as _compute_evidence's."""
    stable = directory / f'{volume}.aws'
    try:
        latest = Ledger(directory, volume).latest
    except RecoveryRequired:
        latest = None
    committed = None
    if latest is not None and latest['image']['name'] == stable.name:
        committed = latest['image']

    def is_committed(file):
        try:
            return committed is not None and _compute_evidence(
                file, stable.name, abort) == committed
        except RecoveryRequired:
            return False
    if _absent(stable):
        if is_committed(leftover):
            replace_file(leftover, stable)
            sync_directory(directory)
            record_evidence(stable, committed)
            logging.warning('ETAPE %s: its eviction was cut: the image is back in its place',
                            volume)
            return 'restored'
    elif is_committed(stable):
        fence.remove(leftover)
        logging.warning('ETAPE %s: what a cut eviction left was removed (%s)', volume,
                        leftover.name)
        return 'removed'
    logging.error('ETAPE %s: %s, left by a cut eviction, is kept: %s', volume, leftover.name,
                  'its ledger does not name it' if _absent(stable) else
                  f'{stable.name} is not what its ledger names')
    return 'kept'


def settle_leftovers(directory):
    """At the server's start, before the recovery: the files that a cut
    eviction or recall left, {file name: 'restored', 'removed' or 'kept'}.
    What a recall had brought is asked for again; what an eviction renamed is
    the image until the image is known to be in its place."""
    directory = Path(directory)
    with os.scandir(directory) as entries:
        names = sorted(e.name for e in entries if _LEFTOVER.fullmatch(e.name))
    done = {}
    for name in names:
        volume, kind = _LEFTOVER.fullmatch(name).groups()
        file = directory / name
        try:
            if not stat.S_ISREG(os.lstat(file).st_mode):
                logging.error('ETAPE %s is not a file: left as it is', name)
                done[name] = 'kept'
            elif kind == 'recall':
                fence.remove(file)
                done[name] = 'removed'
            else:
                done[name] = _settle_evicted(directory, volume, file)
        except fence.Fenced:
            raise
        except OSError as exc:
            logging.error('ETAPE %s not settled: %s', name, exc)
            done[name] = 'kept'
    return done


def say_unrooted(directory, candidates):
    """At the server's start: a line for each of these volumes that has a copy
    and no valid ledger (unrooted_copy).  Returns them."""
    out = []
    for volume in sorted(volumes(directory) & set(candidates)):
        try:
            state = unrooted_copy(directory, volume)
        except OSError as exc:
            logging.error('ETAPE cloud state of %s not read: %s', volume, exc)
            continue
        if state is not None:
            logging.error('ETAPE %s: %s (its ledger is missing or not valid; the copy of %s is in '
                          'bucket %s of %s)', volume, rebuild_text(volume), state['copy']['at'],
                          state['copy']['bucket'], state['copy']['endpoint'])
            out.append(volume)
    return out


# -- the tier, as the rest of the server sees it --------------------------------------------

RECALLING, REFUSED = 'recalling', 'refused'


class NoTier:
    """What the server asks of the cloud (PerDriveStore.cloud, one a library),
    and what one without it answers.  Called from the sessions' workers and
    from the maintenance, at the same time: nothing here waits for the
    network.

      recall(volume)  a mount wants its image: (RECALLING, text), it is on its
                      way (z/OS asks again every few seconds until the mount is
                      done: one job a volume, whoever asks), or (REFUSED, why
                      it will not come).  The text goes to z/OS (ASCII, 256
                      bytes at most) and to the log.
      used(volume)    a session of it ended clean: its image is not evicted
                      for a while, and it is the last one used.
      queue(volume)   nobody waits, but its image has to be here.  True when
                      it is taken, or was already."""

    def __init__(self, directory):
        self.directory = Path(directory)
        self._said = set()

    def recall(self, volume):
        state = read(self.directory, volume)
        copy = None if state is None else state['copy']
        return REFUSED, (f'{volume} IS IN THE CLOUD'
                         + ('' if copy is None else f', BUCKET {copy["bucket"]}')
                         + ': THIS SERVER HAS NO CLOUD CONFIGURED FOR ITS LIBRARY')

    def used(self, volume):
        """Nothing is evicted here."""

    def queue(self, volume):
        if volume not in self._said:
            self._said.add(volume)
            logging.warning('ETAPE %s has to come back from the cloud: %s', volume,
                            self.recall(volume)[1])
        return False
