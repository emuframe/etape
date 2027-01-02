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
                                   listener accepts, the first library is
                                   open, with "ha" its epoch HELD under a
                                   live permit and no drain); else 503
                                   {"status": "not ready", "reasons": [...]}
                                   for an orchestrator's traffic; no token
  GET /metrics, GET /api/v1/metrics
                                   design 175.3: the metrics, a page of text
                                   (per_drive_metrics).  Permission read, or
                                   the metrics token, which opens this only
  GET /api/v1/alerts               design 175.6: the active alerts, the last
                                   that ended, where they are sent and the
                                   last deliveries (per_drive_alerts); memory
                                   only
  POST /api/v1/alerts/test         {"destination"}: a test message, 202 with
                                   its number "n" in the deliveries
  GET /api/v1/openapi.json         what each route takes and answers, for a
                                   program (per_drive_openapi)
  GET /api/v1/status               libraries, units, sessions, mounts;
                                   "instance", this server's name; "alerts",
                                   how many are active and of what severity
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
                                           quarantine, a fresh one in place;
                                           {"since": of its row, null for one
                                           without}: 409 if it is another now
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
                                           answer, UNREADABLE.  "remedies":
                                           what can be asked for now of each,
                                           of rollback, release, replace,
                                           order and cancel
  GET /api/v1/audit?limit=&since=&until=&device=&volume=&job=&event=
      &system=&library=&dsn=&order=&cursor=
                                           the audit journal (design 42),
                                           newest first (design 189)
  GET /api/v1/status                       also started, pid, protocol,
                                           zos_connected, retained
Design 74b: the web itself, static files at /ui/ (no token: it asks for
it and sends it to the API), from --ui-dir, a whole build at a time, its
text files in gzip for who takes it (per_drive_webfiles).
Design 74c: every change (POST, PATCH, DELETE that passes the token) is
recorded with who asked for it (the header X-ETAPE-Operator, as the web
sends it; "-" without it) and the answer, in the primary library's
etape-state/admin/etape-admin-YYYYMM.jsonl (append, fsynced).  No change is
made when that journal cannot be written (503).  "key" in the line of a
change, or of a 403: {id, name} of the API key it was asked with, never the
key; null of a session or the single token.  The lines of an earlier version
have none.
  GET /api/v1/admin-log?limit=&since=&until=&operator=&method=&status=
      &refused=&order=&cursor=             the journal, newest first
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
  GET   /api/v1/me                         who asks, roles, permissions,
                                           change_password, min_password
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
A login refused for too many failures (423) says when to try again in
Retry-After (seconds), and in "lock" whether the user is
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
  GET    /api/v1/users/{name}/keys         as /me/keys, of any user
  DELETE /api/v1/users/{name}/keys/{id}    ends one of them
Design 182: a password that somebody else set (a new user's, an
administrator's PATCH) or that is older than "password_days" is changed
first: until then the session gets 403 {change_password: "given" or
"expired"} from all but /me, /me/password and /logout; the keys go on.  A
server that has had users (the mark etape-state/.etape-has-users) and has
none now, or one with "single_key" false, answers 503 and takes no single
token.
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
neither released nor taken back.  "remedies" has "order" also with a HOLD
that is not the server's: the order refused is what has RMM looked at again.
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
Design 188: a tape returned to scratch by mistake, back from quarantine
(per_drive_restore); the listing needs audit.read, for it shows data set
names, and the order volume.scratch, as the return itself.
  GET  /api/v1/libraries/{name}/quarantine?volume=&offset=&limit=
                                           what quarantine holds, the last
                                           that came first: from which event,
                                           bytes, data set, and when each
                                           folder is deleted ("delete_at") or
                                           why it has no date ("stays");
                                           "bytes" and "count" of all, and the
                                           last purge of this server
  GET  /api/v1/libraries/{name}/volumes/{volume}/restore
                                           what the order would do: the
                                           folders that can come back, their
                                           files, and the z/OS commands before
                                           and after it (one view at a time)
  POST /api/v1/libraries/{name}/volumes/{volume}/restore
                                           {"folder", "newer_image": the
                                           SHA-256 of what was written on it
                                           since, which goes to quarantine}:
                                           the image is read whole first; 409,
                                           nothing changed, for any refusal;
                                           500, half way: nobody can mount the
                                           volume, and the same order, or the
                                           next start, ends it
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
Design 187 (per_drive_planned): a planned restart, or stop, of a server
without "ha", at an instant with no volume mounted.
  GET /api/v1/server/drain                 {started, supervisor, restart:
                                           {seconds, limit_seconds, fits, ...},
                                           drain: null or {action, state, by,
                                           tries, mounted, waiting_for, ...}}
  POST /api/v1/server/drain                {action: "restart" or "stop",
                                           deadline_seconds: 600,
                                           hold_seconds: 0, started, anyway}:
                                           202 and the same; 409 and why not
  DELETE /api/v1/server/drain              it is cancelled (200, the same)
  GET /api/v1/status                       also "drain": {action, state, by,
                                           ends, mounted} while one waits, or
                                           null

The disk space of the libraries' folders (per_drive_diskspace), a
warning, but for refuse_scratch_percent (permission read), refreshed every
interval_seconds (60):
  GET /api/v1/status                       also "disk": {state (the worst:
                                           ok, unknown, warning, critical),
                                           checked, interval_seconds,
                                           libraries: {name: as below}}
  GET /api/v1/libraries[/{name}]           each library's "disk": {state,
                                           used_percent, free_bytes,
                                           total_bytes, checked (ISO, UTC),
                                           warn_percent, critical_percent,
                                           refuse_scratch_percent (null: off),
                                           refusing_scratch (it takes no new
                                           scratch mounts now), error (when
                                           unknown)}

The check of the images in the background (per_drive_scrub, design 179):
  GET /api/v1/libraries[/{name}]           each library's "image_scrub", null
                                           without it: {days, mb_per_second,
                                           checked, never_checked, oldest,
                                           mismatches, last_mismatch,
                                           first_round, late, reading}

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

Design 176.5: a library whose network folder is not there is missing, and the
server serves the others.
  GET /api/v1/libraries[/{name}]           also "state" (open, missing or
                                           opening) and "missing": {reason,
                                           text, since}, or null; of one that
                                           is missing, "scratch" is {}, and
                                           "scratch_media", "scratch_state",
                                           "storage" and "disk" null
  GET /api/v1/status                       "libraries_missing": their names
  GET /api/v1/retained                     also "libraries_missing": what they
                                           retain is not known, nor counted
  GET /api/v1/ready                        200 with "libraries" and
                                           "libraries_missing", how many
An order on it or on a volume of it, the list of its volumes and a change of
its "storage" are a 503 with the reason.  The rest of its configuration may be
changed, and so may the others: a change looks at no folder but the one of the
library that it is of, before the write lock and for FOLDER_WAIT seconds.  One
on network storage that is not served yet takes no volumes (503) while its
folder has no etape-state: the disk of it is not there.

Design 189: the two journals are looked at whole, whatever years they have:
"next" of a page is the "cursor" of the one after it, and is good while new
lines come; "truncated": the time of the page was over before its limit;
"away": the months that were archived and are not here, or cannot be read.  A *
at the end of a text of the audit: what begins so.  Several may look at once
(SEARCHES); more than that wait, and more than those are a 429.
  GET /api/v1/export/audit                 the same as a file, in CSV or in
  GET /api/v1/export/changes               JSON lines (format=csv or jsonl,
  GET /api/v1/export/volumes?library=      separator=comma or semicolon), made
      &state=&prefix=                      as it is sent; AT_ONCE at a time
                                           (429); each one, and what became of
                                           it, in the admin journal.  It is
                                           cut when what is left of it cannot
                                           be read, a month of it included

D245: the users database, the admin journal and the audit journal are in the
folder of the first library.  While it does not answer, what needs one of them
is a 503 in FIRST_WAIT (AUDIT_WAIT) seconds: with users, every request but
/health, /ready and /auth; without them, the changes and the two journals.  The
API's lines of the admin journal wait and are written when it does.

Design 190: what an operator asks every day.  A name of a job, a user or a data
set only for who has audit.read ("jobs"); a part that is not known now is null
and "unknown" says why (folder, library, journal, permission, off).
  GET /api/v1/units                        what each unit does: its tape, its
                                           job, since when, its bytes, what
                                           waits; from memory
  GET /api/v1/volumes?prefix=&offset=&limit=   the tapes of every library that
                                           begin so; from memory
  GET /api/v1/volumes/{volser}             the card of one tape, in each
                                           library that has it
  GET /api/v1/libraries/{name}/totals?top=     its tapes by state, the biggest,
                                           those not used for longest, and what
                                           it grew each day
  GET /api/v1/usage?by=&since=&until=&job=&jobid=&user=&system=&library=
      &device=&volume=&limit=              the use of the tapes added up
  GET /api/v1/export/usage?...             the same as a CSV (separator=, as above)

It reads what the libraries publish (configuration, session catalog,
scratch state, retained set, audit journal, disk space); it never touches
the ETP2 path.  A bad request is answered with an error and never stops the
server.
"""
import dataclasses
import datetime
import hashlib
import heapq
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
from per_drive_alerts import TestRefused
from per_drive_answer import AnsweringHandler, ClientGone, QUEUE
import per_drive_archive as archive
from per_drive_audit import _parse as audit_parse, JOURNAL as AUDIT, VOLSER
from per_drive_awaited import AwaitedLibrary, OPENING, REASONS
from per_drive_bounded import Bounded, Busy, Crowded, NotNow, Several
import per_drive_card as card
import per_drive_certs as certs
from per_drive_config import (_directory, _read, expand_volumes, FolderUnreached, library_names,
                              load_server_configuration, nested, on_network,
                              save_server_configuration, SecurityConfiguration)
import per_drive_cloudconfig as cloudconfig
import per_drive_durability
import per_drive_export as export
import per_drive_fence as fence
import per_drive_journals as journals
import per_drive_lab
import per_drive_reading as reading
from per_drive_durability import EvidenceAborted, Ledger, RecoveryRequired
from per_drive_drain import DrainRefused, drain_fields
from per_drive_layout import ledger_path, state_dir, state_path
from per_drive_look import Look
from per_drive_ownership import Turn
from per_drive_planned import ENDING, STARTING, Saved
from per_drive_policy import CARTRIDGE, DRIVE_MEDIA, IBM_CAPACITY, LibraryPolicy, describe_devices
import per_drive_scratchsupply as scratchsupply
import per_drive_storage
from per_drive_scrub import LibraryScrub
from per_drive_loopback import session_bound
from per_drive_protocol import CONTROL_DEVICE, VERSION as PROTOCOL_VERSION
from per_drive_version import product_version
from per_drive_scratch import initialize_scratch
from per_drive_times import entry_utc, folder_epoch, folder_stamp, moment, utc_stamp
import per_drive_standalone as standalone
import per_drive_quarantine
import per_drive_tls
import per_drive_release
import per_drive_restore
import per_drive_rollback
from per_drive_refusals import RefusalLimiter
import per_drive_usage as usage
from per_drive_replacement import approvals
from per_drive_rmmflow import Journals, RmmAgent
from per_drive_metrics import HEADERS as METRICS_HEADERS, Metrics
from per_drive_openapi import document
from per_drive_peers import PeerError, Peers
from per_drive_users import (AuthError, DatabaseAway, DatabaseDamaged, SECURITY_ROLE, UserStore,
                             check_name, check_password, check_roles, token_principal)
from per_drive_tier import OrderRefused
from per_drive_webfiles import NOT_BUILT, WebFiles, WebNotServed, takes_gzip

DEFAULT_PORT = 3495
MAX_PAGE = 1000             # 74a: volumes and audit records an answer gives
AUDIT_DEFAULT = 100
# Design 189: the seconds that a page of a journal may take; and one of those
# that a download is made of.
LOOK_SECONDS, EXPORT_SECONDS = 2.0, 0.5
NAMES_LOOK = 1000               # records of a tape, for the names of what a folder of quarantine has
SEARCHES = 8                # pages at once, and as many waiting: half of MAX_CONNECTIONS
LOOK_RETRY = 5              # seconds: Retry-After of one more
LOOKED = 600.0              # journal_reads: who goes on looking at the same is one line
STATES = ('SCRATCH', 'PRIVATE', 'UNKNOWN', 'MOUNTED', 'RETAINED', 'RESERVED')
UI_TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
            '.mjs': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
            '.json': 'application/json', '.svg': 'image/svg+xml', '.png': 'image/png',
            '.ico': 'image/x-icon', '.woff2': 'font/woff2', '.woff': 'font/woff',
            '.ttf': 'font/ttf', '.map': 'application/json', '.txt': 'text/plain; charset=utf-8'}
# 74c: who asks for a change, as the web sends it (a name, not a secret).
OPERATOR = re.compile(r'[A-Za-z0-9 ._@-]{1,32}')
OPERATOR_NAME = 'X-ETAPE-Operator is 1 to 32 of letters, digits, space, . _ @ -'
# Design 189: what a line of the admin journal says of what was looked for.
FILTERS = {'audit': ('device', 'dsn', 'event', 'job', 'library', 'order', 'since', 'system',
                     'until', 'volume'),
           'changes': ('method', 'operator', 'order', 'refused', 'since', 'status', 'until'),
           'volumes': ('library', 'prefix', 'state')}
FILTER_MOST = 100           # characters of one: they are kept in the admin journal
OF_LIBRARY = re.compile(rb'"(device|library|system|volume)":"([^"\\]*)"')
DOWNLOAD_RETRY = 30         # seconds: Retry-After of one too many
# .k: of a month that was archived already (the clock was put back).
ADMIN_FILE = re.compile(r'etape-admin-(\d{6})(?:\.(\d+))?\.jsonl')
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
# D270 (#583, design 182.4): in etape-state, beside the token and not beside the
# users: that this server has had them.  Without it, one whose file of the users
# was lost went back to its single key, which then could do everything.
MARKER = '.etape-has-users'
MARKER_TEXT = (b'This server has users, in admin/etape-users.db.\n'
               b'While this file is here its management API never takes the single key\n'
               b'(.etape-api-token) in their place, though that file is lost: put it back from\n'
               b'a copy, or make a new first user with tools/etape_users.py add.\n'
               b'To go back to the single key on purpose: stop the server and remove both.\n')
MARK_AGAIN = 300                            # seconds after one that was not written
USERS_GONE = ('The users of this server are gone: it had them, and its etape-users.db has none.  '
              'Its single key opens nothing in their place.  Put the file back from a copy, with '
              'the server stopped, or make a new first user with tools/etape_users.py add '
              '(administration guide, 7.2.2)')
NO_SINGLE_KEY = ('This server does not take its single key ("single_key" is false in the '
                 '"security" of its configuration) and it has no users yet: the first is made '
                 'with tools/etape_users.py add')
NOT_FROM_OUTSIDE = ('This server has no users yet, and beyond the loopback its management API takes '
                    'nothing else: the first is made with tools/etape_users.py add')
# SEC-04: what a session may ask before its user has changed the password.
BEFORE_THE_CHANGE = {('GET', ('me',)), ('POST', ('me', 'password')), ('POST', ('logout',))}
CONNECTION_TIMEOUT = 30                     # 76.7: a client that stops sending is dropped
MAX_CONNECTIONS = 32                        # D85: connections served at once; more are closed
MAX_HELD = 64                               # D269: and answers that wait beside them (hold())
# Review of S3, F2: at the stop, the seconds the requests already in
# dispatch (the API's only path to a write) get to end.
STOP_BOUND = 10.0
# Design 187: seconds after which a GET is one of what a planned stop waits for.
LASTS = 1.0
# And the changes of a library that ETAPESRV has to be stopped for (guide 4.2.1).
OF_ETAPECFG = {'new', 'deleted', 'devices', 'drive_type', 'capacity_mode', 'systems', 'library_id',
               'standalone'}
DRAIN_PATH = '/api/v1/server/drain'
# D245: the seconds that a request waits for the folder of the first library
# (the users, the admin journal): more than SQLite's and Turn's 5, so that who
# holds the database is told apart from a folder that does not answer.  And
# for who looks for something in the audit or in the changes (LOOK_SECONDS).
FIRST_WAIT = 6.0
AUDIT_WAIT = 12.0
# Design 190: the seconds that a card waits for the folder of its library, and
# for all that it asks, under STOP_BOUND.  And those that who asks may look in
# the audit: for a card; for a report, under AUDIT_WAIT with those who asked
# before; and for the growth of the libraries, under per_drive_look.WAIT.
# REPORTS: at once; one more is told to try later.
CARD_WAIT, CARD_LIMIT = 5.0, 9.0
CARD_SECONDS, USAGE_SECONDS, GROWTH_SECONDS = 2.0, 5.0, 4.0
REPORTS = 2
KEPT = 300                  # seconds that the totals of a library are good for
GROWTH_DAYS = 31
FOUND_DEFAULT = 50          # volumes of a search
TOP_DEFAULT, TOP_MOST = 10, 100
# And the folder of a library that the configuration gets or changes: under
# STOP_BOUND, for a stop to find no request in it.
FOLDER_WAIT = 9.0
# Lab tests only: while the file this names exists, every request waits
# inside dispatch (a request held at the stop).
TEST_HOLD = 'ETAPE_TEST_API_HOLD'
SELF = 'self'                               # 76.4: any user, about itself
# Design 76 (76.5): the permission of every route.  A route that is not
# here is not served (deny by default), whoever asks.  Open, answered
# before any credential: GET health, GET ready (B2), GET auth, POST login.
ROUTES = (
    ('GET', ('status',), 'read'),
    ('GET', ('metrics',), 'read'),                  # design 175.3
    ('GET', ('openapi.json',), 'read'),
    ('GET', ('alerts',), 'read'),                   # design 175.6
    ('POST', ('alerts', 'test'), 'alert.test'),
    ('GET', ('libraries',), 'read'),
    ('GET', ('libraries', '*'), 'read'),
    ('GET', ('devices',), 'read'),
    ('GET', ('systems',), 'read'),                  # design 91a
    ('GET', ('libraries', '*', 'volumes'), 'read'),
    # Design 190: the names of jobs and data sets only for who has audit.read.
    ('GET', ('units',), 'read'),
    ('GET', ('volumes',), 'read'),
    ('GET', ('volumes', '*'), 'read'),
    ('GET', ('libraries', '*', 'totals'), 'read'),
    ('GET', ('usage',), 'audit.read'),
    ('GET', ('export', 'usage'), 'audit.read'),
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
    ('GET', ('export', 'audit'), 'audit.read'),     # design 189
    ('GET', ('export', 'changes'), 'adminlog.read'),
    ('GET', ('export', 'volumes'), 'read'),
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
    # Design 188: the listing shows data set names, as the audit journal.
    ('GET', ('libraries', '*', 'quarantine'), 'audit.read'),
    ('GET', ('libraries', '*', 'volumes', '*', 'restore'), 'volume.scratch'),
    ('POST', ('libraries', '*', 'volumes', '*', 'restore'), 'volume.scratch'),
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
    ('GET', ('users', '*', 'keys'), 'user.manage'),             # design 182.6
    ('DELETE', ('users', '*', 'keys', '*'), 'user.manage'),
    ('GET', ('peers',), 'read'),                    # 76.12
    ('GET', ('ha',), 'read'),                       # design 103 (S4): the holder's lease
    ('POST', ('ha', 'drain'), 'server.manage'),     # design 103 (S5): the token only (D5)
    ('POST', ('ha', 'release'), 'server.manage'),
    ('GET', ('server', 'drain'), 'read'),           # design 187
    ('POST', ('server', 'drain'), 'server.manage'),
    ('DELETE', ('server', 'drain'), 'server.manage'),
    ('POST', ('peers',), 'server.manage'),
    ('DELETE', ('peers', '*'), 'server.manage'),
)
# 76.5: never a secret in the admin journal.  Design 146: a "cloud" sent
# here is refused, and recorded without its value: it may hold the store's
# credentials, as such or inside an endpoint.  Design 175: so may "alerts" (the
# address of a chat) and "metrics".
SECRET_KEYS = {'password', 'current', 'new', 'cloud', 'credentials_file', *cloudconfig.FIELDS,
               'alerts', 'secrets_file', 'bearer_token', 'hmac_key', 'metrics', 'token_file'}
REDACTED_DEPTH = 8          # no body this API takes nests more than two
CLOUD_ORDERS = ('copy', 'recall', 'evict')
CLOUD_IN_FILE = ('The "cloud" of the server and of a library is not changed by this API: it is '
                 'changed in the server\'s configuration file, and it holds after a restart')
SERVER_IN_FILE = ('The "{}" of the server is not changed by this API: it is changed in the '
                  'server\'s configuration file, and it holds after a restart')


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


def _missing(libraries):
    """The names of those that are not in service."""
    return [config.name for config, store in libraries if isinstance(store, AwaitedLibrary)]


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


def _instants(query):
    """{'since', 'until'} of the query string, in microseconds or None.  A date
    without a time is the whole day: its first moment, or in until its last."""
    found = {}
    for name in ('since', 'until'):
        text = (query.get(name) or [''])[0]
        at = found[name] = moment(text)
        if text and at is None:
            raise ApiError(400, f'{name} is a time in UTC (ISO 8601), e.g. 2026-10-29T10:00:00Z')
        if at is not None:
            if name == 'until' and 'T' not in text:
                at += usage.DAY - 1
            found[name] = min(max(at, 0), usage.LAST)
    return found


def audit_lines(folder, since=None, until=None):
    """The lines of the audit journal, the newest first, of the months from
    `since` to `until` (microseconds; None: all), the archived ones too.
    OSError when one of them cannot be opened, and archive.Damaged when it is
    not here, or it is damaged: who adds them up would leave it out and not
    say so.  Its `away` are all those of these months that are not here, and
    not only the first one that was come to: they are all to be brought back."""
    first, last = (None if at is None else _utc(at / 1000000)[:7].replace('-', '')
                   for at in (since, until))
    asked = [source for source in reversed(archive.sources(folder, AUDIT))
             if (first is None or source.key[0] >= first)
             and (last is None or source.key[0] <= last)]
    for source in asked:
        month = source.key[0]
        try:
            if source.window is None:
                raise archive.Damaged(f'the audit of {month} is not here')
            yield from journals.lines_back(source)
        except archive.Damaged as exc:
            exc.away = sorted({month, *(one.key[0] for one in asked if one.window is None)})
            raise


def _number(query, key, default):
    """A non-negative integer of the query string, or the default."""
    text = (query.get(key) or [''])[0]
    if not text:
        return default
    if not text.isdigit():
        raise ApiError(400, f'{key} is a number')
    return int(text)


def _choice(query, key, values):
    """One of these words of the query string; the first when it says none."""
    text = (query.get(key) or [''])[0].lower() or values[0]
    if text not in values:
        raise ApiError(400, f'{key} is {" or ".join(values)}')
    return text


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
    opens.  The slot is given back when the request's thread ends, or before if
    its answer is held (D269)."""
    daemon_threads = True
    request_queue_size = QUEUE
    tls = None                                  # the ssl.SSLContext of the next connections
    wait = staticmethod(time.sleep)             # hold()'s; the tests have theirs

    def __init__(self, *args, **kwargs):
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self.held = threading.BoundedSemaphore(MAX_HELD)
        self._mine = threading.local()          # .place: which of the two this thread has
        self.refusals = RefusalLimiter(self._log_refused)
        super().__init__(*args, **kwargs)

    def use(self, context):
        self.tls = context

    def get_request(self):
        """Design 181.2: each connection takes the certificate of now.  The
        handshake is not here, where the connections are accepted, but in the
        thread of the request (Handler.setup)."""
        request, client_address = super().get_request()
        context = self.tls
        if context is not None:
            try:
                request = context.wrap_socket(request, server_side=True,
                                              do_handshake_on_connect=False)
            except BaseException:
                request.close()
                raise
        return request, client_address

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
        self._mine.place = self._slots
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._mine.place.release()

    def hold(self, seconds):
        """The answer of this thread waits: without its slot, so that many
        logins that are not even looked at leave the API to everybody else
        (D269).  With MAX_HELD waiting already, it goes at once."""
        if self._mine.place is not self.held:
            if not self.held.acquire(blocking=False):
                return
            self._mine.place = self.held
            self._slots.release()
        self.wait(seconds)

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
    def __init__(self, status, message, retry_after=None, lock=None, details=None, hold=0):
        super().__init__(message)
        self.status, self.message = status, message
        self.retry_after = retry_after      # block 2: Retry-After (429, 423)
        self.lock = lock                    # 423: "lock" of the body, 'address' or 'user'
        self.details = details or {}        # D163: more of the body, beside "error"
        self.hold = hold                    # D269: the seconds that the answer waits first


def _change(line):
    record = json.loads(line)
    if not isinstance(record, dict):
        raise ValueError('not a record')
    return record


# Design 189: the changes, for who looks for something in them.
CHANGES = journals.Kind('changes', ADMIN_FILE, 'time', _change, _change, lambda record: record)


class AdminJournal:
    """74c: the changes asked of the API, one JSON line each (n, time,
    operator, key, client, method, path, request, status, result), appended and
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
        found = [(journals.key_of(CHANGES, entry.name), self.folder / entry.name)
                 for entry in reading.entries(self.folder) if ADMIN_FILE.fullmatch(entry.name)]
        return [path for _, path in sorted(found)]

    def _path(self, now):
        month = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime('%Y%m')
        name, k = f'etape-admin-{month}.jsonl', 0
        while archive.sealed(self.folder, name):    # design 189: nobody writes in it again
            k += 1
            name = f'etape-admin-{month}.{k}.jsonl'
        return self.folder / name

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


class ApiErrors:
    """The answers with status 500 since the start: how many, and when the last
    ones were given, for the metrics and the alerts."""
    KEPT = 100

    def __init__(self, clock=time.monotonic):
        self.clock, self.total, self.times = clock, 0, deque(maxlen=self.KEPT)
        self._lock = threading.Lock()

    def note(self):
        with self._lock:
            self.total += 1
            self.times.append(self.clock())

    def within(self, seconds):
        """How many of the last KEPT were given in the last `seconds`."""
        since = self.clock() - seconds
        with self._lock:
            return sum(when > since for when in self.times)


class LoginFailures:
    """SEC-05 (design 182.5): the passwords that were wrong, or not even looked
    at for a lock, for the alert.  Never of whom."""
    KEPT = 1000

    def __init__(self, clock=time.monotonic):
        self.clock, self.last = clock, deque(maxlen=self.KEPT)
        self._lock = threading.Lock()

    def note(self, address):
        with self._lock:
            self.last.append((self.clock(), address))

    def within(self, seconds):
        """(how many of the last KEPT there were in the last `seconds`, from
        how many addresses)."""
        since = self.clock() - seconds
        with self._lock:
            lately = [address for when, address in self.last if when > since]
        return len(lately), len(set(lately))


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
    # Why the server cannot serve tapes now: the codes of not_ready().
    NOT_READY = ('listener_not_started', 'listener_not_accepting', 'libraries_not_open',
                 'ha_no_permit', 'ha_epoch_not_held', 'ha_mounts_held', 'server_ending')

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
        self.started_text = _utc(self.started)
        self.planned = None                 # design 187: a PlannedEnd, once it can be asked for
        # Design 187: (configuration): why the start of this server, with its
        # arguments, would refuse it, or None (per_drive_server.refused_start).
        self.start_check = lambda saved: None
        self.web = WebFiles(ui_dir) if ui_dir else None               # 74b, DEF-7
        self.token = load_token(server_config.primary.tape_directory)
        self.security = getattr(server_config, 'security', None) or SecurityConfiguration()
        self.admin = AdminJournal(server_config.primary.tape_directory)   # 74c
        # D245: what is in the folder of the first library, for a bounded time.
        self._lines = JournalLines(self.admin)
        first = f'first library {server_config.primary.name}'
        self._first = Bounded(f'{first} (users, admin journal)', wait=FIRST_WAIT,
                              lost='nobody signs in and nothing is changed in the management API')
        self._audits = Several(f'{first} (audit journal)', SEARCHES, AUDIT_WAIT,
                               'the management API shows none of it', line=SEARCHES)
        # Of their own: a page of a download never waits for who looks.
        self._files = Several(f'{first} (downloads)', export.AT_ONCE, AUDIT_WAIT,
                              'a download of its journals ends half way')
        # Design 190: who looks at a tape, or adds up the uses, waits for
        # nobody who reads the audit; and, by library, the folder of one tape.
        # A card asks with what is left of its time, perhaps less than the
        # CARD_SECONDS of a look that goes well: that is no silent folder.
        self._mounts_read, self._uses_read = (
            Bounded(f'{first} ({what})', wait=AUDIT_WAIT, lasts=lasts,
                    lost='the management API shows none of them')
            for what, lasts in (('mounts of a tape', CARD_SECONDS + 1), ('report of use', 0.0)))
        self._reports = threading.BoundedSemaphore(REPORTS)
        self._cards = {}
        self.refusals = RefusalLimiter(self._journal,                      # D133
                                       later=partial(self._lines.put, wait=False))
        self.peers = Peers(state_dir(server_config.primary.tape_directory) / 'admin')  # 76.12
        # 76.3: the users; a file that cannot be opened leaves the API at 503
        # (but /health): never the single token in its place.
        try:
            self.users = UserStore(state_dir(server_config.primary.tape_directory) / 'admin'
                                   / USERS_FILE, journal_mode=users_journal_mode(server_config),
                                   rules=self.security.passwords)
        except Exception as exc:
            self.users, self._unread = None, 'The users file cannot be read: see the server log'
            if isinstance(exc, DatabaseDamaged):        # D270: said already
                self._unread = exc.message
            else:
                logging.exception('ETAPE management API: the users file cannot be opened')
        else:
            self.users.orders = self._first
        self._marker = state_path(server_config.primary.tape_directory, MARKER)
        self._had_users, self._mark_after = None, 0.0           # D270; None: not known
        self.login_failures = LoginFailures()                   # SEC-05
        try:                                # the mode, seen now; if not, each request says it
            self.auth_mode()
        except ApiError as exc:
            if exc.message in (USERS_GONE, NO_SINGLE_KEY):
                logging.log(logging.ERROR if self.users_lost() else logging.WARNING,
                            'ETAPE management API: %s', exc.message)
        except AuthError:                   # said already
            pass
        except Exception:
            logging.exception('ETAPE management API: the users cannot be looked at')
        # 76.7: another address than the loopback only with TLS and users.
        # D270: with the users lost, or not seen now, it starts, opens nothing
        # and says why; a single key never comes from there (auth_mode()).
        if host != '127.0.0.1':
            if tls_cert is None:
                raise ValueError('The management API listens on another address than the '
                                 'loopback only with TLS')
            if self.users is not None and self.users.some is False and self._had_users is False:
                raise ValueError('The management API listens on another address than the '
                                 'loopback only with users')
        self.config_path = server_config.path
        # The file as the running server has it: at the start, and after a
        # change made live (design 69) on top of exactly that file.
        self._started = _digest(self.config_path)
        self._write_lock = threading.RLock()
        self._users_lock = threading.Lock()     # the last security administrator: check and change
        self._looks, self._looks_lock = {}, threading.Lock()    # _look()
        self._folders = {}                      # _look_at(): {folder: who asks it}
        # Of the libraries created since the start: {its path: its folder}.
        self._made = {}
        # {the folder of a library: what its last look made in it}.
        self._last_look = {}
        self._downloads = set()             # those that are being sent, under _gate
        self._looked = {}                   # journal_reads: {who and what: when}
        self._looked_lock = threading.Lock()
        self._viewing = None                # (library, volume) of the view that reads an image
        self._view_lock = threading.Condition()
        self._httpd = _BoundedHTTPServer((host, port), self._handler())
        self.scheme = 'http'
        # Design 181.2: who has a per_drive_certs.Certificates looks at its
        # files, and a new pair is of the connections that come next.
        self.certificate = None
        if tls_cert is not None:
            self.certificate = certs.pair('api', tls_cert, tls_key, 'THE MANAGEMENT API',
                                          self._httpd.use)
            try:
                self.certificate.load()
            except BaseException:
                self._httpd.server_close()
                raise
            self.scheme = 'https'
        self.port = self._httpd.server_address[1]
        self._thread = None
        # Review of S3, F2: the requests inside dispatch (each can write);
        # from close() on none enters (503).
        self._gate = threading.Condition()
        self._busy = 0
        self._inside = {}                   # design 187: {thread: (method, path, since)} of them
        self._closing = False
        self._test_hold = per_drive_lab.get(TEST_HOLD) or None
        # B2: the ETP2 listener (per_drive_loopback.DriveSocketServer), set
        # by per_drive_server just before it accepts; /api/v1/ready.
        self.etp2 = None
        self.errors = ApiErrors()           # design 175: a counter, and an alert
        self.metrics = Metrics(self)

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

    def stopping(self):
        return self._closing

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

    def in_course(self):
        """Design 187: ['POST /api/v1/...'] of what a stop would wait for, and
        cut after STOP_BOUND: the orders, and a read that lasts (it reads an
        image).  Not those of the planned stop itself."""
        now = time.monotonic()
        with self._gate:
            return [f'{method} {path}' for method, path, since in self._inside.values()
                    if path != DRAIN_PATH and (method != 'GET' or now - since > LASTS)]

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
        """The router's own pairs: a configuration is never put beside the
        store of another library."""
        return list(self.router.libraries)

    def _systems_named(self):
        """Design 91a: the server names systems."""
        return bool(getattr(self.router, 'systems', None))

    def _system_names(self):
        """Design 91a: those of the server; None, alone, when it names none."""
        return tuple(getattr(self.router, 'systems', None) or (None,))

    def _unit_sessions(self, config):
        """{(system, device): volume} of the live sessions of its units.  An
        idle one that began while the library was missing goes on where it
        began (LibraryRouter.sessions_of); that of the store comes first."""
        live = {}
        for system in (config.systems if self._systems_named() else (None,)):
            for device, volume in self.router.sessions_of(system):
                if device in config.policy.devices:
                    live.setdefault((system, device), volume)
        return live

    @staticmethod
    def _mounted(store):
        """The volumes that a session has mounted now.  Those of the catalog
        are more: a retained one stays in it without a session."""
        return sum(volume is not None for _, _, volume in store.catalog.sessions())

    def _summary(self, config, store, primary):
        awaited = isinstance(store, AwaitedLibrary)
        summary = {'name': config.name, 'library_id': config.library_id,
                   'drive_type': config.drive_type, 'primary': primary,
                   'standalone': getattr(config, 'standalone', False),
                   # Design 176: whether it is in service, and why it is not.
                   'state': store.state if awaited else 'open',
                   'missing': store.missing() if awaited else None,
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
                   'sessions': len(self._unit_sessions(config)),
                   # D29: one mounted volume per unit, from the configured units.
                   'mount_slots': store.MOUNT_SLOTS,
                   'mounted': self._mounted(store),
                   # The days a volume returned to scratch stays in quarantine
                   # (None: until removed by hand).
                   'quarantine_days': config.reclaim.quarantine_days,
                   'cloud': cloud_settings(config)}                 # design 146
        summary.update(self._scratch_supply(config, store))
        disk = getattr(self.router, 'disk_space', None)
        if disk is not None:
            summary['disk'] = disk.library(config.name)        # per_drive_diskspace
        scrub = getattr(self.router, 'scrub', None)             # design 179; None: it is off
        summary['image_scrub'] = None if scrub is None else scrub.view(config.tape_directory)
        if self._systems_named():
            # Design 91a: the systems it serves (one: a partition; several:
            # a shared stand-alone library).
            summary['systems'] = list(config.systems)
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
        if awaited or scratch is None:
            summary['scratch'] = {}             # design 176.5: nobody can count them
        else:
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
        (its warning is OAM's); nothing of one whose folder is missing."""
        if isinstance(store, AwaitedLibrary):
            return {'scratch_media': None, 'scratch_state': None}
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
        stand-alone libraries that are open and each one's ({state: None,
        libraries: {}} without any)."""
        monitor = getattr(self.router, 'scratch_supply', None)
        states = {}
        for config, store in self.router.open():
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
                live = self._unit_sessions(config)
                body['units'] = [{'device': f'{device:04X}', 'session': (None, device) in live,
                                  'volume': live.get((None, device))}
                                 for device in sorted(config.policy.devices)]
                if self._systems_named():
                    # Design 91a: a unit a system (a shared library: each
                    # system's own units of the same numbers).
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
            for config, _ in self._libraries():
                live = self._unit_sessions(config)
                rows.extend({'device': f'{device:04X}', 'system': system,
                             'library': config.name, 'drive_type': config.drive_type,
                             'session': (system, device) in live,
                             'volume': live.get((system, device))}
                            for system in config.systems for device in config.policy.devices)
            return {'devices': sorted(rows, key=lambda row: (int(row['device'], 16),
                                                             row['system']))}
        for config, _ in self._libraries():
            live = self._unit_sessions(config)
            rows.extend({'device': f'{device:04X}', 'library': config.name,
                         'drive_type': config.drive_type, 'session': (None, device) in live,
                         'volume': live.get((None, device))}
                        for device in config.policy.devices)
        return {'devices': sorted(rows, key=lambda row: int(row['device'], 16))}

    def systems(self):
        """Design 91a: GET /api/v1/systems, each z/OS system of the
        configuration: its sysplex (as configured), whether its control
        session (0600) is connected, its units with a session (of how
        many), its libraries, and its last accepted HELO (time, unit, the
        address it came from).  A server that names no systems: none.
        Design 114: how each may connect, its sessions over TLS and in clear,
        the certificate it showed last and why it was last refused."""
        router = self.router
        rows, etp2_tls = [], getattr(router, 'etp2_tls', None)
        opened = etp2_tls.sessions() if etp2_tls is not None else {}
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
                'peer': seen['peer'] if seen else None,
                'tls': getattr(system, 'tls', per_drive_tls.OFF),
                'tls_names': list(getattr(system, 'tls_names', ())),
                # The control session is one of these too.  With TLS both are
                # the listener's: against the catalog, that changes at another
                # moment, a unit that begins would be one in clear.
                'sessions_tls': opened.get((name, per_drive_tls.TLS), 0),
                'sessions_plain': (len(live) if etp2_tls is None
                                   else opened.get((name, per_drive_tls.CLEAR), 0)),
                **(etp2_tls.of_system(name) if etp2_tls is not None
                   else {'certificate': None, 'tls_refused': None})})
        return {'count': len(rows), 'systems': rows,
                'etp2_tls': None if etp2_tls is None else etp2_tls.describe()}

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
            body['systems'] = {name: {'zos_connected': self.router.control_connected(name),
                                      'sessions': len(self.router.sessions_of(name)),
                                      # design 91.18: where its HELO may come from
                                      'addresses': [str(n) for n in
                                                    getattr(system, 'addresses', ()) or ()]}
                               for name, system in self.router.systems.items()}
        else:
            body = self._status(libraries, units, 1)
        # Design 176: those that are not in service; the others are served.
        body['libraries_missing'] = _missing(libraries)
        if self.ha is not None:
            body['ha'] = self.ha.status()               # design 103 (S4)
        body['drain'] = self.planned and self.planned.summary()     # design 187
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
        # Design 175.6; None: they are not started.
        alerts = self.router.alerts
        body['alerts'] = None if alerts is None else alerts.summary()
        dates = getattr(self.router, 'certificates', None)          # design 181
        body['certificates'] = [] if dates is None else dates.view()
        return body

    # -- the alerts (design 175.6) --------------------------------------------
    def _alerts(self):
        alerts = self.router.alerts
        if alerts is None:
            raise ApiError(503, 'The alerts of this server were not started: see its log')
        return alerts

    def test_alert(self, body):
        """POST /api/v1/alerts/test: the message is sent by the thread of its
        destination; what came of it is in the deliveries of GET alerts."""
        name = body.get('destination')
        if set(body) != {'destination'} or not isinstance(name, str):
            raise ApiError(400, 'The body is {"destination": the name of one}')
        try:
            return 202, {'destination': name, 'n': self._alerts().test(name)}
        except TestRefused as exc:
            raise ApiError(exc.status, str(exc), exc.retry_after) from exc

    def ha_live(self):
        """Design 103 (S4, HA2_DESIGN 3.1): GET /api/v1/ha, the holder's
        lease as this server keeps it; 404 on a server without "ha"."""
        if self.ha is None:
            raise ApiError(404, 'This server is not an HA node')
        return self.ha.live()

    def readiness(self):
        """B2 (operations): GET /api/v1/ready, open like /health (which
        says only that the process answers).  200 {"status": "ready"} when
        this server can serve tapes now: its ETP2 listener accepts, the first
        library is open and, with "ha", its epoch is HELD under a write permit
        that holds, with the mounts admitted (no drain).  Else 503 {"status":
        "not ready", "reasons": [...]}.  Another library that is missing is
        only counted (design 176): what takes a server that is not ready out
        of service would take the others with it.  Memory only, no I/O; no
        path, address, node id, library nor volume in the answer."""
        reasons = [text for _, text in self.not_ready()]
        if reasons:
            return 503, {'status': 'not ready', 'reasons': reasons}
        stores = self.router.stores()
        return 200, {'status': 'ready', 'libraries': len(stores),
                     'libraries_missing': sum(isinstance(store, AwaitedLibrary)
                                              for store in stores),
                     **({'ha': self.ha.lease.state} if self.ha is not None else {})}

    def accepting(self):
        """The ETP2 listener takes connections."""
        listener = self.etp2
        return bool(listener is not None and not getattr(listener, 'closed', False)
                    and getattr(listener, 'accepting', False))

    def not_ready(self):
        """Why this server cannot serve tapes now: [(one of NOT_READY, the text
        of the answer)]; memory only."""
        reasons = []
        if self.etp2 is None:
            reasons.append(('listener_not_started', 'ETP2 LISTENER NOT STARTED'))
        elif not self.accepting():
            reasons.append(('listener_not_accepting', 'ETP2 LISTENER NOT ACCEPTING'))
        if isinstance(self.router.stores()[0], AwaitedLibrary):
            reasons.append(('libraries_not_open', 'LIBRARIES NOT OPEN'))
        if self.ha is not None:
            lease = getattr(self.ha, 'lease', None)
            state = getattr(lease, 'state', None)
            if lease is None or not fence.permitted():
                reasons.append(('ha_no_permit', 'HA: NO WRITE PERMIT'))
            elif state != 'HELD':
                reasons.append(('ha_epoch_not_held', f'HA: EPOCH {state or "NOT HELD"}'))
            admission = getattr(self.router, 'admission', None)
            if admission is not None and admission.closed:
                reasons.append(('ha_mounts_held', 'HA: MOUNTS HELD (A DRAIN OR A RELEASE)'))
        elif self.planned is not None and self.planned.ending:
            reasons.append(('server_ending', 'THE SERVER ENDS (A PLANNED STOP OR RESTART)'))
        return reasons

    def _status(self, libraries, units, controls):
        return {'libraries': len(libraries),
                'units': units,
                # C4: the sessions the listener admits (every unit + control).
                'session_limit': session_bound([units], controls),
                # a shared library's 0D00 of two systems are two sessions
                'sessions': sum(len(self.router.sessions_of(name))
                                for name in self._system_names()),
                'mounted': sum(self._mounted(store) for _, store in libraries),
                'pending_restart': self._pending_restart(),
                # 74a: the server and z/OS (the STC's control session, design 44,
                # lives in the primary library's catalog).
                'started': self.started_text,
                'server_time': _utc(time.time()),
                'pid': os.getpid(),
                # Design 175.3: which server this is, of those of a dashboard.
                'instance': getattr(self.router, 'instance_name', None),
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

    def saved_start(self):
        """Design 187: what a server that starts now would find in its
        configuration file (per_drive_planned.Saved)."""
        now = self._look('start', self._saved_start,
                         ('whether this server could start again is', 'it'))()
        if not now.now:
            return Saved('THE FOLDER OF ITS CONFIGURATION, OR OF A LIBRARY, DOES NOT ANSWER NOW')
        return now.seen

    def _saved_start(self):
        fault, rows = self._saved_config(self.start_check)
        if fault is not None:
            return Saved(fault)
        changes = [(row['name'], [name for name in row['pending'] if name in OF_ETAPECFG])
                   for row in rows]
        return Saved(None, {row['name']: row['volumes'] for row in rows
                            if row['pending'] != ['deleted']},
                     tuple(f'{name}: {", ".join(names)}' for name, names in changes if names))

    def _pending_restart(self):
        """The file is not the one the server runs with.  D245: as it was last
        seen, when its folder (often the one of the tapes) does not answer."""
        now = self._look('configuration file', lambda: _digest(self.config_path),
                         ('whether the configuration file has changed is', 'it'))()
        return now.seen is not None and now.seen != self._started

    def _saved_config(self, check=lambda saved: None):
        """(why it does not load, None) or (None, its rows).  The folder of one
        that is missing is not looked at: its path is compared as text.
        check: what else is asked of it: why it is refused, or None."""
        libraries = self._libraries()
        try:
            saved = load_server_configuration(self.config_path, missing=_missing(libraries))
            refused = check(saved)
        except (OSError, ValueError) as exc:
            refused = str(exc)
        if refused is not None:
            return refused, None
        running = {config.name: config for config, _ in libraries}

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
                    'tape_directory': (lib.tape_directory, now.tape_directory)}
        rows = []
        for k, lib in enumerate(saved.libraries):
            now = running.get(lib.name)
            body = row(lib, k == 0, now)
            body['pending'] = ['new'] if now is None else [
                name for name, (a, b) in fields(lib, now).items() if a != b]
            rows.append(body)
        names = {lib.name for lib in saved.libraries}
        for k, (now, _) in enumerate(libraries):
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
    def _ledger_state(folder, volume, lines=None):
        """D131 (#405): a retained volume's ledger as the release and the
        replacement name it (per_drive_release.state_of), and what the
        operator may do: 'release' (POST .../release), 'replace' (POST
        .../replace; in a library of RMM's an order, and none for a DIRTY
        one: its flow goes by itself) or None.
        "rollback": it may go back to its last committed file (the view of
        POST .../rollback says whether and to what).  And that ledger (None:
        not read), for the _remedies.  lines: as in per_drive_replacement
        .ordered()."""
        if folder is None:
            return None, None
        try:
            ledger = Ledger.scan(folder, volume)
            state = per_drive_release.state_of(folder, volume, ledger)
        except (OSError, RecoveryRequired, ValueError) as exc:
            return {'state': 'UNREADABLE', 'error': str(exc)}, None
        kind = state['state']
        if kind == 'NONE':
            return None, ledger         # no ledger: nothing to release or replace
        if kind in ('RECOVERY', 'MOUNTED', 'CLEAN') or (
                kind == 'REJECTED' and state['damage']['last'] and state['before'] is not None):
            state['action'] = 'release'
        elif kind in ('DIRTY', 'REJECTED'):
            state['action'] = 'replace'
        else:
            state['action'] = None
        state['rollback'] = per_drive_rollback.offered(folder, volume, state, lines)
        return state, ledger

    def _remedies(self, config, store, volume, ledger, scanned, scratch, lines):
        """What can be asked for now of a retained volume (ledger, scanned:
        its _ledger_state; scratch: its library has it as such), of rollback,
        release, replace (a stand-alone library's), order and cancel (its
        replacement, in one of RMM's): each by the function with which that
        order looks at the volume before it reads its image, and none that
        could not hold the volume.  What only the whole image says, or the
        order asks the operator to accept, is in its answer."""
        digest, folder = (ledger or {}).get('digest'), config.tape_directory
        if (not digest or volume not in (store.policy.volumes or ()) or store.buffered(volume)
                or not store.catalog.left(volume)):
            return []
        checks = {
            'rollback': partial(per_drive_rollback.to_take_back, folder, volume, digest, scratch,
                                lines, scanned),
            'release': partial(per_drive_release.releasable, folder, volume, digest, lines,
                               scanned)}
        if getattr(config, 'standalone', False):
            checks['replace'] = partial(standalone.replaceable, folder, volume, digest, scanned)
        elif ledger['replacement']:                         # None: its journals, not read now
            if ledger['replacement']['by'] is None:
                checks['order'] = partial(self._agent(config, store).orderable, volume,
                                          ledger['state'])
            checks['cancel'] = partial(bool, ledger['replacement']['cancel'])
        out = []
        for name, check in checks.items():
            with suppress(per_drive_release.ReleaseRefused, RecoveryRequired, OSError, ValueError):
                if check():
                    out.append(name)
        return out

    def _retained_ledgers(self, name, only=None):
        """{volume: (its ledger (_ledger_state), its _remedies())} of the
        retained volumes of a library (only: of that one), with "replacement"
        in the ledger of one of RMM's: who replaces it.  Whoever asks waits
        per_drive_look.WAIT seconds, and there may be hundreds: what is the
        same for all of them is read once, and so is the ledger of each."""
        config, store = self._served(name)
        state, journals, out = getattr(store, 'scratch', None), Journals(), {}
        entries = {} if state is None else state.known()
        for volume, (library, _) in self._retained().items():
            if library != name or config is None or only not in (None, volume):
                continue
            lines = journals.of(volume)
            ledger, scanned = self._ledger_state(config.tape_directory, volume, lines)
            if not getattr(config, 'standalone', False) and 'digest' in (ledger or {}):
                try:
                    word = self._agent(config, store).replacement(volume, ledger, lines)
                except OSError:
                    word = None                             # its journals, not read now
                ledger['replacement'] = word
            scratch = entries.get(volume, {}).get('status') == 'SCRATCH'
            out[volume] = ledger, self._remedies(config, store, volume, ledger, scanned, scratch,
                                                 lines)
        return out

    def retained(self):
        """Their ledgers are read in the folder of each library: those of one
        that does not answer are UNREADABLE, as one that gives an error, and
        nothing can be asked for of them."""
        # Before their sets: one that opens meanwhile is never said to have none.
        missing = _missing(self._libraries())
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
                ledger, remedies = {'state': 'UNREADABLE', 'error': f'the folder of library {name} '
                                                                    'does not answer'}, []
            elif volume in ledgers[name].seen:
                ledger, remedies = ledgers[name].seen[volume]
            else:
                continue                        # released since
            rows.append({'volume': volume, 'library': name, 'source': entry.get('source'),
                         'reason': entry.get('reason'), 'since': entry_utc(entry),
                         'device': mounted.get(volume), 'standalone': alone.get(name, False),
                         'ledger': ledger, 'remedies': remedies,
                         # as a code the web translates ("reason" stays the text)
                         'reason_code': reason_code(entry.get('source'), ledger)})
        if self._systems_named():
            for row in rows:
                row['system'] = holders.get(row['volume'])      # design 91a
        return {'count': len(rows), 'volumes': rows, 'libraries_missing': missing}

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
        config, store = self._served(name)
        if config is None:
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
        """The audit journal (design 42), a page of it (design 189)."""
        self._filters('audit', query)
        page = self._journal_page(query, self._audit_look(query))
        return {'count': len(page.records), 'scanned': page.scanned, 'truncated': page.truncated,
                'records': page.records, 'next': page.next and journals.place_text(page.next),
                'away': page.away}

    def changes(self, query):
        """The admin journal, a page of it (design 189)."""
        self._filters('changes', query)
        page = self._journal_page(query, self._changes_look(query))
        return {'count': len(page.records), 'scanned': page.scanned, 'truncated': page.truncated,
                'entries': page.records, 'next': page.next and journals.place_text(page.next),
                'away': page.away}

    def _journal_page(self, query, look):
        limit = _number(query, 'limit', AUDIT_DEFAULT)
        if not 1 <= limit <= MAX_PAGE:
            raise ApiError(400, f'limit is 1 to {MAX_PAGE}')
        text = (query.get('cursor') or [''])[0]
        place = journals.place_of(text) if text else None
        if text and place is None:
            raise ApiError(400, 'cursor is the "next" of the page before')
        return self._in_first(self._audits, lambda: look(limit=limit, place=place,
                                                         seconds=LOOK_SECONDS))

    def _audit_look(self, query):
        """What a request looks for in the audit: archive.look() of it, for a
        limit, a place and a time."""
        wanted = {key: (query.get(key) or [''])[0] for key in ('device', 'volume', 'job', 'event',
                                                                'system', 'dsn')}
        library, may, right = (query.get('library') or [''])[0].upper(), None, None
        if library:
            may, right = self._of_library(library)
        where = journals.Where([journals.text_is(key, value) for key, value in wanted.items()
                                if value], **_instants(query), may=may, right=right)
        return partial(archive.look, state_dir(self.config.primary.tape_directory) / 'audit',
                       AUDIT, where, oldest=_choice(query, 'order', ('newest', 'oldest')) == 'oldest')

    def _changes_look(self, query):
        rules, may = [], None
        for key in ('operator', 'method'):
            if (query.get(key) or [''])[0]:
                rules.append(journals.text_is(key, query[key][0]))
        status = _number(query, 'status', None)
        if status is not None:
            rules.append(journals.number_is('status', status))
        if (query.get('refused') or [''])[0]:
            refused = _choice(query, 'refused', ('true', 'false')) == 'true'

            def may(line):
                at = line.rfind(b'"status":')       # its own is after "result"
                return at < 0 or (line[at + 9:at + 10] in (b'4', b'5')) == refused
            rules.append((None, lambda entry: (isinstance(entry.get('status'), int)
                                               and entry['status'] >= 400) == refused))
        where = journals.Where(rules, **_instants(query), may=may)
        return partial(archive.look, self.admin.folder, CHANGES, where,
                       oldest=_choice(query, 'order', ('newest', 'oldest')) == 'oldest')

    def _of_library(self, name):
        """(may, right) of journals.Where: what is of this library.  A record
        says it in a few events only; of the others, it is the one that has the
        volume now, or, of a volume that none has, the one of the unit."""
        libraries = [config for config, _ in self._libraries()]
        if name not in [config.name for config in libraries]:
            raise ApiError(400, f'No library {name}')
        named = self._systems_named()

        def its(record):
            if record.get('library'):
                return record['library'] == name
            volume, unit = record.get('volume'), record.get('device')
            holder = volume and next((config.name for config in libraries
                                      if volume in (config.policy.volumes or ())), None)
            if holder:
                return holder == name
            if not re.fullmatch('[0-9A-F]{1,4}', unit or ''):
                return False
            return any(config.name == name and int(unit, 16) in config.policy.devices
                       and (not named or record.get('system') in config.systems)
                       for config in libraries)

        def may(line):
            record = {key.decode(): value.decode() for key, value in OF_LIBRARY.findall(line)}
            if not VOLSER.fullmatch(record.get('volume', '')):
                record.pop('volume', None)
            return its(record)
        return may, its

    # -- downloads (design 189) ----------------------------------------------
    def export(self, what, path, query, principal, operator, client):
        """The audit, the changes or the volumes as a file (export.Download),
        with its first page read; who calls has to close() it."""
        who = self._asker(principal, operator)
        form = _choice(query, 'format', tuple(export.FORMATS))
        separator = export.SEPARATORS[_choice(query, 'separator', tuple(export.SEPARATORS))]
        away, filters = set(), self._filters(what, query)
        if what == 'volumes':
            columns, pages = export.VOLUMES, self._volume_pages(query)
        else:
            columns, look = ((export.AUDIT, self._audit_look(query)) if what == 'audit' else
                             (export.CHANGES, self._changes_look(query)))
            pages = self._journal_pages(look, away)
        entry = dict(operator=who, key=principal.key, client=client or '-', method='GET',
                     path=path, request=dict(filters, format=form))
        self._journal_first()
        made = export.Download(
            f'etape-{what}-{folder_stamp()}.{form}', form,
            export.JsonLines() if form == 'jsonl' else export.Csv(columns, separator),
            pages, partial(self._download_ended, entry), self.stopping, away)
        with self._gate:
            if len(self._downloads) >= export.AT_ONCE:
                raise ApiError(429, f'{export.AT_ONCE} downloads are being sent now: try later',
                               retry_after=DOWNLOAD_RETRY)
            self._downloads.add(made)
            self._busy += 1                     # close() waits for it, as for a request
        try:
            made.begin()
        except BaseException:
            made.close('failed')
            raise
        made.noted = True
        self._journal(dict(entry, status=200, result={'download': 'begun'}))
        return made

    def _journal_pages(self, look, away):
        place = None
        while True:
            page = self._in_first(self._files, lambda: look(limit=export.LINES, place=place,
                                                            seconds=EXPORT_SECONDS))
            lost = set(page.away) - away
            away.update(lost)
            if lost and place is not None:
                # The headers, which say what is not in the file, are sent: it may not
                # end as a whole one.  Asked for again, the headers say it.
                raise ApiError(503, f'{", ".join(sorted(lost))}: that month was archived and '
                                    'cannot be read')
            yield page.records
            place = page.next
            if place is None:
                return

    def _volume_pages(self, query):
        """The volumes of a library, or of each one, one after another."""
        names = [config.name for config, _ in self._libraries()]
        wanted = (query.get('library') or [''])[0].upper()
        if wanted and wanted not in names:
            raise ApiError(400, f'No library {wanted}')
        names = [wanted] if wanted else names
        chosen = {key: query[key] for key in ('state', 'prefix') if key in query}
        for name in names:                      # all of them, before the first is sent
            self._served(name)

        def pages():
            for name in names:
                rows = self.library_volumes(name, chosen)['volumes']
                for at in range(0, len(rows), export.LINES):
                    yield [dict(row, library=name) for row in rows[at:at + export.LINES]]
        return pages()

    def _download_ended(self, entry, made):
        if made.noted:
            result = {'download': made.state, 'rows': made.rows, 'bytes': made.size}
            if made.away:
                result['months_away'] = sorted(made.away)
            self._journal(dict(entry, status=200, result=result))
        with self._gate:
            self._downloads.discard(made)
            self._busy -= 1
            self._gate.notify_all()

    @staticmethod
    def _filters(what, query):
        found = {key: query[key][0] for key in FILTERS[what] if key in query}
        for key, text in found.items():
            if len(text) > FILTER_MOST:
                raise ApiError(400, f'{key} has {FILTER_MOST} characters at most')
        return found

    @staticmethod
    def _asker(principal, operator):
        """Who asks, for a line of the admin journal."""
        who = operator if principal.kind == 'token' else principal.name
        if who is not None and not OPERATOR.fullmatch(who):
            raise ApiError(400, OPERATOR_NAME)
        return who or '-'

    def _note_look(self, what, path, query, principal, operator, client):
        """journal_reads: a line for who looks at a journal, and what for.  Who
        goes on, page after page or with it open, is one: a line more only
        after LOOKED seconds without looking."""
        if not self.config.journal_reads:
            return
        who, filters = self._asker(principal, operator), self._filters(what, query)
        key = (who, json.dumps(principal.key), client, path, json.dumps(filters))
        now = time.monotonic()
        with self._looked_lock:
            self._looked = {one: at for one, at in self._looked.items() if now - at < LOOKED}
            seen = key in self._looked
            if seen:
                self._looked[key] = now
        if seen:
            return
        self._journal_first()
        self._journal(dict(operator=who, key=principal.key, client=client or '-', method='GET',
                           path=path, request=filters or None, status=200, result={'looked': True}))
        with self._looked_lock:
            self._looked[key] = now

    def _in_first(self, orders, work, wait=None):
        """D245: work() in the folder of the first library; 503 when it does
        not answer."""
        try:
            return orders.run(work) if wait is None else orders.run(work, wait=wait)
        except Crowded as exc:
            raise ApiError(429, 'As many as may look in the journals at once are doing it: try '
                                'again', retry_after=LOOK_RETRY) from exc
        except Busy as exc:
            raise ApiError(503, 'Others are looking at this now, and it is one at a time: try '
                                'later') from exc
        except NotNow as exc:
            raise ApiError(503, 'The folder of the first library, where this is, does not answer '
                                'now: try later') from exc
        except OSError as exc:
            raise ApiError(503, f'The folder of the first library, where this is, cannot be read '
                                f'now: {exc}') from exc

    # -- what an operator asks every day (design 190) ------------------------
    def _uses(self):
        """per_drive_uses.Uses, or None: a server that is told nothing."""
        return getattr(self.router, 'uses', None)

    def units(self, jobs):
        """What each unit does now, from memory.  jobs: who asks may read the
        audit; the others get no name of a job nor of a data set."""
        uses, busy, rows = self._uses(), getattr(self.etp2, 'busy', dict)(), []
        for config, _ in self._libraries():
            live = self._unit_sessions(config)
            for unit in ((system, device) for system in
                         (config.systems if self._systems_named() else (None,))
                         for device in config.policy.devices):
                order, text = busy.get(unit), f'{unit[1]:04X}'
                rows.append(dict(
                    dict.fromkeys(('use', 'last_use', 'waiting', 'refused')) if uses is None
                    else uses.unit(unit[0], text, jobs),
                    device=text, system=unit[0], library=config.name,
                    drive_type=config.drive_type, session=unit in live, volume=live.get(unit),
                    working=None if order is None
                    else {'order': order[0], 'seconds': round(order[1], 1)}))
        rows.sort(key=lambda row: (int(row['device'], 16), row['system'] or ''))
        return {'server_time': _utc(time.time()), 'jobs': jobs, 'count': len(rows), 'units': rows}

    def _states(self):
        """(configuration, store, card.States) of every library."""
        kept = {}
        for volume, (name, entry) in self._retained().items():
            kept.setdefault(name, {})[volume] = entry
        return [(config, store, card.States(config, store, kept.get(config.name)))
                for config, store in self._libraries()]

    def search_volumes(self, query):
        """The tapes of every library whose VOLSER begins so, from memory: it
        is asked for each letter that somebody writes."""
        prefix = (query.get('prefix') or [''])[0].upper()
        if not re.fullmatch(r'[A-Z0-9]{1,6}', prefix):
            raise ApiError(400, 'prefix is 1 to 6 of A-Z 0-9')
        offset, limit = _number(query, 'offset', 0), _number(query, 'limit', FOUND_DEFAULT)
        if not 1 <= limit <= MAX_PAGE:
            raise ApiError(400, f'limit is 1 to {MAX_PAGE}')
        total, found = 0, []
        for _, _, states in self._states():
            hits = [volume for volume in states.volumes if volume.startswith(prefix)]
            total += len(hits)
            found += ((volume, states) for volume in heapq.nsmallest(offset + limit, hits))
        found.sort(key=lambda one: one[0])
        rows = [states.of(volume) for volume, states in found[offset:offset + limit]]
        places = {name: self._places_seen(name) for name in {row['library'] for row in rows}}
        for row in rows:
            row['place'], row['copied_at'] = places[row['library']].get(row['volume'], (None, None))
        return {'prefix': prefix, 'total': total, 'offset': offset, 'limit': limit,
                'volumes': rows, 'libraries_missing': _missing(self._libraries())}

    def _places_seen(self, name):
        """Where the volumes of a library are, by the last look of the tier."""
        tier = self._tier()
        return (None if tier is None else tier.places_seen(name)) or {}

    def volume_card(self, volume, jobs):
        """What is known of one tape, in every library that has it."""
        volume = volume.upper()
        if not LibraryPolicy.valid_volume(volume):
            raise ApiError(400, 'A VOLSER is six of A-Z 0-9')
        found = [one for one in self._states() if volume in one[2].volumes]
        if not found:
            raise ApiError(404, f'No volume {volume} in any library')
        end = time.monotonic() + CARD_LIMIT
        return {'volume': volume, 'jobs': jobs, 'count': len(found), 'cards': [
            self._card(*one, volume, jobs, len(found) == 1, end) for one in found]}

    def _card(self, config, store, states, volume, jobs, alone, end):
        """The card of a tape in one library (per_drive_card).  "unknown": the
        parts that are null because they are not known now, and why.  Who asks
        waits until `end`, whatever does not answer."""
        def left():
            return max(0.0, end - time.monotonic())
        name, unknown = config.name, {}
        out, tier = states.of(volume), self._tier()
        out['place'], out['copied_at'] = self._places_seen(name).get(volume, (None, None))
        use, waiting = (None, []) if self._uses() is None else self._uses().of_volume(
            name, volume, jobs)
        out.update(drive_type=config.drive_type, standalone=states.standalone, use=use,
                   waiting=waiting, **dict.fromkeys(('ledger', 'remedies', 'reason_code', 'files',
                                                     'mounts', 'older', 'copies')))
        disk, silent = None, False      # silent: the folder that has the audit too
        if states.missing:
            why = 'library'
        else:
            with self._looks_lock:
                orders = self._cards.setdefault(name, Bounded(
                    f'library {name} (the card of a tape)', wait=CARD_WAIT, lasts=CARD_WAIT / 2,
                    lost='the management API shows less of its tapes'))
            try:
                disk, kept, place = orders.run(lambda: (
                    card.on_disk(config.tape_directory, volume),
                    self._retained_ledgers(name, volume).get(volume) if out['retained'] else None,
                    None if tier is None else tier.place_of(name, volume)),
                    wait=min(CARD_WAIT, left()))
            except OSError as exc:
                why = 'busy' if isinstance(exc, Busy) else 'folder'
                silent = (why == 'folder' and isinstance(exc, NotNow)
                          and config.tape_directory == self.config.primary.tape_directory)
                logging.info('ETAPE API: the folder of library %s says nothing of %s now: %s', name,
                             volume, exc)
        if disk is None:
            unknown.update(dict.fromkeys(('sizes', 'older', 'copies'), why))
            if out['retained']:
                unknown['ledger'] = why
        else:
            out.update(older=disk['older'], copies=disk['copies'])
            out['place'], out['copied_at'] = place or (None, None)
            if kept is not None:
                out['ledger'], out['remedies'] = kept
        if out['retained']:
            out['reason_code'] = reason_code((states.retained.get(volume) or {}).get('source'),
                                             out['ledger'])
        out['sizes'] = card.sizes(None if disk is None else disk['image'],
                                  (disk or {}).get('copies') or [], config.policy, volume)
        scrub = getattr(self.router, 'scrub', None)
        out['check'] = card.checked(scrub, config.tape_directory, volume,
                                    (disk or {}).get('written'))
        if scrub is None:
            unknown['check'] = 'off'
        why = None if jobs else 'permission'
        if jobs and silent:
            why = 'journal'
        elif jobs:
            try:
                out['mounts'], out['files'] = self._history(
                    config, volume, None if disk is None else disk['older'], use, alone, left())
            except ApiError as exc:
                why = 'busy' if isinstance(exc.__cause__, Busy) else 'journal'
        if why is not None:
            unknown.update(dict.fromkeys(('files', 'mounts'), why))
        return dict(out, unknown=unknown)

    def _history(self, config, volume, older, use, alone, wait):
        """(its last mounts, its files) by the audit, looked at from its end
        for CARD_SECONDS at most.  wait: with those who asked before."""
        journal = getattr(self.router, 'audit', None)
        if journal is None:
            raise ApiError(503, 'This server has no audit journal')
        now = None if use is None else (use['system'], use['device'], moment(use['since']),
                                        use['bytes_written'])
        history = card.History(volume, older, now, **({} if alone else {
            'library': config.name, 'devices': config.policy.devices}))

        def look():
            lines = usage.Gently(audit_lines(journal.folder), CARD_SECONDS)
            for line in lines:
                history.line(line, audit_parse)
                if history.done:
                    break
            return lines.looked()
        looked = self._in_first(self._mounts_read, look, wait)
        return (dict(looked, rows=history.mounts[:card.MOUNTS]), dict(looked, **history.files()))

    def _kept(self, key, read, what):
        """_look(), but what was said less than KEPT seconds ago is said again."""
        with self._looks_lock:
            look = self._looks.get(key)
        last = None if look is None else look.last()
        if last is not None and last.age is not None and last.age < KEPT:
            return last
        return self._look(key, read, what)()

    def library_totals(self, name, query):
        """The tapes of a library added up.  Its folder is listed at most
        every KEPT seconds, and so is the audit for what it grows."""
        top = _number(query, 'top', TOP_DEFAULT)
        if not 1 <= top <= TOP_MOST:
            raise ApiError(400, f'top is 1 to {TOP_MOST}')
        config, _ = self._served(name)
        if config is None:
            raise ApiError(404, f'No library {name}')
        states = next(states for one, _, states in self._states() if one is config)
        sizes = self._kept(('sizes', name), partial(card.measure, config.tape_directory),
                           (f'the sizes of the tapes of library {name} are', 'them'))
        grown = self._kept(('growth',), self._growth, ('the growth of the libraries is', 'it'))
        unknown = {}
        if sizes.seen is None:
            unknown['sizes'] = 'folder'
        if grown.seen is None:
            unknown['growth'] = 'journal'
        return dict(card.totals(states, sizes.seen, top), library=name, age=sizes.age,
                    growth=None if grown.seen is None
                    else dict(grown.seen, days=grown.seen['days'].get(name, []), age=grown.age),
                    unknown=unknown)

    def _growth(self):
        """What the mounts of the last GROWTH_DAYS days left in each library."""
        journal = getattr(self.router, 'audit', None)
        if journal is None:
            raise OSError('this server has no audit journal')
        since = moment(_utc(time.time() - GROWTH_DAYS * 86400)[:10])
        lines = usage.Gently(audit_lines(journal.folder, since), GROWTH_SECONDS)
        found = usage.report(lines, ('library', 'day'), since)
        return {'days': usage.growth(found['rows']), 'from': found['from'],
                'truncated': lines.truncated, 'away': list(lines.away)}

    def usage(self, query, file=False):
        """The use of the tapes added up (per_drive_usage); file: as a CSV."""
        limit = _number(query, 'limit', MAX_PAGE if file else AUDIT_DEFAULT)
        if not 1 <= limit <= MAX_PAGE:
            raise ApiError(400, f'limit is 1 to {MAX_PAGE}')
        by = tuple(dict.fromkeys(filter(None, (query.get('by') or ['job'])[0].lower().split(','))))
        if not by or set(by) - set(usage.BY):
            raise ApiError(400, f'by is one or more of {", ".join(usage.BY)}, with commas')
        separator = export.SEPARATORS[_choice(query if file else {}, 'separator',
                                              tuple(export.SEPARATORS))]
        dates = _instants(query)
        journal = getattr(self.router, 'audit', None)
        if journal is None:
            raise ApiError(503, 'This server has no audit journal')
        want = {key: (query.get(key) or [''])[0].upper() for key in usage.BY if key != 'day'}

        def look():
            since, until = dates['since'], dates['until']
            # A line may be of the day after its mount.
            lines = usage.Gently(audit_lines(
                journal.folder, None if since is None else max(0, since - usage.BACK),
                None if until is None else until + usage.DAY), USAGE_SECONDS)
            return dict(usage.report(lines, by, want=want, **dates), scanned=lines.scanned,
                        **lines.looked())
        if not self._reports.acquire(blocking=False):
            raise ApiError(429, f'{REPORTS} reports are being made now: try later',
                           retry_after=round(USAGE_SECONDS))
        try:
            found = self._in_first(self._uses_read, look)
        finally:
            self._reports.release()
        rows = found['rows']
        if file:
            if found['away']:
                raise ApiError(409, 'The report would not be whole: the archived audit of '
                                    f'{", ".join(found["away"])} is not here, or it is damaged')
            if found['truncated'] or len(rows) > limit:
                raise ApiError(409, 'The report would not be whole: ask for fewer days, or for less '
                                    'in "by"')
            return usage.csv_of(by, rows, separator=separator)
        return dict(found, by=list(by), limit=limit, count=len(rows), rows=rows[:limit],
                    **{name: None if at is None else _utc(at // 1000000)
                       for name, at in dates.items()})

    # -- changes (53c) -------------------------------------------------------
    def _size_evidence(self):
        """S5: volumes added while running grow the evidence cache with them
        (the server sized it by the configured volumes at its start)."""
        per_drive_durability.size_evidence_cache(
            sum(len(config.policy.volumes or ()) for config, _ in self._libraries()))

    def _change(self, update, before_replace=None, live=None):
        """Read the configuration as it is now, apply `update` to it and
        save it if it loads; ValueError is a 400.
        Design 176: no folder is looked at here, under the lock that every
        change waits for: those of the libraries in service were at their
        opening, and _look_at() did it before with the one that this change
        is of.  A path is compared with the others as text.
        Design 69, live (optional): once saved, it makes the same change in
        the running server; when it returns, a file that was the running one
        stays the running one (no pending_restart for it).  If it fails the
        file is ahead of the server: pending_restart."""
        with self._write_lock:
            before = _digest(self.config_path)
            data = _read(self.config_path)
            result = update(data)
            try:
                save_server_configuration(self.config_path, data, before_replace,
                                          missing=library_names(data))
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

    def _look_at(self, name, value, storage, make=False):
        """(the folder of a library that is not served yet or whose "storage"
        changes, resolved; what was made in it), before the write lock and for
        FOLDER_WAIT seconds at most.  It is on what "storage" says, asked as
        the start asks it: one that it would refuse would keep the whole server
        from starting, perhaps weeks later.  make: with the server's folder in
        it, by which a start knows that the disk of a network folder is there
        (per_drive_opener.look); nothing is made in the folder of another
        library that the file still has, and without make the one of a library
        on network storage has to have it.  503 while it does not answer; what is made when it does
        stays, empty, for the next try."""
        folder = self.config_path.parent / str(value)
        names = library_names(_read(self.config_path))
        served = [config for config, _ in self._libraries() if config.name in names]

        def look():
            made = []
            try:
                if make and not reading.present(folder):
                    self._is_free(name, folder.resolve(), served)
                    fence.make_dir(folder, parents=True)
                    made.append(folder)
                found, _ = _directory(self.config_path, value, name, storage)
                per_drive_storage.settle(name, found, storage)
                if not reading.present(state_dir(found)):
                    if make:
                        self._is_free(name, found, served)
                        fence.make_dir(state_dir(found))
                        made.append(state_dir(found))
                    elif self.ha is None and on_network(storage, folder):
                        raise FolderUnreached(
                            f'Library {name}: {found} has no folder {state_dir(found).name}: is '
                            'its disk there?  Nothing was changed.  If the library is new, make '
                            'that folder in it')
                self._last_look[found] = made
                return found, made
            except BaseException:
                self._unmake(made)
                raise
        orders = self._folders.setdefault(str(value), Bounded(
            f'library {name}', wait=FOLDER_WAIT, lost='it is not created nor changed'))
        try:
            return orders.run(look)
        except NotNow as exc:
            raise ApiError(503, f'Library {name}: its folder ({value}) does not answer now: nothing '
                                'was changed') from exc
        except FolderUnreached as exc:
            raise ApiError(503, str(exc)) from exc
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        except OSError as exc:
            raise ApiError(503, f'Library {name}: its folder ({value}) cannot be used now: '
                                f'{exc.strerror or exc}') from exc

    def _is_free(self, name, folder, libraries):
        """ValueError when this folder, resolved, is that of one of these
        libraries, or one of the two is in the other: by the path of the
        configuration, and by what that path was when the library was opened,
        waited for or created."""
        served = {config.name: (config.tape_directory, getattr(store, 'folder', None))
                  for config, store in self._libraries()}
        for lib in libraries:
            names = (lib.tape_directory, self._made.get(lib.tape_directory),
                     *served.get(lib.name, ()))
            if any(nested(folder, one) for one in names if one is not None):
                raise ValueError(f'Library {name} twice' if lib.name == name else
                                 f'Library {name}: its folder is another library\'s')

    @staticmethod
    def _unmake(made):
        """Only the empty folders that this change made."""
        for folder in reversed(made):
            with suppress(OSError):
                fence.remove_dir(folder)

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
        name, folder = body['name'], body['tape_directory']
        if not isinstance(folder, str) or not folder.strip():
            raise ApiError(400, 'Invalid tape_directory')
        folder, made = self._look_at(name, folder, body.get('storage'), make=True)

        def its_own(config):
            """By any name that its folder has: _change() compares the text."""
            *others, new = config.libraries
            self._is_free(name, folder, others)
            self._made[new.tape_directory] = folder
        try:
            self._change(lambda data: data['libraries'].append(entry), its_own)
        except ApiError:
            def leave():
                """In the turn of who looks at it: another that has found it
                since counts on it, and may be saved with it."""
                if (self._last_look.get(folder) is made
                        and folder not in list(self._made.values())):
                    self._unmake(made)
            if made:
                with suppress(OSError):         # it does not answer: they stay, empty
                    self._folders[body['tape_directory']].run(leave)
            raise
        return 201, {'library': name, 'tape_directory': str(folder), 'restart_required': True}

    # -- a stand-alone library (design 69) -------------------------------------
    def _served(self, name):
        """(config, store) of the running library `name`, or (None, None).
        Design 176: 503 and why while it is not in service, and so before
        anything else of an order on it, the write lock too."""
        config, store = next(((config, store) for config, store in self._libraries()
                              if config.name == name), (None, None))
        if isinstance(store, AwaitedLibrary):
            raise ApiError(503, f'Library {name} is being opened: try again in a moment'
                           if store.state == OPENING else
                           f'Library {name} is not in service: {REASONS[store.reason].lower()} '
                           f'({store.text}).  The server opens it by itself when it can')
        return config, store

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
        taken by another order, not CLEAN, no ledger, changed while read).
        Nothing is changed."""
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
        # That of the server's own check, if it has one: an image that is good
        # again is not a damaged one of its list any more (nor of the alerts).
        running = getattr(getattr(self.router, 'scrub', None), 'libraries', ())
        scrub = next((one for one in running if one.directory == Path(config.tape_directory)),
                     None) or LibraryScrub(config.tape_directory, store.catalog,
                                           store.policy.volumes, buffered=store.buffered)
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
            for lib, _ in self._libraries():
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
                           'ledger': self._ledger_state(folder, volume)[0]} if kept else None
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

    def scratch_standalone_volume(self, name, volume, body):
        """Return a PRIVATE (or UNKNOWN) stand-alone volume to scratch:
        refused while mounted, reserved, held or retained (not CLEAN), or if
        its since is not the one that the person saw (body {"since"}).  Its
        image and ledger go to quarantine (deleted there after quarantine_days,
        never without them), a fresh template with a CLEAN ledger takes their
        place, SCRATCH (source ADMIN)."""
        config, store = self._standalone(name)
        if not LibraryPolicy.valid_volume(volume):
            raise ApiError(400, 'A VOLSER is six of A-Z 0-9')
        if set(body) - {'since'} or not isinstance(body.get('since'), (str, type(None))):
            raise ApiError(400, 'The body is {} or {"since": the since of the volume when it was '
                                'seen, or null}')
        catalog = store.standalone
        with self._write_lock:
            if volume not in (store.policy.volumes or ()):
                raise ApiError(404, f'No volume {volume} in library {name}')
            with store.catalog.maintenance(volume) as held:
                if not held or store.buffered(volume):
                    raise ApiError(409, f'Volume {volume} is mounted or busy')
                entries, reserved, _ = catalog.view()
                entry = entries.get(volume, {})
                if entry.get('status') == 'SCRATCH':
                    raise ApiError(409, f'Volume {volume} is already SCRATCH')
                since = entry_utc(entry)
                if body.get('since', since) != since:
                    raise ApiError(409, f'Volume {volume} has changed since it was seen (now it is '
                                        f'{entry.get("status", "UNKNOWN")}'
                                        f'{f" since {since}" if since else ""}): look at it again')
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
        old image and ledger go to quarantine (deleted there after
        quarantine_days, never without them), a fresh template with a CLEAN
        ledger takes their place, SCRATCH (source ADMIN).  Refused while its
        session lives or it is held."""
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
                try:
                    if not standalone.replaceable(config.tape_directory, volume, body['digest']):
                        kind = ('DIRTY' if standalone.dirty_digest(config.tape_directory, volume)
                                else 'retained')
                        raise ApiError(409, f'Volume {volume} is not in that {kind} state (list it '
                                            'again)')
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
        try:
            with self._one_view(name, volume):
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
        return dict(view, library=name, standalone=bool(getattr(config, 'standalone', False)))

    @contextmanager
    def _one_view(self, name, volume):
        """The turn of a view, or of an order, that reads an image outside the
        volume's ownership: one at a time."""
        with self._view_lock:
            if self._viewing is not None:
                raise ApiError(409, f'The image of {self._viewing[1]} is being read for another '
                                    'view: ask again when it ends')
            self._viewing = (name, volume)
        try:
            yield
        finally:
            with self._view_lock:
                self._viewing = None
                self._view_lock.notify_all()

    def _not_viewed(self, name, volume):
        """Once a view of it has let its image go (it asks whether the volume
        is held)."""
        with self._view_lock:
            if not self._view_lock.wait_for(lambda: self._viewing != (name, volume), timeout=30):
                raise ApiError(409, f'Volume {volume} is still being read: ask again')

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
                self._not_viewed(name, volume)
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

    # -- quarantine (design 188) -----------------------------------------------
    def quarantine(self, name, query):
        """GET /api/v1/libraries/{name}/quarantine (the module's doc)."""
        volume = (query.get('volume') or [''])[0].upper()
        if volume and not LibraryPolicy.valid_volume(volume):
            raise ApiError(400, 'A VOLSER is six of A-Z 0-9')
        offset, limit = _number(query, 'offset', 0), _number(query, 'limit', None)
        if limit is not None and not 1 <= limit <= MAX_PAGE:
            raise ApiError(400, f'limit is 1 to {MAX_PAGE}')
        config, _ = self._served(name)
        if config is None:
            raise ApiError(404, f'No library {name}')
        days = config.reclaim.quarantine_days
        found = self._look(('quarantine', name), partial(
            per_drive_quarantine.listing, config.tape_directory, days),
            (f'the quarantine of library {name} is', 'it'))()
        if found.seen is None:
            raise ApiError(503, f'The folder of library {name} does not say now what is in '
                                'quarantine: try later')
        body = found.seen
        chosen = [row for row in body['folders'] if volume in ('', row['volume'])]
        return {'library': name, 'quarantine_days': days, 'age': found.age,
                'count': body['count'], 'bytes': body['bytes'], 'last_purge': body['last_purge'],
                'total': len(chosen), 'offset': offset, 'limit': limit,
                'folders': chosen[offset:None if limit is None else offset + limit]}

    def _names_of(self, volume):
        """names of per_drive_restore.Kept.told: the full names of the data
        sets that a folder holds, by the audit journal.  The last record of
        each before the volume went to that folder, whose name ends as its
        label says; {} when the journal does not say."""
        def names(folder, files):
            put, labels, out = folder_epoch(folder), {f['sequence']: f['name'] for f in files}, {}
            if put is None:
                return out
            until = utc_stamp(put)[:19]             # to the second, which is whole in it
            look = self._audit_look({'volume': [volume], 'until': [until + '.999999Z']})
            try:
                page = self._in_first(self._audits, lambda: look(limit=NAMES_LOOK, place=None,
                                                                 seconds=LOOK_SECONDS))
            except ApiError as exc:
                logging.warning('ETAPE API: the data set names of %s are not known: %s', volume, exc)
                return out
            for record in page.records:
                number, name = record.get('file'), (record.get('dsn') or '').strip()
                if (number in labels and number not in out and name
                        and (record.get('received') or '~')[:19] <= until
                        and name[-17:].strip() == labels[number]):
                    out[number] = name
            return out
        return names

    def view_restore(self, name, volume):
        """GET /api/v1/libraries/{name}/volumes/{volume}/restore (the module's
        doc).  It holds nothing, as view_rollback."""
        config, store = self._rollback_target(name, volume)
        alone = bool(getattr(config, 'standalone', False))

        def taken():                # by an order: what a mount uses is not read here
            return self._closing or store.catalog.held(volume)
        try:
            with self._one_view(name, volume):
                view = per_drive_restore.look(
                    config.tape_directory, volume, getattr(store, 'scratch', None),
                    days=config.reclaim.quarantine_days, names=self._names_of(volume), abort=taken,
                    standalone=alone, drive_type=config.drive_type)
        except per_drive_release.ReleaseRefused as exc:
            raise ApiError(exc.status, exc.message) from exc
        except (RecoveryRequired, OSError, ValueError) as exc:
            raise ApiError(409, f'Volume {volume} could not be read: {exc}') from exc
        why = self._not_restorable(store, volume, view['pending']) or view['why']
        return dict(view, library=name, standalone=alone, why=why,
                    can=view['can'] and why is None, rmm_agent=self._agent(config, store).enabled)

    @staticmethod
    def _not_restorable(store, volume, pending):
        """Why nobody can take it back now, for what the server's memory says
        of the volume, or None."""
        if store.buffered(volume) or not store.catalog.left(volume):
            return f'Volume {volume} is mounted, held or its session still lives'
        if pending is not None:
            return None                     # half way: it is retained, and only this ends it
        try:
            if store.retains(volume):
                return f'Volume {volume} is retained by the server: it is not scratch'
        except OSError as exc:
            return f'Volume {volume} could not be read: {exc}'
        catalog = getattr(store, 'standalone', None)
        unit = catalog.reservations().get(volume) if catalog is not None else None
        return (None if unit is None else
                f'Volume {volume} is reserved for unit {standalone.unit_label(unit)}')

    def restore_volume(self, name, volume, body, operator):
        """POST /api/v1/libraries/{name}/volumes/{volume}/restore: a tape that
        was returned to scratch by mistake, back from quarantine, in any
        library (per_drive_restore).  Its image is read whole before anybody
        waits for the volume."""
        config, store = self._rollback_target(name, volume)
        if (not {'folder'} <= set(body) <= {'folder', 'newer_image'}
                or not isinstance(body['folder'], str)
                or not isinstance(body.get('newer_image'), (str, type(None)))
                or not re.fullmatch(r'[0-9a-f]{64}', body.get('newer_image') or '0' * 64)):
            raise ApiError(400, 'The body is {"folder": the folder of quarantine to take back} and, '
                                'when the volume was written since, "newer_image": the SHA-256 of '
                                'the image that goes to quarantine in its turn, 64 hex')
        if not operator:
            raise ApiError(400, 'The operator that asks for it is needed (X-ETAPE-Operator)')
        directory, catalog = config.tape_directory, store.catalog
        alone = bool(getattr(config, 'standalone', False))

        def taken():
            return self._closing or catalog.held(volume) or catalog.holder(volume) is not None

        def refused(exc):
            return ApiError(exc.status, exc.message, details=exc.details)
        zos = None
        try:
            with self._one_view(name, volume):
                why = self._not_restorable(store, volume,
                                           per_drive_restore.pending(directory, volume))
                if why is not None:
                    raise ApiError(409, why)
                prepared = per_drive_restore.prepare(directory, volume, body['folder'], taken)
                if isinstance(prepared[0], per_drive_restore.Kept):
                    zos = prepared[0].told(
                        self._names_of(volume), alone, config.drive_type,
                        body.get('newer_image') is not None or per_drive_restore.used_later(
                            directory, volume, body['folder']))['zos']
        except per_drive_release.ReleaseRefused as exc:
            raise refused(exc) from exc
        except EvidenceAborted as exc:
            raise ApiError(409, f'Volume {volume} was taken while it was read: ask again') from exc
        except (RecoveryRequired, OSError, ValueError) as exc:
            raise ApiError(409, f'Volume {volume} was not taken back, and nothing changed: '
                                f'{exc}') from exc
        with self._write_lock:
            if store.buffered(volume) or not catalog.hold_retained(volume):
                raise ApiError(409, f'Volume {volume} is mounted, held or its session still '
                                    'lives')
            record = None
            try:
                self._not_viewed(name, volume)
                if per_drive_restore.pending(directory, volume) is None and store.retains(volume):
                    raise ApiError(409, f'Volume {volume} is retained by the server: it is not '
                                        'scratch')
                record = per_drive_restore.restore(
                    directory, volume, prepared, getattr(store, 'scratch', None), operator,
                    newer=body.get('newer_image'))
            except per_drive_restore.HalfWay as exc:
                catalog.retain(volume)
                raise ApiError(500, str(exc)) from exc
            except per_drive_release.ReleaseRefused as exc:
                raise refused(exc) from exc
            except fence.Fenced:
                raise
            except (RecoveryRequired, OSError, ValueError) as exc:
                raise ApiError(409, f'Volume {volume} was not taken back, and nothing changed: '
                                    f'{exc}') from exc
            finally:
                catalog.end_retained(volume, record is not None)
            monitor = getattr(store, 'retained_monitor', None)
            if monitor is not None:
                monitor.forget(volume)
        agent = self._agent(config, store)
        agent.returned(volume)
        logging.warning('ETAPE volume %s of %s is back from quarantine by order of %s (%s; what it '
                        'was, in %s)', volume, name, operator, record['folder'],
                        record['quarantine'])
        self._supply_changed(name)                          # D156: a stand-alone one's
        return 200, {'library': name, 'volume': volume, 'restored': True, 'status': 'PRIVATE',
                     'folder': record['folder'], 'where': record['where'],
                     'image': {key: record['image'][key] for key in per_drive_restore.IMAGE},
                     'quarantine': record['quarantine'], 'resumed': record.get('resumed', False),
                     'standalone': alone, 'rmm_agent': agent.enabled, 'zos': zos}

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
        saved = None if config is not None else self._find(_read(self.config_path), name)[1]
        drive_type = config.drive_type if saved is None else saved.get('drive_type')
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
        folder = config.tape_directory if saved is None else self._look_at(
            name, saved.get('tape_directory'), saved.get('storage'))[0]
        counts = {}

        def update(data):
            _, entry = self._find(data, name)
            entry['volumes'] = list(entry['volumes']) + [span]
            if media in ('ECCST', 'EHPCT'):
                entry.setdefault('media', {}).setdefault(media, []).append(span)

        def images(_):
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

        if 'storage' in body:
            self._served(name)                      # 503: what its folder is cannot be asked
            _, saved = self._find(_read(self.config_path), name)
            self._look_at(name, saved.get('tape_directory'), body['storage'])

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
        self._change(update)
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
        plain = urlsplit(path).path
        with self._gate:
            if self._closing:
                raise ApiError(503, 'THE SERVER IS STOPPING')
            self._busy += 1
            self._inside[threading.get_ident()] = method, plain, time.monotonic()
        try:
            # Design 187: after it is noted above, which who ends looks at last.
            if (method != 'GET' and plain != DRAIN_PATH and self.planned is not None
                    and self.planned.ending):
                raise ApiError(503, ENDING)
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
                self._inside.pop(threading.get_ident(), None)
                self._gate.notify_all()

    def _dispatch(self, method, path, authorization, body, operator, client, background=False):
        self.refusals.tick()                    # D133: a window that has ended
        url = urlsplit(path)
        parts = _segments(url.path)
        if parts == ['metrics']:
            parts = ['api', 'v1', 'metrics']            # 175.3: where a monitor asks for it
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
        if resource == ['metrics'] and method == 'GET' and self.metrics.opens(authorization):
            return self.metrics.page()      # before the users: their folder may not answer
        # 76.5: who asks, then what the route needs, before anything runs.
        principal, credential = self._principal(authorization, operator, method, url.path, client,
                                                touch=not (background and method == 'GET'))
        need = route_permission(method, resource)
        if need is None:
            raise ApiError(405 if method != 'GET' and resource and resource[0] in
                           ('libraries', 'users', 'peers', 'cloud', 'alerts') else 404,
                           'Unknown path')
        if principal.change and (method, tuple(resource)) not in BEFORE_THE_CHANGE:
            message = ('The password has to be changed first (POST /api/v1/me/password): '
                       + ('somebody else set it' if principal.change == 'given' else 'it is too old'))
            self.refusals.refused(dict(operator=principal.name, client=client or '-', method=method,
                                       path=url.path, request=None, status=403,
                                       result={'error': message}))
            raise ApiError(403, message, details={'change_password': principal.change})
        if need != SELF and not principal.can(need):
            message = f'Not allowed: the permission {need} is needed'
            if principal.kind != 'token':
                self._journal(dict(operator=principal.name, key=principal.key,
                                   client=client or '-', method=method, path=url.path,
                                   request=None, status=403, result={'error': message}))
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
                                  principal.key, client)
        if resource == ['me']:
            return self.me(principal)
        if resource == ['users']:
            return self.users_list()
        if len(resource) == 3 and resource[0] == 'users' and resource[2] == 'keys':
            return self.user_keys(resource[1])
        if resource == ['peers']:
            peers = self.peers.list()
            return {'count': len(peers), 'peers': peers}
        if resource in (['admin-log'], ['audit']):
            what = 'audit' if resource == ['audit'] else 'changes'
            page = (self.audit if what == 'audit' else self.changes)(query)
            self._note_look(what, url.path, query, principal, operator, client)
            return page
        if resource[-1] == 'usage':                             # design 190
            return self.usage(query, file=resource[0] == 'export')
        if resource[0] == 'export':
            return self.export(resource[1], url.path, query, principal, operator, client)
        if resource == ['status']:
            return self.status()
        if resource == ['metrics']:
            return self.metrics.page()
        if resource == ['openapi.json']:
            return document(ROUTES, product_version())
        if resource == ['alerts']:
            return self._alerts().view()
        if resource == ['ha']:
            return self.ha_live()                       # design 103 (S4)
        if resource == ['server', 'drain']:
            return self._planned().describe(principal.can('audit.read'))        # design 187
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
        if len(resource) == 3 and resource[0] == 'libraries' and resource[2] == 'quarantine':
            return self.quarantine(resource[1], query)                  # design 188
        if (len(resource) == 5 and resource[0] == 'libraries' and resource[2] == 'volumes'
                and resource[4] == 'restore'):
            return self.view_restore(resource[1], resource[3])
        if resource == ['retained']:
            return self.retained()
        if resource == ['config']:
            return self.saved_config()                          # 74d
        if resource == ['setup']:
            return self.setup_files()
        if resource == ['cloud']:
            return self.cloud()                                 # design 146
        if resource == ['units']:                               # design 190, from here on
            return self.units(principal.can('audit.read'))
        if resource == ['volumes']:
            return self.search_volumes(query)
        if resource[0] == 'volumes':
            return self.volume_card(resource[1], principal.can('audit.read'))
        if len(resource) == 3 and resource[2] == 'totals':
            return self.library_totals(resource[1], query)
        raise ApiError(404, 'Unknown path')

    # -- the web (74b) ---------------------------------------------------------
    def ui_file(self, path, encodings=None):
        """(status, headers, bytes) of a file of the built web under /ui/; a
        path with no dot is the app's own route: index.html.  encodings: the
        Accept-Encoding fields of the request.  Only these files go in gzip,
        never an answer of the API, which may have a secret beside what the
        client sent."""
        if self.web is None:
            raise ApiError(404, NOT_BUILT)
        try:
            found = self.web.get(unquote(urlsplit(path).path)[len('/ui'):].lstrip('/'))
        except WebNotServed as exc:
            raise ApiError(404, str(exc)) from exc
        if found is None:
            raise ApiError(404, 'Unknown path')
        name, data, packed = found
        name = PurePosixPath(name)
        kind = UI_TYPES.get(name.suffix.lower(), 'application/octet-stream')
        # Vite names its assets by content: they never change under a name.
        immutable = name.parent.name == 'assets' and name.name != 'index.html'
        cache = 'public, max-age=31536000, immutable' if immutable else 'no-store'
        headers = [('Content-Type', kind), ('Cache-Control', cache)]
        if packed is not None:
            headers.append(('Vary', 'Accept-Encoding'))
            if takes_gzip(encodings):
                headers.append(('Content-Encoding', 'gzip'))
                data = packed
        return 200, headers, data

    def _recorded(self, method, path, resource, body, operator, key, client):
        """74c: a change, recorded with who asked and the answer.  Refused
        (nothing changed) when the journal cannot be written or the operator
        name is not one."""
        if operator is not None and not OPERATOR.fullmatch(operator):
            raise ApiError(400, OPERATOR_NAME)
        self._journal_first()
        entry = dict(operator=operator or '-', key=key, client=client or '-', method=method,
                     path=path, request=_shorten(_redacted(body)))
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
        in.  D270, SEC-01: nor does one that had users and has none now, nor
        one whose configuration forbids the token, nor (76.7) one that listens
        beyond the loopback; 503, with what to do."""
        if self.users is None:
            raise ApiError(503, self._unread)
        try:
            some = self.users.has_users()
        except DatabaseAway:
            some = self.users.some
            if some is None:
                raise
        if some:
            self._mark()
            return 'users'
        if self._had():
            raise ApiError(503, USERS_GONE)
        if not self.security.single_key:
            raise ApiError(503, NO_SINGLE_KEY)
        if self.host != '127.0.0.1':
            raise ApiError(503, NOT_FROM_OUTSIDE)
        return 'token'

    def users_lost(self):
        """D270: why nobody signs in until somebody mends it, as it was last
        seen (the alert's: it looks at no folder): 'unread', their file is
        damaged or was not opened at the start; 'gone', the server had users and
        has none now.  False, neither; None, not known."""
        if self.users is None or self.users.damaged:
            return 'unread'
        if self.users.some is None or self._had_users is None:
            return None
        return 'gone' if self._had_users and not self.users.some else False

    def _had(self):
        """Whether the mark is there, looked at once: who removes it to go
        back to the single key starts the server again."""
        if self._had_users is None:
            self._had_users = self._in_first(self._first, lambda: reading.present(self._marker))
        return self._had_users

    def _mark(self):
        """Leaves the mark of a server with users.  If it cannot, it is said
        and tried again later: nobody is kept out for that."""
        if self._had_users or time.monotonic() < self._mark_after or not fence.permitted():
            return
        self._mark_after = time.monotonic() + MARK_AGAIN
        try:
            self._first.run(lambda: reading.present(self._marker)
                            or fence.write_atomic(self._marker, MARKER_TEXT))
        except (NotNow, OSError) as exc:
            logging.warning('ETAPE management API: the mark that this server has users was not '
                            'written (%s: %s)', self._marker, exc)
            return
        self._had_users = True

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
            session, principal = self._password(name, body.get('password'), client)
        except DatabaseAway:
            raise
        except AuthError as exc:
            # D133 (#407): a failed login, bounded as the other refusals.
            self.refusals.refused(dict(entry, status=exc.status, result={'error': exc.message}),
                                  user=entry['operator'] if entry['operator'] != '-' else None)
            raise ApiError(exc.status, exc.message, exc.retry_after, exc.lock,
                           hold=exc.hold) from exc
        self._journal(dict(entry, status=200, result={'login': 'ok'}))
        return {'session': session, **self.me(principal)}

    def _password(self, name, password, client):
        """users.login(), wherever a password is asked: a wrong one counts for
        the alert (SEC-05)."""
        try:
            return self.users.login(name, password, client)
        except AuthError as exc:
            if exc.status in (401, 423):
                self.login_failures.note(client or '-')
            raise

    def me(self, principal):
        return {'user': principal.name, 'kind': principal.kind, 'mode': self.auth_mode(),
                'roles': sorted(principal.roles), 'permissions': sorted(principal.permissions),
                'change_password': principal.change,
                'min_password': self.security.passwords.min_length}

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
        entry = dict(operator=principal.name, key=principal.key, client=client or '-',
                     method='POST', path='/api/v1/me/password', request=None)
        self._journal_first()
        try:
            session, _ = self._password(principal.name, body.get('current'), client)
            self.users.logout(session)
            if body.get('new') == body.get('current'):
                raise AuthError(400, 'The new password is the one it had')
            self.users.set_password(principal.name, body.get('new'))
        except AuthError as exc:
            self._journal(dict(entry, status=exc.status, result={'error': exc.message}))
            raise ApiError(exc.status, exc.message, exc.retry_after, exc.lock) from exc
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
        entry = dict(operator=principal.name, key=principal.key, client=client or '-',
                     method=method, path=path)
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
                    proof, _ = self._password(principal.name, body.get('password'), client)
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
            raise ApiError(exc.status, exc.message, exc.retry_after, exc.lock) from exc
        raise ApiError(404, 'Unknown path')

    def users_list(self):
        if self.auth_mode() != 'users':
            raise ApiError(409, 'No users yet: the first is made with tools/etape_users.py')
        users = self.users.users()
        return {'count': len(users), 'users': users}

    def create_user(self, body):
        """POST /api/v1/users {name, password, roles}.  The first user is
        made on the server's machine (tools/etape_users.py), never here.  The
        user changes that password at its first entrance (SEC-04)."""
        if self.auth_mode() != 'users':
            raise ApiError(409, 'No users yet: the first is made with tools/etape_users.py')
        name = check_name(body.get('name'))
        self.users.create_user(name, body.get('password'), body.get('roles'), given=True)
        return 201, {'user': name, 'roles': sorted(check_roles(body.get('roles')))}

    def user_keys(self, name):
        """GET /api/v1/users/{name}/keys (SEC-11): when each was last used, to
        know which one nobody needs any more; never a key."""
        try:
            keys = self.users.keys_of(name)
        except DatabaseAway:
            raise
        except AuthError as exc:
            raise ApiError(exc.status, exc.message) from exc
        return {'count': len(keys), 'keys': keys}

    def patch_user(self, name, body, operator=None):
        """PATCH /api/v1/users/{name} {roles, active, password, unlock,
        revoke_keys}.  The last active security administrator is kept.  A
        password that the operator sets for another is changed at that user's
        next entrance (SEC-04)."""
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
            check_password(body['password'], name, self.users.rules)
        losing = body.get('active') is False or (roles is not None and SECURITY_ROLE not in roles)
        with self._users_lock:                  # two at once would each see the other one
            if losing and not self.users.security_administrators(besides=name):
                raise ApiError(409, f'{name} is the last active {SECURITY_ROLE}')
            if roles is not None:
                self.users.set_roles(name, roles)
            if 'active' in body:
                self.users.set_active(name, body['active'])
        if 'password' in body:
            self.users.set_password(name, body['password'], given=name != operator)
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

    def journal_later(self, entry):
        """A line of what the server did by itself; it waits for nothing."""
        self._lines.put(entry, wait=False)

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

    def _planned(self):
        """Design 187: the planned ends of this server."""
        if self.ha is not None:
            raise ApiError(409, 'This server is an HA node: its drain is POST /api/v1/ha/drain')
        if self.planned is None:
            raise ApiError(503, STARTING)
        return self.planned

    def _planned_write(self, method, body, operator):
        planned = self._planned()
        try:
            if method == 'DELETE':
                return planned.cancel(operator)
            return 202, planned.order(body, operator)
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        except DrainRefused as exc:
            raise ApiError(409, str(exc)) from exc

    def _write(self, method, resource, body, operator=None):
        if resource == ['server', 'drain']:
            return self._planned_write(method, body, operator)
        if resource[:1] == ['ha']:
            return self._ha_write(resource, {} if body is None else body)   # design 103 S5
        cloud_order = method == 'POST' and (
            resource[:1] == ['cloud'] or len(resource) == 5 and resource[4] in CLOUD_ORDERS)
        if (method == 'POST' and (cloud_order or len(resource) == 5
                                  and resource[4] in ('scratch', 'verify'))
                and body in (None, {})):
            body = {}                   # design 69: a return to scratch may have none (100: verify)
        if method in ('POST', 'PATCH') and not isinstance(body, dict):
            raise ApiError(400, 'The body is a JSON object')
        if isinstance(body, dict) and 'cloud' in body:
            raise ApiError(400, CLOUD_IN_FILE)              # design 146.2: never written here
        for name in ('metrics', 'alerts', 'security'):
            if isinstance(body, dict) and name in body:
                raise ApiError(400, SERVER_IN_FILE.format(name))        # design 175.6
        if resource == ['alerts', 'test']:
            return self.test_alert(body)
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
                    return self.patch_user(resource[1], body, operator)
                if method == 'DELETE' and len(resource) == 4 and resource[2] == 'keys':
                    self.users.revoke_key(resource[1], resource[3])         # SEC-11
                    return {'revoked': resource[3]}
            except AuthError as exc:
                raise ApiError(exc.status, exc.message) from exc
        if method == 'POST' and resource == ['libraries']:
            return self.create_library(body)
        if len(resource) == 3 and resource[0] == 'libraries' and resource[2] == 'volumes' \
                and method == 'POST':
            return self.add_volumes(resource[1], body)
        if (len(resource) == 5 and resource[0] == 'libraries' and resource[2] == 'volumes'
                and resource[4] == 'scratch' and method == 'POST'):
            return self.scratch_standalone_volume(resource[1], resource[3], body)   # design 69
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
        if (len(resource) == 5 and resource[0] == 'libraries' and resource[2] == 'volumes'
                and resource[4] == 'restore' and method == 'POST'):
            return self.restore_volume(resource[1], resource[3], body, operator)     # design 188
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
                if status == 500:
                    api.errors.note()
                if isinstance(body, export.Download):
                    self._send(body)
                    return
                if isinstance(body, bytes):     # the page of the metrics, or a file (190)
                    self.answer_with(status, list(getattr(body, 'headers', METRICS_HEADERS)), body)
                    return
                headers = [('Content-Type', 'application/json'), ('Cache-Control', 'no-store')]
                if retry_after:
                    headers.append(('Retry-After', str(int(retry_after))))
                peer = self._peer()
                if peer:
                    headers += [('Access-Control-Allow-Origin', peer), ('Vary', 'Origin')]
                self.answer_with(status, headers, json.dumps(body).encode('utf-8'))

            def _send(self, made):
                """A download, and what became of it.  Its answer began: an
                error can only cut it."""
                why = 'failed'
                try:
                    headers, peer = made.headers(), self._peer()
                    if peer:
                        headers += [('Access-Control-Allow-Origin', peer), ('Vary', 'Origin'),
                                    ('Access-Control-Expose-Headers',
                                     f'Content-Disposition, {export.AWAY_HEADER}')]
                    self.answer_by_pieces(200, headers, made.pieces(), api.stopping)
                    why = None
                except (ClientGone, export.Stopped):
                    why = 'the server stopped' if api.stopping() else 'the client went away'
                except ApiError as exc:
                    logging.warning('ETAPE management API: the download of %s stopped: %s',
                                    made.name, exc.message)
                except Exception:
                    logging.exception('ETAPE management API: the download of %s failed', made.name)
                finally:
                    self.close_connection = True
                    made.close(why)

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
                    if exc.hold:
                        self.server.hold(exc.hold)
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
                    status, headers, data = api.ui_file(
                        self.path, self.headers.get_all('Accept-Encoding'))
                except ApiError as exc:
                    self._answer(exc.status, {'error': exc.message})
                    return
                except Exception:
                    logging.exception('ETAPE web: GET %s failed', self.path)
                    self._answer(500, {'error': 'Internal error'})
                    return
                self.answer_with(status, headers + [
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
