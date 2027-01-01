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
  - D163 (#451): and when those writes were going over files of that commit
    (a scratch volume used again, written from file 1 and cut before its
    first commit), the files that come back may be of an earlier use of the
    volume, expired, that RMM and the catalog no longer have.  The refusal
    says which; only an operator who names the first one takes them back
    (overwritten_returns, as in per_drive_rollback).  When nobody knows
    where the write began (per_drive_writepoint), it is taken for file 1.
    A file that the write was extending comes back too, as it was before:
    it is said (EXTENDED), for that one is never deleted from RMM.
    A rejected ledger's damaged last line may have been the DIRTY of such
    a write: its length says whether it can be (Ledger.may_hold_dirty);
  - the old ledger is copied to quarantine/<stamp>-VOLSER-release/ and the
    leftovers of the volume moved there (nothing deleted); a committed
    candidate becomes VOLSER.aws; a new ledger roots CLEAN on the verified
    image and is published as at a mount; it is journalled in
    etape-state/.etape-released.jsonl.  When files come back it is said there
    before anything changes too (`begun`): RMM's flow must know of them even
    if a cut loses the last line.

A volume whose image is not its last commit is not released.  One whose
write was cut goes back to its last committed file by its own order
(per_drive_rollback, which says first what is lost); otherwise the
replacement is the way: the operator's order (in a library of RMM's, done
once RMM releases the volume), or for a DIRTY one RMM's flow by itself.  No
order replaces a CLEAN or a MOUNTED one: its good image is put back from a
copy.
While such an order is open neither of the two is done: it is cancelled
first.  What the flow left in RMM is told with the commands that put it back
(rmm_left): it is RMM's policy, so nobody gives them for the operator; and
what he must look at in RMM besides, in words (`notes`).
The caller holds the volume (OwnershipCatalog.hold_retained)
and no buffer of it is in memory.  A cut at any point leaves a state a
second release (or the start's recovery) takes: the old ledger names the
candidate until the new one is written, a candidate already renamed is
found as VOLSER.aws, and a volume already CLEAN whose last line is missing
gets it.
"""
import hashlib
from pathlib import Path

import aws_format
import aws_index
import per_drive_cloudstate as cloudstate
import per_drive_fence as fence
import per_drive_reading as reading
import per_drive_tapefiles as tapefiles
import per_drive_writepoint as writepoint
from per_drive_durability import (Ledger, RecoveryRequired, _compute_evidence, absent, canonical,
                                  committed_prefix, forget_evidence, record_evidence,
                                  replace_file, sync_directory)
from per_drive_layout import ledger_path, state_path
from per_drive_publication import publish_committed
from per_drive_replacement import (QUARANTINE, RMM_ERRORS, RMM_JOURNAL, _lines, append, ordered,
                                   orders, still_ordered, volume_files)
from per_drive_times import epoch, folder_stamp, utc_stamp

RELEASED = '.etape-released.jsonl'
# The steps of RMM's flow that end a retention.
ENDED = ('release', 'abandoned', 'rolled-back', 'confirm-init', 'return-scratch')
RENEWED = ENDED[-2:]            # and with these it is another cartridge
RETAINED_STATES = ('DIRTY', 'RECOVERY', 'REJECTED')
NAMED = 5                       # files a refusal's text names (its details, all)
# What the operator must know of the volume in RMM besides the commands that
# put it back (rmm_left's notes: the code, for a client's own words, and this
# text).
NOTES = {
    'RELEASING': 'RMM is releasing it: the next expiration processing makes it scratch, and what '
                 'it holds is lost.  To keep it, reclaim it first: RMM CHANGEVOLUME {v} RETPD(n), '
                 'n the days it is still to be kept (or EXPDT(yyyy/ddd))',
    'CHECK_RMM': 'RMM may have released it since the server last listed it: look first, RMM '
                 'LISTVOLUME {v}.  If it is pending release: RMM CHANGEVOLUME {v} REPLACE(NO), then '
                 'RMM CHANGEVOLUME {v} RETPD(n) (n the days it is still to be kept), and only then a '
                 'HOLD; or the next expiration processing makes it scratch and what it holds is '
                 'lost',
    'NOT_LISTED': 'The server has not listed it in RMM since it started, or since the volume was '
                  'cut: look at its status and its HOLD, RMM LISTVOLUME {v} ALL',
    'SCRATCH': 'If RMM has it as scratch, it hands it out, and the next job writes over the files that '
               'came back: look now, RMM LISTVOLUME {v}, and if it is: RMM CHANGEVOLUME {v} '
               'STATUS(USER) HOLD',
    'HOLD': 'RMM has a HOLD on it that the server leaves: it has no record of having put it, or RMM '
            'has changed the volume since.  It keeps RMM from handing it out over files that came '
            'back.  If neither they nor the installation need it: RMM CHANGEVOLUME {v} NOHOLD',
    'HOLD_GONE': 'RMM had a HOLD of the installation on it and has none now: the server may have taken '
                 'it off with its mark.  If nobody else did: RMM CHANGEVOLUME {v} HOLD',
    'HELD': 'RMM had it as scratch, and files of it came back: the server keeps a HOLD on it (the '
            'one that its mark took off, it puts again within minutes, once no job has it mounted), '
            'so that RMM does not hand it out over them.  Once no file on it is needed: RMM '
            'CHANGEVOLUME {v} NOHOLD, RMM CHANGEVOLUME {v} RELEASEACTION(SCRATCH), then RMM '
            'DELETEVOLUME {v} RELEASE',
    'GIVEN_BACK': 'RMM had it as scratch, with no data set on it: with rmm_agent on, the server '
                  'releases it in RMM within minutes, and the next expiration processing makes it '
                  'scratch.  Not if RMM has marked it to be replaced meanwhile, for its write error: '
                  'look in a few minutes, RMM LISTVOLUME {v}, and if it is pending release with '
                  'REPLACE as the action pending: RMM CHANGEVOLUME {v} REPLACE(NO), which RMM does '
                  'not take before that',
    'CHECK_ACTION': 'An expiration processing may have set REPLACE as its action on release since the '
                    'server last listed it, for the write error.  Once that error is removed (the '
                    'ERROR command), look: RMM LISTVOLUME {v}, and if it says Replace = Y in "Action '
                    'on release": RMM CHANGEVOLUME {v} RELEASEACTION(SCRATCH).  With REPLACE, RMM '
                    'lets no job write on it, and does not make it scratch when it expires',
}


class ReleaseRefused(Exception):
    """The volume is not released; status (an HTTP one), the text and, when
    the operator may accept what stops it, what that is (`details`, for a
    client: what the text says)."""

    def __init__(self, status, message, details=None):
        super().__init__(message)
        self.status, self.message, self.details = status, message, details


def cut_write(ledger):
    """The DIRTY of the writes cut after the last commit, with what
    per_drive_writepoint.read asks of it (owner, previous): the last one no
    MOUNTED (a commit) or CLEAN followed (RECOVERY changes nothing).  Where
    a damaged last line may have been it, what it would say, with no state
    (owner None: not known).  None: no write was cut."""
    cut = None
    for record, _ in ledger.records:
        if record['state'] == 'DIRTY':
            cut = record
        elif record['state'] in ('MOUNTED', 'CLEAN'):
            cut = None
    if (cut is None and ledger.latest is not None and ledger.damage and ledger.damage['last']
            and ledger.may_hold_dirty(ledger.damage['length'])):
        cut = {'owner': ledger.latest['owner'], 'previous': ledger.digest}
    return cut


def _state(ledger):
    """state_of() of a Ledger.scan()."""
    if ledger.file_sha256 is None:
        return {'state': 'NONE', 'digest': None, 'before': None, 'uncommitted': False,
                'damage': None, 'torn': False}
    records, uncommitted = ledger.records, cut_write(ledger) is not None
    if ledger.damage is not None or (ledger.latest is None and ledger.torn is None):
        damage = ledger.damage or {'line': 1, 'offset': 0, 'reason': 'Empty ledger',
                                   'last': True}
        return {'state': 'REJECTED', 'digest': ledger.file_sha256,
                'before': ledger.latest['state'] if ledger.latest else None,
                'uncommitted': uncommitted,
                'damage': {key: damage[key] for key in ('line', 'reason', 'last')},
                'torn': False}
    if ledger.latest is None:                   # only a torn first append
        return {'state': 'NONE', 'digest': None, 'before': None, 'uncommitted': False,
                'damage': None, 'torn': True}
    state = ledger.latest['state']
    before = records[-2][0]['state'] if state == 'RECOVERY' and len(records) > 1 else None
    return {'state': state, 'digest': ledger.digest, 'before': before,
            'uncommitted': uncommitted, 'damage': None,
            'torn': ledger.torn is not None}


def state_of(directory, volume, ledger=None):
    """What a release or a replacement names: {'state': CLEAN, MOUNTED,
    DIRTY, RECOVERY, REJECTED or NONE (no ledger), 'digest': the ledger's
    digest (REJECTED: the SHA-256 of its file; NONE: None), 'before': the
    state before a RECOVERY or the last that verifies of a REJECTED one,
    'uncommitted': writes after the last commit were cut (REJECTED: or its
    damaged last line may have said so), 'damage': where a REJECTED one
    stops verifying ({line, reason, last}), 'torn': a torn last append is
    dropped}.  OSError propagates (it could not be read).  ledger: its
    Ledger.scan(), of who has it."""
    return _state(ledger or Ledger.scan(directory, volume))


def retained_digest(directory, volume, ledger=None):
    """The digest that names a retained state (DIRTY, RECOVERY, REJECTED),
    else None; never raises (unreadable: None)."""
    try:
        state = state_of(directory, volume, ledger)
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
    append(state_path(directory, RELEASED), record, short='Short release journal write')


def retention(steps):
    """The steps of a volume's present retention: those after the last one
    that ended one."""
    ended = [i for i, step in enumerate(steps) if step.get('action') in ENDED]
    return steps[ended[-1] + 1:] if ended else steps


def held(steps):
    """The last step that says how RMM had the volume's HOLD, or {}."""
    return next((s for s in reversed(steps) if s.get('action') in ('hold', 'observed')), {})


def _hold_off(steps):
    """Where the last mark that takes the HOLD off (NOHOLD) is, or None."""
    return next((i for i in reversed(range(len(steps))) if steps[i].get('action') == 'mark'
                 and steps[i].get('basis') == 'rmm-replace'), None)


def taken_off(steps):
    """The step that says how RMM had the HOLD that a mark of this retention
    took off, or {}: no mark did."""
    at = _hold_off(steps)
    return {} if at is None else held(steps[:at])


def left_on(steps):
    """The step that says how RMM has had the HOLD since the last mark that
    took it off, or {}."""
    at = _hold_off(steps)
    return held(steps if at is None else steps[at + 1:])


def own_hold(steps):
    """The step with which the server put the HOLD that is still its own, no
    mark having taken it off since, or {}."""
    last = left_on(steps)
    return last if last.get('action') == 'hold' else {}


def as_left(own, listed):
    """RMM lists the volume as own_hold()'s step left it, so its HOLD is the
    server's.  Written since, the one it has now may be the installation's."""
    return bool(own) and ('status' not in listed or own.get('after') == [listed['status'], 'Y'])


def had_hold(step):
    """That step found a HOLD there: the installation's."""
    before = step.get('before')
    return step.get('action') == 'observed' and isinstance(before, list) and before[1:2] == ['Y']


def was_scratch(step):
    """That step took the volume out of scratch."""
    before = step.get('before')
    return isinstance(before, list) and before[:1] == ['SCRATCH']


def out_of_scratch(step):
    """The command of that step takes the volume out of scratch and holds it."""
    return str(step.get('command')).endswith(' STATUS(USER) HOLD')


def scratch_datasets(steps):
    """How many data sets RMM listed on the volume when the server took it
    out of scratch, the last time (steps: all its records in the journal).
    None: it never did, or the cartridge was replaced since; -1: not known
    (the step does not say it: a journal of a previous level, or a listing
    that came without it)."""
    for step in reversed(steps):
        if step.get('action') in RENEWED:
            return None
        if out_of_scratch(step):
            return max(step.get('datasets', -1), -1)
    return None


def old_use(steps, listed, sure=False):
    """RMM lists no data set on the volume but those that it had as scratch
    when the server took it out: a scratch volume keeps those of its last
    use, which is over for RMM (seen on z/OS 3.1), so its date guards nothing
    that came back since.  A count that is not known is taken for this: a
    HOLD kept in doubt costs a note.  Unless `sure` asks for both.  Not
    listed, its status is that of the last step of this retention."""
    had, now = scratch_datasets(steps), listed.get('datasets', -1)
    status = listed.get('status') or next(
        (s['after'][0] for s in reversed(retention(steps)) if s.get('after')), 'USER')
    return (had is not None and status == 'USER'
            and (0 <= now <= had if sure else had < 0 or now <= had))


def servers_hold(steps):
    """The HOLD that RMM has is the server's, as far as the journal tells: no
    step says that it was off since the server put it, but for its own mark,
    after which the operator was told to give it."""
    for step in reversed(steps):
        if step.get('action') == 'hold':
            return True
        if (step.get('after') or ['Y'])[-1] != 'Y':
            return False
    return False


def hold_now(steps, listed):
    """RMM's HOLD on the volume, 'Y' or 'N': as last listed, or else as the
    journal leaves it."""
    if 'hold' in listed:
        return listed['hold']
    for step in reversed(steps):
        if step.get('action') == 'mark' and step.get('basis') == 'rmm-replace':
            return 'N'
        if step.get('after'):
            return step['after'][-1]
    return 'N'


def holds_again(steps, listed):
    """For files that came back, the server puts its HOLD again: its own
    mark took it off (a mark whose answer was lost too: RMM has the action),
    and RMM would release the volume at the date of an old use.  Not one that
    somebody else took off, nor while RMM is releasing it: it takes none."""
    last = (retention(steps) or [{}])[-1].get('action')
    return (listed.get('hold') == 'N' and listed.get('availability') != 'Pending Release'
            and (last in ('mark', 'release-open', 'called-off') or (
                last in ('hold', 'observed') and listed.get('release_replace') == 'Y'))
            and old_use(steps, listed))


def put_back(volume, steps, errors, listed=None, maybe=False, given=False, back=False):
    """The RMM commands that leave the volume as it was before its retention:
    `steps` and `errors`, all its records in the two journals of the flow;
    `listed`, the fields of RMM's last listing (None: not known); `maybe`, a
    mark may have been made that no step says; `given`, the server gives it
    back to RMM next (GIVEN_BACK): its action on release will be pending;
    `back`, files of it came back that RMM may not know.
    From the whole retention: its last step alone would forget what the first
    ones found.  In their order: a volume pending release takes no HOLD nor
    another action, and REPLACE(NO) alone would send it to scratch, so it is
    reclaimed first; and REPLACE(NO) leaves REPLACE as its action on release
    (seen on z/OS 3.1), so that one goes after it."""
    listed, before, steps, out = listed or {}, steps, retention(steps), []
    marked = maybe or _hold_off(steps) is not None
    pending = 'Y' in (listed.get('pending_replace'), given and listed.get('release_replace'))
    if pending:
        out.append(f'RMM CHANGEVOLUME {volume} REPLACE(NO)')
    reclaimed = listed.get('availability') == 'Pending Release' and (pending or marked)
    if reclaimed:
        out.append(f'RMM CHANGEVOLUME {volume} RETPD(n)')
    # The action on release, REPLACE by the mark.
    if (reclaimed or not pending) and (listed.get('release_replace') == 'Y' or maybe or (
            listed.get('release_replace') != 'N' and marked)):
        out.append(f'RMM CHANGEVOLUME {volume} RELEASEACTION(SCRATCH)')
    # D174: the write error the server added.  RMM's own policy (REPLACE(PERM(1)))
    # marks a volume with one at every EXPROC, so the action alone would not
    # last.  It was added when RMM had none: it says so ('marked', since the
    # last replacement), or the retention's first step does (a cut lost it).
    new = max((epoch(s.get('t')) or 0.0 for s in before if s.get('action') in RENEWED), default=0.0)
    errors = [e for e in errors if (epoch(e.get('t')) or 0.0) >= new]
    had = next((s['perm_write'] for s in steps if 'perm_write' in s), None)
    count = listed.get('perm_write', max((e.get('perm_write', 1) for e in errors), default=0))
    if count and (had == 0 or any(e.get('action') == 'marked' for e in errors)):
        out.append(f'RMM CHANGEVOLUME {volume} ERROR(WRITE({count - 1})) FORCE')
    # The installation's HOLD, if it was the server that took it off and it
    # is not on again; or one for the files that came back, also when the
    # server puts it (holds_again): it does once RMM is listed.
    if hold_now(before, listed) != 'Y' and (had_hold(taken_off(steps)) or (
            back and old_use(before, listed)
            and (reclaimed or listed.get('availability') != 'Pending Release'))):
        out.append(f'RMM CHANGEVOLUME {volume} HOLD')
    return out


def look_at(steps, listed, back=None):
    """The codes of NOTES that the last listing (`listed`, or {}) and the
    steps tell of a volume.  back: None, it stays retained; else it goes back
    to service, and whether files come back that RMM may not know: it hands
    them out if it has the volume as scratch, so that is said unless it is
    known that it has not."""
    every, steps, out = steps, retention(steps), []
    if listed.get('availability') == 'Pending Release':
        out.append('RELEASING')
    if back is None:
        return out
    if back and (listed.get('status') or (held(steps).get('after') or [None])[0]) in (
            None, 'UNKNOWN', 'SCRATCH'):
        out.append('SCRATCH')
    own, hold = own_hold(steps), hold_now(steps, listed)
    # One left on in an earlier retention, for files that came back then: a job
    # may have added its own since, which the commands of HELD would give up.
    if back and (holds_again(every, listed) if hold != 'Y' else
                 (own or servers_hold(every)) and old_use(every, listed, sure=not own)):
        out.append('HELD')
    elif hold == 'Y':
        if not as_left(own, listed) or (back and own.get('returned')):
            out.append('HOLD')                              # not undone
        elif not back and was_scratch(own) and listed.get('datasets', scratch_datasets(every)) == 0:
            out.append('GIVEN_BACK')
    elif listed.get('release_replace') == 'Y' and had_hold(left_on(steps)):
        # As the server's mark leaves it, and no step says that it made one:
        # its answer was lost, or somebody else removed the HOLD.
        out.append('HOLD_GONE')
    return out


def rmm_left(directory, volume, listed=None, back=None):
    """What the flow left in RMM of a volume that goes back to service
    (back: whether files come back with it that RMM may not know), or whose
    replacement was cancelled (back None): {'step': its last one, 'commands':
    put_back(), 'notes': [{'code', 'text'}] of NOTES}.  listed: the fields of
    RMM's last listing; {}, none since the start (the agent off, it may be);
    None, no RMM: a stand-alone library.  A mark sent with its answer lost in
    a restart is in no journal: until RMM is listed after a cancel, it may be
    there."""
    def lines(name):
        return [r for r in _lines(state_path(directory, name)) if r.get('volume') == volume]
    steps, last = lines(RMM_JOURNAL), orders(directory).get(volume, {})
    maybe = (last.get('event') == 'cancel'
             and all(s.get('order') != last.get('id') for s in steps))
    codes = [] if listed is None else look_at(steps, listed, back)
    commands = put_back(volume, steps, lines(RMM_ERRORS), listed, maybe, 'GIVEN_BACK' in codes,
                        bool(back))
    action = any('RELEASEACTION' in command for command in commands)
    if 'RELEASING' not in codes:
        # A listing is up to half an hour old, and RMM may run in between.
        if action:
            codes.insert(0, 'CHECK_RMM')
            if back and listed == {} and 'SCRATCH' not in codes:
                codes.insert(1, 'SCRATCH')      # since the mark: no step says it
        elif back is not None and listed == {}:
            codes.insert(0, 'NOT_LISTED')
    # A held volume is not listed again: RMM's policy may have set REPLACE since,
    # for the write error.  Of one that goes back to scratch, GIVEN_BACK says it.
    if (back is not None and listed is not None and not action and 'GIVEN_BACK' not in codes
            and any('ERROR(' in command for command in commands)):
        codes.append('CHECK_ACTION')
    return {'step': steps[-1].get('action') if steps else None, 'commands': commands,
            'notes': [{'code': code, 'text': NOTES[code].format(v=volume)} for code in codes]}


def _returning(directory, volume, cut, path, image):
    """What the cut write was going over and the release would give back:
    ({'from': its file, 'to': the last one, 'known': whether that is where
    it began}, those files, whether it was extending the first of them);
    (None, [], False) when nothing: it went on from the end, or the volume
    holds no file, only the labels of a blank one.  Not known where it began:
    file 1, the worst case.  `path` is `image`, just verified."""
    first = writepoint.read(directory, volume, cut)
    if first == writepoint.AT_END:
        return None, [], False
    index = aws_index.scan_index(path, image)
    try:
        _, files = tapefiles.files(aws_index.IndexedBlocks(path, index))
    except ValueError:                          # its labels do not tell its files apart
        return {'from': 1, 'to': None, 'known': False}, [], False
    if not any(f['blocks'] or f['complete'] for f in files):
        return None, [], False
    back = tapefiles.returning(files, index.kinds, first or 0)
    if back is None:
        return None, [], False
    files = [dict(f, returns=True) for f in files if f['number'] >= back['from']]
    return dict(back, known=first is not None), files, tapefiles.extends(files[0], first)


def _begun(directory, volume, image):
    """The release of this very commit that a cut, or a full disk, left
    without its last line, or None."""
    last = next((r for r in reversed(_lines(state_path(directory, RELEASED)))
                 if r.get('volume') == volume), {})
    return last if last.get('begun') and last.get('image') == image else None


def _not_accepted(volume, back, files, extended):
    """The refusal that asks the operator to take what comes back.  What else
    there is depends on the library: the API says it."""
    first, last = back['from'], back['to']
    names = [f['name'] or '-' for f in files]
    listed = ', '.join(names[:NAMED]) + (f' and {len(names) - NAMED} more'
                                         if len(names) > NAMED else '')
    which = ('everything it holds' if last is None else
             f'file {first} ({listed})' if first == last else f'files {first} to {last} ({listed})')
    began = (f'the cut write began in file {first}' if back['known'] else
             'it is not known in which file the cut write began (the worst case is file 1)')
    same = (f'; file {first} is the one it was extending, as it was before: never delete it from '
            'RMM nor from the catalog' if extended else '')
    return ReleaseRefused(409, f'{volume}: {began}: {which}, which it was going over, would come '
                               'back.  That may be of an earlier use of the volume, already '
                               f'expired, that RMM and the catalog may no longer have{same}: '
                               f'accept it with overwritten_returns {first}',
                          {'overwritten': back, 'files': tapefiles.told(files),
                           'files_total': len(files),
                           'warnings': ['EXTENDED'] if extended else []})


def without_image(directory, volume, state, committed, replaced):
    """What ends a volume in this state (REJECTED apart) whose image is not
    the one that its ledger names (committed), or is missing.  replaced: how
    the order that refuses says that another one replaces it, which empties
    it.  Design 146.5: when its copy in the cloud is that image, how to have
    it back."""
    current = cloudstate.is_current(cloudstate.read(directory, volume), committed)
    ledger = ledger_path(directory, volume).relative_to(Path(directory)).as_posix()
    rebuilt = f'with the server stopped, move {volume}.aws and {ledger} away and rebuild {volume}'
    if state in RETAINED_STATES:
        return replaced + (f'; to keep its last commit instead, which is its copy in the cloud, '
                           f'{rebuilt}' if current else '')
    if not current:
        return (f'no order replaces a {state} volume: it stays retained until its good image is '
                'put back in its place from a copy, with the server stopped')
    return 'its copy in the cloud is that image: ' + (
        f'with the server stopped, move {volume}.aws away, and its next mount brings it'
        if state == 'CLEAN' else rebuilt)


def to_release(directory, volume, digest, lines=_lines, ledger=None):
    """What a release needs of the volume before its image is read: (its
    ledger, that state, the file of its last commit, the evidence it must
    have, what ends a volume whose image has another); ReleaseRefused.
    lines: as in ordered(); ledger: as in state_of()."""
    ledger = ledger or Ledger.scan(directory, volume)
    found = _state(ledger)
    if found['state'] == 'NONE':
        raise ReleaseRefused(409, f'{volume} has no ledger: never mounted, nothing to release')
    if found['digest'] != digest:
        raise ReleaseRefused(409, f'{volume} is not in that state now ({found["state"]}): read '
                                  'it again')
    order = ordered(directory, volume, digest, lines)
    if order is not None:
        raise ReleaseRefused(409, f'{volume}: {still_ordered(order)}')
    if found['state'] == 'DIRTY':
        raise ReleaseRefused(409, f'{volume} is DIRTY (a write cut short): it goes back to its '
                                  'last committed file (rollback) or it is replaced, not released')
    # Design 146.5: one with a copy in the cloud and no valid ledger is not
    # replaced either, with its image here or without it.
    instead = ('it is replaced, not released'
               if cloudstate.unrooted_copy(directory, volume) is None
               else cloudstate.rebuild_text(volume))
    if found['state'] == 'REJECTED' and not found['damage']['last']:
        raise ReleaseRefused(409, f'{volume}: its ledger is damaged before its last line (line '
                                  f'{found["damage"]["line"]}: {found["damage"]["reason"]}): '
                                  + instead)
    if ledger.latest is None:
        raise ReleaseRefused(409, f'{volume}: no record of its ledger verifies: {instead}')
    committed = dict(ledger.latest['image'])
    stable = Path(directory) / f'{volume}.aws'
    candidate = Path(directory) / committed['name']
    if committed['name'] != stable.name and reading.plain(candidate):
        path, expected = candidate, committed
    else:
        path, expected = stable, dict(committed, name=stable.name)
    # What is left when its image is not that commit.
    otherwise = (instead if found['state'] == 'REJECTED' else
                 without_image(directory, volume, found['state'], committed, instead))
    if cloudstate.in_cloud(directory, volume, ledger) is not None:
        raise ReleaseRefused(409, cloudstate.recall_text(volume))
    if not reading.plain(path):
        raise ReleaseRefused(409, f'{volume}: its image {path.name} is missing: {otherwise}')
    return ledger, found, path, expected, otherwise


def releasable(directory, volume, digest, lines=_lines, ledger=None):
    """Whether a release is worth asking for: what to_release() lets through,
    with an image as long as its last commit (the byte that a blank one has
    after it is not counted).  The rest, only its reading tells."""
    _, _, path, expected, _ = to_release(directory, volume, digest, lines, ledger)
    more = path.stat().st_size - expected['size']
    return 0 <= more <= len(aws_format.AWS_SCRATCH_TRAILER)


def release(directory, volume, digest, discard_uncommitted=False, operator=None, now=None,
            overwritten_returns=None, listed=None):
    """Release one retained volume (the module's doc; listed, the fields of
    RMM's last listing).  Returns the journal record; ReleaseRefused (nothing
    changed) when the state is not the one named, its replacement is ordered,
    the ledger is damaged before its last line, writes would be lost without
    discard_uncommitted, the image is not its last commit, or
    overwritten_returns is not the first of the files that would come back
    though the cut write was going over them (None when there are none)."""
    directory = Path(directory)
    ledger, found, path, expected, otherwise = to_release(directory, volume, digest)
    cut = cut_write(ledger)
    if cut is not None and not discard_uncommitted:
        what = ('writes after its last commit were cut' if 'state' in cut else
                'the damaged last line of its ledger may be of writes cut after its last commit')
        raise ReleaseRefused(409, f'{volume}: {what}; the release keeps the last commit and drops '
                                  'them: once the job that wrote has ended, ask again with '
                                  'discard_uncommitted')
    stable = directory / f'{volume}.aws'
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
                                  + ('it goes back to its last committed file (rollback) or it is '
                                     'replaced, not released' if found['state'] == 'RECOVERY'
                                     and found['uncommitted'] and prefix['prefix'] == 'ok' else
                                     otherwise))
    back, files, extended = (_returning(directory, volume, cut, path, actual)
                             if cut is not None else (None, [], False))
    image = dict(actual, name=stable.name)
    begun = _begun(directory, volume, image) if found['state'] == 'CLEAN' else None
    if begun is not None:                       # done, and accepted, already
        back, extended = begun['overwritten'], 'EXTENDED' in begun['warnings']
    elif back is None and overwritten_returns is not None:
        raise ReleaseRefused(409, f'{volume}: no file of it was being written over: ask again '
                                  'without overwritten_returns')
    elif back is not None and overwritten_returns != back['from']:
        raise _not_accepted(volume, back, files, extended)
    from per_drive_rollback import taken_back               # it imports this module
    record = {'volume': volume, 'state': found['state'], 'before': found['before'],
              'digest': digest, 'operator': operator,
              'uncommitted_discarded': bool(found['uncommitted']),
              'overwritten': back, 'warnings': ['EXTENDED'] if extended else [],
              'rmm': rmm_left(directory, volume, listed,
                              back is not None or taken_back(directory, volume)),
              't': utc_stamp(now),
              'image': image}
    if found['state'] == 'CLEAN' and not found['torn']:
        # A start that could not read its image refused it: verified now,
        # nothing to change.
        record_evidence(path, actual)
        record['changed'] = False
        _journal(directory, record)
        return record
    if back is not None:
        # Said before anything changes: a cut after the new ledger would leave
        # no trace of the files that came back, and RMM would be given them.
        _journal(directory, dict(record, begun=True, changed=False))
    stamp = folder_stamp(now)
    target = directory / QUARANTINE / f'{stamp}-{volume}-release'
    fence.make_dir(target, parents=True, exist_ok=True)
    moved = {}
    if not absent(ledger.path, directory):
        old = reading.read_bytes(ledger.path)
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
        fence.sync_file(stable)
        sync_directory(directory)
    record_evidence(stable, image)
    fence.make_dir(ledger.path.parent, exist_ok=True)
    fence.write_atomic(ledger.path, _root(volume, image))
    fresh = Ledger(directory, volume)
    if fresh.latest is None or fresh.latest['image'] != image or fresh.latest['state'] != 'CLEAN':
        raise RecoveryRequired('RECOVERY REQUIRED: release readback mismatch')
    published = publish_committed(fresh)
    record.update(changed=True, quarantine=str(target.relative_to(directory)), moved=moved,
                  t=utc_stamp(now), image=published)
    _journal(directory, record)
    return record
