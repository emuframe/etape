"""The z/OS side of an ETAPE installation, written for one installation.

Given a few answers (the high-level qualifier, the PROCLIB and PARMLIB
where the members go, the server's address and port, and the unit
ranges), this writes:

  ETAPEINS.jcl       one job: RECEIVE of the release XMIT into
                     hlq.ETAPE.LOADLIB, hlq.ETAPE.CONFIG with its
                     ETAPECFG, the ETAPESRV procedure in the PROCLIB and
                     the PROGxx member (APF and the exits) in the PARMLIB
  ETAPECFG.txt       the ETAPECFG member the job writes (to read it first)
  PROGxx.txt         the PROGxx member the job writes
  NEXT_STEPS.txt     everything else, in the installation's language: the
                     z/OS work before the job, this machine's firewall,
                     the job and the steps after it, where the messages
                     are, what to do when z/OS does not connect, the
                     first test and the web from another machine
  HCD_EXAMPLE.txt    the HCD statements of the units and their esoterics
  DEVMAP_EXAMPLE.txt the device map lines of IBM Z Development and Test
                     Environment for the units (their subchannels)
  ETAPTEST.jcl       the first test: a scratch tape written and read on
                     each range's esoteric

It has no command of its own: tools/etape_setup.py calls write() with
this object, which it builds from the installer's answers (its
zos_answers: the libraries become the ranges, "sysname" is "system" here
and "auto" is already the address):

    {"hlq": "SYS2", "proclib": "SYS2.PROCLIB", "parmlib": "SYS2.PARMLIB",
     "prog_suffix": "ET", "loadlib_volume": "",
     "server_ip": "192.0.2.10", "server_port": 3490,
     "system": "SYSA",
     "rmm_exit": false,
     "language": "en", "api_port": 3495, "ssh": "ops@192.0.2.10",
     "addresses": ["192.0.2.21"],
     "ranges": [{"units": "0D00-0D07", "drive_type": "3480",
                 "standalone": true, "esoteric": "ETAPESA",
                 "first_volume": "SA0000", "volumes": 50, "media": "CST"},
                {"units": "0800-081F", "drive_type": "3490",
                 "library": "LIB3490", "medianame": "3490",
                 "scrpool": "SG3490", "library_id": "12345"}]}

"system" is optional: the name this z/OS gives the server in its HELO
(SYSTEM= of ETAPECFG, ETAPE_ADMIN_GUIDE 3.2), the one the server's
"systems" names; without it ETAPECFG has no SYSTEM= (the SYSNAME counts).
"language" (en or es), "api_port", "ssh" (the tunnel's user@host) and
"addresses" (the z/OS addresses, for the firewall commands) are for
NEXT_STEPS.txt.  A range's "esoteric" is ETAPESA (stand-alone) or
ETAPESMS (a library of SMS) by default, then ETAPESA2, ETAPESM2...; its
"library_id" (its MTL's), "first_volume", "volumes" and "media" fill in
the examples (without them, a placeholder).  A library of SMS takes 32
units at most: its MTL's (IEA437I).

Every member is written with IEBGENER into lib(member): created, or
replaced if it is there.  The job is for a first installation: with an
ETAPESRV running it waits (the STC holds hlq.ETAPE.CONFIG), and RECEIVE
makes a new library (a new version goes into a new library, INSTALL.md
7).  Nothing here runs on z/OS; the jobs are read and submitted by the
user.
"""
from __future__ import annotations

import ipaddress
import re
import textwrap
from pathlib import Path

QUALIFIER = re.compile(r"[A-Z@#$][A-Z0-9@#$-]{0,7}")
MEMBER_SUFFIX = re.compile(r"[A-Z0-9@#$]{2}")
NAME8 = re.compile(r"[A-Z@#$][A-Z0-9@#$]{0,7}")
SYSTEM_NAME = re.compile(r"[A-Z0-9@#$]{1,8}")     # SYSTEM= of ETAPECFG, a digit first too
VOLSER = re.compile(r"[A-Z0-9@#$]{1,6}")
RANGE = re.compile(r"([0-9A-F]{4})-([0-9A-F]{4})")
ESOTERIC = re.compile(r"[A-Z@#$][A-Z0-9@#$]{0,7}")
LIBRARY_ID = re.compile(r"[0-9A-F]{5}")
SSH = re.compile(r"[A-Za-z0-9._-]{1,32}@[A-Za-z0-9.-]{1,253}")
SSH_MAX = 40                    # the tunnel's line fits in 71 columns
DRIVE_TYPES = ("3480", "3490", "3590")
MEDIA = {"3480": ("CST",), "3490": ("CST", "ECCST"), "3590": ("HPCT", "EHPCT")}
LANGUAGES = ("en", "es")
MTL_UNITS = 32                  # an MTL takes 32 units (IEA437I)
MAX_VOLUMES = 10000
MAX_ADDRESSES = 64              # a system's "addresses" (per_drive_config)
JCL_COLUMNS = 71
HCD_COLUMNS = 72                # column 72: the continuation mark
FIREWALL_RULE = "ETAPE-tape-server-ETP2"
NO_LIBRARY_ID = "nnnnn"
ROOT = Path(__file__).resolve().parents[1]


class AnswerError(ValueError):
    pass


def _dsname(value: str, what: str) -> str:
    name = str(value or "").strip().upper()
    parts = name.split(".")
    if not name or len(name) > 44 or not all(QUALIFIER.fullmatch(p) for p in parts):
        raise AnswerError(f"{what}: {value!r} is not a data set name")
    return name


def default_esoteric(n: int, standalone: bool) -> str:
    """The default esoteric of the n-th stand-alone range (ETAPESA,
    ETAPESA2, ...) or of the n-th range of a library of SMS (ETAPESMS,
    ETAPESM2, ...)."""
    if standalone:
        return "ETAPESA" if n == 1 else f"ETAPESA{n}"
    return "ETAPESMS" if n == 1 else f"ETAPESM{n}"


def _port(value, what: str, default: int) -> int:
    value = default if value is None else value
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        raise AnswerError(f"{what}: 1-65535")
    return value


def _addresses(value) -> list[str]:
    """The z/OS addresses or networks (IPv4), as the server's "addresses"
    takes them; normalised, each once."""
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise AnswerError("addresses: a list of IPv4 addresses or networks ([] for none)")
    if len(value) > MAX_ADDRESSES:
        raise AnswerError(f"addresses: at most {MAX_ADDRESSES}")
    out: list[str] = []
    for item in value:
        try:
            network = ipaddress.IPv4Network(item.strip(), strict=True)
        except ValueError:
            raise AnswerError(f"addresses: {item}: an IPv4 address, or a network with no "
                              "host bits") from None
        if network.prefixlen == 0 or int(network.network_address) == 0:
            raise AnswerError(f"addresses: {item}: not 0.0.0.0")
        text = str(network.network_address) if network.prefixlen == 32 else str(network)
        if text not in out:
            out.append(text)
    return out


def _range_extras(i: int, r: dict, one: dict) -> None:
    """A range's optional values of the examples: its MTL's LIBRARY-ID,
    its first volume, how many and their cartridge."""
    lid = r.get("library_id")
    if lid not in (None, ""):
        if one["standalone"]:
            raise AnswerError(f"range {i}: library_id is for a library of SMS")
        lid = str(lid).strip().upper()
        if not LIBRARY_ID.fullmatch(lid):
            raise AnswerError(f"range {i}: library_id, five hexadecimal digits")
        one["library_id"] = lid
    first = r.get("first_volume")
    if first not in (None, ""):
        first = str(first).strip().upper()
        if not VOLSER.fullmatch(first):
            raise AnswerError(f"range {i}: first_volume is not a volume serial")
        one["first_volume"] = first
    count = r.get("volumes")
    if count is not None:
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= MAX_VOLUMES:
            raise AnswerError(f"range {i}: volumes, 1 to {MAX_VOLUMES}")
        one["volumes"] = count
    media = r.get("media")
    if media not in (None, ""):
        media = str(media).strip().upper()
        if media not in MEDIA[one["drive_type"]]:
            raise AnswerError(f"range {i}: media {' or '.join(MEDIA[one['drive_type']])}")
        one["media"] = media


def check(answers: dict) -> dict:
    """The answers, checked and normalised (upper case), or AnswerError."""
    a = dict(answers)
    hlq = str(a.get("hlq", "")).strip().upper()
    if not hlq or not all(QUALIFIER.fullmatch(p) for p in hlq.split(".")) or len(hlq) > 24:
        raise AnswerError(f"hlq: {a.get('hlq')!r} is not a high-level qualifier (1-24 characters)")
    out = {"hlq": hlq,
           "proclib": _dsname(a.get("proclib"), "proclib"),
           "parmlib": _dsname(a.get("parmlib"), "parmlib")}
    suffix = str(a.get("prog_suffix", "ET")).strip().upper()
    if not MEMBER_SUFFIX.fullmatch(suffix):
        raise AnswerError("prog_suffix: two letters or digits (the xx of PROGxx)")
    out["prog_suffix"] = suffix
    volume = str(a.get("loadlib_volume") or "").strip().upper()
    if volume and not VOLSER.fullmatch(volume):
        raise AnswerError(f"loadlib_volume: {volume!r} is not a volume serial")
    out["loadlib_volume"] = volume
    try:
        ip = ipaddress.IPv4Address(str(a.get("server_ip", "")).strip())
    except ValueError as exc:
        raise AnswerError("server_ip: the IPv4 address z/OS uses to reach the server") from exc
    if int(ip) == 0:
        raise AnswerError("server_ip: not 0.0.0.0")
    out["server_ip"] = str(ip)
    out["server_port"] = _port(a.get("server_port"), "server_port", 3490)
    system = a.get("system")
    if system is not None and str(system).strip():
        name = str(system).strip().upper()
        if not SYSTEM_NAME.fullmatch(name):
            raise AnswerError("system: 1-8 of A-Z 0-9 @ # $ (the name z/OS gives the server)")
        out["system"] = name
    out["rmm_exit"] = bool(a.get("rmm_exit", False))
    language = a.get("language") or "en"
    if language not in LANGUAGES:
        raise AnswerError("language: en or es")
    out["language"] = language
    out["api_port"] = _port(a.get("api_port"), "api_port", 3495)
    ssh = a.get("ssh")
    if ssh is not None and str(ssh).strip():
        ssh = str(ssh).strip()
        if not SSH.fullmatch(ssh) or len(ssh) > SSH_MAX:
            raise AnswerError(f"ssh: user@host, {SSH_MAX} characters at most (the tunnel)")
        out["ssh"] = ssh
    out["addresses"] = _addresses(a.get("addresses"))
    ranges = a.get("ranges") or []
    if not isinstance(ranges, list) or not 1 <= len(ranges) <= 8:
        raise AnswerError("ranges: 1 to 8 unit ranges")
    seen: list[tuple[int, int]] = []
    total = 0
    out["ranges"] = []
    named: dict[str, int] = {}
    for i, r in enumerate(ranges, 1):
        units = str(r.get("units", "")).strip().upper()
        m = RANGE.fullmatch(units)
        if not m:
            raise AnswerError(f"range {i}: units LLLL-HHHH, hexadecimal")
        lo, hi = int(m.group(1), 16), int(m.group(2), 16)
        if lo == 0 or hi < lo or lo <= 0x600 <= hi:
            raise AnswerError(f"range {i}: 0001-FFFF, low <= high, never 0600")
        if any(lo <= h and l <= hi for l, h in seen):
            raise AnswerError(f"range {i}: overlaps another range")
        seen.append((lo, hi))
        total += hi - lo + 1
        drive = str(r.get("drive_type", "")).strip().upper()
        if drive.startswith("3490"):
            drive = "3490"
        if drive not in DRIVE_TYPES:
            raise AnswerError(f"range {i}: drive_type 3480, 3490 or 3590")
        one = {"units": units, "drive_type": drive, "standalone": bool(r.get("standalone"))}
        if not one["standalone"]:
            if hi - lo + 1 > MTL_UNITS:
                raise AnswerError(f"range {i}: a library (MTL) takes at most {MTL_UNITS} units "
                                  f"(IEA437I): split it into libraries of {MTL_UNITS} units")
            for key in ("library", "medianame"):
                value = str(r.get(key, "")).strip().upper()
                if not NAME8.fullmatch(value) and not (key == "medianame" and value.isdigit()):
                    raise AnswerError(f"range {i}: {key} 1-8 characters")
                one[key] = value
            pools = [p.strip().upper() for p in str(r.get("scrpool", "")).split(",") if p.strip()]
            if not 1 <= len(pools) <= 4 or not all(NAME8.fullmatch(p) for p in pools):
                raise AnswerError(f"range {i}: scrpool, 1 to 4 SMS storage groups")
            one["scrpool"] = ",".join(pools)
        esoteric = r.get("esoteric")
        if esoteric is not None and str(esoteric).strip():
            name = str(esoteric).strip().upper()
            if not ESOTERIC.fullmatch(name):
                raise AnswerError(f"range {i}: esoteric, 1-8 of A-Z 0-9 @ # $ "
                                  "(a letter or @ # $ first)")
            if name in named:
                raise AnswerError(f"range {i}: esoteric {name} is range {named[name]}'s too")
            named[name] = i
            one["esoteric"] = name
        _range_extras(i, r, one)
        out["ranges"].append(one)
    if total > 256:
        raise AnswerError("ranges: 256 units at most")
    # The defaults, past the names given: ETAPESA, ETAPESA2... by kind.
    counts = {True: 0, False: 0}
    for one in out["ranges"]:
        if "esoteric" in one:
            continue
        while True:
            counts[one["standalone"]] += 1
            name = default_esoteric(counts[one["standalone"]], one["standalone"])
            if name not in named:
                break
        named[name] = 0
        one["esoteric"] = name
    return out


def _dd(name: str, dsn: str, disp: str) -> list[str]:
    """A DD with its data set name on a continuation line (a 44-character
    name with a member fits in 71 columns)."""
    return [f"//{name:<8} DD DISP={disp},", f"//   DSN={dsn}"]


def etapecfg(a: dict) -> list[str]:
    lines = [
        "* ETAPECFG written by the ETAPE installer (etape_setup).",
        "* One KEY=VALUE a line from column 1; * is a comment.  Edit it",
        "* with ETAPESRV stopped (the STC holds it).  ETAPE_ADMIN_GUIDE 3.",
        f"SERVERIP={a['server_ip']}",
        f"SERVERPORT={a['server_port']}",
    ]
    if a.get("system"):
        lines += ["* SYSTEM: the name the server knows this z/OS by (its systems).",
                  f"SYSTEM={a['system']}"]
    for r in a["ranges"]:
        lines.append(f"UNITS={r['units']}")
        if r["standalone"]:
            lines.append("MODE=STANDALONE")
        else:
            lines += [f"LIBRARY={r['library']}", f"MEDIANAME={r['medianame']}",
                      f"SCRPOOL={r['scrpool']}"]
        lines.append(f"DRIVETYPE={r['drive_type']}")
    return lines


def progxx(a: dict) -> list[str]:
    """APF and the exits.  The DELETE of ETAPE's own module on FILESTART
    and FILEEND makes the member repeatable (an upgrade, a second SET);
    on a first installation it is not there and z/OS says so."""
    lib = f"{a['hlq']}.ETAPE.LOADLIB"
    where = f"VOLUME({a['loadlib_volume']})" if a["loadlib_volume"] else "SMS"
    lines = [
        "/* ETAPE (Emuframe Tape Server): APF and the exits.  SET PROG=xx */",
        "/* with ETAPESRV stopped; in IEASYSxx PROG= for every IPL.       */",
        "APF ADD",
        f"    DSNAME({lib}) {where}",
        "/* The three OCE tape exits: IBM's modules out, ETAPE's in.      */",
        "EXIT DELETE EXITNAME(OCE_VOLUMEMOUNT) MODNAME(IFG019VM)",
        "EXIT DELETE EXITNAME(OCE_FILESTART) MODNAME(IFG019FS)",
        "EXIT DELETE EXITNAME(OCE_FILESTART) MODNAME(IFG019VM)",
        "EXIT DELETE EXITNAME(OCE_FILEEND) MODNAME(IFG055FE)",
        "EXIT DELETE EXITNAME(OCE_FILEEND) MODNAME(IFG019VM)",
        "EXIT ADD EXITNAME(OCE_VOLUMEMOUNT) MODNAME(IFG019VM)",
        f"    DSNAME({lib})",
        "EXIT ADD EXITNAME(OCE_FILESTART) MODNAME(IFG019VM)",
        f"    DSNAME({lib})",
        "EXIT ADD EXITNAME(OCE_FILEEND) MODNAME(IFG019VM)",
        f"    DSNAME({lib})",
    ]
    if a["rmm_exit"]:
        lines += [
            "/* DFSMSrmm: ETAPE hears of each volume returned to scratch.     */",
            "EXIT DELETE EXITNAME(EDG_EXIT200) MODNAME(ETAPUX20)",
            "EXIT ADD EXITNAME(EDG_EXIT200) MODNAME(ETAPUX20)",
            f"    DSNAME({lib})",
        ]
    return lines


def proc(a: dict) -> list[str]:
    return [
        "//*********************************************************************",
        "//* ETAPESRV - ETAPE (Emuframe Tape Server) started task procedure",
        "//* Written by the ETAPE installer.  S ETAPESRV, F ETAPESRV,ACTIVATE.",
        "//* AUTOACT=YES: it gives its own ACTIVATE at each start (guide, 2.1).",
        "//* TIME=NOLIMIT stays: the STC is a UNIX process (sockets) whose CPU",
        "//* limit is the JCL's TIME= or JES2's STC class time.",
        "//*********************************************************************",
        "//ETAPESRV PROC DEBUG=NO,AUTOACT=NO",
        "//ETAPESRV EXEC PGM=ETAPESRV,REGION=0M,TIME=NOLIMIT,",
        "//   PARM='DEBUG=&DEBUG,AUTOACT=&AUTOACT'",
        *_dd("STEPLIB", f"{a['hlq']}.ETAPE.LOADLIB", "SHR"),
        *_dd("ETAPECFG", f"{a['hlq']}.ETAPE.CONFIG(ETAPECFG)", "OLD"),
        "//SYSPRINT DD SYSOUT=*",
    ]


def _jobcard(jobcard: list[str] | None, name: str, title: str) -> list[str]:
    return jobcard or [f"//{name:<8} JOB (ETAPE),'{title}',CLASS=A,MSGCLASS=X,",
                       "//             NOTIFY=&SYSUID"]


def install_job(a: dict, jobcard: list[str] | None = None) -> list[str]:
    hlq = a["hlq"]
    sfx = a["prog_suffix"]
    receive = f"  DATASET('{hlq}.ETAPE.LOADLIB')"
    if a["loadlib_volume"]:
        receive += f" VOLUME({a['loadlib_volume']})"
    card = _jobcard(jobcard, "ETAPEINS", "ETAPE INSTALL")
    lines = card + [
        "//*********************************************************************",
        "//* ETAPE (Emuframe Tape Server) installation, written by etape_setup.",
        "//* Before: the release XMIT uploaded in binary (INSTALL.md 3.2) to",
        f"//*   {hlq}.ETAPE.XMIT",
        "//* RECEIVE makes the new load library, the steps after it write:",
        f"//*   {hlq}.ETAPE.CONFIG(ETAPECFG)",
        f"//*   {a['proclib']}(ETAPESRV)",
        f"//*   {a['parmlib']}(PROG{sfx})",
        "//* (a member that is there is replaced).  Every step: RC 0.",
        "//* For a first installation.  If an ETAPESRV runs (a second run, an",
        "//* upgrade), F ETAPESRV,DEACTIVATE and P ETAPESRV BEFORE this job:",
        "//* the STC holds the configuration data set (DISP=OLD) and the job",
        "//* would wait for it.  RECEIVE makes a NEW library: a new version",
        "//* goes into a new library, the old one kept (INSTALL.md 7).",
        "//* Then (NEXT_STEPS.txt): SET PROG=" + sfx + ", S ETAPESRV,",
        "//*   F ETAPESRV,ACTIVATE.",
        "//*********************************************************************",
        "//RECEIVE  EXEC PGM=IKJEFT01",
        "//SYSTSPRT DD SYSOUT=*",
        "//SYSTSIN  DD *",
        f"  RECEIVE INDATASET('{hlq}.ETAPE.XMIT') NONAMES",
        receive,
        "/*",
        "// IF (RECEIVE.RC = 0) THEN",
        "//ALLOCCFG EXEC PGM=IEFBR14",
        "//CONFIG   DD DISP=(MOD,CATLG),UNIT=SYSALLDA,",
        "//            SPACE=(TRK,(5,5,10)),DSNTYPE=LIBRARY,",
        "//            DCB=(RECFM=FB,LRECL=80,BLKSIZE=3120),",
        f"//   DSN={hlq}.ETAPE.CONFIG",
        "//WCONFIG  EXEC PGM=IEBGENER",
        "//SYSPRINT DD SYSOUT=*",
        "//SYSIN    DD DUMMY",
        *_dd("SYSUT2", f"{hlq}.ETAPE.CONFIG(ETAPECFG)", "SHR"),
        "//SYSUT1   DD DATA,DLM=$$",
        *etapecfg(a),
        "$$",
        "//WPROC    EXEC PGM=IEBGENER",
        "//SYSPRINT DD SYSOUT=*",
        "//SYSIN    DD DUMMY",
        *_dd("SYSUT2", f"{a['proclib']}(ETAPESRV)", "SHR"),
        "//SYSUT1   DD DATA,DLM=$$",
        *proc(a),
        "$$",
        "//WPROGXX  EXEC PGM=IEBGENER",
        "//SYSPRINT DD SYSOUT=*",
        "//SYSIN    DD DUMMY",
        *_dd("SYSUT2", f"{a['parmlib']}(PROG{sfx})", "SHR"),
        "//SYSUT1   DD DATA,DLM=$$",
        *progxx(a),
        "$$",
        "// ENDIF",
    ]
    for n, line in enumerate(lines, 1):
        if len(line) > JCL_COLUMNS:
            raise AnswerError(f"job line {n} longer than {JCL_COLUMNS} columns: {line}")
    return lines


# -- the examples: HCD, the device map, the first test -----------------------------

def _units(r: dict):
    """(device number, k) of each unit of a range, k from 0."""
    lo, hi = (int(x, 16) for x in r["units"].split("-"))
    for k in range(hi - lo + 1):
        yield f"{lo + k:04X}", k


def _statement(head: str, operands: list[str]) -> list[str]:
    """One HCD statement: continued after a comma with * in column 72,
    the next line from column 16 (HCD User's Guide, the statements of an
    I/O configuration data set)."""
    lines, cur = [], f"         {head} "
    for i, op in enumerate(operands):
        piece = op + ("," if i < len(operands) - 1 else "")
        if len(cur) + len(piece) > HCD_COLUMNS - 1 and cur.strip() != head:
            lines.append(cur)
            cur = " " * 15
        cur += piece
    lines.append(cur)
    return [line if n == len(lines) - 1 else line.ljust(HCD_COLUMNS - 1) + "*"
            for n, line in enumerate(lines)]


def _kind(r: dict) -> str:
    if r["standalone"]:
        return "stand-alone"
    return f"MTL LIBRARY-ID {r.get('library_id', NO_LIBRARY_ID)}"


def hcd_example(a: dict) -> list[str]:
    """The I/O configuration statements of the units for HCD, in the
    shape of the units ETAPE is tested on: one control unit per unit with
    PATH=**, OFFLINE at IPL, DYNAMIC=YES, LOCANY=YES; FEATURE=COMPACT on
    a 3480 or 3490; in a library of SMS, the unit in its MTL.  Three
    inputs of HCD, migrated one after the other as they were tested: the
    control units and the units by a switch migration, their z/OS
    parameters by a partial OS migration, and the esoterics by another
    one, their units given again before them (in a partial migration the
    units of an esoteric are set one by one, with the parameters given)."""
    lines = [
        "* ETAPE: the I/O configuration statements of its units for HCD,",
        "* written by the ETAPE installer (z/OS 3.1 HCD User's Guide,",
        "* \"Changing I/O configurations by editing data sets\"), or the",
        "* same values in the HCD dialog:",
    ]
    for r in a["ranges"]:
        lines.append(f"*   {r['units']}  {r['drive_type']}  {_kind(r):<22} "
                     f"esoteric {r['esoteric']}")
    lines += [
        "* Each unit has a control unit of its own.  PATH=** is a control",
        "* unit connected to no channel path: the subchannel of each unit",
        "* comes from the device map of IBM Z Development and Test Environment",
        "* (DEVMAP_EXAMPLE.txt).",
        "* Three parts, three inputs of HCD, never one: each part in a data",
        "* set of its own (80-byte records), migrated into a work IODF in",
        "* this order with the HCD batch utility, CBDMGHCP (HCDIN that data",
        "* set; HCDPROF with SHOW_CONFIG_ALL = YES), each one only when the",
        "* one before ends with return code 0 or 4:",
        "*   part 1  PARM='MIGR,S,*'          the control units and the units",
        "*   part 2  PARM='MIGR,OP,osid,MVS'  their z/OS parameters",
        "*   part 3  PARM='MIGR,OP,osid,MVS'  the esoterics",
        "* osid: the OS configuration of the IODF.  Part 1 is a switch",
        "* migration, as HCD exports control units on no processor; parts 2",
        "* and 3 are partial migrations of OS configuration statements.  In",
        "* such a migration the units of an esoteric are set one by one, so",
        "* part 3 gives each unit again, with all its parameters, before the",
        "* esoterics.  After an error HCD leaves the IODF as it was",
        "* (CBDA516I; the log of each step is its HCDPRINT).  Then a",
        "* production IODF and an IPL with it.",
    ]
    if any(not r["standalone"] for r in a["ranges"]):
        lines += ["* In a library of SMS each unit is in an MTL, with the MTL's",
                  "* LIBRARY-ID and its own LIBPORT-ID, 01 to 32 (IEA437I)."]
        if any(not r["standalone"] and "library_id" not in r for r in a["ranges"]):
            lines.append(f"* {NO_LIBRARY_ID}: the LIBRARY-ID of the MTL, 5 hexadecimal digits.")
    lines += ["*", "* Part 1: the control units and the units (PARM='MIGR,S,*')", "*"]
    for r in a["ranges"]:
        for dev, _ in _units(r):
            lines += _statement("CNTLUNIT", [f"CUNUMBR={dev}", "PATH=**",
                                             f"UNIT={r['drive_type']}"])
    for r in a["ranges"]:
        for dev, _ in _units(r):
            lines += _statement("IODEVICE", [f"ADDRESS=({dev},1)", f"CUNUMBR=({dev})",
                                             f"UNIT={r['drive_type']}"])
    lines += ["*", "* Part 2: their z/OS parameters (PARM='MIGR,OP,osid,MVS')", "*"]
    units: list[str] = []
    for r in a["ranges"]:
        for dev, k in _units(r):
            ops = [f"ADDRESS=({dev},1)", f"UNIT={r['drive_type']}"]
            if r["drive_type"] in ("3480", "3490"):
                ops.append("FEATURE=COMPACT")
            ops += ["OFFLINE=YES", "DYNAMIC=YES", "LOCANY=YES"]
            if r["standalone"]:
                ops += ["USERPRM=((LIBRARY,NO)", "(AUTOSWITCH,NO))"]
            else:
                ops += ["USERPRM=((LIBRARY,NO)", "(AUTOSWITCH,NO)",
                        f"(LIBRARY-ID,{r.get('library_id', NO_LIBRARY_ID)})",
                        f"(LIBPORT-ID,{k + 1:02d})", "(MTL,YES))"]
            ops.append(f"CUNUMBR={dev}")
            units += _statement("IODEVICE", ops)
    lines += units
    lines += ["*", "* Part 3: the esoterics (PARM='MIGR,OP,osid,MVS'): the units again,",
              "* as in part 2, then the esoterics, the UNIT= of the jobs.  If the",
              "* esoterics of the IODF have tokens, add TOKEN= with a free one.", "*"]
    lines += units
    for r in a["ranges"]:
        first, last = r["units"].split("-")
        count = int(last, 16) - int(first, 16) + 1
        lines += _statement("UNITNAME", [f"NAME={r['esoteric']}", f"UNIT=(({first},{count}))"])
    return lines


def devmap_example(a: dict) -> list[str]:
    """The device map lines of IBM Z Development and Test Environment for
    the units: one block per range, its path XX for the operator to
    choose (NEXT_STEPS.txt)."""
    lines: list[str] = []
    for r in a["ranges"]:
        first = r["units"].split("-")[0]
        lines += ["[manager]", f"name awstape {first} --path=XX"]
        lines += [f"device {dev} {r['drive_type']} {r['drive_type']}" for dev, _ in _units(r)]
        lines.append("")
    return lines


def _jcl(head: str, groups: list[list[str]]) -> list[str]:
    """A JCL statement, its operand groups one a line, continued from
    column 15; a group that does not fit in 71 columns goes an operand a
    line."""
    lines: list[str] = []
    flat = [op for group in groups for op in group]
    done = 0
    for n, group in enumerate(groups):
        start = head if n == 0 else "//            "
        pieces = [op + ("," if done + k < len(flat) - 1 else "") for k, op in enumerate(group)]
        done += len(group)
        if len(start + "".join(pieces)) <= JCL_COLUMNS:
            lines.append(start + "".join(pieces))
            continue
        for k, piece in enumerate(pieces):
            lines.append((start if k == 0 else "//            ") + piece)
    return lines


def first_test_job(a: dict, jobcard: list[str] | None = None) -> list[str]:
    """ETAPTEST: for each range, the data set of the run before
    uncataloged, three records written on a scratch tape with UNIT= its
    esoteric, and read back."""
    hlq = a["hlq"]
    lines = _jobcard(jobcard, "ETAPTEST", "ETAPE TEST") + [
        "//*********************************************************************",
        "//* ETAPE: the first test, written by the ETAPE installer.  For each",
        "//* range it writes and reads one scratch tape with UNIT= its",
        "//* esoteric (no STORCLAS): every step RC 0.  Change the data set",
        "//* names to ones you may create.  CLEANn uncatalogs the data set of",
        "//* the run before; in a stand-alone library its tape keeps the data",
        "//* until it is returned to scratch in the web.",
    ]
    for n, r in enumerate(a["ranges"], 1):
        lines.append(f"//*   {hlq}.ETAPE.TEST{n} on {r['esoteric']} ({r['units']})")
    lines.append("//*********************************************************************")
    for n, r in enumerate(a["ranges"], 1):
        dsn = f"DSN={hlq}.ETAPE.TEST{n}"
        unit = f"UNIT={r['esoteric']}"
        lines += [
            f"//CLEAN{n}   EXEC PGM=IDCAMS",
            "//SYSPRINT DD SYSOUT=*",
            "//SYSIN    DD *",
            f"  DELETE {hlq}.ETAPE.TEST{n} NOSCRATCH",
            "  SET MAXCC = 0",
            "/*",
            f"//WRITE{n}   EXEC PGM=IEBGENER",
            "//SYSPRINT DD SYSOUT=*",
            "//SYSIN    DD DUMMY",
            "//SYSUT1   DD *",
            *[f"ETAPE TEST RECORD {k}" for k in (1, 2, 3)],
            "/*",
            *_jcl("//SYSUT2   DD ", [[dsn, "DISP=(NEW,CATLG,DELETE)"], [unit, "LABEL=(1,SL)"],
                                     ["DCB=(RECFM=FB,LRECL=80,BLKSIZE=8000)"]]),
            f"//READ{n}    EXEC PGM=IEBGENER,COND=(0,NE)",
            "//SYSPRINT DD SYSOUT=*",
            "//SYSIN    DD DUMMY",
            *_jcl("//SYSUT1   DD ", [[dsn, "DISP=OLD", unit]]),
            "//SYSUT2   DD SYSOUT=*",
        ]
    return lines


# -- NEXT_STEPS, in the installation's language -----------------------------------

# Spanish without accents (ASCII), as every z/OS file.  {..} are filled in.
WORDS = {
    "en": {
        "head": "ETAPE on z/OS: the job ETAPEINS, then the steps after it",
        "intro": "Written by the ETAPE installer for this installation.  INSTALL.md is "
                 "the installation guide (in English, INSTALL.en.md).  The files of this "
                 "folder are ASCII: send them to z/OS in text mode.",
        "a": "A. BEFORE THE JOB (once; the longest step: start it on the first day)",
        "a_iodf": "1. The units in the IODF: HCD_EXAMPLE.txt has their HCD statements, "
                  "each unit with a control unit of its own, OFFLINE at IPL, and an "
                  "esoteric for each range (the UNIT= of the jobs), in three parts that "
                  "HCD migrates one after the other, each from a data set of its own "
                  "(its first lines say how):",
        "a_devmap": "2. In IBM Z Development and Test Environment, also its device map: "
                    "DEVMAP_EXAMPLE.txt has one block for each range.  Put in its XX a "
                    "CHPID of its own, free in that device map, a different one in each "
                    "block.  The map is read when the environment starts.",
        "a_ipl": "3. New units usually need an IPL with the new IODF (in IBM Z "
                 "Development and Test Environment, a restart of the environment with "
                 "the new device map).",
        "a_sa": "{n}. The stand-alone units {units} (no SMS library, OAM or DFSMSrmm: "
                "the server is the catalog of their volumes):",
        "a_sa_acs": "- the SMS ACS routines (the STORCLAS one) leave the esoteric "
                    "{esoteric}, and every VOL=REF to a data set that SMS does not "
                    "manage, without a storage class; then translate, validate and "
                    "activate the SMS configuration;",
        "a_sa_rmm": "- with DFSMSrmm, it ignores their volumes: in EDGRMMxx",
        "a_sa_rmm2": "and F DFRMM,M=xx (xx: that member).",
        "a_lib": "{n}. The library {lib}, units {units} (SMS, OAM and DFSMSrmm):",
        "a_lib_mtl": "- in HCD its units are in an MTL with LIBRARY-ID {lid} "
                     "(HCD_EXAMPLE.txt);",
        "a_lib_ismf": "- in ISMF the tape library {lib} with that LIBRARY-ID, its storage "
                      "group {pool} (SCRPOOL= of ETAPECFG), the ACS routines that send "
                      "the esoteric {esoteric} to it, and the VLPOOL of DFSMSrmm for its "
                      "volumes;",
        "a_lib_rmm": "- its volumes in DFSMSrmm (TSO):",
        "a_lib_rmm2": "the server counts them as UNKNOWN until the job SCRFULL of part C, "
                      "after the ACTIVATE;",
        "a_lib_up": "- OAM and DFSMSrmm active before the ACTIVATE.",
        "a_rest": "{n}. The rest of INSTALL.md, 2.1: JES2 initiators for the tape jobs, "
                  "MAXUSER of IEASYSxx, the TCP/IP send buffer of 1 MB "
                  "(TCPMAXSENDBUFRSIZE) and GREATER_253=YES of DEVSUPxx.",
        "b": "B. THIS MACHINE'S FIREWALL: only z/OS reaches TCP port {port}",
        "b_intro": "ETP2 has no authentication of its own: open the port only to the "
                   "z/OS addresses (INSTALL.md, 2.2).  If the installer made the rule "
                   "(its summary says so), there is nothing to do here.",
        "b_none": "No z/OS address was given: put z/OS's in place of {placeholder} (a "
                  "command for each address), and in \"addresses\" of the system {system} "
                  "in etape.json.  Until then ANY machine that reaches port {port} can "
                  "mount, read, write and scratch the tapes.",
        "b_placeholder": "<zos-address>",
        "b_firewalld": "With firewalld, as root:",
        "b_ufw": "With ufw, as root:",
        "b_netsh": "On Windows, in a cmd console run as an administrator:",
        "c": "C. THE JOB AND AFTER IT",
        "c_first": "The first SET PROG={sfx} says that IFG019VM is not on OCE_FILESTART "
                   "nor on OCE_FILEEND{rmm}: those are the DELETE lines that make the "
                   "member repeatable; it is normal the first time.",
        "c_first_rmm": " (and that ETAPUX20 is not on EDG_EXIT200)",
        "c_ipl": "With PROG={sfx} in IEASYSxx the next IPL sets the APF entry and "
                 "the three exits by itself (CSV424I with EXIT NOT DEFINED is normal "
                 "then): check it after that IPL with",
        "c_ipl2": "(one IFG019VM); if not, the SETPROG lines of INSTALL.md, 4.",
        "c_rmm": "5. Tell the server which volumes DFSMSrmm has as scratch, with two jobs "
                 "of the release (INSTALL.md, 4, point 4): SCRDALOC, once (it creates "
                 "their data sets), and then SCRFULL.  In both, {hlq} in place of HLQ in "
                 "the data set names.  Every step RC 0, and SCRFULL says ETAP464I with "
                 "how many it sent.  Never before the ACTIVATE: it would send nothing "
                 "(ETAP465W, RC 8).",
        "c_rmm_lib": "SCRFULL takes the libraries whose name starts with LIB: for "
                     "{names}, change that condition first in it, and in SCRDELTA.",
        "d": "D. WHERE TO LOOK FOR THE MESSAGES",
        "d_text": "Almost every ETAPE message has only routing code 11: it is seen in "
                  "SYSLOG or OPERLOG (the SDSF LOG) or on a console that receives routing "
                  "code 11 (ETAPE_ADMIN_GUIDE.en.md, 10).  A good start:",
        "d_last": "(the last one)",
        "e": "E. IF Z/OS DOES NOT CONNECT OR THE ACTIVATE FAILS",
        "e_013": "No TCP connection to the server.  Check that the server is running "
                 "(on this machine: tools/etape_health.py --ready), that it listens on "
                 "SERVERIP={ip} SERVERPORT={port} of ETAPECFG (started with --host "
                 "0.0.0.0 or that address, not only on 127.0.0.1), and that this "
                 "machine's firewall lets port {port} in from z/OS (part B).  Then "
                 "another F ETAPESRV,ACTIVATE: no DEACTIVATE is needed.",
        "e_592": "The server refused the session; the text says why.  SYSTEM IDENTITY "
                 "REQUIRED, INVALID SYSTEM IDENTITY or UNKNOWN SYSTEM n: the name of the "
                 "system is wrong: {system} and \"systems\" in etape.json must name the "
                 "same system.  ADDRESS NOT OF SYSTEM n: z/OS connects from an address "
                 "that is not in that system's \"addresses\" in etape.json: add it, with "
                 "the server stopped (ETAPE_ADMIN_GUIDE.en.md, 4.2.1).  The server log "
                 "gives the address it came from.",
        "e_592_system": "SYSTEM={system} in ETAPECFG",
        "e_592_sysname": "SYSTEM= in ETAPECFG (without it, the SYSNAME)",
        "e_716": "The beta runs only on machine type 1090, IBM Z Development and Test "
                 "Environment.  EMULATOR=NO in ETAPECFG removes the check: not supported "
                 "in the beta, at the installation's own risk (INSTALL.md, 2.3).",
        "e_104": "ETAPE's IFG019VM is not the single module on OCE_VOLUMEMOUNT, "
                 "OCE_FILESTART and OCE_FILEEND, or it is inactive "
                 "(ETAP757E says which).  With ETAPESRV stopped (P ETAPESRV): "
                 "SET PROG={sfx}, or the SETPROG lines of INSTALL.md, 4; D PROG,EXIT of "
                 "each exit must show one IFG019VM.  Then S ETAPESRV and "
                 "F ETAPESRV,ACTIVATE.  If ETAP105I says S=10, do not reload "
                 "anything: repeat F ETAPESRV,ACTIVATE after a few seconds "
                 "(INSTALL.en.md, 7, \"Keep the previous library\").",
        "e_104_with": "(with ETAP105I and ETAP082E)",
        "e_517": "The unit is in the IODF but has no subchannel; the other units go on. "
                 " In IBM Z Development and Test Environment: its line in the device map "
                 "(DEVMAP_EXAMPLE.txt), then a restart of the environment with that map "
                 "(and an IPL).",
        "f": "F. THE FIRST TEST",
        "f_text": "Submit ETAPTEST.jcl (change its data set names to ones you may "
                  "create): it writes and reads one scratch tape on each esoteric "
                  "({esoterics}); every step RC 0.  The step \"First job with a tape\" "
                  "of the web's Getting started page then shows it done.",
        "f_sa": "In a stand-alone library the tape keeps its data (PRIVATE): when it is "
                "no longer needed, uncatalog the data set (IDCAMS DELETE dsn NOSCRATCH, "
                "or the step CLEANn of the next run) and return the tape to scratch in "
                "the web, on its library's page.",
        "g": "G. THE WEB FROM ANOTHER MACHINE",
        "g_text": "The web and the API listen only on this machine (127.0.0.1:{api}).  "
                  "From the administrator's PC, through an SSH tunnel:",
        "g_open": "and, in that PC's browser, while the tunnel is open:",
        "g_tls": "Opening the API and the web to the network needs users and TLS: "
                 "INSTALL.md, 5.1 (on Windows, 5.3).",
        "g_user": "USER@<this-machine>",
    },
    "es": {
        "head": "ETAPE en z/OS: el trabajo ETAPEINS y los pasos despues de el",
        "intro": "Lo escribio el instalador de ETAPE para esta instalacion.  INSTALL.md "
                 "es la guia de instalacion.  Los ficheros de esta carpeta son ASCII: "
                 "mandarlos a z/OS en modo texto.",
        "a": "A. ANTES DEL TRABAJO (una vez; el paso mas largo: el primer dia)",
        "a_iodf": "1. Las unidades en el IODF: HCD_EXAMPLE.txt tiene sus sentencias de "
                  "HCD, cada unidad con su propia unidad de control, OFFLINE en el IPL, "
                  "y un esoterico para cada rango (el UNIT= de los trabajos), en tres "
                  "partes que HCD migra una detras de otra, cada una desde un data set "
                  "propio (sus primeras lineas dicen como):",
        "a_devmap": "2. En IBM Z Development and Test Environment, ademas su mapa de "
                    "dispositivos: DEVMAP_EXAMPLE.txt tiene un bloque para cada rango.  "
                    "Poner en su XX un CHPID propio, libre en ese mapa, distinto en cada "
                    "bloque.  El mapa se lee al arrancar el entorno.",
        "a_ipl": "3. Unas unidades nuevas suelen pedir un IPL con el IODF nuevo (en IBM "
                 "Z Development and Test Environment, reiniciar el entorno con el mapa "
                 "de dispositivos nuevo).",
        "a_sa": "{n}. Las unidades stand-alone {units} (sin libreria SMS, OAM ni "
                "DFSMSrmm: el servidor es el catalogo de sus volumenes):",
        "a_sa_acs": "- que las ACS de SMS (la de STORCLAS) dejen sin clase de "
                    "almacenamiento el esoterico {esoteric} y todo VOL=REF a un data set "
                    "que SMS no gestiona; despues traducir, validar y activar la "
                    "configuracion de SMS;",
        "a_sa_rmm": "- con DFSMSrmm, que ignore sus volumenes: en EDGRMMxx",
        "a_sa_rmm2": "y F DFRMM,M=xx (xx: ese miembro).",
        "a_lib": "{n}. La libreria {lib}, unidades {units} (SMS, OAM y DFSMSrmm):",
        "a_lib_mtl": "- en HCD sus unidades estan en una MTL con LIBRARY-ID {lid} "
                     "(HCD_EXAMPLE.txt);",
        "a_lib_ismf": "- en ISMF la libreria de cintas {lib} con ese LIBRARY-ID, su grupo "
                      "de almacenamiento {pool} (SCRPOOL= de ETAPECFG), las ACS que le "
                      "mandan el esoterico {esoteric} y el VLPOOL de DFSMSrmm de sus "
                      "volumenes;",
        "a_lib_rmm": "- sus volumenes en DFSMSrmm (TSO):",
        "a_lib_rmm2": "el servidor los cuenta como UNKNOWN hasta el trabajo SCRFULL de la "
                      "parte C, despues del ACTIVATE;",
        "a_lib_up": "- OAM y DFSMSrmm activos antes del ACTIVATE.",
        "a_rest": "{n}. El resto de INSTALL.md, 2.1: iniciadores de JES2 para los "
                  "trabajos de cinta, MAXUSER de IEASYSxx, el buffer de envio de TCP/IP "
                  "de 1 MB (TCPMAXSENDBUFRSIZE) y GREATER_253=YES de DEVSUPxx.",
        "b": "B. EL CORTAFUEGOS DE ESTA MAQUINA: solo z/OS llega al puerto TCP {port}",
        "b_intro": "ETP2 no tiene autenticacion propia: abrir el puerto solo a las "
                   "direcciones de z/OS (INSTALL.md, 2.2).  Si el instalador hizo la "
                   "regla (lo dice su resumen), aqui no hay nada que hacer.",
        "b_none": "No se dio ninguna direccion de z/OS: poner las de z/OS en lugar de "
                  "{placeholder} (una orden por direccion) y en \"addresses\" del sistema "
                  "{system} en etape.json.  Hasta entonces CUALQUIER maquina que llegue al "
                  "puerto {port} puede montar, leer, escribir y devolver a scratch las "
                  "cintas.",
        "b_placeholder": "<direccion-zos>",
        "b_firewalld": "Con firewalld, como root:",
        "b_ufw": "Con ufw, como root:",
        "b_netsh": "En Windows, en una consola cmd ejecutada como administrador:",
        "c": "C. EL TRABAJO Y LO QUE SIGUE",
        "c_first": "El primer SET PROG={sfx} dice que IFG019VM no esta en OCE_FILESTART "
                   "ni en OCE_FILEEND{rmm}: son las lineas DELETE que hacen el miembro "
                   "repetible; es normal la primera vez.",
        "c_first_rmm": " (y que ETAPUX20 no esta en EDG_EXIT200)",
        "c_ipl": "Con PROG={sfx} en IEASYSxx el siguiente IPL pone por si solo la "
                 "entrada de APF y las tres salidas (CSV424I con EXIT NOT DEFINED es "
                 "normal entonces): comprobarlo tras ese IPL con",
        "c_ipl2": "(un solo IFG019VM); si no, las lineas SETPROG de INSTALL.md, 4.",
        "c_rmm": "5. Decir al servidor que volumenes tiene DFSMSrmm como scratch, con dos "
                 "trabajos de la release (INSTALL.md, 4, punto 4): SCRDALOC, una vez (crea "
                 "sus data sets), y despues SCRFULL.  En los dos, {hlq} en lugar de HLQ "
                 "en los nombres de data set.  Todos los pasos RC 0, y SCRFULL dice "
                 "ETAP464I con cuantos ha mandado.  Nunca antes del ACTIVATE: no mandaria "
                 "nada (ETAP465W, RC 8).",
        "c_rmm_lib": "SCRFULL toma las librerias cuyo nombre empieza por LIB: para "
                     "{names}, cambiar antes esa condicion en el, y en SCRDELTA.",
        "d": "D. DONDE MIRAR LOS MENSAJES",
        "d_text": "Casi todos los mensajes de ETAPE tienen solo el codigo de ruta 11: se "
                  "ven en SYSLOG u OPERLOG (el LOG de SDSF) o en una consola que reciba "
                  "el codigo de ruta 11 (ETAPE_ADMIN_GUIDE.md, 10).  Un buen arranque:",
        "d_last": "(el ultimo)",
        "e": "E. SI Z/OS NO CONECTA O EL ACTIVATE FALLA",
        "e_013": "No hay conexion TCP con el servidor.  Comprobar que el servidor esta "
                 "arrancado (en esta maquina: tools/etape_health.py --ready), que escucha "
                 "en SERVERIP={ip} SERVERPORT={port} de ETAPECFG (arrancado con --host "
                 "0.0.0.0 o esa direccion, no solo en 127.0.0.1) y que el cortafuegos de "
                 "esta maquina deja entrar al puerto {port} desde z/OS (parte B).  "
                 "Despues otro F ETAPESRV,ACTIVATE: no hace falta DEACTIVATE.",
        "e_592": "El servidor rechazo la sesion; el texto dice por que.  SYSTEM "
                 "IDENTITY REQUIRED, INVALID SYSTEM IDENTITY o UNKNOWN SYSTEM n: el "
                 "nombre del sistema no es el bueno: {system} y \"systems\" de etape.json "
                 "deben nombrar el mismo sistema.  ADDRESS NOT OF SYSTEM n: z/OS conecta "
                 "desde una direccion que no esta en \"addresses\" de ese sistema en "
                 "etape.json: anadirla, con el servidor parado (ETAPE_ADMIN_GUIDE.md, "
                 "4.2.1).  El log del servidor da la direccion de la que vino.",
        "e_592_system": "SYSTEM={system} de ETAPECFG",
        "e_592_sysname": "SYSTEM= de ETAPECFG (sin el, el SYSNAME)",
        "e_716": "La beta solo funciona en el tipo de maquina 1090, IBM Z Development "
                 "and Test Environment.  EMULATOR=NO en ETAPECFG quita la comprobacion: "
                 "sin soporte en la beta, por cuenta y riesgo de la instalacion "
                 "(INSTALL.md, 2.3).",
        "e_104": "El IFG019VM de ETAPE no es el unico modulo en OCE_VOLUMEMOUNT, "
                 "OCE_FILESTART y OCE_FILEEND, o esta inactivo "
                 "(ETAP757E dice en cual).  Con ETAPESRV parado (P ETAPESRV): "
                 "SET PROG={sfx}, o las lineas SETPROG de INSTALL.md, 4; D PROG,EXIT de "
                 "cada salida debe mostrar un solo IFG019VM.  Despues S ETAPESRV y "
                 "F ETAPESRV,ACTIVATE.  Si ETAP105I dice S=10, no recargar nada: "
                 "repetir F ETAPESRV,ACTIVATE a los pocos segundos (INSTALL.md, 7, "
                 "\"Guardar la biblioteca anterior\").",
        "e_104_with": "(con ETAP105I y ETAP082E)",
        "e_517": "La unidad esta en el IODF pero no tiene subcanal; las demas siguen.  "
                 "En IBM Z Development and Test Environment: su linea en el mapa de "
                 "dispositivos (DEVMAP_EXAMPLE.txt) y despues reiniciar el entorno con "
                 "ese mapa (y un IPL).",
        "f": "F. LA PRIMERA PRUEBA",
        "f_text": "Lanzar ETAPTEST.jcl (cambiar sus nombres de data set por otros que se "
                  "puedan crear): escribe y lee una cinta scratch en cada esoterico "
                  "({esoterics}); todos los pasos RC 0.  El paso \"Primer trabajo con "
                  "cinta\" de Puesta en marcha de la web lo muestra hecho.",
        "f_sa": "En una libreria stand-alone la cinta conserva sus datos (PRIVATE): "
                "cuando ya no haga falta, descatalogar el data set (IDCAMS DELETE dsn "
                "NOSCRATCH, o el paso CLEANn de la siguiente ejecucion) y devolver la "
                "cinta a scratch en la web, en la pagina de su libreria.",
        "g": "G. LA WEB DESDE OTRA MAQUINA",
        "g_text": "La web y la API escuchan solo en esta maquina (127.0.0.1:{api}).  "
                  "Desde el PC del administrador, por un tunel SSH:",
        "g_open": "y, en el navegador de ese PC, mientras el tunel esta abierto:",
        "g_tls": "Abrir la API y la web a la red pide usuarios y TLS: INSTALL.md, 5.1 "
                 "(en Windows, 5.3).",
        "g_user": "USUARIO@<esta-maquina>",
    },
}

# Part C in Spanish (in English it is _steps_en_c, as it always was).
C_ES = {
    "c_0": "0. ANTES del trabajo, si hay un ETAPESRV activo (una segunda ejecucion "
           "del trabajo, una actualizacion): F ETAPESRV,DEACTIVATE y P ETAPESRV.  La "
           "STC tiene el data set de la configuracion (DISP=OLD), y el trabajo lo "
           "esperaria:",
    "c_0_new": "El trabajo es para una primera instalacion: RECEIVE hace una "
               "biblioteca nueva:",
    "c_0_keep": "Una version nueva va a una biblioteca nueva y la anterior se queda "
                "para volver atras (INSTALL.md, seccion 7).",
    "c_1": "1. El trabajo ETAPEINS: todos los pasos RC 0.",
    "c_2": "APF de la biblioteca y el modulo de ETAPE en las tres salidas OCE "
           "(D PROG,EXIT,EXITNAME=OCE_VOLUMEMOUNT muestra un solo IFG019VM).  Para "
           "cada IPL: PROG={sfx} en IEASYSxx (con los demas).  Comprobar el APF:",
    "c_2_apf": "debe dar el volumen que LISTCAT muestra para ella, o SMS si la "
               "gestiona SMS (SMS puede ponerla en otro volumen que el que pidio "
               "VOLUME: entonces el miembro PROGxx necesita SMS).  Si no, S ETAPESRV "
               "acaba sin autorizacion.",
    "c_last": "{n}. La pagina Puesta en marcha de la web comprueba el resto: z/OS "
              "conectado, las unidades en servicio, la primera cinta escrita.",
}

# The messages of part E, as ETAPE_MESSAGES.md gives them.
MESSAGES = (
    ("ETAP013E SERVER NOT CONNECTED - ACTIVATE TO RETRY", None, "e_013"),
    ("ETAP592E UNIT dddd HELO REFUSED ST=n text", None, "e_592"),
    ("ETAP716E MACHINE TYPE tttt NOT ALLOWED FOR THIS BUILD - ACTIVATE REJECTED", None,
     "e_716"),
    ("ETAP104E OCE INSTALLATION CHECK FAILED", "e_104_with", "e_104"),
    ("ETAP517W UNIT dddd NOT CONNECTED TO A SUBCHANNEL", None, "e_517"),
)


# A command in the prose stays on one line, and so does the name of the
# test environment: their blanks are joined while the text is wrapped
# (NBSP, not a blank for textwrap), then given back.
NOBREAK = re.compile(r"\b(?:F|S|P|D|SET) (?=[A-Z])|--host |IDCAMS DELETE dsn NOSCRATCH"
                     r"|IBM Z Development and Test Environment")
NBSP = "\u00a0"


def _wrap(text: str, indent: int = 0, hang: int | None = None) -> list[str]:
    """Prose at 71 columns (a word, or a command, never broken)."""
    text = NOBREAK.sub(lambda m: m.group().replace(" ", NBSP), text)
    lines = textwrap.wrap(text, width=JCL_COLUMNS, initial_indent=" " * indent,
                          subsequent_indent=" " * (indent if hang is None else hang),
                          break_long_words=False, break_on_hyphens=False)
    return [line.replace(NBSP, " ") for line in lines]


def _version() -> str:
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip() or "x.y.z"
    except OSError:
        return "x.y.z"


def _prefix(first: str) -> str:
    return re.sub(r"[0-9]*$", "", first) or first


def _steps_en_c(a: dict) -> list[str]:
    """Part C in English: the steps of the job as they always were."""
    sfx = a["prog_suffix"]
    scratch = _scratch_step(a, WORDS["en"])
    return [
        "0. BEFORE the job, if an ETAPESRV is running (a second run of the",
        "   job, an upgrade): F ETAPESRV,DEACTIVATE and P ETAPESRV.  The STC",
        "   holds the configuration data set (DISP=OLD), and the job would",
        "   wait for it:",
        f"     {a['hlq']}.ETAPE.CONFIG",
        "   The job is for a first installation: RECEIVE makes a new",
        "   library:",
        f"     {a['hlq']}.ETAPE.LOADLIB",
        "   A new version goes into a new library and the old one stays for",
        "   going back (INSTALL.md, section 7).",
        "1. The job ETAPEINS: every step RC 0.",
        f"2. SET PROG={sfx}",
        "   APF for the library and ETAPE's module on the three OCE exits",
        "   (D PROG,EXIT,EXITNAME=OCE_VOLUMEMOUNT shows one IFG019VM).",
        f"   For every IPL: PROG={sfx} in IEASYSxx (with the others).",
        "   Check APF:",
        f"     D PROG,APF,DSNAME={a['hlq']}.ETAPE.LOADLIB",
        "   must name the volume LISTCAT shows for it, or SMS for an",
        "   SMS-managed one (SMS may place it elsewhere than VOLUME asked:",
        "   then the PROGxx member needs SMS).  Else S ETAPESRV ends not",
        "   authorized.",
    ] + _setprog_notes(a, WORDS["en"]) + [
        "3. S ETAPESRV                  ETAP005I READY FOR COMMANDS",
        "4. F ETAPESRV,ACTIVATE         ETAP014I TCP CONNECTED OK, ETAP010I",
        *scratch,
        f"{6 if scratch else 5}. The web's Getting started page checks the rest:",
        "   z/OS connected, the units in service, the first tape written.",
    ]


def _steps_es_c(a: dict) -> list[str]:
    w = dict(WORDS["es"], **C_ES)
    sfx = a["prog_suffix"]
    scratch = _scratch_step(a, w)
    return [
        *_wrap(w["c_0"], 0, 3),
        f"     {a['hlq']}.ETAPE.CONFIG",
        *_wrap(w["c_0_new"], 3),
        f"     {a['hlq']}.ETAPE.LOADLIB",
        *_wrap(w["c_0_keep"], 3),
        w["c_1"],
        f"2. SET PROG={sfx}",
        *_wrap(w["c_2"].format(sfx=sfx), 3),
        f"     D PROG,APF,DSNAME={a['hlq']}.ETAPE.LOADLIB",
        *_wrap(w["c_2_apf"], 3),
        *_setprog_notes(a, w),
        "3. S ETAPESRV                  ETAP005I READY FOR COMMANDS",
        "4. F ETAPESRV,ACTIVATE         ETAP014I TCP CONNECTED OK, ETAP010I",
        *scratch,
        *_wrap(w["c_last"].format(n=6 if scratch else 5), 0, 3),
    ]


def _scratch_step(a: dict, w: dict) -> list[str]:
    """Part C, step 5: the scratch jobs of the DFSMSrmm libraries (none: no
    step).  After ETAPEINS, whose library has their program, and after the
    ACTIVATE, without which they send nothing."""
    names = [r["library"] for r in a["ranges"] if not r["standalone"]]
    if not names:
        return []
    lines = _wrap(w["c_rmm"].format(hlq=a["hlq"]), 0, 3)
    others = [name for name in names if not name.startswith("LIB")]
    if others:
        lines += _wrap(w["c_rmm_lib"].format(names=", ".join(others)), 3)
    return lines


def _setprog_notes(a: dict, w: dict) -> list[str]:
    sfx = a["prog_suffix"]
    rmm = w["c_first_rmm"] if a["rmm_exit"] else ""
    return [*_wrap(w["c_first"].format(sfx=sfx, rmm=rmm), 3),
            *_wrap(w["c_ipl"].format(sfx=sfx), 3),
            "     D PROG,EXIT,EXITNAME=OCE_VOLUMEMOUNT",
            *_wrap(w["c_ipl2"], 3)]


def _firewall(a: dict, w: dict) -> list[str]:
    port = a["server_port"]
    addresses = a["addresses"] or [w["b_placeholder"]]
    lines = [*_wrap(w["b"].format(port=port)), "", *_wrap(w["b_intro"])]
    if not a["addresses"]:
        lines += ["", *_wrap(w["b_none"].format(system=a.get("system") or "SYSNAME", port=port,
                                                placeholder=w["b_placeholder"]))]
    lines += ["", *_wrap(w["b_firewalld"])]
    lines.append("  firewall-cmd --permanent --new-zone=etape")
    lines += [f"  firewall-cmd --permanent --zone=etape --add-source={addr}"
              for addr in addresses]
    lines += [f"  firewall-cmd --permanent --zone=etape --add-port={port}/tcp",
              "  firewall-cmd --reload"]
    lines += ["", *_wrap(w["b_ufw"])]
    lines += [f"  ufw allow proto tcp from {addr} to any port {port}" for addr in addresses]
    lines += ["", *_wrap(w["b_netsh"])]
    # One rule (of the same name) for each group of addresses that fits a
    # line: netsh takes them with commas.
    groups, current = [], []
    for addr in addresses:
        if current and len("    remoteip=" + ",".join(current + [addr])) > JCL_COLUMNS:
            groups.append(current)
            current = []
        current.append(addr)
    groups.append(current)
    for group in groups:
        lines += [f"  netsh advfirewall firewall add rule name={FIREWALL_RULE} ^",
                  f"    dir=in action=allow protocol=TCP localport={port} ^",
                  f"    remoteip={','.join(group)}"]
    return lines


def next_steps(a: dict) -> list[str]:
    """NEXT_STEPS.txt, in the installation's language (en or es, ASCII), at
    most 71 columns: parts A to G."""
    language = a.get("language", "en")
    w = WORDS[language]
    sfx = a["prog_suffix"]
    port = a["server_port"]
    api = a.get("api_port", 3495)
    lines = [w["head"], "", *_wrap(w["intro"]), "", *_wrap(w["a"]), "", *_wrap(w["a_iodf"], 0, 3)]
    for r in a["ranges"]:
        kind = "stand-alone" if r["standalone"] else r["library"]
        lines.append(f"     {r['units']}  {r['drive_type']}  {kind:<11}  {r['esoteric']}")
    lines += _wrap(w["a_devmap"], 0, 3) + _wrap(w["a_ipl"], 0, 3)
    n = 4
    for r in a["ranges"]:
        values = dict(n=n, units=r["units"], esoteric=r["esoteric"])
        if r["standalone"]:
            prefix = _prefix(r["first_volume"]) if "first_volume" in r else "VOLSER-PREFIX"
            lines += _wrap(w["a_sa"].format(**values), 0, 3)
            lines += _wrap(w["a_sa_acs"].format(**values), 3, 5)
            lines += _wrap(w["a_sa_rmm"], 3, 5)
            lines.append(f"       OPENRULE VOLUME({prefix}*) TYPE(NORMM) OUTPUT(IGNORE)")
            lines += _wrap(w["a_sa_rmm2"], 5)
        else:
            values.update(lib=r["library"], lid=r.get("library_id", NO_LIBRARY_ID),
                          pool=r["scrpool"])
            lines += _wrap(w["a_lib"].format(**values), 0, 3)
            lines += _wrap(w["a_lib_mtl"].format(**values), 3, 5)
            lines += _wrap(w["a_lib_ismf"].format(**values), 3, 5)
            lines += _wrap(w["a_lib_rmm"], 3, 5)
            first = r.get("first_volume", "VOLSER")
            count = r.get("volumes", "n")
            media = r.get("media", MEDIA[r["drive_type"]][0])
            lines += [f"       RMM ADDVOLUME {first} COUNT({count}) STATUS(SCRATCH) -",
                      f"         LOCATION({r['library']}) MEDIATYPE({media}) -",
                      f"         MEDIANAME({r['medianame']})"]
            lines += _wrap(w["a_lib_rmm2"], 5)
            lines += _wrap(w["a_lib_up"], 3, 5)
        n += 1
    lines += _wrap(w["a_rest"].format(n=n), 0, 3)
    lines += ["", *_firewall(a, w), "", *_wrap(w["c"]), ""]
    lines += _steps_en_c(a) if language == "en" else _steps_es_c(a)
    lines += ["", *_wrap(w["d"]), "", *_wrap(w["d_text"]),
              "  S ETAPESRV            ETAP005I READY FOR COMMANDS",
              "  F ETAPESRV,ACTIVATE   ETAP014I TCP CONNECTED OK"]
    last = f"                        ETAP010I ETAPE {_version()} ACTIVATED"
    lines += [last + f" {w['d_last']}" if len(last + w["d_last"]) < JCL_COLUMNS else last,
              "", *_wrap(w["e"]), ""]
    system = (w["e_592_system"].format(system=a["system"]) if a.get("system")
              else w["e_592_sysname"])
    values = dict(ip=a["server_ip"], port=port, system=system, sfx=sfx)
    for message, more, key in MESSAGES:
        lines += _wrap(message + (" " + w[more] if more else ""), 0, 2)
        lines += _wrap(w[key].format(**values), 2)
    esoterics = ", ".join(r["esoteric"] for r in a["ranges"])
    lines += ["", *_wrap(w["f"]), "", *_wrap(w["f_text"].format(esoterics=esoterics))]
    if any(r["standalone"] for r in a["ranges"]):
        lines += _wrap(w["f_sa"])
    ssh = a.get("ssh") or w["g_user"]
    lines += ["", *_wrap(w["g"]), "", *_wrap(w["g_text"].format(api=api)),
              f"  ssh -L {api}:127.0.0.1:{api} {ssh}",
              *_wrap(w["g_open"]),
              f"  http://127.0.0.1:{api}/ui/",
              *_wrap(w["g_tls"])]
    return lines


# The files write() leaves ({sfx}: the PROGxx suffix) and what makes each.
FILES = {
    "ETAPEINS.jcl": lambda a, jobcard: install_job(a, jobcard),
    "ETAPECFG.txt": lambda a, jobcard: etapecfg(a),
    "PROG{sfx}.txt": lambda a, jobcard: progxx(a),
    "NEXT_STEPS.txt": lambda a, jobcard: next_steps(a),
    "HCD_EXAMPLE.txt": lambda a, jobcard: hcd_example(a),
    "DEVMAP_EXAMPLE.txt": lambda a, jobcard: devmap_example(a),
    "ETAPTEST.jcl": lambda a, jobcard: first_test_job(a, jobcard),
}


def write(answers: dict, out: Path, jobcard: list[str] | None = None) -> dict:
    a = check(answers)
    out.mkdir(parents=True, exist_ok=True)
    files = {name.format(sfx=a["prog_suffix"]): make(a, jobcard) for name, make in FILES.items()}
    for name, lines in files.items():
        columns = HCD_COLUMNS if name == "HCD_EXAMPLE.txt" else JCL_COLUMNS
        for n, line in enumerate(lines, 1):
            if len(line) > columns:
                raise AnswerError(f"{name} line {n} longer than {columns} columns: {line}")
            line.encode("ascii")
    for name, lines in files.items():
        (out / name).write_text("\n".join(lines) + "\n", encoding="ascii", newline="\n")
    return a
