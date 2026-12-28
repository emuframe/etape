"""Design 146.4: what the bucket says of a copy, and of a library, so that a
library can be built again from the bucket alone.

An object of either kind is canonical JSON, {"manifest" or "library": the
fields, "sha256": the SHA-256 of the fields' canonical JSON}.

The manifest of a copy, written the last, once its image is verified:

  schema      1
  store       the store identity (per_drive_storeid), 32 hex digits
  library     the library's name
  volume      the VOLSER
  generation  of the copy, as in its key
  image       {sha256, size, records}: the ledger's evidence without its name
  key         the image's object
  version_id  the image's version in a bucket with versions, or null
  checksum    what the store said of the image's sum once it was whole
              (S3Client.head), or null
  part_size   bytes of each part of it but the last
  media       the cartridge: CST, ECCST, HPCT or EHPCT
  drive_type  3480, 3490E or 3590
  labels      its first label group (per_drive_scratchsync.first_labels), or
              null
  at          when, UTC
  host        the machine that wrote it
  version     of the product
  folder      the library's folder there, or null: with the machine, whose copy
              it is.  Two servers with one store identity (a folder restored
              for a trial) write in the same place

library.json, written again when library_content() is no longer the same:

  schema, store, library, at, host, version: as above
  configuration  the library's entry of the configuration file
                 (library_entry); no other key is taken, so nothing secret
                 goes in it
  scratch        its scratch state, or its stand-alone catalog: {volume:
                 entry}, as etape-state/.etape-scratch.json has it; null when
                 it could not be read

parse() and parse_library() take only what build() and build_library() make:
ManifestError on anything else.
"""
import hashlib
import json
import re
import socket

import per_drive_s3 as s3
from per_drive_durability import canonical
from per_drive_policy import CARTRIDGE, DRIVE_MEDIA, MEDIA_NAME
from per_drive_times import epoch, utc_stamp
from per_drive_version import product_version

SCHEMA = 1
MANIFEST_LIMIT = 1 << 20                # bytes of an object that is read
LIBRARY_LIMIT = 64 << 20
IMAGE = ('sha256', 'size', 'records')
WRITER = {'schema': int, 'store': str, 'library': str, 'at': str, 'host': str, 'version': str}
MANIFEST = dict(WRITER, volume=str, generation=int, image=dict, key=str,
                version_id=(str, type(None)), checksum=(str, type(None)), part_size=int,
                media=str, drive_type=str, labels=(str, type(None)), folder=(str, type(None)))
LIBRARY = dict(WRITER, configuration=dict, scratch=(dict, type(None)))
# The documented keys of a library in the configuration file.
ENTRY = frozenset(('name', 'library_id', 'drive_type', 'tape_directory', 'devices', 'volumes',
                   'media', 'capacity', 'capacity_bytes', 'capacity_mode', 'require_vol1',
                   'max_block', 'standalone', 'systems', 'scratch_threshold', 'storage',
                   'disk_space', 'cloud'))

_STORE = re.compile('[0-9A-F]{32}')
_VOLUME = re.compile('[A-Z0-9]{6}')
_SHA256 = re.compile('[0-9a-f]{64}')
_LABELS = re.compile('(?:[0-9a-f]{2})+')


class ManifestError(ValueError):
    """Not an object that this module makes."""


def _host():
    name = ''.join(c if 33 <= ord(c) <= 126 else '-' for c in socket.gethostname())
    return name[:255] or 'unknown'


def _writer(store_id, library, at, host, version):
    return {'schema': SCHEMA, 'store': store_id.hex().upper() if isinstance(store_id, bytes)
            else store_id, 'library': library, 'at': at or utc_stamp(), 'host': host or _host(),
            'version': version or product_version()}


def _encode(name, fields):
    return canonical({name: fields, 'sha256': hashlib.sha256(canonical(fields)).hexdigest()})


def _unique(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError('a key twice')
    return found


def _decode(data, name, wanted, limit):
    if len(data) > limit:
        raise ManifestError(f'more than {limit} bytes')
    try:
        body = json.loads(data, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        body = None
    if not isinstance(body, dict) or set(body) != {name, 'sha256'}:
        raise ManifestError(f'it is not a {name} of ETAPE')
    fields = body[name]
    try:
        same = hashlib.sha256(canonical(fields)).hexdigest() == body['sha256']
    except (ValueError, TypeError, RecursionError):
        same = False
    if not same:
        raise ManifestError('its sum does not match')
    _check(fields, wanted)
    return fields


def _check(fields, wanted):
    """The fields that both kinds have, and that there is no other."""
    if not isinstance(fields, dict) or type(fields.get('schema')) is not int:
        raise ManifestError('it has no schema')
    if fields['schema'] != SCHEMA:
        raise ManifestError(f'schema {fields["schema"]}, not {SCHEMA}: another version of the '
                            'product wrote it')
    if set(fields) != set(wanted) or any(
            not isinstance(fields[name], kind) or isinstance(fields[name], bool)
            for name, kind in wanted.items()):
        raise ManifestError('its fields are not those of schema 1')
    if not _STORE.fullmatch(fields['store']):
        raise ManifestError('its store identity is not 32 hex digits')
    if epoch(fields['at']) is None or not fields['at'].endswith('Z'):
        raise ManifestError('its time is not a UTC time')
    if not fields['host'] or not fields['library']:
        raise ManifestError('it names no machine or no library')


def _check_manifest(fields):
    _check(fields, MANIFEST)
    image = fields['image']
    if (set(image) != set(IMAGE) or not isinstance(image['sha256'], str)
            or not _SHA256.fullmatch(image['sha256'])
            or any(type(image[name]) is not int or image[name] < 0 for name in IMAGE[1:])):
        raise ManifestError('its image is not {sha256, size, records}')
    if not _VOLUME.fullmatch(fields['volume']):
        raise ManifestError('its volume is not a VOLSER')
    if fields['generation'] < 1 or fields['part_size'] < 1:
        raise ManifestError('its generation or its part size is not a positive number')
    if (fields['drive_type'] not in DRIVE_MEDIA
            or MEDIA_NAME.get(fields['media']) not in DRIVE_MEDIA[fields['drive_type']]):
        raise ManifestError(f'a {fields["media"]} cartridge is not of a {fields["drive_type"]}')
    if fields['labels'] is not None and not _LABELS.fullmatch(fields['labels']):
        raise ManifestError('its labels are not hexadecimal')


def _same_object(fields, prefix, key):
    """That a manifest is the one of its own key, and names its own image."""
    for kind, name in (('manifest', key), ('image', fields['key'])):
        found = s3.parse(prefix, name)
        if (found is None or found.kind != kind
                or (found.store_id, found.library, found.volume, found.generation, found.sha256)
                != (fields['store'], fields['library'], fields['volume'], fields['generation'],
                    fields['image']['sha256'])):
            raise ManifestError(f'it does not agree with the key of its {kind}')


def build(store_id, library, volume, generation, image, key, part_size, media, drive_type, labels,
          *, version_id=None, checksum=None, at=None, host=None, version=None, folder=None):
    """The bytes of a copy's manifest.  store_id: the 16 bytes, or their hex;
    image: the ledger's evidence (its name is left out); media: the
    library's policy.media_for(volume); at, host, version: now, this machine
    and this product; folder: where the library is."""
    fields = dict(_writer(store_id, library, at, host, version), volume=volume,
                  generation=generation, image={name: image[name] for name in IMAGE}, key=key,
                  version_id=version_id, checksum=checksum, part_size=part_size, media=media,
                  drive_type=drive_type, labels=labels, folder=folder)
    _check_manifest(fields)
    return _encode('manifest', fields)


def parse(data, prefix=None, key=None):
    """The fields of a manifest.  With the prefix and the key it was read
    from, that it says what its key says, too."""
    fields = _decode(data, 'manifest', MANIFEST, MANIFEST_LIMIT)
    _check_manifest(fields)
    if key is not None:
        _same_object(fields, prefix, key)
    return fields


def library_entry(config):
    """A LibraryConfiguration as an entry of the configuration file, with
    what its tapes need: its units, its volumes and their cartridges.  The
    settings of the whole server are not in it."""
    policy = config.policy
    entry = {'name': config.name, 'drive_type': config.drive_type,
             'tape_directory': str(config.tape_directory),
             'devices': [f'{device:04X}' for device in sorted(policy.devices)],
             'volumes': sorted(policy.volumes or ()),
             'capacity': {medium: policy.media_capacity(CARTRIDGE[medium])
                          for medium in DRIVE_MEDIA[config.drive_type]},
             'capacity_mode': policy.capacity_mode, 'require_vol1': policy.require_vol1,
             'max_block': policy.max_block, 'standalone': config.standalone,
             'media': {name: sorted(volumes) for name, volumes in
                       (('ECCST', config.eccst_volumes), ('EHPCT', config.ehpct_volumes))
                       if volumes}}
    if config.library_id is not None:
        entry['library_id'] = config.library_id
    if config.systems:
        entry['systems'] = list(config.systems)
    if config.scratch_threshold:
        entry['scratch_threshold'] = dict(config.scratch_threshold)
    if config.storage is not None:
        entry['storage'] = config.storage
    if config.cloud is not None:
        evict = config.cloud.evict
        entry['cloud'] = dict(vars(config.cloud), evict=None if evict is None else dict(vars(evict)))
    return entry


def _check_library(fields):
    _check(fields, LIBRARY)
    entry, scratch = fields['configuration'], fields['scratch']
    if entry.get('name') != fields['library']:
        raise ManifestError('its configuration is of another library')
    unknown = sorted(set(entry) - ENTRY)
    if unknown:
        raise ManifestError(f'its configuration has a key that is not of a library: {unknown[0]}')
    if scratch is not None and not all(_VOLUME.fullmatch(volume) and isinstance(state, dict)
                                       for volume, state in scratch.items()):
        raise ManifestError('its scratch state is not {volume: entry}')


def build_library(store_id, entry, scratch, *, at=None, host=None, version=None):
    """The bytes of a library's library.json.  entry: library_entry(), or the
    configuration file's own; scratch: ScratchState.snapshot(), or None."""
    fields = dict(_writer(store_id, entry.get('name'), at, host, version),
                  configuration=entry, scratch=scratch)
    _check_library(fields)
    return _encode('library', fields)


def parse_library(data, prefix=None, key=None):
    """The fields of a library.json; prefix and key, as parse()'s."""
    fields = _decode(data, 'library', LIBRARY, LIBRARY_LIMIT)
    _check_library(fields)
    if key is not None and s3.library_key(prefix, fields['store'], fields['library']) != key:
        raise ManifestError('it does not agree with its key')
    return fields


def library_content(data):
    """What a library.json says, without when nor who wrote it: two that
    give the same say the same."""
    fields = parse_library(data)
    return canonical([fields['store'], fields['configuration'], fields['scratch']])
