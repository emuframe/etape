"""The page of the metrics (design 175.3): GET /metrics of the management API,
in the text format 0.0.4 that Prometheus and those like it read.

FAMILIES has every metric, its type and what it is: no collector can add one
that is not there.  A collector is a function that puts in a Samples what one
part of the server has in its memory.  One that fails loses its own metrics,
never the page: etape_scrape_collector_success says which, and the log says it
once, and once when it is well again.

A collector never opens, lists or asks anything of a folder, and never takes a
lock that somebody has while a folder is read or written: those of the scratch
state, the retained volumes, the RMM agent, the audit journal, the lease and
the drain.  It reads once an object that its owner replaces whole.  And all of
them run in one thread with a bounded wait (per_drive_look), shared by those
that ask at the same time: when they do not end, the answer is still a page,
which says who the server is and etape_metrics_up 0.

The page names no volume, job, data set, unit, address or path: its size is of
the configuration, never of the tapes.

Who has no user of the API reads it with the metrics token, a file that the
owner of the server makes ("metrics" of the configuration).  It is read at the
start and kept in memory, so that the page answers when the folder with the
users does not.  Without a good one the page takes only the credentials of the
API; the server never makes it, changes it nor says what it is.
"""
from collections import Counter
import hmac
import logging
import platform
import re
import threading
import time

from per_drive_awaited import AwaitedLibrary
from per_drive_diskspace import STATES as DISK_STATES
from per_drive_drain import FRESH_STANDBY
from per_drive_lease import STATES as EPOCH_STATES
from per_drive_look import Look
from per_drive_meter import STATUSES
from per_drive_planned import ACTIONS
from per_drive_protocol import VERSION as PROTOCOL
from per_drive_quarantine import last_purge
import per_drive_reading as reading
from per_drive_scratchsupply import evaluate, medium_of, volumes_by_medium
from per_drive_scratchsync import SCRATCH
from per_drive_tierview import STATES as CLOUD_STATES
from per_drive_times import entry_epoch, epoch
from per_drive_tls import CLEAR, REFUSALS, TLS
from per_drive_version import product_version

HEADERS = (('Content-Type', 'text/plain; version=0.0.4; charset=utf-8'),
           ('Cache-Control', 'no-store'))
TOKEN = re.compile('[!-~]{32,512}')
STARTING = 60                       # seconds that the alerts may take to begin
TOKEN_FILE_BYTES = 4096             # what is read of its file: more has no token in it

# Every metric: its type and what it is.  The page has them in this order.
FAMILIES = {
    'etape_build_info': ('gauge', 'What runs: the value is always 1.'),
    'etape_server_info': ('gauge', 'Which server it is: the value is always 1.'),
    'etape_server_start_time_seconds': ('gauge', 'When the server started, in Unix time.'),
    'etape_metrics_up': ('gauge', 'Whether the metrics were collected for this page; with 0 it '
                                  'says only which server it is of.'),
    'etape_metrics_last_success_timestamp_seconds': (
        'gauge', 'When the metrics were last collected, in Unix time.'),
    'etape_ready': ('gauge', 'Whether the server can serve tapes now, as GET /api/v1/ready '
                             'says.'),
    'etape_not_ready': ('gauge', 'Why it cannot: 1 for each reason that is so now.'),
    'etape_server_draining': ('gauge', 'Whether a planned restart, or stop, of the server waits for '
                                       'no volume to be mounted.'),
    'etape_process_cpu_seconds_total': ('counter', 'Processor time of the server.'),
    'etape_process_threads': ('gauge', 'Threads of the server.'),
    'etape_api_errors_total': ('counter', 'Answers of the management API with status 500.'),
    'etape_scrape_collector_success': (
        'gauge', 'Whether that part of the metrics was collected; with 0 the page has none of '
                 'its metrics.'),
    'etape_scrape_collector_duration_seconds': ('gauge', 'How long that part took to collect.'),
    'etape_requests_total': ('counter', 'Requests of z/OS that ended.'),
    'etape_request_failures_total': (
        'counter', 'Requests that ended with a status other than 0, or with no answer (none).'),
    'etape_request_seconds': (
        'histogram', 'Time of a synchronize, an unload or a mount in the server, without the '
                     'network.'),
    'etape_write_seconds_total': ('counter', 'Time of the write requests in the server.'),
    'etape_read_seconds_total': ('counter', 'Time of the read requests in the server.'),
    'etape_mount_requests_total': ('counter', 'Mount requests by the status of their answer.'),
    'etape_mounts_ended_total': (
        'counter', 'Mounts that ended, by an unload of z/OS or with their session.'),
    'etape_mounts_active': ('gauge', 'Volumes mounted now.'),
    'etape_sessions': ('gauge', 'Sessions of z/OS now: units and, with no library, control '
                                'sessions.'),
    'etape_sessions_opened_total': ('counter', 'Sessions that began.'),
    'etape_sessions_ended_total': ('counter', 'Sessions that ended, by why.'),
    'etape_received_bytes_total': ('counter', 'Bytes received of z/OS, as they travel.'),
    'etape_sent_bytes_total': ('counter', 'Bytes sent to z/OS, as they travel.'),
    'etape_written_bytes_total': ('counter', 'Bytes of the tape written, not compressed.'),
    'etape_read_bytes_total': (
        'counter', 'Bytes of the tape read, not compressed, with those read ahead.'),
    'etape_written_blocks_total': ('counter', 'Blocks and tape marks written.'),
    'etape_read_blocks_total': (
        'counter', 'Blocks and tape marks read, with those read ahead.'),
    'etape_mount_verify_seconds': (
        'histogram', 'Time to read a whole image to verify it, of the mounts that had to.'),
    'etape_mount_verify_total': (
        'counter', 'Mounts by how their image was verified: it was read whole, or what was known '
                   'of it was kept.'),
    'etape_mount_verify_bytes_total': ('counter', 'Bytes of the images read to verify them.'),
    'etape_meter_errors_total': ('counter', 'Counts of the server that failed and were lost.'),
    'etape_requests_running': (
        'gauge', 'Requests that run now, and ends of sessions, of a library or of none.'),
    'etape_oldest_request_seconds': (
        'gauge', 'For how long the oldest of them has run; 0 without any.'),
    'etape_listener_accepting': ('gauge', 'Whether the port of the tape units takes connections.'),
    'etape_listener_connections': ('gauge', 'Connections of the port of the tape units now.'),
    'etape_listener_fenced_units': (
        'gauge', 'Units out of use until the server is started again.'),
    'etape_listener_accept_errors_total': ('counter', 'Connections that could not be accepted.'),
    'etape_sessions_limit': ('gauge', 'Sessions that the server takes at most.'),
    'etape_system_control_connected': (
        'gauge', 'Whether the z/OS system has its control session.'),
    'etape_system_last_hello_timestamp_seconds': (
        'gauge', 'When a session of the z/OS system last began, in Unix time.'),
    'etape_system_sessions': (
        'gauge', 'Sessions of the z/OS system now, its control one included, over TLS or in '
                 'clear.'),
    'etape_etp2_tls_handshakes_total': (
        'counter', 'Handshakes of TLS in the port of the tape units that ended well.'),
    'etape_etp2_tls_handshake_failures_total': ('counter', 'Those that failed, by why.'),
    'etape_etp2_tls_refusals_total': (
        'counter', 'Sessions of a z/OS system that were refused for their TLS, by why.'),
    'etape_etp2_tls_certificate_expiry_timestamp_seconds': (
        'gauge', 'When a certificate ends, in Unix time: that of the server, the first to end of '
                 'the client CAs, and the one that each z/OS system showed last.'),
    'etape_library_info': ('gauge', 'What a library is: the value is always 1.'),
    'etape_library_open': (
        'gauge', 'Whether a library is in service: 0 while its folder is missing.'),
    'etape_library_units': ('gauge', 'Units of a library, of every system that it serves.'),
    'etape_library_volumes': ('gauge', 'Volumes of a library.'),
    'etape_library_scratch_volumes': (
        'gauge', 'Volumes that are scratch; of a stand-alone library, those that a mount can '
                 'take now.'),
    'etape_library_scratch_threshold_volumes': (
        'gauge', 'With fewer scratch volumes than this a stand-alone library is low.'),
    'etape_library_retained_volumes': (
        'gauge', 'Volumes that cannot be mounted until somebody looks at them.'),
    'etape_library_retained_oldest_timestamp_seconds': (
        'gauge', 'Since when the oldest of them is retained, in Unix time.'),
    'etape_library_disk_size_bytes': ('gauge', 'Size of the file system of a library.'),
    'etape_library_disk_free_bytes': ('gauge', 'Free space of the file system of a library.'),
    'etape_library_disk_state': ('gauge', 'The state of that space: 1 for the one it has now.'),
    'etape_library_disk_check_timestamp_seconds': (
        'gauge', 'When the folder of a library last said its space, in Unix time.'),
    'etape_library_scratch_refused': (
        'gauge', 'Whether a library takes no new scratch mounts because its disk is too full '
                 '(refuse_scratch_percent).'),
    'etape_library_folder_silent_seconds': (
        'gauge', 'For how long the folder of a library has not answered; 0 while it does.'),
    'etape_library_quarantine_size_bytes': (
        'gauge', 'What the quarantine of a library takes of its disk.'),
    'etape_library_quarantine_folders': (
        'gauge', 'How many images, or orders, are in the quarantine of a library.'),
    'etape_library_quarantine_check_timestamp_seconds': (
        'gauge', 'When the quarantine of a library was last measured, in Unix time.'),
    'etape_library_quarantine_not_purged_folders': (
        'gauge', 'The folders that the last purge of this server could not delete.'),
    'etape_audit_journal_up': ('gauge', 'Whether the audit journal takes records.'),
    'etape_library_rmm_volumes': (
        'gauge', 'Volumes with an order to DFSMSrmm: not confirmed (unverified), to be asked for '
                 '(wanted) or refused (failed).'),
    'etape_library_cloud_state': (
        'gauge', 'The state of the copies of a library: 1 for the one it has now.'),
    'etape_cloud_paused': ('gauge', 'Whether an operator paused the copies to the cloud.'),
    'etape_cloud_queued_volumes': ('gauge', 'Volumes that wait for their copy or their recall.'),
    'etape_image_scrub_volumes_total': (
        'counter', 'Images that the check in the background read, or skipped.'),
    'etape_library_image_mismatch_volumes': (
        'gauge', 'Volumes whose image was not what was written when it was last checked.'),
    'etape_image_scrub_interval_seconds': (
        'gauge', 'After how long the check in the background reads an image again.'),
    'etape_library_image_scrub_unchecked_volumes': (
        'gauge', 'Volumes whose image that check has not read yet.'),
    'etape_library_image_scrub_oldest_timestamp_seconds': (
        'gauge', 'When it read the image that has waited longest since, in Unix time.'),
    'etape_library_image_scrub_reading': ('gauge', 'Whether it reads an image of a library now.'),
    'etape_library_image_scrub_late': (
        'gauge', 'Whether that oldest check is older than twice the interval.'),
    'etape_ha_info': ('gauge', 'Which node this server is: the value is always 1.'),
    'etape_ha_epoch': ('gauge', 'The epoch that this server took.'),
    'etape_ha_state': ('gauge', 'The state of its epoch: 1 for the one it has now.'),
    'etape_ha_permit_remaining_seconds': (
        'gauge', 'For how long it may still write if its lease is not renewed.'),
    'etape_ha_standbys': ('gauge', 'Nodes that would take the epoch.'),
    'etape_ha_lease_renewals_late_total': ('counter', 'Renewals of the lease that took too long.'),
    'etape_ha_lease_renewal_failures_total': ('counter', 'Renewals of the lease that failed.'),
    'etape_certificate_end_timestamp_seconds': (
        'gauge', 'When a certificate that the server uses ends.'),
    'etape_system_clock_difference_seconds': (
        'gauge', 'How far the UTC time of a z/OS system was ahead of the one of this server, the '
                 'last time that it said it.'),
    'etape_alert_active': ('gauge', 'An alert that is active: the value is always 1.'),
    'etape_alerts_sent_total': ('counter', 'Alerts that a destination took.'),
    'etape_alerts_failed_total': ('counter', 'Attempts to send alerts that failed.'),
    'etape_alerts_dropped_total': ('counter', 'Alerts that a destination never got.'),
    'etape_alert_destination_up': ('gauge', 'Whether a destination took the last alerts.'),
}

_ESCAPED = str.maketrans({'\\': r'\\', '"': r'\"', '\n': r'\n'})


class Samples(dict):
    """What was collected: {family: its lines}."""

    def _put(self, family, name, value, labels):
        FAMILIES[family]                    # a KeyError is a fault of its collector
        text = ','.join(f'{key}="{str(label).translate(_ESCAPED)}"'
                        for key, label in labels.items())
        value = str(int(value)) if isinstance(value, int) else repr(float(value))
        self.setdefault(family, []).append(f'{name}{{{text}}} {value}' if text
                                           else f'{name} {value}')

    def add(self, family, value, **labels):
        self._put(family, family, value, labels)

    def flags(self, family, label, values, true, **labels):
        """A sample for each of values: 1 for those in true."""
        for each in values:
            self.add(family, each in true, **labels, **{label: each})

    def histogram(self, family, histogram, **labels):
        """histogram: a per_drive_meter.Histogram."""
        buckets, count, total = histogram.buckets()
        for bound, below in (*buckets, ('+Inf', count)):
            self._put(family, f'{family}_bucket', below, dict(labels, le=bound))
        self._put(family, f'{family}_sum', total, labels)
        self._put(family, f'{family}_count', count, labels)

    def page(self):
        lines = []
        for family, (kind, text) in FAMILIES.items():
            if family in self:
                lines += (f'# HELP {family} {text}', f'# TYPE {family} {kind}', *self[family])
        return ('\n'.join(lines) + '\n').encode('utf-8', 'replace')


# -- the collectors: (the ManagementApi, the Samples) ------------------------------

def _server(api, out):
    reasons = [code for code, _ in api.not_ready()]
    out.add('etape_ready', not reasons)
    out.flags('etape_not_ready', 'reason', api.NOT_READY, reasons)
    planned = api.planned and api.planned.summary()
    out.flags('etape_server_draining', 'action', ACTIONS, (planned['action'],) if planned else ())
    out.add('etape_process_cpu_seconds_total', time.process_time())
    out.add('etape_process_threads', threading.active_count())
    out.add('etape_api_errors_total', api.errors.total)


def _traffic(api, out):
    meters = getattr(api.router, 'meters', None)
    if meters is None:
        return
    out.add('etape_meter_errors_total', meters.errors)
    for system, library, meter in meters.rows():
        of = {'system': system, 'library': library}
        table = meter.table()
        for command, answers in table.items():
            out.add('etape_requests_total', sum(answers.values()), **of, command=command)
        for status in STATUSES[1:]:
            out.add('etape_request_failures_total',
                    sum(answers[status] for answers in table.values()), **of, status=status)
        for status, count in table['MNTS'].items():
            out.add('etape_mount_requests_total', count, **of, status=status)
        for command, times in meter.times.items():
            out.histogram('etape_request_seconds', times, **of, command=command.decode('ascii'))
        out.histogram('etape_mount_verify_seconds', meter.verify, **of)
        for source, count in (('kept', meter.kept), ('read', meter.verify.buckets()[1])):
            out.add('etape_mount_verify_total', count, **of, source=source)
        for how, count in (('unloaded', meter.unloaded), ('session_lost', meter.lost)):
            out.add('etape_mounts_ended_total', count, **of, how=how)
        for reason, count in meter.ended.items():
            out.add('etape_sessions_ended_total', count, **of, reason=reason)
        for family, value in (
                ('etape_write_seconds_total', meter.write_seconds),
                ('etape_read_seconds_total', meter.read_seconds),
                ('etape_mounts_active', meter.mounts),
                ('etape_sessions', meter.sessions),
                ('etape_sessions_opened_total', meter.opened),
                ('etape_received_bytes_total', meter.received),
                ('etape_sent_bytes_total', meter.sent),
                ('etape_written_bytes_total', meter.written),
                ('etape_read_bytes_total', meter.read),
                ('etape_written_blocks_total', meter.blocks_written),
                ('etape_read_blocks_total', meter.blocks_read),
                ('etape_mount_verify_bytes_total', meter.verified)):
            out.add(family, value, **of)


def _listener(api, out):
    listener = api.etp2
    out.add('etape_listener_accepting', api.accepting())
    if listener is None:
        return
    out.add('etape_listener_connections', len(listener.connections))
    out.add('etape_listener_fenced_units', len(listener.quarantined_devices))
    out.add('etape_listener_accept_errors_total', listener.accept_errors)
    out.add('etape_sessions_limit', listener.max_sessions)
    for library, (count, oldest) in listener.running().items():
        out.add('etape_requests_running', count, library=library)
        out.add('etape_oldest_request_seconds', oldest, library=library)


def _systems(api, out):
    """In a server that names no systems, the only one it has has no name."""
    router = api.router
    for system in tuple(router.systems) or (None,):
        out.add('etape_system_control_connected', router.control_connected(system),
                system=system or '')
        seen = router.seen(system)
        if seen is not None:
            out.add('etape_system_last_hello_timestamp_seconds', seen['time'], system=system)
    if getattr(router, 'etp2_tls', None) is not None:
        _etp2_tls(router, router.etp2_tls, out)


def _etp2_tls(router, tls, out):
    """Design 114: only of a server that takes TLS from z/OS."""
    opened = tls.sessions()
    for system in tuple(router.systems):
        for transport in (TLS, CLEAR):
            out.add('etape_system_sessions', opened.get((system, transport), 0), system=system,
                    transport=transport)
    loaded = tls.loaded
    with tls.lock:                              # of its counts: no folder is read with it
        handshakes, failures = tls.handshakes, dict(tls.failures)
        refusals, shown = dict(tls.refusals), dict(tls.certificates)
    out.add('etape_etp2_tls_handshakes_total', handshakes)
    for why, count in failures.items():
        out.add('etape_etp2_tls_handshake_failures_total', count, reason=why)
    for system in tuple(router.systems):
        for why in REFUSALS:
            out.add('etape_etp2_tls_refusals_total', refusals.get((system, why), 0),
                    system=system, reason=why)
    name = 'etape_etp2_tls_certificate_expiry_timestamp_seconds'
    out.add(name, loaded.certificate.not_after, certificate='server', system='')
    out.add(name, min(when for _, when in loaded.authorities), certificate='client_ca', system='')
    for system, one in shown.items():
        out.add(name, one.not_after, certificate='system', system=system)


def _libraries(api, out):
    for config, store in api.router.libraries:
        storage = getattr(store, 'storage', None) or {}
        out.add('etape_library_info', 1, library=config.name, library_id=config.library_id or '',
                drive_type=config.drive_type, standalone=str(bool(config.standalone)).lower(),
                storage=storage.get('kind', ''))
        out.add('etape_library_open', not isinstance(store, AwaitedLibrary), library=config.name)
        out.add('etape_library_units', len(config.policy.devices) * (len(config.systems) or 1),
                library=config.name)


def _volumes(api, out):
    for config, store in api.router.libraries:
        volumes = volumes_by_medium(config)
        for medium, count in volumes.items():
            out.add('etape_library_volumes', count, library=config.name, medium=medium)
        if isinstance(store, AwaitedLibrary):
            continue                            # nobody knows which are scratch
        if config.standalone:
            for medium, entry in evaluate(config, store)['media'].items():
                of = {'library': config.name, 'medium': medium}
                out.add('etape_library_scratch_volumes', entry['scratch'], **of)
                out.add('etape_library_scratch_threshold_volumes', entry['threshold'], **of)
        elif getattr(store, 'scratch', None) is not None:
            scratch = Counter(medium_of(config, volume)
                              for volume, entry in store.scratch.entries.items()
                              if entry['status'] == SCRATCH)
            for medium in volumes:
                out.add('etape_library_scratch_volumes', scratch[medium], library=config.name,
                        medium=medium)


def _retained(api, out):
    for config, store in api.router.libraries:
        monitor = getattr(store, 'retained_monitor', None)
        if monitor is None:
            continue
        entries = monitor.volumes.values()
        out.add('etape_library_retained_volumes', len(entries), library=config.name)
        since = [when for when in map(entry_epoch, entries) if when is not None]
        if since:
            out.add('etape_library_retained_oldest_timestamp_seconds', min(since),
                    library=config.name)


def _disk(api, out):
    monitor = getattr(api.router, 'disk_space', None)
    for config, _ in api.router.libraries if monitor is not None else ():
        found = monitor.reading(config.name)
        if found is None:
            continue
        for family, value in (('etape_library_disk_size_bytes', found['total_bytes']),
                              ('etape_library_disk_free_bytes', found['free_bytes']),
                              ('etape_library_disk_check_timestamp_seconds', found['checked'])):
            if value is not None:
                out.add(family, value, library=config.name)
        out.flags('etape_library_disk_state', 'state', DISK_STATES, (found['state'],),
                  library=config.name)
        out.add('etape_library_scratch_refused', found['refusing_scratch'], library=config.name)
        out.add('etape_library_folder_silent_seconds', monitor.silent(config.name),
                library=config.name)


def _quarantine(api, out):
    monitor = getattr(api.router, 'quarantine', None)
    for config, _ in api.router.libraries:
        found = None if monitor is None else monitor.reading(config.name)
        if found is not None:
            for family, name in (('etape_library_quarantine_size_bytes', 'bytes'),
                                 ('etape_library_quarantine_folders', 'folders'),
                                 ('etape_library_quarantine_check_timestamp_seconds', 'checked')):
                out.add(family, found[name], library=config.name)
        purge = last_purge(config.tape_directory)
        if purge is not None:
            out.add('etape_library_quarantine_not_purged_folders', len(purge['failed']),
                    library=config.name)


def _audit(api, out):
    journal = api.router.audit
    out.add('etape_audit_journal_up', journal is not None and journal.failed is None)


def _rmm(api, out):
    for config, store in api.router.libraries:
        agent = getattr(store, 'rmm', None)
        if agent is not None and agent.enabled:
            for state in ('unverified', 'wanted', 'failed'):
                out.add('etape_library_rmm_volumes', len(getattr(agent, state)),
                        library=config.name, state=state)


def _cloud(api, out):
    tier = api.router.cloud
    if tier is None or tier.settings is None:
        return
    out.add('etape_cloud_paused', tier.paused is not None)
    with tier.cond:                         # of its memory: no folder is asked with it
        queued = {'copy': len(tier.queued(tier.clock())), 'recall': len(tier.recalls.waiting())}
    for kind, count in queued.items():
        out.add('etape_cloud_queued_volumes', count, kind=kind)
    for library in tier.all():
        if tier.serves(library) and library.state is not None:      # None: not judged yet
            out.flags('etape_library_cloud_state', 'state', CLOUD_STATES, (library.state,),
                      library=library.name)


def _scrub(api, out):
    scrub = getattr(api.router, 'scrub', None)
    if scrub is None:
        return
    for result, count in scrub.counts.items():
        out.add('etape_image_scrub_volumes_total', count, result=result)
    out.add('etape_image_scrub_interval_seconds', scrub.days * 86400)
    for config, _ in api.router.libraries:
        seen = scrub.view(config.tape_directory)
        if seen['checked'] is None:             # not in service, or its state is not read
            continue
        for family, value in (
                ('etape_library_image_mismatch_volumes', seen['mismatches']),
                ('etape_library_image_scrub_unchecked_volumes', seen['never_checked']),
                ('etape_library_image_scrub_oldest_timestamp_seconds', epoch(seen['oldest'])),
                ('etape_library_image_scrub_reading', seen['reading'] is not None),
                ('etape_library_image_scrub_late', seen['late'])):
            if value is not None:
                out.add(family, value, library=config.name)


def _ha(api, out):
    if api.ha is None:
        return
    out.add('etape_ha_info', 1, node=api.ha.node)
    lease = api.ha.lease
    if lease is None:
        return
    out.add('etape_ha_epoch', api.ha.epoch)
    out.flags('etape_ha_state', 'state', EPOCH_STATES, (lease.state,))
    out.add('etape_ha_permit_remaining_seconds', max(lease.remaining(), 0))
    out.add('etape_ha_standbys', len(lease.fresh_standbys(FRESH_STANDBY)))
    out.add('etape_ha_lease_renewals_late_total', lease.late)
    out.add('etape_ha_lease_renewal_failures_total', lease.failures)


def _certificates(api, out):
    if api.router.certificates is not None:
        for use, ends in api.router.certificates.ends().items():
            out.add('etape_certificate_end_timestamp_seconds', ends, use=use)


def _clocks(api, out):
    for system in tuple(api.router.systems) or (None,):
        ahead = api.router.clocks.ahead(system)
        if ahead is not None:
            out.add('etape_system_clock_difference_seconds', round(ahead, 1), system=system or '')


def _alerts(api, out):
    """What the alerts of the server give: active(), dicts with alert,
    severity, library and system; destinations(), dicts with name, sent,
    failed, dropped and up."""
    alerts = getattr(api.router, 'alerts', None)
    if alerts is None or alerts.summary()['age'] is None:       # nobody looks
        if time.time() - api.started > STARTING:
            raise RuntimeError('THE ALERTS WERE NOT STARTED')
        if alerts is None:
            return
    labels = ('alert', 'severity', 'library', 'system')
    # A set: two alerts may differ only in what the page does not say.
    for active in sorted({tuple(alert.get(key) or '' for key in labels)
                          for alert in alerts.active()}):
        out.add('etape_alert_active', 1, **dict(zip(labels, active)))
    for destination in alerts.destinations():
        for family, key in (('etape_alerts_sent_total', 'sent'),
                            ('etape_alerts_failed_total', 'failed'),
                            ('etape_alerts_dropped_total', 'dropped'),
                            ('etape_alert_destination_up', 'up')):
            out.add(family, destination[key], destination=destination['name'])


COLLECTORS = (('server', _server), ('traffic', _traffic), ('listener', _listener),
              ('systems', _systems), ('libraries', _libraries), ('volumes', _volumes),
              ('retained', _retained), ('disk', _disk), ('quarantine', _quarantine),
              ('audit', _audit), ('rmm', _rmm), ('cloud', _cloud), ('scrub', _scrub), ('ha', _ha),
              ('certificates', _certificates), ('clocks', _clocks), ('alerts', _alerts))


TOKEN_AGE = 60.0                # seconds between two looks at the file of the token


def _gone(path):
    """Whether that file is known not to be there."""
    try:
        return not reading.present(path)
    except OSError:
        return False


def read_token(path, before=None, said=False):
    """The metrics token of that file, or None, with a line that says why.
    before: the one that it had, which goes on while the file is there and cannot
    be read: these pages are needed most when a folder fails.  said: that line
    was written already."""
    try:
        with reading.open_read(path) as stream:
            data = stream.read(TOKEN_FILE_BYTES)
    except OSError as exc:
        if before is not None and not _gone(path):
            return before
        why = exc.strerror or type(exc).__name__
    else:
        token = data.decode('utf-8-sig', 'replace').strip()
        if TOKEN.fullmatch(token):
            return token
        why = 'it is not one text of 32 to 512 characters without blanks'
    if said:
        return None
    logging.warning('ETAPE WARNING: METRICS TOKEN NOT READ (%s): %s - THE METRICS PAGE TAKES ONLY '
                    'THE CREDENTIALS OF THE API', path, why)
    return None


class Metrics:
    """The page of a ManagementApi."""

    def __init__(self, api, collectors=COLLECTORS, clock=time.time):
        self.api, self.collectors, self.clock = api, collectors, clock
        self._bearer = self._token = self.token = None
        self._bad, self._token_at = False, time.monotonic()
        settings = getattr(api.config, 'metrics', None)
        if settings is not None:
            # Its file may be in a folder that does not answer: the start of
            # the server waits for it WAIT seconds, and it counts when it comes.
            self.token = Look('metrics-token', lambda: self._take(settings.token_file),
                              lambda why: logging.warning(
                                  'ETAPE WARNING: METRICS TOKEN NOT READ YET (%s): %s',
                                  settings.token_file, why))
            self.token.ask()()
        self._product = product_version()
        self._last = None                   # when a collection last ended
        self._failed = set()                # the collectors that did not end well
        self._away = False                  # the last page had no collection
        self._look = Look('metrics', self._collect, self._lost, clock)

    def _take(self, path):
        token = read_token(path, self._token, self._bad)
        self._token, self._bad = token, token is None
        self._bearer = None if token is None else f'Bearer {token}'.encode('ascii')

    def opens(self, authorization):
        """Whether this Authorization header has the metrics token.  Its file
        is read again as it is asked for, by the thread of its look: the token is
        changed with no restart (SEC-11).  Nobody waits for that but who comes
        after a while with none, for the one of before is that old."""
        age = time.monotonic() - self._token_at
        if self.token is not None and age >= TOKEN_AGE:
            self._token_at = time.monotonic()
            read = self.token.ask()
            if age >= 2 * TOKEN_AGE:
                read()
        return (self._bearer is not None and isinstance(authorization, str)
                and hmac.compare_digest(authorization.encode('utf-8', 'replace'), self._bearer))

    def page(self):
        """The bytes of the page, with HEADERS; it always gives one."""
        answer = self._look.ask()()
        if not answer.now:
            out = Samples()
            self._identity(out, False)
            return out.page()
        if self._away:
            self._away = False
            logging.warning('ETAPE: THE METRICS ARE COLLECTED AGAIN')
        return answer.seen

    def _lost(self, why):
        """The Look says it once; why speaks of a disk, and here is none."""
        self._away = True
        logging.warning('ETAPE WARNING: THE METRICS WERE NOT COLLECTED: UNTIL THEY ARE, THE PAGE '
                        'SAYS ONLY WHICH SERVER IT IS OF')

    def _identity(self, out, up):
        router = self.api.router
        out.add('etape_build_info', 1, version=self._product, protocol=PROTOCOL,
                python=platform.python_version())
        out.add('etape_server_info', 1, instance_name=getattr(router, 'instance_name', None) or '',
                store_id=(getattr(router, 'store_id', None) or b'').hex().upper())
        out.add('etape_server_start_time_seconds', self.api.started)
        out.add('etape_metrics_up', up)
        if self._last is not None:
            out.add('etape_metrics_last_success_timestamp_seconds', self._last)

    def _collect(self):
        out = Samples()
        for name, collect in self.collectors:
            part, began = Samples(), time.perf_counter()
            try:
                collect(self.api, part)
            except Exception as exc:
                self._said(name, exc)
            else:
                out.update(part)
                self._said(name)
            out.add('etape_scrape_collector_success', name not in self._failed, collector=name)
            out.add('etape_scrape_collector_duration_seconds', time.perf_counter() - began,
                    collector=name)
        self._last = self.clock()
        self._identity(out, True)
        return out.page()

    def _said(self, name, exc=None):
        """A line when a collector fails and one when it is well again."""
        if exc is not None and name not in self._failed:
            self._failed.add(name)
            logging.warning('ETAPE WARNING: METRICS OF "%s" NOT COLLECTED: THE PAGE HAS NONE OF '
                            'THEM', name, exc_info=exc)
        elif exc is None and name in self._failed:
            self._failed.discard(name)
            logging.warning('ETAPE: METRICS OF "%s" COLLECTED AGAIN', name)
