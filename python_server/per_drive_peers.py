"""Design 76.12 (76c): the servers registered beside this one (its peers).

A peer is a name and the address of its API and web, scheme://host:port
(https; http only on this machine, 127.0.0.1 or localhost).  The list is the
only trust between servers, and it is the browser's, never the servers':
this server's web may talk to its peers (the CSP of /ui/) and its API
answers the web of a peer (CORS).  The servers never call each other.

The list lives in etape-state/admin/etape-peers.json of the primary
library, replaced at once.  An address goes into the CSP and CORS headers
as it is kept, so nothing but scheme://host:port is ever accepted.
"""
import json
import logging
import os
from pathlib import Path
import re
import threading
from urllib.parse import urlsplit

import per_drive_fence as fence
import per_drive_reading as reading

PEERS_FILE = 'etape-peers.json'
MAX_PEERS = 64
NAME = re.compile(r'[a-z0-9][a-z0-9._-]{0,31}')
HOST = re.compile(r'(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*')
LOCAL = {'127.0.0.1', 'localhost'}
DEFAULT_PORTS = {'http': 80, 'https': 443}


class PeerError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def origin(url):
    """The address as a browser's Origin says it (scheme://host[:port],
    lower case, no default port), or PeerError 400."""
    if not isinstance(url, str) or len(url) > 300 or any(c.isspace() for c in url):
        raise PeerError(400, 'An address is scheme://host:port')
    parts = urlsplit(url.strip())
    try:
        port = parts.port
    except ValueError as exc:
        raise PeerError(400, 'The port is 1 to 65535') from exc
    host = (parts.hostname or '')
    if (parts.scheme not in DEFAULT_PORTS or parts.username or parts.password
            or parts.query or parts.fragment or parts.path not in ('', '/')
            or not host or not HOST.fullmatch(host) or parts.netloc.startswith('[')):
        raise PeerError(400, 'An address is scheme://host:port, with no path (IPv6 not yet)')
    if parts.scheme == 'http' and host not in LOCAL:
        raise PeerError(400, 'Another machine only over https')
    if port is not None and not 1 <= port <= 65535:
        raise PeerError(400, 'The port is 1 to 65535')
    if port is None or port == DEFAULT_PORTS[parts.scheme]:
        return f'{parts.scheme}://{host}'
    return f'{parts.scheme}://{host}:{port}'


class Peers:
    def __init__(self, directory):
        self.path = Path(directory) / PEERS_FILE
        self._lock = threading.Lock()
        self._unread = False
        self._peers = self._read()

    def _read(self):
        """A missing file is no peer; a damaged one too (no trust is safer
        than a wrong one), and it says so.  So is one whose folder fails, but
        only until it is read (_known): it is not written over."""
        try:
            data = json.loads(reading.read_text(self.path))
            peers = [{'name': p['name'], 'url': origin(p['url'])} for p in data['peers']
                     if NAME.fullmatch(p['name'])]
            return peers[:MAX_PEERS]
        except FileNotFoundError:
            return []
        except OSError as exc:
            self._unread = True
            logging.error('ETAPE peers file %s not read (%s): no peer is trusted', self.path, exc)
            return []
        except (ValueError, KeyError, TypeError, PeerError):
            logging.error('ETAPE peers file %s not read: no peer is trusted', self.path)
            return []

    def _known(self):
        """Before a change, under the lock: what the file has."""
        if self._unread:
            self._unread = False
            self._peers = self._read()
            if self._unread:
                raise PeerError(503, 'The file of the registered servers cannot be read now')

    def _save(self, peers):
        fence.make_dir(self.path.parent, parents=True, exist_ok=True)
        # The bytes the text file had: its newlines as the platform's.
        text = json.dumps({'peers': peers}, indent=1, sort_keys=True) + '\n'
        fence.write_atomic(self.path, text.replace('\n', os.linesep).encode('utf-8'),
                           keep_failed=True, attempts=1)

    # Without the lock, which is held while the file is written (D245: every
    # page asks for the origins): the list is replaced whole, never changed.
    def list(self):
        return [dict(p) for p in self._peers]

    def origins(self):
        return {p['url'] for p in self._peers}

    def add(self, name, url):
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise PeerError(400, 'A peer name is 1 to 32 of a-z, 0-9, . _ - (a letter or digit first)')
        address = origin(url)
        with self._lock:
            self._known()
            if any(p['name'] == name for p in self._peers):
                raise PeerError(409, f'Peer {name} exists')
            if any(p['url'] == address for p in self._peers):
                raise PeerError(409, f'{address} is registered')
            if len(self._peers) >= MAX_PEERS:
                raise PeerError(409, f'{MAX_PEERS} peers at most')
            peers = self._peers + [{'name': name, 'url': address}]
            self._save(peers)
            self._peers = peers
        return {'name': name, 'url': address}

    def remove(self, name):
        with self._lock:
            self._known()
            peers = [p for p in self._peers if p['name'] != name]
            if len(peers) == len(self._peers):
                raise PeerError(404, f'No peer {name}')
            self._save(peers)
            self._peers = peers
