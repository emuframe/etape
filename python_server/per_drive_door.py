"""Design 103 (phase 1; HA103 4.1, 4.3, 5): the door.

Every node of an ETAPE installation runs a door in front of its server.
z/OS connects to a door, never to a server: the server listens on the
loopback only.  A door forwards each z/OS connection byte for byte:

- to its own server (--server), when its node serves the store;
- to the door of the node that serves (--forward), over mutual TLS, when
  it does not (in phase 1 that is set by configuration; from phase 2 the
  lease says which node serves).

A door that is reached by another door (--peer-listen, mutual TLS only)
forwards that stream to its own server.  So z/OS has two lines (SERVERIP
and SERVERIP2), each to a door, and whichever line it uses ends at the one
server that writes the store; z/OS chooses a path, never a writer.

The preamble.  A door opens every forwarded stream with 24 bytes, before
the first ETP2 frame: b'ETPD', version 1, the address family (4 or 6),
the client's port and its address (16 bytes; an IPv4 one in the first 4).
It is the address of the z/OS that opened the line, kept across a second
door, so that the server's per-system `addresses` (design 91.18) still
check the real client and not the door.  A server takes it only with
--door-preamble and only from the loopback (per_drive_loopback); a door
takes it only from an authenticated peer door.

A door that cannot reach its target answers the first frame (the HELO)
with status 5 and the reason (DOOR: SERVER UNREACHABLE), so the operator
sees why, and closes.  It never holds tape data: it only passes bytes.

One asyncio loop in one thread does all of it (HA1-3, 13-11): an OpenSSL
connection must not be read in one thread while it is written in another,
and the first version, a thread for each direction, did exactly that (two
of three ACTIVATEs through it waited for an answer that never came).

The dynamic door (design 103 phase 2, step S4; HA2_DESIGN 3.1-3.2).  A
node's supervisor (per_drive_node) gives the door a route instead of a
fixed target: Door(route=callable).  route('client') says where a z/OS
line goes, from the node's view of the lease (a snapshot kept by a
thread; the route does no file I/O, it runs in the door's loop):

- ('server', addr): this node holds; its server on the loopback, as phase 1;
- ('door', addr, epoch, node): another node holds epoch `epoch`; its door
  over mutual TLS, the stream opened with b'ETPH' and the epoch (8 bytes,
  big-endian) before the phase-1 preamble;
- ('hold', seconds): a hand-over or a restart is under way; the door reads
  the first frame's header, looks again every HOLD_LOOK seconds, up to
  HOLD_UNIT seconds for a unit and HOLD_CONTROL for the 0600 (never more
  than `seconds`), then goes where the route says; if it runs out, the
  HELO is refused DOOR: TAKEOVER IN PROGRESS;
- S5: ('server', addr, seconds): as ('server', addr), but a server that
  does not answer is held as above (its node's server stops in order to
  hand its epoch over) instead of DOOR: SERVER UNREACHABLE at once.

S5 (review of S4, F3): the hold is the line's, not each step's: one limit
from the first hold, the looks and every connect after it inside it (a
connect after a hold has what is left, MIN_CONNECT at least).  A stream
that another door forwarded is held PEER_HOLD_UNIT (PEER_HOLD_CONTROL for
the 0600) at most by the door that receives it: the sending door held it.
- ('refuse', text): the HELO answered with status 5 and the text (40 bytes
  at most: z/OS shows them in ETAP592E).

On the peer line a stream that starts with ETPH goes through
route('peer', epoch): ('server', addr) only when this node holds that
epoch (or a newer one), else DOOR: NOT THE HOLDER; a forwarded stream is
never forwarded again (invariant 6).  b'ETPQ' on the peer line is a
question (the link veto, HA2_DESIGN 1.6): the door answers one JSON line,
query() ({node, state, epoch, counter}), and closes.  A routed door takes
no stream without ETPH; a fixed door (--server) takes no ETPH.

    python per_drive_door.py --listen 0.0.0.0:3521 --server 127.0.0.1:3491
        [--peer-listen 0.0.0.0:3522 --tls-cert C --tls-key K --tls-ca CA]
    python per_drive_door.py --listen 0.0.0.0:3523 --forward HOST:3522
        --tls-cert C --tls-key K --tls-ca CA
"""
import argparse
import asyncio
import ipaddress
import json
import os
import socket
import ssl
import struct
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import per_drive_certs as certs  # noqa: E402
import tcp_keepalive  # noqa: E402
from per_drive_protocol import CONTROL_DEVICE, HEADER, Frame  # noqa: E402

MAGIC = b'ETPD'
VERSION = 1
PREAMBLE = struct.Struct('!4sBBH16s')
RECV = 256 << 10
CONNECT_TIMEOUT = 5.0
FIRST_FRAME_TIMEOUT = 10.0
REFUSED = 5
# Design 103 phase 2 (S4): the peer line's two openings.
HOLDER_MAGIC = b'ETPH'          # + the epoch (8 bytes), then the 24-byte preamble
QUERY_MAGIC = b'ETPQ'           # a question: one JSON line back, then close
EPOCH = struct.Struct('!Q')
# HA2_DESIGN 3.2: how long a line is held, and how often the route is asked.
HOLD_UNIT = 20.0
HOLD_CONTROL = 8.0
HOLD_LOOK = 0.5
# S5 (review of S4, F3): a stream another door forwarded was held there
# already; the holder's door holds it this long at most.  And a connect
# after a hold has what is left of the line's hold (never less than this).
PEER_HOLD_UNIT = 2.0
PEER_HOLD_CONTROL = 1.0
MIN_CONNECT = 0.5
MAX_REFUSAL = 40                # bytes of a refusal that ETAP592E shows
SERVER_UNREACHABLE = 'DOOR: SERVER UNREACHABLE'
TAKEOVER_IN_PROGRESS = 'DOOR: TAKEOVER IN PROGRESS'
NO_HOLDER_YET = 'DOOR: NO HOLDER YET'
NOT_THE_HOLDER = 'DOOR: NOT THE HOLDER'


def holder_unreachable(node):
    return f'DOOR: HOLDER {node} UNREACHABLE'


def holder_silent(node):
    return f'DOOR: HOLDER {node} SILENT, TAKE OVER'


def refusal(text):
    """The bytes of a refusal: ASCII, at most MAX_REFUSAL."""
    data = text.encode('ascii') if isinstance(text, str) else bytes(text)
    if len(data) > MAX_REFUSAL:
        raise ValueError(f'A door refusal is {MAX_REFUSAL} bytes at most: {data!r}')
    return data


class PreambleError(ValueError):
    pass


def encode_preamble(host, port):
    """The 24 bytes a door sends before a forwarded stream."""
    address = ipaddress.ip_address(host)
    if not 0 <= int(port) <= 0xffff:
        raise PreambleError('Invalid port')
    packed = address.packed.ljust(16, b'\0')
    return PREAMBLE.pack(MAGIC, VERSION, address.version, int(port), packed)


def decode_preamble(data):
    """(host, port) of a door's preamble; PreambleError if it is not one."""
    if len(data) != PREAMBLE.size:
        raise PreambleError('A preamble is 24 bytes')
    magic, version, family, port, raw = PREAMBLE.unpack(data)
    if magic != MAGIC or version != VERSION or family not in (4, 6):
        raise PreambleError('Not a door preamble')
    host = str(ipaddress.ip_address(raw[:4] if family == 4 else raw))
    return host, port


def parse_endpoint(text):
    host, _, port = text.rpartition(':')
    if not host or not port.isdigit():
        raise argparse.ArgumentTypeError(f'{text!r} is not HOST:PORT')
    return host.strip('[]'), int(port)


def tls_context(protocol, cert, key, ca):
    """A door's TLS context: TLS 1.2 or later, its node certificate, the
    installation's CA, and the other end's certificate required (mutual)."""
    context = ssl.SSLContext(protocol)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key, certs.no_password)
    context.load_verify_locations(ca)
    context.verify_mode = ssl.CERT_REQUIRED         # mutual: both ends show a node certificate
    if protocol == ssl.PROTOCOL_TLS_CLIENT:
        context.check_hostname = False              # the installation's CA names the nodes
    return context


def _takes_itself(server, client):
    """Whether a door with these two contexts and another like it would take
    each other: a whole handshake, in memory.  ssl.SSLError: why not."""
    to_server, to_client = ssl.MemoryBIO(), ssl.MemoryBIO()
    ends = [client.wrap_bio(to_client, to_server, server_side=False),
            server.wrap_bio(to_server, to_client, server_side=True)]
    for _ in range(10):                             # TLS 1.3 needs two turns, 1.2 three
        for end in list(ends):
            try:
                end.do_handshake()
                ends.remove(end)
            except ssl.SSLWantReadError:
                pass
        if not ends:
            return
    raise ssl.SSLError('the handshake does not end')


def certificates(tls_cert, tls_key, tls_ca, what, take):
    """Design 181.3: the certificates.Use of a node: its certificate, its key and the
    installation's CA, which change together.  take: gets (the context to
    listen, the one to connect).  A pair that no door of this installation
    would take is not used: unless the first one was not taken either (a file
    that has only the authority of the other node), which says nothing."""
    files, proven = (tls_cert, tls_key, tls_ca), []

    def make():
        made = (tls_context(ssl.PROTOCOL_TLS_SERVER, *files),
                tls_context(ssl.PROTOCOL_TLS_CLIENT, *files))
        try:
            _takes_itself(*made)
        except ssl.SSLError as exc:
            if not proven:
                proven.append(False)
            if proven[0]:
                raise certs.Problem(_why_not(exc)) from exc
        else:
            proven[:] = [True]
        return made
    return certs.Use('node', files, certs.NODE, certs.node_dates, make, take, what)


def _why_not(exc):
    reason = certs.reason_of(exc)
    return reason if reason in ('ended', 'not_yet') else 'untrusted'


def query_door(endpoint, context, timeout=CONNECT_TIMEOUT):
    """HA2_DESIGN 1.6, the link veto: ask a node's door (its --peer-listen,
    mutual TLS with `context`, a client context of this installation) who
    it is.  Returns its JSON answer {node, state, epoch, counter}; OSError,
    ssl.SSLError or ValueError when there is none."""
    host, port = endpoint
    with socket.create_connection((host, port), timeout=timeout) as raw:
        with context.wrap_socket(raw, server_hostname=host) as sock:
            sock.settimeout(timeout)
            sock.sendall(QUERY_MAGIC)
            data = b''
            while not data.endswith(b'\n') and len(data) < 4096:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
    answer = json.loads(data.decode('ascii'))
    if not isinstance(answer, dict):
        raise ValueError('A door answered ETPQ with something that is not an object')
    return answer


class Door:
    def __init__(self, listen=None, server=None, forward=None, peer_listen=None,
                 tls_cert=None, tls_key=None, tls_ca=None, keepalive=tcp_keepalive.DEFAULT,
                 connect_timeout=CONNECT_TIMEOUT, emit=None, route=None, query=None,
                 hold_unit=HOLD_UNIT, hold_control=HOLD_CONTROL, hold_look=HOLD_LOOK,
                 peer_hold_unit=PEER_HOLD_UNIT, peer_hold_control=PEER_HOLD_CONTROL):
        if sum(target is not None for target in (server, forward, route)) != 1:
            raise ValueError('A door forwards to its --server, to a --forward door or by its '
                             'route, one')
        if (forward is not None or peer_listen is not None or route is not None) and not (
                tls_cert and tls_key and tls_ca):
            raise ValueError('A door-to-door line needs --tls-cert, --tls-key and --tls-ca')
        if peer_listen is not None and server is None and route is None:
            raise ValueError('Only a door with its --server takes other doors')
        self.listen, self.server, self.forward = listen, server, forward
        self.route, self.query = route, query
        self.peer_listen = peer_listen
        self.keepalive = keepalive
        self.connect_timeout = connect_timeout
        self.hold_unit, self.hold_control, self.hold_look = hold_unit, hold_control, hold_look
        self.peer_hold_unit, self.peer_hold_control = peer_hold_unit, peer_hold_control
        self.emit = emit or (lambda **event: None)
        # Design 181.3: who has a per_drive_certs.Certificates looks at them,
        # and gives here the new ones.
        self.server_tls = self.client_tls = self.certificates = None
        if tls_cert:
            self.certificates = certificates(tls_cert, tls_key, tls_ca,
                                             'THE LINE BETWEEN THE NODES', self._take_tls)
            self.certificates.load()
        self.addresses = {}
        self.loop = None
        self._servers = []
        self._thread = None

    def _take_tls(self, made):
        made[0].sni_callback = self._newest
        self.server_tls, self.client_tls = made

    def _newest(self, line, name, context):
        """The listener keeps the context that it began with, whatever comes
        later: each handshake takes here the one in service, before any
        certificate is shown or checked.  ssl calls it with no name too."""
        line.context = self.server_tls

    # -- the loop, in its own thread ------------------------------------------
    def start(self, stop=None):
        """Open the listeners in the door's loop thread; returns when they
        listen (self.addresses).  `stop`, if given, closes the door when set."""
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()
        failure = []

        def run():
            asyncio.set_event_loop(self.loop)
            try:
                self.loop.run_until_complete(self._open())
            except BaseException as exc:            # noqa: BLE001  told to start()
                failure.append(exc)
                ready.set()
                return
            ready.set()
            self.loop.run_forever()
            self.loop.run_until_complete(self._shut())
            self.loop.close()

        self._thread = threading.Thread(target=run, name='etape-door', daemon=True)
        self._thread.start()
        ready.wait()
        if failure:
            raise failure[0]
        if stop is not None:
            threading.Thread(target=lambda: (stop.wait(), self.close()), daemon=True).start()
        self.emit(event='door_listening', **{k: f'{h}:{p}' for k, (h, p) in self.addresses.items()},
                  server=_text(self.server), forward=_text(self.forward),
                  **({'route': True} if self.route is not None else {}))
        return [self._thread]

    def close(self):
        if self.loop is not None and self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(10)

    async def _open(self):
        if self.listen is not None:
            server = await asyncio.start_server(self._client, *self.listen)
            self._servers.append(server)
            self.addresses['listen'] = server.sockets[0].getsockname()[:2]
        if self.peer_listen is not None:
            server = await asyncio.start_server(self._peer, *self.peer_listen,
                                                ssl=self.server_tls)
            self._servers.append(server)
            self.addresses['peer_listen'] = server.sockets[0].getsockname()[:2]

    async def _shut(self):
        for server in self._servers:
            server.close()
        for task in [t for t in asyncio.all_tasks(self.loop) if t is not asyncio.current_task()]:
            task.cancel()

    # -- the lines ----------------------------------------------------------
    def _keepalive(self, writer):
        sock = writer.get_extra_info('socket')
        if sock is not None:
            try:
                tcp_keepalive.enable(sock, self.keepalive)
            except OSError:
                pass

    async def _client(self, reader, writer):
        """A z/OS line: to the server (plain) or to the serving door (TLS)."""
        self._keepalive(writer)
        host, port = writer.get_extra_info('peername')[:2]
        client = f'{host}:{port}'
        if self.route is not None:
            await self._client_routed(reader, writer, host, port, client)
            return
        endpoint, tls = (self.server, None) if self.server else (self.forward, self.client_tls)
        try:
            t_reader, t_writer, onward = await self._connect(endpoint, tls)
        except (OSError, ssl.SSLError, asyncio.TimeoutError) as exc:
            self.emit(event='door_target_unreachable', client=client, error=str(exc) or
                      type(exc).__name__)
            await self._refuse(reader, writer, refusal(SERVER_UNREACHABLE), client=client)
            return
        t_writer.write(encode_preamble(host, port))
        self.emit(event='door_line', client=client, to='server' if self.server else 'door')
        await self._pump(reader, writer, t_reader, t_writer, onward, client)

    async def _client_routed(self, reader, writer, host, port, client):
        """S4 (HA2_DESIGN 3.1-3.2): a z/OS line where the route says.  S5:
        one hold for the line (review of S4, F3), and a server that stops
        in order is held, not refused."""
        line = _Line(lambda: self._route('client'), peer=False)
        decision = line.again()
        while True:
            if decision[0] == 'hold':
                if not await self._held_header(line, reader, writer, decision[1]):
                    return
                decision = await self._hold(line, client)
                if decision is None:
                    await self._refuse(reader, writer, refusal(TAKEOVER_IN_PROGRESS), line.header,
                                       client=client)
                    return
            if decision[0] == 'refuse':
                await self._refuse(reader, writer, refusal(decision[1]), line.header, client=client)
                return
            if decision[0] == 'server':
                endpoint, tls, prefix, to = decision[1], None, b'', 'server'
            elif decision[0] == 'door':
                endpoint, epoch, node = decision[1], decision[2], decision[3]
                tls, prefix, to = self.client_tls, HOLDER_MAGIC + EPOCH.pack(epoch), 'door'
            else:
                raise ValueError(f'A route the door does not know: {decision!r}')
            try:
                t_reader, t_writer, onward = await self._connect(
                    endpoint, tls, self._connect_bound(line))
            except (OSError, ssl.SSLError, asyncio.TimeoutError) as exc:
                self.emit(event='door_target_unreachable', client=client, to=to,
                          target=_text(endpoint), error=str(exc) or type(exc).__name__)
                if to == 'server' and len(decision) > 2:
                    # S5: its server stops to hand the epoch over: hold.
                    if not await self._held_header(line, reader, writer, decision[2]):
                        return
                    if line.left() > 0:
                        await asyncio.sleep(min(self.hold_look, line.left()))
                        decision = line.again()
                        continue
                text = SERVER_UNREACHABLE if to == 'server' else holder_unreachable(node)
                await self._refuse(reader, writer, refusal(text), line.header, client=client)
                return
            break
        t_writer.write(prefix + encode_preamble(host, port) + (line.header or b''))
        self.emit(event='door_line', client=client, to=to, target=_text(endpoint),
                  **({'epoch': decision[2], 'node': decision[3]} if to == 'door' else {}))
        await self._pump(reader, writer, t_reader, t_writer, onward, client)

    async def _held_header(self, line, reader, writer, seconds):
        """The line is held: its first header read (once) and its limit set
        (once, at its first hold).  False when the client went away."""
        if line.header is None:
            line.header = await self._first_header(reader)
            if line.header is None:
                writer.close()
                return False
        if line.end is None:
            control = line.device() == CONTROL_DEVICE
            if line.peer:
                limit = self.peer_hold_control if control else self.peer_hold_unit
            else:
                limit = self.hold_control if control else self.hold_unit
            if seconds is not None:
                limit = min(limit, float(seconds))
            line.start(limit)
        return True

    def _connect_bound(self, line):
        """A connect has the door's connect timeout; after a hold, what is
        left of the line's (MIN_CONNECT at least)."""
        if line.end is None:
            return self.connect_timeout
        return min(self.connect_timeout, max(MIN_CONNECT, line.left()))

    def _route(self, line, epoch=None):
        """The route's decision; one that fails is a refusal (and an event),
        never a line left without an answer."""
        try:
            return self.route(line, epoch) if line == 'peer' else self.route(line)
        except Exception as exc:                    # noqa: BLE001  said, then refused
            self.emit(event='door_route_error', line=line,
                      error=f'{type(exc).__name__}: {exc}')
            return ('refuse', SERVER_UNREACHABLE)

    async def _first_header(self, reader):
        """The first frame's header (the HELO's), or None."""
        try:
            return await asyncio.wait_for(reader.readexactly(HEADER.size), FIRST_FRAME_TIMEOUT)
        except (OSError, ssl.SSLError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            return None

    async def _hold(self, line, client):
        """HA2_DESIGN 3.2: hold the line, a look every hold_look seconds,
        until its limit (_held_header: hold_unit a unit, hold_control the
        0600, the peer's for a forwarded stream, and never more than the
        route said).  The decision that is not a hold, or None when the
        line's hold ran out."""
        device = line.device()
        decision = ('hold', None)
        while decision[0] == 'hold':
            left = line.left()
            if left <= 0:
                self.emit(event='door_hold_expired', client=client, seconds=round(line.limit, 3),
                          device=None if device is None else f'{device:04X}',
                          **({'peer': True} if line.peer else {}))
                return None
            await asyncio.sleep(min(self.hold_look, left))
            decision = line.again()
        self.emit(event='door_held', client=client, seconds=round(line.spent(), 3),
                  device=None if device is None else f'{device:04X}', then=decision[0],
                  **({'peer': True} if line.peer else {}))
        return decision

    async def _peer(self, reader, writer):
        """Another door: mutual TLS (the listener's), its preamble, then to
        the server.  S4: ETPH + the epoch first (a routed door: only to the
        server of the node that holds it); ETPQ, the question."""
        self._keepalive(writer)
        peer = '%s:%s' % writer.get_extra_info('peername')[:2]
        epoch = None
        try:
            magic = await asyncio.wait_for(reader.readexactly(4), FIRST_FRAME_TIMEOUT)
            if magic == QUERY_MAGIC:
                await self._answer(writer, peer)
                return
            if magic == HOLDER_MAGIC:
                epoch = EPOCH.unpack(await asyncio.wait_for(reader.readexactly(EPOCH.size),
                                                            FIRST_FRAME_TIMEOUT))[0]
                original = await asyncio.wait_for(reader.readexactly(PREAMBLE.size),
                                                  FIRST_FRAME_TIMEOUT)
            else:
                original = magic + await asyncio.wait_for(
                    reader.readexactly(PREAMBLE.size - len(magic)), FIRST_FRAME_TIMEOUT)
            client = '%s:%d' % decode_preamble(original)
        except (OSError, ssl.SSLError, PreambleError, asyncio.IncompleteReadError,
                asyncio.TimeoutError) as exc:
            self.emit(event='door_peer_refused', peer=peer, error=str(exc) or type(exc).__name__)
            writer.close()
            return
        line = _Line(lambda: self._route('peer', epoch), peer=True)
        if self.route is None:
            if epoch is not None:                   # a fixed door holds no epoch
                await self._refuse(reader, writer, refusal(NOT_THE_HOLDER), peer=peer,
                                   client=client, epoch=epoch)
                return
            decision = ('server', self.server)
        elif epoch is None:                         # a stream that names no epoch
            await self._refuse(reader, writer, refusal(NOT_THE_HOLDER), peer=peer,
                               client=client)
            return
        else:
            decision = line.again()
        while True:
            if decision[0] == 'hold':
                if not await self._held_header(line, reader, writer, decision[1]):
                    return
                decision = await self._hold(line, client)
                if decision is None:
                    await self._refuse(reader, writer, refusal(TAKEOVER_IN_PROGRESS), line.header,
                                       peer=peer, client=client, epoch=epoch)
                    return
            if decision[0] != 'server':             # invariant 6: never to another door
                text = decision[1] if decision[0] == 'refuse' else NOT_THE_HOLDER
                await self._refuse(reader, writer, refusal(text), line.header, peer=peer,
                                   client=client, epoch=epoch)
                return
            endpoint = decision[1]
            try:
                t_reader, t_writer, onward = await self._connect(
                    endpoint, None, self._connect_bound(line))
            except (OSError, asyncio.TimeoutError) as exc:
                self.emit(event='door_target_unreachable', peer=peer, error=str(exc) or
                          type(exc).__name__)
                if len(decision) > 2:               # S5: its server stops in order: hold
                    if not await self._held_header(line, reader, writer, decision[2]):
                        return
                    if line.left() > 0:
                        await asyncio.sleep(min(self.hold_look, line.left()))
                        decision = line.again()
                        continue
                await self._refuse(reader, writer, refusal(SERVER_UNREACHABLE), line.header,
                                   peer=peer, client=client)
                return
            break
        t_writer.write(original + (line.header or b''))
        self.emit(event='door_peer_line', peer=peer, client=client,
                  **({'epoch': epoch} if epoch is not None else {}))
        await self._pump(reader, writer, t_reader, t_writer, onward, client)

    async def _answer(self, writer, peer):
        """ETPQ: one JSON line, then close (a fixed door: closed, no answer)."""
        try:
            if self.query is not None:
                answer = self.query()
                writer.write((json.dumps(answer, separators=(',', ':')) + '\n').encode('ascii'))
                await writer.drain()
                self.emit(event='door_query', peer=peer, answer=answer)
        except (OSError, ssl.SSLError, ConnectionError):
            pass
        finally:
            writer.close()

    async def _connect(self, endpoint, tls, timeout=None):
        """To the server, or to the door of the node that has it: (reader,
        writer, its _Onward)."""
        reader, writer, sock = await asyncio.wait_for(
            self._onward(*endpoint, tls),
            self.connect_timeout if timeout is None else timeout)
        self._keepalive(writer)
        return reader, writer, sock

    @staticmethod
    async def _onward(host, port, tls):
        loop, error = asyncio.get_running_loop(), None
        for family, kind, proto, _, address in await loop.getaddrinfo(
                host, port, type=socket.SOCK_STREAM):
            sock = _Onward(family, kind, proto)
            try:
                sock.setblocking(False)
                await loop.sock_connect(sock, address)
                return (*await asyncio.open_connection(
                    sock=sock, ssl=tls, server_hostname=host if tls is not None else None), sock)
            except OSError as exc:              # an ssl.SSLError too
                sock.close()
                error = exc
            except BaseException:               # its time is over
                sock.close()
                raise
        raise error or OSError(f'{host} has no address')

    async def _refuse(self, reader, writer, reason, header=None, **where):
        """Answer the first frame (the HELO) with status 5 and the reason
        (its header already read, or read here)."""
        self.emit(event='door_refused', reason=reason.decode('ascii', 'replace'), **where)
        try:
            if header is None:
                header = await asyncio.wait_for(reader.readexactly(HEADER.size),
                                                FIRST_FRAME_TIMEOUT)
            # (magic, version, response, length, device, status, session,
            # request, mount, command)
            _, _, _, length, device, _, session, request, mount, command = HEADER.unpack(header)
            if length:
                await asyncio.wait_for(reader.readexactly(min(length, 1 << 16)),
                                       FIRST_FRAME_TIMEOUT)
            writer.write(Frame(session, request, device, mount, command, reason,
                               True, REFUSED).encode())
            await writer.drain()
        except (OSError, ssl.SSLError, asyncio.IncompleteReadError, asyncio.TimeoutError,
                struct.error, ValueError):
            pass
        finally:
            writer.close()

    async def _pump(self, c_reader, c_writer, t_reader, t_writer, onward, client):
        """Both directions until either ends; then both close, and the
        bytes of each way are said once (door_line_closed).  A line of z/OS
        that was lost is lost for the server too: what it would see without
        this door, and what the alerts tell from an orderly end."""
        counts = {'to_server': 0, 'to_client': 0}
        ended = []

        async def one_way(reader, writer, way):
            reason = 'eof'
            try:
                while True:
                    data = await reader.read(RECV)
                    if not data:
                        break
                    writer.write(data)
                    await writer.drain()
                    counts[way] += len(data)
            except (OSError, ssl.SSLError, ConnectionError) as exc:
                reason = type(exc).__name__
            except asyncio.CancelledError:
                reason = 'closed'
            ended.append(f'{way}:{reason}')

        ways = [asyncio.ensure_future(one_way(c_reader, t_writer, 'to_server')),
                asyncio.ensure_future(one_way(t_reader, c_writer, 'to_client'))]
        done, pending = await asyncio.wait(ways, return_when=asyncio.FIRST_COMPLETED)
        c_writer.close()
        if all(way.endswith((':eof', ':closed')) for way in ended):
            t_writer.close()
        else:
            onward.lose()
            t_writer.transport.abort()
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        self.emit(event='door_line_closed', client=client, ended=ended, **counts)


class _Onward(socket.socket):
    """The socket of the door to the server."""
    _lost = False

    def lose(self):
        """Its close, from now, is a reset."""
        self._lost = True
        try:
            self.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER,
                            struct.pack('hh' if os.name == 'nt' else 'ii', 1, 0))
        except OSError:
            pass                                # it is closed

    def shutdown(self, how):
        # asyncio does it on Windows before each close, and the server would
        # see an orderly end.
        if not self._lost:
            super().shutdown(how)


def _text(endpoint):
    return None if endpoint is None else f'{endpoint[0]}:{endpoint[1]}'


class _Line:
    """S5 (review of S4, F3): one line's hold.  `again` asks the route;
    `header` is the first frame's header once read; the limit is set at the
    first hold and counts every look and connect after it."""

    def __init__(self, again, peer):
        self.again = again
        self.peer = peer
        self.header = None
        self.limit = None
        self.end = None
        self._started = None

    def start(self, limit):
        now = time.monotonic()
        self.limit, self._started, self.end = limit, now, now + limit

    def left(self):
        return 0.0 if self.end is None else self.end - time.monotonic()

    def spent(self):
        return 0.0 if self._started is None else time.monotonic() - self._started

    def device(self):
        if self.header is None:
            return None
        try:
            return HEADER.unpack(self.header)[4]
        except struct.error:
            return None


def main(argv=None):
    parser = argparse.ArgumentParser(description='ETAPE door')
    parser.add_argument('--listen', type=parse_endpoint, required=True,
                        help='where z/OS connects (HOST:PORT)')
    parser.add_argument('--server', type=parse_endpoint,
                        help="this node's server (on the loopback)")
    parser.add_argument('--forward', type=parse_endpoint,
                        help="the serving node's door, its --peer-listen (mutual TLS)")
    parser.add_argument('--peer-listen', type=parse_endpoint,
                        help='where other doors connect (mutual TLS)')
    parser.add_argument('--tls-cert')
    parser.add_argument('--tls-key')
    parser.add_argument('--tls-ca')
    parser.add_argument('--keepalive', type=tcp_keepalive.parse, default=tcp_keepalive.DEFAULT)
    args = parser.parse_args(argv)

    def emit(**event):
        event['time'] = time.strftime('%Y-%m-%dT%H:%M:%S')
        print(json.dumps(event), flush=True)
    try:
        door = Door(args.listen, args.server, args.forward, args.peer_listen,
                    args.tls_cert, args.tls_key, args.tls_ca, args.keepalive, emit=emit)
        door.start()
        certs.Certificates([door.certificates], says=True).start()
    except (ValueError, OSError, ssl.SSLError) as exc:
        parser.error(str(exc))
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        door.close()


if __name__ == '__main__':
    main()
