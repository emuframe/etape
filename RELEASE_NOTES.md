# ETAPE 0.1.0 (beta)

Espanol mas abajo.

## English

First public beta of Emuframe Tape Server (ETAPE): a virtual tape library
for IBM z/OS 3.1 and 3.2.  Not for production.

**Published on 2 December 2026 · valid until 2 December 2027** (one year from its
publication; `LICENSE`, section 10).  A laboratory project, for
research and learning: provided as is and without support.

The release files are fixed.  The latest documentation is in the main
branch of this repository and at https://etape.emuframe.com.

**Release files**

- `etape-zos-0.1.0.xmit`: the z/OS part (a TSO TRANSMIT of the load
  library): `ETAPESRV` (the started task), `IFG019VM` (the OCE exit),
  `ETAPUX20` (the DFSMSrmm `EDG_EXIT200` exit) and `ETAPSCRD` (the
  program of the scratch jobs).
- `etape-0.1.0.zip`: the tape server, the built web, the operator tools,
  the Dockerfile of the container image (the image is built from it),
  the sample JCL and configuration and the documentation.
- `etape-web-0.1.0.sbom.cdx.json`: the web's SBOM.
- `SHA256SUMS`, and a provenance attestation per file.

**What it does**: 3480, 3490E and 3590 units (up to 256 per system, in up
to 8 ranges), in SMS libraries with DFSMSrmm and OAM or stand-alone;
specific and scratch mounts like a real library; standard labels (SL)
and reading with BLP; recovery without IPL of a stuck job and of the
started task's failure; several z/OS systems
against one server; the server on Windows, Linux or a container; server
high availability with two nodes; the administration web with users,
roles and audit.

**Requirements and limits**: z/OS 3.1 or 3.2; by default, only on IBM Z
Development and Test Environment or an equivalent environment that z/OS
identifies as machine type 1090.  `EMULATOR=NO` in
ETAPECFG removes that gate at the risk of whoever uses it: a real machine
is not supported in the beta (`INSTALL.en.md`, 2.3).  The rest in
`INSTALL.en.md` and `ETAPE_BETA_LIMITS.en.md`.

**From an earlier beta build**: ETAPE's name/token pairs are now called
`ZETECT`, `ZETCHN` and `ZETLDGR1`, outside the names IBM reserves;
`IFG019VM` and `ETAPUX20` change.  The update needs no IPL, with the
reload of both exits, forward and back (`INSTALL.en.md`, 7.2).

**Install**: verify the download and follow `INSTALL.en.md`.

## Espanol

Primera beta publica de Emuframe Tape Server (ETAPE): una libreria de
cintas virtual para IBM z/OS 3.1 y 3.2.  No es para produccion.

**Publicada el 2 de diciembre de 2026 · valida hasta el 2 de diciembre de 2027** (un ano desde su
publicacion; `LICENSE`, apartado 10).  Proyecto de laboratorio, de
investigacion y aprendizaje: se entrega tal cual y sin soporte.

Los ficheros de la release no cambian.  La documentacion mas reciente
esta en la rama principal de este repositorio y en
https://etape.emuframe.com.

**Ficheros de la release**

- `etape-zos-0.1.0.xmit`: la parte de z/OS (TSO TRANSMIT de la biblioteca
  de carga): `ETAPESRV` (la tarea iniciada), `IFG019VM` (la salida OCE),
  `ETAPUX20` (la salida `EDG_EXIT200` de DFSMSrmm) y `ETAPSCRD` (el
  programa de los trabajos de scratch).
- `etape-0.1.0.zip`: el servidor de cintas, la web ya construida, las
  herramientas del operador, el Dockerfile de la imagen de contenedor (la
  imagen se construye desde el), las muestras de JCL y configuracion y
  la documentacion.
- `etape-web-0.1.0.sbom.cdx.json`: la SBOM de la web.
- `SHA256SUMS`, y una atestacion de procedencia por fichero.

**Lo que hace**: unidades 3480, 3490E y 3590 (hasta 256 por sistema, en
hasta 8 rangos), en librerias de SMS con DFSMSrmm y OAM o stand-alone;
montajes especificos y scratch como una libreria real; etiquetas
estandar (SL) y lectura con BLP; recuperacion sin IPL de un trabajo
pillado y de la caida de la tarea iniciada; varios
sistemas z/OS contra un servidor; el servidor en Windows, Linux o un
contenedor; alta disponibilidad del servidor con dos nodos; la web de
administracion con usuarios, roles y auditoria.

**Requisitos y limites**: z/OS 3.1 o 3.2; por defecto, solo en IBM Z
Development and Test Environment o en un entorno equivalente que z/OS
identifique como tipo de maquina 1090.  `EMULATOR=NO`
en ETAPECFG quita esa puerta por cuenta y riesgo de quien lo use: una
maquina real no tiene soporte en la beta (`INSTALL.md`, 2.3).  El resto,
en `INSTALL.md` y `ETAPE_BETA_LIMITS.md`.

**Desde un build anterior de la beta**: los pares name/token de ETAPE
se llaman ahora `ZETECT`, `ZETCHN` y `ZETLDGR1`, fuera de los nombres
que IBM reserva; cambian `IFG019VM` y `ETAPUX20`.  Se actualiza sin IPL
con la recarga de las dos salidas, a la ida y a la vuelta
(`INSTALL.md`, 7.2).

**Instalar**: comprobar la descarga y seguir `INSTALL.md`.
