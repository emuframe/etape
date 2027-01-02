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

### 0.1.10 (2 January 2027, published)

ETAPE can activate by itself after an IPL, the z/OS part and the web are smaller to download, and eleven rare failures of
the tape server are mended: tests that delay its parts on purpose found them, and none was seen in a job.

**z/OS part**

- **ETAPE can activate by itself when it starts: `AUTOACT=YES`.**  After an IPL nobody has to type
  `F ETAPESRV,ACTIVATE`: ETAPESRV gives it, once for each start (`ETAP764I`).  If the tape server does not answer,
  ETAPE stays active, the jobs wait for their mount, it tries every 30 seconds and connects by itself when the server
  comes back (`ETAP765W`).  A DEACTIVATE holds until the next start.  It is put in the procedure, or given for a single
  start (`S ETAPESRV,AUTOACT=YES`).  The default is `NO`, and then nothing changes (guide, 2.1, with when not to use it).
- **The procedure has a second option.**  To use `AUTOACT`, take the two changed lines of `ETAPESRV_PROC.jcl` (`PROC`
  and `EXEC`, now continued in the next one).  The procedure of the version before is still good, without it.  If you
  go back to an earlier version with the new procedure, it says `ETAP007W` and starts inactive: give the ACTIVATE by
  hand.
- `ETAP007W` has another text: it names the two options.
- **`STATUS` tells the truth after an ACTIVATE that did not connect.**  `ETAP057I` said `CONNECTED FD=002` with no
  connection with the tape server; now it says `NOT CONNECTED`.
- **The z/OS part is seven times smaller to download:** 0.6 MB instead of 4.1 MB, and `ETAPESRV` takes 3.5 MB less in
  the load library.  It carried empty tables inside; now it clears them when it starts.  It works as before and uses the
  same storage.
- **No exit has to be reloaded:** `IFG019VM`, `ETAPUX20`, `ETAPSCRD`, `SCRDELTA` and `SCRFULL` are those of 0.1.7.

**Tape server and web**

- **The web loads with less data.**  The server sends its pages, scripts and styles compressed (gzip) to the browsers
  that accept it: the first load of a version goes from 1.76 MB to 0.41 MB, fonts apart, which is noticed over a VPN or
  a slow line.  Nothing has to be configured, and the answers of the API do not change.
- **The web is lighter.**  It carries only the fonts it uses: 20 files instead of 60, about 0.6 MB less in the package
  and in the server's memory.  It looks the same.
- **The Overview no longer blames the server's version.**  While the server has not answered yet, or does not answer, it
  says that the retained volumes, the connection with z/OS and the start time are not known yet.
- **Getting started names `ETAP765W` too**, the message that appears instead of `ETAP013E` with `AUTOACT=YES`, and says
  that ETAPE then connects by itself.
- `tools/etape_journals.py --help` shows its whole description, and the comments of `deploy/systemd/etape-server.service`
  say which key the planned restart needs on a server with users (`--token-file`).
- **A rare wait of the disk no longer leaves a good tape to be recovered.**  On Windows, extending a tape (`DISP=MOD`)
  while the server was still reading it for the first time could fail at the close if one read of the disk took several
  seconds, and the volume was left in RECOVERY.  Now the first write waits for that read, 20 seconds at most; if the
  disk does not come back, the job fails and the volume stays as it was.
- **What a job writes while the server is still reading its tape for the first time no longer piles up in memory.**  From
  some 64 MB on, each write waits up to 10 seconds for that reading.  Few jobs get there: the OPEN of a new file on a
  labelled tape already waits for the reading, and a `DISP=MOD` copies the tape.
- **High availability: a server without `ha` and a node that start at the same moment on the same store no longer both
  take it.**  Each one looks again after taking its place, and one of them withdraws (exit code 75).  On a network folder,
  a node also leaves its name there: a server without `ha` that lost the folder with its connection sees it and stops, and
  the node waits 12 seconds for it before it writes.  A server that hands
  over always stops, also if its output cannot be written; `drain` says `WAS NOT RELEASED` (exit code 1) when the epoch
  was taken without a release; and a new drain can be asked as soon as the one before expires.
- **Web:** a form that is open follows what another operator saves, instead of offering to undo it; an answer that comes
  late does not move the buttons nor close the next session; the audit of one system asks only for that system; and the
  lines of a long list are drawn together with what is under them: on a slow PC, the **Show older ones** button was seen for
  an instant above its place.
- **Messages that could say something else for an instant:** the card of a tape no longer says that a folder does not
  answer when it was only waiting its turn; a tape that a job has just written is not called damaged when its copy in
  the cloud is checked; two changes of the state of the cloud come in their order; a scratch notice that arrives as a
  library opens is in the list of those to send again; and RMM is no longer told that a tape is retained when a job
  was just mounting it.
- When two libraries are created at once in the same new folder, the one that is refused does not remove the folder of
  the other.

**Documentation**

- Administration guide, 2.1 and 2.2: how to have ETAPE activate by itself, when not to, and the options of its start;
  and how long a job waits for its mount when the server does not answer: with no limit until ETAPE has connected once
  since its ACTIVATE, some 30 seconds from then on.
- Installation guide, "After each IPL": what the IPL sets by itself with `PROGET`, seen at an IPL of z/OS 3.1 and at one
  of 3.2, the `CSV424I` messages that are normal there, and in what order to start the rest so that nobody types
  anything.
- The limits say how much common storage (ECSA) a new version and a change of unit ranges keep until the IPL.

**Known limits**

- TLS between z/OS and the server was tested with programs, not with the AT-TLS of a z/OS, and it is not yet for a pair
  of nodes of high availability.
- A new file on a tape of tens of GB, as its first use after a restart of the server: the OPEN waits until the server has
  read the whole tape for the first time, and if that takes more than some 7 minutes, z/OS does not wait, the job fails
  and the volume is left retained (`DIRTY`), to be taken back to its last good file.

### 0.1.9 (1 January 2027, published)

The server can be restarted, copied and searched without stopping the tapes, and what an operator asks every day has
its answer: which job has each unit, where each tape is and what was done with it.

**z/OS part**

- **The messages say which unit and which job.**  Those that ETAPESRV gives by itself end with ` UNIT=dddd`, and the
  ones about a unit that a job has, with ` JOB=jjjjjjjj`.  No number, severity nor column changed.
- **`F ETAPESRV,HELP`** lists the orders, with ETAPE active or not (`ETAP763I`).
- **`STATUS,UNIT=dddd` looks at the unit also with ETAPE inactive**, and says whether it is kept apart (`ETAP307W`) or
  not (`ETAP762I`), and when it is not one of ETAPE (`ETAP492W`).  Before, it answered the same for any unit.
- **A unit kept apart after an abnormal end that a job still has** is named with that job and what to do (`ETAP760W`);
  with ETAPE inactive, the units kept apart are listed by ranges (`ETAP761I`).
- **`ETAP602W` says the order that brings the unit back.**  Before, it said that the unit was out until the next
  ACTIVATE, and that was no longer so.
- **No exit has to be reloaded:** `IFG019VM`, `ETAPUX20`, `ETAPSCRD`, `SCRDELTA` and `SCRFULL` are those of 0.1.7.

**Tape server and web**

- **A tape returned to scratch by mistake can be taken back** while its image is still in quarantine, in an RMM
  library or a stand-alone one, with or without a copy in the cloud: `tools/etape_standalone.py restore`, or the API.
  It first shows what can come back and the z/OS commands to give, in their order; then it checks the whole image and
  puts it in its place.  Nothing is deleted: what the volume had goes to quarantine in its turn (guide 6.3.1).
- **What is in the quarantine of each library can be seen**: of which volume, since when, why, what it takes and the
  day it is deleted (`tools/etape_standalone.py quarantine`, the API and the MCP program), with metrics of the space.
- **The `-release` folders of the quarantine are deleted after `quarantine_days` too.**  Before, they never were.
  Their days are counted from the first purge of this version, which says in the log how many there are and from which
  day on they will be deleted: look at them before that.  Without `quarantine_days` nothing is deleted.
- Restart or stop the server while tape jobs run: `python tools/etape_drain.py restart` (or `stop`) waits until no
  volume is mounted and what the API is doing has ended, and then restarts the server without failing a job.  It says
  which volumes, units and jobs it waits for.  When its deadline is over nothing is forced: the server goes on.  Do
  not use it during the expiration of RMM (EXPROC); if the two come together, run `SCRDELTA` afterwards.
- The restart is refused, with the reason, if nobody is going to start the server again, if it would take longer than
  a z/OS mount waits (the volumes added since the last start count too), if the server would not start with the saved
  configuration, or if that configuration has changes of units or libraries that ETAPESRV has to be stopped for.
- API `GET`, `POST` and `DELETE /api/v1/server/drain`, metric `etape_server_draining` and alerts `server.draining` and
  `server.drain_expired`.
- The systemd unit, the Windows task and the `docker run` order change for this.  On a systemd unit that is already
  installed, copy six lines from `deploy/systemd/etape-server.service` (guide, 2.4); with Docker, add
  `-e ETAPE_SUPERVISOR=docker:1`.
- Stopping the server no longer waits for the image that is being checked to be read to its end.
- Backup of the server without stopping the tapes, with `tools/etape_backup.py`: `copy` copies what changed since the
  one before, `verify` reads the copy and compares it, `restore` puts it in an empty folder, and `copy --check` writes
  again what was damaged in the folder of the copies.
- Corrected: on a btrfs disk, a power cut while the server reclaimed the space of a scratch tape could leave it
  retained for no reason.  No data was lost.
- TLS between z/OS and the tape server, off by default.  It is turned on system by system (`tls`: `optional` or
  `required`) with AT-TLS on z/OS and three PEM files on the server (`--etp2-tls-cert`, `--etp2-tls-key`,
  `--etp2-tls-client-ca`), in TLS 1.2 and 1.3.  The certificate of each z/OS says which system it is: another one
  cannot come in under its name.  ETAPESRV and ETAPECFG do not change.  Not yet with high availability.
- The API, the metrics and the audit journal say which sessions go over TLS and which in clear text, the certificate
  of each z/OS and the refusals.  New alert `zos.tls`: a system with TLS that still goes in clear text, refusals that
  repeat, or new files that are not valid.
- The certificates of the tape port are renewed without restarting the server: it looks at them every minute.  If the
  new ones are not valid yet, those before go on, it says so and it tries again.  It warns 30 days before its own
  certificate, that of a z/OS or a CA expires, and when every user of the machine can read the key.
- Units says what each one does: the job, its step and its data set, whether it reads or writes, how much so far and
  since when.  First, those that wait for a tape, and why.  They can be looked for by job.
- Each tape has its card, with its own address: its state and why, what can be done with it, where it is, how much it
  takes, its files, its last mounts, its copies and its quarantine.  It warns when its image is not in the folder of
  the library.  It is reached from the lists that show its VOLSER.
- A search box in the header finds a tape by the first letters of its VOLSER, in every library.
- The page of a library can show its totals: volumes and space by state, the biggest tapes, those unused for the
  longest and what it grows each day.
- A new page, Use: who used the tapes and how much, by job, user, system, library, unit, volume, day or JOBID, with
  its CSV file.
- Audit is filtered by data set and library too, and Changes by who made it, the method and whether it was accepted.
  In both the order can be chosen, and you can go on to the beginning of the journal without repeating or skipping
  records.
- Audit, Changes, Use and the volumes of a library can be downloaded in CSV (with commas or semicolons) and, but for
  Use, in JSON. A file that is cut is not saved, and it says so.
- When an archived month of the audit is missing, the web says which one, in Audit, Changes, Use, the card of a tape
  and what a library grows.
- When the server does not answer after a filter is changed, the list no longer shows what the previous filter had: it
  says that it is not known and asks again.
- API: `GET /export/usage` takes `separator` (`comma` or `semicolon`), as the other downloads.  The report of use, the
  card of a tape and what a library grows give `away`: the archived months that are not on the server or are damaged.
- **The web restarts or stops the server without failing a job.** In Servers, with the role `admin-seguridad`: it
  waits for no tape to be mounted, says what it waits for and how long it will be away, and warns first if nobody
  would start it again.  A notice says so in every page, and it can be cancelled.  If the server is not back in 30
  seconds, the notice says so in red.
- **The web shows the quarantine of each library**: what there is, why, since when and until when it is kept.  A tape
  returned to scratch by mistake is recovered from there, with the z/OS commands of before and after already written.
- **Each alert says in the web what it means and what to do**, the new ones too: certificates, clocks, encryption,
  RMM, planned restart and a disk with no new scratch tapes.
- **The web says when a library no longer gives new scratch tapes** because its disk is nearly full, and how far it
  has to go down; and how the periodic check of the images is going.
- **The web says until when the certificates of the server are valid**, and whether each z/OS connects encrypted or in
  clear.  Of a file that is not good, it says whether the one before goes on or what fails until it is put right.
- **"How to apply" says that ETAPESRV has to be stopped for a change of `capacity_mode` or `library_id` too**; it did
  not before.  And when a planned restart is enough, it leads to it.
- **The jobs that a planned restart waits for are only for who may see the audit.** `GET /api/v1/server/drain` and
  `tools/etape_drain.py` give the job and the user of each tape with `audit.read`, as `GET /api/v1/units` does; the
  new key `jobs` says whether they are given.  Everybody sees the tapes and the units.
- The API says what each unit does (`GET /api/v1/units`): its tape, the system, the job, the step and the data set,
  since when, whether it reads or writes, the bytes so far, and the mount that waits or was refused.  The job is
  `null` until z/OS says it, with the mount or when a file is opened.
- Find a tape in all the libraries (`GET /api/v1/volumes?prefix=`) and its whole card
  (`GET /api/v1/volumes/{volume}`): state and reason, sizes, files, last mounts, earlier images, copies in the cloud
  and last check.  What is not known at that moment is said, with its reason.
- The totals of a library (`GET /api/v1/libraries/{library}/totals`): tapes and bytes by state, the biggest, those
  that have not been used for longest, and what it grows each day.
- A report of use by job, user, system, library, unit, volume or day (`GET /api/v1/usage`, and as a CSV
  `GET /api/v1/export/usage`): mounts, time of unit and bytes written and read.  It comes from a new line per mount in
  the audit journal (`USE`); the mounts from before this version are not in it.
- The MCP program has three more read tools: `units`, `card` and `usage`.
- Only who has the permission `audit.read` sees the names of jobs, users and data sets.
- An audit record of z/OS is answered in its time even if the folder of the journal stops in the middle of a write;
  before, the session that brought it could wait without a limit.
- The audit trail and the administration journal are searched whole, not only their most recent part: by dates,
  system, library, volume, job, data set (with a final *) and event, and the journal by person, method, status and
  whether it was refused; by pages and in both orders.  Several people may search at once.
- The audit trail, the administration journal and the volumes can be downloaded as CSV, for a spreadsheet, or as one
  JSON per line, with the same filters.  Each download is recorded in the journal with who asked for it, the filters
  and how many rows.  In the CSV, what a spreadsheet would take for a formula is protected.
- New tool tools/etape_journals.py: it compresses and seals, only when asked, the old months of both journals, and the
  chain can still be checked.  It deletes nothing unless it is told to, and it refuses a month that is not right
  without touching it.
- New key journal_reads: looking at the audit trail or at the journal is recorded too.  Off by default.
- A search by dates also finds what was written while the server's clock was wrong.
- With thousands of replaced volumes in a library, the server no longer reads its journals of orders whole every
  minute.
- The MCP server also searches the audit trail by data set and by library, and says the months that it could not look
  at.
- A password that somebody else sets (a new user's, or one that was reset) is changed at the first sign-in: the web
  asks for it and the server allows nothing else until then.
- Password rules: the minimum can be raised from 12, the name of the user (with obvious words too) and the most
  obvious ones are refused, and they can expire when that is asked for (off by default).
- The failed attempts of one person no longer close the door to the others who come from the same address (a tunnel, a
  proxy, a container), and Unlock lifts every lock.  Many attempts at once do not leave the others without the API
  either, and the limit of 5 for each user and address holds when they are sent at once too.
- If the users file is missing, a server that had users no longer goes back to the single key by itself: nobody comes
  in, an alert says so and the guide explains how to come back, with no restart.  The same when the file is damaged,
  and with the API open to other machines too.  The tapes go on.
- The single key can be forbidden altogether with "security": {"single_key": false}.
- Changing the key of a tool without a cut: the old one and the new one are both good for some hours, the last use of
  each is shown and one alone can be revoked.  The metrics token is changed without a restart.
- Resetting a password with tools/etape_users.py also ends the API keys that the user had made for itself.
- Two new alerts: passwords are being tried, slowly too, and the users of the API are missing or their file cannot be
  read.
- A z/OS with a wrong configuration that tries to connect for ever no longer fills the log: two lines a minute at
  most, the first one whole and the count of the rest.
- A warning at the start when a z/OS system may come from any address, and an option that demands to say them.
- The tools do not send their key by http to another machine nor follow a redirection.  The orders to a high
  availability node are given on its own machine: --host takes only a loopback address.
- The query of the audit since a time includes the records of that same second, and takes an until too.
- To go back to 0.1.8 or before, take the new keys and options out first (installation guide, 7.3); the users are good
  as they are, and a
  password changed there counts as changed after the next upgrade.
- The certificate of the web and the API is renewed with no restart of the server: the new files are copied over the
  same ones and the next connections use it.  One that is not good does not take the place of the one in service.  The
  same for the certificates between the nodes of high availability.
- New alerts: a certificate that is about to end (30 and 7 days before), a new one that cannot be used (also when the
  API did not start because of it), DFSMSrmm refusing the orders of a volume for half an hour, a pair of nodes with
  none waiting, and the z/OS clock over 2 minutes away from the server's.
- Optional heartbeat (`heartbeat_minutes`): a periodic message to each destination of the alerts, so that the monitor
  of the installation notices a dead server.
- New metrics: `etape_certificate_end_timestamp_seconds` and `etape_system_clock_difference_seconds`.
  `GET /api/v1/status` says until when each certificate is good.
- The tool that makes the certificates of the nodes gives each authority a name of its own: with the same name, the
  authority of the nodes could not be changed without cutting the line between them.
- A private key with a password is refused with its reason: before, the server asked for it on the terminal and waited
  there at the start.
- The rules `EtapeRmmRefused` and `EtapeNoStandbyNode` are taken out of the Prometheus example: they are now alerts of
  the server.
- The periodic check of the images keeps its rate inside a large image too.  It leaves the one that it reads as soon
  as the server stops, the node hands over, or a mount or another order needs the tape.
- A disk error no longer stops the check: an image or a ledger that cannot be read leaves out only its volume, the log
  says it once and it is tried again at each round; the other tapes and libraries go on.
- How the check of each library goes is in the API (`image_scrub`) and in the metrics, and a new alert, `image.late`,
  says when it is late.
- The guided installation asks for the periodic check, for the days that what is in quarantine is kept, and for a
  destination for the alerts.  Earlier answers files still work.
- Adding data to a tape whose copy does not fit on the disk is refused before it starts: the job ends with a write
  error, the tape stays as it was and free, and no half copy is left to fill the disk.
- New optional value `disk_space.refuse_scratch_percent`: from that percentage of use the library takes no new scratch
  mounts (running jobs and named tapes go on), with the alert `scratch.refused` and its metric.  Off if it is not
  configured.
- Web: the filters and the page of the volumes, the units, the audit and the changes are in the address of the
  browser.  They are still there after going back, and the link can be sent to another user.
- Web: the audit and the changes can be asked for from one day to another.  If the oldest of those days may be missing
  because of the limit chosen, a notice says so and explains how to see them.
- Web: with several z/OS systems, the audit says which system each record belongs to and can be filtered by it.  The
  mounts that the server refused can be filtered too.
- Web: "What each state means", above each list with states.  The units are also told apart by their border, not only
  by colour.
- Fixed: with several z/OS systems, the web said "Connected" when only one of them was.  It now says how many are and
  names the ones that are not.
- Fixed: the state filter of the volumes could stay set without being seen.
- Fixed: the audit was queried once for each key pressed, and the prefix filter accepted characters that the server
  refuses.
- Fixed: a badly written address could leave the web blank.
- Fixed: the date of a retained volume ("Since") began again at each start of the server.
- Fixed: `python_server/per_drive_audit.py verify` said "chain OK" of a folder that has no audit journal.  It now says
  so and ends with 2.

**Documentation**

- Installation guide, section 8, new: what has to be copied, the backup with a snapshot of the disk, the restore step
  by step, what to look at afterwards on z/OS and in RMM, what to do if the whole disk is lost, and how often to try a
  restore.
- Corrected in the guides: the list of what has to be copied did not name the key file of the metrics (`token_file`)
  nor those of the alerts (`secrets_file` and `ca_file`).
- Administration guide: the steps to move to TLS and to go back, with their planned restarts; what a TLS failure does
  with two addresses (`SERVERIP2`); and the defaults of TLS 1.2 and 1.3 in z/OS 3.1 and 3.2, corrected.

**Known limits**

- TLS between z/OS and the server was tested with programs, not with the AT-TLS of a z/OS, and it is not yet for a pair
  of nodes of high availability.
- The report of use begins with this version: the mounts of before are not in it.

### 0.1.8 (31 December 2026, not published)

The server says when it needs somebody, and gives its numbers to a monitoring program.  A
NAS that is off when it starts no longer leaves every library without service.

**z/OS part**

- **The audit trail no longer loses records when the units of the configuration change their order.**  With the same
  units in another order in `UNITS=`, and no IPL between, part of the jobs left no record and gaps were announced that
  were not there, until the next IPL or change of units.  No data, mount nor unit was affected.  The first ACTIVATE
  mends it.
- **What the audit trail had not sent yet is kept when the units change.**  Before, the last records before the
  DEACTIVATE, or those of a time without the server, could be lost and nothing said so.
- **ETAPE says when it has no storage for the audit trail** (`ETAP759W`, new) instead of leaving it out in silence.
- **The first ACTIVATE takes about 1 MB of ECSA** for the ring of the audit trail, until the IPL; so does each change of
  units or of their order, as a change of units already did.
- **No exit has to be reloaded:** `IFG019VM`, `ETAPUX20`, `ETAPSCRD`, `SCRDELTA` and `SCRFULL` are those of 0.1.7.

**Tape server and web**

- **Alerts.**  The server says what needs somebody: a folder that does not answer, a disk or the scratch
  volumes running out, a retained volume, a z/OS that lost its connection, the audit trail that cannot be written,
  a copy missing in the cloud and others, nineteen in all.  Each one begins, changes and ends by itself.  They are in
  the new page Alerts of the web, in its header and in the Overview, in the API and in the log, with nothing to
  configure.
- **The alerts can be sent** to up to four destinations: a webhook (a chat or a program, signed if wanted) or a
  syslog.  What cannot be delivered waits and is tried again, also after a restart.  A test can be sent from the web.
- **Metrics for Prometheus**, at `/metrics`: mounts, sessions, bytes, times, disk, scratch, retained volumes and
  alerts, with no name of a volume or a job.  They have a token of their own, which opens nothing else.  In
  `deploy/monitoring/` there are an example for Prometheus, rules and a dashboard of Grafana.
- **New in the configuration**, both optional: `metrics` and `alerts`.  New option of the server: `--instance-name`,
  what it is called in all of the above.
- **The network folder of a library can be missing when the server starts.**  The others are served, and that one comes
  in by itself when its folder is back, with nothing to restart (in Docker, with a `docker restart` once it is
  mounted).  Meanwhile a job that asks for one of its tapes waits (`ETAP633I`, `ETAP634I`) and can be cancelled; one
  that asks for a scratch tape of it ends in error; and a tape that RMM returns to scratch stays private until
  `SCRDELTA` or `SCRFULL`.  The web, the API, the log, an alert (`library.missing`) and a metric say which one is
  missing and why.  Its retained volumes, and what it has in the cloud, are not known until it is back: the web says so,
  and the API names it in `libraries_missing`.  Before, the server did not start until every folder was there.  It is
  for the libraries with `"storage": "network"`, but for the first one, which has the users and the audit trail: put
  that one on a local disk.  With `ha`, all of them have to be there, as before.
- **If you have a library on a NAS, on Linux:** change the lines of the service, or it goes on waiting for the NAS
  before it starts (administration guide, 4.3.2).  In Docker, take out the lines that made Docker wait
  (`INSTALL.en.md`, 5.2).
- **A new library on a NAS needs a folder `etape-state` in its own**, by which the server knows that the disk is there.
  The web, the API and the installer make it.  A library that already worked has it.
- **Going back to 0.1.7 or earlier:** take `metrics` and `alerts` out of the configuration first, or that server
  does not start.  Nor does it while the folder of a library is missing.
- **A folder that does not answer no longer hides the disk space of the others.**  Its library says `unknown`, and for
  how long; the others go on being looked at.  Before, all of them stayed as they were.
- **A passing error of a library's folder at the start no longer loses which volumes are scratch.**  The server ends
  with code 1 and the service tries again, as with the rest of the folder (or that library alone stays out of
  service until it can be read, if it is one that can be missing).  Before, it started without them, and the
  first notice wrote the file again with only that volume.  A file that is damaged is kept beside before a new one is
  written.
- **A return to scratch that arrives without the control session** is applied also when the volume belongs to another
  library of the same z/OS.  Before, it was taken as answered and the volume stayed private until `SCRFULL`.
- **"Mounted" counts only what z/OS has mounted.**  Before, a retained volume could be counted too.
- **What can be done with a retained volume is said by the server** (`remedies`, in the API), by the same that it looks at
  when it is asked for it, and the web shows those buttons.  Before, the web worked it out by itself and could offer
  something that the server then refused.
- **The page of the retained volumes answers with hundreds of them,** also from a slow folder, as after a server that
  dies with many units writing.  Before, it could say of all of them that their state could not be read.
- **A volume that is returned to scratch from the web has to be as it was shown:** if a job wrote on it meanwhile,
  nothing is done and the web says so.  For that, in a stand-alone library the date of a volume is that of the last mount
  that wrote on it.  Before, a private volume kept the date of the first one.
- **The administration journal says with which API key a change was asked for:** its name and its `id`, never the key.
- **The API has a description for programs** (OpenAPI 3.1), in the file `docs/etape-openapi.json`: every request, with
  what it takes, what it answers and the permission that it needs.  The server answers it too (administration guide,
  7.7).
- **An MCP server, for an AI assistant** (`tools/etape_mcp.py`, optional).  The assistant can look at the tape server and,
  only if it is started for that and a person confirms each time, ask for what an operator asks for in the web.  It is a
  program apart, on the PC of whoever uses the assistant, that only calls the API with the key of a user.  What it reads
  goes to the provider of the assistant's model.  How to set it up, and what it does not protect from: administration
  guide, 7.8.
- **In the API,** a change of password or a new key that is refused for too many tries says when to try again
  (`Retry-After`), as the login does; and the times of a node's drain are in UTC, as all the others.
- **With high availability,** the page of the node answers also while the shared store does not, and a node that
  is told to stop always stops: before, if the order came at a bad moment, it could stay there.
- **A folder that fails for a moment at the start** no longer costs the result of the image check nor the registered
  servers.  Before, they were taken for empty and written over.
- **On Windows, a file that another program holds at the start** (an antivirus, a copy) makes the service try again.
  Before, the server ended for good, as if it had no permission.

**Documentation**

- Administration guide: metrics (8.2), alerts (8.3), all the requests of the API with their permission (7.7) and the MCP
  server (7.8); the options of a node and the key `ha`, in 4.1 and 4.2.
- What to do when the folder of a library is missing (administration guide, 4.3.2, and web guide, 5), and how to mount
  a NAS that is back later than the machine (4.3.2, and `INSTALL.en.md`, 5.1 and 5.2).
- Web guide: the page Alerts.

**Known limits**

- A server that is dead tells nobody: that has to be looked at from outside.  The metrics, the rules, the dashboard
  and the destinations have not been tried with a real Prometheus, Grafana, chat or collector.
- The start without the folder of a library is tried with simulated folders and with jobs on z/OS.  Not yet with a real
  NAS that is mounted after the service or the container started.
- The MCP server is tested with the messages of the protocol and in our laboratory.  No particular client is promised.

### 0.1.7 (30 December 2026, not published)

Defects found in reviews of 0.1.6 and corrected, all of them in the z/OS part.  None was
seen in normal work, which does not change.

**z/OS part**

- **A failure inside the OCE exit no longer removes it.**  Before, an abend in ETAPE's `IFG019VM` (for
  example, no storage left in the job's address space) made z/OS take the exit out: that job ended well with its
  data unconfirmed, and so did the output CLOSE of every job after it.  Now the exit stays; the job whose data was
  at risk ends with U0326 and `ETAP753E` or `ETAP754E` (new), and the others do not notice.
- **ETAPE says when one of its three OCE exits is missing or inactive** (`ETAP755E`, new, within 10 seconds and
  every minute after), and when it is in place again (`ETAP756I`, new).  A refused ACTIVATE names the exit and what is
  wrong with it (`ETAP757E`, new).  What to do is in the administration guide, 9.8, and for a refused ACTIVATE in
  `INSTALL.en.md`, 6.1 (`ETAP104E`).
- **An output CLOSE at the moment when the started task dies** no longer abends the exit (S602).
- **After a job is cancelled in an output CLOSE,** the unit no longer refuses the CLOSE of the jobs that follow it
  (U0326).
- **An output CLOSE right after another one on the same unit** can no longer be left waiting until a CANCEL or a
  DEACTIVATE because the end of the previous one erased its request.  No job has to be cancelled for it.
- **`SCRDELTA` and `SCRFULL` end RC 0 only when the server has answered every notice.**  Before, they also did when
  ETAPE stopped midway.  Now `ETAP758W` (new) and RC 8: run the job again.
- **The first ACTIVATE takes about 13 KB of fixed ECSA** for the copy of the new
  `IFG019VM`, once; the previous one stays until the IPL.  The channel core and the
  pass-through block are those of 0.1.6.
- **The OCE exit `IFG019VM` changes: reload its three exits.**  `ETAPSCRD` changes and
  comes in the same library; `ETAPUX20` does not, and `SCRDELTA` and `SCRFULL` only in a
  comment.

**Tape server and web**

- The same code as 0.1.6, with the new number: driver and server always go together.

**Documentation**

- Administration guide: what to do when ETAPE says that an OCE exit is missing or
  inactive (9.8).
- Installation: how to put back an exit that is inactive (6.1).

**Known limits**

- Those of 0.1.6.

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

### 0.1.10 (2 de enero de 2027, publicada)

ETAPE puede activarse solo tras un IPL, la parte de z/OS y la web pesan menos al descargarlas, y se arreglan once fallos
raros del servidor de cintas: los encontraron pruebas que retrasan sus partes a proposito, y ninguno se vio en un trabajo.

**Parte de z/OS**

- **ETAPE puede activarse solo al arrancar: `AUTOACT=YES`.**  Tras un IPL nadie tiene que escribir
  `F ETAPESRV,ACTIVATE`: lo da ETAPESRV, una vez por arranque (`ETAP764I`).  Si el servidor de cintas no contesta,
  ETAPE queda activo, los trabajos esperan su montaje, lo intenta cada 30 segundos y conecta solo cuando el servidor
  vuelve (`ETAP765W`).  Un DEACTIVATE vale hasta el arranque siguiente.  Se pone en el procedimiento, o se da en un solo
  arranque (`S ETAPESRV,AUTOACT=YES`).  Por defecto es `NO`, y entonces nada cambia (guia, 2.1, con cuando no usarla).
- **El procedimiento tiene una segunda opcion.**  Para usar `AUTOACT`, tomar las dos lineas cambiadas de
  `ETAPESRV_PROC.jcl` (`PROC` y `EXEC`, que ahora sigue en la linea siguiente).  El procedimiento de la version anterior
  sigue valiendo, sin ella.  Si se vuelve a una version anterior con el procedimiento nuevo, dice `ETAP007W` y arranca
  inactivo: dar el ACTIVATE a mano.
- `ETAP007W` tiene otro texto: nombra las dos opciones.
- **`STATUS` dice la verdad tras un ACTIVATE que no conecto.**  `ETAP057I` decia `CONNECTED FD=002` sin conexion con el
  servidor de cintas; ahora dice `NOT CONNECTED`.
- **La parte de z/OS pesa siete veces menos al descargarla:** 0,6 MB en lugar de 4,1 MB, y `ETAPESRV` ocupa 3,5 MB menos en
  la biblioteca de carga.  Llevaba dentro tablas vacias; ahora las limpia al arrancar.  Funciona igual y usa la misma
  memoria.
- **Ninguna salida que recargar:** `IFG019VM`, `ETAPUX20`, `ETAPSCRD`, `SCRDELTA` y `SCRFULL` son las de la 0.1.7.

**Servidor de cintas y web**

- **La web se carga con menos datos.**  El servidor envia sus paginas, scripts y estilos comprimidos (gzip) a los
  navegadores que lo admiten: la primera carga de una version pasa de 1,76 MB a 0,41 MB, fuentes aparte, lo que se nota
  por una VPN o una linea lenta.  No hay que configurar nada, y las respuestas de la API no cambian.
- **La web pesa menos.**  Lleva solo las letras que usa: 20 ficheros en lugar de 60, unos 0,6 MB menos en el paquete y en
  la memoria del servidor.  Se ve igual.
- **El Resumen ya no culpa a la version del servidor.**  Mientras el servidor no ha contestado, o si no contesta, dice
  que los volumenes retenidos, la conexion con z/OS y la hora de arranque aun no se saben.
- **Puesta en marcha nombra tambien `ETAP765W`**, el mensaje que sale en lugar de `ETAP013E` con `AUTOACT=YES`, y dice
  que entonces ETAPE conecta solo.
- `tools/etape_journals.py --help` muestra su descripcion entera, y los comentarios de
  `deploy/systemd/etape-server.service` dicen que clave necesita el reinicio planificado en un servidor con usuarios
  (`--token-file`).
- **Una espera rara del disco ya no deja una cinta buena por recuperar.**  En Windows, ampliar una cinta (`DISP=MOD`)
  mientras el servidor aun la leia por primera vez podia fallar en el cierre si una lectura del disco tardaba varios
  segundos, y el volumen quedaba en RECOVERY.  Ahora la primera escritura espera a esa lectura, 20 segundos como mucho;
  si el disco no vuelve, falla el trabajo y el volumen queda como estaba.
- **Lo que escribe un trabajo mientras el servidor aun lee su cinta por primera vez ya no se acumula en memoria.**  Desde
  unos 64 MB, cada escritura espera hasta 10 segundos a esa lectura.  Pocos trabajos llegan ahi: el OPEN de un fichero
  nuevo en una cinta con etiquetas ya espera a la lectura, y un `DISP=MOD` copia la cinta.
- **Alta disponibilidad: un servidor sin `ha` y un nodo que arrancan en el mismo momento sobre el mismo almacen ya no se
  quedan los dos con el.**  Cada uno vuelve a mirar despues de tomar su sitio, y uno de los dos se retira (codigo 75).  En
  una carpeta de red, el nodo deja ademas su nombre: un servidor sin `ha` que perdio la carpeta con la conexion lo ve y
  acaba, y el nodo lo espera 12 segundos antes de escribir.  Un
  servidor que cede se para siempre, tambien si no puede escribir su salida; `drain` dice `WAS NOT RELEASED` (codigo 1)
  cuando la epoca se tomo sin cederla; y se puede pedir otro vaciado en cuanto caduca el anterior.
- **Web:** un formulario abierto sigue lo que guarda otro operador, en lugar de ofrecer deshacerlo; una respuesta que
  llega tarde no mueve los botones ni cierra la sesion siguiente; la auditoria de un sistema pide solo ese sistema; y las
  lineas de una lista larga se dibujan a la vez que lo que va debajo: en un PC lento, el boton **Ver mas antiguos** se
  veia un instante por encima de su sitio.
- **Mensajes que por un instante podian decir otra cosa:** la ficha de una cinta ya no dice que una carpeta no responde
  cuando solo esperaba su turno; una cinta que un trabajo acaba de escribir no se da por danada al comprobar su copia en
  la nube; dos cambios del estado de la nube salen en su orden; un aviso de scratch que llega mientras se abre una
  libreria esta en la lista de los que hay que volver a mandar; y a RMM ya no se le dice que una cinta esta retenida
  cuando un trabajo la estaba montando.
- Al crear dos librerias a la vez en la misma carpeta nueva, la rechazada no borra la carpeta de la otra.

**Documentacion**

- Guia de administracion, 2.1 y 2.2: como hacer que ETAPE se active solo, cuando no hacerlo, y las opciones de su
  arranque; y cuanto espera un trabajo su montaje si el servidor no contesta: sin limite hasta que ETAPE ha conectado una
  vez desde su ACTIVATE, unos 30 segundos desde entonces.
- Guia de instalacion, "Tras cada IPL": lo que el IPL pone solo con `PROGET`, visto en un IPL de z/OS 3.1 y en uno de
  3.2, los mensajes `CSV424I` que alli son normales, y en que orden arrancar lo demas para que nadie escriba nada.
- Los limites dicen cuanta memoria comun (ECSA) se queda hasta el IPL con una version nueva y con un cambio de rangos.

**Limites conocidos**

- TLS entre z/OS y el servidor se ha probado con programas, no con el AT-TLS de un z/OS, y todavia no vale para un par
  de nodos de alta disponibilidad.
- Un fichero nuevo en una cinta de decenas de GB, como su primer uso tras reiniciar el servidor: el OPEN espera a que el
  servidor lea la cinta entera por primera vez, y si eso pasa de unos 7 minutos, z/OS no espera, el trabajo falla y el
  volumen queda retenido (`DIRTY`), para volver a su ultimo fichero bueno.

### 0.1.9 (1 de enero de 2027, publicada)

El servidor se reinicia, se copia y se consulta sin parar las cintas, y lo que un operador pregunta cada dia tiene
respuesta: que trabajo usa cada unidad, donde esta cada cinta y que se hizo con ella.

**Parte de z/OS**

- **Los mensajes dicen que unidad y que trabajo.**  Los que ETAPESRV da por si mismo acaban con ` UNIT=dddd`, y los de
  una unidad que tiene un trabajo, con ` JOB=jjjjjjjj`.  No cambia ningun numero, gravedad ni columna.
- **`F ETAPESRV,HELP`** lista las ordenes, con ETAPE activa o no (`ETAP763I`).
- **`STATUS,UNIT=dddd` mira la unidad tambien con ETAPE inactiva**, y dice si esta apartada (`ETAP307W`) o no
  (`ETAP762I`), y cuando no es de ETAPE (`ETAP492W`).  Antes
  contestaba lo mismo de cualquier unidad.
- **Una unidad apartada tras un final anormal que todavia tiene un trabajo** se nombra con ese trabajo y lo que hay
  que hacer (`ETAP760W`); con ETAPE inactiva, las unidades apartadas se listan por rangos (`ETAP761I`).
- **`ETAP602W` dice la orden que devuelve la unidad.**  Antes decia que quedaba fuera hasta el siguiente ACTIVATE, y
  ya no era asi.
- **Ninguna salida que recargar:** `IFG019VM`, `ETAPUX20`, `ETAPSCRD`, `SCRDELTA` y `SCRFULL` son las de la 0.1.7.

**Servidor de cintas y web**

- **Una cinta devuelta a scratch por error se puede recuperar** mientras su imagen siga en la cuarentena, en una
  libreria de RMM o stand-alone, con o sin copia en la nube: `tools/etape_standalone.py restore`, o la API.  Primero
  ensena que puede volver y los mandatos de z/OS que hay que dar, en su orden; despues comprueba la imagen entera y la
  pone en su sitio.  No se borra nada: lo que el volumen tenia va a su vez a la cuarentena (guia 6.3.1).
- **Se ve lo que hay en la cuarentena** de cada libreria: de que volumen, desde cuando, por que, cuanto ocupa y que
  dia se borra (`tools/etape_standalone.py quarantine`, la API y el programa MCP), con metricas de lo que ocupa.
- **Las carpetas `-release` de la cuarentena tambien se borran pasados `quarantine_days`.**  Antes no se borraban
  nunca.  Los dias se cuentan desde la primera limpieza de esta version, que dice en el log cuantas hay y desde que
  dia se borraran: mirarlas antes.  Sin `quarantine_days` no se borra nada.
- Reiniciar o parar el servidor con trabajos de cinta en marcha: `python tools/etape_drain.py restart` (o `stop`)
  espera a que no haya ningun volumen montado y a que acabe lo que la API esta haciendo, y entonces reinicia el
  servidor sin que falle ningun trabajo.  Dice que volumenes, unidades y trabajos espera.  Al acabar el plazo no
  fuerza nada: el servidor sigue.  No usarlo durante la expiracion de RMM (EXPROC); si coincide, lanzar despues
  `SCRDELTA`.
- El reinicio se rechaza, con el motivo, si nadie va a arrancar el servidor otra vez, si tardaria mas de lo que espera
  un montaje de z/OS (cuenta tambien los volumenes anadidos desde el ultimo arranque), si la configuracion guardada no
  sirve para arrancar, o si trae cambios de unidades o de librerias que piden parar ETAPESRV.
- API `GET`, `POST` y `DELETE /api/v1/server/drain`, metrica `etape_server_draining` y alertas `server.draining` y
  `server.drain_expired`.
- La unidad de systemd, la tarea de Windows y la orden `docker run` cambian para esto.  En una unidad de systemd ya
  instalada hay que copiar seis lineas de `deploy/systemd/etape-server.service` (guia, 2.4), y en Docker anadir
  `-e ETAPE_SUPERVISOR=docker:1`.
- Parar el servidor ya no espera a que acabe de leerse la imagen que se este comprobando.
- Copia de seguridad del servidor sin parar las cintas, con `tools/etape_backup.py`: `copy` copia lo que cambio desde
  la anterior, `verify` lee la copia y la compara, `restore` la pone en una carpeta vacia, y `copy --check` vuelve a
  escribir lo que se haya danado en la carpeta de las copias.
- Corregido: en un disco btrfs, un corte de luz mientras el servidor recuperaba el espacio de una cinta scratch podia
  dejarla retenida sin motivo.  No se perdian datos.
- TLS entre z/OS y el servidor de cintas, apagado por defecto.  Se enciende sistema a sistema (`tls`: `optional` o
  `required`) con AT-TLS en z/OS y tres ficheros PEM en el servidor (`--etp2-tls-cert`, `--etp2-tls-key`,
  `--etp2-tls-client-ca`), en TLS 1.2 y 1.3.  El certificado de cada z/OS dice que sistema es: otro no puede entrar en
  su nombre.  ETAPESRV y ETAPECFG no cambian.  Todavia no con alta disponibilidad.
- La API, las metricas y el diario de auditoria dicen que sesiones van por TLS y cuales en claro, el certificado de
  cada z/OS y los rechazos.  Alerta nueva `zos.tls`: un sistema con TLS que sigue en claro, rechazos que se repiten, o
  ficheros nuevos que no valen.
- Los certificados del puerto de cintas se renuevan sin reiniciar el servidor: los mira cada minuto.  Si los nuevos no
  valen todavia, siguen los de antes, lo dice y lo vuelve a intentar.  Avisa 30 dias antes de que caduque el suyo, el
  de un z/OS o una CA, y si cualquier usuario de la maquina puede leer la clave.
- Unidades dice que hace cada una: el trabajo, su paso y su data set, si lee o escribe, cuanto lleva y desde cuando.
  Primero, las que esperan una cinta, y por que.  Se puede buscar por trabajo.
- Cada cinta tiene su ficha, con su propia direccion: estado y motivo, que se puede hacer con ella, donde esta, cuanto
  ocupa, sus ficheros, sus ultimos montajes, sus copias y su cuarentena.  Avisa si su imagen no esta en la carpeta de
  la libreria.  Se llega desde las listas que muestran su VOLSER.
- Un buscador en la cabecera encuentra una cinta por las primeras letras de su VOLSER, en todas las librerias.
- La pagina de una libreria puede mostrar sus totales: volumenes y espacio por estado, las cintas mas grandes, las que
  llevan mas tiempo sin usarse y lo que crece cada dia.
- Pagina nueva, Uso: quien ha usado las cintas y cuanto, por trabajo, usuario, sistema, libreria, unidad, volumen, dia
  o JOBID, con su fichero CSV.
- Auditoria se filtra tambien por data set y libreria, y Cambios por quien lo hizo, el metodo y si se acepto.  En las
  dos se elige el orden y se puede seguir hasta el principio del diario, sin repetir ni saltar registros.
- Auditoria, Cambios, Uso y los volumenes de una libreria se pueden descargar en CSV (con comas o con punto y coma) y,
  menos Uso, en JSON. Un fichero que se corta no se guarda, y se dice.
- Si falta un mes archivado de la auditoria, la web dice cual, en Auditoria, Cambios, Uso, la ficha de una cinta y lo
  que crece una libreria.
- Si el servidor no contesta al cambiar un filtro, la lista ya no ensena lo del filtro anterior: dice que no se sabe y
  lo vuelve a pedir.
- API: `GET /export/usage` admite `separator` (`comma` o `semicolon`), como las otras descargas.  El informe de uso,
  la ficha de una cinta y lo que crece una libreria dan `away`: los meses archivados que no estan en el servidor o
  estan danados.
- **La web reinicia o para el servidor sin hacer fallar un trabajo.** En Servidores, con el rol `admin-seguridad`:
  espera a que no haya cintas montadas, dice que espera y cuanto faltara, y avisa antes si nadie lo arrancaria otra
  vez.  Un aviso lo dice en todas las paginas y se puede cancelar.  Si el servidor no ha vuelto en 30 segundos, el
  aviso lo dice en rojo.
- **La web ensena la cuarentena de cada libreria**: que hay, por que, desde cuando y hasta cuando se guarda.  Una
  cinta devuelta a scratch por error se recupera desde ahi, con los mandatos de z/OS de antes y de despues ya
  escritos.
- **Cada alerta dice en la web que significa y que hacer**, tambien las nuevas: certificados, relojes, cifrado, RMM,
  reinicio planificado y disco sin scratch nuevas.
- **La web dice si una libreria ya no da cintas scratch nuevas** porque su disco esta casi lleno, y hasta donde hay
  que bajar; y como va la comprobacion periodica de las imagenes.
- **La web dice hasta cuando valen los certificados del servidor**, y si cada z/OS se conecta cifrado o sin cifrar.
  De un fichero que no vale, dice si sigue el de antes o que falla hasta arreglarlo.
- **"Como aplicar" dice que hay que parar ETAPESRV tambien al cambiar `capacity_mode` o `library_id`**; antes no lo
  decia.  Y cuando basta un reinicio planificado, lleva a el.
- **Los trabajos que espera un reinicio planificado, solo para quien puede ver la auditoria.**
  `GET /api/v1/server/drain` y `tools/etape_drain.py` dan el trabajo y el usuario de cada cinta con `audit.read`, como
  `GET /api/v1/units`; la clave nueva `jobs` dice si se dan.  Las cintas y las unidades las ven todos.
- La API dice que hace cada unidad (`GET /api/v1/units`): su cinta, el sistema, el trabajo, el paso y el data set,
  desde cuando, si lee o escribe, los bytes que lleva y el montaje que espera o se rechazo.  El trabajo es `null`
  hasta que z/OS lo dice, con el montaje o al abrir un fichero.
- Buscar una cinta en todas las librerias (`GET /api/v1/volumes?prefix=`) y su ficha entera
  (`GET /api/v1/volumes/{volume}`): estado y motivo, tamanos, ficheros, ultimos montajes, imagenes anteriores, copias
  en la nube y ultima comprobacion.  Lo que no se sabe en ese momento se dice, con su motivo.
- Los totales de una libreria (`GET /api/v1/libraries/{library}/totals`): cintas y bytes por estado, las mayores, las
  que llevan mas tiempo sin usarse y lo que crece cada dia.
- Informe de uso por trabajo, usuario, sistema, libreria, unidad, volumen o dia (`GET /api/v1/usage`, y en CSV
  `GET /api/v1/export/usage`): montajes, tiempo de unidad y bytes escritos y leidos.  Sale de una linea nueva por
  montaje en el diario de auditoria (`USE`); los montajes anteriores a esta version no estan en el.
- El programa MCP tiene tres herramientas de lectura mas: `units`, `card` y `usage`.
- Los nombres de trabajos, usuarios y data sets solo los ve quien tiene el permiso `audit.read`.
- Un registro de auditoria de z/OS se contesta en su plazo aunque la carpeta del diario se quede parada en medio de
  una escritura; antes, la sesion que lo traia podia esperar sin limite.
- La auditoria y el diario de administracion se buscan enteros, no solo en lo mas reciente: por fechas, sistema,
  libreria, volumen, trabajo, data set (con un * al final) y suceso, y el diario por persona, metodo, estado y si se
  rechazo; por paginas y en los dos ordenes.  Pueden buscar varias personas a la vez.
- La auditoria, el diario de administracion y los volumenes se descargan en CSV, para una hoja de calculo, o en JSON
  por linea, con los mismos filtros.  Cada descarga queda en el diario con quien la pidio, los filtros y cuantas
  filas.  En el CSV, lo que una hoja tomaria por una formula va protegido.
- Nueva herramienta tools/etape_journals.py: comprime y sella, solo cuando se le pide, los meses antiguos de los dos
  diarios, sin perder la comprobacion de la cadena.  No borra nada si no se le dice, y rechaza un mes que no esta bien
  sin tocarlo.
- Nueva clave journal_reads: que mirar la auditoria o el diario quede tambien anotado.  Apagada por defecto.
- Una busqueda por fechas encuentra tambien lo que se escribio mientras el reloj del servidor estaba mal.
- Con miles de volumenes sustituidos en una libreria, el servidor ya no lee enteros sus diarios de ordenes cada
  minuto.
- El servidor MCP busca en la auditoria tambien por data set y por libreria, y dice los meses que no pudo mirar.
- Una contrasena que pone otra persona (un usuario nuevo o una restablecida) se cambia en la primera entrada: la web
  la pide y el servidor no deja hacer otra cosa hasta entonces.
- Reglas de las contrasenas: el minimo se puede subir desde 12, no se admiten el nombre del usuario (tampoco con
  palabras obvias) ni las mas obvias, y pueden caducar si se pide (apagado por defecto).
- Los intentos fallidos de uno ya no cierran la entrada a los demas que llegan de la misma direccion (un tunel, un
  proxy, un contenedor), y Desbloquear quita todos los bloqueos.  Muchos intentos a la vez tampoco dejan sin API a los
  demas, y el limite de 5 por usuario y direccion vale tambien si se piden a la vez.
- Si falta el fichero de usuarios, un servidor que los tenia ya no vuelve solo a la clave unica: no entra nadie, lo
  dice una alerta y la guia explica como volver, sin reiniciar.  Lo mismo si el fichero esta danado, y tambien con la
  API abierta a otras maquinas.  Las cintas siguen.
- La clave unica se puede prohibir del todo con "security": {"single_key": false}.
- Cambiar la clave de una herramienta sin cortes: la vieja y la nueva valen a la vez unas horas, se ve el ultimo uso
  de cada una y se puede revocar una sola.  El token de las metricas se cambia sin reiniciar.
- Restablecer una contrasena con tools/etape_users.py acaba tambien las claves de API que el usuario se habia hecho.
- Dos alertas nuevas: se estan probando contrasenas, tambien si es despacio, y faltan los usuarios de la API o su
  fichero no se puede leer.
- Un z/OS mal configurado que intenta conectar sin parar ya no llena el log: dos lineas por minuto como mucho, la
  primera entera y la cuenta de las demas.
- Aviso al arrancar si un sistema z/OS puede llegar desde cualquier direccion, y una opcion que exige decirlas.
- Las herramientas no mandan su clave por http a otra maquina ni siguen una redireccion.  Las ordenes de un nodo de
  alta disponibilidad se dan en su misma maquina: --host solo toma una direccion del loopback.
- La consulta de la auditoria desde una hora incluye los registros de ese mismo segundo, y admite tambien un hasta.
- Para volver a la 0.1.8 o a una anterior, quitar antes las claves y las opciones nuevas (guia de instalacion, 7.3); los
  usuarios valen como estan,
  y una contrasena cambiada alli cuenta como cambiada al subir otra vez.
- El certificado de la web y de la API se renueva sin reiniciar el servidor: se copian los ficheros nuevos sobre los
  mismos y las conexiones siguientes lo usan.  Uno que no vale no sustituye al que esta en servicio.  Lo mismo con los
  certificados entre los nodos de alta disponibilidad.
- Alertas nuevas: un certificado que caduca (30 y 7 dias antes), uno nuevo que no se puede usar (tambien si por el no
  arranco la API), DFSMSrmm que rechaza las ordenes de un volumen durante media hora, un par de nodos sin ninguno en
  espera, y el reloj de z/OS a mas de 2 minutos del reloj del servidor.
- Latido opcional (`heartbeat_minutes`): un mensaje periodico a cada destino de las alertas, para que el monitor de la
  instalacion note que el servidor ha muerto.
- Metricas nuevas: `etape_certificate_end_timestamp_seconds` y `etape_system_clock_difference_seconds`.
  `GET /api/v1/status` dice hasta cuando vale cada certificado.
- La herramienta que hace los certificados de los nodos da a cada autoridad un nombre propio: con el mismo nombre no
  se podia cambiar la autoridad de los nodos sin cortar la linea entre ellos.
- Una clave privada con contrasena se rechaza con su motivo: antes el servidor la pedia por el terminal y se quedaba
  esperando al arrancar.
- En el ejemplo de Prometheus se quitan las reglas `EtapeRmmRefused` y `EtapeNoStandbyNode`: ahora son alertas del
  servidor.
- El repaso periodico de las imagenes respeta su velocidad tambien dentro de una imagen grande.  Deja la que lee en
  cuanto el servidor para, el nodo entrega su turno, o un montaje u otra orden necesita la cinta.
- Un error de disco ya no detiene el repaso: una imagen o un diario que no se lee deja fuera solo a su volumen, el log
  lo dice una vez y se vuelve a probar en cada vuelta; las demas cintas y librerias siguen.
- Como va el repaso de cada libreria se ve en la API (`image_scrub`) y en las metricas, y una alerta nueva,
  `image.late`, avisa cuando va con retraso.
- La instalacion guiada pregunta por el repaso periodico, por los dias que se guarda lo que esta en cuarentena y por
  un destino para los avisos.  Los ficheros de respuestas anteriores siguen sirviendo.
- Anadir datos a una cinta cuya copia no cabe en el disco se rechaza antes de empezar: el trabajo acaba con error de
  escritura, la cinta queda como estaba y libre, y no queda ninguna copia a medias que llene el disco.
- Nuevo valor opcional `disk_space.refuse_scratch_percent`: a partir de ese porcentaje de uso, la libreria no acepta
  montajes scratch nuevos (los trabajos en marcha y las cintas con nombre siguen), con la alerta `scratch.refused` y
  su metrica.  Apagado si no se configura.
- Web: los filtros y la pagina de los volumenes, las unidades, la auditoria y los cambios estan en la direccion del
  navegador.  Al volver atras siguen puestos, y se puede enviar el enlace a otro usuario.
- Web: la auditoria y los cambios se pueden pedir desde un dia hasta otro.  Si por el limite elegido pueden faltar los
  mas antiguos de esos dias, un aviso lo dice y explica como verlos.
- Web: con varios sistemas z/OS, la auditoria dice de que sistema es cada registro y se puede filtrar por el.  Tambien
  se pueden filtrar los montajes que el servidor rechazo.
- Web: "Que significa cada estado", encima de cada lista con estados.  Las unidades se distinguen tambien por su
  borde, no solo por el color.
- Corregido: con varios sistemas z/OS, la web decia "Conectado" aunque solo lo estuviera uno.  Ahora dice cuantos lo
  estan y nombra los que faltan.
- Corregido: el filtro por estado de los volumenes podia seguir puesto sin verse.
- Corregido: la auditoria se consultaba una vez por cada tecla, y el filtro por prefijo aceptaba caracteres que el
  servidor rechaza.
- Corregido: una direccion mal escrita podia dejar la web en blanco.
- Corregido: la fecha de un volumen retenido ("Desde") volvia a empezar en cada arranque del servidor.
- Corregido: `python_server/per_drive_audit.py verify` decia "chain OK" de una carpeta sin auditoria.  Ahora lo dice y
  acaba con 2.

**Documentacion**

- Guia de instalacion, seccion 8, nueva: que hay que copiar, la copia con una instantanea del disco, la restauracion
  paso a paso, que mirar despues en z/OS y en RMM, que hacer si se pierde el disco entero y cada cuanto probar una
  restauracion.
- Corregido en las guias: la lista de lo que hay que copiar no nombraba el fichero de claves de las metricas
  (`token_file`) ni los de las alertas (`secrets_file` y `ca_file`).
- Guia de administracion: los pasos para pasar a TLS y para volver atras, con sus reinicios planificados; que hace un
  fallo de TLS con dos direcciones (`SERVERIP2`); y los valores por defecto de TLS 1.2 y 1.3 en z/OS 3.1 y 3.2,
  corregidos.

**Limites conocidos**

- TLS entre z/OS y el servidor se ha probado con programas, no con el AT-TLS de un z/OS, y todavia no vale para un par
  de nodos de alta disponibilidad.
- El informe de uso empieza con esta version: los montajes de antes no estan en el.

### 0.1.8 (31 de diciembre de 2026, no publicada)

El servidor dice cuando necesita a alguien, y da sus numeros a un programa de supervision.  Un
NAS apagado cuando arranca ya no deja sin servicio a todas las librerias.

**Parte de z/OS**

- **La auditoria ya no pierde registros cuando las unidades de la configuracion cambian de orden.**  Con las mismas
  unidades en otro orden en `UNITS=`, y sin IPL en medio, parte de los trabajos no dejaban registro y se avisaba de huecos
  que no eran, hasta el siguiente IPL o cambio de unidades.  Ningun dato, montaje ni unidad quedo afectado.  El
  primer ACTIVATE lo arregla.
- **Lo que la auditoria aun no habia mandado se conserva al cambiar las unidades.**  Antes, los ultimos registros antes
  del DEACTIVATE, o los de un rato sin servidor, se podian perder sin que nada lo dijera.
- **ETAPE avisa si no tiene memoria para la auditoria** (`ETAP759W`, nuevo), en vez de dejarla fuera sin decirlo.
- **El primer ACTIVATE toma 1 MB de ECSA** para el anillo de la auditoria, hasta el IPL; tambien cada cambio de unidades o
  de su orden, como ya hacia un cambio de unidades.
- **No hay que recargar ninguna salida:** `IFG019VM`, `ETAPUX20`, `ETAPSCRD`, `SCRDELTA` y `SCRFULL` son los de la
  0.1.7.

**Servidor de cintas y web**

- **Alertas.**  El servidor dice lo que necesita a alguien: una carpeta que no contesta, un disco o las scratch que se
  acaban, un volumen retenido, un z/OS que perdio la conexion, la auditoria que no se puede escribir, una copia que
  falta en la nube y otras, diecinueve en total.  Cada una empieza, cambia y acaba sola.  Estan en la pagina nueva
  Alertas de la web, en su cabecera y en el Resumen, en la API y en el log, sin configurar nada.
- **Las alertas se pueden enviar** a cuatro destinos como mucho: un webhook (un chat o un programa, con firma si se
  quiere) o un syslog.  Lo que no se puede entregar espera y se intenta otra vez, tambien tras un reinicio.  Desde la
  web se puede enviar una prueba.
- **Metricas para Prometheus**, en `/metrics`: montajes, sesiones, bytes, tiempos, disco, scratch, volumenes retenidos y
  alertas, sin el nombre de ningun volumen ni trabajo.  Tienen un token propio, que no abre nada mas.  En
  `deploy/monitoring/` hay un ejemplo para Prometheus, unas reglas y un tablero de Grafana.
- **Nuevo en la configuracion**, las dos opcionales: `metrics` y `alerts`.  Opcion nueva del servidor:
  `--instance-name`, como se llama en todo lo anterior.
- **La carpeta de red de una libreria puede faltar cuando arranca el servidor.**  Las demas se sirven, y esa entra sola
  cuando su carpeta vuelve, sin reiniciar nada (en Docker, con un `docker restart` una vez montada).  Mientras, un
  trabajo que pide una de sus cintas espera (`ETAP633I`, `ETAP634I`) y se puede cancelar; uno que pide una cinta scratch
  suya acaba con error; y una cinta que RMM devuelve a scratch sigue privada hasta `SCRDELTA` o `SCRFULL`.  La web, la
  API, el log, una alerta (`library.missing`) y una metrica dicen cual falta y por que.  Sus volumenes retenidos, y lo
  que tiene en la nube, no se saben hasta que vuelve: la web lo dice, y la API la nombra en `libraries_missing`.  Antes,
  el servidor no arrancaba hasta que estaban todas las carpetas.  Vale para las librerias con `"storage": "network"`,
  menos la primera, que tiene los usuarios y la auditoria: poner esa en un disco local.  Con `ha` tienen que estar
  todas, como antes.
- **Con una libreria en un NAS, en Linux:** cambiar las lineas del servicio, o sigue esperando al NAS antes de arrancar
  (guia de administracion, 4.3.2).  En Docker, quitar las lineas que hacian esperar a Docker (`INSTALL.md`, 5.2).
- **Una libreria nueva en un NAS necesita una carpeta `etape-state` dentro de la suya**, por la que el servidor sabe que
  el disco esta ahi.  La crean la web, la API y el instalador.  Una libreria que ya funcionaba la tiene.
- **Volver a la 0.1.7 o a una anterior:** quitar antes `metrics` y `alerts` de la configuracion, o ese servidor no
  arranca.  Tampoco arranca mientras falta la carpeta de una libreria.
- **Una carpeta que no contesta ya no esconde el espacio en disco de las demas.**  Su libreria dice `unknown`, y desde
  cuando; las demas se siguen mirando.  Antes, todas se quedaban como estaban.
- **Un error pasajero de la carpeta de una libreria al arrancar ya no pierde que volumenes son scratch.**  El servidor
  acaba con codigo 1 y el servicio lo intenta otra vez, como con el resto de la carpeta (o solo esa libreria queda sin
  servicio hasta que se pueda leer, si es de las que pueden faltar).  Antes arrancaba sin ellos, y
  el primer aviso escribia el fichero otra vez solo con ese volumen.  Un fichero danado se guarda al lado antes de
  escribir uno nuevo.
- **Una vuelta a scratch que llega sin la sesion de control** se aplica tambien si el volumen es de otra libreria del
  mismo z/OS.  Antes se daba por contestada y el volumen seguia privado hasta `SCRFULL`.
- **"Montados" cuenta solo lo que z/OS tiene montado.**  Antes se podia contar tambien un volumen retenido.
- **Lo que se puede hacer con un volumen retenido lo dice el servidor** (`remedies`, en la API), segun lo mismo que mira
  cuando se le pide, y la web ensena esos botones.  Antes la web lo calculaba por su cuenta y podia ofrecer algo que el
  servidor rechazaba.
- **La pagina de los volumenes retenidos contesta con cientos de ellos,** tambien desde una carpeta lenta, como tras un
  servidor que muere con muchas unidades escribiendo.  Antes podia decir de todos que su estado no se podia leer.
- **Un volumen que se devuelve a scratch desde la web tiene que estar como se enseno:** si un trabajo escribio en el
  entre tanto, no se hace nada y la web lo dice.  Para eso, en una libreria stand-alone la fecha de un volumen es la del
  ultimo montaje que escribio en el.  Antes, un volumen privado conservaba la del primero.
- **El diario de administracion dice con que clave de API se pidio un cambio:** su nombre y su `id`, nunca la clave.
- **La API tiene una descripcion para programas** (OpenAPI 3.1), en el fichero `docs/etape-openapi.json`: cada peticion,
  con lo que toma, lo que contesta y el permiso que pide.  El servidor tambien la contesta (guia de administracion,
  7.7).
- **Un servidor MCP, para un asistente de IA** (`tools/etape_mcp.py`, opcional).  El asistente puede mirar el servidor de
  cintas y, solo si se arranca para ello y una persona confirma cada vez, pedir lo que un operador pide en la web.  Es un
  programa aparte, en el PC de quien usa el asistente, que solo llama a la API con la clave de un usuario.  Lo que lee va
  al proveedor del modelo del asistente.  Como ponerlo en marcha, y de que no protege: guia de administracion, 7.8.
- **En la API,** un cambio de contrasena o una clave nueva que se rechazan por demasiados intentos dicen cuando probar
  otra vez (`Retry-After`), como el inicio de sesion; y las horas de un drenaje de un nodo van en UTC, como las demas.
- **Con alta disponibilidad,** la pagina del nodo contesta tambien mientras el almacen compartido no lo hace, y un nodo al que se
  le dice que pare siempre para: antes, si la orden llegaba en mal momento, podia quedarse.
- **Una carpeta que falla un momento al arrancar** ya no cuesta el resultado del repaso de imagenes ni los servidores
  registrados.  Antes se tomaban por vacios y se escribia encima.
- **En Windows, un fichero que otro programa tiene cogido al arrancar** (un antivirus, una copia) hace que el servicio lo
  intente otra vez.  Antes el servidor acababa del todo, como si no tuviera permiso.

**Documentacion**

- Guia de administracion: metricas (8.2), alertas (8.3), todas las peticiones de la API con su permiso (7.7) y el
  servidor MCP (7.8); las opciones de un nodo y la clave `ha`, en 4.1 y 4.2.
- Que hacer cuando falta la carpeta de una libreria (guia de administracion, 4.3.2, y guia de la web, 5), y como montar
  un NAS que vuelve mas tarde que la maquina (4.3.2, e `INSTALL.md`, 5.1 y 5.2).
- Guia de la web: la pagina Alertas.

**Limites conocidos**

- Un servidor muerto no avisa a nadie: eso hay que mirarlo desde fuera.  Las metricas, las reglas, el tablero y los
  destinos no se han probado con un Prometheus, un Grafana, un chat ni un recolector de verdad.
- El arranque sin la carpeta de una libreria esta probado con carpetas simuladas y con trabajos en z/OS.  Todavia no con
  un NAS de verdad que se monta despues de arrancar el servicio o el contenedor.
- El servidor MCP esta probado con los mensajes del protocolo y en nuestro laboratorio.  No se promete ningun cliente en
  particular.

### 0.1.7 (30 de diciembre de 2026, no publicada)

Defectos vistos al revisar la 0.1.6 y corregidos, todos en la parte de z/OS.  Ninguno se
vio en el trabajo normal, que no cambia.

**Parte de z/OS**

- **Un fallo dentro de la salida OCE ya no la quita.**  Antes, un abend en el `IFG019VM` de ETAPE (por ejemplo, sin
  memoria en el espacio del trabajo) hacia que z/OS quitara la salida: ese trabajo acababa bien con sus datos sin
  confirmar, y tambien el CLOSE de salida de todos los que venian despues.  Ahora la salida sigue; el trabajo cuyos datos
  corrian peligro acaba con U0326 y `ETAP753E` o `ETAP754E` (nuevos), y los demas no lo notan.
- **ETAPE avisa cuando una de sus tres salidas OCE falta o esta inactiva** (`ETAP755E`, nuevo, en 10 segundos y cada
  minuto despues) y cuando vuelve a su sitio (`ETAP756I`, nuevo).  Un ACTIVATE rechazado dice que salida es y que le
  pasa (`ETAP757E`, nuevo).  Que hacer, en la guia de administracion, 9.8, y con un ACTIVATE rechazado, en
  `INSTALL.md`, 6.1 (`ETAP104E`).
- **Un CLOSE de salida justo cuando muere la STC** ya no acaba la salida en abend (S602).
- **Tras cancelar un trabajo en un CLOSE de salida,** la unidad ya no rechaza el CLOSE de los trabajos que vienen
  despues (U0326).
- **Un CLOSE de salida justo despues de otro en la misma unidad** ya no puede quedarse esperando hasta un CANCEL o un
  DEACTIVATE porque el final del anterior borro su peticion.  No hace falta que se cancele ningun trabajo.
- **`SCRDELTA` y `SCRFULL` acaban RC 0 solo cuando el servidor ha contestado todos los avisos.**  Antes, tambien si
  ETAPE se paraba a mitad.  Ahora, `ETAP758W` (nuevo) y RC 8: lanzar el trabajo otra vez.
- **El primer ACTIVATE toma unos 13 KB de ECSA fija** para la copia del `IFG019VM` nuevo,
  una vez; la anterior queda hasta el IPL.  El nucleo de canal y el bloque de paso son
  los de la 0.1.6.
- **Cambia la salida OCE `IFG019VM`: recargar sus tres salidas.**  Cambia `ETAPSCRD`, que va
  en la misma biblioteca; `ETAPUX20`, no, y `SCRDELTA` y `SCRFULL`, solo en un comentario.

**Servidor de cintas y web**

- El mismo codigo que la 0.1.6, con el numero nuevo: el driver y el servidor van siempre
  juntos.

**Documentacion**

- Guia de administracion: que hacer cuando ETAPE dice que una salida OCE falta o esta
  inactiva (9.8).
- Instalacion: como volver a activar una salida que esta inactiva (6.1).

**Limites conocidos**

- Los de la 0.1.6.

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
