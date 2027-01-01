"""S2 (DEF-6): the times the server writes in its files, in one place.

They are UTC, 'YYYY-MM-DDTHH:MM:SSZ', as the API and the audit journal give
them; a quarantine folder's stamp too, 'YYYYMMDD-HHMMSSZ'.  Until 0.1.1 the
files of the retained and the scratch volumes, their journals and the
quarantine folders had the machine's local time with no zone.  Those are
still read (no Z: local time) and never rewritten.

Two times are compared as instants, never as texts nor by a folder's name:
beside the old form a text compares wrong by the zone's difference.  A text
that is not a time gives None, never an exception: a damaged stamp must not
fail a tape write or a pass (each caller says what an unknown time means).

The scratch state (.etape-scratch.json, and a stand-alone library's catalog)
carries both forms, 'since' as before and 'since_utc' (stamps(), entry_epoch()):
the published 0.1.1 reads 'since' at the first write of each mount and
fails on a Z, after the store took the write, so going back to it would
retain every volume written.
"""
import calendar
import re
import time

STAMP = '%Y-%m-%dT%H:%M:%S'
FOLDER = '%Y%m%d-%H%M%S'
MOMENT = re.compile(r'(\d{4}-\d\d-\d\d)(?:T(\d\d)(?::(\d\d)(?::(\d\d)(?:\.(\d{1,9}))?)?)?Z?)?',
                    re.ASCII)
# A quarantine folder: its stamp, the volume and what put it there.
QUARANTINED = re.compile(r'(\d{8}-\d{6}Z?)-([A-Z0-9]{6})(-[a-z]+)?')


def utc_stamp(when=None):
    """An instant (epoch seconds, default now) as the files say it."""
    return time.strftime(STAMP, time.gmtime(when)) + 'Z'


def local_stamp(when=None):
    """The form of 0.1.1: local time with no zone (stamps())."""
    return time.strftime(STAMP, time.localtime(when))


def folder_stamp(when=None):
    """The stamp a quarantine folder's name begins with."""
    return time.strftime(FOLDER, time.gmtime(when)) + 'Z'


def _epoch(text, form):
    if not isinstance(text, str):
        return None
    try:
        if text.endswith('Z'):
            return float(calendar.timegm(time.strptime(text[:-1], form)))
        return time.mktime(time.strptime(text, form))
    except (ValueError, OverflowError):
        return None


def moment(text):
    """The microseconds since 1970 of a time of the API, in UTC with or without
    a Z: a date, which is its first moment, or a date and a time, with as much
    of it as there is; None of any other text.  A stamp with a fraction and one
    without are not in the order of their texts ("00.5Z" is before "00Z"):
    D267."""
    match = MOMENT.fullmatch(text) if isinstance(text, str) else None
    if match is None:
        return None
    day, hour, minute, second, fraction = match.groups()
    try:
        whole = calendar.timegm(time.strptime(
            f'{day}T{hour or "00"}:{minute or "00"}:{second or "00"}', STAMP))
    except (ValueError, OverflowError):
        return None
    return whole * 1000000 + int((fraction or '0')[:6].ljust(6, '0'))


def epoch(text):
    """The instant of a stamp of a file (Z: UTC; none: local time), or None."""
    return _epoch(text, STAMP)


def stamps(key, when=None):
    """{key: local, key_utc: UTC} of an entry of the scratch state."""
    when = time.time() if when is None else when
    return {key: local_stamp(when), f'{key}_utc': utc_stamp(when)}


def entry_epoch(entry, key='since'):
    """The instant of an entry's stamp: its UTC form, else the old one."""
    when = epoch(entry.get(f'{key}_utc'))
    return epoch(entry.get(key)) if when is None else when


def entry_utc(entry, key='since'):
    """That stamp as the API gives it (UTC, Z), or None."""
    when = entry_epoch(entry, key)
    return None if when is None else utc_stamp(when)


def folder_epoch(name):
    """The instant a quarantine folder's name says, or None."""
    match = QUARANTINED.fullmatch(name)
    return None if match is None else _epoch(match.group(1), FOLDER)


def by_age(folders):
    """These quarantine folders (paths), the oldest first: by the instant of
    their stamps (an unreadable one before every other), then by name."""
    return sorted(folders, key=lambda folder: (folder_epoch(folder.name) or 0.0, folder.name))
