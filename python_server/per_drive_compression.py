"""P16a (design 29): optional compression of the blocks the server keeps.

To the rest of the server a mounted tape is its logical blocks, wherever they
are (in its image or in memory); this policy only decides how a block that a
durable sync (FSYN) writes for the first time is stored on disk: as it is, or as
the zlib stream of the block (aws_format.AWS_ZLIB).  Reads, windows and
positions never see it.  z/OS is not involved: the protocol is unchanged (the
ZOS mode is P16b).
"""
from dataclasses import dataclass
import zlib

from aws_format import MAX_BLOCK

MODES = ('none', 'zlib')


@dataclass(frozen=True)
class PackedBlock:
    """P16b (design 29.4.2): a block a ZLIB session sent compressed: its
    expanded data (a read-only view) and the zlib stream it came as, which
    the image keeps as it is (TapeBlock.stored)."""
    data: object
    stored: object
# Labels (VOL1, HDR1/2, EOF1/2) are 80 bytes: they always stay as they are.
MIN_BLOCK_FLOOR = 81


@dataclass(frozen=True)
class Compression:
    mode: str = 'none'
    # 08-10 (P5DEV, 200 MB): level 1 9.5x at 157 MB/s, level 6 10.7x at
    # 54 MB/s; blocks of 800 bytes still 7x, so the floor is just above
    # the labels.
    level: int = 1
    min_block: int = 128

    def __post_init__(self):
        if self.mode not in MODES:
            raise ValueError('Invalid compression mode')
        if type(self.level) is not int or not 1 <= self.level <= 9:
            raise ValueError('Invalid compression level')
        if type(self.min_block) is not int or not MIN_BLOCK_FLOOR <= self.min_block <= MAX_BLOCK:
            raise ValueError('Invalid compression min_block')

    @property
    def active(self):
        return self.mode == 'zlib'

    def pack(self, data):
        """The stored form of one block, or None to keep it as it is: off,
        shorter than min_block, or no smaller once compressed (data that is
        already compressed or encrypted)."""
        if not self.active or len(data) < self.min_block:
            return None
        packed = zlib.compress(data, self.level)
        return packed if len(packed) < len(data) else None

    def describe(self):
        return 'none' if not self.active else f'zlib/{self.level}/{self.min_block}'

    @classmethod
    def from_config(cls, value):
        """The configuration's optional "compression" object, strictly."""
        if not isinstance(value, dict) or set(value) != {'mode', 'level', 'min_block'}:
            raise ValueError('compression must contain exactly mode, level and min_block')
        return cls(value['mode'], value['level'], value['min_block'])
