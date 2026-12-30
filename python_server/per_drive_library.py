"""Design 53a: several libraries behind one ETP2 listener.

Each library is a whole PerDriveStore (its folder, lock, sessions, ledgers,
scratch state, retained set, RMM agent).  The router gives a unit's HELO
the store of its library and the control session (design 44) a view of the
primary library whose library orders reach the library that holds each
volume:

  SCRV (one volume back to scratch)  the volume's library;
  RMMQ/RMMR                          one step outstanding across all the
                                     libraries (the STC runs one at a
                                     time), each result to the library of
                                     its volume;
  AUDT                               the primary library's journal;
  SCRA (design 69)                   the library of the unit it names.

(B5, 01-11: RMM's full list, SCRB/SCRL/SCRE, is retired.)

Design 69: a stand-alone library's scratch catalog is its own authority;
RMM's notices never reach it (CompositeScratch leaves it out),
and its RMM agent is always disabled.

Design 91a (07-11): a server of several z/OS systems.  When the libraries
name systems (91.6), the router binds a HELO by (system, unit): the 0D00 of
two LPARs are two units, of each system's own library (or of the one
stand-alone library they share, 91.15, whose sessions are then keyed by
(system, device)).  Each system has its control view: its 0600 session
(in its first library's catalog, keyed by the system), the scratch notices
and RMM steps of its own libraries only (one step outstanding a system: a
lost step of one never delays another's), SCRA for its own units; the
audit journal is the one of the primary library, each record with its
system.  Without systems everything is as before.
"""
from collections.abc import Mapping
import threading
import time

from per_drive_bounded import NotNow, bounded
from per_drive_protocol import CONTROL_DEVICE, SCRA_NOT_STANDALONE


class _ByName(Mapping):
    def __init__(self, router):
        self._router = router

    def __getitem__(self, name):
        for config, store in self._router.libraries:
            if config.name == name:
                return config, store
        raise KeyError(name)

    def __iter__(self):
        return iter([config.name for config, _ in self._router.libraries])

    def __len__(self):
        return len(self._router.libraries)


class LibraryRouter:
    """[(LibraryConfiguration, PerDriveStore)], the first the primary.

    Design 91a: systems, the SystemConfiguration of each system (91.6); by
    default the systems the libraries name, in their order (none: a server
    of one system, as before)."""

    # Design 103 S5 (HA2_DESIGN 5): an HA server's MNTS admission
    # (per_drive_drain.Admission), which a drain closes; None, no gate.
    admission = None

    # Design 146: the server's cloud tier (per_drive_tier.CloudTier), or None:
    # it could not be made, and nothing is copied nor brought back.
    cloud = None

    def __init__(self, libraries, systems=None):
        if not libraries:
            raise ValueError('A router needs at least one library')
        self.libraries = list(libraries)
        self.primary = self.libraries[0][1]
        if systems is None:
            names = []
            for config, _ in self.libraries:
                for name in getattr(config, 'systems', ()) or ():
                    if name not in names:
                        names.append(name)
            systems = [_System(name) for name in names]
        # name -> SystemConfiguration (or _System), in order
        self.systems = {system.name: system for system in systems}
        self._lock = threading.Lock()
        self._seen = {}             # 91a: name -> the last HELO (time, unit, peer)
        if self.systems:
            unserved = [name for name in self.systems if not self._of(name)]
            if unserved:
                raise ValueError(f'System {unserved[0]} has no library')
            self._control = None
            self._controls = {name: ControlView(self, name) for name in self.systems}
        else:
            self._control = ControlView(self)
            self._controls = {}

    # -- design 91a: the libraries of a system -------------------------------
    def _of(self, system):
        return [(config, store) for config, store in self.libraries
                if system in (getattr(config, 'systems', ()) or ())]

    def libraries_of(self, system):
        """The (config, store) of every library that serves `system`; every
        library when the server names no systems."""
        return self._of(system) if self.systems else list(self.libraries)

    def first_store(self, system):
        """The store of the first library of `system` (its control
        session's catalog), the primary's without systems."""
        if not self.systems:
            return self.primary
        return self._of(system)[0][1]

    def store_for_device(self, device, system=None):
        """The store of the library that has unit `device` (design 91a: of
        `system`, when the server names systems and one is given)."""
        pairs = self.libraries_of(system) if system is not None else self.libraries
        return next((store for config, store in pairs if device in config.policy.devices), None)

    def store_for_volume(self, volume, system=None):
        """The store of the library that has `volume` (design 91a: only if
        that library serves `system`, when one is given)."""
        pairs = self.libraries_of(system) if system is not None else self.libraries
        return next((store for config, store in pairs
                     if config.policy.volumes is not None and volume in config.policy.volumes), None)

    def library_of_volume(self, volume):
        """Design 91a: (config, store) of the library that has `volume` in
        the whole server, or None."""
        return next(((config, store) for config, store in self.libraries
                     if config.policy.volumes is not None and volume in config.policy.volumes),
                    None)

    def route(self, device, system=None):
        """The store a HELO of `device` binds: its library's, the control
        view for 0600, the primary's for a unit of no library (its policy
        refuses it: INELIGIBLE, as one library always did).  Design 91a:
        with systems, of that system (`system` known: DriveService checked
        it): its control view, its unit's library, or its first library for
        a unit of none of its libraries (refused there: INELIGIBLE)."""
        if self.systems:
            if system not in self.systems:
                raise ValueError(f'Unknown system {system!r}')
            if device == CONTROL_DEVICE:
                return self._controls[system]
            return self.store_for_device(device, system) or self.first_store(system)
        if device == CONTROL_DEVICE:
            return self._control
        return self.store_for_device(device) or self.primary

    def control(self, system=None):
        """The control view of `system` (the only one without systems)."""
        return self._controls[system] if self.systems else self._control

    def stores(self):
        return [store for _, store in self.libraries]

    def unit_count(self):
        """P25 C4: the units of every library (the session bound).  Design
        91a: of every system (a shared library's units once a system)."""
        if self.systems:
            return sum(len(config.policy.devices) for name in self.systems
                       for config, _ in self._of(name))
        return sum(len(config.policy.devices) for config, _ in self.libraries)

    def control_count(self):
        """Design 91a: the control sessions, one a system (one without)."""
        return len(self.systems) or 1

    @property
    def serves_standalone(self):
        """Design 69: some library is stand-alone (CAP_STANDALONE is offered
        on every session, and SCRA for any other unit answers 2)."""
        return any(getattr(config, 'standalone', False) for config, _ in self.libraries)

    def serves_standalone_for(self, system):
        """Design 91a: some library of `system` is stand-alone."""
        return any(getattr(config, 'standalone', False)
                   for config, _ in self.libraries_of(system))

    def by_name(self):
        """Design 146.15: {name: (configuration, store)}, always as the
        router has them now."""
        return _ByName(self)

    def replace_config(self, store, config):
        """Design 69: the configuration of `store` after a live change (the
        volumes a stand-alone library registered)."""
        self.libraries = [(config if s is store else c, s) for c, s in self.libraries]

    @property
    def audit(self):
        """The audit journal (the primary library's; design 91a: one for
        every system, each record with its system)."""
        return getattr(self.primary, 'audit', None)

    # -- design 91a: what the API shows of each system -------------------------
    def note_helo(self, system, device, peer=None, when=None):
        """A HELO of `system` was accepted (unit or 0600) from peer."""
        if system is None:
            return
        with self._lock:
            self._seen[system] = {'time': time.time() if when is None else when,
                                  'device': device, 'peer': _peer_text(peer)}

    def seen(self, system):
        with self._lock:
            entry = self._seen.get(system)
            return dict(entry) if entry is not None else None

    def sessions_of(self, system):
        """[(device, volume)] of the live sessions of `system`, the control
        session (0600) included, each once."""
        out, stores = [], []
        for _, store in self.libraries_of(system):
            if any(store is s for s in stores):
                continue
            stores.append(store)
            catalog = getattr(store, 'catalog', None)
            if catalog is None:
                continue
            out.extend((device, volume) for owner, device, volume in catalog.sessions()
                       if owner == system)
        return out

    def control_connected(self, system=None):
        """The control session (0600) of `system` is live (design 91a; the
        primary's catalog without systems, as 74a)."""
        if not self.systems:
            return CONTROL_DEVICE in self.primary.catalog.devices()
        return any(device == CONTROL_DEVICE for device, _ in self.sessions_of(system))


class _System:
    """A system the libraries name when the router is given no
    SystemConfiguration (tests, tools): its name only."""
    sysplex = None
    addresses = ()      # design 91.18: any address

    def __init__(self, name):
        self.name = name


def _peer_text(peer):
    if isinstance(peer, tuple) and len(peer) >= 2:
        return f'{peer[0]}:{peer[1]}'
    return None if peer is None else str(peer)


class ControlView:
    """The control session's store: the primary library's sessions and
    audit journal, the library orders routed by volume.  Design 91a: with
    a system, that system's: its first library's catalog (keyed by the
    system), its libraries' scratch notices, RMM steps and SCRA."""

    def __init__(self, router, system=None):
        self._router = router
        self.system = system
        self.primary = router.first_store(system) if system is not None else router.primary
        self._rmm = None

    def _stores(self):
        if self.system is None:
            return self._router.stores()
        return [store for _, store in self._router.libraries_of(self.system)]

    def open_session(self, device, wait_timeout=0, system=None):
        if self.system is None:
            return self.primary.open_session(device, wait_timeout)
        return self.primary.open_session(device, wait_timeout, system=self.system)

    def disconnect(self, session):
        return self.primary.disconnect(session)

    def begin_session_retirement(self, session):
        return self.primary.begin_session_retirement(session)

    @property
    def audit(self):
        # Design 91a: one journal for every system (the primary library's).
        return getattr(self._router.primary, 'audit', None)

    @property
    def write_pipeline(self):
        return getattr(self.primary, 'write_pipeline', 0)

    @property
    def store_id(self):
        # Design 103: the control session answers the store's identity too.
        return self._router.store_id

    @property
    def scratch(self):
        states = [(store, store.scratch) for store in self._stores()
                  if getattr(store, 'scratch', None) is not None]
        return CompositeScratch(self._router, states) if states else None

    @property
    def rmm(self):
        agents = [(store, store.rmm) for store in self._stores()
                  if getattr(store, 'rmm', None) is not None]
        if not agents:
            return None
        if self._rmm is None or self._rmm.agents != agents:
            self._rmm = CompositeRmm(self._router, agents, self.system)
        return self._rmm

    def retains(self, volume):
        store = self._router.store_for_volume(volume, self.system) or self.primary
        return bounded(store, lambda: store.retains(volume))

    def mounted(self, volume):
        """D98 (#360): the library of volume has it mounted now."""
        store = self._router.store_for_volume(volume, self.system) or self.primary
        return store.mounted(volume)

    def reserve_scratch(self, device, system=None):
        """Design 69, SCRA on the control session: the library of the unit
        named in the request; 2 for a unit of no stand-alone library.
        Design 91a: a unit of this view's system only."""
        store = self._router.store_for_device(device, self.system)
        if store is None or not hasattr(store, 'reserve_scratch'):
            return SCRA_NOT_STANDALONE, None
        if self.system is None:
            return store.reserve_scratch(device)
        return store.reserve_scratch(device, system=self.system)


class CompositeScratch:
    """The scratch states of the library-mode libraries (RMM's), routed by
    volume.  Design 69: a stand-alone library's catalog is left out, so a
    notice from RMM never reaches its volumes (they count as not the
    libraries').  Design 91a: of one system's libraries (a volume of
    another system's is not this system's libraries': 2)."""

    def __init__(self, router, states):
        self._router = router
        self._states = [(store, state) for store, state in states
                        if not getattr(state, 'standalone', False)]

    @property
    def volumes(self):
        names = set()
        for _, state in self._states:
            names |= set(state.volumes)
        return names

    def _of(self, volume):
        return next((of for of in self._states if volume in of[1].volumes), None)

    def released(self, name, rmm_time=None):
        if not self._states:
            return 2
        store, state = self._of(name) or self._states[0]
        return bounded(store, lambda: state.released(name, rmm_time=rmm_time))


class CompositeRmm:
    """Design 91a: system, the system whose libraries' agents these are (a
    result is taken only by an agent of its libraries).  D208: a library
    whose folder does not answer has no step now; the others go on."""

    def __init__(self, router, agents, system=None):
        self._router = router
        self.agents = agents
        self.system = system
        self._lock = threading.Lock()
        self._owner = None
        self._turn = 0

    def _store_of(self, agent):
        return next((store for store, one in self.agents if one is agent), None)

    def _step(self, agent):
        return bounded(self._store_of(agent), agent.next_step)

    def next_step(self):
        """(step id, volume, verb) or None: one step outstanding across
        all the libraries."""
        with self._lock:
            if self._owner is not None:
                if getattr(self._owner, 'outstanding', None) is not None:
                    try:
                        step = self._step(self._owner)
                    except NotNow:
                        return None         # its answer is still to come
                    if step is not None or getattr(self._owner, 'outstanding', None) is not None:
                        return step
                self._owner = None
            count = len(self.agents)
            for k in range(count):
                agent = self.agents[(self._turn + k) % count][1]
                try:
                    step = self._step(agent)
                except NotNow:
                    continue
                if step is not None:
                    self._owner = agent
                    self._turn = (self._turn + k + 1) % count
                    return step
            return None

    def result(self, step, volume, verb, *rest):
        with self._lock:
            if self.system is not None:
                store = self._router.store_for_volume(volume, self.system)
            else:
                store = self._router.store_for_volume(volume)
            agent = getattr(store, 'rmm', None) if store is not None else None
            if agent is None:
                agent = self._owner or self.agents[0][1]
            answer = bounded(self._store_of(agent),
                             lambda: agent.result(step, volume, verb, *rest))
            if agent is self._owner and getattr(agent, 'outstanding', None) is None:
                self._owner = None
            return answer
