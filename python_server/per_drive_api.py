"""Design 53b: the management API of the ETAPE server, for a web UI.

HTTP with JSON (the standard library's ThreadingHTTPServer) on 127.0.0.1 by
default (another address only with TLS and users, design 76.7), a port of
its own (3495 by default).  Every path but /api/v1/health, /api/v1/ready,
/api/v1/auth, /api/v1/login and the web (/ui/) needs "Authorization: Bearer <token>":
with no user, the token created once (secrets) and kept in the primary
library's state folder (.etape-api-token); with users, a session or a
service key (design 76.6), each route checked against the caller's role.

Changes (53c) are checked against the library invariants by loading the
whole new configuration, written atomically (the previous kept as .prev)
and answered with "restart_required": the running server never changes
under its units; /api/v1/status says "pending_restart" until it restarts.

v1, read (53b):
  GET /api/v1/health               {"status": "ok"}: the process answers
                                   (liveness)
  GET /api/v1/ready                B2: {"status": "ready", ...} only when
                                   the server can serve tapes now (its ETP2
                                   listener accepts, the libraries are
                                   open, with "ha" its epoch HELD under a
                                   live permit and no drain); else 503
                                   {"status": "not ready", "reasons": [...]}
                                   for an orchestrator's traffic; no token
  GET /api/v1/status               libraries, units, sessions, mounts
  GET /api/v1/libraries            one summary per library
  GET /api/v1/libraries/{name}     the summary, its units and media
  GET /api/v1/devices              every unit and its library
v1, changes (53c), for the next start:
  POST   /api/v1/libraries                 a new library (no volumes yet)
  POST   /api/v1/libraries/{name}/volumes  {first, last, media}: images too
  PATCH  /api/v1/libraries/{name}          units, capacity, id, drive type
  DELETE /api/v1/libraries/{name}          an empty library, never the
                                           primary; no file is deleted
v1, a stand-alone library (design 69), at once (no restart):
  GET  /api/v1/libraries/{name}/volumes    each volume and its state:
                                           SCRATCH, PRIVATE, RESERVED or
                                           MOUNTED (with the unit), UNKNOWN
  POST /api/v1/libraries/{name}/volumes    {"volumes": [VOLSER...]} or
                                           {"first", "count"} (or "last"),
                                           at most 1000: new scratch images,
                                           SCRATCH in its catalog
  POST /api/v1/libraries/{name}/volumes/{volser}/scratch
                                           a PRIVATE (or UNKNOWN) volume back
                                           to scratch: its image to
                                           quarantine, a fresh one in place
  The POSTs answer 409 on a library-mode library; on a stand-alone library
  only in the file (not served yet), 409 until the restart.
v1, read for the web (design 74a):
  GET /api/v1/libraries/{name}/volumes?state=&prefix=&offset=&limit=
                                           any library: each volume with its
                                           status, state, media, unit and
                                           whether it is retained; counts
                                           before the filter, total after.
                                           "ledgers_age", of a stand-alone
                                           one: the seconds since its folder
                                           said which are (null: never)
  GET /api/v1/retained                     every library's retained volumes
                                           (the published set, P14a); the
                                           ledgers of a folder that does not
                                           answer, UNREADABLE
  GET /api/v1/audit?limit=&since=&device=&volume=&job=&event=
                                           the audit journal (design 42),
                                           newest first, read from its end
  GET /api/v1/status                       also started, pid, protocol,
                                           zos_connected, retained
Design 74b: the web itself, static files at /ui/ (no token: it asks for
it and sends it to the API), from --ui-dir, a whole build at a time
(per_drive_webfiles).
Design 74c: every change (POST, PATCH, DELETE that passes the token) is
recorded with who asked for it (the header X-ETAPE-Operator, as the web
sends it; "-" without it) and the answer, in the primary library's
etape-state/admin/etape-admin-YYYYMM.jsonl (append, fsynced).  No change is
made when that journal cannot be written (503).
  GET /api/v1/admin-log?limit=             the journal, newest first
Design 74d: the volumes added to a running library-mode (RMM) library are
taken at once, as a stand-alone library's (69): restart_required false.
Creating, changing or deleting a library still waits for the restart (the
session bound and the thread pool are sized at the start, P25 C4; a change
of units or capacity would change sessions already open).
  GET /api/v1/config                       the saved configuration, with
                                           what each library has pending;
                                           "age": the seconds since it was
                                           loaded (0, now; more, a folder
                                           does not answer)

Design 76 (76a): users and roles, checked here, never only by the web.
While etape-state/admin/etape-users.db has no user, the single token above
works as before (mode "token"); tools/etape_users.py makes the first user
on the server's machine and the mode becomes "users": a session (login) or
a service key in "Authorization: Bearer", and every route of ROUTES names
the permission it needs (one not there is not served: deny by default).
  GET   /api/v1/auth                       {"mode": "token" or "users"}, open
  POST  /api/v1/login                      {user, password}: a session, its
                                           roles and permissions (401, 423)
  GET   /api/v1/me                         who asks, roles, permissions
  POST  /api/v1/logout                     ends the session
  POST  /api/v1/me/password                {current, new}: log in again
A session ends after 30 minutes unused (per_drive_users.IDLE_SECONDS): a
GET with "X-ETAPE-Background: 1" (the web's poll with no user activity)
does not renew it; a service key is not affected.
Block 2 (before the beta): the API keys a user makes for itself, so that
nobody hands out the server's own key.  A key is made only from a web
session (never from another key), shown once, with a name and an end
(1 to 365 days, 90 by default), at most 10 live ones; the server keeps
its SHA-256.  An ended key is refused (401) and listed until revoked.
  GET    /api/v1/me/keys                   {count, keys: [{id, name,
                                           created, last_used, expires,
                                           expired}]} (also the tool's keys,
                                           expires null)
  POST   /api/v1/me/keys                   {name, days, password}: 201 {key,
                                           id, ...}; the user's password again
                                           (a session held a moment never
                                           becomes a key), 403 if wrong
  DELETE /api/v1/me/keys/{id}              revoke one of its own keys
A login refused for the address (429) or the user (423) says when to try
again in Retry-After (seconds); a 423 says in "lock" whether the user is
locked from this address ("address", 15 minutes, in the server's memory)
or for everyone ("user", 5 minutes).  GET /api/v1/users shows both
("locked", "lock", "locked_addresses"); "unlock" lifts both.
  GET   /api/v1/users                      admin-seguridad (user.manage)
  POST  /api/v1/users                      {name, password, roles}
  PATCH /api/v1/users/{name}               {roles, active, password,
                                           unlock, revoke_keys}; the last
                                           active admin-seguridad stays; a
                                           new password also revokes the
                                           keys the user made for itself
Every change, every refusal (401, 403) and every login and logout goes to
the admin journal with the authenticated user; never a password nor a
session.  D133 (#407): a refusal before anyone is known (401, a failed
login) is journalled once a client a minute and the rest counted in one
line a minute (RefusalLimiter).
D131 (#405): POST /api/v1/libraries/{name}/volumes/{volume}/release
{"digest", "discard_uncommitted", "overwritten_returns"}: a retained
volume whose image is its last commit back to service (GET
/api/v1/retained says each one's "ledger": state, digest and action).
D163 (#451): when the cut write was going over files of that commit, they
may be of an earlier use of the volume, already expired: 409 with, besides
"error", "overwritten" ({from, to, known: false when it is not known where
it began, the worst case}), "files" (those that would come back, as the
view of a rollback lists them) and "files_total"; released only with
"overwritten_returns": its "from", and who accepts it (the user, or
X-ETAPE-Operator with the token; 400 without).  "warnings" in both:
EXTENDED, the first of those files is the very one the cut job was
extending (DISP=MOD).  The answer's "rmm" ({step, commands, notes: [{code,
text}]}): the RMM commands that leave RMM as it was, in their order, and
what to look at first (per_drive_release.NOTES).
POST /api/v1/libraries/{name}/volumes/{volume}/replace {"digest"}: a
retained volume of a stand-alone library replaced now, or, in one of RMM's,
a RECOVERY or REJECTED one ordered (202, "already" when it was; the
operator's name is needed, 400 without): RMM's flow replaces it once RMM
releases it, which is RMM's to decide.  Until then {"digest", "cancel":
true} takes the order back (200, "marked": true or, not known yet, null,
and the RMM "commands" and "notes", as in "rmm").  409: a DIRTY one (its
flow goes by itself), a CLEAN or MOUNTED one (released if its image is its
last committed one; if not, nothing here puts it right), a HOLD in RMM
that is not the server's, no RMM agent.  GET /api/v1/retained says where it
is in "ledger", "replacement" (per_drive_rmmflow, RmmAgent.replacement;
null: its journals cannot be read now); a volume with an open order is
neither released nor taken back.
REV6 P2-6: a volume whose write was cut, back to its last committed file
(per_drive_rollback), only by this order; both need volume.replace.
  GET  /api/v1/libraries/{name}/volumes/{volume}/rollback
                                           what it would do: the files that
                                           stay, what is lost, what comes
                                           back, the RMM commands after it;
                                           409 when it would not (one view
                                           at a time: it reads the image)
  POST /api/v1/libraries/{name}/volumes/{volume}/rollback
                                           {"digest", "writer_ended": true,
                                           "overwritten_returns": the first
                                           file the cut job was writing over,
                                           when the view says so}
--api-host other than the loopback needs TLS (--api-tls-cert,
--api-tls-key) and users.
Design 76.12 (76c): the registered servers (peers, etape-peers.json).
  GET    /api/v1/peers                     {count, peers: [{name, url}]}
  POST   /api/v1/peers                     {name, url}: admin-seguridad
                                           (server.manage); https off this
                                           machine
  DELETE /api/v1/peers/{name}
A peer's web is the only other origin the API answers (CORS, OPTIONS 204;
403 for any other) and the only other place this server's web may talk to
(connect-src of the CSP of /ui/).  The servers never call each other.
Design 103 (S4): an HA node's server (started by per_drive_node.py).
  GET /api/v1/ha                           the epoch it holds, its state and
                                           counter, the permit left, the
                                           renewal latencies, the echo; S5:
                                           the drain (state, tries, volumes
                                           mounted, the deadline)
  GET /api/v1/status                       also "ha": {node, epoch, state}
Design 103 (S5, HA2_DESIGN 5): the token only (D5), never a user's session.
  POST /api/v1/ha/drain                    {deadline_seconds: 600,
                                           hold_seconds: 0, stop: false}:
                                           202 and the drain; 409 NO STANDBY
                                           NODE TO HAND OVER TO, A DRAIN IS
                                           ALREADY RUNNING, ...
  POST /api/v1/ha/release                  {force: false, deadline_seconds,
                                           hold_seconds}: a drain that stops
                                           the service (no standby needed);
                                           force, the release at once

The disk space of the libraries' folders (per_drive_diskspace), a
warning only (permission read), refreshed every interval_seconds (60):
  GET /api/v1/status                       also "disk": {state (the worst:
                                           ok, unknown, warning, critical),
                                           checked, interval_seconds,
                                           libraries: {name: as below}}
  GET /api/v1/libraries[/{name}]           each library's "disk": {state,
                                           used_percent, free_bytes,
                                           total_bytes, checked (ISO, UTC),
                                           warn_percent, critical_percent,
                                           error (when unknown)}

For the setup and the operator (before the beta):
  GET /api/v1/status                       also "listener" ({host, port,
                                           loopback_only} of the ETP2
                                           listener, null before it is up),
                                           each system's "addresses",
                                           "restart_commands" (etape.json's
                                           service.restart, [] without) and
                                           "scratch_supply" ({state, libraries:
                                           {name: ok, low or empty}} of the
                                           stand-alone libraries; empty: no
                                           scratch a mount can take on any
                                           medium, D155)
  GET /api/v1/libraries[/{name}]           also "capacity_ibm" (IBM's of each
                                           medium), "quarantine_days" and
                                           "scratch_media" per medium
                                           ({cartridge, volumes, scratch,
                                           threshold, threshold_default,
                                           state}; per_drive_scratchsupply)
                                           with "scratch_state" (a stand-alone
                                           library's; null for an SMS one,
                                           whose warning is OAM's)
  GET /api/v1/setup                        the installer's zos folder beside
                                           the configuration: {zos_folder,
                                           files: {ETAPECFG.txt, ETAPTEST.jcl},
                                           present: [names]}
  GET /api/v1/retained                     also each volume's "standalone"
                                           and "reason_code"
  GET /api/v1/users                        also each user's "tool_keys" (its
                                           keys with no end, the tool's)

Design 146.14: the copies of the tapes in the cloud (per_drive_tier, which
does the work; a server without it answers as one with nothing there).
Every answer is of what is configured and known: never a credential, nor
the name of the file that has them.
  GET  /api/v1/cloud                       the store, the transfers, the
                                           queue and each library
  POST /api/v1/cloud/pause, /resume        the copies stopped, or on again
                                           (200 {"paused"}); what a job waits
                                           for keeps coming
  POST /api/v1/libraries/{name}/volumes/{volume}/copy, /recall, /evict
                                           202 {library, volume, order, place,
                                           position (null: it began)}; 409 and
                                           why.  Permission volume.cloud, body
                                           {} or none
  GET  /api/v1/status                      also "cloud": {state, paused,
                                           libraries: {name: state}}, or null
  GET  /api/v1/libraries[/{name}]          also "cloud": the library's
                                           settings, or null
  GET  /api/v1/config                      the same, as saved
  GET  /api/v1/libraries/{name}/volumes    also each volume's "place" (disk,
                                           both, cloud or missing) and
                                           "copied_at"; both null in a library
                                           with nothing in the cloud.
                                           "places_age": the seconds since its
                                           folder said so (0, now; more, it
                                           does not answer; null, never)
The "cloud" of the server and of a library is changed only in the
configuration file (400 for a body that names it): whoever changed the
endpoint would send the tapes somewhere else.

D245: the users database, the admin journal and the audit journal are in the
folder of the first library.  While it does not answer, what needs one of them
is a 503 in FIRST_WAIT (AUDIT_WAIT) seconds: with users, every request but
/health, /ready and /auth; without them, the changes and the two journals.  The
API's lines of the admin journal wait and are written when it does.

It reads what the libraries publish (configuration, session catalog,
scratch state, retained set, audit journal, disk space); it never touches
the ETP2 path.  A bad request is answered with an error and never stops the
server.
"""
import dataclasses
import datetime
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import ssl
import stat
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager, suppress
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, unquote, urlsplit

from per_drive_access import read_by_others
from per_drive_answer import AnsweringHandler, ClientGone
from per_drive_audit import _files as audit_files, _parse as audit_parse, volume_or_none
from per_drive_bounded import Bounded, NotNow
from per_drive_config import (_read, expand_volumes, load_server_configuration,
                              save_server_configuration)
import per_drive_cloudconfig as cloudconfig
import per_drive_durability
import per_drive_fence as fence
import per_drive_lab
import per_drive_reading as reading
from per_drive_durability import EvidenceAborted, RecoveryRequired
from per_drive_drain import DrainRefused, drain_fields
from per_drive_layout import ledger_path, state_dir, state_path
from per_drive_look import Look
from per_drive_ownership import Turn
from per_drive_policy import CARTRIDGE, DRIVE_MEDIA, IBM_CAPACITY, LibraryPolicy, describe_devices
import per_drive_scratchsupply as scratchsupply
import per_drive_storage
from per_drive_scrub import LibraryScrub
from per_drive_loopback import session_bound
from per_drive_protocol import CONTROL_DEVICE, VERSION as PROTOCOL_VERSION
from per_drive_version import product_version
from per_drive_scratch import initialize_scratch
from per_drive_times import entry_utc
import per_drive_standalone as standalone
import per_drive_release
import per_drive_rollback
from per_drive_replacement import approvals
from per_drive_rmmflow import RmmAgent
from per_drive_peers import PeerError, Peers
from per_drive_users import (AuthError, DatabaseAway, SECURITY_ROLE, UserStore, check_name,
                             check_password, check_roles, token_principal)
from per_drive_tier import OrderRefused
from per_drive_webfiles import NOT_BUILT, WebFiles, WebNotServed

DEFAULT_PORT = 3495
MAX_PAGE = 1000             # 74a: volumes and audit records an answer gives
AUDIT_DEFAULT = 100
AUDIT_SCAN = 50000          # 74a: journal lines read at most for one answer
STATES = ('SCRATCH', 'PRIVATE', 'UNKNOWN', 'MOUNTED', 'RETAINED', 'RESERVED')
UI_TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
            '.mjs': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
            '.json': 'application/json', '.svg': 'image/svg+xml', '.png': 'image/png',
            '.ico': 'image/x-icon', '.woff2': 'font/woff2', '.woff': 'font/woff',
            '.ttf': 'font/ttf', '.map': 'application/json', '.txt': 'text/plain; charset=utf-8'}
# 74c: who asks for a change, as the web sends it (a name, not a secret).
OPERATOR = re.compile(r'[A-Za-z0-9 ._@-]{1,32}')
ADMIN_FILE = re.compile(r'etape-admin-(\d{6})\.jsonl')
ADMIN_TURN = 'etape-admin.lock'     # D243: who numbers a line of the admin journal
ADMIN_VOLUMES = 20          # 74c: VOLSERs of a request kept in the journal
# 74b: the web runs local; nothing comes from anywhere but this server.
UI_CSP = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
          "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; "
          "form-action 'self'")
# 76.12: a registered peer's address is the only other place the web talks to,
# and the only other origin the API answers (CORS).
CORS_METHODS = 'GET, POST, PATCH, DELETE'
CORS_HEADERS = 'Authorization, Content-Type, X-ETAPE-Operator, X-ETAPE-Background'
# The web's own polls (a GET sent with no user activity) carry this header:
# they never renew a session, so one left unattended ends after
# per_drive_users.IDLE_SECONDS.  API keys are not affected.
BACKGROUND_HEADER = 'X-ETAPE-Background'
# GET /api/v1/setup: what the installer wrote beside etape.json (its zos
# folder): these files whole, the others by name only.
SETUP_FOLDER = 'zos'
SETUP_FILES = ('ETAPECFG.txt', 'ETAPTEST.jcl')
SETUP_FILE_BYTES = 16384
SETUP_NAME = re.compile(r'[A-Za-z0-9_.-]{1,64}')
SETUP_LISTED = 50


def ui_csp(origins):
    """74b's CSP, with the registered peers in connect-src (76.12)."""
    if not origins:
        return UI_CSP
    return UI_CSP.replace("connect-src 'self'", "connect-src 'self' " + ' '.join(sorted(origins)))
TOKEN_FILE = '.etape-api-token'
USERS_FILE = 'etape-users.db'               # 76.3: in etape-state/admin
CONNECTION_TIMEOUT = 30                     # 76.7: a client that stops sending is dropped
MAX_CONNECTIONS = 32                        # D85: connections served at once; more are closed
# Review of S3, F2: at the stop, the seconds the requests already in
# dispatch (the API's only path to a write) get to end.
STOP_BOUND = 10.0
# D245: the seconds that a request waits for the folder of the first library
# (the users, the admin journal): more than SQLite's and Turn's 5, so that who
# holds the database is told apart from a folder that does not answer.  And
# for the audit journal, of which an answer reads up to AUDIT_SCAN lines.
FIRST_WAIT = 6.0
AUDIT_WAIT = 12.0
# Lab tests only: while the file this names exists, every request waits
# inside dispatch (a request held at the stop).
TEST_HOLD = 'ETAPE_TEST_API_HOLD'
SELF = 'self'                               # 76.4: any user, about itself
# Design 76 (76.5): the permission of every route.  A route that is not
# here is not served (deny by default), whoever asks.  Open, answered
# before any credential: GET health, GET ready (B2), GET auth, POST login.
ROUTES = (
    ('GET', ('status',), 'read'),
    ('GET', ('libraries',), 'read'),
    ('GET', ('libraries', '*'), 'read'),
    ('GET', ('devices',), 'read'),
    ('GET', ('systems',), 'read'),                  # design 91a
    ('GET', ('libraries', '*', 'volumes'), 'read'),
    ('GET', ('retained',), 'read'),
    ('GET', ('config',), 'read'),
    ('GET', ('setup',), 'read'),                    # the installer's zos files
    ('GET', ('cloud',), 'read'),                    # design 146.14
    ('POST', ('cloud', 'pause'), 'volume.cloud'),
    ('POST', ('cloud', 'resume'), 'volume.cloud'),
    ('POST', ('libraries', '*', 'volumes', '*', 'copy'), 'volume.cloud'),
    ('POST', ('libraries', '*', 'volumes', '*', 'recall'), 'volume.cloud'),
    ('POST', ('libraries', '*', 'volumes', '*', 'evict'), 'volume.cloud'),
    ('GET', ('audit',), 'audit.read'),
    ('GET', ('admin-log',), 'adminlog.read'),
    ('POST', ('libraries',), 'library.create'),
    ('POST', ('libraries', '*', 'volumes'), 'volume.add'),
    ('POST', ('libraries', '*', 'volumes', '*', 'scratch'), 'volume.scratch'),
    ('POST', ('libraries', '*', 'volumes', '*', 'replace'), 'volume.replace'),
    ('POST', ('libraries', '*', 'volumes', '*', 'verify'), 'volume.verify'),  # design 100
    # D131 (#405): a retained volume whose image is its last commit, back
    # to service; who may replace one may release it.
    ('POST', ('libraries', '*', 'volumes', '*', 'release'), 'volume.replace'),
    # REV6 P2-6: the view reads whole images and shows data set names.
    ('GET', ('libraries', '*', 'volumes', '*', 'rollback'), 'volume.replace'),
    ('POST', ('libraries', '*', 'volumes', '*', 'rollback'), 'volume.replace'),
    ('PATCH', ('libraries', '*'), 'library.change'),
    ('DELETE', ('libraries', '*'), 'library.delete'),
    ('GET', ('me',), SELF),
    ('POST', ('logout',), SELF),
    ('POST', ('me', 'password'), SELF),
    ('GET', ('me', 'keys'), SELF),                  # block 2: its own API keys
    ('POST', ('me', 'keys'), SELF),
    ('DELETE', ('me', 'keys', '*'), SELF),
    ('GET', ('users',), 'user.manage'),
    ('POST', ('users',), 'user.manage'),
    ('PATCH', ('users', '*'), 'user.manage'),
    ('GET', ('peers',), 'read'),                    # 76.12
    ('GET', ('ha',), 'read'),                       # design 103 (S4): the holder's lease
    ('POST', ('ha', 'drain'), 'server.manage'),     # design 103 (S5): the token only (D5)
    ('POST', ('ha', 'release'), 'server.manage'),
    ('POST', ('peers',), 'server.manage'),
    ('DELETE', ('peers', '*'), 'server.manage'),
)
# 76.5: never a secret in the admin journal.  Design 146: a "cloud" sent
# here is refused, and recorded without its value: it may hold the store's
# credentials, as such or inside an endpoint.
SECRET_KEYS = {'password', 'current', 'new', 'cloud', 'credentials_file', *cloudconfig.FIELDS}
REDACTED_DEPTH = 8          # no body this API takes nests more than two
CLOUD_ORDERS = ('copy', 'recall', 'evict')
CLOUD_IN_FILE = ('The "cloud" of the server and of a library is not changed by this API: it is '
                 'changed in the server\'s configuration file, and it holds after a restart')


def _segments(path):
    """The segments of a path, each decoded after the split (D229: a client
    encodes the @, # and $ of a library's name), so an encoded slash makes
    no segment.  None: one holds a slash or a character no name has."""
    parts = [unquote(part) for part in path.split('/') if part]
    if any(not part.isprintable() or '/' in part or '\\' in part for part in parts):
        return None
    return parts


def route_permission(method, resource):
    """76.5: the permission (method, path) needs, or None: not served."""
    for verb, pattern, permission in ROUTES:
        if verb == method and len(pattern) == len(resource) and all(
                part in ('*', got) for part, got in zip(pattern, resource)):
            return permission
    return None
MAX_BODY = 65536
MAX_VOLUMES = 10000
CREATE_KEYS = {'name', 'library_id', 'drive_type', 'tape_directory', 'devices',
               'capacity_bytes', 'capacity', 'capacity_mode', 'require_vol1', 'standalone',
               'max_block', 'scratch_threshold', 'storage'}
# Design 95: "capacity" ({"MEDIAn": bytes}, the custom capacities) too; a
# null capacity_bytes or capacity in a change removes it (IBM's again), and
# a "capacity" replaces every custom capacity (capacity_bytes too).
# The low-scratch warning: "scratch_threshold" ({"MEDIAn": count}, a
# stand-alone library's); null or {} removes it (the defaults again).
PATCH_KEYS = {'library_id', 'drive_type', 'devices', 'capacity_bytes', 'capacity', 'capacity_mode',
              'require_vol1', 'max_block', 'scratch_threshold', 'storage'}
# Design 91a: a library's systems, only on a server that names systems (as
# its units, they change at the next start); on another, 400 as before.
SYSTEMS_KEY = 'systems'


def media_capacities(config):
    """Design 95: the capacity of each medium of a library's drive type
    (MEDIA1-4: its custom one or IBM's), as its mounts report it."""
    media = DRIVE_MEDIA.get(config.drive_type, DRIVE_MEDIA['3480'])
    return {medium: config.policy.media_capacity(CARTRIDGE[medium]) for medium in media}


def ibm_capacities(config):
    """Design 95: IBM's capacity of each medium of the library's drive type
    (per_drive_policy.IBM_CAPACITY), so the web tells a custom one."""
    media = DRIVE_MEDIA.get(config.drive_type, DRIVE_MEDIA['3480'])
    return {medium: IBM_CAPACITY[(config.drive_type, medium)] for medium in media}


def cloud_settings(config):
    """Design 146.14: a library's "cloud" as configured (copy,
    copy_after_minutes, behind_hours, evict), or None without it."""
    cloud = getattr(config, 'cloud', None)
    return None if cloud is None else dataclasses.asdict(cloud)


def no_cloud():
    """GET /api/v1/cloud of a server with nothing of the cloud (146.14)."""
    return {'configured': False, 'endpoint': None, 'region': None, 'bucket': None,
            'prefix': None, 'storage_class': None, 'state': 'off', 'paused': False,
            'paused_by': None, 'paused_at': None, 'last_error': None, 'transfers': [],
            'queue': [], 'queue_total': {'copy': 0, 'recall': 0}, 'libraries': {}}


def scratch_media_counts(config, store):
    """An SMS library's scratch volumes per medium, as RMM reported them
    (its scratch state); its warning is OAM's, so no threshold nor state.
    scratch None when the library keeps no scratch state."""
    volumes = scratchsupply.volumes_by_medium(config)
    scratch = getattr(store, 'scratch', None)
    counts = None
    if scratch is not None:
        counts = {medium: 0 for medium in volumes}
        configured = config.policy.volumes or ()
        for volume, entry in scratch.known().items():
            if (volume in configured and isinstance(entry, dict)
                    and entry.get('status') == 'SCRATCH'):
                medium = scratchsupply.medium_of(config, volume)
                counts[medium] = counts.get(medium, 0) + 1
    return {medium: {'cartridge': CARTRIDGE[medium], 'volumes': volumes[medium],
                     'scratch': counts.get(medium, 0) if counts is not None else None,
                     'threshold': None, 'threshold_default': None, 'state': None}
            for medium in volumes}


def listener_of(etp2):
    """The tape-protocol listener's address: {host, port, loopback_only},
    or None before it is up.  loopback_only: z/OS can never reach it."""
    address = getattr(etp2, 'address', None) if etp2 is not None else None
    if not address:
        return None
    host = str(address[0])
    try:
        loopback = ipaddress.ip_address(host.split('%')[0]).is_loopback
    except ValueError:
        loopback = False
    return {'host': host, 'port': address[1], 'loopback_only': loopback}


def reason_code(source, ledger):
    """A retained volume's reason, as a code the web translates."""
    state = ledger.get('state') if isinstance(ledger, dict) else None
    codes = {'UNREADABLE': 'LEDGER_UNREADABLE', 'DIRTY': 'WRITE_CUT',
             'RECOVERY': 'COMMIT_FAILED', 'REJECTED': 'LEDGER_DAMAGED'}
    if state in codes:
        return codes[state]
    if source == 'catalog':
        return 'SESSION_ENDED'
    if state in ('MOUNTED', 'CLEAN'):
        # The startup check (Ledger.recover) could not check the image
        # against its last confirmation: missing, unreadable (an OSError)
        # or different ("committed image mismatch"), a MOUNTED ledger (the
        # server stopped with it mounted) as a CLEAN one.
        return 'IMAGE_NOT_VERIFIED'
    return 'OTHER'


NO_SETUP = {'zos_folder': None, 'files': {}, 'present': []}


def setup_files(folder):
    """GET /api/v1/setup: the installer's zos folder beside the
    configuration, ETAPECFG.txt and ETAPTEST.jcl whole (each a regular
    file of at most SETUP_FILE_BYTES of ASCII, its lines ended by LF) and
    the names of the regular files in it.  Never an error: without the
    folder, nothing."""
    out = {**NO_SETUP, 'files': {}}
    try:
        if not stat.S_ISDIR(os.lstat(folder).st_mode):
            return out
        out['zos_folder'] = str(Path(folder).resolve())
        names = []
        for entry in os.scandir(folder):
            if (SETUP_NAME.fullmatch(entry.name)
                    and entry.is_file(follow_symlinks=False)):
                names.append(entry.name)
        out['present'] = sorted(names)[:SETUP_LISTED]
    except OSError:
        return out
    for name in SETUP_FILES:
        path = Path(folder) / name
        try:
            info = os.lstat(path)
            if not stat.S_ISREG(info.st_mode) or info.st_size > SETUP_FILE_BYTES:
                continue
            with reading.open_read(path) as stream:
                data = stream.read(SETUP_FILE_BYTES + 1)
        except OSError:
            continue
        if len(data) > SETUP_FILE_BYTES or not data.isascii():
            continue
        out['files'][name] = data.decode('ascii').replace('\r\n', '\n')
    return out


def _digest(path):
    return hashlib.sha256(reading.read_bytes(path)).hexdigest()


def _utc(seconds):
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).strftime(
        '%Y-%m-%dT%H:%M:%SZ')


def _number(query, key, default):
    """A non-negative integer of the query string, or the default."""
    text = (query.get(key) or [''])[0]
    if not text:
        return default
    if not text.isdigit():
        raise ApiError(400, f'{key} is a number')
    return int(text)


def _lines_from_the_end(paths, block=65536):
    """The lines of these files (oldest first) newest first: each file read
    backwards in blocks, never whole (a month of a 256-unit campaign is tens
    of MB).  The newest file's last line may be torn (a crash during its
    write): it comes too, and fails its parse."""
    for path in reversed(paths):
        try:
            stream = reading.open_read(path)
        except OSError:
            continue
        with stream:
            position = stream.seek(0, os.SEEK_END)
            rest = b''
            while position > 0:
                step = min(block, position)
                position -= step
                stream.seek(position)
                lines = (stream.read(step) + rest).split(b'\n')
                rest = lines[0]
                for line in reversed(lines[1:]):
                    if line:
                        yield line
            if rest:
                yield rest


def users_journal_mode(server_config):
    """Design 103 (S3, D5): the users database's journal mode, DELETE with
    "ha" (a shared store) or (design 145.4) when the primary library, where
    it lives, is on network storage; WAL without, as before.  WAL needs
    memory shared by its readers, which no network file system gives."""
    if getattr(server_config, 'ha', None) is not None:
        return 'DELETE'
    for primary in getattr(server_config, 'libraries', ())[:1]:
        kind = (getattr(primary, 'storage', None)
                or per_drive_storage.describe(primary.tape_directory).kind)
        if kind == per_drive_storage.NETWORK:
            return 'DELETE'
    return 'WAL'


def load_token(directory):
    """The API token kept in the primary library's state folder; a new one
    the first time (written whole: a temporary file, then a rename)."""
    path = state_path(directory, TOKEN_FILE)
    try:
        token = reading.read_text(path, 'ascii').strip()
    except FileNotFoundError:
        token = ''
    if len(token) >= 32:
        restrict_secret(path)                   # D132: one an older server left 0644
        return token
    token = secrets.token_urlsafe(32)
    fence.make_dir(path.parent, parents=True, exist_ok=True)
    # D86 (#342): as the configuration (D65): the bytes on the disk before
    # the rename names the file, and the rename made durable; a power cut
    # never leaves an empty token that the next start would replace.  HA2:
    # write_atomic does exactly that (its temporary named its own, no .new).
    # D132 (#406): 0600 on POSIX, whatever the umask.
    fence.write_atomic(path, (token + '\n').encode('ascii'), mode=0o600)
    restrict_secret(path)
    return token


def restrict_secret(path):
    """D132 (#406): a secret file (the token, the users database) readable
    by others than its owner is narrowed to 0600 on POSIX; a failure is
    said, never fatal (the file is read as before).  On Windows (D244) it is
    only said: its access is the one of its folder."""
    try:
        if not fence.POSIX:
            others = read_by_others(path)
            if others:
                logging.warning('ETAPE: %s can be read by other users of this machine (%s), and '
                                'with it the users, the journals and the tapes: narrow the access '
                                'of its library folder (installation guide, 5.3)', path,
                                ', '.join(others))
            return
        if os.stat(path).st_mode & 0o077 and fence.restrict(path):
            logging.warning('ETAPE: %s was readable by others than its owner: now 0600', path)
    except FileNotFoundError:
        pass
    except OSError as exc:
        logging.warning('ETAPE: %s not narrowed to 0600: %s' if fence.POSIX else
                        'ETAPE: who can read %s is not known: %s', path, exc)


class _TlsRefused(Exception):
    """A connection that ended in its TLS handshake; its text, the reason."""


class _BoundedHTTPServer(ThreadingHTTPServer):
    """D85 (#341): at most MAX_CONNECTIONS connections are served at once
    (one thread each); a connection beyond them is closed at once, so a
    hostile or broken client cannot take a thread for every connection it
    opens.  The slot is given back when the request's thread ends."""
    daemon_threads = True

    def __init__(self, *args, **kwargs):
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self.refusals = RefusalLimiter(self._log_refused)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def service_actions(self):
        super().service_actions()
        self.refusals.tick()                    # a window that has ended

    def server_close(self):
        super().server_close()
        self.refusals.flush()                   # the count of the last window

    def handle_error(self, request, client_address):
        """A refused TLS handshake (a client that does not trust the
        certificate, plain HTTP, a port scan) is one line in the log, its
        reason bounded: the first of each address a minute, and the rest in
        one line that counts them, with their reasons (RefusalLimiter, as
        D133).  Any other error keeps its traceback, always."""
        exc = sys.exc_info()[1]
        if not isinstance(exc, _TlsRefused):
            super().handle_error(request, client_address)
            return
        reason = ''.join(c if c.isprintable() else '?' for c in str(exc)[:160])
        self.refusals.refused(dict(client=client_address[0], status=0, reason=reason),
                              user=reason)      # kept as the names of failed logins are

    @staticmethod
    def _log_refused(entry):
        """What RefusalLimiter gives: a refusal, or a window's count."""
        rest = entry.get('result')
        if rest is None:
            logging.warning('ETAPE management API: TLS connection from %s refused: %s',
                            entry['client'], entry['reason'])
            return
        clients = [f'{client} ({sum(n.values())})' for client, n in rest['clients'].items()]
        if rest['client_count'] > len(clients):
            clients.append(f'{rest["client_count"] - len(clients)} more addresses')
        logging.warning('ETAPE management API: %d more TLS connections refused in %s s, from %s: %s',
                        rest['not_journalled'], rest['window_seconds'], ', '.join(clients),
                        '; '.join(rest.get('users', ())))


class ApiError(Exception):
    def __init__(self, status, message, retry_after=None, lock=None, details=None):
        super().__init__(message)
        self.status, self.message = status, message
        self.retry_after = retry_after      # block 2: Retry-After (429, 423)
        self.lock = lock                    # 423: "lock" of the body, 'address' or 'user'
        self.details = details or {}        # D163: more of the body, beside "error"


class AdminJournal:
    """74c: the changes asked of the API, one JSON line each (n, time,
    operator, client, method, path, request, status, result), appended and
    fsynced in etape-state/admin/etape-admin-YYYYMM.jsonl of the primary
    library.  The token is never recorded.

    D243: etape_users.py and the setup write in it beside the running server,
    so n is looked for in the file at each line, by one process at a time.
    A journal that has a number twice keeps both lines."""

    def __init__(self, directory, clock=time.time):
        self.folder = state_dir(directory) / 'admin'
        self.clock = clock
        self.lock = threading.Lock()
        self._alone = True
        self.count = None                 # its folder did not say: the next record() asks
        try:
            self.count = self._highest()
        except OSError as exc:
            logging.warning('ETAPE: the admin journal cannot be read now: %s', exc)

    def _highest(self):
        # Before D243 the last line could have a lower number than others.
        return max(self._numbers(MAX_PAGE), default=0)

    def _numbers(self, lines):
        """The n of the last `lines` lines that have one (a torn one has not)."""
        found = []
        for line in _lines_from_the_end(self.files()):
            try:
                found.append(int(json.loads(line)['n']))
            except (ValueError, KeyError, TypeError):
                continue
            if len(found) >= lines:
                break
        return found

    def files(self):
        """The oldest first; OSError when its folder does not say."""
        found = [(match.group(1), self.folder / entry.name)
                 for entry in reading.entries(self.folder)
                 if (match := ADMIN_FILE.fullmatch(entry.name))]
        return [path for _, path in sorted(found)]

    def _path(self, now):
        month = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime('%Y%m')
        return self.folder / f'etape-admin-{month}.jsonl'

    def writable(self):
        """OSError when this month's file cannot be opened for append."""
        fence.make_dir(self.folder, parents=True, exist_ok=True)
        with fence.open_write(self._path(self.clock()), 'ab'):
            pass

    def record(self, entry, now=None):
        """The entry as it is written.  now: when it happened (else, now)."""
        with self.lock:
            now = self.clock() if now is None else now
            if self.count is None:
                self.count = self._highest()
            fence.make_dir(self.folder, parents=True, exist_ok=True)
            with self._turn():
                n = max([self.count, *self._numbers(1)]) + 1
                entry = dict(entry, n=n, time=_utc(now))
                line = (json.dumps(entry, sort_keys=True, separators=(',', ':'))
                        + '\n').encode('utf-8')
                fence.append_line(self._path(now), line, short='Short admin journal write')
            self.count = n
            return entry

    @contextmanager
    def _turn(self):
        """Alone in the journal, or without it when it cannot be had (a folder
        without locks, a process that keeps it): a line is worth more than
        its number."""
        turn = Turn(self.folder / ADMIN_TURN)
        try:
            turn.__enter__()
            self._alone = True
        except OSError as exc:
            if self._alone:                     # said once while it lasts
                logging.warning('ETAPE admin journal: its lines are numbered with no lock, and a '
                                'tool beside the server may repeat one: %s', exc)
            turn, self._alone = None, False
        try:
            yield
        finally:
            if turn is not None:
                turn.__exit__()

    def beside(self, directory):
        """The journal of another library's folder, for a line that this one
        cannot take now (per_drive_tierevict)."""
        return AdminJournal(directory, self.clock)

    def entries(self, limit):
        out = []
        for line in _lines_from_the_end(self.files()):
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
            if len(out) >= limit:
                break
        return out


class JournalLines:
    """D245: the API's lines of the admin journal, which is in the folder of
    the first library.  One thread writes them, in order, each with the time
    when it happened.  Who gives one waits for it, but no longer than
    FIRST_WAIT since that thread began with the line it is at: a folder that
    does not answer keeps no request, and the lines are written when it does.
    One that is not written is in the server's log."""
    KEPT = 1000                             # lines that wait, at most

    def __init__(self, journal):
        self.journal = journal
        self._cond = threading.Condition()
        self._lines = deque()               # [entry, when, it has ended]
        self._began = None                  # when the line being written did
        self._said = False

    def put(self, entry, wait=True):
        """One more line (never raises).  wait False: it is not waited for."""
        with self._cond:
            if len(self._lines) >= self.KEPT:
                self._lost(entry, f'{self.KEPT} lines wait for its folder')
                return
            line = [entry, self.journal.clock(), False]
            self._lines.append(line)
            idle, self._began = self._began is None, self._began or time.monotonic()
        if idle:
            try:
                threading.Thread(target=self._write, name='etape-api-journal', daemon=True).start()
            except RuntimeError:            # the system gives no more: here
                self._write()
        if wait:
            self._wait(lambda: line[2])

    def settle(self):
        """At the stop: the lines that wait are written, or are in the log."""
        if not self._wait(lambda: not self._lines):
            with self._cond:
                for entry, _, _ in self._lines:
                    self._lost(entry, 'the server stops and its folder does not answer')

    def at_work(self):
        with self._cond:
            return self._began is not None

    def _wait(self, done):
        end = time.monotonic() + FIRST_WAIT
        with self._cond:
            while not done():
                now = time.monotonic()
                left = min(end, self._began + FIRST_WAIT) - now
                if left <= 0:
                    if not self._said:
                        self._said = True
                        logging.error('ETAPE admin journal: its folder has not answered in %.0f s: '
                                      'its lines wait until it does', now - self._began)
                    return False
                self._cond.wait(left)
        return True

    def _write(self):
        while True:
            with self._cond:
                if not self._lines:
                    self._began = None
                    self._cond.notify_all()
                    return
                line, self._began = self._lines[0], time.monotonic()
            try:
                self.journal.record(line[0], line[1])
            except Exception as exc:
                self._lost(line[0], exc)
            with self._cond:
                self._lines.popleft()
                line[2], said, self._said = True, self._said, False
                self._cond.notify_all()
            if said:
                logging.warning('ETAPE admin journal: its folder answers again')

    @staticmethod
    def _lost(entry, why):
        logging.error('ETAPE admin journal: %s %s (operator %s) not recorded: %s',
                      entry.get('method'), entry.get('path'), entry.get('operator'), why,
                      exc_info=why if isinstance(why, Exception) else None)


# The ends of a refusal (of the release, of the rollback) that leaves the
# volume to its replacement.
REPLACED = ('replaced, not released', 'write over them: it is replaced, not taken back',
            'replace it')


def replaced_there(text, config):
    """A refusal as the volume's library can follow it: in one of RMM's the
    replacement waits for RMM."""
    if getattr(config, 'standalone', False) or not text.endswith(REPLACED):
        return text
    return text + ('.  In a library of RMM\'s the operator orders it (replace) and RMM\'s flow does '
                   'it once RMM releases the volume; a DIRTY one goes by itself')


class RefusalLimiter:
    """D133 (#407, review REV6-1118 P2-5): the admin journal is bounded
    against requests refused before anyone is known (no credential, a wrong
    or ended one, a failed login): one line per client a window (its first
    refusal, at most `lines` clients a window) and, at the window's end, one
    line that counts the rest per client and status (the `clients` busiest,
    the others in '*').  Changes, logins, logouts and the refusals of an
    authenticated user (403) are journalled whole, as before.  The refused
    TLS handshakes in the server's log have their own (_BoundedHTTPServer).

    Before, every such request was one fsynced line: a scanner, a monitor
    without credentials or a web tab whose session ended grew the journal
    about 1.3 GB a day per client, on the tapes' file system."""

    WINDOW = 60.0
    LINES = 20
    CLIENTS = 16
    TRACKED = 1024          # clients counted at once; more go to '*'
    USERS = 8               # user names of failed logins kept a window

    def __init__(self, record, clock=time.monotonic, window=None, lines=None, later=None):
        self.record = record                # writes one journal entry (never raises)
        self.later = later or record        # and one that nobody waits for (D245)
        self.clock = clock
        self.window = self.WINDOW if window is None else window
        self.lines = self.LINES if lines is None else lines
        self.lock = threading.Lock()
        self._reset(None)

    def _reset(self, start):
        self.start = start
        self.journalled = set()
        self.counts = {}                    # client: {status: n}
        self.users = set()
        self.total = 0

    def _ended(self, now):
        """The summary of a window that has ended (and a new one), or None."""
        if self.start is None or now - self.start < self.window:
            return None
        summary = self._summary(now)
        self._reset(None)
        return summary

    def _summary(self, now):
        if not self.total:
            return None
        busiest = sorted(self.counts.items(), key=lambda item: -sum(item[1].values()))
        shown = {client: {str(status): n for status, n in sorted(statuses.items())}
                 for client, statuses in busiest[:self.CLIENTS]}
        statuses = {}
        for counted in self.counts.values():
            for status, n in counted.items():
                statuses[str(status)] = statuses.get(str(status), 0) + n
        return dict(operator='-', client='*', method='-', path='(refused requests)',
                    request=None, status=max(int(s) for s in statuses),
                    result={'not_journalled': self.total, 'statuses': statuses,
                            'clients': shown, 'client_count': len(self.counts),
                            'window_seconds': round(now - self.start, 1),
                            **({'users': sorted(self.users)} if self.users else {})})

    def refused(self, entry, user=None):
        """One refused request: journalled whole, or counted."""
        summary = write = None
        with self.lock:
            now = self.clock()
            summary = self._ended(now)
            if self.start is None:
                self.start = now
            client = entry.get('client') or '-'
            if client not in self.journalled and len(self.journalled) < self.lines:
                self.journalled.add(client)
                write = entry
            else:
                key = client if client in self.counts or len(self.counts) < self.TRACKED else '*'
                counted = self.counts.setdefault(key, {})
                counted[entry['status']] = counted.get(entry['status'], 0) + 1
                self.total += 1
                if user and len(self.users) < self.USERS:
                    self.users.add(user)
        if summary is not None:
            self.record(summary)
        if write is not None:
            self.record(write)

    def tick(self):
        """The summary of a window that ended with no refusal since."""
        with self.lock:
            summary = self._ended(self.clock())
        if summary is not None:
            self.later(summary)

    def flush(self):
        """At the stop: the summary of the window running, if any."""
        with self.lock:
            summary = self._summary(self.clock()) if self.start is not None else None
            self._reset(None)
        if summary is not None:
            self.record(summary)


def _redacted(body, depth=0):
    """76.5: a request's secrets never reach the journal, at whatever depth
    they came (a refused body is recorded too)."""
    if not isinstance(body, (dict, list)):
        return body
    if depth == REDACTED_DEPTH:
        return '...'
    if isinstance(body, list):
        return [_redacted(value, depth + 1) for value in body]
    return {key: ('***' if key in SECRET_KEYS else _redacted(value, depth + 1))
            for key, value in body.items()}


def _shorten(body):
    """A request as the journal keeps it: a long list of VOLSERs cut."""
    if isinstance(body, dict) and isinstance(body.get('volumes'), list) \
            and len(body['volumes']) > ADMIN_VOLUMES:
        return dict(body, volumes=body['volumes'][:ADMIN_VOLUMES],
                    volumes_count=len(body['volumes']))
    return body


class ManagementApi:
    def __init__(self, router, server_config, host='127.0.0.1', port=DEFAULT_PORT, ui_dir=None,
                 tls_cert=None, tls_key=None, ha=None):
        if (tls_cert is None) != (tls_key is None):
            raise ValueError('TLS needs a certificate and its key')
        self.router = router
        # Design 103 (S4): the holder (per_drive_ha.Holder) of an HA node's
        # server: GET /api/v1/ha and "ha" in /api/v1/status; None, neither.
        self.ha = ha
        self.config = server_config
        self.host = host
        self.started = time.time()
        self.web = WebFiles(ui_dir) if ui_dir else None               # 74b, DEF-7
        self.token = load_token(server_config.primary.tape_directory)
        self.admin = AdminJournal(server_config.primary.tape_directory)   # 74c
        # D245: what is in the folder of the first library, for a bounded time.
        self._lines = JournalLines(self.admin)
        first = f'first library {server_config.primary.name}'
        self._first = Bounded(f'{first} (users, admin journal)', wait=FIRST_WAIT,
                              lost='nobody signs in and nothing is changed in the management API')
        self._audits = Bounded(f'{first} (audit journal)', wait=AUDIT_WAIT,
                               lost='the management API shows none of it')
        self.refusals = RefusalLimiter(self._journal,                      # D133
                                       later=partial(self._lines.put, wait=False))
        self.peers = Peers(state_dir(server_config.primary.tape_directory) / 'admin')  # 76.12
        # 76.3: the users; a file that cannot be opened leaves the API at 503
        # (but /health): never the single token in its place.
        try:
            self.users = UserStore(state_dir(server_config.primary.tape_directory) / 'admin'
                                   / USERS_FILE, journal_mode=users_journal_mode(server_config))
        except Exception:
            logging.exception('ETAPE management API: the users file cannot be opened')
            self.users = None
        else:
            self.users.orders = self._first
            with suppress(Exception):       # the mode, seen now; if not, each request says it
                self.users.has_users()
        # 76.7: another address than the loopback only with TLS and users.
        if host != '127.0.0.1':
            if tls_cert is None:
                raise ValueError('The management API listens on another address than the '
                                 'loopback only with TLS')
            if self.users is None or not self.users.some:
                raise ValueError('The management API listens on another address than the '
                                 'loopback only with users')
        self.config_path = server_config.path
        # The file as the running server has it: at the start, and after a
        # change made live (design 69) on top of exactly that file.
        self._started = _digest(self.config_path)
        self._write_lock = threading.RLock()
        self._users_lock = threading.Lock()     # the last security administrator: check and change
        self._looks, self._looks_lock = {}, threading.Lock()    # _look()
        self._viewing = None                # (library, volume) of the rollback view running
        self._view_lock = threading.Condition()
        self._httpd = _BoundedHTTPServer((host, port), self._handler())
        self.scheme = 'http'
        if tls_cert is not None:
            # 76.7: TLS 1.2 or later; the handshake runs in the request's
            # thread (Handler.setup), never in the one that accepts.
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(str(tls_cert), str(tls_key))
            self._httpd.socket = context.wrap_socket(self._httpd.socket, server_side=True,
                                                     do_handshake_on_connect=False)
            self.scheme = 'https'
        self.port = self._httpd.server_address[1]
        self._thread = None
        # Review of S3, F2: the requests inside dispatch (each can write);
        # from close() on none enters (503).
        self._gate = threading.Condition()
        self._busy = 0
        self._closing = False
        self._test_hold = per_drive_lab.get(TEST_HOLD) or None
        # B2: the ETP2 listener (per_drive_loopback.DriveSocketServer), set
        # by per_drive_server just before it accepts; /api/v1/ready.
        self.etp2 = None

    # -- life --------------------------------------------------------------
    def start(self):
        self._thread = threading.Thread(target=self._httpd.serve_forever, name='etape-api',
                                        daemon=True)
        self._thread.start()
        return self

    def close(self, bound=STOP_BOUND):
        """Stop: no request enters dispatch any more (503), the listener
        ends, and the requests already in dispatch get `bound` seconds to
        end (review of S3, F2: still_running() then names any left).  The
        users database is closed only with none left."""
        with self._gate:
            self._closing = True
        self._httpd.shutdown()
        self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=10)
        with self._gate:
            idle = self._gate.wait_for(lambda: self._busy == 0, timeout=bound)
        self.refusals.flush()                   # D133: the count of the last window
        self._lines.settle()
        if self.users is not None and idle:
            try:
                self._first.run(self.users.close)
            except NotNow:                      # said, and named by waiting()
                pass

    def waiting(self):
        """D245: what of the API is still inside the folder of the first
        library, which does not answer."""
        return [f'etape-api {name}' for name, orders in (
            ('users', self._first), ('admin journal', self._lines)) if orders.at_work()]

    def still_running(self):
        """Review of S3, F2: what of the API could still write after
        close(): its listener thread, the requests still in dispatch, and
        what waits for the first library's folder."""
        names = []
        if self._thread is not None and self._thread.is_alive():
            names.append('etape-api')
        with self._gate:
            busy = self._busy
        if busy:
            names.append(f'etape-api requests ({busy})')
        return names + self.waiting()

    def _test_wait(self):
        if not os.path.exists(self._test_hold):
            return
        print(json.dumps({'event': 'api_test_hold', 'file': self._test_hold}), flush=True)
        while os.path.exists(self._test_hold):
            time.sleep(0.05)

    # -- views -------------------------------------------------------------
    def _look(self, key, read, what):
        """What a view needs of the folder of a library, which may not
        answer: read(), in a thread (per_drive_look.Look.ask).  what: the
        words of the log for it."""
        def say(why):
            logging.warning('ETAPE API: %s not known now (%s): what is shown of %s is from before',
                            what[0], why, what[1])
        with self._looks_lock:
            look = self._looks.get(key)
            if look is None:
                look = self._looks[key] = Look(what[0], read, say)
        return look.ask()

    def _libraries(self):
        return list(zip(self.config.libraries, self.router.stores()))

    def _systems_named(self):
        """Design 91a: the server names systems."""
        return bool(getattr(self.router, 'systems', None))

    @staticmethod
    def _unit_sessions(config, store):
        """Design 91a: [(system, device, volume)] of the live unit sessions
        of this library (its control sessions left out)."""
        systems = getattr(config, 'systems', ()) or ()
        return [(system, device, volume) for system, device, volume in store.catalog.sessions()
                if device in config.policy.devices and (not systems or system in systems)]

    def _summary(self, config, store, primary):
        sessions = store.catalog.devices()
        mounted = store.catalog.snapshot()
        summary = {'name': config.name, 'library_id': config.library_id,
                   'drive_type': config.drive_type, 'primary': primary,
                   'standalone': getattr(config, 'standalone', False),
                   'tape_directory': str(config.tape_directory),
                   # Design 145: local or network, and the file system.
                   'storage': getattr(store, 'storage', None),
                   'units': describe_devices(config.policy.devices),
                   'unit_count': len(config.policy.devices),
                   'volumes': len(config.policy.volumes or ()),
                   'eccst_volumes': len(config.eccst_volumes),
                   'ehpct_volumes': len(config.ehpct_volumes),
                   'capacity_bytes': config.policy.capacity_bytes,
                   'capacity': media_capacities(config),            # design 95
                   'capacity_ibm': ibm_capacities(config),
                   'capacity_mode': config.policy.capacity_mode,
                   'max_block': config.policy.max_block,            # design 78
                   'require_vol1': config.policy.require_vol1,      # 74c: the form's value
                   'sessions': len([d for d in sessions if d in config.policy.devices]),
                   # D29: one mounted volume per unit, from the configured units.
                   'mount_slots': store.MOUNT_SLOTS,
                   'mounted': len(mounted),
                   # The days a volume returned to scratch stays in quarantine
                   # (None: until removed by hand).
                   'quarantine_days': config.reclaim.quarantine_days,
                   'cloud': cloud_settings(config)}                 # design 146
        summary.update(self._scratch_supply(config, store))
        disk = getattr(self.router, 'disk_space', None)
        if disk is not None:
            summary['disk'] = disk.library(config.name)        # per_drive_diskspace
        if self._systems_named():
            # Design 91a: the systems it serves (one: a partition; several:
            # a shared stand-alone library) and the unit sessions of each.
            summary['systems'] = list(config.systems)
            summary['sessions'] = len(self._unit_sessions(config, store))
        # H1 (design 60): write mounts that took the kept hash or read the image.
        mount_hash = getattr(store, 'mount_hash', None)
        if isinstance(mount_hash, dict):
            summary['mount_hash'] = dict(mount_hash)
        # S1 (design 62): syncs of a write-through by destination, and the
        # bytes written as they arrived.
        fsyn = getattr(store, 'fsyn', None)
        if isinstance(fsyn, dict):
            summary['fsyn'] = dict(fsyn)
        scratch = getattr(store, 'scratch', None)
        if scratch is not None:
            counts = {'SCRATCH': 0, 'PRIVATE': 0}
            states = scratch.known()
            for entry in states.values():
                status = entry.get('status') if isinstance(entry, dict) else None
                if status in counts:
                    counts[status] += 1
            # Design 32 (e): a configured volume nobody reported is UNKNOWN
            # (absent from the state).  Counted (28-10, point 3) so the three
            # add up to the library's volumes: LIB3490's 159 never-reported
            # scratch volumes looked like a mismatch with RMM.
            if config.policy.volumes is not None and not getattr(config, 'standalone', False):
                counts['UNKNOWN'] = sum(1 for v in config.policy.volumes if v not in states)
            reservations = getattr(scratch, 'reservations', None)
            if reservations is not None:
                counts['RESERVED'] = len(reservations())     # design 69
            summary['scratch'] = counts
        return summary

    def _scratch_supply(self, config, store):
        """A library's scratch per medium: a stand-alone one's with its
        threshold and state (per_drive_scratchsupply, the server's monitor
        when it has one: this look counts it now), an SMS one's counts only
        (its warning is OAM's)."""
        if not getattr(config, 'standalone', False):
            return {'scratch_media': scratch_media_counts(config, store), 'scratch_state': None}
        monitor = getattr(self.router, 'scratch_supply', None)
        result = (monitor.update(config, store) if monitor is not None
                  else scratchsupply.evaluate(config, store))
        return {'scratch_media': result['media'], 'scratch_state': result['state']}

    def _supply_changed(self, name):
        """D156 (27-11): after a change of this API to a stand-alone
        library's volumes or scratch (a registration, a return to scratch,
        a replacement, a release), the server's monitor looks at it at once:
        its lines, events and notices follow now, not at its next look (the
        installer's registration came before the first one).  Never the
        change's answer: a failure here is logged only."""
        monitor = getattr(self.router, 'scratch_supply', None)
        if monitor is None:
            return
        config, store = self._served(name)
        if config is None or not getattr(config, 'standalone', False):
            return
        try:
            monitor.update(config, store)
        except Exception:
            logging.exception('ETAPE scratch supply check failed')

    def _supply_status(self):
        """GET /api/v1/status's "scratch_supply": the worst state of the
        stand-alone libraries and each one's ({state: None, libraries: {}}
        without any)."""
        monitor = getattr(self.router, 'scratch_supply', None)
        states = {}
        for config, store in self._libraries():
            if not getattr(config, 'standalone', False):
                continue
            last = monitor.library(config.name) if monitor is not None else None
            if last is None:
                last = (monitor.update(config, store) if monitor is not None
                        else scratchsupply.evaluate(config, store))
            states[config.name] = last['state']
        return {'state': scratchsupply.worst(states.values()), 'libraries': states}

    def libraries(self):
        return {'libraries': [self._summary(config, store, k == 0)
                              for k, (config, store) in enumerate(self._libraries())]}

    def library(self, name):
        for k, (config, store) in enumerate(self._libraries()):
            if config.name == name:
                body = self._summary(config, store, k == 0)
                sessions = store.catalog.devices()
                body['units'] = [{'device': f'{device:04X}', 'session': device in sessions,
                                  'volume': sessions.get(device)}
                                 for device in sorted(config.policy.devices)]
                if self._systems_named():
                    # Design 91a: a unit a system (a shared library: each
                    # system's own units of the same numbers).
                    live = {(system, device): volume for system, device, volume
                            in self._unit_sessions(config, store)}
                    body['units'] = [{'device': f'{device:04X}', 'system': system,
                                      'session': (system, device) in live,
                                      'volume': live.get((system, device))}
                                     for system in config.systems
                                     for device in sorted(config.policy.devices)]
                total = len(config.policy.volumes or ())
                if config.drive_type == '3590':                 # design 63.6
                    ehpct = len(config.ehpct_volumes)
                    body['media'] = {'HPCT': total - ehpct, 'EHPCT': ehpct}
                else:
                    eccst = len(config.eccst_volumes)
                    body['media'] = {'CST': total - eccst, 'ECCST': eccst}
                return body
        raise ApiError(404, f'No library {name}')

    def devices(self):
        rows = []
        if self._systems_named():
            # Design 91a: a row a unit of a system (two systems' 0D00 are two).
            for config, store in self._libraries():
                live = {(system, device): volume for system, device, volume
                        in self._unit_sessions(config, store)}
                rows.extend({'device': f'{device:04X}', 'system': system,
                             'library': config.name, 'drive_type': config.drive_type,
                             'session': (system, device) in live,
                             'volume': live.get((system, device))}
                            for system in config.systems for device in config.policy.devices)
            return {'devices': sorted(rows, key=lambda row: (int(row['device'], 16),
                                                             row['system']))}
        for config, store in self._libraries():
            sessions = store.catalog.devices()
            rows.extend({'device': f'{device:04X}', 'library': config.name,
                         'drive_type': config.drive_type, 'session': device in sessions,
                         'volume': sessions.get(device)}
                        for device in config.policy.devices)
        return {'devices': sorted(rows, key=lambda row: int(row['device'], 16))}

    def systems(self):
        """Design 91a: GET /api/v1/systems, each z/OS system of the
        configuration: its sysplex (as configured), whether its control
        session (0600) is connected, its units with a session (of how
        many), its libraries, and its last accepted HELO (time, unit, the
        address it came from).  A server that names no systems: none."""
        router = self.router
        rows = []
        for name, system in (getattr(router, 'systems', None) or {}).items():
            libraries = [config for config, _ in router.libraries_of(name)]
            live = router.sessions_of(name)
            seen = router.seen(name)
            rows.append({
                'name': name,
                'sysplex': getattr(system, 'sysplex', None),
                # design 91.18: where its HELO may come from ([]: anywhere)
                'addresses': [str(n) for n in getattr(system, 'addresses', ()) or ()],
                'zos_connected': router.control_connected(name),
                'units': sum(len(config.policy.devices) for config in libraries),
                'sessions': len([d for d, _ in live if d != CONTROL_DEVICE]),
                'mounted': len([v for d, v in live if d != CONTROL_DEVICE and v is not None]),
                'libraries': [config.name for config in libraries],
                'shared': [config.name for config in libraries if len(config.systems) > 1],
                'last_helo': _utc(seen['time']) if seen else None,
                'last_helo_device': f"{seen['device']:04X}" if seen else None,
                'peer': seen['peer'] if seen else None})
        return {'count': len(rows), 'systems': rows}

    def status(self):
        libraries = self._libraries()
        units = sum(len(config.policy.devices) for config, _ in libraries)
        if self._systems_named():
            body = self._status(libraries, self.router.unit_count(),
                                self.router.control_count())
            # Design 91a: zos_connected (74a) is true when any system's
            # control session is; each system's, here and in /systems.
            body['zos_connected'] = any(self.router.control_connected(name)
                                        for name in self.router.systems)
            # a shared library's 0D00 of two systems are two sessions
            body['sessions'] = sum(len(store.catalog.sessions()) for _, store in libraries)
            body['systems'] = {name: {'zos_connected': self.router.control_connected(name),
                                      'sessions': len(self.router.sessions_of(name)),
                                      # design 91.18: where its HELO may come from
                                      'addresses': [str(n) for n in
                                                    getattr(system, 'addresses', ()) or ()]}
                               for name, system in self.router.systems.items()}
        else:
            body = self._status(libraries, units, 1)
        if self.ha is not None:
            body['ha'] = self.ha.status()               # design 103 (S4)
        disk = getattr(self.router, 'disk_space', None)
        if disk is not None:
            body['disk'] = disk.summary()               # per_drive_diskspace
        # Where z/OS connects (the ETP2 listener; None before it is up), the
        # commands that restart this server as installed, and the scratch
        # supply of the stand-alone libraries (per_drive_scratchsupply).
        body['listener'] = listener_of(self.etp2)
        body['restart_commands'] = list(getattr(self.config, 'restart_commands', ()) or ())
        body['scratch_supply'] = self._supply_status()
        tier = self._tier()
        body['cloud'] = None if tier is None else tier.summary()    # design 146
        return body

    def ha_live(self):
        """Design 103 (S4, HA2_DESIGN 3.1): GET /api/v1/ha, the holder's
        lease as this server keeps it; 404 on a server without "ha"."""
        if self.ha is None:
            raise ApiError(404, 'This server is not an HA node')
        return self.ha.live()

    def readiness(self):
        """B2 (operations): GET /api/v1/ready, open like /health (which
        says only that the process answers).  200 {"status": "ready"} when
        this server can serve tapes now: its ETP2 listener accepts, every
        library of the configuration is open and, with "ha", its epoch is
        HELD under a write permit that holds, with the mounts admitted (no
        drain).  Else 503 {"status": "not ready", "reasons": [...]}.  Memory
        only, no I/O; no path, address, node id nor volume in the answer."""
        reasons = []
        listener = self.etp2
        if listener is None:
            reasons.append('ETP2 LISTENER NOT STARTED')
        elif getattr(listener, 'closed', False) or not getattr(listener, 'accepting', False):
            reasons.append('ETP2 LISTENER NOT ACCEPTING')
        libraries = len(self.router.stores())
        if libraries != len(self.config.libraries):
            reasons.append('LIBRARIES NOT OPEN')
        state = None
        if self.ha is not None:
            lease = getattr(self.ha, 'lease', None)
            state = getattr(lease, 'state', None)
            if lease is None or not fence.permitted():
                reasons.append('HA: NO WRITE PERMIT')
            elif state != 'HELD':
                reasons.append(f'HA: EPOCH {state or "NOT HELD"}')
            admission = getattr(self.router, 'admission', None)
            if admission is not None and admission.closed:
                reasons.append('HA: MOUNTS HELD (A DRAIN OR A RELEASE)')
        if reasons:
            return 503, {'status': 'not ready', 'reasons': reasons}
        return 200, {'status': 'ready', 'libraries': libraries,
                     **({'ha': state} if self.ha is not None else {})}

    def _status(self, libraries, units, controls):
        return {'libraries': len(libraries),
                'units': units,
                # C4: the sessions the listener admits (every unit + control).
                'session_limit': session_bound([units], controls),
                'sessions': sum(len(store.catalog.devices()) for _, store in libraries),
                'mounted': sum(len(store.catalog.snapshot()) for _, store in libraries),
                'pending_restart': self._pending_restart(),
                # 74a: the server and z/OS (the STC's control session, design 44,
                # lives in the primary library's catalog).
                'started': _utc(self.started),
                'server_time': _utc(time.time()),
                'pid': os.getpid(),
                'protocol': PROTOCOL_VERSION,
                # Design 77.2: the product's version (VERSION), not the protocol's.
                'product': product_version(),
                'zos_connected': CONTROL_DEVICE in libraries[0][1].catalog.devices(),
                'retained': len(self._retained()),
                # Design 103: the store identity the HELO answers (CAP_STOREID).
                'store_id': (getattr(self.router, 'store_id', None) or b'').hex().upper()
                or None}

    # -- the saved configuration (74d) ----------------------------------------
    def saved_config(self):
        """74d: the configuration file as it is now, one row per library with
        what differs from the running one (pending: 'new', 'deleted' or the
        fields), so the web shows what waits for the restart.  It loads only
        with the folder of each library: "age" says how old the rows are."""
        saved = self._look('configuration', self._saved_config,
                           ('whether the saved configuration loads is', 'it'))()
        if saved.seen is None:
            raise ApiError(503, 'The saved configuration cannot be looked at now: the folder of '
                                'a library does not answer')
        refused, rows = saved.seen
        if refused is not None:
            raise ApiError(409, f'The configuration file does not load: {refused}')
        return {'pending_restart': self._pending_restart(),
                'age': saved.age, 'libraries': rows}

    def _pending_restart(self):
        """The file is not the one the server runs with.  D245: as it was last
        seen, when its folder (often the one of the tapes) does not answer."""
        now = self._look('configuration file', lambda: _digest(self.config_path),
                         ('whether the configuration file has changed is', 'it'))()
        return now.seen is not None and now.seen != self._started

    def _saved_config(self):
        """(why it does not load, None) or (None, its rows)."""
        try:
            saved = load_server_configuration(self.config_path)
        except (OSError, ValueError) as exc:
            return str(exc), None
        running = {lib.name: lib for lib in self.config.libraries}

        def row(lib, primary, now):
            body = plain(lib, primary, now)
            if getattr(lib, 'systems', ()):
                body['systems'] = list(lib.systems)                 # design 91a
            return body

        def plain(lib, primary, now):
            return {'name': lib.name, 'primary': primary, 'running': now is not None,
                    'library_id': lib.library_id, 'drive_type': lib.drive_type,
                    'standalone': getattr(lib, 'standalone', False),
                    'tape_directory': str(lib.tape_directory),
                    'units': describe_devices(lib.policy.devices),
                    'unit_count': len(lib.policy.devices),
                    'volumes': len(lib.policy.volumes or ()),
                    'capacity_bytes': lib.policy.capacity_bytes,
                    'capacity': media_capacities(lib),              # design 95
                    'capacity_ibm': ibm_capacities(lib),
                    'capacity_mode': lib.policy.capacity_mode,
                    'max_block': lib.policy.max_block,
                    'storage': getattr(lib, 'storage', None),       # as configured
                    'require_vol1': lib.policy.require_vol1,
                    # as configured: {medium: count}, or None (the defaults)
                    'scratch_threshold': (dict(lib.scratch_threshold)
                                          if getattr(lib, 'scratch_threshold', ()) else None),
                    'cloud': cloud_settings(lib)}                   # design 146

        def cloud(lib, server):
            """A library's cloud: its settings and, with them, the server's
            store, which has no row of its own (a change of a global key is
            only pending_restart): where its copies go changes too."""
            settings = getattr(lib, 'cloud', None)
            return settings and (settings, getattr(server, 'cloud', None))

        def fields(lib, now):
            return {'devices': (lib.policy.devices, now.policy.devices),
                    'volumes': (lib.policy.volumes, now.policy.volumes),
                    'media': ((lib.eccst_volumes, lib.ehpct_volumes),
                              (now.eccst_volumes, now.ehpct_volumes)),
                    'capacity_bytes': (lib.policy.capacity_bytes, now.policy.capacity_bytes),
                    'capacity': (media_capacities(lib), media_capacities(now)),
                    'capacity_mode': (lib.policy.capacity_mode, now.policy.capacity_mode),
                    'max_block': (lib.policy.max_block, now.policy.max_block),
                    'storage': (getattr(lib, 'storage', None), getattr(now, 'storage', None)),
                    'require_vol1': (lib.policy.require_vol1, now.policy.require_vol1),
                    'library_id': (lib.library_id, now.library_id),
                    'drive_type': (lib.drive_type, now.drive_type),
                    'standalone': (getattr(lib, 'standalone', False),
                                   getattr(now, 'standalone', False)),
                    'systems': (tuple(getattr(lib, 'systems', ()) or ()),
                                tuple(getattr(now, 'systems', ()) or ())),
                    'scratch_threshold': (tuple(getattr(lib, 'scratch_threshold', ()) or ()),
                                          tuple(getattr(now, 'scratch_threshold', ()) or ())),
                    'cloud': (cloud(lib, saved), cloud(now, self.config)),
                    'tape_directory': (Path(lib.tape_directory).resolve(),
                                       Path(now.tape_directory).resolve())}
        rows = []
        for k, lib in enumerate(saved.libraries):
            now = running.get(lib.name)
            body = row(lib, k == 0, now)
            body['pending'] = ['new'] if now is None else [
                name for name, (a, b) in fields(lib, now).items() if a != b]
            rows.append(body)
        names = {lib.name for lib in saved.libraries}
        for k, now in enumerate(self.config.libraries):
            if now.name not in names:
                body = row(now, k == 0, now)
                body['pending'] = ['deleted']
                rows.append(body)
        return None, rows

    def setup_files(self):
        """GET /api/v1/setup: what the installer wrote in the zos folder
        beside the configuration (setup_files)."""
        folder = self.config_path.parent / SETUP_FOLDER
        return self._look('setup', lambda: setup_files(folder),
                          ('what the installer left is', 'it'))().seen or dict(NO_SETUP)

    # -- reads for the web (74a) ---------------------------------------------
    def _retained(self):
        """{volume: (library, entry)} of every library's retained set as its
        monitor published it (P14a; refreshed every 2 s, no ledger read)."""
        out = {}
        for config, store in self._libraries():
            monitor = getattr(store, 'retained_monitor', None)
            if monitor is None:
                continue
            # Without its lock, which is held while the file is written: the
            # set is replaced whole, never changed.
            volumes = {v: dict(e) for v, e in monitor.volumes.items()}
            for volume, entry in volumes.items():
                out.setdefault(volume, (config.name, entry))
        return out

    @staticmethod
    def _ledger_state(folder, volume):
        """D131 (#405): a retained volume's ledger as the release and the
        replacement name it (per_drive_release.state_of), and what the
        operator may do: 'release' (POST .../release), 'replace' (POST
        .../replace; in a library of RMM's an order, and none for a DIRTY
        one: its flow goes by itself) or None.
        "rollback": it may go back to its last committed file (the view of
        POST .../rollback says whether and to what)."""
        if folder is None:
            return None
        try:
            state = per_drive_release.state_of(folder, volume)
        except (OSError, RecoveryRequired, ValueError) as exc:
            return {'state': 'UNREADABLE', 'error': str(exc)}
        kind = state['state']
        if kind == 'NONE':
            return None                 # no ledger: nothing to release or replace
        if kind in ('RECOVERY', 'MOUNTED', 'CLEAN') or (
                kind == 'REJECTED' and state['damage']['last'] and state['before'] is not None):
            state['action'] = 'release'
        elif kind in ('DIRTY', 'REJECTED'):
            state['action'] = 'replace'
        else:
            state['action'] = None
        state['rollback'] = per_drive_rollback.offered(folder, volume, state)
        return state

    def _retained_ledgers(self, name):
        """{volume: its ledger (_ledger_state)} of the retained volumes of a
        library, with "replacement" in one of RMM's: who replaces it."""
        config, store = self._served(name)
        out = {}
        for volume, (library, _) in self._retained().items():
            if library != name or config is None:
                continue
            ledger = out[volume] = self._ledger_state(config.tape_directory, volume)
            if not getattr(config, 'standalone', False) and 'digest' in (ledger or {}):
                try:
                    word = self._agent(config, store).replacement(volume, ledger)
                except OSError:
                    word = None                             # its journals, not read now
                ledger['replacement'] = word
        return out

    def retained(self):
        """Their ledgers are read in the folder of each library: those of one
        that does not answer are UNREADABLE, as one that gives an error."""
        mounted, holders = {}, {}
        for _, store in self._libraries():
            for volume, entry in store.catalog.snapshot().items():
                mounted[volume] = f"{entry['owner'].device:04X}"
                if self._systems_named():
                    holder = store.catalog.holder(volume)
                    holders[volume] = holder[0] if holder else None
        alone = {config.name: bool(getattr(config, 'standalone', False))
                 for config, _ in self._libraries()}
        found = sorted(self._retained().items())
        asked = {name: self._look(('retained', name), partial(self._retained_ledgers, name),
                                  (f'the retained ledgers of library {name} are', 'them'))
                 for name in dict.fromkeys(name for _, (name, _) in found)}
        ledgers = {name: answer() for name, answer in asked.items()}
        rows = []
        for volume, (name, entry) in found:
            if not ledgers[name].now:
                ledger = {'state': 'UNREADABLE',
                          'error': f'the folder of library {name} does not answer'}
            elif volume in ledgers[name].seen:
                ledger = ledgers[name].seen[volume]
            else:
                continue                        # released since
            rows.append({'volume': volume, 'library': name, 'source': entry.get('source'),
                         'reason': entry.get('reason'), 'since': entry_utc(entry),
                         'device': mounted.get(volume), 'standalone': alone.get(name, False),
                         'ledger': ledger,
                         # as a code the web translates ("reason" stays the text)
                         'reason_code': reason_code(entry.get('source'), ledger)})
        if self._systems_named():
            for row in rows:
                row['system'] = holders.get(row['volume'])      # design 91a
        return {'count': len(rows), 'volumes': rows}

    @staticmethod
    def _media(config):
        """The cartridge of a volume of this library (design 52.8b, 63.6)."""
        if config.drive_type == '3590':
            ehpct = config.ehpct_volumes
            return lambda volume: 'EHPCT' if volume in ehpct else 'HPCT'
        eccst = config.eccst_volumes
        return lambda volume: 'ECCST' if volume in eccst else 'CST'

    def library_volumes(self, name, query):
        """Every volume of any library (a stand-alone one: its own view, 69),
        filtered and paged: state, a VOLSER prefix, offset, limit."""
        state = (query.get('state') or [''])[0].upper()
        prefix = (query.get('prefix') or [''])[0].upper()
        if state and state not in STATES:
            raise ApiError(400, f'state is one of {", ".join(STATES)}')
        if prefix and not re.fullmatch(r'[A-Z0-9]{1,6}', prefix):
            raise ApiError(400, 'prefix is 1 to 6 of A-Z 0-9')
        offset, limit = _number(query, 'offset', 0), _number(query, 'limit', None)
        if limit is not None and not 1 <= limit <= MAX_PAGE:
            raise ApiError(400, f'limit is 1 to {MAX_PAGE}')
        for config, store in self._libraries():
            if config.name == name:
                break
        else:
            raise ApiError(404, f'No library {name}')
        media = self._media(config)
        retained = {v: entry for v, (lib, entry) in self._retained().items() if lib == name}
        if getattr(config, 'standalone', False):
            body = self.standalone_volumes(name, set(retained))
            rows = body['volumes']
            for row in rows:
                row['media'] = media(row['volume'])
                if row['volume'] in retained:
                    row['reason'] = retained[row['volume']].get('reason')
                # 74c: a retained volume is RETAINED here too, as in a
                # library-mode library (its status keeps what the catalog
                # says), so that state=RETAINED and the counts find it.
                if row['retained'] and row['state'] in ('SCRATCH', 'PRIVATE', 'UNKNOWN'):
                    row['state'] = 'RETAINED'
            counts = {}
            for row in rows:
                counts[row['state']] = counts.get(row['state'], 0) + 1
            body['counts'] = counts
        else:
            scratch = getattr(store, 'scratch', None)
            states = scratch.known() if scratch is not None else {}
            mounted = store.catalog.snapshot()
            rows = []
            for volume in sorted(config.policy.volumes or ()):
                entry = states.get(volume)
                status = entry.get('status') if isinstance(entry, dict) else None
                row = {'volume': volume, 'status': status or 'UNKNOWN', 'media': media(volume),
                       'device': None, 'retained': volume in retained}
                row['state'] = row['status']
                if isinstance(entry, dict):
                    row.update(since=entry_utc(entry), source=entry.get('source'))
                if volume in mounted:
                    row.update(state='RETAINED' if mounted[volume]['recovery_required']
                               else 'MOUNTED',
                               device=f'{mounted[volume]["owner"].device:04X}',
                               mode=mounted[volume]['mode'])
                    if self._systems_named():
                        holder = store.catalog.holder(volume)           # design 91a
                        row['system'] = holder[0] if holder else None
                elif row['retained']:
                    row['state'] = 'RETAINED'
                if row['retained']:
                    row['reason'] = retained[volume].get('reason')
                rows.append(row)
            counts = {}
            for row in rows:
                counts[row['state']] = counts.get(row['state'], 0) + 1
            body = {'library': name, 'standalone': False, 'counts': counts, 'ledgers_age': None}
        chosen = [row for row in rows if (not state or row['state'] == state)
                  and row['volume'].startswith(prefix)]
        body['total'] = len(chosen)
        body['offset'] = offset
        body['limit'] = limit
        body['volumes'] = chosen[offset:offset + limit] if limit is not None else chosen[offset:]
        self._add_place(config, body)
        return body

    # -- the cloud (design 146) ------------------------------------------------
    def _tier(self):
        """The cloud's tier (per_drive_tier.CloudTier), or None: a server
        with nothing of the cloud."""
        return getattr(self.router, 'cloud', None)

    def cloud(self):
        """GET /api/v1/cloud (design 146.14)."""
        tier = self._tier()
        return no_cloud() if tier is None else tier.view()

    def _add_place(self, config, body):
        """Design 146.14: "place" and "copied_at" of these volumes, both None
        in a library with nothing of the cloud and for a volume that is not
        known yet, and "places_age".  All of it is what the tier last saw: no
        file is read here."""
        tier, places, age = self._tier(), None, None
        if tier is not None:
            places = tier.places(config.name)
            if places is not None:
                age = tier.places_age(config.name)
        for row in body['volumes']:
            row['place'], row['copied_at'] = (places or {}).get(row['volume'], (None, None))
        body['places_age'] = age

    def _cloud_order(self, resource, body, operator):
        """Design 146.14: a volume's copy, recall or eviction (202: the tier
        does it by itself), or every copy stopped or on again.  409 with the
        tier's reason when it cannot be."""
        if body:
            raise ApiError(400, 'An order of the cloud takes no fields: its body is {}')
        # An order is only in the tier's memory: no write of its own would
        # meet the permit of a server that is no longer the holder.
        fence.check()
        volume = None
        if resource[0] == 'libraries':
            _, name, _, volume, order = resource
            self._rollback_target(name, volume)             # 404 for what does not exist
        tier = self._tier()
        if tier is None or getattr(self.config, 'cloud', None) is None:
            raise ApiError(409, 'This server has no cloud configured: "cloud", in its '
                                'configuration file')
        who = operator or '-'
        try:
            if volume is not None:
                return 202, tier.order(name, volume, order, who)
            return 200, tier.pause(who) if resource[1] == 'pause' else tier.resume(who)
        except OrderRefused as exc:
            raise ApiError(409, str(exc)) from exc
        except fence.Fenced:
            raise
        except (RecoveryRequired, OSError) as exc:
            raise ApiError(500, f'The order failed ({exc}): GET /api/v1/cloud says what stands'
                           ) from exc

    def audit(self, query):
        """The audit journal (design 42) newest first, read from the end of
        its newest file: at most `limit` records that match, never more than
        AUDIT_SCAN lines read (truncated then).  since: an ISO UTC time, the
        records the server received from then on."""
        limit = _number(query, 'limit', AUDIT_DEFAULT)
        if not 1 <= limit <= MAX_PAGE:
            raise ApiError(400, f'limit is 1 to {MAX_PAGE}')
        since = (query.get('since') or [''])[0]
        if since and not re.fullmatch(r'\d{4}-\d\d-\d\d(T[\d:.]*Z?)?', since):
            raise ApiError(400, 'since is an ISO time, e.g. 2026-10-29T10:00:00Z')
        want = {key: (query.get(key) or [''])[0].upper() for key in ('device', 'volume', 'job',
                                                                      'event', 'system')}
        return self._in_first(self._audits, lambda: self._audit(limit, since, want))

    def _in_first(self, orders, work):
        """D245: work() in the folder of the first library; 503 when it does
        not answer."""
        try:
            return orders.run(work)
        except NotNow as exc:
            raise ApiError(503, 'The folder of the first library, where this is, does not answer '
                                'now: try later') from exc
        except OSError as exc:
            raise ApiError(503, f'The folder of the first library, where this is, cannot be read '
                                f'now: {exc}') from exc

    def _audit(self, limit, since, want):
        folder = state_dir(self.config.primary.tape_directory) / 'audit'
        records, scanned, truncated = [], 0, False
        for line in _lines_from_the_end(audit_files(folder)):
            if scanned >= AUDIT_SCAN:
                truncated = True
                break
            scanned += 1
            try:
                record = audit_parse(line + b'\n')[0]
            except ValueError:
                continue                          # a torn or damaged line
            if since and (record.get('received') or '') < since:
                break                             # the journal is in order
            if record.get('volume') is not None and volume_or_none(record['volume']) is None:
                # D57: a line written before the fix keeps what the exit sent
                # (the journal is chained, never rewritten); shown as none.
                record = dict(record, volume=None, volume_raw=record['volume'])
            if any(value and str(record.get(key) or '').upper() != value
                   for key, value in want.items()):
                continue
            records.append(record)
            if len(records) >= limit:
                break
        return {'count': len(records), 'scanned': scanned, 'truncated': truncated,
                'records': records}

    # -- changes (53c) -------------------------------------------------------
    def _size_evidence(self):
        """S5: volumes added while running grow the evidence cache with them
        (the server sized it by the configured volumes at its start)."""
        per_drive_durability.size_evidence_cache(
            sum(len(lib.policy.volumes or ()) for lib in self.config.libraries))

    def _change(self, update, before_replace=None, live=None):
        """Read the configuration as it is now, apply `update` to it and
        save it if it loads; ValueError is a 400.
        Design 69, live (optional): once saved, it makes the same change in
        the running server; when it returns, a file that was the running one
        stays the running one (no pending_restart for it).  If it fails the
        file is ahead of the server: pending_restart."""
        with self._write_lock:
            before = _digest(self.config_path)
            data = _read(self.config_path)
            result = update(data)
            try:
                save_server_configuration(self.config_path, data, before_replace)
            except ValueError as exc:
                raise ApiError(400, str(exc)) from exc
            finally:
                self._config_written()
            if live is not None:
                live()
                if before == self._started:
                    self._started = _digest(self.config_path)
            return result

    def _config_written(self):
        """Review of S4 (design 103), F2: with "ha" the holder's lease
        record carries the sha256 of the file as this server last wrote it
        (Holder.config_saved; a file left as it was is no change), so a
        node started after this change is not refused."""
        saved = getattr(self.ha, 'config_saved', None)
        if saved is not None:
            try:
                saved()
            except Exception:                   # never the change's answer
                logging.exception('ETAPE HA: the configuration sha256 not given to the lease')

    @staticmethod
    def _storage_settles(name):
        """A before_replace of _change: the library's folder is on what its
        "storage" says, asked as the start asks it.  One that it would refuse
        would keep the whole server from starting, perhaps weeks later."""
        def check(config):
            library = config.library_named(name)
            per_drive_storage.settle(name, library.tape_directory, library.storage)
        return check

    @staticmethod
    def _find(data, name):
        for index, entry in enumerate(data['libraries']):
            if entry.get('name') == name:
                return index, entry
        raise ApiError(404, f'No library {name}')

    def create_library(self, body):
        # Design 95: the capacity is IBM's for each medium unless the body
        # gives a custom one (capacity, or capacity_bytes for the base one).
        missing = {'name', 'tape_directory', 'devices'} - set(body)
        named = self._systems_named()               # design 91a
        if missing or not set(body) <= CREATE_KEYS | ({SYSTEMS_KEY} if named else set()):
            raise ApiError(400, f'A library needs name, tape_directory and devices '
                                f'(and optionally library_id, drive_type, capacity, capacity_bytes, '
                                f'capacity_mode, require_vol1, scratch_threshold, '
                                f'standalone, max_block, storage' + (', systems)' if named else ')'))
        entry = {k: body[k] for k in ('name', 'library_id', 'drive_type', 'tape_directory', 'devices',
                                      'standalone', 'max_block', 'systems', 'capacity_bytes',
                                      'capacity', 'scratch_threshold', 'storage') if k in body}
        if named and SYSTEMS_KEY not in body:
            # Design 91a: every library names its systems; a server of one
            # system gives it that one.
            names = list(self.router.systems)
            if len(names) != 1:
                raise ApiError(400, f'Library {body["name"]}: this server names several systems: '
                                    'give "systems" (one for a library with RMM, one or more '
                                    'for a stand-alone library)')
            entry['systems'] = names
        entry.update(volumes=[],
                     capacity_mode=body.get('capacity_mode', 'device'),
                     require_vol1=body.get('require_vol1', True))
        folder = body['tape_directory']
        if not isinstance(folder, str) or not folder.strip():
            raise ApiError(400, 'Invalid tape_directory')
        folder = Path(folder)
        if not folder.is_absolute():
            folder = self.config_path.parent / folder
        created = not folder.exists()
        if created:
            fence.make_dir(folder, parents=True)
        try:
            self._change(lambda data: data['libraries'].append(entry),
                         self._storage_settles(body['name']))
        except ApiError:
            if created:
                try:
                    fence.remove_dir(folder)     # only the empty folder this call made
                except OSError:
                    pass
            raise
        return 201, {'library': entry['name'], 'tape_directory': str(folder.resolve()),
                     'restart_required': True}

    # -- a stand-alone library (design 69) -------------------------------------
    def _served(self, name):
        """(config, store) of the running library `name`, or (None, None)."""
        return next(((config, store) for config, store in self._libraries()
                     if config.name == name), (None, None))

    def _pending_standalone(self, name):
        """The file names `name` as a stand-alone library."""
        try:
            data = _read(self.config_path)
            return any(e.get('name') == name and e.get('standalone') is True
                       for e in data['libraries'])
        except Exception:
            return False

    def verify_volume(self, name, volume):
        """Design 100: read the volume's image now and compare it with its
        ledger's committed evidence (the image scrub of one volume, on the
        operator's request).  result 'ok', 'mismatch' (journalled, its cached
        evidence dropped: the next mount refuses it) or 'skipped' (mounted,
        not CLEAN, no ledger, changed while read).  Nothing is changed."""
        config, store = self._served(name)
        if config is None:
            raise ApiError(404, f'No library {name}')
        if not LibraryPolicy.valid_volume(volume):
            raise ApiError(400, 'A VOLSER is six of A-Z 0-9')
        if volume not in (store.policy.volumes or ()):
            raise ApiError(404, f'No volume {volume} in library {name}')
        try:
            if reading.absent(ledger_path(config.tape_directory, volume)):
                return {'volume': volume, 'result': 'skipped', 'bytes': 0,
                        'detail': 'never mounted: no ledger'}
        except OSError as exc:
            return {'volume': volume, 'result': 'skipped', 'bytes': 0, 'detail': f'ledger: {exc}'}
        scrub = LibraryScrub(config.tape_directory, store.catalog, store.policy.volumes,
                             buffered=store.buffered)
        result, read, detail = scrub.scrub(volume)
        return {'volume': volume, 'result': result, 'bytes': read, 'detail': detail}

    def _standalone(self, name):
        """(config, store) of a stand-alone library this server serves."""
        config, store = self._served(name)
        if config is None:
            if self._pending_standalone(name):
                raise ApiError(409, f'Library {name} is stand-alone but not served yet: '
                                    'restart the server, then register its volumes')
            raise ApiError(404, f'No library {name}')
        if not getattr(config, 'standalone', False) or getattr(store, 'standalone', None) is None:
            raise ApiError(409, f'Library {name} is not stand-alone: its volumes and scratch '
                                'are RMM\'s')
        return config, store

    @staticmethod
    def _requested(body, drive_type):
        """The VOLSERs (in order) and the cartridge of a stand-alone
        registration, and the inventory entries to keep in the file."""
        keys = set(body) - {'media'}
        if keys not in ({'volumes'}, {'first', 'count'}, {'first', 'last'}):
            raise ApiError(400, 'Volumes are {"volumes": [VOLSER, ...]}, {"first", "count"} or '
                                '{"first", "last"} (and optionally media)')
        kinds = ('HPCT', 'EHPCT') if drive_type == '3590' else ('CST', 'ECCST')
        media = body.get('media', kinds[0])
        if media not in kinds:
            raise ApiError(400, f'media is {kinds[0]} or {kinds[1]} on {drive_type} drives')
        if keys == {'volumes'}:
            volumes = body['volumes']
            if (not isinstance(volumes, list) or not volumes
                    or any(not LibraryPolicy.valid_volume(v) for v in volumes)):
                raise ApiError(400, 'volumes is a list of VOLSERs (six of A-Z 0-9)')
            spans = list(volumes)
        else:
            first = body['first']
            if not LibraryPolicy.valid_volume(first):
                raise ApiError(400, 'first is a VOLSER (six of A-Z 0-9)')
            if 'count' in body:
                count = body['count']
                if type(count) is not int or not 1 <= count <= standalone.MAX_ADD:
                    raise ApiError(400, f'count is 1 to {standalone.MAX_ADD}')
                digits = re.search(r'[0-9]*$', first).group()
                if count > 1 and (not digits or int(digits) + count > 10 ** len(digits)):
                    raise ApiError(400, f'{first} has no numeric suffix for {count} volumes')
                head = first[:len(first) - len(digits)]
                volumes = [first] if count == 1 else [
                    f'{head}{n:0{len(digits)}d}' for n in range(int(digits), int(digits) + count)]
            else:
                last = body['last']
                if not isinstance(last, str):
                    raise ApiError(400, 'last is a VOLSER')
                try:
                    volumes = expand_volumes([first if first == last else f'{first}-{last}'])
                except ValueError as exc:
                    raise ApiError(400, str(exc)) from exc
            span = volumes[0] if len(volumes) == 1 else f'{volumes[0]}-{volumes[-1]}'
            try:
                spans = [span] if expand_volumes([span]) == volumes else list(volumes)
            except ValueError:
                spans = list(volumes)
        if len(volumes) > standalone.MAX_ADD:
            raise ApiError(400, f'At most {standalone.MAX_ADD} volumes a call')
        if len(set(volumes)) != len(volumes):
            raise ApiError(400, 'A volume is named twice')
        return volumes, media, spans

    def add_standalone_volumes(self, name, body):
        """Register new volumes of a stand-alone library at once: their
        images (a fresh scratch template each, never over a file), the
        inventory in the file, the running library and SCRATCH in its
        catalog (source ADMIN)."""
        config, store = self._standalone(name)
        volumes, media, spans = self._requested(body, config.drive_type)
        folder = config.tape_directory
        with self._write_lock:
            taken = set()
            for lib in self.config.libraries:
                taken |= set(lib.policy.volumes or ())
            try:
                for entry in _read(self.config_path)['libraries']:
                    taken |= set(expand_volumes(entry.get('volumes') or [], allow_empty=True))
            except ValueError as exc:
                raise ApiError(409, f'The configuration file does not load: {exc}') from exc
            clash = [v for v in volumes if v in taken]
            if clash:
                raise ApiError(409, f'Volume {clash[0]} is already configured'
                                    f'{f" (and {len(clash) - 1} more)" if len(clash) > 1 else ""}')
            try:
                busy = [v for v in volumes if standalone.occupied(folder, v)]
            except OSError as exc:
                raise ApiError(503, f'{folder} does not answer, nothing was registered: {exc}') from exc
            if busy:
                raise ApiError(409, f'Volume {busy[0]} already has an image or a ledger in '
                                    f'{folder}, or a copy in the cloud: never overwritten')
            created, progress = [], {'saved': False}

            def update(data):
                _, entry = self._find(data, name)
                entry['volumes'] = list(entry['volumes']) + spans
                if media in ('ECCST', 'EHPCT'):
                    entry.setdefault('media', {}).setdefault(media, []).extend(spans)

            def images(_):
                created.extend(standalone.create_images(folder, volumes))

            def live():
                progress['saved'] = True
                standalone.root_ledgers(folder, volumes)
                policy = store.add_volumes(volumes, media if media in ('ECCST', 'EHPCT') else None)
                running = dataclasses.replace(config, policy=policy,
                                              eccst_volumes=policy.eccst_volumes,
                                              ehpct_volumes=policy.ehpct_volumes)
                self.router.replace_config(store, running)
                self.config = dataclasses.replace(self.config, libraries=tuple(
                    running if lib is config else lib for lib in self.config.libraries))
                self._size_evidence()
                try:
                    store.standalone.register(volumes)
                except OSError as exc:
                    raise ApiError(500, f'{len(volumes)} volumes configured with their images, '
                                        f'but not marked SCRATCH: {exc}; return them to '
                                        'scratch one by one') from exc
                standalone.journal(folder, {'event': 'registered', 'volumes': spans,
                                            'count': len(volumes), 'media': media})
            try:
                self._change(update, images, live)
            except BaseException:
                if not progress['saved']:
                    for volume in created:
                        try:
                            fence.remove(folder / f'{volume}.aws')
                        except OSError:
                            logging.error('ETAPE image %s of a refused registration not removed',
                                          volume)
                raise
        logging.warning('ETAPE stand-alone library %s: %d volumes registered (%s), SCRATCH',
                        name, len(volumes), ' '.join(spans[:4]) + (' ...' if len(spans) > 4 else ''))
        self._supply_changed(name)                          # D156
        return 201, {'library': name, 'volumes': len(volumes), 'first': volumes[0],
                     'last': volumes[-1], 'media': media, 'created': len(created),
                     'scratch': len(volumes), 'restart_required': False}

    def _ledgers(self, name):
        """{volume: None, or of a retained one its "dirty" and its "ledger"}
        of a stand-alone library: every ledger of its folder read."""
        config, store = self._standalone(name)
        folder, out = config.tape_directory, {}
        for volume in store.policy.volumes or ():
            try:
                kept = bool(store.retains(volume))
            except Exception:
                kept = True
            # dirty: a write cut short, the state the operator's replace names.
            # ledger: D131 (#405): and any retained state (RECOVERY, a rejected
            # ledger), as the release and the replacement name it.
            out[volume] = {'dirty': standalone.dirty_digest(folder, volume),
                           'ledger': self._ledger_state(folder, volume)} if kept else None
        return out

    def standalone_volumes(self, name, retained=()):
        """Which volumes are retained, and by what ledger, is read in the
        folder; "ledgers_age": the seconds since (null: never, and then it is
        what the memory has: `retained`).  A volume in the catalog is what the
        catalog says now."""
        config, store = self._standalone(name)
        read = self._look(('ledgers', name), partial(self._ledgers, name),
                          (f'the ledgers of library {name} are', 'them'))()
        ledgers = read.seen or {}
        entries, reserved, _ = store.standalone.view()
        mounted = store.catalog.snapshot()
        rows, counts = [], {}
        for volume in sorted(store.policy.volumes or ()):
            entry = entries.get(volume)
            row = {'volume': volume, 'status': entry['status'] if entry else 'UNKNOWN',
                   'device': None}
            row['state'] = row['status']
            if entry:
                row.update(since=entry_utc(entry), source=entry.get('source'))
            if volume in mounted:
                # A write cut short keeps the entry, retained (no session).
                row.update(state='RETAINED' if mounted[volume]['recovery_required'] else 'MOUNTED',
                           device=f'{mounted[volume]["owner"].device:04X}',
                           mode=mounted[volume]['mode'])
                if self._systems_named():
                    holder = store.catalog.holder(volume)               # design 91a
                    row['system'] = holder[0] if holder else None
            elif volume in reserved:
                unit = reserved[volume]
                if isinstance(unit, tuple):                     # design 91a
                    row.update(state='RESERVED', device=f'{unit[1]:04X}', system=unit[0])
                else:
                    row.update(state='RESERVED', device=f'{unit:04X}')
            if volume in mounted:
                row['retained'] = mounted[volume]['recovery_required']
            elif volume in ledgers:
                row['retained'] = ledgers[volume] is not None
            else:
                row['retained'] = volume in retained
            if row['retained']:
                row.update(ledgers.get(volume) or {'dirty': None, 'ledger': None})
            counts[row['state']] = counts.get(row['state'], 0) + 1
            rows.append(row)
        return {'library': name, 'standalone': True, 'counts': counts, 'volumes': rows,
                'ledgers_age': read.age}

    def scratch_standalone_volume(self, name, volume):
        """Return a PRIVATE (or UNKNOWN) stand-alone volume to scratch:
        refused while mounted, reserved, held or retained (not CLEAN).  Its
        image and ledger go to quarantine (never deleted), a fresh template
        with a CLEAN ledger takes their place, SCRATCH (source ADMIN)."""
        config, store = self._standalone(name)
        if not LibraryPolicy.valid_volume(volume):
            raise ApiError(400, 'A VOLSER is six of A-Z 0-9')
        catalog = store.standalone
        with self._write_lock:
            if volume not in (store.policy.volumes or ()):
                raise ApiError(404, f'No volume {volume} in library {name}')
            with store.catalog.maintenance(volume) as held:
                if not held or store.buffered(volume):
                    raise ApiError(409, f'Volume {volume} is mounted or busy')
                entries, reserved, _ = catalog.view()
                if entries.get(volume, {}).get('status') == 'SCRATCH':
                    raise ApiError(409, f'Volume {volume} is already SCRATCH')
                if volume in reserved:
                    raise ApiError(409, f'Volume {volume} is reserved for unit '
                                        f'{standalone.unit_label(reserved[volume])}')
                try:
                    retained = store.retains(volume)
                except Exception:
                    retained = True
                if retained:
                    raise ApiError(409, f'Volume {volume} is retained by the server (not CLEAN): '
                                        'it is not returned to scratch')
                try:
                    record = standalone.return_to_scratch(config.tape_directory, volume)
                except FileExistsError as exc:
                    raise ApiError(409, f'Volume {volume} was returned a moment ago: try again '
                                        'in a second') from exc
                except RecoveryRequired as exc:
                    raise ApiError(409, f'Volume {volume}: {exc}') from exc
                except fence.Fenced:
                    raise
                except OSError as exc:
                    raise ApiError(409, standalone.not_returned(config.tape_directory, volume,
                                                                exc)) from exc
                try:
                    catalog.returned(volume)
                except OSError as exc:
                    raise ApiError(500, f'Volume {volume} has a fresh image (old one in '
                                        f'{record["quarantine"]}) but is not marked SCRATCH: '
                                        f'{exc}') from exc
        logging.warning('ETAPE stand-alone volume %s returned to scratch (quarantine %s)',
                        volume, record['quarantine'])
        self._supply_changed(name)                          # D156
        return 200, {'library': name, 'volume': volume, 'status': 'SCRATCH',
                     'quarantine': record['quarantine'], 'restart_required': False}

    def replace_standalone_volume(self, name, volume, body):
        """A stand-alone volume the server retains after a write cut short
        (DIRTY) is replaced by the operator, who names that exact state
        (body {"digest": the ledger digest `list` shows as "dirty"}): no
        tape manager can approve it (P14b, 32e-3 for RMM's volumes).  The
        old image and ledger go to quarantine (never deleted), a fresh
        template with a CLEAN ledger takes their place, SCRATCH (source
        ADMIN).  Refused while its session lives or it is held."""
        config, store = self._standalone(name)
        if not LibraryPolicy.valid_volume(volume):
            raise ApiError(400, 'A VOLSER is six of A-Z 0-9')
        if set(body) != {'digest'} or not isinstance(body['digest'], str) \
                or not re.fullmatch(r'[0-9a-f]{64}', body['digest']):
            raise ApiError(400, 'The body is {"digest": the retained ledger digest, 64 hex}')
        with self._write_lock:
            if volume not in (store.policy.volumes or ()):
                raise ApiError(404, f'No volume {volume} in library {name}')
            if store.buffered(volume) or not store.catalog.hold_retained(volume):
                raise ApiError(409, f'Volume {volume} is mounted, held or its session still '
                                    'lives')
            record = None
            try:
                # D131 (#405): a DIRTY, a RECOVERY or a rejected ledger.
                if per_drive_release.retained_digest(config.tape_directory,
                                                     volume) != body['digest']:
                    kind = ('DIRTY' if standalone.dirty_digest(config.tape_directory, volume)
                            else 'retained')
                    raise ApiError(409, f'Volume {volume} is not in that {kind} state (list it '
                                        'again)')
                try:
                    record = standalone.replace_dirty(config.tape_directory, volume,
                                                      body['digest'])
                except (RecoveryRequired, OSError, ValueError) as exc:
                    # The order stands if its approval is in the journal.
                    stands = (approvals(config.tape_directory).get(volume, {}).get('digest')
                              == body['digest'])
                    raise ApiError(409, f'Volume {volume} not replaced'
                                        + (f' yet: {exc} (the server tries it again every minute)'
                                           if stands else f': {exc}')) from exc
                if record is None:
                    raise ApiError(409, f'Volume {volume} is no longer that retained state')
                self._end_rollback(config, volume)
                # D200: still held, as the return to scratch does it: a job's
                # first write, after the hold, makes it PRIVATE and stays.
                unmarked = None
                try:
                    store.standalone.returned(volume)
                except OSError as exc:
                    unmarked = exc
            finally:
                store.catalog.end_retained(volume, record is not None)
            monitor = getattr(store, 'retained_monitor', None)
            if monitor is not None:
                monitor.forget(volume)
            if unmarked is not None:
                raise ApiError(500, f'Volume {volume} was replaced (old one in '
                                    f'{record["quarantine"]}) but is not marked SCRATCH: '
                                    f'{unmarked}') from unmarked
        logging.warning('ETAPE stand-alone DIRTY volume %s replaced by the operator '
                        '(quarantine %s)', volume, record['quarantine'])
        self._supply_changed(name)                          # D156
        return 200, {'library': name, 'volume': volume, 'status': 'SCRATCH',
                     'quarantine': record['quarantine'], 'restart_required': False}

    @staticmethod
    def _agent(config, store):
        """The library's RMM agent; a disabled one where none is served (it
        reads the journals, and cancels an order left open)."""
        return getattr(store, 'rmm', None) or RmmAgent(config.tape_directory)

    def _rmm_listed(self, config, store, volume):
        """RMM's last listing of it, for per_drive_release.rmm_left: None in
        a stand-alone library, which has no RMM."""
        return (None if getattr(config, 'standalone', False)
                else self._agent(config, store).listed(volume))

    def replace_volume(self, name, volume, body, operator=None):
        """POST /api/v1/libraries/{name}/volumes/{volume}/replace: done here
        in a stand-alone library; ordered, or its order cancelled, in one of
        RMM's (RmmAgent.order).  409 and nothing written while the volume's
        session lives or it is held, or for any refusal of the agent."""
        config, _ = self._served(name)
        if config is None or getattr(config, 'standalone', False):
            return self.replace_standalone_volume(name, volume, body)
        config, store = self._rollback_target(name, volume)
        if (not {'digest'} <= set(body) <= {'digest', 'cancel'}
                or not isinstance(body['digest'], str)
                or not re.fullmatch(r'[0-9a-f]{64}', body['digest'])
                or body.get('cancel', True) is not True):
            raise ApiError(400, 'The body is {"digest": the retained ledger digest, 64 hex} and, to '
                                'take the order back, "cancel": true')
        if not operator:
            raise ApiError(400, 'The operator that orders it is needed (X-ETAPE-Operator)')
        agent = self._agent(config, store)
        with self._write_lock:
            if store.buffered(volume) or not store.catalog.hold_retained(volume):
                raise ApiError(409, f'Volume {volume} is mounted, held or its session still '
                                    'lives')
            try:
                if 'cancel' in body:
                    left = agent.cancel(volume, body['digest'], operator)
                    return 200, {'library': name, 'volume': volume, 'cancelled': True,
                                 'agent': agent.enabled, **left}
                order = agent.order(volume, body['digest'], operator)
                return 202, {'library': name, 'volume': volume, 'ordered': True,
                             'already': order['already'], 'operator': order['operator'],
                             'since': order['t']}
            except per_drive_release.ReleaseRefused as exc:
                raise ApiError(exc.status, exc.message) from exc
            except fence.Fenced:
                raise
            except (RecoveryRequired, OSError, ValueError) as exc:
                raise ApiError(409, f'Volume {volume}: the order could not be written ({exc}): '
                                    'read it again') from exc
            finally:
                store.catalog.end_retained(volume, False)

    @staticmethod
    def _end_rollback(config, volume):
        """After a release or a replacement, the volume still held (a mount
        would change its ledger): an order back to its last committed file
        that missed only its record is done; any other is over."""
        try:
            per_drive_rollback.close_open(config.tape_directory, {volume})
        except fence.Fenced:
            raise
        except OSError as exc:
            logging.warning('ETAPE rollback of %s left open: %s', volume, exc)

    @classmethod
    def _keep(cls, store, volume):
        """D200: files that a release brought back, which the operator
        accepted: the volume is not SCRATCH any more, or the next reclaim
        would take them."""
        if cls._is_scratch(store, volume):
            try:
                store.scratch.claimed(volume)
            except OSError as exc:
                logging.error('ETAPE scratch state of %s not saved at its release: %s', volume, exc)

    @staticmethod
    def _is_scratch(store, volume):
        """The library has the volume as scratch now: RMM (or the operator
        of a stand-alone one) gave it back."""
        state = getattr(store, 'scratch', None)
        return state is not None and state.snapshot().get(volume, {}).get('status') == 'SCRATCH'

    def _rollback_target(self, name, volume):
        config, store = self._served(name)
        if config is None:
            raise ApiError(404, f'No library {name}')
        if not LibraryPolicy.valid_volume(volume):
            raise ApiError(400, 'A VOLSER is six of A-Z 0-9')
        if volume not in (store.policy.volumes or ()):
            raise ApiError(404, f'No volume {volume} in library {name}')
        return config, store

    def view_rollback(self, name, volume):
        """GET /api/v1/libraries/{name}/volumes/{volume}/rollback (the
        module's doc).  It holds nothing: a mount of the volume does not
        wait for it.  One at a time, and given up as soon as something
        holds the volume (Windows cannot replace an open image) or the
        server stops."""
        config, store = self._rollback_target(name, volume)
        catalog = store.catalog

        def taken():
            return (self._closing or catalog.held(volume) or store.buffered(volume)
                    or catalog.holder(volume) is not None)
        with self._view_lock:
            if self._viewing is not None:
                raise ApiError(409, f'The image of {self._viewing[1]} is being read for another '
                                    'view: ask again when it ends')
            self._viewing = (name, volume)
        try:
            if taken():
                raise ApiError(409, f'Volume {volume} is mounted, held or its session still '
                                    'lives')
            view = per_drive_rollback.preview(
                config.tape_directory, volume, abort=taken,
                scratch=self._is_scratch(store, volume),
                listed=lambda: self._rmm_listed(config, store, volume))
        except per_drive_release.ReleaseRefused as exc:
            raise ApiError(exc.status, replaced_there(exc.message, config)) from exc
        except EvidenceAborted as exc:
            raise ApiError(409, f'Volume {volume} was taken while it was read: ask again') from exc
        except (RecoveryRequired, OSError, ValueError) as exc:
            raise ApiError(409, f'Volume {volume} could not be read: {exc}') from exc
        finally:
            with self._view_lock:
                self._viewing = None
                self._view_lock.notify_all()
        return dict(view, library=name, standalone=bool(getattr(config, 'standalone', False)))

    def rollback_volume(self, name, volume, body, operator):
        """POST /api/v1/libraries/{name}/volumes/{volume}/rollback: a volume
        whose write was cut, back to its last committed file
        (per_drive_rollback), of any library, once its job has ended.  409
        and nothing changed while its session lives or it is held, or for
        any of the module's refusals; 500 when it is back and only its
        record is missing (it stays retained: the same order ends it)."""
        config, store = self._rollback_target(name, volume)
        if (not {'digest', 'writer_ended'} <= set(body)
                <= {'digest', 'writer_ended', 'overwritten_returns'}
                or not isinstance(body['digest'], str)
                or not re.fullmatch(r'[0-9a-f]{64}', body['digest'])
                or body['writer_ended'] is not True
                or type(body.get('overwritten_returns', 2)) is not int):
            raise ApiError(400, 'The body is {"digest": the retained ledger digest, 64 hex, '
                                '"writer_ended": true, once the job that wrote has ended} and, when '
                                'files it was writing over would come back, "overwritten_returns": '
                                'the first of them')
        if not operator:
            raise ApiError(400, 'The operator that asks for it is needed (X-ETAPE-Operator)')
        with self._write_lock:
            if store.buffered(volume) or not store.catalog.hold_retained(volume):
                raise ApiError(409, f'Volume {volume} is mounted, held or its session still '
                                    'lives')
            record = None
            try:
                with self._view_lock:           # a view of it lets its image go (taken())
                    if not self._view_lock.wait_for(lambda: self._viewing != (name, volume),
                                                    timeout=30):
                        raise ApiError(409, f'Volume {volume} is still being read: ask again')
                record = per_drive_rollback.rollback(
                    config.tape_directory, volume, body['digest'], writer_ended=True,
                    operator=operator, overwritten_returns=body.get('overwritten_returns'),
                    scratch=self._is_scratch(store, volume),
                    listed=lambda: self._rmm_listed(config, store, volume))
                self._agent(config, store).returned(volume)
            except per_drive_release.ReleaseRefused as exc:
                if exc.status == 500:           # CLEAN already: no mount before it is closed
                    store.catalog.retain(volume)
                raise ApiError(exc.status, replaced_there(exc.message, config)) from exc
            except fence.Fenced:
                raise
            except (RecoveryRequired, OSError, ValueError) as exc:
                if per_drive_rollback.pending(config.tape_directory, volume) is not None:
                    store.catalog.retain(volume)    # it began: its ledger may be CLEAN already
                raise ApiError(409, f'Volume {volume} did not go back ({exc}); nothing is lost: '
                                    'ask again') from exc
            finally:
                store.catalog.end_retained(volume, record is not None)
            monitor = getattr(store, 'retained_monitor', None)
            if monitor is not None:
                monitor.forget(volume)
        logging.warning('ETAPE volume %s of %s went back to its last committed file by order of '
                        '%s (%d files; the cut original in %s)', volume, name, operator,
                        record['files_total'], record['quarantine'])
        self._supply_changed(name)                          # D156: a stand-alone one's
        return 200, {'library': name, 'volume': volume, 'rolled_back': True,
                     **{key: record[key] for key in (
                         'state', 'labelled', 'files', 'files_total', 'committed', 'lost',
                         'overwritten', 'warnings', 'rmm', 'resumed', 'quarantine')}}

    def release_volume(self, name, volume, body, operator=None):
        """D131 (#405): POST /api/v1/libraries/{name}/volumes/{volume}/release
        {"digest": the state's digest (GET /api/v1/retained, "ledger"),
        "discard_uncommitted": true when writes after the last commit were
        cut, "overwritten_returns": the first of the files they were going
        over, when the refusal says that they come back (D163: its body has
        "overwritten" and "files"); it needs the operator's name}.  A
        retained volume (RECOVERY, MOUNTED or CLEAN refused, a ledger damaged
        in its last line) whose image, read whole, is its last committed one
        goes back to service with a new CLEAN ledger (per_drive_release); any
        library, RMM's too.
        Refused (409, nothing changed) while its session lives or it is
        held, and when the image is not its last commit (the replacement
        then)."""
        config, store = self._served(name)
        if config is None:
            raise ApiError(404, f'No library {name}')
        if not LibraryPolicy.valid_volume(volume):
            raise ApiError(400, 'A VOLSER is six of A-Z 0-9')
        if (not {'digest'} <= set(body)
                <= {'digest', 'discard_uncommitted', 'overwritten_returns'}
                or not isinstance(body['digest'], str)
                or not re.fullmatch(r'[0-9a-f]{64}', body['digest'])
                or not isinstance(body.get('discard_uncommitted', False), bool)
                or type(body.get('overwritten_returns', 1)) is not int
                or body.get('overwritten_returns', 1) < 1):
            raise ApiError(400, 'The body is {"digest": the retained ledger digest, 64 hex} and '
                                'optionally "discard_uncommitted": true and, when files that the '
                                'cut write was going over would come back, "overwritten_returns": '
                                'the first of them (1 or more)')
        if 'overwritten_returns' in body and not operator:
            raise ApiError(400, 'The operator that accepts the files that come back is needed '
                                '(X-ETAPE-Operator)')
        with self._write_lock:
            if volume not in (store.policy.volumes or ()):
                raise ApiError(404, f'No volume {volume} in library {name}')
            if store.buffered(volume) or not store.catalog.hold_retained(volume):
                raise ApiError(409, f'Volume {volume} is mounted, held or its session still '
                                    'lives')
            record = None
            try:
                try:
                    record = per_drive_release.release(
                        config.tape_directory, volume, body['digest'],
                        discard_uncommitted=body.get('discard_uncommitted', False),
                        overwritten_returns=body.get('overwritten_returns'), operator=operator,
                        listed=self._rmm_listed(config, store, volume))
                    if record['overwritten']:
                        self._agent(config, store).returned(volume)
                        self._keep(store, volume)
                except per_drive_release.ReleaseRefused as exc:
                    text = replaced_there(exc.message, config)
                    if exc.details is not None:     # D163: or else, in this library
                        text += (', or replace the volume' if getattr(config, 'standalone', False)
                                 else ', or replace the volume (in a library of RMM\'s, once RMM '
                                      'releases it)')
                    raise ApiError(exc.status, text, details=exc.details) from exc
                except fence.Fenced:
                    raise
                except (RecoveryRequired, OSError, ValueError) as exc:
                    raise ApiError(409, f'Volume {volume} not released: {exc}') from exc
                self._end_rollback(config, volume)
            finally:
                store.catalog.end_retained(volume, record is not None)
            monitor = getattr(store, 'retained_monitor', None)
            if monitor is not None:
                monitor.forget(volume)
        back = record['overwritten']
        logging.warning('ETAPE volume %s of %s released by the operator (%s%s%s)', volume, name,
                        record['state'], ', writes after its last commit dropped'
                        if record['uncommitted_discarded'] else '',
                        f', accepting that its files come back from file {back["from"]} on'
                        if back else '')
        self._supply_changed(name)                          # D156: a stand-alone one's
        return 200, {'library': name, 'volume': volume, 'released': True,
                     'state': record['state'], 'changed': record['changed'],
                     'uncommitted_discarded': record['uncommitted_discarded'],
                     'overwritten': back, 'warnings': record['warnings'], 'rmm': record['rmm'],
                     'quarantine': record.get('quarantine'), 'image': record['image']}

    def add_volumes(self, name, body):
        config, store = self._served(name)
        if config is not None and getattr(config, 'standalone', False):
            return self.add_standalone_volumes(name, body)
        if config is None and ({'volumes', 'count'} & set(body) or self._pending_standalone(name)):
            self._standalone(name)          # 409: restart first; 404: no such library
        if config is not None and {'volumes', 'count'} & set(body):
            raise ApiError(409, f'Library {name} is not stand-alone: its volumes are added with '
                                'first and last, for the next start')
        if not {'first', 'last'} <= set(body) <= {'first', 'last', 'media'}:
            raise ApiError(400, 'Volumes need first and last (and optionally media: CST or '
                                'ECCST, HPCT or EHPCT on 3590 drives)')
        # Design 63.6: the cartridges a library's drives take.  74d: a library
        # not running yet (created since the start) has its drive type in the
        # file only (a 3590 one took CST before and refused HPCT and EHPCT).
        drive_type = next((config.drive_type for config, _ in self._libraries()
                           if config.name == name), None)
        if drive_type is None:
            try:
                _, saved = self._find(_read(self.config_path), name)
                drive_type = saved.get('drive_type')
            except (OSError, ValueError):
                drive_type = None
        kinds = ('HPCT', 'EHPCT') if drive_type == '3590' else ('CST', 'ECCST')
        media = body.get('media', kinds[0])
        if media not in kinds:
            raise ApiError(400, f'media is {kinds[0]} or {kinds[1]} on {drive_type or "these"} drives')
        first, last = body['first'], body['last']
        if not isinstance(first, str) or not isinstance(last, str):
            raise ApiError(400, 'first and last are VOLSERs')
        span = first if first == last else f'{first}-{last}'
        try:
            volumes = expand_volumes([span])
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        if len(volumes) > MAX_VOLUMES:
            raise ApiError(400, f'At most {MAX_VOLUMES} volumes a call')
        counts = {}

        def update(data):
            _, entry = self._find(data, name)
            entry['volumes'] = list(entry['volumes']) + [span]
            if media in ('ECCST', 'EHPCT'):
                entry.setdefault('media', {}).setdefault(media, []).append(span)

        def images(config):
            folder = next(lib.tape_directory for lib in config.libraries if lib.name == name)
            counts['created'], counts['existing'] = initialize_scratch(folder, volumes)

        def live():
            """74d: a running RMM library takes them at once, as a stand-alone
            one does (design 69): its policy (a mount of them is admitted from
            now on), the router, the API's view, and its scratch state, where
            they are UNKNOWN until RMM reports them.  Nobody uses a volume the
            library did not have: nothing running changes but the sets."""
            special = media if media in ('ECCST', 'EHPCT') else None
            policy = store.add_volumes(volumes, special)
            running = dataclasses.replace(config, policy=policy,
                                          eccst_volumes=policy.eccst_volumes,
                                          ehpct_volumes=policy.ehpct_volumes)
            self.router.replace_config(store, running)
            self.config = dataclasses.replace(self.config, libraries=tuple(
                running if lib is config else lib for lib in self.config.libraries))
            self._size_evidence()
            scratch = getattr(store, 'scratch', None)
            if scratch is not None and hasattr(scratch, 'add_volumes'):
                scratch.add_volumes(volumes)
            logging.warning('ETAPE library %s: %d volumes added while running (%s), UNKNOWN '
                            'until RMM reports them', name, len(volumes), span)
        # A library not running yet (created since the start) only gets the
        # file: it takes them with everything else at its start.
        self._change(update, images, live if config is not None else None)
        return 201, {'library': name, 'volumes': len(volumes), 'media': media,
                     'created': counts['created'], 'existing': counts['existing'],
                     'restart_required': config is None}

    def patch_library(self, name, body):
        # Design 91a: "systems" only on a server that names systems.
        keys = PATCH_KEYS | ({SYSTEMS_KEY} if self._systems_named() else set())
        if not body or not set(body) <= keys:
            raise ApiError(400, f'A library change takes {", ".join(sorted(keys))}')

        def update(data):
            _, entry = self._find(data, name)
            if 'capacity' in body:
                # Design 95: "capacity" is every custom capacity of the
                # library; capacity_bytes goes (but one the same change
                # gives).
                if 'capacity_bytes' not in body:
                    entry.pop('capacity_bytes', None)
            entry.update(body)
            if 'capacity_bytes' in body and body['capacity_bytes'] is None:
                del entry['capacity_bytes']         # design 95: back to IBM's
            for key in ('capacity', 'scratch_threshold', 'storage'):
                if key in body and (body[key] is None or body[key] == {}):
                    del entry[key]                  # IBM's capacities, the default thresholds
        self._change(update, self._storage_settles(name) if 'storage' in body else None)
        return 200, {'library': name, 'restart_required': True}

    def delete_library(self, name):
        def update(data):
            index, entry = self._find(data, name)
            if index == 0:
                raise ApiError(409, 'The primary library cannot be deleted')
            if entry.get('volumes'):
                raise ApiError(409, f'Library {name} has volumes: it cannot be deleted')
            del data['libraries'][index]
        self._change(update)
        return 200, {'library': name, 'deleted': True, 'restart_required': True}

    # -- HTTP --------------------------------------------------------------
    def dispatch(self, method, path, authorization, body=None, operator=None, client=None,
                 background=False):
        """HA2 (design 103 phase 2, HA2_DESIGN 2.2): a write the permit
        refused, whatever the route made of it, is 503 NOT THE HOLDER.
        Review of S3, F2: counted while it runs; after close(), 503.
        background: the request carried X-ETAPE-Background: 1 (the web's
        poll with no user activity); a GET of a session then does not renew
        it."""
        with self._gate:
            if self._closing:
                raise ApiError(503, 'THE SERVER IS STOPPING')
            self._busy += 1
        try:
            if self._test_hold:
                self._test_wait()
            try:
                return self._dispatch(method, path, authorization, body, operator, client,
                                      background)
            except DatabaseAway as exc:         # D245
                raise ApiError(exc.status, exc.message) from exc
            except Exception as exc:
                if fence.fenced_in(exc) is not None:
                    raise ApiError(503, 'NOT THE HOLDER') from exc
                raise
        finally:
            with self._gate:
                self._busy -= 1
                self._gate.notify_all()

    def _dispatch(self, method, path, authorization, body, operator, client, background=False):
        self.refusals.tick()                    # D133: a window that has ended
        url = urlsplit(path)
        parts = _segments(url.path)
        if parts is None or parts[:2] != ['api', 'v1'] or len(parts) < 3:
            raise ApiError(404, 'Unknown path')
        resource = parts[2:]
        query = parse_qs(url.query)
        if resource == ['health'] and method == 'GET':
            return {'status': 'ok'}
        if resource == ['ready'] and method == 'GET':
            return self.readiness()                     # B2: open, like health
        if resource == ['auth'] and method == 'GET':
            return {'mode': self.auth_mode()}           # 76.6: how the web asks to come in
        if resource == ['login'] and method == 'POST':
            return self.login(body, client)
        # 76.5: who asks, then what the route needs, before anything runs.
        principal, credential = self._principal(authorization, operator, method, url.path, client,
                                                touch=not (background and method == 'GET'))
        need = route_permission(method, resource)
        if need is None:
            raise ApiError(405 if method != 'GET' and resource and resource[0] in
                           ('libraries', 'users', 'peers', 'cloud') else 404, 'Unknown path')
        if need != SELF and not principal.can(need):
            message = f'Not allowed: the permission {need} is needed'
            if principal.kind != 'token':
                self._journal(dict(operator=principal.name, client=client or '-', method=method,
                                   path=url.path, request=None, status=403,
                                   result={'error': message}))
            raise ApiError(403, message)
        if resource[:1] == ['ha'] and method != 'GET':
            # Design 103 S5 (D5): the HA changes take the token only.
            if getattr(self.ha, 'drain', None) is None:
                raise ApiError(404, 'Unknown path')
            if principal.kind != 'token':
                raise ApiError(403, 'THE HA ROUTES TAKE THE API TOKEN ONLY (D5)')
        if resource == ['logout']:
            return self.logout(principal, credential, client)
        if resource == ['me', 'password']:
            return self.change_own_password(principal, body, client)
        if resource[:2] == ['me', 'keys']:
            return self.own_keys(method, resource[2:], principal, body, client)
        if method != 'GET':
            return self._recorded(method, url.path, resource, body,
                                  operator if principal.kind == 'token' else principal.name,
                                  client)
        if resource == ['me']:
            return self.me(principal)
        if resource == ['users']:
            return self.users_list()
        if resource == ['peers']:
            peers = self.peers.list()
            return {'count': len(peers), 'peers': peers}
        if resource == ['admin-log']:
            limit = _number(query, 'limit', AUDIT_DEFAULT)
            if not 1 <= limit <= MAX_PAGE:
                raise ApiError(400, f'limit is 1 to {MAX_PAGE}')
            entries = self._in_first(self._first, lambda: self.admin.entries(limit))
            return {'count': len(entries), 'entries': entries}
        if resource == ['status']:
            return self.status()
        if resource == ['ha']:
            return self.ha_live()                       # design 103 (S4)
        if resource == ['libraries']:
            return self.libraries()
        if len(resource) == 2 and resource[0] == 'libraries':
            return self.library(resource[1])
        if resource == ['devices']:
            return self.devices()
        if resource == ['systems']:
            return self.systems()                       # design 91a
        if len(resource) == 3 and resource[0] == 'libraries' and resource[2] == 'volumes':
            return self.library_volumes(resource[1], query)     # 74a (design 69's too)
        if (len(resource) == 5 and resource[0] == 'libraries' and resource[2] == 'volumes'
                and resource[4] == 'rollback'):
            return self.view_rollback(resource[1], resource[3])
        if resource == ['retained']:
            return self.retained()
        if resource == ['config']:
            return self.saved_config()                          # 74d
        if resource == ['setup']:
            return self.setup_files()
        if resource == ['cloud']:
            return self.cloud()                                 # design 146
        if resource == ['audit']:
            return self.audit(query)
        raise ApiError(404, 'Unknown path')

    # -- the web (74b) ---------------------------------------------------------
    def ui_file(self, path):
        """(status, content type, bytes, cache) of a file of the built web
        under /ui/; a path with no dot is the app's own route: index.html."""
        if self.web is None:
            raise ApiError(404, NOT_BUILT)
        try:
            found = self.web.get(unquote(urlsplit(path).path)[len('/ui'):].lstrip('/'))
        except WebNotServed as exc:
            raise ApiError(404, str(exc)) from exc
        if found is None:
            raise ApiError(404, 'Unknown path')
        name, data = PurePosixPath(found[0]), found[1]
        kind = UI_TYPES.get(name.suffix.lower(), 'application/octet-stream')
        # Vite names its assets by content: they never change under a name.
        immutable = name.parent.name == 'assets' and name.name != 'index.html'
        cache = 'public, max-age=31536000, immutable' if immutable else 'no-store'
        return 200, kind, data, cache

    def _recorded(self, method, path, resource, body, operator, client):
        """74c: a change, recorded with who asked and the answer.  Refused
        (nothing changed) when the journal cannot be written or the operator
        name is not one."""
        if operator is not None and not OPERATOR.fullmatch(operator):
            raise ApiError(400, 'X-ETAPE-Operator is 1 to 32 of letters, digits, space, . _ @ -')
        self._journal_first()
        entry = dict(operator=operator or '-', client=client or '-', method=method, path=path,
                     request=_shorten(_redacted(body)))
        try:
            answer = self._write(method, resource, body, operator)
        except ApiError as exc:
            self._journal(dict(entry, status=exc.status, result={'error': exc.message}))
            raise
        except Exception:
            self._journal(dict(entry, status=500, result={'error': 'Internal error'}))
            raise
        status, result = answer if isinstance(answer, tuple) else (200, answer)
        self._journal(dict(entry, status=status, result=result))
        return answer

    # -- users and their credentials (design 76) ---------------------------
    def auth_mode(self):
        """76.6: 'token' while there is no user, then 'users'.  D245: while the
        database does not answer, a server that had no user goes on with its
        token, which is still asked for; one that never saw it lets nobody
        in."""
        if self.users is None:
            raise ApiError(503, 'The users file cannot be read: see the server log')
        try:
            some = self.users.has_users()
        except DatabaseAway:
            some = self.users.some
            if some is None:
                raise
        return 'users' if some else 'token'

    def _principal(self, authorization, operator, method, path, client, touch=True):
        """(Principal, credential) of the request, or 401.  touch False (a
        background GET): a session is not renewed by it."""
        if self.auth_mode() == 'token':
            expected = f'Bearer {self.token}'
            if not authorization or not hmac.compare_digest(authorization.encode(),
                                                            expected.encode()):
                raise ApiError(401, 'Missing or wrong token')
            return token_principal(operator), None
        credential = (authorization[7:].strip()
                      if isinstance(authorization, str) and authorization.startswith('Bearer ')
                      else None)
        try:
            return self.users.authenticate(credential, touch=touch), credential
        except DatabaseAway:                    # D245: nobody was refused
            raise
        except AuthError as exc:
            # D133 (#407): bounded (RefusalLimiter), never one line each.
            self.refusals.refused(dict(operator='-', client=client or '-', method=method,
                                       path=path, request=None, status=exc.status,
                                       result={'error': exc.message}))
            raise ApiError(exc.status, exc.message, exc.retry_after) from exc

    def login(self, body, client):
        """76.5: POST /api/v1/login {user, password}: a session, journalled
        (never the password nor the session)."""
        if self.auth_mode() != 'users':
            raise ApiError(409, 'No users yet: the API takes its single token')
        if not isinstance(body, dict):
            raise ApiError(400, 'The body is a JSON object')
        name = body.get('user')
        entry = dict(operator=name if isinstance(name, str) and OPERATOR.fullmatch(name) else '-',
                     client=client or '-', method='POST', path='/api/v1/login', request=None)
        try:
            session, principal = self.users.login(name, body.get('password'), client)
        except DatabaseAway:
            raise
        except AuthError as exc:
            # D133 (#407): a failed login, bounded as the other refusals.
            self.refusals.refused(dict(entry, status=exc.status, result={'error': exc.message}),
                                  user=entry['operator'] if entry['operator'] != '-' else None)
            raise ApiError(exc.status, exc.message, exc.retry_after, exc.lock) from exc
        self._journal(dict(entry, status=200, result={'login': 'ok'}))
        return {'session': session, **self.me(principal)}

    def me(self, principal):
        return {'user': principal.name, 'kind': principal.kind, 'mode': self.auth_mode(),
                'roles': sorted(principal.roles), 'permissions': sorted(principal.permissions)}

    def logout(self, principal, credential, client):
        if principal.kind == 'session':
            self.users.logout(credential)
            self._journal(dict(operator=principal.name, client=client or '-', method='POST',
                               path='/api/v1/logout', request=None, status=200,
                               result={'logout': 'ok'}))
        return {'logout': 'ok'}

    def change_own_password(self, principal, body, client):
        """POST /api/v1/me/password {current, new}: every session of the
        user ends (log in again)."""
        if principal.kind == 'token':
            raise ApiError(409, 'No users yet: the single token has no password')
        if not isinstance(body, dict):
            raise ApiError(400, 'The body is a JSON object')
        entry = dict(operator=principal.name, client=client or '-', method='POST',
                     path='/api/v1/me/password', request=None)
        self._journal_first()
        try:
            session, _ = self.users.login(principal.name, body.get('current'), client)
            self.users.logout(session)
            self.users.set_password(principal.name, body.get('new'))
        except AuthError as exc:
            self._journal(dict(entry, status=exc.status, result={'error': exc.message}))
            raise ApiError(exc.status, exc.message, lock=exc.lock) from exc
        self._journal(dict(entry, status=200, result={'password': 'changed'}))
        return {'password': 'changed', 'login_again': True}

    def own_keys(self, method, rest, principal, body, client):
        """Block 2: GET, POST and DELETE /api/v1/me/keys[/{id}], the
        caller's own keys.  A new key only from a session; the change and
        the refusal journalled, never the key."""
        if principal.kind == 'token':
            raise ApiError(409, 'No users yet: the single token has no API keys of its own')
        if method == 'GET' and not rest:
            keys = self.users.keys_of(principal.name)
            return {'count': len(keys), 'keys': keys}
        path = '/api/v1/me/keys' + ''.join(f'/{part}' for part in rest)
        entry = dict(operator=principal.name, client=client or '-', method=method, path=path)
        if method in ('POST', 'DELETE'):
            self._journal_first()               # REV7 P3-2
        try:
            if method == 'POST' and not rest:
                if principal.kind != 'session':
                    raise AuthError(403, 'An API key is made from a web session (log in), '
                                         'never with another key')
                if not isinstance(body, dict) or set(body) - {'name', 'days', 'password'}:
                    raise AuthError(400, 'The body is {"name": ..., "days": 1 to 365, '
                                         '"password": ...}')
                # REV7 P3-2: the password again, through the login checks (and
                # its limits); a wrong one is 403, not 401 (the session is good).
                try:
                    proof, _ = self.users.login(principal.name, body.get('password'), client)
                except AuthError as exc:
                    if exc.status == 401:
                        raise AuthError(403, 'Wrong password') from None
                    raise
                self.users.logout(proof)
                key, row = self.users.create_own_key(principal.name, body.get('name'),
                                                     body.get('days'))
                self._journal(dict(entry, request={'name': row['name'], 'days': body.get('days')},
                                   status=201, result={'key': row['id'], 'expires': row['expires']}))
                return 201, {'key': key, **row}
            if method == 'DELETE' and len(rest) == 1:
                self.users.revoke_key(principal.name, rest[0])
                self._journal(dict(entry, request=None, status=200, result={'revoked': rest[0]}))
                return {'revoked': rest[0]}
        except AuthError as exc:
            self._journal(dict(entry, request=None, status=exc.status,
                               result={'error': exc.message}))
            raise ApiError(exc.status, exc.message, lock=exc.lock) from exc
        raise ApiError(404, 'Unknown path')

    def users_list(self):
        if self.auth_mode() != 'users':
            raise ApiError(409, 'No users yet: the first is made with tools/etape_users.py')
        users = self.users.users()
        return {'count': len(users), 'users': users}

    def create_user(self, body):
        """POST /api/v1/users {name, password, roles}.  The first user is
        made on the server's machine (tools/etape_users.py), never here."""
        if self.auth_mode() != 'users':
            raise ApiError(409, 'No users yet: the first is made with tools/etape_users.py')
        name = check_name(body.get('name'))
        self.users.create_user(name, body.get('password'), body.get('roles'))
        return 201, {'user': name, 'roles': sorted(check_roles(body.get('roles')))}

    def patch_user(self, name, body):
        """PATCH /api/v1/users/{name} {roles, active, password, unlock,
        revoke_keys}.  The last active security administrator is kept."""
        if self.auth_mode() != 'users':
            raise ApiError(409, 'No users yet: the first is made with tools/etape_users.py')
        check_name(name)
        unknown = set(body) - {'roles', 'active', 'password', 'unlock', 'revoke_keys'}
        if unknown or not body:
            raise ApiError(400, 'A change of roles, active, password, unlock or revoke_keys')
        if 'active' in body and not isinstance(body['active'], bool):
            raise ApiError(400, 'active is true or false')
        roles = check_roles(body['roles']) if 'roles' in body else None
        if 'password' in body:
            check_password(body['password'])
        losing = body.get('active') is False or (roles is not None and SECURITY_ROLE not in roles)
        with self._users_lock:                  # two at once would each see the other one
            if losing and not self.users.security_administrators(besides=name):
                raise ApiError(409, f'{name} is the last active {SECURITY_ROLE}')
            if roles is not None:
                self.users.set_roles(name, roles)
            if 'active' in body:
                self.users.set_active(name, body['active'])
        if 'password' in body:
            self.users.set_password(name, body['password'])
            # REV7 P3-2: a reset by the security administrator (a password
            # that may be known to someone else) also ends the user's keys.
            self.users.revoke_own_keys(name)
        if body.get('unlock'):
            self.users.unlock(name)
        if body.get('revoke_keys'):
            self.users.revoke_keys(name)
        return next(user for user in self.users.users() if user['name'] == name)

    def _journal(self, entry):
        """After the change: a failure here is logged, never undone (the
        change is made; _journal_first() said the file could be written)."""
        self._lines.put(entry)

    def _journal_first(self):
        """Before a change: 503, and nothing changes, when its line could not
        be written."""
        try:
            self._first.run(self.admin.writable)
        except OSError as exc:
            raise ApiError(503, f'The admin journal cannot be written: {exc}') from exc

    def _ha_write(self, resource, body):
        """Design 103 S5 (HA2_DESIGN 5): a drain, or a release, of this
        holder (per_drive_drain.Drain)."""
        drain = self.ha.drain
        try:
            if resource == ['ha', 'drain']:
                deadline, hold, stop, _ = drain_fields(body)
                return 202, drain.start(deadline, hold, stop, origin='api')
            if resource == ['ha', 'release']:
                deadline, hold, _, force = drain_fields(body, release=True)
                if force:
                    return 202, drain.release_now(origin='api')
                return 202, drain.start(deadline, hold, True, origin='api')
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        except DrainRefused as exc:
            raise ApiError(409, str(exc)) from exc
        raise ApiError(404, 'Unknown path')

    def _write(self, method, resource, body, operator=None):
        if resource[:1] == ['ha']:
            return self._ha_write(resource, {} if body is None else body)   # design 103 S5
        cloud_order = method == 'POST' and (
            resource[:1] == ['cloud'] or len(resource) == 5 and resource[4] in CLOUD_ORDERS)
        if (method == 'POST' and (cloud_order or len(resource) == 5
                                  and resource[4] in ('scratch', 'verify'))
                and body in (None, {})):
            body = {}                   # design 69: return to scratch takes no body (100: verify)
        if method in ('POST', 'PATCH') and not isinstance(body, dict):
            raise ApiError(400, 'The body is a JSON object')
        if isinstance(body, dict) and 'cloud' in body:
            raise ApiError(400, CLOUD_IN_FILE)              # design 146.2: never written here
        if cloud_order:
            return self._cloud_order(resource, body, operator)
        if resource and resource[0] == 'peers':           # 76.12
            try:
                if method == 'POST' and resource == ['peers']:
                    return 201, self.peers.add(body.get('name'), body.get('url'))
                if method == 'DELETE' and len(resource) == 2:
                    self.peers.remove(resource[1])
                    return {'removed': resource[1]}
            except PeerError as exc:
                raise ApiError(exc.status, exc.message) from exc
        if resource and resource[0] == 'users':
            try:
                if method == 'POST' and resource == ['users']:
                    return self.create_user(body)
                if method == 'PATCH' and len(resource) == 2:
                    return self.patch_user(resource[1], body)
            except AuthError as exc:
                raise ApiError(exc.status, exc.message) from exc
        if method == 'POST' and resource == ['libraries']:
            return self.create_library(body)
        if len(resource) == 3 and resource[0] == 'libraries' and resource[2] == 'volumes' \
                and method == 'POST':
            return self.add_volumes(resource[1], body)
        if (len(resource) == 5 and resource[0] == 'libraries' and resource[2] == 'volumes'
                and resource[4] == 'scratch' and method == 'POST'):
            return self.scratch_standalone_volume(resource[1], resource[3])     # design 69
        if (len(resource) == 5 and resource[0] == 'libraries' and resource[2] == 'volumes'
                and resource[4] == 'verify' and method == 'POST'):
            return self.verify_volume(resource[1], resource[3])                # design 100
        if (len(resource) == 5 and resource[0] == 'libraries' and resource[2] == 'volumes'
                and resource[4] == 'replace' and method == 'POST'):
            return self.replace_volume(resource[1], resource[3], body, operator)
        if (len(resource) == 5 and resource[0] == 'libraries' and resource[2] == 'volumes'
                and resource[4] == 'release' and method == 'POST'):
            return self.release_volume(resource[1], resource[3], body, operator)      # D131
        if (len(resource) == 5 and resource[0] == 'libraries' and resource[2] == 'volumes'
                and resource[4] == 'rollback' and method == 'POST'):
            return self.rollback_volume(resource[1], resource[3], body, operator)
        if len(resource) == 2 and resource[0] == 'libraries':
            if method == 'PATCH':
                return self.patch_library(resource[1], body)
            if method == 'DELETE':
                return self.delete_library(resource[1])
        raise ApiError(405 if resource and resource[0] == 'libraries' else 404,
                       'Not a change this API makes')

    def _handler(self):
        api = self

        class Handler(AnsweringHandler):
            api_name = 'ETAPE management API'
            server_version = 'ETAPE-API/1'
            timeout = CONNECTION_TIMEOUT        # 76.7

            def setup(self):
                super().setup()
                if isinstance(self.request, ssl.SSLSocket):
                    try:
                        self.request.do_handshake()     # 76.7: in this thread, under the timeout
                    except OSError as exc:              # an ssl.SSLError is one
                        raise _TlsRefused(str(exc) or type(exc).__name__) from exc

            def _peer(self):
                """76.12: the Origin of a registered peer's web, or None."""
                sent = self.headers.get('Origin')
                return sent if sent and sent in api.peers.origins() else None

            def _answer(self, status, body, retry_after=None):
                headers = [('Content-Type', 'application/json'), ('Cache-Control', 'no-store')]
                if retry_after:
                    headers.append(('Retry-After', str(int(retry_after))))
                peer = self._peer()
                if peer:
                    headers += [('Access-Control-Allow-Origin', peer), ('Vary', 'Origin')]
                self.answer_with(status, headers, json.dumps(body).encode('utf-8'))

            def do_OPTIONS(self):
                """76.12: the browser's question before a call from a peer's
                web: yes only for a registered one."""
                peer = self._peer()
                if not peer:
                    self._answer(403, {'error': 'Not a registered server'})
                    return
                self.answer_with(204, [('Access-Control-Allow-Origin', peer),
                                       ('Access-Control-Allow-Methods', CORS_METHODS),
                                       ('Access-Control-Allow-Headers', CORS_HEADERS),
                                       ('Access-Control-Max-Age', '600'), ('Vary', 'Origin')])

            def _body(self):
                # D85 (#341): Content-Length is decimal digits only, as HTTP
                # says; else 400.  int() took '-5' (a read until the client
                # closes, the thread held) and raised on 'abc' (a 500).
                raw = (self.headers.get('Content-Length') or '0').strip()
                if not (raw.isascii() and raw.isdigit()):
                    raise ApiError(400, 'Content-Length is not a number of bytes')
                length = int(raw)
                if length > MAX_BODY:
                    raise ApiError(413, 'Body too large')
                if not length:
                    return None
                try:
                    return json.loads(self.read_body(length))
                except ValueError as exc:
                    raise ApiError(400, 'The body is not JSON') from exc

            def _serve(self, method):
                try:
                    payload = self._body() if method in ('POST', 'PATCH') else None
                    answer = api.dispatch(method, self.path, self.headers.get('Authorization'),
                                          payload, operator=self.headers.get('X-ETAPE-Operator'),
                                          client=self.client_address[0],
                                          background=self.headers.get(BACKGROUND_HEADER) == '1')
                    status, body = answer if isinstance(answer, tuple) else (200, answer)
                    self._answer(status, body)
                except ApiError as exc:
                    body = dict(exc.details, error=exc.message)
                    if exc.lock:
                        body['lock'] = exc.lock
                    self._answer(exc.status, body, exc.retry_after)
                except ClientGone:
                    pass
                except Exception:
                    logging.exception('ETAPE management API: %s %s failed', method, self.path)
                    self._answer(500, {'error': 'Internal error'})

            def _ui(self):
                """74b: the web's files; / and /ui go to /ui/."""
                path = urlsplit(self.path).path
                if path in ('/', '/ui'):
                    self.answer_with(302, [('Location', '/ui/')])
                    return
                try:
                    status, kind, data, cache = api.ui_file(self.path)
                except ApiError as exc:
                    self._answer(exc.status, {'error': exc.message})
                    return
                except Exception:
                    logging.exception('ETAPE web: GET %s failed', self.path)
                    self._answer(500, {'error': 'Internal error'})
                    return
                self.answer_with(status, [
                    ('Content-Type', kind), ('Cache-Control', cache),
                    ('Content-Security-Policy', ui_csp(api.peers.origins())),
                    ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer'),
                    ('X-Frame-Options', 'DENY')], data)

            def do_GET(self):
                path = urlsplit(self.path).path
                if path in ('/', '/ui') or path.startswith('/ui/'):
                    self._ui()
                    return
                self._serve('GET')

            def do_POST(self):
                self._serve('POST')

            def do_PATCH(self):
                self._serve('PATCH')

            def do_DELETE(self):
                self._serve('DELETE')

            def log_message(self, fmt, *args):
                logging.debug('ETAPE management API: ' + fmt, *args)

        return Handler
