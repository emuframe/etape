# ETAPE: changes of each version

Espanol mas abajo.

## English

Every version of Emuframe Tape Server (ETAPE) has its entry here, the
newest first.  Not every version is published: a published version
contains its own changes and those of every entry below it.  The date is
that of the publication or, in a version that was not published, the day
it was finished.

The steps to update from the previous published version are in
`RELEASE_NOTES.md`.  When versions are skipped, read the last line of "z/OS
part" in each entry in between: it says which exits have to be reloaded.

### 0.1.6 (30 December 2026, published)

Defects found in a review of the whole product and in its tests, and corrected.  Only
the one of a FORCE right after a CANCEL was seen with a job, in a test.  Normal work
does not change.

**z/OS part**

- **The I/O path runs in fixed storage.**  Part of the code that a STARTIO enters
  with the interrupts off was in pageable common storage: on a system short of real
  storage it could end in ABEND 0C4.  It takes about 12 KB of fixed ECSA, once for
  each different `IFG019VM`, until the IPL.
- **A unit no longer stops after 16.7 million waits** in one IPL.  Before, it then
  refused every I/O until an IPL.
- **A DEACTIVATE or a stop is refused when z/OS does not let a unit go offline**, for
  example with an `IEF238D` that nobody answered (`ETAP749W`, new).  Before, ETAPE
  went away and left the unit online with nothing behind it.
  `F ETAPESRV,RECOVER,UNIT=dddd` also brings back a unit that stayed offline
  (`ETAP752I`, new).
- **A FORCE right after a CANCEL** no longer makes the next DEACTIVATE be refused
  (`ETAP299W`).
- **An output CLOSE at the moment when the started task dies** ends with an error
  (`ETAP070E`, U0326) if its last blocks did not reach the server.  Before, it could end
  well, or wait until a CANCEL.
- **A security erase erases.**  DATA SECURITY ERASE, the order of RMM's `EDGINERS
  ERASE`, takes out of the tape's image everything after the position; the volume label
  stays.  Before, it ended well and the data stayed.  An erase that does not follow an
  ERASE GAP is rejected, as on the real units.
- **An I/O that lost its owner** is not forgotten when another address space uses the
  unit, and if the first forced end fails it is tried again each minute (`ETAP750W`, new).
- **A block written with more than 16 data-chained CCWs** is no longer rejected.
- **ETAPECFG in a data set that is not `RECFM=FB LRECL=80`** is refused with its reason
  (`ETAP751E`, new).  Before, the messages named parameters that were there.
- The unit table no longer takes 36 KB of CSA below 16 MB.
- A server port above 32767 is shown as it is.
- `ETAP633I` says "FROM THE SERVER": a tape that waits is not always one of the cloud.
- **The first ACTIVATE takes about 3.1 MB of fixed ECSA** for its new channel core,
  once, and 8 KB for its new pass-through block; the previous ones stay until the IPL.
  Without it, the ACTIVATE is refused (`ETAP333E`).
- **The OCE exit `IFG019VM` changes: reload its three exits.**  `ETAPUX20`, `ETAPSCRD`,
  `SCRDELTA` and `SCRFULL` do not change.

**Tape server and web**

- **After a silent cut of the network, every unit comes back at once**, also with as
  many sessions as the server admits.  Before, with all of them open, none came back
  until the TCP keepalive ended the first of the old ones.
- **A NAS that does not answer is no longer taken for an empty folder.**  The server
  writes nothing until it knows that the folder is still its own, tapes in the cloud are
  not given for lost, and a start without the NAS is tried again instead of asking for
  the folder to be created.
- **A tape that could not be read for a moment while the server started** is read again
  by itself.  Before, it stayed retained until the next start, and RMM was told of a
  write error that did not exist.
- **RMM is told of a write error only when a write was cut**, not for a tape that was
  only read.
- **A tape that has to be read whole before its mount** no longer ends in S413 with
  `SERVERIP2`: the mount waits, and the console says so (`ETAP633I`).
- **A library whose name has `@`, `#` or `$`** can be managed from the web and the tools.
- **When the folder of the first library does not answer**, `/health`, `/ready` and what
  does not need the users go on; the rest answers 503 in seconds.  Before, the whole
  API stopped for every library.
- **The administration journal** no longer repeats a number when a tool writes beside the
  running server, and the web shows every line.
- **On Windows, the data folder is no longer left open to every user of the machine**:
  the service script leaves it to the system, the administrators, who installs and the
  account of the service, or says how to do it when it holds other files.  The server
  warns when others can read its API token.
- **On Windows, not every user of the machine can change the server's programs any more.**
  Under the root of a disk the installation folder let them, and the service runs those
  programs with its account: `install-etape-service.ps1 -Install` leaves them only the
  right to read, or says how when the folder holds other files.
- **On Windows, the service starts with the account that the script makes.**  With the
  default account, `etape`, the task was registered and Windows never ran it, because the
  account had no right to log on as a batch job; the script said that it was started.  Now
  `-Install` gives it that right, and `-Install` and `-Start` say so when Windows does not
  run the task.
- **The service is installed on a Windows of any language with `LOCAL SERVICE`**, and
  when Windows refuses the task the script says so and stops.  Before, it said that the
  task was registered.

**Documentation**

- Administration guide: a security erase and the copies it does not reach (6.3), a unit
  that does not go offline (2.2 and 9.4) and the first library's folder (4.3.3).
- Installation: do not keep a library under a folder named `etape-state` or
  `quarantine`.

**Known limits**

- With `SERVERIP2`, a mount that the server does not end in some 45 seconds for another
  cause fails, and the job is run again: for example, the first mount of an image of
  many GB that was copied to the folder.
- A security erase does not write over the disk blocks that become free, nor does it
  reach the quarantine, the copies in the cloud or the backups.
- A job that is cancelled inside the OPEN of a tape leaves about 1.2 KB of common storage
  until its initiator ends (administration guide, 9.5).

### 0.1.5 (29 December 2026, not published)

The tapes on a NAS and in the cloud with the tape server on Linux and in a
container: tested, and what the tests found, mended.  With the tapes on a local
disk normal work does not change.

**z/OS part**

- The same code as 0.1.4, with the new number: driver and server always go
  together.
- The OCE exits do not change: they are not reloaded.  The channel core is
  the one that 0.1.4 left in the system.

**Tape server and web**

- **The tape server on Linux and in a container, with the tapes on a NAS (SMB or
  NFS 4.2) and copies in the cloud, is now tested**, and so are the copies in the
  store of a cloud provider.
- **A read that the network cuts** is made again for up to 30 seconds, and a read
  that fails is never taken as a damaged tape.  Before, on Linux with an SMB folder,
  a cut during a read could be taken as the end of the file, and a good tape could
  be retained as damaged.
- **The lock of a network folder** that is lost with the connection is noticed and
  taken again, and two servers on two machines no longer write the same tapes: the
  one that lost the folder stops.  A start that is refused says who holds it.
- **The server writes nothing late in a folder that another one took**: after a silence
  of the NAS it asks whose the folder is before it writes.  On NFS 4 the system also
  drops what was waiting to be sent; in SMB that can still arrive
  (`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2).
- **A cut of seconds on NFS 4** can take the lock of the file that is being written.
  The server writes it again, and the job goes on.
- **`"ha"` with the folder on NFS 4** is now tested; up to 0.1.3 no server started there.
- **The users database** works in an SMB folder mounted on Linux.
- **A stop with a folder that does not answer** lets go the libraries of the other
  folders, so that another server can serve them.
- **A scratch mount of a library on a local disk** no longer waits for a NAS that does
  not answer.
- **A tape that is only in the cloud** comes back to a large disk that is nearly
  full: 20 GiB free are enough.
- **A bucket copied to another store**, with other versions of its objects, can be
  used: `rebuild` takes them after comparing each image.
- **A new authority of the store (`ca_file`)** needs no restart.
- **`rebuild` and `prune` run as root** leave their files to the owner of the folder.
- **`tools/etape_cloud.py` and `tools/etape_standalone.py`** take `--cafile` and
  `--insecure-loopback`, and no longer use the proxy of the environment.
- **A start that fails by something that may pass** (the file server does not answer)
  ends with exit status 1, and the service is tried again; 2 is left for what somebody
  has to mend.
- A mount that does not let the server narrow the permissions of its secrets is a
  warning that says how to mount it.
- **A tool that root runs on a NAS where root has no rights** says that it has to be
  run as the account of the server.
- **A change noted in the administration journal after a cut** is no longer lost with
  the line that the cut left half done.

**Documentation**

- On Linux the service starts after its disks are mounted (`RequiresMountsFor=`), and
  the guide gives the lines that make it wait for a NAS.  An installation that
  already exists does not change by itself: add those lines to its unit.
- The `docker run` commands of the guide have `--restart unless-stopped` and
  `--stop-timeout 120`.  A container made before needs to be made again with them.
- Administration guide: what NFS 4 needs (4.3.2), and the rule for a bucket that
  keeps versions (4.3.3).

**Known limits**

- The NAS was tested with a file server of another machine, by SMB and NFS 4.2; NFS
  3 and other makers' devices, not yet.  The cloud level, with one provider and
  tapes of 200 MB.
- After a CANCEL and a FORCE together of a job that waits for its tape, DEACTIVATE
  can be refused (`ETAP299W`) until `F ETAPESRV,RECOVER,READERS`.

### 0.1.4 (28 December 2026, published)

Where the tapes are kept can be chosen: the server's own disk, a network
folder (NAS) or, behind either of them, an S3-compatible cloud.  With the tapes
on a local disk and nothing new in the configuration, normal work does not
change.

**z/OS part**

- **A mount can wait for a tape that is in the cloud.**  The job waits as
  long as the server takes to bring it, the console says so (`ETAP633I`, and
  `ETAP634I` every five minutes), and meanwhile the job can be cancelled and
  the unit is free again.
- **`DS QT` on a unit in use** no longer leaves its job waiting for ever.  The
  command answers code 07 for that unit while its job waits for data or for its
  tape, `ETAP635I` says so, and the job goes on.  With the versions before this
  one, do not use `DS QT` on an ETAPE unit that a job holds; if it happened,
  cancel the job or use `FAIL,UNIT=dddd`: no IPL is needed.
- **The driver and the server go together**, as always: update both.
- **The first ACTIVATE takes about 3.1 MB of fixed ECSA** for its new channel
  core, once; the previous one stays until the IPL.  Without it, the ACTIVATE is
  refused (`ETAP333E`).
- The OCE exits do not change: they are not reloaded.

**Tape server and web**

- **The folder of a library on a NAS** (SMB or NFS).  The server finds out
  that it is a network folder and flushes to the file server what each job
  writes; on SMB it also reads it back and compares it.  On Linux it does not
  start with mount options that can lose data.
  `python tools/etape_storage.py FOLDER` tries it before it holds tapes.
- **A cloud level (S3).**  Each closed tape is copied to the bucket and
  checked.  If you want, the tapes that are not used leave the disk and come
  back when a job asks for them.  From the bucket, a library whose disk was
  lost can be made again.  It is configured in the server's file; the web has
  a new page, "Cloud", and `python tools/etape_cloud.py` is its tool.
- **A folder that stops answering** no longer stops the units of the other
  libraries: only its own wait.  A job that was reading waits and goes on by
  itself when the folder is back; a tape that was only being read is free with
  no operator command.  If the folder is not back within about a minute, a job
  that was writing ends with an I/O error and its volume is retained, and one
  that asks for a tape ends with S413.
- **Python without the global lock (3.14t)** can be used for the server: it is an
  option for many tapes at once.  Installation guide, 2.2.

**Documentation**

- Administration guide: the folder on another machine (4.3.2) and the cloud
  level (4.3.3).

**Known limits**

- The NAS was tested with SMB on a file server of another machine; NFS and
  other makers' devices, not yet.  The cloud level was tested with a test S3
  store, not yet with a provider.  Both were tested with z/OS and the tape
  server on Windows; with the server on Linux or in the container, not yet.
- Adding to a tape of many GB (`DISP=MOD`) in a slow folder can take longer than
  z/OS waits: administration guide, 4.3.2.

### 0.1.3 (27 December 2026, published)

What a retained volume can still give back, its replacement in an RMM
library, the scratch jobs in UTC, and an ACTIVATE or a DEACTIVATE that no
longer gets stuck.  Normal work does not change.

**z/OS part**

- **`SCRDELTA` and `SCRFULL` send the time of each return in UTC.**  Before,
  they sent the local time of z/OS.  Now they ask RMM for its extract in UTC
  and check that it is; if it is not, the SELECT step ends with RC 12 and
  nothing is sent.
- **First installation with DFSMSrmm libraries.**  `SCRDALOC` also creates the
  data set of RMM's messages that `SCRDELTA`, `SCRFULL` and `EXPROC` need, and
  can be run again.  The installation guide puts `SCRDALOC` and `SCRFULL` after
  the first ACTIVATE: before it, `SCRFULL` sends nothing.
- **On updating:** replace both jobs with those of this version, after the
  server, and put the installation's names and condition back in them
  (`INSTALL.en.md`, 7.2).
- **A started task cancelled while it activates or deactivates.**  Before, a
  CANCEL of ETAPESRV at certain moments of a DEACTIVATE, of the ACTIVATE that
  recovers a started task that ended badly, or of an ACTIVATE with another
  `UNITS=`, could leave ETAPE refusing every later ACTIVATE (`ETAP428E`,
  `ETAP297E` or `ETAP496E`), in the worst case until an IPL.  Now the next
  START and ACTIVATE recover it.  On a system that an earlier version already
  left refusing with `ETAP428E`: first `C ETAPESRV`, `S ETAPESRV` and
  `ACTIVATE`; only if it still answers `ETAP428E` does it need an IPL.
- **An ACTIVATE that could not be undone.**  Before, if the ACTIVATE of a new
  started task was refused while a tape operation of another job had left its
  count in ETAPE's tables (`ETAP582E`, then `ETAP250E`), `DEACTIVATE` answered
  that nothing was active and every later `ACTIVATE` was refused (`ETAP428E`);
  only cancelling the started task helped.  Now `DEACTIVATE` or `P ETAPESRV`
  finishes undoing it (`ETAP251I`), after `RECOVER,READERS` if `ETAP299W` was
  shown.
- **A DEACTIVATE refused by chance.**  Before, a tape OPEN, CLOSE or end of
  volume of any job, passing at that very moment, was enough to refuse a
  DEACTIVATE (`ETAP299W`).  Now ETAPE waits for it, about one second at most;
  only one that stays refuses the order.
- **A DEACTIVATE refused after a `FAIL`.**  Before, after `FAIL,UNIT=` on a
  unit whose rewind and unload was waiting for the server, `DEACTIVATE` was
  refused (`ETAP239W`) with nothing running, until the unit was used again.
  Now it is accepted.
- **A unit that lost the server is always usable again.**  Before, when the
  session with the server was lost at certain moments (while a volume was
  being unloaded; in a read, when the volume could not be mounted again; when
  the server answered a read with an error of its own; while the next job
  already waited for the unit), the unit stayed out of service
  (`ETAP347W`; its next jobs ended with S413-08), `DEACTIVATE` was refused
  (`ETAP255W`) and only `C ETAPESRV` and a new start freed it.  Now the unit
  retires the lost session by itself (`ETAP339I`) and serves the next job; if
  it cannot at once, it tries again every few seconds.  `DEACTIVATE` is no
  longer refused either after a mount that failed when the session was lost.
- **A job that changes volume while the server is lost.**  Before, if the unit
  could not retire its session, the job waited until a CANCEL, and
  `FAIL,UNIT=` was refused.  Now it ends with its I/O error.
- **Orders that say what they do.**  `RECOVER,UNIT=` on a unit it cannot
  recover answers at once (`ETAP272E R=6`); before, it was accepted and never
  ended.  `FAIL,UNIT=ALL` says when a unit refused it (`ETAP453W`).
  `ETAP255W` says that a unit still has work.
- **The error of a request that ETAPE ends** (`FAIL,UNIT=`, a lost session with
  the server, the end of the recorded data) has now the format of the unit's
  own type on a 3490E and a 3590.  Before, a 3490E said that the volume was
  fenced, and a 3590 could show `IOS000I` with `DEVICE REPORTED UNKNOWN MESSAGE
  CODE`.  A 3480 does not change.
- **An ACTIVATE cancelled at its very start**, after another one that had
  failed, no longer leaves the units isolated until a `RECOVER`.
- **Isolated units and the OCE exits.**  Before, with a unit isolated, the
  ACTIVATE after reloading the exits could be refused (`ETAP104E`, and
  `ETAP105I` with `S=10`).  Now it is accepted, and the unit is recovered
  afterwards.
- **A DEACTIVATE refused at its last step (`ETAP249E`).**  Before, when z/OS
  did not remove ETAPE's end-of-task monitor, repeating the order was always
  refused and the started task had to be cancelled.  Now DEACTIVATE, or `P
  ETAPESRV`, can be repeated and finishes it.
- **Two started tasks.**  If another ETAPESRV has taken ETAPE over meanwhile,
  the DEACTIVATE or the `P` of the first one leaves it alone and says so
  (`ETAP748W`, new).
- **A job that asks for a unit just after another one was cancelled at its
  mount.**  Before, if ETAPE could not serve mounts at that moment (for
  example during an ACTIVATE with the server stopped), the new job's mount
  was dropped and the job ended with S413-08 (`ETAP488I`).  Now the mount is
  kept and served as soon as it can be.
- **An ACTIVATE that fails while a job still holds a unit** from a started
  task that ended badly.  Before, that job's I/O could go to the device
  (`IOS003A`) and its CANCEL did not end.  Now ETAPE goes on ending that I/O
  with an error, as before the ACTIVATE, and says that its hook stays
  (`ETAP622W R=1`): the next ACTIVATE replaces it.
- **Every tape request has an owner that ends it.**  In very rare moments,
  after a job was cancelled or z/OS gave up on a mount, the next request on
  that unit could be accepted with nobody to end it, and its job waited until
  a CANCEL.  Now it is served, or it ends with an I/O error.  It has not been
  seen on a system.
- **After a mount that z/OS gives up on, the unit serves the next job at
  once.**  When the server does not answer a mount, z/OS stops waiting by its
  own clock (IEF696I).  The unit then refused every job (S413-08) for about
  4 minutes, even with the server back.  Now it is free in the same second
  (ETAP350W).
- **The end of the started task is always recorded.**  In very rare moments it
  was not, and ETAPE could refuse every later ACTIVATE (`ETAP428E`) until an
  IPL.  The same for one tape operation that `RECOVER,UNIT=` could leave out
  of its count (`ETAP582E`).  Neither has been seen on a system.
- **The first ACTIVATE takes about 3.1 MB of fixed ECSA** for its new channel
  core, once, from any earlier version; the previous one stays until the IPL.
- **The three OCE exits have to be reloaded** (`INSTALL.en.md`, 7.2), also
  when going back to an earlier version.

**Tape server and web**

- **A tape just written, with the disk full.**  Before, if the server could
  not record that a scratch volume was in use (a full disk at that moment)
  and it was then restarted, the volume was scratch again.  A stand-alone
  library could give it, with its files, to the next job.  Now the server
  records it again until it can, and a stand-alone library never gives as
  scratch a volume that is not blank: it is taken out of scratch, with a
  warning in the server's log.
- **Back to the last committed file, also when the write was cut in file
  1.**  Before, such a `DIRTY` volume could only be replaced, also when the
  job was extending file 1 (`DISP=MOD`), and everything it held was lost.
  Now the server names the files that would come back and gives them back if
  the operator accepts them; it says when they are of the file that was being
  extended.
- **The replacement of a `RECOVERY` or `REJECTED` volume in an RMM
  library** (new).  Before, if the server did not let the operator release it
  or take it back, it stayed retained.  Now the operator orders its
  replacement, from the web (Retained, **Replace with RMM**) or with `python
  tools/etape_standalone.py replace LIB VOLSER --operator NAME`; it is done
  when RMM releases the volume, and until then it can be cancelled.
- **Where a replacement is.**  Before, only the server's log said it.  Now
  the web and `GET /api/v1/retained` say who ordered it, which step it is in,
  what it waits for and the last error of RMM.
- **What is left to do in RMM.**  Before, going back told how to remove the
  mark to replace the volume, but not the write error that the server had
  recorded in RMM, for which RMM could mark it to be replaced again.  Now the
  release, going back and the cancel of an order give all the commands in
  their order and what to look at first, also when RMM is already releasing
  the volume; the web shows them ready to copy.
- **Files that come back stay safe in RMM.**  Before, when RMM had the volume
  as scratch and the operator took files of it back, the server gave it back
  to RMM as scratch by itself, and the next job could write over them.  Now
  it leaves its `HOLD` on, and says so; if it had not put one yet, it does so
  within minutes or, with `rmm_agent` off, tells the operator the command.  And
  if that volume is cut again, the server no longer replaces it by itself.
- **A blank volume that the server gives back to RMM.**  Before, if the
  expiration processing of RMM ran while the server held it, it stayed waiting
  to be replaced for ever.  Now the server confirms its replacement or, if it
  was released and not replaced, tells the operator the command.
- **Going back, cut half way by the end of the server.**  Before, in an RMM
  library, the server could replace the volume when it started again.  Now it
  waits, for a day, for the operator to ask again.
- **The write error that the server records in RMM** is no longer sent for a
  volume that the operator has put back in service meanwhile.
- **A replaced volume that is in use again.**  Before, if a job wrote on it
  before the server gave it back to RMM as scratch, the server gave it back
  all the same, and that data could be lost.  Now it looks first.
- **A state journal with a damaged line.**  Before, a line cut short by a
  crash could stop the server from starting.  Now it is skipped, and the log
  says so once.
- **The time zone of the server no longer matters.**  Before, with RMM
  libraries, a server in another time zone than z/OS could put back in
  scratch a volume that had been written again.  Now what counts is that both
  have the same UTC time, within two minutes.  With the jobs of an earlier
  version, a volume written again does not go to scratch either, but more
  returned volumes stay PRIVATE.
- **A volume written less than 10 minutes before its notification** is not
  marked scratch by `SCRDELTA` or `SCRFULL` either; the next run does it.  Run
  `SCRDELTA` daily or, if it only runs after each EXPROC, at least 10 minutes
  after the EXPROC ends (`ETAPE_ADMIN_GUIDE.en.md`, 6.2).
- **A notification older than RMM's answer that the volume holds data** no
  longer puts it back in scratch.  And if RMM returns the volume after that
  answer, the server asks RMM again.
- **A `HOLD` of the installation's also protects a `DIRTY` volume.**  Before, in
  an RMM library, the server took that `HOLD` off by itself when it marked the
  volume to be replaced, and RMM could then expire what the `HOLD` kept.  Now
  the volume waits, and the web and the tool say so, with the command to give
  (`RMM CHANGEVOLUME VOLSER NOHOLD`).  Once the installation removes the `HOLD`,
  the replacement goes on by itself.
- **After a volume is taken back, look at its action on release.**  An
  expiration processing that ran while it was retained may have set `REPLACE`,
  and then RMM lets no job write on it.  The answer now says so, with the
  command that puts it right.
- **A replacement confirmed just before the server fell** no longer leaves the
  volume waiting in RMM to be initialized.
- **Users.**  A user's own password is not changed when the administration
  journal cannot be written, like every other change; and two security
  administrators can no longer be removed at the same time and leave none.
- **A replacement that fails in a stand-alone library.**  Before, the answer
  was that the volume was not replaced, but the server replaced it a minute
  later and did not leave it as scratch.  Now the answer says that the server
  tries again every minute, and the volume ends as scratch.
- **Web.**  Retained: a stand-alone `RECOVERY` or `REJECTED` volume can always
  be replaced there.  Units say "No session" or "Ready"
  instead of "Free" and "Session".  Audit says how many lines it read and which
  command reads older ones.  When a change gets no answer, the message says
  where to look before repeating it.
- **The expiration of a retained volume.**  Before, the server used its own
  day, and could ask RMM to release the volume some hours early.  Now it waits
  until that day is over in every time zone.

**Documentation**

- Retained volumes, brought up to date: what to do first not to lose data,
  which files come back and when not to delete them, and the replacement in an
  RMM library, with what to do if it does not go on
  (`ETAPE_ADMIN_GUIDE.en.md`, 6.5).
- The way out, without an IPL, of `ETAP250E`, `ETAP272E` with R=6, `ETAP239W`,
  `ETAP300W`, `ETAP347W` and `ETAP511W` (`ETAPE_ADMIN_GUIDE.en.md`, 9.4 and
  9.7).

**Known limits** (those of 0.1.2, with these changes)

- No longer limits: the `DIRTY` volume cut in file 1 that did not go back, the
  `RECOVERY` or `REJECTED` one that stayed retained in an RMM library, the time
  zone of the server, and the two cases in which the next ACTIVATE could be
  refused until an IPL.
- When a job writes a tape again from its start, the tape's old files almost
  never come back: the OPEN already commits the new labels, as on a real tape.
- In an RMM library, a replacement waits for RMM to release the volume.  With
  a `HOLD` of the installation's on the volume, the server refuses the order,
  and a `DIRTY` volume, which needs no order, waits until that `HOLD` is
  removed.
- If the server falls just after putting its own `HOLD` in RMM and before
  recording it, it takes it for one of the installation's: the volume waits
  until somebody removes it.
- A `DIRTY` volume that an earlier version had already marked lost its `HOLD`
  then.  To keep what it holds, take it back to its last committed file and
  give the commands of the answer.
- Before going back to an earlier version, also take back the `DIRTY` volumes
  that wait for a `HOLD`, or leave `rmm_agent` off: the earlier version takes
  it off.
- Before going back to an earlier version, cancel the open orders, give the
  RMM commands of the answer and wait until the step of each volume whose order
  was cancelled is `hold` (`observed`, if it has a `HOLD` of the installation's)
  before stopping the server: the earlier version does not read the orders
  (`ETAPE_ADMIN_GUIDE.en.md`, 6.5).
- A z/OS system with its TOD clock in local time needs a change in `SCRDELTA`
  and `SCRFULL` (`ETAPE_ADMIN_GUIDE.en.md`, 6.3).
- On going back to an earlier version, the server must have the time zone of
  z/OS again (`INSTALL.en.md`, 7.3).

### 0.1.2 (24 December 2026, not published)

Fixes and small improvements.  Normal work does not change: the same units,
configuration, tapes and protocol.

**z/OS part**

- **The ACTIVATE after the started task ends badly, with the OCE exits
  already reloaded.**  Before, every ACTIVATE was refused (`ETAP104E`, and
  `ETAP105I` with `S=10`) until an IPL.  Now it takes the new copy
  (`ETAP107I`).
- **An ACTIVATE refused before it takes over a started task that ended
  badly** (a mistake in ETAPECFG, for example).  Before, it took ETAPE out of the I/O path until the next good
  ACTIVATE, and `P ETAPESRV` was refused.  Now it changes nothing: the I/O
  to a unit that a job holds still ends with its error, and `P` ends that
  started task.
- **A job waiting for the tape when the started task ends badly.**  Before,
  in two rare cases it could wait until a CANCEL.  Now it gets its I/O
  error.
- **An I/O that is already being ended.**  Before, `FAIL,UNIT=dddd`, a
  DEACTIVATE or the automatic check could end it a second time.  Now they
  leave it alone: `FAIL` answers `ETAP320W` (repeat the command) and, if
  that end never reaches the job, `ETAP746W` (new) names the unit.
- **`RECOVER,UNIT=dddd` with ETAPE inactive.**  Before, it was enough that
  the unit was offline, even if a job still held it.  Now it also has to be
  free; if it is not, `ETAP447E`.
- **On updating**: `IFG019VM` changes and its three exits are reloaded;
  `ETAPUX20` and `ETAPSCRD` do not change.

**Tape server and web**

- **Back to the last committed file** (new).  Before, a `DIRTY` volume (a
  cut write) could only be replaced, and everything it held was lost.  Now the
  operator can take it back to its last committed file, from the web
  (Retained) or with `python tools/etape_standalone.py rollback`.  It never
  happens by itself.
- **A release that brings back files the cut job was writing over.**
  Before, they came back without a word, even those of an earlier use that
  had already expired.  Now the release names them and brings them back only
  if the operator accepts it.
- **A volume's journal with its last line damaged.**  Before, the volume
  was released without a warning.  Now, if that line may have been the
  record of a cut write, the operator is told first.
- **Times.**  Before, the state files, the journals and the quarantine
  folders had the local time of the server.  Now they have UTC, ending in
  `Z` (the exceptions, in `ETAPE_ADMIN_GUIDE.en.md`, 4.3); the old ones are
  still read.
- **The web is served whole.**  Before, an update left half done could be
  served.  Now the server checks the files against their list and does not
  serve an incomplete web: while it runs, it goes on with the previous one;
  at a start, `/ui/` says that the web is not complete.
- **A refused TLS connection to the API.**  Before, it left a program trace
  in the log.  Now it leaves one line with its reason; if it is repeated,
  one line a minute with the count.

**Documentation**

- The time zone of the server, new: how to check it and how to set it, also
  in a container (`INSTALL.en.md`, 2.2 and 5.2; `ETAPE_ADMIN_GUIDE.en.md`,
  6.3).
- When the OCE exits are reloaded and when they are not, and what to do with
  `S=10` (`INSTALL.en.md`, 7).
- Retained volumes: what can be done with each one, and what to check
  afterwards in RMM and the catalog (`ETAPE_ADMIN_GUIDE.en.md`, 6.5).

**Known limits** (the rest, in `ETAPE_BETA_LIMITS.en.md`)

- With RMM libraries, the server must have the time zone of z/OS, daylight
  saving time included.  If it does not, a volume that has been written
  again can go to scratch.  Also in 0.1.0 and 0.1.1.
- A `DIRTY` volume whose write was cut in file 1, also when extending it
  with `DISP=MOD`, does not go back: the server cannot tell an earlier use of
  the volume from the file that was being extended.  It is replaced, and its
  old image stays in quarantine.
- In an RMM library, only a `DIRTY` volume is replaced, by the RMM flow when
  RMM releases it.  A `RECOVERY` or `REJECTED` one that the server does not
  let the operator release or take back stays retained.
- Two cases found by reading the code, never seen, in which the next
  ACTIVATE could be refused until an IPL.  One: a CANCEL of ETAPESRV at one
  exact instant, while its ACTIVATE takes over a started task that ended
  badly.  The other: that ACTIVATE fails after taking it over, and the OCE
  exits are then reloaded.  The second one is avoided by not reloading them:
  correct the cause and give the ACTIVATE again.

### 0.1.1 (23 December 2026, published)

Fixes found by reviewing the code against IBM's manuals.

**z/OS part**

- **Recovery after the started task ends badly.**  Before, if z/OS could
  not say at that moment where ETAPE keeps its record of storage areas, a
  later START could free storage that was still in use.  Now the ACTIVATE
  stops before it changes anything (`ETAP745W`, `ETAP297E` and `ETAP082E`),
  and the next START does the recovery.
- **A job waiting for the tape when the started task ends badly.**  Before,
  if the job was not running at that moment (swapped out, for example), it
  could wait until a CANCEL.  Now it gets its I/O error when it runs again.
- **3480, supervisor commands.**  Before, SUSPEND MULTIPATH RECONNECTION and
  SENSE PATH GROUP ID were accepted after a MODE SET that inhibits them.
  Now they end with a command reject, as on the real unit.
- **SYNCHRONIZE.**  Before, it did not report an incorrect length.  Now it
  does when the channel program does not suppress it, as on the real unit.
- **On updating**: no exit is reloaded; `IFG019VM` and `ETAPUX20` do not
  change.

**Tape server and web**

- No change, except for the version they show.

**Documentation**

- A 3480 and write protection: why z/OS asks with `IEC135A U` and what to do
  (`ETAPE_BETA_LIMITS.en.md`, 3).
- A library with two media: one storage group and one VLPOOL for each, both
  in `SCRPOOL=` (`INSTALL.en.md`, 2.1).
- Recovery: a unit that is assigned and boxed (`ETAPE_ADMIN_GUIDE.en.md`,
  9.6) and an `ETAP297E` that comes again (9.7).  The `IEC502E` messages
  that are left (10.1).

**Known limits**

- After the started task ends badly, do not reload the OCE exits before the
  next ACTIVATE: every ACTIVATE would be refused until an IPL.  Corrected in
  0.1.2.
- The other defects that 0.1.2 corrects are also in this version.

### 0.1.0 (2 December 2026, published)

The first public beta: a virtual tape library for z/OS 3.1 and 3.2.  Not
for production.

**z/OS part**

- 3480, 3490E and 3590 units: up to 256 per system, in up to 8 ranges.
- SMS libraries with DFSMSrmm and OAM, or stand-alone units, with the server
  as the catalog.
- Specific and scratch mounts, as in a real library.  Standard labels (SL),
  and reading with BLP.
- Recovery without an IPL of a stuck job and of a started task that ends
  badly.
- Optional compression on z/OS.

**Tape server and web**

- The server on Windows, Linux or a container, with an installer.
- Several z/OS systems against one server, and high availability with two
  nodes.
- Each synchronization of z/OS is a durable commit.  A volume with a cut
  write is retained, and the operator decides.
- The administration web, in English and Spanish, with users, roles and a
  change log; and the audit trail of each file.

**Documentation**

- Installation, administration guide, web guide, z/OS interfaces and known
  limits, in English and Spanish; and the message catalog.

**Known limits**

- By default, only on IBM Z Development and Test Environment or an
  equivalent environment that z/OS identifies as machine type 1090.  On a
  real machine it is not tested or supported.
- The connection between z/OS and the server is not encrypted or
  authenticated: it needs a protected network.
- There is no 3592, and no NL, AL or NSL labels.
- Found later: the defects that 0.1.1 and 0.1.2 correct.  The most important
  one: after the started task ends badly, do not reload the OCE exits before
  the next ACTIVATE.

## Espanol

Cada version de Emuframe Tape Server (ETAPE) tiene aqui su entrada, la mas
nueva primero.  No todas las versiones se publican: una version publicada
contiene sus cambios y los de todas las entradas que tiene debajo.  La
fecha es la de la publicacion o, en una version que no se publico, el dia en
que se acabo.

Los pasos para actualizar desde la version publicada anterior estan en
`RELEASE_NOTES.md`.  Si se saltan versiones, leer la ultima linea de "Parte
de z/OS" de cada entrada intermedia: dice que salidas hay que recargar.

### 0.1.6 (30 de diciembre de 2026, publicada)

Defectos encontrados en una revision de todo el producto y en sus pruebas, y
corregidos.  Solo el del FORCE justo despues de un CANCEL se vio con un trabajo, en una
prueba.  El trabajo normal no cambia.

**Parte de z/OS**

- **El camino de la E/S corre en memoria fija.**  Parte del codigo en el que entra un
  STARTIO con las interrupciones cerradas estaba en memoria comun paginable: en un
  sistema con poca memoria real podia acabar en ABEND 0C4.  Toma unos 12 KB de ECSA
  fija, una vez por cada `IFG019VM` distinto, hasta el IPL.
- **Una unidad ya no se para tras 16,7 millones de esperas** en un mismo IPL.  Antes
  rechazaba desde ahi toda E/S hasta un IPL.
- **Un DEACTIVATE o una parada se rechaza si z/OS no deja una unidad fuera de linea**,
  por ejemplo con un `IEF238D` que nadie contesto (`ETAP749W`, nuevo).  Antes ETAPE se
  iba y dejaba la unidad en linea sin nada detras.  `F ETAPESRV,RECOVER,UNIT=dddd`
  tambien devuelve una unidad que se quedo fuera de linea (`ETAP752I`, nuevo).
- **Un FORCE justo despues de un CANCEL** ya no hace que se rechace el DEACTIVATE
  siguiente (`ETAP299W`).
- **Un CLOSE de salida que coincide con la muerte de la tarea iniciada** acaba con error
  (`ETAP070E`, U0326) si sus ultimos bloques no llegaron al servidor.  Antes podia acabar
  bien, o esperar hasta un CANCEL.
- **El borrado por seguridad borra.**  DATA SECURITY ERASE, la orden de `EDGINERS ERASE`
  de RMM, quita de la imagen de la cinta todo lo que hay tras la posicion; la etiqueta
  del volumen se queda.  Antes acababa bien y los datos seguian.  Un borrado que no
  viene de un ERASE GAP se rechaza, como en las unidades reales.
- **Una E/S que perdio a su dueno** no se olvida cuando otro espacio de direcciones usa la
  unidad, y si el primer final forzado falla se intenta otra vez cada minuto (`ETAP750W`,
  nuevo).
- **Un bloque escrito con mas de 16 CCW encadenadas de datos** ya no se rechaza.
- **Una ETAPECFG en un data set que no es `RECFM=FB LRECL=80`** se rechaza con su motivo
  (`ETAP751E`, nuevo).  Antes los mensajes nombraban parametros que si estaban.
- La tabla de unidades ya no toma 36 KB de CSA por debajo de los 16 MB.
- Un puerto del servidor mayor que 32767 sale como es.
- `ETAP633I` dice "FROM THE SERVER": una cinta que espera no siempre viene de la nube.
- **El primer ACTIVATE toma unos 3,1 MB de ECSA fija** para su nucleo de canal nuevo, una
  vez, y 8 KB para su bloque de paso nuevo; los anteriores quedan hasta el IPL.  Sin
  ella, el ACTIVATE se rechaza (`ETAP333E`).
- **Cambia la salida OCE `IFG019VM`: recargar sus tres salidas.**  `ETAPUX20`, `ETAPSCRD`,
  `SCRDELTA` y `SCRFULL` no cambian.

**Servidor de cintas y web**

- **Tras un corte de red sin aviso, todas las unidades vuelven enseguida**, tambien con
  tantas sesiones como admite el servidor.  Antes, con todas abiertas, no volvia ninguna
  hasta que el keepalive de TCP acababa con la primera de las viejas.
- **Un NAS que no contesta ya no se toma por una carpeta vacia.**  El servidor no escribe
  hasta saber que la carpeta sigue siendo suya, las cintas que estan en la nube no se dan
  por perdidas y un arranque sin el NAS se reintenta en lugar de pedir que se cree la
  carpeta.
- **Una cinta que no se pudo leer un momento mientras arrancaba el servidor** se lee otra
  vez sola.  Antes quedaba retenida hasta el arranque siguiente, y RMM recibia un error
  de escritura que no existia.
- **RMM recibe un error de escritura solo cuando se corto una escritura**, no por una
  cinta que solo se leia.
- **Una cinta que hay que leer entera antes de montarla** ya no acaba en S413 con
  `SERVERIP2`: el montaje espera y la consola lo dice (`ETAP633I`).
- **Una libreria con `@`, `#` o `$` en el nombre** se puede administrar desde la web y las
  herramientas.
- **Cuando la carpeta de la primera libreria no contesta**, `/health`, `/ready` y lo que no
  necesita a los usuarios siguen; lo demas contesta 503 en segundos.  Antes se paraba la
  API entera para todas las librerias.
- **El diario de administracion** ya no repite un numero cuando una herramienta escribe
  junto al servidor en marcha, y la web ensena todas las lineas.
- **En Windows, la carpeta de datos ya no queda abierta a todos los usuarios de la
  maquina**: el script del servicio la deja para el sistema, los administradores, quien
  instala y la cuenta del servicio, o dice como hacerlo si tiene otros ficheros.  El
  servidor avisa si otros pueden leer su token de la API.
- **En Windows, los programas del servidor ya no los puede cambiar cualquier usuario de la
  maquina.**  En la raiz de un disco la carpeta de la instalacion lo permitia, y el servicio
  los ejecuta con su cuenta: `install-etape-service.ps1 -Install` les deja solo el derecho a
  leerlos, o dice como hacerlo si la carpeta tiene otros ficheros.
- **En Windows, el servicio arranca con la cuenta que crea el script.**  Con la cuenta por
  defecto, `etape`, la tarea se registraba y Windows no la ejecutaba nunca, porque la cuenta
  no tenia el derecho de iniciar sesion como proceso por lotes; el script decia que habia
  arrancado.  Ahora `-Install` le da ese derecho, y `-Install` y `-Start` lo dicen si Windows
  no ejecuta la tarea.
- **El servicio se instala con `LOCAL SERVICE` en un Windows de cualquier idioma**, y si
  Windows rechaza la tarea el script lo dice y para.  Antes decia que estaba registrada.

**Documentacion**

- Guia de administracion: el borrado por seguridad y las copias a las que no llega (6.3),
  una unidad que no sale de linea (2.2 y 9.4) y la carpeta de la primera libreria (4.3.3).
- Instalacion: no tener una libreria debajo de una carpeta que se llame `etape-state` o
  `quarantine`.

**Limites conocidos**

- Con `SERVERIP2`, un montaje que el servidor no acaba en unos 45 segundos por otra causa
  falla, y el trabajo se repite: por ejemplo, el primer montaje de una imagen de muchos
  GB copiada a la carpeta.
- Un borrado por seguridad no escribe encima de los bloques del disco que quedan libres,
  ni llega a la cuarentena, a las copias de la nube ni a las copias de seguridad.
- Un trabajo cancelado dentro del OPEN de una cinta deja 1,2 KB de memoria comun hasta que
  acaba su iniciador (guia de administracion, 9.5).

### 0.1.5 (29 de diciembre de 2026, no publicada)

Las cintas en un NAS y en la nube con el servidor de cintas en Linux y en un
contenedor: probado, y arreglado lo que encontraron las pruebas.  Con las cintas en
un disco local el trabajo normal no cambia.

**Parte de z/OS**

- El mismo codigo que la 0.1.4, con el numero nuevo: el driver y el servidor van
  siempre juntos.
- Las salidas OCE no cambian: no se recargan.  El nucleo de canal es el que la
  0.1.4 dejo en el sistema.

**Servidor de cintas y web**

- **El servidor de cintas en Linux y en un contenedor, con las cintas en un NAS (SMB o
  NFS 4.2) y copias en la nube, ya esta probado**, y tambien las copias en el almacen
  de un proveedor de nube.
- **Una lectura que corta la red** se repite hasta 30 segundos, y una que falla nunca
  se toma por una cinta danada.  Antes, en Linux con una carpeta SMB, un corte
  durante una lectura podia parecer el final del fichero, y una cinta buena podia
  quedar retenida como danada.
- **El candado de una carpeta de red** que se pierde con la conexion se nota y se toma
  otra vez, y dos servidores en dos maquinas ya no escriben las mismas cintas: el que
  perdio la carpeta para.  Un arranque rechazado dice quien la tiene.
- **El servidor no escribe nada tarde en una carpeta que ya tomo otro**: tras un silencio
  del NAS pregunta de quien es la carpeta antes de escribir.  En NFS 4 el sistema
  descarta ademas lo que esperaba a mandarse; en SMB eso puede llegar todavia
  (`ETAPE_ADMIN_GUIDE.md`, 4.3.2).
- **Un corte de segundos en NFS 4** puede quitar el candado del fichero que se esta
  escribiendo.  El servidor lo escribe otra vez y el trabajo sigue.
- **`"ha"` con la carpeta en NFS 4** ya esta probado; hasta la 0.1.3 no arrancaba ningun
  servidor.
- **La base de usuarios** funciona en una carpeta SMB montada en Linux.
- **Una parada con una carpeta que no contesta** suelta las librerias de las demas
  carpetas, para que otro servidor las pueda servir.
- **Un montaje scratch de una libreria en disco local** ya no espera a un NAS que no
  contesta.
- **Una cinta que solo esta en la nube** vuelve a un disco grande casi lleno: bastan
  20 GiB libres.
- **Un bucket copiado a otro almacen**, con otras versiones de sus objetos, se puede
  usar: `rebuild` las acepta tras comparar cada imagen.
- **Una autoridad nueva del almacen (`ca_file`)** no pide reiniciar.
- **`rebuild` y `prune` ejecutados como root** dejan sus ficheros al dueno de la
  carpeta.
- **`tools/etape_cloud.py` y `tools/etape_standalone.py`** admiten `--cafile` e
  `--insecure-loopback`, y ya no usan el proxy del entorno.
- **Un arranque que falla por algo que puede pasar solo** (el servidor de ficheros no
  contesta) acaba con codigo 1 y el servicio se reintenta; 2 queda para lo que alguien
  tiene que arreglar.
- Un montaje que no deja al servidor cerrar los permisos de sus secretos es un aviso
  que dice como montarlo.
- **Una herramienta ejecutada como root en un NAS donde root no tiene permisos** dice
  que hay que ejecutarla con la cuenta del servidor.
- **Un cambio anotado en el diario de administracion tras un corte** ya no se pierde
  con la linea que el corte dejo a medias.

**Documentacion**

- En Linux el servicio arranca despues de que se monten sus discos
  (`RequiresMountsFor=`), y la guia da las lineas para que espere a un NAS.  Una
  instalacion de antes no cambia sola: anadirlas a su unidad.
- Los `docker run` de la guia llevan `--restart unless-stopped` y `--stop-timeout
  120`.  Un contenedor de antes hay que hacerlo otra vez con ellos.
- Guia de administracion: lo que pide NFS 4 (4.3.2) y la regla para un bucket que
  guarda versiones (4.3.3).

**Limites conocidos**

- El NAS se ha probado con un servidor de ficheros de otra maquina, por SMB y NFS
  4.2; NFS 3 y los equipos de otros fabricantes, aun no.  El nivel de nube, con un
  proveedor y cintas de 200 MB.
- Tras un CANCEL y un FORCE seguidos de un trabajo que espera su cinta, el
  DEACTIVATE se puede rechazar (`ETAP299W`) hasta `F ETAPESRV,RECOVER,READERS`.

### 0.1.4 (28 de diciembre de 2026, publicada)

Se puede elegir donde se guardan las cintas: el disco del servidor, una carpeta
de red (NAS) o, detras de cualquiera de los dos, una nube compatible con S3.
Con las cintas en un disco local y sin nada nuevo en la configuracion, el
trabajo normal no cambia.

**Parte de z/OS**

- **Un montaje puede esperar a una cinta que esta en la nube.**  El trabajo
  espera lo que el servidor tarde en traerla, la consola lo dice (`ETAP633I`, y
  `ETAP634I` cada cinco minutos), y mientras tanto el trabajo se puede cancelar
  y la unidad queda libre.
- **`DS QT` a una unidad en uso** ya no deja a su trabajo esperando para siempre.
  El mandato contesta el codigo 07 en esa unidad mientras su trabajo espera
  datos o su cinta, `ETAP635I` lo dice, y el trabajo sigue.  Con las versiones
  anteriores a esta, no usar `DS QT` en una unidad de ETAPE que tenga un
  trabajo; si ya paso, cancelar el trabajo o usar `FAIL,UNIT=dddd`: no hace
  falta un IPL.
- **El driver y el servidor van juntos**, como siempre: actualizar los dos.
- **El primer ACTIVATE toma unos 3,1 MB de ECSA fija** para su nucleo de canal
  nuevo, una vez; el anterior queda hasta el IPL.  Sin ella, el ACTIVATE se
  rechaza (`ETAP333E`).
- Las salidas de OCE no cambian: no se recargan.

**Servidor de cintas y web**

- **La carpeta de una libreria en un NAS** (SMB o NFS).  El servidor averigua
  que es una carpeta de red y fuerza al servidor de ficheros lo que escribe cada
  trabajo; en SMB, ademas, lo vuelve a leer y lo compara.  En Linux no arranca
  con opciones de montaje que pueden perder datos.
  `python tools/etape_storage.py CARPETA` la prueba antes de que guarde cintas.
- **Un nivel de nube (S3).**  Cada cinta cerrada se copia al bucket y se
  comprueba.  Si se quiere, las cintas que no se usan salen del disco y vuelven
  cuando un trabajo las pide.  Desde el bucket se puede rehacer una libreria que
  perdio su disco.  Se configura en el fichero del servidor; la web tiene una
  pagina nueva, "Nube", y `python tools/etape_cloud.py` es su herramienta.
- **Una carpeta que deja de contestar** ya no para las unidades de las demas
  librerias: solo esperan las suyas.  Un trabajo que leia espera y sigue solo
  cuando la carpeta vuelve; una cinta que solo se leia queda libre sin ninguna
  orden del operador.  Si la carpeta no vuelve en un minuto mas o menos, un
  trabajo que escribia acaba con error de E/S y su volumen queda retenido, y uno
  que pide una cinta acaba con S413.
- **Python sin el cerrojo global (3.14t)** sirve para el servidor: es una opcion
  para muchas cintas a la vez.  Guia de instalacion, 2.2.

**Documentacion**

- Guia de administracion: la carpeta en otra maquina (4.3.2) y el nivel de nube
  (4.3.3).

**Limites conocidos**

- El NAS se ha probado con SMB en un servidor de otra maquina; NFS y los
  equipos de otros fabricantes, aun no.  El nivel de nube se ha probado con un
  almacen S3 de pruebas, aun no con un proveedor.  Los dos se han probado con
  z/OS y el servidor de cintas en Windows; con el servidor en Linux o en el
  contenedor, aun no.
- Ampliar una cinta de muchos GB (`DISP=MOD`) en una carpeta lenta puede tardar
  mas de lo que z/OS espera: guia de administracion, 4.3.2.

### 0.1.3 (27 de diciembre de 2026, publicada)

Lo que un volumen retenido todavia puede devolver, su sustitucion en una
libreria de RMM, los trabajos de scratch en UTC, y un ACTIVATE o un
DEACTIVATE que ya no se quedan atascados.  El trabajo normal no cambia.

**Parte de z/OS**

- **`SCRDELTA` y `SCRFULL` mandan en UTC la hora de cada devolucion.**  Antes
  mandaban la hora local de z/OS.  Ahora piden a RMM el extracto en UTC y
  comprueban que lo esta; si no, el paso SELECT acaba con RC 12 y no se manda
  nada.
- **Primera instalacion con librerias de DFSMSrmm.**  `SCRDALOC` crea tambien
  el data set de los mensajes de RMM que necesitan `SCRDELTA`, `SCRFULL` y
  `EXPROC`, y se puede repetir.  La guia de instalacion pone `SCRDALOC` y
  `SCRFULL` despues del primer ACTIVATE: antes, `SCRFULL` no manda nada.
- **Al actualizar:** cambiar los dos trabajos por los de esta version, despues
  del servidor, y volver a poner los nombres y la condicion de la instalacion
  (`INSTALL.md`, 7.2).
- **Una tarea iniciada cancelada mientras activa o desactiva.**  Antes, un
  CANCEL de ETAPESRV en ciertos momentos de un DEACTIVATE, del ACTIVATE que
  recupera una tarea iniciada que acabo mal, o de un ACTIVATE con otro
  `UNITS=`, podia dejar a ETAPE rechazando todo ACTIVATE posterior
  (`ETAP428E`, `ETAP297E` o `ETAP496E`), en el peor caso hasta un IPL.  Ahora
  lo recuperan el START y el ACTIVATE siguientes.  En un sistema que una
  version anterior ya dejo rechazando con `ETAP428E`: primero `C ETAPESRV`, `S
  ETAPESRV` y `ACTIVATE`; solo si sigue respondiendo `ETAP428E` hace falta un
  IPL.
- **Un ACTIVATE que no se podia deshacer.**  Antes, si se rechazaba el ACTIVATE
  de una tarea iniciada nueva y una operacion de cinta de otro trabajo habia
  dejado su cuenta en las tablas de ETAPE (`ETAP582E` y despues `ETAP250E`),
  `DEACTIVATE` respondia que no habia nada activo y todo `ACTIVATE` posterior
  se rechazaba (`ETAP428E`); solo servia cancelar la tarea iniciada.  Ahora
  `DEACTIVATE` o `P ETAPESRV` acaban de deshacerlo (`ETAP251I`), despues de
  `RECOVER,READERS` si salio `ETAP299W`.
- **Un DEACTIVATE rechazado por azar.**  Antes, bastaba un OPEN, un CLOSE o un
  fin de volumen de cinta de cualquier trabajo, justo en ese momento, para
  rechazar un DEACTIVATE (`ETAP299W`).  Ahora ETAPE lo espera, un segundo como
  mucho; solo rechaza la orden uno que se queda.
- **Un DEACTIVATE rechazado despues de un `FAIL`.**  Antes, tras `FAIL,UNIT=`
  en una unidad cuyo rebobinado y descarga esperaba al servidor, `DEACTIVATE`
  se rechazaba (`ETAP239W`) sin nada en marcha, hasta que la unidad se volvia a
  usar.  Ahora se acepta.
- **Una unidad que perdio el servidor siempre vuelve a servir.**  Antes, si la
  sesion con el servidor se perdia en ciertos momentos (mientras se descargaba
  un volumen; en una lectura, si el volumen no se podia volver a montar; si el
  servidor contestaba a una lectura con un error suyo; con el trabajo
  siguiente esperando ya la unidad), la unidad quedaba fuera de servicio
  (`ETAP347W`; los trabajos siguientes acababan con S413-08), el `DEACTIVATE`
  se rechazaba (`ETAP255W`) y solo la liberaban `C ETAPESRV` y otro arranque.
  Ahora la unidad retira sola la sesion perdida (`ETAP339I`) y sirve al
  trabajo siguiente; si no puede en el momento, lo vuelve a intentar cada pocos
  segundos.  El `DEACTIVATE` tampoco se rechaza ya tras un montaje que fallo al
  perderse la sesion.
- **Un trabajo que cambia de volumen con el servidor perdido.**  Antes, si la
  unidad no podia retirar su sesion, el trabajo esperaba hasta un CANCEL y
  `FAIL,UNIT=` se rechazaba.  Ahora acaba con su error de E/S.
- **Ordenes que dicen lo que hacen.**  `RECOVER,UNIT=` en una unidad que no
  puede recuperar contesta al momento (`ETAP272E R=6`); antes se aceptaba y no
  acababa nunca.  `FAIL,UNIT=ALL` dice si una unidad lo rechazo (`ETAP453W`).
  `ETAP255W` dice que una unidad tiene trabajo todavia.
- **El error de una peticion que acaba ETAPE** (`FAIL,UNIT=`, la perdida de la
  sesion con el servidor, el fin de los datos grabados) tiene ahora el formato
  del tipo de la unidad en una 3490E y una 3590.  Antes, una 3490E decia que el
  volumen estaba cercado (fenced) y una 3590 podia mostrar `IOS000I` con
  `DEVICE REPORTED UNKNOWN MESSAGE CODE`.  Una 3480 no cambia.
- **Un ACTIVATE cancelado justo al empezar**, despues de otro que habia
  fallado, ya no deja las unidades aisladas hasta un `RECOVER`.
- **Las unidades aisladas y las salidas OCE.**  Antes, con una unidad aislada,
  el ACTIVATE tras recargar las salidas podia rechazarse (`ETAP104E`, y
  `ETAP105I` con `S=10`).  Ahora se acepta, y la unidad se recupera despues.
- **Un DEACTIVATE rechazado en su ultimo paso (`ETAP249E`).**  Antes, si z/OS
  no quitaba el vigilante de fin de tarea de ETAPE, repetir la orden se
  rechazaba siempre y habia que cancelar la tarea iniciada.  Ahora se puede
  repetir el DEACTIVATE, o el `P ETAPESRV`, y lo acaba.
- **Dos tareas iniciadas.**  Si otra ETAPESRV se ha hecho cargo de ETAPE
  mientras tanto, el DEACTIVATE o el `P` de la primera no la toca, y lo dice
  (`ETAP748W`, nuevo).
- **Un trabajo que pide una unidad justo despues de cancelar otro en su
  montaje.**  Antes, si ETAPE no podia servir montajes en ese momento (por
  ejemplo, durante un ACTIVATE con el servidor parado), el montaje del trabajo
  nuevo se perdia y el trabajo acababa con S413-08 (`ETAP488I`).  Ahora el
  montaje se guarda y se sirve en cuanto se puede.
- **Un ACTIVATE que falla mientras un trabajo tiene todavia una unidad** de una
  tarea iniciada que acabo mal.  Antes, la E/S de ese trabajo podia ir al
  dispositivo (`IOS003A`) y su CANCEL no acababa.  Ahora ETAPE sigue acabando
  esa E/S con un error, como antes del ACTIVATE, y dice que su gancho se queda
  (`ETAP622W R=1`): el ACTIVATE siguiente lo sustituye.
- **Toda peticion de cinta tiene quien la acabe.**  En momentos muy raros,
  despues de cancelar un trabajo o de que z/OS abandonara un montaje, la
  peticion siguiente de esa unidad podia quedar aceptada sin que nadie la
  acabase, y su trabajo esperaba hasta un CANCEL.  Ahora se sirve o acaba con
  un error de E/S.  No se ha visto en ningun sistema.
- **Tras un montaje que z/OS abandona, la unidad sirve ya al trabajo
  siguiente.**  Si el servidor no contesta a un montaje, z/OS deja de esperar
  por su propio reloj (IEF696I).  Hasta ahora la unidad rechazaba entonces
  todos los trabajos (S413-08) unos 4 minutos, aunque el servidor hubiera
  vuelto.  Ahora queda libre en el mismo segundo (ETAP350W).
- **El final de la tarea iniciada siempre queda anotado.**  En momentos muy
  raros no quedaba, y ETAPE podia rechazar todo ACTIVATE posterior
  (`ETAP428E`) hasta un IPL.  Lo mismo con una operacion de cinta que
  `RECOVER,UNIT=` podia dejar fuera de su cuenta (`ETAP582E`).  Ninguno de los
  dos se ha visto en un sistema.
- **El primer ACTIVATE toma unos 3,1 MB de ECSA fija** para su nucleo de canal
  nuevo, una vez, desde cualquier version anterior; el de antes queda hasta el
  IPL.
- **Hay que recargar las tres salidas OCE** (`INSTALL.md`, 7.2), tambien al
  volver a una version anterior.

**Servidor de cintas y web**

- **Una cinta recien escrita, con el disco lleno.**  Antes, si el servidor no
  podia anotar que un volumen scratch estaba en uso (el disco lleno en ese
  momento) y despues se reiniciaba, el volumen volvia a ser scratch.  Una
  libreria stand-alone podia darlo, con sus ficheros, al trabajo siguiente.
  Ahora el servidor lo vuelve a anotar hasta que puede, y una libreria
  stand-alone nunca da como scratch un volumen que no esta en blanco: sale de
  scratch, con un aviso en el log del servidor.
- **Volver al ultimo fichero confirmado, tambien con la escritura cortada en
  el fichero 1.**  Antes, un volumen `DIRTY` asi solo se podia sustituir,
  tambien si el trabajo ampliaba el fichero 1 (`DISP=MOD`), y se perdia todo
  lo que tenia.  Ahora el servidor nombra los ficheros que volverian y los
  devuelve si el operador los acepta; dice cuando son los del fichero que se
  estaba ampliando.
- **La sustitucion de un volumen `RECOVERY` o `REJECTED` en una libreria de
  RMM** (nueva).  Antes, si el servidor no dejaba al operador liberarlo ni
  devolverlo atras, seguia retenido.  Ahora el operador pide su sustitucion,
  desde la web (Retenidos, **Sustituir con RMM**) o con `python
  tools/etape_standalone.py replace LIB VOLSER --operator NOMBRE`; se hace
  cuando RMM libera el volumen, y hasta entonces se puede cancelar.
- **Por donde va una sustitucion.**  Antes solo lo decia el log del servidor.
  Ahora la web y `GET /api/v1/retained` dicen quien la pidio, en que paso
  esta, a que espera y el ultimo error de RMM.
- **Lo que queda por hacer en RMM.**  Antes, la vuelta atras decia como quitar
  la marca de sustituir, pero no el error de escritura que el servidor habia
  anotado en RMM, por el que RMM podia marcarlo otra vez para sustituir.
  Ahora la liberacion, la vuelta atras y la cancelacion de una orden dan todos
  los mandatos en su orden y que mirar antes, tambien cuando RMM ya esta
  liberando el volumen; la web los ensena listos para copiar.
- **Los ficheros que vuelven quedan a salvo en RMM.**  Antes, si RMM tenia el
  volumen como scratch y el operador recuperaba ficheros suyos, el servidor
  lo devolvia solo a RMM como scratch, y el siguiente trabajo podia escribir
  encima.  Ahora deja puesto su `HOLD`, y lo dice; si aun no lo habia puesto, lo
  pone en unos minutos o, con `rmm_agent` apagado, da el mandato al operador.  Y
  si ese volumen se corta otra vez, el servidor ya no lo sustituye por su cuenta.
- **Un volumen en blanco que el servidor devuelve a RMM.**  Antes, si el proceso
  de expiracion de RMM pasaba mientras el servidor lo retenia, se quedaba para
  siempre a la espera de que lo sustituyeran.  Ahora el servidor confirma su
  sustitucion o, si se libero sin sustituir, da el mandato al operador.
- **Una vuelta atras que la caida del servidor deja a medias.**  Antes, en una
  libreria de RMM, el servidor podia sustituir el volumen al arrancar.  Ahora
  espera, durante un dia, a que el operador la pida otra vez.
- **El error de escritura que el servidor anota en RMM** ya no se manda para un
  volumen que el operador ha devuelto a servicio mientras tanto.
- **Un volumen sustituido que ya se usa otra vez.**  Antes, si un trabajo
  escribia en el antes de que el servidor lo devolviera a RMM como scratch,
  lo devolvia igual, y esos datos se podian perder.  Ahora lo mira antes.
- **Un diario de estado con una linea danada.**  Antes, una linea cortada por
  una caida podia impedir que el servidor arrancara.  Ahora se salta, y el log
  lo dice una vez.
- **La zona horaria del servidor deja de importar.**  Antes, con librerias de
  RMM, un servidor en otra zona horaria que z/OS podia volver a poner en
  scratch un volumen que se habia vuelto a grabar.  Ahora lo que cuenta es que
  los dos tengan la misma hora UTC, con dos minutos de margen.  Con los
  trabajos de una version anterior tampoco pasa a scratch un volumen vuelto a
  grabar, pero se quedan PRIVATE mas volumenes devueltos.
- **Un volumen grabado menos de 10 minutos antes de su aviso** tampoco lo
  marcan scratch `SCRDELTA` ni `SCRFULL`; lo hace la vez siguiente.  Lanzar
  `SCRDELTA` a diario o, si solo se lanza despues de cada EXPROC, al menos 10
  minutos despues de que el EXPROC acabe (`ETAPE_ADMIN_GUIDE.md`, 6.2).
- **Un aviso anterior a la respuesta de RMM de que el volumen tiene datos** ya
  no lo vuelve a poner en scratch.  Y si RMM devuelve el volumen despues de
  esa respuesta, el servidor le vuelve a preguntar.
- **Un `HOLD` de la instalacion protege tambien un volumen `DIRTY`.**  Antes, en
  una libreria de RMM, el servidor quitaba solo ese `HOLD` al marcar el volumen
  para sustituirlo, y RMM podia entonces caducar lo que el `HOLD` guardaba.
  Ahora el volumen espera, y la web y la herramienta lo dicen, con el mandato
  que hay que dar (`RMM CHANGEVOLUME VOLSER NOHOLD`).  Cuando la instalacion
  quita el `HOLD`, la sustitucion sigue sola.
- **Tras recuperar un volumen, mirar su accion al liberar.**  Un proceso de
  expiracion que paso mientras estaba retenido pudo ponerle `REPLACE`, y
  entonces RMM no deja que ningun trabajo escriba en el.  La respuesta lo dice
  ahora, con el mandato que lo arregla.
- **Una sustitucion confirmada justo antes de caer el servidor** ya no deja el
  volumen esperando en RMM a que se inicialice.
- **Usuarios.**  La contrasena propia no se cambia si el diario de
  administracion no se puede escribir, como cualquier otro cambio; y ya no se
  puede quitar a la vez a dos administradores de seguridad y quedarse sin
  ninguno.
- **Una sustitucion que falla en una libreria stand-alone.**  Antes, la
  respuesta decia que el volumen no se habia sustituido, pero el servidor lo
  sustituia un minuto despues y no lo dejaba como scratch.  Ahora la respuesta
  dice que el servidor lo reintenta cada minuto, y el volumen acaba en scratch.
- **Web.**  Retenidos: un volumen stand-alone `RECOVERY` o `REJECTED` siempre
  se puede sustituir alli.  Las unidades dicen "Sin sesion" o "Lista" en vez de "Libre" y "Con sesion".
  Auditoria dice cuantas lineas ha leido y con que mandato se leen las
  anteriores.  Si un cambio se queda sin respuesta, el mensaje dice donde mirar
  antes de repetirlo.
- **La caducidad de un volumen retenido.**  Antes, el servidor usaba su propio
  dia, y podia pedir a RMM que lo liberara unas horas antes.  Ahora espera a
  que ese dia haya acabado en todas las zonas horarias.

**Documentacion**

- Los volumenes retenidos, al dia: que hacer primero para no perder datos, que
  ficheros vuelven y cuando no hay que borrarlos, y la sustitucion en una
  libreria de RMM, con que hacer si no avanza (`ETAPE_ADMIN_GUIDE.md`, 6.5).
- La salida, sin IPL, de `ETAP250E`, `ETAP272E` con R=6, `ETAP239W`,
  `ETAP300W`, `ETAP347W` y `ETAP511W` (`ETAPE_ADMIN_GUIDE.md`, 9.4 y 9.7).

**Limites conocidos** (los de la 0.1.2, con estos cambios)

- Ya no son limites: el volumen `DIRTY` cortado en el fichero 1 que no volvia
  atras, el `RECOVERY` o `REJECTED` que seguia retenido en una libreria de RMM,
  la zona horaria del servidor, y los dos casos en los que el ACTIVATE siguiente
  se podia rechazar hasta un IPL.
- Si un trabajo reescribe una cinta desde el principio, sus ficheros de antes
  casi nunca vuelven: el OPEN ya confirma las etiquetas nuevas, como en una
  cinta real.
- En una libreria de RMM, una sustitucion espera a que RMM libere el volumen.
  Con un `HOLD` de la instalacion en el volumen, el servidor rechaza la orden, y
  un volumen `DIRTY`, que no necesita orden, espera hasta que se quite ese
  `HOLD`.
- Si el servidor cae justo despues de poner su propio `HOLD` en RMM y antes de
  anotarlo, lo toma por uno de la instalacion: el volumen espera hasta que
  alguien lo quite.
- Un volumen `DIRTY` que una version anterior ya habia marcado perdio entonces
  su `HOLD`.  Para conservar lo que tiene, volver al ultimo fichero confirmado y
  dar los mandatos de la respuesta.
- Antes de volver a una version anterior, recuperar tambien los volumenes
  `DIRTY` que esperan por un `HOLD`, o dejar `rmm_agent` apagado: la version
  anterior se lo quita.
- Antes de volver a una version anterior, cancelar las ordenes abiertas, dar
  los mandatos de RMM de la respuesta y esperar a que el paso de cada volumen
  cuya orden se cancelo sea `hold` (`observed`, si tiene un `HOLD` de la
  instalacion) antes de parar el servidor: la version anterior no lee las
  ordenes (`ETAPE_ADMIN_GUIDE.md`, 6.5).
- Un z/OS con el reloj TOD en hora local pide un cambio en `SCRDELTA` y
  `SCRFULL` (`ETAPE_ADMIN_GUIDE.md`, 6.3).
- Al volver a una version anterior, el servidor tiene que tener otra vez la
  zona horaria de z/OS (`INSTALL.md`, 7.3).

### 0.1.2 (24 de diciembre de 2026, no publicada)

Arreglos y mejoras pequenas.  El trabajo normal no cambia: las mismas
unidades, configuracion, cintas y protocolo.

**Parte de z/OS**

- **El ACTIVATE tras un mal final de la tarea iniciada, con las salidas OCE
  ya recargadas.**  Antes, todo ACTIVATE se rechazaba (`ETAP104E`, y
  `ETAP105I` con `S=10`) hasta un IPL.  Ahora toma la copia nueva
  (`ETAP107I`).
- **Un ACTIVATE rechazado antes de reclamar una tarea iniciada que acabo
  mal** (por un error en ETAPECFG, por ejemplo).  Antes sacaba a ETAPE del camino de la E/S hasta el siguiente
  ACTIVATE bueno, y `P ETAPESRV` se rechazaba.  Ahora no cambia nada: la E/S
  a una unidad que un trabajo tiene sigue acabando con su error, y `P` acaba
  esa tarea iniciada.
- **Un trabajo que espera la cinta cuando la tarea iniciada acaba mal.**
  Antes, en dos casos raros, podia esperar hasta un CANCEL.  Ahora recibe su
  error de E/S.
- **Una E/S que ya se esta acabando.**  Antes, `FAIL,UNIT=dddd`, un
  DEACTIVATE o la comprobacion automatica podian acabarla por segunda vez.
  Ahora no la tocan: `FAIL` responde `ETAP320W` (repetir la orden) y, si ese
  final no llega nunca al trabajo, `ETAP746W` (nuevo) dice la unidad.
- **`RECOVER,UNIT=dddd` con ETAPE inactivo.**  Antes bastaba con la unidad
  fuera de linea, aunque un trabajo la tuviera todavia.  Ahora tiene que
  estar tambien libre; si no lo esta, `ETAP447E`.
- **Al actualizar**: `IFG019VM` cambia y se recargan sus tres salidas;
  `ETAPUX20` y `ETAPSCRD` no cambian.

**Servidor de cintas y web**

- **Volver al ultimo fichero confirmado** (nuevo).  Antes, un volumen `DIRTY`
  (una escritura cortada) solo se podia sustituir, y se perdia todo lo que
  tenia.
  Ahora el operador puede devolverlo a su ultimo fichero confirmado, desde la
  web (Retenidos) o con `python tools/etape_standalone.py rollback`.  Nunca
  ocurre solo.
- **Una liberacion que devuelve ficheros sobre los que escribia el trabajo
  cortado.**  Antes volvian sin decirlo, tambien los de un uso anterior ya
  caducado.  Ahora la liberacion los nombra y solo los devuelve si el
  operador lo acepta.
- **El diario de un volumen con la ultima linea danada.**  Antes el volumen
  se liberaba sin aviso.  Ahora, si esa linea pudo ser la de una escritura
  cortada, se avisa primero al operador.
- **Las horas.**  Antes, los ficheros de estado, los diarios y las carpetas
  de la cuarentena llevaban la hora local del servidor.  Ahora llevan UTC,
  acabada en `Z` (las excepciones, en `ETAPE_ADMIN_GUIDE.md`, 4.3); las
  antiguas se siguen leyendo.
- **La web se sirve entera.**  Antes se podia servir una actualizacion a
  medias.  Ahora el servidor comprueba los ficheros contra su lista y no sirve
  una web incompleta: mientras funciona, sigue con la anterior; al arrancar,
  `/ui/` dice que la web no esta completa.
- **Una conexion TLS rechazada por la API.**  Antes dejaba en el log una
  traza del programa.  Ahora deja una linea con su motivo; si se repite, una
  linea por minuto con la cuenta.

**Documentacion**

- La zona horaria del servidor, nueva: como comprobarla y como ponerla,
  tambien en un contenedor (`INSTALL.md`, 2.2 y 5.2;
  `ETAPE_ADMIN_GUIDE.md`, 6.3).
- Cuando se recargan las salidas OCE y cuando no, y que hacer con `S=10`
  (`INSTALL.md`, 7).
- Los volumenes retenidos: que se puede hacer con cada uno y que revisar
  despues en RMM y en el catalogo (`ETAPE_ADMIN_GUIDE.md`, 6.5).

**Limites conocidos** (los demas, en `ETAPE_BETA_LIMITS.md`)

- Con librerias de RMM, el servidor tiene que tener la zona horaria de z/OS,
  tambien con el horario de verano.  Si no, un volumen que se ha vuelto a
  grabar puede pasar a scratch.  Tambien en la 0.1.0 y la 0.1.1.
- Un volumen `DIRTY` con la escritura cortada en el fichero 1, tambien al
  ampliarlo con `DISP=MOD`, no vuelve atras: el servidor no distingue un
  uso anterior del volumen del fichero que se ampliaba.  Se sustituye, y su
  imagen vieja queda en la cuarentena.
- En una libreria de RMM solo se sustituye un volumen `DIRTY`, y lo hace el
  flujo de RMM cuando RMM lo libera.  Uno en `RECOVERY` o `REJECTED` que el
  servidor no deja al operador liberar ni devolver atras queda retenido.
- Dos casos hallados al leer el codigo, nunca vistos, en los que el ACTIVATE
  siguiente podria rechazarse hasta un IPL.  Uno: un CANCEL de ETAPESRV en un
  instante exacto, mientras su ACTIVATE reclama una tarea iniciada que acabo
  mal.  El otro: ese ACTIVATE falla despues de reclamarla, y luego se
  recargan las salidas OCE.  El segundo se evita no recargandolas: corregir
  la causa y repetir el ACTIVATE.

### 0.1.1 (23 de diciembre de 2026, publicada)

Arreglos hallados al revisar el codigo contra los manuales de IBM.

**Parte de z/OS**

- **La recuperacion tras un mal final de la tarea iniciada.**  Antes, si en
  ese momento z/OS no podia decir donde guarda ETAPE el registro de sus areas
  de memoria, un START posterior podia liberar memoria aun en uso.  Ahora el
  ACTIVATE se para antes de cambiar nada (`ETAP745W`, `ETAP297E` y
  `ETAP082E`) y el START siguiente hace la recuperacion.
- **Un trabajo que espera la cinta cuando la tarea iniciada acaba mal.**
  Antes, si en ese momento el trabajo no se estaba ejecutando (sacado de
  memoria, por ejemplo), podia esperar hasta un CANCEL.  Ahora recibe su
  error de E/S cuando vuelve a ejecutarse.
- **3480, ordenes de supervisor.**  Antes, SUSPEND MULTIPATH RECONNECTION y
  SENSE PATH GROUP ID se aceptaban tras un MODE SET que las inhibe.  Ahora
  acaban con un command reject, como en la unidad real.
- **SYNCHRONIZE.**  Antes no avisaba de una longitud incorrecta.  Ahora avisa
  cuando el programa de canal no la suprime, como en la unidad real.
- **Al actualizar**: no se recarga ninguna salida; `IFG019VM` y `ETAPUX20` no
  cambian.

**Servidor de cintas y web**

- Sin cambios, salvo la version que muestran.

**Documentacion**

- La 3480 y la proteccion de escritura: por que z/OS pregunta con `IEC135A U`
  y que hacer (`ETAPE_BETA_LIMITS.md`, 3).
- Una libreria con dos medios: un grupo de almacenamiento y un VLPOOL para
  cada uno, los dos en `SCRPOOL=` (`INSTALL.md`, 2.1).
- Recuperacion: una unidad asignada y encajonada (`ETAPE_ADMIN_GUIDE.md`,
  9.6) y un `ETAP297E` que se repite (9.7).  Los mensajes `IEC502E` que
  quedan (10.1).

**Limites conocidos**

- Tras un mal final de la tarea iniciada, no recargar las salidas OCE antes
  del ACTIVATE siguiente: todo ACTIVATE se rechazaria hasta un IPL.
  Corregido en la 0.1.2.
- Los demas defectos que corrige la 0.1.2 tambien estan en esta version.

### 0.1.0 (2 de diciembre de 2026, publicada)

La primera beta publica: una libreria de cintas virtual para z/OS 3.1 y 3.2.
No es para produccion.

**Parte de z/OS**

- Unidades 3480, 3490E y 3590: hasta 256 por sistema, en hasta 8 rangos.
- Librerias de SMS con DFSMSrmm y OAM, o unidades stand-alone, con el
  servidor como catalogo.
- Montajes especificos y scratch, como en una libreria real.  Etiquetas
  estandar (SL), y lectura con BLP.
- Recuperacion sin IPL de un trabajo pillado y de una tarea iniciada que
  acaba mal.
- Compresion opcional en z/OS.

**Servidor de cintas y web**

- El servidor en Windows, Linux o un contenedor, con un instalador.
- Varios sistemas z/OS contra un servidor, y alta disponibilidad con dos
  nodos.
- Cada sincronizacion de z/OS es un compromiso duradero.  Un volumen con una
  escritura cortada queda retenido, y el operador decide.
- La web de administracion, en espanol e ingles, con usuarios, roles y diario
  de cambios; y la auditoria de cada fichero.

**Documentacion**

- Instalacion, guia de administracion, guia de la web, interfaces de z/OS y
  limites conocidos, en espanol e ingles; y el catalogo de mensajes.

**Limites conocidos**

- Por defecto, solo en IBM Z Development and Test Environment o en un entorno
  equivalente que z/OS identifique como tipo de maquina 1090.  En una maquina
  real no esta probado ni tiene soporte.
- La conexion entre z/OS y el servidor no va cifrada ni autenticada: necesita
  una red protegida.
- No hay 3592 ni etiquetas NL, AL o NSL.
- Hallado despues: los defectos que corrigen la 0.1.1 y la 0.1.2.  El mas
  importante: tras un mal final de la tarea iniciada, no recargar las salidas
  OCE antes del ACTIVATE siguiente.
