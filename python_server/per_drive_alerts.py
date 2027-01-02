"""The alerts of the server: what is wrong now, and who has been told (design
175.4 to 175.6).

An alert is a state, not a line of the log: it begins, it may change and it
ends.  CONDITIONS has a row for each.  A thread, `etape-alerts`, looks every
INTERVAL seconds at what the other parts of the server already have in memory
and gives it to the AlertBook, the table of the active ones.  What is sent to
a destination is the difference between that table and what it already knows,
so a destination that was away hears at the end only what is still true or
what it never heard of.

Nobody hears of a server that is dead.  With heartbeat_minutes each destination
is told every so many that it is alive (design 181.6): it is the lack of that
message what the monitor of the site has to say.

It never touches a folder, a socket nor a lock that somebody has while a
folder is written: who holds a tape session only leaves a note (AlertBook.note,
an entry of a dictionary).  The senders have a thread for each destination
(`etape-alert-<name>`), and one more thread, `etape-alerts-state`, reads and
writes the one file, `.etape-alerts.json` of the first library: a folder or a
destination that does not answer delays its own thread and nothing else.

What it does not alert on: a stop that was asked for (the table stays as it is
from that moment on), a DEACTIVATE of z/OS, and what no source has been able to
say yet since the start.

When a source fails, its alerts stay as they are and one line says so.  When
the file cannot be read, the server goes on without its history: an alert that
is told twice is better than one that is lost.  Without this module the tapes
are served the same.
"""
from collections import deque
import hashlib
import json
import logging
import math
from pathlib import Path
import random
import threading
import time
from typing import NamedTuple

from per_drive_alertconfig import AlertsConfiguration, SEVERITIES
from per_drive_alertsend import Refused, Stopped, next_delay, sender
from per_drive_awaited import AwaitedLibrary, REASONS
from per_drive_certs import PROBLEMS, ending_text
from per_drive_diskspace import size_text
from per_drive_drain import FRESH_STANDBY
import per_drive_fence as fence
from per_drive_layout import state_path
from per_drive_ownership import unit_label
from per_drive_protocol import CONTROL_DEVICE
import per_drive_reading as reading
from per_drive_times import epoch, utc_stamp
from per_drive_tls import CLEAR
from per_drive_version import product_version
from per_drive_zosclock import LIMIT, difference_text

STATE = '.etape-alerts.json'
INTERVAL = 5                        # seconds between two looks, and between two writes
HISTORY = 60                        # seconds that the state file has to be read
GRACE = 5                           # seconds that a stop gives to what is not sent yet
ENDS = 1                            # seconds more for a thread to see that it is over
LAST_WRITE = 10                     # seconds that a stop gives to the state file
WRITE_AGAIN = 60                    # seconds after a write of it that failed
NEWS = 300                          # seconds between two changes for what is new in a list
SHOWN = 20                          # volumes or units in one alert
KEPT = 256                          # ended alerts that wait for a destination
RECENT, DELIVERIES = 100, 50        # what the API shows of the past
TEST_EVERY = 10                     # seconds between two tests
IDLE = 60                           # seconds: a repetition is late by this at most
BEAT_AGAIN = 300                    # seconds after one that says "alive" and was not taken
REFUSED_FOR, REFUSED_TIMES = 1800, 2    # of a command that RMM refuses, to say it (181.4)
FREES_ITSELF = 900                  # seconds of a volume that waits for its folder (D240)
API_ERRORS, API_WINDOW = 5, 300     # answers with an internal error, in these seconds
LOGIN_FAILURES, LOGIN_WINDOW = 10, 600      # wrong passwords, in these seconds (SEC-05)
# And of who goes at the pace that the locks allow: as many in these, still at it.
LOGIN_SLOW, SLOW_WINDOW, SLOW_LAST = 20, 6 * 3600, 1800
TLS_REFUSED = 5                     # refusals of a system in per_drive_tls's WINDOW
# What per_drive_diskspace says of a folder that answers and gives no size.
NO_SIZE = 'the file system reports no size'
RANK = {name: rank for rank, name in enumerate(reversed(SEVERITIES))}       # critical first


class Found(NamedTuple):
    """What a source says of what is wrong.  items: the names of what is,
    where the alert has a list of them; severity: None, that of its row."""
    text: str
    details: dict = {}
    items: tuple = ()
    severity: str = None


class TestRefused(Exception):
    """A test that is not sent.  status: the one of the API's answer."""

    def __init__(self, status, text, retry_after=None):
        super().__init__(text)
        self.status, self.retry_after = status, retry_after


def _library(name):
    return f'LIBRARY {name}: '


def _system(name):
    return f'SYSTEM {name}: ' if name else 'Z/OS: '


def _count(number, what):
    return f'{number} {what}' if number == 1 else f'{number} {what}S'


# -- the sources ---------------------------------------------------------------------
#
# Each gives {what it is of: Found, False (all is well) or None (it cannot say)}.
# One that is not in it any more, as a library that was removed, is well.

def _missing(alerts):
    """Of a library that is not in service only this is said: the alerts of its
    folder and of its scratch volumes end."""
    return {config.name: Found(f'{_library(config.name)}IT IS NOT IN SERVICE: '
                               f'{REASONS[store.reason]}', {'reason': store.reason})
            for config, store in alerts.router.libraries if isinstance(store, AwaitedLibrary)}


def _unread(alerts):
    """{library: None} of those: nobody can say what is wrong in them, and an
    alert of the server before this one is not over for that."""
    return {config.name: None for config, store in alerts.router.libraries
            if isinstance(store, AwaitedLibrary)}


def _folders(alerts):
    monitor, out = alerts.router.disk_space, {}
    for config, store in alerts.router.libraries:
        if isinstance(store, AwaitedLibrary):
            continue
        entry, seconds = monitor.reading(config.name), int(monitor.silent(config.name))
        if not seconds and (entry is None or entry['state'] == 'unknown' and 'error' not in entry):
            out[config.name] = None                 # not looked at yet
        elif not seconds and (entry['state'] != 'unknown' or entry['error'] == NO_SIZE):
            out[config.name] = False
        else:
            out[config.name] = Found(
                _library(config.name) + (f'ITS FOLDER HAS NOT ANSWERED FOR {seconds} SECONDS'
                                         if seconds else 'ITS FOLDER CANNOT BE READ'),
                {'seconds': seconds})
    return out


def _disks(alerts):
    out = {}
    for config, _ in alerts.router.libraries:
        entry = alerts.router.disk_space.reading(config.name)
        if entry is None or entry['state'] == 'unknown':
            out[config.name] = None
        elif entry['state'] == 'ok':
            out[config.name] = False
        else:
            out[config.name] = Found(
                f'{_library(config.name)}ITS DISK IS {entry["used_percent"]:.1f} % FULL, '
                f'{size_text(entry["free_bytes"])} FREE', entry, severity=entry['state'])
    return out


def _refused(alerts):
    """Design 180: refuse_scratch_percent.  A folder that is not read now goes
    on as it was."""
    out = {}
    for config, _ in alerts.router.libraries:
        entry = alerts.router.disk_space.reading(config.name)
        if entry is None or entry['state'] == 'unknown':
            out[config.name] = None
        else:
            out[config.name] = entry['refusing_scratch'] and Found(
                _library(config.name) + 'IT TAKES NO NEW SCRATCH MOUNTS, ITS DISK IS TOO FULL', entry)
    return out


def _scratch(alerts):
    out = {}
    for config, store in alerts.router.libraries:
        if not getattr(config, 'standalone', False) or isinstance(store, AwaitedLibrary):
            continue
        entry = alerts.router.scratch_supply.library(config.name)
        if entry is None or entry['state'] == 'ok':
            out[config.name] = None if entry is None else False
            continue
        few = {medium: of for medium, of in entry['media'].items() if of['state'] != 'ok'}
        details = {'scratch': sum(of['scratch'] for of in entry['media'].values()),
                   'media': sorted(few)}
        if entry['state'] == 'empty':
            out[config.name] = Found(_library(config.name) + 'IT HAS NO SCRATCH VOLUME', details,
                                     severity='critical')
        else:
            out[config.name] = Found(
                _library(config.name) + 'FEW SCRATCH VOLUMES: ' + ', '.join(
                    f'{medium} {of["scratch"]} (THRESHOLD {of["threshold"]})'
                    for medium, of in sorted(few.items())), details)
    return out


def _retained(alerts):
    out, now = {}, alerts.wall()
    for config, store in alerts.router.libraries:
        monitor = getattr(store, 'retained_monitor', None)
        if monitor is None:
            out[config.name] = None
            continue
        # One whose folder failed at the start is read again, and frees itself.
        volumes = tuple(volume for volume, entry in monitor.volumes.items()
                        if not (entry['source'] == 'startup' and volume in monitor.waited
                                and 0 <= now - (epoch(entry['since']) or 0) < FREES_ITSELF))
        out[config.name] = volumes and Found(
            f'{_library(config.name)}{_count(len(volumes), "VOLUME")} RETAINED', {}, volumes)
    return out


def _sessions(alerts):
    """(system, whether its control session is live, its units connected, how
    the last control session ended or None) of each system."""
    router = alerts.router
    for system in router.systems or (None,):
        devices = [device for device, _ in router.sessions_of(system)]
        yield (system, CONTROL_DEVICE in devices,
               sum(device != CONTROL_DEVICE for device in devices), router.ended(system))


def _unreachable(alerts):
    out = {}
    for system, control, units, ended in _sessions(alerts):
        if control or units:
            out[system] = False
        elif ended is None:
            out[system] = None                      # not seen since the start
        else:
            # Units that close in order after a control session that was lost
            # are a DEACTIVATE too.
            last = alerts.router.last_end(system)
            out[system] = not {ended['how'], last['how']} & {'closed', 'stop'} and Found(
                _system(system) + 'ITS CONNECTION WAS LOST AND IT HAS NO SESSION',
                {'how': last['how'], 'at': utc_stamp(last['when'])})
    return out


def _control_lost(alerts):
    out = {}
    for system, control, units, ended in _sessions(alerts):
        if control or not units:
            out[system] = False if control or ended is not None else None
        else:
            out[system] = Found(f'{_system(system)}{_count(units, "UNIT")} CONNECTED AND NO '
                                'CONTROL SESSION', {'connected': units})
    return out


def _tls(alerts):
    """Design 114: a system with "tls" whose sessions come in clear, and one that
    is refused again and again.  None: an address that is of no system, and the
    files of the server, when they changed and do not serve."""
    router, out = alerts.router, {}
    tls = getattr(router, 'etp2_tls', None)
    if tls is None:
        return out
    used, opened = tls.used, tls.sessions()
    for system in (*router.systems, None):
        clear = opened.get((system, CLEAR), 0) if system in used else 0
        refused = tls.recent(system)
        said = [f'{_count(clear, "SESSION")} IN CLEAR'] if clear else []
        if refused >= TLS_REFUSED:
            said.append(f'{refused} CONNECTIONS REFUSED FOR THEIR TLS IN '
                        f'{tls.WINDOW / 60:g} MINUTES: {tls.why(system)}')
        out[system] = bool(said) and Found(
            (_system(system) if system else 'AN ADDRESS THAT IS OF NO SYSTEM: ') + '; '.join(said),
            {'clear': clear, 'refused': refused})
    why, others = tls.not_taken, out[None]
    if why:
        text = f'ITS TLS FILES CHANGED AND ARE NOT TAKEN: {why}'
        out[None] = Found(f'{text}; {others.text}' if others else text,
                          {'clear': 0, 'refused': tls.recent(None)})
    return out


def _audit(alerts):
    journal = alerts.router.audit
    if journal is not None and journal.failed is None:
        return {None: False}
    if journal is not None and journal.unasked:
        return {None: None}                         # its first write will say
    return {None: Found('THE AUDIT JOURNAL ' + (
        'WAS NOT OPENED AT THE START' if journal is None else 'CANNOT BE WRITTEN'),
        {'reason': 'not_opened' if journal is None else 'failed'})}


def _mismatches(alerts):
    scrub, router = getattr(alerts.router, 'scrub', None), alerts.router
    if scrub is None:
        return {}
    names = {Path(config.tape_directory): config.name for config, _ in router.libraries}
    out = _unread(alerts)
    for library in scrub.libraries:
        name, volumes = names[library.directory], library.mismatches
        out[name] = None if volumes is None else bool(volumes) and Found(
            f'{_library(name)}{_count(len(volumes), "IMAGE")} NOT AS WRITTEN', {}, tuple(volumes))
    return out


def _late(alerts):
    """Design 179: the check in the background goes slower than its days ask."""
    scrub = getattr(alerts.router, 'scrub', None)
    if scrub is None:
        return {}
    out = _unread(alerts)
    for config, _ in alerts.router.libraries:
        if config.name not in out:
            seen = scrub.view(config.tape_directory)
            out[config.name] = seen['late'] and Found(
                f'{_library(config.name)}AN IMAGE HAS NOT BEEN CHECKED SINCE {seen["oldest"]}, AND '
                f'EACH IS TO BE EVERY {seen["days"]:g} DAYS',
                {'oldest': seen['oldest'], 'days': seen['days']})
    return out


def _fenced(alerts):
    units = tuple(map(unit_label, list(alerts.listener.quarantined_devices)))
    return {None: units and Found(f'{_count(len(units), "UNIT")} OUT OF USE UNTIL THE SERVER IS '
                                  'STARTED AGAIN', {}, units)}


def _listener(alerts):
    """accept() failing is seen by its count: it goes up while somebody waits
    to be taken, and one connection that failed alone moves it once."""
    server = alerts.listener
    before, alerts.accept_errors = alerts.accept_errors, server.accept_errors
    failing = server._accept_said is not None and server.accept_errors > before
    return {None: (failing or not server.accepting) and Found(
        'THE PORT OF THE TAPE UNITS TAKES NO CONNECTIONS')}


def _clouds(alerts):
    tier = alerts.router.cloud
    if tier is None or tier.settings is None:
        return []
    return [library for library in tier.all() if tier.serves(library)]


def _cloud_failing(alerts):
    out = _unread(alerts)
    for library in _clouds(alerts):
        state, paused = library.state, alerts.router.cloud.paused is not None
        # 'ok' before the first check is only that nothing has failed yet.
        out[library.name] = None if state is None or state == 'ok' and library.check is None else (
            state in ('failing', 'behind') and not paused and Found(
                _library(library.name) + 'ITS COPIES TO THE CLOUD ' + (
                    'FAIL' if state == 'failing' else 'ARE LATE'), {'state': state}))
    return out


def _cloud_missing(alerts):
    out = _unread(alerts)
    for library in _clouds(alerts):
        check = library.check
        volumes = {*library.elsewhere, *(check['missing'] if check else ())}
        if not volumes and check is None:
            out[library.name] = None                # not checked since the start
        else:
            out[library.name] = bool(volumes) and Found(
                f'{_library(library.name)}THE ONLY COPY OF {_count(len(volumes), "TAPE")} IS NOT '
                'IN THE CLOUD', {}, tuple(volumes))
    return out


def _partial(alerts):
    out = _unread(alerts)
    for config, store in alerts.router.libraries:
        if config.name in out:
            continue
        problems = tuple(getattr(store, 'problems', ()))
        out[config.name] = problems and Found(_library(config.name) + 'NOT LOADED AT THE START',
                                              {}, problems)
    return out


def _api_errors(alerts):
    if alerts.api is None:
        return {}
    count = alerts.api.errors.within(API_WINDOW)
    return {None: count >= API_ERRORS and Found(
        f'{count} REQUESTS OF THE MANAGEMENT API ENDED WITH AN INTERNAL ERROR IN '
        f'{API_WINDOW // 60} MINUTES', {'count': count})}


def _login_failures(alerts):
    """SEC-05: never of whom.  The admin journal has the names and from where."""
    if alerts.api is None:
        return {}
    within, lately = alerts.api.login_failures.within, f'{LOGIN_WINDOW // 60} MINUTES'
    count, addresses = within(LOGIN_WINDOW)
    enough = count >= LOGIN_FAILURES
    if not enough and within(SLOW_LAST)[0]:
        lately = f'{SLOW_WINDOW // 3600} HOURS'
        count, addresses = within(SLOW_WINDOW)
        enough = count >= LOGIN_SLOW
    return {None: enough and Found(
        f'{count} FAILED LOGINS TO THE MANAGEMENT API IN {lately}, FROM '
        f'{addresses} ADDRESS{"" if addresses == 1 else "ES"}',
        {'count': count, 'addresses': addresses})}


def _users_missing(alerts):
    """D270: a server that had users and has none, or cannot read them."""
    if alerts.api is None:
        return {}
    lost = alerts.api.users_lost()
    return {None: lost and Found(
        ('THE USERS OF THE MANAGEMENT API ARE GONE: THEIR FILE HAS NONE' if lost == 'gone' else
         'THE FILE OF THE USERS OF THE MANAGEMENT API CANNOT BE READ') + ', AND NOBODY CAN SIGN IN')}


def _draining(alerts):
    """Design 187: a planned end that waits.  It is said after a minute: most
    find their moment sooner, and the server ends."""
    planned = getattr(alerts.api, 'planned', None)
    drain = planned and planned.summary()
    return {None: bool(drain) and Found(
        f'A PLANNED {drain["action"].upper()} OF THE SERVER WAITS FOR NO VOLUME TO BE MOUNTED',
        {'action': drain['action'], 'ends': drain['ends'], 'mounted': drain['mounted']})}


def _undelivered(alerts):
    out = {}
    for name, state, waiting, silent in alerts.book.reach():
        if state == 'failing' and waiting:
            out[name] = Found(f'DESTINATION {name}: IT DOES NOT TAKE THE ALERTS, '
                              f'{_count(waiting, "MESSAGE")} WAITING',
                              {'destination': name, 'waiting': waiting})
        elif silent:                    # not even that the server is alive (181.6)
            out[name] = Found(f'DESTINATION {name}: IT DOES NOT TAKE THE ALERTS',
                              {'destination': name, 'waiting': 0})
        else:
            # Nothing waits for it: whether it takes them is not known.
            out[name] = None if state == 'failing' or waiting and state == 'idle' else False
    return out


def _still(alerts, name, unknown):
    """What a source says when it finds nothing wrong: False, or None if the
    alert is of one of those of which nobody can say it, as after a start."""
    alert = alerts.book.active.get(name)
    return {None: None if alert is not None and alert.items & unknown else False}


def _certificates(alerts):
    """Design 181.2: the certificates that end, all in one alert, with the
    severity of the worst."""
    looked = alerts.router.certificates
    if looked is None:
        return {}
    ending = looked.ending()
    if not ending:
        return _still(alerts, 'certificate.ending', looked.unknown()[1])
    first, uses = ending[0], tuple(row.use for row in ending)
    text = 'A CERTIFICATE' if len(ending) == 1 else (
        f'OF {len(ending)} CERTIFICATES THAT END, THE FIRST')
    return {None: Found(
        f'{text} {ending_text(first.ends, alerts.wall())} ({utc_stamp(first.ends)})',
        {'ends': utc_stamp(first.ends), 'days': first.days}, uses,
        'critical' if 'critical' in [row.severity for row in ending] else 'warning')}


def _certificates_refused(alerts):
    """Design 181.3: what the files have now is not in service.  After a
    restart with a bad one in them there is none before it: with no API, this
    alert is what says so."""
    looked = alerts.router.certificates
    if looked is None:
        return {}
    refused = looked.refused()
    if not refused:
        return _still(alerts, 'certificate.refused', looked.unknown()[0])
    reason = refused[min(refused)]
    text = ('AND THE MANAGEMENT API IS NOT STARTED' if alerts.api is None and 'api' in refused
            else 'THE ONE BEFORE GOES ON')
    return {None: Found(f'A NEW CERTIFICATE IS NOT USED ({PROBLEMS[reason]}), {text}',
                        {'reason': reason}, tuple(refused))}


def _refused_by_rmm(alerts):
    """Design 181.4: a command that RMM refused twice at least, for half an
    hour in which z/OS asked it.  One that is refused for less is not over, nor
    is it an alert."""
    out = _unread(alerts)
    for config, store in alerts.router.libraries:
        agent = getattr(store, 'rmm', None)
        if config.name in out or agent is None or not agent.enabled:
            continue
        refused = agent.refusals()
        long = {volume: one for volume, one in (refused or {}).items()
                if one.times >= REFUSED_TIMES and one.last - one.since >= REFUSED_FOR}
        if not long:
            out[config.name] = None if refused is None or refused else False
            continue
        oldest = min(long.values(), key=lambda one: one.since)
        out[config.name] = Found(
            f'{_library(config.name)}RMM REFUSES THE COMMANDS OF {_count(len(long), "VOLUME")} '
            f'(RC {oldest.rc} REASON {oldest.reason})',
            {'rc': oldest.rc, 'reason': oldest.reason}, tuple(long))
    return out


def _no_standby(alerts):
    """Design 181.4: of a node of high availability.  One in maintenance does
    not take over either."""
    if alerts.holder is None:
        return {}
    return {None: not alerts.holder.lease.fresh_standbys(FRESH_STANDBY) and Found(
        'NO OTHER NODE WAITS TO TAKE OVER: IF THIS ONE FAILS, THE TAPES ARE NOT SERVED')}


def _clocks(alerts):
    """Design 181.5: what each z/OS said of its clock, against this one."""
    clocks, out = alerts.router.clocks, {}
    for system in alerts.router.systems or (None,):
        ahead = clocks.ahead(system)
        out[system] = None if ahead is None else abs(ahead) > LIMIT and Found(
            f'{_system(system)}ITS UTC TIME IS {difference_text(ahead)}',
            {'seconds': round(ahead), 'at': utc_stamp(clocks.when(system))})
    return out


class Condition(NamedTuple):
    """An alert.  of: what its key names ('library', 'system', 'destination';
    None: the server).  after, clear: for how many seconds without a break it
    has to be true to begin, and false to end.  fields: all that its details
    may say.  source: None, only a note says it.  items: the field with the
    list of what is wrong; a new one in it is a change.  adds: the field that
    is the sum of its notes, and the {} of their text."""
    name: str
    of: str
    severity: str
    after: float
    clear: float
    fields: tuple
    source: object
    items: str = None
    adds: str = None


CONDITIONS = (
    Condition('folder.silent', 'library', 'critical', 60, 30, ('seconds',), _folders),
    Condition('disk.space', 'library', 'warning', 0, 0,
              ('used_percent', 'free_bytes', 'total_bytes'), _disks),
    Condition('scratch.supply', 'library', 'warning', 0, 0, ('scratch', 'media'), _scratch),
    Condition('scratch.refused', 'library', 'critical', 0, 0,
              ('used_percent', 'refuse_scratch_percent'), _refused),
    Condition('volume.retained', 'library', 'warning', 60, 10, ('count', 'volumes'), _retained,
              'volumes'),
    Condition('zos.unreachable', 'system', 'critical', 120, 0, ('how', 'at'), _unreachable),
    Condition('zos.control_lost', 'system', 'warning', 120, 0, ('connected',), _control_lost),
    Condition('zos.tls', 'system', 'warning', 60, 60, ('clear', 'refused'), _tls),
    Condition('audit.stopped', None, 'critical', 60, 0, ('reason',), _audit),
    Condition('audit.gap', 'system', 'warning', 0, 3600, ('lost', 'count', 'units'), None,
              'units', 'lost'),
    Condition('image.mismatch', 'library', 'critical', 0, 60, ('count', 'volumes'), _mismatches,
              'volumes'),
    Condition('image.late', 'library', 'warning', 3600, 0, ('oldest', 'days'), _late),
    Condition('mount.loop', 'library', 'warning', 0, 3600, ('count', 'volumes', 'unit', 'mounts'),
              None, 'volumes'),
    Condition('unit.fenced', None, 'warning', 30, 0, ('count', 'units'), _fenced, 'units'),
    Condition('listener.stopped', None, 'critical', 30, 30, (), _listener),
    Condition('cloud.failing', 'library', 'warning', 900, 300, ('state',), _cloud_failing),
    Condition('cloud.missing', 'library', 'critical', 0, 60, ('count', 'volumes'), _cloud_missing,
              'volumes'),
    # What was not loaded stays so until the next start, which looks again.
    Condition('library.partial', 'library', 'warning', 0, 0, ('count', 'problems'), _partial,
              'problems'),
    Condition('library.missing', 'library', 'critical', 60, 0, ('reason',), _missing),
    Condition('api.errors', None, 'warning', 0, 900, ('count',), _api_errors),
    Condition('login.failures', None, 'warning', 0, 900, ('count', 'addresses'), _login_failures),
    Condition('users.missing', None, 'critical', 0, 0, (), _users_missing),
    Condition('server.unclean_stop', None, 'warning', 0, 3600, (), None),
    Condition('server.draining', None, 'warning', 60, 0, ('action', 'ends', 'mounted'), _draining),
    Condition('server.drain_expired', None, 'warning', 0, 3600, ('action', 'mounted'), None),
    Condition('alerts.undelivered', 'destination', 'warning', 900, 0, ('destination', 'waiting'),
              _undelivered),
    Condition('certificate.ending', None, 'warning', 0, 0, ('ends', 'days', 'count', 'uses'),
              _certificates, 'uses'),
    Condition('certificate.refused', None, 'warning', 120, 0, ('reason', 'count', 'uses'),
              _certificates_refused, 'uses'),
    Condition('rmm.refused', 'library', 'warning', 0, 0, ('rc', 'reason', 'count', 'volumes'),
              _refused_by_rmm, 'volumes'),
    Condition('ha.no_standby', None, 'warning', 600, 0, (), _no_standby),
    Condition('zos.clock', 'system', 'warning', 60, 0, ('seconds', 'at'), _clocks),
)


# -- the table -----------------------------------------------------------------------

def _together(row, found, before):
    """A note after another of the same alert, whose details are `before`."""
    if row is None or row.adds is None:
        return found
    return found._replace(details=dict(found.details, **{
        row.adds: found.details.get(row.adds, 0) + before.get(row.adds, 0)}))


class Alert:
    """One that is active, or that was.  Only the book changes it."""

    def __init__(self, row, scope, severity, raised):
        self.row, self.scope, self.severity, self.raised = row, scope, severity, raised
        self.key = row.name if scope is None else f'{row.name}/{scope}'
        self.text, self.details, self.ended = '', {}, None
        self.found = None           # what was said last of it
        self.revision = 1           # up by one with each change that is told
        self.items = frozenset()    # what is wrong now
        self.told = frozenset()     # of them, those that the last revision had
        self.before = frozenset()   # and those that were in the one before it
        self.moved = 0.0            # when that revision was made (clock)
        self.last = 0.0             # when it was last true (wall)
        self.quiet = None           # since when it is not (clock)
        self.unproven = False       # it comes from the file: no source has said it yet

    def public(self):
        """As the API gives it."""
        of = {kind: self.scope if self.row.of == kind else None
              for kind in ('library', 'system', 'destination')}
        out = {'key': self.key, 'alert': self.row.name, 'severity': self.severity, **of,
               'since': self.raised, 'text': self.text, 'details': self.details}
        return out if self.ended is None else dict(out, ended=self.ended)

    def saved(self):
        """As the state file has it."""
        return {'alert': self.row.name, 'scope': self.scope, 'severity': self.severity,
                'raised': self.raised, 'ended': self.ended, 'revision': self.revision,
                'last': utc_stamp(self.last), 'text': self.text, 'details': self.details,
                'items': sorted(self.told)}

    @classmethod
    def load(cls, data, rows):
        """The one of the file, or None: it is not an alert of this server
        now.  An exception on what is not one of saved()."""
        stamps = [data['raised'], data['last'], *([data['ended']] if data['ended'] else [])]
        if (data['severity'] not in SEVERITIES or None in map(epoch, stamps)
                or not all(isinstance(data[name], kind) for name, kind in (
                    ('text', str), ('details', dict), ('revision', int), ('items', list)))
                or not all(isinstance(item, str) for item in data['items'])
                or not isinstance(data['scope'], (str, type(None)))):
            raise ValueError('not an alert')
        row = rows.get(data['alert'])
        if row is None:
            return None
        alert = cls(row, data['scope'], data['severity'], data['raised'])
        alert.text, alert.revision, alert.ended = data['text'], data['revision'], data['ended']
        alert.details = {name: value for name, value in data['details'].items()
                         if name in row.fields}
        alert.items = alert.told = alert.before = frozenset(data['items'])
        alert.last, alert.moved = epoch(data['last']), float('-inf')
        return alert


class Debt(NamedTuple):
    """A message in course.  alert None: a test, or that the server is alive."""
    message: dict
    alert: Alert
    change: str
    revision: int
    row: dict = None


class Post:
    """A destination: what it knows, what it has to be told and how it went."""

    def __init__(self, destination, sends):
        self.to, self.name, self.sender = destination, destination.name, sends
        self.knows = {}             # key: the revision it has, and when it was sent
        self.ended = []             # the alerts that are over and it has to be told
        self.tests = deque()        # the rows of the tests that were asked for
        self.rows = {}              # (key, raised): the row of a message that is not sent yet
        self.failures, self.due = 0, float('-inf')      # in a row, and when it is tried again
        self.beat = float('-inf')   # when it has to be told that the server is alive
        self.silent = False         # one that said so failed, and it has taken nothing since
        self.behind = {}            # key: its place, the last that was refused the last
        self.error = self.last_sent = None
        self.sent = self.failed = self.dropped = 0
        self.unsaid = 0             # dropped, and no message has told it so
        self.wake = threading.Event()

    @property
    def state(self):
        return 'failing' if self.error else 'ok' if self.last_sent else 'idle'


class AlertBook:
    """The active alerts, and what each destination knows of them.  Memory
    only: its lock is never held while something is sent, written or logged.

    clock: seconds that only go up, for all that is a time between two moments;
    wall: the time of day, for what is shown and for what outlives the
    process."""

    def __init__(self, posts=(), mute=(), repeat_hours=0, server=None, emit=None,
                 clock=time.monotonic, wall=time.time, draw=random.random, heartbeat_minutes=0):
        self.posts, self.mute = tuple(posts), tuple(sorted(mute))
        self.rows = {row.name: row for row in CONDITIONS if row.name not in self.mute}
        self.repeat, self.heartbeat = repeat_hours * 3600, heartbeat_minutes * 60
        self.server = server or {'name': '', 'version': product_version(), 'store_id': None}
        self.emit = emit or (lambda event: None)
        self.clock, self.wall, self.draw = clock, wall, draw
        self.dirty = threading.Event()          # the state file is not what it was
        self.ready = False                      # the history is known, or given up
        self.frozen = False
        self.looked = None
        self.active = {}                        # key: Alert
        self.recent = deque(maxlen=RECENT)
        self.deliveries = {}                    # n: row, the last ones
        self._since = {}                        # (row, scope): since when, one that has not begun
        self._lock, self._noting, self._notes = threading.Lock(), threading.Lock(), {}
        self._n, self._tested = 0, float('-inf')

    # -- what is known ---------------------------------------------------------
    def note(self, name, scope, found):
        """What a source cannot find later: it was, a moment ago.  For any
        thread, that of a tape session too: it waits for nothing and never
        raises."""
        try:
            with self._noting:
                before = self._notes.get((name, scope))
                if before is not None:
                    found = _together(self.rows.get(name), found, before.details)._replace(
                        items=tuple({*found.items, *before.items}))
                self._notes[name, scope] = found._replace(items=tuple(found.items))
        except Exception:
            logging.exception('ETAPE alerts: a note of %s was lost', name)

    def observe(self, readings):
        """A look: {condition: what its source gave}; one that is not there
        could not be asked, and its alerts stay as they are."""
        said, now = [], self.clock()
        with self._lock:
            if self.frozen:
                return
            if self.looked is None and self.heartbeat:
                for post in self.posts:
                    post.wake.set()
            self.looked = now
            if self.ready:
                with self._noting:
                    notes, self._notes = self._notes, {}
                readings = dict(readings)
                for (name, scope), found in notes.items():
                    readings.setdefault(name, {})[scope] = found
            for row in self.rows.values():
                reading = readings.get(row.name, {} if row.source is None else None)
                if reading is None:
                    continue
                scopes = {*reading, *(scope for name, scope in self._since if name == row.name),
                          *(alert.scope for alert in self.active.values() if alert.row is row)}
                for scope in sorted(scopes, key=str):
                    self._judge(row, scope, reading.get(scope, False), now, said)
        self._say(said)

    def _judge(self, row, scope, found, now, said):
        ident = row.name, scope
        alert = self.active.get(row.name if scope is None else f'{row.name}/{scope}')
        if found is None:
            self._since.pop(ident, None)
            if alert is not None:
                alert.quiet = None
        elif not found:
            self._since.pop(ident, None)
            if alert is not None:
                if alert.quiet is None:
                    alert.quiet = now
                if alert.unproven or now - alert.quiet >= row.clear:
                    self._end(alert, said)
                elif row.source is None and self._unsaid(alert, now):
                    self._news(alert, alert.severity, now)      # nobody else will say it
                    self._describe(alert, alert.found)
                    self._changed(said, 'changed', alert)
        elif alert is None:
            since = self._since.setdefault(ident, now)
            if self.ready and now - since >= row.after:
                del self._since[ident]
                alert = Alert(row, scope, found.severity or row.severity, utc_stamp(self.wall()))
                self.active[alert.key] = alert
                alert.items = alert.told = frozenset(found.items)
                alert.moved, alert.last = now, self.wall()
                self._describe(alert, found)
                self._changed(said, 'raised', alert)
        else:
            self._goes_on(alert, found, now, said)

    def _goes_on(self, alert, found, now, said):
        severity = found.severity or alert.row.severity
        items = frozenset(found.items)
        if alert.row.source is None:            # each note is of one of them
            items |= alert.items
            found = _together(alert.row, found, alert.details)
            self.dirty.set()                    # its time begins again
        alert.quiet, alert.unproven, alert.items, alert.last = None, False, items, self.wall()
        change = severity != alert.severity or self._unsaid(alert, now)
        if change:
            self._news(alert, severity, now)
        else:
            alert.told &= items                 # one that comes back is new
        self._describe(alert, found)
        if change:
            self._changed(said, 'changed', alert)

    @staticmethod
    def _unsaid(alert, now):
        """Whether what is wrong has more than was told, long enough ago."""
        return not alert.items <= alert.told and now - alert.moved >= NEWS

    @staticmethod
    def _news(alert, severity, now):
        alert.before, alert.told, alert.moved = alert.told & alert.items, alert.items, now
        alert.severity, alert.revision = severity, alert.revision + 1

    @staticmethod
    def _describe(alert, found):
        """Its text and its details, those of its row and no other."""
        alert.found = found
        alert.details = {name: found.details[name] for name in alert.row.fields
                         if name in found.details}
        alert.text = (found.text if alert.row.adds is None
                      else found.text.format(alert.details.get(alert.row.adds, 0)))
        if alert.row.items:                     # the new ones first
            names = sorted(alert.items, key=lambda name: (name in alert.before, name))
            alert.text += ': ' + ' '.join(names[:SHOWN]) + (' ...' if names[SHOWN:] else '')
            alert.details |= {'count': len(names), alert.row.items: names[:SHOWN]}

    def _end(self, alert, said):
        del self.active[alert.key]
        alert.ended = utc_stamp(self.wall())
        self.recent.append(alert)
        for post in self.posts:
            known = post.knows.pop(alert.key, None)
            if known is not None or self._is_for(post, alert):
                post.ended.append(alert)
                if len(post.ended) > KEPT:
                    self._drop(post, said)
        self._changed(said, 'ended', alert)

    def _drop(self, post, said):
        alert = post.ended.pop(0)
        post.dropped += 1
        post.unsaid += 1
        row = post.rows.pop((alert.key, alert.raised), None) or self._row(post, 'ended', alert)
        row.update(outcome='dropped', at=utc_stamp(self.wall()))
        if post.unsaid == 1:
            said.append((logging.WARNING, f'ETAPE WARNING: ALERTS: {post.name} HAS {KEPT} ENDED '
                         'ONES TO HEAR OF: THE OLDEST ARE DROPPED', None))

    def _changed(self, said, change, alert):
        self.dirty.set()
        for post in self.posts:
            post.wake.set()
        if change == 'ended':
            level, line = logging.WARNING, f'ETAPE: ALERT {alert.key} HAS ENDED: {alert.text}'
        else:
            critical = alert.severity == 'critical'
            level = logging.ERROR if critical else logging.WARNING
            line = f'ETAPE {"ERROR" if critical else "WARNING"}: ALERT {alert.key}: {alert.text}'
        said.append((level, line, dict(alert.public(), event=f'alert_{change}')))

    def _say(self, said):
        for level, line, event in said:
            logging.log(level, '%s', line)
            if event is not None:
                self.emit(event)

    def freeze(self):
        """A stop was asked for: the table is this one until the end, and what
        is not sent is tried once more now."""
        with self._lock:
            self.frozen = True
            for post in self.posts:
                post.due = float('-inf')
                post.wake.set()

    # -- what is sent -----------------------------------------------------------
    @staticmethod
    def _is_for(post, alert):
        """Whether it is told of an alert that it does not know."""
        return (RANK[alert.severity] <= RANK[post.to.min_severity]
                and not (alert.row.of == 'destination' and alert.scope == post.name))

    def _owed(self, post):
        """[(alert, change)] that a destination has to be told: critical before
        warning, the oldest first, and those of one key in their order.  But
        one that its receiver refuses for what it is goes behind the others."""
        owed, now = [(alert, 'ended') for alert in post.ended], self.wall()
        for alert in self.active.values():
            known = post.knows.get(alert.key)
            if known is None:
                if self._is_for(post, alert):
                    owed.append((alert, 'raised'))
            elif known['revision'] != alert.revision:
                owed.append((alert, 'changed'))
            elif self.repeat:
                known['sent'] = min(known['sent'], now)     # the clock was put back
                if now - known['sent'] >= self.repeat:
                    owed.append((alert, 'repeat'))
        worst = {}
        for alert, _ in owed:
            worst[alert.key] = min(worst.get(alert.key, len(RANK)), RANK[alert.severity])
        return sorted(owed, key=lambda one: (post.behind.get(one[0].key, 0), worst[one[0].key],
                                             one[0].raised))

    def next(self, post):
        """(the Debt to send now, None), or (None, the seconds until there may
        be one; None: until it is woken)."""
        with self._lock:
            if post.tests:
                row = post.tests.popleft()
                return Debt(self._test_message(row), None, 'test', 0, row), None
            if not self.ready:
                return None, None
            owed = self._owed(post)
            named = {(alert.key, alert.raised) for alert, _ in owed}
            for ident in [ident for ident in post.rows if ident not in named]:
                post.rows.pop(ident)['outcome'] = 'dropped'     # it is less than its min_severity
            now, waits = self.clock(), []
            if owed:
                if post.due <= now:
                    alert, change = owed[0]
                    return Debt(self._message(post, alert, change), alert, change,
                                alert.revision), None
                waits.append(post.due - now)
            # Not when nobody looks: that server is not well, whatever it says.
            if (self.heartbeat and self.looked is not None and now - self.looked < IDLE
                    and not self.frozen):
                if post.beat <= now:
                    return Debt(self._alive_message(post), None, 'alive', 0), None
                waits.append(post.beat - now)
            return None, min(waits, default=None)

    def _message(self, post, alert, change):
        shown = alert.public()
        status = 'resolved' if change == 'ended' else 'firing'
        # Of a repetition: another message than the last one.
        again = utc_stamp(post.knows[alert.key]['sent']) if change == 'repeat' else ''
        return {'schema': 1, 'event_id': self._event_id(alert.key, alert.raised, alert.revision,
                                                        status, again),
                'status': status, 'alert': alert.row.name, 'key': alert.key,
                'severity': alert.severity, 'library': shown['library'],
                'system': shown['system'], 'summary': alert.text, 'details': dict(alert.details),
                'raised': alert.raised, 'resolved': alert.ended, 'sent': utc_stamp(self.wall()),
                'repeat': change == 'repeat', 'dropped': post.unsaid, 'server': self.server}

    def _of_no_alert(self, status, event_id, summary, raised, **details):
        return {'schema': 1, 'event_id': event_id, 'status': status, 'alert': None, 'key': None,
                'severity': None, 'library': None, 'system': None, 'summary': summary,
                'details': details, 'raised': raised, 'resolved': None,
                'sent': utc_stamp(self.wall()), 'repeat': False, 'dropped': 0,
                'server': self.server}

    def _test_message(self, row):
        return self._of_no_alert(
            'test', self._event_id('test', row['at'], row['n']),
            f'A TEST OF THE ALERTS OF {self.server["name"]}: NOTHING IS WRONG', row['at'])

    def _alive_message(self, post):
        """Design 181.6.  Each one is another message: one that was not taken
        is not sent again."""
        count, now = len(self.active), utc_stamp(self.wall())
        critical = sum(alert.severity == 'critical' for alert in self.active.values())
        return self._of_no_alert(
            'alive', self._event_id('alive', post.name, now),
            f'THE SERVER {self.server["name"]} IS ALIVE, WITH {_count(count, "ACTIVE ALERT")}',
            now, active=count, critical=critical, heartbeat_minutes=self.heartbeat / 60)

    def _event_id(self, *parts):
        """The same in each attempt of a message, and of no other: two servers
        may send to one place."""
        whose = self.server['store_id'] or self.server['name']
        return hashlib.sha256('|'.join((whose, *map(str, parts))).encode()).hexdigest()[:32]

    def _row(self, post, change, alert=None):
        """A row of the deliveries, the last one of them."""
        self._n += 1
        row = {'n': self._n, 'at': utc_stamp(self.wall()), 'destination': post.name,
               'change': change, 'alert': alert and alert.row.name, 'key': alert and alert.key,
               'outcome': 'retrying', 'confirmed': False, 'attempts': 0, 'error': None}
        self._show(row)
        return row

    def _show(self, row):
        self.deliveries.pop(row['n'], None)
        self.deliveries[row['n']] = row
        while len(self.deliveries) > DELIVERIES:
            del self.deliveries[next(iter(self.deliveries))]

    def _attempted(self, post, debt):
        """The row of a message that was tried once more.  One that says that
        the server is alive has none that is shown: they are too many."""
        row, alert = debt.row, debt.alert
        if debt.change == 'alive':
            return {'at': utc_stamp(self.wall())}
        if row is None:
            ident = alert.key, alert.raised
            row = post.rows.get(ident)
            if row is None:
                row = post.rows[ident] = self._row(post, debt.change, alert)
        row.update(change=debt.change, at=utc_stamp(self.wall()), attempts=row['attempts'] + 1)
        self._show(row)
        return row

    def sent(self, post, debt, confirmed):
        said, alert = [], debt.alert
        with self._lock:
            self._attempted(post, debt).update(outcome='sent', confirmed=bool(confirmed),
                                               error=None)
            now = self.wall()
            post.sent += 1
            post.last_sent, post.silent = utc_stamp(now), False
            if debt.change == 'alive':
                post.beat = self.clock() + self.heartbeat
                if post.failures and self._owed(post):      # and yet it does not take an alert
                    return
            post.failures, post.due = 0, float('-inf')
            post.unsaid -= debt.message['dropped']
            post.behind.pop(debt.message['key'], None)
            if post.error is not None:
                post.error = None
                said.append((logging.WARNING, f'ETAPE: ALERTS: {post.name} TAKES THEM AGAIN',
                             None))
            if alert is not None:
                del post.rows[alert.key, alert.raised]
                if debt.change == 'ended':
                    if alert in post.ended:
                        post.ended.remove(alert)
                elif self.active.get(alert.key) is alert:
                    post.knows[alert.key] = {'revision': debt.revision, 'sent': now}
                self.dirty.set()
        self._say(said)

    def failed(self, post, debt, error):
        said = []
        # The text of any other exception may name a file.
        text = str(error) if isinstance(error, (Refused, OSError)) else type(error).__name__
        with self._lock:
            row = self._attempted(post, debt)
            row.update(outcome='retrying' if debt.alert else 'failed', error=text)
            post.failed += 1
            if post.error is None:
                post.error = {'since': row['at'], 'attempts': 0}
                said.append((logging.WARNING, f'ETAPE WARNING: ALERTS: {post.name} DOES NOT TAKE '
                             f'THEM: {text}', None))
            post.error.update(text=text, at=row['at'], attempts=post.error['attempts'] + 1)
            if debt.change == 'alive':
                post.beat, post.silent = self.clock() + min(self.heartbeat, BEAT_AGAIN), True
            if debt.alert is not None:
                post.failures += 1
                if getattr(error, 'slow', False):
                    post.behind.pop(debt.alert.key, None)
                    post.behind[debt.alert.key] = post.failed
                post.due = self.clock() + next_delay(post.failures, error, self.draw)
        self._say(said)

    def test(self, name):
        """The number of the delivery of a test message, sent as soon as its
        thread can; TestRefused."""
        if not self.posts:
            raise TestRefused(409, 'No destination is configured ("alerts" in the server\'s '
                                   'configuration)')
        post = next((post for post in self.posts if post.name == name), None)
        if post is None:
            raise TestRefused(404, 'No such destination')
        with self._lock:
            if self.frozen:
                raise TestRefused(503, 'The server is stopping')
            left = self._tested + TEST_EVERY - self.clock()
            if left > 0:
                raise TestRefused(429, 'Another test was sent a moment ago', math.ceil(left))
            self._tested = self.clock()
            row = self._row(post, 'test')
            post.tests.append(row)
            post.wake.set()
        return row['n']

    # -- the state file ----------------------------------------------------------
    def state(self, orderly=False):
        """What outlives the process.  The next one is told of an end before
        this one that was not orderly, if this one ends without a look."""
        with self._lock:
            untold = ('server.unclean_stop', None) in self._notes
            return {'schema': 1, 'orderly': orderly and not untold,
                    'active': [alert.saved() for alert in self.active.values()],
                    'destinations': {post.name: {
                        'knows': {key: dict(known) for key, known in post.knows.items()},
                        'ended': [alert.saved() for alert in post.ended],
                        'dropped': post.unsaid} for post in self.posts}}

    def restore(self, state=None):
        """The table that the last server left (None: nobody knows), once.  An
        alert of it is active, and told, until its source says otherwise.
        ValueError, and nothing changes, on what is not a state()."""
        try:
            if state is not None and state['schema'] != 1:
                raise ValueError('of another version')
            loaded = [Alert.load(data, self.rows) for data in (state or {}).get('active', ())]
            active = {alert.key: alert for alert in loaded if alert is not None}
            posts = {}
            for name, data in (state or {}).get('destinations', {}).items():
                knows = {key: {'revision': int(known['revision']), 'sent': float(known['sent'])}
                         for key, known in data['knows'].items() if key in active}
                ended = [Alert.load(one, self.rows) for one in data['ended']]
                if None in [one.ended for one in ended if one is not None]:
                    raise ValueError('not an ended alert')
                posts[name] = knows, [one for one in ended if one is not None], int(data['dropped'])
            unclean = state is not None and state['orderly'] is False
        except (AttributeError, KeyError, OverflowError, TypeError) as exc:
            raise ValueError(f'not the state of the alerts ({type(exc).__name__})') from exc
        now, wall = self.clock(), self.wall()
        with self._lock:
            if self.ready:
                return
            self.ready, self.active = True, active
            for alert in active.values():
                alert.unproven = alert.row.source is not None
                if not alert.unproven:
                    alert.quiet = now - max(0.0, wall - alert.last)
            for post in self.posts:
                if post.name in posts:
                    post.knows, post.ended, post.unsaid = posts[post.name]
            self.dirty.set()                    # this run has not reached its stop
            for post in self.posts:
                post.wake.set()
        if unclean:
            self.note('server.unclean_stop', None,
                      Found('THE SERVER ENDED BEFORE WITHOUT ITS ORDERLY STOP'))

    # -- what is shown -------------------------------------------------------------
    def _worst_first(self):
        return sorted(self.active.values(), key=lambda one: (RANK[one.severity], one.raised))

    def _age(self):
        """The seconds since the last look, or None: none yet."""
        return None if self.looked is None else round(max(0.0, self.clock() - self.looked), 1)

    def reach(self):
        """[(name, state, messages that wait, whether a heartbeat failed and it
        has taken nothing since)] of the destinations."""
        with self._lock:
            return [(post.name, post.state, len(self._owed(post)), post.silent)
                    for post in self.posts]

    def alerts(self):
        with self._lock:
            return [alert.public() for alert in self._worst_first()]

    def destinations(self):
        """What the metrics say of each."""
        with self._lock:
            return [{'name': post.name, 'sent': post.sent, 'failed': post.failed,
                     'dropped': post.dropped, 'up': post.state != 'failing'}
                    for post in self.posts]

    def summary(self):
        """The "alerts" of GET /api/v1/status."""
        with self._lock:
            found = [alert.severity for alert in self._worst_first()]
            return {'age': self._age(), 'interval_seconds': INTERVAL,
                    'active': len(found), 'critical': found.count('critical'),
                    'warning': found.count('warning'), 'worst': found[0] if found else None,
                    'destinations': len(self.posts),
                    'failing': sum(post.state == 'failing' for post in self.posts)}

    def view(self):
        """GET /api/v1/alerts."""
        with self._lock:
            return {
                'server_time': utc_stamp(self.wall()),
                'age': self._age(),
                'interval_seconds': INTERVAL,
                'heartbeat_minutes': self.heartbeat / 60,
                'active': [alert.public() for alert in self._worst_first()],
                'recent': [alert.public() for alert in reversed(self.recent)],
                'destinations': [
                    {'name': post.name, 'type': post.to.type, 'target': post.sender.target or '',
                     'confirms': post.sender.confirms, 'min_severity': post.to.min_severity,
                     'state': post.state, 'waiting': len(self._owed(post)),
                     'dropped': post.dropped, 'last_sent': post.last_sent,
                     'last_error': post.error and dict(post.error)} for post in self.posts],
                'deliveries': [dict(row) for row in reversed(self.deliveries.values())],
                'muted': list(self.mute)}


# -- the threads ---------------------------------------------------------------------

class Alerts:
    """The alerts of a running server: the thread that looks, that of the state
    file and one for each destination.  router: the libraries and their
    monitors; settings: an AlertsConfiguration, or None; stop: the server's
    event; api: the ManagementApi, or None; sends: per_drive_alertsend.sender,
    a test gives its own; grace: for how long a stop waits for what is not
    sent, which the next server sends; holder: the Holder of a node of high
    availability."""

    def __init__(self, router, settings, stop, api=None, emit=None, sends=sender,
                 clock=time.monotonic, wall=time.time, grace=None, holder=None):
        settings = settings or AlertsConfiguration()
        self.router, self.stop, self.api, self.listener = router, stop, api, None
        self.clock, self.wall, self.accept_errors = clock, wall, 0
        self.grace, self.holder = grace, holder         # grace None: GRACE
        self.directory = router.libraries[0][0].tape_directory      # whose the state file is
        self.path = state_path(self.directory, STATE)
        self.cut = threading.Event()            # what is being sent ends here
        self.book = AlertBook(
            [Post(to, sends(to, self.cut)) for to in settings.destinations], settings.mute,
            settings.repeat_hours, clock=clock, wall=wall, emit=emit,
            heartbeat_minutes=settings.heartbeat_minutes,
            server={'name': getattr(router, 'instance_name', None) or '',
                    'version': product_version(),
                    'store_id': (getattr(router, 'store_id', None) or b'').hex().upper() or None})
        self.active, self.destinations = self.book.alerts, self.book.destinations
        self.summary, self.view, self.test = self.book.summary, self.book.view, self.book.test
        self._blind = set()                     # the conditions whose source fails
        self._started, self._over = clock(), None       # _over: when the grace of a stop ends
        self._ending = threading.Event()
        self._freezing = threading.Lock()
        self._watcher = threading.Thread(target=self._watch, name='etape-alerts', daemon=True)
        self._keeper = threading.Thread(target=self._keep, name='etape-alerts-state', daemon=True)
        self._senders = [threading.Thread(target=self._deliver, args=(post,), daemon=True,
                                          name=f'etape-alert-{post.name}')
                         for post in self.book.posts]

    def start(self):
        try:
            for thread in (self._keeper, *self._senders):
                thread.start()
        except RuntimeError:                    # the system gives no more threads
            self.close()
            raise
        return self

    def watch(self, listener):
        """The first look, once the server has all its parts: this is the last,
        its DriveSocketServer."""
        self.listener = listener
        try:
            self._watcher.start()
        except RuntimeError:                    # the system gives no more threads
            logging.exception('ETAPE ERROR: ALERTS: NOBODY LOOKS AT WHAT FAILS')

    # -- what others leave --------------------------------------------------------
    def audit_gap(self, entry):
        """A GAP of the audit journal, in the thread that wrote it."""
        try:
            system, lost, unit = entry.get('system'), int(entry['lost']), str(entry['device'])
            self.book.note('audit.gap', system, Found(
                f'{_system(system)}AUDIT RECORDS MISSING ({{}}), OF UNITS', {'lost': lost},
                (unit,)))
        except Exception:
            logging.exception('ETAPE alerts: a gap of the audit was not noted')

    def mount_loop(self, volume, unit, mounts):
        """A loop of mounts that was refused, in the thread of its session."""
        try:
            library = self.router.library_of_volume(volume)[0].name
            self.book.note('mount.loop', library, Found(
                f'{_library(library)}LOOPS OF MOUNTS REFUSED',
                {'unit': unit_label(unit), 'mounts': mounts}, (volume,)))
        except Exception:
            logging.exception('ETAPE alerts: a loop of mounts was not noted')

    def drain_expired(self, action, mounted):
        """Design 187: a planned end that found no moment, in its thread."""
        what = (f'{_count(mounted, "VOLUME")} STILL MOUNTED' if mounted else
                'AN ORDER OF THE API STILL IN COURSE')
        self.book.note('server.drain_expired', None, Found(
            f'THE PLANNED {action.upper()} OF THE SERVER WAS NOT DONE: {what} AT ITS DEADLINE',
            {'action': action, 'mounted': mounted}))

    # -- the look -------------------------------------------------------------------
    def look(self):
        readings = {}
        for row in self.book.rows.values():
            if row.source is None:
                continue
            try:
                readings[row.name] = row.source(self)
            except Exception:
                if row.name not in self._blind:
                    self._blind.add(row.name)
                    logging.exception('ETAPE WARNING: ALERTS: %s CANNOT BE LOOKED AT: IT STAYS '
                                      'AS IT WAS', row.name)
            else:
                if row.name in self._blind:
                    self._blind.discard(row.name)
                    logging.warning('ETAPE: ALERTS: %s IS LOOKED AT AGAIN', row.name)
        # Of a stop that began meanwhile: its sessions may be closed already.
        if not self.stop.is_set():
            self.book.observe(readings)
        if not self.book.ready and self.clock() - self._started >= HISTORY:
            self._without_history('ITS FOLDER DOES NOT ANSWER')

    def _watch(self):
        while not self.stop.is_set() and self._over is None:
            try:
                self.look()
            except Exception:
                logging.exception('ETAPE alerts: a look failed')
            self.stop.wait(INTERVAL)
        self._freeze()

    def _freeze(self):
        with self._freezing:
            if self._over is None:
                # Before the senders are woken.
                self._over = self.clock() + (GRACE if self.grace is None else self.grace)
                self.book.freeze()

    # -- the senders ------------------------------------------------------------------
    def turn(self, post):
        """One message to a destination, if it is owed one.  The seconds until
        the next; None: until it is woken."""
        debt, wait = self.book.next(post)
        if debt is None:
            return wait
        try:
            confirmed = post.sender.send(debt.message)
        except Stopped:
            return None
        except Exception as exc:
            self.book.failed(post, debt, exc)
        else:
            self.book.sent(post, debt, confirmed)
        return 0

    def _deliver(self, post):
        while not self.cut.is_set():
            # Asked before the turn: one that the stop came after was not the
            # last attempt, and its wait says nothing of when that one is due.
            over = self._over if self.book.frozen else None
            try:
                wait = self.turn(post)
            except Exception:                   # not of the send: of this module
                logging.exception('ETAPE alerts: the turn of %s failed', post.name)
                wait = IDLE
            if over is not None and (wait is None or self.clock() + wait >= over):
                return
            post.wake.wait(IDLE if wait is None else min(wait, IDLE))
            post.wake.clear()

    # -- the state file ----------------------------------------------------------------
    def _without_history(self, why):
        if self.book.ready:
            return
        self.book.restore()
        logging.warning('ETAPE WARNING: ALERTS: WHAT WAS SENT BEFORE THIS START IS NOT KNOWN (%s): '
                        'THE ACTIVE ONES ARE SENT AGAIN', why)

    def load(self):
        """The history.  A folder that fails is asked again until look() gives
        it up."""
        while not self.book.ready:
            try:
                self.book.restore(json.loads(reading.read_bytes(self.path)))
            except FileNotFoundError:
                self.book.restore()             # the first start
            except OSError:
                if self._ending.wait(INTERVAL):
                    return
            except ValueError:                  # and what is not JSON
                self._without_history('THE FILE IS NOT GOOD')

    def save(self, orderly=False):
        fence.make_dir(self.path.parent, parents=True, exist_ok=True)
        fence.write_atomic(self.path, json.dumps(self.book.state(orderly)).encode('ascii') + b'\n')

    def _keep(self):
        dirty, wait, failing = self.book.dirty, None, False
        try:
            self.load()
            while self.book.ready:
                dirty.wait(wait)
                dirty.clear()
                last = self._ending.is_set()
                try:
                    self.save(orderly=last)
                    wait, failing = None, False
                except fence.Fenced:
                    raise
                except OSError as exc:
                    wait = WRITE_AGAIN
                    if not failing:
                        logging.warning('ETAPE WARNING: ALERTS: THEIR STATE IS NOT SAVED (%s): A '
                                        'START MAY SEND SOME AGAIN', exc)
                    failing = True
                if last:
                    return
                self._ending.wait(INTERVAL)
        except fence.Fenced as exc:             # HA2 2.2: no write permit
            logging.error('ETAPE alerts: their state is not saved any more: %s', exc)
        except Exception:
            logging.exception('ETAPE alerts: their state is not saved any more')

    # -- the end ------------------------------------------------------------------------
    def close(self):
        """Within GRACE + 2 ENDS + LAST_WRITE seconds, whatever does not
        answer; GRACE begins at the stop, long before this in most of them."""
        self._freeze()
        self._join(self._senders, self._over - self.clock())
        self.cut.set()
        for post in self.book.posts:
            post.wake.set()
        self._join(self._senders, ENDS)
        self._ending.set()                      # after the last delivery: it says who knows what
        self.book.dirty.set()
        self._join([self._keeper], LAST_WRITE)
        self._join([self._watcher], ENDS if self.stop.is_set() else 0)

    @staticmethod
    def _join(threads, seconds):
        until = time.monotonic() + seconds
        for thread in threads:
            if thread.ident is not None:
                thread.join(max(0.0, until - time.monotonic()))

    def still_running(self):
        """Those that may still write in the folder: the senders do not."""
        return [self._keeper.name] if self._keeper.is_alive() else []
