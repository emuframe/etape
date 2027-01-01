"""Strict, read-only configuration for the local per-drive components."""
from dataclasses import dataclass, replace
import ipaddress
import json
import os
from pathlib import Path
import re
import stat

from aws_format import MAX_BLOCK, MAX_BLOCK_3590
from per_drive_alertconfig import AlertsConfiguration, alerts_configuration
from per_drive_cloudconfig import (CloudConfiguration, LibraryCloud, cloud_configuration,
                                   library_cloud)
from per_drive_compression import Compression
from per_drive_diskspace import DiskSpacePolicy, disk_space_policy
from per_drive_passwords import (MAX_MIN_PASSWORD, MAX_PASSWORD_DAYS, MIN_PASSWORD,
                                 PasswordRules)
from per_drive_policy import (DRIVE_MEDIA, IBM_CAPACITY, MAX_UNITS, LibraryPolicy,
                              valid_capacity)
from per_drive_protocol import CONTROL_DEVICE, SYSTEM_NAME, VERSION
import per_drive_reading as reading
from per_drive_remount import RemountPolicy, remount_policy
import per_drive_storage
import per_drive_tls


@dataclass(frozen=True)
class ReclaimPolicy:
    """Design 32c (11-10): the server's periodic scratch maintenance.
    grace_hours: a volume SCRATCH this long is reclaimed (None = never);
    quarantine_days: quarantine folders this old are deleted (None = never);
    interval_minutes between passes; batch: volumes reclaimed per pass.
    Design 99: confirm 'rmm', a volume is reclaimed only when RMM's
    listing (the RMM agent's LIST) says SCRATCH too; 'none', the server's
    word alone, as before."""
    grace_hours: float = None
    quarantine_days: float = None
    interval_minutes: float = 10.0
    batch: int = 100
    confirm: str = 'rmm'

    @property
    def active(self):
        return self.grace_hours is not None or self.quarantine_days is not None


@dataclass(frozen=True)
class LibraryConfiguration:
    tape_directory: Path
    policy: LibraryPolicy
    # P16a (design 29): optional; absent is no compression.
    compression: Compression = Compression()
    # Design 32: reclaim.grace_hours is the hours a volume stays SCRATCH
    # before its space is reclaimed; None (absent or null) = never.
    reclaim: ReclaimPolicy = ReclaimPolicy()
    # 32e (design 32.11): the server hands the STC the RMM steps of the
    # retained volumes.  Off by default: the PC guard does them meanwhile,
    # and never both at once.  rmm_pending_every: seconds between two looks
    # at a volume waiting for RMM (the guard's 1800 by default).
    rmm_agent: bool = False
    rmm_pending_every: float = 1800.0
    # P21-4 (design 35): a durable sync appends only what is new to the
    # published image when it can; off (absent) is the whole candidate.
    sync_append: bool = False
    # S1 (design 62): what a WBAS writes goes to the sync's destination as
    # it arrives (needs append and indexed tapes); off (absent) keeps it
    # in memory until the sync.
    sync_write_through: bool = False
    # P22 B (design 36.5): the deepest pipeline the server allows (CAP_PIPE:
    # up to this many WBAS sent before the first is answered), 2..8; 0
    # (absent) is off, one at a time.
    write_pipeline: int = 0
    # Design 100: the image scrub, (days, mb_per_second): every image with a
    # CLEAN ledger read again after `days`, at most mb_per_second for the
    # whole server; None (absent) is off.
    image_scrub: tuple = None
    # D5 (design 39): the store serves mounted tapes from disk through a
    # block index; false (exactly) goes back to the whole-image load.
    indexed_tapes: bool = True
    # Design 53a: the library's identity.  name: the SMS tape library;
    # library_id: HCD/ISMF's five hex digits
    # (None if not given); drive_type: '3480', '3490E' or (design 63)
    # '3590'; eccst_volumes: the volumes on ECCST (MEDIA2) cartridges, the
    # rest CST (MEDIA1); ehpct_volumes: those on EHPCT (MEDIA4) cartridges
    # of a 3590 library, the rest HPCT (MEDIA3).
    name: str = 'DEFAULT'
    library_id: str = None
    drive_type: str = '3480'
    eccst_volumes: frozenset = frozenset()
    ehpct_volumes: frozenset = frozenset()
    # Design 69 (27-10): units in no tape library (MODE=STANDALONE on the
    # z/OS side): no RMM, no OAM; the server's own catalog says which of
    # its volumes exist and which are scratch (per_drive_standalone).  Its
    # rmm_agent is always off and scratch_reclaim only purges quarantine.
    standalone: bool = False
    # Design 91a (07-11): the z/OS systems the library serves, in the
    # configuration's order; () in a server that names no systems (as
    # before).  One system: a partition (91.6); several, only a stand-alone
    # library: shared (91.15).
    systems: tuple = ()
    # The disk space warning (per_drive_diskspace): the used percent of the
    # file system of tape_directory that is a warning and that is critical,
    # the server's ("disk_space" at the top) or the library's own.
    disk_space: DiskSpacePolicy = DiskSpacePolicy()
    # The remount loop guard (per_drive_remount): a mount z/OS keeps
    # rejecting (an NL request of a labelled cartridge) is refused after
    # its limit of quick cycles; the server's ("remount_loop" at the top).
    # Absent: on, with the defaults.
    remount_loop: RemountPolicy = RemountPolicy()
    # The low-scratch warning of a stand-alone library (per_drive_scratchsupply,
    # as ISMF's Scratch Threshold of an SMS library): ((medium, count), ...)
    # as configured ("scratch_threshold"); () is the default of each medium.
    scratch_threshold: tuple = ()
    # Design 145: "local" or "network" as the library's "storage" key says,
    # None without it (per_drive_storage finds out at the start).
    storage: str = None
    # Design 146: the copies of its tapes in the cloud (per_drive_cloudconfig),
    # None without its "cloud" key.
    cloud: LibraryCloud = None
    # Design 176.1: whether its folder was looked at and is there.  False: it
    # is on network storage and nobody has looked yet (per_drive_opener does):
    # tape_directory is what the file says, links and all.
    found: bool = True


@dataclass(frozen=True)
class SystemConfiguration:
    """Design 91a: one z/OS system of the server ("systems" at the top of
    the file).  sysplex: informative (the API shows it); the HELO of
    variant D' carries only the system name (91.5), so it is not checked.
    Design 91.18: addresses, the networks a HELO naming it may come from
    (ipaddress networks; empty: any, as before).  Design 114: tls, whether it
    comes over TLS (per_drive_tls.MODES), and tls_names, the names that its
    certificate may have, in upper case (() with "off")."""
    name: str
    sysplex: str = None
    addresses: tuple = ()
    tls: str = per_drive_tls.OFF
    tls_names: tuple = ()


@dataclass(frozen=True)
class HaConfiguration:
    """Design 103 phase 2, step S3 (HA2_DESIGN 1.3): the configuration's
    "ha".  times: per_drive_lease.Times (H, T_stop, T_io, margin, T_take,
    the T_take rule checked); takeover: "operator" (the only one before
    phase 3); fence_command: the argument list, or None; direct_io: the
    lease's unbuffered I/O (false only for a local-disk test)."""
    times: object
    takeover: str = 'operator'
    fence_command: tuple = None
    direct_io: bool = True


@dataclass(frozen=True)
class MetricsConfiguration:
    """"metrics" (design 175.3): token_file has the token that opens the page
    of the metrics and nothing else.  Its owner makes it, never the server;
    per_drive_metrics reads it at the start."""
    token_file: Path


@dataclass(frozen=True)
class SecurityConfiguration:
    """"security" (design 182), of the entrance of the server.  single_key:
    whether the API takes the server's single key while it has no users;
    passwords: their rules; require_addresses: whether each system has to say
    where it comes from (checked when the file is read)."""
    single_key: bool = True
    passwords: PasswordRules = PasswordRules()
    require_addresses: bool = False


@dataclass(frozen=True)
class ServerConfiguration:
    """Design 53a: the libraries one server serves; the first is the
    primary one (the control session, design 44).  Design 91a: systems,
    the SystemConfiguration of each system it names, in order; () is a
    server of one system, as before.  Design 103 (S3): ha, the
    HaConfiguration of "ha", or None (absent: one server, as before)."""
    path: Path
    libraries: tuple
    systems: tuple = ()
    ha: HaConfiguration = None
    # B2 (operations): the "logging" object (per_drive_logging.LogSettings),
    # or None (absent: the log as always, or as the command line says).
    logging: object = None
    # "service": {"restart": [...]}: the commands that restart this server
    # as it was installed (the installer writes them); the API shows them.
    restart_commands: tuple = ()
    # Design 146: the S3 compatible store of the copies, None without "cloud".
    cloud: CloudConfiguration = None
    # Design 175.3: None without "metrics" (its page: an API credential's).
    metrics: MetricsConfiguration = None
    # Design 175.5: where the alerts are sent; without "alerts", nowhere.
    alerts: AlertsConfiguration = AlertsConfiguration()
    # Design 182: who may enter; without "security", as before.
    security: SecurityConfiguration = SecurityConfiguration()
    # Design 189: whether who looks at the audit or at the changes is noted too.
    journal_reads: bool = False

    @property
    def primary(self):
        return self.libraries[0]

    def library_for_volume(self, volume):
        return next((lib for lib in self.libraries
                     if lib.policy.volumes is not None and volume in lib.policy.volumes), None)

    def library_named(self, name):
        return next((lib for lib in self.libraries if lib.name == name), None)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Duplicate configuration key: {key}')
        result[key] = value
    return result


def _number(value, low, high):
    return type(value) in (int, float) and low < value <= high


def _scratch_reclaim(value):
    """Design 32: {"grace_hours": null | hours > 0, "quarantine_days": null |
    days > 0} and, 32c, optional "interval_minutes" (> 0) and "batch"
    (1-10000); design 99, optional "confirm": "rmm" (default) or "none".
    Absent or null is off."""
    if value is None:
        return ReclaimPolicy()
    required = {'grace_hours', 'quarantine_days'}
    optional = {'interval_minutes', 'batch', 'confirm'}
    if not isinstance(value, dict) or not required <= set(value) <= required | optional:
        raise ValueError('scratch_reclaim needs grace_hours and quarantine_days '
                         '(and optionally interval_minutes, batch and confirm)')
    hours, days = value['grace_hours'], value['quarantine_days']
    if hours is not None and not _number(hours, 0, 24 * 3660):
        raise ValueError('Invalid scratch_reclaim grace_hours')
    if days is not None and not _number(days, 0, 3660):
        raise ValueError('Invalid scratch_reclaim quarantine_days')
    interval = value.get('interval_minutes', ReclaimPolicy.interval_minutes)
    if not _number(interval, 0, 24 * 60):
        raise ValueError('Invalid scratch_reclaim interval_minutes')
    batch = value.get('batch', ReclaimPolicy.batch)
    if type(batch) is not int or not 0 < batch <= 10000:
        raise ValueError('Invalid scratch_reclaim batch')
    confirm = value.get('confirm', ReclaimPolicy.confirm)
    if confirm not in ('rmm', 'none'):
        raise ValueError('scratch_reclaim confirm is "rmm" or "none"')
    return ReclaimPolicy(hours, days, interval, batch, confirm)


def _rmm_agent(value):
    """32e: {"enabled": true | false} and, optional, "pending_every_seconds"
    (30..86400; default 1800); absent is off.  (enabled, pending_every)."""
    if value is None:
        return False, 1800.0
    if (not isinstance(value, dict) or not {'enabled'} <= set(value) <= {'enabled', 'pending_every_seconds'}
            or type(value['enabled']) is not bool):
        raise ValueError('rmm_agent needs "enabled": true or false (and optionally pending_every_seconds)')
    every = value.get('pending_every_seconds', 1800.0)
    if type(every) not in (int, float) or not 30 <= every <= 86400:
        raise ValueError('Invalid rmm_agent pending_every_seconds')
    return value['enabled'], float(every)


def _devices(value):
    """Design 51 (step 2): the units, as a list of 1 to MAX_UNITS (256)
    distinct device numbers ("0610", four uppercase hex digits), a single
    inclusive range "LLLL-HHHH" of at most MAX_UNITS or (design 53c) one
    unit, "0900"; never 0600 (the control session)."""
    if isinstance(value, str) and re.fullmatch(r'[0-9A-F]{4}', value):
        value = f'{value}-{value}'           # design 53c: one unit, "0900"
    if isinstance(value, str):
        bounds = re.fullmatch(r'([0-9A-F]{4})-([0-9A-F]{4})', value)
        if bounds is None:
            raise ValueError(f'Invalid device range {value!r}: "LLLL-HHHH", four uppercase hex digits each')
        low, high = (int(bound, 16) for bound in bounds.groups())
        if low > high:
            raise ValueError(f'Invalid device range {value}: the first unit is above the last')
        if high - low + 1 > MAX_UNITS:
            raise ValueError(f'Invalid device range {value}: {high - low + 1} units, at most {MAX_UNITS}')
        devices = list(range(low, high + 1))
    else:
        if not isinstance(value, list) or not value:
            raise ValueError('devices must be a list of unit numbers ("0610") or a range "0610-061F"')
        bad = [d for d in value if not isinstance(d, str) or not re.fullmatch(r'[0-9A-F]{4}', d)]
        if bad:
            raise ValueError(f'Invalid device {bad[0]!r}: four uppercase hex digits')
        if len(set(value)) != len(value):
            raise ValueError('Duplicate device in the inventory')
        if len(value) > MAX_UNITS:
            raise ValueError(f'Too many devices: {len(value)}, at most {MAX_UNITS}')
        devices = [int(d, 16) for d in value]
    if CONTROL_DEVICE in devices:
        raise ValueError(f'Device {CONTROL_DEVICE:04X} is the control session, not a unit')
    return frozenset(devices)


def _sync(value):
    """P21-4 (design 35): {"append": true | false}; absent is off.  S1
    (design 62): and optionally "write_through": true | false (absent is
    off), which needs append.  Returns (append, write_through)."""
    if value is None:
        return False, False
    if (not isinstance(value, dict) or 'append' not in value
            or not set(value) <= {'append', 'write_through'}
            or any(type(v) is not bool for v in value.values())):
        raise ValueError('sync needs "append": true or false and optionally '
                         '"write_through": true or false')
    if value.get('write_through') and not value['append']:
        raise ValueError('sync "write_through" needs "append": true')
    return value['append'], value.get('write_through', False)


def _image_scrub(value):
    """Design 100: {"days": 0.01..3660, "mb_per_second": 1..1000}; absent or
    null is off.  (days, mb_per_second) or None."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {'days', 'mb_per_second'}:
        raise ValueError('image_scrub needs "days" and "mb_per_second"')
    days, rate = value['days'], value['mb_per_second']
    if type(days) not in (int, float) or not 0.01 <= days <= 3660:
        raise ValueError('Invalid image_scrub days')
    if type(rate) not in (int, float) or not 1 <= rate <= 1000:
        raise ValueError('Invalid image_scrub mb_per_second')
    return float(days), float(rate)


def _ha(value):
    """Design 103 phase 2, step S3 (HA2_DESIGN 1.3): "ha", an object with
    the optional heartbeat_seconds, stop_seconds, io_seconds,
    margin_seconds, take_seconds, takeover, fence_command and direct_io
    ({} is every default).  The T_take rule is checked (a take_seconds
    under T_stop + T_io + margin needs a fence_command); takeover is
    "operator" until phase 3.  A server of before S3 refuses the key."""
    from per_drive_lease import LeaseError, Times
    if not isinstance(value, dict):
        raise ValueError('ha must be an object: {"heartbeat_seconds": 2, "stop_seconds": 10, ...}')
    try:
        times = Times.from_ha(value)
    except LeaseError as exc:
        raise ValueError(f'ha: {exc}') from None
    takeover = value.get('takeover', 'operator')
    if takeover != 'operator':
        raise ValueError('ha: "takeover" is "operator" (an automatic take-over is phase 3)')
    fence_command = value.get('fence_command')
    return HaConfiguration(times, takeover, None if fence_command is None else tuple(fence_command),
                           value.get('direct_io', True))


GLOBAL_KEYS = {'compression', 'scratch_reclaim', 'rmm_agent', 'sync', 'write_pipeline',
               'indexed_tapes', 'image_scrub', 'ha', 'disk_space', 'logging', 'remount_loop',
               'service', 'cloud', 'metrics', 'alerts', 'security',
               'journal_reads'}
MAX_RESTART_COMMANDS = 4
MAX_RESTART_LENGTH = 300


def _service(value):
    """"service": {"restart": ["systemctl restart etape-server"]}, the
    commands that restart this server as it was installed (1 to 4, each 1
    to 300 characters, no control character).  The server never runs them:
    the web shows them to the operator.  A tuple of the commands."""
    if not isinstance(value, dict) or set(value) != {'restart'}:
        raise ValueError('service: an object with only "restart": '
                         '{"restart": ["systemctl restart etape-server"]}')
    commands = value['restart']
    if (not isinstance(commands, list)
            or not 1 <= len(commands) <= MAX_RESTART_COMMANDS):
        raise ValueError(f'service: restart is a list of 1 to {MAX_RESTART_COMMANDS} commands')
    for command in commands:
        if (not isinstance(command, str) or not command.strip()
                or len(command) > MAX_RESTART_LENGTH):
            raise ValueError(f'service: a restart command is 1 to {MAX_RESTART_LENGTH} '
                             'characters, not blank')
        if any(ord(c) < 32 or ord(c) == 127 for c in command):
            raise ValueError('service: a restart command has no control character')
    return tuple(commands)


def _logging(value, path, ha):
    """B2 (operations): "logging", an object with the optional level,
    file (relative to the configuration's folder), max_bytes and backups
    of per_drive_logging.  With "ha" no file: the configuration is every
    node's and each node keeps its own log (--log-file on its command
    line), never one file on the shared store."""
    import per_drive_logging
    if not isinstance(value, dict) or not set(value) <= set(per_drive_logging.KEYS):
        raise _keys_error('logging must be an object with level, file, max_bytes and backups',
                          value, (), per_drive_logging.KEYS)
    if ha and value.get('file') is not None:
        raise ValueError('logging: with "ha" the log file is each node\'s: give --log-file on the '
                         'node\'s command line, not "file" in the shared configuration')
    try:
        return per_drive_logging.settings(value.get('level'), value.get('file'),
                                          value.get('max_bytes'), value.get('backups'),
                                          base=path.parent).check()
    except ValueError as exc:
        raise ValueError(f'logging: {exc}') from None


def _metrics(value, path):
    """"metrics": {"token_file": "metrics-token"}, a file (relative to the
    configuration's folder) that is not read here: one that is missing or
    wrong is a warning of the server and never stops it."""
    if not isinstance(value, dict) or set(value) != {'token_file'}:
        raise _keys_error('metrics must be an object with only token_file', value,
                          ('token_file',), ('token_file',))
    name = value['token_file']
    if not isinstance(name, str) or not name.strip() or '\0' in name:
        raise ValueError('metrics: token_file is the name of a file')
    return MetricsConfiguration(path.parent / name)


SECURITY_KEYS = ('single_key', 'min_password', 'password_days', 'require_addresses')


def _security(value, systems):
    """Design 182: "security", an object with the optional single_key (false:
    the API never takes the server's single key), min_password and
    password_days (per_drive_passwords.PasswordRules) and require_addresses
    (every system has "addresses", or the server does not start)."""
    if not isinstance(value, dict) or not set(value) <= set(SECURITY_KEYS):
        raise _keys_error('security must be an object with single_key, min_password, '
                          'password_days and require_addresses', value, (), SECURITY_KEYS)
    for key in ('single_key', 'require_addresses'):
        if type(value.get(key, False)) is not bool:
            raise ValueError(f'security: {key} is true or false')
    length, days = value.get('min_password', MIN_PASSWORD), value.get('password_days', 0)
    if type(length) is not int or not MIN_PASSWORD <= length <= MAX_MIN_PASSWORD:
        raise ValueError(f'security: min_password is {MIN_PASSWORD} to {MAX_MIN_PASSWORD} '
                         'characters')
    if type(days) is not int or not 0 <= days <= MAX_PASSWORD_DAYS:
        raise ValueError(f'security: password_days is 1 to {MAX_PASSWORD_DAYS} days, or 0: a '
                         'password does not grow old')
    needed = value.get('require_addresses', False)
    if needed and not systems:
        raise ValueError('security: require_addresses needs "systems", each with its "addresses"')
    bare = [system.name for system in systems if not system.addresses] if needed else ()
    if bare:
        raise ValueError(f'System {bare[0]} has no "addresses", and "security" requires them '
                         '(require_addresses)')
    return SecurityConfiguration(value.get('single_key', True), PasswordRules(length, days), needed)


LIBRARY_KEYS = {'tape_directory', 'devices', 'volumes', 'capacity_bytes', 'require_vol1'}
# Design 95: a library may leave its capacity to IBM's table
# (capacity_bytes is optional).
LIBRARY_REQUIRED = LIBRARY_KEYS - {'capacity_bytes'}


def _read(path):
    return json.loads(reading.read_text(path, 'utf-8-sig'), object_pairs_hook=_unique_object)


def key_problems(found, required, allowed):
    """Review REV6-1118, P2-4: what is wrong with the keys of an object,
    for its error: the unknown ones (with the documented key they look
    like) and the missing ones; '' when none."""
    import difflib
    unknown = sorted(set(found) - set(allowed), key=str)
    missing = sorted(set(required) - set(found))
    parts = []
    for key in unknown:
        close = difflib.get_close_matches(str(key), sorted(allowed), n=1)
        parts.append(f'unknown key "{key}"' + (f' (did you mean "{close[0]}"?)' if close else ''))
    parts += [f'missing key "{key}"' for key in missing]
    return '; '.join(parts)


def _keys_error(message, data, required, allowed, where=''):
    """ValueError(message), with what key_problems says after it."""
    if isinstance(data, dict):
        problems = key_problems(data, required, allowed)
    else:
        problems = 'not a JSON object'
    return ValueError(message + (f': {where}{problems}' if problems else ''))


def _globals(data):
    """The settings every library shares."""
    compression = (Compression.from_config(data['compression'])
                   if 'compression' in data else Compression())
    reclaim = _scratch_reclaim(data.get('scratch_reclaim'))
    rmm_agent, rmm_pending_every = _rmm_agent(data.get('rmm_agent'))
    sync_append, sync_write_through = _sync(data.get('sync'))
    write_pipeline = data.get('write_pipeline', 0)
    if type(write_pipeline) is not int or write_pipeline not in (0, 2, 3, 4, 5, 6, 7, 8):
        raise ValueError('write_pipeline must be 0 (off) or a depth of 2 to 8')
    indexed_tapes = data.get('indexed_tapes', True)
    if type(indexed_tapes) is not bool:
        raise ValueError('indexed_tapes must be true or false')
    return dict(compression=compression, reclaim=reclaim,
                rmm_agent=rmm_agent, rmm_pending_every=rmm_pending_every, sync_append=sync_append,
                sync_write_through=sync_write_through,
                write_pipeline=write_pipeline, indexed_tapes=indexed_tapes,
                image_scrub=_image_scrub(data.get('image_scrub')),
                disk_space=disk_space_policy(data.get('disk_space')),
                remount_loop=remount_policy(data.get('remount_loop')))


class FolderUnreached(ValueError):
    """The folder of a library cannot be looked at now.  Nothing is wrong in
    the file, and the folder is not to be created: it is tried again."""


def _directory(path, value, name=None, storage=None, waits=None):
    """(the folder, whether it was looked at).  waits(name, storage, folder):
    whether this one is not to be: what it gives is then the path as text."""
    owner = f'Library {name}: ' if name else ''
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{owner}Invalid tape_directory')
    directory = Path(value)
    if not directory.is_absolute():
        directory = path.parent / directory
    if waits is not None and waits(name, storage, directory):
        return Path(os.path.abspath(directory)), False
    try:
        found = directory.resolve(strict=True)
        is_folder = stat.S_ISDIR(os.stat(found).st_mode)
    except OSError as exc:
        missing = isinstance(exc, FileNotFoundError)
        if reading.passing(exc, directory) or missing and reading.present(directory):
            raise FolderUnreached(f'{owner}tape_directory "{value}" ({directory}) cannot be looked '
                                  f'at now ({exc.strerror or exc}): does its file server answer?'
                                  ) from exc
        if not missing:
            raise
        # P2-4: the folder named, never a traceback.
        raise ValueError(f'{owner}tape_directory "{value}" ({directory}) does not exist: '
                         + ('is its network folder mounted?  If it is, create it'
                            if storage == per_drive_storage.NETWORK else 'create it')
                         + ' (the server does not)') from None
    if not is_folder:
        raise ValueError(f'{owner}tape_directory "{value}" must be a directory')
    return found, True


def expand_volumes(entries, allow_empty=False):
    """Design 53a: a volume inventory as VOLSERs and inclusive ranges
    "ET9000-ET9149" (the same prefix, a decimal suffix of the same width),
    in order; ValueError on anything else.  allow_empty: a library just
    created (53c) has none yet."""
    if not isinstance(entries, list) or (not entries and not allow_empty):
        raise ValueError('volumes must be a list of VOLSERs or ranges "ET9000-ET9149"')
    out = []
    for entry in entries:
        if not isinstance(entry, str):
            raise ValueError(f'Invalid volume {entry!r}')
        if '-' not in entry:
            if not LibraryPolicy.valid_volume(entry):
                raise ValueError(f'Invalid volume {entry!r}')
            out.append(entry)
            continue
        first, _, last = entry.partition('-')
        if not (LibraryPolicy.valid_volume(first) and LibraryPolicy.valid_volume(last)):
            raise ValueError(f'Invalid volume range {entry!r}')
        k = 6
        while k > 0 and first[k - 1].isdigit() and last[k - 1].isdigit():
            k -= 1
        if k == 6 or first[:k] != last[:k] or int(first[k:]) > int(last[k:]):
            raise ValueError(f'Invalid volume range {entry!r}: same prefix, decimal suffix, '
                             'first not above last')
        width = 6 - k
        out.extend(f'{first[:k]}{n:0{width}d}' for n in range(int(first[k:]), int(last[k:]) + 1))
    return out


def _policy(data):
    devices = _devices(data['devices'])
    volumes = expand_volumes(data['volumes'], allow_empty=True)
    if len(set(volumes)) != len(volumes):
        raise ValueError('Invalid or duplicate volume inventory')
    return LibraryPolicy(devices=devices, volumes=frozenset(volumes),
                         capacity_bytes=data.get('capacity_bytes', 0),
                         require_vol1=data['require_vol1'],
                         capacity_mode=data.get('capacity_mode', 'channel'))


def _capacities(name, drive_type, data):
    """Design 95 (09-11): the capacity of each medium of a library, as
    (base, ECCST, EHPCT) for LibraryPolicy.  Each medium of its drive type
    (DRIVE_MEDIA) takes its custom capacity, "capacity": {"MEDIAn": bytes}
    (0: no limit; as a virtual tape library presents volumes larger than
    the cartridge, z/OS still sees the same medium), or else IBM's
    (IBM_CAPACITY).  capacity_bytes
    is the base medium's custom capacity too, and with it alone the
    extended one is twice it (53d, 63.6)."""
    custom = data.get('capacity', {})
    media = DRIVE_MEDIA[drive_type]
    if not isinstance(custom, dict) or not set(custom) <= set(media):
        raise ValueError(f'Library {name}: capacity names the media of a {drive_type} drive: '
                         + ', '.join(media))
    for medium, value in custom.items():
        if not valid_capacity(value):
            raise ValueError(f'Library {name}: capacity {medium}: 0 (no limit) to 4 TB, in bytes')
    base = media[0]
    if base in custom and data.get('capacity_bytes') is not None:
        raise ValueError(f'Library {name}: {base} has a capacity twice '
                         '(capacity and capacity_bytes)')
    capacity = custom.get(base, data.get('capacity_bytes'))
    if capacity is None:
        capacity = IBM_CAPACITY[(drive_type, base)]
    extended = {'MEDIA2': None, 'MEDIA4': None}
    for medium in media[1:]:
        if medium in custom:
            extended[medium] = custom[medium]
        elif 'capacity_bytes' not in data:
            extended[medium] = IBM_CAPACITY[(drive_type, medium)]
    return capacity, extended['MEDIA2'], extended['MEDIA4']


LIBRARY_NAME = re.compile(r'[A-Z@#$][A-Z0-9@#$]{0,7}')


def _max_block(name, drive_type, value):
    """Design 78 (D67, #297): a library's optional "max_block", the longest
    block it stores, 65535 to 262144.  Absent (or null): 262144 for 3590
    drives (the MAXBLKSZ z/OS takes from ETAPE's 3590 RDC), 65535 for the
    others; a 3480 or 3490E announces 65535 and takes no more."""
    if value is None:
        return MAX_BLOCK_3590 if drive_type == '3590' else MAX_BLOCK
    if type(value) is not int or not MAX_BLOCK <= value <= MAX_BLOCK_3590:
        raise ValueError(f'Library {name}: max_block is {MAX_BLOCK} to {MAX_BLOCK_3590}')
    if value > MAX_BLOCK and drive_type != '3590':
        raise ValueError(f'Library {name}: a max_block above {MAX_BLOCK} needs 3590 drives')
    return value


MAX_SCRATCH_THRESHOLD = 999999          # ISMF's Scratch Threshold: 0 to 999999


def _scratch_threshold(name, drive_type, standalone, value):
    """A stand-alone library's optional "scratch_threshold": {"MEDIA1": 5},
    the scratch volumes of each medium of its drive type under which the
    server warns (per_drive_scratchsupply), 0 to 999999 (0: no warning), as
    ISMF's Scratch Threshold of an SMS tape library.  An SMS library's
    warning is OAM's (CBR3660A): refused there.  Absent or null: ()."""
    if value is None:
        return ()
    if not standalone:
        raise ValueError(f'Library {name}: scratch_threshold is for a stand-alone library '
                         '(an SMS library\'s is OAM\'s: ISMF Scratch Threshold, CBR3660A)')
    media = DRIVE_MEDIA[drive_type]
    if not isinstance(value, dict) or not set(value) <= set(media):
        raise ValueError(f'Library {name}: scratch_threshold names the media of a {drive_type} '
                         'drive: ' + ', '.join(media))
    for medium, count in value.items():
        if type(count) is not int or not 0 <= count <= MAX_SCRATCH_THRESHOLD:
            raise ValueError(f'Library {name}: scratch_threshold {medium}: a number of volumes, '
                             f'0 to {MAX_SCRATCH_THRESHOLD}')
    return tuple((medium, value[medium]) for medium in media if medium in value)


def _systems(value):
    """Design 91a (91.6): the top-level "systems", {"SYSA": {}, "SYSB":
    {"sysplex": "LOCAL"}}: 1 to 32 systems, each name 1-8 of A-Z 0-9 @ # $
    (CVTSNAME's, or SYSTEM= of ETAPECFG), each value an object with an
    optional "sysplex" of the same form.  (Absent from the file: no
    systems, as before; the caller does not call it then.)  Design 91.18:
    and an optional "addresses", 1 to 64 IPv4 or IPv6 addresses or
    networks ("192.0.2.13", "10.1.0.0/16") a HELO naming it may come
    from.  Design 114: "tls" and "tls_names"."""
    if not isinstance(value, dict) or not 1 <= len(value) <= 32:
        raise ValueError('systems names 1 to 32 z/OS systems: {"SYSA": {}, "SYSB": {}}')
    out = []
    for name, entry in value.items():
        if not isinstance(name, str) or SYSTEM_NAME.fullmatch(name) is None:
            raise ValueError(f'Invalid system name {name!r}: 1-8 of A-Z 0-9 @ # $')
        if not isinstance(entry, dict) or not set(entry) <= {'sysplex', 'addresses', 'tls',
                                                             'tls_names'}:
            raise ValueError(f'System {name}: an object with optionally "sysplex", "addresses", '
                             '"tls" and "tls_names"')
        sysplex = entry.get('sysplex')
        if sysplex is not None and (not isinstance(sysplex, str)
                                    or SYSTEM_NAME.fullmatch(sysplex) is None):
            raise ValueError(f'System {name}: invalid sysplex {sysplex!r}: 1-8 of A-Z 0-9 @ # $')
        out.append(SystemConfiguration(name, sysplex, _addresses(name, entry),
                                       *_system_tls(name, entry)))
    return tuple(out)


TLS_NAME = re.compile(r'[A-Z0-9.-]{1,64}')


def _system_tls(name, entry):
    """Design 114.17: a system's ("tls", "tls_names").  Without names, those
    of its certificate are compared with the name of the system."""
    mode = entry.get('tls', per_drive_tls.OFF)
    if mode not in per_drive_tls.MODES:
        raise ValueError(f'System {name}: tls is "off", "optional" or "required"')
    if 'tls_names' not in entry:
        return mode, () if mode == per_drive_tls.OFF else (name,)
    if mode == per_drive_tls.OFF:
        raise ValueError(f'System {name}: tls_names goes with "tls": "optional" or "required"')
    names = entry['tls_names']
    if (not isinstance(names, list) or not 1 <= len(names) <= 8
            or any(not isinstance(one, str) or not one.isascii()
                   or TLS_NAME.fullmatch(one.upper()) is None for one in names)):
        raise ValueError(f'System {name}: tls_names is a list of 1 to 8 names of a certificate, '
                         'each 1-64 of A-Z 0-9 . -, with no wildcards: ["SYSA.EXAMPLE.COM"]')
    return mode, tuple(dict.fromkeys(one.upper() for one in names))


def _addresses(name, entry):
    """Design 91.18: a system's "addresses" (absent: none, any address)."""
    if 'addresses' not in entry:
        return ()
    value = entry['addresses']
    if (not isinstance(value, list) or not 1 <= len(value) <= 64
            or any(not isinstance(item, str) for item in value)):
        raise ValueError(f'System {name}: addresses is a list of 1 to 64 addresses or networks: '
                         '["192.0.2.13", "10.1.0.0/16"]')
    networks = []
    for item in value:
        text = item.strip()
        # 91.18 review (P3): what could never match, or match more than
        # written, is refused rather than taken: a scope (fe80::1%4), an
        # IPv4 address written as IPv6 (::ffff:a.b.c.d: the peer is
        # compared as IPv4) and host bits under the prefix (10.1.2.3/16).
        if '%' in text:
            raise ValueError(f'System {name}: {item!r}: no scope (%) in an address')
        try:
            network = ipaddress.ip_network(text, strict=True)
        except ValueError:
            raise ValueError(f'System {name}: invalid address or network {item!r} '
                             '(an address, or a network with no host bits: 10.1.0.0/16)') from None
        if network.version == 6 and network.network_address.ipv4_mapped is not None:
            raise ValueError(f'System {name}: {item!r}: write the IPv4 address itself')
        if network not in networks:
            networks.append(network)
    return tuple(networks)


def _library_systems(name, data, known, standalone):
    """Design 91a: a library's "systems", checked against the top-level
    ones (known; None when the file names none).  A library with RMM and
    OAM names exactly one (a partition: each system has its own RMM CDS and
    TCDB; shared only in an RMMplex, 91.15, later); a stand-alone one one
    or several (shared: its catalog is the server's)."""
    value = data.get('systems')
    if known is None:
        if 'systems' in data:               # _library refuses it first; kept as a guard
            raise ValueError(f'Library {name}: "systems" needs the top-level "systems"')
        return ()
    if value is None:
        raise ValueError(f'Library {name}: with "systems" at the top every library names its '
                         'systems')
    if (not isinstance(value, list) or not value
            or any(not isinstance(s, str) for s in value) or len(set(value)) != len(value)):
        raise ValueError(f'Library {name}: systems is a list of distinct system names')
    unknown = [s for s in value if s not in known]
    if unknown:
        raise ValueError(f'Library {name}: system {unknown[0]} is not in "systems"')
    if not standalone and len(value) != 1:
        raise ValueError(f'Library {name}: a library with RMM and OAM is one system\'s '
                         '(a stand-alone library may be shared)')
    return tuple(value)


def _library(path, data, shared, known=None, cloud=None, waits=None):
    """One library of the file (design 53a).  Design 69: optional
    "standalone": true for units in no tape library; its devices as any
    library's, its volumes may start empty (the management API registers
    them), library_id stays optional and informative.  Nothing of a
    library entry is RMM's, so nothing else is refused with it; the global
    RMM settings simply do not apply to it (rmm_agent off, scratch_reclaim
    purges quarantine only: per_drive_server).  Design 91a: "systems",
    the systems it serves (_library_systems), when the file names systems
    (known).  Design 146: "cloud", which needs the server's (cloud).
    waits: _directory's."""
    optional = {'library_id', 'drive_type', 'media', 'capacity_mode', 'standalone', 'max_block',
                'capacity_bytes', 'capacity', 'disk_space', 'scratch_threshold', 'storage',
                'cloud'}
    if known is not None:
        # Design 91a: "systems" is a key of a library only when the file
        # names systems; without them a library is exactly as before (the
        # key, even null, is not a documented one: refused as any other).
        optional = optional | {'systems'}
    if not isinstance(data, dict) or not {'name'} | LIBRARY_REQUIRED <= set(data) <= \
            {'name'} | LIBRARY_KEYS | optional:
        label = data.get('name') if isinstance(data, dict) else None
        raise _keys_error('A library must contain exactly the documented keys', data,
                          {'name'} | LIBRARY_REQUIRED, {'name'} | LIBRARY_KEYS | optional,
                          where=f'library {label}: ' if isinstance(label, str) else '')
    name = data['name']
    if not isinstance(name, str) or LIBRARY_NAME.fullmatch(name) is None:
        raise ValueError(f'Invalid library name {name!r}: 1-8 of A-Z 0-9 @ # $, not a digit first')
    library_id = data.get('library_id')
    if library_id is not None and (not isinstance(library_id, str)
                                   or re.fullmatch(r'[0-9A-F]{5}', library_id) is None):
        raise ValueError(f'Invalid library_id {library_id!r}: five hex digits (HCD, ISMF)')
    drive_type = data.get('drive_type', '3480')
    if drive_type not in ('3480', '3490E', '3590'):
        raise ValueError(f'Invalid drive_type {drive_type!r}: 3480, 3490E or 3590')
    standalone = data.get('standalone', False)
    if type(standalone) is not bool:
        raise ValueError(f'Library {name}: standalone must be true or false')
    storage = data.get('storage')
    if storage is not None and storage not in per_drive_storage.KINDS:
        raise ValueError(f'Library {name}: storage is "local" or "network"')
    copies = library_cloud(data.get('cloud'), cloud, f'Library {name}: ')
    systems = _library_systems(name, data, known, standalone)
    policy = _policy(data)
    media = data.get('media', {})
    if not isinstance(media, dict) or not set(media) <= {'ECCST', 'EHPCT'}:
        raise ValueError('media names only ECCST (MEDIA2) or EHPCT (MEDIA4) volumes; '
                         'the rest are CST or HPCT')
    lists = {}
    for kind, drive in (('ECCST', '3490E'), ('EHPCT', '3590')):
        lists[kind] = frozenset(expand_volumes(media[kind])) if kind in media else frozenset()
        if lists[kind] and drive_type != drive:
            raise ValueError(f'Library {name}: {kind} cartridges need {drive} drives')
        if not lists[kind] <= policy.volumes:
            raise ValueError(f'Library {name}: an {kind} volume is not in its inventory')
    max_block = _max_block(name, drive_type, data.get('max_block'))
    capacity, eccst_capacity, ehpct_capacity = _capacities(name, drive_type, data)
    threshold = _scratch_threshold(name, drive_type, standalone, data.get('scratch_threshold'))
    if 'disk_space' in data:
        # Its own thresholds (each optional) over the server's.
        shared = dict(shared, disk_space=disk_space_policy(data['disk_space'], shared['disk_space'],
                                                           f'Library {name}: '))
    # 53d, 63.6: the mounts of those cartridges report their own capacity;
    # a 3590 library's other cartridges are HPCT.  Design 95: each one's
    # custom or IBM's.
    policy = replace(policy, capacity_bytes=capacity, eccst_volumes=lists['ECCST'],
                     eccst_capacity_bytes=eccst_capacity,
                     ehpct_volumes=lists['EHPCT'],
                     ehpct_capacity_bytes=ehpct_capacity,
                     base_media='HPCT' if drive_type == '3590' else 'CST',
                     max_block=max_block)
    folder, found = _directory(path, data['tape_directory'], name, storage, waits)
    return LibraryConfiguration(folder, policy, found=found,
                                name=name, library_id=library_id, drive_type=drive_type,
                                eccst_volumes=lists['ECCST'], ehpct_volumes=lists['EHPCT'],
                                standalone=standalone, systems=systems,
                                scratch_threshold=threshold, storage=storage, cloud=copies,
                                **shared)


def library_names(data):
    """The names in a configuration as it was read, right or not: who works in
    the folders of some of its libraries only gives the others as `missing` to
    load_server_configuration, and one that does not answer stops nobody else."""
    entries = data.get('libraries') if isinstance(data, dict) else None
    return [entry.get('name') for entry in (entries if isinstance(entries, list) else ())
            if isinstance(entry, dict)]


def nested(one, other):
    """Whether two folders are the same one, or one of them is in the other."""
    return one == other or one.is_relative_to(other) or other.is_relative_to(one)


def on_network(storage, folder):
    """Whether the start takes a library for one on network storage: its
    "storage" says so or, without one, its path of Windows is another machine's
    share."""
    return (storage == per_drive_storage.NETWORK
            or storage is None and per_drive_storage.is_share(folder))


def load_server_configuration(path, start=False, missing=()):
    """Design 53a: the libraries of a configuration file (schema 2: they
    are listed under "libraries", with the shared settings at the top).
    One unit, one volume and one folder belong to a single library.

    Design 176.1: every folder is looked at, and one that is not there is an
    error, but for those whose configuration then says found=False and whose
    path is only compared as text.  start: the server's own start, for which
    they are all the ones on network storage (on_network): it serves the others
    while one of them is not there.  Not with "ha", which needs them all.
    missing: the names of those that a server that runs still waits for, or
    whose folder is nothing of who asks (library_names)."""
    path = Path(path).resolve(strict=True)
    data = _read(path)
    keys = {'schema_version', 'protocol_version', 'libraries'}
    if not isinstance(data, dict) or not keys <= set(data) <= keys | GLOBAL_KEYS | {'systems'}:
        raise _keys_error('Configuration must contain exactly the documented keys', data, keys,
                          keys | GLOBAL_KEYS | {'systems'})
    for key, expected in (('schema_version', 2), ('protocol_version', VERSION)):
        if type(data[key]) is not int or data[key] != expected:
            raise ValueError(f'Incompatible {key}')
    if not isinstance(data['libraries'], list) or not data['libraries']:
        raise ValueError('libraries must list at least one library')
    shared = _globals(data)
    if type(data.get('journal_reads', False)) is not bool:
        raise ValueError('journal_reads is true or false')
    ha = _ha(data['ha']) if 'ha' in data else None          # design 103, S3
    cloud = cloud_configuration(data.get('cloud'), path.parent)
    # Design 91a (91.6): "systems" at the top names the z/OS systems; then
    # every library names its own.  Absent, everything is as before.
    systems = _systems(data['systems']) if 'systems' in data else ()
    known = tuple(system.name for system in systems) if 'systems' in data else None

    def waits(name, storage, folder):
        return name in missing or start and ha is None and on_network(storage, folder)
    libraries = tuple(_library(path, entry, shared, known, cloud, waits)
                      for entry in data['libraries'])
    names, ids, devices, volumes, folders = set(), set(), set(), set(), []
    for lib in libraries:
        if lib.name in names:
            raise ValueError(f'Library {lib.name} twice')
        names.add(lib.name)
        # Design 91a: a unit and a library_id are a system's (its IOCP, HCD
        # and ISMF): unique within each system the library serves, not in
        # the whole server.  Volumes, folders and names are the server's.
        scopes = lib.systems or (None,)
        for scope in scopes:
            if lib.library_id is not None and (scope, lib.library_id) in ids:
                raise ValueError(f'Library {lib.name}: library_id {lib.library_id} is another '
                                 f'library\'s' + (f' of system {scope}' if scope else ''))
            ids.add((scope, lib.library_id))
            clash = {(scope, d) for d in lib.policy.devices} & devices
            if clash:
                _, device = min(clash)
                raise ValueError(f'Library {lib.name}: a unit is already in another library'
                                 + (f' of system {scope} ({device:04X})' if scope else ''))
            devices |= {(scope, d) for d in lib.policy.devices}
        if volumes & lib.policy.volumes:
            raise ValueError(f'Library {lib.name}: a volume is already in another library')
        volumes |= lib.policy.volumes
        if any(nested(lib.tape_directory, other) for other in folders):
            raise ValueError(f'Library {lib.name}: its folder is another library\'s')
        folders.append(lib.tape_directory)
    if systems:
        idle = [system.name for system in systems
                if not any(system.name in lib.systems for lib in libraries)]
        if idle:
            raise ValueError(f'System {idle[0]} has no library')
        check_session_limit(libraries, systems)
    return ServerConfiguration(path, libraries, systems, ha,
                               logging=(_logging(data['logging'], path, ha)
                                        if 'logging' in data else None),
                               restart_commands=(_service(data['service'])
                                                 if 'service' in data else ()),
                               cloud=cloud,
                               metrics=(_metrics(data['metrics'], path)
                                        if 'metrics' in data else None),
                               alerts=alerts_configuration(data.get('alerts'), path.parent),
                               security=(_security(data['security'], systems)
                                         if 'security' in data else SecurityConfiguration()),
                               journal_reads=data.get('journal_reads', False))


def systems_session_bound(libraries, systems):
    """Design 91a (91.6): the sessions a server of several systems keeps:
    every unit of every library of each system (a shared library's once a
    system: each has its own units) and one control session (0600) a
    system."""
    from per_drive_loopback import session_bound
    return session_bound([len(lib.policy.devices) for system in systems
                          for lib in libraries if system.name in lib.systems],
                         controls=len(systems))


def check_session_limit(libraries, systems):
    """Design 91a (91.6, 91.10): a configuration of several systems whose
    sessions exceed what this platform's selector can watch is refused
    (the server does not start; the API does not save it), with the count.
    A server that names no systems is not checked (as before)."""
    from per_drive_loopback import platform_session_limit
    bound, limit = systems_session_bound(libraries, systems), platform_session_limit()
    if limit is not None and bound > limit:
        raise ValueError(f'{bound} sessions ({bound - len(systems)} units and {len(systems)} '
                         f'control sessions) exceed the {limit} this platform\'s selector '
                         'watches (per_drive_loopback.platform_session_limit): fewer units, '
                         'or one server a system')


def save_server_configuration(path, data, before_replace=None, missing=()):
    """Design 53c: write a new configuration only if it loads (every check
    of load_server_configuration, the folders included): a temporary file
    beside it, then a rename; the previous one kept as .prev.  before_replace
    (optional) runs once it loads and before the rename (the scratch images
    of new volumes), so a configuration never names a volume without one.
    On any error nothing is replaced.  D65: both files reach the disk before
    the rename that names the configuration.  HA2 (design 103 phase 2): both
    through per_drive_fence.write_atomic, the temporary names its own (no
    fixed .new), the .prev written whole too.  missing: the libraries whose
    folders are not looked at (load_server_configuration)."""
    import per_drive_fence as fence
    path = Path(path).resolve(strict=True)

    def verify(temporary):
        config = load_server_configuration(temporary, missing=missing)
        if before_replace is not None:
            before_replace(config)
        fence.write_atomic(path.with_name(path.name + '.prev'), reading.read_bytes(path))

    fence.write_atomic(path, (json.dumps(data, indent=1) + '\n').encode('utf-8'),
                       verify=verify, attempts=1)
