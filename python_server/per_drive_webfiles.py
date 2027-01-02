"""DEF-7: the built web (web/dist), served whole: a build, or the one
before it, never half of one.

The web is kept in memory, and a request only looks its name up there: no
path of a request reaches the disk.  `npm run build` empties the folder,
writes its files one by one and, at the end, etape-web.json: the name, size
and SHA-256 of each.  A build is taken only when every one of them is there
and is the one listed, all at once; until then the one before goes on.  The
folder is looked at when a request comes, at most every LOOK_SECONDS.

- The assets of the build before stay: a tab still open on it asks for
  them.  Only of one build back.
- A web with no manifest (built before it existed) is read at the start of
  the server, when the files its index names are there, and never later:
  nothing says when it is whole.
- A text file that git gave other line endings (core.autocrlf) is served as
  it was built: without them it is the one the manifest names, byte for
  byte.
- A text file has a gzip copy too, when it is smaller, for a request that
  takes it.  It is made from the bytes in memory, once for each build and in
  a thread of its own: until it is there the file goes as it is.

The manifest is no signature: it guards from a half made copy, not from who
may write in the folder.  Nothing here fails a server: with no web to serve,
/ui/ says why (404) and the log has the detail.
"""
import gzip
import hashlib
import json
import logging
import os
from pathlib import Path, PurePosixPath
import re
import threading
import time

MANIFEST = 'etape-web.json'
SCHEMA = 1
INDEX = 'index.html'
ASSETS = 'assets/'
LIMIT = 64 << 20            # bytes of a build
FILES = 5000
LOOK_SECONDS = 2.0
TOLD = 5                    # names given in the log
TEXT = frozenset(('.css', '.html', '.js', '.json', '.map', '.mjs', '.svg', '.txt'))
PACKER = 'etape-web-gzip'   # the thread that makes the gzip copies
ACCEPTED = 1000             # characters of Accept-Encoding that are read; a browser sends some 30
# A weight of Accept-Encoding that is not zero (RFC 9110, 12.4.2).
WEIGHT = re.compile(r'1(?:\.0{0,3})?|0\.(?!0+$)[0-9]{1,3}')
NOT_BUILT = 'The web is not built (web/dist)'
NOT_WHOLE = 'The web is not complete: see the log of the server'
# What the index names of its own web (Vite's base is /ui/).
NAMED = re.compile(rb'(?:src|href)="/ui/([^"?#]+)"')


class WebNotServed(ValueError):
    """There is no whole web to serve; the text says why."""


def _read(path):
    with open(path, 'rb') as stream:
        return stream.read(LIMIT + 1)


def _mark(folder):
    """What tells one manifest from the next."""
    found = (folder / MANIFEST).stat()
    return found.st_mtime_ns, found.st_size, found.st_ino


def _inside(folder, name):
    path = folder / name
    if not path.resolve().is_relative_to(folder):
        raise WebNotServed(f'{name} leads out of the folder')
    return path


def _some(names):
    more = len(names) - TOLD
    return ', '.join(names[:TOLD]) + (f' and {more} more' if more > 0 else '')


def _listed(folder):
    """[(name, size, sha256)] of the manifest, its names checked."""
    try:
        listed = json.loads(_read(folder / MANIFEST))
        if listed['schema'] != SCHEMA:
            raise ValueError(f'schema {listed["schema"]!r}')
        files = [(f['name'], f['size'], f['sha256']) for f in listed['files']]
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise WebNotServed(f'{MANIFEST} does not read ({exc!r})') from exc
    for name, size, digest in files:
        if (not isinstance(name, str) or not name or re.search(r'[\\:\0]', name)
                or name.startswith('/') or {'', '.', '..'} & set(name.split('/'))
                or type(size) is not int or size < 0 or not isinstance(digest, str)):
            raise WebNotServed(f'{MANIFEST} names no file of a web: {name!r}')
    if len(files) > FILES or sum(size for _, size, _ in files) > LIMIT:
        raise WebNotServed(f'too large for a web: {len(files)} files')
    if INDEX not in {name for name, _, _ in files}:
        raise WebNotServed(f'{MANIFEST} has no {INDEX}')
    return files


def read_build(folder):
    """({name: bytes}, [the names whose line endings were put back]) of the
    whole build in `folder`; WebNotServed, or OSError, when it is not."""
    folder = Path(folder).resolve()
    files, wrong, endings = {}, [], []
    for name, size, digest in _listed(folder):
        try:
            data = _read(_inside(folder, name))
        except FileNotFoundError:
            wrong.append(f'{name} (missing)')
            continue
        if hashlib.sha256(data).hexdigest() != digest:
            data = data.replace(b'\r\n', b'\n')
            if hashlib.sha256(data).hexdigest() != digest:
                wrong.append(f'{name} (another)')
                continue
            endings.append(name)
        if len(data) != size:
            raise WebNotServed(f'{MANIFEST}: the size of {name} is not {size}')
        files[name] = data
    if wrong:
        raise WebNotServed(f'files that are not those of {MANIFEST}: {_some(wrong)}')
    return files, endings


def _read_unlisted(folder):
    """The web of a folder with no manifest, as it is; WebNotServed when a
    file its index names is not there."""
    paths, total = {}, 0
    for where, _, names in os.walk(folder):
        for name in names:
            path = Path(where) / name
            if not path.resolve().is_relative_to(folder) or not path.is_file():
                continue
            total += path.stat().st_size
            paths[path.relative_to(folder).as_posix()] = path
            if total > LIMIT or len(paths) > FILES:
                raise WebNotServed(f'too large for a web: more than {LIMIT >> 20} MiB or '
                                   f'{FILES} files')
    if INDEX not in paths:
        raise WebNotServed(f'{INDEX} leads out of the folder')
    files = {name: _read(path) for name, path in paths.items()}
    missing = [name for name in (n.decode('utf-8', 'replace') for n in NAMED.findall(files[INDEX]))
               if name not in files]
    if missing:
        raise WebNotServed(f'{INDEX} names files that are not there: {_some(missing)}')
    return files


def takes_gzip(fields):
    """Whether a request with these Accept-Encoding fields (a list, or None)
    takes gzip: by its name, or as "*" when it is not named.  With no field,
    or with a weight that does not read, it is not sent: anyone takes the
    file as it is.  Nor with more than ACCEPTED characters: /ui/ asks for no
    token, and a megabyte of commas would cost seconds of the process that
    serves the tapes."""
    fields = ','.join(fields or ())
    if len(fields) > ACCEPTED:
        return False
    takes = {}
    for one in fields.lower().split(','):
        coding, *parameters = (part.strip() for part in one.split(';'))
        weights = [value.strip() for name, _, value in (p.partition('=') for p in parameters)
                   if name.strip() == 'q']
        takes[coding] = all(WEIGHT.fullmatch(weight) for weight in weights)
    return takes.get('gzip', takes.get('*', False))


def _pack(files, packed):
    """Into `packed`, the gzip copy of each text file that is smaller so."""
    for name, data in files.items():
        if name not in packed and PurePosixPath(name).suffix.lower() in TEXT:
            made = gzip.compress(data, 9, mtime=0)
            if len(made) < len(data):
                packed[name] = made


class WebFiles:
    """The web of a folder, for the management API."""

    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        # (the build, the assets before it, {name: gzip copy} of both)
        self._web = {}, {}, {}
        self._taken = None                              # the _mark of its manifest
        self._why, self._told, self._next = NOT_BUILT, None, 0.0
        self._lock = threading.Lock()
        self._look(start=True)

    def get(self, name):
        """(name, bytes, its gzip copy or None) of the file a request under
        /ui/ is for (the app's own routes, with no dot, are its index), or
        None.  WebNotServed when there is no web."""
        self._look()
        files, before, packed = self._web
        if not files:
            raise WebNotServed(self._why)
        if '..' in re.split(r'[\\/]', name):
            return None
        path = PurePosixPath(name)
        for found in (files, before):
            if str(path) in found:
                return str(path), found[str(path)], packed.get(str(path))
        return None if '.' in path.name else (INDEX, files[INDEX], packed.get(INDEX))

    def _look(self, start=False):
        """Takes the build in the folder if it is another one and whole; one
        request looks, the others are served what there is."""
        if time.monotonic() < self._next or not self._lock.acquire(blocking=False):
            return
        try:
            self._take(start)
        except FileNotFoundError as exc:
            self._tell(f'a file went while it was read ({exc.filename})')
        except (OSError, ValueError) as exc:
            self._tell(str(exc))
        finally:
            self._next = time.monotonic() + LOOK_SECONDS
            self._lock.release()

    def _take(self, start):
        try:
            mark = _mark(self.folder)
        except (FileNotFoundError, NotADirectoryError):
            # Being built, not built, or built before there was a manifest.
            if self._web[0] or not (self.folder / INDEX).is_file():
                return
            if not start:
                self._tell(f'no {MANIFEST}: a web without it is read when the server starts')
                return
            files, endings = _read_unlisted(self.folder), []
            mark = None
            logging.warning('ETAPE web: no %s in %s: another build there is served after the '
                            'next start of the server', MANIFEST, self.folder)
        else:
            if mark == self._taken:
                return
            files, endings = read_build(self.folder)
        current, before, packed = self._web
        if files != current:
            if current:
                before = {name: data for name, data in current.items()
                          if name.startswith(ASSETS) and name not in files}
                logging.warning('ETAPE web: another build is served now (%d files)', len(files))
            packed = {name: packed[name] for name in before if name in packed}
            self._web = files, before, packed
            self._start_packing({**before, **files}, packed)
        self._taken, self._told = mark, None
        if endings:
            logging.warning('ETAPE web: the line endings of %s were changed (git core.autocrlf?); '
                            'served as they were built', _some(endings))

    def _start_packing(self, files, packed):
        """Not here: the server that starts, or the request that looked,
        would wait for it."""
        try:
            threading.Thread(target=_pack, args=(files, packed), name=PACKER, daemon=True).start()
        except RuntimeError as exc:                     # no more threads: served as they are
            logging.warning('ETAPE web: served without compression (%s)', exc)

    def _tell(self, why):
        """In the log once, and to who asks when there is no web."""
        self._why = NOT_WHOLE
        if why != self._told:
            self._told = why
            logging.warning('ETAPE web in %s not taken: %s%s', self.folder, why,
                            '; the one before is still served' if self._web[0] else '')
