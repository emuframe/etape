"""Design 103 phase 2, step S4 (HA2_DESIGN 1.4, 1.6, 3.1-3.2): the node.

A node of an HA installation is this supervisor: one process that runs the
node's door (per_drive_door, with a route instead of a fixed target), a
thread that watches the lease, and the node's HA API; it starts the tape
server (per_drive_server.py) as its child **only while the node holds the
lease** (D2: a standby runs no server).  The configuration is the one file
on the shared store (D1); what differs per node is on the command line.

    python per_drive_node.py run CONFIG --node NODEA --node-dir D
        --listen 0.0.0.0:3520 --peer-listen 0.0.0.0:3522
        --advertise 192.0.2.10:3522 --server-port 3531 --ha-port 3536
        --tls-cert C --tls-key K --tls-ca CA [server options]
    python per_drive_node.py status CONFIG --ha-port 3536 [--json]
    python per_drive_node.py drain CONFIG --ha-port 3536 [--deadline S] [--hold S] [--stop]
        [--no-wait] [--api-port P]
    python per_drive_node.py release CONFIG --ha-port 3536 [--force] [--maintenance]
        [--deadline S] [--hold S] [--no-wait]
    python per_drive_node.py resume CONFIG --ha-port 3536
    python per_drive_node.py takeover CONFIG --ha-port 3537 --confirm-down NODEA
        [--powered-off] [--operator NAME] [--no-wait] [--wait S]

The start (HA2_DESIGN 1.4):

1. node.lock, a LOCAL file of --node-dir (busy: ANOTHER NODE PROCESS USES
   THIS NODE DIRECTORY); the node's id (node-id, made once); server.lock
   free (no server of this node still runs).
2. Refused: unbuffered I/O that fails in the lease directory (unless
   "direct_io": false); .etape-store-id missing while epochs exist, or a
   record that names another store; this node's name in the newest
   unreleased record or in its ask-<NODE> with another node_id (two
   machines with one name); the configuration's sha256 not the one of a
   live holder (its counter advances over 2H + 1 s): CONFIGURATION DIFFERS
   FROM THE HOLDER'S.  The T_take rule is the loader's.
3. The newest epoch E: none or RELEASED, the child acquires E + 1 (holder);
   E this node's (node_id) and not released, a restart in place; another
   node's, standby.

Restart in place: at once after a crash; after exit 76 (fenced) only when
T_io + margin has passed since the exit (its own stuck writes may still
land); at the start, with the node's own epoch not released (the
supervisor cannot know how its server ended), T_io + margin too.  At most
RESTART_LIMIT restarts in RESTART_WINDOW seconds; then the node stays
standby: ETAPE HA: SERVER FAILED 3 TIMES - NODE STAYS STANDBY.

Review of S4, F1: the rule is applied only on a read that can be trusted
(fresh_read).  A listing that fails, no epoch listed after this node has
seen one (epochs are never all removed) or while the store has its
identity, or a newest record that is not whole: the lease is NOT KNOWN;
the node keeps its state (a pending restart stays pending, a standby
stays standby, a holder holds) and looks again after `watch` seconds,
with ETAPE HA: THE LEASE IS NOT KNOWN (why) - NODE n STAYS state once a
minute.  A child that exits 75 is not "another node won" before a fresh
read says so: the newest epoch this node's and not released is the
restart rule, with its wait (T_io + margin).

The child is started with --door-preamble, --watch-parent (it stops in
order when the pipe to this process closes: a server never outlives its
node), --ha-door (--advertise) and --ha-api, on the loopback at
--server-port.  Exit codes: 0 released, 75 not the holder (standby), 76
fenced, other a crash.

A standby writes ask-<NODE> every ASK_EVERY seconds with a new nonce; the
holder's server copies it into its record's echo; the latency of each echo
is kept and shown (HA2_DESIGN 1.6: over 2H + 2 s, LEASE READS NOT
QUALIFIED).  Phase 2 takes over nothing by itself: a silent holder is only
reported, ETAPE HA: HOLDER n SILENT FOR s S - TAKEOVER NEEDS THE OPERATOR,
once a minute.  A standby acquires a RELEASED epoch (the next epoch, by
exclusive create: of two, one wins and the other's child exits 75).

The HA API (--ha-port, the loopback only, the bearer token of the store's
.etape-api-token, D5): GET /api/v1/ha (this node, the lease record, the
standbys, beat and echo latencies, the last refusals; S5: the holder's
drain, the maintenance, the abstention) and GET /api/v1/health.  B2: GET
/api/v1/ready, open like health: 200 only on the node whose server holds
the epoch HELD (the one an orchestrator sends traffic to), else 503 and
the reasons (a standby, a node starting, a drain).

S5 (HA2_DESIGN 5, SRV-04): the drain and the planned release.
- POST /api/v1/ha/drain {deadline_seconds, hold_seconds, stop} on the
  holder's node: the node writes the command, one JSON line, to its
  server's stdin (the pipe of --watch-parent) and answers what the server
  replies in the epoch record ("reply", its id; per_drive_drain): 202 and
  the drain, 409 and the refusal (NO STANDBY NODE TO HAND OVER TO, ...),
  504 when no reply came in pace['answer'] seconds.  The record's "drain"
  (state, tries, volumes mounted, seconds left) is the progress every
  node's GET shows.
- POST /api/v1/ha/release {force, maintenance, deadline_seconds,
  hold_seconds}: without force, a drain that stops the service (no
  standby needed); with force, the release at once (the door holds new
  lines from that moment).  maintenance: the node abstains until resume
  (the file `maintenance` in --node-dir: a restart of the node keeps it);
  on a standby, maintenance alone.
- POST /api/v1/ha/resume: the maintenance ends, and the abstention.
After its server released (exit 0) the node abstains pace['abstain']
seconds (for ever in maintenance), then acquires a free lease again if no
node took it.  A standby that a RELEASED record does not name in "to"
waits pace['to_wait'] seconds before it tries (a hint, not a rule).

Review of S5, F1 (a hand-over never goes to a node that will not take
the epoch):
- the ask says what the node will do: MAINTENANCE in maintenance;
  ABSTAIN in its abstention or after it gave up (RESTART_LIMIT); else
  STANDBY.  Only a STANDBY is a node a drain hands over to
  (Lease.fresh_standbys); the ask is written again at once when it changes;
- the abstention keeps the node off the free epoch it released (or the
  one it tried to follow after a 75), and ends when another node serves a
  newer epoch (it was taken: nothing is left to abstain from), so a drain
  back to this node within the abstention finds a standby;
- a RELEASED record whose "to" names this node: it ends its abstention at
  once and takes the epoch (not in maintenance, not after it gave up);
- the releaser of a hand-over (a drain without stop or force) whose epoch
  no node took in pace['take_back'] seconds takes it back (exclusive
  create still decides); after a stop or a force, the abstention as
  before; in maintenance, never.

Design 181.3: the node looks at its certificate, its key and the CA, and the
door takes the new ones with no restart (its lines go on).  It has no alerts:
one that ends in 30 days is a line in its log, a day, and a warning of GET
/api/v1/ha, which has the dates.  Its server, which has the alerts, hears the
same from it, on its stdin (tell_dates): it does not look at the files.  The HA
API is plain HTTP on the loopback: it has no certificate.

The door holds a line while this node's own server is RELEASING (the
record's drain) or after a release --force, and holds instead of refusing
when its server does not answer while DRAINING (it stops in order); a
standby's door holds while the holder's record says RELEASING.

S6 (HA2_DESIGN 4.1, the user's D4): the operator's take-over of a dead
node, on a standby: `takeover --confirm-down NODEA [--powered-off]
[--operator NAME]`, or POST /api/v1/ha/takeover {confirm_down,
powered_off, operator} (the token, D5).  Seven checks in order; the first
that fails is the answer (409, with the check's number) and nothing
changes:
1. this node is a standby: no child, no restart pending, not in
   maintenance, not stopping (NOT A STANDBY);
2. a fresh read: the newest epoch is held by the node named, not
   released (HOLDER IS n, NOT NODEA; released or none: no take-over);
3. fresh unbuffered reads over 2H + 1 s: the counter does not move
   (HOLDER NODEA IS ALIVE (COUNTER ADVANCES)), no override;
4. ETPQ to the holder's door: an answer HOLDER, or STARTING (a live
   child: the review of S4, F8) refuses (HOLDER NODEA ANSWERS ON THE
   LINK), no override; an answer RESTARTING (its supervisor lives, its
   server is gone) refuses only while the silence this node saw is under
   T_take + pace['restart_grace'] (10 s) and neither --powered-off nor a
   fence_command that returned 0 (run here for it) is given (HOLDER NODEA
   IS RESTARTING (SILENT s S) - WAIT n S MORE OR STOP ITS NODE): the review
   of S6, F1, a node that lost its path to the store answers RESTARTING
   for ever; no answer proves nothing and changes nothing;
5. the silence this node saw is T_take or more, or --powered-off, or the
   fence_command returned 0 (WAIT s S MORE, OR CONFIRM POWERED OFF);
6. the fence_command, if configured (run after 1-4 with the old node, its
   door and its epoch, once: in 4 already for an answer RESTARTING;
   pace['fence'] seconds, 30), returned 0 (FENCE COMMAND FAILED RC=n;
   --powered-off goes on, with a warning);
7. the echo qualification of the reads (HA2_DESIGN 1.6): a warning only.
Then, under the control loop's lock, checks 1 and 3 once more on a fresh
read, ask-<NODE> TAKING, and the child for epoch N + 1 with --ha-takeover
(the old epoch, node_id and counter it may take over, the operator,
powered_off, fenced, the silence: from.how "operator"); ETAPE HA: NODE b
TAKES OVER EPOCH n FROM a (OPERATOR o, SILENT s S|POWERED OFF|FENCED).
The new server rebuilds what any start does (4.2), says ETAPE HA: NODE b
SERVES EPOCH n (m VOLUMES OF EPOCH n-1 VERIFIED, k RETAINED) and journals
both lines (ha.takeover).  The door holds lines meanwhile.
"""
import argparse
from collections import deque, namedtuple
from dataclasses import dataclass, field
import getpass
import hashlib
import hmac
from http.server import ThreadingHTTPServer
import json
import logging
import math
import os
from pathlib import Path
import secrets
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))
from per_drive_answer import AnsweringHandler, ClientGone, QUEUE  # noqa: E402
import per_drive_certs as certs  # noqa: E402
import per_drive_door as doors  # noqa: E402
import per_drive_fence as fence  # noqa: E402
import per_drive_lab  # noqa: E402
from per_drive_process import apply_umask, parse_umask, stop_on_signals  # noqa: E402
import per_drive_rawio as rawio  # noqa: E402
import per_drive_reading as reading  # noqa: E402
from per_drive_clock import clock  # noqa: E402
from per_drive_cloudconfig import _is_loopback  # noqa: E402
from per_drive_config import load_server_configuration  # noqa: E402
from per_drive_drain import NO_STANDBY, WAITING_STANDBY, drain_fields  # noqa: E402
from per_drive_ha import (EXIT_FENCED, EXIT_NOT_HOLDER, EXIT_RELEASED, SERVER_LOCK,  # noqa: E402
                          HaRefused, NodeLock, NotTheHolder, node_identity, takeover_confirm,
                          takeover_text)
from per_drive_layout import state_path  # noqa: E402
from per_drive_lease import (LeaseError, Seen, SilenceWatch, Standby, check_node,  # noqa: E402
                             lease_directory, list_epochs, look_epoch, look_newest, read_asks,
                             read_store_id, watch_counter)

SERVER = Path(__file__).resolve().parent / 'per_drive_server.py'
NODE_LOCK = 'node.lock'
TOKEN_FILE = '.etape-api-token'         # per_drive_api.TOKEN_FILE
SERVING = ('HELD', 'DRAINING')
# HA2_DESIGN 1.4, 1.6, 3.1: the pace of a node.
PACE = {'watch': 1.0,           # seconds between two fresh reads of the lease
        'ask': 5.0,             # seconds between two ask-<NODE> of a standby
        'report': 60.0,         # a silent holder said at most once in this many seconds
        'unknown': 60.0,        # a lease that cannot be read said at most once in this many seconds
        'window': 300.0,        # ... and at most `limit` restarts in this many seconds
        'limit': 3,
        'abstain': 60.0,        # after its own server released, no acquire for this long
        'stop_bound': 60.0,     # seconds the child gets to stop in order at the node's stop
        'tick': 0.2,            # the control loop's period
        'hold_unit': doors.HOLD_UNIT, 'hold_control': doors.HOLD_CONTROL,
        'hold_look': doors.HOLD_LOOK,
        # S5 (review of S4, F3): a forwarded stream held by the holder's door
        'peer_hold_unit': doors.PEER_HOLD_UNIT, 'peer_hold_control': doors.PEER_HOLD_CONTROL,
        'answer': 6.0,          # S5: seconds the HA API waits for its server's reply
        'to_wait': 3.0,         # S5: a standby a RELEASED record does not name waits this long
        'take_back': 10.0,      # S5 F1: a hand-over no node took, taken back after this long
        'link': doors.CONNECT_TIMEOUT,  # S6: seconds the link veto's ETPQ may take
        'fence': 30.0,          # S6: seconds the fence_command may take (HA2_DESIGN 4.3)
        'certs': certs.LOOK,    # design 181: seconds between two looks at the certificates
        # Review of S6, F1: an answer RESTARTING vetoes a take-over only while
        # this node's silence is under T_take + this many seconds (the old
        # node's restart in place is due about T_take after its last renewal).
        'restart_grace': 10.0}
MAINTENANCE_FILE = 'maintenance'
# Lab tests only: a JSON object that changes the pace above (small times).
TEST_PACE = 'ETAPE_TEST_NODE_PACE'
# A pass-through option the node gives its child itself.
OWN_OPTIONS = ('--host', '--port', '--node', '--node-dir', '--ha-acquire', '--door-preamble',
               '--ha-door', '--ha-api', '--watch-parent', '--ha-takeover')
REFUSALS_KEPT = 20
ECHOES_KEPT = 1000
MAX_BODY = 4096
# S5: the HA API's POST routes; S6: takeover.
HA_ACTIONS = {'/api/v1/ha/drain': 'drain', '/api/v1/ha/release': 'release',
              '/api/v1/ha/resume': 'resume', '/api/v1/ha/takeover': 'takeover'}
# S6 (HA2_DESIGN 4.1): the take-over's body; the ETPQ answers that refuse it.
TAKEOVER_FIELDS = ('confirm_down', 'powered_off', 'operator')
OPERATOR_MAX = 64
UNNAMED = 'UNNAMED'
LINK_VETO = ('HOLDER', 'STARTING', 'RESTARTING')


class NodeRefused(Exception):
    """The node does not start; the text is the operator's."""


class NodeAnswer(Exception):
    """S5: an HA API request answered with an error (status, text); S6:
    `extra`, more keys of the answer (the take-over's check and checks)."""

    def __init__(self, status, text, **extra):
        super().__init__(text)
        self.status, self.text, self.extra = status, text, extra


def _fields(body, allowed):
    """S5: a POST body with only `allowed` keys, checked as the server
    checks it (per_drive_drain.drain_fields): 400 at once, not a reply."""
    body = {} if body is None else body
    if not isinstance(body, dict):
        raise NodeAnswer(400, 'The body is a JSON object')
    unknown = sorted(set(body) - set(allowed))
    if unknown:
        raise NodeAnswer(400, f'Unknown keys: {", ".join(unknown)}')
    try:
        if 'stop' in allowed:
            drain_fields(body)
        elif allowed:
            drain_fields({k: v for k, v in body.items() if k != 'maintenance'}, release=True)
    except ValueError as exc:
        raise NodeAnswer(400, str(exc)) from None
    return dict(body)


def pace_from_environment():
    pace = dict(PACE)
    text = per_drive_lab.get(TEST_PACE)
    if text:
        extra = json.loads(text)
        unknown = sorted(set(extra) - set(PACE))
        if unknown:
            raise ValueError(f'{TEST_PACE}: unknown keys {", ".join(unknown)}')
        pace.update(extra)
    return pace


def config_digest(path):
    """The sha256 of the configuration file, as the epoch record has it."""
    return hashlib.sha256(reading.read_bytes(path)).hexdigest()


def _not_listed(exc):
    return f'THE LEASE DIRECTORY IS NOT READABLE ({type(exc).__name__}: {exc})'


def _none_listed(epoch):
    return f'NO EPOCH IS LISTED, BUT EPOCH {epoch} WAS SEEN'


def endpoint_text(endpoint):
    host, port = endpoint
    return f'[{host}]:{port}' if ':' in host else f'{host}:{port}'


def parse_door(text):
    """A record's "door" (HOST:PORT) or None."""
    if not isinstance(text, str) or not text:
        return None
    host, _, port = text.rpartition(':')
    if not host or not port.isdigit() or not 0 < int(port) <= 65535:
        return None
    return host.strip('[]'), int(port)


def start_rule(seen, node_id):
    """HA2_DESIGN 1.4 step 3 on a fresh read of the newest epoch: 'holder'
    (none, or RELEASED: acquire the next), 'restart' (this node's, not
    released) or 'standby' (another node's, or not readable: no change)."""
    if seen.epoch is None:
        return 'holder'
    record = seen.record
    if record is None:
        return 'standby'
    if record['state'] == 'RELEASED':
        return 'holder'
    if record['node_id'] == node_id:
        return 'restart'
    return 'standby'


# --------------------------------------------------------------------------
# The view and the routes (pure: no I/O, the door's loop calls them)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class View:
    """What the watcher read last.  epoch/record: the newest whole record
    (kept across a torn read); newest: the newest epoch listed; since:
    clock() when this node first read the record's current counter."""
    newest: int = None
    epoch: int = None
    record: dict = None
    since: float = None
    at: float = None
    torn: int = 0
    error: str = None
    read_ms: float = 0.0
    asks: dict = field(default_factory=dict)

    def silence(self, now):
        return 0.0 if self.since is None else max(0.0, now - self.since)


# node_id: this node's; child_epoch: the epoch its live child was started
# for (None: no live child); restarting: a restart in place is pending;
# server: the child's address on the loopback; hold: the route's hold;
# releasing (S5): this node told its live child to release at once.
Mine = namedtuple('Mine', 'node_id child_epoch restarting server hold releasing',
                  defaults=(False,))


def releasing(record):
    """S5: the record's drain says its server is releasing the epoch."""
    drain = record.get('drain') if record else None
    return isinstance(drain, dict) and drain.get('state') == 'RELEASING'


def _own_server(view, mine):
    """S5: this node holds: its server, held when it releases, and held
    (not refused) when it does not answer while DRAINING."""
    if mine.releasing or releasing(view.record):
        return ('hold', mine.hold)
    if view.record['state'] == 'DRAINING':
        return ('server', mine.server, mine.hold)
    return ('server', mine.server)


def _superseded(view, mine):
    return mine.child_epoch is not None and ((view.newest or 0) > mine.child_epoch or (
        view.record is not None and view.record['epoch'] > mine.child_epoch))


def holds(view, mine):
    """This node's live child holds the newest epoch and serves."""
    record = view.record
    return (mine.child_epoch is not None and record is not None
            and record['epoch'] == mine.child_epoch and record['node_id'] == mine.node_id
            and record['state'] in SERVING and not _superseded(view, mine))


def client_route(view, mine, now):
    """HA2_DESIGN 3.1-3.2: where a z/OS line goes."""
    if mine.child_epoch is not None and not _superseded(view, mine):
        if holds(view, mine):
            return _own_server(view, mine)
        return ('hold', mine.hold)                  # this node's child is starting
    if mine.restarting:
        return ('hold', mine.hold)                  # ... or about to
    record = view.record
    if record is None:
        if view.newest is None:
            return ('refuse', doors.NO_HOLDER_YET)
        return ('hold', mine.hold)                  # an epoch not read whole yet
    if view.newest is not None and view.newest > record['epoch']:
        return ('hold', mine.hold)                  # a newer epoch, not read whole yet
    if record['state'] == 'RELEASED':
        return ('hold', mine.hold)
    if view.silence(now) > float(record['t_stop']):
        return ('refuse', doors.holder_silent(record['node']))
    if record['state'] == 'STARTING' or record['node_id'] == mine.node_id:
        return ('hold', mine.hold)                  # never to its own door
    if releasing(record):
        return ('hold', mine.hold)                  # S5: the holder hands its epoch over
    door = parse_door(record.get('door'))
    if door is None:
        return ('refuse', doors.holder_unreachable(record['node']))
    return ('door', door, record['epoch'], record['node'])


def peer_route(view, mine, epoch):
    """A stream another door forwarded for `epoch`: to this node's server
    only when its live child holds that epoch or a newer one (a restart in
    place gives the same node a newer epoch while the other door still
    names the older); while that child starts, or a restart is pending for
    this node's own epoch, hold; else DOOR: NOT THE HOLDER.  Never to
    another door (invariant 6)."""
    if mine.child_epoch is not None:
        if _superseded(view, mine) or epoch > mine.child_epoch:
            return ('refuse', doors.NOT_THE_HOLDER)
        if holds(view, mine):
            return _own_server(view, mine)
        return ('hold', mine.hold)
    record = view.record
    if (mine.restarting and record is not None and record['node_id'] == mine.node_id
            and epoch <= record['epoch']):
        return ('hold', mine.hold)
    return ('refuse', doors.NOT_THE_HOLDER)


def query_answer(view, mine, node):
    """ETPQ (HA2_DESIGN 1.6): who this node is, for the link veto."""
    record = view.record
    if holds(view, mine):
        return {'node': node, 'state': 'HOLDER', 'epoch': mine.child_epoch,
                'counter': record['counter']}
    if mine.child_epoch is not None:
        state = 'STARTING'
    elif mine.restarting:
        state = 'RESTARTING'
    else:
        state = 'STANDBY'
    return {'node': node, 'state': state, 'epoch': view.epoch,
            'counter': record['counter'] if record is not None else None}


# --------------------------------------------------------------------------
# S6: the take-over's checks that need no I/O (HA2_DESIGN 4.1)
# --------------------------------------------------------------------------

def takeover_fields(body):
    """POST /api/v1/ha/takeover: (confirm_down, powered_off, operator);
    NodeAnswer 400 for anything else."""
    body = {} if body is None else body
    if not isinstance(body, dict):
        raise NodeAnswer(400, 'The body is a JSON object')
    unknown = sorted(set(body) - set(TAKEOVER_FIELDS))
    if unknown:
        raise NodeAnswer(400, f'Unknown keys: {", ".join(unknown)}')
    down = body.get('confirm_down')
    try:
        check_node(down)
    except LeaseError as exc:
        raise NodeAnswer(400, f'confirm_down: {exc}') from None
    powered_off = body.get('powered_off', False)
    if not isinstance(powered_off, bool):
        raise NodeAnswer(400, 'powered_off is true or false')
    operator = body.get('operator', UNNAMED)
    if (not isinstance(operator, str) or not 1 <= len(operator) <= OPERATOR_MAX
            or not operator.isascii() or not operator.isprintable()):
        raise NodeAnswer(400, f'operator is 1-{OPERATOR_MAX} printable ASCII characters')
    return down, powered_off, operator


def holder_refusal(seen, confirm_down, node_id):
    """Check 2 on a fresh, whole read of the newest epoch: the refusal, or
    None when it is held by the node named (not released, not this one)."""
    if seen.epoch is None:
        return 'NO EPOCH YET: NO TAKE-OVER IS NEEDED'
    record = seen.record
    if record['state'] == 'RELEASED':
        return f'EPOCH {seen.epoch} IS RELEASED: NO TAKE-OVER IS NEEDED'
    if record['node_id'] == node_id:
        return f'EPOCH {seen.epoch} IS THIS NODE\'S ({record["node"]}): NOT A TAKE-OVER'
    if record['node'] != confirm_down:
        return f'HOLDER IS {record["node"]}, NOT {confirm_down}'
    return None


def restart_veto_end(silence, until, powered_off, fenced):
    """Review of S6, F1: why an answer RESTARTING no longer vetoes the
    take-over, or None while it does.  `until`: T_take + pace
    ['restart_grace']; `fenced`: None, or (ok, text) of the fence_command."""
    if powered_off:
        return 'POWERED OFF'
    if fenced is not None and fenced[0]:
        return fenced[1]
    if silence >= until:
        return f'SILENT {silence:.1f} S >= {until:g} S'
    return None


def link_refusal(holder, answer, silence, until, powered_off=False, fenced=None):
    """Check 4 (HA2_DESIGN 1.6, the review of S4, F8): an ETPQ answer that
    says the holder's node lives with a server, or about to start one.
    HOLDER and STARTING (a live child) refuse, no override.  RESTARTING (its
    supervisor lives, its server is gone) refuses only while this node's
    silence is under `until` (T_take + pace['restart_grace']) and the
    take-over does not rest on --powered-off or on a fence_command that
    returned 0 (the review of S6, F1: a node that lost its path to the store
    stays RESTARTING for ever).  None: no answer, a node that will not serve
    (STANDBY), or a RESTARTING whose veto has ended."""
    if not isinstance(answer, dict) or answer.get('state') not in LINK_VETO:
        return None
    state = answer['state']
    other = answer.get('node')
    if state == 'RESTARTING':
        if restart_veto_end(silence, until, powered_off, fenced) is not None:
            return None
        detail = ([] if other == holder else [f'BY {other}']) + [f'SILENT {int(silence)} S']
        text = (f'HOLDER {holder} IS RESTARTING ({", ".join(detail)}) - WAIT '
                f'{max(1, math.ceil(until - silence))} S MORE OR STOP ITS NODE')
        return text + (f' ({fenced[1]})' if fenced is not None else '')
    detail = [] if state == 'HOLDER' else [state]
    if other != holder:
        detail.insert(0, f'BY {other}')
    return f'HOLDER {holder} ANSWERS ON THE LINK' + (f' ({" ".join(detail)})' if detail else '')


def confirm_check(silence, take, powered_off, fenced):
    """Checks 5 and 6.  `fenced`: None without a fence_command, else (ok,
    text) of its run.  Returns (n, refusal) or (None, warnings)."""
    fence_ok = fenced is not None and fenced[0]
    if not (silence >= take or powered_off or fence_ok):
        text = f'WAIT {max(1, math.ceil(take - silence))} S MORE, OR CONFIRM POWERED OFF'
        return 5, text + (f' ({fenced[1]})' if fenced is not None else '')
    if fenced is not None and not fence_ok:
        if not powered_off:
            return 6, fenced[1]
        return None, [f'{fenced[1]} - TAKEN OVER ON THE OPERATOR\'S POWERED OFF']
    return None, []


def echo_warning(echoes, limit, qualified):
    """Check 7 (HA2_DESIGN 1.6): the echoes this node saw while the holder
    renewed are the evidence that its reads are fresh.  None, or the
    warning (never a refusal in phase 2)."""
    if not echoes:
        return 'LEASE READS NOT QUALIFIED (NO ECHO SEEN BY THIS NODE)'
    values = sorted(echoes)
    last = echoes[-1]
    p99 = values[min(len(values) - 1, int(0.99 * len(values)))]
    if last > limit or p99 > limit or qualified is False:
        return (f'LEASE READS NOT QUALIFIED (ECHO LAST {last * 1000:.0f} MS, P99 '
                f'{p99 * 1000:.0f} MS, LIMIT {limit * 1000:.0f} MS)')
    return None


# --------------------------------------------------------------------------
# The node
# --------------------------------------------------------------------------

@dataclass
class Child:
    proc: object
    epoch: int
    started: float
    takeover: dict = None           # S6: the note of an operator's take-over


class Node:
    def __init__(self, config_path, node, node_dir, listen, peer_listen, advertise, server_port,
                 ha_port, tls_cert, tls_key, tls_ca, server_options=(), pace=None,
                 door_keepalive=None, emit=None, python=None):
        self.config_path = Path(config_path).resolve(strict=True)
        try:
            self.server_config = load_server_configuration(self.config_path)
        except (ValueError, OSError) as exc:
            raise NodeRefused(f'THE CONFIGURATION IS NOT LOADED: {exc}') from None
        if self.server_config.ha is None:
            raise NodeRefused('THE CONFIGURATION HAS NO "ha": START THE SERVER WITHOUT A NODE')
        # Design 114, step S3: its door would have to end the TLS.  Its server
        # refuses to start for the same reason, and would be tried for ever.
        if (any(system.tls != 'off' for system in self.server_config.systems)
                or any(option.startswith('--etp2-tls') for option in server_options)):
            raise NodeRefused('TLS ON THE ETP2 PORT IS NOT SUPPORTED YET WITH HIGH AVAILABILITY: '
                              'TAKE OUT "tls" OF THE SYSTEMS AND --etp2-tls-*')
        try:
            self.node = check_node(node)
        except LeaseError as exc:
            raise NodeRefused(str(exc)) from None
        self.node_dir = Path(node_dir)
        self.listen, self.peer_listen = listen, peer_listen
        self.advertise = advertise
        self.server = ('127.0.0.1', int(server_port))
        self.ha_port = int(ha_port)
        self.tls = (str(tls_cert), str(tls_key), str(tls_ca))
        self.server_options = list(server_options)
        self.pace = dict(PACE, **(pace or {}))
        self.door_keepalive = door_keepalive
        self.python = python or sys.executable
        self.times = self.server_config.ha.times
        self.direct_io = self.server_config.ha.direct_io
        self.fence_command = self.server_config.ha.fence_command      # S6 (4.3)
        self.primary = self.server_config.primary.tape_directory
        self.lease_dir = lease_directory(self.primary)
        self.token_path = state_path(self.primary, TOKEN_FILE)
        self.digest = config_digest(self.config_path)
        self._out = threading.Lock()
        self.emit = emit or self._print
        self.node_id = None
        self.lock = None
        self.door = None
        self.certificates = None            # design 181: who looks at those of the door
        self._told_dates = None             # (the server, what it was told of them)
        self.api = None
        self.standby = None
        self.view = View()
        self._silence = SilenceWatch()
        self._watch_stop = threading.Event()
        self._watcher = None
        self._next_ask = 0.0
        self.echoes = deque(maxlen=ECHOES_KEPT)
        self.refusals = deque(maxlen=REFUSALS_KEPT)
        self.child = None
        self.last_child = None
        self.restart_at = None
        self.restart_failure = False
        self.restart_refused = False        # the pending look follows a 75 (F1)
        self.seen_epoch = None              # the newest epoch this node has seen listed (F1)
        self._next_look = 0.0               # a standby's next fresh read after an unknown one
        self._unknown = None                # while the lease is not known: why, since, where
        self._unknown_next = 0.0
        self._unknown_lock = threading.Lock()
        self.restarts = []
        self.given_up = False
        self.abstain_until = 0.0
        self.abstain_epoch = None           # S5 F1: the free epoch the abstention keeps off
        self.take_back_at = math.inf        # S5 F1: when a hand-over no node took is taken back
        self._asked = None                  # S5 F1: the state of the last ask written
        self.maintenance = False            # S5: no free lease taken until resume
        self.releasing = None               # S5: the epoch this node told to release at once
        self.last_drain = None              # S5: the last drain a record carried
        self._pipe = threading.Lock()       # S5: one command at a time on the child's stdin
        # S6: the control loop's tick and a take-over's last step (its checks
        # again, then the child) never run at once; one take-over at a time;
        # the ask written by one thread at a time; the take-over under way
        # (its note: the ask says TAKING) and the last one tried.
        self._control = threading.Lock()
        self._takeover_lock = threading.Lock()
        self._ask_lock = threading.Lock()
        self.taking = None
        self.takeover_last = None
        self.stopping = False
        self._next_report = 0.0
        self._qualified = None

    # -- output ------------------------------------------------------------
    def _print(self, event):
        line = json.dumps(dict(event, time=time.strftime('%Y-%m-%dT%H:%M:%S')))
        with self._out:
            sys.stdout.write(line + '\n')
            sys.stdout.flush()

    def _door_event(self, **event):
        if event.get('event') == 'door_refused':
            self.refusals.append({'time': time.strftime('%Y-%m-%dT%H:%M:%S'),
                                  **{k: v for k, v in event.items() if k != 'event'}})
        self.emit(event)

    # -- what the routes read ----------------------------------------------
    def mine(self):
        """Who this node is now.  A server that has ended is a restart
        pending until the control loop has set what follows, and the loop
        sets that before it takes away what was (child_ended, evaluate): the
        line that the end cut comes back at once, and is held, not refused."""
        while True:                     # the two of one moment
            child, restarting = self.child, self.restart_at is not None
            if child is self.child:
                break
        alive = child is not None and child.proc.poll() is None
        return Mine(self.node_id, child.epoch if alive else None,
                    restarting or (child is not None and not alive), self.server,
                    self.pace['hold_unit'], alive and self.releasing == child.epoch)

    def route(self, line, epoch=None):
        if line == 'peer':
            return peer_route(self.view, self.mine(), epoch)
        return client_route(self.view, self.mine(), clock())

    def query(self):
        return query_answer(self.view, self.mine(), self.node)

    def state(self):
        if self.stopping:
            return 'STOPPING'
        mine = self.mine()
        if holds(self.view, mine):
            return 'HOLDER'
        if mine.child_epoch is not None:
            return 'STARTING'
        if mine.restarting:
            return 'RESTARTING'
        return 'STANDBY'

    def readiness(self):
        """B2 (operations): GET /api/v1/ready of the node: 200 when this
        node's server holds the newest epoch and its record says HELD (it
        listens and admits mounts), else 503 and why (the node's state, or
        the epoch DRAINING).  Memory only, no lease read."""
        state = self.state()
        record = self.view.record
        if state != 'HOLDER':
            return 503, {'status': 'not ready', 'reasons': [f'NODE {state}']}
        if record is None or record.get('state') != 'HELD':
            return 503, {'status': 'not ready',
                         'reasons': [f'HA: EPOCH {(record or {}).get("state") or "NOT HELD"}']}
        return 200, {'status': 'ready', 'node_state': state}

    # -- the start (HA2_DESIGN 1.4 steps 1-3) ------------------------------
    def start(self):
        fence.make_dir(self.node_dir, parents=True, exist_ok=True)
        try:
            self.lock = NodeLock(self.node_dir / NODE_LOCK,
                                 busy='ANOTHER NODE PROCESS USES THIS NODE DIRECTORY').acquire()
        except NotTheHolder as exc:
            raise NodeRefused(str(exc)) from None
        try:
            self._start()
        except BaseException:
            self.close()
            raise

    def _start(self):
        try:
            self.node_id = node_identity(self.node_dir)
        except HaRefused as exc:
            raise NodeRefused(str(exc)) from None
        self.maintenance = (self.node_dir / MAINTENANCE_FILE).is_file()     # S5
        try:
            NodeLock(self.node_dir / SERVER_LOCK,
                     busy='A SERVER OF THIS NODE STILL RUNS').acquire().close()
        except NotTheHolder as exc:
            raise NodeRefused(str(exc)) from None
        seen = self.checks()
        self.saw(seen.epoch)
        self.standby = Standby(self.lease_dir, node=self.node, node_id=self.node_id,
                               door=endpoint_text(self.advertise), direct_io=self.direct_io)
        self._read_once(ask=False)                # the first view, before the door
        tls_cert, tls_key, tls_ca = self.tls
        self.door = doors.Door(listen=self.listen, peer_listen=self.peer_listen,
                               tls_cert=tls_cert, tls_key=tls_key, tls_ca=tls_ca,
                               route=self.route, query=self.query, emit=self._door_event,
                               hold_unit=self.pace['hold_unit'],
                               hold_control=self.pace['hold_control'],
                               hold_look=self.pace['hold_look'],
                               peer_hold_unit=self.pace['peer_hold_unit'],
                               peer_hold_control=self.pace['peer_hold_control'],
                               **({'keepalive': self.door_keepalive}
                                  if self.door_keepalive is not None else {}))
        self.door.start()
        self.certificates = certs.Certificates([self.door.certificates], says=True,
                                               every=self.pace['certs'],
                                               then=self.tell_dates).start()
        self.api = HaApi(self, ('127.0.0.1', self.ha_port)).start()
        rule = start_rule(seen, self.node_id)
        if rule == 'holder' and self.maintenance:
            rule = 'maintenance'                    # S5: a free lease is not taken
        self.emit({'event': 'node_started', 'node': self.node, 'node_id': self.node_id,
                   'rule': rule, 'newest': seen.epoch, 'maintenance': self.maintenance,
                   'holder': seen.record['node'] if seen.record else None,
                   'config': self.digest, 'times': self.times.describe(),
                   'door': {k: endpoint_text(v) for k, v in self.door.addresses.items()},
                   'advertise': endpoint_text(self.advertise),
                   'server': endpoint_text(self.server), 'ha_api': self.api_url})
        logging.warning('ETAPE HA: NODE %s STARTED (%s), NEWEST EPOCH %s', self.node,
                        rule.upper(), seen.epoch if seen.epoch is not None else 'NONE')
        if rule == 'holder':
            self.spawn((seen.epoch or 0) + 1, counted=False)
        elif rule == 'restart':
            # Its own epoch, not released: how its server ended is not
            # known here, so as after a fence: T_io + margin from now.
            wait = self.times.io + self.times.margin
            logging.warning('ETAPE HA: EPOCH %d IS THIS NODE\'S AND NOT RELEASED - RESTART IN '
                            'PLACE IN %g S', seen.epoch, wait)
            self.restart_at, self.restart_failure = clock() + wait, False
        else:
            self.emit({'event': 'node_standby', 'node': self.node, 'epoch': seen.epoch,
                       'holder': seen.record['node'] if seen.record else None})
        self._watcher = threading.Thread(target=self._watch, name='etape-node-watch', daemon=True)
        self._watcher.start()

    @property
    def api_url(self):
        return f'http://127.0.0.1:{self.api.port if self.api else self.ha_port}'

    def checks(self):
        """HA2_DESIGN 1.4 step 2; the fresh read of the newest epoch."""
        directory = self.lease_dir
        if self.direct_io:
            probe = next((p for p in (directory, directory.parent, Path(self.primary))
                          if p.is_dir()), None)
            if probe is None:
                raise NodeRefused(f'THE STORE IS NOT REACHABLE: {self.primary}')
            result = rawio.check_directory(probe, direct_io=True)
            if not result['ok']:
                raise NodeRefused(f'UNBUFFERED I/O FAILS IN {probe}: {result["error"]} '
                                  '("direct_io": false only for a local-disk test)')
        epochs = list_epochs(directory)
        try:
            stored = read_store_id(directory)
        except LeaseError as exc:
            raise NodeRefused(str(exc)) from None
        if stored is None and epochs:
            raise NodeRefused(f'STORE ID MISSING WHILE EPOCHS EXIST ({directory})')
        seen = look_newest(directory, direct_io=self.direct_io)
        record = seen.record
        if record is not None and stored is not None and record['store'] != stored:
            raise NodeRefused(f'EPOCH {seen.epoch} NAMES STORE {record["store"]}, NOT {stored}')
        if (record is not None and record['node'] == self.node and record['state'] != 'RELEASED'
                and record['node_id'] != self.node_id):
            raise NodeRefused(f'NODE {self.node} HOLDS EPOCH {seen.epoch} WITH ANOTHER NODE ID '
                              f'({record["node_id"]}): TWO MACHINES WITH ONE NAME')
        ask = read_asks(directory, direct_io=self.direct_io).get(self.node)
        if ask is not None and ask.record is not None and ask.record['node_id'] != self.node_id:
            raise NodeRefused(f'NODE {self.node} IS USED WITH ANOTHER NODE ID '
                              f'({ask.record["node_id"]}) IN {directory / ("ask-" + self.node)}: '
                              'TWO MACHINES WITH ONE NAME')
        if (record is not None and record['state'] != 'RELEASED'
                and record['node_id'] != self.node_id):
            seconds = 2 * min(float(record['h']), 60.0) + 1.0
            watch = watch_counter(directory, seconds, direct_io=self.direct_io)
            live = watch['advances'] and watch['state'] != 'RELEASED'
            config = (watch['record'] or record).get('config')
            if config != self.digest:
                if live:
                    raise NodeRefused(f'CONFIGURATION DIFFERS FROM THE HOLDER\'S (HOLDER '
                                      f'{watch["node"]}, EPOCH {watch["epoch"]})')
                logging.warning('ETAPE HA: THE CONFIGURATION DIFFERS FROM THE ONE OF EPOCH %s '
                                '(ITS HOLDER %s IS SILENT)', seen.epoch, record['node'])
            seen = look_newest(directory, direct_io=self.direct_io)
        return seen

    # -- the watcher (thread etape-node-watch) -----------------------------
    def _watch(self):
        while not self._watch_stop.wait(self.pace['watch']):
            try:
                self._read_once()
            except Exception as exc:          # never let the watcher die quietly
                logging.warning('ETAPE HA: LEASE READ FAILED: %s: %s', type(exc).__name__, exc)

    def _newest(self):
        """A fresh read of the newest epoch (Seen.epoch None: none listed).
        A listing that fails raises OSError: it is never "no epochs"."""
        epochs = list_epochs(self.lease_dir)
        if not epochs:
            return Seen(name='', missing=True, at=clock())
        return look_epoch(self.lease_dir, epochs[-1], direct_io=self.direct_io)

    def saw(self, epoch):
        """Review of S4, F1: the newest epoch this node has seen listed.
        Epochs are never all removed (a new holder keeps the newest 8), so
        after one was seen an empty listing is a listing not to trust."""
        if epoch is not None and (self.seen_epoch is None or epoch > self.seen_epoch):
            self.seen_epoch = epoch

    def fresh_read(self):
        """Review of S4, F1: the control loop's read, which never guesses.
        (seen, None) when the rule may be applied to it; (None, why) when
        the lease is not known: the listing failed; no epoch is listed
        although this node has seen one, or although the store has its
        identity (a directory listing the client still caches, or a store
        that is away: on Windows an unreachable share is "not found" too);
        the newest epoch's record is not whole, or not readable."""
        try:
            seen = self._newest()
        except OSError as exc:
            return None, _not_listed(exc)
        if seen.epoch is None:
            if self.seen_epoch is not None:
                return None, _none_listed(self.seen_epoch)
            try:
                stored = read_store_id(self.lease_dir)
            except LeaseError as exc:
                return None, str(exc)
            if stored is not None:
                return None, f'NO EPOCH IS LISTED, BUT THE STORE HAS ITS IDENTITY {stored}'
            return seen, None
        self.saw(seen.epoch)
        if seen.record is None:
            what = 'TORN' if seen.torn else 'MISSING' if seen.missing else 'NOT READABLE'
            return None, f'EPOCH {seen.epoch} IS {what}' + (f' ({seen.error})' if seen.error else '')
        return seen, None

    def _lease_unknown(self, why, where):
        """The lease is not known (F1): said once, then at most once every
        pace['unknown'] seconds while it lasts (both readers together)."""
        with self._unknown_lock:
            now = clock()
            unknown = self._unknown
            if unknown is None:
                unknown = self._unknown = {'why': why, 'since': now, 'where': where,
                                           'warned': False}
            unknown.update(why=why, where=where)
            if now < self._unknown_next:
                return
            unknown['warned'] = True
            self._unknown_next = now + self.pace['unknown']
        state = self.state()
        logging.warning('ETAPE HA: THE LEASE IS NOT KNOWN (%s) - NODE %s STAYS %s', why, self.node,
                        state)
        self.emit({'event': 'ha_lease_unknown', 'node': self.node, 'reason': why, 'state': state,
                   'seconds': round(now - unknown['since'], 1)})

    def _lease_known(self, where):
        """A read the rule may use again, by the reader whose read was not
        known (`where`): the end of the warning, said only if it was."""
        with self._unknown_lock:
            unknown = self._unknown
            if unknown is None or unknown['where'] != where:
                return
            self._unknown = None
        if unknown['warned']:
            seconds = clock() - unknown['since']
            logging.warning('ETAPE HA: THE LEASE IS READ AGAIN AFTER %d S - NODE %s', seconds,
                            self.node)
            self.emit({'event': 'ha_lease_known', 'node': self.node,
                       'seconds': round(seconds, 1)})

    def _read_once(self, ask=True):
        """One fresh, unbuffered read of the newest epoch (and the ask-*
        records); a standby's ask and its echo; then the new view.  A read
        that cannot be trusted (F1) leaves the view as it was."""
        try:
            seen = self._newest()
        except OSError as exc:
            self._lease_unknown(_not_listed(exc), 'watch')
            return
        if seen.epoch is None and self.seen_epoch is not None:
            self._lease_unknown(_none_listed(self.seen_epoch), 'watch')
            return
        self._lease_known('watch')
        self.saw(seen.epoch)
        watch = self._silence
        watch.observe(seen)
        try:
            asks = read_asks(self.lease_dir, direct_io=self.direct_io)
        except OSError:
            asks = None
        previous = self.view
        view = View(newest=seen.epoch, epoch=watch.epoch, record=watch.record, since=watch.since,
                    at=seen.at, torn=previous.torn + int(seen.torn),
                    error=seen.error, read_ms=round(seen.read_ms, 3),
                    asks=previous.asks if asks is None else {
                        node: {'record': s.record, 'torn': s.torn, 'error': s.error}
                        for node, s in asks.items()})
        self.view = view
        record = view.record
        if record is not None and isinstance(record.get('drain'), dict):
            # S5: the last drain read, kept after a newer epoch hides it.
            self.last_drain = dict(record['drain'], epoch=record['epoch'], node=record['node'],
                                   record_state=record['state'])
        self._abstention_taken(record)
        if ask and self.state() == 'STANDBY' and self.standby is not None and not self.stopping:
            self._ask_and_echo(seen, view)

    # -- S5, review F1: the abstention and what the ask says ------------------
    def abstaining(self, now=None):
        return (clock() if now is None else now) < self.abstain_until

    def ask_state(self, now=None):
        """What this node's ask-<NODE> says (review of S5, F1): MAINTENANCE
        (no free lease until resume), ABSTAIN (in its abstention, or its
        server failed RESTART_LIMIT times), else STANDBY.  Only a STANDBY
        is a node a drain hands the epoch over to.  S6: TAKING while an
        operator's take-over starts its server."""
        if self.maintenance:
            return 'MAINTENANCE'
        if self.taking is not None:
            return 'TAKING'
        if self.given_up or self.abstaining(now):
            return 'ABSTAIN'
        return 'STANDBY'

    def _abstain(self, now, epoch, take_back=False):
        """Abstain pace['abstain'] seconds from the free epoch `epoch`;
        `take_back`: after its own release, the take-back of a hand-over no
        node took is armed (any other abstention disarms it: a 75 after a
        take-back waits the whole abstention, it does not try again)."""
        self.take_back_at = now + self.pace['take_back'] if take_back else math.inf
        self.abstain_epoch = epoch              # before the end: the watcher reads both
        self.abstain_until = now + self.pace['abstain']

    def _end_abstention(self, epoch, why):
        if not self.abstaining():
            return
        self.abstain_until = 0.0
        logging.warning('ETAPE HA: NODE %s ENDS ITS ABSTENTION (%s, EPOCH %d)', self.node, why,
                        epoch)
        self.emit({'event': 'ha_abstain_end', 'node': self.node, 'epoch': epoch, 'why': why})

    def _take_back_due(self, record, now):
        """Review of S5, F1: the free epoch is the one this node's server
        released by a hand-over (a drain without stop or force: the record's
        drain says so), and no node took it in pace['take_back'] seconds.
        The acquire is the usual exclusive create: of two, one wins."""
        drain = record.get('drain') if record is not None else None
        return (record is not None and record['epoch'] == self.abstain_epoch
                and record['node_id'] == self.node_id and now >= self.take_back_at
                and isinstance(drain, dict) and drain.get('stop') is False
                and drain.get('force') is False)

    def _abstention_taken(self, record):
        """The abstention keeps this node off the free epoch it released (or
        the one it tried to follow); another node that serves a newer epoch
        took it: nothing is left to abstain from (review of S5, F1: a drain
        back to this node within the abstention finds a standby)."""
        epoch = self.abstain_epoch
        if (record is not None and epoch is not None and self.abstaining()
                and record['epoch'] > epoch and record['node_id'] != self.node_id
                and record['state'] in SERVING):
            self._end_abstention(record['epoch'], f'NODE {record["node"]} SERVES')

    def _ask_and_echo(self, seen, view):
        now = clock()
        latency = self.standby.check_echo(seen)
        if latency is not None:
            self.echoes.append(latency)
        state = self.ask_state(now)
        if now >= self._next_ask or state != self._asked:
            # S5: a node in maintenance is no standby to hand over to;
            # review F1: nor one that abstains or gave up.  A change is
            # written at once.
            self._write_ask(state, view, now)
        echo = self.echo()
        if echo['judged'] and echo['qualified'] != self._qualified:
            self._qualified = echo['qualified']
            if not echo['qualified']:
                logging.warning('ETAPE HA: LEASE READS NOT QUALIFIED (ECHO %d MS, LIMIT %d MS)',
                                echo['late_ms'], echo['limit_ms'])
            self.emit({'event': 'ha_echo_qualified', 'node': self.node,
                       'qualified': echo['qualified'], 'late_ms': echo['late_ms']})

    def _write_ask(self, state, view, now):
        """ask-<NODE> with `state` and what the view sees, by one thread at a
        time (the watcher, or an S6 take-over's TAKING); a failed write is
        tried again at the pace."""
        sees = {} if view.record is None else {'epoch': view.epoch,
                                               'counter': view.record['counter']}
        with self._ask_lock:
            try:
                self.standby.ask(state, sees)
            except (OSError, LeaseError) as exc:
                self.standby.last_error = f'{type(exc).__name__}: {exc}'
                logging.warning('ETAPE HA: ASK-%s NOT WRITTEN: %s', self.node, exc)
            self._asked = state
            self._next_ask = now + self.pace['ask']

    def echo(self):
        """The echo latencies (HA2_DESIGN 1.6): judged only while a holder
        renews (the view's record HELD or DRAINING, not silent)."""
        limit = 2 * self.times.heartbeat + 2.0
        values = sorted(self.echoes)
        # D115 (#388): a nonce is late only up to the holder's last renewal
        # this node saw (View.since); after a holder's death the wait stops.
        waiting = (self.standby.waiting(until=self.view.since)
                   if self.standby is not None and self.view.since is not None else 0.0)
        last = self.echoes[-1] if self.echoes else None
        record = self.view.record
        judged = (self.state() == 'STANDBY' and record is not None
                  and record['state'] in SERVING and record['node_id'] != self.node_id
                  and self.view.silence(clock()) <= float(record['t_stop'])
                  and (last is not None or waiting > limit))
        late = max(last or 0.0, waiting)
        out = {'n': len(values), 'limit_ms': round(limit * 1000), 'judged': judged,
               'qualified': judged and last is not None and late <= limit,
               'late_ms': round(late * 1000), 'waiting_ms': round(waiting * 1000)}
        if values:
            out.update(last_ms=round(last * 1000, 1),
                       p50_ms=round(values[len(values) // 2] * 1000, 1),
                       p99_ms=round(values[min(len(values) - 1, int(0.99 * len(values)))] * 1000, 1),
                       max_ms=round(values[-1] * 1000, 1))
        return out

    # -- the control loop (the main thread) ---------------------------------
    def run(self, stop):
        self.start()
        try:
            while not stop.is_set():            # never wait(): stop_on_signals
                time.sleep(self.pace['tick'])
                self.tick()
        finally:
            self.shutdown()

    def tick(self):
        """One look of the control loop; never at once with the last step of
        an S6 take-over (its checks again, then its child)."""
        with self._control:
            self._tick()

    def _tick(self):
        now = clock()
        child = self.child
        if child is not None:
            rc = child.proc.poll()
            if rc is not None:
                self.child_ended(child, rc)
            return
        if self.restart_at is not None:
            if now >= self.restart_at:
                self.evaluate(pending=True)
            return
        self.standby_tick(now)

    def standby_tick(self, now):
        view = self.view
        record = view.record
        free = (view.newest is None and record is None) or (
            record is not None and record['state'] == 'RELEASED'
            and (view.newest is None or view.newest <= record['epoch']))
        if free:
            # A node whose server failed RESTART_LIMIT times stays standby
            # until the operator starts it again; S5: one in maintenance
            # until resume; one a RELEASED record does not name in "to"
            # gives the named node pace['to_wait'] seconds first.
            if self.maintenance or self.given_up:
                return
            to = record.get('to') if record is not None else None
            if to == self.node:
                # Review of S5, F1: the epoch is handed to this node: it
                # ends its abstention and takes the epoch at once.
                self._end_abstention(record['epoch'], 'NAMED IN "to"')
            elif (to and view.since is not None
                    and now - view.since < self.pace['to_wait']):
                return
            elif self.abstaining(now):
                if not self._take_back_due(record, now):
                    return
                # Review of S5, F1: its hand-over that no node took.
                logging.warning('ETAPE HA: NO NODE TOOK EPOCH %d IN %g S - NODE %s TAKES IT BACK',
                                record['epoch'], self.pace['take_back'], self.node)
                self._end_abstention(record['epoch'], 'TAKEN BACK')
            if now >= self._next_look:
                self.evaluate()
            return
        if record is None or record['state'] == 'RELEASED':
            return
        silence = view.silence(now)
        if silence <= float(record['t_stop']):
            self._next_report = 0.0
            return
        if now >= self._next_report:
            logging.warning('ETAPE HA: HOLDER %s SILENT FOR %d S - TAKEOVER NEEDS THE OPERATOR',
                            record['node'], silence)
            self.emit({'event': 'ha_holder_silent', 'node': record['node'],
                       'epoch': record['epoch'], 'silence': round(silence, 1)})
            self._next_report = now + self.pace['report']

    def evaluate(self, pending=False):
        """HA2_DESIGN 1.4 step 3 again, on a fresh read.  `pending`: a
        restart (or the look after a 75) is due; else a standby saw a free
        lease.  Review of S4, F1: a read that cannot be trusted changes
        nothing (a pending restart stays pending, a standby stays standby;
        both look again after `watch` seconds); after a 75, the newest
        epoch this node's and not released is the restart rule with its
        wait, another node's is standby, a free lease waits the abstain."""
        now = clock()
        seen, why = self.fresh_read()
        if why is not None:
            self._lease_unknown(why, 'loop')
            if pending:
                self.restart_at = now + self.pace['watch']
            else:
                self._next_look = now + self.pace['watch']
            return
        self._lease_known('loop')
        failure, refused = self.restart_failure and pending, self.restart_refused and pending
        if pending:                     # (restart_at stays until what follows is set: mine())
            self.restart_failure, self.restart_refused = False, False
        rule = start_rule(seen, self.node_id)
        if rule == 'restart' and (refused or not pending):
            # Its own epoch, not released, and no restart was due for it
            # (a 75, or a standby's look): how its server ended is not known
            # here, so as at the start, T_io + margin from now.
            wait = self.times.io + self.times.margin
            logging.warning('ETAPE HA: EPOCH %d IS THIS NODE\'S AND NOT RELEASED - RESTART IN '
                            'PLACE IN %g S', seen.epoch, wait)
            self.restart_at, self.restart_failure = now + wait, False
            return
        if refused:
            # Another node won (or holds), or the lease is free and something
            # refused this node's server (a server without "ha" on the
            # store): a free lease is not tried again before the abstain.
            logging.warning('ETAPE HA: NODE %s STANDBY (NEWEST EPOCH %s%s)', self.node,
                            seen.epoch if seen.epoch is not None else 'NONE',
                            f' BY {seen.record["node"]}, {seen.record["state"]}'
                            if seen.record else '')
            # The free epoch it tried to follow (review of S5, F1: a node
            # that serves a newer one ends the abstention).
            tried = (self.last_child or {}).get('epoch', (seen.epoch or 0) + 1)
            self._abstain(now, tried - 1)
        if rule == 'standby' or refused:
            self.restart_at = None
        if rule == 'standby':
            self.emit({'event': 'node_standby', 'node': self.node, 'epoch': seen.epoch,
                       'holder': seen.record['node'] if seen.record else None})
            return
        if refused:
            return
        self.spawn((seen.epoch or 0) + 1, counted=failure)
        self.restart_at = None

    def child_ended(self, child, rc):
        try:
            self._after_child(child, rc)
        finally:
            self.child = None           # last, when what follows is set: mine()

    def _after_child(self, child, rc):
        """What follows the end of the server: a restart, an abstention or
        neither."""
        now = clock()
        try:
            # What it did not take of the last command stays in the buffer:
            # Python would write it again when the pipe goes, and put a
            # traceback in the log.
            child.proc.stdin.close()
        except (OSError, AttributeError):       # (_Failed has no pipe)
            pass
        self.last_child = {'epoch': child.epoch, 'pid': child.proc.pid, 'rc': rc,
                           'seconds': round(now - child.started, 3)}
        self.emit({'event': 'node_child_exit', 'node': self.node, **self.last_child})
        self.releasing = None
        if child.takeover is not None:
            # S6: the take-over's server ended; its node is no longer TAKING.
            self.taking = None
            last = self.takeover_last
            if (last is not None and last.get('epoch') == child.epoch
                    and last.get('result') == 'STARTED'):
                last.update(result='ENDED', rc=rc)
        if self.stopping:
            return
        if rc == EXIT_RELEASED:
            if self.maintenance:
                logging.warning('ETAPE HA: THE SERVER RELEASED EPOCH %d - NODE %s IN MAINTENANCE '
                                'UNTIL RESUME', child.epoch, self.node)
            else:
                logging.warning('ETAPE HA: THE SERVER RELEASED EPOCH %d - NODE %s STANDBY FOR %g S',
                                child.epoch, self.node, self.pace['abstain'])
            # Review of S5, F1: a hand-over no node took is taken back
            # after pace['take_back'] seconds (standby_tick).
            self._abstain(now, child.epoch, take_back=True)
            return
        if rc == EXIT_NOT_HOLDER:
            # Review of S4, F1: not "another node won" before a fresh read
            # says so (evaluate, at once): the newest epoch this node's and
            # not released is the restart rule (a 75 from a torn read of it,
            # server.lock, an epoch listed late); another node's, standby; a
            # free lease (a server without "ha" on the store), the abstain.
            logging.warning('ETAPE HA: NOT THE HOLDER OF EPOCH %d - NODE %s READS THE LEASE AGAIN',
                            child.epoch, self.node)
            self.restart_at, self.restart_failure, self.restart_refused = now, False, True
            return
        self.restarts = [at for at in self.restarts if now - at < self.pace['window']]
        if len(self.restarts) >= self.pace['limit']:
            self.given_up = True
            logging.error('ETAPE HA: SERVER FAILED %d TIMES - NODE STAYS STANDBY',
                          self.pace['limit'])
            self.emit({'event': 'ha_node_gave_up', 'node': self.node, 'epoch': child.epoch,
                       'rc': rc, 'restarts': len(self.restarts)})
            return
        wait = self.times.io + self.times.margin if rc == EXIT_FENCED else 0.0
        logging.warning('ETAPE HA: THE SERVER OF EPOCH %d ENDED (RC %d) - RESTART IN PLACE IN '
                        '%g S', child.epoch, rc, wait)
        self.restart_at, self.restart_failure, self.restart_refused = now + wait, True, False

    def spawn(self, epoch, counted, takeover=None):
        """The server for `epoch`; S6: `takeover`, the note of an operator's
        take-over (--ha-takeover: acquired how "operator")."""
        now = clock()
        if counted:
            self.restarts.append(now)
        args = [self.python, '-u', str(SERVER), str(self.config_path),
                '--host', self.server[0], '--port', str(self.server[1]), '--door-preamble',
                '--node', self.node, '--node-dir', str(self.node_dir), '--ha-acquire', str(epoch),
                '--ha-door', endpoint_text(self.advertise), '--ha-api', self.api_url,
                '--watch-parent', *self.server_options]
        if takeover is not None:
            args += ['--ha-takeover', json.dumps(takeover, separators=(',', ':'), sort_keys=True)]
        kwargs = ({'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt'
                  else {'start_new_session': True})
        try:
            proc = subprocess.Popen(args, stdin=subprocess.PIPE, **kwargs)
        except OSError as exc:
            logging.error('ETAPE HA: THE SERVER OF EPOCH %d NOT STARTED: %s', epoch, exc)
            self.child = Child(_Failed(), epoch, now, takeover)
            return
        self.child = Child(proc, epoch, now, takeover)
        self.given_up = False
        self.emit({'event': 'node_child_started', 'node': self.node, 'epoch': epoch,
                   'pid': proc.pid, 'restart': counted,
                   **({'takeover': True} if takeover is not None else {})})
        logging.warning('ETAPE HA: NODE %s STARTS ITS SERVER FOR EPOCH %d (PID %d)', self.node,
                        epoch, proc.pid)

    # -- S5: the drain, the release, the maintenance (HA2_DESIGN 5) ----------
    def ha_drain(self, body):
        """POST /api/v1/ha/drain: (status, body)."""
        fields = _fields(body, ('deadline_seconds', 'hold_seconds', 'stop'))
        return self._ask_server('drain', fields)

    def ha_release(self, body):
        """POST /api/v1/ha/release: (status, body).  Maintenance first (it
        holds whatever the server answers); on a standby, it alone."""
        fields = _fields(body, ('force', 'maintenance', 'deadline_seconds', 'hold_seconds'))
        maintenance = fields.pop('maintenance', False)
        if not isinstance(maintenance, bool):
            raise NodeAnswer(400, 'maintenance is true or false')
        force = fields.get('force', False)
        if maintenance:
            self.set_maintenance(True)
        if self.state() != 'HOLDER':
            if maintenance:
                return 200, {'node': self.node, 'state': self.state(), 'maintenance': True,
                             'released': False}
            raise NodeAnswer(409, f'NOT THE HOLDER (NODE {self.node} IS {self.state()})')
        child = self.child
        if force is True and child is not None:
            self.releasing = child.epoch           # the door holds from now (mine())
        try:
            status, answer = self._ask_server('release', fields)
        except NodeAnswer:
            if force is True:
                self.releasing = None
            raise
        return status, dict(answer, maintenance=self.maintenance)

    def ha_resume(self, body):
        """POST /api/v1/ha/resume: the maintenance ends, and the abstention."""
        _fields(body, ())
        was = self.maintenance
        self.set_maintenance(False)
        self.abstain_until = 0.0
        self._next_look = 0.0
        return 200, {'node': self.node, 'state': self.state(), 'maintenance': False,
                     'was_maintenance': was}

    def set_maintenance(self, on):
        """The maintenance, kept in --node-dir (a restart of the node keeps it)."""
        path = self.node_dir / MAINTENANCE_FILE
        if on:
            if not self.maintenance or not path.is_file():
                fence.write_atomic(path, json.dumps(
                    {'node': self.node, 'since': time.strftime('%Y-%m-%dT%H:%M:%S')}).encode('ascii'))
            if not self.maintenance:
                logging.warning('ETAPE HA: NODE %s IN MAINTENANCE: IT TAKES NO FREE LEASE UNTIL '
                                'RESUME', self.node)
                self.emit({'event': 'ha_maintenance', 'node': self.node, 'on': True})
        else:
            fence.remove(path, missing_ok=True)
            if self.maintenance:
                logging.warning('ETAPE HA: NODE %s RESUMES', self.node)
                self.emit({'event': 'ha_maintenance', 'node': self.node, 'on': False})
        self.maintenance = on
        self._next_ask = 0.0                       # the ask says it at the next look

    def _write(self, child, line):
        with self._pipe:
            child.proc.stdin.write((json.dumps(line) + '\n').encode('ascii'))
            child.proc.stdin.flush()

    def tell_dates(self):
        """Design 181.3: to this node's server, what its door has: after each
        look at it, what that server was not told yet."""
        child, said = self.child, self.door.certificates.tells()
        if (child is None or (child, said) == self._told_dates
                or child.proc.poll() is not None):
            return
        try:
            self._write(child, {'certificates': said})
        except (OSError, ValueError, AttributeError):
            return                              # it has just ended: the next one is told
        self._told_dates = child, said

    def _ask_server(self, op, fields):
        """One command to this node's server on its stdin; its reply is read
        in the epoch record (per_drive_drain.Drain.command)."""
        if self.state() != 'HOLDER':
            raise NodeAnswer(409, f'NOT THE HOLDER (NODE {self.node} IS {self.state()})')
        child = self.child
        ident = secrets.token_hex(8)
        try:
            self._write(child, {'op': op, 'id': ident, **fields})
        except (OSError, ValueError, AttributeError) as exc:
            raise NodeAnswer(503, f'THE SERVER DID NOT TAKE THE COMMAND ({type(exc).__name__})') \
                from None
        self.emit({'event': 'ha_command', 'node': self.node, 'op': op, 'id': ident,
                   'epoch': child.epoch, **fields})
        end = clock() + self.pace['answer']
        while clock() < end:
            record = self.view.record
            reply = record.get('reply') if record is not None else None
            if (record is not None and record['epoch'] == child.epoch and isinstance(reply, dict)
                    and reply.get('id') == ident):
                if not reply.get('ok'):
                    raise NodeAnswer(409, str(reply.get('text') or 'REFUSED'))
                return 202, {'node': self.node, 'epoch': child.epoch, 'id': ident,
                             'answer': reply.get('text'), 'drain': record.get('drain'),
                             'state': record['state']}
            time.sleep(min(0.05, self.pace['watch']))
        raise NodeAnswer(504, f'THE SERVER DID NOT ANSWER IN {self.pace["answer"]:g} S '
                              '(GET /api/v1/ha SHOWS ITS DRAIN)')

    # -- S6: the operator's take-over (HA2_DESIGN 4.1) ------------------------
    def ha_takeover(self, body):
        """POST /api/v1/ha/takeover: (202, the take-over started) or
        NodeAnswer (409 and the first check that failed; 400 a bad body)."""
        down, powered_off, operator = takeover_fields(body)
        if not self._takeover_lock.acquire(blocking=False):
            raise NodeAnswer(409, 'A TAKEOVER IS ALREADY RUNNING')
        try:
            return self._takeover(down, powered_off, operator)
        finally:
            self._takeover_lock.release()

    def _not_standby(self):
        """Check 1: why this node is not a standby that may take over, or None."""
        if self.stopping:
            return f'NODE {self.node} IS STOPPING'
        if self.maintenance:
            return f'NODE {self.node} IS IN MAINTENANCE'
        state = self.state()
        if state != 'STANDBY':          # (RESTARTING: also when its server has just ended)
            return f'NODE {self.node} IS {state}'
        return None

    def _takeover(self, down, powered_off, operator):
        attempt = {'time': time.strftime('%Y-%m-%dT%H:%M:%S'), 'confirm_down': down,
                   'powered_off': powered_off, 'operator': operator, 'checks': [],
                   'warnings': []}
        checks = attempt['checks']

        def passed(n, text):
            checks.append({'n': n, 'ok': True, 'text': text})

        def refuse(n, text):
            checks.append({'n': n, 'ok': False, 'text': text})
            attempt.update(result='REFUSED', check=n, text=text)
            self.takeover_last = attempt
            logging.warning('ETAPE HA: TAKEOVER OF %s REFUSED (CHECK %d): %s', down, n, text)
            self.emit({'event': 'ha_takeover_refused', 'node': self.node, 'confirm_down': down,
                       'operator': operator, 'powered_off': powered_off, 'check': n,
                       'reason': text})
            raise NodeAnswer(409, text, check=n, checks=list(checks))

        logging.warning('ETAPE HA: TAKEOVER OF %s ASKED (OPERATOR %s%s)', down, operator,
                        ', POWERED OFF' if powered_off else '')
        why = self._not_standby()                                   # 1
        if why:
            refuse(1, f'NOT A STANDBY ({why})')
        passed(1, f'NODE {self.node} IS A STANDBY')
        seen, unknown = self.fresh_read()                           # 2
        if unknown is not None:
            refuse(2, f'THE LEASE IS NOT KNOWN ({unknown})')
        text = holder_refusal(seen, down, self.node_id)
        if text:
            refuse(2, text)
        record = seen.record
        holder = record['node']
        passed(2, f'EPOCH {seen.epoch} {record["state"]} BY {holder}')
        alive = f'HOLDER {holder} IS ALIVE (COUNTER ADVANCES)'
        seconds = 2 * min(float(record['h']), 60.0) + 1.0           # 3: no override
        watch = watch_counter(self.lease_dir, seconds, direct_io=self.direct_io)
        if watch['advances'] or (watch['epoch'] == seen.epoch
                                 and watch['last'] != record['counter']):
            refuse(3, alive)
        if watch['record'] is None or watch['epoch'] != seen.epoch:
            refuse(3, f'THE LEASE IS NOT KNOWN (EPOCH {seen.epoch} NOT READ AGAIN IN '
                      f'{seconds:g} S)')
        counter = watch['last']
        passed(3, f'COUNTER STILL AT {counter} FOR {seconds:g} S')
        answer, link = self._link(parse_door(record.get('door')))   # 4
        view = self.view
        if (view.epoch == seen.epoch and view.record is not None
                and view.record['counter'] == counter):
            silence = view.silence(clock())
        else:
            silence = watch['silence']          # the view is behind: only what was watched
        until = self.times.take + self.pace['restart_grace']
        restarting = isinstance(answer, dict) and answer.get('state') == 'RESTARTING'
        fenced = None
        if self.fence_command and restarting and not powered_off and silence < until:
            # Review of S6, F1: a fence that returns 0 ends the veto of an
            # answer RESTARTING; it runs once, and checks 5 and 6 use it.
            fenced = self._fence(holder, record.get('door') or '', seen.epoch)
        # HOLDER and STARTING: no override; RESTARTING: until T_take + grace,
        # --powered-off or a fence_command that returned 0 (F1).
        text = link_refusal(holder, answer, silence, until, powered_off, fenced)
        if text:
            refuse(4, text)
        ended = restart_veto_end(silence, until, powered_off, fenced) if restarting else None
        passed(4, link + (f' - NOT A VETO ({ended})' if ended else ''))
        if self.fence_command and fenced is None:                    # 5, 6
            fenced = self._fence(holder, record.get('door') or '', seen.epoch)
        n, outcome = confirm_check(silence, self.times.take, powered_off, fenced)
        if n == 5:
            refuse(5, outcome)
        note = {'epoch': seen.epoch, 'node': holder, 'node_id': record['node_id'],
                'counter': counter, 'operator': operator, 'powered_off': powered_off,
                'fenced': bool(fenced and fenced[0]), 'silence': round(silence, 1)}
        passed(5, f'{takeover_confirm(note)} (SILENT {silence:.1f} S, T_TAKE '
                  f'{self.times.take:g} S)')
        if n == 6:
            refuse(6, outcome)
        warnings = list(outcome)
        passed(6, fenced[1] if fenced is not None else 'NO fence_command')
        warning = echo_warning(list(self.echoes), 2 * self.times.heartbeat + 2.0,  # 7
                               self._qualified)
        if warning:
            warnings.append(warning)
        passed(7, warning or 'LEASE READS QUALIFIED')
        epoch = seen.epoch + 1
        with self._control:
            # Checks 1 and 3 once more, on a fresh read: nothing changed
            # since, and the control loop does nothing meanwhile.
            why = self._not_standby()
            if why:
                refuse(1, f'NOT A STANDBY ({why})')
            try:
                again = self._newest()
            except OSError as exc:
                refuse(3, f'THE LEASE IS NOT KNOWN ({_not_listed(exc)})')
            if again.epoch != seen.epoch:
                refuse(3, f'THE NEWEST EPOCH IS NOW {again.epoch}: ASK AGAIN')
            if again.record is None:
                refuse(3, f'THE LEASE IS NOT KNOWN (EPOCH {seen.epoch} NOT WHOLE)')
            if again.record['counter'] != counter or again.record['state'] == 'RELEASED':
                refuse(3, alive)
            self.taking = note
            self._write_ask('TAKING', self.view, clock())
            self.spawn(epoch, counted=False, takeover=note)
            # Under the lock: the control loop marks this attempt ENDED when
            # it sees the end of its server.
            took = takeover_text(self.node, epoch, note)
            attempt.update(result='STARTED', epoch=epoch, text=took, warnings=warnings)
            self.takeover_last = attempt
        logging.warning('%s', took)
        for warning in warnings:
            logging.warning('ETAPE HA: TAKEOVER WARNING: %s', warning)
        self.emit({'event': 'ha_takeover', 'node': self.node, 'epoch': epoch, 'from': note,
                   'warnings': warnings})
        return 202, {'node': self.node, 'epoch': epoch, 'from': note, 'answer': took,
                     'warnings': warnings, 'checks': checks}

    def _link(self, door):
        """Check 4: (answer, text) of ETPQ to the holder's door on the
        mutual-TLS peer line; (None, why) when there is no answer, which
        proves nothing and changes nothing."""
        if door is None:
            return None, 'NO DOOR IN THE RECORD: NOT ASKED'
        context = self.door.client_tls if self.door is not None else None
        if context is None:
            return None, 'NO TLS CONTEXT: NOT ASKED'
        try:
            answer = doors.query_door(door, context, timeout=self.pace['link'])
        except (OSError, ssl.SSLError, ValueError) as exc:
            return None, f'NO ANSWER FROM {endpoint_text(door)} ({type(exc).__name__})'
        return answer, (f'{endpoint_text(door)} ANSWERS {answer.get("node")} '
                        f'{answer.get("state")}')

    def _fence(self, node, door, epoch):
        """HA2_DESIGN 4.3: the fence_command with the old node, its door and
        its epoch; pace['fence'] seconds (30).  (True, 'FENCED (RC 0)') when
        it says the old node cannot write the store any more, else (False,
        the refusal).  Its output goes to this node's stderr."""
        command = [*self.fence_command, node, door, str(epoch)]
        started = clock()
        try:
            out = sys.stderr.fileno()
        except (AttributeError, OSError, ValueError):
            out = None
        rc = None
        try:
            proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=out)
        except OSError as exc:
            result = (False, f'FENCE COMMAND FAILED (NOT STARTED: {type(exc).__name__})')
        else:
            try:
                rc = proc.wait(self.pace['fence'])
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    pass
                result = (False, f'FENCE COMMAND FAILED (NO END IN {self.pace["fence"]:g} S)')
            else:
                result = (True, 'FENCED (RC 0)') if rc == 0 else (
                    False, f'FENCE COMMAND FAILED RC={rc}')
        seconds = round(clock() - started, 3)
        logging.warning('ETAPE HA: FENCE COMMAND FOR %s EPOCH %d: %s IN %g S', node, epoch,
                        result[1], seconds)
        self.emit({'event': 'ha_fence', 'node': self.node, 'old': node, 'door': door,
                   'epoch': epoch, 'rc': rc, 'ok': result[0], 'seconds': seconds})
        return result

    def takeover_view(self):
        """The last take-over tried, for GET /api/v1/ha: REFUSED (its check),
        STARTED, SERVING (this node holds its epoch) or ENDED (its server's
        rc)."""
        last = self.takeover_last
        if last is None:
            return None
        view = dict(last)
        child = self.child
        if (view.get('result') == 'STARTED' and child is not None
                and child.epoch == view.get('epoch') and holds(self.view, self.mine())):
            view['result'] = 'SERVING'      # in the answer only: the loop may have said ENDED
        return view

    # -- the stop ---------------------------------------------------------
    def shutdown(self):
        with self._control:                     # S6: no take-over starts a child after this
            self.stopping = True
        logging.warning('ETAPE HA: NODE %s STOPS', self.node)
        if self.door is not None:
            self.door.close()
        child = self.child
        if child is not None and child.proc.poll() is None:
            try:
                child.proc.stdin.close()            # the server stops in order (RELEASED)
            except OSError:
                pass
            try:
                rc = child.proc.wait(self.pace['stop_bound'])
            except subprocess.TimeoutExpired:
                logging.error('ETAPE HA: THE SERVER OF EPOCH %d DID NOT STOP IN %g S - ENDED',
                              child.epoch, self.pace['stop_bound'])
                child.proc.kill()
                rc = child.proc.wait(30)
            self.child_ended(child, rc)
        self.close()
        self.emit({'event': 'node_stopped', 'node': self.node})

    def close(self):
        self._watch_stop.set()
        if self._watcher is not None and self._watcher is not threading.current_thread():
            self._watcher.join(10)
        if self.certificates is not None:
            self.certificates.close()
        if self.api is not None:
            self.api.close()
        if self.door is not None:
            self.door.close()
        if self.standby is not None:
            self.standby.close()
        if self.lock is not None:
            self.lock.close()
            self.lock = None

    # -- the HA API's answer ------------------------------------------------
    def describe(self):
        now = clock()
        view = self.view
        record = view.record
        child = self.child
        alive = child is not None and child.proc.poll() is None
        standbys = []
        for node, ask in sorted(view.asks.items()):
            entry = {'node': node, 'torn': ask['torn'], 'error': ask['error']}
            if ask['record'] is not None:
                a = ask['record']
                entry.update(state=a['state'], door=a.get('door'), nonce=a['nonce'],
                             sees=a['sees'], node_id=a['node_id'],
                             echo=(record or {}).get('echo', {}).get(node))
            standbys.append(entry)
        echo = self.echo()
        warnings = []
        if echo['judged'] and not echo['qualified']:
            warnings.append('LEASE READS NOT QUALIFIED')
        if self.given_up:
            warnings.append(f'SERVER FAILED {self.pace["limit"]} TIMES - NODE STAYS STANDBY')
        unknown = self._unknown
        if unknown is not None:
            warnings.append(f'THE LEASE IS NOT KNOWN ({unknown["why"]}) FOR '
                            f'{int(now - unknown["since"])} S')
        if (record is not None and record['state'] not in ('RELEASED',)
                and not holds(view, self.mine())
                and view.silence(now) > float(record['t_stop'])):
            warnings.append(f'HOLDER {record["node"]} SILENT FOR {int(view.silence(now))} S - '
                            'TAKEOVER NEEDS THE OPERATOR')
        if self.maintenance:
            warnings.append(f'NODE {self.node} IN MAINTENANCE: NO FREE LEASE TAKEN UNTIL RESUME')
        dates = self.certificates
        if dates is not None:                       # design 181
            warnings += [f'CERTIFICATE {row.use} {certs.ending_text(row.ends, dates.wall())} '
                         f'({certs.stamp(row.ends)})' for row in dates.ending()]
            warnings += [f'THE NEW CERTIFICATE OF {name.upper()} IS NOT USED ({certs.PROBLEMS[why]})'
                         for name, why in dates.refused().items()]
        return {'node': self.node, 'node_id': self.node_id, 'state': self.state(),
                # S5: the maintenance, the abstention, the last drain a
                # record carried (its epoch, node and that record's state)
                'maintenance': self.maintenance,
                'abstain_seconds': round(max(0.0, self.abstain_until - now), 3),
                'ask': self.ask_state(now),         # review of S5, F1: what its ask says
                'releasing': self.releasing,
                'drain': self.last_drain,
                'takeover': self.takeover_view(),   # S6: the last take-over tried
                'config': self.digest, 'times': self.times.describe(),
                'door': {**{k: endpoint_text(v) for k, v in self.door.addresses.items()},
                         'advertise': endpoint_text(self.advertise)} if self.door else None,
                'server': endpoint_text(self.server),
                'child': ({'pid': child.proc.pid, 'epoch': child.epoch,
                           'seconds': round(now - child.started, 3)} if alive else None),
                'last_child': self.last_child,
                'restart_in_seconds': (round(max(0.0, self.restart_at - now), 3)
                                       if self.restart_at is not None else None),
                'restarts': len([at for at in self.restarts if now - at < self.pace['window']]),
                'given_up': self.given_up,
                'lease': {'directory': str(self.lease_dir), 'newest': view.newest,
                          'epoch': view.epoch, 'record': record,
                          'silence_seconds': round(view.silence(now), 3) if record else None,
                          'read_ms': view.read_ms, 'torn': view.torn, 'error': view.error,
                          'seen_epoch': self.seen_epoch,
                          'unknown': ({'reason': unknown['why'],
                                       'seconds': round(now - unknown['since'], 1)}
                                      if unknown is not None else None)},
                'beat_ms': record.get('beat_ms') if record else None,
                'echo': echo, 'standbys': standbys,
                'refusals': list(self.refusals), 'warnings': warnings,
                'certificates': dates.view() if dates is not None else []}


class _Failed:
    """A child that could not be started: it 'exited' 1 at once."""
    pid = 0
    stdin = None

    def poll(self):
        return 1

    def wait(self, timeout=None):
        return 1


# --------------------------------------------------------------------------
# The HA API (loopback, token, read only)
# --------------------------------------------------------------------------

class HaHttpServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = QUEUE


class HaApi:
    def __init__(self, node, address):
        self.node = node
        outer = self

        class Handler(AnsweringHandler):
            api_name = 'ETAPE HA API'

            def _answer(self, status, body):
                self.answer_with(status, [('Content-Type', 'application/json'),
                                          ('Cache-Control', 'no-store')],
                                 json.dumps(body, indent=1).encode('utf-8'))

            def do_GET(self):
                status, body = outer.answer('GET', self.path, self.headers.get('Authorization'))
                self._answer(status, body)

            def _other(self):
                try:
                    length = int(self.headers.get('Content-Length') or 0)
                except ValueError:
                    length = -1
                if not 0 <= length <= MAX_BODY:
                    self._answer(400, {'error': f'A body of 0 to {MAX_BODY} bytes'})
                    return
                try:
                    raw = self.read_body(length) if length else b''
                except ClientGone:
                    return
                try:
                    body = json.loads(raw.decode('utf-8')) if raw.strip() else None
                except (UnicodeDecodeError, ValueError):
                    self._answer(400, {'error': 'The body is not JSON'})
                    return
                status, answer = outer.answer(self.command, self.path,
                                              self.headers.get('Authorization'), body)
                self._answer(status, answer)

            do_POST = do_PATCH = do_DELETE = do_PUT = _other

            def log_message(self, fmt, *args):
                pass

        self._httpd = HaHttpServer(address, Handler)
        self.port = self._httpd.server_address[1]
        self._thread = None

    def token(self):
        try:
            text = reading.read_text(self.node.token_path, 'ascii').strip()
        except (OSError, UnicodeDecodeError):
            return None
        return text if len(text) >= 32 else None

    def answer(self, method, path, authorization, body=None):
        path = path.split('?', 1)[0].rstrip('/')
        if path == '/api/v1/health' and method == 'GET':
            return 200, {'status': 'ok'}
        if path == '/api/v1/ready' and method == 'GET':
            return self.node.readiness()            # B2: open, like health
        action = HA_ACTIONS.get(path) if method == 'POST' else None
        if path != '/api/v1/ha' and action is None and path not in HA_ACTIONS:
            return 404, {'error': 'Unknown path'}
        token = self.token()
        if token is None:
            return 503, {'error': 'NO API TOKEN YET (THE HOLDER\'S SERVER MAKES IT)'}
        if not authorization or not hmac.compare_digest(authorization.encode(),
                                                        f'Bearer {token}'.encode()):
            return 401, {'error': 'Missing or wrong token'}
        if path == '/api/v1/ha' and method == 'GET':
            return 200, self.node.describe()
        if action is None:
            return 405, {'error': f'{method} {path}: NOT A ROUTE OF THE HA API'}
        try:
            return getattr(self.node, f'ha_{action}')(body)
        except NodeAnswer as exc:
            return exc.status, {'error': exc.text, **exc.extra}

    def start(self):
        self._thread = threading.Thread(target=self._httpd.serve_forever, name='etape-node-api',
                                        daemon=True)
        self._thread.start()
        return self

    def close(self):
        if self._thread is not None:
            self._httpd.shutdown()
            self._thread.join(10)
            self._thread = None
        self._httpd.server_close()


# --------------------------------------------------------------------------
# The command line
# --------------------------------------------------------------------------

def _own_option(token):
    """A pass-through token that names (or abbreviates) an option the node
    gives its child itself."""
    if not token.startswith('--'):
        return False
    name = token.split('=', 1)[0]
    return any(own == name or own.startswith(name) for own in OWN_OPTIONS)


def _option_value(options, name):
    """The value of `name` among pass-through options ('--x V' or
    '--x=V'), or None."""
    for index, token in enumerate(options):
        if token == name and index + 1 < len(options):
            return options[index + 1]
        if token.startswith(name + '='):
            return token.split('=', 1)[1]
    return None


def _run(args, server_options):
    for token in server_options:
        if _own_option(token):
            raise NodeRefused(f'{token}: THE NODE GIVES ITS SERVER THIS OPTION ITSELF')
    node = Node(args.configuration, args.node, args.node_dir, args.listen, args.peer_listen,
                args.advertise, args.server_port, args.ha_port, args.tls_cert, args.tls_key,
                args.tls_ca, server_options, pace=pace_from_environment(),
                door_keepalive=args.door_keepalive)
    stop = threading.Event()
    stop_on_signals(stop)
    node.run(stop)
    return 0


class _NoRedirection(urllib.request.HTTPRedirectHandler):
    """The key would go to where it was told."""

    def redirect_request(self, *args):
        return None


# D273: how these orders send the key of the API, which http shows to every
# machine on its way: to this same one, with no proxy of the environment.
_HERE = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirection())


def _is_here(host):
    return host.lower() == 'localhost' or _is_loopback(host.strip('[]'))


def _status(args):
    token = _token(args.configuration)
    request = urllib.request.Request(f'http://{args.host}:{args.ha_port}/api/v1/ha',
                                     headers={'Authorization': f'Bearer {token}'})
    try:
        with _HERE.open(request, timeout=10) as answer:
            body = json.loads(answer.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        print(f'ETAPE HA: THE NODE ANSWERED {exc.code}: {exc.read().decode("utf-8", "replace")}',
              file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(body, indent=1))
        return 0
    lease = body['lease']
    record = lease['record'] or {}
    print(f'NODE      {body["node"]} {body["state"]}  CONFIG {body["config"][:16]}')
    if record:
        print(f'LEASE     EPOCH {record["epoch"]} {record["state"]} BY {record["node"]}, COUNTER '
              f'{record["counter"]}, SILENT {lease["silence_seconds"]} S, DOOR '
              f'{record.get("door") or "-"}')
    else:
        print(f'LEASE     NEWEST {lease["newest"]}, NO RECORD READ ({lease["error"]})')
    drain = body.get('drain')
    if drain:
        print(f'DRAIN     EPOCH {drain["epoch"]} {drain.get("state")}: {drain.get("answer")}, '
              f'{drain.get("tries")} TRIES, {drain.get("mounted")} MOUNTED, '
              f'{drain.get("left")} S LEFT' + (f', TO {drain["to"]}' if drain.get('to') else ''))
    if body.get('maintenance'):
        print('MAINT     ON: NO FREE LEASE TAKEN UNTIL RESUME')
    takeover = body.get('takeover')
    if takeover:                                # S6: the last take-over tried
        print(f'TAKEOVER  {takeover["time"]} OF {takeover["confirm_down"]} BY '
              f'{takeover["operator"]}: {takeover.get("result")}'
              + (f' (CHECK {takeover["check"]})' if takeover.get('check') else '')
              + (f' EPOCH {takeover["epoch"]}' if takeover.get('epoch') else '')
              + (f' RC {takeover["rc"]}' if 'rc' in takeover else '')
              + f': {takeover.get("text")}')
    child = body['child']
    print(f'CHILD     {"PID %d EPOCH %d" % (child["pid"], child["epoch"]) if child else "NONE"}'
          f'  RESTARTS {body["restarts"]}'
          + (f'  RESTART IN {body["restart_in_seconds"]} S'
             if body['restart_in_seconds'] is not None else ''))
    beat = body['beat_ms'] or {}
    echo = body['echo']
    print(f'BEAT MS   LAST {beat.get("last", "-")} MAX {beat.get("max", "-")}')
    print(f'ECHO      {echo["n"]} ECHOES, LAST {echo.get("last_ms", "-")} MS, P99 '
          f'{echo.get("p99_ms", "-")} MS, '
          + ('QUALIFIED' if echo['qualified'] else 'NOT JUDGED' if not echo['judged']
             else 'NOT QUALIFIED'))
    for standby in body['standbys']:
        print(f'STANDBY   {standby["node"]} {standby.get("state", "-")} DOOR '
              f'{standby.get("door") or "-"}')
    for refusal in body['refusals'][-5:]:
        print(f'REFUSED   {refusal["time"]} {refusal.get("reason")} '
              f'{refusal.get("client") or refusal.get("peer") or ""}')
    for warning in body['warnings']:
        print(f'WARNING   {warning}')
    return 0


TAKEOVER_CALL = 300.0           # S6: seconds the take-over's checks may take (fence included)


def default_operator():
    """S6: the operator a take-over names when --operator is not given: the
    user of this session, as printable ASCII."""
    try:
        name = getpass.getuser()
    except Exception:
        name = ''
    name = ''.join(c for c in name if c.isascii() and c.isprintable())[:OPERATOR_MAX]
    return name.upper() or UNNAMED


def _takeover_command(args):
    """S6: the take-over through the standby's HA API; then, unless
    --no-wait, the new epoch followed until this node serves it."""
    token = _token(args.configuration)
    base = f'http://{args.host}:{args.ha_port}'
    body = {'confirm_down': args.confirm_down, 'powered_off': args.powered_off,
            'operator': args.operator or default_operator()}
    status, answer = _call(f'{base}/api/v1/ha/takeover', token, body, timeout=TAKEOVER_CALL)
    for check in answer.get('checks') or []:
        print(f'ETAPE HA: CHECK {check["n"]} {"OK    " if check["ok"] else "FAILED"} '
              f'{check["text"]}')
    if status != 202:
        print(f'ETAPE HA: TAKEOVER REFUSED ({status}): {answer.get("error")}', file=sys.stderr)
        return 1
    print(answer['answer'])
    for warning in answer.get('warnings') or []:
        print(f'ETAPE HA: WARNING: {warning}')
    if args.no_wait:
        return 0
    epoch = answer['epoch']
    end = time.monotonic() + args.wait
    while time.monotonic() < end:
        time.sleep(1.0)
        status, now = _call(f'{base}/api/v1/ha', token)
        if status != 200:
            continue
        record = now['lease']['record'] or {}
        if (record.get('epoch') == epoch and record.get('state') in SERVING
                and now.get('state') == 'HOLDER'):
            print(f'ETAPE HA: NODE {now["node"]} SERVES EPOCH {epoch}')
            return 0
        last = now.get('last_child') or {}
        if last.get('epoch') == epoch:
            print(f'ETAPE HA: THE SERVER OF EPOCH {epoch} ENDED (RC {last.get("rc")}): THE '
                  'TAKE-OVER DID NOT END WELL (SEE THE NODE\'S LOG)', file=sys.stderr)
            return 1
    print(f'ETAPE HA: EPOCH {epoch} NOT SERVED YET AFTER {args.wait:g} S (ITS SERVER STILL '
          'STARTS: status SHOWS IT)')
    return 0


def _token(configuration):
    config = load_server_configuration(Path(configuration))
    return reading.read_text(state_path(config.primary.tape_directory, TOKEN_FILE), 'ascii').strip()


def _call(url, token, body=None, timeout=30):
    """(status, body) of one request to an HA API (POST with a body);
    status None when nothing answered."""
    data = None if body is None else json.dumps(body).encode('utf-8')
    request = urllib.request.Request(url, data=data, method='GET' if body is None else 'POST',
                                     headers={'Authorization': f'Bearer {token}',
                                              'Content-Type': 'application/json'})
    try:
        with _HERE.open(request, timeout=timeout) as answer:
            return answer.status, json.loads(answer.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        text = exc.read().decode('utf-8', 'replace')
        try:
            return exc.code, json.loads(text)
        except ValueError:
            return exc.code, {'error': text}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return None, {'error': f'{type(exc).__name__}: {exc}'}


def _command(args):
    """S5: drain, release and resume, through the node's HA API (or, with
    --api-port, a drain or release through the server's management API);
    then, unless --no-wait, the drain followed to its end."""
    token = _token(args.configuration)
    body = {}
    if args.command == 'drain':
        body = {'deadline_seconds': args.deadline, 'hold_seconds': args.hold, 'stop': args.stop}
    elif args.command == 'release':
        body = {'force': args.force, 'deadline_seconds': args.deadline, 'hold_seconds': args.hold}
        if args.maintenance:
            body['maintenance'] = True
    through_server = getattr(args, 'api_port', None) is not None
    if through_server and body.get('maintenance'):
        print('ETAPE HA: --maintenance IS THE NODE\'S: USE ITS --ha-port', file=sys.stderr)
        return 2
    base = f'http://{args.host}:{args.api_port if through_server else args.ha_port}'
    status, answer = _call(f'{base}/api/v1/ha/{args.command}', token, body,
                           timeout=60)
    name = args.command.upper()
    if status not in (200, 202):
        print(f'ETAPE HA: {name} REFUSED ({status}): {answer.get("error")}', file=sys.stderr)
        return 1
    print(f'ETAPE HA: {name}: {answer.get("answer") or json.dumps(answer)}')
    if args.command == 'resume' or args.no_wait or status == 200:
        return 0
    epoch = answer.get('epoch')
    ident = answer.get('id')
    deadline = 0.0 if body.get('force') else float(body.get('deadline_seconds') or 0)
    end = time.monotonic() + deadline + FOLLOW_AFTER
    if through_server:
        return _follow_server(base, token, ident, end)
    return _follow_node(base, token, epoch, ident, end)


FOLLOW_AFTER = 120.0            # seconds a drain is followed past its deadline


def _follow_node(base, token, epoch, ident, end):
    """The drain of `epoch` (its id `ident`), by the node's GET: released
    (its record RELEASED, or a newer epoch: the other node may take it
    within one look), then the node that serves the next epoch; or its
    answer (EXPIRED).  A newer epoch that did not come from a release (its
    server lost the permit, or ended, while it drained) is no release; that of
    a tool is one, for a tool takes only an epoch that was released."""
    released = None
    while time.monotonic() < end:
        time.sleep(1.0)
        status, body = _call(f'{base}/api/v1/ha', token)
        if status != 200:
            continue
        record = body['lease']['record'] or {}
        drain = body.get('drain') or {}
        mine = drain.get('id') == ident and drain.get('epoch') == epoch
        if released is None:
            newer = record.get('epoch', 0) > epoch
            origin = (record.get('from') or {}) if newer else {}
            if origin.get('epoch') == epoch and origin.get('how') not in ('released', 'tool'):
                print(f'ETAPE HA: EPOCH {epoch} WAS NOT RELEASED: NODE {record.get("node")} TOOK '
                      f'EPOCH {record["epoch"]} ({str(origin.get("how")).upper()})',
                      file=sys.stderr)
                return 1
            if (record.get('epoch') == epoch and record.get('state') == 'RELEASED') or newer:
                released = True
                to = record.get('to') if record.get('epoch') == epoch else drain.get('to')
                print(f'ETAPE HA: EPOCH {epoch} RELEASED TO {to or "NO NODE"}')
            elif mine and drain.get('state') in ('EXPIRED', 'FAILED', 'STOPPED'):
                print(f'ETAPE HA: {drain.get("answer")} (EPOCH {epoch} {record.get("state")}, '
                      f'{drain.get("tries")} TRIES)', file=sys.stderr)
                return 1
            elif mine:
                # Review of S5, F1: quiet, but no standby to hand over to.
                waiting = drain.get('answer') == WAITING_STANDBY
                print(f'ETAPE HA: DRAINING EPOCH {epoch}: {drain.get("tries")} TRIES, '
                      f'{drain.get("mounted")} MOUNTED, {drain.get("left")} S LEFT'
                      + (f' - {NO_STANDBY}' if waiting else ''))
        if released and record.get('epoch', 0) > epoch and record.get('state') == 'HELD':
            print(f'ETAPE HA: NODE {record["node"]} SERVES EPOCH {record["epoch"]}')
            return 0
    if released is not None:
        print('ETAPE HA: NO NODE SERVES YET', file=sys.stderr)
        return 0
    print('ETAPE HA: THE DRAIN DID NOT END IN TIME', file=sys.stderr)
    return 1


def _follow_server(base, token, ident, end):
    while time.monotonic() < end:
        time.sleep(1.0)
        status, body = _call(f'{base}/api/v1/ha', token)
        if status is None:
            print('ETAPE HA: THE SERVER STOPPED (ITS EPOCH RELEASED, OR ENDED)')
            return 0
        drain = (body or {}).get('drain') or {}
        if drain.get('id') == ident and drain.get('state') in ('EXPIRED', 'FAILED', 'STOPPED'):
            print(f'ETAPE HA: {drain.get("answer")}', file=sys.stderr)
            return 1
    print('ETAPE HA: THE DRAIN DID NOT END IN TIME', file=sys.stderr)
    return 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog='per_drive_node.py',
                                     description='ETAPE HA node')
    sub = parser.add_subparsers(dest='command', required=True)
    run = sub.add_parser('run', help='run the node: door, lease watcher, HA API, the server '
                                     'while the node holds (other options go to the server)')
    run.add_argument('configuration', help='the configuration on the shared store (D1)')
    run.add_argument('--node', required=True, help="this node's name, 1-8 of A-Z 0-9")
    run.add_argument('--node-dir', required=True, help="the node's LOCAL folder")
    run.add_argument('--listen', type=doors.parse_endpoint, required=True,
                     help='where z/OS connects (HOST:PORT)')
    run.add_argument('--peer-listen', type=doors.parse_endpoint, required=True,
                     help='where the other doors connect (mutual TLS)')
    run.add_argument('--advertise', type=doors.parse_endpoint, required=True,
                     help='this node\'s peer line as the other nodes reach it (HOST:PORT)')
    run.add_argument('--server-port', type=int, required=True,
                     help="the server's port on the loopback")
    run.add_argument('--ha-port', type=int, required=True, help='the HA API, on the loopback')
    run.add_argument('--tls-cert', required=True)
    run.add_argument('--tls-key', required=True)
    run.add_argument('--tls-ca', required=True)
    run.add_argument('--door-keepalive', type=doors.tcp_keepalive.parse, default=None,
                     help="the door's TCP keepalive (IDLE,INTERVAL,COUNT or off)")
    status = sub.add_parser('status', help="this node's state, by its HA API")
    status.add_argument('configuration')
    status.add_argument('--ha-port', type=int, required=True)
    status.add_argument('--host', default='127.0.0.1')
    status.add_argument('--json', action='store_true')
    takeover = sub.add_parser('takeover', help='on a standby: take the epoch over from a node '
                                               'the operator confirms down')
    takeover.add_argument('configuration')
    takeover.add_argument('--ha-port', type=int, required=True, help="the standby's HA API")
    takeover.add_argument('--host', default='127.0.0.1')
    takeover.add_argument('--confirm-down', required=True, metavar='NODE',
                          help='the holder the operator states is down')
    takeover.add_argument('--powered-off', action='store_true',
                          help='the operator states that node is powered off: no wait for T_take')
    takeover.add_argument('--operator', help='who states it (default: this session\'s user)')
    takeover.add_argument('--no-wait', action='store_true',
                          help='answer at once, do not follow the new epoch')
    takeover.add_argument('--wait', type=float, default=900.0,
                          help='seconds to follow the new epoch until it is served (default 900)')
    for name, text in (('drain', 'hand the epoch over at a quiet instant (on the holder)'),
                       ('release', 'stop serving: at a quiet instant, or at once (--force)'),
                       ('resume', 'end the maintenance')):
        command = sub.add_parser(name, help=text)
        command.add_argument('configuration')
        command.add_argument('--ha-port', type=int, required=True, help="the node's HA API")
        command.add_argument('--host', default='127.0.0.1')
        if name == 'resume':
            continue
        command.add_argument('--deadline', type=float, default=600.0,
                             help='seconds to find the quiet instant (default 600)')
        command.add_argument('--hold', type=float, default=0.0,
                             help='seconds admission stays closed for the last unloads (0-10)')
        command.add_argument('--no-wait', action='store_true',
                             help='answer at once, do not follow the drain')
        if name == 'drain':
            command.add_argument('--stop', action='store_true',
                                 help='go on without a standby (the service stops)')
            command.add_argument('--api-port', type=int,
                                 help="through the server's management API instead")
        else:
            command.add_argument('--force', action='store_true',
                                 help='at once: writers in flight lose their session')
            command.add_argument('--maintenance', action='store_true',
                                 help='the node takes no free lease until resume')
    args, rest = parser.parse_known_args(argv)
    if args.command == 'run':
        logging.basicConfig(level=logging.WARNING, stream=sys.stderr,
                            format='%(asctime)s %(levelname)s %(message)s')
        for port in (args.server_port, args.ha_port):
            if not 0 < port <= 65535:
                parser.error(f'port {port} is not 1-65535')
        # D132 (#406): the node's files as its server's (the server's
        # --umask, which goes on to it with the other options).
        try:
            apply_umask(parse_umask(_option_value(rest, '--umask') or '077'))
        except ValueError as exc:
            parser.error(str(exc))
        for line in per_drive_lab.warnings():           # review REV6-1118, P2-7
            logging.warning('%s', line)
        try:
            return _run(args, rest)
        except NodeRefused as exc:
            logging.error('ETAPE HA: NODE NOT STARTED: %s', exc)
            print(json.dumps({'event': 'node_refused', 'reason': str(exc)}), flush=True)
            return 1
        except (OSError, ssl.SSLError, ValueError) as exc:
            logging.error('ETAPE HA: NODE NOT STARTED: %s: %s', type(exc).__name__, exc)
            print(json.dumps({'event': 'node_refused', 'reason': f'{type(exc).__name__}: {exc}'}),
                  flush=True)
            return 1
    if rest:
        parser.error(f'unrecognized arguments: {" ".join(rest)}')
    if not _is_here(args.host):
        print(f'ETAPE HA: --host {args.host}: THE KEY OF THE API GOES BY HTTP ONLY TO THIS SAME '
              'MACHINE (A LOOPBACK ADDRESS): GIVE THE ORDER IN THE MACHINE OF THAT NODE',
              file=sys.stderr)
        return 2
    if args.command == 'takeover':
        return _takeover_command(args)
    if args.command in ('drain', 'release', 'resume'):
        return _command(args)
    return _status(args)


if __name__ == '__main__':
    sys.exit(main())
