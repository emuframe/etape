"""The old months of the audit and of the changes journal: how much there is,
compress them, prove them.

Both journals grow for ever, and how long they are kept, and where, is of each
site to decide: the server never archives nor deletes a month by itself.  This
is the order to do it, on the server's own machine and with the server running.

    python tools/etape_journals.py --config FILE list
    python tools/etape_journals.py --config FILE archive --older-than N
                                   [--journal audit|changes|both] [--dry-run]
                                   [--remove-originals]
    python tools/etape_journals.py --config FILE verify

archive takes the months before the last N whole ones: it compresses each file
beside it (.gz) and leaves a seal (.seal) with what it had, which keeps the
chain of the audit proved.  The API, the web, per_drive_audit.py and this tool
go on reading an archived month as before.  The file itself stays, unless
--remove-originals says so: it then goes once its .gz has been read again and
compared.  Nothing else is deleted, ever.  The .gz may then be taken somewhere
else; its seal has to stay.  An order that was cut is given again: what it did
is kept.  A month that does not follow the one before it, or whose file is not
what it was when it was archived, is refused, and nothing of it is touched.

FILE is the server's configuration; without --config, the variable
ETAPE_CONFIG names it.  Each order of archive is two lines of the changes
journal, with the operating-system user that gave it: before anything is
touched (when it cannot be written, nothing is done) and when it ends.  With
"ha" in the configuration the tool is refused while a server has the store
(HA2_DESIGN 1.5), as the other tools that write in it.  It ends with 0; 1 when
something that was asked for was not done, or a month is not what its seal says;
2, no configuration.
"""
import argparse
import getpass
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'python_server'))

import per_drive_archive as archive  # noqa: E402
import per_drive_audit as audit  # noqa: E402
from per_drive_api import CHANGES, AdminJournal  # noqa: E402
from per_drive_config import _read, library_names, load_server_configuration  # noqa: E402
from per_drive_fileowner import give_back, tool_owner, why_not  # noqa: E402
from per_drive_ha import HaRefused, tool_epoch  # noqa: E402
from per_drive_layout import state_dir  # noqa: E402
import per_drive_reading as reading  # noqa: E402

NAMES = ('audit', 'changes')


def journals_of(primary, which='both'):
    """[(name, its folder, its kind)]."""
    kinds = {'audit': ('audit', audit.JOURNAL), 'changes': ('admin', CHANGES)}
    return [(name, state_dir(primary) / kinds[name][0], kinds[name][1])
            for name in NAMES if which in (name, 'both')]


def size(path):
    """In MB."""
    found = reading.stat(path)
    return '-' if found is None else f'{found.st_size / 1e6:.1f}'


def show(primary):
    print(f'{"JOURNAL":<8} {"FILE":<32} {"MB":>9} {"ARCHIVE MB":>10}  STATE')
    for name, folder, kind in journals_of(primary):
        for source in archive.sources(folder, kind):
            packed = source.path.with_name(source.path.name + archive.GZ)
            print(f'{name:<8} {source.path.name:<32} {size(source.path):>9} {size(packed):>10}  '
                  f'{archive.state_of(source)}')
    return 0


def order(args, config, owner=None):
    primary, before = config.primary.tape_directory, archive.month_before(args.older_than)
    who, done, refused = f'cli-{getpass.getuser()}'[:32], [], []
    chosen = journals_of(primary, args.journal)
    if args.dry_run:
        for name, folder, kind in chosen:
            for source in archive.candidates(folder, kind, before):
                print(f'{name}: {source.path.name} ({size(source.path)} MB)')
        print(f'Nothing was done: these are the months before {before[:4]}-{before[4:]}')
        return 0
    journal = AdminJournal(primary)
    entry = dict(operator=who, client='local', method='CLI', path='etape_journals archive',
                 request={'older_than': args.older_than, 'journal': args.journal,
                          'remove_originals': args.remove_originals})
    try:
        journal.record(dict(entry, status=200, result={'archive': 'begun'}))
    except OSError as exc:
        print(f'etape_journals: nothing was done: the changes journal cannot be written '
              f'({why_not(exc)})', file=sys.stderr)
        return 1
    finally:
        give_back(owner, [journal.folder])      # the server writes in it meanwhile
    how, failed = 'interrupted', None
    try:
        for name, folder, kind in chosen:
            for each in archive.archive(folder, kind, before, who, remove=args.remove_originals,
                                        owner=owner):
                (refused if each.outcome == 'refused' else done).append(each)
                print(f'{name}: {each.name}: ' + (
                    f'REFUSED: {each.why}' if each.outcome == 'refused' else
                    f'{"archived" if each.outcome == "archived" else "archived already"}, '
                    f'{each.size / 1e6:.1f} MB in {each.gz_size / 1e6:.1f}'
                    + (', its file removed' if each.removed else
                       f'; {each.why}' if each.why else '')), flush=True)
        how = 'whole'
    except OSError as exc:
        how, failed = 'failed', str(exc)
    except KeyboardInterrupt:
        failed = 'it was interrupted'
    finally:                                    # whatever it was, what it did is told
        result = {'archive': how,
                  'archived': [each.name for each in done if each.outcome == 'archived'],
                  'removed': [each.name for each in done if each.removed],
                  'refused': {each.name: each.why for each in refused}}
        if failed:
            result['error'] = failed
        noted = note_end(journal, dict(entry, status=200 if how == 'whole' else 500, result=result))
    if failed:
        print(f'etape_journals: it stopped: {failed}.  What was done stays: give the order again',
              file=sys.stderr)
    elif not done and not refused:
        print(f'There is no month before {before[:4]}-{before[4:]} to archive')
    left = args.remove_originals and any(not each.removed for each in done)
    return 1 if failed or refused or left or not noted else 0


def note_end(journal, entry):
    """Whether the line of how an order ended is in the changes journal."""
    try:
        journal.record(entry)
    except OSError as exc:
        print('etape_journals: the changes journal could not be written: it says that the order '
              f'began, and not what it did, which is above ({why_not(exc)})', file=sys.stderr)
        return False
    return True


def verify(primary):
    wrong = 0
    for name, folder, kind in journals_of(primary):
        for source in archive.sources(folder, kind):
            if archive.state_of(source) in ('file', 'away'):
                continue                        # nothing of it to compare here
            try:
                print(f'{name}: {source.path.name}: {archive.prove(source, kind)}')
            except ValueError as exc:
                wrong += 1
                print(f'{name}: {source.path.name}: BROKEN: {exc}')
    try:
        count, away = audit.checked(primary)
        print(f'audit: {count} records, chain OK' + (
            f'; {sum(away.values())} of them by the seals of months that are not here: '
            f'{", ".join(sorted(away))}' if away else ''))
    except ValueError as exc:
        wrong += 1
        print(f'audit: BROKEN: {exc}')
    return 1 if wrong else 0


def months(text):
    if not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError('a number of months, 1 or more')
    return int(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--config', default=os.environ.get('ETAPE_CONFIG') or None,
                        help='the server\'s configuration file (default: ETAPE_CONFIG)')
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('list', help='the files of both journals, and what is archived')
    one = sub.add_parser('archive', help='compress and seal the old months')
    one.add_argument('--older-than', type=months, required=True, metavar='N',
                     help='the whole months that stay as they are, besides this one')
    one.add_argument('--journal', choices=(*NAMES, 'both'), default='both')
    one.add_argument('--dry-run', action='store_true', help='only say which months')
    one.add_argument('--remove-originals', action='store_true',
                     help='remove each file once its archive is proved')
    sub.add_parser('verify', help='prove the chain of the audit and every archive')
    args = parser.parse_args(argv)
    if not args.config:
        print('etape_journals: no configuration: give --config FILE (the server\'s configuration) '
              'or set ETAPE_CONFIG', file=sys.stderr)
        return 2
    try:
        config = load_server_configuration(
            Path(args.config), missing=library_names(_read(Path(args.config)))[1:])
    except (OSError, ValueError) as exc:
        print(f'etape_journals: {args.config}: the configuration cannot be read '
              f'({why_not(exc)})', file=sys.stderr)
        return 2
    primary = config.primary.tape_directory
    try:
        if args.action == 'list':
            return show(primary)
        if args.action == 'verify':
            return verify(primary)
    except OSError as exc:
        print(f'etape_journals: {exc}', file=sys.stderr)
        return 1
    # As etape_users.py: what it makes is the owner's of the data, and only its own.
    owner = tool_owner(primary)
    previous = os.umask(0o077) if os.name != 'nt' else None
    try:
        with tool_epoch(config):
            return order(args, config, owner)
    except HaRefused as exc:
        print(f'refused: {exc}', file=sys.stderr)
        return 1
    finally:
        if previous is not None:
            os.umask(previous)
        give_back(owner, [state_dir(primary)])


if __name__ == '__main__':
    raise SystemExit(main())
