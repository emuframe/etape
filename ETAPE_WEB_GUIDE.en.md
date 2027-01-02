# Emuframe Tape Server (ETAPE): getting started with the web

Espanol: [ETAPE_WEB_GUIDE.md](ETAPE_WEB_GUIDE.md).

The administration web comes with the tape server: there is nothing else
to install.  It shows the state of the server, its libraries, units and
volumes, and lets each user make the changes their role allows.
Everything the web does goes through the administration API, which checks
every request; the web never decides on its own.

The screenshots are of version 0.1.0, of a test server with two libraries and no
z/OS connected.  The pages of today have more: **Alerts** and **Use** in the menu, the
field that looks for a tape, one more step in Getting started.  Where they differ,
the text is the one that counts.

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
  admin-seguridad --own` (`CONFIGURATION.json`, the server's configuration file;
  or the variable `ETAPE_CONFIG`).  The guided install already does it
  and, when asked for, also makes an operations user (`operador` and
  `admin-librerias`): the security administrator touches no tape, and the
  libraries and volumes are worked on signed in as that other user.
- **The first time**, when somebody else set the password (who made the user or
  reset it), the web asks for a new one before anything else.  The same when it
  has expired (`ETAPE_ADMIN_GUIDE.en.md`, 7.2.1).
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

1. **The server is ready**: it can serve tapes (`/api/v1/ready`) and says
   where it listens to z/OS (the ETP2 address and port).  When there are
   libraries out of service (below, 5), it names them.  When it listens only on 127.0.0.1 and z/OS is not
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
   checks above and another ACTIVATE; with `AUTOACT=YES` it is
   `ETAP765W`, and nothing else is needed: ETAPE tries every 30 seconds
   and connects by itself) and `ETAP592E` (the server refused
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
z/OS (with several, how many are connected and which are not), the active
alerts (8) and how long it has been running; the scratch volumes by drive type
and medium (a 3590 tape is of no use to a 3490E: they are never added
together); and the table of libraries with their volumes by state and
their disk.

The notices show at the top:

- **Installation: N of M steps** (amber), while some step of Getting
  started remains (not those of daily operation once a tape holds
  data), with its link.
- **Disk**: yellow at 85 % used, red at 95 % (by default).  If the configuration asks to
  give no new scratch tapes past a percentage (`refuse_scratch_percent`,
  `ETAPE_ADMIN_GUIDE.en.md`, 4.3.1), a red notice says which libraries no longer give them,
  what they have free and down to where it has to go.  It goes away by itself when space
  is freed.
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
- **Libraries out of service** (below, 5): which ones, why and since when, with the
  link to the page that says what to do.
- **Restart pending** (below, 5).

## 5. Libraries

![A library](docs/web-guide/img/en-05-library.jpg)

Each library's page: its type and mode, the units (without a session,
ready, with a volume; z/OS can only mount on one that has a session, which
ETAPESRV opens at its ACTIVATE), the volumes by state, the capacity of
each medium (IBM's or the one it was given), the image folder and its disk
space; and the list of volumes, filtered by state and prefix.  "What each
state means", above each list, explains it (also on the other pages with
states).  Also:

- past which percentage of the disk the library gives no new scratch tapes, if the
  configuration says so, and whether it gives none now;
- the **periodic check** of its images (`image_scrub`, `ETAPE_ADMIN_GUIDE.en.md`, 6.5): how
  often each one is read, how many were read and how many were not, the one that has gone
  the longest without being read, whether it is late, and the last one that was not what
  was written.  When it is off, it says so;
- **See the quarantine** (below), with `operador`, `admin-librerias` or `auditor`.

By role:

- `admin-librerias`: create, change and delete libraries, and add
  volumes.  When one is created, each medium's capacity is IBM's unless
  another one is typed (in MB, as IBM writes it), and its z/OS system is
  the server's only one or one that is chosen (a stand-alone one may
  belong to several).  Added volumes count at once; creating, changing or
  deleting a library, at the next start of the server.
- `operador`: in a stand-alone library, return a volume to scratch;
  take back, release and replace retained volumes (below); verify an
  image.  In any library, recover from the quarantine a tape returned to
  scratch by mistake (below).
- `admin-librerias` and `auditor` can verify an image too.

**A library out of service.**  The network folder of a library can be missing when the
server starts.  The others are served all the same, and that one comes in by itself when
its folder is back.  Meanwhile its name has "Out of service" and the reason under it, and
its page says since when and what to do:

- *its folder does not answer or is not there*: look at the NAS, the network and the
  permission of the service's account;
- *the network share is not mounted on its folder*: mount it;
- *its folder answers, but it is empty*: wait until the NAS mounts its disk.  Only if the
  library is new, make the folder `etape-state` in it;
- *another server has it*: stop that one, if this one has to serve it.  If it ended
  without letting it go, restart this one once the file server has released its lock, not
  before (the page says how long that takes);
- *it could not be opened*: correct what the server says.

On z/OS the jobs that ask for its tapes wait (`ETAP633I`), and those that ask for a
scratch of it fail (`ETAP213E`).  The page shows what the configuration says, not the
state of its volumes, and none can be added to it.  "Modify" works, but for where the
folder is.  Its retained volumes are not counted: Retained, Overview and Servers say "Not
known for LIB3490 (out of service)" or, if others have any, "not counting LIB3490".  Nor
is it in the table of Cloud, which names it in a notice.  All of it, in
`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2.

**Return to scratch** (stand-alone): when the volume holds data (PRIVATE)
or it is not known (UNKNOWN), its VOLSER must be typed to confirm.
First, uncatalog on z/OS the data sets on that tape (for example IDCAMS
`DELETE dsn NOSCRATCH`): the catalog would still point at an empty tape.
The image goes to the library's quarantine and is deleted after the
server's quarantine days, or stays there until it is deleted by hand when
the server has no such limit.

**The quarantine** ("See the quarantine", in the page of the library): what the
volumes had before they went back to scratch, were replaced or went back.  Of
each folder, the volume, why it is there, since when, the first data set (the
last 17 characters of its name, those of the label), what it takes up and when
it is deleted, or why it is not.  Above, what all of it takes up and the last
deletion.  It is filtered by a whole VOLSER.

**Recover a tape returned to scratch by mistake**, with `operador`, while it is
still in that list: "Recover" in its row.  The web reads the quarantine and the
volume, without changing anything, and shows:

1. what the volume has now and what comes back: the folder (when there are several,
   one is chosen), its fingerprint and its files with their names;
2. the RMM commands to give **before** on z/OS, if the library is one of RMM, with a box
   to say that they were given;
3. those of **after** (the catalog and the days that it has to be kept), to copy them.

It is confirmed by typing the VOLSER.  The server reads the whole image, puts it in its
place and the volume is left PRIVATE; what it had goes in turn to the quarantine: nothing
is deleted.  What cannot be recovered is not offered, and it says why: the tape is
mounted, a job has already written on it, its image is not the one of its journal.  What
was replaced, released or kept when going back is in the list, but does not come back.  If
the image has not gone to the quarantine yet, there is nothing to recover: the web gives
the command that takes the volume out of scratch in RMM.  All of it, in
`ETAPE_ADMIN_GUIDE.en.md`, 6.3.1.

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
When no library changes anything of ETAPECFG, the disclosure says so and leads to
the planned restart (below), which does not need that order.  If the addresses or the TLS
of a z/OS (`systems`) have been changed, check first that they are good for how it
connects now: if not, the server refuses it when it is back (`ETAPE_ADMIN_GUIDE.en.md`,
4.2.1 and 4.5.2).

**Planned restart.**  In **Servers**, "Restart or stop", with the role
`admin-seguridad` and when the server is not one of a pair of nodes.  The server waits
until no tape is mounted, ends in order and starts again: no job fails and nothing has to
be done on z/OS.

- Before it is ordered, the web asks the server whether it can: how long it would be
  missing, who starts it again and how many tapes are mounted.  What prevents it (the
  saved configuration is not valid) does not let it be ordered.  What is a risk (nobody is
  known to start it again, it would take too long, there are changes that ETAPESRV has to
  be stopped for) is explained and has to be accepted.  A stop can be ordered with a
  configuration that is not valid too: the web warns that it would not start afterwards.
- Choose to restart, or to stop and leave it stopped; how many minutes to wait (10 when it
  is not changed); and, if some tape is always mounted, the seconds that new mounts wait in
  each try.  If the time ends with tapes mounted, or with an order of the API in course,
  nothing is forced: the server goes on as it was.
- While it waits, a notice says so in every page, for all users.  Servers shows who
  ordered it, until when it waits, for which tapes and on which units, and "Cancel the
  restart".  The jobs and the users, with `operador`, `admin-librerias` or `auditor`: they
  are the ones who see the audit.
- While the server is away the web says so, and goes on by itself when it is back: the
  session is still valid.  If 30 seconds go by and it is not back, the notice is red: the
  mounts asked for then fail.  If it stopped answering with tapes mounted, the web does not
  know whether it is the restart or a failure, and says so.
- **A stop** leaves the server stopped: the mounts that z/OS asks for then fail after 30
  seconds.  A Docker container starts again by itself unless its restart policy is `no`.
- Do not order it during RMM's expiration (EXPROC).  All of it, in
  `ETAPE_ADMIN_GUIDE.en.md`, 2.4.

**Looking for a tape.**  The field of the header, on every page (on a narrow
screen, under it): from one to six letters of the VOLSER, and the tapes that begin
so are listed, of every library, with their library and their state.  The arrows go
down to them, and Enter opens the **card**.  When a library is not in service, it
says so: something of it may be missing.

**The card of a tape.**  It is reached from any list that shows its VOLSER too, and
has an address of its own.  It says its state and what it means, what can be done
with it (the same buttons as in its library or in Retained, by the roles), the unit
that has it or waits for it and what it does, how much it takes and how much it
holds, the last check of its image, the files on it, its last mounts, its copies in
the cloud and its images in quarantine.

- The files and the mounts come from the audit: they take `operador`,
  `admin-librerias` or `auditor`.  When it
  does not reach when the tape began to be written, the card says that there may be
  older ones, and which months are missing when that is why.
- When its image is not in the folder of the library, it warns: without it the tape
  cannot be mounted.
- Of what is not known it says why: the library is not in service, its folder does
  not answer, or there was no time left to look at it, and it is asked for again by
  itself.
- It refreshes by itself only while the tape is in use, or when the server did not
  answer; otherwise, with **Refresh**.

**Units.**  Under the grid, a table says what each unit does: the job, its step and
its data set, whether it reads or writes, how much so far and since when.  First,
those that wait for a tape and why, and those whose mount was refused.  The arrow of
each row opens the rest: the user, the JOBID, the files that it has opened and the
tape before.  They are looked for by unit, VOLSER or job.

- A unit that is ready with nothing to do is only in the grid; it is in the table
  when it is looked for by its number or "Ready" is chosen.
- The job is not known until it opens its first file.  When the mount goes on with
  one that was cut, the one shown is the last one known, and it says so.
- The bytes are those that z/OS moves, not compressed.

**Totals of a library.**  On its page, **Show the totals**: how many volumes and how
much they take by state, the biggest tapes, those unused for the longest and what it
grows each day (the last 31, in UTC).  The server looks at them every 5 minutes at
most.

**Use** (with `operador`, `admin-librerias` or `auditor`).  Who used the tapes and how
much: mounts, time of unit and data, added up by job, user, system, library, unit, volume,
day (UTC) or JOBID, and by two of them at once.  Choose between which days and of whom
(exact names) and press **Make the report**: it is not made nor refreshed by itself,
because the server reads the audit of those days, for 5 seconds at most.  When it does not
reach all of them it says so, and fewer days have to be asked for; when an archived month
is missing, it says which (`ETAPE_ADMIN_GUIDE.en.md`, 8.4).  It counts the mounts that
ended since the server began to note them; when the first one is later than the day asked
for, it says so.

**Audit** (with `operador`, `admin-librerias` or `auditor`): the files that were opened
and closed, the mounts that were refused and, in `USE`, each mount that ended: how long it
was on the unit, how many files it opened, how much it read and wrote and how much its
image grew.  It is filtered by volume, unit, job, data set, library, event and, with
several z/OS, system.  **Changes** is the administration journal: who asked for each
change and, if it was with an API key, with which one; it is filtered by who made it, by
the method and by whether it was accepted or refused.  In both:

- What is written is exact; with a `*` at the end, those that begin so.
- The newest first or, with **Order**, the oldest.
- **Show older ones** (or newer) brings the next ones, without repeating or skipping
  any though others arrive.  From then on the list stays still, until **Back to the
  newest**.
- A search stops after 2 seconds: it says so, and **Go on looking** goes on.
- It says in which of the months asked for it cannot look: they were archived and their
  file is no longer on the server, or is damaged (`ETAPE_ADMIN_GUIDE.en.md`, 8.4).

**Download**, in Audit, Changes, Use and the volumes of a library: all that the
filters of the page take, not only what is seen.  In CSV with commas, in CSV with
semicolons (what a spreadsheet in Spanish expects) or, but for Use, in JSON.  You can
go on working while it comes, and **Give it up**.  A file that is cut is not saved: it
says so and can be asked for again.  The server sends two at once at most; when it is
busy, it says at what time it is asked for again.  It also says which months are
missing, when their archived file is not on the server or is damaged.  Use gives no
file of a report that is not whole, or of more than 1,000 rows.  Signing out cuts what
is coming.

Other pages: **Configuration** (the saved configuration and
what waits for a restart), **Cloud** (only on a server that uses it: how
the copies of each library are, what is in progress and the queue; with
`operador` or `admin-librerias`, stop the copies and start them again; and,
in the menu of each volume, copy it, bring it back or remove it from the disk:
`ETAPE_ADMIN_GUIDE.en.md`, 4.3.3), **Systems** (with several z/OS) and
**Servers** (this server, with its name, its alerts and until when its certificates are
valid, and other registered ETAPE servers).  Of a certificate whose file is not valid,
whether the one before goes on, or whether the copies to the cloud or the alerts of a
destination fail until it is put right.

**Whether z/OS comes encrypted** (Systems; `ETAPE_ADMIN_GUIDE.en.md`, 4.5.2).  When no
system uses TLS, one line says so, and it is not a fault: it is normal in a network of
your own.  When some system uses it, each row says how many of its sessions are encrypted
and how many are not, and whether it is required for that system.  Below, the certificate
of the server and until when it is valid, the authorities that it admits, and of each
system the names admitted, the certificate that it showed and the last refusal, with its
time and its address.

**Dates and links.**  Audit and Changes can be asked for from one day to
another, both included, in the time of who looks.  In Audit it is the time at
which the server received each record: if z/OS sent it later (the network down,
the server stopped), the time in the list may be of an earlier day.  The filters of
a list and its page are in the address of the browser: they are still there after
going back, and copying the address and sending it to another user shows the same
list, with that user's own name and roles (and, with dates, with the days of that
user's own clock).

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
new password (they change it at their next sign-in), unlock them, see
their keys with their last use and revoke one or all, and deactivate them (a user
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

## 8. Alerts

What needs somebody now: a library out of service, a folder that does not answer, a
disk or the scratch volumes running out, a retained volume, a z/OS that lost its
connection...  All of them, with what to do for each: `ETAPE_ADMIN_GUIDE.en.md`, 8.3.
The number of active alerts is in the header, on every page, and in the Overview; both
open this page.

- **Active now**: each one with its severity, what happens, its library or its
  system, and since when.  Under its title, the text of the server, always in
  English, which is the one of its log and of the messages.  Its link opens the
  page where it is dealt with.  An alert ends by itself when its cause is fixed:
  there is nothing to close.  Below it, what it means and what to do.  Of one that the web
  does not know (a newer server) only the text of the server is seen.
- **Ended**: the last 100 since the server started, and how long each lasted.
- **Destinations**: who is told besides this page, whether that works, the last
  error and what waits.  None is needed: without them the alerts are only here, in
  the log and in the metrics.  They are changed in the configuration file of the
  server and hold once it restarts.  If they are also told now and then that the server is
  alive (`heartbeat_minutes`), the page says how often: whoever stops receiving it knows that
  it is stopped.
- **Send a test**, with `operador` or `admin-librerias`: an alert marked as a test
  goes to that destination, one every 10 seconds.
- **Last deliveries**: the last 50.  **Delivered** means that the destination said
  so.  **Sent, no acknowledgement**, that a syslog by UDP or TCP never says it: look
  at the collector.
- If the page says that the alerts are not of now, the server has not looked for a
  while: see its log.  If it does not answer at all, no alert is sent either: a dead
  server tells nobody (`ETAPE_ADMIN_GUIDE.en.md`, 8.2 and 8.3).

## 9. If something does not add up

- The header says when the last data arrived; without an answer from the
  API it warns and keeps the last it saw.
- Each page shows the server's error as it comes.
- When z/OS does not connect: the "z/OS connected" step of Getting started
  and the table of messages of `INSTALL.en.md`, 6.1.
- For support, the diagnostic bundle: `python tools/etape_diag.py`
  (`ETAPE_ADMIN_GUIDE.en.md`, 8.1).
