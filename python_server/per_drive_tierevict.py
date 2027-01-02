"""Design 146.7: a closed tape whose copy is in the cloud leaves the disk, by
an operator's order or by the use of its library's file system.

  1  the store's HEAD, with nothing held: the object is there, whole, and a
     read of it does not wait.  A copy that no sum of the store vouches for
     is read back whole and compared, once;
  2  the administration journal, with nothing held: it is in the folder of the
     first library, and this may be another one (_journal);
  3  the volume is held against the mounts and everything is looked at again,
     with local work only: the ledger, the state, the scratch state, the last
     session, and the image, still the file that was compared.  If it stays
     after all, the journal says that too;
  4  the image takes a name of its own (.VOLSER.<32 hex>.etape-evict.aws), the
     lease is asked for a newer holder, the renamed file is compared with the
     one of step 3, and only that name is removed.  Otherwise it goes back;
  5  the folder's fsync, and its kept evidence is forgotten.

A cut after the rename is settled at the next start
(per_drive_cloudstate.settle_leftovers), or by the node that has the store now
(give_back).  From the first step to the last, the committed image is whole in
the store.

By the use of the disk, a tape that cannot leave for a reason of its own (the
store refuses its object, its image is not read) is said, waits longer each
time and keeps no other: the next one leaves.  When what kept several of them
is over, none waits for as long as it lasted: a recall that needs the room
tries them all the same, one of them is tried each PROBE while no other tape
can leave, and the first that leaves ends the wait of those that stayed for
the same reason.
"""
from collections import namedtuple
import hashlib
import logging
from pathlib import Path
import threading
import uuid

import per_drive_cloudstate as cloudstate
import per_drive_diskspace as diskspace
import per_drive_fence as fence
import per_drive_reading as reading
from per_drive_cloudconfig import STORAGE_CLASSES
from per_drive_durability import (EvidenceAborted, RecoveryRequired, _file_identity,
                                  carry_evidence, forget_evidence, image_evidence, replace_file,
                                  sync_directory)
from per_drive_s3 import CloudError, CloudRefused, CloudStopped
from per_drive_tiercopy import go_on, last_record
from per_drive_tierscan import NoAnswer, closed, not_closed
from per_drive_times import utc_stamp

# z/OS may mount a tape again to go on with a read: not before this (seconds).
RECENT = 15 * 60
FRESH = 60                          # seconds a pass of the folder is good for a list of candidates
FAILURES = 10                       # tapes that fail in a row: it is not each one's
PROBE = 3600                        # seconds between two tries of tapes that wait, of one reason
FREED = 30                          # seconds a file system may take to give the bytes back
JOURNAL = 15                        # seconds that another library waits for the first one's folder

Found = namedtuple('Found', 'latest copy')


class NotEvicted(Exception):
    """Why the volume stays on the disk; busy: it may leave later."""

    def __init__(self, text, busy=False):
        super().__init__(text)
        self.busy = busy


class NoJournal(OSError):
    """The eviction could not be written down first: nothing leaves."""


def _same_file(before, after):
    """Of the same size, time and file, whatever its name (carry_evidence)."""
    return (before[0], before[1], before[3], before[4]) == (after[0], after[1], after[3], after[4])


class Returned:
    """The bytes that a file system gave back since the first tape left it, by
    its free ones and what the recalls have written since.  The most of them
    that was seen: the jobs write too, and nobody counts that."""

    def __init__(self, evictions, library):
        self.evictions, self.library, self.most = evictions, library, 0
        self.jobs = {job: job.bytes for job in self._recalls()}
        self.free = self._free()

    def _free(self):
        return (self.evictions.usage(self.library) or (0, 0))[1]

    def _recalls(self):
        """Those in course in the file system."""
        tier, library = self.evictions.tier, self.library
        with tier.cond:
            return [job for job in tier.recalls.running() if job.library is library
                    or library.device is not None and job.library.device == library.device]

    def look(self):
        free = self._free() - self.free
        for job in self._recalls():
            self.jobs.setdefault(job, 0)
        self.most = max(self.most, free + sum(max(0, job.bytes - before)
                                              for job, before in self.jobs.items()))
        return self.most


class Evictions:
    """For any number of threads: run() claims its volume in the tier."""

    def __init__(self, tier):
        self.tier = tier
        self._rooms = {}                # file system: the lock of who makes room in it
        self._kept = set()              # leftovers that are not to be given back, said once
        self._journals = {}             # directory: the journal of a library that is not the first
        self._writing = None            # the thread that the journal has not given back

    # -- whether it may leave

    def look(self, library, volume, age=0):
        """What the disk says of a volume that may leave now (Found), or
        NotEvicted.  age: seconds since its last use, beside RECENT."""
        tier = self.tier
        row = library.inventory.look(volume)
        owned = library.owned().get(volume)
        if owned is not None:
            raise NotEvicted(f'{volume} IS {owned}', busy=True)
        scratch = library.scratch()
        if scratch is None:
            raise NotEvicted('THE SCRATCH STATE OF ITS LIBRARY IS NOT AVAILABLE')
        if volume in scratch:
            raise NotEvicted(f'{volume} IS SCRATCH')
        if row.order:
            raise NotEvicted(cloudstate.half_way_text(volume))
        if not row.present:
            raise NotEvicted(f'{volume} IS NOT ON THE DISK')
        latest = last_record(library.directory, volume)
        if not closed(latest, volume):
            raise NotEvicted(not_closed(row, latest))
        state = cloudstate.read(library.directory, volume)
        if not cloudstate.is_current(state, latest['image'], *tier.where):
            raise NotEvicted(f'{volume} HAS NO CURRENT COPY IN BUCKET {tier.settings.bucket}')
        now = tier.clock()
        if now - library.touched_at(row) < RECENT:
            raise NotEvicted(f'{volume} WAS USED LESS THAN {RECENT // 60} MINUTES AGO', busy=True)
        if now - library.used_at(row) < age:
            raise NotEvicted(f'{volume} WAS USED LESS THAN {age / 3600:g} HOURS AGO', busy=True)
        return Found(latest, state['copy'])

    def candidates(self, library, age, waiting=False):
        """The volumes that may leave by their use, the oldest use first, as
        the last pass of the folder saw them.  waiting: those of them that are
        not tried again yet, the one tried the longest ago first."""
        rows, inventory, tier = (self.tier.rows(library, FRESH, strict=True), library.inventory,
                                 self.tier)
        owned, scratch, now = library.owned(), library.scratch(), tier.clock()
        if scratch is None:
            return []
        staying = tier.staying(library)
        with tier.cond:
            stays = {volume: library.stays[volume] for volume in staying
                     if volume in library.stays}
        out, later = [], []
        for volume, row in rows.items():
            tier.beat()
            if not row.present or row.order or volume in owned or volume in scratch:
                continue
            state = inventory.state(row)
            if state is None or state['copy'] is None:
                continue
            latest = inventory.latest(row)
            used = library.used_at(row)
            if (closed(latest, volume)
                    and cloudstate.is_current(state, latest['image'], *tier.where)
                    and now - used >= age and now - library.touched_at(row) >= RECENT):
                stay = stays.get(volume)
                if stay is None:
                    out.append((used, volume))
                else:
                    later.append((stay.tried, volume, stay.why))
        later.sort(key=lambda one: one[:2])
        if waiting:
            return [volume for _, volume, _ in later]
        return [volume for _, volume in sorted(out)] or self._probes(later, now)

    @staticmethod
    def _probes(later, now):
        """No other tape can leave.  Several that stayed for the same reason
        may all leave once it is over, and none of them would be tried for
        hours: one is, PROBE seconds after the last of them was."""
        same = {}
        for tried, volume, why in later:
            same.setdefault(why, []).append((tried, volume))
        return [tapes[0][1] for tapes in same.values()
                if len(tapes) > 1 and now - tapes[-1][0] >= PROBE]

    # -- one volume

    def run(self, library, volume, who, age=0, stop=None, before=None):
        """Evict it: the bytes it gave back.  NotEvicted, or CloudUnavailable
        (the store could not say that it has it).  before(): called just
        before its image leaves."""
        tier = self.tier
        stop = stop or tier.stopper()
        with tier.claim(library, volume, 'evict') as mine:
            if not mine:
                raise NotEvicted(f'{volume} IS BEING COPIED OR BROUGHT BACK', busy=True)
            found = self.look(library, volume, age)
            self._stored(library, volume, found.copy, stop)
            identity = self._local(library, volume, found.latest, stop)
            self._unchanged(library, volume, found, identity, age)
            self._journal(library, volume, found, who, stop)
            try:
                with library.store.catalog.maintenance(volume) as held:
                    if not held:
                        raise NotEvicted(f'{volume} IS IN USE', busy=True)
                    self._unchanged(library, volume, found, identity, age)
                    if before is not None:
                        before()
                    self._remove(library, volume, found, identity)
            except NotEvicted as exc:
                self._journal(library, volume, found, who, stop, stays=exc)
                raise
            library.inventory.look(volume)
        with tier.cond:
            stay = library.stays.pop(volume, None)
            if stay is not None:            # what kept it is over, and the others' the same
                for other in [v for v, one in library.stays.items() if one.why == stay.why]:
                    del library.stays[other]
        size = found.latest['image']['size']
        logging.warning('ETAPE %s: ITS IMAGE LEFT THE DISK (%s, BY %s): IT IS IN BUCKET %s', volume,
                        diskspace.size_text(size), who, found.copy['bucket'])
        tier.emit({'event': 'cloud_evicted', 'library': library.name, 'volume': volume,
                   'bytes': size, 'by': who})
        return size

    def _stored(self, library, volume, copy, stop):
        """Step 1.  A copy that is gone or is not the tape is not one: the
        volume is copied again."""
        tier, size = self.tier, copy['image']['size']
        try:
            head = tier.client.head(copy['key'], copy['version_id'], stop)
        except CloudRefused as exc:
            tier.lose(library, volume, copy, f'{exc.code}: ITS OBJECT IS NOT IN THE STORE')
            raise NotEvicted(f'THE STORE NO LONGER HAS THE COPY OF {volume}') from exc
        if head.size != size:
            tier.lose(library, volume, copy, f'ITS OBJECT HAS {head.size} BYTES, NOT {size}')
            raise NotEvicted(f'THE COPY OF {volume} IN THE STORE IS NOT WHOLE')
        if head.archived or head.storage_class not in STORAGE_CLASSES:
            raise NotEvicted(f'THE COPY OF {volume} IS IN THE STORAGE CLASS {head.storage_class}: '
                             'BRINGING IT BACK WOULD WAIT FOR HOURS')
        if copy['read_back'] or tier.settings.checksum == 'sha256' and head.checksum:
            return
        for attempt in (1, 2):
            digest = hashlib.sha256()
            for piece in tier.client.get(copy['key'], 0, size, copy['version_id'], stop):
                digest.update(piece)
            if digest.hexdigest() == copy['image']['sha256']:
                break
            logging.error('ETAPE %s: its copy, read back, is not the tape (read %d of 2)', volume,
                          attempt)
        else:
            tier.lose(library, volume, copy, 'READ BACK, IT IS NOT THE TAPE')
            raise NotEvicted(f'THE COPY OF {volume} IN THE STORE IS NOT THE TAPE')

        def read(state):
            if state is None or state['copy'] is None or state['copy']['key'] != copy['key']:
                return None
            state['copy']['read_back'] = utc_stamp(tier.clock())
            return state
        cloudstate.update(library.directory, volume, read)

    def _local(self, library, volume, latest, stop):
        """The identity of the image on the disk, which is the ledger's.  A
        mount that comes while it is read gets it back at once.  latest: the
        last record of the ledger when this eviction began."""
        image = latest['image']
        path = library.directory / image['name']
        try:
            before = _file_identity(path)
            actual = image_evidence(library.directory, volume, image['name'],
                                    abort=lambda: stop() or volume in library.owned())
            after = _file_identity(path)
        except EvidenceAborted:
            go_on(stop)
            raise NotEvicted(f'{volume} IS MOUNTED', busy=True) from None
        except RecoveryRequired:
            actual = None
        except FileNotFoundError:
            if not reading.absent(path):        # an OSError: its folder does not say
                raise NotEvicted(f'{volume} CHANGED MEANWHILE', busy=True) from None
            raise NotEvicted(f'{volume} IS NOT ON THE DISK') from None
        if actual != image:
            # The store may take minutes to answer.  A job that wrote the tape meanwhile put
            # another record in its ledger before it changed the image: that is no damage.
            if last_record(library.directory, volume) != latest:
                raise NotEvicted(f'{volume} CHANGED MEANWHILE', busy=True)
            raise NotEvicted(f'THE IMAGE OF {volume} ON THE DISK IS NOT THE ONE ITS LEDGER NAMES')
        if before != after:
            raise NotEvicted(f'{volume} CHANGED MEANWHILE', busy=True)
        return after

    def _unchanged(self, library, volume, found, identity, age):
        """It may still leave, and it is what was compared.  A tape that a job wrote
        since has no current copy, and look() would say that: nothing is wrong with it."""
        if last_record(library.directory, volume) != found.latest:
            raise NotEvicted(f'{volume} CHANGED MEANWHILE', busy=True)
        again = self.look(library, volume, age)
        if (again.latest['image'] != found.latest['image']
                or again.copy['key'] != found.copy['key']
                or _file_identity(library.directory / f'{volume}.aws') != identity):
            raise NotEvicted(f'{volume} CHANGED MEANWHILE', busy=True)

    def _journal(self, library, volume, found, who, stop, stays=None):
        """The line of an eviction, on the disk before it goes on; NoJournal
        when it cannot be.  A library whose folder is not the journal's waits
        for that one JOURNAL seconds at most, and then the line is in the
        journal of its own folder: a first library that does not answer fills
        no other's disk.  stays: why the image did not leave after all."""
        tier, image = self.tier, found.latest['image']
        if tier.journal is None:
            return
        line = {
            'operator': who, 'client': 'local', 'method': 'CLOUD', 'path': 'cloud.evict',
            'request': {'library': library.name, 'volume': volume, 'sha256': image['sha256'],
                        'size': image['size'], 'bucket': found.copy['bucket'],
                        'key': found.copy['key']},
            'status': 200 if stays is None else 409,
            'result': f'THE IMAGE OF {volume} ' + (
                'LEAVES THE DISK' if stays is None else f'STAYS ON THE DISK: {stays}')}
        try:
            if library.directory == Path(tier._primary):
                tier.journal.record(line)
            elif not self._written(line, stop):
                own = self._journals.get(library.directory)
                if own is None:
                    own = self._journals[library.directory] = tier.journal.beside(
                        library.directory)
                own.record(line)
        except fence.Fenced:
            raise
        except OSError as exc:
            raise NoJournal(f'THE ADMINISTRATION JOURNAL IS NOT WRITTEN: {exc}') from exc

    def _written(self, line, stop):
        """The line is in the journal of the first library.  False: its folder
        gives an error, or does not answer; while it does not, nothing else
        waits for it."""
        tier, failed = self.tier, []
        if self._writing is not None and self._writing.is_alive():
            return False

        def write():
            try:
                tier.journal.record(line)
            except BaseException as exc:
                failed.append(exc)
        thread = threading.Thread(target=write, name='etape-cloud-journal', daemon=True)
        thread.start()
        limit = tier.monotonic() + JOURNAL
        try:
            while thread.is_alive() and tier.monotonic() < limit:
                go_on(stop)                 # a sign of life too: it is no folder of this library
                thread.join(0.2)
        finally:
            if thread.is_alive():
                self._writing = thread
                tier.left(thread)
        if failed and (isinstance(failed[0], fence.Fenced) or not isinstance(failed[0], OSError)):
            raise failed[0]
        if failed or thread.is_alive():
            logging.error('ETAPE cloud: the administration journal, in the folder of the first '
                          'library, %s: this line is in the etape-state/admin of library %s',
                          f'is not written ({failed[0]})' if failed else 'does not answer',
                          line['request']['library'])
            return False
        return True

    def _remove(self, library, volume, found, identity):
        """Steps 4 and 5, with the volume held."""
        tier, directory, image = self.tier, library.directory, found.latest['image']
        stable = directory / image['name']
        fence.check(directory)
        leaving = directory / f'.{volume}.{uuid.uuid4().hex}.etape-evict.aws'
        try:
            replace_file(stable, leaving)
        except PermissionError as exc:              # Windows: somebody reads it
            raise NotEvicted(f'{volume} IS IN USE', busy=True) from exc
        removed, newer = False, None
        try:
            sync_directory(directory)
            newer = tier.guard()
            if not newer:
                if not _same_file(identity, _file_identity(leaving)):
                    raise NotEvicted(f'{volume} CHANGED MEANWHILE', busy=True)
                fence.remove(leaving)
                removed = True
        except PermissionError as exc:
            raise NotEvicted(f'{volume} IS IN USE', busy=True) from exc
        finally:
            if not removed:
                self._back(volume, leaving, stable, identity, image, alone=not newer)
        if newer:
            fence.trip(f'SUPERSEDED BY EPOCH {newer}')
            fence.check()
        sync_directory(directory)
        forget_evidence(directory, [stable.name])

    @staticmethod
    def _back(volume, leaving, stable, identity, image, alone):
        """The image has its name again.  Never over a file that is there: a
        newer holder may have brought the tape back.  alone: there is none,
        so a file system without hard links can take the rename."""
        try:
            try:
                fence.link(leaving, stable)
            except (fence.Fenced, FileExistsError):
                raise
            except OSError:
                if not alone or not cloudstate._absent(stable):
                    raise
                replace_file(leaving, stable)
            else:
                fence.remove(leaving)
            sync_directory(stable.parent)
            carry_evidence(identity, stable, image)
        except OSError as exc:                      # Fenced too: the next holder settles it
            logging.error('ETAPE %s: %s could not have its name back (%s): the next start settles '
                          'it; the tape is in the cloud meanwhile', volume, leaving.name, exc)

    def give_back(self, library):
        """An image with the name that an eviction gives it, and nobody
        evicting it here: with "ha", the rename of a node that was frozen may
        arrive once this one has the store.  It has its name again, if it is
        the one that the ledger names and nothing has taken its place."""
        directory, stop = library.directory, self.tier.stopper()
        for volume, name in sorted(library.inventory.leaving.items()):
            if name in self._kept:
                continue
            with self.tier.claim(library, volume, 'evict') as mine:
                if not mine:
                    continue
                with library.store.catalog.maintenance(volume) as held:
                    if (not held or not cloudstate._absent(directory / f'{volume}.aws')
                            or cloudstate._absent(directory / name)):
                        continue
                    try:
                        done = cloudstate._settle_evicted(directory, volume, directory / name, stop)
                        if done == 'kept':
                            self._kept.add(name)
                    except fence.Fenced:
                        raise
                    except EvidenceAborted:
                        raise CloudStopped() from None
                    except OSError as exc:
                        logging.error('ETAPE %s: %s could not have its name back: %s', volume, name,
                                      exc)
            self.tier.changed(library, volume)

    # -- by the use of the disk

    @staticmethod
    def usage(library):
        """(total, free) of the library's file system, or None: not known now."""
        try:
            usage = diskspace.disk_usage(library.directory)
        except OSError:
            return None
        return (usage.total, usage.free) if usage.total else None

    def by_use(self, library):
        """From start_percent of the disk used down to stop_percent, over as
        many passes as it takes; the bytes given back in this one."""
        tier, policy = self.tier, library.cloud.evict
        usage = self.usage(library)
        if policy is None or usage is None:
            return 0
        total, free = usage
        allowed = total * (100 - policy.stop_percent) / 100     # free bytes to reach
        if not library.draining:
            if 100 * (total - free) / total < policy.start_percent:
                library.full_said = False
                return 0
            library.draining = True
        given, leaving = 0, self._each(library, policy.min_age_hours * 3600, tier.stopper())
        while free < allowed and (size := next(leaving, None)) is not None:
            given += size
            # A file system may give the bytes back later: what was removed
            # counts, or tapes would leave for the same bytes twice.
            free = max(free + size, (self.usage(library) or (0, 0))[1])
        if free >= allowed:
            library.draining = library.full_said = False
        elif not given and not library.full_said:
            library.full_said = True
            logging.warning('ETAPE WARNING: LIBRARY %s: %.1f %% OF ITS DISK IS USED AND NO TAPE '
                            'CAN LEAVE IT NOW (evict FROM %g TO %g %%): THOSE LEFT HAVE NO '
                            'CURRENT COPY, ARE IN USE, WERE USED LESS THAN %g HOURS AGO OR COULD '
                            'NOT LEAVE (%d)',
                            library.name, 100 * (total - free) / total, policy.start_percent,
                            policy.stop_percent, policy.min_age_hours, len(library.stays))
            tier.emit({'event': 'cloud_nothing_to_evict', 'library': library.name,
                       'used_percent': round(100 * (total - free) / total, 1)})
        return given

    def _turns(self, library, age, waited):
        """(volume, whether it was waiting to be tried again) of each candidate.
        waited: a job waits for the room, so those that wait are tried too,
        after the others."""
        tried = set()
        for waiting in (False, True) if waited else (False,):
            for volume in self.candidates(library, age, waiting):
                if volume not in tried:
                    tried.add(volume)
                    yield volume, waiting

    def _each(self, library, age, stop, before=None, waited=False):
        """The bytes of each candidate that leaves, one after another, until
        FAILURES of them fail in a row.  Raises when it is not one tape: the
        store answers about nothing, the journal is not written, or so many
        failed and none has left; for a job that waits (waited), those are
        only tapes that cannot leave."""
        left, failures = False, 0
        for volume, waiting in self._turns(library, age, waited):
            go_on(stop)
            try:
                size = self.run(library, volume, 'SERVER', age, stop, before)
            except NotEvicted as exc:
                if exc.busy:
                    continue
                self.tier.stays(library, volume, exc)
                failures += waiting
            except (fence.Fenced, CloudStopped, NoAnswer, NoJournal):
                raise
            except Exception as exc:
                if isinstance(exc, CloudError) and not self.tier.answers(library, stop):
                    raise
                self.tier.stays(library, volume, exc)
                failures += 1
                if failures >= FAILURES and not left and not waited:
                    raise
            else:
                left, failures = True, 0
                yield size
            if failures >= FAILURES:
                return

    def _room(self, library):
        """The lock of the library's file system: two recalls never make room
        for the same bytes, and one whose folder hangs keeps no other's."""
        try:
            device = diskspace.device_of(library.directory)
        except OSError:
            device = None
        with self.tier.cond:
            library.device = device
            return self._rooms.setdefault(library.name if device is None else device,
                                          threading.Lock())

    def make_room(self, library, short, stop):
        """For a recall: evict by use until short() (the bytes that are
        missing) is 0.  A file system may give the bytes back later: no other
        tape leaves for those that are still to come, unless they would not be
        enough: other recalls begin, and the jobs write, meanwhile.  False:
        nothing else can leave, or in FREED seconds nothing came back."""
        age, back = library.cloud.evict.min_age_hours * 3600, None
        gone = last = 0                     # bytes that left, and those of the last tape
        limit = 0.0

        def before():
            nonlocal back
            if not gone:
                back = Returned(self, library)
        with self._room(library):
            leaving = self._each(library, age, stop, before, waited=True)
            while (missing := short()) > 0:
                came = back.look() if gone else 0
                late = self.tier.monotonic() >= limit
                # But for half of a tape everything is back: the jobs wrote.
                if missing > gone - came or gone - came <= last / 2 or late and came > 0:
                    size = next(leaving, None)
                    if size is not None:
                        gone, last = gone + size, size
                        limit = self.tier.monotonic() + FREED
                        continue
                    if missing > gone - came:
                        return False
                if late:
                    return False
                go_on(stop)
                self.tier.rest(1)
        return True
