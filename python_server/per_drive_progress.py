"""D207 (design 152): a request that takes long says that it goes on.

z/OS gives an exchange up after 60 s without a byte of its answer, and every
byte starts the 60 s again.  A request may need longer in a folder of another
machine: the first write of a DISP=MOD copies the tape, a synchronize reads
back what was copied, a mount reads a whole image.  What does such work calls
tick() as its bytes move; the thread that owns the sockets sends then, one at
a time, the bytes every answer begins with.  Work that has stopped (a folder
that hangs) does not tick, and z/OS gives it up as before.

The same Beat takes what the metrics count of a request and only its worker
knows (design 175.2): what it carried of the tape, and the images it read.
"""
from contextlib import contextmanager
import threading

_here = threading.local()


class Beat:
    """How many times the work of one request has moved on (count), and what
    it did: the tape's bytes and blocks of a WBAS or a RABS, and the images it
    read whole, their bytes and its seconds in them."""
    __slots__ = ('count', 'size', 'blocks', 'image_size', 'image_seconds')

    def __init__(self):
        self.count = self.size = self.blocks = self.image_size = 0
        self.image_seconds = 0.0


@contextmanager
def watched(beat):
    """This thread's work is that request's."""
    before = getattr(_here, 'beat', None)
    _here.beat = beat
    try:
        yield
    finally:
        _here.beat = before


def current():
    """The Beat of this thread's request, or None."""
    return getattr(_here, 'beat', None)


def tick():
    beat = getattr(_here, 'beat', None)
    if beat is not None:
        beat.count += 1


def carried(size, blocks):
    """This thread's request carries these bytes, not compressed, in these
    blocks of the tape."""
    beat = getattr(_here, 'beat', None)
    if beat is not None:
        beat.size, beat.blocks = size, blocks


def image_read(size, seconds):
    """This thread's request has read an image whole."""
    beat = getattr(_here, 'beat', None)
    if beat is not None:
        beat.image_size += size
        beat.image_seconds += seconds
