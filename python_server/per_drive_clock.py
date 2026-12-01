"""Design 103 phase 2 (HA2_DESIGN 1.3): the interval clock of the lease and
the write permit.

Every time the lease and the permit compare is an interval on this one
clock, never a wall-clock time and never a value from another node.  It must
keep counting while the machine is suspended: a holder that slept past its
permit must find it lapsed when it wakes (HA2_DESIGN 4.3).

- Windows: time.monotonic() is QueryPerformanceCounter, which runs through
  sleep and hibernation.
- Linux: CLOCK_BOOTTIME counts suspended time; CLOCK_MONOTONIC (what
  time.monotonic() reads there) stops in suspend.
- Elsewhere (macOS, tests): time.monotonic().
"""

import sys
import time

if sys.platform.startswith("linux") and hasattr(time, "CLOCK_BOOTTIME"):
    _BOOTTIME = time.CLOCK_BOOTTIME

    def clock():
        """Seconds on an interval clock that counts suspended time."""
        return time.clock_gettime(_BOOTTIME)
else:
    def clock():
        """Seconds on an interval clock that counts suspended time."""
        return time.monotonic()
