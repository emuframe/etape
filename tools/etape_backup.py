#!/usr/bin/env python3
"""A backup of the server's tapes and state, made while it works.

    python tools/etape_backup.py copy --to /mnt/nas/etape           # what changed
    python tools/etape_backup.py copy --to /mnt/nas/etape --keep 30
    python tools/etape_backup.py list /mnt/nas/etape
    python tools/etape_backup.py verify /mnt/nas/etape              # the last copy, whole
    python tools/etape_backup.py verify /srv/etape/etape.json       # a server that is stopped
    python tools/etape_backup.py restore /mnt/nas/etape /srv/etape-new

  copy       makes a copy in a folder of another disk or a NAS.  Only the tapes
             that changed are read and written; each copy says all that it is
             made of, so any of them is restored alone.  The server may be at
             work: each tape is taken as it was at its last commit, and
             compared with the SHA-256 of its ledger.  One that a job is
             adding files to is left for the end, and is then taken at its last
             commit too.  The state and the configuration, with the files that
             it names (passwords and keys), go last.
             A tape that could not be taken keeps the one of the copy before,
             if there is one: the copy says which, and why, and ends with 1.
             --keep N: after a copy with nothing left out, the ones before the
             last N are removed, and the tapes that only they had.  Without it
             nothing is ever removed.
             --check: the tapes that did not change are read too, where they
             were copied, and one that was damaged there is written again.
  list       the copies of that folder.
  verify     reads every tape of a copy, or of a server that is stopped, or of
             a snapshot of its disk (--library), and says which are good,
             damaged or missing, and which a job was writing: the server starts
             with these as after a power cut.  Changes nothing.
  restore    the last copy, or --copy STAMP, in a folder that is empty or is
             not there, never over anything.  Every file is compared as it is
             written, and the configuration goes last: no server starts on a
             restore that was cut.  A library whose folder was given whole in
             the configuration goes to that folder, or to the one of --library.
             Run by root, what it makes is of the owner of the folder: give it
             before, for a change of owner afterwards makes the first start of
             the server read every tape.

The configuration is the server's (--config, else ETAPE_CONFIG).
--library NAME=FOLDER says where the folder of a library is for this order: in
a mounted snapshot (copy, verify), or where it has to go (restore).
--also FILE copies one more file (as many times as needed), such as the
certificate of the API.

The copy has all that the server has, its passwords, keys and tokens too: only
who runs this may read its folder.  What is not in it: the quarantine, the
records of who has the server's folder, and what the server makes again.
Plain standard library.  Exit status: 0 done, and all is right; 1 refused, or
something is not right; 2 usage.
"""
import argparse
from collections import Counter, namedtuple
from contextlib import ExitStack, contextmanager, suppress
import errno
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'python_server'), str(ROOT / 'tools')]

import aws_format  # noqa: E402
import per_drive_cloudstate as cloudstate  # noqa: E402
import per_drive_durability as durability  # noqa: E402
import per_drive_evidence as evidence  # noqa: E402
import per_drive_fence as fence  # noqa: E402
import per_drive_fileowner as fileowner  # noqa: E402
import per_drive_reading as reading  # noqa: E402
import per_drive_scratchsync as scratchsync  # noqa: E402
import per_drive_storage as storage  # noqa: E402
import per_drive_times as times  # noqa: E402
import per_drive_writepoint as writepoint  # noqa: E402
from per_drive_config import (_read, library_names, load_server_configuration,  # noqa: E402
                              nested)
from per_drive_durability import Ledger, RecoveryRequired  # noqa: E402
from per_drive_ha import LeaseHeld, check_unleased  # noqa: E402
from per_drive_layout import ledger_path, state_dir  # noqa: E402
from per_drive_ownership import Turn, folder_lock_held  # noqa: E402
from per_drive_tiercopy import MIB, Budget, read_part  # noqa: E402

FORMAT, VERSION = 'etape-backup', 1
MARK, LOCK, MANIFEST = 'etape-backup.json', '.etape-backup.lock', 'manifest.json'
# Who reads a copy has one of these, and who removes copies has them all.
READING = tuple(f'.etape-backup.reading-{number}' for number in range(1, 9))
READING_WAIT = 60                   # seconds that a reader waits for the one that removes
IMAGES, COPIES = 'images', 'copies'
STAMP = re.compile(r'\d{8}-\d{6}Z')
VOLUME_FILE = re.compile(r'([A-Z0-9]{6})\.aws')
LEDGER_FILE = re.compile(r'\.([A-Z0-9]{6})\.etape-ledger')
IMAGE_FILE = re.compile(r'[A-Z0-9]{6}-([0-9a-f]{64})\.aws')
RATE = 100                          # MB a second: the tapes need the disk too
PART = 4 * MIB
ROUNDS, PAUSE = 5, 2.0              # looks at a volume that changes, and the wait between them
WRITE_PROTECTED = 19                # Windows: ERROR_WRITE_PROTECT
SAY = 60                            # seconds between two lines of a long copy
ASTRAY = 60                         # seconds that the clock and the name of a copy may differ
# Of etape-state: a volume's own files (they go in the manifest), what the
# server makes again, what says who has the folder now, and temporaries.
NOT_COPIED = re.compile(r'\.[A-Z0-9]{6}\.etape-(ledger|index|writing|cloud)|\.etape-evidence'
                        r'|\.etape-owner\.json|\.etape-storage-check-.*|.*\.(tmp|lock)'
                        r'|.*\.db-(wal|shm|journal)')
FOLDERS_NOT_COPIED = frozenset({'lease'})
GOOD, RETAINED, DAMAGED, MISSING, CLOUD, NEW = ('good', 'retained', 'damaged', 'missing',
                                                'in the cloud', 'never mounted')
NOT_ITS_IMAGE = 'its image is not the one of its ledger'
CHANGED = 'it changed while it was read'
NO_LEDGER = 'it has data and no ledger: right only of a tape that was brought from elsewhere'


class Usage(Exception):
    """What was asked for is not an order: exit 2."""


class Refused(Exception):
    """Nothing is done, or no more is: exit 1."""


class Moved(Exception):
    """The volume changed while it was read: it is looked at again."""


class Bad(Exception):
    """What is on the disk is not what its ledger says."""


class Damaged(Bad):
    """And the image was read to know it."""


# -- what is copied from, and where a copy goes -------------------------------------------

Source = namedtuple('Source', 'path data config folders')


def source_of(path, moved):
    """The configuration of a server and the folder of each library.  No
    folder is looked at here: one that does not answer stops only itself."""
    if path is None:
        raise Usage('whose configuration?  --config FILE, or ETAPE_CONFIG')
    path = Path(path)
    try:
        data = _read(path)
        config = load_server_configuration(path, missing=library_names(data))
    except (OSError, ValueError) as exc:
        raise Usage(f'the configuration {path}: {exc}') from None
    folders = {library.name: library.tape_directory for library in config.libraries}
    for name, folder in moved.items():
        if name not in folders:
            raise Usage(f'--library {name}: the configuration has {", ".join(folders)}')
        folders[name] = folder
    return Source(config.path, data, config, folders)


def named_files(value, base, where=''):
    """(what it is for, its path) of each file that a configuration names, in
    a key that ends in _file."""
    if isinstance(value, dict):
        for key, inner in value.items():
            name = f'{where}{key}'
            if key.endswith('_file') and isinstance(inner, str):
                yield name, Path(os.path.abspath(base / inner))
            else:
                yield from named_files(inner, base, name + '.')
    elif isinstance(value, list):
        for number, inner in enumerate(value):
            name = inner.get('name', number) if isinstance(inner, dict) else number
            yield from named_files(inner, base, f'{where}{name}.')


def sealed(value):
    body = durability.canonical(value)
    return body + b'\n' + hashlib.sha256(body).hexdigest().encode('ascii') + b'\n'


def unsealed(data):
    body, check, rest = data.split(b'\n', 2)
    if rest or hashlib.sha256(body).hexdigest().encode('ascii') != check:
        raise ValueError('its sum does not match')
    value = json.loads(body)
    if value.get('format') != FORMAT or value.get('version') != VERSION:
        raise ValueError(f'it is not a {FORMAT} of version {VERSION}')
    return value


def moment(stamp):
    """The seconds that the name of a copy says, or None: it is not one."""
    return times._epoch(stamp, times.FOLDER) if STAMP.fullmatch(stamp) else None


class Now(Turn):
    """A turn that is not waited for."""
    WAIT = 0.0


class Store:
    """The folder of the copies:

      etape-backup.json                  what this folder is
      images/LIBRARY/VOLSER-SHA256.aws   each image once
      copies/STAMP/manifest.json         a copy: each volume, its ledger and its image
      copies/STAMP/...                   its state files and its configuration

    A copy without a manifest is one that was cut: it counts for nothing."""

    def __init__(self, folder):
        self.folder = Path(os.path.abspath(folder))

    def begin(self):
        """Ready to take a copy: a folder of copies, or an empty one."""
        why = fileowner.no_folder(self.folder, ': create it, or mount its disk')
        if why:
            raise Refused(why)
        if reading.absent(self.folder / MARK):
            if any(entry.name not in (LOCK, *READING, IMAGES, COPIES)
                   for entry in reading.entries(self.folder)):
                raise Refused(f'{self.folder} has other things in it: give a folder of its own')
            for name in (IMAGES, COPIES):
                fence.make_dir(self.folder / name, exist_ok=True)
            fence.write_atomic(self.folder / MARK, sealed({'format': FORMAT, 'version': VERSION}))
        self.known()
        # Made by who makes the copies: one that root made to read them would
        # be closed to it.
        for name in READING:
            if reading.absent(self.folder / name):
                with Turn(self.folder / name):
                    pass
        if storage.describe(self.folder.resolve()).kind != storage.LOCAL:
            durability.set_network_folder(self.folder)      # what is written is read back

    def known(self):
        try:
            unsealed(reading.read_bytes(self.folder / MARK))
        except FileNotFoundError:
            raise Usage(f'{self.folder} is not a folder of copies of this tool') from None
        except (ValueError, KeyError, AttributeError) as exc:
            raise Refused(f'{self.folder / MARK}: {exc}') from None

    def being_read(self):
        """with it, no copy is removed.  Where nothing can be written there is
        no turn to take, and nobody removes anything."""
        held, end = ExitStack(), time.monotonic() + READING_WAIT
        while True:
            for name in READING:
                try:
                    held.enter_context(Now(self.folder / name))
                    return held
                except TimeoutError:
                    continue
                except OSError:
                    return held
            if time.monotonic() >= end:
                raise Refused('old copies are being removed there, or too many are read: try again')
            time.sleep(0.2)

    def stamps(self):
        """(the copies, those that were cut), the oldest first."""
        whole, cut = [], []
        for entry in reading.entries(self.folder / COPIES):
            if moment(entry.name) is not None:
                there = not reading.absent(self.folder / COPIES / entry.name / MANIFEST)
                (whole if there else cut).append(entry.name)
        return sorted(whole), sorted(cut)

    def manifest(self, stamp):
        try:
            return unsealed(reading.read_bytes(self.folder / COPIES / stamp / MANIFEST))
        except (OSError, ValueError, AttributeError) as exc:
            raise Refused(f'the copy {stamp} cannot be read: {exc}') from None

    def chosen(self, stamp=None):
        whole, _ = self.stamps()
        if stamp is None and not whole:
            raise Refused(f'{self.folder} has no whole copy')
        if stamp is not None and stamp not in whole:
            raise Usage(f'{self.folder} has no whole copy {stamp}: see list')
        return stamp or whole[-1]

    def bytes_of(self, each):
        """A small file of a copy; Bad when it is not what was copied."""
        try:
            data = reading.read_bytes(self.folder / each['name'])
        except OSError as exc:
            self.known()                # it answers: it is only this file
            raise Bad(fileowner.why_not(exc)) from None
        if (hashlib.sha256(data).hexdigest(), len(data)) != (each['sha256'], each['size']):
            raise Bad(f'{each["name"]} is not what was copied')
        return data


def put(path, data):
    """A new file and its folders, flushed."""
    fence.make_dir(path.parent, parents=True, exist_ok=True)
    fence.write_atomic(path, data)


# -- one volume -----------------------------------------------------------------------------

def maybe(path):
    """Its bytes, or None: there is no such file."""
    try:
        return reading.read_bytes(path)
    except FileNotFoundError:
        return None


def ledger_key(directory, name):
    """What is another one whenever its ledger has changed; None: it has none."""
    found = reading.stat(ledger_path(directory, name))
    return None if found is None else (found.st_mtime_ns, found.st_size, found.st_ino)


class Volume:
    """A volume as its files say at one moment.  Its ledger is read first and
    its image has to be the one that the ledger names: whatever the server does
    in between, those two are a state that a power cut could have left."""

    def __init__(self, directory, name):
        self.directory, self.name = Path(directory), name
        self.image = self.directory / f'{name}.aws'
        # The number of the image's file, and whether files were added to it.
        self.number, self.grown = None, False
        for _ in range(ROUNDS):
            self.key = ledger_key(directory, name)
            self.ledger = maybe(ledger_path(directory, name))
            self.writing = maybe(writepoint.path(directory, name))
            self.cloud = maybe(cloudstate.path(directory, name))
            if ledger_key(directory, name) == self.key:
                break                   # they are of the same record
        else:
            raise Moved(CHANGED)
        self.scan = Ledger.of(directory, name, self.ledger)
        self.latest = self.scan.latest
        # A new tape is committed under a name of its own, which its ledger
        # says until it has the name of the volume.
        if self.latest is not None and self.latest['image']['name'] != self.image.name:
            first = self.directory / self.latest['image']['name']
            if not reading.absent(first):
                self.image = first

    def unchanged(self):
        with suppress(OSError):
            return ledger_key(self.directory, self.name) == self.key
        return False

    @property
    def torn(self):
        """The last line of its ledger is half done, and what it was going to
        say is not known: the server retains the volume (Ledger._never_ended)."""
        damage = self.scan.damage
        return damage is not None and damage['last'] and self.latest is not None

    @property
    def quiet(self):
        """No job has it."""
        return not self.torn and (self.latest is None or self.latest['state'] == 'CLEAN')

    def same(self):
        """Moved when what is being read is not there any more.  A job that adds
        files does not move it, however often it commits them: what the ledger
        said is still the beginning of the same file, and its sum is what
        tells in the end (committed)."""
        key = ledger_key(self.directory, self.name)
        if key == self.key:
            return
        now = Ledger.of(self.directory, self.name, maybe(ledger_path(self.directory, self.name)))
        if self.latest is None or now.latest is None:
            raise Moved(CHANGED)
        was, new = self.latest['image'], now.latest['image']
        if new != was:
            found = reading.stat(self.image)
            if (not new['name'] == was['name'] == f'{self.name}.aws' or new['size'] < was['size']
                    or found is None or found.st_ino != self.number):
                raise Moved(CHANGED)
            self.grown = True
        self.key = key

    def where(self):
        """GOOD: its image is on the disk; CLOUD; NEW: it has no ledger."""
        why = rejected(self.scan)
        if why is not None and not self.torn:
            raise Bad(f'its ledger is rejected: {why}')
        if self.latest is None:
            if reading.absent(self.image):
                raise self.no_image()
            return NEW
        if reading.absent(self.image):
            if cloudstate.place(self.directory, self.name, self.scan) == cloudstate.CLOUD:
                return CLOUD
            raise self.no_image()
        return GOOD

    def no_image(self):
        return Bad('it has no image' + (', and an order on it is half way'
                   if cloudstate.pending_order(self.directory, self.name) else ''))

    def head(self):
        """(the bytes that are read as they are, those that are not): the
        committed image but its last tape mark, which a job that adds a file
        writes over first (committed_prefix); and what a blank tape has past
        it (per_drive_durability).  Of a volume with no ledger, the file."""
        found = reading.stat(self.image)
        if found is None:
            raise Moved('its image went away')
        size, self.number = found.st_size, found.st_ino
        if self.latest is None:
            return size, 0, b''
        committed = self.latest['image']['size']
        if size < committed:
            raise Bad('its image is shorter than its ledger says')
        rest = b''
        if size == committed + len(aws_format.AWS_SCRATCH_TRAILER):
            rest = bytes(read_part(self.image, committed, size - committed))
            rest = rest if rest == aws_format.AWS_SCRATCH_TRAILER else b''
        last = min(committed, aws_format.HEADER_SIZE)
        return committed - last, last, rest

    def committed(self, digest, last):
        """The last bytes of the committed image, whose others went through
        `digest`: as they are, or as they were before a job began to add."""
        if self.latest is None:
            return last
        whole = [last]
        if len(last) == aws_format.HEADER_SIZE:
            whole.append(aws_format.pack_header(0, aws_format.unpack_header(last)[1],
                                                aws_format.AWS_TM))
        for each in whole:
            found = digest.copy()
            found.update(each)
            if found.hexdigest() == self.latest['image']['sha256']:
                return each
        if self.grown:                  # or it is another file, in a disk that gives no numbers
            raise Moved(CHANGED)
        raise Damaged(NOT_ITS_IMAGE)


def rejected(scan):
    """Why the server does not take this ledger, or None (Ledger._load).  One
    with nothing in it is not one of a tape that was never mounted."""
    if scan.damage is not None:
        return scan.damage['reason']
    empty = scan.file_sha256 is not None and scan.latest is None and scan.torn is None
    return 'Empty ledger' if empty else None


def blank(path, name):
    """Whether this image has the labels of the volume and nothing else: a new
    tape, or what one that goes back to scratch leaves (label_stub)."""
    trailer = len(aws_format.AWS_SCRATCH_TRAILER)
    with reading.open_read(path) as stream:
        return (scratchsync._label_group(stream, name) is not None
                and len(stream.read(trailer + 1)) <= trailer)


def volumes_of(directory, configured):
    """Every volume that the configuration, or the folder, has."""
    names = set(configured)
    for folder, name in ((directory, VOLUME_FILE), (state_dir(directory), LEDGER_FILE)):
        names |= {match.group(1) for match in
                  (name.fullmatch(entry.name) for entry in reading.entries(folder)) if match}
    return sorted(names)


def database_bytes(path):
    """A database of SQLite as it was at one moment, in one file.  Nothing is
    opened nor locked where the server has it: its files are read, and they are
    of one moment when none was written over meanwhile (its -wal only grows
    until it is taken into the database)."""
    wal, journal = Path(f'{path}-wal'), Path(f'{path}-journal')
    for _ in range(ROUNDS * 10):
        busy = not reading.absent(journal)
        data, more = maybe(path), maybe(wal)
        if data is None:
            return None
        if not busy and reading.absent(journal) and maybe(path) == data:
            break
        time.sleep(0.1)
    else:
        raise OSError(f'{path} never stops changing')
    with tempfile.TemporaryDirectory(prefix='etape-backup-', ignore_cleanup_errors=True) as folder:
        copy = Path(folder) / 'one.db'
        copy.write_bytes(data)
        if more:
            Path(f'{copy}-wal').write_bytes(more)
        database = sqlite3.connect(copy)
        try:
            database.execute('PRAGMA journal_mode=DELETE')
            found = database.execute('PRAGMA integrity_check').fetchone()[0]
        except sqlite3.DatabaseError as exc:
            raise Bad(f'{path.name}: {exc}') from None
        finally:
            database.close()
        if found != 'ok':
            raise Bad(f'{path.name}: {found}')
        return copy.read_bytes()


def state_bytes(path):
    """A state file, None: it went away.  Bad when it is not whole, as far as
    that is seen in it."""
    if path.suffix == '.db':
        return database_bytes(path)
    data = maybe(path)
    if data is not None and path.suffix == '.json':
        try:
            json.loads(data)
        except ValueError as exc:
            raise Bad(f'it is not whole: {exc}') from None
    return data


def state_files(directory):
    """(its name from etape-state, its path) of each state file to copy."""
    base = state_dir(directory)
    folders = [base]
    while folders:
        folder = folders.pop()
        for entry in sorted(reading.entries(folder), key=lambda entry: entry.name):
            path = folder / entry.name
            if entry.is_dir(follow_symlinks=False):
                if entry.name not in FOLDERS_NOT_COPIED:
                    folders.append(path)
            elif reading.plain(path) and not NOT_COPIED.fullmatch(entry.name):
                yield path.relative_to(base).as_posix(), path


# -- copy -----------------------------------------------------------------------------------

def text_of(data):
    """A small file of a volume, in the manifest, byte by byte."""
    return None if data is None else data.decode('latin-1')


class Copy:
    def __init__(self, args, out):
        self.args, self.out = args, out
        self.source = source_of(args.config, args.library)
        self.store = Store(args.to)
        self.budget = Budget(args.mb_per_second)
        self.problems, self.count, self.written = [], Counter(), 0
        self.said = time.monotonic()

    def say(self, text):
        print(text, file=self.out, flush=True)

    def problem(self, text):
        self.problems.append(text)
        self.say(f'NOT RIGHT: {text}')

    def run(self):
        for name, folder in self.source.folders.items():
            if nested(Path(os.path.abspath(folder)), self.store.folder):
                raise Refused(f'{self.store.folder} is the folder of the library {name}, or in it: '
                              'a copy goes to another disk')
        self.store.begin()
        with ExitStack() as held:
            try:
                held.enter_context(Turn(self.store.folder / LOCK))
            except TimeoutError:
                raise Refused('another copy is at work in that folder') from None
            return self.copied()

    def copied(self):
        whole, cut = self.store.stamps()
        self.before = whole[-1] if whole else None
        before = self.store.manifest(self.before)['libraries'] if whole else {}
        self.stamp = stamp = self.next_stamp([*whole, *cut])
        self.target = self.store.folder / COPIES / stamp
        began = times.utc_stamp()
        # The configuration is read first: it never names a volume before its
        # image is made, so what it names is in the folders.
        settings = reading.read_bytes(self.source.path)
        names = {name: self.names(name) for name in self.source.folders}
        there = {name: volumes for name, volumes in names.items() if not isinstance(volumes, str)}
        with self.storing():
            for name in there:
                fence.make_dir(self.store.folder / IMAGES / name, exist_ok=True)
        self.room(there)
        found = {name: self.volumes(name, volumes, before.get(name, {}).get('volumes', {}))
                 for name, volumes in names.items()}
        # The state after the tapes: a tape that has data is not one that the
        # state still says is free to be written.
        libraries = {name: dict(folder=str(self.source.folders[name]), volumes=volumes,
                                files=self.state(name, before.get(name, {}).get('files', [])))
                     for name, volumes in found.items()}
        files = self.server_files(settings)
        with self.storing():
            put(self.target / MANIFEST, sealed({
                'format': FORMAT, 'version': VERSION, 'stamp': stamp, 'began': began,
                'ended': times.utc_stamp(), 'configuration': str(self.source.path),
                'libraries': libraries, 'files': files, 'problems': self.problems}))
        return self.end()

    def next_stamp(self, there):
        """The name of this copy, always after the others: the last one is the
        last that was made, whatever the clock said when the others were."""
        last, now = max(there, default=None), int(time.time())
        after = 0 if last is None else int(moment(last)) + 1
        if after > now + ASTRAY:
            self.say(f'NOTE: the copy {last} is later than the clock of this computer: this one is '
                     'named after it (list says when each was made)')
        return times.folder_stamp(max(now, after))

    def end(self):
        total = sum(self.count.values())
        self.say(f'Copy {self.stamp}: {total} volumes, {self.count["written"]} of them written '
                 f'({self.written / 1e9:.2f} GB), {self.count["same"]} as in the copies before'
                 + ''.join(f', {self.count[kind]} {kind}'
                           for kind in (CLOUD, 'kept', MISSING) if self.count[kind]))
        for name in self.source.folders:
            folder = Path(self.source.folders[name]) / 'quarantine'
            with suppress(OSError):
                if kept := len(list(reading.entries(folder))):
                    self.say(f'{name}: its quarantine ({kept} folders) is not in the copy')
        if self.problems:
            self.say(f'{len(self.problems)} things are not right in this copy'
                     + (': nothing is removed' if self.args.keep else ''))
            return 1
        if self.args.keep:
            Retention(self.store, self.args.keep, self.say).run()
        return 0

    # -- the volumes of a library

    def names(self, library):
        """The volumes of a library; or why they are not known."""
        directory = self.source.folders[library]
        configured = next(lib for lib in self.source.config.libraries if lib.name == library)
        try:
            return (fileowner.no_folder(directory)
                    or volumes_of(directory, configured.policy.volumes))
        except OSError as exc:
            return fileowner.why_not(exc)

    def volumes(self, library, names, earlier):
        directory = self.source.folders[library]
        if isinstance(names, str):
            self.problem(f'{library}: {names}')
            self.count['kept'] += len(earlier)
            return {name: self.kept(entry, names) for name, entry in earlier.items()}
        done, left, sure = {}, dict.fromkeys(names), set()
        for number in range(ROUNDS):
            # First those that no job has; the others then, as they are.
            for name in [name for name in left if name not in sure]:
                volume = None
                try:
                    volume = Volume(directory, name)
                    if number == 0 and not volume.quiet:
                        left[name] = 'a job has it'
                        continue
                    done[name] = self.volume(library, volume, earlier.get(name, {}))
                    del left[name]
                except (Moved, Bad, EOFError, OSError, RecoveryRequired) as exc:
                    left[name] = (fileowner.why_not(exc) if isinstance(exc, OSError)
                                  else str(exc))
                    if isinstance(exc, Damaged) and volume.quiet and volume.unchanged():
                        sure.add(name)          # nobody was writing: it is not read again
                self.progress(library, len(done), len(names))
            if left.keys() <= sure:
                break
            time.sleep(PAUSE if number else 0)
        for name, why in left.items():
            entry = earlier.get(name)
            if entry is not None and entry['state'] != MISSING:
                done[name] = self.kept(entry, why)
                self.count['kept'] += 1
                self.problem(f'{library} {name}: {why}; the copy has the one of '
                             f'{done[name]["kept"]["from"]}')
            else:
                done[name] = {'state': MISSING, 'why': why}
                self.count[MISSING] += 1
                self.problem(f'{library} {name}: {why}; no copy has it')
        return done

    @contextmanager
    def storing(self):
        """What fails in the folder of the copies ends the copy: it is of no
        volume."""
        try:
            yield
        except OSError as exc:
            raise Refused(f'{self.store.folder} cannot be written: {fileowner.why_not(exc)}.  What '
                          'was copied stays, and the next copy goes on from it') from None

    def kept(self, entry, why):
        """The volume of the copy before, which may have it of another one."""
        if entry['state'] == MISSING:
            return entry
        return dict(entry, kept={'from': entry.get('kept', {}).get('from', self.before),
                                 'why': why})

    def progress(self, library, done, total):
        if time.monotonic() - self.said >= SAY:
            self.said = time.monotonic()
            self.say(f'{library}: {done} of {total} volumes, {self.written / 1e9:.2f} GB written')

    def room(self, names):
        """Refused before a tape is written when what changed, of all the
        libraries, does not fit."""
        needs = 0
        for library, name in ((library, name) for library in names for name in names[library]):
            directory = self.source.folders[library]
            with suppress(OSError, RecoveryRequired):
                latest = Ledger.scan(directory, name).latest
                if (latest is not None and not reading.absent(Path(directory) / f'{name}.aws')
                        and not self.there(library, name, latest['image'])):
                    needs += latest['image']['size']
        free = shutil.disk_usage(self.store.folder).free
        if needs > free:
            raise Refused(f'{needs / 1e9:.2f} GB changed, and {self.store.folder} has '
                          f'{free / 1e9:.2f} GB free: nothing is copied')

    def there(self, library, name, image):
        """The file of this image, when a copy before wrote it: one is given
        its name when it is whole."""
        path = f'{IMAGES}/{library}/{name}-{image["sha256"]}.aws'
        found = reading.stat(self.store.folder / path)
        return (dict(name=path, sha256=image['sha256'], size=image['size'])
                if found is not None and found.st_size == image['size'] else None)

    def right(self, path, image):
        """Whether that file of the folder of the copies is this image: it is
        read."""
        with suppress(OSError):
            return (whole(path, paid(self.budget, image['size']))
                    == (image['sha256'], image['size']))
        return False

    def volume(self, library, volume, earlier):
        where = volume.where()
        if (where == NEW and earlier.get('ledger') is not None
                and not blank(volume.image, volume.name)):
            raise Bad('its ledger is not there, and the copy before has it')
        entry = {'state': where if where in (NEW, CLOUD) else volume.latest['state'],
                 'time': times.utc_stamp(), 'ledger': text_of(volume.ledger),
                 'writing': text_of(volume.writing), 'cloud': text_of(volume.cloud),
                 'image': None if volume.latest is None else {
                     key: volume.latest['image'][key] for key in ('sha256', 'size', 'records')}}
        if where == CLOUD:
            self.count[CLOUD] += 1
            return entry
        first, last, rest = volume.head()
        known = self.there(library, volume.name, entry['image']) if where == GOOD else None
        if known is not None and not rest and (
                not self.args.check or self.right(self.store.folder / known['name'], known)):
            self.count['same'] += 1
            return dict(entry, file=known)
        return dict(entry, file=self.image(library, volume, first, last, rest))

    def image(self, library, volume, first, last, rest):
        folder = self.store.folder / IMAGES / library
        temporary = fence.temporary_name(folder / f'{volume.name}.aws')
        digest, done = hashlib.sha256(), False
        try:
            with self.storing():
                stream = fence.open_write(temporary, 'xb', own_name=True)
            with stream:
                for at in range(0, first, PART):
                    data = read_part(volume.image, at, min(PART, first - at), volume.same)
                    volume.same()
                    digest.update(data)
                    self.write(stream, data)
                    self.budget.take(len(data), lambda: False)
                end = volume.committed(digest, bytes(read_part(volume.image, first, last))) + rest
                volume.same()
                digest.update(end)
                self.write(stream, end)
                with self.storing():
                    stream.fsync()
            if volume.latest is None and volume.head() != (first, last, rest):
                raise Moved(CHANGED)
            found = {'sha256': digest.hexdigest(), 'size': first + len(end)}
            name = f'{volume.name}-{found["sha256"]}.aws'
            with self.storing():
                if not durability.confirm_written(temporary, found, self.store.folder):
                    raise OSError(f'{temporary} is not what was written in it')
                if not self.right(folder / name, found):
                    if reading.present(folder / name):
                        self.say(f'{library} {volume.name}: its image was damaged in {folder}: '
                                 'it is written again')
                    durability.replace_file(temporary, folder / name)
                    durability.sync_directory(folder)
                    done = True
            self.count['written' if done else 'same'] += 1
            self.written += found['size'] if done else 0
        finally:
            if not done:
                with suppress(OSError):
                    fence.remove(temporary, missing_ok=True)
        return dict(found, name=f'{IMAGES}/{library}/{name}')

    def write(self, stream, data):
        with self.storing():
            if stream.write(data) != len(data):
                raise OSError('Short write')

    # -- what is not a tape

    def file(self, name, data, **more):
        with self.storing():
            put(self.target / name, data)
        return dict(more, name=f'{COPIES}/{self.stamp}/{name}', size=len(data),
                    sha256=hashlib.sha256(data).hexdigest())

    def state(self, library, before):
        """The state files; one of the copy before when it cannot be read."""
        directory, files = self.source.folders[library], []
        left = {each['path']: each for each in before}
        try:
            if fileowner.no_folder(directory) is None:      # it was said with its volumes
                for name, path in state_files(directory):
                    old = left.pop(name, None)
                    try:
                        data = state_bytes(path)
                    except (Bad, OSError) as exc:
                        why = fileowner.why_not(exc) if isinstance(exc, OSError) else str(exc)
                        self.problem(f'{library}: {name}: {why}'
                                     + ('' if old is None else f'; the copy has the one of '
                                        f'{old.get("from", self.before)}'))
                        files += self.state_before(library, [old] if old else [])
                        continue
                    if data is not None:                    # it went away since
                        files.append(self.file(f'libraries/{library}/{name}', data, path=name))
                return files
        except OSError as exc:
            self.problem(f'{library}: its state: {fileowner.why_not(exc)}')
        return files + self.state_before(library, left.values())

    def state_before(self, library, before):
        """Those state files of the copy before, written in this one: that one
        may be removed."""
        files = []
        for each in before:
            try:
                data = self.store.bytes_of(each)
            except Bad as exc:
                self.problem(f'{library}: {each["path"]}, of the copy before: {exc}')
                continue
            files.append(self.file(f'libraries/{library}/{each["path"]}', data, path=each['path'],
                                   **{'from': each.get('from', self.before)}))
        return files

    def server_files(self, settings):
        files = [self.file(f'server/0-{self.source.path.name}', settings, role='configuration',
                           path=str(self.source.path))]
        wanted = [*named_files(self.source.data, self.source.path.parent),
                  *(('also', Path(os.path.abspath(path))) for path in self.args.also)]
        for number, (role, path) in enumerate(wanted, 1):
            try:
                data = reading.read_bytes(path)
            except OSError as exc:
                self.problem(f'{role}: {path}: {fileowner.why_not(exc)}')
                continue
            files.append(self.file(f'server/{number}-{path.name}', data, role=role, path=str(path)))
        return files


class Retention:
    """The copies before the last `keep`, and the images that no copy that is
    left names.  Only files of the form that this tool gives are looked at, and
    nothing goes when a copy that stays cannot be read (its images are not
    known), nor while somebody reads one that would go."""

    def __init__(self, store, keep, say):
        self.store, self.keep, self.say = store, keep, say

    def run(self):
        with ExitStack() as held:
            try:
                for name in READING:
                    held.enter_context(Now(self.store.folder / name))
            except TimeoutError:
                self.say('A copy is being read (verify, restore): nothing is removed this time')
                return
            self.remove()

    def remove(self):
        whole, cut = self.store.stamps()
        stay = whole[-self.keep:]
        named = {entry['file']['name'] for stamp in stay
                 for library in self.store.manifest(stamp)['libraries'].values()
                 for entry in library['volumes'].values() if entry.get('file')}
        gone = [*whole[:-self.keep], *(stamp for stamp in cut if stamp < stay[-1])]
        for stamp in gone:
            # Without its manifest first, so that one half removed is no copy.
            fence.remove(self.store.folder / COPIES / stamp / MANIFEST, missing_ok=True)
            shutil.rmtree(self.store.folder / COPIES / stamp)
        count = size = 0
        for library in list(reading.entries(self.store.folder / IMAGES)):
            folder = self.store.folder / IMAGES / library.name
            left = {path.name for path in fence.temporaries(folder)}
            for entry in list(reading.entries(folder)):
                if (entry.name in left or IMAGE_FILE.fullmatch(entry.name)
                        and f'{IMAGES}/{library.name}/{entry.name}' not in named):
                    size += entry.stat().st_size
                    count += 1
                    fence.remove(folder / entry.name)
        self.say(f'Removed: {len(gone)} copies, and {count} images that only they had '
                 f'({size / 1e9:.2f} GB).  {len(stay)} copies stay')


def copy(args, out):
    return Copy(args, out).run()


def listed(args, out):
    store = Store(args.folder)
    store.known()
    whole, cut = store.stamps()
    for stamp in whole:
        try:
            found = store.manifest(stamp)
        except Refused as exc:
            print(f'{stamp}  {exc}', file=out)
            continue
        volumes = [entry for library in found['libraries'].values()
                   for entry in library['volumes'].values()]
        size = sum(entry['file']['size'] for entry in volumes if entry.get('file'))
        made = times.epoch(found['began'])
        print(f'{stamp}  {len(volumes)} volumes  {size / 1e9:.2f} GB'
              + (f'  {len(found["problems"])} NOT RIGHT' if found['problems'] else '')
              + (f'  made {found["began"]}' if abs(made - moment(stamp)) > ASTRAY else ''),
              file=out)
    for stamp in cut:
        print(f'{stamp}  was cut: it is not a copy', file=out)
    return 0


# -- verify ---------------------------------------------------------------------------------

class Report:
    def __init__(self, out):
        self.out, self.count, self.wrong = out, Counter(), 0

    def add(self, library, volume, verdict, why=''):
        self.count[verdict] += 1
        if verdict in (DAMAGED, MISSING):
            self.wrong += 1
        if verdict not in (GOOD, NEW, CLOUD) or why:
            print(f'{library} {volume}: {verdict.upper()}' + (f': {why}' if why else ''),
                  file=self.out, flush=True)

    def other(self, text):
        self.wrong += 1
        print(f'NOT RIGHT: {text}', file=self.out, flush=True)

    def end(self, what):
        print(f'{what}: ' + (', '.join(f'{self.count[kind]} {kind}' for kind in
                                       (GOOD, NEW, CLOUD, RETAINED, DAMAGED, MISSING)
                                       if self.count[kind]) or 'no volumes'), file=self.out)
        if self.count[RETAINED]:
            print('A job was writing on the retained ones: the server starts with them RETAINED, '
                  'and the operator gives them back at their last commit', file=self.out)
        return 1 if self.wrong else 0


def paid(budget, size, part=PART):
    """The abort() of a reader that only has to go at a rate: it asks once for
    each `part` of the `size` bytes that it reads."""
    left = size

    def pay():
        nonlocal left
        now = min(part, left)
        left -= now
        budget.take(now, lambda: False)
        return False
    return pay if budget.rate else None


def verify(args, out):
    if Path(args.what).is_dir():
        if args.library:
            raise Usage('--library is for the configuration of a server, not for a copy')
        return verify_copy(args, out)
    if args.copy:
        raise Usage('--copy is for a folder of copies')
    return verify_server(args, out)


def verify_copy(args, out):
    store = Store(args.what)
    store.known()
    with store.being_read():
        stamp = store.chosen(args.copy)
        found, report, budget = store.manifest(stamp), Report(out), Budget(args.mb_per_second)
        for text in found['problems']:
            report.other(f'when it was made: {text}')
        for library, had in found['libraries'].items():
            for name, entry in had['volumes'].items():
                report.add(library, name, *verify_entry(store, name, entry, budget))
            for each in had['files']:
                verify_file(store, each, report)
        for each in found['files']:
            verify_file(store, each, report)
    status = report.end(f'Copy {stamp}')
    if report.count[DAMAGED] or report.count[MISSING]:
        print('copy --check writes again the images that were damaged here, from the tapes that '
              'did not change since', file=out)
    return status


def verify_entry(store, name, entry, budget):
    """(verdict, why) of a volume of a copy."""
    if entry['state'] == MISSING:
        return MISSING, entry['why']
    old = f'of {entry["kept"]["from"]}' if entry.get('kept') else ''
    if entry['state'] == CLOUD:
        return CLOUD, old
    path = store.folder / entry['file']['name']
    try:
        ledger = Ledger.of(store.folder, name, None if entry['ledger'] is None
                           else entry['ledger'].encode('latin-1'))
        found = whole(path, paid(budget, entry['file']['size']))
        if found != (entry['file']['sha256'], entry['file']['size']):
            return DAMAGED, 'its image is not the one that was copied'
        if ledger.latest is None:
            return NEW, old if blank(path, name) else NO_LEDGER
        image = {key: ledger.latest['image'][key] for key in ('sha256', 'size', 'records')}
        if image != entry['image'] or ledger.damage is not None and not ledger.damage['last']:
            return DAMAGED, 'its ledger is not the one that was copied'
        if found[0] != image['sha256']:         # a blank tape, with a byte past its last mark
            read = durability._compute_evidence(path, f'{name}.aws')
            if any(read[key] != image[key] for key in image):
                return DAMAGED, NOT_ITS_IMAGE
    except FileNotFoundError:
        return MISSING, f'{entry["file"]["name"]} is not there'
    except OSError as exc:
        store.known()                   # it answers: it is only this file
        return DAMAGED, fileowner.why_not(exc)
    except RecoveryRequired as exc:
        return DAMAGED, str(exc)
    return (GOOD if ledger.damage is None and ledger.latest['state'] in ('CLEAN', 'MOUNTED')
            else RETAINED), old


def whole(path, abort=None):
    """(SHA-256, size) of a file."""
    digest, size = hashlib.sha256(), 0
    with reading.open_read(path, buffering=0) as stream:
        while data := stream.read(PART):
            if abort is not None:
                abort()
            digest.update(data)
            size += len(data)
    return digest.hexdigest(), size


def verify_file(store, each, report):
    path = store.folder / each['name']
    try:
        right = whole(path) == (each['sha256'], each['size'])
    except OSError as exc:
        report.other(f'{each["name"]}: {fileowner.why_not(exc)}')
        return
    if not right:
        report.other(f'{each["name"]} is not what was copied')


def in_use(directory):
    try:
        return folder_lock_held(directory)
    except OSError as exc:
        if exc.errno == errno.EROFS or getattr(exc, 'winerror', None) == WRITE_PROTECTED:
            return False                        # a snapshot: nobody writes in it
        raise


def stopped(library, directory):
    """Refused while a server works in this folder: the tapes that jobs write
    would be told as damaged.  One of high availability has not the lock of the
    folder: its lease says that it lives (some seconds, when it is there)."""
    do = 'stop it, or verify a copy or a snapshot'
    if in_use(directory):
        raise Refused(f'a server has {directory}: {do}')
    try:
        check_unleased([SimpleNamespace(name=library, tape_directory=Path(directory))],
                       emit=lambda event: None)
    except LeaseHeld as exc:
        raise Refused(f'a node has {directory}, epoch {exc.epoch}, node {exc.node}: {do}') from None


def verify_server(args, out):
    source, report = source_of(args.what, args.library), Report(out)
    budget, away = Budget(args.mb_per_second), {}
    for library, directory in source.folders.items():
        away[library] = fileowner.no_folder(directory)
        if away[library] is None:
            stopped(library, directory)
    for library, directory in source.folders.items():
        if away[library] is not None:
            report.other(f'{library}: {away[library]}')
            continue
        configured = next(lib for lib in source.config.libraries if lib.name == library)
        for name in volumes_of(directory, configured.policy.volumes):
            before = quiet_key(directory, name)
            verdict = verify_volume(directory, name, budget)
            if verdict[0] in (DAMAGED, MISSING) and quiet_key(directory, name) != before:
                raise Refused(f'{library} {name} changed while it was read: a server works in '
                              f'{directory}.  Stop it, or verify a copy or a snapshot')
            report.add(library, name, *verdict)
        for name, path in state_files(directory):
            try:
                state_bytes(path)
            except (Bad, OSError) as exc:
                report.other(f'{library}: {name}: {exc}')
    return report.end(str(source.path))


def quiet_key(directory, name):
    """ledger_key(); None too when it cannot be known (its verdict says why)."""
    with suppress(OSError):
        return ledger_key(directory, name)


def verify_volume(directory, name, budget):
    """(verdict, why) of a volume of a server that is stopped."""
    def read(path):
        found = reading.stat(path)
        return durability._compute_evidence(
            path, path.name, paid(budget, 0 if found is None else found.st_size))
    try:
        if cloudstate.pending_order(directory, name):
            return RETAINED, 'an order on it is half way: the start of the server ends it'
        volume = Volume(directory, name)
        latest, where = volume.latest, volume.where()
        if where == NEW:
            read(volume.image)
            return NEW, '' if blank(volume.image, name) else NO_LEDGER
        if where != GOOD:
            return where, ''
        if volume.image.name != f'{name}.aws':          # committed, and not named yet
            return (GOOD, '') if read(volume.image) == latest['image'] else (DAMAGED, NOT_ITS_IMAGE)
        found = durability.committed_prefix(
            directory, name, dict(latest['image'], name=volume.image.name),
            paid(budget, latest['image']['size'], MIB))
    except Bad as exc:
        return (MISSING if reading.absent(Path(directory) / f'{name}.aws') else DAMAGED), str(exc)
    except FileNotFoundError:
        return MISSING, 'its image is not there'
    except (Moved, OSError, RecoveryRequired) as exc:
        return DAMAGED, fileowner.why_not(exc)
    if found['prefix'] != 'ok':
        return DAMAGED, NOT_ITS_IMAGE
    if volume.torn:
        return RETAINED, 'the last line of its ledger is half done'
    if latest['state'] in ('DIRTY', 'RECOVERY'):
        return RETAINED, f'{found["tail_bytes"]} bytes past its last commit'
    if found['tail_bytes']:
        return DAMAGED, f'{found["tail_bytes"]} bytes more than its ledger says'
    return GOOD, ''


# -- restore --------------------------------------------------------------------------------

class Restore:
    def __init__(self, args, store, out):
        self.args, self.store, self.out = args, store, out
        self.stamp = self.store.chosen(args.copy)
        self.found = self.store.manifest(self.stamp)
        self.target = Path(os.path.abspath(args.into))
        self.budget = Budget(args.mb_per_second)
        self.wrong, self.others = 0, None

    def say(self, text):
        print(text, file=self.out, flush=True)

    def problem(self, text):
        self.wrong += 1
        self.say(f'NOT RIGHT: {text}')

    def another(self, library, volume, each):
        """Where there is another image of this tape: many copies have the same
        file of one that did not change."""
        if self.others is None:
            self.others = {}
            for stamp in self.store.stamps()[0]:
                with suppress(Refused):
                    for name, had in self.store.manifest(stamp)['libraries'].items():
                        for each_volume, entry in had['volumes'].items():
                            if entry.get('file'):
                                self.others.setdefault((name, each_volume), {})[
                                    entry['file']['name']] = stamp      # the last that has it
        last = max((stamp for name, stamp in self.others.get((library, volume), {}).items()
                    if name != each['name']), default=None)
        return (f'the copy {last} has another image of it (--copy)' if last else
                'no other copy has another image of it')

    def folders(self, settings):
        """{library: its folder}, where the restored configuration says."""
        folders = {}
        for name in self.args.library:
            if name not in self.found['libraries']:
                raise Usage(f'--library {name}: the copy has '
                            + ', '.join(self.found['libraries']))
        for entry in settings['libraries']:
            name, text = entry['name'], entry['tape_directory']
            if name in self.args.library:
                folders[name] = Path(os.path.abspath(self.args.library[name]))
                entry['tape_directory'] = str(folders[name])
            elif Path(text).is_absolute():
                folders[name] = Path(text)
            else:
                folders[name] = Path(os.path.abspath(self.target / text))
                if (not folders[name].is_relative_to(self.target) or PurePosixPath(text).root
                        or PureWindowsPath(text).drive):
                    raise Refused(f'the folder of {name} ({text}) is not one inside {self.target}: '
                                  f'say where it goes with --library {name}=FOLDER')
        every = list(folders.items())
        for at, (name, folder) in enumerate(every):
            if nested(folder, self.store.folder):
                raise Refused(f'{folder} is in the folder of the copies')
            for other, there in every[:at]:
                if nested(folder, there):
                    raise Refused(f'{name} and {other} have one folder: {folder}')
        return folders

    @staticmethod
    def nearest(folder):
        """The folder, or the first above it that is there."""
        for each in (folder, *folder.parents):
            try:
                os.lstat(each)
                return each
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise Refused(f'{each}: {fileowner.why_not(exc)}') from None
        raise Refused(f'{folder} cannot be reached')

    def empty(self, folder):
        """Refused unless it is not there, or is a folder with nothing."""
        there = self.nearest(folder)
        if not there.is_dir():
            raise Refused(f'{there} is not a folder')
        if there == folder and os.listdir(folder):
            raise Refused(f'{folder} is not empty: a restore never writes over anything')

    def room(self, folders):
        """Refused when what goes to a disk, of all the libraries, does not fit."""
        disks = {}
        for name, folder in folders.items():
            there = self.nearest(folder)
            usage = shutil.disk_usage(there)
            # Its size too: a folder of a network may have a number that says nothing.
            disk = disks.setdefault((os.stat(there).st_dev, usage.total),
                                    [there, usage.free, 0, []])
            disk[2] += sum(entry['file']['size'] for entry in
                           self.found['libraries'][name]['volumes'].values() if entry.get('file'))
            disk[3].append(name)
        for there, free, needs, names in disks.values():
            if needs > free:
                raise Refused(f'{", ".join(names)}: {needs / 1e9:.2f} GB, and the disk of {there} '
                              f'has {free / 1e9:.2f} GB free')

    def run(self):
        settings, *others = self.found['files']
        try:
            raw = self.store.bytes_of(settings)
        except Bad as exc:
            raise Refused(f'the configuration of the copy: {exc}') from None
        data = json.loads(raw.decode('utf-8-sig'))
        folders = self.folders(data)
        for folder in (self.target, *folders.values()):
            self.empty(folder)
        self.room(folders)
        for text in self.found['problems']:
            self.problem(f'when the copy was made: {text}')
        # Of whom it will be, by root: of the owner of the folder, or of the one
        # that a library has of its own.
        owner = fileowner.tool_owner(self.nearest(self.target))
        owners = {folder: owner or fileowner.tool_owner(self.nearest(folder))
                  for folder in folders.values()}
        if fileowner.as_root() and None in (owner, *owners.values()):
            self.say(f"NOTE: {self.nearest(self.target)} is root's, and so will be all that is "
                     'restored.\n  If the server runs as another user, stop this, make the folder, '
                     'give it to that user (chown)\n  and restore in it: a chown afterwards makes '
                     'the first start of the server read every tape')
        for folder in (self.target, *folders.values()):
            fence.make_dir(folder, parents=True, exist_ok=True)
        try:
            for name, folder in folders.items():
                self.library(name, folder, owners[folder])
            told = self.server_files(others, data)
        finally:
            fileowner.give_back(owner, [self.target])
            for folder, whose in owners.items():
                fileowner.give_back(whose, [folder])
        # The configuration last: no server starts without it.
        if self.args.library:
            raw = (json.dumps(data, indent=2) + '\n').encode('utf-8')
        path = self.target / PureWindowsPath(settings['path']).name
        put(path, raw)
        fileowner.give_back(owner, [path])
        self.next_steps(path, data, told, owner)
        return 1 if self.wrong else 0

    def library(self, name, folder, owner):
        had = self.found['libraries'][name]
        if storage.describe(folder.resolve()).kind != storage.LOCAL:
            durability.set_network_folder(folder)
        fence.make_dir(state_dir(folder), exist_ok=True)
        images, count, size = {}, 0, 0
        for volume, entry in had['volumes'].items():
            if entry['state'] == MISSING:
                continue                                # said with the copy's problems
            try:
                if entry.get('file'):
                    self.image(folder / f'{volume}.aws', entry['file'])
                    size += entry['file']['size']
                    if entry['image']:
                        images[volume] = dict(entry['image'], name=f'{volume}.aws')
            except Bad as exc:
                self.problem(f'{name} {volume}: {exc}: it is not restored; '
                             + self.another(name, volume, entry['file']))
                continue
            for key, path in (('writing', writepoint.path(folder, volume)),
                              ('cloud', cloudstate.path(folder, volume)),
                              ('ledger', ledger_path(folder, volume))):
                if entry[key] is not None:
                    put(path, entry[key].encode('latin-1'))
            count += 1
        for each in had['files']:
            try:
                put(state_dir(folder) / each['path'], self.store.bytes_of(each))
            except Bad as exc:
                self.problem(f'{name}: {exc}')
        # Each image was compared as it was written: with that said, the
        # first start does not read them all again.
        fileowner.give_back(owner, [folder])
        for volume, image in images.items():
            durability.record_evidence(folder / f'{volume}.aws', image)
        evidence.save(folder)
        self.say(f'{name}: {count} volumes ({size / 1e9:.2f} GB) in {folder}')

    def image(self, path, each):
        """One that cannot be read in the copy is only its own: the others are
        restored.  What fails where it is written ends the restore."""
        digest, size, name = hashlib.sha256(), 0, each['name']

        def read(call, *args, **more):
            try:
                return call(*args, **more)
            except FileNotFoundError:
                raise Bad(f'{name} is not in the copy') from None
            except OSError as exc:
                self.store.known()              # it answers: it is only this file
                raise Bad(f'{name} cannot be read: {fileowner.why_not(exc)}') from None
        with read(reading.open_read, self.store.folder / name, buffering=0) as stream:
            try:
                with fence.open_write(path, 'xb') as target:
                    while data := read(stream.read, PART):
                        digest.update(data)
                        size += len(data)
                        if target.write(data) != len(data):
                            raise OSError('Short write')
                        self.budget.take(len(data), lambda: False)
                    target.fsync()
                durability.sync_directory(path.parent)
                if ((digest.hexdigest(), size) != (each['sha256'], each['size'])
                        or not durability.confirm_written(path, each, path.parent)):
                    raise Bad(f'{name} is damaged in the copy')
            except Bad:
                fence.remove(path)
                raise

    def server_files(self, others, settings):
        """The other files of the server: where the restored configuration looks
        for them when that is inside the folder, else in other-files, which is
        what this tells."""
        inside = {role: path for role, path in named_files(settings, self.target)
                  if path.is_relative_to(self.target)}
        told = []
        for number, each in enumerate(others, 1):
            try:
                data = self.store.bytes_of(each)
            except Bad as exc:
                self.problem(f'{each["role"]}: {exc}')
                continue
            path = inside.get(each['role'])
            if path is None:
                name = f'other-files/{number}-{PureWindowsPath(each["path"]).name}'
                path = self.target / name
                told.append(f'{name} is {each["path"]} ({each["role"]})')
            put(path, data)
        return told

    def next_steps(self, path, data, told, owner):
        self.say(f'Copy {self.stamp} is restored: {path}')
        for text in told:
            self.say(f'  {text}: put it there')
        if os.name == 'nt' or fileowner.as_root() and owner is None:
            whose = 'give the folders to the account of the server, and only to it'
        else:
            user = os.geteuid() if owner is None else owner[0]
            whose = (f'the folders are of the user {user}, who has to be the one of the server: '
                     'a chown makes its first start read every tape')
        steps = [whose, 'if this is a trial, or the old server may still run: other ports'
                 + (', another "prefix" in "cloud"' if 'cloud' in data else '')
                 + (', and no "alerts"' if 'alerts' in data else '') + ' before it starts']
        if 'ha' in data:
            steps.append('"ha": start one node, and the other when that one serves')
        steps += [f'python tools/etape_backup.py verify {path}, if you want every tape read again: '
                  'each was compared as it was written',
                  'start the server, wait for tools/etape_health.py --ready, and ACTIVATE',
                  f'what z/OS and RMM did after {self.found["began"]}, or after the snapshot that '
                  'was copied, is not in these tapes: the installation guide, section 8, says '
                  'what to look at']
        for number, text in enumerate(steps, 1):
            self.say(f'  {number}. {text}')


def restore(args, out):
    store = Store(args.folder)
    store.known()
    with store.being_read():
        return Restore(args, store, out).run()


# -- the orders -----------------------------------------------------------------------------

COMMANDS = {'copy': copy, 'list': listed, 'verify': verify, 'restore': restore}


def library_option(text):
    name, mark, folder = text.partition('=')
    if not mark or not name or not folder:
        raise argparse.ArgumentTypeError('NAME=FOLDER')
    return name.upper(), Path(folder)


def parse(argv=None):
    parser = argparse.ArgumentParser(prog='etape_backup.py', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    one = commands.add_parser('copy', help='a copy of what changed')
    one.add_argument('--config', default=os.environ.get('ETAPE_CONFIG') or None,
                     help="the server's configuration (default: ETAPE_CONFIG)")
    one.add_argument('--to', required=True, type=Path, metavar='FOLDER',
                     help='the folder of the copies, in another disk')
    one.add_argument('--keep', type=int, metavar='N',
                     help='remove the copies before the last N, and what only they had')
    one.add_argument('--check', action='store_true',
                     help='read too what the copies have of the tapes that did not change, and '
                     'write again what was damaged there')
    one.add_argument('--also', action='append', default=[], type=Path, metavar='FILE',
                     help='one more file to copy')
    two = commands.add_parser('list', help='the copies of a folder')
    two.add_argument('folder', type=Path)
    three = commands.add_parser('verify', help='every tape of a copy, or of a stopped server')
    three.add_argument('what', type=Path, metavar='FOLDER|CONFIG',
                       help='a folder of copies, or the configuration of a server')
    four = commands.add_parser('restore', help='a copy in an empty folder')
    four.add_argument('folder', type=Path, help='the folder of the copies')
    four.add_argument('into', type=Path, metavar='TARGET', help='an empty folder, or a new one')
    for command in (three, four):
        command.add_argument('--copy', metavar='STAMP', help='that copy (default: the last)')
    for command in (one, three, four):
        command.add_argument('--library', action='append', default=[], type=library_option,
                             metavar='NAME=FOLDER', help='the folder of this library')
        command.add_argument('--mb-per-second', type=float, metavar='N',
                             default=RATE if command is one else 0,
                             help='the most that is read' + (f' (default {RATE}; 0: no limit)'
                                                             if command is one else ''))
    args = parser.parse_args(argv)
    if getattr(args, 'keep', None) is not None and args.keep < 1:
        parser.error('--keep is 1 or more')
    if not 0 <= getattr(args, 'mb_per_second', 0) < 1e6:
        parser.error('--mb-per-second is 0 or more')
    args.library = dict(getattr(args, 'library', ()))
    return args


def main(argv=None, out=None, err=None):
    out, err = out or sys.stdout, err or sys.stderr
    args = parse(argv)                      # usage errors exit 2 (argparse)
    # What it writes has the passwords of the server: of this user only.
    before = os.umask(0o077) if os.name != 'nt' else None
    try:
        return COMMANDS[args.command](args, out)
    except Usage as exc:
        print(f'etape_backup: {exc}', file=err)
        return 2
    except Refused as exc:
        print(f'etape_backup: {exc}', file=err)
    except OSError as exc:
        print(f'etape_backup: {fileowner.why_not(exc)}'
              + (f': {exc.filename}' if exc.filename else ''), file=err)
    except KeyboardInterrupt:
        print('etape_backup: stopped', file=err)
    finally:
        if before is not None:
            os.umask(before)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
