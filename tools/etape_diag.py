#!/usr/bin/env python3
"""A diagnostic bundle of the ETAPE tape server: one zip to send to support.

    python tools/etape_diag.py --config /srv/etape/etape.json
    python tools/etape_diag.py --config etape.json --log /var/log/etape/etape-server.log
    python tools/etape_diag.py --config etape.json --output /tmp/case-1234.zip

What goes in (MANIFEST.txt in the zip lists each file and what was left
out, and why):

  version.txt        the product's version (VERSION).
  system.json        Python, the operating system and platform, the time;
                     the ETAPE_* environment variables (secret ones only
                     as "<redacted>"); the local server's command line
                     when it is found (Linux), secrets redacted.
  config.json        the server's configuration file, redacted: every key
                     that looks like a secret (token, password, secret,
                     credential, key) is "<redacted>" unless its value is a
                     path to a file (a TLS key's path stays: never its
                     contents), and so is a user in a URL (user:password@);
                     the web address of an alert keeps only its machine and
                     port; a fence_command keeps only its program.
  api/*.json         GET /api/v1/health and /api/v1/ready (no token) and,
                     with a token, /status, /libraries, /devices, /retained,
                     /cloud, /alerts and /ha; or why not (the server down: the
                     rest of the bundle is made all the same).
  api/metrics.txt    with a token, GET /api/v1/metrics: every number the
                     server has at that moment.
  disk.json          per library: the free space of its folder, and the
                     count and bytes of its tape images (no names); nothing
                     is read in a folder that does not answer, and that is
                     said.
  logs/*.tail.txt    the last --lines lines (2000) of each server log file
                     with its rotated FILE.1, FILE.2... when it is short:
                     every --log, and the live log, found as the server
                     takes it: the --log-file of the local server's
                     command line, else that of the systemd unit
                     (/etc/systemd/system/etape-server.service, as
                     tools/etape_setup.py writes it), else the
                     configuration's "logging" file, else the systemd
                     layout's /var/log/etape/etape-server.log.  A
                     configuration file that a command line overrides is
                     not taken (it is not the live log), and said.
  journals/*.txt     the last --journal-lines lines (500) of the admin
                     journal and of the audit journal (etape-state/admin
                     and etape-state/audit of the primary library).
  state/*.txt        each library's etape-state folder: names, sizes and
                     times of its files, never their contents.

Never in it: tape images (*.aws), the users database (etape-users.db*),
the API token (.etape-api-token, ETAPE_API_TOKEN, --token-file) or any
token file, the cloud's credentials file, TLS private keys and
certificates; no file content but the log and journal tails, whose lines
are scrubbed of anything that looks like a bearer token, password or
secret.

The token for the API: --token-file, else the environment variable
ETAPE_API_TOKEN, else the primary library's etape-state/.etape-api-token
when readable; with users (design 76) a service key in a file.  It is
used for those reads and never written.  The URL: as
tools/etape_health.py finds it (--url, ETAPE_API_URL, the command line of
a local server this user or root runs, http://127.0.0.1:3495).  The
configuration: --config or ETAPE_CONFIG.

The token is sent only where nobody else can read it: over https with
the certificate verified (the system's CAs, or --cafile), or to this
machine's loopback address.  Over https to the loopback with a
self-signed certificate, --insecure-loopback skips the check (the
connection stays in this machine); never to another address.  Over plain
http to another machine the token is not sent (the reads are skipped and
said).  The open reads (health, ready) follow the same rules.

Plain standard library.  Exit status: 0 bundle written, 1 not, 2 usage.
"""
import argparse
import datetime
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import sys
import threading
import time
from urllib.parse import urlsplit
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import etape_health  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = 'etape-state'
TOKEN_FILE = '.etape-api-token'
REDACTED = '<redacted>'
DEFAULT_LINES = 2000
DEFAULT_JOURNAL_LINES = 500
MAX_LISTED = 100000
FOLDER_WAIT = 10.0              # seconds for the folder of a library to answer
API_OPEN = ('health', 'ready')
API_TOKEN = ('status', 'libraries', 'devices', 'retained', 'cloud', 'alerts', 'ha')
API_TEXT = 'metrics'
# The systemd layout of tools/etape_setup.py and deploy/systemd: the unit
# gives the server --log-file in LogsDirectory=etape.
SYSTEMD_UNIT = Path('/etc/systemd/system/etape-server.service')
SYSTEMD_LOG = Path('/var/log/etape/etape-server.log')
# A key that looks like a secret; one that names a file (its path) stays.
SECRET_KEY = re.compile(r'token|passw|secret|credential|private|(?:api|access)[_-]?key'
                        r'|(?:^|[_-])key$|^key', re.I)
PATH_KEY = re.compile(r'(?:^|[_-])(?:file|path|dir|directory|cert|certificate)$', re.I)
KEY_FILE = re.compile(r'\.(?:pem|key|crt|cer|der|p12|pfx)$', re.I)
# The user and the password of a URL.  The server refuses them in the
# cloud's endpoint and proxy, with "://" or without, but they are still in
# the file it refused.
ADDRESSES = ('endpoint', 'proxy')
# The address of a chat or of a page has its secret in the path.
WEB_ADDRESS = re.compile(r'^(\w+://)(?:[^/?#]*@)?([^/?#@]*)(.*)$', re.S)
URL_USER = re.compile(r'(://)[^\s"\'<>]*@')
# Scrubbed from every log and journal line.
SCRUB = (
    (URL_USER, r'\1' + REDACTED + '@'),
    (re.compile(r'(?i)(bearer\s+)[^\s"\',;]+'), r'\1' + REDACTED),
    (re.compile(r'(?i)("?(?:password|passwd|secret|token|(?:api|access)[_-]?key(?:[_-]id)?)"?'
                r'\s*[:=]\s*)("[^"]*"|[^\s,}]+)'), r'\1"' + REDACTED + '"'),
)

LEFT_OUT = [
    'Tape images (*.aws): the data written by z/OS; never read.',
    'The users database (etape-users.db, -wal, -shm): password hashes, sessions and keys; '
    'only its name and size in the listings.',
    'The API token (.etape-api-token, ETAPE_API_TOKEN, --token-file) and any token file: '
    'a credential; used for the API reads, never written.',
    'The cloud\'s credentials ("credentials_file", AWS_*): never read; the file\'s path stays in '
    'the configuration.',
    'TLS private keys and certificates: never read; their paths stay in the configuration and '
    'the command line.',
    'Every other file of the libraries and of etape-state: names, sizes and times only.',
]


def forbidden(path):
    """A file whose contents never go in the bundle."""
    name = Path(path).name.lower()
    return (name.endswith('.aws') or name.startswith('etape-users.db') or 'token' in name
            or KEY_FILE.search(name) is not None)


def redact(value, key=''):
    """The configuration (or an API answer) with its secrets redacted."""
    if isinstance(value, dict):
        # The key of an alert is its name and what it is of: no secret.
        return {k: v if k == 'key' and 'alert' in value else redact(v, str(k))
                for k, v in value.items()}
    if isinstance(value, list):
        if key == 'fence_command':
            return value[:1] + [REDACTED] * (len(value) - 1)
        return [redact(item, key) for item in value]
    if key and SECRET_KEY.search(key) and value is not None:
        if isinstance(value, str) and (PATH_KEY.search(key) or KEY_FILE.search(value)) \
                and 'BEGIN' not in value:
            return value
        return REDACTED
    if not isinstance(value, str):
        return value
    if key == 'url':
        found = WEB_ADDRESS.match(value)
        return REDACTED if found is None else (
            found[1] + found[2] + (f'/{REDACTED}' if found[3] not in ('', '/') else found[3]))
    if key in ADDRESSES and '@' in value:
        return REDACTED + value[value.rindex('@'):]
    return URL_USER.sub(r'\1' + REDACTED + '@', value)


def redact_args(args):
    """A server command line: the value of an option that looks secret is
    redacted unless it is a path to a key or certificate file."""
    out = []
    hide = False
    for token in args:
        if hide:
            out.append(token if KEY_FILE.search(token) else REDACTED)
            hide = False
            continue
        name, sep, value = token.partition('=')
        secret = name.startswith('--') and SECRET_KEY.search(name.lstrip('-')) is not None \
            and not PATH_KEY.search(name.lstrip('-'))
        if secret and sep:
            out.append(name + '=' + (value if KEY_FILE.search(value) else REDACTED))
        else:
            out.append(token)
            hide = secret and not sep
    return out


def scrub(line):
    for pattern, replacement in SCRUB:
        line = pattern.sub(replacement, line)
    return line


def tail_lines(path, count, block=65536):
    """The last `count` lines of a file (text, undecodable bytes replaced)."""
    with open(path, 'rb') as handle:
        handle.seek(0, os.SEEK_END)
        end = handle.tell()
        data = b''
        while end > 0 and data.count(b'\n') <= count:
            start = max(0, end - block)
            handle.seek(start)
            data = handle.read(end - start) + data
            end = start
    lines = data.decode('utf-8', 'replace').splitlines()
    return lines[-count:] if count else []


def tail_files(paths, count):
    """The last `count` lines of a series of files, newest first in
    `paths` (a log and its rotated ones); (lines, the files read)."""
    lines, used = [], []
    for path in paths:
        if len(lines) >= count:
            break
        if not Path(path).is_file():
            continue
        got = tail_lines(path, count - len(lines))
        lines = got + lines
        used.append(str(path))
    return lines, used


def rotated(path):
    """A log file and its rotated ones (FILE.1 newest, FILE.2...)."""
    path = Path(path)
    series = [path]
    for k in range(1, 101):
        older = path.with_name(f'{path.name}.{k}')
        if not older.exists():
            break
        series.append(older)
    return series


def journal_files(folder, pattern):
    """A journal's files in `folder`, newest first (the name's month, then
    its .k, as the server names them)."""
    found = []
    try:
        for entry in Path(folder).iterdir():
            match = pattern.fullmatch(entry.name)
            if match and entry.is_file():
                found.append((match.group(1), int(match.group(2) or 0), entry))
    except OSError:
        return []
    return [entry for _, _, entry in sorted(found, reverse=True)]


ADMIN_NAME = re.compile(r'etape-admin-(\d{6})(?:\.(\d+))?\.jsonl')
AUDIT_NAME = re.compile(r'etape-audit-(\d{6})(?:\.(\d+))?\.jsonl')


def read_configuration(path):
    """(the file's JSON, [(name, folder)] of its libraries, log file or
    None); the folders as the server resolves them (relative to the
    file's folder)."""
    data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    base = Path(path).resolve().parent
    if not isinstance(data, dict):
        raise ValueError('the configuration is not a JSON object')
    if data.get('schema_version') != 2:
        # 26-11: schema 1 (one library, DEFAULT) is no longer read; the
        # server refuses it too.
        raise ValueError('the configuration is not schema 2')
    entries = data.get('libraries')
    libraries = []
    for entry in entries or ():
        if isinstance(entry, dict) and isinstance(entry.get('tape_directory'), str):
            folder = Path(entry['tape_directory'])
            libraries.append((str(entry.get('name', '?')),
                              folder if folder.is_absolute() else base / folder))
    log = None
    section = data.get('logging')
    if isinstance(section, dict) and isinstance(section.get('file'), str) and section['file']:
        log = Path(section['file'])
        log = log if log.is_absolute() else base / log
    return data, libraries, log


def unit_arguments(unit=SYSTEMD_UNIT):
    """The server's arguments in a systemd unit's ExecStart (its
    continuation lines joined), or None."""
    try:
        text = Path(unit).read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        return None
    for line in re.sub(r'\\\r?\n', ' ', text).splitlines():
        line = line.strip()
        if line.startswith('ExecStart='):
            try:
                return etape_health.server_arguments(shlex.split(line[len('ExecStart='):]))
            except ValueError:
                return None
    return None


def live_log(server, unit_args, log_from_config, systemd_log=SYSTEMD_LOG):
    """(the server's live log or None, where it comes from), as the server
    takes it: the --log-file of its command line wins over the
    configuration's "logging" file.  server: (args, working folder) of the
    local server's process, or None; unit_args: the systemd unit's."""
    if server is not None:
        args, cwd = server
        value = etape_health.option(args, '--log-file')
        if value:
            path = Path(value)
            if not path.is_absolute() and cwd is not None:
                path = cwd / path
            return path, 'the local server\'s command line'
        # The running server has no --log-file: its configuration's is live.
    elif unit_args is not None:
        value = etape_health.option(unit_args, '--log-file')
        if value and Path(value).is_absolute():
            return Path(value), f'the systemd unit ({SYSTEMD_UNIT})'
    if log_from_config is not None:
        return log_from_config, 'the configuration\'s "logging" file'
    if server is None and Path(systemd_log).exists():
        return Path(systemd_log), 'the systemd layout (LogsDirectory)'
    return None, None


def listing(folder):
    """Names, sizes and times of the files under `folder`; never contents."""
    rows, count = [], 0
    for directory, folders, files in os.walk(folder):
        folders.sort()
        for name in sorted(files):
            count += 1
            if count > MAX_LISTED:
                continue
            path = Path(directory) / name
            try:
                info = path.stat()
            except OSError:
                rows.append(f'{path.relative_to(folder).as_posix()}\t?\t?')
                continue
            stamp = datetime.datetime.fromtimestamp(info.st_mtime, datetime.timezone.utc)
            rows.append(f'{path.relative_to(folder).as_posix()}\t{info.st_size}\t'
                        f'{stamp.strftime("%Y-%m-%dT%H:%M:%SZ")}')
    if count > MAX_LISTED:
        rows.append(f'... and {count - MAX_LISTED} more files')
    return rows


def silent(folders):
    """Those that have not answered in FOLDER_WAIT seconds, all asked for at
    once: whoever goes into the folder of a file server that is off may stay
    in it for as long as that is."""
    def ask(folder):
        try:
            shutil.disk_usage(folder)
        except (OSError, ValueError):
            pass                        # an answer too: it is said where it is used
    threads = [(folder, threading.Thread(target=ask, args=(folder,), daemon=True))
               for folder in folders]
    end = time.monotonic() + FOLDER_WAIT
    for _, thread in threads:
        thread.start()
    for _, thread in threads:
        thread.join(max(0.0, end - time.monotonic()))
    return [folder for folder, thread in threads if thread.is_alive()]


def disk(folder):
    """The free space of a library's folder and its tape images (count and
    bytes, no names)."""
    answer = {'folder': str(folder)}
    try:
        usage = shutil.disk_usage(folder)
        answer.update(total_bytes=usage.total, used_bytes=usage.used, free_bytes=usage.free,
                      free_percent=round(100.0 * usage.free / usage.total, 1) if usage.total else None)
    except OSError as exc:
        answer['error'] = f'{type(exc).__name__}: {exc}'
        return answer
    images = size = 0
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.name.lower().endswith('.aws') and entry.is_file():
                    images += 1
                    size += entry.stat().st_size
    except OSError as exc:
        answer['images_error'] = f'{type(exc).__name__}: {exc}'
    answer.update(images=images, images_bytes=size)
    return answer


def read_token(args, libraries, environ, away=()):
    """(token or None, where it came from); never the token in a note."""
    if args.token_file:
        try:
            token = Path(args.token_file).read_text(encoding='ascii').strip()
        except (OSError, UnicodeDecodeError) as exc:
            return None, f'--token-file not readable ({type(exc).__name__})'
        return (token or None), '--token-file'
    if environ.get('ETAPE_API_TOKEN'):
        return environ['ETAPE_API_TOKEN'].strip(), 'ETAPE_API_TOKEN'
    if libraries and libraries[0][1] in away:
        return None, 'none (the primary library\'s folder does not answer)'
    if libraries:
        path = libraries[0][1] / STATE_DIR / TOKEN_FILE
        try:
            token = path.read_text(encoding='ascii').strip()
        except (OSError, UnicodeDecodeError):
            return None, 'none (the primary library\'s token file not readable)'
        return (token or None), 'the primary library\'s token file'
    return None, 'none'


def system_info(server_args, environ):
    now = time.time()
    return {
        'time_utc': datetime.datetime.fromtimestamp(now, datetime.timezone.utc)
        .strftime('%Y-%m-%dT%H:%M:%SZ'),
        'time_zone': time.strftime('%Z'),
        'python': sys.version,
        'python_implementation': platform.python_implementation(),
        'platform': platform.platform(),
        'system': platform.system(),
        'release': platform.release(),
        'machine': platform.machine(),
        'cpus': os.cpu_count(),
        'filesystem_encoding': sys.getfilesystemencoding(),
        'environment': {name: (REDACTED if SECRET_KEY.search(name[len('ETAPE_'):]) else value)
                        for name, value in sorted(environ.items())
                        if name.upper().startswith('ETAPE_')},
        'server_command_line': (redact_args(server_args) if server_args is not None
                                else 'not found (looked for on Linux only)'),
    }


def parse(argv, environ):
    parser = argparse.ArgumentParser(prog='etape_diag.py', description=__doc__.split('\n\n')[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--config', default=environ.get('ETAPE_CONFIG'),
                        help='the server\'s configuration file (default: ETAPE_CONFIG)')
    parser.add_argument('--url', help='the management API (default: as etape_health.py finds it)')
    parser.add_argument('--token-file', help='a file with the API token or a service key')
    etape_health.add_tls_options(parser)
    parser.add_argument('--log', action='append', default=[], metavar='FILE',
                        help='a server log file (again for more); the configuration\'s "logging" '
                             'file is added by itself')
    parser.add_argument('--lines', type=int, default=DEFAULT_LINES,
                        help=f'lines of each log (default {DEFAULT_LINES})')
    parser.add_argument('--journal-lines', type=int, default=DEFAULT_JOURNAL_LINES,
                        help=f'lines of each journal (default {DEFAULT_JOURNAL_LINES})')
    parser.add_argument('--timeout', type=float, default=10.0,
                        help='seconds for each API answer (default 10)')
    parser.add_argument('--output', help='the zip (default: etape-diag-<UTC time>.zip here)')
    args = parser.parse_args(argv)
    if not 0 <= args.lines <= 1000000 or not 0 <= args.journal_lines <= 1000000:
        parser.error('--lines and --journal-lines are 0 to 1000000')
    if not 0 < args.timeout <= 300:
        parser.error('--timeout is 0 to 300 seconds')
    return args


def main(argv=None, out=sys.stdout, environ=None, proc=Path('/proc'), uid=None,
         unit=SYSTEMD_UNIT, systemd_log=SYSTEMD_LOG):
    environ = dict(os.environ if environ is None else environ)
    args = parse(argv, environ)
    stamp = time.strftime('%Y%m%d-%H%M%S', time.gmtime())
    output = Path(args.output or f'etape-diag-{stamp}.zip')
    if output.exists():
        print(f'etape_diag: {output} exists: name another --output', file=sys.stderr)
        return 1
    members = {}                    # name in the zip -> (text, what it is)
    notes = []

    def put(name, content, what):
        if not isinstance(content, str):
            content = json.dumps(content, indent=2, sort_keys=False, default=str) + '\n'
        members[name] = (content, what)

    version = ROOT / 'VERSION'
    try:
        put('version.txt', version.read_text(encoding='utf-8').strip() + '\n',
            'the product version (VERSION)')
    except OSError:
        notes.append(f'VERSION not found beside the tools ({version})')
    server = etape_health.server_process(proc, uid)
    url, _, server_args = etape_health.find_url(args.url, environ, proc, uid)
    put('system.json', system_info(server_args, environ),
        'Python, operating system, platform, time, ETAPE_* variables, the server\'s command line')
    libraries, log_from_config = [], None
    if args.config:
        try:
            data, libraries, log_from_config = read_configuration(args.config)
            put('config.json', redact(data), f'the configuration ({Path(args.config).name}), '
                'secrets redacted')
        except (OSError, ValueError) as exc:
            notes.append(f'configuration {args.config} not read: {type(exc).__name__}: {exc}')
    else:
        notes.append('no configuration given (--config or ETAPE_CONFIG): no libraries, '
                     'journals nor state listings')
    # The API: open routes, then with a token the reads.  REV7 P3-3: the
    # token only over https verified, or to this machine's loopback
    # (--insecure-loopback: https there without the check).
    away = silent([folder for _, folder in libraries])
    notes += [f'{name}: its folder {folder} has not answered in {FOLDER_WAIT:.0f} s: nothing of it '
              'is here' for name, folder in libraries if folder in away]
    token, token_from = read_token(args, libraries, environ, away)
    parts = urlsplit(url)
    on_loopback = etape_health.loopback(parts.hostname)
    verify, note = etape_health.verified(url, args.insecure_loopback)
    if note:
        notes.append(note)
    skipped = 'no API token'
    if token and parts.scheme != 'https' and not on_loopback:
        token, skipped = None, 'the token is never sent over http to another machine (use https)'
        notes.append(f'API token not sent: {url} is http to another machine')
    notes.append(f'API at {url}; token: {token_from} (never written); certificate '
                 f'{"verified" if verify else "not verified (--insecure-loopback)"}')
    for name in API_OPEN + API_TOKEN:
        if name in API_TOKEN and not token:
            put(f'api/{name}.json', {'skipped': skipped}, f'GET /api/v1/{name}: skipped')
            continue
        try:
            status, body = etape_health.get(url, f'/api/v1/{name}', args.timeout, False,
                                            args.cafile, token if name in API_TOKEN else None,
                                            verify=verify)
            put(f'api/{name}.json', {'url': f'{url}/api/v1/{name}', 'http_status': status,
                                     'body': redact(body)}, f'GET /api/v1/{name}')
        except OSError as exc:
            put(f'api/{name}.json', {'url': f'{url}/api/v1/{name}', 'error': str(exc)},
                f'GET /api/v1/{name}: no answer')
    if token:
        try:
            status, page = etape_health.fetch(url, f'/api/v1/{API_TEXT}', args.timeout, False,
                                              args.cafile, token, verify=verify)
            put(f'api/{API_TEXT}.txt', page.decode('utf-8', 'replace'),
                f'GET /api/v1/{API_TEXT} (HTTP {status})')
        except OSError as exc:
            put(f'api/{API_TEXT}.txt', f'{exc}\n', f'GET /api/v1/{API_TEXT}: no answer')
    # Disk and state listings, per library.
    if libraries:
        put('disk.json', {name: {'folder': str(folder), 'error': 'it does not answer'}
                          if folder in away else disk(folder) for name, folder in libraries},
            'free space and tape image totals of each library\'s folder')
    for name, folder in libraries:
        if folder in away:
            continue
        state = folder / STATE_DIR
        if state.is_dir():
            put(f'state/{name}.txt', '\n'.join(listing(state)) + '\n',
                f'the files of {name}\'s etape-state: names, sizes, times (no contents)')
        else:
            notes.append(f'{name}: no {STATE_DIR} folder at {state}')
    # Logs: the live one, as the server takes it (REV7 P3-4), and each --log.
    live, live_from = live_log(server, unit_arguments(unit) if server is None else None,
                               log_from_config, systemd_log)
    if live is not None:
        notes.append(f'the live log: {live} ({live_from})')
    if (log_from_config is not None and live is not None
            and os.path.normcase(str(live)) != os.path.normcase(str(log_from_config))):
        notes.append(f'the configuration\'s "logging" file {log_from_config} not taken: '
                     f'{live_from} gives the server another --log-file (it wins)')
    logs = [rotated(live)] if live is not None else []
    logs += [[Path(path)] for path in args.log]
    seen = set()
    for series in logs:
        head = series[0]
        key = os.path.normcase(str(head.resolve())) if head.exists() else str(head)
        if key in seen:
            continue
        seen.add(key)
        if forbidden(head):
            notes.append(f'log {head} not taken: its name is one of a file never included')
            continue
        try:
            lines, used = tail_files([p for p in series if not forbidden(p)], args.lines)
        except OSError as exc:
            notes.append(f'log {head} not read: {type(exc).__name__}: {exc}')
            continue
        if not used:
            notes.append(f'log {head} not found')
            continue
        put(f'logs/{head.name}.tail.txt', '\n'.join(scrub(line) for line in lines) + '\n',
            f'the last {len(lines)} lines of {", ".join(used)}')
    if not logs:
        notes.append('no log file given (--log, or "logging": {"file"} in the configuration): the '
                     'server logs to its standard error (the service\'s journal or console file)')
    # Journals, of the primary library.
    if libraries and libraries[0][1] not in away:
        primary = libraries[0][1] / STATE_DIR
        for kind, folder, pattern in (('admin', primary / 'admin', ADMIN_NAME),
                                      ('audit', primary / 'audit', AUDIT_NAME)):
            files = journal_files(folder, pattern)
            if not files:
                notes.append(f'{kind} journal: none in {folder}')
                continue
            try:
                lines, used = tail_files(files, args.journal_lines)
            except OSError as exc:
                notes.append(f'{kind} journal not read: {type(exc).__name__}: {exc}')
                continue
            put(f'journals/{kind}.tail.txt', '\n'.join(scrub(line) for line in lines) + '\n',
                f'the last {len(lines)} lines of the {kind} journal ({", ".join(Path(u).name for u in used)})')
    manifest = ['ETAPE diagnostic bundle', f'made {stamp} UTC by tools/etape_diag.py', '',
                'In this zip:']
    manifest += [f'  {name}: {what}' for name, (_, what) in sorted(members.items())]
    manifest += ['', 'Left out, always:'] + [f'  {line}' for line in LEFT_OUT]
    if notes:
        manifest += ['', 'Notes of this run:'] + [f'  {note}' for note in notes]
    try:
        with zipfile.ZipFile(output, 'x', zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr('MANIFEST.txt', '\n'.join(manifest) + '\n')
            for name, (content, _) in sorted(members.items()):
                bundle.writestr(name, content)
    except OSError as exc:
        print(f'etape_diag: {output} not written: {exc}', file=sys.stderr)
        return 1
    print(f'ETAPE DIAG: {output} ({len(members) + 1} files; see MANIFEST.txt)', file=out)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
