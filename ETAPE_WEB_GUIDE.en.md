# Emuframe Tape Server (ETAPE): getting started with the web

Espanol: [ETAPE_WEB_GUIDE.md](ETAPE_WEB_GUIDE.md).

The administration web comes with the tape server: there is nothing else
to install.  It shows the state of the server, its libraries, units and
volumes, and lets each user make the changes their role allows.
Everything the web does goes through the administration API, which checks
every request; the web never decides on its own.

The screenshots are of a test server with two libraries and no z/OS
connected.

## 1. Opening the web

- On the server machine: `http://127.0.0.1:3495/ui/` (the port is the one
  of `--api-port`).
- From the administrator's PC, without changing anything on the server (a
  Linux server seldom has a browser): an SSH tunnel,
  `ssh -L 3495:127.0.0.1:3495 user@server`, and in that PC's browser
  `http://127.0.0.1:3495/ui/` while the tunnel is open.  The installer
  gives this command already filled in (in its summary and in
  `NEXT_STEPS.txt`).
- On the network: the server started with `--api-host`, a certificate
  (`--api-tls-cert` and `--api-tls-key`) and at least one user; the
  address is then `https://<server>:3495/ui/`.  How to add it to the
  installed service: `INSTALL.en.md`, 5.1 (systemd) and 5.3 (Windows).
- Language (Spanish or English) and theme (dark or light) in the header;
  the web remembers them in that browser.

## 2. Signing in

![Sign-in](docs/web-guide/img/en-01-login.jpg)

- **With users** (the normal way): user and password.  The first user, a
  security administrator, is made on the server machine:
  `python tools/etape_users.py --config CONFIGURATION.json add NAME --role
  admin-seguridad` (`CONFIGURATION.json`, the server's configuration file;
  or the variable `ETAPE_CONFIG`).  The guided install already does it
  and, when asked for, also makes an operations user (`operador` and
  `admin-librerias`): the security administrator touches no tape, and the
  libraries and volumes are worked on signed in as that other user.
- **No users yet**: the operator's name and the API token (the file
  `.etape-api-token` in the `etape-state` folder of the primary library).
  Only for a local installation used by one person.
- The session lives only in that tab: it ends when the tab closes, on
  sign-out, a little before 30 minutes without activity (the web closes
  it 28:50 after the last input) or after 12 hours.  The activity is the
  user's (keyboard, mouse, wheel, touch screen), not the data the web
  asks for by itself every few seconds: 2 minutes before it closes (at
  26:50) the web warns, with a button to go on; what was not saved in an
  open dialog is lost.  The end at 12 hours comes even while the session
  is in use, and without that warning: sign in again.  A duplicated tab
  holds the same session: the activity in either of the two counts for
  both.  Five failed attempts in a row lock the user for 15 minutes from
  that address.

What can be seen and done depends on the user's roles
(`ETAPE_ADMIN_GUIDE.en.md`, 7.3).  A page without permission says so, and
where a permission is missing the web says which role is needed; the API
refuses the request even when it is sent by hand.

## 3. Getting started

![Getting started](docs/web-guide/img/en-02-setup.jpg)

The first page to look at on a new installation.  It checks each step
against what the server says at that moment (it refreshes every few
seconds) and says what is missing and where it is done:

1. **The server is ready**: it has all its libraries open
   (`/api/v1/ready`) and says where it listens to z/OS (the ETP2 address
   and port).  When it listens only on 127.0.0.1 and z/OS is not
   connected, the step fails: z/OS could never connect (start it with
   `--host 0.0.0.0` or the address that faces z/OS).  With z/OS
   connected through a forwarding of that port, the step is done and
   says so.
2. **Sign-in with users**: the single token is no longer used.
3. **A user to operate**: some active user with `operador` or
   `admin-librerias`, apart from the tools' account.  When there is none,
   a link opens Users with those two roles already ticked.
4. **Libraries with volumes**.
5. **Disk space** of the libraries' folders.
6. **z/OS connected**: the control session of ETAPESRV open (with several
   systems, each one).  While it is not, the list of what to check:
   with the guided install, first `NEXT_STEPS.txt` in its `zos` folder
   (the IODF and the device map, SMS and DFSMSrmm, the ETAPEINS job and
   the firewall); then `S ETAPESRV` (`ETAP005I`) and `F ETAPESRV,ACTIVATE` (`ETAP014I`,
   `ETAP010I`), with their messages in SYSLOG (routing code 11);
   `SERVERIP` and `SERVERPORT` of ETAPECFG, this server's address and
   port; the firewall, letting that port in from z/OS; `SYSTEM=`, one of
   the server's systems; and what `ETAP013E` (no TCP connection: the
   checks above and another ACTIVATE) and `ETAP592E` (the server refused
   the session: `SYSTEM=`, or `addresses` in `etape.json`) mean.
7. **Units in service**: the units with their session, opened by the
   `ACTIVATE` of ETAPESRV.
8. **First job with a tape**: done while some volume holds data or is
   mounted.  Otherwise it stays unchecked (not pending): the test tape
   may already be back to scratch.  With the guided install, the page
   shows `ETAPTEST.jcl`, the test job the installer left
   in its `zos` folder: it writes and reads a scratch tape on the ETAPE
   esoteric (`INSTALL.en.md`, 6).

Nothing is changed from this page.  While steps remain, the Overview says
so in amber ("Installation: N of M steps"), with a link to this page.
Once a tape holds data, the steps of daily operation (z/OS not
connected, units without a session, the disk or the scratch) no longer
count there: they have their own notice or tile.  With the single token,
the two users steps (2 and 3) show here but do not count in that notice.

![ETAPECFG for these libraries](docs/web-guide/img/en-03-setup-etapecfg.jpg)

Below it, the ETAPECFG.  With the guided install, **this installation's
one**: the one the installer wrote in its `zos` folder and that the job
ETAPEINS copies to `hlq.ETAPE.CONFIG(ETAPECFG)`; that is the one that
counts and no other is needed.  When the libraries have changed since the
installation, the page warns (change `UNITS=` with ETAPESRV stopped) and
shows below it the one that fits the libraries of now.

Without the installer's file, **ETAPECFG for these libraries**: the
`UNITS=` ranges of each library, with `LIBRARY`, `MEDIANAME`, `MODE` and
`DRIVETYPE`, one block per z/OS system with its `SYSTEM=`, and
`SERVERPORT` and, when the server listens on a specific IPv4 address,
`SERVERIP` already filled in, ready to copy into the ETAPECFG member on
z/OS (`ETAPE_ADMIN_GUIDE.en.md`, section 3).  What the server does not
know is a comment: `SERVERIP` when it listens on all addresses and, in an
SMS library, `SCRPOOL`.  Fill them in and remove the `*`; without them the
`ACTIVATE` is refused, so a half-done ETAPECFG never works with a wrong
value.  `MEDIANAME` is RMM's: check it.

## 4. Overview

![Overview](docs/web-guide/img/en-04-overview.jpg)

The state of the server at a glance: libraries, units, sessions, mounted
and retained volumes, disk space, pending restart, the connection with
z/OS and how long it has been running; the scratch volumes by drive type
and medium (a 3590 tape is of no use to a 3490E: they are never added
together); and the table of libraries with their volumes by state and
their disk.

The notices show at the top:

- **Installation: N of M steps** (amber), while some step of Getting
  started remains (not those of daily operation once a tape holds
  data), with its link.
- **Disk**: yellow at 85 % used, red at 95 % (by default).
- **Low scratch** (stand-alone libraries): yellow when a medium falls
  below its threshold (by default 10 % of its volumes, at least 2), also
  at 0 when another medium of the library has scratch (a scratch mount
  takes any of its scratch volumes, whatever its medium); red when the
  library has none left on any medium (also a library with no volume
  yet), because a job asking for a scratch volume would end with
  `ETAP522E` (no notice with every threshold of the library at 0).
  The notice leads to
  "Add volumes" of that library; the threshold is changed in Modify
  (`ETAPE_ADMIN_GUIDE.en.md`, 6.4).  In an SMS library the warning is
  OAM's.
- **Restart pending** (below, 5).

## 5. Libraries

![A library](docs/web-guide/img/en-05-library.jpg)

Each library's page: its type and mode, the units (without a session,
ready, with a volume; z/OS can only mount on one that has a session, which
ETAPESRV opens at its ACTIVATE), the volumes by state, the capacity of
each medium (IBM's or the one it was given), the image folder and its disk
space; and the list of volumes, filtered by state and prefix.

By role:

- `admin-librerias`: create, change and delete libraries, and add
  volumes.  When one is created, each medium's capacity is IBM's unless
  another one is typed (in MB, as IBM writes it), and its z/OS system is
  the server's only one or one that is chosen (a stand-alone one may
  belong to several).  Added volumes count at once; creating, changing or
  deleting a library, at the next start of the server.
- `operador`: in a stand-alone library, return a volume to scratch;
  take back, release and replace retained volumes (below); verify an
  image.
- `admin-librerias` and `auditor` can verify an image too.

**Return to scratch** (stand-alone): when the volume holds data (PRIVATE)
or it is not known (UNKNOWN), its VOLSER must be typed to confirm.
First, uncatalog on z/OS the data sets on that tape (for example IDCAMS
`DELETE dsn NOSCRATCH`): the catalog would still point at an empty tape.
The image goes to the library's quarantine and is deleted after the
server's quarantine days, or stays there until it is deleted by hand when
the server has no such limit.

**Check the image** (each volume's menu): the server reads the whole
image and compares it with the committed fingerprint of its journal.
When they do not match, the next mount refuses the volume; when it is
mounted or was never mounted, it is not read.  It changes nothing.

**Retained** (the volumes waiting for a decision after a failure): of
each one, its state, the reason and what to do, in words.

- **Go back**: after a write cut short, it takes the volume back to its
  last committed file (also in an RMM library).  It first reads the image
  and shows which files stay, what is lost and what will have to be done
  in RMM; when it is not safe, it says why and changes nothing.  Confirm
  that the job that was writing has ended, accept the files that job was
  writing over, if they come back, and type the VOLSER.  The cut image is
  kept in quarantine (`ETAPE_ADMIN_GUIDE.en.md`, 6.5).
- **Release**: when the server proposes it, it reads the whole image and,
  when it is the last committed one, puts it back in service without
  losing anything (also in an RMM library).  When there were uncommitted
  writes, confirm that the job that was writing has ended: what was
  written after the last commit is discarded.
- **Replace** (stand-alone): a new blank image; the one it had goes to
  quarantine and is lost for z/OS.  It is kept there for the days that the
  configuration says or, without that limit, until it is deleted by hand.
  The VOLSER must be typed.  For a `RECOVERY` or a `REJECTED` one it is
  offered beside going back and the release: it is the way out when the
  server refuses both.
- **In an RMM library** the volume is replaced when RMM releases it, and
  the old image is kept in the same way.  A `DIRTY` one, without asking.  A
  `REJECTED` or a `RECOVERY` one, with **Replace with RMM** (the VOLSER must
  be typed); the list says who ordered it and which step it is in, and
  **Cancel the order** leaves it as it was, as long as RMM has not released
  it (`ETAPE_ADMIN_GUIDE.en.md`, 6.5).
- If something is left to do in RMM, the dialog shows at the end the exact
  commands, to be copied, and what to look at first.  Copy them then: only
  who sees **Changes** finds them again later.
- A link opens the **Audit** of that volume.

Each change is reviewed before it is sent (what is asked and to which API
route) and its result stays in **Changes**.

**Restart pending.**  What waits for the server's start (creating,
changing or deleting a library) is shown in the header.  Its "How to
apply" disclosure gives the safe order: no tape jobs on the ETAPE units;
`F ETAPESRV,DEACTIVATE` (`ETAP011I`); restart the tape server (this
installation's command, when the installer kept it: `systemctl restart
etape-server`, or `-Stop` and `-Start` of the Windows task); wait until it
is ready (the first step of Getting started); and `F ETAPESRV,ACTIVATE`
(`ETAP010I`).  When the units, the drive type, the mode, the systems or
the libraries change, also `P ETAPESRV` after the DEACTIVATE, the change
of ETAPECFG with ETAPESRV stopped (`UNITS=`, `DRIVETYPE=`,
`MODE=STANDALONE` or `LIBRARY=`/`MEDIANAME=`/`SCRPOOL=`) and `S ETAPESRV`
(`ETAP005I`) before the ACTIVATE (`ETAPE_ADMIN_GUIDE.en.md`, 2.3).  A new
unit also needs its place in the IODF (`INSTALL.en.md`, 2.1).

Other pages: **Units** (each unit, its session and its volume),
**Audit** (mounts and jobs, with the audit role), **Changes** (the
administration journal), **Configuration** (the saved configuration and
what waits for a restart), **Cloud** (only on a server that uses it: how
the copies of each library are, what is in progress and the queue; with
`operador` or `admin-librerias`, stop the copies and start them again; and,
in the menu of each volume, copy it, bring it back or remove it from the disk:
`ETAPE_ADMIN_GUIDE.en.md`, 4.3.3), **Systems** (with several z/OS) and
**Servers** (other registered ETAPE servers).

## 6. My API keys

![Make a key](docs/web-guide/img/en-06-key-make.jpg)

For each user's scripts and tools, without handing out the server's key.
From the header icon (next to the password):

1. **Make a key**: a name (what it is for), how long it is valid, 30,
   90, 180 or 365 days, and the password again.  It is reviewed and
   confirmed.
2. The key is shown **only once**: copy it at that moment into the
   script's secret store.  The server keeps only its SHA-256 digest and
   cannot show it again.

![The key, only once](docs/web-guide/img/en-07-key-shown.jpg)

3. The script sends it with every request: `Authorization: Bearer <the
   key>`.  It enters with the same roles as its user.

![My API keys](docs/web-guide/img/en-08-keys.jpg)

The list says when each key was made, its last use and when it ends.
**Revoke** cancels it at once.  An ended key is refused and stays in the
list until it is revoked.  Keys are made only from a session with a user
and password (never with another key), at most 10 live ones per user.

## 7. Users

![Users](docs/web-guide/img/en-09-users.jpg)

Only for `admin-seguridad`: create users, change their roles, give them a
new password, unlock them, revoke their keys and deactivate them (a user
is never deleted: their history stays in Changes).  The server does not
let the last active security administrator go.  Each user changes their
own password from the header.

- **After installing**: when the installer did not make the operations
  user, make it here with the roles Operator and Library administrator
  (the Getting started step for it opens the dialog with them already
  ticked).
- **The tools' account** (`etape-tools` in the guided install) is tagged
  "Server tools": the tools of the server machine
  (`tools/etape_standalone.py`, `tools/etape_diag.py`...) enter with its
  key, which does not expire.  Before deactivating it or revoking its keys
  the web warns: they would stop working (401) until it is given another
  key on the server machine (`ETAPE_ADMIN_GUIDE.en.md`, 7.4).

## 8. If something does not add up

- The header says when the last data arrived; without an answer from the
  API it warns and keeps the last it saw.
- Each page shows the server's error as it comes.
- When z/OS does not connect: the "z/OS connected" step of Getting started
  and the table of messages of `INSTALL.en.md`, 6.1.
- For support, the diagnostic bundle: `python tools/etape_diag.py`
  (`ETAPE_ADMIN_GUIDE.en.md`, 8.1).
