"""What the API gives as a file to keep: the audit, the changes and the
volumes, in CSV or in JSON lines (design 189).

The file is made as it is sent, a page of the journal at a time, so its size is
not a matter: neither the memory nor the time that who writes in the journals
waits grow with it.  Between two pages it rests as long as the page took, for
the threads that serve the tapes.

A CSV is for a spreadsheet: it begins with the mark of UTF-8, its columns say
which times are UTC, and what a spreadsheet would run as a formula (a name of a
data set or of a job is written by anybody who can submit one) has a ' before
it.  Not only at the beginning of a text: one that takes another separator than
the one of the file cuts a text there, whatever the quotes, and what is after it
is a cell.  The JSON lines are for a program: each is the record as the API gives
it.
"""
import csv
import io
import itertools
import json
import re
import threading
import time

from per_drive_journals import breath

FORMATS = {'csv': 'text/csv', 'jsonl': 'application/x-ndjson'}
SEPARATORS = {'comma': ',', 'semicolon': ';'}
AT_ONCE = 2             # downloads at the same time
LINES = 500             # records of a journal read at once
PIECE = 1 << 16         # bytes given to the connection at once
REST = 0.1              # seconds between two pages, at most
# What begins a formula, the wide forms that some spreadsheets take too; and what
# may be before it in its cell: separators, quotes and blanks.
FORMULA = '=+\\-@\uff1d\uff0b\uff0d\uff20'
BEFORE = re.compile(f'(?<![,;|"\\s])[,;|"\\s]+(?=[{FORMULA}])')
STARTS = re.compile(f'[{FORMULA}\t\r\n]')
CUTS = re.compile(r'[,;|\t\r\n]')

# (the name of a column, the key of the record).
AUDIT = tuple((name, name.removesuffix('_utc')) for name in (
    'n', 'received_utc', 'time_utc', 'event', 'system', 'library', 'device', 'volume', 'job',
    'jobid', 'user', 'step', 'procstep', 'dsn', 'file', 'vseq', 'func', 'open', 'result', 'code',
    'rsn', 'blocks', 'mgen', 'lost', 'note', 'via', 'epoch', 'seq'))
CHANGES = tuple((name, name.removesuffix('_utc')) for name in (
    'n', 'time_utc', 'operator', 'key', 'client', 'method', 'path', 'status', 'request', 'result'))
VOLUMES = tuple((name, name.removesuffix('_utc')) for name in (
    'library', 'volume', 'status', 'state', 'media', 'device', 'system', 'mode', 'retained',
    'reason', 'since_utc', 'source', 'place', 'copied_at_utc'))
AWAY_HEADER = 'X-ETAPE-Months-Away'     # the months of the journal that are not in the file
LEFT_OUT = ('previous',)        # of the chain: the JSON lines have it


class Stopped(Exception):
    """The server is stopping."""


def plain(text):
    """A text of which no spreadsheet takes a part for a formula."""
    said = BEFORE.sub(lambda found: found[0] + "'" if not found.start() or CUTS.search(found[0])
                      else found[0], text)
    return "'" + said if STARTS.match(text) and text != '-' else said


def _plain(value):
    """The same of each text of a value, before it is JSON."""
    if isinstance(value, str):
        return plain(value)
    if isinstance(value, dict):
        return {plain(str(key)): _plain(each) for key, each in value.items()}
    return [_plain(each) for each in value] if isinstance(value, list) else value


def cell(value):
    """A value as a cell of a CSV."""
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, str):
        return plain(value)
    return str(value) if isinstance(value, (int, float)) else _json(_plain(value))


def _in_turns(records):
    give = breath()
    for record in records:
        give()
        yield record


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'))


class Csv:
    """The text of a CSV: head(), and of() some records.  What a record has and
    no column says is in the last one, `more`."""

    def __init__(self, columns, separator=','):
        self.columns, self.separator = columns, separator
        self.known = {key for _, key in columns}.union(LEFT_OUT)

    def head(self):
        return '\ufeff' + self._text([[name for name, _ in self.columns] + ['more']])

    def of(self, records):
        return self._text(self._row(record) for record in _in_turns(records))

    def _row(self, record):
        more = {key: value for key, value in record.items() if key not in self.known}
        return [cell(record.get(key)) for _, key in self.columns] + [cell(more) if more else '']

    def _text(self, rows):
        out = io.StringIO(newline='')
        csv.writer(out, delimiter=self.separator).writerows(rows)
        return out.getvalue()


class JsonLines:
    def head(self):
        return ''

    def of(self, records):
        return ''.join(_json(record) + '\n' for record in _in_turns(records))


class Download:
    """One file: begin(), which reads its first page and raises what a request
    is refused with; pieces() of it; and close(), always, when it was sent or
    it was not.  pages: lists of records, one after another.  ended(download):
    called once, with its `state`: 'whole', or why it is not.  away: the set of
    the months of the journal that are not in it, which pages fills."""

    def __init__(self, name, form, text, pages, ended, stopping=lambda: False, away=frozenset(),
                 clock=time.monotonic, rest=time.sleep):
        self.name, self.media, self.text, self.pages = name, FORMATS[form], text, pages
        self.away = away
        self.rows = self.size = 0
        self.noted = False              # its first line is in the changes journal
        self._ended, self._stopping = ended, stopping
        self._clock, self._rest = clock, rest
        self._lock, self._state = threading.Lock(), None
        self._made = False

    def headers(self):
        kind = self.media + ('; charset=utf-8' if self.media.startswith('text/') else '')
        return [('Content-Type', kind), ('Cache-Control', 'no-store'),
                ('Content-Disposition', f'attachment; filename="{self.name}"'),
                ('X-Content-Type-Options', 'nosniff')] + (
                    [(AWAY_HEADER, ','.join(sorted(self.away)))] if self.away else [])

    def begin(self):
        pages = iter(self.pages)
        self.pages = itertools.chain([next(pages, [])], pages)
        return self

    def pieces(self):
        yield from self._cut(self.text.head())
        began = self._clock()
        for records in self.pages:
            self.rows += len(records)
            if records:
                yield from self._cut(self.text.of(records))
            else:
                yield b''               # nothing to send: is there anybody (answer_by_pieces)
            if self._stopping():
                raise Stopped
            now = self._clock()
            self._rest(min(REST, now - began))
            began = self._clock()
        self._made = True

    def _cut(self, text):
        data = text.encode('utf-8')
        for at in range(0, len(data), PIECE):
            piece = data[at:at + PIECE]
            yield piece
            self.size += len(piece)

    def close(self, why=None):
        """why: what stopped it; None: nothing did."""
        with self._lock:
            if self._state is not None:
                return
            self._state = why or ('whole' if self._made else 'not sent')
        self._ended(self)

    @property
    def state(self):
        return self._state
