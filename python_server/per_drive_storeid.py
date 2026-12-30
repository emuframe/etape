"""Design 103 (phase 1, HA103 4.2): the identity of a store.

A random 16-byte id made once, the first time a server starts on a store,
and kept in the primary library's state folder (.etape-store-id, 32 hex
digits).  The server gives it in the HELO answer to a session that asks
for it (CAP_STOREID); the STC keeps the one its ACTIVATE saw and refuses a
server that answers with another.  With two nodes over one shared store
(phase 2) both read this same file, so both answer the same id; a second
address that leads to another store answers another id, and the STC does
not use it.  The file is never rewritten: losing it gives the store a new
identity, and an STC that saw the old one refuses it until its next
ACTIVATE, which is the safe side.
"""
import secrets
from pathlib import Path

import per_drive_fence as fence
import per_drive_reading as reading
from per_drive_layout import state_path

FILE = '.etape-store-id'
SIZE = 16


class StoreIdError(ValueError):
    pass


def store_identity(directory):
    """The store identity (16 bytes) of the store whose primary library
    is `directory`; made at the first call, exclusively (two servers
    starting at once on one store both read the one that won)."""
    path = Path(state_path(directory, FILE))
    fence.make_dir(path.parent, parents=True, exist_ok=True)
    if not path.exists():
        made = secrets.token_bytes(SIZE)
        try:
            stream = fence.open_write(path, 'xb')        # O_CREAT | O_EXCL
        except FileExistsError:
            pass
        else:
            with stream:
                stream.write((made.hex().upper() + '\n').encode('ascii'))
                stream.fsync()
    text = reading.read_text(path, 'ascii').strip()
    try:
        value = bytes.fromhex(text)
    except ValueError:
        value = b''
    if len(value) != SIZE:
        raise StoreIdError(f'{path}: not a store identity ({SIZE * 2} hex digits)')
    return value
