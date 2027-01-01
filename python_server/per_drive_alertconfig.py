"""The "alerts" of the configuration: where the server's alerts are sent, and
the secrets of a webhook (design 175.5).

alerts_configuration() checks the form of the server's "alerts" key and makes
an AlertsConfiguration of it.  It reads no file and looks up no name: a server
whose destinations are wrong still serves its tapes.  Only a value that could
never work is refused, with the name of its key.

The secrets of a webhook are never in the configuration.  They are in its
secrets_file, a JSON object with url, bearer_token and hmac_key, each optional:
the address of a chat is a secret too, so it may be there instead.  Whoever
sends reads it with read_secrets(), each time.

No text made here repeats a value, and no repr shows the path of a url, a user,
a password, a token or a key.
"""
from dataclasses import dataclass, field
import difflib
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from per_drive_cloudconfig import (PORTS, _host_name, _is_loopback, _object, _pairs, _printable,
                                   _within)
import per_drive_reading as reading

# Every alert (design 175.4), with what it is.
ALERTS = {
    'folder.silent': "a library's folder does not answer or cannot be read",
    'disk.space': "the disk of a library's folder is almost full",
    'scratch.supply': 'a stand-alone library has few scratch volumes, or none',
    'scratch.refused': 'a library takes no new scratch mounts: its disk is too full',
    'volume.retained': 'volumes of a library are retained and cannot be mounted',
    'zos.unreachable': 'the connection of a z/OS system was lost and it has no session',
    'zos.control_lost': 'a z/OS system has units connected and no control session',
    'zos.tls': 'a z/OS system that uses TLS connects in clear, or its connections are refused',
    'audit.stopped': 'the audit journal cannot be written',
    'audit.gap': 'audit records of a z/OS system are missing',
    'image.mismatch': 'the check of the images found one that is not what was written',
    'image.late': 'the check of the images does not keep up with its days',
    'mount.loop': 'a loop of mounts of the same volume was refused',
    'unit.fenced': 'units are out of use until the server is started again',
    'listener.stopped': 'the port of the tape units takes no connections',
    'cloud.failing': 'the copies of a library to the cloud fail or are late',
    'cloud.missing': 'the only copy of a tape is not in the cloud',
    'library.partial': 'a part of a library could not be loaded at the start',
    'library.missing': 'a library of the configuration is not in service',
    'api.errors': 'the management API ends requests with an internal error',
    'login.failures': 'many passwords of the management API were wrong in a short while',
    'users.missing': 'the file of the users has none now, or cannot be read: nobody can sign in',
    'server.unclean_stop': 'the server ended before without its orderly stop',
    'server.draining': 'a planned restart or stop of the server waits for volumes to be unmounted',
    'server.drain_expired': 'a planned restart or stop of the server was not done in its time',
    'alerts.undelivered': 'a destination does not take the alerts',
    'certificate.ending': 'a certificate that the server uses ends soon, or has ended',
    'certificate.refused': 'a new certificate of the server cannot be used',
    'rmm.refused': 'RMM refuses the commands of volumes of a library',
    'ha.no_standby': 'no other node waits to take over',
    'zos.clock': 'the UTC time of a z/OS system is not the one of the server',
}
SEVERITIES = ('warning', 'critical')
FORMATS = ('etape', 'text')
# The codes of RFC 5424 of who is neither a system nor a mail program.
FACILITIES = {'user': 1, 'daemon': 3} | {f'local{n}': 16 + n for n in range(8)}
# The standard port of each transport of syslog (RFC 5426, 6587 and 5425).
SYSLOG_PORTS = {'udp': 514, 'tcp': None, 'tls': 6514}
MAX_DESTINATIONS = 4
MAX_URL = 2048
MAX_SECRETS = 65536                 # bytes of the file
MAX_SECRET = 8192                   # characters of a value
MIN_HMAC_KEY = 32

_NAME = re.compile(r'[a-z0-9._-]{1,32}')
_COMMON = ('name', 'type', 'min_severity', 'ca_file')
_KEYS = {'webhook': (*_COMMON, 'url', 'format', 'secrets_file', 'allow_http'),
         'syslog': (*_COMMON, 'host', 'port', 'transport', 'facility')}
_NEEDED = {'webhook': ('name', 'type'), 'syslog': ('name', 'type', 'host', 'transport')}


@dataclass(frozen=True)
class Destination:
    """One of "destinations".  type 'webhook': url (None: the secrets_file has
    it), format, secrets_file, allow_http.  type 'syslog': host, port,
    transport, facility.  ca_file: None, the certificates of the system; with
    it, only its own."""
    name: str
    type: str
    min_severity: str = 'warning'
    ca_file: Path = None
    url: str = field(default=None, repr=False)
    format: str = 'etape'
    secrets_file: Path = None
    allow_http: bool = False
    host: str = None
    port: int = None
    transport: str = None
    facility: str = 'local0'


@dataclass(frozen=True)
class AlertsConfiguration:
    """The server's "alerts"; without one, no destination.  repeat_hours: 0,
    an active alert is not sent again; mute: names of ALERTS; heartbeat_minutes
    (design 181.6): 0, no destination is told that the server is alive."""
    destinations: tuple = ()
    repeat_hours: float = 24.0
    mute: tuple = ()
    heartbeat_minutes: float = 0.0


@dataclass(frozen=True)
class Address:
    """The parts of the url of a webhook.  path: with its query; login:
    "user:password", or None; local: it is this machine."""
    scheme: str
    host: str                       # an IPv6 address without its brackets
    port: int
    local: bool
    path: str = field(repr=False)
    login: str = field(repr=False)

    @property
    def named(self):
        """What the Host header says."""
        return _joined(self.host, None if self.port == PORTS[self.scheme] else self.port)

    @property
    def target(self):
        """What may be shown of it: the scheme, the host and the port."""
        return f'{self.scheme}://{_joined(self.host, self.port)}'


def _joined(host, port):
    host = f'[{host}]' if ':' in host else host
    return host if port is None else f'{host}:{port}'


def webhook_address(value, allow_http=False, secret=False):
    """The Address of a webhook's url.  secret: it comes from a secrets_file,
    where it may have a user, a password and a query.  ValueError on anything
    else, without the value."""
    parts = host = port = None
    if isinstance(value, str) and len(value) <= MAX_URL and _printable(value):
        try:
            parts = urlsplit(value)
            host, port = _host_name(parts.hostname or ''), parts.port
        except ValueError:                              # its text has a part of the url
            host = None
    if host is None or port == 0 or '#' in value or '\\' in value or parts.netloc.endswith(':'):
        raise ValueError('url is https://HOST/PATH or https://HOST:PORT/PATH')
    if not secret and ('@' in parts.netloc or '?' in value):
        raise ValueError('url with a user, a password or a query in it: such a url goes in the '
                         'secrets_file')
    host = host.strip('[]')
    local = _is_loopback(host)
    if parts.scheme != 'https' and not (parts.scheme == 'http' and (local or allow_http)):
        raise ValueError('url is https (http only to this machine, 127.0.0.1, or with '
                         '"allow_http": true)')
    login = None
    if '@' in parts.netloc:
        login = unquote(f'{parts.username}:{parts.password or ""}')
    return Address(parts.scheme, host, port or PORTS[parts.scheme], local,
                   (parts.path or '/') + (f'?{parts.query}' if parts.query else ''), login)


def _one_of(value, key, allowed):
    if not isinstance(value, str) or value not in allowed:
        *most, last = allowed
        raise ValueError(f'{key} is {", ".join(most)} or {last}')
    return value


def _file(value, key, base):
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or '\0' in value:
        raise ValueError(f'{key} is the name of a file')
    return Path(value) if Path(value).is_absolute() else Path(base) / value


def _webhook(entry, base):
    default = Destination
    allow_http = entry.get('allow_http', default.allow_http)
    if type(allow_http) is not bool:
        raise ValueError('allow_http is true or false')
    url, secrets_file = entry.get('url'), _file(entry.get('secrets_file'), 'secrets_file', base)
    if url is None and secrets_file is None:
        raise ValueError('a webhook has a url or a secrets_file')
    if url is not None:
        webhook_address(url, allow_http)
    return dict(url=url, secrets_file=secrets_file, allow_http=allow_http,
                format=_one_of(entry.get('format', default.format), 'format', FORMATS))


def _syslog(entry, base):
    host = entry['host']
    host = _host_name(host.lower()) if isinstance(host, str) else None
    if host is None:
        raise ValueError('host is a name or an address')
    transport = _one_of(entry['transport'], 'transport', tuple(SYSLOG_PORTS))
    port = entry.get('port', SYSLOG_PORTS[transport])
    if port is None:
        raise ValueError(f'port is needed with {transport}, which has no standard one')
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('port is 1 to 65535')
    if entry.get('ca_file') is not None and transport != 'tls':
        raise ValueError('ca_file is only for the transport tls')
    return dict(host=host.strip('[]'), port=port, transport=transport,
                facility=_one_of(entry.get('facility', Destination.facility), 'facility',
                                 tuple(FACILITIES)))


def _destination(entry, base, owner):
    """A Destination.  owner starts the text of an error until the entry has a
    name."""
    if not isinstance(entry, dict):
        raise ValueError(f'{owner}: not a JSON object')
    name = entry.get('name')
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError(f'{owner}: name is 1 to 32 of a-z 0-9 . _ -')
    from per_drive_config import key_problems           # which imports this module
    try:
        kind = _one_of(entry.get('type'), 'type', tuple(_KEYS))
        for key in ('bearer_token', 'hmac_key'):
            if key in entry:
                raise ValueError(f'{key} goes in the secrets_file')
        severity = _one_of(entry.get('min_severity', Destination.min_severity), 'min_severity',
                           SEVERITIES)
        problems = key_problems(entry, _NEEDED[kind], _KEYS[kind])
        if problems:
            raise ValueError(problems)
        own = {'webhook': _webhook, 'syslog': _syslog}[kind](entry, base)
        return Destination(name=name, type=kind, min_severity=severity,
                           ca_file=_file(entry.get('ca_file'), 'ca_file', base), **own)
    except ValueError as exc:
        text = str(exc)
    raise ValueError(f'alerts: {name}: {text}')


def _mute(value):
    if not isinstance(value, list):
        raise ValueError('alerts: mute is a list of names of alerts')
    for number, name in enumerate(value, 1):
        if not isinstance(name, str) or name not in ALERTS:
            close = difflib.get_close_matches(str(name), ALERTS, n=1)
            raise ValueError(f'alerts: mute: the name {number} is not of an alert '
                             + (f'(did you mean "{close[0]}"?)' if close else
                                f'(they are {", ".join(ALERTS)})'))
    return tuple(dict.fromkeys(value))


def alerts_configuration(value, base):
    """The AlertsConfiguration of the server's "alerts"; without it (absent or
    null), the one with no destinations.  base: the folder of the
    configuration, for the names of files that are relative.  ValueError on
    anything else."""
    default = AlertsConfiguration
    if value is None:
        return default()
    _object(value, 'alerts', (), default.__dataclass_fields__)
    entries = value.get('destinations', [])
    if not isinstance(entries, list) or len(entries) > MAX_DESTINATIONS:
        raise ValueError(f'alerts: destinations is a list of at most {MAX_DESTINATIONS}')
    found = {}
    for number, entry in enumerate(entries, 1):
        each = _destination(entry, base, f'alerts: destination {number}')
        if each.name in found:
            raise ValueError(f'alerts: two destinations with the name {each.name}')
        found[each.name] = each
    hours = value.get('repeat_hours', default.repeat_hours)
    if not _within(hours, 0, 168):
        raise ValueError('alerts: repeat_hours is 0 (never) to 168')
    minutes = value.get('heartbeat_minutes', default.heartbeat_minutes)
    if not _within(minutes, 0, 1440) or 0 < minutes < 1:
        raise ValueError('alerts: heartbeat_minutes is 0 (never) or 1 to 1440')
    return default(tuple(found.values()), float(hours), _mute(value.get('mute', [])),
                   float(minutes))


# -- the secrets ---------------------------------------------------------------------

class SecretsError(ValueError):
    """A secrets_file that is not one.  Its text, which goes after the name of
    the file, names the key and never has a value."""


@dataclass(frozen=True)
class Secrets:
    url: str = field(default=None, repr=False)
    bearer_token: str = field(default=None, repr=False)
    hmac_key: str = field(default=None, repr=False)


def read_secrets(path):
    """The Secrets of a secrets_file; SecretsError, or the OSError of the read.
    It may wait for as long as its folder does."""
    keys = tuple(Secrets.__dataclass_fields__)
    with reading.open_read(path) as stream:
        data = stream.read(MAX_SECRETS + 1)
    found = None
    if len(data) <= MAX_SECRETS:
        try:
            found = json.loads(data.decode('utf-8-sig'), object_pairs_hook=_pairs)
        except (ValueError, RecursionError):            # they have the text of the file
            pass
    if not isinstance(found, dict) or not set(found) <= set(keys):
        raise SecretsError(f'it is not a JSON object of {", ".join(keys)}')
    found = {key: value for key, value in found.items() if value is not None}
    for key, value in found.items():
        if not isinstance(value, str) or len(value) > MAX_SECRET or not _printable(value):
            raise SecretsError(f'{key} is not printable ASCII without blanks')
    if len(found.get('hmac_key', '#' * MIN_HMAC_KEY)) < MIN_HMAC_KEY:
        raise SecretsError(f'hmac_key has less than {MIN_HMAC_KEY} characters')
    return Secrets(**found)
