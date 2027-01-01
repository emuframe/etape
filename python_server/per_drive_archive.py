"""The old months of the journals, compressed and sealed (design 189).

The audit and the changes journal grow for ever, and how long they are kept is
of each site to decide: nothing here runs by itself (tools/etape_journals.py).
A month that is archived leaves, beside its file,

  etape-audit-202501.jsonl.gz     the same bytes, in gzip members of 1 MB:
                                  any program that knows gzip gives the file
                                  back, and a page of a search opens only the
                                  members that it needs
  etape-audit-202501.jsonl.seal   what it had: its size and SHA-256, the number
                                  and the time of its first record and of its
                                  last, the digest of this and of the one
                                  before the first, and where each member begins

With the seal the chain of the audit is still proved from its first line.  A
site that takes a .gz somewhere else, or may keep it no longer, leaves the
seal: the months after it are proved from the number and the digest that it
says, and who searches is told which months are not here.

The order: the .gz, whole and on disk, by one rename; it is read again and
compared with the file; the seal, by one rename too; and only then, and only
if it was asked for (remove), the file goes.  Until it does it is the one that
is read, so a cut anywhere leaves a journal that is whole, and the same order
again goes on: what is not proved is made again.  The last file of a journal is
never archived: the server goes on from its last line.

An archive that is good is the word of what its file had: it is made again only
from a file that still begins so (one that grew).  A file that has less, or
something else, was damaged after it was archived: it is refused, and neither of
them is touched.
"""
from bisect import bisect_right
from collections import namedtuple
from contextlib import contextmanager
import gzip
import hashlib
import json
import os
import time
import zlib

import per_drive_fence as fence
import per_drive_journals as journals
from per_drive_durability import canonical, remove_file, replace_file, sync_directory
from per_drive_fileowner import give_back
from per_drive_ownership import Turn
from per_drive_journals import Damaged
import per_drive_reading as reading
from per_drive_times import utc_stamp

GZ, SEAL = '.gz', '.seal'
FORMAT = 1
PART = 1 << 20                              # bytes of the file in each member
LEVEL = 6
GZIP = 31                                   # zlib's wbits of a gzip member
TURN = 'etape-archive.lock'
SEAL_KEYS = {'format', 'journal', 'file', 'size', 'sha256', 'lines', 'first', 'last', 'ordered',
             'parts', 'gz_size', 'gz_sha256', 'archived', 'by'}
FIRST = '0' * 64, 1                         # the digest before the first record of all, and its n
KEPT = 600.0                                # seconds: _damaged

# What became of one file: outcome, archived, there (it was already) or
# refused, and why; removed: its file went; size, gz_size: bytes.
Done = namedtuple('Done', 'name outcome why size gz_size removed')


class Closed(Damaged):
    """It cannot be known what an archived month has: this user may not open
    it, or it is not there any more."""


class Written(journals.Plain):
    """A month as it was written; or, when it was archived and its file removed
    since the folder was listed, its archive."""

    def __init__(self, path, key, kind):
        super().__init__(path, key)
        self.kind = kind

    @contextmanager
    def window(self):
        try:
            stream = reading.open_read(self.path, buffering=0)
        except FileNotFoundError:
            if not sealed(self.path.parent, self.path.name):
                raise
            seal = read_seal(self.path, self.kind)
            with Archived(self.path, self.key, seal).window() as window:
                yield window
            return
        with stream:
            yield journals.Window(stream)


class Archived:
    """A month of which only the .gz and the seal are here."""

    def __init__(self, path, key, seal):
        self.path, self.key, self.seal, self.ordered = path, key, seal, seal['ordered']

    @contextmanager
    def window(self):
        gz = _gz(self.path)
        try:
            stream = reading.open_read(gz, buffering=0)
        except (FileNotFoundError, PermissionError) as exc:
            raise Closed(f'{gz.name} cannot be opened ({exc.strerror or exc})') from exc
        with stream:
            try:
                yield ArchivedWindow(stream, self.seal, gz.name)
            except Damaged:
                _damaged[str(gz)] = _mark(gz), time.monotonic() + KEPT
                raise


class Away:
    """A month of which only the seal is here."""
    window = None

    def __init__(self, path, key, seal):
        self.path, self.key, self.seal = path, key, seal


class ArchivedWindow:
    """An archived file as journals.Window gives a plain one."""
    KEPT = 2                                # members in memory

    def __init__(self, stream, seal, name):
        self.stream, self.size, self.name = stream, seal['size'], name
        self.begins = [begin for begin, _ in seal['parts']]
        self.places = [at for _, at in seal['parts']] + [seal['gz_size']]
        self._members = {}

    def _member(self, index):
        if index not in self._members:
            raw = journals.read_at(self.stream, self.places[index], self.places[index + 1])
            opened = zlib.decompressobj(GZIP)
            try:
                data = opened.decompress(raw)
            except zlib.error as exc:
                raise Damaged(f'{self.name} is damaged: {exc}') from exc
            end = self.begins[index + 1] if index + 1 < len(self.begins) else self.size
            if not opened.eof or len(data) != end - self.begins[index]:
                raise Damaged(f'{self.name} is damaged')
            while len(self._members) >= self.KEPT:
                del self._members[next(iter(self._members))]
            self._members[index] = data
        return self._members[index]

    def read(self, begin, end):
        end, parts = min(end, self.size), []
        while begin < end:
            index = bisect_right(self.begins, begin) - 1
            data, first = self._member(index), self.begins[index]
            parts.append(data[begin - first:end - first])
            begin = first + len(data)
        return parts[0] if len(parts) == 1 else b''.join(parts)


# A .gz that was found damaged, for KEPT seconds: who asks again is told at once
# that its month is not here, before a file of what there is begins.
_damaged = {}                               # {its name: (what it was, until when)}


def _mark(path):
    found = reading.stat(path)
    return found and (found.st_size, found.st_mtime_ns, found.st_ctime_ns)


def _found_damaged(gz):
    mark, until = _damaged.get(str(gz), (None, 0.0))
    return mark is not None and time.monotonic() < until and mark == _mark(gz)


def _gz(path):
    return path.with_name(path.name + GZ)


def _seal(path):
    return path.with_name(path.name + SEAL)


def read_seal(path, kind):
    """What the seal of this file says; Damaged when it is not one."""
    path = _seal(path)
    try:
        envelope = json.loads(reading.read_bytes(path))
        seal, digest = envelope['record'], envelope['sha256']
        good = hashlib.sha256(canonical(seal)).hexdigest() == digest
    except PermissionError as exc:
        raise Closed(f'{path.name} cannot be opened ({exc.strerror or exc})') from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise Damaged(f'{path.name} is not a seal ({exc})') from exc
    if not good or set(seal) != SEAL_KEYS or seal['format'] != FORMAT \
            or f'{seal["file"]}{SEAL}' != path.name or seal['journal'] != kind.name:
        raise Damaged(f'{path.name} is not the seal of this file, or it was changed')
    return seal


def sealed(folder, name):
    """Whether this month of a journal has been archived: nobody writes in it
    again."""
    return reading.present(_seal(folder / name))


def sources(folder, kind, strict=False):
    """The files of a journal, the oldest first (journals.search): each as it
    was written while that file is here.  One whose seal is not good, or cannot
    be read, is away, or, strict, Damaged: the others are as good."""
    names = {entry.name for entry in reading.entries(folder)}
    found = {}
    for name in names:
        file = name.removesuffix(SEAL).removesuffix(GZ)
        key = journals.key_of(kind, file)
        if key is None or key in found:
            continue
        if file in names:
            found[key] = Written(folder / file, key, kind)
            continue
        try:
            if file + SEAL not in names:
                raise Damaged(f'{file + GZ} has no seal')
            seal = read_seal(folder / file, kind)
        except Damaged:
            if strict:
                raise
            seal = None
        source = Archived if seal is not None and file + GZ in names else Away
        found[key] = source(folder / file, key, seal)
    return [found[key] for key in sorted(found)]


def look(folder, kind, where, limit, place=None, oldest=False, **more):
    """journals.search() in this folder."""
    found = [Away(source.path, source.key, source.seal)
             if isinstance(source, Archived) and _found_damaged(_gz(source.path)) else source
             for source in sources(folder, kind)]
    return journals.search(found, kind, where, limit, place, oldest, **more)


def state_of(source):
    """What is here of a month: 'file', 'file and archive', 'file and seal' (its
    .gz was taken somewhere else), 'archive', 'away' or 'damaged', of which not
    even its seal is good."""
    if isinstance(source, journals.Plain):
        if not sealed(source.path.parent, source.path.name):
            return 'file'
        return 'file and archive' if reading.present(_gz(source.path)) else 'file and seal'
    return 'archive' if source.window is not None else 'away' if source.seal else 'damaged'


def prove(source, kind):
    """What was proved of a month that has a seal, in words; Damaged unless
    what is here of it is what its seal says."""
    seal, state, told = read_seal(source.path, kind), state_of(source), []
    if state in ('archive', 'file and archive'):
        _proved(source.path, seal)
        told.append('its archive gives back what it had')
    if isinstance(source, journals.Plain):
        begins = _begins(source.path, seal)
        if begins is None:
            raise Damaged(f'{source.path.name} is not what it was when it was archived')
        told.append('its file is what its seal says' if begins == 'same' else
                    'its file has grown since it was archived')
        if state == 'file and seal':
            told.append('its archive is not here')
    return ', and '.join(told)


# -- the order -----------------------------------------------------------------

def _pieces(window):
    """The file in pieces of some PART bytes, each of whole lines but the
    last."""
    at = 0
    while at < window.size:
        begin, data = journals._zone(window, at, window.size, PART, True)
        data = data or window.read(at, window.size)
        at = begin + len(data)
        yield data


class _Lines:
    """What a seal says of the lines of a file: check() of them, in order;
    ValueError when they do not follow one another, or `follows` (_after()),
    in a journal whose lines are chained."""

    def __init__(self, kind, follows):
        self.kind, self.chained, self.follows = kind, kind.chained, follows
        self.count, self.first, self.last = 0, None, None
        self.order = journals.InOrder()

    def check(self, data):
        self.order.see(data, self.kind.stamp)
        for line in data.split(b'\n')[:-1]:
            try:
                record = self.kind.parse(line + b'\n')
                n = record['n']
            except (ValueError, KeyError, TypeError) as exc:
                if self.chained:
                    raise ValueError(f'its line {self.count + 1} is damaged: {exc}') from exc
                self.count += 1             # the changes: it is passed over, as when read
                continue
            if self.chained and self.last is not None and (
                    record.get('previous'), n) != (self.last['sha256'], self.last['n'] + 1):
                raise ValueError(f'its chain is broken at line {self.count + 1}')
            self.count += 1
            at = record.get(self.kind.stamp)
            # The audit's says its own (parse() has proved it); it ends so: "}
            digest = line[-66:-2].decode() if self.chained else hashlib.sha256(line).hexdigest()
            if self.first is None:
                self.first = {'n': n, 'previous': record.get('previous') if self.chained else None,
                              'time': at}
                _follows(self.first, self.follows)
            self.last = {'n': n, 'sha256': digest, 'time': at}


def _after(source, kind, follows):
    """What the first record of the month after this one says of the one before
    it: (its digest, the number after its own), as `follows` of this one, which
    stands when it has no record; None: it cannot be known."""
    if not kind.chained:
        return follows
    if not isinstance(source, journals.Plain):
        last = source.seal['last'] if source.seal else None
        return (last['sha256'], last['n'] + 1) if last else follows if source.seal else None
    with source.window() as window:
        at = window.size
        while at > 0:
            at, data = journals._zone(window, at, 0, journals.ZONE, False)
            for line in reversed(data.split(b'\n')[:-1]):
                try:
                    return line[-66:-2].decode(), kind.parse(line + b'\n')['n'] + 1
                except (ValueError, KeyError, TypeError):
                    continue
    return follows


def _follows(first, follows):
    """ValueError unless the first record of a month is the one after the last
    of the month before it."""
    if first is None or first['previous'] is None:      # no record, or no chain
        return
    if follows is None:
        raise ValueError('what is before it cannot be read, so its chain cannot be proved')
    if (first['previous'], first['n']) != follows:
        raise ValueError(f'its chain is broken: it begins with record {first["n"]}, and ' + (
            'nothing before it is here' if follows == FIRST else
            f'the last one before it is {follows[1] - 1}'))


@contextmanager
def _new_file(target, owner):
    """A file to write in that takes its name, by one rename, when it is whole,
    on disk and of its owner (per_drive_fileowner)."""
    temporary = fence.temporary_name(target)
    done = False
    try:
        with fence.open_write(temporary, 'xb', own_name=True) as out:
            yield out
            out.fsync()
        give_back(owner, (), [temporary])
        replace_file(temporary, target)
        done = True
    finally:
        if not done:
            try:
                fence.remove(temporary, missing_ok=True)
            except OSError:
                pass                        # the next order takes it away
    sync_directory(target.parent)


def _compress(source, target, kind, follows, owner=None):
    """The .gz of a file; what its seal says, but for when and by whom."""
    lines, whole, packed = _Lines(kind, follows), hashlib.sha256(), hashlib.sha256()
    parts, size, gz_size = [], 0, 0
    with source.window() as window, _new_file(target, owner) as out:
        for data in _pieces(window):
            lines.check(data)
            whole.update(data)
            member = zlib.compressobj(LEVEL, zlib.DEFLATED, GZIP)
            raw = member.compress(data) + member.flush()
            parts.append([size, gz_size])
            size, gz_size = size + len(data), gz_size + len(raw)
            packed.update(raw)
            if out.write(raw) != len(raw):
                raise OSError('Short write')
    return dict(format=FORMAT, journal=kind.name, file=source.path.name, size=size,
                sha256=whole.hexdigest(), lines=lines.count, first=lines.first, last=lines.last,
                ordered=lines.order.right, parts=parts, gz_size=gz_size,
                gz_sha256=packed.hexdigest())


def _proved(path, seal):
    """Damaged unless the .gz of a file gives, read again, the bytes that its
    seal says."""
    size, whole = 0, hashlib.sha256()
    with Archived(path, None, seal).window() as window:
        while size < window.size:
            data = window.read(size, size + PART)
            whole.update(data)
            size += len(data)
        if window.stream.seek(0, os.SEEK_END) != seal['gz_size']:
            raise Damaged(f'{_gz(path).name} is not of the size of its seal')
    if whole.hexdigest() != seal['sha256']:
        raise Damaged(f'{_gz(path).name} does not give what its seal says')


def _begins(path, seal):
    """'same': the file is, byte for byte, the one of the seal; 'grown': it
    begins with it; None: neither."""
    whole, left = hashlib.sha256(), seal['size']
    with reading.open_read(path, buffering=0) as stream:
        size = stream.seek(0, os.SEEK_END)
        stream.seek(0)
        while left and (data := stream.read(min(left, PART))):
            whole.update(data)
            left -= len(data)
    if left or whole.hexdigest() != seal['sha256']:
        return None
    return 'same' if size == seal['size'] else 'grown'


def _begins_as(path, gz):
    """Whether the file begins with all that this .gz, of no good seal, gives:
    up to where it is damaged, if it is."""
    with reading.open_read(path, buffering=0) as file, \
            reading.open_read(gz, buffering=0) as stream, gzip.GzipFile(fileobj=stream) as given:
        while True:
            try:
                data = given.read(PART)
            except (gzip.BadGzipFile, EOFError, zlib.error):
                return True
            if not data:
                return True
            if journals.read_at(file, file.tell(), file.tell() + len(data)) != data:
                return False


def _standing(path, kind, remove):
    """The seal of a month whose archive is good and is of its file as it is
    now, or was taken somewhere else (but, remove, it has to be proved); None:
    it has to be made, or made again from the file.  ValueError when it is not
    to be touched."""
    seal, gz = None, _gz(path)
    try:
        seal = read_seal(path, kind) if sealed(path.parent, path.name) else None
    except Closed:
        raise
    except Damaged:
        pass
    begins = _begins(path, seal) if seal else reading.absent(gz) or _begins_as(path, gz)
    if not begins:
        raise ValueError('it is not what it was when it was archived: one of the two was damaged, '
                         'or changed, since.  Nothing was touched')
    if begins != 'same':
        return None
    if reading.absent(gz):
        return None if remove else seal
    try:
        _proved(path, seal)
    except Closed:
        raise
    except Damaged:                         # and the file is what its seal says
        return None
    return seal


def month_before(months, now=None):
    """The first month (YYYYMM) of those that stay as they were written: this
    one and the `months` before it."""
    today = time.gmtime(now)
    count = today.tm_year * 12 + today.tm_mon - 1 - months
    return f'{count // 12:04d}{count % 12 + 1:02d}'


def candidates(folder, kind, before):
    """The files that an order would take: here as they were written, of a month
    before `before` (YYYYMM), and never the last one."""
    plain = [source for source in sources(folder, kind) if isinstance(source, journals.Plain)]
    return [source for source in plain[:-1] if source.key[0] < before]


def archive(folder, kind, before, by, remove=False, now=None, owner=None):
    """Archive those files, one after another: a Done of each.  remove: once it
    is proved that its .gz gives it back, the file goes.  owner: whose what is
    made has to be (per_drive_fileowner.tool_owner).  An OSError ends the order;
    what was done stays."""
    if not reading.present(folder):
        return
    with Turn(folder / TURN):
        give_back(owner, (), [folder / TURN])
        taken = {source.key for source in candidates(folder, kind, before)}
        every = sources(folder, kind)
        cut = tuple(f'.{source.path.name}{end}.' for source in every if source.key in taken
                    for end in (GZ, SEAL))
        for name in [entry.name for entry in reading.entries(folder)]:
            if name.startswith(cut) and fence.TEMPORARY.fullmatch(name):
                fence.remove(folder / name, missing_ok=True)    # of an order that was cut
        follows = FIRST
        for source in every:
            if not taken:
                return
            after = _after(source, kind, follows)
            if source.key in taken:
                taken.remove(source.key)
                yield _archive_one(source, kind, follows, by, remove, now, owner)
            follows = after


def _archive_one(source, kind, follows, by, remove, now, owner):
    path, outcome = source.path, 'there'
    try:
        seal = _standing(path, kind, remove)
        if seal is None:
            outcome = 'archived'
            seal = _compress(source, _gz(path), kind, follows, owner)
            _proved(path, seal)
            seal.update(archived=utc_stamp(now), by=by)
            with _new_file(_seal(path), owner) as out:
                out.write(canonical(dict(record=seal, sha256=hashlib.sha256(
                    canonical(seal)).hexdigest())) + b'\n')
        else:
            _follows(seal['first'], follows)
    except (ValueError, PermissionError) as exc:    # Windows: somebody has its .gz open
        return Done(path.name, 'refused', str(exc), 0, 0, False)

    def ended(why=None, removed=False):
        return Done(path.name, outcome, why, seal['size'], seal['gz_size'], removed)
    if not remove:
        return ended('its archive is somewhere else' if reading.absent(_gz(path)) else None)
    if reading.stat(path).st_size != seal['size']:
        return ended('it has grown since: its file stays')
    try:
        remove_file(path)
    except PermissionError as exc:                  # Windows: somebody reads it
        return ended(f'its file could not be removed ({exc.strerror or exc}): somebody may be '
                     'reading it')
    sync_directory(path.parent)
    return ended(removed=True)
