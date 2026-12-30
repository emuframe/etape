"""Design 146.8: a tape that is only in the cloud comes back to the disk.

One job a volume, whoever asks for it: a mount (z/OS asks again every few
seconds, on a session or on another), an operator or the library's
maintenance.  ask() never waits for the network, and touches no folder but its
library's: it says how far the job is.

AT_ONCE jobs in course, in the server and in a library, and one of its own a
library always: a job that has not moved for STUCK seconds (a folder that does
not answer) is not counted for the other libraries.  So there is always one
thread more than jobs in course (_hire).

  1  room: what the file system has free, less the image and less what the
     other recalls have still to write, stays above the critical margin of
     the library's disk space.  A library that evicts makes it; one that
     does not refuses at once and says what is missing;
  2  the object comes to .VOLSER.<32 hex>.etape-recall.aws, hashed as it is
     written, and goes on from the byte where a cut left it.  A sum that is
     not the ledger's is worth one more read of the whole before the refusal;
  3  its fsync;
  4  with the volume held against the mounts, the ledger still names that
     image and it is still missing: the rename, the folder's fsync, and the
     evidence is kept, so the mount does not read the image again.

A job that nobody waits for (the maintenance's, for a SCRATCH tape) takes
nothing from the others: no tape leaves the disk for it, it comes only while
the disk stays below its warning and below the use that makes tapes leave it,
one that somebody waits for does not count it, and if its room is needed after
all, it stops and gives it back.

CloudRefused ends a job at once.  CloudUnavailable is tried again while
somebody waits (WAITS), up to STILL seconds without a byte in any recall of
the server: a long queue and a slow link are not failures.  How a job failed
is the answer for REMEMBERED seconds, to those who waited for it; who asks
later starts another, and so does who asks after one that nobody waited for.
That nobody waited for it is never an answer: who asks does.
"""
import errno
import hashlib
import itertools
import logging
import threading
import uuid

import per_drive_cloudstate as cloudstate
import per_drive_diskspace as diskspace
import per_drive_fence as fence
from per_drive_cloudstate import RECALLING, REFUSED
from per_drive_diskspace import size_text
from per_drive_durability import (Ledger, RecoveryRequired, absent, confirm_written,
                                  record_evidence, replace_file, sync_directory)
from per_drive_s3 import CloudError, CloudRefused, CloudStopped, CloudUnavailable, NOT_THERE
from per_drive_tiercopy import go_on, last_record
from per_drive_tierscan import closed
from per_drive_times import utc_stamp

AT_ONCE = 4
STUCK = 60                          # seconds
TURN = 5                            # seconds to the next look for a turn that time gives
WAITS = 120                         # seconds after a mount asked that it still waits
STILL = 30 * 60
REMEMBERED = 30
AGAIN, AGAIN_MAX = 2, 30            # seconds: the first wait after a failure, doubled each time
BUSY = 0.25                         # seconds between two tries to hold the volume
ENOUGH = 20 << 30                   # the most that a recall for a waiting mount leaves free (D222)
MOUNT, ORDER, QUEUE = 'mount', 'order', 'queue'


class NoRecall(Exception):
    """Why the tape does not come: a text for z/OS."""


class NobodyWaits(NoRecall):
    """There is no room for one that nobody waits for: there may be for a job."""


class GivesWay(Exception):
    """A job that nobody waits for gives its room to one that somebody does."""


class Job:
    """One recall.  Its fields change under the tier's lock."""

    def __init__(self, library, volume, copy, number, now):
        self.library, self.volume, self.copy, self.number = library, volume, copy, number
        self.size = copy['image']['size']
        self.asked = None           # when a mount last asked for it
        self.ordered = False        # by an operator: it waits as long as it takes
        self.since = now            # when it entered the queue (wall clock)
        self.started = None         # and when it began; began, by the clock of the waits
        self.began = self.moved = now
        self.bytes, self.attempts, self.error = 0, 0, None
        self.running = self.yields = False

    def waited(self, now):
        return self.ordered or self.asked is not None and now - self.asked < WAITS


class Recalls:
    def __init__(self, tier):
        self.tier = tier
        self._jobs = {}             # (library, volume): Job
        self._failed = {}           # the same: (when, text)
        self._numbers = itertools.count()
        self._last_byte = 0.0       # of any recall
        self.threads = AT_ONCE      # those the tier starts, and those of _hire()

    # -- who asks

    def ask(self, library, volume, why):
        """(RECALLING, how far it is) or (REFUSED, why it will not come).
        OSError (volume_untouched, as the store's): its folder does not say
        now where the tape is, which is no reason that it will not."""
        tier, key = self.tier, (library.name, volume)
        with tier.cond:
            now = tier.monotonic()
            if tier.closing.is_set():
                return RECALLING, f'RECALL {volume} WAITS FOR THE SERVER TO START AGAIN'
            job = self._jobs.get(key)
            if job is not None:
                return RECALLING, self._asked(job, why, now)
            failed = self._failed.get(key)
            if failed is not None and why != ORDER and now - failed[0] < REMEMBERED:
                return REFUSED, failed[1]
        try:
            copy = self._wanted(library, volume)
            if copy is None:
                return RECALLING, f'{volume} IS BACK ON THE DISK'
            self._room(library, copy['image']['size'], waited=why != QUEUE)
        except NoRecall as exc:
            return REFUSED, str(exc)
        except OSError as exc:
            exc.volume_untouched = True
            raise
        with tier.cond:
            now = tier.monotonic()
            if tier.closing.is_set():
                return RECALLING, f'RECALL {volume} WAITS FOR THE SERVER TO START AGAIN'
            job = self._jobs.get(key)
            if job is None:
                self._failed.pop(key, None)
                job = self._jobs[key] = Job(library, volume, copy, next(self._numbers),
                                            tier.clock())
                tier.wake()
            return RECALLING, self._asked(job, why, now)

    def _asked(self, job, why, now):
        if why == MOUNT:
            job.asked = now
        elif why == ORDER:
            job.ordered = True
        if not job.running:
            before = self._order(now).index(job)
            return (f'RECALL {job.volume} QUEUED, '
                    + (f'{before} BEFORE IT' if before else 'THE NEXT'))
        done = 100 if not job.size else 100 * job.bytes // job.size
        return (f'RECALL {job.volume} {done} % OF {size_text(job.size)}'
                + ('' if job.error is None else f', TRYING AGAIN: {job.error.code}'))

    def _order(self, now):
        """The jobs that have not begun, the next one first: those somebody
        waits for before the maintenance's."""
        return sorted((job for job in self._jobs.values() if not job.running),
                      key=lambda job: (not job.waited(now), job.number))

    def _wanted(self, library, volume):
        """The copy to bring, read now; None: its image is on the disk.
        OSError: its folder does not say."""
        directory = library.directory
        try:
            ledger = Ledger(directory, volume)
            state = cloudstate.in_cloud(directory, volume, ledger)
        except RecoveryRequired:
            state = None
        if state is None:
            if not absent(directory / f'{volume}.aws'):
                return None
            raise NoRecall(self._why_not(directory, volume))
        copy, where = state['copy'], self.tier.where
        if (copy['endpoint'], copy['bucket']) != where:
            raise NoRecall(f'{volume} IS IN ANOTHER CLOUD, BUCKET {copy["bucket"]} OF '
                           f'{copy["endpoint"]}: THIS SERVER USES {where[1]} OF {where[0]}')
        return copy

    @staticmethod
    def _why_not(directory, volume):
        """Of a volume that is neither on the disk nor in the cloud."""
        latest = last_record(directory, volume)
        if (cloudstate.pending_order(directory, volume) and closed(latest, volume)
                and cloudstate.is_current(cloudstate.read(directory, volume), latest['image'])):
            return cloudstate.half_way_text(volume)
        return f'{volume} HAS NO CURRENT COPY IN THE CLOUD'

    # -- the room

    @staticmethod
    def _most(library, waited):
        """The used percent of the disk that a recall may leave."""
        policy = getattr(library.config, 'disk_space', None) or diskspace.DiskSpacePolicy()
        if waited:
            return policy.critical_percent
        evict = library.cloud.evict
        return min(policy.warn_percent, 100 if evict is None else evict.start_percent)

    def _reserve(self, library, total, waited):
        """The bytes that a recall leaves free.  D222: for one that somebody
        waits for, at most ENOUGH: 5 % of a disk of 8 TB is 400 GB, and a
        mount was refused with room for hundreds of tapes."""
        left = total * (100 - self._most(library, waited)) / 100
        return min(left, ENOUGH) if waited else left

    def _short(self, library, size, job=None, waited=True):
        """(the bytes that are missing to bring `size`: 0 or less, none; the
        jobs in course that nobody waits for).  What those have written counts
        as free: they give it back.  job: the one that begins, which counts
        the others that have begun; else all of them.  waited: somebody waits
        for it; else those that somebody waits for count, begun or not."""
        # Of the other libraries, the one that each had when it asked: their
        # folders are not touched here.
        device = library.device = self._device(library)
        usage = self.tier.evictions.usage(library)
        if usage is None:
            return 0, []                        # not known: the write itself says it
        total, free = usage
        with self.tier.cond:
            now = self.tier.monotonic()
            others = [other for other in self._jobs.values() if other is not job and (
                other.library is library
                or device is not None and other.library.device == device)]
            quiet = [other for other in others if waited and other.running
                     and not other.waited(now)]
            coming = sum(other.size - other.bytes for other in others
                         if (other.waited(now) and (job is None or other.running) if waited
                             else job is None or other.running or other.waited(now)))
            free += sum(other.bytes for other in quiet)
        return size + coming + self._reserve(library, total, waited) - free, quiet

    @staticmethod
    def _device(library):
        try:
            return diskspace.device_of(library.directory)
        except OSError:
            return None

    def _room(self, library, size, job=None, waited=True):
        """NoRecall when the library cannot make the room that is missing."""
        short, quiet = self._short(library, size, job, waited)
        if not waited:
            if short > 0:
                raise NobodyWaits('NOBODY WAITS FOR IT, AND WITH IT THE USE OF THE DISK WOULD '
                                  f'PASS {self._most(library, False):g} %')
            return
        if job is not None and (short <= 0 or library.cloud.evict is not None):
            short = self._cleared(library, size, job, short, quiet)
        if short <= 0:
            return
        if library.cloud.evict is None or job is not None and not self.tier.evictions.make_room(
                library, lambda: self._short(library, size, job)[0], self.tier.stopper()):
            raise NoRecall(f'NO ROOM ON THE DISK FOR {size_text(size)}: '
                           f'{size_text(int(short) + 1)} '
                           'ARE MISSING')

    def _cleared(self, library, size, job, short, quiet):
        """The bytes that are missing once those that nobody waits for have
        stopped, if there is no room for them too.  One that does not stop
        (STUCK) gives nothing back."""
        tier, limit = self.tier, self.tier.monotonic() + STUCK
        while quiet and short + sum(other.size for other in quiet) > 0:
            with tier.cond:
                for other in quiet:
                    other.yields = True
            if tier.monotonic() >= limit:
                return short + sum(other.bytes for other in quiet)
            go_on(tier.stopper())
            tier.rest(BUSY)
            short, quiet = self._short(library, size, job)
        return short

    def _give_way(self, job):
        with self.tier.cond:
            if job.yields and not job.waited(self.tier.monotonic()):
                raise GivesWay

    # -- the job

    def _full(self, now):
        """The libraries that have the jobs in course that they may."""
        running = self.running()
        return {library for library in {job.library for job in running}
                if sum(job.library is library or now - job.moved < STUCK
                       for job in running) >= AT_ONCE}

    def _hire(self):
        """One more thread: every one has a job, and a job that hangs keeps
        its own."""
        thread = threading.Thread(target=self.tier._loop, args=(self.next,), daemon=True,
                                  name=f'etape-cloud-recall-{self.threads}')
        try:
            thread.start()
        except RuntimeError as exc:             # the system gives no more
            logging.error('ETAPE cloud: no more threads for the recalls: %s', exc)
            with self.tier.cond:
                self.threads -= 1
        else:
            self.tier._threads.append(thread)

    def next(self):
        """The body of a recall thread: one job, or the seconds to wait."""
        tier = self.tier
        with tier.cond:
            now = tier.monotonic()
            waiting, full = self._order(now), self._full(now)
            job = next((job for job in waiting if job.library not in full
                        and tier.claimed(job.library, job.volume) is None), None)
            if job is None:
                return TURN if waiting else 60
            job.running, job.started = True, tier.clock()
            job.began = job.moved = now
            hire = len(self.running()) >= self.threads
            self.threads += hire
        if hire:
            self._hire()
        with tier.claim(job.library, job.volume, 'recall') as mine:
            if not mine:
                with tier.cond:
                    job.running, job.started = False, None
                return BUSY
            self._run(job)
        return 0

    def _run(self, job):
        tier, library, volume = self.tier, job.library, job.volume
        text, answer = None, True
        try:
            took = self._bring(job)
        except (fence.Fenced, CloudStopped):
            self._end(job, None)
            raise
        except GivesWay:
            self._end(job, None)
            logging.warning('ETAPE %s: ITS RECALL STOPS: ITS ROOM IS FOR A TAPE THAT A JOB WAITS '
                            'FOR', volume)
            return
        except NoRecall as exc:
            text, answer = str(exc), not isinstance(exc, NobodyWaits)
        except CloudError as exc:
            text = (f'{volume} DID NOT COME FROM THE CLOUD: {exc.code}'
                    + (f' ({exc.status})' if exc.status else ''))
            if isinstance(exc, CloudRefused):
                logging.error('ETAPE %s: the store refuses its copy: %s', volume, exc)
        except OSError as exc:
            text = (f'NO ROOM ON THE DISK FOR {size_text(job.size)}'
                    if exc.errno in (errno.ENOSPC, errno.EDQUOT)
                    else f'{volume} DID NOT COME FROM THE CLOUD: {type(exc).__name__} ON THE DISK')
            logging.error('ETAPE %s: its image could not be written: %s', volume, exc)
        except Exception:
            logging.exception('ETAPE recall of %s failed', volume)
            text = f'{volume} DID NOT COME FROM THE CLOUD: SEE THE LOG OF THE SERVER'
        self._end(job, text if answer else None)
        if text is None:
            if took:
                logging.warning('ETAPE %s: BACK FROM THE CLOUD, %s IN %.0f S', volume,
                                size_text(job.size), tier.monotonic() - job.began)
                tier.emit({'event': 'cloud_recalled', 'library': library.name, 'volume': volume,
                           'bytes': job.size})
        else:
            logging.error('ETAPE %s: NOT RECALLED: %s', volume, text)
            tier.emit({'event': 'cloud_recall_failed', 'library': library.name, 'volume': volume,
                       'reason': text})

    def _end(self, job, text):
        key = (job.library.name, job.volume)
        with self.tier.cond:
            self._jobs.pop(key, None)
            now = self.tier.monotonic()
            self._failed = {name: failed for name, failed in self._failed.items()
                            if now - failed[0] < REMEMBERED}
            if text is not None and (job.ordered or job.asked is not None):
                self._failed[key] = now, text
        self.tier.changed(job.library, job.volume)

    def _bring(self, job):
        """True: brought; False: it was there already."""
        library, volume = job.library, job.volume
        copy = self._wanted(library, volume)
        if copy is None:
            return False
        with self.tier.cond:
            job.copy, job.size = copy, copy['image']['size']
        temporary = library.directory / f'.{volume}.{uuid.uuid4().hex}.etape-recall.aws'
        published = False

        def reading():
            self._give_way(job)
            go_on(self.tier.stopper())
            with self.tier.cond:
                job.moved = self.tier.monotonic()       # its folder answers (_full)
        try:
            self._room_for(job)
            for attempt in (1, 2):
                if self._download(job, temporary) != copy['image']['sha256']:
                    wrong = (f'THE COPY OF {volume} IN THE STORE IS NOT THE TAPE: ITS SUM IS '
                             'WRONG')
                elif not confirm_written(temporary, copy['image'], library.directory,
                                         reading):
                    wrong = f'THE FILE SERVER DOES NOT HOLD WHAT WAS WRITTEN OF {volume}'
                else:
                    break
                logging.error('ETAPE %s: %s (%d of 2)', volume, wrong, attempt)
            else:
                raise NoRecall(wrong)
            published = self._publish(job, temporary)
        finally:
            if not published:
                try:
                    fence.remove(temporary, missing_ok=True)
                except OSError:                 # Fenced too: the next start removes it
                    pass
        self._used(library, volume)
        return True

    def _room_for(self, job):
        """Making room asks the store about other tapes: it fails as the
        recall itself does."""
        def waits():
            with self.tier.cond:
                return job.waited(self.tier.monotonic())
        waited = waits()
        try:
            self._patiently(job, lambda: self._room(job.library, job.size, job, waited))
        except NoRecall:
            if waited or not waits():
                raise
            # A mount asked for it meanwhile: it may take more.
            self._patiently(job, lambda: self._room(job.library, job.size, job))

    def _patiently(self, job, step):
        """step() until it is done; CloudUnavailable is another try while
        somebody waits and some recall moves."""
        tier, failures = self.tier, 0
        while True:
            before = job.bytes
            try:
                result = step()
            except CloudStopped:
                raise
            except CloudUnavailable as exc:
                failures = 1 if job.bytes > before else failures + 1
                tier.failed(job.library, 'recall', exc)
                with tier.cond:
                    job.attempts += 1
                    job.error = exc
                    now = tier.monotonic()
                    still = now - max(job.began, self._last_byte)
                    if not job.waited(now) or still >= STILL:
                        raise
                tier.rest(min(AGAIN_MAX, AGAIN * 2 ** (failures - 1)))
                go_on(tier.stopper())
                continue
            with tier.cond:
                job.error = None
            return result

    def _download(self, job, temporary):
        """The SHA-256 of the object, which is in the temporary file, synced."""
        tier = self.tier
        digest, stop = hashlib.sha256(), tier.stopper()
        with tier.cond:
            job.bytes = 0
        # own_name: no lock, which a long silence of a NAS takes away, and the
        # rest of the download with it.
        with fence.open_write(temporary, 'wb', own_name=True) as out:
            def rest():
                for piece in self._pieces(job, stop):
                    self._give_way(job)
                    out.write(piece)
                    digest.update(piece)
                    with tier.cond:
                        job.bytes += len(piece)
                        job.moved = self._last_byte = tier.monotonic()
            self._patiently(job, rest)
            tier.worked(job.library, 'recall')
            out.fsync()
        return digest.hexdigest()

    def _pieces(self, job, stop):
        """What is left of the object.  In a bucket copied from another store
        its version is another one (D216): the one that is there, and the sum
        says whether it is the tape."""
        copy = job.copy
        for version_id in dict.fromkeys((copy['version_id'], None)):
            try:
                yield from self.tier.client.get(copy['key'], job.bytes, job.size - job.bytes,
                                                version_id, stop)
                return
            except CloudRefused as exc:
                if version_id is None or exc.code not in NOT_THERE:
                    raise

    def _publish(self, job, temporary):
        """The image in its place; NoRecall when the volume is no longer the
        one that was asked for.  False: its image is there already."""
        library, volume, tier = job.library, job.volume, self.tier
        stable, image = library.directory / f'{volume}.aws', job.copy['image']
        while True:
            with library.store.catalog.maintenance(volume) as held:
                if held:
                    latest = last_record(library.directory, volume)
                    if not closed(latest, volume) or any(
                            latest['image'][name] != image[name] for name in cloudstate.IMAGE):
                        raise NoRecall(f'{volume} IS NO LONGER THE TAPE THAT WAS ASKED FOR')
                    if not cloudstate._absent(stable):
                        return False
                    if cloudstate.pending_order(library.directory, volume):
                        raise NoRecall(cloudstate.half_way_text(volume))
                    newer = tier.guard()
                    if newer:
                        fence.trip(f'SUPERSEDED BY EPOCH {newer}')
                        fence.check()
                    replace_file(temporary, stable)
                    sync_directory(library.directory)
                    record_evidence(stable, latest['image'])
                    return True
            if library.owned().get(volume) == 'RETAINED':
                raise NoRecall(f'{volume} IS RETAINED')
            self._give_way(job)
            go_on(tier.stopper())
            tier.rest(BUSY)

    def _used(self, library, volume):
        """The image is there: used_at is only when it may leave again."""
        now = self.tier.clock()
        library.note_use(volume, now)

        def change(state):
            return None if state is None else dict(state, used_at=utc_stamp(now))
        try:
            cloudstate.update(library.directory, volume, change)
        except fence.Fenced:
            raise
        except OSError as exc:
            logging.error('ETAPE %s: its recall could not be noted as its last use: %s', volume,
                          exc)

    # -- what the API shows (under the tier's lock)

    def running(self):
        return [job for job in self._jobs.values() if job.running]

    def waiting(self):
        return self._order(self.tier.monotonic())

    def drop(self, library):
        """The library was removed."""
        with self.tier.cond:
            for key in [key for key, job in self._jobs.items()
                        if job.library is library and not job.running]:
                del self._jobs[key]
