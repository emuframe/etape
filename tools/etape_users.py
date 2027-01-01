"""The users of the management API, on the server's own machine.

Design 76 (76.3, 76.6).  It works on the file (etape-state/admin/etape-users.db
of the primary library), not through the API: it makes the first user and it is
the way back in (emergency access).  Every change goes to the admin journal
with the operating-system user that made it.

    python tools/etape_users.py --config FILE list
    python tools/etape_users.py --config FILE add NAME --role admin-seguridad [--role ...]
                                                   [--own] [--password-stdin]
    python tools/etape_users.py --config FILE roles NAME --role consulta [--role ...]
    python tools/etape_users.py --config FILE passwd NAME [--own] [--password-stdin]
    python tools/etape_users.py --config FILE disable NAME | enable NAME | unlock NAME
    python tools/etape_users.py --config FILE key NAME --file PATH [--replace HOURS]
                                                   a new service key, to PATH
    python tools/etape_users.py --config FILE keys NAME       its keys and their last use
    python tools/etape_users.py --config FILE revoke-key NAME ID     one of them alone
    python tools/etape_users.py --config FILE revoke-keys NAME       all of them

FILE is the server's configuration; without --config, the variable
ETAPE_CONFIG names it (the container image sets it); with neither, the
tool says so and ends (exit status 2), as when the file cannot be read.

Run as root on a POSIX installation whose data belong to another user
(the systemd service's account), what it makes (the users database and
its journals, the admin journal, a key file) is given to the owner of the
folder it is in, so that the server can still write them.

The password is asked twice without echo (or one line on stdin with
--password-stdin); it is never printed nor kept.  Design 182: its user has to
change it at the first entrance, for it is known to who typed it; --own says
that they are the same person.  A new one ends the keys that the user made for
itself, as that of the API does; those of `key` go on.  The rules of the
passwords are those of the configuration ("security").

The first `add` turns the API from its single token to users (76.6): the tools
that read the token file keep working once `key` writes a service key there.
With --replace, the keys that `key` made before for that user end in so many
hours (0: now), time to give the new one to whoever has a copy of the old one.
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
from per_drive_config import _read, library_names, load_server_configuration  # noqa: E402
import per_drive_fence as fence  # noqa: E402
from per_drive_ha import HaRefused, tool_epoch  # noqa: E402
from per_drive_layout import state_dir  # noqa: E402
from per_drive_fileowner import give_back, tool_owner, why_not  # noqa: E402
from per_drive_users import (KEY_OVERLAP_MAX, ROLES, AuthError, DatabaseDamaged,  # noqa: E402
                              UserStore)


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
        fence.restrict(stream.fileno(), name=path)      # whatever the umask
        stream.write(text + '\n')
    os.replace(temporary, path)


def hours(text):
    """How long two keys of a tool live together."""
    value = int(text)
    if not 0 <= value <= KEY_OVERLAP_MAX:
        raise argparse.ArgumentTypeError(f'0 to {KEY_OVERLAP_MAX} hours')
    return value


def some(count, one, many):
    return f'{count} {one if count == 1 else many}'


def new_key(store, args):
    """SEC-11: the new key in its file, and only then an end for the ones that
    there were.  (what is said, what is journalled)."""
    key = store.create_key(args.name)
    before = [row for row in store.keys_of(args.name) if row['name'] is None
              and not row['expired'] and row['id'] != store.key_id(key)]
    try:
        write_secret(args.file, key)
    except OSError as exc:
        store.revoke_key(args.name, store.key_id(key))      # nobody has it
        raise AuthError(500, f'{args.file}: the key was not written ({why_not(exc)}); those of '
                             'before go on') from exc
    if args.replace is None:
        said = (some(len(before), 'key that was before goes on', 'keys that were before go on')
                + ': "keys" shows them, "revoke-key" ends one') if before else ''
        return said, {}
    ended = store.end_tool_keys(args.name, args.replace, but=key)
    if args.replace:
        return (some(ended, 'key that was before ends', 'keys that were before end')
                + f' in {some(args.replace, "hour", "hours")}'), {'keys_ending': ended}
    return some(ended, 'key that was before', 'keys that were before') + ' ended', {
        'keys_revoked': ended}


def new_password(store, args):
    """D271: whoever knew the old one may have made keys with it."""
    store.set_password(args.name, password(args), given=not args.own)
    ended = store.revoke_own_keys(args.name)
    tools = sum(row['name'] is None and not row['expired'] for row in store.keys_of(args.name))
    said = [f'{some(ended, "API key", "API keys")} that {args.name} had made for itself ended'
            ] if ended else []
    if tools:
        said.append(some(tools, 'key made with this tool goes on', 'keys made with this tool go on')
                    + ' ("revoke-keys" ends them)')
    return '; '.join(said), {'keys_revoked': ended}


def show_keys(rows):
    for row in rows:
        ends = ('ENDED' if row['expired'] else f"ends {row['expires']}" if row['expires']
                else 'no end')
        used = f"used {row['last_used']}" if row['last_used'] else 'never used'
        print(f"{row['id']}  {row['name'] or '(this tool)':<24} made {row['created']}  "
              f'{used:<25} {ends}')
    if not rows:
        print('It has no keys.')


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
            passwords = [one]
    one = sub.add_parser('passwd')
    one.add_argument('name')
    for one in (*passwords, one):
        one.add_argument('--password-stdin', action='store_true')
        one.add_argument('--own', action='store_true', help='the password is of who types it: '
                         'it has not to be changed at the first entrance')
    for name in ('disable', 'enable', 'unlock', 'keys', 'revoke-keys'):
        sub.add_parser(name).add_argument('name')
    one = sub.add_parser('revoke-key')
    one.add_argument('name')
    one.add_argument('id', help='as "keys" shows it')
    one = sub.add_parser('key')
    one.add_argument('name')
    one.add_argument('--file', required=True, help='where the new service key is written')
    one.add_argument('--replace', type=hours, metavar='HOURS',
                     help='the keys that this tool made before for that user end in so many hours '
                          f'(0: now; at most {KEY_OVERLAP_MAX}); without it, they go on')
    args = parser.parse_args(argv)
    if not args.config:
        print('etape_users: no configuration: give --config FILE (the server\'s configuration) '
              'or set ETAPE_CONFIG', file=sys.stderr)
        return 2
    try:
        # The users are in the folder of the first library: another one that
        # does not answer is nothing of this tool.
        config = load_server_configuration(
            Path(args.config), missing=library_names(_read(Path(args.config)))[1:])
    except (OSError, ValueError) as exc:
        print(f'etape_users: {args.config}: the configuration cannot be read '
              f'({why_not(exc)})', file=sys.stderr)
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
        except (HaRefused, DatabaseDamaged) as exc:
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
                      journal_mode=users_journal_mode(config), rules=config.security.passwords)
    journal = AdminJournal(primary)
    who = f'cli-{getpass.getuser()}'[:32]
    try:
        if args.action == 'list':
            for user in store.users():
                print(f"{user['name']:<32} {'active' if user['active'] else 'INACTIVE':<8} "
                      f"{'LOCKED ' if user['locked'] else ''}"
                      f"{'CHANGE ' if user['change_password'] else ''}{','.join(user['roles'])}"
                      f"{'  keys ' + str(user['keys']) if user['keys'] else ''}")
            return 0
        if args.action == 'keys':
            show_keys(store.keys_of(args.name))
            return 0
        first = not store.has_users()
        request, said, result = {'name': args.name}, '', {}
        if args.action in ('add', 'passwd'):
            request['given'] = not args.own
        if args.action == 'add':
            store.create_user(args.name, password(args), args.role, given=not args.own)
            request['roles'] = sorted(args.role)
        elif args.action == 'roles':
            store.set_roles(args.name, args.role)
            request['roles'] = sorted(args.role)
        elif args.action == 'passwd':
            said, result = new_password(store, args)
        elif args.action in ('disable', 'enable'):
            store.set_active(args.name, args.action == 'enable')
        elif args.action == 'unlock':
            store.unlock(args.name)
        elif args.action == 'revoke-keys':
            store.revoke_keys(args.name)
        elif args.action == 'revoke-key':
            store.revoke_key(args.name, args.id)
            request['key'] = args.id
        elif args.action == 'key':
            said, result = new_key(store, args)
            request['file'] = str(args.file)
        journal.record(dict(operator=who, client='local', method='CLI',
                            path=f'etape_users {args.action}', request=request, status=200,
                            result={'done': args.action, **result}))
        print(f'{args.action} {args.name}: done' + (f'.  {said}.' if said else ''))
        if request.get('given'):
            print(f'{args.name} changes it at the first entrance (--own: it was typed by '
                  f'{args.name}).')
        if first and args.action == 'add':
            print('The API now asks for users: its single token no longer works. '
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
