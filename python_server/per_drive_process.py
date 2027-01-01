"""What the server sets in its own process before it opens anything.

D132 (#406, review REV6-1118 P2-2): the file mode creation mask.  Every
file the server makes (the tape images, the ledgers, the journals, the API
token, the users database) is created with the process umask; a POSIX
process starts with 022, so all of it was readable by every local user.
The server and the HA node set UMASK (077: files 0600, folders 0700) first
thing, or what --umask says (027 lets a group read, for a backup account).
Windows has no umask: nothing is done there.

D130 (#404, review REV6-1118 P1-1): the open files.  Each session holds a
socket and, mounted, its image; the ledgers, journals and the API take the
rest (per_drive_loopback.FILE_RESERVE).  A POSIX process starts with a soft
RLIMIT_NOFILE of 1024 (a systemd unit too), which three libraries of 256
units pass.  The start raises the soft limit to the hard one, and refuses a
configuration whose sessions the limit (or, with select(), FD_SETSIZE)
cannot hold, with the numbers (check_sessions).

D259 (#567): the order to stop (stop_on_signals).
"""
import os
import signal

UMASK = 0o077


class StartRefused(Exception):
    """The server does not start; the text is the operator's (one line).
    passing: it may be well by itself in a moment (a folder of the network
    that does not answer): the service manager is to try again."""

    def __init__(self, text, passing=False):
        super().__init__(text)
        self.passing = passing


class FolderHeld(StartRefused):
    """Another server has the folder of a library."""


def parse_umask(text):
    """An octal umask, '077' or '0o027'; ValueError otherwise."""
    if not isinstance(text, str):
        raise ValueError('--umask is octal, for example 077 or 027')
    value = text.strip().lower()
    if value.startswith('0o'):
        value = value[2:]
    if not value or len(value) > 4 or any(c not in '01234567' for c in value):
        raise ValueError(f'--umask {text!r} is not octal (077, 027)')
    mask = int(value, 8)
    if mask > 0o777:
        raise ValueError(f'--umask {text!r} is above 777')
    return mask


def apply_umask(mask=UMASK):
    """Set the process umask on POSIX; returns the previous one (None on
    Windows, where nothing is done)."""
    if os.name == 'nt':
        return None
    return os.umask(mask)


def stop_on_signals(stop):
    """The signals that end a service set `stop`, a threading.Event.  Python
    runs a handler in the main thread, between two of its steps, and set()
    takes the event's own lock: a main thread that is inside stop.wait(), or
    inside the set() of a signal before, waits there for itself and never
    ends (D259).  So the main thread asks is_set() and sleeps apart, never
    wait(), and only the first signal sets."""
    asked = []

    def ask(*_):
        if not asked:
            asked.append(True)
            stop.set()

    for name in ('SIGINT', 'SIGTERM', 'SIGBREAK'):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), ask)


def raise_open_file_limit():
    """On POSIX, the soft RLIMIT_NOFILE raised to the hard one (when the
    hard one is infinite, to a large finite value the system takes).
    Returns {'soft', 'hard', 'raised_from'} (raised_from None when nothing
    changed), or None where there is no such limit (Windows)."""
    try:
        import resource
    except ImportError:
        return None
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    except (OSError, ValueError):
        return None
    infinite = resource.RLIM_INFINITY
    if hard == infinite:
        targets = [1 << 20, 1 << 16]            # the kernel's nr_open may refuse the first
    else:
        targets = [hard]
    before = soft
    for target in targets:
        if soft != infinite and soft >= target:
            break
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
        except (OSError, ValueError):
            continue
        soft = target
        break
    return {'soft': None if soft == infinite else soft,
            'hard': None if hard == infinite else hard,
            'raised_from': before if soft != before else None}


def check_sessions(units, controls, limit=None, selector_class=None):
    """D130: the sessions of this configuration (every unit of every
    library and the control sessions) against what this process can hold:
    per_drive_loopback.platform_session_limit (the open-file limit as
    raised, or select()'s FD_SETSIZE).  Returns the session bound; raises
    StartRefused with the numbers when the platform cannot hold them,
    except with select() on Windows, where the caller caps the listener
    (cap_for_select) and says so."""
    from per_drive_loopback import FILE_RESERVE, platform_session_limit, session_bound
    import selectors
    sessions = session_bound([units], controls)
    selector_class = selector_class or selectors.DefaultSelector
    if limit is None:
        limit = platform_session_limit(selector_class)
    if limit is None or sessions <= limit or selector_class is selectors.SelectSelector:
        return sessions
    files = 2 * sessions + FILE_RESERVE
    raise StartRefused(
        f'THE CONFIGURATION HAS {sessions} SESSIONS ({units} UNITS AND {controls} CONTROL '
        f'SESSIONS): THEY NEED {files} OPEN FILES (TWO A SESSION AND {FILE_RESERVE}) AND THIS '
        f'PROCESS MAY OPEN {_soft_limit() or 2 * limit + FILE_RESERVE}.  RAISE THE HARD LIMIT '
        '(ulimit -Hn, LimitNOFILE= OF THE SYSTEMD UNIT, docker run --ulimit nofile=) OR SERVE '
        'FEWER UNITS')


def _soft_limit():
    try:
        import resource
        soft, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
    except (ImportError, OSError, ValueError):
        return None
    return None if soft == resource.RLIM_INFINITY else soft


def cap_for_select(sessions, selector_class=None):
    """D130: with select() (the DefaultSelector of Windows) at most
    FD_SETSIZE sockets are watched; more live sessions would end the
    listener (select raises).  Returns (max_sessions, capped): the bound
    lowered to what select can watch; the sessions beyond it wait in the
    listen backlog for one to end, as when every unit's session is taken."""
    from per_drive_loopback import platform_session_limit
    import selectors
    selector_class = selector_class or selectors.DefaultSelector
    if selector_class is not selectors.SelectSelector:
        return sessions, False
    limit = platform_session_limit(selector_class)
    if limit is None or sessions <= limit:
        return sessions, False
    return limit, True
