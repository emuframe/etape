# ETAPE 0.1.6 (beta)

Espanol mas abajo.

## English

Two versions together, for the public beta of Emuframe Tape Server (ETAPE), a
virtual tape library for IBM z/OS 3.1 and 3.2: 0.1.5, which was not published,
with the tapes on a NAS and in the cloud tested on Linux and in a container; and
0.1.6, with what a review of the whole product found.  Not for production.

**Published on 30 December 2026 · valid until 30 December 2027** (one year from its
publication; `LICENSE`, section 10).  A laboratory project, for
research and learning: provided as is and without support.

The release files are fixed.  The latest documentation is in the main
branch of this repository and at https://etape.emuframe.com.

**The reason to update.**  With 0.1.4, on a system short of real storage an I/O could
end in ABEND 0C4, and a unit stopped after 16.7 million waits in one IPL.  With the
libraries on a network folder, a cut of the network can retain a good tape as
damaged, and two servers on two machines could write in the same folder.  On Windows, the
service never started with the account that its script makes.  None of the defects of the
z/OS part was seen in a job, except the one of a FORCE right after a CANCEL, in a test.

**What is mended in the z/OS part**

- **The I/O path runs in fixed storage.**  Part of the code that a STARTIO enters
  with the interrupts off was in pageable common storage: on a system short of real
  storage it could end in ABEND 0C4.  It takes about 12 KB of fixed ECSA, once for
  each different `IFG019VM`, until the IPL.
- **A unit no longer stops after 16.7 million waits** in one IPL.  Before, it then
  refused every I/O until an IPL.
- **A DEACTIVATE or a stop is refused when z/OS does not let a unit go offline**, for
  example with an `IEF238D` that nobody answered (`ETAP749W`, new).  Before, ETAPE
  went away and left the unit online with nothing behind it.
  `F ETAPESRV,RECOVER,UNIT=dddd` also brings back a unit that stayed offline
  (`ETAP752I`, new).
- **A FORCE right after a CANCEL** no longer makes the next DEACTIVATE be refused
  (`ETAP299W`).
- **An output CLOSE at the moment when the started task dies** ends with an error
  (`ETAP070E`, U0326) if its last blocks did not reach the server.  Before, it could end
  well, or wait until a CANCEL.
- **A security erase erases.**  DATA SECURITY ERASE, the order of RMM's `EDGINERS
  ERASE`, takes out of the tape's image everything after the position; the volume label
  stays.  Before, it ended well and the data stayed.  An erase that does not follow an
  ERASE GAP is rejected, as on the real units.
- **An I/O that lost its owner** is not forgotten when another address space uses the
  unit, and if the first forced end fails it is tried again each minute (`ETAP750W`, new).
- **A block written with more than 16 data-chained CCWs** is no longer rejected.
- **ETAPECFG in a data set that is not `RECFM=FB LRECL=80`** is refused with its reason
  (`ETAP751E`, new).  Before, the messages named parameters that were there.
- The unit table no longer takes 36 KB of CSA below 16 MB.
- A server port above 32767 is shown as it is.
- `ETAP633I` says "FROM THE SERVER": a tape that waits is not always one of the cloud.

**What is new and mended in the tape server**

- **After a silent cut of the network, every unit comes back at once**, also with as
  many sessions as the server admits.  Before, with all of them open, none came back
  until the TCP keepalive ended the first of the old ones.
- **A NAS that does not answer is no longer taken for an empty folder.**  The server
  writes nothing until it knows that the folder is still its own, tapes in the cloud are
  not given for lost, and a start without the NAS is tried again instead of asking for
  the folder to be created.
- **A tape that could not be read for a moment while the server started** is read again
  by itself.  Before, it stayed retained until the next start, and RMM was told of a
  write error that did not exist.
- **RMM is told of a write error only when a write was cut**, not for a tape that was
  only read.
- **A tape that has to be read whole before its mount** no longer ends in S413 with
  `SERVERIP2`: the mount waits, and the console says so (`ETAP633I`).
- **A library whose name has `@`, `#` or `$`** can be managed from the web and the tools.
- **When the folder of the first library does not answer**, `/health`, `/ready` and what
  does not need the users go on; the rest answers 503 in seconds.  Before, the whole
  API stopped for every library.
- **The administration journal** no longer repeats a number when a tool writes beside the
  running server, and the web shows every line.
- **On Windows, the data folder is no longer left open to every user of the machine**:
  the service script leaves it to the system, the administrators, who installs and the
  account of the service, or says how to do it when it holds other files.  The server
  warns when others can read its API token.
- **On Windows, not every user of the machine can change the server's programs any more.**
  Under the root of a disk the installation folder let them, and the service runs those
  programs with its account: `install-etape-service.ps1 -Install` leaves them only the
  right to read, or says how when the folder holds other files.
- **On Windows, the service starts with the account that the script makes.**  With the
  default account, `etape`, the task was registered and Windows never ran it, because the
  account had no right to log on as a batch job; the script said that it was started.  Now
  `-Install` gives it that right, and `-Install` and `-Start` say so when Windows does not
  run the task.
- **The service is installed on a Windows of any language with `LOCAL SERVICE`**, and
  when Windows refuses the task the script says so and stops.  Before, it said that the
  task was registered.
- **The tape server on Linux and in a container, with the tapes on a NAS (SMB or
  NFS 4.2) and copies in the cloud, is now tested**, and so are the copies in the
  store of a cloud provider.
- **A read that the network cuts** is made again for up to 30 seconds, and a read
  that fails is never taken as a damaged tape.  Before, on Linux with an SMB folder,
  a cut during a read could be taken as the end of the file, and a good tape could
  be retained as damaged.
- **The lock of a network folder** that is lost with the connection is noticed and
  taken again, and two servers on two machines no longer write the same tapes: the
  one that lost the folder stops.  A start that is refused says who holds it.
- **The server writes nothing late in a folder that another one took**: after a silence
  of the NAS it asks whose the folder is before it writes.  On NFS 4 the system also
  drops what was waiting to be sent; in SMB that can still arrive
  (`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2).
- **A cut of seconds on NFS 4** can take the lock of the file that is being written.
  The server writes it again, and the job goes on.
- **`"ha"` with the folder on NFS 4** is now tested; up to 0.1.3 no server started there.
- **The users database** works in an SMB folder mounted on Linux.
- **A stop with a folder that does not answer** lets go the libraries of the other
  folders, so that another server can serve them.
- **A scratch mount of a library on a local disk** no longer waits for a NAS that does
  not answer.
- **A tape that is only in the cloud** comes back to a large disk that is nearly
  full: 20 GiB free are enough.
- **A bucket copied to another store**, with other versions of its objects, can be
  used: `rebuild` takes them after comparing each image.
- **A new authority of the store (`ca_file`)** needs no restart.
- **`rebuild` and `prune` run as root** leave their files to the owner of the folder.
- **`tools/etape_cloud.py` and `tools/etape_standalone.py`** take `--cafile` and
  `--insecure-loopback`, and no longer use the proxy of the environment.
- **A start that fails by something that may pass** (the file server does not answer)
  ends with exit status 1, and the service is tried again; 2 is left for what somebody
  has to mend.
- A mount that does not let the server narrow the permissions of its secrets is a
  warning that says how to mount it.
- **A tool that root runs on a NAS where root has no rights** says that it has to be
  run as the account of the server.
- **A change noted in the administration journal after a cut** is no longer lost with
  the line that the cut left half done.
- On Linux the service starts after its disks are mounted (`RequiresMountsFor=`), and
  the guide gives the lines that make it wait for a NAS.  An installation that
  already exists does not change by itself: add those lines to its unit.
- The `docker run` commands of the guide have `--restart unless-stopped` and
  `--stop-timeout 120`.  A container made before needs to be made again with them.

Every change is in `CHANGELOG.md`.

**Known limits.**  The NAS was tested with a file server of another machine, by SMB
and NFS 4.2; NFS 3 and other makers' devices, not yet.  The cloud level was tested
with one provider and tapes of 200 MB: with another, begin with
`python tools/etape_cloud.py --config FILE probe` and with copies.  Adding to a
tape of many GB (`DISP=MOD`) in a slow folder can take longer than z/OS waits
(`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2).  On Linux, a folder by SMB needs kernel 6.17 or
later, or one with the fix of September 2025: without it a state file of the server
can be lost (same section).  The rest, in `ETAPE_BETA_LIMITS.en.md`.

**Updating from 0.1.4** (`INSTALL.en.md`, 7): both sides together, without an IPL.

- **`IFG019VM` changes: reload its three exits** (`INSTALL.en.md`, 7.2).  `ETAPUX20`,
  `ETAPSCRD`, `SCRDELTA` and `SCRFULL` do not change.
- The first ACTIVATE takes about 3.1 MB of fixed ECSA for its new channel core and
  20 KB for its other new blocks, once; the previous ones stay until the IPL.
  Without it, the ACTIVATE is refused (`ETAP333E`).
- If the previous started task ended badly (CANCEL, ABEND), first a cycle with its same
  version ("Keep the previous library").
- On Linux, add to the unit of the service the lines that make it wait for its disks,
  and make a container again with the new `docker run` (`INSTALL.en.md`, 5.1 and 5.2).
- On Windows, `-Uninstall` and then `-Install` with the same account and options, noted
  before, instead of `-Stop` and `-Start` (`INSTALL.en.md`, 7.1): `-Install` narrows the data folders that every
  user of the machine could read, if they hold only ETAPE's files, and leaves those users
  only the right to read the programs (5.3).
- The configuration and the tapes do not change.

**Going back to 0.1.4** (`INSTALL.en.md`, 7.3): both sides together, after a normal
DEACTIVATE, and the three exits with the library of 0.1.4.  The configuration and the
tapes serve both.

**Updating from 0.1.3** (`INSTALL.en.md`, 7): both sides together, without an
IPL.

- The same as from 0.1.4: the three exits of `IFG019VM`, the ECSA and the service.
- If the folder of a library is already on the network (for example, with high
  availability), try it before the update with
  `python tools/etape_storage.py FOLDER` of this version: writing is slower now, and
  on Linux the server does not start with mount options that can lose data
  (`ETAPE_ADMIN_GUIDE.en.md`, 4.3.2).

**Updating from 0.1.1 or 0.1.0**: also what the notes of 0.1.3 say: the three
exits are reloaded (once), and `SCRDELTA` and `SCRFULL` are replaced.

**Going back to 0.1.3** (`INSTALL.en.md`, 7.3): both sides together, after a
normal DEACTIVATE, and the three exits with its library.  If the cloud level is used, first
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

- `etape-zos-0.1.6.xmit`: the z/OS part (a TSO TRANSMIT of the load
  library): `ETAPESRV` (the started task), `IFG019VM` (the OCE exit),
  `ETAPUX20` (the DFSMSrmm `EDG_EXIT200` exit) and `ETAPSCRD` (the
  program of the scratch jobs).
- `etape-0.1.6.zip`: the tape server, the built web, the operator tools,
  the Dockerfile of the container image (the image is built from it),
  the sample JCL and configuration and the documentation.
- `etape-web-0.1.6.sbom.cdx.json`: the web's SBOM.
- `SHA256SUMS`, and a provenance attestation per file.

**Requirements and limits**: z/OS 3.1 or 3.2; by default, only on IBM Z
Development and Test Environment or an equivalent environment that z/OS
identifies as machine type 1090.  `EMULATOR=NO` in
ETAPECFG removes that gate at the risk of whoever uses it: a real machine
is not supported in the beta (`INSTALL.en.md`, 2.3).  The rest in
`INSTALL.en.md` and `ETAPE_BETA_LIMITS.en.md`.

**Install**: verify the download and follow `INSTALL.en.md`.

## Espanol

Dos versiones juntas, para la beta publica de Emuframe Tape Server (ETAPE), una
libreria de cintas virtual para IBM z/OS 3.1 y 3.2: la 0.1.5, que no se publico,
con las cintas en un NAS y en la nube probadas en Linux y en un contenedor; y la
0.1.6, con lo que encontro una revision de todo el producto.  No es para
produccion.

**Publicada el 30 de diciembre de 2026 · valida hasta el 30 de diciembre de 2027** (un ano desde su
publicacion; `LICENSE`, apartado 10).  Proyecto de laboratorio, de
investigacion y aprendizaje: se entrega tal cual y sin soporte.

Los ficheros de la release no cambian.  La documentacion mas reciente
esta en la rama principal de este repositorio y en
https://etape.emuframe.com.

**La razon para actualizar.**  Con la 0.1.4, en un sistema con poca memoria real una E/S
podia acabar en ABEND 0C4, y una unidad se paraba tras 16,7 millones de esperas en un
mismo IPL.  Con las librerias en una carpeta de red, un corte de la red puede retener
como danada una cinta buena, y dos servidores en dos maquinas podian escribir en la
misma carpeta.  En Windows, el servicio no arrancaba nunca con la cuenta que crea su
script.  Ninguno de los defectos de la parte de z/OS se ha visto en un trabajo, salvo el
del FORCE justo despues de un CANCEL, en una prueba.

**Lo arreglado en la parte de z/OS**

- **El camino de la E/S corre en memoria fija.**  Parte del codigo en el que entra un
  STARTIO con las interrupciones cerradas estaba en memoria comun paginable: en un
  sistema con poca memoria real podia acabar en ABEND 0C4.  Toma unos 12 KB de ECSA
  fija, una vez por cada `IFG019VM` distinto, hasta el IPL.
- **Una unidad ya no se para tras 16,7 millones de esperas** en un mismo IPL.  Antes
  rechazaba desde ahi toda E/S hasta un IPL.
- **Un DEACTIVATE o una parada se rechaza si z/OS no deja una unidad fuera de linea**,
  por ejemplo con un `IEF238D` que nadie contesto (`ETAP749W`, nuevo).  Antes ETAPE se
  iba y dejaba la unidad en linea sin nada detras.  `F ETAPESRV,RECOVER,UNIT=dddd`
  tambien devuelve una unidad que se quedo fuera de linea (`ETAP752I`, nuevo).
- **Un FORCE justo despues de un CANCEL** ya no hace que se rechace el DEACTIVATE
  siguiente (`ETAP299W`).
- **Un CLOSE de salida que coincide con la muerte de la tarea iniciada** acaba con error
  (`ETAP070E`, U0326) si sus ultimos bloques no llegaron al servidor.  Antes podia acabar
  bien, o esperar hasta un CANCEL.
- **El borrado por seguridad borra.**  DATA SECURITY ERASE, la orden de `EDGINERS ERASE`
  de RMM, quita de la imagen de la cinta todo lo que hay tras la posicion; la etiqueta
  del volumen se queda.  Antes acababa bien y los datos seguian.  Un borrado que no
  viene de un ERASE GAP se rechaza, como en las unidades reales.
- **Una E/S que perdio a su dueno** no se olvida cuando otro espacio de direcciones usa la
  unidad, y si el primer final forzado falla se intenta otra vez cada minuto (`ETAP750W`,
  nuevo).
- **Un bloque escrito con mas de 16 CCW encadenadas de datos** ya no se rechaza.
- **Una ETAPECFG en un data set que no es `RECFM=FB LRECL=80`** se rechaza con su motivo
  (`ETAP751E`, nuevo).  Antes los mensajes nombraban parametros que si estaban.
- La tabla de unidades ya no toma 36 KB de CSA por debajo de los 16 MB.
- Un puerto del servidor mayor que 32767 sale como es.
- `ETAP633I` dice "FROM THE SERVER": una cinta que espera no siempre viene de la nube.

**Lo nuevo y lo arreglado en el servidor de cintas**

- **Tras un corte de red sin aviso, todas las unidades vuelven enseguida**, tambien con
  tantas sesiones como admite el servidor.  Antes, con todas abiertas, no volvia ninguna
  hasta que el keepalive de TCP acababa con la primera de las viejas.
- **Un NAS que no contesta ya no se toma por una carpeta vacia.**  El servidor no escribe
  hasta saber que la carpeta sigue siendo suya, las cintas que estan en la nube no se dan
  por perdidas y un arranque sin el NAS se reintenta en lugar de pedir que se cree la
  carpeta.
- **Una cinta que no se pudo leer un momento mientras arrancaba el servidor** se lee otra
  vez sola.  Antes quedaba retenida hasta el arranque siguiente, y RMM recibia un error
  de escritura que no existia.
- **RMM recibe un error de escritura solo cuando se corto una escritura**, no por una
  cinta que solo se leia.
- **Una cinta que hay que leer entera antes de montarla** ya no acaba en S413 con
  `SERVERIP2`: el montaje espera y la consola lo dice (`ETAP633I`).
- **Una libreria con `@`, `#` o `$` en el nombre** se puede administrar desde la web y las
  herramientas.
- **Cuando la carpeta de la primera libreria no contesta**, `/health`, `/ready` y lo que no
  necesita a los usuarios siguen; lo demas contesta 503 en segundos.  Antes se paraba la
  API entera para todas las librerias.
- **El diario de administracion** ya no repite un numero cuando una herramienta escribe
  junto al servidor en marcha, y la web ensena todas las lineas.
- **En Windows, la carpeta de datos ya no queda abierta a todos los usuarios de la
  maquina**: el script del servicio la deja para el sistema, los administradores, quien
  instala y la cuenta del servicio, o dice como hacerlo si tiene otros ficheros.  El
  servidor avisa si otros pueden leer su token de la API.
- **En Windows, los programas del servidor ya no los puede cambiar cualquier usuario de la
  maquina.**  En la raiz de un disco la carpeta de la instalacion lo permitia, y el servicio
  los ejecuta con su cuenta: `install-etape-service.ps1 -Install` les deja solo el derecho a
  leerlos, o dice como hacerlo si la carpeta tiene otros ficheros.
- **En Windows, el servicio arranca con la cuenta que crea el script.**  Con la cuenta por
  defecto, `etape`, la tarea se registraba y Windows no la ejecutaba nunca, porque la cuenta
  no tenia el derecho de iniciar sesion como proceso por lotes; el script decia que habia
  arrancado.  Ahora `-Install` le da ese derecho, y `-Install` y `-Start` lo dicen si Windows
  no ejecuta la tarea.
- **El servicio se instala con `LOCAL SERVICE` en un Windows de cualquier idioma**, y si
  Windows rechaza la tarea el script lo dice y para.  Antes decia que estaba registrada.
- **El servidor de cintas en Linux y en un contenedor, con las cintas en un NAS (SMB o
  NFS 4.2) y copias en la nube, ya esta probado**, y tambien las copias en el almacen
  de un proveedor de nube.
- **Una lectura que corta la red** se repite hasta 30 segundos, y una que falla nunca
  se toma por una cinta danada.  Antes, en Linux con una carpeta SMB, un corte
  durante una lectura podia parecer el final del fichero, y una cinta buena podia
  quedar retenida como danada.
- **El candado de una carpeta de red** que se pierde con la conexion se nota y se toma
  otra vez, y dos servidores en dos maquinas ya no escriben las mismas cintas: el que
  perdio la carpeta para.  Un arranque rechazado dice quien la tiene.
- **El servidor no escribe nada tarde en una carpeta que ya tomo otro**: tras un silencio
  del NAS pregunta de quien es la carpeta antes de escribir.  En NFS 4 el sistema
  descarta ademas lo que esperaba a mandarse; en SMB eso puede llegar todavia
  (`ETAPE_ADMIN_GUIDE.md`, 4.3.2).
- **Un corte de segundos en NFS 4** puede quitar el candado del fichero que se esta
  escribiendo.  El servidor lo escribe otra vez y el trabajo sigue.
- **`"ha"` con la carpeta en NFS 4** ya esta probado; hasta la 0.1.3 no arrancaba ningun
  servidor.
- **La base de usuarios** funciona en una carpeta SMB montada en Linux.
- **Una parada con una carpeta que no contesta** suelta las librerias de las demas
  carpetas, para que otro servidor las pueda servir.
- **Un montaje scratch de una libreria en disco local** ya no espera a un NAS que no
  contesta.
- **Una cinta que solo esta en la nube** vuelve a un disco grande casi lleno: bastan
  20 GiB libres.
- **Un bucket copiado a otro almacen**, con otras versiones de sus objetos, se puede
  usar: `rebuild` las acepta tras comparar cada imagen.
- **Una autoridad nueva del almacen (`ca_file`)** no pide reiniciar.
- **`rebuild` y `prune` ejecutados como root** dejan sus ficheros al dueno de la
  carpeta.
- **`tools/etape_cloud.py` y `tools/etape_standalone.py`** admiten `--cafile` e
  `--insecure-loopback`, y ya no usan el proxy del entorno.
- **Un arranque que falla por algo que puede pasar solo** (el servidor de ficheros no
  contesta) acaba con codigo 1 y el servicio se reintenta; 2 queda para lo que alguien
  tiene que arreglar.
- Un montaje que no deja al servidor cerrar los permisos de sus secretos es un aviso
  que dice como montarlo.
- **Una herramienta ejecutada como root en un NAS donde root no tiene permisos** dice
  que hay que ejecutarla con la cuenta del servidor.
- **Un cambio anotado en el diario de administracion tras un corte** ya no se pierde
  con la linea que el corte dejo a medias.
- En Linux el servicio arranca despues de que se monten sus discos
  (`RequiresMountsFor=`), y la guia da las lineas para que espere a un NAS.  Una
  instalacion de antes no cambia sola: anadirlas a su unidad.
- Los `docker run` de la guia llevan `--restart unless-stopped` y `--stop-timeout
  120`.  Un contenedor de antes hay que hacerlo otra vez con ellos.

Todos los cambios estan en `CHANGELOG.md`.

**Limites conocidos.**  El NAS se ha probado con un servidor de ficheros de otra
maquina, por SMB y NFS 4.2; NFS 3 y los equipos de otros fabricantes, aun no.  El
nivel de nube se ha probado con un proveedor y cintas de 200 MB: con otro, empezar
por `python tools/etape_cloud.py --config FICHERO probe` y por copias.  Ampliar una
cinta de muchos GB (`DISP=MOD`) en una carpeta lenta puede tardar mas de lo que z/OS
espera (`ETAPE_ADMIN_GUIDE.md`, 4.3.2).  En Linux, una carpeta por SMB pide un nucleo
6.17 o posterior, o uno con el arreglo de septiembre de 2025: sin el se puede perder un
fichero de estado del servidor (mismo apartado).  Los demas, en `ETAPE_BETA_LIMITS.md`.

**Actualizar desde la 0.1.4** (`INSTALL.md`, 7): los dos lados a la vez, sin IPL.

- **Cambia `IFG019VM`: recargar sus tres salidas** (`INSTALL.md`, 7.2).  `ETAPUX20`,
  `ETAPSCRD`, `SCRDELTA` y `SCRFULL` no cambian.
- El primer ACTIVATE toma unos 3,1 MB de ECSA fija para su nucleo de canal nuevo y 20 KB
  para sus otros bloques nuevos, una vez; los anteriores quedan hasta el IPL.  Sin ella,
  el ACTIVATE se rechaza (`ETAP333E`).
- Si la tarea iniciada anterior acabo mal (CANCEL, ABEND), primero un ciclo con su misma
  version ("Guardar la biblioteca anterior").
- En Linux, anadir a la unidad del servicio las lineas que lo hacen esperar a sus discos,
  y hacer otra vez el contenedor con el `docker run` nuevo (`INSTALL.md`, 5.1 y 5.2).
- En Windows, `-Uninstall` y despues `-Install` con la misma cuenta y las mismas opciones,
  anotadas antes, en lugar de `-Stop` y `-Start` (`INSTALL.md`, 7.1): `-Install` restringe las carpetas de datos que
  podian leer todos los usuarios de la maquina, si solo tienen ficheros de ETAPE, y les
  deja solo leer los programas (5.3).
- No cambian la configuracion ni las cintas.

**Volver a la 0.1.4** (`INSTALL.md`, 7.3): los dos lados a la vez, tras un DEACTIVATE
normal, y las tres salidas con la biblioteca de la 0.1.4.  La configuracion y las cintas
sirven a las dos.

**Actualizar desde la 0.1.3** (`INSTALL.md`, 7): los dos lados a la vez, sin
IPL.

- Lo mismo que desde la 0.1.4: las tres salidas de `IFG019VM`, la ECSA y el servicio.
- Si la carpeta de una libreria ya esta en la red (por ejemplo, con alta
  disponibilidad), probarla antes de actualizar con
  `python tools/etape_storage.py CARPETA` de esta version: ahora se escribe mas
  despacio, y en Linux el servidor no arranca con opciones de montaje que
  pueden perder datos (`ETAPE_ADMIN_GUIDE.md`, 4.3.2).

**Actualizar desde la 0.1.1 o la 0.1.0**: ademas, lo que dicen las notas de la
0.1.3: se recargan las tres salidas y se cambian `SCRDELTA` y `SCRFULL`.

**Volver a la 0.1.3** (`INSTALL.md`, 7.3): los dos lados a la vez, tras un
DEACTIVATE normal, y las tres salidas con su biblioteca.  Si se usa el nivel de nube, antes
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

- `etape-zos-0.1.6.xmit`: la parte de z/OS (TSO TRANSMIT de la biblioteca
  de carga): `ETAPESRV` (la tarea iniciada), `IFG019VM` (la salida OCE),
  `ETAPUX20` (la salida `EDG_EXIT200` de DFSMSrmm) y `ETAPSCRD` (el
  programa de los trabajos de scratch).
- `etape-0.1.6.zip`: el servidor de cintas, la web ya construida, las
  herramientas del operador, el Dockerfile de la imagen de contenedor (la
  imagen se construye desde el), las muestras de JCL y configuracion y
  la documentacion.
- `etape-web-0.1.6.sbom.cdx.json`: la SBOM de la web.
- `SHA256SUMS`, y una atestacion de procedencia por fichero.

**Requisitos y limites**: z/OS 3.1 o 3.2; por defecto, solo en IBM Z
Development and Test Environment o en un entorno equivalente que z/OS
identifique como tipo de maquina 1090.  `EMULATOR=NO`
en ETAPECFG quita esa puerta por cuenta y riesgo de quien lo use: una
maquina real no tiene soporte en la beta (`INSTALL.md`, 2.3).  El resto,
en `INSTALL.md` y `ETAPE_BETA_LIMITS.md`.

**Instalar**: comprobar la descarga y seguir `INSTALL.md`.
