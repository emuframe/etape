#!/usr/bin/env python3
"""Is the ETAPE tape server alive, or ready?  A probe for a container or a service.

    python tools/etape_health.py            # GET /api/v1/health: alive
    python tools/etape_health.py --ready    # GET /api/v1/ready: serving tapes now

/api/v1/health says the process answers (liveness: restart it when it
does not).  /api/v1/ready says it can serve tapes now: its ETP2 listener
accepts, its first library is open and, with HA, its node holds the epoch
(an HA standby is alive but not ready: send z/OS and traffic only to the
ready one).  Neither needs a token.

Where the management API is: --url, else the environment variable
ETAPE_API_URL, else the command line of the server running on this
machine (Linux: a Python process running per_drive_server.py that this
user, or root, owns; its --api-port, --api-host and, with --api-tls-cert,
https), else http://127.0.0.1:3495.  A process of another user is never
taken: anyone can start a program of that name.  Over https to a
loopback address, or to the address the local server's own command line
names, the certificate is not verified (a self-signed one is usual there
and the connection stays in this machine; nothing secret is sent); to any
other address it is, against the system's CAs or --cafile.  No proxy is
used.

A server found running without the management API (no --api-port) has
nothing to ask: alive while its process runs (exit 0), never "ready".

Plain standard library.  Exit status: 0 healthy (or ready), 1 not, 2 usage.
"""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import ssl
import sys
import urllib.error
import urllib.request
from urllib.parse import urlsplit

DEFAULT_URL = 'http://127.0.0.1:3495'
SERVER_SCRIPT = 'per_drive_server.py'
LOOPBACK_NAMES = {'localhost'}
PYTHON = re.compile(r'python[0-9.]*t?(?:\.exe)?', re.I)
PYTHON_VALUE_OPTIONS = {'-X', '-W'}            # an interpreter option with a value after it


def option(args, name):
    """The value of `name` in a command line ('--x V' or '--x=V'), or None."""
    for index, token in enumerate(args):
        if token == name and index + 1 < len(args):
            return args[index + 1]
        if token.startswith(name + '='):
            return token.split('=', 1)[1]
    return None


def server_arguments(args):
    """The arguments after per_drive_server.py when `args` is a Python
    interpreter running it (python [options] .../per_drive_server.py ...),
    else None: an editor or a pager that names the file is not a server."""
    if len(args) < 2 or not PYTHON.fullmatch(Path(args[0]).name):
        return None
    after_value = False
    for index in range(1, len(args)):
        token = args[index]
        if after_value:
            after_value = False
            continue
        if Path(token).name == SERVER_SCRIPT:
            return args[index + 1:]
        if not token.startswith('-'):
            return None                     # another script or a command
        after_value = token in PYTHON_VALUE_OPTIONS
    return None


def current_uid():
    """This user's id (POSIX), or None where there is none (Windows)."""
    return os.getuid() if hasattr(os, 'getuid') else None


def server_process(proc=Path('/proc'), uid=None):
    """(arguments after per_drive_server.py, its working folder or None) of
    the server running on this machine (Linux /proc; the lowest process
    id), or None.  REV7 P3-3: only a process this user (uid, by default
    the caller's) or root owns: a process of another user is never taken.
    Where there is no user id (Windows), no process is taken."""
    uid = current_uid() if uid is None else uid
    if uid is None:
        return None
    try:
        entries = sorted((p for p in proc.iterdir() if p.name.isdigit()), key=lambda p: int(p.name))
    except OSError:
        return None
    for entry in entries:
        try:
            if entry.stat().st_uid not in (uid, 0):
                continue
            raw = (entry / 'cmdline').read_bytes()
        except OSError:
            continue
        args = server_arguments([part.decode('utf-8', 'replace')
                                 for part in raw.split(b'\0') if part])
        if args is not None:
            try:
                cwd = Path(os.readlink(entry / 'cwd'))
            except (OSError, ValueError):
                cwd = None
            return args, cwd
    return None


def server_command_line(proc=Path('/proc'), uid=None):
    """The arguments after per_drive_server.py of the server running on
    this machine (server_process), or None."""
    found = server_process(proc, uid)
    return found[0] if found is not None else None


def url_from(args):
    """The management API's URL from a server's command line, or None when
    it has none (no --api-port, or 0: a port not known)."""
    port = option(args, '--api-port')
    if port is None or not port.isdigit() or int(port) == 0:
        return None
    host = option(args, '--api-host') or '127.0.0.1'
    if host in ('0.0.0.0', '::', ''):
        host = '127.0.0.1'
    if ':' in host:
        host = f'[{host}]'
    scheme = 'https' if option(args, '--api-tls-cert') else 'http'
    return f'{scheme}://{host}:{int(port)}'


def find_url(given=None, environ=None, proc=Path('/proc'), uid=None):
    """(url, local, server_args): the URL to ask; local is True when it
    names the local server's own address (its certificate then is not
    verified); server_args the local server's command line or None."""
    environ = os.environ if environ is None else environ
    server_args = server_command_line(proc, uid)
    if given:
        return given, False, server_args
    if environ.get('ETAPE_API_URL'):
        return environ['ETAPE_API_URL'], False, server_args
    if server_args is not None:
        url = url_from(server_args)
        if url is not None:
            return url, True, server_args
    return DEFAULT_URL, False, server_args


def loopback(host):
    if not host:
        return False
    if host.lower() in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def key_refused(url):
    """D273: why the key of the API is not sent to `url`, or None.  Who sees it
    pass has all that it opens, and http shows it to every machine on the way."""
    parts = urlsplit(url)
    if parts.scheme == 'https' or parts.scheme == 'http' and loopback(parts.hostname):
        return None
    return (f'{url}: the key of the API is sent by https, or by http to this same machine (a '
            'loopback address), and never else')


class NoRedirection(urllib.request.HTTPRedirectHandler):
    """The API redirects nobody, and the key would go to where it was told."""

    def redirect_request(self, *args):
        return None


def add_tls_options(parser):
    """D218: how a tool that sends a token looks at the API's certificate."""
    parser.add_argument('--cafile', help='CA certificates (PEM) to verify an https API')
    parser.add_argument('--insecure-loopback', action='store_true',
                        help='over https to a loopback address only, do not verify the '
                             'certificate (a self-signed one); never elsewhere')


def verified(url, insecure_loopback):
    """(whether the certificate of `url` is verified, what to say of it or
    None) of a tool with add_tls_options."""
    host = urlsplit(url).hostname
    if insecure_loopback and not loopback(host):
        return True, (f'--insecure-loopback not used: {host} is not a loopback address '
                      '(its certificate is verified)')
    return not insecure_loopback, None


def opener(url, local=False, cafile=None, verify=None):
    """A urllib opener for `url`: no proxy; https verified unless loopback
    or local (see the module's text).  verify True or False decides alone
    (the tools that may send a token)."""
    handlers = [urllib.request.ProxyHandler({})]
    if verify is not None:
        handlers.append(NoRedirection())
    if urlsplit(url).scheme == 'https':
        if verify is None:
            verify = not (local or loopback(urlsplit(url).hostname))
        if not verify:
            context = ssl.create_default_context()
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        else:
            context = ssl.create_default_context(cafile=cafile)
        handlers.append(urllib.request.HTTPSHandler(context=context))
    return urllib.request.build_opener(*handlers)


def fetch(url, path, timeout=5.0, local=False, cafile=None, token=None, verify=None):
    """(HTTP status, body) of GET url+path; OSError when it cannot be asked
    (no answer, TLS)."""
    request = urllib.request.Request(url.rstrip('/') + path)
    if token:
        request.add_header('Authorization', f'Bearer {token}')
    try:
        with opener(url, local, cafile, verify).open(request, timeout=timeout) as answer:
            return answer.status, answer.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except urllib.error.URLError as exc:
        raise OSError(str(exc.reason)) from exc


def get(*args, **kwargs):
    """fetch(), of an answer in JSON; OSError too for one that is not."""
    status, raw = fetch(*args, **kwargs)
    try:
        return status, json.loads(raw or b'{}')
    except ValueError as exc:
        raise OSError(f'the answer ({status}) is not JSON') from exc


def main(argv=None, out=sys.stdout, proc=Path('/proc'), environ=None, uid=None):
    parser = argparse.ArgumentParser(prog='etape_health.py',
                                     description=__doc__.split('\n\n')[0])
    parser.add_argument('--ready', action='store_true',
                        help='ask /api/v1/ready (serving tapes now) instead of /api/v1/health')
    parser.add_argument('--url', help=f'the management API (default: see above; {DEFAULT_URL})')
    parser.add_argument('--timeout', type=float, default=5.0,
                        help='seconds to wait for the answer (default 5)')
    parser.add_argument('--cafile', help='CA certificates (PEM) to verify a remote https API')
    args = parser.parse_args(argv)
    if not 0 < args.timeout <= 300:
        parser.error('--timeout is 0 to 300 seconds')
    what = 'READY' if args.ready else 'HEALTH'
    url, local, server_args = find_url(args.url, environ, proc, uid)
    if (not args.url and server_args is not None and url_from(server_args) is None
            and not (environ if environ is not None else os.environ).get('ETAPE_API_URL')):
        if args.ready:
            print(f'ETAPE {what}: UNKNOWN (the server runs without the management API)', file=out)
            return 1
        print(f'ETAPE {what}: OK (the server process runs; it has no management API)', file=out)
        return 0
    path = '/api/v1/ready' if args.ready else '/api/v1/health'
    try:
        status, body = get(url, path, args.timeout, local, args.cafile)
    except OSError as exc:
        print(f'ETAPE {what}: NO ANSWER from {url}{path}: {exc}', file=out)
        return 1
    expected = 'ready' if args.ready else 'ok'
    if status == 200 and isinstance(body, dict) and body.get('status') == expected:
        print(f'ETAPE {what}: OK ({url}{path} {status})', file=out)
        return 0
    reasons = body.get('reasons') or body.get('error') if isinstance(body, dict) else None
    detail = '; '.join(reasons) if isinstance(reasons, list) else (reasons or body)
    print(f'ETAPE {what}: NOT {"READY" if args.ready else "OK"} ({status}): {detail}', file=out)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
