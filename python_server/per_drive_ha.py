"""Design 103 phase 2, step S3: one server node that holds the lease.

With "ha" in the configuration (HA2_DESIGN 1.3) the server is started as a
node's child with --node, --node-dir and --ha-acquire EPOCH, and before it
opens a library (HA2_DESIGN 1.4, step 4):

1. it takes server.lock, a LOCAL file of the node directory (msvcrt on
   Windows, fcntl elsewhere): one server process a node; every library's
   FolderLock is tried once and let go: one held by a server without "ha"
   is exit 75 (the review of S3, F1);
2. it reads (or makes, once) the node's id in the node directory and the
   store identity (per_drive_storeid), and creates epoch-EPOCH exclusively
   (per_drive_lease): an epoch that exists, or another node's live epoch
   before it, is exit 75, "not the holder";
3. it starts the lease thread (etape-lease) and installs the write permit
   (per_drive_fence) with on_trip, the self-fence of HA2_DESIGN 2.3: the
   event {"event": "ha_fenced", ...} on stdout, the log line ETAPE HA:
   WRITE PERMIT LOST (reason) - SERVER STOPS, then os._exit(76).  Nothing
   in on_trip can keep the process alive (HA2_S1 review F1): the words go
   out from a thread of their own, given SAY_BOUND seconds;
4. it opens the libraries without FolderLock (HA2_DESIGN 1.5) and, when it
   listens, writes the state HELD.

An orderly stop releases the epoch (RELEASED) after the normal shutdown:
exit 0; only when every thread that could write has ended (review of S3,
F2: still_running), else no RELEASED and exit 76.  Exit codes: 0
released, 75 not the holder, 76 fenced, other a crash.  S5: the server's
drain (per_drive_drain.Drain, Holder.drain) sets release_to, the "to" of
RELEASED; the node's commands on the pipe go to Holder.command.  S6
(HA2_DESIGN 4.1): a child the node starts for an operator's take-over has
--ha-takeover (parse_takeover): its epoch is acquired how "operator" only
over the previous record the node's checks saw (else exit 75), with the
operator, powered_off, fenced and the silence in "from"; after HELD,
Holder.announce says ETAPE HA: NODE b SERVES EPOCH n (m VOLUMES OF EPOCH
n-1 VERIFIED, k RETAINED) and journals both lines (ha.takeover).

OwnedFileGuard is the owned-file guard of HA2_DESIGN 4.3 (thread
etape-ha-guard).  tool_epoch() is the offline tools' epoch (HA2_DESIGN 1.5).
check_unleased() is the other side of F1: a server without "ha" does not
start on a store whose lease a node holds.  Each side looks again once what
it takes is in the store, its epoch (Holder.start) or its folder locks
(still_unleased): of two that start at once, one sees the other at least.
"""
import contextlib
import errno
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sys
import threading
import time
import uuid

import per_drive_certs as certs
import per_drive_fence as fence
import per_drive_lab
import per_drive_reading as reading
from per_drive_drain import FRESH_STANDBY
from per_drive_lease import (EpochTaken, HeldElsewhere, Lease, LeaseError, Times,
                             lease_directory, look_epoch, look_newest, watch_counter)
from per_drive_ownership import folder_lock_held
from per_drive_storeid import store_identity

EXIT_RELEASED, EXIT_NOT_HOLDER, EXIT_FENCED = 0, 75, 76
NODE_ID_FILE = 'node-id'
SERVER_LOCK = 'server.lock'
GUARD_EVERY = 30.0              # seconds between two looks of the owned-file guard
SAY_BOUND = 0.5                 # seconds the last words get before os._exit
# Lab tests only: a file whose appearance stops the lease thread (the permit
# then lapses by the clock, as when a beat blocks in the storage client).
TEST_STOP_LEASE = 'ETAPE_TEST_HA_STOP_LEASE'
# Lab tests only (S6): while this file exists the server waits before HELD
# (its record says STARTING, its lease renews): a node with a live child
# that answers STARTING to ETPQ, the link veto's second case.
TEST_HOLD_START = 'ETAPE_TEST_HA_HOLD_START'
# S6: the volumes a take-over's ha_takeover_served event names, at most.
ANNOUNCE_LISTED = 64
# S6 (HA2_DESIGN 4.1): the keys of a take-over's note (--ha-takeover).
TAKEOVER_KEYS = ('epoch', 'node', 'node_id', 'counter', 'operator', 'powered_off', 'fenced',
                 'silence')


def takeover_confirm(origin):
    """What the operator's take-over rested on: FENCED, POWERED OFF or the
    silence this node saw (HA2_DESIGN 4.1)."""
    if origin.get('fenced'):
        return 'FENCED'
    if origin.get('powered_off'):
        return 'POWERED OFF'
    silence = origin.get('silence')
    return f'SILENT {int(silence) if isinstance(silence, (int, float)) else "?"} S'


def takeover_text(node, epoch, origin):
    """ETAPE HA: NODE b TAKES OVER EPOCH n FROM a (OPERATOR o, SILENT s S|
    POWERED OFF|FENCED): the supervisor's line and the server's journal."""
    return (f'ETAPE HA: NODE {node} TAKES OVER EPOCH {epoch} FROM {origin.get("node") or "?"} '
            f'(OPERATOR {origin.get("operator") or "?"}, {takeover_confirm(origin)})')


def served_text(node, epoch, origin, verified, retained):
    """ETAPE HA: NODE b SERVES EPOCH n (m VOLUMES OF EPOCH n-1 VERIFIED, k
    RETAINED): m the volumes left MOUNTED, read whole before the server
    listened; k every volume retained at this start (DIRTY, RECOVERY, a
    verification that failed), in every library."""
    return (f'ETAPE HA: NODE {node} SERVES EPOCH {epoch} ({verified} VOLUMES OF EPOCH '
            f'{origin.get("epoch")} VERIFIED, {retained} RETAINED)')


def parse_takeover(text):
    """--ha-takeover: the JSON object the node gives the child it starts for
    an operator's take-over (TAKEOVER_KEYS, each of its kind).  ValueError
    for anything else."""
    try:
        note = json.loads(text)
    except ValueError:
        raise ValueError('--ha-takeover is not JSON') from None
    if not isinstance(note, dict) or set(note) != set(TAKEOVER_KEYS):
        raise ValueError(f'--ha-takeover is an object with {", ".join(TAKEOVER_KEYS)}')
    kinds = {'epoch': int, 'node': str, 'node_id': str, 'counter': int, 'operator': str,
             'powered_off': bool, 'fenced': bool, 'silence': (int, float)}
    for key, kind in kinds.items():
        value = note[key]
        if isinstance(value, bool) and kind is not bool or not isinstance(value, kind):
            raise ValueError(f'--ha-takeover: "{key}" is not of its kind')
    if not 1 <= note['epoch'] or note['counter'] < 0 or not note['operator'].isascii():
        raise ValueError('--ha-takeover: a bad epoch, counter or operator')
    return note


class NotTheHolder(Exception):
    """This process does not hold the epoch it was asked for (exit 75)."""


class HaRefused(Exception):
    """An HA rule refuses the start or the tool; the text is the operator's."""


def exit_now(code, lines, bound=SAY_BOUND):
    """End the process with `code` at once (os._exit: no finally, no thread
    survives).  First the lines, each (where, text) with where 'out', 'err'
    or 'log', written by a thread of their own and given at most `bound`
    seconds: a blocked pipe or a held lock never keeps the process alive."""
    try:
        done = threading.Event()

        def say():
            try:
                for where, text in lines:
                    if where == 'log':
                        logging.error('%s', text)
                    else:
                        stream = sys.stdout if where == 'out' else sys.stderr
                        stream.write(text + '\n')
                        stream.flush()
            except BaseException:
                pass
            finally:
                done.set()

        threading.Thread(target=say, name='etape-fenced', daemon=True).start()
        done.wait(bound)
    finally:
        os._exit(code)


class NodeLock:
    """A byte lock on a LOCAL file of the node directory (HA2_DESIGN 1.4):
    msvcrt on Windows, fcntl.lockf elsewhere.  The file holds no bytes; the
    system drops the lock with the process."""

    def __init__(self, path, busy='ANOTHER SERVER PROCESS USES THIS NODE DIRECTORY'):
        self.path = Path(path)
        self.busy = busy                # S4: the node's supervisor says its own (node.lock)
        self.fd = None

    def acquire(self):
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            os.set_inheritable(fd, False)
            try:
                if os.name == 'nt':
                    import msvcrt
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise NotTheHolder(f'{self.busy} ({self.path})') from None
        except BaseException:
            os.close(fd)
            raise
        self.fd = fd
        return self

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def node_identity(node_dir):
    """The node's id (32 hex digits): made once in the node directory, by
    exclusive create, then only read."""
    path = Path(node_dir) / NODE_ID_FILE
    if not path.exists():
        try:
            stream = fence.open_write(path, 'xb')
        except FileExistsError:
            pass
        else:
            with stream:
                stream.write((uuid.uuid4().hex + '\n').encode('ascii'))
                stream.fsync()
    text = reading.read_text(path, 'ascii').strip()
    if not re.fullmatch(r'[0-9a-f]{32}', text):
        raise HaRefused(f'{path}: NOT A NODE ID (32 HEX DIGITS)')
    return text


# A node that starts tries each lock for an instant; a server keeps it.
LOCK_TRIES, LOCK_EVERY = 1.0, 0.05      # seconds


def refuse_folder_locks(libraries, tries=0.0):
    """Review of S3, F1: an HA server never shares a store with a server
    without "ha".  Before the store identity and the epoch (nothing of the
    store written yet) every library's FolderLock is tried once and let go;
    one held is NotTheHolder (exit 75).  And once more when the epoch is
    made, before anything else is written: then each for `tries` seconds, or
    two nodes that start together would both go."""
    for library in libraries:
        limit = time.monotonic() + tries
        try:
            held = folder_lock_held(library.tape_directory)
            while held and time.monotonic() < limit:
                time.sleep(LOCK_EVERY)
                held = folder_lock_held(library.tape_directory)
        except OSError as exc:
            raise HaRefused(f'LIBRARY {library.name}: ITS FOLDER LOCK CANNOT BE TRIED '
                            f'({type(exc).__name__}: {exc})') from None
        if held:
            raise NotTheHolder(f'A SERVER WITHOUT "ha" HOLDS LIBRARY {library.name} '
                               f'({library.tape_directory})')


class LeaseHeld(Exception):
    """Review of S3, F1: a server without "ha" on a store whose lease a node
    holds (its counter advances): it does not start.  silent: it does not
    advance, and a library that comes late is not opened."""

    def __init__(self, library, epoch, node, silent=False):
        who = f'THE LEASE OF THIS STORE (EPOCH {epoch}, NODE {node})'
        super().__init__(
            f'A NODE HAD {who} AND HAS NOT LET IT GO.  IF IT RUNS NO MORE, START THIS SERVER AGAIN: '
            'IT TAKES THE FOLDER THEN' if silent else
            f'ETAPE: A NODE HOLDS {who} - START IT WITH "ha"')
        self.library, self.epoch, self.node, self.silent = library, epoch, node, silent


WATCH_MAX_HEARTBEAT = 60.0      # seconds: a record's H past this is not waited for


def _fresh(look, *what):
    """(one of the looks of per_drive_lease at an epoch, whether it was
    unbuffered): a folder may have no unbuffered I/O."""
    seen = look(*what, direct_io=True)
    if seen.record is None and not seen.torn and seen.error:
        plain = look(*what, direct_io=False)
        if plain.record is not None or plain.torn or plain.missing:
            return plain, False
    return seen, True


def check_unleased(libraries, emit=None, late=False, sleep=None):
    """Review of S3, F1: a server without "ha", before anything of the store
    is written (FolderLock, ledgers).  A library with no etape-state/lease
    folder (every store of before): nothing, no delay.  With one, its newest
    epoch: RELEASED is a warning; else its counter is read, unbuffered, over
    2H + 1 s: it advances, LeaseHeld; it does not (a crash) or it cannot be
    read, a warning.  Every library is looked at: the lease is the first
    library's of an HA configuration, which one without "ha" may list
    elsewhere.  late: the server runs, and the library comes back.  What
    brought it back may have silenced the node too, so only RELEASED, or a
    new start, takes it: LeaseHeld for the others (silent).  RELEASED is then
    no warning: it is asked again at every try.
    sleep: between two reads of a counter.
    What it gives is for still_unleased(): {each library: its newest epoch, or
    None}."""
    emit = emit or emit_json
    known = {}
    for library in libraries:
        directory = lease_directory(library.tape_directory)
        known[library.name] = None
        if reading.absent(directory):           # an OSError: its folder does not say
            continue
        seen, direct_io = _fresh(look_newest, directory)
        if seen.epoch is None:
            continue                            # a lease folder with no epoch
        known[library.name] = seen.epoch
        record = seen.record
        if record is not None and record['state'] == 'RELEASED':
            if not late:
                _lease_warning(emit, library, seen.epoch, record['node'], 'RELEASED', None)
            continue
        heartbeat = Times().heartbeat if record is None else float(record['h'])
        watch = watch_counter(directory, 2 * min(heartbeat, WATCH_MAX_HEARTBEAT) + 1.0,
                              direct_io=direct_io, sleep=sleep)
        known[library.name] = epoch = watch['epoch'] or seen.epoch
        node = watch['node'] or (record['node'] if record is not None else 'UNKNOWN')
        if watch['advances'] and watch['state'] != 'RELEASED':
            raise LeaseHeld(library.name, epoch, node)
        if watch['record'] is None:
            verdict = 'UNREADABLE'
        else:
            verdict = 'RELEASED' if watch['state'] == 'RELEASED' else 'SILENT'
        if not late:
            _lease_warning(emit, library, epoch, node, verdict, watch)
        elif verdict != 'RELEASED':
            raise LeaseHeld(library.name, epoch, node, silent=True)
    return known


def still_unleased(libraries, known):
    """What a server without "ha" asks again with its folder locks held, and
    before it opens a ledger: a node that began after check_unleased() (known:
    what that gave) may have found those locks free.  LeaseHeld: there is a
    newer epoch, and it is not RELEASED.  OSError: it is not known.
    Nothing is waited for: a node that begins from now on finds the locks, and
    goes (Holder.start).  One that finds a lock free because the connection of
    this server was lost is seen by its owner record (per_drive_owner)."""
    for library in libraries:
        directory = lease_directory(library.tape_directory)
        seen = None if reading.absent(directory) else _fresh(look_newest, directory)[0]
        # An SMB client may give the listing of some seconds ago, or say that
        # the folder is not there yet; a file that is opened by its name is
        # asked of the file server (Lease.superseded).
        while True:
            after, _ = _fresh(look_epoch, directory, (seen and seen.epoch or 0) + 1)
            if after.missing:
                break
            seen = after
            if seen.record is None:
                break
        if seen is None or seen.epoch == known.get(library.name):
            continue
        if seen.record is None and not seen.torn:
            raise OSError(errno.EIO, seen.error)
        if seen.record is None or seen.record['state'] != 'RELEASED':
            raise LeaseHeld(library.name, seen.epoch,
                            'UNKNOWN' if seen.record is None else seen.record['node'])


def _lease_warning(emit, library, epoch, node, verdict, watch):
    if verdict == 'RELEASED':
        text = 'IS RELEASED'
    elif verdict == 'SILENT':
        text = f'HAS A SILENT HOLDER (NO CHANGE IN {watch["seconds"]:g} S)'
    else:
        errors = '; '.join(watch['errors']) or f'{watch["torn"]} TORN READS'
        text = f'IS NOT READABLE ({errors})'
    logging.warning('ETAPE: THE LEASE OF THIS STORE (EPOCH %s, NODE %s) %s - STARTING '
                    'WITHOUT "ha"', epoch, node, text)
    emit({'event': 'lease_warning', 'library': library.name, 'epoch': epoch, 'node': node,
          'verdict': verdict, 'lease_directory': str(lease_directory(library.tape_directory))})


def _digest(path):
    return hashlib.sha256(reading.read_bytes(path)).hexdigest()


def emit_json(event):
    """An event, one line of the standard output.  Its end is in the same
    write: print() writes it apart, and with several threads (the monitors,
    the cloud tier) two events came out as one line that nobody can read."""
    print(json.dumps(event) + '\n', end='', flush=True)


class Holder:
    """The server's side of a node: the epoch it holds, its lease thread and
    its write permit (HA2_DESIGN 1.4 step 4, 2.3)."""

    def __init__(self, server_config, node, node_dir, epoch, emit=emit_json, door='', api='',
                 takeover=None):
        self.config = server_config
        self.ha = server_config.ha
        self.node = node
        self.node_dir = Path(node_dir)
        self.epoch = epoch
        self.emit = emit
        # S6 (HA2_DESIGN 4.1): the operator's take-over (parse_takeover):
        # the epoch is acquired how "operator", only over the previous
        # record the node's checks saw (its epoch, node_id and counter).
        self.takeover = takeover
        # S4 (HA2_DESIGN 1.2, 3.1): the node's door (its peer line, where the
        # other nodes' doors forward) and its HA API, written in the record.
        self.door, self.api = door or '', api or ''
        self.lock = None
        self.lease = None
        self.node_id = None
        self.running = None             # still_running() at the stop (F2); None: not known
        # S5 (HA2_DESIGN 5): the server's drain (per_drive_drain.Drain, made
        # when the libraries are open) and the node RELEASED names in "to".
        self.drain = None
        self.release_to = None
        # Design 181.3: what the node says of the certificates of its door.
        self.certificates = certs.Told('node', certs.NODE)

    def start(self):
        """Steps 1-3: server.lock, the epoch, the lease thread, the permit.
        NotTheHolder: exit 75; LeaseError or HaRefused: a refusal."""
        primary = self.config.primary.tape_directory
        fence.make_dir(self.node_dir, parents=True, exist_ok=True)
        self.lock = NodeLock(self.node_dir / SERVER_LOCK).acquire()
        refuse_folder_locks(self.config.libraries)
        self.node_id = node_identity(self.node_dir)
        # The store identity before the epoch: it exists, or it is made
        # here, through the fence; the lease names that store.
        store = store_identity(primary).hex().upper()
        self.lease = Lease(lease_directory(primary), node=self.node, node_id=self.node_id,
                           store=store, times=self.ha.times, config=_digest(self.config.path),
                           door=self.door, api=self.api, direct_io=self.ha.direct_io)
        note = self.takeover
        try:
            if note is None:
                self.lease.acquire(self.epoch)
            else:
                # S6: over the epoch the operator confirmed down, as the
                # node's checks left it; else exit 75 and nothing made.
                self.lease.acquire(self.epoch, how='operator', operator=note['operator'],
                                   expect={k: note[k] for k in ('epoch', 'node_id', 'counter')},
                                   note={k: note[k] for k in ('powered_off', 'fenced', 'silence')})
        except (EpochTaken, HeldElsewhere) as exc:
            raise NotTheHolder(str(exc)) from None
        self.lease.start(on_superseded=fence.trip, on_lapse=fence.trip)
        fence.install(self.lease, self.on_trip)
        if fence.tripped() is not None:             # a trip before the install
            self.on_trip(fence.tripped())
        try:
            # A server without "ha" that looked for an epoch before this one
            # was there may have its folders by now: one that looks from now on
            # sees it (still_unleased).
            refuse_folder_locks(self.config.libraries, LOCK_TRIES)
        except (NotTheHolder, HaRefused):
            self._give_back()
            raise
        self.emit({'event': 'ha_epoch', 'epoch': self.epoch, 'node': self.node,
                   'node_id': self.node_id, 'store': store, 'state': 'STARTING',
                   'from': self.lease.came_from, 'times': self.ha.times.describe(),
                   'lease_directory': str(self.lease.directory)})
        stopper = per_drive_lab.get(TEST_STOP_LEASE)
        if stopper:
            threading.Thread(target=self._test_stop, args=(stopper,), name='etape-ha-test',
                             daemon=True).start()
        return self

    def _give_back(self):
        """The epoch of a start that ends before anything was written under it.
        RELEASED says that nothing is pending, and this one can say so only
        when the epoch before it did, or there was none: else it ends as one
        whose server crashed, and who comes after waits as for that one."""
        fence.finish()
        if self.lease.came_from['how'] not in ('first', 'released'):
            return
        try:
            self.lease.release()
        except LeaseError as exc:
            logging.warning('ETAPE HA: EPOCH %d NOT RELEASED: %s', self.epoch, exc)

    def held(self):
        """Step 4: the server listens; the record says HELD, or will at the next
        beat when its write failed.  False: the permit had lapsed, and the fence
        ends this server: it says nothing of an epoch that it has not."""
        if not self.lease.set_state('HELD'):
            lapsed = self.lease.lapsed
            logging.warning('ETAPE HA: STATE HELD NOT WRITTEN FOR EPOCH %d: %s', self.epoch,
                            'THE PERMIT HAD LAPSED' if lapsed else self.lease.last_error)
            if lapsed:
                return False
        self.emit({'event': 'ha_held', 'epoch': self.epoch, 'node': self.node})
        return True

    def announce(self, verified, retained, journal=None):
        """S6 (HA2_DESIGN 4.1): after HELD, an operator's take-over says what
        it rebuilt: ETAPE HA: NODE b SERVES EPOCH n (m VOLUMES OF EPOCH n-1
        VERIFIED, k RETAINED), the event ha_takeover_served, and both lines
        of 4.1 in the admin journal (ha.takeover), under this permit.
        `verified`: the volumes left MOUNTED, read whole; `retained`: the
        volumes retained at this start.  Any other start: nothing."""
        origin = (self.lease.came_from if self.lease is not None else None) or {}
        if origin.get('how') != 'operator':
            return None
        took = takeover_text(self.node, self.epoch, origin)
        serves = served_text(self.node, self.epoch, origin, len(verified), len(retained))
        logging.warning('%s', serves)
        self.emit({'event': 'ha_takeover_served', 'epoch': self.epoch, 'node': self.node,
                   'from': origin, 'verified_count': len(verified),
                   'retained_count': len(retained),
                   # the first ANNOUNCE_LISTED of each (ha_verify has every one)
                   'verified': sorted(verified)[:ANNOUNCE_LISTED],
                   'retained': sorted(retained)[:ANNOUNCE_LISTED]})
        if journal is not None:
            request = {'from': origin, 'verified': len(verified), 'retained': len(retained)}
            for text, status in ((took, 202), (serves, 200)):
                try:
                    journal.record({'operator': origin.get('operator') or 'OPERATOR',
                                    'client': 'local', 'method': 'HA', 'path': 'ha.takeover',
                                    'request': request, 'status': status,
                                    'result': text[len('ETAPE HA: '):]})
                except Exception:
                    logging.exception('ETAPE HA: ha.takeover not journalled')
        return serves

    def test_hold_start(self, path):
        """Lab tests only (TEST_HOLD_START): wait before HELD while `path`
        exists; the record says STARTING and the lease renews."""
        said = False
        while os.path.exists(path):
            if not said:
                self.emit({'event': 'ha_test_start_held', 'epoch': self.epoch})
                said = True
            time.sleep(0.1)

    def config_saved(self):
        """Review of S4, F2: this server wrote the configuration file (the
        management API, design 53c): the record's "config"
        becomes the sha256 of the file as it is now, from the next renewal
        on, so a node started afterwards (it hashes the file it reads) is
        not refused CONFIGURATION DIFFERS FROM THE HOLDER'S.  The digest
        on a file that did not change is no change.  Returns it, or None."""
        lease = self.lease
        if lease is None:
            return None
        try:
            digest = _digest(self.config.path)
        except OSError as exc:
            logging.warning('ETAPE HA: THE CONFIGURATION IS NOT READ AFTER ITS CHANGE (%s): THE '
                            'RECORD OF EPOCH %d KEEPS ITS SHA-256', exc, self.epoch)
            return None
        if digest != lease.config:
            lease.set_config(digest)
            self.emit({'event': 'ha_config', 'epoch': self.epoch, 'config': digest})
        return digest

    def on_trip(self, reason):
        """The self-fence (HA2_DESIGN 2.3): the event, the log line, exit 76."""
        event = json.dumps({'event': 'ha_fenced', 'epoch': self.epoch, 'node': self.node,
                            'reason': str(reason)})
        exit_now(EXIT_FENCED, [('out', event),
                               ('log', f'ETAPE HA: WRITE PERMIT LOST ({reason}) - SERVER STOPS')])

    def release(self, running):
        """After the orderly shutdown: RELEASED, the last write.  0, or 76
        when the permit had lapsed or a newer epoch exists.  `running`
        (still_running(), review of S3 F2): the threads that could still
        write after their bounds; any (or None: not known) and RELEASED is
        not written: the fence trips (exit 76), so the next start is a
        restart that waits as after a fence."""
        if running is None or running:
            reason = (f'WRITERS STILL RUNNING AT THE STOP: {", ".join(running)}' if running
                      else 'THE STOP DID NOT SAY WHAT STILL RUNS')
            logging.error('ETAPE HA: EPOCH %d NOT RELEASED: %s', self.epoch, reason)
            self.emit({'event': 'ha_not_released', 'epoch': self.epoch, 'reason': reason})
            fence.trip(reason)                  # on_trip: exit 76
            self.close()
            return EXIT_FENCED
        fence.finish()
        try:
            self.lease.release(to=self.release_to)
        except LeaseError as exc:
            logging.error('ETAPE HA: EPOCH %d NOT RELEASED: %s', self.epoch, exc)
            self.emit({'event': 'ha_not_released', 'epoch': self.epoch, 'reason': str(exc)})
            self.close()
            return EXIT_FENCED
        self.emit({'event': 'ha_released', 'epoch': self.epoch, 'node': self.node,
                   'to': self.release_to})
        logging.warning('ETAPE HA: EPOCH %d RELEASED%s', self.epoch,
                        f' TO {self.release_to}' if self.release_to else '')
        self.close()
        return EXIT_RELEASED

    def close(self):
        if self.lease is not None:
            self.lease.close()
        if self.lock is not None:
            self.lock.close()

    def _test_stop(self, path):
        while not os.path.exists(path):
            time.sleep(0.1)
        self.lease.stop()
        self.emit({'event': 'ha_test_lease_stopped', 'epoch': self.epoch})

    def describe(self):
        return {'node': self.node, 'epoch': self.epoch, 'times': self.ha.times.describe()}

    def status(self):
        """S4: the "ha" of the server's /api/v1/status."""
        lease = self.lease
        return {'node': self.node, 'epoch': self.epoch,
                'state': lease.state if lease is not None else None}

    def command(self, command):
        """S5: a command of the node on the pipe (watch_parent): to the
        drain; before the libraries are open, refused in the record.  Or
        what it tells of its certificates (Node.tell_dates), with no answer."""
        if isinstance(command, dict) and 'certificates' in command:
            return self.certificates.tell(command['certificates'])
        drain = self.drain
        if drain is not None:
            return drain.command(command)
        ident = command.get('id') if isinstance(command, dict) else None
        if self.lease is not None and isinstance(ident, str) and ident.isalnum() and len(ident) <= 32:
            self.lease.reply = {'id': ident, 'ok': False, 'text': 'THE SERVER IS STARTING'}
            self.lease.publish()
        return None

    def live(self):
        """S4 (HA2_DESIGN 3.1): GET /api/v1/ha of the holder's server: its
        epoch, state and counter, the permit, the renewal latencies, the
        echo it writes; memory only, no I/O."""
        lease = self.lease
        if lease is None:
            return {'node': self.node, 'epoch': self.epoch, 'state': None}
        return {'node': self.node, 'node_id': self.node_id, 'epoch': self.epoch,
                'state': lease.state, 'counter': lease.counter,
                'permit_seconds': round(max(lease.remaining(), 0.0), 3),
                'renewal': {'last_ms': round(lease.beat_last_ms, 3),
                            'max_ms': round(lease.beat_max_ms, 3), 'late': lease.late,
                            'failures': lease.failures, 'reopens': lease.reopens,
                            'last_error': lease.last_error},
                'echo': dict(getattr(lease, '_echo', {}) or {}),
                'from': lease.came_from, 'door': self.door, 'api': self.api,
                'times': self.ha.times.describe(), 'fence': fence.tripped(),
                'directory': str(lease.directory),
                # S5: the drain (state, tries, volumes mounted, the deadline)
                # and the standbys a drain can hand the epoch over to
                'drain': self.drain.describe() if self.drain is not None else None,
                'standbys': lease.fresh_standbys(FRESH_STANDBY)}


def still_running(services=(), api=None, server=None):
    """Review of S3, F2: after the stop's closes (each with its bound), the
    names of the threads that could still write the store: a service's
    thread (the maintenance threads, the Keeper, the scrub, the retained
    monitors, the guard) still alive, those of a service with several (its
    still_running(): the cloud tier), the API's (ManagementApi.
    still_running) and the sessions' workers (the listener's run() ends
    them all before it sets `closed`)."""
    names = []
    for service in services:
        if callable(getattr(service, 'still_running', None)):
            names.extend(service.still_running())
            continue
        thread = getattr(service, '_thread', None) or getattr(service, 'thread', None)
        if isinstance(thread, threading.Thread) and thread.is_alive():
            names.append(thread.name)
    if api is not None:
        names.extend(api.still_running())
    if server is not None and not getattr(server, 'closed', False):
        names.append('etape-drive')
    return names


class OwnedFileGuard:
    """HA2_DESIGN 4.3: the holder's files written with write_atomic (the
    scratch state, the stand-alone catalog, the retained list, the scrub
    state) read again every GUARD_EVERY seconds, each folder by a thread of
    its own (one that does not answer stops the look at no other library),
    and those of a library before each of its reclaim and purge passes
    (ScratchMaintenance's guard); one changed behind the
    holder (a late write of an old holder) is ETAPE HA: LATE WRITE IN file
    - REPUBLISHED, an error in the log and the admin journal, and the file
    is written again from memory.  Review of S3, F3: a changed file may
    instead be a newer holder's (this holder resumed with frozen clocks:
    its permit still looks valid), so before each republish the lease is
    asked for a newer epoch (Lease.superseded: one unbuffered open and a
    listing); one found trips the fence (SUPERSEDED BY EPOCH n) and
    nothing is written."""

    def __init__(self, journal=None, every=GUARD_EVERY, emit=None, lease=None):
        self.journal = journal
        self.lease = lease
        self.every = every
        self.emit = emit or (lambda event: None)
        self._stop = threading.Event()
        self._thread = None
        self._looks = {}                # folder: the thread of its last look
        self.late = 0

    def check(self, folder=None):
        """One look, at the files of a library's folder or at all of them;
        those found late (each republished)."""
        late = fence.verify_owned(before_write=self._not_superseded, folder=folder)
        for path in late:
            text = f'ETAPE HA: LATE WRITE IN {path} - REPUBLISHED'
            logging.error('%s', text)
            self.late += 1
            self.emit({'event': 'ha_late_write', 'file': path})
            if self.journal is not None:
                try:
                    self.journal.record({'operator': 'SERVER', 'client': 'local', 'method': 'HA',
                                         'path': 'ha.late_write', 'request': {'file': path},
                                         'status': 500, 'result': text})
                except fence.Fenced:
                    raise
                except Exception:
                    logging.exception('ETAPE HA: the late write of %s not journalled', path)
        return late

    def _not_superseded(self, path):
        """F3: no republish over a newer holder's file.  A newer epoch trips
        the fence (in the server: exit 76) and raises Fenced."""
        if self.lease is None:
            return
        newer = self.lease.superseded()
        if newer:
            logging.error('ETAPE HA: %s CHANGED AND EPOCH %d EXISTS - NOT REPUBLISHED', path,
                          newer)
            fence.trip(f'SUPERSEDED BY EPOCH {newer}')
            fence.check()                       # tripped: raises Fenced

    def _run(self):
        while not self._stop.wait(self.every):
            for folder in sorted(fence.owned_folders()):
                look = self._looks.get(folder)
                if look is not None and look.is_alive():
                    continue                          # it has not come back
                look = threading.Thread(target=self._look, args=(folder,), daemon=True,
                                        name='etape-ha-guard-look')
                try:
                    look.start()
                except RuntimeError:                  # the system gives no more threads
                    logging.exception('ETAPE HA: owned-file guard look failed')
                else:
                    self._looks[folder] = look

    def _look(self, folder):
        try:
            self.check(folder)
        except fence.Fenced as exc:                   # HA2 2.2: no write permit
            if not self._stop.is_set():
                logging.error('ETAPE HA: owned-file guard ends: %s', exc)
            self._stop.set()
        except Exception:
            logging.exception('ETAPE HA: owned-file guard look failed')

    def start(self):
        self._thread = threading.Thread(target=self._run, name='etape-ha-guard', daemon=True)
        self._thread.start()
        return self

    def _threads(self):
        return [thread for thread in (self._thread, *list(self._looks.values()))
                if thread is not None]

    def close(self):
        self._stop.set()
        end = time.monotonic() + 5
        for thread in self._threads():
            thread.join(max(0.0, end - time.monotonic()))

    def still_running(self):
        return [thread.name for thread in self._threads() if thread.is_alive()]


@contextlib.contextmanager
def tool_epoch(server_config, node='TOOL'):
    """HA2_DESIGN 1.5: an offline tool that writes a store whose
    configuration has "ha".  Refused (HaRefused) while the newest epoch is
    not RELEASED; otherwise the tool runs inside an epoch of its own (how
    "tool"), with its write permit, released at its end.  Without "ha":
    nothing (yields None)."""
    ha = server_config.ha
    if ha is None:
        yield None
        return
    primary = server_config.primary.tape_directory
    directory = lease_directory(primary)
    seen = look_newest(directory, direct_io=ha.direct_io)
    if seen.epoch is not None:
        if seen.record is None:
            raise HaRefused(f'ETAPE HA: EPOCH {seen.epoch} IS NOT READABLE ({seen.error}): NOT RUN')
        if seen.record['state'] != 'RELEASED':
            raise HaRefused(f'ETAPE HA: EPOCH {seen.epoch} IS HELD BY {seen.record["node"]} '
                            f'({seen.record["state"]}): STOP ITS SERVER FIRST')
    epoch = (seen.epoch or 0) + 1
    lease = Lease(directory, node=node, node_id=f'tool-{uuid.uuid4().hex}',
                  store=store_identity(primary).hex().upper(), times=ha.times,
                  config=_digest(server_config.path), direct_io=ha.direct_io)
    try:
        lease.acquire(epoch, how='tool')
    except EpochTaken as exc:
        raise HaRefused(f'ETAPE HA: {exc}: NOT RUN') from None

    def on_trip(reason):
        exit_now(EXIT_FENCED, [('err', f'ETAPE HA: WRITE PERMIT LOST ({reason}) - TOOL STOPS')])

    lease.start(on_superseded=fence.trip, on_lapse=fence.trip)
    fence.install(lease, on_trip)
    lease.set_state('HELD')
    try:
        yield lease
    finally:
        fence.finish()
        try:
            lease.release()
        except LeaseError as exc:
            exit_now(EXIT_FENCED, [('err', f'ETAPE HA: EPOCH {epoch} NOT RELEASED: {exc}')])
