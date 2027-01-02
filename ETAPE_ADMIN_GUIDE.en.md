# Emuframe Tape Server (ETAPE): administration guide

For those who install, configure and operate ETAPE on z/OS.  Installation (z/OS and server requirements) is in
`INSTALL.en.md`; the messages one by one, in `ETAPE_MESSAGES.md`.  This guide describes
ETAPE 0.1.10.

Spanish (the reference text): `ETAPE_ADMIN_GUIDE.md`.

## 1. What ETAPE is

ETAPE is a virtual tape library for z/OS 3.1 and 3.2.  To z/OS it behaves
like a library with its IBM tape units and its operator or robot: z/OS
asks for a mount, the library puts the cartridge in the unit, the job
reads and writes with the same programs as always (BSAM, QSAM, EXCP,
DFSMSdss, DFSMShsm, IEBCOMPR...) and, at the end, the unit unloads.  The
cartridges are files on a server outside the mainframe, which ETAPE talks
to over TCP/IP.  No tape hardware is needed, and the jobs do not change.

Design principle: ETAPE does what a real library would do with each z/OS
order.  A REWIND UNLOAD always unloads, a mount request is never lost (it
waits until the unit is free), a unit never becomes unusable because of a
bad volume, and a job stuck on a unit is recovered **without IPL**
(section 9).

### 1.1 Pieces

| Piece | Where | What it does |
|---|---|---|
| `ETAPESRV` | started task (STC) on z/OS | Virtualizes the units: receives the tape I/O from IOS, runs the channel programs, handles the mounts and talks to the server.  It is configured with ETAPECFG (section 3) and driven with console commands (section 5). |
| `IFG019VM` | z/OS OCE exit (tape OPEN/EOV/CLOSE) | Verifies the mount and records, for the audit trail, the job, the step, the DSN and the file of each OPEN and CLOSE.  It is also the entry of the I/O to the ETAPE units (STARTIO and Post Status) through the pass-through block: it must be the one from the same build (`ETAP571E`, `ETAP507E`). |
| `ETAPUX20` | DFSMSrmm exit `EDG_EXIT200` | Tells ETAPESRV about each volume that RMM returns to scratch, so that the server knows. |
| Tape server | `python_server/per_drive_server.py`, outside z/OS | Keeps each cartridge as a file `VOLSER.aws`, with its journal (ledger) and its state; serves one TCP session per unit (ETP2 protocol). |
| Administration API and web | the server itself, separate port | State, libraries, volumes, audit and actions, with users and roles (section 7). |
| MCP server | `tools/etape_mcp.py`, on the PC of whoever uses an AI assistant | Optional.  It lets the assistant look at the server through the API and, if it is allowed and a person confirms it, ask for changes (7.8). |

### 1.2 Units and media

| z/OS unit | Media (IEC705I) | In a library | Stand-alone |
|---|---|---|---|
| 3480 | MEDIA1 (CST) | yes | yes |
| 3490E | MEDIA1 (CST), MEDIA2 (ECCST) | yes | yes |
| 3590 | MEDIA3 (HPCT), MEDIA4 (EHPCT) | yes | yes |

- **In a library**: the unit belongs to an SMS manual tape library (MTL);
  the volumes belong to DFSMSrmm and OAM, and RMM picks the scratch mounts
  from the ETAPE pools.
- **Stand-alone**: units with no library, no RMM and no OAM; the server
  keeps the volume catalog and picks the scratch volume (section 6.4).
- Up to **256 units** at a time, in up to **8 ranges** (each range, one
  library or one stand-alone group, of one unit type).  Tested in the lab
  with 256 units of each type and mixed.
- Several z/OS systems (LPARs) against one server: yes, with `systems` in
  the server configuration (4.2.1); each system with its units and its
  libraries.  Tested with two LPARs of 192 units each at the same time.
- Not supported today: 3592 (study parked).

### 1.3 A mount, step by step

1. A job opens a tape; z/OS allocates an ETAPE unit and asks for the
   mount (mount message and LOAD DISPLAY to the unit).
2. ETAPESRV takes the request as the operator would: the requested volume
   or, if it is a scratch request, one from RMM (library) or from the
   server (stand-alone).
3. The server mounts the volume's image in that unit's session
   (`ETP2 MNTS` in its log) and the unit becomes ready.
4. z/OS reads the labels; the OCE exit verifies the volume and records the
   job and the file (`ETP2 MOUNT` and `ETP2 AUDT` in the server log).
5. The job reads or writes; each z/OS synchronization (tape mark, CLOSE)
   is a durable commit in the server (`FSYN`).
6. At the end, REWIND UNLOAD: the server unmounts (`UMNT`) and the unit is
   free.

## 2. Start and stop

### 2.1 Start order

1. **Tape server** listening (and the relay, if one is used).  It is ready
   when its output says `"listening"`; if a library is missing, it names it in
   `"libraries_missing"` (4.3.2).
2. **OAM and DFSMSrmm** active (if there are libraries).
3. No ETAPE unit allocated to a job.
4. `S ETAPESRV` and `F ETAPESRV,ACTIVATE` (again only after `ETAP013E` or
   after a DEACTIVATE; otherwise, `ETAP081W`).  With `AUTOACT=YES` the `S`
   is enough (below).

Expected messages of the ACTIVATE: one `ETAP505I` per library range (or
`ETAP525I` if it is stand-alone; with `DEVICES=`, `ETAP490I` with the
pools), `ETAP510I nnn UNIT(S) VARIED ONLINE BY ETAPE`, `ETAP440I` (the
server address, at each ACTIVATE that tries to connect), `ETAP014I TCP
CONNECTED OK` and, the last one, `ETAP010I ETAPE 0.1.10 ACTIVATED` (with the
product version): it appears only when ETAPE serves its units (core, units and
server).  After an IPL, the first ACTIVATE also says `ETAP567I` and `ETAP574I`
once (the name/token pairs) and, with a new pass-through block, `ETAP569I`.
On a system started with a build before the pairs `ZETECT`, `ZETCHN` and
`ZETLDGR1` and updated without an IPL, the first ACTIVATE says `ETAP567I`
and `ETAP743I` (it takes the ECT and the area ledger under the new names;
the former ones stay until the IPL) and creates a new channel core, about
3.1 MB of fixed ECSA, once.  `ETAP744W` (the area ledger under two names:
a return to an earlier build after an IPL with this one; ETAPE uses the
former name's, the same one that build uses) and `ETAP745W` (the name
lookup failed twice: that start uses a ledger of its own and frees nothing
of an earlier instance) need no action, unless `ETAP297E` and `ETAP082E`
follow `ETAP745W`: that ACTIVATE was refused before it changed anything;
give `F ETAPESRV,ACTIVATE` again and, if it is refused again,
`C ETAPESRV`, `S ETAPESRV` and `F ETAPESRV,ACTIVATE` (9.7, point 4).  If
`ETAP745W` comes at every start, keep the SYSLOG and open an incident.
Without a connection to the server it says
`ETAP013E SERVER NOT CONNECTED - ACTIVATE TO RETRY` and no `ETAP010I`:
ETAPE stays active without a server (its units ONLINE, the mounts waiting)
and, with the server up again, another `F ETAPESRV,ACTIVATE` connects
(`ETAP575I`, `ETAP014I`, `ETAP010I`) and serves what is waiting, also with
jobs on the units.  The mounts wait like this, with no time limit, while
ETAPE has not connected since its ACTIVATE.  If it had connected and the
server went away, a mount waits some 30 seconds and its job fails (2.4).
Only if a close of the connection was left in doubt does it say
`ETAP576E TCP TASK NOT RESTARTABLE - P AND S ETAPESRV`: then `P` and `S`
are needed.  A refused ACTIVATE always ends in `ETAP082E` (or
`ETAP083E`).  On a z/OS release that ETAPE has not validated (today 3.1
and 3.2 are valid) the ACTIVATE refuses before touching anything in IOS:
`ETAP565E Z/OS vv.rr.mm NOT VALIDATED FOR ETAPE - ACTIVATE REJECTED` and
`ETAP082E`; there is no override.  With `DEBUG=YES` the accepted release
appears in `ETAP566I`.

**The machine gate.**  By default the beta activates only on IBM Z
Development and Test Environment or an equivalent environment that z/OS
identifies as machine type 1090: the ACTIVATE asks
z/OS's `CSRSI` service for the type and on another machine it says
`ETAP716E MACHINE TYPE tttt NOT ALLOWED FOR THIS BUILD - ACTIVATE
REJECTED` (`????` if z/OS does not give it) and `ETAP082E`, before
touching anything in IOS; with `DEBUG=YES`, on a 1090, `ETAP717I MACHINE
TYPE 1090 ALLOWED`.  `EMULATOR=NO` in ETAPECFG (3.2) opens the gate,
**not supported in the beta and at the installation's own risk**: on a
machine that is not a 1090 the ACTIVATE goes on and says at every
ACTIVATE `ETAP742W MACHINE TYPE tttt - EMULATOR=NO: NOT SUPPORTED IN THE
BETA, AT YOUR OWN RISK`, and `STATUS` (the summary and `DETAIL`) repeats
it after `ETAP021I` while ETAPE is active; on a 1090 nothing changes (no
warning).  If z/OS does not give the machine type, with `EMULATOR=NO`
the ACTIVATE goes on too, with `ETAP742W MACHINE TYPE ????`, whatever
the machine (a 1090 too).  What is known and what is not about a real
machine: `INSTALL.en.md`, 2.3.

ETAPE varies its units ONLINE at the ACTIVATE and leaves them not ready
(`O-NRD`) until the first mount: the operator does **not** VARY them
ONLINE.

**To have ETAPE activate by itself when it starts: `AUTOACT=YES`.**  With it
nobody has to type `F ETAPESRV,ACTIVATE` after an IPL.  The default is `NO`,
and then everything is as above.

- **How to set it.**  For good, in the procedure: `//ETAPESRV PROC
  DEBUG=NO,AUTOACT=YES`.  For a single start, `S ETAPESRV,AUTOACT=YES`.
  With `YES` in the procedure, `S ETAPESRV,AUTOACT=NO` starts once without
  activating.  The `S` is still given by the installation: the operator, its
  automation or COMMNDxx.
- **What it does.**  After `ETAP005I` it says `ETAP764I AUTOACT=YES -
  ACTIVATING` and ETAPESRV gives its own ACTIVATE.  It is the same as ever,
  with the same checks and the same messages, up to `ETAP010I`.  The commands
  that arrive meanwhile are done when it ends, in their order.
- **If the server does not answer.**  Instead of `ETAP013E` it says, once,
  `ETAP765W SERVER NOT CONNECTED - RETRIED EVERY 30 SECONDS`, and after it,
  as in any wait without a connection, `ETAP262W`.  `STATUS` says it in
  `ETAP057I`: `NOT CONNECTED`.  The units stay
  ONLINE and the jobs wait for their mount.  ETAPE tries to connect every 30
  seconds, without saying so, and connects by itself when the server comes
  back: `ETAP014I` and `ETAP010I`.  If the server answers and refuses the
  session, `ETAP592E` says so at most once a minute.  A try lasts 10 seconds
  at most (that of the ACTIVATE, up to 60, as ever), and a command given then
  may wait that long.
  `F ETAPESRV,ACTIVATE` connects without waiting for the next try
  (`ETAP575I`).  The tries end when it connects, with a DEACTIVATE or a `P`
  that is not refused, or with `ETAP576E`.  With `AUTOACT=YES`, the same goes
  for an ACTIVATE given by the operator.
- **What it does not do.**  It gives a single ACTIVATE for each `S`.  If it
  is refused (`ETAP082E` or `ETAP083E`) it does not repeat it: correct the
  cause and give `F ETAPESRV,ACTIVATE`.  A DEACTIVATE holds until the next
  `S`: the planned restart of the server (2.3) still asks for its ACTIVATE.
  And it does not wait for OAM, for DFSMSrmm or for the exits.  With
  libraries, start ETAPESRV after OAM and DFSMSrmm.  And always, after
  loading the OCE exits: without them the ACTIVATE is refused (`ETAP104E`).
  There is no need to wait for TCP/IP: if it is not up yet, it is as if the
  server did not answer (`ETAP765W`), and ETAPE connects by itself (seen at
  an IPL of z/OS 3.1 and at one of 3.2).
- **When to set `AUTOACT=NO`.**  At the first start with new z/OS maintenance
  or a new level of z/OS: the check of 2.3 is done by hand.  And on a copy
  (clone) of a system that could reach the same server with the same name
  (its `SYSNAME` or `SYSTEM=`, 3.2), or a server without `systems`, which
  does not look at the name (4.2.1): it would take the units away from the
  original, just as an ACTIVATE by hand on that copy.  If the copy has
  another address, `addresses` in the server prevents it (4.2.1).

With `AUTOACT=YES`, where this guide says `S ETAPESRV` and
`F ETAPESRV,ACTIVATE` the `S` is enough (one ACTIVATE too many answers
`ETAP081W`, or `ETAP575I` without a server), and where it says `ETAP013E`
the message is `ETAP765W`.

Whoever prefers `AUTOACT=NO` gets it with two rules in the console
automation: on `ETAP005I`, give `F ETAPESRV,ACTIVATE`; on `ETAP013E`, wait a
minute and give it again.  With `AUTOACT=YES`, remove both.  Either way,
`ETAP010I` is the message that says that ETAPE is in service.

### 2.2 Stop

1. `F ETAPESRV,DEACTIVATE`: wait for `ETAP011I`.  It varies its free units
   OFFLINE (`ETAP512I`).
2. `P ETAPESRV`: `ETAP099I ETAPE 0.1.10 ENDED`.

When it starts, the STC says the product name and its version:
`ETAP000I EMUFRAME TAPE SERVER` and `ETAP001I ETAPE 0.1.10 STARTED`
(section 11), and `ETAP005I READY FOR COMMANDS` when it accepts commands:
from then on, `F ETAPESRV,ACTIVATE` (with `AUTOACT=YES` ETAPESRV gives it,
2.1).  It issues its VARY commands with IEEVARYD, without a console of its
own.

`S ETAPESRV,DEBUG=YES` starts the same way but with the detail messages
(`ETAP009I DEBUG=YES: DETAIL MESSAGES ON`): the internal steps of the
start and of the ACTIVATE (ETAP003I, 004I, 006I, 245I, 330I, 348I, 352I,
422I, 437I, 438I, 527I and the CORE,DISPLAY at the end) and, in the jobs,
ETAP071I, 094I, 097I, 144I and 158I.  Without it, START and ACTIVATE say
the configuration of each range, the units by type, the compression and
the result, and a job sees only ETAPE's warnings and errors.  It is valid
for that run of the STC (the next ACTIVATE without it turns it off).

The options of the `S` are two, `DEBUG=YES|NO` and `AUTOACT=YES|NO` (2.1).
Both are `NO` by default and they can be given together, in any order:
`S ETAPESRV,DEBUG=YES,AUTOACT=YES`.  The procedure passes them in its PARM.
If the PARM has anything else, the whole of it is ignored: `ETAP007W START
PARM IGNORED: NOT DEBUG=YES|NO,AUTOACT=YES|NO`, and ETAPESRV starts without
the detail and without activating.  The procedure of an earlier version,
which passes only `DEBUG`, is still good, without `AUTOACT`: an `S` that
carries `AUTOACT` with that procedure ends in a JCL error (`IEFC657I`), and
nothing starts.

A `P ETAPESRV` with ETAPE active does the DEACTIVATE first (`ETAP008I`).

**DEACTIVATE is refused if a unit is allocated to a job**
(`ETAP515W UNIT dddd ALLOCATED - DEACTIVATE REJECTED JOB=jjjjjjjj` per
unit, with the job that has it, and `ETAP516W`; with `P`, also `ETAP240W`);
nothing changes.  Wait for those jobs to end or recover them (section 9).

**And if z/OS does not let a free unit go offline**: `ETAP513W UNIT dddd NOT
OFFLINE RC=... RS=...` and `ETAP749W DEACTIVATE REJECTED - UNIT NOT OFFLINE -
SEE ETAP513W` (with `P`, also `ETAP240W`).  Without ETAPE, the I/O of an
online unit would go to a device that does not exist.  ETAPE stays active and
varies online again the ones that had gone offline.  The usual cause is an
`IEF238D` not answered (with `RC=0000000C`): until the reply, that job's
allocation holds up every VARY in the system.  Answer it (`D R,L` shows it)
and repeat the command.  While it is not answered, the units that had gone
offline may stay offline (`ETAP511W` names the first; `D U,,,dddd,n`, all of them).
Once it is answered, each one comes back with `F ETAPESRV,RECOVER,UNIT=dddd`
(`ETAP752I UNIT dddd BACK ON LINE`), even if the others have jobs; or all of
them with the next DEACTIVATE and ACTIVATE.

If the stop is refused for another reason (`ETAP240W STOP REJECTED - OWNER
RETAINED`), the STC goes on: see 9.4.

**The STARTIO hook that stays.**  After the death of
an STC (CANCEL, ABEND) ETAPE's hook stays in the system's I/O path: it
ends with an error the I/O to a unit that a job holds (it never gives it
to the device) and passes the I/O to other devices to IBM.  The next STC
reclaims it at its ACTIVATE and leaves it in place until it installs its
own.  If that ACTIVATE is refused before the reclaim (a mistake in
ETAPECFG, for example), nothing changes and it says so with `ETAP082E` and
`ETAP622W` (9.4).  If it fails later, ETAPE stays inactive with that hook in
place, and says so too (R=1).  `P ETAPESRV` repeats it when it stops:
`ETAP622W ETAPE INACTIVE, ITS STARTIO HOOK STAYS R=n` (R=1: no
instance, `F ETAPESRV,DEACTIVATE` removes it; R=2: that of a dead
instance, the next ACTIVATE reclaims it).  An `F ETAPESRV,DEACTIVATE`
without ACTIVATE in that STC removes it when none of its units is
allocated (`ETAP096I STARTIO HOOK REMOVED`); with one allocated it refuses
it like an active DEACTIVATE (`ETAP515W`, `ETAP516W`); if it cannot prove
it, it says `ETAP622W` with R=2 or R=3 and touches nothing.  After
`ETAP622W` with R=1, do not change `UNITS=` until that DEACTIVATE answers
`ETAP096I`: a unit that a job still holds, left out of the new `UNITS=`,
would lose ETAPE's protection.  The units
stay as they were (online after a death).  An ACTIVATE of the same
version also replaces it, without going through IBM's vector.

### 2.3 Rules

- **Never** `VARY dddd,ONLINE` by hand for an ETAPE unit with the STC
  active: it leaves it ready with no cartridge and its mount fails.  If
  needed, vary it OFFLINE and let the next ACTIVATE vary it ONLINE.
- **Never** `FORCE ETAPESRV` or `C ETAPESRV` as a way to stop.  If the
  STC dies anyway, see 9.4.
- Change ETAPECFG only with the STC stopped (the STC allocates it with
  `DISP=OLD`).
- **Only one ETAPESRV on each z/OS.**  The `ETAPECFG` DD with `DISP=OLD`
  ensures it: a second ETAPESRV waits (`IEF099I`) until the first one ends,
  and it can be cancelled while it waits (`$C Snnnn`, with the number of its
  STC) without touching the active one.  Do not change it to `SHR`, nor add
  `FREE=CLOSE` to it, nor run two procedures with different ETAPECFG data
  sets: two ETAPESRV active at once are not supported.
- After a DEACTIVATE, an ACTIVATE in the same STC reconnects and serves
  the units again, as many times as needed.  If the
  server does not answer, `ETAP013E` appears: with the server up, another
  `ACTIVATE` (without DEACTIVATE) connects and serves the waiting mounts (with
  `AUTOACT=YES` it connects by itself, 2.1); `P` and `S` only with `ETAP576E`
  (a close of the connection was left in doubt).  Meanwhile a job waiting for
  its mount can be cancelled (it ends at once and its unit is free, without
  IEF696I) or ended with `FAIL,UNIT=` (I/O error at once); the mount of a
  job that has gone is not done when the server comes back.
- After applying z/OS maintenance (PTFs of IOS, of the nucleus or of
  DFSMSdfp) or moving to a new level: ETAPE enters the I/O path through an
  IOS routine that is not a programming interface and receives PTFs.
  For each z/OS level that ETAPE accepts, the project has checked the IBM
  fields it uses and run its regression; what your maintenance changes
  inside a level, it has not seen.  With `AUTOACT=YES`, in the procedure
  or in the `S` that the system gives at the IPL, that first start is
  `S ETAPESRV,AUTOACT=NO`: change that order before the IPL that brings the
  maintenance.  Before going back to real jobs: an ACTIVATE without
  `ETAP565E`, `ETAP713E`, `ETAP714E` or `ETAP444E`; the test job `ETAPTEST.jcl` (`INSTALL.en.md`, 6), RC 0; and
  CANCEL, `FAIL,UNIT=` and DEACTIVATE with an ordinary job
  (`ETAPE_ZOS_INTERFACES.en.md`, 3.8, says how).
- Planned restart of the tape server: with no tape jobs, `DEACTIVATE`,
  restart the server and `ACTIVATE` in the same STC (no `P` or `S`), also
  with `AUTOACT=YES`.
  When the units or the libraries change, also `P`, ETAPECFG and `S`
  (4.2.1, at the end).  The web explains it in "How to apply", with this
  installation's restart command (`service`, 4.2).
  An unplanned restart is covered in 9.3.
- With tape jobs, if the units and the libraries do not change: the server looks
  for the moment by itself and no job fails (2.4).

### 2.4 Restart or stop the server without failing a job

On the server machine, as root or administrator:

```
python tools/etape_drain.py --config CONFIGURATION.json status
python tools/etape_drain.py --config CONFIGURATION.json restart
```

`--config` is not needed if the variable `ETAPE_CONFIG` says it already.  The key of the
API comes from the same place as in 6.4, or from `--token-file`.  With users it has to be
that of one with the role `admin-seguridad` (7.3): the one that the installer leaves, of
`etape-tools`, is only good for `status`.  That user makes it in the web, **My API keys**
(7.4.1), and its file is given with `--token-file`.

The server waits until no library has a volume mounted.  At that moment it ends in
order and who supervises it starts it again.  No job notices it, without a DEACTIVATE:
the mount that it asks for meanwhile waits, and the server that comes back serves it.
The order says which volumes, units and jobs it waits for, and how long the server was
away.  The jobs and their users, only if who gives it has `audit.read` too (`operador`,
`admin-librerias` or `auditor`).  `stop` does the same and leaves it stopped: the mounts
that z/OS asks for while it is stopped fail after 30 seconds.

The web does it too: **Servers**, "Restart or stop", with the same role.

**Not during the expiration of RMM** (EXPROC of `EDGHSKP`, 6.2).  What RMM returns to
scratch while the server is away, and for up to a minute after, does not reach it
(`ETAP462W`): those volumes stay private, and nothing is lost, until `SCRDELTA` is run.
If the two came together, run it once the server has been back for a minute: before that it
can end with `ETAP758W` and RC 8, and then it is run again.

- **The deadline** (`--deadline`, 600 seconds if it is not said; a day at most).  When
  it is over **nothing is forced**: the server goes on as it was and the order shows
  which volumes are still mounted and whose job they are of.  A job that keeps its tape
  between steps (`DISP=(,PASS)`, `RETAIN`) has it mounted until it ends.  Give the order
  again when it ends, or with a longer deadline.
- **A site that always has some tape mounted**: with `--hold 5` (10 at most), in each
  try the new mounts wait up to those seconds for the last tapes to be unloaded.  The
  mounts notice it while it lasts.  A tape that is written for hours leaves no such
  moment: wait for it to end.
- **What the API is doing** is waited for like a mounted tape: the check of an image,
  volumes that are added, a volume that goes back.  The order shows it.
- **What is brought from the cloud** (4.3.3) is not waited for: it is cut and the server
  that comes back begins it again from the start.  Its job does not fail: it goes on
  waiting, for longer.  The order says how far it had gone.
- **To cancel it**: `python tools/etape_drain.py cancel`, while it waits.  Ending the
  order with Ctrl+C does not cancel it.
- **How long it may take**.  A mount waits some 30 seconds from when it loses the
  server, and then its job ends (S413).  The server works out how long it would take by
  what its last start took and by the volumes that were added since, and refuses the
  restart if it is over 24: `A RESTART TAKES SOME n S`.  It is above all the number of
  volumes: with a local disk some 5,000 fit, and 10,000 do not.  The first start with new
  volumes, or on a machine just turned on, takes quite longer than the next ones.
  `status` says it before.  `--anyway` accepts it: only if nobody is going to ask for
  tapes in that half minute.
- **Who starts it again**.  The environment variable `ETAPE_SUPERVISOR` says it
  (`NAME:SECONDS`, how long it takes to), which the systemd unit and the Windows task of
  this version and the `docker run` order of `INSTALL.en.md`, 5.2, set.  Without it, it
  is refused (`NOBODY IS KNOWN TO START THIS SERVER AGAIN`).  A systemd unit from
  before: copy from `deploy/systemd/etape-server.service` the lines
  `StartLimitIntervalSec`, `StartLimitBurst`, `ETAPE_SUPERVISOR`, `RestartSec`,
  `RestartForceExitStatus` and `SuccessExitStatus`.
- **The configuration** as it is saved has to be good: if not, the server would not
  start, and the restart is refused with the reason (`IT WOULD NOT START AGAIN`).
  Everything that a start looks at counts: the log file too, the sessions that fit and
  that the new folder of a library is not held by another server.
- **The changes that ETAPESRV has to be stopped for** (units, type, mode, systems or
  libraries) go the way of 2.3.  If the saved configuration has one, the restart is
  refused (`IT WOULD TAKE IN CHANGES THAT ETAPESRV HAS TO BE STOPPED FOR`): a unit that
  was taken out would make the next job that uses it fail.  `--anyway` accepts it: only
  if the change adds units or libraries and does not touch those that z/OS uses.
- Below it is the API (`/api/v1/server/drain`, 7.7), with the permission
  `server.manage`.  The administration journal (7.6) keeps who asked for it and how it
  ended.  While it waits, `GET /api/v1/status` (`drain`), the metric
  `etape_server_draining` (8.2) and the alert `server.draining` (8.3) say so.

The status with which the server ends says it to who supervises it: 80, start it again
now; 0, leave it stopped.  Docker is the exception: with `--restart unless-stopped` it
also starts one that ended with 0.  To leave it stopped, `docker update --restart=no
etape-server` first.  In the container the order is `docker exec etape-server python
/app/tools/etape_drain.py restart`: it is cut when the server ends, and `status`, after
that, says since when the new one is there.

`stop` does not end until the process of the server has ended, if it is of that machine.
If it is of another one or of a container, it says that it does not answer any more: look
there.

A pair of nodes (`ha`, 4.4) does not need it: its drain hands the service to the other.

## 3. z/OS configuration: ETAPECFG

The member that ACTIVATE reads through the `ETAPECFG` DD of the procedure
(`HLQ.ETAPE.CONFIG(ETAPECFG)` in the example; `ETAPECFG.cfg` in the
repository is a commented sample).  80-byte records: `RECFM=FB` (or `F`) and
`LRECL=80`.  With any other format the ACTIVATE is rejected without reading
the member or changing anything: `ETAP751E ETAPECFG IS RECFM=x LRECL=nnnnn,
NOT RECFM=FB LRECL=80`.

### 3.1 Format

- `KEY=VALUE` from **column 1**, with no blanks before the `=`.  There
  may be blanks after the `=` (the value starts at the first character
  that is not a blank), except in `UNITS=` and `DEVICES=`: their range
  follows the `=` at once.
- `*` in column 1: comment; a blank line (columns 1-71) is also valid.
- The value ends at the first blank.  If a key is repeated, the last one
  wins.
- **Any other line rejects the ACTIVATE**: a key that is not in the
  table of 3.2 (it is compared whole: `MODEL=` is not `MODE=`), a key that
  does not start in column 1, a line without `=` or an invalid value of an
  optional key.  Each one gives
  `ETAP529E ETAPECFG LINE nnnn REJECTED: reason - text` (reason:
  `UNKNOWN KEY`, `NOT IN COLUMN 1`, `NO KEY=VALUE` or `INVALID VALUE`)
  and then `ETAP082E`, without changing anything.  Before going back to
  an earlier build, remove the keys that build does not know (for example
  `EMULATOR=`): every build refuses an unknown key (`UNKNOWN KEY`).
- If the `ETAPECFG` DD cannot be opened: `ETAP530E ETAPECFG DD NOT
  OPENED`, and the ACTIVATE is rejected.

### 3.2 Keys

| Key | Values | Default | Required | If it is wrong |
|---|---|---|---|---|
| `SERVERIP` | IPv4 of the server or of the relay (not 0.0.0.0) | - | yes | `ETAP498E SERVERIP MISSING OR INVALID` |
| `SERVERPORT` | 1-65535 | - | yes | `ETAP498E SERVERPORT ...` |
| `SERVERIP2` | IPv4 of the second address (the other node's door, to the same store), the rules of `SERVERIP` | no second address | no; with `SERVERPORT2` | `ETAP529E`; without `SERVERPORT2`: `ETAP618E` |
| `SERVERPORT2` | 1-65535, the port of `SERVERIP2` | - | no; with `SERVERIP2` | `ETAP529E`; without `SERVERIP2`: `ETAP618E` |
| `UNITS` | `LLLL-HHHH` hexadecimal, 0001-FFFF (without 0600; a range may cross 7FFF/8000); opens a range | - | yes (or `DEVICES`) | `ETAP503E UNITS= RANGES INVALID` |
| `DEVICES` | `LLLL-HHHH`, a single range (old form; not together with `UNITS`) | - | yes (or `UNITS`) | `ETAP494E NO VALID UNITS= OR DEVICES=` |
| `LIBRARY` | SMS name of the library, 1-8 characters | - | yes, except stand-alone ranges | `ETAP498E` / `ETAP506E` (in a range) |
| `MEDIANAME` | RMM `MEDIANAME` of its volumes (e.g. `3480`, `3490`, `3590`) | - | same as `LIBRARY` | `ETAP498E` / `ETAP506E` |
| `SCRPOOL` | from 1 to 4 scratch pools separated by commas (the SMS storage group that the mount message names); a library with two media (3490E: MEDIA1 and MEDIA2; 3590: MEDIA3 and MEDIA4) has one group and one VLPOOL for each medium, both here: ETAPE does not see the medium the job asks for, only the pool; in stand-alone, up to 2 | - | yes, except stand-alone ranges | `ETAP491E SCRPOOL MISSING OR INVALID` / `ETAP506E` |
| `DRIVETYPE` | `3480`, `3490` or `3590`: ETAPE checks that each UCB of the range is of that type | not checked | no | `ETAP529E`; UCB of another type: `ETAP254E` |
| `MODE` | `LIBRARY` or `STANDALONE`; only after a `UNITS=` | `LIBRARY` | no | `ETAP521E` |
| `COMPRESS` | `ZOSP` (compresses on z/OS with DFLTCC, one SRB per unit), `ZOS` or `NONE` | no compression | no | `ETAP529E` |
| `WBASPIPE` | 2-8: write pipeline (only with `COMPRESS` other than `ZOSP`) | off | no | `ETAP529E` |
| `SYSTEM` | the system name toward the server: 1-8 of A-Z, 0-9, `@`, `#` and `$` | `CVTSNAME` (the `SYSNAME` of IEASYSxx) | no | `ETAP529E` |
| `EMULATOR` | `YES` or `NO`, the machine gate (2.1): `NO` lets ETAPE activate on a machine that is not of type 1090, not supported in the beta and at the installation's own risk | `YES` (type 1090 only) | no | `ETAP529E` |

Compression messages: `ETAP457I` (DFLTCC in use), `ETAP473I` (with
`ZOSP`, in parallel by SRB) and `ETAP458W` (the machine has no DFLTCC: no
compression); for the pipeline, `ETAP477I` and `ETAP478W` (ignored with
`ZOSP`).  `TESTULDW` is for the
lab only (`ETAP479W` if it is active): do not put it in production.

`SYSTEM`: each ETAPE HELO carries the system name; a server
that does not name systems does not look at it (as today) and one that
does name them accepts only its own.  It is needed only if the system's
`SYSNAME` is not the one the server has configured.  `ETAP591I` (in the
log) says the name, where it comes from, `CVTSNAME` and the sysplex:
always if the name comes from `SYSTEM=`; with the one from `CVTSNAME`,
only with `DEBUG=YES`.  If the server refuses the
connection of the ACTIVATE, `ETAP592E` gives its reason, also state 1,
`VOLUME OR DEVICE IN USE` (another system uses that name, or this
system's previous session has not been withdrawn yet).  An ETAPECFG with
`SYSTEM=` is accepted only by a build that knows it: on another one,
`ETAP529E UNKNOWN KEY` and the ACTIVATE rejected.

`EMULATOR`: after the `=` and its blanks, `YES` or `NO` in capitals and
then blanks only up to column 71; anything else (`no`, `N`, `NO X`, the
line with no value) is `ETAP529E ... INVALID VALUE` and the ACTIVATE is
rejected.  It is read at every ACTIVATE: a member without the line is
`YES` again, even if the previous ACTIVATE had `NO`.  No effect on a
machine of type 1090.  An earlier build does not know it (`ETAP529E
UNKNOWN KEY`): remove it before going back to it.

`SERVERIP2`/`SERVERPORT2`: a second line to the
**same** store (the other node's door; never another server with its own
data).  Both together or neither (`ETAP618E SERVERIP2 AND SERVERPORT2 GO
TOGETHER - ACTIVATE REJECTED`).  Without them, everything as before.
With them:

- `ETAP610I BACKUP IP=nnn.nnn.nnn.nnn PORT=nnnnn` names it, on the line
  after `ETAP440I` (the first address).
- Each ACTIVATE starts with `SERVERIP`.  A new connection that is not
  established (refused, or no answer in 5 s, not in the usual 60) switches
  **all new connections** to `SERVERIP2`, once, with
  `ETAP611W SERVER a.b.c.d:p UNREACHABLE - USING e.f.g.h:q`, and that same
  connection is retried at once on the other line.  It never switches back
  by itself (no flapping): it goes back at the next ACTIVATE or with
  `F ETAPESRV,SERVER,PRIMARY`.  A connection already open stays on its
  line; if that line drops, its I/O ends as always (in error, with no
  repeated writes) and the waiting mounts retry on the new one.
- Only the connect counts: a server (or a door) that answers and refuses
  the HELO does not switch lines (`ETAP592E`).  Before switching because
  of a connect that did not complete in 5 s, ETAPE looks at the socket
  once: if it did complete (ETAPESRV was stopped for a few seconds, for
  example during a dump), it stays on `SERVERIP` without switching.
- A mount whose answer does not arrive in 15 s (a silent line, with no
  close) is treated as a lost session: the session is closed, `ETAP460I
  MOUNT RETRY AFTER A LOST SESSION`, and the mount is repeated on a new
  session, which switches lines if `SERVERIP` does not connect.  Without
  `SERVERIP2` the limit is still 60 s.  If the line is good and it is the
  server that takes more than 15 s to mount, it does not admit the new
  session of the unit until that mount ends: if it ends soon, the mount is
  repeated and goes on; if it has not ended some 45 s after it was asked
  for, it fails (S413) and the job can be run again.  It happens, for
  example, the first time that an image of many GB copied to the folder is
  mounted, which the server reads whole.  It does not happen with a tape
  that it has to read because its folder failed: the mount waits for it
  (4.3.2).
- The store: each HELO asks for the store identity (`CAP_STOREID`); the
  first one that answers after an ACTIVATE is kept in the ECT and a
  different one is refused (`ETAP612E SERVER a.b.c.d:p HAS ANOTHER STORE -
  REFUSED`), because a wrong `SERVERIP2` would send the scratch mounts to
  other data.  With `SERVERIP2`, a server that does not give its identity
  (an earlier build) is also refused (`ETAP613E ... GIVES NO STORE ID -
  REFUSED`); without it, it is accepted as before.  Each of the two at
  most once a minute.  If the first ACTIVATE reaches only `SERVERIP2`, the
  identity kept is that one's: check it with `F ETAPESRV,SERVER`.
- An earlier build does not know these keys (`ETAP529E UNKNOWN KEY`):
  remove them before going back to it.

### 3.3 Ranges

- Up to 8 `UNITS=` ranges, not overlapping, 256 units in total.  Never
  0600 (it is the control session with the server).
- The keys written **before** the first `UNITS=` apply to all ranges;
  each range can give its own right after it (`LIBRARY`, `MEDIANAME`,
  `SCRPOOL`, `DRIVETYPE`).
- A `MODE=STANDALONE` range has no `LIBRARY` or `MEDIANAME` and inherits
  only `DRIVETYPE` (`ETAP520E` if it is wrong).
- A change of ranges is taken at an ACTIVATE with ETAPE idle (`ETAP495I`);
  otherwise, `ETAP496E` and nothing changes.
- Each unit must be a tape UCB in the IODF (`ETAP497E`) and be in the
  `devices` of a server library (section 4.2).

Example, a 3490E library of 32 units, a 3590 one and 32 stand-alone 3480s:

```
*  Server and common values
SERVERIP=192.0.2.10
SERVERPORT=3490
COMPRESS=ZOSP
*  3490E in library LIB3490
UNITS=0800-081F
LIBRARY=LIB3490
MEDIANAME=3490
SCRPOOL=SG3490,SG3490E
DRIVETYPE=3490
*  3590 in library LIB5900
UNITS=0B00-0B1F
LIBRARY=LIB5900
MEDIANAME=3590
SCRPOOL=SG3590
DRIVETYPE=3590
*  3480 stand-alone
UNITS=0D00-0D1F
MODE=STANDALONE
DRIVETYPE=3480
```

Any configuration error rejects the ACTIVATE (`ETAP083E` if it is in the
syntax of `UNITS=`/`DEVICES=` or in the initialization; otherwise,
`ETAP082E`) without touching anything: the member is corrected with the
STC stopped and started again, without IPL.

## 4. Tape server configuration

### 4.1 Start

```
python per_drive_server.py CONFIGURATION.json --host ADDRESS --port 3490 --api-port 3495
```

`ADDRESS` is the one through which z/OS arrives, normally the `SERVERIP`
of ETAPECFG.  Without `--host` it is 127.0.0.1, where z/OS cannot connect.

| Option | Default | What for |
|---|---|---|
| `CONFIGURATION.json` | (required) | The file of 4.2. |
| `--host`, `--port` | `127.0.0.1`, `3490` | Where ETP2 listens (the ETAPESRV sessions). |
| `--api-port` | no API | Port of the API and the web (3495 is the one the tools ask; 0, any free one). |
| `--api-host` | `127.0.0.1` | Another address only with TLS and at least one user (section 7.4; if the users are lost, 7.2.2). |
| `--api-tls-cert`, `--api-tls-key` | - | PEM certificate and key: the API over HTTPS (TLS 1.2 or higher).  A renewed one, in the same files, is taken with no restart (7.1). |
| `--etp2-tls-cert`, `--etp2-tls-key` | - | PEM certificate and key of the ETP2 port, for the systems with `tls` (4.2.1, 4.5.2).  They go with the next one: all three or none. |
| `--etp2-tls-client-ca` | - | The CAs, in PEM, that sign the certificates of the z/OS systems. |
| `--ui-dir` | `web/dist` of the repository | The built web, served at `/ui/`. |
| `--instance-name` | the name of the machine | What the metrics, the alerts and `GET /api/v1/status` call this server (8.2, 8.3): 1 to 64 printable characters.  On a node of high availability, in its `per_drive_node.py run` command. |
| `--keepalive` | `30,10,6` | TCP keepalive of each session (idle time, interval, probes) or `off`: a dead session is noticed in ~90 s; on Linux, in what `--retransmit` says (120 s), which counts instead of the probes (`tcp(7)`). |
| `--request-timeout` | 10 s | Time limit for the first request of a session. |
| `--retransmit` | 120 s | Time TCP retries unacknowledged data before it gives the connection up as lost, or `off` (the system's). |
| `--frame-timeout` | 180 s | Time limit without a byte in the middle of a request (the tape's "MIH"). |
| `--diagnostic-events` | - | New JSONL file of diagnostic events, with no tape data. |
| `--retained-file` | `etape-state/.etape-retained.json` | The file of retained volumes that the server publishes and its RMM agent reads (6.5); only to put it somewhere else. |
| `--umask` | `077` | Linux and POSIX: permissions of the files it creates (the tapes, the journals, the token and the users for its user only; `027` lets the group read, for a backup account).  The token and the user database are always 0600. |
| `--log-level` | `INFO` | Lowest level logged: `DEBUG`, `INFO`, `WARNING` or `ERROR`. |
| `--log-file` | standard error | The log, appended to this file (its folder must exist).  If it cannot be opened, the server does not start: `ETAPE: SERVER NOT STARTED: CANNOT OPEN THE LOG FILE`. |
| `--log-max-bytes` | 0 (no rotation) | Rotates the file when it reaches this size (at least 65,536): `FILE.1` is the previous one, then `FILE.2`... |
| `--log-backups` | 5 | The rotated files kept, 1-100; only with `--log-max-bytes`. |
| `--node`, `--node-dir`, `--door-preamble`, `--watch-parent`, `--ha-acquire`, `--ha-door`, `--ha-api`, `--ha-takeover` | - | High availability (4.4): the node gives them to the server that it starts.  Nobody writes them by hand. |

Standard output is JSON event lines.  The log (one line per event of
each session, `YYYY-MM-DD hh:mm:ss [LEVEL] text`) goes to standard error
or, with `--log-file`, to that file, which the server itself rotates with
`--log-max-bytes` and `--log-backups` (no logrotate needed).  With none of
those options the log is as always: `INFO` on standard error.  The log
options can also go in the configuration file (`logging`, 4.2); the
command line wins over each one.  The log never holds tokens, passwords
or keys.  Keep both outputs: as a service, systemd (its journal) and the
Windows task (its console file) do it, `INSTALL.en.md`, 5.1 and 5.3.  If the API cannot
start, the server says so in one line
(`ETAPE: MANAGEMENT API NOT STARTED: reason`) and **goes on serving
tapes**: the API never stops the tape service.

An error in the configuration file is a single line on standard error and
the server ends with code 2, with no Python traceback: `ETAPE:
CONFIGURATION ERROR: file: reason` (the file that does not exist, the line
and column of malformed JSON, the unknown key with the one it resembles
and the one that is missing, the folder of a library that does not
exist).  The same at start: `ETAPE: SERVER NOT STARTED: reason` (another
instance holds the folder of a library, the port is in use, the
open-files limit is not enough for the configured units).  With code 2 the
service is not tried again by itself: somebody has to look.  A folder that
does not answer (a NAS that is away or still starting) is another matter.  If
it is of a library with `"storage": "network"`, the server starts without that
library and opens it when it is back; it waits for the first one, for up to 5
minutes, and ends with code 1 (4.3.2).  If it is of another one, the server says
so in that same line, `tape_directory "folder" ... cannot be looked at now`, ends
with code 1 and the service is tried again: the systemd unit, up to 25 times in 47
minutes; the Windows task, 5 in 10 minutes.  If the folder takes longer, start it when it
is back (with systemd, `systemctl reset-failed etape-server` first).  It is not a folder
to create.

It is the same with a file of the server in that folder, for example
`.etape-scratch.json` (4.3): one that cannot be read now ends the start with
code 1 (or leaves only its library out of service, if it is a network one and not
the first), and the line names it.  If it goes on when the folder is well, move
that file away or restore it: a library of RMM learns its scratch again from
RMM, and a stand-alone one has none until its volumes are returned (6.4).

Open files: each session is a socket and, when mounted, its image.
On Linux the server raises the soft limit (`ulimit -n`) to the hard limit
when it starts and does not start if the hard limit is not enough for two
files per unit plus 64.  On Windows `select()` watches 510 sessions at a
time: with more units configured it warns at start, and a unit beyond that
waits until another session ends.  A failure of `accept()` (no files, a
network error on the new connection) fails that connection, never the
others: it is reported once per burst on standard error.

Lab switches: the variables `ETAPE_TEST_*`, `ETAPE_FAULT_APPEND` and
`ETAPE_ZREJECT_DIR` exist only for the lab tests (they kill the process
on purpose, reject mounts, keep rejected blocks).  They are read only with
`ETAPE_LAB_SWITCHES=1`; the start warns about the ones present
(`ETAPE WARNING: LAB SWITCHES ACTIVE` or `IGNORED`) and the start line
shows them in `lab_switches`.  Never in production.



### 4.2 The configuration file (schema 2)

Top level: `schema_version` 2, `protocol_version` 2, `libraries` (list)
and the common settings.  A repeated key is rejected.

| Common key | Values | Default | What it does |
|---|---|---|---|
| `sync` | `{"append": bool, "write_through": bool}` (`write_through` requires `append`) | both false | `append`: an FSYN appends the new data to the image instead of rewriting it.  `write_through`: what is written goes to disk as it arrives.  Recommended: both true. |
| `scratch_reclaim` | `{"grace_hours", "quarantine_days", "interval_minutes" (10), "batch" (100), "confirm": "rmm" or "none" (`rmm`)}` | off | Reclaims the space of the volumes that RMM returns to scratch (6.3).  `grace_hours` and `quarantine_days` are required; `null` turns each one off.  `confirm`: with `rmm`, before it reclaims a volume the server asks RMM and reclaims it only if RMM has it as scratch (it needs `rmm_agent` enabled; without it nothing is reclaimed); with `none` what the server knows is enough. |
| `image_scrub` | `{"days": 0.01-3660, "mb_per_second": 1-1000}`, both required | off | The periodic check of the images (6.5): the server reads each image again, at no more than `mb_per_second` MB a second over all the libraries, and compares it with the committed fingerprint of its journal; each image is checked again after `days` days.  One that does not match is handled as in "Check the image".  The guided install asks whether it is wanted and offers 30 days and 20 MB a second. |
| `rmm_agent` | `{"enabled": bool, "pending_every_seconds": 30-86400 (1800)}` | off | The server decides the RMM steps for the retained volumes and ETAPESRV runs them (6.5). |
| `compression` | `{"mode": "none" or "zlib", "level": 1-9, "min_block"}` | `none` | Compression in the server (independent of `COMPRESS` in ETAPECFG). |
| `write_pipeline` | 0 or 2-8 | 0 | Counterpart of `WBASPIPE` in ETAPECFG. |
| `indexed_tapes` | bool | true | Block index of each image (`.VOLSER.etape-index`, rebuilt if deleted). |
| `disk_space` | `{"warn_percent": 1-100, "critical_percent": 1-100, "refuse_scratch_percent": 1-100, "interval_seconds": 5-3600}`, each key optional | 85, 95, off and 60 | The disk space warning of each library (4.3.1): the used percent of the file system of its folder that is a warning and the one that is critical, and how many seconds between two looks, also for the alert `folder.silent` (8.3).  With those keys it only warns.  `refuse_scratch_percent` (not under `warn_percent`; `null`, off): from that percent on, the library takes no new scratch mounts. |
| `logging` | `{"level", "file", "max_bytes", "backups"}`, the values of `--log-level`, `--log-file`, `--log-max-bytes` and `--log-backups`; `file` relative to the file | standard error, `INFO` | The server's log (4.1); each command-line option wins over the file's.  With `ha`, no `file`: each node gives its `--log-file`, never a file of the shared store. |
| `service` | `{"restart": ["command", ...]}`: 1 to 4 commands of 1 to 300 characters, no control characters | none | The commands that restart the server as it is installed.  The server never runs them: the API gives them (`restart_commands` of `GET /api/v1/status`) and the web shows them in "How to apply" of the pending restart notice.  The installer writes it when it installs the service (and takes it out when it could not be installed): `["systemctl restart etape-server"]` on Linux, and on Windows `-Stop` and then `-Start` of `install-etape-service.ps1` (in PowerShell as an administrator).  In Docker it can be added by hand: `{"restart": ["docker restart -t 120 etape-server"]}` (120 s for the orderly stop). |
| `cloud` | object | absent | The S3 store of the copies (4.3.3).  It is changed only in the file. |
| `metrics` | `{"token_file": "file"}`, relative to the file | absent | The token that opens the metrics page and nothing else (8.2).  Without it, the page takes the credentials of the API. |
| `journal_reads` | bool | false | Whether looking at the audit trail or at the administration journal is recorded in that journal too, with who and which filters (7.6).  A download always is. |
| `alerts` | `{"destinations": [...], "repeat_hours": 0-168 (24), "heartbeat_minutes": 0 or 1-1440 (0), "mute": [...]}`, each key optional | absent | Where the alerts are sent (8.3).  Without it the server has them all and sends none. |
| `ha` | `{"heartbeat_seconds" (2), "stop_seconds" (10), "io_seconds" (60), "margin_seconds" (5), "take_seconds", "takeover": "operator", "fence_command": [...], "direct_io" (true)}`, each key optional; `{}` is all of them as they are | absent | High availability (4.4): the server starts only as the child of a node (`per_drive_node.py run`), and holds the store with a lease that it renews every `heartbeat_seconds`.  `take_seconds` is the silence after which the other node may take over: the sum of `stop_seconds`, `io_seconds` and `margin_seconds` (75), and less only with a `fence_command`.  `direct_io` false is only for a test on a local disk. |
| `security` | `{"single_key": bool, "min_password": 12-128, "password_days": 0-3650, "require_addresses": bool}`, each key optional | true, 12, 0 and false | The entrance of the server.  `single_key` false: the single key never opens the API, not before the first user either (7.2.2).  `min_password`: the least characters of a password, 12 or more (7.2.1).  `password_days`: the days after which it has to be changed; 0, never.  `require_addresses` true: the server does not start when a system of `systems` does not say its `addresses` (4.2.1).  It is changed only in the file, and with a restart (2.3). |
| `remount_loop` | `{"enabled": bool, "limit": 2-100, "unmount_s": 0.1-60, "gap_s": 0.1-60, "cooldown_s": 1-3600}`, each key optional | on, 5, 2, 2 and 30 | The remount loop guard (6.1): the mount of a volume that z/OS rejects again and again (a cartridge requested as NL) is refused after `limit` cycles in a row of that volume on that unit, and for `cooldown_s` seconds to that same job (another job that asks for that volume on that unit is served; if the mount does not carry the job's fields, they cannot be told apart and it is refused).  A cycle is a mount unloaded within `unmount_s` seconds, with nothing written, the tape not positioned, nothing read past its first two windows and no file start in the audit trail, and requested again by the same job within `gap_s` seconds.  Before refusing, the mount waits up to 1.5 s for a file start of that volume on that unit (the audit trail comes up to a second late): if one comes, it is served.  **It needs the audit trail** (8): it refuses only while a session of that unit's system has negotiated the audit; with no audit journal (the start line then says `"refuses": false, "because": "no audit journal"`), or for 75 s after an audit exchange (AUDT) that was refused or answered late (the STC stops its audit for 60 s, `ETAP483W`), it does not refuse: it serves the mount and says so in the log (`remount loop not refused`).  Nothing on disk: a server that starts counts from zero.  `"enabled": false` turns it off.  Limits in 6.1. |

Per library:

| Key | Values | What it is |
|---|---|---|
| `name` | 1-8 characters A-Z 0-9 @ # $ | The name (the `LIBRARY` of ETAPECFG). |
| `tape_directory` | folder, relative to the file; must exist | Where its images live. |
| `devices` | `"LLLL-HHHH"` or a list of `"LLLL"`; never 0600; up to 256 | The units of the library (those of its `UNITS=` range). |
| `volumes` | VOLSERs or ranges `"ET9000-ET9149"` | Its inventory (it may start empty and grow through the API). |
| `capacity` | `{"MEDIAn": bytes}`, 0 to 4 TB; the media of its `drive_type` | Optional: the custom capacity of each medium (6.6).  Without it, IBM's. |
| `capacity_bytes` | 0 to 4 TB | Optional: the custom capacity of the base medium (MEDIA1, or MEDIA3 on a 3590); with it alone, the extended medium has twice as much.  0, no limit. |
| `require_vol1` | bool | Requires the VOL1 label in each image. |
| `library_id` | 5 hexadecimal digits, unique | The LIBRARY-ID of the MTL (not in stand-alone). |
| `drive_type` | `3480` (default), `3490E`, `3590` | The type of its units. |
| `max_block` | from 65,535 to 262,144; without it, 262,144 if `drive_type` is `3590` and 65,535 otherwise | The longest block it keeps.  A 3590 accepts blocks of up to 256 KB (z/OS reads it from its RDC); a 3480 or 3490E, 65,535.  A longer block is an error of the job (ERA 4E), never a truncated block. |
| `media` | `{"ECCST": [...]}` (3490E) or `{"EHPCT": [...]}` (3590) | The extended-media volumes. |
| `capacity_mode` | `channel` (default) or `device` | `channel`: counts the bytes as z/OS writes them; `device`: the bytes kept after compression, like a real unit with compaction. |
| `standalone` | bool, false | Stand-alone library: the server is the catalog (6.4). |
| `systems` | list of names from `systems` (only if the file has them, and then required) | The z/OS systems that use it (4.2.1). |
| `storage` | `local` or `network` | Optional: where its folder is (4.3.2).  Without it, what the system says.  `network`, always on a NAS: without its network folder the server starts and serves the other libraries, and it never takes a local disk for it. |
| `cloud` | object | Optional: whether its tapes are copied to the cloud and when they leave the disk (4.3.3).  Needs the common `cloud`. |
| `disk_space` | `{"warn_percent", "critical_percent", "refuse_scratch_percent"}`, each key optional | Optional: its own thresholds for the disk space warning (4.3.1); the missing one, the common one; `"refuse_scratch_percent": null` turns it off here.  `interval_seconds` is only the common one. |
| `scratch_threshold` | `{"MEDIAn": 0-999999}`, the media of its `drive_type`; only in a stand-alone library | Optional: the threshold of the low-scratch warning of each medium (6.4).  A missing medium, the default one: 10 % of its volumes, rounded up (at least 2 when it has two or more; 1 when it has one).  0 turns it off.  Refused in an SMS library: its warning is OAM's (ISMF's Scratch Threshold, `CBR3660A`). |

A name, unit, volume and folder belong to a single library (checked at
load).  The first library is the **primary** one: its `etape-state` keeps
the audit trail, the administration journal, the users and the API token.
Put it on a local disk: without it no library is served (4.3.2).

Example of a 3490E library:

```json
{"name": "LIB3490", "library_id": "19894", "drive_type": "3490E",
 "tape_directory": "tapes3490", "devices": "0800-081F",
 "volumes": ["ET9000-ET9149"], "media": {"ECCST": ["ET9100-ET9149"]},
 "capacity_bytes": 419430400, "capacity_mode": "device", "require_vol1": true}
```

#### 4.2.1 Several z/OS systems

Without `systems` the server belongs to a single z/OS, as always.  With
`systems` at the top level it serves several, each one with its units
(two systems can have the same unit numbers) and its 0600:

```json
"systems": {"SYSA": {"sysplex": "LOCAL", "addresses": ["192.0.2.13"]},
            "SYSB": {"addresses": ["192.0.2.0/24"]}}
```

- The name is the one each z/OS gives in its HELO: its `SYSNAME`, or
  `SYSTEM=` of its ETAPECFG (3.2) if it is repeated or is not the one
  wanted.  Each name belongs to a single system.
- Each library says its systems (`"systems": ["SYSA"]`): with one it is a
  partition (a volume of it requested from another system is refused at
  once: `VOLUME OF ANOTHER SYSTEM`); a stand-alone one can belong to
  several (shared; a tape mounted on one is `IN USE BY SYSTEM ...` for the
  other).  One with RMM and OAM, to a single one.
- `addresses` (optional): the IPv4/IPv6 addresses or
  networks from which that system's HELO may arrive (a network with no
  host bits, `10.1.0.0/16`; an IPv4 address is written as IPv4, without
  `::ffff:`).  The server trusts
  the name it is told; if two z/OS systems give the same one by mistake,
  the list prevents one from entering the other's units.  Without it,
  anyone: when the server listens beyond the loopback it says so at the
  start, `ETAPE WARNING: Z/OS MAY COME FROM ANY ADDRESS AS SYSA: SAY THE
  "addresses" OF EACH SYSTEM IN THE CONFIGURATION ...`.  With `"security":
  {"require_addresses": true}` (4.2) it is a configuration error and the
  server does not start.  Behind a relay the address the server sees is the
  relay's.
  How to protect the connection (the network, this list and TLS): 4.5.
- `tls` (optional; `"off"`, `"optional"` or `"required"`; `"off"` by
  default): whether that system connects over TLS, and `tls_names`, 1 to 8
  certificate names that are valid for it (each 1 to 64 characters A-Z, 0-9,
  dot and hyphen, with no wildcards; by default, the name of the system).
  They need the three `--etp2-tls-*` options (4.1): 4.5.2.
- A HELO that is not accepted ends the ACTIVATE of that z/OS (`ETAP592E`
  with the reason, and `ETAP013E` or `ETAP765W`) and is recorded in the
  server log with its address: `SYSTEM IDENTITY REQUIRED` (a build without
  identity), `INVALID SYSTEM IDENTITY`, `UNKNOWN SYSTEM name` (not in
  `systems`) and `ADDRESS NOT OF SYSTEM name` (it comes from an address that
  is not in its list).  The first one of each address, system and reason has
  its line; those that are repeated in that minute are counted in another (8).
- `GET /api/v1/systems`: each system, its list, its `tls`, whether it is connected
  and its last HELO with the address it came from.

Changing the file: with the server stopped, or from the web/API
(creating, modifying and deleting a library take effect at the next
start; adding volumes, at once).  The API keeps a `.prev` copy before
writing.  What waits for the start is applied with a planned restart
(2.3): no tape jobs, `F ETAPESRV,DEACTIVATE`, restart the server and
`F ETAPESRV,ACTIVATE`.  When the units, the drive type, the mode, the
systems or the libraries change, also, after the DEACTIVATE,
`P ETAPESRV`, change ETAPECFG with the STC stopped (`UNITS=`,
`DRIVETYPE=`, `MODE=STANDALONE` or `LIBRARY=`, `MEDIANAME=` and
`SCRPOOL=` of that library; 3.3) and, before the ACTIVATE, `S ETAPESRV`;
a new unit, also in the IODF (`INSTALL.en.md`, 2.1).  The web says so in
"How to apply", in the pending restart notice.

### 4.3 What the server keeps on disk

Next to the images of each library: `VOLSER.aws` (the cartridge), the
lock `.etape-server.lock` (a single server per folder) and `quarantine/`.
In `etape-state/` of each library:

| File | What it is |
|---|---|
| `.VOLSER.etape-ledger` | Journal of the volume: each mount and commit, and whether it was left half done (DIRTY). |
| `.VOLSER.etape-index` | Block index (rebuilt if missing). |
| `.etape-evidence` | Verified fingerprints of the images: the start takes seconds instead of reading them again. |
| `.etape-scratch.json` | Which volumes are scratch (in stand-alone, the catalog).  In an RMM library, one that is damaged is kept beside as `.etape-scratch.json.unread-TIME` before a new one is written. |
| `.etape-scratch-reclaimed.jsonl`, `.etape-quarantine-purged.jsonl` | Journals of the space reclaim and of the quarantine purge. |
| `.etape-retained.json`, `.etape-rmm-journal.jsonl`, `.etape-rmm-errors.jsonl` | Retained volumes and the RMM steps done. |
| `.etape-replace-approvals.jsonl`, `.etape-replaced.jsonl` | Replacements of retained volumes, approved and done. |
| `.etape-replace-orders.jsonl` | Replacements that the operator ordered in an RMM library, and those cancelled (6.5): who and when. |
| `.etape-released.jsonl` | Retained volumes that the operator released (6.5). |
| `.etape-rolledback.jsonl` | Volumes that the operator took back to their last committed file (6.5): who, when, what was lost and where the original is. |
| `.etape-restored.jsonl` | Tapes that the operator took back from quarantine (6.3.1): who, when, from which folder, and where what the volume was is. |
| `.etape-quarantine.json` | Since when the days of the `-release` folders are counted (6.3). |
| `.VOLSER.etape-writing` | The last mount that wrote, and where its last write inside what the volume had already committed began: it tells which files would come back (6.5). |
| `.etape-standalone.jsonl` | Changes to the stand-alone catalog. |
| `.VOLSER.etape-cloud` | Where the copy of the volume is in the cloud, and its old copies (4.3.3).  Without it a tape that is only in the cloud cannot be mounted: do not delete it. |
| `.etape-prune` | The last list of old copies of `etape_cloud.py prune` (4.3.3). |

The times in these files, and those of the folders of `quarantine/`
(`YYYYMMDD-HHMMSSZ-VOLSER`), are UTC and end in `Z`, as those of the API
and the audit trail.  A time with no `Z` is the machine's local time:
0.1.1 or an earlier version wrote it, and the server reads both.
`.etape-scratch.json` holds both for each volume (`since`, local, and
`since_utc`), because 0.1.1 can only read the first; the image scrub
(`.etape-scrub.json`, 6.5) stays in local time.  When going back to 0.1.1
(`INSTALL.en.md`, 7.3): its purge does not recognise the folders with a
`Z`, which stay and take up space, and, on a machine west of Greenwich, a
volume replaced shortly before and retained again gets its `HOLD` in RMM
later, at most the hours of difference with UTC.

Only in the primary library: `.etape-api-token`, `.etape-cloud-paused` (while
the copies to the cloud are stopped: who stopped them and when),
`.etape-alerts.json` (the active alerts and what each destination was told, 8.3),
`.etape-has-users` (this server has had users: 7.2.2),
`audit/` (audit trail),
`admin/etape-admin-YYYYMM.jsonl` (administration journal; the empty
`admin/etape-admin.lock` beside it says who is writing in it),
in those two folders, the `.gz` and the `.seal` of each archived month (8.4),
`admin/etape-users.db` (users) and `admin/etape-peers.json` (registered
servers).

**Backup.**  The whole procedure is in `INSTALL.en.md`, section 8: how to make it
without stopping the tapes (with a snapshot of the disk or with
`tools/etape_backup.py`) or with the server stopped, how to restore it, what to look
at afterwards on z/OS and in RMM, which keys to change if the disk is lost and how
often to try it.  To copy the folder while the server runs, without a snapshot nor
that tool, is not valid.  What has to be copied:

- `etape.json` and `etape.json.prev`, `setup-answers.json`, `zos/` and
  `logs/` (optional).
- Each library folder: the images `*.aws`, `etape-state/` (the journals,
  the indexes, the fingerprints, the scratch state or the stand-alone
  catalog) and `quarantine/` (optional).
- In the primary library, in its `etape-state/`: `admin/`
  (`etape-users.db` with its `-wal` and its `-shm`, `etape-admin-*`,
  `etape-peers.json`), `audit/`, `.etape-api-token` and `.etape-has-users`.  Of
  the archived months, the `.gz` and the `.seal` too.
- Outside the folder: the whole folder of each library whose `tape_directory`
  is elsewhere (a NAS); the files that the configuration names, if they are
  elsewhere (`token_file`, `secrets_file`, `credentials_file` and `ca_file`);
  the API's TLS certificate and key and the three `--etp2-tls-*` files, and the service
  definition (the systemd unit, with what `systemctl edit` added to it and the
  line of `/etc/fstab` of a network folder, or the options of the Windows task).

The orders of `tools/etape_backup.py`:

| Order | What it does |
|---|---|
| `copy --to FOLDER` | A copy of what changed.  `--config FILE` (or `ETAPE_CONFIG`), `--keep N` (removes those before the last N), `--check` (also reads what was copied already, and writes again what was damaged there), `--also FILE` (one more), `--library LIB=FOLDER` (where a library is in a snapshot) and `--mb-per-second N` (100; 0, no limit). |
| `list FOLDER` | The copies that are there, with their date in UTC (`YYYYMMDD-HHMMSSZ`).  The last one is always the last that was made: if the clock is behind the one before, the new one has the date that follows it, and `list` says when it was made (`made`). |
| `verify FOLDER` | Reads the last copy whole, or the one of `--copy STAMP`.  With the configuration file instead of the folder, the tapes of a server that is stopped or of a snapshot; with one that runs it is refused (also with `ha`).  It changes nothing. |
| `restore FOLDER TARGET` | The last copy, or the one of `--copy STAMP`, in a folder that is empty or new.  `--library LIB=FOLDER` puts it somewhere else and changes that in the configuration.  Run by root, all of it belongs to the owner of the target folder. |

They end with 0 (all is right), 1 (refused, or something is not right: the line `NOT
RIGHT` says what) or 2 (the order is not correct).  Of each tape, `verify` says:

| It says | What it is |
|---|---|
| `good` | Its image is the one of its last committed file. |
| `never mounted` | A tape that was not used yet: it has no journal.  If it also says that it has data, that is right only for one that was brought from elsewhere; if it was used here, it has lost its journal. |
| `in the cloud` | Its image is only in the bucket, and is not in the copy. |
| `RETAINED` | A job was writing it.  Up to its last committed file it is good; the server retains it when it starts and the operator gives it back (6.5). |
| `DAMAGED` | Its image or its journal are not those that were committed.  Of a copy, `copy --check` writes it again from its tape; if that one changed or no longer exists, another copy may have another image of it, and `restore` says which. |
| `MISSING` | It has no image.  In a copy, it could not be read and no earlier one has it. |

In the folder of the copies, `images/LIBRARY/` has each image only once, with its
SHA-256 sum in its name, and `copies/STAMP/`, the state and the configuration of each
copy with its `manifest.json`, which says which images are its own.  Do not delete
anything there by hand: `--keep` removes only what no copy uses.

#### 4.3.1 Disk space

An image grows as z/OS writes to it.  If the file system of a library's
folder fills up, the next write of one of its units ends with an error on
z/OS (the job fails, as with a cartridge that cannot be written).  Adding to a
file (`DISP=MOD`) or writing inside a tape first copies all that is before: it
needs room for that copy while it writes, and the server looks at that before
it starts (below).  A new file after the last one copies nothing with
`sync.append` (4.2; the guided install turns it on); without it, which is the
default, each commit writes the whole tape again and, for a new file too, there
has to be room for another copy of it.  To see it
coming, every `interval_seconds` (60) the server looks at the free space of
the file system of each library's folder, each one by itself and for 5 seconds
at most: a folder that does not answer does not hide the space of the others
(`per_drive_diskspace.py`).

- States: `ok`; `warning`, from `warn_percent` used (85 by default);
  `critical`, from `critical_percent` (95); `unknown`, before the first
  reading or if the folder cannot be read or does not answer (`error`: `its
  folder has not answered in n seconds`; `checked` stays the time of the last
  good reading).  The used percent is what the
  server cannot write, `(total - free) / total`, including what the system
  reserves for itself.
- The thresholds are those of the common `disk_space` (4.2) or the
  library's own (`"disk_space": {"critical_percent": 90}` in its entry).
  Without `disk_space`, the defaults: an older configuration stays as it
  was.
- One line in the log when a worse state is entered and another on the way
  back (none every minute; none at the start if all is well).  A library
  goes back to a better state only one point under the threshold, so a
  folder that hovers at the threshold does not write a line every time:
  `ETAPE WARNING: LIBRARY LIB3490 DISK SPACE WARNING: 86.0 % USED, ...
  FREE OF ... IN folder`, `ETAPE ERROR: LIBRARY ... DISK SPACE CRITICAL:
  ...`, `ETAPE: LIBRARY ... DISK SPACE BACK TO WARNING|OK: ...` and
  `ETAPE WARNING: LIBRARY ... DISK SPACE NOT READ (folder): reason`.  On
  the standard output, a JSON event `disk_space` for each change.
- The API gives it in `GET /api/v1/status` (`disk`: the worst state, the
  last reading and each library's) and in each library of `GET
  /api/v1/libraries` (`disk`: `state`, `used_percent`, `free_bytes`,
  `total_bytes`, `checked`, both thresholds and, if it could not be read,
  `error`).  The web shows it in the Overview (a yellow or red notice with
  the library and its free space, a tile and a column) and on the page of
  each library.
- It is an alert too (8.3): `disk.space`, and `folder.silent` for a folder that
  does not answer.
- The warning only warns: it refuses no mount and no write, and z/OS sees
  nothing new.  On a warning, free space (the space reclaim and the
  quarantine purge, 6.3) or extend the disk before it fills up.
- **To stop taking new tapes** (`refuse_scratch_percent`; off when absent):
  once the disk of a library passes that percent, the server refuses its new
  scratch mounts, and the room that is left is for the tapes that are mounted
  and for those that a job asks for by name, which are never refused for
  this.  The job that asks for a scratch tape ends as when the library can
  give none: in one of RMM, the STC tries others and the mount fails
  (`ETAP593W UNIT dddd MOUNT vvvvvv REFUSED ST=1 LIBRARY ...: ITS DISK IS TOO
  FULL` for each one, and `ETAP213E`), and the volumes are still SCRATCH in
  RMM; in a stand-alone one, `ETAP524W` and `ETAP213E`.  Better a new one that
  does not start than all those that write cut by a full disk.  It goes away
  by itself, one point under the percent; the STC does not try a refused
  volume again until ten minutes later.  Each change leaves a line in the log
  (`ETAPE ERROR: LIBRARY ... TAKES NO NEW SCRATCH MOUNTS: ITS DISK IS AT 97.0 %
  (refuse_scratch_percent 97)`), and while it lasts it is the alert
  `scratch.refused` (8.3), the metric `etape_library_scratch_refused` and
  `refusing_scratch` in the API's `disk`.  A percent that is already passed at
  the start counts from the first reading.
- **A write that does not fit.**  Before it copies a tape to add data to it or
  to change them, the server looks whether there is room for the copy, for
  what the other copies on the same disk still have to write and for a margin
  (an eighth of the copy, 256 MB at most).  If there is not, or if the disk
  fills in the middle of the copy, it refuses the write, deletes what it had
  copied and says so in the log (`ETAPE ERROR: VOLUME ET9038 IS NOT WRITTEN: IT
  NEEDS A COPY OF n BYTES, AND ITS DISK HAS n FREE: THE VOLUME IS AS IT
  WAS`).  The job ends with a write error; the tape stays as it was, free, and
  is not retained.  Make room and run the job again.  If the same mount had
  already written something that is not committed, the copy is not refused for
  the margin, it is tried: to refuse it would lose what was written just as a
  full disk does.  If the disk fills, what was copied is deleted and the volume
  is retained, as with any write that was cut (6.5).

#### 4.3.2 The folder on another machine (NAS)

A library's folder can be on a local disk or in a network folder (SMB or
NFS).  In the configuration, a network library always has `"storage": "network"`
(a Windows path `\\machine\share` counts as network without it).  With it:

- A NAS that is not mounted never looks like an empty library: the server does not
  take a local disk for it.
- If its folder is missing at the start, the server serves the other libraries and
  opens that one when it is back (below, "If the folder is missing at the start").
  Without it, the server does not start.

**The first library, on a local disk** (the first one of the configuration), and the
configuration file too.  It has the users, the token, the audit trail and the
identity of the server: without it no library is served.

The web and the API look at the folder of a new library before they take it: mount it
first.  Until the server serves it, they do not add volumes to it either if it has no
`etape-state` (503): the NAS does not have its disk.

In a network folder the server also does this:

- What a job writes is flushed to the file server, read back from it and
  compared, every 8 MB (less per tape with more than 64 mounted) and always
  when z/OS orders a synchronize.  If it is not what was written, the job ends
  in error instead of taking it as good.  On NFS, and where the file cannot be
  read past the cache, each write is flushed.  It costs speed: measure it
  first.
- The server needs, at the top level of the file (4.2), `"sync": {"append": true, "write_through": true}`, which is
  what the installer writes.  Without it, every synchronize writes the whole
  tape and reads it back, and the start says so.
- A volume that was mounted when the server went down is read whole before it
  is taken as good.
- Before it serves the folder it tries it in `etape-state` (create, append, rename),
  and does not serve it if anything fails.
- On Linux it does not serve one that is mounted with options that can lose data or
  locks without an error, and names them: `soft`, `softerr`, `nolock`,
  `nocto` and `local_lock` in NFS; `nobrl`, `nostrictsync` and `cache=loose` in SMB.
- A read that is cut with the connection is made again, for up to 30 seconds, and
  the job does not notice (in the log, `a read that its folder cut was made
  again`).  If the folder is not back in that time, the request fails and the tape
  is not taken as damaged.
- While the folder does not answer, the server does not know what there is in it,
  and does not take that silence for an empty folder: a mount is refused for the
  moment and the volume stays as it was.  With copies in the cloud, the state of the
  library becomes `failing`, and the place shown of each tape is the one from before
  the cut (4.3.3).
- On NFS 4, a cut of seconds can take the lock of the file that is being written.
  What was being written is written again and the job does not notice (in the log,
  `the file server took its lock back`).

**One server for each folder.**  The lock of the folder is kept by the file server,
and it is lost when the file server restarts or the network is away for long.  The
server looks at it every 5 seconds and takes it again (`the folder lock was lost with
the connection and is taken again`).  Each start also leaves its name in
`etape-state`:

- A server that finds there the name of another machine that did not end well
  waits 12 seconds before it writes anything.
- A server that sees that another one has taken its folder writes nothing more and
  ends with exit status 2: `ANOTHER SERVER HAS TAKEN folder`.  If its folder does
  not answer it, it sees it when the folder answers again, and before it writes
  anything more.  A node of high availability (4.4) leaves its name too, and a
  server without `"ha"` sees it in the same way.
- What it had already given to the system before that silence: on NFS 4 the system
  drops it; in SMB it can still reach the folder, which is the other one's by then.

Never start a second server on the same folder, not even to try it: if the first
one has lost the lock at that moment, the second one takes its place.  For two
machines that take over from each other, `"ha"` (4.4).

**`ANOTHER SERVER HOLDS`**, in a start that is refused or as the reason of a library
that is missing, says whose the folder is.  After the network is cut, the file server
can keep for a while the lock of the connection that was cut, although its server is
no longer there: on NFS 4, 90 seconds; in SMB, between 11 and 27 minutes in our tests,
and it can be up to 2 hours.  If that server ended in order, the start knows it and
serves.  If not, check that it no longer runs and start later, or restart the file
service of the NAS, which lets it go.

**The users database** can be in that folder.  In SMB from Linux the server keeps a
small file beside it, `etape-users.db.lock`, that must not be deleted.  Run
`etape_users.py` on the machine of the server.

**On Linux, the mount.**  It is one line of `/etc/fstab`: the first one here is
for SMB (package `cifs-utils`), the second one for NFS (`nfs-common` or
`nfs-utils`).

```
//nas.example/tapes     /mnt/tapes  cifs  vers=3.1.1,hard,uid=etape,gid=etape,file_mode=0600,dir_mode=0700,credentials=/etc/etape-nas.cred,_netdev,nofail  0  0
nas.example:/vol/tapes  /mnt/tapes  nfs   nfsvers=4.2,hard,_netdev,nofail  0  0
```

- `hard`: a job waits for the folder as long as it takes.  Without it, SMB gives
  an error after a while.
- `uid`, `gid`, `file_mode` and `dir_mode`, in SMB: the files belong to the
  server's user, and only it can read them.  There the mount decides the
  permissions, not the server: without these options, other users of the machine
  can read the API token and the users database, and the server says so once at
  each start (`can be read by others than its owner`).  In NFS the NAS says whose
  they are: the folder has to belong there to the numbers that `id etape` gives.
- In NFS, root has usually no rights in the folder (`root_squash`, which is the
  default and can stay): look into it and run the tools with `sudo -u etape`.
  Otherwise they say `cannot be opened by this user: run this as the account of the
  server`.
- In NFS, if this machine reaches the NAS through another one (NAT, as a virtual
  machine or a container can), the export also needs `insecure`: without it the mount
  is refused.
- `/etc/etape-nas.cred`: `username=` and `password=`, each in a line of its own
  (and `domain=`, if there is one).  It belongs to root, with mode 0600.
- `_netdev` and `nofail`: the folder is mounted after the network, and the
  machine starts although the NAS does not answer.
- Not `x-systemd.automount`: it is not tried with ETAPE, and the unit below, which
  tries the mount again, needs a normal one.  Such a folder that could not be mounted
  counts as not mounted (`NOTHING IS MOUNTED ON ...`).
- The kernel, in SMB: 6.17 or later, or a distribution's kernel that has the fix
  of September 2025 for renaming a file over another (`smb: client: fix data loss
  due to broken rename(2)`).  Without it, a file that is replaced while something
  reads it can be lost, and the server replaces its state files that way.  In
  December 2026 the 6.6 and 6.12 branches did not have it.  `uname -r` gives
  the version; the changelog of the kernel's package says what it has.

Then, `sudo systemctl daemon-reload` and `sudo mount /mnt/tapes`.

**The folder of each library**, inside the network one, has another one in it,
`etape-state`:

```
sudo -u etape mkdir -p /mnt/tapes/LIB3490/etape-state
```

In the configuration, `"tape_directory": "/mnt/tapes/LIB3490"` and `"storage":
"network"`.  `etape-state` is where the server keeps what is its own, and what tells it
that this folder is the library's and not the one of a NAS that has not mounted its
disk yet: without it, it does not open it.  A library that already worked has it, and
in a new one the web, the API and the installer make it too.

**On Linux, a unit of its own tries the mount again.**  The NAS can be back later than
this machine (after a power cut, for example), and a mount that fails is not tried
again by itself.  Write this in `/etc/systemd/system/etape-mount.service`:

```
[Unit]
Description=ETAPE: mounts /mnt/tapes, as many tries as it takes
Wants=network-online.target
After=network-online.target

[Service]
ExecStart=/bin/sh -c 'until systemctl start /mnt/tapes; do sleep 15; done'

[Install]
WantedBy=multi-user.target
```

And with `sudo systemctl edit etape-server`, these lines for the server.
`mnt-tapes.mount` is the mount of `/mnt/tapes`; for another folder,
`systemd-escape -p --suffix=mount FOLDER` gives the name.  If the folder has a hyphen,
that name has a `\x2d`: write it the same way in `After=`.

```
[Unit]
After=mnt-tapes.mount

[Service]
ReadWritePaths=-/mnt/tapes
```

Then, `sudo systemctl daemon-reload` and `sudo systemctl enable --now etape-mount`.

- The server does not wait for the NAS: it starts when the try of the mount that is
  under way ends, well or not (systemd cuts it after 90 seconds, unless it was told
  otherwise), and serves the other libraries.  `journalctl -u 'mnt-tapes.mount'` says why
  it is not mounted.  `systemctl stop etape-mount` ends the tries.
- The hyphen of `ReadWritePaths=` lets the service start although the folder does not
  exist.
- When the machine is shut down, the server stops before the folder is unmounted.
- Do not put this folder in `RequiresMountsFor=` of the unit, which is for the
  disks of this machine: with the NAS away the service would not start, and
  nothing would try again.
- **What is not tried yet with ETAPE:** that the service sees a folder that is mounted
  after it started (systemd says that it does), and starting it with the folder mounted
  and a NAS that does not answer.  If `findmnt /mnt/tapes` says that it is mounted and
  a minute later the library is still out of service, restart the server when no job
  writes.

**A service with the lines of an earlier version** (`ExecStartPre=+/bin/sh -c
'until systemctl start ...'` and `TimeoutStartSec=infinity`) serves no library until
the NAS is back.  Make the unit above and, with `sudo systemctl edit etape-server`,
delete those two lines and put the hyphen in `ReadWritePaths=`.

**If the configuration file is in the network folder** (the whole data folder there),
the server does have to wait for it: without that file it ends with code 2 and the
service is not tried again.  Then the unit of its own is not needed, and these two go
with the lines of the server.  Take that folder out of `RequiresMountsFor=` too, with
`sudo systemctl edit --full etape-server` (the installer does not put it there).

```
[Service]
ExecStartPre=+/bin/sh -c 'until systemctl start /mnt/tapes; do sleep 15; done'
TimeoutStartSec=infinity
```

In a container: `INSTALL.en.md`, 5.2.

**Before using it**, with the folder empty or with tapes (the first one only
touches a folder of its own, which it removes at the end; the other two leave
`etape-storage-crash.dat` in the folder: remove it, and the journal, when you
finish and before you repeat them.  `journal.txt` goes on a disk of this
machine, never in the folder you are trying; it is made first, and if it cannot be,
nothing is left in the folder):

```
python tools/etape_storage.py FOLDER
python tools/etape_storage.py FOLDER --crash-write journal.txt
python tools/etape_storage.py FOLDER --crash-verify journal.txt
```

The first says whether it can be used, how fast it writes and how long each
write takes.  The other two check that the file server does not confirm data
it has not stored: with the second one running, restart the file server, and
the third looks for what is missing.  If anything is, do not use it for
tapes.  The second one ends by itself at `--max-mb` (10240 MB): if it says so and the
file server had not been restarted yet, nothing was tried; remove the two files and
begin again with more.  On the file server: an SMB share has to honour the flushes it is asked
for (the option is often called `strict sync`), and an NFS export has to be
`sync`, never `async`.  A power cut of the file server cannot be tried from
here: its cache has to survive one.

If the folder stops answering, its units wait and those of the other
libraries go on:

- If it is back within a minute, the jobs go on and notice only the wait.
- A job that **writes** ends after that minute with an I/O error, and its volume
  is retained (6.5): what there was since the last synchronize cannot be taken
  as good.  In SMB, a connection to the file server that is cut ends it sooner; in
  NFS the job goes on if the connection comes back.
- A job that **reads** waits as long as it takes (`ETAP310W`, 9.2) and goes on
  by itself when the folder is back (`ETAP311I`): tried with a folder that was away
  for seven minutes.
- A job that **asks for a tape** waits between half a minute and a minute and a
  half: if the folder is back before that, the job goes on; if not, it ends with
  S413 (`ETAP460I`, `ETAP052E`) and can be run again when the folder answers.
  The unit is free.
- A tape that was mounted when its folder failed is read whole before it is
  mounted again (minutes, for one of many GB).  The server does it by itself; a
  job that asks for it meanwhile waits as long as it takes, and the console says so
  with `ETAP633I` and `ETAP634I`, the same messages as for a tape that comes from
  the cloud.  It can be cancelled as there (4.3.3).
- If what it asks for is a **scratch** tape of a stand-alone library, the mount
  waits about 30 seconds and then fails (`ETAP524W`, `ETAP213E`).  The scratch mounts
  of the other libraries go on.

**If the folder is missing at the start** of the server, the other libraries are served
all the same.  One that does not answer delays the start by some 25 seconds; one that
answers but does not move on (a NAS whose disks have stopped), by 2 minutes.  The server
tries the missing one again every 15 seconds, or after a longer pause if the last try
worked for long in the folder (10 minutes at most), and puts it in service when its
folder is back: nothing has to be restarted, and nothing done on z/OS.  If several are
missing, the one that is back may wait until another one is tried.  What says so:

- the log, `LIBRARY LIB3490 IS NOT IN SERVICE: reason`, and every 10 minutes while it
  goes on; when it is back, `LIBRARY LIB3490 IS IN SERVICE: IT WAS MISSING FOR ...`;
- the web, in the Overview and on the page of the library; `GET /api/v1/libraries`, in
  `state` and `missing`; and `GET /api/v1/status`, in `libraries_missing`;
- the alert `library.missing` (8.3) and the metric `etape_library_open` (8.2).

The reason is one of these five:

| Reason | What happens | What to do |
|---|---|---|
| `unreached` | Its folder does not answer, does not exist or lets nobody in. | Look at the NAS, the network, the path and the permission of the service's account on the share. |
| `not_mounted` | The folder is on a disk of this machine: the network share is not mounted on it. | Mount it.  If it is and the reason is still there a minute later, restart the server: a container does not see what is mounted on the machine after it started (`INSTALL.en.md`, 5.2). |
| `empty` | The folder answers, but has no `etape-state`: a NAS that has not mounted its disk yet, or another folder. | If the library had tapes, **make nothing in it**: wait for the NAS, or correct the path.  Only if it is new, make `etape-state`, as above. |
| `held` | Another server has it, or one of another machine that ended without letting it go, or a high-availability node (below). | Stop the other one: this one takes it when it is let go.  If none runs there any more, restart this one (2.3) once the file server has let the lock of the other one go, not before (the times, above, in `ANOTHER SERVER HOLDS`): it takes it as it starts.  If it is still `held` after that, restart it later.  If the other one has to serve it, take it out of the configuration file of this one. |
| `failed` | It answers, but it could not be opened: the options of the mount, no permission to write, a file that cannot be read; or it has not moved on for 2 minutes (`HAS NOT MOVED ON`). | The log says what.  Correct it; the server tries it again by itself.  If it does not move on, look at the disks of the NAS.  With a file that always fails in the same way and that it can do without, it comes in at the third try: the log says which one and, if it lacks something, so does the alert `library.partial` (8.3).  If it is the lock of a connection that this same server lost (`OWN LOST CONNECTION`), wait: it comes in when the NAS lets it go. |

**If the server is restarted while a library of RMM is missing**, run `SCRDELTA` when it
is back, or `SCRFULL` if it was missing for more than three days in all, even if the log
does not ask for it (6.2): it counts the scratch notices, and the time that the library is
missing, from that start.

**The libraries of a store with `ha` (4.4) never go in a server without it.**  If a node
serves them, this one ends as it starts with code 75 (`A NODE HOLDS THE LEASE OF THIS
STORE`).  If it sees that later, when a folder is back, it takes none of those that it
misses, nor those of other stores, until it is started again: take those libraries out of
its configuration first.  Only the first library of the store tells that there is a node:
if that is the one that does not answer, this server can open the others, and both would
write the same tapes.  If the node ended without letting the store go, a normal start
warns in the log and takes them; one that is back later, or in a start that waited for
the first library, is not taken, nor are the others that come back (`A NODE HAD THE LEASE
OF THIS STORE`): if that node runs no more, restart this server.

While it is missing, on z/OS:

- The ACTIVATE goes as always, and its units are left online.
- A job that asks for a tape of it **waits**, with no limit, as with a library that is
  switched off: `ETAP633I` and, every five minutes, `ETAP634I`.  The console does not
  say why; the log of the server does.  When the library is back, the mount is done by
  itself.  The job can be cancelled, and the unit is free again; also with
  `F ETAPESRV,FAIL,UNIT=dddd` (if it answers `ETAP320W`, repeat it).  A step that does
  not open the tape (`IEFBR14`) does not wait that long (4.3.3).
- A job that **was reading** a tape of it when the server restarted waits too
  (`ETAP310W`, 9.2) and goes on when it is back (`ETAP311I`).  One that was writing ends
  in error, as in every restart (9.3).
- A job that asks for a **scratch** tape of it does not wait: the mount fails
  (`ETAP213E`; before it, `ETAP593W` for each tape that is tried, or `ETAP524W` in a
  stand-alone library).  RMM does not change.  Run it again when the library is in
  service.  In a library of RMM, the tapes that were tried (up to four in each mount)
  are not offered again for 10 minutes: if there are no others, the mount fails with
  `ETAP467I` and `ETAP553E` although RMM has scratch tapes.  Run it again after that time.
- A tape of it that RMM returns to scratch stays PRIVATE in the server.  When the
  library opens, or when the server stops if it is still missing, the log says how many
  there were and which job to run (`SCRDELTA` or `SCRFULL`: 6.2).

In the web and the API, what is asked of it or of a tape of it is refused with 503 and
the reason.  Its retained volumes are not listed nor counted (`GET /api/v1/retained`
names it in `libraries_missing`), nor are its tapes in the page Cloud: nothing is known of
them until it is back.

**If the missing one is the first**, the server waits for it for up to 5 minutes,
without listening to z/OS or to the web, and ends with code 1; systemd, Docker or the
task of Windows starts it again, and it goes on waiting.  If another server has it when
it is back, this one does not take it away: it waits at least a minute for the other one
to let it go, and ends the same.  Meanwhile no library is served: that is why it goes on a
local disk.  With `ha` (4.4) all the folders have to be there, as always: without one, the
server does not start.

A job that adds to a tape (`DISP=MOD`) makes the server copy first what the tape
had: with a slow folder and a tape of several GB it takes minutes.  z/OS gives up
a request that passes 60 s with no answer at all, so the server tells it that it
goes on while the copy moves, up to about seven minutes (the log says `goes
on`).  For larger tapes, a new file is better than extending the last one,
but not as the first use of that tape after a restart of the server if reading
it whole takes more than those seven minutes: the OPEN of a new file waits for
that first reading, and the job would fail.

The server's stop waits 60 s for the units and 45 s for what
its services save as they close; if the folder still does not answer, it lets go the
libraries of the other folders, ends with exit status 1 and names what was left; the
next start checks their volumes.

**On Linux, with a tape that is being written, the stop does not end by itself.**
What is left to write waits inside the system until the folder answers, and
nothing ends a process that waits there, not even `SIGKILL`.  With an SMB folder
that was away for seven minutes, `systemctl stop` took 397 s: it came back two
seconds after the folder.  With tapes that were only read it took 102 s, with the
folder still away.  Until the process ends, it keeps that folder locked, and
another server that wants it is refused with `ANOTHER SERVER HOLDS`.  The libraries
of the other folders are free within two minutes; the log says which ones (`LET
GO: ... STILL HELD: ...`), and another server whose configuration leaves the locked
ones out can serve them.  With fewer libraries or units the configuration of z/OS
changes too (4.2).  What to do:

1. Bring the file server back.  The process ends at once.
2. `systemctl start etape-server`.  The service may be `failed` with the result
   `timeout`: that is the long stop, and the start clears it.  The volumes that
   were being written are checked and, if anything is missing, retained (6.5).

`umount -f` does not help, in SMB or in NFS (tried in both): the process stays the
same.  If the file server is not coming back, only a restart of the machine ends the
process.  After it, the server starts without that library (if it is not the first) and
serves the others.

Leave the folder out of the antivirus and the indexer.  With the server as a
Windows service, the service's account needs permission on the share: use the
`\\machine\share` path, not a drive letter.

#### 4.3.3 A cloud level (S3)

The server can keep a copy of each closed tape in an S3-compatible object
store (a provider's or your own) and, if you want, take the tapes that are not
used off the disk.  The tape that z/OS reads or writes is always on the
library's disk: the cloud is behind it.

**1. The bucket.**  One for ETAPE, with a key that can, in that bucket, list,
read, write and delete objects and create and abort multipart uploads.  The
permission to list is needed: without it the store gives the same answer for an
object that is missing and for one that is forbidden.  If the bucket keeps
versions, the key must also be able to read the versions of the objects (on AWS,
`s3:GetObjectVersion`): the server asks for each copy by its version, and without
that permission none is taken as good.  Accepted classes:
`STANDARD`, `STANDARD_IA`, `ONEZONE_IA`, `INTELLIGENT_TIERING` and
`GLACIER_IR`; the archive ones, with hours of wait, are not.  Put no rule in the
bucket that deletes or archives ETAPE's objects.  One is worth having: the rule
that aborts multipart uploads not finished after 7 days; a copy that is cut can
leave parts that no list shows and that you pay for.  And in a bucket that keeps
versions (with some providers, every one), another: the rule that removes, after the
days you choose, the versions that are **not** the last one of their object.  Without
it, what `prune` deletes is only marked, and you go on paying for it.  `probe` says
whether the bucket keeps versions.

**2. The configuration.**  At the top level of the file:

```json
"cloud": {"endpoint": "https://s3.eu-west-1.amazonaws.com",
          "region": "eu-west-1", "bucket": "tapes",
          "credentials_file": "cloud.json"}
```

and in each library that copies:

```json
"cloud": {"copy": true, "copy_after_minutes": 60}
```

| Key of `cloud` | Values | Default | What it does |
|---|---|---|---|
| `endpoint` | `https://host[:port]` | required | The store.  `http` only to a loopback address. |
| `region`, `bucket` | text | required | The store's. |
| `prefix` | text that ends in `/` | `etape/` | What goes before each object. |
| `addressing` | `path` or `virtual` | `path` | Whether the bucket goes in the path or in the host name. |
| `credentials_file` | JSON file | the variables `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` and `AWS_SESSION_TOKEN` | `access_key_id` and `secret_access_key`, and if needed `session_token`, `proxy_user` and `proxy_password`.  Readable only by the server's account.  It is read again when it changes, with no restart. |
| `ca_file` | PEM file | the system's | The authorities of your own store; with it, only those are accepted.  One that signs the store's certificate needs `keyUsage` (below).  It is read again when it changes, with no restart: put the new one beside the old one, in the same file, before the store changes its certificate. |
| `proxy` | `http://host:port` | none | The outgoing proxy. |
| `storage_class` | those above | `STANDARD` | The class of the images. |
| `checksum` | `sha256` or `none` | `sha256` | `none` for a store that keeps no sums; `probe` says it. |
| `mb_per_second` | 0 or more | 0, no limit | What all the copies together may use.  Bringing a tape back is not limited.  With the tapes on a NAS a limit is worth having: the copies read them through the same network that the jobs use. |
| `transfers` | 1 to 16 | 2 | Copies at a time. |

| Key of `cloud` in a library | Values | Default | What it does |
|---|---|---|---|
| `copy` | bool | true | Copies the library's tapes. |
| `copy_after_minutes` | 0 to 43200 | 60 | How long it waits since the tape was last used. |
| `behind_hours` | hours, up to 8760 and longer than `copy_after_minutes` | 24 | The `behind` warning: a closed tape has been without a copy for longer than this. |
| `evict` | `{"start_percent", "stop_percent", "min_age_hours"}` | absent | With it, when the disk goes over `start_percent` (80) it takes off the least used copied tapes down to `stop_percent` (70), never one used in the last `min_age_hours` (24; at least 0.25).  Without it, no tape leaves the disk by itself. |

**An authority of your own** that signs the store's certificate needs the `keyUsage`
extension, which `openssl` does not add by itself.  A store with a certificate
signed by itself does not need it: that certificate is the `ca_file`.  Without it, Python 3.12 takes the authority, but
Python 3.13 and later, also the container's, refuse it (`CA cert does not include
key usage extension`), and nothing is copied.  These orders make an authority
and the store's certificate, and every version takes them:

```
openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=Tapes authority" -addext "keyUsage=critical,keyCertSign,cRLSign" -keyout ca.key -out ca.pem
printf "subjectAltName=DNS:store.example\nauthorityKeyIdentifier=keyid\n" > store.ext
openssl req -newkey rsa:2048 -nodes -subj "/CN=store.example" -keyout store.key -out store.csr
openssl x509 -req -in store.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 825 -extfile store.ext -out store.pem
```

`ca.pem` is the `ca_file`; `store.pem` and `store.key` go in the store.  For an
address instead of a name, `subjectAltName=IP:192.0.2.20`.

**3. Try it** before starting, with the file already in place:

```
python tools/etape_cloud.py --config FILE probe
```

It writes and deletes small objects under `probe/`, with the same requests that
the server makes.  It says whether the store can be used, which permission the
key does not have and which `checksum` to set.  If it ends with
`DO NOT USE IT`, do not go on.  Then restart the server (2.3).  In every order
of this tool `--config FILE`, the server's configuration, goes before the order;
without it, the tool takes the file that the variable `ETAPE_CONFIG` names.

**What is copied.**  The tapes that are written, closed and with their journal
in order.  Not the scratch, retained or blank ones.  Each copy is checked with
the journal's fingerprint before it is taken as good.  `GET /api/v1/cloud` and
the "Cloud" page of the web say how each library is: `ok`, `behind` or
`failing`, with the last error.  A library that does not copy
(`"copy": false`, or no `cloud` and tapes still there) is always `off`: its last
error is shown, but it writes no `CLOUD FAILING` line.  A failure of the cloud never stops a tape that
is on the disk.  On the first day, a library with tapes from before can show
`behind`: it counts from the time each tape was closed; it goes back to `ok` when
they are copied.  **Stopping the copies** (in the web, or
`POST /api/v1/cloud/pause` and `/resume`) lasts until somebody starts them again,
also across a restart; a tape still comes back when a job asks for it.

**What is recorded.**  In the log, one line for each change of state of a
library: `ETAPE ERROR: LIBRARY LIBSA CLOUD FAILING: code: text`, `ETAPE WARNING:
LIBRARY LIBSA CLOUD BEHIND: VOLSER, CLOSED SINCE time, HAS NO COPY` and `ETAPE:
LIBRARY LIBSA CLOUD BACK TO OK`; and, from the daily check of the bucket, `ETAPE
ERROR: LIBRARY LIBSA: THE CONFIGURED STORE DOES NOT HAVE THE ONLY IMAGE OF n
TAPES: ...`, which has to be looked at at once.

What fails in one tape does not stop the others: the log names it (`ETAPE VOLSER
STAYS ON THE DISK, AND IS TRIED AGAIN IN n MINUTES: ...`), it is in the queue of
the "Cloud" page with its error, and it is tried again, later each time, or
before if a job needs that room.  The same goes for a tape whose ledger cannot be
read (`VOLSER not looked at`, `VOLSER could not be copied`): it stays on the disk
until it can be.  What fails in one library does not stop the others either: if
its folder does not answer for two minutes, that library goes to `failing` with
the code `NotLookedAt`, and comes back by itself when the folder answers.

On the standard output, one JSON event each:

| Event | When |
|---|---|
| `cloud_state` | A library changes its state (`state`, `previous`, `oldest`, `error`). |
| `cloud_copied` | A tape has its copy (`volume`, `bytes`). |
| `cloud_evicted`, `cloud_not_evicted` | A tape left the disk, or could not (`by`, `reason`). |
| `cloud_recalled`, `cloud_recall_failed` | A tape came back, or did not. |
| `cloud_nothing_to_evict` | The disk is over its limit and no tape can leave it. |
| `cloud_check` | The daily check finds (or finds no more) tapes whose only object is missing or archived. |
| `cloud_elsewhere` | At the start: tapes that are only in another `endpoint` or `bucket` (`count`, `volumes`). |
| `cloud_paused`, `cloud_resumed` | The copies stop or go on (`by`). |

**A tape that is only in the cloud.**  It leaves the disk by an operator's
order ("Remove from the disk" in the web) or by `evict`.  When a job asks for it,
the server brings it whole and the mount waits: the console says so with
`ETAP633I` and, every five minutes, with `ETAP634I`.  The job can be cancelled
while it waits, and the unit is free again; also with
`F ETAPESRV,FAIL,UNIT=dddd` (if it answers `ETAP320W`, repeat it).  To avoid the
wait, bring it back from the web beforehand.  If the server stops meanwhile, the
mount goes on waiting and completes when it is back; `ETAP634I` does not tell the
two apart: if the wait grows long, look at the server.  With `SERVERIP2`, such a
stop usually moves the connections to the second address (`ETAP611W`).  If it
cannot be brought (the object is missing, there is no room on the disk, or the
cloud does not answer for 30 minutes), the mount is refused with the reason
(`ETAP593W`) and the volume does not change.  There is room if, with the tape on it,
the disk stays below `critical_percent` or with 20 GiB free.

A step that asks for the tape and does not open it (`IEFBR14`) does not wait that
long: z/OS gives up after 90 seconds on a 3480, 3 minutes on a 3490E and 6 on a
3590 (`IEF696I`).  The step ends well, ETAPE frees the unit (`ETAP350W`) and the
tape goes on coming: a job that waits behind it gets it when it arrives.  A
`CANCEL` does not shorten that wait: z/OS accepts it (`IEE301I`) and does not
look at it until the allocation ends.  To end it sooner, `F
ETAPESRV,FAIL,UNIT=dddd`.

A tape cannot leave the disk until 15 minutes after its last use.  After a start
of the server, neither can those used since the start before: the server does not
know at what time their last session ended.

**A scratch tape that is only in the cloud** comes back by itself, unless the
reclaim (6.3) makes it blank: z/OS is going to write it.  As no job waits for it,
it takes room from nobody: it comes only while the disk stays below its warning
(`warn_percent`) and below `start_percent`, no tape leaves the disk for it, and
if a job needs that room it gives it up (`ITS RECALL STOPS`).  If it does not
fit, the log says so once: `NOBODY WAITS FOR IT, AND WITH IT THE USE OF THE DISK
WOULD PASS n %`.

**A folder that does not answer** does not stop the other libraries.
`GET /api/v1/cloud` and the list of volumes give the last that was known of its
tapes and, in `places_age`, how many seconds ago that was (`null`: it has not
answered since the server started, and the counts are `null` too); the log says it
once: `where the tapes of library LIBSA are is not known now`.  A tape whose files
give an error when they are read counts as `unknown` ("Not known now" in the web),
not as `missing`, and while it lasts `recall-all` refuses.  It also refuses while a
library is out of service (4.3.2); the others can be named one by one.  With or
without a cloud, so do the ledgers of a stand-alone library's list (`ledgers_age`)
and the saved configuration (`GET /api/v1/config`, `age`); in `GET /api/v1/retained`
the volumes of that library are `LEDGER_UNREADABLE` until it answers.  Neither
what a library out of service has in the cloud nor its retained volumes are given until it
is back (4.3.2).

**If it is the folder of the first library**, which also holds the users, the
administration journal and the audit trail, the tapes of the other libraries go
on, and so do `/health` and `/ready`, but not the administration.  With users
every other request is answered 503 within seconds, the sign-in too: nobody comes
in without being checked.  Without them, what is looked at goes on with the token,
and the changes, `/admin-log` and `/audit` are a 503.  Nothing has to be restarted:
it all goes on by itself when the folder answers.  To keep the administration when
the file server fails, put the first library on a local disk.  If it is missing at the
start, the server serves none (4.3.2).

**Old copies.**  The server never deletes an object.  When a tape is written
again, its earlier copy stays in the bucket until an operator removes it:

```
python tools/etape_cloud.py --config FILE prune LIBRARY                lists them
python tools/etape_cloud.py --config FILE prune LIBRARY --yes CODE     deletes those
```

The first lists those that can be deleted and why and, at the end, the order
that deletes them, with the code of that list.  The second deletes only what
that list offered: what became old later stays, and so does what can no longer
be deleted.  Only the code of the last list is taken.  For some volumes only:
`prune LIBRARY VOLSER VOLSER-VOLSER`.

Read the list before you delete.  A copy that is old here may be the only image
of that tape on another server that works with a copy of this folder (a trial, a
cloned machine), and that cannot always be seen from here.  The last copy that
the bucket has of a volume (`IT IS THE LAST COPY`) is offered only when you ask
for the list of that volume, or of a range that has it.

If the bucket has copies of another server, `prune` deletes nothing
(`NOTHING IS DELETED`).  The copies that this folder does not know come first
(`not known here`), with their volume, their time and who made them:
`MACHINE:FOLDER`.  With `--host MACHINE` or `--host MACHINE:FOLDER` you say that
they are of this server too.  It is needed when the machine or the folder has
another name now (give the earlier one), when the folder came back from a backup
or when a copy of this server was cut (give the present one).  Before you use it,
check that the other server is no longer there or does not need those copies.

So that nobody deletes them before a term, use Object Lock with the bucket's
default retention.

**Checking the copies:** `verify` asks for each one; `verify --read` reads them
whole (and the provider charges for that output).

**Losing the disk of a library.**  With the server stopped, from the
configuration file and an empty folder:

```
python tools/etape_cloud.py --config FILE rebuild LIBRARY --into FOLDER          shows which copies it would use
python tools/etape_cloud.py --config FILE rebuild LIBRARY --into FOLDER --yes    uses them
```

The new folder has to belong already to the server's account (with the Linux
service, `chown etape:etape FOLDER`).  Run as root, `rebuild` and `prune` give what
they make to the owner of the folder; if it is root's, `rebuild` says so.

In an empty folder, the first writes nothing: it says for each volume which copy it
would use, of what time, and which machine and folder made it.  If the folder still
has the state of a volume's copy and it is that same copy (a damaged journal, a
bucket copied to another store), it builds it at once, without `--yes`.  Look at it before you add
`--yes`: if a copy of this folder was used somewhere else, the last copy of a
tape may be its own.  With `--host MACHINE:FOLDER` only those of that server are
used, and with `--copy GENERATION`, for one volume, an earlier one.

With `--yes` it makes each volume's journal again from its newest copy and says
when that copy was made: **what was written after that time is lost**.  The
images come when they are mounted, or at once with `--images`.  It lists the
volumes that have no copy.  If the folder of the first library was lost, the
server has a new identity and z/OS refuses it until the next ACTIVATE.  A single
volume: `rebuild LIBRARY VOLSER --into FOLDER`.

If it says `THE BUCKET HAS A LATER IMAGE`, the last copy of that tape was cut
just before its end: its image is whole in the bucket, but without what
identifies it, and `rebuild` does not use it.  To use it, before `--yes`, download
that object with the store's own tool and leave it in the folder as
`VOLSER.aws`: `rebuild` does not touch that volume and the server mounts it.
That image does not say which server sent it: if there was a trial or a cloned
machine, it may be its own.

**A folder restored for a trial, or a cloned machine,** has the same identity and
writes its copies in the same place, among production's.  Give it another
`prefix` in `cloud` before its server starts.  `"copy": false` is not enough: its
`prune` and `rebuild` would see production's copies as its own.  With the same
machine name and the same folder, the two servers cannot always be told apart.
In Docker, give it another `--hostname` too.

**A volume with a damaged journal and a copy in the cloud** is not replaced: the
server answers `COPY IN THE CLOUD: REBUILD VOLSER`.  With the server stopped,
move away (do not delete) its image `VOLSER.aws`, if it is there, and its
journal `etape-state/.VOLSER.etape-ledger`, and rebuild that volume: it comes
back as in its last copy.  The same brings back one that was left `MOUNTED`,
`DIRTY` or `RECOVERY` and whose image was damaged, if its copy is its last
committed file: the server says so when it refuses the order (6.5).

**Changing `endpoint` or `bucket`.**  Each tape remembers in which store its copy
is.  Those on the disk are copied again to the new one; those that are only in
the earlier one cannot be mounted, and the server says so when it starts: `ETAPE
ERROR: LIBRARY LIBSA: THE ONLY IMAGE OF n TAPES IS IN ANOTHER ENDPOINT OR
BUCKET...`, with the library in `failing` (`OnlyElsewhere`).  Before the change,
bring every tape to the disk with `recall-all`.  Or copy the whole bucket to the
new one and, with the server stopped and the configuration already changed, run
`rebuild LIBRARY --into` the library's own folder.  The versions of the objects may
be others in the new bucket: it does not matter, because each image is compared with
its fingerprint before it is used.  If it is already changed,
putting the earlier one back recovers them.

**Taking the cloud out, or going back to 0.1.3 or earlier.**
First every tape on the disk; without that, those that are only in the cloud
cannot be mounted:

```
python tools/etape_cloud.py --config FILE recall-all
```

When it says that all of them are on the disk, take `cloud` out and restart.
0.1.3 and earlier do not know the keys `cloud` and `storage` (of the server and
of each library) and do not start with them: before going back to one of them,
take out both.

### 4.4 High availability: the takeover and `fence_command`

With `"ha"` in the configuration the server runs as the child of a node
(`per_drive_node.py run`); the node that holds the lease
serves and the other waits.  A node that dies entirely (the machine
powered off or hung) leaves its epoch unreleased and nobody takes it by
itself: the operator takes it, on the standby node.

```
python per_drive_node.py takeover CONFIG --ha-port P --confirm-down NODEA [--powered-off] [--operator NAME]
```

(like `status`, `drain`, `release` and `resume`, it is given on the machine of that
node: `--host` takes only a loopback address, 7.4.2)

or `POST /api/v1/ha/takeover {"confirm_down": "NODEA", "powered_off": false,
"operator": "..."}` on the node's HA API (token only).  Seven checks in
order; the first that fails is the answer and nothing is changed:

1. the node is on standby (no server, no restart pending, out of
   maintenance);
2. the newest epoch belongs to the named node and is not released;
3. its counter does not advance during 2H + 1 s of unbuffered reads
   (**no override**: while the counter advances there is no takeover,
   whatever the operator says);
4. the holder's door does not answer on the door line that it is the
   holder, nor that it is starting its server (**no override**); if it
   answers that it is restarting it (`RESTARTING`: its supervisor lives,
   its server does not), it refuses only while the silence seen by this
   node is shorter than T_take + 10 s (85 s by default) and the operator
   gives neither `--powered-off` nor a `fence_command` ending with 0 (it
   is then run here, only once): `HOLDER a IS RESTARTING (SILENT s S) -
   WAIT n S MORE OR STOP ITS NODE`.  A node that lost its path to the
   store (a cable, the SMB session) with its machine and the door line
   fine answers this way for ever: its restart waits to read the lease.
   After that time the takeover goes on without declaring anything;
   before it, stop that node (its `per_drive_node.py run` process, with
   Ctrl+C or its service, on its machine: its door no longer answers) or
   let the `fence_command` take its access away; `--powered-off` is also
   valid, but it is the operator's word about a node that has just
   answered.  If its store comes back after the takeover, its supervisor
   reads the new epoch and stays on standby;
5. the silence seen by this node reaches T_take (75 s by default), or the
   operator says `--powered-off`, or the `fence_command` ended with 0 (on
   Linux, with the store in a network folder, the silence is not enough: see
   below);
6. the `fence_command`, if there is one, ends with 0 within 30 s
   (otherwise: `FENCE COMMAND FAILED RC=n`; with `--powered-off` it goes
   on, with a warning);
7. the echo qualification of the lease reads: only a warning.

Once accepted, the node starts its server with the next epoch (`from.how`
`operator`, the operator, `powered_off`, `fenced` and the silence in the
record) and says `ETAPE HA: NODE b TAKES OVER EPOCH n FROM a (OPERATOR o,
SILENT s S|POWERED OFF|FENCED)`; the new server reads everything again
from disk, reads in full each volume that was left MOUNTED, retains the
DIRTY ones and says `ETAPE HA: NODE b SERVES EPOCH n (m VOLUMES OF EPOCH
n-1 VERIFIED, k RETAINED)` (k: all the volumes retained at start).  Both
lines go to the administration journal (`ha.takeover`).  The writers that
were in flight on the dead node end with an I/O error (no repetition) and their
volume is retained; the readers come back by themselves.
`--powered-off` is a statement by the operator: if the machine was only
frozen and comes back, its server falls at the first attempt to write or
at the next heartbeat (exit 76, nothing written), except a write that had
already passed its check before freezing.

**On Linux, with the store in a network folder mounted with `hard`, configure a
`fence_command`.**  The silence of the old node, however long, is not enough
there.  If it only lost its path to the NAS, its system keeps what was left to
write and can send it when the path is back, minutes or hours later, also into a
tape that this node has written again since then: that tape would be damaged.
Ending the server on that machine does not avoid it.  The `fence_command` has to
take away its access on the NAS or power the machine off.  Without one, use
`--powered-off` only if the machine is really powered off.  The takeover does not
check this.

The metrics and the alerts with two nodes: 8.2 and 8.3.

**The certificates of the nodes** (`--tls-cert`, `--tls-key` and `--tls-ca` of
`per_drive_node.py run`).  Each node looks at its three files every 30 seconds
and takes the new ones with no restart: the open lines go on and the next ones
use the new ones.  It checks them first, and if they are not good it goes on with
the ones before and says so.  When one has 30 days or less, the node that serves
has the alert `certificate.ending` (8.3).  The one that waits has no alerts: its
log says it, once a day (`ETAPE WARNING: CERTIFICATE node ENDS IN n DAYS`), and so
does `GET /api/v1/ha` of that node, in `warnings` and `certificates`.  Look at
both.  That of the authority is changed in three steps, each one on both nodes
before the next one begins:

1. The new authority, added to the file of `--tls-ca`, which then has the two.
2. The certificate and the key of each node, signed by the new one.
3. The old authority, out of the file.

The two authorities have to have different names (Subject): with the same one,
TLS may try only the wrong one, and the doors no longer understand each other.

**The `fence_command` contract** (`"ha": {"fence_command": ["program",
"arg", ...]}`, a list of strings): ETAPE ships no script.

- It is run by the node that takes over, once, after checks 1-4 (or
  inside 4, when the holder's door answers `RESTARTING` and T_take + 10 s
  have not passed yet: its 0 ends that veto), with three more arguments,
  in this order: the name of the old node, the address of its door
  (`HOST:PORT`, the one in the record; empty if it has none) and its
  epoch.  No input; its output goes to the node's error log.
- It has 30 s; if it does not end, it is killed and counts as a failure.
- **Exit 0 means "the old node can no longer write to the store"**: its
  access to the shared folder withdrawn on the NAS (the account or the
  address of that machine without permission on the share), or the
  machine powered off by its management (IPMI or the hypervisor).  It
  must return 0 only when it has checked this.  Any other code is a
  failure.
- With it the takeover does not wait for T_take (check 5) and
  `take_seconds` can be smaller than T_stop + T_io + margin (the loader
  accepts this only with a `fence_command`).  With a `fence_command` that
  fails there is no takeover except with `--powered-off`.
- It must be idempotent: the operator may ask for the takeover again.
- Example (Windows, a NAS with SMB and SSH; the names are the customer's):
  `"fence_command": ["powershell.exe", "-NoProfile", "-File",
  "C:\\etape\\fence.ps1"]`, and `fence.ps1` takes away from machine
  `$args[0]` its access to the share and checks that it no longer has it
  before `exit 0`.

### 4.5 Protecting the connection with z/OS

ETP2, the connection between ETAPESRV and the tape server, carries the
tape data.  While nothing is turned on, it goes in clear text and with no
authentication: the network protects it (**level 1**).  **Level 2**, TLS
with z/OS AT-TLS, is **off by default** and is turned on system by system.

#### 4.5.1 Level 1: the network and the address list

**The network.**
- Only the z/OS LPARs should reach the server's ETP2 port: a network
  segment (or a VLAN) between the z/OS OSAs and the server, and the
  server's firewall opening the ETP2 port only to the z/OS addresses (the
  firewalld, ufw and netsh commands: `INSTALL.en.md`, 2.2; the guided
  install's `NEXT_STEPS.txt` has them filled in).  With two nodes (4.4),
  the port between doors only to the other node.
- `--host` with the address of the interface that faces z/OS, not
  `0.0.0.0` if the machine has other networks.
- The API and the web on `127.0.0.1`, or over HTTPS and with users (7.1,
  7.2).
- **The tape data travels in clear text.**  ETP2 must not cross networks
  that are not trusted; for a remote site, level 2 or an encrypted
  network tunnel (the customer's).

**The address list per system.**  With `systems` (4.2.1) each system can
say from which addresses or networks its HELO arrives:

```json
"systems": {"SYSA": {"addresses": ["192.0.2.21"]},
            "SYSB": {"addresses": ["192.0.2.0/28"]}}
```

- A server of a single z/OS can also declare it (`"systems":
  {"SYSA": {"addresses": [...]}}`, with each library `"systems": ["SYSA"]`):
  the name is the one that z/OS gives in its HELO, its `SYSNAME` or the
  `SYSTEM=` of its ETAPECFG (3.2).  **Without `systems` the server does
  not check who connects.**  The quick install (`tools/etape_setup.py`)
  asks for the name and the addresses and writes the configuration so,
  with `SYSTEM=` in the ETAPECFG it makes; on Windows, the firewall rule
  only from those addresses.
- A HELO of a system that arrives from another address is refused before
  the session is opened.  On z/OS: `ETAP592E UNIT dddd HELO REFUSED ST=5
  ADDRESS NOT OF SYSTEM SYSA` (at most one a minute, and always the one of
  the ACTIVATE) and, at the ACTIVATE, `ETAP013E SERVER NOT CONNECTED -
  ACTIVATE TO RETRY`.  On the server, the line of the refusal with the
  address.  `GET /api/v1/systems` gives the last HELO of each system and
  where it came from.
- **Its limits:** the address is the one TCP sees; behind a relay, a NAT
  with a proxy or a load balancer it is theirs (and the list no longer
  tells systems apart).  Anyone on the same segment can use an allowed
  address.  The list encrypts nothing.

#### 4.5.2 Level 2: TLS with AT-TLS (off by default)

**What it gives.**  Encryption and integrity of ETP2; authentication of
both sides (z/OS checks the server's certificate and the server checks
z/OS's); and the identity of each system by its certificate (its CN is the
system name), which also works behind a NAT, a relay or a container,
where the address list does not.

**How.**  On z/OS, the transparent TLS of Communications Server (AT-TLS):
a Policy Agent policy encrypts the connection that ETAPESRV already opens.
ETAPESRV and ETAPECFG do not change.  On the server, each system states
its mode:

| Mode | Accepts |
|---|---|
| `off` (default) | Only ETP2 in clear text, as today.  A TLS connection for that system is refused: `TLS NOT ENABLED FOR SYSTEM n`. |
| `optional` | Clear text and TLS.  To move from one to the other without interrupting the service; not for production. |
| `required` | Only TLS with a certificate of the system.  In clear text: `TLS REQUIRED FOR SYSTEM n`; without a certificate: `CERTIFICATE REQUIRED FOR SYSTEM n`. |

In any mode, a certificate that belongs to another system is refused
(`CERTIFICATE NOT OF SYSTEM n`) and, if the system has `addresses`, the
address is still checked.  A single port for everything: the server tells
a TLS connection from a clear-text one by its first byte.

**Not yet with high availability** (4.4).  z/OS then comes in through a
door, which does not end TLS: a node, or a server with `--door-preamble`,
does not start with `tls` nor with `--etp2-tls-*`, and says so.

**Not proved yet with the AT-TLS of a z/OS.**  The server was tested with
programs in the place of z/OS; the z/OS part of this section comes from the
IBM manuals.  Try it first in `optional`, with a system whose tapes can wait.

**Requirements on z/OS.**
- ICSF active (the elliptic-curve ciphers, AES-GCM and TLS 1.3 need it)
  and, if the CSFSERV class is defined, READ for the STC's user to
  CSF1DVK, CSF1GAV, CSF1GKP, CSF1PKS, CSF1PKV, CSF1SKD, CSF1SKE, CSF1TRC,
  CSF1TRD and CSFOWH.  ICSF starts before the Policy Agent.
- The Policy Agent (`S PAGENT`; sample procedure EZAPAGSP of SEZAINST)
  and syslogd, where AT-TLS writes its messages.
- `TCPCONFIG TTLS` in the TCP/IP profile and the SERVAUTH profile
  `EZB.INITSTACK.sysname.tcpname` with the infrastructure applications
  allowed (sample EZARACF of SEZAINST).  **Do not allow ETAPESRV**: that
  way it never connects in clear text before the policy is loaded.
  Activating TTLS affects all the applications of that stack while the
  Policy Agent has not loaded the policy: plan it.
- The STC's user (the one of the STARTED class) owns the key ring.

**RACF** (batch TSO; SYSA, ETAPESTC and ETAPRING are sample names):

```
/* 1. ETAPE CA on z/OS: signs the client certificates */
RACDCERT CERTAUTH GENCERT -
  SUBJECTSDN(CN('ETAPE ZOS CA') O('COMPANY')) -
  NISTECC SIZE(256) KEYUSAGE(CERTSIGN) -
  NOTAFTER(DATE(2031-12-31)) WITHLABEL('ETAPEZOSCA')
/* 2. Client certificate of SYSA: CN = the system name */
RACDCERT ID(ETAPESTC) GENCERT -
  SUBJECTSDN(CN('SYSA') O('COMPANY')) -
  NISTECC SIZE(256) KEYUSAGE(HANDSHAKE) -
  NOTAFTER(DATE(2028-12-31)) WITHLABEL('ETAPESYSA') -
  SIGNWITH(CERTAUTH LABEL('ETAPEZOSCA'))
/* 3. The CA of the server certificate (PEM uploaded as text) */
RACDCERT CERTAUTH ADD('ETAPE.SRVCA.PEM') TRUST WITHLABEL('ETAPESRVCA')
/* 4. The key ring of the STC */
RACDCERT ID(ETAPESTC) ADDRING(ETAPRING)
RACDCERT ID(ETAPESTC) CONNECT(ID(ETAPESTC) LABEL('ETAPESYSA') -
  RING(ETAPRING) DEFAULT USAGE(PERSONAL))
RACDCERT ID(ETAPESTC) CONNECT(CERTAUTH LABEL('ETAPEZOSCA') -
  RING(ETAPRING) USAGE(CERTAUTH))
RACDCERT ID(ETAPESTC) CONNECT(CERTAUTH LABEL('ETAPESRVCA') -
  RING(ETAPRING) USAGE(CERTAUTH))
/* 5. Let the STC read its key ring */
PERMIT IRR.DIGTCERT.LISTRING CLASS(FACILITY) ID(ETAPESTC) ACCESS(READ)
SETROPTS RACLIST(FACILITY) REFRESH
SETROPTS RACLIST(DIGTCERT DIGTRING) REFRESH
/* 6. The z/OS CA for the server */
RACDCERT CERTAUTH EXPORT(LABEL('ETAPEZOSCA')) -
  DSN('ETAPE.ZOSCA.PEM') FORMAT(CERTB64)
```

- Without ICSF with PKCS #11, `RSA SIZE(2048)` instead of
  `NISTECC SIZE(256)`.
- Instead of step 5, READ can be given to `ETAPESTC.ETAPRING.LST` in the
  RDATALIB class.
- With the company's PKI, its root CA instead of the two in this example.
- The file of step 6 is downloaded as text to the server: it is its client
  CA.

**The AT-TLS policy** (the file that `TTLSConfig` names in the image
configuration of the Policy Agent; one rule for each server address,
`SERVERIP` and, if there is one, `SERVERIP2`):

```
TTLSRule                       ETAPE_ETP2          # SERVERIP:SERVERPORT
{
  Jobname                      ETAPESRV
  RemoteAddr                   192.0.2.10
  RemotePortRange              3490
  Direction                    Outbound
  Priority                     255
  TTLSGroupActionRef           ETAPE_GRP
  TTLSEnvironmentActionRef     ETAPE_ENV
}
TTLSGroupAction                ETAPE_GRP
{
  TTLSEnabled                  On
  Trace                        2                   # 6 while testing
}
TTLSEnvironmentAction          ETAPE_ENV
{
  HandshakeRole                Client
  EnvironmentUserInstance      0                   # + 1 if the ring changes
  TTLSKeyringParms
  {
    Keyring                    ETAPESTC/ETAPRING
  }
  TTLSEnvironmentAdvancedParms
  {
    SSLv3                      Off
    TLSv1                      Off
    TLSv1.1                    Off
    TLSv1.2                    On
    TLSv1.3                    On
    CertificateLabel           ETAPESYSA
    HandshakeTimeout           10
  }
  TTLSCipherParms
  {
    V3CipherSuites4Char        13021301C030C02FC02CC02B
  }
}
```

- `Jobname` is the job name of the STC.  The policy names TLS 1.2 and
  TLS 1.3 because their defaults change with the level of z/OS: in z/OS 3.1
  both are off by default; in z/OS 3.2 TLS 1.2 is on by default, unless
  TLS 1.3 is turned on.  Without a cipher list, AT-TLS offers none.
- `ResetCipherTimer` at 0 (its default) while TLS 1.2 is used: in the middle
  of a session it would be another handshake, which the server does not
  take: that session ends.  With TLS 1.3 it is a change of keys, which it
  does take.
- If the server certificate carries a DNS name,
  `HostReferenceIdDNS name` in `TTLSEnvironmentAdvancedParms` makes z/OS
  check the server name too.

**On the server.**  Per system, in `systems`:

```json
"systems": {"SYSA": {"tls": "required"},
            "SYSB": {"tls": "optional", "tls_names": ["SYSB.COMPANY.EXAMPLE"]}}
```

- `tls`: `off` (default), `optional` or `required`.
- `tls_names`: the certificate names that are valid for that system (the
  DNS names of its SubjectAltName or, if it has none, its CN); by default,
  the system name.
- And at start, the PEM files: `--etp2-tls-cert` (its certificate),
  `--etp2-tls-key` (its key) and `--etp2-tls-client-ca` (the z/OS CA of
  step 6).  The server only reads them.  A system with TLS without the
  three is a configuration error; one that is missing, a key that is not the
  certificate's, or a certificate that has expired or whose first day has not
  come: `ETAPE: SERVER NOT STARTED: ETP2 TLS: ...`.  The three with no system
  that uses TLS are a warning, and so is a key that every user of the machine
  can read (`... CAN BE READ BY OTHER USERS OF THIS MACHINE`).
- The certificate of the server is signed by the company's CA, or by one
  made for this: that of step 3.  With `openssl` (the name and the address,
  those of the server):

```
openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=ETAPE SERVER CA" -addext "keyUsage=critical,keyCertSign,cRLSign" -keyout srvca.key -out srvca.pem
printf "subjectAltName=DNS:tapes.company.example,IP:192.0.2.10\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\n" > etp2.ext
openssl req -newkey rsa:2048 -nodes -subj "/CN=tapes.company.example" -keyout etp2.key -out etp2.csr
openssl x509 -req -in etp2.csr -CA srvca.pem -CAkey srvca.key -CAcreateserial -days 825 -extfile etp2.ext -out etp2.pem
```

  `srvca.pem` is uploaded to z/OS (step 3); `etp2.pem` and `etp2.key` are
  the first two options.  `etp2.key`, only for the server's user.
- Changing `tls` or `tls_names` needs a restart of the server.  The three
  files do not: the server looks at them every minute and, if they have
  changed and are valid, uses them for the new connections (`ETP2 TLS FILES
  TAKEN AGAIN`).  If they are not (a key that the server's user cannot read
  yet, a certificate whose first day has not come), those before go on, it
  says so (`ETP2 TLS FILES CHANGED AND NOT TAKEN`, with the reason, once a day
  while it lasts), and it tries again every minute.  It is also the alert
  `zos.tls` and `not_taken` in `GET /api/v1/systems`.

**What the server says in its log.**

| Line | What it is |
|---|---|
| `ETP2 HELO device=0600 system=SYSA peer=... tls=TLSv1.3/TLS_AES_256_GCM_SHA384 cert=SYSA sha256=...` | A session over TLS.  In clear text, the line ends at `peer=`. |
| `ETP2 TLS HANDSHAKE FAILED peer=... reason=...` | A handshake that did not end, with the reason.  One a minute for each address and reason, with the count of the others. |
| `ETP2 HELO failed ... cause=...` | A session that was refused, with the text of `ETAP592E`.  One a minute of each address, system and reason, and the others are counted in another (8). |
| `ETP2 TLS HELLO ON A SERVER WITHOUT ETP2 TLS peer=...` | z/OS encrypts and the server does not have the `--etp2-tls-*` options. |
| `ETAPE WARNING: ETP2 TLS CERTIFICATE EXPIRES 2028-12-31 (29 DAYS)` | Once a day, from 30 days before: the certificate of the server, that of a system (`CERTIFICATE OF SYSTEM n`) or a client CA (`CLIENT CA ...`). |

The clear-text sessions of a system with TLS and the refusals that repeat
are also the alert `zos.tls` (8.3); the counts and the expiry dates, metrics
(8.2).  The audit journal (8) has the first TLS session of each system since
the start (`TLS_SESSION`) and the refusals (`TLS_REFUSED`, at most one a
minute for each system and reason), with the address and the fingerprint of
the certificate.

**Checking.**
- `pasearch -t` (z/OS UNIX): the rule ETAPE_ETP2 loaded.
- `D TCPIP,,NETSTAT,CONFIG`: AT-TLS active in the stack.
- `NETSTAT ALLCONN` (the connids of ETAPESRV) and `NETSTAT TTLS CONN connid
  DETAIL`: the rule, the version and the cipher of each connection;
  `D TCPIP,,NETSTAT,TTLS`, the groups.
- syslogd with `Trace 6`: EZD1281I (the rule) and EZD1283I (the TLS
  handshake) per connection.
- On the server: the line of each HELO with the version, the cipher and
  the certificate, and `GET /api/v1/systems` with how many sessions of
  each system go in TLS (`sessions_tls`) and in clear text
  (`sessions_plain`), the last certificate that it showed and its last
  refusal.

**What the operator sees when something does not match.**

| On z/OS | Why | What to do |
|---|---|---|
| `ETAP592E ... TLS REQUIRED FOR SYSTEM n` | The system is `required` and the connection arrived in clear text: the z/OS policy is missing or does not match (Jobname, address, port). | Review the policy, `F PAGENT,REFRESH`, `F ETAPESRV,ACTIVATE`. |
| `ETAP592E ... CERTIFICATE REQUIRED FOR SYSTEM n` | TLS without a client certificate: the key ring does not have the personal certificate, or it is not DEFAULT and the policy does not say `CertificateLabel`. | Connect the certificate to the key ring, `EnvironmentUserInstance` + 1, `F PAGENT,REFRESH`, ACTIVATE. |
| `ETAP592E ... CERTIFICATE NOT OF SYSTEM n` | The certificate belongs to another system (its CN or its DNS names are not the system, nor are they in `tls_names`). | The right certificate in the policy, or `tls_names` on the server. |
| `ETAP592E ... TLS NOT ENABLED FOR SYSTEM n` | z/OS encrypts and the server has the system in `off`. | `optional` or `required` on the server, or remove the rule. |
| EZD1286I in syslogd (EZD1287I in the TCP/IP joblog with `Trace 1`) with an RC, and `ETAP013E` | The TLS handshake failed: certificate expired (401), unknown CA (435), no version (412) or cipher (402) in common, ICSF stopped (455), time limit (5004, 5005).  The server gives the reason in its log. | Depending on the RC: the certificate, the CA in the key ring (TRUST, `SETROPTS RACLIST(DIGTCERT DIGTRING) REFRESH`), the policy, ICSF. |
| EZZ4248E and `ETAP013E` | TCP/IP is waiting for the Policy Agent's policy (`TCPCONFIG TTLS`). | Start the Policy Agent; with EZZ4250I, ACTIVATE. |

None of these refusals leaves a unit unusable or needs an IPL or a restart
of ETAPESRV: a mount that does not get a session is retried for about
30 s (`ETAP460I`) and then the job ends with its mount error and the unit
is free; once the cause is fixed, the ACTIVATE (if it failed) and the
following mounts work.

**Moving to TLS, step by step.**  The server reads `tls` only when it
starts: steps 2 and 6 are each a planned restart (2.3), with no tape jobs:
`F ETAPESRV,DEACTIVATE`, restart the server and `F ETAPESRV,ACTIVATE`.
ETAPECFG does not change, nor does the STC have to be stopped.
1. The certificates (RACF and the server) and the policy written, not
   loaded.
2. The system in `optional` in the configuration, the three
   `--etp2-tls-*` options, and the planned restart.
3. The policy in the Policy Agent (`F PAGENT,REFRESH`).  New connections
   are already encrypted.
4. With no jobs running, `F ETAPESRV,DEACTIVATE` and `F ETAPESRV,ACTIVATE`
   so that all the sessions are rebuilt in TLS.
5. `GET /api/v1/systems`: all the sessions of the system in TLS and with
   their certificate.
6. The system in `required`, and the planned restart.  Until it is done the
   server goes on in `optional` and takes clear text: `GET /api/v1/systems`
   has to say `"tls": "required"` for that system.  `Trace` back to 2.

**Renewing a z/OS certificate.**  The new one with `GENCERT` (another
label) and `CONNECT` to the key ring; in the policy, the new
`CertificateLabel` and `EnvironmentUserInstance` + 1; `F PAGENT,REFRESH`.
New connections use the new one and the open ones go on with the old one
until they close; to change them all, step 4 above.

**Going back.**  First the system to `optional`, with a planned restart of
the server; then the rule out of the policy (`F PAGENT,REFRESH`); then
`off`, with another one, and its `tls_names` out of the configuration: with
`off` they are a configuration error and the server does not start.  Never
remove the rule while `GET /api/v1/systems` says `"tls": "required"`: every
mount would end in error.

**Notes.**
- **With two addresses** (`SERVERIP2`, 3.2), a TLS handshake that fails, or
  that does not end in 5 seconds, is for ETAPESRV a connection that was not
  made: all the new connections go to `SERVERIP2` (`ETAP611W`) and do not
  come back on their own, but with the next ACTIVATE or with `F
  ETAPESRV,SERVER,PRIMARY`.  A HELO that is refused (`ETAP592E`) does not
  change the address.  The policy has a rule for each address, and a CA that
  is in the key ring signs the certificates of both.
- In a container TLS ends in the server itself: the PEM files mounted
  read-only.  A relay or a load balancer that ends TLS along the way is
  not supported (one that only forwards TCP is).
- The CPU of the encryption on z/OS goes to the TCP/IP address space, not
  only to ETAPESRV: measure both.

## 5. Console commands

All with `F ETAPESRV,...`.  The answers appear on the console and in the
JESMSGLG of the STC.

| Command | What it does | Messages |
|---|---|---|
| `ACTIVATE` | Reads ETAPECFG, installs what is needed, varies its units ONLINE and connects to the server; if active without a server, connects again | `ETAP010I`; no server `ETAP013E` (with `AUTOACT=YES`, `ETAP765W`: it tries by itself, 2.1); retry `ETAP575I`; already active `ETAP081W`; refused `ETAP082E`/`ETAP083E`, and with `ETAP250E` first a `DEACTIVATE` (9.7); P and S `ETAP576E` |
| `DEACTIVATE` | Ends the orphan I/O, varies its free units OFFLINE and uninstalls; refused with allocated units or with one z/OS does not let go offline (2.2).  Without ACTIVATE in the STC, removes the STARTIO hook that ETAPE left in place (2.2) if none of its units is allocated.  After an ACTIVATE that said `ETAP250E`, it finishes undoing it (`ETAP251I`, 9.7) | `ETAP011I`; `ETAP515W`/`ETAP516W`; `ETAP513W`/`ETAP749W`; repeat if `ETAP537W`; not active `ETAP084W`, or `ETAP096I` (hook removed) or `ETAP622W` (it stays) |
| `STATUS` | The summary: units and ranges, units by state, connection with the server and only the units with a problem (the first 32) | `ETAP020I` inactive / `ETAP021I` active (after it, `ETAP742W` with `EMULATOR=NO` on a machine that is not a 1090, 2.1; also with `DETAIL`), `ETAP556I`-`ETAP560I`, `ETAP057I`, `ETAP561I` at the end |
| `STATUS,UNIT=dddd` | The lines of that unit (recovery, mount, lease, progress); with ETAPE inactive, whether that unit is isolated (PH02, 9.4) | those of `STATUS,DETAIL` for that unit and `ETAP561I`; inactive, `ETAP020I` and those of PH02 (`ETAP307W`, `ETAP308I`) or `ETAP762I UNIT dddd NOT ISOLATED (PH02)` (section 10); `ETAP543W`/`ETAP492W` if the unit is not valid |
| `STATUS,DETAIL` | The full output of earlier versions (about 18 lines per unit: about 4,650 with 256), for support and for the tools | ends with `ETAP068I` |
| `FAIL,UNIT=dddd` | Ends with a permanent error the retained I/O of that unit (9.1, point 2; the lines `ETAP313I` and `ETAP319I` always say ERA 47, that of a 3480); the job ends with its I/O error | `ETAP314I`/`ETAP318I`; orphan ended `ETAP319I`; refused `ETAP321E`; no retained I/O `ETAP315W`; repeat if `ETAP320W`; not an ETAPE unit `ETAP492W` |
| `FAIL,UNIT=ALL` | The same on all units | `ETAP452I`; `ETAP453W`: some unit was busy or refused it, repeat; if it goes on, `FAIL,UNIT=dddd` of each unit in use says which |
| `RECOVER,UNIT=dddd` | Returns an isolated unit (PH02: `ETAP307W`, `ETAP454W`) to service (for `ETAP347W`, 9.4); with ETAPE active, also one that is offline, which it varies online (`ETAP752I` if it was not isolated), and one that still has the volume of a job that has gone: it first unloads it and returns it to the server | `ETAP450I`, preceded by `ETAP631I` if it unloaded a volume; the volume could not be unloaded `ETAP632E ... R=n` (1 z/OS did not post the unit not ready, 2 the server did not return it, or went 60 s with no answer and no progress (while it copies or reads back the tape, the command can take about 7 minutes), 3 the server failed less than 60 s ago: repeat later or do a cycle) and `ETAP272E R=4`; cleared but it could not vary it online `ETAP602W`: see why and repeat the command (9.4); still allocated (`JOB=` says the job) or with IOS I/O `ETAP451E`; with ETAPE inactive `ETAP446I`, or `ETAP447E` if the unit is not offline and free; something still uses it `ETAP448E` (9.7); refused `ETAP272E R=n` (below) |
| `RECOVER,UNIT=ALL` | The same, one by one, for all the units in PH02 | `ETAP596I RECOVER nnn CLEARED nnn REFUSED nnn OFFLINE`; `STATUS` says which ones are still in PH02 (the first 32; with ETAPE inactive and more than 8, all of them, by ranges: `ETAP761I`).  With many units offline the manager waits meanwhile (one VARY per unit): better with no load |
| `RECOVER,READERS` | Takes out the ownerless readers a failure left in ETAPE's tables: the ones that make `DEACTIVATE` say `ETAP299W`/`ETAP292W` with no tape job running, or `ACTIVATE` say `ETAP582E`, `ETAP297E` or `ETAP104E` with `S=10` (9.7).  It proves it first: no ETAPE unit allocated, the entry closed and four seconds with nothing moving; with ETAPE active it takes its units offline and online again (a few seconds: better without load).  With nothing to take out it answers at once and touches nothing | `ETAP731I` (nothing to take out); `ETAP732W` per unit and `ETAP733W` the summary; not done `ETAP734E R=n` (below); readers left `ETAP735W` or `ETAP736W` (repeat with no tape in use); a unit that does not go offline `ETAP741W`; `ETAP737E`: go on with `DEACTIVATE` |
| `TRACE` | Dumps the trace ring | `ETAP100I`-`ETAP103I` |
| `TRACE,OCE=ON` / `OCE=OFF` | Diagnostic messages of the OCE exit at each OPEN, EOV and CLOSE (ACTIVATE turns them off) | `ETAP086I`/`ETAP087I` |
| `TRACE,PERF=ON` / `PERF=OFF` | Performance messages of the manager: each flush (`ETAP072I`), each read window (`ETAP079I`) and the counters every 256 events (`ETAP820I`-`ETAP831I`); ACTIVATE turns them off | `ETAP547I`/`ETAP548I`; ETAPE inactive `ETAP549W` |
| `EVENTS,UNIT=dddd` | Dumps the event ring of a unit (for support) | - |
| `SERVER` | The two server addresses, the one new connections take, the automatic switches since the ACTIVATE and the store identity | `ETAP616I SERVER PRIMARY a.b.c.d:p BACKUP e.f.g.h:q` (or `NONE`), `ETAP617I SERVER IN USE PRIMARY\|BACKUP SWITCHES nnnnn STORE` (32 hexadecimal digits or `NOT SEEN`); ETAPE inactive `ETAP619W` |
| `SERVER,PRIMARY` / `SERVER,BACKUP` | New connections to `SERVERIP` or to `SERVERIP2` (the open ones stay on their line); it does not count as a switch | `ETAP614I SERVER PRIMARY\|BACKUP a.b.c.d:p FOR NEW CONNECTIONS`; `BACKUP` without `SERVERIP2`: `ETAP615W` and nothing changes; ETAPE inactive `ETAP619W` |
| `HELP` | The commands of this table, one line each.  The same with ETAPE active or inactive; it touches nothing | 15 lines `ETAP763I` |

In the summary of `STATUS`, `PROBLEMS` has a letter for each problem: `R`, a
retained I/O; `M`, a mount that waits; `T`, a failure of the connection; `C`, a
recovery under way; `P`, the unit isolated (PH02, 9.4), and `F`, its last mount
was refused (for example, no scratch volumes: `ETAP553E`).  With `F` alone
(`STATE F`, `PROBLEMS -----F`) there is nothing to do on the unit: it is in
service, and the next mount clears the `F`.

`F ETAPESRV,SCRVOL,...` is used by the RMM exit; it is not for the
operator.  `CORE`, `SHADOW` and `TEST,...` are for diagnosis and the lab;
the `TEST,...` commands act only with `TESTULDW` in the ETAPECFG of the
last ACTIVATE (without it they answer `ETAP080W` or a message that asks
for `TESTULDW`).  Commands are recognized by their exact text (`STATUSX`
is not `STATUS`); one that does not exist: `ETAP080W UNKNOWN COMMAND - F
ETAPESRV,HELP LISTS THE COMMANDS`.
Format errors have their own message: `ETAP543W` (UNIT= without four
hexadecimal digits), `ETAP492W` (not an ETAPE unit), `ETAP544W` (ETAPE
not active), `ETAP545W` (`CORE,UNIT=` without `,NEW`), `ETAP546E` (EVENTS
without a valid ring).

`ETAP272E RECOVERY REQUEST REJECTED R=n`: 1 UNIT= not hexadecimal, 2 no
ACTIVATE since the IPL or a table of another version, 3 not a unit of
ETAPECFG, 4 PH02 online refused, 5 PH02 refused with ETAPE inactive, 6
the recovery of the unit refused (the way out: 9.4).  `ETAP252E RETAINED
ROLLBACK NOT RELEASED R=n` (the DEACTIVATE that finishes undoing an
ACTIVATE, after `ETAP250E` or `ETAP297E`): 1 the
name/token pair of the ECT points to another table, 2 a retired module
still owns it,
3 its SIOT is missing or is not of this version, 4 a step failed (see
the previous message; with `ETAP299W` there is still a reader, 9.7).

`ETAP734E RECOVER,READERS NOT DONE R=n`: 1 no ACTIVATE since the IPL or a
table of another version, 2 an ETAPE unit allocated (`ETAP515W` or
`ETAP735W` say which: wait for its job to end, or cancel it), 3 the entry
could not be closed, 4 ETAPE is active, but not in this STC (give the
order in the active STC), 5 something moved during the check (an I/O in
flight: repeat), 6 the query of the tape units failed (repeat), 7 a count
is not valid (nothing was touched: tell support), 8 an ETAPE unit did not
go offline (`ETAP513W` and `ETAP741W` say which: repeat when z/OS lets it
go; if it never does, `C ETAPESRV`, `S ETAPESRV` (with `AUTOACT=YES` in the
procedure, `S ETAPESRV,AUTOACT=NO`) and `RECOVER,READERS` in the new STC,
which varies no unit).

Useful z/OS checks:

| Command | What is seen |
|---|---|
| `D U,,,dddd,n` | `O-NRD` free with ETAPE active; `A` allocated; `OFFLINE` without ETAPE |
| `DS QT,dddd,n` | The identity of the units (ETAPE's type and model); on a unit whose job is waiting for data or for its tape, code 07 and `ETAP635I`: the job is not affected |
| `DS P,dddd,n` | The path: `+`.  It shows `X` while the job of that unit is waiting for data or for its tape (the command does not reach the unit), and on an empty 3590: it is not a failure |
| `D SMS,LIBRARY(name),DETAIL` and `D SMS,VOL(volser)` | The library and the volume as SMS sees them |
| `D PROG,EXIT,EXITNAME=OCE_VOLUMEMOUNT` | A single active `IFG019VM` (also in `OCE_FILESTART` and `OCE_FILEEND`) |
| `D PROG,EXIT,EXITNAME=EDG_EXIT200` | `ETAPUX20` active |

## 6. Volumes

### 6.1 Volumes of a library

Each volume exists in three places, and in all three with the same
VOLSER: the server (its image, in `volumes` of its library), DFSMSrmm
(with `LOCATION` = the library, its `MEDIATYPE`/`MEDIANAME` and, through
the VLPOOL, the storage group) and the OAM library catalog (added by the
`RMM ADDVOLUME` with `LOCATION`).  To add volumes, first the server (web
or API: it creates them with their VOL1) and then RMM.  A job asks for a
specific one with `VOL=SER=` (OAM does not allow asking for a scratch one
by name) or for any scratch without it; ETAPE takes the scratch volume
from the `SCRPOOL` pools.

**Labels: SL, and BLP for reading.**  ETAPE accepts IBM standard labels
(`LABEL=(n,SL)`, the z/OS default), with several files per volume,
several volumes per file, DISP=MOD and concatenation.  **BLP for
reading** (`LABEL=(n,BLP)`): the program reads the header label group as
file 1 (VOL1, HDR1, HDR2), the data as file 2 and the trailer labels as
file 3 (EOF1, EOF2), also with the volume retained between steps; the
JES2 job class must have `BLP=YES` (with `BLP=NO` JES2 treats it as NL)
and the user RACF authority for BLP (`ICHBLP` in FACILITY).  **NL, AL
(ANSI) and NSL are not accepted:** the server requires the IBM VOL1 with
its VOLSER in the first block of each image (`require_vol1`), so z/OS
rejects the cartridge for an NL read (`IEC502E K ...,SL`) and asks for it
again (`IEC501A M ...,NL`), as with a real library, about ten times a
second.  The server breaks that loop (`remount_loop`, 4.2): after five
mounts in a row of the same volume on the same unit that z/OS read and did
not accept, it refuses the next one (`ETAP593W UNIT dddd MOUNT vvvvvv REFUSED ST=5
REMOUNT LOOP: 5 REJECTIONS (NL LABEL?)`) and **the job ends by itself**,
in about two seconds, with IEC145I 413-08 and the unit free; **that job**
stays refused with that volume on that unit for 30 seconds (another job
that asks for it there is served at once: the corrected job can be
submitted right away).  Should it not end (the guard turned off or
without the audit trail, below), **cancel it** (`C` job); the unit is
left fine.

The guard knows what z/OS did with each mount: when the tape is unloaded,
the STC tells the server whether z/OS read it and whether it accepted it
(the volume-accepted message z/OS shows on the unit, the steady VOLSER),
and the server's log says so at each unload (`ETP2 UMNT device=dddd
mount=n volume=vvvvvv read=Y|N verify=Y|N ...`).  It counts only mounts
that z/OS read and did not accept, whatever their label type: a step that
only allocates the tape (IEFBR14 with the DD) does not read it, and an
accepted OPEN is no rejection; neither counts.  They must also end without
any file being opened (no file start in the audit trail, 8; as that comes
up to a second late, the server waits up to 1.5 s for it before refusing).
Should an SL job loop that way (z/OS rejecting again and again the volume
it asks for), the reason is `REMOUNT LOOP: 5 REJECTIONS BY Z/OS`.  Its
limits:

- **It needs the audit trail.**  With no audit journal in the server (the
  start line says so: `"remount_loop": {..., "refuses": false, "because":
  "no audit journal"}`), or while no session of that system has
  negotiated the audit, or for 75 s after an audit exchange (AUDT) that
  the server refused or answered late (the STC then stops its audit for
  60 s, `ETAP483W AUDIT AUDT NOT SENT`), the guard **refuses nothing**: it
  serves the mount and says so in the server's log (`remount loop not
  refused`); an NL job is then cancelled by hand.
- **The STC and the server, at the same level.**  The z/OS driver and
  the tape server must always be at the same level: an upgrade or a
  rollback changes both together (`INSTALL.en.md`, 7).  With an STC of
  another level, an older one that does not send its capability word
  does not connect (`ETAP592E ... CAPABILITY WORD REQUIRED`) and one that
  asks for its mounts in another form has each one refused (`ETAP593W
  ... INVALID MNTS`); one that does not say what z/OS did with each mount
  is served, but its units go without the guard, and the server says so
  once a unit (`ETP2 HELO device=dddd without CAP_VERIFY ...`).  A mount
  refused for its form is said by the server's log in the mount's line:
  `ETP2 MNTS device=dddd mount=n volume=vvvvvv mode=R|W status=5 close=N
  cause=RequestError:INVALID MNTS length=32: driver/server level
  mismatch, the STC is not at this server's level`.  `volume=` is the
  VOLSER asked for (`INVALID` when it cannot be read) and `length=` the
  length of the request: 8 or 32 bytes, the forms of an earlier STC (the
  one of this level sends 33, or 7 when it recovers a read).  The volume
  is not touched and there is nothing to recover in it: the fix is to put
  the STC and the server at the same level.
- **Turning it off:** `"remount_loop": {"enabled": false}` in the server's
  configuration (4.2) and a restart; an NL job must then be cancelled.

Writing with NL or BLP from the start of the tape (over the
VOL1) leaves the volume retained at close (6.5).  Tested on
z/OS: F, FB, V, VB and VBS records, blocks
from 1 byte to 32,760 (and up to 65,535 on 3480/3490E and 262,144 on
3590), reading with incorrect length, concatenation with `UNIT=AFF`,
IEBCOPY and the volume switch through the block guard.

### 6.2 The return to scratch

RMM returns expired volumes to scratch with its expiration processing
(EXPROC of `EDGHSKP`).  `ETAPUX20` tells ETAPESRV at that moment, and
ETAPESRV tells the server, which marks the volume scratch.  If the exit
was not there (after an IPL it has to be added by hand, `INSTALL.en.md`)
or the STC was not active, or the server did not answer (a restart: 2.4),
the job `SCRDELTA` resends the volumes
returned to scratch in the last 3 days (`ETAP464I`; `ETAP465W` and RC 8
if ETAPE is not active).  It ends RC 0 only when the server has answered
them all; if ETAPE stops midway or the server does not answer, `ETAP758W`
and RC 8.  Running it again is always safe: what the server already knows
changes nothing.  Run it daily; if it only runs after each EXPROC,
start it at least 10 minutes after the EXPROC ends.  The server does not
mark a volume written less than 10 minutes before its notification: it
stays PRIVATE until the next run, and only a run in the next 3 days sends
it again.  `SCRFULL` does the same with no window (after adding volumes
with `RMM AV`, which gives no notification: until then the server counts
them as UNKNOWN).  Do not run the two at the same time: they use the same
RMM extract.

What RMM returns while its library is out of service (4.3.2) is not marked either.
When the library opens, the log says how many volumes there are and which job to run:
`n SCRATCH NOTICES OF DFSMSRMM CAME WHILE IT WAS MISSING AND WERE NOT APPLIED:
SUBMIT SCRDELTA`, or `SCRFULL` if it was missing for more than the 3 days.  If the server
stops before it is back, it says it as it stops.  The count and the days are those of that
start: after a restart with the library missing, run `SCRDELTA` when it is back, or
`SCRFULL` if it was missing for more than the 3 days in all, even if the log asks for
nothing or for less.

### 6.3 Space reclaim and quarantine

With `scratch_reclaim`, the server moves to `quarantine/` the image of a volume that has
been in scratch for `grace_hours` and leaves in its place an empty image with the labels
of the first file (RMM checks them when it mounts it: EDG4026I).  What is in quarantine is
deleted after `quarantine_days` (the original that going back puts aside, 6.5, and what a
tape back from quarantine puts aside, 6.3.1, counted from the end of the order; never
before it ends).  With `"quarantine_days": null` nothing is ever deleted (`grace_hours`
and `quarantine_days` both have to be there; `null` turns each one off).  Each step is
recorded in its journals (4.3).  While a volume is being moved, a mount of that volume
waits.

The `-release` folders (what a release puts aside, 6.5) are deleted after
`quarantine_days` too, which 0.1.8 and earlier did not do.  Their days are
counted from the first purge that looks at them: those of long ago do not go
at once.  That purge says in the log how many there are and from which day on
they will be deleted (`folders of released volumes`): look at them before that
day, and copy elsewhere what you want to keep.

The reclaim has two keys (`"confirm": "rmm"`, the default): before it
moves the image, the server asks RMM about the volume (through its RMM
agent, `rmm_agent`, which must be enabled; without it nothing is
reclaimed, and the log says so at start) and reclaims it only if RMM also
has it as scratch.  If RMM says it holds data (MASTER or USER), the volume
goes back to PRIVATE in the server and is left alone; while RMM has not
answered, it waits for the next pass.  With `"confirm": "none"` what the
server knows (the scratch notification it received) is enough.  The purge
of the quarantine does not depend on this key.

The return of scratch volumes was tested with RMM in `PROTECT` mode, its
default; the other modes (`OPMODE`) have not been tested.

#### 6.3.1 What is in quarantine, and a tape returned to scratch by mistake

**What there is, and until when**, in any library (permission `audit.read`, for
it shows data set names; `GET /api/v1/libraries/LIB/quarantine`):

```
python tools/etape_standalone.py quarantine LIB             all of it
python tools/etape_standalone.py quarantine LIB VOLSER      only of that volume
```

Of each folder: when it was put there and by what (`scratch`, a return to
scratch or the space reclaim; `replacement`, `rollback` and `release`, 6.5;
`restore`, this section), what it takes, the first data set (the last 17
characters of its name, those of the label) and the day from which it is deleted,
or why it has none: `quarantine_days` is not set, an order has not ended, its
journal cannot be read, its days begin at the next purge, or the server did not
make it.  And what all of it takes, which is a metric too (8.2).

**A tape returned to scratch by mistake comes back** while its image is in
quarantine.  In an RMM library the image stays in its place until
`grace_hours` have passed: if it is still there, nothing has to come back, and
the server says so (`still has what it had`).  Then steps 1 and 3 are enough, the
first one at once; `RMM LISTVOLUME VOLSER ALL` says the names of its data sets.
With `"confirm": "none"` the server does not ask RMM and will take the image to
quarantine all the same when its time comes: take it back then with the three steps.

First, look.  It changes nothing, and says which folders can come back, their
files, and the z/OS commands of steps 1 and 3 with their names already in:

```
python tools/etape_standalone.py restore LIB VOLSER
```

The web does the same, with the commands to be copied: the page of the library, "See the
quarantine", and "Recover" in its row.

Keep what it says, and do the three steps in this order:

1. **In z/OS, first RMM** (not in a stand-alone library: it has none):

   ```
   RMM CHANGEVOLUME VOLSER STATUS(USER) HOLD
   RMM LISTVOLUME VOLSER ALL
   ```

   It takes the volume out of scratch, so that z/OS mounts it for nobody, and
   the `HOLD` keeps the next expiration from returning it again.  It needs
   `CONTROL` to `STGADMIN.EDG.MASTER`.  The second one checks it: `Status = USER`
   and `Hold = Y`.  Keep what it says, and look at its file 1: if it is not the
   first data set of the folder that comes back, RMM has a later use recorded
   (below).
2. **In the server** (permission to return to scratch):

   ```
   python tools/etape_standalone.py restore LIB VOLSER --folder FOLDER --operator ANA
   ```

   It reads the whole image, compares it with the fingerprint in its journal (on
   a large tape it takes a while; the other volumes do not wait), and puts it in
   its place.  The volume is `PRIVATE` from that moment.  What it was, which is an
   empty image, goes to `quarantine/YYYYMMDD-HHMMSSZ-VOLSER-restored/`.  Tapes come
   back one at a time: ask for the next one when the one before has ended.
3. **In z/OS, after it, the catalog**: RMM uncataloged the data sets when it
   returned the volume, and so did whoever returned it in a stand-alone library.
   With IDCAMS, one for each data set, and in RMM, the days that it is to be kept:

   ```
   DEFINE NONVSAM(NAME('dsn') DEVICETYPES(3490) VOLUMES(VOLSER) FILESEQUENCENUMBERS(n))
   RMM CHANGEVOLUME VOLSER RETPD(days) NOHOLD
   ```

   The unit name is `3480`, `3490` or `3590-1`, as the drives of the library.  Do
   not take the `HOLD` off without giving `RETPD`: with the date that it had, the
   next expiration would return it again.

**Why in this order.**  With RMM first, no job can be given the tape between one
step and the next.  If it is done the other way round, or step 1 is forgotten,
nothing is lost: the server refuses the scratch mounts of the volume until RMM
returns it another time (`IS NOT SCRATCH: ITS IMAGE CAME BACK FROM QUARANTINE`; z/OS
takes another volume), and with `rmm_agent` on it does step 1 by itself.  Neither do
the notices of RMM undo it: what `SCRDELTA` and `SCRFULL` send again is the return
that was a mistake, with its time, which is earlier than the restore, and the server
ignores it.  A new return, later than it, does count.

- **The names.**  The label only has the last 17 characters.  The server gives the
  whole name when its audit trail has it; it says how many data sets have none, or
  go on in another volume, and those are cataloged by hand.  A set of several
  volumes needs all of them: take each one back, and a single `DEFINE NONVSAM` with
  the list of volumes and a file number for each one.
- **The volume was written again.**  If a job took it as scratch and wrote on it, it is
  `PRIVATE`, in use, and nothing is taken back: it would have to be returned to
  scratch first.  If it is scratch again but not empty, the server refuses it and
  gives the fingerprint (SHA-256) of the image that it has now.  If that one is not
  needed, `--newer-image SHA256`: it goes to quarantine in its turn, and it can
  come back with this same order.  Nothing is deleted.  If the server asked RMM
  between steps 1 and 2, the volume shows as `PRIVATE` and comes back all the same.
- **It was not the last use.**  RMM has the data sets of the last job that wrote on
  the volume, also when what it wrote is in quarantine already, and would not let
  those of an earlier use be read (`EDG4029I`, `EDG4038I`).  The view then gives,
  before the `DEFINE`, these two commands; and they are needed, even if it does not
  give them, when file 1 of `LISTVOLUME` is not the first data set of the folder:

  ```
  RMM DELETEDATASET 'dsn' VOLUME(VOLSER) FILESEQ(1) FORCE
  RMM ADDDATASET 'dsn' VOLUME(VOLSER) FILESEQ(n) FORCE
  ```

  The first, with the name that `LISTVOLUME` gives for file 1, takes them all out;
  the second, once for each file that comes back, in their order and with none left
  out: RMM refuses a data set until it has the ones before it.  Where it says `dsn`,
  the whole name is to be given, which the server does not know.  `FORCE` also needs
  `UPDATE` to `STGADMIN.EDG.FORCE`.
- **It is refused, and nothing changes,** if the volume is mounted, held, reserved
  for a scratch mount or retained, if its journal says that the image was not whole,
  or if the image is not the one of its fingerprint.
- **Half way.**  If the server falls, the next start ends the order before it
  serves the volume.  If a disk error stops it, nobody can mount the volume; ask for
  the same order again, or restart the server, and it ends.  No image is lost: it is
  in its place or in one of the two folders.  A start that cannot read the journal of
  these orders does not serve the volumes that may be half way (`may be half way back
  from quarantine`) and serves the others; they end in the same way.  If an earlier
  server served the volume half way and a job used it, the order is closed without
  being done (`is over and was not done`): the volume keeps what it has, and the log
  says in which folder what it was is.
- **With the cloud** (4.3.3).  If the image was only there, it stays there and the
  first mount brings it back, compared with its fingerprint; it needs the copy, so
  do not `prune` it.  A copy that is no longer the last one of the volume is made
  again when the image is on the disk.  Until then, a library rebuilt from the bucket
  would take the one of the later use: if the image is only in the cloud, bring it
  back soon (the order to bring it, in the web or in the API) or, when you rebuild,
  choose the right one with `--copy GENERATION`.
- **Only from a return to scratch**, or from an order like this one.  What a
  replacement, an order back or a release put aside was cut or damaged: it is there to
  be looked at.

**Erasing the data before a volume is used again.**  A volume returned to
scratch keeps its data until it is written again or its space is reclaimed.
So that it does not, RMM has the release action `ERASE` (`RMM CV volser
RELEASEACTION(ERASE)`, the security class of `SECCLS` or the ERASE attribute
of the RACF profile) and the program `EDGINERS` with `ERASE`, which mounts
the volume and erases it with the DATA SECURITY ERASE order.  Afterwards the
image holds the volume label and what `EDGINERS` writes after it; what was
there can no longer be read from z/OS nor is it in the file `VOLSER.aws`.
It does not reach three places:

- the copies that already existed: the quarantine (deleted after
  `quarantine_days`), those in the cloud (`prune`, 4.3.3) and the
  installation's backups;
- the blocks that the file leaves free on the server's disk: nobody writes
  over them until the file system uses them again.  If that matters, keep
  the tapes on an encrypted disk;
- a retained volume (6.5): it cannot be mounted, and its contents stay until
  it is released.

**The server and z/OS, with the same UTC time.**  `SCRDELTA` and `SCRFULL`
send with each volume the time at which RMM returned it, in UTC.  The server
compares it with the last time the volume was written, or RMM told it that
the volume held data: if the return is earlier, the volume is in use and
stays PRIVATE.  The time zone of each machine and daylight saving time do not
matter; the clocks do.  It allows two minutes of difference; with more:

- z/OS ahead of the server: a volume returned and written again within
  that difference can be recorded as scratch again.  With `"confirm":
  "rmm"` the server asks before it reclaims it and makes it PRIVATE again;
  with `"confirm": "none"`, its data goes to quarantine and is deleted
  after `quarantine_days`.
- z/OS behind: a volume returned less than that difference after it was
  last written stays PRIVATE.

Check it: the UTC time of `D T` on z/OS (`IEE136I LOCAL: ... UTC:
TIME=hh.mm.ss ...`) and that of `date -u` on the server (`docker exec
etape-server date -u`; on Windows, `(Get-Date).ToUniversalTime()` in
PowerShell) are the same.  If a return arrives with a time in the future,
the server does not use it and the log says so (`its return is ... in the
future`).  The server also compares them by itself, with the time that z/OS sends
as it connects and in the audit trail: over two minutes, the alert `zos.clock`
(8.3).

- **The SELECT step ends with RC 12** at the `COUNT` (`TOOLMSG`): RMM did
  not give the extract in UTC, and nothing is sent.  Check that the EXTRACT
  step has its `SYSIN` with `RPTEXT TZ(UTC,+00:00)`.
- **A job of your own.**  If the installation has its own copy of `SCRDELTA`
  or `SCRFULL`, the simplest is to take those of this version and put its
  condition and its names back in them.  To keep its own, three changes that
  go together: the `SYSIN` of the EXTRACT step; the `UTCHEAD` DD and the
  `COUNT` of the SELECT step, which check that the extract is in UTC; and
  the whole of `SCRVCNTL`, with its condition in the second `OUTFIL`, which
  adds 40 to the hour to tell the server that it is UTC.  Never the 40
  without the other two: a local time would be taken for UTC.
- **A job of an earlier version** sends z/OS's local time.  The server does
  not know its zone and takes it as the earliest instant it can be: a volume
  written again never goes to scratch, but a returned one stays PRIVATE if it
  was written shortly before its return (less than 13 hours with z/OS in
  UTC+1, less than 19 in UTC-5).  The log says so for each one (`the job
  that sent it does not give the time in UTC`).  It is the safety net: the
  notification of `ETAPUX20` carries no time and does not change.
- **The time change.**  If RMM does not have its common time enabled
  (`Common Time` in `RMM LISTCONTROL CNTL`), it gives the times from before
  the change with one hour of difference.  Do not run the two jobs in the
  hour after the autumn change.
- **Several z/OS systems on one server** (4.2.1) can be in different zones,
  except those that share the RMM control data set without the common time:
  those, with the same local time.
- **A z/OS system with its TOD clock in local time** gives its local time as
  UTC.  The right thing is to set the TOD in UTC.  If that is not possible,
  in both jobs, the `BUILD` of `SCRVOLS` without the 40, and the time is
  taken as that of an earlier job, with the same lines in the log:
  `BUILD=(9,6,X,240,10,X,250,6,X,156,8,X,250,6,80:X)`.
- The server's zone only counts for the times of the log and those kept
  without a `Z` (4.3): the ones of the image scrub and the ones left by 0.1.1
  or earlier.  While any of the latter are left, do not change it.

### 6.4 Stand-alone units

No RMM and no OAM: the server keeps the volumes and which ones are
scratch.  A job asks for a specific one with `VOL=SER=` or for any
scratch without it (the server reserves one: `ETAP523I`; with no scratch,
`ETAP522E` and the job ends as with no RMM scratch).  If the request finds
no session, or loses it while the control session is being rebuilt (a
server restart, the switch to the server's second address), the mount
is not rejected: it waits, without stopping the other units, and is asked
for again as soon as that session comes back, for about 30 s (`ETAP620I
UNIT dddd SCRATCH WAITS FOR THE SERVER`, in the log only).  If it
does not come back in time, `ETAP524W` and the mount fails as before
(`ETAP213E`).  On z/OS: units without an MTL in the IODF, an esoteric of
their own that the SMS ACS routines keep out of SMS, and an RMM rule that
ignores those volumes (OPENRULE or PRTITION with `IGNORE` for their
prefix).  In the server, a library with `"standalone": true`.

**With the RACF class TAPEVOL active**, a data set opened by specific
volume (`DISP=MOD` of a cataloged data set, or a file after the first one
with `VOL=REF`) that goes on to another volume ends `IEC029I 937-40` when
the second volume is mounted.  With `IGNORE`, on the OPEN of a specific
volume RMM turns RACF's RC 4 into 0; z/OS then treats the first volume as
protected and, at end of volume, requires the next one to join its
TAPEVOL volume set, which does not exist.  The same happens with real
units without a library; it does not depend on ETAPE.  A new data set on
a scratch volume, or a read, goes on to another volume without problems.
Remedies, the installation's: a TAPEVOL profile of the first volume
(`RDEFINE TAPEVOL volser`; end of volume adds the next ones to its set),
TAPEVOL inactive if it is not used, or volumes managed by RMM.

**Jobs always name the ETAPE esoteric in `UNIT=`**, also when reading a
cataloged data set.  It is z/OS that chooses the unit: without `UNIT=`,
from a cataloged data set it takes only the type (3490, 3590...) and any
online unit of that type will do, also those that are not ETAPE's (for
example, other 3490s of the system: the mount stays waiting for an
operator, `IEF233A`).  The same happens with real units without a library;
those of an SMS library (MTL) do not have the problem, because z/OS sends
a library volume only to the units of its library.  A new ETAPE esoteric
also goes into the STORCLAS ACS routine (which must leave it without a
class), or the job asks for a `STORCLAS=` of a class that the ACS routine
nullifies.

Units can be from 0001 to FFFF (without 0600), and a range
can cross 7FFF/8000.

Management, with the API (`tools/etape_standalone.py`, or the web):

```
python tools/etape_standalone.py add LIBSA SA0000 100        creates 100 scratch volumes
python tools/etape_standalone.py scratch LIBSA SA0005        returns a written one to scratch
python tools/etape_standalone.py list LIBSA                  state of all of them
python tools/etape_standalone.py replace LIBSA SA0005        replaces a DIRTY one (all it held is lost)
python tools/etape_standalone.py rollback LIBSA SA0005       shows what one would keep by going back (6.5)
python tools/etape_standalone.py quarantine LIBSA            what is in quarantine, and until when (6.3.1)
python tools/etape_standalone.py restore LIBSA SA0005        shows how to take back one returned by mistake (6.3.1)
```

The tool takes the key from `--token-file`, or from the state folder of
the primary library of the server's configuration (`--config FILE` or
`ETAPE_CONFIG`; the guided install leaves the `etape-tools` user's key
there).  With neither it says so and ends with 2.

**Returning to scratch from the web** (the library's page, with the
permission to return to scratch): the web asks to type the VOLSER of a
PRIVATE or UNKNOWN volume, because it may hold data.  First, uncatalog on
z/OS the data sets on that tape (for example IDCAMS `DELETE dsn
NOSCRATCH`): the catalog would still point at an empty tape.  The web
sends the date that it showed of the volume (`{"since": ...}`, that of its row
in the list, or `null` when it had none): if it is another one now, a job wrote
on it afterwards, and the server answers 409 and does not touch it.  Every
mount that writes renews that date at its first write (and an UNKNOWN volume
becomes PRIVATE); one that only reads does not change it.  A program that does
not send it does not have that check.  The image
goes to quarantine (the library's `quarantine` folder) and is deleted
after the `quarantine_days` of `scratch_reclaim` (4.2; the guided install
asks for them, and offers 30); without them it stays there until it is
deleted by hand: watch the disk space (4.3.1), and what the quarantine takes
with `quarantine LIBSA` (6.3.1).  To set them later, add them to the
configuration and restart the server, with the days that you want to be able
to go back: `"scratch_reclaim": {"grace_hours": null, "quarantine_days": 30}`.
If it was a mistake, the tape comes back while its image is there:
`restore LIBSA VOLSER` (6.3.1).

**Low-scratch warning.**  As OAM does for an SMS library (the Scratch
Threshold of each media type in ISMF, `CBR3660A`), the server warns before
a scratch mount ends with `ETAP522E`.  Every 60 s it counts, for each
medium of each stand-alone library, the volumes a scratch mount can take
(SCRATCH, not reserved, not mounted and not retained).  The first count
comes 60 s after the server starts, not at the start (the guided install
registers the volumes of a new library right after starting it).  It
also counts a library each time the API shows it and as soon as the API
changes its volumes or its scratch (registering volumes, returning one
to scratch, replacing it or releasing it): the log line, the event and
the notice come then, without waiting for the next count.  A scratch
mount of a stand-alone library takes any of its scratch volumes,
whatever its medium (z/OS asks for no medium): `ETAP522E` comes only
when it has none left on any medium, or when that unit has just returned
eight in a row unwritten (almost always because z/OS rejects them: the RMM
rule for these volumes is missing; the server's log says so, and it ends by
itself after 120 s).

- Threshold: the library's `scratch_threshold` for that medium (4.2) or,
  without it, 10 % of the medium's volumes, rounded up (at least 2 when
  it has two or more, so that a few volumes go through `low` before
  `empty`; 1 when it has one; 0 when it has none, but 1 for the first
  medium of a library with no volume at all, MEDIA1 or on 3590 MEDIA3,
  the one a volume takes without a medium list: a new library is `empty`
  until its first volumes).  0 turns it off.
- States of a medium: `ok`; `low`, under the threshold (also at 0 while
  another medium of the library has scratch: a scratch mount takes that
  one).  As with `CBR3660A`, a `low` medium is `ok` again only above
  twice the threshold, so that a count that hovers at the threshold does
  not log a line a minute; when twice the threshold is more than its
  volumes, with all of them scratch (so a threshold of more than half the
  volumes comes back too).  The library, and its media with a threshold,
  are `empty` when it has no scratch on any medium (also a library with
  no volume at all): that is when a scratch mount ends with `ETAP522E`.
  With every threshold of the library at 0 it stays `ok` and nothing is
  said.
- One line in the log at each change (none at a first count that finds
  it fine).  Per medium, `ETAPE WARNING: LIBRARY LIBSA MEDIA1 SCRATCH
  LOW: 4 SCRATCH VOLUMES, THRESHOLD 5 - ADD VOLUMES` (at 0, ending with
  `(SCRATCH MOUNTS TAKE THE OTHER MEDIA OF THE LIBRARY)`) and `ETAPE:
  LIBRARY LIBSA MEDIA1 SCRATCH BACK TO OK: 11 SCRATCH VOLUMES, THRESHOLD
  5`.  With no scratch on any medium, a single line for the library,
  `ETAPE ERROR: LIBRARY LIBSA HAS NO SCRATCH VOLUMES - A SCRATCH MOUNT
  ENDS WITH ETAP522E`, and another when it has some again, `ETAPE:
  LIBRARY LIBSA HAS SCRATCH VOLUMES AGAIN: 3 SCRATCH VOLUMES`, followed by
  the line of each medium still `low`.  On standard output, a JSON event
  `scratch_supply` per line (`medium` null in the library's).
- The API: in each library of `GET /api/v1/libraries`, `scratch_media`
  (per medium: the cartridge, the volumes, the scratch ones, the
  threshold, whether it is the default and the state) and `scratch_state`
  (the worst); in `GET /api/v1/status`, `scratch_supply` (the worst state
  and each library's).  In an SMS library, `scratch_media` gives only the
  counts the server knows (its warning is OAM's).
- The web: a red notice (the library with no scratch on any medium) or
  a yellow one (few, or a medium at 0 with scratch on another, which says
  that a scratch mount takes the other media) on the Overview and on the
  library's page, with a shortcut to "Add volumes"; on Getting
  started its libraries step warns, with a link to "Add volumes" of that
  library.  It only warns: it refuses nothing.  It is fixed by adding
  volumes or by returning to scratch those no longer needed.

### 6.5 Retained volumes

If a write is cut short (the server falls, the network is lost), ETAPE
repeats nothing: the job ends with an error and the volume is
**retained** (RECOVERY REQUIRED) in the server, which refuses to mount it
(state 4).  The STC learns this and does not choose it again as a scratch
volume (`ETAP467I`).  With `rmm_agent`, the server asks for, and ETAPESRV
does in RMM, what a real library does with a damaged cartridge: a scratch
volume goes to `STATUS(USER) HOLD`, one with data to `HOLD`
(`ETAP471I`/`ETAP472W`).  Only for one with a write that was cut (`DIRTY` or
`RECOVERY`, below) it also records a permanent write error, for which RMM's
policy may replace it.  The web shows them in **Retained**;
`GET /api/v1/retained` gives the journal (`ledger`) of each one, with the
state and the digest (`digest`) that names that state, and what can be asked
for now (`remedies`, below).

| State | What happened | What to do |
|---|---|---|
| `DIRTY` | A write cut short (the session was lost between two FSYNs). | **Back to the last committed file** (web or `rollback`), if the job that was writing has already ended: the earlier files stay.  If the server says it cannot be done, or what comes back is not wanted, **replace**: stand-alone, the operator (web or `replace`); for RMM, the RMM flow when RMM releases it; all the volume held is lost. |
| `RECOVERY` | A failure that may have changed the image or the journal (a full disk when writing, an error when committing). | **Release** (`release`) if the image is still the last committed one; with cut writes after it, back to the last committed file; otherwise, replace (in an RMM library, by the operator's order, below). |
| `REJECTED` | The journal cannot be read: a damaged line. | Only the last line damaged: **release**; an earlier one: replace (in an RMM library, by the operator's order, below).  With a copy in the cloud it is not replaced: it is rebuilt from it (4.3.3). |
| `MOUNTED`, `CLEAN` | The image could not be checked against the last confirmed one at the end of the session or at start: it could not be read (a transient error: no files, a busy file, a folder that does not answer), it is missing or it does not match. | If it only could not be read, nothing: the server reads it again by itself and, if it is the last confirmed one, the volume is no longer retained and RMM gets back what it had; a job that asks for it before that makes it read at once.  If it is still here: **release**: it reads it in full and, if it is the last confirmed one, returns it as it is (or the next start does).  If it is not, no order replaces it: put its good image back from a copy, with the server stopped; without one, it stays retained.  If that image is its copy in the cloud, the server says so: for a `CLEAN` one move `VOLSER.aws` away and the next mount brings it; a `MOUNTED` one is rebuilt from it (4.3.3). |

**What to do first, not to lose data.**  Go back to the last committed file
(or release, if no write was cut): it keeps everything the volume had
committed and only discards the write that was cut.  Replace only when nothing
it holds is needed: its files are lost for z/OS.  In an RMM library, while that
is not known, put a `HOLD` on it (`RMM CHANGEVOLUME VOLSER HOLD`): the volume
waits, and neither does RMM expire it nor does the server replace it.

A transient error when **reading** (no open files, a
backup program or an antivirus holding the image, an `EIO` of a network
drive) fails that request and its session, but does not retain the
volume: at the end of the session the image is compared with its
fingerprint and is left `CLEAN`.  A last journal line cut short by a crash
(a record that was never answered) is discarded and cut off when the next
one is written; it no longer rejects the journal.

**Release** (`python tools/etape_standalone.py release LIB VOLSER`, from
any library, also an RMM one; or `POST
/api/v1/libraries/LIB/volumes/VOLSER/release {"digest": ...}`, with the
permission to replace): the server reads the whole image and, if it is
exactly the last committed one, gives it a new `CLEAN` journal; nothing
is lost.  The old journal and the leftovers stay in
`quarantine/YYYYMMDD-HHMMSSZ-VOLSER-release/` and the release is recorded
in `etape-state/.etape-released.jsonl` and in the administration journal.
If after that commit there were writes that were cut short (a `RECOVERY`
that comes from a `DIRTY`), the release discards them and this has to be
said (`--discard-uncommitted`, `"discard_uncommitted": true`) **when the
job that was writing has already ended**: as on a real unit, the earlier
files remain and the job that was writing failed.  If the image is not
the last committed one, it is not released: with a tail of cut writes it
goes back to the last committed file; with other contents, a `RECOVERY` or
a `REJECTED` one is replaced, and a `MOUNTED` or a `CLEAN` one gets its good
image back from a copy (the table).  What is left to do in RMM is said in
the answer, as after going back (below, point 4).

If the cut job was **writing over files of the volume** (the usual thing
with a scratch volume used again: from file 1), the release brings them
back, and they may be of an earlier use, already expired, that RMM and the
catalog may no longer have.  The server refuses it, says which they are,
and brings them back only when an operator expressly accepts it, with the
number of the first one and a name (`--overwritten-returns K --operator
NAME`; in the API, `"overwritten_returns": K`; in the web, a check box).  If
they are not wanted, the volume is replaced: in a stand-alone library, at
once (the web, in that same notice, or `replace`); in an RMM one, with the
order below, when RMM releases it.

If it is not known where the write began (a volume cut under 0.1.1, a full
disk that did not let the server note it), the worst case is taken, file 1.
The damaged last line of a `REJECTED` journal may have been that of such a
write: when it can be, the same is asked.  What was accepted is recorded in
`.etape-released.jsonl`; afterwards, check RMM and the catalog as after
going back (below, points 1, 3, 4 and 5).

**Back to the last committed file** (web, or `python
tools/etape_standalone.py rollback LIB VOLSER`, from any library, also an
RMM one; `GET` and `POST /api/v1/libraries/LIB/volumes/VOLSER/rollback`,
with the permission to replace).  The volume is left exactly as in its
last commit (the last FSYN that z/OS got a good answer to) and returns to
service; what was written after it is lost.  It never happens by itself:
the operator asks for it, and only **when the job that was writing has
already ended**, because the server cannot know it and it would hide a
lost write from a job that was still alive.  There are two steps:

```
python tools/etape_standalone.py rollback LIB VOLSER
python tools/etape_standalone.py rollback LIB VOLSER --writer-ended --operator ANA
```

The first one only reads (the whole image: on a large tape it takes a
while) and says which files stay, what is lost (which file, and how many
blocks were written after the last commit) and what will have to be done
in RMM.  The second one does it, and it is recorded with the operator's
name in `etape-state/.etape-rolledback.jsonl` and in the administration
journal (with users, 7, the name recorded is that of the key the tool
signs in with, not the one in `--operator`).  The cut image is kept whole in
`quarantine/YYYYMMDD-HHMMSSZ-VOLSER-rollback/` before anything is changed;
it is there to be looked at, no command brings it back.  If the server
falls half way, the volume is still retained or has already gone back: ask
for it again and it ends.  It needs disk space for a copy of what is
committed.

The server refuses it, and changes nothing, when what would come back is
not safe:

- Nothing with data was committed (a new scratch volume cut in its first
  file): it is replaced.
- The image does not begin with the committed one: it is replaced.
- There is more data than the journal says, but the journal does not say
  that a write was cut: it is an `etape-state` older than the images (a
  mixed backup).  Restore the one that goes with them.
- RMM has already given it up and its replacement is under way, or the
  library already has it as scratch: its files have expired, and the next
  scratch mount would write over them.
- Its replacement is ordered (below): cancel that order first.

If the cut job was **writing over files of the volume**, those files and
the ones after them come back.  The server lists them and asks for them to
be accepted (`--overwritten-returns K`, the first of them).  From file 1,
all of them come back, and they may be of an earlier use of the volume,
already expired: accept it only if they are the ones you want.  If it is not
known where the write began, the worst case is taken, file 1.

- **When a file was being extended** (`DISP=MOD`), it comes back as it was
  before the job, and with it the ones after it.  It is the same file: **do
  not delete it from RMM nor from the catalog** (no `DELETEDATASET`, point
  1).  Check that they have it, close the volume if it is recorded as open
  (point 3) and extend it again.  If something of what was added got to be
  committed, the file is left with it and INCOMPLETE (point 2), and it is
  not deleted either.
- **When the tape was being written again from its start**, it is almost
  always too late: the OPEN of z/OS commits the new labels, and from then on
  the old files no longer exist, as on a real tape.
- If file 1 comes back with another name than the one RMM has recorded,
  correct RMM (point 5) before the volume returns to scratch: RMM would
  reject it when it is mounted (`EDG4026I`).

Afterwards, on z/OS, check what RMM and the catalog believe about the
volume (`RMM LISTVOLUME VOLSER ALL`; the authorizations are those of
*DFSMSrmm Managing and Using Removable Media*):

1. **The file that was cut.**  The usual thing is to run again the job
   that was writing it.  If it is not going to be run again, the catalog
   may still point to it (`DISP=(NEW,CATLG)` also catalogs when the step
   ends abnormally) and RMM may have it recorded: `RMM DELETEDATASET 'dsn'
   VOLUME(VOLSER) FILESEQ(n) FORCE` removes it from both.  **Careful: it
   also removes all the later files of the volume.**  If the job is run
   again on the **same tape** and RMM rejects it with `EDG4051I` (S413-08:
   `MASTEROVERWRITE(ADD)` does not let a file that RMM has recorded be
   written over), that same `DELETEDATASET` allows it: the file is new
   again for RMM.
2. **An incomplete last file** (the command says so: the commit came in the
   middle of it).  It has no trailer labels: reading it whole ends in
   error.  It has to be written again.  If the job was extending it, what it
   held before is in it: do not delete it from RMM nor from the catalog.
3. **The volume open in RMM.**  RMM does not release a volume that it has
   recorded as open (`EDG2404W`).  If nobody uses it any more: `RMM
   CHANGEVOLUME VOLSER CLOSE`.
4. **What the server left in RMM.**  The answer gives the exact commands,
   those that are needed and in their order, and what to look at first (the
   web shows them ready to copy).  ETAPE does not send them: what to do when
   a volume is released is RMM policy.
   - **If RMM is already releasing it** (*pending release* in `RMM
     LISTVOLUME VOLSER`), the next expiration processing makes it scratch
     and what it holds is lost.  Reclaim it first, in this order: `RMM
     CHANGEVOLUME VOLSER REPLACE(NO)`, if it was to be replaced; `...
     RETPD(n)`, n the days it is still to be kept (or
     `EXPDT(yyyy/ddd)`); and only then `... HOLD`, which RMM refuses before
     that.  `REPLACE(NO)` alone does not keep it, nor does it change the
     action that it has on release: afterwards, give the next command too.
     The server may have listed it half an hour ago: when the answer says to
     look first, look.
   - `... RELEASEACTION(SCRATCH)`, if it had marked it to be replaced.  The
     server does not know the action that the volume had: it takes `SCRATCH`;
     if it was another (`RETURN`), give that one.  Give it before the job is
     run again: until then RMM, in `PROTECT` mode, lets no job write on the
     volume (`EDG4059I`, and the job ends with `S413-08`).
   - `... ERROR(WRITE(n)) FORCE`, which removes the write error it recorded.
     Without it, the next EXPROC would mark it to be replaced again
     (`REPLACE(PERM(1))`, what RMM does without a policy of your own).
   - **An EXPROC that ran while it was retained** may have set `REPLACE` as its
     action on release already, for that error, and the server may not know: it
     does not list again a volume that it guards with its `HOLD`.  The answer
     warns of it.  After removing the error, look with `RMM LISTVOLUME VOLSER`;
     if it says `Replace = Y` in `Action on release`: `RMM CHANGEVOLUME VOLSER
     RELEASEACTION(SCRATCH)`.  With that action, RMM lets no job write on it, and
     does not make it scratch when it expires.
   - `... HOLD`, if a mark of the server took it off (that of an earlier
     version, which took it off a `DIRTY` one), or if
     files came back and RMM has none: give it at once.  With `rmm_agent` on,
     the one that its mark took off the server puts again too, within minutes;
     if a job has the volume mounted, when it ends.
   - **A `HOLD` that stays on.**  The server removes the one it put once the
     volume is back in service.  It leaves it on, and says so in the answer
     and in its log, if it has no record of having put it (it fell just
     then), if RMM has changed the volume since, or if RMM had the volume as
     scratch and files of it came back: without that `HOLD`, RMM would hand it
     out, sooner or later, and they would be written over.  Once it is
     not needed: `... NOHOLD`.  In the last case, if no file of the volume is
     needed, also `... RELEASEACTION(SCRATCH)` and `RMM DELETEVOLUME VOLSER
     RELEASE`; not if a job has written another one since: `RELEASE` gives up the
     whole volume, and `NOHOLD` is enough for RMM to keep it until its date.
   - **Files come back and RMM has the volume as scratch.**  RMM hands it out,
     and they are written over.  The answer warns of it when it is so or when
     the server does not know (`rmm_agent` off, not listed since it started or
     since the cut, or RMM refused its `HOLD`): look at once with `RMM
     LISTVOLUME VOLSER` and, if it is scratch, `RMM CHANGEVOLUME VOLSER
     STATUS(USER) HOLD`.  With `rmm_agent` on, the server looks again and does
     it itself, usually within a minute.
   - **None comes back, and RMM had the volume as scratch.**  If RMM has no
     data set on it, the server gives it back within minutes (`NOHOLD` and
     `DELETEVOLUME RELEASE`).  A scratch tape that was used keeps in `RMM
     LISTVOLUME` the data sets of its last use: from that one it only takes the
     `HOLD` off, and it stays `USER` until the date that RMM has for it.  Not to
     wait: `RMM DELETEVOLUME VOLSER RELEASE`.  If an
     expiration processing ran while it was retained, RMM may have marked it to
     be replaced, for the write error that the server recorded; it does not go
     to scratch then.  Look a few minutes later: if it is *pending release* with
     `REPLACE` as the action pending, `RMM CHANGEVOLUME VOLSER REPLACE(NO)`,
     which RMM does not take before that.
5. **The files that come back** (`--overwritten-returns`).  When a file is
   written over, RMM uncatalogs it with every later file of the volume
   (`UNCATALOG(Y)`, its default in PROTECT mode).  Define those that are
   needed again in RMM and in the catalog.  If they are of an earlier use of
   the tape, RMM has the file of the cut job recorded in their place, and
   until that is put right it does not let them be read either (S413-08:
   `EDG4029I` the first one, `EDG4038I` the next ones).  In this order: `RMM
   DELETEDATASET 'dsn' VOLUME(VOLSER) FILESEQ(1) FORCE`, with the name of the
   cut one, and for each file, from the first one, `RMM ADDDATASET 'dsn'
   VOLUME(VOLSER) FILESEQ(n) FORCE`, with its whole name: the server only
   sees the last 17 characters, those of the label.
6. **A set of several volumes** is left incomplete: the command is for one
   volume.

**Replace** (stand-alone; web or `replace`, which also takes a
`RECOVERY` or a rejected journal): a new image is left, and the old one,
with its journal, goes to `quarantine/YYYYMMDD-HHMMSSZ-VOLSER/`.  For z/OS
it is lost; the file is kept there for `quarantine_days` or, without that
limit, until it is deleted by hand (6.3).  If it fails (another program has
the image open, a full disk), the answer says so and the order stays: the
server tries again every minute.

**In an RMM library** the volume is replaced when RMM releases it: a new
image is left and the old one goes to quarantine, as above.  The RMM flow
(`rmm_agent`) does it: a `DIRTY` one, by itself; a `RECOVERY` or a
`REJECTED` one, only if the operator orders it (web, **Replace with RMM**,
or the tool; `POST /api/v1/libraries/LIB/volumes/VOLSER/replace` with
`{"digest": ...}` and, to cancel, also `"cancel": true`):

```
python tools/etape_standalone.py replace LIB VOLSER
python tools/etape_standalone.py replace LIB VOLSER --operator ANA
python tools/etape_standalone.py replace LIB VOLSER --cancel --operator ANA
```

The first one only says where it is.  The second one orders it: the flow
sets `RELEASEACTION(REPLACE) NOHOLD` in RMM and waits for RMM to release the
volume by its own rules; if the volume is part of a set, RMM decides for the
set.  Not to wait, if what it holds is no longer good: `RMM DELETEVOLUME
VOLSER RELEASE`; the server sees it within half an hour
(`pending_every_seconds`, 4.2), or within a minute if the order is given
again.  **If RMM has no data set on it, there is no wait**: it is replaced
within minutes, and there may be no time to cancel it.  (A scratch tape that
was used does wait: `RMM LISTVOLUME` keeps the data sets of its last use.)  (A
`DIRTY` one does wait, if an operator took files of it back before that RMM does not know:
below, `RETURNED`.)  The order is recorded, with the operator's name, in
`etape-state/.etape-replace-orders.jsonl`.

The third one cancels it, as long as RMM has not released the volume: the
volume stays retained, and the answer gives the commands that leave RMM as
it was (above, point 4: give them soon, because RMM may be releasing it
already).  While there is an order, the volume is neither released nor taken
back.

**A `HOLD` of the installation's.**  It says that what the volume holds must
not expire, and the server never takes it off: with one on, the volume is
neither marked nor replaced.  For a `RECOVERY` or a `REJECTED` one the order is
refused; a `DIRTY` one, which the flow replaces by itself, waits (`waiting`:
`HOLD`).

- *If what it holds may expire*, remove it: `RMM CHANGEVOLUME VOLSER NOHOLD`.
  The order for a `RECOVERY` or a `REJECTED` one is given again a minute later.
  A `DIRTY` one goes on by itself: the server sees it within half an hour
  (`pending_every_seconds`, 4.2), also if it was removed with the server
  stopped.  Not to wait, `replace LIB VOLSER --operator`: it answers that no
  order is needed, and looks at the volume every minute for a quarter of an
  hour.  Before it marks the volume it puts a `HOLD` of its own on it, which
  the mark takes off.
- *If not*, leave it.  The volume stays retained, and takes no unit; to use
  what it holds again, take it back to its last committed file: the `HOLD`
  stays as it was.

The server takes as its own only the `HOLD` it has recorded.  If it falls, or
the service moves to the other node, between putting it in RMM and recording
it, or if ETAPESRV ends with the mark sent and not answered, the volume waits
as with one of the installation's: if nobody put any, remove it all the same,
and it goes on.

With `rmm_agent` off the server does not see what happens in RMM.  Before
turning it on again, look at the `HOLD`s put meanwhile on volumes that are back
in service: if the server had put one of its own there before, it takes the
one of now for its own and removes it.

Earlier versions did take it off a `DIRTY` one, when they marked it: one that
was already marked (`step`: `mark`) when this version was installed may be
released by RMM.  To keep it, take the volume back to its last committed file
and give the commands of the answer, which include that `HOLD`.

If it does not go on, the web and `GET /api/v1/retained` (`replacement`) say
which step it is in (`step`) and the last error of RMM (`error`):

- *Open in RMM* (`waiting`: `OPEN`): close it (above, point 3).
- *With a `HOLD` that is not the server's*, or that it cannot tell because RMM
  has changed the volume since (`waiting`: `HOLD`, also before it is ordered
  and for a `DIRTY` one): remove it, if what it holds may expire (above).
- *Marked, and somebody has changed its release action in RMM since*: the
  server marks it again by itself, and its log says so.  Not to replace it,
  cancel the order.
- *RMM does not know it* (`LISTVOLUME RC 12 reason 18`): define it like the
  others (6.1).
- *With files that an operator took back before and that RMM does not know*
  (`waiting`: `RETURNED`, a `DIRTY` one): the server does not replace it by
  itself, nor while the `HOLD` that guards them is on.  Take it back again or,
  if they are not needed, `RMM CHANGEVOLUME
  VOLSER NOHOLD` (if it has a `HOLD`), `RMM CHANGEVOLUME VOLSER
  RELEASEACTION(REPLACE)` and `RMM DELETEVOLUME VOLSER RELEASE`; the server
  sees it within half an hour and replaces it.
- *With an order back to its last committed file that did not end* (`waiting`:
  `ROLLBACK`, a `DIRTY` one): ask for it again.  Meanwhile the server does not
  replace it, for a day since it was asked for.
- *`rmm_agent` off* (`agent`: `false`): turn it on (4.2).

Before going back to an earlier version of the server, cancel the open
orders, give those commands and wait until the step (`step`) of each volume
whose order was cancelled is `hold` (`observed`, if it has a `HOLD` of the
installation's) before stopping the server: the earlier version does not read the
orders, and the volume would stay marked in RMM and without its `HOLD`.  And
take a `DIRTY` one that waits for a `HOLD` of the installation's back to its
last committed file first, or leave `rmm_agent` off: the earlier version takes
it off.

**In the web** (Retained), each volume with its state, the reason and
what to do, in words: `GET /api/v1/retained` gives them, and besides the
journal it says of each one `standalone` (whether its library is
stand-alone) and `reason_code`: `WRITE_CUT` (`DIRTY`), `COMMIT_FAILED`
(`RECOVERY`), `LEDGER_DAMAGED` (`REJECTED`), `LEDGER_UNREADABLE` (the
journal could not be read), `SESSION_ENDED` (the server retained it when
it lost the session that had it mounted), `IMAGE_NOT_VERIFIED`
(`MOUNTED` or `CLEAN`: at start, the image could not be checked against
the last confirmed one, because it is missing, could not be read or does
not match; a `MOUNTED` one is that of a server that stopped with the tape
mounted) or `OTHER`.  The
buttons, with the permission to replace, are the ones that the server says in
`remedies`: what it would accept now, by the same that it looks at when it
receives the order.  An empty list: nothing can be asked for now (for
example, another order has the volume, or its folder does not answer).
**Go back** (`rollback`: writes were cut; it shows what is
lost, asks to confirm that the job that was writing has ended and to accept
the files that come back, if any, and the VOLSER must be typed);
**Release** (`release`: the image is as long as at its last commit;
when there are uncommitted writes, the
web asks to confirm that the job that was writing has ended, which is
`discard_uncommitted`, and, if files that job was writing over would come
back, shows them and asks you to accept it or to replace the volume);
**Replace** (`replace`), in a stand-alone library, for a `DIRTY`, a `RECOVERY`
or a `REJECTED` one (the VOLSER must be typed), and, in an RMM one, **Replace
with RMM** (`order`: a `RECOVERY` or a `REJECTED` one; the VOLSER must be
typed) and **Cancel the order** (`cancel`), while it can be done.  An order may
still end in a 409: what is only known by reading the whole image is looked at
when it is asked for, and with a `HOLD` of the installation's the replacement
is offered and refused until it is taken off.  The RMM commands left to give
after one of these orders are shown at the end, to be copied, with what to
look at first.  A link opens the audit trail of that volume.

**Check the image** (a library's list of volumes, with the
`volume.verify` permission; `POST
/api/v1/libraries/LIB/volumes/VOLSER/verify`): the server reads the whole
image and compares it with the committed fingerprint of its journal.
`ok`: they match.  `mismatch`: they do not; it is recorded in the log and
in `etape-state/.etape-scrub-mismatch.jsonl`, and the next mount refuses
it (the volume is retained, as a damaged image).  `skipped`: it is not
read (mounted, taken by another order, no journal because it was never
mounted, not `CLEAN`, or changed while it was read).  It changes neither the
image nor the journal.

**The periodic check** (`image_scrub`, 4.2; off when absent) does that
same check by itself, without anyone asking: one thread for all the
libraries reads, one by one, the images whose journal is `CLEAN`, the one
checked longest ago first, and comes back to each one after `days` days.
It reads piece by piece, and waits as long as it has to between two of them:
not even inside a big image does it go over `mb_per_second`.  It skips a
volume that is mounted, retained or taken by another operation of the server,
and discards the reading if the image changes while it is read.  When the
server stops, or hands its turn to the other node, it leaves the image half
read at once and starts with it the next time.  It also lets go of it when a
mount asks for it, or an order that moves it (a return to scratch, the reclaim
of its space, its way out to the cloud), which waits for that less than a
second.  An error does not stop the check.  An image or a journal that is not
read leaves out only its volume, however many there are: the log says it once
(`ETAPE image scrub: the image of ... could not be read`, 10 volumes of a
library at most) and it is tried again at each round.  If what does not answer
is the folder, the rest of its library waits for the next round and the others
go on.  An image that does not
match is recorded in the log (`ETAPE image scrub: ... does not match its
committed evidence`), in `etape-state/.etape-scrub-mismatch.jsonl` and as
an `image_scrub_mismatch` event on the standard output, and the next
mount refuses it.  What has been checked is kept in
`etape-state/.etape-scrub.json`: a restart goes on where it was.  It
never changes an image or a journal.

How it is going, for each library, is in `image_scrub` of the API's `GET
/api/v1/libraries` and `GET /api/v1/libraries/{name}` (`null` without the
check): every how many days and at how many MB a second (`days`,
`mb_per_second`), the volumes checked and those that are not yet (`checked`,
`never_checked`), the time of the oldest check (`oldest`), those that do not
match (`mismatches`), the last one of them (`last_mismatch`: volume and time),
whether it is the first round (`first_round`), whether it is late (`late`) and
which volume it reads now (`reading`).  The metrics
`etape_library_image_scrub_*` (8.2) say the same without naming a volume.  It
is late when the oldest check is more than twice `days` days old, and never
during the first round: that is the alert `image.late` (8.3).  An image that
cannot be read any more gets older until it is that alert, and one that was
never read stays in `never_checked`; a volume whose files were taken out of the
folder does not count.  To know which
values are needed: `mb_per_second` times 86400 times `days` has to be more
than what the tapes take (20 MB a second are 51 TB in 30 days).

### 6.6 Cartridge capacity

The capacity of a cartridge is the logical end of tape: from there each
write ends with Unit Exception and z/OS switches volumes as with a real
unit.  The physical end is 1/16 further, and at least 8 MiB: that is the
room for what is already on its way when the warning arrives, with a
small custom capacity.  A program that ignores the warning
and gets there receives an end-of-tape error (`IEC215I 714-0C` at
CLOSE).  The end of a cartridge counts everything it holds, also what
earlier mounts wrote (a DISP=MOD).  Those 8 MiB belong to
the end the server states; ETAPESRV also counts each mount with its
sixteenth.  That is why a custom capacity should not be lower than 16
maximum blocks of the unit (about 1 MB on 3480 and 3490E, 4.2 MB on a
3590): with less, a single block can pass both ends at once and the job
ends with an error instead of switching volumes.

Each medium has the capacity of IBM's table (OAM, idao300 ch. 2), in
decimal bytes as IBM writes it:

| Unit (`drive_type`) | MEDIA1 (CST) | MEDIA2 (ECCST) | MEDIA3 (HPCT) | MEDIA4 (EHPCT) |
|---|---|---|---|---|
| 3480 | 200 MB | | | |
| 3490E | 400 MB | 800 MB | | |
| 3590 (the 3590-1) | | | 10 GB | 20 GB |

A library can give a medium a custom capacity, as a virtual tape library
presents volumes larger than the cartridge: `"capacity": {"MEDIA2":
4000000000}` (from 0, no limit, to 4 TB).  z/OS still sees the same
medium.  `capacity_bytes` (4.2) is another way to give the base medium's.

The driver counts in 64 bits: a
capacity of up to 4 TB is also valid with compression.

## 7. Administration API and web

### 7.1 Access

- Web: `http://127.0.0.1:3495/ui/` (or the port of `--api-port`), in
  Spanish and English.  API: `/api/v1/` on the same port.
- Screens: Getting started (each step of the installation, checked),
  Overview, Alerts (8.3), Libraries (and the detail of each one with its
  volumes), Units, Retained, Audit, Changes (the administration journal),
  Configuration, Systems, Users, Servers and About.
- The web comes already built (`web/dist`) and the server itself serves
  it: neither Node.js nor another web server is needed.  Only whoever
  changes it builds it again (`npm ci && npm run build` in `web/`).
- The server always serves the web whole: it holds it in memory and takes a
  new one, with no restart, when all the files named in
  `web/dist/etape-web.json` (name, size and SHA-256) are there; while one
  is copied or built it goes on with the one before.  Started with an
  incomplete copy, it answers 404 "The web is not complete" and the
  server's log says which files are missing or are not its own: copy the
  whole `web/dist` again.  The tapes and the API do not depend on it.
- From another machine: an SSH tunnel or the API on the network with TLS
  (`INSTALL.en.md`, 5.1; 7.4).
- **Renewing the certificate of the API, with no restart.**  Copy the new
  certificate and its key over the same files (`--api-tls-cert` and
  `--api-tls-key`), in any order.  The server looks at them every 30 seconds:
  the next connections use the new one and the open ones go on.  The log says
  so: `ETAPE: THE MANAGEMENT API USES ITS NEW CERTIFICATE, GOOD UNTIL ...`.  If
  the new one is not good (the key is not its own, it has a password, it has
  ended, or the file is half written) the one before goes on, and after two
  minutes the log and the alert `certificate.refused` (8.3) say it.  The key has
  no password; the file of the certificate may have the intermediate ones after
  it, whose end nobody looks at.  In a container, mount the folder of the
  certificates and not each file: one that is mounted alone does not change
  when it is replaced.
- `GET /api/v1/status` says, besides the state of the libraries, the
  sessions and the disk: `listener`, where ETP2 listens (`host`, `port` and
  `loopback_only`, true when it listens only on the loopback and z/OS can
  never connect; `null` before it listens); in `systems`, each system's
  `addresses`; `restart_commands`, this installation's restart commands
  (`service`, 4.2; `[]` without them); `scratch_supply`, the low-scratch
  warning (6.4); and `store_id`, the identity of this server's store: the
  same 32 hexadecimal digits z/OS says in `ETAP617I ... STORE` (`F
  ETAPESRV,SERVER`, 5), to check that the STC talks to this store and not to
  another one.  Also `instance`, the name of this server (`--instance-name`,
  4.1), and `alerts`, how many are active, of what severity, and how many
  destinations fail (8.3); `certificates`, those that this server uses
  (`use`), until when each is good (`ends`, `days_left` and `state`: `ok`,
  `ending` with 30 days or less, `ended` or `unknown`) and, in `problem`,
  why what its files have now is not in service; and `libraries_missing`,
  the names of the libraries out of service (4.3.2).  The volumes mounted,
  here and in the libraries, are those that a session of z/OS has mounted
  now.
- For diagnosis, in each library of `GET /api/v1/libraries` (counters
  since the server started, for support; they may change from one
  version to another): `mount_hash`, the write mounts that took the
  image's kept fingerprint (`kept`) or had to read it (`read`); and
  `fsyn`, with `sync.write_through`, the write commits appended to the
  image (`append`) or made in a new image (`candidate`) and the bytes
  written as they arrived (`write_through_bytes`).
- `GET /api/v1/setup` (the permission to see): what the installer left in
  the `zos` folder next to `etape.json`.  `zos_folder` (the folder, or
  `null` when there is none), `files` (the text of `ETAPECFG.txt` and
  `ETAPTEST.jcl`, when they are ASCII files of 16 KB at most) and
  `present` (the names of the folder's files).  That is how the Getting
  started page shows the ETAPECFG the installer wrote and its test job.
  It never gives an error: with no folder, `null`, `{}` and `[]`.
- A program that calls the API encodes the names in a path, as any URL: the
  library `LIB@1` is `/api/v1/libraries/LIB%401`.
- Without a token, for monitoring: `GET /api/v1/health` (the process
  answers: alive) and `GET /api/v1/ready`, which gives 200
  `{"status": "ready"}` only when the server can serve tapes now (ETP2
  listens, the first library is open and, with `ha`, this node holds the
  epoch HELD, its write permit alive and no drain) and otherwise 503
  `{"status": "not ready", "reasons": [...]}`.  Another library out of service
  (4.3.2) does not change it: `libraries_missing` says how many.  A load balancer or an
  orchestrator sends traffic by `/ready` and restarts by `/health`: a
  standby node is alive but not ready.  The API of a high-availability
  node (`--ha-port`) also answers `/api/v1/ready`, 200 only on the node
  that serves.  `python tools/etape_health.py` (or `--ready`) asks them and
  ends with 0 or 1; the Docker image uses it as its HEALTHCHECK.
- With a token of its own, for a monitoring program: `GET /metrics` (8.2).
- The interface uses Carbon, IBM's design system: "Carbon is IBM's
  enterprise-ready, open-source design system, shaped by the IBM Design
  Language" (carbondesignsystem.com; Apache 2.0 license).  It is the
  visual language of the IBM Z tools, designed for enterprise
  applications, and the professional look we want for the product.
  Using Carbon does not mean that ETAPE is an IBM product or that IBM
  endorses it.

### 7.2 Authentication modes

- **Token**, the single key (while there are no users): the API asks for
  `Bearer` with the contents of `.etape-api-token`, and that token has all the
  permissions.
  Only for a local installation used by one person.  On Windows the file has
  the access of its folder: who can read it, in `INSTALL.en.md`, 5.3.
- **Users** (from the first one, and from then on always: 7.2.2): each person
  signs in with their user and password (7.2.1); the session expires after 30
  minutes without the user's activity or after 12 hours.  The tools use
  **service keys** (7.4.2).

**The failed attempts.**  5 in a row of a user from one address lock it from
there for 15 minutes (the running server keeps it), and 50 from anywhere, from
every address, for 5 minutes; "Unlock" in Users lifts both.  The failures of one
do not close the door to another who comes from the same address (an SSH tunnel, a
proxy, a container): who is not locked signs in with their password.  With 10
failures in 10 minutes, or 20 in 6 hours if they have not ended, whoever they are
of, there is an alert, `login.failures` (8.3).

**Inactivity.**  The web asks for data every few seconds, but that is not
activity.  The browser measures the user's (keyboard, mouse, wheel, touch
screen) and closes the session, on the server too, a little before the
server would end it: 28:50 after the last input.  2 minutes before (at
26:50) it warns, with a button to go on; what was not saved in an open
dialog is lost.  An input after more than a minute without a request that
renews the session sends one at once (a `GET /api/v1/me`), so that a key
followed by hiding the tab renews it too.  The tabs of one browser with
the same session (a
duplicated tab) share the activity: the one in use keeps another from
closing it.  The server stays in charge: a GET the web sends with no
activity of the user in the last minute carries the header
`X-ETAPE-Background: 1`, and then it does not renew the session; a
request of the user does renew it.  The header counts only on a GET and
only for a session: an API key does not expire by inactivity and its last
use is always recorded.  The 12 hours of a session end it even while it
is in use, with no warning before: the user signs in again.

The API validates each operation by role, whether it comes from the web
or from a program: what the role does not allow is refused (403) and
recorded in the journal.

#### 7.2.1 The password

- It has 12 characters or more; `min_password` of `security` (4.2) asks for more.
  Any of them is good, blanks too: a phrase of several words is better than one word
  with signs.
- It is not the name of the user, not with figures, signs or another obvious word
  after it either, nor one of the most obvious (one character repeated, a row of the
  keyboard, `password` and the like).
- **One that somebody else set is changed at the first sign-in.**  That of a new user
  and the one an administrator resets are known to who typed them.  Until its user
  changes it, the API lets it do nothing else: the web asks for it at the sign-in, and
  a program gets 403 with `"change_password": "given"`.  With `etape_users.py add` or
  `passwd`, `--own` says that its own owner types it.
- **Expiry**, only when it is asked for: with `password_days` in `security` (0 by
  default, never), an older password has to be changed at the next sign-in, in the same
  way (`"expired"`).  A session that is open is not cut.
- The API keys go on in both cases: they are of programs.

When `min_password` is raised, nothing is asked of who has a shorter one: it holds from
the next change.

#### 7.2.2 The single key, and users that are missing

The first user leaves a mark in the `etape-state` of the primary library,
`.etape-has-users`.  From then on the single key opens nothing, though the users file is
missing (deleted, or a copy restored halfway).  Then nobody comes in: the API answers
503 with the reason, the log says it (`ETAPE management API: The users of this server
are gone ...`) and there is an alert, `users.missing`.  **The tapes go on**: they do not
depend on the API.  With the API on another address than the loopback (`--api-host`) it
is the same: the server starts and opens nothing.  To come in again, one of the two:

- **Put the file back.**  With the server stopped (2.2), put `admin/etape-users.db` back
  from the backup (4.3), with its owner and its permissions, and start.
- **Begin again.**  On the server machine, `python tools/etape_users.py --config FILE
  add NAME --role admin-seguridad --own`: it holds at once, with no restart.  Then, from
  the web, the others; and to each tool its new key (7.4.2), for those of before were in
  the lost file.

**A file that is there and cannot be read** (a disk that fails, a copy that did not end)
is the same, with another reason: `The file of the users, etape-users.db, is damaged` or
`... cannot be read now`, the same alert, and the tapes go on.  That of the backup is put
back, as above.  Without a backup: with the server stopped, set `admin/etape-users.db`
aside (with its `-wal` and its `-shm`), start and begin again.

**To go back to the single key on purpose**, in a test installation: with the server
stopped, remove `.etape-has-users` and `admin/etape-users.db` (with its `-wal` and its
`-shm`) and start.  The users and their keys are lost.

**To forbid it.**  With `"security": {"single_key": false}` (4.2) the single key does not
open the API when there is no user either: it is 503 until the first one is made with
`etape_users.py`.  Recommended in production.  The two orders of the planned switchover
of a high availability node use the contents of the token file, as before (4.4).

### 7.3 Roles

| Role | Can |
|---|---|
| `consulta` (Viewer in the web) | See everything except the audit trail and the change log |
| `operador` (Operator) | See, read the audit trail, return volumes to scratch (stand-alone) and take back one returned by mistake (6.3.1), approve replacements, take back, release and replace retained volumes (6.5), verify an image, order the copies of the cloud (4.3.3) and send a test alert (8.3) |
| `admin-librerias` (Library administrator) | See, audit trail and change log, add volumes, create, modify and delete libraries, verify an image, order the copies of the cloud (4.3.3) and send a test alert (8.3) |
| `admin-seguridad` (Security administrator) | See, change log, manage users and registered servers, restart or stop the server (2.4) (touches no tape: to work with tapes, another user with `operador` and `admin-librerias`) |
| `auditor` (Auditor) | See, audit trail and change log and verify an image |

When a user lacks a permission, the web says which role that action
needs; the API refuses the request (403) even when it is sent by hand.

### 7.4 Users

They are managed on the server machine with `tools/etape_users.py`, which
works on the users file (it is also the emergency access; the configuration, `--config FILE` or the variable `ETAPE_CONFIG`; `--role` is repeated to give several roles, `--password-stdin`
reads the password from standard input and `--own` says that its own owner types it, 7.2.1):

```
python tools/etape_users.py --config FILE add NAME --role admin-seguridad --own   the first one, oneself: asks for the password twice
python tools/etape_users.py --config FILE key NAME --file <token file>            service key for the tools
python tools/etape_users.py --config FILE keys NAME                               its keys and their last use
python tools/etape_users.py --config FILE revoke-key NAME ID                      one alone (the ID, that of keys)
python tools/etape_users.py --config FILE list | roles | passwd | disable | enable | unlock | revoke-keys
```

`passwd` does the same as "Reset the password" in the web: it ends the sessions of the
user and the keys it made for itself, because who had the password of before may know
them.  Those of `key`, of the tools, go on, and the command says so.

Without `--config` or `ETAPE_CONFIG` the tool says so in one line and
ends with exit status 2.  As root on Linux, on an installation whose data
belong to another user (the `etape` account of the systemd service), what
it makes (the users database and its journals, the admin journal, a key
file) is given to the folder's owner, so that the server can still write
it.

The first `add` switches the API to users mode and the token is no longer
valid: the tools keep working when `key` writes a service key in the
token file.  After that, the `admin-seguridad` user adds the others from
the web (Users).

**The users of the guided install** (`INSTALL.en.md`, quick install):

- The administrator (`admin` by default): only `admin-seguridad`, which
  touches no tape (separation of duties).
- The operations user, when asked for (`operator` by default, or
  `operador` in a Spanish installation): `operador` and
  `admin-librerias`, the one who works with libraries and tapes.  When it
  was not made, the administrator makes it in the web: Users, New user
  (the Getting started page reminds of it in its step for the operations
  user).
- `etape-tools`, the account of the server's tools (`etape_standalone.py`,
  `etape_diag.py`...): `operador` and `admin-librerias`, no password in
  use; it enters only with its service key, which does not expire, in the
  token file (how to change it: 7.4.2).  The web tags it "Server tools" and warns before
  deactivating it or revoking its keys: the tools would get 401 until it
  is given another one on the server machine (`python
  tools/etape_users.py --config FILE key etape-tools --file <token
  file>`).

Access from other machines:

- An SSH tunnel, without changing anything: `ssh -L 3495:127.0.0.1:3495
  user@server` from the administrator's PC and `http://127.0.0.1:3495/ui/`
  in its browser (the installer gives the command filled in).
- The API on the network: `--api-host` with the address, `--api-tls-cert`
  and `--api-tls-key`, and at least one user (without that the API does
  not start on another address: `ETAPE: MANAGEMENT API NOT STARTED`, and
  the tape service goes on, 4.1).  On the installed service:
  `INSTALL.en.md`, 5.1 (systemd) and 5.3 (Windows).  The API's port, in the
  firewall, only for the administrators' PCs.

#### 7.4.1 My API keys

Each user makes their own keys for their scripts and tools in the web,
**My API keys** (the header icon next to the password), without anybody
handing out the server's key:

- A key enters the API with the same roles as its user.
- It has a name (what it is for) and ends after 30, 90 (the default), 180
  or 365 days.  An ended key is refused (401) and stays in the list until
  it is revoked.
- It is shown **only once**, when it is made: the server keeps only its
  SHA-256 digest.  If it is lost, revoke it and make another.
- It is made only from a web session (user and password), never with
  another key, and asks for the password again (a session held open a
  moment is not enough to get a one-year key); at most 10 live keys per
  user.
- Changing one's own password does not end the keys (they are the
  scripts'); a new password set by the `admin-seguridad` user (Users), or
  with `etape_users.py passwd`, does, because someone else may know it.
- The list says when it was made, its last use and when it ends;
  **Revoke** cancels it at once.
- Making and revoking are recorded in the administration journal (without
  the key).

A script sends it with every request: `Authorization: Bearer <the key>`.
The API: `GET /api/v1/me/keys`, `POST /api/v1/me/keys` (`{"name", "days",
"password"}`; a wrong password, 403)
and `DELETE /api/v1/me/keys/{id}`.  The `admin-seguridad` user sees those of a
user, with their last use, and can revoke one alone (Users, See the keys) or all
of them (Revoke the service keys).  The keys of `etape_users.py key` do not end:
they are for the server's own tools.

A login refused for too many attempts (423) says in the `Retry-After` header how
many seconds to wait, and in `lock` which lock it is: `address` (from that address) or
`user` (from every address).  `GET /api/v1/users` gives for each user `locked`, `lock`,
`locked_addresses` and `change_password` (7.2.1), and `PATCH /api/v1/users/NAME
{"unlock": true}` (Unlock in Users) lifts both.  So does the command `etape_users.py
unlock` on the server machine, at once.

#### 7.4.2 Changing a key without a cut

Change them every so often (every year, say), and at once when somebody who should not
may have read one, or when who knew it leaves the team.  Nothing here stops the server
nor touches the tapes.

**That of the server's tools** (`etape-tools`):

1. The new one, in the same file, and the one of before alive for one more day:

   ```
   python tools/etape_users.py --config FILE key etape-tools --file <token file> --replace 24
   ```

   The tools read the file each time: they use the new one already.  `--replace` is the
   hours left to those that `key` made before for that user: 0, none; 720 at most.
   Without `--replace` they stay alive for ever.  If the file cannot be written, the new
   one is undone and those of before do not change.
2. Take the new one to whoever has a copy of the old one: another machine, a script.
3. See who uses each one: `python tools/etape_users.py --config FILE keys etape-tools`, or
   Users, See the keys.  The last use is written once a minute at most.  If the old one
   is still in use, somebody of step 2 is missing.
4. When nobody uses it any more there is nothing to do: it ends by itself.  To end it
   before, `revoke-key etape-tools ID` or Revoke in the web: that one alone.

**That of one's own script** ("My API keys"): make another one with another name, put it
in the script, see in the list that the new one is used and the old one is not, and
revoke the old one.

**That of the metrics** (8.2): change the file of the server and then that of the program
that reads them.  The server reads it again every minute while somebody asks, with no
restart; the readings of that while, with the old one or the new one, may get a 401.  When
nobody has asked for more than two minutes, it reads it before it answers.

**The single key** (without users): with the server stopped, delete `.etape-api-token`; at
the start it makes another.  Better, make the users.

**A key that somebody who should not may have read:** without waiting, `--replace 0`, or
revoke it.  The administration journal (7.6) says which changes were asked for with it
(`key`).

**The keys, only by https.**  `etape_standalone.py`, `etape_cloud.py`, `etape_diag.py` and
`etape_mcp.py` do not send the key by http to another machine, nor follow a redirection:
the first two end with exit status 2 and say so.  From another machine, https (`--cafile`
with one's own CA) or an SSH tunnel to `http://127.0.0.1:3495`.  The orders of a high
availability node (`per_drive_node.py status`, `takeover`, `drain`, `release` and `resume`;
4.4) send it by http, and so only to their own machine: with another `--host` they end with
exit status 2.  Nor do they go through the proxy of the environment.

### 7.5 Several servers

Each server is autonomous with its web.  In **Servers**, the
`admin-seguridad` user registers other servers (HTTPS, except on the same
machine) and the web shows the whole set; each server still validates its
own operations with its users.

### 7.6 Administration journal

Every operation that changes something (through the web, the API or
`etape_users.py`) is recorded in `admin/etape-admin-YYYYMM.jsonl` with
who, from where, what and the result.  Each line has its number (`n`), also
those of `etape_users.py` beside a running server; a journal of an earlier
version may have one twice, and then both lines are kept and shown.  If the
journal cannot be written, the change is refused (503).
The line of a change asked of the API, and that of one without permission
(403), also says with which API key it was asked for (`key`: its `id` and its
name, which one made with `etape_users.py` does not have; never the key).
`null` is a session of the web or the single token; the lines of an earlier
version do not have it.
A tape that leaves the disk (4.3.3) is recorded before it leaves.  If it is of
another library and the folder of the first one does not answer in 15 seconds,
or gives an error, that line is in the `etape-state/admin` of the tape's library, and the log says so; the web and the
API only show the journal of the first one.  With users, a request refused before
knowing who it is (no credential, a wrong or expired credential, a failed
sign-in) is recorded once per client and minute, and the rest are counted
in one line per minute (`(refused requests)`, with the clients, the
states and the users tried): a scanner or a tab with an expired
session no longer fills the tape disk.

A download (8) leaves two lines: when it begins, who asks for it and with which
filters (if the journal cannot be written, there is no download: 503), and when it ends, `rows` and
`bytes` and how it ended: `whole`, `the client went away`, `the server stopped`
or `failed` (an error, which is in the log).  `months_away` are the months that are
missing from it.  Looking at a page is not recorded, unless `"journal_reads": true`
(4.2) asks for it: one line for who looks and with which filters, and no other
while the same is looked at without leaving it for 10 minutes.

The journal is searched by dates, person, method, status and whether it was
refused, and it is downloaded, as the audit trail (8).

### 7.7 The requests of the API

All the requests, with the permission that each needs.  Without users, the token of
the API has them all (7.2), but for what belongs to a user itself.  Which role has a
permission: `GET /api/v1/me` says those of whoever asks, and 7.3 says it in words.
The bodies and the answers are JSON; an error is `{"error": "why"}` with its status.
Any other path, or a method that is not here, is a 404 or a 405.

| Request | Permission | What it does |
|---|---|---|
| `GET /api/v1/health` | none | Whether the process answers (7.1). |
| `GET /api/v1/ready` | none | Whether it can serve tapes: 200, with how many libraries are missing, or 503 and why (7.1). |
| `GET /api/v1/auth` | none | `token` or `users`: how to sign in (7.2). |
| `POST /api/v1/login` | none | Signs in: `{"user", "password"}`. |
| `GET /api/v1/me` | the user itself | Who asks, with its roles and permissions. |
| `POST /api/v1/logout` | the user itself | Ends its session. |
| `POST /api/v1/me/password` | the user itself | Changes its password. |
| `GET /api/v1/me/keys`, `POST /api/v1/me/keys`, `DELETE /api/v1/me/keys/{id}` | the user itself | Its API keys (7.4.1). |
| `GET /api/v1/status` | `read` | The state of the server, with `instance`, `alerts` and `libraries_missing` (7.1). |
| `GET /api/v1/metrics` | `read` | The metrics (8.2); also with their own token, and as `/metrics`. |
| `GET /api/v1/alerts` | `read` | The active alerts, those that ended, the destinations and the last deliveries (8.3). |
| `POST /api/v1/alerts/test` | `alert.test` | Sends a test to a destination: `{"destination"}` (8.3). |
| `GET /api/v1/openapi.json` | `read` | The description of the API for a program (OpenAPI 3.1): what each request takes and answers.  It is also the file `docs/etape-openapi.json`. |
| `GET /api/v1/libraries`, `GET /api/v1/libraries/{library}` | `read` | The libraries, or one: its state (`state`; `missing` says why it is), its units, media, disk and scratch. |
| `GET /api/v1/libraries/{library}/volumes` | `read` | Its volumes, by pages: `state`, `prefix`, `offset` and `limit`. |
| `GET /api/v1/libraries/{library}/totals` | `read` | Its tapes added up by state, the biggest and the least used (`top`), and what it grows each day (7.9). |
| `GET /api/v1/volumes` | `read` | The tapes of every library whose name begins so: `prefix`, `offset` and `limit` (7.9). |
| `GET /api/v1/volumes/{volume}` | `read` | The card of a tape: state, sizes, files, mounts, copies and checks (7.9). |
| `GET /api/v1/devices` | `read` | Every unit and its library. |
| `GET /api/v1/units` | `read` | What each unit does: its tape, its job, since when, its bytes and what waits (7.9). |
| `GET /api/v1/systems` | `read` | The z/OS systems (4.2.1). |
| `GET /api/v1/retained` | `read` | The retained volumes and what can be done with each (6.5); in `libraries_missing`, the libraries out of service, of which nothing is known (4.3.2). |
| `GET /api/v1/config` | `read` | The saved configuration and what waits for a restart. |
| `GET /api/v1/setup` | `read` | What the installer left for z/OS (7.1). |
| `GET /api/v1/peers` | `read` | The registered servers (7.5). |
| `GET /api/v1/ha` | `read` | The lease of this node; 404 without `ha` (4.4). |
| `GET /api/v1/cloud` | `read` | The cloud: the store, the transfers and each library (4.3.3). |
| `GET /api/v1/audit` | `audit.read` | The audit trail, the newest first, by pages: `since`, `until`, `system`, `library`, `volume`, `job`, `dsn`, `event`, `device`, `order`, `limit` and `cursor` (8). |
| `GET /api/v1/usage` | `audit.read` | The report of use: mounts, time of unit and bytes, added up by job, user, system or what is asked for (7.9). |
| `GET /api/v1/export/usage` | `audit.read` | The same report, as a CSV, with `separator` (`comma` or `semicolon`) (7.9). |
| `GET /api/v1/admin-log` | `adminlog.read` | The administration journal, the same way: `since`, `until`, `operator`, `method`, `status`, `refused`, `order`, `limit` and `cursor` (7.6). |
| `GET /api/v1/export/audit` | `audit.read` | The audit trail in a file, with the same filters, `format` (`csv` or `jsonl`) and `separator` (`comma` or `semicolon`) (8). |
| `GET /api/v1/export/changes` | `adminlog.read` | The administration journal in a file, the same way. |
| `GET /api/v1/export/volumes` | `read` | The volumes of all the libraries, or of one (`library`), in a file: `state`, `prefix`, `format` and `separator`.  503 if one is missing: ask for the others one by one. |
| `POST /api/v1/cloud/pause`, `POST /api/v1/cloud/resume` | `volume.cloud` | Stops the copies, or starts them again (4.3.3). |
| `POST /api/v1/libraries/{library}/volumes/{volume}/copy`, `POST /api/v1/libraries/{library}/volumes/{volume}/recall`, `POST /api/v1/libraries/{library}/volumes/{volume}/evict` | `volume.cloud` | Copies a tape now, brings it back, or takes it out of the disk (4.3.3). |
| `POST /api/v1/libraries` | `library.create` | A new library, from the next start (6.1). |
| `PATCH /api/v1/libraries/{library}` | `library.change` | Changes it, from the next start. |
| `DELETE /api/v1/libraries/{library}` | `library.delete` | Takes out an empty one, from the next start; no file is deleted. |
| `POST /api/v1/libraries/{library}/volumes` | `volume.add` | New scratch volumes, at once (6.1). |
| `POST /api/v1/libraries/{library}/volumes/{volume}/scratch` | `volume.scratch` | Returns a volume of a stand-alone library to scratch; with `{"since"}`, only if it is still as it was seen (6.4). |
| `GET /api/v1/libraries/{library}/quarantine` | `audit.read` | What is in quarantine, what it takes and when each folder is deleted: `volume`, `offset` and `limit` (6.3.1). |
| `GET /api/v1/libraries/{library}/volumes/{volume}/restore`, `POST /api/v1/libraries/{library}/volumes/{volume}/restore` | `volume.scratch` | What taking back a tape returned to scratch by mistake would do, with the z/OS commands, and does it: `{"folder", "newer_image"}` (6.3.1). |
| `POST /api/v1/libraries/{library}/volumes/{volume}/verify` | `volume.verify` | Checks its image (6.5). |
| `POST /api/v1/libraries/{library}/volumes/{volume}/release` | `volume.replace` | Returns a retained volume to service (6.5). |
| `POST /api/v1/libraries/{library}/volumes/{volume}/replace` | `volume.replace` | Replaces it, or orders it (6.5). |
| `GET /api/v1/libraries/{library}/volumes/{volume}/rollback`, `POST /api/v1/libraries/{library}/volumes/{volume}/rollback` | `volume.replace` | What going back to its last committed file would do, and does it (6.5). |
| `GET /api/v1/users`, `POST /api/v1/users`, `PATCH /api/v1/users/{user}` | `user.manage` | The users (7.4). |
| `GET /api/v1/users/{user}/keys`, `DELETE /api/v1/users/{user}/keys/{key}` | `user.manage` | The API keys of a user, with their last use, and to end one alone (7.4.2). |
| `POST /api/v1/peers`, `DELETE /api/v1/peers/{server}` | `server.manage` | Registers another server, or takes it out (7.5). |
| `GET /api/v1/server/drain` | `read` | How long a restart would take, and the one that waits for its moment, with what it waits for (2.4).  `jobs` and the jobs, as in `units`.  409 on a node of `ha`. |
| `POST /api/v1/server/drain`, `DELETE /api/v1/server/drain` | `server.manage` | Restarts or stops the server when no volume is mounted: `{"action": "restart" or "stop"}` and, if wanted, `deadline_seconds`, `hold_seconds`, `started` and `anyway`; or cancels it (2.4). |
| `POST /api/v1/ha/drain`, `POST /api/v1/ha/release` | `server.manage` | A planned handover, or the end of the service of this node.  Only with the token of the API, never the session of a user. |

A program sends its credential in each one, `Authorization: Bearer ...`.  The cloud,
the metrics, the alerts and the rules of the entrance are changed only in the
configuration file: a body with `cloud`, `metrics`, `alerts` or `security` is a 400.
While a user has to change its password (7.2.1), its session can only ask for `GET
/api/v1/me`, `POST /api/v1/me/password` and `POST /api/v1/logout`.

**The description for programs.**  `GET /api/v1/openapi.json` says, of each request of this
version, what it takes, what it answers, its errors and its permission
(`x-etape-permission`).  A client can be generated from it.  What it names is there, but there
may be more: a new version may answer keys that are not there today, and another value where
the list is open (`x-extensible-enum`).  A program has to ignore a key that it does not know
and take another value.  Until 1.0.0 the API may change in other ways too, and `CHANGELOG.md`
will say it.

What is asked of a library out of service (4.3.2), or of a tape of it, is a 503 with the
reason.  What does not touch its folder can be changed, from the next start.

### 7.8 The MCP server: an AI assistant that looks at the server

`tools/etape_mcp.py` lets an AI assistant look at this tape server and answer questions such
as "what alerts are there" or "what can be done with this retained volume".  Only if it is
started for that, and a person confirms each time, it also asks for what an operator asks for
in the web.  MCP (Model Context Protocol) is the protocol with which an assistant uses the
tools of others.

- It is a program apart and optional, of one file, on the PC of whoever uses the assistant.
  The program of the assistant (the client) starts it and talks to it by the standard input
  and output: it opens no port.  The tape server neither starts it nor needs it.
- It only calls the API (7.7), with the key of a user, and it can do what that user can
  (7.3).  It opens no folder of ETAPE and gives no commands to z/OS.
- It has nothing to make or take out libraries, volumes, users, keys or servers, nor for the
  configuration or the high availability: that is done in the web or on the server machine.
- **What it reads leaves the installation.**  The names of jobs, users and data sets, the
  VOLSERs, the unit numbers and the address of this server go to the assistant and, with it,
  to the provider of its model.  Decide before whether that is allowed.

#### 7.8.1 Setting it up

1. **What it needs.**  Python 3.11 or later, with nothing else to install.  The file
   `tools/etape_mcp.py` of the version of the server; it can be copied alone.  The API within
   its reach: by HTTPS (7.4) or, on the same machine or with an SSH tunnel, at
   `http://127.0.0.1:3495`.  And a client that starts MCP servers by the standard input and
   output ("stdio"), with version 2026-07-28, 2025-11-25 or 2025-06-18 of the protocol.  For
   the changes it also has to know how to ask the person (`elicitation`).
2. **A user for it.**  In the web, Users, New user (the `admin-seguridad` user does it): for
   example `assistant`, with the role `consulta` (Viewer) only.  With `auditor` it also reads
   the audit trail and the journal.
3. **Its key.**  Sign in to the web with that user and, in My API keys, Make a key, with a
   name that says whose it is (`mcp-pc-ana`) and the shortest validity, 30 days (7.4.1).  Do
   not give it a key of `etape_users.py key`, which does not end, nor that of the server's
   tools.
4. **The file of the key**: the key alone, in one line, and only whoever uses the assistant
   may read it.  On Linux, this command; then paste the key, Enter and Ctrl-D:

   ```
   (umask 077; cat > ~/etape-key.txt)
   ```

   On Windows, in PowerShell; in Notepad, paste the key and save:

   ```
   notepad $HOME\etape-key.txt
   icacls $HOME\etape-key.txt /inheritance:r /grant:r "$(whoami):F"
   ```

   If another user can read it, on Linux the program does not start; on Windows it starts and
   says so.
5. **The client.**  Those that start programs usually take a JSON like this one; in which file
   it goes is in their documentation:

   ```json
   {
     "mcpServers": {
       "etape": {
         "command": "python",
         "args": ["C:/ETAPE/tools/etape_mcp.py",
                  "--url", "https://tapes.example.com:3495",
                  "--key-file", "C:/Users/ana/etape-key.txt"]
       }
     }
   }
   ```

   The paths, whole, and on Windows with `/` or with `\\`.  On Linux, `python3`.  With the
   server in a container and the assistant on its same machine, `command` is `docker` and
   `args` begins with `exec`, `-i`, `etape-server`, `python` and `/app/tools/etape_mcp.py`; the
   file of the key then has to be inside the container.
6. **Trying it.**  Start the client again and ask it for the state of ETAPE.  The program says
   in its error output, which many clients keep in a log, who it talks to:
   `etape_mcp: the tape server is https://tapes.example.com:3495, asked as the user
   assistant`.

| Option | What for |
|---|---|
| `--url` | (mandatory) The API: `scheme://machine[:port]` and no more, without `/ui/`.  With `http`, only this same machine.  With `https` it always checks the certificate; on Windows, `https` with `localhost` takes 2 seconds more for each request than with `127.0.0.1`.  It uses no proxy. |
| `--key-file` | (mandatory) The file with the key.  The key cannot be given in another way.  If the server stops taking it, the program reads the file again. |
| `--ca` | The certificates (PEM) that signed that of the server, if this PC does not recognize them.  This file is read only at the start. |
| `--allow-changes` | Offers the tools that change something too (7.8.2).  Without it, the assistant does not see them. |
| `--version` | Says its version and ends. |

#### 7.8.2 The tools

A tool is what the assistant can ask for.  These only read:

| Tool | Permission | What it gives |
|---|---|---|
| `status` | `read` | The state in short: libraries out of service, alerts, connection with z/OS, units, mounted and retained volumes, scratch, disk and cloud. |
| `alerts` | `read` | The active alerts, the last ones that ended and whether the messages reach their destinations (8.3). |
| `libraries` | `read` | The libraries, or one with each of its units. |
| `mounted` | `read` | The units that have a tape now. |
| `units` | `read` | What each unit does: job, step and data set, since when, whether it reads or writes, the bytes, and the mounts that wait or were refused (7.9). |
| `volumes` | `read` | The volumes of a library, by state or by the beginning of the VOLSER. |
| `volume` | `read` | All about one volume: its library, state and unit, why it is retained and what can be done, its copy in the cloud and, with the permission `audit.read`, its last 10 audit records. |
| `card` | `read` | The card of a tape: sizes, files, last mounts with their bytes, older images, copies and last check (7.9). |
| `retained` | `read` | The retained volumes, why, and what can be asked for with each one (6.5). |
| `quarantine` | `audit.read` | What a library has in quarantine, what it takes and until when (6.3.1).  To take a tape back is not a tool: an operator does it. |
| `audit` | `audit.read` | Which job opened and closed which data set on which tape, and the mounts that the server refused (8); between two instants too. |
| `usage` | `audit.read` | The report of use, added up by job, user, system, library, unit, volume or day (7.9). |
| `changes` | `adminlog.read` | The administration journal (7.6). |
| `cloud` | `read` | The copies in the cloud: whether they are up to date, what is going on and what waits (4.3.3). |

These change something.  They are there only with `--allow-changes`, and the ten are of the
role `operador`:

| Tool | Permission | What it asks for | The VOLSER is written |
|---|---|---|---|
| `scratch_volume` | `volume.scratch` | To return a PRIVATE or UNKNOWN volume of a stand-alone library to scratch (6.4). | yes |
| `replace_volume` | `volume.replace` | To replace a retained volume with a blank one: in a stand-alone library, at once; in one of RMM, an order for when RMM releases it (6.5). | yes |
| `cancel_replacement` | `volume.replace` | To cancel that order, while RMM has not released it. | no |
| `release_volume` | `volume.replace` | To put a retained volume back in service, with what was committed on it (6.5). | if a write was cut |
| `rollback_volume` | `volume.replace` | To go back to its last committed file (6.5). | yes |
| `verify_volume` | `volume.verify` | To check the image of a volume (6.5). | no |
| `copy_volume` | `volume.cloud` | To copy an image to the cloud now, or to bring it back to the disk (4.3.3). | no |
| `evict_volume` | `volume.cloud` | To take from the disk an image that has its current copy in the cloud. | no |
| `cloud_copies` | `volume.cloud` | To stop the copies to the cloud of the whole server, or to let them go on. | no |
| `test_alert` | `alert.test` | To send a test to a destination of the alerts (8.3). | no |

- Of the jobs that wait for a mount, the server only knows of those whose tape it was asked
  for (`units`).  For one that waits in z/OS, ask about the VOLSER of its mount message.
- An answer has 20,000 characters at most; if rows are missing, it says how many there are and
  how to ask for the others.  It never has the key, the restart commands nor where the cloud
  is.  No field of it is a folder of the server, and those that it recognizes in the texts of
  errors are taken out.
- Without users (7.2) there are only reads, and the key would be the token of the API, which
  can do everything: make the users first.
- At most it makes 4 requests to the server at once, one change at a time and 120 tools a
  minute.

#### 7.8.3 How a change is confirmed

When the assistant asks for a change, the program does not send it.  It reads how the volume
is and writes a question by itself, which the client shows to the person:

```
ETAPE tapes.example.com:3495, asked for as ana

Library LIBSA1, volume SA0123: return it to scratch.  It is PRIVATE since 2026-12-29T18:04:11Z.
What it holds is lost to z/OS, and ETAPE cannot undo it.  The volume is SCRATCH at once, and the next job that asks for a scratch tape may write on it.
Its present image goes to quarantine, and is deleted for good after 7 days.
If a data set of the z/OS catalog is on this tape, uncatalog it first.

According to z/OS:
  job and data set, opened to write 2026-12-29T18:04:11Z: "PAYROLL1" "PROD.PAYROLL.BACKUP"
```

- The person checks that it is the volume that was wanted, and answers.  If data are lost, the
  VOLSER has to be written.  What only the person knows is ticked apart: that the job that was
  writing has ended, and that the files that come back are accepted (6.5).  What the assistant
  asks for has no place for those boxes: only the person who answers ticks them.
- What others wrote (jobs, data sets, labels) goes last and between quotes.
- With the yes, the program sends one order only.  When data are lost, it says how the volume
  was when the question was made: if it is not the same any more, nothing is done and it has to
  be looked at again.
- If RMM commands are left to give, they are the first thing of the result.  A person gives
  them in z/OS, in that order and soon; never the assistant.
- The administration journal keeps the change with the user and the key (7.6).

A question is good for 5 minutes and only once.  After a no, that same change is not asked
again for 10 minutes.  To close the question without an answer is not a no: the change is not
made, and it can be asked for again.  A client that does not know how to ask cannot make
changes: they are made in the web.

**If the answer of a change is lost**, because the network is cut or because it takes more
than 3 minutes (30 if a whole image is read), the program says that it does not know whether
it was done, does not repeat it, and shows how things are now.  The server may still be doing
it, and it also ends it if the client cancels once it was sent.  Before asking for it again,
look in the web at how it is.  If it was `cancel_replacement`, `release_volume` or
`rollback_volume`, the RMM commands that may have to be given are only in the administration
journal.  No tool gives them: a user with the role `admin-librerias`, `admin-seguridad` or
`auditor` sees them in the web, in Changes, and the `operador` has to ask one for them soon.

#### 7.8.4 What it protects from and what it does not

- The server sets the limit: what the role of the key's user can do, and no more.
- The question protects from a model that is wrong, or is deceived by a text that it has read,
  and from a click without reading.
- **It does not protect from a client that answers by itself.**  Do not configure it to accept
  what this program asks on its own.
- **It does not protect from an assistant with a console, or that can read the files of that
  PC:** it can read that of the key and call the API by itself, without asking.  That is why
  the key is only its own, ends, and is of a user with the role `consulta`.
- The changes need the key of an `operador` user.  While its file is on that PC, an assistant
  like that of the point before could make them with nobody confirming them.  Make it with the
  person's own user, so that the journal says who it was, in another file and with
  `--allow-changes`; and revoke it, and take the option out, as soon as it is not needed.

**Revoking the key:** in the web, with its user, My API keys, Revoke; or the
`admin-seguridad` user, in Users, Revoke the keys (all those of that user).  It stops
being good at once.  Then delete its file and take the program out of the client.

#### 7.8.5 If something is wrong

If it cannot start, the program says so in one line of its error output, which begins with
`etape_mcp:`, and ends with exit status 2.  To see it, give the same command in a console (if
it starts, it waits: Ctrl-C ends it).  The rest is said by each tool in its answer.

| What it says | What to do |
|---|---|
| `--key-file ... cannot be read` | Give the whole path, of a file that whoever uses the client can read. |
| `can be read by others: chmod 600 it` | On Linux, give that command on the file. |
| `is not a key alone, in one line of plain text` | Leave only the key in the file.  The `>` of Windows PowerShell writes it in UTF-16: make it with Notepad. |
| `WARNING: ... of this computer can read ..., and with it the key` | On Windows, the `icacls` of 7.8.1.  Meanwhile, it works. |
| `--url is scheme://machine[:port] and no more` | Take out what is too much in the address, for example `/ui/`. |
| `http would send the key in clear to ...` | The API by HTTPS (7.4), or an SSH tunnel and `http://127.0.0.1:3495`. |
| `The certificate of ... is not one that this computer trusts` | `--ca` with the authority that signed it, and in `--url` the name that the certificate has.  If the file of `--ca` has changed, start the client again: it is read only at the start. |
| `Nobody answers at ...`, `No connection could be made with ...`, `did not answer in ... seconds` | See whether the server is started (`etape_health.py`, 7.1), its address and port, and the firewall. |
| `is not from the management API of ETAPE` | Another program answers at that address. |
| `The tape server does not take the key of the key file` | The key ended, was revoked or is of another server: make another one and put it in the same file.  The program reads it by itself, without starting the client again.  A change that was being asked for only says that the server answered 401, and is not made: ask for it again. |
| `it needs the permission ..., which the user ... does not have` | Use the key of a user with one of the roles that it says (7.3). |
| `This tape server has no users, only its single token` | Make the users (7.4). |
| `A person has to confirm this change, and this client cannot ask one` | Do it in the web, or with a client that knows how to ask. |
| `Another change waits for the answer of the person, or is being done` | Answer the open question, or wait until it is too old (5 minutes). |
| `Invalid or expired requestState` | The question was too old, or already used: ask for the change again. |
| `was used after the question was made` | A job used the tape meanwhile: look at it before asking again. |
| `It is not known whether the change was done` | 7.8.3: look at how it is before asking again. |
| `This tape server is older than this program` | Use the program of the server's version. |

If the assistant does not see the tools that change something, `--allow-changes` is missing.

### 7.9 What is asked every day: the unit, the tape and the use

**What each unit does** (`GET /api/v1/units`).  Of each one: the tape that is mounted (`use`),
the one before it (`last_use`), the mount that waits and why (`waiting`: `recall`, its image
comes from the cloud; `image`, the server is reading it; `library`, its library is not in
service) and the last one that was refused (`refused`).

- The job, its number and its user come with the mount when z/OS can say them (`job_from`:
  `mount`); if not, with the first opening of a file (`open`).  While they are not known they
  are `null`: it does not mean that there is no job.
- The step, the data set and the file only come with the opening, a second or two after it,
  and are those of the last file that was opened.
- The bytes are those that z/OS has written and read, not compressed.  `moving` says what it
  did last (`read` or `write`) and `moved_at`, when.  All of it is in memory: after a restart
  of the server, the last job of each unit is learnt from the audit journal.

**To find a tape** (`GET /api/v1/volumes?prefix=PR01`): those of every library, from memory,
without reading any folder.  **Its card** (`GET /api/v1/volumes/PR0123`) says, in each library
that has it:

| Part | What it is |
|---|---|
| `state`, `status`, `reason`, `ledger`, `remedies` | How it is and, if it is retained, why and what can be done (6.5). |
| `sizes` | `stored_bytes`, what its image takes, compressed as it is; `used_bytes`, what z/OS wrote; `capacity_bytes`; and `filled_percent`, with what counts in that library (6.6). |
| `files` | Its files: data set, the job that wrote it and dates, by what z/OS said when it opened them, not by the labels.  `known`: `whole`, they are all there; `part`, there are earlier ones that the audit that was looked at does not have; `doubtful`, after its last write the tape went back to an earlier image, or a program that opened it to read and write (`INOUT`) may have written on it: z/OS does not say which file it wrote. |
| `mounts` | The last 10 mounts that ended, with their job and their bytes. |
| `older`, `copies` | The earlier images that are still in quarantine (6.3) and the copies in the cloud (4.3.3). |
| `check` | The last time that the scrub read its image whole, and the result. |

In `files` and `mounts`, `truncated`, `down_to` and `away` say how far the audit was looked at,
as in the report of use.

What is not known now is `null`, and `unknown` says why: `folder` (the folder of the library does
not answer), `library` (it is not in service), `journal` (the audit journal does not answer, or one
of its files cannot be opened), `busy` (there was no time left to look at it, for others were
asking or another folder took it: ask again), `permission` (who asks may not see it) or `off` (the
server does not do it).  A folder that does not answer makes one wait 5 seconds at most, the whole
card 9 at most, and it stops nobody else.

**The tapes of a library** (`GET /api/v1/libraries/{library}/totals`): how many there are in
each state and what they take, the `top` biggest (`biggest`), those that have not been used for
longest (`idle`, without the scratch ones) and what its mounts made it grow on each of the
last 31 days (`growth`; what is deleted outside a mount is not taken away).  The folder is
listed every 5 minutes at most; `age` is the seconds since then.

**The report of use** (`GET /api/v1/usage`) adds up the mounts that ended, by what `by` says:
`job` (if nothing is said), `jobid`, `user`, `system`, `library`, `device`, `volume` or `day`,
one or more with commas.  `since` and `until` are dates or times in UTC of the end of the
mount, both included (a date without a time is that whole day), and `job`, `jobid`, `user`,
`system`, `library`, `device` and `volume` leave only what is theirs:

```
GET /api/v1/usage?by=user,day&since=2026-12-01&until=2026-12-31
GET /api/v1/export/usage?by=job&since=2026-12-01
```

- It comes from the `USE` lines of the audit journal (8).  The mounts from before this version
  do not have them: `from` says when the first one that has it ended, of the days that were
  looked at (`null`: none).  A mount whose job is not known goes in a row with `null`.
- A mount that was cut and went on in another session has two lines and counts as one.  If the
  server ended suddenly in between, it has only the second, and counts as one too.
- The journal is looked at for 5 seconds at most: if they are not enough, `truncated` is
  `true` and `down_to` says how far back it went.  Ask for fewer days.  It is `true` too when it
  gets to an archived month (8.4) that was taken somewhere else or is damaged: `away` says which
  of those asked for are missing.  To ask for fewer days does not bring them then: put them back
  in their folder, or ask only for later days.  Two reports at once; one more gets a 429.  If the
  journal, or one of its months, cannot be read, it is a 503: never a sum without it.
- The CSV has the same rows, 1000 at most.  If they did not all fit, or a month is missing, it is
  a 409 that says so: a file is never given in part.  A name that a spreadsheet would take for a formula has a `'` before
  it.

Who does not have `audit.read` (7.3) sees the units and the cards without the names of jobs,
users and data sets (`jobs`: `false`), and does not see the report.  No name of a job is in the
metrics (8.2).

## 8. Audit trail, logs, metrics and alerts

- **Server log** (standard error): one line per event of each session.
  The mount lines:
  - `ETP2 MNTS device=0802 mount=2 volume=ET9038 mode=W status=0 ...
    job=... jobid=... user=...`: the mount and its result (status 0 good;
    1 in use, or not now; 2 does not exist; 3 read only; 4 RECOVERY REQUIRED;
    5 invalid request, or one that cannot be done).
  - `ETP2 MOUNT device=0802 ... open=OUTPUT job=... step=... dsn=...
    file=1`: the job, the step and the file that asked for the mount.
  - `ETP2 AUDT ...`: each audit record received.

  A connection that the server does not accept (a refused HELO, 4.2.1) has its line the
  first time of each minute; those that are repeated in it with the same address, system
  and reason are counted in another, `ETP2 HELO: 118 more refused in 60 s,
  address=192.0.2.13 system=SYSA cause=...`, and of what is beyond 16 different ones only
  the total (`of 4 others`).  A z/OS with a wrong configuration that tries for ever does
  not fill the disk: two lines a minute.
- **Audit journal** (`audit/etape-audit-YYYYMM.jsonl` of the primary
  library): for each file opened and closed on an ETAPE unit, the job,
  JOBID, user, step, DSN, file number, volume, mode and, at close, the
  blocks or the ABEND.  Append only, each line chained with SHA-256 to the
  previous one.  To check the chain and query it, from
  `python_server`:
  `python per_drive_audit.py verify tapes` ("N records, chain OK") and
  `python per_drive_audit.py show [--job J] [--volume V] tapes`; also the
  Audit screen.  `show` says the archived months that it could not look at, and
  then ends with 1.  If the server does not collect the records in time, the
  journal receives a GAP with the lost ones, never a silent hole.
- **One line per mount** in that same journal (`"event": "USE"`), 5 seconds
  after the tape leaves the unit: the volume, the unit, the job if it was
  known, when it was mounted and when it ended, the seconds, the bytes and
  blocks written and read (not compressed), what the image takes and what it
  grew (`image_bytes`, `grown_bytes`), and how it ended (`how`: `unloaded`, or
  `lost` if the session was cut before).  It is of the server, not of z/OS: if
  the server dies, what was mounted does not have it.  If the journal cannot be
  written, the lines wait in memory (10,000 at most) and are written when it can
  be (on a local disk, after a write that failed, the journal takes nothing more
  until the server is started again); those that still wait when the server
  stops are lost, and the log says how many.  The tapes do not wait for any of
  it.  The report of use comes from it (7.9).
- **To search it** (`GET /api/v1/audit`): all that there is, the archived
  months (8.4) too.  `since` and `until` are instants in UTC (`2026-12-31T10:00:00Z`,
  or `2026-12-31`, which is that whole day), both included, of when the server
  received the record.  `volume`, `job` and `dsn` take a `*` at the end:
  `dsn=PROD.PAYROLL.*`.  `library` is the library that has the volume now and,
  if none has it, that of the unit.  A page takes 2 seconds at most: `next` is
  the `cursor` of the page after it, even when it is empty (`truncated`), and
  `null`, the end.  What arrives meanwhile does not move the pages.  `away` says
  the months asked for that are not here, or cannot be read.  A filter has 100
  characters at most.  Several may search at once; when they are too many (8, and
  8 more waiting), the next one gets a 429: it is asked for again after the
  seconds that `Retry-After` says.
- **To download it** (`GET /api/v1/export/audit`, and the same with the
  administration journal and the volumes): a CSV for a spreadsheet or one JSON
  per line for a program.  In the CSV, the columns that end in `_utc` are UTC
  times, and what the spreadsheet would take for a formula (what begins with
  `=`, `+`, `-` or `@`, at the beginning of the text or after a comma, a
  semicolon, a vertical bar or a tab in it) has a `'` before it: the JSON gives it
  as it is.  If the spreadsheet wants semicolons, `separator=semicolon`.  Two
  downloads at once at most; one more gets a 429.  If it is cut, the file ends
  without its end and the program that asks for it gives an error; the journal
  says with how many rows (7.6).  The header `X-ETAPE-Months-Away` says the
  months that are missing; when one turns out to be damaged while the file is
  being sent, the file is cut, and asked for again it has the others and the
  header says so.
- **To archive the old months**: 8.4.
- **Administration journal**: 7.6.
- **Diagnostic events**: `--diagnostic-events` (4.1), for support.
- **The log in a file**, rotated: `--log-file` (4.1).
- **Metrics** (8.2) and **alerts** (8.3): what to look at every day, and who is told.

### 8.1 What to send to support: the diagnostic bundle

```
python tools/etape_diag.py --config CONFIGURATION.json [--log FILE]
```

leaves `etape-diag-YYYYMMDD-hhmmss.zip` in the current folder (`--output`
for another name; it never overwrites an existing one): a single file to
send to support.  It also works with the server stopped: what it cannot
ask, it says in the zip.

| In the zip | What it is |
|---|---|
| `MANIFEST.txt` | What it holds, what it does not and why, and the notes of this run. |
| `version.txt`, `system.json` | The version, Python, the operating system, the time, the `ETAPE_*` variables (the secret ones as `<redacted>`) and, on Linux, the server's command line. |
| `config.json` | The configuration file with everything that looks like a secret (token, password, key, credential) replaced by `<redacted>`; the path of a key file stays, never its contents.  Of the `url` of a destination of the alerts, only the machine and the port.  Of `fence_command`, only the program. |
| `api/*.json` | `health` and `ready` and, with the token, `status`, `libraries`, `devices`, `retained`, `cloud` (the endpoint and the bucket, never the credentials), `alerts` and `ha`. |
| `api/metrics.txt` | With the token, every metric at that moment (8.2). |
| `disk.json` | The free space of each library's folder, and how many images it has and how much they take (no names). |
| `logs/*.tail.txt` | The last 2,000 lines (`--lines`) of each log (with its rotated ones when needed): the live one, as the server takes it (the `--log-file` of its command line or of its systemd unit, `/var/log/etape` in the installer's layout; else the `file` of `logging`), and each `--log`.  A `file` of `logging` that the command line overrides is not taken (it is not the live log), and said. |
| `journals/*.tail.txt` | The last 500 lines (`--journal-lines`) of the administration journal and of the audit journal. |
| `state/LIBRARY.txt` | The files of each library's `etape-state`: name, size and date, never their contents. |

It never holds tape images (`*.aws`), the user database
(`etape-users.db*`), the API token (`.etape-api-token`, `ETAPE_API_TOKEN`)
nor any other token file, nor TLS keys or certificates.  What looks like a
`Bearer` token, a password or a secret is removed from the lines of the
log and of the journals.  Review the zip before sending it: the log and
the journals name jobs, z/OS users, data sets and volumes.

The API token: `--token-file`, the `ETAPE_API_TOKEN` variable or the
primary library's `.etape-api-token` (with users, a service key in a file,
7.4); it is used only for those reads and is not kept.  It is sent only
over https with the certificate verified (the system's CAs or `--cafile`)
or to the machine's loopback; over https to the loopback with a
self-signed certificate, `--insecure-loopback` (never to another
address).  Over http to another machine it is not sent (those reads are
skipped, and said).  The API: `--url`, `ETAPE_API_URL` or the one of the
command line of a server running as the same user or root (Linux; never
another user's process); else `http://127.0.0.1:3495`.  In Docker:
`docker exec -w /data etape-server python /app/tools/etape_diag.py` and
then `docker cp etape-server:/data/etape-diag-....zip .`.

### 8.2 Metrics

`GET /metrics` (and `/api/v1/metrics`) gives the numbers of the server as a
page of text in the format of Prometheus (0.0.4), for any program that reads
it.  The API has to be on (`--api-port`, 4.1).  The page:

- names no volume, job, data set, unit, address or folder;
- does not touch the tapes nor wait for a folder: it comes in 5 seconds even
  when a part of the server does not answer.  That part is then not in it
  (`etape_scrape_collector_success` 0) or, at worst, the page says only which
  server it is (`etape_metrics_up` 0).  The log says so once, `ETAPE WARNING:
  METRICS OF "disk" NOT COLLECTED ...` or `ETAPE WARNING: THE METRICS WERE NOT
  COLLECTED ...`, and once when it is over (`COLLECTED AGAIN`);
- counts from the start of the server: its counters go back to 0 at a restart.

**Who can read it.**  Whoever has the permission to see (7.3): a session, a
service key or, without users, the token of the API.  All of them open much more
than this page.  For a monitoring program there is a token of its own, which opens
this page and nothing else:

1. Make it beside the configuration, as the account of the server.  On Linux:

   ```
   sudo -u etape sh -c 'umask 077; python3 -c "import secrets; print(secrets.token_urlsafe(32))" > /srv/etape/metrics-token'
   ```

   On Windows, in PowerShell, in the folder of `etape.json` (its files have the
   access of the folder):

   ```
   python -c "import secrets; print(secrets.token_urlsafe(32))" | Set-Content -Encoding ascii metrics-token
   ```

   Any text of 32 to 512 characters without blanks is good.
2. Say it in the configuration, `"metrics": {"token_file": "metrics-token"}` (4.2),
   and restart the server (2.3).  If the file cannot
   be read or is not a token, `ETAPE WARNING: METRICS TOKEN NOT READ (file):
   reason`, and the page goes on with the credentials of the API.
3. Try it on that machine:

   ```
   sudo sh -c 'curl -H "Authorization: Bearer $(cat /srv/etape/metrics-token)" http://127.0.0.1:3495/metrics'
   ```

   On Windows, in PowerShell, in the folder of the file:

   ```
   curl.exe -H "Authorization: Bearer $(Get-Content metrics-token)" http://127.0.0.1:3495/metrics
   ```

To change it, change the file: the server reads it again every minute while somebody
asks, with no restart (7.4.2).  One that is deleted opens the page no more.

**The examples.**  In `deploy/monitoring/` there are three files to copy and
change:

| File | What it is |
|---|---|
| [`prometheus.example.yml`](deploy/monitoring/prometheus.example.yml) | The configuration of Prometheus.  Beside it go `etape-metrics-token`, a copy of the token that only its account can read, and `etape-ca.pem`, the authority that signed the certificate of the API.  To check it: `promtool check config prometheus.example.yml`. |
| [`etape-alerts.yml`](deploy/monitoring/etape-alerts.yml) | Rules: a server that does not answer or is not ready, each alert of the server (8.3), a disk that will be full in a day, slow synchronizes, a request that does not end and, with high availability, a lease that is not renewed.  To check them: `promtool check rules etape-alerts.yml`. |
| [`etape-grafana-dashboard.json`](deploy/monitoring/etape-grafana-dashboard.json) | A dashboard of Grafana: Dashboards, New, Import dashboard, and then choose your Prometheus at the top of it. |

**From another machine.**  The API leaves its own machine only with TLS and users.
Three ways:

- **TLS and users**: `--api-host`, `--api-tls-cert` and `--api-tls-key`, with at
  least one user (7.4).  In the firewall, the port of the API only for the
  administrators and for Prometheus.  Prometheus uses the token of the metrics.
- **A collector on the machine of the server** (Prometheus itself, or an agent
  that sends on what it reads): it reads `http://127.0.0.1:3495/metrics`, and the
  API stays closed to the network.
- **A reverse proxy on that machine**, with its own certificate, that passes only
  `/metrics` to `http://127.0.0.1:3495/metrics`, with the `Authorization` header
  as it came.

**Docker.**  The API of the container is on the loopback of the container, and a
collector outside does not reach it: open it with TLS and users (`INSTALL.en.md`,
5.2, step 4), or run the collector in the network of the container
(`--network container:etape-server`).  The file of the token goes in the volume, as
`cloud.json` does in that chapter.

**High availability.**  Only the node that serves has a server, and so a page: read
both nodes, and one of them does not answer.  The rule for a dead server is then
about both together (it is in the comments of `etape-alerts.yml`).  Give each node
its name with `--instance-name` (4.1), in its `per_drive_node.py run` command.

**The metrics.**  `counter`: only goes up, and what is of use is its rate.  `gauge`:
the value now.  `histogram`: `_bucket`, `_sum` and `_count`, in seconds.

| Metric | Type | Labels | What it is |
|---|---|---|---|
| `etape_build_info` | gauge | `version`, `protocol`, `python` | What runs; always 1. |
| `etape_server_info` | gauge | `instance_name`, `store_id` | Which server it is: `--instance-name` and the identity of its store; always 1. |
| `etape_server_start_time_seconds` | gauge | - | When it started (Unix time, as all that end in `timestamp_seconds`). |
| `etape_metrics_up` | gauge | - | 0: this page says only which server it is of. |
| `etape_metrics_last_success_timestamp_seconds` | gauge | - | When the metrics were last collected.  Not there before the first time. |
| `etape_ready` | gauge | - | Whether it can serve tapes, as `GET /api/v1/ready`. |
| `etape_not_ready` | gauge | `reason` | Why not: 1 for each reason that is so now. |
| `etape_server_draining` | gauge | `action` | 1 while a planned restart (`restart`) or stop (`stop`) waits for no volume to be mounted (2.4). |
| `etape_process_cpu_seconds_total` | counter | - | Processor time of the server. |
| `etape_process_threads` | gauge | - | Its threads. |
| `etape_api_errors_total` | counter | - | Answers of the API with status 500. |
| `etape_scrape_collector_success` | gauge | `collector` | 0: that part of the page was not collected. |
| `etape_scrape_collector_duration_seconds` | gauge | `collector` | How long it took. |
| `etape_requests_total` | counter | `system`, `library`, `command` | Requests of z/OS that ended. |
| `etape_request_failures_total` | counter | `system`, `library`, `status` | Those that did not end well, by status. |
| `etape_request_seconds` | histogram | `system`, `library`, `command` | Time in the server, without the network, of a synchronize (`FSYN`), an unload (`UMNT`) or a mount (`MNTS`). |
| `etape_write_seconds_total` | counter | `system`, `library` | Time of the write requests in the server. |
| `etape_read_seconds_total` | counter | `system`, `library` | Time of the read requests in the server. |
| `etape_mount_requests_total` | counter | `system`, `library`, `status` | Mount requests by the status of their answer.  While a tape comes from the cloud z/OS asks again (7), so they are more than the mounts. |
| `etape_mounts_ended_total` | counter | `system`, `library`, `how` | Mounts that ended: `unloaded` by z/OS, or with their session (`session_lost`). |
| `etape_mounts_active` | gauge | `system`, `library` | Volumes mounted now. |
| `etape_sessions` | gauge | `system`, `library` | Sessions now: one for each unit and, with `library=""`, the control session. |
| `etape_sessions_opened_total` | counter | `system`, `library` | Sessions that began. |
| `etape_sessions_ended_total` | counter | `system`, `library`, `reason` | Sessions that ended, by why. |
| `etape_received_bytes_total` | counter | `system`, `library` | Bytes received from z/OS, as they travel (compressed, if they are). |
| `etape_sent_bytes_total` | counter | `system`, `library` | Bytes sent to z/OS, as they travel. |
| `etape_written_bytes_total` | counter | `system`, `library` | Bytes of the tape written, not compressed. |
| `etape_read_bytes_total` | counter | `system`, `library` | Bytes of the tape read, not compressed, with those read ahead. |
| `etape_written_blocks_total` | counter | `system`, `library` | Blocks and tape marks written. |
| `etape_read_blocks_total` | counter | `system`, `library` | Blocks and tape marks read, with those read ahead. |
| `etape_mount_verify_seconds` | histogram | `system`, `library` | Time to read a whole image to verify it, of the mounts that had to. |
| `etape_mount_verify_total` | counter | `system`, `library`, `source` | Mounts whose image was read whole (`read`) or whose kept fingerprint was good (`kept`). |
| `etape_mount_verify_bytes_total` | counter | `system`, `library` | Bytes read for that. |
| `etape_meter_errors_total` | counter | - | Counts that failed and were lost.  It should be 0. |
| `etape_requests_running` | gauge | `library` | Requests that run now, with the ends of sessions. |
| `etape_oldest_request_seconds` | gauge | `library` | For how long the oldest has run; if it only goes up, look at the folder. |
| `etape_listener_accepting` | gauge | - | Whether the port of the units takes connections. |
| `etape_listener_connections` | gauge | - | Its connections now. |
| `etape_listener_fenced_units` | gauge | - | Units out of use until the server is started again. |
| `etape_listener_accept_errors_total` | counter | - | Connections that could not be accepted. |
| `etape_sessions_limit` | gauge | - | Sessions that it takes at most. |
| `etape_system_control_connected` | gauge | `system` | Whether that z/OS has its control session. |
| `etape_system_last_hello_timestamp_seconds` | gauge | `system` | When a session of it last began.  Only with `systems` (4.2.1), and from the first one. |
| `etape_system_sessions` | gauge | `system`, `transport` | Sessions of that z/OS now, with the control one: over TLS (`tls`) and in clear text (`clear`).  This one and the next four, only with the `--etp2-tls-*` options (4.5.2). |
| `etape_etp2_tls_handshakes_total` | counter | - | TLS handshakes that ended well. |
| `etape_etp2_tls_handshake_failures_total` | counter | `reason` | Those that did not: `client_expired`, `client_not_yet`, `client_ca`, `client_invalid` (the certificate of z/OS), `server_refused` (z/OS does not take the server's), `nothing_common`, `closed`, `timeout` or `other`. |
| `etape_etp2_tls_refusals_total` | counter | `system`, `reason` | Sessions refused for their TLS: `tls_required`, `tls_not_enabled`, `certificate_required` or `certificate_mismatch`. |
| `etape_etp2_tls_certificate_expiry_timestamp_seconds` | gauge | `certificate`, `system` | When the certificate of the server (`server`), the first of the client CAs (`client_ca`) and the last one that each z/OS showed (`system`) expire. |
| `etape_library_info` | gauge | `library`, `library_id`, `drive_type`, `standalone`, `storage` | What it is; always 1. |
| `etape_library_open` | gauge | `library` | Whether it is in service: 0 while its folder is missing.  The metrics that come from it are not there either then. |
| `etape_library_units` | gauge | `library` | Its units, of all its systems. |
| `etape_library_volumes` | gauge | `library`, `medium` | Its volumes. |
| `etape_library_scratch_volumes` | gauge | `library`, `medium` | Those that are scratch; in a stand-alone library, those that a mount can take now. |
| `etape_library_scratch_threshold_volumes` | gauge | `library`, `medium` | The threshold of the warning (6.4).  Only in a stand-alone library. |
| `etape_library_retained_volumes` | gauge | `library` | Retained volumes (6.5). |
| `etape_library_retained_oldest_timestamp_seconds` | gauge | `library` | Since when the oldest is.  Not there without any. |
| `etape_library_disk_size_bytes` | gauge | `library` | Size of the file system of its folder. |
| `etape_library_disk_free_bytes` | gauge | `library` | Its free space.  Neither is there while the folder does not answer. |
| `etape_library_disk_state` | gauge | `library`, `state` | The state of 4.3.1: 1 for the one it has now. |
| `etape_library_disk_check_timestamp_seconds` | gauge | `library` | When the folder last said its space. |
| `etape_library_quarantine_size_bytes` | gauge | `library` | What its quarantine takes of the disk (6.3.1).  It is measured every 10 minutes. |
| `etape_library_quarantine_folders` | gauge | `library` | How many folders are in it. |
| `etape_library_quarantine_check_timestamp_seconds` | gauge | `library` | When it was last measured.  None of the three is there before the first time. |
| `etape_library_quarantine_not_purged_folders` | gauge | `library` | Folders that the last purge could not delete.  Not there until this server has done one. |
| `etape_library_scratch_refused` | gauge | `library` | Whether it takes no new scratch mounts because its disk is too full (`refuse_scratch_percent`, 4.3.1). |
| `etape_library_folder_silent_seconds` | gauge | `library` | For how long it has not answered; 0 while it does.  It is asked every `interval_seconds` of `disk_space` (4.2). |
| `etape_audit_journal_up` | gauge | - | Whether the audit journal takes records. |
| `etape_library_rmm_volumes` | gauge | `library`, `state` | Volumes with an order to DFSMSrmm (6.5): sent and not confirmed (`unverified`), to be sent (`wanted`) or refused (`failed`).  Only with `rmm_agent`. |
| `etape_library_cloud_state` | gauge | `library`, `state` | The state of its copies (4.3.3).  This and the next two, only with `cloud`. |
| `etape_cloud_paused` | gauge | - | Whether an operator paused the copies. |
| `etape_cloud_queued_volumes` | gauge | `kind` | Volumes that wait for their copy (`copy`) or to come back (`recall`). |
| `etape_image_scrub_volumes_total` | counter | `result` | Images that the periodic check read (`ok`, `mismatch`) or left for later (`skipped`).  This and the next six, only with `image_scrub`. |
| `etape_image_scrub_interval_seconds` | gauge | - | After how long an image is checked again (`days`). |
| `etape_library_image_mismatch_volumes` | gauge | `library` | Volumes whose image is not what was written (6.5). |
| `etape_library_image_scrub_unchecked_volumes` | gauge | `library` | Volumes that the check has not read yet. |
| `etape_library_image_scrub_oldest_timestamp_seconds` | gauge | `library` | When it read the image that has waited longest since. |
| `etape_library_image_scrub_reading` | gauge | `library` | Whether it reads an image of the library now. |
| `etape_library_image_scrub_late` | gauge | `library` | Whether that oldest check is older than twice `days` (6.5). |
| `etape_ha_info` | gauge | `node` | Which node it is; always 1.  This and the next six, only with `ha`. |
| `etape_ha_epoch` | gauge | - | The epoch that it took. |
| `etape_ha_state` | gauge | `state` | The state of its epoch. |
| `etape_ha_permit_remaining_seconds` | gauge | - | For how long it may still write if its lease is not renewed. |
| `etape_ha_standbys` | gauge | - | Nodes that would take over. |
| `etape_ha_lease_renewals_late_total` | counter | - | Renewals of the lease that took too long. |
| `etape_ha_lease_renewal_failures_total` | counter | - | Renewals that failed. |
| `etape_certificate_end_timestamp_seconds` | gauge | `use` | When each certificate that the server uses ends, in Unix seconds. |
| `etape_system_clock_difference_seconds` | gauge | `system` | How far the UTC time of a z/OS is ahead of the server's (negative: behind), the last time that it said it.  A few seconds behind may be what the message took to arrive. |
| `etape_alert_active` | gauge | `alert`, `severity`, `library`, `system` | One for each active alert (8.3); always 1. |
| `etape_alerts_sent_total` | counter | `destination` | Messages that the destination took. |
| `etape_alerts_failed_total` | counter | `destination` | Attempts that failed. |
| `etape_alerts_dropped_total` | counter | `destination` | Messages that it never got. |
| `etape_alert_destination_up` | gauge | `destination` | Whether it took the last ones. |

What the labels say:

- `system`: the z/OS, by its name in `systems` (4.2.1); empty without them.
- `library`: its name; empty, what is of none (the control sessions).
- `status`: `0` good, `1` in use, `2` does not exist, `3` read only, `4` recovery
  required, `5` invalid request, `6` not supported, `7` the tape is on its way from
  the cloud, is being checked or is of a library that is not in service, and z/OS
  asks again (no job fails for it), `none` with no answer.
- `command`: `HELO` begins a session, `MNTS` mounts, `UMNT` unloads, `WBAS` writes,
  `RABS` reads, `FSYN` synchronizes; `AFSP`, `ABSP` and `ALOC` move; `SCRA` and
  `SCRV`, the return to scratch; `RMMQ` and `RMMR`, the orders to DFSMSrmm; `AUDT`,
  the audit trail; `other`.
- `reason` of a session: `closed` by z/OS, the good way; `lost`, its connection
  failed; `superseded` by a newer one of its unit; `timeout`; `protocol`; `refused`,
  with an answer that ends it; `given_up`, z/OS did not wait for the answer; `error`;
  `stop` of the server; `other`.
- `reason` of not ready: `listener_not_started`, `listener_not_accepting`,
  `libraries_not_open`, `ha_no_permit`, `ha_epoch_not_held`, `ha_mounts_held` and
  `server_ending` (it ends for a planned restart or stop, 2.4).
- `medium`: `MEDIA1` to `MEDIA4` (1.2).
- `use`: `api`; `etp2` and `etp2-ca`, that of the ETP2 port and the authorities of the
  z/OS systems (4.5.2); `node` and `node-ca`, that of the door of the node and its authority
  (4.4); and the `ca_file` of others: `cloud-ca` (4.3.3) and `alerts-ca/` with the name
  of a destination (8.3).

### 8.3 Alerts

The server looks every 5 seconds at what needs somebody.  Each thing it finds is
an **alert**: it begins, it may change (another volume in it) and it ends by itself
when its cause is over.  Nobody has to close it.  The alerts are always on, with
nothing in the configuration: in the web (Alerts), in `GET /api/v1/alerts`, in the
metrics (`etape_alert_active`), in the log (`ETAPE ERROR|WARNING: ALERT ...` and
`ETAPE: ALERT ... HAS ENDED ...`) and as JSON events on the standard output
(`alert_raised`, `alert_changed` and `alert_ended`).  With destinations in the
configuration, the server also sends them.

**A dead server tells nobody.**  Somebody has to look from outside: the rule `up ==
0` of Prometheus (8.2), `GET /api/v1/ready` (7.1), or whoever receives the alerts, that
misses the heartbeat (`heartbeat_minutes`, below).  When the server is back,
`server.unclean_stop` says that it ended without its orderly stop.

| Alert | Severity | It begins | It ends | What to do |
|---|---|---|---|---|
| `scratch.refused` | `critical` | A library takes no new scratch mounts: its disk passed `refuse_scratch_percent` (4.3.1). | It is one point under that percent. | Make room (4.3.1, 6.3).  What is mounted and the tapes that a job asks for by name go on; the one that asks for a scratch tape of that library ends in error. |
| `folder.silent` | `critical` | The folder of a library has not answered, or cannot be read, for 60 s.  It is looked at every `interval_seconds` of `disk_space` (60 by default): that time is added. | 30 s after it answers. | Look at the disk, the NAS and its network (4.3.2).  Meanwhile the jobs of that library wait or fail; the others go on. |
| `disk.space` | `warning` or `critical` | The disk passes a threshold of `disk_space`. | It is one point under it. | Free or add space before it is full (4.3.1, 6.3). |
| `scratch.supply` | `warning` (few) or `critical` (none) | A stand-alone library is under its threshold. | It is over it again. | Return volumes to scratch or add some (6.4).  In an SMS library the warning is OAM's. |
| `volume.retained` | `warning` | A volume has been retained for 60 s. | None is. | The web, Retained (6.5): release it, take it back or replace it. |
| `zos.unreachable` | `critical` | The connection of a z/OS was lost and for 120 s it has had no session. | It has one. | Look at the network and at ETAPESRV: `F ETAPESRV,STATUS` (5).  An orderly DEACTIVATE is no alert.  A z/OS that has not connected since the server started is not judged: after a restart, look at it in the web (Overview, Servers) or in `etape_system_control_connected`. |
| `zos.control_lost` | `warning` | A z/OS has had units connected and no control session for 120 s. | It has it. | It goes on reading and writing, but with no returns to scratch, orders to DFSMSrmm nor audit trail.  Look at the log of ETAPESRV; if it does not come back, a planned DEACTIVATE and ACTIVATE (2.3). |
| `zos.tls` | `warning` | For 60 s: a z/OS with `tls` has sessions in clear text (only possible in `optional`), or there were 5 refusals for its TLS in 5 minutes.  With no system: they come from an address that is of none (a failed handshake says no name: with a single system with `tls` and without `addresses`, it is put down to it), or the `--etp2-tls-*` files changed and are not valid. | 60 s after that ends. | 4.5.2: the table of what the operator sees.  The files: the reason is in the text; put it right before the old certificate ends.  If the clear-text sessions are those that were open when the policy was turned on, a DEACTIVATE and an ACTIVATE. |
| `audit.stopped` | `critical` | The audit journal cannot be written, for 60 s. | It is written again. | Look at the disk and the folder of the primary library.  Records may be lost meanwhile: the journal then has a GAP that says how many. |
| `audit.gap` | `warning` | Audit records of a z/OS were lost (a GAP, 8). | 1 hour after the last one. | Nothing to mend: the journal has each one, and the alert their sum.  If it comes again, look at the load and at the connection of that system. |
| `image.mismatch` | `critical` | The periodic check (`image_scrub`) finds an image that is not what was written. | 60 s after an image that is good is read (the check or "Check the image"). | Do not write on it: another copy of the data and "Check the image" (6.5).  Look at the disk. |
| `image.late` | `warning` | The periodic check has been late for an hour: the oldest check of a library is more than twice `days` old (never in the first round). | It keeps up again. | Raise `mb_per_second` or `days` (6.5); if the log says that an image, a journal or the folder is not read, look at the disk and its permissions. |
| `mount.loop` | `warning` | The loop of mounts of a volume was refused (6.1). | 1 hour after the last one. | Look at the job: it asks for the volume with labels that it does not have. |
| `unit.fenced` | `warning` | A unit has been out of use for 30 s. | The server is started again. | The other units go on.  With no tape jobs, a planned restart of the server (2.3), and the log to support (8.1). |
| `listener.stopped` | `critical` | The port of the units takes no connections, for 30 s. | It has taken them for 30 s. | Look at the log: open files (4.1) or the network of the machine.  If it goes on, restart the server (2.3). |
| `cloud.failing` | `warning` | The copies of a library have failed or been late for 15 min (never while they are paused). | They have been well for 5 min. | `python tools/etape_cloud.py probe`: the store, the network and its credentials (4.3.3).  The tapes stay on the disk. |
| `cloud.missing` | `critical` | A tape that is only in the cloud is not there, or is in another place. | It is found again. | Do not delete anything: look at the bucket, its deletions and its life-cycle rules (4.3.3). |
| `library.partial` | `warning` | As a library was opened, at the start or when its folder was back, a part of it could not be read (`problems` says which). | At the next start. | The log says which file and why.  Mend it and restart the server. |
| `library.missing` | `critical` | A library of the configuration has not been in service for 60 s.  `reason` says why: its folder does not answer (`unreached`), is not mounted (`not_mounted`) or is empty (`empty`), another server has it (`held`) or it could not be opened (`failed`). | It is in service. | Look at the disk, the NAS and its network (4.3.2), and at the log, which has the detail.  It comes in by itself when its folder is back, with no restart (with `held` and `not_mounted`, one may be needed: 4.3.2).  Meanwhile the mounts of its tapes wait and the other libraries go on; `folder.silent` and `scratch.supply` are not given for it. |
| `api.errors` | `warning` | 5 requests of the API ended with an internal error in 5 min. | 15 min without that. | The tapes do not depend on it.  Send the log to support (8.1). |
| `login.failures` | `warning` | 10 logins to the API with a wrong password in 10 min, whoever they are of and wherever from; or 20 in 6 h, with one in the last half hour: who tries slowly, at the pace that the locks allow. | 15 min without that. | Who and from where, the administration journal says (7.6), never the alert.  If it is not somebody making mistakes, close that address in the firewall (4.5.1). |
| `users.missing` | `critical` | The server had users and its file has none any more, or the file cannot be read: nobody comes in. | It has them again. | The tapes go on.  Put the file back or make the first one again (7.2.2). |
| `server.unclean_stop` | `warning` | The server started, and the one before had not ended well. | 1 hour. | Look at why: power, memory, somebody who killed it.  Then at the retained volumes (6.5, 9.3). |
| `server.draining` | `warning` | A planned restart or stop has waited 60 s for no volume to be mounted. | It is done, it is cancelled or its deadline is over. | Nothing, if it was expected: `python tools/etape_drain.py status` says which jobs it waits for, and `cancel` cancels it (2.4). |
| `server.drain_expired` | `warning` | The deadline of one of them was over and it was not done.  The server goes on as it was. | 1 hour. | Ask for it again when the jobs that it waited for end, or with a longer deadline (2.4). |
| `alerts.undelivered` | `warning` | A destination has not taken the alerts for 15 min. | It takes them. | The web, Alerts, says the last error.  Mend it: what waits is sent then. |
| `certificate.ending` | `warning` or `critical` | A certificate that the server uses has 30 days or less (`critical`: 7 or less, or it has ended).  `uses` says which (8.2). | One with more time is in service, some 30 s after it is copied. | Renew it in the same files, with no restart: that of the API, 7.1; those of a node, 4.4; a `ca_file`, that of its store or its collector.  If your installation uses short-lived ones and renews them with less than 30 days left, take this alert out with `mute`. |
| `certificate.refused` | `warning` | For 2 min the files of a certificate have had one that cannot be used.  `reason` says why: it cannot be read (`unread`), it is not a certificate or a key (`not_pem`), the key is not its own (`mismatch`), it has a password (`encrypted`), it has ended (`ended`), it is not good yet (`not_yet`) or it is not of the authority of the nodes (`untrusted`). | The files are good. | The one before is still in service: nothing has stopped.  Copy the good one before that one ends, or before the server is restarted, which would not start the API with this one.  If it was restarted so, the text says `THE MANAGEMENT API IS NOT STARTED`: the tapes are served and the web is not.  Copy the good one and restart the server, which the `reason` `restart` asks for once the files are good. |
| `rmm.refused` | `warning` | DFSMSrmm has refused the orders of a volume for 30 min, twice at least.  The time in which the STC does not ask, as with z/OS down, does not count.  `rc` and `reason` are those of the oldest. | It does them, or the volume no longer needs them (half an hour after `rmm_pending_every` or a pass of `scratch_reclaim`, whichever is longer: 1 hour as they come). | The web, Retained (6.5), has the order; the RC and the reason, the manual of DFSMSrmm codes.  It is often a permission of the STC or the state of the volume in DFSMSrmm.  The server tries again by itself every few minutes. |
| `ha.no_standby` | `warning` | With `ha`, no other node would have taken over for 10 min (stopped, without the store or in maintenance). | One waits. | Look at the other node and at its `GET /api/v1/ha` (4.4). |
| `zos.clock` | `warning` | The UTC time of a z/OS and that of the server have been over 2 min apart for 60 s (`seconds`: positive, z/OS is ahead). | The next time that z/OS says its time and it is good: as it opens a session or a tape file. | Set the clock that is wrong, most often the server's (6.3).  A z/OS that is behind is only seen as it connects.  If the TOD clock of that installation has the local time, take this alert out with `mute`. |

The state of the alerts is in `.etape-alerts.json`, in the `etape-state` of the
primary library: after a restart nobody is told again what was told already, and an
alert that ended meanwhile is told as ended.  If that file cannot be read or
written, `ETAPE WARNING: ALERTS: ...`, and an alert may be told twice.

**Where they are sent.**  `alerts`, in the configuration (4.2), with up to four
destinations:

```json
"alerts": {
  "destinations": [
    {"name": "operations", "type": "webhook",
     "url": "https://alerts.example.com/etape", "secrets_file": "alerts-operations.json"},
    {"name": "chat", "type": "webhook", "format": "text",
     "secrets_file": "alerts-chat.json", "min_severity": "critical"},
    {"name": "logs", "type": "syslog", "host": "192.0.2.30", "transport": "tls",
     "ca_file": "logs-ca.pem"}],
  "repeat_hours": 24,
  "heartbeat_minutes": 5,
  "mute": []
}
```

| Key | Values | Default | What it is |
|---|---|---|---|
| `destinations` | 0 to 4 | none | Where they go. |
| `repeat_hours` | 0-168 | 24 | An alert that is still active is sent again after so many hours; 0, never. |
| `heartbeat_minutes` | 0 or 1-1440 | 0 | Every how many minutes each destination is told that the server is alive; 0, never. |
| `mute` | names of the table above | none | Alerts that this server does not have: neither sent nor in the web nor in the metrics. |

Of each destination:

| Key | Values | Default | What it is |
|---|---|---|---|
| `name` | 1-32 of a-z 0-9 . _ - | required | What the web and the log call it. |
| `type` | `webhook` or `syslog` | required | |
| `min_severity` | `warning` or `critical` | `warning` | With `critical`, only those. |
| `ca_file` | PEM file | the system's | The authorities of its certificate; with it, only those.  In a syslog, only with `transport` `tls`: with `udp` or `tcp` it is an error of the configuration, and the server does not start. |
| `url` (webhook) | `https://...` | that of `secrets_file` | Where the message is posted. |
| `format` (webhook) | `etape` or `text` | `etape` | All the fields, or one line for a chat. |
| `secrets_file` (webhook) | JSON file | none | The secrets, below. |
| `allow_http` (webhook) | bool | false | Allows `http` to another machine.  Not together with a `bearer_token` nor a user in the `url`: then nothing is sent, and the web says why.  An `hmac_key` can be used. |
| `host` (syslog) | name or address | required | The collector. |
| `transport` (syslog) | `udp`, `tcp` or `tls` | required | Only `tls` says that it arrived. |
| `port` (syslog) | 1-65535 | 514 with `udp`, 6514 with `tls`; required with `tcp` | |
| `facility` (syslog) | `user`, `daemon`, `local0` to `local7` | `local0` | |

They are changed only in the file, and with a restart (2.3); the API refuses a body
that names them (400).  A destination that does not answer, or whose `secrets_file`
or `ca_file` is missing or wrong, never stops the server nor its tapes.  A mistake in
the form of `alerts` is an error of the configuration, and the server does not start
(4.1).

**The secrets** of a webhook are never in the configuration, but in its
`secrets_file`, which only the account of the server should be able to read:

```json
{"url": "https://chat.example.com/hooks/T0/B0/secret",
 "bearer_token": "...", "hmac_key": "at least 32 characters"}
```

All three are optional.  The address of a chat is a secret: whoever has it can write
there.  Put it here and not in the configuration, which the diagnostic bundle (8.1)
copies.  It is read at each message: to change a secret, change the file, with no
restart.  If others can read it, the log says so.

**What a webhook receives.**  A `POST` with `Content-Type: application/json`.  With
`format` `etape`:

```json
{"schema": 1, "event_id": "0123456789abcdef0123456789abcdef", "status": "firing",
 "alert": "volume.retained", "key": "volume.retained/LIB3490", "severity": "warning",
 "library": "LIB3490", "system": null,
 "summary": "LIBRARY LIB3490: 2 VOLUMES RETAINED: E00001 E00002",
 "details": {"count": 2, "volumes": ["E00001", "E00002"]},
 "raised": "2026-12-30T18:03:11Z", "resolved": null, "sent": "2026-12-30T18:23:12Z",
 "repeat": false, "dropped": 0,
 "server": {"name": "tape-server-1", "version": "x.y.z", "store_id": "00112233445566778899AABBCCDDEEFF"}}
```

- `status`: `firing`, `resolved` (it ended; `resolved` has the time), `test` or `alive`
  (the heartbeat).  In the last two, `alert`, `key` and `severity` are `null`.
- `key`: what tells an alert from another: its name and its library, system or
  destination.  The `firing` and the `resolved` of an alert have the same one.
- `event_id`: the same in every attempt of a message.  Whoever receives it twice can
  drop the second.
- `repeat`: it was told before and goes on.  `dropped`: how many messages before this
  one were lost, because the destination was away too long.
- `summary` is in English and may change from one version to another: a program should
  look at the other fields.  `details` has at most 20 volumes; `count` has them all.

With `format` `text`, what most chats take: `{"text": "[WARNING] LIBRARY LIB3490: 2
VOLUMES RETAINED: E00001 E00002 (tape-server-1)"}`, and at the end `[RESOLVED] ...`.

| Header | What it has |
|---|---|
| `Authorization` | `Bearer` and the `bearer_token`, or the user and password of the `url`. |
| `X-ETAPE-Event` | The `event_id`. |
| `X-ETAPE-Timestamp` | With `hmac_key`: the time of the attempt, in Unix seconds. |
| `X-ETAPE-Signature` | With `hmac_key`: `v1=` and the HMAC-SHA256, in hexadecimal, of the timestamp, a point and the body. |

To check the signature, with the body as it arrived, before reading its JSON:

```python
import hashlib, hmac, time

def is_ours(key, headers, body):
    when = headers['X-ETAPE-Timestamp']
    mine = hmac.new(key.encode(), when.encode() + b'.' + body, hashlib.sha256).hexdigest()
    return (hmac.compare_digest('v1=' + mine, headers['X-ETAPE-Signature'])
            and abs(time.time() - int(when)) < 300)
```

Any 2xx is a delivery.  A redirection is not followed.  The certificate is always
checked (TLS 1.2 or higher).  There is no outgoing proxy.

**What a syslog receives.**  A message of RFC 5424, in ASCII, of 480 octets at most by
UDP and 2048 by TCP (with the count of octets, RFC 6587) or TLS (RFC 5425).  Its
severity is 2 for a critical one, 4 for a warning, 5 for one that ended or a test and 6
for a heartbeat:

```
<132>1 2026-12-30T18:23:12Z tape-server-1 etape 32512 volume.retained - LIBRARY LIB3490: 2 VOLUMES RETAINED: E00001 E00002 status=firing severity=warning key=volume.retained/LIB3490 library=LIB3490 raised=2026-12-30T18:03:11Z event_id=0123456789abcdef0123456789abcdef count=2 volumes=E00001,E00002 version=x.y.z store_id=00112233445566778899AABBCCDDEEFF
```

**When a destination does not take it.**  The server tries again after 1, 2, 4...
seconds, up to every 5 minutes, or when the receiver asks (`Retry-After`), for as long
as the alert is active, also after a restart.  An answer 4xx (but for 408, 425 and
429), a redirection or a certificate that is not good waits 5 minutes at once: a
person has to mend it.  In the log, once, `ETAPE WARNING: ALERTS: name DOES NOT TAKE
THEM: error` and, when it is back, `TAKES THEM AGAIN`.  A destination never delays
another, nor the tapes.  Of the alerts that ended while it was away it keeps 256;
beyond that the oldest are dropped, and `dropped` says so.

**A test.**  In the web, Alerts, "Send a test", or `POST /api/v1/alerts/test
{"destination": "chat"}` (permission `alert.test`, 7.3): one every 10 seconds.  What came
of it is in "Last deliveries".  By UDP and TCP nobody says that it arrived: look at the
collector.

**The heartbeat.**  With `heartbeat_minutes`, each destination receives as the server
starts, and then every so many minutes, a message with `status` `alive`: `THE SERVER name
IS ALIVE, WITH 0 ACTIVE ALERTS` (`details`: `active`, `critical` and `heartbeat_minutes`).
What tells something is its lack: in the collector, a rule that fires when none arrives in
two or three times that time, by `server.name` if there are several servers.  It goes to
every destination, also to those with `min_severity` `critical`; a chat would show each
one, so for a chat a long time is better.  One that did not arrive is not kept: another one
goes within 5 minutes, and after 15 min with none taken there is `alerts.undelivered`.  They
are not in "Last deliveries".  Neither a server that is stopping nor one whose watcher does
not look sends any more.  With high availability the node that serves sends them.

**High availability.**  The node that takes over reads the same state and goes on with
the same alerts.  The configuration is one, so the `secrets_file` and the `ca_file` have
to be where both nodes find them.  A planned handover is no alert.

**Going back** to a version that has no metrics nor alerts (0.1.7 or earlier): take
`metrics` and `alerts` out of the configuration first.  That server does not know them and
does not start (`ETAPE: CONFIGURATION ERROR`).  It ignores `.etape-alerts.json`. To 0.1.8,
which has alerts but not these: take out `heartbeat_minutes`, and from `mute` the names
`certificate.ending`, `certificate.refused`, `rmm.refused`, `ha.no_standby`, `zos.clock`,
`zos.tls`, `scratch.refused`, `image.late`, `login.failures`, `users.missing`,
`server.draining` and `server.drain_expired`. 0.1.8 and the ones before it do not know
these either, and they have to be taken out first: the keys `security`, `journal_reads`,
`refuse_scratch_percent` of `disk_space` (4.2), `tls` and `tls_names` of a system (4.5.2,
"Going back"), and the options `--etp2-tls-cert`, `--etp2-tls-key` and
`--etp2-tls-client-ca` (4.1).  0.1.7 and earlier do not know the option `--instance-name`
either.  The users, their passwords and their keys are good in it as they are, with
nothing to change; of what is new, it does not ask to change a password that somebody else
set, and if the users file is missing it goes back to the single key.  After the next
upgrade, a password that was changed in it counts as changed.

### 8.4 Archiving the old months of the journals

The audit trail and the administration journal grow for ever: how long they are
kept, and where, is for each site to decide.  The server archives and deletes
nothing by itself.  With the server running, on its machine:

```
python tools/etape_journals.py --config FILE list
python tools/etape_journals.py --config FILE archive --older-than 12 --dry-run
python tools/etape_journals.py --config FILE archive --older-than 12
python tools/etape_journals.py --config FILE archive --older-than 12 --remove-originals
python tools/etape_journals.py --config FILE verify
```

- `archive --older-than N` takes the months before the last N whole ones
  (`--journal audit` or `changes`, only one of the two journals).  It compresses
  each file beside it (`.gz`, about a seventh of it) and leaves its seal
  (`.seal`): how many records it had, the number and the time of the first and of
  the last, the digest of the last and that of the one before the first, and that
  of the file.  It never takes the present month nor the last file of a journal.
- The original file **stays**.  It is removed only with `--remove-originals`, and
  only after the whole `.gz` was read again and compared with it.  On Windows it
  cannot be removed while somebody reads it: the order says so, goes on with the
  others and ends with 1; it is given again.
- The order ends with 0 when it did all that it was asked for, and with 1 when it
  did not.  A month that is not right is not archived: it says so (`REFUSED`),
  touches nothing of it and goes on with the others:

  | It says | What to do |
  |---|---|
  | `its chain is broken at line ...`, `its line ... is damaged` | The file lacks a record, or has a damaged one.  Put it back from a backup (4.3), or leave it as it is: `verify` will say the same. |
  | `its chain is broken: it begins with record ...` | It does not follow the last record that there is of the month before: that month lost its end, or not even its seal is here.  Put that one back, not this one. |
  | `it is not what it was when it was archived` | The file changed after it was archived (a disk, a copy put back wrong).  If `verify` gives only the file as broken, the good one is the archive: take the file to another folder, and the `.gz` is read. |
  | `... cannot be opened` | The user that gives the order may not read the `.gz` or the seal, or another program has it open. |
- The searches, the downloads and `per_drive_audit.py verify` read an archived
  month as before.
- The `.gz` can be taken somewhere else.  **The seal always stays**: with it, the
  chain is still checked from one month to the next ("N records, chain OK; M of
  them by the seals of months that are not here: ..."), and the searches say
  that the month is not here (`away`).  To put the `.gz` back in its folder is
  enough to read it again.
- `verify` reads again each month that has a seal and compares it with it, the
  file too if it is still here, and follows the chain of the whole audit trail.
  It ends with 1 when something is not what it was (`BROKEN`).
- An order that was cut (a power cut, a full disk) is given again: what was done
  holds, and what was half done is made again.
- Each order leaves two lines in the administration journal, with the operating
  system's user that gave it: when it begins (`begun`; if it cannot be written,
  nothing is done) and when it ends, with what it did: `whole`, `failed` or
  `interrupted`.  With `ha`, as the other tools that write in the
  store, it is taken only when no server has it.
- **Before going back to an earlier version of the server**, which does not know
  the `.gz`: decompress in their folder the months whose original was removed
  (`gzip -dk etape-audit-YYYYMM.jsonl.gz`).

What to decide: how many months stay as they are, whether the originals are
removed, where the `.gz` go and how long they are kept.  Without a decision there
is nothing to do: everything goes on as until now.

## 9. Recovery without IPL

ETAPE is designed so that **no tape error needs an IPL**: a job stuck on
a unit can always be ended and the unit serves again.  When in doubt,
ETAPE ends the I/O with an error (the job ends badly) rather than lose
it; it never repeats uncertain writes.

### 9.1 A job stuck on a unit

In order:

1. **CANCEL the job** (`C name`): it ends in seconds (S222) and the unit
   is free and reused.  ETAPE ends by itself, in ~1 minute, an I/O that no
   longer has an owner (`ETAP325W ORPHAN I/O ENDED ON UNIT dddd ...
   JOB=jjjjjjjj`: the job that asked for it).  If `ETAP750W UNIT
   dddd ORPHAN I/O NOT ENDED` comes a few seconds later, it did not manage to: it
   tries again each minute, and at once with `FAIL,UNIT=` (point 2) or a
   DEACTIVATE.
2. If the I/O is retained waiting for the server:
   `F ETAPESRV,FAIL,UNIT=dddd`; the job receives in the same second the
   permanent error of its unit type and ends with its I/O error: `IOS000I
   dddd,...,FEN,...` on a 3480 (ERA 47), `...,EQC` on a 3490E (ERA 2C) and
   `...,IOE` on a 3590 (equipment check).  If it answers `ETAP321E`,
   cancel the job.
3. A job with FORCE: its I/O is freed by ETAPE's sweep
   (`ETAP350W REQUESTER GONE - RETAINED I/O FREED`).
4. If z/OS shows `IOS003A dddd,INTERVENTION REQUIRED`, the wait is now
   IOS's, not ETAPE's: cancel the job.  If there is no active ETAPE
   instance (ETAPESRV ended with the job writing), ETAPE still ends the I/O to the allocated unit with an
   error: `IOS003A` does not appear and the job ends by itself with
   its I/O error, or with the CANCEL.

### 9.2 The server does not answer during a read

The job's read is retained (the job waits, as with a unit that does not
respond) and ETAPE reconnects that unit, mounts the volume again and
repeats the read by its position.  The other units go on.
`ETAP310W ... SERVER SESSION LOST - READ WAITING` (every minute),
`ETAP311I ... READ RESUMED` when it comes back;
`ETAP312E ... READ RECOVERY FAILED` if it cannot:
`F ETAPESRV,FAIL,UNIT=dddd` ends that read
in error (`ETAP313I`), and also each following I/O of the volume until
it is unloaded, like a fenced volume of a 3490E; the job ends by itself
with its I/O error (or cancel it).  The unit stays fenced for that read
until it is unloaded: when z/OS unloads it (the CANCEL, the
deallocation), ETAPE releases the fence by itself, `ETAP621I UNIT dddd
READ FENCE RELEASED AT ITS UNLOAD`, and the unit serves again without any
command.

### 9.3 The server falls in the middle of a write

The job ends with an error (`ETAP226E`) and the volume is retained (6.5); the unit goes on serving.
Do nothing to the unit: it retires its lost connection by itself when the job
unloads it (`ETAP339I`).  If `ETAP347W` comes instead, 9.4.
When the server comes back, the following jobs mount normally.  A job
that asks for a mount meanwhile waits for it some 30 seconds (2.4).  If the
server has not come back, the mount fails (S413): run the job again.  While
it waits it can be cancelled or ended with `FAIL,UNIT=`.

### 9.4 The STC dies or cannot be stopped

- Orderly stop with retained I/O: `F ETAPESRV,FAIL,UNIT=ALL`, then
  `DEACTIVATE` and `P`.
- If ETAPESRV dies anyway (CANCEL, ABEND): `S ETAPESRV` and
  `F ETAPESRV,ACTIVATE` (with `AUTOACT=YES`, only the `S`: 2.1), with the
  OCE exits as they are (they are not
  reloaded before it, nor with ETAPE active: `INSTALL.en.md`, 7, "Keep the
  previous library").  The new STC reclaims the previous one and frees
  the jobs that were waiting.  A unit that it cannot prove is isolated
  (`ETAP307W`/`ETAP308I`, or `ETAP454W DEAD INSTANCE ABANDONED`): it comes
  back with `F ETAPESRV,RECOVER,UNIT=dddd` (or all of them with
  `RECOVER,UNIT=ALL`) when z/OS has it free (`ETAP450I`; `ETAP451E`:
  still allocated, wait or cancel the job, which `JOB=` says; with
  `JOB=--------`, section 10).  With ETAPE
  active, the ACTIVATE and `STATUS` name each isolated unit that a job still
  has: `ETAP760W UNIT dddd PH02 ALLOCATED - CANCEL THE JOB IF IT WAITS, THEN
  RECOVER,UNIT=dddd JOB=jjjjjjjj`.  That job may go on and end by itself; if
  it does not move, nobody will wake it: `C` and then the RECOVER.
  With ETAPE active it also
  works for a unit that is offline: the RECOVER varies it online (if
  the VARY cannot, `ETAP602W`, below).
  `ETAP308I` gives the step according to the state: with ETAPE active,
  RECOVER online; with ETAPE inactive, RECOVER and then ACTIVATE.  An
  isolated unit does not stop the OCE exits from being reloaded, nor the
  next ACTIVATE: it is recovered before or after.  (Up to 0.1.2 it could,
  with `ETAP104E` and `ETAP105I` with `S=10`: with those versions, recover
  them all first; `INSTALL.en.md`, 7.1, point 1.)
- With `ETAP454W DEAD INSTANCE ABANDONED`, the storage of the dead
  instance stays until the next IPL, because an I/O that nobody can prove
  ended could still use it: about 290 KB of CSA and 128 MB of 64-bit common
  storage each time.  ETAPE goes on without the IPL; if it happens again,
  plan one and tell support.
- The reclaim leaves ETAPE's hook in the I/O path
  until the new STC installs its own: a job that still has a unit and does
  I/O at that moment ends with its I/O error, without `IOS003A`.  If the
  ACTIVATE fails after the reclaim, the hook stays (2.2):
  `F ETAPESRV,DEACTIVATE` with no units allocated removes it, or the next
  ACTIVATE replaces it.
- **If that ACTIVATE is refused before the reclaim**, it leaves everything
  as it was.  It happens with a mistake in ETAPECFG (`ETAP529E`, for
  example), with a z/OS or a machine that is not supported or with the OCE
  exits (`ETAP104E`).  It answers `ETAP082E` and `ETAP622W` with R=2: the
  hook of the STC that died is still in place, and the I/O to a unit that a
  job holds still ends with its error.  (With a mistake in `UNITS=` or
  `DEVICES=` it only says `ETAP083E`, and it touches nothing either.)
  Correct the cause and give `F ETAPESRV,ACTIVATE` again, also with
  `AUTOACT=YES`: ETAPE does not repeat a refused one by itself.  If the cause
  is in ETAPECFG, the STC holds the member: `P ETAPESRV` (it repeats
  `ETAP622W` and ends), correct it, `S ETAPESRV` and `F ETAPESRV,ACTIVATE`.
  An `F ETAPESRV,DEACTIVATE` is of no use here: it answers `ETAP622W` with
  R=2 and removes nothing.  All this is since 0.1.2: 0.1.1 and 0.1.0 say
  `ETAP250E`, and with them it is done in another way (`INSTALL.en.md`, 7,
  "Keep the previous library").
- A job that does I/O on an ETAPE unit with the
  STC dead (or in the window of the reclaim) receives the I/O error of a
  real tape unit and ends by itself, as with a permanent error:
  `IOS000I dddd,...,FEN` (3480), `...,EQC` (3490E) or `...,IOE` (3590),
  and its OPEN/CLOSE or write error (for example `IEC212I 414-08`); it
  does not wait until a CANCEL and does not ask for `IOS003A`.  The volume
  it was writing is left like any write cut short (retained).
- **A dead STC and a new version.**  What ETAPE leaves in the I/O path
  when the STC dies (the previous point) can be reclaimed or removed only
  by a version compatible with the one that died.  A version that changes
  that part refuses it: its ACTIVATE answers `ETAP297E OWNER RECLAIM
  RETAINED` and `ETAP082E`, or `ETAP713E ANOTHER STARTIO HOOK`, and its
  `F ETAPESRV,DEACTIVATE` without ACTIVATE `ETAP084W NOT ACTIVE - IGNORED`.
  That is why, when updating (INSTALL.en.md, section 7, "Keep the previous
  library"), the previous load library is kept until the new one has done
  a normal DEACTIVATE; and if the STC died, first a cycle with the version
  that died and the exits as they are (`S`, `ACTIVATE`, `DEACTIVATE`, `P`;
  or, with no ACTIVATE and no units allocated, its
  `F ETAPESRV,DEACTIVATE`, if it answers `ETAP096I`; with `AUTOACT=YES` in
  the procedure, after `S ETAPESRV,AUTOACT=NO`) and
  then the new one.  Meanwhile no job waits: the I/O to an allocated ETAPE
  unit ends with its I/O error.  Without the previous library the only way
  out would be an IPL.
- `ETAP550W UNIT dddd ONLINE BUT READY`: ETAPE's VARY left it ready and
  its mounts would fail; `V dddd,OFFLINE` and the next cycle varies it
  ONLINE not ready.
- `ETAP511W UNIT dddd NOT ONLINE RC= RS=`: z/OS did not vary that unit
  online (the codes are those of its service IEEVARYD).  The others serve.
  `F ETAPESRV,RECOVER,UNIT=dddd` tries again at any time (`ETAP752I`), and so
  does the next ACTIVATE.  Never a VARY ONLINE by hand (9.6).
- `ETAP602W UNIT dddd CLEARED, OFFLINE - F ETAPESRV,RECOVER,UNIT=dddd
  AGAIN`: the RECOVER took the isolation off the unit and z/OS did not vary
  it online.  No ACTIVATE is needed.  First the cause, which comes just
  before it or shows in the unit:
  - `ETAP511W UNIT dddd NOT ONLINE RC= RS=`: the VARY failed with those codes
    (with `RC=0000000C`, usually an `IEF238D` not answered: `D R,L`).
  - `ETAP517W UNIT dddd NOT CONNECTED TO A SUBCHANNEL`: the I/O configuration
    gives it no subchannel; repeating is no use until the definition (HCD) is
    corrected.
  - Boxed (`F-BOX` in `D U,,,dddd,1`): its `IOS102I` in the SYSLOG says why.

  Once corrected, the same command again: `ETAP752I UNIT dddd BACK ON LINE`.
  It takes a boxed unit out too: it does the VARY ONLINE that z/OS asks for
  with a unit that is boxed and offline.  No VARY ONLINE by hand, not with
  `UNCOND` either: it leaves the unit ready with no tape, its mounts fail and
  the RECOVER answers `ETAP272E R=6`.  If it has been done, `V dddd,OFFLINE`
  and the same command.
- `ETAP347W UNIT dddd NOT RETIRED AFTER ITS UNLOAD` (after an `ETAP226E`):
  ETAPE tries again by itself every few seconds.  With no `ETAP339I` for that
  unit in the next two minutes: that unit is out
  of service and the jobs that get it fail (S413-08, `ETAP488I`); the others
  go on.  `V dddd,OFFLINE` now.  When no tape job runs:
  `F ETAPESRV,DEACTIVATE` and `F ETAPESRV,ACTIVATE`, with no `P` and no `S`.
  If the DEACTIVATE is refused again and again, the last point of this list.
  `RECOVER,UNIT=` is of no use here (`ETAP272E R=6`).
- `ETAP488I UNIT dddd MOUNT NOT ADMITTED ...`: that unit did not take a mount
  and its job fails (S413-08).  If it comes again for the same unit:
  `V dddd,OFFLINE`, so that no other job gets it, and as `ETAP347W`.
- `ETAP538E MOUNT CONTEXT CHANGED - OWNER RETAINED`: one unit accepts no more
  mounts.  Cancel the job that waits on it, `V dddd,OFFLINE` and, when no
  tape job runs, the last point of this list.
- `ETAP272E ... R=6` to a `RECOVER,UNIT=dddd`: the unit is neither isolated
  nor offline and this order has nothing to recover on it (or, after an
  `ETAP511W`, z/OS still does not put it online).  If the unit serves, do nothing.
  If it does not: with no tape jobs, `DEACTIVATE` and `ACTIVATE` in the same
  STC; if the DEACTIVATE is refused again and again, the last point of this
  list.
- `ETAP255W DEACTIVATE REJECTED - A UNIT STILL HAS WORK`: a mount, a read, a
  write or an unload of some unit has not ended; ETAPE stays active and its
  units come back online.  Wait a minute and repeat the DEACTIVATE.  If it
  comes again with no tape job running: `F ETAPESRV,FAIL,UNIT=ALL` and the
  DEACTIVATE again.  With the server down, a read that ETAPE is still
  recovering also holds it: it ends when the server comes back.
- `ETAP239W DEACTIVATE REJECTED - AUX OR LAYOUT NOT CLEAR`: an I/O of some
  unit has not ended yet; ETAPE stays active and its units come back
  online.  Wait a moment and repeat the DEACTIVATE.
- `ETAP300W OCE PST RECEIPT ACTIVE` with `ETAP292W` (and `ETAP240W` to a
  `P`): the end of an I/O is still pending.  Repeat the DEACTIVATE.  If
  `ETAP299W` appears too, first `F ETAPESRV,RECOVER,READERS`; with
  `ETAP300W` alone, `RECOVER,READERS` does not clear it (it answers
  `ETAP731I`): if it stays with no tape job running, the last point of this
  list.
- `ETAP540W`, `ETAP248E`, `ETAP249E` or `ETAP423E`: the DEACTIVATE stopped
  halfway and its units stay offline.  Repeat `F ETAPESRV,DEACTIVATE` until
  `ETAP011I` (or `ETAP251I`); an ACTIVATE before that is not served.  If it
  has not finished after a few minutes, or with `ETAP298E`, the next point.
- If the DEACTIVATE is refused again and again (`ETAP239W`, `ETAP255W`,
  `ETAP300W`) **with no tape job running**: `C ETAPESRV`, `S ETAPESRV` and
  `F ETAPESRV,ACTIVATE`.  If the ACTIVATE says `ETAP454W`,
  `F ETAPESRV,RECOVER,UNIT=dddd` for the isolated unit.  No IPL is needed.

### 9.5 A CANCEL inside OPEN, CLOSE or EOV (known limitation)

A job cancelled while its OPEN, CLOSE or EOV waits for an I/O that ETAPE
retains (most often: a job waiting for its mount) ends normally (S222)
and the unit is free and reused.  But the request of that I/O cannot be
ended without risk: the z/OS OPEN/CLOSE/EOV recovery has already
considered it ended, and sometimes has already freed its storage, by the
time ETAPE sees the end of the task.  ETAPE does not touch it and says
so: `ETAP628W U=dddd RETAINED I/O NOT PURGED R=1`.

A small leftover stays in z/OS common storage for each occurrence: a cell
of 136 bytes in the SQA (below the 16 MB line) and four of 256
bytes (1 KB in all) in the ESQA; if the OPEN was from ADRDSSU (DFSMSdss), also a fixed page of the
initiator, one per page and not per occurrence.  **No IPL is needed:**
the leftover belongs to the initiator's address space and z/OS frees it
when that address space ends (measured on 2026-12-29: the five cells).
If there are many `ETAP628W ... R=1` since the last IPL, it is cleaned up
by stopping and starting the initiator at a time with no jobs:

1. `$D I` and `D A,INIT`: the initiator (JES2 gives its ASID in
   `$HASP892`).
2. `$P Inn`: it ends the job in progress and then the initiator's address
   space (it leaves `D A,INIT`).
3. `$S Inn`: starts it again.

A WLM initiator ends only when WLM retires it; for the same reason it
should free its leftover then (not measured).

### 9.6 What not to do

FORCE of ETAPESRV, VARY ONLINE by hand of its units with the STC active,
or an IPL "to clean up": they are not needed and some leave the units
worse.  The only exception is an assigned and boxed unit (`A-BOX` in
`D U,,,dddd,1`): the operator recovers it with `V dddd,ONLINE,UNCOND`, as
any tape unit; ETAPESRV does not do it.  A boxed unit that is free
(`F-BOX`) comes back with `F ETAPESRV,RECOVER,UNIT=dddd` (9.4).

### 9.7 A DEACTIVATE or an ACTIVATE refused by readers that do not leave

Every I/O and every tape OPEN, CLOSE or EOV is counted in ETAPE's tables
while it passes through it (a "reader").  If one of those operations ends
with a system error in the wrong place, its count stays there with no
owner.  ETAPE keeps serving, but:

- `F ETAPESRV,DEACTIVATE` answers `ETAP299W OCE GATE READERS ACTIVE` and
  `ETAP292W` again and again, **with no tape job running**;
- after a dead STC, the ACTIVATE of the new one answers `ETAP297E OWNER
  RECLAIM RETAINED`, or `ETAP104E` and `ETAP105I` with `S=10` if the OCE
  exits were reloaded before it, and still does when it is given again
  (`INSTALL.en.md`, 7, "Keep the previous library", last points); or an
  ACTIVATE answers `ETAP582E`, always, alone or with `ETAP250E ACTIVATE
  ROLLBACK RETAINED`;
- `RECOVER,UNIT=dddd` of an isolated unit answers `ETAP448E` with nobody
  using it.  (If `RECOVER,READERS` then answers `ETAP731I NO STRANDED
  READER`, something of that unit has not ended: wait a minute and repeat
  `RECOVER,UNIT=dddd`; if `ETAP448E` comes again, with no tape jobs,
  `DEACTIVATE`, `ACTIVATE` and `RECOVER,UNIT=dddd`.)

No IPL is needed:

1. Wait until no job holds an ETAPE unit (`D U,,ALLOC`); with retained
   I/O, `FAIL,UNIT=ALL`.
2. `F ETAPESRV,RECOVER,READERS`.  ETAPE checks by itself that nobody uses
   its units, closes its entry, watches for four seconds that nothing
   moves and then takes out the ownerless counts: `ETAP732W UNIT dddd
   STRANDED LEASE RELEASED` per unit and `ETAP733W STRANDED READERS
   RELEASED: UNITS nnn GATE nnn, GATE READERS LEFT nnn`.  With ETAPE
   active its units go offline and come back (`ETAP512I`, `ETAP510I`);
   all of them come back, also one that was already offline before the
   order.  Meanwhile (five seconds or more), an I/O that z/OS sends to a
   free ETAPE unit (a `DS P`, a VARY) goes to IBM's routine, as during a
   DEACTIVATE.
3. If some are left (`LEFT` not 000) with `ETAP735W TAPE UNIT dddd
   ALLOCATED`: what is left could belong to a job that uses another tape
   unit of the system; repeat the order when no tape
   unit is allocated.  With `ETAP736W`: the job of that unit was
   cancelled in its CLOSE and ETAPE will release its own when its
   initiator ends (9.5: `$P Inn` and `$S Inn`).
4. Repeat what was refused: the DEACTIVATE, the RECOVER,UNIT= or the
   ACTIVATE (after `ETAP297E` or `ETAP104E`, `F ETAPESRV,ACTIVATE` again
   in the new STC: it now reclaims the old one; after `ETAP104E`, not
   tested on z/OS).  After an ACTIVATE that said `ETAP250E`, first
   `F ETAPESRV,DEACTIVATE`, which finishes undoing it (`ETAP251I RETAINED
   ACTIVATE ROLLBACK RELEASED`), and then the ACTIVATE (below).  If
   `ETAP622W` with R=1 comes with `ETAP251I`, the hook of the STC that died
   before is still in place: that ACTIVATE replaces it (2.2).
   If the DEACTIVATE says `ETAP300W`, now or without any of this, the end
   of an I/O is still pending: if it goes on with no tape job running,
   `C ETAPESRV`, `S ETAPESRV` and `ACTIVATE` (9.4).
   If `ETAP297E` comes again, `P ETAPESRV` does not end that STC
   (`ETAP252E` with R=4 and `ETAP240W`): `C ETAPESRV` ends it and changes
   nothing of the earlier one; a new START and its ACTIVATE try again.

**After `ETAP250E ACTIVATE ROLLBACK RETAINED`** (an ACTIVATE that failed,
for example with `ETAP582E`, and could not be undone whole because a
reader was still inside), every ACTIVATE answers `ETAP428E ECT ALREADY
OWNED` until it is undone.  Once the reader has gone, by itself or with
`RECOVER,READERS`: `F ETAPESRV,DEACTIVATE` (`ETAP251I`) and then
`F ETAPESRV,ACTIVATE`.  If that DEACTIVATE answers `ETAP252E` with R=4 and
`ETAP299W`, the reader is still there: point 2.  An `ETAP582E` without
`ETAP250E` was undone whole: only the ACTIVATE is repeated.

Up to 0.1.2, that DEACTIVATE answers `ETAP084W` and undoes nothing: with
those versions, `C ETAPESRV`, `S ETAPESRV` and `ACTIVATE`.  The same is
tried first when one of them has left a system that answers `ETAP428E` to
every ACTIVATE; only if the new STC still answers `ETAP428E` does that
system need an IPL.

`ETAP731I NO STRANDED READER`: no count was there and the order did
nothing (it neither closed the entry nor took units offline).  A job
that holds an ETAPE unit is not this: the order answers `ETAP515W` and
`ETAP734E R=2`.  `ETAP734E ... R=n`: the
order was not done and nothing changed (section 5).  The order touches no
job and no volume; tell support with the log: an ownerless count is
always the trace of an earlier error.

### 9.8 An OCE exit is missing, inactive or has failed

ETAPE's module `IFG019VM` is in three z/OS exits: `OCE_VOLUMEMOUNT`,
`OCE_FILESTART` and `OCE_FILEEND`.  The last one is what keeps an output
CLOSE from ending until the server has all the data.  Without it, a job can
end RC 0 with its file incomplete.  While ETAPE is active, ETAPESRV looks at
the three every 10 seconds:

- `ETAP755E` names the exit and says what is wrong; it repeats every minute
  while it lasts, and `F ETAPESRV,STATUS` says it too.
- `ETAP756I` when it is in place again.
- `ETAP757E` says the same with ETAPE inactive (a refused ACTIVATE, or
  STATUS): what to do is in `INSTALL.en.md`, 6.1, `ETAP104E`, and then the
  ACTIVATE again; `ETAP756I` does not come there.

What to do with `ETAP755E`, without an IPL and nearly always without
stopping ETAPE:

1. Run no tape jobs until `ETAP756I`.
2. `D PROG,EXIT,EXITNAME=` the exit the message names.
3. If `IFG019VM` is there but inactive:
   `SETPROG EXIT,MODIFY,EXITNAME=` the exit
   `,MODNAME=IFG019VM,STATE=ACTIVE`.
4. If it is not there (or the previous command says `CSV421I`):
   `SETPROG EXIT,ADD,EXITNAME=` the exit
   `,MODNAME=IFG019VM,DSNAME=hlq.ETAPE.LOADLIB`, with the library of the
   version in service.
   If the message says something else, see the table below.
5. Wait for `ETAP756I` (about 10 seconds).
6. **Run again the jobs that closed an output tape between the failure**
   (the `CSV430I`, or the `SETPROG` that removed it) **and `ETAP756I`**, even
   if they ended RC 0.

| `ETAP755E` says | What to do |
|---|---|
| `MORE THAN ONE MODULE` | `SETPROG EXIT,DELETE,EXITNAME=` the exit `,MODNAME=` the other module; never `IFG019VM`.  If `ETAP756I` comes next and that exit had no other `ETAP755E` before, ETAPE was never missing and no job has to be run again.  If another `ETAP755E` comes, follow that one. |
| `IFG019VM LIMITED TO A JOB` | `SETPROG EXIT,MODIFY,EXITNAME=` the exit `,MODNAME=IFG019VM,JOBNAME=*`. |
| `IFG019VM IS ANOTHER MODULE` | It came from another library.  This is the only case that needs ETAPE stopped: with no tape jobs, `F ETAPESRV,DEACTIVATE` (`ETAP011I`), `P ETAPESRV`, the three `SETPROG EXIT,DELETE` and the three `ADD` with the library of the version in service (`INSTALL.en.md`, 7.2), `S ETAPESRV` and `F ETAPESRV,ACTIVATE`.  Then step 6. |
| `NOT CHECKED - LIST RC=... RSN=...` | z/OS did not answer the query; it is said once and does not mean that the exit is wrong.  Look at it with `D PROG,EXIT,EXITNAME=`: with a single active `IFG019VM` nothing was lost.  Keep both codes for the incident. |

`ETAP753E` says that the exit failed in one job (`CODE=`, the abend code;
`AT=`, where): the exit stays in place, the job that could lose data ends
with U0326 and is run again, and the others do not notice.  `ETAP754E` is the
same for lack of storage in the job's address space.  Keep the SYSLOG and
open an incident if `ETAP753E` repeats.

## 10. Messages

`ETAPE_MESSAGES.md` is the complete catalog (generated from the sources).
The suffix: `ETAPnnnI` information, `W` warning, `E` error.

Almost all messages carry only routing code 11 (also `ETAP010I` and
`ETAP082E`): the console that should see them needs routing code 11.
Some of those that ask the operator for something about a unit (for example
`ETAP307W`, `ETAP553E`, `ETAP578E`, `ETAP760W`) also carry 2; others, such
as `ETAP550W` and `ETAP746W`, carry only 11.
`ETAP441I` appears at each mount; `ETAP071I`, `ETAP094I`, `ETAP097I`,
`ETAP144I` and `ETAP158I`, only with `DEBUG=YES` (section 2).

**The unit and the job.**  Almost all the messages about a unit say it in
their text or at the end, `UNIT=dddd`; `----` if it is not known.  It is not
said by several answers to `FAIL,UNIT=` and `RECOVER,UNIT=` (they are about
the unit of the command), by some notices of a mount that ask for nothing
(`ETAP212I`, `ETAP441I`, `ETAP442I`, `ETAP518I`) and by several of those the
OCE exits write in the log of the job (for example `ETAP095E` and
`ETAP098E`).
Those that ask for something about a job say it after that, `JOB=jjjjjjjj` (a job, an STC or a
TSO user): `ETAP514W`, `ETAP515W`, `ETAP451E`, `ETAP633I`, `ETAP634I` and
`ETAP760W`, the one that has the unit; `ETAP325W`, `ETAP746W` and
`ETAP750W`, the one that asked for the I/O.  It is the one of that instant,
and with the least doubt it says `JOB=--------`: the job has just gone, its
address space is ending or, for a unit that several systems share, another
one has it.  Then, `D U,,ALLOC,dddd,1`.  In `ETAP451E` it may also be that
nobody has the unit and z/OS has not yet ended an I/O on it: wait a moment
and repeat the RECOVER.  Before a `C`, check with `D U` that the job still
has the unit.

### 10.1 The demount messages that pile up (AMRF)

With stand-alone units or units of an MTL, the z/OS demount messages
(`IEF234E` from allocation, `IEC502E` from OPEN/EOV) stay retained in the
AMRF: in SDSF SR the EM count grows (in one test, 5,957).
Cause: nothing in z/OS deletes them on any event of the unit, not with
real units either (OPEN/EOV deletes only the mount ones, `IEF233A` and
`IEC501A`; IOS, what it records in UCBWTOID); in an automated or virtual
library they go only to the log.  ETAPE behaves
like the hardware it declares; the one who "answers" them in a real
machine room is the operator, and in ETAPE the operator is ETAPE, which
does not acknowledge them.

- **Deleting them** (from a console that receives them): `D R,E` to see
  the identifiers and `K C,E,id-id` in ranges of at most 1000.  `K C,E`
  deletes only the eventual-action ones (descriptor 3): neither the WTORs
  (RM) nor the immediate ones (IM).  They remain in the SYSLOG.  Do not
  use `K C,A`.  IBM's manual gives `IEC502E` descriptor 2 (immediate
  action), although z/OS writes it without the `*` mark of those messages:
  if any is left, it is in `D R,I` and is deleted with `K C,I,id`, by its
  identifier and never by ranges (the outstanding mounts are there too).
- **Keeping them from coming back** (the PARMLIB belongs to the
  installation): in MPFLSTxx `IEF234E,RETAIN(NO)` and
  `IEC502E,RETAIN(NO)` and `SET MPF=xx`.  It applies to all the tapes of
  the system.
- **The exact fix** (pending): an
  ETAPE WTO exit that sets `CTXTRNRT` only for the ETAPE units, or that
  passes the DOM identifier to the STC to delete the message when the
  unload has really been done.  It needs a design of its own.
- If the AMRF fills up: `IEA359E` (80 %), `IEA360A` (100 %: eventual
  messages are no longer retained) and `IEA362E`; the real WTORs are lost
  among thousands of lines of the SR panel.

For console automation, the messages that ask for the operator's
attention (the two rules that activate ETAPE, and when to remove them, in
2.1):

- ACTIVATE refused: `ETAP082E`/`ETAP083E`, `ETAP333E` (not enough fixed ECSA
  for the channel core, about 3.1 MB), `ETAP565E` (z/OS release not
  supported), `ETAP716E` (a machine type other than 1090 with
  `EMULATOR=YES`, 2.1), `ETAP529E`/`ETAP530E`/`ETAP751E` (ETAPECFG), `ETAP104E` (with
  `ETAP757E`, the exit and what is wrong), `ETAP504E`,
  `ETAP507E` and `ETAP571E` (reload the OCE exits: INSTALL.en.md, 7; if
  the previous STC ended badly or `ETAP105I` says `S=10`, first read "Keep
  the previous library" there),
  `ETAP713E` (another product changed the STARTIO vector),
  `ETAP444E` (it
  was changed while ETAPE was installing itself; ETAPE does not touch it:
  repeat the ACTIVATE when that product has gone), `ETAP582E` (the
  STARTIO readers did not leave: repeat the ACTIVATE; if it happens again,
  `F ETAPESRV,RECOVER,READERS`, 9.7, and tell support), `ETAP250E` (the
  refused ACTIVATE could not be undone whole: `DEACTIVATE` and then
  `ACTIVATE`, 9.7).
- Server: `ETAP013E` (no connection: another ACTIVATE), `ETAP765W` (the same
  with `AUTOACT=YES`: look at the server and the network; ETAPE connects by
  itself when it comes back, 2.1), `ETAP576E` (P and S), `ETAP577W` (the
  close of the connection did not complete),
  `ETAP310W`/`ETAP312E` (read waiting or not recovered), `ETAP226E` (the
  connection failed during a write or a positioning: every later I/O of
  the volume ends in error and the unit retires at unload).
- Units: `ETAP515W`/`ETAP516W` (DEACTIVATE with allocated units),
  `ETAP513W`/`ETAP749W` (DEACTIVATE with a unit z/OS does not let go offline:
  answer the `IEF238D` and repeat, 2.2), `ETAP750W` (an I/O with no owner that
  ETAPE has not been able to end yet, 9.1),
  `ETAP307W`/`ETAP454W` (isolated units), `ETAP760W` (isolated and still
  allocated: cancel its job if it does not move, 9.4), `ETAP602W` (it did not
  come back online, 9.4), `ETAP347W`/`ETAP488I`/`ETAP538E`
  (a unit that accepts no mounts, 9.4), `ETAP355E` (fenced read:
  `FAIL,UNIT=`; with `ETAP226E` it is not needed, the next I/O ends in
  error by itself), `ETAP550W` (unit that is still ready), `ETAP746W`
  (ETAPE ended an I/O and that end does not reach its job: cancel it if it
  hangs).
- `ETAP728E UNIT dddd CLOSE BSF NOT CONFIRMED - FILEEND FAILED`: the BSF
  with which the CLOSE of an output file positions the tape ended in
  error; the CLOSE ends in error (`ETAP073E` and the job's ABEND U0326)
  instead of waiting.  If `ETAP355E` came first for that unit (a fenced
  read), the CLOSE ends when the fence goes: after the
  `F ETAPESRV,FAIL,UNIT=dddd` that `ETAP355E` asks for (two if the fence
  still held a request) or the job's CANCEL.  It also comes, with no BSF,
  when the unit no longer has a cartridge: there is nothing to unload.
  The unit serves the next job; run the job again.
- `ETAP729W UNIT dddd CLOSE BSF NOT CONFIRMED - UNLOAD GOES ON`: the
  unload of a unit whose CLOSE did not confirm its BSF (a job cancelled
  in its CLOSE) goes on without that proof, as on a real drive: the unit
  is free again without a cycle.  No action.
- `ETAP622W ETAPE INACTIVE, ITS STARTIO HOOK STAYS R=n` (2.2):
  ETAPE's hook is still in the I/O path with no active instance; R=1 (also
  after an ACTIVATE that failed and was undone) the next ACTIVATE replaces
  it, or `F ETAPESRV,DEACTIVATE` removes it (with no units allocated), R=2 the
  next ACTIVATE reclaims the dead instance (after a refused ACTIVATE,
  correct its cause first: 9.4), R=3 IBM's vector or a unit
  could not be proved: an ACTIVATE replaces it.
- `ETAP578E`: a request ended with equipment check because ETAPE's
  STARTIO table is not usable (once per unit while it is the same table, and
  again if it happens after a `RECOVER` of that unit); the unit is isolated
  (PH02).  `ETAP579E STARTIO TABLE INVALID - RESTART
  ETAPESRV`: that table is not valid: `C ETAPESRV`,
  `S ETAPESRV` and `F ETAPESRV,ACTIVATE`; the successor replaces it with a
  new one (`ETAP595W`), without IPL, and the units are left in PH02:
  `RECOVER,UNIT=ALL`.
- `ETAP599W nnn UNITS IN PH02 - F ETAPESRV,RECOVER,UNIT=ALL` (or, with
  ETAPE inactive, `RECOVER,UNIT=ALL, ACTIVATE`): with more than 8 units in
  PH02, a summary instead of the three lines per unit (`ETAP307W` and
  `ETAP308I`).  With ETAPE active, `STATUS` names the first 32 units with a
  problem (`ETAP559I`, `P` for PH02) and `STATUS,UNIT=dddd` answers for any
  one (`ETAP307W`); with ETAPE inactive, `ETAP761I` after it says them all.
  To recover them no list is needed: the order does them all.
- `ETAP761I PH02 UNITS llll-hhhh ...`: with ETAPE inactive and more than 8
  units in PH02, which ones they are, by ranges (`0D00-0D1F`) or one by one,
  eight a line.  No action of its own: that of `ETAP599W`.
- `ETAP760W UNIT dddd PH02 ALLOCATED - CANCEL THE JOB IF IT WAITS, THEN
  RECOVER,UNIT=dddd JOB=jjjjjjjj`: with ETAPE active, an isolated unit that a
  job still has (9.4).  It comes in the ACTIVATE and in each `STATUS` while
  it lasts, for the first 32; with more, the others come when these are
  recovered, and `STATUS,UNIT=dddd` answers for any one.
- `ETAP762I UNIT dddd NOT ISOLATED (PH02) - RANGES OF THE LAST ACTIVATE`:
  the answer of `STATUS,UNIT=dddd` with ETAPE inactive for a unit that is not
  isolated.  It is compared with the ranges of the last ACTIVATE: if `UNITS=`
  has changed since then, the next one may not use it.  With no
  ACTIVATE since the IPL (or with that of another version) there is nothing
  to compare with and only `ETAP020I` comes.
- `ETAP594W STARTIO SIOT COPY DIFFERS - ECT COPY USED` (DEACTIVATE or
  STOP): the copy of IBM's STARTIO vector that ETAPE's table keeps does
  not match the one in the ECT (something wrote in ETAPE's common
  storage).  ETAPE put back the one in the ECT, the good one, and the
  system goes on without IPL; tell support, with the log.
- Jobs cancelled in CLOSE: `ETAP583W` (cancelled or ended with an error
  while it waited for the flush of its tape) and `ETAP584W` (its address
  space ended, a FORCE): ETAPE has already released what the job held;
  nothing to do.  `ETAP585W`: that wait could not be protected; if the
  job were cancelled right then, tell support.
- `ETAP764I AUTOACT=YES - ACTIVATING`: ETAPESRV gives its own ACTIVATE
  (2.1).  Nothing to do: the usual messages say how it ends.
- `ETAP007W START PARM IGNORED: NOT DEBUG=YES|NO,AUTOACT=YES|NO`: an option
  of the `S` or of the procedure is misspelled and neither is taken (2.2).
  ETAPESRV starts inactive: give `F ETAPESRV,ACTIVATE` and correct it for the
  next start.
- `ETAP592E UNIT dddd HELO REFUSED ST=n text`: the server refused the
  session of that unit (the text is the server's); at an ACTIVATE, before
  an `ETAP013E` or an `ETAP765W`; after it, at the reconnections, at most
  one a minute (a `DEVICE IN USE`, state 1, is not reported: it resolves by
  itself).  With `SYSTEM IDENTITY REQUIRED`, `INVALID SYSTEM IDENTITY` or
  `UNKNOWN SYSTEM name`, the server names systems and does not accept this
  one: correct `SYSTEM=` (or the server configuration) and another ACTIVATE.
  With `CAPABILITY WORD REQUIRED`, the STC is of a level before the server's:
  put both at the same level (`INSTALL.en.md`, 7).
- Second address (3.2): `ETAP610I` names it when
  connecting; `ETAP611W SERVER a.b.c.d:p UNREACHABLE - USING e.f.g.h:q`:
  new connections go through the second line (once; they go back at the
  next ACTIVATE or with `SERVER,PRIMARY`): review the network of the
  first one.  `ETAP612E SERVER a.b.c.d:p HAS ANOTHER STORE - REFUSED`:
  that address leads to another store (wrong configuration): correct
  `SERVERIP2` or the server; no session is opened there.  `ETAP613E
  ... GIVES NO STORE ID - REFUSED`: with `SERVERIP2`, a server without a
  store identity (update it).  `ETAP618E`: the other key is missing
  (ACTIVATE rejected).  `ETAP614I`, `ETAP615W`, `ETAP616I`, `ETAP617I` and
  `ETAP619W`: the `SERVER` command (section 5).
- `ETAP593W UNIT dddd MOUNT vvvvvv REFUSED ST=n reason`: the server
  refused that mount; a volume requested by name ends S413 (IEC145I
  413-08) and a scratch candidate is changed for another one.  The reason
  is the server's: `VOLUME OF ANOTHER SYSTEM` (the volume belongs to
  another system), `IN USE BY SYSTEM name UNIT dddd` (a shared library:
  another system has it; run the job again when it unloads it),
  `INELIGIBLE DEVICE OR VOLUME` (it is not in the libraries of that unit),
  `LIBRARY name IS MISSING: reason` (a scratch tape of a library out of service: 4.3.2),
  `REMOUNT LOOP: n REJECTIONS (NL LABEL?)` (z/OS rejected that cartridge n
  times in a row and kept asking for it: usually a job with
  `LABEL=(,NL)`, which ETAPE does not accept; correct the JCL.  The server
  refuses that job that volume on that unit for `cooldown_s`, 30 seconds
  by default; another job is served.  If the job did not ask for NL, the
  guard's limits in 6.1; `remount_loop` in 4.2), `REMOUNT LOOP: n
  REJECTIONS BY Z/OS` (the same with a volume asked for with an SL label:
  z/OS read it n times in a row without accepting it; look at the z/OS
  and DFSMSrmm messages before the refusal) and the others.
- `ETAP590W`: the end of an I/O of that unit (Post Status) did not find
  its receipt; ETAPE released what it held (the unit's lease and the
  reader) and the I/O ended as always: nothing to do, tell support.  With
  `TESTULDW=11` (lab only) it appears once per ACTIVATE on purpose.
- `ETAP742W MACHINE TYPE tttt - EMULATOR=NO: NOT SUPPORTED IN THE BETA,
  AT YOUR OWN RISK`: ETAPE activated on a machine that is not of type
  1090 because ETAPECFG says `EMULATOR=NO` (2.1 and 3.2).  It appears at
  every ACTIVATE, and in `STATUS` and `STATUS,DETAIL` (not in
  `STATUS,UNIT=`) while ETAPE is active.  Not supported in the beta: if
  it is not deliberate, remove the line with the STC stopped (the next
  ACTIVATE refuses again with `ETAP716E`).
- `ETAP731I`-`ETAP737E` and `ETAP741W`: the order `RECOVER,READERS`
  (sections 5 and 9.7).  `ETAP732W` and `ETAP733W` say what it took out; keep them for
  support.
- Scratch: `ETAP553E` (RMM has no scratch for the library or, after
  `ETAP467I`, only those that the server refused less than 10 minutes ago), `ETAP554E`
  (candidate refused by RMM), `ETAP522E` (no stand-alone scratch),
  `ETAP564E` (the search in RMM did not complete: the RC and the reason
  of EDGXCI, IBM tables), `ETAP465W` (scratch notifications not sent),
  `ETAP758W` (scratch notifications not answered: run the job again).
- `ETAP759W`: no ECSA for the ring of the audit trail (1 MB).  ETAPE serves
  the tapes, but their OPENs and CLOSEs are not recorded until there is
  some; it tries every second, and `ETAP482I` says when it has it.
- The OCE exits: `ETAP755E` (one is missing or inactive: **tape data is
  not protected**; 9.8), `ETAP756I` (in place again), `ETAP753E` and
  `ETAP754E` (the exit failed and the job ends with U0326; 9.8).
- CSA: `ETAP573W` (more than 1 MB of pass-through blocks: plan an IPL;
  INSTALL.en.md, 2.1).

## 11. Product version

ETAPE is numbered 0.MINOR.PATCH (today **0.1.10**, fixes and small
improvements of the public beta).  A change of the product is a new
version: MINOR goes up when the behavior changes, and PATCH with fixes or
small improvements that do not change the configuration, the tapes or the
protocol; 1.0.0 will come when the product meets its
stability criteria.  A single
source, the file `VERSION`: the STC says it when
it starts (`ETAP001I ETAPE 0.1.10 STARTED`), at ACTIVATE and DEACTIVATE
(`ETAP010I`, `ETAP011I`) and when it ends (`ETAP099I`); the server when it
starts (`"product"` in its listening line) and the API in
`GET /api/v1/status` (`product`), which the web shows on the Overview
screen.  It is not the version of the ETP2 protocol (`protocol`, 2), which
is that of the contract between z/OS and the server.
