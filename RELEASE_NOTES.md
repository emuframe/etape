# ETAPE 0.1.3 (beta)

Espanol mas abajo.

## English

Fixes and small improvements of the public beta of Emuframe Tape Server
(ETAPE), a virtual tape library for IBM z/OS 3.1 and 3.2.  Not for
production.

**Published on 27 December 2026 · valid until 27 December 2027** (one year from its
publication; `LICENSE`, section 10).  A laboratory project, for
research and learning: provided as is and without support.

The release files are fixed.  The latest documentation is in the main
branch of this repository and at https://etape.emuframe.com.

**What is fixed in the z/OS part**, since 0.1.1.  0.1.0 and 0.1.1 have these
defects; the first two are the main reason to update:

- **A unit that lost the server is always usable again.**  Before, when the
  session with the server was lost at certain moments, the unit stayed out
  of service (`ETAP347W`), its next jobs ended with S413-08, `DEACTIVATE` was
  refused (`ETAP255W`) and only `C ETAPESRV` and a new start freed it.  Now
  it retires the lost session by itself (`ETAP339I`).  A job that was
  changing volume then ends with its I/O error; before, it could wait until a
  CANCEL.
- **ETAPE can always be activated again.**  Before, a CANCEL of the started
  task at certain moments of an ACTIVATE or a DEACTIVATE, an ACTIVATE that
  could not be undone, or the three OCE exits reloaded before the ACTIVATE
  that follows a bad end, could leave every later ACTIVATE refused
  (`ETAP428E`, `ETAP297E`, `ETAP496E`, `ETAP104E`), in the worst case until
  an IPL.  Now the next START and ACTIVATE recover it.
- **After a mount that z/OS gives up on** (`IEF696I`), the unit serves the next
  job at once (`ETAP350W`).  Before, it refused every job (S413-08) for about
  4 minutes.
- **A mount asked for while ETAPE cannot serve it** is kept and served later.
  Before, it could be dropped, and the job ended with S413-08 (`ETAP488I`).
- **DEACTIVATE is no longer refused without a reason**: neither by a tape OPEN,
  CLOSE or end of volume that passes at that moment (`ETAP299W`), nor after a
  `FAIL` with nothing running (`ETAP239W`), and after `ETAP249E` it can be
  repeated.
- **A job that still holds a unit when an ACTIVATE is refused or fails.**  Its
  I/O goes on ending with an error, as before that ACTIVATE (`ETAP622W`).
  Before, it could go to the device, and its CANCEL did not end.
- **A job waiting for the tape when the started task ends badly** always gets
  its I/O error.  In rare cases it waited until a CANCEL.
- **The error of a request that ETAPE ends** has the format of the unit's own
  type on a 3490E and a 3590.
- **Clearer answers** of `RECOVER,UNIT=` (`ETAP272E`, `ETAP447E`), `FAIL,UNIT=`
  (`ETAP320W`, `ETAP453W`) and `DEACTIVATE` (`ETAP255W`), and a started task
  leaves alone what another one has taken over meanwhile (`ETAP748W`).

**What is new in the tape server and the web**

- **Back to the last committed file.**  When a write was cut, the operator
  can take the volume back to its last committed file, from the web
  (Retained) or with `python tools/etape_standalone.py rollback`.  It first
  shows which files stay and what is lost, and asks to confirm that the job
  that was writing has ended.  If files that the job was writing over would
  come back, it names them, and brings them back only if the operator accepts
  it; so does the release.  The cut image is kept in quarantine.  It never
  happens by itself.  `ETAPE_ADMIN_GUIDE.en.md`, 6.5.
- **The replacement of a `RECOVERY` or `REJECTED` volume in an RMM library**:
  the operator orders it, from the web (**Replace with RMM**) or with the tool;
  it is done when RMM releases the volume, and can be cancelled until then.
  Retained says which step each replacement is in and which RMM commands are
  left to give.
- **A tape just written, with the disk full.**  Before, if the server could not
  record that a scratch volume was in use and was then restarted, a
  stand-alone library could give that volume, with its files, to the next job.
  Now it records it again until it can, and a stand-alone library never gives as
  scratch a volume that is not blank.
- **RMM.**  A `HOLD` of the installation's also protects a `DIRTY` volume, and
  files that come back are not left for RMM to release.
- **A volume's journal with its last line damaged.**  If that line may have
  been the record of a cut write, the operator is told before the volume is
  released.
- **Times in UTC**, ending in `Z`, in the state files, the journals and the
  names of the quarantine folders (the exceptions, in
  `ETAPE_ADMIN_GUIDE.en.md`, 4.3).  The old ones, in local time, are still
  read.
- **The web is served whole**: an update left half done is not served.  A
  refused TLS connection leaves one line in the log instead of a program trace.

**The scratch jobs send the time in UTC.**  With `SCRDELTA` and `SCRFULL` of
this version, the time zone of the server no longer matters.  With the earlier
jobs, a volume that has been written again does not go to scratch either, but
more returned volumes stay PRIVATE (`ETAPE_ADMIN_GUIDE.en.md`, 6.3).  With the
server of 0.1.0 and 0.1.1, its machine or container must have the time zone of
z/OS, daylight saving time included: if it does not, a volume that has been
written again can go to scratch.

Normal work does not change: the same units, configuration, tapes and
protocol.  Every change, with its detail, is in `CHANGELOG.md`.

**Updating from 0.1.1 or 0.1.0** (`INSTALL.en.md`, 7): both sides together,
without an IPL.

- `IFG019VM` changes: with no isolated unit (7.1, point 1) and the started
  task stopped after a normal DEACTIVATE, its three exits are reloaded
  (7.2), and again when going back.  No message says it if this is forgotten.
  `ETAPUX20` and `ETAPSCRD` do not change.
- `SCRDELTA` and `SCRFULL` change: replace both, after the server, and put the
  installation's names and condition back in them (7.2, point 5).
- The first ACTIVATE takes about 3.1 MB of fixed ECSA for its new channel
  core, once; the previous one stays until the IPL.  Without it, the ACTIVATE
  is refused (`ETAP333E`).
- The configuration, the tapes and the service do not change.  There are
  new files in `etape-state`, which 0.1.1 does not use.
- If the previous started task ended badly (CANCEL, ABEND), first a cycle
  with its same version and the exits as they are ("Keep the previous
  library").  Only if that version answers `ETAP104E` with `S=10`, end that
  started task with `C ETAPESRV` (it refuses `P`) and start 0.1.3 directly.
- If 0.1.3 answers `S=10`, a program is still inside ETAPE: repeat the ACTIVATE
  after a few seconds.

**Going back to 0.1.1 or 0.1.0** (`INSTALL.en.md`, 7.3): both sides together,
after a normal DEACTIVATE with 0.1.3.

- With RMM libraries, before stopping the server: cancel the open replacement
  orders, give the RMM commands of each answer and wait until the step of each
  volume whose order was cancelled is `hold` (`observed`, if it has a `HOLD` of
  the installation's).  Take each `DIRTY` volume with a `HOLD` of the
  installation's back to its last committed file, or turn `rmm_agent` off: the
  earlier server takes that `HOLD` off.
- The previous `SCRDELTA` and `SCRFULL`, and the server in the time zone of
  z/OS.
- The purge of 0.1.1 does not recognise the quarantine folders of 0.1.3: delete
  them by hand (`ETAPE_ADMIN_GUIDE.en.md`, 4.3).

**Release files**

- `etape-zos-0.1.3.xmit`: the z/OS part (a TSO TRANSMIT of the load
  library): `ETAPESRV` (the started task), `IFG019VM` (the OCE exit),
  `ETAPUX20` (the DFSMSrmm `EDG_EXIT200` exit) and `ETAPSCRD` (the
  program of the scratch jobs).
- `etape-0.1.3.zip`: the tape server, the built web, the operator tools,
  the Dockerfile of the container image (the image is built from it),
  the sample JCL and configuration and the documentation.
- `etape-web-0.1.3.sbom.cdx.json`: the web's SBOM.
- `SHA256SUMS`, and a provenance attestation per file.

**Requirements and limits**: z/OS 3.1 or 3.2; by default, only on IBM Z
Development and Test Environment or an equivalent environment that z/OS
identifies as machine type 1090.  `EMULATOR=NO` in
ETAPECFG removes that gate at the risk of whoever uses it: a real machine
is not supported in the beta (`INSTALL.en.md`, 2.3).  The rest in
`INSTALL.en.md` and `ETAPE_BETA_LIMITS.en.md`.

**Install**: verify the download and follow `INSTALL.en.md`.

## Espanol

Arreglos y mejoras pequenas de la beta publica de Emuframe Tape Server
(ETAPE), una libreria de cintas virtual para IBM z/OS 3.1 y 3.2.  No es
para produccion.

**Publicada el 27 de diciembre de 2026 · valida hasta el 27 de diciembre de 2027** (un ano desde su
publicacion; `LICENSE`, apartado 10).  Proyecto de laboratorio, de
investigacion y aprendizaje: se entrega tal cual y sin soporte.

Los ficheros de la release no cambian.  La documentacion mas reciente
esta en la rama principal de este repositorio y en
https://etape.emuframe.com.

**Lo que arregla en la parte de z/OS**, desde la 0.1.1.  La 0.1.0 y la 0.1.1
tienen estos defectos; los dos primeros son la razon principal para
actualizar:

- **Una unidad que pierde el servidor vuelve siempre a servir.**  Antes, si la
  sesion con el servidor se perdia en ciertos momentos, la unidad quedaba fuera
  de servicio (`ETAP347W`), sus trabajos siguientes acababan con S413-08, el
  `DEACTIVATE` se rechazaba (`ETAP255W`) y solo `C ETAPESRV` y un arranque nuevo
  la liberaban.  Ahora retira sola la sesion perdida (`ETAP339I`).  Un trabajo
  que estaba cambiando de volumen acaba entonces con su error de E/S; antes
  podia esperar hasta un CANCEL.
- **ETAPE se puede volver a activar siempre.**  Antes, un CANCEL de la tarea
  iniciada en ciertos momentos de un ACTIVATE o un DEACTIVATE, un ACTIVATE que
  no se podia deshacer, o las tres salidas OCE recargadas antes del ACTIVATE
  que sigue a un mal final, podian dejar rechazado todo ACTIVATE posterior
  (`ETAP428E`, `ETAP297E`, `ETAP496E`, `ETAP104E`), en el peor caso hasta un
  IPL.  Ahora el siguiente START y ACTIVATE lo recuperan.
- **Tras un montaje que z/OS abandona** (`IEF696I`), la unidad sirve enseguida
  al trabajo siguiente (`ETAP350W`).  Antes rechazaba todos los trabajos
  (S413-08) unos 4 minutos.
- **Un montaje pedido mientras ETAPE no lo puede servir** se guarda y se sirve
  despues.  Antes se podia perder, y el trabajo acababa con S413-08
  (`ETAP488I`).
- **El DEACTIVATE ya no se rechaza sin motivo**: ni por un OPEN, un CLOSE o un
  fin de volumen de cinta que pasa en ese momento (`ETAP299W`), ni tras un
  `FAIL` sin nada en marcha (`ETAP239W`), y tras un `ETAP249E` se puede repetir.
- **Un trabajo que aun tiene una unidad cuando un ACTIVATE se rechaza o
  falla.**  Su E/S sigue acabando con un error, como antes de ese ACTIVATE
  (`ETAP622W`).  Antes podia ir al dispositivo, y su CANCEL no acababa.
- **Un trabajo que espera a la cinta cuando la tarea iniciada acaba mal** recibe
  siempre su error de E/S.  En casos raros esperaba hasta un CANCEL.
- **El error de una peticion que acaba ETAPE** tiene el formato del tipo de la
  unidad en una 3490E y una 3590.
- **Respuestas mas claras** de `RECOVER,UNIT=` (`ETAP272E`, `ETAP447E`),
  `FAIL,UNIT=` (`ETAP320W`, `ETAP453W`) y `DEACTIVATE` (`ETAP255W`), y una tarea
  iniciada no toca lo que otra ha tomado mientras tanto (`ETAP748W`).

**Lo nuevo en el servidor de cintas y la web**

- **Volver al ultimo fichero confirmado.**  Si una escritura se corto, el
  operador puede volver el volumen a su ultimo fichero confirmado, desde la web
  (Retenidos) o con `python tools/etape_standalone.py rollback`.  Antes ensena
  que ficheros quedan y que se pierde, y pide confirmar que el trabajo que
  escribia ya acabo.  Si volverian ficheros que ese trabajo estaba pisando, los
  nombra, y solo los devuelve si el operador lo acepta; la liberacion, igual.
  La imagen cortada se guarda en cuarentena.  Nunca ocurre solo.
  `ETAPE_ADMIN_GUIDE.md`, 6.5.
- **La sustitucion de un volumen `RECOVERY` o `REJECTED` en una libreria de
  RMM**: la ordena el operador, desde la web (**Sustituir con RMM**) o con la
  herramienta; se hace cuando RMM libera el volumen, y hasta entonces se puede
  cancelar.  Retenidos dice en que paso esta cada sustitucion y que mandatos de
  RMM quedan por dar.
- **Una cinta recien escrita, con el disco lleno.**  Antes, si el servidor no
  podia anotar que un volumen scratch estaba en uso y despues se reiniciaba,
  una libreria stand-alone podia dar ese volumen, con sus ficheros, al trabajo
  siguiente.  Ahora lo vuelve a anotar hasta que puede, y una libreria
  stand-alone nunca da como scratch un volumen que no esta en blanco.
- **RMM.**  Un `HOLD` de la instalacion protege tambien un volumen `DIRTY`, y
  los ficheros que vuelven no quedan para que RMM los libere.
- **El diario de un volumen con la ultima linea danada.**  Si esa linea pudo ser
  la de una escritura cortada, se le dice al operador antes de liberar el
  volumen.
- **Horas en UTC**, acabadas en `Z`, en los ficheros de estado, los diarios y
  los nombres de las carpetas de cuarentena (las excepciones, en
  `ETAPE_ADMIN_GUIDE.md`, 4.3).  Las antiguas, en hora local, se siguen
  leyendo.
- **La web se sirve entera**: una actualizacion a medias no se sirve.  Una
  conexion TLS rechazada deja una linea en el log en vez de una traza del
  programa.

**Los trabajos de scratch mandan la hora en UTC.**  Con el `SCRDELTA` y el
`SCRFULL` de esta version, la zona horaria del servidor ya no importa.  Con los
trabajos anteriores tampoco va a scratch un volumen vuelto a escribir, pero se
quedan PRIVATE mas volumenes devueltos (`ETAPE_ADMIN_GUIDE.md`, 6.3).  Con el
servidor de la 0.1.0 y la 0.1.1, su maquina o su contenedor tiene que tener la
zona horaria de z/OS, tambien con el horario de verano: si no, un volumen vuelto
a escribir puede ir a scratch.

El trabajo normal no cambia: las mismas unidades, configuracion, cintas y
protocolo.  Todos los cambios, con su detalle, estan en `CHANGELOG.md`.

**Actualizar desde la 0.1.1 o la 0.1.0** (`INSTALL.md`, 7): los dos lados a
la vez, sin IPL.

- `IFG019VM` cambia: sin unidades aisladas (7.1, punto 1) y con la tarea
  iniciada parada tras un DEACTIVATE normal, se recargan sus tres salidas
  (7.2), y otra vez al volver atras.  Si se olvida, ningun mensaje lo dice.
  `ETAPUX20` y `ETAPSCRD` no cambian.
- `SCRDELTA` y `SCRFULL` cambian: cambiar los dos, despues del servidor, y
  volver a poner los nombres y la condicion de la instalacion (7.2, punto 5).
- El primer ACTIVATE toma unos 3,1 MB de ECSA fija para su nucleo de canal
  nuevo, una vez; el anterior queda hasta el IPL.  Sin ella, el ACTIVATE se
  rechaza (`ETAP333E`).
- No cambian la configuracion, las cintas ni el servicio.  Hay ficheros
  nuevos en `etape-state`, que la 0.1.1 no usa.
- Si la tarea iniciada anterior acabo mal (CANCEL, ABEND), primero un ciclo
  con su misma version y las salidas como estan ("Guardar la biblioteca
  anterior").  Solo si esa version responde `ETAP104E` con `S=10`, acabar
  esa tarea iniciada con `C ETAPESRV` (rechaza el `P`) y arrancar
  directamente la 0.1.3.
- Si la 0.1.3 responde `S=10`, un programa sigue dentro de ETAPE: repetir el
  ACTIVATE a los pocos segundos.

**Volver a la 0.1.1 o la 0.1.0** (`INSTALL.md`, 7.3): los dos lados a la vez,
tras un DEACTIVATE normal con la 0.1.3.

- Con librerias de RMM, antes de parar el servidor: cancelar las ordenes de
  sustitucion abiertas, dar los mandatos de RMM de cada respuesta y esperar a
  que el paso de cada volumen cuya orden se cancelo sea `hold` (`observed`, si
  tiene un `HOLD` de la instalacion).  Volver cada volumen `DIRTY` con un
  `HOLD` de la instalacion a su ultimo fichero confirmado, o apagar
  `rmm_agent`: el servidor anterior quita ese `HOLD`.
- El `SCRDELTA` y el `SCRFULL` anteriores, y el servidor en la zona horaria de
  z/OS.
- La purga de la 0.1.1 no reconoce las carpetas de cuarentena de la 0.1.3:
  borrarlas a mano (`ETAPE_ADMIN_GUIDE.md`, 4.3).

**Ficheros de la release**

- `etape-zos-0.1.3.xmit`: la parte de z/OS (TSO TRANSMIT de la biblioteca
  de carga): `ETAPESRV` (la tarea iniciada), `IFG019VM` (la salida OCE),
  `ETAPUX20` (la salida `EDG_EXIT200` de DFSMSrmm) y `ETAPSCRD` (el
  programa de los trabajos de scratch).
- `etape-0.1.3.zip`: el servidor de cintas, la web ya construida, las
  herramientas del operador, el Dockerfile de la imagen de contenedor (la
  imagen se construye desde el), las muestras de JCL y configuracion y
  la documentacion.
- `etape-web-0.1.3.sbom.cdx.json`: la SBOM de la web.
- `SHA256SUMS`, y una atestacion de procedencia por fichero.

**Requisitos y limites**: z/OS 3.1 o 3.2; por defecto, solo en IBM Z
Development and Test Environment o en un entorno equivalente que z/OS
identifique como tipo de maquina 1090.  `EMULATOR=NO`
en ETAPECFG quita esa puerta por cuenta y riesgo de quien lo use: una
maquina real no tiene soporte en la beta (`INSTALL.md`, 2.3).  El resto,
en `INSTALL.md` y `ETAPE_BETA_LIMITS.md`.

**Instalar**: comprobar la descarga y seguir `INSTALL.md`.
