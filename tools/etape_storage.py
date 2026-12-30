"""Try a folder before it holds a tape library: a disk, or a NAS (NFS, SMB).

    python tools/etape_storage.py FOLDER [--writers N] [--mb N] [--files N]
                                         [--json OUT]
    python tools/etape_storage.py FOLDER --crash-write JOURNAL [--max-mb N]
    python tools/etape_storage.py FOLDER --crash-verify JOURNAL

The first form takes about a minute.  It works only inside a folder of its
own, FOLDER/etape-storage-<id>, which it removes at the end, and says:

- what the folder is stored on, and the mount options that can lose data;
- whether it does what the server needs: exclusive creation, append and
  flush, a rename over a file that exists;
- how fast it is as the server uses a folder of another machine: 512 KB
  appended at a time, every 8 MB (less with more than 64 writers) flushed and
  read back, by one writer and by --writers at once (each writes that much at
  least); 512 KB flushed alone (a synchronize), and a small file replaced (a
  ledger);
- how many renames were denied for a moment (an antivirus, an indexer), and
  how long a folder of --files names takes to list.

The second and the third try a file server that stops.  --crash-write
appends numbered records and writes each one's number to JOURNAL, a file on
a disk of THIS computer, once the flush has ended.  Stop or restart the file
server meanwhile; the write ends with an error, with Ctrl+C or at --max-mb
(10240: nobody stopped it).  When the folder is back, --crash-verify reads the
records: one that JOURNAL says was flushed and is not there means the file
server confirms data it has not stored, and it must not hold tapes.  Nothing
here can try a power cut of the file server: only its maker can say that its
cache survives one.

Exit 0: usable.  1: a usage error.  2: do not use this folder.
"""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'python_server'))

import per_drive_rawio as rawio  # noqa: E402
import per_drive_reading as reading  # noqa: E402
import per_drive_storage as storage  # noqa: E402
from per_drive_durability import sync_directory  # noqa: E402
from per_drive_fileowner import no_folder  # noqa: E402
from per_drive_store import PerDriveStore, group_for  # noqa: E402

BLOCK = 512 * 1024
SLOW_FLUSH_MS = 100.0           # a synchronize over this holds the drive back
FLUSHES = 128                   # of 512 KB alone: with 100 or fewer, the 99th is the worst one
SLOW_GROUP_MS = 10_000.0        # z/OS waits 60 s for a write request, a group's end included
LOST_GROUP_MS = 45_000.0
RECORD = struct.Struct('>Q32s')
RECORD_SIZE = 64 * 1024
MARKER = 'etape-storage-crash.dat'


def percentiles(values):
    ordered = sorted(values)
    return {'n': len(ordered),
            'p50': round(ordered[len(ordered) // 2], 2),
            'p99': round(ordered[min(len(ordered) - 1, int(0.99 * len(ordered)))], 2),
            'max': round(ordered[-1], 2)}


def group_of(writers):
    """The write requests that a flush of the server covers with so many
    tapes mounted."""
    return max(1, group_for(PerDriveStore, writers) // BLOCK)


def append_flushed(path, blocks, times, failures, group, read_back):
    """`blocks` appends of 512 KB, each opened, written and closed as the
    server stores a write request; every `group` of them, and the last ones,
    are flushed and (read_back) read from the folder and compared, as it does
    on network storage; with the file locked where it locks it (NFS 4).  The
    times are those of a group's end."""
    data = os.urandom(BLOCK)
    sure = 0
    try:
        for number in range(1, blocks + 1):
            with open(path, 'ab') as stream:
                if storage.fence.locks_files(path):
                    storage.fence.lock(stream)
                stream.write(data)
                if number % group and number < blocks:
                    continue
                started = time.perf_counter()
                stream.flush()
                os.fsync(stream.fileno())
            if read_back:
                again = hashlib.sha256()
                for chunk in rawio.read_back(path, sure, number * BLOCK):
                    again.update(chunk)
                if again.digest() != hashlib.sha256(data * (number - sure // BLOCK)).digest():
                    raise OSError('what is read back is not what was written and flushed')
                sure = number * BLOCK
            times.append((time.perf_counter() - started) * 1000)
    except OSError as exc:
        failures.append(str(exc))


def writers_at_once(folder, name, writers, megabytes, group=1, read_back=False):
    """`writers` files NAME-n at once, `megabytes` in all (a group each at
    least): MB/s and the times."""
    blocks = max(group, megabytes * 2 // writers)
    times, failures = [], []
    threads = [threading.Thread(target=append_flushed,
                                args=(folder / f'{name}-{n}.aws', blocks, times, failures,
                                      group, read_back))
               for n in range(writers)]
    started = time.perf_counter()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    seconds = time.perf_counter() - started
    if failures:
        raise OSError(failures[0])
    for n in range(writers):
        size = os.stat(folder / f'{name}-{n}.aws').st_size
        if size != blocks * BLOCK:
            raise OSError(f'a file has {size} bytes, not {blocks * BLOCK}')
    return {'writers': writers, 'mb_per_second': round(writers * blocks * BLOCK / 1e6 / seconds, 1),
            'flush_ms': percentiles(times)}


def replaced(folder, rounds):
    """A small file written and renamed over the last one, as a ledger's
    checkpoint: the times, and how many renames were denied for a moment."""
    target, times, denied = folder / 'ledger', [], 0
    for number in range(rounds):
        started = time.perf_counter()
        temporary = folder / f'ledger.{number}.tmp'
        with open(temporary, 'xb') as stream:
            stream.write(b'x' * 600)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(20):
            try:
                os.replace(temporary, target)
                break
            except PermissionError:
                denied += 1
                if attempt == 19:
                    raise
                time.sleep(0.05)
        sync_directory(folder)
        times.append((time.perf_counter() - started) * 1000)
    return {'replace_ms': percentiles(times), 'denied_for_a_moment': denied}


def listing(folder, files):
    names = folder / 'names'
    names.mkdir()
    started = time.perf_counter()
    for number in range(files):
        (names / f'V{number:05d}').touch()
    made = time.perf_counter() - started
    started = time.perf_counter()
    seen = sum(1 for _ in os.scandir(names))
    seconds = time.perf_counter() - started
    if seen != files:
        raise OSError(f'{seen} names are listed, not {files}')
    return {'files': files, 'create_ms_each': round(made * 1000 / files, 2),
            'list_ms': round(seconds * 1000, 1)}


def measure(folder, writers, megabytes, files):
    """(the results, the reasons not to use it, the warnings)."""
    where = storage.describe(folder)
    if where.fstype == storage.AUTOMOUNT:
        raise OSError(f'{folder}: nothing is mounted on it (an automount that could not mount it): '
                      'does the file server answer?')
    result = {'folder': str(folder), 'kind': where.kind, 'file_system': where.fstype,
              'source': where.source, 'options': list(where.options)}
    problems = [f'it is mounted with {option}, which can lose data or locks without an error'
                for option in storage.refused_options(where)]
    warnings = []
    own = folder / f'etape-storage-{uuid.uuid4().hex[:12]}'
    own.mkdir()
    try:
        try:
            result['check_ms'], again = storage.check(own)
            again = again and storage.takes_groups(where)        # as the server (check_storage)
            result['read_back'] = again
            result['flush_ms'] = writers_at_once(own, 'flush', 1, FLUSHES // 2)['flush_ms']
            result['one_writer'] = writers_at_once(own, 'one', 1, megabytes,
                                                   group_of(1) if again else 1, again)
            if writers > 1:
                result['many_writers'] = writers_at_once(own, 'many', writers, megabytes,
                                                         group_of(writers) if again else 1, again)
            result['ledger'] = replaced(own, 100)
            result['listing'] = listing(own, files)
        except (OSError, ValueError) as exc:
            problems.append(str(exc))
        else:
            flush = result['flush_ms']
            if flush['p99'] > SLOW_FLUSH_MS:
                warnings.append(f'one flush in a hundred takes {flush["p99"]:.0f} ms or more: each '
                                'synchronize of a tape waits for one')
            if (where.kind == storage.NETWORK and storage.takes_groups(where)
                    and not result['read_back']):
                warnings.append('its files cannot be read past the cache of this system: the server '
                                'flushes each write, which is slower')
            most = result.get('many_writers', result['one_writer'])
            if most['flush_ms']['max'] > LOST_GROUP_MS:
                problems.append(f'with {most["writers"]} writers a request took '
                                f'{most["flush_ms"]["max"] / 1000:.0f} s: z/OS gives one up at 60 s')
            elif most['flush_ms']['max'] > SLOW_GROUP_MS:
                warnings.append(f'with {most["writers"]} writers a request took '
                                f'{most["flush_ms"]["max"] / 1000:.0f} s, and z/OS gives one up at '
                                '60 s: use fewer drives at once, and try with --writers')
            if result['ledger']['denied_for_a_moment']:
                warnings.append(f'{result["ledger"]["denied_for_a_moment"]} renames were denied for '
                                'a moment: leave this folder out of the antivirus and the indexer')
    finally:
        shutil.rmtree(own, ignore_errors=True)
    if own.exists():
        warnings.append(f'{own} could not be removed: remove it by hand')
    return result, problems, warnings


def record(number):
    """One 64 KB record whose bytes say its number and their own SHA-256."""
    body = hashlib.shake_256(str(number).encode()).digest(RECORD_SIZE - RECORD.size)
    return RECORD.pack(number, hashlib.sha256(body).digest()) + body


def crash_write(folder, journal, limit=None):
    """Append records until an error, Ctrl+C or `limit`; the last number
    JOURNAL holds is flushed.  Returns (records flushed, the error or None)."""
    path = folder / MARKER
    number, error = 0, None
    with open(journal, 'x', encoding='ascii') as said:
        try:
            with open(path, 'xb'):
                pass
        except BaseException:
            said.close()
            journal.unlink()                    # it says nothing yet
            raise
        try:
            while limit is None or number < limit:
                with open(path, 'ab') as stream:
                    stream.write(record(number + 1))
                    stream.flush()
                    os.fsync(stream.fileno())
                number += 1
                said.write(f'{number}\n')
                said.flush()
                os.fsync(said.fileno())
        except KeyboardInterrupt:
            pass
        except OSError as exc:
            error = str(exc)
    return number, error


def crash_verify(folder, journal):
    """(records the journal says were flushed, the first one lost or None)."""
    numbers = journal.read_text(encoding='ascii').split()
    flushed = int(numbers[-1]) if numbers else 0
    path = folder / MARKER
    try:                                # not what this computer remembers of it
        with contextlib.closing(rawio.read_back(path, 0, RECORD_SIZE)) as first:
            next(first, None)
        past_cache = True
    except rawio.UnbufferedIOError:
        past_cache = False
        print('WARNING: this folder is read through the cache of this computer: to be sure, run '
              '--crash-verify from another one')
    with reading.open_read(path) as stream:
        for number in range(1, flushed + 1):
            start = (number - 1) * RECORD_SIZE
            got = (b''.join(rawio.read_back(path, start, start + RECORD_SIZE)) if past_cache
                   else stream.read(RECORD_SIZE))
            if got != record(number):
                return flushed, number
    return flushed, None


def show(result, problems, warnings):
    source = f' ({result["file_system"]} {result["source"]})' if result['file_system'] else ''
    print(f'{result["folder"]}: {result["kind"]}{source}')
    for key, label in (('one_writer', 'One writer'), ('many_writers', 'Writers at once')):
        if key in result:
            row = result[key]
            size = group_of(row['writers']) * BLOCK / (1 << 20)
            what = f'{size:g} MB flushed and read back' if result['read_back'] else 'each write flushed'
            print(f'  {label} ({row["writers"]}): {row["mb_per_second"]} MB/s; {what} in '
                  f'{row["flush_ms"]["p50"]} ms, {row["flush_ms"]["max"]} ms at worst')
    if 'flush_ms' in result:
        row = result['flush_ms']
        print(f'  512 KB flushed: {row["p50"]} ms, {row["p99"]} ms at worst in a hundred')
    if 'ledger' in result:
        row = result['ledger']
        print(f'  A ledger replaced: {row["replace_ms"]["p50"]} ms, '
              f'{row["denied_for_a_moment"]} renames denied for a moment')
    if 'listing' in result:
        row = result['listing']
        print(f'  {row["files"]} names listed in {row["list_ms"]} ms')
    for text in warnings:
        print(f'WARNING: {text}')
    for text in problems:
        print(f'DO NOT USE IT: {text}')
    if not problems:
        print('It can hold a tape library.  Not tried here: a restart of the file server '
              '(--crash-write) and a power cut.' if result['kind'] == storage.NETWORK
              else 'It can hold a tape library.')


def main(argv=None):
    parser = argparse.ArgumentParser(prog='etape_storage.py', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--writers', type=int, default=8, help='writers at once (8)')
    parser.add_argument('--mb', type=int, default=256, help='megabytes of each measure (256)')
    parser.add_argument('--files', type=int, default=1000, help='names in the listing (1000)')
    parser.add_argument('--json', type=Path, metavar='OUT', help='write the figures to a file')
    parser.add_argument('--crash-write', type=Path, metavar='JOURNAL')
    parser.add_argument('--crash-verify', type=Path, metavar='JOURNAL')
    parser.add_argument('--max-mb', type=int, default=10240,
                        help='megabytes at which --crash-write ends by itself (10240)')
    args = parser.parse_args(argv)
    why = no_folder(args.folder)
    if why:
        print(f'etape_storage.py: {why}', file=sys.stderr)
        return 1
    if not (1 <= args.writers <= 256 and 1 <= args.mb <= 65536 and 1 <= args.files <= 100000):
        print('etape_storage.py: --writers is 1-256, --mb 1-65536 and --files 1-100000',
              file=sys.stderr)
        return 1
    if not 1 <= args.max_mb <= 1048576:
        print('etape_storage.py: --max-mb is 1-1048576', file=sys.stderr)
        return 1
    try:
        if args.crash_write:
            limit = args.max_mb * (1 << 20) // RECORD_SIZE
            number, error = crash_write(args.folder, args.crash_write, limit)
            print(f'{number} records flushed' + (f'; then: {error}' if error else ''))
            if number == limit:
                print(f'It ended at --max-mb {args.max_mb}.  If the file server did not stop '
                      'meanwhile, nothing was tried: give more')
            print(f'When the folder is back: etape_storage.py {args.folder} --crash-verify '
                  f'{args.crash_write}')
            return 0
        if args.crash_verify:
            flushed, lost = crash_verify(args.folder, args.crash_verify)
            if lost is not None:
                print(f'DO NOT USE IT: record {lost} of {flushed} flushed is not there')
                return 2
            print(f'The {flushed} records flushed are all there.  Remove '
                  f'{args.folder / MARKER} and {args.crash_verify}.')
            return 0
        result, problems, warnings = measure(args.folder.resolve(), args.writers, args.mb,
                                             args.files)
    except (OSError, ValueError) as exc:
        print(f'etape_storage.py: {exc}', file=sys.stderr)
        return 2
    show(result, problems, warnings)
    if args.json:
        args.json.write_text(json.dumps(dict(result, problems=problems, warnings=warnings),
                                        indent=1) + '\n', encoding='utf-8')
    return 2 if problems else 0


if __name__ == '__main__':
    raise SystemExit(main())
