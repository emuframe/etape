"""ETP2 listener: explicit library configuration, one selector owner, a socket per unit.

One listener for every library of the configuration (schema 2);
each library opens its own store and services, a router binds each HELO."""
import argparse
from contextlib import ExitStack
from dataclasses import replace
import errno
from functools import partial
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
import logging

from per_drive_alerts import Alerts
from per_drive_awaited import AwaitedLibrary
from per_drive_config import FolderUnreached, load_server_configuration, nested
from per_drive_diskspace import DiskSpaceMonitor
from per_drive_scratchsupply import ScratchSupplyMonitor
from per_drive_drain import Admission, Drain
from per_drive_api import AdminJournal, ManagementApi, audit_lines
from per_drive_bounded import ended_within
import per_drive_certs as certs
import per_drive_lab
import per_drive_logging
import per_drive_cloudstate
import per_drive_cutorder
import per_drive_fence
import per_drive_reading as reading
from per_drive_cloudconfig import CredentialSource
from per_drive_ownership import FolderLock, folder_lock_held
from per_drive_opener import LibraryOpener, LibraryOpeners, wait_for_first
from per_drive_process import (FolderHeld, StartRefused, apply_umask, cap_for_select,
                               check_sessions, parse_umask, raise_open_file_limit, stop_on_signals)
from per_drive_ha import (EXIT_NOT_HOLDER, TEST_HOLD_START, Holder, HaRefused, LeaseHeld,
                          NotTheHolder, OwnedFileGuard, check_unleased, emit_json, exit_now,
                          parse_takeover, still_running, still_unleased)
from per_drive_lease import LeaseError, MAX_EPOCH, check_node
from per_drive_library import LibraryRouter
from per_drive_owner import Claim, NodeClaim, Taken, end_process, left, who_holds
from per_drive_loopback import DriveSocketServer, _loopback as on_loopback, session_bound
from per_drive_meter import Meters
from per_drive_planned import DROPPED, PlannedEnd, supervised
from per_drive_policy import describe_devices
from per_drive_store import PerDriveStore
from per_drive_tier import CloudTier
from per_drive_version import product_version
from per_drive_events import RequestEvents
from per_drive_retained import RetainedMonitor
from per_drive_audit import AuditJournal
from per_drive_remount import RemountGuard
from per_drive_rmmflow import RmmAgent
from per_drive_replacement import HotReplacement, replace_approved
from per_drive_rollback import close_open
from per_drive_layout import LayoutConflict, check as check_layout, state_path
from per_drive_scratchsync import ScratchMaintenance, finish_reclaims, open_state
from per_drive_service import test_count_skews, test_refusals
from per_drive_scrub import ImageScrub, LibraryScrub, forget_mismatches
from per_drive_storeid import store_identity
from per_drive_standalone import finish_returns, open_catalog
from per_drive_startup import recover_ledgers
import per_drive_storage
import per_drive_tls
import per_drive_durability
import per_drive_evidence
from per_drive_uses import Uses
from per_drive_quarantine import QuarantineMonitor
import per_drive_restore
import tcp_keepalive


# Seconds for every close of a stop together.  With STOP_WAIT of the sessions
# (per_drive_loopback) it is under the 120 s after which a service manager
# kills the server.
CLOSE_WAIT = 45.0


def close_services(services, used=0.0):
    """Close them (None: there is not one), in this order and in a thread of
    their own.  Each has a bound for its threads and none for what it writes
    last, in a folder that may not take it: False, and a line, when one is
    still closing after CLOSE_WAIT (used: the seconds of it that have gone).
    What a close raised is raised once the others are closed."""
    failed, doing = [], []

    def close():
        for service in services:
            if service is not None:
                doing[:] = [type(service).__name__]
                try:
                    service.close()
                except BaseException as exc:
                    failed.append(exc)
    thread = threading.Thread(target=close, name='etape-stop', daemon=True)
    thread.start()
    thread.join(max(0.0, CLOSE_WAIT - used))
    if thread.is_alive():
        logging.error('ETAPE SERVER STOPS WITH %s STILL CLOSING AFTER %g S: ITS FOLDER DOES NOT '
                      'ANSWER; WHAT IT HAD TO SAVE IS MADE AGAIN BY THE NEXT START', *doing,
                      CLOSE_WAIT)
        return False
    if failed:
        raise failed[0]
    return True


def end_openers(openers, kind, exc, trace):
    """Design 176.2: the end of a server, or of a start that failed, whose
    libraries are being opened (ExitStack.push).  One that hangs in its folder
    would keep the interpreter's end waiting for its threads."""
    openers.close()
    if exc is not None and openers.stuck():
        if isinstance(exc, StartRefused):
            exit_now(not_started(exc), [])
        if isinstance(exc, LeaseHeld):
            exit_now(lease_held(exc), [])
        exit_now(1, [('log', f'ETAPE ERROR: SERVER NOT STARTED: {kind.__name__}: {exc}')])


# Seconds for what a stop that leaves work behind does with the libraries that
# have none (let_go): their last writes, and then their locks.
LAST_WAIT, LOCK_WAIT = 4.0, 2.0
# And for the last record of a folder in a stop with nothing else waiting: its
# disks may have to wake up.
IDLE_WAIT = 20.0


def let_go(libraries, stuck):
    """D213: a thread that writes in a folder that does not answer may keep
    the process, and with it every open file, long after its end (Linux: until
    the file server answers).  So the folder locks of the others are let go
    before it: libraries, {name: (its services, its Claim or None, its
    store)}; stuck, the names of those whose sessions did not end.  The names
    let go: one whose folder does not answer to its last writes, or with a call
    in course, is not."""
    ready = []

    def last(name):
        services, claim, _ = libraries[name]
        for service in services:                # those behind the one that waits
            if still_running([service]):
                service.close()
        if not still_running(services) and (claim is None or claim.release()):
            ready.append(name)
    ended_within(LAST_WAIT, {name: partial(last, name) for name in libraries
                             if name not in stuck})
    # Whoever takes them now is alone: what still runs here writes no more.
    per_drive_fence.trip('THE SERVER ENDED AND LET GO ITS FOLDERS')
    return ended_within(LOCK_WAIT, {name: libraries[name][2].close for name in list(ready)})


def held_text(gone, held, linux=sys.platform == 'linux'):
    """The operator's line for let_go; held: [(name, folder, Storage)]."""
    def until(storage):
        if not linux:
            return ''
        return (' UNTIL ITS FILE SERVER ANSWERS' if storage.kind == per_drive_storage.NETWORK
                else ' UNTIL IT ANSWERS')
    return ('ETAPE SERVER ENDS WITH WORK IN A FOLDER THAT DOES NOT ANSWER.  LET GO: '
            f'{" ".join(gone) or "NONE"}.  STILL HELD: '
            + ('; '.join(f'{name} ({folder}){until(storage)}' for name, folder, storage in held)
               or 'NONE')
            + ('.  A SERVER WHOSE CONFIGURATION LEAVES THESE OUT CAN SERVE THE OTHERS NOW'
               if gone and held else ''))


def open_diagnostic_events(path):
    if not path:
        return None
    try:
        return RequestEvents(path)
    except Exception as exc:
        # Optional diagnostics cannot prevent normal tape service startup.
        # Do not retry, truncate an existing file or expose its contents.
        print(json.dumps({'diagnostic_events': {'enabled': False,
                          'initialization_error': type(exc).__name__}}), flush=True)
        return None


MAX_INSTANCE_NAME = 64


def instance_name(text):
    """What the server is called where there are several (design 175.3)."""
    if not text.strip() or not text.isprintable() or len(text) > MAX_INSTANCE_NAME:
        raise argparse.ArgumentTypeError(f'1 to {MAX_INSTANCE_NAME} printable characters')
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('configuration')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=3490)
    parser.add_argument('--request-timeout', type=float, default=10.0)
    # D41 (issue #233): a request being received ends after this many
    # seconds without a byte (renewed by each chunk): the tape's MIH.
    parser.add_argument('--frame-timeout', type=float, default=180.0)
    parser.add_argument('--diagnostic-events', help='New bounded JSONL file; no tape payload')
    parser.add_argument('--api-port', type=int, default=None,
                        help=('the management API on --api-host at this port '
                              '(3495 is the one the tools ask; 0 any free port); absent, no API'))
    parser.add_argument('--api-host', default='127.0.0.1',
                        help=('another address only with --api-tls-cert/--api-tls-key '
                              'and users (tools/etape_users.py)'))
    parser.add_argument('--api-tls-cert', help='the API over HTTPS: certificate (PEM)')
    parser.add_argument('--api-tls-key', help='its private key (PEM)')
    # Design 114: the ETP2 port over TLS (AT-TLS in z/OS), for the systems
    # whose "tls" says so; the files are this machine's, as the API's.
    parser.add_argument('--etp2-tls-cert', metavar='PEM',
                        help=('the ETP2 port over TLS, for the systems with "tls" in the '
                              'configuration: the certificate of this server, with its chain'))
    parser.add_argument('--etp2-tls-key', metavar='PEM', help='its private key')
    parser.add_argument('--etp2-tls-client-ca', metavar='PEM',
                        help='the CAs that sign the certificates of the z/OS systems')
    parser.add_argument('--ui-dir', default=str(Path(__file__).resolve().parents[1] / 'web' / 'dist'),
                        help=('the built web (npm run build in web/), served by the '
                              'API at /ui/ (default: web/dist of the repository); with no '
                              'index.html there, /ui/ answers 404'))
    parser.add_argument('--instance-name', type=instance_name,
                        default=socket.gethostname()[:MAX_INSTANCE_NAME] or 'etape-server',
                        help=('what the metrics, the alerts and /api/v1/status call this server, '
                              f'1 to {MAX_INSTANCE_NAME} printable characters (default: the name '
                              'of the machine)'))
    parser.add_argument('--retained-file',
                        help=('JSON file of the volumes this server retains, which its '
                              'RMM agent reads (default: '
                              '<tape directory>/etape-state/.etape-retained.json)'))
    parser.add_argument('--keepalive', default='30,10,6',
                        help=('TCP keepalive of each accepted connection, '
                              'IDLE,INTERVAL,COUNT in seconds/probes, or off '
                              '(default 30,10,6: a dead peer in ~90 s; on Linux '
                              '--retransmit, unless it is off, counts instead of COUNT)'))
    parser.add_argument('--retransmit', default=str(tcp_keepalive.RETRANSMIT_DEFAULT),
                        help=('seconds unacknowledged data is retransmitted '
                              'before a connection fails (TCP_USER_TIMEOUT or '
                              'TCP_MAXRT), or off (the system\'s)'))
    parser.add_argument('--door-preamble', action='store_true',
                        help=('z/OS comes through a door (per_drive_door) '
                              'that opens each stream with the client\'s address; taken '
                              'from the loopback only'))
    # Design 103 phase 2, step S3 (HA2_DESIGN 1.4): with "ha" in the
    # configuration, and only then, the three are required.
    parser.add_argument('--node', help=('with "ha": this node\'s name, 1-8 of '
                                        'A-Z 0-9'))
    parser.add_argument('--node-dir', help=('with "ha": the node\'s LOCAL folder '
                                            '(its id and server.lock)'))
    parser.add_argument('--ha-acquire', type=int, metavar='EPOCH',
                        help=('with "ha": the epoch this server creates; exit 75 '
                              'when it exists or another node holds the one before'))
    # Design 103 phase 2, step S4 (HA2_DESIGN 1.4, 3.1): what the node's
    # supervisor (per_drive_node.py) gives its child; only with "ha".
    parser.add_argument('--ha-door', metavar='HOST:PORT', default='',
                        help=('with "ha": the node\'s door for the other nodes '
                              '(its --advertise), written in the epoch record'))
    parser.add_argument('--ha-api', metavar='URL', default='',
                        help='with "ha": the node\'s HA API, written in the record')
    parser.add_argument('--watch-parent', action='store_true',
                        help=('with "ha": stdin is a pipe from the node\'s '
                              'supervisor, one JSON command a line (drain, release); '
                              'when it closes (the node is gone) the server stops'))
    # Design 103 phase 2, step S6 (HA2_DESIGN 4.1): the node gives it to the
    # child it starts for an operator's take-over; only with "ha".
    parser.add_argument('--ha-takeover', metavar='JSON',
                        help=('with "ha": an operator\'s take-over, as the node\'s '
                              'checks left it (the previous epoch, its node_id and counter, '
                              'the operator, powered_off, fenced, silence)'))
    # D132 (#406): the files the server makes, 0600 (folders 0700) by
    # default; 027 lets a group read them (a backup account).  POSIX only.
    parser.add_argument('--umask', default='077',
                        help=('the umask of the files the server creates (POSIX), octal; '
                              'default 077 (owner only); 027 lets the group read'))
    # B2 (operations): the log (per_drive_logging); also the configuration's
    # "logging", each option given here winning over it.
    parser.add_argument('--log-level', type=str.upper, choices=per_drive_logging.LEVELS,
                        help='the lowest level logged (default INFO)')
    parser.add_argument('--log-file',
                        help=('the log appended to this file instead of the standard error '
                              '(its folder must exist); the JSON events stay on the standard '
                              'output'))
    parser.add_argument('--log-max-bytes', type=int,
                        help=(f'rotate the log file at this size (FILE.1, FILE.2...); 0 never '
                              f'(default), else at least {per_drive_logging.MIN_ROTATE}'))
    parser.add_argument('--log-backups', type=int,
                        help=(f'rotated log files kept, 1-{per_drive_logging.MAX_BACKUPS} '
                              f'(default {per_drive_logging.DEFAULT_BACKUPS})'))
    args = parser.parse_args()
    try:
        args.keepalive = tcp_keepalive.parse(args.keepalive)
        args.retransmit = tcp_keepalive.parse_retransmit(args.retransmit)
        args.umask = parse_umask(args.umask)
        args.log = per_drive_logging.settings(args.log_level, args.log_file, args.log_max_bytes,
                                              args.log_backups)
    except ValueError as exc:
        parser.error(str(exc))
    # D132: before any file is made.  D130 (#404): the open files.
    apply_umask(args.umask)
    # B2: the log of the command line, before anything is logged (the
    # configuration's "logging", if any, once it is read).
    started_log = start_logging(args.log)
    if started_log is not None:
        return started_log
    open_files = raise_open_file_limit()
    if open_files is not None:
        print(json.dumps({'event': 'open_files', **open_files}), flush=True)
    # Review REV6-1118, P2-7: the lab's switches, on or ignored, said.
    for line in per_drive_lab.warnings():
        logging.warning('%s', line)
    if not 0 <= args.port <= 65535 or not 0 < args.request_timeout <= 300:
        parser.error('Invalid port or request timeout')
    if not 0 < args.frame_timeout <= 3600:
        parser.error('Invalid frame timeout')
    if args.api_port is not None and not 0 <= args.api_port <= 65535:
        parser.error('Invalid API port')
    # Review REV6-1118, P2-4: a mistake in the configuration is one line
    # that names the file and what is wrong, and exit status 2.
    try:
        configuration_path = Path(args.configuration).resolve(strict=True)
        server_config = load_server_configuration(configuration_path, start=True)
    except FolderUnreached as exc:
        return start_error(str(exc), EXIT_PASSING)
    except (ValueError, OSError) as exc:
        if isinstance(exc, OSError) and reading.passing(exc, args.configuration):
            return start_error(f'THE CONFIGURATION {args.configuration} CANNOT BE READ NOW: '
                               f'{exc.strerror or exc}', EXIT_PASSING)
        return configuration_error(args.configuration, exc)
    # B2: the command line's log options over the configuration's.
    try:
        chosen = args.log.over(server_config.logging).check()
    except ValueError as exc:
        parser.error(str(exc))
    if chosen != args.log:
        started_log = start_logging(chosen)
        if started_log is not None:
            return started_log
    try:
        # D130 (#404): the sessions of every configuration against what this
        # process can hold (before any library is opened).
        args.sessions = check_sessions(*session_counts(server_config))
        args.etp2_tls = etp2_tls_files(args, server_config)
    except StartRefused as exc:
        return start_error(str(exc))
    except ValueError as exc:
        return configuration_error(args.configuration, exc)
    ha_args = (args.node, args.node_dir, args.ha_acquire)
    if server_config.ha is None:
        if any(value is not None for value in ha_args):
            parser.error('--node, --node-dir and --ha-acquire need "ha" in the configuration')
        if args.ha_door or args.ha_api or args.watch_parent or args.ha_takeover is not None:
            parser.error('--ha-door, --ha-api, --watch-parent and --ha-takeover need "ha" in the '
                         'configuration')
    else:
        if args.ha_door and not _endpoint_text(args.ha_door):
            parser.error(f'--ha-door {args.ha_door!r} is not HOST:PORT')
        if not args.ha_api.isascii() or len(args.ha_api) > 200:
            parser.error('--ha-api is an ASCII URL of 200 characters at most')
        if any(value is None for value in ha_args):
            parser.error(HA_ONLY_A_NODE)
        try:
            check_node(args.node)
        except LeaseError as exc:
            parser.error(str(exc))
        if not 1 <= args.ha_acquire <= MAX_EPOCH:
            parser.error(f'--ha-acquire is an epoch, 1-{MAX_EPOCH}')
        if args.ha_takeover is not None:
            try:
                args.ha_takeover = parse_takeover(args.ha_takeover)
            except ValueError as exc:
                parser.error(str(exc))
            if args.ha_acquire != args.ha_takeover['epoch'] + 1:
                parser.error('--ha-takeover names the epoch before --ha-acquire')
    libraries = list(server_config.libraries)
    holder, stop, waited, epochs = None, None, False, None
    if not libraries[0].found:
        # Design 176.1: the first library is on network storage, and nobody
        # has looked at its folder.  The others wait with it.
        stop = threading.Event()
        stop_on_signals(stop)
        try:
            first = wait_for_first(libraries[0], stop, emit_json)
        except StartRefused as exc:
            return not_started(exc)
        if first is None:
            return 0                        # it was told to stop, and it had nothing open
        libraries[0], waited = first
        if any(nested(libraries[0].tape_directory, other.tape_directory)
               for other in libraries[1:]):
            return configuration_error(args.configuration, ValueError(
                f'Library {libraries[0].name}: its folder is another library\'s'))
    if server_config.ha is not None:
        # Design 103 (S3): the epoch before any library is opened.
        per_drive_durability.set_ha_identity(True)          # HA2_DESIGN 4.2
        holder = Holder(server_config, args.node, args.node_dir, args.ha_acquire,
                        door=args.ha_door, api=args.ha_api, takeover=args.ha_takeover)
        try:
            holder.start()
        except NotTheHolder as exc:
            holder.close()
            print(json.dumps({'event': 'ha_not_holder', 'epoch': args.ha_acquire,
                              'node': args.node, 'reason': str(exc)}), flush=True)
            logging.error('ETAPE HA: NOT THE HOLDER OF EPOCH %d: %s', args.ha_acquire, exc)
            return EXIT_NOT_HOLDER
        except (LeaseError, HaRefused) as exc:
            holder.close()
            print(json.dumps({'event': 'ha_refused', 'epoch': args.ha_acquire,
                              'node': args.node, 'reason': str(exc)}), flush=True)
            logging.error('ETAPE HA: SERVER NOT STARTED: %s', exc)
            return 1
        except BaseException:
            holder.close()
            raise
    else:
        # Review of S3, F1: never beside a node that holds this store's
        # lease (no lease folder: nothing, no delay).  Before FolderLock
        # and the ledgers: nothing of the store is written.  Those that
        # nobody has looked at (design 176.2): their openers ask, and _serve
        # waits for all of them before it opens any library.
        try:
            epochs = check_unleased([config for config in libraries if config.found])
        except LeaseHeld as exc:
            return lease_held(exc)
        except OSError as exc:
            return not_started(lease_unknown(exc))
    try:
        result = _serve(args, configuration_path, server_config, holder, libraries, stop, waited,
                        epochs)
    except LeaseHeld as exc:
        return lease_held(exc)
    except StartRefused as exc:
        # P2-4: a folder another server holds, a port in use, a layout
        # conflict: one line, exit status 2 (nothing was served).
        return not_started(exc)
    if holder is not None:
        # After the orderly shutdown: RELEASED, the last write (exit 0), or
        # 76 when the permit had lapsed or a thread that could write still
        # runs (review of S3, F2; _serve noted them in holder.running).
        released = holder.release(holder.running)
        if released:
            return released
    return result


HA_ONLY_A_NODE = ('the configuration has "ha": the server starts only as a node, with --node, '
                  '--node-dir and --ha-acquire')
EXIT_CONFIGURATION = 2         # the service manager does not try again: a person has to look
EXIT_PASSING = 1                # it does


def configuration_error(path, exc):
    """Review REV6-1118, P2-4: 'ETAPE: CONFIGURATION ERROR: <file>: <what>'
    on stderr (and an event on stdout), never a traceback; exit status 2."""
    if isinstance(exc, json.JSONDecodeError):
        reason = f'not valid JSON: {exc.msg} at line {exc.lineno} column {exc.colno}'
    elif isinstance(exc, FileNotFoundError):
        missing = exc.filename or path

        def same(a, b):
            return os.path.normcase(os.path.abspath(str(a))) == \
                os.path.normcase(os.path.abspath(str(b)))
        reason = 'the file does not exist' if same(missing, path) else f'{missing} does not exist'
    elif isinstance(exc, OSError):
        reason = f'{exc.strerror or type(exc).__name__}' + (f': {exc.filename}'
                                                            if exc.filename else '')
    else:
        reason = str(exc)
    print(json.dumps({'event': 'configuration_error', 'file': str(path), 'reason': reason}),
          flush=True)
    print(f'ETAPE: CONFIGURATION ERROR: {path}: {reason}', file=sys.stderr, flush=True)
    return EXIT_CONFIGURATION


def etp2_tls_files(args, server_config):
    """Design 114.17: the three PEM files of the ETP2 port, looked at before
    any library is opened; None, and the port is in clear, when they are not
    given.  A system that asks for TLS without them is a mistake of the
    configuration (ValueError); files that do not serve, StartRefused."""
    files = (args.etp2_tls_cert, args.etp2_tls_key, args.etp2_tls_client_ca)
    asks = next((s for s in server_config.systems if s.tls != per_drive_tls.OFF), None)
    if args.door_preamble and (asks is not None or any(files)):
        raise StartRefused('TLS ON THE ETP2 PORT IS NOT SUPPORTED YET WITH HIGH AVAILABILITY: z/OS '
                           'COMES THROUGH A DOOR (--door-preamble), WHICH DOES NOT END IT.  TAKE '
                           'OUT "tls" OF THE SYSTEMS AND --etp2-tls-*')
    needs = ', '.join(per_drive_tls.OPTIONS[:2]) + f' and {per_drive_tls.OPTIONS[2]}'
    if asks is not None and not all(files):
        raise ValueError(f'system {asks.name}: "tls": "{asks.tls}" needs {needs}')
    if not any(files):
        return None
    if not all(files):
        raise StartRefused(f'ETP2 TLS: IT NEEDS THE THREE FILES: {needs}')
    try:
        per_drive_tls.load(files, time.time())
    except per_drive_tls.TlsFilesError as exc:
        raise StartRefused(f'ETP2 TLS: {exc}') from exc
    if asks is None:
        logging.warning('ETAPE WARNING: ETP2 TLS FILES GIVEN BUT NO SYSTEM USES TLS')
    # Who comes over TLS says which system it is: without names, in clear.
    return files if server_config.systems else None


def start_error(reason, status=EXIT_CONFIGURATION):
    """P2-4: the start refused for something that is not the file (the
    folder of another server, a port in use, the open files): one line."""
    print(json.dumps({'event': 'start_refused', 'reason': reason}), flush=True)
    print(f'ETAPE: SERVER NOT STARTED: {reason}', file=sys.stderr, flush=True)
    return status


def lease_held(held):
    """The status of a LeaseHeld, said."""
    print(json.dumps({'event': 'lease_held', 'library': held.library, 'epoch': held.epoch,
                      'node': held.node, 'reason': str(held)}), flush=True)
    logging.error('%s', held)
    return EXIT_NOT_HOLDER


def lease_unknown(exc):
    """The StartRefused of a folder that does not say whether a node holds its
    lease."""
    return StartRefused('WHETHER A NODE HOLDS THE LEASE OF THIS STORE IS NOT KNOWN: '
                        f'{exc.strerror or exc}', passing=True)


def not_started(refused):
    """The status of a StartRefused, said."""
    return start_error(str(refused), EXIT_PASSING if refused.passing else EXIT_CONFIGURATION)


def start_logging(chosen):
    """B2 (operations): the log settings applied; a log file that cannot
    be opened refuses the start (one line, exit status 2).  None: done."""
    try:
        per_drive_logging.configure(chosen)
    except OSError as exc:
        return start_error(f'CANNOT OPEN THE LOG FILE {chosen.file}: {exc.strerror or exc}')
    return None


def warn_of_addresses(server_config, host, door):
    """Design 182.7 (SEC-10-AVISO): whoever reaches the port and says the name
    of a system with no "addresses" is served as that system.  door: they come
    through one, which is where the others listen."""
    if not door and (host == 'localhost' or on_loopback((host,))):
        return
    names = [system.name for system in server_config.systems if not system.addresses]
    if names:
        logging.warning('ETAPE WARNING: Z/OS MAY COME FROM ANY ADDRESS AS %s: SAY THE "addresses" '
                        'OF EACH SYSTEM IN THE CONFIGURATION (ADMINISTRATION GUIDE, 4.2.1)',
                        ', '.join(names))


def refused_start(args, router, running, saved):
    """Design 187: why main(), with these arguments, would end at once with
    the configuration `saved`, or None: what it looks at beyond the file, in
    its order.  running: the configuration of this server, whose log and whose
    folders it has already.  It writes nothing."""
    try:
        chosen = args.log.over(saved.logging).check()
        why = (None if chosen.file in (None, args.log.over(running.logging).file)
               else per_drive_logging.unopened(chosen.file))
        if why is not None:
            return f'CANNOT OPEN THE LOG FILE {chosen.file}: {why}'
        check_sessions(*session_counts(saved))
        if saved.ha is not None:
            return f'{HA_ONLY_A_NODE} (GUIDE, 4.4)'
        have = {config.tape_directory for config, _ in router.libraries}
        new = [config for config in saved.libraries
               if config.found and config.tape_directory not in have]
        check_unleased(new, late=True)
        for config in new:
            per_drive_storage.settle(config.name, config.tape_directory, config.storage)
            refuse_layout(config)
            if folder_lock_held(config.tape_directory):
                return f'LIBRARY {config.name}: ANOTHER SERVER HOLDS {config.tape_directory}'
    except (StartRefused, LeaseHeld) as exc:
        return str(exc)
    return None


def session_counts(server_config):
    """D130: (units, control sessions) of a configuration, as the router
    counts them (LibraryRouter.unit_count, control_count)."""
    libraries, systems = server_config.libraries, server_config.systems
    if systems:
        return (sum(len(lib.policy.devices) for system in systems for lib in libraries
                    if system.name in lib.systems), len(systems))
    return sum(len(lib.policy.devices) for lib in libraries), 1


def open_store(config, holder, network=False):
    """One library's PerDriveStore; P2-4: a folder another server holds
    (its .etape-server.lock) or one this user cannot write is a
    StartRefused with the folder, not a traceback (D214: whatever the error
    of its lock file).  network: its folder is on network storage
    (settle_storage)."""
    def opened(lock):
        return PerDriveStore(config.tape_directory, config.policy, config.compression,
                             sync_append=config.sync_append,
                             write_through=config.sync_write_through,
                             write_pipeline=config.write_pipeline,
                             indexed=config.indexed_tapes, lock=lock, network=network)
    try:
        return opened(holder is None)
    except OSError as exc:
        try:
            held = isinstance(exc, PermissionError) and folder_lock_held(config.tape_directory)
        except OSError:
            held = False
        if held and network and left(config.tape_directory):
            store = opened(False)               # D212: the Claim waits, and its watch takes it
            store.folder_lock = FolderLock(config.tape_directory)
            return store
        if held:
            raise FolderHeld(f'LIBRARY {config.name}: ANOTHER SERVER HOLDS '
                             f'{config.tape_directory} (its .etape-server.lock)'
                             + (who_holds(config.tape_directory) if network else '')) from exc
        hint = (' (ITS MOUNT IS READ-ONLY, OR THE FOLDER IS NOT IN ReadWritePaths= OF THE '
                'systemd UNIT)' if exc.errno == errno.EROFS else '')
        raise StartRefused(f'LIBRARY {config.name}: CANNOT WRITE IN {config.tape_directory}: '
                           f'{exc.strerror or exc}{hint}',
                           reading.passing(exc, config.tape_directory)) from exc


def settle_storage(config, ha=False):
    """Design 145.4: what the library's folder is stored on, before anything
    of it is opened: (True on network storage, its Storage).  A folder that
    is not what the configuration says, or mounted in a way that loses data,
    is a StartRefused.  With "ha" the store is shared: as a network one."""
    try:
        kind, storage = per_drive_storage.settle(config.name, config.tape_directory,
                                                 config.storage)
    except per_drive_storage.StorageRefused as exc:
        raise StartRefused(str(exc)) from exc
    network = ha or kind == per_drive_storage.NETWORK
    per_drive_durability.set_network_folder(config.tape_directory, network)
    return network, storage


def stored_on(network, storage):
    """What the API says of where a library is (store.storage)."""
    return {'kind': 'network' if network else 'local', 'fstype': storage.fstype,
            'source': storage.source}


def claim_folder(config, store, taken=end_process, holder=None):
    """D212: the folder of a library on network storage is this start's: its
    owner record, and the watch of its lock.  taken: what the watch does when
    the folder is another server's.  holder: of a node, whose lease does the
    rest (D290)."""
    refuse_layout(config)
    claim = (Claim(config.name, config.tape_directory, store.folder_lock, taken)
             if holder is None else
             NodeClaim(config.name, config.tape_directory, holder.node, holder.epoch))
    try:
        return claim.take()
    except OSError as exc:
        raise StartRefused(f'LIBRARY {config.name}: CANNOT WRITE THE OWNER RECORD IN '
                           f'{config.tape_directory}: {exc.strerror or exc}',
                           reading.passing(exc, config.tape_directory)) from exc


def refuse_layout(config):
    """The ledgers and state files live in etape-state: one that is not a
    directory refuses the start (nothing is chosen for it)."""
    try:
        check_layout(config.tape_directory)
    except LayoutConflict as exc:
        raise StartRefused(f'LIBRARY {config.name}: TAPE DIRECTORY LAYOUT: {exc}') from exc


def check_storage(config, storage, store, said=False):
    """Design 145.4: what the store needs of network storage, tried once at
    the start, under the folder's lock (or the lease).  said: the warning of its
    "sync" was given in another try."""
    try:
        took, read_back = per_drive_storage.check(config.tape_directory)
    except per_drive_storage.StorageRefused as exc:
        raise StartRefused(f'LIBRARY {config.name}: {exc}') from exc
    if read_back and per_drive_storage.takes_groups(storage):
        store.flush_in_groups()
    else:
        read_back = False
    if not (config.sync_append and config.sync_write_through or said):
        logging.warning('ETAPE LIBRARY %s: NETWORK STORAGE WITH NO "sync": {"append": true, '
                        '"write_through": true}: EVERY FILE WRITES ITS WHOLE TAPE AGAIN', config.name)
    print(json.dumps({'event': 'network_storage', 'library': config.name,
                      'fstype': storage.fstype, 'source': storage.source,
                      'check_ms': took, 'read_back': read_back,
                      'write_locks': per_drive_fence.locks_files(config.tape_directory)}), flush=True)


def _endpoint_text(text):
    """HOST:PORT (S4's --ha-door), as a door parses it."""
    host, _, port = text.rpartition(':')
    return bool(host) and port.isdigit() and 0 < int(port) <= 65535 and text.isascii()


def watch_parent(stop, stream=None, on_command=None):
    """S4 (HA2_DESIGN 1.4 step 4): a server never outlives its node.  Its
    stdin is a pipe from the supervisor; its end (the supervisor gone, by
    its stop or its death) stops the server in order: no drain, the door
    died with the node.  S5 (HA2_DESIGN 5): the supervisor writes one JSON
    object a line, a command (drain, release) for on_command; a line that
    is not one is said and dropped.  stdin is read by its descriptor, never
    through sys.stdin's buffer: a released server exits with this thread
    still blocked in the read, and a buffered reader's lock held there is
    a fatal error at the interpreter's end (_enter_buffered_busy)."""
    if stream is None:
        descriptor = sys.stdin.fileno()

        def read():
            return os.read(descriptor, 65536)
    else:
        read_some = getattr(stream, 'read1', None) or stream.read

        def read():
            return read_some(65536)

    def one(line):
        if not line.strip():
            return
        try:
            command = json.loads(line)
        except ValueError:
            logging.warning('ETAPE HA: A LINE FROM THE NODE THAT IS NOT JSON: %r', line[:80])
            return
        if on_command is None:
            return
        try:
            on_command(command)
        except Exception:
            logging.exception('ETAPE HA: THE COMMAND OF THE NODE FAILED')

    def watch():
        pending = b''
        try:
            while True:
                chunk = read()
                if not chunk:
                    break
                pending += chunk
                while b'\n' in pending:
                    line, pending = pending.split(b'\n', 1)
                    one(line)
                if len(pending) > 65536:            # no line ever: dropped
                    logging.warning('ETAPE HA: A LINE FROM THE NODE LONGER THAN 64 KIB: DROPPED')
                    pending = b''
        except (OSError, ValueError):
            pass
        print(json.dumps({'event': 'ha_parent_gone'}), flush=True)
        logging.warning('ETAPE HA: THE NODE SUPERVISOR IS GONE - SERVER STOPS')
        stop.set()

    thread = threading.Thread(target=watch, name='etape-parent', daemon=True)
    thread.start()
    return thread


def _serve(args, configuration_path, server_config, holder, libraries, stop=None, waited=False,
           epochs=None):
    """epochs: what check_unleased() gave, in a server without "ha"."""
    if stop is None:
        stop = threading.Event()
        stop_on_signals(stop)
    if getattr(args, 'watch_parent', False):
        watch_parent(stop, on_command=holder.command if holder is not None else None)
    # S5 (review of 23-10): the evidence cache sized by every library's
    # configured volumes before any is loaded, not a fixed 16,384.
    capacity = per_drive_durability.size_evidence_cache(
        sum(len(config.policy.volumes or ()) for config in libraries))
    print(json.dumps({'event': 'evidence_capacity', 'capacity': capacity}), flush=True)
    # Design 176.2: the libraries on network storage that are not the first,
    # each with who opens it.
    folders = {config.name: config.tape_directory for config in libraries}
    openers = LibraryOpeners(
        LibraryOpener(config, folders, sys.modules[__name__], args, stop, emit_json, waited=waited)
        for config in libraries if not config.found)
    with ExitStack() as stack:
        stack.push(partial(end_openers, openers))
        opened = []
        pairs = []                          # the router's: those that are missing too
        # S6 (HA2_DESIGN 4.2): what the start rebuilt, for a take-over's line.
        tally = {'verified': [], 'retained': []}
        # S6 (review of 23-10): how long each library and the whole start
        # take, to decide on opening the libraries at the same time.
        started = time.monotonic()
        openers.start()
        # D212: every folder is this start's before anything of one is
        # written, so that the wait for a server that may be alive is one.
        stores, storages, claims = {}, {}, {}
        for config in libraries:
            opener = openers.get(config.name)
            if opener is not None:          # once the first is this start's
                opener.free()
                continue
            network, storage = settle_storage(config, ha=holder is not None)
            store = stack.enter_context(open_store(config, holder, network))
            store.storage = stored_on(network, storage)
            if network:
                claims[config.name] = stack.enter_context(
                    claim_folder(config, store, holder=holder))
            stores[config.name], storages[config.name] = store, storage
        if holder is None:
            # A node that began since its lease was looked at may have found
            # these folders free.  One that begins from now on finds their
            # locks, and goes: of the two, one always sees the other.
            try:
                still_unleased([config for config in libraries if config.found], epochs)
            except OSError as exc:
                raise lease_unknown(exc) from exc
            openers.still_unleased()
        for claim in claims.values():
            try:
                claim.settle()
            except Taken as exc:
                raise StartRefused(str(exc)) from exc
        for index, config in enumerate(libraries):
            primary = index == 0
            library_started = time.monotonic()
            opener = openers.get(config.name)
            if opener is not None:
                if not opener.at_start():
                    pairs.append((config, opener.awaited))
                    continue
                config = libraries[index] = opener.library
                store = stack.enter_context(opener.store)
                claims[config.name] = stack.enter_context(opener.claim)
                storages[config.name] = opener.storage
                retained = store.retained_monitor
            else:
                store, storage = stores[config.name], storages[config.name]
                if store.storage['kind'] == 'network':
                    check_storage(config, storage, store)
                library_mount_slots(config, store)          # design 91a
                retained = _open_library(config, store, args, primary, ha=holder is not None,
                                         tally=tally)
            opened.append((config, store, retained))
            pairs.append((config, store))
            print(json.dumps({'event': 'library_open', 'library': config.name,
                              'seconds': round(time.monotonic() - library_started, 3)}), flush=True)
        share_mount_log([store for _, store, _ in opened])
        # Design 91a: the systems the configuration names (none: as before).
        router = LibraryRouter(pairs, systems=server_config.systems)
        router.meters = Meters(router)      # design 175: the listener counts in them
        router.instance_name = args.instance_name
        # The remount loop guard: one for every library's sessions (a unit
        # and a volume are one library's), with the server's "remount_loop".
        remount_guard = RemountGuard(opened[0][0].remount_loop)
        router.remount_guard = remount_guard
        router.uses = Uses()                # design 190: what each unit does
        for _, library_store, _ in opened:
            library_store.remount_guard = remount_guard
        if remount_guard.policy.enabled and getattr(opened[0][1], 'audit', None) is None:
            # REV16, H2: a file start of the audit trail is what tells a
            # loop from quick job steps; without the journal no session
            # gets CAP_AUDIT and the guard refuses nothing.  Never silent.
            logging.warning('ETAPE remount loop guard: enabled, but it refuses nothing: no audit '
                            'journal (no CAP_AUDIT, so no file start can tell a loop from quick '
                            'job steps)')
        # Design 103 (phase 1): the store identity, beside the primary
        # library; every library's HELO answers it to a session that asks.
        store_id = store_identity(libraries[0].tape_directory)
        if holder is not None and store_id.hex().upper() != holder.lease.store:
            # S3: the store the epoch was taken on is the one served.
            raise HaRefused(f'ETAPE HA: STORE ID {store_id.hex().upper()} IS NOT THE ONE OF THE '
                            f'LEASE, {holder.lease.store}')
        router.store_id = store_id
        for library_store in router.stores():
            library_store.store_id = store_id
        print(json.dumps({'event': 'store_identity', 'store_id': store_id.hex().upper()}),
              flush=True)
        events = open_diagnostic_events(args.diagnostic_events)
        services = []
        if getattr(args, 'etp2_tls', None) is not None:
            # Design 114: the listener, the sessions, the API, the metrics and
            # the alerts find it in the router.
            try:
                router.etp2_tls = per_drive_tls.Etp2Tls(router, args.etp2_tls).start()
            except per_drive_tls.TlsFilesError as exc:
                raise StartRefused(f'ETP2 TLS: {exc}') from exc
            services.append(router.etp2_tls)
        api = None
        guard = None
        server = None
        # H3: the evidence cache saved every 10 min and at close.
        # Design 176.3: a task that works in the folders asks the router which
        # libraries are open, at each of its passes.
        services.append(per_drive_evidence.Keeper().start(router.open))
        disk_space = None
        scratch_supply = None
        certificates = None
        quarantine = None
        alerts = None
        planned = None

        def look_after(config, store, services):
            """The tasks that work in the folder of one library, into services."""
            # Design 69: a stand-alone volume goes back to scratch only by
            # the operator (a fresh template then), never by the 32c
            # reclaim (its label stub keeps the old HDR1, RMM's need);
            # its quarantine is still purged.
            reclaim = (replace(config.reclaim, grace_hours=None) if config.standalone
                       else config.reclaim)
            # Design 146.10: with a cloud tier, it also asks for the image
            # of a SCRATCH volume that is only there and is not reclaimed.
            cloud = getattr(store, 'cloud', None)
            if getattr(store, 'scratch', None) is not None and (
                    reclaim.active or cloud is not None):
                # Design 99: the library's RMM agent is the second key.
                services.append(ScratchMaintenance(
                    config.tape_directory, store.scratch, store.catalog, reclaim,
                    emit=emit_json, rmm=getattr(store, 'rmm', None),
                    **({'guard': partial(guard.check, config.tape_directory)}
                       if guard is not None else {}),
                    **({'recall': cloud.queue} if cloud is not None else {})).start())
            # 32e-3 (design 32.11): approved DIRTY volumes are replaced while
            # the server runs (startup does those approved while it was down).
            services.append(HotReplacement(
                config.tape_directory, store.catalog, store.retained_monitor,
                # Those of now: the API registers volumes while it runs.
                lambda: store.policy.volumes,
                busy=store.buffered, emit=emit_json,
                standalone=store.scratch if config.standalone else None).start())
        try:
            # Design 146: the cloud tier, before the API and the maintenance,
            # which ask it; the first to close, so that what it brought back
            # is in the evidence the Keeper saves.
            tier = open_tier(router, server_config, holder)
            if tier is not None:
                services.insert(0, tier)
            # The disk space of each library's folder, a warning only (the
            # API's "disk").  It never writes: not one of the services an
            # HA stop waits for (still_running).
            disk_space = DiskSpaceMonitor.of([config for config, _ in router.open()],
                                             emit=emit_json).start(router.open)
            router.disk_space = disk_space
            # Design 188: what the quarantine of each library takes, for the
            # metrics.  It only reads, like the disk space.
            quarantine = QuarantineMonitor(router.open).start()
            router.quarantine = quarantine
            # The scratch supply of the stand-alone libraries, a warning only
            # (as OAM's scratch threshold of an SMS library; the API's
            # "scratch_supply").  It only reads, like the disk space.  D156:
            # its first look an interval after this start; the API looks at
            # a library at once after each change to its volumes or scratch.
            scratch_supply = ScratchSupplyMonitor(emit=emit_json)
            router.scratch_supply = scratch_supply
            if any(config.standalone for config, _ in router.libraries):
                scratch_supply.start(router.open)
            # Design 53b: the management API (the web's), reads only; it
            # never touches the ETP2 path, and its failure does not stop
            # the tape service.
            if args.api_port is not None:
                try:
                    api = ManagementApi(router, replace(server_config, libraries=tuple(libraries)),
                                        host=args.api_host, port=args.api_port,
                                        ui_dir=args.ui_dir, tls_cert=args.api_tls_cert,
                                        tls_key=args.api_tls_key, ha=holder).start()
                    try:
                        auth = api.auth_mode()          # 76.6: token or users
                    except Exception:
                        auth = 'unavailable'
                    emit_json({'event': 'management_api', 'listening': [api.host, api.port],
                               'scheme': api.scheme, 'auth': auth,
                               'token_file': str(state_path(libraries[0].tape_directory,
                                                            '.etape-api-token'))})
                except (ValueError, OSError) as exc:
                    # P2-4: one line that says why (the tape service goes on).
                    emit_json({'event': 'management_api', 'started': False, 'reason': str(exc)})
                    logging.error('ETAPE: MANAGEMENT API NOT STARTED: %s (the tape service goes '
                                  'on without it)', exc)
                except Exception:
                    logging.exception('ETAPE management API not started')
            # Design 181: it writes nothing, so as the disk space it is not one
            # of the services an HA stop waits for.
            certificates = start_certificates(router, api, args, server_config, holder)
            # Design 175: the alerts, before the listener and after what they
            # look at.  In the services: its state file is the first library's.
            alerts = start_alerts(router, server_config.alerts, stop, api, holder)
            if alerts is not None:
                services.insert(0, alerts)
            # Design 190: the line of each mount in the audit, from the first.
            if router.audit is not None:
                services.append(router.uses.start(
                    router.audit, partial(audit_lines, router.audit.folder),
                    libraries[0].tape_directory))
            journal = api.admin if api is not None else None
            if tier is not None and tier.settings is not None:
                journal = start_tier(tier, router, journal, libraries[0].tape_directory)
            if holder is not None:
                # HA2_DESIGN 4.3: the owned-file guard, every 30 s and before
                # each reclaim and purge pass; its errors in the admin journal.
                # Review of S3, F3: never over a newer holder's file.
                guard = OwnedFileGuard(
                    journal=journal or AdminJournal(libraries[0].tape_directory),
                    emit=emit_json, lease=holder.lease).start()
                services.append(guard)
            if holder is not None:
                # Design 103 S5 (HA2_DESIGN 5): the drain and the planned
                # release; the MNTS admission it closes is the router's.
                router.admission = Admission()
                holder.drain = Drain(
                    holder, router, stop, router.admission, emit=emit_json,
                    journal=guard.journal if guard is not None else None)
                services.append(holder.drain)       # its thread ends at the stop (F2)
            elif api is not None:
                # Design 187: the planned restart or stop of a server alone;
                # only its API asks for one.
                router.admission = Admission(text=DROPPED)
                api.start_check = partial(refused_start, args, router, server_config)
                planned = api.planned = PlannedEnd(
                    router, stop, router.admission, started=api.started_text,
                    supervisor=supervised(), saved=api.saved_start, orders=api.in_course,
                    emit=emit_json, journal=api.journal_later)
                services.append(planned)
            # D130 (#404): with select() (Windows) never more live sessions
            # than it can watch; the others wait in the listen backlog.
            max_sessions, capped = cap_for_select(session_bound([router.unit_count()],
                                                                router.control_count()))
            if capped:
                logging.warning('ETAPE WARNING: %d UNITS CONFIGURED, BUT THE SELECTOR OF THIS '
                                'PLATFORM WATCHES %d SESSIONS AT ONCE: A UNIT BEYOND THEM WAITS '
                                'FOR ANOTHER SESSION TO END', router.unit_count(), max_sessions)
            warn_of_addresses(server_config, args.host, args.door_preamble)
            try:
                server = DriveSocketServer(router, (args.host, args.port),
                                           timeout=args.request_timeout, keep_idle=True,
                                           frame_timeout=args.frame_timeout,
                                           event_sink=events, keepalive=args.keepalive,
                                           retransmit=args.retransmit,
                                           door_preamble=args.door_preamble,
                                           max_sessions=max_sessions)
            except OSError as exc:
                raise StartRefused(f'CANNOT LISTEN ON {args.host}:{args.port}: '
                                   f'{exc.strerror or exc}') from exc
            for config, store, _ in opened:
                look_after(config, store, services)
            # Design 100: one image scrub for every library, at one rate.
            scrub = opened[0][0].image_scrub
            if scrub is not None:
                router.scrub = ImageScrub(      # its counts, for the metrics
                    [LibraryScrub(config.tape_directory, store.catalog, config.policy.volumes,
                                  buffered=store.buffered) for config, store in router.open()],
                    days=scrub[0], mb_per_second=scrub[1], emit=emit_json).start(router.open)
                services.append(router.scrub)
            missing = [config.name for config, store in pairs if isinstance(store, AwaitedLibrary)]
            config, store, _ = opened[0]
            if holder is not None:
                hold = per_drive_lab.get(TEST_HOLD_START)
                if hold:
                    holder.test_hold_start(hold)    # lab tests only (S6): STARTING held
                if holder.held():               # HA2_DESIGN 1.4: it listens
                    # S6 (HA2_DESIGN 4.1): an operator's take-over says what it
                    # rebuilt, and journals it under this permit (ha.takeover).
                    holder.announce(tally['verified'], tally['retained'],
                                    journal=guard.journal if guard is not None else None)
            emit_json({'protocol': 'ETP2', 'version': 2, 'listening': server.address,
                       # Design 77.2: 'version' is the protocol's.
                       'product': product_version(),
                       'startup_seconds': round(time.monotonic() - started, 3),
                       'devices': len(config.policy.devices),
                       # Design 51 (step 2): which units, e.g. 0610-061F.
                       'units': describe_devices(config.policy.devices),
                       'volumes': len(config.policy.volumes),
                       'compression': config.compression.describe(),
                       'capacity_mode': config.policy.capacity_mode,
                       'scratch_sync': getattr(store, 'scratch', None) is not None,
                       'scratch_reclaim_hours': config.reclaim.grace_hours,
                       'quarantine_days': config.reclaim.quarantine_days,
                       'scratch_maintenance': any(isinstance(x, ScratchMaintenance)
                                                  for x in services),
                       'rmm_agent': config.rmm_agent,
                       'audit_journal': getattr(store, 'audit', None) is not None,
                       'sync_append': config.sync_append,
                       'sync_write_through': config.sync_write_through,
                       'write_pipeline': config.write_pipeline,
                       'indexed_tapes': config.indexed_tapes,
                       'image_scrub': config.image_scrub,
                       # REV16, H2: without the audit journal the
                       # guard is armed and refuses nothing.
                       'remount_loop': config.remount_loop.describe(
                           audit_journal=getattr(store, 'audit', None) is not None),
                       'fault_append': per_drive_lab.get('ETAPE_FAULT_APPEND', ''),
                       'rmm_pending_every': config.rmm_pending_every,
                       'hot_replacement': True,
                       'test_retained': per_drive_lab.get('ETAPE_TEST_RETAINED', ''),
                       # P2-7: every lab switch, and whether they are on.
                       'lab_switches': per_drive_lab.describe(),
                       'test_refuse_mnts': sorted(f'{v}:{s}' + (f':{n}' if n else '')
                                                   for v, (s, n) in test_refusals().items()),
                       # D112 C1: the lab's count switch (empty: off).
                       'test_mnts_count_plus1': sorted(f'{v}:{n}' for v, n in
                                                        test_count_skews().items()),
                       # C4/D29: limits derived from the configured units.
                       'max_sessions': server.max_sessions,
                       # Design 91a: the systems (absent: a server of one).
                       # Design 91.18: and where each one's HELO may come from.
                       **({'systems': [{'name': s.name, 'sysplex': s.sysplex,
                                        'addresses': [str(n) for n in s.addresses],
                                        # Design 114: only of one that uses TLS.
                                        **({'tls': s.tls, 'tls_names': list(s.tls_names)}
                                           if s.tls != per_drive_tls.OFF else {})}
                                       for s in server_config.systems]}
                          if server_config.systems else {}),
                       **({'etp2_tls': router.etp2_tls.describe()}
                          if router.etp2_tls is not None else {}),
                       'keepalive': list(args.keepalive) if args.keepalive else 'off',
                       # Design 103 (S3): the node and its epoch.
                       **({'ha': holder.describe()} if holder is not None else {}),
                       'retransmit': args.retransmit if args.retransmit else 'off',
                       # Design 53a: every library this server serves.
                       'libraries': [{'name': c.name, 'library_id': c.library_id,
                                      'drive_type': c.drive_type,
                                      'standalone': c.standalone,
                                      'tape_directory': str(c.tape_directory),
                                      'units': describe_devices(c.policy.devices),
                                      'volumes': len(c.policy.volumes),
                                      'eccst_volumes': len(c.eccst_volumes),
                                      'max_block': c.policy.max_block,   # design 78
                                      'mount_slots': s.MOUNT_SLOTS,
                                      **({'systems': list(c.systems)} if c.systems else {})}
                                     for c, s, _ in opened],
                       # Design 176.2: and those whose folder it waits for.
                       **({'libraries_missing': missing} if missing else {})})
            if api is not None:
                api.etp2 = server               # B2: /api/v1/ready
            if planned is not None:
                planned.serving(time.monotonic() - started)
            if alerts is not None:
                alerts.watch(server)
            openers.serve(router, look_after)
            server.run(stop)
        finally:
            # Design 176.2: no library opens from here on, and what is open is
            # known.  A try that does not end is in a folder that hangs.
            began = time.monotonic()
            openers.close()
            stuck = openers.stuck()
            for _, library_store in router.libraries:
                if isinstance(library_store, AwaitedLibrary):
                    library_store.say_notices('SCRDELTA WHEN IT IS IN SERVICE, OR SCRFULL IF IT IS '
                                              'MISSING FOR MORE THAN 3 DAYS IN ALL')
            for opener in openers.late():
                opened.append((opener.library, stack.enter_context(opener.store),
                               opener.store.retained_monitor))
                claims[opener.name] = stack.enter_context(opener.claim)
                storages[opener.name] = opener.storage
                services += opener.services
            retained = [r for _, _, r in opened if r is not None]
            late = not close_services([api, disk_space, quarantine, scratch_supply, certificates,
                                       *services, *retained], time.monotonic() - began)
            # D206: one that still reads an image holds its store.
            # D245: and so does what the API left in the first library's folder.
            # Design 175: and what writes the state of the alerts.  Design 190:
            # and the lines of the uses.
            late = late or bool(stuck or still_running([*retained, router.uses])
                                or (api is not None and api.waiting())
                                or alerts is not None and alerts.still_running())
            if events is not None:
                emit_json({'diagnostic_events': events.close()})
            if holder is not None:
                # Review of S3, F2: what could still write after the
                # bounds above; RELEASED only with nothing.
                holder.running = still_running(services + retained, api=api, server=server) + (
                    ['etape-stop'] if late else [])
        result = {'drained': server.drained, 'connection_errors': server.connection_errors,
                  'pending_closes': len(server.pending_closes),
                  'pending_retirements': len(server.pending_retirements)}
        emit_json(result)
        if claims and not (server.stuck or late):
            # D213: with nothing waiting in it, a folder that does not answer
            # would hold the close of its lock, and so this end.
            ended_within(IDLE_WAIT + 1, {name: partial(claim.release, IDLE_WAIT)
                                         for name, claim in claims.items()})
            late = not all(claim.ended for claim in claims.values())
            if late and holder is not None:     # the write of its record is not over
                holder.running = [*holder.running, 'etape-owner']
        if server.stuck or late:
            # Design 145.1 (R5): their threads, or a service's last write,
            # wait for a folder that does not answer; closing the stores, or
            # the interpreter's end, would wait for them.  With "ha", the end of any stop with a
            # writer alive (76).
            if holder is not None:
                holder.release(holder.running)
            waiting = [service.store for service in server.stuck]
            gone = let_go(
                {config.name: ([service for service in [retained, *services] if service is not None
                                and (service is retained or getattr(service, 'directory', None)
                                     == config.tape_directory)],
                               claims.get(config.name), store)
                 for config, store, retained in opened},
                {config.name for config, store, _ in opened if store in waiting})
            exit_now(planned.exit_status(1) if planned is not None else 1, [('log', held_text(gone, [
                *((config.name, config.tape_directory, storages[config.name])
                  for config, _, _ in opened if config.name not in gone),
                *((opener.name, opener.config.tape_directory, opener.storage)
                  for opener in stuck)]))])
        status = 0 if server.drained and not server.errors else 1
        return status if planned is None else planned.exit_status(status)


def open_tier(router, server_config, holder):
    """Design 146: the cloud tier of these libraries, with no thread yet.  It
    never stops the tape service: without one (None) the stores answer that
    a tape is in the cloud, as in a server with no cloud."""
    settings = server_config.cloud
    try:
        tier = CloudTier(
            settings, None if settings is None else CredentialSource(settings.credentials_file),
            router.by_name(), guard=holder.lease.superseded if holder is not None else None,
            emit=emit_json)
        for config, store in router.open():
            store.cloud = tier.library(config.name)
    except per_drive_fence.Fenced:
        raise
    except Exception:
        logging.exception('ETAPE cloud tier not available: nothing is copied to the cloud nor '
                          'brought back from it')
        for _, store in router.open():
            store.cloud = None
        return None
    router.cloud = tier
    return tier


def start_tier(tier, router, journal, directory):
    """Its threads: neither the credentials nor the store are asked for here.
    Returns the administration journal (the API's, or one made here)."""
    try:
        tier.journal = journal or AdminJournal(directory)
        tier.start()
    except Exception:                           # no thread: what began ends at the stop
        logging.exception('ETAPE cloud tier not started: nothing is copied to the cloud nor '
                          'brought back from it')
        router.cloud = None                     # for a library that opens later too
        for _, store in router.open():
            store.cloud = None
    return tier.journal


def start_certificates(router, api, args, server_config, holder=None):
    """Design 181: who looks at the certificates that this server uses, those
    of its API, of the ETP2 port, of the door of its node and of the ca_file of others; None, and
    those that it has go on, when it cannot start."""
    try:
        if api is not None:
            uses = [api.certificate]
        elif args.api_port is not None and args.api_tls_cert is not None:
            # It did not start, for its certificate most likely: the alerts
            # are the only ones that can say it.
            uses = [certs.pair('api', args.api_tls_cert, args.api_tls_key, down=True)]
        else:
            uses = []
        if getattr(router, 'etp2_tls', None) is not None:
            uses.append(certs.OfItsOwn('etp2', ('etp2', 'etp2-ca'), router.etp2_tls.dates))
        if holder is not None and args.watch_parent:
            uses.append(holder.certificates)
        uses += [certs.authorities(name, path) for name, path in (
            ('cloud-ca', server_config.cloud and server_config.cloud.ca_file),
            *((f'alerts-ca/{to.name}', to.ca_file) for to in server_config.alerts.destinations))
            if path is not None]
        router.certificates = certs.Certificates(uses).start()
    except Exception as exc:
        logging.exception('ETAPE ERROR: NOBODY LOOKS AT THE CERTIFICATES (%s): A NEW ONE NEEDS A '
                          'RESTART', type(exc).__name__)
        router.certificates = None
    return router.certificates


def start_alerts(router, settings, stop, api, holder=None):
    """Design 175: the alerts of these libraries; None, and the tapes are
    served the same, when they cannot start.  holder: of a node of high
    availability; the other one waits for the end of this one, and sends what
    this one leaves."""
    try:
        alerts = Alerts(router, settings, stop, api, emit=emit_json,
                        **({'grace': 0, 'holder': holder} if holder is not None else {})).start()
    except Exception as exc:
        logging.exception('ETAPE ERROR: ALERTS NOT STARTED (%s): NOBODY IS TOLD OF WHAT FAILS',
                          type(exc).__name__)
        return None
    if router.audit is not None:
        router.audit.on_gap = alerts.audit_gap
    router.alerts = alerts
    return alerts


def library_mount_slots(config, store):
    """D29 (#163): a library holds one cartridge per drive.  Design 91a: a
    stand-alone library shared by several systems has the drives of each
    (the 0D00 of SYSA and the 0D00 of SYSB are two units), so it holds that
    many: without it the second system's mounts would find the slots of
    the first one's units taken (UntouchedError)."""
    systems = len(getattr(config, 'systems', ()) or ())
    if systems > 1:
        store.MOUNT_SLOTS = len(config.policy.devices) * systems


def share_mount_log(stores):
    """D58 (#273): one mount log (M1, design 42) for every library.  The
    OCE exit's records (AUDT) arrive by the control session, in the
    primary's journal; each library's MNTS is noted in that same log, or a
    unit outside the primary library never gets its ETP2 MOUNT line (none
    from 25-10: the lab served no unit of the primary library).  Only the
    log is shared: store.audit, which offers CAP_AUDIT at HELO, stays the
    primary's."""
    audit = getattr(stores[0], 'audit', None) if stores else None
    for store in stores:
        store.mount_log = audit.mounts if audit is not None else None


def unread_scratch(config, exc):
    """D258: the scratch state is there and its folder fails now.  Served
    without it, the first change would write a file with that change only."""
    return StartRefused(f'LIBRARY {config.name}: ITS SCRATCH STATE CANNOT BE READ NOW: '
                        f'{exc.strerror or exc}: {exc.filename or config.tape_directory}',
                        passing=True)


def _open_library(config, store, args, primary, ha=False, tally=None, late=None, abort=None,
                  said=None):
    """One library's startup, as the single library always did: layout,
    approved replacements, scratch state, ledger recovery, retained set,
    RMM agent and (the primary) the audit journal.  Returns its retained
    monitor (or None).  ha (design 103, S3): the invariant 7 of HA103, a
    volume left MOUNTED is verified by a full read (ha_verify).  tally (S6):
    a dict whose 'verified' and 'retained' lists get this library's volumes
    left MOUNTED (read whole) and retained (refused by the recovery).
    What fails here and does not stop the start is a line of the log and a
    name in store.problems, an alert until the next start (design 175).
    late(what, exc) (design 176.2): whether an error of the folder in this step
    fails the whole try, of a library that has just come back and is tried again
    soon.  abort(), said: recover_ledgers's."""
    problems = store.problems = []

    def failed(exc, what, problem=None):
        if isinstance(exc, OSError) and late is not None and late(what, exc):
            raise exc
        logging.exception('ETAPE %s', what)
        if problem is not None:
            problems.append(problem)
    refuse_layout(config)
    # Folder lock held, no listener/admissions yet. Upgrade previous clean
    # ledgers and retire leftovers, without making other volumes depend on
    # the recovery of a damaged volume.
    # An operator's order back to the last committed file that a cut left
    # without its last record (it never takes a volume out of DIRTY).
    try:
        close_open(config.tape_directory)
    except Exception as exc:
        failed(exc, 'orders back to a last committed file not looked at', 'rollback_orders')
    # P14b (design 24): replace the DIRTY volumes the RMM guard approved
    # (their data is no longer needed), before recovery roots their new
    # CLEAN ledgers.  Quarantine, never delete.  What is not done now stays
    # retained: the pass of the running server does it.
    try:
        records = replace_approved(config.tape_directory, config.policy.volumes)
    except Exception as exc:
        failed(exc, 'approved replacements not looked at', 'approved_replacements')
        records = []
    for record in records:
        print(json.dumps({'event': 'volume_replaced', 'library': config.name,
                          'volume': record['volume'], 'quarantine': record['quarantine'],
                          'moved': sorted(record['moved'])}), flush=True)
    # Design 32: the scratch state the STC reports.  Its reclaim and the
    # quarantine purge run in the periodic task once the server listens
    # (32c, 11-10; 32a reclaimed here, before admission, and a long
    # backlog would have delayed the service).  Tape service does not
    # depend on it: a failure is logged, not fatal.
    if config.standalone:
        # Design 69: a stand-alone library's catalog is its only scratch
        # authority (SCRA, MNTS_SCRATCH); without it the library cannot be
        # served as one, so a failure here stops the start.  A file with
        # something else in it is not one: the catalog starts with nothing
        # scratch.
        try:
            store.scratch = store.standalone = open_catalog(config.tape_directory,
                                                            config.policy.volumes, store)
        except OSError as exc:
            raise unread_scratch(config, exc) from exc
        # D100 (#362): a return to scratch a cut left without an image.
        finish_returns(config.tape_directory, store.standalone)
        for record in records:
            store.standalone.replaced(record['volume'])
    else:
        try:
            store.scratch = open_state(config.tape_directory, config.policy.volumes)
        except OSError as exc:
            raise unread_scratch(config, exc) from exc
        except Exception as exc:
            failed(exc, 'scratch state not available: no CAP_SCRATCH', 'scratch_state')
    if getattr(getattr(store, 'scratch', None), 'unreadable', None) is not None:
        problems.append('scratch_state')        # it is there and nobody can read it
    # Design 146.10: a reclaim cut in its moves, before the recovery looks for
    # the image; and then what is left of the orders that never moved anything.
    try:
        finish_reclaims(config.tape_directory, getattr(store, 'scratch', None))
        per_drive_cutorder.settle(config.tape_directory)
    except Exception as exc:
        failed(exc, 'orders cut half way not looked at', 'cut_orders')
    # Design 188: a tape that was coming back from quarantine, before the
    # recovery looks for its image and its ledger.
    back = []
    try:
        back = per_drive_restore.finish(config.tape_directory, getattr(store, 'scratch', None),
                                        store.catalog)
    except Exception as exc:
        failed(exc, 'orders to take a tape back from quarantine not looked at', 'restore_orders')
        try:
            halves = per_drive_restore.half_way(config.tape_directory)
        except OSError as unread:
            raise StartRefused(f'LIBRARY {config.name}: WHAT COMES BACK FROM QUARANTINE CANNOT BE '
                               f'READ NOW: {unread.strerror or unread}', passing=True) from unread
        for volume in halves:
            logging.error('ETAPE %s may be half way back from quarantine and is not mounted: the '
                          'same order, asked again, or the next start of the server ends it', volume)
            store.catalog.retain(volume)
    # H3 (design 59): the evidence verified before, for images whose file
    # identity has not changed since; only the others are read.
    try:
        loaded, truncated = per_drive_evidence.load_counted(config.tape_directory)
    except Exception as exc:
        failed(exc, 'evidence cache not loaded: every image is read', 'evidence_cache')
        loaded, truncated = 0, 0
    # P3-1 (REV5-1111): an image the scrub found damaged is read again,
    # whatever the kept evidence says.
    try:
        forget_mismatches(config.tape_directory, config.policy.volumes)
    except Exception as exc:
        failed(exc, 'image scrub mismatches not looked at: kept evidence trusted',
               'image_mismatches')
    # Design 146.7 and 146.8: an eviction cut half way gives the image its
    # name back before the recovery looks for it.
    try:
        per_drive_cloudstate.settle_leftovers(config.tape_directory)
    except Exception as exc:
        failed(exc, 'leftovers of cut evictions and recalls not looked at', 'cloud_leftovers')
    # 14-10: by a pool of threads (per_drive_startup), same result.
    # S3 (HA2_DESIGN 4.2): with "ha" a ledger left MOUNTED loses its kept
    # evidence first, so its recovery compares a full read of its image.
    # Design 145.4 (R14): and on network storage, whose file identity
    # says as little: a file server that restarted may have lost the end
    # of an image whose size, time and inode are still the kept ones.
    network = getattr(store, 'storage', {}).get('kind') == 'network'
    mounted = [] if ha or network else None
    refused = recover_ledgers(config.tape_directory, config.policy.volumes,
                              verify_mounted=mounted,
                              **({'abort': abort, 'said': said} if abort is not None else {}))
    if config.standalone:
        # D200: a volume written whose PRIVATE never reached the disk.
        store.standalone.used_scratch(config.tape_directory, refused)
    for volume in sorted(mounted or ()):
        print(json.dumps({'event': 'ha_verify' if ha else 'mounted_verify',
                          'library': config.name, 'volume': volume,
                          'result': 'retained' if volume in refused else 'clean',
                          **({'reason': str(refused[volume])} if volume in refused else {})}),
              flush=True)
    if tally is not None:
        tally['verified'].extend(f'{config.name}:{volume}' for volume in sorted(mounted or ()))
        tally['retained'].extend(f'{config.name}:{volume}' for volume in sorted(refused))
    try:
        kept = per_drive_evidence.save(config.tape_directory)
    except Exception as exc:
        failed(exc, 'evidence cache not saved')
        kept = None
    print(json.dumps({'event': 'evidence_cache', 'library': config.name,
                      'loaded': loaded, 'truncated': truncated, 'kept': kept}), flush=True)
    # Resolved, as the folders are: the fence knows them by that name (D223).
    retained_path = (Path(args.retained_file).resolve() if primary and args.retained_file
                     else state_path(config.tape_directory, '.etape-retained.json'))
    store.wait_for_folder(refused)              # D240: a passing error of the reading
    # P14a (design 24): the retained set, for the RMM agent.  Tape
    # service does not depend on it: a failure is logged, not fatal.
    try:
        # Design 69: the API's replacement of a DIRTY stand-alone volume
        # forgets it there, as HotReplacement does.
        store.retained_monitor = retained = RetainedMonitor(
            store.catalog, retained_path, refused, scratch=getattr(store, 'scratch', None),
            unread=store.verify_unread, waiting=store.waiting, readings=store.readings,
            in_service=store.in_service).start()
    except Exception as exc:
        failed(exc, 'retained-volume file not published', 'retained_volumes')
        store.retained_monitor = retained = None
    # 32e (design 32.11): the RMM steps of the retained volumes, which
    # the STC executes (RMMQ/RMMR).  Disabled, it answers 'nothing'.
    # Design 69: a stand-alone library's volumes are not RMM's: disabled.
    store.rmm = RmmAgent(config.tape_directory, enabled=config.rmm_agent and not config.standalone,
                         retained_path=retained_path,
                         pending_every=config.rmm_pending_every)
    for volume in back:
        store.rmm.returned(volume)          # design 188: RMM may have it as scratch
    # M1 (design 42): the audit journal of the OCE exit's records
    # (AUDT), in the primary library (the control session's).  Tape
    # service does not depend on it: a failure is logged, not fatal,
    # and the HELO then offers no CAP_AUDIT.
    if primary:
        try:
            store.audit = AuditJournal(config.tape_directory)
        except Exception:
            logging.exception('ETAPE audit journal not available: no CAP_AUDIT')
    return retained


if __name__ == '__main__':
    raise SystemExit(main())
