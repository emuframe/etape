#!/usr/bin/env python3
"""Guided installation of the ETAPE tape server, as unattended as wished.

    python tools/etape_setup.py                       a few questions, each with a default
    python tools/etape_setup.py --answers FILE.json   nothing asked: every answer in the file
    python tools/etape_setup.py --dry-run             what it would do; nothing is written

It checks Python (3.11 or later) and the installation folder (python_server/
and web/dist beside this tools/), then:

1. the libraries.  The quick start is one stand-alone library (no SMS, OAM
   or DFSMSrmm on z/OS): its drive type, its unit range and its z/OS
   esoteric (the jobs' UNIT=), its volumes and their capacity.  The
   advanced path is a library of SMS and DFSMSrmm (mode "library", 32
   units at most: its MTL's): what z/OS needs for it is listed at the
   end, never done here;
2. the data folder: the server's configuration (schema 2), one folder for
   each library and the log folder.  The configuration names the z/OS
   system ("systems", its SYSNAME or the SYSTEM= of the ETAPECFG written
   here) and, when given, the IPv4 addresses or networks its connections
   come from: any other is refused (ETAPE_ADMIN_GUIDE 4.5.1).  Without
   them anyone who reaches the port can use the tapes: the plan and the
   summary say so.  Three keys of it protect a new site from the first
   day (design 179), each a question with its default: "image_scrub", the
   periodic check of the stored tapes (every 30 days, at most 20 MB/s);
   "quarantine_days" (30, never less than 7), after which the server
   deletes what it put in quarantine; and "alerts", where its alerts are
   sent (nowhere).  An answers file without them leaves them off;
3. the volumes, the server's own way: a temporary server on 127.0.0.1
   (ports chosen by the system) and its management API, as
   tools/etape_standalone.py does: an image each (a fresh scratch tape
   with its VOL1); a stand-alone library's are SCRATCH at once, a library
   of DFSMSrmm's are UNKNOWN until RMM reports them (SCRFULL);
4. the users: the first user (admin-seguridad, the separation of duties
   of the roles: it touches no tape), when asked for (yes by default) an
   operations user to work with the tapes (operador and admin-librerias),
   and the tools' own user, etape-tools (operador and admin-librerias; a
   random password nobody sees: it is used only through its service
   key), whose key is written to the API token file the tools read.  A
   password is typed twice (or comes from --password-stdin, the first
   user's on the first line and the operations user's on the second, or
   the file the answers name in "password_file"); it is never shown nor
   kept, nor is the key;
5. the z/OS side (tools/etape_zosgen.py) in <data folder>/zos: the job
   ETAPEINS, the ETAPECFG and PROGxx members, the next steps in the
   installation's language (with the firewall commands for the z/OS
   addresses and what to do when z/OS does not connect), the HCD and
   device map examples of the units and the first test job ETAPTEST;
6. the service, when this machine allows it (Linux as root with systemd;
   Windows as an administrator: the scheduled task of deploy/windows),
   installed, started and /api/v1/ready awaited, and the command that
   restarts it kept in the configuration ("service": the web shows it);
   otherwise the exact commands to do it by hand.  --no-service skips
   it.  On Windows, with
   the service, the firewall rule for ETP2's port, only from the z/OS
   addresses ("firewall", by default only when addresses are given; the
   plan shows it before anything is done; a rule of that name that is
   there already is never changed).

An existing installation is never changed: with a configuration or an
answers record in the data folder, a library folder that is not empty or
the service already there, it refuses before writing anything and says
why.  Nothing is ever
deleted.  The answers it was given (no password) stay in
<data folder>/setup-answers.json, an answers file for the next machine.

The answers file (deploy/setup-answers.example.json; INSTALL.en.md, "Quick
install", or INSTALL.md, "Instalacion rapida") answers every question; a
missing answer is an error that names it.  --lang chooses the language of
the questions, the messages and NEXT_STEPS.txt (it wins over the file's
"language").  Plain standard library.  Exit status: 0 done, 1 refused or failed, 2
usage or an answer that is not valid.
"""
from __future__ import annotations

import argparse
import difflib
import getpass
import ipaddress
import json
import locale
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

MIN_PYTHON = (3, 11)
ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / 'python_server'
SERVER = SERVER_DIR / 'per_drive_server.py'
WEB = ROOT / 'web' / 'dist'
UNIT_TEMPLATE = ROOT / 'deploy' / 'systemd' / 'etape-server.service'
WINDOWS_INSTALLER = ROOT / 'deploy' / 'windows' / 'install-etape-service.ps1'
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(ROOT / 'tools'))

CONFIG_NAME = 'etape.json'
ANSWERS_NAME = 'setup-answers.json'
LOG_FOLDER = 'logs'
ZOS_FOLDER = 'zos'               # its files: tools/etape_zosgen.py FILES
SERVICE = 'etape-server'
SERVICE_USER = 'etape'
TASK = 'ETAPE tape server'
FIREWALL_RULE = 'ETAPE-tape-server-ETP2'
UNIT_FILE = Path('/etc/systemd/system') / f'{SERVICE}.service'
LINUX_LOG = '/var/log/etape/etape-server.log'
LOG_MAX_BYTES = 52428800
LOG_BACKUPS = 10
OPERATOR = 'etape-setup'

DEFAULT_UNITS = '0D00-0D0F'
DEFAULT_COUNT = 50
DEFAULT_PORT = 3490
DEFAULT_API_PORT = 3495
DEFAULT_HLQ = 'SYS2'
DEFAULT_PROCLIB = 'SYS1.PROCLIB'
DEFAULT_PARMLIB = 'SYS1.PARMLIB'
DEFAULT_SUFFIX = 'ET'
DEFAULT_SCRUB = {'days': 30, 'mb_per_second': 20}      # 50 TB fit in those days
DEFAULT_QUARANTINE_DAYS = 30
MIN_QUARANTINE_DAYS = 7         # a tape that was replaced or returned by mistake: a week to see it
DEFAULT_ADMIN = 'admin'
DEFAULT_ROLES = ('admin-seguridad',)
DEFAULT_OPERATOR = {'en': 'operator', 'es': 'operador'}
DEFAULT_OPERATOR_ROLES = ('operador', 'admin-librerias')     # the one who works with tapes
TOOLS_USER = 'etape-tools'             # the tools' user: its key is the token file
TOOLS_ROLES = ('operador', 'admin-librerias')
SECURITY_ROLE = 'admin-seguridad'
STANDALONE_BATCH = 1000         # the API's stand-alone registration, a call
LIBRARY_BATCH = 10000           # the API's first/last, a call
READY_TIMEOUT = 120.0
START_TIMEOUT = 120.0

# Drive type: its cartridges (the base one first), the VOLSER prefix of the
# quick start and the RMM MEDIANAME of a library of DFSMSrmm.
DRIVES = {
    '3480': (('CST',), 'SA', '3480'),
    '3490E': (('CST', 'ECCST'), 'SE', '3490'),
    '3590': (('HPCT', 'EHPCT'), 'SJ', '3590'),
}
LIBRARY_NAME = re.compile(r'[A-Z@#$][A-Z0-9@#$]{0,7}')
NAME8 = re.compile(r'[A-Z0-9@#$]{1,8}')
VOLSER = re.compile(r'[A-Z0-9]{6}')

PROTECTIONS = ('image_scrub', 'quarantine_days', 'alerts')
TOP_KEYS = {'language', 'data_folder', 'port', 'api_port', 'service', 'firewall',
            'libraries', 'admin', 'operator', 'zos', *PROTECTIONS}
TOP_REQUIRED = {'data_folder', 'port', 'service', 'libraries', 'admin', 'zos'}
LIBRARY_KEYS = {'name', 'mode', 'drive_type', 'units', 'esoteric', 'first_volume', 'volumes',
                'media', 'capacity_mb', 'library_id', 'scrpool', 'medianame'}
LIBRARY_REQUIRED = {'name', 'mode', 'drive_type', 'units', 'first_volume', 'volumes',
                    'capacity_mb'}
RMM_REQUIRED = {'library_id', 'scrpool', 'medianame'}
ADMIN_KEYS = {'name', 'roles', 'password_file'}
ADMIN_REQUIRED = {'name'}
OPERATOR_KEYS = {'name', 'roles', 'password_file'}
OPERATOR_REQUIRED = {'name'}
SSH_USER = re.compile(r'[A-Za-z0-9._-]{1,20}')  # the tunnel line of NEXT_STEPS fits 71 columns
ZOS_KEYS = {'hlq', 'proclib', 'parmlib', 'prog_suffix', 'loadlib_volume', 'server_ip', 'jobcard',
            'sysname', 'addresses'}
ZOS_REQUIRED = {'hlq', 'proclib', 'parmlib', 'loadlib_volume', 'server_ip', 'sysname', 'addresses'}
# The limits z/OS sets (a library's 32 units and its volumes, the system's
# name, its addresses) are tools/etape_zosgen.py's: MTL_UNITS, MAX_VOLUMES,
# SYSTEM_NAME and MAX_ADDRESSES, read where they are used.
# Never a password in the job card: it goes to ETAPTEST.jcl, which the API
# gives (GET /api/v1/setup) to every user that can read, and to
# setup-answers.json.
JOBCARD_PASSWORD = re.compile(r'PASSWORD\s*=', re.IGNORECASE)


class SetupError(Exception):
    """Refused or failed: one line that says why (exit status 1)."""
    code = 1


class AnswerError(SetupError):
    """An answer that is not valid, or missing (exit status 2)."""
    code = 2


class PathBlanks(SetupError):
    """A path with blanks, which a systemd line does not take as it is."""


# -- the words --------------------------------------------------------------------

TEXT = {
    'en': {
        'intro': 'ETAPE tape server: guided installation.  Enter takes the value in brackets.',
        'warning': 'WARNING',
        'mode': ('Library: standalone (no SMS, OAM or RMM; on z/OS, an esoteric with no class '
                 'in the ACS routines and an RMM OPENRULE) or library (SMS and RMM)'),
        'drive': 'Drive type (3480, 3490E, 3590)',
        'units': 'Unit range LLLL-HHHH (at most 256, never 0600)',
        'esoteric': ('z/OS esoteric of these units (the jobs\' UNIT=; 1-8 of A-Z 0-9 @ # $, a '
                     'letter first)'),
        'name': 'Library name (1-8 of A-Z 0-9 @ # $)',
        'name_sms': 'SMS library name (its LIBRARY= in ETAPECFG)',
        'library_id': 'LIBRARY-ID of its MTL (5 hex digits)',
        'scrpool': 'Scratch pools: SMS storage groups, 1 to 4, with commas',
        'medianame': 'RMM MEDIANAME of its volumes',
        'first': 'First VOLSER (six of A-Z 0-9, ending in digits)',
        'count': 'Number of volumes (1-10000)',
        'capacity': 'Capacity of a cartridge in MB (0 no limit; Enter: IBM\'s, {mb} MB)',
        'data': 'Data folder (configuration, tapes, logs)',
        'ip': 'IPv4 address z/OS uses to reach this server',
        'port': 'Its port (SERVERPORT of ETAPECFG)',
        'sysname': 'Name of the z/OS system: its SYSNAME, 1-8 of A-Z 0-9 @ # $ (for example SYSA)',
        'addresses': ('IPv4 addresses or networks z/OS connects from, with commas (for example '
                      '192.0.2.21 or 192.0.2.0/28; blank: any machine)'),
        'open_any': ('WARNING: no z/OS address given: any machine that reaches port {port} can '
                     'mount, read, write and scratch the tapes (ETP2 has no authentication).  '
                     'Give the addresses of z/OS ("addresses" of the system {name} in {config}) '
                     'and let only z/OS reach the port: ETAPE_ADMIN_GUIDE.en.md, 4.5.1.'),
        'system_line': 'z/OS system',
        'system_from': '{name} (SYSTEM={name} in ETAPECFG); ETP2 only from {remote}',
        'system_any': '{name} (SYSTEM={name} in ETAPECFG); ETP2 from ANY address',
        'firewall_line': 'Windows firewall',
        'firewall_plan': 'rule {rule}: TCP port {port} in, from {remote}',
        'firewall_plan_off': 'not changed (open TCP port {port} only to z/OS)',
        'any_address': 'any address',
        'hlq': 'High-level qualifier of the z/OS data sets (hlq.ETAPE.LOADLIB)',
        'proclib': 'PROCLIB for the procedure ETAPESRV',
        'parmlib': 'PARMLIB for the member PROG{sfx}',
        'loadvol': 'Volume of the load library, only if SMS does not manage it (blank: SMS)',
        'admin': 'Administrator user (a-z 0-9 . _ -)',
        'operator_user': ('Also make a user to work with tapes and libraries (roles operador and '
                          'admin-librerias)'),
        'operator_name': 'Its name (a-z 0-9 . _ -)',
        'scrub': ('Check every tape in the disk again every {days} days (each one is read whole, '
                  'at {rate} MB/s at most, when no job uses it)'),
        'quarantine': ('Days that the quarantine keeps the image of a tape that was replaced or '
                       'returned to scratch, before the server DELETES it for good (7 or more; 0: '
                       'it never deletes)'),
        'alerts': ('Where to send the alerts: https://HOST/PATH (a webhook), or udp://HOST, '
                   'tcp://HOST:PORT or tls://HOST (syslog); blank: nowhere.  An address with a '
                   'secret in it goes in a file: leave it blank, and ETAPE_ADMIN_GUIDE.en.md, 8.3'),
        'scrub_line': 'Periodic check of the tapes',
        'scrub_on': 'every {days} days, at {rate} MB/s at most',
        'scrub_off': 'off',
        'quarantine_line': 'Quarantine',
        'quarantine_on': 'the server DELETES what has been in it for {days} days',
        'quarantine_off': 'the server never deletes it (look at the disk)',
        'alerts_line': 'Alerts sent to',
        'alerts_none': 'nowhere (the web shows them)',
        'password': 'Password of {name} (12 characters or more): ',
        'again': 'Again: ',
        'mismatch': 'The two passwords are not the same.',
        'service': 'Install and start the service',
        'proceed': 'Proceed',
        'yes_no': ' [Y/n]: ',
        'no_yes': ' [y/N]: ',
        'cancelled': 'Nothing done.',
        'interrupted': 'interrupted: what the lines above say was done stays as it is',
        'no_terminal': 'no terminal to ask on: give --answers FILE.json',
        'no_answer': 'no answer (end of input): give --answers FILE.json',
        'auto_ip': 'no IPv4 address found for this machine: answer zos.server_ip',
        'plan': 'The plan:',
        'plan_units': 'units',
        'plan_esoteric': 'esoteric',
        'plan_no_limit': 'no limit',
        'dry': 'Dry run: nothing was written.',
        'checks_python': 'Python {version}: 3.11 or later is needed',
        'checks_layout': '{path} is missing: run this from the ETAPE installation folder',
        'checks_web': ('web/dist is missing: the web will not be served (the tapes and the API '
                       'work)'),
        'exists_config': 'an ETAPE configuration is already at {path}: this installer only makes '
                         'new installations and never changes one (its libraries are changed from '
                         'the web or the API; its z/OS systems and their addresses, in that file '
                         'with the server stopped: ETAPE_ADMIN_GUIDE.en.md, 4.2.1; or choose '
                         'another data folder; if a failed run of this installer left it, with no '
                         'tapes you need, remove the folder and run it again)',
        'exists_folder': 'the folder {path} is not empty: never written over (choose another '
                         'data folder or library name)',
        'exists_answers': 'the answers record {path} is already there: never written over '
                          '(choose another data folder, or keep that file elsewhere)',
        'exists_unit': 'the service {path} is already there: not changed (use --no-service, or '
                       'remove it first)',
        'exists_task': 'the scheduled task "{path}" is already there: not changed (use '
                       '--no-service, or -Uninstall it first)',
        'step_folders': 'Folders made: {path}',
        'step_config': 'Configuration written: {path}',
        'step_server': 'Temporary server on 127.0.0.1:{port} (API) for the volumes...',
        'step_volumes': 'Library {lib}: {n} volumes {first}-{last} ({media}), {state}',
        'step_user': 'User {name} made ({roles}){operator}; the tools\' user {tools} ({troles}), '
                     'its service key in {path}',
        'step_operator': ', and the operations user {name} ({roles}), who changes the '
                         'password at the first entrance',
        'step_zos': 'z/OS files written in {path}',
        'step_service': 'Service: {what}',
        'step_ready': 'Waiting up to {s} s for the server to be ready...',
        'acl_failed': 'WARNING: the access of {path} not narrowed ({detail}): only the '
                      'administrators and you should read it',
        'acl_kept': 'WARNING: the access of {path} not narrowed: the folder was there with files '
                    'in it.  It holds the tapes, the users and the tools\' key: only the system, '
                    'the administrators and the service account should read it.  The step of the '
                    'service narrows it when it has only ETAPE\'s files; otherwise, by hand '
                    '(installation guide, 5.3)',
        'service_skipped': 'not installed (--no-service)',
        'service_off': 'not installed (answer "service": false)',
        'service_cannot': 'not installed: {why}',
        'why_not_root': 'it needs root (sudo)',
        'why_no_systemd': 'no systemd on this machine',
        'why_not_admin': 'it needs a PowerShell or console "Run as administrator"',
        'why_python_one_user': ('{python} is installed for one user: the service account cannot '
                                'run it (install Python for all users)'),
        'why_platform': 'only Linux with systemd and Windows are prepared',
        'why_spaces': 'a path has blanks, which systemd lines do not take as they are',
        'why_unreadable': 'the account {user} cannot read {path} (put ETAPE in /opt/etape)',
        'unit_network': ('NOTE: {path}, with the configuration in it, is on network storage: for '
                         'the service to wait for it when the machine starts, add the lines of '
                         'ETAPE_ADMIN_GUIDE.en.md, 4.3.2'),
        'service_done': 'installed and started ({how})',
        'ready_ok': '/api/v1/ready: OK, the server serves tapes',
        'ready_not': '/api/v1/ready: NOT READY after {s} s: {detail} (see the log: {log})',
        'firewall_done': 'Windows firewall: TCP port {port} opened to {remote} (rule {rule})',
        'firewall_kept': ('WARNING: a Windows firewall rule {rule} is already there and was not '
                          'changed: check that it lets TCP port {port} in only from {remote}'),
        'firewall_failed': 'WARNING: the Windows firewall rule was not made ({detail}): open TCP '
                           'port {port} to z/OS',
        'done': 'ETAPE is installed.',
        'web': 'Web (this machine only)',
        'user': 'Administrator user',
        'operator_line': 'Operations user',
        'operator_none': 'not made (make one in the web, Users: roles operador and '
                         'admin-librerias)',
        'tunnel': 'Web from another machine (SSH tunnel)',
        'restart': 'Command that restarts the service',
        'restart_none': 'not kept: no service installed (ETAPE_ADMIN_GUIDE.en.md, 2.3)',
        'restart_windows': '{commands} (in PowerShell as an administrator)',
        'config': 'Configuration',
        'tapes': 'Tapes of {lib}',
        'log': 'Server log',
        'token': 'API token file (the tools\' service key)',
        'zosfiles': 'z/OS files',
        'answers': 'Answers of this installation (no password)',
        'service_line': 'Service',
        'start_by_hand': 'Start the server by hand (a test):',
        'service_by_hand': 'As a service, by hand ({who}):',
        'who_root': 'as root',
        'who_admin': 'in PowerShell as an administrator',
        'zos_needs': 'z/OS needs, and this installer does not do (INSTALL.en.md, 2.1):',
        'need_units_sa': ('units {units} in the IODF (HCD_EXAMPLE.txt) and, on IBM Z Development '
                          'and Test Environment, in its device map (DEVMAP_EXAMPLE.txt): {dev} '
                          'tape units, each with its own control unit, no MTL, OFFLINE at IPL; '
                          'their esoteric {esoteric}, which the SMS ACS routines leave without '
                          'a storage class'),
        'need_rmm_sa': 'DFSMSrmm ignores the volumes: OPENRULE VOLUME({prefix}*) TYPE(NORMM) '
                       'OUTPUT(IGNORE) in EDGRMMxx',
        'need_units_lib': ('units {units} in the IODF (HCD_EXAMPLE.txt) and, on IBM Z Development '
                           'and Test Environment, in its device map (DEVMAP_EXAMPLE.txt): {dev} '
                           'tape units, each with its own control unit, in an MTL with LIBRARY-ID '
                           '{lid}; their esoteric {esoteric}; the library {lib} in ISMF, its '
                           'storage group {pool}, the ACS routines and the VLPOOL of RMM'),
        'need_rmm_lib': 'the volumes in RMM: RMM ADDVOLUME {first} COUNT({n}) STATUS(SCRATCH) '
                        'LOCATION({lib}) MEDIATYPE({media}) MEDIANAME({mn}); and, after the first '
                        'ACTIVATE, the jobs SCRDALOC (once) and SCRFULL, which tells the server '
                        'which ones are scratch (NEXT_STEPS.txt, C)',
        'need_exit': 'OAM and DFSMSrmm active before the ACTIVATE',
        'need_ipl': ('It usually needs an IPL with the new IODF (on IBM Z Development and Test '
                     'Environment, also a restart of the environment with the new device map): '
                     'the longest step, start it on the first day'),
        'next': 'Next steps:',
        'next_1': 'Upload {xmit} (the release) in binary to {hlq}.ETAPE.XMIT (INSTALL.en.md, 3).',
        'next_2': 'Submit {path}, with no ETAPESRV running (it holds {hlq}.ETAPE.CONFIG): every '
                  'step RC 0.',
        'next_3': 'SET PROG={sfx}   (for every IPL: PROG={sfx} in IEASYSxx)',
        'next_4': 'S ETAPESRV, then F ETAPESRV,ACTIVATE',
        'next_test': 'Submit {path}, the first test (a scratch tape written and read on '
                     '{esoterics}): every step RC 0.',
        'next_5': 'The web\'s Getting started page checks the rest: {url}',
        'next_fw': 'Open TCP port {port} in this machine\'s firewall only to z/OS ({remote}).',
        'next_secure': 'Only z/OS should reach port {port}: ETAPE_ADMIN_GUIDE.en.md, 4.5.',
        'next_all': ('All of it, with this machine\'s firewall commands and what to do when z/OS '
                     'does not connect: {path}'),
        'jobcard_password': ('never a password in the job card (PASSWORD=): it goes into '
                             'ETAPTEST.jcl, which the web shows to every user, and into '
                             'setup-answers.json.  Leave PASSWORD= out: a job submitted from your '
                             'TSO session runs with your user'),
    },
    'es': {
        'intro': 'Servidor de cintas ETAPE: instalacion guiada.  Intro toma el valor entre '
                 'corchetes.',
        'warning': 'AVISO',
        'mode': ('Libreria: standalone (sin SMS, OAM ni RMM; en z/OS, un esoterico sin clase en '
                 'las ACS y un OPENRULE de RMM) o library (SMS y RMM)'),
        'drive': 'Tipo de unidad (3480, 3490E, 3590)',
        'units': 'Rango de unidades LLLL-HHHH (hasta 256, nunca la 0600)',
        'esoteric': ('Esoterico de z/OS de estas unidades (el UNIT= de los trabajos; 1-8 de A-Z '
                     '0-9 @ # $, una letra primero)'),
        'name': 'Nombre de la libreria (1-8 de A-Z 0-9 @ # $)',
        'name_sms': 'Nombre SMS de la libreria (su LIBRARY= de ETAPECFG)',
        'library_id': 'LIBRARY-ID de su MTL (5 hexadecimales)',
        'scrpool': 'Pools scratch: grupos de almacenamiento SMS, de 1 a 4, con comas',
        'medianame': 'MEDIANAME de RMM de sus volumenes',
        'first': 'Primer VOLSER (seis de A-Z 0-9, acabado en cifras)',
        'count': 'Numero de volumenes (1-10000)',
        'capacity': 'Capacidad de un cartucho en MB (0 sin limite; Intro: la de IBM, {mb} MB)',
        'data': 'Carpeta de datos (configuracion, cintas, logs)',
        'ip': 'Direccion IPv4 por la que z/OS llega a este servidor',
        'port': 'Su puerto (SERVERPORT de ETAPECFG)',
        'sysname': 'Nombre del sistema z/OS: su SYSNAME, 1-8 de A-Z 0-9 @ # $ (por ejemplo SYSA)',
        'addresses': ('Direcciones o redes IPv4 desde las que conecta z/OS, con comas (por '
                      'ejemplo 192.0.2.21 o 192.0.2.0/28; en blanco: cualquier maquina)'),
        'open_any': ('AVISO: sin direcciones de z/OS: cualquier maquina que llegue al puerto '
                     '{port} puede montar, leer, escribir y devolver a scratch las cintas (ETP2 no '
                     'tiene autenticacion).  Dar las direcciones de z/OS ("addresses" del sistema '
                     '{name} en {config}) y que solo z/OS llegue al puerto: ETAPE_ADMIN_GUIDE.md, '
                     '4.5.1.'),
        'system_line': 'Sistema z/OS',
        'system_from': '{name} (SYSTEM={name} en ETAPECFG); ETP2 solo desde {remote}',
        'system_any': '{name} (SYSTEM={name} en ETAPECFG); ETP2 desde CUALQUIER direccion',
        'firewall_line': 'Cortafuegos de Windows',
        'firewall_plan': 'regla {rule}: puerto TCP {port} de entrada, desde {remote}',
        'firewall_plan_off': 'sin cambios (abrir el puerto TCP {port} solo a z/OS)',
        'any_address': 'cualquier direccion',
        'hlq': 'Calificador alto de los data sets de z/OS (hlq.ETAPE.LOADLIB)',
        'proclib': 'PROCLIB para el procedimiento ETAPESRV',
        'parmlib': 'PARMLIB para el miembro PROG{sfx}',
        'loadvol': 'Volumen de la biblioteca de carga, solo si SMS no la gestiona (en blanco: SMS)',
        'admin': 'Usuario administrador (a-z 0-9 . _ -)',
        'operator_user': ('Crear tambien un usuario para trabajar con cintas y librerias (roles '
                          'operador y admin-librerias)'),
        'operator_name': 'Su nombre (a-z 0-9 . _ -)',
        'scrub': ('Repasar todas las cintas del disco cada {days} dias (cada una se lee entera, a '
                  '{rate} MB/s como mucho, cuando no la usa ningun trabajo)'),
        'quarantine': ('Dias que la cuarentena guarda la imagen de una cinta reemplazada o devuelta '
                       'a scratch, antes de que el servidor la BORRE para siempre (7 o mas; 0: no '
                       'borra nunca)'),
        'alerts': ('Adonde enviar los avisos: https://MAQUINA/RUTA (un webhook), o '
                   'udp://MAQUINA, tcp://MAQUINA:PUERTO o tls://MAQUINA (syslog); en blanco: a '
                   'ningun sitio.  Una direccion con un secreto va en un fichero: dejarlo en '
                   'blanco, y ETAPE_ADMIN_GUIDE.md, 8.3'),
        'scrub_line': 'Repaso periodico de las cintas',
        'scrub_on': 'cada {days} dias, a {rate} MB/s como mucho',
        'scrub_off': 'apagado',
        'quarantine_line': 'Cuarentena',
        'quarantine_on': 'el servidor BORRA lo que lleva en ella {days} dias',
        'quarantine_off': 'el servidor no la borra nunca (mirar el disco)',
        'alerts_line': 'Los avisos van a',
        'alerts_none': 'ningun sitio (los ensena la web)',
        'password': 'Contrasena de {name} (12 caracteres o mas): ',
        'again': 'Otra vez: ',
        'mismatch': 'Las dos contrasenas no son iguales.',
        'service': 'Instalar y arrancar el servicio',
        'proceed': 'Seguir',
        'yes_no': ' [S/n]: ',
        'no_yes': ' [s/N]: ',
        'cancelled': 'No se ha hecho nada.',
        'interrupted': 'interrumpido: lo que las lineas de arriba dicen hecho se queda como esta',
        'no_terminal': 'no hay terminal para preguntar: usar --answers FICHERO.json',
        'no_answer': 'sin respuesta (fin de la entrada): usar --answers FICHERO.json',
        'auto_ip': 'no se encuentra una direccion IPv4 de esta maquina: responder zos.server_ip',
        'plan': 'El plan:',
        'plan_units': 'unidades',
        'plan_esoteric': 'esoterico',
        'plan_no_limit': 'sin limite',
        'dry': 'Prueba en seco: no se ha escrito nada.',
        'checks_python': 'Python {version}: hace falta 3.11 o posterior',
        'checks_layout': 'falta {path}: ejecutarlo desde la carpeta de la instalacion de ETAPE',
        'checks_web': 'falta web/dist: la web no se servira (las cintas y la API si)',
        'exists_config': 'ya hay una configuracion de ETAPE en {path}: este instalador solo hace '
                         'instalaciones nuevas y nunca cambia una (sus librerias se cambian desde '
                         'la web o la API; sus sistemas z/OS y las direcciones de estos, en ese '
                         'fichero con el servidor parado: ETAPE_ADMIN_GUIDE.md, 4.2.1; o elegir '
                         'otra carpeta de datos; si la dejo una ejecucion fallida de este '
                         'instalador, sin cintas que hagan falta, borrar la carpeta y repetir)',
        'exists_folder': 'la carpeta {path} no esta vacia: nunca se escribe encima (elegir otra '
                         'carpeta de datos u otro nombre de libreria)',
        'exists_answers': 'el registro de respuestas {path} ya existe: nunca se escribe encima '
                          '(elegir otra carpeta de datos, o guardar ese fichero en otro sitio)',
        'exists_unit': 'el servicio {path} ya existe: no se cambia (usar --no-service, o '
                       'quitarlo antes)',
        'exists_task': 'la tarea programada "{path}" ya existe: no se cambia (usar --no-service, '
                       'o -Uninstall antes)',
        'step_folders': 'Carpetas hechas: {path}',
        'step_config': 'Configuracion escrita: {path}',
        'step_server': 'Servidor temporal en 127.0.0.1:{port} (API) para los volumenes...',
        'step_volumes': 'Libreria {lib}: {n} volumenes {first}-{last} ({media}), {state}',
        'step_user': 'Usuario {name} hecho ({roles}){operator}; el de las herramientas, {tools} '
                     '({troles}), con su clave de servicio en {path}',
        'step_operator': ', y el usuario para operar {name} ({roles}), que cambia la '
                         'contrasena en la primera entrada',
        'step_zos': 'Ficheros de z/OS escritos en {path}',
        'step_service': 'Servicio: {what}',
        'step_ready': 'Esperando hasta {s} s a que el servidor este listo...',
        'acl_failed': 'AVISO: no se han restringido los permisos de {path} ({detail}): solo los '
                      'administradores y usted deberian leerla',
        'acl_kept': 'AVISO: no se han restringido los permisos de {path}: la carpeta ya existia y '
                    'tenia ficheros.  Guarda las cintas, los usuarios y la clave de las '
                    'herramientas: solo el sistema, los administradores y la cuenta del servicio '
                    'deberian leerla.  El paso del servicio los restringe si solo tiene ficheros '
                    'de ETAPE; si no, a mano (guia de instalacion, 5.3)',
        'service_skipped': 'no instalado (--no-service)',
        'service_off': 'no instalado (respuesta "service": false)',
        'service_cannot': 'no instalado: {why}',
        'why_not_root': 'hace falta root (sudo)',
        'why_no_systemd': 'esta maquina no tiene systemd',
        'why_not_admin': 'hace falta un PowerShell o una consola "Ejecutar como administrador"',
        'why_python_one_user': ('{python} esta instalado para un solo usuario: la cuenta del '
                                'servicio no lo puede ejecutar (instalar Python para todos los '
                                'usuarios)'),
        'why_platform': 'solo estan preparados Linux con systemd y Windows',
        'why_spaces': 'una ruta tiene blancos, que las lineas de systemd no toman tal cual',
        'why_unreadable': 'la cuenta {user} no puede leer {path} (poner ETAPE en /opt/etape)',
        'unit_network': ('AVISO: {path}, con la configuracion dentro, esta en almacenamiento de '
                         'red: para que el servicio la espere al arrancar la maquina, anadir las '
                         'lineas de ETAPE_ADMIN_GUIDE.md, 4.3.2'),
        'service_done': 'instalado y arrancado ({how})',
        'ready_ok': '/api/v1/ready: OK, el servidor sirve cintas',
        'ready_not': '/api/v1/ready: NO LISTO tras {s} s: {detail} (ver el log: {log})',
        'firewall_done': 'Cortafuegos de Windows: puerto TCP {port} abierto a {remote} (regla '
                         '{rule})',
        'firewall_kept': ('AVISO: ya hay una regla {rule} en el cortafuegos de Windows y no se ha '
                          'cambiado: comprobar que solo deja entrar al puerto TCP {port} desde '
                          '{remote}'),
        'firewall_failed': 'AVISO: no se ha hecho la regla del cortafuegos de Windows ({detail}): '
                           'abrir el puerto TCP {port} a z/OS',
        'done': 'ETAPE esta instalado.',
        'web': 'Web (solo esta maquina)',
        'user': 'Usuario administrador',
        'operator_line': 'Usuario para operar',
        'operator_none': 'no hecho (crearlo en la web, Usuarios: roles operador y '
                         'admin-librerias)',
        'tunnel': 'Web desde otra maquina (tunel SSH)',
        'restart': 'Orden que reinicia el servicio',
        'restart_none': 'no se guarda: no se instalo el servicio (ETAPE_ADMIN_GUIDE.md, 2.3)',
        'restart_windows': '{commands} (en PowerShell como administrador)',
        'config': 'Configuracion',
        'tapes': 'Cintas de {lib}',
        'log': 'Log del servidor',
        'token': 'Fichero del token de la API (la clave de servicio de las herramientas)',
        'zosfiles': 'Ficheros de z/OS',
        'answers': 'Respuestas de esta instalacion (sin contrasena)',
        'service_line': 'Servicio',
        'start_by_hand': 'Arrancar el servidor a mano (una prueba):',
        'service_by_hand': 'Como servicio, a mano ({who}):',
        'who_root': 'como root',
        'who_admin': 'en PowerShell como administrador',
        'zos_needs': 'Lo que z/OS necesita y este instalador no hace (INSTALL.md, 2.1):',
        'need_units_sa': ('las unidades {units} en el IODF (HCD_EXAMPLE.txt) y, en IBM Z '
                          'Development and Test Environment, en su mapa de dispositivos '
                          '(DEVMAP_EXAMPLE.txt): unidades de cinta {dev}, cada una con su unidad '
                          'de control, sin MTL, OFFLINE en el IPL; su esoterico {esoteric}, que '
                          'las ACS de SMS dejen sin clase de almacenamiento'),
        'need_rmm_sa': 'que DFSMSrmm ignore los volumenes: OPENRULE VOLUME({prefix}*) TYPE(NORMM) '
                       'OUTPUT(IGNORE) en EDGRMMxx',
        'need_units_lib': ('las unidades {units} en el IODF (HCD_EXAMPLE.txt) y, en IBM Z '
                           'Development and Test Environment, en su mapa de dispositivos '
                           '(DEVMAP_EXAMPLE.txt): unidades de cinta {dev}, cada una con su unidad '
                           'de control, en una MTL con LIBRARY-ID {lid}; su esoterico {esoteric}; '
                           'la libreria {lib} en ISMF, su grupo de almacenamiento {pool}, las ACS '
                           'y el VLPOOL de RMM'),
        'need_rmm_lib': 'los volumenes en RMM: RMM ADDVOLUME {first} COUNT({n}) STATUS(SCRATCH) '
                        'LOCATION({lib}) MEDIATYPE({media}) MEDIANAME({mn}); y, despues del primer '
                        'ACTIVATE, los trabajos SCRDALOC (una vez) y SCRFULL, que dice al servidor '
                        'cuales son scratch (NEXT_STEPS.txt, C)',
        'need_exit': 'OAM y DFSMSrmm activos antes del ACTIVATE',
        'need_ipl': ('Suele pedir un IPL con el IODF nuevo (en IBM Z Development and Test '
                     'Environment, ademas reiniciar el entorno con el mapa de dispositivos '
                     'nuevo): es el paso mas largo, empezarlo el primer dia'),
        'next': 'Siguientes pasos:',
        'next_1': 'Subir {xmit} (la release) en binario a {hlq}.ETAPE.XMIT (INSTALL.md, 3).',
        'next_2': 'Lanzar {path}, sin ningun ETAPESRV activo (tiene {hlq}.ETAPE.CONFIG): todos '
                  'los pasos RC 0.',
        'next_3': 'SET PROG={sfx}   (para cada IPL: PROG={sfx} en IEASYSxx)',
        'next_4': 'S ETAPESRV y despues F ETAPESRV,ACTIVATE',
        'next_test': 'Lanzar {path}, la primera prueba (escribe y lee una cinta scratch en '
                     '{esoterics}): todos los pasos RC 0.',
        'next_5': 'La pagina Puesta en marcha de la web comprueba el resto: {url}',
        'next_fw': 'Abrir el puerto TCP {port} en el cortafuegos de esta maquina solo a z/OS '
                   '({remote}).',
        'next_secure': 'Solo z/OS deberia llegar al puerto {port}: ETAPE_ADMIN_GUIDE.md, 4.5.',
        'next_all': ('Todo, con las ordenes del cortafuegos de esta maquina y que hacer si z/OS '
                     'no conecta: {path}'),
        'jobcard_password': ('nunca una contrasena en la tarjeta JOB (PASSWORD=): va a '
                             'ETAPTEST.jcl, que la web ensena a todo usuario, y a '
                             'setup-answers.json.  Quite PASSWORD=: un trabajo sometido desde su '
                             'sesion de TSO corre con su usuario'),
    },
}


class Talk:
    def __init__(self, language, out=None, err=None):
        self.language = language if language in TEXT else 'en'
        self.out = out or sys.stdout
        self.err = err or sys.stderr

    def t(self, key, **values):
        return TEXT[self.language][key].format(**values)

    def say(self, text=''):
        print(text, file=self.out, flush=True)


def detect_language(environ=None):
    """'es' when the locale or the environment is Spanish, else 'en'."""
    environ = os.environ if environ is None else environ
    names = [environ.get(k, '') for k in ('LC_ALL', 'LC_MESSAGES', 'LANG', 'LANGUAGE')]
    try:
        names.append(locale.getlocale()[0] or '')
    except (ValueError, TypeError):
        pass
    for name in names:
        low = (name or '').lower()
        if low.startswith('es') or low.startswith('spanish'):
            return 'es'
        if low and low not in ('c', 'posix', 'c.utf-8'):
            return 'en'
    return 'en'


# -- the answers, one by one ------------------------------------------------------

def _text(value, where):
    if value is None or isinstance(value, (dict, list, bool)):
        raise AnswerError(f'{where}: a text is expected')
    return str(value).strip()


def check_mode(value, where='mode'):
    text = _text(value, where).lower()
    if text in ('standalone', 'stand-alone', 'sa'):
        return 'standalone'
    if text in ('library', 'sms', 'rmm'):
        return 'library'
    raise AnswerError(f'{where}: standalone or library')


def check_drive(value, where='drive_type'):
    text = _text(value, where).upper()
    if text == '3490':
        text = '3490E'
    if text not in DRIVES:
        raise AnswerError(f'{where}: 3480, 3490E or 3590')
    return text


def check_units(value, where='units', mode=None):
    """LLLL-HHHH, at most 256 units; in a library of SMS (mode "library")
    32 at most, its MTL's (IEA437I)."""
    from etape_zosgen import MTL_UNITS
    text = _text(value, where).upper()
    if re.fullmatch(r'[0-9A-F]{4}', text):
        text = f'{text}-{text}'
    match = re.fullmatch(r'([0-9A-F]{4})-([0-9A-F]{4})', text)
    if not match:
        raise AnswerError(f'{where}: LLLL-HHHH, four hexadecimal digits each')
    low, high = int(match.group(1), 16), int(match.group(2), 16)
    if low == 0 or high < low:
        raise AnswerError(f'{where}: 0001-FFFF, the first not above the last')
    if low <= 0x600 <= high:
        raise AnswerError(f'{where}: never 0600 (the control session with the server)')
    if high - low + 1 > 256:
        raise AnswerError(f'{where}: {high - low + 1} units, at most 256')
    if mode == 'library' and high - low + 1 > MTL_UNITS:
        raise AnswerError(f'{where}: a library (MTL) takes at most {MTL_UNITS} units (IEA437I): '
                          f'split it into libraries of {MTL_UNITS} units')
    return text


def check_esoteric(value, where='esoteric'):
    """The z/OS esoteric of a library's units (UNITNAME of HCD; the UNIT=
    of the jobs): 1-8 of A-Z 0-9 @ # $, a letter or @ # $ first."""
    import etape_zosgen
    text = _text(value, where).upper()
    if not etape_zosgen.ESOTERIC.fullmatch(text):
        raise AnswerError(f'{where}: 1-8 of A-Z 0-9 @ # $, a letter or @ # $ first')
    return text


def check_library_name(value, where='name'):
    text = _text(value, where).upper()
    if not LIBRARY_NAME.fullmatch(text):
        raise AnswerError(f'{where}: 1-8 of A-Z 0-9 @ # $, not a digit first')
    return text


def check_library_id(value, where='library_id'):
    text = _text(value, where).upper()
    if not re.fullmatch(r'[0-9A-F]{5}', text):
        raise AnswerError(f'{where}: five hexadecimal digits (HCD, ISMF)')
    return text


def check_scrpool(value, where='scrpool'):
    pools = [p.strip().upper() for p in _text(value, where).split(',') if p.strip()]
    if not 1 <= len(pools) <= 4 or not all(LIBRARY_NAME.fullmatch(p) for p in pools):
        raise AnswerError(f'{where}: 1 to 4 SMS storage groups, with commas')
    return ','.join(pools)


def check_medianame(value, where='medianame'):
    text = _text(value, where).upper()
    if not NAME8.fullmatch(text):
        raise AnswerError(f'{where}: 1-8 of A-Z 0-9 @ # $')
    return text


def check_volser(value, where='first_volume'):
    text = _text(value, where).upper()
    if not VOLSER.fullmatch(text):
        raise AnswerError(f'{where}: six of A-Z 0-9')
    return text


def check_count(value, where='volumes'):
    from etape_zosgen import MAX_VOLUMES
    if isinstance(value, bool):
        raise AnswerError(f'{where}: a number, 1 to {MAX_VOLUMES}')
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if not isinstance(value, int) or not 1 <= value <= MAX_VOLUMES:
        raise AnswerError(f'{where}: a number, 1 to {MAX_VOLUMES}')
    return value


def volumes_of(first, count, where='first_volume'):
    """The VOLSERs from first up (its numeric suffix counts), as the API's
    {"first", "count"} makes them."""
    digits = re.search(r'[0-9]*$', first).group()
    if count == 1:
        return [first]
    if not digits or int(digits) + count > 10 ** len(digits):
        raise AnswerError(f'{where}: {first} has no numeric suffix for {count} volumes')
    head = first[:len(first) - len(digits)]
    return [f'{head}{n:0{len(digits)}d}' for n in range(int(digits), int(digits) + count)]


def check_media(value, drive, where='media'):
    media = DRIVES[drive][0]
    if value is None or value == '':
        return media[0]
    text = _text(value, where).upper()
    if text not in media:
        raise AnswerError(f'{where}: {" or ".join(media)} on {drive} drives')
    return text


def ibm_capacity(drive, media):
    from per_drive_policy import IBM_CAPACITY, MEDIA_NAME
    return IBM_CAPACITY[(drive, MEDIA_NAME[media])]


def check_capacity(value, drive, where='capacity_mb'):
    """MB (decimal, as IBM's table), None for IBM's; 0 no limit.  A custom
    one never below 16 of the drive's longest blocks (ETAPE_ADMIN_GUIDE
    6.6), nor above 4 TB."""
    if value is None or (isinstance(value, str) and value.strip() == ''):
        return None
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise AnswerError(f'{where}: MB, 0 (no limit) or more; null for IBM\'s')
    from aws_format import MAX_BLOCK, MAX_BLOCK_3590
    from per_drive_policy import MAX_CAPACITY
    least = -(-16 * (MAX_BLOCK_3590 if drive == '3590' else MAX_BLOCK) // 1_000_000)
    if value and value < least:
        raise AnswerError(f'{where}: 0 (no limit) or at least {least} MB on {drive} drives')
    if value * 1_000_000 > MAX_CAPACITY:
        raise AnswerError(f'{where}: at most {MAX_CAPACITY // 1_000_000} MB')
    return value


def check_folder(value, where='data_folder'):
    text = _text(value, where)
    if not text:
        raise AnswerError(f'{where}: a folder')
    return Path(os.path.expandvars(os.path.expanduser(text))).resolve()


def check_port(value, where='port'):
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
        raise AnswerError(f'{where}: 1-65535')
    return value


def check_ip(value, where='zos.server_ip', detect=None, none_found=None):
    """none_found: what to say when "auto" finds no address (the
    installation's language: TEXT's auto_ip)."""
    text = _text(value, where)
    if text.lower() == 'auto':
        found = (detect or primary_ipv4)()
        if found is None:
            raise AnswerError(none_found or TEXT['en']['auto_ip'])
        text = found
    try:
        address = ipaddress.IPv4Address(text)
    except ValueError:
        raise AnswerError(f'{where}: an IPv4 address (or "auto")') from None
    if int(address) == 0:
        raise AnswerError(f'{where}: not 0.0.0.0')
    return str(address)


def check_sysname(value, where='zos.sysname'):
    """The z/OS system's name: what its HELO says (its SYSNAME, or the
    SYSTEM= of the ETAPECFG written here), the server's "systems" name."""
    from etape_zosgen import SYSTEM_NAME
    if value is None or (isinstance(value, str) and not value.strip()):
        raise AnswerError(f'{where}: the name of the z/OS system is needed: its SYSNAME, '
                          'for example SYSA')
    text = _text(value, where).upper()
    if not SYSTEM_NAME.fullmatch(text):
        raise AnswerError(f'{where}: 1-8 of A-Z 0-9 @ # $ (its SYSNAME, for example SYSA)')
    return text


def check_addresses(value, where='zos.addresses'):
    """The IPv4 addresses or networks z/OS connects from: a list, or a text
    with commas; none ([] or blank) is allowed and warned about.  Each an
    address or a network with no host bits, as the server's "addresses"
    takes them (ETAPE_ADMIN_GUIDE 4.2.1); normalised, each once."""
    from etape_zosgen import MAX_ADDRESSES
    if value is None:
        items = []
    elif isinstance(value, str):
        items = [part.strip() for part in value.split(',') if part.strip()]
    elif isinstance(value, list) and all(isinstance(item, str) for item in value):
        items = [item.strip() for item in value if item.strip()]
    else:
        raise AnswerError(f'{where}: IPv4 addresses or networks, a list ([] for none)')
    if len(items) > MAX_ADDRESSES:
        raise AnswerError(f'{where}: at most {MAX_ADDRESSES} addresses or networks')
    out = []
    for item in items:
        try:
            network = ipaddress.IPv4Network(item, strict=True)
        except ValueError:
            raise AnswerError(f'{where}: {item}: an IPv4 address, or a network with no host bits '
                              '(192.0.2.0/28)') from None
        if network.prefixlen == 0:
            raise AnswerError(f'{where}: {item} is every address: leave it blank instead')
        if int(network.network_address) == 0:
            raise AnswerError(f'{where}: {item}: not 0.0.0.0')
        text = str(network.network_address) if network.prefixlen == 32 else str(network)
        if text not in out:
            out.append(text)
    return out


def check_bool(value, where):
    if isinstance(value, bool):
        return value
    raise AnswerError(f'{where}: true or false')


def check_user(value, where='admin.name'):
    from per_drive_users import AuthError, check_name
    text = _text(value, where)
    try:
        name = check_name(text)
    except AuthError as exc:
        raise AnswerError(f'{where}: {exc.message}') from None
    if name == TOOLS_USER:
        raise AnswerError(f'{where}: {TOOLS_USER} is the tools\' own user, which this installer '
                          'makes: choose another name')
    return name


def check_roles(value, where='admin.roles', needs=SECURITY_ROLE):
    """Roles of per_drive_users; the first user's with admin-seguridad
    (needs), the operations user's with any."""
    from per_drive_users import ROLES
    if (not isinstance(value, list) or not value or any(not isinstance(r, str) for r in value)
            or any(r not in ROLES for r in value)):
        raise AnswerError(f'{where}: a list of {", ".join(sorted(ROLES))}')
    if needs is not None and needs not in value:
        raise AnswerError(f'{where}: the first user needs {needs} (it manages the users)')
    return sorted(set(value))


def check_operator_name(value, admin, where='operator.name'):
    """The operations user's name: a user name, not the first user's nor
    the tools' own."""
    name = check_user(value, where)
    if name == admin:
        raise AnswerError(f'{where}: {name} is the administrator user: choose another name')
    return name


def check_scrub(value, where='image_scrub'):
    """The server's "image_scrub", or None: off."""
    from per_drive_config import _image_scrub
    try:
        _image_scrub(value)
    except ValueError as exc:
        raise AnswerError(f'{where}: {exc}') from None
    return None if value is None else dict(value)


def check_quarantine(value, where='quarantine_days'):
    """The days until the server deletes what is in the quarantine, or None
    (0, null): never.  The server takes less than a week, but not from here:
    a tape may be missed only days after it was returned."""
    text = '0' if value is None else _text(value, where)
    if text == '0':
        return None
    if not re.fullmatch(r'[0-9]{1,4}', text) or not MIN_QUARANTINE_DAYS <= int(text) <= 3660:
        raise AnswerError(f'{where}: {MIN_QUARANTINE_DAYS} to 3660 days, or 0: it never deletes')
    return int(text)


def _destinations(value, base):
    from per_drive_alertconfig import alerts_configuration
    try:
        return alerts_configuration(value, base).destinations
    except ValueError as exc:
        text = str(exc)
        raise AnswerError(text if text.startswith('alerts') else f'alerts: {text}') from None


def check_alerts(value, base):
    """The server's "alerts" (ETAPE_ADMIN_GUIDE 8.3), or None: sent nowhere."""
    _destinations(value, base)
    return None if value is None else dict(value)


def check_alert_address(value):
    """The "alerts" with one destination, of its address: a webhook's, or a
    syslog's as TRANSPORT://HOST:PORT.  Never with a secret: that is the
    server's secrets_file, which this does not write."""
    from per_drive_alertconfig import SYSLOG_PORTS
    text = _text(value or '', 'alerts')
    if not text:
        return None
    transport = text.partition('://')[0].lower()
    entry = {'name': 'webhook', 'type': 'webhook', 'url': text}
    if transport in SYSLOG_PORTS:
        try:
            parts = urllib.parse.urlsplit(text)
            host, port = parts.hostname, parts.port
        except ValueError:
            host = None
        if not host or parts.path.strip('/') or parts.query or '@' in parts.netloc:
            raise AnswerError(f'alerts: {transport}://HOST or {transport}://HOST:PORT')
        entry = {'name': 'syslog', 'type': 'syslog', 'host': host, 'transport': transport}
        if port is not None:
            entry['port'] = port
    return check_alerts({'destinations': [entry]}, Path('.'))


def shown_destination(one):
    """A destination without what may be a secret of it: the path of its url."""
    from per_drive_alertconfig import webhook_address
    if one.type == 'syslog':
        host = f'[{one.host}]' if ':' in one.host else one.host
        return f'{one.transport}://{host}:{one.port}'
    if one.url is None:
        return one.secrets_file.name
    return webhook_address(one.url, one.allow_http).target


def check_password(password, name, where='password'):
    """The rules of the server for a password of the user `name` (design 182)."""
    from per_drive_passwords import PasswordRules, problem
    wrong = problem(password, name, PasswordRules())
    if wrong:
        raise AnswerError(f'{where}: {wrong}')
    return password


def primary_ipv4():
    """This machine's IPv4 address on its default route: a UDP socket
    connected to a documentation address (no packet is sent) says which
    address the system would use.  None when there is none."""
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(('192.0.2.1', 9))
            address = probe.getsockname()[0]
        finally:
            probe.close()
    except OSError:
        return None
    if address.startswith('0.') or address.startswith('127.'):
        return None
    return address


def ssh_user(environ=None):
    """The user of the SSH tunnel's command: who runs the installer (the
    one behind sudo), or USER to be filled in (root, SYSTEM or a name the
    command line would not take as it is)."""
    environ = os.environ if environ is None else environ
    name = environ.get('SUDO_USER') or ''
    if not name:
        try:
            name = getpass.getuser()
        except (OSError, KeyError, ImportError):
            name = ''
    if name.lower() in ('', 'root', 'system') or not SSH_USER.fullmatch(name):
        return 'USER'
    return name


def tunnel_command(answers):
    """The SSH tunnel to the web from another machine (the API listens on
    127.0.0.1 only)."""
    api = answers['api_port']
    return f'ssh -L {api}:127.0.0.1:{api} {ssh_user()}@{answers["zos"]["server_ip"]}'


def default_data_folder():
    if os.name == 'nt':
        return Path(os.environ.get('ProgramData', r'C:\ProgramData')) / 'ETAPE'
    if hasattr(os, 'geteuid') and os.geteuid() == 0:
        return Path('/srv/etape')
    return Path.home() / 'etape'


def _keys(data, allowed, required, where):
    if not isinstance(data, dict):
        raise AnswerError(f'{where or "the answers"}: a JSON object is expected')
    prefix = f'{where}.' if where else ''
    for key in sorted(set(data) - allowed, key=str):
        if key == 'password':
            raise AnswerError(f'{prefix}password: never a password in the answers: '
                              '"password_file" (admin, operator) or --password-stdin')
        close = difflib.get_close_matches(str(key), sorted(allowed), n=1)
        hint = f' (did you mean "{close[0]}"?)' if close else ''
        raise AnswerError(f'{prefix}{key}: not an answer of this installer{hint}')
    missing = sorted(required - set(data))
    if missing:
        raise AnswerError(f'{prefix}{missing[0]}: missing answer')


def check_answers(raw, detect=None, language=None):
    """The answers of a file (or of the questions), every one checked and
    normalised; AnswerError naming the first that is wrong or missing
    (language: that of the few texts it says in the installation's
    language, the answers' own by default)."""
    _keys(raw, TOP_KEYS, TOP_REQUIRED, '')
    given = raw.get('language')
    words = TEXT[next((one for one in (language, given) if isinstance(one, str) and one in TEXT),
                      'en')]
    answers = {
        'language': raw.get('language') if raw.get('language') in TEXT else None,
        'data_folder': check_folder(raw['data_folder']),
        'port': check_port(raw['port'], 'port'),
        'api_port': check_port(raw.get('api_port', DEFAULT_API_PORT), 'api_port'),
        'service': check_bool(raw['service'], 'service'),
    }
    if raw.get('language') not in (None, *TEXT):
        raise AnswerError('language: en or es')
    if answers['api_port'] == answers['port']:
        raise AnswerError('api_port: not the port of ETP2')
    libraries = raw['libraries']
    if not isinstance(libraries, list) or not 1 <= len(libraries) <= 8:
        raise AnswerError('libraries: a list of 1 to 8 libraries')
    answers['libraries'] = []
    names, volumes, esoterics = set(), set(), {}
    for index, entry in enumerate(libraries):
        where = f'libraries[{index}]'
        if not isinstance(entry, dict):
            raise AnswerError(f'{where}: a JSON object is expected')
        mode = check_mode(entry.get('mode'), f'{where}.mode') if 'mode' in entry else None
        _keys(entry, LIBRARY_KEYS,
              LIBRARY_REQUIRED | (RMM_REQUIRED if mode == 'library' else set()), where)
        drive = check_drive(entry['drive_type'], f'{where}.drive_type')
        lib = {'name': check_library_name(entry['name'], f'{where}.name'), 'mode': mode,
               'drive_type': drive,
               'units': check_units(entry['units'], f'{where}.units', mode),
               # None: its default (tools/etape_zosgen.py, ETAPESA or ETAPESMS...)
               'esoteric': (check_esoteric(entry['esoteric'], f'{where}.esoteric')
                            if entry.get('esoteric') not in (None, '') else None),
               'first_volume': check_volser(entry['first_volume'], f'{where}.first_volume'),
               'volumes': check_count(entry['volumes'], f'{where}.volumes'),
               'media': check_media(entry.get('media'), drive, f'{where}.media'),
               'capacity_mb': check_capacity(entry['capacity_mb'], drive, f'{where}.capacity_mb')}
        if mode == 'library':
            lib['library_id'] = check_library_id(entry['library_id'], f'{where}.library_id')
            lib['scrpool'] = check_scrpool(entry['scrpool'], f'{where}.scrpool')
            lib['medianame'] = check_medianame(entry['medianame'], f'{where}.medianame')
        elif RMM_REQUIRED & set(entry):
            raise AnswerError(f'{where}.{sorted(RMM_REQUIRED & set(entry))[0]}: only for mode '
                              '"library"')
        listed = volumes_of(lib['first_volume'], lib['volumes'], f'{where}.first_volume')
        if lib['name'] in names:
            raise AnswerError(f'{where}.name: {lib["name"]} twice')
        clash = volumes & set(listed)
        if clash:
            raise AnswerError(f'{where}.first_volume: {min(clash)} is another library\'s too')
        if lib['esoteric'] in esoterics:
            raise AnswerError(f'{where}.esoteric: {lib["esoteric"]} is '
                              f'libraries[{esoterics[lib["esoteric"]]}]\'s too')
        if lib['esoteric'] is not None:
            esoterics[lib['esoteric']] = index
        names.add(lib['name'])
        volumes |= set(listed)
        answers['libraries'].append(lib)
    admin = raw['admin']
    _keys(admin, ADMIN_KEYS, ADMIN_REQUIRED, 'admin')
    answers['admin'] = {'name': check_user(admin['name']),
                        'roles': check_roles(admin.get('roles', list(DEFAULT_ROLES))),
                        'password_file': None}
    if admin.get('password_file') is not None:
        answers['admin']['password_file'] = check_folder(admin['password_file'],
                                                         'admin.password_file')
    # The operations user (optional; without it none is made): operador
    # and admin-librerias by default, the one who works with the tapes.
    operator = raw.get('operator')
    answers['operator'] = None
    if operator is not None:
        _keys(operator, OPERATOR_KEYS, OPERATOR_REQUIRED, 'operator')
        answers['operator'] = {
            'name': check_operator_name(operator['name'], answers['admin']['name']),
            'roles': check_roles(operator.get('roles', list(DEFAULT_OPERATOR_ROLES)),
                                 'operator.roles', needs=None),
            'password_file': None}
        if operator.get('password_file') is not None:
            answers['operator']['password_file'] = check_folder(operator['password_file'],
                                                                'operator.password_file')
    answers['image_scrub'] = check_scrub(raw.get('image_scrub'))
    answers['quarantine_days'] = check_quarantine(raw.get('quarantine_days'))
    answers['alerts'] = check_alerts(raw.get('alerts'), answers['data_folder'])
    zos = raw['zos']
    _keys(zos, ZOS_KEYS, ZOS_REQUIRED, 'zos')
    answers['zos'] = {'hlq': zos['hlq'], 'proclib': zos['proclib'], 'parmlib': zos['parmlib'],
                      'prog_suffix': zos.get('prog_suffix', DEFAULT_SUFFIX),
                      'loadlib_volume': zos['loadlib_volume'] or '',
                      'server_ip': check_ip(zos['server_ip'], detect=detect,
                                            none_found=words['auto_ip']),
                      'sysname': check_sysname(zos['sysname']),
                      'addresses': check_addresses(zos['addresses'])}
    # The Windows firewall rule: only with addresses unless the answers ask
    # for it (then from any address, and the plan says so).
    answers['firewall'] = check_bool(raw.get('firewall', bool(answers['zos']['addresses'])),
                                     'firewall')
    if zos.get('jobcard') is not None:
        card = zos['jobcard']
        if (not isinstance(card, list) or not card
                or any(not isinstance(line, str) or not line.startswith('//') or len(line) > 71
                       for line in card)):
            raise AnswerError('zos.jobcard: a list of JCL lines (//..., 71 columns at most)')
        if any(JOBCARD_PASSWORD.search(line) for line in card):
            raise AnswerError(f'zos.jobcard: {words["jobcard_password"]}')
        answers['zos']['jobcard'] = card
    checked = zos_answers(answers)          # the z/OS side checked now, before anything
    answers['zos'].update({k: checked[k] for k in ('hlq', 'proclib', 'parmlib', 'prog_suffix',
                                                    'loadlib_volume')})
    for lib, one in zip(answers['libraries'], checked['ranges']):
        lib['esoteric'] = one['esoteric']   # a default made explicit (the record keeps it)
    return answers


def zos_answers(answers, language=None):
    """The "zos" object of tools/etape_zosgen.py, checked and normalised
    (its check()); language: NEXT_STEPS.txt's (the installation's)."""
    import etape_zosgen
    ranges = []
    for lib in answers['libraries']:
        one = {'units': lib['units'], 'drive_type': lib['drive_type'],
               'standalone': lib['mode'] == 'standalone', 'esoteric': lib.get('esoteric'),
               'first_volume': lib['first_volume'], 'volumes': lib['volumes'],
               'media': lib['media']}
        if lib['mode'] == 'library':
            one.update(library=lib['name'], medianame=lib['medianame'], scrpool=lib['scrpool'],
                       library_id=lib['library_id'])
        ranges.append(one)
    zos = answers['zos']
    given = {'hlq': zos['hlq'], 'proclib': zos['proclib'], 'parmlib': zos['parmlib'],
             'prog_suffix': zos['prog_suffix'], 'loadlib_volume': zos['loadlib_volume'],
             'server_ip': zos['server_ip'], 'server_port': answers['port'],
             'system': zos['sysname'],
             'rmm_exit': any(lib['mode'] == 'library' for lib in answers['libraries']),
             'language': language or answers.get('language') or 'en',
             'api_port': answers['api_port'], 'addresses': list(zos['addresses']),
             'ssh': f'{ssh_user()}@{zos["server_ip"]}',
             'ranges': ranges}
    try:
        return etape_zosgen.check(given)
    except etape_zosgen.AnswerError as exc:
        raise AnswerError(f'zos: {exc}') from None


def alerts_record(alerts):
    """The "alerts" for the next machine, or None: without a webhook whose
    address has a path, which may be the secret of it (that of a chat is)."""
    from per_drive_alertconfig import webhook_address
    if alerts is None:
        return None
    kept = [one for one in alerts.get('destinations', []) if one.get('url') is None
            or webhook_address(one['url'], allow_http=True).path == '/']
    return {**{key: value for key, value in alerts.items() if key != 'destinations'},
            **({'destinations': kept} if kept else {})} or None


def answers_record(answers):
    """The answers as a file of this installer takes them, without the
    password (setup-answers.json): the same installation elsewhere."""
    libraries = []
    for lib in answers['libraries']:
        one = {k: lib[k] for k in ('name', 'mode', 'drive_type', 'units', 'esoteric',
                                   'first_volume', 'volumes', 'media', 'capacity_mb')}
        if lib['mode'] == 'library':
            one.update({k: lib[k] for k in ('library_id', 'scrpool', 'medianame')})
        libraries.append(one)
    zos = {k: answers['zos'][k] for k in ('hlq', 'proclib', 'parmlib', 'prog_suffix',
                                          'loadlib_volume', 'server_ip', 'sysname', 'addresses')}
    if 'jobcard' in answers['zos']:
        zos['jobcard'] = answers['zos']['jobcard']
    record = {'language': answers['language'], 'data_folder': str(answers['data_folder']),
              'port': answers['port'], 'api_port': answers['api_port'],
              'service': answers.get('service_answer', answers['service']),
              'firewall': answers['firewall'],
              'libraries': libraries,
              'admin': {'name': answers['admin']['name'], 'roles': answers['admin']['roles']}}
    if answers.get('operator') is not None:
        record['operator'] = {'name': answers['operator']['name'],
                              'roles': answers['operator']['roles']}
    protections = {**{key: answers[key] for key in PROTECTIONS},
                   'alerts': alerts_record(answers['alerts'])}
    record.update({key: value for key, value in protections.items() if value is not None})
    record['zos'] = zos
    return record


def read_answers(path):
    try:
        text = Path(path).read_text(encoding='utf-8-sig')
    except OSError as exc:
        raise AnswerError(f'{path}: not readable ({exc.__class__.__name__})') from None
    try:
        return json.loads(text)
    except ValueError as exc:
        raise AnswerError(f'{path}: not JSON ({exc})') from None


# -- the questions ----------------------------------------------------------------

class Asker:
    """The questions, on a terminal: each with its default; a wrong answer
    is said and asked again."""

    def __init__(self, talk, ask=input, secret=getpass.getpass):
        self.talk, self.ask, self.secret = talk, ask, secret

    def _read(self, prompt):
        try:
            return self.ask(prompt)
        except EOFError:
            raise SetupError(self.talk.t('no_answer')) from None

    def value(self, key, default, check, shown=None, **words):
        prompt = self.talk.t(key, **words)
        if shown is None:
            shown = '' if default is None else str(default)
        shown = f' [{shown}]' if shown != '' else ''
        while True:
            raw = self._read(f'{prompt}{shown}: ').strip()
            try:
                return check(raw if raw else default)
            except AnswerError as exc:
                self.talk.say(f'  {str(exc).split(": ", 1)[-1]}')

    def yes(self, key, default=True, **words):
        while True:
            raw = self._read(self.talk.t(key, **words)
                             + self.talk.t('yes_no' if default else 'no_yes'))
            raw = raw.strip().lower()
            if not raw:
                return default
            if raw in ('y', 'yes', 's', 'si'):
                return True
            if raw in ('n', 'no'):
                return False

    def password(self, name):
        while True:
            try:
                first = self.secret(self.talk.t('password', name=name))
                again = self.secret(self.talk.t('again'))
            except EOFError:
                raise SetupError(self.talk.t('no_answer')) from None
            if first != again:
                self.talk.say(f'  {self.talk.t("mismatch")}')
                continue
            try:
                return check_password(first, name)
            except AnswerError as exc:
                self.talk.say(f'  {str(exc).split(": ", 1)[-1]}')


def interview(asker, detect=None):
    """The questions of the quick start (and of a library of RMM), as the
    raw answers check_answers takes."""
    talk = asker.talk
    talk.say(talk.t('intro'))
    mode = asker.value('mode', 'standalone', check_mode)
    drive = asker.value('drive', '3490E', check_drive)
    media, prefix, medianame = DRIVES[drive]
    import etape_zosgen
    lib = {'mode': mode, 'drive_type': drive,
           'units': asker.value('units', DEFAULT_UNITS, lambda v: check_units(v, mode=mode))}
    lib['esoteric'] = asker.value('esoteric',
                                  etape_zosgen.default_esoteric(1, mode == 'standalone'),
                                  check_esoteric)
    if mode == 'standalone':
        lib['name'] = asker.value('name', 'LIBSA', check_library_name)
    else:
        lib['name'] = asker.value('name_sms', 'LIB' + drive[:4], check_library_name)
        lib['library_id'] = asker.value('library_id', None, check_library_id)
        lib['scrpool'] = asker.value('scrpool', 'SG' + drive[:4], check_scrpool)
        lib['medianame'] = asker.value('medianame', medianame, check_medianame)
    while True:
        lib['first_volume'] = asker.value('first', f'{prefix}0000', check_volser)
        lib['volumes'] = asker.value('count', DEFAULT_COUNT, check_count)
        try:
            volumes_of(lib['first_volume'], lib['volumes'])
            break
        except AnswerError as exc:
            talk.say(f'  {str(exc).split(": ", 1)[-1]}')
    mb = ibm_capacity(drive, media[0]) // 1_000_000
    lib['capacity_mb'] = asker.value('capacity', None, lambda v: check_capacity(v, drive),
                                     shown='IBM', mb=mb)
    raw = {'libraries': [lib],
           'data_folder': str(asker.value('data', str(default_data_folder()), check_folder)),
           'zos': {}}
    found = (detect or primary_ipv4)()
    raw['zos']['server_ip'] = asker.value('ip', found, lambda v: check_ip(
        v or '', detect=detect, none_found=asker.talk.t('auto_ip')))
    raw['port'] = asker.value('port', DEFAULT_PORT, check_port)
    # Who may connect: the z/OS system's name (no default: it is that
    # system's) and the addresses it connects from (blank: any, warned).
    raw['zos']['sysname'] = asker.value('sysname', None, check_sysname)
    raw['zos']['addresses'] = asker.value('addresses', '', check_addresses)
    if not raw['zos']['addresses']:
        talk.say('  ' + talk.t('open_any', port=raw['port'], name=raw['zos']['sysname'],
                               config=Path(raw['data_folder']) / CONFIG_NAME))
    raw['zos']['hlq'] = asker.value('hlq', DEFAULT_HLQ, _check_hlq)
    raw['zos']['proclib'] = asker.value('proclib', DEFAULT_PROCLIB, _check_dsname)
    raw['zos']['parmlib'] = asker.value('parmlib', DEFAULT_PARMLIB, _check_dsname,
                                        sfx=DEFAULT_SUFFIX)
    raw['zos']['loadlib_volume'] = asker.value('loadvol', '', _check_volume)
    raw['zos']['prog_suffix'] = DEFAULT_SUFFIX
    raw['admin'] = {'name': asker.value('admin', DEFAULT_ADMIN, check_user)}
    # The first user touches no tape (separation of duties): the one who
    # works with them, offered by default.
    if asker.yes('operator_user', True):
        admin = raw['admin']['name']
        raw['operator'] = {'name': asker.value(
            'operator_name', DEFAULT_OPERATOR[talk.language],
            lambda v: check_operator_name(v, admin))}
    raw['image_scrub'] = (dict(DEFAULT_SCRUB) if asker.yes(
        'scrub', True, days=DEFAULT_SCRUB['days'], rate=DEFAULT_SCRUB['mb_per_second']) else None)
    raw['quarantine_days'] = asker.value('quarantine', DEFAULT_QUARANTINE_DAYS, check_quarantine)
    raw['alerts'] = asker.value('alerts', '', check_alert_address)
    raw['service'] = True                   # asked later, when it can be done
    raw['language'] = talk.language
    return raw


def _check_hlq(value):
    import etape_zosgen
    text = _text(value, 'zos.hlq').upper()
    if (not text or len(text) > 24
            or not all(etape_zosgen.QUALIFIER.fullmatch(p) for p in text.split('.'))):
        raise AnswerError('zos.hlq: 1-24 characters, qualifiers of 1-8')
    return text


def _check_dsname(value):
    import etape_zosgen
    try:
        return etape_zosgen._dsname(value, 'data set')
    except etape_zosgen.AnswerError as exc:
        raise AnswerError(str(exc)) from None


def _check_volume(value):
    text = _text(value or '', 'zos.loadlib_volume').upper()
    if text and not re.fullmatch(r'[A-Z0-9@#$]{1,6}', text):
        raise AnswerError('zos.loadlib_volume: a volume serial, or blank for SMS')
    return text


# -- what is there already, what can be done --------------------------------------

def preflight(talk):
    """(problems, warnings) of this machine and folder."""
    problems, warnings = [], []
    if sys.version_info < MIN_PYTHON:
        problems.append(talk.t('checks_python', version=sys.version.split()[0]))
    for path in (SERVER, SERVER_DIR / 'per_drive_config.py', ROOT / 'tools' / 'etape_zosgen.py'):
        if not path.is_file():
            problems.append(talk.t('checks_layout', path=path))
    if not (WEB / 'index.html').is_file():
        warnings.append(talk.t('checks_web'))
    return problems, warnings


def existing(answers, talk, service):
    """What refuses this installation: the reasons, none when it can go."""
    data = answers['data_folder']
    reasons = []
    if (data / CONFIG_NAME).exists():
        reasons.append(talk.t('exists_config', path=data / CONFIG_NAME))
    if (data / ANSWERS_NAME).exists():
        reasons.append(talk.t('exists_answers', path=data / ANSWERS_NAME))
    folders = [data / lib['name'] for lib in answers['libraries']] + [data / ZOS_FOLDER]
    for folder in folders:
        if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
            reasons.append(talk.t('exists_folder', path=folder))
    if service == 'systemd' and UNIT_FILE.exists():
        reasons.append(talk.t('exists_unit', path=UNIT_FILE))
    if service == 'windows' and windows_task_exists():
        reasons.append(talk.t('exists_task', path=TASK))
    return reasons


def service_python():
    """The interpreter a service runs: the base one, not a virtual
    environment's (the server needs the standard library only)."""
    return getattr(sys, '_base_executable', None) or sys.executable


def python_one_user():
    """Windows: the interpreter is one user's (under the users' folder, or
    the Store's): the task's account cannot run it (INSTALL.md, 5.3)."""
    python = Path(service_python())
    users = Path(os.environ.get('PUBLIC', r'C:\Users\Public')).parent
    try:
        mine = python.resolve().is_relative_to(users.resolve())
    except OSError:
        mine = False
    return mine or 'WindowsApps' in python.parts


def windows_admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def windows_task_exists():
    try:
        done = subprocess.run(['schtasks', '/query', '/tn', TASK], capture_output=True,
                              text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def service_way(talk):
    """('systemd' | 'windows', None) when this run can install the service,
    else (None, why not)."""
    if os.name == 'nt':
        if python_one_user():
            return None, talk.t('why_python_one_user', python=service_python())
        if not windows_admin():
            return None, talk.t('why_not_admin')
        return 'windows', None
    if sys.platform.startswith('linux'):
        if os.geteuid() != 0:
            return None, talk.t('why_not_root')
        if not (Path('/run/systemd/system').is_dir() and shutil.which('systemctl')):
            return None, talk.t('why_no_systemd')
        return 'systemd', None
    return None, talk.t('why_platform')


# -- the files --------------------------------------------------------------------

def library_folder(answers, lib):
    return answers['data_folder'] / lib['name']


def restart_commands(way):
    """The commands that restart the server as this installer installs it
    (way: 'systemd' or 'windows'); [] for none."""
    if way == 'systemd':
        return [f'systemctl restart {SERVICE}']
    if way == 'windows':
        script = _ps(WINDOWS_INSTALLER)
        return [f'& {script} -Stop', f'& {script} -Start']
    return []


def server_configuration(answers, way=None):
    """The server's configuration (schema 2, ETAPE_ADMIN_GUIDE 4.2), its
    libraries still without volumes: the API adds them with their images.
    One z/OS system ("systems", 4.2.1 and 4.5.1): its name, the one the
    ETAPECFG written here gives (SYSTEM=), and the addresses it connects
    from when given (any other is refused); every library is its.  With
    the service installed (way), "service": the command that restarts it,
    which the web shows when a change waits for a restart."""
    name = answers['zos']['sysname']
    system = {}
    if answers['zos']['addresses']:
        system['addresses'] = list(answers['zos']['addresses'])
    libraries = []
    for lib in answers['libraries']:
        entry = {'name': lib['name'], 'drive_type': lib['drive_type'],
                 'tape_directory': lib['name'], 'devices': lib['units'], 'volumes': [],
                 'require_vol1': True, 'capacity_mode': 'device', 'systems': [name]}
        if lib['mode'] == 'standalone':
            entry['standalone'] = True
        else:
            entry['library_id'] = lib['library_id']
        if lib['capacity_mb'] is not None:
            from per_drive_policy import MEDIA_NAME
            entry['capacity'] = {MEDIA_NAME[lib['media']]: lib['capacity_mb'] * 1_000_000}
        libraries.append(entry)
    config = {'schema_version': 2, 'protocol_version': 2,
              'sync': {'append': True, 'write_through': True},
              'logging': {'file': f'{LOG_FOLDER}/etape-server.log', 'max_bytes': LOG_MAX_BYTES,
                          'backups': LOG_BACKUPS}}
    from per_drive_config import MAX_RESTART_LENGTH
    commands = restart_commands(way) if answers.get('service') else []
    if commands and all(len(c) <= MAX_RESTART_LENGTH for c in commands):
        config['service'] = {'restart': commands}
    if answers['image_scrub'] is not None:
        config['image_scrub'] = answers['image_scrub']
    if answers['quarantine_days'] is not None:      # and no return to scratch is reclaimed
        config['scratch_reclaim'] = {'grace_hours': None,
                                     'quarantine_days': answers['quarantine_days']}
    if answers['alerts'] is not None:
        config['alerts'] = answers['alerts']
    config.update({'systems': {name: system}, 'libraries': libraries})
    return config


def write_text(path, text):
    """A new file, whole (a temporary one renamed), LF line ends."""
    path = Path(path)
    temporary = path.with_name(f'.{path.name}.setup.tmp')
    with open(temporary, 'w', encoding='utf-8', newline='\n') as stream:
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def restrict_windows_folder(folder, talk):
    """A data folder this installer made (or found empty) on Windows: only
    the system, the administrators and the user who installs (the service
    account gets its own right from install-etape-service.ps1); nothing
    inherited.  It holds the tapes, the users and the tools' key."""
    who = os.environ.get('USERNAME', '')
    domain = os.environ.get('USERDOMAIN', '')
    grants = ['*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F']
    if who:
        grants.append(f'{domain}\\{who}:(OI)(CI)F' if domain else f'{who}:(OI)(CI)F')
    try:
        # /inheritance:r leaves what every user was given on it by name.
        done = subprocess.run(['icacls', str(folder), '/inheritance:r', '/grant:r', *grants,
                               '/remove:g', '*S-1-1-0', '*S-1-5-11', '*S-1-5-32-545', '/Q'],
                              capture_output=True, text=True, timeout=60)
        detail = (done.stdout + done.stderr).strip().splitlines()[-1:] if done.returncode else None
    except (OSError, subprocess.SubprocessError) as exc:
        detail = [str(exc)]
    if detail is not None:
        talk.say(talk.t('acl_failed', path=folder, detail=' '.join(detail) or 'icacls'))


def make_folders(answers, talk):
    """The data folder (on Windows its access narrowed when this installer
    makes it or finds it empty; one with files in it is said, not
    changed), its log folder and a folder per library, with the server's own
    in it: without that one, a library on network storage is one whose disk
    is not there."""
    from per_drive_layout import state_dir
    data = answers['data_folder']
    empty = not data.exists() or (data.is_dir() and not any(data.iterdir()))
    data.mkdir(parents=True, exist_ok=True)
    if os.name == 'nt':
        if empty:
            restrict_windows_folder(data, talk)
        else:
            talk.say(talk.t('acl_kept', path=data))
    made = [data, data / LOG_FOLDER]
    (data / LOG_FOLDER).mkdir(exist_ok=True)
    for lib in answers['libraries']:
        folder = library_folder(answers, lib)
        folder.mkdir(exist_ok=True)
        state_dir(folder).mkdir(0o700, exist_ok=True)
        made.append(folder)
    talk.say(talk.t('step_folders', path=', '.join(str(p) for p in made)))


def drop_restart(path):
    """The configuration without "service" (its restart command), the rest
    as the API left it (the volumes it added); True when the file has none
    now, False when it could not be rewritten (then it keeps it)."""
    from per_drive_reading import read_text
    try:
        data = json.loads(read_text(path))
        if data.pop('service', None) is not None:
            write_text(path, json.dumps(data, indent=1) + '\n')
    except (OSError, ValueError):
        return False
    return True


def write_configuration(answers, talk, way=None):
    from per_drive_config import load_server_configuration
    path = answers['data_folder'] / CONFIG_NAME
    write_text(path, json.dumps(server_configuration(answers, way), indent=1) + '\n')
    try:
        load_server_configuration(path)
    except (OSError, ValueError) as exc:
        raise SetupError(f'{path}: the server does not take it: {exc}') from None
    talk.say(talk.t('step_config', path=path))
    return path


# -- the temporary server and its API ---------------------------------------------

class TemporaryServer:
    """The server on 127.0.0.1, its ports chosen by the system, for the
    management API only (no z/OS reaches it), stopped in order at the end."""

    def __init__(self, configuration):
        self.configuration = Path(configuration)
        self.lines = queue.Queue()
        self.errors = []
        self.proc = None
        self.url = None
        self.token_file = None

    def _pump(self, stream, into):
        for line in stream:
            into(line)

    def __enter__(self):
        environment = dict(os.environ)
        environment.pop('ETAPE_LAB_SWITCHES', None)
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0
        self.proc = subprocess.Popen(
            [sys.executable, '-B', '-u', str(SERVER), str(self.configuration),
             '--host', '127.0.0.1', '--port', '0', '--api-port', '0'],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding='utf-8', errors='replace', cwd=str(ROOT), creationflags=flags,
            env=environment)
        threading.Thread(target=self._pump, args=(self.proc.stdout, self.lines.put),
                         daemon=True).start()
        threading.Thread(target=self._pump, args=(self.proc.stderr, self.errors.append),
                         daemon=True).start()
        try:
            self._wait_start()
        except BaseException:
            self.stop()
            raise
        return self

    def _wait_start(self):
        end = time.monotonic() + START_TIMEOUT
        listening = False
        while time.monotonic() < end:
            try:
                line = self.lines.get(timeout=0.5)
            except queue.Empty:
                if self.proc.poll() is not None:
                    break
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get('event') == 'management_api':
                if event.get('started') is False:
                    raise SetupError(f'the temporary server has no API: {event.get("reason")}')
                host, port = event['listening'][:2]
                self.url = f'http://{host}:{port}'
                self.token_file = Path(event['token_file'])
            if event.get('protocol') == 'ETP2':
                listening = True
            if listening and self.url:
                return
        time.sleep(0.2)
        said = [e.strip() for e in self.errors if e.strip()]
        raise SetupError('the temporary server did not start: '
                         + (said[-1] if said else f'exit status {self.proc.poll()}'))

    def stop(self):
        if self.proc is None:
            return
        if self.proc.poll() is None:
            try:
                self.proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == 'nt'
                                      else signal.SIGTERM)
                self.proc.wait(60)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()
                self.proc.wait(30)
        for stream in (self.proc.stdout, self.proc.stderr):
            try:
                stream.close()
            except OSError:
                pass

    def __exit__(self, *_):
        self.stop()

    def post(self, path, body):
        from per_drive_reading import read_text
        token = read_text(self.token_file, 'ascii').strip()
        request = urllib.request.Request(self.url + path, data=json.dumps(body).encode('utf-8'),
                                         method='POST')
        request.add_header('Authorization', f'Bearer {token}')
        request.add_header('Content-Type', 'application/json')
        request.add_header('X-ETAPE-Operator', OPERATOR)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=600) as answer:
                return answer.status, json.loads(answer.read() or b'{}')
        except urllib.error.HTTPError as exc:
            with exc:
                try:
                    return exc.code, json.loads(exc.read() or b'{}')
                except ValueError:
                    return exc.code, {'error': exc.reason}
        except (urllib.error.URLError, OSError) as exc:
            raise SetupError(f'the temporary server\'s API did not answer: {exc}') from None


def add_volumes(server, lib, talk):
    """A library's volumes through the API: a stand-alone library's
    {"first", "count"} (SCRATCH at once), a library of RMM's {"first",
    "last"} (UNKNOWN until RMM reports them)."""
    listed = volumes_of(lib['first_volume'], lib['volumes'])
    standalone = lib['mode'] == 'standalone'
    batch = STANDALONE_BATCH if standalone else LIBRARY_BATCH
    # D229: a name may hold a '#', which would cut the path there.
    path = f'/api/v1/libraries/{urllib.parse.quote(lib["name"], safe="")}/volumes'
    for start in range(0, len(listed), batch):
        part = listed[start:start + batch]
        body = ({'first': part[0], 'count': len(part)} if standalone
                else {'first': part[0], 'last': part[-1]})
        body['media'] = lib['media']
        status, answer = server.post(path, body)
        if status != 201 or answer.get('volumes') != len(part):
            raise SetupError(f'library {lib["name"]}: volumes {part[0]}-{part[-1]} refused '
                             f'({status}): {answer.get("error", answer)}')
    talk.say(talk.t('step_volumes', lib=lib['name'], n=len(listed), first=listed[0],
                    last=listed[-1], media=lib['media'],
                    state='SCRATCH' if standalone else 'UNKNOWN (RMM, SCRFULL)'))


# -- the first user and the tools' key --------------------------------------------

def make_admin(configuration, admin, password, talk, operator=None, operator_password=None):
    """The first user (the API turns to users), the operations user when
    one is asked for, and a service key in the API token file, as
    tools/etape_users.py add and key do, each in the admin journal.  The
    key replaces the token file whole (0600 on POSIX).  The operations user
    changes the password at the first entrance (design 182): who installs
    knows it."""
    from per_drive_api import TOKEN_FILE, USERS_FILE, AdminJournal, users_journal_mode
    from per_drive_config import load_server_configuration
    from per_drive_layout import state_dir, state_path
    from per_drive_users import AuthError, UserStore
    from etape_users import write_secret
    previous = os.umask(0o077) if os.name != 'nt' else None
    try:
        config = load_server_configuration(configuration)
        primary = config.primary.tape_directory
        token_file = state_path(primary, TOKEN_FILE)
        store = UserStore(state_dir(primary) / 'admin' / USERS_FILE,
                          journal_mode=users_journal_mode(config))
        journal = AdminJournal(primary)
        who = f'setup-{getpass.getuser()}'[:32]
        failed = admin['name']
        try:
            store.create_user(admin['name'], password, admin['roles'])
            journal.record(dict(operator=who, client='local', method='CLI',
                                path='etape_setup add', status=200, result={'done': 'add'},
                                request={'name': admin['name'], 'roles': admin['roles']}))
            if operator is not None:
                failed = operator['name']
                store.create_user(operator['name'], operator_password, operator['roles'],
                                  given=True)
                journal.record(dict(operator=who, client='local', method='CLI',
                                    path='etape_setup add', status=200, result={'done': 'add'},
                                    request={'name': operator['name'], 'given': True,
                                             'roles': operator['roles']}))
            failed = TOOLS_USER
            # The tools' user: its password is never used (nor kept); it
            # enters only through its key.
            store.create_user(TOOLS_USER, secrets.token_urlsafe(32), TOOLS_ROLES)
            journal.record(dict(operator=who, client='local', method='CLI',
                                path='etape_setup add', status=200, result={'done': 'add'},
                                request={'name': TOOLS_USER, 'roles': list(TOOLS_ROLES)}))
            write_secret(token_file, store.create_key(TOOLS_USER))
            journal.record(dict(operator=who, client='local', method='CLI',
                                path='etape_setup key', status=200, result={'done': 'key'},
                                request={'name': TOOLS_USER, 'file': str(token_file)}))
        except AuthError as exc:
            raise SetupError(f'user {failed}: {exc.message}') from None
        finally:
            store.close()
    finally:
        if previous is not None:
            os.umask(previous)
    made = (talk.t('step_operator', name=operator['name'], roles=', '.join(operator['roles']))
            if operator is not None else '')
    talk.say(talk.t('step_user', name=admin['name'], roles=', '.join(admin['roles']),
                    operator=made, tools=TOOLS_USER, troles=', '.join(TOOLS_ROLES),
                    path=token_file))
    return token_file


# -- the service ------------------------------------------------------------------

def server_arguments(answers):
    return ['--host', '0.0.0.0', '--port', str(answers['port']),
            '--api-port', str(answers['api_port'])]


def on_network(folder):
    """Whether that folder is on network storage (Linux)."""
    if not sys.platform.startswith('linux'):
        return False
    import per_drive_storage
    try:
        return per_drive_storage.describe(folder).kind == per_drive_storage.NETWORK
    except OSError:
        return False


def render_unit(answers, python, root=ROOT, template=UNIT_TEMPLATE):
    """deploy/systemd/etape-server.service with this installation's paths
    and ports (its hardening as it is).  SetupError when a path has blanks
    or the example is not the one expected."""
    data = answers['data_folder']
    configuration = data / CONFIG_NAME
    paths = [str(root), str(python), str(data)]
    if any(re.search(r'\s', p) for p in paths):
        raise PathBlanks(', '.join(p for p in paths if re.search(r'\s', p)))
    text = Path(template).read_text(encoding='utf-8')
    exec_start = (f'ExecStart={python} -u {root}/python_server/per_drive_server.py '
                  f'{configuration} \\\n    ' + ' '.join(server_arguments(answers)) + ' \\\n'
                  f'    --log-file {LINUX_LOG} --log-max-bytes {LOG_MAX_BYTES} '
                  f'--log-backups {LOG_BACKUPS}')
    home = any(p == '/root' or p.startswith('/home/') or p.startswith('/root/') for p in paths)
    changes = [
        (r'^WorkingDirectory=.*$', f'WorkingDirectory={root}'),
        (r'^Environment=ETAPE_CONFIG=.*$', f'Environment=ETAPE_CONFIG={configuration}'),
        (r'^ExecStart=(?:.*\\\n)*.*$', exec_start),
        (r'^RequiresMountsFor=.*$', f'# RequiresMountsFor= is not here: {data} is one.'
         if on_network(data) else f'RequiresMountsFor={data}'),
        (r'^ReadWritePaths=.*$', f'ReadWritePaths={data}'),
        (r'^ProtectHome=.*$', f'ProtectHome={"read-only" if home else "yes"}'),
    ]
    for pattern, line in changes:
        text, count = re.subn(pattern, lambda _: line, text, count=1, flags=re.M)
        if count != 1:
            raise SetupError(f'{template}: no line {pattern} to set')
    return (f'# Written by tools/etape_setup.py for the installation in {data}.\n' + text)


def linux_manual(answers, unit_path):
    data = answers['data_folder']
    nologin = shutil.which('nologin') or '/usr/sbin/nologin'
    return [f'useradd --system --home-dir {data} --shell {nologin} {SERVICE_USER}',
            f'chown -R {SERVICE_USER}:{SERVICE_USER} {data}',
            f'cp {unit_path} {UNIT_FILE}',
            'systemctl daemon-reload',
            f'systemctl enable --now {SERVICE}']


def _run(command, timeout=300):
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise SetupError(f'{command[0]}: {exc}') from None
    if done.returncode != 0:
        said = (done.stderr or done.stdout).strip().splitlines()
        raise SetupError(f'{" ".join(command[:3])}...: exit status {done.returncode}'
                         + (f': {said[-1]}' if said else ''))
    return done


def install_systemd(answers, talk):
    """The systemd unit, its account, its data; enabled and started."""
    import pwd
    data = answers['data_folder']
    python = service_python()
    try:
        unit = render_unit(answers, python)
    except PathBlanks as exc:
        raise SetupError(f'{talk.t("why_spaces")}: {exc}') from None
    if on_network(data):
        talk.say(talk.t('unit_network', path=data))
    try:
        pwd.getpwnam(SERVICE_USER)
    except KeyError:
        nologin = shutil.which('nologin') or '/usr/sbin/nologin'
        _run(['useradd', '--system', '--home-dir', str(data), '--shell', nologin, SERVICE_USER])
    _run(['chown', '-R', f'{SERVICE_USER}:{SERVICE_USER}', str(data)])
    if shutil.which('runuser'):
        probe = subprocess.run(['runuser', '-u', SERVICE_USER, '--', python, '-c',
                                'import sys; [open(p, "rb").close() for p in sys.argv[1:]]',
                                str(SERVER), str(SERVER_DIR / 'per_drive_config.py')],
                               capture_output=True, text=True, timeout=60)
        if probe.returncode != 0:
            raise SetupError(talk.t('why_unreadable', user=SERVICE_USER, path=ROOT))
    write_text(UNIT_FILE, unit)
    os.chmod(UNIT_FILE, 0o644)
    _run(['systemctl', 'daemon-reload'])
    _run(['systemctl', 'enable', '--now', SERVICE])
    return f'systemd, {UNIT_FILE}'


def _ps(text):
    return "'" + str(text).replace("'", "''") + "'"


def windows_command(answers, python, installer=WINDOWS_INSTALLER):
    """The PowerShell line of install-etape-service.ps1 -Install for this
    installation (its logs in the data folder)."""
    data = answers['data_folder']
    arguments = ','.join(_ps(a) for a in server_arguments(answers))
    return (f'& {_ps(installer)} -Install -Configuration {_ps(data / CONFIG_NAME)} '
            f'-Python {_ps(python)} -LogDirectory {_ps(data / LOG_FOLDER)} '
            f'-ServerArguments @({arguments})')


def install_windows(answers, talk):
    # Only the text of its error, not where in the script it was.
    command = (f'try {{ {windows_command(answers, service_python())} }} '
               'catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }')
    try:
        done = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy',
                               'Bypass', '-Command', command], capture_output=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as exc:
        raise SetupError(f'powershell.exe: {exc}') from None
    # What it says is for who installs: which folder it narrowed, which it
    # did not, and the orders to do it.
    for line in console_text(done.stdout).splitlines():
        if line.strip():
            talk.say(f'  {line.rstrip()}')
    if done.returncode != 0:
        raise SetupError(' '.join(console_text(done.stderr).split())
                         or f'{WINDOWS_INSTALLER.name}: exit status {done.returncode}')
    return f'scheduled task "{TASK}"'


def console_text(raw):
    """What a Windows program wrote to a pipe: in the console's code page."""
    import ctypes
    page = ctypes.windll.kernel32.GetConsoleOutputCP() if os.name == 'nt' else 65001
    try:
        return raw.decode(f'cp{page}' if page else 'oem', 'replace')
    except LookupError:
        return raw.decode('utf-8', 'replace')


def remote_addresses(answers, talk=None):
    """netsh's remoteip= of the rule: the z/OS addresses, or "any"
    (talk: the words for the plan and the summary)."""
    given = ','.join(answers['zos']['addresses'])
    if given:
        return given
    return talk.t('any_address') if talk is not None else 'any'


def open_firewall(answers, talk):
    """The inbound rule for ETP2's port, only from the z/OS addresses.  A
    rule of that name already there (an earlier installation, perhaps of
    another port or from any address) is never changed nor called open:
    it is said, to be checked."""
    port = answers['port']
    shown_remote = remote_addresses(answers, talk)
    try:
        shown = subprocess.run(['netsh', 'advfirewall', 'firewall', 'show', 'rule',
                                f'name={FIREWALL_RULE}'], capture_output=True, text=True,
                               timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        talk.say(talk.t('firewall_failed', detail=exc, port=port))
        return False
    if shown.returncode == 0:
        talk.say(talk.t('firewall_kept', rule=FIREWALL_RULE, port=port, remote=shown_remote))
        return False
    try:
        _run(['netsh', 'advfirewall', 'firewall', 'add', 'rule', f'name={FIREWALL_RULE}',
              'dir=in', 'action=allow', 'protocol=TCP', f'localport={port}',
              f'remoteip={remote_addresses(answers)}'], timeout=60)
    except SetupError as exc:
        talk.say(talk.t('firewall_failed', detail=exc, port=port))
        return False
    talk.say(talk.t('firewall_done', port=port, remote=shown_remote, rule=FIREWALL_RULE))
    return True


def wait_ready(url, timeout, talk):
    """/api/v1/ready of the started service: (True, '') or (False, why)."""
    import etape_health
    talk.say(talk.t('step_ready', s=int(timeout)))
    end = time.monotonic() + timeout
    detail = 'no answer'
    while time.monotonic() < end:
        try:
            status, body = etape_health.get(url, '/api/v1/ready', timeout=5.0)
            if status == 200 and body.get('status') == 'ready':
                return True, ''
            reasons = body.get('reasons') if isinstance(body, dict) else None
            detail = '; '.join(reasons) if reasons else f'HTTP {status}'
        except OSError as exc:
            detail = str(exc)
        time.sleep(1.0)
    return False, detail


# -- the plan and the end ---------------------------------------------------------

def xmit_name():
    try:
        version = (ROOT / 'VERSION').read_text(encoding='utf-8').strip()
    except OSError:
        version = 'x.y.z'
    return f'etape-zos-{version}.xmit'


def system_text(answers, talk):
    name = answers['zos']['sysname']
    if answers['zos']['addresses']:
        return talk.t('system_from', name=name, remote=remote_addresses(answers, talk))
    return talk.t('system_any', name=name)


def open_any(answers, talk):
    return talk.t('open_any', port=answers['port'], name=answers['zos']['sysname'],
                  config=answers['data_folder'] / CONFIG_NAME)


def plan(answers, talk, way, why):
    data = answers['data_folder']
    zos = zos_answers(answers)
    lines = [talk.t('plan'),
             f'  {talk.t("config")}: {data / CONFIG_NAME}']
    for lib in answers['libraries']:
        listed = volumes_of(lib['first_volume'], lib['volumes'])
        capacity = ('IBM' if lib['capacity_mb'] is None else
                    f'{lib["capacity_mb"]} MB' if lib['capacity_mb'] else talk.t('plan_no_limit'))
        lines.append(f'  {lib["name"]}: {lib["mode"]}, {lib["drive_type"]}, '
                     f'{talk.t("plan_units")} {lib["units"]}, '
                     f'{len(listed)} x {lib["media"]} {listed[0]}-{listed[-1]} '
                     f'({capacity}), {talk.t("plan_esoteric")} {lib["esoteric"]}, '
                     f'{library_folder(answers, lib)}')
    lines.append(f'  {talk.t("user")}: {answers["admin"]["name"]} '
                 f'({", ".join(answers["admin"]["roles"])})')
    lines.append(f'  {talk.t("operator_line")}: {operator_text(answers, talk)}')
    lines.append(f'  z/OS: SERVERIP={zos["server_ip"]} SERVERPORT={zos["server_port"]} '
                 f'{zos["hlq"]}.ETAPE.LOADLIB {zos["proclib"]}(ETAPESRV) '
                 f'{zos["parmlib"]}(PROG{zos["prog_suffix"]}), {data / ZOS_FOLDER}')
    lines.append(f'  {talk.t("system_line")}: {system_text(answers, talk)}')
    lines += protection_lines(answers, talk)
    if way == 'windows':
        rule = (talk.t('firewall_plan', rule=FIREWALL_RULE, port=answers['port'],
                       remote=remote_addresses(answers, talk))
                if answers['firewall'] else talk.t('firewall_plan_off', port=answers['port']))
        lines.append(f'  {talk.t("firewall_line")}: {rule}')
    if not answers['zos']['addresses']:
        lines.append('  ' + open_any(answers, talk))
    if answers.get('no_service'):
        service = talk.t('service_skipped')
    elif not answers['service']:
        service = talk.t('service_off')
    elif way is None:
        service = talk.t('service_cannot', why=why)
    else:
        service = way
    lines.append(f'  {talk.t("service_line")}: {service}; API 127.0.0.1:{answers["api_port"]}, '
                 f'ETP2 0.0.0.0:{answers["port"]}')
    return lines


def protection_lines(answers, talk):
    scrub, days = answers['image_scrub'], answers['quarantine_days']
    to = [f'{one.name} ({shown_destination(one)})'
          for one in _destinations(answers['alerts'], answers['data_folder'])]
    return [f'  {talk.t(label)}: {text}' for label, text in (
        ('scrub_line', talk.t('scrub_off') if scrub is None else
         talk.t('scrub_on', days=scrub['days'], rate=scrub['mb_per_second'])),
        ('quarantine_line', talk.t('quarantine_off') if days is None else
         talk.t('quarantine_on', days=days)),
        ('alerts_line', ', '.join(to) or talk.t('alerts_none')))]


def dry_configuration(answers, way):
    """What a dry run shows of the configuration: the url of a webhook, which
    may be a secret, only up to its port."""
    config = json.loads(json.dumps(server_configuration(answers, way)))
    entries = (config.get('alerts') or {}).get('destinations', [])
    for entry, one in zip(entries, _destinations(answers['alerts'], answers['data_folder'])):
        if entry.get('url') is not None:
            entry['url'] = shown_destination(one)
    return config


def operator_text(answers, talk):
    operator = answers.get('operator')
    if operator is None:
        return talk.t('operator_none')
    return f'{operator["name"]} ({", ".join(operator["roles"])})'


def restart_text(answers, talk, way):
    """The command that restarts the service, as the configuration keeps
    it (server_configuration)."""
    commands = server_configuration(answers, way).get('service', {}).get('restart')
    if not commands:
        return talk.t('restart_none')
    if way == 'windows':
        return talk.t('restart_windows', commands='; '.join(commands))
    return '; '.join(commands)


def summary(answers, talk, token_file, service_text, manual, log, firewall_open=False,
            way=None):
    data = answers['data_folder']
    zos = zos_answers(answers)
    web = f'http://127.0.0.1:{answers["api_port"]}/ui/'
    width = 44
    out = ['', talk.t('done')]

    def row(label, value):
        out.append(f'  {label + ":":<{width}} {value}')
    row(talk.t('web'), web)
    row(talk.t('tunnel'), tunnel_command(answers))
    row(talk.t('user'), answers['admin']['name'])
    row(talk.t('operator_line'), operator_text(answers, talk))
    row(talk.t('config'), data / CONFIG_NAME)
    row(talk.t('system_line'), system_text(answers, talk))
    for lib in answers['libraries']:
        row(talk.t('tapes', lib=lib['name']), library_folder(answers, lib))
    row(talk.t('log'), log)
    row(talk.t('token'), token_file)
    from etape_zosgen import FILES as zos_files
    row(talk.t('zosfiles'), f'{data / ZOS_FOLDER} (' + ', '.join(zos_files).format(
        sfx=zos['prog_suffix']) + ')')
    row(talk.t('answers'), data / ANSWERS_NAME)
    row(talk.t('service_line'), service_text)
    row(talk.t('restart'), restart_text(answers, talk, way))
    if manual:
        out.append('')
        out.extend(manual)
    out += ['', talk.t('zos_needs')]
    for lib in answers['libraries']:
        listed = volumes_of(lib['first_volume'], lib['volumes'])
        device = '3490' if lib['drive_type'] == '3490E' else lib['drive_type']
        if lib['mode'] == 'standalone':
            prefix = re.sub(r'[0-9]*$', '', lib['first_volume']) or lib['first_volume']
            out.append('  - ' + talk.t('need_units_sa', units=lib['units'], dev=device,
                                       esoteric=lib['esoteric']))
            out.append(f'  - {talk.t("need_rmm_sa", prefix=prefix)}')
        else:
            units = talk.t('need_units_lib', units=lib['units'], dev=device,
                           lid=lib['library_id'], lib=lib['name'], pool=lib['scrpool'],
                           esoteric=lib['esoteric'])
            rmm = talk.t('need_rmm_lib', first=listed[0], n=len(listed), lib=lib['name'],
                         media=lib['media'], mn=lib['medianame'])
            out += [f'  - {units}', f'  - {rmm}']
    if any(lib['mode'] == 'library' for lib in answers['libraries']):
        out.append(f'  - {talk.t("need_exit")}')
    out.append(f'  - {talk.t("need_ipl")}')
    esoterics = ', '.join(lib['esoteric'] for lib in answers['libraries'])
    out += ['', talk.t('next'),
            f'  1. {talk.t("next_1", xmit=xmit_name(), hlq=zos["hlq"])}',
            f'  2. {talk.t("next_2", path=data / ZOS_FOLDER / "ETAPEINS.jcl", hlq=zos["hlq"])}',
            f'  3. {talk.t("next_3", sfx=zos["prog_suffix"])}',
            f'  4. {talk.t("next_4")}',
            '  5. ' + talk.t('next_test', path=data / ZOS_FOLDER / 'ETAPTEST.jcl',
                             esoterics=esoterics),
            f'  6. {talk.t("next_5", url=web + "puesta-en-marcha")}']
    if not firewall_open:
        remote = remote_addresses(answers, talk)
        out.append(f'  {talk.t("next_fw", port=answers["port"], remote=remote)}')
    out.append(f'  {talk.t("next_secure", port=answers["port"])}')
    out.append(f'  {talk.t("next_all", path=data / ZOS_FOLDER / "NEXT_STEPS.txt")}')
    if not answers['zos']['addresses']:
        out += ['', open_any(answers, talk)]
    return out


def manual_lines(answers, talk, unit_path=None):
    """The commands to start the server by hand and, when this run could
    not, to install the service."""
    data = answers['data_folder']
    python = service_python()
    lines = [talk.t('start_by_hand'),
             '  ' + ' '.join([_quote(python), _quote(SERVER), _quote(data / CONFIG_NAME),
                              *server_arguments(answers)])]
    if os.name == 'nt':
        lines += [talk.t('service_by_hand', who=talk.t('who_admin')),
                  '  ' + windows_command(answers, python)]
        if python_one_user():
            lines.append('  ' + talk.t('why_python_one_user', python=python))
    elif unit_path is not None:
        lines += [talk.t('service_by_hand', who=talk.t('who_root'))]
        lines += [f'  {c}' for c in linux_manual(answers, unit_path)]
    return lines


def _quote(value):
    text = str(value)
    if re.search(r'\s', text):
        return f'"{text}"'
    return text


# -- the run ----------------------------------------------------------------------

def _password_of(user, where, asker):
    """A user's password: the first line of its password_file, or typed
    twice; never shown."""
    path = user['password_file']
    if path is not None:
        try:
            with open(path, encoding='utf-8-sig') as stream:
                line = stream.readline()
        except OSError as exc:
            raise AnswerError(f'{where}.password_file: {path} not readable '
                              f'({exc.__class__.__name__})') from None
        return check_password(line.rstrip('\r\n'), user['name'], f'{where}.password_file')
    if asker is not None:
        return asker.password(user['name'])
    raise AnswerError(f'{where}.password_file: missing answer (or --password-stdin)')


def obtain_password(args, answers, stdin, asker):
    """(the first user's password, the operations user's or None): from
    --password-stdin (a line each, in that order), the password files of
    the answers, or typed twice."""
    operator = answers.get('operator')
    if args.password_stdin:
        line = stdin.readline()
        if not line:
            raise AnswerError('--password-stdin: no line on the standard input')
        first = check_password(line.rstrip('\r\n'), answers['admin']['name'], '--password-stdin')
        if operator is None:
            return first, None
        line = stdin.readline()
        if not line:
            raise AnswerError('--password-stdin: the operator\'s password, a second line')
        return first, check_password(line.rstrip('\r\n'), operator['name'],
                                     '--password-stdin (operator)')
    first = _password_of(answers['admin'], 'admin', asker)
    return first, (None if operator is None else _password_of(operator, 'operator', asker))


def install(answers, passwords, talk, way, why):
    """Everything, in order.  Returns the exit status."""
    data = answers['data_folder']
    make_folders(answers, talk)
    configuration = write_configuration(answers, talk, way)
    kept_way = way                          # the restart command the configuration keeps
    with TemporaryServer(configuration) as server:
        talk.say(talk.t('step_server', port=server.url.rsplit(':', 1)[-1]))
        for lib in answers['libraries']:
            add_volumes(server, lib, talk)
    token_file = make_admin(configuration, answers['admin'], passwords[0], talk,
                            answers.get('operator'), passwords[1])
    import etape_zosgen
    zos = zos_answers(answers, talk.language)
    etape_zosgen.write(zos, data / ZOS_FOLDER, answers['zos'].get('jobcard'))
    talk.say(talk.t('step_zos', path=data / ZOS_FOLDER))
    write_text(data / ANSWERS_NAME, json.dumps(answers_record(answers), indent=1) + '\n')
    log = data / LOG_FOLDER / 'etape-server.log'
    manual, status, ready = [], 0, None
    unit_path, firewall_open = None, False
    if not answers['service']:
        service_text = talk.t('service_off') if not answers.get('no_service') \
            else talk.t('service_skipped')
    elif way is None:
        service_text = talk.t('service_cannot', why=why)
    else:
        try:
            how = install_systemd(answers, talk) if way == 'systemd' else \
                install_windows(answers, talk)
            service_text = talk.t('service_done', how=how)
            if way == 'systemd':
                log = Path(LINUX_LOG)
            elif answers['firewall']:
                firewall_open = open_firewall(answers, talk)
        except SetupError as exc:
            service_text = talk.t('service_cannot', why=exc)
            way = None
            status = 1
            # The restart command of a service that is not there would not
            # work: out of the configuration (the web shows it) and the summary.
            if drop_restart(data / CONFIG_NAME):
                kept_way = None
    talk.say(talk.t('step_service', what=service_text))
    if way is not None and answers['service']:
        ok, detail = wait_ready(f'http://127.0.0.1:{answers["api_port"]}', READY_TIMEOUT, talk)
        ready = talk.t('ready_ok') if ok else talk.t('ready_not', s=int(READY_TIMEOUT),
                                                      detail=detail, log=log)
        talk.say(ready)
        service_text += f'; {ready}'
        status = 0 if ok else 1
    else:
        if sys.platform.startswith('linux') and shutil.which('systemctl'):
            unit_path = data / f'{SERVICE}.service'
            try:
                write_text(unit_path, render_unit(answers, service_python()))
                if on_network(data):
                    talk.say(talk.t('unit_network', path=data))
            except SetupError:
                unit_path = None
        manual = manual_lines(answers, talk, unit_path)
    for line in summary(answers, talk, token_file, service_text, manual, log, firewall_open,
                        kept_way):
        talk.say(line)
    return status


def parse(argv):
    parser = argparse.ArgumentParser(
        prog='etape_setup.py', description=__doc__.split('\n\n')[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='INSTALL.en.md, "Quick install" (INSTALL.md, "Instalacion rapida"); '
               'the answers: deploy/setup-answers.example.json')
    parser.add_argument('--answers', type=Path, metavar='FILE.json',
                        help='every answer in this file: nothing is asked')
    parser.add_argument('--password-stdin', action='store_true',
                        help='the first user\'s password, one line on the standard input '
                             '(with "operator" in the answers, its password on a second line)')
    parser.add_argument('--dry-run', action='store_true',
                        help='check the answers and show what would be done; nothing written')
    parser.add_argument('--no-service', action='store_true',
                        help='do not install the service (the commands to do it are shown)')
    parser.add_argument('--lang', choices=sorted(TEXT),
                        help='the language of the questions, the messages and NEXT_STEPS.txt '
                             '(it wins over "language" of the answers)')
    return parser.parse_args(argv)


def main(argv=None, stdin=None, out=None, err=None, ask=input, secret=getpass.getpass,
         detect=None):
    args = parse(argv)
    stdin = stdin if stdin is not None else sys.stdin
    talk = Talk(args.lang or detect_language(), out, err)
    try:
        problems, warnings = preflight(talk)
        if problems:
            raise SetupError(problems[0])
        for warning in warnings:
            talk.say(f'{talk.t("warning")}: {warning}')
        asker = None
        if args.answers is not None:
            raw = read_answers(args.answers)
            if args.lang is None and isinstance(raw, dict) and raw.get('language') in TEXT:
                talk = Talk(raw['language'], out, err)
            answers = check_answers(raw, detect=detect, language=talk.language)
        else:
            if ask is input and not (stdin.isatty() and sys.stdout.isatty()):
                raise AnswerError(talk.t('no_terminal'))
            asker = Asker(talk, ask, secret)
            answers = check_answers(interview(asker, detect=detect), detect=detect,
                                    language=talk.language)
        if args.no_service:
            answers['service_answer'] = answers['service']
            answers['service'], answers['no_service'] = False, True
        way, why = service_way(talk) if answers['service'] else (None, None)
        if asker is not None and way is not None:
            answers['service'] = asker.yes('service', True)
            if not answers['service']:
                way = None
        reasons = existing(answers, talk, way)
        if reasons:
            raise SetupError(reasons[0])
        passwords = (None, None)
        if not args.dry_run:
            passwords = obtain_password(args, answers, stdin, asker)
        elif args.answers is not None and not args.password_stdin:
            for where in ('admin', 'operator'):
                if answers.get(where) is None:
                    continue
                given = answers[where]['password_file']
                if given is None:
                    raise AnswerError(f'{where}.password_file: missing answer '
                                      '(or --password-stdin)')
                if not given.is_file():
                    raise AnswerError(f'{where}.password_file: {given} is not a file')
        for line in plan(answers, talk, way, why):
            talk.say(line)
        if args.dry_run:
            talk.say(json.dumps(dry_configuration(answers, way), indent=1))
            talk.say(talk.t('dry'))
            return 0
        if asker is not None and not asker.yes('proceed', True):
            talk.say(talk.t('cancelled'))
            return 1
        return install(answers, passwords, talk, way, why)
    except SetupError as exc:
        print(f'etape_setup: {exc}', file=talk.err, flush=True)
        return exc.code
    except KeyboardInterrupt:
        print(f'etape_setup: {talk.t("interrupted")}', file=talk.err, flush=True)
        return 1


if __name__ == '__main__':
    # Nothing written into the installation folder (it may be read only, or
    # root's under a service account): no __pycache__ of what it imports
    # (they are imported when used, after this).
    sys.dont_write_bytecode = True
    raise SystemExit(main())
