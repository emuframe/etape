"""Review REV6-1118, P2-7: the lab's switches, behind one master switch.

The server reads a few environment variables that exist only for the lab's
tests (they kill the process on purpose, refuse or skew chosen mounts,
hold requests, change the HA timings).  None of them is a setting of the
product.  Each one is read here, through get(), and only while the master
switch ETAPE_LAB_SWITCHES is exactly '1'; without it every one of them is
ignored, as if it were not set.  The start of the server (and of an HA
node) says, in a WARNING line, which ones are on, or which ones are set and
ignored (warnings()).

Every read goes to the environment at the time (the tests change it while
a process runs), as the reads it replaces did.
"""
import os

MASTER = 'ETAPE_LAB_SWITCHES'

# Every lab switch of the server, the HA node and the API.  A new one is
# added here and read with get().
SWITCHES = (
    'ETAPE_FAULT_APPEND',            # per_drive_store: os._exit(97) inside an append
    'ETAPE_TEST_REFUSE_MNTS',        # per_drive_service: refuses the MNTS of named volumes
    'ETAPE_TEST_MNTS_COUNT_PLUS1',   # per_drive_service: a MNTS answer one block long
    'ETAPE_TEST_REFUSE_POSITION',    # per_drive_service: a positioning refused (D148)
    'ETAPE_TEST_REFUSE_READ',        # per_drive_service: a read refused (D189)
    'ETAPE_TEST_RETAINED',           # per_drive_rmmflow: named volumes taken for retained
    'ETAPE_ZREJECT_DIR',             # per_drive_service: refused compressed blocks kept
    'ETAPE_TEST_API_HOLD',           # per_drive_api: every request waits while a file exists
    'ETAPE_TEST_HA_STOP_LEASE',      # per_drive_ha: the lease renewal stops
    'ETAPE_TEST_HA_HOLD_START',      # per_drive_ha: the start held (STARTING)
    'ETAPE_TEST_RELEASE_GRACE',      # per_drive_drain: the release grace
    'ETAPE_TEST_NODE_PACE',          # per_drive_node: the node's timings
)


def enabled(environ=None):
    """The master switch is on: ETAPE_LAB_SWITCHES=1, exactly."""
    environ = os.environ if environ is None else environ
    return environ.get(MASTER) == '1'


def get(name, default=None, environ=None):
    """The value of the lab switch `name`, or `default` when it is not set
    or the master switch is off."""
    if name not in SWITCHES:
        raise KeyError(f'{name} is not a lab switch (per_drive_lab.SWITCHES)')
    environ = os.environ if environ is None else environ
    if not enabled(environ):
        return default
    return environ.get(name, default)


def present(environ=None):
    """{name: value} of the lab switches set in the environment, whatever
    the master switch says (an empty value is not set)."""
    environ = os.environ if environ is None else environ
    return {name: environ[name] for name in SWITCHES if environ.get(name)}


def warnings(environ=None):
    """The WARNING lines the start writes: the switches on (master on), or
    the ones set and ignored (master off); [] when none is set."""
    environ = os.environ if environ is None else environ
    found = present(environ)
    if not found:
        if enabled(environ):
            return [f'ETAPE WARNING: LAB SWITCHES ENABLED ({MASTER}=1), NONE SET']
        return []
    listed = ', '.join(f'{name}={value}' for name, value in sorted(found.items()))
    if enabled(environ):
        return [f'ETAPE WARNING: LAB SWITCHES ACTIVE (lab tests only, never in production): '
                f'{listed}']
    return [f'ETAPE WARNING: LAB SWITCHES IGNORED ({MASTER} is not 1): '
            + ', '.join(sorted(found))]


def describe(environ=None):
    """For the start's JSON line: {'enabled': bool, 'set': {name: value}}."""
    environ = os.environ if environ is None else environ
    return {'enabled': enabled(environ), 'set': present(environ)}
