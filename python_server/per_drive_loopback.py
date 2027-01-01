"""Bounded ETP2 listener with one socket owner and isolated disk workers.

The selector thread is the only code that accepts, reads, writes or closes
sockets.  A complete request is detached from the selector while one of the
bounded workers executes the tape operation.  This preserves strict ordering
per drive without allowing a slow image operation to expire the other drives.
"""
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait as wait_futures
from per_drive_events import TRACED_COMMANDS

# Design 44 (D13): sixteen unit sessions and the control session.
MAX_SESSIONS = 17


def session_bound(unit_counts, controls=1):
    """P25 C4 (design 54.5): the sessions a server keeps, every configured
    unit of every library and the control session (0600).  Design 91a: one
    control session a system (controls)."""
    return sum(unit_counts) + controls
from dataclasses import dataclass, field, replace
import errno
import ipaddress
import logging
import os
import selectors
import socket
import sys
import time

import per_drive_meter as metering
from per_drive_progress import Beat, watched
from per_drive_protocol import (CONTROL_DEVICE, HEADER, HELO_PAYLOAD, MAX_PAYLOAD, VERSION, Decoder,
                                ProtocolError, helo_system)
from per_drive_ownership import unit_key
from per_drive_refusals import RefusalLimiter, say_hello_refused

# Design 91a (91.10): what the listener's selector can watch.  CPython's
# select() on Windows takes at most FD_SETSIZE = 512 sockets a list
# (selectmodule.c defines it before winsock2.h; measured 07-11 on 3.13.16:
# 512 sockets select, 513 raise "too many file descriptors in select()");
# the SelectSelector puts every session waiting to read in one list with
# the listener and the wake socket, so 510 sessions.  Elsewhere select()
# has the C library's FD_SETSIZE (1024 with glibc).
SELECT_FD_SETSIZE = 512 if sys.platform == 'win32' else 1024
LISTENER_SOCKETS = 2                # the listener and the wake socket
# With epoll/kqueue/poll the bound is the open-file limit: each session a
# socket and, mounted, its image; FILE_RESERVE for the ledgers, journals,
# logs and the management API (an estimate: no Linux server measured yet).
FILE_RESERVE = 64


def platform_session_limit(selector_class=None):
    """Design 91a: the most sessions this platform's DefaultSelector serves
    (None: no known limit).  A configuration of several systems above it is
    refused at the start (per_drive_config.check_session_limit)."""
    selector_class = selector_class or selectors.DefaultSelector
    if selector_class is selectors.SelectSelector:
        return SELECT_FD_SETSIZE - LISTENER_SOCKETS
    try:
        import resource
        soft, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
    except (ImportError, OSError, ValueError):
        return None
    if soft == resource.RLIM_INFINITY:
        return None
    return max(0, (soft - FILE_RESERVE) // 2)
from per_drive_service import DriveService, SystemRefused
from per_drive_store import StoreUnavailable
import per_drive_tls
import tcp_keepalive


@dataclass
class Connection:
    socket: object
    service: DriveService
    deadline: float
    decoder: Decoder = field(default_factory=Decoder)
    output: bytes = b''
    sent: int = 0
    retired: bool = False
    future: object = None
    peer_closed: bool = False
    trace_identity: object = None
    # P22 B (design 36.5): the command running (or whose answer is going
    # out) and, with CAP_PIPE, the WBAS that wait behind it (depth - 1).
    running: bytes = b''
    queued: list = field(default_factory=list)
    # D207: the running request's work, when it was last seen to move, when
    # the client last had a byte, and how many of its answer it has already.
    beat: Beat = field(default_factory=Beat)
    counted: int = 0
    moved: float = 0.0
    heard: float = 0.0
    early: int = 0
    preamble_pending: bool = False      # design 103: a door's preamble may come first
    # D227: whether it has a place in the table, which a HELO takes; when it
    # came; and its HELO, while every place is of another session.
    seated: bool = False
    since: float = 0.0
    held: object = None
    # Design 175: where it counts; when the request that runs, or the end of
    # the session, began (0: none does); whether its HELO was accepted and it
    # has a volume mounted, as z/OS was answered; and why it ends.
    meter: metering.Meter = field(default_factory=metering.Meter)
    begun: float = 0.0
    opened: bool = False
    mounted: bool = False
    why: str = ''
    # Design 114, only on a listener with TLS: whether its first byte is still
    # to be looked at; and its TLS (per_drive_tls.Stream), None in clear.
    unsorted: bool = False
    tls: object = None


# D207 (design 152): the driver gives an exchange up after 60 s without a
# byte of its answer.  One that takes longer, while its work moves, is given
# these one at a time: every answer begins with them.
ANSWER_START = HEADER.pack(b'ETP2', VERSION, 1, 0, 0, 0, bytes(16), 0, 0, bytes(4))[:8]
ALIVE_EVERY = 45.0
ALIVE_MOVED = 10.0          # its work moved so lately

PREAMBLE_MAGIC = b'ETPD'
PREAMBLE_SIZE = 24


def _loopback(peer):
    try:
        return ipaddress.ip_address(peer[0]).is_loopback
    except (ValueError, TypeError, IndexError):
        return False


def decode_preamble(raw):
    """Design 103: per_drive_door's preamble (its decode_preamble, kept
    here so that the server does not import the door); a bad one is a
    protocol error, the connection fails as for a bad frame."""
    import struct as _struct
    if len(raw) != PREAMBLE_SIZE:
        raise ProtocolError('Short door preamble')
    magic, version, family, port, address = _struct.unpack('!4sBBH16s', raw)
    if magic != PREAMBLE_MAGIC or version != 1 or family not in (4, 6):
        raise ProtocolError('Invalid door preamble')
    host = str(ipaddress.ip_address(address[:4] if family == 4 else address))
    return host, port


@dataclass(frozen=True)
class PendingClose:
    socket: object
    descriptor: int
    errno: object


@dataclass(frozen=True)
class PendingRetirement:
    service: object
    error_type: str


class DriveSocketServer:
    def __init__(self, store, address, timeout=5.0, quantum=65536, keep_idle=False,
                 max_sessions=MAX_SESSIONS,
                 event_sink=None, keepalive=tcp_keepalive.DEFAULT, frame_timeout=None,
                 retransmit=None, door_preamble=False):
        # Design 103 (phase 1): a door (per_drive_door) opens each stream
        # with the client's address; taken only with this and only from
        # the loopback, where the door runs.
        self.door_preamble = door_preamble
        if timeout <= 0 or not 1 <= quantum <= 65536:
            raise ValueError('Invalid loopback transport bounds')
        if frame_timeout is not None and frame_timeout <= 0:
            raise ValueError('Invalid frame timeout')
        self.store, self.timeout, self.quantum = store, timeout, quantum
        # D41 (issue #233): a request being received is kept while its
        # bytes keep coming, each chunk renewing the deadline; it ends
        # after frame_timeout seconds without any.  The device waits its
        # MIH (3 minutes for these tapes) for an I/O; a link that pauses
        # 16 s mid-frame (P5DEV297, JOB04440) must not fail the job.  A
        # peer gone without FIN or RST is the keepalive's (D33).
        self.frame_timeout = timeout if frame_timeout is None else frame_timeout
        self.keep_idle = keep_idle
        # D33 (issue #185): a peer gone without FIN or RST is an error on
        # its socket within ~90 s (tcp_keepalive: with a retransmission limit
        # Linux waits that limit instead), so its session retires as after a
        # reset.
        self.keepalive = keepalive
        # 01-11 (QJ): how long unacknowledged data is retransmitted before
        # a session fails (tcp_keepalive.retransmit); None, the system's.
        self.retransmit = retransmit
        # D33: with no place for a newcomer the listener is out of the selector
        # (it stays readable while a client waits: select never slept).
        self._listener_paused = False
        # D130 (#404): a failed accept() fails that connection, never the
        # listener; after one for lack of resources (EMFILE...) the listener
        # rests ACCEPT_PAUSE seconds out of the selector.
        self.accept_errors = 0
        self._accept_resume = 0.0
        self._accept_burst = 0              # failures since the last line said
        self._accept_said = None            # monotonic time of that line
        self.max_sessions = max_sessions        # P25 C4: the configured units + 1
        # Design 114: the TLS of this port (per_drive_tls.Etp2Tls), None in
        # clear, and what its handshakes took of this pass of the selector.
        self.tls = getattr(store, 'etp2_tls', None)
        self.hands, self.again = 0.0, False
        self.clear_lines = per_drive_tls.OneAMinute()
        if self.tls is not None:
            if door_preamble:
                raise ValueError('TLS on the ETP2 port does not take the preamble of a door')
            self.NEWCOMERS = self._tls_newcomers(max_sessions)
            self.NEWCOMER_GRACE = self.TLS_NEWCOMER_GRACE
            self.room = memoryview(bytearray(per_drive_tls.Stream.CHUNK))
            self.tls.sessions = self._opened
        self.event_sink = event_sink
        self.refused = RefusalLimiter(say_hello_refused)    # D272
        self.diagnostic_errors = 0
        self.selector = selectors.DefaultSelector()
        # D227: select() on Windows may have no room for the newcomers beside
        # every seat: then they are not in the selector, run() tries them at
        # each pass.  Their sockets, with (Connection, the events waited for).
        self.newcomers_polled = (
            isinstance(self.selector, selectors.SelectSelector)
            and max_sessions + self.NEWCOMERS > SELECT_FD_SETSIZE - LISTENER_SOCKETS)
        self.polled = {}
        self.listener = socket.socket()
        # T81: workers wake the selector when a request completes. Without
        # this the response waited for the 50 ms select timeout (~60-75 ms
        # per 500 KB batch, ~7 MB/s). Never carries data; only a nudge.
        self._wake_r, self._wake_w = socket.socketpair()
        try:
            self._wake_r.setblocking(False)
            self._wake_w.setblocking(False)
            if os.name == 'posix' and sys.platform != 'cygwin':
                # Linux: the connections this port's last server closed
                # first stay in TIME_WAIT for 60 s, and without SO_REUSEADDR
                # bind() refuses the port while they last (EADDRINUSE).  A
                # node's restart in place, or its take-back of a hand-over,
                # binds the same port at once: three refusals and the node
                # gave up.  With it a port another socket listens on is
                # still refused.  As asyncio does for the door on POSIX;
                # never on Windows, where SO_REUSEADDR lets a second socket
                # take a port already listened on, and a TIME_WAIT never
                # held a bind back.
                self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.listener.bind(address)
            self.listener.listen(max_sessions)
            self.listener.setblocking(False)
            self.selector.register(self.listener, selectors.EVENT_READ)
            self.selector.register(self._wake_r, selectors.EVENT_READ)
        except BaseException:
            self.listener.close()
            self._wake_r.close()
            self._wake_w.close()
            self.selector.close()
            raise
        self.address = self.listener.getsockname()
        self.connections = {}
        self.meters = getattr(store, 'meters', None) or metering.Meters()
        self.errors = []
        self.connection_errors = []
        self.closed = False
        self.pending_closes = []
        self.pending_retirements = []
        # A failed retirement fences its known drive, not every successor.
        # Unknown ownership and listener failures remain global failures.
        self.quarantined_devices = set()
        self.accepting = True
        # There can be at most one request per accepted drive session and at
        # most max_sessions accepted sessions, and as many again whose peer
        # is gone and whose request has not ended (peer_closed).  Workers
        # never touch sockets.
        self.executor = ThreadPoolExecutor(max_workers=2 * max_sessions,
                                           thread_name_prefix='etape-drive')
        # Design 145.1 (R5): the services the orderly stop left running.
        self.stuck = []
        # D201 (design 145.1): the sessions being closed, (Connection,
        # its future).  A close reads and writes the volume's ledger and image;
        # done here, in the thread of every session, a folder that did not
        # answer stopped the units of every library.
        self.retiring = []
        self.retirer = ThreadPoolExecutor(max_workers=max_sessions,
                                          thread_name_prefix='etape-retire')

    def _observe(self, connection, event, **detail):
        if self.event_sink is not None and connection.trace_identity is not None:
            try:
                self.event_sink.emit(connection.trace_identity, event, **detail)
            except Exception:
                # Diagnostic failure must not alter transport/tape result.
                self.diagnostic_errors += 1

    def _count(self, add, *args):
        """Every count is made here (design 175.1): one that fails is counted
        itself and changes neither the answer nor the session."""
        try:
            add(*args)
        except Exception:
            self.meters.errors += 1

    def _answered(self, connection, status):
        """The request that ran has ended with this status: what its work
        gave, though its client is gone, or NO_ANSWER.  An accepted HELO
        begins its session, and is the first request of it."""
        begun, connection.begun = connection.begun, 0.0
        if not begun:
            return                          # counted already
        seconds, command = time.perf_counter() - begun, connection.running
        if command == b'HELO' and not status:
            service = connection.service
            connection.meter = self.meters.of(service.system, service.store)
            connection.opened = True
            connection.meter.begin()
        connection.meter.done(command, status, seconds, connection.beat)
        if status:
            return
        use = getattr(connection.service, 'use', None)          # design 190
        if use is not None:
            use.moved(command, connection.beat.size, connection.beat.blocks, time.time())
        if command == b'MNTS' and not connection.mounted:
            connection.mounted = True
            connection.meter.mounted()
        elif command == b'UMNT' and connection.mounted:
            connection.mounted = False
            connection.meter.unmounted()

    def _ended(self, connection):
        """A session has ended, with what it had mounted.  The router keeps
        how: the alerts ask it."""
        if not connection.opened:
            return
        connection.opened, connection.begun = False, time.perf_counter()
        service = connection.service
        note_end = getattr(self.store, 'note_end', None)
        if note_end is not None:
            note_end(service.system, service.device, connection.why)
        connection.meter.end(connection.why)
        if connection.mounted:
            connection.meter.unmounted(lost=True)

    def running(self):
        """{library: (the requests that run now, for how many seconds the
        oldest has)}, for the thread of the metrics.  The end of a session is
        one more: it writes the ledger of its volume.  '' is what is of no
        library.  With no lock: it reads what is there at that moment."""
        out = {library: (0, 0.0) for _, library, _ in self.meters.rows()}
        busy = [c for c, _ in list(self.retiring)] + list(self.connections.values())
        now = time.perf_counter()
        for connection in busy:
            begun, library = connection.begun, connection.meter.library
            if begun:
                count, oldest = out[library]
                out[library] = count + 1, max(oldest, now - begun)
        return out

    def busy(self):
        """{(system, device): (the request that runs now, or END: its session
        ends, and for how many seconds)}, as running() and for the API."""
        out, now = {}, time.perf_counter()
        for connection in [c for c, _ in list(self.retiring)] + list(self.connections.values()):
            begun, service = connection.begun, connection.service
            if begun and service.device is not None:
                command = 'END' if connection.retired else connection.running.decode('ascii')
                out[getattr(service, 'system', None), service.device] = command, now - begun
        return out

    # D227: max_sessions bounds the sessions, which begin with a HELO.  A
    # connection is read before it has a place in that table, for only its
    # HELO says that it is the successor of a session that has one: with the
    # table full of sessions of a dead path nobody would come back.  At most
    # NEWCOMERS wait so (their files come out of FILE_RESERVE).  With all of
    # them taken, the oldest that has had NEWCOMER_GRACE seconds to say its
    # HELO, or that waits for a place, leaves its own to the next client.
    NEWCOMERS = 8
    NEWCOMER_GRACE = 1.0

    def _seats(self):
        """The places taken: not those of the sessions that are leaving
        (design 145.1, R4: with a library's folder hung, its units would fill
        the table and no unit of any library could come back)."""
        return sum(1 for c in self.connections.values() if c.seated and not c.peer_closed)

    def _newcomers(self):
        """The connections without a place, the oldest first."""
        return [c for c in self.connections.values() if not c.seated and not c.peer_closed]

    def _gives_way(self, newcomers):
        """The newcomer that leaves its place to another client, or None."""
        oldest = next((c for c in newcomers if c.future is None), None)
        if oldest is None or time.monotonic() - oldest.since < self.NEWCOMER_GRACE:
            return None
        return oldest

    def _room_for_newcomer(self):
        newcomers = self._newcomers()
        return len(newcomers) < self.NEWCOMERS or self._gives_way(newcomers) is not None

    def _watch(self, connection, events):
        """Wait for these events of its socket."""
        sock, tls = connection.socket, connection.tls
        if tls is not None:
            tls.asked = events
            events = tls.watched = tls.wanted()
        if self.newcomers_polled and not connection.seated:
            self.polled[sock] = connection, events
            return
        self.polled.pop(sock, None)
        try:
            self.selector.modify(sock, events, connection)
        except KeyError:
            self.selector.register(sock, events, connection)

    def _seat_the_held(self):
        """D227: the HELOs that wait for a place, tried again: a session has
        ended, or it is the successor of one that began meanwhile."""
        for connection in [c for c in self.connections.values() if c.held is not None]:
            frame, connection.held = connection.held, None
            try:
                self._submit(connection, frame)
            except (ProtocolError, OSError):
                self._drop(connection)

    def _pace_listener(self):
        """D33: watch the listener only while a client can be admitted.
        One more waits in the listen backlog; meanwhile the selector sleeps
        its 50 ms."""
        if not self.accepting:
            return
        # D130: and while it rests after an accept() that failed for lack
        # of resources (a pending connection keeps it readable).
        full = time.monotonic() < self._accept_resume or not self._room_for_newcomer()
        if full and not self._listener_paused:
            self.selector.unregister(self.listener)
            self._listener_paused = True
        elif not full and self._listener_paused:
            self.selector.register(self.listener, selectors.EVENT_READ)
            self._listener_paused = False

    # D130 (#404): errnos of accept() that say the process or the system
    # lacks a resource; the listener rests this long before the next try.
    # Any other is the failure of that one connection (Linux hands accept()
    # the pending network error of the new connection: accept(2)).
    ACCEPT_RESOURCE_ERRNOS = frozenset(
        getattr(errno, name) for name in ('EMFILE', 'ENFILE', 'ENOBUFS', 'ENOMEM', 'WSAEMFILE')
        if hasattr(errno, name))
    ACCEPT_PAUSE = 1.0
    ACCEPT_REPORT = 60.0                # seconds between two lines of one burst

    def _accept_failed(self, exc):
        """D130 (#404): an OSError out of listener.accept() is counted and
        said once a burst (the first, then at most every ACCEPT_REPORT
        seconds); the established sessions are served meanwhile.  For lack
        of resources the listener rests ACCEPT_PAUSE seconds, else it is
        tried again at the next select."""
        self.accept_errors += 1
        self._accept_burst += 1
        now = time.monotonic()
        starved = exc.errno in self.ACCEPT_RESOURCE_ERRNOS
        if starved:
            self._accept_resume = now + self.ACCEPT_PAUSE
        if self._accept_said is None or now - self._accept_said >= self.ACCEPT_REPORT:
            logging.warning('ETAPE listener: accept() failed %d time(s) (%s: %s)%s; the %d '
                            'established sessions are still served',
                            self._accept_burst, type(exc).__name__, exc,
                            f', new sessions wait {self.ACCEPT_PAUSE:g} s' if starved else '',
                            len(self.connections))
            self._accept_said, self._accept_burst = now, 0

    def _accept_recovered(self):
        """D130: the first accept() that works after a burst says so."""
        if self._accept_said is None:
            return
        logging.warning('ETAPE listener: accept() works again (%d more failure(s) since the '
                        'last line)', self._accept_burst)
        self._accept_said, self._accept_burst = None, 0

    def _admit_socket(self, sock, peer):
        """A new connection's session: its socket options and its place in
        the selector (D130: a failure here closes that socket only)."""
        sock.setblocking(False)
        if self.keepalive is not None:
            try:
                tcp_keepalive.enable(sock, self.keepalive)
            except OSError:
                pass                            # served all the same
        if self.retransmit is not None:
            try:
                tcp_keepalive.retransmit(sock, self.retransmit)
            except OSError:
                pass                            # served all the same
        now = time.monotonic()
        connection = Connection(
            sock,
            DriveService(self.store, self.timeout),
            now + self.timeout,
            since=now,
            meter=self.meters.unknown,
        )
        # Design 91a: the address a system's HELO came
        # from (GET /api/v1/systems); design 91.18: and,
        # for a system with "addresses", its HELO's check.
        connection.service.peer = peer
        connection.service.refused = self.refused
        connection.preamble_pending = (
            self.door_preamble and _loopback(peer))   # design 103
        if self.tls is not None:
            connection.unsorted = True
            connection.decoder.limit = HELO_PAYLOAD
        self.connections[sock] = connection
        try:
            self._watch(connection, selectors.EVENT_READ)
        except BaseException:
            self.connections.pop(sock, None)
            raise

    def _stop_admission(self, descriptor=None):
        if self.accepting:
            self.accepting = False
            try:
                self.selector.unregister(self.listener if descriptor is None else descriptor)
            except (KeyError, OSError, ValueError):
                pass

    def _quarantine(self, device):
        # Design 44: a fenced control session fences only itself.  Design 51
        # (step 2): so does any known device number, whatever the configured
        # units; only an unknown one (no device yet) stops admission.
        # Design 91a: a unit of a system is (system, device): its fence
        # never reaches another system's unit of the same number.
        if type(device) is int and 0 <= device <= 0xffff:
            self.quarantined_devices.add(device)
        elif (isinstance(device, tuple) and len(device) == 2 and isinstance(device[0], str)
              and type(device[1]) is int and 0 <= device[1] <= 0xffff):
            self.quarantined_devices.add(device)
        else:
            self._stop_admission()

    @staticmethod
    def _service_key(service):
        """Design 91a: the unit key of a session (its device, or (system,
        device) once its HELO named a system)."""
        device = service.device
        system = getattr(service, 'system', None)
        return device if system is None or device is None else unit_key(system, device)

    @staticmethod
    def _unit_name(service):
        system = getattr(service, 'system', None)
        number = '????' if service.device is None else f'{service.device:04X}'
        return f'{system}:{number}' if system else number

    def _helo_key(self, frame):
        """Design 91a: the unit key a HELO asks for: (system, device) when
        the server names systems and the HELO names one, else its device."""
        systems = getattr(self.store, 'systems', None)      # a LibraryRouter's
        system = helo_system(frame) if isinstance(systems, dict) and systems else None
        return unit_key(system, frame.device)

    def _close_socket(self, sock, device=None):
        # Capture identity before close: Python may invalidate fileno on error.
        descriptor = sock.fileno()
        try:
            sock.close()
        except OSError as exc:
            self.pending_closes.append(PendingClose(sock, descriptor, exc.errno))
            # Keep the exact descriptor retained; do not close a possibly
            # reused integer.  Only an unowned/listener failure is global.
            if device is None:
                self._stop_admission(descriptor if sock is self.listener else None)
            else:
                self._quarantine(device)
            # Never retry os.close(descriptor): the number could be reused.

    @property
    def drained(self):
        return (self.closed and not self.connections and not self.retiring
                and not self.pending_closes and not self.pending_retirements)

    def _drop(self, connection, why=metering.UNSAID):
        """End a session.  Here only what is of the socket and of memory: its
        unit is marked as retiring (a successor's HELO waits for it, in its
        worker) and the socket is closed.  What it had mounted is retired in
        a worker of its own (D201), and _finish_retirements takes the result.
        why: for the metrics, unless it was already leaving for another."""
        if connection.retired:
            return
        if connection.future is not None:
            raise RuntimeError('Cannot retire a service while its request is running')
        self._observe(connection, 'backend_transport_closed', bytes=connection.sent)
        connection.why = connection.why or why
        self._count(self._ended, connection)
        connection.retired = True
        sock = connection.socket
        if connection.tls is not None:
            self._end_tls(connection, why)
        self.polled.pop(sock, None)
        try:
            try:
                self.selector.unregister(sock)
            except KeyError:
                # A complete request is deliberately unregistered while its
                # worker runs.  Completion may reject it before re-registering.
                pass
        finally:
            self.connections.pop(sock, None)
            try:
                if getattr(connection.service, 'token', None) is None:
                    # No session in the store: nothing to wait for.
                    self._retired(connection, self._close_service(connection.service))
                else:
                    self._mark_retiring(connection)
                    future = self.retirer.submit(self._close_service, connection.service)
                    self.retiring.append((connection, future))
                    future.add_done_callback(self._wake)
            finally:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                # Design 91a: a close in doubt fences this session's unit key
                # ((system, device) for a system's), as its other fences.
                self._close_socket(sock, self._service_key(connection.service))

    def _mark_retiring(self, connection):
        """The unit retires from now: a HELO read after this one waits for it
        (open_session), never DEVICE IN USE."""
        try:
            connection.service.begin_retirement()
        except Exception as exc:
            connection.service.retirement_error = type(exc).__name__
            if isinstance(exc, StoreUnavailable):
                self._stop_admission()

    @staticmethod
    def _close_service(service):
        """In its worker: (the retirement's error or None, whether it is the
        whole store's)."""
        error, shared = getattr(service, 'retirement_error', None), False
        try:
            service.close()
        except Exception as exc:
            error, shared = type(exc).__name__, isinstance(exc, StoreUnavailable)
        return error, shared

    def _retired(self, connection, result):
        """In the selector's thread: a failed retirement fences its unit, or
        the admission when it was the store's."""
        error, shared = result
        if error is None:
            return
        self.pending_retirements.append(PendingRetirement(connection.service, error))
        if shared:
            self._stop_admission()
        else:
            self._quarantine(self._service_key(connection.service))

    def _finish_retirements(self):
        """Take the retirements that ended."""
        ended = [item for item in self.retiring if item[1].done()]
        for item in ended:
            connection, future = item
            result = future.result()
            self.retiring.remove(item)
            self._retired(connection, result)

    @staticmethod
    def _may_queue(connection):
        """P22 B (design 36.5): CAP_PIPE lets WBAS wait behind a WBAS, up to
        the session's depth in all."""
        depth = getattr(connection.service, 'pipe', 0) or 0
        return (connection.decoder.pipeline and connection.running == b'WBAS'
                and len(connection.queued) < depth - 1)

    def _admit(self, connection, frame):
        """One complete request: run it now or, with CAP_PIPE, let a WBAS
        wait behind the WBAS that runs or whose answer is going out.  Any
        other request before an answer, or one beyond the depth, is a
        protocol error, as before."""
        if connection.future is None and not connection.queued and not connection.output:
            self._submit(connection, frame)
            return
        if not self._may_queue(connection) or frame.command != b'WBAS':
            raise ProtocolError('Request already running')
        connection.queued.append(frame)

    def _submit(self, connection, frame):
        """Run one complete request while retaining transport observation."""
        if connection.future is not None:
            raise ProtocolError('Request already running')
        connection.running = frame.command
        if self.event_sink is not None:
            connection.trace_identity = (replace(frame, payload=b'')
                if frame.command in TRACED_COMMANDS else None)
            self._observe(connection, 'backend_received', bytes=len(frame.payload))
        if (frame.command == b'HELO' and connection.service.token is None
                and (not self.accepting
                     or self._helo_key(frame) in self.quarantined_devices)
                # Design 114: with TLS, who it is comes first here too; its
                # worker refuses it.
                and not (self.tls is not None and self._helo_refused(connection, frame))):
            frame.validate()
            if frame.response or connection.service.closed:
                raise ProtocolError('Invalid quarantined handshake')
            key = self._helo_key(frame)
            if isinstance(key, tuple):
                # Design 91a: its system before its device (_service_key).
                connection.service.system = key[0]
            connection.service.device = frame.device
            connection.service.close_after_response = True
            connection.output = replace(
                frame, response=True, status=4, payload=b'RECOVERY REQUIRED'
            ).encode()
            connection.sent = 0
            self._count(connection.meter.done, b'HELO', 4, 0.0, connection.beat)
            self._watch(connection, selectors.EVENT_WRITE)
            return
        if (frame.command == b'HELO' and connection.service.token is None
                and not self._helo_refused(connection, frame)):
            self._supersede(connection, frame)
            if self._seats() >= self.max_sessions:
                # D227: the successor of nobody, with the table full: it waits
                # for a session to end (_seat_the_held), as it always did.
                connection.held, connection.deadline = frame, float('inf')
                return
            connection.seated, connection.decoder.limit = True, MAX_PAYLOAD
        # Keep observing readability while the worker owns the request.  EOF
        # is transport state, not cancellation of an accepted image action.
        self._watch(connection, selectors.EVENT_READ)
        connection.deadline = float('inf')
        connection.beat, connection.counted, connection.early = Beat(), 0, 0
        connection.heard = connection.moved = time.monotonic()
        connection.begun = time.perf_counter()
        connection.future = self.executor.submit(self._work, connection.service, frame,
                                                 connection.beat)
        connection.future.add_done_callback(self._wake)

    @staticmethod
    def _work(service, frame, beat):
        with watched(beat):
            return service.handle(frame)

    def _say_it_goes_on(self, connection, now):
        """D207: a byte of the answer to a client that has waited ALIVE_EVERY
        for one, while the work of its request moves.  A HELO never waits
        like that: its client is not known yet."""
        if connection.beat.count != connection.counted:
            connection.counted, connection.moved = connection.beat.count, now
        if (now - connection.heard < ALIVE_EVERY or now - connection.moved > ALIVE_MOVED
                or connection.early == len(ANSWER_START) or connection.peer_closed
                or connection.running == b'HELO'):
            return
        try:
            sent = (connection.tls or connection.socket).send(
                ANSWER_START[connection.early:connection.early + 1])
        except OSError:
            return                          # its reading side says what happened
        if connection.tls is not None and connection.tls.unsent:
            self._watch(connection, connection.tls.asked)
        connection.early += sent
        self._count(connection.meter.went, sent)
        connection.heard = now
        logging.info('ETP2 %s device=%s goes on: its answer has waited %.0f s',
                     connection.running.decode('ascii', 'replace'),
                     self._unit_name(connection.service), ALIVE_EVERY * connection.early)

    def _helo_refused(self, connection, frame):
        """D136 (design 114.3): True when the worker will refuse this HELO
        for what it carries: no capability word, or its identity (design
        91a/91.18: no system, an unknown one, or an address that is not of
        the system it names; design 114: how it came, or its certificate).
        A HELO that will be refused changes nothing, so it never supersedes
        the live session of the unit it names; the worker repeats the check
        and answers it."""
        if len(frame.payload) != 4:
            return True
        systems = getattr(self.store, 'systems', None)      # a LibraryRouter's
        if not isinstance(systems, dict) or not systems:
            return False
        service = connection.service
        requested = int.from_bytes(frame.payload, 'big')
        try:
            service._helo_system(frame, requested, systems,
                                 getattr(service, 'peer', None),
                                 getattr(service, 'secured', None))
        except SystemRefused:
            return True
        return False

    # Design 103 (phase 1): how long a superseding HELO waits for the old
    # session of its unit to retire (one running request finishes first).
    SUPERSEDE_WAIT = 15.0

    def _supersede(self, connection, frame):
        """Design 103, phase 1 (HA103 4.3; measured in HA0-B): a HELO for a
        unit (a (system, device) on a server that names systems, else the
        device) that already has a live session whose HELO is older (its
        STCK, bytes 0-7 of the identity) retires that session as if its
        peer had gone, instead of answering DEVICE IN USE until the
        keepalive finds it dead (tcp_keepalive).  One STC owns a unit (a server
        without systems serves one z/OS) and opens a new session for it
        only when it takes the old one for lost: after a path cut that sent
        no FIN or RST, the old session is a dead one the server cannot
        see.  Its retirement is the one of an EOF: a write mount it had ends
        as for any lost session (no replay).  A HELO that is not newer
        changes nothing (DEVICE IN USE as before).

        Not the case of a server that was only slow: the driver closes the
        old connection first, so its session is already leaving
        (peer_closed), not superseded, and the new HELO waits for it only as
        long as open_session does: DEVICE IN USE while the request it left
        runs."""
        key = self._helo_key(frame)
        stamp = bytes(frame.session[:8])
        for old in list(self.connections.values()):
            if (old is connection or old.retired or old.peer_closed
                    or old.service.token is None
                    or self._service_key(old.service) != key):
                continue
            old_stamp = getattr(old.service, 'helo_stamp', None)
            if old_stamp is None or stamp <= old_stamp:
                continue
            logging.warning('ETAPE session of %sunit %04X superseded by a newer HELO '
                            '(the old one is taken for lost)',
                            f'{key[0]} ' if isinstance(key, tuple) else '', frame.device)
            self._observe(old, 'backend_superseded')
            if old.future is None:
                self._drop(old, metering.SUPERSEDED)
            else:
                self._defer_transport_retirement(old, metering.SUPERSEDED)
            connection.service.supersede_wait = self.SUPERSEDE_WAIT

    def _wake(self, _future=None):
        """Worker-side nudge: never touches connections, only the wake socket."""
        try:
            self._wake_w.send(b'\0')
        except (BlockingIOError, InterruptedError):
            pass            # a nudge is already pending
        except OSError:
            pass            # closing; the select timeout still applies

    def _defer_transport_retirement(self, connection, why):
        """Fence a lost peer without cancelling its accepted operation."""
        if connection.peer_closed:
            return
        connection.peer_closed, connection.why = True, why
        self.polled.pop(connection.socket, None)
        try:
            connection.service.begin_retirement()
        except Exception as exc:
            # A failed retirement notification is retained.  Existing
            # sessions may drain, but no successor may be admitted until an
            # operator resolves the uncertain ownership state.
            connection.service.retirement_error = type(exc).__name__
            if isinstance(exc, StoreUnavailable):
                self._stop_admission()
            else:
                self._quarantine(self._service_key(connection.service))
        finally:
            try:
                self.selector.unregister(connection.socket)
            except (KeyError, OSError, ValueError):
                pass

    def _complete_workers(self):
        """Publish completed worker results from the socket-owner thread."""
        self._finish_retirements()
        for connection in list(self.connections.values()):
            future = connection.future
            if future is None or not future.done():
                continue
            if self.retiring and self._successor_too_soon(connection):
                continue
            connection.future = None
            try:
                response = future.result()
                self._observe(connection, 'backend_completed', status=response.status,
                              bytes=len(response.payload))
                if (response.command == b'HELO' and response.status == 0
                        and (not self.accepting
                             or self._service_key(connection.service)
                             in self.quarantined_devices)):
                    # The worker may have acquired a token while the old
                    # session was retiring. Never publish it after a fence.
                    connection.service.close_after_response = True
                    response = replace(response, status=4,
                                       payload=b'RECOVERY REQUIRED')
                if (response.command == b'HELO' and response.status == 0
                        and getattr(connection.service, 'pipe', False)):
                    connection.decoder.pipeline = True      # P22 B: CAP_PIPE granted
                connection.output = response.encode()
                connection.sent, connection.early = connection.early, 0     # D207
                self._count(self._answered, connection, response.status)
                if connection.peer_closed:
                    # The accepted operation completed exactly once, but its
                    # peer disappeared.  Retire before admitting a successor.
                    connection.service.begin_retirement()
                    self._drop(connection)
                else:
                    self._watch(connection, selectors.EVENT_WRITE)
            except StoreUnavailable:
                self._observe(connection, 'backend_failed', error_type='StoreUnavailable')
                self._count(self._answered, connection, metering.NO_ANSWER)
                self._stop_admission()
                self._drop(connection, metering.ERROR)
            except (ProtocolError, OSError) as exc:
                self._observe(connection, 'backend_failed', error_type=type(exc).__name__)
                self._count(self._answered, connection, metering.NO_ANSWER)
                self._drop(connection, metering.PROTOCOL if isinstance(exc, ProtocolError)
                           else metering.ERROR)
            except Exception as exc:
                # Keep diagnostics bounded and do not expose request data.
                self._observe(connection, 'backend_failed', error_type=type(exc).__name__)
                self._count(self._answered, connection, metering.NO_ANSWER)
                if len(self.connection_errors) < 16:
                    self.connection_errors.append(type(exc).__name__)
                self._drop(connection, metering.ERROR)

    def _successor_too_soon(self, connection):
        """Design 145.1 (R17): a HELO accepted while the retirement of its
        unit's last session has not been taken yet waits for the next pass:
        if that one failed, the unit is fenced before anyone is admitted."""
        if connection.running != b'HELO' or connection.future.exception() is not None:
            return False
        if connection.future.result().status != 0:
            return False
        key = self._service_key(connection.service)
        return any(self._service_key(old.service) == key for old, _ in self.retiring)

    # Under the 120 s the service managers give the stop (deploy/).
    STOP_WAIT = 60.0

    def _finish_for_shutdown(self):
        """End every session: each one's accepted operation, then what it had
        mounted.

        Python futures cannot safely cancel a filesystem operation which may
        already have modified an image.  Shutdown therefore stops admission,
        waits for every accepted operation exactly once, and discards only its
        unsent response before retiring the associated session.

        Design 145.1 (R5): STOP_WAIT seconds in all.  What has not ended by
        then waits for a folder that does not answer: it goes to `stuck` and
        the process ends without it.
        """
        deadline = time.monotonic() + self.STOP_WAIT
        while True:
            for connection in list(self.connections.values()):
                future = connection.future
                if future is not None:
                    if not future.done():
                        continue
                    exc = future.exception()
                    if (exc is not None and not isinstance(exc, (ProtocolError, OSError))
                            and len(self.connection_errors) < 16):
                        self.connection_errors.append(type(exc).__name__)
                    self._count(self._answered, connection, metering.NO_ANSWER if exc is not None
                                else future.result().status)
                    connection.future = None
                self._drop(connection, metering.STOP)
            self._finish_retirements()
            running = {c.future: c.service for c in self.connections.values()}
            running.update((future, c.service) for c, future in self.retiring)
            if not running:
                return
            left = deadline - time.monotonic()
            if left <= 0:
                self.stuck = list(running.values())
                return
            wait_futures(running, left, return_when=FIRST_COMPLETED)

    def _read(self, connection, source):
        """One read of what its client sent; source: its socket, or its TLS,
        which reads as one.  True: there may be more."""
        if connection.held is not None:
            # Its end, or what nobody may send before the answer to a HELO:
            # either way it is over.
            source.recv(self.quantum)
            self._drop(connection)
            return False
        if connection.future is not None and not self._may_queue(connection):
            # Strict one-request ordering.  Preserve the running operation and
            # retire after it ends; what came is read and dropped, as before
            # S4 (left unread, the close would be a reset that loses the
            # running request's answer).
            more = source.recv(self.quantum)
            self._defer_transport_retirement(
                connection, metering.PROTOCOL if more else metering.GIVEN_UP)
            return False
        if connection.preamble_pending:
            # Design 103: a door's preamble before the first frame (24 bytes,
            # b'ETPD'): the client's address becomes this session's peer.
            head = source.recv(PREAMBLE_SIZE, socket.MSG_PEEK)
            if not head:
                self._drop(connection)
                return False
            if head[:4] != PREAMBLE_MAGIC[:len(head[:4])]:
                connection.preamble_pending = False
            elif len(head) < PREAMBLE_SIZE:
                return False
            else:
                raw = source.recv(PREAMBLE_SIZE)
                connection.service.peer = decode_preamble(raw)
                connection.preamble_pending = False
                return True
        # S4 (review of 23-10): straight into the frame being assembled
        # (Decoder.receive), one copy.
        count, frame = connection.decoder.receive(source)
        if not count:
            if connection.future is None:
                self._drop(connection, metering.CLOSED)
            else:
                self._defer_transport_retirement(connection, metering.GIVEN_UP)
            return False
        self._count(connection.meter.came, count)
        if connection.future is None and (connection.tls is None or connection.seated):
            connection.deadline = time.monotonic() + self.frame_timeout
        if frame is not None:
            self._admit(connection, frame)
        return True

    def _write(self, connection, out):
        """One write of its answer; out: its socket, or its TLS."""
        view = memoryview(connection.output)[connection.sent:connection.sent + self.quantum]
        sent = out.send(view)
        if sent == 0:
            raise ConnectionError('Zero socket send')
        connection.sent += sent
        self._count(connection.meter.went, sent)
        if (connection.sent == len(connection.output)
                and (connection.tls is None or not connection.tls.unsent)):
            self._answer_sent(connection)

    def _answer_sent(self, connection):
        self._observe(connection, 'backend_sent', bytes=connection.sent)
        connection.trace_identity = None
        if connection.service.close_after_response:
            # P22 B: a WBAS waiting behind is dropped with the session, never
            # run.
            self._drop(connection, metering.REFUSED)
            return
        connection.output, connection.sent = b'', 0
        if connection.queued:
            self._submit(connection, connection.queued.pop(0))  # P22 B
            return
        connection.deadline = float('inf') if self.keep_idle else time.monotonic() + self.timeout
        self._watch(connection, selectors.EVENT_READ)

    # -- design 114: a listener with TLS ------------------------------------------
    #
    # The states of a connection before its HELO: `unsorted` until its first
    # byte says whether it is TLS; with TLS, its handshake (tls.secured None);
    # then what any other goes through, read and written through its Stream.
    # All of it, HELO included, inside the deadline of the first request.

    # The clients that may be on their way to their HELO at once, and what
    # each has before it leaves its place to another (NEWCOMERS and
    # NEWCOMER_GRACE of a listener with TLS): the units of a z/OS come all
    # together, each with a handshake of several trips, and with two servers
    # z/OS gives a connection 5 s.
    TLS_NEWCOMERS = 256
    TLS_NEWCOMER_GRACE = 5.0
    # Those need no certificate to be there: until its HELO is taken nobody
    # knows who a client is, and all that it can do is bounded.  Its header may
    # announce a HELO and no more (Decoder.limit).  Over TLS it is read
    # HELO_CHUNK bytes in a pass, and it is out when it has sent HELO_ROOM
    # behind its handshake (a HELO with a record for each of its bytes is 5 KB
    # at most): what is no data of ETP2, as a change of keys, costs the server
    # more than the client, and no count of ETP2 sees it.
    HELO_ROOM, HELO_CHUNK = 8192, 4096
    # Seconds of a pass of the selector for all of them, handshakes and HELOs
    # over TLS: what the sessions that move data wait behind a burst.
    HANDSHAKES = 0.005
    TLS_READS = 4           # chunks (Stream.CHUNK) of a session in a pass
    TLS_LINGER = 1.0        # for the client to read why its handshake failed

    @classmethod
    def _tls_newcomers(cls, max_sessions):
        """No more than sessions; and where files are what bounds the
        sessions, no more than those that they leave.  Where select() is, those
        that fit in it beside the sessions, unless they would be too few for
        those that say nothing not to be in the way of a z/OS: then they are
        polled, and all of them may come."""
        room, limit = min(cls.TLS_NEWCOMERS, max_sessions), platform_session_limit()
        if limit is not None:
            left = limit - max_sessions
            if selectors.DefaultSelector is not selectors.SelectSelector:
                room = min(room, cls.NEWCOMERS + 2 * left)
            elif left >= cls.TLS_NEWCOMERS // 8:
                room = min(room, left)
        return max(cls.NEWCOMERS, room)

    def _wait(self):
        """Seconds for the selector.  Not the 50 ms of ever while clients that
        it does not watch are in their handshake: each of its trips would last
        as much."""
        if self.tls is None:
            return 0.05
        if self.again:
            return 0
        return 0.005 if self.polled else 0.05

    def _opened(self):
        """{(system, TLS or CLEAR): its sessions}, for the other threads
        (running)."""
        return Counter((c.service.system,
                        per_drive_tls.CLEAR if c.tls is None else per_drive_tls.TLS)
                       for c in list(self.connections.values()) if c.opened)

    def _sorted(self, connection):
        """Look at its first byte, which stays for who reads it; whether the
        event goes on."""
        head = connection.socket.recv(1, socket.MSG_PEEK)
        kind = per_drive_tls.sort(head[0]) if head else None
        if kind is None:
            self._drop(connection, metering.PROTOCOL if head else metering.CLOSED)
            return False
        connection.unsorted = False
        if kind == per_drive_tls.TLS:
            # What the layer sends of its own goes before an answer: with Nagle
            # the answer would wait for the client's delayed ACK of it.
            connection.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            connection.tls = per_drive_tls.Stream(self.tls.context, connection.socket)
            connection.tls.asked = connection.tls.watched = selectors.EVENT_READ
        return True

    def _tls_event(self, connection, events):
        """An event of the socket of a connection over TLS.  Whatever came is
        taken out of the layer before it returns: select() does not see it."""
        tls, known = connection.tls, connection.seated
        if not known and self.hands >= self.HANDSHAKES:
            self.again = True           # its bytes stay in the socket: the next pass
            return
        began = time.perf_counter()
        try:
            more = False
            if tls.secured is None or tls.failed:
                if not self._handshake(connection, events):
                    return
            elif events & selectors.EVENT_READ:
                more = tls.fill(self.room if known else self.room[:self.HELO_CHUNK]) and known
                if not known and tls.came > self.HELO_ROOM:
                    raise ProtocolError('More than a HELO')
            if connection.output:
                self._tls_write(connection)
                more = False
            reads = 1
            while (self._tls_read(connection) and more and reads < self.TLS_READS
                    and time.perf_counter() - began < self.HANDSHAKES):
                more = tls.fill(self.room)
                reads += 1
            if not (connection.retired or connection.peer_closed):
                # A byte of D207, or what the layer wrote of its own while it
                # read: the client may wait for it, and nothing else sends it.
                tls.flush()
        finally:
            if not known:
                self.hands += time.perf_counter() - began
            if not (connection.retired or connection.peer_closed):
                wanted = tls.wanted()
                if wanted != tls.watched:
                    self._watch(connection, tls.asked)

    def _tls_read(self, connection):
        """Read all that the layer holds; whether the session goes on."""
        try:
            while not connection.output and self._read(connection, connection.tls):
                pass
        except BlockingIOError:
            pass
        return not (connection.retired or connection.peer_closed or connection.output)

    def _tls_write(self, connection):
        try:
            if connection.sent < len(connection.output):
                self._write(connection, connection.tls)
            elif connection.tls.flush():
                self._answer_sent(connection)
        except BlockingIOError:
            pass

    def _handshake(self, connection, events):
        """One step of its handshake; True when this one ended it well."""
        tls = connection.tls
        if tls.failed:
            tls.flush()
            if events & selectors.EVENT_READ and not connection.socket.recv(self.quantum):
                self._drop(connection, metering.CLOSED)
            return False
        if tls.unsent:
            tls.flush()
        if events & selectors.EVENT_READ:
            tls.fill(self.room[:self.HELO_CHUNK])
        try:
            done = tls.handshake()
        except OSError as exc:          # an ssl.SSLError is one
            self._handshake_failed(connection, *per_drive_tls.failure(exc))
            return False
        if not done:
            return False
        if self.tls.expired(tls.secured):
            self._handshake_failed(connection, 'client_expired', 'a resumed session')
            return False
        connection.service.secured = tls.secured
        self._count(self.tls.done)
        return True

    def _handshake_failed(self, connection, why, detail=''):
        """The client has TLS_LINGER seconds to read the alert that says why: a
        close with something unread would be a reset, which loses it."""
        tls = connection.tls
        tls.failed = True
        self._count(self.tls.failed, connection.service.peer, why, detail)
        if why == 'closed':
            self._drop(connection, metering.CLOSED)
            return
        if tls.flush():
            connection.socket.shutdown(socket.SHUT_WR)
        connection.deadline = min(connection.deadline, time.monotonic() + self.TLS_LINGER)

    def _end_tls(self, connection, why):
        """What is left of its TLS when it is dropped."""
        tls = connection.tls
        if tls.secured is None and not tls.failed and why != metering.STOP:
            self._count(self.tls.failed, connection.service.peer,
                        'closed' if why in (metering.CLOSED, metering.LOST) else 'timeout')
        tls.goodbye()

    def _tls_on_a_clear_port(self, connection):
        """A z/OS whose policy is on, against a server with no TLS: a header
        that is none, and the only sign of why."""
        peer = connection.service.peer
        left = self.clear_lines.ask(('TLS', per_drive_tls.host_of(peer)))
        if left is not None:
            logging.warning('ETP2 TLS HELLO ON A SERVER WITHOUT ETP2 TLS peer=%s%s',
                            '-' if peer is None else f'{peer[0]}:{peer[1]}',
                            f' ({left} MORE SINCE THE LAST LINE)' if left else '')

    def run(self, stop):
        """Run in one owner thread; stop is a threading.Event supplied by harness."""
        try:
            while not stop.is_set():
                self._complete_workers()
                self._seat_the_held()
                self._pace_listener()
                self.refused.tick()
                selected = self.selector.select(self._wait())
                selected += [(selectors.SelectorKey(sock, -1, events, connection), events)
                             for sock, (connection, events) in self.polled.items()]
                # Retire closed sessions before accepting queued successors.
                selected.sort(key=lambda item: item[0].fileobj is self.listener)
                if self.tls is not None:
                    # Then the clients that come, behind the sessions and the
                    # oldest first: the order of select() may be always the
                    # same, and the time of a pass not enough for all.
                    self.hands, self.again = 0.0, False
                    selected.sort(key=lambda item: 0.0 if item[0].data is None
                                  or item[0].data.seated else item[0].data.since)
                for key, events in selected:
                    if key.fileobj is self._wake_r:
                        try:
                            while self._wake_r.recv(4096):
                                pass
                        except (BlockingIOError, InterruptedError, OSError):
                            pass
                        self._complete_workers()
                        continue
                    if key.fileobj is self.listener:
                        if not self.accepting:
                            continue
                        # D227: the bound of the sessions (the units and the
                        # control session, P25) is kept at the HELO; here
                        # that of the clients that have not said it.
                        if not self._room_for_newcomer():
                            continue
                        # D130 (#404): an OSError here (EMFILE, a pending
                        # network error of the new connection) is that
                        # connection's, never every unit's.
                        try:
                            sock, peer = self.listener.accept()
                        except (BlockingIOError, InterruptedError):
                            continue
                        except OSError as exc:
                            self._accept_failed(exc)
                            continue
                        self._accept_recovered()
                        try:
                            self._admit_socket(sock, peer)
                        except Exception as exc:
                            self.accept_errors += 1
                            if len(self.connection_errors) < 16:
                                self.connection_errors.append(type(exc).__name__)
                            try:
                                sock.close()
                            except OSError:
                                pass
                        newcomers = self._newcomers()
                        if len(newcomers) > self.NEWCOMERS:
                            oldest = self._gives_way(newcomers)
                            if oldest is not None:
                                self._drop(oldest)
                        continue
                    connection = key.data
                    try:
                        if connection.unsorted and not self._sorted(connection):
                            pass
                        elif connection.tls is not None:
                            self._tls_event(connection, events)
                        elif events & selectors.EVENT_READ:
                            self._read(connection, connection.socket)
                        elif events & selectors.EVENT_WRITE:
                            self._write(connection, connection.socket)
                    except BlockingIOError:
                        pass
                    except (ProtocolError, OSError) as exc:
                        why = metering.PROTOCOL if isinstance(exc, ProtocolError) else metering.LOST
                        if (why == metering.PROTOCOL and not connection.opened
                                and connection.decoder.buffer[:1] == b'\x16'):
                            self._count(self._tls_on_a_clear_port, connection)
                        if connection.future is None:
                            self._drop(connection, why)
                        else:
                            # An abortive close raises ConnectionResetError
                            # instead of returning EOF.  It has the same
                            # ownership semantics while an image call runs.
                            self._defer_transport_retirement(connection, why)
                    except Exception as exc:
                        # Unexpected adapter errors fence only this connection.
                        # Keep bounded diagnostic types, never payload contents.
                        if len(self.connection_errors) < 16:
                            self.connection_errors.append(type(exc).__name__)
                        if connection.future is None:
                            self._drop(connection, metering.ERROR)
                        else:
                            connection.service.retirement_error = type(exc).__name__
                            self._defer_transport_retirement(connection, metering.ERROR)
                now = time.monotonic()
                for connection in list(self.connections.values()):
                    if now >= connection.deadline:
                        self._drop(connection, metering.TIMEOUT)
                    elif connection.future is not None:
                        self._say_it_goes_on(connection, now)
        except BaseException as exc:
            self.errors.append(exc)
            raise
        finally:
            self._stop_admission()
            self._finish_for_shutdown()
            self.retirer.shutdown(wait=not self.stuck)
            self._close_socket(self.listener)
            self.selector.close()
            self.executor.shutdown(wait=not self.stuck, cancel_futures=False)
            self.refused.flush()
            if self.stuck:
                # `closed` stays False: a writer is alive (still_running).
                logging.error('ETAPE SERVER STOPS WITH %d SESSIONS THAT DID NOT END IN %.0f S '
                              '(UNITS %s): THEIR FOLDER DOES NOT ANSWER, THE NEXT START '
                              'RECOVERS THEIR VOLUMES', len(self.stuck), self.STOP_WAIT,
                              ' '.join(self._unit_name(service) for service in self.stuck))
            else:
                self._wake_r.close()
                self._wake_w.close()
                self.closed = True
