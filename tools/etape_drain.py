#!/usr/bin/env python3
"""Restarts, or stops, the ETAPE tape server without failing a job.

    python tools/etape_drain.py status                   # would a restart fit?
    python tools/etape_drain.py restart                  # and wait until it is back
    python tools/etape_drain.py restart --deadline 3600 --hold 5 --operator ANA
    python tools/etape_drain.py stop                     # it stays stopped
    python tools/etape_drain.py cancel

The server waits until no volume is mounted in any library and then ends in
order; who supervises it (the systemd unit, the Windows task, Docker) starts it
again after a "restart" and leaves it stopped after a "stop".  No job sees a
restart: a mount that z/OS asks for meanwhile waits, some 30 seconds.  Not during
an EXPROC of DFSMSrmm: what it returns to scratch while the server is away is
not told to it, until SCRDELTA.
This asks the server's management API for it (--api-port) and tells how it
goes: which volumes, units and jobs it waits for, and how long it was away.

  --deadline S   for how long it waits for that moment (600; at most 86400).
                 Then NOTHING is forced: the server goes on, and this says
                 what is still mounted.  Ask again when those jobs end.
  --hold S       0 to 10: in each try the new mounts wait up to that long for
                 the last volumes to be unloaded.  On a server that always has
                 a job between two tapes, 5 or 10 finds the moment.
  --anyway       a restart that the server refuses because nobody is known to
                 start it again, because it takes longer than a mount waits, or
                 because it takes in changes that ETAPESRV has to be stopped for.
  --no-wait      only ask; "status" says how it goes.
  --operator     your name, for the journal of the server (1 to 32 letters,
                 digits, spaces and . _ @ -).

A server of a pair ("ha") has its own drain: per_drive_node.py drain.  In a
container, docker exec ends with it: look afterwards, with "status".

On a server with users, the key has to be of one with the role admin-seguridad
(administration guide, 2.4).
The bearer token is read from the token file and never shown: --token-file,
else the primary library's etape-state/.etape-api-token of the server's
configuration (--config, else ETAPE_CONFIG).  An API with TLS is verified
against the system's CAs, or --cafile; --insecure-loopback does not verify the
certificate of a loopback address.  No proxy is used.
Plain standard library.  Exit status: 0 done (the server is back, or it is
stopped), 1 not done, 2 usage.
"""
import argparse
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'python_server')]
import etape_health  # noqa: E402
from etape_standalone import (DEFAULT_URL, OPERATOR, Refused, Unconfigured, api_sender,  # noqa: E402
                              read_token, token_path)

POLL = 1.0
GONE = 6.0              # seconds with nobody there: it is not between two that start
BACK = 180.0            # and one that was to come back has not
NOT_THIS_KEY = ('.  This key may not: it has to be of a user with the role admin-seguridad '
                '(administration guide, 2.4)')


def parse(argv=None):
    parser = argparse.ArgumentParser(prog='etape_drain.py', description=__doc__.split('\n\n')[0])
    parser.add_argument('--url', default=DEFAULT_URL,
                        help=f'the management API (default {DEFAULT_URL})')
    parser.add_argument('--token-file', type=Path, default=None,
                        help='the API token file (default: the one beside the primary library of '
                             '--config)')
    parser.add_argument('--config', default=os.environ.get('ETAPE_CONFIG') or None,
                        help="the server's configuration, to find the token file (default: "
                             'ETAPE_CONFIG)')
    etape_health.add_tls_options(parser)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('status', help='whether a restart would fit, and the one that waits')
    for name, text in (('restart', 'end in order, to be started again at once'),
                       ('stop', 'end in order, and stay stopped')):
        order = commands.add_parser(name, help=text)
        order.add_argument('--deadline', type=float, metavar='S', default=600,
                           help='seconds to wait for no volume to be mounted (default 600)')
        order.add_argument('--hold', type=float, metavar='S', default=0,
                           help='seconds that new mounts wait in each try, 0 to 10 (default 0)')
        order.add_argument('--no-wait', action='store_true', help='only ask for it')
        order.add_argument('--operator', help='who asks, for the journal')
        if name == 'restart':
            order.add_argument('--anyway', action='store_true',
                               help='although nobody is known to start it again, it takes too '
                                    'long, or it takes in changes of the units')
    commands.add_parser('cancel', help='the server goes on').add_argument(
        '--operator', help='who asks, for the journal')
    args = parser.parse_args(argv)
    if getattr(args, 'operator', None) is not None and not OPERATOR.fullmatch(args.operator):
        parser.error('--operator is 1 to 32 letters, digits, spaces and . _ @ -')
    return args


class Api:
    """The requests of one server."""

    def __init__(self, args, sender):
        self.url, self.sender = args.url.rstrip('/'), sender
        self.token = read_token(token_path(args))
        self.operator = getattr(args, 'operator', None)
        self.pid = None         # the server's process, when it is seen from here

    def ask(self, method='GET', body=None, path='/api/v1/server/drain', timeout=30):
        """(status, body); Refused when it does not answer."""
        return self.sender(method, self.url + path, self.token, body, timeout=timeout,
                           operator=self.operator)

    def must(self, *args):
        status, body = self.ask(*args)
        if status >= 400:
            raise Refused(f'{status}: {body.get("error", body)}'
                          + (NOT_THIS_KEY if status == 403 else ''))
        return body

    def now(self):
        """(what the server that is there says, or None: it does not; whether
        nobody listens there)."""
        try:
            status, body = self.ask(timeout=5)
        except Refused as exc:
            cause = exc.__cause__
            return None, isinstance(getattr(cause, 'reason', cause), ConnectionRefusedError)
        return (body if status == 200 else None), False

    def look_for_process(self):
        """The one of the server, if it is seen from here."""
        if urlsplit(self.url).hostname not in ('127.0.0.1', '::1', 'localhost'):
            return
        status, body = self.ask(path='/api/v1/status')
        if status == 200 and runs(body['pid']):
            self.pid = body['pid']

    def alive(self):
        """Whether it still runs; None: it is of another machine, or of a container."""
        return None if self.pid is None else runs(self.pid)

    def ready(self):
        try:
            return self.ask(path='/api/v1/ready', timeout=5)[0] == 200
        except Refused:
            return False


def runs(pid):
    """Whether that process of this machine is there and is a server: a
    container, or a tunnel, gives the number of another machine."""
    try:
        command = Path(f'/proc/{pid}/cmdline').read_bytes()
    except OSError:
        import per_drive_owner
        return os.name == 'nt' and per_drive_owner._runs(pid)
    return b'per_drive_server' in command


def volumes(count):
    return 'no volume' if not count else f'{count} volume' + ('' if count == 1 else 's')


def show_recalls(drain, out):
    for row in drain['recalls'] if drain is not None else ():
        print(f'  {row["volume"]}  {row["library"]}: its recall from the cloud is cut at '
              f'{row["bytes"]} of {row["size"]} bytes and begins again; its job goes on waiting',
              file=out)


def show_waited(body, out):
    """body: with "jobs" false, its key is of who may not see their names."""
    drain, unnamed = body['drain'], ('job not known' if body.get('jobs', True) else
                                     'its job is only for who has audit.read')
    print(f'  waits: {volumes(drain["mounted"])} mounted', file=out)
    for row in drain['waiting_for']:
        unit = f'{row["system"]}/{row["unit"]}' if row['system'] else row['unit']
        whose = ' '.join(row[key] for key in ('job', 'jobid', 'user') if row[key]) or unnamed
        print(f'    {row["volume"]}  {row["library"]:<8}  unit {unit}  since {row["since"]}  {whose}',
              file=out)
    if (drain['mounted'] or 0) > len(drain['waiting_for']):
        print('    ...', file=out)
    for order in drain['orders']:
        print(f'    an order of the API in course: {order}', file=out)


def show(body, out):
    restart, drain = body['restart'], body['drain']
    print(f'Server started {body["started"]}, supervised by '
          f'{body["supervisor"] or "nobody that is known"}.  A restart takes some '
          f'{restart["seconds"]:g} s' + ('' if restart['fits'] else
                                         f': MORE than the {restart["limit_seconds"]:g} s that a '
                                         'mount can wait for'), file=out)
    if restart['refused']:
        print(f'  refused now: {restart["refused"]}', file=out)
    if drain is None:
        print('No restart nor stop was asked for since then', file=out)
        return
    print(f'{drain["action"]}, asked by {drain["by"] or "-"} at {drain["started"]}: '
          f'{drain["state"]} - {drain["answer"]}', file=out)
    if drain['state'] == 'RUNNING':
        print(f'  until {drain["ends"]} ({drain["left_seconds"]:g} s left), {drain["tries"]} tries, '
              f'mounts held now: {drain["mounts_waiting"]}', file=out)
    if drain['mounted'] or drain['orders']:
        show_waited(body, out)


def follow(api, asked, action, deadline, out, clock=time.monotonic, sleep=time.sleep):
    """Until it is over: 0, it was done; 1, it was not, or that is not known.
    asked: what the server that has the order said before it.  Only that
    server, or a port where nobody listens, says that it ends: no answer may
    be the network, or a server with too much to do."""
    before, limit = asked['started'], clock() + deadline + BACK
    # Docker may start again what was stopped: it is seen once it has started.
    quiet = GONE + (asked['restart']['seconds'] if asked['supervisor'] == 'docker' else 0)
    seen = gone = back = silent = None
    said = False                            # that it ends
    while True:
        body, nobody = api.now()
        drain = body['drain'] if body is not None and body['started'] == before else None
        if body is not None:
            silent = None
        elif silent is None:
            silent = clock()
        if body is not None and drain is None and body['started'] != before:
            if action == 'stop':
                print(f'NOT STOPPED: it was started again, by {body["supervisor"] or "somebody"}',
                      file=out)
                return 1
            if api.ready():
                away = '' if gone is None else f' ({clock() - gone:.1f} s away)'
                print(f'The server is back and ready{away}', file=out)
                return 0
            back = clock() if back is None else back
        elif drain is not None and drain['state'] == 'RUNNING':
            gone, said = None, False
            what = ([(row['volume'], row['unit']) for row in drain['waiting_for']], drain['orders'])
            if any(what) and what != seen:
                seen = what
                show_waited(body, out)
        elif drain is not None and drain['state'] != 'ENDING':
            print(drain['answer'], file=out)
            if drain['state'] == 'EXPIRED':
                show_waited(body, out)
                print('  The server goes on as it was.  Ask again when those jobs end, with a longer '
                      '--deadline, or\n  with --hold if there is always one between two tapes',
                      file=out)
            return 1
        elif gone is None and (drain is not None or nobody):
            gone = clock()
        if gone is not None and not said and (drain is not None or clock() - gone > POLL):
            said = True
            print('No volume is mounted: the server ends' if drain is not None else
                  'Nobody listens at its address any more: the server has ended', file=out)
            show_recalls(drain, out)
        if gone is not None and body is None and action == 'stop' and clock() - gone >= quiet:
            alive = api.alive()
            if not alive:
                print('The server is stopped' if alive is False else
                      'The server does not answer any more.  Its process is not of this machine: '
                      'look there whether it has ended', file=out)
                return 0
        since = gone if gone is not None else back
        if since is not None and clock() - since >= BACK:
            print(f'NOT STOPPED after {BACK:g} s: its process, {api.pid}, still runs'
                  if action == 'stop' else
                  f'NOT BACK after {BACK:g} s: look at its log, and at who starts it again', file=out)
            return 1
        if clock() >= limit:
            print('NOT KNOWN: the server does not answer, and its time is over: ask with "status"',
                  file=out)
            return 1
        if gone is None and silent is not None and clock() - silent >= GONE:
            silent = float('inf')
            print('The server does not answer now: it is asked again', file=out)
        sleep(POLL)


def run(args, out, err):
    api = Api(args, api_sender(args, err))
    if args.command == 'status':
        show(api.must(), out)
        return 0
    if args.command == 'cancel':
        print(api.must('DELETE')['drain']['answer'], file=out)
        return 0
    asked = api.must()
    if args.command == 'stop':
        api.look_for_process()
    body = {'action': args.command, 'deadline_seconds': args.deadline, 'hold_seconds': args.hold,
            'started': asked['started']}
    if getattr(args, 'anyway', False):
        body['anyway'] = True
    answer = api.must('POST', body)
    print(f'{args.command} asked for, until {answer["drain"]["ends"]}', file=out)
    if answer['drain']['note']:
        print(f'  NOTE: {answer["drain"]["note"]}', file=out)
    if args.no_wait:
        return 0
    try:
        return follow(api, asked, args.command, args.deadline, out)
    except KeyboardInterrupt:
        print('Not looked at any more, and it goes on: "status" says how, "cancel" cancels it',
              file=out)
        return 1


def main(argv=None, out=sys.stdout, err=sys.stderr):
    args = parse(argv)
    try:
        return run(args, out, err)
    except Unconfigured as exc:
        print(f'ETAPE DRAIN: {exc}', file=err)
        return 2
    except Refused as exc:
        print(f'ETAPE DRAIN: {exc}', file=err)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
