"""What the answer to a mount says of the volume, in 24 bytes: its VOLSER, the
mode, the flags below, its records and tapemarks, the position and the capacity."""
from dataclasses import dataclass
import re
import struct

LAYOUT = struct.Struct('!6scBIIII')
# P17 (design 30.5): the byte after the mode, reserved until then: X'80'
# when the capacity counts device bytes.
CAPACITY_DEVICE = 0x80
# D26 (issue #157): X'40' when the cartridge is an ECCST (MEDIA2)
# (CAP_MEDIA): the STC reports it in READ BUFFERED LOG byte 31.
MEDIA_ECCST = 0x40
# Design 63.6: the same bit says "the extended cartridge of the unit's
# type": an ECCST (MEDIA2) on a 3490E, an EHPCT (MEDIA4) on a 3590; the STC
# knows each unit's type.
MEDIA_EXTENDED = MEDIA_ECCST
# Design 95: X'10' when the capacity field counts KiB (a capacity above
# 4 GiB - 1; CAP_BIGCAP).  Not X'20': the STC copies
# this byte to MNTM+24, where X'20' is its own (D67, CAP_BIGBLK).
CAPACITY_KIB = 0x10
FLAGS = CAPACITY_DEVICE | MEDIA_EXTENDED | CAPACITY_KIB


@dataclass(frozen=True)
class MountMetadata:
    volume: str
    mode: str
    records: int
    marks: int
    position: int
    capacity_bytes: int
    flags: int = 0

    def validate(self):
        if not isinstance(self.volume, str) or re.fullmatch(r'[A-Z0-9]{6}', self.volume) is None:
            raise ValueError('Invalid metadata volume')
        if self.mode not in ('R', 'W'):
            raise ValueError('Invalid metadata mode')
        if any(type(v) is not int or not 0 <= v <= 0xffffffff
               for v in (self.records, self.marks, self.position, self.capacity_bytes)):
            raise ValueError('Invalid metadata integer')
        if self.marks > self.records or self.position > self.records:
            raise ValueError('Invalid metadata geometry')
        if type(self.flags) is not int or self.flags & ~FLAGS:
            raise ValueError('Invalid metadata flags')

    @property
    def capacity(self):
        """Design 95: the capacity in bytes (the field counts KiB with
        CAPACITY_KIB)."""
        return self.capacity_bytes << 10 if self.flags & CAPACITY_KIB else self.capacity_bytes

    @staticmethod
    def wire_capacity(capacity):
        """Design 95: the capacity field and flag for `capacity` bytes:
        bytes up to 4 GiB - 1; above, KiB rounded up (never 0, which means
        no limit)."""
        if capacity <= 0xffffffff:
            return capacity, 0
        return min(-(-capacity // 1024), 0xffffffff), CAPACITY_KIB

    def encode(self):
        self.validate()
        return LAYOUT.pack(self.volume.encode('ascii'), self.mode.encode('ascii'), self.flags,
                           self.records, self.marks, self.position, self.capacity_bytes)
