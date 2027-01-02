#!/usr/bin/env python3
"""The volumes of a stand-alone library of the ETAPE server.

    python tools/etape_standalone.py add LIBSA SA0000 100       # SA0000-SA0099
    python tools/etape_standalone.py add LIBSA SA0100 SA0105    # these VOLSERs
    python tools/etape_standalone.py add LIBSA3E SE0050 50 --media ECCST
    python tools/etape_standalone.py scratch LIBSA SA0005       # back to scratch
    python tools/etape_standalone.py list LIBSA                 # every volume
    python tools/etape_standalone.py replace LIBSA SA0005       # a DIRTY one
    python tools/etape_standalone.py replace LIB3490 ET9005     # RMM's: where it is
    python tools/etape_standalone.py replace LIB3490 ET9005 --operator ANA
    python tools/etape_standalone.py release LIB3490 ET9005     # back to its last commit
    python tools/etape_standalone.py rollback LIB3490 ET9005    # a cut write: what it would lose
    python tools/etape_standalone.py rollback LIB3490 ET9005 --writer-ended --operator ANA
    python tools/etape_standalone.py quarantine LIB3490         # what it holds, until when
    python tools/etape_standalone.py restore LIB3490 ET9005     # what could come back
    python tools/etape_standalone.py restore LIB3490 ET9005 --folder NAME --operator ANA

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
           library's quarantine (deleted there after the quarantine_days of
           the configuration, never without them) and a fresh one takes its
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
           In a library of RMM's it is an order, for a RECOVERY volume or
           one whose ledger the server rejects (a DIRTY one goes by itself):
           alone it only tells where the volume is; --operator NAME orders
           it, and the server replaces it once RMM releases the volume,
           which RMM decides (its data must have expired); --cancel, with
           --operator NAME, cancels the order until then.
  release  (D131, any library, RMM's too) a retained volume whose image is
           still its last committed one (RECOVERY after a failure that
           changed nothing, a ledger cut in its last line): the server
           reads the image whole and, if it is that commit, gives the
           volume a new CLEAN ledger; nothing is lost.  When writes after
           that commit were cut, add --discard-uncommitted once the job
           that wrote has ended: they are dropped, the earlier files stay.
           When that job was writing over files of the volume, they come
           back, perhaps of an earlier use of it, already expired: the
           server refuses and lists them, and --overwritten-returns K (the
           first of them) accepts it, with --operator NAME: who does.
  rollback (any library) a volume whose write was cut (DIRTY, or RECOVERY
           with cut writes), back to its last committed file.  Alone it only
           shows: the files that stay, what is lost, which files the cut job
           was writing over would come back, and what is left to do in RMM.
           With --writer-ended (you say that the job that wrote has ended:
           the server cannot know it) and --operator NAME it does it; the
           cut image is kept in quarantine.  When files would come back,
           --overwritten-returns K names the first of them: all of them
           (1) when the write began in the first file.
  quarantine (any library) what it keeps of the tapes that went back to
           scratch, were replaced or released: the size, the first data set
           and when each folder is deleted.  With a VOLSER, only its own.
  restore  (any library) a tape returned to scratch by mistake, back from
           quarantine.  Alone it only shows: the folders that can come back,
           their files, and what is to be done in z/OS before and after (in a
           library of RMM's, RMM first).  With --folder NAME (one of those)
           and --operator NAME it does it: the server reads the image whole,
           and the volume is PRIVATE again; what it was goes to quarantine.
           When the volume was written since, --newer-image SHA256 (the view
           says it) lets that image go to quarantine too: nothing is deleted.

The bearer token is read from the token file and never shown: --token-file,
else the primary library's etape-state/.etape-api-token of the server's
configuration (--config, else ETAPE_CONFIG; the installer's tools key is
there).  With neither, it says so and ends (2).  An API with TLS is
verified against the system's CAs, or --cafile; --insecure-loopback does not
verify the certificate of a loopback address (this machine, or inside the
server's container).  No proxy is used, and http only to a loopback address.
Plain standard library.  Exit status: 0 done, 1 refused by the server or
the server not reachable, 2 usage.
"""
import argparse
from functools import partial
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import etape_health  # noqa: E402

DEFAULT_URL = 'http://127.0.0.1:3495'
TOKEN_NAME = '.etape-api-token'
VOLSER = re.compile(r'[A-Z0-9]{6}')
OPERATOR = re.compile(r'[A-Za-z0-9 ._@-]{1,32}')    # the server's (per_drive_api.OPERATOR)
MAX_ADD = 1000
ROLLBACK_TIMEOUT = 1800         # seconds: it reads the whole image, and writes it again
RELEASE_TIMEOUT = 1800          # it reads it too, twice when files would come back
SHA256 = re.compile(r'[0-9a-f]{64}')
# Why a folder of quarantine has no date (per_drive_quarantine).
STAYS = {'OFF': 'never (quarantine_days is not set)', 'ORDER': 'an order has not ended',
         'UNREAD': 'not known: a journal cannot be read',
         'UNCOUNTED': 'its days begin at the next purge', 'OTHER': 'never (not the server\'s)'}
WARNINGS = {
    'MEMORY': 'blocks the server had only in memory may be lost too; the job knows them',
    'EXTENDED': 'the cut job was extending the first file that comes back (DISP=MOD): it is the '
                'same file, as it was before that job: do not delete it from RMM nor from the '
                'catalog',
    'INCOMPLETE_FILE': 'the last file stays INCOMPLETE: it has no trailer labels; if the job was '
                       'extending it (DISP=MOD), what it held before is in it: do not delete it '
                       'from RMM nor from the catalog',
    'CONTINUES': 'the last file goes on in another volume: that one no longer matches'}


class Refused(Exception):
    """The server refused the request or could not be reached."""


class Unconfigured(Exception):
    """No token file can be found, no CA read, or a --url that the key does
    not go to: a usage error (2)."""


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
    etape_health.add_tls_options(parser)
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
    replace.add_argument('--operator',
                         help="who orders it (a library of RMM's; without it, only where it is)")
    replace.add_argument('--cancel', action='store_true',
                         help="cancel the order (a library of RMM's)")
    release = commands.add_parser('release', help='a retained volume back to its last commit')
    release.add_argument('library')
    release.add_argument('volume', metavar='VOLSER')
    release.add_argument('--discard-uncommitted', action='store_true',
                         help='writes after the last commit were cut: drop them')
    release.add_argument('--overwritten-returns', type=int, metavar='K',
                         help='accept that the files from K on, which the cut job was writing '
                              'over, come back (perhaps of an earlier use, expired)')
    release.add_argument('--operator',
                         help='who asks for it (needed with --overwritten-returns)')
    rollback = commands.add_parser(
        'rollback', help='a volume whose write was cut, back to its last committed file')
    rollback.add_argument('library')
    rollback.add_argument('volume', metavar='VOLSER')
    rollback.add_argument('--writer-ended', action='store_true',
                          help='the job that wrote the volume has ended: do it (else only show)')
    rollback.add_argument('--operator', help='who asks for it (needed with --writer-ended)')
    rollback.add_argument('--overwritten-returns', type=int, metavar='K',
                          help='files from K on, which the cut job was writing over, come back')
    held = commands.add_parser('quarantine', help='what the library keeps in quarantine')
    held.add_argument('library')
    held.add_argument('volume', metavar='VOLSER', nargs='?', help='only of this volume')
    restore = commands.add_parser(
        'restore', help='a tape returned to scratch by mistake, back from quarantine')
    restore.add_argument('library')
    restore.add_argument('volume', metavar='VOLSER')
    restore.add_argument('--folder', metavar='NAME',
                         help='the folder of quarantine to take back: do it (else only show)')
    restore.add_argument('--newer-image', metavar='SHA256', type=str.lower,
                         help='what was written on the volume since goes to quarantine')
    restore.add_argument('--operator', help='who asks for it (needed with --folder)')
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
    elif args.command != 'list' and args.volume is not None:
        args.volume = args.volume.upper()
        if not VOLSER.fullmatch(args.volume):
            parser.error(f'{args.volume} is not a VOLSER (six of A-Z 0-9)')
    if args.command == 'rollback' and args.writer_ended and not args.operator:
        parser.error('--writer-ended needs --operator NAME: the order is journalled with it')
    if args.command == 'restore':
        if args.folder and not args.operator:
            parser.error('--folder needs --operator NAME: the order is journalled with it')
        if args.newer_image is not None and not (args.folder
                                                 and SHA256.fullmatch(args.newer_image)):
            parser.error('--newer-image is the SHA-256 that the view says, and goes with --folder')
    if args.command == 'release' and args.overwritten_returns is not None and not args.operator:
        parser.error('--overwritten-returns needs --operator NAME: what is accepted is journalled '
                     'with it')
    if args.command == 'replace' and args.cancel and args.operator is None:
        parser.error('--cancel needs --operator NAME: it is journalled with it')
    operator = getattr(args, 'operator', None)
    if operator is not None and not OPERATOR.fullmatch(operator):
        parser.error('--operator is 1 to 32 of letters without accents, digits, space, . _ @ -')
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
                {'digest': args.digest, 'cancel': True} if args.cancel else {'digest': args.digest})
    if args.command == 'release':
        body = {'digest': args.digest}
        if args.discard_uncommitted:
            body['discard_uncommitted'] = True
        if args.overwritten_returns is not None:
            body['overwritten_returns'] = args.overwritten_returns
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
    from per_drive_config import _read, library_names, load_server_configuration
    from per_drive_fileowner import why_not
    from per_drive_layout import state_dir
    try:
        # Only the folder of the first library is looked at: it has the token.
        config = load_server_configuration(
            Path(args.config), missing=library_names(_read(Path(args.config)))[1:])
    except (OSError, ValueError) as exc:
        raise Unconfigured(f'{args.config}: the configuration cannot be read '
                           f'({why_not(exc)})') from exc
    return state_dir(config.primary.tape_directory) / TOKEN_NAME


def read_token(path):
    try:
        token = Path(path).read_text(encoding='ascii').strip()
    except OSError as exc:
        raise Refused(f'API token file not readable: {path} ({exc.__class__.__name__})') from exc
    if not token:
        raise Refused(f'API token file is empty: {path}')
    return token


def api_sender(args, err):
    """send() as --cafile and --insecure-loopback say (etape_health)."""
    refused = etape_health.key_refused(args.url)
    if refused:
        raise Unconfigured(f'--url {refused}')
    verify, note = etape_health.verified(args.url, args.insecure_loopback)
    if note:
        print(f'NOTE: {note}', file=err)
    try:
        opener = etape_health.opener(args.url, cafile=args.cafile, verify=verify)
    except OSError as exc:                      # an ssl.SSLError is one
        raise Unconfigured(f'--cafile {args.cafile} cannot be used: {exc}') from exc
    return partial(send, opener=opener)


def send(method, url, token, body=None, timeout=None, operator=None, opener=None):
    """One API call: (HTTP status, JSON body).  Refused when unreachable."""
    if timeout is None:
        timeout = RELEASE_TIMEOUT if url.endswith('/release') else 120
    data = None if body is None else json.dumps(body).encode('utf-8')
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header('Authorization', f'Bearer {token}')
    if operator:
        request.add_header('X-ETAPE-Operator', operator)
    if data is not None:
        request.add_header('Content-Type', 'application/json')
    try:
        with (opener.open if opener else urllib.request.urlopen)(
                request, timeout=timeout) as answer:
            return answer.status, json.loads(answer.read() or b'{}')
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b'{}')
        except ValueError:
            return exc.code, {'error': exc.reason}
    except (urllib.error.URLError, OSError) as exc:
        unknown = isinstance(getattr(exc, 'reason', exc), ssl.SSLCertVerificationError)
        raise Refused(f'The management API at {url} is not reachable: {exc}'
                      + ('.  --cafile FILE gives the CA of its certificate; on this machine, '
                         '--insecure-loopback does not verify it' if unknown else '')) from exc


def show(command, answer, out, state=None):
    if command == 'list':
        counts = ' '.join(f'{k}={v}' for k, v in sorted(answer.get('counts', {}).items()))
        print(f'Library {answer.get("library")}: {len(answer.get("volumes", []))} volumes  {counts}',
              file=out)
        print(f'{"VOLSER":<7}{"STATE":<9}{"UNIT":<6}{"STATUS":<9}{"SOURCE":<7}{"SINCE (UTC)":<21}RETAINED',
              file=out)
        for row in answer.get('volumes', []):
            print(f'{row["volume"]:<7}{row["state"]:<9}{row.get("device") or "-":<6}'
                  f'{row["status"]:<9}{row.get("source") or "-":<7}{row.get("since") or "-":<21}'
                  f'{retained_text(row)}', file=out)
    elif command == 'add':
        print(f'Library {answer.get("library")}: {answer.get("volumes")} volumes registered '
              f'SCRATCH ({answer.get("first")} to {answer.get("last")}, {answer.get("media")})',
              file=out)
    elif command == 'replace' and answer.get('ordered'):
        print(f'{answer.get("library")} {answer.get("volume")}: replacement '
              + ('already ' if answer.get('already') else '')
              + f'ordered by {answer.get("operator")}; RMM releases the volume by its own rules.\n'
              '  To cancel it before that: --cancel --operator NAME', file=out)
    elif command == 'replace' and answer.get('cancelled'):
        print(f'{answer.get("library")} {answer.get("volume")}: replacement cancelled; it stays '
              'retained', file=out)
        if answer.get('commands'):
            print('  The mark ' + ('is' if answer.get('marked') else 'may be') + ' in RMM'
                  + ('' if answer.get('agent') else ' (the RMM agent, rmm_agent, is not enabled)'),
                  file=out)
        show_rmm_notes(answer, out)
        for command_ in answer.get('commands', []):
            print(f'  RMM, to undo it: {command_}', file=out)
    elif command == 'replace':
        print(f'Library {answer.get("library")}: {state or "retained"} {answer.get("volume")} '
              f'replaced, SCRATCH (old image in {answer.get("quarantine")})', file=out)
    elif command == 'release':
        print(f'Library {answer.get("library")}: {answer.get("state")} {answer.get("volume")} '
              'released to its last commit'
              + (' (writes after it dropped)' if answer.get('uncommitted_discarded') else '')
              + (f' (its files come back from file {answer["overwritten"]["from"]} on)'
                 if answer.get('overwritten') else '')
              + (f' (old ledger in {answer.get("quarantine")})' if answer.get('quarantine')
                 else ''), file=out)
        show_notes(answer, out)
    else:
        print(f'Library {answer.get("library")}: {answer.get("volume")} is SCRATCH again '
              f'(old image in {answer.get("quarantine")})', file=out)


def lost_text(lost):
    """What an order back to the last committed file loses, in one line."""
    file = lost['file']
    where = f'file {file["number"]}' + (f' ({file["name"]})' if file.get('name') else '')
    if file['number'] is None:
        if lost.get('blocks') is None:
            return 'LOST: what was written after the last commit (it is not known of which file)'
        where = 'it is not known of which file'
    if lost.get('blocks') is None:
        return f'LOST: what was written of {where} after the last commit (not on disk)'
    more = f' and {len(lost["more"])} files after it' if lost.get('more') else ''
    return (f'LOST: {where}{more}: {lost["blocks"]} blocks (labels included) and '
            f'{lost["tapemarks"]} tape marks after the last commit ({lost["bytes"]} bytes'
            + (', the last one cut' if lost.get('torn') else '') + ')')


def show_files(answer, out):
    """The files of an answer (the last ones, and how many there are)."""
    if answer['files_total'] > len(answer['files']):
        print(f'  ... the last {len(answer["files"])}:', file=out)
    for file in answer['files']:
        notes = ([] if file['complete'] else ['INCOMPLETE']) + (
            ['COMES BACK: the cut job was writing over it'] if file.get('returns') else [])
        print(f'  {file["number"]:>5} {file["name"] or "-":<17} {file["blocks"]:>9} blocks'
              + (f'  {", ".join(notes)}' if notes else ''), file=out)


def show_notes(answer, out):
    """What to know of the files that come back, and what is left in RMM."""
    if not (answer.get('overwritten') or {}).get('known', True):
        print('  NOTE: it is not known in which file the cut write began: the worst case, file 1, '
              'is taken', file=out)
    for warning in answer.get('warnings') or []:
        print(f'  NOTE: {WARNINGS.get(warning, warning)}', file=out)
    rmm = answer.get('rmm') or {}
    show_rmm_notes(rmm, out)
    for command in rmm.get('commands', []):
        print(f'  RMM, after it: {command}', file=out)


def show_rmm_notes(answer, out):
    """What to look at in RMM before its commands, in the server's words."""
    for note in answer.get('notes') or []:
        print(f'  RMM: {note["text"]}', file=out)


def show_replacement(row, out):
    """Where the replacement of a volume of a library of RMM's is."""
    ledger = row['ledger']
    word, state = ledger.get('replacement'), ledger.get('state')
    if word is None:
        print(f'{row["library"]} {state} {row["volume"]}: where its replacement is cannot be read '
              'now: ask again', file=out)
        return
    step = f'step: {word.get("step") or "none yet"}'
    print(f'{row["library"]} {state} {row["volume"]}: ' + (
        f"RMM's flow replaces it by itself, once RMM releases the volume; {step}"
        if word.get('by') == 'flow' else
        f'its replacement was ordered by {word.get("operator")} ({word.get("since")}); {step}'
        if word.get('by') == 'order' else
        "it can be replaced.  RMM's flow does it once RMM releases the volume"
        if state in ('RECOVERY', 'REJECTED') else
        'no order replaces it: release it if its image is its last committed one; if not, put its '
        'good image back from a copy, with the server stopped'), file=out)
    if word.get('waiting') == 'HOLD':
        print("  RMM has a HOLD that the server does not know to be its own: " + (
            'it waits.  To go on' if word.get('by') else 'to order it, first remove that HOLD')
              + f': RMM CHANGEVOLUME {row["volume"]} NOHOLD', file=out)
    elif word.get('waiting') == 'OPEN':
        print('  It waits: the volume is open in RMM, which releases no open volume.  If nobody '
              f'uses it, close it:\n  RMM CHANGEVOLUME {row["volume"]} CLOSE', file=out)
    elif word.get('waiting') == 'RETURNED':
        print('  It waits: files that an operator took back are on it, and RMM does not know them.  '
              'Take it back\n  again (rollback) or, if they are not needed, release it in RMM (the '
              f'first, if it has a HOLD):\n  RMM CHANGEVOLUME {row["volume"]} NOHOLD\n  RMM '
              f'CHANGEVOLUME {row["volume"]} RELEASEACTION(REPLACE)\n  RMM '
              f'DELETEVOLUME {row["volume"]} RELEASE', file=out)
    elif word.get('waiting') == 'ROLLBACK':
        print('  It waits: an order back to its last committed file did not end.  Ask for it again '
              '(rollback):\n  for a day, the server does not replace it by itself', file=out)
    if word.get('error'):
        print(f'  RMM, at {word["error"]["t"]}: {word["error"]["text"]}', file=out)
    if not word.get('agent'):
        print("  The library's RMM agent (rmm_agent) is not enabled: nothing carries it out",
              file=out)
    if word.get('by') == 'order':
        print('  To cancel it before RMM releases it: --cancel --operator NAME' if word.get('cancel')
              else '  RMM released it, or has no data set on it: it cannot be cancelled', file=out)
    elif word.get('by') is None and word.get('agent') and state in ('RECOVERY', 'REJECTED'):
        print('  What it holds goes to quarantine and is lost for z/OS.  If RMM has no data set on '
              'it, that is\n  within minutes: there may be no time to cancel it.  Nothing was '
              'changed: --operator NAME to\n  order it', file=out)


def show_returning(volume, answer, out):
    """D163: the files a release would give back, when the server asks for
    it to be accepted."""
    print(f'{volume}: {answer["files_total"]} files would come back:', file=out)
    show_files(answer, out)
    show_notes(answer, out)


def show_rollback(answer, out):
    """The view of a rollback, or what it did."""
    done = answer.get('rolled_back')
    print(f'Library {answer.get("library")}: {answer.get("state")} {answer.get("volume")} '
          + ('went back to its last committed file' if done else
             'would go back to its last committed file'), file=out)
    print(f'  {answer["committed"]["records"]} records, {answer["committed"]["bytes"]} bytes, '
          f'{answer["files_total"]} files stay:', file=out)
    show_files(answer, out)
    print('  ' + lost_text(answer['lost']), file=out)
    show_notes(answer, out)
    if done:
        print(f'  The cut original is in {answer.get("quarantine")}', file=out)
        return
    back = answer.get('overwritten')
    print('  Nothing was changed.  Once the job that wrote it has ended: --writer-ended '
          '--operator NAME' + (f' --overwritten-returns {back["from"]}' if back else ''), file=out)


def rollback(args, token, sender, out, err):
    """The order: its view, and with --writer-ended the order itself, which
    names the exact state the view read."""
    url = (args.url.rstrip('/') + '/api/v1/libraries/'
           + urllib.parse.quote(args.library, safe='') + f'/volumes/{args.volume}/rollback')
    status, answer = sender('GET', url, token, None, timeout=ROLLBACK_TIMEOUT)
    if 200 <= status < 300 and args.writer_ended:
        back = answer.get('overwritten')
        if (back['from'] if back else None) != args.overwritten_returns:
            if back is None:
                print('etape_standalone: no file of it was being written over: ask again without '
                      '--overwritten-returns', file=err)
            else:
                show_rollback(answer, out)
                print(f'etape_standalone: files {back["from"]} to {back["to"]} would come back, '
                      'and RMM and the catalog may no longer have them (the guide says what to '
                      f'check): add --overwritten-returns {back["from"]}', file=err)
            return 1
        body = {'digest': answer['digest'], 'writer_ended': True}
        if back:
            body['overwritten_returns'] = back['from']
        status, answer = sender('POST', url, token, body, operator=args.operator,
                                timeout=ROLLBACK_TIMEOUT)
    if not 200 <= status < 300:
        print(f'etape_standalone: refused ({status}): {answer.get("error", answer)}', file=err)
        return 1
    show_rollback(answer, out)
    return 0


def show_quarantine(answer, out):
    print(f'Library {answer.get("library")}: {answer.get("count")} folders in quarantine, '
          f'{answer.get("bytes")} bytes', file=out)
    print(f'{"PUT THERE (UTC)":<21}{"VOLSER":<7}{"BY":<12}{"BYTES":>14}  {"FIRST DATA SET":<18}'
          'DELETED (UTC), FOLDER', file=out)
    for row in answer.get('folders', []):
        when = row.get('delete_at') or STAYS.get(row.get('stays'), row.get('stays'))
        print(f'{row.get("at") or "-":<21}{row["volume"]:<7}{row["event"]:<12}{row["bytes"]:>14}  '
              f'{row.get("dataset") or "-":<18}{when}  {row["folder"]}', file=out)
    for each in (answer.get('last_purge') or {}).get('failed', []):
        print(f'NOTE: {each["folder"]} could not be deleted: {each["reason"]}', file=out)


def show_steps(steps, when, out):
    for command in (steps or {}).get(when, []):
        print(f'    {command}', file=out)


def show_restore(answer, out):
    """The view of a restore."""
    alone = answer.get('standalone')
    print(f'Library {answer.get("library")}: {answer.get("volume")} is {answer.get("status")}'
          + (' and still has what it had: that is not in quarantine' if answer.get('in_place') else
             ', and has been written since' if answer.get('written') else ''), file=out)
    if answer.get('in_place') and not alone:
        print(f'  To keep what it has: RMM CHANGEVOLUME {answer.get("volume")} STATUS(USER) HOLD\n'
              '  and then catalog its data sets again (RMM LISTVOLUME ... ALL says their names)',
              file=out)
    half = (answer.get('pending') or {}).get('folder')
    if half:
        print(f'  HALF WAY: {half} began to come back, and nobody can mount the volume until it '
              f'does.\n  The same order ends it: --folder {half} --operator NAME', file=out)
    elif not answer.get('folders'):
        print('  Nothing of it that a return to scratch left is in quarantine', file=out)
    for row in answer.get('folders', []):
        print(f'  {row["folder"]}: {row["bytes"]} bytes'
              + (', its image only in the cloud' if row.get('where') == 'cloud' else '')
              + (f'; deleted {row["delete_at"]}' if row.get('delete_at') else ''), file=out)
        for file in row.get('files', []):
            print(f'    file {file["number"]:<5}{file.get("dsn") or file.get("name") or "-":<45}'
                  f'{file["blocks"]:>9} blocks' + ('' if file['complete'] else ' INCOMPLETE'),
                  file=out)
        if half:
            continue
        if row.get('why'):
            print(f'    It cannot come back: {row["why"]}', file=out)
            continue
        steps = row.get('zos') or {}
        if not alone:
            print('    In z/OS, first' + (' (the server\'s RMM agent does it too, after the order)'
                                          if answer.get('rmm_agent') else '') + ':', file=out)
            show_steps(steps, 'before', out)
            if not any(' DELETEDATASET ' in command for command in steps.get('after', [])):
                print('    If its file 1 is not the first data set of this folder, RMM has those '
                      'of a later use,\n    which have to go first: DELETEDATASET and ADDDATASET '
                      '(the guide, 6.3.1)', file=out)
        print(f'    Then: --folder {row["folder"]} --operator NAME'
              + (f' --newer-image {answer["image"]["sha256"]}'
                 if answer.get('written') and answer.get('image') else ''), file=out)
        show_after(steps, out)
    if answer.get('why'):
        print(f'  Not now: {answer["why"]}', file=out)
    print('  Nothing was changed', file=out)


def show_after(steps, out):
    if steps.get('after') or steps.get('by_hand'):
        print('    In z/OS, after it:', file=out)
        show_steps(steps, 'after', out)
    if any(' ADDDATASET ' in command for command in steps.get('after', [])):
        print('    DELETEDATASET: the name that LISTVOLUME gives for file 1.  ADDDATASET: every '
              'file, in this\n    order and with none left out, or RMM refuses the ones after it; '
              'dsn: a name not known here', file=out)
    if steps.get('by_hand'):
        print(f'    and {steps["by_hand"]} data sets more, whose whole name is not known here or '
              'that are in more volumes: catalog them by hand', file=out)


def quarantine(args, token, sender, out, err):
    """The two commands of design 188."""
    base = (args.url.rstrip('/') + '/api/v1/libraries/'
            + urllib.parse.quote(args.library, safe=''))
    if args.command == 'quarantine':
        status, answer = sender('GET', f'{base}/quarantine'
                                + (f'?volume={args.volume}' if args.volume else ''), token, None)
        done = show_quarantine
    elif args.folder is None:
        status, answer = sender('GET', f'{base}/volumes/{args.volume}/restore', token, None,
                                timeout=ROLLBACK_TIMEOUT)
        done = show_restore
    else:
        body = {'folder': args.folder}
        if args.newer_image is not None:
            body['newer_image'] = args.newer_image
        status, answer = sender('POST', f'{base}/volumes/{args.volume}/restore', token, body,
                                operator=args.operator, timeout=ROLLBACK_TIMEOUT)
        done = show_restored
    if not 200 <= status < 300:
        print(f'etape_standalone: refused ({status}): {answer.get("error", answer)}', file=err)
        if answer.get('newer_image'):
            print(f'etape_standalone: to accept it: --newer-image {answer["newer_image"]}', file=err)
        return 1
    done(answer, out)
    return 0


def show_restored(answer, out):
    print(f'Library {answer.get("library")}: {answer.get("volume")} is back from quarantine, '
          f'PRIVATE (what it was is in {answer.get("quarantine")})', file=out)
    if answer.get('where') == 'cloud':
        print('  Its image is in the cloud: the first mount brings it back', file=out)
    if not answer.get('standalone'):
        print('  Until RMM has it out of scratch the server refuses its scratch mounts'
              + ('; its RMM agent does it now' if answer.get('rmm_agent') else
                 f': RMM CHANGEVOLUME {answer.get("volume")} STATUS(USER) HOLD'), file=out)
    show_after(answer.get('zos') or {}, out)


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
    if row is None and library in answer.get('libraries_missing', ()):
        raise Refused(f'{library} is not in service: what it retains is not known until it is')
    if row is None or not (row.get('ledger') or {}).get('digest'):
        raise Refused(f'{volume} is not a retained volume of {library}')
    return row


def main(argv=None, sender=None, out=sys.stdout, err=sys.stderr):
    args = parse(argv)                      # usage errors exit 2 (argparse)
    try:
        token = read_token(token_path(args))
        sender = sender or api_sender(args, err)
        if args.command == 'rollback':
            return rollback(args, token, sender, out, err)
        if args.command in ('quarantine', 'restore'):
            return quarantine(args, token, sender, out, err)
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
            if row and row.get('retained') and answer.get('standalone') is False:
                row = dict(retained_row(sender, args.url, token, args.library, args.volume),
                           retained=True)
                if not args.operator:
                    show_replacement(row, out)
                    return 0
            elif args.cancel and answer.get('standalone') is not False:
                print(f'etape_standalone: {args.library} is stand-alone: its volumes are replaced '
                      'at once, there is no order to cancel', file=err)
                return 1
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
                      'released (' + ('rollback or ' if ledger.get('rollback') else '')
                      + ("RMM's flow replaces it)" if ledger.get('state') == 'DIRTY'
                         and not row.get('standalone') else 'replace it)'), file=err)
                return 1
            args.digest = ledger['digest']
        method, path, body = request_for(args)
        named = {'operator': args.operator} if getattr(args, 'operator', None) else {}
        status, answer = sender(method, args.url.rstrip('/') + path, token, body, **named)
    except Unconfigured as exc:
        print(f'etape_standalone: {exc}', file=err)
        return 2
    except Refused as exc:
        print(f'etape_standalone: {exc}', file=err)
        return 1
    if not 200 <= status < 300:
        back = answer.get('overwritten') if args.command == 'release' else None
        if back and answer.get('files'):
            show_returning(args.volume, answer, out)
        print(f'etape_standalone: refused ({status}): {answer.get("error", answer)}', file=err)
        if back:
            print(f'etape_standalone: to accept it: --overwritten-returns {back["from"]} '
                  '--operator NAME', file=err)
        return 1
    show(args.command, answer, out, getattr(args, 'state', None))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
