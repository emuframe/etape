"""The delivery of one alert to one destination: a webhook or syslog (design
175.5).

sender(destination, cut) makes the Webhook or the Syslog of a Destination
(per_drive_alertconfig).  Its send(message) delivers one message, now, in the
thread that calls it: there is no thread of its own, no queue and no second
attempt here.  Who calls keeps the table of what is owed, and next_delay() says
how long it waits after a failure.  A sender is for one thread; its name,
target and confirms are for any.

A message is a dict with the fields of the body "etape" of the design: schema,
event_id, status, alert, key, severity, library, system, summary, details,
raised, resolved, sent, repeat, dropped and server (name, version, store_id).

send() gives True when the destination said that it has the message (the 2xx of
a webhook; a collector by TLS that ended its session after ours) and False when
nobody says it (UDP, TCP).  Anything else is an exception whose text can be
shown as it is, without a path of a url, a token, a key or a name of a file:

  Refused    the other side says no, or this side's files are wrong.  slow: only
             a person mends it, so it is not asked again soon; retry_after: the
             seconds that the receiver asked for, or None.
  Stopped    the event `cut` was set: nobody knows whether it arrived.
  OSError    anything else (Stopped is one too): it may pass.

Every wait has an end: WAIT seconds for each (a file, the look-up of a name, the
connection, TLS, each byte of the answer), TOTAL for the whole send, and TICK
after `cut` is set.  What the system never ends, a look-up or a folder that does
not answer, is left to a thread of its own, one at a time.

The files of a destination are read at each send, never before: one that is
wrong stops that destination only, and one that is mended is good at the next
attempt.  A certificate is always checked, a redirection is never followed, and
of an answer only its code is kept.
"""
import base64
import contextlib
import email.utils
import errno
import hashlib
import hmac
import http.client
import io
import json
import logging
import os
import queue
import random
import re
import selectors
import socket
import ssl
import threading
import time

from per_drive_access import read_by_others
from per_drive_alertconfig import FACILITIES, Secrets, _joined, read_secrets, webhook_address

TICK = 0.2                          # seconds between two looks at `cut`
WAIT = 10                           # seconds of one wait
TOTAL = 30                          # seconds of a send
LAST = 2                            # seconds for what comes after the delivery
SLOW = 300                          # seconds: the longest time between two attempts
ANSWER_LIMIT = 4096                 # bytes read of the body of an answer
UDP_LIMIT, STREAM_LIMIT = 480, 2048     # octets of a syslog message (RFC 5424, 6.1)
# 4xx that pass by themselves; any other, and a 3xx, waits for a person.
WILL_PASS = frozenset({408, 425, 429})
IN_PROGRESS = (0, errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EAGAIN)


class Refused(Exception):
    def __init__(self, text, slow=False, retry_after=None):
        super().__init__(text)
        self.slow, self.retry_after = slow, retry_after


class Failed(OSError):
    """An OSError with a text of this module."""


class Stopped(Failed):
    """`cut` was set."""


class _Late(Failed):
    """A wait that came to its end."""


def next_delay(failures, error=None, draw=random.random):
    """The seconds before the next attempt.  failures: how many in a row, 1 or
    more; error: the last.  The time that a receiver asks for is the one used;
    any other is up to a fifth shorter, by chance."""
    after = getattr(error, 'retry_after', None)
    if after is not None:
        return min(SLOW, max(1, after))
    slow = getattr(error, 'slow', False)
    return (SLOW if slow else min(SLOW, 2 ** min(failures - 1, 10))) * (1 - 0.2 * draw())


# -- what is sent --------------------------------------------------------------------

def _ascii(value):
    """Printable ASCII in one line."""
    text = str(value).encode('ascii', 'replace').decode('ascii')
    return ''.join(c if c.isprintable() else ' ' for c in text)


def webhook_body(message, form):
    """The JSON of a message.  form 'text': one line for a person, as the chats
    take it."""
    if form == 'text':
        label = message['severity'] if message['status'] == 'firing' else message['status']
        since = f', SINCE {message["raised"]}' if message['repeat'] else ''
        message = {'text': f'[{label.upper()}] {message["summary"]} '
                           f'({message["server"]["name"]}{since})'}
    return json.dumps(message, separators=(',', ':')).encode('ascii')


def _field(name, value):
    """name=value, as the tools that read a log take it."""
    if isinstance(value, bool):
        value = str(value).lower()
    elif isinstance(value, (list, tuple)):
        value = ','.join(map(str, value))
    value = _ascii(value)
    if not value or re.search(r'[\s"=\\]', value):
        value = '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'
    return f' {_ascii(name)}={value}'


def _word(value, most):
    """A field of the first part of a syslog message: no blank, or '-'."""
    return _ascii(value or '-').replace(' ', '_')[:most]


def syslog_message(message, facility, limit):
    """A message of RFC 5424, `limit` octets at most: its text and then its
    fields.  It is the text that is cut to make room for the fields, and what
    does not fit of the last ones (the details, the server) is not there."""
    severity = {'resolved': 5, 'alive': 6}.get(message['status']) or {
        'critical': 2, 'warning': 4}.get(message['severity'], 5)
    server = message['server']
    head = (f'<{FACILITIES[facility] * 8 + severity}>1 {_word(message["sent"], 32)} '
            f'{_word(server["name"], 255)} etape {os.getpid()} {_word(message["alert"], 32)} - ')
    fields = ''.join(_field(name, message[name]) for name in (
        'status', 'severity', 'key', 'library', 'system', 'raised', 'resolved', 'repeat', 'dropped',
        'event_id') if message[name])
    text = _ascii(message['summary'])
    room = max(3, limit - len(head) - len(fields))
    if len(text) > room:
        text = text[:room - 3] + '...'
    text = head + text + fields
    for name, value in (*message['details'].items(), ('version', server['version']),
                        ('store_id', server['store_id'])):
        more = '' if value is None else _field(name, value)
        if len(text) + len(more) <= limit:
            text += more
    return text[:limit].encode('ascii')


# -- the connection of a send --------------------------------------------------------

class _Reader(io.RawIOBase):
    def __init__(self, line):
        self._line = line

    def readable(self):
        return True

    def readinto(self, buffer):
        data = self._line.read(len(buffer))
        buffer[:len(data)] = data
        return len(data)


class _Line:
    """The connection of one send, and its limits.  Its socket waits TICK at
    most each time.  TLS is spoken in memory, so that it has the same waits
    and that each step of its end is seen (finish)."""

    def __init__(self, cut):
        self._cut, self._end = cut, time.monotonic() + TOTAL
        self._sock = self._session = None

    def turns(self, what):
        """One turn for each TICK of a wait; at its limit, an error."""
        limit = time.monotonic() + WAIT
        while True:
            now = time.monotonic()
            if self._cut.is_set():
                raise Stopped('the send was cut')
            if now >= self._end:
                raise _Late(f'not done in {TOTAL:g} s')
            if now >= limit:
                raise _Late(f'{what} in {WAIT:g} s')
            yield

    def until(self, operation, what):
        """operation(), of a socket, as many times as it takes."""
        for _ in self.turns(what):
            try:
                return operation()
            except TimeoutError as exc:
                if exc.errno is not None:               # the connection's own, not a TICK
                    raise

    def hasten(self):
        self._end = min(self._end, time.monotonic() + LAST)

    def connect(self, addresses):
        """To the first of what getaddrinfo() gave that takes it."""
        failure = Failed('the name of its host has no address')
        for family, kind, protocol, _, address in addresses:
            sock = socket.socket(family, kind, protocol)
            try:
                sock.setblocking(False)
                code = sock.connect_ex(address)
                if code in IN_PROGRESS:
                    self._connected(sock)
                    code = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                if code:
                    raise OSError(code, 'no connection')
                sock.settimeout(TICK)
                self._sock = sock
                return
            except OSError as exc:
                sock.close()
                failure = exc
        raise failure

    def _connected(self, sock):
        with selectors.DefaultSelector() as waiting:
            waiting.register(sock, selectors.EVENT_WRITE)
            for _ in self.turns('no connection'):
                if waiting.select(TICK):
                    return

    def secure(self, context, host):
        self._in, self._out = ssl.MemoryBIO(), ssl.MemoryBIO()
        self._session = context.wrap_bio(self._in, self._out, server_hostname=host)
        self._speak(self._session.do_handshake, 'no TLS session')

    def _speak(self, operation, what):
        """operation(), of the TLS session: what it has to say is sent, and
        what it waits for is received."""
        while True:
            try:
                return operation()
            except ssl.SSLWantReadError:
                pass
            finally:
                self._send(self._out.read(), what)
            data = self.until(lambda: self._sock.recv(65536), what)
            if data:
                self._in.write(data)
            else:
                self._in.write_eof()

    def _send(self, data, what):
        while data:
            data = data[self.until(lambda: self._sock.send(data), what):]

    def write(self, data):
        what = 'the message was not taken'
        if self._session is None:
            self._send(data, what)
            return
        while data:
            data = data[self._speak(lambda: self._session.write(data), what):]

    def read(self, size):
        """b'' at the end, in order or not."""
        if self._session is None:
            return self.until(lambda: self._sock.recv(size), 'no answer')
        try:
            return self._speak(lambda: self._session.read(size), 'no answer')
        except (ssl.SSLZeroReturnError, ssl.SSLEOFError):
            return b''

    def finish(self):
        """End it in order, and whether the other side did so too: then it had
        read all of it.  A cut here is a message that was not read, and with
        TLS 1.3 a session may be refused only now."""
        self.hasten()
        try:
            if self._session is None:
                self._sock.shutdown(socket.SHUT_WR)
            else:
                # It takes a refusal for an end: the read after it does not.
                with contextlib.suppress(ssl.SSLWantReadError):
                    self._session.unwrap()
                self._send(self._out.read(), 'no end')
            while self.read(65536):
                pass
        except _Late:
            return False
        return True

    def makefile(self, mode='rb'):
        return io.BufferedReader(_Reader(self), ANSWER_LIMIT)

    def close(self):
        if self._sock is not None:
            self._sock.close()


class _Aside:
    """What nothing can end, in a thread that is left to it.  While it is there
    no other begins: a folder that never answers costs one."""

    def __init__(self, name):
        self._name, self._thread, self._what = name, None, ''

    def run(self, work, line, what):
        if self._thread is not None and self._thread.is_alive():
            raise Failed(f'{self._what} yet')
        done = queue.SimpleQueue()

        def go():
            try:
                done.put((work(), None))
            except Exception as exc:
                done.put((None, exc))
        thread = threading.Thread(target=go, name=self._name, daemon=True)
        thread.start()
        self._thread, self._what = thread, what
        for _ in line.turns(what):
            with contextlib.suppress(queue.Empty):
                result, error = done.get(timeout=TICK)
                break
        thread.join()                                   # it is at its end
        if error is not None:
            raise error
        return result


# -- the files of a destination ------------------------------------------------------

def _named(exc):
    """What an error of the system is, without its text, which may have the
    name of a file."""
    return type(exc).__name__ if type(exc) is not OSError else errno.errorcode.get(exc.errno,
                                                                                   'OSError')


def _open_to(path):
    """Who else reads this file, of those who are everybody; [] when that is
    not known: its own read says why."""
    try:
        if os.name == 'nt':
            return read_by_others(path)
        return ['every user'] if os.stat(path).st_mode & 0o004 else []
    except OSError:
        return []


def _context(ca_file):
    """The TLS of a client: the certificates of the system, or only those of
    ca_file."""
    try:
        context = ssl.create_default_context(cafile=ca_file)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        return context
    except ssl.SSLError:
        failure = Refused('ca_file is not a file of certificates')
    except OSError as exc:
        failure = Failed(f'ca_file cannot be read: {_named(exc)}')
    raise failure


def _plain(exc):
    """The error that is shown for one of the system or of the libraries: the
    texts of theirs may have anything."""
    if isinstance(exc, ssl.SSLCertVerificationError):
        return Refused('its certificate is not accepted: '
                       + _ascii(exc.verify_message)[:120].rstrip('. '), slow=True)
    if isinstance(exc, ssl.SSLError):
        return Failed(f'TLS: {_ascii(exc.reason or type(exc).__name__)[:80]}')
    if isinstance(exc, (socket.gaierror, UnicodeError)):        # a part of it is too long
        return Failed('the name of its host was not found')
    if isinstance(exc, ConnectionRefusedError):
        return Failed('connection refused')
    # ENOTCONN: Linux, of a connection cut before its shutdown().
    if isinstance(exc, ConnectionError) or getattr(exc, 'errno', None) == errno.ENOTCONN:
        return Failed('the connection was cut')
    if isinstance(exc, http.client.HTTPException):
        return Failed('its answer is not HTTP')
    return Failed(_named(exc))


class _Sender:
    """target: the scheme, the host and the port, what may be shown of where it
    sends, or None while that is not known.  confirms: whether a delivery is
    one because the other side said so."""

    def __init__(self, destination, cut, clock=time.time):
        self.name, self.target, self.confirms = destination.name, None, True
        self._to, self._cut, self._clock = destination, cut, clock
        self._aside = _Aside(f'etape-alert-aside-{destination.name}')

    def send(self, message):
        line, failure = _Line(self._cut), None
        try:
            return self._deliver(line, message)
        except (Refused, Failed):
            raise
        except (OSError, http.client.HTTPException, ValueError, RuntimeError) as exc:
            failure = _plain(exc)
        finally:
            line.close()
        raise failure                                   # with nothing of the first one

    def _files(self, line, read):
        return self._aside.run(read, line, 'no answer from the folder of its files')

    def _connect(self, line, host, port, context, kind=socket.SOCK_STREAM):
        line.connect(self._aside.run(lambda: socket.getaddrinfo(host, port, type=kind), line,
                                     'no answer from the name service'))
        if context is not None:
            line.secure(context, host)


class Webhook(_Sender):
    """A POST of JSON for each message."""

    def __init__(self, destination, cut, clock=time.time):
        super().__init__(destination, cut, clock)
        self._said = []                 # who else reads its secrets_file, as the log has it
        if destination.url is not None:
            self.target = webhook_address(destination.url, destination.allow_http).target

    def _deliver(self, line, message):
        secrets, address, context = self._files(line, self._read)
        self.target = address.target
        data = webhook_body(message, self._to.format)
        self._connect(line, address.host, address.port, context)
        line.write(self._head(message, data, secrets, address) + data)
        with http.client.HTTPResponse(line, method='POST') as answer:
            answer.begin()
            # Its code has said it all; the rest is read so as not to cut it.
            line.hasten()
            with contextlib.suppress(OSError, http.client.HTTPException, ValueError):
                answer.read(ANSWER_LIMIT)
            if 200 <= answer.status < 300:
                return True
            raise self._refusal(answer)

    def _read(self):
        """(Secrets, Address, TLS context or None): all that is in files."""
        wrong = None
        try:
            secrets = self._secrets()
            if secrets.url is None and self._to.url is None:
                raise ValueError('it has no url')
            address = webhook_address(secrets.url or self._to.url, self._to.allow_http,
                                      secret=secrets.url is not None)
            if address.login and secrets.bearer_token:
                raise ValueError('a url with a user and a bearer_token: only one of them')
        except ValueError as exc:
            wrong = f'secrets_file: {exc}'
        if wrong is not None:
            raise Refused(wrong)
        if address.scheme == 'https':
            return secrets, address, _context(self._to.ca_file)
        if not address.local and (address.login or secrets.bearer_token):
            raise Refused('a token or a password is sent only by https')
        return secrets, address, None

    def _secrets(self):
        path = self._to.secrets_file
        if path is None:
            return Secrets()
        try:
            found = read_secrets(path)
        except OSError as exc:
            failure = Failed(f'secrets_file cannot be read: {_named(exc)}')
        else:
            self._say(_open_to(path))
            return found
        raise failure

    def _say(self, others):
        if others and others != self._said:
            logging.warning('ETAPE WARNING: ALERTS: THE SECRETS FILE OF %s CAN BE READ BY OTHER '
                            'USERS OF THIS MACHINE (%s): NARROW ITS ACCESS', self.name,
                            ', '.join(others))
        elif self._said and not others:
            logging.warning('ETAPE WARNING: ALERTS: THE SECRETS FILE OF %s IS NO LONGER READ BY '
                            'OTHER USERS', self.name)
        self._said = others

    def _head(self, message, data, secrets, address):
        lines = [f'POST {address.path} HTTP/1.1', f'Host: {address.named}',
                 'Content-Type: application/json', f'Content-Length: {len(data)}',
                 'Connection: close', f'User-Agent: ETAPE/{_ascii(message["server"]["version"])}',
                 f'X-ETAPE-Event: {_ascii(message["event_id"])}']
        if secrets.bearer_token:
            lines.append(f'Authorization: Bearer {secrets.bearer_token}')
        elif address.login:
            pair = base64.b64encode(address.login.encode('utf-8')).decode('ascii')
            lines.append(f'Authorization: Basic {pair}')
        if secrets.hmac_key:
            stamp = str(int(self._clock()))
            sign = hmac.new(secrets.hmac_key.encode('ascii'), stamp.encode('ascii') + b'.' + data,
                            hashlib.sha256)
            lines += [f'X-ETAPE-Timestamp: {stamp}', f'X-ETAPE-Signature: v1={sign.hexdigest()}']
        return '\r\n'.join((*lines, '', '')).encode('ascii')

    def _refusal(self, answer):
        status = answer.status
        text = f'HTTP {status}'
        if 300 <= status < 500 and status not in WILL_PASS:
            return Refused(text + (': a redirection is not followed' if status < 400 else ''),
                           slow=True)
        return Refused(text, retry_after=self._retry_after(answer.getheader('Retry-After') or ''))

    def _retry_after(self, text):
        """Seconds from now, of a number of them or of a date; or None."""
        if re.fullmatch(r'[0-9]{1,9}', text):
            return int(text)
        found = email.utils.parsedate_tz(text)
        try:
            return None if found is None else max(0, email.utils.mktime_tz(found) - self._clock())
        except (ValueError, OverflowError):             # of a year that is not one
            return None


class Syslog(_Sender):
    """A message of RFC 5424: a datagram, or a connection for each with the
    count of its octets (RFC 6587 and 5425)."""

    def __init__(self, destination, cut, clock=time.time):
        super().__init__(destination, cut, clock)
        self.target = f'{destination.transport}://{_joined(destination.host, destination.port)}'
        self.confirms = destination.transport == 'tls'

    def _deliver(self, line, message):
        to, context, kind, limit = self._to, None, socket.SOCK_STREAM, STREAM_LIMIT
        if to.transport == 'tls':
            context = self._files(line, lambda: _context(to.ca_file))
        elif to.transport == 'udp':
            kind, limit = socket.SOCK_DGRAM, UDP_LIMIT
        data = syslog_message(message, to.facility, limit)
        self._connect(line, to.host, to.port, context, kind)
        if to.transport == 'udp':
            line.write(data)
            return False
        line.write(b'%d ' % len(data) + data)
        return line.finish() and self.confirms


def sender(destination, cut, clock=time.time):
    """The Webhook or the Syslog of a Destination.  cut: the event that ends a
    send in course; clock: the time of a signature and of a Retry-After."""
    return {'webhook': Webhook, 'syslog': Syslog}[destination.type](destination, cut, clock)
