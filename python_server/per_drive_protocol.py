"""ETP2, the versioned per-drive framing: the commands and capabilities, the
frame and the incremental decoder the listener reads its sockets with.

See ETAPE_PER_DRIVE_PROTOCOL.md.  This module never touches a tape image.
The client side of a session (what the STC does) is not here: its model
for the tests is python_server/tests/etp2_client.py.
"""
from dataclasses import dataclass
import re
import struct

from aws_format import MAX_BLOCK

VERSION = 2
MAX_PAYLOAD = 16 * 1024 * 1024
HELO_PAYLOAD = 4                        # the capabilities that a HELO asks for
# P16b (design 29.4.2): HELO capabilities, u32.  A HELO carries 4 bytes,
# the capabilities it asks for, and is answered with the 16-byte token and
# the accepted subset (20 bytes).  The STC and the server are of one level
# (the user, 25-11): a HELO without the word is refused (status 5,
# CAPABILITY WORD REQUIRED), before any session.
CAP_ZWRITE = 0x80000000     # the client may send compressed WBAS entries
CAP_ZREAD = 0x40000000      # the client accepts compressed RABS entries
# Design 32: scratch sync.  The eighth byte of MNTS may be MNTS_SCRATCH
# (the volume came from the scratch selector) and the library commands
# travel with mount zero on a session with nothing mounted.
CAP_SCRATCH = 0x20000000
# 32e (design 32.11): the STC executes the RMM steps of the retained
# volumes: RMMQ asks for one (step u32, VOLSER, verb u8; zeros = none) and
# RMMR returns its result (per_drive_rmmflow.decode_result), mount zero on
# a session with nothing mounted, as the library commands.
CAP_RMM = 0x10000000
# P22 B (design 36.5): the client may send up to `depth` WBAS before the
# first is answered (never another command behind one); answers keep the
# order, and a failed WBAS ends the session before the next one runs.  The
# depth travels in the low byte as a set, so that the accepted word stays
# a subset of the asked one: bit d-1 is depth d (2..8).  The client asks
# for every depth it can use; the server answers one, the largest it allows.
CAP_PIPE = 0x08000000
PIPE_DEPTHS = 0x000000FE
# M1 (design 42): the STC sends the audit records of the OCE exit (AUDT:
# per_drive_audit.HEADER and up to 32 records; the answer is their number,
# a u32), mount zero on a session with nothing mounted, as the library
# commands.
CAP_AUDIT = 0x04000000
# M1 (design 42.8, user 15-10: the job in the MNTS line): MNTS carries
# VOLSER, mode, flags (the eighth byte, CAP_SCRATCH's), then the job name,
# JOBID and user of the address space that asked for the mount, EBCDIC, 8
# bytes each (zeros or blanks: unknown), and CAP_MNTLBL's byte: 33 bytes,
# every mount (MNTS_LENGTHS).
CAP_MNTJOB = 0x02000000
# D26 (issue #157): the mount metadata carries MEDIA_ECCST (X'40') for an
# extended cartridge.
CAP_MEDIA = 0x01000000
# Design 69 (27-10): stand-alone units (MODE=STANDALONE, no RMM, no OAM).
# SCRA asks the server for a scratch volume of a unit's stand-alone library
# (the server's own catalog) and reserves it for that unit; the unit then
# mounts it with MNTS and MNTS_SCRATCH.  The server accepts the capability
# when it serves at least one stand-alone library.
CAP_STANDALONE = 0x00800000
# Design 78 (D67, issue #297): blocks longer than 65535 bytes, up to the
# library's max_block (a 3590's 262,144).  The server grants it when the
# unit's library takes them; only a session that has it writes such a block
# (WBAS) or receives one (RABS).  The entry lengths are already u32: nothing
# else in the frames changes.
CAP_BIGBLK = 0x00400000
# Design 91a (07-11, variant D' of 91.5): the client names its z/OS system.
# With CAP_SYSTEM asked, the HELO's 16-byte session identity (the nonce,
# header +16) is the client's STCK (bytes 0-7, as before) and the system
# name (bytes 8-15: ASCII, 1-8 of A-Z 0-9 @ # $, blank padded); the payload
# is still the 4 bytes of the capabilities.  The server accepts it only
# when its configuration names systems (91.6); one that does not removes
# the bit and serves the HELO.  A server that names systems refuses
# (status 5) a HELO without it: SYSTEM IDENTITY REQUIRED (the user,
# 91.13b).
CAP_SYSTEM = 0x00200000
# Design 95 (09-11): capacities above 4 GiB - 1 (a 3590's 10 and 20 GB, a
# custom one up to 4 TB).  The mount metadata carries such a capacity in
# KiB, rounded up, with CAPACITY_KIB (X'10') in its flags
# (per_drive_media); one up to 4 GiB - 1 goes in bytes.  Nothing else of
# the frames changes.
CAP_BIGCAP = 0x00100000
# Design 95c (D92, #349): the cartridge's end in the WBAS answer.  A real
# drive presents unit exception on a Write "issued after the tape has moved
# past the logical end-of-tape" (GC35-0042-4, ch. 1); ETAPE's tape is the
# server, which knows every byte stored before a write position.  To a
# session that asked for it, and only on a library that counts device
# bytes (capacity_mode "device"), the WBAS answer is 16 bytes: base, count,
# the next position and a fourth word, WBAS_LOGICAL_END when the image of
# the cartridge after the batch reaches its capacity, and WBAS_PHYSICAL_END
# too past the capacity and a sixteenth, at least 8 MiB (design 95.12;
# per_drive_store.physical_end) (0 with no limit).  The STC presents
# them on the unit's next Write, as the drive.  A session without it gets
# the 12 bytes of before.
CAP_EOTWARN = 0x00080000
WBAS_LOGICAL_END = 0x80000000
WBAS_PHYSICAL_END = 0x40000000
# Design 103 (phase 1, HA103 4.2): the store's identity.  To a HELO that
# asks for it, the answer is the 16-byte session, the 4 bytes of the
# capabilities and the 16 bytes of the store identity (36 in all): a random
# id the server makes once beside its primary library (per_drive_storeid).
# The STC keeps the one its ACTIVATE saw and refuses a server that answers
# with another, so that a wrong second address cannot send its mounts to a
# different store (silent data loss by configuration).  A HELO that does
# not ask for it is answered with the 20 bytes, as one to a store without
# an identity (the server always has one; only a test's store has none).
CAP_STOREID = 0x00040000
STORE_ID_BYTES = 16
# D154 (issue #430, design 132): the label type of the mount request, the
# 33rd byte of MNTS (after CAP_MNTJOB's fields): position 8 of z/OS's mount
# message as the drive received it
# (MSGDISP MOUNT, LABEL=: EBCDIC 'S' SL or SUL, 'N' NL, LTM or bypass label
# processing, 'A' AL or AUL, 'X' NSL, a blank none given, '?' one MSGDISP
# does not know), or X'00': the mount has no such message, or the STC does
# not know it.  It is the operator's information (a library mounts the
# volume whatever it says); the server keeps it with the mount for its log
# and for the remount loop guard, which counts no SL request: z/OS never
# rejects an ETAPE cartridge (always a VOL1) for its label on one.  Any
# other byte is taken as not known, never refused.
CAP_MNTLBL = 0x00020000
MOUNT_LABELS = {0xE2: 'S', 0xD5: 'N', 0xC1: 'A', 0xE7: 'X', 0x40: ' ', 0x6F: '?'}
LABEL_SL = 'S'
# Design 132.16: what z/OS did with a mount, said when it is unloaded.  With
# it UMNT may carry one byte: UMNT_VERIFIED, z/OS wrote on the drive's
# display the serial number and label type of the volume mounted (MSGDISP
# VERIFY: "a volume that has been accepted for processing"; LOAD DISPLAY
# format 001, a blank, the VOLSER and the label type), and UMNT_READ, a
# channel program of z/OS read or spaced over a block of the tape.  It is
# what the operator of a real drive sees: a cartridge z/OS loaded, read and
# did not accept is a rejected one.  The remount loop guard counts a mount
# as a turn of a loop only then, whatever its label type.  The other bits
# are zero and ignored.  A UMNT with no payload says nothing (the STC could
# not tell: that mount is no turn).  The STC and the server are of one
# level: the STC sends the byte in every UMNT it can, and the server takes a
# unit session that does not ask for the capability for a STC of another
# level (served; the guard off for its unit, said once at its HELO).
CAP_VERIFY = 0x00010000
UMNT_VERIFIED = 0x80
UMNT_READ = 0x40
CAPABILITIES = (CAP_ZWRITE | CAP_ZREAD | CAP_SCRATCH | CAP_RMM | CAP_PIPE | PIPE_DEPTHS
                | CAP_AUDIT | CAP_MNTJOB | CAP_MEDIA | CAP_STANDALONE | CAP_BIGBLK
                | CAP_SYSTEM | CAP_BIGCAP | CAP_EOTWARN | CAP_STOREID | CAP_MNTLBL
                | CAP_VERIFY)


def mount_label(payload):
    """D154 (design 132): the label type a MNTS payload carries ('S', 'N',
    'A', 'X', ' ' or '?'), or None: X'00' (not known to the STC), a byte
    MSGDISP does not write there or a payload that is not a MNTS's 33
    bytes."""
    if len(payload) != 33:
        return None
    return MOUNT_LABELS.get(payload[32])


@dataclass(frozen=True)
class Unloaded:
    """Design 132.16: what z/OS did with a mount (the byte of a UMNT on a
    session with CAP_VERIFY): read, a channel program read or spaced over
    a block of the tape; verified, z/OS wrote VERIFY of the volume on the
    drive (it accepted it)."""
    read: bool
    verified: bool

    @property
    def rejected(self):
        """z/OS read the cartridge and did not accept it: what an
        operator sees of a rejected one."""
        return self.read and not self.verified


def unmount_signal(payload):
    """Design 132.16: what a UMNT payload says z/OS did with the mount, an
    Unloaded, or None: no payload (a session without CAP_VERIFY, or a STC
    that could not tell).  ValueError on any other length."""
    if not payload:
        return None
    if len(payload) != 1:
        raise ValueError('a UMNT carries one byte at most')
    return Unloaded(bool(payload[0] & UMNT_READ), bool(payload[0] & UMNT_VERIFIED))
SYSTEM_NAME = re.compile(r'[A-Z0-9@#$]{1,8}')


def valid_system_name(name):
    """Design 91a: a system name, 1-8 of A-Z 0-9 @ # $ (CVTSNAME's
    characters; SYSTEM= of ETAPECFG)."""
    return isinstance(name, str) and SYSTEM_NAME.fullmatch(name) is not None


def identity_system(session):
    """Design 91a: the system name a HELO identity carries in its bytes
    8-15, or None when they are not one (blank padding only, 1-8 of
    A-Z 0-9 @ # $)."""
    if not isinstance(session, (bytes, bytearray)) or len(session) != 16:
        return None
    raw = bytes(session[8:16])
    name = raw.rstrip(b' ')
    try:
        text = name.decode('ascii')
    except UnicodeDecodeError:
        return None
    return text if valid_system_name(text) else None


def helo_system(frame):
    """Design 91a: the system a HELO request names (CAP_SYSTEM asked and
    its identity bytes a valid name), or None."""
    if (frame.command != b'HELO' or frame.response or len(frame.payload) != 4
            or not int.from_bytes(frame.payload, 'big') & CAP_SYSTEM):
        return None
    return identity_system(frame.session)
# Design 78: the longest block a session without CAP_BIGBLK carries.
SMALL_BLOCK = MAX_BLOCK


class BlockTooLarge(ValueError):
    """Design 78: a block the session cannot carry: longer than 65535 bytes
    without CAP_BIGBLK, longer than its library's max_block, or longer than
    the window the client asked for.  The request is refused (status 5)
    with nothing moved or written; the volume is not retained."""
# Design 44 (D13): the control session.  A session with this reserved device
# is bound to no unit and never mounts: HELO and the library orders only
# (CONTROL_COMMANDS), mount zero, and of the capabilities only these.  The
# STC sends the audit records (and the RMM and scratch orders) through it
# while every unit is busy; losing it costs no mount.
CONTROL_DEVICE = 0x0600
# Design 91a: the control session names its system too (one 0600 a system).
# Design 103: and checks the store identity as a unit does.
CONTROL_CAPABILITIES = (CAP_SCRATCH | CAP_RMM | CAP_AUDIT | CAP_STANDALONE | CAP_SYSTEM
                        | CAP_STOREID)


def pipe_depth_bit(depth):
    """The capability bit of a pipeline depth (2..8)."""
    if type(depth) is not int or not 2 <= depth <= 8:
        raise ValueError('Invalid pipeline depth')
    return 1 << (depth - 1)


RMM_COMMANDS = (b'RMMQ', b'RMMR')
AUDIT_COMMANDS = (b'AUDT',)
MNTS_SCRATCH = 0x80
# The two MNTS the STC sends (ETAPETCP): 33 bytes, every mount (TC2MNT: the
# VOLSER, the mode, the flags, the job fields and the label type), and 7,
# the VOLSER and the mode alone: the remount of TC2RRD, which resumes a read
# whose session was lost (a new session, a new mount identity; ETAP311I).
# The 8 and 32 bytes of earlier STCs are refused (INVALID MNTS).
MNTS_LENGTHS = (7, 33)
# Those two lengths (8: before 42.8's job fields; 32: before D154's label
# type): the server's ETP2 MNTS line of such a refusal names the volume
# when readable, says the length and that the STC and the server are not
# of one level (per_drive_service _log_mount_result).
MNTS_EARLIER_LENGTHS = (8, 32)
# SCRV (design 32b-2): one volume RMM returned to scratch (the EDG_EXIT200
# notice); it needs CAP_SCRATCH.  B5 (01-11): the complete list of design 32
# (SCRB/SCRL/SCRE, a manual audit the STC never sends) is retired: unknown
# commands, so with mount zero a protocol error.  Design 69: SCRA, a scratch
# for a stand-alone unit (CAP_STANDALONE): the unit's device number u16 ->
# result u8 (SCRA_*) and the VOLSER (6 ASCII; blanks without one).
SCRATCH_COMMANDS = (b'SCRV',)
LIBRARY_COMMANDS = SCRATCH_COMMANDS + (b'SCRA',)
SCRA_RESERVED, SCRA_EMPTY, SCRA_NOT_STANDALONE = 0, 1, 2
NO_VOLUME = b' ' * 6


def encode_scra(result, volume=None):
    """Design 69: SCRA's answer, the result byte and the VOLSER (blanks
    without one)."""
    if result == SCRA_RESERVED:
        if not isinstance(volume, str) or not re.fullmatch(r'[A-Z0-9]{6}', volume):
            raise ValueError('A reserved scratch needs its VOLSER')
        return bytes([result]) + volume.encode('ascii')
    if result not in (SCRA_EMPTY, SCRA_NOT_STANDALONE) or volume is not None:
        raise ValueError('Invalid SCRA result')
    return bytes([result]) + NO_VOLUME


CONTROL_COMMANDS =(b'HELO',) + LIBRARY_COMMANDS + RMM_COMMANDS + AUDIT_COMMANDS
COMPRESSED = 0x80000000     # entry length flag; the logical length follows
HEADER = struct.Struct('!4sHHIHH16sQQ4s')


class ProtocolError(ValueError):
    pass


# Design 146.9 and 147.2: the image of the volume asked is on its way from
# the cloud.  Nothing is mounted and the session goes on: the STC asks again
# with a new MNTS.  Only an MNTS is answered so.
STATUS_RECALLING = 7


def last_status(command):
    return STATUS_RECALLING if command == b'MNTS' else 6


@dataclass(frozen=True)
class Frame:
    session: bytes
    request: int
    device: int
    mount: int
    command: bytes
    payload: bytes = b''
    response: bool = False
    status: int = 0

    def validate(self):
        if not isinstance(self.session, bytes) or len(self.session) != 16 or not any(self.session):
            raise ProtocolError('Invalid session identity')
        # Design 51 (step 2): the frame checks only that the device fits the
        # header (u16).  Which units the library serves is the configured
        # policy's, decided at HELO (INELIGIBLE, status 5); after it every
        # frame must carry its session's device.
        if type(self.device) is not int or not 0 <= self.device <= 0xffff:
            raise ProtocolError('Invalid device')
        if self.device == CONTROL_DEVICE and self.command not in CONTROL_COMMANDS:
            raise ProtocolError('The control session carries no tape command')
        if (type(self.request) is not int or type(self.mount) is not int
                or not 0 < self.request < 2**64 or not 0 <= self.mount < 2**64):
            raise ProtocolError('Invalid request or mount identity')
        if not isinstance(self.command, bytes) or not re.fullmatch(rb'[A-Z0-9]{4}', self.command):
            raise ProtocolError('Invalid command')
        if self.command in LIBRARY_COMMANDS + RMM_COMMANDS + AUDIT_COMMANDS:
            if self.mount != 0:
                raise ProtocolError('Library commands require mount zero')
        elif (self.command == b'HELO') != (self.mount == 0):
            raise ProtocolError('HELO requires mount zero; other commands require a mount')
        if (type(self.status) is not int or not 0 <= self.status <= last_status(self.command)
                or (not self.response and self.status)):
            raise ProtocolError('Invalid response status')
        if self.command == b'HELO':
            if self.request != 1:
                raise ProtocolError('Invalid HELO request number')
            if not self.response and len(self.payload) not in (0, HELO_PAYLOAD):
                raise ProtocolError('HELO request has payload')
            # A request without its word (0 bytes) is still a frame: the
            # service answers it, refused (status 5).
            if self.response and not self.status and (
                    len(self.payload) not in (20, 20 + STORE_ID_BYTES)   # design 103
                    or not any(self.payload[:16])):
                raise ProtocolError('Invalid server session token')
        if self.status and (len(self.payload) > 256 or not self.payload.isascii()):
            raise ProtocolError('Invalid error payload')
        if not isinstance(self.payload, bytes) or len(self.payload) > MAX_PAYLOAD:
            raise ProtocolError('Invalid payload length or type')
        if type(self.response) is not bool:
            raise ProtocolError('Invalid response flag')

    def encode(self):
        self.validate()
        return HEADER.pack(b'ETP2', VERSION, int(self.response), len(self.payload),
                           self.device, self.status, self.session, self.request,
                           self.mount, self.command) + self.payload

    @property
    def identity(self):
        return self.session, self.request, self.device, self.mount, self.command


class Decoder:
    """Incremental single-frame decoder with a bounded buffer and sticky failure."""
    def __init__(self):
        self.buffer = bytearray()
        self.expected = HEADER.size
        self.fields = None
        self.failed = False
        # P22 B (design 36.5): with CAP_PIPE the bytes after a complete
        # frame are the next frame's; take() returns it.  The listener
        # decides whether a frame may wait (one WBAS behind a WBAS).
        self.pipeline = False
        self.rest = b''
        # S4 (review of 23-10): receive() reads the payload into a buffer
        # of its size, filled up to `filled`.
        self.payload = None
        self.filled = 0
        # Design 114: the most that a header may announce.  That buffer is
        # made before a client has said who it is.
        self.limit = MAX_PAYLOAD

    def take(self):
        """With pipeline: the next frame among the bytes already received,
        or None (then they are buffered and rest is empty)."""
        if not self.rest:
            return None
        data, self.rest = self.rest, b''
        return self.feed(data)

    def feed(self, data):
        if self.failed:
            raise ProtocolError('Session decoder invalidated')
        if self.rest:
            data, self.rest = self.rest + bytes(data), b''
        try:
            view = memoryview(data)
            while view:
                take = min(len(view), self.expected - len(self.buffer))
                self.buffer.extend(view[:take])
                view = view[take:]
                if len(self.buffer) < self.expected:
                    return None
                if self.fields is None:
                    if self._header():
                        continue
                if view:
                    if not self.pipeline:
                        raise ProtocolError('Pipelining is not supported')
                    self.rest = bytes(view)
                session, request, device, mount, command, flags, status = self.fields
                frame = Frame(session, request, device, mount, command,
                              bytes(self.buffer[HEADER.size:]), bool(flags), status)
                frame.validate()
                self.buffer = bytearray()
                self.fields = None
                self.expected = HEADER.size
                return frame
            return None
        except (ProtocolError, TypeError, struct.error) as exc:
            self.failed = True
            raise ProtocolError(str(exc)) from exc

    def _header(self):
        """The header in self.buffer is complete: check it and keep its
        fields.  True when a payload follows."""
        magic, version, flags, size, device, reserved, session, request, mount, command = HEADER.unpack(self.buffer)
        if magic != b'ETP2' or version != VERSION:
            raise ProtocolError('Incompatible protocol')
        if (flags not in (0, 1) or reserved > last_status(command) or (flags == 0 and reserved)
                or size > self.limit):
            raise ProtocolError('Invalid header or oversized payload')
        self.fields = session, request, device, mount, command, flags, reserved
        self.expected = HEADER.size + size
        return size > 0

    def receive(self, sock):
        """S4 (review of 23-10): read from sock straight into the frame being
        assembled, never past it: the rest of its header, then its payload
        into one buffer of its size with recv_into (feed copied each chunk,
        then the payload twice more).  A pipelined next frame stays in the
        socket for the next call, so `rest` is never used here.  Returns
        (count, frame): count 0 is the peer's end of file; frame is None
        until it is complete.  The listener's path; not to be mixed with
        feed() on the same decoder."""
        if self.failed:
            raise ProtocolError('Session decoder invalidated')
        try:
            if self.fields is None:
                data = sock.recv(HEADER.size - len(self.buffer))
                if not data:
                    return 0, None
                self.buffer.extend(data)
                if len(self.buffer) < HEADER.size:
                    return len(data), None
                if not self._header():
                    return len(data), self._finish(b'')
                self.payload, self.filled = bytearray(self.expected - HEADER.size), 0
                return len(data), None
            count = sock.recv_into(memoryview(self.payload)[self.filled:])
            if not count:
                return 0, None
            self.filled += count
            if self.filled < len(self.payload):
                return count, None
            payload, self.payload, self.filled = bytes(self.payload), None, 0
            return count, self._finish(payload)
        except (ProtocolError, TypeError, struct.error) as exc:
            self.failed = True
            raise ProtocolError(str(exc)) from exc

    def _finish(self, payload):
        """receive(): the frame of the kept header and this payload."""
        session, request, device, mount, command, flags, status = self.fields
        frame = Frame(session, request, device, mount, command, payload, bool(flags), status)
        frame.validate()
        self.buffer = bytearray()
        self.fields = None
        self.expected = HEADER.size
        return frame

    def eof(self):
        self.failed = True
        raise ProtocolError('Truncated response' if self.buffer or self.rest or self.payload
                            else 'Connection closed')
