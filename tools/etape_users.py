"""Design 76 (76.3, 76.6): the users of the management API, on the server's
own machine.  It works on the file (etape-state/admin/etape-users.db of the
primary library), not through the API: it makes the first user and it is
the way back in (emergency access).  Every change goes to the admin journal
with the operating-system user that made it.

    python tools/etape_users.py --config FILE list
    python tools/etape_users.py --config FILE add NAME --role admin-seguridad [--role ...]
                                                   [--password-stdin]
    python tools/etape_users.py --config FILE roles NAME --role consulta [--role ...]
    python tools/etape_users.py --config FILE passwd NAME [--password-stdin]
    python tools/etape_users.py --config FILE disable NAME | enable NAME | unlock NAME
    python tools/etape_users.py --config FILE key NAME --file PATH   a new service key, to PATH
    python tools/etape_users.py --config FILE revoke-keys NAME

FILE is the server's configuration; without --config, the variable
ETAPE_CONFIG names it (the container image sets it); with neither, the
tool says so and ends (exit status 2), as when the file cannot be read.

Run as root on a POSIX installation whose data belong to another user
(the systemd service's account), what it makes (the users database and
its journals, the admin journal, a key file) is given to the owner of the
folder it is in, so that the server can still write them.

The password is asked twice without echo (or one line on stdin with
--password-stdin); it is never printed nor kept.  The first `add` turns the
API from its single token to users (76.6): the tools that read the token
file keep working once `key` writes a service key there.
Roles: consulta, operador, admin-librerias, admin-seguridad, auditor.

Design 103 (S3, HA2_DESIGN 1.5): with "ha" in the configuration the tool
is refused while the newest epoch of the lease is not RELEASED (stop the
server first); otherwise it runs inside an epoch of its own (how "tool"),
released at its end, and the database is in rollback-journal mode.
"""
import argparse
import getpass
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'python_server'))

from per_drive_api import USERS_FILE, AdminJournal, users_journal_mode  # noqa: E402
from per_drive_config import load_server_configuration  # noqa: E402
from per_drive_ha import HaRefused, tool_epoch  # noqa: E402
from per_drive_layout import state_dir  # noqa: E402
from per_drive_users import ROLES, AuthError, UserStore  # noqa: E402


def password(args):
    if args.password_stdin:
        return sys.stdin.readline().rstrip('\r\n')
    first = getpass.getpass('Password: ')
    if getpass.getpass('Again: ') != first:
        raise AuthError(400, 'The two passwords are not the same')
    return first


def write_secret(path, text):
    """The key to `path`, replaced at once (never half written).  D132
    (#406): 0600 on POSIX, made so before a byte is written."""
    path = Path(path)
    temporary = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w', encoding='ascii') as stream:
        if os.name != 'nt':
            os.fchmod(stream.fileno(), 0o600)       # whatever the umask
        stream.write(text + '\n')
    os.replace(temporary, path)


def tool_owner(folder, euid=None):
    """(uid, gid) of `folder` when this tool runs as root and the folder is
    another user's (a systemd installation runs the server as its own
    account): what the tool makes there is given to that owner.  None when
    not POSIX, not root, the folder is root's or cannot be read."""
    if euid is None:
        if os.name == 'nt' or not hasattr(os, 'geteuid'):
            return None
        euid = os.geteuid()
    if euid != 0:
        return None
    try:
        info = os.stat(folder)
    except OSError:
        return None
    if info.st_uid == 0:
        return None
    return info.st_uid, info.st_gid


def give_back(owner, roots, paths=(), maker=0, chown=None):
    """Every file and folder under `roots` (and each of `paths`) that
    `maker` (root) owns, given to `owner`: the users database, its
    journals, the admin journal, the key file.  A path that went away is
    skipped.  The names given back."""
    if owner is None:
        return []
    chown = chown or (lambda path, uid, gid: os.chown(path, uid, gid, follow_symlinks=False))
    found = []
    for root in roots:
        root = Path(root)
        if not root.exists():
            continue
        found.append(root)
        for folder, folders, files in os.walk(root):
            found += [Path(folder) / name for name in folders + files]
    found += [Path(p) for p in paths]
    given = []
    for path in found:
        try:
            info = os.lstat(path)
        except OSError:
            continue
        if info.st_uid == maker and (info.st_uid, info.st_gid) != tuple(owner):
            chown(str(path), *owner)
            given.append(path)
    return given


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    # REV7 P2-3: no default file.  The container image sets
    # ETAPE_CONFIG=/data/etape.json (docker/Dockerfile).
    parser.add_argument('--config', default=os.environ.get('ETAPE_CONFIG') or None,
                        help='the server\'s configuration file (default: ETAPE_CONFIG)')
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('list')
    for name in ('add', 'roles'):
        one = sub.add_parser(name)
        one.add_argument('name')
        one.add_argument('--role', action='append', required=True, choices=sorted(ROLES))
        if name == 'add':
            one.add_argument('--password-stdin', action='store_true')
    one = sub.add_parser('passwd')
    one.add_argument('name')
    one.add_argument('--password-stdin', action='store_true')
    for name in ('disable', 'enable', 'unlock', 'revoke-keys'):
        sub.add_parser(name).add_argument('name')
    one = sub.add_parser('key')
    one.add_argument('name')
    one.add_argument('--file', required=True, help='where the new service key is written')
    args = parser.parse_args(argv)
    if not args.config:
        print('etape_users: no configuration: give --config FILE (the server\'s configuration) '
              'or set ETAPE_CONFIG', file=sys.stderr)
        return 2
    try:
        config = load_server_configuration(Path(args.config))
    except (OSError, ValueError) as exc:
        detail = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        print(f'etape_users: {args.config}: the configuration cannot be read '
              f'({exc.__class__.__name__}: {detail})', file=sys.stderr)
        return 2
    primary = config.primary.tape_directory
    owner = tool_owner(primary)
    key_file = Path(args.file) if args.action == 'key' else None
    # D132 (#406): the database, its journals and the admin journal it
    # makes are the owner's only (given back at the end: main runs in tests).
    previous = os.umask(0o077) if os.name != 'nt' else None
    try:
        try:
            with tool_epoch(config):
                return run(args, config)
        except HaRefused as exc:
            print(f'refused: {exc}', file=sys.stderr)
            return 1
    finally:
        if previous is not None:
            os.umask(previous)
        # REV7 P3-8: as root, what it made goes to the data's owner.
        give_back(owner, [state_dir(primary)])
        if key_file is not None:
            give_back(tool_owner(key_file.parent), [], [key_file])


def run(args, config):
    primary = config.primary.tape_directory
    store = UserStore(state_dir(primary) / 'admin' / USERS_FILE,
                      journal_mode=users_journal_mode(config))
    journal = AdminJournal(primary)
    who = f'cli-{getpass.getuser()}'[:32]
    try:
        if args.action == 'list':
            for user in store.users():
                print(f"{user['name']:<32} {'active' if user['active'] else 'INACTIVE':<8} "
                      f"{'LOCKED ' if user['locked'] else ''}{','.join(user['roles'])}"
                      f"{'  keys ' + str(user['keys']) if user['keys'] else ''}")
            return 0
        first = not store.has_users()
        request = {'name': args.name}
        if args.action == 'add':
            store.create_user(args.name, password(args), args.role)
            request['roles'] = sorted(args.role)
        elif args.action == 'roles':
            store.set_roles(args.name, args.role)
            request['roles'] = sorted(args.role)
        elif args.action == 'passwd':
            store.set_password(args.name, password(args))
        elif args.action in ('disable', 'enable'):
            store.set_active(args.name, args.action == 'enable')
        elif args.action == 'unlock':
            store.unlock(args.name)
        elif args.action == 'revoke-keys':
            store.revoke_keys(args.name)
        elif args.action == 'key':
            write_secret(args.file, store.create_key(args.name))
            request['file'] = str(args.file)
        journal.record(dict(operator=who, client='local', method='CLI',
                            path=f'etape_users {args.action}', request=request, status=200,
                            result={'done': args.action}))
        print(f'{args.action} {args.name}: done')
        if first and args.action == 'add':
            print('The API now asks for users (design 76.6): its single token no longer works. '
                  'Give the tools a service key: etape_users.py --config FILE key NAME '
                  '--file <token file>.')
        return 0
    except AuthError as exc:
        print(f'refused: {exc.message}', file=sys.stderr)
        return 1
    finally:
        store.close()


if __name__ == '__main__':
    raise SystemExit(main())
