"""A client of an S3 compatible object store, and the names of the objects
(design 146.3 and 146.4).

Only the standard library: http.client, ssl, hmac, hashlib, xml.etree.  Each
request is signed (Signature Version 4) in its headers, with the SHA-256 of
its body, and each body carries its Content-MD5.  No conditional header is
sent: some stores refuse them, a key is never used for two contents and the
ledger's SHA-256 decides what is right.

Every operation takes `stop`, an event or a callable: once it is set (or
answers true) the operation ends with CloudStopped, in the middle of a
transfer or of a wait too, within TICK seconds; what a callable raises goes
through.  close(), from any thread, does the same to every operation of the
client.  The system's look-up of a name, which nothing can end, is waited for
in a thread of its own.

Two kinds of error, both CloudError.  CloudRefused: that object, for ever (it
does not exist, or it is archived).  CloudUnavailable: anything else, a key
that expired and a bucket that does not exist included; it may pass.  An
error holds the store's code and a bounded text, never a credential.

A version that the store does not have is CloudRefused, NoSuchVersion,
whatever the store says of it (D216).  In a bucket copied from another store
every version is another one: who compares the bytes asks again without it.
"""
import base64
from collections import namedtuple
import contextlib
import email.utils
import errno
import hashlib
import hmac
import http.client
import io
import logging
import os
import queue
import random
import re
import selectors
import socket
import ssl
import threading
import time
from urllib.parse import quote, urlsplit
import xml.etree.ElementTree as ElementTree
from xml.sax.saxutils import escape

from per_drive_cloudconfig import CredentialsError

CHUNK = 1 << 20                     # the longest piece get() gives
PIECE = 1 << 18                     # the longest piece of a body between two looks at stop
ANSWER_LIMIT = 1 << 20              # bytes of an XML answer
TEXT_LIMIT = 200                    # characters of a store's text kept in an error
TICK = 0.2                          # seconds between two looks at stop
TIMEOUT = 60                        # seconds without a byte
CONNECT_TIMEOUT = 15
COMPLETE_TIMEOUT = 600              # a store may join the parts before it answers
EARLY_ANSWER = 5                    # seconds for the answer of a body cut by the store
ATTEMPTS = 5
WAIT, WAIT_MAX = 0.5, 20            # seconds: the first wait of a retry, doubled each time
IDLE = 30                           # seconds a connection is kept without use
CLOCK_ERROR = 300                   # seconds: a store refuses a request 15 minutes away

EMPTY = hashlib.sha256(b'').hexdigest()
ARCHIVE_CLASSES = frozenset({'GLACIER', 'DEEP_ARCHIVE'})
NOT_THERE = frozenset({'NoSuchKey', 'NoSuchVersion'})
OF_THE_OBJECT = NOT_THERE | {'InvalidObjectState'}
OF_THE_CREDENTIALS = frozenset({'ExpiredToken', 'InvalidToken', 'TokenRefreshRequired'})   # 400
# 4xx that pass: a body damaged or late on its way.
WILL_PASS = frozenset({'RequestTimeout', 'BadDigest', 'XAmzContentSHA256Mismatch',
                       'OperationAborted'})
IN_PROGRESS = (0, errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EAGAIN)

_CODE = re.compile(r'[A-Za-z][A-Za-z0-9._-]{0,63}')
_REGION = re.compile(r'[A-Za-z0-9_-]{1,64}')
_RANGE = re.compile(r'bytes (\d+)-(\d+)/(?:\d+|\*)')

# What a part gave: sha256 in hex; what complete_upload() needs.
Part = namedtuple('Part', 'number etag sha256 size')
# An object stored.  version_id: None in a bucket without versions; checksum:
# the store's, base64, "-N" after it when N parts made the object, or None.
Stored = namedtuple('Stored', 'etag version_id checksum')
# archived: a read of it waits for hours, or fails until it is restored.
Head = namedtuple('Head', 'size etag version_id checksum storage_class archived')
Entry = namedtuple('Entry', 'key size etag modified storage_class')
Upload = namedtuple('Upload', 'key upload_id initiated')


class CloudError(Exception):
    """code: the store's, or the name of what failed here; status: HTTP's,
    0 without an answer; region: the one the store says its bucket is in."""

    def __init__(self, code, text='', status=0, region=None):
        super().__init__(code + (f' ({status})' if status else '') + (f': {text}' if text else ''))
        self.code, self.status, self.region = code, status, region
        self._pass = False          # worth another attempt
        self._date = None           # the store's clock


class CloudUnavailable(CloudError):
    """The store, its bucket or the credentials: it may pass."""


class CloudStopped(CloudUnavailable):
    """The caller's stop, or close()."""

    def __init__(self, text='stopped'):
        super().__init__('Stopped', text)


class CloudRefused(CloudError):
    """That object, for ever."""


# -- names and sums ------------------------------------------------------------------

Key = namedtuple('Key', 'kind store_id library volume generation sha256')
IMAGE, MANIFEST, LIBRARY = 'image', 'manifest', 'library'
_FOLDERS = {IMAGE: ('img', 'aws'), MANIFEST: ('man', 'json')}
_KEY = re.compile(r'v1/([0-9A-F]{32})/([A-Z@#$][A-Z0-9@#$]{0,7})/'
                  r'(?:(library)\.json|(img|man)/([A-Z0-9]{6})/([0-9]{10})-([0-9a-f]{64})\.(aws|json))')


def _store_text(store_id):
    """The store identity as per_drive_storeid writes it."""
    return store_id.hex().upper() if isinstance(store_id, bytes) else store_id


def folder(prefix, store_id=None, library=None, kind=None, volume=None):
    """What the keys of a server's prefix, a store, a library, one kind of
    its objects or a volume start with: a prefix for list()."""
    parts = ['v1', _store_text(store_id), library, _FOLDERS[kind][0] if kind else None, volume]
    out = prefix
    for part in parts:
        if part is None:
            break
        out += part + '/'
    return out


def _made(prefix, key):
    if _KEY.fullmatch(key) is None:
        raise ValueError(f'Not the key of an object: {key}')
    return prefix + key


def _volume_key(kind, prefix, store_id, library, volume, generation, sha256):
    return _made(prefix, f'{folder("", store_id, library, kind, volume)}{generation:010d}-{sha256}'
                         f'.{_FOLDERS[kind][1]}')


def image_key(prefix, store_id, library, volume, generation, sha256):
    """The key of a volume's image.  store_id: the 16 bytes of the store
    identity, or its 32 hex digits; sha256: the image's, hex."""
    return _volume_key(IMAGE, prefix, store_id, library, volume, generation, sha256)


def manifest_key(prefix, store_id, library, volume, generation, sha256):
    """The key of the manifest of that image: sha256 is the image's."""
    return _volume_key(MANIFEST, prefix, store_id, library, volume, generation, sha256)


def library_key(prefix, store_id, library):
    return _made(prefix, folder('', store_id, library) + 'library.json')


def parse(prefix, key):
    """The Key (kind, store_id, library, volume, generation, sha256) of an
    object's key, the last three None for a library's; None: not one of
    this prefix's."""
    found = _KEY.fullmatch(key[len(prefix):]) if key.startswith(prefix) else None
    if found is None:
        return None
    store_id, library, whole, place, volume, generation, sha256, ending = found.groups()
    if whole:
        return Key(LIBRARY, store_id, library, None, None, None)
    kind = IMAGE if place == 'img' else MANIFEST
    if ending != _FOLDERS[kind][1]:
        return None
    return Key(kind, store_id, library, volume, int(generation), sha256)


def composite_sha256(digests):
    """The checksum a store keeps of an object made of parts: the SHA-256 of
    the parts' SHA-256 (hex, in order), base64, and "-N"."""
    digests = [bytes.fromhex(digest) for digest in digests]
    return f'{_base64(hashlib.sha256(b"".join(digests)).digest())}-{len(digests)}'


def _base64(data):
    return base64.b64encode(data).decode('ascii')


# -- Signature Version 4 -------------------------------------------------------------

def _encode(text, keep=''):
    return quote(text, safe='-_.~' + keep)


def query_string(query):
    """The canonical query of (name, value) pairs: also the one that is sent."""
    return '&'.join(f'{name}={value}' for name, value in
                    sorted((_encode(name), _encode(str(value))) for name, value in query))


def sign(method, path, query, headers, payload, credentials, region, stamp):
    """The headers of a request with its Authorization.  path: encoded;
    query: query_string()'s; headers: the ones to sign, "host" included;
    payload: the SHA-256 of the body, hex; stamp: YYYYMMDDTHHMMSSZ."""
    signed = {name.lower(): ' '.join(str(value).split()) for name, value in headers.items()}
    signed['x-amz-date'], signed['x-amz-content-sha256'] = stamp, payload
    if credentials.session_token:
        signed['x-amz-security-token'] = credentials.session_token
    names = ';'.join(sorted(signed))
    canonical = '\n'.join((method, path, query,
                           ''.join(f'{name}:{signed[name]}\n' for name in sorted(signed)),
                           names, payload))
    scope = f'{stamp[:8]}/{region}/s3/aws4_request'
    text = '\n'.join(('AWS4-HMAC-SHA256', stamp, scope,
                      hashlib.sha256(canonical.encode('ascii')).hexdigest()))
    key = ('AWS4' + credentials.secret_access_key).encode('ascii')
    for step in (stamp[:8], region, 's3', 'aws4_request', text):
        key = hmac.new(key, step.encode('ascii'), hashlib.sha256).digest()
    signed['authorization'] = (f'AWS4-HMAC-SHA256 Credential={credentials.access_key_id}/{scope},'
                               f'SignedHeaders={names},Signature={key.hex()}')
    return signed


# -- answers -------------------------------------------------------------------------

class _NoDoctype(ElementTree.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError('a document type')


def _document(data):
    """The root of an XML answer, its names without their namespace; None:
    not XML, or with a DTD (the parser stops at it, before any entity)."""
    try:
        parser = ElementTree.XMLParser(target=_NoDoctype())
        parser.feed(data.strip())       # white space comes before a slow answer
        root = parser.close()
    except (ElementTree.ParseError, ValueError, LookupError):
        return None
    for element in root.iter():
        element.tag = element.tag.rpartition('}')[2]
    return root


def _clean(text, credentials):
    """A store's text for an error: one bounded line, no credential in it."""
    text = str(text or '')
    for secret in credentials.secrets() if credentials else ():
        text = text.replace(secret, '***')
    return ''.join(c if 32 <= ord(c) <= 126 else ' ' for c in text)[:TEXT_LIMIT].strip()


def _bad_answer(text, status=0):
    error = CloudUnavailable('BadAnswer', text, status)
    error._pass = True
    return error


def _number(text):
    if text is None or not re.fullmatch(r'[0-9]{1,20}', text):
        raise _bad_answer('a size that is not a number')
    return int(text)


def _refusal(answer, root, credentials):
    """The CloudError of an answer that is one.  root: its XML, or None."""
    code = text = region = None
    if root is not None and root.tag == 'Error':
        code, text = root.findtext('Code'), root.findtext('Message')
        region = root.findtext('Region')
    code = _clean(code, credentials)
    if not _CODE.fullmatch(code):
        code = f'HTTP{answer.status}'
    region = answer.getheader('x-amz-bucket-region') or region
    if region is not None and not _REGION.fullmatch(region):
        region = None
    text = _clean(text, credentials)
    if region and (300 <= answer.status < 400 or code == 'AuthorizationHeaderMalformed'):
        text = f'the bucket is in region {region}' + (f': {text}' if text else '')
    if code in OF_THE_OBJECT:
        return CloudRefused(code, text, answer.status, region)
    error = CloudUnavailable(code, text, answer.status, region)
    status = answer.status
    error._pass = (status in (408, 429) or status == 200 and code != 'NoSuchUpload'
                   or code in WILL_PASS or 500 <= status < 600 and status not in (501, 505))
    error._date = answer.getheader('Date')
    return error


# -- connections ---------------------------------------------------------------------

class _Ended(BaseException):
    """What the caller's stop raised, on its way out of http.client: apart
    from the errors of a connection, which a stop may also be a kind of."""

    def __init__(self, reason):
        super().__init__()
        self.reason = reason


class _Reader(io.RawIOBase):
    def __init__(self, wire):
        self._wire = wire
        wire.readers += 1

    def readable(self):
        return True

    def readinto(self, buffer):
        wire = self._wire
        return wire.until(lambda: wire.sock.recv_into(buffer))

    def close(self):
        if not self.closed:
            super().close()
            self._wire.readers -= 1
            self._wire.end()


class _Wire:
    """What http.client takes for a socket.  The real one has a timeout of
    TICK seconds: each wait looks at the stop of the request in course
    (link.check) and ends after link.timeout seconds without a byte."""

    def __init__(self, sock, link):
        self.sock, self.link = sock, link
        self.readers, self.closing = 0, False

    def until(self, operation):
        limit = time.monotonic() + self.link.timeout
        while True:
            self.link.check()
            try:
                return operation()
            except TimeoutError as exc:
                if exc.errno is not None:               # the connection's own, not a tick
                    raise
            if time.monotonic() >= limit:
                raise TimeoutError(f'nothing in {self.link.timeout:g} s')

    def sendall(self, data):
        view = memoryview(data).cast('B')
        while view:
            piece = view[:PIECE]
            view = view[self.until(lambda: self.sock.send(piece)):]

    def makefile(self, mode='rb'):
        return io.BufferedReader(_Reader(self), 65536)

    def close(self):
        # As a socket's: the answer being read keeps it open.
        self.closing = True
        self.end()

    def end(self):
        if self.closing and not self.readers:
            self.sock.close()


class _Link(http.client.HTTPConnection):
    """One connection to the store.  stop, timeout and credentials are of
    the request that uses it."""

    def __init__(self, client):
        super().__init__(client.host, client.port)
        self.client, self.wire = client, None
        self.stop = self.credentials = None
        self.timeout, self.used = TIMEOUT, None         # used: when, None: never yet
        self.good = True                                # False: a body cut in its middle

    def check(self):
        try:
            self.client.check(self.stop)
        except Exception as exc:
            raise _Ended(exc) from None

    def cut(self):
        """Close it at once, with an answer not read to its end too."""
        self.close()
        if self.wire is not None:
            self.wire.sock.close()

    def connect(self):
        client = self.client
        sock = self._reach(*(client.proxy or (client.host, client.port)))
        try:
            self.wire = wire = _Wire(sock, self)
            if client.proxy:
                self._through_proxy(wire)
            if client.tls:
                wire.sock = sock = client.context().wrap_socket(
                    sock, server_hostname=client.host, do_handshake_on_connect=False)
                wire.until(sock.do_handshake)
        except BaseException:
            sock.close()
            raise
        self.sock = wire

    def _reach(self, host, port):
        error = OSError(f'{host} has no address')
        for family, kind, protocol, _, address in self._addresses(host, port):
            sock = socket.socket(family, kind, protocol)
            try:
                sock.setblocking(False)
                code = sock.connect_ex(address)
                if code in IN_PROGRESS:
                    self._connected(sock)
                    code = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                if code:
                    raise OSError(code, f'no connection to {host}:{port}')
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sock.settimeout(TICK)
                return sock
            except OSError as exc:
                sock.close()
                error = exc
            except BaseException:
                sock.close()
                raise
        raise error

    def _addresses(self, host, port):
        """socket.getaddrinfo(), in a thread that the operation leaves behind
        when it ends: it only looks, and with resolvers that do not answer it
        takes longer than a stop may."""
        found = queue.SimpleQueue()

        def look():
            try:
                found.put((socket.getaddrinfo(host, port, type=socket.SOCK_STREAM), None))
            except Exception as exc:
                found.put((None, exc))
        threading.Thread(target=look, name='etape-name', daemon=True).start()
        while True:
            try:
                addresses, error = found.get(timeout=TICK)
            except queue.Empty:
                self.check()
                continue
            if error is not None:
                raise error
            return addresses

    def _connected(self, sock):
        limit = time.monotonic() + CONNECT_TIMEOUT
        with selectors.DefaultSelector() as waiting:
            waiting.register(sock, selectors.EVENT_WRITE)
            while not waiting.select(TICK):
                self.check()
                if time.monotonic() >= limit:
                    raise TimeoutError(f'no connection in {CONNECT_TIMEOUT} s')

    def _through_proxy(self, wire):
        """The proxy's CONNECT: from its answer on, the wire is the store's."""
        host = f'[{self.client.host}]' if ':' in self.client.host else self.client.host
        target = f'{host}:{self.client.port}'
        lines = [f'CONNECT {target} HTTP/1.1', f'Host: {target}']
        credentials = self.credentials
        if credentials.proxy_user:
            pair = _base64(f'{credentials.proxy_user}:{credentials.proxy_password}'.encode('ascii'))
            lines.append(f'Proxy-Authorization: Basic {pair}')
        wire.sendall(('\r\n'.join(lines) + '\r\n\r\n').encode('ascii'))
        with http.client.HTTPResponse(wire, method='CONNECT') as answer:
            answer.begin()
            if answer.status != 200:
                error = CloudUnavailable('ProxyRefused', _clean(answer.reason, credentials),
                                         answer.status)
                error._pass = answer.status >= 500
                raise error


class S3Client:
    """A client of one bucket, for any number of threads.  settings: the
    server's CloudConfiguration; credentials: a CredentialSource.  Nothing
    is read nor sent until the first operation."""

    def __init__(self, settings, credentials, *, timeout=TIMEOUT, attempts=ATTEMPTS, wait=WAIT):
        self.settings, self._source = settings, credentials
        self._timeout, self._attempts, self._wait = timeout, attempts, wait
        endpoint = urlsplit(settings.endpoint)
        self.tls = endpoint.scheme == 'https'
        self.port = endpoint.port or (443 if self.tls else 80)
        virtual = settings.addressing == 'virtual'
        self.host = (f'{settings.bucket}.' if virtual else '') + endpoint.hostname
        self._named = (f'{settings.bucket}.' if virtual else '') + endpoint.netloc    # "host"
        self._base = '/' if virtual else f'/{settings.bucket}/'
        proxy = urlsplit(settings.proxy or '')
        self.proxy = (proxy.hostname, proxy.port) if settings.proxy else None
        self._sums = settings.checksum == 'sha256'
        self._lock = threading.Lock()
        self._idle = []                 # connections nobody uses, the last one first
        self._closed = threading.Event()
        self._context = self._ca_mark = None
        self._ahead = 0.0               # the store's clock less this system's

    # -- the objects

    def put(self, key, body, stop=None):
        """An object, whole.  Stored."""
        digest = hashlib.sha256(body)
        headers = self._class_header() | self._sum_header(digest)
        answer, _ = self._perform('PUT', key, headers=headers, body=body, digest=digest, stop=stop)
        return self._stored(answer)

    def create_upload(self, key, stop=None):
        """The upload_id of a new object in parts.  One whose answer was
        lost stays in the store, without a name here: list_uploads()."""
        headers = self._class_header()
        if self._sums:
            headers['x-amz-checksum-algorithm'] = 'SHA256'
        _, root = self._perform('POST', key, (('uploads', ''),), headers, b'', stop=stop,
                                expect='InitiateMultipartUploadResult')
        upload_id = root.findtext('UploadId')
        if not upload_id:
            raise _bad_answer('an upload without its id')
        return upload_id

    def put_part(self, key, upload_id, number, body, stop=None):
        """Part `number` (from 1) of an upload.  Part."""
        digest = hashlib.sha256(body)
        answer, _ = self._perform('PUT', key, (('partNumber', number), ('uploadId', upload_id)),
                                  self._sum_header(digest), body, digest=digest, stop=stop)
        etag = answer.getheader('ETag')
        if not etag:
            raise _bad_answer('a part without its ETag', answer.status)
        return Part(number, etag, digest.hexdigest(), memoryview(body).nbytes)

    def complete_upload(self, key, upload_id, parts, stop=None):
        """Join the parts (put_part's answers).  Stored.  NoSuchUpload may be
        a Complete that was done and whose answer was lost: the object's own
        head then decides (146.3)."""
        parts = sorted(parts)
        body = '<CompleteMultipartUpload xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
        for part in parts:
            total = f'<ChecksumSHA256>{_base64(bytes.fromhex(part.sha256))}</ChecksumSHA256>'
            body += (f'<Part><PartNumber>{part.number}</PartNumber><ETag>{escape(part.etag)}</ETag>'
                     f'{total if self._sums else ""}</Part>')
        body += '</CompleteMultipartUpload>'
        lost = None
        try:
            answer, root = self._perform(
                'POST', key, (('uploadId', upload_id),), {'content-type': 'application/xml'},
                body.encode('utf-8'), stop=stop, expect='CompleteMultipartUploadResult',
                timeout=max(self._timeout, COMPLETE_TIMEOUT))
        except CloudUnavailable as exc:
            if exc.code != 'NoSuchUpload':
                raise
            lost = exc
        if lost is None:
            return Stored(root.findtext('ETag'), answer.getheader('x-amz-version-id'),
                          root.findtext('ChecksumSHA256'))
        try:
            found = self.head(key, stop=stop)
        except CloudRefused:
            raise lost from None
        if found.size != sum(part.size for part in parts):
            raise lost
        return Stored(found.etag, found.version_id, found.checksum)

    def abort_upload(self, key, upload_id, stop=None):
        """Forget an upload and its parts; one that is not there is done."""
        try:
            self._perform('DELETE', key, (('uploadId', upload_id),), stop=stop)
        except CloudUnavailable as exc:
            if exc.code != 'NoSuchUpload':
                raise

    def head(self, key, version_id=None, stop=None):
        """What the store says of an object.  Head."""
        headers = {'x-amz-checksum-mode': 'ENABLED'} if self._sums else {}
        try:
            answer, _ = self._perform('HEAD', key, self._version(version_id), headers, stop=stop)
        except CloudUnavailable as exc:
            self._of_the_version(exc, key, version_id, stop)
            if exc.status not in (403, 404):
                raise
            refused = exc
        else:
            storage_class = answer.getheader('x-amz-storage-class') or 'STANDARD'
            return Head(_number(answer.getheader('Content-Length')), answer.getheader('ETag'),
                        answer.getheader('x-amz-version-id'),
                        answer.getheader('x-amz-checksum-sha256'), storage_class,
                        storage_class in ARCHIVE_CLASSES
                        or answer.getheader('x-amz-archive-status') is not None)
        # The answer to a HEAD has no body, so it does not say whether the
        # object is missing or its bucket is, nor which right the key does
        # not have: a read of one byte does.
        link, _ = self._perform('GET', key, self._version(version_id), {'range': 'bytes=0-0'},
                                stop=stop, stream=True)
        link.cut()
        raise refused

    def _of_the_version(self, error, key, version_id, stop):
        """CloudRefused when that error is of the version alone: a store may
        answer 400 to one that it did not give, or 501 when it has none.  A
        key that expired is a 400 too, and a HEAD does not say which it is:
        the object asked for without its version does."""
        if version_id is not None and error.status in (400, 501):
            try:
                self.head(key, None, stop)
            except CloudStopped:
                raise
            except CloudUnavailable:
                return                          # `error` says why, and a HEAD does not
            raise CloudRefused('NoSuchVersion', 'the store does not know that version of it',
                               error.status) from None

    def get(self, key, start, length, version_id=None, stop=None):
        """The bytes [start, start + length) of an object, in pieces of at
        most CHUNK: a generator; nothing is asked until its first step.  A
        cut goes on from the next byte; ATTEMPTS openings in a row that give
        none are an error, and what was given stays good."""
        at, end, barren = start, start + length, 0
        while at < end:
            try:
                link, answer = self._perform('GET', key, self._version(version_id),
                                             {'range': f'bytes={at}-{end - 1}'}, stop=stop,
                                             stream=True)
            except CloudUnavailable as exc:
                self._of_the_version(exc, key, version_id, stop)
                raise
            opened, failure = at, None
            try:
                failure = self._not_the_range(answer, at, end)
                while at < end and failure is None:
                    piece, failure = self._piece(answer, min(CHUNK, end - at), link.credentials)
                    at += len(piece)
                    if piece:
                        yield piece
                if failure is None and answer.length in (0, None) and not answer.chunked:
                    answer.close()
                    self._keep(link)
                    link = None
            except _Ended as exc:
                raise exc.reason from None
            finally:
                if link is not None:
                    link.cut()
            if failure is None:
                continue
            barren = 0 if at > opened else barren + 1
            if not failure._pass or barren >= self._attempts:
                raise failure
            self._pause(barren, stop)

    def list(self, prefix, stop=None):
        """Every object whose key starts with prefix, in the store's order:
        a generator of Entry."""
        query = (('list-type', 2), ('prefix', prefix))
        token = None
        while True:
            more = (('continuation-token', token),) if token else ()
            _, root = self._perform('GET', '', query + more, stop=stop, expect='ListBucketResult')
            for item in root.iter('Contents'):
                yield Entry(item.findtext('Key'), _number(item.findtext('Size')),
                            item.findtext('ETag'), item.findtext('LastModified'),
                            item.findtext('StorageClass') or 'STANDARD')
            if root.findtext('IsTruncated') != 'true':
                return
            before, token = token, root.findtext('NextContinuationToken')
            if not token or token == before:
                raise _bad_answer('a list that does not go on')

    def list_uploads(self, prefix, stop=None):
        """The uploads neither completed nor aborted whose key starts with
        prefix: a generator of Upload."""
        query, last = (('prefix', prefix), ('uploads', '')), None
        while True:
            more = (('key-marker', last[0]), ('upload-id-marker', last[1])) if last else ()
            _, root = self._perform('GET', '', query + more, stop=stop,
                                    expect='ListMultipartUploadsResult')
            for item in root.iter('Upload'):
                yield Upload(item.findtext('Key'), item.findtext('UploadId'),
                             item.findtext('Initiated'))
            if root.findtext('IsTruncated') != 'true':
                return
            before = last
            last = root.findtext('NextKeyMarker') or '', root.findtext('NextUploadIdMarker') or ''
            if last == before or not last[0]:
                raise _bad_answer('a list that does not go on')

    def delete(self, key, version_id=None, stop=None):
        """Delete an object, or one version of it; one that is not there is
        done.  True: the store only put a mark, the version is still there."""
        try:
            answer, _ = self._perform('DELETE', key, self._version(version_id), stop=stop)
        except CloudRefused as exc:
            if exc.code == 'InvalidObjectState':
                raise
            return False
        return version_id is None and answer.getheader('x-amz-delete-marker') == 'true'

    def bucket_versioning(self, stop=None):
        """'Enabled', 'Suspended' or None: the bucket never had versions."""
        _, root = self._perform('GET', '', (('versioning', ''),), stop=stop,
                                expect='VersioningConfiguration')
        return root.findtext('Status') or None

    def close(self):
        """End every operation in course, within TICK seconds, and any later
        one: from any thread."""
        self._closed.set()
        with self._lock:
            idle, self._idle = self._idle, []
        for link in idle:
            link.cut()

    # -- one request

    @staticmethod
    def _version(version_id):
        return (('versionId', version_id),) if version_id else ()

    def _class_header(self):
        storage_class = self.settings.storage_class
        return {} if storage_class == 'STANDARD' else {'x-amz-storage-class': storage_class}

    def _sum_header(self, digest):
        return {'x-amz-checksum-sha256': _base64(digest.digest())} if self._sums else {}

    @staticmethod
    def _stored(answer):
        return Stored(answer.getheader('ETag'), answer.getheader('x-amz-version-id'),
                      answer.getheader('x-amz-checksum-sha256'))

    def _perform(self, method, key='', query=(), headers=None, body=None, *, digest=None,
                 stop=None, timeout=None, expect=None, stream=False):
        """A request with its retries.  digest: the body's hashlib.sha256,
        when it is made already.  (answer, root): root, the XML of the
        answer when `expect` names it; with stream, (link, answer), the body
        not read yet, and the caller ends or keeps the connection."""
        headers = dict(headers or {}, host=self._named)
        payload = EMPTY
        if body is not None:
            body = memoryview(body).cast('B')
            payload = (digest or hashlib.sha256(body)).hexdigest()
            headers['content-md5'] = _base64(hashlib.md5(body, usedforsecurity=False).digest())
        request = (method, self._base + _encode(key, '/'), query_string(query), headers, payload,
                   body)
        failures, clock = 0, False
        while True:
            credentials = self._now_credentials()
            try:
                return self._attempt(request, credentials, stop, timeout or self._timeout, expect,
                                     stream)
            except (CloudStopped, CloudRefused):
                raise
            except CloudUnavailable as exc:
                error = exc
            failures += 1
            if failures >= self._attempts:
                raise error
            if not clock and self._set_clock(error):
                clock = True
                continue
            if (error.status in (401, 403, 407) or error.code in OF_THE_CREDENTIALS
                    or method == 'HEAD' and error.status == 400):
                # The operator may have put new ones in the file.
                if self._now_credentials(again=True) != credentials:
                    continue
                raise error
            if not error._pass:
                raise error
            self._pause(failures, stop)

    def _attempt(self, request, credentials, stop, timeout, expect, stream):
        link = self._take(stop, timeout, credentials)
        kept = link.used is not None
        try:
            answer = self._exchange(link, request, credentials)
            if stream and answer.status in (200, 206):
                return link, answer
            data = self._body(answer)
            root = _document(data) if data and (expect or answer.status >= 300) else None
            if answer.status >= 300 or root is not None and root.tag == 'Error':
                error, again = _refusal(answer, root, credentials), False
            elif expect and (root is None or root.tag != expect):
                error, again = _bad_answer(f'not a {expect}', answer.status), False
            else:
                self._keep(link)
                return answer, root
            self._keep(link)
        except _Ended as exc:
            link.cut()
            raise exc.reason from None
        except CloudError:                              # of the proxy, ca_file, a long answer
            link.cut()
            raise
        except (OSError, http.client.HTTPException) as exc:
            link.cut()
            error = CloudUnavailable(type(exc).__name__, _clean(exc, credentials))
            error._pass = not isinstance(exc, ssl.SSLCertVerificationError)
            again = kept and not isinstance(exc, TimeoutError)
        except ValueError as exc:
            # Its text may hold a header: only its name.
            link.cut()
            error, again = CloudUnavailable(type(exc).__name__, 'the request was not sent'), False
        except BaseException:
            link.cut()
            raise
        if again:
            # The store had closed the connection while nobody used it, and
            # so the others as old: once more on a new one, at no cost.
            self._forget_idle()
            return self._attempt(request, credentials, stop, timeout, expect, stream)
        raise error

    def _exchange(self, link, request, credentials):
        """Send a request and take the head of its answer."""
        method, path, query, headers, payload, body = request
        stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(time.time() + self._ahead))
        signed = sign(method, path, query, headers, payload, credentials, self.settings.region,
                      stamp)
        if body is not None:
            signed['content-length'] = str(len(body))
        try:
            link.request(method, path + ('?' + query if query else ''), body=body or None,
                         headers=signed)
        except TimeoutError:
            raise
        except OSError:
            # A store that refuses a request may answer and close before it
            # has the whole body: its answer says more than the cut.
            if link.sock is None:
                raise
            link.good = False
            answer = self._early_answer(link)
            if answer is None:
                raise
            return answer
        return link.getresponse()

    @staticmethod
    def _early_answer(link):
        link.timeout = min(link.timeout, EARLY_ANSWER)
        try:
            answer = link.getresponse()
        except (OSError, http.client.HTTPException):
            return None
        return answer if answer.status >= 300 else None

    @staticmethod
    def _body(answer):
        """The body of an answer that is not an object: bounded, and whole."""
        size = answer.length
        data = answer.read(ANSWER_LIMIT + 1) if size is None or size <= ANSWER_LIMIT else None
        if data is None or len(data) > ANSWER_LIMIT:
            raise CloudUnavailable('AnswerTooLong', f'more than {ANSWER_LIMIT} bytes',
                                   answer.status)
        if size is not None and len(data) < size:
            raise http.client.IncompleteRead(data, size - len(data))
        return data

    @staticmethod
    def _not_the_range(answer, at, end):
        """The error of an answer that is not exactly the bytes asked for."""
        if answer.status != 206:
            return CloudUnavailable('RangeIgnored', 'the store gave the whole object, not the range '
                                                    'asked for', answer.status)
        found = _RANGE.fullmatch(answer.getheader('Content-Range') or '')
        if found is None or (int(found[1]), int(found[2])) != (at, end - 1):
            got = f'{found[1]}-{found[2]}' if found else 'no range'
            return CloudUnavailable('BadRange', f'asked for the bytes {at}-{end - 1}, got {got}',
                                    answer.status)
        return None

    @staticmethod
    def _piece(answer, size, credentials):
        """(bytes, error or None): up to `size` bytes, or what a second
        brings.  http.client says nothing of a body cut short: no byte
        before the end is the cut."""
        data, limit = bytearray(), time.monotonic() + 1
        failure = None
        try:
            while len(data) < size:
                more = answer.read1(size - len(data))
                if not more:
                    failure = CloudUnavailable('IncompleteRead', 'the body ended before its range')
                    break
                data += more
                if time.monotonic() >= limit:
                    break
        except (OSError, http.client.HTTPException) as exc:
            failure = CloudUnavailable(type(exc).__name__, _clean(exc, credentials))
        if failure is not None:
            failure._pass = True
        return bytes(data), failure

    # -- what the requests share

    def _now_credentials(self, again=False):
        try:
            return self._source.reread() if again else self._source.current()
        except CredentialsError as exc:
            text = str(exc)
        raise CloudUnavailable('Credentials', text)

    def context(self):
        """The TLS context: the system's certificates, or ca_file's alone,
        read again when the file is another (D219), as the credentials are."""
        path = self.settings.ca_file
        mark = None                     # of before the read: see CredentialSource
        # With no lock: its folder may not answer, and close() takes the lock.
        if path is not None:
            with contextlib.suppress(OSError):                  # the read says why
                found = os.stat(path)
                mark = found.st_mtime_ns, found.st_size, found.st_ino
        with self._lock:
            if self._context is not None and mark == self._ca_mark:
                return self._context
        try:
            context = ssl.create_default_context(cafile=path)
        except OSError as exc:
            with self._lock:
                self._context = None
            raise CloudUnavailable('CaFile', f'ca_file cannot be used: '
                                   f'{exc.strerror or type(exc).__name__}') from None
        with self._lock:
            self._context, self._ca_mark = context, mark
        return context

    def _set_clock(self, error):
        """Whether the error is of the time of the request; the store's is
        then used from now on."""
        said = error.code == 'RequestTimeTooSkewed'
        # HTTP403: the answer to a HEAD has no body, so no code.
        found = email.utils.parsedate_tz(error._date or '')
        if found is None or not said and error.code != 'HTTP403':
            return False
        ahead = email.utils.mktime_tz(found) - time.time()
        if abs(ahead - self._ahead) < (2 if said else CLOCK_ERROR):
            return False                                # it is not the clock
        logging.warning('ETAPE WARNING: THE CLOCK OF THE CLOUD STORE IS %+d S FROM THIS SYSTEM\'S: '
                        'ITS REQUESTS TAKE THE STORE\'S', ahead)
        self._ahead = ahead
        return True

    def check(self, stop):
        """Raise what ends an operation: CloudStopped, or stop()'s own."""
        if self._closed.is_set():
            raise CloudStopped('the client is closed')
        if stop is not None and (stop.is_set() if hasattr(stop, 'is_set') else stop()):
            raise CloudStopped()

    def _pause(self, failures, stop):
        """The wait before another attempt: longer each time, and not the
        same for every thread."""
        delay = min(WAIT_MAX, self._wait * 2 ** max(0, failures - 1))
        limit = time.monotonic() + random.uniform(delay / 2, delay)
        while True:
            self.check(stop)
            left = limit - time.monotonic()
            if left <= 0:
                return
            self._closed.wait(min(TICK, left))

    def _take(self, stop, timeout, credentials):
        """A connection, a kept one when there is: only this request's until
        it is given back or closed."""
        self.check(stop)
        link, old = None, []
        with self._lock:
            while self._idle and link is None:
                link = self._idle.pop()
                if time.monotonic() - link.used > IDLE:
                    old.append(link)
                    link = None
        for one in old:
            one.cut()
        link = link or _Link(self)
        link.stop, link.timeout, link.credentials = stop, timeout, credentials
        return link

    def _keep(self, link):
        """Give back a connection whose answer was read to its end."""
        link.used, link.stop, link.credentials = time.monotonic(), None, None
        with self._lock:
            if link.sock is not None and link.good and not self._closed.is_set():
                self._idle.append(link)
                return
        link.cut()

    def _forget_idle(self):
        with self._lock:
            idle, self._idle = self._idle, []
        for link in idle:
            link.cut()
