"""Design 146.6: the copy of a closed volume to the cloud, one volume a call.

  1  the volume's state gets `pending`: the generation, the keys and, once
     the store gave it, the upload_id;
  2  the image goes in parts: each is read with the file opened and closed
     for it (an image that is open cannot be replaced on Windows), and before
     each, and each time a slow one takes the file again, the permit and the
     ledger are looked at;
  3  the SHA-256 of everything read has to be the ledger's before the upload
     is completed;
  4  the store's HEAD: the size and, with sums, the sum;
  5  the manifest;
  6  the state: this is `copy`, and the one before it an old one.

The copy reads the image and never changes it, so a job may mount the tape
meanwhile; one that writes makes the ledger say so before the image changes,
and the upload is aborted.  Nothing in the store is ever deleted: a cut at
any point leaves at most an object that no state names, and an upload that
the next copy, or the next start, aborts by its upload_id.
"""
import hashlib
import threading
import time

import per_drive_cloudmanifest as cloudmanifest
import per_drive_cloudstate as cloudstate
import per_drive_fence as fence
import per_drive_reading as reading
import per_drive_s3 as s3
from per_drive_durability import Ledger, RecoveryRequired
from per_drive_layout import ledger_path
from per_drive_reading import stat as stat_of
from per_drive_s3 import CloudError, CloudRefused, CloudStopped, CloudUnavailable
from per_drive_scratchsync import first_labels
from per_drive_tierscan import closed
from per_drive_times import utc_stamp

MIB = 1 << 20
PART, PARTS = 16 * MIB, 10000       # the smallest part, and the most of an object
SLICE = MIB // 4
# Seconds an image is kept open, and one SLICE more: a job's rename waits 1 s
# for it, on a disk that gives 1 MB/s too.
HOLD = 0.3
TICK = 0.2
# What a store answers to an upload_id that is not one of its own (the bucket
# of the configuration is another one): nothing is left to abort there.
NOT_ITS_UPLOAD = ('InvalidArgument', 'NoSuchKey')


class ImageMoved(Exception):
    """The ledger no longer says that the image is the one being copied."""


class WrongImage(Exception):
    """The image on the disk is not the one its ledger names."""


def part_size(size):
    """Bytes of each part of an image: whole MiB, and at most PARTS parts."""
    return max(PART, -(-size // (PARTS * MIB)) * MIB)


def last_record(directory, volume):
    """The last record of the volume's ledger; None: it has none, or it is
    not valid."""
    try:
        return Ledger(directory, volume).latest
    except RecoveryRequired:
        return None


def retired(state, now, quarantine=None):
    """A state whose copy is no longer the tape's: it is an old one."""
    old = dict(state['copy'], since=utc_stamp(now),
               **({} if quarantine is None else {'quarantine': quarantine}))
    return dict(state, copy=None, labels=None, old=state['old'] + [old])


def go_on(stop):
    """Raise what ends an operation, as the client does between two bytes."""
    if stop():
        raise CloudStopped()


class Budget:
    """The bytes a second of every copy together (mb_per_second; 0: no
    limit).  A part waits until the parts before it have paid."""

    def __init__(self, mb_per_second, clock=time.monotonic, sleep=time.sleep):
        self.rate = mb_per_second * MIB
        self.clock, self.sleep = clock, sleep
        self._lock = threading.Lock()
        self._free = 0.0

    def take(self, size, stop):
        if not self.rate:
            return
        with self._lock:
            start = max(self.clock(), self._free)
            self._free = start + size / self.rate
        while (left := start - self.clock()) > 0:
            go_on(stop)
            self.sleep(min(TICK, left))


class _Watch:
    """The ledger of a volume while its image is read.  Its time and size say
    that nothing was appended; what was, that the image is still that one
    and nobody has begun to write on it."""

    def __init__(self, directory, volume):
        self.directory, self.volume = directory, volume
        self.path = ledger_path(directory, volume)
        self.key = self._now()
        self.latest = None if self.key is None else last_record(directory, volume)
        if not closed(self.latest, volume):
            raise ImageMoved(f'{volume} is not closed')

    def _now(self):
        found = stat_of(self.path)
        return None if found is None else (found.st_mtime_ns, found.st_size, found.st_ino)

    def check(self):
        now = self._now()
        if now == self.key:
            return
        latest = None if now is None else last_record(self.directory, self.volume)
        if (latest is None or latest['state'] not in ('CLEAN', 'MOUNTED')
                or latest['image'] != self.latest['image']):
            raise ImageMoved(f'{self.volume} was written, or it is another tape, while it was '
                             'copied')
        self.key = now


def read_part(path, start, length, between=lambda: None):
    """The bytes [start, start + length) of an image; EOFError when it ends
    before.  A long part lets go of the file every HOLD seconds, and between()
    ends it before it takes the file again: who wants to rename the image
    looks for it every 50 ms, and would never find it free in between.  It is
    asked too before a read that the folder cut is made again."""
    data = bytearray(length)
    view, at = memoryview(data), 0
    while at < length:
        if at:
            between()
        with reading.open_read(path, buffering=0, each=between) as stream:
            stream.seek(start + at)
            limit = time.monotonic() + HOLD
            while at < length:
                count = stream.readinto(view[at:at + SLICE])
                if not count:
                    raise EOFError(f'{path} ends before {start + length} bytes')
                at += count
                if time.monotonic() >= limit:
                    break
    return data


def settle(tier, library, volume, stop, pending=None):
    """Abort the upload of a copy that was cut, by its upload_id, and forget
    it.  CloudError when the store could not say that it is gone: the state
    keeps it.  True when there was one.  pending: the one in course, whose id
    the state may not have; None: the state's.  An upload with no id noted
    (the process ended as the store answered) is left to the bucket's own
    rules: by its key it could be another server's."""
    if pending is None:
        state = cloudstate.read(library.directory, volume)
        pending = None if state is None else state['pending']
        if pending is None:
            return False
    if pending['upload_id']:
        fence.check(library.directory)      # D223: it may be the copy of who has the folder now
        try:
            tier.client.abort_upload(pending['key'], pending['upload_id'], stop)
        except CloudError as exc:
            if exc.code not in NOT_ITS_UPLOAD:
                raise

    def forget(state):
        if (state is None or state['pending'] is None
                or state['pending']['key'] != pending['key']):
            return None
        return dict(state, pending=None)
    cloudstate.update(library.directory, volume, forget)
    return True


class Copy:
    """One copy of one volume.  run() gives the copy as the state keeps it;
    ImageMoved, WrongImage, CloudError, OSError (a file of this system) or
    Fenced otherwise, and the state then says what the store may still have.
    progress(bytes): the bytes of the image that are in the store."""

    def __init__(self, tier, library, volume, stop, progress):
        self.tier, self.library, self.volume = tier, library, volume
        self.client, self.settings = tier.client, tier.settings
        self.stop, self.progress = stop, progress
        self.directory = library.directory
        self.path = self.directory / f'{volume}.aws'
        self.watch = _Watch(self.directory, volume)
        self.image = {name: self.watch.latest['image'][name] for name in cloudstate.IMAGE}
        self.pending = None
        self.part = part_size(self.image['size'])
        self.whole = False          # the store has the object: there is no upload to abort

    def run(self):
        settle(self.tier, self.library, self.volume, self.stop)
        self._begin()
        try:
            stored, expected, labels = self._send()
            self.whole = True
            head = self._head(stored, expected)
            made = self._made(head)
            data = self._manifest(made, head, labels)
            fence.check(self.path)
            self.client.put(made['manifest'], data, self.stop)
        except fence.Fenced:
            raise
        except Exception:
            self._undo()
            raise
        return self._done(made, labels)

    # -- 1: what is begun

    def _begin(self):
        library, now = self.library, self.tier.clock()
        state = cloudstate.read(self.directory, self.volume)
        generation = cloudstate.next_generation(None if state is None else state['generation'], now)
        names = (self.settings.prefix, self.tier.store_id(), library.name, self.volume, generation,
                 self.image['sha256'])
        self.pending = dict(generation=generation, key=s3.image_key(*names),
                            manifest=s3.manifest_key(*names), upload_id=None)
        # A manifest that cannot be made is known before the bytes go.
        self._manifest(self._made(None), None, None)
        self._note(self.pending, generation)

    def _note(self, pending, generation=None):
        def change(state):
            state = state or cloudstate.new(self.library.name, self.volume)
            if generation is not None:
                state.update(library=self.library.name, generation=generation)
            return dict(state, pending=pending)
        cloudstate.update(self.directory, self.volume, change)
        self.pending = pending or self.pending

    def _undo(self):
        """After a failure: the upload is aborted and forgotten, or the state
        keeps its id for the next one.  A pause has ended self.stop, and the
        abort is still made."""
        try:
            if self.whole or self.pending['upload_id'] is None:
                self._note(None)
            else:
                settle(self.tier, self.library, self.volume, self.tier.stopper(),
                       self.pending)
        except fence.Fenced:
            raise
        except (CloudError, OSError):
            pass                            # `pending` stays: settle() again

    # -- 2 and 3: the bytes

    def _still(self):
        go_on(self.stop)
        self.watch.check()

    def _read(self, start, length):
        try:
            return read_part(self.path, start, length, self._still)
        except (EOFError, FileNotFoundError) as exc:
            self.watch.check()
            raise WrongImage(f'the image of {self.volume} on the disk is not whole: it is not the '
                             'one its ledger names') from exc

    def _sure(self, digest):
        """The labels, once everything read is the ledger's image and that is
        still the volume's."""
        if digest.hexdigest() != self.image['sha256']:
            self.watch.check()
            raise WrongImage(f'the image of {self.volume} on the disk is not the one its ledger '
                             'names: its copy was aborted')
        labels = first_labels(self.path, self.volume)
        self.watch.check()                  # after the labels: they are of this image too
        fence.check(self.path)
        return labels

    def _next(self, start, length):
        self.tier.budget.take(length, self.stop)
        self._still()
        return self._read(start, length)

    def _send(self):
        """(Stored, the sum it should have, the labels)."""
        size, key, digest = self.image['size'], self.pending['key'], hashlib.sha256()
        if size <= self.part:
            body = self._next(0, size)
            digest.update(body)
            labels = self._sure(digest)
            stored = self.client.put(key, body, self.stop)
            self.progress(size)
            return stored, s3._base64(digest.digest()), labels
        upload_id = self.client.create_upload(key, self.stop)
        self.pending = dict(self.pending, upload_id=upload_id)
        self._note(self.pending)
        parts = []
        for number, start in enumerate(range(0, size, self.part), 1):
            body = self._next(start, min(self.part, size - start))
            digest.update(body)
            fence.check(self.path)
            parts.append(self.client.put_part(key, upload_id, number, body, self.stop))
            self.progress(min(size, start + self.part))
        labels = self._sure(digest)
        stored = self.client.complete_upload(key, upload_id, parts, self.stop)
        return stored, s3.composite_sha256(part.sha256 for part in parts), labels

    # -- 4 to 6: what the store has

    def _head(self, stored, expected):
        try:
            head = self.client.head(self.pending['key'], stored.version_id, self.stop)
        except CloudRefused as exc:
            raise CloudUnavailable(exc.code, 'the store does not have the object it has just '
                                   'taken', exc.status) from None
        if head.size != self.image['size']:
            raise CloudUnavailable('WrongSize', f'the store has {head.size} bytes of '
                                   f'{self.volume}, not {self.image["size"]}')
        if self.settings.checksum == 'sha256' and head.checksum != expected:
            raise CloudUnavailable('WrongChecksum', 'the store gives '
                                   + ('no sum' if head.checksum is None else 'another sum')
                                   + f' of {self.volume}')
        return head._replace(version_id=head.version_id or stored.version_id)

    def _made(self, head):
        return {'generation': self.pending['generation'], 'endpoint': self.settings.endpoint,
                'bucket': self.settings.bucket, 'key': self.pending['key'],
                'manifest': self.pending['manifest'],
                'version_id': None if head is None else head.version_id, 'image': self.image,
                'at': utc_stamp(self.tier.clock()), 'read_back': None}

    def _manifest(self, made, head, labels):
        config, policy = self.library.config, self.library.store.policy
        return cloudmanifest.build(
            self.tier.store_id(), self.library.name, self.volume, made['generation'], self.image,
            made['key'], self.part, policy.media_for(self.volume), config.drive_type, labels,
            version_id=made['version_id'], checksum=None if head is None else head.checksum,
            at=made['at'], folder=str(self.directory))

    def _done(self, made, labels):
        """A tape written, reclaimed or replaced since the last look keeps
        the copy as an old one."""
        def change(state):
            state, now = state or cloudstate.new(self.library.name, self.volume), self.tier.clock()
            latest = last_record(self.directory, self.volume)
            new = dict(state, copy=made, labels=labels)
            if latest is not None and cloudstate.is_current(new, latest['image']):
                if state['copy'] is not None:
                    new['old'] = retired(state, now)['old']
                state = new
            else:
                state['old'] = retired(new, now)['old']
            state.update(library=self.library.name, pending=None,
                         generation=max(state['generation'], made['generation']))
            return state
        cloudstate.update(self.directory, self.volume, change)
        return made
