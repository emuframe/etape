"""The clock of each z/OS against the one of this server (design 181.5).

The two have to have the same UTC time: a return to scratch carries the time of
z/OS, and the server compares it with its own.  Nothing is asked for that: z/OS
already sends its TOD clock, taken with STCK, in two places:

  HELO   the first 8 bytes of the identity of a session, taken just before the
         STC connects (ETAPETCP).
  AUDT   the time of each audit record, and how many leap seconds the TOD
         counts (CVTLSO), which the HELO does not say.

The TOD clock is UTC with the leap seconds that the site counts.  It is not the
local time that an operator sees: neither the time zone nor the summer time
change it.  A site that sets its TOD clock to the local time is a whole number
of quarters of an hour away, and is wrong here too.

What arrives was taken a while before: a moment, or more, never less than
nothing.  So a z/OS that looks ahead of the server is ahead, at least by that.
One that looks behind may be so, or it is the wait: of a HELO, at most what the
STC gives a connection (a minute); of an audit record, hours, if the server was
away, and it is never used to say so.  Of what arrives in a few minutes the one
that waited the least is used: an ACTIVATE sends a HELO of each unit, and what
waited in z/OS comes behind the HELO of the session that opens again.  No longer
than that: whoever mends a clock has to see it.

Memory only, of the threads of the sessions, with no lock: a new tuple each
time.  Of two that arrive together one may be lost, and the next one is the
same.  Nothing of it may end a session: hello() and audit() never raise.
"""
import logging
from typing import NamedTuple

import per_drive_audit as audit

LIMIT = 120                         # seconds: what the return to scratch allows
TOGETHER = 300                      # seconds in which the best word of a clock is the one
LEAP_MOST = 40                      # more than all the leap seconds since 1972
FIRST = 1577836800                  # 2020: what is before is no clock of a z/OS of today


class _Word(NamedTuple):
    when: float                     # of this server, as it arrived
    ahead: float                    # seconds that the TOD was ahead, with its leap seconds
    hello: bool


class Clocks:
    def __init__(self):
        self._words, self._leap = {}, {}        # by system (None: the server names none)

    @staticmethod
    def _seconds(tod):
        """The instant of a TOD clock, in Unix time, with its leap seconds; None
        for what is not one."""
        seconds = (tod >> 12) / 1000000 - audit.TOD_UNIX
        return seconds if seconds >= FIRST else None

    def hello(self, *args):
        """(system, the first 8 bytes of the identity of a HELO, when it
        arrived)."""
        self._take(self._hello, args)

    def audit(self, *args):
        """(system, an AUDT that is good (per_drive_audit.decode_payload), when
        it arrived)."""
        self._take(self._audit, args)

    @staticmethod
    def _take(what, args):
        try:
            what(*args)
        except Exception:
            logging.exception('ETAPE clocks: what a z/OS said of its time was not taken')

    def _hello(self, system, stamp, received):
        taken = self._seconds(int.from_bytes(stamp[:8], 'big'))
        if taken is None:
            return
        word, before = _Word(received, taken - received, True), self._words.get(system)
        if (before is None or not before.hello or before.ahead < word.ahead
                or not 0 <= received - before.when <= TOGETHER):
            self._words[system] = word

    def _audit(self, system, payload, received):
        _, count, leap, _ = audit.HEADER.unpack_from(payload)
        self._leap[system] = leap
        taken = [self._seconds(record[5]) for record in audit.RECORD.iter_unpack(
            payload[audit.HEADER.size:]) if record[1] != audit.GAP]
        newest = max((each for each in taken if each is not None), default=None)
        if newest is None or newest - leap - received < -LIMIT:
            return                              # it waited, or z/OS is behind: nobody knows
        word, before = _Word(received, newest - received, False), self._words.get(system)
        if (before is None or before.ahead < word.ahead or abs(self.ahead(system)) > LIMIT
                or not 0 <= received - before.when <= TOGETHER):
            self._words[system] = word

    def ahead(self, system):
        """How many seconds that z/OS is ahead of this server (negative:
        behind), or None: it has not said since the start.  Until its leap
        seconds are known, what may be them does not count."""
        word, leap = self._words.get(system), self._leap.get(system)
        if word is None:
            return None
        return word.ahead - (min(max(word.ahead, 0), LEAP_MOST) if leap is None else leap)

    def when(self, system):
        """When that was, in Unix time, or None."""
        word = self._words.get(system)
        return word and word.when


def difference_text(ahead):
    """For a person: how far and to what side, and, when it is that far, what
    it looks like."""
    away = abs(ahead)
    text = f'{away:.0f} SECONDS' if away < 600 else f'{away / 60:.0f} MINUTES'
    text += ' AHEAD OF' if ahead > 0 else ' BEHIND'
    local = away > 1800 and abs(away - round(away / 900) * 900) <= LIMIT
    return f'{text} THE ONE OF THIS SERVER' + (': IT MAY BE A LOCAL TIME' if local else '')
