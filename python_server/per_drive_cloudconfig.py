"""The cloud tier's configuration and credentials (design 146.2).

The server's "cloud" key says which bucket of which S3 compatible store
takes the copies; a library's says whether its tapes are copied and when a
copied one may leave the disk.  Both are checked for their form only: the
loader reads neither the credentials nor the CA file and never uses the
network, so a server whose cloud is wrong still serves its tapes.

The credentials are never in the configuration.  They are in
credentials_file, a JSON object, or in the environment (AWS_ACCESS_KEY_ID,
AWS_SECRET_ACCESS_KEY, AWS_SESSION_TOKEN).  No text made here holds a value
of theirs, nor the value of an endpoint or a proxy that is refused: a
password may be inside it.
"""
from dataclasses import dataclass
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import threading
from urllib.parse import urlsplit

import per_drive_reading as reading

# A read of an archived object waits for hours (GLACIER, DEEP_ARCHIVE): a
# mount cannot.  GLACIER_IR is read at once.
STORAGE_CLASSES = ('STANDARD', 'STANDARD_IA', 'ONEZONE_IA', 'INTELLIGENT_TIERING', 'GLACIER_IR')
ADDRESSINGS = ('path', 'virtual')
CHECKSUMS = ('sha256', 'none')
MAX_PREFIX = 200                    # an object's key is at most 1024 bytes; ours adds 150
MAX_TRANSFERS = 16
MAX_CREDENTIALS = 65536             # bytes of the file
MAX_CREDENTIAL = 8192               # characters of a value
PORTS = {'https': 443, 'http': 80}

_HOST = re.compile(r'(?=.{1,253}\Z)[a-z0-9_]([a-z0-9_-]*[a-z0-9_])?(\.[a-z0-9_]([a-z0-9_-]*[a-z0-9_])?)*')
_BUCKET = re.compile(r'[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]')
_PREFIX = re.compile(r"([A-Za-z0-9!_.*'()-]+/)*")
_REGION = re.compile(r'[A-Za-z0-9_-]{1,64}')


@dataclass(frozen=True)
class CloudConfiguration:
    """The server's "cloud".  endpoint: canonical ("https://host[:port]",
    the port only when it is not the scheme's), so two spellings of one
    endpoint are equal; credentials_file: None, the environment; ca_file:
    None, the system's certificates (with it, only its); proxy: None or
    "http://host:port"; mb_per_second: 0, no limit."""
    endpoint: str
    region: str
    bucket: str
    prefix: str = 'etape/'
    addressing: str = 'path'
    credentials_file: Path = None
    ca_file: Path = None
    proxy: str = None
    storage_class: str = 'STANDARD'
    checksum: str = 'sha256'
    mb_per_second: float = 0.0
    transfers: int = 2


@dataclass(frozen=True)
class EvictPolicy:
    """When a library's tapes leave the disk by themselves: from
    start_percent of its file system used down to stop_percent, never one
    used less than min_age_hours ago."""
    start_percent: float = 80.0
    stop_percent: float = 70.0
    min_age_hours: float = 24.0


@dataclass(frozen=True)
class LibraryCloud:
    """A library's "cloud".  copy: its closed tapes are copied,
    copy_after_minutes after their last use; behind_hours: a closed tape
    without a copy for longer is a warning; evict: None, no tape leaves the
    disk by itself."""
    copy: bool = True
    copy_after_minutes: float = 60.0
    behind_hours: float = 24.0
    evict: EvictPolicy = None


def _within(value, low, high):
    if type(value) is int:
        return low <= value <= high
    return type(value) is float and math.isfinite(value) and low <= value <= high


def _object(value, message, required, allowed):
    """`value` as it is, or a ValueError that names its keys that are not
    known and the missing ones (never their values)."""
    if isinstance(value, dict) and set(required) <= set(value) <= set(allowed):
        return value
    problems = 'not a JSON object'
    if isinstance(value, dict):
        from per_drive_config import key_problems
        problems = key_problems(value, required, allowed)
    raise ValueError(f'{message}: {problems}')


def _printable(text):
    """Printable ASCII without blanks: what goes in a request as it is."""
    return bool(text) and all(33 <= ord(c) <= 126 for c in text)


def _is_loopback(host):
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _host_name(host):
    if ':' in host:                                     # urlsplit took its brackets
        try:
            return f'[{ipaddress.IPv6Address(host)}]'
        except ValueError:
            return None
    return host if _HOST.fullmatch(host) else None


def _address(value, field, example):
    """(scheme, host, port or None) of an endpoint or a proxy.  What is
    refused is not repeated: it may hold a password."""
    if not isinstance(value, str) or not _printable(value):
        raise ValueError(f'cloud: {field} is {example}')
    if '@' in value:
        raise ValueError(f'cloud: {field} with a user or a password in it: they go in the '
                         'credentials file')
    parts = None
    try:
        parts = urlsplit(value)
        host, port = _host_name(parts.hostname or ''), parts.port
    except ValueError:
        host = port = None
    if (host is None or port == 0 or parts.path not in ('', '/') or '?' in value or '#' in value
            or '\\' in value or parts.netloc.endswith(':')):
        raise ValueError(f'cloud: {field} is {example}')
    return parts.scheme, host, port


def _endpoint(value):
    scheme, host, port = _address(value, 'endpoint',
                                  'https://HOST or https://HOST:PORT, with no path')
    if scheme not in PORTS or scheme == 'http' and not _is_loopback(host.strip('[]')):
        raise ValueError('cloud: endpoint is https (http only to a loopback address, 127.0.0.1)')
    return f'{scheme}://{host}' + (f':{port}' if port not in (None, PORTS[scheme]) else '')


def _proxy(value):
    if value is None:
        return None
    scheme, host, port = _address(value, 'proxy', 'http://HOST:PORT')
    if scheme != 'http' or port is None:
        raise ValueError('cloud: proxy is http://HOST:PORT')
    return f'http://{host}:{port}'


def _file(value, field, base):
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or '\0' in value:
        raise ValueError(f'cloud: {field} is the name of a file')
    return Path(value) if Path(value).is_absolute() else Path(base) / value


def _one_of(value, field, allowed, why=''):
    if value not in allowed or not isinstance(value, str):
        raise ValueError(f'cloud: {field} is one of {", ".join(allowed)}{why}')
    return value


def cloud_configuration(value, base):
    """The CloudConfiguration of the server's "cloud", or None without it
    (absent or null).  base: the configuration file's folder, for the names
    that are relative.  ValueError on anything else."""
    if value is None:
        return None
    required, default = ('endpoint', 'region', 'bucket'), CloudConfiguration
    _object(value, 'cloud needs endpoint, region and bucket', required,
            default.__dataclass_fields__)
    endpoint = _endpoint(value['endpoint'])
    region, bucket = value['region'], value['bucket']
    if not isinstance(region, str) or not _REGION.fullmatch(region):
        raise ValueError('cloud: region is a name such as eu-west-1')
    if not isinstance(bucket, str) or not _BUCKET.fullmatch(bucket) or '..' in bucket:
        raise ValueError('cloud: bucket is 3 to 63 of a-z 0-9 . -, a letter or a digit at both ends')
    prefix = value.get('prefix', default.prefix)
    if (not isinstance(prefix, str) or len(prefix) > MAX_PREFIX or not _PREFIX.fullmatch(prefix)
            or any(part in ('.', '..') for part in prefix.split('/'))):
        raise ValueError(f'cloud: prefix is empty or ends with / (at most {MAX_PREFIX} of '
                         "A-Z a-z 0-9 ! _ . * ' ( ) - and /, not first nor twice in a row)")
    addressing = _one_of(value.get('addressing', default.addressing), 'addressing', ADDRESSINGS)
    if addressing == 'virtual':
        host = urlsplit(endpoint).hostname
        if '.' in bucket and endpoint.startswith('https:'):
            raise ValueError('cloud: addressing "virtual" with a dot in the bucket: no certificate '
                             'matches its host name; use "path"')
        if ':' in host or re.fullmatch(r'[0-9.]+', host):
            raise ValueError('cloud: addressing "virtual" needs a host name in endpoint, not an '
                             'address')
    rate = value.get('mb_per_second', 0)
    if not _within(rate, 0, 10000):
        raise ValueError('cloud: mb_per_second is 0 (no limit) to 10000')
    transfers = value.get('transfers', default.transfers)
    if type(transfers) is not int or not 1 <= transfers <= MAX_TRANSFERS:
        raise ValueError(f'cloud: transfers is 1 to {MAX_TRANSFERS}')
    return CloudConfiguration(
        endpoint, region, bucket, prefix, addressing,
        _file(value.get('credentials_file'), 'credentials_file', base),
        _file(value.get('ca_file'), 'ca_file', base), _proxy(value.get('proxy')),
        _one_of(value.get('storage_class', default.storage_class), 'storage_class',
                STORAGE_CLASSES, ' (a mount cannot wait for an archive class)'),
        _one_of(value.get('checksum', default.checksum), 'checksum', CHECKSUMS),
        float(rate), transfers)


def _evict(value, owner):
    if value is None:
        return None
    fields = EvictPolicy.__dataclass_fields__
    _object(value, f'{owner}cloud evict takes {", ".join(fields)}, each optional', (), fields)
    got = {key: value.get(key, fields[key].default) for key in fields}
    if not _within(got['start_percent'], 1, 99) or not _within(got['stop_percent'], 0, 99):
        raise ValueError(f'{owner}cloud evict start_percent and stop_percent are used percents, '
                         'to 99')
    if got['stop_percent'] >= got['start_percent']:
        raise ValueError(f'{owner}cloud evict stop_percent is below start_percent')
    # 0.25: a drive may mount the volume of its last session again (146.7).
    if not _within(got['min_age_hours'], 0.25, 8760):
        raise ValueError(f'{owner}cloud evict min_age_hours is 0.25 to 8760')
    return EvictPolicy(**{key: float(number) for key, number in got.items()})


def library_cloud(value, server, owner):
    """The LibraryCloud of a library's "cloud", or None without it (absent
    or null).  server: the server's CloudConfiguration; without one the key
    is refused.  owner starts the text of the error ("Library LIB1: ")."""
    if value is None:
        return None
    default = LibraryCloud
    _object(value, f'{owner}cloud takes {", ".join(default.__dataclass_fields__)}, each optional',
            (), default.__dataclass_fields__)
    if server is None:
        raise ValueError(f'{owner}"cloud" needs the server\'s "cloud"')
    copy = value.get('copy', default.copy)
    if type(copy) is not bool:
        raise ValueError(f'{owner}cloud copy is true or false')
    after = value.get('copy_after_minutes', default.copy_after_minutes)
    if not _within(after, 0, 43200):
        raise ValueError(f'{owner}cloud copy_after_minutes is 0 to 43200')
    behind = value.get('behind_hours', default.behind_hours)
    if not _within(behind, 0, 8760) or behind * 60 <= after:
        raise ValueError(f'{owner}cloud behind_hours is at most 8760 and longer than '
                         'copy_after_minutes')
    return LibraryCloud(copy, float(after), float(behind), _evict(value.get('evict'), owner))


# -- the credentials -----------------------------------------------------------------

class CredentialsError(ValueError):
    """No usable credentials; its text names the field, never a value."""


@dataclass(frozen=True, repr=False)
class Credentials:
    access_key_id: str
    secret_access_key: str
    session_token: str = None
    proxy_user: str = None
    proxy_password: str = None

    def __repr__(self):
        return 'Credentials(...)'                       # never in a log or a traceback

    def secrets(self):
        """The values no text may hold."""
        return tuple(value for value in (self.secret_access_key, self.session_token,
                                         self.proxy_password, self.access_key_id,
                                         self.proxy_user) if value)


FIELDS = tuple(Credentials.__dataclass_fields__)
REQUIRED = FIELDS[:2]
ENVIRONMENT = {'access_key_id': 'AWS_ACCESS_KEY_ID',
               'secret_access_key': 'AWS_SECRET_ACCESS_KEY',
               'session_token': 'AWS_SESSION_TOKEN'}


def _credentials(found, names):
    """Credentials of the values found by field; names: what the error calls
    each field."""
    out = {}
    for field, name in names.items():
        value = found.get(field)
        if value is not None and not isinstance(value, str):
            raise CredentialsError(f'{name} is not a string')
        value = (value or '').strip()
        if not value:
            if field in REQUIRED:
                raise CredentialsError(f'{name} is missing')
            continue
        if len(value) > MAX_CREDENTIAL or not _printable(value):
            raise CredentialsError(f'{name} is not printable ASCII without blanks')
        out[field] = value
    if ('proxy_user' in out) != ('proxy_password' in out):
        raise CredentialsError('proxy_user and proxy_password go together')
    if ':' in out.get('proxy_user', ''):
        raise CredentialsError('proxy_user with a colon')
    return Credentials(**out)


def _pairs(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError
    return dict(pairs)


def read_credentials(path):
    """The Credentials of a credentials_file."""
    # Raised after the handlers: the errors of the decoders carry the text
    # of the file.
    found = reason = None
    try:
        with reading.open_read(path) as stream:
            data = stream.read(MAX_CREDENTIALS + 1)
        if len(data) <= MAX_CREDENTIALS:
            found = json.loads(data.decode('utf-8-sig'), object_pairs_hook=_pairs)
    except OSError as exc:
        reason = f'cannot be read: {exc.strerror or type(exc).__name__}'
    except (ValueError, RecursionError):
        pass
    if reason is None and (not isinstance(found, dict) or not set(found) <= set(FIELDS)):
        reason = f'is not a JSON object of {", ".join(FIELDS)}'
    if reason is not None:
        raise CredentialsError(f'credentials_file {reason}')
    return _credentials(found, {field: f'credentials_file: {field}' for field in FIELDS})


class CredentialSource:
    """Where the credentials come from: a file, read again when its time or
    its size changes, or the environment (path None), looked at each time.
    For any thread."""

    def __init__(self, path=None, environ=None):
        self.path = path
        self._environ = os.environ if environ is None else environ
        self._lock = threading.Lock()
        self._held = self._mark = None

    def current(self):
        """The Credentials of now, or CredentialsError."""
        if self.path is None:
            return _credentials({field: self._environ.get(name)
                                 for field, name in ENVIRONMENT.items()}, ENVIRONMENT)
        with self._lock:
            # The mark is of before the read: a file replaced meanwhile is
            # read again the next time.
            mark = self._stat()
            if self._held is None or mark != self._mark:
                self._held = None
                self._held, self._mark = read_credentials(self.path), mark
            return self._held

    def reread(self):
        """current(), the file read whatever its time says: a store refused
        the ones held."""
        with self._lock:
            self._held = None
        return self.current()

    def _stat(self):
        try:
            found = os.stat(self.path)
        except OSError:
            return None                                 # the read says why
        return found.st_mtime_ns, found.st_size
