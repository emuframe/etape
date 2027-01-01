# ETAPE 0.1.9 (beta)

Espanol mas abajo.

## English

Three versions together, for the public beta of Emuframe Tape Server (ETAPE), a virtual
tape library for IBM z/OS 3.1 and 3.2: corrections of the z/OS part (0.1.7); alerts,
metrics and a better start of the tape server (0.1.8); and a server that is restarted,
copied and searched without stopping the tapes (0.1.9).  Not for production.

**Published on 1 January 2027 · valid until 1 January 2028** (one year from its
publication; `LICENSE`, section 10).  A laboratory project, for
research and learning: provided as is and without support.

The release files are fixed.  The latest documentation is in the main
branch of this repository and at https://etape.emuframe.com.

**The reason to update.**  With 0.1.6 and earlier, an abend inside ETAPE's OCE exit
makes z/OS take the exit out: from then on the output tapes of every job end well
without ETAPE's confirmation, and ETAPE does not say so until the next ACTIVATE; only z/OS
does, once, with a `CSV430I` that names `IFG019VM`.  It was never seen in normal work; it
was forced in tests.

**What is mended in the z/OS part**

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
- **The audit trail no longer loses records when the units of the configuration change their order.**  With the same
  units in another order in `UNITS=`, and no IPL between, part of the jobs left no record and gaps were announced that
  were not there, until the next IPL or change of units.  No data, mount nor unit was affected.  The first ACTIVATE
  mends it.
- **What the audit trail had not sent yet is kept when the units change.**  Before, the last records before the
  DEACTIVATE, or those of a time without the server, could be lost and nothing said so.
- **ETAPE says when it has no storage for the audit trail** (`ETAP759W`, new) instead of leaving it out in silence.

- **The messages of ETAPESRV say which unit and which job** (` UNIT=dddd`, ` JOB=jjjjjjjj`, at the end), and
  `F ETAPESRV,HELP` lists the orders.

**What is new in the tape server and the web**

- **Restart or stop the server without failing a job**, from the web or with `tools/etape_drain.py`: it waits until no
  volume is mounted and says which jobs it waits for.  An installed service needs a change (guide, 2.4).
- **Take back a tape returned to scratch by mistake**, while its image is in quarantine: it shows what can come back and
  the z/OS commands to give, in their order (guide, 6.3.1).
- **Back up the server with the tapes in use**, with `tools/etape_backup.py`, and restore it in an empty folder.
- **In the web:** which job has each unit, the card of each tape, a search box for tapes, the use by job and by user, more
  filters in the audit, and downloads in CSV and JSON.
- **The passwords of the management API have rules**, one that somebody else sets is changed at the first sign-in, and
  a service key can be replaced with time to change it.  The rules are the key `security` of the configuration.
- **TLS between z/OS and the tape server**, off by default, with AT-TLS.  Its z/OS side is not proved yet: see the limits.
- **Alerts:** the server says what needs somebody, in the web, the API and the log, and can send it (a webhook or a
  syslog).
- **Metrics for Prometheus**, with an example of rules and of a dashboard.
- **The network folder of a library can be missing when the server starts:** the others are served, and that one comes
  in by itself (in Docker, with a `docker restart` once it is mounted).  Not the first library: the server waits for
  its folder.  On Linux, change the lines that waited for the NAS (`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2); in Docker, take
  them out (`INSTALL.en.md`, 5.2).
- **The API has a description for programs**, and there is an optional MCP server for an AI assistant.

Every change is in `CHANGELOG.md`.

**Known limits.**  TLS between z/OS and the tape server was tested with programs, not with
the AT-TLS of a z/OS.  The NAS was tested with a file server of another machine, by SMB
and NFS 4.2; NFS 3 and other makers' devices, not yet.  The cloud level was tested
with one provider and tapes of 200 MB: with another, begin with
`python tools/etape_cloud.py --config FILE probe` and with copies.  Adding to a
tape of many GB (`DISP=MOD`) in a slow folder can take longer than z/OS waits
(`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2).  On Linux, a folder by SMB needs kernel 6.17 or
later, or one with the fix of September 2025: without it a state file of the server
can be lost (same section).  The rest, in `ETAPE_BETA_LIMITS.en.md`.

**Updating from 0.1.6** (`INSTALL.en.md`, 7): both sides together, without an IPL.

- **First look whether z/OS had already taken an exit out:** a `CSV430I` that names
  `IFG019VM` in the SYSLOG, or `IFG019VM` missing or inactive in
  `D PROG,EXIT,EXITNAME=` of `OCE_VOLUMEMOUNT`, `OCE_FILESTART` or `OCE_FILEEND`.  The
  reload puts it back and the ACTIVATE then says nothing.  If it was out, run again the
  jobs that closed an output tape from that `CSV430I` until the exit was in place again,
  even if they ended RC 0.
- **`IFG019VM` changes: reload its three exits** (`INSTALL.en.md`, 7.2).  `ETAPSCRD`
  changes and comes in the same library; `ETAPUX20` does not, and `SCRDELTA` and
  `SCRFULL` only in a comment.
- The first ACTIVATE takes about 13 KB of fixed ECSA for the copy of the new exit, once, and 1 MB of ECSA for
  the ring of the audit trail.
  Without the 13 KB, the ACTIVATE is refused (`ETAP104E`, and `ETAP105I` with `S=11`).  Without the 1 MB, ETAPE serves
  the tapes with no audit trail until there is some, and says so (`ETAP759W`).
- If the previous started task ended badly (CANCEL, ABEND), first a cycle with its same
  version ("Keep the previous library").
- **The `-release` folders of the quarantine are deleted after `quarantine_days` too**, from the first purge of this
  version on.  Its log says how many there are and from which day: look at them before.
- The configuration and the tapes do not change.  With `security`, and with `disk_space.refuse_scratch_percent`, new
  keys that are not needed, see the guide.

**Updating from 0.1.4 or earlier**: also what the notes of 0.1.6 say, for the ECSA of the
channel core, the service of the tape server and the libraries on a network folder.

**Going back to 0.1.6** (`INSTALL.en.md`, 7.3): both sides together, after a normal DEACTIVATE, and the three exits with
the library of 0.1.6.  **Put that library back also in the `STEPLIB` of the last step of `SCRDELTA` and `SCRFULL`**:
with an earlier started task, the `ETAPSCRD` of 0.1.9 ends RC 8 with `ETAP758W` whenever it sends a notice, although the
server answered.  Take the new keys out of the configuration, if they were put in (`metrics`, `alerts`, `security`,
`journal_reads`, `tls` and `tls_names` of a system, and `refuse_scratch_percent` of `disk_space`, also in a library),
and the new options out of the command of the server (`--instance-name`, `--etp2-tls-cert`, `--etp2-tls-key` and
`--etp2-tls-client-ca`): the server of 0.1.6 does not start with any of them.  The tapes serve both.  To an earlier
version, the same and what the notes of 0.1.6 say.

**Release files**

- `etape-zos-0.1.9.xmit`: the z/OS part (a TSO TRANSMIT of the load
  library): `ETAPESRV` (the started task), `IFG019VM` (the OCE exit),
  `ETAPUX20` (the DFSMSrmm `EDG_EXIT200` exit) and `ETAPSCRD` (the
  program of the scratch jobs).
- `etape-0.1.9.zip`: the tape server, the built web, the operator tools,
  the Dockerfile of the container image (the image is built from it),
  the sample JCL and configuration and the documentation.
- `etape-web-0.1.9.sbom.cdx.json`: the web's SBOM.
- `SHA256SUMS`, and a provenance attestation per file.

**Requirements and limits**: z/OS 3.1 or 3.2; by default, only on IBM Z
Development and Test Environment or an equivalent environment that z/OS
identifies as machine type 1090.  `EMULATOR=NO` in
ETAPECFG removes that gate at the risk of whoever uses it: a real machine
is not supported in the beta (`INSTALL.en.md`, 2.3).  The rest in
`INSTALL.en.md` and `ETAPE_BETA_LIMITS.en.md`.

**Install**: verify the download and follow `INSTALL.en.md`.

## Espanol

Tres versiones juntas, para la beta publica de Emuframe Tape Server (ETAPE), una libreria de
cintas virtual para IBM z/OS 3.1 y 3.2: correcciones de la parte de z/OS (0.1.7); alertas,
metricas y un arranque mejor del servidor de cintas (0.1.8); y un servidor que se reinicia,
se copia y se consulta sin parar las cintas (0.1.9).  No es para produccion.

**Publicada el 1 de enero de 2027 · valida hasta el 1 de enero de 2028** (un ano desde su
publicacion; `LICENSE`, apartado 10).  Proyecto de laboratorio, de
investigacion y aprendizaje: se entrega tal cual y sin soporte.

Los ficheros de la release no cambian.  La documentacion mas reciente
esta en la rama principal de este repositorio y en
https://etape.emuframe.com.

**La razon para actualizar.**  Con la 0.1.6 y las anteriores, un abend dentro de la salida
OCE de ETAPE hace que z/OS la quite: desde ese momento las cintas de salida de todos los
trabajos acaban bien sin la confirmacion de ETAPE, y ETAPE no lo dice hasta el ACTIVATE
siguiente; solo lo dice z/OS, una vez, con un `CSV430I` que nombra `IFG019VM`.  Nunca se vio
en el trabajo normal; se provoco en pruebas.

**Lo arreglado en la parte de z/OS**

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
- **La auditoria ya no pierde registros cuando las unidades de la configuracion cambian de orden.**  Con las mismas
  unidades en otro orden en `UNITS=`, y sin IPL en medio, parte de los trabajos no dejaban registro y se avisaba de huecos
  que no eran, hasta el siguiente IPL o cambio de unidades.  Ningun dato, montaje ni unidad quedo afectado.  El
  primer ACTIVATE lo arregla.
- **Lo que la auditoria aun no habia mandado se conserva al cambiar las unidades.**  Antes, los ultimos registros antes
  del DEACTIVATE, o los de un rato sin servidor, se podian perder sin que nada lo dijera.
- **ETAPE avisa si no tiene memoria para la auditoria** (`ETAP759W`, nuevo), en vez de dejarla fuera sin decirlo.

- **Los mensajes de ETAPESRV dicen que unidad y que trabajo** (` UNIT=dddd`, ` JOB=jjjjjjjj`, al final), y
  `F ETAPESRV,HELP` da la lista de ordenes.

**Lo nuevo en el servidor de cintas y la web**

- **Reiniciar o parar el servidor sin que falle un trabajo**, desde la web o con `tools/etape_drain.py`: espera a que no
  haya ningun volumen montado y dice a que trabajos espera.  Un servicio ya instalado pide un cambio (guia, 2.4).
- **Recuperar una cinta devuelta a scratch por error**, mientras su imagen esta en la cuarentena: ensena lo que puede
  volver y los mandatos de z/OS que hay que dar, en su orden (guia, 6.3.1).
- **Copia de seguridad del servidor con las cintas en marcha**, con `tools/etape_backup.py`, y su restauracion en una
  carpeta vacia.
- **En la web:** que trabajo tiene cada unidad, la ficha de cada cinta, un buscador de cintas, el uso por trabajo y por
  usuario, mas filtros en la auditoria, y descargas en CSV y JSON.
- **Las contrasenas de la API de gestion tienen reglas**, la que pone otra persona se cambia en la primera entrada, y
  una clave de servicio se cambia con tiempo para repartir la nueva.  Las reglas son la clave `security` de la
  configuracion.
- **TLS entre z/OS y el servidor de cintas**, apagado por omision, con AT-TLS.  Su parte de z/OS aun no esta probada:
  ver los limites.
- **Alertas:** el servidor dice que necesita a alguien, en la web, la API y el log, y lo puede mandar (un webhook o un
  syslog).
- **Metricas para Prometheus**, con un ejemplo de reglas y de panel.
- **La carpeta de red de una libreria puede faltar cuando arranca el servidor:** las demas dan servicio, y esa entra
  sola (en Docker, con un `docker restart` una vez montada).  La primera libreria no: el servidor espera su carpeta.
  En Linux, cambiar las lineas que esperaban al NAS (`ETAPE_ADMIN_GUIDE.md`, 4.3.2); en Docker, quitarlas
  (`INSTALL.md`, 5.2).
- **La API tiene una descripcion para programas**, y hay un servidor MCP, opcional, para un asistente de IA.

Todos los cambios estan en `CHANGELOG.md`.

**Limites conocidos.**  TLS entre z/OS y el servidor de cintas se ha probado con programas,
no con el AT-TLS de un z/OS.  El NAS se ha probado con un servidor de ficheros de otra
maquina, por SMB y NFS 4.2; NFS 3 y los equipos de otros fabricantes, aun no.  El
nivel de nube se ha probado con un proveedor y cintas de 200 MB: con otro, empezar
por `python tools/etape_cloud.py --config FICHERO probe` y por copias.  Ampliar una
cinta de muchos GB (`DISP=MOD`) en una carpeta lenta puede tardar mas de lo que z/OS
espera (`ETAPE_ADMIN_GUIDE.md`, 4.3.2).  En Linux, una carpeta por SMB pide un nucleo
6.17 o posterior, o uno con el arreglo de septiembre de 2025: sin el se puede perder un
fichero de estado del servidor (mismo apartado).  Los demas, en `ETAPE_BETA_LIMITS.md`.

**Actualizar desde la 0.1.6** (`INSTALL.md`, 7): los dos lados a la vez, sin IPL.

- **Antes, mirar si z/OS ya habia quitado una salida:** un `CSV430I` que nombre `IFG019VM`
  en el SYSLOG, o `IFG019VM` ausente o inactivo en `D PROG,EXIT,EXITNAME=` de
  `OCE_VOLUMEMOUNT`, `OCE_FILESTART` u `OCE_FILEEND`.  La recarga lo pone otra vez y el
  ACTIVATE ya no dice nada.  Si estaba quitada, repetir los trabajos que cerraron una cinta
  de salida desde ese `CSV430I` hasta que la salida volvio a su sitio, aunque acabaran RC 0.
- **Cambia `IFG019VM`: recargar sus tres salidas** (`INSTALL.md`, 7.2).  Cambia `ETAPSCRD`,
  que va en la misma biblioteca; `ETAPUX20`, no, y `SCRDELTA` y `SCRFULL`, solo en un
  comentario.
- El primer ACTIVATE toma unos 13 KB de ECSA fija para la copia de la salida nueva, una vez, y 1 MB de ECSA para
  el anillo de la auditoria.
  Sin los 13 KB se rechaza (`ETAP104E`, y `ETAP105I` con `S=11`).  Sin el MB, ETAPE sirve las cintas sin auditoria
  hasta que lo haya, y lo dice (`ETAP759W`).
- Si la tarea iniciada anterior acabo mal (CANCEL, ABEND), primero un ciclo con su misma
  version ("Guardar la biblioteca anterior").
- **Las carpetas `-release` de la cuarentena tambien se borran pasados `quarantine_days`**, desde la primera purga de
  esta version.  Su log dice cuantas hay y desde que dia: mirarlas antes.
- No cambian la configuracion ni las cintas.  Para `security` y `disk_space.refuse_scratch_percent`, claves nuevas que no
  hacen falta, ver la guia.

**Actualizar desde la 0.1.4 o una anterior**: ademas, lo que dicen las notas de la 0.1.6,
por la ECSA del nucleo de canal, el servicio del servidor de cintas y las librerias en una
carpeta de red.

**Volver a la 0.1.6** (`INSTALL.md`, 7.3): los dos lados a la vez, tras un DEACTIVATE normal, y las tres salidas con la
biblioteca de la 0.1.6.  **Poner esa biblioteca tambien en el `STEPLIB` del ultimo paso de `SCRDELTA` y `SCRFULL`**: con
una tarea iniciada anterior, el `ETAPSCRD` de la 0.1.9 acaba RC 8 con `ETAP758W` siempre que manda algun aviso, aunque
el servidor lo haya contestado.  Quitar de la configuracion las claves nuevas, si se pusieron (`metrics`, `alerts`,
`security`, `journal_reads`, `tls` y `tls_names` de un sistema, y `refuse_scratch_percent` de `disk_space`, tambien en
una libreria), y de la orden del servidor las opciones nuevas (`--instance-name`, `--etp2-tls-cert`, `--etp2-tls-key` y
`--etp2-tls-client-ca`): el servidor de la 0.1.6 no arranca con ninguna.  Las cintas sirven a las dos.  A una version
anterior, lo mismo y lo que dicen las notas de la 0.1.6.

**Ficheros de la release**

- `etape-zos-0.1.9.xmit`: la parte de z/OS (TSO TRANSMIT de la biblioteca
  de carga): `ETAPESRV` (la tarea iniciada), `IFG019VM` (la salida OCE),
  `ETAPUX20` (la salida `EDG_EXIT200` de DFSMSrmm) y `ETAPSCRD` (el
  programa de los trabajos de scratch).
- `etape-0.1.9.zip`: el servidor de cintas, la web ya construida, las
  herramientas del operador, el Dockerfile de la imagen de contenedor (la
  imagen se construye desde el), las muestras de JCL y configuracion y
  la documentacion.
- `etape-web-0.1.9.sbom.cdx.json`: la SBOM de la web.
- `SHA256SUMS`, y una atestacion de procedencia por fichero.

**Requisitos y limites**: z/OS 3.1 o 3.2; por defecto, solo en IBM Z
Development and Test Environment o en un entorno equivalente que z/OS
identifique como tipo de maquina 1090.  `EMULATOR=NO`
en ETAPECFG quita esa puerta por cuenta y riesgo de quien lo use: una
maquina real no tiene soporte en la beta (`INSTALL.md`, 2.3).  El resto,
en `INSTALL.md` y `ETAPE_BETA_LIMITS.md`.

**Instalar**: comprobar la descarga y seguir `INSTALL.md`.
