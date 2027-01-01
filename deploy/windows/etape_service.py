#!/usr/bin/env python3
"""Runs the ETAPE tape server for a scheduled task that starts at boot.

    python deploy\\windows\\etape_service.py run --console-log C:\\ETAPE\\logs\\etape-console.log
        --stop-file C:\\ETAPE\\logs\\etape-server.stop -- C:\\ETAPE\\data\\etape.json
        --host 0.0.0.0 --port 3490 --api-port 3495 --log-file C:\\ETAPE\\logs\\etape-server.log
        --log-max-bytes 52428800 --log-backups 10

Windows has no built-in way to make a Python program a real service (the
Service Control Manager) without another program; install-etape-service.ps1
registers a Task Scheduler task that runs this at boot instead, and this
does what a service manager would:

- runs python_server/per_drive_server.py with the arguments after "--",
  its standard output (the JSON events) and error (the start errors, and the
  log when it has no --log-file) appended to --console-log, which is
  rotated (FILE.1) at a start when over --console-max-bytes;
- restarts it when it ends with an error, after --restart-delay seconds, at
  most --restart-limit times in --restart-window seconds; never after exit
  status 2 (its configuration or its start was refused: an operator must
  fix it) or 75 (another server holds the store's lease), nor after 0;
- starts it again at once when it ends with status 80: a restart that was
  asked for (tools/etape_drain.py restart), which z/OS waits for some 30 s.
  It tells the server so (ETAPE_SUPERVISOR), and it is no failure;
- stops it in order when the stop file appears (install-etape-service.ps1
  -Stop writes it): CTRL+BREAK on Windows, SIGTERM elsewhere, the server's
  own orderly stop; after --stop-timeout seconds, ended at once.  The stop
  file is removed then, and at the start;
- on Windows the server ends with this process (a job object): a task
  ended without the stop file (Stop-ScheduledTask) leaves no server behind,
  and its volumes are recovered at the next start as after a power cut.

Its own lines go to the console file too ('... ETAPE SERVICE: ...').  Plain
standard library.  Exit status: the server's when it is not restarted
(0 an orderly stop), 1 when it failed too often, 2 usage.
"""
import argparse
import datetime
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
DEFAULT_SERVER = HERE.parents[1] / 'python_server' / 'per_drive_server.py'
NO_RESTART = {0: 'an orderly end', 2: 'its configuration or its start was refused',
              75: 'another server holds the lease of its store'}
RESTART_NOW = 80            # per_drive_planned.EXIT_RESTART
SUPERVISOR = 'task:1'       # and how it tells the server who starts it again, in how many seconds
POLL = 0.5


def say(console, text):
    """One line of this runner in the console file."""
    stamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    console.write(f'{stamp} ETAPE SERVICE: {text}\n'.encode('utf-8'))
    console.flush()


def rotate(path, limit):
    """FILE to FILE.1 (the old FILE.1 dropped) when FILE is over `limit`."""
    try:
        if limit and path.stat().st_size > limit:
            os.replace(path, path.with_name(path.name + '.1'))
    except FileNotFoundError:
        pass


def kill_with_runner(process):
    """Windows: a job object that ends the server when this process ends
    (its handle, the last one, closes).  Returns the function that closes
    that handle once the server has ended.  Best effort: None when it
    cannot be made (then a hard end of this process leaves the server
    running)."""
    if os.name != 'nt':
        return None
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64),
                    ('PerJobUserTimeLimit', ctypes.c_int64), ('LimitFlags', wintypes.DWORD),
                    ('MinimumWorkingSetSize', ctypes.c_size_t),
                    ('MaximumWorkingSetSize', ctypes.c_size_t),
                    ('ActiveProcessLimit', wintypes.DWORD), ('Affinity', ctypes.c_size_t),
                    ('PriorityClass', wintypes.DWORD), ('SchedulingClass', wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [('BasicLimitInformation', Basic),
                    ('IoInfo', ctypes.c_ulonglong * 6),
                    ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t),
                    ('PeakProcessMemoryUsed', ctypes.c_size_t),
                    ('PeakJobMemoryUsed', ctypes.c_size_t)]

    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                 wintypes.DWORD)
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = Extended()
    info.BasicLimitInformation.LimitFlags = 0x2000          # KILL_ON_JOB_CLOSE
    if (not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
            or not kernel32.AssignProcessToJobObject(job, int(process._handle))):
        kernel32.CloseHandle(job)
        return None
    return lambda: kernel32.CloseHandle(job)


def ask_stop(process):
    """The server's orderly stop: CTRL+BREAK to its process group (it was
    started in one of its own) on Windows, SIGTERM elsewhere."""
    try:
        if os.name == 'nt':
            process.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            process.send_signal(signal.SIGTERM)
        return True
    except OSError:
        return False


def start(args, console):
    command = [args.python, '-u', str(args.server), *args.server_args]
    kwargs = ({'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt'
              else {'start_new_session': True})
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=console,
                               stderr=subprocess.STDOUT,
                               env=dict(os.environ, ETAPE_SUPERVISOR=SUPERVISOR),
                               cwd=str(Path(args.server).resolve().parents[1]), **kwargs)
    process.etape_release = kill_with_runner(process)
    return process


def release(process):
    """The server has ended: its job object's handle closed."""
    close = getattr(process, 'etape_release', None)
    if close is not None:
        process.etape_release = None
        close()


def stop(process, args, console):
    """In order, else at once after --stop-timeout; the exit status."""
    say(console, f'STOP ASKED ({args.stop_file}): THE SERVER (PID {process.pid}) STOPS IN ORDER')
    if not ask_stop(process):
        say(console, 'THE ORDERLY STOP COULD NOT BE ASKED: THE SERVER IS ENDED AT ONCE')
        process.kill()
    try:
        status = process.wait(args.stop_timeout)
    except subprocess.TimeoutExpired:
        say(console, f'THE SERVER DID NOT STOP IN {args.stop_timeout:g} S: ENDED AT ONCE (ITS '
                     'VOLUMES ARE RECOVERED AT THE NEXT START)')
        process.kill()
        status = process.wait()
    say(console, f'THE SERVER STOPPED ({status})')
    return status


def run(args):
    args.console_log.parent.mkdir(parents=True, exist_ok=True)
    args.stop_file.unlink(missing_ok=True)
    failures = []
    attempt = 0
    while True:
        rotate(args.console_log, args.console_max_bytes)
        with open(args.console_log, 'ab', buffering=0) as console:
            attempt += 1
            say(console, f'STARTING THE SERVER (START {attempt}): {args.server}')
            try:
                process = start(args, console)
            except OSError as exc:
                say(console, f'THE SERVER COULD NOT BE STARTED: {exc}')
                return 1
            while True:
                if args.stop_file.exists():
                    stop(process, args, console)
                    release(process)
                    args.stop_file.unlink(missing_ok=True)
                    return 0
                status = process.poll()
                if status is not None:
                    release(process)
                    break
                time.sleep(POLL)
            if status in NO_RESTART:
                say(console, f'THE SERVER ENDED ({status}): {NO_RESTART[status]}; NOT RESTARTED')
                return status
            if status == RESTART_NOW:
                say(console, f'THE SERVER ENDED ({status}): A PLANNED RESTART; STARTED AGAIN NOW')
                continue
            now = time.monotonic()
            failures = [t for t in failures if now - t < args.restart_window] + [now]
            if len(failures) > args.restart_limit:
                say(console, f'THE SERVER FAILED {len(failures)} TIMES IN '
                             f'{args.restart_window:g} S ({status}): NOT RESTARTED')
                return 1
            say(console, f'THE SERVER FAILED ({status}): RESTART IN {args.restart_delay:g} S')
        end = time.monotonic() + args.restart_delay
        while time.monotonic() < end:
            if args.stop_file.exists():
                args.stop_file.unlink(missing_ok=True)
                with open(args.console_log, 'ab', buffering=0) as console:
                    say(console, 'STOP ASKED WHILE WAITING TO RESTART: NOT RESTARTED')
                return 0
            time.sleep(POLL)


def parse(argv):
    parser = argparse.ArgumentParser(prog='etape_service.py',
                                     description=__doc__.split('\n\n')[0])
    commands = parser.add_subparsers(dest='command', required=True)
    runner = commands.add_parser('run', help='run the server until the stop file appears')
    runner.add_argument('--console-log', type=Path, required=True,
                        help='the server\'s standard output and error, appended')
    runner.add_argument('--console-max-bytes', type=int, default=10 << 20,
                        help='rotate the console file at a start when over this (default 10 MiB; '
                             '0 never)')
    runner.add_argument('--stop-file', type=Path, required=True,
                        help='its appearance stops the server in order')
    runner.add_argument('--python', default=sys.executable,
                        help='the Python that runs the server (default: this one)')
    runner.add_argument('--server', type=Path, default=DEFAULT_SERVER,
                        help='per_drive_server.py (default: the one of this repository)')
    runner.add_argument('--restart-delay', type=float, default=10.0)
    runner.add_argument('--restart-limit', type=int, default=5)
    runner.add_argument('--restart-window', type=float, default=600.0)
    runner.add_argument('--stop-timeout', type=float, default=120.0,
                        help='seconds for the orderly stop (default 120)')
    runner.add_argument('server_args', nargs=argparse.REMAINDER,
                        help='"--" and the server\'s arguments')
    args = parser.parse_args(argv)
    if args.server_args[:1] == ['--']:
        args.server_args = args.server_args[1:]
    if not args.server_args:
        parser.error('the server\'s arguments after "--" (its configuration first)')
    if args.console_max_bytes < 0 or args.restart_limit < 0 or args.restart_delay < 0 \
            or args.restart_window <= 0 or args.stop_timeout <= 0:
        parser.error('sizes, counts and delays are not negative')
    return args


def main(argv=None):
    return run(parse(argv))


if __name__ == '__main__':
    raise SystemExit(main())
