#!/usr/bin/env python3
"""The volumes of a stand-alone library of the ETAPE server (design 69).

    python tools/etape_standalone.py add LIBSA SA0000 100       # SA0000-SA0099
    python tools/etape_standalone.py add LIBSA SA0100 SA0105    # these VOLSERs
    python tools/etape_standalone.py add LIBSA3E SE0050 50 --media ECCST
    python tools/etape_standalone.py scratch LIBSA SA0005       # back to scratch
    python tools/etape_standalone.py list LIBSA                 # every volume
    python tools/etape_standalone.py replace LIBSA SA0005       # a DIRTY one
    python tools/etape_standalone.py release LIB3490 ET9005     # back to its last commit

Stand-alone units (MODE=STANDALONE in ETAPECFG) are in no tape library: no
RMM and no OAM.  The server's catalog says which volumes exist and which
are scratch; this tool asks the server's management API for it (it must be
started with --api-port; 127.0.0.1:3495 in the lab), and the changes take
effect at once, without a restart:

  add      new volumes: an image each (a fresh scratch tape, VOL1 with the
           VOLSER), in the library's inventory, SCRATCH.  "add LIB FIRST N"
           registers N volumes from FIRST up (its numeric suffix counts);
           with more VOLSERs, exactly those.  At most 1000 a call; a VOLSER
           any library has, or a file already in the folder, is refused.
  scratch  a PRIVATE volume back to scratch: its image goes to the
           library's quarantine (never deleted) and a fresh one takes its
           place.  Refused while mounted, reserved or retained.
  list     each volume: SCRATCH, PRIVATE, RESERVED or MOUNTED (with the
           unit), UNKNOWN (no catalog entry: never scratch); RETAINED
           DIRTY for one the server retains after a write cut short.
  replace  such a DIRTY volume, which no tape manager can approve: the
           operator does, naming the exact DIRTY state it reads first
           (its ledger digest).  The image goes to quarantine and a fresh
           one takes its place, SCRATCH.  Only when no data on it can be
           needed any more: what the job wrote is lost.  D131: a RECOVERY
           volume, or one whose ledger the server rejects, too.
  release  (D131, any library, RMM's too) a retained volume whose image is
           still its last committed one (RECOVERY after a failure that
           changed nothing, a ledger cut in its last line): the server
           reads the image whole and, if it is that commit, gives the
           volume a new CLEAN ledger; nothing is lost.  When writes after
           that commit were cut, add --discard-uncommitted once the job
           that wrote has ended: they are dropped, the earlier files stay.

The bearer token is read from the token file and never shown: --token-file,
else the primary library's etape-state/.etape-api-token of the server's
configuration (--config, else ETAPE_CONFIG; the installer's tools key is
there).  With neither, it says so and ends (2).
Plain standard library.  Exit status: 0 done, 1 refused by the server or
the server not reachable, 2 usage.
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_URL = 'http://127.0.0.1:3495'
TOKEN_NAME = '.etape-api-token'
VOLSER = re.compile(r'[A-Z0-9]{6}')
MAX_ADD = 1000


class Refused(Exception):
    """The server refused the request or could not be reached."""


class Unconfigured(Exception):
    """No token file can be found: a usage error (2)."""


def parse(argv=None):
    parser = argparse.ArgumentParser(
        prog='etape_standalone.py', description=__doc__.split('\n\n')[0],
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--url', default=DEFAULT_URL,
                        help=f'the management API (default {DEFAULT_URL})')
    parser.add_argument('--token-file', type=Path, default=None,
                        help='the API token file (default: the one beside the primary '
                             'library of --config)')
    parser.add_argument('--config', default=os.environ.get('ETAPE_CONFIG') or None,
                        help="the server's configuration, to find the token file "
                             '(default: ETAPE_CONFIG)')
    commands = parser.add_subparsers(dest='command', required=True)
    add = commands.add_parser('add', help='register new scratch volumes')
    add.add_argument('library')
    add.add_argument('operands', nargs='+', metavar='VOLSER',
                     help='FIRST COUNT, or one or more VOLSERs')
    add.add_argument('--media', choices=('CST', 'ECCST', 'HPCT', 'EHPCT'),
                     help="the cartridge (default the drives' base one: CST, or HPCT on "
                          '3590 drives); ECCST on 3490E, EHPCT on 3590')
    scratch = commands.add_parser('scratch', help='return a PRIVATE volume to scratch')
    scratch.add_argument('library')
    scratch.add_argument('volume', metavar='VOLSER')
    listing = commands.add_parser('list', help='every volume and its state')
    listing.add_argument('library')
    replace = commands.add_parser('replace', help='replace a DIRTY (retained) volume')
    replace.add_argument('library')
    replace.add_argument('volume', metavar='VOLSER')
    release = commands.add_parser('release', help='a retained volume back to its last commit')
    release.add_argument('library')
    release.add_argument('volume', metavar='VOLSER')
    release.add_argument('--discard-uncommitted', action='store_true',
                         help='writes after the last commit were cut: drop them')
    args = parser.parse_args(argv)
    args.library = args.library.upper()
    if args.command == 'add':
        operands = [o.upper() for o in args.operands]
        if (len(operands) == 2 and operands[1].isdigit() and len(operands[1]) < 6
                and VOLSER.fullmatch(operands[0])):
            count = int(operands[1])
            if not 1 <= count <= MAX_ADD:
                parser.error(f'COUNT is 1 to {MAX_ADD}')
            args.body = {'first': operands[0], 'count': count}
        else:
            bad = [o for o in operands if not VOLSER.fullmatch(o)]
            if bad:
                parser.error(f'{bad[0]} is not a VOLSER (six of A-Z 0-9)')
            if len(set(operands)) != len(operands) or len(operands) > MAX_ADD:
                parser.error(f'VOLSERs: at most {MAX_ADD}, each once')
            args.body = {'volumes': operands}
        if args.media:
            args.body['media'] = args.media
    elif args.command in ('scratch', 'replace', 'release'):
        args.volume = args.volume.upper()
        if not VOLSER.fullmatch(args.volume):
            parser.error(f'{args.volume} is not a VOLSER (six of A-Z 0-9)')
    return args


def request_for(args):
    """(method, path, body) of the API call."""
    library = urllib.parse.quote(args.library, safe='')
    if args.command == 'add':
        return 'POST', f'/api/v1/libraries/{library}/volumes', args.body
    if args.command == 'scratch':
        return 'POST', f'/api/v1/libraries/{library}/volumes/{args.volume}/scratch', {}
    if args.command == 'replace':
        return ('POST', f'/api/v1/libraries/{library}/volumes/{args.volume}/replace',
                {'digest': args.digest})
    if args.command == 'release':
        body = {'digest': args.digest}
        if args.discard_uncommitted:
            body['discard_uncommitted'] = True
        return 'POST', f'/api/v1/libraries/{library}/volumes/{args.volume}/release', body
    return 'GET', f'/api/v1/libraries/{library}/volumes', None


def token_path(args):
    """REV7: no lab default.  --token-file, else the primary library's
    state folder of the server's configuration."""
    if args.token_file is not None:
        return args.token_file
    if not args.config:
        raise Unconfigured('no token file: give --token-file FILE, or --config FILE '
                           "(the server's configuration), or set ETAPE_CONFIG")
    sys.path.insert(0, str(ROOT / 'python_server'))
    from per_drive_config import load_server_configuration
    from per_drive_layout import state_dir
    try:
        config = load_server_configuration(Path(args.config))
    except (OSError, ValueError) as exc:
        raise Unconfigured(f'{args.config}: the configuration cannot be read '
                           f'({exc.__class__.__name__})') from exc
    return state_dir(config.primary.tape_directory) / TOKEN_NAME


def read_token(path):
    try:
        token = Path(path).read_text(encoding='ascii').strip()
    except OSError as exc:
        raise Refused(f'API token file not readable: {path} ({exc.__class__.__name__})') from exc
    if not token:
        raise Refused(f'API token file is empty: {path}')
    return token


def send(method, url, token, body=None, timeout=120):
    """One API call: (HTTP status, JSON body).  Refused when unreachable."""
    data = None if body is None else json.dumps(body).encode('utf-8')
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header('Authorization', f'Bearer {token}')
    if data is not None:
        request.add_header('Content-Type', 'application/json')
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return answer.status, json.loads(answer.read() or b'{}')
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b'{}')
        except ValueError:
            return exc.code, {'error': exc.reason}
    except (urllib.error.URLError, OSError) as exc:
        raise Refused(f'The management API at {url} is not reachable: {exc}') from exc


def show(command, answer, out, state=None):
    if command == 'list':
        counts = ' '.join(f'{k}={v}' for k, v in sorted(answer.get('counts', {}).items()))
        print(f'Library {answer.get("library")}: {len(answer.get("volumes", []))} volumes  {counts}',
              file=out)
        print(f'{"VOLSER":<7}{"STATE":<9}{"UNIT":<6}{"STATUS":<9}{"SOURCE":<7}{"SINCE":<20}RETAINED',
              file=out)
        for row in answer.get('volumes', []):
            print(f'{row["volume"]:<7}{row["state"]:<9}{row.get("device") or "-":<6}'
                  f'{row["status"]:<9}{row.get("source") or "-":<7}{row.get("since") or "-":<20}'
                  f'{retained_text(row)}', file=out)
    elif command == 'add':
        print(f'Library {answer.get("library")}: {answer.get("volumes")} volumes registered '
              f'SCRATCH ({answer.get("first")} to {answer.get("last")}, {answer.get("media")})',
              file=out)
    elif command == 'replace':
        print(f'Library {answer.get("library")}: {state or "retained"} {answer.get("volume")} '
              f'replaced, SCRATCH (old image in {answer.get("quarantine")})', file=out)
    elif command == 'release':
        print(f'Library {answer.get("library")}: {answer.get("state")} {answer.get("volume")} '
              'released to its last commit'
              + (' (writes after it dropped)' if answer.get('uncommitted_discarded') else '')
              + (f' (old ledger in {answer.get("quarantine")})' if answer.get('quarantine')
                 else ''), file=out)
    else:
        print(f'Library {answer.get("library")}: {answer.get("volume")} is SCRATCH again '
              f'(old image in {answer.get("quarantine")})', file=out)


def retained_text(row):
    """The RETAINED column: no, or YES and the ledger's state (DIRTY,
    RECOVERY, REJECTED...)."""
    if not row.get('retained'):
        return 'no'
    state = (row.get('ledger') or {}).get('state') or ('DIRTY' if row.get('dirty') else '')
    return f'YES {state}'.rstrip()


def retained_row(sender, url, token, library, volume):
    """D131: the retained volume's row of GET /api/v1/retained (any
    library), or a Refused that says why not."""
    status, answer = sender('GET', url.rstrip('/') + '/api/v1/retained', token, None)
    if not 200 <= status < 300:
        raise Refused(f'refused ({status}): {answer.get("error", answer)}')
    row = next((r for r in answer.get('volumes', [])
                if r.get('volume') == volume and r.get('library') == library), None)
    if row is None or not (row.get('ledger') or {}).get('digest'):
        raise Refused(f'{volume} is not a retained volume of {library}')
    return row


def main(argv=None, sender=send, out=sys.stdout, err=sys.stderr):
    args = parse(argv)                      # usage errors exit 2 (argparse)
    try:
        token = read_token(token_path(args))
        if args.command == 'replace':
            # The exact DIRTY state, read now: the replacement names it.
            library = urllib.parse.quote(args.library, safe='')
            status, answer = sender('GET', args.url.rstrip('/')
                                    + f'/api/v1/libraries/{library}/volumes', token, None)
            if not 200 <= status < 300:
                print(f'etape_standalone: refused ({status}): {answer.get("error", answer)}',
                      file=err)
                return 1
            row = next((r for r in answer.get('volumes', []) if r['volume'] == args.volume),
                       None)
            # D131: a RECOVERY volume or a rejected ledger too (its "ledger").
            digest = row and (row.get('dirty') or (row.get('ledger') or {}).get('digest'))
            if row is None or not row.get('retained') or not digest:
                print(f'etape_standalone: {args.volume} is not a DIRTY volume of '
                      f'{args.library} (nor otherwise retained)', file=err)
                return 1
            args.digest = digest
            args.state = 'DIRTY' if row.get('dirty') else (row.get('ledger') or {}).get('state')
        elif args.command == 'release':
            # D131: the exact state, read now: the release names it.
            row = retained_row(sender, args.url, token, args.library, args.volume)
            ledger = row['ledger']
            if ledger.get('action') != 'release':
                print(f'etape_standalone: {args.volume} is {ledger.get("state")}: it is not '
                      'released (replace it)', file=err)
                return 1
            args.digest = ledger['digest']
        method, path, body = request_for(args)
        status, answer = sender(method, args.url.rstrip('/') + path, token, body)
    except Unconfigured as exc:
        print(f'etape_standalone: {exc}', file=err)
        return 2
    except Refused as exc:
        print(f'etape_standalone: {exc}', file=err)
        return 1
    if not 200 <= status < 300:
        print(f'etape_standalone: refused ({status}): {answer.get("error", answer)}', file=err)
        return 1
    show(args.command, answer, out, getattr(args, 'state', None))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
