# ETAPE 0.1.1 (beta)

Espanol mas abajo.

## English

A fix of the public beta of Emuframe Tape Server (ETAPE), a virtual tape
library for IBM z/OS 3.1 and 3.2.  Not for production.

**Published on 23 December 2026 · valid until 23 December 2027** (one year from its
publication; `LICENSE`, section 10).  A laboratory project, for
research and learning: provided as is and without support.

The release files are fixed.  The latest documentation is in the main
branch of this repository and at https://etape.emuframe.com.

**What is fixed** (found by reviewing the code, the last two against IBM's
manuals; none was seen in normal work):

- **Recovery after the started task ends badly.**  If ETAPE cannot prove
  that the previous started task has finished and z/OS cannot say at that
  moment where ETAPE keeps its record of storage areas, the ACTIVATE now
  stops before it changes anything (`ETAP745W`, `ETAP297E` and
  `ETAP082E`), and the next START does the recovery.  Before, a later START
  could free storage that was still in use.  `ETAPE_ADMIN_GUIDE.en.md`,
  9.7.
- **A job waiting for the tape when the started task ends badly.**  If the
  job was not running for some seconds at that moment (swapped out, for
  example), it could be left waiting until a CANCEL.  Now it gets its I/O
  error when it runs again.
- **3480, supervisor commands.**  After a MODE SET that inhibits them,
  SUSPEND MULTIPATH RECONNECTION and SENSE PATH GROUP ID now end with a
  command reject, as on the real unit.
- **SYNCHRONIZE** now reports an incorrect length when the channel program
  does not suppress it, as on the real unit.

Nothing else changes: the tape server and the web are those of 0.1.0
except for the version they show.

**Updating from 0.1.0** (`INSTALL.en.md`, 7): both sides together, without
an IPL.  `IFG019VM` and `ETAPUX20` do not change: their exits are not
reloaded.  The configuration, the tapes and the service do not change
either.  The first ACTIVATE of 0.1.1 takes about 3.1 MB of fixed ECSA for
its new channel core, once; that of 0.1.0 stays until the IPL.  If the
started task of 0.1.0 ended badly (CANCEL, ABEND), first a cycle with 0.1.0
("Keep the previous library").

**Release files**

- `etape-zos-0.1.1.xmit`: the z/OS part (a TSO TRANSMIT of the load
  library): `ETAPESRV` (the started task), `IFG019VM` (the OCE exit),
  `ETAPUX20` (the DFSMSrmm `EDG_EXIT200` exit) and `ETAPSCRD` (the
  program of the scratch jobs).
- `etape-0.1.1.zip`: the tape server, the built web, the operator tools,
  the Dockerfile of the container image (the image is built from it),
  the sample JCL and configuration and the documentation.
- `etape-web-0.1.1.sbom.cdx.json`: the web's SBOM.
- `SHA256SUMS`, and a provenance attestation per file.

**Requirements and limits**: z/OS 3.1 or 3.2; by default, only on IBM Z
Development and Test Environment or an equivalent environment that z/OS
identifies as machine type 1090.  `EMULATOR=NO` in
ETAPECFG removes that gate at the risk of whoever uses it: a real machine
is not supported in the beta (`INSTALL.en.md`, 2.3).  The rest in
`INSTALL.en.md` and `ETAPE_BETA_LIMITS.en.md`.

**Install**: verify the download and follow `INSTALL.en.md`.

## Espanol

Un arreglo de la beta publica de Emuframe Tape Server (ETAPE), una
libreria de cintas virtual para IBM z/OS 3.1 y 3.2.  No es para produccion.

**Publicada el 23 de diciembre de 2026 · valida hasta el 23 de diciembre de 2027** (un ano desde su
publicacion; `LICENSE`, apartado 10).  Proyecto de laboratorio, de
investigacion y aprendizaje: se entrega tal cual y sin soporte.

Los ficheros de la release no cambian.  La documentacion mas reciente
esta en la rama principal de este repositorio y en
https://etape.emuframe.com.

**Lo que arregla** (hallado al revisar el codigo, los dos ultimos contra
los manuales de IBM; nada de ello se vio en el trabajo normal):

- **La recuperacion tras un mal final de la tarea iniciada.**  Si ETAPE no
  puede probar que la tarea anterior ha acabado y en ese momento z/OS no
  puede decir donde guarda ETAPE el registro de sus areas de memoria, el
  ACTIVATE se para ahora antes de cambiar nada (`ETAP745W`,
  `ETAP297E` y `ETAP082E`) y el START siguiente hace la recuperacion.
  Antes, un START posterior podia liberar memoria aun en uso.
  `ETAPE_ADMIN_GUIDE.md`, 9.7.
- **Un trabajo que espera la cinta cuando la tarea iniciada acaba mal.**  Si
  en ese momento el trabajo llevaba unos segundos sin ejecutarse (sacado de
  memoria, por ejemplo), podia quedarse esperando hasta un CANCEL.  Ahora
  recibe su error de E/S cuando vuelve a ejecutarse.
- **3480, ordenes de supervisor.**  Tras un MODE SET que las inhibe,
  SUSPEND MULTIPATH RECONNECTION y SENSE PATH GROUP ID acaban ahora con un
  command reject, como en la unidad real.
- **SYNCHRONIZE** avisa ahora de una longitud incorrecta cuando el programa
  de canal no la suprime, como en la unidad real.

No cambia nada mas: el servidor de cintas y la web son los de la 0.1.0,
salvo la version que muestran.

**Actualizar desde la 0.1.0** (`INSTALL.md`, 7): los dos lados a la vez,
sin IPL.  `IFG019VM` y `ETAPUX20` no cambian: sus salidas no se recargan.
Tampoco cambian la configuracion, las cintas ni el servicio.  El primer
ACTIVATE de la 0.1.1 toma unos 3,1 MB de ECSA fija para su nucleo de canal
nuevo, una vez; el de la 0.1.0 queda hasta el IPL.  Si la tarea iniciada de
la 0.1.0 acabo mal (CANCEL, ABEND), primero un ciclo con la 0.1.0 ("Guardar
la biblioteca anterior").

**Ficheros de la release**

- `etape-zos-0.1.1.xmit`: la parte de z/OS (TSO TRANSMIT de la biblioteca
  de carga): `ETAPESRV` (la tarea iniciada), `IFG019VM` (la salida OCE),
  `ETAPUX20` (la salida `EDG_EXIT200` de DFSMSrmm) y `ETAPSCRD` (el
  programa de los trabajos de scratch).
- `etape-0.1.1.zip`: el servidor de cintas, la web ya construida, las
  herramientas del operador, el Dockerfile de la imagen de contenedor (la
  imagen se construye desde el), las muestras de JCL y configuracion y
  la documentacion.
- `etape-web-0.1.1.sbom.cdx.json`: la SBOM de la web.
- `SHA256SUMS`, y una atestacion de procedencia por fichero.

**Requisitos y limites**: z/OS 3.1 o 3.2; por defecto, solo en IBM Z
Development and Test Environment o en un entorno equivalente que z/OS
identifique como tipo de maquina 1090.  `EMULATOR=NO`
en ETAPECFG quita esa puerta por cuenta y riesgo de quien lo use: una
maquina real no tiene soporte en la beta (`INSTALL.md`, 2.3).  El resto,
en `INSTALL.md` y `ETAPE_BETA_LIMITS.md`.

**Instalar**: comprobar la descarga y seguir `INSTALL.md`.
