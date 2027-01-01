"""Design 114, step S2: TLS on the ETP2 port, off by default.

ETP2 carries the data of the tapes, and says of which z/OS system a session
is with a name and an address.  With this, z/OS (AT-TLS, with no change of
the driver) encrypts the connection and each side proves with a certificate
who it is.  Every system of the configuration has its mode, "tls":

- off (the default): ETP2 in clear, as ever; one that comes over TLS is
  refused, so that what is configured is what happens;
- optional: both, to migrate.  A certificate that comes has to be its own;
- required: only over TLS and with a certificate of the system.

One port serves both.  The first byte of a connection says which one it is
(sort): X'16', the record of a ClientHello; X'45', the E of an ETP2 frame.

The TLS is in memory (Stream): the listener's selector goes on watching the
socket that it accepted, the ciphertext goes through two buffers, and what
the decoder reads and the listener writes has the meaning it has with a
socket.  Only the selector's thread touches a Stream.  A handshake is a few
steps of it, a millisecond or two of one core, never the work of a worker.

What a certificate says of its system is its names (names_of), compared
whole with the system's "tls_names" (refusal, the table of 114.7), after the
name that the HELO says and before its address.

Etp2Tls keeps what the three PEM files give and what has happened: the
counts and the certificates of the API, the metrics and the alerts, and the
lines of the log, one a minute of each kind and client.  Its thread takes a
certificate that was replaced (the sessions that are open go on with the old
one), or says why it cannot, and once a day which ones expire soon.  Nothing
of a tape waits for it.
"""
import collections
from dataclasses import dataclass
import datetime
import hashlib
import ipaddress
import logging
import os
import selectors
import ssl
import threading
import time

from per_drive_access import read_by_others
import per_drive_reading as reading

OFF, OPTIONAL, REQUIRED = 'off', 'optional', 'required'
MODES = (OFF, OPTIONAL, REQUIRED)
OPTIONS = ('--etp2-tls-cert', '--etp2-tls-key', '--etp2-tls-client-ca')

# The first byte of a connection.  ETP2 and the preamble of a door begin with
# an E; the hello of SSLv2 (X'80') is of a version that is not served.
TLS, CLEAR = 'tls', 'clear'
_FIRST = {0x16: TLS, 0x45: CLEAR}

# Why a handshake failed: the label of the metric and the text of the log.
FAILURES = {
    'client_expired': 'CLIENT CERTIFICATE EXPIRED',
    'client_not_yet': 'CLIENT CERTIFICATE NOT VALID YET',
    'client_ca': 'CLIENT CERTIFICATE OF AN UNKNOWN CA',
    'client_invalid': 'CLIENT CERTIFICATE NOT VALID',
    'server_refused': 'THE CLIENT DOES NOT TAKE THE CERTIFICATE OF THIS SERVER',
    'nothing_common': 'NO TLS VERSION OR CIPHER IN COMMON',
    'closed': 'THE CLIENT CLOSED THE CONNECTION',
    'timeout': 'NOT DONE IN TIME',
    'other': 'TLS ERROR',
}
# Why a HELO was refused, with the text of its answer: 40 bytes at most, which
# is what z/OS shows of it (ETAP592E).
REFUSALS = {
    'tls_required': 'TLS REQUIRED FOR SYSTEM {}',
    'tls_not_enabled': 'TLS NOT ENABLED FOR SYSTEM {}',
    'certificate_required': 'CERTIFICATE REQUIRED FOR SYSTEM {}',
    'certificate_mismatch': 'CERTIFICATE NOT OF SYSTEM {}',
}

_VERIFY = {9: 'client_not_yet', 10: 'client_expired',
           2: 'client_ca', 18: 'client_ca', 19: 'client_ca', 20: 'client_ca', 21: 'client_ca'}
_NOTHING_COMMON = ('NO_SHARED_CIPHER', 'UNSUPPORTED_PROTOCOL', 'VERSION_TOO_LOW',
                   'WRONG_VERSION_NUMBER', 'NO_PROTOCOLS_AVAILABLE', 'NO_SUITABLE_KEY_SHARE',
                   'NO_SHARED_SIGNATURE_ALGORITHMS', 'NO_SUITABLE_SIGNATURE_ALGORITHM',
                   'ALERT_PROTOCOL_VERSION', 'ALERT_HANDSHAKE_FAILURE')
_CERTIFICATE_ALERTS = ('ALERT_UNKNOWN_CA', 'ALERT_BAD_CERTIFICATE', 'ALERT_CERTIFICATE_',
                       'ALERT_UNSUPPORTED_CERTIFICATE', 'ALERT_ACCESS_DENIED')

_NO_CHECK_TIME = 0x200000               # X509_V_FLAG_NO_CHECK_TIME
_SHORT = {'commonName': 'CN', 'organizationName': 'O', 'organizationalUnitName': 'OU',
          'countryName': 'C', 'localityName': 'L', 'stateOrProvinceName': 'ST',
          'domainComponent': 'DC'}
MAX_TEXT = 200                          # of a subject or of a name, in the log and the API
EXPIRY_DAYS = 30
_EPOCH = datetime.datetime(1970, 1, 1)


class TlsFilesError(ValueError):
    """The PEM files do not serve.  Its text goes after "ETP2 TLS: "."""


def sort(first):
    """TLS, CLEAR or None (neither) by the first byte of a connection."""
    return _FIRST.get(first)


# -- certificates ------------------------------------------------------------------

def _plain(text):
    return ''.join(c if c.isprintable() else '?' for c in str(text))[:MAX_TEXT]


def names_of(decoded):
    """The names of a certificate (as getpeercert gives it): the DNS names of
    its SubjectAltName if it has any, else the last CN of its subject."""
    names = [value for kind, value in decoded.get('subjectAltName', ()) if kind == 'DNS']
    if not names:
        names = [value for rdn in decoded.get('subject', ()) for kind, value in rdn
                 if kind == 'commonName'][-1:]
    return tuple(names)


@dataclass(frozen=True)
class Certificate:
    """not_before and not_after: seconds since 1970, as time.time()."""
    subject: str
    names: tuple
    sha256: str
    not_before: float
    not_after: float

    def is_of(self, names):
        """Whether one of its names is one of `names`: whole, in upper case,
        ASCII only (upper() makes an S of some letters that are not one), and
        with no wildcards, for no "tls_names" has a '*'."""
        return any(name.isascii() and name.upper() in names for name in self.names)

    def describe(self, now):
        """For the API."""
        return {'subject': self.subject, 'names': [_plain(name) for name in self.names],
                'sha256': self.sha256, 'not_after': _iso(self.not_after),
                'days_left': days_left(self.not_after, now)}


def _iso(when):
    # Not fromtimestamp: on Windows it fails past the year 3000, and a
    # certificate with no end (RFC 5280) ends in 9999.
    return (_EPOCH + datetime.timedelta(seconds=when)).strftime('%Y-%m-%dT%H:%M:%SZ')


def _day(when):
    return _iso(when)[:10]


def days_left(when, now):
    """Whole days; negative once it has expired."""
    return int((when - now) // 86400)


def _subject(decoded):
    return _plain(', '.join(f'{_SHORT.get(kind, kind)}={value}'
                            for rdn in decoded.get('subject', ()) for kind, value in rdn))


def certificate_of(tls):
    """The Certificate that the other side of an SSLObject has shown, or None."""
    decoded, der = tls.getpeercert(), tls.getpeercert(True)
    if not decoded or not der:
        return None
    return Certificate(_subject(decoded), names_of(decoded), hashlib.sha256(der).hexdigest(),
                       ssl.cert_time_to_seconds(decoded['notBefore']),
                       ssl.cert_time_to_seconds(decoded['notAfter']))


@dataclass(frozen=True)
class Secured:
    """What a TLS connection has proved: certificate None, the client had none."""
    version: str
    cipher: str
    certificate: Certificate = None

    def describe(self):
        """The fields that the lines of the log add."""
        text = f'tls={self.version}/{self.cipher}'
        if self.certificate is None:
            return text + ' cert=-'
        names = ','.join(_plain(name) for name in self.certificate.names) or '-'
        return f'{text} cert={names} sha256={self.certificate.sha256}'


def refusal(name, system, secured):
    """The table of 114.7: (reason, text) when the HELO of system `name`, which
    came with this Secured (None: in clear), is refused; None when it is not."""
    mode, reason = getattr(system, 'tls', OFF), None
    if mode == OFF:
        if secured is not None:
            reason = 'tls_not_enabled'
    elif secured is None:
        if mode == REQUIRED:
            reason = 'tls_required'
    elif secured.certificate is None:
        if mode == REQUIRED:
            reason = 'certificate_required'
    elif not secured.certificate.is_of(getattr(system, 'tls_names', ()) or (name,)):
        reason = 'certificate_mismatch'
    return None if reason is None else (reason, REFUSALS[reason].format(name))


def failure(exc):
    """(why, detail) of the exception that ended a handshake; why, of FAILURES."""
    if isinstance(exc, ssl.SSLCertVerificationError):
        return _VERIFY.get(exc.verify_code, 'client_invalid'), _plain(exc.verify_message)
    if isinstance(exc, (ssl.SSLEOFError, ssl.SSLZeroReturnError)) or not isinstance(exc,
                                                                                    ssl.SSLError):
        return 'closed', ''
    said = str(exc.reason or '')
    if any(text in said for text in _CERTIFICATE_ALERTS):
        return 'server_refused', _plain(said)
    if any(text in said for text in _NOTHING_COMMON):
        return 'nothing_common', _plain(said)
    return ('closed' if 'UNEXPECTED_EOF' in said else 'other'), _plain(said)


# -- the three files ---------------------------------------------------------------

def _no_password(*_):
    raise TlsFilesError('ITS KEY IS ENCRYPTED: ETAPE CANNOT ASK FOR ITS PASSWORD')


def server_context(cert, key, client_ca):
    """The TLS of the listener.  CERT_OPTIONAL: a client with no certificate
    reaches its HELO, whose refusal z/OS shows; one whose certificate does not
    verify ends in the handshake.  Without the strict mode of X.509: the
    certificates that RACF makes need not have what it asks for."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.options |= ssl.OP_NO_RENEGOTIATION
    try:
        context.load_cert_chain(cert, key, password=_no_password)
    except ssl.SSLError as exc:
        if 'KEY_VALUES_MISMATCH' in str(exc.reason or ''):
            raise TlsFilesError(f'{key} IS NOT THE KEY OF {cert}') from None
        raise TlsFilesError(f'{cert} AND {key}: NOT A CERTIFICATE AND ITS KEY IN PEM '
                            f'({_plain(exc.reason or exc)})') from None
    except OSError as exc:
        raise TlsFilesError(f'{_unread(cert, key)}: {exc.strerror or exc}') from None
    except TlsFilesError as exc:
        raise TlsFilesError(f'{key}: {exc}') from None
    context.verify_mode = ssl.CERT_OPTIONAL
    context.verify_flags = ((context.verify_flags | ssl.VERIFY_X509_PARTIAL_CHAIN)
                            & ~ssl.VERIFY_X509_STRICT)
    try:
        context.load_verify_locations(client_ca)
    except ssl.SSLError as exc:
        raise TlsFilesError(f'{client_ca}: NO CERTIFICATE IN PEM '
                            f'({_plain(exc.reason or exc)})') from None
    except OSError as exc:
        raise TlsFilesError(f'{client_ca}: {exc.strerror or exc}') from None
    return context


def _open_to(path):
    """Who else reads this file, of those who are everybody; [] when that is
    not known.  A key of its group's (0640) is as root leaves it for a server
    that is another user."""
    try:
        if os.name == 'nt':
            return read_by_others(path)
        return ['every user'] if os.stat(path).st_mode & 0o004 else []
    except OSError:
        return []


def _unread(*paths):
    """The first of these files that cannot be read (load_cert_chain does not
    say which)."""
    for path in paths:
        try:
            with reading.open_read(path):
                pass
        except OSError:
            return path
    return paths[0]


def own_certificate(context, cert):
    """The Certificate of this server.  A context does not say what it has
    loaded: it shakes hands with a client that trusts the file itself, in
    memory, which also proves that the pair serves for a session."""
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client.check_hostname = False
    # In integers: the complement of a flag of ssl drops those it does not name.
    client.verify_flags = ((int(client.verify_flags) | ssl.VERIFY_X509_PARTIAL_CHAIN
                            | _NO_CHECK_TIME) & ~int(ssl.VERIFY_X509_STRICT))
    try:
        client.load_verify_locations(cert)
        there, back = ssl.MemoryBIO(), ssl.MemoryBIO()
        ends = [client.wrap_bio(back, there), context.wrap_bio(there, back, server_side=True)]
        for _ in range(8):
            waiting = False
            for end in ends:
                try:
                    end.do_handshake()
                except ssl.SSLWantReadError:
                    waiting = True
            if not waiting:
                break
        found = certificate_of(ends[0])
    except ssl.SSLError as exc:
        raise TlsFilesError(f'{cert} DOES NOT SERVE FOR A TLS SESSION '
                            f'({_plain(getattr(exc, "verify_message", None) or exc.reason or exc)})'
                            ) from None
    if found is None:
        raise TlsFilesError(f'{cert} DOES NOT SERVE FOR A TLS SESSION')
    return found


@dataclass(frozen=True)
class Loaded:
    """What the three files gave: authorities, (subject, not_after) of each CA."""
    context: object
    certificate: Certificate
    authorities: tuple


def load(files, now):
    """Loaded, or TlsFilesError: a file that is missing or is not one, a key
    of another certificate, a certificate of this server that has expired or
    whose first day has not come."""
    cert, key, client_ca = files
    context = server_context(cert, key, client_ca)
    certificate = own_certificate(context, cert)
    if certificate.not_after <= now:
        raise TlsFilesError(f'{cert} EXPIRED ON {_day(certificate.not_after)}')
    if certificate.not_before > now:
        raise TlsFilesError(f'{cert} IS NOT VALID UNTIL {_iso(certificate.not_before)}')
    authorities = tuple((_subject(one), ssl.cert_time_to_seconds(one['notAfter']))
                        for one in context.get_ca_certs())
    if not authorities:
        raise TlsFilesError(f'{client_ca}: NO CA CERTIFICATE IN IT')
    return Loaded(context, certificate, authorities)


# -- one connection ----------------------------------------------------------------

class Stream:
    """TLS in memory over a socket that does not block.  recv, recv_into and
    send are those of a socket: BlockingIOError, nothing now; no bytes, the
    end.  Only `fill` reads the socket, so that whoever reads this knows that
    all that came is taken: what select() does not see stays nowhere."""

    CHUNK = 65536
    KEPT = 65536        # bytes that the layer wrote and its client does not take

    def __init__(self, context, sock):
        self.incoming, self.outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
        self.tls = context.wrap_bio(self.incoming, self.outgoing, server_side=True)
        self.sock = sock
        self.unsent = b''               # the ciphertext that the socket has not taken
        self.came = 0                   # the ciphertext that came since its handshake
        self.secured = None             # Secured, once the handshake is done
        self.failed = False             # the handshake: only its alert is left to send
        self.starved = False            # what it writes waits for what the client sends
        # The listener's: the events that its session waits for, and those of
        # the socket that the selector watches for it.
        self.asked = self.watched = 0

    def wanted(self):
        """The events of the socket to wait for."""
        if self.unsent:
            # A client may ask for more of what the layer writes of its own
            # (a change of keys) and take none of it: it is not read until
            # it does.
            return selectors.EVENT_WRITE | (self.asked if self.outgoing.pending < self.KEPT else 0)
        return selectors.EVENT_READ if self.starved else self.asked

    def fill(self, room=None):
        """Take what the socket has, a chunk at most; whether it was a whole
        one, and there may be more.  Its end is noted in the layer.  room: a
        buffer to read into."""
        room = memoryview(bytearray(self.CHUNK)) if room is None else room
        count = self.sock.recv_into(room)
        self.starved = False
        self.came += count
        if count:
            self.incoming.write(room[:count])
        else:
            self.incoming.write_eof()
        return count == len(room)

    def handshake(self):
        """One more step with what has come; True once it is done.  The error
        of one that fails goes up with its alert on the way to the client."""
        try:
            self.tls.do_handshake()
        except ssl.SSLWantReadError:
            return False
        finally:
            self.flush()
        cipher = self.tls.cipher()
        self.secured = Secured(self.tls.version() or '?', cipher[0] if cipher else '?',
                               certificate_of(self.tls))
        self.came = 0
        return True

    def recv(self, count):
        return self._read(count)

    def recv_into(self, view):
        return self._read(len(view), view) or 0

    def _read(self, *args):
        try:
            return self.tls.read(*args)
        except ssl.SSLWantReadError:
            raise BlockingIOError from None
        except (ssl.SSLEOFError, ssl.SSLZeroReturnError):
            return b''                  # a FIN, with the notice of TLS or without it

    def holds(self):
        """Whether something that came is still in the layer."""
        return bool(self.incoming.pending or self.tls.pending())

    def send(self, view):
        """How many of these bytes were taken: all, or none (BlockingIOError)
        while the socket has not taken those before.  Taken is not sent: the
        ciphertext that the socket did not take is in `unsent`."""
        if not self.flush():
            raise BlockingIOError
        taken = 0
        try:
            while taken < len(view):
                taken += self.tls.write(view[taken:])
        except ssl.SSLWantReadError:    # its bytes, then this again
            self.starved = True
            if not taken:
                raise BlockingIOError from None
        finally:
            self.flush()
        return taken

    def flush(self):
        """Give the socket what the layer has written; True when it took it all."""
        while True:
            if not self.unsent:
                if not self.outgoing.pending:
                    return True
                self.unsent = memoryview(self.outgoing.read())
            try:
                count = self.sock.send(self.unsent)
            except (BlockingIOError, InterruptedError):
                return False
            self.unsent = self.unsent[count:] if count < len(self.unsent) else b''

    def goodbye(self):
        """The notice of the end, if the socket takes it now: nobody waits."""
        try:
            if self.secured is not None:
                try:
                    self.tls.unwrap()
                except ssl.SSLError:    # it waits for the client's, or was broken already
                    pass
            self.flush()
        except (OSError, ValueError):
            pass


# -- what the listener, the API, the metrics and the alerts share ------------------

class OneAMinute:
    """The lines of a kind that may come in a storm: the first of each key,
    and then one a minute with how many there were."""

    EVERY, KEYS = 60.0, 512

    def __init__(self, clock=time.monotonic):
        self.clock, self.lock = clock, threading.Lock()
        self.said = {}                  # key: [when, how many since]

    def ask(self, key):
        """None: not now, it is counted; else how many were not said since the
        last line.  With the table full, the new keys of a kind are one."""
        now = self.clock()
        with self.lock:
            if key not in self.said and len(self.said) >= self.KEYS:
                key = (key[0], *('*' for _ in key[1:]))
            entry = self.said.get(key)
            if entry is None:
                self.said[key] = [now, 0]
                return 0
            if now - entry[0] < self.EVERY:
                entry[1] += 1
                return None
            left, entry[0], entry[1] = entry[1], now, 0
            return left

    def rest(self):
        """[(key, how many)] of those whose minute has passed: a storm that
        ended says its count too.  A key with nothing left is forgotten."""
        now, out = self.clock(), []
        with self.lock:
            for key, entry in list(self.said.items()):
                if now - entry[0] >= self.EVERY:
                    if entry[1]:
                        out.append((key, entry[1]))
                        entry[0], entry[1] = now, 0
                    else:
                        del self.said[key]
        return out


def host_of(peer):
    """The address of a peer, an IPv4 one as such; '-' when it is not known."""
    try:
        address = ipaddress.ip_address(str(peer[0]).split('%')[0])
    except (TypeError, IndexError, ValueError):
        return '-'
    return str(getattr(address, 'ipv4_mapped', None) or address)


class Etp2Tls:
    """The TLS of the ETP2 listener of a server that names its systems: the
    router's (LibraryRouter.etp2_tls), which the listener, the sessions, the
    API, the metrics and the alerts ask."""

    TICK = 60.0
    WINDOW = 300.0                      # what "again and again" looks at (the alert)

    def __init__(self, router, files, clock=time.time, monotonic=time.monotonic):
        self.router, self.files = router, tuple(str(path) for path in files)
        self.clock, self.monotonic = clock, monotonic
        # Looked at before they are read: one that changes meanwhile is
        # another one for the next look.
        self.looked = self._look()
        self.loaded = load(self.files, clock())
        self.not_taken = None           # why those that changed are not used
        self.said = ()                  # (that, the day) of its last line
        self.lock = threading.Lock()
        self.handshakes = 0
        self.failures = dict.fromkeys(FAILURES, 0)
        self.refusals = {}              # {(system, reason): how many}
        self.last_refusal = {}          # {system: {'time', 'reason', 'peer'}}
        self.certificates = {}          # {system: Certificate}, of its last session
        self.troubles = {}              # {system or None: the times of its last ones}
        self.last_trouble = {}          # {system or None: the words of the last one}
        # The listener's, that counts both kinds in its own table: {(system,
        # TLS or CLEAR): its sessions}.
        self.sessions = dict
        self.lines = OneAMinute(monotonic)
        self.audited = OneAMinute(monotonic)
        self.greeted = set()
        self.warned = {}                # {what expires: the day it was said}
        self.key_open_to = ''           # who else reads the key, as it was said
        self.events = collections.deque(maxlen=64)      # of the audit journal, to be written
        self.woken, self.stopped = threading.Event(), False
        self.thread = None

    @property
    def context(self):
        return self.loaded.context

    @property
    def used(self):
        """The systems whose mode is not off."""
        return [name for name, system in self.router.systems.items()
                if getattr(system, 'tls', OFF) != OFF]

    # -- the listener's --

    def failed(self, peer, why, detail=''):
        """A handshake that ended: its count and, once a minute, its line."""
        with self.lock:
            self.failures[why] += 1
        system = self.system_at(peer)
        self._trouble(system, f'HANDSHAKE: {FAILURES[why]}', peer)
        left = self.lines.ask(('HANDSHAKE', host_of(peer), why))
        if left is not None:
            logging.warning('ETP2 TLS HANDSHAKE FAILED peer=%s reason=%s%s%s', _text(peer),
                            FAILURES[why], f' ({detail})' if detail else '', _more(left))

    def done(self):
        with self.lock:
            self.handshakes += 1

    def expired(self, secured):
        """Whether its certificate has expired: a session that is resumed
        brings the one that was verified when it began."""
        certificate = secured.certificate
        return certificate is not None and certificate.not_after <= self.clock()

    # -- the HELO's, from a worker --

    def refused(self, system, reason, text, peer, secured, device):
        with self.lock:
            key = system, reason
            self.refusals[key] = self.refusals.get(key, 0) + 1
        self._trouble(system, text, peer)
        if self.audited.ask((system, reason)) is not None:
            self._audit('TLS_REFUSED', system, device, peer, secured, reason=text)

    def accepted(self, system, secured, peer, device):
        """A session of `system` over TLS: its certificate is kept, and the
        first one since the start is audited."""
        with self.lock:
            if secured.certificate is not None:
                self.certificates[system] = secured.certificate
            first = system not in self.greeted
            self.greeted.add(system)
        if first:
            self._audit('TLS_SESSION', system, device, peer, secured)

    def _audit(self, kind, system, device, peer, secured, **more):
        """For the audit journal, which its thread writes: a HELO never waits
        for the folder of the first library, that may be another's."""
        if secured is not None:
            more['tls'] = f'{secured.version}/{secured.cipher}'
            if secured.certificate is not None:
                more['sha256'] = secured.certificate.sha256
        self.events.append((kind, dict(more, system=system, device=device, peer=_text(peer))))
        self.woken.set()

    def _write_events(self):
        while self.events:
            kind, fields = self.events.popleft()
            journal = self.router.audit
            if journal is not None:
                journal.event(kind, **fields)

    def _trouble(self, system, text, peer):
        with self.lock:
            times = self.troubles.setdefault(system, collections.deque(maxlen=1024))
            times.append(self.monotonic())
            self.last_trouble[system] = text
            if system is not None:
                self.last_refusal[system] = {'time': _iso(self.clock()), 'reason': text,
                                             'peer': _text(peer)}

    def system_at(self, peer):
        """The system that connects from this address, for a client that said
        no name: the one of its "addresses", the one whose last session came
        from there, or the only one that uses TLS, if where it comes from is
        not configured."""
        host, used = host_of(peer), self.used
        if host != '-':
            address = ipaddress.ip_address(host)
            for name in used:
                if any(address in network
                       for network in getattr(self.router.systems[name], 'addresses', ()) or ()):
                    return name
            for name in used:
                last = (self.router.seen(name) or {}).get('peer')
                if last and host_of((last.rpartition(':')[0],)) == host:
                    return name
        if len(used) == 1 and not getattr(self.router.systems[used[0]], 'addresses', ()):
            return used[0]
        return None

    # -- the API's, the metrics' and the alerts' --

    def recent(self, system, seconds=None):
        """How many refusals and failed handshakes of `system` (None: those of
        an address that is of none) there were in the last WINDOW seconds."""
        since = self.monotonic() - (self.WINDOW if seconds is None else seconds)
        with self.lock:
            return sum(1 for when in self.troubles.get(system, ()) if when >= since)

    def why(self, system):
        """The words of the last one of these."""
        with self.lock:
            return self.last_trouble.get(system, '')

    def dates(self):
        """(begins, ends) of its certificate and of the authorities, those of
        the last that ends: while one is changed for another there are two."""
        loaded = self.loaded
        return ((loaded.certificate.not_before, loaded.certificate.not_after),
                (0, max(ends for _, ends in loaded.authorities)))

    def describe(self):
        """The "etp2_tls" of GET /api/v1/systems."""
        now, loaded = self.clock(), self.loaded
        with self.lock:
            handshakes, failures = self.handshakes, sum(self.failures.values())
        return {'certificate': loaded.certificate.describe(now),
                'client_cas': [{'subject': subject, 'not_after': _iso(when),
                                'days_left': days_left(when, now)}
                               for subject, when in loaded.authorities],
                'handshakes': handshakes, 'handshakes_failed': failures,
                'not_taken': self.not_taken}

    def of_system(self, system):
        """What the row of a system adds: its certificate and its last refusal."""
        with self.lock:
            certificate, last = self.certificates.get(system), self.last_refusal.get(system)
        return {'certificate': certificate and certificate.describe(self.clock()),
                'tls_refused': last and dict(last)}

    # -- its thread --

    def start(self):
        self._tick()
        self.thread = threading.Thread(target=self._run, name='etape-etp2-tls', daemon=True)
        self.thread.start()
        return self

    def close(self):
        """What waits for the journal is written; a folder that does not
        answer does not hold the stop."""
        self.stopped = True
        self.woken.set()
        if self.thread is not None:
            self.thread.join(1.0)

    def _run(self):
        looked = self.monotonic()
        while not self.stopped:
            self.woken.wait(max(0.0, looked + self.TICK - self.monotonic()))
            self.woken.clear()
            try:
                self._write_events()
                if not self.stopped and self.monotonic() - looked >= self.TICK:
                    looked = self.monotonic()
                    self._tick()
            except Exception:
                logging.exception('ETAPE WARNING: ETP2 TLS: ITS FILES WERE NOT LOOKED AT')
        self._write_events()

    def _tick(self):
        self.reload()
        self._say_the_rest()
        self._say_what_expires()
        self._say_who_reads_the_key()

    def _look(self):
        """What tells that a file is another one: a link that changed too."""
        out = []
        for path in self.files:
            try:
                found = os.stat(path)
                out.append((found.st_ino, found.st_size, found.st_mtime_ns))
            except OSError as exc:
                out.append(type(exc).__name__)
        return tuple(out)

    def reload(self):
        """Take the files when they are not those that were loaded, for the
        connections to come.  While they do not serve, those that were loaded
        go on, and these are tried at each tick, said again when it is for
        another reason and once a day: what is wrong may be put right with no
        change of theirs (who may read the key, a program that has it open,
        the first day of a certificate)."""
        looked = self._look()
        if looked == self.looked:
            self.not_taken, self.said = None, ()
            return False
        try:
            loaded = load(self.files, self.clock())
        except TlsFilesError as exc:
            said = str(exc), _day(self.clock())
            if said != self.said:
                logging.warning('ETAPE WARNING: ETP2 TLS FILES CHANGED AND NOT TAKEN: %s: THOSE '
                                'BEFORE GO ON', exc)
            self.said, self.not_taken = said, self._without_folders(str(exc))
            return False
        self.looked, self.loaded = looked, loaded
        self.not_taken, self.said = None, ()
        logging.warning('ETP2 TLS FILES TAKEN AGAIN: %s UNTIL %s', loaded.certificate.subject,
                        _day(loaded.certificate.not_after))
        return True

    def _without_folders(self, text):
        """For who may see the API and not the folders of this machine."""
        for path in self.files:
            text = text.replace(path, os.path.basename(path))
        return text

    def _say_the_rest(self):
        for (_, host, why), count in self.lines.rest():
            logging.warning('ETP2 TLS HANDSHAKE FAILED peer=%s reason=%s: %d MORE', host,
                            FAILURES.get(why, why), count)

    def _say_what_expires(self):
        now, loaded = self.clock(), self.loaded
        with self.lock:
            known = dict(self.certificates)
        ends = {'CERTIFICATE': loaded.certificate.not_after}
        ends.update((f'CLIENT CA {subject}', when) for subject, when in loaded.authorities)
        ends.update((f'CERTIFICATE OF SYSTEM {name}', one.not_after)
                    for name, one in known.items())
        for what, when in ends.items():
            left = days_left(when, now)
            if left >= EXPIRY_DAYS or self.warned.get(what) == _day(now):
                continue
            self.warned[what] = _day(now)
            logging.warning('ETAPE WARNING: ETP2 TLS %s %s %s (%d DAYS)', what,
                            'EXPIRES' if when > now else 'EXPIRED', _day(when), left)


    def _say_who_reads_the_key(self):
        """It is only said: the server reads these files and changes none."""
        key = self.files[1]
        others = ', '.join(_open_to(key))
        if others and self.key_open_to != others:
            logging.warning('ETAPE WARNING: ETP2 TLS: %s CAN BE READ BY OTHER USERS OF THIS MACHINE '
                            '(%s)', key, others)
        self.key_open_to = others


def _more(left):
    return f' ({left} MORE SINCE THE LAST LINE)' if left else ''


def _text(peer):
    try:
        return f'{peer[0]}:{peer[1]}'
    except (TypeError, IndexError):
        return '-'
