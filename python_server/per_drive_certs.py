"""The certificates that the server uses: until when each is good, and a new one
in service without a restart (design 181.2 and 181.3).

A certificate ends on a day that nobody remembers, and a server whose
certificate was renewed on the disk went on with the old one until somebody
restarted it, with no tape job running.  So a thread, `etape-certs`, looks at
the files every LOOK seconds: a new certificate is given to who uses it, and
the date of each is kept for the alerts, the metrics and the status.

A Use is what has certificates in its files:

  pair()          a certificate and its key.  When a file changes, what uses them
                  is made again, whole, and only if that is good it takes the
                  place of the one before.  The two files change one after the
                  other, so a pair that does not match is looked at again soon and
                  is only said after SAID_AFTER seconds.  One that has ended, or
                  is not good yet, does not take the place of a good one.
  authorities()   a file that somebody else reads each time that it is needed (a
                  ca_file): only its date.
  per_drive_door.certificates()   the three files of a node.
  OfItsOwn        what looks after its files by itself: only its dates.
  Told            those of a node, in its server: what the node says of them.

The date of a certificate is read here, from its DER: the standard library
gives it only of an authority that is loaded, or after a handshake.

A folder that does not answer delays this thread and nothing else: what is in
service goes on, and the dates that are known too.  Nobody waits for it: it
writes nothing, so it is not one of the services that an HA stop waits for
(per_drive_ha.still_running).
"""
import base64
import contextlib
import datetime
import logging
import os
import re
import ssl
import threading
import time
from typing import NamedTuple

import per_drive_reading as reading

LOOK = 30                           # seconds between two looks at the files
AGAIN = 5                           # and while a new pair is not good
SAID_AFTER = 120                    # seconds that one is not good before it is said
DAY = 86400
WARNING_DAYS, CRITICAL_DAYS = 30, 7     # before its end
MAX_FILE = 4 * 1024 * 1024          # bytes of a file of certificates
EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
NODE = 'node', 'node-ca'            # the dates of the door of a node
# Why the certificate of the files is not the one in service.  No text of an
# exception: it may name a file.
PROBLEMS = {
    'unread': 'A FILE OF IT CANNOT BE READ',
    'not_pem': 'A FILE OF IT IS NOT A CERTIFICATE OR A KEY THAT CAN BE USED',
    'mismatch': 'THE KEY IS NOT THE ONE OF THE CERTIFICATE',
    'encrypted': 'THE KEY HAS A PASSWORD',
    'ended': 'IT HAS ENDED',
    'not_yet': 'IT IS NOT GOOD YET',
    'untrusted': 'THE AUTHORITY OF THE NODES DID NOT SIGN IT, OR IT IS NOT FOR BOTH ENDS',
    'failed': 'IT COULD NOT BE PUT IN SERVICE: SEE THE LOG',
    'restart': 'IT IS GOOD, AND IT NEEDS A RESTART OF THE SERVER',
}
_PEM = re.compile(rb'-----BEGIN ((?:X509 |TRUSTED )?CERTIFICATE)-----(.*?)-----END \1-----',
                  re.DOTALL)
# Until 2049, and from 2050 (RFC 5280, 4.1.2.5): the only two forms.
_DATES = {0x17: re.compile(rb'(\d\d)(\d\d)(\d\d)(\d\d)(\d\d)(\d\d)?Z'),
          0x18: re.compile(rb'(\d{4})(\d\d)(\d\d)(\d\d)(\d\d)(\d\d)Z')}


class Problem(ValueError):
    """A certificate that is not used.  reason: one of PROBLEMS."""

    def __init__(self, reason):
        super().__init__(PROBLEMS[reason])
        self.reason = reason


# -- what a certificate says -----------------------------------------------------------

class Certificate(NamedTuple):
    """issuer, subject: their DER, to tell one from another; begins, ends:
    seconds since 1970 UTC."""
    der: bytes
    issuer: bytes
    subject: bytes
    begins: int
    ends: int


def _item(data, at, end):
    """(tag, where its content begins, where it ends) of the DER item at `at`."""
    if at + 2 > end:
        raise ValueError('not a certificate')
    tag, length, at = data[at], data[at + 1], at + 2
    if length & 0x80:
        size = length & 0x7f
        if not 1 <= size <= 4 or at + size > end:
            raise ValueError('not a certificate')
        length, at = int.from_bytes(data[at:at + size], 'big'), at + size
    if at + length > end:
        raise ValueError('a certificate that is cut')
    return tag, at, at + length


def _date(tag, data):
    match = _DATES[tag].fullmatch(data) if tag in _DATES else None
    if match is None:
        raise ValueError('not the date of a certificate')
    year, *rest = (int(part or 0) for part in match.groups())
    if tag == 0x17:
        year += 1900 if year >= 50 else 2000
    when = datetime.datetime(year, *rest, tzinfo=datetime.timezone.utc)
    return int((when - EPOCH).total_seconds())


def read_der(der):
    """The Certificate of its DER (RFC 5280, 4.1); ValueError."""
    tag, at, end = _item(der, 0, len(der))          # Certificate
    first, at, end = _item(der, at, end)            # what is signed of it
    if (tag, first) != (0x30, 0x30):
        raise ValueError('not a certificate')
    fields = []
    while len(fields) < 5:
        tag, begins, ends = _item(der, at, end)
        if tag != 0xa0:                             # its version, which may not be there
            fields.append((tag, begins, ends))
        at = ends
    (_, *issuer), (validity, at, end), (_, *subject) = fields[2:]
    if validity != 0x30:
        raise ValueError('not a certificate')
    dates = []
    for _ in range(2):
        tag, begins, ends = _item(der, at, end)
        dates.append(_date(tag, der[begins:ends]))
        at = ends
    return Certificate(bytes(der), der[slice(*issuer)], der[slice(*subject)], *dates)


def certificates(data):
    """The certificates of a PEM file, in its order; ValueError if it has none,
    or one that is not good."""
    found = [read_der(base64.b64decode(b''.join(match[2].split()), validate=True))
             for match in _PEM.finditer(data)]
    if not found:
        raise ValueError('no certificate in it')
    return found


def stamp(seconds):
    """An end as the API gives it.  Not with time.gmtime(): one of the year
    9999, which means that it does not end, is past what some systems take."""
    return (EPOCH + datetime.timedelta(seconds=int(seconds))).strftime('%Y-%m-%dT%H:%M:%SZ')


# -- who uses them ---------------------------------------------------------------------

def no_password():
    """For load_cert_chain(): without this a key with a password would have
    the server ask for it in its console, and wait."""
    raise Problem('encrypted')


def server_context(cert, key):
    """The TLS of a server: 1.2 or later."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key, no_password)
    return context


def reason_of(exc):
    """One of PROBLEMS for an exception."""
    if isinstance(exc, Problem):
        return exc.reason
    if isinstance(exc, ssl.SSLCertVerificationError):
        # Of X509_V_ERR: not good yet, and ended.
        return {9: 'not_yet', 10: 'ended'}.get(exc.verify_code, 'untrusted')
    if isinstance(exc, ssl.SSLError):               # an OSError too
        return 'mismatch' if 'MISMATCH' in (exc.reason or '') else 'not_pem'
    if isinstance(exc, OSError):
        return 'unread'
    return 'not_pem' if isinstance(exc, ValueError) else 'failed'


def _mark(path):
    """What changes when the file is another."""
    found = os.stat(path)
    if found.st_size > MAX_FILE:
        raise Problem('not_pem')
    return found.st_mtime_ns, found.st_size, found.st_ino


class Use:
    """Something that has certificates, in its files.  names: what the alerts
    and the metrics call each date of it, the first that of its certificate;
    dates: gives (the DER of all, a (begins, ends) for each name) of the
    contents of the files; make: makes what uses them, or raises; None, whoever
    uses them reads them each time; take: puts in service what was made; what:
    how the log calls it; None, it says nothing; down: what uses it could not
    start, and does not until the server is started again.

    Only the thread of its Certificates changes it, and who shows it reads
    without a lock what is replaced whole."""

    def __init__(self, name, files, names, dates, make=None, take=None, what=None, down=False):
        self.name, self.files, self.names, self.dates = name, tuple(files), names, dates
        self.make, self.take, self.what, self.down = make, take, what, down
        self.given = make is not None       # what uses it has the one that is given to it
        self.marks = self.held = None       # of the files, and of what they had, in service
        self.valid = ()                     # its (begins, ends), a pair for each name
        self.since = None                   # when it was read (wall)
        self.problem = None                 # one of PROBLEMS: what the files have is not in service
        self.looked = False
        self._failing, self._said = None, False     # since when (clock), and whether it was said

    def load(self):
        """The first time, by who starts with it: its exception when it cannot
        be used.  A date that cannot be read is no reason not to start."""
        marks = [_mark(path) for path in self.files]        # of before the read
        self._put(self.make())
        with contextlib.suppress(OSError, ValueError):
            self.held, self.valid = self._read()
            self.marks, self.since = marks, time.time()

    def _read(self):
        return self.dates([reading.read_bytes(path) for path in self.files])

    def _put(self, made):
        if self.take is not None:
            self.take(made)

    def _good(self, wall):
        """Whether the one in service is good now."""
        return bool(self.valid) and self.valid[0][0] <= wall < self.valid[0][1]

    def look(self, now, wall):
        """The seconds until the next look at it."""
        try:
            marks = [_mark(path) for path in self.files]
            if marks != self.marks:
                self._renew(marks, wall)
            elif self._said:
                self._again()
        except Exception as exc:
            wait = self._fails(exc, now)
        else:
            # One that was bad at the start is good now, and still in nobody's use.
            self.problem = 'restart' if self.down and self.problem else None
            self._failing, self._said, wait = None, False, LOOK
        self.looked = True
        return wait

    def _renew(self, marks, wall):
        held, valid = self._read()
        if self.make is not None:
            begins, ends = valid[0]
            if self._good(wall) and not begins <= wall < ends:
                raise Problem('ended' if wall >= ends else 'not_yet')
            self._put(self.make())
        new = held != self.held
        # The marks are those of before the read: a file that changed since is
        # read again at the next look.
        self.marks, self.held, self.valid = marks, held, valid
        if new:
            self.since = wall
            if self.what is not None:
                logging.warning('ETAPE: %s USES ITS NEW CERTIFICATE, GOOD UNTIL %s', self.what,
                                stamp(valid[0][1]))
        elif self._said:
            self._again()

    def _again(self):
        logging.warning('ETAPE: THE CERTIFICATE IN THE FILES OF %s IS THE ONE IN USE AGAIN',
                        self.what)

    def _fails(self, exc, now):
        reason = reason_of(exc)
        if reason == 'failed' and self.problem != reason:
            logging.error('ETAPE certificates: %s', self.name, exc_info=exc)
        self.problem = reason
        if self._failing is None:
            self._failing = now
        if now - self._failing < SAID_AFTER:
            return AGAIN
        if self.what is not None and self.make is not None and not self._said:
            self._said = True
            logging.warning('ETAPE WARNING: THE NEW CERTIFICATE OF %s IS NOT USED (%s): THE ONE '
                            'BEFORE GOES ON', self.what, PROBLEMS[reason])
        return LOOK

    def tells(self):
        """What it has, for the Told of another process."""
        return {'valid': self.valid, 'since': self.since, 'problem': self.problem}


class Told(Use):
    """One that another process looks at, uses, and tells this one of: the
    certificates of the door of a node, for its server, which has the alerts.
    A server that judged the files by itself would take for good, at its start,
    the ones that the door refused before."""

    def __init__(self, name, names):
        super().__init__(name, (), names, None)
        self.given = True

    def tell(self, said):
        self.valid = tuple((int(begins), int(ends)) for begins, ends in said['valid'])
        self.since, self.problem, self.looked = said['since'], said['problem'], True

    def look(self, now, wall):
        return LOOK


class OfItsOwn(Use):
    """One that looks after its files by itself, the TLS of the ETP2 port
    (per_drive_tls): here, until when what it uses is good.  dates(): a (begins,
    ends) for each name.  Of files that are not in service it says it itself."""

    def __init__(self, name, names, dates):
        super().__init__(name, (), names, dates)

    def look(self, now, wall):
        valid = tuple(self.dates())
        if valid != self.valid:
            self.valid, self.since = valid, wall
        self.looked = True
        return LOOK


def _ends(found):
    """The dates of a file with several authorities: those of the last that
    ends.  While one is changed for another the file has the two."""
    last = max(found, key=lambda one: one.ends)
    return last.begins, last.ends


def _of_pair(contents):
    """The first certificate of the file is the one of the server; the others,
    those of who signed it."""
    found = certificates(contents[0])
    return [one.der for one in found], ((found[0].begins, found[0].ends),)


def pair(name, cert, key, what=None, take=None, make=server_context, down=False):
    """The Use of a certificate and its key: make(cert, key), a context."""
    cert, key = str(cert), str(key)
    return Use(name, (cert, key), (name,), _of_pair, lambda: make(cert, key), take, what, down)


def _of_authorities(contents):
    found = certificates(contents[0])
    return [one.der for one in found], (_ends(found),)


def authorities(name, path):
    """The Use of a ca_file, that who uses it reads each time."""
    return Use(name, (path,), (name,), _of_authorities)


def node_dates(contents):
    """Of the three files of a node: its certificate and, of the authorities,
    the one that signed it."""
    cert, _, ca = contents
    found, trusted = certificates(cert), certificates(ca)
    signed = [one for one in trusted if one.subject == found[0].issuer] or trusted
    return ([one.der for one in found + trusted],
            ((found[0].begins, found[0].ends), _ends(signed)))


# -- the thread --------------------------------------------------------------------------

class Ending(NamedTuple):
    """One that ends soon, or that has ended."""
    use: str
    ends: int
    days: int                       # whole ones, negative after its end
    severity: str


class Certificates:
    """All that this process uses, each a Use (None: it has not that one).
    says: it writes in the log those that end, as a node does, which has no
    alerts; then: called after each look, in its thread."""

    def __init__(self, uses, clock=time.monotonic, wall=time.time, says=False, every=LOOK,
                 again=AGAIN, then=None):
        self.uses = [use for use in uses if use is not None]
        self.clock, self.wall, self.says, self.then = clock, wall, says, then
        self.waits = {LOOK: every, AGAIN: again}    # a test gives its own
        self.thread, self._stop = None, threading.Event()
        self._told = {}             # name: (its severity, when) of what the log has

    def start(self):
        if self.uses:
            self.thread = threading.Thread(target=self._run, name='etape-certs', daemon=True)
            self.thread.start()
        return self

    def close(self):
        """It writes nothing: one that waits for a folder is left there."""
        self._stop.set()
        if self.thread is not None and self.thread.ident is not None:
            self.thread.join(1)

    def _run(self):
        while not self._stop.is_set():
            self._stop.wait(self.waits[self.look()])

    def look(self):
        """At the files of all.  The seconds until the next."""
        waits = [use.look(self.clock(), self.wall()) for use in self.uses]
        if self.says:
            self._say()
        if self.then is not None:
            self.then()
        return min(waits, default=LOOK)

    def _say(self):
        told, now = self._told, self.wall()
        self._told = {}
        for row in self.ending():
            before = told.get(row.use)
            if before is not None and before[0] == row.severity and 0 <= now - before[1] < DAY:
                self._told[row.use] = before
                continue
            self._told[row.use] = row.severity, now
            logging.log(logging.WARNING if row.severity == 'warning' else logging.ERROR,
                        'ETAPE %s: CERTIFICATE %s %s (%s)',
                        'WARNING' if row.severity == 'warning' else 'ERROR', row.use,
                        ending_text(row.ends, now), stamp(row.ends))

    # -- what is shown, in any thread -----------------------------------------------------
    def _rows(self):
        """(its Use, its name, when it ends or None)."""
        for use in self.uses:
            valid = use.valid
            for number, name in enumerate(use.names):
                yield use, name, valid[number][1] if valid else None

    def view(self):
        """The "certificates" of GET /api/v1/status."""
        now = self.wall()
        return [{'use': name, 'ends': None if ends is None else stamp(ends),
                 'days_left': None if ends is None else int((ends - now) / DAY),
                 'state': ('unknown' if ends is None else 'ended' if ends <= now else
                           'ending' if ends - now <= WARNING_DAYS * DAY else 'ok'),
                 'since': None if use.since is None else stamp(use.since),
                 'problem': use.problem} for use, name, ends in self._rows()]

    def ends(self):
        """{name: when it ends} of those that are known, for the metrics."""
        return {name: ends for _, name, ends in self._rows() if ends is not None}

    def ending(self):
        """[Ending], the first to end first."""
        now = self.wall()
        return sorted((Ending(name, ends, int((ends - now) / DAY),
                              'critical' if ends - now <= CRITICAL_DAYS * DAY else 'warning')
                       for name, ends in self.ends().items() if ends - now <= WARNING_DAYS * DAY),
                      key=lambda row: row.ends)

    def refused(self):
        """{Use: why} of those whose files have one that is not in service.  Of
        a file that its user reads each time, that one says it."""
        return {use.name: use.problem for use in self.uses
                if use.problem is not None and use.given}

    def unknown(self):
        """The names of those that nobody can say are well: of the Uses that
        were not looked at yet, and of the dates that are not known."""
        return ({use.name for use in self.uses if not use.looked},
                {name for _, name, ends in self._rows() if ends is None})


def ending_text(ends, now):
    if ends <= now:
        return 'HAS ENDED'
    days = int((ends - now) / DAY)
    return f'ENDS IN {days} DAY{"" if days == 1 else "S"}'
