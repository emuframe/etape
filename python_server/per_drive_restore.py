"""Design 188: take back a tape that was returned to scratch by mistake.

A tape goes back to scratch with one wrong command, in RMM or here, and its
image goes to quarantine: whole, for quarantine_days, and until now only by
hand could anybody put it back, the server stopped and its ledger moved with
it.  This order does it, in any library:

  look()      reads: what quarantine keeps of the volume, what the volume is
              now, and what is to be done in z/OS
  prepare()   reads the image whole and compares it with the ledger that went
              with it; nobody holds the volume meanwhile, it may take minutes
  restore()   puts it back, by renames only

Only while nobody can be using the volume: it is scratch (or nothing was
written on it since, as when z/OS gave a scratch mount back), and it is not
mounted, held, reserved nor retained.  One written since goes back only when
the operator names that newer image (its SHA-256): it goes to quarantine in
its turn, and comes back the same way.  Nothing is ever destroyed.

The steps, each one durable before the next, and what a cut after it leaves:

  1  the order, in etape-state/.etape-restored.jsonl       all as it was
  2  the volume PRIVATE in the scratch state               no scratch mount
                                                           takes it any more
  3  what the volume is now, to quarantine/<stamp>-VOLSER-restored/, its
     ledger last                                           not mounted: it has
                                                           no image, or no ledger
  4  the old image in its place, from its folder           the same
  5  the cloud's state: the copy of the old image is the volume's again
  6  the commit: the old ledger in its place, in one rename    it is back
  7  the old folder, empty, goes; the record that the order is done

The next start finishes an order that a cut left at any of them (finish()),
before anything looks at the volume; one that failed while the server ran
keeps the volume from the mounts, and the same order, asked again, ends it.
One that failed before step 3 is undone, for its answer said so.  It is not
done either, wherever it was, when the volume was used before the start that
finds it (a server of before design 188): what a job wrote is worth more than
an order.  A start that cannot read the orders keeps from the mounts each
volume that, by its files, one of them may have left half way (half_way()).

RMM does not know.  In its library the volume stays scratch until somebody
puts RMM right, and so it is refused to the scratch mounts until then
(ScratchState.came_back); RMM's notices of the return that was a mistake are
from before and change nothing.  With rmm_agent on, the server takes it out
of scratch and holds it, as it does for the files of a rollback.
"""
import logging
from pathlib import Path
import uuid

import aws_index
import per_drive_cloudstate as cloudstate
import per_drive_cutorder as cutorder
import per_drive_fence as fence
import per_drive_quarantine as quarantine
import per_drive_reading as reading
import per_drive_tapefiles as tapefiles
from per_drive_durability import (Ledger, RecoveryRequired, _compute_evidence, forget_evidence,
                                  record_evidence, replace_file, sync_directory)
from per_drive_layout import ledger_path, state_dir, state_path
from per_drive_ownership import OwnershipError
from per_drive_release import ReleaseRefused
from per_drive_replacement import QUARANTINE, RESTORED, append, volume_files
from per_drive_scratchsync import PRIVATE, SCRATCH, first_labels, only_labels
from per_drive_times import QUARANTINED, entry_utc, folder_epoch, folder_stamp, utc_stamp

SUFFIX = quarantine.RESTORE
KINDS = (quarantine.SCRATCH, SUFFIX)        # the folders whose image can be a scratch's again
DISK, CLOUD = 'disk', 'cloud'
IMAGE = ('sha256', 'size', 'records')
USED = 'the volume was used since'
# The unit name that a catalog entry has, of each type of drive (DFSMS Access
# Method Services Commands, z/OS 3.1, SC23-6846-60, "Device Type Translate
# Table", pages 389 and 390).
DEVICE_TYPES = {'3480': '3480', '3490E': '3490', '3590': '3590-1'}


class RestoreRefused(ReleaseRefused):
    """The order is not done; status (an HTTP one) and the text."""


class HalfWay(RuntimeError):
    """It began and could not end: the volume stays out of the mounts, and the
    same order, asked again, ends it."""


def _of_volume(volume, name):
    """The end of the name of a folder of quarantine of this volume."""
    match = QUARANTINED.fullmatch(name) if isinstance(name, str) else None
    if match is None or match.group(2) != volume:
        raise RestoreRefused(400, f'{name} is not the name of a folder of quarantine of {volume}')
    if match.group(3) not in KINDS:
        raise RestoreRefused(409, f'{name}: only what a return to scratch, or an order like this '
                                  'one, took to quarantine comes back')
    return match.group(3)


# -- what there is ---------------------------------------------------------------------

class Kept:
    """What a folder of quarantine keeps of the volume: its CLEAN ledger, the
    image that it names, `where` that is, and the names to put back."""

    def __init__(self, directory, volume, name):
        _of_volume(volume, name)
        self.name, self.volume = name, volume
        self.folder = Path(directory) / QUARANTINE / name
        ledger = ledger_path(directory, volume).name
        names = {entry.name: entry for entry in reading.entries(self.folder)}
        if not names:
            raise RestoreRefused(404, f'{volume}: there is no {name} in quarantine')
        if not all(entry.is_file(follow_symlinks=False) for entry in names.values()):
            raise RestoreRefused(409, f'{name} holds more than files: it is not what the server put '
                                      'there')
        if ledger not in names:
            raise RestoreRefused(409, f'{name} has no ledger: nothing says which image is whole')
        self.ledger = Ledger.scan(directory, volume, self.folder / ledger)
        latest = self.ledger.latest
        if self.ledger.damage is not None or latest is None or latest['state'] != 'CLEAN':
            raise RestoreRefused(409, f'{name}: its ledger is '
                                 + ('damaged' if self.ledger.damage is not None or latest is None
                                    else latest['state']) + ': its image is not known to be whole')
        self.image, stable = latest['image'], f'{volume}.aws'
        images = sorted((each for each in names if each.endswith('.aws')),
                        key=lambda each: (each != self.image['name'], each))
        self.copy = None
        if self.image['name'] in images:
            self.where, self.file = DISK, self.folder / self.image['name']
        elif stable in images:
            # Its commit had renamed the image, and not yet written so.
            self.where, self.file = DISK, self.folder / stable
        else:
            self.where, self.file = CLOUD, None
            self.copy = cloudstate.kept_copy(cloudstate.read(directory, volume), name, self.image)
            if self.copy is None:
                raise RestoreRefused(409, f'{name}: its image is neither there nor in the cloud')
        self.files = [*images, ledger]          # the ledger last

    def identity(self):
        """What says that the image is still the one that was read."""
        if self.file is None:
            return self.copy['key']
        found = reading.stat(self.file)
        return found and (found.st_size, found.st_mtime_ns, found.st_ino)

    def verify(self, abort=None):
        """Its image, read whole, is the one of its ledger; one that is only
        in the cloud is compared when it is recalled."""
        if self.file is None:
            return
        try:
            found = _compute_evidence(self.file, self.file.name, abort)
        except RecoveryRequired as exc:
            found = {'error': str(exc)}
        if any(found.get(key) != self.image[key] for key in IMAGE):
            raise RestoreRefused(409, f'{self.name}: its image is not the one that its ledger '
                                      f'names ({found.get("error", "another content")})')

    def told(self, names=None, standalone=False, drive_type=None, written=False):
        """{labelled, files_total, files, zos}: its files, by their labels, and
        what is done in z/OS with them (zos_steps, that takes `written` too:
        whether the volume had a later use than this one).
        names(folder, files): {sequence: the full data set name} of those that
        are known.  OSError, ValueError: the image cannot be read, or it is
        shorter or longer than its ledger says."""
        labelled, found = None, []
        if self.file is not None:
            try:
                blocks = aws_index.IndexedBlocks(self.file,
                                                 aws_index.scan_index(self.file, self.image))
                labelled, found = tapefiles.files(blocks)
                for each in found:
                    each.update(_sequences(tapefiles.label(blocks, each['named']), each))
            except tapefiles.LabelsMisplaced as exc:
                logging.warning('ETAPE %s: its files are not told: %s', self.name, exc)
                labelled, found = None, []
        full = names(self.name, found) if names is not None and labelled else {}
        rows = [{'number': f['number'], 'sequence': f.get('sequence'), 'name': f['name'],
                 'dsn': full.get(f.get('sequence')), 'blocks': f['blocks'],
                 'complete': f['complete'], 'more_volumes': f.get('more_volumes', False)}
                for f in found]
        return {'labelled': labelled, 'files_total': len(rows), 'files': rows[-tapefiles.SHOWN:],
                'zos': zos_steps(self.volume, standalone, drive_type,
                                 None if labelled is None else rows, written)}


def _sequences(header, file):
    """What the catalog needs of an HDR1: the data set sequence number, and
    whether the data set goes on in, or comes from, another volume (DFSMS Using
    Magnetic Tapes, z/OS 3.1, SC23-6858-60, "Format of IBM standard data set
    label 1", fields 5 and 6, page 24)."""
    volume, number = header[27:31], header[31:35]
    return {'sequence': int(number) if number.isdigit() and int(number) else file['number'],
            'more_volumes': file['end'] == 'EOV' or volume.isdigit() and int(volume) > 1}


class Present:
    """What the volume is now: `written`, whether anybody wrote on it since it
    is a scratch; `digest`, of its ledger; `image`, what the ledger names."""

    def __init__(self, directory, volume):
        stable = Path(directory) / f'{volume}.aws'
        ledger = Ledger.scan(directory, volume)
        self.digest, latest = ledger.digest, ledger.latest
        self.state = ('REJECTED' if ledger.damage is not None else
                      'NONE' if latest is None else latest['state'])
        self.image = None if latest is None else latest['image']
        self.here = not reading.absent(stable)
        if self.here:
            self.written = (not only_labels(stable, volume)
                            or (latest is not None and latest['image']['name'] != stable.name))
        else:
            self.written = cloudstate.in_cloud(directory, volume) is not None


def pending(directory, volume):
    """The order of this volume that has not ended, or None."""
    return quarantine.restores(directory).get(volume)


def used_later(directory, volume, name):
    """Whether quarantine has something of the volume that went there after
    that folder: another use, whose data sets RMM recorded over those of it."""
    return any(match is not None and match.group(2) == volume and match.group(0) > name
               for match in (QUARANTINED.fullmatch(entry.name) for entry in
                             reading.entries(Path(directory) / QUARANTINE)))


# -- the view -----------------------------------------------------------------------------

def zos_steps(volume, standalone, drive_type, files, written=False):
    """What is done in z/OS, in its order: {before, after: [commands], by_hand:
    how many data sets have no command: their full name is not known, or they
    are in more volumes, which all go in it}.  files: Kept.told's, or None:
    they are not known (the image is only in the cloud, or its labels do not
    say), and then the form of each command, with n for the file's number.

    RMM first, or the volume is mounted as scratch between the two.  STATUS(USER)
    with HOLD is what takes a volume out of scratch and keeps the next
    expiration from giving it back (DFSMSrmm Managing and Using Removable Media,
    z/OS 3.1, SC23-6873-60, "Reclaiming volumes from pending status or scratch
    status", pages 34 and 35).  RMM uncataloged its data sets when it returned
    it (DFSMSrmm Implementation and Customization Guide, z/OS 3.1, SC23-6874-60,
    "Returning volumes to scratch status", page 361): DEFINE NONVSAM catalogs
    them again (DFSMS Access Method Services Commands, chapter 16).

    That return leaves the data sets recorded, and only the next job that
    writes on the volume records its own.  `written`: one did, after what comes
    back, and RMM lets nobody read this (EDG4029I and EDG4038I, MVS System
    Messages, Vol 5) until DELETEDATASET takes the first of the newer ones out,
    with all that follow it, and ADDDATASET records those of now, by their
    physical place in the volume (Managing and Using Removable Media, pages 192
    to 197 and 307).  LISTVOLUME says the name of that first one.  RMM refuses
    a data set until those before it are recorded (page 193): each file has its
    ADDDATASET, in its turn, also one whose name is not known here ('dsn')."""
    unit, by_hand = DEVICE_TYPES.get(drive_type, drive_type), 0
    if files is None:
        known, recorded = [{'dsn': 'dsn', 'sequence': 'n'}], [{'dsn': 'dsn', 'number': 'n'}]
    else:
        known, recorded = [f for f in files if f['dsn'] and not f['more_volumes']], files
        by_hand = sum(f['name'] is not None for f in files) - len(known)
    define = [f"DEFINE NONVSAM(NAME('{f['dsn']}') DEVICETYPES({unit}) VOLUMES({volume}) "
              f'FILESEQUENCENUMBERS({f["sequence"]}))' for f in known]
    if standalone:
        return {'before': [], 'after': define, 'by_hand': by_hand}
    recorded = [f"RMM DELETEDATASET 'dsn' VOLUME({volume}) FILESEQ(1) FORCE",
                *(f"RMM ADDDATASET '{f['dsn'] or 'dsn'}' VOLUME({volume}) "
                  f'FILESEQ({f["number"]}) FORCE' for f in recorded)]
    return {'before': [f'RMM CHANGEVOLUME {volume} STATUS(USER) HOLD',
                       f'RMM LISTVOLUME {volume} ALL'],
            'after': [*(recorded if written else ()), *define,
                      f'RMM CHANGEVOLUME {volume} RETPD(days) NOHOLD'],
            'by_hand': by_hand}


def status_of(state, volume):
    """What the scratch state says of the volume, for who looks."""
    entry = {} if state is None else state.known().get(volume, {})
    return {'status': entry.get('status', 'UNKNOWN'), 'since': entry_utc(entry) if entry else None,
            'source': entry.get('source')}


def _as_returned(now):
    """By status_of(): no mount has written on the volume since it was scratch.
    It still is, or RMM said that it is not (ScratchState.disputed(), source
    SYNC), as it does once the operator has put it right, before this order:
    a mount that can write leaves the source MOUNT."""
    return now['status'] == SCRATCH or (now['status'], now['source']) == (PRIVATE, 'SYNC')


def _scratch_enough(state, volume, present):
    """Why the volume is not one that nobody uses, or None."""
    now = status_of(state, volume)
    status = now['status']
    if _as_returned(now) or not present.written:
        return None
    return (f'{volume} is {status} and has been written since: it is in use, and is returned to '
            'scratch first' if status == PRIVATE else
            f'{volume} has been written and nobody has said that it is scratch')


def look(directory, volume, state, days=None, names=None, abort=None, standalone=False,
         drive_type='3490E'):
    """The view of the order: {volume, status, since, source, written,
    in_place, image (of now), can, why, pending, folders, the last that came
    first}.  names: of Kept.told.  It only reads; of an image, its headers and
    labels.

    in_place: it is not empty, and no mount has written on it since it was
    scratch (_as_returned()): what it has is what it had when it was returned,
    no reclaim has taken it to quarantine, and nothing has to come back."""
    present, terms = Present(directory, volume), quarantine.Terms(directory, days)
    why = (None if state is not None else 'the scratch state of the library is not known')
    if why is None and present.state not in ('CLEAN', 'NONE'):
        why = f'{volume} is retained ({present.state})'
    if why is None and cloudstate.pending_order(directory, volume):
        why = cloudstate.half_way_text(volume)
    why = why or _scratch_enough(state, volume, present)
    order, folders = pending(directory, volume), []
    later = present.written                 # than the folder in turn: a use of the volume
    if order is not None:
        why = None
    for name, _, kind, shape in reversed(quarantine.folders(directory, volume)):
        written, later = later, True
        if kind not in KINDS:
            continue
        leaves, stays = terms.leaves(name)
        row = {'folder': name, 'event': quarantine.EVENTS[kind], 'at': _stamp(folder_epoch(name)),
               'bytes': shape['bytes'], 'delete_at': _stamp(leaves), 'stays': stays,
               'where': None, 'image': None, 'can': False, 'why': None, 'labelled': None,
               'files_total': 0, 'files': [], 'zos': None}
        folders.append(row)
        if order is not None:
            # Its image is in one place or in the other: it is not read again.
            row['can'] = name == order['folder']
            if not row['can']:
                row['why'] = _other_first(volume, order)
            continue
        try:
            kept = Kept(directory, volume, name)
            row.update(where=kept.where, image={key: kept.image[key] for key in IMAGE})
            if abort is not None and abort():
                raise RestoreRefused(409, f'Volume {volume} was taken while it was read: ask again')
            row.update(kept.told(names, standalone, drive_type, written), can=True)
        except RestoreRefused as exc:
            if abort is not None and abort():
                raise
            row['why'] = exc.message
        except (OSError, RecoveryRequired, ValueError) as exc:
            row['why'] = f'{name} cannot be read: {exc}'        # and the others are told
    now = status_of(state, volume)
    return dict(now, volume=volume, written=present.written,
                in_place=present.written and _as_returned(now) and order is None,
                image=None if present.image is None else {key: present.image[key]
                                                          for key in IMAGE},
                can=order is not None or why is None and any(row['can'] for row in folders),
                why=why,
                pending=None if order is None else {
                    'folder': order['folder'], 'operator': order.get('operator'),
                    'since': order['t']},
                folders=folders)


def _other_first(volume, order):
    return (f'{volume}: its order to take {order["folder"]} back is half way: ask for that one '
            'again')


def _stamp(when):
    return None if when is None else utc_stamp(when)


# -- the order ------------------------------------------------------------------------------

def prepare(directory, volume, name, abort=None):
    """The image of that folder, read whole and compared (the module's doc):
    what restore() takes.  An order that is half way has done it already."""
    order = pending(directory, volume)
    if order is not None:
        _of_volume(volume, name)
        if order['folder'] != name:
            raise RestoreRefused(409, _other_first(volume, order))
        return order, None
    kept = Kept(directory, volume, name)
    before = kept.identity()
    kept.verify(abort)
    if kept.identity() != before:
        raise RestoreRefused(409, f'{name} changed while it was read: look at it again')
    return kept, before


def restore(directory, volume, prepared, state, operator, newer=None, now=None):
    """The order (the module's doc).  The caller holds the volume
    (OwnershipCatalog.hold_retained) and has seen that the server does not
    retain it, or that an order of it is half way.  newer: the SHA-256 of the
    image written on it since, which the operator lets go to quarantine.
    Returns the record; RestoreRefused, nothing changed; HalfWay."""
    directory = Path(directory)
    if not operator:
        raise RestoreRefused(400, 'The operator that asks for it is needed')
    if state is None:
        raise RestoreRefused(409, f'{volume}: the scratch state of its library is not known: '
                                  'nothing would keep the scratch mounts from it')
    with quarantine.gate(directory):
        what, identity = prepared
        if identity is None:
            order = pending(directory, volume)
            if order is None or order['id'] != what['id']:
                raise RestoreRefused(409, f'{volume}: its order ended meanwhile: look at it again')
            return _finish(directory, volume, order, state, now)
        return _begin(directory, volume, what, identity, state, operator, newer, now)


def _begin(directory, volume, kept, identity, state, operator, newer, now):
    if pending(directory, volume) is not None:
        raise RestoreRefused(409, f'{volume}: an order of it is half way: look at it again')
    again = Kept(directory, volume, kept.name)          # the purge had its turn before
    if again.identity() != identity or again.ledger.digest != kept.ledger.digest:
        raise RestoreRefused(409, f'{kept.name} changed since it was read: look at it again')
    if cloudstate.pending_order(directory, volume):
        raise RestoreRefused(409, cloudstate.half_way_text(volume))
    present = Present(directory, volume)
    if present.state not in ('CLEAN', 'NONE'):
        raise RestoreRefused(409, f'{volume} is retained ({present.state}): it is not scratch')
    why = _scratch_enough(state, volume, present)
    if why is not None:
        raise RestoreRefused(409, why)
    if present.written and present.image is None:
        raise RestoreRefused(409, f'{volume} has been written and has no ledger that says what is '
                                  'on it: have it verified first')
    if present.written and newer != present.image['sha256']:
        why = (f'{volume} is not empty: ask again naming the image that it has now (newer_image, '
               'its SHA-256), which goes to quarantine in its turn' if newer is None
               else f'{volume}: its image of now is not the one that was named: look at it again')
        raise RestoreRefused(409, why, details={'newer_image': present.image['sha256']})
    if newer is not None and not present.written:
        raise RestoreRefused(409, f'{volume}: nothing was written on it: ask again without '
                                  'newer_image')
    aside = f'{folder_stamp(now)}-{volume}{SUFFIX}'
    if not reading.absent(directory / QUARANTINE / aside):
        raise RestoreRefused(409, f'{volume}: asked a moment ago: try again in a second')
    order = dict(event='open', id=uuid.uuid4().hex, volume=volume, t=utc_stamp(now),
                 operator=operator, folder=kept.name, aside=aside, files=kept.files,
                 image=kept.image, where=kept.where, root=kept.ledger.digest,
                 before=present.digest, newer=present.image if present.written else None)
    entry, marked = None, False
    try:
        _append(directory, order)
        entry = state.restored(volume, now)
        marked = True
        forget_evidence(directory, {f'{volume}.aws'})
        _move(directory, volume, order, now)
    except fence.Fenced:
        raise
    except Exception as exc:
        _undo(directory, volume, order, state, entry, marked, exc, now)
        if isinstance(exc, OwnershipError):
            raise RestoreRefused(409, str(exc)) from exc
        raise RestoreRefused(409, f'{volume} was not taken back, and nothing changed: '
                                  f'{exc}') from exc
    stable = directory / f'{volume}.aws'
    if kept.where == DISK and kept.image['name'] == stable.name:
        record_evidence(stable, kept.image)             # read whole a moment ago
    return _done(directory, order, now)


def _undo(directory, volume, order, state, entry, marked, why, now):
    """The order failed.  Nothing of the volume had moved: it is what it was,
    and the order is over; HalfWay if something had, or if that could not be
    written: then the next start would do what was answered as not done."""
    aside = directory / QUARANTINE / order['aside']
    try:
        if _began(directory, volume, order):
            raise HalfWay(f'{volume}: the order began and did not end ({why}): nothing is lost, '
                          'and nobody can mount the volume until it does: ask for it again, or '
                          'the next start of the server ends it') from why
        if marked:
            state.not_restored(volume, entry)
        if not reading.absent(aside):
            fence.remove_dir(aside)
        if pending(directory, volume) is not None:      # else its line was not written at all
            _append(directory, dict(order, event='abandoned', t=utc_stamp(now), reason=str(why)))
    except fence.Fenced:
        raise
    except OSError as exc:
        raise HalfWay(f'{volume}: the order did not begin ({why}) and could not be called off '
                      f'({exc}): ask for it again, or the next start of the server does it') from exc


def _append(directory, record):
    append(state_path(directory, RESTORED), record, short='Short restore journal write')


def _began(directory, volume, order):
    """Whether anything of the volume, or of its old folder, has moved."""
    root = directory / QUARANTINE
    return (any(True for _ in reading.entries(root / order['aside']))
            or any(reading.absent(root / order['folder'] / name) for name in order['files']))


def _place(directory, volume, name):
    ledger = ledger_path(directory, volume)
    return ledger if name == ledger.name else directory / name


def _committed(directory, volume, order):
    """Step 6 is done.  Only it takes the old ledger from its folder, and only
    after step 3; the volume may have been used since, if step 7 was not
    written, and even have gone to scratch again."""
    root, ledger = directory / QUARANTINE, ledger_path(directory, volume)
    if not reading.absent(root / order['folder'] / ledger.name) or reading.absent(ledger):
        return False
    return (any(True for _ in reading.entries(root / order['aside']))
            or Ledger.scan(directory, volume).digest == order['root'])


def _move(directory, volume, order, now):
    """Steps 3 to 6, from wherever a cut left them."""
    root, ledger = directory / QUARANTINE, ledger_path(directory, volume)
    source, aside = root / order['folder'], root / order['aside']
    fence.make_dir(aside, parents=True, exist_ok=True)
    present = volume_files(directory, volume)
    for path in sorted(present, key=lambda path: path == ledger):       # the ledger last
        if path.name in order['files'] and reading.absent(source / path.name):
            continue                            # it is the old one, back already
        if not reading.absent(aside / path.name):
            raise RecoveryRequired(f'RECOVERY REQUIRED: {aside.name} has a {path.name} already')
        replace_file(path, aside / path.name, attempts=cutorder.tries(path))
    for changed in (aside, root, directory, state_dir(directory)):
        sync_directory(changed)
    for name in order['files']:
        if name != ledger.name:
            _put_back(source / name, _place(directory, volume, name))
    for changed in (directory, source):
        sync_directory(changed)
    _take_back_copy(directory, volume, order, now)
    _put_back(source / ledger.name, ledger)
    for changed in (state_dir(directory), source):
        sync_directory(changed)


def _take_back_copy(directory, volume, order, now):
    """Step 5."""
    stable = directory / f'{volume}.aws'
    cloudstate.take_back(directory, volume, order['folder'], order['aside'], order['image'],
                         first_labels(stable, volume) if order['where'] == DISK
                         and not reading.absent(stable) else None, now)


def _served(directory, volume, order):
    """What a server that did not know of the order made of the volume, half
    way as it was: None, nothing (its ledger is the one of before, or it has no
    image to use); True, it mounted the old image, that was back without its
    ledger, and nobody wrote on it: the order did what it was for; False,
    somebody used the volume, and what it has is theirs."""
    ledger, stable = Ledger.scan(directory, volume), directory / f'{volume}.aws'
    if (reading.absent(ledger_path(directory, volume)) or ledger.digest == order['before']
            or reading.absent(stable) and cloudstate.in_cloud(directory, volume) is None):
        return None
    latest = ledger.latest
    return (ledger.damage is None and latest is not None
            and latest['state'] in ('CLEAN', 'MOUNTED') and latest['image']['name'] == stable.name
            and all(latest['image'][key] == order['image'][key] for key in IMAGE))


def _put_back(kept, place):
    if reading.absent(kept):
        if reading.absent(place):
            raise RecoveryRequired(f'RECOVERY REQUIRED: {place.name} is neither in its place nor '
                                   f'in {kept.parent.name}')
        return                                  # done before the cut
    if not reading.absent(place):
        raise RecoveryRequired(f'RECOVERY REQUIRED: there is another {place.name} in its place')
    # Nobody can mount the volume by now, so who has a file open is only
    # reading it, for a moment: each is tried as often as any other.
    replace_file(kept, place)


def _done(directory, order, now, **more):
    """Step 7.  The volume is back already: what fails here is said and no more,
    for the next start does it."""
    source = directory / QUARANTINE / order['folder']
    try:
        if not reading.absent(source) and not any(True for _ in reading.entries(source)):
            fence.remove_dir(source)
    except fence.Fenced:
        raise
    except OSError as exc:
        logging.warning('ETAPE %s: its old folder of quarantine, empty now, stays: %s',
                        order['volume'], exc)
    record = dict(order, event='done', t=utc_stamp(now),
                  quarantine=f'{QUARANTINE}/{order["aside"]}', **more)
    try:
        _append(directory, record)
    except fence.Fenced:
        raise
    except OSError as exc:
        logging.error('ETAPE %s: it is back, and the order could not be closed: %s: the next start '
                      'closes it', order['volume'], exc)
    return record


def _finish(directory, volume, order, state, now):
    """An order that began, to its end; the operator asked for it again, or
    the server starts.  RestoreRefused: it is over and was not done, for
    somebody used the volume meanwhile."""
    used = False
    try:
        if not _committed(directory, volume, order):
            served = _served(directory, volume, order)
            used = served is False
            # What is scratch after it was served, somebody has returned since.
            if not (used or state.came_back(volume)
                    or served and status_of(state, volume)['status'] == SCRATCH):
                state.restored(volume, now)
            if used:
                _append(directory, dict(order, event='abandoned', t=utc_stamp(now), reason=USED))
            elif served:
                _take_back_copy(directory, volume, order, now)
            else:
                forget_evidence(directory, {f'{volume}.aws'})
                _move(directory, volume, order, now)
    except fence.Fenced:
        raise
    except (OSError, OwnershipError, RecoveryRequired, ValueError) as exc:
        raise HalfWay(f'{volume}: its order is still half way ({exc}): nothing is lost; ask for it '
                      'again, or the next start of the server ends it') from exc
    if used:
        raise RestoreRefused(409, f'{volume}: its order to take {order["folder"]} back is over and '
                                  f'was not done: {USED}, and keeps what it has; what it was '
                                  f'before the order is in {order["aside"]}: look at it again')
    return _done(directory, order, now, resumed=True)


def _overtaken(directory, volume, order):
    """Why an order that a cut stopped before it moved anything is not done
    now, or None."""
    source = directory / QUARANTINE / order['folder']
    if any(reading.absent(source / name) for name in order['files']):
        return f'{order["folder"]} is no longer whole'
    if Ledger.scan(directory, volume).digest != order['before']:
        return USED
    return None


def finish(directory, state, catalog=None, now=None):
    """The start of the server, before the ledgers are recovered: each order
    that a cut left is finished (the module's doc).  Returns the volumes that
    are back; one that could not be finished is kept from the mounts
    (catalog.retain) and the next start, or the operator, tries again."""
    directory, back = Path(directory), []
    for volume, order in sorted(quarantine.restores(directory).items()):
        try:
            if state is None:
                raise HalfWay('the scratch state of the library is not known')
            began = _began(directory, volume, order)
            why = None if began else _overtaken(directory, volume, order)
            if why is not None:
                if state.came_back(volume):
                    entry = state.known()[volume]
                    state.not_restored(volume, {key: value for key, value in entry.items()
                                                if key != 'restored'})
                aside = directory / QUARANTINE / order['aside']
                if not reading.absent(aside):
                    fence.remove_dir(aside)             # empty: nothing had moved
                _append(directory, dict(order, event='abandoned', t=utc_stamp(now), reason=why))
                logging.error('ETAPE %s: the order to take %s back was cut before it moved '
                              'anything, and is not done: %s', volume, order['folder'], why)
                continue
            _finish(directory, volume, order, state, now)
        except fence.Fenced:
            raise
        except RestoreRefused as exc:
            logging.error('ETAPE %s', exc.message)
            continue
        except Exception as exc:            # of one volume: the others have their turn
            logging.error('ETAPE %s: the order to take %s back is not finished: %s', volume,
                          order.get('folder'), exc if isinstance(exc, (HalfWay, OSError))
                          else repr(exc))
            if catalog is not None:
                catalog.retain(volume)
            continue
        logging.warning('ETAPE %s: the order to take %s back, that a cut left, is finished', volume,
                        order['folder'])
        back.append(volume)
    return back


def half_way(directory):
    """For a start that cannot read the orders: the volumes that one of them
    may have left half way, by their files.  Only one whose last folder of
    quarantine is a restore's can be: what a later use left there says that
    the volume went on.  OSError: nor can that be known."""
    directory, last = Path(directory), {}
    for entry in reading.entries(directory / QUARANTINE):
        match = QUARANTINED.fullmatch(entry.name)
        if match is not None:
            mine = match.group(1), match.group(3) == SUFFIX, entry.name
            last[match.group(2)] = max(mine, last.get(match.group(2), mine))
    out = []
    for volume, (_, restored, name) in sorted(last.items()):
        try:
            if restored and _may_be_half_way(directory, volume, name):
                out.append(volume)
        except (OSError, RecoveryRequired, ValueError) as exc:
            logging.error('ETAPE %s: it is not known whether it is back whole: %s', volume, exc)
            out.append(volume)
    return out


def _may_be_half_way(directory, volume, aside):
    """Between the first move of step 3 and step 6 the volume has no ledger,
    or has the one of before and no image, which is in `aside`."""
    ledger, image = ledger_path(directory, volume), f'{volume}.aws'
    names = {entry.name for entry in reading.entries(directory / QUARANTINE / aside)}
    if not names:
        return False
    if reading.absent(ledger):
        return True
    if ledger.name in names or not reading.absent(directory / image):
        return False
    # Without its image, and nothing was put aside but one: of the volume of
    # before, or of an empty tape that had no ledger yet; then the volume is
    # back, and only in the cloud.
    return (cloudstate.in_cloud(directory, volume) is None
            or image in names and not only_labels(directory / QUARANTINE / aside / image, volume))
