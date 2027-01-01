"""S1 (REV6 P2-6): the operator's order "back to the last committed file".

A write cut short leaves its volume DIRTY: refused for good, although its
last committed image is still there.  The only way out was a replacement,
which loses every earlier file with the cut one.  This order gives the
volume back exactly that image, once the operator says that the job that
wrote has ended (the server cannot know it; design 24: never by itself, a
job still waiting would take its lost blocks for written).  Two parts:

  preview()   reads: the files that stay, what is lost, what would come back
  rollback()  does it, naming the exact state seen (its ledger's digest)

It goes back to the last commit, not one block less: a file committed only
in part stays in part, and that is said.  Refused, and nothing changed:

  - no write was cut (the release's case; a tail after a CLEAN or MOUNTED
    ledger is a ledger older than its image), a ledger line that cannot be
    read (it may be a commit), an image that does not begin with the
    committed one, nothing of its files committed (a scratch volume cut in
    its first file: labels only are no file);
  - the operator does not name what comes back.  When the cut write began
    inside a file (per_drive_writepoint), the files from there on come back,
    all of them from file 1, and they may be of an earlier use of the volume,
    expired in RMM and out of the catalog: only naming the first one
    (overwritten_returns).  Nobody knows where it began: the worst case,
    file 1, as the release takes it (per_drive_release, D163).  A file that
    the job was extending (DISP=MOD) comes back as it was before: it is the
    same file, and that is said (EXTENDED);
  - RMM gave the volume up already: its replacement is on its way, or the
    library has it as scratch; or the operator ordered its replacement,
    which is cancelled first.

The steps, each one durable before the next (a cut leaves the volume as it
was, still refused, or recovered; the same order asked again ends):

  1  the intention, in etape-state/.etape-rolledback.jsonl
  2  quarantine/<stamp>-VOLSER-rollback/: the old ledger (a copy) and the
     volume's candidates (moved)
  3  the cut VOLSER.aws there too, a second name of the file (a copy where
     the disk has no links), its bytes and its name on disk
  4  the committed image in a new file, read back whole, and that file
     renamed over VOLSER.aws
  5  the commit: the new ledger, one CLEAN record, in one rename
  6  the record that the order is done

Steps 3 and 4 only when VOLSER.aws has more than the committed image.  The
kept original is never the file in service: it would change with it.  An
order cut keeps its folder (the purge leaves it alone until it ends), and
for a day the server does not replace the volume by itself (half_way), even
if RMM's release of it was approved while the original was being read: the
same order ends it.

The caller holds the volume (OwnershipCatalog.hold_retained) and no buffer
of it is in memory.  close_open() at the start of the server says how each
intention ended; it never takes a volume out of DIRTY or RECOVERY.
"""
import hashlib
import logging
import os
import shutil
import threading
import time
import uuid
from pathlib import Path

import aws_format
import aws_index
import per_drive_cloudstate as cloudstate
import per_drive_fence as fence
import per_drive_reading as reading
import per_drive_tapefiles as tapefiles
import per_drive_writepoint as writepoint
from per_drive_durability import (EvidenceAborted, Ledger, RecoveryRequired, _compute_evidence,
                                  canonical, committed_prefix, confirm_written, forget_evidence,
                                  record_evidence, replace_file, sync_directory, unless,
                                  validate_volume)
from per_drive_layout import state_path
from per_drive_publication import publish_committed
from per_drive_release import (RELEASED, RMM_JOURNAL, ReleaseRefused, _state, cut_write,
                               out_of_scratch, rmm_left, without_image)
from per_drive_replacement import (APPROVALS, QUARANTINE, REPLACED, RESTORED, _lines, _sha256,
                                   append, carried_out, mark_key, ordered, still_ordered,
                                   volume_files, whole_lines)
from per_drive_times import epoch, folder_stamp, utc_stamp

JOURNAL = '.etape-rolledback.jsonl'
SUFFIX = '-rollback'
EVENTS = ('open', 'done', 'abandoned')
MARGIN = 64 << 20               # the free space left after the new image
CHUNK = 4 << 20
HALF_WAY = 86400.0              # the time that an order cut half way is waited for


class RollbackRefused(ReleaseRefused):
    """The order is not done; status (an HTTP one) and the text."""


# -- the journal ----------------------------------------------------------------------

_CACHE = {}                     # path -> ((mtime, size), records)
_CACHE_LOCK = threading.Lock()


def _read(directory, lines=None):
    """Every record of the journal that is one, in order; OSError when the
    file cannot be read.  Kept while the file does not change.  lines: as in
    ordered(), who reads it instead."""
    path = state_path(directory, JOURNAL)
    if lines is not None:
        return _orders(lines(path))
    stat = reading.stat(path)
    if stat is None:
        return []
    key, mark = str(path), (stat.st_mtime_ns, stat.st_size)
    with _CACHE_LOCK:
        kept = _CACHE.get(key)
    if kept is not None and kept[0] == mark:
        return kept[1]
    try:
        data = reading.read_bytes(path)
    except FileNotFoundError:
        return []
    records = _orders(whole_lines(data, path))
    with _CACHE_LOCK:
        _CACHE[key] = (mark, records)
    return records


def _orders(records):
    return [r for r in records
            if r.get('event') in EVENTS and all(isinstance(r.get(k), str) for k in
                                                ('id', 'volume', 'digest', 'root', 'folder', 't'))]


def _records(directory, lines=None):
    """_read() for those that must go on whatever happens to the file."""
    try:
        return _read(directory, lines)
    except OSError as exc:
        logging.warning('ETAPE %s not read: %s', JOURNAL, exc)
        return []


def _append(directory, record):
    """One record, on disk."""
    append(state_path(directory, JOURNAL), record, short='Short rollback journal write')


def done(directory, lines=None):
    """The orders that ended, oldest first; never raises for the file."""
    return [r for r in _records(directory, lines) if r['event'] == 'done']


def _pending(records):
    """{volume: its open order} of a journal's records."""
    out = {}
    for record in records:
        if record['event'] == 'open':
            out[record['volume']] = record
        elif out.get(record['volume'], {}).get('id') == record['id']:
            del out[record['volume']]
    return out


def pending(directory, volume, lines=None):
    """The order of this volume that has not ended, or None."""
    return _pending(_records(directory, lines)).get(volume)


def taken_back(directory, volume, lines=_lines, after=0.0):
    """The operator took files of it back, with a release that said so, with
    this order or from quarantine (per_drive_restore), and they are on it
    still as far as the server knows: it has not been replaced since, nor
    taken out of scratch (RMM had given it up) but for them (`returned`).
    `seen` is when RMM showed it as scratch: the step is written once RMM
    answers, and they may have come back meanwhile.  One whose last line a cut
    lost counts: the release said it before it changed anything, and the
    order's ledger is there.  after: only those that came back since that
    instant."""
    since = max([after, *(epoch(r.get('seen') or r.get('t')) or 0.0 for r in (
        *lines(state_path(directory, REPLACED)),
        *(r for r in lines(state_path(directory, RMM_JOURNAL))
          if out_of_scratch(r) and not r.get('returned'))) if r.get('volume') == volume)])
    released = (r for r in lines(state_path(directory, RELEASED)) if r.get('overwritten'))
    restored = (r for r in lines(state_path(directory, RESTORED)) if r.get('event') == 'done')
    if any(r.get('volume') == volume and (epoch(r.get('t')) or 0.0) >= since
           for r in (*released, *restored, *done(directory, lines))):
        return True
    order = pending(directory, volume, lines)
    return order is not None and _in_place(directory, volume, order)


def _in_place(directory, volume, order):
    """The volume's ledger is the one that the order was to write."""
    try:
        return _state(Ledger.scan(directory, volume))['digest'] == order['root']
    except (OSError, RecoveryRequired, ValueError):
        return False


def folders(directory):
    """For the quarantine purge: {folder name: None while its order has not
    ended, else the instant it did}.  OSError: not known, nothing goes."""
    records = _read(directory)
    out = {r['folder']: epoch(r['t']) for r in records if r['event'] != 'open'}
    out.update((r['folder'], None) for r in _pending(records).values())
    return out


def offered(directory, volume, state, lines=None):
    """Whether the operator may ask for it (GET /api/v1/retained): writes
    were cut (per_drive_release.state_of), or only the record of an order
    that did its work is missing.  The view says the rest."""
    if state['state'] in ('DIRTY', 'RECOVERY'):
        return bool(state['uncommitted'])
    order = pending(directory, volume, lines) if state['state'] == 'CLEAN' else None
    return order is not None and order['root'] == state['digest']


# -- what is there ----------------------------------------------------------------------

class _Committed:
    """The committed image as VOLSER.aws holds it: its first `size` bytes,
    the last of them given when a new file replaced the final tape mark."""

    def __init__(self, stream, size, last=b'', abort=None):
        self._stream, self._last, self._abort = stream, last, abort
        self._cut, self._at = size - len(last), 0
        stream.seek(0)

    def seek(self, at):
        self._at = at
        self._stream.seek(min(at, self._cut))

    def readinto(self, view):
        if self._abort is not None and self._abort():
            raise EvidenceAborted('view')
        room = self._cut - self._at
        if room > 0:
            with memoryview(view) as whole, whole[:min(len(whole), room)] as part:
                got = self._stream.readinto(part)
        else:
            piece = self._last[-room:len(self._last)][:len(view)] if self._last else b''
            got = len(piece)
            view[:got] = piece
        self._at += got
        return got


def _final_tape_mark(path, size):
    """The committed image's last six bytes, where a new file replaced them
    (committed_prefix, final_tapemark_replaced): its first record carries
    the tape mark's own previous length."""
    with reading.open_read(path) as stream:
        stream.seek(size - aws_format.HEADER_SIZE)
        _, previous, _ = aws_format.unpack_header(stream.read(aws_format.HEADER_SIZE))
    return aws_format.pack_header(0, previous, aws_format.AWS_TM)


def _walk(path, offset, previous, abort):
    """(blocks, torn) of the records of `path` from an offset on, as far as
    they read."""
    index = aws_index.Index()
    torn = False
    with reading.open_read(path, buffering=0, each=unless(abort, 'view')) as raw:
        size = os.fstat(raw.fileno()).st_size
        try:
            aws_index._walk(_Committed(raw, size, abort=abort), offset, previous, None, index, None)
        except aws_index.LoadRefused:
            torn = True
    return aws_index.IndexedBlocks(path, index), torn


def _candidates(directory, volume):
    """The images of the volume that never became VOLSER.aws."""
    return [p for p in volume_files(directory, volume) if p.name.endswith('.etape-image.aws')]


def _lost(directory, volume, prefix, committed, index, first, files, abort):
    """What is not in the committed image, as far as the disk shows it: past
    it in VOLSER.aws, else in the volume's newest candidate, else nothing
    (it was only in the server's memory: blocks None).  Not known where the
    write began (first None): not of which file, and a candidate, a whole
    copy, does not say what of it is new."""
    path, skip, size = None, 0, 0
    if prefix['tail_bytes']:
        path = Path(directory) / f'{volume}.aws'
        size = prefix['tail_bytes']
        records = committed['records'] - bool(prefix.get('final_tapemark_replaced'))
        previous = (0 if not records or index.kinds[records - 1] == aws_index.KIND_TM
                    else index.last(records - 1))
        blocks, torn = _walk(path, index.end(records), previous, abort)
    elif first is not None:
        found = _candidates(directory, volume)
        if found:
            path = max(found, key=lambda p: p.stat().st_mtime_ns)
            blocks, torn = _walk(path, 0, 0, abort)
            skip = min(first, len(blocks.index))
            size = blocks.index.end() - blocks.index.end(skip)
    lost = dict(blocks=None, tapemarks=None, bytes=None, torn=False)
    names = []                                          # of the files whose labels are in it
    if path is not None:
        kinds = blocks.index.kinds[skip:]
        marks = kinds.count(aws_index.KIND_TM)
        lost.update(blocks=len(kinds) - marks, tapemarks=marks, bytes=size, torn=torn)
        for start, end, _ in tapefiles.groups(blocks.index.kinds, skip):
            try:
                text = tapefiles.named(blocks, start, end, 'HDR1')[1]
            except ValueError:                          # a compressed block cut inside
                lost['torn'] = True
                break
            if text:
                names.append(text[4:21].strip() or None)
    if first is None:
        lost.update(file={'number': None, 'name': None}, more=[])
        return lost
    inside = next((f for f in files if f['first'] <= first <= f['last']), None)
    if inside is None and not files[-1]['complete']:
        inside = files[-1]                              # the rest of the one half committed
    if inside is not None and tapefiles.extends(inside, first):     # the same file
        number, name = inside['number'], inside['name']
    else:                                               # a new one, or one written over
        number = inside['number'] if inside else len(files) + 1
        name = names.pop(0) if names else None
    lost.update(file={'number': number, 'name': name}, more=names[:tapefiles.SHOWN])
    return lost


def given_up(directory, volume, digest, lines=_lines):
    """Why this state of the volume no longer goes back (nor is the order to
    replace it cancelled): RMM gave it up and its replacement follows; None
    while it has not.  A mark with no data set in RMM is not that yet: its
    approval is.  What was carried out is over: the same state may be back.
    lines: as in ordered()."""
    done = carried_out(directory, lines)

    def stands(record):
        return record.get('digest') == digest and mark_key(record) not in done

    def of_volume(name):
        return [r for r in lines(state_path(directory, name)) if r.get('volume') == volume]
    standing = [r for r in of_volume(APPROVALS) if stands(r)]
    if any(r.get('basis') == 'operator' for r in standing):     # D200: a stand-alone library's
        return 'its replacement is ordered already: the server does it within a minute'
    if standing:
        return ('its replacement is already approved (RMM released it, or has no data set on '
                'it)')
    last = (of_volume(RMM_JOURNAL) or [{}])[-1]
    if last.get('action') in ('release-open', 'approve') and stands(last):
        return f'RMM gave it up already ({last["action"]}, {last.get("basis")})'
    return None


def half_way(directory, volume, digest, now=None, lines=None):
    """An order for exactly this state that a cut left half way, asked for
    in the last HALF_WAY seconds: the operator was told to ask again, and the
    server does not replace the volume by itself meanwhile.  Not for ever:
    one that cannot end (the image does not read) would leave it no way out.
    OSError: not known now."""
    order = _pending(_read(directory, lines)).get(volume)
    return (order is not None and order['digest'] == digest
            and (time.time() if now is None else now) - (epoch(order.get('t')) or 0.0) < HALF_WAY)


def _rmm(directory, volume, listed):
    """What the server's own RMM steps left, and the RMM commands that put it
    back (per_drive_release.rmm_left; `listed`, a callable with the fields of
    RMM's last listing)."""
    return rmm_left(directory, volume, listed() if listed is not None else None, back=True)


def room(directory, needed, over=None):
    """over: the file the bytes go in.  What an order cut before left in it
    is room too: it is emptied first."""
    left = over.stat().st_size if over is not None and over.is_file() else 0
    return shutil.disk_usage(directory).free + left >= needed


def _standing(directory, volume, digest, lines, ledger):
    """(its ledger, that state, the open order of exactly that state or
    None, whether only that order's record is missing); RollbackRefused when
    the volume is not one whose write was cut."""
    validate_volume(volume)
    ledger = ledger or Ledger.scan(directory, volume)
    found = _state(ledger)
    if found['state'] == 'NONE':
        raise RollbackRefused(409, f'{volume} has no ledger: never mounted, nothing to take back')
    if digest is not None and found['digest'] != digest:
        raise RollbackRefused(409, f'{volume} is not in that state now ({found["state"]}): read '
                                   'it again')
    order = pending(directory, volume, lines)
    if order is not None and found['state'] == 'CLEAN' and order['root'] == found['digest']:
        return ledger, found, order, True
    if found['state'] == 'REJECTED':
        # What the release takes: its last line damaged, after one that reads.
        released = found['damage']['last'] and ledger.latest is not None
        instead = ('replace it' if cloudstate.unrooted_copy(directory, volume) is None
                   else cloudstate.rebuild_text(volume))
        raise RollbackRefused(409, f'{volume}: line {found["damage"]["line"]} of its ledger cannot '
                                   f'be read ({found["damage"]["reason"]}) and may be a later '
                                   'commit: ' + ('release it (its image may be its last commit) or '
                                                 if released else '') + instead)
    committed = ledger.latest['image']
    image = Path(directory) / f'{volume}.aws'
    if committed['name'] != image.name:
        raise RollbackRefused(409, f'{volume}: its last commit is whole and not published: '
                                   'release it')
    if cloudstate.in_cloud(directory, volume, ledger) is not None:
        raise RollbackRefused(409, cloudstate.recall_text(volume))
    if not reading.plain(image):
        raise RollbackRefused(409, f'{volume}: its image is missing: ' + without_image(
            directory, volume, found['state'], committed, 'replace it'))
    if not found['uncommitted']:
        if image.stat().st_size > committed['size'] + len(aws_format.AWS_SCRATCH_TRAILER):
            raise RollbackRefused(409, f'{volume}: no write was cut and its ledger is older than '
                                       'its image (an etape-state of another copy): put back the '
                                       'etape-state that goes with the image')
        raise RollbackRefused(409, f'{volume}: no write was cut after its last commit: '
                                   + ('nothing to take back (if the server retains it, release it)'
                                      if found['state'] == 'CLEAN' else 'release it'))
    return ledger, found, order if order and order['digest'] == found['digest'] else None, False


def to_take_back(directory, volume, digest=None, scratch=False, lines=_lines, ledger=None):
    """What the order needs of the volume before its image is read:
    _standing()'s answer, or RollbackRefused.  scratch: as in preview();
    lines: as in ordered(); ledger: its Ledger.scan(), of who has it."""
    ledger, found, order, finished = _standing(directory, volume, digest, lines, ledger)
    if scratch and not finished:
        raise RollbackRefused(409, f'{volume} is scratch in its library: it was given back, its '
                                   'files have expired, and the next scratch mount would write '
                                   'over them: it is replaced, not taken back')
    replaces = ordered(directory, volume, found['digest'], lines)
    if replaces is not None:
        raise RollbackRefused(409, f'{volume}: {still_ordered(replaces)}')
    if not finished and (order is None
                         or not half_way(directory, volume, order['digest'], lines=lines)):
        why = given_up(directory, volume, found['digest'], lines)
        if why is not None:
            raise RollbackRefused(409, f'{volume}: {why}: it is replaced, not taken back')
    return ledger, found, order, finished


def _began(directory, volume, ledger, prefix, index):
    """The first record of the cut writes, or None: not known."""
    first = writepoint.read(directory, volume, cut_write(ledger))
    if first not in (None, writepoint.AT_END):
        return first
    if first == writepoint.AT_END or (prefix['tail_bytes'] and not _candidates(directory, volume)):
        # Known, or (an earlier server's volume) its bytes are past the
        # committed ones, and nowhere else (a write inside goes to a
        # candidate, once this tail is cut off).
        return len(index) - bool(prefix.get('final_tapemark_replaced'))
    return None


def _else(ledger, prefix):
    """What is left to the operator when this order does not take the volume
    back.  Its image is the last commit already after a RECOVERY with nothing
    behind it: a release gives that back."""
    if ledger.latest['state'] == 'RECOVERY' and not prefix['tail_bytes']:
        return 'release it (discard_uncommitted) or replace it'
    return 'replace it'


def _look(directory, volume, digest=None, abort=None, scratch=False, listed=None):
    """Everything the view says and the order needs, read from the disk."""
    directory = Path(directory)
    ledger, found, order, finished = to_take_back(directory, volume, digest, scratch)
    committed = dict(ledger.latest['image'])
    rmm = _rmm(directory, volume, listed)
    prefix = committed_prefix(directory, volume, committed, abort=abort)
    if prefix['prefix'] != 'ok':
        raise RollbackRefused(409, f'{volume}: its image does not begin with its last commit '
                                   f'({prefix["prefix"]}): ' + without_image(
                                       directory, volume, found['state'], committed, 'replace it'))
    path = directory / f'{volume}.aws'
    last = _final_tape_mark(path, committed['size']) if prefix.get('final_tapemark_replaced') else b''
    index = aws_index.Index()
    with reading.open_read(path, buffering=0, each=unless(abort, 'view')) as raw:
        try:
            records, _ = aws_index._walk(_Committed(raw, committed['size'], last, abort), 0, 0, None,
                                         index, None)
        except aws_index.LoadRefused as exc:
            raise RollbackRefused(409, f'{volume}: its committed image does not read ({exc}): '
                                       'replace it') from exc
    if records != committed['records']:
        raise RollbackRefused(409, f'{volume}: its committed image does not read as its ledger '
                                   'says: replace it')
    try:
        labelled, files = tapefiles.files(aws_index.IndexedBlocks(path, index))
    except tapefiles.LabelsMisplaced as exc:
        raise RollbackRefused(409, f'{exc}: the server cannot tell its files apart: replace '
                                   'it') from exc
    if not any(f['complete'] or f['blocks'] for f in files):
        raise RollbackRefused(409, f'{volume}: nothing of its files was ever committed: '
                                   + _else(ledger, prefix))
    if order is not None:
        # An order cut after the image changed: what was lost shows no more.
        first, lost, back = order['first'], order['lost'], order['overwritten']
    else:
        first = _began(directory, volume, ledger, prefix, index)
        back = tapefiles.returning(files, index.kinds, first or 0)
        if back is not None:
            back['known'] = first is not None
        lost = _lost(directory, volume, prefix, committed, index, first, files, abort)
    for file in files:
        file['returns'] = bool(back) and file['number'] >= back['from']
    warnings = ['MEMORY']                               # more may have been in memory only
    if back and tapefiles.extends(files[back['from'] - 1], first):
        warnings.append('EXTENDED')                     # the file cut is the one that comes back
    if not files[-1]['complete']:
        warnings.append('INCOMPLETE_FILE')
    if files[-1]['end'] == 'EOV':
        warnings.append('CONTINUES')                    # the data set goes on in another volume
    return dict(directory=directory, ledger=ledger, found=found, order=order, finished=finished,
                committed=committed, prefix=prefix, last=last, first=first, lost=lost, back=back,
                files=files, labelled=labelled, warnings=warnings, rmm=rmm)


def _told(volume, look):
    """What the operator is told, before and after."""
    committed = look['committed']
    return dict(volume=volume, state=look['found']['state'], digest=look['found']['digest'],
                labelled=look['labelled'], files_total=len(look['files']),
                files=tapefiles.told(look['files']),
                committed={'records': committed['records'], 'bytes': committed['size']},
                lost=look['lost'], overwritten=look['back'], warnings=look['warnings'],
                rmm=look['rmm'], resumed=look['order'] is not None)


def preview(directory, volume, abort=None, scratch=False, listed=None):
    """What the order would do, in words and numbers; it only reads.
    RollbackRefused when it would not.  abort (asked between reads): the
    view is given up, its file closed (EvidenceAborted).  scratch: what
    the library's scratch state says of the volume.  listed(): the fields of
    RMM's last listing of it, or None."""
    return _told(volume, _look(directory, volume, abort=abort, scratch=scratch, listed=listed))


# -- the order -----------------------------------------------------------------------------

def _root(volume, image):
    """(digest, bytes) of the new ledger: one CLEAN record, the root its
    publication (Ledger.checkpoint) keeps byte for byte."""
    record = dict(schema=2, seq=1, previous='0' * 64, volume=volume, state='CLEAN',
                  image=dict(image), owner=None)
    checksum = hashlib.sha256(canonical(record)).hexdigest()
    return checksum, canonical(dict(record=record, sha256=checksum)) + b'\n'


def _copy(source, target):
    """source's bytes in target, on disk.  own_name: the name is the order's,
    and whoever ends the order writes the same bytes there."""
    with fence.open_write(target, 'wb', own_name=True) as out:
        while True:
            chunk = source(CHUNK)
            if not chunk:
                break
            out.write(chunk)
        out.fsync()


def _keep_original(directory, volume, folder, original):
    """The cut VOLSER.aws under its name in `folder` too, whole and on disk
    before anything replaces it (the module's step 3)."""
    source, target = directory / f'{volume}.aws', folder / f'{volume}.aws'
    if not reading.absent(target):
        if not os.path.samefile(source, target) and not _is(target, original):
            raise RollbackRefused(409, f'{volume}: {target.name} in {folder.name} is not the '
                                       'original: move it away and ask again')
        return
    fence.sync_file(source)
    try:
        fence.link(source, target)
    except fence.Fenced:
        raise
    except OSError as exc:
        logging.warning('ETAPE %s: no link to its original (%s): it is copied', volume, exc)
        temporary = folder / f'.{volume}.etape-original.tmp'
        if not room(directory, original['size'] + MARGIN, temporary):
            raise RollbackRefused(409, f'{volume}: there is not enough free space to keep a copy '
                                       f'of its original ({original["size"]} bytes)') from exc
        with reading.open_read(source) as stream:
            _copy(stream.read, temporary)
        if not _is(temporary, original):
            raise RecoveryRequired('RECOVERY REQUIRED: the copy of the original differs')
        _confirm(temporary, original, directory)
        replace_file(temporary, target)


def _confirm(path, evidence, directory):
    if not confirm_written(path, evidence, directory):
        raise RecoveryRequired('RECOVERY REQUIRED: THE FILE SERVER DOES NOT HOLD WHAT WAS WRITTEN')


def _is(path, original):
    return path.stat().st_size == original['size'] and _sha256(path) == original['sha256']


def _replace_image(look, volume, order):
    """The committed image in a new file, read back whole, and that file
    over VOLSER.aws (the module's step 4)."""
    directory, committed = look['directory'], look['committed']
    stable = directory / f'{volume}.aws'
    pending_image = directory / _pending_name(volume, order)
    with reading.open_read(stable, buffering=0) as raw:
        image = _Committed(raw, committed['size'], look['last'])
        buffer = bytearray(CHUNK)
        _copy(lambda size: bytes(memoryview(buffer)[:image.readinto(buffer)]), pending_image)
    if _compute_evidence(pending_image, pending_image.name) != dict(committed,
                                                                   name=pending_image.name):
        raise RecoveryRequired('RECOVERY REQUIRED: the new image is not the committed one')
    _confirm(pending_image, committed, directory)
    replace_file(pending_image, stable)
    fence.sync_file(stable)
    sync_directory(directory)
    record_evidence(stable, committed)


def _pending_name(volume, order):
    # A candidate's name: a volume's next publication sweeps one left over.
    return f'.{volume}.{order["id"]}.etape-image.aws'


def rollback(directory, volume, digest, writer_ended=False, operator=None,
             overwritten_returns=None, now=None, scratch=False, listed=None):
    """The order (the module's doc).  Returns its record with what the
    operator is told; RollbackRefused with nothing changed, or (status 500)
    with the volume already back and only its record missing.  After that,
    or any other failure, the caller keeps the volume from the mounts: the
    same order, asked again, ends."""
    if writer_ended is not True:
        raise RollbackRefused(400, 'Say that the job that wrote the volume has ended '
                                   '(writer_ended): the server cannot know it')
    if not operator:
        raise RollbackRefused(400, 'The operator that asks for it is needed')
    directory = Path(directory)
    forget_evidence(directory, {f'{volume}.aws'})
    look = _look(directory, volume, digest, scratch=scratch, listed=listed)
    order, back = look['order'], look['back']
    if not look['finished'] and overwritten_returns != (back['from'] if back else None):
        if back is None:
            raise RollbackRefused(409, f'{volume}: no file of it was being written over')
        which = (f'files {back["from"]} to {back["to"]}' if back['from'] != back['to'] else
                 f'file {back["from"]}')
        raise RollbackRefused(409, f'{volume}: ' + (
            '' if back.get('known', True) else 'it is not known in which file the cut write began (the worst '
                                     'case is file 1): ')
            + f'{which}, which the cut job was writing over, would come back, and RMM and the '
              'catalog may no longer have them: say it with overwritten_returns '
              f'{back["from"]}')
    if not look['finished']:
        order = _do(look, volume, order, operator, now)
    record = dict(_told(volume, look), event='done', id=order['id'], root=order['root'],
                  digest=order['digest'], state=order['state'], operator=operator,
                  folder=order['folder'], quarantine=f'{QUARANTINE}/{order["folder"]}',
                  t=utc_stamp(now), image=look['committed'])
    try:
        fresh = Ledger(directory, volume)
        if fresh.digest != order['root']:
            raise RecoveryRequired('RECOVERY REQUIRED: rollback readback mismatch')
        try:
            publish_committed(fresh)
        except fence.Fenced:
            raise
        except OSError as exc:
            # Back already; the next mount cleans up what is left.
            logging.warning('ETAPE %s went back; its cleanup is left to the next mount: %s',
                            volume, exc)
        # Again: the server's RMM flow may have marked it during the copy.
        record['rmm'] = _rmm(directory, volume, listed)
        _append(directory, {k: v for k, v in record.items() if k != 'files'})
    except fence.Fenced:
        raise
    except (OSError, RecoveryRequired) as exc:
        raise RollbackRefused(500, f'{volume} is back to its last commit, but the order could not '
                                   f'be closed ({exc}): ask for it again') from exc
    return record


def _do(look, volume, order, operator, now):
    """Steps 1 to 5; the order's record."""
    directory, ledger = look['directory'], look['ledger']
    stable, tail = directory / f'{volume}.aws', bool(look['prefix']['tail_bytes'])
    if tail and not room(directory, look['committed']['size'] + MARGIN,
                         directory / _pending_name(volume, order) if order else None):
        raise RollbackRefused(409, f'{volume}: there is not enough free space for its committed '
                                   f'image ({look["committed"]["size"]} bytes and '
                                   f'{MARGIN >> 20} MiB)')
    if order is None:
        name = f'{folder_stamp(now)}-{volume}{SUFFIX}'
        if not reading.absent(directory / QUARANTINE / name):
            raise RollbackRefused(409, f'{volume}: asked a moment ago: try again in a second')
        other = pending(directory, volume)
        if other is not None:                           # of a state that is gone
            _append(directory, dict(other, event='abandoned', t=utc_stamp(now)))
        order = dict(event='open', id=uuid.uuid4().hex, volume=volume, t=utc_stamp(now),
                     state=look['found']['state'], digest=look['found']['digest'],
                     root=_root(volume, look['committed'])[0], operator=operator, folder=name,
                     first=look['first'], lost=look['lost'], overwritten=look['back'],
                     committed=look['committed'],
                     original={'size': stable.stat().st_size, 'sha256': _sha256(stable)}
                     if tail else None)
        _append(directory, order)
    folder = directory / QUARANTINE / order['folder']
    fence.make_dir(folder, parents=True, exist_ok=True)
    fence.write_atomic(folder / ledger.path.name, reading.read_bytes(ledger.path))
    own = directory / _pending_name(volume, order)
    for leftover in volume_files(directory, volume):
        if leftover not in (stable, ledger.path, own):
            fence.sync_file(leftover)
            replace_file(leftover, folder / leftover.name)
    if tail:
        _keep_original(directory, volume, folder, order['original'])
    for changed in (folder, folder.parent, directory):
        sync_directory(changed)
    if tail:
        _replace_image(look, volume, order)
    elif order['original'] is not None and not (
            reading.plain(folder / stable.name) and _is(folder / stable.name, order['original'])):
        logging.warning('ETAPE %s: the cut original is no longer whole in %s', volume, folder.name)
    root, wire = _root(volume, look['committed'])
    if root != order['root']:
        raise RecoveryRequired('RECOVERY REQUIRED: another committed image than the order began with')
    fence.write_atomic(ledger.path, wire)
    return order


def close_open(directory, volumes=None):
    """How each order that did not end stands (the start of the server; a
    release): done when the ledger is the one it was to write, abandoned
    when the volume is in another state than the one it named; one whose
    volume is still that state stays open, to be asked again.  Only the
    journal changes.  The records written."""
    out = []
    for volume, order in sorted(_pending(_read(directory)).items()):
        if volumes is not None and volume not in volumes:
            continue
        try:
            state = _state(Ledger.scan(directory, volume))
        except (OSError, RecoveryRequired, ValueError) as exc:
            logging.warning('ETAPE rollback of %s left open: %s', volume, exc)
            continue
        if state['digest'] == order['digest'] or state['state'] == 'REJECTED':
            logging.warning('ETAPE rollback of %s did not end: the volume is still %s; ask for it '
                            'again', volume, state['state'])
            continue
        ended = state['digest'] == order['root']
        record = dict(order, event='done' if ended else 'abandoned', resumed=True, t=utc_stamp(),
                      quarantine=f'{QUARANTINE}/{order["folder"]}')
        _append(directory, record)
        logging.warning('ETAPE rollback of %s %s after a cut (quarantine %s)', volume,
                        'recorded' if ended else 'abandoned', order['folder'])
        out.append(record)
    return out
