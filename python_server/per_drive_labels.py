"""Local label identity policy, not a complete IBM SL validator.

B5 (01-11): the HDR1 query of the retired GLBL order is gone with it."""
from etape_server import ascii_to_ebcdic


def valid_vol1(blocks, volume):
    return bool(blocks and not blocks[0].is_tapemark and
                len(blocks[0].data) == 80 and
                blocks[0].data[:10] == ascii_to_ebcdic(('VOL1' + volume).encode('ascii')))
