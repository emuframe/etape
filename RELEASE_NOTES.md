# ETAPE 0.1.10 (beta)

Espanol mas abajo.

## English

Public beta of Emuframe Tape Server (ETAPE), a virtual tape library for IBM z/OS 3.1 and
3.2.  ETAPE can activate by itself after an IPL, its z/OS part and its web are smaller to
download, and rare failures of the tape server are mended.  Not for production.

**Published on 2 January 2027 · valid until 2 January 2028** (one year from its
publication; `LICENSE`, section 10).  A laboratory project, for
research and learning: provided as is and without support.

The release files are fixed.  The latest documentation is in the main
branch of this repository and at https://etape.emuframe.com.

**What is new**

- **ETAPE can activate by itself when it starts: `AUTOACT=YES`**, in the procedure or in one `S ETAPESRV`.  After an IPL
  nobody has to type `F ETAPESRV,ACTIVATE`, and if the tape server does not answer yet, the jobs wait and ETAPE connects
  by itself when it comes back.  The default is `NO`, and then nothing changes.  How it works and when not to use it, in
  the administration guide, 2.1; what an IPL can set by itself, in `INSTALL.en.md`, 4, "After each IPL".
- **The z/OS part is seven times smaller to download:** 0.6 MB instead of 4.1 MB.  It works as before.
- **The first load of the web takes 0.41 MB instead of 1.76 MB**, fonts apart: the server sends it compressed.  It carries
  only the fonts it uses, and it looks the same.

**What is mended**

- **Extending a tape on Windows (`DISP=MOD`) while the server was still reading it for the first time** could fail at the
  close if the disk took several seconds to answer, and a good tape was left to be recovered.  Now it waits for the disk.
- **High availability:** a server without `ha` and a node that started at the same moment on the same store could both
  take it.  Now one of them withdraws.
- **`STATUS` said `CONNECTED FD=002`** after an ACTIVATE that had not connected with the tape server.  Now it says `NOT
  CONNECTED`.
- **In the web,** a form that is open follows what another operator saves, and the Overview no longer says that the server
  is of an earlier version while it does not answer.

None of the failures of the tape server was seen in a job: tests that delay its parts on purpose found them.  Every change
is in `CHANGELOG.md`.

**Known limits.**  TLS between z/OS and the tape server was tested with programs, not with
the AT-TLS of a z/OS.  The NAS was tested with a file server of another machine, by SMB
and NFS 4.2; NFS 3 and other makers' devices, not yet.  The cloud level was tested
with one provider and tapes of 200 MB: with another, begin with
`python tools/etape_cloud.py --config FILE probe` and with copies.  Adding to a
tape of many GB (`DISP=MOD`) in a slow folder can take longer than z/OS waits
(`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2).  On Linux, a folder by SMB needs kernel 6.17 or
later, or one with the fix of September 2025: without it a state file of the server
can be lost (same section).  The rest, in `ETAPE_BETA_LIMITS.en.md`.

**Updating from 0.1.9** (`INSTALL.en.md`, 7): both sides together, without an IPL.

- **No exit has to be reloaded:** `IFG019VM`, `ETAPUX20` and `ETAPSCRD` are the same, and so are `SCRDELTA` and `SCRFULL`.
- The z/OS part takes no new common storage.
- **In the procedure of 0.1.9 only the `STEPLIB` changes,** to the new library (`INSTALL.en.md`, 7.2, point 3).  Only to
  use `AUTOACT`, take also the two changed lines of `ETAPESRV_PROC.jcl` (`PROC` and `EXEC`, which now continues in the
  next one).  Leave `AUTOACT=NO` until the first activation has gone well.
- The configuration and the tapes do not change.

**Updating from 0.1.6 or earlier**: also what the notes of 0.1.9 say
(https://github.com/emuframe/etape/releases/tag/v0.1.9).  Above all, `IFG019VM` is another one than that of 0.1.6: its
three exits are reloaded (`INSTALL.en.md`, 7.2), and first look whether z/OS had already taken one out.

**Going back to 0.1.9** (`INSTALL.en.md`, 7.3): both sides together, after a normal DEACTIVATE.  Nothing has to be taken
out of the configuration, no exit is reloaded and the tapes serve both.  With the new procedure, 0.1.9 says `ETAP007W` and
starts inactive: give `F ETAPESRV,ACTIVATE`.  Whoever puts the procedure of 0.1.9 back also takes `AUTOACT` out of every
`S ETAPESRV` that the system gives: that procedure does not know it, and the start ends in a JCL error (`IEFC657I`).  To an
earlier version, also what the notes of 0.1.9 say.

**Release files**

- `etape-zos-0.1.10.xmit`: the z/OS part (a TSO TRANSMIT of the load
  library): `ETAPESRV` (the started task), `IFG019VM` (the OCE exit),
  `ETAPUX20` (the DFSMSrmm `EDG_EXIT200` exit) and `ETAPSCRD` (the
  program of the scratch jobs).
- `etape-0.1.10.zip`: the tape server, the built web, the operator tools,
  the Dockerfile of the container image (the image is built from it),
  the sample JCL and configuration and the documentation.
- `etape-web-0.1.10.sbom.cdx.json`: the web's SBOM.
- `SHA256SUMS`, and a provenance attestation per file.

**Requirements and limits**: z/OS 3.1 or 3.2; by default, only on IBM Z
Development and Test Environment or an equivalent environment that z/OS
identifies as machine type 1090.  `EMULATOR=NO` in
ETAPECFG removes that gate at the risk of whoever uses it: a real machine
is not supported in the beta (`INSTALL.en.md`, 2.3).  The rest in
`INSTALL.en.md` and `ETAPE_BETA_LIMITS.en.md`.

**Install**: verify the download and follow `INSTALL.en.md`.

## Espanol

Beta publica de Emuframe Tape Server (ETAPE), una libreria de cintas virtual para IBM z/OS
3.1 y 3.2.  ETAPE puede activarse solo tras un IPL, su parte de z/OS y su web pesan menos al
descargarlas, y se arreglan fallos raros del servidor de cintas.  No es para produccion.

**Publicada el 2 de enero de 2027 · valida hasta el 2 de enero de 2028** (un ano desde su
publicacion; `LICENSE`, apartado 10).  Proyecto de laboratorio, de
investigacion y aprendizaje: se entrega tal cual y sin soporte.

Los ficheros de la release no cambian.  La documentacion mas reciente
esta en la rama principal de este repositorio y en
https://etape.emuframe.com.

**Lo nuevo**

- **ETAPE puede activarse solo al arrancar: `AUTOACT=YES`**, en el procedimiento o en un `S ETAPESRV`.  Tras un IPL nadie
  tiene que escribir `F ETAPESRV,ACTIVATE`, y si el servidor de cintas aun no contesta, los trabajos esperan y ETAPE
  conecta solo cuando vuelve.  Por defecto es `NO`, y entonces nada cambia.  Como funciona y cuando no usarla, en la guia
  de administracion, 2.1; lo que un IPL puede poner solo, en `INSTALL.md`, 4, "Tras cada IPL".
- **La parte de z/OS pesa siete veces menos al descargarla:** 0,6 MB en lugar de 4,1 MB.  Funciona igual.
- **La primera carga de la web son 0,41 MB en lugar de 1,76 MB**, fuentes aparte: el servidor la envia comprimida.  Lleva
  solo las letras que usa, y se ve igual.

**Lo arreglado**

- **Ampliar una cinta en Windows (`DISP=MOD`) mientras el servidor aun la leia por primera vez** podia fallar en el cierre
  si el disco tardaba varios segundos en contestar, y una cinta buena quedaba por recuperar.  Ahora espera al disco.
- **Alta disponibilidad:** un servidor sin `ha` y un nodo que arrancaban en el mismo momento sobre el mismo almacen podian
  quedarse los dos con el.  Ahora uno de los dos se retira.
- **`STATUS` decia `CONNECTED FD=002`** tras un ACTIVATE que no habia conectado con el servidor de cintas.  Ahora dice
  `NOT CONNECTED`.
- **En la web,** un formulario abierto sigue lo que guarda otro operador, y el Resumen ya no dice que el servidor es de una
  version anterior mientras no contesta.

Ninguno de los fallos del servidor de cintas se vio en un trabajo: los encontraron pruebas que retrasan sus partes a
proposito.  Todos los cambios estan en `CHANGELOG.md`.

**Limites conocidos.**  TLS entre z/OS y el servidor de cintas se ha probado con programas,
no con el AT-TLS de un z/OS.  El NAS se ha probado con un servidor de ficheros de otra
maquina, por SMB y NFS 4.2; NFS 3 y los equipos de otros fabricantes, aun no.  El
nivel de nube se ha probado con un proveedor y cintas de 200 MB: con otro, empezar
por `python tools/etape_cloud.py --config FICHERO probe` y por copias.  Ampliar una
cinta de muchos GB (`DISP=MOD`) en una carpeta lenta puede tardar mas de lo que z/OS
espera (`ETAPE_ADMIN_GUIDE.md`, 4.3.2).  En Linux, una carpeta por SMB pide un nucleo
6.17 o posterior, o uno con el arreglo de septiembre de 2025: sin el se puede perder un
fichero de estado del servidor (mismo apartado).  Los demas, en `ETAPE_BETA_LIMITS.md`.

**Actualizar desde la 0.1.9** (`INSTALL.md`, 7): los dos lados a la vez, sin IPL.

- **Ninguna salida que recargar:** `IFG019VM`, `ETAPUX20` y `ETAPSCRD` son los mismos, y tambien `SCRDELTA` y `SCRFULL`.
- La parte de z/OS no toma memoria comun nueva.
- **En el procedimiento de la 0.1.9 solo cambia el `STEPLIB`,** a la biblioteca nueva (`INSTALL.md`, 7.2, punto 3).  Solo
  para usar `AUTOACT`, tomar tambien las dos lineas cambiadas de `ETAPESRV_PROC.jcl` (`PROC` y `EXEC`, que ahora sigue en
  la linea siguiente).  Dejar `AUTOACT=NO` hasta que la primera activacion haya ido bien.
- No cambian la configuracion ni las cintas.

**Actualizar desde la 0.1.6 o una anterior**: ademas, lo que dicen las notas de la 0.1.9
(https://github.com/emuframe/etape/releases/tag/v0.1.9).  Sobre todo, `IFG019VM` no es el de la 0.1.6: se recargan sus tres
salidas (`INSTALL.md`, 7.2), y antes se mira si z/OS ya habia quitado alguna.

**Volver a la 0.1.9** (`INSTALL.md`, 7.3): los dos lados a la vez, tras un DEACTIVATE normal.  No hay que quitar nada de la
configuracion, no se recarga ninguna salida y las cintas sirven a las dos.  Con el procedimiento nuevo, la 0.1.9 dice
`ETAP007W` y arranca inactiva: dar `F ETAPESRV,ACTIVATE`.  Quien vuelva a poner el procedimiento de la 0.1.9 quita tambien
`AUTOACT` de cada `S ETAPESRV` que da el sistema: ese procedimiento no lo conoce, y el arranque acaba en un error de JCL
(`IEFC657I`).  A una version anterior, ademas lo que dicen las notas de la 0.1.9.

**Ficheros de la release**

- `etape-zos-0.1.10.xmit`: la parte de z/OS (TSO TRANSMIT de la biblioteca
  de carga): `ETAPESRV` (la tarea iniciada), `IFG019VM` (la salida OCE),
  `ETAPUX20` (la salida `EDG_EXIT200` de DFSMSrmm) y `ETAPSCRD` (el
  programa de los trabajos de scratch).
- `etape-0.1.10.zip`: el servidor de cintas, la web ya construida, las
  herramientas del operador, el Dockerfile de la imagen de contenedor (la
  imagen se construye desde el), las muestras de JCL y configuracion y
  la documentacion.
- `etape-web-0.1.10.sbom.cdx.json`: la SBOM de la web.
- `SHA256SUMS`, y una atestacion de procedencia por fichero.

**Requisitos y limites**: z/OS 3.1 o 3.2; por defecto, solo en IBM Z
Development and Test Environment o en un entorno equivalente que z/OS
identifique como tipo de maquina 1090.  `EMULATOR=NO`
en ETAPECFG quita esa puerta por cuenta y riesgo de quien lo use: una
maquina real no tiene soporte en la beta (`INSTALL.md`, 2.3).  El resto,
en `INSTALL.md` y `ETAPE_BETA_LIMITS.md`.

**Instalar**: comprobar la descarga y seguir `INSTALL.md`.
