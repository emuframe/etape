"""P14b (design 24): replace approved retained volumes at server startup
and, 32e-3, while it runs (HotReplacement).

A DIRTY volume keeps the image of its last FSYN, but the server refuses it
for good: after a restart ETAPESRV remounts and FSYNs, so handing back that
image could hide a lost write from a job still waiting.  The server's RMM
agent (per_drive_rmmflow) approves a replacement only when no data on
the volume can be needed any more: it came from scratch, or RMM itself
released it with the REPLACE action (every data set on it expired).  The
approval names the exact DIRTY record (the ledger digest), so it can never
replace a later DIRTY of the same volser.

A RECOVERY volume, or one whose ledger the server rejects, only once an
operator has ordered it: the order (ORDERS, one line each) names that exact
state, and opens the same way through RMM.  It ends when the state it names
does, when it is carried out, or with the operator's cancel.  An order back
to its last committed file that a cut left half way stops the replacement of
a DIRTY one for a day (per_drive_rollback.half_way).  The same state
may come back (its image and ledger put back by hand from quarantine): what
was approved or ordered then is over.  So a mark in RMM has an id, its
approval and the replacement carry it, and the order's.

Here, holding the folder lock and before any request is admitted, the
server moves the volume's image, ledger and leftover candidates into
quarantine/<stamp>-<volser>/ (nothing is deleted), writes a new canonical
SL image (VOL1, as initialize_scratch does) and lets the normal startup
recovery root a CLEAN ledger on it.  Each replacement is journalled.
"""
import hashlib
import json
import logging
import os
import threading
from pathlib import Path

import per_drive_cloudstate as cloudstate
import per_drive_cutorder as cutorder
import per_drive_fence as fence
import per_drive_reading as reading
import tape_init
from per_drive_cutorder import QUARANTINE
from per_drive_durability import (Ledger, RecoveryRequired, committed_prefix, leftover,
                                  replace_file, validate_volume)
from per_drive_journals import read_at
from per_drive_layout import ledger_path, state_path
from per_drive_times import by_age, folder_stamp, utc_stamp

APPROVALS = '.etape-replace-approvals.jsonl'
REPLACED = '.etape-replaced.jsonl'
ORDERS = '.etape-replace-orders.jsonl'
RMM_JOURNAL = '.etape-rmm-journal.jsonl'    # per_drive_rmmflow's two
RMM_ERRORS = '.etape-rmm-errors.jsonl'
RESTORED = '.etape-restored.jsonl'          # per_drive_restore's (design 188)
# The texts without which a line of each journal names nothing.
NEEDS = {APPROVALS: ('volume', 'digest'), REPLACED: ('volume', 'digest'),
         ORDERS: ('event', 'id', 'volume', 'digest'),
         RMM_JOURNAL: ('volume', 'action'), RMM_ERRORS: ('volume',),
         RESTORED: ('event', 'id', 'volume', 'folder', 't')}
_SAID = set()                   # (file, line) told already: the passes read them all again


def _skipped(path, line, text):
    if (str(path), line) not in _SAID:
        _SAID.add((str(path), line))
        logging.warning('ETAPE %s: %s', Path(path).name, text)


def whole_lines(data, path):
    """The JSON objects of the whole lines of a journal (path).  What
    follows the last newline is an append a cut left half done, never
    answered; a line that is not one, or lacks a text of NEEDS, is skipped.
    Each is said once, and no reader stops for it (D172: the start of the
    server did)."""
    out, needs = [], NEEDS.get(Path(path).name, ())
    lines = data.split(b'\n')
    if lines[-1]:
        _skipped(path, lines[-1], 'its last line is cut half way and is not read')
    for number, line in enumerate(lines[:-1], start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            if not isinstance(record, dict):
                raise ValueError('not a record')
            for key in needs:
                if not isinstance(record.get(key), str):
                    raise ValueError(f'no {key}')
        except ValueError as exc:
            _skipped(path, line, f'line {number} skipped: {exc}')
            continue
        out.append(record)
    return out


def _lines(path):
    path = Path(path)
    try:
        return whole_lines(reading.read_bytes(path), path)
    except FileNotFoundError:
        return []


# S8 (review of 23-10): each journal kept parsed while its file keeps its
# size and modification time; path -> (mtime_ns, size, records).
_LINES = {}
_LINES_LOCK = threading.Lock()


def read_lines(path):
    """The JSON records of a journal, one a line ([] without the file).
    S8: the agent read every journal again at each RMMQ (~1,300 records,
    5 ms, in the laboratory's 3480 library); now only a file that changed
    is read.  The stat comes before the read, so a record appended in
    between is read now and the next call, seeing another size, reads it
    again.  The list is shared: callers never change it nor its records.
    D172: whole lines only (whole_lines).
    Design 189: the pass of HotReplacement, each minute, reads so too: with
    100,000 lines it took five seconds of a processor each time."""
    path = Path(path)
    stat = reading.stat(path)
    if stat is None:
        return []
    key, mark = str(path), (stat.st_mtime_ns, stat.st_size)
    with _LINES_LOCK:
        cached = _LINES.get(key)
    if cached is not None and cached[0] == mark:
        return cached[1]
    try:
        records = whole_lines(reading.read_bytes(path), path)
    except FileNotFoundError:
        return []
    with _LINES_LOCK:
        _LINES[key] = (mark, records)
    return records


def approvals(directory):
    """The latest approval of each volume: {volume: {digest, basis, t, id
    (of its mark; an earlier version had none) and order (its id, if an
    operator ordered it)}}."""
    return {r['volume']: r for r in read_lines(state_path(directory, APPROVALS))}


def replaced(directory):
    """Every (volume, digest) already replaced."""
    return {(r['volume'], r['digest']) for r in read_lines(state_path(directory, REPLACED))}


def mark_key(record):
    """What ties a mark, its approval and its replacement: the id, or the
    volume and its state in the lines of an earlier version."""
    return record.get('id') or (record['volume'], record.get('digest'))


def carried_out(directory, lines=read_lines):
    """The mark_key() of every approval already carried out."""
    return {mark_key(r) for r in lines(state_path(directory, REPLACED))}


def _record(directory, volume, approval, folder, image, now, **more):
    """The line of a replacement: whose it is, and what was done."""
    whose = {name: approval[name] for name in ('id', 'order') if approval.get(name)}
    return {'volume': volume, 'digest': approval['digest'], 'basis': approval.get('basis'),
            't': utc_stamp(now), 'quarantine': str(folder.relative_to(directory)),
            'new_image': {'size': image.stat().st_size, 'sha256': _sha256(image)}, **whose, **more}


def orders(directory, lines=read_lines):
    """The last line of each volume in the orders journal: {volume: {event
    ('order' or 'cancel'), id, digest, state, operator, t}}.  lines: who
    reads the file (the flow keeps it while it does not change)."""
    return {r['volume']: r for r in lines(state_path(directory, ORDERS))}


def ordered(directory, volume, digest, lines=read_lines):
    """The operator's open order to replace the volume in the state this
    digest names, or None: neither cancelled nor carried out."""
    last = orders(directory, lines).get(volume, {})
    if last.get('event') != 'order' or last['digest'] != digest or any(
            r.get('order') == last['id'] for r in lines(state_path(directory, REPLACED))):
        return None
    return last


def still_ordered(order):
    """Why a volume with an open order neither is released nor goes back."""
    return (f'its replacement was ordered by {order.get("operator")} ({order.get("t")}): cancel '
            'that order first')


def _whole(path, block=1 << 16):
    """The size that a journal has without the half line at its end; None
    when it has none (its end is read, not the journal: design 189)."""
    try:
        stream = reading.open_read(path, buffering=0)
    except FileNotFoundError:
        return None
    with stream:
        at = size = stream.seek(0, os.SEEK_END)
        while at > 0:
            begin = max(0, at - block)
            cut = read_at(stream, begin, at).rfind(b'\n') + 1
            if cut:
                return None if begin + cut == size else begin + cut
            at = begin
    return 0 if size else None


def append(path, *records, short='Short write'):
    """The records, on disk in one write.  A half done one of a cut goes
    first: the new one would join it."""
    path = Path(path)
    fence.make_dir(path.parent, exist_ok=True)
    whole = _whole(path)
    if whole is not None:
        with fence.open_write(path, 'r+b') as stream:
            stream.truncate(whole)
            stream.fsync()
    fence.append_record(path, ''.join(json.dumps(record, sort_keys=True) + '\n'
                                      for record in records).encode('utf-8'), short=short)


def _sha256(path):
    digest = hashlib.sha256()
    with reading.open_read(path) as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def volume_files(directory, volume):
    """The image, the ledger and leftover candidates of one volume
    (09-10: the ledger and its staged copies in etape-state).  OSError when
    the folder does not say: an order never leaves one of them behind."""
    directory = Path(directory)
    pattern = leftover(volume)
    ledger = ledger_path(directory, volume)
    files = [p for p in (directory / f'{volume}.aws', ledger) if not reading.absent(p)]
    for folder in (directory, ledger.parent):
        files += sorted(folder / entry.name for entry in reading.entries(folder)
                        if pattern.fullmatch(entry.name))
    for path in files:
        if not reading.plain(path):
            raise RecoveryRequired(f'RECOVERY REQUIRED: unsafe path {path.name}')
    return files


def pending_template(directory, volume, kind):
    """D100 (#362): where a replacement ('replace') or a stand-alone
    return to scratch ('return') keeps the volume's new template until its
    moves are done, as D64's reclaim keeps its stub (a name volume_files
    does not take)."""
    return cutorder.pending_file(directory, volume, f'etape-{kind}-template')


def write_pending_template(directory, volume, kind):
    """The new template, synced and whole, beside the image."""
    pending = pending_template(directory, volume, kind)
    fence.write_atomic(pending, tape_init.scratch_image(volume))
    return pending


def install_template(directory, volume, pending):
    """The pending template in the image's place in one rename, the
    directory synced, and the CLEAN ledger rooted (startup recovery skips a
    volume without one)."""
    image = cutorder.take_place(directory, volume, pending)
    Ledger(directory, volume).recover()
    return image


def cut_after_moves(directory, volume, kind):
    """D100: a replacement or a return cut after (some of) its moves, to be
    finished; what one cut before them left is removed (cutorder.cut)."""
    return cutorder.cut(directory, volume, f'etape-{kind}-template')


def finish_cut(directory, volume, kind, suffix, now=None):
    """D100: finish one cut_after_moves: what is left of the volume (its
    ledger, a leftover) joins its newest quarantine folder ending in
    -VOLUME+suffix, or a new one; the pending template becomes the image,
    written again if it is not whole (an earlier version wrote it under this
    name); a fresh ledger.  Returns (folder, moved, image); moved is read
    from the folder (the cut lost the digests the first pass had taken)."""
    directory = Path(directory)
    pending = pending_template(directory, volume, kind)
    if reading.read_bytes(pending) != tape_init.scratch_image(volume):
        write_pending_template(directory, volume, kind)
    target = cutorder.join_folder(directory, volume, suffix, now)
    with cutorder.keeping(target):
        for path in volume_files(directory, volume):
            replace_file(path, target / path.name, attempts=cutorder.tries(path))
        image = install_template(directory, volume, pending)
        moved = {path.name: {'size': path.stat().st_size, 'sha256': _sha256(path), 'from': 'read'}
                 for path in sorted(target.iterdir()) if reading.plain(path)}
    return target, moved, image


def journal_installed(directory, volume, approval, now=None):
    """P3-4 (REV5-1111): a replacement cut after its template took the
    image's place (install_template) and before its journal record.  A
    folder of the volume in quarantine (-VOLUME, the newest first) holds
    the approved ledger (the approval names its last record's digest or,
    D173, for a rejected ledger, whose last line may not even read, the
    file's), and the volume is the template with a CLEAN ledger, or none yet (cut
    before install_template rooted it: rooted now).  Without the record
    the RMM flow's approve -> confirm-replace / return-scratch never ran,
    and RMM kept the volume held or pending replacement.  The record,
    marked resumed, or None when no folder holds the approved ledger."""
    directory = Path(directory)
    image, quarantine = directory / f'{volume}.aws', directory / QUARANTINE
    if reading.absent(image):
        return None
    name = ledger_path(directory, volume).name
    for folder in reversed(by_age(quarantine / entry.name for entry in reading.entries(quarantine)
                                  if entry.name.endswith(f'-{volume}'))):
        try:
            last = (_lines(folder / name) or [{}])[-1]
            if approval['digest'] in (last.get('sha256'), _sha256(folder / name)):
                break
        except OSError:
            continue
    else:
        return None
    if Ledger(directory, volume).latest is None:
        Ledger(directory, volume).recover()
    cloudstate.retire_copy(directory, volume, folder, now)
    moved = {path.name: {'size': path.stat().st_size, 'sha256': _sha256(path), 'from': 'read'}
             for path in sorted(folder.iterdir()) if reading.plain(path)}
    record = _record(directory, volume, approval, folder, image, now, moved=moved,
                     last_record=last.get('record'), committed_prefix=None, resumed=True)
    append(state_path(directory, REPLACED), record)
    logging.warning('ETAPE replacement of %s journalled after a cut (quarantine %s)',
                    volume, record['quarantine'])
    return record


def refuse_unrooted(directory, volume):
    """Design 146.5: RecoveryRequired for a volume with a copy in the cloud
    and no valid ledger: the copy may be all that is left of it, and a new
    tape in its place would hide it."""
    if cloudstate.unrooted_copy(directory, volume) is not None:
        raise RecoveryRequired(f'RECOVERY REQUIRED: {cloudstate.rebuild_text(volume)}')


def _of_this_state(directory, volume, approval):
    """The approval is for the ledger that a cut replacement had not moved
    yet, or it had: only an approved one is."""
    if reading.absent(ledger_path(directory, volume)):
        return True
    ledger = Ledger.scan(directory, volume)
    return approval['digest'] in (ledger.digest, ledger.file_sha256)


def replace_one(directory, volume, approval, now=None):
    """Replace one approved volume; the journal record, or None when skipped.
    D100 (#362): D64's order: the new template synced under a pending name
    first, then the moves, then one rename; a pass after a cut in the moves
    finishes it (finish_cut), and P3-4 one cut after the rename and before
    the record (journal_installed)."""
    directory = Path(directory)
    validate_volume(volume)
    if cut_after_moves(directory, volume, 'replace'):
        if not _of_this_state(directory, volume, approval):
            return None                         # approved another state
        target, moved, image = finish_cut(directory, volume, 'replace', '', now)
        cloudstate.retire_copy(directory, volume, target, now)
        record = _record(directory, volume, approval, target, image, now, moved=moved,
                         last_record=None, committed_prefix=None, resumed=True)
        append(state_path(directory, REPLACED), record)
        logging.warning('ETAPE replacement of %s finished after a cut (quarantine %s)',
                        volume, record['quarantine'])
        return record
    try:
        ledger = Ledger(directory, volume)      # RecoveryRequired if unreadable
    except RecoveryRequired:
        # D131 (#405): a ledger the server rejects is replaced only by an
        # approval of exactly that file (its SHA-256): the operator's (design
        # 69), or RMM's flow for the operator's order.
        ledger = Ledger.scan(directory, volume)
        if ledger.damage is None and ledger.latest is not None:
            raise
        if ledger.file_sha256 != approval['digest']:
            return None                         # approved another state
        refuse_unrooted(directory, volume)
    else:
        if ledger.latest is None or ledger.latest['state'] == 'CLEAN':
            return journal_installed(directory, volume, approval, now)
        # D131: RECOVERY too, by the operator's order.
        if ledger.latest['state'] not in ('DIRTY', 'RECOVERY'):
            return None                         # nothing (or no longer) retained
        if ledger.digest != approval['digest']:
            return None                         # approved a different state
        if ledger.latest['state'] == 'DIRTY' and approval.get('basis') != 'operator':
            from per_drive_rollback import half_way     # it imports this module
            if half_way(directory, volume, ledger.digest):
                return None                     # the operator is taking it back
    files = volume_files(directory, volume)
    # P21-4 (design 35.3 point 5): the image of the last FSYN is the first
    # `size` bytes of VOLSER.aws; an append cut short leaves a tail after
    # them, kept in quarantine (evidence), never trimmed here.
    prefix = (committed_prefix(directory, volume, ledger.latest['image'])
              if ledger.latest is not None else {'prefix': 'no ledger record', 'tail_bytes': 0})
    if prefix['prefix'] not in ('ok', 'not published'):
        logging.warning('ETAPE replacement of %s: committed image prefix %s', volume, prefix['prefix'])
    moved = {}
    with cutorder.moves(directory, volume, cutorder.REPLACE, tape_init.scratch_image(volume),
                        folder_stamp(now)) as (pending, target):
        for path in files:
            moved[path.name] = {'size': path.stat().st_size, 'sha256': _sha256(path)}
            replace_file(path, target / path.name, attempts=cutorder.tries(path))
        # Root the CLEAN ledger now (install_template): startup recovery skips
        # a volume without one (ledgers are made at first mount), and the
        # guard confirms in RMM only a CLEAN ledger, which RMM would never
        # mount: a deadlock.
        image = install_template(directory, volume, pending)
    cloudstate.retire_copy(directory, volume, target, now)
    record = _record(directory, volume, approval, target, image, now, moved=moved,
                     last_record=ledger.latest, committed_prefix=prefix)
    append(state_path(directory, REPLACED), record)
    return record


def replace_approved(directory, volumes=None):
    """At startup, before recovery: every approved, still-matching state.
    Returns the journal records; a failure on one volume is logged and the
    others go on (it stays retained, as before)."""
    done = carried_out(directory)
    out = []
    for volume, approval in sorted(approvals(directory).items()):
        if volumes is not None and volume not in volumes:
            continue
        if mark_key(approval) in done:
            # Replaced by a build that left the ledger to the first mount:
            # root it now (idempotent; nothing else is touched).
            try:
                if (reading.absent(ledger_path(directory, volume))
                        and not reading.absent(Path(directory) / f'{volume}.aws')):
                    Ledger(directory, volume).recover()
                    logging.warning('ETAPE rooted the CLEAN ledger of replaced volume %s', volume)
            except (RecoveryRequired, OSError, ValueError) as exc:
                logging.error('ETAPE ledger of replaced volume %s not rooted: %s', volume, exc)
            continue
        try:
            record = replace_one(directory, volume, approval)
        except (RecoveryRequired, OSError, ValueError) as exc:
            logging.error('ETAPE replacement of %s not done: %s', volume, exc)
            continue
        if record is not None:
            logging.warning('ETAPE replaced volume %s (quarantine %s)', volume, record['quarantine'])
            out.append(record)
    return out


class HotReplacement:
    """32e-3 (design 32.11): replace approved volumes while the server
    runs, not only at startup (a DIRTY waited for the next restart).

    Every `interval` seconds, each approval not yet replaced: the catalog
    reserves the volume (hold_retained: retained, its session gone, or a
    startup refusal; a MNTS of it waits), nothing in memory holds it
    (busy), replace_one does what startup does (quarantine, a new SL image,
    a CLEAN ledger, the journal), and the volume leaves retention (the
    catalog entry, the monitor's startup entry).  The approval names the
    exact state, so nothing newer is ever replaced; a failure leaves
    the volume retained and is tried again on a later pass.
    """

    def __init__(self, directory, catalog, monitor=None, volumes=None, busy=None, emit=None,
                 interval=60.0, standalone=None):
        self.directory = Path(directory)
        self.standalone = standalone        # D200: the scratch catalog of a stand-alone library
        self.catalog, self.monitor, self.volumes = catalog, monitor, volumes
        self.busy = busy or (lambda volume: False)
        self.emit = emit or (lambda event: None)
        self.interval = interval
        self._stop = threading.Event()
        self._thread = None

    def run_once(self):
        """One pass; the journal records of the volumes replaced."""
        done = carried_out(self.directory)
        out = []
        volumes = self.volumes() if callable(self.volumes) else self.volumes
        for volume, approval in sorted(approvals(self.directory).items()):
            if self._stop.is_set():
                break
            if volumes is not None and volume not in volumes:
                continue
            if mark_key(approval) in done:
                continue
            if self.busy(volume) or not self.catalog.hold_retained(volume):
                continue                        # in use: a later pass
            record = None
            try:
                if not self.busy(volume):
                    record = replace_one(self.directory, volume, approval)
                    if record is not None and self.standalone is not None:
                        self.standalone.replaced(volume)    # still held: no write yet
            except fence.Fenced:
                raise                           # HA2 2.2: the pass ends
            except (RecoveryRequired, OSError, ValueError) as exc:
                logging.error('ETAPE hot replacement of %s not done: %s', volume, exc)
            finally:
                self.catalog.end_retained(volume, record is not None)
            if record is None:
                continue
            if self.monitor is not None:
                self.monitor.forget(volume)
            logging.warning('ETAPE replaced volume %s while running (quarantine %s)',
                            volume, record['quarantine'])
            self.emit({'event': 'volume_replaced', 'volume': volume, 'hot': True,
                       'quarantine': record['quarantine'], 'moved': sorted(record['moved'])})
            out.append(record)
        return out

    def _run(self):
        while not self._stop.wait(self.interval):
            try:
                self.run_once()
            except fence.Fenced as exc:          # HA2 2.2: no write permit
                logging.error('ETAPE hot replacement ends: %s', exc)
                return
            except Exception:
                logging.exception('ETAPE hot replacement pass failed')

    def start(self):
        self._thread = threading.Thread(target=self._run, name='etape-hot-replacement', daemon=True)
        self._thread.start()
        return self

    def close(self, timeout=60.0):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
