# Emuframe Tape Server (ETAPE): guia de administracion

Para quien instala, configura y opera ETAPE en z/OS.  La instalacion (requisitos de z/OS y del servidor)
esta en `INSTALL.md`; los mensajes uno a uno, en `ETAPE_MESSAGES.md`.  Esta guia es la de
ETAPE 0.1.6.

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
   cuando su salida dice `"listening"`.
2. **OAM y DFSMSrmm** activos (si hay librerias).
3. Ninguna unidad de ETAPE asignada a un trabajo.
4. `S ETAPESRV` y `F ETAPESRV,ACTIVATE` (otra vez solo tras `ETAP013E` o
   tras un DEACTIVATE; si no, `ETAP081W`).

Mensajes esperados del ACTIVATE: un `ETAP505I` por rango de libreria (o
`ETAP525I` si es stand-alone; con `DEVICES=`, `ETAP490I` con los pools),
`ETAP510I nnn UNIT(S) VARIED ONLINE BY ETAPE`, `ETAP440I` (la direccion del
servidor, en cada intento), `ETAP014I TCP CONNECTED OK` y, el ultimo,
`ETAP010I ETAPE 0.1.6 ACTIVATED` (con la version del producto): solo sale
cuando ETAPE sirve sus unidades (nucleo, unidades y servidor).  Tras un IPL,
el primer ACTIVATE dice ademas una vez `ETAP567I` y `ETAP574I` (los pares
name/token) y, con un bloque de paso nuevo, `ETAP569I`.  En un sistema que
arranco con un build anterior a los pares `ZETECT`, `ZETCHN` y `ZETLDGR1` y
se actualizo sin IPL, el primer ACTIVATE dice `ETAP567I` y `ETAP743I` (toma
la ECT y el registro de areas con los nombres nuevos; los anteriores quedan
hasta el IPL) y crea un nucleo de canal nuevo, unos 3,1 MB de ECSA fija, una
vez.  `ETAP744W` (el registro de areas con dos nombres: una vuelta a un
build anterior despues de un IPL con este; ETAPE usa el del nombre anterior,
el mismo que ese build) y `ETAP745W` (la consulta del nombre fallo dos
veces: ese arranque usa un registro solo suyo y no libera nada de una
instancia anterior) no piden ninguna accion, salvo que a `ETAP745W` le sigan
`ETAP297E` y `ETAP082E`: ese ACTIVATE se rechazo antes de cambiar nada;
repetir `F ETAPESRV,ACTIVATE` y, si se rechaza otra vez, `C ETAPESRV`,
`S ETAPESRV` y `F ETAPESRV,ACTIVATE` (9.7, punto 4).  Si `ETAP745W` sale en
cada arranque, guardar el SYSLOG y abrir un incidente.  Sin conexion con el
servidor sale `ETAP013E SERVER NOT CONNECTED - ACTIVATE TO RETRY` y ningun
`ETAP010I`: ETAPE queda activo sin servidor (sus unidades ONLINE, los
montajes esperando) y, con el servidor otra vez arriba, otro
`F ETAPESRV,ACTIVATE` conecta (`ETAP575I`, `ETAP014I`, `ETAP010I`) y sirve
lo que espera, tambien con trabajos en las unidades.  Solo si un cierre de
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

### 2.2 Parada

1. `F ETAPESRV,DEACTIVATE`: espera `ETAP011I`.  Pone OFFLINE sus unidades
   libres (`ETAP512I`).
2. `P ETAPESRV`: `ETAP099I ETAPE 0.1.6 ENDED`.

Al arrancar la STC dice el nombre del producto y su version:
`ETAP000I EMUFRAME TAPE SERVER` y `ETAP001I ETAPE 0.1.6 STARTED` (seccion
11), y `ETAP005I READY FOR COMMANDS` cuando ya acepta ordenes: desde ahi,
`F ETAPESRV,ACTIVATE`.  Sus ordenes VARY las da con IEEVARYD, sin consola
propia.

`S ETAPESRV,DEBUG=YES` arranca igual pero con los mensajes de detalle
(`ETAP009I DEBUG=YES: DETAIL MESSAGES ON`): los pasos internos del
arranque y del ACTIVATE (ETAP003I, 004I, 006I, 245I, 330I, 348I, 352I,
422I, 437I, 438I, 527I y el CORE,DISPLAY del final) y, en los trabajos,
ETAP071I, 094I, 097I, 144I y 158I.  Sin ella, START y ACTIVATE dicen la
configuracion de cada rango, las unidades por tipo, la compresion y el
resultado, y un trabajo solo ve los avisos y errores de ETAPE.  Vale para
esa ejecucion de la STC (el siguiente ACTIVATE sin ella la apaga); otro
PARM da ETAP007W y se ignora.

Un `P ETAPESRV` con ETAPE activo hace antes el DEACTIVATE (`ETAP008I`).

**DEACTIVATE se rechaza si una unidad esta asignada a un trabajo**
(`ETAP515W UNIT dddd ALLOCATED - DEACTIVATE REJECTED` por unidad y
`ETAP516W`; con `P`, ademas `ETAP240W`); no cambia nada.  Esperar a que acaben los trabajos o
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
  `ACTIVATE` (sin DEACTIVATE) conecta y sirve los montajes que esperan; `P` y `S` solo con `ETAP576E` (un cierre de la conexion
  quedo dudoso).  Mientras tanto un trabajo que espera su montaje se puede
  cancelar (acaba en el acto y su unidad queda libre, sin IEF696I) o
  terminar con `FAIL,UNIT=` (error de E/S en el acto); el montaje de un
  trabajo que se fue no se hace al volver el servidor.
- Tras aplicar mantenimiento de z/OS (PTF de IOS, del nucleo o de
  DFSMSdfp) o subir de nivel: ETAPE entra en la E/S por una rutina de IOS
  que no es interfaz de programacion y recibe PTF.  En cada nivel de z/OS
  que ETAPE admite, el proyecto ha comprobado los campos de IBM que usa y
  ha pasado su regresion; lo que el mantenimiento de la instalacion cambia
  dentro de un nivel, no lo ha visto.  Antes de volver a trabajos de
  verdad: un ACTIVATE sin `ETAP565E`, `ETAP713E`, `ETAP714E` ni `ETAP444E`;
  el trabajo de prueba `ETAPTEST.jcl` (`INSTALL.md`, 6), RC 0; y CANCEL,
  `FAIL,UNIT=` y DEACTIVATE con un trabajo normal
  (`ETAPE_ZOS_INTERFACES.md`, 3.8, dice como).
- Reinicio planificado del servidor de cintas: sin trabajos de cinta,
  `DEACTIVATE`, reiniciar el servidor y `ACTIVATE` en la misma STC (sin `P` ni `S`).
  Si cambian las unidades o las librerias, ademas `P`, ETAPECFG y `S`
  (4.2.1, al final).  La web lo explica en "Como aplicar", con la orden de
  reinicio de esta instalacion (`service`, 4.2).
  Un reinicio no planificado se trata en 9.3.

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
| `--api-host` | `127.0.0.1` | Otra direccion solo con TLS y al menos un usuario (seccion 7.4). |
| `--api-tls-cert`, `--api-tls-key` | - | Certificado y clave PEM: la API por HTTPS (TLS 1.2 o superior). |
| `--ui-dir` | `web/dist` del repositorio | La web construida, servida en `/ui/`. |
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
que no contesta (un NAS que no esta o que aun arranca) es otra cosa: el
servidor lo dice en esa misma linea, `tape_directory "carpeta" ... cannot
be looked at now`, acaba con codigo 1 y el servicio se reintenta, hasta 5
veces en 10 minutos; si la carpeta tarda mas, se arranca cuando vuelva.  No
hay que crearla.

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
| `scratch_reclaim` | `{"grace_hours", "quarantine_days", "interval_minutes" (10), "batch" (100), "confirm": "rmm" o "none" (`rmm`)}` | apagado | Recupera el espacio de los volumenes que RMM devuelve a scratch (6.3).  `confirm`: con `rmm`, antes de recuperar un volumen el servidor pregunta a RMM y solo lo recupera si RMM lo da por scratch (necesita `rmm_agent` encendido; sin el no recupera nada); con `none` basta lo que sabe el servidor. |
| `image_scrub` | `{"days": 0.01-3660, "mb_per_second": 1-1000}`, las dos obligatorias | apagado | El repaso periodico de las imagenes (6.5): el servidor lee otra vez cada imagen, como mucho a `mb_per_second` MB por segundo entre todas las librerias, y la compara con la huella confirmada de su diario; cada imagen se repasa de nuevo pasados `days` dias.  Una que no coincide se trata como en "Comprobar la imagen". |
| `rmm_agent` | `{"enabled": bool, "pending_every_seconds": 30-86400 (1800)}` | apagado | El servidor decide los pasos de RMM de los volumenes retenidos y ETAPESRV los ejecuta (6.5). |
| `compression` | `{"mode": "none" o "zlib", "level": 1-9, "min_block"}` | `none` | Compresion en el servidor (independiente de `COMPRESS` de ETAPECFG). |
| `write_pipeline` | 0 o 2-8 | 0 | Pareja de `WBASPIPE` de ETAPECFG. |
| `indexed_tapes` | bool | true | Indice de bloques de cada imagen (`.VOLSER.etape-index`, se rehace si se borra). |
| `disk_space` | `{"warn_percent": 1-100, "critical_percent": 1-100, "interval_seconds": 5-3600}`, cada clave opcional | 85, 95 y 60 | El aviso de espacio en disco de cada libreria (4.3.1): el porcentaje usado del sistema de ficheros de su carpeta que es aviso y el que es critico, y cada cuantos segundos se mira.  Solo avisa. |
| `logging` | `{"level", "file", "max_bytes", "backups"}`, los valores de `--log-level`, `--log-file`, `--log-max-bytes` y `--log-backups`; `file` relativo al fichero | la salida de error, `INFO` | El log del servidor (4.1); cada opcion de la linea de ordenes gana a la del fichero.  Con `ha`, sin `file`: cada nodo da su `--log-file`, nunca un fichero del almacen compartido. |
| `service` | `{"restart": ["orden", ...]}`: de 1 a 4 ordenes de 1 a 300 caracteres, sin caracteres de control | ninguna | Las ordenes que reinician el servidor tal como esta instalado.  El servidor nunca las ejecuta: la API las da (`restart_commands` de `GET /api/v1/status`) y la web las ensena en "Como aplicar" del aviso de reinicio pendiente.  El instalador la escribe al instalar el servicio (y la quita si no se pudo instalar): `["systemctl restart etape-server"]` en Linux, y en Windows `-Stop` y despues `-Start` de `install-etape-service.ps1` (en PowerShell como administrador).  En Docker se puede poner a mano: `{"restart": ["docker restart -t 120 etape-server"]}` (120 s para la parada ordenada). |
| `cloud` | objeto | no esta | El almacen S3 de las copias (4.3.3).  Solo se cambia en el fichero. |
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
| `storage` | `local` o `network` | Opcional: donde esta su carpeta (4.3.2).  Sin ella, lo que diga el sistema.  `network`, recomendada para un NAS: el servidor no arranca si la carpeta de red no esta montada. |
| `cloud` | objeto | Opcional: si sus cintas se copian a la nube y cuando salen del disco (4.3.3).  Exige el `cloud` comun. |
| `disk_space` | `{"warn_percent", "critical_percent"}`, cada clave opcional | Opcional: sus propios umbrales del aviso de espacio en disco (4.3.1); la que falta, la comun.  `interval_seconds` es solo la comun. |
| `scratch_threshold` | `{"MEDIAn": 0-999999}`, los medios de su `drive_type`; solo en una libreria stand-alone | Opcional: el umbral del aviso de pocas scratch de cada medio (6.4).  El medio que falta, el de por defecto: el 10 % de sus volumenes, redondeado hacia arriba (al menos 2 si tiene dos o mas; 1 si tiene uno).  0 lo apaga.  En una libreria de SMS se rechaza: su aviso es el de OAM (el Scratch Threshold de ISMF, `CBR3660A`). |

Nombre, unidad, volumen y carpeta pertenecen a una sola libreria (se
comprueba al cargar).  La primera libreria es la **principal**: su
`etape-state` guarda la auditoria, el diario de administracion, los
usuarios y el token de la API.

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
  impide que uno entre en las unidades del otro.  Sin ella, cualquiera.
  Detras de un rele la direccion que ve el servidor es la del rele.  Como
  proteger la conexion (la red, esta lista y el TLS previsto): 4.5.
- Un HELO que no se acepta acaba el ACTIVATE de ese z/OS (`ETAP592E` con
  el motivo, `ETAP013E`) y queda en el log del servidor con su direccion:
  `SYSTEM IDENTITY REQUIRED` (un build sin identidad), `INVALID SYSTEM
  IDENTITY`, `UNKNOWN SYSTEM nombre` (no esta en `systems`) y `ADDRESS NOT
  OF SYSTEM nombre` (llega de una direccion que no es de su lista).
- `GET /api/v1/systems`: cada sistema, su lista, si esta conectado y su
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
| `.etape-scratch.json` | Que volumenes son scratch (en stand-alone, el catalogo). |
| `.etape-scratch-reclaimed.jsonl`, `.etape-quarantine-purged.jsonl` | Diarios de la recuperacion de espacio y de la purga de cuarentena. |
| `.etape-retained.json`, `.etape-rmm-journal.jsonl`, `.etape-rmm-errors.jsonl` | Volumenes retenidos y los pasos de RMM hechos. |
| `.etape-replace-approvals.jsonl`, `.etape-replaced.jsonl` | Sustituciones de volumenes retenidos aprobadas y hechas. |
| `.etape-replace-orders.jsonl` | Sustituciones que el operador pidio en una libreria de RMM, y las que cancelo (6.5): quien y cuando. |
| `.etape-released.jsonl` | Volumenes retenidos que el operador libero (6.5). |
| `.etape-rolledback.jsonl` | Volumenes que el operador devolvio a su ultimo fichero confirmado (6.5): quien, cuando, que se perdio y donde esta el original. |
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
(mientras las copias a la nube estan paradas: quien las paro y cuando), `audit/` (auditoria),
`admin/etape-admin-AAAAMM.jsonl` (diario de administracion; a su lado, el
fichero vacio `admin/etape-admin.lock` dice quien esta escribiendo en el),
`admin/etape-users.db` (usuarios) y `admin/etape-peers.json` (servidores
registrados).

**Copia de seguridad**, con el servidor parado (sin trabajos de cinta,
`F ETAPESRV,DEACTIVATE` antes y `F ETAPESRV,ACTIVATE` despues): la
carpeta de datos entera, no solo las de las librerias.

- `etape.json` y `etape.json.prev`, `setup-answers.json`, `zos/` y
  `logs/` (opcional).
- Cada carpeta de libreria: las imagenes `*.aws`, `etape-state/` (los
  diarios, los indices, las huellas, el estado de scratch o el catalogo
  stand-alone) y `quarantine/` (opcional).
- En la libreria principal, en su `etape-state/`: `admin/`
  (`etape-users.db` con su `-wal` y su `-shm`, `etape-admin-*.jsonl`,
  `etape-peers.json`), `audit/` y `.etape-api-token`.
- Fuera de la carpeta: la carpeta entera de cada libreria con su
  `tape_directory` en otro sitio (un NAS); el certificado y la clave de TLS de la API, y la
  definicion del servicio (la unidad de systemd, con lo que le anadio
  `systemctl edit` y la linea de `/etc/fstab` de una carpeta de red, o las
  opciones de la tarea de Windows).

Como restaurar (las mismas rutas, el dueno y los permisos, y `SCRFULL`
despues en las librerias de RMM): `INSTALL.md`, seccion 8.

#### 4.3.1 Espacio en disco

Una imagen crece segun z/OS escribe en ella.  Si el sistema de ficheros de
la carpeta de una libreria se llena, la siguiente escritura de una de sus
unidades acaba con error en z/OS (el trabajo falla, como con un cartucho
que no se puede escribir).  Para verlo antes, el servidor mira cada
`interval_seconds` (60) el espacio libre del sistema de ficheros de la
carpeta de cada libreria; las librerias que comparten sistema de ficheros
comparten la lectura (`per_drive_diskspace.py`).

- Estados: `ok`; `warning`, desde `warn_percent` usado (85 por defecto);
  `critical`, desde `critical_percent` (95); `unknown`, antes de la primera
  lectura o si la carpeta no se puede leer.  El porcentaje usado es lo que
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
- Solo avisa: no rechaza montajes ni escrituras y z/OS no ve nada nuevo.
  Ante un aviso, liberar espacio (la recuperacion de espacio y la purga de
  cuarentena, 6.3) o ampliar el disco antes de que se llene.

#### 4.3.2 La carpeta en otra maquina (NAS)

La carpeta de una libreria puede estar en un disco local o en una carpeta de
red (SMB o NFS).  El servidor lo averigua al arrancar; con `"storage":
"network"` en la libreria, ademas, no arranca si lo que encuentra es un disco
local, para que un NAS sin montar nunca parezca una libreria vacia.  La web y
la API no aceptan un valor con el que el servidor no arrancaria: montar antes la
carpeta.  Una carpeta que se monta al entrar en ella y no se ha podido montar se
rechaza con `NOTHING IS MOUNTED ON ...`: mirar si el servidor de ficheros contesta.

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
- Al arrancar prueba la carpeta en `etape-state` (crear, anexar, renombrar) y
  no arranca si algo falla.
- En Linux no arranca con opciones de montaje que pueden perder datos o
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
  ve cuando vuelve a contestar, y antes de escribir nada mas.
- Lo que ya habia entregado al sistema antes de ese silencio: en NFS 4 el sistema lo
  descarta; en SMB puede llegar todavia a la carpeta, que ya es del otro.

No arrancar nunca un segundo servidor sobre la misma carpeta, ni para probar: si el
primero ha perdido el candado en ese momento, el segundo ocupa su sitio.  Para dos
maquinas que se releven, `"ha"` (4.4).

**Un arranque rechazado con `ANOTHER SERVER HOLDS`** dice de quien es la carpeta.
Tras un corte de la red, el servidor de ficheros puede guardar un rato el candado de
la conexion que se corto, aunque su servidor ya no exista: en NFS 4, 90 segundos; en
SMB, entre 11 y 27 minutos en nuestras pruebas, y puede llegar a 2 horas.  Si aquel servidor acabo en orden,
el arranque lo sabe y sirve.  Si no, comprobar que ya no corre y arrancar mas tarde,
o reiniciar el servicio de ficheros del NAS, que lo suelta.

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
- No poner `x-systemd.automount`: no esta probado con ETAPE, y las lineas de abajo,
  que esperan al NAS, necesitan un montaje normal.
- El nucleo, en SMB: 6.17 o posterior, o el de una distribucion que lleve el
  arreglo de septiembre de 2025 para renombrar un fichero sobre otro (`smb:
  client: fix data loss due to broken rename(2)`).  Sin el, un fichero que se
  sustituye mientras algo lo lee se puede perder, y asi sustituye el servidor sus
  ficheros de estado.  En diciembre de 2026 las ramas 6.6 y 6.12 no lo tenian.
  `uname -r` da la version; la lista de cambios del paquete del nucleo dice lo que
  lleva.

Despues, `sudo systemctl daemon-reload` y `sudo mount /mnt/tapes`.  Cada libreria
tiene dentro su carpeta (`sudo -u etape mkdir /mnt/tapes/LIB3490`) y, en la
configuracion, `"tape_directory": "/mnt/tapes/LIB3490"` y `"storage": "network"`.

**En Linux, el servicio espera a la carpeta.**  El NAS puede volver mas tarde que
esta maquina (tras un corte de corriente, por ejemplo), y un montaje que falla no
se repite solo.  Ejecutar `sudo systemctl edit etape-server` y escribir estas
lineas.  `mnt-tapes.mount` es el montaje de `/mnt/tapes`; para otra carpeta, el
nombre lo da `systemd-escape -p --suffix=mount CARPETA`.  Si la carpeta tiene un
guion, ese nombre lleva `\x2d`: escribirlo igual en `After=`.

```
[Unit]
After=mnt-tapes.mount

[Service]
ExecStartPre=+/bin/sh -c 'until systemctl start /mnt/tapes; do sleep 15; done'
TimeoutStartSec=infinity
ReadWritePaths=/mnt/tapes
```

- Antes de cada arranque del servidor se monta la carpeta.  Si falla, se intenta
  otra vez cada 15 segundos, el tiempo que haga falta, y despues el servidor
  arranca solo.
- Mientras tanto no se sirve ninguna libreria.  `systemctl status etape-server`
  dice `activating (start-pre)`, y `journalctl -u 'mnt-tapes.mount'`, por que.
  `systemctl stop etape-server` acaba la espera.  Para servir las demas sin el NAS,
  quitar su libreria de la configuracion, y estas lineas del servicio.
- Al apagar la maquina, el servidor para antes de que se desmonte la carpeta.
- No poner esta carpeta en `RequiresMountsFor=` de la unidad, que es para los
  discos de esta maquina: sin el NAS el servicio no arrancaria, y nada lo volveria
  a intentar.  Si toda la carpeta de datos esta en la carpeta de red, quitarla de
  esa linea con `sudo systemctl edit --full etape-server`.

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

Un trabajo que anade a una cinta (`DISP=MOD`) hace que el servidor copie antes lo
que ya tenia: con una carpeta lenta y una cinta de varios GB tarda minutos.  z/OS
abandona una peticion que pasa 60 s sin ninguna respuesta, y por eso el servidor
le dice que sigue mientras la copia avanza, hasta unos siete minutos (el registro
dice `goes on`).  Para cintas mayores, mejor un fichero nuevo que ampliar el
ultimo.

La parada del servidor espera 60 s a las unidades y 45 s a
lo que sus servicios guardan al cerrar; si la carpeta sigue sin contestar, suelta
las librerias de las demas carpetas, acaba con codigo 1 y nombra lo que quedo; el
siguiente arranque comprueba sus volumenes.  Las librerias se abren una tras
otra: una carpeta que no contesta al arrancar las retrasa a todas, y el arranque
sigue solo cuando contesta.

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
igual.  Si el servidor de ficheros no va a volver, solo un reinicio de la maquina acaba el proceso.  Antes, quitar
esa libreria de la configuracion, y del servicio las lineas que esperan a su
carpeta: asi se sirven las demas.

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
mientras dure `recall-all` se niega.  Con nube o sin ella, lo mismo hacen los
ledgers de la lista de una libreria stand-alone (`ledgers_age`) y la configuracion
guardada (`GET /api/v1/config`, `age`); en `GET /api/v1/retained` los volumenes de
esa libreria salen como `LEDGER_UNREADABLE` hasta que conteste.

**Si es la carpeta de la primera libreria**, que guarda tambien los usuarios, el
diario de administracion y la auditoria, las cintas de las otras librerias siguen,
y tambien `/health` y `/ready`, pero no la administracion.  Con usuarios, cualquier
otra peticion recibe 503 en unos segundos, el inicio de sesion tambien: nadie entra
sin que se le compruebe.  Sin ellos, las consultas siguen con el token, y los
cambios, `/admin-log` y `/audit` reciben 503.  No hay que reiniciar nada: todo
sigue solo cuando la carpeta contesta.  Para no perder la administracion cuando
falla el servidor de ficheros, poner la primera libreria en un disco local.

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

**Quitar la nube, o volver a una version anterior del servidor.**  Primero todas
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
las cintas.  Hoy no tiene ni cifrado ni autenticacion propios: la protege la
red (**nivel 1**, disponible ya).  El **nivel 2**, TLS con AT-TLS de z/OS,
esta **previsto para despues de la beta**: lo que sigue de el es el diseno,
y sus claves del servidor pueden cambiar antes de publicarse.

#### 4.5.1 Nivel 1: la red y la lista de direcciones (disponible)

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
  las que no se confia; para un centro remoto, un tunel cifrado de la red
  (del cliente) hasta que este el nivel 2.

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

#### 4.5.2 Nivel 2: TLS con AT-TLS (previsto tras la beta)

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

- `Jobname` es el nombre de trabajo de la STC.  TLS 1.2 viene desactivado
  por defecto en AT-TLS: la politica lo enciende.  Sin lista de cifrados,
  AT-TLS no ofrece ninguno.
- Si el certificado del servidor lleva un nombre DNS,
  `HostReferenceIdDNS nombre` en `TTLSEnvironmentAdvancedParms` hace que
  z/OS compruebe tambien el nombre del servidor.

**En el servidor (previsto).**  Por sistema, en `systems`:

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
  paso 6).  Un sistema con TLS sin ellos es un error de configuracion; el
  servidor avisa 30 dias antes de que caduque su certificado o el de un
  sistema.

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
  van en TLS y en claro.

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

**Pasar a TLS sin cortar el servicio.**
1. Los certificados (RACF y el servidor) y la politica escrita, sin cargar.
2. El servidor con el sistema en `optional` y sus tres ficheros.
3. La politica en el Policy Agent (`F PAGENT,REFRESH`).  Las conexiones
   nuevas ya van cifradas.
4. Sin trabajos en marcha, `F ETAPESRV,DEACTIVATE` y `F ETAPESRV,ACTIVATE`
   para que todas las sesiones se rehagan en TLS.
5. `GET /api/v1/systems`: todas las sesiones del sistema en TLS y con su
   certificado.
6. El sistema en `required`.  `Trace` otra vez a 2.

**Renovar un certificado de z/OS.**  El nuevo con `GENCERT` (otra etiqueta)
y `CONNECT` al anillo; en la politica, `CertificateLabel` nuevo y
`EnvironmentUserInstance` + 1; `F PAGENT,REFRESH`.  Las conexiones nuevas
usan el nuevo y las abiertas siguen con el viejo hasta que se cierran;
para cambiarlas todas, el paso 4 de arriba.

**Volver atras.**  Primero el servidor a `optional`, despues la regla fuera
de la politica (`F PAGENT,REFRESH`), despues `off`.  Nunca quitar la regla
con el servidor en `required`: cada montaje acabaria en error.

**Notas.**
- Con dos nodos (4.4) los certificados de los dos nodos los firma una CA
  que este en el anillo de z/OS, y la politica tiene una regla para cada
  direccion.  Un fallo de TLS no hace cambiar de nodo: es un error de
  configuracion, no una caida.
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
| `ACTIVATE` | Lee ETAPECFG, instala lo necesario, pone ONLINE sus unidades y conecta con el servidor; activo sin servidor, vuelve a conectar | `ETAP010I`; sin servidor `ETAP013E`; reintento `ETAP575I`; ya activo `ETAP081W`; rechazo `ETAP082E`/`ETAP083E`, y con `ETAP250E` antes un `DEACTIVATE` (9.7); P y S `ETAP576E` |
| `DEACTIVATE` | Termina las E/S huerfanas, pone OFFLINE sus unidades libres y desinstala; rechazada con unidades asignadas o con una que z/OS no deja fuera de linea (2.2).  Sin ACTIVATE en la STC, quita el gancho de STARTIO que ETAPE dejo puesto (2.2) si ninguna unidad suya esta asignada.  Tras un ACTIVATE que dijo `ETAP250E`, acaba de deshacerlo (`ETAP251I`, 9.7) | `ETAP011I`; `ETAP515W`/`ETAP516W`; `ETAP513W`/`ETAP749W`; repetir si `ETAP537W`; no activo `ETAP084W`, o `ETAP096I` (gancho quitado) o `ETAP622W` (se queda) |
| `STATUS` | El resumen: unidades y rangos, unidades por estado, conexion con el servidor y solo las unidades con un problema (las 32 primeras) | `ETAP020I` inactivo / `ETAP021I` activo (detras, `ETAP742W` si `EMULATOR=NO` y la maquina no es un 1090, 2.1; tambien con `DETAIL`), `ETAP556I`-`ETAP560I`, `ETAP057I`, `ETAP561I` al final |
| `STATUS,UNIT=dddd` | Las lineas de esa unidad (recuperacion, montaje, cesion, progreso) | las de `STATUS,DETAIL` de esa unidad y `ETAP561I`; `ETAP543W`/`ETAP492W` si la unidad no vale |
| `STATUS,DETAIL` | La salida entera de antes (unas 18 lineas por unidad: unas 4.650 con 256), para soporte y para las herramientas | termina en `ETAP068I` |
| `FAIL,UNIT=dddd` | Termina con un error permanente la E/S retenida de esa unidad (9.1, punto 2; las lineas `ETAP313I` y `ETAP319I` dicen siempre ERA 47, el de una 3480); el trabajo acaba con su error de E/S | `ETAP314I`/`ETAP318I`; huerfana terminada `ETAP319I`; rechazada `ETAP321E`; sin E/S retenida `ETAP315W`; repetir si `ETAP320W`; unidad ajena `ETAP492W` |
| `FAIL,UNIT=ALL` | Lo mismo en todas las unidades | `ETAP452I`; `ETAP453W`: alguna unidad estaba ocupada o lo rechazo, repetir; si sigue, `FAIL,UNIT=dddd` de cada unidad en uso dice cual |
| `RECOVER,UNIT=dddd` | Devuelve al servicio una unidad aislada (PH02: `ETAP307W`, `ETAP454W`) (para `ETAP347W`, 9.4); con ETAPE activo, tambien una fuera de linea, que pone en linea (`ETAP752I` si no estaba aislada), y una que aun tiene el volumen de un trabajo que ya se fue: primero lo descarga y lo devuelve al servidor | `ETAP450I`, antes `ETAP631I` si descargo un volumen; el volumen no se pudo descargar `ETAP632E ... R=n` (1 z/OS no publico la unidad no preparada, 2 el servidor no lo devolvio, o paso 60 s sin contestar ni avanzar (mientras copia o relee la cinta, la orden puede tardar unos 7 minutos), 3 el servidor fallo hace menos de 60 s: repetir despues o hacer un ciclo) y `ETAP272E R=4`; borrada pero sin poder ponerla en linea `ETAP602W` (el siguiente ACTIVATE la pone); aun asignada o con E/S de IOS `ETAP451E`; con ETAPE inactivo `ETAP446I`, o `ETAP447E` si la unidad no esta fuera de linea y libre; algo la usa todavia `ETAP448E` (9.7); rechazada `ETAP272E R=n` (abajo) |
| `RECOVER,UNIT=ALL` | Lo mismo, una a una, para todas las unidades en PH02 | `ETAP596I RECOVER nnn CLEARED nnn REFUSED nnn OFFLINE`; `STATUS` dice cuales siguen en PH02 (las 32 primeras; con ETAPE inactivo y mas de 8, solo cuantas).  Con muchas unidades fuera de linea el gestor espera mientras tanto (un VARY por unidad): mejor sin carga |
| `RECOVER,READERS` | Quita los lectores sin dueno que un fallo dejo en las tablas de ETAPE: los que hacen que `DEACTIVATE` diga `ETAP299W`/`ETAP292W` sin trabajos de cinta, o `ACTIVATE` `ETAP582E`, `ETAP297E` o `ETAP104E` con `S=10` (9.7).  Antes lo demuestra: ninguna unidad de ETAPE asignada, la entrada cerrada y cuatro segundos sin movimiento; con ETAPE activo pone sus unidades fuera de linea y otra vez en linea (unos segundos: mejor sin carga).  Sin nada que quitar responde enseguida y no toca nada | `ETAP731I` (nada que quitar); `ETAP732W` por unidad y `ETAP733W` el resumen; no hecha `ETAP734E R=n` (abajo); quedan lectores `ETAP735W` o `ETAP736W` (repetir sin cintas en uso); una unidad que no sale de linea `ETAP741W`; `ETAP737E`: seguir con `DEACTIVATE` |
| `TRACE` | Vuelca el anillo de traza | `ETAP100I`-`ETAP103I` |
| `TRACE,OCE=ON` / `OCE=OFF` | Mensajes de diagnostico de la salida OCE en cada OPEN, EOV y CLOSE (ACTIVATE los apaga) | `ETAP086I`/`ETAP087I` |
| `TRACE,PERF=ON` / `PERF=OFF` | Mensajes de rendimiento del gestor: cada vaciado (`ETAP072I`), cada ventana de lectura (`ETAP079I`) y los contadores cada 256 sucesos (`ETAP820I`-`ETAP831I`); ACTIVATE los apaga | `ETAP547I`/`ETAP548I`; ETAPE inactivo `ETAP549W` |
| `EVENTS,UNIT=dddd` | Vuelca el anillo de eventos de una unidad (para soporte) | - |
| `SERVER` | Las dos direcciones del servidor, la que toman las conexiones nuevas, los cambios automaticos desde el ACTIVATE y la identidad del almacen | `ETAP616I SERVER PRIMARY a.b.c.d:p BACKUP e.f.g.h:q` (o `NONE`), `ETAP617I SERVER IN USE PRIMARY\|BACKUP SWITCHES nnnnn STORE` (32 hexadecimales o `NOT SEEN`); ETAPE inactivo `ETAP619W` |
| `SERVER,PRIMARY` / `SERVER,BACKUP` | Las conexiones nuevas a `SERVERIP` o a `SERVERIP2` (las abiertas siguen por su linea); no cuenta como cambio | `ETAP614I SERVER PRIMARY\|BACKUP a.b.c.d:p FOR NEW CONNECTIONS`; `BACKUP` sin `SERVERIP2`: `ETAP615W` y nada cambia; ETAPE inactivo `ETAP619W` |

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
que no existe: `ETAP080W UNKNOWN COMMAND`.  Los errores de forma tienen su
mensaje: `ETAP543W` (UNIT= sin cuatro digitos hexadecimales), `ETAP492W`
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
`S ETAPESRV` y `RECOVER,READERS` en la STC nueva, que no cambia ninguna
unidad de linea).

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
estaba activa, el job `SCRDELTA` reenvia los volumenes vueltos a scratch en
los ultimos 3 dias (`ETAP464I`; `ETAP465W` si ETAPESRV no esta).  Lanzarlo a
diario; si solo se lanza despues de cada EXPROC, al menos 10 minutos despues
de que el EXPROC acabe.  El servidor no marca un volumen grabado menos de
10 minutos antes de su aviso: sigue PRIVATE hasta la vez siguiente, y solo
un trabajo de los 3 dias siguientes lo vuelve a mandar.  `SCRFULL` hace lo
mismo sin ventana (tras dar de alta volumenes con `RMM AV`, que no avisa:
hasta entonces el servidor los cuenta como UNKNOWN).  No lanzar los dos a la
vez: usan el mismo extracto de RMM.

### 6.3 Recuperacion de espacio y cuarentena

Con `scratch_reclaim`, el servidor mueve a `quarantine/` la imagen de un
volumen que lleva `grace_hours` en scratch y deja en su lugar una imagen
vacia con las etiquetas del primer fichero (RMM las comprueba al montarla:
EDG4026I).  Lo de la cuarentena se borra pasados `quarantine_days` (el
original que aparta una vuelta atras, 6.5, contados desde que acabo; nunca
antes de que acabe).  Las carpetas `-release` (lo que aparta una
liberacion, 6.5) no se purgan: se borran a mano cuando ya no hagan falta.
Cada paso queda en sus diarios (4.3).  Mientras se mueve un volumen, un
montaje de ese volumen espera.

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
La imagen va a la cuarentena (la carpeta `quarantine` de la libreria) y
se borra pasados los `quarantine_days` de `scratch_reclaim` (4.2); sin
`scratch_reclaim` (la instalacion guiada no lo pone) se queda alli hasta
que se borre a mano: vigilar el espacio en disco (4.3.1).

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
`GET /api/v1/retained` da de cada uno su diario (`ledger`): el estado, el
resumen (`digest`) que nombra ese estado y lo que se puede hacer
(`action`).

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
`OTHER`.  Los botones, con el permiso de sustituir: **Volver atras**,
cuando el servidor lo ofrece (`rollback` en su `ledger`: hubo escrituras
cortadas; ensena lo que se pierde, pide marcar que el trabajo que escribia
ya acabo, aceptar los ficheros que vuelven, si los hay, y escribir el
VOLSER); **Liberar**, cuando
el servidor lo propone (`action` `release`; si hay escrituras sin
confirmar, la web pide marcar que el trabajo que escribia ya acabo, que
es `discard_uncommitted`, y, si volverian ficheros que ese trabajo pisaba,
los ensena y pide aceptarlo o sustituir el volumen);
**Sustituir**, en una libreria stand-alone, un `DIRTY`, un `RECOVERY` o un
`REJECTED` (hay que escribir el VOLSER), y, en una de RMM, **Sustituir con
RMM** (un `RECOVERY` o un `REJECTED`; hay que escribir el VOLSER) y
**Cancelar la orden**, mientras se pueda.  Los mandatos de RMM que quedan
por dar tras una de estas ordenes se muestran al acabar, para copiarlos, con
lo que hay que mirar antes.
Un enlace abre la auditoria de ese volumen.

**Comprobar la imagen** (la lista de volumenes de una libreria, con el
permiso `volume.verify`; `POST /api/v1/libraries/LIB/volumes/VOLSER/verify`):
el servidor lee la imagen entera y la compara con la huella confirmada de
su diario.  `ok`: coinciden.  `mismatch`: no coinciden; se anota en el
log y en `etape-state/.etape-scrub-mismatch.jsonl`, y el siguiente
montaje la rechaza (el volumen queda retenido, como una imagen danada).
`skipped`: no se lee (montado, sin diario porque nunca se monto, no
`CLEAN`, o cambiado mientras se leia).  No cambia la imagen ni el diario.

**El repaso periodico** (`image_scrub`, 4.2; apagado si falta) hace esa
misma comprobacion solo, sin que nadie la pida: un hilo para todas las
librerias lee una a una las imagenes cuyo diario esta `CLEAN`, primero la
que lleva mas tiempo sin repasar, sin pasar de `mb_per_second`, y vuelve a
cada una pasados `days` dias.  Se salta un volumen montado, retenido o
tomado por otra operacion del servidor, y descarta la lectura si la
imagen cambia mientras la lee.  Una
imagen que no coincide se anota en el log (`ETAPE image scrub: ... does
not match its committed evidence`), en
`etape-state/.etape-scrub-mismatch.jsonl` y como evento
`image_scrub_mismatch` en la salida estandar, y el siguiente montaje la
rechaza.  Lo ya repasado queda en `etape-state/.etape-scrub.json`: un
reinicio sigue donde iba.  Nunca cambia una imagen ni un diario.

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
  Resumen, Librerias (y el detalle de cada una con sus volumenes),
  Unidades, Retenidos, Auditoria, Cambios (el diario de administracion),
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
- `GET /api/v1/status` dice, ademas del estado de las librerias, las
  sesiones y el disco: `listener`, donde escucha ETP2 (`host`, `port` y
  `loopback_only`, cierto si solo escucha en el loopback y z/OS no puede
  conectar nunca; `null` antes de que escuche); en `systems`, las
  `addresses` de cada sistema; `restart_commands`, las ordenes de
  reinicio de esta instalacion (`service`, 4.2; `[]` sin ellas);
  `scratch_supply`, el aviso de pocas scratch (6.4); y `store_id`, la
  identidad del almacen de este servidor: los mismos 32 hexadecimales
  que z/OS dice en `ETAP617I ... STORE` (`F ETAPESRV,SERVER`, 5), para
  comprobar que la STC habla con este almacen y no con otro.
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
  solo cuando el servidor puede servir cintas ya (ETP2 escucha, las
  librerias estan abiertas y, con `ha`, este nodo tiene la epoca en HELD,
  su permiso de escritura vivo y ningun drenaje) y si no 503
  `{"status": "not ready", "reasons": [...]}`.  Un balanceador o un
  orquestador manda el trafico por `/ready` y reinicia por `/health`: un
  nodo en espera esta vivo pero no listo.  La API de un nodo de alta
  disponibilidad (`--ha-port`) tambien contesta `/api/v1/ready`, 200 solo
  en el nodo que sirve.  `python tools/etape_health.py` (o `--ready`) las
  pregunta y acaba con 0 o 1; la imagen de Docker la usa como
  HEALTHCHECK.
- La interfaz usa Carbon, el sistema de diseno de IBM ("IBM's
  enterprise-ready, open-source design system, shaped by the IBM Design
  Language", carbondesignsystem.com; licencia Apache 2.0): el lenguaje
  visual de las herramientas de IBM Z, pensado para aplicaciones
  empresariales, y la imagen profesional que buscamos para el producto.
  Usarlo no implica que ETAPE sea un producto de IBM ni que IBM lo
  respalde.

### 7.2 Modos de autenticacion

- **Token** (mientras no hay usuarios): la API pide `Bearer` con el
  contenido de `.etape-api-token` y ese token tiene todos los permisos.
  Solo para una instalacion local de una persona.  En Windows el fichero tiene
  los permisos de su carpeta: quien puede leerlo, en `INSTALL.md`, 5.3.
- **Usuarios** (desde el primero): cada persona entra con su usuario y
  contrasena (minimo 12 caracteres); la sesion caduca a los 30 minutos sin
  actividad del usuario o a las 12 horas; 5 intentos fallidos seguidos
  desde una direccion bloquean el usuario desde ella 15 minutos (lo guarda
  el servidor en marcha), y 50 desde cualquiera, para todas, 5 minutos;
  "Desbloquear" en Usuarios quita los dos.  Las herramientas usan **claves
  de servicio**.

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

### 7.3 Roles

| Rol | Puede |
|---|---|
| `consulta` (Consulta, en la web) | Ver todo lo que no es auditoria ni diario de cambios |
| `operador` (Operador) | Ver, leer la auditoria, devolver volumenes a scratch (stand-alone), aprobar sustituciones, volver atras, liberar y sustituir volumenes retenidos (6.5), comprobar una imagen y ordenar las copias de la nube (4.3.3) |
| `admin-librerias` (Administrador de librerias) | Ver, auditoria y diario, anadir volumenes, crear, modificar y eliminar librerias, comprobar una imagen y ordenar las copias de la nube (4.3.3) |
| `admin-seguridad` (Administrador de seguridad) | Ver, diario, gestionar usuarios y servidores registrados (no toca ninguna cinta: para trabajar con cintas, otro usuario con `operador` y `admin-librerias`) |
| `auditor` (Auditor) | Ver, auditoria y diario de cambios y comprobar una imagen |

Cuando a un usuario le falta un permiso, la web dice que rol hace falta
para esa accion; la API rechaza la peticion (403) aunque se mande a mano.

### 7.4 Usuarios

Se gestionan en la maquina del servidor con `tools/etape_users.py`, que
trabaja sobre el fichero de usuarios (es tambien el acceso de emergencia;
la configuracion, `--config FICHERO` o la variable `ETAPE_CONFIG`; `--role` se repite para dar varios roles y `--password-stdin`
lee la contrasena de la entrada):

```
python tools/etape_users.py --config FICHERO add NOMBRE --role admin-seguridad     el primero: pide la contrasena dos veces
python tools/etape_users.py --config FICHERO key NOMBRE --file <fichero del token> clave de servicio para las herramientas
python tools/etape_users.py --config FICHERO list | roles | passwd | disable | enable | unlock | revoke-keys
```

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
  servicio, que no caduca, en el fichero del token.  La web la marca como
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
  una contrasena nueva puesta por el `admin-seguridad` (Usuarios) si las
  anula, porque puede conocerla otro.
- La lista dice cuando se creo, su ultimo uso y cuando caduca; **Revocar**
  la anula al momento.
- Crear y revocar quedan en el diario de administracion (sin la clave).

Un script la manda en cada peticion: `Authorization: Bearer <la clave>`.
La API: `GET /api/v1/me/keys`, `POST /api/v1/me/keys` (`{"name", "days",
"password"}`; una contrasena equivocada, 403)
y `DELETE /api/v1/me/keys/{id}`.  El `admin-seguridad` puede revocar todas
las de un usuario (Usuarios, Revocar las claves).  Las claves de
`etape_users.py key` no caducan: son para las herramientas del propio
servidor.

Una entrada rechazada por demasiados intentos (423 para el usuario, 429
para la direccion) dice en la cabecera `Retry-After` cuantos segundos
esperar; un 423 dice en `lock` cual: `address` (bloqueado desde esa
direccion) o `user` (para todas).  `GET /api/v1/users` da de cada usuario
`locked`, `lock` y `locked_addresses`, y `PATCH /api/v1/users/NOMBRE
{"unlock": true}` (Desbloquear en Usuarios) quita los dos.  La orden
`etape_users.py unlock` de la maquina del servidor solo quita el de todas:
el de una direccion lo guarda el servidor en marcha.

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

## 8. Auditoria y registros

- **Log del servidor** (salida de error): una linea por suceso de cada
  sesion.  Las de montaje:
  - `ETP2 MNTS device=0802 mount=2 volume=ET9038 mode=W status=0 ...
    job=... jobid=... user=...`: el montaje y su resultado (status 0 bien;
    1 en uso; 2 no existe; 3 solo lectura; 4 RECOVERY REQUIRED; 5 peticion
    no valida).
  - `ETP2 MOUNT device=0802 ... open=OUTPUT job=... step=... dsn=...
    file=1`: el trabajo, el paso y el fichero que pidieron el montaje.
  - `ETP2 AUDT ...`: cada registro de auditoria recibido.
- **Diario de auditoria** (`audit/etape-audit-AAAAMM.jsonl` de la libreria
  principal): por cada fichero abierto y cerrado en una unidad de ETAPE, el
  trabajo, JOBID, usuario, paso, DSN, numero de fichero, volumen, modo y, al
  cerrar, los bloques o el ABEND.  Solo anexar, cada linea encadenada con
  SHA-256 a la anterior.  Comprobar la cadena y consultar, desde
  `python_server`:
  `python per_drive_audit.py verify tapes` ("N records, chain OK") y
  `python per_drive_audit.py show [--job J] [--volume V] tapes`; tambien la
  pantalla Auditoria.  Si el servidor no recoge a tiempo los registros, el
  diario recibe un GAP con los perdidos, nunca un hueco callado.
- **Diario de administracion**: 7.6.
- **Eventos de diagnostico**: `--diagnostic-events` (4.1), para soporte.
- **El log en un fichero**, rotado: `--log-file` (4.1).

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
| `config.json` | El fichero de configuracion con todo lo que parece un secreto (token, contrasena, clave, credencial) cambiado por `<redacted>`; la ruta de un fichero de clave se queda, nunca su contenido.  De `fence_command`, solo el programa. |
| `api/*.json` | `health` y `ready` y, con el token, `status`, `libraries`, `devices`, `retained` y `cloud` (el `endpoint` y el bucket, nunca las credenciales). |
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

## 9. Recuperacion sin IPL

ETAPE se disena para que **ningun error de cinta necesite un IPL**: un
trabajo pillado en una unidad siempre se puede terminar y la unidad vuelve
a servir.  Ante la duda ETAPE termina la E/S con error (el trabajo acaba
mal) antes que perderla; nunca repite escrituras inciertas.

### 9.1 Un trabajo pillado en una unidad

En orden:

1. **CANCEL del trabajo** (`C nombre`): termina en segundos (S222) y la
   unidad queda libre y se reutiliza.  ETAPE termina sola en ~1 minuto
   una E/S que ya no tiene dueno (`ETAP325W ORPHAN I/O ENDED`).  Si unos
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
trabajo que espera su montaje mientras tanto se trata como en 2.3
(cancelarlo o `FAIL,UNIT=`).

### 9.4 La STC muere o no se puede parar

- Parada ordenada con E/S retenidas: `F ETAPESRV,FAIL,UNIT=ALL`, despues
  `DEACTIVATE` y `P`.
- Si ETAPESRV muere de todos modos (CANCEL, ABEND): `S ETAPESRV` y
  `F ETAPESRV,ACTIVATE`, con las salidas OCE como estan (no se recargan
  antes, ni con ETAPE activo: `INSTALL.md`, 7, "Guardar la biblioteca
  anterior").  La nueva STC reclama la anterior y libera los
  trabajos que esperaban.  Una unidad que no puede probar queda aislada
  (`ETAP307W`/`ETAP308I`, o `ETAP454W DEAD INSTANCE ABANDONED`): vuelve con
  `F ETAPESRV,RECOVER,UNIT=dddd` (o todas con `RECOVER,UNIT=ALL`) cuando
  z/OS la tenga libre (`ETAP450I`; `ETAP451E`: aun asignada, esperar o
  cancelar el trabajo).  Con ETAPE activo vale tambien para una unidad
  fuera de linea: el RECOVER la pone en linea (si el VARY no puede,
  `ETAP602W` y la pone el siguiente ACTIVATE).  `ETAP308I` dice el paso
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
  `F ETAPESRV,ACTIVATE`.  Si la causa esta en ETAPECFG, la STC tiene el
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
  `F ETAPESRV,DEACTIVATE`, si responde `ETAP096I`) y despues la nueva.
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
cualquier unidad de cinta; ETAPESRV no lo hace.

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

## 10. Mensajes

`ETAPE_MESSAGES.md` es el catalogo completo (se genera de los fuentes).  El sufijo: `ETAPnnnI` informacion, `W` aviso, `E` error.

Casi todos los mensajes llevan solo la ruta 11 (tambien `ETAP010I` y
`ETAP082E`): la consola que deba verlos necesita la ruta 11.  Algunos
de los que piden algo al operador sobre una unidad (por ejemplo `ETAP307W`,
`ETAP553E`, `ETAP578E`) llevan ademas la 2; otros, como `ETAP550W` y
`ETAP746W`, solo la 11.  `ETAP441I` sale en cada
montaje; `ETAP071I`, `ETAP094I`, `ETAP097I`, `ETAP144I` y `ETAP158I`, solo
con `DEBUG=YES` (seccion 2).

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

Para automatizar la consola, los que piden atencion del operador:

- ACTIVATE rechazado: `ETAP082E`/`ETAP083E`, `ETAP333E` (falta ECSA fija para
  el nucleo de canal, unos 3,1 MB), `ETAP565E` (version de z/OS
  no admitida), `ETAP716E` (tipo de maquina distinto de 1090 con
  `EMULATOR=YES`, 2.1), `ETAP529E`/`ETAP530E`/`ETAP751E` (ETAPECFG), `ETAP104E`, `ETAP504E`,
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
- Servidor: `ETAP013E` (sin conexion: otro ACTIVATE), `ETAP576E` (P y S),
  `ETAP577W` (el cierre de la conexion no acabo), `ETAP310W`/`ETAP312E`
  (lectura esperando o sin recuperar), `ETAP226E` (fallo de la
  conexion en una escritura o en un posicionamiento: cada E/S siguiente
  del volumen acaba con error y la unidad se retira al descargar).
- Unidades: `ETAP515W`/`ETAP516W` (DEACTIVATE con unidades asignadas),
  `ETAP513W`/`ETAP749W` (DEACTIVATE con una unidad que z/OS no deja fuera de
  linea: contestar el `IEF238D` y repetir, 2.2), `ETAP750W` (una E/S sin
  dueno que ETAPE aun no ha podido terminar, 9.1),
  `ETAP307W`/`ETAP454W` (unidades aisladas), `ETAP347W`/`ETAP488I`/`ETAP538E`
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
  tabla); la unidad queda aislada (PH02).  `ETAP579E STARTIO TABLE INVALID
  - RESTART ETAPESRV`: esa tabla no es valida: `C ETAPESRV`,
  `S ETAPESRV` y `F ETAPESRV,ACTIVATE`; la sucesora la sustituye por una
  nueva (`ETAP595W`), sin IPL, y las unidades quedan en PH02:
  `RECOVER,UNIT=ALL`.
- `ETAP599W nnn UNITS IN PH02 - F ETAPESRV,RECOVER,UNIT=ALL` (o, con ETAPE
  inactivo, `RECOVER,UNIT=ALL, ACTIVATE`): con mas de 8 unidades en PH02,
  un resumen en lugar de las tres lineas por unidad (`ETAP307W` y
  `ETAP308I`).  Con ETAPE activo, `STATUS` nombra las 32 primeras unidades
  con un problema (`ETAP559I`, `P` de PH02) y `STATUS,UNIT=dddd` responde
  por una cualquiera (`ETAP307W`); con ETAPE inactivo solo hay el numero.
  No hace falta la lista: la orden las hace todas.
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
- `ETAP592E UNIT dddd HELO REFUSED ST=n texto`: el servidor rechazo la
  sesion de esa unidad (el texto es el suyo); en un ACTIVATE, antes de un
  `ETAP013E`; despues, en las reconexiones, como mucho uno por minuto (un
  `DEVICE IN USE`, estado 1, no se dice: se arregla solo).  Con
  `SYSTEM IDENTITY REQUIRED`, `INVALID SYSTEM IDENTITY` o `UNKNOWN SYSTEM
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
  unidad), `REMOUNT LOOP: n REJECTIONS (NL LABEL?)` (z/OS rechazo ese
  cartucho n veces seguidas y lo pedia otra vez: lo normal es un trabajo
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
- Scratch: `ETAP553E` (RMM sin scratch para la libreria), `ETAP554E`
  (candidato rechazado por RMM), `ETAP522E` (sin scratch stand-alone),
  `ETAP564E` (la busqueda en RMM no acabo: el RC y la razon de EDGXCI,
  tablas de IBM), `ETAP465W` (avisos de scratch sin enviar).
- CSA: `ETAP573W` (mas de 1 MB de bloques de paso: planificar un
  IPL; INSTALL.md, 2.1).

## 11. Version del producto

ETAPE se numera 0.MENOR.PARCHE (hoy **0.1.6**, arreglos y mejoras
pequenas de la beta publica).  Un cambio del producto es una version nueva:
el MENOR sube cuando cambia el comportamiento, y el PARCHE con arreglos o
mejoras pequenas que no cambian la configuracion, las cintas ni el
protocolo; 1.0.0 llegara cuando el producto cumpla sus
criterios de estabilidad.  Una sola
fuente, el fichero `VERSION`: la STC la dice al
arrancar (`ETAP001I ETAPE 0.1.6 STARTED`), en el ACTIVATE y el DEACTIVATE
(`ETAP010I`, `ETAP011I`) y al acabar (`ETAP099I`); el servidor al arrancar
(`"product"` en su linea de escucha) y la API en `GET /api/v1/status`
(`product`), que la web muestra en el Resumen.  No es la version del
protocolo ETP2 (`protocol`, 2), que es la del contrato entre z/OS y el
servidor.
