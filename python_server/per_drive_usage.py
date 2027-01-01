"""Design 190.4: who used the tapes, by the lines of use of the audit journal.

The server writes one line for each mount when its tape leaves the unit
(per_drive_uses): the job, the seconds of unit and the bytes.  This module only
adds them up: by job, user, system, library, unit, volume or day, between two
dates.  Nothing of it is a metric: a series for each job would be one more for
each job that ever ran.

A mount is of the day and of the dates in which it ended.  One that was cut and
went on in another session has two lines, and is one mount: the bytes and the
seconds of both are added, and only the first is counted.  The openings that a
server of before design 190 left have no bytes, and are not in the report:
"from" says since when there are lines.

The journal is read from its end by who asks, in the process that serves the
tapes: Gently lets their threads go first, and gives up after some seconds with
what it has and the date down to which it looked.
"""
import csv
import io
import time

from per_drive_audit import _parse
from per_drive_export import cell
from per_drive_journals import Damaged
from per_drive_times import moment, utc_stamp
from per_drive_uses import EVENT

BY = 'job', 'jobid', 'user', 'system', 'library', 'device', 'volume', 'day'
SUMS = 'seconds', 'bytes_written', 'bytes_read', 'grown_bytes'
NEEDLE = f'"event":"{EVENT}"'.encode('ascii')
# The columns of its CSV: (the name, the key of the row), those of BY first.
COLUMNS = (('mounts', 'mounts'), ('volumes', 'volumes'), ('bytes_written', 'bytes_written'),
           ('bytes_read', 'bytes_read'), ('unit_seconds', 'seconds'), ('grown_bytes', 'grown_bytes'),
           ('first_utc', 'first'), ('last_utc', 'last'))
# The interpreter goes to another thread every 5 ms, so one that works for less
# than that and then rests hardly keeps a tape waiting (190.5 has the measures).
STEP = 8                        # lines between two looks at the clock
WORK, REST = 0.001, 0.003       # seconds: of work, and of the rest after it
DAY = 86400 * 1000000           # microseconds
BACK = 3600 * 1000000           # and those that the clock of the server may go back
LAST = moment('2999-12-30')     # a day more is one that every system knows (Windows: 3000)


class Gently:
    """These lines (or whatever they are), for `seconds` at most.  A thread that
    only computes keeps the interpreter from those that serve the tapes for some
    milliseconds each time that they want it: this one gives it back after WORK
    seconds of its own, what is done with each line included."""

    def __init__(self, lines, seconds=float('inf'), clock=time.monotonic, rest=time.sleep):
        self.lines, self.seconds = lines, seconds
        self.clock, self.rest = clock, rest
        self.scanned, self.truncated, self.last = 0, False, None
        self.away = ()          # the months for which it stopped: they are not here

    def __iter__(self):
        began = self.clock()
        end = began + self.seconds
        try:
            for self.last in self.lines:
                if self.scanned % STEP == STEP - 1:
                    now = self.clock()
                    if now >= end:
                        self.truncated = True
                        return
                    if now - began >= WORK:
                        self.rest(REST)
                        began = self.clock()
                self.scanned += 1
                yield self.last
        except Damaged as exc:                  # what is older is not looked at (design 189)
            self.truncated, self.away = True, exc.away

    def down_to(self):
        """When the server received the oldest line that was looked at, or
        None: none was, or it is damaged."""
        try:
            return _parse(self.last + b'\n')[0]['received']
        except (ValueError, KeyError, TypeError):
            return None

    def looked(self):
        """How far it went, as the API says it."""
        return {'truncated': self.truncated, 'down_to': self.down_to(), 'away': list(self.away)}


def _row(keys):
    return dict(keys, mounts=0, volumes=set(), first=None, last=None, **dict.fromkeys(SUMS, 0))


def _add(row, entry):
    row['mounts'] += not entry.get('resumed')
    row['volumes'].add(entry['volume'])
    for name in SUMS:
        row[name] += entry.get(name) or 0
    began, ended = entry['mounted'], entry['ended']
    row['first'] = min(row['first'] or began, began)
    row['last'] = max(row['last'] or ended, ended)


def report(lines, by, since=None, until=None, want=None):
    """{'rows', 'totals', 'from'} of the lines of a journal (Gently), the
    newest first.  by: those of BY that make a row; since, until: microseconds,
    both in; want: {one of BY or none of them: its text in upper case}.
    from: the end of the oldest mount that has a line, in what was read."""
    rows, everything, oldest = {}, _row({}), None
    wanted = {key: value for key, value in (want or {}).items() if value}
    for line in lines:
        if NEEDLE not in line:
            continue
        try:
            entry = _parse(line + b'\n')[0]
            if entry['event'] != EVENT:
                continue                        # the text is of another key
            # Its line is written after its end: nothing before it is of the dates.
            if since is not None and moment(entry['received']) < since - BACK:
                break
            ended = moment(entry['ended'])
            oldest = entry['ended']
            if (since is not None and ended < since) or (until is not None and ended > until):
                continue
            entry['day'] = entry['ended'][:10]
            if any(str(entry.get(key) or '').upper() != value for key, value in wanted.items()):
                continue
            keys = tuple(entry.get(key) for key in by)
            row = rows.get(keys)
            if row is None:
                row = rows[keys] = _row(zip(by, keys))
            _add(row, entry)
            _add(everything, entry)
        except (ValueError, KeyError, TypeError):
            continue                            # a torn or damaged line
    for row in (*rows.values(), everything):
        row['volumes'] = len(row['volumes'])
    return {'rows': in_order(rows.values(), by), 'totals': everything, 'from': oldest}


def in_order(rows, by):
    """Those that moved most first; days go one after another."""
    rows = sorted(rows, key=lambda row: (-row['bytes_written'] - row['bytes_read'], -row['seconds'],
                                         [str(row[key] or '') for key in by]))
    return sorted(rows, key=lambda row: row['day']) if by and by[0] == 'day' else rows


def growth(rows):
    """{library: [the days, in order]} of a report by library and day: what
    the mounts of each day left on the disk, and what they wrote."""
    out = {}
    for row in sorted(rows, key=lambda row: row['day']):
        out.setdefault(row['library'], []).append(
            {key: row[key] for key in ('day', 'mounts', 'grown_bytes', 'bytes_written',
                                       'bytes_read')})
    return out


class CsvFile(bytes):
    """The answer of the API that is a CSV: its bytes, and how they are sent."""
    media = 'text/csv'

    def __new__(cls, name, columns, rows, separator=','):
        out = io.StringIO(newline='')
        writer = csv.writer(out, delimiter=separator)
        writer.writerow([name_of for name_of, _ in columns])
        writer.writerows([cell(row.get(key)) for _, key in columns] for row in rows)
        made = super().__new__(cls, ('\ufeff' + out.getvalue()).encode('utf-8'))
        made.name = name
        return made

    @property
    def headers(self):
        return (('Content-Type', 'text/csv; charset=utf-8'), ('Cache-Control', 'no-store'),
                ('Content-Disposition', f'attachment; filename="{self.name}"'),
                ('X-Content-Type-Options', 'nosniff'))


def csv_of(by, rows, now=None, separator=','):
    """The report as a file."""
    stamp = utc_stamp(now).replace('-', '').replace(':', '')
    return CsvFile(f'etape-usage-{stamp}.csv', [(key, key) for key in by] + list(COLUMNS), rows,
                   separator)
