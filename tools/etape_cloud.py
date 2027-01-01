#!/usr/bin/env python3
"""The copies of the tapes in the cloud: the operator's orders.

    python tools/etape_cloud.py probe                   # does the store serve?
    python tools/etape_cloud.py status
    python tools/etape_cloud.py verify                  # every copy, one request each
    python tools/etape_cloud.py verify LIB3490 ET9001 --read
    python tools/etape_cloud.py recall-all [LIB3490]    # every tape back on the disk
    python tools/etape_cloud.py prune LIB3490           # which old copies may go
    python tools/etape_cloud.py prune LIB3490 --yes CODE                    # delete those
    python tools/etape_cloud.py rebuild LIB3490 --into /tapes/lib3490       # what it would take
    python tools/etape_cloud.py rebuild LIB3490 --into /tapes/lib3490 --yes
    python tools/etape_cloud.py rebuild LIB3490 ET9001 --into /tapes/lib3490 --yes

  probe      tries the bucket of the configuration with small objects under
             PREFIX/probe/, which it removes at the end: a whole object, one
             in parts, sums, ranges, lists, an upload given up, a delete, and
             each read by its version in a bucket that has them: what the
             server asks for.  Says which "checksum" to configure, which right
             the key does not have, and what a delete means in that bucket
             (versions, Object Lock).  Needs no server.
  status     what the server says of its copies (GET /api/v1/cloud).
  verify     each volume's current copy: its manifest, and its object's size
             and sum, asked of the store.  --read: the whole object read and
             compared with the volume's ledger.  Changes nothing.
  recall-all the tapes that are only in the cloud, back on the disk: first
             what they take against what is free (nothing is ordered if they
             do not fit), then the orders to the server, followed to the end.
             Do it before you take "cloud" out of the configuration or go
             back to an earlier version.
  prune      the old copies of a library, or of some volumes of it.  It lists
             them, and why each may go or stays.  A copy may go when the
             volume has a newer one that the store confirms at that moment, or
             when the volume was used again (scratch) and its quarantine
             folder is gone; the last copy that the bucket has of a volume,
             only in a list of that volume (or of a range that has it).
             The list ends with its code: --yes CODE deletes what that list
             offered and may still go, the manifest first, and nothing else.
             What the bucket has and this server does not know is shown, never
             deleted; and nothing is while the bucket shows that another
             server writes there.
  rebuild    a library, or some volumes of it, from the bucket, into a folder
             whose disk was lost: the ledger and the cloud state of each
             volume, from its newest copy.  Its image comes when it is
             mounted, or now with --images.  With the server stopped.  Says
             when each copy was made, and by whom: what was written later is
             not in it.  Unless the folder itself names those copies, nothing
             is written until you have seen them and say --yes; no blank tape
             is made either (--blank-scratch).
             A volume that has a ledger or an image there is left as it is.
             The scratch state comes from the bucket's library.json: a volume
             with data is never scratch, and one in doubt is not known.

A copy of this server's folder that is used somewhere else (restored for a
trial, a cloned machine) has the same identity and writes in the same place.
The newest copy of a tape may then be the other one's, and one that is old
here, the only one there.  With the same names they cannot always be told
apart: that is why prune and rebuild show first what they would take.  Give a
trial another "prefix" before its server starts.

--host NAME, or NAME:FOLDER as this tool writes it (prune, rebuild; as many
times as needed) says who wrote this server's copies.  prune takes those of
this machine and this folder, and of these names too; rebuild, only those of
these names, and without it nothing whose copies are of two.  A pair of
servers, a container, or a machine or a folder that was replaced have several
names: give them all.

The configuration is the server's (--config, else ETAPE_CONFIG).  status and
recall-all ask the management API (--url), with the token file of
--token-file or the one beside the primary library.  One with TLS is
verified against the system's CAs, or --cafile; --insecure-loopback does not
verify the certificate of a loopback address (this machine, or inside the
server's container).  http, only to a loopback address.  No secret is shown.
Plain standard library.  Exit status: 0 done; 1 refused, something is not
right, or the server or the store does not answer; 2 usage.
"""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
from types import SimpleNamespace
import urllib.parse
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'python_server'), str(ROOT / 'tools')]

import per_drive_cloudmanifest as cm  # noqa: E402
import per_drive_cloudstate as cloudstate  # noqa: E402
import per_drive_fence as fence  # noqa: E402
import per_drive_reading as reading  # noqa: E402
import per_drive_s3 as s3  # noqa: E402
import per_drive_standalone as standalone  # noqa: E402
import tape_init  # noqa: E402
from etape_health import add_tls_options  # noqa: E402
from etape_standalone import (DEFAULT_URL, Refused, Unconfigured, api_sender, read_token,  # noqa: E402
                              token_path)
from per_drive_cloudconfig import CredentialSource, cloud_configuration  # noqa: E402
from per_drive_bounded import ended_within  # noqa: E402
from per_drive_config import (_read, expand_volumes, library_names,  # noqa: E402
                              load_server_configuration)
from per_drive_diskspace import size_text  # noqa: E402
from per_drive_durability import (Ledger, RecoveryRequired, _compute_evidence, canonical,  # noqa: E402
                                  replace_file, sync_directory)
from per_drive_ha import LeaseHeld, check_unleased  # noqa: E402
from per_drive_layout import ledger_path, state_dir, state_path  # noqa: E402
from per_drive_fileowner import as_root, give_back, no_folder, tool_owner  # noqa: E402
from per_drive_owner import Claim, Taken  # noqa: E402
from per_drive_ownership import FolderLock  # noqa: E402
from per_drive_process import apply_umask  # noqa: E402
from per_drive_replacement import QUARANTINE  # noqa: E402
from per_drive_retained import publish, read as read_entries  # noqa: E402
from per_drive_scratchsync import FILE as SCRATCH_FILE, PRIVATE, SCRATCH, _valid  # noqa: E402
from per_drive_storage import NETWORK, StorageRefused, describe, settle  # noqa: E402
from per_drive_storeid import FILE as STORE_FILE  # noqa: E402
from per_drive_times import QUARANTINED, entry_epoch, epoch, utc_stamp  # noqa: E402

PART = 5 << 20                  # the smallest part a store takes, but the last
WORKERS = 8                     # requests at once
LOOK = 5.0                      # seconds between two looks at the recalls
IDLE_LOOKS = 3                  # with nothing in course: what is left has failed
DEAF_LOOKS = 12                 # the API may not answer for a while
OLD = 60                        # seconds: what it says of a folder that does not answer
ANSWER = 5.0                    # seconds for a folder to say whether it is another one
VOLSER = re.compile('[A-Z0-9]{6}')
STORE_ID = re.compile('[0-9A-F]{32}')
CODE = re.compile('[0-9A-F]{8}')
LIST_FILE = '.etape-prune'      # in etape-state: what the last list of prune offered
REBUILD_NOTE = 'the server says COPY IN THE CLOUD: REBUILD {0} of it'


def plain(text, limit=200):
    """What the bucket or the server says, for a terminal: one bounded line."""
    return ''.join(c if 32 <= ord(c) <= 126 else ' ' for c in str(text))[:limit].strip()


def key_text(key):
    """A key, whole: at most 1024 bytes."""
    return plain(key, 1024)


def size(count):
    return 'unknown' if count is None else size_text(count)


def ranges(volumes):
    """VOLSERs as the configuration writes them: 'ET9000-ET9149 ET9200'."""
    out = []
    for volume in sorted(volumes):
        head = volume.rstrip('0123456789')
        tail = volume[len(head):]
        if out and tail and out[-1][2:] == (head, len(tail), int(tail) - 1):
            out[-1] = (out[-1][0], volume, head, len(tail), int(tail))
        else:
            out.append((volume, volume, head, len(tail), int(tail) if tail else None))
    return ' '.join(first if first == last else f'{first}-{last}' for first, last, *_ in out)


def parse(argv=None):
    parser = argparse.ArgumentParser(prog='etape_cloud.py', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--config', default=os.environ.get('ETAPE_CONFIG') or None,
                        help="the server's configuration (default: ETAPE_CONFIG)")
    parser.add_argument('--url', default=DEFAULT_URL,
                        help=f'the management API (default {DEFAULT_URL})')
    parser.add_argument('--token-file', type=Path, default=None,
                        help='the API token file (default: the one beside the primary library)')
    add_tls_options(parser)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('probe', help='does the store serve, and how to configure it')
    commands.add_parser('status', help='what the server says of its copies')
    verify = commands.add_parser('verify', help='each current copy, asked of the store')
    verify.add_argument('library', nargs='?')
    verify.add_argument('volumes', nargs='*', metavar='VOLSER')
    verify.add_argument('--read', action='store_true', help='read each object whole')
    recall = commands.add_parser('recall-all', help='the tapes only in the cloud, back on the disk')
    recall.add_argument('library', nargs='?')
    prune = commands.add_parser('prune', help='the old copies of a library')
    prune.add_argument('library')
    prune.add_argument('volumes', nargs='*', metavar='VOLSER',
                       help='only those of these volumes, or ranges (ET9000-ET9149)')
    prune.add_argument('--yes', nargs='?', const='', type=str.upper, metavar='CODE',
                       help='delete what the list that gave this code offered')
    rebuild = commands.add_parser('rebuild', help='a library, or volumes of it, from the bucket')
    rebuild.add_argument('library')
    rebuild.add_argument('volumes', nargs='*', metavar='VOLSER')
    rebuild.add_argument('--into', required=True, type=Path, metavar='FOLDER',
                         help="the library's folder (tape_directory), which must exist")
    rebuild.add_argument('--yes', action='store_true',
                         help='the copies it shows are of this server: build them')
    rebuild.add_argument('--images', action='store_true', help='bring the images now')
    rebuild.add_argument('--blank-scratch', action='store_true',
                         help='a blank tape, SCRATCH again, for each volume that was SCRATCH in '
                              'the last library.json and of which nothing is in the bucket nor in '
                              'the folder')
    rebuild.add_argument('--store', metavar='ID', type=str.upper,
                         help='the store identity of the copies, when the bucket has several')
    rebuild.add_argument('--copy', metavar='NAME',
                         help='for one VOLSER: this copy of it, by the start of its name '
                              '(GENERATION-SHA256), whatever the others say')
    for command in (prune, rebuild):
        command.add_argument('--host', action='append', metavar='NAME[:FOLDER]',
                             help='a machine that wrote copies of this server')
    args = parser.parse_args(argv)
    if getattr(args, 'library', None):
        args.library = args.library.upper()
    args.volumes = [volume.upper() for volume in getattr(args, 'volumes', ())]
    if args.command == 'prune':
        if args.yes and not CODE.fullmatch(args.yes):
            parser.error(f'--yes takes the code that the list gives, not {args.yes}')
        try:
            args.volumes = expand_volumes(args.volumes, allow_empty=True)
        except ValueError as exc:
            parser.error(str(exc))
    bad = [volume for volume in args.volumes if not VOLSER.fullmatch(volume)]
    if bad:
        parser.error(f'{bad[0]} is not a VOLSER (six of A-Z 0-9)')
    args.host = [plain(name, 1024) for name in getattr(args, 'host', None) or ()]
    if args.command == 'rebuild':
        if args.store is not None and not STORE_ID.fullmatch(args.store):
            parser.error('--store is 32 hex digits')
        if args.copy is not None and (len(args.volumes) != 1
                                      or not re.fullmatch('[0-9]{10}(-[0-9a-f]*)?', args.copy)):
            parser.error('--copy is GENERATION or GENERATION-SHA256, of one VOLSER')
    return args


# -- the configuration, the API and the store ------------------------------------------------

def _reason(exc):
    if isinstance(exc, OSError):
        return exc.strerror or type(exc).__name__
    return str(exc)


def _configured(args, load):
    if not args.config:
        raise Unconfigured("no configuration: give --config FILE (the server's), or set "
                           'ETAPE_CONFIG')
    try:
        return load(Path(args.config))
    except (OSError, ValueError) as exc:
        raise Unconfigured(f'{args.config}: {_reason(exc)}') from None


def configuration(args, folders=None):
    """(the ServerConfiguration, the libraries asked for).  folders(names of
    all): those whose folder is looked at, by default the ones asked for.  One
    that does not answer stops no order that has nothing to do in it."""
    def load(path):
        names = library_names(_read(path))
        looked = (folders(names) if folders is not None else
                  [args.library] if args.library else names)
        return load_server_configuration(path, missing=[name for name in names
                                                        if name not in looked])
    config = _configured(args, load)
    if not getattr(args, 'library', None):
        return config, list(config.libraries)
    library = config.library_named(args.library)
    if library is None:
        raise Unconfigured(f'{args.library} is not a library of {args.config}')
    return config, [library]


def bare_configuration(args):
    """(the file's own content, its CloudConfiguration): the folders of the
    libraries are not looked at, for one may be lost."""
    def load(path):
        data = _read(path)
        libraries = data.get('libraries') if isinstance(data, dict) else None
        if not isinstance(libraries, list) or not all(isinstance(one, dict) for one in libraries):
            raise ValueError('it is not the configuration of a server')
        return data, cloud_configuration(data.get('cloud'), path.resolve().parent)
    data, settings = _configured(args, load)
    return data, with_cloud(args, settings)


def with_cloud(args, settings):
    if settings is None:
        raise Unconfigured(f'{args.config} has no "cloud"')
    return settings


def open_client(settings, **more):
    return s3.S3Client(settings, CredentialSource(settings.credentials_file), **more)


class Api:
    """The running server's management API."""

    def __init__(self, args, sender, err):
        self.base = args.url.rstrip('/') + '/api/v1'
        self.token = read_token(token_path(args))
        self.sender = sender or api_sender(args, err)

    def get(self, path):
        status, answer = self.sender('GET', self.base + path, self.token, None)
        if not 200 <= status < 300:
            raise Refused(f'refused ({status}): {plain(answer.get("error", answer))}')
        return answer

    def order(self, library, volume, order):
        """(accepted, the answer's text)."""
        status, answer = self.sender('POST', self.base + f'{of_library(library)}/volumes/{volume}/'
                                     + order, self.token, {})
        if status in (401, 403):
            raise Refused(f'refused ({status}): {plain(answer.get("error", answer))}')
        return 200 <= status < 300, plain(answer.get('error', answer))

    def volumes(self, library):
        """{volume: its place} of a library."""
        return {row['volume']: row.get('place')
                for row in self.get(f'{of_library(library)}/volumes')['volumes']}


def of_library(name):
    return '/libraries/' + urllib.parse.quote(name, safe='')


def each(client, do, items, workers=WORKERS):
    """(item, do(item)) of each, in their order, several at once.  What ends
    it ends the requests in course too."""
    with ThreadPoolExecutor(workers, thread_name_prefix='etape-cloud') as pool:
        try:
            yield from zip(items, pool.map(do, items))
        except BaseException:
            client.close()
            raise


def whole_sum(sha256):
    """The sum a store keeps of an object that was not made of parts."""
    return base64.b64encode(bytes.fromhex(sha256)).decode('ascii')


def read_manifest(client, settings, key, length=None):
    """The manifest at a key.  ManifestError: it is not one, or not its own
    key's; CloudRefused: it is not there."""
    if length is None:
        length = client.head(key).size
    if length > cm.MANIFEST_LIMIT:
        raise cm.ManifestError(f'it has {length} bytes')
    return cm.parse(b''.join(client.get(key, 0, length)), settings.prefix, key)


def writer(manifest):
    """Who wrote a copy, as --host takes it: the machine and its folder."""
    folder = manifest['folder']
    return plain(manifest['host'] + ('' if folder is None else f':{folder}'), 1024)


def wrote(manifest, hosts):
    """Whether --host's names have who wrote it: a machine, with any folder
    of it, or one folder of a machine."""
    return plain(manifest['host'], 1024) in hosts or writer(manifest) in hosts


def difference(head, image, checksum=None):
    """Why an object, by its head, is not this image; None when nothing says
    so.  checksum: what the manifest says the store keeps of it."""
    if head.size != image['size']:
        return f'its object has {head.size} bytes, not {image["size"]}'
    if head.checksum:
        wanted = (whole_sum(image['sha256']) if '-' not in head.checksum else checksum)
        # Copied by the store, an object may be made of other parts: its
        # sum of sums is then another, and says nothing.
        if (wanted and wanted != head.checksum
                and wanted.partition('-')[2] == head.checksum.partition('-')[2]):
            return 'the sum that the store keeps of its object is not its own'
    if head.archived:
        return f'its object is archived ({plain(head.storage_class)}): it cannot be read now'
    return None


def read_whole(client, key, image, version_id, stream=None):
    """Why the bytes of an object are not those of its image, or None; to
    `stream` as they come."""
    digest = hashlib.sha256()
    for piece in client.get(key, 0, image['size'], version_id):
        digest.update(piece)
        if stream is not None:
            stream.write(piece)
    if digest.hexdigest() != image['sha256']:
        return 'its bytes are not those of its image: the SHA-256 is another'
    return None


def fault(client, settings, copy, read=False):
    """Why a copy of a state file could not be used, or None."""
    image = copy['image']
    try:
        manifest = read_manifest(client, settings, copy['manifest'])
    except (cm.ManifestError, s3.CloudRefused) as exc:
        return f'its manifest, without which nothing is built again: {plain(exc)}'
    if (manifest['key'], manifest['image']) != (copy['key'], image):
        return 'its manifest is of another copy'
    version_id = copy['version_id']
    try:
        try:
            head = client.head(copy['key'], version_id)
        except s3.CloudRefused as exc:
            if version_id is None or exc.code not in s3.NOT_THERE:
                raise
            # In a bucket copied from another, the versions are others: the
            # server too brings the one that is there.
            version_id, head = None, client.head(copy['key'])
        return (difference(head, image, manifest['checksum'])
                or (read_whole(client, copy['key'], image, version_id) if read else None))
    except s3.CloudRefused as exc:
        return f'its object cannot be read: {plain(exc)}'


# -- status ---------------------------------------------------------------------------------

def error_text(error):
    return (f'{plain(error.get("code"))}: {plain(error.get("text"))} (since {error.get("since")}, '
            f'last at {error.get("at")})')


def show_library(name, row, out):
    print(f'Library {name}: {row["state"]}; ' + (
        f'copied {row["copy_after_minutes"]:g} min after the last use' if row.get('copy') else
        'its tapes are not copied'), file=out)
    places = row['places']
    if (row.get('places_age') or 0) > OLD:
        print(f'  Its folder does not answer: what follows is of {row["places_age"]} seconds ago',
              file=out)
    if None in places.values():
        print('  Where its tapes are is not known yet: its folder has not answered in time',
              file=out)
    else:
        print(f'  {places["disk"]} volumes on disk without a current copy, {places["both"]} on '
              f'disk and in the cloud, {places["cloud"]} only in the cloud, {places["missing"]} '
              'missing', file=out)
        print(f'  In the cloud: {size(row["cloud_bytes"])}, {size(row["cloud_only_bytes"])} of '
              'them only there', file=out)
    if row.get('oldest'):
        print(f'  Waiting for its copy the longest: {row["oldest"]["volume"]}, since '
              f'{row["oldest"]["since"]}', file=out)
    evict = row.get('evict')
    if evict:
        print(f'  Tapes leave the disk from {evict["start_percent"]:g} % used down to '
              f'{evict["stop_percent"]:g} %, {evict["min_age_hours"]:g} h after their last use',
              file=out)
    if row.get('last_error'):
        print(f'  Last error: {error_text(row["last_error"])}', file=out)
    check = row.get('check')
    if check:
        print(f'  The bucket, looked at on {check["at"]}: {check["unknown"]} objects of no copy '
              'here', file=out)
        for what in ('missing', 'archived'):
            if check[what]:
                print(f'  ONLY IN THE CLOUD, AND ITS OBJECT IS {what.upper()}: '
                      f'{ranges(check[what])}', file=out)


def status(args, out, sender, err, **_):
    view = Api(args, sender, err).get('/cloud')
    if view['configured']:
        print(f'{view["endpoint"]}, bucket {view["bucket"]}, prefix {view["prefix"] or "(none)"} '
              f'({view["region"]}, {view["storage_class"]}): {view["state"]}', file=out)
    else:
        print('This server has no "cloud" configured', file=out)
    if view.get('paused'):
        print(f'THE COPIES ARE STOPPED, by {plain(view["paused_by"])} at {view["paused_at"]}',
              file=out)
    if view.get('last_error'):
        print(f'Last error: {error_text(view["last_error"])}', file=out)
    for name in sorted(view['libraries']):
        show_library(name, view['libraries'][name], out)
    for row in view['transfers']:
        print(f'In course: {row["kind"]} {row["library"]} {row["volume"]}, {size(row["bytes"])} of '
              f'{size(row["size"])}, since {row["started"]}, attempt {row["attempt"]}', file=out)
    total = view['queue_total']
    if total['copy'] or total['recall']:
        print(f'Waiting: {total["copy"]} copies, {total["recall"]} recalls', file=out)
    for row in view['queue']:
        print(f'  {row["position"]} {row["kind"]} {row["library"]} {row["volume"]} since '
              f'{row["since"]}' + (f', attempts {row["attempts"]}, next at {row["next"]}'
                                  if row.get('attempts') else '')
              + (f': {plain(row["last_error"]["code"])}' if row.get('last_error') else ''),
              file=out)
    return 0


# -- probe ----------------------------------------------------------------------------------

class WrongSum(s3.S3Client):
    """Says of each body the sum of another: a store that checks refuses it."""

    def _sum_header(self, digest):
        return super()._sum_header(hashlib.sha256(b'another body'))


class Probe:
    def __init__(self, settings, out):
        self.settings, self.out = settings, out
        self.base = f'{settings.prefix}probe/{uuid.uuid4().hex}/'
        self.sums = open_client(replace(settings, checksum='sha256'))
        self.bare = open_client(replace(settings, checksum='none'))
        self.wrong = WrongSum(replace(settings, checksum='sha256'),
                              CredentialSource(settings.credentials_file), attempts=1)
        self.written, self.uploads = [], []     # what is to be removed
        self.problems, self.versioned = 0, False

    @staticmethod
    def answered(exc):
        """The store's own refusal says what it does; no answer, nothing."""
        if not exc.status:
            raise exc

    def say(self, word, text):
        print(f'{word:<5}{text}', file=self.out)

    def step(self, what, do, needed=True):
        """What do() gives; None when the store refused it."""
        try:
            return do()
        except s3.CloudError as exc:
            self.answered(exc)
            self.say('BAD' if needed else 'NOTE', f'{what}: {plain(exc)}')
        self.problems += needed
        return None

    def expect(self, what, good, otherwise):
        self.say('OK' if good else 'BAD', what if good else f'{what}: {otherwise}')
        self.problems += not good
        return good

    def put(self, client, name, body):
        key = self.base + name
        stored = client.put(key, body)
        self.written.append((key, stored.version_id))
        return key, stored

    def run(self):
        """Whether the sums serve, or None when nothing does."""
        body, began = os.urandom(1000), time.time()
        small = self.step('a small object', lambda: self.put(self.bare, 'small', body))
        if small is None:
            return None
        key, stored = small
        head = self.step('its head', lambda: self.bare.head(key))
        if head is not None:
            self.expect('a small object is stored', head.size == len(body),
                        f'its head says {head.size} bytes')
            self.expect(f'storage class {self.settings.storage_class}',
                        head.storage_class == self.settings.storage_class and not head.archived,
                        f'the store keeps it as {plain(head.storage_class)}')
        if stored.version_id is not None:       # how the server asks for each copy
            head = self.step('its head by its version (the key must be able to read the versions '
                             'of the objects)', lambda: self.bare.head(key, stored.version_id))
            if head is not None:
                self.expect('its head by its version is right', head.size == len(body),
                            f'it says {head.size} bytes')
        got = self.step('a small object read', lambda: b''.join(self.bare.get(key, 0, len(body))))
        if got is not None:
            self.expect('a small object is read whole', got == body, 'the bytes are others')
        self.again()
        sums = self.whole_sums(body)
        joined = self.parts(sums)
        self.given_up()
        self.listed(key, began, {key: len(body), **({joined[0]: joined[1]} if joined else {})})
        self.deleted(key, stored.version_id)
        return sums and joined is not None and joined[2]

    def again(self):
        """library.json is written over itself."""
        def twice():
            self.put(self.bare, 'again', b'first')
            key, stored = self.put(self.bare, 'again', b'second')
            return b''.join(self.bare.get(key, 0, 6))
        got = self.step('an object written again', twice)
        if got is not None:
            self.expect('an object is written again', got == b'second', 'the first one is read')

    def whole_sums(self, body):
        """Whether the store checks a SHA-256 and gives it back."""
        try:
            key, stored = self.put(self.sums, 'sum', body)
            kept = self.sums.head(key, stored.version_id).checksum
        except s3.CloudError as exc:
            self.answered(exc)
            self.say('NOTE', f'an object with its SHA-256: {plain(exc)}')
            return False
        if kept != whole_sum(hashlib.sha256(body).hexdigest()):
            self.say('NOTE', 'an object with its SHA-256: the store does not give it back')
            return False
        try:
            self.put(self.wrong, 'wrong', body)
        except s3.CloudError as exc:
            self.answered(exc)
            if exc.status == 400:
                self.say('OK', f'a wrong SHA-256 is refused ({plain(exc.code)})')
                return True
            self.say('NOTE', f'an object with a wrong SHA-256: {plain(exc)}')
            return False
        self.say('NOTE', 'an object with a wrong SHA-256 is taken: the store does not check it')
        return False

    def parts(self, sums):
        """(the key, the size, whether its sum of sums is right) of an
        object in parts, or None."""
        client, key = self.sums if sums else self.bare, self.base + 'parts'
        bodies = [os.urandom(PART), os.urandom(4000)]
        upload = self.step('an upload in parts', lambda: client.create_upload(key))
        if upload is None:
            return None
        self.uploads.append((key, upload))
        seen = self.step('the list of uploads', lambda: {one.upload_id for one in
                                                         client.list_uploads(self.base)}, False)
        if seen is not None:
            self.expect('an upload in course is in the list', upload in seen, 'it is not')

        def join():
            parts = [client.put_part(key, upload, number, body)
                     for number, body in enumerate(bodies, start=1)]
            stored = client.complete_upload(key, upload, parts)
            self.uploads.remove((key, upload))
            self.written.append((key, stored.version_id))
            return parts, stored.version_id, client.head(key, stored.version_id)
        joined = self.step('an object in parts', join)
        if joined is None:
            return None
        parts, version_id, head = joined
        whole = b''.join(bodies)
        self.expect('an object of two parts, one of 5 MiB, is stored', head.size == len(whole),
                    f'its head says {head.size} bytes')
        right = sums and head.checksum == s3.composite_sha256([part.sha256 for part in parts])
        if sums:
            self.say('OK' if right else 'NOTE', 'the sum of its parts '
                     + ('is given back' if right else 'is not given back'))
        at, length = PART - 1500, 3000
        got = self.step('a range', lambda: b''.join(client.get(key, at, length, version_id)))
        if got is not None:
            self.expect('a range across its parts is right', got == whole[at:at + length],
                        'the bytes are others')
        return key, len(whole), right

    def given_up(self):
        key = self.base + 'given-up'

        def give_up():
            upload = self.bare.create_upload(key)
            self.uploads.append((key, upload))
            self.bare.put_part(key, upload, 1, b'part')
            self.bare.abort_upload(key, upload)
            self.uploads.remove((key, upload))
            return upload
        upload = self.step('an upload given up', give_up)
        left = upload and self.step('the list of uploads', lambda: {
            one.upload_id for one in self.bare.list_uploads(self.base)}, False)
        if left is not None and upload:
            self.expect('an upload given up is gone', upload not in left, 'it is still in the list')

    def listed(self, key, began, sizes):
        found = self.step('a list', lambda: {one.key: one for one in self.bare.list(self.base)})
        if found is None:
            return
        self.expect('the list has what was stored',
                    all(name in found and found[name].size == length
                        for name, length in sizes.items()), 'an object or its size is not in it')
        at = epoch((found[key].modified or '')[:19] + 'Z') if key in found else None
        if at is None:
            self.say('NOTE', 'the clock of the store is not known')
        elif abs(at - began) > 60:
            self.say('NOTE', f'the clock of the store is {at - began:+.0f} s from this '
                     "system's: check this one (a copy is dated with it)")
        else:
            self.say('OK', "the store's clock and this system's agree")

    def deleted(self, key, version_id):
        """What a delete does, and what the bucket is for that."""
        versions = self.step('the versions of the bucket', self.bare.bucket_versioning, False)
        self.versioned = version_id is not None or versions in ('Enabled', 'Suspended')
        marked = self.step('a delete', lambda: self.bare.delete(key), False)
        if marked is None:
            self.say('NOTE', 'prune will not be able to delete old copies')
            return

        def there(version=None):
            try:
                self.bare.head(key, version)
            except s3.CloudRefused:
                return False
            return True
        gone = self.step('a head after a delete', lambda: not there(), False)
        if gone is not None:
            self.expect('a deleted object is not there', gone, 'it still is')
        if version_id is None:
            self.written.remove((key, None))
        elif self.step('a deleted version', lambda: there(version_id), False):
            self.say('OK', 'its version is still there after the delete, which only put a mark')

    def clean(self):
        """Remove what is left of it, and what an answer that was lost hid."""
        kept, last = [], None

        def remove(name, do):
            nonlocal last
            try:
                if last is None or last.status:     # not again with nobody there
                    do()
                    return
            except s3.CloudError as exc:
                last = exc
            kept.append(name)
        for key, upload in self.uploads:
            remove(f'{key} (upload {plain(upload)})', lambda: self.bare.abort_upload(key, upload))
        for key, version in self.written:
            remove(key + (f' (version {plain(version)})' if version else ''),
                   lambda: self.bare.delete(key, version))
        try:
            if last is None:
                for entry in list(self.bare.list(self.base)):
                    remove(key_text(entry.key), lambda: self.bare.delete(entry.key))
                for one in list(self.bare.list_uploads(self.base)):
                    remove(key_text(one.key),
                           lambda: self.bare.abort_upload(one.key, one.upload_id))
        except s3.CloudError:
            pass                                    # it was said when it was tried
        if kept:
            print(f'Not removed: {" ".join(kept)}\n  ({plain(last)}).  '
                  + ('Object Lock, or a key that may not delete versions: nobody deletes a copy '
                     'before its\n  retention ends.' if self.versioned and last.status == 403 else
                     'Remove them by hand.'), file=self.out)

    def close(self):
        for client in (self.sums, self.bare, self.wrong):
            client.close()


def probe(args, out, **_):
    _, settings = bare_configuration(args)
    print(f'{settings.endpoint}, bucket {settings.bucket}, prefix '
          f'{settings.prefix or "(none)"}', file=out)
    trial, sums = Probe(settings, out), None
    try:
        sums = trial.run()
    finally:
        try:
            trial.clean()
        finally:
            trial.close()
    if trial.versioned:
        print('The bucket keeps versions: a delete only puts a mark.  A pruned copy can still be '
              "read, and is\npaid for, until a rule of the bucket's removes the versions that are "
              'not the last one.', file=out)
    elif sums is not None:
        print('The bucket keeps no versions: a pruned copy is gone for good.', file=out)
    if trial.problems or sums is None:
        print('DO NOT USE IT for the copies as it is configured', file=out)
        return 1
    wanted = 'sha256' if sums else 'none'
    print(f'It can hold the copies, with "checksum": "{wanted}"'
          + ('' if sums else ' (each copy is then read back whole before its tape leaves the '
                             'disk)'), file=out)
    if wanted != settings.checksum:
        print(f'  The configuration says "{settings.checksum}": change it', file=out)
        return 0 if sums else 1
    return 0


# -- verify ---------------------------------------------------------------------------------

def look_at(client, settings, directory, volume, read=False):
    """(what, text) of a volume's copy: 'good'; 'none', it has none; 'old',
    the volume was written since; 'elsewhere', in another bucket; 'bad'."""
    while True:
        state = cloudstate.read(directory, volume)
        copy = None if state is None else state['copy']
        if copy is None:
            return 'none', None
        try:
            ledger = Ledger(directory, volume)
        except RecoveryRequired:
            ledger = None
        latest = ledger.latest if ledger is not None else None
        on_disk = not reading.absent(Path(directory) / f'{volume}.aws')
        only = '' if on_disk else '; ITS IMAGE IS NOT ON THE DISK'
        if (copy['endpoint'], copy['bucket']) != (settings.endpoint, settings.bucket):
            return 'elsewhere', (f'its copy is in bucket {plain(copy["bucket"])} of '
                                 f'{plain(copy["endpoint"])}, not in the one configured{only}')
        if latest is not None and not cloudstate.is_current(state, latest['image']):
            if on_disk:
                return 'old', None
            return 'bad', f'its copy, of {copy["at"]}, is not of its last image{only}'
        text = fault(client, settings, copy, read)
        if cloudstate.read(directory, volume) != state:
            continue                            # the server copied it again meanwhile
        if text is not None:
            return 'bad', text + only
        return 'good', None if latest is not None else (
            f'its copy of {copy["at"]} is good, and it has no valid ledger: '
            + REBUILD_NOTE.format(volume))


def verify(args, out, **_):
    config, libraries = configuration(args)
    settings = with_cloud(args, config.cloud)
    client, bad = open_client(settings), 0
    try:
        for library in libraries:
            directory = library.tape_directory
            have = cloudstate.volumes(directory)
            volumes = args.volumes or sorted(have)
            counts = dict.fromkeys(('good', 'none', 'old', 'elsewhere', 'bad'), 0)
            results = each(client, lambda volume: look_at(client, settings, directory, volume,
                                                          args.read),
                           volumes, settings.transfers if args.read else WORKERS)
            for volume, (what, text) in results:
                counts[what] += 1
                if text is not None:
                    print(f'{"BAD " if what in ("bad", "elsewhere") else "NOTE"} {library.name} '
                          f'{volume}: {text}', file=out)
                elif args.volumes:
                    print(f'{library.name} {volume}: ' + {
                        'good': 'its copy is good' + (', read whole' if args.read else ''),
                        'none': 'it has no copy',
                        'old': 'written since its last copy: the server makes another'}[what],
                        file=out)
            bad += counts['bad'] + counts['elsewhere']
            print(f'Library {library.name}: {counts["good"]} good copies'
                  + (', read whole' if args.read else '') + f'; {counts["bad"]} bad; '
                  f'{counts["elsewhere"]} in another bucket; {counts["old"]} of volumes written '
                  'since', file=out)
    finally:
        client.close()
    return 1 if bad else 0


# -- recall-all -----------------------------------------------------------------------------

def room(libraries, needs):
    """The reasons why these bytes, {library: bytes}, do not go on the disks."""
    disks, reasons = {}, []
    for library in libraries:
        directory = library.tape_directory
        device = os.stat(directory).st_dev or str(directory)
        disks.setdefault(device, []).append(library)
    for shared in disks.values():
        need = sum(needs.get(library.name, 0) for library in shared)
        if not need:
            continue
        usage = shutil.disk_usage(shared[0].tape_directory)
        # As the server's own recall: the critical percent stays free.
        critical = min(library.disk_space.critical_percent for library in shared)
        spare = usage.free - round(usage.total * (100 - critical) / 100)
        where = f'{shared[0].tape_directory} ({", ".join(library.name for library in shared)})'
        if need > spare:
            reasons.append(f'{where}: {size(need)} to bring, and {size(max(spare, 0))} can be used '
                           f'({size(usage.free)} free, less what stays free: {100 - critical:g} %)')
        used = 100 * (usage.total - usage.free + need) / usage.total
        for library in shared:
            evict = library.cloud.evict if library.cloud is not None else None
            if evict is not None and needs.get(library.name) and used >= evict.start_percent:
                reasons.append(f'{library.name}: with them the disk is {used:.0f} % used, and its '
                               f'"evict" sends tapes away from {evict.start_percent:g} %: take '
                               '"evict" out of its "cloud" and restart the server first')
    return reasons


def recall_all(args, out, sender, wait, err, **_):
    # The server knows which libraries are there: no folder is looked at before.
    config, libraries = configuration(args, folders=lambda names: ())
    api = Api(args, sender, err)
    # Those that are not in service are not in the view of the cloud: what only
    # the bucket has of them would be passed over.
    out_of = set(api.get('/status')['libraries_missing'])
    lost = [library.name for library in libraries if library.name in out_of]
    if lost:
        raise Refused(f'not in service now, so what is only in the cloud of it is not known: '
                      f'{" ".join(lost)}.  Wait until its folder is back (the server\'s status says '
                      'why it is not)'
                      + ('' if args.library else ', or name the other libraries one by one'))
    view = api.get('/cloud')['libraries']
    others = sorted(name for name in view if config.library_named(name) is None)
    if others and args.library is None:
        raise Refused(f'the server has libraries that {args.config} does not: {" ".join(others)}')
    libraries = [library for library in libraries if library.name in view]
    wanted = {}
    for library in libraries:
        places = api.volumes(library.name)
        wanted[library.name] = [volume for volume in sorted(places)
                                if places[volume] == cloudstate.CLOUD]
        # A place or a count that is null is one that could not be looked at;
        # one that is old may be another by now.
        there = view[library.name]['places']['cloud']
        if (there is None or None in places.values()
                or (view[library.name].get('places_age') or 0) > OLD
                or len(wanted[library.name]) < there):
            raise Refused(f'the server does not know now where every volume of {library.name} is: '
                          'ask it again')
    needs = {name: view[name]['cloud_only_bytes'] for name in wanted if wanted[name]}
    if None in needs.values():
        raise Refused('the server does not know yet how much there is in the cloud: ask it later')
    for library in libraries:
        missing = view[library.name]['places']['missing']
        if missing:
            print(f'NOTE: library {library.name} has {missing} volumes that are neither on the '
                  'disk nor, whole, in the cloud: no recall brings them', file=out)
    if not needs:
        print('No volume is only in the cloud', file=out)
        return 0
    for name in needs:
        print(f'Library {name}: {len(wanted[name])} volumes only in the cloud, '
              f'{size(needs[name])}', file=out)
    reasons = room(libraries, needs)
    if reasons:
        for text in reasons:
            print(f'NO ROOM: {text}', file=out)
        print('Nothing was ordered', file=out)
        return 1
    said = {}                                       # (library, volume): why it was not taken
    for name in needs:
        for volume in wanted[name]:
            taken, text = api.order(name, volume, 'recall')
            if not taken:
                said[name, volume] = text
    try:
        left = follow(api, {(name, volume) for name in needs for volume in wanted[name]}, said,
                      out, wait)
    except KeyboardInterrupt:
        print('The server goes on with the recalls: run it again to follow them', file=out)
        raise
    # The disk has the last word: the API's places may be a little older.
    folders = {library.name: library.tape_directory for library in libraries}
    left = {(name, volume) for name, volume in left
            if not (folders[name] / f'{volume}.aws').exists()}
    for name, volume in sorted(left):
        print(f'NOT BACK: {name} {volume}: '
              + said.get((name, volume), 'no reason was given' if volume in wanted[name] else
                         'it left the disk meanwhile'), file=out)
    if left:
        print(f'{len(left)} volumes are still not on the disk: do not take "cloud" out', file=out)
        return 1
    print(f'Every volume of {", ".join(sorted(needs))} is on the disk', file=out)
    return 0


def follow(api, left, said, out, wait):
    """Until each volume of these libraries is on the disk, or nothing goes
    on with those that are not, which it gives.  said: gets the last error of
    each."""
    names = {name for name, _ in left}
    idle, deaf, shown = 0, 0, None
    while True:
        try:
            view = api.get('/cloud')
            places = {name: api.volumes(name) for name in names}
            deaf = 0
        except Refused:
            deaf += 1
            if deaf >= DEAF_LOOKS:
                raise
            wait(LOOK)
            continue
        # Those that left the disk since, too.
        left = ({(name, volume) for name, volume in left if places[name].get(volume)
                 not in (cloudstate.DISK, cloudstate.BOTH)}
                | {(name, volume) for name, found in places.items()
                   for volume, place in found.items() if place == cloudstate.CLOUD})
        rows = [row for row in view['transfers'] + view['queue'] if row['kind'] == 'recall']
        for row in rows:
            if row.get('last_error'):
                said[row['library'], row['volume']] = (f'{plain(row["last_error"]["code"])}: '
                                                       f'{plain(row["last_error"]["text"])}')
        if shown != len(left):
            shown = len(left)
            print(f'{shown} volumes to come back' if shown else 'All of them are back', file=out)
        # The queue's list is of its first ones: with more, all may be in it.
        more = view['queue_total']['recall'] > sum(row['kind'] == 'recall' for row in view['queue'])
        going = more or left & {(row['library'], row['volume']) for row in rows}
        idle = 0 if going else idle + 1
        if not left or idle >= IDLE_LOOKS:
            return left
        wait(LOOK)


# -- the bucket, as prune and rebuild see it ---------------------------------------------------

def stored_identity(directory):
    """The store identity in a primary library's folder, or None: it has
    none, or there is no such folder.  OSError when that is not known: another
    one would be taken for this server's."""
    try:
        text = reading.read_text(state_path(directory, STORE_FILE), 'ascii').strip().upper()
    except (FileNotFoundError, ValueError):
        return None
    except OSError:
        if reading.present(directory):
            raise
        return None
    return text if STORE_ID.fullmatch(text) else None


class Bucket:
    """What the bucket has of a library, from one list."""

    def __init__(self, client, settings, store, library):
        self.client, self.settings, self.store, self.library = client, settings, store, library
        self.prefix = s3.folder(settings.prefix, store, library)
        self.entries = {entry.key: entry for entry in client.list(self.prefix)}
        self.images, self.manifests = {}, {}        # {volume: [Entry]}
        self.catalog = None                         # the Entry of its library.json
        self.whole = {}                             # {volume: generation of its last whole copy}
        for key, entry in self.entries.items():
            found = s3.parse(settings.prefix, key)
            if found is None:
                continue                            # of nobody that is known here
            if found.kind == s3.LIBRARY:
                self.catalog = entry
            else:
                of = self.images if found.kind == s3.IMAGE else self.manifests
                of.setdefault(found.volume, []).append(entry)
                if found.kind == s3.MANIFEST and self.image_of(found) in self.entries:
                    self.whole[found.volume] = max(found.generation,
                                                   self.whole.get(found.volume, 0))

    def image_of(self, found):
        """The key of the image of a manifest's parsed key."""
        return s3.image_key(self.settings.prefix, *found[1:])

    def manifest(self, key):
        """(the manifest, None) or (None, why it cannot be used)."""
        entry = self.entries.get(key)
        if entry is None:
            return None, 'it is not there'
        try:
            return read_manifest(self.client, self.settings, key, entry.size), None
        except (cm.ManifestError, s3.CloudRefused) as exc:
            return None, plain(exc)


# -- prune ----------------------------------------------------------------------------------

def _known_keys(state):
    """The keys that a state file names."""
    copies = state['old'] + [one for one in (state['copy'], state['pending']) if one is not None]
    return {key for copy in copies for key in (copy['key'], copy['manifest'])}


def _code(body):
    return hashlib.sha256(body).hexdigest()[:8].upper()


def keep_list(directory, offered, unknown):
    """The code of a list of old copies, kept in the library's folder: what it
    offered, {key: whether it was the last copy of its volume in the bucket},
    and the manifests that it showed as not known here.  The list itself, and
    not only its sum: a library in use changes while the operator reads it."""
    body = canonical({'offered': offered, 'unknown': sorted(unknown)})
    fence.write_atomic(state_path(directory, LIST_FILE), body)
    return _code(body)


def kept_list(directory, library, code):
    """(offered, unknown) of the list that gave this code."""
    try:
        body = reading.read_bytes(state_path(directory, LIST_FILE))
    except FileNotFoundError:
        body = None
    if body is None or _code(body) != code:
        raise Refused(f'{code} is not the code of the last list of {library}: nothing was deleted.'
                      '  List them again and look at them: the list gives its code')
    found = json.loads(body)
    return found['offered'], set(found['unknown'])


class Prune:
    """A copy of this folder that is used somewhere else has the same records
    as this one up to the day it was made: a copy that is old here may be the
    current one there, and its tape only in the cloud.  When its names are the
    same too, and it copied nothing that shows it, nothing tells the two apart:
    so nothing is deleted that a list did not show before, and the last copy of
    a volume in the bucket only when that list was asked for the volume.  What
    does show another server ends the whole order."""

    def __init__(self, bucket, directory, args, out):
        self.bucket, self.directory, self.out = bucket, Path(directory), out
        self.hosts = set(args.host)                 # besides this machine and this folder
        self.named = set(args.volumes)
        self.found = self.bytes = 0
        self.kept, self.marked = 0, False
        self.offered = {}                           # {key: whether it is the volume's last copy}
        self.lasts = 0                              # those last ones that were not asked for
        self.unknown = set()                        # the manifests that this folder does not know

    def keep(self, volume, copy, why):
        self.kept += 1
        print(f'  stays {volume} {copy["at"]} {key_text(copy["key"])}: {why}', file=self.out)

    def mine(self, manifest):
        folder = manifest['folder']
        return wrote(manifest, self.hosts) or (
            manifest['host'] == cm._host() and folder is not None
            and os.path.normcase(folder) == os.path.normcase(str(self.directory)))

    def whose(self, manifest, volume, states):
        """(of another server, who wrote it and why it is told so) of a whole
        copy that this folder does not know.  One of its own that was cut just
        before its end is one too.  Of that one the volume's state has the
        generation, noted before the copy begins, and the image, for the copy
        was made again."""
        who, state = writer(manifest), states.get(volume)
        if wrote(manifest, self.hosts):
            return False, f'{who}, a name of --host'
        if not self.mine(manifest):
            return True, who
        if state is None and volume in states:
            return False, f'{who}; the state of the volume here is damaged'
        if state is None or manifest['generation'] > state['generation']:
            return True, f'{who} (later than what this folder knows)'
        if manifest['image'] not in [copy['image'] for copy in [state['copy'], *state['old']]
                                     if copy is not None]:
            return True, f'{who} (no copy that this folder knows is of its image)'
        return False, (f'{who}: a copy of its own that was cut, or one of a server with the same '
                       'names')

    def strangers(self, known, states):
        """The whole copies that this folder does not know, said one by one.
        Why nothing is deleted now, or None: one is of another server."""
        volumes = {entry.key: volume for volume, entries in self.bucket.manifests.items()
                   for entry in entries if entry.key not in known}
        self.unknown, found = set(volumes), set()
        for key, (manifest, why) in each(self.bucket.client, self.bucket.manifest, list(volumes)):
            if manifest is None:
                at, text = '(when is not known)', f'its manifest cannot be used: {why}'
                found.add('(a damaged manifest)')
            else:
                at, (other, text) = manifest['at'], self.whose(manifest, volumes[key], states)
                if other:
                    found.add(text)
            print(f'  not known here: {volumes[key]} {at} {key_text(key)}: {text}', file=self.out)
        if not found:
            return None
        return (f'NOTHING IS DELETED: the bucket has copies that this folder does not know, of '
                f'{", ".join(sorted(found))}: another\n  server has this store identity (this '
                'folder restored there, or a cloned machine?), and an old copy here may be\n  the '
                'only one it has.  --host names them too, if they are of this server (its folder '
                'came back from a\n  backup, or a copy of its own was cut) or that one is no longer '
                'used')

    def latest(self, volume):
        """The last record of its ledger, or None when it has no valid one."""
        try:
            return Ledger(self.directory, volume).latest
        except RecoveryRequired:
            return None

    def newer(self, state, volume):
        """(the current copy, None) once the store has confirmed it now, or
        (None, why there is none)."""
        copy, settings = state['copy'], self.bucket.settings
        latest = self.latest(volume)
        if latest is None or latest['state'] != 'CLEAN':
            return None, 'the volume is in use, or its last session did not end well'
        if copy is None or not cloudstate.is_current(state, latest['image'], settings.endpoint,
                                                     settings.bucket):
            return None, 'the volume has no newer copy that is the current one'
        text = fault(self.bucket.client, settings, copy)
        return (copy, None) if text is None else (None, f'its newer copy is not good: {text}')

    def ours(self, copy):
        """Why an old copy is not one that this server may delete, or None."""
        settings = self.bucket.settings
        if (copy['endpoint'], copy['bucket']) != (settings.endpoint, settings.bucket):
            return f'it is in bucket {plain(copy["bucket"])}, not the one configured'
        for kind, key in ((s3.IMAGE, copy['key']), (s3.MANIFEST, copy['manifest'])):
            found = s3.parse(settings.prefix, key)
            if (found is None or found.kind != kind or found.store_id != self.bucket.store
                    or found.library != self.bucket.library
                    or (found.generation, found.sha256) != (copy['generation'],
                                                            copy['image']['sha256'])):
                return 'it is not of this store identity and library'
        if copy['manifest'] not in self.bucket.entries:
            return None                             # a prune was cut between its two deletes
        manifest, why = self.bucket.manifest(copy['manifest'])
        if manifest is None:
            return f'its manifest: {why}'
        if not self.mine(manifest):
            whose = (f'the machine {plain(manifest["host"])}' if manifest['host'] != cm._host() else
                     f'the folder {plain(manifest["folder"] or "(not said)", 1024)} of this '
                     'machine')
            return f'{whose} wrote it: --host says who wrote this server\'s copies'
        return None

    def recycled(self, volume, copy):
        """Whether the volume was used again since: None, no; else why it
        may go, or why it stays: (may, text)."""
        name = copy.get('quarantine')
        if name is None:
            return None
        found = QUARANTINED.fullmatch(name)
        if found is None or found[2] != volume:
            return False, 'its quarantine folder is not known'
        kept = self.directory / QUARANTINE
        if not kept.is_dir():                   # on another disk, that is not here now
            return False, f'{kept} is not there: nothing is known of its quarantine folder'
        if not cloudstate._absent(kept / name):
            return False, f'its quarantine folder is still there: {name}'
        latest = self.latest(volume)
        if latest is None:
            return False, 'the volume has no valid ledger'
        if all(latest['image'][field] == copy['image'][field] for field in cm.IMAGE):
            return False, 'it is of the last image of the volume'       # put back since
        return True, f'the volume was used again, and its quarantine folder {name} is gone'

    def examine(self, volume, state):
        """[(copy, why it may go, whether it is the last one of the volume in
        the bucket)] of a volume; what stays is said."""
        old = [copy for copy in state['old']
               if copy['key'] in self.bucket.entries or copy['manifest'] in self.bucket.entries]
        if not old:
            return []
        known = _known_keys(state)
        strangers = [entry.key for entry in self.bucket.manifests.get(volume, ())
                     if entry.key not in known]
        live = _known_keys(dict(state, old=[]))
        victims, newer = [], None
        for copy in old:
            why = self.ours(copy)
            if why is None and strangers:
                why = (f'the bucket has a copy of the volume that this folder does not know '
                       f'({key_text(strangers[0])}): another server may be using this store '
                       'identity')
            if why is None and {copy['key'], copy['manifest']} & live:
                why = 'its state names it as a copy in use'
            if why is None:
                again, last = self.recycled(volume, copy), False
                if again is not None:
                    may, text = again
                    last = copy['generation'] >= self.bucket.whole.get(volume, 0)
                else:
                    newer = newer or self.newer(state, volume)
                    current, text = newer
                    may = current is not None and current['generation'] > copy['generation']
                    if may:
                        text = f'the copy of {current["at"]} is newer, and the store confirms it'
                    elif current is not None:
                        text = 'the current copy is not a newer one'
                if may:
                    victims.append((copy, text, last))
                    continue
                why = text
            self.keep(volume, copy, why)
        return victims

    def delete(self, copy):
        """The manifest first: cut between the two, no rebuild finds it."""
        self.marked |= self.bucket.client.delete(copy['manifest'])
        try:
            self.marked |= self.bucket.client.delete(copy['key'])
        except s3.CloudError:
            print(f'  {key_text(copy["key"])}: its manifest is deleted and it is not: run it again',
                  file=self.out)
            raise

    def one(self, volume, listed):
        """listed: what may be deleted, {key: whether as a last copy}; None:
        nothing, it is a list."""
        state = cloudstate.read(self.directory, volume)
        if state is None:
            return
        victims = self.examine(volume, state)
        if listed is not None and victims and cloudstate.read(self.directory, volume) != state:
            print(f'  {volume}: the server changed its state meanwhile: run it again',
                  file=self.out)
            return
        for copy, why, last in victims:
            key = copy['key']
            if last and not (volume in self.named if listed is None else listed.get(key)):
                self.lasts += 1
                self.keep(volume, copy, 'IT IS THE LAST COPY OF THE VOLUME IN THE BUCKET')
                continue
            if listed is not None and key not in listed:
                self.keep(volume, copy, 'that list did not offer it')
                continue
            entry = self.bucket.entries.get(key)
            length = 0 if entry is None else entry.size
            if listed is not None:
                self.delete(copy)
            print(f'  {"may go" if listed is None else "deleted"} {volume} {copy["at"]} '
                  f'{size(length)} {key_text(key)}: {why}'
                  + ('.  IT IS THE LAST COPY OF THE VOLUME IN THE BUCKET' if last else ''),
                  file=self.out)
            self.offered[key] = last
            self.found += 1
            self.bytes += length


def prune(args, out, **_):
    # The identity of the server's copies is in the folder of the first library.
    config, (library,) = configuration(args, folders=lambda names: [*names[:1], args.library])
    settings, directory = with_cloud(args, config.cloud), library.tape_directory
    store = stored_identity(config.primary.tape_directory)
    if store is None:
        raise Refused(f'{config.primary.tape_directory} has no store identity: no copy is known to '
                      'be of this server')
    listed, seen = kept_list(directory, library.name, args.yes) if args.yes else (None, set())
    client = open_client(settings)
    try:
        try:
            versions = client.bucket_versioning()
        except s3.CloudError as exc:
            versions = plain(exc)
        # The list first: a copy that ends meanwhile is in a state file
        # before it is in the bucket.
        bucket = Bucket(client, settings, store, library.name)
        states = {volume: cloudstate.read(directory, volume)
                  for volume in sorted(cloudstate.volumes(directory))}
        known = set().union(*(_known_keys(state) for state in states.values()
                              if state is not None))
        work = Prune(bucket, directory, args, out)
        print(f'Library {library.name}, store {store}, bucket {settings.bucket}:', file=out)
        refusal = work.strangers(known, states)
        if refusal is None and listed is not None and work.unknown - seen:
            refusal = ('NOTHING IS DELETED: the bucket has copies that this folder does not know '
                       'and that list did not show:\n  list them again')
        if refusal is not None:
            listed = None
        try:
            for volume, state in states.items():
                if (not work.named or volume in work.named) and (
                        listed is None or state is not None
                        and any(key in listed for key in _known_keys(state))):
                    work.one(volume, listed)
        finally:
            print(f'{work.found} old copies {"may go" if listed is None else "deleted"}, '
                  f'{size(work.bytes)}; {work.kept} stay', file=out)
    finally:
        client.close()
    if work.lasts:
        print(f'{work.lasts} of those that stay are the last copy that the bucket has of their '
              'volume: a list of those volumes\n  offers them (prune '
              f'{library.name} VOLSER, or a range)', file=out)
    unknown = [entry for key, entry in bucket.entries.items()
               if key not in known and entry is not bucket.catalog]
    if unknown:
        print(f'NOTE: {len(unknown)} objects ({size(sum(entry.size for entry in unknown))}) are of '
              'no copy that this folder knows: they are never deleted'
              + ('.  The whole copies are shown above' if work.unknown else
                 ' (a copy that was cut leaves its image)'), file=out)
    damaged = sum(state is None for state in states.values())
    if damaged:
        print(f'NOTE: {damaged} cloud state files are damaged: nothing of those volumes is deleted',
              file=out)
    if refusal is not None:
        print(refusal, file=out)
        return 0 if args.yes is None else 1
    if work.found and listed is None:
        with left_to_owner(directory, out, lambda: ((), (state_path(directory, LIST_FILE),))):
            code = keep_list(directory, work.offered, work.unknown)
        hosts = ''.join(f' --host "{name}"' for name in args.host)
        print('NOTHING WAS DELETED'
              + ('.' if args.yes is None else ': --yes takes the code of a list.')
              + '  Look at them first.  A copy of this server\'s folder may be in use somewhere '
              'else\n  (restored for a trial, a cloned machine).  That cannot always be seen from '
              'here, and one of these may be\n  the only image that it has of a tape.'
              + ('  What is not known here may be its own.' if work.unknown else '')
              + '\n  If there is none, or it does not need them, this deletes those that may go, and '
              f'no other:\n  prune {library.name}{hosts} --yes {code}', file=out)
    if work.found:
        if work.marked or versions in ('Enabled', 'Suspended'):
            print('The bucket has versions: a delete puts a mark.  The bytes stay, and are paid '
                  "for, until a\n  rule of the bucket's removes the versions that are not the last "
                  'one.', file=out)
        elif versions is None:
            print('The bucket keeps no versions: a deleted copy is gone for good', file=out)
        else:
            print(f'It is not known whether the bucket keeps versions ({versions})', file=out)
    return 1 if args.yes is not None and work.found and listed is None else 0


@contextmanager
def left_to_owner(directory, out, made):
    """D217: what is made in here as root is given to the owner of the
    library's folder, whatever way this ends.  made(): (folders, files)."""
    owner = tool_owner(directory)
    try:
        yield
    finally:
        try:
            give_back(owner, *made())
        except OSError as exc:
            print(f"NOTE: files of {directory} are still root's, and the server may not open them "
                  f'({_reason(exc)}): chown -R {owner[0]}:{owner[1]} {directory}', file=out)


# -- rebuild --------------------------------------------------------------------------------

DONE, KEPT, REFUSED, NONE = 'done', 'kept', 'refused', 'none'


def same_folder(one, other):
    """One of them answers.  The other, when it says nothing in ANSWER
    seconds, is another one: a file server that is off, as the one of the
    library that is built again may be."""
    said = []

    def ask():
        with suppress(OSError):
            said.append(os.path.samefile(one, other))
    ended_within(ANSWER, {'samefile': ask})
    return said == [True]


def stores_of(client, settings, library):
    """{store identity: {volume: the generation of its last copy}} of a
    library."""
    stores = {}
    for entry in client.list(s3.folder(settings.prefix)):
        found = s3.parse(settings.prefix, entry.key)
        if found is not None and found.library == library and found.kind == s3.MANIFEST:
            of = stores.setdefault(found.store_id, {})
            of[found.volume] = max(of.get(found.volume, 0), found.generation)
    return stores


def stores_text(stores):
    """The newest first."""
    last = {store: max(of.values()) for store, of in stores.items()}
    return '; '.join(f'{store}, its last copy of {utc_stamp(last[store])}'
                     for store in sorted(stores, key=lambda store: -last[store]))


def find_store(args, client, settings, folders):
    """The store identity of the library's copies: the one asked for, the
    one these folders have, or the only one in the bucket."""
    if args.store is not None:
        return args.store
    for folder in folders:
        store = stored_identity(folder)
        if store is not None:
            return store
    stores = stores_of(client, settings, args.library)
    if len(stores) == 1:
        return next(iter(stores))
    if not stores:
        raise Refused(f'the bucket has no copy of library {args.library}')
    raise Refused(f'the bucket has copies of {args.library} of several stores (a store that lost '
                  'its folder has a new identity): --store says which, the last one first: '
                  + stores_text(stores))


class Rebuild:
    def __init__(self, args, bucket, directory, out):
        self.args, self.bucket, self.directory, self.out = args, bucket, Path(directory), out
        self.client, self.settings = bucket.client, bucket.settings
        self.catalog = None                         # library.json
        self.names = {}                             # {volume: files of it in the folder}
        for name in os.listdir(self.directory):
            found = re.fullmatch(r'\.([A-Z0-9]{6})\..+', name)
            if found and not name.endswith('.etape-recall.aws'):
                self.names.setdefault(found[1], []).append(name)
        self.outcome = {}                           # {volume: DONE, KEPT, REFUSED or NONE}
        self.built = {}                             # {volume: the generation of its copy}
        self.rooted = set()                         # the volumes whose ledger was made

    def note(self, text):
        print(f'NOTE: {text}', file=self.out)

    # -- what the bucket and the folder say

    def read_catalog(self):
        entry = self.bucket.catalog
        if entry is None:
            self.note('the bucket has no library.json of it: the scratch state is not known')
            return
        try:
            if entry.size > cm.LIBRARY_LIMIT:
                raise cm.ManifestError(f'it has {entry.size} bytes')
            self.catalog = cm.parse_library(
                b''.join(self.client.get(entry.key, 0, entry.size)), self.settings.prefix,
                entry.key)
        except (cm.ManifestError, s3.CloudRefused) as exc:
            self.note(f'library.json cannot be used ({plain(exc)}): the scratch state is not known')
            return
        self.catalog['folder'] = self.catalog['configuration'].get('tape_directory')
        print(f'library.json is of {self.catalog["at"]}, written by {writer(self.catalog)}',
              file=self.out)

    def local(self, volume):
        """What the folder has of a volume: (KEPT or REFUSED, why), (NONE,
        None) for nothing, or (DONE, the ledger's image) when all that it
        lacks is the state of its copy."""
        image, path = self.directory / f'{volume}.aws', ledger_path(self.directory, volume)
        if not reading.absent(image, link=True):
            why = 'its image is in the folder'
            both = f'move both away: {image} and {path}'
            try:
                latest = Ledger(self.directory, volume).latest
            except RecoveryRequired as exc:         # the server only refuses it
                why += (f', with a ledger that is not valid ({plain(exc)}).  To take its last '
                        f'copy instead, {both}')
            else:
                if latest is not None and latest['state'] != 'CLEAN':
                    why += (f', with a ledger that is {latest["state"]}: the start of the server '
                            'says whether that is its last image.  To take its last copy instead, '
                            f'which may be an older one, {both}')
            return REFUSED if self.args.volumes else KEPT, why
        if self.names.get(volume):
            return REFUSED, (f'{self.names[volume][0]} is in the folder: start the server, which '
                             'ends what was cut, or move that file away')
        try:
            ledger = Ledger(self.directory, volume)
        except RecoveryRequired as exc:
            return REFUSED, (f'it has a ledger that is not valid ({plain(exc)}).  Its last copy '
                             f'may not be its last image: to take it, move {path} away')
        latest = ledger.latest
        if latest is None:
            return NONE, None                       # none, or one whose first record was cut
        if latest['state'] != 'CLEAN' or latest['image']['name'] != f'{volume}.aws':
            return REFUSED, (f'it has a ledger, {latest["state"]}, and its image is not there.  Its '
                             f'last copy may not be its last image: to take it, move {path} away')
        return DONE, latest['image']

    def choose(self, volume, committed):
        """The manifest to build a volume from, and the others: (manifest,
        [manifests]), or a ValueError that says why there is none."""
        found = []
        for entry in self.bucket.manifests.get(volume, ()):
            name = entry.key.rpartition('/')[2].removesuffix('.json')
            if self.args.copy is None or name.startswith(self.args.copy):
                found.append((name, *self.bucket.manifest(entry.key)))
        read = [manifest for _, manifest, _ in found if manifest is not None]
        for name, manifest, why in found:
            if manifest is None and committed is None:
                raise ValueError(f'its manifest {name} cannot be used: {why} (--copy takes '
                                 'another one)')
        if committed is not None:
            image = {name: committed[name] for name in cm.IMAGE}
            same = [manifest for manifest in read if manifest['image'] == image]
            if not same:
                raise ValueError('it has a ledger, whose last image is neither in the folder nor '
                                 'in the bucket')
            chosen = max(same, key=lambda manifest: manifest['generation'])
            hosts = {writer(chosen), *self.args.host}
            return chosen, [manifest for manifest in read if wrote(manifest, hosts)]
        if self.args.copy is None:
            writers = {writer(manifest) for manifest in read}
            if self.args.host:
                read = [manifest for manifest in read if wrote(manifest, self.args.host)]
                if not read:
                    raise ValueError('none of its copies is of those machines, but of '
                                     + ', '.join(sorted(writers)))
            elif len(writers) > 1:
                raise ValueError('its copies are of several servers ('
                                 + '; '.join(f'{one}, the last of '
                                             + max(manifest['at'] for manifest in read
                                                   if writer(manifest) == one)
                                             for one in sorted(writers))
                                 + '): --host says which ones are this server\'s')
        if not read:
            raise ValueError(f'it has no copy {self.args.copy}')
        last = max(manifest['generation'] for manifest in read)
        newest = [manifest for manifest in read if manifest['generation'] == last]
        if len(newest) > 1:
            raise ValueError(f'two copies of it have the generation {last}: --copy says which: '
                             + ' '.join(f'{last}-{manifest["image"]["sha256"]}'
                                        for manifest in newest))
        return newest[0], read

    def confirmed(self, manifest):
        """(version_id, None), or (None, why its object is not the one)."""
        why = None
        # In a bucket copied from another, the versions are others.
        for version_id in dict.fromkeys((manifest['version_id'], None)):
            try:
                head = self.client.head(manifest['key'], version_id)
            except s3.CloudRefused as exc:
                why = why or f'its object cannot be read: {plain(exc)}'
                continue
            text = difference(head, manifest['image'], manifest['checksum'])
            if text is None:
                return version_id or head.version_id, None
            why = text
        return None, why

    def plan(self, volume):
        """What to do with a volume; only reads."""
        what, said = self.local(volume)
        plan = SimpleNamespace(volume=volume, what=what, why=said, manifest=None, ledger=False,
                               state=None, notes=[], asks=False, before=None)
        if what in (KEPT, REFUSED):
            return plan
        committed = said if what == DONE else None
        state = cloudstate.read(self.directory, volume)
        if (committed is not None and cloudstate.is_current(
                state, committed, self.settings.endpoint, self.settings.bucket)
                and not self.args.images):
            plan.what, plan.why = KEPT, 'it is in the cloud, and its ledger and its state are here'
            return plan
        if committed is None and volume not in self.bucket.manifests:
            plan.what, plan.why = NONE, None
            if state is not None and state['copy'] is not None:
                plan.what, plan.why = REFUSED, (f'its state names a copy of {state["copy"]["at"]} '
                                                'whose manifest is not in the bucket')
            return plan
        try:
            manifest, others = self.choose(volume, committed)
            if (committed is None and self.args.copy is None and state is not None
                    and state['copy'] is not None
                    and state['copy']['generation'] > manifest['generation']):
                raise ValueError(f'its state names a newer copy, of {state["copy"]["at"]}, whose '
                                 f'manifest is not in the bucket (--copy takes the one of '
                                 f'{manifest["at"]})')
            version_id, why = self.confirmed(manifest)
            if why is not None:
                raise ValueError(f'its copy of {manifest["at"]}: {why}')
        except ValueError as exc:
            plan.what, plan.why = REFUSED, str(exc)
            return plan
        plan.what, plan.why, plan.manifest = DONE, None, manifest
        plan.ledger = committed is None
        # Its ledger, the state of its copy or the operator says that it is
        # this tape; else only its manifest does, and it cannot.
        plan.asks = (plan.ledger and self.args.copy is None
                     and (state is None or state['copy'] is None
                          or state['copy']['key'] != manifest['key']))
        plan.before = max((other for other in others
                           if other['generation'] < manifest['generation']),
                          key=lambda other: other['generation'], default=None)
        plan.state = self.state_of(volume, state, manifest, version_id, others)
        plan.notes = self.doubts(volume, manifest)
        if plan.ledger:
            plan.notes += self.later_images(volume, manifest)
        return plan

    def one_server(self, build):
        """Refused, with nothing written, when the volumes to build have
        their copies of several machines and nobody said that these are this
        server's: what a trial wrote on a volume that this server never
        copied has no other copy beside it."""
        writers = {}
        for plan in build:
            if plan.ledger and not self.args.host and not self.args.copy:
                writers.setdefault(writer(plan.manifest), []).append(plan.volume)
        if len(writers) > 1:
            raise Refused('the copies are of several servers ('
                          + '; '.join(f'{one}: {ranges(writers[one])}'
                                      for one in sorted(writers, key=lambda one: len(writers[one])))
                          + ").  --host says which ones are this server's: a folder restored for a "
                            'trial writes copies too.  Nothing was written')

    def asks(self, build):
        """Whether the operator has to say whose it is, once shown.  A blank
        tape is made by library.json alone, which is of the last server that
        wrote it."""
        return not self.args.yes and (any(plan.asks for plan in build)
                                      or self.args.blank_scratch and self.catalog is not None)

    def ask(self, build):
        """Whose the copies are that nothing in this folder names."""
        writers = {}
        for plan in build:
            if plan.asks:
                writers.setdefault(writer(plan.manifest), []).append(plan)
        print('Whose this is, as it says:', file=self.out)
        if self.catalog is not None:
            print(f'  library.json: {writer(self.catalog)}, of {self.catalog["at"]}', file=self.out)
        for one in sorted(writers):
            print(f'  {one}: {len(writers[one])} volumes, the last of '
                  f'{max(plan.manifest["at"] for plan in writers[one])}: '
                  f'{ranges(plan.volume for plan in writers[one])}', file=self.out)
        print('NOTHING WAS WRITTEN.  A copy of this server\'s folder that was used somewhere else '
              '(restored for a trial, a\n  cloned machine) wrote in the same place, maybe with the '
              'same names, and the last copy of a tape may be\n  its own.  Look at who wrote them '
              'and when.  If they are this server\'s: the same order with --yes.  If not:\n  '
              '--host NAME:FOLDER takes only that one\'s, and --copy GENERATION, for one VOLSER, '
              'an earlier copy', file=self.out)

    def as_copy(self, manifest, version_id=None):
        return {'generation': manifest['generation'], 'endpoint': self.settings.endpoint,
                'bucket': self.settings.bucket, 'key': manifest['key'],
                'manifest': s3.manifest_key(self.settings.prefix, manifest['store'],
                                            manifest['library'], manifest['volume'],
                                            manifest['generation'], manifest['image']['sha256']),
                'version_id': version_id, 'image': manifest['image'], 'at': manifest['at'],
                'read_back': None}

    def state_of(self, volume, before, manifest, version_id, others):
        """The cloud state to write: this copy, and the earlier ones as old
        ones, which prune then knows."""
        state = before or cloudstate.new(self.args.library, volume)
        copy, now = self.as_copy(manifest, version_id), utc_stamp()
        old = {one['key']: one for one in state['old']}
        for one in [state['copy']] if state['copy'] is not None else []:
            old.setdefault(one['key'], dict(one, since=now))
        for other in others:
            if other['generation'] < manifest['generation']:
                old.setdefault(other['key'], dict(self.as_copy(other, other['version_id']),
                                                  since=now))
        old.pop(copy['key'], None)
        pending = state['pending']
        if pending is not None and pending['key'] == copy['key']:
            pending = None                          # it was done: only its end was lost
        return dict(state, library=self.args.library, copy=copy, pending=pending,
                    generation=max(state['generation'], manifest['generation']),
                    old=[old[key] for key in sorted(old, key=lambda key: old[key]['generation'])],
                    labels=manifest['labels'], used_at=state['used_at'] or manifest['at'])

    def doubts(self, volume, manifest):
        """What library.json says that this copy does not have."""
        entry = self.entry(volume)
        since = None if entry is None else entry_epoch(entry)
        if since is None or since <= epoch(manifest['at']):
            return []
        when = utc_stamp(since)
        return [f'it was mounted to write at {when}, after this copy: what was written then is '
                'not in it' if entry['status'] == PRIVATE else
                f'it went back to scratch at {when}, after this copy']

    def later_images(self, volume, manifest):
        """The images of the volume that are later than this copy and have no
        manifest: whole in the bucket, and no copy."""
        named = {entry.key.rpartition('/')[2].removesuffix('.json')
                 for entry in self.bucket.manifests.get(volume, ())}
        out = []
        for entry in self.bucket.images.get(volume, ()):
            found = s3.parse(self.settings.prefix, entry.key)
            if (found.generation > manifest['generation']
                    and entry.key.rpartition('/')[2].removesuffix('.aws') not in named):
                out.append(f'THE BUCKET HAS A LATER IMAGE, of {utc_stamp(found.generation)}, whose '
                           f'copy was cut before its manifest: {key_text(entry.key)}')
        return out

    def entry(self, volume):
        """Its entry in library.json's scratch state, or None."""
        found = ((self.catalog or {}).get('scratch') or {}).get(volume)
        return found if _valid(found) else None

    # -- what is written, with the folder's lock

    def bring(self, plan):
        """Its image, whole and compared, in a file of its own name."""
        image = dict(plan.manifest['image'], name=f'{plan.volume}.aws')
        temporary = self.directory / f'.{plan.volume}.{uuid.uuid4().hex}.etape-recall.aws'
        done = False
        try:
            for again in (True, False):
                with fence.open_write(temporary, 'wb') as stream:
                    why = read_whole(self.client, plan.manifest['key'], image,
                                     plan.state['copy']['version_id'], stream)
                    stream.fsync()
                if why is None:
                    break
                if not again:
                    raise ValueError(f'its copy of {plan.manifest["at"]}: {why}')
            # As the server will at its first mount: the records too.
            if _compute_evidence(temporary, image['name']) != image:
                raise ValueError(f'its copy of {plan.manifest["at"]} is not the tape image that '
                                 'its manifest says')
            done = True
            return temporary
        except RecoveryRequired as exc:
            raise ValueError(f'its copy of {plan.manifest["at"]}: {plain(exc)}') from None
        finally:
            if not done:
                fence.remove(temporary, missing_ok=True)

    def write(self, plan):
        """A volume, on the disk.  The state before the ledger: cut between
        them, the server says REBUILD and nobody makes a new tape of it."""
        volume, temporary = plan.volume, None
        try:
            if self.args.images:
                temporary = self.bring(plan)
                plan.state['copy']['read_back'] = utc_stamp()
            cloudstate.write(self.directory, plan.state)
            if plan.ledger:
                Ledger(self.directory, volume).append(
                    'CLEAN', dict(plan.manifest['image'], name=f'{volume}.aws'))
                sync_directory(state_dir(self.directory))
            if temporary is not None:
                replace_file(temporary, self.directory / f'{volume}.aws')
                sync_directory(self.directory)
        finally:
            if temporary is not None:
                fence.remove(temporary, missing_ok=True)
        place = cloudstate.place(self.directory, volume, Ledger(self.directory, volume),
                                 (self.settings.endpoint, self.settings.bucket))
        if place != (cloudstate.BOTH if self.args.images else cloudstate.CLOUD):
            raise ValueError(f'it was built, and it is {place.upper()}')

    def finish(self, plan):
        """plan()'s, once written: it says what came of it."""
        if plan.what == DONE:
            try:
                self.write(plan)
            except ValueError as exc:
                plan.what, plan.why = REFUSED, str(exc)

    def show(self, plan, built=True):
        """What came of it; built=False: what would be done."""
        self.outcome[plan.volume] = plan.what
        if plan.what == DONE:
            self.built[plan.volume] = plan.manifest['generation']
            if plan.ledger:
                self.rooted.add(plan.volume)
        if plan.what == REFUSED:
            print(f'REFUSED {plan.volume}: {plan.why}', file=self.out)
        elif plan.what == KEPT and self.args.volumes:
            print(f'left {plan.volume}: {plan.why}', file=self.out)
        elif plan.what == DONE:
            print(f'{plan.volume} copy of {plan.manifest["at"]}, '
                  f'{size(plan.manifest["image"]["size"])}, generation '
                  f'{plan.manifest["generation"]}, {writer(plan.manifest)}: '
                  + ('to build' if not built else 'on the disk' if self.args.images else
                     'in the cloud')
                  + ('' if plan.ledger else ' (its ledger was good: only the state of its copy was '
                                            'written)' if built else ' (its ledger is good)'),
                  file=self.out)
            for text in plan.notes:
                print(f'     NOTE: {text}', file=self.out)
            if not built and plan.before is not None:
                print(f'     before it: the copy of {plan.before["at"]}, {writer(plan.before)} '
                      f'(--copy {plan.before["generation"]})', file=self.out)

    def traces(self):
        """The volumes of which the bucket has anything, an upload that was
        cut too; None when that cannot be known."""
        found = set(self.bucket.manifests) | set(self.bucket.images)
        try:
            for upload in self.client.list_uploads(self.bucket.prefix):
                key = s3.parse(self.settings.prefix, upload.key)
                if key is not None and key.volume is not None:
                    found.add(key.volume)
        except s3.CloudError as exc:
            self.note(f'the uploads that were cut cannot be listed ({plain(exc)})')
            return None
        return found

    def restore_scratch(self, volumes):
        """The scratch state, or the stand-alone catalog, from library.json:
        what it says is PRIVATE; SCRATCH only with --blank-scratch, and only
        with a blank tape.  An entry of the folder's own stays."""
        if self.catalog['scratch'] is None:
            self.note('library.json does not have the scratch state: it is not known')
            return
        path = state_path(self.directory, SCRATCH_FILE)
        try:
            before = read_entries(path)
        except (OSError, ValueError) as exc:
            self.note(f'the scratch state of the folder cannot be read ({_reason(exc)}): it is '
                      'left as it is')
            return
        entries, blank, doubtful = {v: dict(e) for v, e in before.items()}, [], []
        traces = self.traces()
        for volume in volumes:
            entry = self.entry(volume)
            if (volume in self.rooted and _valid(entries.get(volume))
                    and entries[volume]['status'] == SCRATCH):
                del entries[volume]                 # it has data: whoever knows says it again
                doubtful.append(volume)
            if volume in entries or entry is None:
                continue
            if entry['status'] == PRIVATE:
                entries[volume] = entry
            elif traces is None or volume in traces or not self.blank(volume):
                doubtful.append(volume)
            elif self.args.blank_scratch:
                if self.outcome[volume] == NONE:
                    tape_init.write_scratch_tape(self.directory / f'{volume}.aws', volume)
                    Ledger(self.directory, volume).recover()
                entries[volume] = entry
                blank.append(volume)
            else:
                doubtful.append(volume)
        if entries != before:
            publish(path, entries)
        if blank:
            print(f'{len(blank)} blank tapes made, SCRATCH as on {self.catalog["at"]}: '
                  f'{ranges(blank)}', file=self.out)
        if doubtful:
            print(f'{len(doubtful)} volumes were SCRATCH, and stay UNKNOWN: {ranges(doubtful)}\n'
                  '  They are scratch again when RMM returns them or, in a stand-alone library, '
                  'with the order "scratch"\n  of etape_standalone.py.  --blank-scratch makes a '
                  'blank tape of those of which nothing was found.', file=self.out)

    def blank(self, volume):
        """Nothing in the folder is of a job's: no file, or the blank tape."""
        if self.outcome[volume] == NONE:
            return True
        try:
            return self.outcome[volume] == KEPT and standalone.is_blank(self.directory, volume)
        except (OSError, RecoveryRequired):
            return False

    def show_missing(self, volumes):
        """The volumes without a copy, by what library.json says of them."""
        missing = [volume for volume in volumes if self.outcome[volume] == NONE]
        if not missing:
            return
        images = [volume for volume in missing if volume in self.bucket.images]
        lost = [volume for volume in missing
                if (self.entry(volume) or {}).get('status') == PRIVATE]
        print(f'No copy of {len(missing)} volumes: {ranges(missing)}', file=self.out)
        if lost:
            print(f'  THEY HAD DATA on {self.catalog["at"]}: {ranges(lost)}', file=self.out)
        if images:
            print(f'  A copy of them was cut before its manifest: {ranges(images)}', file=self.out)

    def show_stores(self):
        """The copies of the library that are of other stores: what they have
        of the volumes that are missing here and, newer, of those built."""
        if self.args.store is None and NONE not in self.outcome.values():
            return
        others = stores_of(self.client, self.settings, self.args.library)
        others.pop(self.bucket.store, None)
        for store in sorted(others):
            missing = [volume for volume in others[store] if self.outcome.get(volume) == NONE]
            if missing:
                self.note(f'the store {store} has copies of {ranges(missing)}: --store takes them')
            newer = [volume for volume, last in others[store].items()
                     if self.outcome.get(volume) == DONE and last > self.built[volume]]
            if newer:
                self.note(f'THE STORE {store} HAS NEWER COPIES of {ranges(newer)}.  If it was this '
                          'one before,\n  begin again in another folder, with that --store first')


def _folder(args, entry):
    """The folder of an entry of "libraries", which nobody validated."""
    return Path(args.config).resolve().parent / str(entry.get('tape_directory') or '')


def folder_of(args, data):
    """The configuration file's entry of the library (None: it has none),
    after the folder was checked against the others'."""
    directory = args.into
    why = no_folder(directory, ': create it')
    if why:
        raise Unconfigured(why)
    own = None
    for entry in data.get('libraries') or ():
        if entry.get('name') == args.library:
            own = entry
        elif same_folder(_folder(args, entry), directory):
            raise Unconfigured(f'{directory} is the folder of library {plain(entry.get("name"))}')
    return own


def rebuild(args, out, **_):
    data, settings = bare_configuration(args)
    own = folder_of(args, data)
    primary = own is not None and data['libraries'][0] is own
    directory = args.into.resolve()
    if own is not None and same_folder(directory, _folder(args, own)):
        try:                                        # a mount point with nothing mounted on it
            settle(args.library, directory, own.get('storage'))
        except StorageRefused as exc:
            raise Refused(str(exc)) from None
    folders = [directory]
    if not primary and data.get('libraries'):
        folders.insert(0, _folder(args, data['libraries'][0]))
    try:
        check_unleased([SimpleNamespace(name=args.library, tape_directory=folder)
                        for folder in dict.fromkeys(folders) if reading.present(folder)],
                       emit=lambda event: None)
    except LeaseHeld as exc:
        raise Refused(f'stop the server first: {exc}') from None
    if as_root() and tool_owner(directory) is None:
        print(f"NOTE: {directory} is root's, and so will be what is made in it: if the server runs "
              'as another user,\n  give it the folder before it starts (chown -R)', file=out)
    with left_to_owner(directory, out, lambda: (
            (state_dir(directory),),
            (directory / '.etape-server.lock', *directory.glob('*.aws')))):
        return _locked_rebuild(args, out, settings, own, primary, directory, folders)


def _locked_rebuild(args, out, settings, own, primary, directory, folders):
    lock, client = FolderLock(directory), open_client(settings)
    mask = apply_umask()                            # as the server makes its files
    try:
        try:
            lock.acquire()
        except PermissionError:
            raise Refused(f'a server holds {directory} (its .etape-server.lock): stop it '
                          'first') from None
        with ExitStack() as held:
            return _rebuild(args, out, settings, client, own, primary, directory, folders,
                            lambda: claim_folder(args.library, directory, lock, held))
    finally:
        client.close()
        lock.close()
        if mask is not None:
            apply_umask(mask)


def claim_folder(library, directory, lock, held):
    """D212: a folder on network storage is taken as a server takes it, until
    `held` (an ExitStack) ends: one of another machine that lost its lock with
    the connection sees it, and stops."""
    if describe(directory).kind == NETWORK:
        try:
            held.enter_context(Claim(library, directory, lock).take()).settle()
        except Taken as exc:
            raise Refused(str(exc)) from None


def _rebuild(args, out, settings, client, own, primary, directory, folders, claim):
    store = find_store(args, client, settings, folders)
    bucket = Bucket(client, settings, store, args.library)
    print(f'Library {args.library}, from {settings.endpoint}, bucket {settings.bucket}, store '
          f'{store}, into {directory}', file=out)
    if not bucket.entries:
        others = stores_of(client, settings, args.library)
        raise Refused(f'the bucket has nothing of library {args.library} of the store {store}'
                      + (f'.  --store takes the copies of another one: {stores_text(others)}'
                         if others else ''))
    work = Rebuild(args, bucket, directory, out)
    work.read_catalog()
    entry = own if own is not None else (work.catalog or {}).get('configuration')
    try:
        inventory = set(expand_volumes((entry or {}).get('volumes', []), allow_empty=True))
    except ValueError as exc:
        raise Unconfigured(f'the volumes of {args.library}: {exc}') from None
    if own is None:
        work.note(f'{args.config} has no library {args.library}'
                  + ('' if entry is None else '.  It was:\n' + cm.canonical(entry).decode('ascii')))
    volumes = args.volumes or sorted(inventory | set(bucket.manifests) | set(bucket.images))
    outside = [volume for volume in volumes if own is not None and volume not in inventory]
    if outside:
        work.note(f'not in the volumes of {args.library} in {args.config}: {ranges(outside)}')
    plans = [plan for _, plan in each(client, work.plan, volumes)]
    build = [plan for plan in plans if plan.what == DONE]
    work.one_server(build)
    if args.images:
        need = sum(plan.manifest['image']['size'] for plan in build)
        usage = shutil.disk_usage(directory)
        if need > usage.free * 0.95:
            raise Refused(f'no room for the images: {size(need)}, and {size(usage.free)} are free. '
                          ' Nothing was written: without --images they come one by one')
    if work.asks(build):
        for plan in plans:
            work.show(plan, built=False)
        work.show_missing(volumes)
        work.show_stores()
        work.ask(build)
        return 1
    fence.make_dir(state_dir(directory), exist_ok=True)
    claim()
    try:
        for plan, _ in each(client, work.finish, plans, settings.transfers if args.images else 1):
            work.show(plan)
    except BaseException:
        print(f'STOPPED: {sum(what == DONE for what in work.outcome.values())} volumes were built; '
              'run it again for the others', file=out)
        raise
    work.show_missing(volumes)
    work.show_stores()
    if work.catalog is not None:
        work.restore_scratch(volumes)
    counts = {what: sum(found == what for found in work.outcome.values())
              for what in (DONE, KEPT, REFUSED, NONE)}
    print(f'{counts[DONE]} volumes built, {counts[KEPT]} left as they are in the folder, '
          f'{counts[REFUSED]} refused, {counts[NONE]} without a copy', file=out)
    if work.rooted:
        print('On z/OS, DEACTIVATE before the server starts and ACTIVATE after: a job that was '
              'using one of these\n  tapes must not go on with an earlier image of it.', file=out)
    if work.rooted and primary and not os.path.lexists(state_path(directory, STORE_FILE)):
        # Not given back: z/OS refuses a new identity until its ACTIVATE.
        work.note('the server takes a new store identity, and its next copies go under it.  Keep '
                  f'this one, of the\n  copies until now: {store}')
    if own is not None and not same_folder(directory, _folder(args, own)):
        work.note(f'{directory} is not the tape_directory of {args.library}: change it before the '
                  'server starts.  For a trial,\n  first give its server another "prefix" in its '
                  "\"cloud\": with this one it would write among this server's\n  own copies, and "
                  'they cannot always be told apart')
    return 1 if counts[REFUSED] or args.volumes and counts[NONE] else 0


COMMANDS = {'probe': probe, 'status': status, 'verify': verify, 'recall-all': recall_all,
            'prune': prune, 'rebuild': rebuild}


def main(argv=None, sender=None, out=None, err=None, wait=time.sleep):
    out, err = out or sys.stdout, err or sys.stderr
    args = parse(argv)                      # usage errors exit 2 (argparse)
    try:
        return COMMANDS[args.command](args, out, sender=sender, wait=wait, err=err)
    except Unconfigured as exc:
        print(f'etape_cloud: {exc}', file=err)
        return 2
    except Refused as exc:
        print(f'etape_cloud: {exc}', file=err)
    except s3.CloudError as exc:
        print(f'etape_cloud: the store: {plain(exc)}', file=err)
    except OSError as exc:
        print(f'etape_cloud: {_reason(exc)}' + (f': {exc.filename}' if exc.filename else ''),
              file=err)
    except KeyboardInterrupt:
        print('etape_cloud: stopped', file=err)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
