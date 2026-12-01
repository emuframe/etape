"""Immutable library admission policy; no image loading or RMM selection."""
from dataclasses import dataclass
import re

from aws_format import MAX_BLOCK, MAX_BLOCK_3590
from per_drive_ownership import OwnershipError
from per_drive_protocol import CONTROL_DEVICE

# Design 51 (step 2): the default library is the laboratory's 0610-061F.
# P25 (design 54.4, user 19-10): the z/OS side's permanent structures are
# sized for 256 units, so a library takes up to 256 (the STC serves what
# its phase allows: 32 now).
MAX_UNITS = 256

# Design 95 (09-11, the user: the capacity by media type, MEDIA1-4, and an
# optional custom one): the native capacity of each cartridge on each kind
# of drive, as OAM's table (idao300 ch. 2 and idao200 ch. 1, "Analyzing
# your hardware environment"), in decimal bytes as IBM writes them.  The
# 3590 of ETAPE is the 3590-1 (B model, 128 tracks).
IBM_CAPACITY = {
    ('3480', 'MEDIA1'): 200_000_000,
    ('3490E', 'MEDIA1'): 400_000_000,
    ('3490E', 'MEDIA2'): 800_000_000,
    ('3590', 'MEDIA3'): 10_000_000_000,
    ('3590', 'MEDIA4'): 20_000_000_000,
}
# The media of each drive type: its base cartridge first (the one no list
# of the library names), then the extended one.
DRIVE_MEDIA = {'3480': ('MEDIA1',), '3490E': ('MEDIA1', 'MEDIA2'), '3590': ('MEDIA3', 'MEDIA4')}
# The cartridge names LibraryPolicy keeps (D26, design 63.6) and their media.
MEDIA_NAME = {'CST': 'MEDIA1', 'ECCST': 'MEDIA2', 'HPCT': 'MEDIA3', 'EHPCT': 'MEDIA4'}
CARTRIDGE = {media: name for name, media in MEDIA_NAME.items()}
# Design 95: a custom capacity goes up to 4 TB (decimal); the mount metadata
# carries one above 4 GiB - 1 in KiB to a session with CAP_BIGCAP
# (u32 KiB: 4,398,046,510,080 bytes at most).
MAX_CAPACITY = 4_000_000_000_000


def valid_capacity(value):
    """Design 95: a capacity in bytes, 0 (no limit) to MAX_CAPACITY."""
    return type(value) is int and 0 <= value <= MAX_CAPACITY


class EligibilityError(OwnershipError):
    pass


def describe_devices(devices):
    """The units as ranges, e.g. '0610-061F' or '0570-0573,0580'."""
    ranges = []
    for device in sorted(devices):
        if ranges and device == ranges[-1][1] + 1:
            ranges[-1][1] = device
        else:
            ranges.append([device, device])
    return ','.join(f'{lo:04X}' if lo == hi else f'{lo:04X}-{hi:04X}' for lo, hi in ranges)


@dataclass(frozen=True)
class LibraryPolicy:
    devices: frozenset = frozenset(range(0x610, 0x620))
    volumes: frozenset | None = None
    capacity_bytes: int = 200 * 1024 * 1024
    require_vol1: bool = False  # Local raw-AWS harness; operational SL must enable.
    # P17 (design 30.5): 'channel', the capacity counts the bytes z/OS
    # writes (as before); 'device', what reaches the tape after z/OS
    # compressed it (the mount metadata tells ETAPCHN).
    capacity_mode: str = 'channel'
    # Design 53d: the ECCST (MEDIA2) cartridges of a 3490E library and
    # their capacity (None: twice capacity_bytes, as OAM's 874,218 KB
    # against 437,109 KB at 36 tracks); the others are CST.
    eccst_volumes: frozenset = frozenset()
    eccst_capacity_bytes: int | None = None
    # Design 63.6: the EHPCT (MEDIA4, extended length) cartridges of a 3590
    # library and their capacity (None: twice capacity_bytes, as the
    # extended length of the same recording); the rest of a 3590 library
    # are HPCT (MEDIA3).  base_media: the cartridge of a volume no list
    # names, 'CST' (3480, 3490E) or 'HPCT' (3590).
    ehpct_volumes: frozenset = frozenset()
    ehpct_capacity_bytes: int | None = None
    base_media: str = 'CST'
    # Design 78 (D67, #297): the longest block the library's drives write
    # and read: 65535 for a 3480 or 3490E (their RDC's maximum), up to
    # 262,144 for a 3590 (the MAXBLKSZ z/OS takes from ETAPE's RDC).  A
    # longer write is refused; a block above 65535 goes only to and from a
    # session that accepted CAP_BIGBLK.
    max_block: int = MAX_BLOCK

    def __post_init__(self):
        if type(self.require_vol1) is not bool:
            raise ValueError('Invalid VOL1 policy')
        if type(self.max_block) is not int or not MAX_BLOCK <= self.max_block <= MAX_BLOCK_3590:
            raise ValueError(f'Invalid max_block: {MAX_BLOCK} to {MAX_BLOCK_3590}')
        # Design 95: capacities up to MAX_CAPACITY (4 TB), no longer 4 GiB - 1.
        if not valid_capacity(self.capacity_bytes):
            raise ValueError('Invalid media capacity')
        if self.capacity_mode not in ('channel', 'device'):
            raise ValueError('Invalid capacity mode')
        if self.eccst_capacity_bytes is not None and not valid_capacity(self.eccst_capacity_bytes):
            raise ValueError('Invalid ECCST capacity')
        if self.ehpct_capacity_bytes is not None and not valid_capacity(self.ehpct_capacity_bytes):
            raise ValueError('Invalid EHPCT capacity')
        if self.base_media not in ('CST', 'HPCT'):
            raise ValueError('Invalid base media')
        object.__setattr__(self, 'eccst_volumes', frozenset(self.eccst_volumes))
        object.__setattr__(self, 'ehpct_volumes', frozenset(self.ehpct_volumes))
        try:
            devices = frozenset(self.devices)
            if isinstance(self.volumes, (str, bytes)):
                raise ValueError('Volumes must be a collection of identifiers')
            volumes = None if self.volumes is None else frozenset(self.volumes)
        except TypeError as exc:
            raise ValueError('Invalid library inventory') from exc
        # Design 51 (step 2): the units are the installation's (DEVICES=),
        # up to MAX_UNITS (P25); never the control session.
        if (len(devices) > MAX_UNITS
                or any(type(device) is not int or not 0 <= device <= 0xffff
                       or device == CONTROL_DEVICE for device in devices)):
            raise ValueError('Invalid library device inventory')
        if volumes is not None and any(not self.valid_volume(volume) for volume in volumes):
            raise ValueError('Invalid library volume inventory')
        object.__setattr__(self, 'devices', devices)
        object.__setattr__(self, 'volumes', volumes)

    @staticmethod
    def valid_volume(volume):
        return isinstance(volume, str) and re.fullmatch(r'[A-Z0-9]{6}', volume) is not None

    def media_for(self, volume):
        """D26, design 63.6: the cartridge of a volume, as its library
        declares it: ECCST or EHPCT, else the library's base (CST, HPCT)."""
        if volume in self.eccst_volumes:
            return 'ECCST'
        if volume in self.ehpct_volumes:
            return 'EHPCT'
        return self.base_media

    def capacity_for(self, volume):
        """Design 53d, 63.6: the capacity a mount of `volume` reports: its
        cartridge's (an extended one: its own or twice the library's)."""
        return self.media_capacity(self.media_for(volume))

    def media_capacity(self, media):
        """Design 95: the capacity of a cartridge of the library (CST,
        ECCST, HPCT or EHPCT): the base one's, or an extended one's own
        (None: twice the base, the form before design 95).  The mount
        metadata says what does not fit in 32 bits (per_drive_store)."""
        own = {'ECCST': self.eccst_capacity_bytes,
               'EHPCT': self.ehpct_capacity_bytes}.get(media, self.capacity_bytes)
        if own is not None:
            return own
        return min(2 * self.capacity_bytes, MAX_CAPACITY)

    def require_device(self, device):
        if type(device) is not int or device not in self.devices:
            raise EligibilityError('INELIGIBLE DEVICE OR VOLUME')

    def require_volume(self, volume):
        if not self.valid_volume(volume) or (self.volumes is not None and volume not in self.volumes):
            raise EligibilityError('INELIGIBLE DEVICE OR VOLUME')
