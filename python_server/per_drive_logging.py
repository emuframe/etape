"""B2 (operations): where the server's log goes and how much of it.

With no option the log is exactly as always: INFO and above on the
standard error, one line each, '2026-11-20 10:00:00 [INFO] text' (the
format etape_server sets on import).  The command line (--log-level,
--log-file, --log-max-bytes, --log-backups) or the configuration's
"logging" object ({"level", "file", "max_bytes", "backups"}) change it;
an option given on the command line wins over the file's.

  level      DEBUG, INFO, WARNING or ERROR.
  file       the log appended to this file instead of the standard error
             (from the configuration: relative to its folder).  The
             folder must exist.  A local file of this machine, never one
             of a library's folders: the HA write permit does not cover it,
             and with "ha" the configuration may not name one (each node
             gives its own --log-file).
  max_bytes  the file is rotated when it reaches this size (FILE.1 is the
             newest old one, then FILE.2...); 0, never.  When not 0, at
             least MIN_ROTATE.
  backups    the rotated files kept, 1 to MAX_BACKUPS (DEFAULT_BACKUPS when
             not given); only with max_bytes.

The JSON event lines of the standard output are not the log and stay
there; the one-line start errors (ETAPE: CONFIGURATION ERROR, ETAPE:
SERVER NOT STARTED) stay on the standard error.  The server logs no
secret (no token, password nor key): nothing here adds one.
"""
from dataclasses import dataclass, fields
import logging
import logging.handlers
import os
from pathlib import Path
import sys
import time

FORMAT = '%(asctime)s [%(levelname)s] %(message)s'
DATEFMT = '%Y-%m-%d %H:%M:%S'
LEVELS = ('DEBUG', 'INFO', 'WARNING', 'ERROR')
KEYS = ('level', 'file', 'max_bytes', 'backups')
MIN_ROTATE = 65536
MAX_ROTATE = 1 << 40
MAX_BACKUPS = 100
DEFAULT_BACKUPS = 5

# The handler configure() installed on each logger (by name), replaced by
# the next call.
_installed = {}


@dataclass(frozen=True)
class LogSettings:
    """What was asked; None is "not given" (the default, or the other
    source's value)."""
    level: str = None
    file: Path = None
    max_bytes: int = None
    backups: int = None

    def over(self, other):
        """These settings, each one not given taken from `other` (the
        command line over the configuration file)."""
        if other is None:
            return self
        return LogSettings(**{f.name: (getattr(self, f.name) if getattr(self, f.name) is not None
                                       else getattr(other, f.name)) for f in fields(self)})

    def check(self):
        """The settings together: a rotation needs a file.  ValueError."""
        if self.file is None and (self.max_bytes or self.backups is not None):
            raise ValueError('log rotation (max_bytes, backups) needs a log file')
        if self.backups is not None and not self.max_bytes:
            raise ValueError('log backups need a rotation size (max_bytes over 0)')
        return self


def level(value):
    """DEBUG, INFO, WARNING or ERROR (any case)."""
    if not isinstance(value, str) or value.upper() not in LEVELS:
        raise ValueError(f'log level must be one of {", ".join(LEVELS)}')
    return value.upper()


def max_bytes(value):
    if type(value) is not int or not (value == 0 or MIN_ROTATE <= value <= MAX_ROTATE):
        raise ValueError(f'log max_bytes must be 0 (no rotation) or {MIN_ROTATE} to {MAX_ROTATE}')
    return value


def backups(value):
    if type(value) is not int or not 1 <= value <= MAX_BACKUPS:
        raise ValueError(f'log backups must be 1 to {MAX_BACKUPS}')
    return value


def log_file(value, base=None):
    """A non-empty path; relative to `base` when given (the configuration
    file's folder), else as the command line gave it."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError('log file must be a non-empty path')
    path = Path(value)
    if base is not None and not path.is_absolute():
        path = Path(base) / path
    return path


def settings(level_value=None, file_value=None, max_bytes_value=None, backups_value=None,
             base=None):
    """LogSettings from values each checked (None: not given)."""
    return LogSettings(
        level=None if level_value is None else level(level_value),
        file=None if file_value is None else log_file(file_value, base),
        max_bytes=None if max_bytes_value is None else max_bytes(max_bytes_value),
        backups=None if backups_value is None else backups(backups_value))


def _default_stderr(handler):
    """The plain standard-error handler of logging.basicConfig."""
    return (type(handler) is logging.StreamHandler
            and getattr(handler, 'stream', None) in (sys.stderr, sys.__stderr__))


class _Rotating(logging.handlers.RotatingFileHandler):
    """REV7 P3-11: on Windows a rotation fails while another program has
    the log open (PermissionError on the rename).  The line is written to
    the file as it is and the rotation tried again RETRY seconds later."""
    RETRY = 60.0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._not_before = 0.0

    def shouldRollover(self, record):
        if time.monotonic() < self._not_before:
            return False
        return super().shouldRollover(record)

    def doRollover(self):
        try:
            super().doRollover()
        except OSError:
            self._not_before = time.monotonic() + self.RETRY
            if self.stream is None:
                self.stream = self._open()


def file_handler(chosen):
    """The handler of the log file (appended); rotated with max_bytes."""
    path = str(chosen.file)
    if chosen.max_bytes:
        return _Rotating(
            path, mode='a', maxBytes=chosen.max_bytes,
            backupCount=chosen.backups if chosen.backups is not None else DEFAULT_BACKUPS,
            encoding='utf-8')
    return logging.FileHandler(path, mode='a', encoding='utf-8')


def unopened(path):
    """Design 187: why a start could not open this log file, or None.  One
    that is not there is not made: its folder is looked at."""
    try:
        if not path.parent.is_dir():
            return f'{path.parent} is not a folder'
        if path.exists():
            with open(path, 'ab'):
                pass
        elif not os.access(path.parent, os.W_OK):
            return f'{path.parent} cannot be written'
    except OSError as exc:
        return exc.strerror or str(exc)
    return None


def configure(chosen, logger=None):
    """Apply LogSettings to `logger` (the root one by default).  Nothing
    given: nothing changes.  A file: its handler, in the format of the
    standard error, takes the place of the standard-error handler (and of
    the one a previous call installed).  OSError when the file cannot be
    opened (nothing changed then).  Returns the file's handler or None."""
    logger = logging.getLogger() if logger is None else logger
    handler = None
    if chosen.file is not None:
        handler = file_handler(chosen)
        handler.setFormatter(logging.Formatter(FORMAT, DATEFMT))
    if chosen.level is not None:
        logger.setLevel(chosen.level)
    if handler is None:
        return None
    previous = _installed.get(logger.name)
    for old in list(logger.handlers):
        if old is previous or _default_stderr(old):
            logger.removeHandler(old)
            if old is previous:
                old.close()
    logger.addHandler(handler)
    _installed[logger.name] = handler
    return handler
