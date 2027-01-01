"""D133 and D272: what is refused, told without a line for each time.

Who is refused asks again: a scanner, a monitor without credentials, a z/OS that
the configuration does not name and that tries each unit for ever.  The first of
each is told whole and at once, which is what somebody has to read; the rest, how
many, a line for each every minute.  The management API writes them in its admin
journal (#407) and the listener of the units in the log (design 182.7).
"""
import logging
import threading
import time


class RefusalLimiter:
    """D133 (#407, review REV6-1118 P2-5): the admin journal is bounded
    against requests refused before anyone is known (no credential, a wrong
    or ended one, a failed login): one line per client a window (its first
    refusal, at most `lines` clients a window) and, at the window's end, one
    line that counts the rest per client and status (the `clients` busiest,
    the others in '*').  Changes, logins, logouts and the refusals of an
    authenticated user (403) are journalled whole, as before.  The refused
    TLS handshakes in the server's log have their own (_BoundedHTTPServer).

    Before, every such request was one fsynced line: a scanner, a monitor
    without credentials or a web tab whose session ended grew the journal
    about 1.3 GB a day per client, on the tapes' file system."""

    WINDOW = 60.0
    LINES = 20
    CLIENTS = 16
    TRACKED = 1024          # clients counted at once; more go to '*'
    USERS = 8               # user names of failed logins kept a window

    def __init__(self, record, clock=time.monotonic, window=None, lines=None, later=None):
        self.record = record                # writes one journal entry (never raises)
        self.later = later or record        # and one that nobody waits for (D245)
        self.clock = clock
        self.window = self.WINDOW if window is None else window
        self.lines = self.LINES if lines is None else lines
        self.lock = threading.Lock()
        self._reset(None)

    def _reset(self, start):
        self.start = start
        self.journalled = set()
        self.counts = {}                    # client: {status: n}
        self.users = set()
        self.total = 0

    def _ended(self, now):
        """The summary of a window that has ended (and a new one), or None."""
        if self.start is None or now - self.start < self.window:
            return None
        summary = self._summary(now)
        self._reset(None)
        return summary

    def _summary(self, now):
        if not self.total:
            return None
        busiest = sorted(self.counts.items(), key=lambda item: -sum(item[1].values()))
        shown = {client: {str(status): n for status, n in sorted(statuses.items())}
                 for client, statuses in busiest[:self.CLIENTS]}
        statuses = {}
        for counted in self.counts.values():
            for status, n in counted.items():
                statuses[str(status)] = statuses.get(str(status), 0) + n
        return dict(operator='-', client='*', method='-', path='(refused requests)',
                    request=None, status=max(int(s) for s in statuses),
                    result={'not_journalled': self.total, 'statuses': statuses,
                            'clients': shown, 'client_count': len(self.counts),
                            'window_seconds': round(now - self.start, 1),
                            **({'users': sorted(self.users)} if self.users else {})})

    def refused(self, entry, user=None):
        """One refused request: journalled whole, or counted."""
        summary = write = None
        with self.lock:
            now = self.clock()
            summary = self._ended(now)
            if self.start is None:
                self.start = now
            client = entry.get('client') or '-'
            if client not in self.journalled and len(self.journalled) < self.lines:
                self.journalled.add(client)
                write = entry
            else:
                key = client if client in self.counts or len(self.counts) < self.TRACKED else '*'
                counted = self.counts.setdefault(key, {})
                counted[entry['status']] = counted.get(entry['status'], 0) + 1
                self.total += 1
                if user and len(self.users) < self.USERS:
                    self.users.add(user)
        if summary is not None:
            self.record(summary)
        if write is not None:
            self.record(write)

    def tick(self):
        """The summary of a window that ended with no refusal since."""
        with self.lock:
            summary = self._ended(self.clock())
        if summary is not None:
            self.later(summary)

    def flush(self):
        """At the stop: the summary of the window running, if any."""
        with self.lock:
            summary = self._summary(self.clock()) if self.start is not None else None
            self._reset(None)
        if summary is not None:
            self.record(summary)


def say_hello_refused(entry):
    """D272: the lines of the log, of one refused HELO (its "line": the text, its
    arguments and the exception to show, or None) or of those of a window."""
    if 'line' in entry:
        text, args, failure = entry['line']
        logging.warning(text, *args, exc_info=failure)
        return
    said, left = entry['result'], entry['result']['not_journalled']
    for who, statuses in said['clients'].items():
        count = sum(statuses.values())
        left -= count
        logging.warning('ETP2 HELO: %d more refused in %.0f s, %s', count, said['window_seconds'],
                        who if who != '*' else 'of others')
    if left:
        logging.warning('ETP2 HELO: %d more refused in %.0f s, of %d others', left,
                        said['window_seconds'], said['client_count'] - len(said['clients']))
