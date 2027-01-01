# Third-party notices

ETAPE includes or uses the following third-party software.  Each is under
its own license; this file does not change those licenses.

## Administration web (`web/dist`)

The built web bundles its runtime dependencies.  Their full license texts
are in `web/dist/third-party-licenses.txt` (generated at build time), and
the complete list with versions is the SBOM `web/sbom.cdx.json`.  The main
ones:

| Component | License |
|---|---|
| IBM Carbon Design System (`@carbon/react`, `@carbon/icons-react`, `@carbon/styles` and related packages) | Apache License 2.0 |
| IBM Plex fonts (`@ibm/plex-sans`, `@ibm/plex-mono`) | SIL Open Font License 1.1 |
| React, React DOM | MIT License |
| Other runtime dependencies (see the SBOM) | MIT, Apache License 2.0, 0BSD |

`copy-to-clipboard` comes from its author with the code of another package,
`toggle-selection`, already inside it: neither of those two files lists that one apart.

## Tape server (`python_server`)

The tape server uses only the Python standard library (Python Software
Foundation License).  Python itself is not distributed in this
repository.

## Container image (`docker/Dockerfile`)

The image is built on the official Python image (`python:3.14.10-slim`,
pinned by digest), which contains Python and Debian packages under their
own licenses.

## Trademarks

IBM, IBM Z, z/OS, DFSMS, DFSMSrmm and DFSMShsm are trademarks of
International Business Machines Corporation.  ETAPE is not an IBM
product; IBM does not support or endorse it.
