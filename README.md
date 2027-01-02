# Emuframe Tape Server (ETAPE)

Virtual tape library for IBM z/OS 3.1 and 3.2.  ETAPE presents to z/OS
IBM 3480, 3490E and 3590 tape units, in SMS or stand-alone libraries, and
keeps the cartridges as files on a server outside the mainframe, which it
talks to over TCP/IP.  The jobs do not change: BSAM, QSAM, EXCP,
DFSMSdss, DFSMShsm and the usual utilities write and read as with a real
library, with DFSMSrmm and OAM.

> **Important notice.**  ETAPE is a **laboratory project, for research and
> learning**, made with artificial intelligence tools.  **It is not an
> enterprise-grade product or a commercial product**: for production
> environments we recommend the specialized companies that offer similar
> products, with support provided by professionals.  It is provided **AS
> IS and without support of any kind**, and Emuframe **is not
> responsible** for any malfunction or its consequences: whoever uses it
> does so at their own risk.  It has been tested only in a laboratory (IBM
> Z Development and Test Environment), on z/OS 3.1 and 3.2; depending on
> the maintenance level (RSU or PTFs) it may behave differently.  Each
> version is valid until the date stated in its release.  The full terms
> are in [`LICENSE`](LICENSE).

Espanol: [`README.es.md`](README.es.md).

## What it does today

- Up to **256 units** at a time in up to 8 ranges, each one a library
  (SMS MTL, with RMM and OAM) or a stand-alone group (the server is the
  catalog).  Tested with 256 units of each type and mixed.
- **3480** (MEDIA1), **3490E** (MEDIA1 and MEDIA2) and **3590** (MEDIA3
  and MEDIA4).
- **Mounts like a real library**: specific and scratch (from the RMM
  pools or from the server), a mount request is never lost, a REWIND
  UNLOAD always unloads.
- **Recovery without IPL**: a job stuck on a unit is ended (CANCEL,
  `F ETAPESRV,FAIL,UNIT=`) and the unit serves again; if the STC falls,
  the next one reclaims the previous one.
- **Integrity**: each z/OS synchronization is a durable commit in the
  server; a write cut short is never repeated blindly: the volume is
  retained and the operator decides.  Optional compression on z/OS
  (DFLTCC).
- **Where the tapes are kept**: a local disk or a network folder (NAS), and
  behind either of them, if wanted, a copy in an S3-compatible cloud.
- **Audit trail**: for each file opened and closed, the job, JOBID, step,
  DSN and volume, in a journal chained with SHA-256.
- **Administration**: API and web (Spanish and English) with users, five
  roles and a change log; the API validates each operation.
- **Monitoring**: alerts on the web, by webhook or by syslog, and metrics for
  Prometheus.

## Pieces

```
 z/OS 3.1/3.2                                   tape server
 +-------------------------------+   TCP/IP    +--------------------------+
 | ETAPESRV (STC): the units,    | <---------> | per_drive_server.py      |
 |   the mounts, the channel     |   ETP2,     |   VOLSER.aws images,     |
 | IFG019VM: OCE exit            |   one       |   journals, audit trail  |
 | ETAPUX20: DFSMSrmm exit       |   session   |   API + web /ui/         |
 +-------------------------------+   per unit  +--------------------------+
```

## Public beta (0.1.10)

ETAPE is a beta: not for production.  The z/OS binary only activates, by
default, on IBM Z Development and Test Environment or an equivalent
environment that z/OS identifies as machine type 1090;
`EMULATOR=NO` in ETAPECFG unlocks it at the risk of whoever uses it, not
supported in the beta.  What it does not do yet and what is not measured:
[`ETAPE_BETA_LIMITS.en.md`](ETAPE_BETA_LIMITS.en.md).  ETAPE is
not an IBM product; IBM neither supports nor endorses it.

## Download

Each published version is a GitHub release with:

- `etape-zos-0.1.10.xmit`: the z/OS part, the load library in TSO
  TRANSMIT format (the modules `ETAPESRV`, `IFG019VM`, `ETAPUX20` and
  `ETAPSCRD`);
- the tape server and the web, which are also this repository;
- `SHA256SUMS` and a provenance attestation per file.

How to check the download and how to install: [`INSTALL.en.md`](INSTALL.en.md).

## Documentation

| Document | What for |
|---|---|
| [`INSTALL.en.md`](INSTALL.en.md) | Requirements, download and verification, installation on z/OS and of the server, the first job and what to do when z/OS does not connect, updating both sides together, and backup and restore; in Spanish, [`INSTALL.md`](INSTALL.md) |
| [`ETAPE_WEB_GUIDE.en.md`](ETAPE_WEB_GUIDE.en.md) | Getting started with the administration web, with screenshots; in Spanish, [`ETAPE_WEB_GUIDE.md`](ETAPE_WEB_GUIDE.md) |
| [`ETAPE_ADMIN_GUIDE.en.md`](ETAPE_ADMIN_GUIDE.en.md) | Configuration (ETAPECFG and server), commands, volumes, web and roles, audit, recovery without IPL; in Spanish, [`ETAPE_ADMIN_GUIDE.md`](ETAPE_ADMIN_GUIDE.md) |
| [`ETAPE_ZOS_INTERFACES.en.md`](ETAPE_ZOS_INTERFACES.en.md) | What ETAPE uses from z/OS (documented interfaces and those that are not), why it enters through STARTIO, its safeguards and the support statement; in Spanish, [`ETAPE_ZOS_INTERFACES.md`](ETAPE_ZOS_INTERFACES.md) |
| [`ETAPE_BETA_LIMITS.en.md`](ETAPE_BETA_LIMITS.en.md) | Known limits of the beta; in Spanish, [`ETAPE_BETA_LIMITS.md`](ETAPE_BETA_LIMITS.md) |
| [`ETAPE_MESSAGES.md`](ETAPE_MESSAGES.md) | Catalog of the ETAPnnnx messages |
| [`CHANGELOG.md`](CHANGELOG.md) | What changed in each version, published or not |
| [`SECURITY.md`](SECURITY.md) | How to report a security problem, and the supply chain |
| [`LICENSE`](LICENSE) | The beta license (the binding text); Spanish translation in [`LICENCIA.md`](LICENCIA.md) |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | No contributions are accepted in this beta phase |
| [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) | The third-party components of the web and their licenses |

## Repository

- [`python_server/`](python_server/): the tape server (only the standard library of Python
  3.11 or later).
- [`web/dist/`](web/dist/): the administration web, already built (React, TypeScript,
  Vite, IBM Carbon); the server itself serves it.
- [`tools/`](tools/): the operator tools (`etape_users.py`, `etape_standalone.py`,
  `etape_health.py`, the health probe, `etape_diag.py`, the diagnostic
  bundle, `etape_storage.py`, which tries a folder before it holds tapes,
  `etape_cloud.py`, the copies in the cloud, `etape_drain.py`, which restarts
  the server without failing a job, `etape_journals.py`, the old months of the
  journals, and `etape_backup.py`, the backup
  without stopping the server), the MCP server for an AI assistant
  (`etape_mcp.py`) and the installer (`etape_setup.py`, with `etape_zosgen.py`,
  which writes the z/OS part).
- [`docs/etape-openapi.json`](docs/etape-openapi.json): the description of the API
  (OpenAPI 3.1).
- [`docker/`](docker/): the server's container image (its `Dockerfile`).
- [`deploy/`](deploy/): the server as a service (the systemd unit and the Windows
  scheduled task), the installer's answers example and, in `deploy/monitoring/`, examples
  for Prometheus and Grafana.
- The root: the STC procedure ([`ETAPESRV_PROC.jcl`](ETAPESRV_PROC.jcl)), the sample
  configuration ([`ETAPECFG.cfg`](ETAPECFG.cfg)), the scratch jobs ([`EXPROC.jcl`](EXPROC.jcl),
  [`SCRDELTA.jcl`](SCRDELTA.jcl), [`SCRDALOC.jcl`](SCRDALOC.jcl), [`SCRFULL.jcl`](SCRFULL.jcl)) and the documentation.

The HLASM sources of the z/OS part are not published.
