# ETAPE 0.1.4 (beta)

Espanol mas abajo.

## English

A serious fix of the z/OS part, and a choice of where the tapes are kept, for
the public beta of Emuframe Tape Server (ETAPE), a virtual tape library for IBM
z/OS 3.1 and 3.2.  Not for production.

**Published on 28 December 2026 · valid until 28 December 2027** (one year from its
publication; `LICENSE`, section 10).  A laboratory project, for
research and learning: provided as is and without support.

The release files are fixed.  The latest documentation is in the main
branch of this repository and at https://etape.emuframe.com.

**The reason to update.**  With 0.1.3 and earlier, `DS QT` on an ETAPE unit
that a job is using can leave that job waiting for ever.  Now the job goes on:
the command answers code 07 for that unit while its job waits for data or for
its tape, and the console says so (`ETAP635I`).  Until you update, do not use
`DS QT` on a unit in use; if it happened, cancel the job or use
`FAIL,UNIT=dddd`: no IPL is needed.

**What is new**

- **The tapes on a NAS** (SMB or NFS).  The server finds out that the folder is
  on the network and flushes to the file server what each job writes; on SMB it
  also reads it back and compares it.  On Linux it does not start with mount
  options that can lose data.  `python tools/etape_storage.py FOLDER` tries the
  folder first.  `ETAPE_ADMIN_GUIDE.en.md`, 4.3.2.
- **A cloud level, compatible with S3.**  Each closed tape is copied to a
  bucket and checked; if you want, the tapes that are not used leave the disk
  and come back when a job asks for them (`ETAP633I`, `ETAP634I`).  From the
  bucket, a library whose disk was lost can be made again.  The web has a new
  page, "Cloud".  `ETAPE_ADMIN_GUIDE.en.md`, 4.3.3.
- **A folder that stops answering** makes wait only the units of its own
  libraries.  A job that was reading waits and goes on by itself when the
  folder is back.  If it is not back within about a minute, a job that was
  writing ends with an I/O error and its volume is retained, and one that asks
  for a tape ends with S413.
- **Python without the global lock (3.14t)** can be used for the server, as an
  option for many tapes at once.  `INSTALL.en.md`, 2.2.

With the tapes on a local disk and nothing new in the configuration, normal
work does not change.  Every change is in `CHANGELOG.md`.

**Known limits.**  The NAS was tested with SMB on a file server of another
machine; NFS and other makers' devices, not yet.  The cloud level was tested
with a test S3 store, not yet with a provider: begin with
`python tools/etape_cloud.py --config FILE probe` and with copies.  Both were
tested with z/OS and the tape server on Windows; with the server on Linux or
in the container, not yet.  Adding to a tape of many
GB (`DISP=MOD`) in a slow folder can take longer than z/OS waits
(`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2).

**Updating from 0.1.3** (`INSTALL.en.md`, 7): both sides together, without an
IPL.

- `IFG019VM`, `ETAPUX20`, `ETAPSCRD`, `SCRDELTA` and `SCRFULL` do not change:
  no exit is reloaded.
- The first ACTIVATE takes about 3.1 MB of fixed ECSA for its new channel
  core, once; the previous one stays until the IPL.  Without it, the ACTIVATE
  is refused (`ETAP333E`).
- The configuration, the tapes and the service do not change.
- If the folder of a library is already on the network (for example, with high
  availability), try it before the update with
  `python tools/etape_storage.py FOLDER` of 0.1.4: writing is slower now, and
  on Linux the server does not start with mount options that can lose data
  (`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2).
- If the previous started task ended badly (CANCEL, ABEND), first a cycle
  with its same version ("Keep the previous library").

**Updating from 0.1.1 or 0.1.0**: also what the notes of 0.1.3 say: the three
exits are reloaded, and `SCRDELTA` and `SCRFULL` are replaced.

**Going back to 0.1.3** (`INSTALL.en.md`, 7.3): both sides together, after a
normal DEACTIVATE with 0.1.4.  If the cloud level is used, first
`python tools/etape_cloud.py --config FILE recall-all`, with the server
running, until it says that every volume is on the disk or that none is only in
the cloud: the earlier server takes a tape that is only in the cloud for a lost
one.  Then take the keys `cloud` and `storage` out of the configuration: 0.1.3
does not know them and does not start.  If a library is on a NAS, 0.1.3 also
starts there, but without the protections of 4.3.2: a restart of the file
server could lose data that a job took as good.  With the server stopped, first
copy the whole folder of that library to a local disk and put that one in its
`tape_directory`.

**Release files**

- `etape-zos-0.1.4.xmit`: the z/OS part (a TSO TRANSMIT of the load
  library): `ETAPESRV` (the started task), `IFG019VM` (the OCE exit),
  `ETAPUX20` (the DFSMSrmm `EDG_EXIT200` exit) and `ETAPSCRD` (the
  program of the scratch jobs).
- `etape-0.1.4.zip`: the tape server, the built web, the operator tools,
  the Dockerfile of the container image (the image is built from it),
  the sample JCL and configuration and the documentation.
- `etape-web-0.1.4.sbom.cdx.json`: the web's SBOM.
- `SHA256SUMS`, and a provenance attestation per file.

**Requirements and limits**: z/OS 3.1 or 3.2; by default, only on IBM Z
Development and Test Environment or an equivalent environment that z/OS
identifies as machine type 1090.  `EMULATOR=NO` in
ETAPECFG removes that gate at the risk of whoever uses it: a real machine
is not supported in the beta (`INSTALL.en.md`, 2.3).  The rest in
`INSTALL.en.md` and `ETAPE_BETA_LIMITS.en.md`.

**Install**: verify the download and follow `INSTALL.en.md`.

## Espanol

Un arreglo grave en la parte de z/OS, y la eleccion de donde se guardan las
cintas, para la beta publica de Emuframe Tape Server (ETAPE), una libreria de
cintas virtual para IBM z/OS 3.1 y 3.2.  No es para produccion.

**Publicada el 28 de diciembre de 2026 · valida hasta el 28 de diciembre de 2027** (un ano desde su
publicacion; `LICENSE`, apartado 10).  Proyecto de laboratorio, de
investigacion y aprendizaje: se entrega tal cual y sin soporte.

Los ficheros de la release no cambian.  La documentacion mas reciente
esta en la rama principal de este repositorio y en
https://etape.emuframe.com.

**La razon para actualizar.**  Con la 0.1.3 y las anteriores, un `DS QT` a una
unidad de ETAPE que un trabajo esta usando puede dejar a ese trabajo esperando
para siempre.  Ahora el trabajo sigue: el mandato contesta el codigo 07 en esa
unidad mientras su trabajo espera datos o su cinta, y la consola lo dice
(`ETAP635I`).  Hasta actualizar, no usar `DS QT` en una unidad en uso; si ya
paso, cancelar el trabajo o usar `FAIL,UNIT=dddd`: no hace falta un IPL.

**Lo nuevo**

- **Las cintas en un NAS** (SMB o NFS).  El servidor averigua que la carpeta
  esta en la red y fuerza al servidor de ficheros lo que escribe cada trabajo;
  en SMB, ademas, lo vuelve a leer y lo compara.  En Linux no arranca con
  opciones de montaje que pueden perder datos.  `python tools/etape_storage.py
  CARPETA` prueba antes la carpeta.  `ETAPE_ADMIN_GUIDE.md`, 4.3.2.
- **Un nivel de nube, compatible con S3.**  Cada cinta cerrada se copia a un
  bucket y se comprueba; si se quiere, las cintas que no se usan salen del
  disco y vuelven cuando un trabajo las pide (`ETAP633I`, `ETAP634I`).  Desde el
  bucket se puede rehacer una libreria que perdio su disco.  La web tiene una
  pagina nueva, "Nube".  `ETAPE_ADMIN_GUIDE.md`, 4.3.3.
- **Una carpeta que deja de contestar** solo hace esperar a las unidades de sus
  librerias.  Un trabajo que leia espera y sigue solo cuando la carpeta vuelve.
  Si no vuelve en un minuto mas o menos, un trabajo que escribia acaba con error
  de E/S y su volumen queda retenido, y uno que pide una cinta acaba con S413.
- **Python sin el cerrojo global (3.14t)** sirve para el servidor, como opcion
  para muchas cintas a la vez.  `INSTALL.md`, 2.2.

Con las cintas en un disco local y sin nada nuevo en la configuracion, el
trabajo normal no cambia.  Todos los cambios estan en `CHANGELOG.md`.

**Limites conocidos.**  El NAS se ha probado con SMB en un servidor de otra
maquina; NFS y los equipos de otros fabricantes, aun no.  El nivel de nube se
ha probado con un almacen S3 de pruebas, aun no con un proveedor: empezar por
`python tools/etape_cloud.py --config FICHERO probe` y por copias.  Los dos se
han probado con z/OS y el servidor de cintas en Windows; con el servidor en
Linux o en el contenedor, aun no.  Ampliar una cinta de muchos
GB (`DISP=MOD`) en una carpeta lenta puede tardar mas de lo que z/OS espera
(`ETAPE_ADMIN_GUIDE.md`, 4.3.2).

**Actualizar desde la 0.1.3** (`INSTALL.md`, 7): los dos lados a la vez, sin
IPL.

- `IFG019VM`, `ETAPUX20`, `ETAPSCRD`, `SCRDELTA` y `SCRFULL` no cambian: no se
  recarga ninguna salida.
- El primer ACTIVATE toma unos 3,1 MB de ECSA fija para su nucleo de canal
  nuevo, una vez; el anterior queda hasta el IPL.  Sin ella, el ACTIVATE se
  rechaza (`ETAP333E`).
- No cambian la configuracion, las cintas ni el servicio.
- Si la carpeta de una libreria ya esta en la red (por ejemplo, con alta
  disponibilidad), probarla antes de actualizar con
  `python tools/etape_storage.py CARPETA` de la 0.1.4: ahora se escribe mas
  despacio, y en Linux el servidor no arranca con opciones de montaje que
  pueden perder datos (`ETAPE_ADMIN_GUIDE.md`, 4.3.2).
- Si la tarea iniciada anterior acabo mal (CANCEL, ABEND), primero un ciclo
  con su misma version ("Guardar la biblioteca
  anterior").

**Actualizar desde la 0.1.1 o la 0.1.0**: ademas, lo que dicen las notas de la
0.1.3: se recargan las tres salidas y se cambian `SCRDELTA` y `SCRFULL`.

**Volver a la 0.1.3** (`INSTALL.md`, 7.3): los dos lados a la vez, tras un
DEACTIVATE normal con la 0.1.4.  Si se usa el nivel de nube, antes
`python tools/etape_cloud.py --config FICHERO recall-all`, con el servidor en
marcha, hasta que diga que todas las cintas estan en el disco
(`Every volume of ... is on the disk`) o que ninguna esta solo en la nube
(`No volume is only in the cloud`): el servidor anterior da por perdida una
cinta que solo esta en la nube.  Despues, quitar de la configuracion las claves
`cloud` y `storage`: la 0.1.3 no las conoce y no arranca.  Si una libreria esta
en un NAS, la 0.1.3 tambien arranca ahi, pero sin las protecciones de 4.3.2: un
reinicio del servidor de ficheros podria perder datos que un trabajo dio por
buenos.  Con el servidor parado, copiar antes la carpeta entera de esa libreria
a un disco local y poner esa en su `tape_directory`.

**Ficheros de la release**

- `etape-zos-0.1.4.xmit`: la parte de z/OS (TSO TRANSMIT de la biblioteca
  de carga): `ETAPESRV` (la tarea iniciada), `IFG019VM` (la salida OCE),
  `ETAPUX20` (la salida `EDG_EXIT200` de DFSMSrmm) y `ETAPSCRD` (el
  programa de los trabajos de scratch).
- `etape-0.1.4.zip`: el servidor de cintas, la web ya construida, las
  herramientas del operador, el Dockerfile de la imagen de contenedor (la
  imagen se construye desde el), las muestras de JCL y configuracion y
  la documentacion.
- `etape-web-0.1.4.sbom.cdx.json`: la SBOM de la web.
- `SHA256SUMS`, y una atestacion de procedencia por fichero.

**Requisitos y limites**: z/OS 3.1 o 3.2; por defecto, solo en IBM Z
Development and Test Environment o en un entorno equivalente que z/OS
identifique como tipo de maquina 1090.  `EMULATOR=NO`
en ETAPECFG quita esa puerta por cuenta y riesgo de quien lo use: una
maquina real no tiene soporte en la beta (`INSTALL.md`, 2.3).  El resto,
en `INSTALL.md` y `ETAPE_BETA_LIMITS.md`.

**Instalar**: comprobar la descarga y seguir `INSTALL.md`.
