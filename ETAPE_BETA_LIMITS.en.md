# Emuframe Tape Server (ETAPE): known limits of the beta

What ETAPE 0.1.10 does not do yet, what is not measured, and what to know
before putting it in front of real work.  Each point says what happens,
what to do and where the detail is.  ETAPE is not an IBM product: IBM
neither supports nor endorses it (`ETAPE_ZOS_INTERFACES.en.md`, 4).

Espanol: `ETAPE_BETA_LIMITS.md`.

## 1. Scope

- **z/OS 3.1 and 3.2, nothing else.**  On any other level, a new mod level
  included, the ACTIVATE refuses (`ETAP565E`) without touching anything
  of IOS.  z/OS 2.5 is not supported.
- **3480, 3490E and 3590 units.**  There is no 3592.
- **Up to 256 units and 8 ranges per STC.**  More units, on another LPAR
  with its own STC against the same server (`ETAPE_ADMIN_GUIDE.en.md`,
  4.2.1).
- **Only on IBM Z Development and Test Environment or an equivalent
  environment, by default** (one that z/OS identifies as machine type
  1090): on any other machine the ACTIVATE refuses
  (`ETAP716E`) without touching anything of IOS (`INSTALL.en.md`, 2.1).
  `EMULATOR=NO` in ETAPECFG removes that gate **at the risk of whoever
  sets it**: on a machine that is not of type 1090, ETAPE is not
  supported in the beta; it says so at every ACTIVATE and in `STATUS`
  (`ETAP742W`).  What is not tested on a real machine: `INSTALL.en.md`,
  2.3.
- **Tested on IBM Z Development and Test Environment.**  It is not
  measured on a production IBM Z server: neither the GTF trace that shows
  that no ETAPE order reaches the channel, nor the cost per I/O for the
  other devices (about 0.54 microseconds on the test system).
- **The tape server on Windows** watches at most 510 sessions at a time:
  with more units it says so when it starts and one unit too many waits
  for another session to end.  For more, Linux (tested with 512 units).
- **With `SERVERIP2`, a mount that the server does not end in some 45 s fails**
  and the job is run again: for example, the first time it mounts an image of
  many GB copied to the folder, which it reads whole (administration guide,
  3.2).
- **The images, on a local disk** (NTFS, ext4, xfs) **or in a network
  folder.**  With a file server on another machine, SMB is tested with the tape
  server on Windows, on Linux and in a container, and NFS 4.2 on Linux and in a
  container.  NFS 3 and other makers' devices are not.  Adding to a tape of many GB (`DISP=MOD`) in
  a slow folder can take longer than z/OS waits.  On Linux, if the folder stops
  answering while a tape is being written, the server does not end its stop
  until the folder answers.  By SMB, Linux needs kernel 6.17 or later, or one with
  the fix of September 2025: without it a state file of the server can be lost.
  Before using it: administration guide, 4.3.2.
- **The cloud level (S3)** is tested with the tape server on Windows, on Linux and
  in a container, with two test stores on the same machine and with a provider's
  store, with tapes of 200 MB.  With another provider, begin with
  `etape_cloud.py probe` and with copies, without `evict` (guide, 4.3.3).  The archive classes are not accepted.
- **Metrics and alerts** are tested with receivers of our own.  Not with a real
  Prometheus, Grafana, chat or log collector.  Before relying on them, check the
  examples with their own tools and send a test to each destination
  (`ETAPE_ADMIN_GUIDE.en.md`, 8.2 and 8.3).
- **The MCP server** (`tools/etape_mcp.py`), for an AI assistant, is tested with the
  messages of the protocol and in our laboratory.  No particular client is promised: try
  the one that will be used, first with reads only (`ETAPE_ADMIN_GUIDE.en.md`, 7.8).
- **Container:** the image is built from the repository
  (`docker/Dockerfile`, `INSTALL.en.md` 5.2); there is no published image
  and no deployment for orchestrators.
- **No zIIP:** the compression on z/OS (DFLTCC) runs on the general
  processors.
- **DFSMShsm** tested in its basic cycle (migration to ML2, recall,
  backup and recovery of a data set), not in an installation with its
  real load.

## 2. Security

- **ETP2 in the clear while TLS is not turned on.**  The connection between
  ETAPESRV and the server carries the tape data; by default, with no
  encryption or authentication, and the network protects it: a segment only
  for z/OS and the server, the firewall and the address list of each system
  (`ETAPE_ADMIN_GUIDE.en.md`, 4.5.1).  TLS with z/OS AT-TLS is turned on
  system by system (4.5.2); not yet with high availability.  It was tested
  with programs in the place of z/OS, not yet with the AT-TLS of a z/OS.
- **ETAPE does not encrypt the copies in the cloud.**  They travel over
  HTTPS, and in the bucket they are the tape images as they are: turn on the
  store's own encryption and limit who can read the bucket
  (`ETAPE_ADMIN_GUIDE.en.md`, 4.3.3).
- **An alert that is sent leaves the machine.**  It carries the name of the
  server, of the library and of the z/OS system, and VOLSERs and unit numbers; never
  a job, a user or a data set.  Syslog by UDP or TCP goes in the clear.  A webhook
  has a token or a signature, not a client certificate
  (`ETAPE_ADMIN_GUIDE.en.md`, 8.3).
- **What an AI assistant reads leaves the installation.**  Through the MCP server, the
  names of jobs, users and data sets go to the provider of its model.  A person confirms
  each change, but that does not protect from a client that answers by itself, nor from an
  assistant that can read the file of the key (`ETAPE_ADMIN_GUIDE.en.md`, 7.8.4).
- **RACF not documented.**  The authorizations the STC's user needs
  (DFSMSrmm through EDGXCI, the VARY of its units, the command the RMM
  exit issues through MGCRE) have not been measured with a restricted
  user (`INSTALL.en.md`, 2.1).
- **System integrity:** the channel's storage protection is tested (an
  unauthorized program cannot read or write through an ETAPE tape what its
  key does not allow it).  The written statement of the rest is missing:
  the validation of what comes from the network, who may give the operator
  commands and the protection of ETAPE's common areas
  (`ETAPE_ZOS_INTERFACES.en.md`, A.12).

## 3. ETAPE and z/OS

- **Labels: SL, and BLP for reading only.**  Not NL, AL or NSL: z/OS
  rejects the ETAPE cartridge (it always has a VOL1) and asks for it again
  about ten times a second; after five mounts in a row the server refuses
  the next one (`ETAP593W ... REMOUNT LOOP`) and the job ends by itself
  with 413-08, the unit free (with the guard turned off, cancel it).
  Writing with NL or BLP over the VOL1 leaves the volume retained
  (`ETAPE_ADMIN_GUIDE.en.md` 6.1 and 6.5).
- **The remount loop guard needs the audit trail.**  It counts the mounts
  z/OS read and did not accept (the STC says so at each unload), whatever
  their label type; a step that only allocates the tape or an accepted
  OPEN does not count.  Without the audit trail (no journal, or stopped
  after an exchange that failed) it refuses nothing and says so in its log
  and in the start line: an NL job must be cancelled.  The refusal lasts
  30 seconds and is only for the job that looped.  **The guard is turned
  off** with `"remount_loop": {"enabled": false}` in the server's
  configuration (`ETAPE_ADMIN_GUIDE.en.md` 4.2 and 6.1).
- **The z/OS driver (the STC) and the tape server, always at the same
  level.**  An upgrade or a rollback changes both together.  With an STC
  of another level there is no compatibility path: an older one does not
  connect (`CAPABILITY WORD REQUIRED`) or has its mounts refused
  (`INVALID MNTS`), and one that does not say what z/OS did with each
  mount is served without the remount loop guard (`without CAP_VERIFY` in
  the server's log; `ETAPE_ADMIN_GUIDE.en.md` 6.1).
- **The STARTIO hook is not an IBM programming interface.**  ETAPE knows
  it and checks it on each level (`ETAPE_ZOS_INTERFACES.en.md`, 2 and 3).
  What it does not see: a PTF that changes the behavior of IOS without
  changing the level, the address of the routine or a field.  **After
  applying maintenance to z/OS**, the revalidation of
  `ETAPE_ZOS_INTERFACES.en.md` 3.8 before real work; it is the
  installation's task.
- **It does not coexist with other software that places itself in front
  of STARTIO.**  If that software came first, ETAPE does not activate
  (`ETAP713E`).  If it comes later, ETAPE's DEACTIVATE restores nothing
  (`ETAP540W`) and its block stays in the I/O path until the IPL.  It has
  not been tested with another product.
- While it is active, ETAPE does not check that the STARTIO word is still
  its own; the DEACTIVATE sees it.
- **8 KB of common storage until the IPL** for each pass-through block:
  one serves 128 activations and is reused while neither the build nor
  the unit ranges change.  With more than 1 MB, `ETAP573W`: plan an IPL
  (`INSTALL.en.md`, 2.1).
- **About 3.1 MB of fixed ECSA until the IPL** with each ETAPE version that
  changes its virtual channel, from the first ACTIVATE of that version: those
  of the one before stay, in case an I/O of then uses them, and serve again
  if you go back to it.  And **1 MB of pageable ECSA** each time the unit
  ranges change.  If several versions are
  installed between two IPLs, count it in the `CSA` of IEASYSxx.
- **About 290 KB of CSA and 128 MB of 64-bit common storage until the
  IPL** each time an STC dies and the next ACTIVATE cannot prove that its
  I/O has ended (`ETAP454W DEAD INSTANCE ABANDONED`): an I/O still under
  way could use them.  ETAPE goes on without the IPL; if it happens again,
  plan one (`ETAPE_ADMIN_GUIDE.en.md`, 9.4).
- **Pending measurements of the I/O entry:** the IOCSCP entry with a unit
  filter, and the MIH, path recovery, ERP and EOV situations
  (`ETAPE_ZOS_INTERFACES.en.md`, 2.6).
- **TCP/IP with a send buffer of 1 MB** (`TCPMAXSENDBUFRSIZE`); without
  it, writing drops to about 27 MB/s per unit (`INSTALL.en.md`, 2.1).
- **Stand-alone units with RACF TAPEVOL active:** a data set opened by
  specific volume (`DISP=MOD`, or a later file with `VOL=REF`) that goes
  on to another volume ends `937-40` if the first volume has no TAPEVOL
  profile (with RMM `IGNORE`, z/OS treats it as protected).  It is not
  ETAPE's; the remedies are in `ETAPE_ADMIN_GUIDE.en.md` (stand-alone
  units).
- **3480 and write protection:** the 3480 has no logical write protection.
  When z/OS has to protect the volume (RACF with READ only, an RMM
  OPENRULE, or DFSORT with `SORTOUT DISP=MOD` on a stand-alone unit), it
  asks the operator with `IEC135A U`, as with the real unit.  ETAPE always
  mounts write enabled: mounting the tape again does not help and the job
  ends `413-08`.  The remedy: a 3490E, which has the protection and does
  not ask, or IBM's, READ access to the `IEC.TAPERING` profile of the RACF
  class FACILITY (not tested with ETAPE).  ETAPE's 3590 does not announce
  that protection either (not tested: expect the same as on the 3480).
- **Security erase (DATA SECURITY ERASE, the one of RMM's `EDGINERS
  ERASE`):** it takes out of the tape's image everything from the position
  to the end, and the order ends once that is on the server's disk.  The
  volume label stays.  **It does not write over the disk blocks that become
  free, nor does it reach the copies that already exist:** the quarantine,
  those in the cloud and the backups.  What to do with them, in
  `ETAPE_ADMIN_GUIDE.en.md` 6.3.

## 4. Operation

- **A CANCEL inside the OPEN, the CLOSE or the EOV** (most often, a job
  waiting for its mount): the job ends and the unit is reused, but a small
  remnant (about 1.2 KB) stays in the SQA and the ESQA, owned by the
  initiator's address space (`ETAP628W ... R=1`).  No IPL: stop and start the initiator at a time
  without jobs (`ETAPE_ADMIN_GUIDE.en.md`, 9.5).
- **The demount messages pile up** in the AMRF with stand-alone units or
  units of an MTL (`IEF234E`, `IEC502E`), as with real units: delete them
  or do not retain them with MPFLSTxx (`ETAPE_ADMIN_GUIDE.en.md`, 10.1).
- **The MIH does not see an I/O that ETAPE retains waiting for the
  server**, on purpose.  If the server does not come back,
  `F ETAPESRV,FAIL,UNIT=dddd` ends it with an I/O error
  (`ETAPE_ADMIN_GUIDE.en.md`, 9.1).
- **A cut write is not repeated.**  The volume stays retained and the
  operator decides: release it, take it back to its last committed file or
  replace it.  When a job writes a tape again from its start, the tape's old
  files almost never come back: the OPEN already commits the new labels, as
  on a real tape (`ETAPE_ADMIN_GUIDE.en.md`, 6.5).
- **A new file on a very big tape, as its first use after a restart of the
  server.**  The first time that a tape is mounted after a start, the server reads
  it whole, and the OPEN of a new file waits for that reading, whatever the job is
  going to write.  With a tape of tens of GB, if the reading takes more than some
  7 minutes, z/OS does not wait: the job fails and the volume is left retained
  (`DIRTY`), to be taken back to its last good file (`ETAPE_ADMIN_GUIDE.en.md`,
  6.5).  `DISP=MOD` does not wait for that reading: its limit is that of the copy
  (same guide, 4.3.2).
- **The UTC time of z/OS and that of the server must be the same**, within
  two minutes, with RMM libraries.  A z/OS system with its TOD clock in
  local time needs a change in `SCRDELTA` and `SCRFULL`
  (`ETAPE_ADMIN_GUIDE.en.md`, 6.3).
- **Never a manual VARY ONLINE** of an ETAPE unit with the STC active: it
  is left ready without a tape and its mount fails.  The ACTIVATE varies
  the units online (`ETAPE_ADMIN_GUIDE.en.md`, 9.6).
- **If the network folder of a library is missing when the server starts**, the others
  are served and the mounts of its tapes wait.  But none is served if the missing one is
  that of the first library (put it on a local disk) nor, with high availability, if any
  is missing.  A job that asks for a scratch tape of the missing one does not wait: it
  ends in error.  A folder that is mounted on the machine after the server started is not
  seen in a container, and with systemd that is not tried yet: if it is not seen, restart
  the server (`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2).
- **A server that is dead tells nobody.**  Its alerts stop with it: somebody has to
  look from outside, or miss its heartbeat, which is asked for with
  `heartbeat_minutes` (`ETAPE_ADMIN_GUIDE.en.md`, 8.3).
- **With high availability, the certificates of the node that waits are not in the
  alerts**, which are those of the one that serves: its log and its
  `GET /api/v1/ha` have them (`ETAPE_ADMIN_GUIDE.en.md`, 4.4).
- **A z/OS whose clock is behind is only seen as it connects.**  What it sends later
  may arrive late, and that looks the same as a clock that is behind
  (`ETAPE_ADMIN_GUIDE.en.md`, 8.3).
- **The alerts go to a webhook or to a syslog**, with no outgoing proxy.  There is no
  mail nor SNMP: a program that receives the webhook can do either.  By UDP and TCP
  nobody knows whether they arrived.
- **High availability of the server:** the takeover with two nodes needs
  a `fence_command` that the installation writes for its environment
  (`ETAPE_ADMIN_GUIDE.en.md`, 4.4).  The libraries of a store with `ha` never go in a
  server without it, which does not always see the node that serves them: both would write
  the same tapes (4.3.2).
- **Sizes:** blocks of up to 65,535 bytes on 3480 and 3490E and 262,144
  on 3590; a cartridge of up to 4 TB (`ETAPE_ADMIN_GUIDE.en.md`, 4.2 and
  6.6).
- **Long channel programs:** up to 256 CCWs in one data chain, up to 31
  jumps inside it (each TIC counts one, and every 16 CCWs in a row one
  more), and about 950 different CCWs in the whole program.  Beyond that
  the program ends with an I/O error (a program check, or a permanent
  equipment check: ERA 47 on a 3480, 2C on a 3490E), never with wrong data.  It concerns programs that build very long channel
  programs of their own (EXCP); the longest one seen in the tests has 16
  CCWs.  BSAM with `NCP=255` and `MULTACC` is not tested.

## 5. Version

The first public beta is 0.1.0.  Until 1.0.0, the configuration, the ETP2
protocol and the API may change between versions; each change that
affects an installation will be stated with the version that brings it
(`ETAPE_ADMIN_GUIDE.en.md`, 11).
