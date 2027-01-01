"""Design 146.14: what the cloud tier shows: GET /api/v1/cloud, the "cloud" of
GET /api/v1/status and where each volume is.

Everything comes from the tier's memory.  Where the volumes are is what the
last look at their folder said (Seen), and who asks has another one made, on a
pass of the folder at most SEEN seconds old (per_drive_tierscan): a page that
asks every few seconds never reads the ledgers of a library again.  A folder
that does not answer stops nobody who asks (per_drive_look): the answer is the
last one, with its age.

It holds no secret and no name of a file of credentials.
"""
from collections import namedtuple
import logging

import per_drive_cloudstate as cloudstate
from per_drive_cloudstate import BOTH, CLOUD, DISK, MISSING
from per_drive_look import Look
from per_drive_times import utc_stamp

REMEMBERED = 60             # seconds: what is shown to who does not wait
SEEN = 5
SHOWN = 100                         # entries of the queue
STAYS = 20                          # of them, tapes that could not leave the disk
UNKNOWN = 'unknown'                 # its state or its ledger is not read now
PLACES = (DISK, BOTH, CLOUD, MISSING, UNKNOWN)
STATES = ('off', 'ok', 'behind', 'failing')     # the worst last
SERVER = ('endpoint', 'region', 'bucket', 'prefix', 'storage_class')
EVICT = ('start_percent', 'stop_percent', 'min_age_hours')


# A look at a folder: {volume: (its place, when its copy was made)}, the
# volumes in each place, and the bytes of every copy its states name, and of
# those that are the only image: None with a volume that is not known now, as
# its place, which is never "missing" for that.
Seen = namedtuple('Seen', 'places counts held only')


def learn(tier, library):
    """Whether something of a library with no "cloud" is in one.  Asked once,
    when its folder has just been opened: nothing is copied there while the
    server runs."""
    if tier.serves(library):
        return
    try:
        volumes, served = cloudstate.volumes(library.directory), library.store.policy.volumes
        states = (cloudstate.read(library.directory, volume)
                  for volume in (volumes if served is None else volumes & served))
        library.copied = any(state is not None and bool(state['copy'] or state['old'])
                             for state in states)
    except OSError as exc:
        logging.warning('ETAPE cloud: whether a tape of library %s is in a cloud is not known: '
                        '%s', library.name, exc)
        library.copied = True


def shown(tier, library):
    """Whether a library has "cloud", or something of it is in one."""
    return tier.serves(library) or library.copied


def _visit(tier, library):
    """The look as a visit of its folder: when this thread is the first one
    into a folder that does not answer, nobody else goes in after it."""
    with tier.visit(library, 'view') as mine:
        if not mine:
            raise OSError('ITS FOLDER DOES NOT ANSWER')
        return _look(tier, library)


def _look(tier, library):
    inventory = library.inventory
    # Not CloudTier.rows(): it gives the last ones of a folder that does not
    # answer, and they would be shown as those of now.
    rows = library.inventory.rows() if tier.scanned_since(library, SEEN) else tier.scan(library)
    if set(library.store.policy.volumes or ()) - set(rows):         # registered since
        rows = tier.scan(library)
    places, counts = {}, dict.fromkeys(PLACES, 0)
    held = only = 0
    for volume, row in rows.items():
        tier.beat()
        where, copied_at = places[volume] = place(tier, library, row)
        if where is None:
            counts[UNKNOWN] += 1
            continue
        counts[where] += 1
        state = inventory.state(row)
        if state is None:
            continue
        for copy in (state['copy'], *state['old']):
            if copy is not None and tier.where in (None, (copy['endpoint'], copy['bucket'])):
                held += copy['image']['size']
        if where == CLOUD and state['copy'] is not None:
            only += state['copy']['image']['size']
    if counts[UNKNOWN]:
        held = only = None
    return Seen(places, counts, held, only)


def ask(tier, library):
    """A look at its folder begins.  What this gives waits for it: (Seen or
    None, its age, whether it is of now)."""
    def say(why):
        logging.warning('ETAPE cloud: where the tapes of library %s are is not known now (%s): '
                        'what is shown of them is from before', library.name, why)
    with tier.cond:
        if library.look is None:
            library.look = Look(library.name, lambda: _visit(tier, library), say, tier.monotonic)
    return library.look.ask()


def remembered(tier, library):
    """What the last look saw, or None: nobody waits for one.  Another begins
    when there is none, or it is of more than REMEMBERED seconds ago."""
    last = None if library.look is None else library.look.last()
    if last is None or last.age is None or last.age > REMEMBERED:
        ask(tier, library)
    return None if last is None else last.seen


def place(tier, library, row):
    """(where it is, when its copy was made); (None, None) when that is not
    known now."""
    inventory = library.inventory
    try:
        state = inventory.state_read(row)
        if state is not None:
            inventory.ledger(row)
    except OSError:
        return None, None
    return (library.inventory.place(row, tier.where),
            state['copy']['at'] if state is not None and state['copy'] else None)


def _state(tier, library):
    return tier.judge(library) if tier.serves(library) else 'off'


def _worst(states):
    return max(states, key=STATES.index, default='off')


def _latest(errors):
    return max((error for error in errors if error), key=lambda error: error['at'], default=None)


def summary(tier):
    states = {library.name: _state(tier, library) for library in tier.all()
              if shown(tier, library)}
    if tier.settings is None and not states:
        return None
    return {'state': _worst(states.values()), 'paused': tier.paused is not None,
            'libraries': states}


def view(tier):
    settings, paused = tier.settings, tier.paused
    who = paused or {'by': None, 'at': None}
    asked = [(library, ask(tier, library)) for library in tier.all() if shown(tier, library)]
    libraries = {library.name: _library(tier, library, *answer()[:2])
                 for library, answer in asked}
    transfers, queue, totals = _work(tier)
    return {
        'configured': settings is not None,
        **{name: None if settings is None else getattr(settings, name) for name in SERVER},
        'state': _worst(one['state'] for one in libraries.values()),
        'paused': paused is not None, 'paused_by': who['by'], 'paused_at': who['at'],
        'last_error': _latest(one['last_error'] for one in libraries.values()),
        'transfers': transfers, 'queue': queue, 'queue_total': totals, 'libraries': libraries}


def _library(tier, library, seen, age):
    """cloud_bytes: of every copy its states name, the old ones too: what the
    bucket keeps of it.  What its folder says is null until it has."""
    cloud, state = library.cloud, _state(tier, library)
    with tier.cond:
        oldest, error, check = tier.oldest(library), tier.last_error(library), library.check
    return {
        'copy': cloud is not None and cloud.copy,
        'copy_after_minutes': None if cloud is None else cloud.copy_after_minutes,
        'behind_hours': None if cloud is None else cloud.behind_hours,
        'evict': None if cloud is None or cloud.evict is None else
        {name: getattr(cloud.evict, name) for name in EVICT},
        'state': state,
        'oldest': None if oldest is None else {'volume': oldest[1], 'since': utc_stamp(oldest[0])},
        'last_error': error,
        'places': dict.fromkeys(PLACES) if seen is None else seen.counts,
        'places_age': age, 'cloud_bytes': None if seen is None else seen.held,
        'cloud_only_bytes': None if seen is None else seen.only, 'check': check}


def _work(tier):
    """(transfers, queue, queue_total).  A recall is before the copies: a job
    may wait for it.  Between them, the tapes that could not leave the disk by
    its use, each for a reason of its own (last_error), which are tried
    again."""
    with tier.cond:
        now = tier.clock()
        running, waiting = tier.recalls.running(), tier.recalls.waiting()
        copies, stays = tier.queued(now), tier.all_stays()
        transfers = [_entry('recall', job, bytes=job.bytes, size=job.size,
                            started=utc_stamp(job.started), attempt=job.attempts + 1)
                     for job in running]
        transfers += [_entry('copy', one, bytes=one.bytes, size=one.size,
                             started=utc_stamp(one.started), attempt=one.attempt)
                      for one in tier.transfers]
        queue = [_entry('recall', job, position=n, since=utc_stamp(job.since),
                        attempts=job.attempts, last_error=None, next=None)
                 for n, job in enumerate(waiting[:SHOWN], 1)]
        queue += [_entry('evict', one, position=n, since=utc_stamp(one.stay.since),
                         attempts=one.stay.attempts, last_error=one.stay.error,
                         next=utc_stamp(max(one.stay.until, now)))
                  for n, one in enumerate(stays[:STAYS], 1)]
        queue += [_entry('copy', one, position=n, since=utc_stamp(one.turn.since),
                         attempts=one.turn.attempts, last_error=one.turn.error,
                         next=None if tier.paused is not None else utc_stamp(max(one.when, now)))
                  for n, one in enumerate(copies[:SHOWN], 1)]
    return transfers, queue[:SHOWN], {'copy': len(copies), 'recall': len(waiting)}


def _entry(kind, work, **fields):
    return {'kind': kind, 'library': work.library.name, 'volume': work.volume, **fields}
