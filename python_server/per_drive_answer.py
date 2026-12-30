"""How an HTTP API of ETAPE answers: the management API and a node's.

D209: a client may be gone when its answer leaves (its time ran out, a tab
that was closed, a tool that was stopped).  Its order was done or not all
the same, and the log says which, in one line, with the text of an error; nothing else is sent to it.
The line is INFO, or DEBUG for a read, which changed nothing.
"""
from http.server import BaseHTTPRequestHandler
import json
import logging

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
