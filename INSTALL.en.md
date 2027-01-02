# Emuframe Tape Server (ETAPE): installation

How to install ETAPE on z/OS 3.1 or 3.2 and on the tape server machine,
how to update it (section 7) and how to back it up and restore it
(section 8).  The z/OS part is published only as a binary: a load library in a TSO
TRANSMIT (XMIT) file of each release.  Configuration and daily operation
are in `ETAPE_ADMIN_GUIDE.en.md`; what ETAPE uses from z/OS, why and with
which safeguards, in `ETAPE_ZOS_INTERFACES.en.md`; the known limits of the
beta, in `ETAPE_BETA_LIMITS.en.md`; the messages, in `ETAPE_MESSAGES.md`.
In the data set names, `hlq` is the installation's high-level qualifier;
the sample files use `HLQ.ETAPE.*`: change `HLQ` to the installation's
(the installer's default is `SYS2`).

> **Notice.**  ETAPE is a laboratory project, for research and learning,
> not an enterprise or commercial product.  It is provided **"AS IS"**,
> without warranty and **without support of any kind**.  The z/OS part
> runs authorized, in storage key 0 and in the I/O path of the system,
> and by default it activates only on IBM Z Development and Test
> Environment or an equivalent environment that z/OS identifies as
> machine type 1090.  Whoever installs and uses it assumes
> the entire risk and responsibility: testing it first on an isolated
> test system, their backups and the systems they put it on.  Emuframe
> is not responsible for any malfunction or for any damage or harm its
> installation or use may cause (loss of data, of availability or of any
> other kind), including with `EMULATOR=NO`, which is not supported in
> the beta.  The full terms are in `LICENSE` (sections 7 to 9).

Spanish (the reference text): `INSTALL.md`.

Tested on IBM Z Development and Test Environment.

## Quick install

To start with the least: one stand-alone library and the tape server as a
service on Linux or Windows.  Stand-alone means no SMS library and no OAM:
the server is the catalog of its volumes.  z/OS still needs an esoteric
for its units that the SMS ACS routines leave without a storage class
and, with DFSMSrmm, a rule that ignores its volumes (section 2.1).
`tools/etape_setup.py` installs the server and writes the z/OS part; what
it does, and how to do it by hand, is in sections 2 to 6.

1. On the server machine, with Python 3.11 or later (on Windows,
   installed for all users), copy the repository (on Linux, for example,
   to `/opt/etape`) and, as root or in a PowerShell run as an
   administrator, from that folder (on Linux the command is usually
   `python3`):

   ```
   python tools/etape_setup.py
   ```

   It asks only what it needs, each with its default (Enter takes it):
   the kind of library (`standalone`), the drive type (3490E), the unit
   range (0D00-0D0F), the z/OS esoteric of those units (`ETAPESA`: the
   jobs' `UNIT=`), the library's name (LIBSA), the first volume and how
   many (SE0000 and 50), the cartridge capacity (IBM's), the data folder
   (`/srv/etape`; on Windows `%ProgramData%\ETAPE`), the address z/OS uses
   to reach this machine (its own) and its port (3490), the name of the
   z/OS system (its `SYSNAME`, for example SYSA; no default) and the IPv4
   addresses or networks z/OS connects from (with commas), the z/OS names
   (`SYS2.ETAPE.*`, `SYS1.PROCLIB` and `SYS1.PARMLIB`), the administrator
   user, with its password twice, and whether it also makes a user to work
   with tapes (yes by default: `operator`, or `operador` in a Spanish
   installation, with the roles `operador` and `admin-librerias`, and its
   password twice; that user changes it at the first sign-in).
   And three things that protect the tapes from the first
   day: whether every tape in the disk is checked again every 30 days (yes;
   at 20 MB a second at most), after how many days **the server deletes**
   what it puts in quarantine, the images of the tapes that were replaced or
   returned to scratch (30; never less than 7; 0, it never deletes and the
   disk is looked after by hand), and where to send the alerts (blank:
   nowhere, and the web shows them).  All three are in the configuration
   and can be changed later (`ETAPE_ADMIN_GUIDE.en.md`, 4.2, 6.3, 6.5 and
   8.3).  `--dry-run` shows what it would do without writing anything.
2. The installer makes the data folder with the configuration
   (`ETAPE_ADMIN_GUIDE.en.md`, 4.2), the scratch volumes and the users:
   the administrator (`admin-seguridad`: manages users and touches no
   tape), the operations user when asked for (`operador` and
   `admin-librerias`: the one who works in the web with the libraries and
   the tapes) and the tools' user, `etape-tools` (`operador` and
   `admin-librerias`, no password in use: it enters only with its service
   key, in the token file, `ETAPE_ADMIN_GUIDE.en.md`, 7.4; do not
   deactivate it nor revoke its key: the server's tools would stop
   working).  It writes the z/OS files in the `zos` folder of the data
   (below); it installs the service (5.1 or 5.3), keeps in the
   configuration the command that restarts it (`service.restart`: the web
   gives it when a change is applied), starts it and waits until it is
   ready (`/api/v1/ready`).  Without root or administrator rights it gives
   the commands to do it by hand.  It never changes an existing
   installation.  The summary at the end gives the web, the users, the
   SSH tunnel command to open the web from another machine (point 7) and
   the service's restart command.

   The configuration names that z/OS system (`systems`, and `SYSTEM=` in
   the ETAPECFG it writes) and, with its addresses, refuses a connection
   from any other (`ETAPE_ADMIN_GUIDE.en.md`, 4.5.1).  On Windows, with the
   service, the firewall rule for the ETP2 port lets in only those
   addresses; the plan shown before anything is done lists it.  On Linux,
   and on Windows without the service, the administrator makes the rule:
   `NEXT_STEPS.txt` (part B) has the firewalld, ufw and netsh commands
   already filled in with the port and those addresses (section 2.2).
   ETP2 has no authentication of its own: **with no address, any machine
   that reaches the port can mount, read, write and scratch the tapes**;
   the installer says so, and then makes no firewall rule.

   The files of `zos`, in ASCII (send them to z/OS in text mode):

   | File | What it is |
   |---|---|
   | `ETAPEINS.jcl` | The installation job: it receives the library and writes ETAPECFG, the ETAPESRV procedure and the PROGxx member |
   | `ETAPECFG.txt` | The ETAPECFG that job writes, to read it first |
   | `PROGET.txt` | The PROGxx member that job writes (APF and the exits) |
   | `NEXT_STEPS.txt` | What is left, in the installation's language: the z/OS work before the job (A), this machine's firewall (B), the job and what follows (C), where to look for the messages (D), what to do when z/OS does not connect (E), the first test (F) and the web from another machine (G) |
   | `HCD_EXAMPLE.txt` | The HCD statements of its units: one control unit per unit, the units and the esoteric (section 2.1) |
   | `DEVMAP_EXAMPLE.txt` | The lines of the device map of IBM Z Development and Test Environment for those units: their subchannel |
   | `ETAPTEST.jcl` | The first job: it writes and reads one scratch tape of each library on its esoteric (section 6) |
3. On z/OS, before the job, what the installer lists at the end and does
   not do (`NEXT_STEPS.txt`, A): the units in the IODF (section 2.1,
   `HCD_EXAMPLE.txt`) and, on IBM Z Development and Test Environment, in
   its device map (`DEVMAP_EXAMPLE.txt`); the esoteric without a storage
   class in the SMS ACS routines; and DFSMSrmm ignoring the volumes
   (`OPENRULE VOLUME(SE*) TYPE(NORMM) OUTPUT(IGNORE)` in EDGRMMxx, which
   takes effect with `F DFRMM,M=xx`).  **New units usually need an IPL
   with the new IODF** (on IBM Z Development and Test Environment, also a
   restart of the environment with the new device map): it is the longest
   step of the installation, start it on the first day.
4. Upload `etape-zos-0.1.10.xmit` in binary to `SYS2.ETAPE.XMIT` (section 3)
   and submit `ETAPEINS.jcl`, from the `zos` folder of the data: it
   receives the library and writes ETAPECFG, the ETAPESRV procedure and
   the PROGET member (APF and the exits).  Every step, RC 0.  It is for a
   first installation: with an ETAPESRV running (a second run), first
   `F ETAPESRV,DEACTIVATE` and `P ETAPESRV` (the STC holds
   `SYS2.ETAPE.CONFIG`); RECEIVE makes a new library, and a new version
   goes into a new library (section 7).
5. `SET PROG=ET` (the first time z/OS says that `IFG019VM` is not on
   OCE_FILESTART nor on OCE_FILEEND, and with an RMM library that
   `ETAPUX20` is not on EDG_EXIT200: those are the DELETE lines that make
   the member repeatable; it is normal), `S ETAPESRV` (`ETAP005I`) and
   `F ETAPESRV,ACTIVATE` (`ETAP014I` and, the last one, `ETAP010I`).
   Almost every ETAPE message goes only to routing code 11: read them in
   SYSLOG or OPERLOG (the SDSF LOG).  If the ACTIVATE fails or z/OS does
   not connect, the table of section 6.1 (`NEXT_STEPS.txt`, E).
6. The first job: `ETAPTEST.jcl`, from the same folder (section 6), with
   every step RC 0.
7. The web's Getting started page (`http://127.0.0.1:3495/ui/`, with the
   administrator user or the operations user) checks the rest.  The web
   listens only on the server machine.  From the administrator's PC (a
   Linux server seldom has a browser), through an SSH tunnel, which the
   installer's summary and `NEXT_STEPS.txt` give already filled in:

   ```
   ssh -L 3495:127.0.0.1:3495 user@server
   ```

   and, in that PC's browser, `http://127.0.0.1:3495/ui/` while the tunnel
   is open.  Opening the web to the network, with TLS, on the installed
   service: section 5.1 (Windows, 5.3).

A library of SMS and DFSMSrmm: answer `library` to the mode; the installer
asks for its LIBRARY-ID, its scratch pools, its MEDIANAME and its esoteric
(`ETAPESMS`) and lists what z/OS needs for it (section 2.1).  After the
first ACTIVATE, the jobs `SCRDALOC` (once) and `SCRFULL` tell the server
which of its volumes are scratch (`NEXT_STEPS.txt`, C; section 4, point 4).
Its range is 32 units at most, those of one MTL (IEA437I): with more,
several libraries.

### Without questions

`python tools/etape_setup.py --answers ANSWERS.json` takes every answer
from a JSON file and asks nothing; a missing one is an error that names
it.  The passwords are never in that file: in another one, named in
`password_file` (of `admin` and of `operator`), or on the standard input
with `--password-stdin` (the administrator's on the first line and, with
`operator`, its own on the second).  Neither the plan, the summary nor the
answers record shows them.
`--no-service` does not install the service.  `--lang es` or `--lang en`
chooses the language of the questions, of the messages and of
`NEXT_STEPS.txt` (it wins over the file's `language`; without either, the
system's).  The example is `deploy/setup-answers.example.json`; the answers of each installation
(without the password, nor a webhook for the alerts whose address has a path,
which may be a secret) stay in `setup-answers.json` of its data folder,
to repeat it on another machine (a data folder that already has one is
refused: the record is never written over).

| Key | What it is |
|---|---|
| `language` | `es` or `en` (optional; else the system's language) |
| `data_folder` | The data folder: the configuration `etape.json`, a folder per library, `logs` and `zos` |
| `port` | The ETP2 port, the `SERVERPORT` of ETAPECFG (3490) |
| `api_port` | The API's and the web's, on 127.0.0.1 (optional, 3495) |
| `service` | `true`: install and start the service when the machine allows it (and, once it is installed, keep its restart command in the configuration, `service.restart`) |
| `firewall` | Windows, with the service: a firewall rule that lets in the ETP2 port only from `zos.addresses` (optional: by default `true` with addresses, `false` without; `true` without addresses opens it to any address).  A rule of that name that is there already is not changed (the installer says to check it) |
| `libraries` | 1 to 8 libraries, up to 256 units among them all.  Each: `name`, `mode` (`standalone` or `library`), `drive_type` (`3480`, `3490E` or `3590`), `units` (`LLLL-HHHH`, never 0600; in `library`, 32 units at most), `esoteric` (optional: the z/OS esoteric of its units, 1-8 of A-Z 0-9 @ # $ with a letter or @ # $ first, a different one in each library; by default `ETAPESA` in stand-alone and `ETAPESMS` in `library`, and `ETAPESA2`, `ETAPESM2`... in the next ones), `first_volume` and `volumes` (the first VOLSER and how many), `media` (optional: `CST` or `ECCST` on 3490E, `HPCT` or `EHPCT` on 3590) and `capacity_mb` (`null`: IBM's; 0: no limit).  In `library`, also `library_id` (its MTL's), `scrpool` (1 to 4 storage groups, with commas) and `medianame` |
| `admin` | `name`, the first user (not `etape-tools`, the tools' own); `roles` (optional, with `admin-seguridad`); `password_file`, the file with its password on the first line |
| `operator` | Optional (without it, none is made): the user to work with tapes.  `name` (other than `admin`'s and `etape-tools`); `roles` (optional: `operador` and `admin-librerias`); `password_file`, the file with its password on the first line |
| `image_scrub` | Optional (without it, or `null`: off): the periodic check of the tapes, `{"days": 30, "mb_per_second": 20}`, as in the server's configuration (`ETAPE_ADMIN_GUIDE.en.md`, 4.2 and 6.5) |
| `quarantine_days` | Optional (without it, `null` or 0: the server never deletes it): the days, 7 or more, after which the server **deletes** what it put in quarantine.  It is the `quarantine_days` of the configuration's `scratch_reclaim`, which also takes less than 7 |
| `alerts` | Optional (without it, or `null`: sent nowhere): where the alerts go, as in the server's configuration: `{"destinations": [{"name": "operations", "type": "webhook", "secrets_file": "alerts.json"}]}` (`ETAPE_ADMIN_GUIDE.en.md`, 8.3).  An address with a secret goes in that file, never here |
| `zos` | `hlq` (the data sets `hlq.ETAPE.*`), `proclib`, `parmlib`, `prog_suffix` (optional, `ET`: the member PROGET), `loadlib_volume` (blank: SMS), `server_ip` (`auto`: this machine's address), `sysname` (the z/OS system's name, its `SYSNAME`: the server's `systems` and `SYSTEM=` of ETAPECFG), `addresses` (the IPv4 addresses or networks z/OS connects from, a list such as `["192.0.2.21"]`; `[]`: any machine, with a warning) and `jobcard` (optional: the lines of the JOB card, never with `PASSWORD=`: it goes into `ETAPTEST.jcl`, which the web shows to every user, and the installer refuses it) |

Exit status: 0 done; 1 refused or failed (one line says why); 2 an answer
missing or not valid.

## 1. Pieces

| Piece | Where it is published | Destination |
|---|---|---|
| z/OS load library (the four modules below) | `etape-zos-0.1.10.xmit`, in the version's GitHub release | `hlq.ETAPE.LOADLIB`, APF-authorized |
| STC procedure | `ETAPESRV_PROC.jcl` | a PROCLIB, member `ETAPESRV` |
| Configuration (commented sample) | `ETAPECFG.cfg` | `hlq.ETAPE.CONFIG(ETAPECFG)` |
| Scratch jobs | `EXPROC.jcl`, `SCRDELTA.jcl`, `SCRDALOC.jcl`, `SCRFULL.jcl` | `hlq.ETAPE.JCL` |
| Tape server | `python_server/` (Python files, only the standard library of Python 3.11 or later) | outside z/OS |
| Administration web | `web/dist` (already built) | outside z/OS (the server serves it) |
| Operator tools | `tools/etape_users.py`, `tools/etape_standalone.py`, `tools/etape_health.py` (health probe), `tools/etape_diag.py` (diagnostic bundle), `tools/etape_storage.py` (tries a folder before it holds tapes), `tools/etape_cloud.py` (the copies in the cloud), `tools/etape_drain.py` (restarts the server without failing a job), `tools/etape_journals.py` (the old months of the journals), `tools/etape_backup.py` (the backup, section 8) | the server machine |
| Installer | `tools/etape_setup.py` (with `tools/etape_zosgen.py`, the z/OS part) and `deploy/setup-answers.example.json` | the server machine (Quick install) |
| MCP server, for an AI assistant (optional) | `tools/etape_mcp.py` | the PC of whoever uses the assistant (`ETAPE_ADMIN_GUIDE.en.md`, 7.8) |
| Description of the API (OpenAPI 3.1) | `docs/etape-openapi.json` | whoever writes a program that calls it (`ETAPE_ADMIN_GUIDE.en.md`, 7.7) |
| Container | `docker/Dockerfile` | Docker (section 5.2) |
| Service | `deploy/systemd/etape-server.service`, `deploy/windows/` | Linux with systemd (5.1) or Windows (5.3) |

The four modules of the XMIT, in a PDS load library (RECFM=U):

| Module | Attributes | What it is |
|---|---|---|
| `ETAPESRV` | AC 1 | The started task |
| `IFG019VM` | RENT, REUS, AC 1 | The OCE exit (VOLUMEMOUNT, FILESTART, FILEEND) |
| `ETAPUX20` | RENT, REUS | The DFSMSrmm exit `EDG_EXIT200` |
| `ETAPSCRD` | AC 1 | The program of the scratch jobs (the last step of `SCRDELTA` and `SCRFULL`) |

The public repository has no HLASM sources and no build JCL: the z/OS
part is only the XMIT of each release.

## 2. Requirements

### 2.1 z/OS

- **z/OS 3.1 or 3.2.**  The ACTIVATE checks the release (ECVTPSEQ) and on
  any other one, a new mod level included, it refuses to start
  (`ETAP565E`), without touching anything in IOS; there is no way to
  bypass it (`ETAPE_ZOS_INTERFACES.en.md`, 3.1).  3.2 is validated by its
  macros and its fields (`ETAPE_ZOS_INTERFACES.en.md`, 3.2 and 3.3) and
  on a z/OS 3.2 system, where the 3.2 regression set (7 jobs) passes, and
  so does the recovery without IPL of stuck jobs (CANCEL, `FAIL,UNIT=`,
  DEACTIVATE with allocated units and the reuse of the units).
- **Machine type 1090 (the beta), by default.**  The beta's binary
  activates only on IBM Z Development and Test Environment or an
  equivalent environment that z/OS identifies as type 1090: the ACTIVATE
  asks z/OS's `CSRSI` service for the machine type and on any other one
  it says `ETAP716E MACHINE TYPE tttt NOT ALLOWED FOR THIS BUILD -
  ACTIVATE REJECTED`, without touching anything in IOS.  With
  `S ETAPESRV,DEBUG=YES`, `ETAP717I MACHINE TYPE 1090 ALLOWED`.
  `EMULATOR=NO` in ETAPECFG removes that check, not supported in the
  beta and at the risk of whoever uses it (section 2.3).
- **STARTIO hook.**  While it is active, ETAPE replaces the IOS vector
  IOCSSCQ (it is not an IBM programming interface), and only if it holds
  IBM's IOSVSSCQ: if another product changed it, the ACTIVATE refuses
  (`ETAP713E ANOTHER STARTIO HOOK`).  The I/O to its units enters through
  a pass-through block of 8 KB (two pages) of CSA that stays until the IPL
  (`ETAP569I` when it is created); one block serves 128 ACTIVATEs and is
  reused while neither the build nor the unit ranges change.  With more
  than 128 blocks (1 MB) ETAPE issues `ETAP573W`: plan an IPL.  The code of
  `IFG019VM` that this I/O uses runs in a 13 KB copy in fixed CSA, which the
  ACTIVATE makes and which also stays until the IPL: the one z/OS loads for
  the exits is pageable.  Why this point, what ETAPE uses from z/OS and with which safeguards:
  `ETAPE_ZOS_INTERFACES.en.md` (in Spanish, `ETAPE_ZOS_INTERFACES.md`).
- **About 4 MB of ECSA until the IPL**, which the first ACTIVATE takes: 3.1 MB,
  fixed, for the channel core (without them the ACTIVATE is refused: `ETAP333E`)
  and 1 MB for the ring of the audit trail (without it the tapes are served, but
  their OPENs and CLOSEs are not recorded: `ETAP759W`).
- **No CVTUSER.**  ETAPE neither reads nor writes CVTUSER: its tables are
  anchored in the system-level name/token pairs `ZETECT` and `ZETAPEGN`,
  created once per IPL (`ETAP567I`, `ETAP574I`); their names, like
  ETAPE's other pairs, begin with Z, outside the ones IBM reserves (A
  to I).
- **APF-authorized load library**: the one received from the XMIT
  (section 3.2).
- **Units in the IODF.**  Each ETAPE unit is a tape UCB (3480, 3490 or
  3590) with **its own control unit**, OFFLINE at IPL:
  - in a library: in an MTL (`MTL=YES`, its LIBRARY-ID and a LIBPORT-ID;
    an MTL holds 32 units, IEA437I, and the installer refuses a larger
    range), with an esoteric that the SMS ACS routines send to that
    library;
  - stand-alone: without an MTL, with an esoteric of its own that the ACS
    routines keep out of SMS (no storage class).

  The installer writes in `zos/HCD_EXAMPLE.txt` the I/O configuration
  statements of its range for HCD (z/OS 3.1 HCD User's Guide, "Changing
  I/O configurations by editing data sets", or the same values in the HCD
  dialogs): for each unit, its control unit (`CNTLUNIT` with `PATH=**`: a
  control unit with no channel path; on IBM Z Development and Test
  Environment the device map gives the subchannel) and its `IODEVICE`
  (`OFFLINE=YES`, `DYNAMIC=YES`, `LOCANY=YES`; `FEATURE=COMPACT` on 3480
  and 3490; in an MTL, `LIBRARY-ID`, `LIBPORT-ID` and `MTL` in
  `USERPRM`), and each library's esoteric (`UNITNAME`).  They are three
  parts, each a separate input of HCD, migrated one after the other: the
  control units and the units, their z/OS parameters, and the esoterics
  with the units again before them (the file's first lines say how).  In
  `zos/DEVMAP_EXAMPLE.txt`, one block of the device map of IBM Z
  Development and Test Environment per library; `NEXT_STEPS.txt` says what
  to put in its `XX` (a CHPID of its own, free in that map, one per block).
  The map is read when the environment starts.  **New units usually need
  an IPL with the new IODF** (on IBM Z Development and Test Environment,
  also a restart of the environment with the new map): it is the longest
  step of the installation, start it on the first day.
- **One subchannel per unit** in the processor's I/O configuration (on
  the test environment its device map gives it; on a real machine, not
  tested: a `NOCHECK` CU on a CHPID that already exists, and its units,
  with a dynamic ACTIVATE without POR).  Without a subchannel the unit
  does not work (`ETAP517W` at ACTIVATE).
- **DEVSUPxx `GREATER_253=YES`.**  Each ETAPE unit is its own tape
  subsystem, and SMS, in a scratch allocation, gives MVS only the first
  253 of the chosen storage groups (IGD21003I); with this option, 506.  It
  is activated without IPL with `SET DEVSUP=xx` (`D DEVSUP`) and left in
  IEASYSxx for the next IPL.  Needed from about 250 units in the groups of
  one allocation; always recommended.
- **SMS, OAM and DFSMSrmm per library**: the library in ISMF with its
  LIBRARY-ID, a storage group (it is the scratch pool of `SCRPOOL=`; with two
  media in the library, one group and one VLPOOL for each medium, both in
  `SCRPOOL=`), the
  ACS routines, the RMM VLPOOL and the volumes with `LOCATION` = the
  library and the `MEDIANAME` of ETAPECFG.  OAM and DFSMSrmm active before
  the ACTIVATE.
- **Stand-alone units**: no SMS library and no OAM, but two changes on
  z/OS.  The SMS ACS routines: the STORCLAS one leaves the ETAPE esoteric
  and every VOL=REF to a non-SMS data set without a class (translate,
  validate and activate the SMS configuration).  Without the first, the new
  file ends with IGD17045I or goes to disk; without the second, the second
  file of a tape ends with IGD305I.  For example, the first `WHEN` of the
  routine: `WHEN (&UNIT = 'ETAPESA' OR &ANYVOL = 'REF=NS')`, with
  `SET &STORCLAS = ''` and `EXIT`.  DFSMSrmm, when it is
  there: it must ignore their volumes (for example `OPENRULE VOLUME(SA*)
  TYPE(NORMM) OUTPUT(IGNORE)` in EDGRMMxx for their prefix; it takes
  effect with `F DFRMM,M=xx`).  Jobs always name that esoteric in
  `UNIT=`, also when reading (`ETAPE_ADMIN_GUIDE.en.md`, 6.4).
- **JES2: as many initiators as concurrent tape jobs.**  For more than 64
  units, a large enough `INITDEF PARTNUM` (for example 256: the first 64
  start at IPL and the rest with `$S I65-nnn` when needed).
- **IEASYSxx `MAXUSER`** for all those initiators plus the system and the
  TSO users (the default, 255, runs out with 256 initiators; for example,
  999).  `CSCBLOC` with its default (ABOVE): ETAPESRV lives below the line.
- **TCP/IP: 1 MB send buffer.**  ETAPE asks for an `SO_SNDBUF` of 1 MB;
  the TCP/IP default maximum is 256 KB, and with it writing drops to about
  27 MB/s per unit.  In the TCP/IP profile:
  `TCPCONFIG TCPMAXSENDBUFRSIZE 1048576`.  Without changing the profile,
  after each TCP/IP start and before starting ETAPESRV:
  `V TCPIP,,OBEYFILE,DSN=hlq.ETAPE.OBEY` (a data set with that statement;
  `TCPIP`, the name of the TCP/IP procedure).
- **MIH**: the system's tape value is enough (TAPE 03:00).  An I/O that
  ETAPE retains while it waits for the server is not seen by the MIH, on
  purpose; it is ended with `F ETAPESRV,FAIL,UNIT=`.
- **ETAPESRV non-swappable**: the STC makes itself non-swappable when it
  starts (`SYSEVENT TRANSWAP`, `ETAP527I`; `ETAP528W` if it fails).  No
  PPT entry is needed.
- **Security (RACF): to be documented.**  The authorizations the STC's
  user needs (DFSMSrmm through EDGXCI for the retained volumes, the VARY
  of its units through the IEEVARYD service, the command
  `F ETAPESRV,SCRVOL` that the RMM exit issues through MGCRE) are not
  measured yet: it has never been tested with a restricted user.
  Pending.  The STC opens no extended console: no
  `MVS.MCSOPER.*` profile is needed for it.

### 2.2 Tape server machine

- **Windows or Linux** (Linux tested on Ubuntu 24.04 under WSL2 against
  z/OS: the three unit types, EOV, high availability and up to 512 units
  at a time; also in a Docker container, section 5.2).  On Windows the
  server watches at most 510 sessions at a time
  (`ETAPE_BETA_LIMITS.en.md`, 1).
  The images, on a local disk or in a network folder
  (`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2).  On Linux, an
  open-files limit of at least two per unit plus 64: the server raises
  the soft limit to the hard limit when it starts and, if the hard limit
  is not enough, it does not start and says so in one line (`ulimit -Hn`,
  `LimitNOFILE=` of the systemd unit, `docker run --ulimit nofile=`).  A
  user of its own for the server: it creates its files for that
  user only (umask 077: the API token, the users and the tapes;
  `--umask 027` lets the group read, for a backup account).
  On WSL2 with `networkingMode=Mirrored`, also open the port in the
  Hyper-V firewall (`New-NetFirewallHyperVRule`).
- **Python 3.11 or later** (the Docker image has 3.14), with no external
  packages: the server uses only the standard library.  With many tapes at
  once and blocks compressed by z/OS, one processor can be the server's limit.
  The build of Python without the global lock (**3.14t**) takes it away with
  nothing to change in the configuration: on a test PC with 16 units, 3.6
  times as fast writing and 2.6 reading.  It is an option, not the
  recommendation: with few units there is nothing to gain, and with 128 each
  synchronize took longer.  Install it beside the normal one and start the
  server with it (`python3.14t`); on Windows, a firewall rule made for a
  program has to name `python3.14t.exe`.
- Disk for the tape images of each library (one folder per library) and
  their state.
- Network to z/OS: ETAPESRV opens one TCP connection per unit plus a
  control connection to `SERVERIP:SERVERPORT` of ETAPECFG.  The server
  must listen on that address (`--host`; by default only 127.0.0.1, and
  then z/OS can never connect) and its machine's firewall must let that
  port in **only from z/OS**.  For example, with port 3490 and z/OS at
  `ADDRESS` (an IPv4 address or a network; with several, one
  `--add-source` or one rule for each; the commands as root or as an
  administrator; `NEXT_STEPS.txt` has them filled in):

  ```
  firewall-cmd --permanent --new-zone=etape
  firewall-cmd --permanent --zone=etape --add-source=ADDRESS
  firewall-cmd --permanent --zone=etape --add-port=3490/tcp
  firewall-cmd --reload
  ```

  With ufw: `ufw allow proto tcp from ADDRESS to any port 3490`.  On
  Windows, in a console (cmd) run as an administrator (the installer makes
  it when it installs the service):

  ```
  netsh advfirewall firewall add rule name=ETAPE-tape-server-ETP2 ^
    dir=in action=allow protocol=TCP localport=3490 ^
    remoteip=ADDRESS
  ```
- **The clock**, with RMM libraries.  The UTC time of the server and that
  of z/OS must be the same, within two minutes: with it the server decides
  whether a volume that `SCRDELTA` or `SCRFULL` give as returned has been
  written again.  The time zone of each one does not matter.  Check it
  before the first ACTIVATE: `D T` on z/OS (`IEE136I LOCAL: ... UTC:
  TIME=...`) and `date -u` on the server (on Windows,
  `(Get-Date).ToUniversalTime()` in PowerShell) give the same UTC time.
  The detail, and a z/OS system with its TOD clock in local time:
  `ETAPE_ADMIN_GUIDE.en.md`, 6.3.
- The web comes already built (`web/dist`): Node.js is not needed.

### 2.3 Real machine (unsupported in the beta, at your own risk)

ETAPE has been tested only on IBM Z Development and Test Environment.
With `EMULATOR=NO` in ETAPECFG the ACTIVATE does not require machine type
1090 and ETAPE can be activated on a real IBM Z, for example a test
machine.  On that machine it says at every ACTIVATE `ETAP742W MACHINE
TYPE tttt - EMULATOR=NO: NOT SUPPORTED IN THE BETA, AT YOUR OWN RISK`, and
`STATUS` repeats it.  Nothing in this section is supported in the beta:
it is what is known and what is not.

- **The units must exist in the I/O configuration**, in HCD and in the
  processor's IOCDS: each one a tape UCB (3480, 3490 or 3590) with its own
  control unit, OFFLINE at IPL, and **a subchannel on a channel path**
  (section 2.1).  On a real machine, the intended way, **not tried on any
  machine**: a `NOCHECK` control unit on a CHPID that already exists and
  its units, with a dynamic hardware ACTIVATE, without a POR.  A unit
  defined only for the operating system has a UCB but no subchannel:
  ETAPE does not vary it online and says so at the ACTIVATE (`ETAP517W
  UNIT dddd NOT CONNECTED TO A SUBCHANNEL`); the others go on.
- **ETAPE receives the I/O of its units** through the STARTIO hook
  (section 2.1) and answers it itself, also that of the VARY ONLINE with which it
  brings them online (each unit's self-description, with an NED token of
  its own control unit: z/OS sees each unit as its own subsystem) and
  that of the DEACTIVATE, which leaves them OFFLINE.  On IBM Z
  Development and Test Environment a GTF trace sees no SSCH, HSCH or CSCH
  of its units: not in the jobs, not in a cycle, not with the MIH, a
  CANCEL, `FAIL,UNIT=` or a rejected DEACTIVATE; only MSCH, which does
  not select the unit.
- **Not tested on a real machine:** whether a unit defined on a path with
  no physical control unit behind it passes z/OS's VARY ONLINE and path
  validation (when it is varied online and in path recovery); what
  happens to I/O that is not a job's (for example `D M=DEV`) to a free
  ETAPE unit if the STC dies, which then follows its normal path toward
  the channel; and the cost per I/O for the other devices
  (`ETAPE_BETA_LIMITS.en.md`, 1).  If a unit does not come online, the
  ACTIVATE goes on with the others and names it (`ETAP511W UNIT dddd NOT
  ONLINE RC=xxxxxxxx RS=xxxxxxxx`).
- Back to the gate: remove the `EMULATOR=NO` line with the STC stopped;
  the next ACTIVATE refuses again off a 1090 (`ETAP716E`).

## 3. The z/OS binary

### 3.1 Download and verify

From the version's GitHub release, on the PC:

- `etape-zos-0.1.10.xmit`: the z/OS load library (section 1).
- `SHA256SUMS`: the SHA-256 sum of each file of the release.

**Before uploading anything to z/OS**, check the sum.  On Linux (with
`--ignore-missing` if not all the files of the release were downloaded):

```
sha256sum -c SHA256SUMS
```

On Windows (PowerShell), and compare the `Hash` with the file's line in
`SHA256SUMS` (case does not matter):

```
Get-FileHash -Algorithm SHA256 etape-zos-0.1.10.xmit
```

And its provenance, with the GitHub CLI (`OWNER/REPO` is the ETAPE
repository on GitHub):

```
gh attestation verify etape-zos-0.1.10.xmit --repo OWNER/REPO
```

Each file of the release carries a Sigstore attestation made by the
repository's release workflow: it proves that the file was published by
that workflow of that repository and has not changed since.  It does not
prove how the z/OS build was made: the modules are built on the project
owner's z/OS, not on GitHub.  If a check fails, do not upload the file.

### 3.2 Receive the XMIT on z/OS

1. A sequential data set for the file, RECFM=FB, LRECL=80,
   BLKSIZE=3120:

   ```
   //ETAPALOC JOB (ETAPE),'ETAPE XMIT',CLASS=A,MSGCLASS=X,NOTIFY=&SYSUID
   //ALLOC    EXEC PGM=IEFBR14
   //XMIT     DD DSN=hlq.ETAPE.XMIT,DISP=(NEW,CATLG,DELETE),
   //            UNIT=SYSALLDA,SPACE=(CYL,(10,10)),
   //            DCB=(DSORG=PS,RECFM=FB,LRECL=80,BLKSIZE=3120)
   ```

2. Upload the file into that data set **in binary** (in text mode it
   becomes useless).  With FTP:

   ```
   ftp <z/OS address>
   binary
   quote site recfm=fb lrecl=80 blksize=3120
   put etape-zos-0.1.10.xmit 'hlq.ETAPE.XMIT'
   quit
   ```

   Or with the z/OSMF or Zowe file upload in binary mode (for example
   `zowe zos-files upload file-to-data-set etape-zos-0.1.10.xmit
   "hlq.ETAPE.XMIT" --binary`).

3. Receive it into a library that does not exist yet: RECEIVE creates it
   with the attributes of the original (PDS, RECFM=U).  In TSO:

   ```
   RECEIVE INDATASET('hlq.ETAPE.XMIT')
   ```

   and, when RECEIVE asks for the restore parameters:

   ```
   DATASET('hlq.ETAPE.LOADLIB')
   ```

   In batch, the same with IKJEFT01 (the second line of `SYSTSIN` is the
   answer).  This form is tested on z/OS 3.1: it leaves the four
   modules, identical to the release's.

   ```
   //ETAPRECV JOB (ETAPE),'ETAPE RECEIVE',CLASS=A,MSGCLASS=X,
   //             NOTIFY=&SYSUID
   //RECEIVE  EXEC PGM=IKJEFT01
   //SYSTSPRT DD SYSOUT=*
   //SYSTSIN  DD *
     RECEIVE INDATASET('hlq.ETAPE.XMIT') NONAMES
     DATASET('hlq.ETAPE.LOADLIB')
   /*
   ```

4. Check that the library holds the four modules (section 1), for
   example with `LISTDS 'hlq.ETAPE.LOADLIB' MEMBERS`.  The XMIT data set
   is no longer needed.

Then, section 4: first of all, APF-authorize the library.

## 4. Installation on z/OS

1. APF-authorize the received library (3.2): `SETPROG
   APF,ADD,DSNAME=hlq.ETAPE.LOADLIB,SMS` (or `VOLUME=volser` if SMS does
   not manage it), and the same library in the APF list of PROGxx for the
   next IPL (`APF ADD DSNAME(hlq.ETAPE.LOADLIB) SMS`).
2. `ETAPESRV_PROC.jcl` in a PROCLIB as member `ETAPESRV` (change the data
   set names to the installation's; it uses only `STEPLIB` and `ETAPECFG`).
   It has two options, both `NO` in its `PROC` line: `DEBUG=YES`, the detail
   messages, and `AUTOACT=YES`, for ETAPE to activate by itself when it
   starts.  They are changed there or for a single start
   (`S ETAPESRV,DEBUG=YES`).  Leave `AUTOACT=NO` until the first activation
   (section 6) has gone well (`ETAPE_ADMIN_GUIDE.en.md`, 2.1).  Its
   EXEC has `TIME=NOLIMIT` and it is not removed: the STC opens sockets, z/OS
   treats it as a UNIX process and its CPU limit is the `TIME=` of the JCL or,
   without it, that of the JES2 STC class; with a limited class
   (`$D JOBCLASS(STC),TIME`) it ends SEC6 FD1D (SIGXCPU) as soon as it
   uses that time (IBM, z/OS 3.1 MVS JCL Reference, ch. 7).
3. The configuration in the member of the `ETAPECFG` DD
   (`ETAPE_ADMIN_GUIDE.en.md`, section 3).  The STC allocates it with
   `DISP=OLD`: change it only with the STC stopped.  That `DISP=OLD` is also
   what keeps a second ETAPESRV out of the same z/OS, which is not
   supported: do not change it to `SHR` nor add `FREE=CLOSE` to it.
4. With RMM libraries, the scratch jobs in a JCL library: `EXPROC` (the
   RMM return to scratch), `SCRDELTA` (the safety net for the
   notifications), `SCRFULL` (all the scratch volumes, after adding
   volumes) and `SCRDALOC`.  Change the data set names in them to the
   installation's; the `STEPLIB` of the last step of `SCRDELTA` and
   `SCRFULL` is the ETAPE library (`ETAPSCRD`, AC 1).  Run `SCRDALOC` once,
   before any of the other three: it creates RMM's extract and the data
   set of RMM's messages (`hlq.ETAPE.RMM.EXTRACT` and
   `hlq.ETAPE.RMM.MESSAGE`), which RMM wants cataloged before.  It can be
   run again: it leaves as it is a data set that is already there.
   SCRDELTA and SCRFULL take the RMM libraries whose name starts with
   `LIB`; with other names, change that condition in both.  Do not run
   them at the same time: they use the same extract.
5. The exits, after each IPL (below, "After each IPL").

### After each IPL: OCE and RMM exits (only once)

With the PROGxx member the installer writes (`PROGET`) in IEASYSxx
(`PROG=ET`, with the others), the IPL sets by itself the library's APF
entry and ETAPE's `IFG019VM` on the three OCE exits (and, with an RMM
library, `ETAPUX20` on `EDG_EXIT200`).  The exits were seen at an IPL of
z/OS 3.1 and at one of z/OS 3.2, this one with the library under SMS; at both
the library was authorized already, so look at its entry after the first IPL:
`D PROG,APF,DSNAME=hlq.ETAPE.LOADLIB`.  At that
IPL z/OS says `CSV424I ERROR IN PARMLIB MEMBER=PROGET` with `EXIT NOT
DEFINED` for each DELETE line of the member (five, or six with an RMM
library): it is normal, there is nothing to take out yet.  Check it with
`D PROG,EXIT,EXITNAME=OCE_VOLUMEMOUNT` (a single `IFG019VM`; the same on
OCE_FILESTART and OCE_FILEEND) and, if not, use the commands below.
Without that member in IEASYSxx, the commands below after each IPL.
`EDG_EXIT200` is needed only with RMM libraries.

```
SETPROG EXIT,DELETE,EXITNAME=OCE_VOLUMEMOUNT,MODNAME=IFG019VM
SETPROG EXIT,DELETE,EXITNAME=OCE_FILESTART,MODNAME=IFG019FS
SETPROG EXIT,DELETE,EXITNAME=OCE_FILEEND,MODNAME=IFG055FE
SETPROG EXIT,ADD,EXITNAME=OCE_VOLUMEMOUNT,MODNAME=IFG019VM,DSNAME=hlq.ETAPE.LOADLIB
SETPROG EXIT,ADD,EXITNAME=OCE_FILESTART,MODNAME=IFG019VM,DSNAME=hlq.ETAPE.LOADLIB
SETPROG EXIT,ADD,EXITNAME=OCE_FILEEND,MODNAME=IFG019VM,DSNAME=hlq.ETAPE.LOADLIB
D PROG,EXIT,EXITNAME=OCE_VOLUMEMOUNT
SETPROG EXIT,ADD,EXITNAME=EDG_EXIT200,MODNAME=ETAPUX20,DSNAME=hlq.ETAPE.LOADLIB
D PROG,EXIT,EXITNAME=EDG_EXIT200
```

- The three OCE exits: remove IBM's modules and put ETAPE's `IFG019VM`
  in all three.  `D PROG,EXIT` of each one must show a single active
  `IFG019VM`.  No FORCE.  If this is forgotten, the ACTIVATE fails with
  `ETAP104E`, `ETAP105I` and `ETAP082E` (and `ETAP757E` names the exit).
  While active, ETAPE looks at them every 10 seconds: if one is missing or
  inactive, `ETAP755E` (what to do, `ETAPE_ADMIN_GUIDE.en.md`, 9.8).
- `ETAPUX20` in `EDG_EXIT200` (with DFSMSrmm up): it tells ETAPESRV about
  each volume that RMM returns to scratch.  `D PROG,EXIT` must show it
  alone, in state A.  If this is forgotten nothing fails: RMM returns the
  volumes to scratch without notification (`EDG2444I` in the MESSAGE of
  the EXPROC) and `SCRDELTA` sends them later.
- The TCP/IP send buffer (2.1), if it is not in the profile.
- Then, with OAM and DFSMSrmm up if there are RMM libraries, `S ETAPESRV` and
  `F ETAPESRV,ACTIVATE`.  With `AUTOACT=YES` in the procedure the `S` is
  enough, and if the tape server does not answer yet, ETAPE connects by
  itself when it comes back.  ETAPE does not wait for OAM, for
  DFSMSrmm or for the exits: without the OCE exits its ACTIVATE is refused
  and it does not repeat it by itself (`ETAPE_ADMIN_GUIDE.en.md`, 2.1).
- So that nobody has to type anything: `PROG=ET` in IEASYSxx and, in what
  starts the system (its automation, or a list of commands that keeps their
  order), `S OAM`, `S DFRMM` and, after them, `S ETAPESRV,AUTOACT=YES`.
  There is no need to wait for TCP/IP.  COMMNDxx does not keep the order of
  the tasks it starts.

### LLA

ETAPE does not need LLA.  ETAPESRV loads its modules through `STEPLIB`,
and `SETPROG EXIT,ADD,DSNAME=` reads them from the named library, without
going through LLA.  `F LLA,REFRESH` does nothing for ETAPE, and the
operator needs the RACF authorization of LLA for it (without it,
`CSV244I`, sometimes after `ICH408I`).  Only if the installation puts the
ETAPE library in the LNKLST or in a `CSVLLAxx` member must that library be
refreshed when its modules change: `F LLA,UPDATE=xx` with a `CSVLLAxx`
that names it (or `F LLA,REFRESH`, which refreshes all of them).  The
operator needs UPDATE access to a profile of the FACILITY class that
covers the library or, if that profile exists and gives no access, to its
DATASET profile; for `F LLA,UPDATE,LIBRARY=`, only FACILITY (IBM z/OS 3.1,
"LLA parmlib data sets and LLA-managed data sets",
https://www.ibm.com/docs/en/zos/3.1.0?topic=pr-lla-parmlib-data-sets-lla-managed-data-sets).

## 5. Installation of the tape server

1. Copy `python_server/`, `web/dist`, `tools/` (the operator tools),
   `deploy/` (the service) and the `VERSION` file (the server reads its
   version from it) to the server machine with the repository's layout: the server serves the web from `web/dist`, next to
   `python_server/` (elsewhere, `--ui-dir`).
2. One folder per library for its images (the server does not create
   them; none under a folder named `etape-state` or `quarantine`, which are
   ETAPE's own names), and the configuration file (`ETAPE_ADMIN_GUIDE.en.md`, section
   4.2): each library with its `devices` (the same units as its `UNITS=`
   range), its volumes and its capacity.  On Windows every user of the
   machine can read a folder made under the root of a disk, and these hold
   the tapes, the users and the API token: 5.3 narrows them.
3. Start the server as a service, which does not depend on a user
   session and starts again when it fails (5.1 on Linux, 5.3 on Windows,
   5.2 in Docker).  By hand, for a test:
   `python python_server/per_drive_server.py CONFIGURATION.json --host ADDRESS --port 3490 --api-port 3495 --log-file etape-server.log --log-max-bytes 52428800 --log-backups 10`.
   `--host` is the address through which z/OS arrives (by default only
   127.0.0.1) and `--port`, the `SERVERPORT` of ETAPECFG; the API and the
   web stay on 127.0.0.1:3495.  The log goes to the file of `--log-file`,
   which the server rotates; without it, to standard error.  Keep the
   JSON events (standard output) and the one-line start errors (standard
   error) too.  The options, in `ETAPE_ADMIN_GUIDE.en.md`, 4.1; protecting
   the ETP2 network, in 4.5.1.
4. The volumes: add them to the server (web or API) and then to RMM
   (`RMM ADDVOLUME ... STATUS(SCRATCH) LOCATION(library)
   MEDIATYPE(...) MEDIANAME(...)`, which also enters them in the OAM
   catalog); and, after the first ACTIVATE (section 6), run `SCRFULL`
   (section 4, point 4) so that the server knows which ones are scratch:
   until then it counts them as UNKNOWN, and with ETAPE not active the job
   sends nothing (`ETAP465W`, RC 8).  If ETAPE stops midway or the server
   does not answer them all, `ETAP758W` and RC 8: run it again.  Stand-alone: only in the server
   (`tools/etape_standalone.py add`).  The tools take the configuration
   file from `--config` or from the `ETAPE_CONFIG` variable
   (`etape_users.py`) and the API token from `--token-file`
   (`etape_standalone.py`: `etape-state/.etape-api-token` of the first
   library).
5. The web: already built in `web/dist`; the server serves it at `/ui/`
   (`http://127.0.0.1:3495/ui/`).  Users: `ETAPE_ADMIN_GUIDE.en.md`,
   section 7; access from other machines, 5.1 (below).

### 5.1 On Linux

The same as in point 5, with Python 3.11 or later; the images on a local
file system (ext4, xfs) or in a network folder (`ETAPE_ADMIN_GUIDE.en.md`,
4.3.2).  The server, as a systemd service with the
example `deploy/systemd/etape-server.service`: its own unprivileged user,
`Restart=on-failure` (never after exit status 2, a configuration or a
start refused, nor 75, another server's lease), a large enough
`LimitNOFILE=` (section 2.2), the log rotated in `/var/log/etape` and the
rest of the system read only for it (`ProtectSystem=strict`;
`ReadWritePaths=`, the configuration's folder and each library's).  With
`RequiresMountsFor=`, the same folders, the service starts after the disks
they are on are mounted and stops before they are unmounted.  Adjust
the paths and options of the file and:

```
sudo useradd --system --home-dir /srv/etape --shell /usr/sbin/nologin etape
sudo chown -R etape:etape /srv/etape
sudo cp deploy/systemd/etape-server.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now etape-server
python3 tools/etape_health.py --ready
```

A library on another disk of the machine goes in both lines,
`ReadWritePaths=` and `RequiresMountsFor=`, with a blank between folders.  One
in a network folder goes apart: it has its own line in `/etc/fstab`, a unit that tries
the mount again until the NAS is back and its own `ReadWritePaths=-folder`
(`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2).  The server does not wait for it: it serves the
other libraries, and that one when its folder is back.  The first library, always on a
disk of the machine.

If a folder is missing from `ReadWritePaths=`, the start says so (`CANNOT WRITE IN
folder: Read-only file system`) and ends with exit status 2: the service is not tried
again by itself (with a network one that is not the first, the others are served).  Add
it, `systemctl daemon-reload` and start again.

`systemctl stop etape-server` is the orderly stop (SIGTERM: the server closes its
sessions and its volumes).  The JSON events and the start errors, in the journal:
`journalctl -u etape-server`; the log, in `/var/log/etape/etape-server.log`.  To
restart it with tape jobs and fail none, `sudo python3 tools/etape_drain.py
--token-file KEY restart`, with `KEY` the file that has an API key of a user with
the role `admin-seguridad`, who makes it in the web, **My API keys** (the one that
the installer leaves, of `etape-tools`, is only good for `status`; without users,
`--config /srv/etape/etape.json` instead of `--token-file KEY`;
`ETAPE_ADMIN_GUIDE.en.md`, 2.4): the server ends with status 80 and the unit starts
it again 2 seconds later (`RestartForceExitStatus=80`, `RestartSec=2`).  If
`RestartSec=` is changed, so is `ETAPE_SUPERVISOR=systemd:SECONDS`.

**The web from another machine.**  The API and the web listen only on
127.0.0.1 of the server machine.

- To start, without changing anything: an SSH tunnel from the
  administrator's PC (also from Windows, with its `ssh` command), with
  the API's port (`--api-port`, 3495):

  ```
  ssh -L 3495:127.0.0.1:3495 user@server
  ```

  and `http://127.0.0.1:3495/ui/` in that PC's browser while the session
  stays open.  The installer gives this command filled in (in its summary
  and in `NEXT_STEPS.txt`, G).
- The web on the network: the API on another address starts only with
  TLS and at least one user (the installer already made the
  administrator).  Without them, the server says so in one line
  (`ETAPE: MANAGEMENT API NOT STARTED`) and the tape service goes on
  (`ETAPE_ADMIN_GUIDE.en.md`, 4.1).  In the systemd service:
  1. The certificate and its key (PEM; the installation's, or a test one
     like the one of 5.2), readable only by root and the group `etape`:

     ```
     sudo install -d -o root -g etape -m 0750 /etc/etape
     sudo install -o root -g etape -m 0640 api.pem api.key /etc/etape/
     ```

  2. In the unit's `ExecStart` (`/etc/systemd/system/etape-server.service`,
     or `sudo systemctl edit --full etape-server`), next to `--api-port`:
     `--api-host 0.0.0.0 --api-tls-cert /etc/etape/api.pem --api-tls-key
     /etc/etape/api.key` (or the address of the administration network
     instead of `0.0.0.0`).
  3. A planned restart (no tape jobs, `F ETAPESRV,DEACTIVATE` before and
     `F ETAPESRV,ACTIVATE` after, `ETAPE_ADMIN_GUIDE.en.md`, 2.3):

     ```
     sudo systemctl daemon-reload
     sudo systemctl restart etape-server
     ```

  4. In the firewall, the API's port only from the administrators' PCs:
     as in 2.2, with their address and port 3495 (in firewalld, in
     another zone, for example `etape-admin`: z/OS needs no API and those
     PCs no ETP2 port).
  5. The web: `https://<server>:3495/ui/`.  It does not answer over plain
     HTTP.  To renew the certificate, copy the new files over the same ones:
     the server takes them within half a minute, with no restart
     (`ETAPE_ADMIN_GUIDE.en.md`, 7.1).
  6. The operator tools, over https too: `etape_standalone.py`, `etape_cloud.py`,
     `etape_drain.py` and `etape_diag.py` with `--url https://<server>:3495` (the
     name of its certificate, signed by an authority the machine trusts or by the
     one of `--cafile FILE`).  None of them uses a proxy.  On the server machine,
     all of them, and `etape_health.py`, need the API's address too: `--url
     https://127.0.0.1:3495` (with another address than `0.0.0.0` in `--api-host`,
     that one, and `--cafile`).  `etape_standalone.py`, `etape_cloud.py` and
     `etape_drain.py` take it only from `--url`.  `etape_health.py` and
     `etape_diag.py` take it also from the variable `ETAPE_API_URL` or, only on
     Linux and only from a server of the same user (the service runs as `etape`),
     from the server's command line.  Without it, all of them ask
     `http://127.0.0.1:3495`, which no longer answers. `etape_health.py` does not
     check the certificate on the loopback; the other four also need
     `--insecure-loopback` there (or `--cafile`), which is only for this machine.
     From then on, wherever this guide says `etape_health.py --ready` (sections 6, 7
     and 8): `python tools/etape_health.py --url https://127.0.0.1:3495 --ready`.

  On Windows, the same with the task: 5.3.

### 5.2 In a container (Docker)

The image holds the server, the web already built, the nine operator
tools (`etape_standalone.py`, `etape_users.py`, `etape_health.py`,
`etape_diag.py`, `etape_storage.py`, `etape_cloud.py`, `etape_drain.py`,
`etape_journals.py` and `etape_backup.py`) and the MCP
server (`etape_mcp.py`); it runs with an unprivileged user (uid 1000) and its data goes in a volume mounted at
`/data`.

1. Build the image from the root of the repository (the web is already
   built in `web/dist`):

   ```
   docker build -f docker/Dockerfile -t etape-server:0.1.10 .
   ```

2. The volume with the configuration (`ETAPE_CONFIG=/data/etape.json`) and
   one folder per library (`tape_directory` is relative to `/data`).  The
   format and a library example: `ETAPE_ADMIN_GUIDE.en.md`, 4.2.  With the
   files ready in the present folder of the machine:

   ```
   docker run --rm -v etape-data:/data --entrypoint mkdir etape-server:0.1.10 -p /data/LIB3490
   docker run --rm -i -v etape-data:/data --entrypoint sh etape-server:0.1.10 \
     -c 'umask 077; cat > /data/etape.json' < etape.json
   docker run --rm -i -v etape-data:/data --entrypoint sh etape-server:0.1.10 \
     -c 'umask 077; cat > /data/cloud.json' < cloud.json
   ```

   The first makes a library's folder; the last is only for the cloud
   (`"credentials_file": "cloud.json"`; `ETAPE_ADMIN_GUIDE.en.md`, 4.3.3).  What
   is made this way belongs to the container's user, and only it can read the
   files.  `docker cp` would leave them to root, and the server could not read
   the credentials.

3. Start it.  ETP2 on port 3490 (the `SERVERPORT` of ETAPECFG); the API
   and the web only on the container's loopback:

   ```
   docker run -d --name etape-server --hostname "etape-$(hostname)" \
     --restart unless-stopped --stop-timeout 120 -e ETAPE_SUPERVISOR=docker:1 \
     -v etape-data:/data -p 3490:3490 etape-server:0.1.10
   ```

   With `--restart unless-stopped`, Docker starts it again if it fails and
   when the machine or Docker starts, unless somebody stopped it.  Without it,
   it stays stopped.  With `--stop-timeout 120` it has time for the orderly
   stop, which can take 105 s: without it, Docker ends the process 10 s after
   it asks it to stop.  `ETAPE_SUPERVISOR=docker:1` tells the server that
   Docker starts it again, a second after it ends, which a restart that fails
   no job needs (`ETAPE_ADMIN_GUIDE.en.md`, 2.4): give it only with a
   `--restart`.  With a configuration that the server refuses, the
   container ends at once, and Docker may start it again and again:
   `docker logs etape-server` says why, and `docker stop etape-server` keeps it
   stopped while it is corrected.

   The `--hostname` is the name of this installation, and no other one may
   have it: the copies in the cloud say which machine made them.  With
   `$(hostname)` it has the name of the machine that runs the container.
   Always keep the same one, also when the volume moves to another machine:
   without it, each new container is another machine.  A container that is
   started from a copy of this volume (a trial, for example) needs another
   `--hostname` and, before it starts, another `prefix` in `cloud`
   (`ETAPE_ADMIN_GUIDE.en.md`, 4.3.3).

   The container is in UTC, and that is fine: the scratch notifications
   carry the time in UTC (2.2).  With `-e TZ='CET-1CEST,M3.5.0,M10.5.0/3'`
   (the zone of Central Europe, in the POSIX form, which needs no zone files
   in the image), the times of the log are in that zone; nothing else needs
   it.  If the container already had `TZ`, leave it: the times without a `Z`
   of 0.1.1 are read with it (`ETAPE_ADMIN_GUIDE.en.md`, 4.3).

   **A library in a network folder.**  The folder is mounted on the machine,
   not in the container, with the line of `ETAPE_ADMIN_GUIDE.en.md`, 4.3.2, and
   `uid=1000,gid=1000` in SMB; in NFS it has to belong to 1000 on the NAS.  The
   container takes it with one more option, `-v /mnt/tapes:/data/tapes`, and the
   library has `"tape_directory": "tapes/LIB3490"` and `"storage": "network"`.

   - What is mounted on the machine after the container started is not seen inside.
     Meanwhile the server serves the other libraries, and says of that one that it is
     not mounted (`not_mounted`).  With the folder mounted, and when no job writes,
     `docker restart etape-server`.  If the library is of RMM, run `SCRDELTA` after it
     (`ETAPE_ADMIN_GUIDE.en.md`, 6.2).
   - With `-v /mnt/tapes:/data/tapes:rslave`, in Docker on Linux (not in Docker
     Desktop), what is mounted later is seen too, by its documentation.  It is not
     tried yet with ETAPE.
   - The mount is tried again, on the machine, by the unit of its own of that section
     (`etape-mount`).  Docker does not have to wait for the NAS: if the earlier version
     of this guide put lines in `sudo systemctl edit docker`, take them out, because
     with them every container waits.
   - The first library, in the volume `etape-data`.  If it is the one on the network and
     it is missing, the server waits for it for 5 minutes and ends; Docker starts it
     again, and then it sees what is mounted by then.
   - The library's folder and, inside, the server's (`etape-state`, without which it
     does not open it), if they are not made yet:
     `docker run --rm -v etape-data:/data -v /mnt/tapes:/data/tapes --entrypoint mkdir
     etape-server:0.1.10 -p /data/tapes/LIB3490/etape-state`.
   - To try the folder, as in that section, with the journal in the volume:

     ```
     docker exec -it -w /data etape-server python /app/tools/etape_storage.py /data/tapes/LIB3490
     docker exec -it -w /data etape-server python /app/tools/etape_storage.py /data/tapes/LIB3490 --crash-write journal.txt
     docker exec -it -w /data etape-server python /app/tools/etape_storage.py /data/tapes/LIB3490 --crash-verify journal.txt
     ```

     Before the first start of the server, the same with
     `docker run --rm -it -v etape-data:/data -v /mnt/tapes:/data/tapes -w /data
     --entrypoint python etape-server:0.1.10` instead of `docker exec -it -w /data
     etape-server python`.

   The tools are used from inside:
   `docker exec etape-server python /app/tools/etape_standalone.py ...` and
   `docker exec -it etape-server python /app/tools/etape_users.py list`
   (the image sets `ETAPE_CONFIG=/data/etape.json`).  The image has a
   HEALTHCHECK (`tools/etape_health.py`, section 5.4): `docker ps` says
   `healthy` when the server answers; ready to serve tapes,
   `docker exec etape-server python /app/tools/etape_health.py --ready`.

   Those of the tapes on the network and in the cloud
   (`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2 and 4.3.3), the same way:
   `docker exec etape-server python /app/tools/etape_cloud.py probe`.  What
   needs the server stopped (`rebuild`), in a container of its own with the
   same `-v` as the server's, also that of the network folder:

   ```
   docker run --rm -v etape-data:/data -v /mnt/tapes:/data/tapes --entrypoint python \
     etape-server:0.1.10 /app/tools/etape_cloud.py rebuild LIBRARY --into /data/tapes/FOLDER
   ```

   For a library that is in the volume, without the second `-v` and with
   `--into /data/FOLDER`.

4. The web and the API from other machines: they need users and TLS;
   without users the server does not open the API outside the loopback
   (it says so in one line and the tape service goes on).
   - The first user, with the server stopped:

     ```
     docker run --rm -it -v etape-data:/data --entrypoint python \
       etape-server:0.1.10 /app/tools/etape_users.py add admin --role admin-seguridad --own
     ```

     `--own` is that who types the password is who will use it.  Without it, it
     has to be changed at the first sign-in (`ETAPE_ADMIN_GUIDE.en.md`, 7.2.1).

   - A certificate and its key in a folder that the container's user
     (uid 1000) can read, for example `./certs/api.pem` and
     `./certs/api.key` (the installation's; for a test,
     `openssl req -x509 -newkey rsa:2048 -nodes -keyout certs/api.key -out
     certs/api.pem -days 30 -subj "/CN=etape.example" -addext
     "subjectAltName=DNS:etape.example"`).
   - Start with the API on all addresses and TLS:

     ```
     docker run -d --name etape-server --hostname "etape-$(hostname)" \
       --restart unless-stopped --stop-timeout 120 -e ETAPE_SUPERVISOR=docker:1 \
       -v etape-data:/data -v "$PWD/certs:/certs:ro" -p 3490:3490 -p 3495:3495 \
       etape-server:0.1.10 /data/etape.json --host 0.0.0.0 --port 3490 \
       --api-host 0.0.0.0 --api-port 3495 \
       --api-tls-cert /certs/api.pem --api-tls-key /certs/api.key
     ```

   - The web: `https://<machine>:3495/ui/`.  It does not answer over plain
     HTTP; without a session, the API gives 401.
   - The tools, with users, need a service key, of a user of their own
     (`ETAPE_ADMIN_GUIDE.en.md`, 7.4): `admin`, with only
     `admin-seguridad`, touches no tape.

     ```
     docker exec -it etape-server python /app/tools/etape_users.py add etape-tools \
       --role operador --role admin-librerias
     docker exec etape-server python /app/tools/etape_users.py key etape-tools \
       --file /data/etape-tools.token
     ```

   - `etape_cloud.py` and `etape_standalone.py` are then used with the API's address
     and without checking the certificate, because the connection does not leave the
     container; these options go before the order:
     `docker exec etape-server python /app/tools/etape_cloud.py --url
     https://127.0.0.1:3495 --insecure-loopback --token-file /data/etape-tools.token status`.

5. With z/OS behind NAT (Docker Desktop, WSL), the `addresses` list of a
   system sees the NAT address, not the z/OS one: protect the network
   (`ETAPE_ADMIN_GUIDE.en.md`, 4.5.1).

### 5.3 On Windows: a scheduled task

Windows does not turn a Python program into a real service (of the
Service Control Manager) without another program, and ETAPE installs
none.  Instead, `deploy/windows/install-etape-service.ps1` registers a
**scheduled task** that starts with the system, before anyone logs on,
under an account of its own.  It is not a Windows service (it is not in
`services.msc`): the task runs `deploy/windows/etape_service.py`, which
does what a service manager would: it starts the server, keeps its output
in a console file, starts it again when it fails (never after exit status
2 nor 75, and at most 5 times in 10 minutes) or when it is asked for a restart
that fails no job (`tools/etape_drain.py restart`, `ETAPE_ADMIN_GUIDE.en.md`,
2.4), and stops it in order when asked.  It uses only what Windows has (Task Scheduler, `icacls`, local
accounts) and the server's Python.

It needs Python 3.11 or later installed for all users (for example in
`C:\Program Files\Python314`: one installed for a single user cannot be
run by the task's account).  From PowerShell as an administrator, in the
server's folder.  If PowerShell does not load the script (the execution of
scripts is disabled, or the file is not digitally signed), first, in that same
window, `Set-ExecutionPolicy -Scope Process Bypass -Force`: it lasts only for
that window, and each new one needs it again (also in 7.1).  A group policy can
forbid it.

```
.\deploy\windows\install-etape-service.ps1 -Install -Configuration D:\ETAPE\data\etape.json `
    -Python 'C:\Program Files\Python314\python.exe'
```

- The account: by default the local user `etape`; if it does not exist it
  is created with a random password that only serves to register the
  task (never shown nor kept).  When that account exists and the script
  made it (its description says so), it gets a new random password, used
  the same way: `-Install` can be run again after `-Uninstall`.  Any other
  existing account, or a domain one, needs its password given with
  `-Credential (Get-Credential NAME)`: nothing is asked;
  `-Account 'NT AUTHORITY\LOCAL SERVICE'` needs none.  With a library on a
  NAS neither the default account nor `LOCAL SERVICE` works, because the file
  server does not know them: give with `-Credential` an account that has
  permission on the share (`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2).  The NAS has to answer
  during `-Install`; later, if it is missing when the server starts, the server serves
  the other libraries and opens that one when it is back.  The account gets
  Modify on the configuration's folder and each library's folder, and
  Read on the installation, and the right to log on as a batch job if it has
  not got it: without it Windows never runs the task.  A policy of the
  machine or of the domain can deny it, and then `-Install` says so and stops.
  A domain policy that sets who has that right takes it away again at its next
  update, and the task no longer starts: put the account in that policy.
- Who reads the data: the configuration's folder and each library's hold
  the tapes, the users and the API token.  One that every user of the
  machine can read (as one made under the root of a disk) is left only to
  the system, the administrators, whoever installs and the account, with
  nothing inherited; an account that was given it by name (the backup's, for
  example) keeps it.  A folder with other files than ETAPE's is not changed: a
  warning says so and gives the order (on a file server it is done there).  By
  hand, for a server that this script does not start (`etape` is the account
  that runs it; in PowerShell as an administrator):

  ```
  icacls D:\ETAPE\data /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" "$(whoami):(OI)(CI)F" "etape:(OI)(CI)M" /remove:g "*S-1-1-0" "*S-1-5-11" "*S-1-5-32-545"
  ```

  The server's log says at each start when others can read the token:
  `can be read by other users of this machine`.
- Who can change the programs: the task runs them with the account's rights.
  An installation folder that every user of the machine can change (as one
  made under the root of a disk) leaves them only the right to read it, and so
  do the folder it is in (`C:\ETAPE`) and the one the data are in: who could
  rename them would put another in their place.  A folder with other files than ETAPE's, or the one of the
  Python, is not changed: a warning says so and gives the order (on a file
  server it is done there).  By hand:

  ```
  icacls C:\ETAPE\server /inheritance:d
  icacls C:\ETAPE\server /remove:g "*S-1-1-0" "*S-1-5-11" "*S-1-5-32-545"
  icacls C:\ETAPE\server /grant "*S-1-5-11:(OI)(CI)RX" "*S-1-5-32-545:(OI)(CI)RX"
  icacls C:\ETAPE /inheritance:d
  icacls C:\ETAPE /remove:g "*S-1-1-0" "*S-1-5-11" "*S-1-5-32-545"
  icacls C:\ETAPE /grant "*S-1-5-11:(OI)(CI)RX" "*S-1-5-32-545:(OI)(CI)RX"
  ```

  The last three also for the folder that the data are in, if it is another
  (`D:\ETAPE`), and after the order of the data: with it they take nothing more
  from the folder above.

- The files, in `C:\ProgramData\ETAPE\logs` (`-LogDirectory`):
  `etape-server.log`, the log, rotated at 50 MB with 10 kept
  (`-LogMaxBytes`, `-LogBackups`), and `etape-console.log`, the JSON events
  and the start errors (rotated at a start when over 10 MB).  The log
  folder holds the stop file too, so only the system, the administrators
  and the account can write in it: the script narrows its access (nothing
  inherited; `%ProgramData%` lets every user create files) and refuses a
  log folder that holds other files than ETAPE's.
- The server's options: `-ServerArguments` (by default `--host 0.0.0.0
  --port 3490 --api-port 3495`).
- `-Stop`: the orderly stop.  It leaves the file `etape-server.stop`, the
  server receives CTRL+BREAK and closes its sessions and its volumes; it
  waits up to `-StopWaitSeconds` (150) and only if it does not end does it
  end the task at once (its volumes are recovered at the next start, as
  after a power cut).  Stopping the task from Task Scheduler or with
  `Stop-ScheduledTask` is that abrupt stop: use `-Stop`.  The same when
  Windows shuts down or restarts, which ends the task's processes without
  notice: `-Stop` first (at its start the server recovers its volumes
  anyway).
- `-Start`; `-Status` (the state, the last result and the end of the
  console file); `-Uninstall` (stops and removes the task; the account,
  the logs, the configuration and the tapes stay: `Remove-LocalUser -Name
  etape` removes the account, if no other installation uses it).
  `-WhatIf` shows what it would do without doing it.

**The web from another machine** (the SSH tunnel and the conditions, in
5.1).  To open the API to the network with TLS the task is registered
again with the new options, in a planned restart (no tape jobs,
`F ETAPESRV,DEACTIVATE` before and `F ETAPESRV,ACTIVATE` after).  From
PowerShell as an administrator, in the server's folder:

1. Note the options it was installed with (the account, `-Configuration`,
   `-Python`, `-LogDirectory` and the server's):
   `Get-ScheduledTask -TaskName 'ETAPE tape server' | ForEach-Object { $_.Principal.UserId; $_.Actions | Format-List Execute, Arguments }`.
   The first line is the account: `etape` needs no option, `LOCAL SERVICE`
   (Windows gives it in its language) is
   `-Account 'NT AUTHORITY\LOCAL SERVICE'`, one that this script made with
   another name is `-Account NAME`, and any other is given again with
   `-Credential`, for which its password is needed.  Without it, `-Install`
   uses `etape`.  `Execute` is `-Python`; in `Arguments`, the folder of
   `--console-log` is `-LogDirectory`, the file after `--` is
   `-Configuration`, and what follows it up to `--log-file`, the server's
   options.
2. The certificate and its key in a folder that only the system, the
   administrators and the task's account (`etape` by default) can read,
   for example `C:\ETAPE\certs`:

   ```
   icacls C:\ETAPE\certs /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" "etape:(OI)(CI)R" /remove:g "*S-1-1-0" "*S-1-5-11" "*S-1-5-32-545"
   ```

3. `-Uninstall` (stops the server in order and removes the task) and
   `-Install` with the same options and, in `-ServerArguments`, the
   earlier ones plus those of the API:

   ```
   .\deploy\windows\install-etape-service.ps1 -Uninstall
   $arguments = '--host','0.0.0.0','--port','3490','--api-port','3495',
       '--api-host','0.0.0.0','--api-tls-cert','C:\ETAPE\certs\api.pem','--api-tls-key','C:\ETAPE\certs\api.key'
   .\deploy\windows\install-etape-service.ps1 -Install -Configuration D:\ETAPE\data\etape.json `
       -Python 'C:\Program Files\Python314\python.exe' -LogDirectory D:\ETAPE\data\logs `
       -ServerArguments $arguments
   ```

4. The firewall rule for the API's port, only from the administrators'
   PCs (2.2, with port 3495 and another rule name), and the web at
   `https://<server>:3495/ui/`.  It does not answer over plain HTTP; the
   tools, as in 5.1, point 6.

### 5.4 Health, readiness and the diagnostic bundle

- `GET /api/v1/health`, no token: the process answers (alive).  `GET
  /api/v1/ready`, no token: 200 only when the server can serve tapes now (ETP2
  listening, the first library open and, with high availability, the node
  holding the epoch); else 503 and the reasons.  Another library whose network
  folder is missing does not change it: `libraries_missing` says how many
  (`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2).  A standby node is alive but not ready: a
  load balancer or an orchestrator sends traffic by `/ready`.
- `python tools/etape_health.py` (or `--ready`) asks them and ends with 0
  or 1.  It finds the API by `--url`, by `ETAPE_API_URL` or, on Linux, by
  the command line of a server running on the machine as the same user
  (or root): a process of another user is never taken, anyone can start
  a program of that name; over https to the machine itself it does not
  verify the certificate (it sends nothing secret).
- What the server watches and who it tells (alerts), and its numbers for
  Prometheus (metrics), with examples in `deploy/monitoring/`:
  `ETAPE_ADMIN_GUIDE.en.md`, 8.2 and 8.3.  Look from outside at `/ready` or at
  the metrics: a server that is dead tells nobody.
- For support, a single zip: `python tools/etape_diag.py --config
  CONFIGURATION.json` (the version, the system, the configuration without
  secrets, what the API says, the free space, the end of the logs and of
  the journals, the names of the state files).  It never holds tape
  images, the user database, the token or keys:
  `ETAPE_ADMIN_GUIDE.en.md`, 8.1.  It sends the API token only over https
  with the certificate verified (`--cafile`) or to the loopback; over https
  to the loopback with a self-signed certificate, `--insecure-loopback`.
  The log it takes is the live one: the `--log-file` of the server's
  command line or of its systemd unit (`/var/log/etape` in the
  installer's layout), else the configuration's; `--log` adds others.

## 6. First activation and check

1. Server ready (`python tools/etape_health.py --ready`: `ETAPE READY:
   OK`) and listening on the address through which z/OS arrives, not only
   on 127.0.0.1 (the first step of Getting started says so).  OAM and
   DFSMSrmm active when there are SMS libraries.
2. `S ETAPESRV` (`ETAP005I READY FOR COMMANDS`) and `F ETAPESRV,ACTIVATE`:
   `ETAP510I` (the units ONLINE), `ETAP014I TCP CONNECTED OK` and, the
   last one, `ETAP010I`.  ETAPE varies its units ONLINE: do not VARY them
   ONLINE by hand.  Almost every ETAPE message has only routing code 11:
   they are seen in SYSLOG or OPERLOG (the SDSF LOG) or on a console with
   routing code 11 (`ETAPE_ADMIN_GUIDE.en.md`, 10).  If it fails, 6.1.
3. `D U,,,dddd,n`: the units `O-NRD`.  `DS QT,dddd,n`: their identity.
4. A job that writes and reads a scratch tape on the ETAPE esoteric
   (below), and the server log with its `ETP2 MNTS` (status 0) and
   `ETP2 MOUNT`.

**The first job.**  The installer writes `zos/ETAPTEST.jcl` for its
libraries: for each one, a step that uncatalogs the data set of the
previous test (`CLEANn`), another that writes three records on a scratch
tape with `UNIT=` its esoteric (`WRITEn`) and another that reads them
(`READn`).  No `STORCLAS`: a stand-alone library stays out of SMS, and an
SMS one is reached through its ACS routines.  Change the data set names
to ones you may create and submit it: every step, RC 0.  By hand, for a
library with the esoteric `ETAPESA`:

```
//ETAPTEST JOB (ETAPE),'ETAPE TEST',CLASS=A,MSGCLASS=X,
//             NOTIFY=&SYSUID
//* Writes and reads one scratch tape with UNIT= the ETAPE esoteric.
//CLEAN1   EXEC PGM=IDCAMS
//SYSPRINT DD SYSOUT=*
//SYSIN    DD *
  DELETE hlq.ETAPE.TEST1 NOSCRATCH
  SET MAXCC = 0
/*
//WRITE1   EXEC PGM=IEBGENER
//SYSPRINT DD SYSOUT=*
//SYSIN    DD DUMMY
//SYSUT1   DD *
ETAPE TEST RECORD 1
ETAPE TEST RECORD 2
ETAPE TEST RECORD 3
/*
//SYSUT2   DD DSN=hlq.ETAPE.TEST1,DISP=(NEW,CATLG,DELETE),
//            UNIT=ETAPESA,LABEL=(1,SL),
//            DCB=(RECFM=FB,LRECL=80,BLKSIZE=8000)
//READ1    EXEC PGM=IEBGENER,COND=(0,NE)
//SYSPRINT DD SYSOUT=*
//SYSIN    DD DUMMY
//SYSUT1   DD DSN=hlq.ETAPE.TEST1,DISP=OLD,UNIT=ETAPESA
//SYSUT2   DD SYSOUT=*
```

With `UNIT=3490` (or no `UNIT=` when reading), z/OS may choose a unit that
is not ETAPE's and the mount stays waiting for an operator (`IEF233A`):
jobs always name the esoteric (`ETAPE_ADMIN_GUIDE.en.md`, 6.4).  In a
stand-alone library the tape keeps its data (PRIVATE): when it is no
longer needed, uncatalog the data set (IDCAMS `DELETE hlq.ETAPE.TEST1
NOSCRATCH`, or the step `CLEAN1` of the next run) and return it to
scratch in the web, on its library's page.

The web's **Getting started** page checks these steps by itself and shows
the ETAPECFG the installer wrote (without it, each library's `UNITS=`
ranges; `ETAPE_WEB_GUIDE.en.md`, 3).

### 6.1 If z/OS does not connect or the ACTIVATE fails

| Message | What it means | What to do |
|---|---|---|
| `ETAP013E SERVER NOT CONNECTED - ACTIVATE TO RETRY` | z/OS has no TCP connection with the server. | The server started (`etape_health.py --ready`) and listening on the address and port of `SERVERIP` and `SERVERPORT` of ETAPECFG (`--host`, `--port`; the first step of Getting started shows them), and its machine's firewall letting that port in from z/OS (2.2).  Then another `F ETAPESRV,ACTIVATE`; no DEACTIVATE is needed.  With `AUTOACT=YES` the message is `ETAP765W`, the checks are the same and ETAPE connects by itself. |
| `ETAP592E UNIT dddd HELO REFUSED ST=n text` | The server refused the session; the text says why. | `SYSTEM IDENTITY REQUIRED`, `INVALID SYSTEM IDENTITY` or `UNKNOWN SYSTEM n`: the system's name is not the server's: fix `SYSTEM=` of ETAPECFG or `systems` of `etape.json`.  `ADDRESS NOT OF SYSTEM n`: z/OS connects from an address that is not in that system's `addresses` in `etape.json`: add it, with the server stopped (`ETAPE_ADMIN_GUIDE.en.md`, 4.2.1).  The server log also gives the address it came from.  `CAPABILITY WORD REQUIRED`: the STC is of a level before the server's: put both at the same level (7). |
| `ETAP716E MACHINE TYPE tttt NOT ALLOWED FOR THIS BUILD - ACTIVATE REJECTED` | The beta activates only on machine type 1090: IBM Z Development and Test Environment or an equivalent environment. | Use it there.  `EMULATOR=NO` is unsupported and at the installation's own risk (2.3). |
| `ETAP104E OCE INSTALLATION CHECK FAILED` (with `ETAP105I` and `ETAP082E`) | ETAPE's `IFG019VM` is not the single module on OCE_VOLUMEMOUNT, OCE_FILESTART and OCE_FILEEND, or it is inactive; `ETAP757E` says in which one and what is wrong. | With the STC stopped (`P ETAPESRV`), `SET PROG=xx` or the `SETPROG` commands of section 4; `D PROG,EXIT` of each one must show a single `IFG019VM`.  Then `S ETAPESRV` and `F ETAPESRV,ACTIVATE`.  The commands of section 4 are the ones for after an IPL: if `IFG019VM` is already on OCE_FILESTART or OCE_FILEEND, the three `SETPROG EXIT,DELETE` of 7.2 go first.  **If `ETAP757E` says `INACTIVE`**, `SETPROG EXIT,MODIFY,EXITNAME=` the exit `,MODNAME=IFG019VM,STATE=ACTIVE` is enough, and the ACTIVATE again in the same STC: it deletes nothing, so it is also valid if the previous STC ended badly.  If the previous STC ended badly (CANCEL, ABEND) since the last IPL and no other has activated after it, only add the exits that are missing (`SETPROG EXIT,ADD`), without deleting any `IFG019VM`; with `ETAP504E`, `ETAP507E` or `ETAP571E`, section 7, "Keep the previous library".  If `ETAP105I` says `S=10`, do not reload anything: the same section.  With `S=11` the exits are right and 13 KB of fixed ECSA are missing for the copy of the module: free ECSA and give the ACTIVATE again; nothing changed. |
| `ETAP517W UNIT dddd NOT CONNECTED TO A SUBCHANNEL` | The unit is in the IODF but has no subchannel; the others go on. | On IBM Z Development and Test Environment, its line in the device map (`DEVMAP_EXAMPLE.txt`); then restart the environment with that map and IPL (2.1). |

## 7. Updating to a new version

The z/OS part and the tape server are always at the same version: they
are updated together and, when needed, go back together.  Never a z/OS
version with the server of another (the web is the server's).  Each z/OS
version comes in its own XMIT and is received into a new library; the
previous one stays, for going back, and so does the folder of the
server's previous installation.

### 7.1 Both sides, in order

Before, with ETAPE in service: read the release notes (they say whether
`IFG019VM`, `ETAPUX20`, the service or the data change, and any other
step) and prepare the new z/OS library (7.2, points 1 and 2).  Then:

1. No tape jobs on the ETAPE units, and no isolated unit: if
   `F ETAPESRV,STATUS` says `ETAP307W` or `ETAP599W`,
   `F ETAPESRV,RECOVER,UNIT=ALL` until none is left
   (`ETAPE_ADMIN_GUIDE.en.md`, 9.4).  An isolated one gives no service until
   its RECOVER and, when going back to 0.1.1 or 0.1.0 (7.3), their ACTIVATE
   can be refused after the exits are reloaded (`S=10`: "Keep the previous
   library", last point).
2. `F ETAPESRV,DEACTIVATE`: wait for `ETAP011I` or for its refusal, and do
   not cancel ETAPESRV while it runs (up to 0.1.2 that can need an IPL).
   If it is refused, do not go on: `ETAPE_ADMIN_GUIDE.en.md`, 9.4, still with
   the version in service, and then the DEACTIVATE again.  After `ETAP011I`,
   `P ETAPESRV`.
3. Stop the tape server: `systemctl stop etape-server` (Linux),
   `.\deploy\windows\install-etape-service.ps1 -Uninstall` (Windows, in
   PowerShell as an administrator and once the options it was installed with
   are noted: 5.3, "The web from another machine", point 1; it stops it in
   order and removes the task) or
   `docker stop -t 120 etape-server` (Docker: 120 s for the orderly
   stop; without `-t`, a container made without the `--stop-timeout` of 5.2
   is ended after 10 s).  If it does not end and there is a network folder,
   `ETAPE_ADMIN_GUIDE.en.md`, 4.3.2.
   With `ha`, stop both nodes, first the one that waits: if only the one that
   serves is stopped, the other takes the service at once, with the previous
   version.  Replace the folder in both (point 5) and, in point 6, start one
   first and, when it serves, the other.
4. The backup of section 8: with the server already stopped, 8.4 (without
   starting it again).  `etape_backup.py` (8.3) is not in 0.1.6 nor earlier: to
   use it, run it from the folder of the new version, before replacing anything.
5. Replace with the new version's, in the same folder (the service's paths do not
   change), the `VERSION` file at its root (the server reads its version from it:
   the one of **About** in point 8), `python_server/`, `web/dist`, `tools/`,
   `deploy/` and `docker/` with `.dockerignore`, after keeping a copy of the
   previous installation's folder (for example `/opt/etape` as `/opt/etape-0.1.6`).
   The data folder is not touched.  On Linux, with a unit installed before 0.1.9,
   copy into `/etc/systemd/system/etape-server.service` the six lines of
   `ETAPE_ADMIN_GUIDE.en.md`, 2.4, and `systemctl daemon-reload`: without them the
   tapes are served, but the planned restart is refused.  In Docker, the new image
   is built from that folder once replaced (its `VERSION` goes into the image) with
   its version (`docker build ... -t etape-server:0.1.10`), and a new container with
   the same volume (`docker rm etape-server` and the same `docker run` with the new
   image and, if it did not have them, the `--hostname`, the `--restart`, the
   `--stop-timeout` and the `-e ETAPE_SUPERVISOR=docker:1` of 5.2, which the command
   of 0.1.6 did not have; if it had `-e TZ=`, with it too); the previous image
   stays.
6. Start the server (`systemctl start etape-server`, the `docker run` or, on
   Windows, `-Install` with the account and the options noted: it looks again at who can read
   the data and change the programs) and `python tools/etape_health.py
   --ready`: `ETAPE READY: OK` (in Docker, with `docker exec`, 5.2; with the
   API on TLS or on another port, with its `--url`, 5.1, point 6).
7. On z/OS, with the STC stopped: 7.2, points 3 to 5.
8. `S ETAPESRV` and `F ETAPESRV,ACTIVATE`.  `ETAP010I` gives the version
   of the z/OS part, and the web's **About** page the server's: both the
   same.

### 7.2 The z/OS part

1. Download, verify and receive the new version's XMIT (section 3) into
   a new library, for example `hlq.ETAPE.V0110.LOADLIB` for 0.1.10, and
   APF-authorize it (section 4, point 1).
2. Read the release notes: they say whether `IFG019VM` or `ETAPUX20`
   change, and any other step.
3. With the STC stopped (7.1, point 2), put the new library in everything
   that names the ETAPE one: the `STEPLIB` of the `ETAPESRV` procedure,
   that of the last step of `SCRDELTA` and `SCRFULL`, PROGxx (its APF list
   and, in the installer's `PROGET`, also the `DSNAME` of each `EXIT ADD`)
   and the `DSNAME=` of the `SETPROG EXIT,ADD` of "After each IPL"
   (and the LLA refresh only if the library is under LLA: section 4, "LLA").  An
   `EXIT ADD` left with the previous library loads its `IFG019VM` at the
   next IPL, and no message says so.
4. The exits that change (below), with the STC stopped.
5. `SCRDELTA` and `SCRFULL`, if the installed ones do not have
   `RPTEXT TZ(UTC,+00:00)` in the EXTRACT step: replace both with those of
   the new version and put the installation's names and condition back in
   them (section 4, point 4).  With the earlier ones the server still works,
   but it leaves more returned volumes PRIVATE.  A job of your own:
   `ETAPE_ADMIN_GUIDE.en.md`, 6.3.

- If `IFG019VM` changes (the release notes say so): with the STC stopped,
  ETAPE's three `SETPROG EXIT,DELETE` and the three `ADD` of section 4 with
  the new library, before the `S`.  The check: the six commands answer
  `CSV420I`, and `D PROG,EXIT,EN=OCE_VOLUMEMOUNT,DIAG` (and the same with
  `OCE_FILESTART` and `OCE_FILEEND`) shows a single `IFG019VM`.  The
  ACTIVATE also says `ETAP107I OCE PROVIDER REPLACED - NEW COPY OF IFG019VM`
  if the module is a different one.  It does not appear if it is the same
  one, nor, in the first update from 0.1.4 or earlier, if z/OS loads it where
  the previous one was, and that is not an error.  If the reload is
  forgotten, no message says so: this version accepts the copy of an earlier
  one, and what `IFG019VM` fixes is then missing.  That check is the only one.
  Between versions that are not compatible, the ACTIVATE is refused with
  `ETAP507E`, `ETAP504E` or `ETAP571E`.  No IPL.
  The STC must have stopped after a normal DEACTIVATE (`ETAP011I`);
  if it ended badly, the order is another one (7.3, "Keep the previous
  library").  A new version may leave a new pass-through block in CSA until
  the IPL (`ETAP569I`; section 2.1), and a different `IFG019VM`, its copy
  (13 KB).

  ```
  SETPROG EXIT,DELETE,EXITNAME=OCE_VOLUMEMOUNT,MODNAME=IFG019VM
  SETPROG EXIT,DELETE,EXITNAME=OCE_FILESTART,MODNAME=IFG019VM
  SETPROG EXIT,DELETE,EXITNAME=OCE_FILEEND,MODNAME=IFG019VM
  ```

- If `ETAPUX20` changes:
  `SETPROG EXIT,DELETE,EXITNAME=EDG_EXIT200,MODNAME=ETAPUX20` and the ADD
  with the `DSNAME=` of the new library (it reads the module from the
  library, without LLA).
- From a build before the name/token pairs `ZETECT`, `ZETCHN` and
  `ZETLDGR1` (the release notes say so): no IPL, if that build already
  created `ZETAPEGN` (every beta build does); otherwise, an IPL first.
  `IFG019VM` and `ETAPUX20` change: both reloads above are mandatory,
  forward and back (7.3), and afterwards
  `D PROG,EXIT,EN=OCE_VOLUMEMOUNT,DIAG` (and the same with
  `OCE_FILESTART` and `OCE_FILEEND`) shows a single `IFG019VM` in each
  exit.  The first ACTIVATE says `ETAP567I` and `ETAP743I` and takes
  about 3.1 MB of fixed ECSA for the channel core, once per system
  until the IPL.  The former pairs stay until the IPL; nothing needs to
  be done with them.
- If the version has a new channel core (the release notes say so), its first
  ACTIVATE takes about 3.1 MB of fixed ECSA for it, once.  The previous one
  stays until the IPL and is used again when going back.  Without that ECSA the
  ACTIVATE is refused (`ETAP333E`).
- A restart of the tape server does not require reloading any exit.

### 7.3 Going back, both together

Going back to the previous version is the same as 7.1, with the previous
pieces and both sides at once:

1. No tape jobs and no isolated unit (7.1, point 1).  With RMM libraries,
   look first at the retained volumes (`ETAPE_ADMIN_GUIDE.en.md`, 6.5):
   cancel the open replacement orders, give the RMM commands of each answer
   and wait until the step of each volume whose order was cancelled is `hold`
   (`observed`, if it has a `HOLD` of the installation's).  Take each `DIRTY` volume
   with a `HOLD` of the installation's back to its last committed file, or
   turn `rmm_agent` off before starting the earlier server: one earlier than
   0.1.3 takes that `HOLD` off, and RMM can then release the volume.
   To go back to 0.1.3 or earlier with `cloud` in the configuration, bring every
   tape to the disk now, with
   the server still running (`ETAPE_ADMIN_GUIDE.en.md`, 4.3.3, "Taking the
   cloud out").
   Then `F ETAPESRV,DEACTIVATE` and `P ETAPESRV`; stop the server.
2. Put back the previous installation's folder (the copy of 7.1, point 5; in Docker,
   a container with the previous image and the same volume). Only if the release
   notes say that the new version changes the data, also the copy of the data folder
   (section 8): what was written after that copy is not in it. 0.1.3 and earlier do
   not start with the keys `cloud` and `storage` in the configuration: take them out
   first (`cloud`, only with every tape on the disk: point 1).  If a library is on a
   NAS, they also start there, but without the protections of
   `ETAPE_ADMIN_GUIDE.en.md`, 4.3.2: a restart of the file server could lose data
   that a job took as good.  With the server stopped, first copy the whole folder of
   that library to a local disk and put that one in its `tape_directory`. 0.1.7 and
   earlier do not start while the folder of a library is missing: if there is one on
   a NAS, put back in the service the lines that wait for it
   (`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2, `ExecStartPre=` and `TimeoutStartSec=`). 0.1.8
   and earlier do not start with these keys in the configuration: `security`,
   `journal_reads`, `tls` and `tls_names` of a system, `refuse_scratch_percent` of
   `disk_space` (also in a library) and, in `alerts`, `heartbeat_minutes` and the
   names of `mute` that are new (`ETAPE_ADMIN_GUIDE.en.md`, 8.3); nor with the
   options `--etp2-tls-cert`, `--etp2-tls-key` and `--etp2-tls-client-ca` in the
   command of the server.  0.1.7 and earlier, nor with `metrics`, `alerts` and
   `--instance-name`.  Take them out first; TLS, on z/OS too
   (`ETAPE_ADMIN_GUIDE.en.md`, 4.5.2, "Going back").  The users are good as they
   are. With RMM libraries, if the `SCRDELTA` and `SCRFULL` of that version do not
   have `RPTEXT TZ(UTC,+00:00)`, its server reads the time they send in its own time
   zone: before starting it, the server, or the container (`-e TZ=`, 5.2), must have
   the time zone of z/OS, daylight saving time included.
3. Start the server and `python tools/etape_health.py --ready`.
4. On z/OS, the previous library: the `STEPLIB` of `ETAPESRV` and that of the last
   step of `SCRDELTA` and `SCRFULL` (7.2, point 3), PROGxx (the APF list
   and the `EXIT ADD` of `PROGET`) and, if its exits are different, the
   `SETPROG` with its `DSNAME=` (7.2).  With the
   `ETAPSCRD` of 0.1.7 or later and an older `ETAPESRV`, those jobs end RC 8 with
   `ETAP758W` whenever they send a notice, although the server answered.  Also the
   previous `SCRDELTA` and `SCRFULL`, if the new version changed them (7.2,
   point 5): an earlier server refuses the time of the new ones, and the STC
   stops every scratch notification for a minute at each refusal.
5. `S ETAPESRV` and `F ETAPESRV,ACTIVATE`: both versions the same again.
   A version that does not know `AUTOACT` says `ETAP007W` with the new
   procedure and starts inactive: give the ACTIVATE by hand.  If its own
   procedure is put back, take `AUTOACT` out of every `S ETAPESRV` that the
   system gives: with that procedure the start ends in a JCL error
   (`IEFC657I`).

### Keep the previous library

Do not delete the library of the version in service, nor the copy of the
server's previous installation, until the new version has done a normal
`F ETAPESRV,DEACTIVATE` (`ETAP011I`).

- **If the STC of the version in service ended badly** (CANCEL, ABEND)
  and it has not been started again, do not start with the new version.
  First a cycle with the version that died and the exits as they are, with
  no `SETPROG`: `S ETAPESRV` and `F ETAPESRV,ACTIVATE` (the new STC
  reclaims the one that died and frees its units; if it leaves one isolated,
  7.1, point 1), then `F ETAPESRV,DEACTIVATE` and `P ETAPESRV`.  Then, the
  update above with the new version.
- **If that version does not get to activate**, `F ETAPESRV,DEACTIVATE`
  without ACTIVATE, with no ETAPE unit allocated to a job.  If it answers
  `ETAP096I STARTIO HOOK REMOVED`, that is enough only if no job was waiting
  on an ETAPE unit when it ended badly and `F ETAPESRV,STATUS` says no
  isolated unit: go on with the update.  Otherwise, do not reload the exits:
  correct the cause, give the ACTIVATE again with them as they are
  (`RECOVER,UNIT=` is refused in that state) and then 7.1, point 1.
  If not (`ETAP622W` with `R=2`), the ACTIVATE was refused before it
  reclaimed the STC that died, for example for a mistake in ETAPECFG:
  correct what its message says and give the ACTIVATE again
  (`ETAPE_ADMIN_GUIDE.en.md`, 9.4).  0.1.1 and 0.1.0 say `ETAP250E` there
  instead of `ETAP622W`, and ETAPE is out of the I/O path until the next
  good ACTIVATE; their DEACTIVATE answers `ETAP084W`, and `P ETAPESRV`,
  `ETAP240W`.  Correct the cause and give `F ETAPESRV,ACTIVATE` again as
  soon as possible; if it is in ETAPECFG, `C ETAPESRV` (it changes nothing
  of the one that died), correct it, `S ETAPESRV` and
  `F ETAPESRV,ACTIVATE`.  If it says `ETAP105I` with `S=10`, the point about
  `S=10`, below.
- **Why.**  When the STC dies, ETAPE leaves its part in the I/O path so
  that no job is left waiting: the I/O to an allocated ETAPE unit ends
  with its I/O error.  Only a version compatible with the one that died
  can reclaim or remove that part.  A version that changes it refuses it:
  its ACTIVATE answers `ETAP297E OWNER RECLAIM RETAINED` and `ETAP082E
  ACTIVATE FAILED`, or `ETAP713E ANOTHER STARTIO HOOK`, and its
  `F ETAPESRV,DEACTIVATE` without ACTIVATE answers `ETAP084W NOT ACTIVE -
  IGNORED`.
- **If the new version was already started and one of those messages
  appears:** `P ETAPESRV` (after `ETAP297E` it can be refused, with
  `ETAP252E` and `ETAP240W`: then `C ETAPESRV`, which changes nothing of the
  one that died), go back to the previous library (its `STEPLIB`), do the
  cycle of the first point with it, with the exits as they are, and then go
  back to the new version.  Only if that ACTIVATE says that the exits are
  those of another version (`ETAP504E`, `ETAP507E` or `ETAP571E`):
  `P ETAPESRV` (if it answers `ETAP240W`, `C ETAPESRV`), the three
  `SETPROG EXIT,DELETE` and the three `ADD` of section 4 with the
  previous library, and `S` and `ACTIVATE` again (if the
  one that died is 0.1.1 or 0.1.0, the point about `S=10`, below).  No IPL
  is needed; without the previous library, on the other hand, it would be
  the only way out.
- **When the three exits are reloaded if the STC ended badly.**  In this
  order:
  1. `S ETAPESRV` and `F ETAPESRV,ACTIVATE` with the exits as they are.
  2. Later, and only if another `IFG019VM` has to be loaded, the normal
     order: no tape jobs and no isolated unit (7.1, point 1),
     `F ETAPESRV,DEACTIVATE` (`ETAP011I`), `P ETAPESRV`, the three
     `SETPROG EXIT,DELETE` and the three `ADD` (the check, in 7.2),
     `S ETAPESRV` and `F ETAPESRV,ACTIVATE`.

  **Never a `SETPROG EXIT,DELETE` nor a `SET PROG=xx` for these exits with
  ETAPE active**: they take the copy of `IFG019VM` in use out of storage,
  and whatever is inside it fails.  The only command given with ETAPE
  active is the one that repairs the exit named by `ETAP755E`
  (`ETAPE_ADMIN_GUIDE.en.md`, 9.8).  Not with the STC dead and no active replacement either, except
  in these cases: the exits of another version (`ETAP504E`, `ETAP507E` or
  `ETAP571E`, the point above), the `S=10` of 0.1.1 and 0.1.0 (the next
  point) and, since 0.1.2, exits that are missing or inactive (`ETAP104E`
  without `S=10`), which are added or made active (`STATE=ACTIVE`; section
  6.1, `ETAP104E`) before giving the ACTIVATE again.
- **If they were already reloaded before that ACTIVATE.**  0.1.2 and later
  accept the new copy: the ACTIVATE goes on (`ETAP107I`; 7.2).  0.1.1 and
  0.1.0 refuse every ACTIVATE with `ETAP104E` and `ETAP105I` with `S=10`;
  their library does not fix it, nor does reloading the exits again.  The
  way out without an IPL is a later version, started directly and without
  the cycle of the first point: 7.1 from point 3, with its exits.  Before
  that, the STC of the refused ACTIVATE has to end: `P ETAPESRV` is refused
  there (`ETAP240W`), so `C ETAPESRV`, which changes nothing of the one that
  died.
- **If it is this version that answers `S=10`**, a program is still inside
  ETAPE: repeat `F ETAPESRV,ACTIVATE` after a few seconds (if it does not
  stop, `ETAPE_ADMIN_GUIDE.en.md`, 9.7).  Isolated units do not cause it:
  they are recovered after that ACTIVATE.
- **If it is 0.1.1 or 0.1.0 after a normal DEACTIVATE**,
  `F ETAPESRV,STATUS` in that same STC:
  - **If there are isolated units** (`ETAP307W U=dddd PH02 ISOLATED`, or
    `ETAP599W nnn UNITS IN PH02` with more than 8), repeating the ACTIVATE
    does not help: `F ETAPESRV,RECOVER,UNIT=ALL` (`ETAP596I` counts the ones
    recovered, `CLEARED`, and the ones refused, `REFUSED`) and then
    `F ETAPESRV,ACTIVATE`.  With ETAPE inactive, the RECOVER needs each unit
    offline and free, as the DEACTIVATE leaves it.  If it refuses one,
    `RECOVER,UNIT=dddd` says why: `ETAP447E`, it is not offline and free;
    `ETAP448E`, the next case.
  - **If not**, a program is still inside ETAPE: the point above.

## 8. Backup and restore

There are three ways to make the backup.  The first two do not stop the tapes:

| Way | When it suits | Section |
|---|---|---|
| A snapshot of the disk | The disk can make one (LVM, the volume snapshots of Windows, a NAS, a virtual machine). | 8.2 |
| `etape_backup.py` | Always: it asks nothing of the disk, copies only what changed and checks each tape. | 8.3 |
| To copy the folder with the server stopped | Once, before a big change. | 8.4 |

**Never copy the folder while the server runs** with `cp`, `rsync`,
`robocopy` or a backup program that takes no snapshot: it reads each file at a
different moment, and a tape and its journal of two moments do not match.  When
that is restored, the server would retain those that were being written.

### 8.1 What has to be copied

**The whole data folder** (the installer's: `/srv/etape`, on Windows
`%ProgramData%\ETAPE`):

- `etape.json` and `etape.json.prev` (the configuration and the copy the
  API keeps before changing it), `setup-answers.json` (the installer's
  answers), `zos/` (the z/OS files) and `logs/` (optional).
- Each library folder: the images `*.aws`, `etape-state/` (the volumes'
  journals, the indexes, the fingerprints, the scratch state or the
  stand-alone catalog and their journals) and `quarantine/` (optional:
  what waits to be deleted).
- In the primary library (the first one of `etape.json`), also, inside
  its `etape-state/`: `admin/` (the users, `etape-users.db` with its
  `etape-users.db-wal` and `etape-users.db-shm` when they are there, the
  administration journal `etape-admin-*.jsonl` and the registered servers
  `etape-peers.json`), `audit/` (the audit trail), `.etape-has-users` and `.etape-api-token`
  (the tools' key).

**And what is outside that folder:**

- The whole folder of each library whose `tape_directory` is somewhere else (a
  NAS, for example).
- The files that the configuration names, if they are elsewhere: the
  `token_file` of `metrics`; the `secrets_file` and the `ca_file` of each
  destination of `alerts`; the `credentials_file` and the `ca_file` of `cloud`.
- The API's TLS certificate and key (5.1) and, with `tls` in a system, the three
  files of `--etp2-tls-cert`, `--etp2-tls-key` and `--etp2-tls-client-ca`
  (`ETAPE_ADMIN_GUIDE.en.md`, 4.5.2).
- The service definition: the unit
  `/etc/systemd/system/etape-server.service` and, if they are there, its folder
  `etape-server.service.d`, `etape-mount.service` and the line of `/etc/fstab`
  of a network folder; or the account and the options of the Windows task
  (5.3):
  `Get-ScheduledTask -TaskName 'ETAPE tape server' | ForEach-Object { $_.Principal.UserId; $_.Actions | Format-List Execute, Arguments }`.

With `cloud`, the tapes that are only in the cloud are not in the backup:
their image is in the bucket.  Do not delete there the copies that a backup
needs.

The backup holds the users, the keys and the passwords of the server: keep it
where only those who administer it can read it.

### 8.2 A snapshot of the disk

The server does not tell z/OS that a tape is written until it is on the disk.
So the disk, at any instant, is the one that a power cut would leave, and the
server knows how to start from there: each tape has all that was committed, and
those that a job was writing are retained at their last committed file (8.5,
point 8).

What it needs:

- **The whole folder of each library in a single volume**, and that volume in a
  single snapshot: the images and `etape-state/` go together.
- Two libraries on two disks may have a snapshot each, of two moments: neither
  needs the other.  The users and the audit trail are those of the primary one.
- What is outside the folder (8.1) is copied apart.
- A snapshot on the same disk is not a backup: it is lost with it.  It has to be
  taken somewhere else, and `etape_backup.py` does that, reading from it.

**Linux with LVM**, with the tapes in `/srv/etape` (the volume `vg0/etape`, with
free space in `vg0` for what is written while the snapshot is there):

```
lvcreate --snapshot --size 20G --name etape-snap vg0/etape
mount -o ro /dev/vg0/etape-snap /mnt/snap          # XFS: -o ro,nouuid
python3 tools/etape_backup.py copy --config /mnt/snap/etape.json --to /mnt/nas/etape
umount /mnt/snap
lvremove -y vg0/etape-snap
```

**Windows**: a backup program that uses the volume snapshots (VSS) or, on
Windows Server, `diskshadow` as administrator, with the tapes on `D:`:

```
set context persistent
add volume D: alias etape
create
expose %etape% S:
```

The snapshot is at `S:` and is copied with `etape_backup.py`
(`--config S:\ETAPE\etape.json`); afterwards, in `diskshadow`,
`delete shadows exposed S:`.

In both cases, with the configuration of the snapshot, the program reads from it
the libraries whose `tape_directory` is relative.  For one with a full path it has
to be told where it is in the snapshot: `--library LIB3490=/mnt/snap/lib3490`.
Otherwise it reads it from the disk in use, which is also valid (8.3).

**A NAS**: its own snapshot of the shared folder.  **A virtual machine**: that of
the machine with all its disks.

### 8.3 `etape_backup.py`: the backup without a stop and without a snapshot

```
python tools/etape_backup.py copy --config /srv/etape/etape.json --to /mnt/nas/etape
python tools/etape_backup.py copy --config /srv/etape/etape.json --to /mnt/nas/etape --keep 30
python tools/etape_backup.py list /mnt/nas/etape
python tools/etape_backup.py verify /mnt/nas/etape
```

- `--to` is a folder of its own, empty the first time, **on another disk or on a
  NAS**.  Run it with the server's account (on Linux,
  `sudo -u etape python3 ...`) or with another one that can read its folders.
- It reads each tape and compares it with the SHA-256 sum of its journal.  One
  that a job has is left for the end and, if it is still in use, is copied as it
  was at its last committed file, even if the job goes on adding files to it.  One
  that is written again from its beginning while it is read is looked at again, up
  to five times; if that does not end, it counts as one that cannot be copied
  (below).  It does not take the server's lock nor write anything in its folders.
- The first copy is whole.  The next ones read and write only the tapes that
  changed, each one whole.  Any of them can be restored alone.
- It also takes the state of the libraries, the users, the configuration and the
  files that it names.  Any other one (the certificate and the key of the API, the
  three of `--etp2-tls-*`, `setup-answers.json`), with one `--also FILE` for each.
  It does not take the quarantine, `logs/`, `zos/` nor the service definition.
- It reads 100 MB a second at most, to leave disk for the jobs.
  `--mb-per-second` changes it; 0 is no limit.
- It never deletes anything, except with `--keep N`: after a copy with no
  failure, it leaves the last N and removes the tapes that only the ones before
  had.  While a `verify` or a `restore` reads that folder it removes nothing, and
  says so.
- If a tape cannot be copied (its image or its journal is damaged, its folder does
  not answer), the copy keeps the one that the copy before had, says so (`NOT
  RIGHT`) and ends with status 1.  Exit status: 0, all is right; 1, something is
  not right; 2, the order is not correct.
- A tape that did not change is not read again, neither in the server nor in the
  folder of the copies.  A disk of the server that is failing is found by the
  periodic image scrub, which has to be turned on (`image_scrub`:
  `ETAPE_ADMIN_GUIDE.en.md`, 6.5); one of the copies, by `verify`.

Run it every day (cron, a systemd timer or the Task Scheduler) and raise an alarm
if it does not end with 0.  `verify` reads the whole copy and compares it: once a
month.

**If `verify` says that a tape of the copy is damaged (`DAMAGED`)**, every copy
that has that same image is, and the daily ones do not mend it: they count the tape
as one that did not change.  Run once

```
python tools/etape_backup.py copy --config /srv/etape/etape.json --to /mnt/nas/etape --check
```

which also reads what was copied already and writes again, from its tape, the
damaged image: with that, every copy that has it is good.  If the tape has changed
since, the new copy already has another image and the damaged one cannot be mended.
And look at the disk of the copies, which has lost data.

In a container, with another folder mounted (`-v /mnt/nas/etape:/backup` when the
container is created, with access for uid 1000):

```
docker exec etape-server python /app/tools/etape_backup.py copy --to /backup
```

And to restore it in a new volume, before the server is created:

```
docker run --rm -v etape-new:/data -v /mnt/nas/etape:/backup --entrypoint python \
  etape-server:0.1.10 /app/tools/etape_backup.py restore /backup /data
```

### 8.4 With the server stopped

Meanwhile it serves no tape.  With no tape jobs, `F ETAPESRV,DEACTIVATE`,
stop the server (7.1, point 3; on Windows, here with `-Stop`, that keeps the
task, and not `-Uninstall`), copy all of 8.1, start it (on Windows, `-Start`) and
`F ETAPESRV,ACTIVATE` in the same STC (no `P` nor `S`).

### 8.5 Restore, step by step

1. **The old server must not be running**, nor able to start by itself.  With
   `ha`, both nodes stopped.
2. **Bring the backup.**
   - One of `etape_backup.py`, to a folder that is empty or new.  On Linux, the
     folder is made and given to the service's account **before** (on a new machine,
     create the account as in 5.1), and so is that of each library that is outside
     it.  Run by root, the restore gives all that it brings to the owner of the
     folder (if root has no rights on the NAS, with `sudo -u etape`):

     ```
     sudo install -d -o etape -g etape -m 0750 /srv/etape
     sudo python3 tools/etape_backup.py restore /mnt/nas/etape /srv/etape
     ```

     Do not change the owner afterwards, not even to the same one, as the recipe of
     5.1 and the installer do: it changes a time of each file that the server looks
     at, and the first start would read all the tapes.  On Windows the second order is
     enough, with `python` and its paths.

     It brings the last copy, or the one of `--copy STAMP` (`list` shows them).
     It never writes over anything.  It compares each file as it writes it and
     leaves the configuration for the end.  A library with a full path in
     `tape_directory` goes to that path, or to the one given with
     `--library LIB3490=/another/folder`.  The files that were outside the
     folder are left in `other-files/`, and it says where each one went.  A tape
     that is damaged in the copy is not brought, and it says which other copy has
     another image of it.
   - From a snapshot, or a copy made with the server stopped: the data folder,
     and each library's folder that is outside it, on the same paths (or on
     another with the same layout: `tape_directory` is relative to
     `etape.json`).  Afterwards, on Linux, `chown -R etape:etape /srv/etape` (the
     service's user).
3. **The permissions, on Windows**: `-Uninstall` and `-Install` again with the
   same options (5.3: it gives the account Modify on the folders and takes them
   from the other users of the machine), or the `icacls` of 5.3: a folder that is
   made again has the access of its disk.
4. **What was outside**: the certificates, the key files and the service, as they
   were.  If the server is started by hand or in a container, without `--log-file`,
   also the folder of the log that the configuration names (the installer's: `logs`,
   in the data folder), empty and of the service's account: the backup does not
   bring it, and without it the server does not start (`CANNOT OPEN THE LOG FILE`).
5. **Check** all the tapes before the start:
   `python tools/etape_backup.py verify /srv/etape/etape.json`.  It says which are
   good, damaged or missing, and changes nothing.  It reads all the tapes: it is
   needed with a snapshot or a copy of the folder; `restore` already compared each
   one as it wrote it.
6. **With `cloud`**, a tape written after the backup may be in the bucket, newer than
   the one of the backup.  It is brought now, before the start: move its image and
   its journal away and `etape_cloud.py ... rebuild LIBRARY VOLSER --into FOLDER`
   (`ETAPE_ADMIN_GUIDE.en.md`, 4.3.3).  The list of 8.6, point 2, says which ones.
7. **Start** the server, wait for `python tools/etape_health.py --ready` (with the
   API on TLS, with its `--url`: 5.1, point 6) and `F ETAPESRV,ACTIVATE`.  If the
   folder was restored without `etape_backup.py`, the first start reads all the
   tapes to check them, at the speed of the disk: with many terabytes it takes
   hours, and until then it serves no tape.  If the backup was made with the
   server running, the alert `server.unclean_stop` of that first start is normal.
8. **The retained tapes** (the web, Retained volumes): they are those that a job
   was writing at the moment of the backup.  That job no longer exists for the
   server: take each one back to its last committed file
   (`ETAPE_ADMIN_GUIDE.en.md`, 6.5).
9. With `ha`: start one node first and, when it serves, the other.  A copy of
   `etape_backup.py` does not say which node was serving, and the first one that
   starts serves.  A snapshot does say it: start that node first or, if it no
   longer exists, do the take-over on the other (`ETAPE_ADMIN_GUIDE.en.md`, 4.4).

### 8.6 What to look at on z/OS and in RMM afterwards

What was written after the backup is not on the restored tapes, but z/OS and RMM
believe that it is.  Before running the jobs again:

1. **RMM libraries: run `SCRFULL`** (section 4, point 4).  The backup's
   scratch state is older than RMM's: the volumes RMM returned to scratch
   later are not in it.
2. **Find the data sets written after the backup** (if it was made from a snapshot,
   after the snapshot).  With the day of the backup, in the time of z/OS (the name of
   the copy is the UTC time); RMM gives those that were last written on that day or
   later:

   ```
   RMM SEARCHDATASET OWNER(*) WRITEDATE(START(2026/365)) LIMIT(*)
   ```

   Of those, the ones on ETAPE volumes **are not on their tape**, or what is on it
   is what was there before (those of the very day of the backup, according to the
   time).  They have to be created again with the job that made them.  Those no
   longer needed, take them out of the z/OS catalog.
3. **The new ones and the extended ones.**  The list of point 2 also gives the data
   sets extended with `DISP=MOD`: they keep their creation date and on the tape they
   are as they were before they were extended, so only the last part is missing.  To
   know which ones are new, the same search with `SINCE` and the day *before* the
   backup, `RMM SEARCHDATASET OWNER(*) SINCE(2026/364) LIMIT(*)`: it gives those
   created after the date that is given, and the ones that are not in it are the
   extended ones.  On a tape to which a job added files, the earlier ones are still
   good.
4. **Volumes that were scratch in the backup and now hold data for RMM**: in the
   backup they are empty or with what was there before.  They are in the same
   list.  RMM does not let them be used as scratch until it releases them, and
   that must not be forced.
5. **DFSMShsm**, if it migrates or makes backups to these tapes: what it moved
   after the backup is not on them, and its records say that it is.  Stop its
   recycle and follow IBM's manual (*DFSMShsm Storage Administration*, the chapter
   *Data recovery scenarios*).  Do not run `AUDIT MEDIACONTROLS` without having read
   it: on an overwritten migration tape, IBM warns that it removes all the data.
6. **Stand-alone libraries**: the catalog (which ones are scratch) and the
   tapes are those of the backup.  A volume written later may show as scratch:
   mark it private if it is going to be looked into.  The z/OS catalog may still
   point at data sets on those tapes.

### 8.7 If the whole disk is lost and there is no cloud

- **With a backup**: it is the restore of 8.5, on a new disk or a new machine, and
  then 8.6.  What is lost is what was written since the last backup: that is why it
  should be made every day, and on another machine.
- **With the cloud**: the tapes that were copied are built again from the bucket
  (`ETAPE_ADMIN_GUIDE.en.md`, 4.3.3).  The users and the configuration are not
  there: this backup is needed too.
- **With no backup and no cloud**, the tapes cannot be recovered.  Before creating
  the libraries again, take from RMM (or from the z/OS catalog) the list of the
  data sets they had, to create them again and take the others out of the catalog.
  With the new, empty libraries, decide in RMM what to do with each volume: until
  RMM releases it, it is not used again.

**Change the keys and the passwords** if the disk, or the backup, may be in other
hands (a theft, a disk that is returned without being erased).  All this was on it:

| What | How it is changed |
|---|---|
| The users' passwords | `python tools/etape_users.py --config FILE passwd NAME`, one by one. |
| The service keys and the personal ones | `etape_users.py ... revoke-keys NAME` and then `key NAME --file FILE`; those of `etape-tools`, in the token file. |
| The API token (a server with no users) | With the server stopped, remove `etape-state/.etape-api-token` of the primary library: the start makes a new one. |
| The keys of the other servers (`etape-peers.json`) | Revoke them on each of those servers and register them again with the new one. |
| The metrics token | Write another one in its `token_file`, and in the program that reads them. |
| The secrets of the alerts | Change them where they are received and in each `secrets_file`. |
| The key of the cloud store | Create another one at the provider, put it in `credentials_file` and delete the old one. |
| The API's certificate | Ask for another one with a new key and revoke the old one. |

The tapes are not encrypted: whoever has the disk can read their data.  Tell the
owners of that data too.

### 8.8 How often to try a restore

A backup that was never restored is not known to be good.  Try it **every three
months**, and after changing the version, the disk, the machine or the way the
backup is made:

1. On another machine, or in another folder of this one:
   `python tools/etape_backup.py restore /mnt/nas/etape /trial/etape --library LIB3490=/trial/lib3490`
   (one `--library` for each library with a full path).
2. **Before it starts**, in the trial's `etape.json`: with `cloud`, another
   `prefix` (with the same one, its copies mix with the good ones:
   `ETAPE_ADMIN_GUIDE.en.md`, 4.3.3); and take `alerts` out, so that it tells
   nobody.
3. `python tools/etape_backup.py verify /trial/etape/etape.json`: 0.
4. Start it by hand with other ports (section 5, point 3), with no z/OS, and look
   on the web that the libraries, the volumes and the users are there.
5. Write down how long it all took: it is what it will take on the day it is
   needed.
