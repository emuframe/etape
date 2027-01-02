# Emuframe Tape Server (ETAPE): guia de administracion

Para quien instala, configura y opera ETAPE en z/OS.  La instalacion (requisitos de z/OS y del servidor)
esta en `INSTALL.md`; los mensajes uno a uno, en `ETAPE_MESSAGES.md`.  Esta guia es la de
ETAPE 0.1.10.

English: `ETAPE_ADMIN_GUIDE.en.md`.

## 1. Que es ETAPE

ETAPE es una libreria de cintas virtual para z/OS 3.1 y 3.2.  Ante z/OS se
comporta como una libreria con sus unidades de cinta IBM y su operador o
robot: z/OS pide un montaje, la libreria pone el cartucho en la unidad, el
trabajo lee y escribe con los mismos programas de siempre (BSAM, QSAM,
EXCP, DFSMSdss, DFSMShsm, IEBCOMPR...) y, al acabar, la unidad descarga.
Los cartuchos son ficheros en un servidor fuera del mainframe, al que ETAPE
habla por TCP/IP.  No hace falta hardware de cinta ni cambiar los trabajos.

Principio de diseno: ETAPE hace lo que haria una libreria real con cada
orden de z/OS.  Un REWIND UNLOAD siempre descarga, una peticion de montaje
nunca se pierde (espera a que la unidad quede libre), una unidad nunca
queda inservible por un volumen malo, y un trabajo pillado en una unidad se
recupera **sin IPL** (seccion 9).

### 1.1 Piezas

| Pieza | Donde | Que hace |
|---|---|---|
| `ETAPESRV` | tarea iniciada (STC) en z/OS | Virtualiza las unidades: recibe las E/S de cinta de IOS, ejecuta los programas de canal, atiende los montajes y habla con el servidor.  Se configura con ETAPECFG (seccion 3) y se maneja con ordenes de consola (seccion 5). |
| `IFG019VM` | salida OCE de z/OS (OPEN/EOV/CLOSE de cinta) | Verifica el montaje y recoge para la auditoria el trabajo, el paso, el DSN y el fichero de cada OPEN y CLOSE.  Es ademas la entrada de las E/S de las unidades de ETAPE (STARTIO y Post Status) por el bloque de paso: debe ser la del mismo build (`ETAP571E`, `ETAP507E`). |
| `ETAPUX20` | salida de DFSMSrmm `EDG_EXIT200` | Avisa a ETAPESRV de cada volumen que RMM devuelve a scratch, para que el servidor lo sepa. |
| Servidor de cintas | `python_server/per_drive_server.py`, fuera de z/OS | Guarda cada cartucho como un fichero `VOLSER.aws`, con su diario (ledger) y su estado; sirve una sesion TCP por unidad (protocolo ETP2). |
| API y web de administracion | el propio servidor, puerto aparte | Estado, librerias, volumenes, auditoria y acciones, con usuarios y roles (seccion 7). |
| Servidor MCP | `tools/etape_mcp.py`, en el PC de quien usa un asistente de IA | Opcional.  Deja que el asistente mire el servidor por la API y, si se permite y una persona lo confirma, pida cambios (7.8). |

### 1.2 Unidades y medios

| Unidad z/OS | Medios (IEC705I) | En libreria | Stand-alone |
|---|---|---|---|
| 3480 | MEDIA1 (CST) | si | si |
| 3490E | MEDIA1 (CST), MEDIA2 (ECCST) | si | si |
| 3590 | MEDIA3 (HPCT), MEDIA4 (EHPCT) | si | si |

- **En libreria**: la unidad pertenece a una libreria de cintas manual (MTL)
  de SMS; los volumenes son de DFSMSrmm y OAM, y los montajes scratch los
  elige RMM de los pools de ETAPE.
- **Stand-alone**: unidades sin libreria, ni RMM ni OAM; el servidor guarda
  el catalogo de volumenes y elige el scratch (seccion 6.4).
- Hasta **256 unidades** a la vez, en hasta **8 rangos** (cada rango, una
  libreria o un grupo stand-alone, de un tipo de unidad).  Probado en el
  laboratorio con 256 unidades de cada tipo y mezcladas.
- Varios z/OS (LPAR) contra un mismo servidor: si, con `systems` en la
  configuracion del servidor (4.2.1); cada sistema con sus unidades y sus
  librerias.  Probado con dos LPAR de 192 unidades cada una a la vez.
- No soportado hoy: 3592 (estudio aparcado).

### 1.3 Un montaje, paso a paso

1. Un trabajo abre una cinta; z/OS asigna una unidad de ETAPE y pide el
   montaje (mensaje de montaje y LOAD DISPLAY a la unidad).
2. ETAPESRV toma la peticion como lo haria el operador: el volumen pedido
   o, si es scratch, uno de RMM (libreria) o del servidor (stand-alone).
3. El servidor monta la imagen del volumen en la sesion de esa unidad
   (`ETP2 MNTS` en su log) y la unidad pasa a preparada.
4. z/OS lee las etiquetas; la salida OCE verifica el volumen y apunta el
   trabajo y el fichero (`ETP2 MOUNT` y `ETP2 AUDT` en el log del servidor).
5. El trabajo lee o escribe; cada sincronizacion de z/OS (marca de cinta,
   CLOSE) es un compromiso duradero en el servidor (`FSYN`).
6. Al acabar, REWIND UNLOAD: el servidor desmonta (`UMNT`) y la unidad
   queda libre.

## 2. Arranque y parada

### 2.1 Orden de arranque

1. **Servidor de cintas** escuchando (y el rele, si se usa).  Esta listo
   cuando su salida dice `"listening"`; si falta alguna libreria, la nombra en
   `"libraries_missing"` (4.3.2).
2. **OAM y DFSMSrmm** activos (si hay librerias).
3. Ninguna unidad de ETAPE asignada a un trabajo.
4. `S ETAPESRV` y `F ETAPESRV,ACTIVATE` (otra vez solo tras `ETAP013E` o
   tras un DEACTIVATE; si no, `ETAP081W`).  Con `AUTOACT=YES` basta el `S`
   (abajo).

Mensajes esperados del ACTIVATE: un `ETAP505I` por rango de libreria (o
`ETAP525I` si es stand-alone; con `DEVICES=`, `ETAP490I` con los pools),
`ETAP510I nnn UNIT(S) VARIED ONLINE BY ETAPE`, `ETAP440I` (la direccion del
servidor, en cada ACTIVATE que intenta conectar), `ETAP014I TCP CONNECTED
OK` y, el ultimo, `ETAP010I ETAPE 0.1.10 ACTIVATED` (con la version del
producto): solo sale cuando ETAPE sirve sus unidades (nucleo, unidades y
servidor).  Tras un IPL, el primer ACTIVATE dice ademas una vez `ETAP567I` y
`ETAP574I` (los pares name/token) y, con un bloque de paso nuevo, `ETAP569I`.
En un sistema que arranco con un build anterior a los pares `ZETECT`, `ZETCHN`
y `ZETLDGR1` y se actualizo sin IPL, el primer ACTIVATE dice `ETAP567I` y
`ETAP743I` (toma la ECT y el registro de areas con los nombres nuevos; los
anteriores quedan hasta el IPL) y crea un nucleo de canal nuevo, unos 3,1 MB
de ECSA fija, una vez.  `ETAP744W` (el registro de areas con dos nombres: una
vuelta a un build anterior despues de un IPL con este; ETAPE usa el del nombre
anterior, el mismo que ese build) y `ETAP745W` (la consulta del nombre fallo
dos veces: ese arranque usa un registro solo suyo y no libera nada de una
instancia anterior) no piden ninguna accion, salvo que a `ETAP745W` le sigan
`ETAP297E` y `ETAP082E`: ese ACTIVATE se rechazo antes de cambiar nada;
repetir `F ETAPESRV,ACTIVATE` y, si se rechaza otra vez, `C ETAPESRV`,
`S ETAPESRV` y `F ETAPESRV,ACTIVATE` (9.7, punto 4).  Si `ETAP745W` sale en
cada arranque, guardar el SYSLOG y abrir un incidente.  Sin conexion con el
servidor sale `ETAP013E SERVER NOT CONNECTED - ACTIVATE TO RETRY` y ningun
`ETAP010I`: ETAPE queda activo sin servidor (sus unidades ONLINE, los
montajes esperando) y, con el servidor otra vez arriba, otro
`F ETAPESRV,ACTIVATE` conecta (`ETAP575I`, `ETAP014I`, `ETAP010I`) y sirve
lo que espera, tambien con trabajos en las unidades.  Los montajes esperan
asi, sin plazo, mientras ETAPE no haya conectado desde su ACTIVATE.  Si habia
conectado y el servidor se fue, un montaje espera unos 30 segundos y su
trabajo falla (2.4).  Solo si un cierre de
la conexion quedo dudoso sale
`ETAP576E TCP TASK NOT RESTARTABLE - P AND S ETAPESRV`: ahi hacen falta `P`
y `S`.  Un ACTIVATE rechazado acaba siempre en `ETAP082E` (o `ETAP083E`).
En una version de z/OS que ETAPE no tiene validada (hoy valen 3.1 y 3.2) el
ACTIVATE se niega antes de tocar nada de IOS:
`ETAP565E Z/OS vv.rr.mm NOT VALIDATED FOR ETAPE - ACTIVATE REJECTED` y
`ETAP082E`; no hay override.  Con `DEBUG=YES` la version aceptada sale en
`ETAP566I`.

**La puerta de maquina.**  Por defecto la beta solo se activa en IBM Z
Development and Test Environment o en un entorno equivalente que z/OS
identifique como tipo de maquina 1090: el ACTIVATE
pregunta el tipo al servicio `CSRSI` de z/OS y en otra maquina dice
`ETAP716E MACHINE TYPE tttt NOT ALLOWED FOR THIS BUILD - ACTIVATE
REJECTED` (`????` si z/OS no lo da) y `ETAP082E`, antes de tocar nada de
IOS; con `DEBUG=YES`, en un 1090, `ETAP717I MACHINE TYPE 1090 ALLOWED`.
`EMULATOR=NO` en ETAPECFG (3.2) abre la puerta, **sin soporte en la beta
y por cuenta y riesgo de la instalacion**: en una maquina que no es un
1090 el ACTIVATE sigue y dice en cada ACTIVATE `ETAP742W MACHINE TYPE
tttt - EMULATOR=NO: NOT SUPPORTED IN THE BETA, AT YOUR OWN RISK`, y
`STATUS` (el resumen y `DETAIL`) lo repite despues de `ETAP021I`
mientras ETAPE este activo; en un 1090 no cambia nada (ni aviso).  Si
z/OS no da el tipo de maquina, con `EMULATOR=NO` el ACTIVATE tambien
sigue, con `ETAP742W MACHINE TYPE ????`, sea cual sea la maquina
(tambien un 1090).  Lo que se sabe y lo que no de una maquina real:
`INSTALL.md`, 2.3.

ETAPE pone ONLINE sus unidades en el ACTIVATE y las deja no preparadas
(`O-NRD`) hasta el primer montaje: el operador **no** hace VARY ONLINE de
ellas.

**Que ETAPE se active solo al arrancar: `AUTOACT=YES`.**  Con ella nadie
tiene que escribir `F ETAPESRV,ACTIVATE` tras un IPL.  Por defecto es `NO`, y
entonces todo es como arriba.

- **Como se pone.**  Para siempre, en el procedimiento: `//ETAPESRV PROC
  DEBUG=NO,AUTOACT=YES`.  Para un solo arranque, `S ETAPESRV,AUTOACT=YES`.
  Con `YES` en el procedimiento, `S ETAPESRV,AUTOACT=NO` arranca una vez sin
  activarse.  El `S` lo sigue dando la instalacion: el operador, su
  automatizacion o COMMNDxx.
- **Que hace.**  Tras `ETAP005I` dice `ETAP764I AUTOACT=YES - ACTIVATING` y
  ETAPESRV da su propio ACTIVATE.  Es el mismo de siempre, con las mismas
  comprobaciones y los mismos mensajes, hasta `ETAP010I`.  Las ordenes que
  lleguen mientras tanto se hacen al acabar, en su orden.
- **Si el servidor no contesta.**  En lugar de `ETAP013E` sale, una vez,
  `ETAP765W SERVER NOT CONNECTED - RETRIED EVERY 30 SECONDS`, y detras, como
  en toda espera sin conexion, `ETAP262W`.  `STATUS` lo dice en `ETAP057I`:
  `NOT CONNECTED`.  Las unidades
  quedan ONLINE y los trabajos esperan su montaje.  ETAPE intenta conectar
  cada 30 segundos, sin decirlo, y conecta solo cuando vuelve el servidor:
  `ETAP014I` y `ETAP010I`.  Si el servidor contesta y rechaza la sesion,
  `ETAP592E` lo dice como mucho una vez por minuto.  Un intento dura 10
  segundos como mucho (el del ACTIVATE, hasta 60, como siempre), y una orden
  dada entonces puede esperar ese tiempo.
  `F ETAPESRV,ACTIVATE` conecta sin esperar al intento siguiente
  (`ETAP575I`).  Los intentos acaban al conectar, con un DEACTIVATE o un `P`
  que no se rechacen, o con `ETAP576E`.  Con `AUTOACT=YES`, lo mismo vale para
  un ACTIVATE del operador.
- **Que no hace.**  Da un solo ACTIVATE por cada `S`.  Si se rechaza
  (`ETAP082E` o `ETAP083E`) no lo repite: corregir la causa y dar
  `F ETAPESRV,ACTIVATE`.  Un DEACTIVATE vale hasta el `S` siguiente: el
  reinicio planificado del servidor (2.3) sigue pidiendo su ACTIVATE.  Y no
  espera a OAM, a DFSMSrmm ni a las salidas.  Con librerias, arrancar
  ETAPESRV despues de OAM y DFSMSrmm.  Y siempre, despues de cargar las
  salidas OCE: sin ellas el ACTIVATE se rechaza (`ETAP104E`).  A TCP/IP no
  hace falta esperarlo: si aun no esta arriba, es como si el servidor no
  contestara (`ETAP765W`), y ETAPE conecta solo (visto en un IPL de z/OS
  3.1 y en uno de 3.2).
- **Cuando poner `AUTOACT=NO`.**  En el primer arranque con un mantenimiento
  o un nivel nuevo de z/OS: la comprobacion de 2.3 se hace a mano.  Y en una
  copia (clon) de un sistema que pueda llegar al mismo servidor con el mismo
  nombre (su `SYSNAME` o `SYSTEM=`, 3.2), o a un servidor sin `systems`, que
  no mira el nombre (4.2.1): le quitaria las unidades al original, igual que
  un ACTIVATE a mano en esa copia.  Si la copia tiene otra direccion,
  `addresses` en el servidor lo impide (4.2.1).

Con `AUTOACT=YES`, donde esta guia dice `S ETAPESRV` y
`F ETAPESRV,ACTIVATE` basta el `S` (un ACTIVATE de mas responde `ETAP081W`,
o `ETAP575I` sin servidor), y donde dice `ETAP013E` sale `ETAP765W`.

Quien prefiera `AUTOACT=NO` lo consigue con dos reglas en su automatizacion
de consola: con `ETAP005I`, dar `F ETAPESRV,ACTIVATE`; con `ETAP013E`,
esperar un minuto y darlo otra vez.  Con `AUTOACT=YES`, quitar las dos.  De
las dos maneras, `ETAP010I` es el mensaje que dice que ETAPE da servicio.

### 2.2 Parada

1. `F ETAPESRV,DEACTIVATE`: espera `ETAP011I`.  Pone OFFLINE sus unidades
   libres (`ETAP512I`).
2. `P ETAPESRV`: `ETAP099I ETAPE 0.1.10 ENDED`.

Al arrancar la STC dice el nombre del producto y su version:
`ETAP000I EMUFRAME TAPE SERVER` y `ETAP001I ETAPE 0.1.10 STARTED` (seccion
11), y `ETAP005I READY FOR COMMANDS` cuando ya acepta ordenes: desde ahi,
`F ETAPESRV,ACTIVATE` (con `AUTOACT=YES` lo da ETAPESRV, 2.1).  Sus ordenes
VARY las da con IEEVARYD, sin consola propia.

`S ETAPESRV,DEBUG=YES` arranca igual pero con los mensajes de detalle
(`ETAP009I DEBUG=YES: DETAIL MESSAGES ON`): los pasos internos del
arranque y del ACTIVATE (ETAP003I, 004I, 006I, 245I, 330I, 348I, 352I,
422I, 437I, 438I, 527I y el CORE,DISPLAY del final) y, en los trabajos,
ETAP071I, 094I, 097I, 144I y 158I.  Sin ella, START y ACTIVATE dicen la
configuracion de cada rango, las unidades por tipo, la compresion y el
resultado, y un trabajo solo ve los avisos y errores de ETAPE.  Vale para
esa ejecucion de la STC (el siguiente ACTIVATE sin ella la apaga).

Las opciones del `S` son dos, `DEBUG=YES|NO` y `AUTOACT=YES|NO` (2.1).  Las
dos son `NO` por defecto y se pueden dar juntas, en cualquier orden:
`S ETAPESRV,DEBUG=YES,AUTOACT=YES`.  El procedimiento las pasa en su PARM.
Si el PARM lleva cualquier otra cosa, se ignora entero: `ETAP007W START PARM
IGNORED: NOT DEBUG=YES|NO,AUTOACT=YES|NO`, y ETAPESRV arranca sin detalle y
sin activarse.  El procedimiento de una version anterior, que solo pasa
`DEBUG`, sigue valiendo, sin `AUTOACT`: un `S` que lleva `AUTOACT` con ese
procedimiento acaba en un error de JCL (`IEFC657I`), y no arranca nada.

Un `P ETAPESRV` con ETAPE activo hace antes el DEACTIVATE (`ETAP008I`).

**DEACTIVATE se rechaza si una unidad esta asignada a un trabajo**
(`ETAP515W UNIT dddd ALLOCATED - DEACTIVATE REJECTED JOB=jjjjjjjj` por
unidad, con el trabajo que la tiene, y `ETAP516W`; con `P`, ademas
`ETAP240W`); no cambia nada.  Esperar a que acaben esos trabajos o
recuperarlos (seccion 9).

**Y si z/OS no deja fuera de linea una unidad libre**: `ETAP513W UNIT dddd
NOT OFFLINE RC=... RS=...` y `ETAP749W DEACTIVATE REJECTED - UNIT NOT
OFFLINE - SEE ETAP513W` (con `P`, ademas `ETAP240W`).  Sin ETAPE, la E/S de
una unidad en linea iria a un dispositivo que no existe.  ETAPE sigue
activo y vuelve a poner en linea las que ya habian salido.  Lo normal es un
`IEF238D` sin contestar (con `RC=0000000C`): hasta la respuesta, la
asignacion de ese trabajo detiene todo VARY del sistema.  Contestarlo
(`D R,L` lo ensena) y repetir la orden.  Mientras no se conteste, las
unidades que ya habian salido pueden quedarse fuera de linea (`ETAP511W`
dice la primera; `D U,,,dddd,n`, todas).  Contestado, cada una vuelve con
`F ETAPESRV,RECOVER,UNIT=dddd` (`ETAP752I UNIT dddd BACK ON LINE`), aunque
las demas tengan trabajos; o todas, con el DEACTIVATE y el ACTIVATE
siguientes.

Si la parada se rechaza por otra razon (`ETAP240W STOP REJECTED - OWNER
RETAINED`), la STC sigue: ver 9.4.

**El gancho de STARTIO que se queda.**  Tras la muerte
de una STC (CANCEL, ABEND) el gancho de ETAPE sigue en el camino de la E/S
del sistema: acaba con error la E/S de una unidad que un trabajo tiene
(nunca la da al dispositivo) y pasa a IBM la de las demas.  La STC
siguiente lo reclama en su ACTIVATE y lo deja puesto hasta instalar el
suyo.  Si ese ACTIVATE se rechaza antes de la reclamacion (un error en
ETAPECFG, por ejemplo), nada cambia y lo dice con `ETAP082E` y `ETAP622W`
(9.4).  Si falla despues, ETAPE queda inactivo con ese gancho puesto, y lo
dice tambien (R=1).  `P ETAPESRV` lo repite al parar:
`ETAP622W ETAPE INACTIVE, ITS STARTIO HOOK STAYS R=n` (R=1: ninguna
instancia, `F ETAPESRV,DEACTIVATE` lo quita; R=2: el de una instancia
muerta, el siguiente ACTIVATE lo reclama).  Un `F ETAPESRV,DEACTIVATE` sin
ACTIVATE en esa STC lo quita cuando ninguna de sus unidades esta asignada
(`ETAP096I STARTIO HOOK REMOVED`); con una asignada lo rechaza como un
DEACTIVATE activo (`ETAP515W`, `ETAP516W`); si no lo puede probar dice
`ETAP622W` con R=2 o R=3 y no toca nada.  Tras un `ETAP622W` con R=1, no
cambiar `UNITS=` hasta que ese DEACTIVATE responda `ETAP096I`: una unidad que
un trabajo aun tiene, fuera del `UNITS=` nuevo, perderia la proteccion de
ETAPE.  Las unidades quedan como
estaban (en linea tras una muerte).  Un ACTIVATE de la misma version
tambien lo sustituye, sin pasar por el vector de IBM.

### 2.3 Reglas

- **Nunca** `VARY dddd,ONLINE` a mano de una unidad de ETAPE con la STC
  activa: la deja preparada sin cartucho y su montaje falla.  Si hace
  falta, ponerla OFFLINE y que la ponga ONLINE el siguiente ACTIVATE.
- **Nunca** `FORCE ETAPESRV` ni `C ETAPESRV` como forma de parar.  Si la
  STC muere de todos modos, ver 9.4.
- Cambiar ETAPECFG solo con la STC parada (la tiene asignada con
  `DISP=OLD`).
- **Un solo ETAPESRV en cada z/OS.**  Lo asegura la DD `ETAPECFG` con
  `DISP=OLD`: un segundo ETAPESRV espera (`IEF099I`) hasta que acaba el
  primero, y se puede cancelar mientras espera (`$C Snnnn`, con el numero de
  su STC) sin tocar el activo.  No cambiarla a `SHR`, ni anadirle
  `FREE=CLOSE`, ni tener dos procedimientos con distinto data set de
  ETAPECFG: dos ETAPESRV activos a la vez no estan soportados.
- Tras un DEACTIVATE, un ACTIVATE en la misma STC reconecta y vuelve a
  servir las unidades, cuantas veces haga falta.  Si el
  servidor no contesta sale `ETAP013E`: con el servidor arriba, otro
  `ACTIVATE` (sin DEACTIVATE) conecta y sirve los montajes que esperan (con
  `AUTOACT=YES` conecta solo, 2.1); `P` y `S` solo con `ETAP576E` (un cierre
  de la conexion quedo dudoso).  Mientras tanto un trabajo que espera su
  montaje se puede cancelar (acaba en el acto y su unidad queda libre, sin
  IEF696I) o terminar con `FAIL,UNIT=` (error de E/S en el acto); el montaje
  de un trabajo que se fue no se hace al volver el servidor.
- Tras aplicar mantenimiento de z/OS (PTF de IOS, del nucleo o de
  DFSMSdfp) o subir de nivel: ETAPE entra en la E/S por una rutina de IOS
  que no es interfaz de programacion y recibe PTF.  En cada nivel de z/OS
  que ETAPE admite, el proyecto ha comprobado los campos de IBM que usa y
  ha pasado su regresion; lo que el mantenimiento de la instalacion cambia
  dentro de un nivel, no lo ha visto.  Con `AUTOACT=YES`, en el
  procedimiento o en el `S` que da el sistema en el IPL, ese primer arranque
  es `S ETAPESRV,AUTOACT=NO`: cambiar esa orden antes del IPL que trae el
  mantenimiento.  Antes de volver a trabajos de verdad: un ACTIVATE sin
  `ETAP565E`, `ETAP713E`, `ETAP714E` ni `ETAP444E`; el trabajo de prueba `ETAPTEST.jcl` (`INSTALL.md`,
  6), RC 0; y CANCEL, `FAIL,UNIT=` y DEACTIVATE con un trabajo normal
  (`ETAPE_ZOS_INTERFACES.md`, 3.8, dice como).
- Reinicio planificado del servidor de cintas: sin trabajos de cinta,
  `DEACTIVATE`, reiniciar el servidor y `ACTIVATE` en la misma STC (sin `P`
  ni `S`), tambien con `AUTOACT=YES`.
  Si cambian las unidades o las librerias, ademas `P`, ETAPECFG y `S`
  (4.2.1, al final).  La web lo explica en "Como aplicar", con la orden de
  reinicio de esta instalacion (`service`, 4.2).
  Un reinicio no planificado se trata en 9.3.
- Con trabajos de cinta, si las unidades y las librerias no cambian: el servidor
  busca el mismo el momento y ningun trabajo falla (2.4).

### 2.4 Reiniciar o parar el servidor sin hacer fallar un trabajo

En la maquina del servidor, como root o administrador:

```
python tools/etape_drain.py --config CONFIGURACION.json status
python tools/etape_drain.py --config CONFIGURACION.json restart
```

`--config` sobra si la variable `ETAPE_CONFIG` ya la dice.  La clave de la API sale del
mismo sitio que en 6.4, o de `--token-file`.  Con usuarios tiene que ser la de uno con el
rol `admin-seguridad` (7.3): la que deja el instalador, de `etape-tools`, solo vale para
`status`.  Ese usuario la hace en la web, **Mis claves de API** (7.4.1), y se da su
fichero con `--token-file`.

El servidor espera a que ninguna libreria tenga un volumen montado.  En ese momento
acaba en orden y quien lo supervisa lo arranca otra vez.  Ningun trabajo lo nota, sin
DEACTIVATE: el montaje que pide mientras tanto espera, y lo sirve el servidor que
vuelve.  La orden dice que volumenes, unidades y trabajos espera, y cuanto falto el
servidor.  Los trabajos y sus usuarios, solo si quien la da tiene ademas `audit.read`
(`operador`, `admin-librerias` o `auditor`).  `stop` hace lo mismo y lo deja parado: los
montajes que z/OS pida mientras esta parado fallan a los 30 segundos.

La web tambien lo hace: **Servidores**, "Reiniciar o parar", con el mismo rol.

**No durante la expiracion de RMM** (EXPROC de `EDGHSKP`, 6.2).  Lo que RMM devuelve a
scratch mientras falta el servidor, y hasta un minuto despues, no le llega (`ETAP462W`):
esos volumenes se quedan privados, y no se pierde nada, hasta que se lanza `SCRDELTA`.
Si coincidieron, lanzarlo pasado un minuto desde que el servidor da servicio: antes puede
acabar con `ETAP758W` y RC 8, y entonces se lanza otra vez.

- **El plazo** (`--deadline`, 600 segundos si no se dice; un dia como mucho).  Al
  acabar **no se fuerza nada**: el servidor sigue como estaba y la orden ensena que
  volumenes siguen montados y de que trabajo son.  Un trabajo que retiene su cinta
  entre pasos (`DISP=(,PASS)`, `RETAIN`) la tiene montada hasta que acaba.  Se repite
  la orden cuando acabe, o con mas plazo.
- **Una instalacion que siempre tiene alguna cinta montada**: con `--hold 5` (10 como
  mucho), en cada intento los montajes nuevos esperan hasta esos segundos a que se
  descarguen las ultimas cintas.  Se nota en los montajes mientras dura.  Una cinta que
  se escribe durante horas no deja ese momento: hay que esperar a que acabe.
- **Lo que esta haciendo la API** se espera como una cinta montada: comprobar una
  imagen, anadir volumenes, volver atras.  La orden lo ensena.
- **Lo que se trae de la nube** (4.3.3) no se espera: se corta y el servidor que vuelve
  lo empieza otra vez desde el principio.  Su trabajo no falla: sigue esperando, mas
  tiempo.  La orden dice cuanto llevaba.
- **Cancelar**: `python tools/etape_drain.py cancel`, mientras espera.  Acabar la orden
  con Ctrl+C no lo cancela.
- **Cuanto puede tardar**.  Un montaje espera unos 30 segundos desde que pierde el
  servidor, y despues su trabajo acaba (S413).  El servidor calcula lo que tardaria por
  lo que tardo su ultimo arranque y por los volumenes que se han anadido desde entonces,
  y rechaza el reinicio si pasa de 24: `A RESTART TAKES SOME n S`.  Cuenta sobre todo el
  numero de volumenes: con un disco local caben unos 5.000, y 10.000 no.  El primer
  arranque con volumenes nuevos, o con la maquina recien encendida, tarda bastante mas
  que los siguientes.  `status` lo dice antes.  Con `--anyway` se acepta: solo si nadie
  va a pedir cintas en ese medio minuto.
- **Quien lo arranca otra vez**.  Lo dice la variable de entorno `ETAPE_SUPERVISOR`
  (`NOMBRE:SEGUNDOS`, lo que tarda en hacerlo), que ponen la unidad de systemd y la tarea
  de Windows de esta version y la orden `docker run` de `INSTALL.md`, 5.2.  Sin ella se
  rechaza (`NOBODY IS KNOWN TO START THIS SERVER AGAIN`).  Una unidad de systemd
  anterior: copiar de `deploy/systemd/etape-server.service` las lineas
  `StartLimitIntervalSec`, `StartLimitBurst`, `ETAPE_SUPERVISOR`, `RestartSec`,
  `RestartForceExitStatus` y `SuccessExitStatus`.
- **La configuracion** guardada tiene que valer: si no, el servidor no arrancaria, y el
  reinicio se rechaza con el motivo (`IT WOULD NOT START AGAIN`).  Cuenta todo lo que
  mira un arranque: tambien el fichero del log, las sesiones que caben y que la carpeta
  nueva de una libreria no la tenga otro servidor.
- **Los cambios que piden parar ETAPESRV** (unidades, tipo, modo, sistemas o librerias)
  van por el camino de 2.3.  Si la configuracion guardada tiene alguno, el reinicio se
  rechaza (`IT WOULD TAKE IN CHANGES THAT ETAPESRV HAS TO BE STOPPED FOR`): una unidad
  que se ha quitado haria fallar el siguiente trabajo que la use.  `--anyway` lo acepta:
  solo si el cambio anade unidades o librerias y no toca las que z/OS usa.
- Por debajo es la API (`/api/v1/server/drain`, 7.7), con el permiso `server.manage`.  El
  diario de administracion (7.6) guarda quien lo pidio y como acabo.  Mientras espera lo
  dicen `GET /api/v1/status` (`drain`), la metrica `etape_server_draining` (8.2) y la
  alerta `server.draining` (8.3).

El codigo con que acaba el servidor lo dice a quien lo supervisa: 80, arrancarlo otra vez
ya; 0, dejarlo parado.  Docker es la excepcion: con `--restart unless-stopped` arranca
tambien el que acabo con 0.  Para dejarlo parado, antes `docker update --restart=no
etape-server`.  Dentro del contenedor la orden es `docker exec etape-server python
/app/tools/etape_drain.py restart`: se corta cuando el servidor acaba, y `status`,
despues, dice desde cuando esta el nuevo.

`stop` no acaba hasta que ha terminado el proceso del servidor, si es de esa maquina.  Si es
de otra o de un contenedor, dice que ya no contesta: se mira alli.

En un par de nodos (`ha`, 4.4) no hace falta: su drenaje pasa el servicio al otro.

## 3. Configuracion de z/OS: ETAPECFG

El miembro que ACTIVATE lee por la DD `ETAPECFG` del procedimiento
(`HLQ.ETAPE.CONFIG(ETAPECFG)` en el ejemplo; `ETAPECFG.cfg` en el
repositorio es una muestra comentada).  Registros de 80 bytes:
`RECFM=FB` (o `F`) y `LRECL=80`.  Con otro formato el ACTIVATE se rechaza
sin leer el miembro ni cambiar nada: `ETAP751E ETAPECFG IS RECFM=x
LRECL=nnnnn, NOT RECFM=FB LRECL=80`.

### 3.1 Formato

- `CLAVE=VALOR` desde la **columna 1**, sin blancos antes del `=`.
  Despues del `=` puede haber blancos (el valor empieza en el primer
  caracter que no es un blanco), salvo en `UNITS=` y `DEVICES=`: su
  rango va pegado al `=`.
- `*` en la columna 1: comentario; una linea en blanco (columnas 1-71)
  tambien vale.
- El valor acaba en el primer blanco.  Si una clave se repite, vale la
  ultima.
- **Cualquier otra linea rechaza el ACTIVATE**: una clave que no
  es de la tabla de 3.2 (se compara entera: `MODEL=` no es `MODE=`),
  una clave que no empieza en la columna 1, una linea sin `=` o el
  valor no valido de una opcional.  Cada una da
  `ETAP529E ETAPECFG LINE nnnn REJECTED: motivo - texto` (motivo:
  `UNKNOWN KEY`, `NOT IN COLUMN 1`, `NO KEY=VALUE` o `INVALID VALUE`)
  y despues `ETAP082E`, sin cambiar nada.  Antes de volver a un build
  anterior, quitar las claves que ese build no conoce (por ejemplo
  `EMULATOR=`): todo build rechaza una clave desconocida
  (`UNKNOWN KEY`).
- Si la DD `ETAPECFG` no se puede abrir: `ETAP530E ETAPECFG DD NOT
  OPENED`, y el ACTIVATE se rechaza.

### 3.2 Claves

| Clave | Valores | Por defecto | Obligatoria | Si esta mal |
|---|---|---|---|---|
| `SERVERIP` | IPv4 del servidor o del rele (no 0.0.0.0) | - | si | `ETAP498E SERVERIP MISSING OR INVALID` |
| `SERVERPORT` | 1-65535 | - | si | `ETAP498E SERVERPORT ...` |
| `SERVERIP2` | IPv4 de la segunda direccion (la puerta del otro nodo, al mismo almacen), las reglas de `SERVERIP` | sin segunda direccion | no; con `SERVERPORT2` | `ETAP529E`; sin `SERVERPORT2`: `ETAP618E` |
| `SERVERPORT2` | 1-65535, el puerto de `SERVERIP2` | - | no; con `SERVERIP2` | `ETAP529E`; sin `SERVERIP2`: `ETAP618E` |
| `UNITS` | `LLLL-HHHH` hexadecimal, 0001-FFFF (sin la 0600; un rango puede cruzar 7FFF/8000); abre un rango | - | si (o `DEVICES`) | `ETAP503E UNITS= RANGES INVALID` |
| `DEVICES` | `LLLL-HHHH`, un solo rango (forma antigua; no junto a `UNITS`) | - | si (o `UNITS`) | `ETAP494E NO VALID UNITS= OR DEVICES=` |
| `LIBRARY` | nombre SMS de la libreria, 1-8 caracteres | - | si, salvo rangos stand-alone | `ETAP498E` / `ETAP506E` (en un rango) |
| `MEDIANAME` | `MEDIANAME` de RMM de sus volumenes (p. ej. `3480`, `3490`, `3590`) | - | igual que `LIBRARY` | `ETAP498E` / `ETAP506E` |
| `SCRPOOL` | de 1 a 4 pools scratch separados por comas (el grupo de almacenamiento SMS que nombra el mensaje de montaje); una libreria con dos medios (3490E: MEDIA1 y MEDIA2; 3590: MEDIA3 y MEDIA4) lleva un grupo y un VLPOOL por medio, los dos aqui: ETAPE no ve el medio que pide el trabajo, solo el pool; en stand-alone, hasta 2 | - | si, salvo rangos stand-alone | `ETAP491E SCRPOOL MISSING OR INVALID` / `ETAP506E` |
| `DRIVETYPE` | `3480`, `3490` o `3590`: ETAPE comprueba que cada UCB del rango es de ese tipo | sin comprobar | no | `ETAP529E`; UCB de otro tipo: `ETAP254E` |
| `MODE` | `LIBRARY` o `STANDALONE`; solo tras un `UNITS=` | `LIBRARY` | no | `ETAP521E` |
| `COMPRESS` | `ZOSP` (comprime en z/OS con DFLTCC, un SRB por unidad), `ZOS` o `NONE` | sin compresion | no | `ETAP529E` |
| `WBASPIPE` | 2-8: tuberia de escritura (solo con `COMPRESS` distinto de `ZOSP`) | apagada | no | `ETAP529E` |
| `SYSTEM` | el nombre del sistema ante el servidor: 1-8 de A-Z, 0-9, `@`, `#` y `$` | `CVTSNAME` (el `SYSNAME` de IEASYSxx) | no | `ETAP529E` |
| `EMULATOR` | `YES` o `NO`, la puerta de maquina (2.1): `NO` deja activar ETAPE en una maquina que no es de tipo 1090, sin soporte en la beta y por cuenta y riesgo de la instalacion | `YES` (solo el tipo 1090) | no | `ETAP529E` |

Mensajes de la compresion: `ETAP457I` (DFLTCC en uso), `ETAP473I` (con
`ZOSP`, en paralelo por SRB) y `ETAP458W` (la maquina no tiene DFLTCC: no
se comprime); de la tuberia, `ETAP477I` y `ETAP478W` (ignorada con
`ZOSP`).  `TESTULDW` es solo de
laboratorio (`ETAP479W` si esta activa): no ponerla en produccion.

`SYSTEM`: cada HELO de ETAPE lleva el nombre del sistema; un
servidor que no nombra sistemas no lo mira (como hoy) y uno que si los
nombra solo acepta los suyos.  Hace falta solo si el `SYSNAME` del
sistema no es el que el servidor tiene configurado.  `ETAP591I` (en el
log) dice el nombre, de donde sale, `CVTSNAME` y el sysplex: siempre si el
nombre viene de `SYSTEM=`; con el de `CVTSNAME`, solo con `DEBUG=YES`.  Si el servidor rechaza la conexion del ACTIVATE, `ETAP592E`
da su motivo, tambien el estado 1, `VOLUME OR DEVICE IN USE` (otro sistema
usa ese nombre, o la sesion anterior de este aun no se ha retirado).  Un
ETAPECFG con `SYSTEM=` solo lo admite un build que la conozca: en otro,
`ETAP529E UNKNOWN KEY` y el ACTIVATE rechazado.

`EMULATOR`: tras el `=` y sus blancos, `YES` o `NO` en mayusculas y
despues solo blancos hasta la columna 71; cualquier otra cosa (`no`, `N`,
`NO X`, la linea sin valor) es `ETAP529E ... INVALID VALUE` y el ACTIVATE
se rechaza.  Se lee en cada ACTIVATE: un miembro sin la linea vuelve a
`YES`, aunque el ACTIVATE anterior tuviera `NO`.  Sin efecto en una
maquina de tipo 1090.  Un build anterior no la conoce (`ETAP529E UNKNOWN
KEY`): quitarla antes de volver a el.

`SERVERIP2`/`SERVERPORT2`: una segunda linea al
**mismo** almacen (la puerta del otro nodo; nunca otro servidor con sus
propios datos).  Las dos juntas o ninguna (`ETAP618E SERVERIP2 AND
SERVERPORT2 GO TOGETHER - ACTIVATE REJECTED`).  Sin ellas, todo como
antes.  Con ellas:

- `ETAP610I BACKUP IP=nnn.nnn.nnn.nnn PORT=nnnnn` la nombra, en la linea
  siguiente a `ETAP440I` (la primera direccion).
- Cada ACTIVATE empieza por `SERVERIP`.  Una conexion nueva que no se
  establece (rechazada, o sin respuesta en 5 s, no en los 60 de siempre)
  cambia **todas las conexiones nuevas** a `SERVERIP2`, una vez, con
  `ETAP611W SERVER a.b.c.d:p UNREACHABLE - USING e.f.g.h:q`, y esa misma
  conexion se repite en el acto por la otra linea.  Nunca vuelve sola
  (sin vaivenes): vuelve en el siguiente ACTIVATE o con
  `F ETAPESRV,SERVER,PRIMARY`.  Una conexion ya abierta sigue por su
  linea; si esa linea cae, su E/S acaba como siempre (con error, sin
  repetir escrituras) y los montajes que esperan reintentan por la nueva.
- Solo cuenta el connect: un servidor (o una puerta) que contesta y
  rechaza el HELO no cambia de linea (`ETAP592E`).  Antes de cambiar por
  un connect que no llego en 5 s, ETAPE mira el socket una vez: si se
  hizo (ETAPESRV estuvo parada unos segundos, por ejemplo durante un
  volcado), sigue por `SERVERIP` sin cambiar.
- Un montaje cuya respuesta no llega en 15 s (una linea muda, sin cierre)
  se trata como una sesion perdida: la sesion se cierra, `ETAP460I MOUNT
  RETRY AFTER A LOST SESSION`, y el montaje se repite por una sesion
  nueva, que cambia de linea si `SERVERIP` no conecta.  Sin `SERVERIP2`
  el plazo sigue siendo de 60 s.  Si la linea esta bien y es el servidor
  quien tarda mas de 15 s en montar, no admite la sesion nueva de la
  unidad hasta que acaba ese montaje: si acaba pronto, el montaje se
  repite y sigue; si unos 45 s despues de pedirlo todavia no ha acabado,
  falla (S413) y el trabajo se puede repetir.  Pasa, por ejemplo, la
  primera vez que se monta una imagen de muchos GB copiada a la carpeta,
  que el servidor lee entera.  No pasa con una cinta que tiene que leer
  porque su carpeta fallo: el montaje la espera (4.3.2).
- El almacen: cada HELO pide la identidad del almacen (`CAP_STOREID`); la
  primera que contesta tras un ACTIVATE queda en el ECT y otra distinta
  se rechaza (`ETAP612E SERVER a.b.c.d:p HAS ANOTHER STORE - REFUSED`),
  porque una `SERVERIP2` mal puesta mandaria los montajes scratch a otros
  datos.  Con `SERVERIP2`, un servidor que no da su identidad (un build
  anterior) tambien se rechaza (`ETAP613E ... GIVES NO STORE ID -
  REFUSED`); sin ella, se acepta como antes.  Uno de los dos como mucho
  uno por minuto.  Si el primer ACTIVATE solo llega a `SERVERIP2`, la
  identidad que queda es la suya: comprobarla con `F ETAPESRV,SERVER`.
- Un build anterior no conoce estas claves (`ETAP529E UNKNOWN KEY`):
  quitarlas antes de volver a el.

### 3.3 Rangos

- Hasta 8 rangos `UNITS=`, sin solaparse, 256 unidades en total.  Nunca
  la 0600 (es la sesion de control con el servidor).
- Las claves escritas **antes** del primer `UNITS=` valen para todos los
  rangos; cada rango puede dar las suyas a continuacion (`LIBRARY`,
  `MEDIANAME`, `SCRPOOL`, `DRIVETYPE`).
- Un rango `MODE=STANDALONE` no lleva `LIBRARY` ni `MEDIANAME` y solo
  hereda `DRIVETYPE` (`ETAP520E` si esta mal).
- Un cambio de rangos se toma en un ACTIVATE con ETAPE ocioso (`ETAP495I`);
  si no, `ETAP496E` y nada cambia.
- Cada unidad debe ser un UCB de cinta en el IODF (`ETAP497E`) y estar en
  las `devices` de una libreria del servidor (seccion 4.2).

Ejemplo, una libreria 3490E de 32 unidades, una 3590 y 32 3480 stand-alone:

```
*  Servidor y valores comunes
SERVERIP=192.0.2.10
SERVERPORT=3490
COMPRESS=ZOSP
*  3490E en la libreria LIB3490
UNITS=0800-081F
LIBRARY=LIB3490
MEDIANAME=3490
SCRPOOL=SG3490,SG3490E
DRIVETYPE=3490
*  3590 en la libreria LIB5900
UNITS=0B00-0B1F
LIBRARY=LIB5900
MEDIANAME=3590
SCRPOOL=SG3590
DRIVETYPE=3590
*  3480 stand-alone
UNITS=0D00-0D1F
MODE=STANDALONE
DRIVETYPE=3480
```

Cualquier error de configuracion rechaza el ACTIVATE (`ETAP083E` si es de
la sintaxis de `UNITS=`/`DEVICES=` o de la inicializacion; si no,
`ETAP082E`) sin tocar nada: se corrige el miembro con la
STC parada y se vuelve a arrancar, sin IPL.

## 4. Configuracion del servidor de cintas

### 4.1 Arranque

```
python per_drive_server.py CONFIGURACION.json --host DIRECCION --port 3490 --api-port 3495
```

`DIRECCION` es aquella por la que llega z/OS, normalmente el `SERVERIP`
de ETAPECFG.  Sin `--host` es 127.0.0.1, donde z/OS no puede conectar.

| Opcion | Por defecto | Para que |
|---|---|---|
| `CONFIGURACION.json` | (obligatoria) | El fichero de 4.2. |
| `--host`, `--port` | `127.0.0.1`, `3490` | Donde escucha ETP2 (las sesiones de ETAPESRV). |
| `--api-port` | sin API | Puerto de la API y la web (3495 es el que usan las herramientas; 0, cualquiera libre). |
| `--api-host` | `127.0.0.1` | Otra direccion solo con TLS y al menos un usuario (seccion 7.4; si los usuarios se pierden, 7.2.2). |
| `--api-tls-cert`, `--api-tls-key` | - | Certificado y clave PEM: la API por HTTPS (TLS 1.2 o superior).  Uno renovado en los mismos ficheros se toma sin reiniciar (7.1). |
| `--etp2-tls-cert`, `--etp2-tls-key` | - | Certificado y clave PEM del puerto ETP2, para los sistemas con `tls` (4.2.1, 4.5.2).  Van con la siguiente: las tres o ninguna. |
| `--etp2-tls-client-ca` | - | Las CA, en PEM, que firman los certificados de los z/OS. |
| `--ui-dir` | `web/dist` del repositorio | La web construida, servida en `/ui/`. |
| `--instance-name` | el nombre de la maquina | Como llaman a este servidor las metricas, las alertas y `GET /api/v1/status` (8.2, 8.3): de 1 a 64 caracteres imprimibles.  En un nodo de alta disponibilidad, en su orden `per_drive_node.py run`. |
| `--keepalive` | `30,10,6` | Keepalive TCP de cada sesion (inactividad, intervalo, sondas) u `off`: una sesion muerta se nota en ~90 s; en Linux, en lo que diga `--retransmit` (120 s), que cuenta en lugar de las sondas (`tcp(7)`). |
| `--request-timeout` | 10 s | Plazo de la primera peticion de una sesion. |
| `--retransmit` | 120 s | Tiempo que TCP reintenta datos sin acuse antes de dar la conexion por perdida, u `off` (el del sistema). |
| `--frame-timeout` | 180 s | Plazo sin un byte a mitad de una peticion (el "MIH" de la cinta). |
| `--diagnostic-events` | - | Fichero JSONL nuevo de eventos de diagnostico, sin datos de cinta. |
| `--retained-file` | `etape-state/.etape-retained.json` | El fichero de volumenes retenidos que el servidor publica y su agente de RMM lee (6.5); solo para ponerlo en otro sitio. |
| `--umask` | `077` | Linux y POSIX: permisos de los ficheros que crea (las cintas, los diarios, el token y los usuarios solo para su usuario; `027` deja leer al grupo, para una cuenta de copias).  El token y la base de usuarios quedan 0600 siempre. |
| `--log-level` | `INFO` | Nivel minimo del log: `DEBUG`, `INFO`, `WARNING` o `ERROR`. |
| `--log-file` | la salida de error | El log, anexado a este fichero (su carpeta debe existir).  Si no se puede abrir, el servidor no arranca: `ETAPE: SERVER NOT STARTED: CANNOT OPEN THE LOG FILE`. |
| `--log-max-bytes` | 0 (sin rotar) | Rota el fichero al llegar a este tamano (minimo 65.536): `FICHERO.1` es el anterior, despues `FICHERO.2`... |
| `--log-backups` | 5 | Los ficheros rotados que se guardan, 1-100; solo con `--log-max-bytes`. |
| `--node`, `--node-dir`, `--door-preamble`, `--watch-parent`, `--ha-acquire`, `--ha-door`, `--ha-api`, `--ha-takeover` | - | Alta disponibilidad (4.4): el nodo se las da al servidor que arranca.  Nadie las escribe a mano. |

La salida estandar son lineas JSON de eventos.  El log (una linea por
suceso de cada sesion, `AAAA-MM-DD hh:mm:ss [NIVEL] texto`) va a la
salida de error o, con `--log-file`, a ese fichero, que el propio
servidor rota con `--log-max-bytes` y `--log-backups` (no hace falta
logrotate).  Sin ninguna de esas opciones, el log es el de siempre: `INFO`
en la salida de error.  Las opciones del log tambien pueden ir en el
fichero de configuracion (`logging`, 4.2); la linea de ordenes gana a cada
una.  El log nunca lleva tokens, contrasenas ni claves.  Conviene guardar
las dos salidas: como servicio lo hacen systemd (su diario) y la tarea de
Windows (su fichero de consola), `INSTALL.md`, 5.1 y 5.3.
Si la API no puede arrancar, el servidor lo dice en una linea
(`ETAPE: MANAGEMENT API NOT STARTED: motivo`) y **sigue sirviendo
cintas**: la API nunca para el servicio de cinta.

Un error del fichero de configuracion es una sola linea en la salida de
error y el servidor acaba con codigo 2, sin traza de Python: `ETAPE:
CONFIGURATION ERROR: fichero: motivo` (el fichero que no existe, la linea
y la columna de un JSON mal escrito, la clave desconocida con la que se
parece y la que falta, la carpeta de una libreria que no existe).  Lo
mismo al arrancar: `ETAPE: SERVER NOT STARTED: motivo` (otra instancia
tiene la carpeta de una libreria, el puerto esta ocupado, el limite de
ficheros abiertos no llega para las unidades configuradas).  Con codigo 2
el servicio no se reintenta solo: alguien tiene que mirarlo.  Una carpeta
que no contesta (un NAS que no esta o que aun arranca) es otra cosa.  Si es
de una libreria con `"storage": "network"`, el servidor arranca sin esa
libreria y la abre cuando vuelve; a la primera la espera, hasta 5 minutos, y
acaba con codigo 1 (4.3.2).  Si es de otra, el servidor lo dice en esa misma
linea, `tape_directory "carpeta" ... cannot be looked at now`, acaba con
codigo 1 y el servicio se reintenta: la unidad de systemd, hasta 25 veces en 47
minutos; la tarea de Windows, 5 en 10 minutos.  Si la carpeta tarda mas, se arranca
cuando vuelva (en systemd, antes, `systemctl reset-failed etape-server`).  No hay que
crearla.

Lo mismo con un fichero del servidor en esa carpeta, por ejemplo
`.etape-scratch.json` (4.3): uno que no se puede leer ahora acaba el arranque
con codigo 1 (o deja sin servicio solo su libreria, en las de red que no son la
primera), y la linea lo nombra.  Si sigue asi con la carpeta bien, hay que
apartar ese fichero o recuperarlo: una libreria de RMM aprende otra vez su
scratch de RMM, y una stand-alone no tiene hasta que se devuelven sus
volumenes (6.4).

Ficheros abiertos: cada sesion es un socket y, montada, su
imagen.  En Linux el servidor sube el limite blando (`ulimit -n`) al duro
al arrancar y no arranca si el duro no llega para dos ficheros por unidad
mas 64.  En Windows `select()` vigila 510 sesiones a la vez: con mas
unidades configuradas lo avisa al arrancar y una unidad de mas espera a
que acabe otra sesion.  Un fallo de `accept()` (sin ficheros, un error de
red de la conexion nueva) falla esa conexion, nunca las demas: se dice
una vez por rafaga en la salida de error.

Interruptores de laboratorio: las variables `ETAPE_TEST_*`,
`ETAPE_FAULT_APPEND` y `ETAPE_ZREJECT_DIR` existen solo para las pruebas
del laboratorio (matan el proceso a proposito, rechazan montajes, guardan
bloques rechazados).  Solo se leen con `ETAPE_LAB_SWITCHES=1`; el arranque
avisa de las que hay (`ETAPE WARNING: LAB SWITCHES ACTIVE` o `IGNORED`) y
la linea de arranque las muestra en `lab_switches`.  Nunca en produccion.



### 4.2 El fichero de configuracion (esquema 2)

Nivel superior: `schema_version` 2, `protocol_version` 2, `libraries`
(lista) y los ajustes comunes.  Una clave repetida se rechaza.

| Clave comun | Valores | Por defecto | Que hace |
|---|---|---|---|
| `sync` | `{"append": bool, "write_through": bool}` (`write_through` exige `append`) | ambos false | `append`: un FSYN anexa lo nuevo a la imagen en vez de reescribirla.  `write_through`: lo escrito va al disco segun llega.  Recomendado: los dos a true. |
| `scratch_reclaim` | `{"grace_hours", "quarantine_days", "interval_minutes" (10), "batch" (100), "confirm": "rmm" o "none" (`rmm`)}` | apagado | Recupera el espacio de los volumenes que RMM devuelve a scratch (6.3).  `grace_hours` y `quarantine_days` son obligatorias; `null` apaga cada una.  `confirm`: con `rmm`, antes de recuperar un volumen el servidor pregunta a RMM y solo lo recupera si RMM lo da por scratch (necesita `rmm_agent` encendido; sin el no recupera nada); con `none` basta lo que sabe el servidor. |
| `image_scrub` | `{"days": 0.01-3660, "mb_per_second": 1-1000}`, las dos obligatorias | apagado | El repaso periodico de las imagenes (6.5): el servidor lee otra vez cada imagen, como mucho a `mb_per_second` MB por segundo entre todas las librerias, y la compara con la huella confirmada de su diario; cada imagen se repasa de nuevo pasados `days` dias.  Una que no coincide se trata como en "Comprobar la imagen".  La instalacion guiada pregunta si se quiere y propone 30 dias y 20 MB por segundo. |
| `rmm_agent` | `{"enabled": bool, "pending_every_seconds": 30-86400 (1800)}` | apagado | El servidor decide los pasos de RMM de los volumenes retenidos y ETAPESRV los ejecuta (6.5). |
| `compression` | `{"mode": "none" o "zlib", "level": 1-9, "min_block"}` | `none` | Compresion en el servidor (independiente de `COMPRESS` de ETAPECFG). |
| `write_pipeline` | 0 o 2-8 | 0 | Pareja de `WBASPIPE` de ETAPECFG. |
| `indexed_tapes` | bool | true | Indice de bloques de cada imagen (`.VOLSER.etape-index`, se rehace si se borra). |
| `disk_space` | `{"warn_percent": 1-100, "critical_percent": 1-100, "refuse_scratch_percent": 1-100, "interval_seconds": 5-3600}`, cada clave opcional | 85, 95, apagado y 60 | El aviso de espacio en disco de cada libreria (4.3.1): el porcentaje usado del sistema de ficheros de su carpeta que es aviso y el que es critico, y cada cuantos segundos se mira, tambien para la alerta `folder.silent` (8.3).  Con esas claves solo avisa.  `refuse_scratch_percent` (no menor que `warn_percent`; `null`, apagado): desde ese porcentaje la libreria no toma montajes scratch nuevos. |
| `logging` | `{"level", "file", "max_bytes", "backups"}`, los valores de `--log-level`, `--log-file`, `--log-max-bytes` y `--log-backups`; `file` relativo al fichero | la salida de error, `INFO` | El log del servidor (4.1); cada opcion de la linea de ordenes gana a la del fichero.  Con `ha`, sin `file`: cada nodo da su `--log-file`, nunca un fichero del almacen compartido. |
| `service` | `{"restart": ["orden", ...]}`: de 1 a 4 ordenes de 1 a 300 caracteres, sin caracteres de control | ninguna | Las ordenes que reinician el servidor tal como esta instalado.  El servidor nunca las ejecuta: la API las da (`restart_commands` de `GET /api/v1/status`) y la web las ensena en "Como aplicar" del aviso de reinicio pendiente.  El instalador la escribe al instalar el servicio (y la quita si no se pudo instalar): `["systemctl restart etape-server"]` en Linux, y en Windows `-Stop` y despues `-Start` de `install-etape-service.ps1` (en PowerShell como administrador).  En Docker se puede poner a mano: `{"restart": ["docker restart -t 120 etape-server"]}` (120 s para la parada ordenada). |
| `cloud` | objeto | no esta | El almacen S3 de las copias (4.3.3).  Solo se cambia en el fichero. |
| `metrics` | `{"token_file": "fichero"}`, relativo al fichero | no esta | El token que abre la pagina de las metricas y nada mas (8.2).  Sin el, la pagina toma las credenciales de la API. |
| `journal_reads` | bool | false | Que mirar la auditoria o el diario de administracion quede tambien en ese diario, con quien y con que filtros (7.6).  Una descarga queda siempre. |
| `alerts` | `{"destinations": [...], "repeat_hours": 0-168 (24), "heartbeat_minutes": 0 o 1-1440 (0), "mute": [...]}`, cada clave opcional | no esta | Adonde se envian las alertas (8.3).  Sin ella el servidor las tiene todas y no envia ninguna. |
| `ha` | `{"heartbeat_seconds" (2), "stop_seconds" (10), "io_seconds" (60), "margin_seconds" (5), "take_seconds", "takeover": "operator", "fence_command": [...], "direct_io" (true)}`, cada clave opcional; `{}` es todas como estan | no esta | Alta disponibilidad (4.4): el servidor solo arranca como hijo de un nodo (`per_drive_node.py run`), y tiene el almacen con un lease que renueva cada `heartbeat_seconds`.  `take_seconds` es el silencio tras el que el otro nodo puede tomar el relevo: la suma de `stop_seconds`, `io_seconds` y `margin_seconds` (75), y menos solo con una `fence_command`.  `direct_io` false es solo para una prueba en un disco local. |
| `security` | `{"single_key": bool, "min_password": 12-128, "password_days": 0-3650, "require_addresses": bool}`, cada clave opcional | true, 12, 0 y false | La entrada del servidor.  `single_key` false: la clave unica no abre nunca la API, tampoco antes del primer usuario (7.2.2).  `min_password`: el minimo de caracteres de una contrasena, 12 o mas (7.2.1).  `password_days`: los dias tras los que hay que cambiarla; 0, nunca.  `require_addresses` true: el servidor no arranca si un sistema de `systems` no dice sus `addresses` (4.2.1).  Solo se cambia en el fichero, y con un reinicio (2.3). |
| `remount_loop` | `{"enabled": bool, "limit": 2-100, "unmount_s": 0.1-60, "gap_s": 0.1-60, "cooldown_s": 1-3600}`, cada clave opcional | encendida, 5, 2, 2 y 30 | La guarda del bucle de montajes (6.1): el montaje de un volumen que z/OS rechaza una y otra vez (un cartucho pedido como NL) se rechaza tras `limit` ciclos seguidos de ese volumen en esa unidad, y durante `cooldown_s` segundos a ese mismo trabajo (otro trabajo que pida ese volumen en esa unidad se sirve; si el montaje no trae los campos del trabajo, no se distinguen y se rechaza).  Un ciclo es un montaje descargado antes de `unmount_s` segundos, sin escribir, sin posicionar la cinta, sin leer mas alla de sus dos primeras ventanas y sin ninguna apertura en la auditoria, y pedido otra vez por el mismo trabajo antes de `gap_s` segundos.  Antes de rechazar, el montaje espera hasta 1,5 s una apertura de ese volumen en esa unidad (la auditoria llega con hasta un segundo de retraso): si llega, se sirve.  **Necesita la auditoria** (8): solo rechaza mientras una sesion del sistema de esa unidad tiene la auditoria negociada; sin diario de auditoria (la linea de arranque dice entonces `"refuses": false, "because": "no audit journal"`), o durante 75 s tras un envio de auditoria (AUDT) rechazado o contestado tarde (la STC para su auditoria 60 s, `ETAP483W`), no rechaza: sirve el montaje y lo dice en el log (`remount loop not refused`).  Sin estado en disco: un servidor que arranca cuenta desde cero.  `"enabled": false` la apaga.  Limites en 6.1. |

Por libreria:

| Clave | Valores | Que es |
|---|---|---|
| `name` | 1-8 caracteres A-Z 0-9 @ # $ | El nombre (el `LIBRARY` de ETAPECFG). |
| `tape_directory` | carpeta, relativa al fichero; debe existir | Donde viven sus imagenes. |
| `devices` | `"LLLL-HHHH"` o lista de `"LLLL"`; nunca 0600; hasta 256 | Las unidades de la libreria (las de su rango `UNITS=`). |
| `volumes` | VOLSER o rangos `"ET9000-ET9149"` | Su inventario (puede empezar vacio y crecer por la API). |
| `capacity` | `{"MEDIAn": bytes}`, 0 a 4 TB; los medios de su `drive_type` | Opcional: la capacidad a medida de cada medio (6.6).  Sin ella, la de IBM. |
| `capacity_bytes` | 0 a 4 TB | Opcional: la capacidad a medida del medio base (MEDIA1, o MEDIA3 en una 3590); con ella sola, el medio extendido tiene el doble.  0, sin limite. |
| `require_vol1` | bool | Exige la etiqueta VOL1 en cada imagen. |
| `library_id` | 5 hexadecimales, unico | El LIBRARY-ID de la MTL (no en stand-alone). |
| `drive_type` | `3480` (por defecto), `3490E`, `3590` | El tipo de sus unidades. |
| `max_block` | de 65.535 a 262.144; sin ella, 262.144 si `drive_type` es `3590` y 65.535 si no | El bloque mas largo que guarda.  Una 3590 admite bloques de hasta 256 KB (z/OS lo lee de su RDC); una 3480 o 3490E, 65.535.  Un bloque mayor es un error del trabajo (ERA 4E), nunca un bloque cortado. |
| `media` | `{"ECCST": [...]}` (3490E) o `{"EHPCT": [...]}` (3590) | Los volumenes de medio extendido. |
| `capacity_mode` | `channel` (por defecto) o `device` | `channel`: cuenta los bytes como los escribe z/OS; `device`: los guardados tras comprimir, como una unidad real con compactacion. |
| `standalone` | bool, false | Libreria stand-alone: el servidor es el catalogo (6.4). |
| `systems` | lista de nombres de `systems` (solo si el fichero los tiene, y entonces obligatoria) | Los sistemas z/OS que la usan (4.2.1). |
| `storage` | `local` o `network` | Opcional: donde esta su carpeta (4.3.2).  Sin ella, lo que diga el sistema.  `network`, siempre en un NAS: sin su carpeta de red el servidor arranca y sirve las demas librerias, y nunca toma por ella un disco local. |
| `cloud` | objeto | Opcional: si sus cintas se copian a la nube y cuando salen del disco (4.3.3).  Exige el `cloud` comun. |
| `disk_space` | `{"warn_percent", "critical_percent", "refuse_scratch_percent"}`, cada clave opcional | Opcional: sus propios umbrales del aviso de espacio en disco (4.3.1); la que falta, la comun; `"refuse_scratch_percent": null` lo apaga en ella.  `interval_seconds` es solo la comun. |
| `scratch_threshold` | `{"MEDIAn": 0-999999}`, los medios de su `drive_type`; solo en una libreria stand-alone | Opcional: el umbral del aviso de pocas scratch de cada medio (6.4).  El medio que falta, el de por defecto: el 10 % de sus volumenes, redondeado hacia arriba (al menos 2 si tiene dos o mas; 1 si tiene uno).  0 lo apaga.  En una libreria de SMS se rechaza: su aviso es el de OAM (el Scratch Threshold de ISMF, `CBR3660A`). |

Nombre, unidad, volumen y carpeta pertenecen a una sola libreria (se
comprueba al cargar).  La primera libreria es la **principal**: su
`etape-state` guarda la auditoria, el diario de administracion, los
usuarios y el token de la API.  Ponerla en un disco local: sin ella no se
sirve ninguna (4.3.2).

Ejemplo de una libreria 3490E:

```json
{"name": "LIB3490", "library_id": "19894", "drive_type": "3490E",
 "tape_directory": "tapes3490", "devices": "0800-081F",
 "volumes": ["ET9000-ET9149"], "media": {"ECCST": ["ET9100-ET9149"]},
 "capacity_bytes": 419430400, "capacity_mode": "device", "require_vol1": true}
```

#### 4.2.1 Varios sistemas z/OS

Sin `systems` el servidor es de un solo z/OS, como siempre.  Con
`systems` en el nivel superior sirve a varios, cada uno con sus unidades
(dos sistemas pueden tener los mismos numeros de unidad) y su 0600:

```json
"systems": {"SYSA": {"sysplex": "LOCAL", "addresses": ["192.0.2.13"]},
            "SYSB": {"addresses": ["192.0.2.0/24"]}}
```

- El nombre es el que da cada z/OS en su HELO: su `SYSNAME`, o `SYSTEM=`
  de su ETAPECFG (3.2) si se repite o no es el que se quiere.  Cada
  nombre, de un solo sistema.
- Cada libreria dice sus sistemas (`"systems": ["SYSA"]`): con uno es una
  particion (un volumen suyo pedido desde otro sistema se rechaza al
  momento: `VOLUME OF ANOTHER SYSTEM`); una stand-alone puede ser de
  varios (compartida; una cinta montada en uno es `IN USE BY SYSTEM ...`
  para el otro).  Una con RMM y OAM, de uno solo.
- `addresses` (opcional): las direcciones o redes IPv4/IPv6
  desde las que puede llegar el HELO de ese sistema (una red sin bits de
  host, `10.1.0.0/16`; una IPv4 se escribe como IPv4, sin `::ffff:`).  El servidor se fia
  del nombre que le dicen; si dos z/OS dan el mismo por error, la lista
  impide que uno entre en las unidades del otro.  Sin ella, cualquiera: si
  el servidor escucha fuera del loopback, al arrancar lo dice, `ETAPE
  WARNING: Z/OS MAY COME FROM ANY ADDRESS AS SYSA: SAY THE "addresses" OF
  EACH SYSTEM IN THE CONFIGURATION ...`.  Con `"security":
  {"require_addresses": true}` (4.2) es un error de la configuracion y el
  servidor no arranca.
  Detras de un rele la direccion que ve el servidor es la del rele.  Como
  proteger la conexion (la red, esta lista y TLS): 4.5.
- `tls` (opcional; `"off"`, `"optional"` o `"required"`; por defecto
  `"off"`): si ese sistema conecta por TLS, y `tls_names`, de 1 a 8 nombres
  de certificado que valen para el (cada uno de 1 a 64 caracteres A-Z, 0-9,
  punto y guion, sin comodines; por defecto, el nombre del sistema).
  Piden las tres opciones `--etp2-tls-*` (4.1): 4.5.2.
- Un HELO que no se acepta acaba el ACTIVATE de ese z/OS (`ETAP592E` con
  el motivo, y `ETAP013E` o `ETAP765W`) y queda en el log del servidor con
  su direccion: `SYSTEM IDENTITY REQUIRED` (un build sin identidad), `INVALID
  SYSTEM IDENTITY`, `UNKNOWN SYSTEM nombre` (no esta en `systems`) y `ADDRESS
  NOT OF SYSTEM nombre` (llega de una direccion que no es de su lista).  El
  primero de cada direccion, sistema y motivo tiene su linea; los que se
  repiten en ese minuto se cuentan en otra (8).
- `GET /api/v1/systems`: cada sistema, su lista, su `tls`, si esta conectado y su
  ultimo HELO con la direccion de la que llego.

Cambiar el fichero: con el servidor parado, o desde la web/API (crear,
modificar y eliminar una libreria se aplican en el siguiente arranque;
anadir volumenes, al momento).  La API guarda una copia `.prev` antes de
escribir.  Lo que espera al arranque se aplica con un reinicio
planificado (2.3): sin trabajos de cinta, `F ETAPESRV,DEACTIVATE`,
reiniciar el servidor y `F ETAPESRV,ACTIVATE`.  Si cambian las unidades,
el tipo de unidad, el modo, los sistemas o las librerias, ademas, despues
del DEACTIVATE, `P ETAPESRV`, cambiar ETAPECFG con la STC parada
(`UNITS=`, `DRIVETYPE=`, `MODE=STANDALONE` o `LIBRARY=`, `MEDIANAME=` y
`SCRPOOL=` de esa libreria; 3.3) y, antes del ACTIVATE, `S ETAPESRV`; una
unidad nueva, ademas, en el IODF (`INSTALL.md`, 2.1).  La web lo dice en
"Como aplicar", en el aviso de reinicio pendiente.

### 4.3 Lo que el servidor guarda en disco

Junto a las imagenes de cada libreria: `VOLSER.aws` (el cartucho), el
cerrojo `.etape-server.lock` (un solo servidor por carpeta) y
`quarantine/`.  En `etape-state/` de cada libreria:

| Fichero | Que es |
|---|---|
| `.VOLSER.etape-ledger` | Diario del volumen: cada montaje y compromiso, y si quedo a medias (DIRTY). |
| `.VOLSER.etape-index` | Indice de bloques (se rehace si falta). |
| `.etape-evidence` | Huellas verificadas de las imagenes: el arranque tarda segundos en vez de releerlas. |
| `.etape-scratch.json` | Que volumenes son scratch (en stand-alone, el catalogo).  En una libreria de RMM, uno danado se guarda al lado como `.etape-scratch.json.unread-HORA` antes de escribir uno nuevo. |
| `.etape-scratch-reclaimed.jsonl`, `.etape-quarantine-purged.jsonl` | Diarios de la recuperacion de espacio y de la purga de cuarentena. |
| `.etape-retained.json`, `.etape-rmm-journal.jsonl`, `.etape-rmm-errors.jsonl` | Volumenes retenidos y los pasos de RMM hechos. |
| `.etape-replace-approvals.jsonl`, `.etape-replaced.jsonl` | Sustituciones de volumenes retenidos aprobadas y hechas. |
| `.etape-replace-orders.jsonl` | Sustituciones que el operador pidio en una libreria de RMM, y las que cancelo (6.5): quien y cuando. |
| `.etape-released.jsonl` | Volumenes retenidos que el operador libero (6.5). |
| `.etape-rolledback.jsonl` | Volumenes que el operador devolvio a su ultimo fichero confirmado (6.5): quien, cuando, que se perdio y donde esta el original. |
| `.etape-restored.jsonl` | Cintas que el operador recupero de la cuarentena (6.3.1): quien, cuando, de que carpeta y donde esta lo que era el volumen. |
| `.etape-quarantine.json` | Desde cuando se cuentan los dias de las carpetas `-release` (6.3). |
| `.VOLSER.etape-writing` | El ultimo montaje que escribio y donde empezo su ultima escritura dentro de lo que el volumen ya tenia confirmado: dice que ficheros volverian (6.5). |
| `.etape-standalone.jsonl` | Cambios del catalogo stand-alone. |
| `.VOLSER.etape-cloud` | Donde esta la copia del volumen en la nube, y sus copias viejas (4.3.3).  Sin el, una cinta que solo esta en la nube no se puede montar: no borrarlo. |
| `.etape-prune` | La ultima lista de copias viejas de `etape_cloud.py prune` (4.3.3). |

Las horas de estos ficheros, y las de las carpetas de `quarantine/`
(`AAAAMMDD-HHMMSSZ-VOLSER`), son UTC y acaban en `Z`, como las de la API y
la auditoria.  Una hora sin `Z` es la local de la maquina: la escribio la
0.1.1 o una anterior, y el servidor lee las dos.  `.etape-scratch.json`
lleva las dos de cada volumen (`since`, local, y `since_utc`), porque la
0.1.1 solo sabe leer la primera; el repaso de imagenes
(`.etape-scrub.json`, 6.5) sigue en hora local.  Si se vuelve a la 0.1.1
(`INSTALL.md`, 7.3): su purga no reconoce las carpetas con `Z`, que se
quedan ocupando sitio, y, en una maquina al oeste de Greenwich, un volumen
sustituido poco antes y retenido otra vez queda en `HOLD` en RMM mas
tarde, como mucho las horas de diferencia con UTC.

Solo en la libreria principal: `.etape-api-token`, `.etape-cloud-paused`
(mientras las copias a la nube estan paradas: quien las paro y cuando),
`.etape-alerts.json` (las alertas activas y lo que se dijo a cada destino, 8.3),
`.etape-has-users` (este servidor ha tenido usuarios: 7.2.2),
`audit/` (auditoria),
`admin/etape-admin-AAAAMM.jsonl` (diario de administracion; a su lado, el
fichero vacio `admin/etape-admin.lock` dice quien esta escribiendo en el),
en esas dos carpetas, el `.gz` y el `.seal` de cada mes archivado (8.4),
`admin/etape-users.db` (usuarios) y `admin/etape-peers.json` (servidores
registrados).

**Copia de seguridad.**  El procedimiento entero esta en `INSTALL.md`, seccion 8:
como hacerla sin parar las cintas (con una instantanea del disco o con
`tools/etape_backup.py`) o con el servidor parado, como restaurarla, que mirar
despues en z/OS y en RMM, que claves cambiar si se pierde el disco y cada cuanto
probarla.  Copiar la carpeta con el servidor en marcha, sin una instantanea ni esa
herramienta, no vale.  Lo que hay que copiar:

- `etape.json` y `etape.json.prev`, `setup-answers.json`, `zos/` y
  `logs/` (opcional).
- Cada carpeta de libreria: las imagenes `*.aws`, `etape-state/` (los
  diarios, los indices, las huellas, el estado de scratch o el catalogo
  stand-alone) y `quarantine/` (opcional).
- En la libreria principal, en su `etape-state/`: `admin/`
  (`etape-users.db` con su `-wal` y su `-shm`, `etape-admin-*`,
  `etape-peers.json`), `audit/`, `.etape-api-token` y `.etape-has-users`.  De
  los meses archivados, tambien el `.gz` y el `.seal`.
- Fuera de la carpeta: la carpeta entera de cada libreria con su
  `tape_directory` en otro sitio (un NAS); los ficheros que nombra la
  configuracion, si estan en otro sitio (`token_file`, `secrets_file`,
  `credentials_file` y `ca_file`); el certificado y la clave de TLS de la API y los
  tres ficheros de `--etp2-tls-*`, y la
  definicion del servicio (la unidad de systemd, con lo que le anadio
  `systemctl edit` y la linea de `/etc/fstab` de una carpeta de red, o las
  opciones de la tarea de Windows).

Las ordenes de `tools/etape_backup.py`:

| Orden | Que hace |
|---|---|
| `copy --to CARPETA` | Una copia de lo que cambio.  `--config FICHERO` (o `ETAPE_CONFIG`), `--keep N` (quita las anteriores a las N ultimas), `--check` (lee tambien lo que ya estaba copiado, y vuelve a escribir lo que se haya danado alli), `--also FICHERO` (uno mas), `--library LIB=CARPETA` (donde esta una libreria en una instantanea) y `--mb-per-second N` (100; 0, sin limite). |
| `list CARPETA` | Las copias que hay, con su fecha en UTC (`AAAAMMDD-HHMMSSZ`).  La ultima es siempre la ultima que se hizo: si el reloj va por detras de la anterior, la nueva lleva la fecha siguiente a la de esa, y `list` dice cuando se hizo (`made`). |
| `verify CARPETA` | Lee entera la ultima copia, o la de `--copy FECHA`.  Con el fichero de configuracion en vez de la carpeta, las cintas de un servidor parado o de una instantanea; con uno en marcha se rechaza (tambien con `ha`).  No cambia nada. |
| `restore CARPETA DESTINO` | La ultima copia, o la de `--copy FECHA`, en una carpeta vacia o nueva.  `--library LIB=CARPETA` la pone en otro sitio y lo cambia en la configuracion.  Lanzada por root, todo queda del dueno de la carpeta de destino. |

Acaban con 0 (todo bien), 1 (se rechaza, o algo no esta bien: la linea `NOT
RIGHT` dice que) o 2 (la orden no es correcta).  De cada cinta, `verify` dice:

| Dice | Que es |
|---|---|
| `good` | Su imagen es la de su ultimo fichero confirmado. |
| `never mounted` | Una cinta que aun no se ha usado: no tiene diario.  Si dice ademas que tiene datos, solo esta bien si es una que se trajo de otro sitio; si se usaba aqui, ha perdido su diario. |
| `in the cloud` | Su imagen solo esta en el bucket, y no va en la copia. |
| `RETAINED` | Un trabajo la escribia.  Hasta su ultimo fichero confirmado esta bien; el servidor la retiene al arrancar y el operador la devuelve (6.5). |
| `DAMAGED` | Su imagen o su diario no son los que se confirmaron.  De una copia, `copy --check` la vuelve a escribir desde su cinta; si esta cambio o ya no existe, otra copia puede tener otra imagen de ella, y `restore` dice cual. |
| `MISSING` | No tiene imagen.  En una copia, no se pudo leer y ninguna anterior la tiene. |

En la carpeta de las copias, `images/LIBRERIA/` tiene cada imagen una sola vez,
con su suma SHA-256 en el nombre, y `copies/FECHA/`, el estado y la configuracion de
cada copia con su `manifest.json`, que dice que imagenes son las suyas.  No borrar
nada ahi a mano: `--keep` quita solo lo que ninguna copia usa.

#### 4.3.1 Espacio en disco

Una imagen crece segun z/OS escribe en ella.  Si el sistema de ficheros de
la carpeta de una libreria se llena, la siguiente escritura de una de sus
unidades acaba con error en z/OS (el trabajo falla, como con un cartucho
que no se puede escribir).  Anadir a un fichero (`DISP=MOD`) o escribir dentro
de una cinta copia antes todo lo anterior: hace falta sitio para esa copia
mientras se escribe, y el servidor lo mira antes de empezar (abajo).  Un
fichero nuevo detras del ultimo no copia nada con `sync.append` (4.2; la
instalacion guiada lo enciende); sin el, que es el valor por defecto, cada
confirmacion escribe la cinta entera otra vez y, tambien para un fichero
nuevo, hace falta sitio para otra copia de ella.  Para verlo antes, el
servidor mira cada
`interval_seconds` (60) el espacio libre del sistema de ficheros de la
carpeta de cada libreria, cada una por su lado y 5 segundos como mucho: una
carpeta que no contesta no esconde el espacio de las demas
(`per_drive_diskspace.py`).

- Estados: `ok`; `warning`, desde `warn_percent` usado (85 por defecto);
  `critical`, desde `critical_percent` (95); `unknown`, antes de la primera
  lectura o si la carpeta no se puede leer o no contesta (`error`: `its folder
  has not answered in n seconds`; `checked` sigue siendo la hora de la ultima
  lectura buena).  El porcentaje usado es lo que
  el servidor no puede escribir, `(total - libre) / total`, con lo que el
  sistema reserva para si.
- Los umbrales son los de `disk_space` comun (4.2) o los de la libreria
  (`"disk_space": {"critical_percent": 90}` en su entrada).  Sin
  `disk_space`, los valores por defecto: una configuracion de antes sigue
  igual.
- Una linea en el log al entrar en un estado peor y otra al volver (ninguna
  cada minuto; ninguna al arrancar si todo esta bien).  Una libreria vuelve
  a un estado mejor solo un punto por debajo del umbral, para que una
  carpeta que ronda el umbral no escriba una linea cada vez:
  `ETAPE WARNING: LIBRARY LIB3490 DISK SPACE WARNING: 86.0 % USED, ...
  FREE OF ... IN carpeta`, `ETAPE ERROR: LIBRARY ... DISK SPACE CRITICAL:
  ...`, `ETAPE: LIBRARY ... DISK SPACE BACK TO WARNING|OK: ...` y
  `ETAPE WARNING: LIBRARY ... DISK SPACE NOT READ (carpeta): motivo`.  En
  la salida estandar, un evento JSON `disk_space` por cada cambio.
- La API lo da en `GET /api/v1/status` (`disk`: el peor estado, la ultima
  lectura y el de cada libreria) y en cada libreria de `GET
  /api/v1/libraries` (`disk`: `state`, `used_percent`, `free_bytes`,
  `total_bytes`, `checked`, los dos umbrales y, si no se pudo leer,
  `error`).  La web lo muestra en el Resumen (un aviso amarillo o rojo con
  la libreria y su espacio libre, una tarjeta y una columna) y en la pagina
  de cada libreria.
- Tambien es una alerta (8.3): `disk.space`, y `folder.silent` por una carpeta que
  no contesta.
- El aviso solo avisa: no rechaza montajes ni escrituras y z/OS no ve nada
  nuevo.  Ante un aviso, liberar espacio (la recuperacion de espacio y la
  purga de cuarentena, 6.3) o ampliar el disco antes de que se llene.
- **Dejar de tomar cintas nuevas** (`refuse_scratch_percent`; apagado si
  falta): cuando el disco de una libreria pasa ese porcentaje, el servidor
  rechaza sus montajes scratch nuevos, y el sitio que queda es para las
  cintas que ya estan montadas y para las que un trabajo pide por su nombre,
  que nunca se rechazan por esto.  El trabajo que pide una scratch acaba
  como cuando la libreria no puede dar ninguna: en una de RMM, la STC prueba
  otras y el montaje falla (`ETAP593W UNIT dddd MOUNT vvvvvv REFUSED ST=1
  LIBRARY ...: ITS DISK IS TOO FULL` por cada una, y `ETAP213E`), y los
  volumenes siguen SCRATCH en RMM; en una stand-alone, `ETAP524W` y
  `ETAP213E`.  Mejor uno nuevo que no empieza que todos los que escriben
  cortados por un disco lleno.  Se quita solo, un punto por debajo del
  porcentaje; la STC no vuelve a probar un volumen rechazado hasta diez
  minutos despues.  Cada cambio deja una linea en el log
  (`ETAPE ERROR: LIBRARY ... TAKES NO NEW SCRATCH MOUNTS: ITS DISK IS AT 97.0 %
  (refuse_scratch_percent 97)`), y mientras dura es la alerta
  `scratch.refused` (8.3), la metrica `etape_library_scratch_refused` y
  `refusing_scratch` en `disk` de la API.  El porcentaje que ya esta pasado al
  arrancar vale desde la primera lectura.
- **Una escritura que no cabe.**  Antes de copiar una cinta para anadirle
  datos o cambiarlos, el servidor mira si hay sitio para la copia, para lo
  que falta por escribir de las demas copias del mismo disco y para un
  margen (la octava parte de la copia, 256 MB como mucho).  Si no lo hay, o
  si el disco se llena a mitad de la copia, rechaza la escritura, borra lo
  copiado y lo dice en el log (`ETAPE ERROR: VOLUME ET9038 IS NOT WRITTEN: IT
  NEEDS A COPY OF n BYTES, AND ITS DISK HAS n FREE: THE VOLUME IS AS IT
  WAS`).  El trabajo acaba con un error de escritura; la cinta queda como
  estaba, libre, y no se retiene.  Hacer sitio y repetir el trabajo.  Si el
  mismo montaje ya habia escrito algo sin confirmar, la copia no se rechaza
  por el margen, se intenta: rechazarla perderia lo escrito igual que un disco
  lleno.  Si el disco se llena, se borra lo copiado y el volumen se retiene,
  como con cualquier escritura cortada (6.5).

#### 4.3.2 La carpeta en otra maquina (NAS)

La carpeta de una libreria puede estar en un disco local o en una carpeta de
red (SMB o NFS).  En la configuracion de una libreria de red va siempre
`"storage": "network"` (una ruta `\\maquina\recurso` de Windows cuenta como de
red sin el).  Con el:

- Un NAS sin montar nunca parece una libreria vacia: el servidor no toma por ella
  un disco local.
- Si su carpeta falta al arrancar, el servidor sirve las demas librerias y abre esa
  cuando vuelve (abajo, "Si la carpeta falta al arrancar").  Sin el, el servidor no
  arranca.

**La primera libreria, en un disco local** (la primera de la configuracion), y el
fichero de configuracion tambien.  Tiene los usuarios, el token, la auditoria y la
identidad del servidor: sin ella no se sirve ninguna.

La web y la API miran la carpeta de una libreria nueva antes de aceptarla: montarla
antes.  Hasta que el servidor la sirve, tampoco le anaden volumenes si en ella no esta
`etape-state` (503): el NAS no tiene su disco.

En una carpeta de red el servidor hace esto de mas:

- Lo que escribe un trabajo se fuerza al servidor de ficheros, se vuelve a leer
  de el y se compara, cada 8 MB (menos por cinta con mas de 64 montadas) y
  siempre que z/OS ordena sincronizar.  Si no es lo que se escribio, el trabajo
  acaba con error en vez de darlo por bueno.  En NFS, y donde no se puede leer
  sin pasar por la cache, se fuerza cada escritura.  Se paga en velocidad:
  medirla antes.
- El servidor necesita, en el nivel superior del fichero (4.2), `"sync": {"append": true, "write_through": true}`, que es
  lo que pone el instalador.  Sin eso, cada sincronizacion escribe la cinta
  entera y la vuelve a leer, y el arranque lo avisa.
- Un volumen que quedo montado cuando el servidor cayo se lee entero antes de
  darlo por bueno.
- Antes de servirla prueba la carpeta en `etape-state` (crear, anexar, renombrar), y
  no la sirve si algo falla.
- En Linux no la sirve si esta montada con opciones que pueden perder datos o
  cerrojos sin avisar, y las nombra: `soft`, `softerr`, `nolock`,
  `nocto` y `local_lock` en NFS; `nobrl`, `nostrictsync` y `cache=loose` en SMB.
- Una lectura que se corta con la conexion se repite, hasta 30 segundos, y el
  trabajo no lo nota (en el log, `a read that its folder cut was made again`).  Si
  la carpeta no vuelve en ese tiempo, la peticion falla y la cinta no se da por
  danada.
- Mientras la carpeta no contesta, el servidor no sabe que hay en ella, y no toma
  ese silencio por una carpeta vacia: un montaje se rechaza de momento y el volumen
  queda como estaba.  Con copias en la nube, el estado de la libreria pasa a
  `failing`, y el sitio de cada cinta que se ve es el de antes del corte (4.3.3).
- En NFS 4, un corte de segundos puede dejar sin candado el fichero que se esta
  escribiendo.  Lo que se escribia se escribe otra vez y el trabajo no lo nota (en
  el log, `the file server took its lock back`).

**Un solo servidor por carpeta.**  El candado de la carpeta lo guarda el servidor
de ficheros, y se pierde si este se reinicia o si la red falta mucho tiempo.  El
servidor lo mira cada 5 segundos y lo toma otra vez (`the folder lock was lost with
the connection and is taken again`).  Ademas, cada arranque deja su nombre en
`etape-state`:

- Un servidor que encuentra ahi el de otra maquina que no acabo bien espera 12
  segundos antes de escribir nada.
- Un servidor que ve que otro ha tomado su carpeta no escribe nada mas y acaba con
  codigo 2: `ANOTHER SERVER HAS TAKEN carpeta`.  Si su carpeta no le contesta, lo
  ve cuando vuelve a contestar, y antes de escribir nada mas.  Un nodo de alta
  disponibilidad (4.4) deja tambien su nombre, y un servidor sin `"ha"` lo ve igual.
- Lo que ya habia entregado al sistema antes de ese silencio: en NFS 4 el sistema lo
  descarta; en SMB puede llegar todavia a la carpeta, que ya es del otro.

No arrancar nunca un segundo servidor sobre la misma carpeta, ni para probar: si el
primero ha perdido el candado en ese momento, el segundo ocupa su sitio.  Para dos
maquinas que se releven, `"ha"` (4.4).

**`ANOTHER SERVER HOLDS`**, en un arranque rechazado o como motivo de una libreria que
falta, dice de quien es la carpeta.  Tras un corte de la red, el servidor de ficheros
puede guardar un rato el candado de la conexion que se corto, aunque su servidor ya no
exista: en NFS 4, 90 segundos; en SMB, entre 11 y 27 minutos en nuestras pruebas, y
puede llegar a 2 horas.  Si aquel servidor acabo en orden, el arranque lo sabe y
sirve.  Si no, comprobar que ya no corre y arrancar mas tarde, o reiniciar el servicio
de ficheros del NAS, que lo suelta.

**La base de usuarios** puede estar en esa carpeta.  En SMB desde Linux el servidor
guarda a su lado un fichero pequeno, `etape-users.db.lock`, que no hay que borrar.
Usar `etape_users.py` en la maquina del servidor.

**En Linux, el montaje.**  Es una linea de `/etc/fstab`: la primera de estas es
para SMB (paquete `cifs-utils`) y la segunda, para NFS (`nfs-common` o
`nfs-utils`).

```
//nas.example/tapes     /mnt/tapes  cifs  vers=3.1.1,hard,uid=etape,gid=etape,file_mode=0600,dir_mode=0700,credentials=/etc/etape-nas.cred,_netdev,nofail  0  0
nas.example:/vol/tapes  /mnt/tapes  nfs   nfsvers=4.2,hard,_netdev,nofail  0  0
```

- `hard`: un trabajo espera a la carpeta lo que haga falta.  Sin el, SMB da un
  error al cabo de un rato.
- `uid`, `gid`, `file_mode` y `dir_mode`, en SMB: los ficheros son del usuario del
  servidor, y solo el los puede leer.  Ahi los permisos los decide el montaje, no
  el servidor: sin estas opciones, otros usuarios de la maquina pueden leer el
  token de la API y la base de usuarios, y el servidor lo avisa una vez en cada
  arranque (`can be read by others than its owner`).  En NFS el NAS dice de quien
  son: alli la carpeta tiene que ser de los numeros que da `id etape`.
- En NFS, root no suele tener derechos en la carpeta (`root_squash`, que es lo normal
  y se puede dejar): mirar en ella y ejecutar las herramientas con `sudo -u etape`.
  Si no, dicen `cannot be opened by this user: run this as the account of the server`.
- En NFS, si esta maquina llega al NAS a traves de otra (NAT, como una maquina virtual
  o un contenedor), la exportacion necesita ademas `insecure`: sin ella el montaje se
  rechaza.
- `/etc/etape-nas.cred`: `username=` y `password=`, cada uno en su linea (y
  `domain=`, si lo hay).  Es de root, con modo 0600.
- `_netdev` y `nofail`: la carpeta se monta despues de la red, y la maquina
  arranca aunque el NAS no conteste.
- No poner `x-systemd.automount`: no esta probado con ETAPE, y la unidad de abajo,
  que repite el montaje, necesita uno normal.  Una carpeta asi que no se ha podido
  montar cuenta como sin montar (`NOTHING IS MOUNTED ON ...`).
- El nucleo, en SMB: 6.17 o posterior, o el de una distribucion que lleve el
  arreglo de septiembre de 2025 para renombrar un fichero sobre otro (`smb:
  client: fix data loss due to broken rename(2)`).  Sin el, un fichero que se
  sustituye mientras algo lo lee se puede perder, y asi sustituye el servidor sus
  ficheros de estado.  En diciembre de 2026 las ramas 6.6 y 6.12 no lo tenian.
  `uname -r` da la version; la lista de cambios del paquete del nucleo dice lo que
  lleva.

Despues, `sudo systemctl daemon-reload` y `sudo mount /mnt/tapes`.

**La carpeta de cada libreria**, dentro de la de red, lleva otra, `etape-state`:

```
sudo -u etape mkdir -p /mnt/tapes/LIB3490/etape-state
```

En la configuracion, `"tape_directory": "/mnt/tapes/LIB3490"` y `"storage":
"network"`.  `etape-state` es donde el servidor guarda lo suyo, y lo que le dice que
esa carpeta es la de la libreria y no la de un NAS que aun no ha montado su disco:
sin ella no la abre.  Una libreria que ya funcionaba la tiene, y en una nueva la
crean tambien la web, la API y el instalador.

**En Linux, una unidad aparte repite el montaje.**  El NAS puede volver mas tarde que
esta maquina (tras un corte de corriente, por ejemplo), y un montaje que falla no
se repite solo.  Escribir esto en `/etc/systemd/system/etape-mount.service`:

```
[Unit]
Description=ETAPE: monta /mnt/tapes, las veces que haga falta
Wants=network-online.target
After=network-online.target

[Service]
ExecStart=/bin/sh -c 'until systemctl start /mnt/tapes; do sleep 15; done'

[Install]
WantedBy=multi-user.target
```

Y con `sudo systemctl edit etape-server`, estas lineas para el servidor.
`mnt-tapes.mount` es el montaje de `/mnt/tapes`; para otra carpeta, el nombre lo da
`systemd-escape -p --suffix=mount CARPETA`.  Si la carpeta tiene un guion, ese nombre
lleva `\x2d`: escribirlo igual en `After=`.

```
[Unit]
After=mnt-tapes.mount

[Service]
ReadWritePaths=-/mnt/tapes
```

Despues, `sudo systemctl daemon-reload` y `sudo systemctl enable --now etape-mount`.

- El servidor no espera al NAS: arranca cuando acaba el intento de montaje que haya en
  marcha, bien o mal (systemd lo corta a los 90 segundos, si no se le ha dicho otra
  cosa), y sirve las demas librerias.  `journalctl -u 'mnt-tapes.mount'` dice por que no
  se monta.  `systemctl stop etape-mount` deja de intentarlo.
- El guion de `ReadWritePaths=` deja arrancar el servicio aunque la carpeta no exista.
- Al apagar la maquina, el servidor para antes de que se desmonte la carpeta.
- No poner esta carpeta en `RequiresMountsFor=` de la unidad, que es para los
  discos de esta maquina: sin el NAS el servicio no arrancaria, y nada lo volveria
  a intentar.
- **Lo que no esta probado todavia con ETAPE:** que el servicio vea una carpeta que se
  monta despues de arrancar el (systemd dice que si), y arrancarlo con la carpeta
  montada y el NAS sin contestar.  Si `findmnt /mnt/tapes` la da montada y un minuto
  despues la libreria sigue sin servicio, reiniciar el servidor cuando ningun trabajo
  escriba.

**Un servicio con las lineas de una version anterior** (`ExecStartPre=+/bin/sh -c
'until systemctl start ...'` y `TimeoutStartSec=infinity`) no sirve ninguna libreria
hasta que vuelve el NAS.  Crear la unidad de arriba y, con `sudo systemctl edit
etape-server`, borrar esas dos lineas y poner el guion en `ReadWritePaths=`.

**Si el fichero de configuracion esta en la carpeta de red** (toda la carpeta de datos
alli), el servidor si tiene que esperarla: sin ese fichero acaba con codigo 2 y el
servicio no se reintenta.  Entonces la unidad aparte no hace falta, y a las lineas del
servidor se anaden estas dos.  Quitar ademas esa carpeta de `RequiresMountsFor=` con
`sudo systemctl edit --full etape-server` (el instalador no la pone).

```
[Service]
ExecStartPre=+/bin/sh -c 'until systemctl start /mnt/tapes; do sleep 15; done'
TimeoutStartSec=infinity
```

En un contenedor: `INSTALL.md`, 5.2.

**Antes de usarla**, con la carpeta vacia o con cintas (la primera solo toca una
carpeta propia, que borra al acabar; las otras dos dejan
`etape-storage-crash.dat` en la carpeta: borrarlo, y tambien el diario, al
terminar y antes de repetirlas.  `diario.txt` va en un disco de esta maquina,
nunca en la carpeta que se prueba; se hace primero, y si no se puede, no queda nada
en la carpeta):

```
python tools/etape_storage.py CARPETA
python tools/etape_storage.py CARPETA --crash-write diario.txt
python tools/etape_storage.py CARPETA --crash-verify diario.txt
```

La primera dice si sirve, a que velocidad escribe y cuanto tarda cada
escritura.  Las otras dos comprueban que el servidor de ficheros no confirma
datos que no ha guardado: con la segunda en marcha se reinicia el servidor de
ficheros, y la tercera busca lo que falte.  Si falta algo, no usarla para
cintas.  La segunda acaba sola al llegar a `--max-mb` (10240 MB): si lo dice y aun no
se habia reiniciado el servidor de ficheros, no se ha probado nada; borrar los dos
ficheros y repetir con mas.  En el servidor de ficheros: un recurso SMB tiene que cumplir cada orden
de escribir en el disco (la opcion suele llamarse `strict sync`), y una
exportacion NFS tiene que ser `sync`, nunca `async`.  Un corte de corriente del
servidor de ficheros no se puede probar desde aqui: hace falta que su cache lo
aguante.

Si la carpeta deja de contestar, sus unidades esperan y las de las demas
librerias siguen:

- Si vuelve antes de un minuto, los trabajos siguen y no notan mas que la espera.
- Un trabajo que **escribe** acaba pasado ese minuto con un error de E/S, y su
  volumen queda retenido (6.5): lo que habia desde la ultima sincronizacion no
  se puede dar por bueno.  En SMB, un corte de la conexion con el servidor de
  ficheros lo acaba antes; en NFS el trabajo sigue si la conexion vuelve.
- Un trabajo que **lee** espera lo que haga falta (`ETAP310W`, 9.2) y sigue solo
  cuando la carpeta vuelve (`ETAP311I`): probado con una carpeta que falto siete
  minutos.
- Un trabajo que **pide una cinta** espera entre medio minuto y minuto y medio:
  si la carpeta vuelve antes, sigue; si no, acaba con S413 (`ETAP460I`,
  `ETAP052E`) y se puede repetir cuando conteste.  La unidad queda libre.
- Una cinta que estaba montada cuando su carpeta fallo se lee entera antes de
  volver a montarla (minutos, si es de muchos GB).  El servidor lo hace solo; un
  trabajo que la pide mientras tanto espera lo que haga falta, y la consola lo
  dice con `ETAP633I` y `ETAP634I`, los mismos mensajes de una cinta que viene de
  la nube.  Se puede cancelar igual que alli (4.3.3).
- Si lo que pide es una cinta **scratch** de una libreria stand-alone, el montaje
  espera unos 30 segundos y falla (`ETAP524W`, `ETAP213E`).  Los montajes scratch
  de las demas librerias siguen.

**Si la carpeta falta al arrancar** el servidor, las demas librerias se sirven igual.
Una que no contesta retrasa el arranque unos 25 segundos; una que contesta pero no
avanza (un NAS con los discos parados), 2 minutos.  El servidor prueba otra vez la que
falta cada 15 segundos, o con mas pausa si el ultimo intento trabajo mucho rato en la
carpeta (10 minutos como mucho), y la pone en servicio cuando su carpeta vuelve: no hay
que reiniciar nada ni tocar z/OS.  Si faltan varias, la que vuelve puede esperar a que
se pruebe otra.  Lo dicen:

- el log, `LIBRARY LIB3490 IS NOT IN SERVICE: motivo`, y cada 10 minutos mientras
  siga asi; al volver, `LIBRARY LIB3490 IS IN SERVICE: IT WAS MISSING FOR ...`;
- la web, en Resumen y en la pagina de la libreria; `GET /api/v1/libraries`, en
  `state` y `missing`; y `GET /api/v1/status`, en `libraries_missing`;
- la alerta `library.missing` (8.3) y la metrica `etape_library_open` (8.2).

El motivo es uno de estos cinco:

| Motivo | Que pasa | Que hacer |
|---|---|---|
| `unreached` | Su carpeta no contesta, no existe o no deja entrar. | Mirar el NAS, la red, la ruta y el permiso de la cuenta del servicio en el recurso. |
| `not_mounted` | La carpeta esta en un disco de esta maquina: el recurso de red no esta montado en ella. | Montarlo.  Si ya lo esta y el motivo sigue un minuto despues, reiniciar el servidor: un contenedor no ve lo que se monta en la maquina despues de arrancar el (`INSTALL.md`, 5.2). |
| `empty` | La carpeta contesta, pero no tiene `etape-state`: un NAS que aun no ha montado su disco, u otra carpeta. | Si la libreria tenia cintas, **no crear nada en ella**: esperar al NAS, o corregir la ruta.  Solo si es nueva, crear `etape-state`, como arriba. |
| `held` | La tiene otro servidor, o uno de otra maquina que acabo sin soltarla, o un nodo de alta disponibilidad (abajo). | Parar el otro: este la toma cuando la suelta.  Si alli ya no corre ninguno, reiniciar este (2.3) cuando el servidor de ficheros haya soltado el candado del otro, no antes (los tiempos, arriba, en `ANOTHER SERVER HOLDS`): la toma al arrancar.  Si despues sigue `held`, reiniciarlo mas tarde.  Si la tiene que servir el otro, quitarla del fichero de configuracion de este. |
| `failed` | Contesta, pero no se pudo abrir: las opciones del montaje, sin permiso para escribir, un fichero que no se puede leer; o lleva 2 minutos sin avanzar (`HAS NOT MOVED ON`). | El log dice que.  Corregirlo; el servidor la prueba otra vez solo.  Si no avanza, mirar los discos del NAS.  Con un fichero que falla siempre igual y del que puede prescindir, entra al tercer intento: el log dice cual y, si le falta algo, tambien la alerta `library.partial` (8.3).  Si es el candado de una conexion que perdio este mismo servidor (`OWN LOST CONNECTION`), esperar: entra cuando el NAS lo suelta. |

**Si el servidor se reinicia mientras falta una libreria de RMM**, lanzar `SCRDELTA`
cuando vuelva, o `SCRFULL` si falto mas de tres dias en total, aunque el log no lo pida
(6.2): cuenta los avisos de scratch, y el tiempo que falta, desde ese arranque.

**Las librerias de un almacen con `ha` (4.4) no van nunca en un servidor sin el.**  Si
un nodo las sirve, este acaba al arrancar con codigo 75 (`A NODE HOLDS THE LEASE OF THIS
STORE`).  Si lo ve mas tarde, al volver una carpeta, no toma ninguna de las que le
faltan, tampoco las de otros almacenes, hasta que arranque otra vez: quitar antes esas
librerias de su configuracion.  Solo la primera libreria del almacen dice que hay un
nodo: si es la que no contesta, este servidor puede abrir las otras, y los dos
escribirian las mismas cintas.  Si el nodo acabo sin soltar el almacen, un arranque
normal lo avisa en el log y las toma; una que vuelve mas tarde, o en un arranque que
espero a la primera, no se toma, ni las demas que vuelvan (`A NODE HAD THE LEASE OF THIS
STORE`): si ese nodo ya no corre, reiniciar este servidor.

Mientras falta, en z/OS:

- El ACTIVATE va como siempre, y sus unidades quedan en linea.
- Un trabajo que pide una cinta suya **espera**, sin limite, como con una libreria
  apagada: `ETAP633I` y, cada cinco minutos, `ETAP634I`.  La consola no dice por que;
  el log del servidor, si.  Al volver la libreria, el montaje se hace solo.  El
  trabajo se puede cancelar, y la unidad queda libre; tambien con
  `F ETAPESRV,FAIL,UNIT=dddd` (si contesta `ETAP320W`, repetirlo).  Un paso que no
  abre la cinta (`IEFBR14`) no espera tanto (4.3.3).
- Un trabajo que **leia** una cinta suya cuando el servidor se reinicio espera igual
  (`ETAP310W`, 9.2) y sigue al volver (`ETAP311I`).  Uno que escribia acaba con error,
  como en todo reinicio (9.3).
- Un trabajo que pide una cinta **scratch** suya no espera: el montaje falla
  (`ETAP213E`; antes, `ETAP593W` por cada cinta que se prueba, o `ETAP524W` en una
  libreria stand-alone).  RMM no cambia.  Repetirlo cuando la libreria este en
  servicio.  En una libreria de RMM, las cintas que se probaron (hasta cuatro en cada
  montaje) no se ofrecen otra vez en 10 minutos: si no hay otras, el montaje falla con
  `ETAP467I` y `ETAP553E` aunque RMM tenga scratch.  Repetirlo pasado ese tiempo.
- Una cinta suya que RMM devuelve a scratch sigue PRIVATE en el servidor.  Al abrir la
  libreria, o al parar el servidor si aun falta, el log dice cuantas fueron y que
  trabajo lanzar (`SCRDELTA` o `SCRFULL`: 6.2).

En la web y la API, lo que se pida de ella o de una cinta suya se rechaza con 503 y el
motivo.  Sus volumenes retenidos no salen ni se cuentan (`GET /api/v1/retained` la
nombra en `libraries_missing`), ni sus cintas en la pagina Nube: no se sabe de ellos
hasta que vuelve.

**Si la que falta es la primera**, el servidor la espera hasta 5 minutos, sin
escuchar a z/OS ni a la web, y acaba con codigo 1; systemd, Docker o la tarea de
Windows lo arrancan otra vez, y sigue esperando.  Si al volver la tiene otro servidor, no
se la quita: espera un minuto al menos a que la suelte, y acaba igual.  Mientras, no se
sirve ninguna: por eso va en un disco local.  Con `ha` (4.4) tienen que estar todas las
carpetas, como siempre: sin una, el servidor no arranca.

Un trabajo que anade a una cinta (`DISP=MOD`) hace que el servidor copie antes lo
que ya tenia: con una carpeta lenta y una cinta de varios GB tarda minutos.  z/OS
abandona una peticion que pasa 60 s sin ninguna respuesta, y por eso el servidor
le dice que sigue mientras la copia avanza, hasta unos siete minutos (el registro
dice `goes on`).  Para cintas mayores, mejor un fichero nuevo que ampliar el
ultimo, pero no como primer uso de esa cinta tras reiniciar el servidor si leerla
entera pasa de esos siete minutos: el OPEN de un fichero nuevo espera a esa primera
lectura, y el trabajo fallaria.

La parada del servidor espera 60 s a las unidades y 45 s a
lo que sus servicios guardan al cerrar; si la carpeta sigue sin contestar, suelta
las librerias de las demas carpetas, acaba con codigo 1 y nombra lo que quedo; el
siguiente arranque comprueba sus volumenes.

**En Linux, con una cinta que se esta escribiendo, la parada no acaba sola.**  Lo
que falta por escribir espera dentro del sistema a que la carpeta conteste, y
nada acaba un proceso que espera ahi, ni `SIGKILL`.  Con una carpeta SMB que
falto siete minutos, `systemctl stop` tardo 397 s: volvio dos segundos despues que
la carpeta.  Con cintas que solo se leian tardo 102 s, con la carpeta todavia sin
contestar.  Hasta que el proceso acaba, esa carpeta sigue bloqueada, y otro
servidor que la quiera se rechaza con `ANOTHER SERVER HOLDS`.  Las librerias de las
demas carpetas quedan libres a los dos minutos, como mucho; el log dice cuales
(`LET GO: ... STILL HELD: ...`), y las puede servir otro servidor cuya configuracion
no tenga las bloqueadas.  Con menos librerias o unidades cambia tambien la
configuracion de z/OS (4.2).  Que hacer:

1. Recuperar el servidor de ficheros.  El proceso acaba en el momento.
2. `systemctl start etape-server`.  El servicio puede estar en `failed` con el
   resultado `timeout`: es la parada larga, y el arranque lo quita.  Los volumenes
   que se estaban escribiendo se comprueban y, si falta algo, quedan retenidos
   (6.5).

`umount -f` no sirve, ni en SMB ni en NFS (probado en los dos): el proceso sigue
igual.  Si el servidor de ficheros no va a volver, solo un reinicio de la maquina
acaba el proceso.  Despues, el servidor arranca sin esa libreria (si no es la primera)
y sirve las demas.

Dejar la carpeta fuera del antivirus y del indexador.  Con el servidor como
servicio de Windows, la cuenta del servicio necesita permiso en el recurso
compartido: usar la ruta `\\maquina\recurso`, no una letra de unidad.

#### 4.3.3 Un nivel de nube (S3)

El servidor puede guardar una copia de cada cinta cerrada en un almacen de
objetos compatible con S3 (el de un proveedor o uno propio) y, si se quiere,
quitar del disco las cintas que no se usan.  La cinta que z/OS lee o escribe
esta siempre en el disco de la libreria: la nube va detras.

**1. El bucket.**  Uno para ETAPE, con una clave que pueda, en ese bucket,
listar, leer, escribir y borrar objetos y crear y abortar subidas por partes.
El permiso de listar hace falta: sin el, el almacen contesta lo mismo a un
objeto que falta que a uno prohibido.  Si el bucket guarda versiones, la clave
debe poder leer tambien las versiones de los objetos (en AWS,
`s3:GetObjectVersion`): el servidor pide cada copia por su version, y sin ese
permiso ninguna se da por buena.  Clases admitidas: `STANDARD`,
`STANDARD_IA`, `ONEZONE_IA`, `INTELLIGENT_TIERING` y `GLACIER_IR`; las de
archivo, con horas de espera, no.  No poner en el bucket reglas que borren o
archiven objetos de ETAPE.  Una si conviene: la que aborta las subidas por
partes sin terminar a los 7 dias; una copia cortada puede dejar partes que no
se ven en las listas y se pagan.  Y en un bucket que guarda versiones (en algunos
proveedores, todos), otra: la que quita, pasados los dias que se quieran, las
versiones que **no** son la ultima de su objeto.  Sin ella, lo que borra `prune` solo
queda marcado y se sigue pagando.  `probe` dice si el bucket guarda versiones.

**2. La configuracion.**  En el nivel superior del fichero:

```json
"cloud": {"endpoint": "https://s3.eu-west-1.amazonaws.com",
          "region": "eu-west-1", "bucket": "tapes",
          "credentials_file": "cloud.json"}
```

y en cada libreria que copie:

```json
"cloud": {"copy": true, "copy_after_minutes": 60}
```

| Clave de `cloud` | Valores | Por defecto | Que hace |
|---|---|---|---|
| `endpoint` | `https://maquina[:puerto]` | obligatoria | El almacen.  `http` solo a una direccion de bucle. |
| `region`, `bucket` | texto | obligatorias | Los del almacen. |
| `prefix` | texto acabado en `/` | `etape/` | Lo que va delante de cada objeto. |
| `addressing` | `path` o `virtual` | `path` | Si el bucket va en la ruta o en el nombre de la maquina. |
| `credentials_file` | fichero JSON | las variables `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` y `AWS_SESSION_TOKEN` | `access_key_id` y `secret_access_key`, y si hacen falta `session_token`, `proxy_user` y `proxy_password`.  Con permiso de lectura solo para la cuenta del servidor.  Se vuelve a leer cuando cambia, sin reiniciar. |
| `ca_file` | fichero PEM | los del sistema | Las autoridades de un almacen propio; con ella, solo se aceptan esas.  Una que firma el certificado del almacen necesita `keyUsage` (abajo).  Se vuelve a leer cuando cambia, sin reiniciar: poner la nueva junto a la de antes, en el mismo fichero, antes de cambiar el certificado del almacen. |
| `proxy` | `http://maquina:puerto` | ninguno | El proxy de salida. |
| `storage_class` | las de arriba | `STANDARD` | La clase de las imagenes. |
| `checksum` | `sha256` o `none` | `sha256` | `none` para un almacen que no guarda sumas; lo dice `probe`. |
| `mb_per_second` | 0 o mas | 0, sin limite | Lo que pueden ocupar las copias entre todas.  Traer una cinta no se limita.  Con las cintas en un NAS conviene un limite: las copias las leen por la misma red que usan los trabajos. |
| `transfers` | 1 a 16 | 2 | Copias a la vez. |

| Clave de `cloud` en una libreria | Valores | Por defecto | Que hace |
|---|---|---|---|
| `copy` | bool | true | Copia las cintas de la libreria. |
| `copy_after_minutes` | 0 a 43200 | 60 | Lo que espera desde el ultimo uso de la cinta. |
| `behind_hours` | horas, hasta 8760 y mas que `copy_after_minutes` | 24 | El aviso `behind`: una cinta cerrada lleva mas de eso sin copia. |
| `evict` | `{"start_percent", "stop_percent", "min_age_hours"}` | no esta | Con ella, cuando el disco pasa de `start_percent` (80) quita las cintas copiadas menos usadas hasta `stop_percent` (70), nunca una usada en las ultimas `min_age_hours` (24; como minimo 0.25).  Sin ella, ninguna cinta sale del disco sola. |

**Una autoridad propia** que firma el certificado del almacen necesita la extension
`keyUsage`, que `openssl` no pone por su cuenta.  Un almacen con un certificado
firmado por el mismo no la necesita: ese certificado es la `ca_file`.  Sin ella, Python 3.12 acepta la autoridad, pero
Python 3.13 y los posteriores, tambien el del contenedor, la rechazan (`CA cert
does not include key usage extension`), y no se copia nada.  Estas ordenes hacen
una autoridad y el certificado del almacen, y las aceptan todas las versiones:

```
openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=Autoridad de cintas" -addext "keyUsage=critical,keyCertSign,cRLSign" -keyout ca.key -out ca.pem
printf "subjectAltName=DNS:store.example\nauthorityKeyIdentifier=keyid\n" > store.ext
openssl req -newkey rsa:2048 -nodes -subj "/CN=store.example" -keyout store.key -out store.csr
openssl x509 -req -in store.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 825 -extfile store.ext -out store.pem
```

`ca.pem` es la `ca_file`; `store.pem` y `store.key` van en el almacen.  Para una
direccion en vez de un nombre, `subjectAltName=IP:192.0.2.20`.

**3. Probarlo** antes de arrancar, con el fichero ya puesto:

```
python tools/etape_cloud.py --config FICHERO probe
```

Escribe y borra objetos pequenos bajo `probe/`, con las mismas peticiones que
hace el servidor.  Dice si el almacen sirve, que permiso le falta a la clave y
que `checksum` poner.  Si acaba con `DO NOT USE IT`, no seguir.  Reiniciar
despues el servidor (2.3).  En todas las ordenes de esta herramienta,
`--config FICHERO`, la configuracion del servidor, va antes de la orden; sin
ella, la herramienta toma el fichero que diga la variable `ETAPE_CONFIG`.

**Que se copia.**  Las cintas escritas, cerradas y con su diario en orden.  No
las scratch, las retenidas ni las que estan en blanco.  Cada copia se comprueba
con la huella del diario antes de darla por buena.  `GET /api/v1/cloud` y la
pagina "Nube" de la web dicen como va cada libreria: `ok`, `behind` o `failing`,
con el ultimo error.  Una libreria que no copia (`"copy": false`, o sin
`cloud` y con cintas todavia alli) esta siempre en `off`: se ve su ultimo error,
pero no escribe la linea `CLOUD FAILING`.  Un fallo de la nube nunca para una cinta que esta en el
disco.  El primer dia, una libreria con cintas de antes puede salir `behind`:
cuenta desde el cierre de cada cinta; vuelve a `ok` cuando estan copiadas.
**Parar las copias** (en la web, o `POST /api/v1/cloud/pause` y `/resume`) dura
hasta que alguien las reanude, tambien tras un reinicio; traer una cinta sigue
funcionando.

**Que se registra.**  En el log, una linea por cambio de estado de una libreria:
`ETAPE ERROR: LIBRARY LIBSA CLOUD FAILING: codigo: texto`, `ETAPE WARNING:
LIBRARY LIBSA CLOUD BEHIND: VOLSER, CLOSED SINCE hora, HAS NO COPY` y `ETAPE:
LIBRARY LIBSA CLOUD BACK TO OK`; y, del repaso diario
del bucket, `ETAPE ERROR: LIBRARY LIBSA: THE CONFIGURED STORE DOES NOT HAVE THE
ONLY IMAGE OF n TAPES: ...`, que hay que mirar en el momento.

Lo que falla en una cinta no para a las demas: el log la nombra (`ETAPE VOLSER
STAYS ON THE DISK, AND IS TRIED AGAIN IN n MINUTES: ...`), sale en la cola de la
pagina "Nube" con su error y se reintenta cada vez mas tarde, o antes si un
trabajo necesita ese sitio.  Lo mismo una cinta cuyo diario no se puede leer
(`VOLSER not looked at`, `VOLSER could not be copied`): se queda en el disco hasta
que se lea.  Lo que falla en una libreria tampoco para a las otras: si su carpeta
no contesta en dos minutos, esa libreria pasa a `failing` con el codigo
`NotLookedAt`, y vuelve sola cuando contesta.

En la salida estandar, un evento JSON por suceso:

| Evento | Cuando |
|---|---|
| `cloud_state` | Una libreria cambia de estado (`state`, `previous`, `oldest`, `error`). |
| `cloud_copied` | Una cinta tiene su copia (`volume`, `bytes`). |
| `cloud_evicted`, `cloud_not_evicted` | Una cinta sale del disco, o no ha podido (`by`, `reason`). |
| `cloud_recalled`, `cloud_recall_failed` | Una cinta ha vuelto, o no. |
| `cloud_nothing_to_evict` | El disco pasa del limite y ninguna cinta puede salir. |
| `cloud_check` | El repaso diario encuentra (o deja de encontrar) cintas cuyo unico objeto falta o esta archivado. |
| `cloud_elsewhere` | Al arrancar: cintas que solo estan en otro `endpoint` o `bucket` (`count`, `volumes`). |
| `cloud_paused`, `cloud_resumed` | Las copias se paran o se reanudan (`by`). |

**Una cinta que solo esta en la nube.**  Sale del disco por orden de un
operador ("Quitar del disco" en la web) o por `evict`.  Cuando un trabajo la
pide, el servidor la trae entera y el montaje espera: la consola lo dice con
`ETAP633I` y, cada cinco minutos, con `ETAP634I`.  El trabajo se puede cancelar
mientras espera, y la unidad queda libre; tambien con `F ETAPESRV,FAIL,UNIT=dddd`
(si contesta `ETAP320W`, repetirlo).  Para no hacerlo esperar, traerla
antes desde la web.  Si el servidor se para mientras tanto, el montaje sigue
esperando y se completa cuando vuelve; `ETAP634I` no lo distingue: si la espera se
alarga, mirar el servidor.  Con `SERVERIP2`, una parada asi suele pasar las
conexiones a la segunda direccion (`ETAP611W`).  Si no se puede traer (falta el
objeto, no hay sitio en el disco o la nube no contesta en 30 minutos), el montaje
se rechaza con la razon (`ETAP593W`) y el volumen no cambia.  Hay sitio si, con la
cinta dentro, el disco queda por debajo de `critical_percent` o con 20 GiB libres.

Un paso que pide la cinta y no la abre (`IEFBR14`) no espera tanto: z/OS se rinde
a los 90 segundos en una 3480, a los 3 minutos en una 3490E y a los 6 en una 3590
(`IEF696I`).  El paso acaba bien, ETAPE deja libre la unidad (`ETAP350W`) y la
cinta sigue viniendo: un trabajo que la espera detras la recibe al llegar.  Un
`CANCEL` no acorta esa espera: z/OS lo acepta (`IEE301I`) y no lo mira hasta que
acaba la asignacion.  Para acabarla antes, `F ETAPESRV,FAIL,UNIT=dddd`.

Una cinta no puede salir del disco hasta 15 minutos despues de su ultimo uso.
Tras un arranque del servidor, tampoco las que se usaron desde el arranque
anterior: el servidor no sabe a que hora acabo su ultima sesion.

**Una cinta scratch que solo esta en la nube** vuelve sola, si la recuperacion
(6.3) no la deja en blanco: z/OS la va a escribir.  Como ningun trabajo la
espera, no quita sitio a nadie: solo vuelve mientras el disco quede por debajo de
su aviso (`warn_percent`) y de `start_percent`, ninguna cinta sale del disco por
ella, y si un trabajo necesita ese sitio lo deja (`ITS RECALL STOPS`).  Si no
cabe, el log lo dice una vez: `NOBODY WAITS FOR IT, AND WITH IT THE USE OF THE
DISK WOULD PASS n %`.

**Una carpeta que no contesta** no para las otras librerias.  `GET /api/v1/cloud`
y la lista de volumenes dan lo ultimo que se supo de sus cintas, y `places_age`,
cuantos segundos hace (`null`: no ha contestado desde que arranco el servidor, y
las cuentas tambien son `null`); el log lo dice una vez: `where the tapes of
library LIBSA are is not known now`.  Una cinta cuyos ficheros dan error al
leerlos cuenta en `unknown` ("Sin saber ahora" en la web), no en `missing`, y
mientras dure `recall-all` se niega.  Tambien se niega si una libreria esta sin
servicio (4.3.2); las demas se pueden nombrar una a una.  Con nube o sin ella, lo
mismo hacen los ledgers de la lista de una libreria stand-alone (`ledgers_age`) y la
configuracion guardada (`GET /api/v1/config`, `age`); en `GET /api/v1/retained` los
volumenes de esa libreria salen como `LEDGER_UNREADABLE` hasta que conteste.  De
una libreria sin servicio no salen ni lo que tiene en la nube ni sus volumenes retenidos
hasta que vuelve (4.3.2).

**Si es la carpeta de la primera libreria**, que guarda tambien los usuarios, el
diario de administracion y la auditoria, las cintas de las otras librerias siguen,
y tambien `/health` y `/ready`, pero no la administracion.  Con usuarios, cualquier
otra peticion recibe 503 en unos segundos, el inicio de sesion tambien: nadie entra
sin que se le compruebe.  Sin ellos, las consultas siguen con el token, y los
cambios, `/admin-log` y `/audit` reciben 503.  No hay que reiniciar nada: todo
sigue solo cuando la carpeta contesta.  Para no perder la administracion cuando
falla el servidor de ficheros, poner la primera libreria en un disco local.  Si falta
al arrancar, el servidor no sirve ninguna (4.3.2).

**Copias viejas.**  El servidor no borra nunca un objeto.  Cuando una cinta se
escribe otra vez, su copia anterior queda en el bucket hasta que un operador la
quita:

```
python tools/etape_cloud.py --config FICHERO prune LIBRERIA                  las ensena
python tools/etape_cloud.py --config FICHERO prune LIBRERIA --yes CODIGO     borra esas
```

La primera ensena las que se pueden borrar y por que, y al final la orden que
las borra, con el codigo de esa lista.  La segunda borra solo lo que esa lista
ofrecio: lo que se hizo viejo despues se queda, y lo que ya no se puede borrar,
tambien.  Solo vale el codigo de la ultima lista.  Para unos volumenes solo:
`prune LIBRERIA VOLSER VOLSER-VOLSER`.

Leer la lista antes de borrar.  Una copia que aqui es vieja puede ser la unica
imagen de esa cinta en otro servidor que trabaja con una copia de esta carpeta
(una prueba, una maquina clonada), y eso no siempre se ve desde aqui.  La ultima
copia que el bucket tiene de un volumen (`IT IS THE LAST COPY`) solo se ofrece
si se pide la lista de ese volumen, o de un rango que lo tenga.

Si en el bucket hay copias de otro servidor, `prune` no borra nada
(`NOTHING IS DELETED`).  Las copias que esta carpeta no conoce salen al principio
(`not known here`), con su volumen, su hora y quien las hizo: `MAQUINA:CARPETA`.
Con `--host MAQUINA` o `--host MAQUINA:CARPETA` se le dice que tambien son de
este servidor.  Hace falta si la maquina o la carpeta cambiaron de nombre (se da
el de antes), si la carpeta volvio de una copia de seguridad o si se corto una
copia de este servidor (se da el de ahora).  Antes de usarla, comprobar que el
otro servidor ya no existe o no necesita esas copias.

Para que nadie las borre antes de un plazo, Object Lock con la retencion por
defecto del bucket.

**Comprobar las copias:** `verify` pregunta por cada una; `verify --read` las
lee enteras (y el proveedor cobra esa salida).

**Perder el disco de una libreria.**  Con el servidor parado, desde el fichero
de configuracion y una carpeta vacia:

```
python tools/etape_cloud.py --config FICHERO rebuild LIBRERIA --into CARPETA          ensena que copias usaria
python tools/etape_cloud.py --config FICHERO rebuild LIBRERIA --into CARPETA --yes    las usa
```

La carpeta nueva tiene que ser ya de la cuenta del servidor (con el servicio de
Linux, `chown etape:etape CARPETA`).  Ejecutados como root, `rebuild` y `prune` dan
lo que hacen al dueno de la carpeta; si es de root, `rebuild` lo avisa.

En una carpeta vacia, la primera no escribe nada: dice de cada volumen que copia
usaria, de que hora y que maquina y carpeta la hicieron.  Si la carpeta guarda
todavia el estado de la copia de un volumen y es la misma copia (un diario danado,
un bucket copiado a otro almacen), lo rehace en el momento, sin `--yes`.  Mirarlo antes de poner `--yes`: si una
copia de esta carpeta se uso en otro sitio, la ultima copia de una cinta puede
ser la suya.  Con `--host MAQUINA:CARPETA` se usan solo las de ese servidor, y
con `--copy GENERACION`, para un volumen, una anterior.

Con `--yes` rehace el diario de cada volumen con su copia mas nueva y dice de que
hora es: **lo escrito despues de esa hora se ha perdido**.  Las imagenes llegan
al montarlas, o en el momento con `--images`.  Lista los volumenes sin copia.
Si se perdio la carpeta de la primera libreria, el servidor tiene una identidad
nueva y z/OS lo rechaza hasta el siguiente ACTIVATE.  Un volumen solo:
`rebuild LIBRERIA VOLSER --into CARPETA`.

Si dice `THE BUCKET HAS A LATER IMAGE`, la ultima copia de esa cinta se corto
justo antes de acabar: su imagen esta entera en el bucket, pero sin lo que la
identifica, y `rebuild` no la usa.  Para usarla, antes de `--yes`, bajar ese
objeto con la herramienta del almacen y dejarlo en la carpeta como
`VOLSER.aws`: `rebuild` no toca ese volumen y el servidor lo monta.  Esa imagen
no dice que servidor la subio: si hubo una prueba o una maquina clonada, puede
ser la suya.

**Una carpeta restaurada para una prueba, o una maquina clonada,** lleva la misma
identidad y escribe sus copias en el mismo sitio, entre las de produccion.
Ponerle otro `prefix` en `cloud` antes de arrancar su servidor.  `"copy": false`
no basta: sus `prune` y `rebuild` verian las copias de produccion como propias.
Con el mismo nombre de maquina y la misma carpeta, no siempre se puede
distinguir a los dos servidores.  En Docker, darle tambien otro `--hostname`.

**Un volumen con el diario danado y una copia en la nube** no se sustituye: el
servidor contesta `COPY IN THE CLOUD: REBUILD VOLSER`.  Con el servidor parado,
apartar (no borrar) su imagen `VOLSER.aws`, si esta, y su diario
`etape-state/.VOLSER.etape-ledger`, y rehacer ese volumen: vuelve como en su
ultima copia.  Lo mismo recupera uno que se quedo `MOUNTED`, `DIRTY` o
`RECOVERY` y cuya imagen se dano, si su copia es su ultimo fichero confirmado:
el servidor lo dice al rechazar la orden (6.5).

**Cambiar de `endpoint` o de `bucket`.**  Cada cinta recuerda en que almacen esta
su copia.  Las que estan en el disco se copian otra vez al nuevo; las que solo
estan en el de antes no se pueden montar, y el servidor lo dice al arrancar:
`ETAPE ERROR: LIBRARY LIBSA: THE ONLY IMAGE OF n TAPES IS IN ANOTHER ENDPOINT OR
BUCKET...`, con la libreria en `failing` (`OnlyElsewhere`).  Antes de cambiarlo,
todas las cintas al disco con `recall-all`.  O copiar el bucket entero al nuevo
y, con el servidor parado y la configuracion ya cambiada, `rebuild LIBRERIA
--into` la propia carpeta de la libreria.  Las versiones de los objetos pueden ser
otras en el bucket nuevo: no importa, porque cada imagen se compara con su huella
antes de usarla.  Si ya se cambio, volver a poner el de
antes las recupera.

**Quitar la nube, o volver a la 0.1.3 o a una anterior.**  Primero todas
las cintas al disco; sin eso, las que solo estan en la nube no se pueden montar:

```
python tools/etape_cloud.py --config FICHERO recall-all
```

Cuando diga que todas estan en el disco, quitar `cloud` y reiniciar.  La 0.1.3 y
las anteriores no conocen las claves `cloud` y `storage` (las del servidor y las
de cada libreria) y no arrancan con ellas: antes de volver a una de ellas, quitar
las dos.

### 4.4 Alta disponibilidad: la toma del relevo y `fence_command`

Con `"ha"` en la configuracion el servidor corre como hijo de un nodo
(`per_drive_node.py run`); el nodo que tiene el lease sirve
y el otro espera.  Un nodo que muere entero (la maquina apagada o colgada)
deja su epoca sin liberar y nadie la toma solo: la toma el operador, en el
nodo en espera.

```
python per_drive_node.py takeover CONFIG --ha-port P --confirm-down NODEA [--powered-off] [--operator NOMBRE]
```

(como `status`, `drain`, `release` y `resume`, se da en la maquina de ese nodo:
`--host` solo toma una direccion del loopback, 7.4.2)

o `POST /api/v1/ha/takeover {"confirm_down": "NODEA", "powered_off": false,
"operator": "..."}` en la API de HA del nodo (solo el token).  Siete
comprobaciones por orden; la primera que falla es la respuesta y no se
cambia nada:

1. el nodo esta en espera (sin servidor, sin rearranque pendiente, fuera de
   mantenimiento);
2. la epoca mas nueva es del nodo nombrado y no esta liberada;
3. su contador no avanza en 2H + 1 s de lecturas sin buffer (**sin forzar**:
   con el contador avanzando no hay toma, diga lo que diga el operador);
4. la puerta del dueno no contesta en la linea de puertas que es dueno, ni
   que arranca su servidor (**sin forzar**); si contesta que lo rearranca
   (`RESTARTING`: su supervisor vive, su servidor no), niega solo mientras
   el silencio visto por este nodo es menor que T_take + 10 s (85 s por
   defecto) y el operador no dice `--powered-off` ni una `fence_command`
   acaba con 0 (se ejecuta entonces aqui, una sola vez): `HOLDER a IS
   RESTARTING (SILENT s S) - WAIT n S MORE OR STOP ITS NODE`.  Un nodo que
   perdio el camino al almacen (un cable, la sesion SMB) con su maquina y
   la linea de puertas bien contesta asi para siempre: su rearranque espera
   leer el lease.  Pasado ese tiempo la toma sigue sin declarar nada; antes,
   se para ese nodo (su proceso `per_drive_node.py run`, con Ctrl+C o su
   servicio, en su maquina: su puerta ya no contesta) o la `fence_command`
   le quita el acceso; `--powered-off` tambien vale, pero es la palabra del
   operador sobre un nodo que acaba de contestar.  Si su almacen vuelve
   despues de la toma, su supervisor lee la epoca nueva y queda en espera;
5. el silencio visto por este nodo llega a T_take (75 s por defecto), o el
   operador dice `--powered-off`, o la `fence_command` acabo con 0 (en
   Linux, con el almacen en una carpeta de red, el silencio no basta: ver mas
   abajo);
6. la `fence_command`, si la hay, acaba con 0 en 30 s (si no: `FENCE
   COMMAND FAILED RC=n`; con `--powered-off` sigue, con un aviso);
7. la calificacion del eco de las lecturas del lease: solo un aviso.

Aceptada, el nodo arranca su servidor con la epoca siguiente (`from.how`
`operator`, el operador, `powered_off`, `fenced` y el silencio en el
registro) y dice `ETAPE HA: NODE b TAKES OVER EPOCH n FROM a (OPERATOR o,
SILENT s S|POWERED OFF|FENCED)`; el servidor nuevo relee todo del disco,
lee entero cada volumen que quedo MOUNTED, retiene los DIRTY y dice `ETAPE
HA: NODE b SERVES EPOCH n (m VOLUMES OF EPOCH n-1 VERIFIED, k RETAINED)`
(k: todos los retenidos al arrancar).  Las dos lineas van al diario de
administracion (`ha.takeover`).  Los escritores que estaban en vuelo en el
nodo muerto acaban con error de E/S (sin repeticion) y su volumen queda retenido;
los lectores vuelven solos.  `--powered-off` es una declaracion del
operador: si la maquina solo estaba congelada y vuelve, su servidor cae al
primer intento de escribir o al siguiente latido (salida 76, nada
escrito), salvo una escritura que ya habia pasado su comprobacion antes de
congelarse.

**En Linux, con el almacen en una carpeta de red montada con `hard`, configurar
una `fence_command`.**  El silencio del nodo viejo, por largo que sea, no basta
ahi.  Si solo perdio el camino al NAS, su sistema guarda lo que le faltaba por
escribir y puede mandarlo cuando el camino vuelve, minutos u horas despues,
tambien a una cinta que este nodo ha vuelto a escribir desde entonces: esa cinta
quedaria danada.  Acabar el servidor en aquella maquina no lo evita.  La
`fence_command` tiene que quitarle el acceso en el NAS o apagar la maquina.  Sin
ella, `--powered-off` solo si la maquina esta apagada de verdad.  La toma no lo
comprueba.

Las metricas y las alertas con dos nodos: 8.2 y 8.3.

**Los certificados de los nodos** (`--tls-cert`, `--tls-key` y `--tls-ca` de
`per_drive_node.py run`).  Cada nodo mira sus tres ficheros cada 30 segundos y
toma los nuevos sin reiniciar: las lineas abiertas siguen y las siguientes usan
los nuevos.  Los comprueba antes, y si no valen sigue con los de antes y lo dice.
Cuando a uno le quedan 30 dias o menos, el nodo que sirve tiene la alerta
`certificate.ending` (8.3).  El que espera no tiene alertas: lo dice su log, una
vez al dia (`ETAPE WARNING: CERTIFICATE node ENDS IN n DAYS`), y
`GET /api/v1/ha` de ese nodo, en `warnings` y `certificates`.  Mirar los dos.
El de la autoridad se cambia en tres pasos, cada uno en los dos nodos antes de
empezar el siguiente:

1. La autoridad nueva, anadida al fichero de `--tls-ca`, que queda con las dos.
2. El certificado y la clave de cada nodo, firmados por la nueva.
3. La autoridad vieja, fuera del fichero.

Las dos autoridades tienen que tener nombres (Subject) distintos: con el mismo,
TLS puede probar solo la que no es, y las puertas dejan de entenderse.

**El contrato de `fence_command`** (`"ha": {"fence_command": ["programa",
"arg", ...]}`, una lista de cadenas): ETAPE no trae ningun guion.

- Lo ejecuta el nodo que toma el relevo, una vez, despues de las
  comprobaciones 1-4 (o dentro de la 4, cuando la puerta del dueno contesta
  `RESTARTING` y aun no han pasado T_take + 10 s: su 0 acaba ese veto),
  con tres argumentos mas, en este orden: el nombre del nodo viejo, la
  direccion de su puerta (`HOST:PORT`, la del registro; vacia si no la
  tiene) y su epoca.  Sin entrada; su salida va al log de errores del nodo.
- Tiene 30 s; si no acaba, se mata y cuenta como fallo.
- **Salida 0 significa "el nodo viejo ya no puede escribir en el
  almacen"**: su acceso a la carpeta compartida retirado en el NAS (la
  cuenta o la direccion de esa maquina sin permiso en el recurso), o la
  maquina apagada por su gestion (IPMI o el hipervisor).  Solo debe
  devolver 0 cuando lo ha comprobado.  Cualquier otro codigo es un fallo.
- Con ella la toma no espera T_take (comprobacion 5) y `take_seconds`
  puede ser menor que T_stop + T_io + margen (el cargador lo admite solo
  con una `fence_command`).  Con una `fence_command` que falla no hay toma
  salvo `--powered-off`.
- Debe ser idempotente: el operador puede pedir la toma otra vez.
- Ejemplo (Windows, un NAS con SMB y SSH; los nombres son del cliente):
  `"fence_command": ["powershell.exe", "-NoProfile", "-File",
  "C:\\etape\\fence.ps1"]`, y `fence.ps1` quita a la maquina `$args[0]` el
  acceso al recurso y comprueba que ya no lo tiene antes de `exit 0`.

### 4.5 Proteger la conexion con z/OS

ETP2, la conexion entre ETAPESRV y el servidor de cintas, lleva los datos de
las cintas.  Mientras no se encienda nada, va en claro y sin autenticacion: la
protege la red (**nivel 1**).  El **nivel 2**, TLS con AT-TLS de z/OS, esta
**apagado por defecto** y se enciende sistema a sistema.

#### 4.5.1 Nivel 1: la red y la lista de direcciones

**La red.**
- Que al puerto ETP2 del servidor solo lleguen las LPAR de z/OS: un segmento
  de red (o una VLAN) entre las OSA de z/OS y el servidor, y el cortafuegos
  del servidor abriendo el puerto ETP2 solo a las direcciones de z/OS (las
  ordenes de firewalld, ufw y netsh: `INSTALL.md`, 2.2; `NEXT_STEPS.txt`
  de la instalacion guiada las trae rellenas).  Con dos nodos (4.4), el
  puerto entre puertas solo al otro nodo.
- `--host` con la direccion de la interfaz que da a z/OS, no `0.0.0.0` si la
  maquina tiene otras redes.
- La API y la web en `127.0.0.1`, o por HTTPS y con usuarios (7.1, 7.2).
- **Los datos de las cintas viajan en claro.**  Que ETP2 no cruce redes en
  las que no se confia; para un centro remoto, el nivel 2 o un tunel
  cifrado de la red (del cliente).

**La lista de direcciones por sistema.**  Con `systems` (4.2.1) cada sistema
puede decir desde que direcciones o redes llega su HELO:

```json
"systems": {"SYSA": {"addresses": ["192.0.2.21"]},
            "SYSB": {"addresses": ["192.0.2.0/28"]}}
```

- Un servidor de un solo z/OS tambien puede declararlo (`"systems":
  {"SYSA": {"addresses": [...]}}`, con cada libreria `"systems": ["SYSA"]`):
  el nombre es el que da ese z/OS en su HELO, su `SYSNAME` o el `SYSTEM=`
  de su ETAPECFG (3.2).  **Sin `systems` el servidor no comprueba quien
  conecta.**  La instalacion rapida (`tools/etape_setup.py`) pregunta el
  nombre y las direcciones y escribe asi la configuracion, con `SYSTEM=` en
  el ETAPECFG que genera; en Windows, la regla del cortafuegos solo desde
  esas direcciones.
- Un HELO de un sistema que llega de otra direccion se rechaza antes de
  abrir la sesion.  En z/OS: `ETAP592E UNIT dddd HELO REFUSED ST=5 ADDRESS
  NOT OF SYSTEM SYSA` (como mucho uno por minuto, y siempre el del
  ACTIVATE) y, en el ACTIVATE, `ETAP013E SERVER NOT CONNECTED - ACTIVATE TO
  RETRY`.  En el servidor, la linea del rechazo con la direccion.  `GET
  /api/v1/systems` dice el ultimo HELO de cada sistema y de donde llego.
- **Sus limites:** la direccion es la que ve TCP; detras de un rele, un NAT
  con proxy o un balanceador es la de ellos (y la lista ya no distingue
  sistemas).  Quien este en el mismo segmento puede usar una direccion
  permitida.  La lista no cifra nada.

#### 4.5.2 Nivel 2: TLS con AT-TLS (apagado por defecto)

**Lo que da.**  Cifrado e integridad de ETP2; autenticacion de los dos
lados (z/OS comprueba el certificado del servidor y el servidor el de z/OS);
y la identidad de cada sistema por su certificado (su CN es el nombre del
sistema), que vale tambien detras de un NAT, un rele o un contenedor, donde
la lista de direcciones no sirve.

**Como.**  En z/OS, el TLS transparente de Communications Server (AT-TLS):
una politica del Policy Agent cifra la conexion que ETAPESRV ya abre.
ETAPESRV y ETAPECFG no cambian.  En el servidor, cada sistema dice su modo:

| Modo | Admite |
|---|---|
| `off` (por defecto) | Solo ETP2 en claro, como hoy.  Una conexion TLS para ese sistema se rechaza: `TLS NOT ENABLED FOR SYSTEM n`. |
| `optional` | En claro y TLS.  Para pasar de uno a otro sin cortar el servicio; no para produccion. |
| `required` | Solo TLS con un certificado del sistema.  En claro: `TLS REQUIRED FOR SYSTEM n`; sin certificado: `CERTIFICATE REQUIRED FOR SYSTEM n`. |

En cualquier modo, un certificado que es de otro sistema se rechaza
(`CERTIFICATE NOT OF SYSTEM n`) y, si el sistema tiene `addresses`, la
direccion se sigue comprobando.  Un solo puerto para todo: el servidor
distingue una conexion TLS de una en claro por su primer byte.

**Todavia no con alta disponibilidad** (4.4).  z/OS llega entonces por una
puerta, que no acaba el TLS: un nodo, o un servidor con `--door-preamble`,
no arranca con `tls` ni con `--etp2-tls-*`, y lo dice.

**Aun no probado con el AT-TLS de un z/OS.**  El servidor se ha probado con
programas en el lugar de z/OS; la parte de z/OS de este apartado sale de los
manuales de IBM.  Probarlo antes en `optional`, con un sistema cuyas cintas
puedan esperar.

**Requisitos en z/OS.**
- ICSF activo (los cifrados con curvas elipticas, AES-GCM y TLS 1.3 lo
  necesitan) y, si la clase CSFSERV esta definida, READ del usuario de la STC
  a CSF1DVK, CSF1GAV, CSF1GKP, CSF1PKS, CSF1PKV, CSF1SKD, CSF1SKE, CSF1TRC,
  CSF1TRD y CSFOWH.  ICSF arranca antes que el Policy Agent.
- El Policy Agent (`S PAGENT`; procedimiento de ejemplo EZAPAGSP de
  SEZAINST) y syslogd, donde AT-TLS escribe sus mensajes.
- `TCPCONFIG TTLS` en el perfil de TCP/IP y el perfil SERVAUTH
  `EZB.INITSTACK.sysname.tcpname` con las aplicaciones de infraestructura
  permitidas (ejemplo EZARACF de SEZAINST).  **No permitir a ETAPESRV**: asi
  nunca conecta en claro antes de que la politica este cargada.  Activar
  TTLS afecta a todas las aplicaciones de esa pila mientras el Policy Agent
  no ha cargado la politica: planificarlo.
- El usuario de la STC (el de la clase STARTED) es el dueno del anillo.

**RACF** (TSO en lote; SYSA, ETAPESTC y ETAPRING son nombres de ejemplo):

```
/* 1. CA de ETAPE en z/OS: firma los certificados de cliente */
RACDCERT CERTAUTH GENCERT -
  SUBJECTSDN(CN('ETAPE ZOS CA') O('EMPRESA')) -
  NISTECC SIZE(256) KEYUSAGE(CERTSIGN) -
  NOTAFTER(DATE(2031-12-31)) WITHLABEL('ETAPEZOSCA')
/* 2. Certificado de cliente de SYSA: CN = el nombre del sistema */
RACDCERT ID(ETAPESTC) GENCERT -
  SUBJECTSDN(CN('SYSA') O('EMPRESA')) -
  NISTECC SIZE(256) KEYUSAGE(HANDSHAKE) -
  NOTAFTER(DATE(2028-12-31)) WITHLABEL('ETAPESYSA') -
  SIGNWITH(CERTAUTH LABEL('ETAPEZOSCA'))
/* 3. La CA del certificado del servidor (PEM subido en texto) */
RACDCERT CERTAUTH ADD('ETAPE.SRVCA.PEM') TRUST WITHLABEL('ETAPESRVCA')
/* 4. El anillo de la STC */
RACDCERT ID(ETAPESTC) ADDRING(ETAPRING)
RACDCERT ID(ETAPESTC) CONNECT(ID(ETAPESTC) LABEL('ETAPESYSA') -
  RING(ETAPRING) DEFAULT USAGE(PERSONAL))
RACDCERT ID(ETAPESTC) CONNECT(CERTAUTH LABEL('ETAPEZOSCA') -
  RING(ETAPRING) USAGE(CERTAUTH))
RACDCERT ID(ETAPESTC) CONNECT(CERTAUTH LABEL('ETAPESRVCA') -
  RING(ETAPRING) USAGE(CERTAUTH))
/* 5. Que la STC lea su anillo */
PERMIT IRR.DIGTCERT.LISTRING CLASS(FACILITY) ID(ETAPESTC) ACCESS(READ)
SETROPTS RACLIST(FACILITY) REFRESH
SETROPTS RACLIST(DIGTCERT DIGTRING) REFRESH
/* 6. La CA de z/OS para el servidor */
RACDCERT CERTAUTH EXPORT(LABEL('ETAPEZOSCA')) -
  DSN('ETAPE.ZOSCA.PEM') FORMAT(CERTB64)
```

- Sin ICSF con PKCS #11, `RSA SIZE(2048)` en lugar de `NISTECC SIZE(256)`.
- En lugar del paso 5 se puede dar READ a `ETAPESTC.ETAPRING.LST` en la
  clase RDATALIB.
- Con la PKI de la empresa, su CA raiz en lugar de las dos de este ejemplo.
- El fichero del paso 6 se descarga en texto al servidor: es su CA de
  clientes.

**La politica de AT-TLS** (el fichero que nombra `TTLSConfig` en la
configuracion de la imagen del Policy Agent; una regla por cada direccion
del servidor, `SERVERIP` y, si la hay, `SERVERIP2`):

```
TTLSRule                       ETAPE_ETP2          # SERVERIP:SERVERPORT
{
  Jobname                      ETAPESRV
  RemoteAddr                   192.0.2.10
  RemotePortRange              3490
  Direction                    Outbound
  Priority                     255
  TTLSGroupActionRef           ETAPE_GRP
  TTLSEnvironmentActionRef     ETAPE_ENV
}
TTLSGroupAction                ETAPE_GRP
{
  TTLSEnabled                  On
  Trace                        2                   # 6 mientras se prueba
}
TTLSEnvironmentAction          ETAPE_ENV
{
  HandshakeRole                Client
  EnvironmentUserInstance      0                   # + 1 si cambia el anillo
  TTLSKeyringParms
  {
    Keyring                    ETAPESTC/ETAPRING
  }
  TTLSEnvironmentAdvancedParms
  {
    SSLv3                      Off
    TLSv1                      Off
    TLSv1.1                    Off
    TLSv1.2                    On
    TLSv1.3                    On
    CertificateLabel           ETAPESYSA
    HandshakeTimeout           10
  }
  TTLSCipherParms
  {
    V3CipherSuites4Char        13021301C030C02FC02CC02B
  }
}
```

- `Jobname` es el nombre de trabajo de la STC.  La politica nombra TLS 1.2 y
  TLS 1.3 porque sus valores por defecto cambian con el nivel de z/OS: en
  z/OS 3.1 los dos vienen desactivados; en z/OS 3.2 TLS 1.2 viene activado,
  menos si se enciende TLS 1.3.  Sin lista de cifrados, AT-TLS no ofrece
  ninguno.
- `ResetCipherTimer`, en 0 (su valor por defecto) mientras se use TLS 1.2: a
  mitad de una sesion seria otro saludo, y el servidor no lo admite: esa
  sesion acaba.  Con TLS 1.3 es un cambio de claves, que si admite.
- Si el certificado del servidor lleva un nombre DNS,
  `HostReferenceIdDNS nombre` en `TTLSEnvironmentAdvancedParms` hace que
  z/OS compruebe tambien el nombre del servidor.

**En el servidor.**  Por sistema, en `systems`:

```json
"systems": {"SYSA": {"tls": "required"},
            "SYSB": {"tls": "optional", "tls_names": ["SYSB.EMPRESA.EXAMPLE"]}}
```

- `tls`: `off` (por defecto), `optional` o `required`.
- `tls_names`: los nombres de certificado que valen para ese sistema (los
  DNS de su SubjectAltName, o si no tiene, su CN); por defecto, el nombre
  del sistema.
- Y al arrancar, los ficheros PEM: `--etp2-tls-cert` (su certificado),
  `--etp2-tls-key` (su clave) y `--etp2-tls-client-ca` (la CA de z/OS del
  paso 6).  El servidor solo las lee.  Un sistema con TLS sin las tres es un
  error de configuracion; una que falta, una clave que no es la del
  certificado, o un certificado caducado o cuyo primer dia no ha llegado:
  `ETAPE: SERVER NOT STARTED: ETP2 TLS: ...`.  Las tres sin ningun sistema
  con TLS son un aviso, y tambien una clave que puede leer cualquier usuario
  de la maquina (`... CAN BE READ BY OTHER USERS OF THIS MACHINE`).
- El certificado del servidor lo firma la CA de la empresa, o una hecha para
  esto: la del paso 3.  Con `openssl` (el nombre y la direccion, los del
  servidor):

```
openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=ETAPE SERVER CA" -addext "keyUsage=critical,keyCertSign,cRLSign" -keyout srvca.key -out srvca.pem
printf "subjectAltName=DNS:cintas.empresa.example,IP:192.0.2.10\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\n" > etp2.ext
openssl req -newkey rsa:2048 -nodes -subj "/CN=cintas.empresa.example" -keyout etp2.key -out etp2.csr
openssl x509 -req -in etp2.csr -CA srvca.pem -CAkey srvca.key -CAcreateserial -days 825 -extfile etp2.ext -out etp2.pem
```

  `srvca.pem` se sube a z/OS (paso 3); `etp2.pem` y `etp2.key` son las dos
  primeras opciones.  `etp2.key`, solo para el usuario del servidor.
- Cambiar `tls` o `tls_names` pide un reinicio del servidor.  Los tres
  ficheros, no: el servidor los mira cada minuto y, si han cambiado y
  valen, los usa en las conexiones nuevas (`ETP2 TLS FILES TAKEN AGAIN`);
  si no valen (una clave que el usuario del servidor aun no puede leer, un
  certificado cuyo primer dia no ha llegado), siguen los de antes, lo dice
  (`ETP2 TLS FILES CHANGED AND NOT TAKEN`, con el motivo, una vez al dia
  mientras dure) y lo vuelve a intentar cada minuto.  Es ademas la alerta
  `zos.tls` y `not_taken` en `GET /api/v1/systems`.

**Lo que dice el servidor en su log.**

| Linea | Que es |
|---|---|
| `ETP2 HELO device=0600 system=SYSA peer=... tls=TLSv1.3/TLS_AES_256_GCM_SHA384 cert=SYSA sha256=...` | Una sesion por TLS.  En claro, la linea acaba en `peer=`. |
| `ETP2 TLS HANDSHAKE FAILED peer=... reason=...` | Un saludo que no acabo, con el motivo.  Una por minuto de cada direccion y motivo, con la cuenta de las demas. |
| `ETP2 HELO failed ... cause=...` | Una sesion rechazada, con el texto de `ETAP592E`.  Una por minuto de cada direccion, sistema y motivo, y las demas se cuentan en otra (8). |
| `ETP2 TLS HELLO ON A SERVER WITHOUT ETP2 TLS peer=...` | z/OS cifra y el servidor no tiene las opciones `--etp2-tls-*`. |
| `ETAPE WARNING: ETP2 TLS CERTIFICATE EXPIRES 2028-12-31 (29 DAYS)` | Una vez al dia, desde 30 dias antes: el certificado del servidor, el de un sistema (`CERTIFICATE OF SYSTEM n`) o una CA de clientes (`CLIENT CA ...`). |

Las sesiones en claro de un sistema con TLS y los rechazos que se repiten
son ademas la alerta `zos.tls` (8.3); las cuentas y las fechas de fin,
metricas (8.2).  El diario de auditoria (8) lleva la primera sesion TLS de
cada sistema desde el arranque (`TLS_SESSION`) y los rechazos
(`TLS_REFUSED`, como mucho uno por minuto de cada sistema y motivo), con la
direccion y la huella del certificado.

**Comprobar.**
- `pasearch -t` (z/OS UNIX): la regla ETAPE_ETP2 cargada.
- `D TCPIP,,NETSTAT,CONFIG`: AT-TLS activo en la pila.
- `NETSTAT ALLCONN` (los connid de ETAPESRV) y `NETSTAT TTLS CONN connid
  DETAIL`: la regla, la version y el cifrado de cada conexion;
  `D TCPIP,,NETSTAT,TTLS`, los grupos.
- syslogd con `Trace 6`: EZD1281I (la regla) y EZD1283I (el saludo TLS) por
  conexion.
- En el servidor: la linea de cada HELO con la version, el cifrado y el
  certificado, y `GET /api/v1/systems` con cuantas sesiones de cada sistema
  van en TLS (`sessions_tls`) y en claro (`sessions_plain`), el ultimo
  certificado que enseno y su ultimo rechazo.

**Lo que ve el operador cuando algo no casa.**

| En z/OS | Por que | Que hacer |
|---|---|---|
| `ETAP592E ... TLS REQUIRED FOR SYSTEM n` | El sistema es `required` y la conexion llego en claro: la politica de z/OS falta o no casa (Jobname, direccion, puerto). | Revisar la politica, `F PAGENT,REFRESH`, `F ETAPESRV,ACTIVATE`. |
| `ETAP592E ... CERTIFICATE REQUIRED FOR SYSTEM n` | TLS sin certificado de cliente: el anillo no tiene el personal, o no es DEFAULT y la politica no dice `CertificateLabel`. | Conectar el certificado al anillo, `EnvironmentUserInstance` + 1, `F PAGENT,REFRESH`, ACTIVATE. |
| `ETAP592E ... CERTIFICATE NOT OF SYSTEM n` | El certificado es de otro sistema (su CN o sus nombres DNS no son el sistema, ni estan en `tls_names`). | El certificado correcto en la politica, o `tls_names` en el servidor. |
| `ETAP592E ... TLS NOT ENABLED FOR SYSTEM n` | z/OS cifra y el servidor tiene el sistema en `off`. | `optional` o `required` en el servidor, o quitar la regla. |
| EZD1286I en syslogd (EZD1287I en el joblog de TCP/IP con `Trace 1`) con un RC, y `ETAP013E` | El saludo TLS fallo: certificado caducado (401), CA desconocida (435), sin version (412) o cifrado (402) en comun, ICSF parado (455), plazo (5004, 5005).  El servidor dice el motivo en su log. | Segun el RC: el certificado, la CA en el anillo (TRUST, `SETROPTS RACLIST(DIGTCERT DIGTRING) REFRESH`), la politica, ICSF. |
| EZZ4248E y `ETAP013E` | TCP/IP espera la politica del Policy Agent (`TCPCONFIG TTLS`). | Arrancar el Policy Agent; con EZZ4250I, ACTIVATE. |

Ninguno de estos rechazos deja una unidad inservible ni pide un IPL ni
reiniciar ETAPESRV: un montaje que no consigue sesion se reintenta unos
30 s (`ETAP460I`) y despues el trabajo acaba con su error de montaje y la
unidad queda libre; arreglada la causa, el ACTIVATE (si fallo) y los
montajes siguientes funcionan.

**Pasar a TLS, paso a paso.**  El servidor lee `tls` solo al arrancar: los
pasos 2 y 6 son cada uno un reinicio planificado (2.3), sin trabajos de
cinta: `F ETAPESRV,DEACTIVATE`, reiniciar el servidor y `F
ETAPESRV,ACTIVATE`.  ETAPECFG no cambia, ni hay que parar la STC.
1. Los certificados (RACF y el servidor) y la politica escrita, sin cargar.
2. El sistema en `optional` en la configuracion, las tres opciones
   `--etp2-tls-*`, y el reinicio planificado.
3. La politica en el Policy Agent (`F PAGENT,REFRESH`).  Las conexiones
   nuevas ya van cifradas.
4. Sin trabajos en marcha, `F ETAPESRV,DEACTIVATE` y `F ETAPESRV,ACTIVATE`
   para que todas las sesiones se rehagan en TLS.
5. `GET /api/v1/systems`: todas las sesiones del sistema en TLS y con su
   certificado.
6. El sistema en `required`, y el reinicio planificado.  Hasta entonces el
   servidor sigue en `optional` y admite en claro: `GET /api/v1/systems`
   tiene que decir `"tls": "required"` de ese sistema.  `Trace` otra vez a 2.

**Renovar un certificado de z/OS.**  El nuevo con `GENCERT` (otra etiqueta)
y `CONNECT` al anillo; en la politica, `CertificateLabel` nuevo y
`EnvironmentUserInstance` + 1; `F PAGENT,REFRESH`.  Las conexiones nuevas
usan el nuevo y las abiertas siguen con el viejo hasta que se cierran;
para cambiarlas todas, el paso 4 de arriba.

**Volver atras.**  Primero el sistema a `optional`, con un reinicio
planificado del servidor; despues la regla fuera de la politica (`F
PAGENT,REFRESH`); y despues `off`, con otro, y sin sus `tls_names` en la
configuracion: con `off` son un error de configuracion y el servidor no
arranca.  Nunca quitar la regla mientras `GET /api/v1/systems` diga
`"tls": "required"`: cada montaje acabaria en error.

**Notas.**
- **Con dos direcciones** (`SERVERIP2`, 3.2), un saludo TLS que falla, o que
  no acaba en 5 segundos, es para ETAPESRV una conexion que no se hizo:
  todas las conexiones nuevas pasan a `SERVERIP2` (`ETAP611W`) y no vuelven
  solas, sino con el siguiente ACTIVATE o con `F ETAPESRV,SERVER,PRIMARY`.
  Un HELO rechazado (`ETAP592E`) no cambia de direccion.  La politica tiene
  una regla para cada direccion, y una CA que este en el anillo firma los
  certificados de las dos.
- En un contenedor el TLS acaba en el propio servidor: los ficheros PEM
  montados de solo lectura.  No se admite un rele o un balanceador que
  acabe el TLS por el camino (uno que solo reenvie TCP, si).
- La CPU del cifrado en z/OS va al espacio de direcciones de TCP/IP, no
  solo a ETAPESRV: medir los dos.

## 5. Ordenes de consola

Todas con `F ETAPESRV,...`.  Las respuestas salen en la consola y en el
JESMSGLG de la STC.

| Orden | Que hace | Mensajes |
|---|---|---|
| `ACTIVATE` | Lee ETAPECFG, instala lo necesario, pone ONLINE sus unidades y conecta con el servidor; activo sin servidor, vuelve a conectar | `ETAP010I`; sin servidor `ETAP013E` (con `AUTOACT=YES`, `ETAP765W`: lo intenta solo, 2.1); reintento `ETAP575I`; ya activo `ETAP081W`; rechazo `ETAP082E`/`ETAP083E`, y con `ETAP250E` antes un `DEACTIVATE` (9.7); P y S `ETAP576E` |
| `DEACTIVATE` | Termina las E/S huerfanas, pone OFFLINE sus unidades libres y desinstala; rechazada con unidades asignadas o con una que z/OS no deja fuera de linea (2.2).  Sin ACTIVATE en la STC, quita el gancho de STARTIO que ETAPE dejo puesto (2.2) si ninguna unidad suya esta asignada.  Tras un ACTIVATE que dijo `ETAP250E`, acaba de deshacerlo (`ETAP251I`, 9.7) | `ETAP011I`; `ETAP515W`/`ETAP516W`; `ETAP513W`/`ETAP749W`; repetir si `ETAP537W`; no activo `ETAP084W`, o `ETAP096I` (gancho quitado) o `ETAP622W` (se queda) |
| `STATUS` | El resumen: unidades y rangos, unidades por estado, conexion con el servidor y solo las unidades con un problema (las 32 primeras) | `ETAP020I` inactivo / `ETAP021I` activo (detras, `ETAP742W` si `EMULATOR=NO` y la maquina no es un 1090, 2.1; tambien con `DETAIL`), `ETAP556I`-`ETAP560I`, `ETAP057I`, `ETAP561I` al final |
| `STATUS,UNIT=dddd` | Las lineas de esa unidad (recuperacion, montaje, cesion, progreso); con ETAPE inactivo, si esa unidad esta aislada (PH02, 9.4) | las de `STATUS,DETAIL` de esa unidad y `ETAP561I`; inactivo, `ETAP020I` y las de PH02 (`ETAP307W`, `ETAP308I`) o `ETAP762I UNIT dddd NOT ISOLATED (PH02)` (seccion 10); `ETAP543W`/`ETAP492W` si la unidad no vale |
| `STATUS,DETAIL` | La salida entera de antes (unas 18 lineas por unidad: unas 4.650 con 256), para soporte y para las herramientas | termina en `ETAP068I` |
| `FAIL,UNIT=dddd` | Termina con un error permanente la E/S retenida de esa unidad (9.1, punto 2; las lineas `ETAP313I` y `ETAP319I` dicen siempre ERA 47, el de una 3480); el trabajo acaba con su error de E/S | `ETAP314I`/`ETAP318I`; huerfana terminada `ETAP319I`; rechazada `ETAP321E`; sin E/S retenida `ETAP315W`; repetir si `ETAP320W`; unidad ajena `ETAP492W` |
| `FAIL,UNIT=ALL` | Lo mismo en todas las unidades | `ETAP452I`; `ETAP453W`: alguna unidad estaba ocupada o lo rechazo, repetir; si sigue, `FAIL,UNIT=dddd` de cada unidad en uso dice cual |
| `RECOVER,UNIT=dddd` | Devuelve al servicio una unidad aislada (PH02: `ETAP307W`, `ETAP454W`) (para `ETAP347W`, 9.4); con ETAPE activo, tambien una fuera de linea, que pone en linea (`ETAP752I` si no estaba aislada), y una que aun tiene el volumen de un trabajo que ya se fue: primero lo descarga y lo devuelve al servidor | `ETAP450I`, antes `ETAP631I` si descargo un volumen; el volumen no se pudo descargar `ETAP632E ... R=n` (1 z/OS no publico la unidad no preparada, 2 el servidor no lo devolvio, o paso 60 s sin contestar ni avanzar (mientras copia o relee la cinta, la orden puede tardar unos 7 minutos), 3 el servidor fallo hace menos de 60 s: repetir despues o hacer un ciclo) y `ETAP272E R=4`; borrada pero sin poder ponerla en linea `ETAP602W`: mirar por que y repetir la orden (9.4); aun asignada (`JOB=` dice el trabajo) o con E/S de IOS `ETAP451E`; con ETAPE inactivo `ETAP446I`, o `ETAP447E` si la unidad no esta fuera de linea y libre; algo la usa todavia `ETAP448E` (9.7); rechazada `ETAP272E R=n` (abajo) |
| `RECOVER,UNIT=ALL` | Lo mismo, una a una, para todas las unidades en PH02 | `ETAP596I RECOVER nnn CLEARED nnn REFUSED nnn OFFLINE`; `STATUS` dice cuales siguen en PH02 (las 32 primeras; con ETAPE inactivo y mas de 8, todas, por rangos: `ETAP761I`).  Con muchas unidades fuera de linea el gestor espera mientras tanto (un VARY por unidad): mejor sin carga |
| `RECOVER,READERS` | Quita los lectores sin dueno que un fallo dejo en las tablas de ETAPE: los que hacen que `DEACTIVATE` diga `ETAP299W`/`ETAP292W` sin trabajos de cinta, o `ACTIVATE` `ETAP582E`, `ETAP297E` o `ETAP104E` con `S=10` (9.7).  Antes lo demuestra: ninguna unidad de ETAPE asignada, la entrada cerrada y cuatro segundos sin movimiento; con ETAPE activo pone sus unidades fuera de linea y otra vez en linea (unos segundos: mejor sin carga).  Sin nada que quitar responde enseguida y no toca nada | `ETAP731I` (nada que quitar); `ETAP732W` por unidad y `ETAP733W` el resumen; no hecha `ETAP734E R=n` (abajo); quedan lectores `ETAP735W` o `ETAP736W` (repetir sin cintas en uso); una unidad que no sale de linea `ETAP741W`; `ETAP737E`: seguir con `DEACTIVATE` |
| `TRACE` | Vuelca el anillo de traza | `ETAP100I`-`ETAP103I` |
| `TRACE,OCE=ON` / `OCE=OFF` | Mensajes de diagnostico de la salida OCE en cada OPEN, EOV y CLOSE (ACTIVATE los apaga) | `ETAP086I`/`ETAP087I` |
| `TRACE,PERF=ON` / `PERF=OFF` | Mensajes de rendimiento del gestor: cada vaciado (`ETAP072I`), cada ventana de lectura (`ETAP079I`) y los contadores cada 256 sucesos (`ETAP820I`-`ETAP831I`); ACTIVATE los apaga | `ETAP547I`/`ETAP548I`; ETAPE inactivo `ETAP549W` |
| `EVENTS,UNIT=dddd` | Vuelca el anillo de eventos de una unidad (para soporte) | - |
| `SERVER` | Las dos direcciones del servidor, la que toman las conexiones nuevas, los cambios automaticos desde el ACTIVATE y la identidad del almacen | `ETAP616I SERVER PRIMARY a.b.c.d:p BACKUP e.f.g.h:q` (o `NONE`), `ETAP617I SERVER IN USE PRIMARY\|BACKUP SWITCHES nnnnn STORE` (32 hexadecimales o `NOT SEEN`); ETAPE inactivo `ETAP619W` |
| `SERVER,PRIMARY` / `SERVER,BACKUP` | Las conexiones nuevas a `SERVERIP` o a `SERVERIP2` (las abiertas siguen por su linea); no cuenta como cambio | `ETAP614I SERVER PRIMARY\|BACKUP a.b.c.d:p FOR NEW CONNECTIONS`; `BACKUP` sin `SERVERIP2`: `ETAP615W` y nada cambia; ETAPE inactivo `ETAP619W` |
| `HELP` | Las ordenes de esta tabla, una linea por orden.  Igual con ETAPE activo o inactivo; no toca nada | 15 lineas `ETAP763I` |

En el resumen de `STATUS`, `PROBLEMS` tiene una letra por problema: `R`, una
E/S retenida; `M`, un montaje que espera; `T`, un fallo de la conexion; `C`,
una recuperacion en curso; `P`, la unidad aislada (PH02, 9.4), y `F`, su ultimo
montaje se rechazo (por ejemplo, sin volumenes scratch: `ETAP553E`).  Con solo
`F` (`STATE F`, `PROBLEMS -----F`) no hay nada que hacer en la unidad: da
servicio, y el montaje siguiente quita la `F`.

`F ETAPESRV,SCRVOL,...` la usa la salida de RMM; no es para el operador.
`CORE`, `SHADOW` y `TEST,...` son de diagnostico y laboratorio; las
`TEST,...` solo actuan con `TESTULDW` en la ETAPECFG del ultimo ACTIVATE
(sin ella responden `ETAP080W` o un mensaje que pide `TESTULDW`).  Las
ordenes se reconocen por su texto exacto (`STATUSX` no es `STATUS`); una
que no existe: `ETAP080W UNKNOWN COMMAND - F ETAPESRV,HELP LISTS THE
COMMANDS`.  Los errores de forma tienen su mensaje: `ETAP543W` (UNIT= sin cuatro digitos hexadecimales), `ETAP492W`
(no es una unidad de ETAPE), `ETAP544W` (ETAPE no activo), `ETAP545W`
(`CORE,UNIT=` sin `,NEW`), `ETAP546E` (EVENTS sin anillo valido).

`ETAP272E RECOVERY REQUEST REJECTED R=n`: 1 UNIT= no hexadecimal, 2 ningun
ACTIVATE desde el IPL o una tabla de otra version, 3 no es una unidad
de ETAPECFG, 4 PH02 en linea rechazado, 5 PH02 rechazado con ETAPE
inactivo, 6 la recuperacion de la unidad rechazada (la salida: 9.4).
`ETAP252E RETAINED ROLLBACK NOT RELEASED R=n` (el DEACTIVATE que acaba de
deshacer un ACTIVATE, tras `ETAP250E` o `ETAP297E`): 1 el par name/token
del ECT apunta a otra tabla, 2 un modulo retirado aun la posee,
3 su SIOT no esta o no es de esta version, 4 fallo un paso (vease el
mensaje anterior; con `ETAP299W` queda un lector, 9.7).

`ETAP734E RECOVER,READERS NOT DONE R=n`: 1 ningun ACTIVATE desde el IPL o
una tabla de otra version, 2 una unidad de ETAPE asignada (`ETAP515W` o
`ETAP735W` dicen cual: esperar a que su trabajo acabe, o cancelarlo), 3 la
entrada no se pudo cerrar, 4 ETAPE esta activo, pero no en esta STC (dar
la orden en la STC activa), 5 algo se movio durante la comprobacion (una
E/S en vuelo: repetir), 6 la consulta de las unidades de cinta fallo
(repetir), 7 una cuenta no es valida (nada se toco: avisar a soporte), 8
una unidad de ETAPE no salio de linea (`ETAP513W` y `ETAP741W` dicen
cual: repetir cuando z/OS la deje salir; si nunca la deja, `C ETAPESRV`,
`S ETAPESRV` (con `AUTOACT=YES` en el procedimiento, `S
ETAPESRV,AUTOACT=NO`) y `RECOVER,READERS` en la STC nueva, que no cambia
ninguna unidad de linea).

Comprobaciones utiles de z/OS:

| Orden | Que se ve |
|---|---|
| `D U,,,dddd,n` | `O-NRD` libre con ETAPE activo; `A` asignada; `OFFLINE` sin ETAPE |
| `DS QT,dddd,n` | La identidad de las unidades (tipo y modelo de ETAPE); en una unidad cuyo trabajo espera datos o su cinta, codigo 07 y `ETAP635I`: al trabajo no le pasa nada |
| `DS P,dddd,n` | El camino: `+`.  Sale `X` mientras el trabajo de esa unidad espera datos o su cinta (la orden no llega a la unidad), y en una 3590 vacia: no es un fallo |
| `D SMS,LIBRARY(nombre),DETAIL` y `D SMS,VOL(volser)` | La libreria y el volumen como los ve SMS |
| `D PROG,EXIT,EXITNAME=OCE_VOLUMEMOUNT` | Un unico `IFG019VM` activo (tambien en `OCE_FILESTART` y `OCE_FILEEND`) |
| `D PROG,EXIT,EXITNAME=EDG_EXIT200` | `ETAPUX20` activa |

## 6. Volumenes

### 6.1 Volumenes de una libreria

Cada volumen existe en tres sitios, y en los tres con el mismo VOLSER: el
servidor (su imagen, en `volumes` de su libreria), DFSMSrmm (con
`LOCATION` = la libreria, su `MEDIATYPE`/`MEDIANAME` y, por el VLPOOL, el
grupo de almacenamiento) y el catalogo de la libreria de OAM (lo da de alta
el `RMM ADDVOLUME` con `LOCATION`).  Para anadir volumenes, primero el
servidor (web o API: los crea con su VOL1) y despues RMM.  Un trabajo pide
uno concreto con `VOL=SER=` (OAM no deja pedir por nombre uno scratch) o
cualquier scratch sin el; ETAPE toma el scratch de los pools `SCRPOOL`.

**Etiquetas: SL, y BLP para leer.**  ETAPE admite las etiquetas estandar
de IBM (`LABEL=(n,SL)`, la opcion por omision de z/OS), con varios
ficheros por volumen, varios volumenes por fichero, DISP=MOD y
concatenacion.  **BLP para leer** (`LABEL=(n,BLP)`): el programa lee el
grupo de etiquetas de cabecera como fichero 1 (VOL1, HDR1, HDR2), los
datos como fichero 2 y las de cola como fichero 3 (EOF1, EOF2), tambien
con el volumen retenido entre pasos; la clase de trabajo de JES2 debe
tener `BLP=YES` (con `BLP=NO` JES2 lo trata como NL) y el usuario el
permiso RACF de BLP (`ICHBLP` en FACILITY).  **No admite NL, AL (ANSI)
ni NSL:** el servidor exige en el primer bloque de cada imagen la VOL1
de IBM con su VOLSER (`require_vol1`), asi que z/OS rechaza el cartucho
para una lectura NL (`IEC502E K ...,SL`) y lo vuelve a pedir
(`IEC501A M ...,NL`), como con una libreria real, unas diez veces por
segundo.  El servidor corta ese bucle (`remount_loop`, 4.2): tras cinco
montajes seguidos del mismo volumen en la misma unidad que z/OS leyo y no
acepto, rechaza el siguiente (`ETAP593W UNIT dddd MOUNT vvvvvv REFUSED ST=5
REMOUNT LOOP: 5 REJECTIONS (NL LABEL?)`) y **el trabajo acaba solo**, en
unos dos segundos, con IEC145I 413-08 y la unidad libre; **ese trabajo**
sigue rechazado con ese volumen en esa unidad 30 segundos (otro trabajo
que lo pida alli se sirve al momento: el trabajo corregido se puede lanzar
enseguida).  Si no acabara (la guarda apagada o sin auditoria, abajo),
**cancelarlo** (`C` trabajo); la unidad queda bien.

La guarda sabe lo que hizo z/OS con cada montaje: al descargar la cinta,
la STC le dice al servidor si z/OS la leyo y si la acepto (el mensaje de
volumen aceptado que z/OS muestra en la unidad, el VOLSER fijo), y el log
del servidor lo dice en cada descarga (`ETP2 UMNT device=dddd mount=n
volume=vvvvvv read=Y|N verify=Y|N ...`).  Cuenta solo los montajes que
z/OS leyo y no acepto, con cualquier tipo de etiqueta: un paso que solo
asigna la cinta (IEFBR14 con la DD) no la lee, y un OPEN aceptado no es un
rechazo; ninguno de los dos cuenta.  Ademas tienen que acabar sin abrir
ningun fichero (sin su inicio en la auditoria, 8; como llega con hasta un
segundo de retraso, el servidor lo espera hasta 1,5 s antes de rechazar).
Si un trabajo SL entrara en un bucle asi (z/OS rechazando una y otra vez
el volumen que pide), el motivo es `REMOUNT LOOP: 5 REJECTIONS BY Z/OS`.
Sus limites:

- **Necesita la auditoria.**  Sin diario de auditoria en el servidor (la
  linea de arranque lo dice: `"remount_loop": {..., "refuses": false,
  "because": "no audit journal"}`), o mientras ninguna sesion de ese
  sistema tiene la auditoria negociada, o durante 75 s tras un envio de
  auditoria (AUDT) que el servidor rechazo o contesto tarde (la STC para
  entonces su auditoria 60 s, `ETAP483W AUDIT AUDT NOT SENT`), la guarda
  **no rechaza nada**: sirve el montaje y lo dice en el log del servidor
  (`remount loop not refused`); un trabajo NL se cancela entonces a mano.
- **La STC y el servidor, al mismo nivel.**  El driver de z/OS y el
  servidor de cintas tienen que estar siempre al mismo nivel: una
  actualizacion o una vuelta atras cambian los dos a la vez (`INSTALL.md`,
  7).  Con una STC de otro nivel, una anterior que no manda su palabra de
  capacidades no conecta (`ETAP592E ... CAPABILITY WORD REQUIRED`) y una
  que pide sus montajes de otra forma ve rechazado cada uno (`ETAP593W
  ... INVALID MNTS`); una que no dice lo que hizo z/OS con cada montaje
  se sirve, pero sus unidades van sin guarda, y el servidor lo dice una
  vez por unidad (`ETP2 HELO device=dddd without CAP_VERIFY ...`).  Un
  montaje rechazado por su forma lo dice el log del servidor en la linea
  del montaje: `ETP2 MNTS device=dddd mount=n volume=vvvvvv mode=R|W
  status=5 close=N cause=RequestError:INVALID MNTS length=32:
  driver/server level mismatch, the STC is not at this server's level`.
  `volume=` es el VOLSER pedido (`INVALID` si no se puede leer) y
  `length=` la longitud de la peticion: 8 o 32 bytes, las formas de una
  STC anterior (la de este nivel manda 33, o 7 al recuperar una lectura).
  El volumen no se toca y no hay nada que recuperar en el: se arregla
  poniendo la STC y el servidor al mismo nivel.
- **Apagarla:** `"remount_loop": {"enabled": false}` en la configuracion
  del servidor (4.2) y reiniciarlo; un trabajo NL hay entonces que
  cancelarlo.

Escribir con NL o BLP desde el principio
de la cinta (sobre la VOL1) deja el volumen retenido en el cierre (6.5).
Probado en z/OS: registros F, FB, V, VB y VBS,
bloques de 1 byte a 32.760 (y hasta 65.535 en 3480/3490E y 262.144 en
3590), lectura con longitud incorrecta, concatenacion con `UNIT=AFF`,
IEBCOPY y el cambio de volumen por la guarda de bloques.

### 6.2 La vuelta a scratch

RMM devuelve los volumenes caducados a scratch con su proceso de
caducidad (EXPROC del `EDGHSKP`).  `ETAPUX20` avisa en ese momento a
ETAPESRV y este al servidor, que marca el volumen scratch.  Si la salida no
estaba (tras un IPL hay que anadirla a mano, `INSTALL.md`) o la STC no
estaba activa, o el servidor no contestaba (un reinicio: 2.4), el job `SCRDELTA`
reenvia los volumenes vueltos a scratch en
los ultimos 3 dias (`ETAP464I`; `ETAP465W` y RC 8 si ETAPE no esta activo).
Acaba RC 0 solo si el servidor los ha contestado todos; si ETAPE se para a
mitad o el servidor no contesta, `ETAP758W` y RC 8.  Repetirlo siempre es
seguro: lo que el servidor ya sabe no cambia nada.  Lanzarlo a diario; si solo se lanza despues de cada EXPROC, al menos 10 minutos despues
de que el EXPROC acabe.  El servidor no marca un volumen grabado menos de
10 minutos antes de su aviso: sigue PRIVATE hasta la vez siguiente, y solo
un trabajo de los 3 dias siguientes lo vuelve a mandar.  `SCRFULL` hace lo
mismo sin ventana (tras dar de alta volumenes con `RMM AV`, que no avisa:
hasta entonces el servidor los cuenta como UNKNOWN).  No lanzar los dos a la
vez: usan el mismo extracto de RMM.

Lo que RMM devuelve mientras su libreria esta sin servicio (4.3.2) tampoco se
marca.  Al abrirla, el log dice cuantos volumenes son y que trabajo lanzar:
`n SCRATCH NOTICES OF DFSMSRMM CAME WHILE IT WAS MISSING AND WERE NOT APPLIED:
SUBMIT SCRDELTA`, o `SCRFULL` si falto mas de los 3 dias.  Si el servidor para antes
de que vuelva, lo dice al parar.  La cuenta y los dias son los de ese arranque: tras un
reinicio con la libreria fuera, lanzar `SCRDELTA` cuando vuelva, o `SCRFULL` si falto
mas de los 3 dias en total, aunque el log no pida nada o pida menos.

### 6.3 Recuperacion de espacio y cuarentena

Con `scratch_reclaim`, el servidor mueve a `quarantine/` la imagen de un volumen que lleva
`grace_hours` en scratch y deja en su lugar una imagen vacia con las etiquetas del primer
fichero (RMM las comprueba al montarla: EDG4026I).  Lo de la cuarentena se borra pasados
`quarantine_days` (el original que aparta una vuelta atras, 6.5, y lo que aparta una cinta
que se recupera de la cuarentena, 6.3.1, contados desde que acabo la orden; nunca antes de
que acabe).  Con `"quarantine_days": null` no se borra nunca nada (`grace_hours` y
`quarantine_days` tienen que estar las dos; `null` apaga cada una).  Cada paso queda en
sus diarios (4.3).  Mientras se mueve un volumen, un montaje de ese volumen espera.

Las carpetas `-release` (lo que aparta una liberacion, 6.5) tambien se borran
pasados `quarantine_days`, y la 0.1.8 y las anteriores no lo hacian.  Sus dias
se cuentan desde la primera purga que las mira: las de hace tiempo no se van de
golpe.  Esa purga dice en el log cuantas hay y desde que dia se borraran
(`folders of released volumes`): mirarlas antes de ese dia, y copiar a otro sitio
lo que se quiera guardar.

La recuperacion tiene dos llaves (`"confirm": "rmm"`, por defecto): antes
de mover la imagen, el servidor pregunta a RMM por el volumen (por su
agente de RMM, `rmm_agent`, que tiene que estar encendido; sin el no se
recupera nada, y el log lo dice al arrancar) y solo lo recupera si RMM
tambien lo da por scratch.  Si RMM dice que tiene datos (MASTER o USER),
el volumen vuelve a PRIVATE en el servidor y no se toca; mientras RMM no
contesta, espera a la pasada siguiente.  Con `"confirm": "none"` basta lo
que sabe el servidor (el aviso de scratch que recibio).  La purga de la
cuarentena no depende de esta clave.

La devolucion de scratch se ha probado con RMM en modo `PROTECT`, el que toma
por omision; los otros modos (`OPMODE`) no se han probado.

#### 6.3.1 Lo que hay en cuarentena, y una cinta devuelta a scratch por error

**Que hay, y hasta cuando**, en cualquier libreria (permiso `audit.read`, porque
ensena nombres de data sets; `GET /api/v1/libraries/LIB/quarantine`):

```
python tools/etape_standalone.py quarantine LIB             todo
python tools/etape_standalone.py quarantine LIB VOLSER      solo lo de ese volumen
```

De cada carpeta: cuando se puso alli y por que (`scratch`, una vuelta a scratch o
la recuperacion de espacio; `replacement`, `rollback` y `release`, 6.5; `restore`,
este apartado), lo que ocupa, el primer data set (los 17 ultimos caracteres de su
nombre, los de la etiqueta) y el dia desde el que se borra, o por que no lo tiene:
no hay `quarantine_days`, una orden no ha acabado, su diario no se puede leer, sus
dias empiezan en la purga siguiente, o no la hizo el servidor.  Y lo que ocupa
todo, que es tambien una metrica (8.2).

**Una cinta devuelta a scratch por error se recupera** mientras su imagen esta en
la cuarentena.  En una libreria de RMM la imagen sigue en su sitio hasta que pasan
las `grace_hours`: si aun esta alli no hay nada que recuperar, y el servidor lo
dice (`still has what it had`).  Entonces bastan los pasos 1 y 3, el primero cuanto
antes; `RMM LISTVOLUME VOLSER ALL` dice los nombres de sus data sets.  Con
`"confirm": "none"` el servidor no pregunta a RMM y llevara la imagen a la cuarentena
igualmente cuando le toque: recuperarla entonces con los tres pasos.

Primero, mirar.  No cambia nada, y dice que carpetas pueden volver, sus ficheros y
los mandatos de z/OS de los pasos 1 y 3 con sus nombres ya puestos:

```
python tools/etape_standalone.py restore LIB VOLSER
```

La web hace lo mismo, con los mandatos para copiarlos: la pagina de la libreria, "Ver la
cuarentena", y "Recuperar" en su fila.

Guardar lo que dice, y hacer los tres pasos en este orden:

1. **En z/OS, primero RMM** (no en una libreria stand-alone: no lo tiene):

   ```
   RMM CHANGEVOLUME VOLSER STATUS(USER) HOLD
   RMM LISTVOLUME VOLSER ALL
   ```

   Saca el volumen de scratch, para que z/OS no lo monte para nadie, y el `HOLD`
   impide que la caducidad siguiente lo devuelva otra vez.  Necesita `CONTROL` en
   `STGADMIN.EDG.MASTER`.  El segundo lo comprueba: `Status = USER` y `Hold = Y`.
   Guardar lo que dice, y mirar su fichero 1: si no es el primer data set de la
   carpeta que vuelve, RMM tiene anotado un uso posterior (mas abajo).
2. **En el servidor** (permiso de devolver a scratch):

   ```
   python tools/etape_standalone.py restore LIB VOLSER --folder FOLDER --operator ANA
   ```

   Lee la imagen entera, la compara con la huella de su diario (en una cinta grande
   tarda; los demas volumenes no esperan) y la pone en su sitio.  El volumen es
   `PRIVATE` desde ese momento.  Lo que era, que es una imagen vacia, va a
   `quarantine/AAAAMMDD-HHMMSSZ-VOLSER-restored/`.  Las cintas se recuperan de una
   en una: pedir la siguiente cuando acaba la anterior.
3. **En z/OS, despues, el catalogo**: RMM quito del catalogo los data sets al
   devolver el volumen, y en una libreria stand-alone lo hizo quien lo devolvio.  Con
   IDCAMS, uno por cada data set, y en RMM, los dias que hay que conservarlo:

   ```
   DEFINE NONVSAM(NAME('dsn') DEVICETYPES(3490) VOLUMES(VOLSER) FILESEQUENCENUMBERS(n))
   RMM CHANGEVOLUME VOLSER RETPD(days) NOHOLD
   ```

   El nombre de unidad es `3480`, `3490` o `3590-1`, segun las unidades de la
   libreria.  No quitar el `HOLD` sin dar `RETPD`: con la fecha que tenia, la caducidad
   siguiente lo devolveria otra vez.

**Por que en este orden.**  Con RMM primero, ningun trabajo puede recibir la cinta
entre un paso y el siguiente.  Si se hace al reves, o se olvida el paso 1, no se
pierde nada: el servidor rechaza los montajes scratch del volumen hasta que RMM lo
devuelva otra vez (`IS NOT SCRATCH: ITS IMAGE CAME BACK FROM QUARANTINE`; z/OS toma otro
volumen), y con `rmm_agent` encendido hace el el paso 1.  Tampoco lo deshacen los
avisos de RMM: lo que `SCRDELTA` y `SCRFULL` vuelven a mandar es la devolucion que fue
un error, con su hora, que es anterior a la recuperacion, y el servidor no le hace
caso.  Una devolucion nueva, posterior, si cuenta.

- **Los nombres.**  La etiqueta solo tiene los 17 ultimos caracteres.  El servidor da
  el nombre entero cuando esta en su auditoria; dice cuantos data sets no lo tienen, o
  siguen en otro volumen, y esos se catalogan a mano.  Un conjunto de varios volumenes
  los necesita todos: recuperar cada uno, y un solo `DEFINE NONVSAM` con la lista de
  volumenes y un numero de fichero por cada uno.
- **El volumen se escribio otra vez.**  Si un trabajo lo tomo como scratch y escribio en
  el, esta `PRIVATE`, en uso, y no se recupera nada: habria que devolverlo antes a
  scratch.  Si vuelve a ser scratch pero no esta vacio, el servidor lo rechaza y da la
  huella (SHA-256) de la imagen que tiene ahora.  Si esa no hace falta, `--newer-image
  SHA256`: va a su vez a la cuarentena, y puede volver con esta misma orden.  No se
  borra nada.  Si el servidor pregunto a RMM entre los pasos 1 y 2, el volumen sale
  `PRIVATE` y se recupera igual.
- **No era el ultimo uso.**  RMM tiene anotados los data sets del ultimo trabajo que
  escribio en el volumen, tambien si lo que escribio esta ya en la cuarentena, y no
  dejaria leer los de un uso anterior (`EDG4029I`, `EDG4038I`).  La vista da entonces,
  antes del `DEFINE`, estos dos mandatos; y hacen falta, aunque no los de, si el
  fichero 1 de `LISTVOLUME` no es el primer data set de la carpeta:

  ```
  RMM DELETEDATASET 'dsn' VOLUME(VOLSER) FILESEQ(1) FORCE
  RMM ADDDATASET 'dsn' VOLUME(VOLSER) FILESEQ(n) FORCE
  ```

  El primero, con el nombre que da `LISTVOLUME` para el fichero 1, los quita todos; el
  segundo, una vez por cada fichero que vuelve, en su orden y sin saltar ninguno: RMM
  rechaza un data set mientras no tenga los anteriores.  En el que sale `dsn` hay que
  poner el nombre entero, que el servidor no sabe.  `FORCE` necesita ademas `UPDATE` en
  `STGADMIN.EDG.FORCE`.
- **Se rechaza, y no cambia nada,** si el volumen esta montado, tomado, reservado para
  un montaje scratch o retenido, si su diario dice que la imagen no estaba entera, o si
  la imagen no es la de su huella.
- **A medias.**  Si el servidor cae, el arranque siguiente acaba la orden antes de
  servir el volumen.  Si la para un error de disco, nadie puede montar el volumen;
  pedir la misma orden otra vez, o reiniciar el servidor, y acaba.  No se pierde
  ninguna imagen: esta en su sitio o en una de las dos carpetas.  Si el arranque no
  puede leer el diario de estas ordenes, no sirve los volumenes que puedan estar a
  medias (`may be half way back from quarantine`) y sirve los demas; se acaban igual.
  Si un servidor anterior sirvio el volumen a medias y un trabajo lo uso, la orden se
  cierra sin hacerse (`is over and was not done`): el volumen se queda con lo que
  tiene, y el log dice en que carpeta esta lo que era.
- **Con la nube** (4.3.3).  Si la imagen solo estaba alli, alli sigue y el primer
  montaje la trae, comparada con su huella; necesita la copia, asi que no borrarla con
  `prune`.  Una copia que ya no es la ultima del volumen se vuelve a hacer cuando la
  imagen esta en el disco.  Hasta entonces, una libreria reconstruida desde el bucket
  tomaria la del uso posterior: si la imagen solo esta en la nube, traerla pronto (la
  orden de traerla, en la web o en la API) o, al reconstruir, elegir la buena con
  `--copy GENERATION`.
- **Solo de una vuelta a scratch**, o de una orden como esta.  Lo que aparto una
  sustitucion, una vuelta atras o una liberacion estaba cortado o danado: esta alli para
  mirarlo.

**Borrar los datos antes de reutilizar un volumen.**  Un volumen devuelto a
scratch conserva sus datos hasta que se escribe otra vez o se recupera su
espacio.  Para que no los conserve, RMM tiene la accion de liberacion
`ERASE` (`RMM CV volser RELEASEACTION(ERASE)`, la clase de seguridad de
`SECCLS` o el atributo ERASE del perfil de RACF) y el programa `EDGINERS`
con `ERASE`, que monta el volumen y lo borra con la orden DATA SECURITY
ERASE.  Despues, en la imagen quedan la etiqueta del volumen y lo que
`EDGINERS` escribe detras; lo que habia ya no se puede leer desde z/OS ni
esta en el fichero `VOLSER.aws`.  No llega a tres sitios:

- las copias que ya existian: la cuarentena (se borra a los
  `quarantine_days`), las de la nube (`prune`, 4.3.3) y las copias de
  seguridad de la instalacion;
- los bloques que el fichero deja libres en el disco del servidor: nadie
  escribe encima hasta que el sistema de ficheros los vuelve a usar.  Si eso
  importa, tener las cintas en un disco cifrado;
- un volumen retenido (6.5): no se puede montar, y su contenido se queda
  hasta que se libera.

**El servidor y z/OS, con la misma hora UTC.**  `SCRDELTA` y `SCRFULL`
mandan con cada volumen la hora en que RMM lo devolvio, en UTC.  El
servidor la compara con la ultima vez que el volumen se grabo, o que RMM le
dijo que tenia datos: si la devolucion es anterior, el volumen esta en uso y
sigue PRIVATE.  La zona horaria de cada maquina y el horario de verano no
importan; los relojes, si.  Admite dos minutos de diferencia; con mas:

- z/OS por delante del servidor: un volumen devuelto y vuelto a grabar
  dentro de esa diferencia puede constar otra vez como scratch.  Con
  `"confirm": "rmm"` el servidor pregunta antes de recuperarlo y vuelve a
  PRIVATE; con `"confirm": "none"`, sus datos van a la cuarentena y se
  borran a los `quarantine_days`.
- z/OS por detras: un volumen devuelto antes de que pase esa diferencia
  desde que se grabo por ultima vez se queda PRIVATE.

Comprobarlo: la hora UTC de `D T` en z/OS (`IEE136I LOCAL: ... UTC:
TIME=hh.mm.ss ...`) y la de `date -u` en el servidor (`docker exec
etape-server date -u`; en Windows, `(Get-Date).ToUniversalTime()` en
PowerShell) son la misma.  Si una devolucion llega con una hora futura, el
servidor no la usa y el log lo dice (`its return is ... in the future`).
El servidor tambien los compara el solo, con la hora que z/OS manda al conectarse
y en la auditoria: con mas de dos minutos, la alerta `zos.clock` (8.3).

- **El paso SELECT acaba con RC 12** en el `COUNT` (`TOOLMSG`): RMM no dio el
  extracto en UTC, y no se manda nada.  Mirar que el paso EXTRACT lleva su
  `SYSIN` con `RPTEXT TZ(UTC,+00:00)`.
- **Un trabajo propio.**  Si la instalacion tiene su copia de `SCRDELTA` o
  de `SCRFULL`, lo mas simple es tomar los de esta version y volver a poner
  su condicion y sus nombres.  Para conservar la suya, tres cambios que van
  juntos: el `SYSIN` del paso EXTRACT; la DD `UTCHEAD` y el `COUNT` del paso
  SELECT, que comprueban que el extracto esta en UTC; y `SCRVCNTL` entero,
  con su condicion en el segundo `OUTFIL`, que suma 40 a la hora para
  decirle al servidor que es UTC.  Nunca el 40 sin los otros dos: una hora
  local pasaria por UTC.
- **Un trabajo de una version anterior** manda la hora local de z/OS.  El
  servidor no sabe su zona y la toma por el instante mas antiguo que puede
  ser: nunca pasa a scratch un volumen vuelto a grabar, pero uno devuelto
  sigue PRIVATE si se grabo poco antes de volver (menos de 13 horas con z/OS
  en UTC+1, menos de 19 en UTC-5).  El log lo dice con cada uno (`the job
  that sent it does not give the time in UTC`).  Es la red de seguridad: el
  aviso de `ETAPUX20` no lleva hora y no cambia.
- **El cambio de hora.**  Si RMM no tiene activada su hora comun (`Common
  Time` en `RMM LISTCONTROL CNTL`), da las horas de antes del cambio con una
  de diferencia.  No lanzar los dos trabajos en la hora siguiente al cambio
  de otono.
- **Varios z/OS en un servidor** (4.2.1) pueden estar en zonas distintas,
  salvo los que comparten el control data set de RMM sin la hora comun: esos,
  con la misma hora local.
- **Un z/OS con el reloj TOD en hora local** da como UTC su hora local.  Lo
  suyo es poner el TOD en UTC.  Si no se puede, en los dos trabajos, el
  `BUILD` de `SCRVOLS` sin el 40, y la hora se toma como la de un trabajo
  anterior, con las mismas lineas en el log:
  `BUILD=(9,6,X,240,10,X,250,6,X,156,8,X,250,6,80:X)`.
- La zona del servidor solo cuenta para las horas del log y las que se
  guardan sin `Z` (4.3): las del repaso de imagenes y las que quedan de la
  0.1.1 o anteriores.  Mientras queden de estas, no cambiarla.

### 6.4 Unidades stand-alone

Sin RMM ni OAM: el servidor guarda los volumenes y cuales son scratch.  Un
trabajo pide uno concreto con `VOL=SER=` o cualquier scratch sin el (el
servidor reserva uno: `ETAP523I`; sin scratch, `ETAP522E` y el trabajo
acaba como sin scratch de RMM).  Si la peticion no encuentra sesion o la
pierde mientras la sesion de control se rehace (un reinicio del servidor,
el cambio a la segunda direccion del servidor), el montaje no se rechaza:
espera, sin parar a las demas unidades, y se pide otra vez en cuanto esa
sesion vuelve, durante unos 30 s (`ETAP620I UNIT dddd SCRATCH WAITS FOR
THE SERVER`, solo en el log).  Si no vuelve a tiempo, `ETAP524W` y
el montaje falla como antes (`ETAP213E`).  En z/OS: unidades sin MTL en
el IODF, un esoterico propio que la ACS de SMS deja fuera de SMS, y una
regla de RMM que ignore esos volumenes (OPENRULE o PRTITION con `IGNORE`
para su prefijo).  En el servidor, una libreria con `"standalone": true`.

**Con la clase TAPEVOL de RACF activa**, un fichero que se abre por
volumen especifico (`DISP=MOD` de un fichero catalogado, o un fichero
posterior al primero con `VOL=REF`) y pasa a otro volumen acaba
`IEC029I 937-40` al montar el segundo.  Con `IGNORE`, en un OPEN de un
volumen especifico RMM convierte en 0 el RC 4 de RACF; z/OS trata entonces
el primer volumen como protegido y, en el fin de volumen, exige que el
siguiente entre en su juego de volumenes de TAPEVOL, que no existe.  Pasa
igual con unidades reales sin libreria; no depende de ETAPE.  Un fichero
nuevo sobre un scratch, o una lectura, pasa a otro volumen sin problema.
Remedios, de la instalacion: un perfil TAPEVOL del primer volumen
(`RDEFINE TAPEVOL volser`; el fin de volumen anade los siguientes a su
juego), TAPEVOL inactiva si no se usa, o volumenes gestionados por RMM.

**Los trabajos nombran siempre el esoterico de ETAPE en `UNIT=`**, tambien
al leer un fichero catalogado.  Quien elige la unidad es z/OS: sin
`UNIT=`, de un fichero catalogado toma solo el tipo (3490, 3590...) y vale
cualquier unidad en linea de ese tipo, tambien las que no son de ETAPE (por
ejemplo, otras 3490 del sistema: el montaje se queda esperando a un
operador, `IEF233A`).  Pasa igual con unidades reales sin
libreria; las de una libreria SMS (MTL) no tienen el problema, porque z/OS
solo lleva un volumen de libreria a las unidades de su libreria.  Un
esoterico nuevo de ETAPE tambien va a la ACS de STORCLAS (que lo deje sin
clase), o el trabajo pide `STORCLAS=` de una clase que la ACS anule.

Las unidades pueden ser de 0001 a FFFF (sin la 0600), y un
rango puede cruzar 7FFF/8000.

Gestion, con la API (`tools/etape_standalone.py`, o la web):

```
python tools/etape_standalone.py add LIBSA SA0000 100        crea 100 volumenes scratch
python tools/etape_standalone.py scratch LIBSA SA0005        devuelve uno escrito a scratch
python tools/etape_standalone.py list LIBSA                  estado de todos
python tools/etape_standalone.py replace LIBSA SA0005        sustituye uno DIRTY (se pierde todo lo que tenia)
python tools/etape_standalone.py rollback LIBSA SA0005       ensena que quedaria al volver uno atras (6.5)
python tools/etape_standalone.py quarantine LIBSA            que hay en cuarentena, y hasta cuando (6.3.1)
python tools/etape_standalone.py restore LIBSA SA0005        ensena como recuperar uno devuelto por error (6.3.1)
```

La herramienta toma la clave de `--token-file`, o la del estado de la
libreria primaria de la configuracion del servidor (`--config FICHERO` o
`ETAPE_CONFIG`; la instalacion guiada deja alli la clave del usuario
`etape-tools`).  Sin ninguna de las dos lo dice y acaba con 2.

**Devolver a scratch desde la web** (la pagina de la libreria, con el
permiso de devolver a scratch): la web pide escribir el VOLSER de un
volumen PRIVATE o UNKNOWN, porque puede tener datos.  Antes, descatalogar
en z/OS los data sets que esten en esa cinta (por ejemplo `DELETE dsn
NOSCRATCH` de IDCAMS): el catalogo seguiria apuntando a una cinta vacia.
La web manda la fecha que ensenaba del volumen (`{"since": ...}`, la de su fila
en la lista, o `null` si no tenia): si ya es otra, un trabajo escribio en el
despues, y el servidor contesta 409 y no lo toca.  Cada montaje que escribe
renueva esa fecha con su primera escritura (y un UNKNOWN queda PRIVATE); uno que
solo lee no la cambia.  Un programa que no la manda no tiene esa comprobacion.
La imagen va a la cuarentena (la carpeta `quarantine` de la libreria) y
se borra pasados los `quarantine_days` de `scratch_reclaim` (4.2; la
instalacion guiada los pregunta, y propone 30); sin ellos se queda alli
hasta que se borre a mano: vigilar el espacio en disco (4.3.1), y lo que ocupa
la cuarentena con `quarantine LIBSA` (6.3.1).  Para ponerlos despues, anadirlos
a la configuracion y reiniciar el servidor, con los dias que se quiera poder
volver atras: `"scratch_reclaim": {"grace_hours": null, "quarantine_days": 30}`.
Si fue un error, la cinta se recupera mientras su imagen siga alli:
`restore LIBSA VOLSER` (6.3.1).

**Aviso de pocas scratch.**  Como hace OAM con una libreria de SMS (el
Scratch Threshold de cada tipo de medio en ISMF, `CBR3660A`), el servidor
avisa antes de que un montaje scratch acabe con `ETAP522E`.  Cada 60 s
cuenta, por cada medio de cada libreria stand-alone, los volumenes que un
montaje scratch puede tomar (SCRATCH, sin reservar, sin montar y sin
retener).  La primera cuenta llega 60 s despues de arrancar el servidor,
no al arrancar (la instalacion guiada registra los volumenes de una
libreria nueva justo despues de arrancarlo).  Ademas cuenta una libreria
cada vez que la API la muestra y en cuanto la API cambia sus volumenes o
su scratch (registrar volumenes, devolver uno a scratch, sustituirlo o
liberarlo): la linea del log, el evento y el aviso salen entonces, sin
esperar a la cuenta siguiente.  Un montaje scratch de una libreria
stand-alone toma cualquiera de sus volumenes scratch, sea del medio que
sea (z/OS no pide un medio): `ETAP522E` solo llega cuando no le queda
ninguno en ningun medio, o cuando esa unidad acaba de devolver ocho seguidos
sin escribir (casi siempre porque z/OS los rechaza: falta la regla de RMM
para esos volumenes; el log del servidor lo dice, y pasa solo a los 120 s).

- Umbral: el `scratch_threshold` de la libreria para ese medio (4.2) o,
  sin el, el 10 % de los volumenes del medio, redondeado hacia arriba (al
  menos 2 si tiene dos o mas, para que pocos volumenes pasen por `low`
  antes de `empty`; 1 si tiene uno; 0 si no tiene, salvo 1 para el primer
  medio de una libreria sin ningun volumen, MEDIA1 o en 3590 MEDIA3, el
  que toma un volumen sin lista de medio: una libreria nueva esta `empty`
  hasta sus primeros volumenes).  0 lo apaga.
- Estados de un medio: `ok`; `low`, por debajo del umbral (tambien a 0
  mientras otro medio de la libreria tenga scratch: un montaje scratch
  toma ese).  Como `CBR3660A`, un medio en `low` vuelve a `ok` solo por
  encima del doble del umbral, para que una cifra que ronda el umbral no
  escriba una linea cada minuto; si el doble del umbral pasa de sus
  volumenes, con todos ellos en scratch (asi tambien vuelve un umbral de
  mas de la mitad de los volumenes).  La libreria, y sus medios con
  umbral, estan `empty` cuando no tiene ninguna scratch en ningun medio
  (tambien una libreria sin ningun volumen): es cuando un montaje scratch
  acaba con `ETAP522E`.  Con todos los umbrales de la libreria a 0 sigue
  en `ok` y no se avisa.
- Una linea en el log en cada cambio (ninguna en la primera cuenta si
  esta bien).
  Por medio, `ETAPE WARNING: LIBRARY LIBSA MEDIA1 SCRATCH LOW: 4 SCRATCH
  VOLUMES, THRESHOLD 5 - ADD VOLUMES` (a 0, con `(SCRATCH MOUNTS TAKE THE
  OTHER MEDIA OF THE LIBRARY)` al final) y `ETAPE: LIBRARY LIBSA MEDIA1
  SCRATCH BACK TO OK: 11 SCRATCH VOLUMES, THRESHOLD 5`.  Sin scratch en
  ningun medio, una sola linea para la libreria, `ETAPE ERROR: LIBRARY
  LIBSA HAS NO SCRATCH VOLUMES - A SCRATCH MOUNT ENDS WITH ETAP522E`, y
  otra cuando vuelve a tener, `ETAPE: LIBRARY LIBSA HAS SCRATCH VOLUMES
  AGAIN: 3 SCRATCH VOLUMES`, seguida de la de cada medio que siga en
  `low`.  En la salida estandar, un evento JSON `scratch_supply` por
  linea (`medium` nulo en los de la libreria).
- La API: en cada libreria de `GET /api/v1/libraries`, `scratch_media`
  (por medio: el cartucho, los volumenes, los scratch, el umbral, si es
  el de por defecto y el estado) y `scratch_state` (el peor); en
  `GET /api/v1/status`, `scratch_supply` (el peor estado y el de cada
  libreria).  En una libreria de SMS, `scratch_media` da solo las cifras
  que conoce el servidor (su aviso es el de OAM).
- La web: un aviso rojo (la libreria sin scratch en ningun medio) o
  amarillo (pocas, o un medio a 0 con scratch en otro, que dice que un
  montaje scratch toma los otros medios) en el Resumen y en la pagina de
  la libreria, con un acceso directo a "Anadir
  volumenes"; en Puesta en marcha avisa su paso de las librerias, con un
  enlace a "Anadir volumenes" de esa libreria.  Solo avisa: no rechaza
  nada.  Se arregla anadiendo volumenes o devolviendo a scratch los que ya
  no hacen falta.

### 6.5 Volumenes retenidos

Si una escritura se corta (el servidor cae, la red se pierde), ETAPE no
repite nada: el trabajo acaba con error y el volumen queda **retenido**
(RECOVERY REQUIRED) en el servidor, que rechaza montarlo (estado 4).
La STC lo aprende y no lo vuelve a elegir como scratch (`ETAP467I`).  Con
`rmm_agent`, el servidor pide y ETAPESRV hace en RMM lo de una libreria real
con un cartucho danado: un scratch pasa a `STATUS(USER) HOLD`, uno con
datos a `HOLD` (`ETAP471I`/`ETAP472W`).  Solo a uno con una escritura cortada
(`DIRTY` o `RECOVERY`, abajo) le anota ademas un error de escritura permanente,
por el que la politica de RMM puede sustituirlo.  La web lo muestra en **Retenidos**;
`GET /api/v1/retained` da de cada uno su diario (`ledger`), con el estado y el
resumen (`digest`) que nombra ese estado, y lo que se puede pedir ahora
(`remedies`, abajo).

| Estado | Que paso | Que hacer |
|---|---|---|
| `DIRTY` | Una escritura cortada (la sesion se perdio entre dos FSYN). | **Volver al ultimo fichero confirmado** (web o `rollback`), si el trabajo que escribia ya acabo: quedan los ficheros anteriores.  Si el servidor dice que no se puede, o no se quiere lo que vuelve, **sustituir**: stand-alone, el operador (web o `replace`); de RMM, el flujo de RMM cuando RMM lo libera; se pierde todo lo que tenia el volumen. |
| `RECOVERY` | Un fallo que pudo cambiar la imagen o el diario (un disco lleno al escribir, un error al confirmar). | **Liberar** (`release`) si la imagen sigue siendo la ultima confirmada; con escrituras cortadas detras de ella, volver al ultimo fichero confirmado; si no, sustituir (en una libreria de RMM, por orden del operador, abajo). |
| `REJECTED` | El diario no se puede leer: una linea danada. | Danada solo la ultima linea: **liberar**; antes: sustituir (en una libreria de RMM, por orden del operador, abajo).  Con una copia en la nube no se sustituye: se rehace desde ella (4.3.3). |
| `MOUNTED`, `CLEAN` | La imagen no se pudo comprobar contra la ultima confirmada al acabar la sesion o al arrancar: no se pudo leer (un error pasajero: sin ficheros, un fichero ocupado, una carpeta que no contesta), falta o no coincide. | Si solo no se pudo leer, nada: el servidor la vuelve a leer por si mismo y, si es la ultima confirmada, el volumen deja de estar retenido y RMM recupera lo que tenia; un trabajo que la pide antes hace que la lea en el acto.  Si sigue aqui: **liberar**: la lee entera y, si es la ultima confirmada, la devuelve tal cual (o el siguiente arranque).  Si no lo es, ninguna orden lo sustituye: reponer su imagen buena desde una copia, con el servidor parado; sin ella, sigue retenido.  Si esa imagen es su copia en la nube, el servidor lo dice: de un `CLEAN` se aparta `VOLSER.aws` y el siguiente montaje la trae; un `MOUNTED` se rehace desde ella (4.3.3). |

**Que hacer primero, para no perder datos.**  Volver al ultimo fichero
confirmado (o liberar, si no hubo escrituras cortadas): conserva todo lo que
el volumen tenia confirmado y solo descarta la escritura que se corto.
Sustituir, solo cuando nada de lo que tiene hace falta: sus ficheros se
pierden para z/OS.  En una libreria de RMM, si no se sabe todavia, poner un
`HOLD` (`RMM CHANGEVOLUME VOLSER HOLD`): el volumen espera, y ni RMM lo caduca
ni el servidor lo sustituye.

Un error pasajero al **leer** (sin ficheros abiertos,
un programa de copias o un antivirus con la imagen, un `EIO` de una
unidad de red) falla esa peticion y su sesion, pero no retiene el
volumen: al acabar la sesion se compara la imagen con su huella y queda
`CLEAN`.  Una ultima linea del diario cortada por una caida (un registro
que nunca se contesto) se descarta y se corta al escribir el siguiente;
ya no rechaza el diario.

**Liberar** (`python tools/etape_standalone.py release LIB VOLSER`, de
cualquier libreria, tambien de RMM; o `POST
/api/v1/libraries/LIB/volumes/VOLSER/release {"digest": ...}`, con el
permiso de sustituir): el servidor lee la imagen entera y, si es
exactamente la ultima confirmada, le da un diario nuevo `CLEAN`; no se
pierde nada.  El diario viejo y los restos quedan en
`quarantine/AAAAMMDD-HHMMSSZ-VOLSER-release/` y la liberacion en
`etape-state/.etape-released.jsonl` y en el diario de administracion.  Si
despues de esa confirmacion hubo escrituras que se cortaron (un `RECOVERY`
que viene de un `DIRTY`), la liberacion las descarta y hay que decirlo
(`--discard-uncommitted`, `"discard_uncommitted": true`) **cuando el
trabajo que escribia ya ha acabado**: como en una unidad real, quedan los
ficheros anteriores y el trabajo que escribia fallo.  Si la imagen no es
la ultima confirmada, no se libera: con una cola de escrituras cortadas
vuelve al ultimo fichero confirmado; con otro contenido, un `RECOVERY` o un
`REJECTED` se sustituye, y a un `MOUNTED` o un `CLEAN` se le repone su imagen
buena desde una copia (la tabla).  Lo que queda por hacer en RMM lo dice la
respuesta, como tras una vuelta atras (mas abajo, punto 4).

Si el trabajo cortado estaba **escribiendo encima de ficheros del
volumen** (lo normal en un scratch reutilizado: desde el fichero 1),
liberarlo los devuelve, y pueden ser de un uso anterior, ya caducado, que
RMM y el catalogo quiza ya no tengan.  El servidor lo rechaza, dice cuales
son y solo los devuelve si un operador lo acepta de forma expresa, con el
numero del primero y su nombre (`--overwritten-returns K --operator NOMBRE`;
en la API, `"overwritten_returns": K`; en la web, una casilla).  Si no se
quieren, se sustituye el volumen: en una stand-alone, en el acto (web, en
ese mismo aviso, o `replace`); en una de RMM, con la orden de mas abajo,
cuando RMM lo libera.

Si no se sabe donde empezo la escritura (un volumen cortado con la 0.1.1,
un disco lleno que no dejo anotarlo), se toma el peor caso, el fichero 1.
La ultima linea danada de un diario `REJECTED` pudo ser la de una escritura
asi: cuando pudo serlo, se pide lo mismo.  Lo aceptado queda en
`.etape-released.jsonl`; despues, revisar RMM y el catalogo como tras una
vuelta atras (mas abajo, puntos 1, 3, 4 y 5).

**Volver al ultimo fichero confirmado** (web, o `python
tools/etape_standalone.py rollback LIB VOLSER`, de cualquier libreria,
tambien de RMM; `GET` y `POST
/api/v1/libraries/LIB/volumes/VOLSER/rollback`, con el permiso de
sustituir).  El volumen queda exactamente como en su ultima confirmacion
(el ultimo FSYN que z/OS recibio bien) y vuelve a servicio; lo escrito
despues se pierde.  Nunca ocurre solo: lo pide el operador, y solo
**cuando el trabajo que escribia ya ha acabado**, porque el servidor no
puede saberlo y a un trabajo que siguiera vivo le ocultaria una escritura
perdida.  Son dos pasos:

```
python tools/etape_standalone.py rollback LIB VOLSER
python tools/etape_standalone.py rollback LIB VOLSER --writer-ended --operator ANA
```

El primero solo lee (la imagen entera: en una cinta grande tarda) y dice
que ficheros quedan, que se pierde (que fichero y cuantos bloques se
escribieron despues de la ultima confirmacion) y que habra que hacer en
RMM.  El segundo lo hace y queda anotado, con el nombre del operador, en
`etape-state/.etape-rolledback.jsonl` y en el diario de administracion
(con usuarios, 7, el nombre anotado es el de la clave con la que entra la
herramienta, no el de `--operator`).  La imagen cortada se guarda entera en
`quarantine/AAAAMMDD-HHMMSSZ-VOLSER-rollback/` antes de cambiar nada; es
para mirarla, ninguna orden la devuelve.  Si el servidor cae a mitad, el
volumen sigue retenido o ya ha vuelto: se pide otra vez y acaba.  Hace
falta sitio en disco para una copia de lo confirmado.

El servidor lo rechaza, y no cambia nada, cuando lo que volveria no es
seguro:

- No hay nada confirmado con datos (un scratch nuevo cortado en su primer
  fichero): se sustituye.
- La imagen no empieza por la confirmada: se sustituye.
- Hay mas datos que los del diario, pero el diario no dice que se cortara
  una escritura: es un `etape-state` mas viejo que las imagenes (una copia
  de seguridad mezclada).  Hay que reponer el que va con ellas.
- RMM ya lo ha dado por perdido y su sustitucion esta en marcha, o la
  libreria ya lo tiene como scratch: sus ficheros han caducado y el
  siguiente montaje scratch escribiria encima.
- Su sustitucion esta pedida (mas abajo): antes, cancelar esa orden.

Si el trabajo cortado estaba **escribiendo encima de ficheros del
volumen**, esos ficheros y los que les seguian vuelven.  El servidor los
enumera y pide aceptarlos (`--overwritten-returns K`, el primero de ellos).
Desde el fichero 1 vuelven todos, y pueden ser de un uso anterior del
volumen, ya caducado: aceptarlo solo si son los que se quieren.  Si no se
sabe donde empezo la escritura, se toma el peor caso, el fichero 1.

- **Al ampliar un fichero** (`DISP=MOD`) vuelve como estaba antes del
  trabajo, y con el los que le seguian.  Es el mismo fichero: **no se borra
  de RMM ni del catalogo** (nada de `DELETEDATASET`, punto 1).  Comprobar
  que lo tienen, cerrar el volumen si consta abierto (punto 3) y repetir la
  ampliacion.  Si algo de lo anadido llego a confirmarse, el fichero queda
  con ello e INCOMPLETO (punto 2), y tampoco se borra.
- **Al reescribir la cinta desde el principio** casi nunca llega a tiempo:
  el OPEN de z/OS confirma las etiquetas nuevas, y desde ahi los ficheros
  viejos no existen, como en una cinta real.
- Si el fichero 1 vuelve con otro nombre que el que RMM tiene anotado,
  arreglar RMM (punto 5) antes de que el volumen vuelva a scratch: RMM lo
  rechazaria al montarlo (`EDG4026I`).

Despues, en z/OS, revisar que creen RMM y el catalogo del volumen
(`RMM LISTVOLUME VOLSER ALL`; las autorizaciones son las de *DFSMSrmm
Managing and Using Removable Media*):

1. **El fichero que se corto.**  Lo normal es repetir el trabajo que lo
   escribia.  Si no se va a repetir, el catalogo puede seguir apuntando a
   el (`DISP=(NEW,CATLG)` cataloga tambien cuando el paso acaba mal) y RMM
   tenerlo anotado: `RMM DELETEDATASET 'dsn' VOLUME(VOLSER) FILESEQ(n)
   FORCE` lo quita de los dos.  **Cuidado: quita tambien todos los
   ficheros posteriores del volumen.**  Si el trabajo se repite sobre la
   **misma cinta** y RMM lo rechaza con `EDG4051I` (S413-08:
   `MASTEROVERWRITE(ADD)` no deja reescribir un fichero que RMM tiene
   anotado), ese mismo `DELETEDATASET` lo permite: el fichero vuelve a ser
   nuevo para RMM.
2. **Un ultimo fichero incompleto** (la orden lo dice: la confirmacion
   llego a mitad de el).  No tiene etiquetas de fin: leerlo entero acaba en
   error.  Hay que volver a escribirlo.  Si el trabajo lo estaba ampliando,
   dentro esta lo que tenia antes: no borrarlo de RMM ni del catalogo.
3. **El volumen abierto en RMM.**  RMM no libera un volumen que le consta
   abierto (`EDG2404W`).  Si ya no lo usa nadie: `RMM CHANGEVOLUME VOLSER
   CLOSE`.
4. **Lo que el servidor dejo en RMM.**  La respuesta da los mandatos
   exactos, los que hagan falta y en su orden, y que mirar antes (la web los
   deja listos para copiar).  ETAPE no los manda: que hacer al liberar un
   volumen es politica de RMM.
   - **Si RMM ya lo esta liberando** (*pending release* en `RMM LISTVOLUME
     VOLSER`), el siguiente proceso de expiracion lo pasa a scratch y lo que
     tiene se pierde.  Recuperarlo antes, en este orden: `RMM CHANGEVOLUME
     VOLSER REPLACE(NO)`, si iba a sustituirse; `... RETPD(n)`, con n los
     dias que aun debe guardarse (o `EXPDT(aaaa/ddd)`); y solo entonces
     `... HOLD`, que RMM rechaza antes de eso.  `REPLACE(NO)` solo no lo
     conserva, y no cambia la accion que tiene al liberar: despues, tambien
     el mandato que sigue.  El servidor pudo listarlo hace media hora: si la
     respuesta dice que se mire antes, mirarlo.
   - `... RELEASEACTION(SCRATCH)`, si lo habia marcado para sustituir.  El
     servidor no sabe que accion tenia el volumen: toma `SCRATCH`; si era
     otra (`RETURN`), dar esa.  Darlo antes de repetir el trabajo: hasta
     entonces RMM, en modo `PROTECT`, no deja escribir en el volumen
     (`EDG4059I`, y el trabajo acaba con `S413-08`).
   - `... ERROR(WRITE(n)) FORCE`, que quita el error de escritura que anoto.
     Sin el, el siguiente EXPROC lo marcaria otra vez para sustituir
     (`REPLACE(PERM(1))`, lo que hace RMM sin una politica propia).
   - **Un EXPROC que paso mientras estaba retenido** pudo ponerle ya, por ese
     error, `REPLACE` como accion al liberar, y el servidor puede no saberlo: no
     lista otra vez un volumen que guarda con su `HOLD`.  La respuesta lo avisa.
     Despues de quitar el error, mirarlo con `RMM LISTVOLUME VOLSER`; si dice
     `Replace = Y` en `Action on release`: `RMM CHANGEVOLUME VOLSER
     RELEASEACTION(SCRATCH)`.  Con esa accion, RMM no deja que ningun trabajo
     escriba en el, y al caducar no lo pasa a scratch.
   - `... HOLD`, si lo quito una marca del servidor (la de una version anterior,
     que se lo quitaba a un `DIRTY`), o si han vuelto
     ficheros y RMM no lo tiene: darlo enseguida.  Con `rmm_agent` encendido, el
     que quito su marca lo pone tambien el servidor, en unos minutos; si un
     trabajo tiene el volumen montado, cuando acabe.
   - **Un `HOLD` que sigue puesto.**  El servidor quita el que puso cuando el
     volumen ha vuelto a servicio.  Lo deja, y lo dice en la respuesta y en su
     log, si no le consta haberlo puesto (cayo justo entonces), si RMM ha
     cambiado el volumen despues, o si RMM lo tenia como scratch y han vuelto
     ficheros suyos: sin ese `HOLD`, RMM lo entregaria, antes o despues,
     y se escribiria encima.  Cuando ya no haga falta: `... NOHOLD`.  En el
     ultimo caso, si no hace falta ningun fichero del volumen, tambien `...
     RELEASEACTION(SCRATCH)` y `RMM DELETEVOLUME VOLSER RELEASE`; si un trabajo ha
     escrito otro despues, no: `RELEASE` suelta el volumen entero, y con `NOHOLD`
     basta para que RMM lo guarde hasta su fecha.
   - **Vuelven ficheros y RMM tiene el volumen como scratch.**  RMM lo entrega y
     se escribe encima.  La respuesta lo avisa si es asi o si el servidor no lo
     sabe (`rmm_agent` apagado, sin listar desde que arranco o desde el corte, o RMM
     rechazo su `HOLD`): mirarlo enseguida con `RMM LISTVOLUME VOLSER` y, si es
     scratch, `RMM CHANGEVOLUME VOLSER STATUS(USER) HOLD`.  Con `rmm_agent`
     encendido, el servidor lo mira otra vez y lo hace el, normalmente en un
     minuto.
   - **No vuelve ninguno, y RMM tenia el volumen como scratch.**  Si RMM no
     tiene ningun data set en el, el servidor se lo devuelve en unos minutos
     (`NOHOLD` y `DELETEVOLUME RELEASE`).  Una cinta scratch ya usada conserva en
     `RMM LISTVOLUME` los data sets de su ultimo uso: a esa solo le quita el
     `HOLD`, y sigue en `USER` hasta la fecha que RMM tiene para ella.  Para no
     esperar: `RMM DELETEVOLUME VOLSER RELEASE`.  Si
     mientras estuvo retenido paso un proceso de expiracion, RMM pudo marcarlo
     para sustituir, por el error de escritura que el servidor anoto; entonces no
     pasa a scratch.  Mirarlo a los pocos minutos: si esta *pending release* con
     `REPLACE` como accion pendiente, `RMM CHANGEVOLUME VOLSER REPLACE(NO)`, que
     RMM no admite antes.
5. **Los ficheros que vuelven** (`--overwritten-returns`).  Al escribir
   encima de un fichero, RMM lo descataloga con todos los posteriores del
   volumen (`UNCATALOG(Y)`, lo que toma por defecto en modo PROTECT).
   Volver a definirlos en RMM y en el catalogo los que hagan falta.  Si son
   de un uso anterior de la cinta, RMM tiene anotado en su lugar el fichero
   del trabajo cortado, y hasta arreglarlo tampoco deja leerlos (S413-08:
   `EDG4029I` el primero, `EDG4038I` los que siguen).  En este orden: `RMM
   DELETEDATASET 'dsn' VOLUME(VOLSER) FILESEQ(1) FORCE`, con el nombre del
   cortado, y por cada fichero, desde el primero, `RMM ADDDATASET 'dsn'
   VOLUME(VOLSER) FILESEQ(n) FORCE`, con el nombre completo: el servidor solo
   ve los 17 ultimos caracteres, los de la etiqueta.
6. **Un conjunto de varios volumenes** queda incompleto: la orden es de un
   solo volumen.

**Sustituir** (stand-alone; web o `replace`, que tambien toma un
`RECOVERY` o un diario rechazado): queda una imagen nueva, y la vieja, con
su diario, va a `quarantine/AAAAMMDD-HHMMSSZ-VOLSER/`.  Para z/OS se
pierde; el fichero se guarda alli `quarantine_days` o, sin ese limite,
hasta que se borra a mano (6.3).  Si falla (otro programa tiene abierta la
imagen, el disco lleno), la respuesta lo dice y la orden queda dada: el
servidor lo reintenta cada minuto.

**En una libreria de RMM** el volumen se sustituye cuando RMM lo libera:
queda una imagen nueva y la vieja va a la cuarentena, igual que arriba.  Lo
hace el flujo de RMM (`rmm_agent`): un `DIRTY`, el solo; un `RECOVERY` o un
`REJECTED`, solo si el operador lo pide (web, **Sustituir con RMM**, o la
herramienta; `POST /api/v1/libraries/LIB/volumes/VOLSER/replace` con
`{"digest": ...}` y, para cancelar, ademas `"cancel": true`):

```
python tools/etape_standalone.py replace LIB VOLSER
python tools/etape_standalone.py replace LIB VOLSER --operator ANA
python tools/etape_standalone.py replace LIB VOLSER --cancel --operator ANA
```

El primero solo dice como esta.  El segundo lo pide: el flujo pone en RMM
`RELEASEACTION(REPLACE) NOHOLD` y espera a que RMM lo libere con sus
reglas; si el volumen es parte de un conjunto, RMM decide por el conjunto.
Para no esperar, si lo que tiene ya no vale: `RMM DELETEVOLUME VOLSER
RELEASE`; el servidor lo ve en media hora como mucho
(`pending_every_seconds`, 4.2), o en un minuto si se repite la orden.  **Si
RMM no tiene ningun data set en el, no hay espera**: se sustituye en minutos
y puede no haber tiempo de cancelarla.  (Una cinta scratch ya usada si espera:
`RMM LISTVOLUME` conserva los data sets de su ultimo uso.)  (Un `DIRTY` si espera, si un operador
recupero antes ficheros suyos que RMM no conoce: abajo, `RETURNED`.)  La orden
queda, con el nombre del operador, en `etape-state/.etape-replace-orders.jsonl`.

El tercero la cancela mientras RMM no lo haya liberado: el volumen sigue
retenido, y la respuesta da los mandatos que dejan RMM como estaba (arriba,
punto 4: darlos cuanto antes, porque RMM puede estar liberandolo ya).
Mientras hay una orden, el volumen no se libera ni vuelve atras.

**Un `HOLD` de la instalacion.**  Dice que lo que tiene el volumen no debe
caducar, y el servidor no lo quita nunca: con uno puesto, el volumen no se
marca ni se sustituye.  De un `RECOVERY` o un `REJECTED` se rechaza la orden;
un `DIRTY`, que el flujo sustituye solo, espera (`waiting`: `HOLD`).

- *Si lo que tiene puede caducar*, quitarlo: `RMM CHANGEVOLUME VOLSER
  NOHOLD`.  La orden de un `RECOVERY` o un `REJECTED` se pide otra vez al
  minuto.  Un `DIRTY` sigue solo: el servidor lo ve en media hora como mucho
  (`pending_every_seconds`, 4.2), tambien si se quito con el servidor parado.
  Para no esperar, `replace LIB VOLSER --operator`: contesta que no hace falta
  una orden, y mira el volumen cada minuto durante un cuarto de hora.  Antes de
  marcarlo le pone un `HOLD` suyo, que quita la marca.
- *Si no*, dejarlo.  El volumen sigue retenido, sin tomar ninguna unidad;
  para usar otra vez lo que tiene, volver al ultimo fichero confirmado: el
  `HOLD` se queda como estaba.

El servidor solo toma por suyo el `HOLD` que tiene anotado.  Si cae, o pasa el
servicio al otro nodo, entre ponerlo en RMM y anotarlo, o si ETAPESRV acaba
con la marca mandada y sin contestar, el volumen espera como con uno de la
instalacion: si nadie puso ninguno, quitarlo igual, y sigue.

Con `rmm_agent` apagado el servidor no ve lo que pasa en RMM.  Antes de
encenderlo otra vez, mirar los `HOLD` puestos mientras tanto en volumenes que
han vuelto a servicio: si el servidor habia puesto ahi uno suyo antes, toma
por suyo el de ahora y lo quita.

Las versiones anteriores si se lo quitaban a un `DIRTY`, al marcarlo: a uno
que ya estaba marcado (`step`: `mark`) al poner esta version, RMM puede
liberarlo.  Para conservarlo, volver al ultimo fichero confirmado y dar los
mandatos de la respuesta, que incluyen ese `HOLD`.

Si no avanza, la web y `GET /api/v1/retained` (`replacement`) dicen en que
paso esta (`step`) y el ultimo error de RMM (`error`):

- *Abierto en RMM* (`waiting`: `OPEN`): cerrarlo (arriba, punto 3).
- *Con un `HOLD` que no es del servidor*, o que no sabe si lo es porque RMM ha
  cambiado el volumen despues (`waiting`: `HOLD`, tambien antes de pedirla y
  en un `DIRTY`): quitarlo, si lo que tiene puede caducar (arriba).
- *Marcado, y alguien ha cambiado despues su accion al liberar en RMM*: el
  servidor lo marca otra vez solo, y su log lo dice.  Para no sustituirlo,
  cancelar la orden.
- *RMM no lo conoce* (`LISTVOLUME RC 12 reason 18`): darlo de alta como los
  demas (6.1).
- *Con ficheros que un operador recupero antes y que RMM no conoce* (`waiting`:
  `RETURNED`, un `DIRTY`): el servidor no lo sustituye solo; tampoco mientras
  siga puesto el `HOLD` que los guarda.  Volver atras otra
  vez o, si no hacen falta, `RMM CHANGEVOLUME VOLSER NOHOLD` (si tiene un
  `HOLD`), `RMM CHANGEVOLUME VOLSER RELEASEACTION(REPLACE)` y `RMM DELETEVOLUME
  VOLSER RELEASE`; el servidor lo ve en media hora como mucho y lo sustituye.
- *Con una vuelta atras que no acabo* (`waiting`: `ROLLBACK`, un `DIRTY`):
  pedirla otra vez.  Mientras tanto el servidor no lo sustituye, durante un dia
  desde que se pidio.
- *`rmm_agent` apagado* (`agent`: `false`): encenderlo (4.2).

Antes de volver a una version anterior del servidor, cancelar las ordenes
abiertas, dar esos mandatos y esperar a que el paso (`step`) de cada volumen
cuya orden se cancelo sea `hold` (`observed`, si tiene un `HOLD` de la
instalacion) antes de parar el servidor: la version anterior no lee las
ordenes, y el volumen se quedaria marcado en RMM y sin su `HOLD`.  Y un
`DIRTY` que espera por un `HOLD` de la instalacion, volver antes a su ultimo
fichero confirmado, o dejar `rmm_agent` apagado: la version anterior se lo
quita.

**En la web** (Retenidos), cada volumen con su estado, el motivo y que
hacer, en palabras: los da `GET /api/v1/retained`, que ademas del diario
dice de cada uno `standalone` (si su libreria es stand-alone) y
`reason_code`: `WRITE_CUT` (`DIRTY`), `COMMIT_FAILED` (`RECOVERY`),
`LEDGER_DAMAGED` (`REJECTED`), `LEDGER_UNREADABLE` (el diario no se pudo
leer), `SESSION_ENDED` (el servidor lo retuvo al perder la sesion que lo
tenia montado),
`IMAGE_NOT_VERIFIED` (`MOUNTED` o `CLEAN`: al arrancar, la imagen no se
pudo comprobar contra la ultima confirmada, porque falta, no se pudo leer
o no coincide; un `MOUNTED` es el de un servidor que paro con la cinta
montada) u
`OTHER`.  Los botones, con el permiso de sustituir, son los que dice el
servidor en `remedies`: lo que aceptaria ahora, segun lo mismo que mira
cuando recibe la orden.  Una lista vacia: ahora no se le puede pedir nada (por
ejemplo, otra orden tiene el volumen, o su carpeta no contesta).  **Volver
atras** (`rollback`: hubo escrituras
cortadas; ensena lo que se pierde, pide marcar que el trabajo que escribia
ya acabo, aceptar los ficheros que vuelven, si los hay, y escribir el
VOLSER); **Liberar** (`release`: la imagen mide lo que media en su ultima
confirmacion; si hay escrituras sin
confirmar, la web pide marcar que el trabajo que escribia ya acabo, que
es `discard_uncommitted`, y, si volverian ficheros que ese trabajo pisaba,
los ensena y pide aceptarlo o sustituir el volumen);
**Sustituir** (`replace`), en una libreria stand-alone, un `DIRTY`, un
`RECOVERY` o un `REJECTED` (hay que escribir el VOLSER), y, en una de RMM,
**Sustituir con RMM** (`order`: un `RECOVERY` o un `REJECTED`; hay que escribir
el VOLSER) y **Cancelar la orden** (`cancel`), mientras se pueda.  Aun asi una
orden puede acabar en 409: lo que solo se sabe leyendo la imagen entera se
mira al pedirla, y con un `HOLD` de la instalacion la sustitucion se ofrece y
se rechaza hasta que se quite.  Los mandatos de RMM que quedan
por dar tras una de estas ordenes se muestran al acabar, para copiarlos, con
lo que hay que mirar antes.
Un enlace abre la auditoria de ese volumen.

**Comprobar la imagen** (la lista de volumenes de una libreria, con el
permiso `volume.verify`; `POST /api/v1/libraries/LIB/volumes/VOLSER/verify`):
el servidor lee la imagen entera y la compara con la huella confirmada de
su diario.  `ok`: coinciden.  `mismatch`: no coinciden; se anota en el
log y en `etape-state/.etape-scrub-mismatch.jsonl`, y el siguiente
montaje la rechaza (el volumen queda retenido, como una imagen danada).
`skipped`: no se lee (montado, tomado por otra orden, sin diario porque nunca
se monto, no `CLEAN`, o cambiado mientras se leia).  No cambia la imagen ni el
diario.

**El repaso periodico** (`image_scrub`, 4.2; apagado si falta) hace esa
misma comprobacion solo, sin que nadie la pida: un hilo para todas las
librerias lee una a una las imagenes cuyo diario esta `CLEAN`, primero la
que lleva mas tiempo sin repasar, y vuelve a cada una pasados `days` dias.
Lee por trozos, y entre uno y otro espera lo que haga falta: tampoco dentro
de una imagen grande pasa de `mb_per_second`.  Se salta un volumen montado,
retenido o tomado por otra operacion del servidor, y descarta la lectura si
la imagen cambia mientras la lee.  Al parar el servidor, o al pasar el turno
al otro nodo, deja la imagen a medias en el acto y empieza por ella la
proxima vez.  Tambien la suelta cuando la pide un montaje o una orden que la
mueve (devolver a scratch, recuperar su espacio, sacarla a la nube), que la
espera menos de un segundo.
Un error no para el repaso.  Una imagen o un diario que no se lee deja fuera
solo a su volumen, sean cuantos sean: el log lo dice una vez (`ETAPE image
scrub: the image of ... could not be read`, 10 volumenes por libreria como
mucho) y se vuelve a probar en cada vuelta.  Si lo que no contesta es la
carpeta, el resto de su libreria espera a la vuelta siguiente y las demas
siguen.
Una
imagen que no coincide se anota en el log (`ETAPE image scrub: ... does
not match its committed evidence`), en
`etape-state/.etape-scrub-mismatch.jsonl` y como evento
`image_scrub_mismatch` en la salida estandar, y el siguiente montaje la
rechaza.  Lo ya repasado queda en `etape-state/.etape-scrub.json`: un
reinicio sigue donde iba.  Nunca cambia una imagen ni un diario.

Como va, por libreria, lo da la API en `image_scrub` de `GET
/api/v1/libraries` y de `GET /api/v1/libraries/{name}` (`null` sin repaso):
cada cuantos dias y a cuantos MB por segundo (`days`, `mb_per_second`), los
volumenes repasados y los que aun no (`checked`, `never_checked`), la hora
del repaso mas antiguo (`oldest`), los que no coinciden (`mismatches`), el
ultimo de ellos (`last_mismatch`: volumen y hora), si es la primera vuelta
(`first_round`), si va con retraso (`late`) y que volumen lee ahora
(`reading`).  Las metricas `etape_library_image_scrub_*` (8.2) dicen lo mismo
sin nombrar un volumen.  Va con retraso cuando el repaso mas antiguo tiene mas
de dos veces `days` dias, y no durante la primera vuelta: es la alerta
`image.late` (8.3).  Una imagen que ya no se puede leer envejece y acaba
siendo esa alerta, y la que no se leyo nunca sigue en `never_checked`; un
volumen cuyos ficheros se quitaron de la carpeta no cuenta.
Para saber que valores hacen falta: `mb_per_second` por
86400 y por `days` tiene que ser mas que lo que ocupan las cintas (20 MB por
segundo son 51 TB en 30 dias).

### 6.6 Capacidad del cartucho

La capacidad de un cartucho es el fin de cinta logico: desde ahi cada
escritura acaba con Unit Exception y z/OS cambia de volumen como con una
unidad real.  El fin fisico esta 1/16 mas alla, y al menos 8 MiB: ese es
el sitio para lo que ya va de camino cuando llega el aviso, en una
capacidad a medida pequena.  Un programa que ignora el
aviso y llega ahi recibe un error de fin de cinta (`IEC215I 714-0C` en el
CLOSE).  El fin de un cartucho cuenta todo lo que tiene, tambien lo de
montajes anteriores (un DISP=MOD).  Esos 8 MiB son del
fin que dice el servidor; ETAPESRV cuenta ademas cada montaje con su
dieciseisavo.  Por eso una capacidad a medida no debe bajar de 16
bloques maximos de la unidad (unos 1 MB en 3480 y 3490E, 4,2 MB en
una 3590): con menos, un solo bloque puede pasar los dos fines a la
vez y el trabajo acaba con error en vez de cambiar de volumen.

Cada medio tiene la capacidad de la tabla de IBM (OAM, idao300 cap. 2),
en bytes decimales como la escribe IBM:

| Unidad (`drive_type`) | MEDIA1 (CST) | MEDIA2 (ECCST) | MEDIA3 (HPCT) | MEDIA4 (EHPCT) |
|---|---|---|---|---|
| 3480 | 200 MB | | | |
| 3490E | 400 MB | 800 MB | | |
| 3590 (la 3590-1) | | | 10 GB | 20 GB |

Una libreria puede dar a un medio una capacidad a medida, como una libreria
de cintas virtual presenta volumenes mayores que el cartucho: `"capacity": {"MEDIA2":
4000000000}` (de 0, sin limite, a 4 TB).  z/OS sigue viendo el mismo
medio.  `capacity_bytes` (4.2) es otra forma de dar la del medio base.

El driver cuenta en 64 bits: una capacidad
de hasta 4 TB vale tambien con compresion.

## 7. API y web de administracion

### 7.1 Acceso

- Web: `http://127.0.0.1:3495/ui/` (o el puerto de `--api-port`), en
  espanol e ingles.  API: `/api/v1/` en el mismo puerto.
- Pantallas: Puesta en marcha (cada paso de la instalacion, comprobado),
  Resumen, Alertas (8.3), Librerias (y el detalle de cada una con sus
  volumenes), Unidades, Retenidos, Auditoria, Cambios (el diario de administracion),
  Configuracion, Sistemas, Usuarios, Servidores y Acerca de.
- La web va ya construida (`web/dist`) y la sirve el propio servidor: no
  hace falta Node.js ni otro servidor web.  Solo quien la cambia la vuelve
  a construir (`npm ci && npm run build` en `web/`).
- El servidor sirve la web siempre entera: la tiene en memoria y toma una
  nueva, sin reiniciar, cuando estan todos los ficheros que nombra
  `web/dist/etape-web.json` (nombre, tamano y SHA-256); mientras se copia o
  se construye sigue con la anterior.  Al arrancar con una copia incompleta
  responde 404 "The web is not complete" y el log del servidor dice que
  ficheros faltan o no son los suyos: volver a copiar `web/dist` entera.
  Las cintas y la API no dependen de ello.
- Desde otra maquina: un tunel SSH o la API en la red con TLS
  (`INSTALL.md`, 5.1; 7.4).
- **Renovar el certificado de la API, sin reiniciar.**  Copiar el certificado
  nuevo y su clave sobre los mismos ficheros (`--api-tls-cert` y
  `--api-tls-key`), en cualquier orden.  El servidor los mira cada 30
  segundos: las conexiones siguientes usan el nuevo y las abiertas siguen.  El
  log lo dice: `ETAPE: THE MANAGEMENT API USES ITS NEW CERTIFICATE, GOOD UNTIL
  ...`.  Si el nuevo no vale (la clave no es la suya, tiene contrasena, ha
  caducado, o el fichero esta a medias) sigue el de antes, y a los dos minutos
  lo dicen el log y la alerta `certificate.refused` (8.3).  La clave va sin
  contrasena; el fichero del certificado puede llevar detras los intermedios,
  cuya fecha no mira nadie.  En un contenedor, montar la carpeta de los
  certificados y no cada fichero: uno montado solo no cambia cuando se
  sustituye.
- `GET /api/v1/status` dice, ademas del estado de las librerias, las sesiones y
  el disco: `listener`, donde escucha ETP2 (`host`, `port` y `loopback_only`,
  cierto si solo escucha en el loopback y z/OS no puede conectar nunca; `null`
  antes de que escuche); en `systems`, las `addresses` de cada sistema;
  `restart_commands`, las ordenes de reinicio de esta instalacion (`service`,
  4.2; `[]` sin ellas); `scratch_supply`, el aviso de pocas scratch (6.4); y
  `store_id`, la identidad del almacen de este servidor: los mismos 32
  hexadecimales que z/OS dice en `ETAP617I ... STORE` (`F ETAPESRV,SERVER`, 5),
  para comprobar que la STC habla con este almacen y no con otro.  Tambien
  `instance`, el nombre de este servidor (`--instance-name`, 4.1), y `alerts`,
  cuantas hay activas, de que gravedad, y cuantos destinos fallan (8.3);
  `certificates`, los certificados que usa este servidor (`use`), hasta cuando
  vale cada uno (`ends`, `days_left` y `state`: `ok`, `ending` con 30 dias o
  menos, `ended` o `unknown`) y, en `problem`, por que no esta en servicio lo
  que hay ahora en sus ficheros; y `libraries_missing`, los nombres de las
  librerias sin servicio (4.3.2).  Los volumenes montados, aqui y en las
  librerias, son los que una sesion de z/OS tiene montados ahora.
- De diagnostico, en cada libreria de `GET /api/v1/libraries` (contadores
  desde el arranque del servidor, para soporte; pueden cambiar de una
  version a otra): `mount_hash`, los montajes de escritura que tomaron la
  huella guardada de la imagen (`kept`) o tuvieron que leerla (`read`); y
  `fsyn`, con `sync.write_through`, las confirmaciones de escritura
  anexadas a la imagen (`append`) o hechas en una imagen nueva
  (`candidate`) y los bytes escritos segun llegaban
  (`write_through_bytes`).
- `GET /api/v1/setup` (permiso de ver): lo que el instalador dejo en la
  carpeta `zos` junto a `etape.json`.  `zos_folder` (la carpeta, o `null`
  si no existe), `files` (el texto de `ETAPECFG.txt` y `ETAPTEST.jcl`,
  si son ficheros ASCII de 16 KB como mucho) y `present` (los nombres de
  los ficheros de la carpeta).  La pagina Puesta en marcha ensena asi el
  ETAPECFG que escribio el instalador y su trabajo de prueba.  Nunca da un
  error: sin carpeta, `null`, `{}` y `[]`.
- Un programa que llama a la API codifica los nombres de una ruta, como en
  cualquier URL: la libreria `LIB@1` es `/api/v1/libraries/LIB%401`.
- Sin token, para la supervision: `GET /api/v1/health` (el proceso
  contesta: vivo) y `GET /api/v1/ready`, que da 200 `{"status": "ready"}`
  solo cuando el servidor puede servir cintas ya (ETP2 escucha, la
  primera libreria esta abierta y, con `ha`, este nodo tiene la epoca en HELD,
  su permiso de escritura vivo y ningun drenaje) y si no 503
  `{"status": "not ready", "reasons": [...]}`.  Otra libreria sin servicio
  (4.3.2) no lo quita: `libraries_missing` dice cuantas son.  Un balanceador o un
  orquestador manda el trafico por `/ready` y reinicia por `/health`: un
  nodo en espera esta vivo pero no listo.  La API de un nodo de alta
  disponibilidad (`--ha-port`) tambien contesta `/api/v1/ready`, 200 solo
  en el nodo que sirve.  `python tools/etape_health.py` (o `--ready`) las
  pregunta y acaba con 0 o 1; la imagen de Docker la usa como
  HEALTHCHECK.
- Con un token propio, para un programa de supervision: `GET /metrics` (8.2).
- La interfaz usa Carbon, el sistema de diseno de IBM ("IBM's
  enterprise-ready, open-source design system, shaped by the IBM Design
  Language", carbondesignsystem.com; licencia Apache 2.0): el lenguaje
  visual de las herramientas de IBM Z, pensado para aplicaciones
  empresariales, y la imagen profesional que buscamos para el producto.
  Usarlo no implica que ETAPE sea un producto de IBM ni que IBM lo
  respalde.

### 7.2 Modos de autenticacion

- **Token**, la clave unica (mientras no hay usuarios): la API pide `Bearer`
  con el contenido de `.etape-api-token` y ese token tiene todos los permisos.
  Solo para una instalacion local de una persona.  En Windows el fichero tiene
  los permisos de su carpeta: quien puede leerlo, en `INSTALL.md`, 5.3.
- **Usuarios** (desde el primero, y ya siempre: 7.2.2): cada persona entra con
  su usuario y contrasena (7.2.1); la sesion caduca a los 30 minutos sin
  actividad del usuario o a las 12 horas.  Las herramientas usan **claves de
  servicio** (7.4.2).

**Los intentos fallidos.**  5 seguidos de un usuario desde una direccion lo
bloquean desde ella 15 minutos (lo guarda el servidor en marcha), y 50 desde
cualquiera, para todas, 5 minutos; "Desbloquear" en Usuarios quita los dos.
Los fallos de uno no cierran la puerta a otro que llega de la misma direccion
(un tunel SSH, un proxy, un contenedor): quien no esta bloqueado entra con su
contrasena.  Con 10 fallos en 10 minutos, o 20 en 6 horas si no han acabado, de
quien sean, hay una alerta, `login.failures` (8.3).

**La inactividad.**  La web pide datos cada pocos segundos, pero eso no es
actividad.  El navegador mide la del usuario (teclado, raton, rueda,
pantalla tactil) y cierra la sesion, tambien en el servidor, poco antes
de que el servidor la acabe: a los 28:50 de la ultima entrada.  2 minutos
antes (a los 26:50) avisa, con un boton para seguir; lo que no se haya
guardado en un dialogo abierto se pierde.  Una entrada tras mas de un
minuto sin una peticion que renueve la sesion manda una enseguida (un
`GET /api/v1/me`), para que una tecla seguida de ocultar la pestana
tambien la renueve.  Las pestanas del mismo
navegador con la misma sesion (una pestana duplicada) comparten la
actividad: la que se usa no deja que otra la cierre.  El servidor sigue
mandando: un GET que la web manda sin actividad del usuario en el ultimo
minuto lleva la cabecera `X-ETAPE-Background: 1`, y entonces no renueva
la sesion; una peticion del usuario si la renueva.  La cabecera solo vale
en un GET y solo para una sesion: una clave de API no caduca por
inactividad y su ultimo uso se anota siempre.  Las 12 horas de una
sesion la acaban aunque este en uso, sin aviso antes: el usuario vuelve
a entrar.

La API valida cada operacion por el rol, llegue de la web o de un programa:
lo que el rol no permite se rechaza (403) y queda en el diario.

#### 7.2.1 La contrasena

- Tiene 12 caracteres o mas; `min_password` de `security` (4.2) pide mas.  Vale
  cualquiera, tambien los espacios: una frase de varias palabras es mejor que
  una palabra con signos.
- No es el nombre del usuario, tampoco con cifras, signos u otra palabra obvia
  detras, ni una de las mas obvias (repetir un caracter, seguir el teclado,
  `password` y parecidas).
- **La que pone otro se cambia en la primera entrada.**  La de un usuario nuevo y
  la que restablece un administrador las conoce quien las escribio.  Hasta que su
  usuario la cambia, la API no le deja hacer otra cosa: la web la pide al entrar,
  y un programa recibe 403 con `"change_password": "given"`.  Con
  `etape_users.py add` o `passwd`, `--own` dice que la escribe su propio dueno.
- **Caducidad**, solo si se pide: con `password_days` en `security` (0 por
  defecto, nunca), una contrasena mas vieja hay que cambiarla en la siguiente
  entrada, igual (`"expired"`).  Una sesion abierta no se corta.
- Las claves de API siguen en los dos casos: son de programas.

Al subir `min_password` no se pide nada a quien tiene una mas corta: vale desde el
siguiente cambio.

#### 7.2.2 La clave unica y los usuarios que faltan

El primer usuario deja en el `etape-state` de la libreria principal una marca,
`.etape-has-users`.  Desde entonces la clave unica no abre nada, aunque falte el
fichero de usuarios (borrado, o una copia restaurada a medias).  En ese caso no
entra nadie: la API contesta 503 con el motivo, el log lo dice (`ETAPE management
API: The users of this server are gone ...`) y hay una alerta, `users.missing`.
**Las cintas siguen**: no dependen de la API.  Con la API en otra direccion que el
loopback (`--api-host`) es igual: el servidor arranca y no abre nada.  Para volver a
entrar, una de las dos:

- **Recuperar el fichero.**  Con el servidor parado (2.2), poner `admin/etape-users.db`
  de la copia de seguridad (4.3), con su dueno y sus permisos, y arrancar.
- **Empezar otra vez.**  En la maquina del servidor, `python tools/etape_users.py
  --config FICHERO add NOMBRE --role admin-seguridad --own`: vale en el acto, sin
  reiniciar.  Despues, desde la web, los demas; y a cada herramienta, su clave nueva
  (7.4.2), que las de antes estaban en el fichero perdido.

**Un fichero que esta y no se puede leer** (un disco que falla, una copia que no
acabo) es lo mismo, con otro motivo: `The file of the users, etape-users.db, is damaged`
o `... cannot be read now`, la misma alerta y las cintas siguen.  Se recupera el de la
copia, como arriba.  Sin copia: con el servidor parado, apartar `admin/etape-users.db`
(con su `-wal` y su `-shm`), arrancar y empezar otra vez.

**Volver a la clave unica a proposito**, en una instalacion de prueba: con el
servidor parado, quitar `.etape-has-users` y `admin/etape-users.db` (con su `-wal` y
su `-shm`) y arrancar.  Se pierden los usuarios y sus claves.

**Prohibirla.**  Con `"security": {"single_key": false}` (4.2) la clave unica no abre
la API tampoco cuando no hay ningun usuario: es 503 hasta que se crea el primero con
`etape_users.py`.  Recomendado en produccion.  Las dos ordenes del relevo
planificado de un nodo de alta disponibilidad usan el contenido del fichero del token,
como antes (4.4).

### 7.3 Roles

| Rol | Puede |
|---|---|
| `consulta` (Consulta, en la web) | Ver todo lo que no es auditoria ni diario de cambios |
| `operador` (Operador) | Ver, leer la auditoria, devolver volumenes a scratch (stand-alone) y recuperar uno devuelto por error (6.3.1), aprobar sustituciones, volver atras, liberar y sustituir volumenes retenidos (6.5), comprobar una imagen, ordenar las copias de la nube (4.3.3) y enviar una alerta de prueba (8.3) |
| `admin-librerias` (Administrador de librerias) | Ver, auditoria y diario, anadir volumenes, crear, modificar y eliminar librerias, comprobar una imagen, ordenar las copias de la nube (4.3.3) y enviar una alerta de prueba (8.3) |
| `admin-seguridad` (Administrador de seguridad) | Ver, diario, gestionar usuarios y servidores registrados, reiniciar o parar el servidor (2.4) (no toca ninguna cinta: para trabajar con cintas, otro usuario con `operador` y `admin-librerias`) |
| `auditor` (Auditor) | Ver, auditoria y diario de cambios y comprobar una imagen |

Cuando a un usuario le falta un permiso, la web dice que rol hace falta
para esa accion; la API rechaza la peticion (403) aunque se mande a mano.

### 7.4 Usuarios

Se gestionan en la maquina del servidor con `tools/etape_users.py`, que
trabaja sobre el fichero de usuarios (es tambien el acceso de emergencia;
la configuracion, `--config FICHERO` o la variable `ETAPE_CONFIG`; `--role` se repite para dar varios roles, `--password-stdin`
lee la contrasena de la entrada y `--own` dice que la escribe su propio dueno, 7.2.1):

```
python tools/etape_users.py --config FICHERO add NOMBRE --role admin-seguridad --own   el primero, uno mismo: pide la contrasena dos veces
python tools/etape_users.py --config FICHERO key NOMBRE --file <fichero del token>     clave de servicio para las herramientas
python tools/etape_users.py --config FICHERO keys NOMBRE                               sus claves y su ultimo uso
python tools/etape_users.py --config FICHERO revoke-key NOMBRE ID                      una sola (el ID, el de keys)
python tools/etape_users.py --config FICHERO list | roles | passwd | disable | enable | unlock | revoke-keys
```

`passwd` hace lo mismo que "Restablecer la contrasena" en la web: acaba las sesiones
del usuario y las claves que se hizo el mismo, porque puede conocerlas quien tenia la
contrasena de antes.  Las de `key`, de las herramientas, siguen, y la orden lo dice.

Sin `--config` ni `ETAPE_CONFIG` la herramienta lo dice en una linea y
acaba con el codigo 2.  Como root en Linux, sobre una instalacion cuyos
datos son de otro usuario (la cuenta `etape` del servicio de systemd), lo
que crea (la base de usuarios y sus diarios, el diario de administracion,
un fichero de clave) pasa al dueno de la carpeta, para que el servidor lo
pueda seguir escribiendo.

El primer `add` pasa la API a modo usuarios y el token deja de valer: las
herramientas siguen funcionando cuando `key` escribe una clave de servicio
en el fichero del token.  Despues, el `admin-seguridad` da de alta a los
demas desde la web (Usuarios).

**Los usuarios de la instalacion guiada** (`INSTALL.md`, instalacion
rapida):

- El administrador (`admin` por defecto): solo `admin-seguridad`, que no
  toca cintas (separacion de funciones).
- El de operacion, si se pidio (`operador` por defecto, o `operator` en
  una instalacion en ingles): `operador` y `admin-librerias`, el que
  trabaja con librerias y cintas.  Si no se hizo, el administrador lo crea
  en la web: Usuarios, Nuevo usuario (la pagina Puesta en marcha lo
  recuerda en su paso "Usuario para operar").
- `etape-tools`, la cuenta de las herramientas del servidor
  (`etape_standalone.py`, `etape_diag.py`...): `operador` y
  `admin-librerias`, sin contrasena de uso; entra solo con su clave de
  servicio, que no caduca, en el fichero del token (como cambiarla: 7.4.2).  La web la marca como
  "Herramientas del servidor" y avisa antes de desactivarla o de revocar sus
  claves: las herramientas recibirian 401 hasta darle otra en la maquina
  del servidor (`python tools/etape_users.py --config FICHERO key
  etape-tools --file <fichero del token>`).

Acceso desde otras maquinas:

- Un tunel SSH, sin cambiar nada: `ssh -L 3495:127.0.0.1:3495
  usuario@servidor` desde el PC del administrador y
  `http://127.0.0.1:3495/ui/` en su navegador (el instalador da la orden
  rellena).
- La API en la red: `--api-host` con la direccion, `--api-tls-cert` y
  `--api-tls-key`, y al menos un usuario (sin eso la API no arranca en otra
  direccion: `ETAPE: MANAGEMENT API NOT STARTED`, y el servicio de cintas
  sigue, 4.1).  En el servicio instalado: `INSTALL.md`, 5.1 (systemd) y
  5.3 (Windows).  El puerto de la API, en el cortafuegos, solo para los PC
  de los administradores.

#### 7.4.1 Mis claves de API

Cada usuario se hace sus propias claves para sus scripts y herramientas en
la web, **Mis claves de API** (el icono de la cabecera junto a la
contrasena), sin que nadie reparta la clave del servidor:

- Una clave entra en la API con los mismos roles que su usuario.
- Tiene un nombre (para que es) y caduca a los 30, 90 (por defecto), 180 o
  365 dias.  Una clave caducada se rechaza (401) y sigue en la lista hasta
  que se revoca.
- Se muestra **una sola vez**, al crearla: el servidor guarda solo su
  resumen SHA-256.  Si se pierde, se revoca y se crea otra.
- Solo se crea desde una sesion de la web (usuario y contrasena), nunca con
  otra clave, y pide otra vez la contrasena (una sesion abierta un momento
  no basta para sacar una clave de un ano); como mucho 10 claves vigentes
  por usuario.
- Cambiar la propia contrasena no anula las claves (son de los scripts);
  una contrasena nueva puesta por el `admin-seguridad` (Usuarios), o con
  `etape_users.py passwd`, si las anula, porque puede conocerla otro.
- La lista dice cuando se creo, su ultimo uso y cuando caduca; **Revocar**
  la anula al momento.
- Crear y revocar quedan en el diario de administracion (sin la clave).

Un script la manda en cada peticion: `Authorization: Bearer <la clave>`.
La API: `GET /api/v1/me/keys`, `POST /api/v1/me/keys` (`{"name", "days",
"password"}`; una contrasena equivocada, 403)
y `DELETE /api/v1/me/keys/{id}`.  El `admin-seguridad` ve las de un usuario,
con su ultimo uso, y puede revocar una sola (Usuarios, Ver las claves) o todas
(Revocar las claves de servicio).  Las claves de `etape_users.py key` no caducan:
son para las herramientas del propio servidor.

Una entrada rechazada por demasiados intentos (423) dice en la cabecera
`Retry-After` cuantos segundos esperar, y en `lock` cual es el bloqueo: `address`
(desde esa direccion) o `user` (para todas).  `GET /api/v1/users` da de cada usuario
`locked`, `lock`, `locked_addresses` y `change_password` (7.2.1), y `PATCH
/api/v1/users/NOMBRE {"unlock": true}` (Desbloquear en Usuarios) quita los dos.  La
orden `etape_users.py unlock` de la maquina del servidor tambien, en el acto.

#### 7.4.2 Cambiar una clave sin cortes

Cambiarlas cada cierto tiempo (cada ano, por ejemplo), y en el acto si alguien que no
debe la ha podido leer o deja el equipo quien la conocia.  Nada de esto para el
servidor ni toca las cintas.

**La de las herramientas del servidor** (`etape-tools`):

1. La nueva, en el mismo fichero, y la de antes viva un dia mas:

   ```
   python tools/etape_users.py --config FICHERO key etape-tools --file <fichero del token> --replace 24
   ```

   Las herramientas leen el fichero cada vez: usan ya la nueva.  `--replace` son las
   horas que le quedan a las que hizo `key` antes para ese usuario: 0, ninguna; 720 como
   mucho.  Sin `--replace` siguen vivas para siempre.  Si el fichero no se puede
   escribir, la nueva se deshace y las de antes no cambian.
2. Llevar la nueva a quien tenga una copia de la vieja: otra maquina, un guion.
3. Mirar quien usa cada una: `python tools/etape_users.py --config FICHERO keys
   etape-tools`, o Usuarios, Ver las claves.  El ultimo uso se anota como mucho una vez
   por minuto.  Si la vieja sigue en uso, falta alguien del paso 2.
4. Si ya no la usa nadie, no hay que hacer nada: acaba sola.  Para acabarla antes,
   `revoke-key etape-tools ID` o Revocar en la web: solo esa.

**La de un guion propio** ("Mis claves de API"): crear otra con otro nombre, ponerla en
el guion, ver en la lista que la nueva se usa y la vieja no, y revocar la vieja.

**La de las metricas** (8.2): cambiar el fichero del servidor y despues el del programa
que las lee.  El servidor lo lee otra vez cada minuto mientras alguien pregunta, sin
reiniciar; las lecturas de ese rato, con la vieja o la nueva, pueden recibir un 401.  Si
hace mas de dos minutos que nadie pregunta, lo lee antes de contestar.

**La clave unica** (sin usuarios): con el servidor parado, borrar `.etape-api-token`; al
arrancar hace otra.  Mejor, crear los usuarios.

**Una clave que ha podido leer quien no debe:** sin esperar, `--replace 0`, o revocarla.
El diario de administracion (7.6) dice que cambios se pidieron con ella (`key`).

**Las claves, solo por https.**  `etape_standalone.py`, `etape_cloud.py`,
`etape_diag.py` y `etape_mcp.py` no mandan la clave por http a otra maquina, ni siguen
una redireccion: las dos primeras acaban con codigo 2 y lo dicen.  Desde otra maquina,
https (`--cafile` con la CA propia) o un tunel SSH a `http://127.0.0.1:3495`.  Las ordenes
de un nodo de alta disponibilidad (`per_drive_node.py status`, `takeover`, `drain`,
`release` y `resume`; 4.4) la mandan por http, y por eso solo a su misma maquina: con otro
`--host` acaban con codigo 2.  Tampoco pasan por el proxy del entorno.

### 7.5 Varios servidores

Cada servidor es autonomo con su web.  En **Servidores**, el
`admin-seguridad` registra otros servidores (HTTPS, salvo en la misma
maquina) y la web muestra el conjunto; cada servidor sigue validando sus
propias operaciones con sus usuarios.

### 7.6 Diario de administracion

Toda operacion que cambia algo (por la web, la API o `etape_users.py`)
queda en `admin/etape-admin-AAAAMM.jsonl` con quien, desde donde, que y el
resultado.  Cada linea tiene su numero (`n`), tambien las de `etape_users.py`
junto a un servidor en marcha; un diario de una version anterior puede tener
alguno repetido, y entonces se guardan y se ensenan las dos lineas.  Si el
diario no se puede escribir, el cambio se rechaza (503).
La linea de un cambio pedido a la API, y la de uno sin permiso (403), dice
tambien con que clave de API se pidio (`key`: su `id` y su nombre, que falta en
una hecha con `etape_users.py`; nunca la clave).  `null` es una sesion de la
web o el token unico; las lineas de una version anterior no lo tienen.
Una cinta que sale del disco (4.3.3) se anota antes de salir.  Si es de otra
libreria y la carpeta de la primera no contesta en 15 segundos, o da un error,
esa linea queda en el `etape-state/admin` de la libreria de la cinta, y el log lo
dice; la web y la API solo ensenan el diario de la primera.
Con usuarios, una peticion rechazada antes de saber quien es (sin
credencial, una credencial mala o caducada, un inicio de sesion fallido)
queda una vez por cliente y minuto, y el resto se cuenta en una linea por
minuto (`(refused requests)`, con los clientes, los estados y los usuarios
probados): un escaner o una pestana con la sesion caducada ya no
llenan el disco de las cintas.

Una descarga (8) deja dos lineas: al empezar, quien la pide y con que filtros
(si el diario no se puede escribir, no hay descarga: 503), y al acabar, `rows` y `bytes` y como acabo:
`whole` (entera), `the client went away` (el cliente se fue), `the server
stopped` (el servidor paro) o `failed` (un error, que esta en el log).  `months_away`
son los meses que le faltan.  Mirar una pagina no se escribe, salvo con
`"journal_reads": true` (4.2): una linea por quien mira y con que filtros, y no
otra mientras siga mirando lo mismo sin dejarlo 10 minutos.

El diario se busca por fechas, persona, metodo, estado y si se rechazo, y se
descarga, como la auditoria (8).

### 7.7 Las peticiones de la API

Todas las peticiones, con el permiso que pide cada una.  Sin usuarios, el token de la API
los tiene todos (7.2), salvo lo que es del propio usuario.  Que rol tiene un permiso:
`GET /api/v1/me` dice los de quien pregunta, y 7.3 lo dice con palabras.  Los cuerpos y
las respuestas son JSON; un error es `{"error": "por que"}` con su estado.  Una ruta que
no esta aqui, o un metodo que no esta, es un 404 o un 405.

| Peticion | Permiso | Que hace |
|---|---|---|
| `GET /api/v1/health` | ninguno | Si el proceso contesta (7.1). |
| `GET /api/v1/ready` | ninguno | Si puede servir cintas: 200, con cuantas librerias faltan, o 503 y por que (7.1). |
| `GET /api/v1/auth` | ninguno | `token` o `users`: como se entra (7.2). |
| `POST /api/v1/login` | ninguno | Entra: `{"user", "password"}`. |
| `GET /api/v1/me` | el propio usuario | Quien pregunta, con sus roles y permisos. |
| `POST /api/v1/logout` | el propio usuario | Acaba su sesion. |
| `POST /api/v1/me/password` | el propio usuario | Cambia su contrasena. |
| `GET /api/v1/me/keys`, `POST /api/v1/me/keys`, `DELETE /api/v1/me/keys/{id}` | el propio usuario | Sus claves de API (7.4.1). |
| `GET /api/v1/status` | `read` | El estado del servidor, con `instance`, `alerts` y `libraries_missing` (7.1). |
| `GET /api/v1/metrics` | `read` | Las metricas (8.2); tambien con su propio token, y como `/metrics`. |
| `GET /api/v1/alerts` | `read` | Las alertas activas, las que acabaron, los destinos y las ultimas entregas (8.3). |
| `POST /api/v1/alerts/test` | `alert.test` | Envia una prueba a un destino: `{"destination"}` (8.3). |
| `GET /api/v1/openapi.json` | `read` | La descripcion de la API para un programa (OpenAPI 3.1): lo que toma y contesta cada peticion.  Es tambien el fichero `docs/etape-openapi.json`. |
| `GET /api/v1/libraries`, `GET /api/v1/libraries/{library}` | `read` | Las librerias, o una: su estado (`state`; `missing` dice por que falta), sus unidades, medios, disco y scratch. |
| `GET /api/v1/libraries/{library}/volumes` | `read` | Sus volumenes, por paginas: `state`, `prefix`, `offset` y `limit`. |
| `GET /api/v1/libraries/{library}/totals` | `read` | Sus cintas sumadas por estado, las mayores y las menos usadas (`top`), y lo que crece cada dia (7.9). |
| `GET /api/v1/volumes` | `read` | Las cintas de todas las librerias cuyo nombre empieza asi: `prefix`, `offset` y `limit` (7.9). |
| `GET /api/v1/volumes/{volume}` | `read` | La ficha de una cinta: estado, tamanos, ficheros, montajes, copias y comprobaciones (7.9). |
| `GET /api/v1/devices` | `read` | Cada unidad y su libreria. |
| `GET /api/v1/units` | `read` | Lo que hace cada unidad: su cinta, su trabajo, desde cuando, sus bytes y lo que espera (7.9). |
| `GET /api/v1/systems` | `read` | Los sistemas z/OS (4.2.1). |
| `GET /api/v1/retained` | `read` | Los volumenes retenidos y lo que se puede hacer con cada uno (6.5); en `libraries_missing`, las librerias sin servicio, de las que no se sabe (4.3.2). |
| `GET /api/v1/config` | `read` | La configuracion guardada y lo que espera un reinicio. |
| `GET /api/v1/setup` | `read` | Lo que el instalador dejo para z/OS (7.1). |
| `GET /api/v1/peers` | `read` | Los servidores registrados (7.5). |
| `GET /api/v1/ha` | `read` | El lease de este nodo; 404 sin `ha` (4.4). |
| `GET /api/v1/cloud` | `read` | La nube: el almacen, las transferencias y cada libreria (4.3.3). |
| `GET /api/v1/audit` | `audit.read` | La auditoria, lo mas nuevo primero, por paginas: `since`, `until`, `system`, `library`, `volume`, `job`, `dsn`, `event`, `device`, `order`, `limit` y `cursor` (8). |
| `GET /api/v1/usage` | `audit.read` | El informe de uso: montajes, tiempo de unidad y bytes, sumados por trabajo, usuario, sistema o lo que se pida (7.9). |
| `GET /api/v1/export/usage` | `audit.read` | El mismo informe, en un CSV, con `separator` (`comma` o `semicolon`) (7.9). |
| `GET /api/v1/admin-log` | `adminlog.read` | El diario de administracion, igual: `since`, `until`, `operator`, `method`, `status`, `refused`, `order`, `limit` y `cursor` (7.6). |
| `GET /api/v1/export/audit` | `audit.read` | La auditoria en un fichero, con los mismos filtros, `format` (`csv` o `jsonl`) y `separator` (`comma` o `semicolon`) (8). |
| `GET /api/v1/export/changes` | `adminlog.read` | El diario de administracion en un fichero, igual. |
| `GET /api/v1/export/volumes` | `read` | Los volumenes de todas las librerias, o de una (`library`), en un fichero: `state`, `prefix`, `format` y `separator`.  503 si falta alguna: pedir las otras una a una. |
| `POST /api/v1/cloud/pause`, `POST /api/v1/cloud/resume` | `volume.cloud` | Para las copias, o las sigue (4.3.3). |
| `POST /api/v1/libraries/{library}/volumes/{volume}/copy`, `POST /api/v1/libraries/{library}/volumes/{volume}/recall`, `POST /api/v1/libraries/{library}/volumes/{volume}/evict` | `volume.cloud` | Copia una cinta ya, la trae, o la saca del disco (4.3.3). |
| `POST /api/v1/libraries` | `library.create` | Una libreria nueva, desde el siguiente arranque (6.1). |
| `PATCH /api/v1/libraries/{library}` | `library.change` | La cambia, desde el siguiente arranque. |
| `DELETE /api/v1/libraries/{library}` | `library.delete` | Quita una vacia, desde el siguiente arranque; no se borra ningun fichero. |
| `POST /api/v1/libraries/{library}/volumes` | `volume.add` | Volumenes scratch nuevos, en el acto (6.1). |
| `POST /api/v1/libraries/{library}/volumes/{volume}/scratch` | `volume.scratch` | Devuelve a scratch un volumen de una libreria stand-alone; con `{"since"}`, solo si sigue como se vio (6.4). |
| `GET /api/v1/libraries/{library}/quarantine` | `audit.read` | Lo que hay en cuarentena, lo que ocupa y cuando se borra cada carpeta: `volume`, `offset` y `limit` (6.3.1). |
| `GET /api/v1/libraries/{library}/volumes/{volume}/restore`, `POST /api/v1/libraries/{library}/volumes/{volume}/restore` | `volume.scratch` | Lo que haria recuperar una cinta devuelta a scratch por error, con los mandatos de z/OS, y lo hace: `{"folder", "newer_image"}` (6.3.1). |
| `POST /api/v1/libraries/{library}/volumes/{volume}/verify` | `volume.verify` | Comprueba su imagen (6.5). |
| `POST /api/v1/libraries/{library}/volumes/{volume}/release` | `volume.replace` | Devuelve al servicio un volumen retenido (6.5). |
| `POST /api/v1/libraries/{library}/volumes/{volume}/replace` | `volume.replace` | Lo sustituye, o lo ordena (6.5). |
| `GET /api/v1/libraries/{library}/volumes/{volume}/rollback`, `POST /api/v1/libraries/{library}/volumes/{volume}/rollback` | `volume.replace` | Lo que haria volver a su ultimo fichero confirmado, y lo hace (6.5). |
| `GET /api/v1/users`, `POST /api/v1/users`, `PATCH /api/v1/users/{user}` | `user.manage` | Los usuarios (7.4). |
| `GET /api/v1/users/{user}/keys`, `DELETE /api/v1/users/{user}/keys/{key}` | `user.manage` | Las claves de API de un usuario, con su ultimo uso, y acabar una sola (7.4.2). |
| `POST /api/v1/peers`, `DELETE /api/v1/peers/{server}` | `server.manage` | Registra otro servidor, o lo quita (7.5). |
| `GET /api/v1/server/drain` | `read` | Cuanto tardaria un reinicio, y el que espera su momento, con lo que espera (2.4).  `jobs` y los trabajos, como en `units`.  409 en un nodo de `ha`. |
| `POST /api/v1/server/drain`, `DELETE /api/v1/server/drain` | `server.manage` | Reinicia o para el servidor cuando no haya ningun volumen montado: `{"action": "restart" o "stop"}` y, si se quiere, `deadline_seconds`, `hold_seconds`, `started` y `anyway`; o lo cancela (2.4). |
| `POST /api/v1/ha/drain`, `POST /api/v1/ha/release` | `server.manage` | Un relevo planificado, o el fin del servicio de este nodo.  Solo con el token de la API, nunca con la sesion de un usuario. |

Un programa manda su credencial en cada una, `Authorization: Bearer ...`.  La nube, las
metricas, las alertas y las reglas de la entrada solo se cambian en el fichero de
configuracion: un cuerpo con `cloud`, `metrics`, `alerts` o `security` es un 400.
Mientras un usuario tiene que cambiar su contrasena (7.2.1), su sesion solo puede pedir
`GET /api/v1/me`, `POST /api/v1/me/password` y `POST /api/v1/logout`.

**La descripcion para programas.**  `GET /api/v1/openapi.json` dice, de cada peticion de
esta version, lo que toma, lo que contesta, sus errores y su permiso
(`x-etape-permission`).  Con ella se puede generar un cliente.  Lo que nombra esta, pero
puede haber mas: una version nueva puede contestar claves que hoy no estan, y otro valor
donde la lista es abierta (`x-extensible-enum`).  Un programa tiene que pasar por alto una
clave que no conoce y admitir otro valor.  Hasta la 1.0.0 la API puede cambiar tambien de
otra manera, y lo dira `CHANGELOG.md`.

Lo que se pide a una libreria sin servicio (4.3.2), o a una cinta suya, es un 503 con el
motivo.  Se puede cambiar lo que no toca su carpeta, desde el siguiente arranque.

### 7.8 El servidor MCP: un asistente de IA que mira el servidor

`tools/etape_mcp.py` deja que un asistente de IA mire este servidor de cintas y conteste
a preguntas como "que alertas hay" o "que se puede hacer con este volumen retenido".  Solo
si se arranca para ello, y una persona confirma cada vez, pide tambien lo que un operador
pide en la web.  MCP (Model Context Protocol) es el protocolo con el que un asistente usa
herramientas de otros.

- Es un programa aparte y opcional, de un solo fichero, en el PC de quien usa el
  asistente.  Lo arranca el programa del asistente (el cliente) y habla con el por la
  entrada y la salida estandar: no abre ningun puerto.  El servidor de cintas no lo arranca
  ni lo necesita.
- Solo llama a la API (7.7), con la clave de un usuario, y puede lo que puede ese usuario
  (7.3).  No abre ninguna carpeta de ETAPE ni da ordenes a z/OS.
- No tiene nada para crear o quitar librerias, volumenes, usuarios, claves ni servidores,
  ni para la configuracion o la alta disponibilidad: eso se hace en la web o en la maquina
  del servidor.
- **Lo que lee sale de la instalacion.**  Los nombres de trabajos, usuarios y data sets, los
  VOLSER, los numeros de unidad y la direccion de este servidor van al asistente y, con el,
  al proveedor de su modelo.  Decidir antes si eso se permite.

#### 7.8.1 Ponerlo en marcha

1. **Lo que necesita.**  Python 3.11 o posterior, sin instalar nada mas.  El fichero
   `tools/etape_mcp.py` de la version del servidor; se puede copiar solo.  La API a su
   alcance: por HTTPS (7.4) o, en la misma maquina o con un tunel SSH, en
   `http://127.0.0.1:3495`.  Y un cliente que arranque servidores MCP por la entrada y la
   salida estandar ("stdio"), con la version 2026-07-28, 2025-11-25 o 2025-06-18 del
   protocolo.  Para los cambios tiene que saber ademas preguntar a la persona
   (`elicitation`).
2. **Un usuario para el.**  En la web, Usuarios, Nuevo usuario (lo hace el
   `admin-seguridad`): por ejemplo `asistente`, solo con el rol `consulta`.  Con `auditor`
   lee tambien la auditoria y el diario.
3. **Su clave.**  Entrar en la web con ese usuario y, en Mis claves de API, Crear una clave,
   con un nombre que diga de quien es (`mcp-pc-ana`) y la validez mas corta, 30 dias
   (7.4.1).  No darle una clave de `etape_users.py key`, que no caduca, ni la de las
   herramientas del servidor.
4. **El fichero de la clave**: ella sola, en una linea, y que solo lo pueda leer quien usa el
   asistente.  En Linux, esta orden; despues, pegar la clave, Intro y Ctrl-D:

   ```
   (umask 077; cat > ~/etape-key.txt)
   ```

   En Windows, en PowerShell; en el Bloc de notas, pegar la clave y guardar:

   ```
   notepad $HOME\etape-key.txt
   icacls $HOME\etape-key.txt /inheritance:r /grant:r "$(whoami):F"
   ```

   Si lo puede leer otro usuario, en Linux el programa no arranca; en Windows arranca y lo
   avisa.
5. **El cliente.**  Los que arrancan programas suelen tomar un JSON como este; en que
   fichero va lo dice su documentacion:

   ```json
   {
     "mcpServers": {
       "etape": {
         "command": "python",
         "args": ["C:/ETAPE/tools/etape_mcp.py",
                  "--url", "https://tapes.example.com:3495",
                  "--key-file", "C:/Users/ana/etape-key.txt"]
       }
     }
   }
   ```

   Las rutas, completas, y en Windows con `/` o con `\\`.  En Linux, `python3`.  Con el
   servidor en un contenedor y el asistente en su misma maquina, `command` es `docker` y
   `args` empieza por `exec`, `-i`, `etape-server`, `python` y `/app/tools/etape_mcp.py`; el
   fichero de la clave tiene que estar entonces dentro del contenedor.
6. **Probarlo.**  Arrancar otra vez el cliente y pedirle el estado de ETAPE.  El programa
   dice en su salida de error, que muchos clientes guardan en un registro, con quien habla:
   `etape_mcp: the tape server is https://tapes.example.com:3495, asked as the user
   asistente`.

| Opcion | Para que |
|---|---|
| `--url` | (obligatoria) La API: `esquema://maquina[:puerto]` y nada mas, sin `/ui/`.  Con `http`, solo esta misma maquina.  Con `https` comprueba siempre el certificado; en Windows, `https` con `localhost` tarda 2 segundos mas en cada peticion que con `127.0.0.1`.  No usa ningun proxy. |
| `--key-file` | (obligatoria) El fichero con la clave.  La clave no se puede dar de otra manera.  Si el servidor deja de aceptarla, el programa vuelve a leer el fichero. |
| `--ca` | Los certificados (PEM) que firmaron el del servidor, si este PC no los reconoce.  Este fichero solo se lee al arrancar. |
| `--allow-changes` | Ofrece tambien las herramientas que cambian algo (7.8.2).  Sin ella, el asistente no las ve. |
| `--version` | Dice su version y acaba. |

#### 7.8.2 Las herramientas

Una herramienta es lo que el asistente puede pedir.  Estas solo leen:

| Herramienta | Permiso | Que da |
|---|---|---|
| `status` | `read` | El estado en corto: librerias sin servicio, alertas, conexion con z/OS, unidades, volumenes montados y retenidos, scratch, disco y nube. |
| `alerts` | `read` | Las alertas activas, las ultimas que acabaron y si los avisos llegan a sus destinos (8.3). |
| `libraries` | `read` | Las librerias, o una con cada una de sus unidades. |
| `mounted` | `read` | Las unidades que tienen una cinta ahora. |
| `units` | `read` | Que hace cada unidad: trabajo, paso y data set, desde cuando, si lee o escribe, los bytes, y los montajes que esperan o se rechazaron (7.9). |
| `volumes` | `read` | Los volumenes de una libreria, por estado o por el principio del VOLSER. |
| `volume` | `read` | Todo lo de un volumen: su libreria, estado y unidad, por que esta retenido y que se puede hacer, su copia en la nube y, con el permiso `audit.read`, sus 10 ultimos registros de auditoria. |
| `card` | `read` | La ficha de una cinta: tamanos, ficheros, ultimos montajes con sus bytes, imagenes antiguas, copias y ultima comprobacion (7.9). |
| `retained` | `read` | Los volumenes retenidos, por que, y lo que se puede pedir con cada uno (6.5). |
| `quarantine` | `audit.read` | Lo que una libreria tiene en cuarentena, lo que ocupa y hasta cuando (6.3.1).  Recuperar una cinta no es una herramienta: lo hace un operador. |
| `audit` | `audit.read` | Que trabajo abrio y cerro que data set en que cinta, y los montajes que el servidor rechazo (8); tambien entre dos instantes. |
| `usage` | `audit.read` | El informe de uso, sumado por trabajo, usuario, sistema, libreria, unidad, volumen o dia (7.9). |
| `changes` | `adminlog.read` | El diario de administracion (7.6). |
| `cloud` | `read` | Las copias de la nube: si estan al dia, lo que esta en curso y lo que espera (4.3.3). |

Estas cambian algo.  Solo estan con `--allow-changes`, y las diez son del rol `operador`:

| Herramienta | Permiso | Que pide | Se escribe el VOLSER |
|---|---|---|---|
| `scratch_volume` | `volume.scratch` | Devolver a scratch un volumen PRIVATE o UNKNOWN de una libreria stand-alone (6.4). | si |
| `replace_volume` | `volume.replace` | Sustituir un volumen retenido por uno en blanco: en una stand-alone, en el acto; en una de RMM, una orden para cuando RMM lo libere (6.5). | si |
| `cancel_replacement` | `volume.replace` | Cancelar esa orden, mientras RMM no lo haya liberado. | no |
| `release_volume` | `volume.replace` | Devolver al servicio un volumen retenido, con lo que se confirmo en el (6.5). | si hay escrituras cortadas |
| `rollback_volume` | `volume.replace` | Volver a su ultimo fichero confirmado (6.5). | si |
| `verify_volume` | `volume.verify` | Comprobar la imagen de un volumen (6.5). | no |
| `copy_volume` | `volume.cloud` | Copiar una imagen a la nube ya, o traerla al disco (4.3.3). | no |
| `evict_volume` | `volume.cloud` | Quitar del disco una imagen que tiene su copia al dia en la nube. | no |
| `cloud_copies` | `volume.cloud` | Parar las copias a la nube de todo el servidor, o seguirlas. | no |
| `test_alert` | `alert.test` | Enviar una prueba a un destino de las alertas (8.3). | no |

- De los trabajos que esperan un montaje, el servidor solo sabe de aquellos cuya cinta ya le
  pidieron (`units`).  Para uno que espera en z/OS, preguntar por el VOLSER de su mensaje de
  montaje.
- Una respuesta tiene 20.000 caracteres como mucho; si faltan filas, dice cuantas hay y como
  pedir las demas.  Nunca lleva la clave, las ordenes de reinicio ni el sitio de la nube.
  Ningun dato suyo es una carpeta del servidor, y de los textos de error quita las que
  reconoce.
- Sin usuarios (7.2) solo hay lecturas, y la clave seria el token de la API, que lo puede
  todo: crear antes los usuarios.
- Como mucho hace 4 peticiones al servidor a la vez, un solo cambio a la vez y 120
  herramientas por minuto.

#### 7.8.3 Como se confirma un cambio

Cuando el asistente pide un cambio, el programa no lo manda.  Lee como esta el volumen y
escribe el mismo una pregunta, en ingles, que el cliente ensena a la persona:

```
ETAPE tapes.example.com:3495, asked for as ana

Library LIBSA1, volume SA0123: return it to scratch.  It is PRIVATE since 2026-12-29T18:04:11Z.
What it holds is lost to z/OS, and ETAPE cannot undo it.  The volume is SCRATCH at once, and the next job that asks for a scratch tape may write on it.
Its present image goes to quarantine, and is deleted for good after 7 days.
If a data set of the z/OS catalog is on this tape, uncatalog it first.

According to z/OS:
  job and data set, opened to write 2026-12-29T18:04:11Z: "PAYROLL1" "PROD.PAYROLL.BACKUP"
```

- La persona comprueba que es el volumen que queria y contesta.  Si se pierden datos, tiene
  que escribir el VOLSER.  Lo que solo ella sabe lo marca aparte: que el trabajo que
  escribia ya acabo y que acepta los ficheros que vuelven (6.5).  En lo que pide el
  asistente no hay sitio para esas casillas: solo las marca quien contesta.
- Lo que escribieron otros (trabajos, data sets, etiquetas) va al final y entre comillas.
- Con el si, el programa manda una sola orden.  Cuando se pierden datos, lleva como estaba
  el volumen al preguntar: si ya no esta igual, no se hace nada y hay que mirarlo otra vez.
- Si quedan mandatos de RMM por dar, son lo primero del resultado.  Los da una persona en
  z/OS, en ese orden y pronto; el asistente, nunca.
- El diario de administracion guarda el cambio con el usuario y la clave (7.6).

Una pregunta vale 5 minutos y para una sola vez.  Tras un no, ese mismo cambio no se vuelve a
preguntar en 10 minutos.  Cerrar la pregunta sin contestar no es un no: el cambio no se hace,
y se puede pedir otra vez.  Un cliente que no sabe preguntar no puede hacer cambios: se hacen
en la web.

**Si se pierde la respuesta de un cambio**, porque la red se corta o porque tarda mas de 3
minutos (30 si se lee una imagen entera), el programa dice que no sabe si se hizo, no lo
repite, y ensena como esta ahora.  El servidor puede estar haciendolo todavia, y tambien lo
acaba si se cancela en el cliente cuando ya se mando.  Antes de pedirlo otra vez, mirar en la
web como ha quedado.  Si era `cancel_replacement`, `release_volume` o `rollback_volume`, los
mandatos de RMM que haya que dar solo estan en el diario de administracion.  Ninguna
herramienta los da: los ve en la web, en Cambios, un usuario con el rol `admin-librerias`,
`admin-seguridad` o `auditor`, y el `operador` tiene que pedirselos pronto.

#### 7.8.4 De que protege y de que no

- El limite lo pone el servidor: lo que puede el rol del usuario de la clave, y nada mas.
- La pregunta protege de un modelo que se equivoca, o al que engana un texto que ha leido, y
  de un clic sin leer.
- **No protege de un cliente que contesta solo.**  No configurarlo para que acepte por su
  cuenta lo que pide este programa.
- **No protege de un asistente con una consola o que puede leer los ficheros de ese PC:**
  puede leer el de la clave y llamar a la API por su cuenta, sin preguntar.  Por eso la clave
  es solo suya, caduca y es de un usuario con el rol `consulta`.
- Para los cambios hace falta la clave de un `operador`.  Mientras su fichero este en ese PC,
  un asistente como el del punto anterior podria hacerlos sin que nadie los confirme.  Hacerla
  con el usuario de la persona, para que el diario diga quien fue, en otro fichero y con
  `--allow-changes`; y revocarla, y quitar la opcion, en cuanto deje de hacer falta.

**Revocar la clave:** en la web, con su usuario, Mis claves de API, Revocar; o el
`admin-seguridad`, en Usuarios, Revocar las claves (todas las de ese usuario).  Deja de valer
al momento.  Despues, borrar su fichero y quitar el programa del cliente.

#### 7.8.5 Si algo no va

Si no puede arrancar, el programa lo dice en una linea de su salida de error, que empieza por
`etape_mcp:`, y acaba con codigo 2.  Para verla, dar la misma orden en una consola (si
arranca, espera: Ctrl-C la acaba).  Lo demas lo dice cada herramienta en su respuesta.

| Que dice | Que hacer |
|---|---|
| `--key-file ... cannot be read` | Dar la ruta completa, de un fichero que pueda leer quien usa el cliente. |
| `can be read by others: chmod 600 it` | En Linux, dar esa orden sobre el fichero. |
| `is not a key alone, in one line of plain text` | Dejar en el fichero solo la clave.  El `>` de Windows PowerShell lo escribe en UTF-16: hacerlo con el Bloc de notas. |
| `WARNING: ... of this computer can read ..., and with it the key` | En Windows, el `icacls` de 7.8.1.  Mientras, funciona. |
| `--url is scheme://machine[:port] and no more` | Quitar lo que sobra de la direccion, por ejemplo `/ui/`. |
| `http would send the key in clear to ...` | La API por HTTPS (7.4), o un tunel SSH y `http://127.0.0.1:3495`. |
| `The certificate of ... is not one that this computer trusts` | `--ca` con la autoridad que lo firmo, y en `--url` el nombre que tiene el certificado.  Si el fichero de `--ca` ha cambiado, arrancar otra vez el cliente: solo se lee al arrancar. |
| `Nobody answers at ...`, `No connection could be made with ...`, `did not answer in ... seconds` | Mirar si el servidor esta arrancado (`etape_health.py`, 7.1), su direccion y puerto, y el cortafuegos. |
| `is not from the management API of ETAPE` | En esa direccion contesta otro programa. |
| `The tape server does not take the key of the key file` | La clave caduco, se revoco o es de otro servidor: hacer otra y ponerla en el mismo fichero.  El programa la lee el solo, sin arrancar otra vez el cliente.  Un cambio que se estaba pidiendo dice solo que el servidor contesto 401, y no se hace: pedirlo otra vez. |
| `it needs the permission ..., which the user ... does not have` | Usar la clave de un usuario con uno de los roles que dice (7.3). |
| `This tape server has no users, only its single token` | Crear los usuarios (7.4). |
| `A person has to confirm this change, and this client cannot ask one` | Hacerlo en la web, o con un cliente que sepa preguntar. |
| `Another change waits for the answer of the person, or is being done` | Contestar a la pregunta abierta, o esperar a que caduque (5 minutos). |
| `Invalid or expired requestState` | La pregunta caduco, o ya se uso: pedir el cambio otra vez. |
| `was used after the question was made` | Un trabajo uso la cinta entre tanto: mirarla antes de pedirlo otra vez. |
| `It is not known whether the change was done` | 7.8.3: mirar como ha quedado antes de pedirlo otra vez. |
| `This tape server is older than this program` | Usar el programa de la version del servidor. |

Si el asistente no ve las herramientas que cambian algo, falta `--allow-changes`.

### 7.9 Lo que se pregunta cada dia: la unidad, la cinta y el uso

**Que hace cada unidad** (`GET /api/v1/units`).  De cada una: la cinta montada (`use`), la
anterior (`last_use`), el montaje que espera y por que (`waiting`: `recall`, su imagen viene
de la nube; `image`, el servidor la esta leyendo; `library`, su libreria no tiene servicio) y
el ultimo que se rechazo (`refused`).

- El trabajo, su numero y su usuario llegan con el montaje cuando z/OS puede decirlos
  (`job_from`: `mount`); si no, con la primera apertura de un fichero (`open`).  Mientras no
  se saben son `null`: no quiere decir que no haya un trabajo.
- El paso, el data set y el fichero solo llegan con la apertura, uno o dos segundos despues
  de ella, y son los del ultimo fichero abierto.
- Los bytes son los que z/OS ha escrito y leido, sin comprimir.  `moving` dice lo ultimo que
  hizo (`read` o `write`) y `moved_at`, cuando.  Todo esta en memoria: tras un reinicio del
  servidor, el ultimo trabajo de cada unidad se aprende del diario de auditoria.

**Buscar una cinta** (`GET /api/v1/volumes?prefix=PR01`): las de todas las librerias, de
memoria, sin leer ninguna carpeta.  **Su ficha** (`GET /api/v1/volumes/PR0123`) dice, en cada
libreria que la tiene:

| Parte | Que es |
|---|---|
| `state`, `status`, `reason`, `ledger`, `remedies` | Como esta y, si esta retenida, por que y que se puede hacer (6.5). |
| `sizes` | `stored_bytes`, lo que ocupa su imagen, comprimida como esta; `used_bytes`, lo que z/OS escribio; `capacity_bytes`; y `filled_percent`, con lo que cuenta en esa libreria (6.6). |
| `files` | Sus ficheros: data set, trabajo que lo escribio y fechas, por lo que z/OS dijo al abrirlos, no por las etiquetas.  `known`: `whole`, estan todos; `part`, hay anteriores que la auditoria que se miro no tiene; `doubtful`, despues de su ultima escritura la cinta volvio a una imagen anterior, o un programa que la abrio para leer y escribir (`INOUT`) pudo escribir en ella: z/OS no dice que fichero escribio. |
| `mounts` | Los 10 ultimos montajes que acabaron, con su trabajo y sus bytes. |
| `older`, `copies` | Las imagenes anteriores que quedan en cuarentena (6.3) y las copias de la nube (4.3.3). |
| `check` | La ultima vez que el repaso leyo su imagen entera, y el resultado. |

En `files` y `mounts`, `truncated`, `down_to` y `away` dicen hasta donde se miro la auditoria,
como en el informe de uso.

Lo que no se sabe ahora es `null`, y `unknown` dice por que: `folder` (la carpeta de la libreria no
contesta), `library` (no tiene servicio), `journal` (el diario de auditoria no contesta, o uno de
sus ficheros no se puede abrir), `busy` (no quedo tiempo para mirarlo, porque otros preguntaban o
lo gasto otra carpeta: volver a preguntar), `permission` (quien pregunta no puede verlo) u `off`
(el servidor no lo hace).  Una carpeta que no contesta hace esperar 5 segundos como mucho, la ficha
entera 9 como mucho, y no para a nadie mas.

**Las cintas de una libreria** (`GET /api/v1/libraries/{library}/totals`): cuantas hay en cada
estado y lo que ocupan, las `top` mayores (`biggest`), las que llevan mas tiempo sin usarse
(`idle`, sin las scratch) y lo que sus montajes la hicieron crecer cada uno de los ultimos 31
dias (`growth`; lo que se borra fuera de un montaje no se resta).  La carpeta se lista como
mucho cada 5 minutos; `age` son los segundos desde entonces.

**El informe de uso** (`GET /api/v1/usage`) suma los montajes que acabaron, por lo que diga
`by`: `job` (si no se dice nada), `jobid`, `user`, `system`, `library`, `device`, `volume` o
`day`, uno o varios con comas.  `since` y `until` son fechas u horas UTC del fin del montaje,
las dos incluidas (una fecha sin hora es ese dia entero), y `job`, `jobid`, `user`, `system`,
`library`, `device` y `volume` dejan solo lo suyo:

```
GET /api/v1/usage?by=user,day&since=2026-12-01&until=2026-12-31
GET /api/v1/export/usage?by=job&since=2026-12-01
```

- Sale de las lineas `USE` del diario de auditoria (8).  Los montajes de antes de esta version
  no las tienen: `from` dice cuando acabo el primero que la tiene de los dias que se miraron
  (`null`: ninguno).  Un montaje sin trabajo conocido va en una fila con `null`.
- Un montaje que se corto y siguio en otra sesion tiene dos lineas y cuenta como uno.  Si entre
  medias el servidor acabo de golpe, solo tiene la segunda, y tambien cuenta como uno.
- Se mira el diario 5 segundos como mucho: si no bastan, `truncated` es `true` y `down_to`
  dice hasta que fecha se llego.  Pedir menos dias.  Tambien es `true` si llega a un mes
  archivado (8.4) que se guardo en otro sitio o esta danado: `away` dice cuales de los pedidos
  faltan.  Entonces pedir menos dias no los trae: devolverlos a su carpeta, o pedir solo dias
  posteriores.  Dos informes a la vez; otro recibe un 429.  Si el diario, o uno de sus meses,
  no se puede leer, es un 503: nunca una suma sin el.
- El CSV tiene las mismas filas, 1000 como mucho.  Si no cupieran todas, o falta un mes, es un
  409 que lo dice: nunca se da un fichero a medias.  Un nombre que una hoja de calculo tomaria
  por una formula lleva una `'` delante.

Quien no tiene `audit.read` (7.3) ve las unidades y las fichas sin los nombres de trabajos,
usuarios y data sets (`jobs`: `false`), y no ve el informe.  Ningun nombre de trabajo esta en
las metricas (8.2).

## 8. Auditoria, registros, metricas y alertas

- **Log del servidor** (salida de error): una linea por suceso de cada
  sesion.  Las de montaje:
  - `ETP2 MNTS device=0802 mount=2 volume=ET9038 mode=W status=0 ...
    job=... jobid=... user=...`: el montaje y su resultado (status 0 bien;
    1 en uso, o ahora no; 2 no existe; 3 solo lectura; 4 RECOVERY REQUIRED; 5
    peticion no valida, o que no se puede hacer).
  - `ETP2 MOUNT device=0802 ... open=OUTPUT job=... step=... dsn=...
    file=1`: el trabajo, el paso y el fichero que pidieron el montaje.
  - `ETP2 AUDT ...`: cada registro de auditoria recibido.

  Una conexion que el servidor no acepta (un HELO rechazado, 4.2.1) tiene su linea la
  primera vez de cada minuto; las que se repiten en el con la misma direccion, sistema y
  motivo se cuentan en otra, `ETP2 HELO: 118 more refused in 60 s, address=192.0.2.13
  system=SYSA cause=...`, y de lo que pasa de 16 distintas solo el total (`of 4 others`).
  Un z/OS mal configurado que lo intenta sin parar no llena el disco: dos lineas por
  minuto.
- **Diario de auditoria** (`audit/etape-audit-AAAAMM.jsonl` de la libreria
  principal): por cada fichero abierto y cerrado en una unidad de ETAPE, el
  trabajo, JOBID, usuario, paso, DSN, numero de fichero, volumen, modo y, al
  cerrar, los bloques o el ABEND.  Solo anexar, cada linea encadenada con
  SHA-256 a la anterior.  Comprobar la cadena y consultar, desde
  `python_server`:
  `python per_drive_audit.py verify tapes` ("N records, chain OK") y
  `python per_drive_audit.py show [--job J] [--volume V] tapes`; tambien la
  pantalla Auditoria.  `show` dice los meses archivados que no pudo mirar, y
  acaba entonces con 1.  Si el servidor no recoge a tiempo los registros, el
  diario recibe un GAP con los perdidos, nunca un hueco callado.
- **Una linea por montaje** en ese mismo diario (`"event": "USE"`), 5 segundos
  despues de que la cinta deja la unidad: el volumen, la unidad, el trabajo si
  se supo, cuando se monto y cuando acabo, los segundos, los bytes y bloques
  escritos y leidos (sin comprimir), lo que ocupa la imagen y lo que crecio
  (`image_bytes`, `grown_bytes`), y como acabo (`how`: `unloaded`, o `lost` si
  la sesion se corto antes).  Es del servidor, no de z/OS: si el servidor
  muere, lo que estaba montado no la tiene.  Si el diario no se puede escribir,
  las lineas esperan en memoria (10.000 como mucho) y se escriben cuando se
  pueda (en un disco local, despues de una escritura que fallo, el diario no
  acepta nada mas hasta que el servidor se arranca otra vez); las que aun
  esperan cuando el servidor para se pierden, y el log dice cuantas.  Las cintas
  no esperan por nada de ello.  De ella sale el informe de uso (7.9).
- **Buscar en ella** (`GET /api/v1/audit`): en toda la que hay, tambien en los
  meses archivados (8.4).  `since` y `until` son instantes en UTC
  (`2026-12-31T10:00:00Z`, o `2026-12-31`, que es ese dia entero), los dos
  incluidos, de cuando el servidor recibio el registro.  `volume`, `job` y `dsn`
  admiten un `*` al final: `dsn=PROD.NOMINA.*`.  `library` es la libreria que
  tiene ahora el volumen y, si no lo tiene ninguna, la de la unidad.  Una pagina
  dura 2 segundos como mucho: `next` es el `cursor` de la siguiente, aunque
  venga vacia (`truncated`), y `null`, el final.  Lo que llega mientras tanto no
  mueve las paginas.  `away` dice los meses pedidos que no estan aqui, o que no se
  pueden leer.  Un filtro tiene 100 caracteres como mucho.  Pueden buscar varios a
  la vez; si son demasiados (8, y otros 8 esperando), el siguiente recibe un 429:
  se pide otra vez a los segundos que dice `Retry-After`.
- **Descargarla** (`GET /api/v1/export/audit`, y lo mismo el diario de
  administracion y los volumenes): un CSV para una hoja de calculo o un JSON
  por linea para un programa.  En el CSV, las columnas acabadas en `_utc` son
  horas UTC, y lo que la hoja tomaria por una formula (lo que empieza por `=`,
  `+`, `-` o `@`, al principio del texto o tras una coma, un punto y coma, una
  barra vertical o un tabulador que haya en el) lleva una `'` delante: el JSON lo
  da como es.  Si la hoja pide punto y coma, `separator=semicolon`.  Dos
  descargas a la vez como mucho; otra recibe un 429.  Si se corta, el fichero
  acaba sin su final y el programa que lo pide da un error; el diario dice con
  cuantas filas (7.6).  La cabecera `X-ETAPE-Months-Away` dice los meses que
  faltan; si uno resulta danado cuando ya se estaba mandando, el fichero se corta,
  y al pedirlo otra vez va con los demas y la cabecera lo dice.
- **Archivar los meses antiguos**: 8.4.
- **Diario de administracion**: 7.6.
- **Eventos de diagnostico**: `--diagnostic-events` (4.1), para soporte.
- **El log en un fichero**, rotado: `--log-file` (4.1).
- **Metricas** (8.2) y **alertas** (8.3): lo que se mira cada dia, y a quien se avisa.

### 8.1 Que mandar a soporte: el paquete de diagnostico

```
python tools/etape_diag.py --config CONFIGURACION.json [--log FICHERO]
```

deja en la carpeta actual `etape-diag-AAAAMMDD-hhmmss.zip` (`--output`
para otro nombre; nunca sobrescribe uno que existe): un solo fichero para
mandar a soporte.  Funciona tambien con el servidor parado: lo que no puede
preguntar lo dice en el zip.

| En el zip | Que es |
|---|---|
| `MANIFEST.txt` | Lo que lleva, lo que no y por que, y las notas de esta ejecucion. |
| `version.txt`, `system.json` | La version, Python, el sistema operativo, la hora, las variables `ETAPE_*` (las secretas como `<redacted>`) y, en Linux, la linea de ordenes del servidor. |
| `config.json` | El fichero de configuracion con todo lo que parece un secreto (token, contrasena, clave, credencial) cambiado por `<redacted>`; la ruta de un fichero de clave se queda, nunca su contenido.  De la `url` de un destino de las alertas, solo la maquina y el puerto.  De `fence_command`, solo el programa. |
| `api/*.json` | `health` y `ready` y, con el token, `status`, `libraries`, `devices`, `retained`, `cloud` (el `endpoint` y el bucket, nunca las credenciales), `alerts` y `ha`. |
| `api/metrics.txt` | Con el token, todas las metricas en ese momento (8.2). |
| `disk.json` | El espacio libre de la carpeta de cada libreria, y cuantas imagenes tiene y cuanto ocupan (sin nombres). |
| `logs/*.tail.txt` | Las ultimas 2.000 lineas (`--lines`) de cada log (con sus rotados si hace falta): el vivo, como lo toma el servidor (el `--log-file` de su linea de ordenes o de su unidad de systemd, `/var/log/etape` en la disposicion del instalador; si no, el `file` de `logging`), y cada `--log`.  Un `file` de `logging` que la linea de ordenes sustituye no se toma (no es el log vivo) y se dice. |
| `journals/*.tail.txt` | Las ultimas 500 lineas (`--journal-lines`) del diario de administracion y del de auditoria. |
| `state/LIBRERIA.txt` | Los ficheros del `etape-state` de cada libreria: nombre, tamano y fecha, nunca su contenido. |

Nunca lleva imagenes de cinta (`*.aws`), la base de usuarios
(`etape-users.db*`), el token de la API (`.etape-api-token`,
`ETAPE_API_TOKEN`) ni otro fichero de token, ni claves o certificados TLS.
De las lineas del log y de los diarios se quita lo que parece un token
`Bearer`, una contrasena o un secreto.  Revisar el zip antes de enviarlo:
el log y los diarios nombran trabajos, usuarios de z/OS, ficheros y
volumenes.

El token de la API: `--token-file`, la variable `ETAPE_API_TOKEN` o el
`.etape-api-token` de la libreria principal (con usuarios, una clave de
servicio en un fichero, 7.4); solo se usa para esas lecturas y no se
guarda.  Solo se manda por https con el certificado comprobado (las CA del
sistema o `--cafile`) o al loopback de la maquina; por https al loopback
con un certificado autofirmado, `--insecure-loopback` (nunca a otra
direccion).  Por http a otra maquina no se manda (esas lecturas se saltan
y se dice).  La API: `--url`, `ETAPE_API_URL` o la de la linea de ordenes
de un servidor que corre con el mismo usuario o root (Linux; nunca el
proceso de otro usuario); si no, `http://127.0.0.1:3495`.  En Docker:
`docker exec -w /data etape-server python /app/tools/etape_diag.py` y
despues `docker cp etape-server:/data/etape-diag-....zip .`.

### 8.2 Metricas

`GET /metrics` (y `/api/v1/metrics`) da los numeros del servidor en una pagina
de texto con el formato de Prometheus (0.0.4), para cualquier programa que lo
lea.  La API tiene que estar encendida (`--api-port`, 4.1).  La pagina:

- no nombra ningun volumen, trabajo, fichero, unidad, direccion ni carpeta;
- no toca las cintas ni espera a una carpeta: llega en 5 segundos aunque una parte
  del servidor no conteste.  Esa parte entonces no esta
  (`etape_scrape_collector_success` 0) o, en el peor caso, la pagina solo dice de
  que servidor es (`etape_metrics_up` 0).  El log lo dice una vez, `ETAPE WARNING:
  METRICS OF "disk" NOT COLLECTED ...` o `ETAPE WARNING: THE METRICS WERE NOT
  COLLECTED ...`, y otra cuando se acaba (`COLLECTED AGAIN`);
- cuenta desde el arranque del servidor: sus contadores vuelven a 0 con un reinicio.

**Quien la puede leer.**  Quien tiene el permiso de ver (7.3): una sesion, una clave
de servicio o, sin usuarios, el token de la API.  Todos ellos abren mucho mas que
esta pagina.  Para un programa de supervision hay un token propio, que abre esta
pagina y nada mas:

1. Hacerlo junto a la configuracion, con la cuenta del servidor.  En Linux:

   ```
   sudo -u etape sh -c 'umask 077; python3 -c "import secrets; print(secrets.token_urlsafe(32))" > /srv/etape/metrics-token'
   ```

   En Windows, en PowerShell, en la carpeta de `etape.json` (sus ficheros tienen los
   permisos de la carpeta):

   ```
   python -c "import secrets; print(secrets.token_urlsafe(32))" | Set-Content -Encoding ascii metrics-token
   ```

   Vale cualquier texto de 32 a 512 caracteres sin espacios.
2. Decirlo en la configuracion, `"metrics": {"token_file": "metrics-token"}` (4.2),
   y reiniciar el servidor (2.3).  Si el fichero no se puede
   leer o no es un token, `ETAPE WARNING: METRICS TOKEN NOT READ (fichero):
   motivo`, y la pagina sigue con las credenciales de la API.
3. Probarlo en esa maquina:

   ```
   sudo sh -c 'curl -H "Authorization: Bearer $(cat /srv/etape/metrics-token)" http://127.0.0.1:3495/metrics'
   ```

   En Windows, en PowerShell, en la carpeta del fichero:

   ```
   curl.exe -H "Authorization: Bearer $(Get-Content metrics-token)" http://127.0.0.1:3495/metrics
   ```

Para cambiarlo, cambiar el fichero: el servidor lo lee otra vez cada minuto mientras
alguien pregunta, sin reiniciar (7.4.2).  Uno que se borra deja de abrir la pagina.

**Los ejemplos.**  En `deploy/monitoring/` hay tres ficheros para copiar y
cambiar:

| Fichero | Que es |
|---|---|
| [`prometheus.example.yml`](deploy/monitoring/prometheus.example.yml) | La configuracion de Prometheus.  A su lado van `etape-metrics-token`, una copia del token que solo su cuenta puede leer, y `etape-ca.pem`, la autoridad que firmo el certificado de la API.  Para comprobarla: `promtool check config prometheus.example.yml`. |
| [`etape-alerts.yml`](deploy/monitoring/etape-alerts.yml) | Reglas: un servidor que no contesta o que no esta listo, cada alerta del servidor (8.3), un disco que se llena en un dia, confirmaciones lentas, una peticion que no acaba y, con alta disponibilidad, un lease que no se renueva.  Para comprobarlas: `promtool check rules etape-alerts.yml`. |
| [`etape-grafana-dashboard.json`](deploy/monitoring/etape-grafana-dashboard.json) | Un tablero de Grafana: Dashboards, New, Import dashboard, y despues elegir arriba el Prometheus propio. |

**Desde otra maquina.**  La API solo sale de su maquina con TLS y usuarios.  Tres
maneras:

- **TLS y usuarios**: `--api-host`, `--api-tls-cert` y `--api-tls-key`, con al menos
  un usuario (7.4).  En el cortafuegos, el puerto de la API solo para los
  administradores y para Prometheus.  Prometheus usa el token de las metricas.
- **Un recolector en la maquina del servidor** (el propio Prometheus, o un agente que
  reenvia lo que lee): lee `http://127.0.0.1:3495/metrics`, y la API sigue cerrada a
  la red.
- **Un proxy inverso en esa maquina**, con su certificado, que solo pasa `/metrics` a
  `http://127.0.0.1:3495/metrics`, con la cabecera `Authorization` tal como llego.

**Docker.**  La API del contenedor esta en el loopback del contenedor, y un recolector
de fuera no llega a ella: abrirla con TLS y usuarios (`INSTALL.md`, 5.2, paso 4), o
poner el recolector en la red del contenedor (`--network container:etape-server`).  El
fichero del token va en el volumen, como `cloud.json` en ese capitulo.

**Alta disponibilidad.**  Solo el nodo que sirve tiene servidor, y por tanto pagina:
leer los dos nodos, y uno de ellos no contesta.  La regla de un servidor muerto es
entonces de los dos juntos (esta en los comentarios de `etape-alerts.yml`).  Dar a cada
nodo su nombre con `--instance-name` (4.1), en su orden `per_drive_node.py run`.

**Las metricas.**  `counter`: solo sube, y lo que sirve es su ritmo.  `gauge`: el valor
de ahora.  `histogram`: `_bucket`, `_sum` y `_count`, en segundos.

| Metrica | Tipo | Etiquetas | Que es |
|---|---|---|---|
| `etape_build_info` | gauge | `version`, `protocol`, `python` | Lo que corre; siempre 1. |
| `etape_server_info` | gauge | `instance_name`, `store_id` | Que servidor es: `--instance-name` y la identidad de su almacen; siempre 1. |
| `etape_server_start_time_seconds` | gauge | - | Cuando arranco (hora Unix, como todas las que acaban en `timestamp_seconds`). |
| `etape_metrics_up` | gauge | - | 0: esta pagina solo dice de que servidor es. |
| `etape_metrics_last_success_timestamp_seconds` | gauge | - | Cuando se recogieron las metricas por ultima vez.  No esta antes de la primera. |
| `etape_ready` | gauge | - | Si puede servir cintas, como `GET /api/v1/ready`. |
| `etape_not_ready` | gauge | `reason` | Por que no: 1 en cada motivo que hay ahora. |
| `etape_server_draining` | gauge | `action` | 1 mientras un reinicio (`restart`) o una parada (`stop`) planificados esperan a que no haya ningun volumen montado (2.4). |
| `etape_process_cpu_seconds_total` | counter | - | Tiempo de procesador del servidor. |
| `etape_process_threads` | gauge | - | Sus hilos. |
| `etape_api_errors_total` | counter | - | Respuestas de la API con estado 500. |
| `etape_scrape_collector_success` | gauge | `collector` | 0: esa parte de la pagina no se recogio. |
| `etape_scrape_collector_duration_seconds` | gauge | `collector` | Cuanto tardo. |
| `etape_requests_total` | counter | `system`, `library`, `command` | Peticiones de z/OS que acabaron. |
| `etape_request_failures_total` | counter | `system`, `library`, `status` | Las que no acabaron bien, por estado. |
| `etape_request_seconds` | histogram | `system`, `library`, `command` | Tiempo en el servidor, sin la red, de una confirmacion (`FSYN`), una descarga (`UMNT`) o un montaje (`MNTS`). |
| `etape_write_seconds_total` | counter | `system`, `library` | Tiempo de las peticiones de escritura en el servidor. |
| `etape_read_seconds_total` | counter | `system`, `library` | Tiempo de las peticiones de lectura en el servidor. |
| `etape_mount_requests_total` | counter | `system`, `library`, `status` | Peticiones de montaje por el estado de su respuesta.  Mientras una cinta viene de la nube z/OS vuelve a preguntar (7), asi que son mas que los montajes. |
| `etape_mounts_ended_total` | counter | `system`, `library`, `how` | Montajes que acabaron: descargados por z/OS (`unloaded`) o con su sesion (`session_lost`). |
| `etape_mounts_active` | gauge | `system`, `library` | Volumenes montados ahora. |
| `etape_sessions` | gauge | `system`, `library` | Sesiones de ahora: una por unidad y, con `library=""`, la sesion de control. |
| `etape_sessions_opened_total` | counter | `system`, `library` | Sesiones que empezaron. |
| `etape_sessions_ended_total` | counter | `system`, `library`, `reason` | Sesiones que acabaron, por que. |
| `etape_received_bytes_total` | counter | `system`, `library` | Bytes recibidos de z/OS, tal como viajan (comprimidos, si lo van). |
| `etape_sent_bytes_total` | counter | `system`, `library` | Bytes enviados a z/OS, tal como viajan. |
| `etape_written_bytes_total` | counter | `system`, `library` | Bytes de la cinta escritos, sin comprimir. |
| `etape_read_bytes_total` | counter | `system`, `library` | Bytes de la cinta leidos, sin comprimir, con los leidos por adelantado. |
| `etape_written_blocks_total` | counter | `system`, `library` | Bloques y marcas de cinta escritos. |
| `etape_read_blocks_total` | counter | `system`, `library` | Bloques y marcas de cinta leidos, con los leidos por adelantado. |
| `etape_mount_verify_seconds` | histogram | `system`, `library` | Tiempo de leer una imagen entera para verificarla, en los montajes que tuvieron que hacerlo. |
| `etape_mount_verify_total` | counter | `system`, `library`, `source` | Montajes cuya imagen se leyo entera (`read`) o cuya huella guardada valia (`kept`). |
| `etape_mount_verify_bytes_total` | counter | `system`, `library` | Bytes leidos para eso. |
| `etape_meter_errors_total` | counter | - | Cuentas que fallaron y se perdieron.  Debe ser 0. |
| `etape_requests_running` | gauge | `library` | Peticiones en curso ahora, con los finales de sesion. |
| `etape_oldest_request_seconds` | gauge | `library` | Cuanto lleva la mas antigua; si solo sube, mirar la carpeta. |
| `etape_listener_accepting` | gauge | - | Si el puerto de las unidades toma conexiones. |
| `etape_listener_connections` | gauge | - | Sus conexiones de ahora. |
| `etape_listener_fenced_units` | gauge | - | Unidades fuera de servicio hasta que el servidor arranque otra vez. |
| `etape_listener_accept_errors_total` | counter | - | Conexiones que no se pudieron aceptar. |
| `etape_sessions_limit` | gauge | - | Sesiones que toma como mucho. |
| `etape_system_control_connected` | gauge | `system` | Si ese z/OS tiene su sesion de control. |
| `etape_system_last_hello_timestamp_seconds` | gauge | `system` | Cuando empezo por ultima vez una sesion suya.  Solo con `systems` (4.2.1), y desde la primera. |
| `etape_system_sessions` | gauge | `system`, `transport` | Sesiones de ese z/OS ahora, con la de control: por TLS (`tls`) y en claro (`clear`).  Esta y las cuatro siguientes, solo con las opciones `--etp2-tls-*` (4.5.2). |
| `etape_etp2_tls_handshakes_total` | counter | - | Saludos TLS que acabaron bien. |
| `etape_etp2_tls_handshake_failures_total` | counter | `reason` | Los que no: `client_expired`, `client_not_yet`, `client_ca`, `client_invalid` (el certificado de z/OS), `server_refused` (z/OS no acepta el del servidor), `nothing_common`, `closed`, `timeout` u `other`. |
| `etape_etp2_tls_refusals_total` | counter | `system`, `reason` | Sesiones rechazadas por su TLS: `tls_required`, `tls_not_enabled`, `certificate_required` o `certificate_mismatch`. |
| `etape_etp2_tls_certificate_expiry_timestamp_seconds` | gauge | `certificate`, `system` | Cuando caduca el certificado del servidor (`server`), la primera de las CA de clientes (`client_ca`) y el ultimo que enseno cada z/OS (`system`). |
| `etape_library_info` | gauge | `library`, `library_id`, `drive_type`, `standalone`, `storage` | Lo que es; siempre 1. |
| `etape_library_open` | gauge | `library` | Si esta en servicio: 0 mientras falta su carpeta.  Entonces tampoco estan las metricas que salen de ella. |
| `etape_library_units` | gauge | `library` | Sus unidades, de todos sus sistemas. |
| `etape_library_volumes` | gauge | `library`, `medium` | Sus volumenes. |
| `etape_library_scratch_volumes` | gauge | `library`, `medium` | Los que son scratch; en una libreria stand-alone, los que un montaje puede tomar ahora. |
| `etape_library_scratch_threshold_volumes` | gauge | `library`, `medium` | El umbral del aviso (6.4).  Solo en una libreria stand-alone. |
| `etape_library_retained_volumes` | gauge | `library` | Volumenes retenidos (6.5). |
| `etape_library_retained_oldest_timestamp_seconds` | gauge | `library` | Desde cuando lo esta el mas antiguo.  No esta si no hay ninguno. |
| `etape_library_disk_size_bytes` | gauge | `library` | Tamano del sistema de ficheros de su carpeta. |
| `etape_library_disk_free_bytes` | gauge | `library` | Su espacio libre.  Ninguna de las dos esta mientras la carpeta no contesta. |
| `etape_library_disk_state` | gauge | `library`, `state` | El estado de 4.3.1: 1 en el que tiene ahora. |
| `etape_library_disk_check_timestamp_seconds` | gauge | `library` | Cuando dijo la carpeta su espacio por ultima vez. |
| `etape_library_quarantine_size_bytes` | gauge | `library` | Lo que su cuarentena ocupa del disco (6.3.1).  Se mide cada 10 minutos. |
| `etape_library_quarantine_folders` | gauge | `library` | Cuantas carpetas hay en ella. |
| `etape_library_quarantine_check_timestamp_seconds` | gauge | `library` | Cuando se midio por ultima vez.  Ninguna de las tres esta antes de la primera. |
| `etape_library_quarantine_not_purged_folders` | gauge | `library` | Carpetas que la ultima purga no pudo borrar.  No esta hasta que este servidor hace una. |
| `etape_library_scratch_refused` | gauge | `library` | Si no toma montajes scratch nuevos porque su disco esta demasiado lleno (`refuse_scratch_percent`, 4.3.1). |
| `etape_library_folder_silent_seconds` | gauge | `library` | Cuanto lleva sin contestar; 0 mientras contesta.  Se le pregunta cada `interval_seconds` de `disk_space` (4.2). |
| `etape_audit_journal_up` | gauge | - | Si el diario de auditoria toma registros. |
| `etape_library_rmm_volumes` | gauge | `library`, `state` | Volumenes con una orden a DFSMSrmm (6.5): enviada y sin confirmar (`unverified`), por enviar (`wanted`) o rechazada (`failed`).  Solo con `rmm_agent`. |
| `etape_library_cloud_state` | gauge | `library`, `state` | El estado de sus copias (4.3.3).  Esta y las dos siguientes, solo con `cloud`. |
| `etape_cloud_paused` | gauge | - | Si un operador paro las copias. |
| `etape_cloud_queued_volumes` | gauge | `kind` | Volumenes que esperan su copia (`copy`) o volver (`recall`). |
| `etape_image_scrub_volumes_total` | counter | `result` | Imagenes que el repaso periodico leyo (`ok`, `mismatch`) o dejo para despues (`skipped`).  Esta y las seis siguientes, solo con `image_scrub`. |
| `etape_image_scrub_interval_seconds` | gauge | - | Cada cuanto se repasa una imagen (`days`). |
| `etape_library_image_mismatch_volumes` | gauge | `library` | Volumenes cuya imagen no es la que se escribio (6.5). |
| `etape_library_image_scrub_unchecked_volumes` | gauge | `library` | Volumenes que el repaso no ha leido todavia. |
| `etape_library_image_scrub_oldest_timestamp_seconds` | gauge | `library` | Cuando leyo la imagen que lleva mas tiempo sin repasar. |
| `etape_library_image_scrub_reading` | gauge | `library` | Si ahora lee una imagen de la libreria. |
| `etape_library_image_scrub_late` | gauge | `library` | Si ese repaso mas antiguo tiene mas del doble de `days` (6.5). |
| `etape_ha_info` | gauge | `node` | Que nodo es; siempre 1.  Esta y las seis siguientes, solo con `ha`. |
| `etape_ha_epoch` | gauge | - | La epoca que tomo. |
| `etape_ha_state` | gauge | `state` | El estado de su epoca. |
| `etape_ha_permit_remaining_seconds` | gauge | - | Cuanto puede escribir aun si su lease no se renueva. |
| `etape_ha_standbys` | gauge | - | Nodos que tomarian el relevo. |
| `etape_ha_lease_renewals_late_total` | counter | - | Renovaciones del lease que tardaron demasiado. |
| `etape_ha_lease_renewal_failures_total` | counter | - | Renovaciones que fallaron. |
| `etape_certificate_end_timestamp_seconds` | gauge | `use` | Cuando caduca cada certificado que usa el servidor, en segundos Unix. |
| `etape_system_clock_difference_seconds` | gauge | `system` | Cuanto adelanta la hora UTC de un z/OS a la del servidor (negativo: atrasa), la ultima vez que la dijo.  Unos segundos de atraso pueden ser lo que tardo el mensaje en llegar. |
| `etape_alert_active` | gauge | `alert`, `severity`, `library`, `system` | Una por cada alerta activa (8.3); siempre 1. |
| `etape_alerts_sent_total` | counter | `destination` | Mensajes que el destino tomo. |
| `etape_alerts_failed_total` | counter | `destination` | Intentos que fallaron. |
| `etape_alerts_dropped_total` | counter | `destination` | Mensajes que nunca le llegaron. |
| `etape_alert_destination_up` | gauge | `destination` | Si tomo los ultimos. |

Lo que dicen las etiquetas:

- `system`: el z/OS, por su nombre en `systems` (4.2.1); vacia sin ellos.
- `library`: su nombre; vacia, lo que no es de ninguna (las sesiones de control).
- `status`: `0` bien, `1` en uso, `2` no existe, `3` solo lectura, `4` hay que
  recuperarla, `5` peticion no valida, `6` no soportada, `7` la cinta viene de la nube, se
  esta comprobando o es de una libreria que no esta en servicio, y z/OS vuelve a
  preguntar (ningun trabajo falla por el), `none` sin respuesta.
- `command`: `HELO` empieza una sesion, `MNTS` monta, `UMNT` descarga, `WBAS` escribe,
  `RABS` lee, `FSYN` confirma en disco; `AFSP`, `ABSP` y `ALOC` posicionan; `SCRA` y
  `SCRV`, la vuelta a scratch; `RMMQ` y `RMMR`, las ordenes a DFSMSrmm; `AUDT`, la
  auditoria; `other`.
- `reason` de una sesion: `closed` por z/OS, la buena; `lost`, su conexion fallo;
  `superseded` por otra mas nueva de su unidad; `timeout`; `protocol`; `refused`, con una
  respuesta que la acaba; `given_up`, z/OS no espero la respuesta; `error`; `stop` del
  servidor; `other`.
- `reason` de no estar listo: `listener_not_started`, `listener_not_accepting`,
  `libraries_not_open`, `ha_no_permit`, `ha_epoch_not_held`, `ha_mounts_held` y
  `server_ending` (acaba por un reinicio o una parada planificados, 2.4).
- `medium`: `MEDIA1` a `MEDIA4` (1.2).
- `use`: `api`; `etp2` y `etp2-ca`, el del puerto ETP2 y las autoridades de los z/OS (4.5.2);
  `node` y `node-ca`, el de la puerta del nodo y su autoridad (4.4); y los ficheros `ca_file`: `cloud-ca` (4.3.3) y `alerts-ca/` con el nombre de un destino (8.3).

### 8.3 Alertas

El servidor mira cada 5 segundos lo que necesita a alguien.  Cada cosa que encuentra es
una **alerta**: empieza, puede cambiar (otro volumen en ella) y acaba sola cuando se
arregla su causa.  Nadie tiene que cerrarla.  Las alertas estan siempre encendidas, sin
nada en la configuracion: en la web (Alertas), en `GET /api/v1/alerts`, en las metricas
(`etape_alert_active`), en el log (`ETAPE ERROR|WARNING: ALERT ...` y `ETAPE: ALERT ...
HAS ENDED ...`) y como eventos JSON en la salida estandar (`alert_raised`,
`alert_changed` y `alert_ended`).  Con destinos en la configuracion, el servidor ademas
las envia.

**Un servidor muerto no avisa.**  Alguien tiene que mirar desde fuera: la regla `up ==
0` de Prometheus (8.2), `GET /api/v1/ready` (7.1), o quien recibe las alertas, que echa
de menos el latido (`heartbeat_minutes`, mas abajo).  Cuando el servidor vuelve,
`server.unclean_stop` dice que acabo sin su parada ordenada.

| Alerta | Gravedad | Empieza | Acaba | Que hacer |
|---|---|---|---|---|
| `scratch.refused` | `critical` | Una libreria no toma montajes scratch nuevos: su disco paso `refuse_scratch_percent` (4.3.1). | Baja un punto de ese porcentaje. | Hacer sitio (4.3.1, 6.3).  Lo que esta montado y las cintas que un trabajo pide por su nombre siguen; el que pide una scratch de esa libreria acaba en error. |
| `folder.silent` | `critical` | La carpeta de una libreria lleva 60 s sin contestar o sin poder leerse.  Se mira cada `interval_seconds` de `disk_space` (60 por defecto): ese tiempo se suma. | 30 s despues de que conteste. | Mirar el disco, el NAS y su red (4.3.2).  Mientras, los trabajos de esa libreria esperan o fallan; las demas siguen. |
| `disk.space` | `warning` o `critical` | El disco pasa un umbral de `disk_space`. | Baja un punto del umbral. | Liberar o anadir espacio antes de que se llene (4.3.1, 6.3). |
| `scratch.supply` | `warning` (pocas) o `critical` (ninguna) | Una libreria stand-alone esta por debajo de su umbral. | Vuelve a estar por encima. | Devolver volumenes a scratch o anadir (6.4).  En una libreria SMS el aviso es de OAM. |
| `volume.retained` | `warning` | Un volumen lleva 60 s retenido. | No queda ninguno. | La web, Retenidos (6.5): liberarlo, volver atras o sustituirlo. |
| `zos.unreachable` | `critical` | La conexion de un z/OS se perdio y lleva 120 s sin ninguna sesion. | Tiene una. | Mirar la red y ETAPESRV: `F ETAPESRV,STATUS` (5).  Un DEACTIVATE ordenado no es una alerta.  De un z/OS que no se ha conectado desde que arranco el servidor no se dice nada: tras un reinicio, mirarlo en la web (Resumen, Servidores) o en `etape_system_control_connected`. |
| `zos.control_lost` | `warning` | Un z/OS lleva 120 s con unidades conectadas y sin sesion de control. | La tiene. | Sigue leyendo y escribiendo, pero sin vueltas a scratch, ordenes a DFSMSrmm ni auditoria.  Mirar el log de ETAPESRV; si no vuelve, un DEACTIVATE y un ACTIVATE planificados (2.3). |
| `zos.tls` | `warning` | Durante 60 s: un z/OS con `tls` tiene sesiones en claro (solo puede en `optional`), o hubo 5 rechazos por su TLS en 5 minutos.  Sin sistema: vienen de una direccion que no es de ninguno (un saludo que falla no dice nombre: con un solo sistema con `tls` y sin `addresses`, se le cuenta a el), o los ficheros de `--etp2-tls-*` cambiaron y no valen. | 60 s despues de que deje de pasar. | 4.5.2: la tabla de lo que ve el operador.  Los ficheros: el motivo esta en el texto; arreglarlo antes de que acabe el certificado viejo.  Si las sesiones en claro son las que quedaban abiertas al encender la politica, un DEACTIVATE y un ACTIVATE. |
| `audit.stopped` | `critical` | El diario de auditoria no se puede escribir desde hace 60 s. | Se vuelve a escribir. | Mirar el disco y la carpeta de la libreria principal.  Mientras, se pueden perder registros: el diario lleva despues un GAP que dice cuantos. |
| `audit.gap` | `warning` | Se perdieron registros de auditoria de un z/OS (un GAP, 8). | 1 hora despues del ultimo. | Nada que arreglar: el diario tiene cada uno, y la alerta su suma.  Si se repite, mirar la carga y la conexion de ese sistema. |
| `image.mismatch` | `critical` | El repaso periodico (`image_scrub`) encuentra una imagen que no es la que se escribio. | 60 s despues de leer una imagen buena (el repaso o "Comprobar la imagen"). | No escribir en ella: otra copia de los datos y "Comprobar la imagen" (6.5).  Mirar el disco. |
| `image.late` | `warning` | El repaso periodico lleva una hora con retraso: el repaso mas antiguo de una libreria tiene mas del doble de `days` (nunca en la primera vuelta). | Se pone al dia. | Subir `mb_per_second` o `days` (6.5); si el log dice que una imagen, un diario o la carpeta no se lee, mirar el disco y sus permisos. |
| `mount.loop` | `warning` | Se rechazo el bucle de montajes de un volumen (6.1). | 1 hora despues del ultimo. | Mirar el trabajo: pide el volumen con unas etiquetas que no tiene. |
| `unit.fenced` | `warning` | Una unidad lleva 30 s fuera de servicio. | El servidor arranca otra vez. | Las demas unidades siguen.  Sin trabajos de cinta, un reinicio planificado del servidor (2.3), y el log a soporte (8.1). |
| `listener.stopped` | `critical` | El puerto de las unidades lleva 30 s sin tomar conexiones. | Lleva 30 s tomandolas. | Mirar el log: ficheros abiertos (4.1) o la red de la maquina.  Si sigue, reiniciar el servidor (2.3). |
| `cloud.failing` | `warning` | Las copias de una libreria llevan 15 min fallando o con retraso (nunca mientras estan paradas). | Llevan 5 min bien. | `python tools/etape_cloud.py probe`: el almacen, la red y sus credenciales (4.3.3).  Las cintas siguen en el disco. |
| `cloud.missing` | `critical` | Una cinta que solo esta en la nube no esta alli, o esta en otro sitio. | Se vuelve a encontrar. | No borrar nada: mirar el bucket, sus borrados y sus reglas de ciclo de vida (4.3.3). |
| `library.partial` | `warning` | Al abrir una libreria, en el arranque o al volver su carpeta, no se pudo leer una parte (`problems` dice cual). | En el siguiente arranque. | El log dice que fichero y por que.  Arreglarlo y reiniciar el servidor. |
| `library.missing` | `critical` | Una libreria de la configuracion lleva 60 s sin estar en servicio.  `reason` dice por que: su carpeta no contesta (`unreached`), no esta montada (`not_mounted`) o esta vacia (`empty`), la tiene otro servidor (`held`) o no se pudo abrir (`failed`). | Entra en servicio. | Mirar el disco, el NAS y su red (4.3.2), y el log, que dice el detalle.  Entra sola cuando su carpeta vuelve, sin reiniciar nada (con `held` y `not_mounted` puede hacer falta: 4.3.2).  Mientras, los montajes de sus cintas esperan y las demas librerias siguen; de ella no se da `folder.silent` ni `scratch.supply`. |
| `api.errors` | `warning` | 5 peticiones de la API acabaron con un error interno en 5 min. | 15 min sin eso. | Las cintas no dependen de ella.  Mandar el log a soporte (8.1). |
| `login.failures` | `warning` | 10 entradas a la API con una contrasena mala en 10 min, de quien sean y desde donde sean; o 20 en 6 h, con alguna en la ultima media hora: quien prueba despacio, al paso que dejan los bloqueos. | 15 min sin que sea asi. | Quien y desde donde lo dice el diario de administracion (7.6), nunca la alerta.  Si no es alguien que se equivoca, cerrar esa direccion en el cortafuegos (4.5.1). |
| `users.missing` | `critical` | El servidor tuvo usuarios y su fichero ya no tiene ninguno, o el fichero no se puede leer: no entra nadie. | Vuelve a tenerlos. | Las cintas siguen.  Recuperar el fichero o crear el primero otra vez (7.2.2). |
| `server.unclean_stop` | `warning` | El servidor arranco y el anterior no habia acabado bien. | 1 hora. | Mirar por que: la corriente, la memoria, alguien que lo mato.  Despues, los volumenes retenidos (6.5, 9.3). |
| `server.draining` | `warning` | Un reinicio o una parada planificados llevan 60 s esperando a que no haya ningun volumen montado. | Se hace, se cancela o acaba su plazo. | Nada, si se esperaba: `python tools/etape_drain.py status` dice que trabajos espera, y `cancel` lo cancela (2.4). |
| `server.drain_expired` | `warning` | Uno de ellos acabo su plazo sin hacerse.  El servidor sigue como estaba. | 1 hora. | Pedirlo otra vez cuando acaben los trabajos que se esperaban, o con mas plazo (2.4). |
| `alerts.undelivered` | `warning` | Un destino lleva 15 min sin tomar las alertas. | Las toma. | La web, Alertas, dice el ultimo error.  Arreglarlo: lo que espera se envia entonces. |
| `certificate.ending` | `warning` o `critical` | A un certificado que usa el servidor le quedan 30 dias o menos (`critical`: 7 o menos, o ya caduco).  `uses` dice cual (8.2). | Uno con mas tiempo esta en servicio, unos 30 s despues de copiarlo. | Renovarlo en los mismos ficheros, sin reiniciar: el de la API, 7.1; los de un nodo, 4.4; un `ca_file`, el de su almacen o su recolector.  Si la instalacion los usa de vida corta y los renueva con menos de 30 dias, quitar esta alerta con `mute`. |
| `certificate.refused` | `warning` | Los ficheros de un certificado llevan 2 min con uno que no se puede usar.  `reason` dice por que: no se lee (`unread`), no es un certificado o una clave (`not_pem`), la clave no es la suya (`mismatch`), tiene contrasena (`encrypted`), ha caducado (`ended`), no vale todavia (`not_yet`) o no es de la autoridad de los nodos (`untrusted`). | Los ficheros valen. | El de antes sigue en servicio: nada se ha parado.  Copiar el bueno antes de que caduque aquel, o de reiniciar el servidor, que ya no arrancaria la API con este.  Si se reinicio asi, el texto dice `THE MANAGEMENT API IS NOT STARTED`: las cintas se sirven y la web no.  Copiar el bueno y reiniciar el servidor, que es lo que pide el `reason` `restart` cuando los ficheros ya valen. |
| `rmm.refused` | `warning` | DFSMSrmm rechaza las ordenes de un volumen desde hace 30 min, dos veces al menos.  El tiempo en que la STC no pregunta, como con z/OS parado, no cuenta.  `rc` y `reason` son los de la mas antigua. | Las hace, o el volumen ya no las necesita (media hora despues de `rmm_pending_every` o de una pasada de `scratch_reclaim`, lo que sea mas largo: 1 hora tal como vienen). | La web, Retenidos (6.5), tiene la orden; el RC y la razon, el manual de codigos de DFSMSrmm.  Suele ser un permiso de la STC o el estado del volumen en DFSMSrmm.  El servidor lo intenta solo cada pocos minutos. |
| `ha.no_standby` | `warning` | Con `ha`, ningun otro nodo tomaria el relevo desde hace 10 min (parado, sin el almacen o en mantenimiento). | Uno espera. | Mirar el otro nodo y su `GET /api/v1/ha` (4.4). |
| `zos.clock` | `warning` | La hora UTC de un z/OS y la del servidor llevan 60 s con mas de 2 min de diferencia (`seconds`: positivo, z/OS adelanta). | La siguiente vez que z/OS dice su hora y es buena: al abrir una sesion o un fichero de cinta. | Poner en hora el que este mal, casi siempre el servidor (6.3).  Un z/OS por detras solo se ve al conectarse.  Si el reloj TOD de esa instalacion esta en hora local, quitar esta alerta con `mute`. |

El estado de las alertas esta en `.etape-alerts.json`, en el `etape-state` de la
libreria principal: tras un reinicio nadie recibe otra vez lo que ya recibio, y de una
alerta que acabo entretanto se dice que acabo.  Si ese fichero no se puede leer o
escribir, `ETAPE WARNING: ALERTS: ...`, y una alerta puede llegar dos veces.

**Donde se envian.**  `alerts`, en la configuracion (4.2), con cuatro destinos como
mucho:

```json
"alerts": {
  "destinations": [
    {"name": "operations", "type": "webhook",
     "url": "https://alerts.example.com/etape", "secrets_file": "alerts-operations.json"},
    {"name": "chat", "type": "webhook", "format": "text",
     "secrets_file": "alerts-chat.json", "min_severity": "critical"},
    {"name": "logs", "type": "syslog", "host": "192.0.2.30", "transport": "tls",
     "ca_file": "logs-ca.pem"}],
  "repeat_hours": 24,
  "heartbeat_minutes": 5,
  "mute": []
}
```

| Clave | Valores | Por defecto | Que es |
|---|---|---|---|
| `destinations` | de 0 a 4 | ninguno | Adonde van. |
| `repeat_hours` | 0-168 | 24 | Una alerta que sigue activa se envia otra vez pasadas esas horas; 0, nunca. |
| `heartbeat_minutes` | 0 o 1-1440 | 0 | Cada cuantos minutos se dice a cada destino que el servidor vive; 0, nunca. |
| `mute` | nombres de la tabla de arriba | ninguna | Alertas que este servidor no tiene: ni se envian ni estan en la web ni en las metricas. |

De cada destino:

| Clave | Valores | Por defecto | Que es |
|---|---|---|---|
| `name` | 1-32 de a-z 0-9 . _ - | obligatoria | Como lo llaman la web y el log. |
| `type` | `webhook` o `syslog` | obligatoria | |
| `min_severity` | `warning` o `critical` | `warning` | Con `critical`, solo esas. |
| `ca_file` | fichero PEM | las del sistema | Las autoridades de su certificado; con el, solo esas.  En un syslog, solo con `transport` `tls`: con `udp` o `tcp` es un error de la configuracion, y el servidor no arranca. |
| `url` (webhook) | `https://...` | la de `secrets_file` | Adonde se manda el mensaje. |
| `format` (webhook) | `etape` o `text` | `etape` | Todos los campos, o una linea para un chat. |
| `secrets_file` (webhook) | fichero JSON | ninguno | Los secretos, mas abajo. |
| `allow_http` (webhook) | bool | false | Permite `http` a otra maquina.  No junto con un `bearer_token` ni con un usuario en la `url`: entonces no se envia nada, y la web dice por que.  Una `hmac_key` si se puede usar. |
| `host` (syslog) | nombre o direccion | obligatoria | El recolector. |
| `transport` (syslog) | `udp`, `tcp` o `tls` | obligatoria | Solo `tls` dice que llego. |
| `port` (syslog) | 1-65535 | 514 con `udp`, 6514 con `tls`; obligatoria con `tcp` | |
| `facility` (syslog) | `user`, `daemon`, `local0` a `local7` | `local0` | |

Solo se cambian en el fichero, y con un reinicio (2.3); la API rechaza un cuerpo que las
nombra (400).  Un destino que no contesta, o cuyo `secrets_file` o `ca_file` falta o
esta mal, nunca para el servidor ni sus cintas.  Un error en la forma de `alerts` es un
error de la configuracion, y el servidor no arranca (4.1).

**Los secretos** de un webhook nunca estan en la configuracion, sino en su
`secrets_file`, que solo deberia poder leer la cuenta del servidor:

```json
{"url": "https://chat.example.com/hooks/T0/B0/secret",
 "bearer_token": "...", "hmac_key": "at least 32 characters"}
```

Los tres son opcionales.  La direccion de un chat es un secreto: quien la tiene puede
escribir en el.  Ponerla aqui y no en la configuracion, que el paquete de diagnostico
(8.1) copia.  Se lee en cada mensaje: para cambiar un secreto, cambiar el fichero, sin
reinicio.  Si otros lo pueden leer, el log lo dice.

**Lo que recibe un webhook.**  Un `POST` con `Content-Type: application/json`.  Con
`format` `etape`:

```json
{"schema": 1, "event_id": "0123456789abcdef0123456789abcdef", "status": "firing",
 "alert": "volume.retained", "key": "volume.retained/LIB3490", "severity": "warning",
 "library": "LIB3490", "system": null,
 "summary": "LIBRARY LIB3490: 2 VOLUMES RETAINED: E00001 E00002",
 "details": {"count": 2, "volumes": ["E00001", "E00002"]},
 "raised": "2026-12-30T18:03:11Z", "resolved": null, "sent": "2026-12-30T18:23:12Z",
 "repeat": false, "dropped": 0,
 "server": {"name": "tape-server-1", "version": "x.y.z", "store_id": "00112233445566778899AABBCCDDEEFF"}}
```

- `status`: `firing`, `resolved` (acabo; `resolved` tiene la hora), `test` o `alive`
  (el latido).  En los dos ultimos, `alert`, `key` y `severity` son `null`.
- `key`: lo que distingue una alerta de otra: su nombre y su libreria, sistema o
  destino.  El `firing` y el `resolved` de una alerta tienen la misma.
- `event_id`: el mismo en cada intento de un mensaje.  Quien lo recibe dos veces puede
  tirar el segundo.
- `repeat`: ya se dijo antes y sigue.  `dropped`: cuantos mensajes anteriores a este se
  perdieron, porque el destino falto demasiado tiempo.
- `summary` esta en ingles y puede cambiar de una version a otra: un programa debe mirar
  los demas campos.  `details` lleva 20 volumenes como mucho; `count` los cuenta todos.

Con `format` `text`, lo que toman casi todos los chats: `{"text": "[WARNING] LIBRARY
LIB3490: 2 VOLUMES RETAINED: E00001 E00002 (tape-server-1)"}`, y al acabar `[RESOLVED] ...`.

| Cabecera | Que lleva |
|---|---|
| `Authorization` | `Bearer` y el `bearer_token`, o el usuario y la contrasena de la `url`. |
| `X-ETAPE-Event` | El `event_id`. |
| `X-ETAPE-Timestamp` | Con `hmac_key`: la hora del intento, en segundos Unix. |
| `X-ETAPE-Signature` | Con `hmac_key`: `v1=` y el HMAC-SHA256, en hexadecimal, de la hora, un punto y el cuerpo. |

Para comprobar la firma, con el cuerpo tal como llego, antes de leer su JSON:

```python
import hashlib, hmac, time

def is_ours(key, headers, body):
    when = headers['X-ETAPE-Timestamp']
    mine = hmac.new(key.encode(), when.encode() + b'.' + body, hashlib.sha256).hexdigest()
    return (hmac.compare_digest('v1=' + mine, headers['X-ETAPE-Signature'])
            and abs(time.time() - int(when)) < 300)
```

Cualquier 2xx es una entrega.  Una redireccion no se sigue.  El certificado se comprueba
siempre (TLS 1.2 o superior).  No hay proxy de salida.

**Lo que recibe un syslog.**  Un mensaje de la RFC 5424, en ASCII, de 480 octetos como
mucho por UDP y 2048 por TCP (con la cuenta de octetos, RFC 6587) o TLS (RFC 5425).  Su
gravedad es 2 en una critica, 4 en un aviso, 5 en una que acabo o en una prueba y 6 en
un latido:

```
<132>1 2026-12-30T18:23:12Z tape-server-1 etape 32512 volume.retained - LIBRARY LIB3490: 2 VOLUMES RETAINED: E00001 E00002 status=firing severity=warning key=volume.retained/LIB3490 library=LIB3490 raised=2026-12-30T18:03:11Z event_id=0123456789abcdef0123456789abcdef count=2 volumes=E00001,E00002 version=x.y.z store_id=00112233445566778899AABBCCDDEEFF
```

**Cuando un destino no la toma.**  El servidor lo intenta otra vez a los 1, 2, 4...
segundos, hasta cada 5 minutos, o cuando el receptor lo pide (`Retry-After`), mientras la
alerta siga activa, tambien tras un reinicio.  Una respuesta 4xx (salvo 408, 425 y 429),
una redireccion o un certificado que no vale esperan 5 minutos desde el principio: lo
tiene que arreglar una persona.  En el log, una vez, `ETAPE WARNING: ALERTS: nombre DOES
NOT TAKE THEM: error` y, cuando vuelve, `TAKES THEM AGAIN`.  Un destino nunca retrasa a
otro, ni a las cintas.  De las alertas que acabaron mientras faltaba guarda 256; mas
alla se pierden las mas antiguas, y `dropped` lo dice.

**Una prueba.**  En la web, Alertas, "Enviar una prueba", o `POST /api/v1/alerts/test
{"destination": "chat"}` (permiso `alert.test`, 7.3): una cada 10 segundos.  Lo que paso
con ella esta en "Ultimas entregas".  Por UDP y TCP nadie dice que llego: mirar el
recolector.

**El latido.**  Con `heartbeat_minutes`, cada destino recibe al arrancar el servidor, y
despues cada tantos minutos, un mensaje con `status` `alive`: `THE SERVER nombre IS
ALIVE, WITH 0 ACTIVE ALERTS` (`details`: `active`, `critical` y `heartbeat_minutes`).  Lo
que avisa es que falte: en el recolector, una regla que salte cuando no llega ninguno en
dos o tres veces ese tiempo, con `server.name` si hay varios servidores.  Va a todos los
destinos, tambien a los de `min_severity` `critical`; un chat lo ensenaria cada vez, asi
que para un chat es mejor un tiempo largo.  Uno que no llego no se guarda: va otro a los 5
minutos como mucho, y a los 15 min sin tomar ninguno hay `alerts.undelivered`.  No estan en
"Ultimas entregas".  Ni un servidor que se para ni uno cuyo vigilante no mira mandan mas.
En alta disponibilidad los manda el nodo que sirve.

**Alta disponibilidad.**  El nodo que toma el relevo lee el mismo estado y sigue con las
mismas alertas.  La configuracion es una, asi que el `secrets_file` y el `ca_file` tienen
que estar donde los dos nodos los encuentren.  Un relevo planificado no es una alerta.

**Volver atras** a una version que no tiene metricas ni alertas (la 0.1.7 o una anterior):
quitar antes `metrics` y `alerts` de la configuracion.  Ese servidor no las conoce y no
arranca (`ETAPE: CONFIGURATION ERROR`).  El fichero `.etape-alerts.json` lo ignora.  A la
0.1.8, que tiene alertas pero no estas: quitar `heartbeat_minutes`, y de `mute` los
nombres `certificate.ending`, `certificate.refused`, `rmm.refused`, `ha.no_standby`,
`zos.clock`, `zos.tls`, `scratch.refused`, `image.late`, `login.failures`,
`users.missing`, `server.draining` y `server.drain_expired`. La 0.1.8 y las anteriores
tampoco conocen esto, y hay que quitarlo antes: las claves `security`, `journal_reads`,
`refuse_scratch_percent` de `disk_space` (4.2), `tls` y `tls_names` de un sistema (4.5.2,
"Volver atras"), y las opciones `--etp2-tls-cert`, `--etp2-tls-key` y
`--etp2-tls-client-ca` (4.1).  La 0.1.7 y las anteriores no conocen tampoco la opcion
`--instance-name`.  Los usuarios, sus contrasenas y sus claves siguen valiendo en ella tal
como estan, sin nada que cambiar; de lo nuevo, no pide cambiar una contrasena puesta por
otro, y si falta el fichero de usuarios vuelve a la clave unica.  Al subir otra vez, una
contrasena que se cambio en ella cuenta como cambiada.

### 8.4 Archivar los meses antiguos de los diarios

La auditoria y el diario de administracion crecen siempre: cuanto se guarda, y
donde, lo decide cada instalacion.  El servidor no archiva ni borra nada por si
mismo.  Con el servidor en marcha, en su maquina:

```
python tools/etape_journals.py --config FICHERO list
python tools/etape_journals.py --config FICHERO archive --older-than 12 --dry-run
python tools/etape_journals.py --config FICHERO archive --older-than 12
python tools/etape_journals.py --config FICHERO archive --older-than 12 --remove-originals
python tools/etape_journals.py --config FICHERO verify
```

- `archive --older-than N` toma los meses anteriores a los ultimos N completos
  (`--journal audit` o `changes`, solo uno de los dos diarios).  Comprime cada
  fichero a su lado (`.gz`, cerca de una septima parte) y deja su sello
  (`.seal`): cuantos registros tenia, el numero y la hora del primero y del
  ultimo, la huella del ultimo y la del anterior al primero, y la del fichero.
  Nunca toma el mes en curso ni el ultimo fichero de un diario.
- El fichero original **se queda**.  Solo se quita con `--remove-originals`, y
  solo despues de leer otra vez el `.gz` entero y compararlo con el.  En Windows
  no se puede quitar mientras alguien lo lee: la orden lo dice, sigue con los
  demas y acaba con 1; se da otra vez.
- La orden acaba con 0 si hizo todo lo que se le pidio, y con 1 si no.  Un mes
  que no esta bien no se archiva: lo dice (`REFUSED`), no toca nada de el y sigue
  con los demas:

  | Dice | Que hacer |
  |---|---|
  | `its chain is broken at line ...`, `its line ... is damaged` | Al fichero le falta un registro, o tiene uno danado.  Devolverlo de una copia de seguridad (4.3), o dejarlo como esta: `verify` dira lo mismo. |
  | `its chain is broken: it begins with record ...` | No sigue al ultimo registro que hay del mes anterior: a ese mes le falta el final, o no esta ni su sello.  Devolver ese, no este. |
  | `it is not what it was when it was archived` | El fichero cambio despues de archivarlo (un disco, una copia mal devuelta).  Si `verify` solo da por roto el fichero, el bueno es el archivo: llevarse el fichero a otra carpeta, y se lee el `.gz`. |
  | `... cannot be opened` | El usuario que da la orden no puede leer el `.gz` o el sello, u otro programa lo tiene abierto. |
- Las busquedas, las descargas y `per_drive_audit.py verify` leen un mes
  archivado como antes.
- El `.gz` se puede llevar a otro sitio.  **El sello se queda siempre**: con el,
  la cadena se sigue comprobando de un mes al siguiente ("N records, chain OK;
  M of them by the seals of months that are not here: ..."), y las busquedas
  dicen que ese mes no esta (`away`).  Devolver el `.gz` a su carpeta basta para
  volver a leerlo.
- `verify` lee otra vez cada mes que tiene un sello y lo compara con el, el
  fichero tambien si sigue ahi, y sigue la cadena de la auditoria entera.  Acaba
  con 1 si algo no es lo que era (`BROKEN`).
- Una orden cortada (un corte de luz, un disco lleno) se da otra vez: lo hecho
  vale, y lo que quedo a medias se rehace.
- Cada orden deja dos lineas en el diario de administracion, con el usuario del
  sistema operativo que la dio: al empezar (`begun`; si no se puede escribir, no
  se hace nada) y al acabar, con lo que hizo: `whole`, `failed` o `interrupted`.
  Con `ha`, como las demas herramientas que escriben en el
  almacen, solo se admite cuando ningun servidor lo tiene.
- **Antes de volver a una version anterior del servidor**, que no conoce los
  `.gz`: descomprimir en su carpeta los meses cuyo original se quito
  (`gzip -dk etape-audit-AAAAMM.jsonl.gz`).

Que decidir: cuantos meses quedan como estan, si se quitan los originales, a que
sitio van los `.gz` y cuanto tiempo se guardan.  Sin decidirlo no hay que hacer
nada: todo sigue como hasta ahora.

## 9. Recuperacion sin IPL

ETAPE se disena para que **ningun error de cinta necesite un IPL**: un
trabajo pillado en una unidad siempre se puede terminar y la unidad vuelve
a servir.  Ante la duda ETAPE termina la E/S con error (el trabajo acaba
mal) antes que perderla; nunca repite escrituras inciertas.

### 9.1 Un trabajo pillado en una unidad

En orden:

1. **CANCEL del trabajo** (`C nombre`): termina en segundos (S222) y la
   unidad queda libre y se reutiliza.  ETAPE termina sola en ~1 minuto
   una E/S que ya no tiene dueno (`ETAP325W ORPHAN I/O ENDED ON UNIT dddd
   ... JOB=jjjjjjjj`: el trabajo que la pidio).  Si unos
   segundos despues sale `ETAP750W UNIT dddd ORPHAN I/O NOT ENDED`, no lo
   consiguio: lo intenta otra vez cada minuto, y en seguida con `FAIL,UNIT=`
   (punto 2) o con un DEACTIVATE.
2. Si la E/S esta retenida esperando al servidor: `F ETAPESRV,FAIL,UNIT=dddd`;
   el trabajo recibe en el mismo segundo el error permanente de su tipo de
   unidad y termina con su error de E/S: `IOS000I dddd,...,FEN,...` en una
   3480 (ERA 47), `...,EQC` en una 3490E (ERA 2C) y `...,IOE` en una 3590
   (equipment check).  Si contesta `ETAP321E`, cancelar el trabajo.
3. Un trabajo con FORCE: su E/S la libera el barrido de ETAPE
   (`ETAP350W REQUESTER GONE - RETAINED I/O FREED`).
4. Si z/OS muestra `IOS003A dddd,INTERVENTION REQUIRED`, la espera ya es de
   IOS, no de ETAPE: cancelar el trabajo.  Si no hay ninguna instancia de
   ETAPE activa (ETAPESRV acabo con el trabajo escribiendo), ETAPE acaba igualmente con error la E/S de la unidad
   asignada: no aparece
   IOS003A y el trabajo termina solo con su error de E/S, o con el CANCEL.

### 9.2 El servidor no contesta durante una lectura

La lectura del trabajo queda retenida (el trabajo espera, como con una
unidad que no responde) y ETAPE reconecta esa unidad, vuelve a montar el
volumen y repite la lectura por su posicion.  Las demas unidades siguen.
`ETAP310W ... SERVER SESSION LOST - READ WAITING` (cada minuto),
`ETAP311I ... READ RESUMED` al volver; `ETAP312E ... READ RECOVERY FAILED`
si no se puede: `F ETAPESRV,FAIL,UNIT=dddd` acaba esa lectura con error
(`ETAP313I`), y tambien cada E/S siguiente del volumen hasta que se
descarga, como un volumen cercado de una 3490E; el trabajo termina solo con
su error de E/S (o cancelarlo).  La unidad queda cercada para esa
lectura hasta que se descarga: cuando z/OS la descarga (el CANCEL, la
desasignacion), ETAPE suelta el cerco solo, `ETAP621I UNIT dddd READ FENCE
RELEASED AT ITS UNLOAD`, y la unidad vuelve a servir sin ninguna orden.

### 9.3 El servidor cae a mitad de una escritura

El trabajo acaba con error (`ETAP226E`) y el volumen queda retenido (6.5); la unidad sigue sirviendo.
No hacer nada con la unidad: retira sola su conexion perdida cuando el
trabajo la descarga (`ETAP339I`).  Si sale `ETAP347W`, 9.4.
Al volver el servidor, los trabajos siguientes montan con normalidad.  Un
trabajo que pide un montaje mientras tanto lo espera unos 30 segundos (2.4).
Si el servidor no ha vuelto, el montaje falla (S413): lanzar el trabajo otra
vez.  Mientras espera se puede cancelar o terminar con `FAIL,UNIT=`.

### 9.4 La STC muere o no se puede parar

- Parada ordenada con E/S retenidas: `F ETAPESRV,FAIL,UNIT=ALL`, despues
  `DEACTIVATE` y `P`.
- Si ETAPESRV muere de todos modos (CANCEL, ABEND): `S ETAPESRV` y
  `F ETAPESRV,ACTIVATE` (con `AUTOACT=YES`, solo el `S`: 2.1), con las
  salidas OCE como estan (no se recargan antes, ni con ETAPE activo:
  `INSTALL.md`, 7, "Guardar la biblioteca anterior").  La nueva STC reclama la
  anterior y libera los trabajos que esperaban.  Una unidad que no puede
  probar queda aislada (`ETAP307W`/`ETAP308I`, o `ETAP454W DEAD INSTANCE
  ABANDONED`): vuelve con `F ETAPESRV,RECOVER,UNIT=dddd` (o todas con
  `RECOVER,UNIT=ALL`) cuando z/OS la tenga libre (`ETAP450I`; `ETAP451E`: aun
  asignada, esperar o cancelar el trabajo, que dice `JOB=`; con
  `JOB=--------`, seccion 10).  Con ETAPE activo, el ACTIVATE y
  `STATUS` nombran cada unidad aislada que un trabajo aun tiene:
  `ETAP760W UNIT dddd PH02 ALLOCATED - CANCEL THE JOB IF IT WAITS, THEN
  RECOVER,UNIT=dddd JOB=jjjjjjjj`.  Ese trabajo puede seguir y acabar solo;
  si no avanza, nadie va a despertarlo: `C` y despues el RECOVER.
  Con ETAPE activo vale tambien para una unidad
  fuera de linea: el RECOVER la pone en linea (si el VARY no puede,
  `ETAP602W`, abajo).  `ETAP308I` dice el paso
  segun el estado: con ETAPE activo, RECOVER en linea; con ETAPE
  inactivo, RECOVER y despues ACTIVATE.  Una unidad aislada no impide
  recargar las salidas OCE ni el ACTIVATE siguiente: se recupera antes o
  despues.  (Hasta la 0.1.2 si podia impedirlo, con `ETAP104E` y `ETAP105I`
  con `S=10`: con esas versiones, recuperarlas todas antes; `INSTALL.md`,
  7.1, punto 1.)
- Con `ETAP454W DEAD INSTANCE ABANDONED`, el almacenamiento de la
  instancia muerta se queda hasta el siguiente IPL, porque una E/S que
  nadie puede dar por acabada podria usarlo aun: unos 290 KB de CSA y 128
  MB del comun de 64 bits cada vez.  ETAPE sigue sin el IPL; si se repite,
  planificar uno y avisar a soporte.
- La reclamacion deja el gancho de ETAPE en el
  camino de la E/S hasta que la nueva STC instala el suyo: un trabajo que
  aun tiene una unidad y hace E/S en ese momento termina con su error de
  E/S, sin `IOS003A`.  Si el ACTIVATE falla despues de la reclamacion, el
  gancho se queda (2.2): `F ETAPESRV,DEACTIVATE` sin unidades asignadas lo
  quita, o el siguiente ACTIVATE lo sustituye.
- **Si ese ACTIVATE se rechaza antes de la reclamacion**, deja todo como
  estaba.  Pasa con un error en ETAPECFG (`ETAP529E`, por ejemplo), con un
  z/OS o una maquina no admitidos o con las salidas OCE (`ETAP104E`).
  Responde `ETAP082E` y `ETAP622W` con R=2: el gancho de la STC que murio
  sigue puesto, y la E/S a una unidad que un trabajo tiene sigue acabando
  con su error.  (Con un error en `UNITS=` o `DEVICES=` dice solo
  `ETAP083E`, y tampoco toca nada.)  Corregir la causa y repetir
  `F ETAPESRV,ACTIVATE`, tambien con `AUTOACT=YES`: ETAPE no repite solo uno
  rechazado.  Si la causa esta en ETAPECFG, la STC tiene el
  miembro asignado: `P ETAPESRV` (repite `ETAP622W` y acaba), corregirlo,
  `S ETAPESRV` y `F ETAPESRV,ACTIVATE`.  Un `F ETAPESRV,DEACTIVATE` no sirve
  aqui: responde `ETAP622W` con R=2 y no quita nada.  Todo esto, desde la
  0.1.2: la 0.1.1 y la 0.1.0 dicen `ETAP250E`, y con ellas se hace de otro
  modo (`INSTALL.md`, 7, "Guardar la biblioteca anterior").
- Un trabajo que hace E/S en una unidad de ETAPE
  con la STC muerta (o en la ventana de la reclamacion) recibe el error de
  E/S de una unidad de cinta real y termina solo, como con un error
  permanente: `IOS000I dddd,...,FEN` (3480), `...,EQC` (3490E) o
  `...,IOE` (3590), y su error de OPEN/CLOSE o de escritura (por ejemplo
  `IEC212I 414-08`); no espera hasta un CANCEL ni pide `IOS003A`.  El
  volumen que escribia queda como cualquier escritura cortada (retenido).
- **Una STC muerta y una version nueva.**  Lo que ETAPE deja en el camino
  de la E/S cuando la STC muere (el punto anterior) solo lo reclama o lo
  quita una version compatible con la que murio.  Una version que cambia
  esa parte la rechaza: su ACTIVATE responde `ETAP297E OWNER RECLAIM
  RETAINED` y `ETAP082E`, o `ETAP713E ANOTHER STARTIO HOOK`, y su
  `F ETAPESRV,DEACTIVATE` sin ACTIVATE `ETAP084W NOT ACTIVE - IGNORED`.
  Por eso, al actualizar (INSTALL.md, seccion 7, "Guardar la biblioteca
  anterior") se guarda la biblioteca de carga anterior hasta que la nueva
  haya hecho un DEACTIVATE normal; y si la STC murio, primero un ciclo con
  la version que murio y las salidas como estan (`S`, `ACTIVATE`,
  `DEACTIVATE`, `P`; o, sin ACTIVATE ni unidades asignadas, su
  `F ETAPESRV,DEACTIVATE`, si responde `ETAP096I`; con `AUTOACT=YES` en el
  procedimiento, tras `S ETAPESRV,AUTOACT=NO`) y despues la nueva.
  Mientras tanto ningun trabajo espera: la E/S de una unidad de
  ETAPE asignada acaba con su error de E/S.  Sin la biblioteca anterior la
  unica salida seria un IPL.
- `ETAP550W UNIT dddd ONLINE BUT READY`: el VARY de ETAPE la dejo
  preparada y sus montajes fallarian; `V dddd,OFFLINE` y el siguiente
  ciclo la pone ONLINE no preparada.
- `ETAP511W UNIT dddd NOT ONLINE RC= RS=`: z/OS no puso esa unidad en linea
  (los codigos son los de su servicio IEEVARYD).  Las demas sirven.
  `F ETAPESRV,RECOVER,UNIT=dddd` lo intenta otra vez en cualquier momento
  (`ETAP752I`), y tambien el siguiente ACTIVATE.  Nunca un VARY ONLINE a
  mano (9.6).
- `ETAP602W UNIT dddd CLEARED, OFFLINE - F ETAPESRV,RECOVER,UNIT=dddd
  AGAIN`: el RECOVER quito el aislamiento de la unidad y z/OS no la puso en
  linea.  No hace falta un ACTIVATE.  Primero la causa, que sale justo
  antes o se ve en la unidad:
  - `ETAP511W UNIT dddd NOT ONLINE RC= RS=`: el VARY fallo con esos codigos
    (con `RC=0000000C`, lo normal es un `IEF238D` sin contestar: `D R,L`).
  - `ETAP517W UNIT dddd NOT CONNECTED TO A SUBCHANNEL`: la configuracion de
    E/S no le da subcanal; repetir no sirve hasta corregir la definicion
    (HCD).
  - Encajonada (`F-BOX` en `D U,,,dddd,1`): su `IOS102I` en el SYSLOG dice
    por que.

  Corregida, la misma orden otra vez: `ETAP752I UNIT dddd BACK ON LINE`.
  Tambien saca a la encajonada: hace el VARY ONLINE que z/OS pide para una
  unidad encajonada y fuera de linea.  Ningun VARY ONLINE a mano, tampoco con
  `UNCOND`: la deja preparada y sin cinta, sus montajes fallan y el RECOVER
  contesta `ETAP272E R=6`.  Si ya se hizo, `V dddd,OFFLINE` y la misma orden.
- `ETAP347W UNIT dddd NOT RETIRED AFTER ITS UNLOAD` (tras un `ETAP226E`):
  ETAPE lo vuelve a intentar solo cada pocos segundos.  Sin un `ETAP339I` de
  esa unidad en los dos minutos siguientes: esa unidad
  queda fuera de servicio y los trabajos que la reciben fallan (S413-08,
  `ETAP488I`); las demas siguen.  `V dddd,OFFLINE` ya.  Sin trabajos de
  cinta: `F ETAPESRV,DEACTIVATE` y `F ETAPESRV,ACTIVATE`, sin `P` ni `S`.
  Si el DEACTIVATE se rechaza una y otra vez, el ultimo punto de esta lista.
  `RECOVER,UNIT=` no sirve aqui (`ETAP272E R=6`).
- `ETAP488I UNIT dddd MOUNT NOT ADMITTED ...`: esa unidad no tomo un montaje
  y su trabajo falla (S413-08).  Si se repite en la misma unidad:
  `V dddd,OFFLINE`, para que no la reciba otro trabajo, y como `ETAP347W`.
- `ETAP538E MOUNT CONTEXT CHANGED - OWNER RETAINED`: una unidad no admite mas
  montajes.  Cancelar el trabajo que espera en ella, `V dddd,OFFLINE` y, sin
  trabajos de cinta, el ultimo punto de esta lista.
- `ETAP272E ... R=6` a un `RECOVER,UNIT=dddd`: la unidad no esta aislada ni
  fuera de linea y esta orden no tiene nada que recuperar en ella (o, tras un
  `ETAP511W`, z/OS sigue sin ponerla en linea).  Si la unidad sirve, no
  hacer nada.  Si no sirve: sin trabajos de cinta, `DEACTIVATE` y `ACTIVATE`
  en la misma STC; si el DEACTIVATE se rechaza una y otra vez, el ultimo
  punto de esta lista.
- `ETAP255W DEACTIVATE REJECTED - A UNIT STILL HAS WORK`: un montaje, una
  lectura, una escritura o una descarga de alguna unidad no ha acabado; ETAPE
  sigue activo y sus unidades vuelven a estar en linea.  Esperar un minuto y
  repetir el DEACTIVATE.  Si sale otra vez sin trabajos de cinta:
  `F ETAPESRV,FAIL,UNIT=ALL` y otra vez el DEACTIVATE.  Con el servidor
  parado, tambien lo retiene una lectura que ETAPE aun recupera: acaba al
  volver el servidor.
- `ETAP239W DEACTIVATE REJECTED - AUX OR LAYOUT NOT CLEAR`: una E/S de
  alguna unidad no ha acabado todavia; ETAPE sigue activo y sus unidades
  vuelven a estar en linea.  Esperar un momento y repetir el DEACTIVATE.
- `ETAP300W OCE PST RECEIPT ACTIVE` con `ETAP292W` (y `ETAP240W` a un `P`):
  queda pendiente el final de una E/S.  Repetir el DEACTIVATE.  Si sale
  tambien `ETAP299W`, antes `F ETAPESRV,RECOVER,READERS`; con `ETAP300W`
  solo, `RECOVER,READERS` no lo quita (contesta `ETAP731I`): si no se va
  sin trabajos de cinta en marcha, el ultimo punto de esta lista.
- `ETAP540W`, `ETAP248E`, `ETAP249E` o `ETAP423E`: el DEACTIVATE se paro a
  medias y sus unidades siguen fuera de linea.  Repetir
  `F ETAPESRV,DEACTIVATE` hasta `ETAP011I` (o `ETAP251I`); un ACTIVATE antes
  no se atiende.  Si no acaba en unos minutos, o con `ETAP298E`, el punto
  siguiente.
- Si el DEACTIVATE se rechaza una y otra vez (`ETAP239W`, `ETAP255W`,
  `ETAP300W`) **sin ningun trabajo de cinta en marcha**: `C ETAPESRV`,
  `S ETAPESRV` y `F ETAPESRV,ACTIVATE`.  Si el ACTIVATE dice `ETAP454W`,
  `F ETAPESRV,RECOVER,UNIT=dddd` de la unidad aislada.  No hace falta un
  IPL.

### 9.5 Un CANCEL dentro del OPEN, el CLOSE o el EOV (limitacion conocida)

Un trabajo cancelado mientras su OPEN, CLOSE o EOV espera una E/S que
ETAPE retiene (lo mas frecuente: un trabajo que espera su montaje) termina
con normalidad (S222) y la unidad queda libre y se reutiliza.  Pero la
peticion de esa E/S no se puede terminar sin riesgo: la recuperacion de
OPEN/CLOSE/EOV de z/OS ya la ha dado por acabada, y a veces ya ha liberado
su memoria, cuando ETAPE ve el fin de la tarea.  ETAPE no la toca y lo
dice: `ETAP628W U=dddd RETAINED I/O NOT PURGED R=1`.

Queda un resto pequeno en la memoria comun de z/OS por cada suceso: una
celda de 136 bytes en la SQA (por debajo de la linea de 16 MB) y cuatro de
256 bytes (1 KB en total) en la ESQA; si el OPEN era de ADRDSSU (DFSMSdss), tambien una pagina
fija del iniciador, una por pagina y no por suceso.  **No hace falta un
IPL:** el resto pertenece al address space del iniciador y z/OS lo libera
cuando ese address space termina (medido el 29-12-2026: las cinco celdas).
Si hay muchos `ETAP628W ... R=1` desde el ultimo IPL, se limpia parando y
arrancando el iniciador en un momento sin trabajos:

1. `$D I` y `D A,INIT`: el iniciador (JES2 dice su ASID en `$HASP892`).
2. `$P Inn`: acaba el trabajo en curso y despues el address space del
   iniciador (sale de `D A,INIT`).
3. `$S Inn`: lo vuelve a arrancar.

Un iniciador de WLM acaba solo cuando WLM lo retira; por la misma razon
deberia liberar su resto entonces (no medido).

### 9.6 Lo que no hay que hacer

FORCE de ETAPESRV, VARY ONLINE a mano de sus unidades con la STC activa,
o un IPL "para limpiar": no hacen falta y algunos dejan las unidades peor.
La unica excepcion es una unidad asignada y encajonada (`A-BOX` en
`D U,,,dddd,1`): la recupera el operador con `V dddd,ONLINE,UNCOND`, como a
cualquier unidad de cinta; ETAPESRV no lo hace.  Una encajonada y libre
(`F-BOX`) la saca `F ETAPESRV,RECOVER,UNIT=dddd` (9.4).

### 9.7 Un DEACTIVATE o un ACTIVATE rechazados por lectores que no salen

Cada E/S y cada OPEN, CLOSE o EOV de cinta se cuenta en las tablas de
ETAPE mientras pasa por el (un "lector").  Si una de esas operaciones
acaba con un error del sistema en mal sitio, su cuenta se queda puesta
sin dueno.  ETAPE sigue sirviendo, pero:

- `F ETAPESRV,DEACTIVATE` responde `ETAP299W OCE GATE READERS ACTIVE` y
  `ETAP292W` una y otra vez, **sin ningun trabajo de cinta en marcha**;
- tras una STC muerta, el ACTIVATE de la nueva responde `ETAP297E OWNER
  RECLAIM RETAINED`, o `ETAP104E` y `ETAP105I` con `S=10` si las salidas
  OCE se recargaron antes, y sigue igual al repetirlo (`INSTALL.md`, 7,
  "Guardar la biblioteca anterior", ultimos puntos); o un ACTIVATE responde
  `ETAP582E`, siempre, solo o con `ETAP250E ACTIVATE ROLLBACK RETAINED`;
- `RECOVER,UNIT=dddd` de una unidad aislada responde `ETAP448E` sin que
  nadie la use.  (Si `RECOVER,READERS` contesta entonces `ETAP731I NO
  STRANDED READER`, algo de esa unidad no ha acabado: esperar un minuto y
  repetir `RECOVER,UNIT=dddd`; si `ETAP448E` vuelve, sin trabajos de cinta,
  `DEACTIVATE`, `ACTIVATE` y `RECOVER,UNIT=dddd`.)

No hace falta un IPL:

1. Esperar a que ningun trabajo tenga una unidad de ETAPE (`D U,,ALLOC`);
   si hay E/S retenidas, `FAIL,UNIT=ALL`.
2. `F ETAPESRV,RECOVER,READERS`.  ETAPE comprueba por si mismo que nadie
   usa sus unidades, cierra su entrada, mira cuatro segundos que nada se
   mueve y entonces quita las cuentas sin dueno: `ETAP732W UNIT dddd
   STRANDED LEASE RELEASED` por unidad y `ETAP733W STRANDED READERS
   RELEASED: UNITS nnn GATE nnn, GATE READERS LEFT nnn`.  Con ETAPE
   activo sus unidades salen de linea y vuelven (`ETAP512I`, `ETAP510I`);
   vuelven todas, tambien una que ya estaba fuera de linea antes de la
   orden.  Mientras tanto (cinco segundos o mas), la E/S que z/OS mande a
   una unidad de ETAPE libre (un `DS P`, un VARY) va a la rutina de IBM,
   como durante un DEACTIVATE.
3. Si quedan (`LEFT` distinto de 000) con `ETAP735W TAPE UNIT dddd
   ALLOCATED`: lo que queda podria ser de un trabajo que usa otra unidad
   de cinta del sistema; repetir la orden cuando ninguna
   unidad de cinta este asignada.  Con `ETAP736W`: el trabajo de esa
   unidad fue cancelado en su CLOSE y ETAPE soltara lo suyo cuando su
   iniciador acabe (9.5: `$P Inn` y `$S Inn`).
4. Repetir lo que se rechazaba: el DEACTIVATE, el RECOVER,UNIT= o el
   ACTIVATE (tras `ETAP297E` o `ETAP104E`, otra vez `F ETAPESRV,ACTIVATE`
   en la STC nueva: ahora reclama la anterior; tras `ETAP104E`, no probado
   en z/OS).  Tras un ACTIVATE que dijo `ETAP250E`, antes
   `F ETAPESRV,DEACTIVATE`, que acaba de deshacerlo (`ETAP251I RETAINED
   ACTIVATE ROLLBACK RELEASED`), y despues el ACTIVATE (abajo).  Si con
   `ETAP251I` sale `ETAP622W` con R=1, queda puesto el gancho de la STC que
   murio antes: ese ACTIVATE lo sustituye (2.2).
   Si `ETAP297E` se repite, esa STC no acaba con `P ETAPESRV` (`ETAP252E`
   con R=4 y `ETAP240W`): `C ETAPESRV` la acaba sin cambiar nada de la
   anterior, y un START nuevo y su ACTIVATE lo intentan otra vez.
   Si el DEACTIVATE dice `ETAP300W`, ahora o sin nada de esto, queda
   pendiente el final de una E/S: si sigue asi sin ningun trabajo de cinta
   en marcha, `C ETAPESRV`, `S ETAPESRV` y `ACTIVATE` (9.4).

**Tras `ETAP250E ACTIVATE ROLLBACK RETAINED`** (un ACTIVATE que fallo, por
ejemplo con `ETAP582E`, y no se pudo deshacer entero porque un lector
seguia dentro), todo ACTIVATE responde `ETAP428E ECT ALREADY OWNED` hasta
que se deshace.  Cuando el lector se ha ido, solo o con
`RECOVER,READERS`: `F ETAPESRV,DEACTIVATE` (`ETAP251I`) y despues
`F ETAPESRV,ACTIVATE`.  Si ese DEACTIVATE responde `ETAP252E` con R=4 y
`ETAP299W`, el lector sigue ahi: punto 2.  Un `ETAP582E` sin `ETAP250E` se
deshizo entero: basta repetir el ACTIVATE.

Hasta la 0.1.2, ese DEACTIVATE responde `ETAP084W` y no deshace nada: con
esas versiones, `C ETAPESRV`, `S ETAPESRV` y `ACTIVATE`.  Lo mismo se
prueba primero cuando una de ellas dejo un sistema que responde `ETAP428E`
a todo ACTIVATE; solo si la STC nueva sigue respondiendo `ETAP428E`
necesita ese sistema un IPL.

`ETAP731I NO STRANDED READER`: no habia ninguna cuenta puesta y la orden
no hizo nada (ni cerro la entrada ni saco unidades de linea).  Un
trabajo que tiene una unidad de ETAPE no es esto: la orden responde
`ETAP515W` y `ETAP734E R=2`.  `ETAP734E ... R=n`: la orden no se hizo y
nada cambio (seccion 5).  La orden no toca ningun
trabajo ni ningun volumen.  Avisar a soporte con el log: una cuenta sin
dueno es siempre el rastro de un error anterior.

### 9.8 Una salida OCE falta, esta inactiva o ha fallado

El modulo `IFG019VM` de ETAPE esta en tres salidas de z/OS:
`OCE_VOLUMEMOUNT`, `OCE_FILESTART` y `OCE_FILEEND`.  La ultima es la que hace
que un CLOSE de salida no acabe hasta que el servidor tiene todos los datos.
Sin ella, un trabajo puede acabar RC 0 con su fichero incompleto.  Con ETAPE
activo, ETAPESRV mira las tres cada 10 segundos:

- `ETAP755E` nombra la salida y dice que le pasa; se repite cada minuto
  mientras dura, y `F ETAPESRV,STATUS` tambien lo dice.
- `ETAP756I` cuando vuelve a su sitio.
- `ETAP757E` dice lo mismo con ETAPE inactivo (un ACTIVATE rechazado, o
  STATUS): que hacer, en `INSTALL.md`, 6.1, `ETAP104E`, y despues el ACTIVATE
  otra vez; ahi no sale `ETAP756I`.

Que hacer con `ETAP755E`, sin IPL y casi siempre sin parar ETAPE:

1. No lanzar trabajos de cinta hasta el `ETAP756I`.
2. `D PROG,EXIT,EXITNAME=` la salida que nombra el mensaje.
3. Si `IFG019VM` esta, pero inactiva:
   `SETPROG EXIT,MODIFY,EXITNAME=` la salida
   `,MODNAME=IFG019VM,STATE=ACTIVE`.
4. Si no esta (o la orden anterior dice `CSV421I`):
   `SETPROG EXIT,ADD,EXITNAME=` la salida
   `,MODNAME=IFG019VM,DSNAME=hlq.ETAPE.LOADLIB`, con la biblioteca de la
   version en servicio.
   Si el mensaje dice otra cosa, la tabla de abajo.
5. Esperar `ETAP756I` (unos 10 segundos).
6. **Repetir los trabajos que cerraron una cinta de salida entre el fallo**
   (el `CSV430I` o el `SETPROG` que la quito) **y `ETAP756I`**, aunque
   acabaran RC 0.

| `ETAP755E` dice | Que hacer |
|---|---|
| `MORE THAN ONE MODULE` | `SETPROG EXIT,DELETE,EXITNAME=` la salida `,MODNAME=` el otro modulo; nunca `IFG019VM`.  Si despues sale `ETAP756I` y esa salida no tuvo antes otro `ETAP755E`, ETAPE no falto en ningun momento y no hay que repetir trabajos.  Si sale otro `ETAP755E`, seguir ese. |
| `IFG019VM LIMITED TO A JOB` | `SETPROG EXIT,MODIFY,EXITNAME=` la salida `,MODNAME=IFG019VM,JOBNAME=*`. |
| `IFG019VM IS ANOTHER MODULE` | Vino de otra biblioteca.  Es el unico caso que necesita parar ETAPE: sin trabajos de cinta, `F ETAPESRV,DEACTIVATE` (`ETAP011I`), `P ETAPESRV`, los tres `SETPROG EXIT,DELETE` y los tres `ADD` con la biblioteca de la version en servicio (`INSTALL.md`, 7.2), `S ETAPESRV` y `F ETAPESRV,ACTIVATE`.  Despues, el paso 6. |
| `NOT CHECKED - LIST RC=... RSN=...` | z/OS no contesto a la consulta; se dice una vez y no significa que la salida este mal.  Mirarla con `D PROG,EXIT,EXITNAME=`: con un solo `IFG019VM` activo no se ha perdido nada.  Guardar los dos codigos para el incidente. |

`ETAP753E` dice que la salida ha fallado en un trabajo (`CODE=`, el codigo
del abend; `AT=`, donde): la salida sigue en su sitio, el trabajo que podia
perder datos acaba con U0326 y se repite, y los demas no lo notan.
`ETAP754E` es lo mismo por falta de memoria en el espacio del trabajo.
Guardar el SYSLOG y abrir un incidente si `ETAP753E` se repite.

## 10. Mensajes

`ETAPE_MESSAGES.md` es el catalogo completo (se genera de los fuentes).  El sufijo: `ETAPnnnI` informacion, `W` aviso, `E` error.

Casi todos los mensajes llevan solo la ruta 11 (tambien `ETAP010I` y
`ETAP082E`): la consola que deba verlos necesita la ruta 11.  Algunos
de los que piden algo al operador sobre una unidad (por ejemplo `ETAP307W`,
`ETAP553E`, `ETAP578E`, `ETAP760W`) llevan ademas la 2; otros, como
`ETAP550W` y `ETAP746W`, solo la 11.  `ETAP441I` sale en cada
montaje; `ETAP071I`, `ETAP094I`, `ETAP097I`, `ETAP144I` y `ETAP158I`, solo
con `DEBUG=YES` (seccion 2).

**La unidad y el trabajo.**  Casi todos los mensajes sobre una unidad la
dicen en su texto o al final, `UNIT=dddd`; `----` si no se sabe.  No la dicen
varias respuestas a `FAIL,UNIT=` y `RECOVER,UNIT=` (son de la unidad de la
orden), algunos avisos de un montaje que no piden nada (`ETAP212I`,
`ETAP441I`, `ETAP442I`, `ETAP518I`) y varios de los que las salidas OCE
escriben en el log del trabajo (por ejemplo `ETAP095E` y `ETAP098E`).
Los que piden hacer algo con un trabajo lo dicen detras, `JOB=jjjjjjjj` (un
trabajo, una STC o un usuario de TSO): `ETAP514W`, `ETAP515W`, `ETAP451E`, `ETAP633I`,
`ETAP634I` y `ETAP760W`, el que tiene la unidad; `ETAP325W`, `ETAP746W` y
`ETAP750W`, el que pidio la E/S.  Es el de ese instante, y con la menor duda
sale `JOB=--------`: el trabajo acaba de irse, su espacio de direcciones
esta terminando o, en una unidad que comparten varios sistemas, la tiene
otro.  Entonces, `D U,,ALLOC,dddd,1`.  En `ETAP451E` puede ser tambien que
nadie tenga la unidad y z/OS aun no haya acabado una E/S en ella: esperar un
momento y repetir el RECOVER.  Antes de un `C`, comprobar con `D U` que el
trabajo sigue teniendo la unidad.

### 10.1 Los mensajes de desmontaje que se acumulan (AMRF)

Con unidades stand-alone o de una MTL, los mensajes de desmontaje de z/OS
(`IEF234E` de la asignacion, `IEC502E` de OPEN/EOV) se quedan retenidos en
la AMRF: en SDSF SR suben los EM (en una prueba, 5.957).  Causa: nada de
z/OS los borra con ningun suceso de la unidad, tampoco con unidades reales
(OPEN/EOV borra solo los de montaje, `IEF233A` e `IEC501A`; IOS, lo que
registra en UCBWTOID); en una libreria automatica o virtual solo van al
log.  ETAPE se comporta
como el hardware que declara; quien los "contesta" en una sala real es el
operador, y en ETAPE el operador es ETAPE, que no los reconoce.

- **Borrarlos** (desde una consola que los reciba): `D R,E` para ver los
  identificadores y `K C,E,id-id` en rangos de 1000 como mucho.  `K C,E`
  borra solo los de accion eventual (descriptor 3): ni las WTOR (RM) ni los
  inmediatos (IM).  Siguen en el SYSLOG.  No usar `K C,A`.  El manual de IBM
  da a `IEC502E` el descriptor 2 (accion inmediata), aunque z/OS lo escribe
  sin la marca `*` de esos mensajes: si queda alguno, esta en `D R,I` y se
  borra con `K C,I,id`, por su identificador y nunca por rangos (ahi estan
  tambien los montajes pendientes).
- **Que no vuelvan** (la PARMLIB es de la instalacion): en MPFLSTxx
  `IEF234E,RETAIN(NO)` e `IEC502E,RETAIN(NO)` y `SET MPF=xx`.  Vale para
  todas las cintas del sistema.
- **El arreglo exacto** (pendiente):
  una salida de WTO de ETAPE que marque `CTXTRNRT` solo para las unidades de
  ETAPE, o que pase el identificador del DOM a la STC para borrar el
  mensaje cuando la descarga se ha hecho de verdad.  Pide un diseno propio.
- Si la AMRF se llena: `IEA359E` (80 %), `IEA360A` (100 %: los eventuales
  ya no se retienen) e `IEA362E`; las WTOR verdaderas se pierden entre
  miles de lineas del panel SR.

Para automatizar la consola, los que piden atencion del operador (las dos
reglas que activan ETAPE, y cuando quitarlas, en 2.1):

- ACTIVATE rechazado: `ETAP082E`/`ETAP083E`, `ETAP333E` (falta ECSA fija para
  el nucleo de canal, unos 3,1 MB), `ETAP565E` (version de z/OS
  no admitida), `ETAP716E` (tipo de maquina distinto de 1090 con
  `EMULATOR=YES`, 2.1), `ETAP529E`/`ETAP530E`/`ETAP751E` (ETAPECFG), `ETAP104E` (con
  `ETAP757E`, la salida y que le pasa), `ETAP504E`,
  `ETAP507E` y `ETAP571E` (recargar las salidas OCE: INSTALL.md, 7; si la
  STC anterior acabo mal o `ETAP105I` dice `S=10`, antes leer alli "Guardar
  la biblioteca anterior"),
  `ETAP713E` (otro producto cambio el vector de STARTIO),
  `ETAP444E` (lo
  cambio mientras ETAPE se instalaba; ETAPE no lo toca: repetir el
  ACTIVATE cuando ese producto se haya ido), `ETAP582E` (los
  lectores de STARTIO no salieron: repetir el ACTIVATE; si se repite,
  `F ETAPESRV,RECOVER,READERS`, 9.7, y avisar a soporte), `ETAP250E` (el
  ACTIVATE rechazado no se pudo deshacer entero: `DEACTIVATE` y despues
  `ACTIVATE`, 9.7).
- Servidor: `ETAP013E` (sin conexion: otro ACTIVATE), `ETAP765W` (lo mismo
  con `AUTOACT=YES`: mirar el servidor y la red; ETAPE conecta solo cuando
  vuelve, 2.1), `ETAP576E` (P y S),
  `ETAP577W` (el cierre de la conexion no acabo), `ETAP310W`/`ETAP312E`
  (lectura esperando o sin recuperar), `ETAP226E` (fallo de la
  conexion en una escritura o en un posicionamiento: cada E/S siguiente
  del volumen acaba con error y la unidad se retira al descargar).
- Unidades: `ETAP515W`/`ETAP516W` (DEACTIVATE con unidades asignadas),
  `ETAP513W`/`ETAP749W` (DEACTIVATE con una unidad que z/OS no deja fuera de
  linea: contestar el `IEF238D` y repetir, 2.2), `ETAP750W` (una E/S sin
  dueno que ETAPE aun no ha podido terminar, 9.1),
  `ETAP307W`/`ETAP454W` (unidades aisladas), `ETAP760W` (aislada y aun
  asignada: cancelar su trabajo si no avanza, 9.4), `ETAP602W` (no volvio a
  estar en linea, 9.4), `ETAP347W`/`ETAP488I`/`ETAP538E`
  (una unidad fuera de servicio, 9.4), `ETAP355E` (lectura cercada:
  `FAIL,UNIT=`; con `ETAP226E` no hace falta, la E/S siguiente acaba
  sola con error), `ETAP550W` (unidad que sigue preparada), `ETAP746W`
  (ETAPE acabo una E/S y el final no llega a su trabajo: cancelarlo si no
  avanza).
- `ETAP728E UNIT dddd CLOSE BSF NOT CONFIRMED - FILEEND FAILED`: el BSF
  con que el CLOSE de un fichero de salida coloca la cinta acabo con
  error; el CLOSE acaba con error (`ETAP073E` y el ABEND U0326 del
  trabajo) en vez de esperar.  Si antes salio `ETAP355E` para esa unidad
  (lectura cercada), el CLOSE acaba cuando la valla se va: tras el
  `F ETAPESRV,FAIL,UNIT=dddd` que `ETAP355E` pide (si la valla aun tenia
  una peticion, hacen falta dos) o el CANCEL del trabajo.  Tambien sale,
  sin BSF, si la unidad ya no tiene cartucho: no hay nada que descargar.
  La unidad sirve al trabajo siguiente; repetir el trabajo.
- `ETAP729W UNIT dddd CLOSE BSF NOT CONFIRMED - UNLOAD GOES ON`: la
  descarga de una unidad cuyo CLOSE no confirmo su BSF (un trabajo
  cancelado en su CLOSE) sigue sin esa prueba, como en una unidad real:
  la unidad queda libre sin ciclo.  Sin accion.
- `ETAP622W ETAPE INACTIVE, ITS STARTIO HOOK STAYS R=n` (2.2): el
  gancho de ETAPE sigue en el camino de la E/S sin ninguna instancia
  activa; R=1 (tambien tras un ACTIVATE que fallo y se deshizo) el
  siguiente ACTIVATE lo sustituye, o `F ETAPESRV,DEACTIVATE` lo quita (sin
  unidades asignadas),
  R=2 el siguiente ACTIVATE reclama la instancia muerta (tras un ACTIVATE
  rechazado, corregir antes la causa: 9.4), R=3 no se pudo
  probar el vector de IBM o una unidad: un ACTIVATE lo sustituye.
- `ETAP578E`: una peticion acabo con equipment check porque la tabla de
  STARTIO de ETAPE no sirve (una vez por unidad mientras sea la misma
  tabla, y otra si vuelve a pasar despues de un `RECOVER` de esa unidad); la
  unidad queda aislada (PH02).  `ETAP579E STARTIO TABLE INVALID
  - RESTART ETAPESRV`: esa tabla no es valida: `C ETAPESRV`,
  `S ETAPESRV` y `F ETAPESRV,ACTIVATE`; la sucesora la sustituye por una
  nueva (`ETAP595W`), sin IPL, y las unidades quedan en PH02:
  `RECOVER,UNIT=ALL`.
- `ETAP599W nnn UNITS IN PH02 - F ETAPESRV,RECOVER,UNIT=ALL` (o, con ETAPE
  inactivo, `RECOVER,UNIT=ALL, ACTIVATE`): con mas de 8 unidades en PH02,
  un resumen en lugar de las tres lineas por unidad (`ETAP307W` y
  `ETAP308I`).  Con ETAPE activo, `STATUS` nombra las 32 primeras unidades
  con un problema (`ETAP559I`, `P` de PH02) y `STATUS,UNIT=dddd` responde
  por una cualquiera (`ETAP307W`); con ETAPE inactivo, `ETAP761I` detras
  las dice todas.  Para recuperarlas no hace falta la lista: la orden las
  hace todas.
- `ETAP761I PH02 UNITS llll-hhhh ...`: con ETAPE inactivo y mas de 8
  unidades en PH02, cuales son, por rangos (`0D00-0D1F`) o de una en una,
  ocho por linea.  Sin accion propia: la de `ETAP599W`.
- `ETAP760W UNIT dddd PH02 ALLOCATED - CANCEL THE JOB IF IT WAITS, THEN
  RECOVER,UNIT=dddd JOB=jjjjjjjj`: con ETAPE activo, una unidad aislada que
  un trabajo aun tiene (9.4).  Sale en el ACTIVATE y en cada `STATUS`
  mientras dure, de las 32 primeras; con mas, las demas salen cuando estas
  se recuperan, y `STATUS,UNIT=dddd` contesta de cualquiera.
- `ETAP762I UNIT dddd NOT ISOLATED (PH02) - RANGES OF THE LAST ACTIVATE`:
  la respuesta de `STATUS,UNIT=dddd` con ETAPE inactivo a una unidad que no
  esta aislada.  Se compara con los rangos del ultimo ACTIVATE: si `UNITS=`
  ha cambiado desde entonces, el siguiente puede no usarla.  Sin ningun ACTIVATE desde el IPL (o con el de otra version) no
  hay con que comparar y solo sale `ETAP020I`.
- `ETAP594W STARTIO SIOT COPY DIFFERS - ECT COPY USED` (DEACTIVATE o
  STOP): la copia del vector de STARTIO de IBM que guarda la tabla de
  ETAPE no coincide con la del ECT (algo escribio en la memoria comun de
  ETAPE).  ETAPE puso la del ECT, la buena, y el sistema sigue sin IPL;
  avisar a soporte con el log.
- Trabajos cancelados en CLOSE: `ETAP583W` (cancelado o terminado con
  error mientras esperaba el vaciado de su cinta) y `ETAP584W` (su espacio
  de direcciones termino, un FORCE): ETAPE ya solto lo que el trabajo
  tenia; nada que hacer.  `ETAP585W`: esa espera no se pudo proteger; si
  el trabajo se cancelara justo entonces, avisar a soporte.
- `ETAP764I AUTOACT=YES - ACTIVATING`: ETAPESRV da su propio ACTIVATE (2.1).
  Nada que hacer: el resultado lo dicen los mensajes de siempre.
- `ETAP007W START PARM IGNORED: NOT DEBUG=YES|NO,AUTOACT=YES|NO`: una opcion
  del `S` o del procedimiento esta mal escrita y no vale ninguna (2.2).
  ETAPESRV arranca inactivo: dar `F ETAPESRV,ACTIVATE` y corregirla para el
  arranque siguiente.
- `ETAP592E UNIT dddd HELO REFUSED ST=n texto`: el servidor rechazo la
  sesion de esa unidad (el texto es el suyo); en un ACTIVATE, antes de un
  `ETAP013E` o de un `ETAP765W`; despues, en las reconexiones, como mucho
  uno por minuto (un `DEVICE IN USE`, estado 1, no se dice: se arregla solo).
  Con `SYSTEM IDENTITY REQUIRED`, `INVALID SYSTEM IDENTITY` o `UNKNOWN SYSTEM
  nombre`, el servidor nombra sistemas y no acepta este: corregir
  `SYSTEM=` (o la configuracion del servidor) y otro ACTIVATE.  Con
  `CAPABILITY WORD REQUIRED`, la STC es de un nivel anterior al del
  servidor: poner los dos al mismo nivel (`INSTALL.md`, 7).
- Segunda direccion (3.2): `ETAP610I` la nombra al
  conectar; `ETAP611W SERVER a.b.c.d:p UNREACHABLE - USING e.f.g.h:q`:
  las conexiones nuevas van por la segunda linea (una vez; vuelven en el
  siguiente ACTIVATE o con `SERVER,PRIMARY`): revisar la red de la
  primera.  `ETAP612E SERVER a.b.c.d:p HAS ANOTHER STORE - REFUSED`: esa
  direccion lleva a otro almacen (configuracion equivocada): corregir
  `SERVERIP2` o el servidor; ninguna sesion se abre alli.  `ETAP613E
  ... GIVES NO STORE ID - REFUSED`: con `SERVERIP2`, un servidor sin
  identidad de almacen (actualizarlo).  `ETAP618E`: falta la otra clave
  (ACTIVATE rechazado).  `ETAP614I`, `ETAP615W`, `ETAP616I`, `ETAP617I` y
  `ETAP619W`: la orden `SERVER` (seccion 5).
- `ETAP593W UNIT dddd MOUNT vvvvvv REFUSED ST=n motivo`: el servidor
  rechazo ese montaje; un volumen pedido por su nombre acaba S413 (IEC145I
  413-08) y un candidato scratch se cambia por otro.  El motivo es el del
  servidor: `VOLUME OF ANOTHER SYSTEM` (el volumen es de otro sistema),
  `IN USE BY SYSTEM nombre UNIT dddd` (una libreria
  compartida: lo tiene otro sistema; lanzar el trabajo otra vez cuando lo
  descargue), `INELIGIBLE DEVICE OR VOLUME` (no es de las librerias de esa
  unidad), `LIBRARY nombre IS MISSING: motivo` (una cinta scratch de una
  libreria sin servicio: 4.3.2), `REMOUNT LOOP: n REJECTIONS (NL LABEL?)`
  (z/OS rechazo ese cartucho n veces seguidas y lo pedia otra vez: lo normal es un trabajo
  con `LABEL=(,NL)`, que ETAPE no admite; corregir el JCL.  El servidor
  rechaza a ese trabajo ese volumen en esa unidad durante `cooldown_s`, 30
  segundos por omision; otro trabajo se sirve.  Si el trabajo no pedia NL,
  los limites de la guarda en 6.1; `remount_loop` en 4.2), `REMOUNT LOOP:
  n REJECTIONS BY Z/OS` (lo mismo con un volumen pedido con etiqueta SL:
  z/OS lo leyo n veces seguidas sin aceptarlo; mirar los mensajes de z/OS
  y de DFSMSrmm de antes del rechazo) y los demas.
- `ETAP590W`: el final de una E/S de esa unidad (Post Status) no encontro
  su recibo; ETAPE solto lo que tenia (la cesion de la unidad y el lector)
  y la E/S acabo como siempre: nada que hacer, avisar a soporte.  Con
  `TESTULDW=11` (solo laboratorio) sale una vez por ACTIVATE a proposito.
- `ETAP742W MACHINE TYPE tttt - EMULATOR=NO: NOT SUPPORTED IN THE BETA,
  AT YOUR OWN RISK`: ETAPE se activo en una maquina que no es de tipo
  1090 porque ETAPECFG dice `EMULATOR=NO` (2.1 y 3.2).  Sale en cada
  ACTIVATE, y en `STATUS` y `STATUS,DETAIL` (no en `STATUS,UNIT=`)
  mientras ETAPE este activo.  Sin soporte en la beta: si no es
  deliberado, quitar la linea con la STC parada (el ACTIVATE siguiente
  vuelve a negarse con `ETAP716E`).
- `ETAP731I`-`ETAP737E` y `ETAP741W`: la orden `RECOVER,READERS`
  (seccion 5 y 9.7).
  `ETAP732W` y `ETAP733W` dicen lo que quito; guardarlos para soporte.
- Scratch: `ETAP553E` (RMM sin scratch para la libreria o, tras `ETAP467I`,
  solo las que el servidor rechazo hace menos de 10 minutos), `ETAP554E`
  (candidato rechazado por RMM), `ETAP522E` (sin scratch stand-alone),
  `ETAP564E` (la busqueda en RMM no acabo: el RC y la razon de EDGXCI,
  tablas de IBM), `ETAP465W` (avisos de scratch sin enviar), `ETAP758W`
  (avisos de scratch sin contestar: repetir el trabajo).
- `ETAP759W`: sin ECSA para el anillo de la auditoria (1 MB).  ETAPE sirve
  las cintas, pero sus OPEN y CLOSE no se anotan hasta que la haya; lo
  intenta cada segundo, y `ETAP482I` dice que ya la hay.
- Las salidas OCE: `ETAP755E` (una falta o esta inactiva: **los datos de
  cinta no estan protegidos**; 9.8), `ETAP756I` (otra vez en su sitio),
  `ETAP753E` y `ETAP754E` (la salida fallo y el trabajo acaba con U0326;
  9.8).
- CSA: `ETAP573W` (mas de 1 MB de bloques de paso: planificar un
  IPL; INSTALL.md, 2.1).

## 11. Version del producto

ETAPE se numera 0.MENOR.PARCHE (hoy **0.1.10**, arreglos y mejoras
pequenas de la beta publica).  Un cambio del producto es una version nueva:
el MENOR sube cuando cambia el comportamiento, y el PARCHE con arreglos o
mejoras pequenas que no cambian la configuracion, las cintas ni el
protocolo; 1.0.0 llegara cuando el producto cumpla sus
criterios de estabilidad.  Una sola
fuente, el fichero `VERSION`: la STC la dice al
arrancar (`ETAP001I ETAPE 0.1.10 STARTED`), en el ACTIVATE y el DEACTIVATE
(`ETAP010I`, `ETAP011I`) y al acabar (`ETAP099I`); el servidor al arrancar
(`"product"` en su linea de escucha) y la API en `GET /api/v1/status`
(`product`), que la web muestra en el Resumen.  No es la version del
protocolo ETP2 (`protocol`, 2), que es la del contrato entre z/OS y el
servidor.
