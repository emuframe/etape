"""Version-2 command state per connection; no network or IBM calls here."""
import contextlib
from dataclasses import replace
from functools import partial
import ipaddress
import json
import logging
import os
from pathlib import Path
import struct
import threading
import time

from per_drive_protocol import (CAP_PIPE, PIPE_DEPTHS, pipe_depth_bit, CAP_RMM, CAP_SCRATCH, CAP_ZREAD, CAP_ZWRITE, CAPABILITIES, COMPRESSED,
                                MNTS_EARLIER_LENGTHS, MNTS_LENGTHS, MNTS_SCRATCH, RMM_COMMANDS,
                                ProtocolError,
                                AUDIT_COMMANDS, CAP_AUDIT, CAP_MNTJOB, CONTROL_CAPABILITIES,
                                CONTROL_DEVICE, CAP_STANDALONE, SCRA_NOT_STANDALONE, SCRA_RESERVED,
                                encode_scra, CAP_BIGBLK, SMALL_BLOCK, BlockTooLarge, CAP_SYSTEM,
                                CAP_EOTWARN, WBAS_PHYSICAL_END,
                                CAP_STOREID, identity_system, helo_system,
                                CAP_MNTLBL, CAP_VERIFY, LABEL_SL, STATUS_RECALLING,
                                mount_label, unmount_signal)
from per_drive_compression import PackedBlock
from per_drive_media import CAPACITY_KIB, LAYOUT as MNTM_LAYOUT
import aws_format
import per_drive_audit
import per_drive_cloudstate as cloudstate
import per_drive_fence as fence
import per_drive_lab
import per_drive_progress as progress
import per_drive_rmmflow
import per_drive_scratchsync
import per_drive_uses
from per_drive_ownership import OwnershipError, RecallNeeded, unit_key, unit_label
from per_drive_durability import RecoveryRequired
from per_drive_policy import EligibilityError
from per_drive_room import WriteRefused
from per_drive_store import StoreUnavailable
from per_drive_awaited import AwaitedLibrary
from per_drive_bounded import GIVE_UP, NotNow, bounded
from per_drive_drain import HandOver
from per_drive_remount import AUDIT_SLOW_S, Unproven
from per_drive_times import utc_stamp
from per_drive_tls import refusal as tls_refusal


class RequestError(ValueError):
    pass


class InTheCloud(RequestError):
    """Design 146.9: a mount not done, for the volume's image is only in the
    cloud: the status and the text of its answer.  Never 2 nor 4: 4 would have
    a good volume held in RMM."""

    def __init__(self, status, text):
        super().__init__(''.join(c if ' ' <= c <= '~' else '?' for c in str(text))[:256])
        self.status = status


class BeingRead(InTheCloud):
    """D239: a mount not done yet, for the volume is read whole first, after
    its folder failed: z/OS asks again, as for one that comes from the cloud."""


class CameBack(InTheCloud):
    """Design 188: a scratch mount not done, for an old image of the volume came
    back from quarantine and RMM still has it as scratch: z/OS takes another
    candidate (1)."""


class LibraryMissing(InTheCloud):
    """Design 176.4: a mount not done, for its library is not open.  quiet: the
    log has said it already a moment ago."""

    def __init__(self, status, text, quiet=False):
        super().__init__(status, text)
        self.quiet = quiet


class DiskTooFull(InTheCloud):
    """Design 180: a new scratch mount not done, for the disk of its library is
    over refuse_scratch_percent.  Status 1, as of a library that is missing:
    DFSMSrmm keeps the volume scratch and z/OS takes another candidate."""


class LibraryOpened(HandOver):
    """Design 176.4: this session began while its library was missing, and it
    is open now: the session ends with no answer and its unit begins another
    one, which finds it.  A mount that waited is asked for again there."""


# FD2 (08-10): a compressed WBAS entry the server refuses is kept for
# diagnosis when ETAPE_ZREJECT_DIR names a directory, at most
# ZREJECT_LIMIT per process: the stream as sent (.bin) and its logical
# length and reason (.json).  Nothing else changes: the batch is still
# refused before anything mutates.
ZREJECT_LIMIT = 16
_zreject_lock = threading.Lock()
_zreject_count = 0


def _keep_rejected(stored, logical, reason):
    global _zreject_count
    directory = per_drive_lab.get('ETAPE_ZREJECT_DIR')
    if not directory:
        return None
    with _zreject_lock:
        if _zreject_count >= ZREJECT_LIMIT:
            return None
        _zreject_count += 1
        number = _zreject_count
    stem = f'zreject-{time.strftime("%Y%m%dT%H%M%S")}-{os.getpid()}-{number:02d}'
    try:
        path = Path(directory)
        path.mkdir(parents=True, exist_ok=True)
        (path / f'{stem}.bin').write_bytes(bytes(stored))
        (path / f'{stem}.json').write_text(json.dumps(
            {'logical': logical, 'stored': len(stored), 'reason': reason}), encoding='utf-8')
    except OSError as exc:
        logging.warning('ETP2 rejected compressed entry not kept: %s', exc)
        return None
    logging.warning('ETP2 rejected compressed entry kept as %s (logical=%d stored=%d)',
                    path / f'{stem}.bin', logical, len(stored))
    return path / f'{stem}.bin'


# 32d-1 (11-10), test only: ETAPE_TEST_REFUSE_MNTS names volumes
# (comma-separated) whose MNTS is refused as a retained volume's is
# (status 4, RECOVERY REQUIRED) with no ledger, catalog or retained-file
# change: z/OS sees exactly a retained volume and the RMM guard sees
# nothing.  Unset (the default) changes nothing.  32d-3 (MDERFAIL): an
# entry VOL:S refuses with status S instead (1 VOLUME OR DEVICE IN USE,
# 4, or 5 INELIGIBLE), VOL:S:N only its first N MNTS; malformed entries
# are ignored.
_test_refused_lock = threading.Lock()
_test_refused_made = {}


def test_refusals():
    """{volume: (status, count or None)} of ETAPE_TEST_REFUSE_MNTS."""
    out = {}
    for item in per_drive_lab.get('ETAPE_TEST_REFUSE_MNTS', '').split(','):
        parts = [p.strip() for p in item.split(':')]
        if not parts[0] or len(parts) > 3:
            continue
        try:
            status = int(parts[1]) if len(parts) > 1 else 4
            count = int(parts[2]) if len(parts) > 2 else None
        except ValueError:
            continue
        if status in (1, 4, 5) and (count is None or count > 0):
            out[parts[0]] = (status, count)
    return out


def test_refused_volumes():
    """The volumes the switch refuses as retained ones (status 4)."""
    return frozenset(v for v, (status, _) in test_refusals().items() if status == 4)


def _test_refuse_mount(volume):
    """Raise what the switch asks for this MNTS, if anything."""
    rule = test_refusals().get(volume)
    if rule is None:
        return
    status, count = rule
    with _test_refused_lock:
        made = _test_refused_made.get(volume, 0)
        if count is not None and made >= count:
            return
        _test_refused_made[volume] = made + 1
    reason = 'test refusal (ETAPE_TEST_REFUSE_MNTS)'
    if status == 1:
        raise OwnershipError(f'VOLUME IN USE: {reason}')
    if status == 5:
        raise EligibilityError(f'INELIGIBLE VOLUME: {reason}')
    raise RecoveryRequired(f'RECOVERY REQUIRED: {reason}')


# D112 C1 (#385), test only:
# ETAPE_TEST_MNTS_COUNT_PLUS1 names volumes (comma-separated) whose MNTS
# is answered as always (status 0) but with one block more in the count
# than the image has.  A read recovery's remount (the STC's TC2RRD, part A)
# then finds a count that is not the session's and fences the unit
# (ETAP312E): HA2-S5 T3's state on purpose, on one server, now that part A
# resumes a remount whose count is the one the session knows; also part A's
# negative proof.  VOL alone skews only its first MNTS in this process,
# VOL:N its first N; the image, the ledger, the catalog and every other
# answer are untouched.  Malformed entries are ignored; unset (the
# default) changes nothing.
_test_skew_lock = threading.Lock()
_test_skew_made = {}


def test_count_skews():
    """{volume: how many of its MNTS} of ETAPE_TEST_MNTS_COUNT_PLUS1."""
    out = {}
    for item in per_drive_lab.get('ETAPE_TEST_MNTS_COUNT_PLUS1', '').split(','):
        parts = [p.strip() for p in item.split(':')]
        if not parts[0] or len(parts) > 2:
            continue
        try:
            count = int(parts[1]) if len(parts) > 1 else 1
        except ValueError:
            continue
        if count > 0:
            out[parts[0]] = count
    return out


def _test_skew_count(volume, meta):
    """The MNTS answer `meta`, with one block more if the switch asks it
    for this MNTS of `volume` (its count not yet spent), else as it is.
    Returns (answer, the count it says or None)."""
    count = test_count_skews().get(volume)
    if count is None:
        return meta, None
    name, mode, flags, records, marks, position, capacity = MNTM_LAYOUT.unpack(meta)
    if records >= 0xffffffff:
        return meta, None
    with _test_skew_lock:
        made = _test_skew_made.get(volume, 0)
        if made >= count:
            return meta, None
        _test_skew_made[volume] = made + 1
    return (MNTM_LAYOUT.pack(name, mode, flags, records + 1, marks, position, capacity),
            records + 1)


# D148 (#423, design 125.8), test only: ETAPE_TEST_REFUSE_POSITION names
# units (comma-separated, the device number in hex) whose durable
# positioning is refused as one past the image is refused: status 5,
# ABSOLUTE POSITION OUTSIDE IMAGE, the session kept.  It is the
# application status a positioning gets after a divergence between the
# STC and the server, made on purpose.  DDDD alone refuses, in each mount
# of that unit, the first ABSP whose base is 64 or more (a CLOSE's BSF
# after its file, not an OPEN's); DDDD:CMD another command (AFSP, ABSP or
# ALOC), DDDD:CMD:MIN another lowest base.  Nothing else changes: no
# image, ledger or position is touched, and the next positioning of the
# same mount is served.  Malformed entries are ignored; unset (the
# default) changes nothing.
_test_position_lock = threading.Lock()
_test_position_made = set()


def test_position_refusals():
    """{device: (command, lowest base)} of ETAPE_TEST_REFUSE_POSITION."""
    out = {}
    for item in per_drive_lab.get('ETAPE_TEST_REFUSE_POSITION', '').split(','):
        parts = [p.strip() for p in item.split(':')]
        if not parts[0] or len(parts) > 3:
            continue
        try:
            device = int(parts[0], 16)
            command = (parts[1] if len(parts) > 1 else 'ABSP').upper().encode('ascii')
            lowest = int(parts[2]) if len(parts) > 2 else 64
        except (ValueError, UnicodeEncodeError):
            continue
        if 0 < device <= 0xffff and command in (b'AFSP', b'ABSP', b'ALOC') and lowest >= 0:
            out[device] = (command, lowest)
    return out


def _test_refuse_position(session, frame, command, base):
    """True, with its WARNING, when the switch refuses this positioning
    (the first of its command, at or past the lowest base, in this mount
    of this session's unit)."""
    rule = test_position_refusals().get(frame.device)
    if rule is None or rule[0] != command or base < rule[1]:
        return False
    key = (session, frame.device, frame.mount, command)
    with _test_position_lock:
        if key in _test_position_made:
            return False
        _test_position_made.add(key)
    logging.warning('ETP2 %s device=%04X mount=%d base=%d refused as outside the image '
                    '(ETAPE_TEST_REFUSE_POSITION, lab only)', command.decode('ascii'),
                    frame.device, frame.mount, base)
    return True


# D189 (#480, design 139), test only: ETAPE_TEST_REFUSE_READ names volumes
# (comma-separated) one of whose reads is answered with status 5, the
# session kept: what a read gets when the server cannot give the block.
# VOL alone refuses, in each mount, the first RABS whose base is 64 or
# more (a read of the data, not of the labels); VOL:MIN another lowest
# base.  Nothing else changes; the next read of the mount is served.
# Malformed entries are ignored; unset (the default) changes nothing.
_test_read_lock = threading.Lock()
_test_read_made = set()


def test_read_refusals():
    """{volume: lowest base} of ETAPE_TEST_REFUSE_READ."""
    out = {}
    for item in per_drive_lab.get('ETAPE_TEST_REFUSE_READ', '').split(','):
        parts = [p.strip() for p in item.split(':')]
        if not parts[0] or len(parts) > 2:
            continue
        try:
            lowest = int(parts[1]) if len(parts) > 1 else 64
        except ValueError:
            continue
        if lowest >= 0:
            out[parts[0]] = lowest
    return out


def _test_refuse_read(session, frame, volume, base):
    """True, with its WARNING, when the switch refuses this read."""
    lowest = test_read_refusals().get(volume)
    if lowest is None or base < lowest:
        return False
    key = (session, frame.device, frame.mount)
    with _test_read_lock:
        if key in _test_read_made:
            return False
        _test_read_made.add(key)
    logging.warning('ETP2 RABS device=%04X mount=%d volume=%s base=%d refused '
                    '(ETAPE_TEST_REFUSE_READ, lab only)', frame.device, frame.mount, volume, base)
    return True


def _job_names(raw):
    """{'job', 'jobid', 'user'} of a MNTS (EBCDIC, 8 bytes each); a field of
    zeros or blanks is left out."""
    out = {}
    for name, value in zip(('job', 'jobid', 'user'), (raw[0:8], raw[8:16], raw[16:24])):
        text = value.rstrip(b'\x00\x40').decode('cp500')
        text = ''.join(c if c.isprintable() and c != ' ' else '?' for c in text)
        if text:
            out[name] = text
    return out


def _mount_job(raw):
    """' job=... jobid=... user=...' of a MNTS, for its log lines."""
    return ''.join(f' {name}={text}' for name, text in _job_names(raw).items())


def _label_text(label):
    """D154: a mount's label type for a log line: the letter z/OS wrote in
    position 8 of its mount message (S, N, A, X or ?), or BLANK."""
    return 'BLANK' if label == ' ' else label


class DriveService:
    def __init__(self, store, session_handoff_timeout=0):
        self.store = store
        self.router = None          # design 53a: the LibraryRouter behind the HELO
        self.refused = None         # D272: its listener's RefusalLimiter, of the HELOs
        self.session_handoff_timeout = session_handoff_timeout
        # Design 103 (phase 1, HA103 4.3): the STCK of this session's HELO
        # (bytes 0-7 of a system's identity), and how long this HELO may
        # wait for a session of its unit that it superseded to retire.
        self.helo_stamp = None
        self.supersede_wait = 0
        # Design 114: what its TLS connection has proved (per_drive_tls.Secured);
        # None: it is in clear.  The listener sets it before the HELO.
        self.secured = None
        self.token = None
        self.device = None
        self.next_request = 1
        self.owner = None
        self.volume = None
        self.mode = None
        self.closed = False
        self.retirement_error = None
        self.close_after_response = False
        self.zwrite = False         # P16b: the HELO accepted CAP_ZWRITE
        self.zread = False          # and CAP_ZREAD
        self.scratch = False        # design 32: and CAP_SCRATCH
        self.rmm = False            # 32e: and CAP_RMM
        self.audit = False          # M1 (design 42): and CAP_AUDIT
        self.standalone = False     # design 69: and CAP_STANDALONE
        self.bigblk = False         # design 78: and CAP_BIGBLK
        self.eotwarn = False        # design 95c: and CAP_EOTWARN
        self.cartridge_end_said = 0     # 95c: the end the log said, this mount
        self.mount_job = ''         # 42.8: its MNTS's job fields for the MNTS line
        self.mount_label = None     # D154: the label type its MNTS says, or None
        self.mount_vol1 = False     # 132.15: its library checks the VOL1 it mounts
        self.verify = False         # design 132.16: and CAP_VERIFY
        self.pipe = 0               # P22 B (design 36.5): CAP_PIPE's depth (0 off)
        self.unclaimed = None       # D43: a stand-alone scratch mounted, not yet written
        self.unclaimed_scratch = False  # review 27-10: mounted as a scratch (MNTS X'80')
        self.unstamped = None       # D98: a specific write-enabled mount, not yet written
        # Design 91a: the z/OS system the HELO named (CAP_SYSTEM; None in a
        # server that names no systems) and the peer's address (the
        # listener's, for the API).
        self.system = None
        self.peer = None
        # The remount loop guard (per_drive_remount): what z/OS did with
        # this mount, said to the guard at its UMNT.
        self.mount_reads = 0        # its read windows (RABS) so far
        self.mount_used = False     # written, positioned or read past the first ones
        self.use = None             # design 190: this mount, for who asks (per_drive_uses.Use)

    @property
    def unit(self):
        """Design 91a: this session's unit key, its device or (system,
        device) (per_drive_ownership.unit_key)."""
        return unit_key(self.system, self.device)

    def close(self):
        if not self.closed:
            self.closed = True
            if self.audit:
                # The remount loop guard: one session less by which the
                # audit records of this system can come.
                self._remount_note('audit_session', self.system, self.token, False)
            self._release_unclaimed(rejected=False)     # a lost session, not z/OS
            if self.token is not None:
                try:
                    self._use_ends('lost')
                    self.store.disconnect(self.token)
                except Exception as exc:
                    # Fence requests before retiring; retain failure even if a
                    # protocol rejection called close before transport cleanup.
                    self.retirement_error = type(exc).__name__
                    raise

    def begin_retirement(self):
        if self.token is not None and not self.closed:
            self.store.begin_session_retirement(self.token)

    def handle(self, frame):
        try:
            return self._handle(frame)
        except ProtocolError as exc:
            self._log_mount_abort(frame, exc)
            self.close()
            raise
        except Exception as exc:
            self._log_mount_abort(frame, exc)
            raise

    def _handle(self, frame):
        frame.validate()
        if self.closed or frame.response or frame.request != self.next_request:
            raise ProtocolError('Invalid request order or direction')
        if self.token is None:
            if frame.command != b'HELO':
                raise ProtocolError('Handshake required')
        elif frame.command == b'HELO' or frame.session != self.token or frame.device != self.device:
            raise ProtocolError('Session identity mismatch')
        self.next_request += 1
        if fence.tripped() is not None:
            # HA2 (HA2_S1 review F1): a tripped server answers nothing.  A
            # Fenced may have left a volume RECOVERY REQUIRED in memory; the
            # STC's retry 2 s later would get status 4 (SCRV R=4), the RMM
            # HOLD of a healthy volume: the session drops instead.
            raise fence.Fenced(f'{fence.MESSAGE} ({fence.tripped()})')
        try:
            payload = self._dispatch(frame)
            self._log_mount_result(frame, 0)
            return replace(frame, response=True, payload=payload)
        except (fence.Fenced, HandOver, NotNow):
            # D208: a folder that does not answer now is no refusal either: the
            # STC, which loses the session, opens it again and asks again.
            # HA2 (design 103 phase 2, HA2_DESIGN 2.2): no write permit is
            # never answered to z/OS (a status 4 would put a volume on HOLD
            # in RMM): the worker's exception drops the session.  S5 (5): a
            # MNTS at the admission of a server that hands its epoch over
            # neither (z/OS retries the mount on a new session).
            raise
        except FileNotFoundError as exc:
            status, payload = 2, b'NOT FOUND'
            failure = exc
            # Catalog may hold a failed reservation: close admission.
            self.close_after_response = True
        except (RecoveryRequired, OSError) as exc:
            failure = exc
            if (frame.command == b'MNTS' and isinstance(exc, OSError)
                    and getattr(exc, 'volume_untouched', False)):
                # The user, 18-11: a mount whose image or ledger could not be
                # read a moment (a file held, EMFILE) left the volume as it
                # was (D131): a temporary refusal, as a library whose robot
                # stumbles; the STC frees the unit, a scratch mount takes
                # another candidate and skips this one ten minutes, and RMM
                # is not touched (32d-4).  Status 4 would make the STC learn
                # a good volume as retained and hold it in RMM (32d-2).
                status, payload = 1, b'VOLUME TEMPORARILY UNAVAILABLE'
            else:
                status, payload = 4, b'RECOVERY REQUIRED'
                self.close_after_response = True
        except EligibilityError as exc:
            status, payload = 5, b'INELIGIBLE DEVICE OR VOLUME'
            failure = exc
        except StoreUnavailable:
            raise
        except OwnershipError as exc:
            failure = exc
            if 'IN USE BY SYSTEM' in str(exc):
                # Design 91b-2: who holds it, for the operator's ETAP593E.
                status, payload = 1, str(exc).encode('ascii')
            elif 'IN USE' in str(exc):
                status, payload = 1, b'VOLUME OR DEVICE IN USE'
            elif 'RECOVERY' in str(exc):
                status, payload = 4, b'RECOVERY REQUIRED'
                self.close_after_response = True
            else:
                status, payload = 5, b'INVALID OWNER OR MOUNT'
        except ReadOnlyRequest as exc:
            status, payload = 3, b'READ ONLY'
            failure = exc
        except UnsupportedRequest as exc:
            status, payload = 6, b'UNSUPPORTED'
            failure = exc
        except InTheCloud as exc:
            status, payload = exc.status, str(exc).encode('ascii')
            failure = exc
        except RequestError as exc:
            status, payload = 5, str(exc).encode('ascii')[:256]
            failure = exc
        except WriteRefused as exc:
            # D279 (design 180): its volume is good and stays free.  The unit
            # ends its job, as with any refused write; the session, for what
            # may be already on its way.
            status, payload = 5, str(exc).encode('ascii')
            failure = exc
            self.close_after_response = True
        except ProtocolError:
            raise                           # the protocol's own: closes, as before
        except ValueError as exc:
            # D34 (issue #186): the volume's own failure (a damaged compressed
            # block, aws_index.LoadRefused, a write position refused under
            # the volume's lock), already retained by _operate: an answer,
            # never a silent close, and the session ends with it.
            status, payload = 4, b'RECOVERY REQUIRED'
            failure = exc
            self.close_after_response = True
        fenced = fence.fenced_in(failure)
        if fenced is None and fence.tripped() is not None:
            fenced = fence.Fenced(f'{fence.MESSAGE} ({fence.tripped()})')   # F1
        if fenced is not None:
            # HA2 2.2: nor a refusal a handler made of it (AUDT, SCRV).
            raise fenced
        if frame.command == b'HELO':
            self.close_after_response = True
        if self.pipe and frame.command == b'WBAS':
            # P22 B (design 36.5): a WBAS may already wait behind this one;
            # it must never run after a failure (each batch truncates the
            # tape behind it): the session ends with this answer.
            self.close_after_response = True
        self._mount_refused(frame, status, payload, failure)
        self._log_mount_result(frame, status, failure)
        self._log_failure(frame, status, failure)
        return replace(frame, response=True, status=status, payload=payload)

    @staticmethod
    def _log_big_capacity(frame, volume, meta):
        """Design 95: a capacity that went in KiB (above 4 GiB - 1) is
        said in a line of its own; the ETP2 MNTS line keeps its fields and
        its end (91a, 42.8)."""
        try:
            flags, capacity = meta[7], int.from_bytes(meta[20:24], 'big')
        except (IndexError, TypeError):
            return
        if flags & CAPACITY_KIB:
            logging.info('ETP2 MNTS capacity device=%04X mount=%d volume=%s bytes=%d kib=%d',
                         frame.device, frame.mount, volume, capacity << 10, capacity)

    def _log_mount_result(self, frame, status, failure=None):
        if frame.command != b'MNTS' or getattr(failure, 'quiet', False):
            return
        try:
            length = len(frame.payload)
            # The 8 or 32 bytes of an earlier STC, refused (INVALID MNTS):
            # its line names the volume when readable, the length and why.
            earlier = (length in MNTS_EARLIER_LENGTHS and isinstance(failure, RequestError)
                       and str(failure) == 'INVALID MNTS')
            candidate = frame.payload[:6]
            volume = (candidate.decode('ascii') if (length in MNTS_LENGTHS or earlier) and
                      all(char in b'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
                          for char in candidate) else 'INVALID')
            mode = (chr(frame.payload[6]) if volume != 'INVALID' and
                    frame.payload[6] in b'RW' else 'INVALID')
            cause = 'OK' if failure is None else type(failure).__name__
            if isinstance(failure, (RecoveryRequired, OwnershipError, InTheCloud)):
                detail = ''.join(char if char.isprintable() else '?'
                                 for char in str(failure))[:120]
                cause += ':' + detail
            elif isinstance(failure, OSError) and failure.errno is not None:
                cause += ':' + str(failure.errno)
            elif earlier:
                cause += (f':INVALID MNTS length={length}: driver/server level mismatch, '
                          "the STC is not at this server's level")
            text = 'ETP2 MNTS device=%04X mount=%d volume=%s mode=%s status=%d close=%s cause=%s'
            args = [frame.device, frame.mount, volume, mode, status,
                    'Y' if self.close_after_response else 'N', cause]
            if len(frame.payload) == 33 and self.mount_job:
                text += '%s'                    # 42.8: the job of the MNTS
                args.append(self.mount_job)
            if len(frame.payload) == 33 and self.mount_label is not None:
                text += ' label=%s'             # D154: what z/OS asked for
                args.append(_label_text(self.mount_label))
            if self.system is not None:
                text += ' system=%s'            # design 91a: last, the old fields keep
                args.append(self.system)
            # A recall on its way is no refusal: z/OS asks every few seconds.
            logging.log(logging.INFO if status in (0, STATUS_RECALLING) else logging.WARNING,
                        text, *args)
            # M1: the mount log with the job (ETP2 MOUNT, per_drive_audit).
            # D58 (#273): the one log of every library (the primary's, where
            # the AUDT records arrive), not this library's journal: a unit
            # outside the primary library never had its ETP2 MOUNT line.
            mounts = getattr(self.store, 'mount_log', None)
            if mounts is None:
                audit = getattr(self.store, 'audit', None)
                mounts = audit.mounts if audit is not None else None
            if not status and mounts is not None and mode != 'INVALID':
                if self.system is None:
                    mounts.mounted(frame.device, frame.mount, volume, mode)
                else:
                    mounts.mounted(frame.device, frame.mount, volume, mode, system=self.system)
        except Exception:
            # Diagnostic output must never turn a completed mount into an
            # error response or alter the ownership of its session.
            pass

    def _log_unload(self, frame, zos):
        """Design 132.16: what the STC says z/OS did with the mount it
        unloads (the byte of its UMNT): one line, the job and label type
        of its MNTS after it; read=? verify=? when its UMNT says nothing
        (it could not tell).  No line for a session without CAP_VERIFY."""
        if not self.verify:
            return
        try:
            text = 'ETP2 UMNT device=%04X mount=%d volume=%s read=%s verify=%s'
            args = [frame.device, frame.mount, self.volume,
                    '?' if zos is None else 'Y' if zos.read else 'N',
                    '?' if zos is None else 'Y' if zos.verified else 'N']
            if self.mount_job:
                text += '%s'
                args.append(self.mount_job)
            if self.mount_label is not None:
                text += ' label=%s'
                args.append(_label_text(self.mount_label))
            if self.system is not None:
                text += ' system=%s'
                args.append(self.system)
            logging.info(text, *args)
        except Exception:
            # Diagnostic output never changes the answer of an unload.
            pass

    # The write path and every result that ends the session (FSYN, UMNT and
    # WBAS; NOT FOUND, RECOVERY REQUIRED): their cause was not in the log
    # (PH4BIG9: an FSYN answered RECOVERY REQUIRED with nothing more).
    LOGGED_FAILURES = (b'FSYN', b'UMNT', b'WBAS')

    # B5 (01-11): the orders of a mounted volume the STC sends (ETAPETCP
    # E_CMDOK).  The sequential ones it no longer sends (READ, RBWD, RW32,
    # WRIT, WRTM, WBAT, RWND, FSPF, BSPF, FSPR, BSPR, TPOS, GLBL, LBLK and
    # RBID) are retired: like any other unknown command, status 6
    # UNSUPPORTED with nothing done and the session goes on.
    MOUNTED_COMMANDS = frozenset((b'UMNT', b'FSYN', b'RABS', b'WBAS', b'AFSP', b'ABSP', b'ALOC'))

    # The remount loop guard: a mount starts with one or two read windows,
    # whatever z/OS does next (the STC's label read at load point and its
    # first read-ahead): two in each mount of the loop of 23-11, one or two
    # after 12,039 of the 15,227 MNTS in the relay's frames of 1-23 Nov.  A
    # third window is z/OS reading the tape.
    LOAD_POINT_READS = 2

    def _log_failure(self, frame, status, failure):
        if frame.command == b'MNTS' or not status:
            return
        if frame.command not in self.LOGGED_FAILURES and not self.close_after_response:
            return
        try:
            cause = self._cause(failure)
            text = ('ETP2 %s failed device=%04X mount=%d request=%d status=%d '
                    'close=%s cause=%s')
            args = [frame.command.decode('ascii', 'replace'), frame.device,
                    frame.mount, frame.request, status,
                    'Y' if self.close_after_response else 'N', cause]
            system, router = self.system, self.router or self.store
            if system is None and frame.command == b'HELO':
                # Design 91a: the system a refused HELO named (none: '-').
                systems = getattr(router, 'systems', None)
                if isinstance(systems, dict) and systems:
                    system = helo_system(frame) or '-'
            if system is not None:
                text += ' system=%s'
                args.append(system)
                if frame.command == b'HELO':
                    # Design 91.18: where it came from (the address list)
                    text += ' peer=%s'
                    args.append(_peer(self.peer))
                    if self.secured is not None:
                        text += ' %s'
                        args.append(self.secured.describe())
            shown = failure if status == 4 else None
            if frame.command == b'HELO' and self.refused is not None:
                who = self.peer[0] if isinstance(self.peer, tuple) and self.peer else '-'
                self.refused.refused(dict(
                    client=f'address={who} system={system or "-"} cause={cause}', status=status,
                    line=(text, args, shown)))
                return
            logging.warning(text, *args, exc_info=shown)
        except Exception:
            # Diagnostics never change the response or the session.
            pass

    @staticmethod
    def _cause(failure):
        if failure is None:
            return 'none'
        parts = [type(failure).__name__]
        text = ''.join(c if c.isprintable() else '?' for c in str(failure))[:160]
        if text:
            parts.append(text)
        if isinstance(failure, OSError):
            for name in ('errno', 'winerror', 'filename'):
                value = getattr(failure, name, None)
                if value is not None:
                    parts.append(f'{name}={value}')
        inner = failure.__cause__ or failure.__context__
        if inner is not None and inner is not failure:
            parts.append('from ' + type(inner).__name__ + ':' +
                         ''.join(c if c.isprintable() else '?' for c in str(inner))[:120])
        return ':'.join(parts)

    @staticmethod
    def _log_mount_abort(frame, exc):
        if frame.command != b'MNTS' or isinstance(exc, LibraryOpened):
            return
        try:
            logging.error('ETP2 MNTS abort device=%04X mount=%d volume_hex=%s error=%s',
                          frame.device, frame.mount,
                          frame.payload[:6].hex().upper(), type(exc).__name__)
        except Exception:
            pass

    def _dispatch(self, frame):
        command, payload = frame.command, frame.payload
        if command == b'HELO':
            arrived = time.time()       # design 181.5: before any wait for the unit
            # The STC and the server are of one level: a HELO carries its
            # capability word (Frame.validate: 4 bytes or none); one
            # without it is refused here, before a session exists.
            if len(payload) != 4:
                raise RequestError('CAPABILITY WORD REQUIRED')
            # Design 91a: a server that names systems serves only a HELO
            # that names one of them (CAP_SYSTEM and the identity's bytes
            # 8-15): any other is refused here, before a session exists.
            requested = int.from_bytes(payload, 'big')
            systems = getattr(self.store, 'systems', None)      # a LibraryRouter's
            if not isinstance(systems, dict):
                systems = {}
            system = self._identified(frame, requested, systems) if systems else None
            # Design 53a: behind a LibraryRouter the unit's library (the
            # control view for 0600) is this session's store from here on.
            # Design 69: CAP_STANDALONE when the server (every library, read
            # before the routing) serves a stand-alone one; design 91a: a
            # library of the HELO's system.
            if system is not None:
                serves_standalone = bool(self.store.serves_standalone_for(system))
            else:
                serves_standalone = bool(getattr(self.store, 'serves_standalone', False))
            route = getattr(self.store, 'route', None)
            if route is not None:
                self.router = self.store    # design 69: SCRA for another unit
                self.store = route(frame.device) if system is None else route(frame.device, system)
            wait = max(self.session_handoff_timeout, self.supersede_wait)
            if system is None:
                self.token = self.store.open_session(frame.device, wait)
            else:
                self.token = self.store.open_session(frame.device, wait, system=system)
            self.helo_stamp = bytes(frame.session[:8])
            # Design 91a: the system before the device, so that nothing that
            # reads the device (a fence, a lookup) ever sees it without its
            # system (_service_key reads the device first).
            self.system = system
            self.device = frame.device
            if system is not None:
                self.router.note_helo(system, frame.device, self.peer)
                if self.secured is None:
                    logging.info('ETP2 HELO device=%04X system=%s peer=%s', frame.device, system,
                                 _peer(self.peer))
                else:
                    logging.info('ETP2 HELO device=%04X system=%s peer=%s %s', frame.device,
                                 system, _peer(self.peer), self.secured.describe())
                    self.router.etp2_tls.accepted(system, self.secured, self.peer,
                                                  f'{frame.device:04X}')
            clocks = getattr(self.router, 'clocks', None)
            if clocks is not None:
                clocks.hello(system, self.helo_stamp, arrived)
            # P16b (design 29.4.2): requested capabilities -> accepted subset.
            accepted = requested & CAPABILITIES
            if system is None:
                accepted &= ~CAP_SYSTEM     # design 91a: no systems, no offer
            if frame.device == CONTROL_DEVICE:
                accepted &= CONTROL_CAPABILITIES    # design 44: library orders only
            if getattr(self.store, 'scratch', None) is None:
                accepted &= ~CAP_SCRATCH    # design 32: no scratch state, no offer
            if getattr(self.store, 'rmm', None) is None:
                accepted &= ~CAP_RMM        # 32e: no RMM flow, no offer
            if getattr(self.store, 'audit', None) is None:
                accepted &= ~CAP_AUDIT      # M1: no journal, no offer
            if not serves_standalone:
                accepted &= ~CAP_STANDALONE     # design 69: no stand-alone library
            if getattr(self.store, 'max_block', SMALL_BLOCK) <= SMALL_BLOCK:
                accepted &= ~CAP_BIGBLK     # design 78: the library takes no big block
            if not getattr(self.store, 'counts_cartridge', False):
                accepted &= ~CAP_EOTWARN    # design 95c: device bytes only
            # Design 103: the store identity.  The server always has one
            # (per_drive_server, from per_drive_storeid); a store without
            # it (a test's bare store) offers none, the 20 bytes, rather
            # than fail the HELO after its session was opened.
            store_id = getattr(self.store, 'store_id', None)
            if store_id is None:
                accepted &= ~CAP_STOREID
            if not accepted & CAP_MNTJOB:
                accepted &= ~CAP_MNTLBL     # D154: the byte follows the job fields
            # P22 B (design 36.5): one depth, the largest asked that the
            # configuration allows; none, no CAP_PIPE.
            allowed = getattr(self.store, 'write_pipeline', 0)
            depth = max((d for d in range(2, allowed + 1)
                         if accepted & CAP_PIPE and accepted & pipe_depth_bit(d)), default=0)
            accepted &= ~(CAP_PIPE | PIPE_DEPTHS)
            if depth:
                accepted |= CAP_PIPE | pipe_depth_bit(depth)
            self.zwrite = bool(accepted & CAP_ZWRITE)
            self.zread = bool(accepted & CAP_ZREAD)
            self.scratch = bool(accepted & CAP_SCRATCH)
            self.rmm = bool(accepted & CAP_RMM)
            self.audit = bool(accepted & CAP_AUDIT)
            self.verify = bool(accepted & CAP_VERIFY)
            self.standalone = bool(accepted & CAP_STANDALONE)
            self.bigblk = bool(accepted & CAP_BIGBLK)
            self.eotwarn = bool(accepted & CAP_EOTWARN)
            self.pipe = depth
            if self.audit:
                # The remount loop guard refuses only while the audit
                # records of this system can come (REV16, H2).
                self._remount_note('audit_session', self.system, self.token, True)
            self._say_level(frame)
            # Design 103: the store identity after the capabilities, granted.
            return (self.token + accepted.to_bytes(4, 'big')
                    + (store_id if accepted & CAP_STOREID else b''))
        if command == b'SCRA':
            return self._scra(payload)
        if command == b'SCRV':
            return self._scrv(payload)
        if command in RMM_COMMANDS:
            return self._rmm(command, payload)
        if command in AUDIT_COMMANDS:
            return self._audit(payload)
        if command == b'MNTS':
            # The two forms the STC sends (the STC and the server are of
            # one level): 33 bytes, every mount of TC2MNT (VOLSER, mode,
            # the flags, the job fields and the label type), and 7 bytes,
            # VOLSER and mode, the remount of TC2RRD that resumes a read
            # after its session was lost (ETAPETCP, ETAP311I).  The 8 and
            # 32 bytes of earlier STCs are refused.
            # Design 32: the flags, X'80' = the volume came from the
            # scratch selector (only to write; it needs CAP_SCRATCH).
            # 42.8: the job fields after the flags.
            # D154 (design 132): the label type of z/OS's mount message
            # last (per_drive_protocol mount_label: any byte is taken, one
            # it does not know as none; the label is information, a mount
            # never fails for it).
            flags = payload[7] if len(payload) == 33 else 0
            if (len(payload) not in MNTS_LENGTHS
                    or any(c not in b'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789' for c in payload[:6])
                    or payload[6:7] not in (b'R', b'W') or flags & ~MNTS_SCRATCH
                    or (flags and not self.scratch)
                    or (flags and payload[6:7] != b'W')):
                raise RequestError('INVALID MNTS')
            self.mount_job = _mount_job(payload[8:32]) if len(payload) == 33 else ''
            self.mount_label = mount_label(payload)
            self.mount_vol1 = self._library_vol1()
            volume, mode = payload[:6].decode('ascii'), chr(payload[6])
            # Design 103 S5 (HA2_DESIGN 5): the MNTS admission of a server
            # that drains; closed, the MNTS waits here, in its worker.
            admission = getattr(self.router, 'admission', None)
            with (admission.entered() if admission is not None else contextlib.nullcontext()):
                return self._mnts(frame, flags, volume, mode)
        if self.owner is None or frame.mount != self.owner.mount:
            raise RequestError('STALE MOUNT')
        if command not in self.MOUNTED_COMMANDS:
            # Unsupported is an application result; no tape call occurs.
            return self._unsupported()
        # Design 132.16: the UMNT of a session with CAP_VERIFY carries one
        # byte, what z/OS did with the mount (per_drive_protocol
        # unmount_signal), or none when the STC could not tell; any other
        # payload of a UMNT or an FSYN is refused.
        if command in (b'UMNT', b'FSYN') and payload and not (
                command == b'UMNT' and self.verify and len(payload) == 1):
            raise RequestError('UNEXPECTED PAYLOAD')
        if command == b'WBAS' and self.mode != 'W':
            raise ReadOnlyRequest()
        args = self.owner, self.volume
        if command == b'UMNT':
            zos = unmount_signal(payload)
            size = self.store.unmount(*args)
            self._use_ends('unloaded', size)
            if self.verify:
                self._remount_note('unmounted', self.unit, self.volume, self.mount_used, zos)
            self._log_unload(frame, zos)
            self.owner = self.volume = self.mode = None
            self.unstamped = None
            self._release_unclaimed(rejected=True)
        elif command == b'FSYN':
            self.store.fsync(*args)
        elif command == b'WBAS':
            self.mount_used = True
            if not 8 <= len(payload) <= 524288:
                raise RequestError('INVALID ABSOLUTE BATCH')
            base, count = struct.unpack_from('!II', payload)
            if not 1 <= count <= 2048 or base + count > 0xffffffff:
                raise RequestError('INVALID ABSOLUTE BATCH')
            blocks = self._batch(payload[4:], self.zwrite, self._block_limit(),
                                 self._library_limit())
            if not self.store.write_absolute(*args, base, blocks):
                raise RequestError('INVALID ABSOLUTE WRITE POSITION')
            if self.unclaimed is not None:
                # D43: the first write of a stand-alone scratch makes it
                # PRIVATE.  D100 (#362): once that write is accepted; a
                # refused one leaves it unwritten (still SCRATCH unloaded).
                volume, self.unclaimed = self.unclaimed, None
                self.unclaimed_scratch = False
                self.store.standalone.written(self.unit)
                try:
                    self.store.scratch.claimed(volume)
                except OSError as exc:
                    logging.error('ETAPE scratch state of %s not saved at its first write: %s',
                                  volume, exc)
            if self.unstamped is not None:
                volume, self.unstamped = self.unstamped, None
                self._stamp(volume)
            if self.eotwarn:
                # Design 95c: the cartridge's end after this batch.
                end = self.store.cartridge_end(*args)
                if end and end != self.cartridge_end_said:
                    logging.info('ETP2 WBAS device=%04X mount=%d volume=%s cartridge %s end',
                                 frame.device, frame.mount, self.volume,
                                 'physical' if end & WBAS_PHYSICAL_END else 'logical')
                self.cartridge_end_said = end
                return struct.pack('!IIII', base, count, base+count, end)
            return struct.pack('!III', base, count, base+count)
        elif command == b'RABS':
            from per_drive_window import validate_request
            self.mount_reads += 1
            if self.mount_reads > self.LOAD_POINT_READS:
                self.mount_used = True
            if len(payload) != 12:
                raise RequestError('INVALID ABSOLUTE WINDOW')
            base, count, limit = struct.unpack('!III', payload)
            try:
                validate_request(base, count, limit)
            except ValueError as exc:
                raise RequestError('INVALID ABSOLUTE WINDOW') from exc
            if _test_refuse_read(self.token, frame, self.volume, base):
                raise RequestError('READ REFUSED BY THE LAB')             # D189 lab switch
            try:
                return self.store.absolute_window(*args, base, count, limit, self.zread,
                                                  max_block=self._block_limit())
            except BlockTooLarge as exc:
                raise self._refused_block(frame, exc) from exc
        else:                               # AFSP, ABSP, ALOC
            from per_drive_position import validate_request
            self.mount_used = True
            if len(payload) != 4:
                raise RequestError('INVALID ABSOLUTE POSITION')
            base = int.from_bytes(payload,'big')
            try:
                validate_request(command,base)
            except ValueError as exc:
                raise RequestError('INVALID ABSOLUTE POSITION') from exc
            if _test_refuse_position(self.token, frame, command, base):
                raise RequestError('ABSOLUTE POSITION OUTSIDE IMAGE')     # D148 lab switch
            result = self.store.absolute_position(*args, command, base)
            if result is None:
                raise RequestError('ABSOLUTE POSITION OUTSIDE IMAGE')
            return result
        return b''

    def _mnts(self, frame, flags, volume, mode):
        """A valid MNTS, past the admission (design 103 S5)."""
        if self.system is not None:
            self._require_own_volume(frame, volume)     # design 91a
        _test_refuse_mount(volume)
        if isinstance(self.store, AwaitedLibrary):
            raise self._library_missing(frame, flags, volume)
        if flags & MNTS_SCRATCH and self.router is not None:
            full = self.router.no_scratch(self.store)
            if full is not None:
                self.store.policy.require_volume(volume)    # 5: it will never be served
                raise DiskTooFull(1, full)
        # Design 146.9: before anything counts this as a mount; the store
        # looks again, under the volume's ownership.
        require_image = getattr(self.store, 'require_image', None)
        if require_image is not None:
            try:
                require_image(volume)
            except RecallNeeded as exc:
                raise self._recall(frame, flags, volume, exc) from exc
        being_read = getattr(self.store, 'being_read', None)
        if being_read is not None and len(frame.payload) == 33 and being_read(volume):
            # As in _recall: a scratch mount takes another candidate, and the
            # remount of a read recovery (7 bytes) waits in the mount itself.
            raise BeingRead(1 if flags & MNTS_SCRATCH else STATUS_RECALLING,
                            f'{volume} IS BEING READ WHOLE: ITS FOLDER HAD FAILED')
        self._refuse_remount_loop(frame, volume)
        catalog = getattr(self.store, 'standalone', None)
        admit = {}
        if flags & MNTS_SCRATCH and catalog is None and hasattr(
                getattr(self.store, 'scratch', None), 'came_back'):
            self._still_scratch(volume)
            # And again when it is this mount's turn: it may wait for the very
            # order that brings the image back.
            admit = {'admit': partial(self._still_scratch, volume)}
        try:
            if catalog is not None:
                # Design 69: a scratch mount takes a SCRATCH volume
                # reserved for this unit or for none (status 1 another
                # unit's, 5 not scratch); a specific one is the store's,
                # as for any library.  Design 91a: the unit is (system,
                # device) in a shared library.
                catalog.admit(volume, self.unit, bool(flags & MNTS_SCRATCH))
            owner = self.store.mount(self.token, frame.mount, volume, mode, **admit)
        except RecallNeeded as exc:
            raise self._recall(frame, flags, volume, exc) from exc
        except OwnershipError as exc:
            if self.system is not None and 'IN USE' in str(exc):
                holder = self._note_in_use_elsewhere(frame, volume)
                if holder is not None:
                    # Design 91b-2: the answer names the system and the
                    # unit that have it (status 1, at once, as before).
                    raise OwnershipError(f'IN USE BY SYSTEM {holder[0]} '
                                         f'UNIT {holder[1]:04X}') from exc
            raise
        self.owner, self.volume, self.mode = owner, volume, mode
        if self.mount_job:
            self.store.catalog.note_job(self.token, dict(
                item.split('=', 1) for item in self.mount_job.split()))     # design 187
        self._use_begins(frame, volume, mode)
        self.mount_reads, self.mount_used = 0, False
        if self.verify:
            self._remount_note('mounted', self.unit, volume, self.mount_job, self.mount_label)
        if catalog is not None:
            # D43 (27-10, SASCR JOB00317): RMM rejected 99 scratches at
            # OPEN (EDG4027I) with nothing written, and each one had
            # become PRIVATE here.  A stand-alone catalog is the only
            # authority: a volume is PRIVATE from its first write.
            self.unclaimed = volume if self._claimable(volume, mode, flags) else None
            self.unclaimed_scratch = (self.unclaimed is not None
                                      and bool(flags & MNTS_SCRATCH))
        else:
            self._claim(volume, mode, flags)
        # D98 (#360): a specific write-enabled mount is stamped at its first
        # accepted WBAS (_stamp); a scratch one already is, or is claimed then.
        self.unstamped = (volume if mode == 'W' and not flags and self.unclaimed is None
                          else None)
        self.cartridge_end_said = 0
        meta = self.store.mount_metadata(owner, volume)
        meta, skewed = _test_skew_count(volume, meta)
        if skewed is not None:
            logging.warning('ETP2 MNTS device=%04X mount=%d volume=%s: test count %d, one '
                            'block more than the image (ETAPE_TEST_MNTS_COUNT_PLUS1)',
                            frame.device, frame.mount, volume, skewed)
        self._log_big_capacity(frame, volume, meta)
        return meta

    def _still_scratch(self, volume):
        """Design 188: RMM's scratch volume is not one for the server."""
        if self.store.scratch.came_back(volume):
            raise CameBack(1, f'{volume} IS NOT SCRATCH: ITS IMAGE CAME BACK FROM QUARANTINE '
                              '(CORRECT ITS STATUS IN RMM)')

    # -- the uses of the units (design 190) ------------------------------------
    def _tell_uses(self, tell):
        """tell(uses, the unit, its library) to the server's Uses; what fails
        here changes no answer to z/OS."""
        uses = getattr(self.router, 'uses', None)
        if uses is None:
            return None
        try:
            library = next((config.name for config, store in self.router.libraries
                            if store is self.store), None)
            return tell(uses, (self.system, f'{self.device:04X}'), library)
        except Exception:
            logging.exception('ETAPE: the use of a unit was not noted')
            return None

    def _use_begins(self, frame, volume, mode):
        whole = len(frame.payload) == 33        # 7: the remount of a read recovery
        self.use = self._tell_uses(lambda uses, unit, library: uses.mounted(
            unit, library, volume, mode, _job_names(frame.payload[8:32]) if whole else None,
            self.store.image_size(volume), again=not whole))

    def _use_ends(self, how, size=None):
        use, self.use = self.use, None
        if use is not None:
            self._tell_uses(lambda uses, unit, library: uses.ended(
                use, how, self.store.image_size(use.volume) if size is None else size))

    def _mount_refused(self, frame, status, answer, failure):
        volume = frame.payload[:6]
        if frame.command == b'MNTS' and len(frame.payload) in MNTS_LENGTHS and volume.isalnum():
            why = (per_drive_uses.WAITS.get(type(failure).__name__) if status == STATUS_RECALLING
                   else None)
            self._tell_uses(lambda uses, unit, library: uses.refused(
                unit, library, volume.decode('ascii'), status, answer.decode('ascii', 'replace'),
                _job_names(frame.payload[8:32]), why))

    def _recall(self, frame, flags, volume, exc):
        """Design 146.9: the answer to the mount of a volume that is only in
        the cloud.  A scratch mount changes nothing and brings nothing: z/OS
        takes another candidate and leaves this one for a while (status 1).
        Nor does the remount of a read recovery (7 bytes), whose program
        waits: status 1, never 7.  Any other asks the tier for it: 7 while it
        comes, 5 and the reason when it will not."""
        if flags & MNTS_SCRATCH or len(frame.payload) != 33:
            return InTheCloud(1, exc)
        try:
            state, text = self.store.tier.recall(volume)
        except fence.Fenced:
            raise
        except Exception as error:
            if isinstance(error, OSError) and getattr(error, 'volume_untouched', False):
                raise                       # D242: its folder does not say: temporary (D131)
            logging.exception('ETAPE cloud: the recall of %s could not be asked for', volume)
            state, text = cloudstate.REFUSED, f'{exc}: RECALL NOT STARTED ({type(error).__name__})'
        return InTheCloud(STATUS_RECALLING if state == cloudstate.RECALLING else 5, text)

    def _library_missing(self, frame, flags, volume):
        """Design 176.4: the answer to a mount of a library that is not open.
        A volume of it waits (7) for as long as it takes, as in a library that
        is switched off.  A scratch mount does not (1: z/OS takes another
        candidate, and this one another day), nor does the remount of a read
        recovery (7 bytes), which repeats a 1 and only that."""
        library = self.store
        self._begin_again()
        library.policy.require_volume(volume)       # 5: it will never be served
        if flags & MNTS_SCRATCH:
            return LibraryMissing(1, library.answer())
        return LibraryMissing(STATUS_RECALLING if len(frame.payload) == 33 else 1,
                              library.answer(), quiet=not library.says(volume))

    def _begin_again(self):
        """Design 176.4: LibraryOpened when this session began in a library
        that was missing and is open now."""
        library = self.store
        if isinstance(library, AwaitedLibrary) and library.opened:
            logging.info('ETAPE LIBRARY %s IS OPEN: THE SESSION OF UNIT %s BEGINS AGAIN',
                         library.name, unit_label(self.unit))
            raise LibraryOpened(f'LIBRARY {library.name} IS OPEN')

    # -- the remount loop guard (per_drive_remount) ---------------------------
    def _remount_guard(self):
        """The server's remount loop guard (the router's, or the store's
        in a server of one library), or None: no guard, as before it."""
        for holder in (self.router, self.store):
            guard = getattr(holder, 'remount_guard', None)
            if guard is not None:
                return guard
        return None

    def _library_vol1(self):
        """Design 132.15: whether this session's library checks, at every
        mount, that the image has the VOL1 of the volume asked (its
        require_vol1): the condition for the remount loop guard to serve
        an SL request in the cool-down of a loop of requests of another
        kind (132.16).  False when it cannot be known."""
        try:
            return self.store.policy.require_vol1 is True
        except Exception:
            return False

    def _loop_hint(self):
        """What a line about a counted loop says: what z/OS did on the unit
        (design 132.16) and, for a request that is not SL, the one cause
        known (a cartridge with a VOL1 asked as NL)."""
        hint = 'z/OS read each and accepted none: no VERIFY of the volume on the unit'
        return hint if self.mount_label == LABEL_SL else hint + '; an NL request?'

    def _say_level(self, frame):
        """Design 132.16: the STC and the server are of one level, and the
        remount loop guard goes only by what the STC says z/OS did with
        each mount (CAP_VERIFY).  A unit session that does not ask for it
        is of another level: served, its mounts neither counted nor
        refused (tape service never depends on the guard, as with the
        audit trail: REV16, H2), and said once here, never silent."""
        try:
            guard = self._remount_guard()
            if (self.verify or frame.device == CONTROL_DEVICE or guard is None
                    or not guard.policy.enabled):
                return
            text = ('ETP2 HELO device=%04X without CAP_VERIFY: the STC is not at this '
                    "server's level; the remount loop guard is off for this unit (its "
                    'mounts are neither counted nor refused)')
            args = [frame.device]
            if self.system is not None:
                text += ' system=%s'
                args.append(self.system)
            logging.warning(text, *args)
        except Exception:
            # Diagnostic output never changes the answer of a HELO.
            pass

    def _remount_note(self, what, *args):
        """A mount served or unloaded, or a file start of the audit
        trail, said to the guard.  It never changes the answer."""
        try:
            guard = self._remount_guard()
            if guard is not None:
                getattr(guard, what)(*args)
        except Exception:
            logging.exception('ETAPE remount loop guard: %s not noted', what)

    def _remount_opened(self, epoch, record):
        """One record of an AUDT, before the journal has it: a file start,
        or the end of a file that was open, says z/OS accepted that volume
        on that unit; a GAP (records lost) may have been one, of any
        volume.  A record the journal already has (sent again: its answer
        was lost) said so the first time and is left out (REV16, P3-3); if
        that cannot be known, it is said.  Whatever fails here, the record
        included, changes nothing of the AUDT (P3-8)."""
        try:
            event = record['event']
            if not (event == 'GAP' or (record.get('volume') and (event == 'START' or (
                    event == 'END' and record.get('func') != 'OPEN')))):
                return
            try:
                again = self.store.audit.known(epoch, record, self.system)
            except Exception:
                again = False
            if again:
                return
            unit = unit_key(self.system, int(record['device'], 16))
            volume = None if event == 'GAP' else record['volume']
        except Exception:
            logging.exception('ETAPE remount loop guard: audit record not noted')
            return
        self._remount_note('opened', unit, volume)

    def _refuse_remount_loop(self, frame, volume):
        """A mount z/OS keeps rejecting (a label type the product does not
        serve: the VOL1 of an NL request) is refused once the guard has
        counted its limit of mounts of this volume on this unit unloaded
        unread, and for its cool-down: status 5 with the reason, the
        session kept and nothing else touched, as VOLUME OF ANOTHER SYSTEM
        (32d-4: the unit free, a specific mount ends 413-08, a scratch
        candidate is replaced; 91.17: ETAP593W says the reason).  The mount
        that trips it first waits up to AUDIT_SETTLE_S for a late file
        start in the audit trail (this MNTS's worker only), then is one
        WARNING line and one audit event; those of its cool-down, their
        ETP2 MNTS line only.  The cool-down is that job's: another job is
        served (REV16, H1).  A loop counted while no file start can come
        (no session of the system with CAP_AUDIT, or its audit paused
        after an AUDT that failed) is not refused: the mount is served
        and one WARNING line says so (REV16, H2)."""
        guard = self._remount_guard()
        if guard is None or not self.verify:
            return                  # no guard, or a STC of another level (_say_level)
        started = time.monotonic()
        try:
            refusal = guard.arriving(self.unit, volume, self.mount_job, self.mount_label,
                                     self.mount_vol1)
        except Exception:
            # A guard that fails serves the mount, as before it.
            logging.exception('ETAPE remount loop guard: mount of %s not checked', volume)
            return
        if refusal is None:
            waited = time.monotonic() - started
            if waited >= 0.1:
                # The only wait of arriving(): quick job steps, cleared by
                # a file start that came late.  Said, to see it on z/OS.
                logging.info('ETP2 MNTS device=%04X mount=%d volume=%s served after %.2f s: the '
                             'remount loop guard waited for a file start, and it came',
                             frame.device, frame.mount, volume, waited)
            return
        if isinstance(refusal, Unproven):
            if refusal.first:
                try:
                    text = ('ETP2 MNTS device=%04X mount=%d volume=%s served: remount loop not '
                            'refused, %d mounts unloaded unread, but %s (no file start could '
                            'tell a loop from quick job steps)')
                    args = [frame.device, frame.mount, volume, refusal.cycles, refusal.why]
                    if self.mount_job:
                        text += '%s'
                        args.append(self.mount_job)
                    if self.mount_label is not None:
                        text += ' label=%s'
                        args.append(_label_text(self.mount_label))
                    if self.system is not None:
                        text += ' system=%s'
                        args.append(self.system)
                    logging.warning(text, *args)
                except Exception:
                    # Diagnostics never change the answer.
                    pass
            return
        if refusal.first:
            try:
                policy = guard.policy
                text = ('ETP2 MNTS device=%04X mount=%d volume=%s refused: remount loop, %d '
                        'mounts unloaded unread, each within %g s and remounted within %g s '
                        '(%s): status 5 for %g s')
                args = [frame.device, frame.mount, volume, refusal.cycles, policy.unmount_s,
                        policy.gap_s, self._loop_hint(), policy.cooldown_s]
                if self.mount_job:
                    text += '%s'
                    args.append(self.mount_job)
                if self.mount_label is not None:
                    text += ' label=%s'
                    args.append(_label_text(self.mount_label))
                if self.system is not None:
                    text += ' system=%s'
                    args.append(self.system)
                logging.warning(text, *args)
                fields = dict(device=f'{frame.device:04X}', volume=volume,
                              cycles=refusal.cycles, cooldown_s=policy.cooldown_s)
                if self.system is not None:
                    fields['system'] = self.system
                fields.update(item.split('=', 1) for item in self.mount_job.split())
                if self.mount_label is not None:
                    fields['label'] = _label_text(self.mount_label)
                self._audit_event('REMOUNT_LOOP', **fields)
            except Exception:
                # Diagnostics never change the answer.
                pass
            alerts = getattr(self.router, 'alerts', None)       # design 175
            if alerts is not None:
                alerts.mount_loop(volume, self.unit, refusal.cycles)
        raise RemountLoopRefused(refusal.reason)

    # -- design 91a: several systems -----------------------------------------
    def _identified(self, frame, requested, systems):
        """_helo_system for its worker, which answers it: a refusal of design
        114 is counted, and audited, here and once."""
        try:
            return self._helo_system(frame, requested, systems, self.peer, self.secured)
        except TlsRefused as exc:
            tls = getattr(self.store, 'etp2_tls', None)
            if tls is not None:
                tls.refused(identity_system(frame.session), exc.reason, str(exc), self.peer,
                            self.secured, f'{frame.device:04X}')
            raise

    @staticmethod
    def _helo_system(frame, requested, systems, peer=None, secured=None):
        """Design 91a (91.5 variant D', 91.13b): the system a HELO names,
        for a server that names systems: CAP_SYSTEM asked, the identity's
        bytes 8-15 a name (blank padded) and one of the configuration's.
        Refused otherwise (status 5, before any session): a HELO without
        an identity (an STC of today) is never taken as some default
        system (the user, question 4).  Design 91.18: a system with
        "addresses" is served only from them (the connection's peer: a
        name is what the host says, the address is where it comes from).
        Design 114.10: before them, its "tls" against how it came, and the
        certificate that it showed (secured) against the system."""
        if not requested & CAP_SYSTEM:
            raise SystemRefused('SYSTEM IDENTITY REQUIRED')
        name = identity_system(frame.session)
        if name is None:
            raise SystemRefused('INVALID SYSTEM IDENTITY')
        if name not in systems:
            raise SystemRefused(f'UNKNOWN SYSTEM {name}')
        refused = tls_refusal(name, systems[name], secured)
        if refused is not None:
            raise TlsRefused(*refused)
        addresses = getattr(systems[name], 'addresses', ()) or ()
        if addresses and not peer_in(peer, addresses):
            raise SystemRefused(f'ADDRESS NOT OF SYSTEM {name}')
        return name

    def _audit_event(self, kind, **fields):
        """Design 91a: a server event in the audit journal (the primary's,
        one for every system), never a change of the answer."""
        journal = getattr(self.router, 'audit', None) if self.router is not None else None
        if journal is None:
            journal = getattr(self.store, 'audit', None)
        recorder = getattr(journal, 'event', None)
        if recorder is not None:
            recorder(kind, **fields)

    def _require_own_volume(self, frame, volume):
        """Design 91a (91.13b question 5): a volume of a library that does
        not serve this session's system is refused at once, status 5 VOLUME
        OF ANOTHER SYSTEM, as a library's selective device access control
        does (z/OS message CBR4175I, "access group denies mount"): it never
        reaches this system's libraries, so no mount is kept for it.  The
        unit stays free (32d-4).  A volume of
        another library of the same system keeps today's INELIGIBLE."""
        found = self.router.library_of_volume(volume) if self.router is not None else None
        if found is None or self.system in (getattr(found[0], 'systems', ()) or ()):
            return
        owners = ','.join(found[0].systems) or '-'
        logging.warning('ETP2 MNTS device=%04X mount=%d volume=%s refused: volume of system %s '
                        '(library %s), not of system %s', frame.device, frame.mount, volume,
                        owners, found[0].name, self.system)
        self._audit_event('FOREIGN_VOLUME', system=self.system, device=f'{frame.device:04X}',
                          volume=volume, owner=owners, library=found[0].name)
        raise RequestError('VOLUME OF ANOTHER SYSTEM')

    def _note_in_use_elsewhere(self, frame, volume):
        """Design 91a (91.15): a mount of a volume of a shared stand-alone
        library that another system's unit holds (mounted, or reserved by
        its SCRA).  It fails at once (the user, 91.15 revised: no hold),
        today's status 1 VOLUME OR DEVICE IN USE: the STC ends the mount
        (MDERFAIL: S413, the unit free) and the job can be run again.  The
        server says which system holds it, in the log and the audit journal
        (IN_USE_ELSEWHERE); 91b puts it in the operator's message: the
        holder (system, unit) is returned for the answer's text (91b-2), or
        None when another system does not hold it."""
        try:
            holder = None
            catalog = getattr(self.store, 'catalog', None)
            if catalog is not None and hasattr(catalog, 'holder'):
                holder = catalog.holder(volume)
            if holder is None:
                reservations = getattr(getattr(self.store, 'standalone', None),
                                       'reservations', None)
                unit = reservations().get(volume) if reservations is not None else None
                if isinstance(unit, tuple):
                    holder = unit
            if holder is None or holder[0] is None or holder[0] == self.system:
                return None
            logging.warning('ETP2 MNTS device=%04X mount=%d volume=%s system=%s: in use by '
                            'system %s unit %04X (a shared library): refused, status 1',
                            frame.device, frame.mount, volume, self.system, holder[0],
                            holder[1])
            self._audit_event('IN_USE_ELSEWHERE', system=self.system,
                              device=f'{frame.device:04X}', volume=volume, holder=holder[0],
                              holder_device=f'{holder[1]:04X}')
            return holder
        except Exception:
            # Diagnostics never change the answer.
            return None

    def _library_limit(self):
        """Design 78 (D67, #297): the longest block this session's library
        stores (its max_block)."""
        return getattr(self.store, 'max_block', SMALL_BLOCK)

    def _block_limit(self):
        """Design 78: the longest block this session writes or receives:
        its library's max_block with CAP_BIGBLK, else at most 65535 (an STC
        that did not ask for it never has a longer block)."""
        library = self._library_limit()
        return library if self.bigblk else min(library, SMALL_BLOCK)

    @staticmethod
    def _describe_too_long(length, library):
        if length <= library:
            return f'BLOCK OF {length} BYTES NEEDS CAP_BIGBLK'
        return f'BLOCK OF {length} BYTES: LIBRARY MAXIMUM {library}'

    def _refused_block(self, frame, exc):
        """Design 78: a block this session cannot receive: status 5, with
        nothing moved and the volume not retained (BlockTooLarge comes out
        of the store's operation, not from inside it)."""
        logging.warning('ETP2 %s refused device=%04X mount=%d request=%d: %s',
                        frame.command.decode('ascii', 'replace'), frame.device, frame.mount,
                        frame.request, exc)
        return BlockLengthRefused(str(exc))

    def _claimable(self, volume, mode, flags):
        """The mounts _claim would make PRIVATE: a scratch mount, or a write
        mount of a volume the server has as SCRATCH."""
        state = getattr(self.store, 'scratch', None)
        return state is not None and mode == 'W' and bool(
            flags or state.snapshot().get(volume, {}).get('status') == 'SCRATCH')

    def _release_unclaimed(self, rejected):
        """D43: unloaded (or the session lost) before any write: the
        stand-alone scratch stays SCRATCH and its reservation ends.  Review
        (27-10, finding 2): only a scratch mount unloaded unwritten counts
        as one z/OS rejected (REJECT_LIMIT); a specific mount or a lost
        session gives the volume back without counting."""
        volume, self.unclaimed = self.unclaimed, None
        scratch, self.unclaimed_scratch = self.unclaimed_scratch, False
        catalog = getattr(self.store, 'standalone', None)
        if volume is not None and catalog is not None:
            catalog.release(volume, self.unit, rejected=rejected and scratch)
            logging.info('ETAPE stand-alone scratch %s unloaded by unit %s unwritten: '
                         'still SCRATCH', volume, unit_label(self.unit))

    def _claim(self, volume, mode, flags):
        """Design 32: a scratch mount, or any write mount of a volume the
        server has as SCRATCH, makes it PRIVATE, so a reclaim never takes
        data written through a specific mount (and D98, _stamp, any other
        specific mount at its first write).  The mount is already done: a
        state file that cannot be written is logged, never refused."""
        state = getattr(self.store, 'scratch', None)
        if state is None or mode != 'W':
            return
        if not flags and state.snapshot().get(volume, {}).get('status') != 'SCRATCH':
            return
        try:
            state.claimed(volume)
        except OSError as exc:
            logging.error('ETAPE scratch state of %s not saved after its mount: %s', volume, exc)

    def _scra(self, payload):
        """Design 69: SCRA, a scratch volume for a stand-alone unit, reserved
        for it (per_drive_standalone).  The unit's device number u16, on any
        session: the STC asks on the control session and, without it, on an
        idle unit session it borrows (ETAPETCP TC2SCRA, as SCRV), so the
        unit named routes the request to its library.  Only with
        CAP_STANDALONE and nothing mounted on this session, as the library
        commands.  Answer: result u8 (0 reserved, 1 none available, 2 not a
        stand-alone unit) and the VOLSER (blanks without one)."""
        if not self.standalone:
            raise UnsupportedRequest()
        if self.owner is not None:
            raise RequestError('MOUNTED SESSION')
        if len(payload) != 2:
            raise RequestError('INVALID SCRA')
        device = int.from_bytes(payload, 'big')
        store = self.store
        if self.device != CONTROL_DEVICE and device != self.device:
            # A borrowed unit session: the named unit's library, if any.
            # Design 91a: a unit of this session's system.
            if self.router is None:
                store = self.store
            elif self.system is None:
                store = self.router.store_for_device(device)
            else:
                store = self.router.store_for_device(device, self.system)
        else:
            self._begin_again()
        reserve = getattr(store, 'reserve_scratch', None)
        if reserve is None:
            result, volume = SCRA_NOT_STANDALONE, None
        else:
            full = self._no_scratch_for(device)
            if full is not None:
                raise RequestError(full)            # design 180: 5, as when it cannot be read
            of = {} if self.system is None else {'system': self.system}
            try:
                result, volume = reserve(device, **of)
            except NotNow as exc:
                if exc.silent < GIVE_UP:
                    raise                   # the mount waits (D111)
                raise RequestError('SCRATCH CANNOT BE READ NOW') from exc
        if result != SCRA_RESERVED:
            logging.info('ETAPE SCRA unit %s: %s', unit_label(unit_key(self.system, device)),
                         'no scratch available' if result != SCRA_NOT_STANDALONE
                         else 'not a stand-alone unit')
        return encode_scra(result, volume)

    def _no_scratch_for(self, device):
        """Design 180: why the stand-alone library of this unit gives no
        scratch volume now, or None (it is of another library too)."""
        if self.router is None:
            return None
        store = (self.router.store_for_device(device) if self.system is None
                 else self.router.store_for_device(device, self.system))
        return (None if getattr(store, 'standalone', None) is None
                else self.router.no_scratch(store))

    def _rmm(self, command, payload):
        """32e (design 32.11): RMMQ hands out the next RMM step of the
        retained volumes, RMMR takes its result.  Only with CAP_RMM and
        nothing mounted on this session, as the library commands."""
        if not self.rmm:
            raise UnsupportedRequest()
        if self.owner is not None:
            raise RequestError('MOUNTED SESSION')
        orders = self._orders()                 # D255
        agent = orders.rmm
        if command == b'RMMQ':
            if payload:
                raise RequestError('INVALID RMMQ')
            try:
                step = bounded(orders, agent.next_step)
            except NotNow:
                step = None
            return per_drive_rmmflow.encode_step(step)
        try:
            fields = per_drive_rmmflow.decode_result(payload)
        except ValueError as exc:
            raise RequestError('INVALID RMMR') from exc
        return bytes([bounded(orders, lambda: agent.result(*fields))])

    def _audit(self, payload):
        """M1 (design 42): AUDT, the audit records of the OCE exit, kept
        in the server's audit journal before the answer.  Only with
        CAP_AUDIT and nothing mounted on this session.  A journal that
        cannot be written refuses (status 5) without ending the session:
        the STC keeps the records and sends them again.

        The remount loop guard (REV16, H2): an AUDT refused, or answered
        later than the STC waits for it (AXLIMIT, 5 s), is followed by 60
        s without audit records of this system (ETAPETCP TDAUDT,
        AXPAUSET); the guard is told, and refuses nothing of the system
        meanwhile."""
        started = time.monotonic()
        well = False
        try:
            answer = self._audt(payload)
            well = time.monotonic() - started < AUDIT_SLOW_S
            return answer
        finally:
            if not well:
                self._remount_note('audit_trouble', self.system)

    def _audt(self, payload):
        if not self.audit:
            raise UnsupportedRequest()
        if self.owner is not None:
            raise RequestError('MOUNTED SESSION')
        arrived = time.time()
        try:
            epoch, records = per_drive_audit.decode_payload(payload)
        except ValueError as exc:
            raise RequestError('INVALID AUDT') from exc
        clocks = getattr(self.router, 'clocks', None)       # design 181.5
        if clocks is not None:
            clocks.audit(self.system, payload, arrived)
        for record in records:
            self._remount_opened(epoch, record)
        try:
            # Design 91a: each record with the system of this session.
            of = {} if self.system is None else {'system': self.system}
            journal = self.store.audit
            count = bounded(journal, lambda: journal.record(self.device, epoch, records, **of))
        except OSError as exc:
            logging.error('ETP2 AUDT not saved device=%04X: %s', self.device, exc)
            raise RequestError('AUDIT NOT SAVED') from exc
        return count.to_bytes(4, 'big')

    def _orders(self):
        """D255: who takes a library order that names a volume (SCRV, RMMQ,
        RMMR).  The STC sends it on the control session and, without it, on
        an idle unit session that it borrows (ETAPETCP TC2SCRV, TDRMMX): it
        is for the library of its volume, of any this system has, never for
        the one of the unit that carries it."""
        return self.store if self.router is None else self.router.control(self.system)

    def _scrv(self, payload):
        """32b-2: SCRV, one volume RMM is returning to scratch (EDG_EXIT200).
        Only with CAP_SCRATCH and nothing mounted on this session; it
        touches no other volume.  32b-2d: the safety net's notice adds RMM's
        time YYYYMMDDHHMMSS, in UTC with 40 added to the hour; without the
        40, z/OS local time, a job of before (scratchsync.rmm_epoch).
        B5 (01-11): the complete list of design 32
        (SCRB/SCRL/SCRE), which the STC never sends, is retired: unknown
        commands now."""
        if not self.scratch:
            raise UnsupportedRequest()
        if self.owner is not None:
            raise RequestError('MOUNTED SESSION')
        volume = payload[:6]
        if len(payload) not in (6, 20) or any(
                c not in b'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789' for c in volume):
            raise RequestError('INVALID SCRATCH VOLUME')
        rmm_time, local, said = None, False, ''
        if len(payload) == 20:
            try:
                digits = payload[6:].decode('ascii')
                rmm_time = per_drive_scratchsync.rmm_epoch(digits)
            except (UnicodeDecodeError, ValueError) as exc:
                raise RequestError('INVALID SCRATCH TIME') from exc
            local = int(digits[8:10]) < per_drive_scratchsync.UTC_HOUR
            said = f' at {digits} (z/OS local time)' if local else f' at {utc_stamp(rmm_time)}'
        name = volume.decode('ascii')
        orders = self._orders()
        scratch = orders.scratch
        missing = isinstance(self.store if self.router is None else
                             self.router.store_for_volume(name, self.system), AwaitedLibrary)

        def retained():
            try:
                return (name in test_refused_volumes()
                        or bounded(orders, lambda: orders.retains(name)))
            except OSError as exc:
                # Not known now (D206): a 4 would take a good volume out of
                # RMM's scratch; the STC sends the notice again.
                raise RequestError('SCRATCH VOLUME CANNOT BE READ NOW') from exc
        if scratch is None or getattr(scratch, 'standalone', False):
            # Design 69: a stand-alone library has no RMM; its catalog
            # is its own (the control session's leaves it out too).
            result = 2
        elif name in scratch.volumes and retained():
            # 32d-1 (11-10): RMM returns to scratch a volume this server
            # refuses: 4, not marked SCRATCH, so the STC's scratch
            # selector skips it (a library's error category).
            result = 4
        elif name in scratch.volumes and self._mounted(name, orders):
            # D98 (#360): a volume in a drive now is never put in the
            # scratch category: 3, ignored, as a notice older than a mount.
            # If RMM really has it in scratch, the safety net (SCRDELTA)
            # says so again with RMM's time, judged against this mount.
            result = 3
        else:
            try:
                result = bounded(orders, lambda: scratch.released(
                    name, rmm_time=rmm_time))
            except OSError as exc:
                raise RequestError('SCRATCH STATE NOT SAVED') from exc
        logging.info('ETAPE scratch notice %s%s: %s', name, said,
                     'not applied: its library is not open' if missing and result == 3 else
                     ('marked SCRATCH', 'already SCRATCH', 'not in the library',
                      'ignored: in use now, in the last 10 minutes or after that return',
                      'retained by this server: not marked')[result])
        if local and result == 3 and not missing:
            # Its zone is not known, so it was judged at the earliest instant
            # it can be: the return may be a good one.  Not status 5: the STC
            # would stop every notice for a minute, the exit's too.  What to do
            # is in the guide: with a TOD clock in local time, the mark must
            # not be put back.
            logging.warning('ETAPE scratch notice %s%s not used: the job that sent it does not '
                            'give the time in UTC, and the volume may have been written again '
                            'since; see SCRDELTA and SCRFULL in the administration guide, 6.3',
                            name, said)
        return bytes([result])

    def _stamp(self, volume):
        """D98 (#360): the first accepted WBAS of a specific mount stamps
        the volume PRIVATE/MOUNT now (an UNKNOWN volume, or a PRIVATE one
        with an old stamp, too), so a scratch notice of a return before
        this write is ignored (released(), 3).  At the write, not at the
        mount: z/OS mounts nearly every tape write-enabled, an input one
        too (D98RD, mode=W open=INPUT), and only written data needs it.
        Not again within MOUNT_REFRESH, but in a stand-alone library: there
        its operator's return to scratch names the stamp that he saw, and a
        write that did not change it would be lost.  Logged, never refused."""
        state = getattr(self.store, 'scratch', None)
        if state is None or (getattr(self.store, 'standalone', None) is None
                             and state.fresh_mount(volume)):
            return
        try:
            state.claimed(volume)
        except OSError as exc:
            logging.error('ETAPE scratch state of %s not saved at its first write: %s',
                          volume, exc)

    def _mounted(self, volume, store=None):
        """D98 (#360): a session of the server has volume mounted now."""
        mounted = getattr(self.store if store is None else store, 'mounted', None)
        return bool(mounted is not None and mounted(volume))

    @staticmethod
    def _unsupported():
        raise UnsupportedRequest()

    @staticmethod
    def _batch(payload, zlib=False, limit=SMALL_BLOCK, library=None):
        """WBAS's entries.  Design 78: limit, the longest block the session
        writes (65535, or with CAP_BIGBLK its library's max_block); library,
        that max_block (for the reason of a refusal)."""
        library = limit if library is None else library
        if len(payload) < 4:
            raise RequestError('TRUNCATED BATCH')
        count = struct.unpack_from('!I', payload)[0]
        if not 1 <= count <= 65536 or count > (len(payload) - 4) // 4:
            raise RequestError('INVALID BATCH COUNT')
        # Blocks are views of the one payload buffer (see aws_format.ImageReader).
        offset, blocks, view = 4, [], memoryview(payload).toreadonly()
        expanded, packed, streams = bytearray(), [], 0
        for _ in range(count):
            if offset + 4 > len(payload):
                raise RequestError('TRUNCATED BATCH')
            length = struct.unpack_from('!I', payload, offset)[0]
            offset += 4
            if zlib and length & COMPRESSED:
                # P16b (design 29.4.2): stored length, logical length, the
                # zlib stream; expanded and checked before anything mutates.
                length &= ~COMPRESSED
                if offset + 4 > len(payload):
                    raise RequestError('TRUNCATED BATCH')
                logical = struct.unpack_from('!I', payload, offset)[0]
                offset += 4
                if (logical > limit and 1 <= length < logical
                        and offset + length <= len(payload)):
                    raise BlockLengthRefused(DriveService._describe_too_long(logical, library))
                if not 1 <= length < logical <= limit or offset + length > len(payload):
                    raise RequestError('INVALID BATCH LENGTH')
                stored = view[offset:offset + length]
                try:
                    data = aws_format.expand(stored, limit)
                except ValueError as exc:
                    _keep_rejected(stored, logical, str(exc))
                    raise RequestError('INVALID COMPRESSED BLOCK') from exc
                if len(data) != logical:
                    _keep_rejected(stored, logical, f'expanded to {len(data)} bytes')
                    raise RequestError('INVALID COMPRESSED BLOCK')
                packed.append((len(blocks), len(expanded), logical, stored))
                expanded += data
                blocks.append(None)
                streams += 4 + length           # its logical length and its stream
                offset += length
                continue
            if length > limit and offset + length <= len(payload):
                raise BlockLengthRefused(DriveService._describe_too_long(length, library))
            if length > limit or offset + length > len(payload):
                raise RequestError('INVALID BATCH LENGTH')
            blocks.append(view[offset:offset + length] if length else None)
            offset += length
        if offset != len(payload):
            raise RequestError('TRAILING BATCH BYTES')
        # The tape's bytes of the batch, for the metrics: all but the lengths
        # and the streams, and what the streams expand to.
        progress.carried(len(payload) - 4 - 4 * count - streams + len(expanded), count)
        if packed:
            # One buffer for the batch's expanded blocks (T82: views).
            data = memoryview(expanded).toreadonly()
            for index, start, size, stored in packed:
                blocks[index] = PackedBlock(data[start:start + size], stored)
        return blocks


def peer_in(peer, networks):
    """Design 91.18: the connection's peer ((host, port) as accept gives
    it) in one of the networks (ipaddress networks; an address is a /32 or
    a /128).  An IPv4 address seen through IPv6 (::ffff:a.b.c.d) is the
    IPv4 one.  No peer, or one that is not an address: not in."""
    if not isinstance(peer, tuple) or not peer:
        return False
    try:
        address = ipaddress.ip_address(str(peer[0]).split('%')[0])
    except ValueError:
        return False
    if address.version == 6 and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return any(address.version == network.version and address in network
               for network in networks)


def _peer(peer):
    if isinstance(peer, tuple) and len(peer) >= 2:
        return f'{peer[0]}:{peer[1]}'
    return '-' if peer is None else str(peer)


class ReadOnlyRequest(RequestError):
    pass


class SystemRefused(RequestError):
    """Design 91a: a HELO refused for its system identity (status 5:
    SYSTEM IDENTITY REQUIRED, INVALID SYSTEM IDENTITY, UNKNOWN SYSTEM n;
    design 91.18: ADDRESS NOT OF SYSTEM n)."""


class TlsRefused(SystemRefused):
    """Design 114.7: refused for how it came, in clear or over TLS, or for its
    certificate; reason, one of per_drive_tls.REFUSALS."""

    def __init__(self, reason, text):
        super().__init__(text)
        self.reason = reason


class RemountLoopRefused(RequestError):
    """The remount loop guard (per_drive_remount): a mount of a volume
    z/OS keeps rejecting on a unit, refused (status 5, its reason in the
    answer; nothing is mounted or changed)."""


class BlockLengthRefused(RequestError):
    """Design 78 (D67, #297): a block longer than the session may write or
    receive (status 5, its reason in the answer and the log); nothing is
    written or moved."""


class UnsupportedRequest(RequestError):
    pass
