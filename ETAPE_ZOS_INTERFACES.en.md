# ETAPE and z/OS: interfaces, compatibility and support

For z/OS system programmers and for anyone who reviews ETAPE from the IOS
or DFSMS side.  It says what ETAPE uses from z/OS, why it enters the I/O
path at the STARTIO entry, with which safeguards, and what to expect from
IBM and from ETAPE.  Product version: 0.1.10, public beta.
Spanish (the reference text): `ETAPE_ZOS_INTERFACES.md`.

Rules of this document:

- Citations are from IBM publications only: title, form number and
  chapter or page.  Quotations are verbatim.
- "Measured" means measured on z/OS, on the project's test system, and the
  text says what was done.  Nothing has been measured yet on an IBM Z
  server in production.
- What has not been tested is said.

## Summary

- ETAPE presents to z/OS IBM 3480, 3490E and 3590 tape units with no
  hardware behind them.  To serve them it must see every I/O request
  addressed to them, whoever issues it.
- The only common entry for that I/O is the STARTIO entry: the word
  IOCSSCQ of the IOCOM area.  IBM documents that word, but not as a
  programming interface.  ETAPE uses it knowingly.
- Everything else ETAPE uses from z/OS is a documented interface (OCE
  exits, DFSMSrmm, OAM, TCP/IP, authorized services), except a short,
  known list of IOS fields and macros (section 1.2).
- ETAPE activates only on z/OS 3.1 and 3.2, only if the word holds IBM's
  address, and changes it atomically.  On deactivation it gives the word
  back to IBM without an IPL.
- ETAPE is not an IBM product and has no IBM support (section 4).

## 1. What ETAPE uses from z/OS

The list comes from the build's sources: from them the project generates
an inventory, field by field, which is not published.

### 1.1 Documented programming interfaces

| Interface | What ETAPE uses it for | IBM publication |
|---|---|---|
| Dynamic OCE exits `OCE_VOLUMEMOUNT`, `OCE_FILESTART` and `OCE_FILEEND` (ETAPE's module `IFG019VM`) and their parameter list `IFGTEP` | Verify each mount and record, for each tape OPEN and CLOSE, the job, step, DSN and file | z/OS DFSMS Installation Exits, SC23-6850-60, ch. 3, "Open, Close, End-of-Volume Tape Management Exits", p. 76 |
| `SETPROG EXIT` and `D PROG,EXIT` (operator); `CSVDYNEX REQUEST=LIST` | Put `IFG019VM` in the three exits and check, at the ACTIVATE and every 10 seconds, that it is the only active module | z/OS MVS System Commands, SA38-0666-60, ch. 4; Authorized Assembler Services Reference ALE-DYN, SA23-1372-60, ch. 38 |
| DFSMSrmm exit `EDG_EXIT200` (module `ETAPUX20`) and its list `EDGPL200` | Learn which volumes RMM returns to scratch | z/OS DFSMSrmm Implementation and Customization Guide, SC23-6874-60, ch. 11 and appendix A |
| `EDGXCI` | Query and change in RMM the volumes the tape server holds | z/OS DFSMSrmm Application Programming Interface, SC23-6872-60, ch. 1 |
| `CBRXLCS` (mappings `CBRLCSPL` and `CBRTVI`) | Query OAM about a library volume | z/OS DFSMS OAM Planning, Installation, and Storage Administration Guide for Tape Libraries, SC23-6867-60, ch. 6, p. 185 |
| `EZASMI` | The TCP/IP connection to the tape server | z/OS Communications Server: IP Sockets Application Programming Interface Guide and Reference, SC27-3660-60, ch. 12, p. 193 |
| `IEEVARYD` (mappings `IEEZB833` and `IEEZB834`) | Vary its units ONLINE at ACTIVATE and OFFLINE at DEACTIVATE | z/OS MVS Programming: Authorized Assembler Services Reference EDT-IXG, SA23-1373-60, ch. 88, p. 859 |
| `UCBLOOK`, `UCBPIN`, `UCBSCAN`, `UCBINFO` | Find, pin and read the UCB of each unit | Authorized Assembler Services Reference SET-WTO, SA23-1375-60, ch. 26 to 29 |
| `IOSCMXR` | The UCB common extension (the sense byte count; `UCBASID`, the address space that has the unit, to name its job in the messages) | SA23-1373-60, ch. 105 |
| `NUCLKUP` | Check, before changing anything, that IOCSSCQ holds the address of IBM's IOSVSSCQ routine | Authorized Assembler Services Reference LLA-SDU, SA23-1374-60, ch. 16, p. 131 |
| `DATOFF INDCDS` | Change the word IOCSSCQ atomically | SA23-1372-60, ch. 43, p. 509 |
| `RESMGR`, `ESTAEX`, `SETFRR`, `CALLRTM` | Recovery: complete the I/O of a job or of the STC that ends | SA23-1374-60, ch. 34; SA23-1373-60, ch. 6; SA23-1375-60, ch. 2; SA23-1372-60, ch. 17 |
| `IEAMSCHD`, `SUSPEND`, `RESUME`, `SETLOCK`, `LOCASCB`, `ALESERV` | Schedule, suspend and resume SRBs, serialize | SA23-1373-60, ch. 45; SA23-1375-60, ch. 3 and 15; SA23-1374-60, ch. 5, 35 and 36; SA23-1372-60, ch. 2 |
| `IEANTCR`, `IEANTRT` | System-level name/token pairs that anchor ETAPE's tables (ETAPE does not use CVTUSER) | SA23-1373-60, ch. 47 and 49 |
| `IARV64 REQUEST=GETCOMMON` | Common storage above the bar | SA23-1373-60, ch. 35 |
| `IAZXJSAB`, `EXTRACT` | The JOBID, user and step of a job, for the audit trail | SA23-1373-60, ch. 38 and 13 |
| `MGCRE` | The RMM exit passes the STC the command for a volume returned to scratch | SA23-1374-60, ch. 11 |
| `SYSEVENT TRANSWAP` | Make the STC non-swappable | SA23-1375-60, ch. 20 |
| `CSRSI` (map `CSRSIIDF`), through the linkage-assist routine of `SYS1.CSSLIB` | The machine type: by default the beta activates only on type 1090 (`EMULATOR=NO` in ETAPECFG removes the gate, not supported in the beta) | Authorized Assembler Services Reference ALE-DYN, SA23-1372-60, ch. 34, pp. 279-282; z/OS MVS Data Areas Vol 1, GA32-0935-60, "CSRSIIDF programming interface information" |
| Interface fields: `ECVTPSEQ` (ECVT), `CVTIXAVL` (CVT), the UCB interface fields (`UCBCHAN`, `UCBTBYT3`, `UCBTBYT4`, `UCBALOC`, `UCBONLI` and others), and those of the SRB, TCB, ASCB and JSAB | The z/OS level, reaching the IOCOM, identifying its units | z/OS MVS Data Areas, vols. 1 to 4, GA32-0935-60 to GA32-0938-60: the "programming interface information" section of each area |
| Ordinary services (`GETMAIN`, `FREEMAIN`, `WTO`, `STIMER`, `STIMERM`, `WAIT`, `POST`) | What any program uses them for | z/OS MVS Programming: Assembler Services Reference, SA23-1369-60 and SA23-1370-60 |

The units are standard IBM device types, defined in HCD with a `NOCHECK`
control unit that gives each one a real subchannel.  ETAPE uses no UIM
and no device type of its own (see 2.4).

### 1.2 What is not a programming interface

| Item | What ETAPE does with it | Where IBM describes it and how it is classified |
|---|---|---|
| The IOCOM word `IOCSSCQ` (offset X'0C') | Replaces it with the entry of its pass-through block while ETAPE is active (section 2) | z/OS MVS Data Areas Vol 2, GA32-0936-60, "IOCOM information", pp. 1103-1104: "Entry address for the STARTIO macro"; not in the list of interface fields |
| The `STARTIO` macro | ETAPE does not call it: it sits at the point the macro branches to | SYS1.MODGEN; IBM marks it as restricted material.  Not documented in Authorized Assembler Services Reference (SA23-1372-60 to SA23-1375-60) |
| `IOCPST`: the entry of IECVPST (Post Status) | Completes the I/O of its units through it, as IOS does | IOCOM, GA32-0936-60: not in the interface list |
| `IOCSMLG`, `IOCPRGID` | Get the EWA area from IOS on a unit check; identify the request | IOCOM: not in the interface list |
| IOSB fields (37) | Read the request (UCB, channel program, ASID, driver) and write its completion (status, CSW, sense) | GA32-0936-60, "IOSB information", pp. 1123-1124: no interface section.  The `IECDIOSB` macro says "DMTI" (diagnosis, modification or tuning) |
| EWA fields (13) | Fill in the work area of the tape ERP on a unit check | z/OS MVS Data Areas Vol 1, GA32-0935-60, "EWA information": no interface section.  The `EWAMAP` macro says "DMTI" |
| The `IOSGEN` macro | Set and test the UCB's "not ready" flag (and clear the intervention-required ones at the end) | SYS1.MODGEN, no external classification.  Not documented in Authorized Assembler Services Reference |
| The `IOSINTRP` macro | Present the interruption (Device End) that a real unit presents when a cartridge is loaded | SYS1.MODGEN, restricted material of IBM.  Not documented in Authorized Assembler Services Reference |
| UCB fields outside the interface list (`UCBFLA`, `UCBSTAT`, `UCBVOLI`, `UCBFSCT`, `UCBFSEQ` and others; `UCBSNSCT` of the common extension) | The unit's state, the mounted volume and the number of sense bytes | z/OS MVS Data Areas Vol 4, GA32-0938-60, "UCB information" |
| The UCB tape class extension (`UCBCX`, macro `IECUCBCX`) | Read the unit's identity from the copy `UCBSCAN` returns | Macro marked as restricted material; not in Data Areas |
| `PSAGSCH7`, `PSALCLLI` (PSA); `CVTRLSTG`, `CVTEXT2` (CVT); some SDWA, ASCB and ASSB fields | The global SCHEDULE entry for the SRB of an I/O and whether the local lock is held (PSA); the real storage size, which bounds its real-storage reads (CVT); recovery data (SDWA) | Data Areas vols. 1, 3 and 4: outside each area's interface list |

The full list, with each use, is in the project's inventory.

### 1.3 How the fields are checked

- Of the accesses the inventory attributes to an IBM field, none uses an
  unchecked number: they use the symbol of IBM's macro or a number that
  the assembly itself checks against IBM's macro (section 3.2).  The field
  probe measures the fields on each level (section 3.3).
- The inventory also lists several dozen numeric accesses whose block it
  cannot prove.  Some are ETAPE's own areas named after an IBM field;
  others may be IBM blocks (mostly the IOSB) reached through a register
  loaded far away.  They are listed for review; until they are reviewed,
  it cannot be claimed that no unguarded number is left.

## 2. Why STARTIO, and why the word IOCSSCQ

### 2.1 What a virtual unit needs

A tape unit receives I/O from many places, not only from the programs
that read and write.  The IOSB field IOSDVRID identifies the "driver"
that requests each I/O, and IBM lists more than twenty: among them "EXCP
driver", "VSAM driver", "Program Fetch driver", "ASM Driver", "Message
Display service", "Assign/Unassign service", "Dynamic pathing driver",
"DFSMS driver" and "Missing Interrupt Handler (MIH)" (GA32-0936-60, IOSB,
table 838, pp. 1136-1138).  The IOSB itself is, according to IBM,
"Created by: User of the STARTIO service" (p. 1124).

A unit with no hardware behind it must answer all those requests, as a
real unit would.  Besides the data, a tape unit receives the mount
message (Message Display), assign and unassign (Assign/Unassign) and the
path group (Dynamic pathing).  ETAPE has seen it on z/OS: a VARY OFFLINE
of a unit sends an UNASSIGN (driver X'10') and a SET PATH GROUP ID
(driver X'11').

### 2.2 The starting point: IBM documents the technique in its own product

IBM describes the same technique in the guide of one of its own virtual
tape products, IBM Cloud Tape Connector for z/OS V2.1 User's Guide,
SC27-9403-06:

- p. 158: "The I/O interface intercepts any I/O request directed to the
  [...] virtual devices.  [...] This interface is implemented via a
  front-end to the MVS STARTIO routine."
- p. 595, message HVT042E: at shutdown, the component that removes that
  front end may find the environment changed, and IBM explains: "A common
  reason for this situation is that a third-party product has front-ended
  itself to the same environment."

This does not make the entry an interface.  It shows that IBM knows and
uses the point, and that it expects another product to be in the same
place.

### 2.3 Why not EXCP appendages

What IBM documents (z/OS DFSMSdfp Advanced Services, SC23-6861-60):

- Appendages belong to the program that opens the DCB.  The system gets
  "DCB from the IOB, DEB from the DCB, UCB from the DEB" and "If you have
  provided a start I/O (SIO) appendage, the system passes control to it"
  (p. 169).
- They are named in the EXCP parameters of the DCB, only until the end of
  the DCB OPEN exit; if they are not coded, "OPEN will ignore any value
  that your program sets" (p. 180).  They are loaded from SYS1.LPALIB or
  SYS1.SVCLIB with names IGG019WA to IGG019Z9 (pp. 199-202).
- OPEN builds the DEB in key 5 and the system checks that it is its own.
  IBM documents no way to put an appendage in another program's DEB.
- Appendages are on the EXCP path.  The I/O of the other drivers (assign,
  path group, messages, I/O that IOS generates itself) carries no
  program's IOB or DEB, and so passes no appendage.

What was measured.  An unauthorized program wrote to tape with BSAM
(with and without chained scheduling), with QSAM and with EXCP without
appendages.  At four points of each step it saved the DCB, the DEB and its
appendage vector.  SLIP PER traps at the entry of the EXCP SVC, at the
SIO slot of the vector and at the channel-end appendage, plus GTF, showed
when each slot is called:

- The EXCP processor calls the DEB's SIO slot before every BSAM and QSAM
  EXCP, including the label I/O of OPEN and CLOSE.
- In all four cases that slot holds IBM's empty entry (an immediate
  return inside the EXCP processor): SAM supplies no SIO appendage.  With
  chained scheduling only the channel-end and abnormal-end slots hold an
  IBM module.

Conclusion: the path exists and is taken, but it belongs to no one but
the program that opens the DCB, and it does not see I/O that is not EXCP
I/O.  It cannot serve a unit.

### 2.4 Why not other exits, nor a device type of its own

- **OCE exits.**  IBM defines them so that tape management does not have
  to change control blocks or issue channel programs: "The open, close,
  and end-of-volume (EOV) tape management exits allow tape management
  systems to avoid changing system control blocks or issuing channel
  programs against tapes in order to maintain a tape inventory"
  (SC23-6850-60, p. 76).  They receive OPEN, CLOSE and EOV information,
  not channel programs.  ETAPE uses them for that.
- **IOS exits.**  There are none.  The list of exits of the "Dynamic
  Exits Facility" has none for IOS, nor for the start or end of I/O (z/OS
  MVS Installation Exits, SA23-1381-60, ch. 1).
- **A device type of its own, with a UIM.**  A UIM describes a device
  type to HCD and for building its UCBs (z/OS MVS Device Validation
  Support, SA38-0697-60, ch. 1); it does not process I/O.  The UIM points
  to a device descriptor table (DDT) whose routines would see the unit's
  I/O, but the DDT has no interface section (GA32-0935-60, "DDT
  information", p. 997) and its macro says "DMTI".  It also forces a
  device type that is not IBM's, which OAM, DFSMSrmm and SMS do not treat
  as a 3480, 3490E or 3590, and it needs the nucleus and an IPL.  It gains
  no interface and loses the standard type.

### 2.5 The word IOCSSCQ

- IBM describes it as: IOCOM, offset X'0C', "X'80000000'+IOSVSSCQ Entry
  address for the STARTIO macro" (z/OS MVS Data Areas Vol 2,
  GA32-0936-60, "IOCOM information", pp. 1103-1104; IBM Docs page "IOCOM
  information", last updated 2025-06-18).
- The same page says "ONLY the following fields are part of the
  programming interface information" and gives twelve fields.  IOCSSCQ is
  not one of them.
- The STARTIO macro is in SYS1.MODGEN, marked as restricted material of
  IBM, and is not documented in Authorized Assembler Services Reference.
- What the macro does, in our own words: in its IOSB form, on every call
  it loads the address in IOCSSCQ (through the CVT and CVTIXAVL) and
  branches to it.  So by changing that word ETAPE receives the requests of
  every user of the macro without changing a single byte of IBM's code.
  The other form, with an SRB, goes through the word IOCSTIO (2.6).
- The other ways to see that I/O are changing instructions inside
  IOSVSSCQ (IBM's code) or a DDT of its own, with a device type that is
  not IBM's (2.4).
- IBM does document putting a front end on an SVC: "A common programming
  technique is to intercept an SVC routine by inserting another program
  in the path" (z/OS MVS Authorized Assembler Services Guide,
  SA23-1371-60, ch. 23, pp. 453-454), with a service to do it (SVCUPDTE)
  and its serialization.  There is nothing equivalent for IOS.  ETAPE
  applies the same discipline on its own (section 3.4).

What ETAPE does with each request: a constant-cost filter checks whether
the unit is ETAPE's.  If not, it passes the request to IBM's routine
unchanged.  If it is, ETAPE runs the channel program and completes the
request through Post Status, as IOS does.  The measured cost for other
devices' I/O, issued serially, is about 0.54 microseconds per I/O.

### 2.6 The entry test

IOCOM has three words that start I/O: IOCSSCQ (ETAPE's), IOCSTIO
(+X'1C', "Entry address of the compatibility STARTIO macro", the SRB
form) and IOCSCP (+X'8C', "Entry address of the start channel-program
service routine").  IBM does not say who calls the last two, nor whether
they go on through IOSVSSCQ.  The question is whether any I/O of an ETAPE
unit reaches IBM without passing the word IOCSSCQ.

What was done, with ETAPE active: SLIP PER traps, one at a time and
traced to GTF, at ETAPE's entry (with a device-number filter), at the
routines of IOCSTIO and IOCSCP (no filter) and at IBM's IOSVSSCQ routine
(with the filter); and GTF for SSCH, HSCH, CSCH and MSCH of the ETAPE
units.  Four situations with each trap: a job that opens, writes and
closes; a job cancelled with I/O in flight; an operator VARY OFFLINE; and
a DEACTIVATE and ACTIVATE cycle (VARY through IEEVARYD).

Result:

- All I/O of the ETAPE units came in through ETAPE's entry.
- IBM's IOSVSSCQ routine received no request for an ETAPE unit.
- In what the trace kept, IOCSTIO and IOCSCP were not used for any ETAPE
  unit.
- GTF saw no SSCH, HSCH or CSCH for the ETAPE units; only the MSCH of the
  VARY, which do not select the device.

Limits.  It does not cover other situations (MIH, path recovery, ERP,
EOV), nor I/O that IOS requests for a unit while the STC is down. IOCSCP
was traced without a device filter and its trace wrapped: it remains to
be measured with the filter.  It is a test system.  An earlier version
let the VARY OFFLINE I/O reach the channel during DEACTIVATE; this was
fixed by changing the order of DEACTIVATE, and this test confirms that
nothing escapes in that case today.

## 3. Safeguards

### 3.1 Release gate

- At ACTIVATE, before touching the OCE exits, IOS or any unit, ETAPE
  reads ECVTPSEQ (CVT, CVTECVT, ECVTPSEQ: all three are interface fields;
  GA32-0935-60, ECVT).
- It accepts only the exact values of z/OS 3.1 (X'01030100') and 3.2
  (X'01030200').  Any other, a new mod level included, gives `ETAP565E
  Z/OS vv.rr.mm NOT VALIDATED FOR ETAPE - ACTIVATE REJECTED` and ACTIVATE
  stops.
- There is no way to bypass the gate.

### 3.2 Assembly guards on IBM fields

- IBM fields are reached by their macro symbol or by a number that the
  assembly checks against the macro.  If IBM's offset is not the one
  written, the assembly fails.  Some numeric accesses remain to be
  reviewed (1.3).
- The IOCOM and CVT offsets used by the install come from IBM's macros.
  An assembly guard checks that IOCOMWPT and IOCSSCQ form one aligned
  doubleword; if a z/OS level changed that, ETAPE would not assemble.
- The build was assembled with z/OS 3.2's macros and on a 3.2 system:
  every CSECT is identical to the 3.1 build.

### 3.3 The field probe of each level

- The project runs it, a job that only assembles (it creates no module)
  with that level's macros, and compares the result with the inventory.
- The last one of both levels, on 2026-11-02, measured the 179 fields used
  then.  On z/OS 3.1 and on z/OS 3.2 (on a 3.2 system and with 3.2's
  macros): **no field used changes**.  The few fields ETAPE began to use
  later are reached as section 3.2 says, and the driver is assembled on
  both levels.  On 3.2 five fields that ETAPE does not use change (block
  ends that grow, a reserved field and a constant).
- The probe is repeated on each new level, before it is added to the
  release gate.

### 3.4 Install only over IBM's entry, atomically

1. `NUCLKUP BYNAME` gives the address of IOSVSSCQ (a documented service).
   ETAPE compares it with IOCSSCQ.  If they differ: `ETAP713E ANOTHER
   STARTIO HOOK`, and nothing is changed.  If the lookup fails:
   `ETAP714E`.
2. The only exception is the pass-through block a previous ETAPE instance
   left, which leads to that same IBM address: that is how the next STC
   reclaims it (3.5).
3. The change is a `DATOFF INDCDS` (a documented service) on the
   doubleword {IOCOMWPT, IOCSSCQ}, expecting exactly the value checked.
   IOCOMWPT is written back unchanged.  If anything changed the word in
   between: `ETAP444E VECTOR CAS REJECTED`, and nothing is changed.
4. ETAPE never chains itself behind another product.

### 3.5 Removal without IPL, and what stays

- A normal DEACTIVATE gives IOCSSCQ back IBM's address, only if the word
  still holds ETAPE's entry: `ETAP096I STARTIO HOOK REMOVED`.  No IPL is
  needed.
- ETAPE's pass-through block (8 KB of common storage) stays until the
  IPL, on purpose: a caller that loaded the word before the removal may
  enter afterwards, and must find valid code.  One block serves 128
  activations and is reused while neither the build nor the unit ranges
  change.  Past 1 MB of blocks ETAPE issues `ETAP573W`: plan an IPL.
- If the STC ends by CANCEL or ABEND, the block stays in the word so that
  no job is left waiting: I/O to an ETAPE unit a job holds ends with an
  I/O error (it never reaches the device), and other devices' I/O goes to
  IBM.  The next STC reclaims it at its ACTIVATE; a DEACTIVATE without
  ACTIVATE removes it if no ETAPE unit is allocated.
- DEACTIVATE is refused while a job has an ETAPE unit allocated
  (`ETAP515W` per unit and `ETAP516W`).  Nothing changes; it is repeated
  when the jobs end.  Also if z/OS does not let a free unit go offline
  (`ETAP513W` and `ETAP749W`): the hook is not removed with a unit online.

### 3.6 No ETAPE order reaches the channel

Each unit has a real subchannel.  A request that went around ETAPE would
produce an SSCH on that subchannel.  With GTF (SSCH, HSCH, CSCH and MSCH
of the units) no SSCH, HSCH or CSCH of the ETAPE units was seen in:

- a full ACTIVATE and DEACTIVATE cycle, with its VARY commands;
- the regression set: input and output EOV, several files, read
  backward and DFSMSdss;
- `DS P`, `DS QT` and `D M=DEV`;
- a read held for more than 3 minutes (the MIH does not act);
- `F ETAPESRV,FAIL,UNIT=`, the CANCEL of a job with held I/O, and a
  refused DEACTIVATE;
- the four situations of the entry test (2.6).

Only the MSCH of the VARY reach the subchannel, and they do not select
the device.  Measured on the project's test system; GTF may not record
every kind of start (for example stand-alone I/O).

### 3.7 Storage protection

ETAPE runs the channel program instead of the channel, so it must apply
the storage protection the channel would apply.  Test: an unauthorized
program (problem state, key 8) issued EXCP to an ETAPE unit.

- Write from a fetch-protected key 9 area, directly and by IDAW across a
  page boundary.
- Read into a key 0 module (directly and by IDAW across a page boundary)
  and into a key 9 area.

Result: all five cases ended with ECB X'41' and subchannel status X'10'
(protection check).  No data moved, the tape did not move, and the read
targets were unchanged.  The control cases ended normally (X'7F').
Differences from a channel, without weakening the protection: the unit
status is 00 instead of CE+DE, on a rejected read the tape does not
advance, and no IOS000I is issued.

### 3.8 IBM maintenance of IOSVSSCQ

IBM services IOSVSSCQ with PTFs.  Two IOS examples:

- APAR OA57022 (closed 2019-05-30, HIPER): changes "IOS STARTIO
  processing"; IOSVSSCQ is among its modules.
- APAR OA60027 (closed 2020-10-14): a timing window in "idle with work
  queued" I/O; its modules are IOSVSSCQ, IOSRMIHP and IOSVSCHR.

Also, z/OS 3.2 already re-points other IOCOM words; IOCSSCQ and the
STARTIO macro are the same as in 3.1.  What is not an interface may change
in any PTF or level.

ECVTPSEQ does not change with a PTF: the release gate does not see
maintenance.  The project has run the field probe and its regression set
on each level the release gate accepts, but not with every PTF.  So, after
applying IOS, nucleus or DFSMSdfp (OPEN/CLOSE/EOV) maintenance, or moving
to another level that ETAPE accepts, and before production work, the
installation does this, with no other job on the ETAPE units:

1. An ACTIVATE without `ETAP565E`, `ETAP713E`, `ETAP714E` or `ETAP444E`.
2. The test job, `ETAPTEST.jcl` (`INSTALL.en.md`, 6): every step, RC 0.
3. The recovery, with an ordinary job that reads a tape:
   - DEACTIVATE while the job has its unit: refused, nothing changes
     (`ETAP515W`, `ETAP516W`).
   - CANCEL of the job: it ends in seconds, and the unit serves the next
     job.
   - Another one, with the tape server stopped halfway: its read is held
     (`ETAP310W`), and `F ETAPESRV,FAIL,UNIT=dddd` ends it with an I/O
     error.
   - The server started again and no job: DEACTIVATE (`ETAP096I`,
     `ETAP011I`), ACTIVATE and `ETAPTEST.jcl` once more.

Any deviation is treated as a defect before going on.

## 4. Support statement

- **ETAPE is not an IBM product.**  IBM does not support or endorse it.
- **Levels tested:** z/OS 3.1 and z/OS 3.2.  On 3.2, the build assembled
  on the system itself gives the same CSECTs as on 3.1, and the 3.2
  regression set and the recovery without IPL pass.  The release gate
  refuses any other level.
- **After z/OS maintenance:** the revalidation of 3.8, before production
  work.  It is the installation's task.
- **A problem with ETAPE active:** reproduce it after a normal DEACTIVATE
  (`ETAP096I`) before reporting it to IBM.  If the STC ended abnormally,
  ETAPE's block stays in the I/O path until the next STC reclaims it and
  deactivates, or until the IPL.
- **Coexistence:** ETAPE does not coexist with other software that puts a
  front end on STARTIO on the same system, for example the function
  described in SC27-9403-06.
- **Not measured:** an IBM Z server in production; the IOCSCP entry with a
  device filter; the situations of 2.6 the test does not cover.

ETAPE's position, in one paragraph:

> The STARTIO entry is not a z/OS programming interface: IBM defines the
> IOCSSCQ field in z/OS MVS Data Areas (GA32-0936-60) outside the list of
> interface fields, and the STARTIO macro is restricted material of IBM.
> IBM uses this same point in a product of its own (SC27-9403-06, p. 158).
> ETAPE uses it knowingly and takes on its maintenance: on every z/OS
> level, before accepting it, it checks that the fields and the entry it
> uses have not changed.

## Appendix A. Frequently asked questions from an IBM reviewer

Each answer says what IBM documents, what was measured and, where the
answer is still weak, what is missing or planned.

**A.1 Why not EXCP appendages, the documented way to see a channel
program?**
Because they belong to a DCB: the program that opens it names them, only
in the EXCP form of the DCB, and they are reached by "DCB from the IOB,
DEB from the DCB" (SC23-6861-60, pp. 169, 180, 199-202).  A BSAM or QSAM
DCB has no appendage parameters, and the I/O of the other drivers passes
none.  The test of 2.3 confirms it: the SIO slot is called on every SAM
EXCP, but it is empty, and there is no documented way to fill it for
another program's DCB.  Strong answer.

**A.2 Why not the OPEN, CLOSE and EOV exits?**
IBM defines them so that tape management does not issue channel programs
(SC23-6850-60, p. 76).  They give OPEN, CLOSE and EOV information, not
the I/O.  ETAPE uses them for that.  Strong answer.

**A.3 Why not a device type of your own, with a UIM and a DDT?  The DDT
start-I/O exit is the per-device hook IOS already has.**
The DDT is no more an interface than IOCSSCQ: it has no interface section
(GA32-0935-60, p. 997) and no publication gives the linkage of its
routines.  It forces a device type that is not IBM's, which OAM, DFSMSrmm
and SMS do not treat as a standard tape, and it needs the nucleus and an
IPL.  Adequate answer; it is the one most likely to be challenged.
Missing: a written comparison of the two designs and the measured cost
for other devices (A.11).

**A.4 Why STARTIO?**
Because it is the entry through which IOS drivers request I/O: the IOSB
is created by the "User of the STARTIO service" and there are more than
twenty drivers (GA32-0936-60, pp. 1123-1124 and 1136-1138).  It is also
the point IBM describes for its own virtual tape (SC27-9403-06, p. 158).
The units have real subchannels; GTF sees none of their I/O on the
channel (3.6).  Adequate answer.  Missing: repeating GTF on an IBM Z
server in production.

**A.5 Why the word IOCSSCQ and not another place?**
Because the STARTIO macro loads it on every call: changing it does not
touch a byte of IBM's code.  Before changing it, ETAPE checks with
NUCLKUP that it holds IOSVSSCQ's address (3.4).  Adequate answer; it
depends on A.6.

**A.6 What about IOCSTIO, IOCSCP, and code that branches straight to
IOSVSSCQ?**
IBM does not say how IECVSTIO or IOSVSCP go on, nor whether any IOS
module branches straight to IOSVSSCQ.  The test of 2.6 measured the three
entries and the real IOSVSSCQ routine: no I/O of an ETAPE unit reached
IBM without passing ETAPE in those four situations.  Adequate answer for
what was measured.  Missing: IOCSCP with a device filter, and the MIH,
path recovery, ERP and EOV situations, on each level.

**A.7 What happens when IBM changes IOSVSSCQ or the IOCOM?**
The release gate stops a new level.  NUCLKUP stops a word that points to
another routine (`ETAP713E`): it fails safe.  The assembly guards and the
field probe see a field that moves.  What they do not see: a PTF that
changes the behaviour of IOSVSSCQ or of its callers without changing the
level, the address or an offset.  That is what the rule of 3.8 is for,
and today it depends on the installation.  Adequate answer for levels,
weak for PTFs.  Planned: repeat the entry test (2.6) on each level.  To be
decided: ACTIVATE checking the service level of the IOS modules that
matter (IOSVSSCQ, IECVSTIO, IOSVSCP, IECVPST) and warning when it is not
validated.

**A.8 How is the change serialized, if the IOCOM has no lock?**
IBM says "Serialization: None for the readable portion of the IOCOM"
(GA32-0936-60, p. 1104).  ETAPE uses a documented service, `DATOFF
INDCDS`, expecting exactly the value checked (3.4).  A caller that loaded
the word before the change enters IBM's routine, which is correct; one
that loaded it before the removal enters ETAPE, which is why the
pass-through block is never freed.  Adequate answer.  Missing: today ETAPE
does not check, while active, that the word is still its own; only
DEACTIVATE sees it (A.10).

**A.9 A job is cancelled with I/O in flight, or the STC fails: who
completes the request?**
ETAPE's rule: every I/O it accepts always has an owner able to complete
it, successfully or with a unit check; when in doubt, unit check, and an
uncertain write is never replayed.  The MIH does not act on I/O that
ETAPE holds (3.6): one of the paths in the table completes it.  "Held"
means I/O that ETAPE accepted and has not completed yet (waiting for the
mount, for the server, or for the continuation of its channel program).
"ERA 47" is the volume-fenced unit check (`IOS000I ...FEN` on a 3480).
The tests ran on the project's test system.  Several hold an I/O at will
with a lab command, `TEST,HOLD`, which only acts with `TESTULDW` in
ETAPECFG (A.12); the table says when.  None of these tests needed an
IPL.

| Case | Who completes the request, and how | What the job sees | How the unit comes back, without IPL | Test on z/OS | Gaps |
|---|---|---|---|---|---|
| (1) CANCEL of a job with a data I/O (EXCP, BSAM, QSAM) that ETAPE holds | The resource manager of the ending task (in the pass-through block, 3.5) stops the request and wakes its owner, which completes it through Post Status with IOSCOD X'48' (purged), as IOS does for a purged request: `ETAP627I` in the job's log.  If the owner does not complete it within about 2 s: `ETAP628W ... R=5`, and the manager's sweep releases it (`ETAP350W`) | S222 within seconds.  If it was writing, the CLOSE of the termination gives `IEC210I 214-0C` (IBM's) and ETAPE `ETAP261W` (abnormal end of file, no flush) | Free at deallocation; the next job uses it | 2026-10-30 and 2026-11-06: with 64 other jobs running, four cancelled while writing or reading: S222 within seconds; afterwards all 256 units reused, 256 of 256 CC 0000 (at that time the sweep released it: `ETAP353W`, `ETAP350W`).  2026-11-17: 64 reads held with `TEST,HOLD` and cancelled at once: 64 S222 and 64 `ETAP627I`, LOGREC with no record and no cell of z/OS's RQE pool retained; two of the units reused, CC 0000.  2026-11-18: the same with one.  2026-11-20: a job cancelled in the middle of a write, with no lab command: S222, `ETAP627I`, `IEC210I 214-0C` and `ETAP261W`; the volume is not held | The fallback path (`R=5`) was tested with a lab setting (2026-11-17): the job ended S222, but the residue of (3) remains and z/OS recorded in LOGREC abends of its own recovery (S047B, C78-48) |
| (2) CANCEL of a job waiting for its mount (its OPEN has a held I/O) | ETAPE does not complete it: z/OS's OPEN/CLOSE/EOV recovery has already purged it and treated it as ended.  ETAPE leaves it alone (`ETAP628W ... R=1`) and releases its own side (`ETAP350W`) | S222 within seconds (7 s in the test); deallocation at once (`IEF234E`) | Free, with no volume; the next job uses it | 2026-11-17: a job waiting for its mount, with no server, `C`: S222 in 7 s and `ETAP628W R=1`; none of the SLIP traps armed for an abend (C78, 47B) fired; the next job on that unit, CC 0000.  2026-11-18: the same, with a dump for the analysis of (3) | The residue of (3): this is the most frequent case of (3) |
| (3) CANCEL with a held I/O of OPEN, CLOSE or EOV itself (known limitation) | As (2): z/OS's OPEN/CLOSE/EOV recovery purges it and treats it as free before the resource managers run.  With DFSMSdss, a dump showed its work area already freed when ETAPE sees the task end: completing it then would be a program check in key 0.  ETAPE leaves it alone: `ETAP628W ... R=1`, and releases its own side | S222.  With DFSMSdss, also an `IOS000I` for the I/O of z/OS's own recovery and, once (2026-11-17), a system abend recorded in LOGREC when the subtask ended (C78-30) | Free; the next job uses it | 2026-11-17, and again on 2026-11-18: DFSMSdss with the I/O of its OPEN held with `TEST,HOLD`, `C`: S222 and `ETAP628W R=1`.  2026-11-17: the next job on that unit, CC 0000.  2026-11-18: `$P` and `$S` of the initiator of an earlier occurrence: its SQA cell was freed when its address space ended | Each occurrence leaves in common storage a 136-byte SQA cell and four 256-byte ESQA cells (1 KB in all) (with DFSMSdss, also one fixed page of the initiator) until the initiator's address space ends; no IPL (ETAPE_ADMIN_GUIDE.en.md 9.5).  Measured on 2026-12-29: the five are freed when the initiator ends.  A CANCEL inside an EOV has not been tested on its own |
| (4) CANCEL in CLOSE while ETAPE waits for the server to make the file durable | Not an IOS I/O: it is the wait of the end-of-file OCE exit (IFG019VM).  Its task recovery routine (ESTAEX) releases what the exit held: `ETAP583W` | S222.  What the server did not confirm is not replayed | Free; DEACTIVATE accepted (nothing was left held) | 2026-11-05: a project test proxy held the server's answer to the end-of-file flush for 120 s; `C` during that wait: S222 and `ETAP583W`; DEACTIVATE accepted; another job on the same unit, CC 0000 | The unit's next end of file without an ACTIVATE in between, not tested |
| (5) `F ETAPESRV,FAIL,UNIT=dddd` on a held I/O | The operator: ETAPE completes it with a unit check, ERA 47 (`ETAP318I`).  A read waiting for a server that cannot serve it: `ETAP313I`, and every later I/O of the volume the same until it is unloaded.  FAIL ends the I/O, not the job | `IOS000I ...FEN` in the same second and its I/O error: in the tests RC 12 (the program's SYNAD), or S413 when it was OPEN's read; a program with a NOP+TIC loop got the unit check, went on and ended RC 8 | The next job uses it, with no cycle | 2026-10-30 and 2026-11-06, under load: on an endless channel program (NOP+TIC): `ETAP318I`, RC 8.  2026-11-14: a read the server could not serve: `ETAP313I`; z/OS asked the operator `IEC613A`, as with a real unit; the unit reused.  2026-11-18: a read held with `TEST,HOLD`: RC 12; the unit reused, CC 0000 | With no held I/O it does nothing (`ETAP315W`) |
| (6) An accepted I/O left with no one to complete it (orphan) | The sweep of ETAPESRV's manager, which finds it by itself: it completes it with a unit check, ERA 47, in about a minute (`ETAP325W`).  Also `FAIL,UNIT=` (`ETAP319I`) and DEACTIVATE, which sweeps before uninstalling | Its I/O error (`IOS000I ...FEN`) | The next job uses it, with no cycle | 2026-11-12: an orphan created with a lab command (`TEST,ORPHAN`); with no further command, the sweep completed it after 64 s; the job ended RC 12; the unit reused, CC 0000.  The same completed with `FAIL,UNIT=`: `ETAP319I` | The orphan in the test is artificial |
| (7) DEACTIVATE with allocated units | No one: it is refused without changing anything (`ETAP515W` per unit, `ETAP516W`); the I/O goes on | Nothing | Stays in service; DEACTIVATE is repeated when the jobs end (`ETAP011I`) | 2026-10-30 and 2026-11-06, with 64 and with 256 jobs running: refused, and all ended CC 0000; afterwards, accepted.  2026-11-18: the same with a held read | - |
| (8) CANCEL or ABEND of ETAPESRV with accepted I/O and jobs holding units | The resource manager of the STC's address space (in the fixed copy of IFG019VM, which is not freed) wakes the worker of every I/O the STC had accepted, and the worker completes it with a unit check.  New I/O to an allocated unit is completed by the pass-through block (3.5), with CE+DE+UC and the sense of the device type, for the tape ERP.  The next STC (`S ETAPESRV`, `F ETAPESRV,ACTIVATE`) reclaims the previous one | Its I/O error, without waiting for a CANCEL or asking `IOS003A`: `IOS000I ...FEN` (3480), `...EQC` (3490E) or `...IOE` (3590), and its program's (`IEC020I 001-3`, `IEC212I 414-08`, DFSMSdss `ADR347E` and RC 16; S001 without SYNAD, as with a real unit).  A held read: its I/O error (RC 12).  The CLOSE or EOV of an output file whose last blocks had not reached the server: `ETAP070E` and ABEND U0326, and the file is written again | The next STC proves it and returns it to service; one it cannot prove is isolated (`ETAP307W`) and comes back with `F ETAPESRV,RECOVER,UNIT=` (`ETAP450I`) | 2026-11-15: `C ETAPESRV` with jobs writing (QSAM, BSAM and DFSMSdss; 3480, 3490E and 3590), with no next STC: eight writers ended by themselves within 4 s; with the next STC 60 s later, DFSMSdss ended during the reclaim (RC 16); `C ETAPESRV` and the job's CANCEL in both orders, no hang; an ABEND of the STC through its own recovery, forced with a lab command: a writer and another job holding a unit ended by themselves.  2026-11-18, four times: `C ETAPESRV` with a read held with `TEST,HOLD`: the read ended by itself (RC 12), the next STC with no warnings and the unit reused, CC 0000 | `FORCE ETAPESRV`: z/OS refuses it without a prior CANCEL (`IEE838I`, 2026-11-15), and after the CANCEL it is not needed.  A next STC from a build that changes the pass-through block does not reclaim the previous one: the previous load library must be kept (ETAPE_ADMIN_GUIDE.en.md 9.4).  With no next STC the units do not come back into service (the jobs do end) |
| (9) FORCE of a job with a held I/O | With no task termination, (1) does not run: the manager's sweep sees that the address space that requested the I/O no longer exists and releases it (`ETAP350W`); `FAIL,UNIT=` and DEACTIVATE as well | The job no longer exists | With z/OS's deallocation | Not tested on z/OS.  Two attempts (2026-10-03 and 2026-10-28): z/OS requires the CANCEL before FORCE, the CANCEL ended the job within seconds and FORCE gave `IEE341I ... NOT ACTIVE` | The path is tested only by the project's local tests of the code, not on z/OS |
| (10) End of the job's address space without task termination | For the OCE exit's wait at the end of a file, its address-space resource manager (in IFG019VM) releases what it held: `ETAP584W`.  For a held I/O, the sweep, as in (9) | - | Free; DEACTIVATE accepted | 2026-11-05: with a lab setting that removes the task recovery of that wait, a job cancelled during it left the exit held; `$P` of the initiator ended its address space: `ETAP584W`, the hold released, DEACTIVATE accepted and the next job on the unit, CC 0000.  2026-11-18: the residue of (3) is freed when the initiator's address space ends | With an I/O held at that moment: not tested on z/OS, as (9) |
| (11) The tape server fails or stops answering during a read | No one completes it: ETAPE holds it (the job waits, as with a unit that does not respond), reconnects the unit, mounts the volume again and repeats the read by its position: `ETAP310W` every minute, `ETAP311I` when it is back.  If it cannot (`ETAP312E`): `FAIL,UNIT=`, as in (5).  The other units go on | If the server comes back, nothing: the read goes on | Keeps serving, with a new session | 2026-11-13: a silent network cut in the middle of a read (test proxy): `ETAP310W` after 60 s; the read went on by itself when the server released the old session (about 90 s), CC 0000.  2026-11-18: the server process killed outright with a read held with `TEST,HOLD`, and in another test its container: `ETAP310W`, the server started again, `ETAP311I`, CC 0000.  2026-11-14: the case with no way back, in (5) | With no server the job waits with no time limit, on purpose: `FAIL` or a CANCEL ends it |
| (12) The tape server fails during a write | ETAPE completes the write with a unit check, ERA 47, without replaying it: what the server did not confirm as durable is uncertain.  The server keeps the volume held (ETAPE_ADMIN_GUIDE.en.md 6.5).  The unit's session is retired at its unload (`ETAP226E`, `ETAP339I`) | Its I/O error (`IOS000I`, ERA 47; `IEC020I 001-3`; S001 without SYNAD) | The next job uses it, with no cycle, once the server is back | 2026-11-14, with two server nodes (ETAPE_ADMIN_GUIDE.en.md 4.4): the active node frozen, and in another test killed, with jobs writing and reading: the writers ended with their I/O error (ERA 47, `IEC020I 001-3`) and their volumes were held; the readers went on (`ETAP311I`); the units reused, 32 of 32 CC 0000 | With a single server, only the cut of (13).  Not repeated with today's build |
| (13) TCP connection cut during a write | As (12): unit check, ERA 47, no replay.  If the cut falls on a synchronization, the order that asked for it ends in error, as on a unit whose buffer flush fails | While writing: S001 within one second (`IOS000I ...FEN`, `IEC020I 001-1`, no SYNAD).  On OPEN's synchronization, S413-38; on CLOSE's, S214-0C; on the end-of-file flush, U0326 from ETAPE's exit (`ETAP073E FLUSH FAILED`); on the unload flush, CC 0000 (what was written was already durable) | The session is retired at unload (`ETAP339I`); the next mount opens another, with no cycle | 2026-10-10: a test proxy closed every connection and refused new ones for 10 s with 1, 4 and 16 jobs writing: all S001 within one second; afterwards the 16 units reused with no cycle, 16 CC 0000.  2026-10-29: the cut at each of the four synchronization points of a write cycle, one per test: the codes in the previous column; each time the unit reused, CC 0000 | Not repeated with today's build.  A silent cut (no close) in the middle of a write, not tested |

Not tested on z/OS: FORCE of a job with a held I/O and the end of its
address space with a held I/O (9, 10); a CANCEL inside an EOV (3); a
server failure and a network cut during a write with today's build (12,
13).  Adequate answer for the cases tested; still weak for those.

**A.10 Two products in front of the same word?**
There is no registration service for IOCOM, unlike for SVCs.  IBM sees
the problem from its side (HVT042E, SC27-9403-06, p. 595).  If another
product came first, ETAPE does not activate (`ETAP713E`): safe, but they
do not coexist.  That refusal has been seen on z/OS with another ETAPE
version's entry in the word, not with another product.  If another
product comes later, it chains to ETAPE: ETAPE's DEACTIVATE restores
nothing (it is retained, `ETAP540W`) and its block stays in the path until
the IPL.  Weak answer.  Planned: a test with a trivial second front end in
both orders, and a message of its own for that case.  The restriction is
already in the support statement.

**A.11 What does it cost the rest of the system's I/O?**
A constant-cost filter, before anything else.  Measured serially on the
test system: about 0.54 microseconds per I/O to another device.  Adequate
for a test system, weak for production.  Missing: the measurement on an
IBM Z server with a DASD workload, and that I/O's path described
instruction by instruction.

**A.12 System integrity: this is key 0 code in the path of every I/O.**
IBM defines system integrity in z/OS MVS Authorized Assembler Services
Guide, SA23-1371-60, ch. 21.  The core question is whether ETAPE, which
runs the channel program, applies the channel's protection.  The test of
3.7 says it does: an unauthorized program cannot read or write, through
an ETAPE tape, storage its key does not allow, directly or by IDAW.  The
other points, with what the code does (module and label) and what it
does not do:

**1. What arrives from the network.**

- z/OS is always the client: ETAPESRV opens every connection to the tape
  server (ETAPETCP, TCP2OPEN: `EZASMI TYPE=CONNECT`) and listens on no
  port (the code has no LISTEN, BIND or ACCEPT).  The server only answers
  the pending request of each session; it cannot send orders.
- The header of every answer is checked on arrival, before the body is
  read (ETAPETCP, TC2NEED): the `ETP2` marker, version 2, the response
  flag, a status from 0 to 6, a length of at most 16 MiB that fits the
  buffer, and the unit, session, request number, mount and order of the
  pending request.  The whole frame is checked again (TCPV2CHK), and an
  error text may only be 7-bit ASCII of at most 256 bytes.
- The body is checked by order, in full, before anything is stored: the
  mount, exactly 24 bytes with the VOLSER and mode requested, the VOLSER
  only A-Z and 0-9, only known flags and consistent counts (TC2META); a
  write acknowledgement, the base and count of the batch sent (TC2BACK);
  a read batch, the mount's base and total, at most the entries
  requested, each a block of 1 to 65,535 bytes (262,144 on a 3590 that
  negotiated it) or a tape mark, all inside the body and the window
  requested (TC2WIND).  A compressed block is expanded with DFLTCC and
  must give exactly its length and its Adler-32 (W2XPND).
- What fails a check is not used: the session is treated as failed
  (TC2FAIL) and the I/O that was waiting for it takes the path of a lost
  connection (A.9, cases 11 to 13; a mount in progress ends with its
  error, S413).
- A block's data only goes to the area the channel program names:
  ETAPCHN copies it up to the CCW count (the excess is incorrect length,
  as on a channel: CHNIL) and with the program's key (CHSKF; the test of
  3.7).  A block that is not wholly inside the unit's area ends with ERA
  47 (CHSMED).
- ETAPESRV only sends the orders on its list (ETAPETCP, TC2EXEC rejects
  any other), and an answer must repeat the order of its request: there
  are no unknown server orders to handle.
- DFSMSrmm: the server decides the RMM steps for the volumes it holds,
  but it never sends text: a verb from a fixed table of ten and a VOLSER
  of A-Z and 0-9; the STC builds the command from its own template and
  issues it through EDGXCI (ETAPEMN, ETAPRMX).  **Not done:** checking
  that the VOLSER belongs to an ETAPE library.  The DFSMSrmm authority of
  the STC's user limits it, and that is not measured (point 2).
- **No encryption or authentication by default.**  ETP2 travels in the clear and
  z/OS does not authenticate the server: it trusts whatever answers at
  `SERVERIP:SERVERPORT`.  The server can restrict, per system, the
  addresses it accepts a session from (ETAPE_ADMIN_GUIDE.en.md 4.5.1); that
  protects the server, not z/OS, and distinguishes nothing behind a NAT or
  a relay.  With the TLS of AT-TLS (4.5.2) both are authenticated and ETP2
  is encrypted.  Without it, a network segment only between z/OS and the
  server.

**2. Who may issue operator commands.**

- They arrive as MODIFY and STOP of the STC, through z/OS's CIB chain
  (EXTRACT and QEDIT; ETAPEMN, CHKCIBR).  z/OS decides who may issue
  them: with RACF, the OPERCMDS profiles
  `MVS.MODIFY.STC.ETAPESRV.ETAPESRV` and `MVS.STOP.STC.ETAPESRV.ETAPESRV`
  (UPDATE access); with no profile, the console's SYS authority (z/OS MVS
  System Commands, SA38-0666-60, ch. 3, tables 10 and 11).
- ETAPE checks nothing more: neither the user nor the console (it does
  not call RACROUTE).  Only the form: the exact text of the command and
  that `UNIT=` is one of its units (ETAPETCP, TC2ETXT and TDUNPR;
  `ETAP080W`, `ETAP543W`, `ETAP492W`).
- `SCRVOL,VOL=` is the internal command with which the DFSMSrmm exit
  (ETAPUX20) and the SCRDELTA program (ETAPSCRD) report, through MGCRE, a
  volume returned to scratch.  ETAPE checks its form, not its origin:
  whoever may MODIFY ETAPESRV can mark as scratch in the server a volume
  of its libraries (the server ignores the notice for one that is
  mounted or recently written), and the server later reclaims its space,
  after a grace period and a quarantine (ETAPE_ADMIN_GUIDE.en.md 6.3).  The
  MODIFY profile should belong only to those who operate the tapes.
- The lab `TEST,...` commands only act with `TESTULDW` in the ETAPECFG of
  the last ACTIVATE (ETAPETCP, TDTSTGT); without it they answer `ETAP080W
  UNKNOWN COMMAND` (tested on z/OS on 2026-11-18), and with it ACTIVATE
  warns (`ETAP479W TESTULDW: LAB PROBE ACTIVE`).  So ETAPECFG, like the
  APF load library, is protected against update.
- The STC runs in supervisor state and key 0 from its start (ETAPEMN,
  `MODESET KEY=ZERO,MODE=SUP`), from an APF library and with no PPT entry.
  **Not measured:** which RACF authorities its user needs (DFSMSrmm
  through EDGXCI, VARY through IEEVARYD, the `SCRVOL` command through
  MGCRE, TCP/IP): it has never been tested with a restricted user
  (INSTALL.en.md 2.1).

**3. The key and protection of ETAPE's common storage.**

ETAPE obtains all its common storage from the STC, in key 0, and uses no
other key: in subpools 227 to 231 and 241 the key is the requester's PSW
key, and in IARV64 the caller's unless another is given (z/OS MVS
Authorized Assembler Services Guide, SA23-1371-60, ch. 10, tables 28 and
32; SA23-1373-60, ch. 35).

| Area | What it holds | Where (module, label) | Fetch-protected | Lifetime |
|---|---|---|---|---|
| ECT (40 KB) | The active configuration and ETAPE's state | Subpool 228, fixed CSA (ETAPEINI, INIT) | No | Until the IPL; the next STC reuses it |
| Units' I/O table (256 KB) | The copy of the code that runs under IOS and each unit's state | Subpool 228 (ETAPSIOI, SIOINEW) | No | Kept; the next STC reuses it |
| Pass-through block (8 KB) | The IOCSSCQ entry and its filter | Subpool 228, page-aligned (ETAPSIOI, SIOTRBN) | No | Until the IPL (3.5) |
| Copy of IFG019VM (13 KB) | The code that the pass-through block, Post Status and the end of the STC run disabled for interruptions: z/OS loads the exits' module in pageable CSA (subpool 241) | Subpool 228 (ETAPOCRG, OCERFIX) | No | Until the IPL; one for each different version of the module |
| Unit table | Each unit and its mounted volume | Subpool 228 (ETAPEDEV, DEVSCAN) | No | Freed at DEACTIVATE |
| Channel core | The copy of ETAPCHN and each unit's area | Subpool 228 (ETAPEMN, MGRCHNI) | No | Kept; the next STC of the same build reuses it |
| Data cache (512 KB per unit) | The tape blocks read and written | IARV64 GETCOMMON, DREF, `FPROT=YES`, above the bar (ETAPEMN, MGRC6GT) | Yes | Freed at DEACTIVATE, or by the next STC if the previous one died |
| Audit trail | Job, step, user and DSN of each OPEN and CLOSE | Subpool 231, pageable CSA (ETAPEMN, MANEW) | Yes | Until the IPL |
| Area ledger | What must be freed if the STC dies | Subpool 241, pageable CSA (ETAPEDEV, LDGENSR) | No | Until the IPL |
| Diagnostic trace (only with `SHADOW,ON`) | The channel programs and 16 bytes of their data | Subpool 227, fixed CSA (ETAPEMN, MGRSHON) | Yes | Never freed |

- Only key 0 code can change them.  Those that are not fetch-protected
  (subpools 228 and 241) can be read by any program, which gets their
  address with IEANTRT (point 4): they hold ETAPE's state and code, the
  mounted VOLSERs and the server's address.  The tape data and the audit
  trail are fetch-protected.  **Not done:** fetch-protecting all the
  tables.
- An authorized program (supervisor state or key 0 to 7) can change them,
  like any key 0 storage.  ETAPE's eyecatchers and checksums (for example
  `ETAPECT2` in the ECT, the checksum of the channel core's code) detect
  accidents and mismatched versions, not hostile authorized code.

**4. The name/token anchors.**

| Name (16 bytes) | Token | Created by | Read by |
|---|---|---|---|
| `ZETECT` and the ECT version | The ECT | ETAPEINI (INITNTK, INITNCR) | ETAPESRV, IFG019VM (OCMECT), ETAPUX20, ETAPSCRD |
| `ZETAPEGN` | The ECT and its version: one ECT generation per IPL | ETAPEINI (INITGEN) | ETAPEINI; ETAPESRV at its start, while there is no `ZETECT` |
| `ZETCHN`, the version, the length and checksum of the code | The channel core | ETAPEMN (MGRCHNI) | ETAPEMN |
| `ZETLDGR1` | The area ledger | ETAPEDEV (LDGENSR) | ETAPEDEV |

- All four are system level (`IEANT_SYSTEM_LEVEL`) and persistent
  (`IEANT_PERSIST`): they outlive the STC, so that the next one finds what
  the previous one left, and they disappear with the IPL (SA23-1371-60,
  ch. 14).  The STC creates them, under its task, in supervisor state and
  key 0.  ETAPE never deletes them (it does not use IEANTDL).
- Only an authorized program (supervisor state or key 0 to 7) can create
  a system-level pair (IEANTCR returns X'10' otherwise: SA23-1373-60, ch.
  47, table 54), and any program, authorized or not, can retrieve its
  token (SA23-1371-60, ch. 14, table 36).  An unauthorized program cannot
  plant a pair with those names; it can find where the tables are (point
  3).
- Readers outside the STC check the ECT's `ETAPECT2` eyecatcher and
  version before using it (IFG019VM, ETAPUX20, ETAPSCRD); inside the STC,
  the INIT of each ACTIVATE checks it (ETAPEINI, INITCHK).
- If another program created one of those names first: with `ZETECT` or
  `ZETAPEGN`, if the token does not lead to an ECT of this version and
  this owner, ETAPE does not activate and writes nothing (`ETAP568E` or
  `ETAP428E`; ETAPEINI, INIT).  With `ZETCHN`, if the eyecatcher or the
  code checksum does not match, ETAPE takes another area for that start
  and leaves the foreign one untouched (MGRCHNI).  With `ZETLDGR1`, if the area does not carry ETAPE's ledger
  eyecatcher, ETAPE leaves it untouched: it uses a ledger for that start
  only, not anchored, and says so (`ETAP718W`; ETAPEDEV, LDGENSR).  Only
  an area with its eyecatcher and a checksum that does not match is taken
  as damaged and rebuilt.
- **The names.**  IBM asks not to use names beginning with A to I or with
  X'00' (SA23-1373-60, ch. 47, p. 587).  All four comply.  Earlier builds
  used `ETPECT`, `ETPCHN` and `ETPLDGR1`, which begin with E.  On a
  system started with one of them and updated without an IPL, those
  three pairs stay until the next IPL: ETAPE does not delete them,
  because an earlier copy of `IFG019VM` or `ETAPUX20` still loaded, or
  a rollback, finds the ECT by them.  The new build's first ACTIVATE
  takes the ECT through `ZETAPEGN` and creates `ZETECT` (`ETAP567I`),
  adopts the area ledger of `ETPLDGR1` under the new name (`ETAP743I`)
  and creates a new channel core (about 3.1 MB of fixed ECSA, once per
  system until the IPL).  While the `ETPLDGR1` area is ETAPE's ledger,
  ETAPE keeps looking that name up, read only, so that both builds free
  through the same ledger: if the two names lead to different ledgers
  (a rollback after an IPL with the new build), it uses the former
  name's and says so (`ETAP744W`).  A lookup that answers neither found
  nor not found, also when asked again (SA23-1373-60, ch. 49, table 56,
  RC 40), gives a ledger of that start only: it frees nothing of an
  earlier instance and creates no pair (`ETAP745W`).

Adequate answer as a statement: it says what is done and what is not.
Still open: ETP2 without encryption or authentication by default (TLS with
AT-TLS can be turned on, and its z/OS side is not proved yet), the STC's RACF
authorities not measured, RMM steps without a
check that the volume is ETAPE's, and, while an earlier build can be
rolled back to, the read-only lookup of the former name `ETPLDGR1`.

**A.13 What is the support statement?**
The one in section 4.

## Appendix B. IBM publications cited

| Publication | Form number |
|---|---|
| z/OS MVS Data Areas, vols. 1 to 4 | GA32-0935-60, GA32-0936-60, GA32-0937-60, GA32-0938-60 |
| z/OS MVS Programming: Authorized Assembler Services Guide | SA23-1371-60 |
| z/OS MVS Programming: Authorized Assembler Services Reference, vols. 1 to 4 | SA23-1372-60, SA23-1373-60, SA23-1374-60, SA23-1375-60 |
| z/OS MVS Programming: Assembler Services Reference, vols. 1 and 2 | SA23-1369-60, SA23-1370-60 |
| z/OS DFSMSdfp Advanced Services | SC23-6861-60 |
| z/OS DFSMS Installation Exits | SC23-6850-60 |
| z/OS DFSMSrmm Implementation and Customization Guide | SC23-6874-60 |
| z/OS DFSMSrmm Application Programming Interface | SC23-6872-60 |
| z/OS DFSMS OAM Planning, Installation, and Storage Administration Guide for Tape Libraries | SC23-6867-60 |
| z/OS Communications Server: IP Sockets Application Programming Interface Guide and Reference | SC27-3660-60 |
| z/OS MVS System Commands | SA38-0666-60 |
| z/OS MVS Installation Exits | SA23-1381-60 |
| z/OS MVS Device Validation Support | SA38-0697-60 |
| IBM Cloud Tape Connector for z/OS V2.1 User's Guide | SC27-9403-06 |
| APAR OA57022 and OA60027 | IBM Support |
