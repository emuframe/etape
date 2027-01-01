"""Design 190.2 and 190.3: the card of one tape, and the totals of a library.

What is known of a tape is in four places, and each may fail to answer without
the others: the memory of the server (its state, its unit, its copy in the
cloud), the folder of its library (its image, its index, its ledger, the older
images in quarantine), the state of the scrub, and the audit journal, in the
folder of the first library (its mounts, its jobs and the files written on it).
Each part is read here on its own; who puts them together (per_drive_api) says
which ones are not known, and why.

Three rules.  States is of the memory only and says the same as the list of the
volumes of a library: it is asked for each letter that somebody writes in a
search, with 100,000 volumes.  No image is read: what the tape has written
comes from its index, and its files from the audit.  And what the audit says is
what was written, not what the labels say: History.files() says when it does
not have the whole of it.
"""
import heapq
from pathlib import Path
import re

import aws_index
from per_drive_awaited import AwaitedLibrary
import per_drive_cloudstate as cloudstate
from per_drive_cutorder import QUARANTINE
from per_drive_durability import Ledger, RecoveryRequired
from per_drive_layout import state_dir, state_path
import per_drive_reading as reading
from per_drive_times import (QUARANTINED, entry_utc, epoch, folder_epoch, moment, utc_stamp)
from per_drive_usage import Gently
from per_drive_uses import EVENT

IMAGE = re.compile(r'([A-Z0-9]{6})\.aws')
INDEX = re.compile(r'\.([A-Z0-9]{6})\.etape-index')
# What put an image in quarantine, by the end of its folder's name.
EVENTS = {None: 'replacement', '-scratch': 'scratch', '-rollback': 'rollback',
          '-release': 'release', '-restored': 'restore'}
BLANK = 'replacement', 'scratch'        # the volume began again, with nothing on it
BACK = 'rollback', 'restore'            # it went back to an image of before
MOUNTS = 10                             # of the last ones, on a card
FILES = 200                             # of a tape, on a card: the last ones
# Microseconds: that a record may come after its mount, and that the clocks of
# z/OS and of the server may differ.
LATE, SLACK = 600 * 1000000, 2 * 1000000
WRITES = frozenset(('OUTPUT', 'OUTIN', 'OUTINX', 'EXTEND'))
WHOLE, PART, DOUBTFUL = 'whole', 'part', 'doubtful'
# The keys of a mount on a card that are those of its line of use.
OF_A_USE = ('device', 'library', 'mode', 'job', 'jobid', 'user', 'step', 'dsn', 'opens', 'mounted',
            'ended', 'seconds', 'bytes_written', 'bytes_read', 'how', 'resumed')


# -- the state, from memory --------------------------------------------------------

class States:
    """What each volume of a library is now, as the list of its volumes says
    it.  retained: {volume: entry} of its monitor.  A library that is not in
    service says nothing: `missing`, and the states are None."""

    def __init__(self, config, store, retained=None):
        self.config, self.store, self.retained = config, store, retained or {}
        self.missing = isinstance(store, AwaitedLibrary)
        self.standalone = bool(getattr(config, 'standalone', False))
        self.volumes = (config if self.missing else store).policy.volumes or frozenset()
        self.entries, self.reserved, self.mounted = {}, {}, {}
        if self.missing:
            return
        # `entries` as it is, not a copy (known()): it is replaced whole, never
        # changed, and nothing here is.
        if self.standalone:
            self.entries = store.standalone.entries
            self.reserved = store.standalone.reservations()
        elif getattr(store, 'scratch', None) is not None:
            self.entries = store.scratch.entries
        self.mounted = store.catalog.snapshot()

    def state(self, volume):
        """(status, state): what its library's manager says of it, and what
        it is for the server."""
        if self.missing:
            return None, None
        entry = self.entries.get(volume)
        status = (entry.get('status') if isinstance(entry, dict) else None) or 'UNKNOWN'
        held = self.mounted.get(volume)
        if held is not None:
            return status, 'RETAINED' if held['recovery_required'] else 'MOUNTED'
        if self.standalone and volume in self.reserved:
            return status, 'RESERVED'
        return status, 'RETAINED' if volume in self.retained else status

    def of(self, volume):
        status, state = self.state(volume)
        entry, held = self.entries.get(volume), self.mounted.get(volume)
        device = system = mode = None
        if held is not None:
            device, mode = held['owner'].device, held['mode']
            system = (self.store.catalog.holder(volume) or (None,))[0]
        elif state == 'RESERVED':
            unit = self.reserved[volume]
            system, device = unit if isinstance(unit, tuple) else (None, unit)
        retained = (None if self.missing else held['recovery_required']
                    if held is not None and self.standalone else volume in self.retained)
        why = self.retained.get(volume) or {}
        return {'volume': volume, 'library': self.config.name, 'status': status, 'state': state,
                'media': self.config.policy.media_for(volume),
                'device': None if device is None else f'{device:04X}', 'system': system,
                'mode': mode, 'since': entry_utc(entry) if isinstance(entry, dict) else None,
                'source': entry.get('source') if isinstance(entry, dict) else None,
                'retained': retained, 'reason': why.get('reason') if retained else None}


# -- all the tapes of a library -----------------------------------------------------

def measure(directory):
    """{volume: (the bytes of its image, or None: it is not here; the time of
    its last session, or None)}, from the two listings of its folder.
    OSError: it does not say."""
    images, last = {}, {}
    for folder, names in ((Path(directory), IMAGE), (state_dir(directory), INDEX)):
        for entry in reading.entries(folder):
            match = names.fullmatch(entry.name)
            if match is None:
                continue
            try:
                found = entry.stat()
            except FileNotFoundError:
                continue                        # it went meanwhile
            volume = match.group(1)
            if names is IMAGE:
                images[volume] = found.st_size
            last[volume] = max(last.get(volume, 0.0), found.st_mtime)
    return {volume: (images.get(volume), when) for volume, when in last.items()}


def totals(states, sizes, top):
    """The tapes of a library added up by state, the biggest and those that
    were not used for longest.  sizes: of measure(), or None: not known, and
    then only the numbers of tapes are."""
    policy, rows, has, media = states.config.policy, {}, [], {}
    nothing, of = (None, None), (sizes or {}).get
    for volume in Gently(states.volumes):
        status, state = states.state(volume)
        row = rows.get(state)
        if row is None:
            row = rows[state] = {'state': state, 'volumes': 0, 'bytes': 0, 'images': 0}
        row['volumes'] += 1
        kind = policy.media_for(volume)
        media[kind] = media.get(kind, 0) + 1
        size, when = of(volume, nothing)
        if size is not None:
            row['bytes'] += size
            row['images'] += 1
            has.append((size, when, volume, status))
    capacity = sum(count * policy.media_capacity(kind) for kind, count in media.items())

    def row_of(size, when, volume, _):
        return {'volume': volume, 'state': states.state(volume)[1], 'bytes': size,
                'capacity_bytes': policy.capacity_for(volume), 'used_at': utc_stamp(when)}
    known = sizes is not None
    if not known:
        for row in rows.values():
            row['bytes'] = row['images'] = None
    return {'volumes': len(states.volumes),
            'by_state': [rows[state] for state in sorted(rows, key=str)],
            'bytes': sum(size for size, *_ in has) if known else None,
            'images': len(has) if known else None, 'capacity_bytes': capacity,
            'biggest': [row_of(*one) for one in heapq.nlargest(top, has)] if known else None,
            # A scratch tape waits for nobody: it is not one that is not used.
            'idle': [row_of(*one) for one in heapq.nsmallest(
                top, (one for one in has if one[3] != 'SCRATCH'), key=lambda one: one[1:3])]
            if known else None}


# -- the folder of one tape ----------------------------------------------------------

def older_images(directory, volume):
    """What quarantine keeps of a volume, the last first.  OSError."""
    rows = []
    for entry in reading.entries(Path(directory) / QUARANTINE):
        match = QUARANTINED.fullmatch(entry.name)
        if match is None or match.group(2) != volume:
            continue
        when, image = folder_epoch(entry.name), reading.stat(
            Path(directory) / QUARANTINE / entry.name / f'{volume}.aws')
        rows.append({'folder': entry.name, 'event': EVENTS.get(match.group(3), 'other'),
                     'at': None if when is None else utc_stamp(when), 'image': image is not None,
                     'bytes': None if image is None else image.st_size})
    return sorted(rows, key=lambda row: (row['at'] or '', row['folder']), reverse=True)


def _written(directory, volume, image):
    """(the bytes of its blocks not compressed, its blocks, its tape marks) by
    its index; None each when it has none of this image, or when it does not
    know yet the length of a block that is compressed."""
    try:
        index = aws_index.decode_sidecar(
            reading.read_bytes(state_path(directory, f'.{volume}.etape-index')), image)
    except (FileNotFoundError, aws_index.LoadRefused):
        return None, None, None
    marks = index.kinds.count(aws_index.KIND_TM)
    known = index.logical.count(0) == marks         # a block has at least a byte
    return sum(index.logical) if known else None, len(index) - marks, marks


def on_disk(directory, volume):
    """What the folder of its library says of one tape: {'image': or None,
    'written': the epoch of the last write of that image or None, 'older',
    'copies'}.  OSError: it does not say."""
    try:
        latest = Ledger(directory, volume).latest
    except (RecoveryRequired, ValueError):
        latest = None                           # what is wrong with it, the ledger's own view says
    image = (latest or {}).get('image')
    name = f'{volume}.aws' if image is None else image['name']
    found, last, written = reading.stat(Path(directory) / name), None, None
    if found is not None:
        written = found.st_mtime                # to read it changes its index only
        used, blocks, marks = (None,) * 3 if image is None else _written(directory, volume, image)
        index = reading.stat(state_path(directory, f'.{volume}.etape-index'))
        last = max(found.st_mtime, 0.0 if index is None else index.st_mtime)
        found = {'stored_bytes': found.st_size, 'used_bytes': used, 'blocks': blocks,
                 'tape_marks': marks, 'used_at': utc_stamp(last)}
    cloud = cloudstate.read(directory, volume)
    copies = [] if cloud is None else [
        {'at': copy['at'], 'bytes': copy['image']['size'], 'current': copy is cloud['copy'],
         'checked_at': copy['read_back']}
        for copy in ([cloud['copy']] if cloud['copy'] else []) + cloud['old'][::-1]]
    return {'image': found, 'written': written, 'older': older_images(directory, volume),
            'copies': copies}


def sizes(image, copies, policy, volume):
    """The sizes of a tape: its image here, or the one that is in the cloud."""
    capacity, device = policy.capacity_for(volume), policy.capacity_mode == 'device'
    out = {'capacity_bytes': capacity, 'capacity_counts': 'stored' if device else 'used',
           'stored_bytes': None, 'used_bytes': None, 'blocks': None, 'tape_marks': None,
           'filled_percent': None, 'used_at': None}
    if image is not None:
        out.update(image)
    else:
        out['stored_bytes'] = next((copy['bytes'] for copy in copies if copy['current']), None)
    counts = out['stored_bytes'] if device else out['used_bytes']
    if counts is not None and capacity:
        out['filled_percent'] = round(100.0 * counts / capacity, 1)
    return out


# -- the audit of one tape -------------------------------------------------------------

class History:
    """The last mounts of a volume and the files that were written on it, by
    the lines of the audit journal, given to line() from the newest one.

    A file is on the tape if nothing was written before it, or in its place,
    later: writing file n ends the tape after it.  older: of older_images(),
    or None: not known.  An image that began again has nothing of before, and
    one that went back to an older one makes the list doubtful.  So does a
    later opening of one of them to read and write (INOUT), if its mount wrote
    or it is not known: z/OS does not say which of its files it wrote.
    now: (the system, the device, since which microsecond, the bytes written)
    of the mount of now, which has a place of its own in the card.  library,
    devices: of whom the mounts have to be, when the volume is in more than one
    library (None: all)."""

    def __init__(self, volume, older=(), now=None, most=MOUNTS, library=None, devices=()):
        self.volume, self.most, self.now = volume, most, now
        self.library, self.devices = library, devices
        self.needle = f'"volume":"{volume}"'.encode('ascii')
        self.began = max((moment(row['at']) for row in older or ()
                          if row['event'] in BLANK and row['at']), default=None)
        self.back = max((moment(row['at']) for row in older or ()
                         if row['event'] in BACK and row['at']), default=None)
        self.doubtful = older is None
        self.mounts, self._files, self._ends, self._starts = [], {}, {}, {}
        self._limit = 1 << 32               # no file from this one on is of before
        self.whole = False
        self._last_write = None

    @property
    def done(self):
        """Nothing older adds anything."""
        return self.whole and len(self.mounts) >= self.most

    def line(self, line, parse):
        """parse: of the journal (per_drive_audit), for a line that has the
        volume; one that is torn or damaged says nothing."""
        if self.needle not in line:
            return
        try:
            entry = parse(line + b'\n')[0]
            if (entry.get('volume') == self.volume and entry['event'] in (EVENT, 'START', 'END')
                    and (self.library is None or entry.get('library', self.library) == self.library
                         and int(entry['device'], 16) in self.devices)):
                getattr(self, f'_{entry["event"].lower()}')(entry, moment(entry['received']))
        except (ValueError, KeyError, TypeError):
            return

    def _use(self, entry, at):
        row = dict({key: entry.get(key) for key in OF_A_USE}, system=entry.get('system'),
                   opened=None)
        # An opening that z/OS told after this line was written came first here.
        for key, (other, when) in list(self._starts.items()):
            if self._is_of(row, key[:2], when, other['opened'], other['jobid']):
                self.mounts.remove(self._starts.pop(key)[0])
                self._name(row, other)
        self.mounts.append(row)

    def _end(self, entry, at):
        self._ends.setdefault(self._file(entry), entry)

    @staticmethod
    def _file(entry):
        return entry.get('system'), entry['device'], entry['mgen'], entry['file']

    def _start(self, entry, at):
        written = self._of_a_mount(entry, at)
        end = self._ends.pop(self._file(entry), {})     # of this opening, and of none before it
        if self.began is not None and at < self.began:
            self.whole = True                   # all of before went with that image
        if self.whole or type(entry['file']) is not int:
            return
        number = max(entry['file'], 1)          # 0: the first of its volume, for z/OS
        if entry['open'] == 'INOUT' and number < self._limit and written != 0:
            self.doubtful = True
        if entry['open'] not in WRITES:
            return
        extends, when = entry['open'] == 'EXTEND', entry.get('time') or entry['received']
        self._last_write = self._last_write or at
        if number < self._limit:
            row = self._files.get(number)       # it was extended later
            if row is None:
                row = self._files[number] = dict(
                    {name: entry.get(name) for name in ('dsn', 'job', 'jobid', 'user', 'step')},
                    file=number, created=None, written=when, blocks=end.get('blocks'),
                    result=end.get('result'))
            if not extends:
                row['created'] = when
        self._limit = min(self._limit, number + extends)
        # The first of the tape, or the one that goes on from another tape.
        self.whole = not extends and (number == 1 or entry.get('func') == 'EOV')

    def _of_a_mount(self, entry, at):
        """The bytes that the mount of an opening wrote, or None: a server of
        before design 190, and one that died, left no line of it."""
        unit, when = (entry.get('system'), entry['device']), entry.get('time') or entry['received']
        if self.now is not None and unit == self.now[:2] and at >= self.now[2]:
            return self.now[3]
        for row in self.mounts:
            if self._is_of(row, unit, at, when, entry.get('jobid')):
                self._name(row, entry)
                return row['bytes_written']
        key = unit + (entry['mgen'], entry.get('jobid'))
        row = self._starts.get(key, (None,))[0]
        if row is None:
            row = dict(dict.fromkeys(OF_A_USE), opens=0, **{
                name: entry.get(name)
                for name in ('device', 'system', 'job', 'jobid', 'user', 'step', 'dsn')})
            self.mounts.append(row)
        self._starts[key] = row, at
        row['opens'] += 1
        row['opened'] = when                    # its first one, in the end
        return None

    @staticmethod
    def _is_of(row, unit, at, opened, jobid):
        """Whether an opening that was received then is of this mount, by its
        line.  One that came later has to be of its job or, when a line has
        none, of its time by z/OS."""
        if (row['system'], row['device']) != unit or row['mounted'] is None:
            return False
        first, last = moment(row['mounted']) - SLACK, moment(row['ended']) + SLACK
        its = row['jobid'] == jobid or (row['jobid'] is None
                                        and first <= (moment(opened) or 0) <= last)
        return first <= at <= last + (LATE if its else 0)

    @staticmethod
    def _name(row, opening):
        """The job of a mount whose line was written before anybody said it."""
        if row['job'] is None and row['jobid'] is None:
            row.update((name, opening.get(name)) for name in ('job', 'jobid', 'user', 'step', 'dsn'))

    def files(self):
        """{'known', 'count', 'rows'}: by number, the last FILES of them.
        known: whole; part (the lines that were read do not go back to the
        first file of the tape); doubtful (it went back to an older image
        after its last write, or a program may have written on it since, or
        it is not known whether one of them did)."""
        rows = [self._files[number] for number in sorted(self._files)]
        doubtful = self.doubtful or (self.back is not None and self.back > (self._last_write or 0))
        return {'known': DOUBTFUL if doubtful else WHOLE if self.whole else PART,
                'count': len(rows), 'rows': rows[-FILES:]}


def checked(scrub, directory, volume, written=None):
    """{'at', 'result', 'current'} of the last time that the scrub read its
    image whole, or None: never.  current: whether that is what it has now:
    written, the epoch of its last write, is not later (None: not known)."""
    for library in getattr(scrub, 'libraries', None) or ():
        if Path(library.directory) == Path(directory):
            entry = library.state.get(volume)
            if entry is not None:
                when = epoch(entry['t'])
                # The scrub's stamp has whole seconds.
                current = None if None in (when, written) else written < when + 1
                return {'at': None if when is None else utc_stamp(when), 'result': entry['result'],
                        'current': current}
    return None
