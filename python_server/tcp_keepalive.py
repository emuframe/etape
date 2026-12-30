"""D33 (issue #185): TCP keepalive on an accepted ETP2 connection.

A peer that vanishes without FIN or RST (an LPAR or host crash, a network
cut) leaves the connection open for ever on this side: an idle session has
no deadline, so the server kept the unit and answered the successor's HELO
DEVICE IN USE.  With keepalive the stack probes an idle connection and,
when the peer stops answering, reports an error on the socket, which ends
the session as any reset does.  Default (30, 10, 6): the first probe after
30 s idle, then every 10 s, six unanswered probes: about 90 s.  On Linux,
with a retransmission limit (retransmit(), 120 s by default), that limit
instead of the six probes: "when used with the TCP keepalive (SO_KEEPALIVE)
option, TCP_USER_TIMEOUT will override keepalive to determine when to close
a connection due to keepalive failure" (tcp(7), man-pages; not measured).  A
live z/OS stack answers probes at once, however busy its jobs are.
"""
import socket
import sys

DEFAULT = (30, 10, 6)          # idle seconds, probe interval seconds, probes


def parse(text):
    """'IDLE,INTERVAL,COUNT' or 'off' (None)."""
    if text.strip().lower() == 'off':
        return None
    parts = text.split(',')
    if len(parts) != 3:
        raise ValueError('keepalive is IDLE,INTERVAL,COUNT or off')
    idle, interval, count = (int(p) for p in parts)
    if not (1 <= idle <= 7200 and 1 <= interval <= 600 and 1 <= count <= 255):
        raise ValueError('keepalive out of range')
    return idle, interval, count


def enable(sock, values=DEFAULT):
    """SO_KEEPALIVE with the given times.  TCP_KEEPIDLE/INTVL/CNT where the
    platform has them (Linux, Windows 10 1709+); otherwise Windows'
    SIO_KEEPALIVE_VALS (idle and interval; the count is the system's)."""
    idle, interval, count = values
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    names = ('TCP_KEEPIDLE', 'TCP_KEEPINTVL', 'TCP_KEEPCNT')
    if all(hasattr(socket, n) for n in names):
        try:
            for name, value in zip(names, (idle, interval, count)):
                sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), value)
            return
        except OSError:
            pass
    if hasattr(socket, 'SIO_KEEPALIVE_VALS'):
        sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, idle * 1000, interval * 1000))


# Retransmission limit (01-11, series QJ): keepalive covers an idle peer;
# data the peer does not acknowledge is the retransmission timer's.  Windows
# gives up after ~19 s by default (5 retransmissions from ~300 ms): on 31-10
# two of 32 sessions of the lab were cut so (WinError 10060) while the PC's
# network adapter was losing packets, one job ended S714.  120 s rides out
# such a pause and stays below the units' MIH (3 minutes).
RETRANSMIT_DEFAULT = 120       # seconds
TCP_MAXRT = 5                  # ws2ipdef.h: retransmission timeout, seconds


def parse_retransmit(text):
    """'SECONDS' (1-3600) or 'off' (None: the system's own)."""
    if text.strip().lower() == 'off':
        return None
    seconds = int(text)
    if not 1 <= seconds <= 3600:
        raise ValueError('retransmit is 1-3600 seconds or off')
    return seconds


def retransmit(sock, seconds=RETRANSMIT_DEFAULT):
    """How long unacknowledged data is retransmitted before the connection
    fails: TCP_USER_TIMEOUT (milliseconds) where the platform has it
    (Linux), else Windows' TCP_MAXRT (seconds).  Returns the option set, or
    None on a platform with neither."""
    if hasattr(socket, 'TCP_USER_TIMEOUT'):
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, seconds * 1000)
        return 'TCP_USER_TIMEOUT'
    if sys.platform == 'win32':
        sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, 'TCP_MAXRT', TCP_MAXRT), seconds)
        return 'TCP_MAXRT'
    return None
