"""How an HTTP API of ETAPE answers: the management API and a node's.

D209: a client may be gone when its answer leaves (its time ran out, a tab
that was closed, a tool that was stopped).  Its order was done or not all
the same, and the log says which, in one line, with the text of an error; nothing else is sent to it.
The line is INFO, or DEBUG for a read, which changed nothing.

D283: one that leaves before it has asked for anything (a monitor that looks
only at the certificate, a port scan) is one DEBUG line, not a traceback.
"""
from http.server import BaseHTTPRequestHandler
import json
import logging
import ssl
import time

QUEUE = 128                 # D284: connections that wait to be accepted; the library's 5
#                             refuse the sixth of a page of the web on Windows
PATH_LIMIT = 200            # characters of a path kept in the log
TEXT_LIMIT = 300            # and of the text of an error


def outcome(status, data):
    """What became of the order.  An error may be of one that stands (a 409
    that is tried again, a 504 of one that was given): its text says it."""
    if status < 400:
        return 'the order was taken and goes on' if status == 202 else 'the order was done'
    try:
        text = json.loads(data)['error']
    except (ValueError, TypeError, KeyError):
        text = None
    return _printable(text, TEXT_LIMIT) if isinstance(text, str) else 'an error with no text'


def _printable(text, limit):
    return ''.join(c if c.isprintable() else '?' for c in text[:limit])


class ClientGone(Exception):
    """The connection broke, or stopped, before the request was whole."""


class AnsweringHandler(BaseHTTPRequestHandler):
    api_name = 'ETAPE API'  # who speaks, in the log
    asked = False           # its request line and headers are read

    def handle_one_request(self):
        self.asked = False
        try:
            super().handle_one_request()
        except OSError as exc:                  # an ssl.SSLError is one
            if self.asked:
                raise                           # of the order: not the client's
            self.close_connection = True
            logging.debug('%s: %s went away before it asked for anything (%s)', self.api_name,
                          self.client_address[0], type(exc).__name__)

    def parse_request(self):
        self.asked = super().parse_request()
        return self.asked

    def answer_with(self, status, headers, data=b''):
        """The whole answer.  headers: (name, value) pairs, without the
        length."""
        try:
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except OSError as exc:                  # an ssl.SSLError is one
            self.client_gone(f'before its answer ({status}): {outcome(status, data)}', exc)

    def answer_by_pieces(self, status, headers, pieces, stopping=lambda: False):
        """An answer that is made as it is sent; ClientGone when the client
        goes away, or does not take a piece in the time of the connection, or
        in a second once stopping().  An empty piece: there is nothing to send
        yet, and who went away meanwhile is noticed all the same.  In chunks,
        for a client of HTTP/1.1: it sees one that was cut."""
        chunks = self.request_version >= 'HTTP/1.1'
        if chunks:
            self.protocol_version = 'HTTP/1.1'
        try:
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
            if chunks:
                self.send_header('Transfer-Encoding', 'chunked')
            self.send_header('Connection', 'close')
            self.end_headers()
        except OSError as exc:
            self.client_gone(f'before its answer ({status}): nothing was sent', exc)
            raise ClientGone from exc
        sent = 0
        for piece in pieces:                    # what fails in it is not of the client
            if not piece:
                if self._left():
                    self.client_gone(f'after {sent} bytes: the rest was not sent', EOFError())
                    raise ClientGone
                continue
            try:
                self._send_all(b'%X\r\n%s\r\n' % (len(piece), piece) if chunks else piece,
                               stopping)
            except OSError as exc:
                self.client_gone(f'after {sent} bytes: the rest was not sent', exc)
                raise ClientGone from exc
            sent += len(piece)
        if chunks:
            try:
                self.wfile.write(b'0\r\n\r\n')
            except OSError as exc:
                self.client_gone(f'after {sent} bytes: it was all', exc)
                raise ClientGone from exc

    def _left(self):
        """Whether the client closed its side.  It has asked for all that it is
        answered here (Connection: close): what else it sends is not read."""
        kept = self.connection.gettimeout()
        self.connection.settimeout(0)
        try:
            return not self.connection.recv(1 << 12)
        except (BlockingIOError, ssl.SSLWantReadError):
            return False
        except OSError:
            return True
        finally:
            self.connection.settimeout(kept)

    def _send_all(self, data, stopping):
        """A thread that waits in sendall() is not woken by who stops the
        server (on Windows, not even by a shutdown of its connection)."""
        left, end = memoryview(data), time.monotonic() + self.connection.gettimeout()
        kept = self.connection.gettimeout()
        self.connection.settimeout(min(1.0, kept))
        try:
            while left:
                try:
                    left = left[self.connection.send(left):]
                except TimeoutError:
                    if stopping() or time.monotonic() >= end:
                        raise
        finally:
            self.connection.settimeout(kept)

    def read_body(self, length):
        """The body of a request, or ClientGone, said already."""
        try:
            return self.rfile.read(length)
        except OSError as exc:
            self.client_gone('before its request was whole: nothing was done', exc)
            raise ClientGone from exc

    def client_gone(self, text, exc):
        self.close_connection = True
        path = _printable(self.path, PATH_LIMIT)
        reads = self.command in ('GET', 'HEAD', 'OPTIONS')
        logging.log(logging.DEBUG if reads else logging.INFO, '%s: the client of %s %s went away %s '
                    '(%s)', self.api_name, self.command, path,
                    text.partition(': ')[0] if reads else text, type(exc).__name__)
