# Emuframe Tape Server (ETAPE): administration guide

For those who install, configure and operate ETAPE on z/OS.  Installation (z/OS and server requirements) is in
`INSTALL.en.md`; the messages one by one, in `ETAPE_MESSAGES.md`.  This guide describes
ETAPE 0.1.6.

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
   when its output says `"listening"`.
2. **OAM and DFSMSrmm** active (if there are libraries).
3. No ETAPE unit allocated to a job.
4. `S ETAPESRV` and `F ETAPESRV,ACTIVATE` (again only after `ETAP013E` or
   after a DEACTIVATE; otherwise, `ETAP081W`).

Expected messages of the ACTIVATE: one `ETAP505I` per library range (or
`ETAP525I` if it is stand-alone; with `DEVICES=`, `ETAP490I` with the
pools), `ETAP510I nnn UNIT(S) VARIED ONLINE BY ETAPE`, `ETAP440I` (the
server address, at each attempt), `ETAP014I TCP CONNECTED OK` and, the
last one, `ETAP010I ETAPE 0.1.6 ACTIVATED` (with the product version): it
appears only when ETAPE serves its units (core, units and server).  After
an IPL, the first ACTIVATE also says `ETAP567I` and `ETAP574I` once (the
name/token pairs) and, with a new pass-through block, `ETAP569I`.  On a
system started with a build before the pairs `ZETECT`, `ZETCHN` and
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
jobs on the units.  Only if a close of the connection was left in doubt
does it say `ETAP576E TCP TASK NOT RESTARTABLE - P AND S ETAPESRV`: then
`P` and `S` are needed.  A refused ACTIVATE always ends in `ETAP082E` (or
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

### 2.2 Stop

1. `F ETAPESRV,DEACTIVATE`: wait for `ETAP011I`.  It varies its free units
   OFFLINE (`ETAP512I`).
2. `P ETAPESRV`: `ETAP099I ETAPE 0.1.6 ENDED`.

When it starts, the STC says the product name and its version:
`ETAP000I EMUFRAME TAPE SERVER` and `ETAP001I ETAPE 0.1.6 STARTED`
(section 11), and `ETAP005I READY FOR COMMANDS` when it accepts commands:
from then on, `F ETAPESRV,ACTIVATE`.  It issues its VARY commands with
IEEVARYD, without a console of its own.

`S ETAPESRV,DEBUG=YES` starts the same way but with the detail messages
(`ETAP009I DEBUG=YES: DETAIL MESSAGES ON`): the internal steps of the
start and of the ACTIVATE (ETAP003I, 004I, 006I, 245I, 330I, 348I, 352I,
422I, 437I, 438I, 527I and the CORE,DISPLAY at the end) and, in the jobs,
ETAP071I, 094I, 097I, 144I and 158I.  Without it, START and ACTIVATE say
the configuration of each range, the units by type, the compression and
the result, and a job sees only ETAPE's warnings and errors.  It is valid
for that run of the STC (the next ACTIVATE without it turns it off); any
other PARM gives ETAP007W and is ignored.

A `P ETAPESRV` with ETAPE active does the DEACTIVATE first (`ETAP008I`).

**DEACTIVATE is refused if a unit is allocated to a job**
(`ETAP515W UNIT dddd ALLOCATED - DEACTIVATE REJECTED` per unit and
`ETAP516W`; with `P`, also `ETAP240W`); nothing changes.  Wait for the jobs to end or
recover them (section 9).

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
  `ACTIVATE` (without DEACTIVATE) connects and serves the waiting mounts; `P` and `S` only with `ETAP576E` (a close of the
  connection was left in doubt).  Meanwhile a job waiting for its mount
  can be cancelled (it ends at once and its unit is free, without
  IEF696I) or ended with `FAIL,UNIT=` (I/O error at once); the mount of a
  job that has gone is not done when the server comes back.
- After applying z/OS maintenance (PTFs of IOS, of the nucleus or of
  DFSMSdfp) or moving to a new level: ETAPE enters the I/O path through an
  IOS routine that is not a programming interface and receives PTFs.
  For each z/OS level that ETAPE accepts, the project has checked the IBM
  fields it uses and run its regression; what your maintenance changes
  inside a level, it has not seen.  Before going back to real jobs: an
  ACTIVATE without `ETAP565E`, `ETAP713E`, `ETAP714E` or `ETAP444E`; the
  test job `ETAPTEST.jcl` (`INSTALL.en.md`, 6), RC 0; and CANCEL,
  `FAIL,UNIT=` and DEACTIVATE with an ordinary job
  (`ETAPE_ZOS_INTERFACES.en.md`, 3.8, says how).
- Planned restart of the tape server: with no tape jobs, `DEACTIVATE`,
  restart the server and `ACTIVATE` in the same STC (no `P` or `S`).
  When the units or the libraries change, also `P`, ETAPECFG and `S`
  (4.2.1, at the end).  The web explains it in "How to apply", with this
  installation's restart command (`service`, 4.2).
  An unplanned restart is covered in 9.3.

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
| `--api-host` | `127.0.0.1` | Another address only with TLS and at least one user (section 7.4). |
| `--api-tls-cert`, `--api-tls-key` | - | PEM certificate and key: the API over HTTPS (TLS 1.2 or higher). |
| `--ui-dir` | `web/dist` of the repository | The built web, served at `/ui/`. |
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
does not answer (a NAS that is away or still starting) is another matter:
the server says so in that same line, `tape_directory "folder" ... cannot be
looked at now`, ends with code 1 and the service is tried again, up to 5
times in 10 minutes; if the folder takes longer, start it when it is back.
It is not a folder to create.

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
| `scratch_reclaim` | `{"grace_hours", "quarantine_days", "interval_minutes" (10), "batch" (100), "confirm": "rmm" or "none" (`rmm`)}` | off | Reclaims the space of the volumes that RMM returns to scratch (6.3).  `confirm`: with `rmm`, before it reclaims a volume the server asks RMM and reclaims it only if RMM has it as scratch (it needs `rmm_agent` enabled; without it nothing is reclaimed); with `none` what the server knows is enough. |
| `image_scrub` | `{"days": 0.01-3660, "mb_per_second": 1-1000}`, both required | off | The periodic check of the images (6.5): the server reads each image again, at no more than `mb_per_second` MB a second over all the libraries, and compares it with the committed fingerprint of its journal; each image is checked again after `days` days.  One that does not match is handled as in "Check the image". |
| `rmm_agent` | `{"enabled": bool, "pending_every_seconds": 30-86400 (1800)}` | off | The server decides the RMM steps for the retained volumes and ETAPESRV runs them (6.5). |
| `compression` | `{"mode": "none" or "zlib", "level": 1-9, "min_block"}` | `none` | Compression in the server (independent of `COMPRESS` in ETAPECFG). |
| `write_pipeline` | 0 or 2-8 | 0 | Counterpart of `WBASPIPE` in ETAPECFG. |
| `indexed_tapes` | bool | true | Block index of each image (`.VOLSER.etape-index`, rebuilt if deleted). |
| `disk_space` | `{"warn_percent": 1-100, "critical_percent": 1-100, "interval_seconds": 5-3600}`, each key optional | 85, 95 and 60 | The disk space warning of each library (4.3.1): the used percent of the file system of its folder that is a warning and the one that is critical, and how many seconds between two looks.  It only warns. |
| `logging` | `{"level", "file", "max_bytes", "backups"}`, the values of `--log-level`, `--log-file`, `--log-max-bytes` and `--log-backups`; `file` relative to the file | standard error, `INFO` | The server's log (4.1); each command-line option wins over the file's.  With `ha`, no `file`: each node gives its `--log-file`, never a file of the shared store. |
| `service` | `{"restart": ["command", ...]}`: 1 to 4 commands of 1 to 300 characters, no control characters | none | The commands that restart the server as it is installed.  The server never runs them: the API gives them (`restart_commands` of `GET /api/v1/status`) and the web shows them in "How to apply" of the pending restart notice.  The installer writes it when it installs the service (and takes it out when it could not be installed): `["systemctl restart etape-server"]` on Linux, and on Windows `-Stop` and then `-Start` of `install-etape-service.ps1` (in PowerShell as an administrator).  In Docker it can be added by hand: `{"restart": ["docker restart -t 120 etape-server"]}` (120 s for the orderly stop). |
| `cloud` | object | absent | The S3 store of the copies (4.3.3).  It is changed only in the file. |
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
| `storage` | `local` or `network` | Optional: where its folder is (4.3.2).  Without it, what the system says.  `network`, recommended for a NAS: the server does not start if the network folder is not mounted. |
| `cloud` | object | Optional: whether its tapes are copied to the cloud and when they leave the disk (4.3.3).  Needs the common `cloud`. |
| `disk_space` | `{"warn_percent", "critical_percent"}`, each key optional | Optional: its own thresholds for the disk space warning (4.3.1); the missing one, the common one.  `interval_seconds` is only the common one. |
| `scratch_threshold` | `{"MEDIAn": 0-999999}`, the media of its `drive_type`; only in a stand-alone library | Optional: the threshold of the low-scratch warning of each medium (6.4).  A missing medium, the default one: 10 % of its volumes, rounded up (at least 2 when it has two or more; 1 when it has one).  0 turns it off.  Refused in an SMS library: its warning is OAM's (ISMF's Scratch Threshold, `CBR3660A`). |

A name, unit, volume and folder belong to a single library (checked at
load).  The first library is the **primary** one: its `etape-state` keeps
the audit trail, the administration journal, the users and the API token.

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
  anyone.  Behind a relay the address the server sees is the relay's.
  How to protect the connection (the network, this list and the planned
  TLS): 4.5.
- A HELO that is not accepted ends the ACTIVATE of that z/OS (`ETAP592E`
  with the reason, `ETAP013E`) and is recorded in the server log with its
  address: `SYSTEM IDENTITY REQUIRED` (a build without identity), `INVALID
  SYSTEM IDENTITY`, `UNKNOWN SYSTEM name` (not in `systems`) and `ADDRESS
  NOT OF SYSTEM name` (it comes from an address that is not in its list).
- `GET /api/v1/systems`: each system, its list, whether it is connected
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
| `.etape-scratch.json` | Which volumes are scratch (in stand-alone, the catalog). |
| `.etape-scratch-reclaimed.jsonl`, `.etape-quarantine-purged.jsonl` | Journals of the space reclaim and of the quarantine purge. |
| `.etape-retained.json`, `.etape-rmm-journal.jsonl`, `.etape-rmm-errors.jsonl` | Retained volumes and the RMM steps done. |
| `.etape-replace-approvals.jsonl`, `.etape-replaced.jsonl` | Replacements of retained volumes, approved and done. |
| `.etape-replace-orders.jsonl` | Replacements that the operator ordered in an RMM library, and those cancelled (6.5): who and when. |
| `.etape-released.jsonl` | Retained volumes that the operator released (6.5). |
| `.etape-rolledback.jsonl` | Volumes that the operator took back to their last committed file (6.5): who, when, what was lost and where the original is. |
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
the copies to the cloud are stopped: who stopped them and when), `audit/` (audit trail),
`admin/etape-admin-YYYYMM.jsonl` (administration journal; the empty
`admin/etape-admin.lock` beside it says who is writing in it),
`admin/etape-users.db` (users) and `admin/etape-peers.json` (registered
servers).

**Backup**, with the server stopped (no tape jobs, `F ETAPESRV,DEACTIVATE`
before and `F ETAPESRV,ACTIVATE` after): the whole data folder, not only
the libraries' folders.

- `etape.json` and `etape.json.prev`, `setup-answers.json`, `zos/` and
  `logs/` (optional).
- Each library folder: the images `*.aws`, `etape-state/` (the journals,
  the indexes, the fingerprints, the scratch state or the stand-alone
  catalog) and `quarantine/` (optional).
- In the primary library, in its `etape-state/`: `admin/`
  (`etape-users.db` with its `-wal` and its `-shm`, `etape-admin-*.jsonl`,
  `etape-peers.json`), `audit/` and `.etape-api-token`.
- Outside the folder: the whole folder of each library whose `tape_directory`
  is elsewhere (a NAS); the API's TLS certificate and key, and the service
  definition (the systemd unit, with what `systemctl edit` added to it and the
  line of `/etc/fstab` of a network folder, or the options of the Windows task).

How to restore (the same paths, the owner and the permissions, and
`SCRFULL` after it in the RMM libraries): `INSTALL.en.md`, section 8.

#### 4.3.1 Disk space

An image grows as z/OS writes to it.  If the file system of a library's
folder fills up, the next write of one of its units ends with an error on
z/OS (the job fails, as with a cartridge that cannot be written).  To see it
coming, every `interval_seconds` (60) the server looks at the free space of
the file system of each library's folder; libraries that share a file
system share the reading (`per_drive_diskspace.py`).

- States: `ok`; `warning`, from `warn_percent` used (85 by default);
  `critical`, from `critical_percent` (95); `unknown`, before the first
  reading or if the folder cannot be read.  The used percent is what the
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
- It only warns: it refuses no mount and no write, and z/OS sees nothing
  new.  On a warning, free space (the space reclaim and the quarantine
  purge, 6.3) or extend the disk before it fills up.

#### 4.3.2 The folder on another machine (NAS)

A library's folder can be on a local disk or in a network folder (SMB or
NFS).  The server finds out when it starts; with `"storage": "network"` in
the library it also refuses to start if what it finds is a local disk, so
that a NAS that is not mounted never looks like an empty library.  The web and
the API do not take a value that would keep the server from starting: mount the
folder first.  A folder that is mounted when something enters it, and could not be,
is refused with `NOTHING IS MOUNTED ON ...`: look at whether the file server answers.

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
- When it starts it tries the folder in `etape-state` (create, append,
  rename) and does not start if anything fails.
- On Linux it does not start with mount options that can lose data or locks
  without an error, and names them: `soft`, `softerr`, `nolock`,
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
  anything more.
- What it had already given to the system before that silence: on NFS 4 the system
  drops it; in SMB it can still reach the folder, which is the other one's by then.

Never start a second server on the same folder, not even to try it: if the first
one has lost the lock at that moment, the second one takes its place.  For two
machines that take over from each other, `"ha"` (4.4).

**A start refused with `ANOTHER SERVER HOLDS`** says whose the folder is.  After the
network is cut, the file server can keep for a while the lock of the connection that
was cut, although its server is no longer there: on NFS 4, 90 seconds; in SMB,
between 11 and 27 minutes in our tests, and it can be up to 2 hours.  If that server ended in order, the start
knows it and serves.  If not, check that it no longer runs and start later, or
restart the file service of the NAS, which lets it go.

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
- Not `x-systemd.automount`: it is not tried with ETAPE, and the lines below, which
  wait for the NAS, need a normal mount.
- The kernel, in SMB: 6.17 or later, or a distribution's kernel that has the fix
  of September 2025 for renaming a file over another (`smb: client: fix data loss
  due to broken rename(2)`).  Without it, a file that is replaced while something
  reads it can be lost, and the server replaces its state files that way.  In
  December 2026 the 6.6 and 6.12 branches did not have it.  `uname -r` gives
  the version; the changelog of the kernel's package says what it has.

Then, `sudo systemctl daemon-reload` and `sudo mount /mnt/tapes`.  Each library has
its own folder inside (`sudo -u etape mkdir /mnt/tapes/LIB3490`) and, in the
configuration, `"tape_directory": "/mnt/tapes/LIB3490"` and `"storage": "network"`.

**On Linux, the service waits for the folder.**  The NAS can be back later than
this machine (after a power cut, for example), and a mount that fails is not
tried again by itself.  Run `sudo systemctl edit etape-server` and write these
lines.  `mnt-tapes.mount` is the mount of `/mnt/tapes`; for another folder,
`systemd-escape -p --suffix=mount FOLDER` gives the name.  If the folder has a
hyphen, that name has a `\x2d`: write it the same way in `After=`.

```
[Unit]
After=mnt-tapes.mount

[Service]
ExecStartPre=+/bin/sh -c 'until systemctl start /mnt/tapes; do sleep 15; done'
TimeoutStartSec=infinity
ReadWritePaths=/mnt/tapes
```

- Before each start of the server the folder is mounted.  If that fails, it is
  tried again every 15 seconds, as long as it takes, and then the server starts by
  itself.
- Meanwhile no library is served.  `systemctl status etape-server` says
  `activating (start-pre)`, and `journalctl -u 'mnt-tapes.mount'` says why.
  `systemctl stop etape-server` ends the wait.  To serve the others without the NAS,
  take its library out of the configuration, and these lines out of the service.
- When the machine is shut down, the server stops before the folder is unmounted.
- Do not put this folder in `RequiresMountsFor=` of the unit, which is for the
  disks of this machine: with the NAS away the service would not start, and
  nothing would try again.  If the whole data folder is in the network folder, take
  it out of that line with `sudo systemctl edit --full etape-server`.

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

A job that adds to a tape (`DISP=MOD`) makes the server copy first what the tape
had: with a slow folder and a tape of several GB it takes minutes.  z/OS gives up
a request that passes 60 s with no answer at all, so the server tells it that it
goes on while the copy moves, up to about seven minutes (the log says `goes
on`).  For larger tapes, a new file is better than extending the last one.

The server's stop waits 60 s for the units and 45 s for what
its services save as they close; if the folder still does not answer, it lets go the
libraries of the other folders, ends with exit status 1 and names what was left; the
next start checks their volumes.  Libraries are opened one after another: a
folder that does not answer at the start delays them all, and the start goes on by
itself when it answers.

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
same.  If the file server is not coming back, only a restart of the machine ends the process.  Before it, take
that library out of the configuration, and the lines that wait for its folder out
of the service: the others are then served.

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
not as `missing`, and while it lasts `recall-all` refuses.  With or without a
cloud, so do the ledgers of a stand-alone library's list (`ledgers_age`) and the
saved configuration (`GET /api/v1/config`, `age`); in `GET /api/v1/retained` the
volumes of that library are `LEDGER_UNREADABLE` until it answers.

**If it is the folder of the first library**, which also holds the users, the
administration journal and the audit trail, the tapes of the other libraries go
on, and so do `/health` and `/ready`, but not the administration.  With users
every other request is answered 503 within seconds, the sign-in too: nobody comes
in without being checked.  Without them, what is looked at goes on with the token,
and the changes, `/admin-log` and `/audit` are a 503.  Nothing has to be restarted:
it all goes on by itself when the folder answers.  To keep the administration when
the file server fails, put the first library on a local disk.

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

**Taking the cloud out, or going back to an earlier version of the server.**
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
tape data.  Today it has no encryption or authentication of its own: the
network protects it (**level 1**, available now).  **Level 2**, TLS with
z/OS AT-TLS, is **planned for after the beta**: what follows about it is
the design, and its server keys may change before they are published.

#### 4.5.1 Level 1: the network and the address list (available)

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
  that are not trusted; for a remote site, an encrypted network tunnel
  (the customer's) until level 2 is available.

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

#### 4.5.2 Level 2: TLS with AT-TLS (planned after the beta)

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

- `Jobname` is the job name of the STC.  TLS 1.2 is disabled by default
  in AT-TLS: the policy turns it on.  Without a cipher list, AT-TLS offers
  none.
- If the server certificate carries a DNS name,
  `HostReferenceIdDNS name` in `TTLSEnvironmentAdvancedParms` makes z/OS
  check the server name too.

**On the server (planned).**  Per system, in `systems`:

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
  step 6).  A system with TLS without them is a configuration error; the
  server warns 30 days before its certificate or that of a system
  expires.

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
  each system go in TLS and in clear text.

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

**Moving to TLS without interrupting the service.**
1. The certificates (RACF and the server) and the policy written, not
   loaded.
2. The server with the system in `optional` and its three files.
3. The policy in the Policy Agent (`F PAGENT,REFRESH`).  New connections
   are already encrypted.
4. With no jobs running, `F ETAPESRV,DEACTIVATE` and `F ETAPESRV,ACTIVATE`
   so that all the sessions are rebuilt in TLS.
5. `GET /api/v1/systems`: all the sessions of the system in TLS and with
   their certificate.
6. The system in `required`.  `Trace` back to 2.

**Renewing a z/OS certificate.**  The new one with `GENCERT` (another
label) and `CONNECT` to the key ring; in the policy, the new
`CertificateLabel` and `EnvironmentUserInstance` + 1; `F PAGENT,REFRESH`.
New connections use the new one and the open ones go on with the old one
until they close; to change them all, step 4 above.

**Going back.**  First the server to `optional`, then the rule out of the
policy (`F PAGENT,REFRESH`), then `off`.  Never remove the rule with the
server in `required`: every mount would end in error.

**Notes.**
- With two nodes (4.4) the certificates of both nodes are signed by a CA
  that is in the z/OS key ring, and the policy has a rule for each
  address.  A TLS failure does not cause a switch of node: it is a
  configuration error, not an outage.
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
| `ACTIVATE` | Reads ETAPECFG, installs what is needed, varies its units ONLINE and connects to the server; if active without a server, connects again | `ETAP010I`; no server `ETAP013E`; retry `ETAP575I`; already active `ETAP081W`; refused `ETAP082E`/`ETAP083E`, and with `ETAP250E` first a `DEACTIVATE` (9.7); P and S `ETAP576E` |
| `DEACTIVATE` | Ends the orphan I/O, varies its free units OFFLINE and uninstalls; refused with allocated units or with one z/OS does not let go offline (2.2).  Without ACTIVATE in the STC, removes the STARTIO hook that ETAPE left in place (2.2) if none of its units is allocated.  After an ACTIVATE that said `ETAP250E`, it finishes undoing it (`ETAP251I`, 9.7) | `ETAP011I`; `ETAP515W`/`ETAP516W`; `ETAP513W`/`ETAP749W`; repeat if `ETAP537W`; not active `ETAP084W`, or `ETAP096I` (hook removed) or `ETAP622W` (it stays) |
| `STATUS` | The summary: units and ranges, units by state, connection with the server and only the units with a problem (the first 32) | `ETAP020I` inactive / `ETAP021I` active (after it, `ETAP742W` with `EMULATOR=NO` on a machine that is not a 1090, 2.1; also with `DETAIL`), `ETAP556I`-`ETAP560I`, `ETAP057I`, `ETAP561I` at the end |
| `STATUS,UNIT=dddd` | The lines of that unit (recovery, mount, lease, progress) | those of `STATUS,DETAIL` for that unit and `ETAP561I`; `ETAP543W`/`ETAP492W` if the unit is not valid |
| `STATUS,DETAIL` | The full output of earlier versions (about 18 lines per unit: about 4,650 with 256), for support and for the tools | ends with `ETAP068I` |
| `FAIL,UNIT=dddd` | Ends with a permanent error the retained I/O of that unit (9.1, point 2; the lines `ETAP313I` and `ETAP319I` always say ERA 47, that of a 3480); the job ends with its I/O error | `ETAP314I`/`ETAP318I`; orphan ended `ETAP319I`; refused `ETAP321E`; no retained I/O `ETAP315W`; repeat if `ETAP320W`; not an ETAPE unit `ETAP492W` |
| `FAIL,UNIT=ALL` | The same on all units | `ETAP452I`; `ETAP453W`: some unit was busy or refused it, repeat; if it goes on, `FAIL,UNIT=dddd` of each unit in use says which |
| `RECOVER,UNIT=dddd` | Returns an isolated unit (PH02: `ETAP307W`, `ETAP454W`) to service (for `ETAP347W`, 9.4); with ETAPE active, also one that is offline, which it varies online (`ETAP752I` if it was not isolated), and one that still has the volume of a job that has gone: it first unloads it and returns it to the server | `ETAP450I`, preceded by `ETAP631I` if it unloaded a volume; the volume could not be unloaded `ETAP632E ... R=n` (1 z/OS did not post the unit not ready, 2 the server did not return it, or went 60 s with no answer and no progress (while it copies or reads back the tape, the command can take about 7 minutes), 3 the server failed less than 60 s ago: repeat later or do a cycle) and `ETAP272E R=4`; cleared but it could not vary it online `ETAP602W` (the next ACTIVATE does); still allocated or with IOS I/O `ETAP451E`; with ETAPE inactive `ETAP446I`, or `ETAP447E` if the unit is not offline and free; something still uses it `ETAP448E` (9.7); refused `ETAP272E R=n` (below) |
| `RECOVER,UNIT=ALL` | The same, one by one, for all the units in PH02 | `ETAP596I RECOVER nnn CLEARED nnn REFUSED nnn OFFLINE`; `STATUS` says which ones are still in PH02 (the first 32; with ETAPE inactive and more than 8, only how many).  With many units offline the manager waits meanwhile (one VARY per unit): better with no load |
| `RECOVER,READERS` | Takes out the ownerless readers a failure left in ETAPE's tables: the ones that make `DEACTIVATE` say `ETAP299W`/`ETAP292W` with no tape job running, or `ACTIVATE` say `ETAP582E`, `ETAP297E` or `ETAP104E` with `S=10` (9.7).  It proves it first: no ETAPE unit allocated, the entry closed and four seconds with nothing moving; with ETAPE active it takes its units offline and online again (a few seconds: better without load).  With nothing to take out it answers at once and touches nothing | `ETAP731I` (nothing to take out); `ETAP732W` per unit and `ETAP733W` the summary; not done `ETAP734E R=n` (below); readers left `ETAP735W` or `ETAP736W` (repeat with no tape in use); a unit that does not go offline `ETAP741W`; `ETAP737E`: go on with `DEACTIVATE` |
| `TRACE` | Dumps the trace ring | `ETAP100I`-`ETAP103I` |
| `TRACE,OCE=ON` / `OCE=OFF` | Diagnostic messages of the OCE exit at each OPEN, EOV and CLOSE (ACTIVATE turns them off) | `ETAP086I`/`ETAP087I` |
| `TRACE,PERF=ON` / `PERF=OFF` | Performance messages of the manager: each flush (`ETAP072I`), each read window (`ETAP079I`) and the counters every 256 events (`ETAP820I`-`ETAP831I`); ACTIVATE turns them off | `ETAP547I`/`ETAP548I`; ETAPE inactive `ETAP549W` |
| `EVENTS,UNIT=dddd` | Dumps the event ring of a unit (for support) | - |
| `SERVER` | The two server addresses, the one new connections take, the automatic switches since the ACTIVATE and the store identity | `ETAP616I SERVER PRIMARY a.b.c.d:p BACKUP e.f.g.h:q` (or `NONE`), `ETAP617I SERVER IN USE PRIMARY\|BACKUP SWITCHES nnnnn STORE` (32 hexadecimal digits or `NOT SEEN`); ETAPE inactive `ETAP619W` |
| `SERVER,PRIMARY` / `SERVER,BACKUP` | New connections to `SERVERIP` or to `SERVERIP2` (the open ones stay on their line); it does not count as a switch | `ETAP614I SERVER PRIMARY\|BACKUP a.b.c.d:p FOR NEW CONNECTIONS`; `BACKUP` without `SERVERIP2`: `ETAP615W` and nothing changes; ETAPE inactive `ETAP619W` |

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
is not `STATUS`); one that does not exist: `ETAP080W UNKNOWN COMMAND`.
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
go; if it never does, `C ETAPESRV`, `S ETAPESRV` and `RECOVER,READERS` in
the new STC, which varies no unit).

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
or the STC was not active, the job `SCRDELTA` resends the volumes
returned to scratch in the last 3 days (`ETAP464I`; `ETAP465W` if
ETAPESRV is not there).  Run it daily; if it only runs after each EXPROC,
start it at least 10 minutes after the EXPROC ends.  The server does not
mark a volume written less than 10 minutes before its notification: it
stays PRIVATE until the next run, and only a run in the next 3 days sends
it again.  `SCRFULL` does the same with no window (after adding volumes
with `RMM AV`, which gives no notification: until then the server counts
them as UNKNOWN).  Do not run the two at the same time: they use the same
RMM extract.

### 6.3 Space reclaim and quarantine

With `scratch_reclaim`, the server moves to `quarantine/` the image of a
volume that has been in scratch for `grace_hours` and leaves in its place
an empty image with the labels of the first file (RMM checks them when it
mounts it: EDG4026I).  What is in quarantine is deleted after
`quarantine_days` (the original that going back puts aside, 6.5, counted
from its end; never before it ends).  The `-release` folders (what a
release puts aside, 6.5) are not purged: delete them by hand when they are
no longer needed.  Each step is recorded in its journals (4.3).  While a
volume is being moved, a mount of that volume waits.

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
future`).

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
```

The tool takes the key from `--token-file`, or from the state folder of
the primary library of the server's configuration (`--config FILE` or
`ETAPE_CONFIG`; the guided install leaves the `etape-tools` user's key
there).  With neither it says so and ends with 2.

**Returning to scratch from the web** (the library's page, with the
permission to return to scratch): the web asks to type the VOLSER of a
PRIVATE or UNKNOWN volume, because it may hold data.  First, uncatalog on
z/OS the data sets on that tape (for example IDCAMS `DELETE dsn
NOSCRATCH`): the catalog would still point at an empty tape.  The image
goes to quarantine (the library's `quarantine` folder) and is deleted
after the `quarantine_days` of `scratch_reclaim` (4.2); without
`scratch_reclaim` (the guided install does not set it) it stays there
until it is deleted by hand: watch the disk space (4.3.1).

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
`GET /api/v1/retained` gives the journal (`ledger`) of each one: the
state, the digest (`digest`) that names that state and what can be done
(`action`).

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
buttons, with the permission to replace: **Go back**, when the server
offers it (`rollback` in its `ledger`: writes were cut; it shows what is
lost, asks to confirm that the job that was writing has ended and to accept
the files that come back, if any, and the VOLSER must be typed);
**Release**, when the server
proposes it (`action` `release`; when there are uncommitted writes, the
web asks to confirm that the job that was writing has ended, which is
`discard_uncommitted`, and, if files that job was writing over would come
back, shows them and asks you to accept it or to replace the volume);
**Replace**, in a stand-alone library, for a `DIRTY`, a `RECOVERY` or a
`REJECTED` one (the VOLSER must be typed), and, in an RMM one, **Replace with
RMM** (a `RECOVERY` or a `REJECTED` one; the VOLSER must be typed) and
**Cancel the order**, while it can be done.  The RMM commands left to give
after one of these orders are shown at the end, to be copied, with what to
look at first.  A link opens the audit trail of that volume.

**Check the image** (a library's list of volumes, with the
`volume.verify` permission; `POST
/api/v1/libraries/LIB/volumes/VOLSER/verify`): the server reads the whole
image and compares it with the committed fingerprint of its journal.
`ok`: they match.  `mismatch`: they do not; it is recorded in the log and
in `etape-state/.etape-scrub-mismatch.jsonl`, and the next mount refuses
it (the volume is retained, as a damaged image).  `skipped`: it is not
read (mounted, no journal because it was never mounted, not `CLEAN`, or
changed while it was read).  It changes neither the image nor the
journal.

**The periodic check** (`image_scrub`, 4.2; off when absent) does that
same check by itself, without anyone asking: one thread for all the
libraries reads, one by one, the images whose journal is `CLEAN`, the one
checked longest ago first, at no more than `mb_per_second`, and comes
back to each one after `days` days.  It skips a volume that is mounted,
retained or taken by another operation of the server, and discards the
reading if the image changes while it is read.  An image that does not
match is recorded in the log (`ETAPE image scrub: ... does not match its
committed evidence`), in `etape-state/.etape-scrub-mismatch.jsonl` and as
an `image_scrub_mismatch` event on the standard output, and the next
mount refuses it.  What has been checked is kept in
`etape-state/.etape-scrub.json`: a restart goes on where it was.  It
never changes an image or a journal.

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
  Overview, Libraries (and the detail of each one with its volumes),
  Units, Retained, Audit, Changes (the administration journal),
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
- `GET /api/v1/status` says, besides the state of the libraries, the
  sessions and the disk: `listener`, where ETP2 listens (`host`, `port`
  and `loopback_only`, true when it listens only on the loopback and z/OS
  can never connect; `null` before it listens); in `systems`, each
  system's `addresses`; `restart_commands`, this installation's restart
  commands (`service`, 4.2; `[]` without them); `scratch_supply`, the
  low-scratch warning (6.4); and `store_id`, the identity of this
  server's store: the same 32 hexadecimal digits z/OS says in `ETAP617I
  ... STORE` (`F ETAPESRV,SERVER`, 5), to check that the STC talks to
  this store and not to another one.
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
  listens, the libraries are open and, with `ha`, this node holds the
  epoch HELD, its write permit alive and no drain) and otherwise 503
  `{"status": "not ready", "reasons": [...]}`.  A load balancer or an
  orchestrator sends traffic by `/ready` and restarts by `/health`: a
  standby node is alive but not ready.  The API of a high-availability
  node (`--ha-port`) also answers `/api/v1/ready`, 200 only on the node
  that serves.  `python tools/etape_health.py` (or `--ready`) asks them and
  ends with 0 or 1; the Docker image uses it as its HEALTHCHECK.
- The interface uses Carbon, IBM's design system: "Carbon is IBM's
  enterprise-ready, open-source design system, shaped by the IBM Design
  Language" (carbondesignsystem.com; Apache 2.0 license).  It is the
  visual language of the IBM Z tools, designed for enterprise
  applications, and the professional look we want for the product.
  Using Carbon does not mean that ETAPE is an IBM product or that IBM
  endorses it.

### 7.2 Authentication modes

- **Token** (while there are no users): the API asks for `Bearer` with the
  contents of `.etape-api-token`, and that token has all the permissions.
  Only for a local installation used by one person.  On Windows the file has
  the access of its folder: who can read it, in `INSTALL.en.md`, 5.3.
- **Users** (from the first one): each person signs in with their user
  and password (12 characters minimum); the session expires after 30
  minutes without the user's activity or after 12 hours; 5 failed
  attempts in a row from one address lock the user from there for 15
  minutes (the running server keeps it), and 50 from anywhere, from every
  address, for 5 minutes; "Unlock" in Users lifts both.  The tools use
  **service keys**.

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

### 7.3 Roles

| Role | Can |
|---|---|
| `consulta` (Viewer in the web) | See everything except the audit trail and the change log |
| `operador` (Operator) | See, read the audit trail, return volumes to scratch (stand-alone), approve replacements, take back, release and replace retained volumes (6.5), verify an image and order the copies of the cloud (4.3.3) |
| `admin-librerias` (Library administrator) | See, audit trail and change log, add volumes, create, modify and delete libraries, verify an image and order the copies of the cloud (4.3.3) |
| `admin-seguridad` (Security administrator) | See, change log, manage users and registered servers (touches no tape: to work with tapes, another user with `operador` and `admin-librerias`) |
| `auditor` (Auditor) | See, audit trail and change log and verify an image |

When a user lacks a permission, the web says which role that action
needs; the API refuses the request (403) even when it is sent by hand.

### 7.4 Users

They are managed on the server machine with `tools/etape_users.py`, which
works on the users file (it is also the emergency access; the configuration, `--config FILE` or the variable `ETAPE_CONFIG`; `--role` is repeated to give several roles and `--password-stdin`
reads the password from standard input):

```
python tools/etape_users.py --config FILE add NAME --role admin-seguridad   the first one: asks for the password twice
python tools/etape_users.py --config FILE key NAME --file <token file>     service key for the tools
python tools/etape_users.py --config FILE list | roles | passwd | disable | enable | unlock | revoke-keys
```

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
  token file.  The web tags it "Server tools" and warns before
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
  scripts'); a new password set by the `admin-seguridad` user (Users)
  does, because someone else may know it.
- The list says when it was made, its last use and when it ends;
  **Revoke** cancels it at once.
- Making and revoking are recorded in the administration journal (without
  the key).

A script sends it with every request: `Authorization: Bearer <the key>`.
The API: `GET /api/v1/me/keys`, `POST /api/v1/me/keys` (`{"name", "days",
"password"}`; a wrong password, 403)
and `DELETE /api/v1/me/keys/{id}`.  The `admin-seguridad` user can revoke
all of a user's keys (Users, Revoke the keys).  The keys of
`etape_users.py key` do not end: they are for the server's own tools.

A login refused for too many attempts (423 for the user, 429 for the
address) says in the `Retry-After` header how many seconds to wait; a 423
says in `lock` which: `address` (locked from that address) or `user`
(from every address).  `GET /api/v1/users` gives for each user `locked`,
`lock` and `locked_addresses`, and `PATCH /api/v1/users/NAME {"unlock":
true}` (Unlock in Users) lifts both.  The command `etape_users.py unlock`
on the server machine lifts only the one for every address: the running
server keeps the one of an address.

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
A tape that leaves the disk (4.3.3) is recorded before it leaves.  If it is of
another library and the folder of the first one does not answer in 15 seconds,
or gives an error, that line is in the `etape-state/admin` of the tape's library, and the log says so; the web and the
API only show the journal of the first one.  With users, a request refused before
knowing who it is (no credential, a wrong or expired credential, a failed
sign-in) is recorded once per client and minute, and the rest are counted
in one line per minute (`(refused requests)`, with the clients, the
states and the users tried): a scanner or a tab with an expired
session no longer fills the tape disk.

## 8. Audit trail and logs

- **Server log** (standard error): one line per event of each session.
  The mount lines:
  - `ETP2 MNTS device=0802 mount=2 volume=ET9038 mode=W status=0 ...
    job=... jobid=... user=...`: the mount and its result (status 0 good;
    1 in use; 2 does not exist; 3 read only; 4 RECOVERY REQUIRED; 5
    invalid request).
  - `ETP2 MOUNT device=0802 ... open=OUTPUT job=... step=... dsn=...
    file=1`: the job, the step and the file that asked for the mount.
  - `ETP2 AUDT ...`: each audit record received.
- **Audit journal** (`audit/etape-audit-YYYYMM.jsonl` of the primary
  library): for each file opened and closed on an ETAPE unit, the job,
  JOBID, user, step, DSN, file number, volume, mode and, at close, the
  blocks or the ABEND.  Append only, each line chained with SHA-256 to the
  previous one.  To check the chain and query it, from
  `python_server`:
  `python per_drive_audit.py verify tapes` ("N records, chain OK") and
  `python per_drive_audit.py show [--job J] [--volume V] tapes`; also the
  Audit screen.  If the server does not collect the records in time, the
  journal receives a GAP with the lost ones, never a silent hole.
- **Administration journal**: 7.6.
- **Diagnostic events**: `--diagnostic-events` (4.1), for support.
- **The log in a file**, rotated: `--log-file` (4.1).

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
| `config.json` | The configuration file with everything that looks like a secret (token, password, key, credential) replaced by `<redacted>`; the path of a key file stays, never its contents.  Of `fence_command`, only the program. |
| `api/*.json` | `health` and `ready` and, with the token, `status`, `libraries`, `devices`, `retained` and `cloud` (the endpoint and the bucket, never the credentials). |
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

## 9. Recovery without IPL

ETAPE is designed so that **no tape error needs an IPL**: a job stuck on
a unit can always be ended and the unit serves again.  When in doubt,
ETAPE ends the I/O with an error (the job ends badly) rather than lose
it; it never repeats uncertain writes.

### 9.1 A job stuck on a unit

In order:

1. **CANCEL the job** (`C name`): it ends in seconds (S222) and the unit
   is free and reused.  ETAPE ends by itself, in ~1 minute, an I/O that no
   longer has an owner (`ETAP325W ORPHAN I/O ENDED`).  If `ETAP750W UNIT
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
that is waiting for its mount meanwhile is handled as in 2.3 (cancel it
or `FAIL,UNIT=`).

### 9.4 The STC dies or cannot be stopped

- Orderly stop with retained I/O: `F ETAPESRV,FAIL,UNIT=ALL`, then
  `DEACTIVATE` and `P`.
- If ETAPESRV dies anyway (CANCEL, ABEND): `S ETAPESRV` and
  `F ETAPESRV,ACTIVATE`, with the OCE exits as they are (they are not
  reloaded before it, nor with ETAPE active: `INSTALL.en.md`, 7, "Keep the
  previous library").  The new STC reclaims the previous one and frees
  the jobs that were waiting.  A unit that it cannot prove is isolated
  (`ETAP307W`/`ETAP308I`, or `ETAP454W DEAD INSTANCE ABANDONED`): it comes
  back with `F ETAPESRV,RECOVER,UNIT=dddd` (or all of them with
  `RECOVER,UNIT=ALL`) when z/OS has it free (`ETAP450I`; `ETAP451E`:
  still allocated, wait or cancel the job).  With ETAPE active it also
  works for a unit that is offline: the RECOVER varies it online (if
  the VARY cannot, `ETAP602W` and the next ACTIVATE varies it).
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
  Correct the cause and give `F ETAPESRV,ACTIVATE` again.  If the cause is
  in ETAPECFG, the STC holds the member: `P ETAPESRV` (it repeats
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
  `F ETAPESRV,DEACTIVATE`, if it answers `ETAP096I`) and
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
any tape unit; ETAPESRV does not do it.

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

## 10. Messages

`ETAPE_MESSAGES.md` is the complete catalog (generated from the sources).
The suffix: `ETAPnnnI` information, `W` warning, `E` error.

Almost all messages carry only routing code 11 (also `ETAP010I` and
`ETAP082E`): the console that should see them needs routing code 11.
Some of those that ask the operator for something about a unit (for example
`ETAP307W`, `ETAP553E`, `ETAP578E`) also carry 2; others, such as `ETAP550W`
and `ETAP746W`, carry only 11.
`ETAP441I` appears at each mount; `ETAP071I`, `ETAP094I`, `ETAP097I`,
`ETAP144I` and `ETAP158I`, only with `DEBUG=YES` (section 2).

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
attention:

- ACTIVATE refused: `ETAP082E`/`ETAP083E`, `ETAP333E` (not enough fixed ECSA
  for the channel core, about 3.1 MB), `ETAP565E` (z/OS release not
  supported), `ETAP716E` (a machine type other than 1090 with
  `EMULATOR=YES`, 2.1), `ETAP529E`/`ETAP530E`/`ETAP751E` (ETAPECFG), `ETAP104E`, `ETAP504E`,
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
- Server: `ETAP013E` (no connection: another ACTIVATE), `ETAP576E` (P and
  S), `ETAP577W` (the close of the connection did not complete),
  `ETAP310W`/`ETAP312E` (read waiting or not recovered), `ETAP226E` (the
  connection failed during a write or a positioning: every later I/O of
  the volume ends in error and the unit retires at unload).
- Units: `ETAP515W`/`ETAP516W` (DEACTIVATE with allocated units),
  `ETAP513W`/`ETAP749W` (DEACTIVATE with a unit z/OS does not let go offline:
  answer the `IEF238D` and repeat, 2.2), `ETAP750W` (an I/O with no owner that
  ETAPE has not been able to end yet, 9.1),
  `ETAP307W`/`ETAP454W` (isolated units), `ETAP347W`/`ETAP488I`/`ETAP538E`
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
  STARTIO table is not usable (once per unit while it is the same table);
  the unit is isolated (PH02).  `ETAP579E STARTIO TABLE INVALID - RESTART
  ETAPESRV`: that table is not valid: `C ETAPESRV`,
  `S ETAPESRV` and `F ETAPESRV,ACTIVATE`; the successor replaces it with a
  new one (`ETAP595W`), without IPL, and the units are left in PH02:
  `RECOVER,UNIT=ALL`.
- `ETAP599W nnn UNITS IN PH02 - F ETAPESRV,RECOVER,UNIT=ALL` (or, with
  ETAPE inactive, `RECOVER,UNIT=ALL, ACTIVATE`): with more than 8 units in
  PH02, a summary instead of the three lines per unit (`ETAP307W` and
  `ETAP308I`).  With ETAPE active, `STATUS` names the first 32 units with a
  problem (`ETAP559I`, `P` for PH02) and `STATUS,UNIT=dddd` answers for any
  one (`ETAP307W`); with ETAPE inactive there is only the number.  No list
  is needed: the order does them all.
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
- `ETAP592E UNIT dddd HELO REFUSED ST=n text`: the server refused the
  session of that unit (the text is the server's); at an ACTIVATE, before
  an `ETAP013E`; after it, at the reconnections, at most one a minute (a
  `DEVICE IN USE`, state 1, is not reported: it resolves by itself).  With
  `SYSTEM IDENTITY REQUIRED`, `INVALID SYSTEM IDENTITY` or `UNKNOWN SYSTEM
  name`, the server names systems and does not accept this one: correct
  `SYSTEM=` (or the server configuration) and another ACTIVATE.  With
  `CAPABILITY WORD REQUIRED`, the STC is of a level before the server's:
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
- Scratch: `ETAP553E` (RMM has no scratch for the library), `ETAP554E`
  (candidate refused by RMM), `ETAP522E` (no stand-alone scratch),
  `ETAP564E` (the search in RMM did not complete: the RC and the reason
  of EDGXCI, IBM tables), `ETAP465W` (scratch notifications not sent).
- CSA: `ETAP573W` (more than 1 MB of pass-through blocks: plan an IPL;
  INSTALL.en.md, 2.1).

## 11. Product version

ETAPE is numbered 0.MINOR.PATCH (today **0.1.6**, fixes and small
improvements of the public beta).  A change of the product is a new
version: MINOR goes up when the behavior changes, and PATCH with fixes or
small improvements that do not change the configuration, the tapes or the
protocol; 1.0.0 will come when the product meets its
stability criteria.  A single
source, the file `VERSION`: the STC says it when
it starts (`ETAP001I ETAPE 0.1.6 STARTED`), at ACTIVATE and DEACTIVATE
(`ETAP010I`, `ETAP011I`) and when it ends (`ETAP099I`); the server when it
starts (`"product"` in its listening line) and the API in
`GET /api/v1/status` (`product`), which the web shows on the Overview
screen.  It is not the version of the ETP2 protocol (`protocol`, 2), which
is that of the contract between z/OS and the server.
