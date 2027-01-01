"""The journals by months, the audit's and the changes', read at any place
(design 189).

Each is a folder of files of one month, PREFIX-YYYYMM[.k].jsonl, that only
grow: a line is never changed and never moves.  So a place in a journal is a
file and an offset in it, and it stays good while new lines come: who asks for
a page gets the place where it ended, and goes on from there (Page.next).

A search costs the same whatever years there are: it leaves out the files of
other months, goes to a date inside one by halves, and looks at a line only
when its bytes have what is asked for.  It gives up after some seconds with
what it has found and the place to go on from.  It takes no lock of those who
write: it reads the files, up to the last whole line.  Several may look at once,
and they do to the threads that serve the tapes what one does: they work in
turns of a millisecond (breath()), one at a time.

A month may be archived (per_drive_archive): the file is then beside, .gz, with
a seal that says what it had.  An offset is always one of the file as it was
written, so a place is good before and after.  One whose .gz was taken
somewhere else, or is damaged, is `away`: nobody can look in it, and the page
says so.

By dates.  The lines of a file are in the order in which they were written, and
so in that of their times but where the clock of the server was put back.  The
halves are looked for with an hour of margin (SLACK), and each line is then
compared by its own time.  A clock put back by more than that would hide lines
from the halves: so, the first time that a date is looked for in a file, its
times are read once (InOrder), and one where they go back is read whole.
"""
from collections import namedtuple
from contextlib import contextmanager
import datetime
import json
import os
import re
import threading
import time

import per_drive_reading as reading

ZONE, ZONE_MOST = 1 << 16, 1 << 18          # bytes read at once: the first time, and at most
WORK, PAUSE = 0.001, 0.0002                 # seconds: breath()
PROBE = 1 << 12
NEAR = 1 << 16                              # a date is looked for by halves down to this
SLACK = datetime.timedelta(hours=1)
WORKING = threading.Lock()                  # who looks in a journal has it while it works
PLACE = re.compile(r'(\d{6})\.(\d{1,6})-(\d{1,15})', re.ASCII)

# A journal.  pattern: of the names of its files; stamp: the key of the time of
# a line; parse(line): its record, or ValueError; loose(line): the same without
# proving it; show(record): as it is given to who asks; chained: each line has
# the digest of the one before it, and its own.
Kind = namedtuple('Kind', 'name pattern stamp parse loose show chained', defaults=(False,))
# records: in the order asked for.  scanned: the lines looked at.  next: the
# place to go on from, None at the end.  truncated: the time was over before
# `limit` records.  away: the months of the search that are not here.
Page = namedtuple('Page', 'records scanned next truncated away')


def breath(clock=time.perf_counter, sleep=time.sleep, turn=None):
    """A function for a work that takes long to call now and then.  One thread
    of the server runs at a time, and one that serves a tape would wait for
    this one the 5 ms of its turn, each time that it needs to run: so each
    millisecond of work it gives its turn away.  turn: a lock that it has while
    it works, for those of its kind to be one at a time."""
    last = clock()

    def give():
        nonlocal last
        if clock() - last < WORK:
            return
        if turn is not None:
            turn.release()
        try:
            sleep(PAUSE)
        finally:
            if turn is not None:
                turn.acquire()
        last = clock()
    return give


class Damaged(ValueError):
    """An archived month, or its seal, is not what it was.  away: the months of
    who was reading, in order, when there is one that is not here."""
    away = ()


class Plain:
    """A file as it was written."""
    ordered = None                          # as InOrder.right; None: nobody has looked

    def __init__(self, path, key):
        self.path, self.key = path, key

    @contextmanager
    def window(self):
        with reading.open_read(self.path, buffering=0) as stream:
            yield Window(stream)


class Window:
    def __init__(self, stream):
        self.stream, self.size = stream, stream.seek(0, os.SEEK_END)

    def read(self, begin, end):
        return read_at(self.stream, begin, end)


def read_at(stream, begin, end):
    """These bytes of a raw file, all of them that it has."""
    stream.seek(begin)
    parts, left = [], end - begin
    while left > 0:
        part = stream.read(left)
        if not part:
            break
        parts.append(part)
        left -= len(part)
    return parts[0] if len(parts) == 1 else b''.join(parts)


def key_of(kind, name):
    """(its month, its k) of the name of a file of this journal, or None."""
    match = kind.pattern.fullmatch(name)
    if match is None:
        return None
    return match.group(1), int(match.group(2) or 0) if match.re.groups > 1 else 0


def place_text(place):
    (month, k), offset = place
    return f'{month}.{k}-{offset}'


def place_of(text):
    """The place that a page said, or None: it is not one."""
    match = PLACE.fullmatch(text)
    return match and ((match.group(1), int(match.group(2))), int(match.group(3)))


# -- what is asked for ---------------------------------------------------------

def text_is(key, value):
    """A key that has this text, in any case; with a * at its end, that begins
    so."""
    value = value.upper()
    begins = value.endswith('*')
    text = value[:-1] if begins else value
    needle = None
    if text.isascii():
        # As the line has it, but for the case: upper() of both.
        needle = f'"{key}":{json.dumps(text)}'.upper()
        needle = (needle[:-1] if begins else needle).encode('ascii')

    def right(record):
        has = str(record.get(key) or '').upper()
        return has.startswith(text) if begins else has == text
    return needle, right


def number_is(key, value):
    return f'"{key}":{value}'.upper().encode('ascii'), lambda record: record.get(key) == value


class Where:
    """What a search wants: rules, pairs of (bytes that each line with it has
    in upper case, or None; whether a record has it); since and until, instants
    in microseconds, both in; may(line), for what no bytes say: False of a line
    that surely is not wanted; and right(record), the rule of that."""

    def __init__(self, rules=(), since=None, until=None, may=None, right=None):
        self.needles = sorted((needle for needle, _ in rules if needle), key=len, reverse=True)
        self.rules = [rule for _, rule in rules] + ([right] if right else [])
        self.may = may
        self.since, self.until = (None if at is None else stamp_text(at) for at in (since, until))

    def takes(self, record, stamp):
        if self.since is not None or self.until is not None:
            at = _comparable(record.get(stamp))
            if (at is None or self.since is not None and at < self.since
                    or self.until is not None and at > self.until):
                return False
        return all(rule(record) for rule in self.rules)

    def months(self):
        """(the first month, the last one), either None."""
        return tuple(at and at[:7].replace('-', '') for at in (self.since, self.until))


def stamp_text(micro):
    """An instant as the texts that _comparable() gives."""
    when = (datetime.datetime(1970, 1, 1) + datetime.timedelta(microseconds=micro)
            if micro >= 0 else datetime.datetime(1970, 1, 1))
    return when.isoformat(timespec='microseconds')


def _comparable(text):
    """The time of a line, so that two of them compare as texts: always with
    its six decimals.  None: it is not a time."""
    if not isinstance(text, str) or len(text) < 20 or text[-1] != 'Z':
        return None
    return text[:-1] if text[19] == '.' else text[:-1] + '.000000'


def _moved(text, by):
    return (datetime.datetime.fromisoformat(text) + by).isoformat(timespec='microseconds')


# -- where a date is -----------------------------------------------------------

def _line_from(window, kind, at, end):
    """(offset, time) of the first whole line that begins after `at` and before
    `end` and has a time; None: there is none."""
    step = PROBE
    while at < end:
        data = window.read(at, min(at + step, window.size))
        first = data.find(b'\n') + 1
        last = data.find(b'\n', first) + 1 if first else 0
        if not last:                            # not a whole line yet
            if at + step >= window.size:
                return None
            step *= 4
            continue
        begin = at + first
        if begin >= end:
            return None
        try:
            stamp = _comparable(kind.loose(data[first:last]).get(kind.stamp))
        except (ValueError, AttributeError, KeyError, TypeError):
            stamp = None                        # a damaged line: the next one
        if stamp is not None:
            return begin, stamp
        at = begin
    return None


class InOrder:
    """Whether the times of a file ever go back by more than half of SLACK:
    what is seen of it is told by see(), some whole lines after others.  right:
    they do not, so a date is found by halves.  A text that is no time counts as
    one that goes back."""

    def __init__(self, highest=b'', right=True):
        self.highest, self.right = highest, right

    def see(self, data, stamp):
        times = [part[:19] for part in data.split(b'"%s":"' % stamp.encode())[1:]]
        if not times or not self.right:
            return
        try:
            if times == sorted(times):              # as nearly always
                times = [times[0], times[-1]]
            for at in times:
                if at >= self.highest:
                    self.highest = at
                elif at < _moved(self.highest.decode(), -SLACK / 2)[:19].encode():
                    self.right = False
            _moved(self.highest.decode(), SLACK)
        except (ValueError, OverflowError):
            self.right = False


_looked = {}        # {a file: (how much of it was seen, InOrder's highest and right)}


def _in_order(source, window, kind, give, over):
    """InOrder.right of a file, or None: over(), the time of the page, came
    before it was known.  What was seen is kept: its lines never change, and
    the next time only those that it has more are read."""
    if source.ordered is not None:
        return source.ordered
    name = str(source.path)
    at, *state = _looked.get(name, (0, b'', True))
    if at > window.size:
        at, state = 0, (b'', True)
    order = InOrder(*state)
    while order.right and at < window.size:
        begin, data = _zone(window, at, window.size, ZONE_MOST, True)
        if not data:
            break                                   # half a line, at its end
        order.see(data, kind.stamp)
        at = begin + len(data)
        _looked[name] = at, order.highest, order.right
        give()
        if over():
            return None
    return order.right


def _around(window, kind, stamp, size):
    """(low, high): no line before `low` is of `stamp` or later, and none from
    `high` on is of before it."""
    low = begin = 0
    high = end = size
    while end - begin > NEAR:
        middle = (begin + end) // 2
        found = _line_from(window, kind, middle, end)
        if found is None:
            end = middle
        elif found[1] >= stamp:
            end, high = middle, found[0]
        else:
            low = begin = found[0]
    return low, high


def _limits(source, window, kind, where, give, over):
    """The part of a file where what is asked for can be; None: over(), before
    it was known."""
    low, high = 0, window.size
    since, until = (at if month == source.key[0] else None
                    for at, month in zip((where.since, where.until), where.months()))
    if since is not None or until is not None:
        ordered = _in_order(source, window, kind, give, over)
        if ordered is None:
            return None
        if ordered and since is not None:
            low = _around(window, kind, _moved(since, -SLACK), high)[0]
        if ordered and until is not None:
            high = _around(window, kind, _moved(until, SLACK), high)[1]
    return low, high


# -- the lines -----------------------------------------------------------------

def _spans(data, needle, oldest):
    """(begin, end) of the lines of `data` that have `needle` (upper case;
    None: every one), in the order asked for, without their newline."""
    looked = data if needle is None else data.upper()
    if oldest:
        at = 0
        while at < len(data):
            if needle is not None:
                at = looked.find(needle, at)
                if at < 0:
                    return
                at = data.rfind(b'\n', 0, at) + 1
            end = data.find(b'\n', at)
            end = len(data) if end < 0 else end
            if end > at:
                yield at, end
            at = end + 1
        return
    end = len(data)
    while end > 0:
        if needle is not None:
            at = looked.rfind(needle, 0, end)
            if at < 0:
                return
            end = data.find(b'\n', at)
            end = len(data) if end < 0 else end
        elif data[end - 1:end] == b'\n':
            end -= 1
        begin = data.rfind(b'\n', 0, end) + 1
        if end > begin:
            yield begin, end
        end = begin


def _zone(window, at, limit, step, oldest):
    """(begin, data) of the whole lines beside `at`, towards `limit`: some
    `step` bytes of them.  No data: there is no whole line left."""
    while True:
        if oldest:
            begin, end = at, min(at + step, limit)
            data = window.read(begin, end)
            cut = data.rfind(b'\n') + 1
            if cut or end >= limit:
                return begin, data[:cut]
        else:
            begin, end = max(at - step, limit), at
            data = window.read(begin, end)
            data = data[:data.rfind(b'\n') + 1]     # what is after is half a line
            cut = 0 if begin == limit else data.find(b'\n') + 1
            if begin == limit or 0 < cut < len(data):
                return begin + cut, data[cut:]
        step *= 4                               # a line longer than that


def search(sources, kind, where, limit, place=None, oldest=False, seconds=2.0,
           clock=time.monotonic):
    """A Page.  sources: those of per_drive_archive, the oldest first; place:
    where to go on from (a Page's next)."""
    end = clock() + seconds
    with WORKING:
        return _search(sources, kind, where, limit, place, oldest, lambda: clock() >= end)


def _search(sources, kind, where, limit, place, oldest, over):
    first, last = where.months()
    order = [source for source in sources if (first is None or source.key[0] >= first)
             and (last is None or source.key[0] <= last)]
    if not oldest:
        order.reverse()
    if place is not None:
        order = [source for source in order if source.key == place[0]
                 or (source.key > place[0]) == oldest]
    away = {source.key[0] for source in order if source.window is None}
    order = [source for source in order if source.window is not None]
    records, scanned = [], 0
    needle, give = where.needles[0] if where.needles else None, breath(turn=WORKING)

    def page(stop=None, truncated=False):
        return Page(records, scanned, stop, truncated, sorted(away))
    for index, source in enumerate(order):
        later = index + 1 < len(order)
        try:
            with source.window() as window:
                here = place is not None and place[0] == source.key
                limits = _limits(source, window, kind, where, give, over)
                if limits is None:
                    return page(place if here else (source.key, 0 if oldest else window.size), True)
                low, high = limits
                if here:
                    low, high = ((max(low, place[1]), high) if oldest
                                 else (low, min(high, place[1])))
                at, stop = (low, high) if oldest else (high, low)
                step = ZONE
                while at < stop if oldest else at > stop:
                    begin, data = _zone(window, at, stop, step, oldest)
                    step = min(step * 2, ZONE_MOST)
                    for left, right in _spans(data, needle, oldest):
                        give()
                        record = _wanted(data[left:right], kind, where)
                        if record is None:
                            continue
                        records.append(record)
                        if len(records) < limit:
                            continue
                        at = begin + right + 1 if oldest else begin + left
                        scanned += (data.count(b'\n', 0, right + 1) if oldest
                                    else data.count(b'\n', left))
                        return page((source.key, at) if later or at != stop else None)
                    scanned += data.count(b'\n')
                    at = begin + len(data) if oldest and data else stop if oldest else begin
                    give()
                    if over() and (later or at != stop):
                        return page((source.key, at), True)
        except Damaged:
            away.add(source.key[0])             # what was found in it stays; then the next
    return page()


def _wanted(line, kind, where):
    """The record of a line that is asked for, as it is given, or None."""
    if len(where.needles) > 1:
        looked = line.upper()
        if any(needle not in looked for needle in where.needles):
            return None
    if where.may is not None and not where.may(line):
        return None
    try:
        record = kind.show(kind.parse(line + b'\n'))
    except (ValueError, KeyError, TypeError):
        return None                             # a torn or damaged line
    return record if where.takes(record, kind.stamp) else None


def lines_back(source):
    """Every line of a file without its newline, the newest first: a part of
    the file in memory at a time.  What there is after the last newline, a line
    that is being written or was cut, comes too, and fails its parse."""
    with source.window() as window:
        at, rest = window.size, b''
        while at > 0:
            begin = max(0, at - ZONE)
            found = (window.read(begin, at) + rest).split(b'\n')
            at, rest = begin, found[0]
            for line in reversed(found[1:]):
                if line:
                    yield line
        if rest:
            yield rest


def lines(source):
    """Every whole line of a file, with its newline, the oldest first: a part
    of the file in memory at a time."""
    with source.window() as window:
        at = 0
        while at < window.size:
            begin, data = _zone(window, at, window.size, ZONE_MOST, True)
            if not data:
                return
            at = begin + len(data)
            yield from data.splitlines(keepends=True) if b'\r' not in data else (
                line + b'\n' for line in data.split(b'\n')[:-1])
